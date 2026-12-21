"""
子智能体定义服务层

编排 SubagentDefinitionDB（定义）+ PromptRegistryService（Prompt 版本），
提供子智能体的完整生命周期管理。
"""

from typing import Optional, Dict, Any, List

from loguru import logger

from src.db.subagent_definition_db import SubagentDefinitionDB
from src.db.subagent_prompt_section_db import SubagentPromptSectionDB
from src.models.subagent import extract_llm_config
from src.prompts.prompt_registry_service import PromptRegistryService


class SubagentDefinitionService:
    """子智能体定义服务"""

    # ========== 技能依赖自动补全 ==========

    @staticmethod
    def resolve_declared_identity_mode(skills: Optional[dict]) -> tuple[Optional[str], List[str]]:
        """按已勾选技能的 SKILL.md identity_mode 声明推导数字员工身份模式。

        Returns:
            (声明模式或 None, 冲突技能名列表)。冲突 = 多个技能声明了不同模式，
            调用方（create/update API）应拒绝保存，除非管理员显式传入一致值。
        """
        from src.services.subagent_identity import normalize_identity_mode

        if not isinstance(skills, dict):
            return None, []
        allowed = skills.get("allowed") or []
        if not allowed:
            return None, []

        try:
            from src.core.agent import get_master_agent

            registry = get_master_agent().skill_registry
            if not registry:
                return None, []
        except Exception:
            return None, []

        declared: Dict[str, List[str]] = {}
        for skill_name in allowed:
            skill = registry.get_all_skill(skill_name)
            mode = normalize_identity_mode(getattr(skill, "identity_mode", None))
            if mode:
                declared.setdefault(mode, []).append(skill_name)

        if not declared:
            return None, []
        if len(declared) == 1:
            return next(iter(declared)), []
        # 冲突：返回 None 模式并带回全部声明技能名，由调用方拒绝保存
        conflicting = [n for names in declared.values() for n in names]
        return None, conflicting

    @staticmethod
    def apply_skill_requirements(
        tools: Optional[dict],
        skills: Optional[dict],
        recap: Optional[dict],
    ) -> tuple[Optional[dict], Optional[dict], List[str]]:
        """按技能声明的依赖（SKILL.md frontmatter 的 requires_tools / requires_recap）
        补全 tools 与 recap 配置。幂等：已存在的配置不修改、不覆盖。

        Returns:
            (补全后的 tools, 补全后的 recap, 补全明细列表)
        """
        if not isinstance(skills, dict):
            return tools, recap, []
        allowed = skills.get("allowed") or []
        if not allowed:
            return tools, recap, []

        # 惰性导入，避免 import 副作用拉起 master_agent
        from src.core.agent import get_master_agent

        registry = get_master_agent().skill_registry
        if not registry:
            return tools, recap, []

        required_tools: List[str] = []
        required_recap: List[Dict[str, str]] = []
        for skill_name in allowed:
            skill = registry.get_all_skill(skill_name)
            if not skill:
                continue
            for tool_name in getattr(skill, "requires_tools", None) or []:
                if tool_name and tool_name not in required_tools:
                    required_tools.append(tool_name)
            for task in getattr(skill, "requires_recap", None) or []:
                name = (task or {}).get("name")
                if name and all(t["name"] != name for t in required_recap):
                    required_recap.append({
                        "name": name,
                        "when": task.get("when") or "every_round",
                    })

        if not required_tools and not required_recap:
            return tools, recap, []

        applied: List[str] = []

        # ---- 工具补全 ----
        # tools 缺省时默认 inherit=true（与前端默认一致；inherit=false + 空列表在装配时会被清空全部工具）
        new_tools = dict(tools) if isinstance(tools, dict) else {"inherit": True, "additional": []}
        # 兼容前端 additional / 原始 allowed 两种键名（与 SubagentConfig.get_allowed_tools 一致）
        list_key = "additional" if "additional" in new_tools else "allowed"
        existing_tools = new_tools.get(list_key) or []
        missing_tools = [t for t in required_tools if t not in existing_tools]
        if missing_tools:
            new_tools[list_key] = list(existing_tools) + missing_tools
            applied.extend(f"工具: {t}" for t in missing_tools)

        # ---- recap 任务补全 ----
        new_recap = dict(recap) if isinstance(recap, dict) else {}
        tasks = list(new_recap.get("tasks") or [])
        for task in required_recap:
            # 同名任务已存在则保留管理员设置的 when/enabled（尊重主动禁用）
            if any(t.get("name") == task["name"] for t in tasks):
                continue
            tasks.append({"name": task["name"], "when": task["when"], "enabled": True})
            applied.append(f"recap: {task['name']}({task['when']})")
        if tasks != list(new_recap.get("tasks") or []):
            new_recap["tasks"] = tasks

        if not applied:
            return tools, recap, []

        logger.info(f"技能依赖自动补全: {applied}")
        return new_tools, new_recap, applied

    # ========== 定义 CRUD ==========

    @staticmethod
    def create_definition(
        agent_id: str,
        name: str,
        system_prompt: str,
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
        commit_message: str = "初始版本",
    ) -> Optional[Dict[str, Any]]:
        """
        创建子智能体定义 + 注册 Prompt + 提交 V1（保存即生效）。
        整体操作：定义和 system_prompt 同时创建。
        """
        # 1. 创建定义
        definition = SubagentDefinitionDB.create(
            agent_id=agent_id,
            name=name,
            description=description,
            name_i18n=name_i18n,
            description_i18n=description_i18n,
            version=version,
            author=author,
            triggers=triggers or {},
            tools=tools or {},
            skills=skills or {},
            context=context or {},
            delegatable_to=delegatable_to or [],
            allow_delegation=allow_delegation,
            llm_provider=llm_provider,
            llm_model_codes=llm_model_codes,
            reply_style=reply_style,
            business_pages=business_pages,
            knowledge_sources=knowledge_sources or [],
            chat_toolbar=chat_toolbar or [],
            upload_accept=upload_accept,
            recap=recap,
            enable_thinking=enable_thinking,
            identity_mode=identity_mode,
            created_by=created_by,
        )
        if not definition:
            logger.error(f"创建子智能体定义失败: {agent_id}")
            return None

        # 2. 注册 Prompt
        prompt = PromptRegistryService.register_prompt(
            scope="subagent",
            scope_id=agent_id,
            display_name=name,
            description=description,
            created_by=created_by,
        )
        if not prompt:
            logger.error(f"注册 Prompt 失败: {agent_id}")
            SubagentDefinitionDB.delete(agent_id)
            return None

        prompt_id = str(prompt["id"])

        # 3. 提交 V1
        version_result = PromptRegistryService.commit_version(
            prompt_id=prompt_id,
            content=system_prompt,
            commit_message=commit_message,
            created_by=created_by,
        )
        if not version_result.get("version"):
            logger.error(f"提交初始版本失败: {agent_id}")
            SubagentDefinitionDB.delete(agent_id)
            PromptRegistryService.delete_prompt(prompt_id)
            return None

        return {
            "definition": definition,
            "prompt_id": prompt_id,
            "version": version_result["version"]["version"],
        }

    @staticmethod
    def get_definition(agent_id: str) -> Optional[Dict[str, Any]]:
        """获取子智能体定义 + prompt 版本信息"""
        definition = SubagentDefinitionDB.get_by_agent_id(agent_id)
        if not definition:
            return None

        prompt_info = SubagentDefinitionService._get_prompt_info(agent_id)
        return {**_serialize(definition), **(prompt_info or {})}

    @staticmethod
    def list_definitions(
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Dict[str, Any]:
        """列出子智能体定义（带 prompt 版本信息）"""
        result = SubagentDefinitionDB.list_definitions(status, page, page_size)
        for item in result["items"]:
            prompt_info = SubagentDefinitionService._get_prompt_info(item["agent_id"])
            if prompt_info:
                item.update(prompt_info)
        result["items"] = [_serialize(i) for i in result["items"]]
        return result

    @staticmethod
    def update_definition(
        agent_id: str,
        created_by: Optional[str] = None,
        **kwargs,
    ) -> Optional[Dict[str, Any]]:
        """更新子智能体定义（不含 system_prompt，prompt 变更走版本管理 API）"""
        return SubagentDefinitionDB.update(agent_id, updated_by=created_by, **kwargs)

    @staticmethod
    def delete_definition(agent_id: str) -> bool:
        """删除子智能体定义 + 级联删除关联的 Prompt + 分段"""
        # 删除 prompt 分段
        SubagentPromptSectionDB.delete_sections(agent_id)

        # 删除 prompt（含全部版本；labels/drafts 孤儿行由 DB 层原生 SQL 一并清理）
        prompt = PromptRegistryService.get_prompt_by_scope(None, "subagent", agent_id)
        if prompt:
            PromptRegistryService.delete_prompt(str(prompt["id"]))
        # invalidate_prompt 只按 prompt_id 清 CONTENT，registry 缓存键按
        # scope_id（agent_id）组织，必须单独失效，否则重建同 agent_id 后在
        # TTL 内 resolve 命中旧 prompt_id，load_from_db 会跳过该智能体
        from src.prompts.prompt_resolver import prompt_resolver
        prompt_resolver.cache.invalidate_registry(None, "subagent", agent_id)

        return SubagentDefinitionDB.delete(agent_id)

    @staticmethod
    def update_system_prompt(
        agent_id: str,
        content: str,
        commit_message: Optional[str] = None,
        created_by: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """提交 system_prompt 新版本（保存即生效；dedup 幂等由 commit_version 内建）"""
        prompt = PromptRegistryService.get_prompt_by_scope(None, "subagent", agent_id)
        if not prompt:
            logger.error(f"未找到子智能体 {agent_id} 的 Prompt 注册")
            return None

        prompt_id = str(prompt["id"])
        return PromptRegistryService.commit_version(
            prompt_id=prompt_id,
            content=content,
            commit_message=commit_message,
            created_by=created_by,
        )

    # ========== Prompt 分段管理 ==========

    @staticmethod
    def get_sections(agent_id: str) -> List[Dict[str, Any]]:
        """获取智能体的 prompt 分段列表"""
        sections = SubagentPromptSectionDB.get_sections(agent_id)
        return [_serialize(s) for s in sections]

    @staticmethod
    def save_section(
        agent_id: str,
        section_key: str,
        content: str,
        updated_by: str = None,
    ) -> Optional[Dict[str, Any]]:
        """保存单个分段值（写入 subagent_prompt_sections 表）"""
        result = SubagentPromptSectionDB.upsert_section(agent_id, section_key, content, updated_by)
        if not result:
            return None
        # 刷新 Redis 缓存
        from src.core.cache_utils import CacheKeys, delete_cached
        delete_cached(CacheKeys.PROMPT_SECTIONS, agent_id)
        return _serialize(result)

    @staticmethod
    def get_section_keys(agent_id: str) -> List[str]:
        """从最新版本（生效版本）的模板中解析出所有 {{section_key}} 变量名"""
        prompt_info = SubagentDefinitionService._get_prompt_info(agent_id)
        if not prompt_info:
            return []
        from src.prompts.prompt_registry_service import PromptRegistryService
        version_data = PromptRegistryService.get_version(
            str(prompt_info["prompt_id"]), prompt_info["latest_version"]
        )
        if not version_data:
            return []
        import re
        template = version_data.get("content", "")
        # 匹配 {{variable}} 双花括号变量（Phase 4.0 起改用双花括号，避免与字面花括号冲突）
        keys = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}', template)
        # 去重保序
        seen = set()
        result = []
        for k in keys:
            if k not in seen:
                seen.add(k)
                result.append(k)
        return result

    # ========== 辅助方法 ==========

    @staticmethod
    def _get_prompt_info(agent_id: str) -> Optional[Dict[str, Any]]:
        """获取子智能体关联的 prompt 信息（最新版本即生效版本）

        prompt_id 走 registry（可缓存）；版本号必须直查版本表——commit_version
        只失效 content 缓存，registry 缓存里的 latest_version 在 TTL 内滞后，
        会导致 get_section_keys 与配置导出读到旧版。
        """
        from src.db.prompt_db import PromptVersionDB
        from src.prompts.prompt_resolver import prompt_resolver

        registry = prompt_resolver._resolve_registry("subagent", agent_id, None)
        if not registry:
            return None

        prompt_id = str(registry["id"])
        latest = PromptVersionDB.get_latest(prompt_id)
        return {
            "prompt_id": prompt_id,
            "latest_version": latest["version"] if latest else 0,
        }


def _serialize(record: Dict) -> Dict:
    """UUID/timestamp 转字符串，保留原生 JSONB 类型。

    llm_provider 字段在 DB 中是 JSONB（存 {provider, model_codes}），
    对外暴露时拆分为 llm_provider (string) + llm_model_codes (dict) 两个字段。
    """
    import uuid
    from datetime import datetime
    result = {}
    for k, v in record.items():
        if v is None:
            result[k] = None
        elif isinstance(v, (uuid.UUID, datetime)):
            result[k] = str(v)
        else:
            result[k] = v
    # 拆分 llm_provider JSONB -> llm_provider + llm_model_codes
    provider, model_codes = extract_llm_config(result.get("llm_provider"))
    result["llm_provider"] = provider
    result["llm_model_codes"] = model_codes
    return result
