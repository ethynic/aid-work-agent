"""
知识库服务 - 文档上传、解析、向量化的业务逻辑
"""

import asyncio
import os
import json
import uuid
from contextlib import closing
from pathlib import Path
from typing import Callable, Optional, List, Dict, Any, Tuple

import numpy as np
from loguru import logger
from psycopg2 import extras as pg_extras

from src.core.text_sanitizer import sanitize_text
from src.knowledge.parsers.parser_factory import parser_factory
from src.knowledge.parsers import DocumentParseError
from src.knowledge.chunker import TextChunker
from src.knowledge.retriever.tenant_range import (
    attach_owner_metadata,
    build_active_document_condition,
    build_tenant_range_conditions,
)
from src.services.data_analysis.access_scope import agent_scope_document_filter_sql
from src.knowledge.embedding.embedding_client import TextEmbeddingV3Client, sanitize_error_info
from src.knowledge.vector_db.vector_db import get_vector_db
from src.config.settings import settings
from src.db.database import get_db_connection
from src.db.models import ChatRecordDB, generate_record_id
from src.db.subagent_knowledge_source_db import SubagentKnowledgeSourceDB
from src.services.billing import (
    calculate_credit_cost_with_breakdown,
    calculate_embedding_credit_cost_with_breakdown,
)


class KnowledgeBaseService:
    """知识库服务"""

    def __init__(self):
        self.chunk_size = getattr(settings, 'knowledge_chunk_size', 512)
        self.chunk_overlap = getattr(settings, 'knowledge_chunk_overlap', 64)
        self.chunker = TextChunker(
            chunk_size=self.chunk_size,
            overlap=self.chunk_overlap
        )
        # LLM 网关（懒加载）
        self._llm_gateway = None
        # 最近一次文档摘要 LLM 调用的 usage（供 upload_document 接入计费）
        self._last_summary_usage: Optional[Dict[str, Any]] = None

    @property
    def llm_gateway(self):
        """获取 LLM 网关实例（懒加载，共享进程级单例）"""
        if self._llm_gateway is None:
            from src.llm.gateway import llm_gateway
            self._llm_gateway = llm_gateway
        return self._llm_gateway

    async def generate_summary(self, text: str, title: str, max_length: int = 300) -> str:
        """
        调用 LLM 生成文档摘要

        Args:
            text: 文档原文
            title: 文档标题
            max_length: 摘要最大长度（字符）

        Returns:
            文档摘要字符串
        """
        if not text or not text.strip():
            self._last_summary_usage = None
            return ""

        # 限制输入文本长度，避免超出 LLM 上下文限制
        # 取前 5000 字符（大约 1250 tokens）用于生成摘要
        truncated_text = text[:5000]
        if len(text) > 5000:
            truncated_text += "..."

        prompt = f"""请为以下文档生成一个简洁的中文摘要，不超过 {max_length} 个字符。

文档标题: {title}

文档内容:
{truncated_text}

要求:
1. 准确概括文档的核心内容
2. 语言简洁通顺
3. 不要包含"摘要"、"本文"等字样
4. 直接输出摘要内容，不需要其他说明
"""

        # 走 lite 通道：lite 通道自动对三通道加关思考参数（主链路思考开启时，
        # 思考 token 会吃掉 max_tokens=500 预算导致 content 为空、摘要静默丢失）
        try:
            response = await self.llm_gateway.chat_lite(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=500
            )
            self._last_summary_usage = response.get("usage") if isinstance(response, dict) else None
            summary = response.get("content", "") or ""
            if not summary.strip():
                logger.warning(
                    "生成文档摘要返回空内容（title={t}, finish_reason={fr}）",
                    t=title,
                    fr=(response.get("finish_reason") if isinstance(response, dict) else None),
                )
            return summary.strip()
        except Exception as e:
            logger.warning(f"生成文档摘要失败: {e}")
            self._last_summary_usage = None
            return ""

    def _record_knowledge_embedding_billing(
        self,
        tenant_id: Optional[str],
        user_id: Optional[str],
        doc_id: int,
        file_filename: str,
        embedding_tokens: int,
        summary_usage: Optional[Dict[str, Any]],
        *,
        source_type: str = "knowledge_embedding",
        user_message_prefix: str = "知识库文档向量化+摘要",
        cursor=None,
    ) -> Optional[Dict[str, Any]]:
        """知识库文档处理独立计费（默认 source_type=knowledge_embedding）

        包含两部分：
        - embedding_tokens: 文档向量化消耗（按 token 计费，calculate_embedding_credit_cost）
        - summary_usage: 摘要 LLM 调用消耗（按 token 计费，calculate_credit_cost）

        合并为一条 chat_records，usage_breakdown 记录分项明细。

        source_type/user_message_prefix 供外部内容源（如公众号同步
        wechat_mp_embedding）复用本链路；默认值与原行为完全一致。
        Returns: ChatRecordDB.create 的记录（含 record_id/credit_cost）；
            无用量或落库失败返回 None（调用方无法区分失败阶段时按 unknown 处理）。
        """
        # Embedding 积分
        emb_bd: Dict[str, Any] = {}
        try:
            embedding_credit, emb_bd = calculate_embedding_credit_cost_with_breakdown(
                embedding_tokens=embedding_tokens,
            )
        except Exception as e:
            logger.error(f"embedding 计费计算失败，降级为 0: {e}")
            embedding_credit = 0.0
            emb_bd = {}

        # 摘要 LLM 积分
        prompt_tokens = 0
        completion_tokens = 0
        total_tokens = 0
        cached_input_tokens = 0
        cache_creation_input_tokens = 0
        llm_model = None
        llm_credit = 0.0
        if summary_usage:
            prompt_tokens = int(summary_usage.get("prompt_tokens", 0) or 0)
            completion_tokens = int(summary_usage.get("completion_tokens", 0) or 0)
            total_tokens = int(summary_usage.get("total_tokens", 0) or 0)
            cached_input_tokens = int(summary_usage.get("cached_tokens", 0) or 0)
            cache_creation_input_tokens = int(summary_usage.get("cache_creation_tokens", 0) or 0)
            # 知识库摘要走 lite 通道，计费按 lite 模型
            try:
                llm_model = settings.llm.get_lite_target()[1] or "qwen3.8-flash"
            except Exception:
                llm_model = "qwen3.8-flash"
            chat_bd: Dict[str, Any] = {}
            try:
                llm_credit, chat_bd = calculate_credit_cost_with_breakdown(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    model=llm_model,
                    cached_input_tokens=cached_input_tokens,
                    cache_creation_input_tokens=cache_creation_input_tokens,
                )
            except Exception as e:
                logger.error(f"摘要 LLM 计费计算失败，降级为 0: {e}")
                llm_credit = 0.0
                chat_bd = {}

        total_credit = round(embedding_credit + llm_credit, 2)
        if total_credit <= 0 and embedding_tokens == 0 and total_tokens == 0:
            return None  # 无任何用量，不写空记录

        usage_breakdown: Dict[str, Any] = {
            "embedding": {
                "tokens": embedding_tokens,
                "model": "text-embedding-v3",
                "credit": round(embedding_credit, 2),
            },
        }
        if emb_bd:
            usage_breakdown["embedding"].update({
                "unit_price_per_m": emb_bd.get("unit_price_per_m"),
                "usage_factor": emb_bd.get("usage_factor"),
            })
        if summary_usage:
            usage_breakdown["summary_llm"] = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cached_input_tokens": cached_input_tokens,
                "total_tokens": total_tokens,
                "model": llm_model,
                "credit": round(llm_credit, 2),
            }
            if chat_bd:
                usage_breakdown["summary_llm"].update({
                    "non_cached_input_tokens": chat_bd.get("non_cached_input_tokens", 0),
                    "unit_prices": chat_bd.get("unit_prices", {}),
                    "usage_factor": chat_bd.get("usage_factor"),
                    "credits": chat_bd.get("credits", {}),
                })

        fields = dict(
            session_id=f"{source_type}_{doc_id}",
            tenant_id=tenant_id,
            user_id=user_id,
            user_message=f"{user_message_prefix}: {file_filename}",
            assistant_message=None,
            total_token_count=total_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cached_input_tokens=cached_input_tokens,
            model=llm_model,
            provider="qwen",
            source_type=source_type,
            credit_cost=total_credit,
            embedding_tokens=embedding_tokens,
            usage_breakdown=usage_breakdown,
            status="completed",
        )
        if cursor is not None:
            record = ChatRecordDB.create_in_tx(cursor, generate_record_id(), **fields)
            if total_credit > 0 and not ChatRecordDB.debit_in_tx(cursor, tenant_id, total_credit):
                raise RuntimeError("知识库计费租户不存在")
            return record
        record = ChatRecordDB.create(**fields)
        logger.info(
            f"知识库文档计费: doc_id={doc_id}, tenant={tenant_id}, "
            f"embedding_tokens={embedding_tokens}, llm_tokens={total_tokens}, "
            f"credit={total_credit} (embedding={embedding_credit}, llm={llm_credit})"
        )
        return record

    def _get_upload_path(self, tenant_id: Optional[str] = None) -> Path:
        """获取知识库文档上传路径
        有租户: storage/tenants/{tenant_id}/knowledge/
        无租户: storage/tenants/_anonymous/knowledge/
        """
        from src.core.storage import ensure_tenant_storage_dir
        tid = tenant_id or "_anonymous"
        return Path(ensure_tenant_storage_dir(tid, "knowledge"))

    def _get_db_connection(self):
        """获取数据库连接（使用统一的数据库连接管理）"""
        return get_db_connection()

    @staticmethod
    def _collect_subtree_source_types(rows: List[Dict[str, Any]], category_source_type: str) -> List[str]:
        """给定分类行（含 id/source_type/parent_id），返回 category_source_type 自身 + 所有后代 source_type。
        内存建树后 DFS 收集，供 list_categories / list_documents / count_documents 共用，保证三处语义一致。"""
        children = {}  # parent_id -> [child_id]
        source_type_by_id = {}
        target_id = None
        for r in rows:
            source_type_by_id[r["id"]] = r["source_type"]
            children.setdefault(r["parent_id"], []).append(r["id"])
            if r["source_type"] == category_source_type:
                target_id = r["id"]
        # source_type 租户内唯一，命中不到说明该分类不存在（可能被删除），退化为仅自身
        if target_id is None:
            return [category_source_type]
        result = [category_source_type]
        stack = list(children.get(target_id, []))
        while stack:
            cid = stack.pop()
            result.append(source_type_by_id[cid])
            stack.extend(children.get(cid, []))
        return result

    def _get_category_subtree_source_types(self, tenant_id: str, category_source_type: str) -> List[str]:
        """返回 category_source_type 自身 + 其所有后代分类的 source_type 列表。
        供 list_categories / list_documents / count_documents 共用，保证三处语义一致。
        实现：一次 SELECT 该租户全部分类 (source_type, parent_id)，内存建树后 DFS 收集后代。"""
        with self._get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, source_type, parent_id FROM knowledge_categories WHERE tenant_id = %s",
                (tenant_id,)
            )
            rows = cursor.fetchall()
        return self._collect_subtree_source_types(rows, category_source_type)

    def _validate_sub_category(self, tenant_id: str, source_type: Optional[str], sub_category: Optional[str]) -> None:
        """校验 sub_category 归属：对应分类必须存在、同租户、非顶级分类，
        且其祖先根分类的 source_type 等于入参 source_type（source_type 恒为顶级分类代号）。
        无效时抛 ValueError，供 upload_document / move_documents 复用。"""
        if not sub_category:
            return
        with self._get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT source_type, parent_id FROM knowledge_categories WHERE source_type = %s AND tenant_id = %s",
                (sub_category, tenant_id)
            )
            cat = cur.fetchone()
            if not cat:
                raise ValueError("子分类不存在")
            if cat["parent_id"] is None:
                # source_type 租户内全局唯一，命中顶级分类说明 sub_category 传了顶级分类自身
                raise ValueError("所选分类是顶级分类，不能作为子分类")
            root_source_type = cat["source_type"]
            parent_id = cat["parent_id"]
            depth = 0
            while parent_id is not None and depth < 100:
                cur.execute(
                    "SELECT source_type, parent_id FROM knowledge_categories WHERE id = %s AND tenant_id = %s",
                    (parent_id, tenant_id)
                )
                parent = cur.fetchone()
                if not parent:
                    raise ValueError("子分类层级异常")
                root_source_type = parent["source_type"]
                parent_id = parent["parent_id"]
                depth += 1
        if not source_type:
            raise ValueError("选择子分类时必须同时选择顶级分类")
        if source_type != root_source_type:
            raise ValueError("子分类不属于所选顶级分类")

    # ========== 分类管理 ==========

    def list_categories(self, tenant_id: str) -> List[Dict[str, Any]]:
        """获取分类列表，含文档数统计。返回扁平结构（含 parent_id），树形由前端组装。
        文档数统计：每级分类 = 其下所有子级（含自身）的文档总数，与列表过滤语义一致。"""
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT kc.id, kc.source_type, kc.display_name, kc.parent_id, kc.created_at
                    FROM knowledge_categories kc
                    WHERE kc.tenant_id = %s
                    ORDER BY kc.created_at ASC
                """, (tenant_id,))
                rows = cursor.fetchall()
                # 文档按 (source_type, sub_category) 分组计数，供内存统计，替代逐分类子查询
                # 软删除文档不计入（与 list_documents/count_documents 默认口径一致）
                cursor.execute("""
                    SELECT source_type, sub_category, COUNT(*) AS cnt
                    FROM documents
                    WHERE tenant_id = %s AND status = 'active'
                    GROUP BY source_type, sub_category
                """, (tenant_id,))
                doc_rows = cursor.fetchall()

            source_type_count = {}   # source_type -> 文档总数（顶级分类口径）
            sub_category_count = {}  # sub_category -> 直接归属文档数
            for dr in doc_rows:
                source_type_count[dr["source_type"]] = source_type_count.get(dr["source_type"], 0) + dr["cnt"]
                sc = dr["sub_category"]
                if sc:
                    sub_category_count[sc] = sub_category_count.get(sc, 0) + dr["cnt"]

            result = []
            for row in rows:
                d = dict(row)
                if d["parent_id"] is None:
                    # 顶级分类：该 source_type 全部文档（子级文档 source_type 恒为顶级，天然包含）
                    d["document_count"] = source_type_count.get(d["source_type"], 0)
                else:
                    # 子分类：自身 + 所有后代分类的 sub_category 文档数之和
                    subtree = self._collect_subtree_source_types(rows, d["source_type"])
                    d["document_count"] = sum(sub_category_count.get(s, 0) for s in subtree)
                if d.get("created_at"):
                    d["created_at"] = d["created_at"].isoformat()
                result.append(d)
            return result
        except Exception as e:
            logger.opt(exception=True).error(f"获取分类列表失败: {e}")
            return []

    def create_category(self, tenant_id: str, source_type: Optional[str] = None, display_name: Optional[str] = None, parent_id: Optional[int] = None) -> Dict[str, Any]:
        """创建分类，parent_id 非空时创建为子分类；source_type 为空时自动生成唯一代号"""
        import re
        if source_type is not None:
            if not re.match(r'^[a-z][a-z0-9_-]*$', source_type):
                return {"success": False, "error": "source_type 格式错误，仅允许小写字母开头，后续为小写字母、数字、下划线或连字符"}
        else:
            source_type = f"k_{uuid.uuid4().hex[:12]}"
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                if parent_id is not None:
                    cursor.execute(
                        "SELECT id FROM knowledge_categories WHERE id = %s AND tenant_id = %s",
                        (parent_id, tenant_id)
                    )
                    if not cursor.fetchone():
                        return {"success": False, "error": "父分类不存在", "status": 404}
                category_uuid = f"kc_{uuid.uuid4().hex[:12]}"
                cursor.execute("""
                    INSERT INTO knowledge_categories (tenant_id, source_type, display_name, parent_id, uuid)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, created_at
                """, (tenant_id, source_type, display_name or source_type, parent_id, category_uuid))
                row = cursor.fetchone()
                conn.commit()
                d = dict(row)
                if d.get("created_at"):
                    d["created_at"] = d["created_at"].isoformat()
                return {
                    "success": True,
                    "id": d["id"],
                    "source_type": source_type,
                    "display_name": display_name or source_type,
                    "parent_id": parent_id,
                    "created_at": d.get("created_at", "")
                }
        except Exception as e:
            err = str(e)
            if "unique" in err.lower() or "duplicate" in err.lower():
                return {"success": False, "error": "该代号已存在", "status": 409}
            logger.opt(exception=True).error(f"创建分类失败: {e}")
            return {"success": False, "error": "创建分类失败"}

    def update_category(self, category_id: int, tenant_id: str, display_name: str) -> Dict[str, Any]:
        """更新分类名称"""
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE knowledge_categories SET display_name = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND tenant_id = %s
                """, (display_name, category_id, tenant_id))
                if cursor.rowcount == 0:
                    return {"success": False, "error": "分类不存在"}
                conn.commit()
                return {"success": True}
        except Exception as e:
            logger.opt(exception=True).error(f"更新分类失败: {e}")
            return {"success": False, "error": "更新分类失败"}

    def move_category(self, category_id: int, tenant_id: str, target_parent_id: int) -> Dict[str, Any]:
        """移动子分类到目标父分类下（顶级分类不可移动）。
        规则：顶级分类的 source_type 是 documents.source_type 与授权配置的锚点，禁止移动；
        目标不能是自身或其子孙；跨顶级移动时子树文档的 source_type（恒存顶级代号）批量回填为新顶级代号。
        返回 {success, moved_documents}；moved_documents 为跨顶级回填的文档数（同顶级移动为 0）。"""
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, source_type, parent_id FROM knowledge_categories WHERE tenant_id = %s",
                    (tenant_id,)
                )
                rows = cursor.fetchall()
                by_id = {r["id"]: r for r in rows}
                cat = by_id.get(category_id)
                if not cat:
                    return {"success": False, "error": "分类不存在", "status": 404}
                if cat["parent_id"] is None:
                    return {"success": False, "error": "顶级分类不可移动", "status": 400}
                target = by_id.get(target_parent_id)
                if not target:
                    return {"success": False, "error": "目标父分类不存在", "status": 404}
                if target["id"] == cat["id"]:
                    return {"success": False, "error": "目标父分类不能是当前分类自身", "status": 400}
                # 沿目标父分类向上走祖先链，命中当前分类说明目标位于其子树内
                walk_id = target["id"]
                depth = 0
                while walk_id is not None and depth < 100:
                    if walk_id == cat["id"]:
                        return {"success": False, "error": "目标父分类不能是当前分类的子分类", "status": 400}
                    walk_row = by_id.get(walk_id)
                    if not walk_row:
                        return {"success": False, "error": "子分类层级异常（父分类记录缺失）", "status": 400}
                    walk_id = walk_row["parent_id"]
                    depth += 1

                def _root_source_type(start_id: int) -> str:
                    node = by_id[start_id]
                    depth = 0
                    while node["parent_id"] is not None and depth < 100:
                        node = by_id[node["parent_id"]]
                        depth += 1
                    return node["source_type"]

                old_root = _root_source_type(cat["parent_id"])
                new_root = _root_source_type(target["id"])

                children = {}  # parent_id -> [child_id]
                for r in rows:
                    children.setdefault(r["parent_id"], []).append(r["id"])
                subtree_codes = [cat["source_type"]]
                stack = list(children.get(cat["id"], []))
                while stack:
                    cid = stack.pop()
                    subtree_codes.append(by_id[cid]["source_type"])
                    stack.extend(children.get(cid, []))

                cursor.execute("""
                    UPDATE knowledge_categories SET parent_id = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND tenant_id = %s
                """, (target_parent_id, category_id, tenant_id))
                if cursor.rowcount == 0:
                    return {"success": False, "error": "分类不存在"}
                moved_documents = 0
                if old_root != new_root:
                    # documents.source_type 恒存顶级分类代号，子树内文档（sub_category 指向子树内分类代号）需回填
                    cursor.execute(
                        "UPDATE documents SET source_type = %s, updated_at = CURRENT_TIMESTAMP "
                        "WHERE tenant_id = %s AND sub_category = ANY(%s)",
                        (new_root, tenant_id, subtree_codes)
                    )
                    moved_documents = cursor.rowcount
                conn.commit()
            logger.info(
                f"后端日志：分类移动成功，category_id={category_id}, 目标父分类={target_parent_id}, "
                f"顶级分类 {old_root} -> {new_root}, 回填文档数={moved_documents}"
            )
            return {"success": True, "moved_documents": moved_documents}
        except Exception as e:
            logger.opt(exception=True).error(f"移动分类失败: {e}")
            return {"success": False, "error": "移动分类失败", "debug": sanitize_error_info(str(e))}

    def delete_category(self, category_id: int, tenant_id: str) -> Dict[str, Any]:
        """删除分类（仅删记录，不删文档；含子分类的分类禁止删除）"""
        from src.services.data_analysis.constants import (
            DATA_ANALYSIS_METADATA_SOURCE_TYPE, DATA_SOURCE_CATEGORY_DISPLAY_NAME,
        )
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT source_type FROM knowledge_categories WHERE id = %s AND tenant_id = %s",
                    (category_id, tenant_id)
                )
                row = cursor.fetchone()
                if not row:
                    return {"success": False, "error": "分类不存在"}
                # 系统栏目禁删：删掉后数据分析表文档失去归属栏目，授权弹框无法勾选
                if row["source_type"] == DATA_ANALYSIS_METADATA_SOURCE_TYPE:
                    return {
                        "success": False,
                        "error": f"「{DATA_SOURCE_CATEGORY_DISPLAY_NAME}」为系统栏目（数据分析表文档专用），禁止删除",
                        "status": 400,
                    }
                cursor.execute(
                    "SELECT 1 FROM knowledge_categories WHERE parent_id = %s AND tenant_id = %s LIMIT 1",
                    (category_id, tenant_id)
                )
                if cursor.fetchone():
                    return {"success": False, "error": "该分类下存在子分类，请先删除子分类", "status": 400}
                cursor.execute("""
                    DELETE FROM knowledge_categories WHERE id = %s AND tenant_id = %s
                """, (category_id, tenant_id))
                if cursor.rowcount == 0:
                    return {"success": False, "error": "分类不存在"}
                # 级联清理 subagent_knowledge_sources 中引用该栏目的授权项
                # （本租户自有项 + 共享给其他租户的项），避免授权弹框残留"幽灵栏目"
                cleaned = SubagentKnowledgeSourceDB.remove_source_type(
                    row["source_type"], tenant_id, conn=conn
                )
                if cleaned > 0:
                    logger.info(f"后端日志：删除栏目 {row['source_type']} 级联清理 {cleaned} 行授权配置")
                conn.commit()
                return {"success": True}
        except Exception as e:
            logger.opt(exception=True).error(f"删除分类失败: {e}")
            return {"success": False, "error": "删除分类失败"}

    async def upload_document(
        self,
        file_path: str,
        file_filename: str,
        user_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        source_type: Optional[str] = None,
        sub_category: Optional[str] = None,
        *,
        on_persist: Optional[Callable] = None,
    ) -> Dict[str, Any]:
        """
        上传并处理文档

        Args:
            file_path: 文件保存路径
            file_filename: 原始文件名
            user_id: 用户 ID
            tenant_id: 租户 ID
            source_type: 文档来源类型（恒为顶级分类代号），默认 "file"
            sub_category: 文档直接所属分类的 source_type 代号（挂子分类时传），顶级分类下为 None

        Returns:
            处理结果
        """
        try:
            # 0. 校验子分类归属（分类存在、同租户、非顶级分类、祖先根分类 source_type 等于入参 source_type）
            self._validate_sub_category(tenant_id, source_type, sub_category)

            # 1. 解析文档
            parser = parser_factory.get_parser(file_path)
            if not parser:
                raise ValueError(f"不支持的文件格式: {file_filename}")

            parse_result = await parser.parse(file_path)

            # 源头清洗：PDF ToUnicode 缺陷可能产生孤立代理字符（如 \ud83c），
            # 不清洗会导致写库时 UTF-8 编码失败（UnicodeEncodeError）
            parse_result.text = sanitize_text(parse_result.text or "", source="kb_parse")

            # 2. 分块
            if parse_result.precomputed_chunks:
                # 结构化分块旁路（如 Excel 行级分块）：解析器已完成语义分块，
                # 跳过 TextChunker；文件名前缀注入每个 chunk，保证任意块可按文件名命中
                chunks = []
                for i, pc in enumerate(parse_result.precomputed_chunks):
                    text = f"文档标题：{file_filename}\n{sanitize_text(pc.text, source='kb_parse')}"
                    chunks.append({
                        "text": text,
                        "tokens": self.chunker._estimate_tokens(text),
                        "index": i,
                        "metadata": dict(pc.metadata),
                    })
            else:
                # 普通文本分块（将文件名加入文本内容，便于搜索时匹配文件名）
                text_with_filename = f"文档标题：{file_filename}\n\n{parse_result.text}"
                chunks = self.chunker.chunk(text_with_filename)
            if not chunks:
                raise ValueError("文档内容为空或无法提取文本")

            # 2.5 大文档准入闸门：分块数超限在嵌入前拒绝（嵌入是本链路成本与
            # 耗时大头，超限文档同步嵌入 5-12 分钟必超 nginx 超时，用户重试会
            # 重复入库重复计费；见 docs/system/knowledge-base/excel-large-upload-memory-audit.md）
            max_chunks = settings.storage.max_knowledge_chunks
            if len(chunks) > max_chunks:
                logger.warning(
                    f"后端日志：文档分块数超限被拒绝: 文件={file_filename}, "
                    f"chunks={len(chunks)}, max={max_chunks}"
                )
                return {
                    "success": False,
                    "error_code": "document_too_large",
                    "error": (
                        f"文档内容过大（{len(chunks)} 个分块，上限 {max_chunks}），"
                        "请拆分为多个文档分批上传"
                    ),
                    "debug": f"chunks={len(chunks)}, max_knowledge_chunks={max_chunks}",
                    "document_id": None,
                }

            # 3. 向量化（批量）
            from src.config.settings import get_embedding_api_key
            embedding_api_key = get_embedding_api_key()
            # TODO: 后续支持 key 池轮询或并发控制，避免单 key 限流
            embedding_client = TextEmbeddingV3Client(api_key=embedding_api_key)
            chunk_texts = [c["text"] for c in chunks]
            embedding_client.reset_usage()
            embeddings = await embedding_client.embed_batch(chunk_texts)
            # 读取 embedding usage（供计费）
            embedding_usage_tokens = embedding_client.last_usage_tokens

            # 4. 生成文档摘要
            summary = await self.generate_summary(
                text=parse_result.text or "",
                title=file_filename
            )
            # 读取摘要 LLM usage（供计费）
            summary_usage = self._last_summary_usage

            # 5. 保存到数据库（同步 psycopg2 写入整体移入工作线程，避免大文件
            #    （万级 chunk + 数百 MB 向量 SQL）阻塞事件循环触发 gunicorn WORKER TIMEOUT）
            doc_id = await asyncio.to_thread(
                self._persist_document_sync,
                user_id=user_id,
                tenant_id=tenant_id,
                file_filename=file_filename,
                source_type=source_type,
                sub_category=sub_category,
                file_path=file_path,
                chunks=chunks,
                embeddings=embeddings,
                raw_text=parse_result.text,
                metadata=parse_result.metadata,
                summary=summary,
                on_persist=on_persist,
                embedding_tokens=embedding_usage_tokens,
                summary_usage=summary_usage,
            )

            logger.info(f"后端日志：文档上传成功，doc_id={doc_id}, 文件={file_filename}, chunks={len(chunks)}")

            # 直接上传保留原有独立计费约定，队列上传已在文档事务内计费。
            if on_persist is None:
                try:
                    self._record_knowledge_embedding_billing(
                        tenant_id=tenant_id,
                        user_id=str(user_id) if user_id is not None else None,
                        doc_id=doc_id,
                        file_filename=file_filename,
                        embedding_tokens=embedding_usage_tokens,
                        summary_usage=summary_usage,
                    )
                except Exception as billing_err:
                    logger.opt(exception=True).error(f"知识库文档计费失败: {billing_err}")

            return {
                "success": True,
                "document_id": doc_id,
                "title": file_filename,
                "total_chunks": len(chunks),
                "message": "文档处理成功"
            }

        except DocumentParseError as e:
            # 文件内容不合法（加密/损坏/老格式改后缀），友好文案直接透传给用户
            logger.warning(f"后端日志：文档内容不合法被拒绝: {file_path}, 原因: {e}")
            return {
                "success": False,
                "error": str(e),
                "debug": str(e),
                "document_id": None
            }
        except Exception as e:
            error_str = str(e)
            # 避免重复过滤
            if "=***" not in error_str:
                error_str = sanitize_error_info(error_str)
            logger.opt(exception=True).error(f"后端日志：文档上传失败: {error_str}")
            return {
                "success": False,
                "error": "文档处理失败，请稍后重试；若多次失败请联系管理员",
                "debug": error_str,
                "document_id": None
            }

    def _persist_document_sync(
        self,
        *,
        user_id: Optional[int],
        tenant_id: Optional[str],
        file_filename: str,
        source_type: Optional[str],
        sub_category: Optional[str],
        file_path: str,
        chunks: List[Dict[str, Any]],
        embeddings: "np.ndarray",
        raw_text: Optional[str],
        metadata: Optional[Dict[str, Any]],
        summary: Optional[str],
        on_persist: Optional[Callable] = None,
        embedding_tokens: int = 0,
        summary_usage: Optional[Dict[str, Any]] = None,
    ) -> int:
        """同步落库：文档 + chunks + 向量（同一事务）。

        仅供 upload_document 通过 asyncio.to_thread 调用：万级 chunk 的逐条 INSERT
        与向量批量写入是纯阻塞 IO，留在事件循环里会阻塞整个 worker。
        """
        with self._get_db_connection() as conn:
            cursor = conn.cursor()

            # 获取文件扩展名
            ext = Path(file_filename).suffix.lower().lstrip('.')

            # 插入文档记录（PostgreSQL 使用 RETURNING 获取 ID）
            doc_uuid = f"doc_{uuid.uuid4().hex[:12]}"
            cursor.execute("""
                INSERT INTO documents (
                    user_id, tenant_id, title, source_type, sub_category, file_type, file_path,
                    file_size, total_chunks, embedding_model,
                    raw_text, metadata, summary, uuid
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                user_id,
                tenant_id,
                file_filename,
                source_type or "file",
                sub_category,
                ext,
                file_path,
                os.path.getsize(file_path) if os.path.exists(file_path) else 0,
                len(chunks),
                "text-embedding-v3",
                raw_text if raw_text else None,
                json.dumps(metadata) if metadata else None,
                summary or None,
                doc_uuid
            ))
            # row 是 dict: {"id": ...}，对应 RETURNING id
            doc_id = cursor.fetchone()["id"]

            # 插入 chunks（批量：单条多 VALUES 语句减少数千次往返）
            # RETURNING 不保证顺序与输入一致，按 uuid 回查 id，避免 chunk 与向量错配
            chunk_rows = []
            chunk_uuids = []
            for chunk in chunks:
                chunk_uuid = f"chunk_{uuid.uuid4().hex[:12]}"
                chunk_uuids.append(chunk_uuid)
                chunk_rows.append((
                    doc_id,
                    chunk["index"],
                    chunk["text"],
                    chunk["tokens"],
                    json.dumps({**chunk.get("metadata", {}),
                                "char_count": len(chunk["text"])}),
                    chunk_uuid
                ))
            inserted = pg_extras.execute_values(
                cursor,
                "INSERT INTO chunks (doc_id, chunk_index, text, tokens, metadata, uuid) "
                "VALUES %s RETURNING id, uuid",
                chunk_rows,
                page_size=500,
                fetch=True,
            )
            id_by_uuid = {row["uuid"]: row["id"] for row in inserted}
            chunk_ids = [id_by_uuid[u] for u in chunk_uuids]

            # 插入向量（复用同一个数据库连接，避免锁冲突）
            vector_db = get_vector_db(dimension=1024, conn=conn)
            vector_db.insert_sync(chunk_ids, embeddings)

            # 耗时写入完毕再争用任务行，失去租约则文档、分块、向量全部回滚。
            old_path = None
            charged = False
            if on_persist is not None:
                old_path = on_persist(cursor, doc_id)
                record = self._record_knowledge_embedding_billing(
                    tenant_id=tenant_id, user_id=str(user_id) if user_id is not None else None,
                    doc_id=doc_id, file_filename=file_filename, embedding_tokens=embedding_tokens,
                    summary_usage=summary_usage, cursor=cursor,
                )
                charged = record is not None and record["credit_cost"] > 0
            conn.commit()

        if charged:
            from src.core.cache_utils import invalidate_tenant_cache
            try:
                invalidate_tenant_cache(tenant_id)
            except Exception:
                logger.opt(exception=True).warning("知识库落账后租户缓存失效失败")
        if old_path and old_path != file_path:
            from src.core.simulation import skip_disk_delete
            try:
                if not skip_disk_delete(old_path, context="knowledge_doc_delete"):
                    Path(old_path).unlink(missing_ok=True)
            except Exception:
                logger.opt(exception=True).warning("知识库覆盖更新后旧文件清理失败")
        return doc_id

    def attach_original_file(self, document_id: int, tenant_id: str, file_path: str, filename: str) -> None:
        """登记文档的原始格式附件（metadata.original_file），供前端「下载原件」。

        目前仅腾讯文档导入使用：在线文档以 MD 入库，勾选「保留原件」时
        导出的 DOCX 路径登记在此。metadata 为 TEXT JSON 列，读改写合并
        （应用层实现，避免 DB 端 JSON 函数）；tenant_id 严格隔离防越权改写。
        """
        with self._get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT metadata FROM documents WHERE id = %s AND tenant_id = %s",
                (document_id, tenant_id),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"文档不存在或不属于该租户 doc_id={document_id}")
            try:
                meta = json.loads(row["metadata"]) if row["metadata"] else {}
            except (TypeError, ValueError):
                meta = {}
            if not isinstance(meta, dict):
                meta = {}
            meta["original_file"] = {"file_path": file_path, "filename": filename}
            cursor.execute(
                "UPDATE documents SET metadata = %s WHERE id = %s AND tenant_id = %s",
                (json.dumps(meta, ensure_ascii=False), document_id, tenant_id),
            )
            conn.commit()

    async def delete_document(self, doc_id: int, tenant_id: Optional[str] = None, global_view: bool = False) -> Dict[str, Any]:
        """删除文档

        对象级租户校验（安全加固设计 §2.4）：SQL 本体携带租户条件，不依赖路由参数
        或上游查询结果。对当前上下文不可见（跨租户/无主）的文档一律按「文档不存在」
        处理，不泄漏存在性：
        - 有租户上下文：仅能删除本租户文档
        - 无租户上下文：仅能删除无主文档，与检索侧
          （hybrid_retriever/vector_db）及下载侧口径一致，绝不触碰真实租户数据
        - global_view=True（认证 platform_admin 全局视图）且无租户上下文：
          不携带租户过滤，恢复平台管理员跨租户管理文档的原行为
        - 外部来源文档（origin != manual_upload）允许删除，但必须同时把同步任务
          的文章行标记 deleted，否则下次复核 content_hash 未变 + doc 行不存在
          会走重建分支（付费重拉重建）。wechat_mp 语义：文章行 deleted 后源未变
          则静默跳过，源重新发布（wx_update_time 变化）才会恢复重建
        """
        # 租户作用域条件（常量拼接，无用户输入插值；无租户上下文时收窄到无主文档）
        if tenant_id:
            scope_sql, scope_params = "tenant_id = %s", [tenant_id]
        elif global_view:
            scope_sql, scope_params = "1=1", []
        else:
            scope_sql, scope_params = "tenant_id IS NULL", []
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()

                # 获取文件路径、来源与外部标识（带租户条件，跨租户文档视为不存在）
                cursor.execute(
                    f"SELECT file_path, origin, external_id, tenant_id FROM documents "
                    f"WHERE id = %s AND {scope_sql}",
                    [doc_id] + scope_params)
                row = cursor.fetchone()
                if not row:
                    return {"success": False, "error": "文档不存在"}

                # row 是 dict: {"file_path", "origin", "external_id", "tenant_id"}
                file_path = row["file_path"]

                # 删除向量（复用同一个数据库连接，避免锁冲突；文档归属已在上方按租户校验）
                vector_db = get_vector_db(dimension=1024, conn=conn)
                await vector_db.delete_by_doc(doc_id)

                # 删除 chunks（FTS 触发器会自动删除；chunks 表无 tenant_id 列，
                # 经 documents 子查询携带租户条件）
                cursor.execute(
                    f"""
                    DELETE FROM chunks
                    WHERE doc_id = %s
                      AND doc_id IN (SELECT id FROM documents WHERE id = %s AND {scope_sql})
                    """,
                    [doc_id, doc_id] + scope_params)

                # 删除文档记录（带租户条件）
                cursor.execute(
                    f"DELETE FROM documents WHERE id = %s AND {scope_sql}",
                    [doc_id] + scope_params)

                # 外部来源文档联动同步任务：标记对应文章行 deleted，防止复核重建。
                # 新增外部来源（origin）时必须在此挂接各自的同步抑制逻辑
                if (row.get("origin") or "manual_upload") == "wechat_mp" and row.get("external_id"):
                    cursor.execute(
                        """
                        UPDATE bs_wechat_mp_articles
                        SET status = 'deleted', processing_status = 'success',
                            last_checked_at = now(), next_retry_at = NULL, error_message = NULL
                        WHERE tenant_id = %s AND external_id = %s AND status <> 'deleted'
                        """,
                        (row.get("tenant_id"), row["external_id"]),
                    )

                conn.commit()

            # 删除文件
            if file_path and os.path.exists(file_path):
                from src.core.simulation import skip_disk_delete

                if not skip_disk_delete(file_path, context="knowledge_doc_delete"):
                    os.remove(file_path)
                    # 清理空的租户目录
                    try:
                        parent_dir = os.path.dirname(file_path)
                        if os.path.isdir(parent_dir) and not os.listdir(parent_dir):
                            os.rmdir(parent_dir)
                            logger.info(f"已清理空目录: {parent_dir}")
                    except OSError:
                        pass  # 目录非空或无权限，忽略

            logger.info(f"后端日志：文档删除成功，doc_id={doc_id}")
            return {"success": True, "message": "文档已删除"}

        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：文档删除失败: {e}")
            return {"success": False, "error": str(e)}

    def set_document_disabled(self, doc_id: int, disabled: bool, tenant_id: Optional[str] = None,
                              global_view: bool = False) -> Optional[Dict[str, Any]]:
        """设置文档检索级禁用/启用（知识库页面「禁用」按钮）

        与软删 status='deleted' 正交：禁用只影响检索可见性
        （build_active_document_condition 过滤 disabled IS NOT TRUE），
        管理列表仍然可见、可重新启用，公众号复核等 status 回写不受影响。
        对象级租户校验与 delete_document 同口径：对当前上下文不可见
        （跨租户/无主）的文档按不存在处理，返回 None 不泄漏存在性。
        """
        if tenant_id:
            scope_sql, scope_params = "tenant_id = %s", [tenant_id]
        elif global_view:
            scope_sql, scope_params = "1=1", []
        else:
            scope_sql, scope_params = "tenant_id IS NULL", []
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""
                    UPDATE documents
                    SET disabled = %s, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND {scope_sql}
                    RETURNING id, title, disabled
                    """,
                    [disabled, doc_id] + scope_params)
                row = cursor.fetchone()
                if not row:
                    return None
                conn.commit()
                logger.info(f"后端日志：文档禁用状态更新成功，doc_id={doc_id}, disabled={disabled}")
                return dict(row)
        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：文档禁用状态更新失败: {e}")
            return None

    def move_documents(self, tenant_id: str, doc_ids: List[int],
                       source_type: str, sub_category: Optional[str]) -> Dict[str, Any]:
        """批量移动文档到目标分类（仅 UPDATE documents.source_type + sub_category，chunks/向量无需改动）。
        返回 {success, moved, skipped}；skipped = 传入数与实际更新数之差（含他租户文档、已在目标分类的文档）。"""
        if not doc_ids:
            return {"success": False, "error": "未选择文档", "status": 400}
        if not source_type:
            return {"success": False, "error": "目标顶级分类不能为空", "status": 400}
        try:
            self._validate_sub_category(tenant_id, source_type, sub_category)
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                if sub_category is None:
                    # 防御：documents.source_type 恒为顶级分类代号，sub_category 为空时目标必须是本租户顶级分类
                    cursor.execute(
                        "SELECT 1 FROM knowledge_categories WHERE tenant_id = %s AND source_type = %s AND parent_id IS NULL",
                        (tenant_id, source_type)
                    )
                    if not cursor.fetchone():
                        return {"success": False, "error": "目标顶级分类不存在", "status": 400}
                # 外部来源文档（公众号同步等）禁止走通用移动入口，由同步任务统一管理；
                # 批量入口任一命中即整批拒绝，避免部分移动造成来源语义混乱
                cursor.execute(
                    "SELECT COUNT(*) AS c FROM documents "
                    "WHERE id = ANY(%s) AND tenant_id = %s AND origin <> 'manual_upload'",
                    (doc_ids, tenant_id)
                )
                if cursor.fetchone()["c"] > 0:
                    return {"success": False, "error": "外部来源文档由同步任务管理，不支持移动", "status": 400}
                cursor.execute(
                    "UPDATE documents SET source_type = %s, sub_category = %s, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ANY(%s) AND tenant_id = %s "
                    "AND NOT (source_type = %s AND COALESCE(sub_category, '') = COALESCE(%s, ''))",
                    (source_type, sub_category, doc_ids, tenant_id, source_type, sub_category)
                )
                moved = cursor.rowcount
                conn.commit()
            skipped = len(doc_ids) - moved
            logger.info(f"后端日志：文档移动成功，doc_ids={doc_ids}, 目标={source_type}/{sub_category}, moved={moved}, skipped={skipped}")
            return {"success": True, "moved": moved, "skipped": skipped}
        except ValueError as e:
            return {"success": False, "error": str(e), "status": 400}
        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：文档移动失败: {e}")
            return {"success": False, "error": "移动文档失败", "debug": sanitize_error_info(str(e))}

    def count_documents(self, user_id: Optional[int] = None, tenant_id: Optional[str] = None, source_type: Optional[str] = None, sub_category: Optional[str] = None, global_view: bool = False, include_deleted: bool = False, origin: Optional[str] = None, include_subcategories: bool = True) -> int:
        """获取文档总数

        租户作用域（安全加固设计 §2.4）：有租户上下文只统计本租户；无租户上下文
        （无租户上下文）收窄到无主文档，与 list_documents/检索侧口径一致，
        绝不统计真实租户文档。global_view=True（认证 platform_admin 全局视图）且
        无租户上下文时不携带租户过滤（恢复平台管理员全局统计的原行为）。

        软删除可见性（公众号 WP2，设计 §7.3）：默认只统计 status='active'；
        include_deleted=True（仅 platform_admin 审计入口传入）包含已删除。
        expires_at 只限制检索，不过滤管理端计数。
        origin 非空时按来源类型过滤。
        include_subcategories=False（不含子栏目）时子分类精确匹配、
        顶级分类只统计直接挂载（sub_category 为空）的文档。
        """
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()

                conditions = []
                params = []

                if tenant_id:
                    conditions.append("tenant_id = %s")
                    params.append(tenant_id)
                elif global_view:
                    # 平台管理员全局视图：不携带租户过滤
                    pass
                else:
                    # 常量拼接，无用户输入插值；无租户上下文时收窄到无主文档
                    conditions.append("tenant_id IS NULL")
                if not include_deleted:
                    conditions.append("status = 'active'")
                if origin is not None:
                    conditions.append("origin = %s")
                    params.append(origin)
                if user_id:
                    conditions.append("user_id = %s")
                    params.append(user_id)
                if source_type is not None:
                    conditions.append("source_type = %s")
                    params.append(source_type)
                if sub_category is not None:
                    if not include_subcategories:
                        # 仅本栏目：精确匹配，不展开后代分类
                        conditions.append("sub_category = %s")
                        params.append(sub_category)
                    elif tenant_id is not None:
                        # 展开为自身 + 所有后代分类，保证与 list_documents 语义一致
                        subtree = self._get_category_subtree_source_types(tenant_id, sub_category)
                        conditions.append("sub_category = ANY(%s)")
                        params.append(subtree)
                    else:
                        conditions.append("sub_category = %s")
                        params.append(sub_category)
                elif source_type is not None and not include_subcategories:
                    # 仅本栏目：顶级分类下只统计直接挂载（sub_category 为空）的文档
                    conditions.append("sub_category IS NULL")

                where_clause = " AND ".join(conditions)
                if where_clause:
                    cursor.execute(f"SELECT COUNT(*) AS count FROM documents WHERE {where_clause}", params)
                else:
                    cursor.execute("SELECT COUNT(*) AS count FROM documents")

                # row 是 dict: {"count": ...}，对应 SELECT COUNT(*) AS count
                count = cursor.fetchone()["count"]
                return count
        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：获取文档总数失败: {e}")
            return 0

    def list_documents(
        self,
        user_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        source_type: Optional[str] = None,
        sub_category: Optional[str] = None,
        global_view: bool = False,
        include_deleted: bool = False,
        origin: Optional[str] = None,
        include_subcategories: bool = True
    ) -> List[Dict[str, Any]]:
        """获取文档列表

        租户作用域（安全加固设计 §2.4）：有租户上下文只返回本租户文档；无租户上下文
        （无租户上下文）收窄到无主文档，与 count_documents/检索侧口径一致，
        绝不返回真实租户文档。global_view=True（认证 platform_admin 全局视图）且
        无租户上下文时不携带租户过滤（恢复平台管理员全局列表的原行为）。

        软删除可见性（公众号 WP2，设计 §7.3）：默认只返回 status='active'；
        include_deleted=True（仅 platform_admin 审计入口传入）包含已删除。
        expires_at 只限制检索，过期文档仍可管理查看。origin 非空时按来源类型过滤。
        include_subcategories=False（不含子栏目）时子分类精确匹配、
        顶级分类只返回直接挂载（sub_category 为空）的文档。
        """
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                placeholder = "%s"

                conditions = []
                params = []

                if tenant_id:
                    conditions.append(f"tenant_id = {placeholder}")
                    params.append(tenant_id)
                elif global_view:
                    # 平台管理员全局视图：不携带租户过滤
                    pass
                else:
                    # 常量拼接，无用户输入插值；无租户上下文时收窄到无主文档
                    conditions.append("tenant_id IS NULL")
                if not include_deleted:
                    conditions.append("status = 'active'")
                if origin is not None:
                    conditions.append(f"origin = {placeholder}")
                    params.append(origin)
                if user_id:
                    conditions.append(f"user_id = {placeholder}")
                    params.append(user_id)
                if source_type is not None:
                    conditions.append(f"source_type = {placeholder}")
                    params.append(source_type)
                if sub_category is not None:
                    if not include_subcategories:
                        # 仅本栏目：精确匹配，不展开后代分类
                        conditions.append(f"sub_category = {placeholder}")
                        params.append(sub_category)
                    elif tenant_id is not None:
                        # 展开为自身 + 所有后代分类，与 count_documents / list_categories 语义一致
                        subtree = self._get_category_subtree_source_types(tenant_id, sub_category)
                        conditions.append(f"sub_category = ANY({placeholder})")
                        params.append(subtree)
                    else:
                        conditions.append(f"sub_category = {placeholder}")
                        params.append(sub_category)
                elif source_type is not None and not include_subcategories:
                    # 仅本栏目：顶级分类下只返回直接挂载（sub_category 为空）的文档
                    conditions.append("sub_category IS NULL")

                where_clause = ""
                if conditions:
                    where_clause = "WHERE " + " AND ".join(conditions)

                cursor.execute(f"""
                    SELECT id, title, source_type, sub_category, file_type, file_path, file_size,
                           total_chunks, created_at, summary, origin, status, expires_at, disabled,
                           CASE WHEN metadata IS NOT NULL AND metadata LIKE '%%"original_file"%%'
                                THEN TRUE ELSE FALSE END AS has_original
                    FROM documents
                    {where_clause}
                    ORDER BY created_at DESC
                    LIMIT {limit} OFFSET {offset}
                """, params)

                rows = cursor.fetchall()

                # 转换 datetime 为字符串
                result = []
                for row in rows:
                    doc = dict(row)
                    if doc.get("created_at"):
                        doc["created_at"] = doc["created_at"].isoformat()
                    if doc.get("expires_at"):
                        doc["expires_at"] = doc["expires_at"].isoformat()
                    result.append(doc)
                return result

        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：获取文档列表失败: {e}")
            return []

    def get_document_chunks(self, doc_id: int, tenant_id: Optional[str] = None, global_view: bool = False, include_deleted: bool = False) -> List[Dict[str, Any]]:
        """获取文档的所有分块（含向量数据）

        对象级租户校验（安全加固设计 §2.4）：chunks 表无 tenant_id 列，经 JOIN
        documents 携带租户条件。跨租户文档返回空，对外表现为「文档不存在或没有
        分块」，不泄漏存在性；无租户上下文仅可见无主
        文档，与检索侧口径一致。global_view=True（认证 platform_admin 全局视图）
        且无租户上下文时不携带租户过滤（恢复平台管理员跨租户查看的原行为）。

        软删除可见性（公众号 WP2，设计 §7.3）：status='deleted' 的文档分块默认
        不可见（对外同样表现为「文档不存在或没有分块」）；include_deleted=True
        （仅 platform_admin 审计入口传入）可查看已删除文档的分块。
        """
        # 租户作用域条件（常量拼接，无用户输入插值；无租户上下文时收窄到无主文档）
        if tenant_id:
            scope_sql, scope_params = "d.tenant_id = %s", [tenant_id]
        elif global_view:
            scope_sql, scope_params = "1=1", []
        else:
            scope_sql, scope_params = "d.tenant_id IS NULL", []
        # 软删除可见性条件（常量拼接，无参数）
        status_sql = "" if include_deleted else " AND d.status = 'active'"
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()

                cursor.execute(f"""
                    SELECT c.id, c.chunk_index, c.text, c.tokens, c.metadata,
                           cv.embedding IS NOT NULL AS has_vector,
                           CASE WHEN cv.embedding IS NOT NULL
                                THEN cv.embedding::text ELSE NULL END AS vector_text
                    FROM chunks c
                    JOIN documents d ON d.id = c.doc_id AND {scope_sql}{status_sql}
                    LEFT JOIN chunks_vec cv ON c.id = cv.chunk_id
                    WHERE c.doc_id = %s
                    ORDER BY c.chunk_index
                """, scope_params + [doc_id])

                rows = cursor.fetchall()

                return [
                    {
                        "chunk_id": row["id"],
                        "index": row["chunk_index"],
                        "text": row["text"],
                        "tokens": row["tokens"],
                        "metadata": json.loads(row["metadata"]) if row["metadata"] else {},
                        "has_vector": bool(row["has_vector"]),
                        "vector_text": row["vector_text"]
                    }
                    for row in rows
                ]

        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：获取文档分块失败: {e}")
            return []

    def get_document_detail(
        self,
        doc_id: int,
        tenant_id: Optional[str] = None,
        global_view: bool = False,
        include_deleted: bool = False
    ) -> Optional[Dict[str, Any]]:
        """获取文档详情（含 metadata JSON，供前端查看元数据）

        对象级租户校验与 get_document_chunks 同口径（安全加固设计 §2.4）：
        跨租户/不存在文档统一返回 None，对外表现为「文档不存在」，不泄漏存在性；
        无租户上下文收窄到无主文档；global_view=True（认证 platform_admin 全局
        视图）恢复跨租户口径。软删除文档默认不可见，include_deleted=True
        （仅 platform_admin 审计入口传入）放行，与 chunks/list 口径一致。
        """
        # 租户作用域条件（常量拼接，无用户输入插值；无租户上下文时收窄到无主文档）
        if tenant_id:
            scope_sql, scope_params = "tenant_id = %s", [tenant_id]
        elif global_view:
            scope_sql, scope_params = "1=1", []
        else:
            scope_sql, scope_params = "tenant_id IS NULL", []
        status_sql = "" if include_deleted else " AND status = 'active'"
        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(f"""
                    SELECT id, title, source_type, sub_category, file_type, file_path,
                           file_size, total_chunks, created_at, summary, origin,
                           status, expires_at, disabled, metadata
                    FROM documents
                    WHERE id = %s AND {scope_sql}{status_sql}
                """, [doc_id] + scope_params)

                row = cursor.fetchone()
                if not row:
                    return None

                doc = dict(row)
                if doc.get("created_at"):
                    doc["created_at"] = doc["created_at"].isoformat()
                if doc.get("expires_at"):
                    doc["expires_at"] = doc["expires_at"].isoformat()
                # metadata 为 TEXT JSON 列，详情返回解析后的对象；可解析但非对象
                # （如 "null"）与脏 JSON 一并容错为空对象
                try:
                    parsed = json.loads(doc["metadata"]) if doc.get("metadata") else {}
                    doc["metadata"] = parsed if isinstance(parsed, dict) else {}
                except (TypeError, ValueError):
                    logger.warning(f"后端日志：文档 {doc_id} metadata 非法 JSON，按空对象返回")
                    doc["metadata"] = {}
                return doc

        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：获取文档详情失败: {e}")
            return None

    async def search_documents(
        self,
        query: str,
        user_id: Optional[int] = None,
        tenant_id: Optional[str] = None,
        top_k: int = 10,
        source_type: Optional[str] = None,
        sub_category: Optional[str] = None,
        global_view: bool = False,
        agent_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        根据内容搜索文档（混合检索：向量 + FTS5 + RRF）

        Args:
            query: 搜索关键词
            user_id: 用户 ID（权限控制，暂未实现）
            tenant_id: 租户 ID
            top_k: 返回结果数量
            source_type: 顶级分类代号，提供时只搜索该分类（含其下所有子级）
            sub_category: 直接选中分类代号，展开为自身 + 所有后代分类再过滤（不传时全分类搜索）
            global_view: 认证 platform_admin 全局视图（且无租户上下文）时，
                检索层（向量/全文）与标题回查均不携带租户过滤（恢复平台
                管理员全局搜索口径）
            agent_id: 可信执行身份，透传检索层做数据表名单过滤（None=身份未知，
                仅排除非空名单记录，普通文档行为不变）

        Returns:
            搜索结果
        """
        try:
            # 初始化 HybridRetriever
            from src.knowledge.retriever.hybrid_retriever import HybridRetriever
            from src.knowledge.embedding.embedding_client import TextEmbeddingV3Client
            from src.knowledge.vector_db.vector_db import get_vector_db

            from src.config.settings import get_embedding_api_key
            try:
                embedding_api_key = get_embedding_api_key()
            except ValueError as e:
                return {
                    "success": False,
                    "error": "Embedding API key 未配置，请设置环境变量 EMBEDDING_API_KEY",
                    "results": [],
                    "count": 0
                }

            with self._get_db_connection() as conn:
                embedding_client = TextEmbeddingV3Client(api_key=embedding_api_key)
                vector_db = get_vector_db(dimension=1024, conn=conn)

                retriever = HybridRetriever(
                    vector_db=vector_db,
                    embedding_client=embedding_client,
                    conn=conn
                )

                # 选中子分类时展开为自身 + 所有后代，与分类树过滤语义一致
                sub_categories = None
                if sub_category:
                    if tenant_id is not None:
                        sub_categories = self._get_category_subtree_source_types(tenant_id, sub_category)
                    else:
                        sub_categories = [sub_category]

                # 执行混合检索（global_view 透传给检索层：向量/全文两路放开租户收窄；
                # agent_id 透传做数据表名单过滤，global_view 不受名单影响）
                results = await retriever.retrieve(
                    query=query, top_k=top_k, user_id=user_id, tenant_id=tenant_id,
                    source_type=source_type, sub_categories=sub_categories,
                    global_view=global_view, agent_id=agent_id,
                )

                # 补计费兜底：独立搜索 API 无会话 record，retriever 内的条件式
                # 计费会静默跳过，此处对无 record 场景独立落库（有 record 时
                # retriever 已累加，不重复计）
                emb_tokens = int(getattr(embedding_client, "last_usage_tokens", 0) or 0)
                if emb_tokens > 0:
                    try:
                        from src.services.session_record import (
                            SessionRecordManager, record_admin_embedding_usage,
                        )
                        record = SessionRecordManager.get_current_record()
                        if not record:
                            record_admin_embedding_usage(
                                embedding_client,
                                tenant_id=tenant_id,
                                user_id=str(user_id) if user_id else None,
                                source_label="knowledge_search_documents",
                                source_type="background_embedding",
                            )
                    except Exception:
                        logger.opt(exception=True).debug("Failed to record search_documents embedding usage")

                # 提取文档标题
                if results:
                    doc_ids = {r["doc_id"] for r in results}
                    placeholders = ','.join(['%s'] * len(doc_ids))

                    cursor = conn.cursor()
                    # 按 tenant_id 过滤，确保租户隔离
                    if tenant_id is not None:
                        cursor.execute(f"""
                            SELECT id, title, file_type, file_path FROM documents
                            WHERE id IN ({placeholders}) AND tenant_id = %s
                        """, list(doc_ids) + [tenant_id])
                    elif global_view:
                        # 平台管理员全局视图：不携带租户过滤（恢复原全局口径）
                        cursor.execute(f"""
                            SELECT id, title, file_type, file_path FROM documents
                            WHERE id IN ({placeholders})
                        """, list(doc_ids))
                    else:
                        # 无租户上下文收窄到无主文档（检索侧 hybrid_retriever/
                        # vector_db 已收窄，此处兜底防上游口径漂移，§2.4）
                        cursor.execute(f"""
                            SELECT id, title, file_type, file_path FROM documents
                            WHERE id IN ({placeholders})
                              AND tenant_id IS NULL
                        """, list(doc_ids))

                    # 转换为 dict 以便访问列名
                    rows = [dict(row) for row in cursor.fetchall()]
                    doc_info = {row["id"]: {"title": row["title"], "file_type": row["file_type"], "file_path": row["file_path"]} for row in rows}

                    # 格式化结果
                    formatted_results = [
                        {
                            "doc_id": r["doc_id"],
                            "chunk_id": r["chunk_id"],
                            "text": r["text"],
                            "title": doc_info.get(r["doc_id"], {}).get("title", "未知文档"),
                            "file_type": doc_info.get(r["doc_id"], {}).get("file_type", ""),
                            "file_path": doc_info.get(r["doc_id"], {}).get("file_path", ""),
                            "score": round(r["score"], 4)
                        }
                        for r in results
                    ]
                else:
                    formatted_results = []

                logger.info(f"后端日志：文档搜索完成，查询={query}, 结果数={len(formatted_results)}")
                return {
                    "success": True,
                    "results": formatted_results,
                    "count": len(formatted_results)
                }

        except Exception as e:
            error_str = str(e)
            if "=***" not in error_str:
                error_str = sanitize_error_info(error_str)
            logger.opt(exception=True).error(f"后端日志：文档搜索失败: {error_str}")
            return {
                "success": False,
                "error": "搜索失败，请稍后重试",
                "debug": error_str,
                "results": [],
                "count": 0
            }

    def search_documents_by_title(
        self,
        tenant_id: Optional[str],
        file_name: str,
        shared_ranges: Optional[List[Tuple[str, str]]] = None,
        exact: bool = False,
        source_type: Optional[str] = None,
        limit: int = 10,
        agent_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """按文件名/标题定位知识库文档（documents.title 匹配，返回文档级元数据）。

        与 search_documents（内容语义检索）互补：本方法回答「有没有这个文件、
        路径在哪」，供 LLM 拿 file_path 后用 read 工具分页读取。

        可见性与内容检索完全一致（knowledge_retrieval.md 模式 A）：
        build_tenant_range_conditions（本租户 + 共享精确对）+ active/未过期过滤，
        并在范围条件外单独叠加数据表名单条件（agent_id 为可信执行身份，
        None=身份未知仅排除非空名单记录；LIMIT 前过滤）。

        Args:
            tenant_id: 本租户 ID，为空时直接返回空结果（无租户上下文不搜）
            file_name: 文件名或标题关键词
            shared_ranges: 已启用共享分类的精确 (from_tenant_id, source_type) 对
            exact: True 时精确匹配 title（兼容去扩展名比对）；False 时模糊包含匹配
            source_type: 顶级分类代号过滤，不传搜全部
            limit: 返回条数上限（1~50）
            agent_id: 可信执行身份（数据表名单过滤）

        Returns:
            {success, results, count}；results 内含 file_path / summary / owner 标注所需字段
        """
        file_name = (file_name or "").strip()
        if not file_name:
            return {"success": True, "results": [], "count": 0}
        if not tenant_id:
            return {"success": True, "results": [], "count": 0}

        try:
            limit = max(1, min(int(limit), 50))
        except (TypeError, ValueError):
            limit = 10

        # 去扩展名比对：用户常传「融合知识库」而 title 是「xxx.md」
        stem_expr = "regexp_replace(d.title, '\\.[^.]+$', '')"

        # ILIKE 通配符按字面量匹配：file_name 中的 % _ \ 来自 LLM/用户输入，
        # 不转义会放大匹配范围，以 \ 结尾更会触发 PostgreSQL LIKE 转义错误
        def _escape_like(s: str) -> str:
            return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

        if exact:
            match_sql = f"(d.title = %s OR {stem_expr} = %s)"
            match_params: List[Any] = [file_name, file_name]
            order_sql = "CASE WHEN d.title = %s THEN 0 ELSE 1 END"
            order_params: List[Any] = [file_name]
        else:
            match_sql = "d.title ILIKE %s"
            match_params = [f"%{_escape_like(file_name)}%"]
            order_sql = "CASE WHEN d.title = %s THEN 0 WHEN d.title ILIKE %s THEN 1 ELSE 2 END"
            order_params = [file_name, f"{_escape_like(file_name)}%"]

        range_sql, range_params = build_tenant_range_conditions(
            tenant_id, source_type, shared_ranges, alias="d",
        )
        active_sql = build_active_document_condition(alias="d")
        # 数据表名单过滤（LIMIT 前生效）：cast 只落在数据表形态行，普通文档放行
        scope_sql, scope_params = agent_scope_document_filter_sql(
            agent_id, tenant_id, alias="d",
        )

        try:
            with self._get_db_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(f"""
                    SELECT id, title, file_path, file_size, file_type,
                           source_type, summary, created_at, tenant_id
                    FROM documents d
                    WHERE ({range_sql})
                      AND {scope_sql}
                      AND {active_sql}
                      AND {match_sql}
                    ORDER BY {order_sql}, d.created_at DESC
                    LIMIT %s
                """, range_params + scope_params + match_params + order_params + [limit])

                formatted_results = []
                for row in cursor.fetchall():
                    row = dict(row)
                    created_at = row.get("created_at")
                    formatted_results.append({
                        "doc_id": row["id"],
                        "title": row.get("title") or "",
                        "file_path": row.get("file_path") or "",
                        "file_size": row.get("file_size"),
                        "file_type": row.get("file_type") or "",
                        "source_type": row.get("source_type") or "",
                        "summary": row.get("summary") or "",
                        "created_at": created_at.strftime("%Y-%m-%d %H:%M:%S") if created_at else "",
                        "metadata": attach_owner_metadata(
                            None, row.get("tenant_id"), tenant_id,
                        ),
                    })

                return {
                    "success": True,
                    "results": formatted_results,
                    "count": len(formatted_results),
                }
        except Exception as e:
            error_str = str(e)
            if "=***" not in error_str:
                error_str = sanitize_error_info(error_str)
            logger.opt(exception=True).error(f"后端日志：按文件名搜索文档失败: {error_str}")
            return {
                "success": False,
                "error": "搜索失败，请稍后重试",
                "debug": error_str,
                "results": [],
                "count": 0
            }


# 全局单例
knowledge_service = KnowledgeBaseService()
