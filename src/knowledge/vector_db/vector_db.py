"""
向量数据库实现
PostgreSQL + pgvector
"""

import asyncio
import json
from itertools import islice
from typing import Iterable, List, Tuple, Optional, Union

import numpy as np

from loguru import logger

from src.db.database import DB_CONFIG, get_db_connection, get_pooled_connection, return_pooled_connection
from src.knowledge.retriever.tenant_range import (
    build_active_document_condition,
    build_tenant_range_conditions,
)
from src.services.data_analysis.access_scope import agent_scope_document_filter_sql
import psycopg2.extras


# 进程级 once 缓存：已确认存在的向量表维度，跳过重复 DDL/探测
_ensured_dimensions: set = set()

# 向量批量插入的单页行数：numpy 行逐页转 Python list，float 对象只在单页内
# 驻留（500 x 1024 维 ≈ 500 万字节级 float 对象瞬时占用），不随 chunk 总量增长
_INSERT_PAGE_SIZE = 500


class VectorDatabase:
    """向量数据库接口"""

    async def insert(self, chunk_ids: List[int],
                     embeddings: Union[np.ndarray, List[List[float]]]) -> None:
        """插入向量"""
        raise NotImplementedError

    def insert_sync(self, chunk_ids: List[int],
                    embeddings: Union[np.ndarray, List[List[float]]]) -> None:
        """同步插入向量（供工作线程/同步调用方直接使用）"""
        raise NotImplementedError

    async def search(
        self,
        query_embedding: List[float],
        top_k: int = 10,
        tenant_id: Optional[str] = None,
        source_type: Optional[str] = None,
        shared_ranges: Optional[List[Tuple[str, str]]] = None,
        global_view: bool = False
    ) -> List[Tuple[int, float]]:
        """
        向量相似度搜索

        Args:
            tenant_id: 租户ID，提供时只搜索该租户的文档
            source_type: 文档来源类型，提供时只搜索该类型的文档
            shared_ranges: 已启用共享分类的精确 (from_tenant_id, source_type) 对
            global_view: 认证 platform_admin 全局视图；True 且 tenant_id 为 None 时
                不携带任何租户收窄条件（跨租户检索）

        Returns:
            List[(chunk_id, similarity)]
        """
        raise NotImplementedError

    async def delete_by_doc(self, doc_id: int) -> None:
        """删除文档的所有向量"""
        raise NotImplementedError

    def close(self):
        """关闭数据库连接"""
        raise NotImplementedError


class VectorDBPostgreSQL(VectorDatabase):
    """PostgreSQL + pgvector 实现

    连接管理策略：
    - 如果传入 conn 参数：使用传入的连接（调用者负责连接生命周期）
    - 如果不传 conn：每次操作从连接池获取连接（自动健康检查和重连）
    """

    def __init__(self, dimension: int = 1024, conn=None):
        self.dimension = dimension
        self._external_conn = conn is not None
        self._pool_conn = conn  # 保存传入的连接引用

        # 初始化表结构（只在首次创建时执行）
        if conn is not None:
            self._ensure_table(conn)
        else:
            # 使用连接池连接来初始化表
            pool_conn = get_pooled_connection()
            try:
                self._ensure_table(pool_conn)
            finally:
                return_pooled_connection(pool_conn)

    def _ensure_table(self, conn):
        """确保向量表存在并启用 pgvector 扩展

        表与索引均已确认存在时（进程级 once 缓存）直接返回，不在调用方业务
        事务内反复执行 DDL：CREATE TABLE/INDEX IF NOT EXISTS 会对 chunks_vec
        取锁并持有到事务提交，并发写入事务（如连续点击的 schema 入库）会互相
        阻塞直到 lock_timeout（2026-11-24 agent2「保存 schema 失败」事故）。
        """
        if self.dimension in _ensured_dimensions:
            return

        # 轻量只读探测：表与 HNSW 索引均已存在则不做任何 DDL。
        # 探测命中说明对象已持久化在库中（与本次事务是否提交无关），可安全置位
        if self._table_objects_exist(conn):
            _ensured_dimensions.add(self.dimension)
            logger.debug(f"pgvector 表已存在，跳过初始化，维度: {self.dimension}")
            return

        cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

        # 确保 pgvector 扩展已启用
        cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")

        # 创建向量表（如果不存在）
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS chunks_vec (
                chunk_id INTEGER PRIMARY KEY,
                embedding vector({self.dimension})
            )
        """)

        # 创建索引（使用 HNSW 索引以获得更好的搜索性能）
        # 注意：IF NOT EXISTS 在并发场景下仍可能触发 UniqueViolation，需捕获处理
        try:
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_chunks_vec_embedding
                ON chunks_vec USING hnsw (embedding vector_cosine_ops)
                WITH (m = 16, ef_construction = 64)
            """)
        except Exception as e:
            # 忽略索引已存在的错误（并发场景或残留索引）
            if "duplicate key" not in str(e).lower() and "already exists" not in str(e).lower():
                raise

        # 外部传入连接时不提交：调用方可能正处于业务事务中（如知识库入库单事务
        # 落三表），此处 commit 会把事务提前截断成"伪事务"（设计 §7.4 禁止）。
        # 池连接路径保持原行为（建表立即持久化）。
        if not self._external_conn:
            conn.commit()
            # 仅在 DDL 已即时持久化（池连接路径）后置位；外部连接路径的建表
            # 随调用方事务提交，事务回滚时表可能未建成，不能提前置位
            _ensured_dimensions.add(self.dimension)
        logger.info(f"PostgreSQL pgvector 表初始化完成，维度: {self.dimension}")

    def _table_objects_exist(self, conn) -> bool:
        """轻量只读探测 chunks_vec 表与 HNSW 索引是否均已存在

        使用 to_regclass（缺对象返回 NULL 不报错），只取 AccessShareLock，
        不与并发写事务冲突。
        """
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT to_regclass('public.chunks_vec') IS NOT NULL AS has_table,
                   to_regclass('public.idx_chunks_vec_embedding') IS NOT NULL AS has_index
            """
        )
        has_table, has_index = cursor.fetchone()
        return bool(has_table) and bool(has_index)

    def _get_connection(self):
        """获取数据库连接

        Returns:
            - 如果传入了外部连接：返回外部连接
            - 否则从连接池获取有效连接
        """
        if self._external_conn:
            return self._pool_conn
        return get_pooled_connection()

    async def insert(self, chunk_ids: List[int],
                     embeddings: Union[np.ndarray, List[List[float]]]) -> None:
        """批量插入向量

        psycopg2 写入是同步阻塞的，万级 chunk（大 Excel/PDF）会产生数百 MB SQL
        并持续数十秒，直接在事件循环里执行会触发 gunicorn WORKER TIMEOUT/SIGKILL，
        因此放入工作线程执行。
        """
        if not chunk_ids:
            return
        await asyncio.to_thread(self.insert_sync, chunk_ids, embeddings)

    def insert_sync(self, chunk_ids: List[int],
                    embeddings: Union[np.ndarray, List[List[float]]]) -> None:
        """同步批量插入向量（供工作线程或同步调用方直接使用）

        embeddings 支持 numpy float32 矩阵（embed_batch 新形态）或历史
        List[List[float]]。分页执行：numpy 行逐页转 Python list 再交给
        psycopg2 适配（保持与历史 list 输入完全相同的 SQL 形态），float
        对象只在单页内驻留，万级 chunk 不再整批积累 4118 万个标量。
        """
        if not chunk_ids:
            return

        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            # pgvector 使用数组格式 '[1.0, 2.0, ...]'；分页构建 + 分页执行
            rows = self._iter_embedding_rows(chunk_ids, embeddings)
            from psycopg2 import extras
            while True:
                page = list(islice(rows, _INSERT_PAGE_SIZE))
                if not page:
                    break
                extras.execute_batch(
                    cursor,
                    "INSERT INTO chunks_vec (chunk_id, embedding) VALUES (%s, %s)",
                    page,
                    page_size=len(page),
                )

            if not self._external_conn:
                conn.commit()

            logger.info(f"后端日志：插入了 {len(chunk_ids)} 个向量 (pgvector)")
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)

    @staticmethod
    def _iter_embedding_rows(chunk_ids: List[int],
                             embeddings: Union[np.ndarray, List[List[float]]]) -> Iterable[Tuple[int, list]]:
        """逐行产出 (chunk_id, python list 向量)

        numpy 输入逐行 tolist()（惰性），Python list 输入原样透传（零转换，
        与历史行为完全一致）。
        """
        if isinstance(embeddings, np.ndarray):
            if embeddings.ndim != 2 or len(chunk_ids) != embeddings.shape[0]:
                raise ValueError(
                    f"向量矩阵与 chunk_ids 数量不匹配: ids={len(chunk_ids)}, "
                    f"embeddings shape={embeddings.shape}"
                )
            for chunk_id, row in zip(chunk_ids, embeddings):
                yield chunk_id, row.tolist()
        else:
            if len(chunk_ids) != len(embeddings):
                raise ValueError(
                    f"向量与 chunk_ids 数量不匹配: ids={len(chunk_ids)}, "
                    f"embeddings={len(embeddings)}"
                )
            for chunk_id, embedding in zip(chunk_ids, embeddings):
                yield chunk_id, embedding

    async def search(
        self,
        query_embedding: List[float],
        top_k: int = 10,
        tenant_id: Optional[str] = None,
        source_type: Optional[str] = None,
        sub_categories: Optional[List[str]] = None,
        shared_ranges: Optional[List[Tuple[str, str]]] = None,
        global_view: bool = False,
        agent_id: Optional[str] = None
    ) -> List[Tuple[int, float]]:
        """向量相似度搜索（使用余弦相似度）"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            # 将查询向量转换为 vector 类型字符串
            vector_str = "[" + ",".join(str(x) for x in query_embedding) + "]"

            if tenant_id:
                # 指定租户：本租户 + 已启用共享范围 + 选中分类子树
                range_sql, range_params = build_tenant_range_conditions(
                    tenant_id, source_type, shared_ranges,
                )
                # 数据表名单过滤（排名/LIMIT 前生效）：cast 只落在数据表形态行，
                # 普通知识文档经 NOT 分支放行，避免损坏 JSON metadata 拖垮整个检索
                scope_sql, scope_params = agent_scope_document_filter_sql(agent_id, tenant_id, alias="d")
                params = [vector_str] + range_params + scope_params
                sub_cat_sql = ""
                if sub_categories:
                    sub_cat_sql = " AND d.sub_category = ANY(%s)"
                    params.append(sub_categories)
                params.append(top_k)
                # range_sql 为 OR 组合，必须整体加括号后再 AND 可见性条件，
                # 否则可见性只约束最后一个 OR 分支（本租户 deleted 文档会泄漏）
                cursor.execute(f"""
                    SELECT cv.chunk_id, cv.embedding <=> %s::vector as distance
                    FROM chunks_vec cv
                    JOIN chunks c ON cv.chunk_id = c.id
                    JOIN documents d ON c.doc_id = d.id
                    WHERE ({range_sql})
                      AND {scope_sql}{sub_cat_sql}
                      AND {build_active_document_condition("d")}
                    ORDER BY distance
                    LIMIT %s
                """, params)
            elif global_view:
                # 平台管理员全局视图（tenant_id 为 None）：跨租户检索，
                # 不携带任何租户收窄条件（无租户参数）；软删除/过期文档仍不可见
                source_type_condition = " AND d.source_type = %s" if source_type else ""
                params = [vector_str]
                if source_type:
                    params.append(source_type)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT cv.chunk_id, cv.embedding <=> %s::vector as distance
                    FROM chunks_vec cv
                    JOIN chunks c ON cv.chunk_id = c.id
                    JOIN documents d ON c.doc_id = d.id
                    WHERE 1=1{source_type_condition}
                      AND {build_active_document_condition("d")}
                    ORDER BY distance
                    LIMIT %s
                """, params)
            else:
                # 未指定租户：只查无主数据，绝不泄露其他租户数据
                source_type_condition = " AND d.source_type = %s" if source_type else ""
                params = [vector_str]
                if source_type:
                    params.append(source_type)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT cv.chunk_id, cv.embedding <=> %s::vector as distance
                    FROM chunks_vec cv
                    JOIN chunks c ON cv.chunk_id = c.id
                    JOIN documents d ON c.doc_id = d.id
                    WHERE d.tenant_id IS NULL{source_type_condition}
                      AND {build_active_document_condition("d")}
                    ORDER BY distance
                    LIMIT %s
                """, params)

            results = cursor.fetchall()

            # 将余弦距离转换为余弦相似度
            cosine_results = []
            for row in results:
                # row 是 dict: {"chunk_id": ..., "distance": ...}，对应 SELECT chunk_id, ... as distance
                distance = row["distance"]
                # 距离范围 [0, 2]，相似度 = 1 - distance/2
                similarity = max(0.0, min(1.0, 1.0 - distance / 2.0))
                cosine_results.append((row["chunk_id"], similarity))

            return cosine_results
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)

    async def delete_by_doc(self, doc_id: int) -> None:
        """删除文档的所有向量"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            cursor.execute("""
                DELETE FROM chunks_vec
                WHERE chunk_id IN (
                    SELECT id FROM chunks WHERE doc_id = %s
                )
            """, (doc_id,))

            if not self._external_conn:
                conn.commit()

            logger.info(f"后端日志：删除了文档 {doc_id} 的所有向量 (pgvector)")
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)

    def close(self):
        """关闭数据库连接

        注意：当使用连接池时不实际关闭连接（由连接池管理）
        只有使用外部传入连接时才什么都不做（由调用者管理）
        """
        # 连接由连接池管理或外部传入，无需在此关闭
        pass


def get_vector_db(dimension: int = 1024, conn=None) -> VectorDatabase:
    """获取向量数据库实例（PostgreSQL + pgvector）"""
    return VectorDBPostgreSQL(dimension=dimension, conn=conn)