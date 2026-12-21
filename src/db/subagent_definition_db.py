"""
子智能体定义数据库访问层

提供 subagent_definitions 表的 CRUD 操作。
system_prompt 由 prompt_versions 管理，不在此表中。
"""

import json
import uuid
from typing import Optional, List, Dict, Any

import psycopg2.extras
from loguru import logger

from src.db.database import get_db_connection
from src.models.subagent import pack_llm_config


def _json(val):
    """包装 Python 对象为 psycopg2 可接受的 JSONB 值"""
    if val is None:
        return None
    return psycopg2.extras.Json(val)


class SubagentDefinitionDB:
    """子智能体定义数据库访问"""

    @staticmethod
    def create(
        agent_id: str,
        name: str,
        description: Optional[str] = None,
        name_i18n: Optional[Dict[str, str]] = None,
        description_i18n: Optional[Dict[str, str]] = None,
        version: str = "1.0.0",
        author: Optional[str] = None,
        triggers: Optional[dict] = None,
        tools: Optional[dict] = None,
        skills: Optional[dict] = None,
        context: Optional[dict] = None,
        delegatable_to: Optional[list] = None,
        allow_delegation: bool = True,
        llm_provider: Optional[str] = None,
        llm_model_codes: Optional[Dict[str, str]] = None,
        reply_style: Optional[str] = None,
        business_pages: Optional[list] = None,
        knowledge_sources: Optional[list] = None,
        chat_toolbar: Optional[list] = None,
        upload_accept: Optional[str] = None,
        recap: Optional[dict] = None,
        enable_thinking: Optional[bool] = None,
        identity_mode: Optional[str] = None,
        created_by: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        row_id = str(uuid.uuid4())
        llm_config_json = _json(pack_llm_config(llm_provider, llm_model_codes))
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO subagent_definitions (
                        id, agent_id, name, description, name_i18n, description_i18n,
                        version, author,
                        triggers, tools, skills, context,
                        delegatable_to, allow_delegation,
                        llm_provider, reply_style, business_pages, knowledge_sources,
                        chat_toolbar, upload_accept, recap, enable_thinking,
                        identity_mode, created_by, updated_by
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s,
                        %s, %s, %s, %s,
                        %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s
                    )
                """, (
                    row_id, agent_id, name, description,
                    _json(name_i18n), _json(description_i18n),
                    version, author,
                    _json(triggers or {}),
                    _json(tools or {}), _json(skills or {}),
                    _json(context or {}),
                    _json(delegatable_to or []), allow_delegation,
                    llm_config_json, reply_style, _json(business_pages),
                    _json(knowledge_sources or []),
                    _json(chat_toolbar or []),
                    upload_accept,
                    _json(recap or {}),
                    enable_thinking,
                    identity_mode,
                    created_by, created_by,
                ))
                conn.commit()
                return SubagentDefinitionDB.get_by_agent_id(agent_id)
            except Exception as e:
                logger.error(f"Failed to create subagent definition: {e}")
                return None

    @staticmethod
    def get_by_id(row_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM subagent_definitions WHERE id = %s", (row_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def get_by_agent_id(agent_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM subagent_definitions WHERE agent_id = %s",
                (agent_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    @staticmethod
    def list_definitions(
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            conditions = []
            params: list = []

            if status is not None:
                conditions.append("status = %s")
                params.append(status)

            where = f" WHERE {' AND '.join(conditions)}" if conditions else ""

            cursor.execute(
                f"SELECT COUNT(*) AS total FROM subagent_definitions{where}",
                params,
            )
            total = cursor.fetchone()["total"]

            offset = (page - 1) * page_size
            cursor.execute(
                f"SELECT * FROM subagent_definitions{where} ORDER BY created_at DESC LIMIT %s OFFSET %s",
                params + [page_size, offset],
            )
            items = [dict(row) for row in cursor.fetchall()]

            return {"total": total, "page": page, "page_size": page_size, "items": items}

    @staticmethod
    def list_active() -> List[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM subagent_definitions WHERE status = 'active' ORDER BY name"
            )
            return [dict(row) for row in cursor.fetchall()]

    @staticmethod
    def get_name_map(agent_ids: List[str]) -> Dict[str, str]:
        """批量查询 agent_id -> 中文名称（包含非 active 状态，未命中的由调用方回退）"""
        if not agent_ids:
            return {}
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT agent_id, name FROM subagent_definitions WHERE agent_id = ANY(%s)",
                (list(agent_ids),),
            )
            return {row["agent_id"]: row["name"] for row in cursor.fetchall()}

    @staticmethod
    def update(agent_id: str, **kwargs) -> Optional[Dict[str, Any]]:
        # llm_provider 和 llm_model_codes 需要合并为 JSONB 写入 llm_provider 列
        llm_provider_val = kwargs.get("llm_provider")
        llm_model_codes_val = kwargs.get("llm_model_codes")
        has_llm_override = "llm_provider" in kwargs or "llm_model_codes" in kwargs

        allowed = {
            "name", "description", "name_i18n", "description_i18n",
            "version", "author",
            "triggers", "tools", "skills", "context",
            "delegatable_to", "allow_delegation",
            "reply_style", "business_pages",
            "knowledge_sources",
            "chat_toolbar", "upload_accept",
            "recap",
            "identity_mode",
            "status", "updated_by",
        }
        jsonb_fields = {
            "triggers", "tools", "skills", "context",
            "delegatable_to", "business_pages", "knowledge_sources",
            "chat_toolbar", "recap",
            "name_i18n", "description_i18n",
        }
        updates = {}
        for k, v in kwargs.items():
            if k in allowed and v is not None:
                updates[k] = _json(v) if k in jsonb_fields else v

        # enable_thinking 三态：None=provider 默认。单独处理以支持显式传 null 清空
        # （通用循环的 v is not None 会丢掉 None），False 正常走通用分支也可，但统一在此收口
        if "enable_thinking" in kwargs:
            updates["enable_thinking"] = kwargs["enable_thinking"]

        # identity_mode 三态：None=清除（恢复按技能声明自动推导）。
        # 通用循环的 v is not None 会丢掉 None，与 enable_thinking 同样单独收口
        if "identity_mode" in kwargs:
            updates["identity_mode"] = kwargs["identity_mode"]

        # 合并 llm 配置：如果调用方传了 llm_provider 或 llm_model_codes，写 JSONB
        # 注意：只传其中一个时，另一个保持空（不读旧值合并），因为业务上两者通常一起设置
        if has_llm_override:
            llm_config_packed = pack_llm_config(llm_provider_val, llm_model_codes_val)
            updates["llm_provider"] = _json(llm_config_packed)

        if not updates:
            return SubagentDefinitionDB.get_by_agent_id(agent_id)

        set_parts = [f"{k} = %s" for k in updates] + ["updated_at = CURRENT_TIMESTAMP"]
        values = list(updates.values())

        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    f"UPDATE subagent_definitions SET {', '.join(set_parts)} WHERE agent_id = %s",
                    values + [agent_id],
                )
                conn.commit()
                return SubagentDefinitionDB.get_by_agent_id(agent_id)
            except Exception as e:
                logger.error(f"Failed to update subagent definition: {e}")
                return None

    @staticmethod
    def delete(agent_id: str) -> bool:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "DELETE FROM subagent_definitions WHERE agent_id = %s",
                    (agent_id,),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"Failed to delete subagent definition: {e}")
                return False
