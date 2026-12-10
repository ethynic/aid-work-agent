"""
混合检索器 - 向量检索 + 全文检索 + RRF 融合
PostgreSQL 版本
"""

import json
import re
from typing import List, Dict, Tuple, Optional, Any
from loguru import logger

from src.db.database import get_pooled_connection, return_pooled_connection
from src.knowledge.retriever.tenant_range import (
    build_active_document_condition,
    build_tenant_range_conditions,
)
from src.services.data_analysis.access_scope import agent_scope_document_filter_sql
import psycopg2.extras


class HybridRetriever:
    """混合检索器（向量 + FTS5 + 加权 RRF 融合）"""

    # RRF 参数：k 值越大，排名差异对分数的影响越小
    RRF_K = 60

    # 权重配置：向量检索权重 > FTS5 权重（语义匹配更准）
    VECTOR_WEIGHT = 0.7
    FTS_WEIGHT = 0.3

    # 向量检索的余弦相似度阈值（低于此值视为不相关）
    # 中文 embedding 模型对无关词汇的基线相似度约 0.3~0.4，
    # 需要设置较高阈值才能有效过滤。实测：
    #   - 完全无关查询（如"歼击机"匹配企业文档）：最高 ~0.43
    #   - 相关查询（如"差旅政策"匹配差旅文档）：通常 > 0.55
    VECTOR_SIMILARITY_THRESHOLD = 0.5

    # 最小分数阈值（RRF 原始值），低于此值的结果被过滤（第一道防线）
    MIN_SCORE_THRESHOLD = 0.003

    # 归一化后的相关度截断阈值：当结果数超过 min_keep 时，丢弃 score < 此值的低质结果
    RELEVANCE_THRESHOLD = 0.3

    # 最少保留结果数：仅用于有多条高分结果时避免截断过多
    MIN_KEEP_RESULTS = 1

    # FTS5 查询最大长度，超过则提取关键词
    FTS_QUERY_MAX_LENGTH = 30

    # 精确型号检索：产品编码（TJ1890027 / TFD2300P / 26002 等）在向量化后极易被
    # 长商品正文稀释，且 plainto_tsquery 对多词查询是 AND 语义，型号常被
    # "配套/子母砖" 等通用词拖出候选集。命中型号时单独做精确子串检索，并以
    # 高于向量+全文的组合权重进入 RRF，保证型号所在片段优先返回。
    EXACT_TOKEN_PATTERN = re.compile(
        r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,6}\d{3,}[A-Za-z0-9]*|\d{5,})(?![A-Za-z0-9])"
    )
    EXACT_TOKEN_WEIGHT = 1.5
    EXACT_TOKEN_MAX = 4
    # 表格类文档的整行可能被固定长度切分到相邻片段，命中片段前后各取一块补全上下文
    EXACT_NEIGHBOR_MAX = 4

    # 停用词表（常见但无实际意义的词）
    STOP_WORDS = {
        "的", "了", "是", "在", "有", "和", "与", "或", "等", "及",
        "这", "那", "它", "她", "他", "我", "你", "们",
        "如果", "可以", "会", "将", "被", "把", "对", "从", "到",
        "时", "当", "后", "前", "中", "上", "下", "内", "外",
        "之", "以", "于", "为", "而", "也", "但", "且",
        "一个", "这个", "那个", "什么", "如何", "怎么",
        "系统", "提示", "相关"
    }

    def __init__(
        self,
        vector_db,
        embedding_client,
        conn
    ):
        self.vector_db = vector_db
        self.embedding_client = embedding_client
        self._external_conn = conn is not None
        self._conn = conn  # 保存传入的连接引用

    def _get_connection(self):
        """获取数据库连接

        Returns:
            - 如果传入了外部连接：返回外部连接
            - 否则从连接池获取有效连接
        """
        if self._external_conn:
            return self._conn
        return get_pooled_connection()

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        user_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        source_type: Optional[str] = None,
        sub_categories: Optional[List[str]] = None,
        shared_ranges: Optional[List[Tuple[str, str]]] = None,
        global_view: bool = False,
        agent_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        混合检索（加权 RRF 融合 + 向量相似度阈值 + 相关度截断）

        Args:
            query: 用户查询
            top_k: 返回结果数量
            user_id: 用户 ID（权限控制，暂未实现）
            tenant_id: 租户ID，提供时只搜索该租户的文档
            source_type: 文档来源类型，提供时只搜索该类型的文档
            sub_categories: 直接选中分类（含其子级）的 source_type 集合，提供时只搜索这些分类的文档
            shared_ranges: 已启用共享分类的精确 (from_tenant_id, source_type) 对
            global_view: 认证 platform_admin 全局视图；True 且 tenant_id 为 None 时
                向量/全文两路均不携带租户收窄条件（跨租户检索）。
            agent_id: 可信执行身份（ToolExecutionContext 映射）。非 None 时在
                租户范围条件外 AND 数据表名单条件，排名/LIMIT 前过滤（受限表
                占前排不会挤掉可用表候选）；None 只排除非空名单记录，普通文档
                行为不变。global_view 不受该条件影响。

        Returns:
            检索结果列表
        """
        # 1. 向量检索（语义相似度，权重更高）
        self.embedding_client.reset_usage()
        query_embedding = await self.embedding_client.embed(query)
        # 累加 embedding usage 到当前 SessionRecordService（对话内检索计费）
        if getattr(self.embedding_client, "last_usage_tokens", 0) > 0:
            try:
                from src.services.session_record import SessionRecordManager
                record = SessionRecordManager.get_current_record()
                if record:
                    record.add_embedding_usage(
                        self.embedding_client.last_usage_tokens,
                        model=getattr(self.embedding_client, "model", "text-embedding-v3"),
                    )
            except Exception:
                logger.opt(exception=True).debug("Failed to record embedding usage")
        raw_vector_results = await self.vector_db.search(
            query_embedding, top_k=top_k * 3,
            tenant_id=tenant_id, source_type=source_type,
            sub_categories=sub_categories, shared_ranges=shared_ranges,
            global_view=global_view, agent_id=agent_id,
        )

        # 后端日志：输出原始向量检索结果（调优用）
        logger.debug(
            f"后端日志：[检索调优] 查询={query}, "
            f"阈值 VECTOR_SIMILARITY_THRESHOLD={self.VECTOR_SIMILARITY_THRESHOLD}, "
            f"MIN_SCORE_THRESHOLD={self.MIN_SCORE_THRESHOLD}, "
            f"RELEVANCE_THRESHOLD={self.RELEVANCE_THRESHOLD}, "
            f"MIN_KEEP_RESULTS={self.MIN_KEEP_RESULTS}"
        )
        logger.debug(
            f"后端日志：[检索调优] 步骤1-向量检索原始结果(top {len(raw_vector_results)}): "
            + ", ".join(f"(chunk_id={cid}, sim={sim:.4f})" for cid, sim in raw_vector_results[:10])
        )

        # 2. 过滤低相似度的向量结果（关键：将 L2 距离转为余弦相似度）
        vector_results = [
            (cid, sim) for cid, sim in raw_vector_results
            if sim >= self.VECTOR_SIMILARITY_THRESHOLD
        ]

        # 后端日志：步骤2-向量相似度过滤详情
        filtered_out = [(cid, sim) for cid, sim in raw_vector_results if sim < self.VECTOR_SIMILARITY_THRESHOLD]
        logger.debug(
            f"后端日志：[检索调优] 步骤2-向量相似度过滤: "
            f"原始={len(raw_vector_results)}, 通过(>={self.VECTOR_SIMILARITY_THRESHOLD})={len(vector_results)}, "
            f"过滤掉={len(filtered_out)}"
        )
        if filtered_out:
            logger.debug(
                f"后端日志：[检索调优] 被过滤的向量结果: "
                + ", ".join(f"(chunk_id={cid}, sim={sim:.4f})" for cid, sim in filtered_out[:5])
            )

        # 记录向量检索的最高相似度，用于判断是否完全无相关结果
        best_vector_sim = raw_vector_results[0][1] if raw_vector_results else 0

        # 3. FTS5 全文检索（关键词精确匹配）
        fts_query = self._preprocess_fts_query(query)
        fts_results = self._fts_search(
            fts_query, top_k=top_k * 3,
            tenant_id=tenant_id, source_type=source_type,
            sub_categories=sub_categories, shared_ranges=shared_ranges,
            global_view=global_view, agent_id=agent_id,
        )

        # 3.5 精确型号检索（命中产品编码时保证型号所在片段不被语义检索稀释）
        exact_rows = self._exact_search(
            query, top_k=top_k * 2,
            tenant_id=tenant_id, source_type=source_type,
            sub_categories=sub_categories, shared_ranges=shared_ranges,
            global_view=global_view, agent_id=agent_id,
        )
        exact_results = [(row["id"], 0.0) for row in exact_rows]
        if exact_rows:
            exact_results += [
                (cid, 0.0)
                for cid in self._neighbor_chunk_ids(
                    exact_rows, self.EXACT_NEIGHBOR_MAX,
                )
            ]
            logger.debug(
                "后端日志：[检索策略] 精确型号命中 tokens={0}, 命中片段={1}, "
                "含邻居补充={2}".format(
                    self._extract_exact_tokens(query),
                    len(exact_rows), len(exact_results),
                )
            )

        # 后端日志：步骤3-FTS5全文检索详情
        logger.debug(
            f"后端日志：[检索调优] 步骤3-FTS5检索: fts_query='{fts_query}', "
            f"结果数={len(fts_results)}"
            + (", " + ", ".join(f"(chunk_id={cid}, bm25={score:.4f})" for cid, score in fts_results[:5]) if fts_results else "")
        )

        # 4. 三路检索均无结果 → 直接返回空
        if not vector_results and not fts_results and not exact_results:
            logger.info(f"后端日志：混合检索无结果，查询={query}, 最佳向量相似度={best_vector_sim:.4f}")
            return []

        # 5. 加权 RRF 融合（精确型号单列一路，权重高于其余两路组合）
        fused = self._weighted_rrf_fusion(
            vector_results, fts_results,
            k=self.RRF_K,
            vector_weight=self.VECTOR_WEIGHT,
            fts_weight=self.FTS_WEIGHT,
            exact_results=exact_results,
            exact_weight=self.EXACT_TOKEN_WEIGHT,
        )

        # 后端日志：步骤5-RRF融合详情
        logger.debug(
            f"后端日志：[检索调优] 步骤5-RRF融合(RRF_K={self.RRF_K}, vec_w={self.VECTOR_WEIGHT}, fts_w={self.FTS_WEIGHT}, exact_w={self.EXACT_TOKEN_WEIGHT}): "
            f"融合结果数={len(fused)}"
            + ", " + ", ".join(f"(chunk_id={cid}, rrf={score:.6f})" for cid, score in fused[:10])
        )

        # 6. 应用最小分数阈值 + 取 top_k
        filtered = [(cid, score) for cid, score in fused if score >= self.MIN_SCORE_THRESHOLD]

        # 后端日志：步骤6-最小分数阈值过滤详情
        filtered_out_rrf = [(cid, score) for cid, score in fused if score < self.MIN_SCORE_THRESHOLD]
        logger.debug(
            f"后端日志：[检索调优] 步骤6-MIN_SCORE_THRESHOLD过滤(>={self.MIN_SCORE_THRESHOLD}): "
            f"融合={len(fused)}, 通过={len(filtered)}, 过滤掉={len(filtered_out_rrf)}"
        )

        if not filtered:
            logger.info(f"后端日志：混合检索阈值过滤后无结果，查询={query}, 最佳向量相似度={best_vector_sim:.4f}")
            return []

        # 7. 归一化分数到 0-1 区间
        normalized = self._normalize_scores(filtered[:top_k])

        # 后端日志：步骤7-归一化详情
        if filtered:
            raw_max = filtered[0][1] if filtered else 0
            raw_min = filtered[-1][1] if filtered else 0
            norm_details = ", ".join(
                f"(chunk_id={cid}, raw={raw_score:.6f}, norm={norm_score:.4f})"
                for (cid, raw_score), (_, norm_score) in zip(filtered[:top_k], normalized[:10])
            )
            logger.debug(
                f"后端日志：[检索调优] 步骤7-归一化(min-max): "
                f"原始分数范围=[{raw_min:.6f}, {raw_max:.6f}], 归一化后: {norm_details}"
            )

        # 8. 相关度截断：保留前 min_keep 个 + 高分结果；精确型号命中不参与截断
        # （min-max 归一化会把靠后的精确命中压到阈值以下，如产品详情 + 型号明细表）
        exact_ids = {cid for cid, _ in exact_results}
        final_results = [
            (cid, score) for rank, (cid, score) in enumerate(normalized)
            if cid in exact_ids
            or rank < self.MIN_KEEP_RESULTS
            or score >= self.RELEVANCE_THRESHOLD
        ]

        # 后端日志：步骤8-相关度截断详情
        truncated = [
            (cid, score) for rank, (cid, score) in enumerate(normalized)
            if rank >= self.MIN_KEEP_RESULTS
            and score < self.RELEVANCE_THRESHOLD
            and cid not in exact_ids
        ]
        logger.debug(
            f"后端日志：[检索调优] 步骤8-RELEVANCE_THRESHOLD截断(>={self.RELEVANCE_THRESHOLD}, min_keep={self.MIN_KEEP_RESULTS}): "
            f"归一化后={len(normalized)}, 最终保留={len(final_results)}, 被截断={len(truncated)}"
        )
        if truncated:
            logger.debug(
                f"后端日志：[检索调优] 被截断的低分结果: "
                + ", ".join(f"(chunk_id={cid}, norm_score={score:.4f})" for cid, score in truncated)
            )

        # 9. 构建完整结果
        results = self._build_results(final_results)

        logger.info(
            f"后端日志：混合检索完成，查询={query}, "
            f"向量结果(原始/过滤后)={len(raw_vector_results)}/{len(vector_results)}, "
            f"FTS结果={len(fts_results)}, "
            f"融合后={len(fused)}, 过滤后={len(results)}, "
            f"最佳向量相似度={best_vector_sim:.4f} (阈值={self.VECTOR_SIMILARITY_THRESHOLD})"
        )
        return results

    @staticmethod
    def _preprocess_fts_query(query: str) -> str:
        """
        FTS5 查询预处理

        - 长句提取关键词（去除停用词、短词）
        - 短查询保持原样
        """
        if len(query) <= HybridRetriever.FTS_QUERY_MAX_LENGTH:
            return query

        # 提取中文词汇（2字及以上），过滤停用词和短词
        words = re.findall(r'[\u4e00-\u9fa5]{2,}', query)
        keywords = [w for w in words if w not in HybridRetriever.STOP_WORDS]

        if not keywords:
            # 回退到原始查询
            return query

        # 用 OR 连接关键词（FTS5 语法：匹配任一关键词即可）
        return " OR ".join(keywords)

    @classmethod
    def _extract_exact_tokens(cls, query: str) -> List[str]:
        """提取查询中的产品型号/编码（去重、大写、限量）"""
        tokens: List[str] = []
        for match in cls.EXACT_TOKEN_PATTERN.finditer(query or ""):
            token = match.group(0).upper()
            if token not in tokens:
                tokens.append(token)
            if len(tokens) >= cls.EXACT_TOKEN_MAX:
                break
        return tokens

    def _exact_search(
        self,
        query: str,
        top_k: int,
        tenant_id: Optional[str] = None,
        source_type: Optional[str] = None,
        sub_categories: Optional[List[str]] = None,
        shared_ranges: Optional[List[Tuple[str, str]]] = None,
        global_view: bool = False,
        agent_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """精确型号子串检索，返回命中片段（含 doc_id/chunk_index 供邻居补全）"""
        tokens = self._extract_exact_tokens(query)
        if not tokens:
            return []

        # tokens 只含 [A-Z0-9]，不含 LIKE 通配符，可直接构造 pattern
        patterns = [f"%{token}%" for token in tokens]
        hit_exprs = " + ".join(
            ["(CASE WHEN c.text ILIKE %s THEN 1 ELSE 0 END)"] * len(patterns)
        )
        # 参数顺序按 SQL 文本占位符出现顺序：SELECT 中的每个 CASE pattern 在
        # WHERE 的 ILIKE ANY 之前，故先展开 patterns，再放整个数组
        params: List[Any] = list(patterns) + [patterns]

        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            if tenant_id:
                range_sql, range_params = build_tenant_range_conditions(
                    tenant_id, source_type, shared_ranges,
                )
                scope_sql, scope_params = agent_scope_document_filter_sql(
                    agent_id, tenant_id, alias="d",
                )
                params += range_params + scope_params
                sub_cat_sql = ""
                if sub_categories:
                    sub_cat_sql = " AND d.sub_category = ANY(%s)"
                    params.append(sub_categories)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT c.id, c.doc_id, c.chunk_index, d.title AS doc_title, ({hit_exprs}) AS hits
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.text ILIKE ANY(%s::text[])
                      AND ({range_sql})
                      AND {scope_sql}{sub_cat_sql}
                      AND {build_active_document_condition("d")}
                    ORDER BY hits DESC, c.doc_id, c.chunk_index
                    LIMIT %s
                """, params)
            elif global_view:
                source_type_condition = " AND d.source_type = %s" if source_type else ""
                if source_type:
                    params.append(source_type)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT c.id, c.doc_id, c.chunk_index, d.title AS doc_title, ({hit_exprs}) AS hits
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.text ILIKE ANY(%s::text[]){source_type_condition}
                      AND {build_active_document_condition("d")}
                    ORDER BY hits DESC, c.doc_id, c.chunk_index
                    LIMIT %s
                """, params)
            else:
                source_type_condition = " AND d.source_type = %s" if source_type else ""
                if source_type:
                    params.append(source_type)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT c.id, c.doc_id, c.chunk_index, d.title AS doc_title, ({hit_exprs}) AS hits
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.text ILIKE ANY(%s::text[])
                      AND d.tenant_id IS NULL{source_type_condition}
                      AND {build_active_document_condition("d")}
                    ORDER BY hits DESC, c.doc_id, c.chunk_index
                    LIMIT %s
                """, params)

            rows = [dict(row) for row in cursor.fetchall()]
            # 标题即型号的片段（产品详情页）优先，其次按 token 命中数、文档顺序
            for row in rows:
                title = (row.get("doc_title") or "").upper()
                row["_title_hits"] = sum(1 for token in tokens if token in title)
            rows.sort(key=lambda row: (-row["_title_hits"], -row["hits"], row["doc_id"], row["chunk_index"]))
            return rows
        except Exception as e:
            logger.warning(f"后端日志：精确型号检索失败: {e}")
            return []
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)

    def _neighbor_chunk_ids(
        self,
        exact_rows: List[Dict[str, Any]],
        max_extra: int,
    ) -> List[int]:
        """补全精确命中片段的前后相邻片段（表格整行可能跨块切断）"""
        if not exact_rows or max_extra <= 0:
            return []

        hit_ids = {row["id"] for row in exact_rows}
        pairs: List[Tuple[int, int]] = []
        for row in exact_rows:
            doc_id = row["doc_id"]
            chunk_index = row["chunk_index"]
            if chunk_index > 0:
                pairs.append((doc_id, chunk_index - 1))
            pairs.append((doc_id, chunk_index + 1))

        # 去重并保持命中顺序，避免相邻对重复查询
        seen = set()
        unique_pairs = []
        for pair in pairs:
            if pair not in seen:
                seen.add(pair)
                unique_pairs.append(pair)
        if not unique_pairs:
            return []

        placeholders = ",".join(["(%s,%s)"] * len(unique_pairs))
        params: List[Any] = [v for pair in unique_pairs for v in pair]

        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute(
                f"SELECT id, doc_id, chunk_index FROM chunks "
                f"WHERE (doc_id, chunk_index) IN ({placeholders})",
                params,
            )
            rows = cursor.fetchall()
        except Exception as e:
            logger.warning(f"后端日志：精确命中邻居片段查询失败: {e}")
            return []
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)

        order = {pair: idx for idx, pair in enumerate(unique_pairs)}
        rows = sorted(
            (row for row in rows if row["id"] not in hit_ids),
            key=lambda row: order.get((row["doc_id"], row["chunk_index"]), len(order)),
        )
        return [row["id"] for row in rows[:max_extra]]

    def _fts_search(self, query: str, top_k: int, tenant_id: Optional[str] = None, source_type: Optional[str] = None, sub_categories: Optional[List[str]] = None, shared_ranges: Optional[List[Tuple[str, str]]] = None, global_view: bool = False, agent_id: Optional[str] = None) -> List[Tuple[int, float]]:
        """全文检索（PostgreSQL tsvector）"""
        return self._postgres_fts_search(
            query, top_k,
            tenant_id=tenant_id, source_type=source_type,
            sub_categories=sub_categories, shared_ranges=shared_ranges,
            global_view=global_view, agent_id=agent_id,
        )

    def _postgres_fts_search(self, query: str, top_k: int, tenant_id: Optional[str] = None, source_type: Optional[str] = None, sub_categories: Optional[List[str]] = None, shared_ranges: Optional[List[Tuple[str, str]]] = None, global_view: bool = False, agent_id: Optional[str] = None) -> List[Tuple[int, float]]:
        """PostgreSQL 全文检索（使用 tsvector + tsquery）"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

            # 预处理查询：将空格替换为 |（OR 语义）以支持多关键词
            processed_query = self._preprocess_fts_query(query)

            if tenant_id:
                # 多租户模式：JOIN documents 过滤本租户 + 已启用共享范围 + 选中分类子树
                range_sql, range_params = build_tenant_range_conditions(
                    tenant_id, source_type, shared_ranges,
                )
                # 数据表名单过滤（排名/LIMIT 前生效）：cast 只落在数据表形态行，
                # 普通知识文档经 NOT 分支放行，避免损坏 JSON metadata 拖垮整个检索
                scope_sql, scope_params = agent_scope_document_filter_sql(agent_id, tenant_id, alias="d")
                params = [processed_query, processed_query] + range_params + scope_params
                sub_cat_sql = ""
                if sub_categories:
                    sub_cat_sql = " AND d.sub_category = ANY(%s)"
                    params.append(sub_categories)
                params.append(top_k)
                # range_sql 为 OR 组合，必须整体加括号后再 AND 可见性条件，
                # 否则可见性只约束最后一个 OR 分支（本租户 deleted 文档会泄漏）
                cursor.execute(f"""
                    SELECT c.id, ts_rank(c.text_vec, plainto_tsquery(%s)) as score
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.text_vec @@ plainto_tsquery(%s)
                      AND ({range_sql})
                      AND {scope_sql}{sub_cat_sql}
                      AND {build_active_document_condition("d")}
                    ORDER BY score DESC
                    LIMIT %s
                """, params)
            elif global_view:
                # 平台管理员全局视图（tenant_id 为 None）：跨租户检索，
                # 不携带任何租户收窄条件（无租户参数）；软删除/过期文档仍不可见
                source_type_condition = " AND d.source_type = %s" if source_type else ""
                params = [processed_query, processed_query]
                if source_type:
                    params.append(source_type)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT c.id, ts_rank(c.text_vec, plainto_tsquery(%s)) as score
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.text_vec @@ plainto_tsquery(%s){source_type_condition}
                      AND {build_active_document_condition("d")}
                    ORDER BY score DESC
                    LIMIT %s
                """, params)
            else:
                # 未指定租户：只查无主数据，绝不泄露其他租户数据
                source_type_condition = " AND d.source_type = %s" if source_type else ""
                params = [processed_query, processed_query]
                if source_type:
                    params.append(source_type)
                params.append(top_k)
                cursor.execute(f"""
                    SELECT c.id, ts_rank(c.text_vec, plainto_tsquery(%s)) as score
                    FROM chunks c
                    JOIN documents d ON c.doc_id = d.id
                    WHERE c.text_vec @@ plainto_tsquery(%s)
                      AND d.tenant_id IS NULL{source_type_condition}
                      AND {build_active_document_condition("d")}
                    ORDER BY score DESC
                    LIMIT %s
                """, params)

            results = cursor.fetchall()
            # row 是 dict: {"id": ..., "score": ...}，对应 SELECT c.id, ... as score
            # ts_rank 返回的是排名分数，越大越相关
            # 转换为负数以便与 BM25 分数格式一致（越小越相关）
            return [(row["id"], -row["score"]) for row in results if row["score"] > 0]
        except Exception as e:
            logger.warning(f"后端日志：PostgreSQL 全文检索失败: {e}")
            return []
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)

    @staticmethod
    def _weighted_rrf_fusion(
        vector_results: List[Tuple[int, float]],
        fts_results: List[Tuple[int, float]],
        k: int = 60,
        vector_weight: float = 0.7,
        fts_weight: float = 0.3,
        exact_results: Optional[List[Tuple[int, float]]] = None,
        exact_weight: float = 0.0,
    ) -> List[Tuple[int, float]]:
        """
        加权 RRF（Reciprocal Rank Fusion）融合

        Args:
            vector_results: [(chunk_id, similarity), ...] 来自向量检索
            fts_results: [(chunk_id, bm25_score), ...] 来自 FTS5 检索
            k: RRF 参数（通常 60）
            vector_weight: 向量检索权重（0-1）
            fts_weight: FTS5 权重（0-1）
            exact_results: [(chunk_id, _), ...] 精确型号命中片段
            exact_weight: 精确型号权重；大于其余权重之和时保证命中片段排在前面

        Returns:
            [(chunk_id, fused_score), ...]
        """
        scores: Dict[int, float] = {}

        # 向量检索：按排名计算分数，乘以权重
        for rank, (chunk_id, _) in enumerate(vector_results):
            rrf_score = 1 / (k + rank + 1)
            scores[chunk_id] = scores.get(chunk_id, 0) + rrf_score * vector_weight

        # FTS5 检索：按排名计算分数，乘以权重
        for rank, (chunk_id, _) in enumerate(fts_results):
            rrf_score = 1 / (k + rank + 1)
            scores[chunk_id] = scores.get(chunk_id, 0) + rrf_score * fts_weight

        # 精确型号检索：命中片段优先
        for rank, (chunk_id, _) in enumerate(exact_results or []):
            rrf_score = 1 / (k + rank + 1)
            scores[chunk_id] = scores.get(chunk_id, 0) + rrf_score * exact_weight

        # 按融合分数排序
        sorted_results = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        return sorted_results

    @staticmethod
    def _normalize_scores(results: List[Tuple[int, float]]) -> List[Tuple[int, float]]:
        """
        归一化分数到 0-1 区间

        使用 min-max 归一化，使分数更直观
        """
        if not results:
            return results

        if len(results) == 1:
            return [(results[0][0], 1.0)]

        max_score = results[0][1]
        min_score = results[-1][1]

        if max_score == min_score:
            # 所有分数相同，统一归一化为中间值
            return [(cid, 0.5) for cid, _ in results]

        normalized = [
            (cid, (score - min_score) / (max_score - min_score))
            for cid, score in results
        ]
        return normalized

    def _build_results(self, fused: List[Tuple[int, float]]) -> List[Dict[str, Any]]:
        """构建完整的检索结果"""
        if not fused:
            return []

        chunk_ids = [chunk_id for chunk_id, _ in fused]
        placeholder = "%s"
        placeholders = ','.join([placeholder] * len(chunk_ids))

        conn = self._get_connection()
        try:
            cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cursor.execute(f"""
                SELECT id, doc_id, chunk_index, text, tokens, metadata
                FROM chunks
                WHERE id IN ({placeholders})
            """, chunk_ids)

            rows = cursor.fetchall()

            # 按 fused 顺序排序
            # row 是 dict: {"id": ..., "doc_id": ..., "text": ..., "tokens": ..., "metadata": ...}
            id_to_row = {row["id"]: row for row in rows}
            results = []

            for chunk_id, score in fused:
                row = id_to_row.get(chunk_id)
                if row:
                    metadata = json.loads(row["metadata"]) if row["metadata"] else {}
                    results.append({
                        "chunk_id": row["id"],
                        "doc_id": row["doc_id"],
                        "chunk_index": row["chunk_index"],
                        "text": row["text"],
                        "tokens": row["tokens"],
                        "metadata": metadata,
                        "score": score
                    })

            return results
        finally:
            if not self._external_conn:
                return_pooled_connection(conn)
