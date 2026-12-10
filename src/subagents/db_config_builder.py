#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DB 子智能体定义 -> SubagentConfig 公共构造器

registry.load_from_db（启动批加载）与 factory._load_single_from_db（执行期
按需重载）必须共用本函数构造 SubagentConfig：两条路径产出的 config 会进入
Runner 的 profile_fingerprint 计算（src/services/agent_runner/profiles.py），
任何字段差异都会造成指纹漂移，worker 取任务时报 PROFILE_CHANGED_AFTER_ACCEPT
直接拒单（2026-12-08 生产事故：factory 路径漏传 name_i18n/description_i18n）。

新增或调整 SubagentConfig 的 DB 来源字段时只改本文件的字段映射，
禁止在任一调用方单独补字段。
"""

from typing import Any, Dict, Optional

from src.models.subagent import SubagentConfig, extract_llm_config


def build_db_subagent_config(row: Dict[str, Any], agent_id: str) -> Optional[SubagentConfig]:
    """从 subagent_definitions 行构造 SubagentConfig（唯一 DB 行 -> config 映射）。

    Args:
        row: SubagentDefinitionDB.list_active / get_by_agent_id 返回的定义行
        agent_id: 定义 agent_id（写入 dir_name）

    Returns:
        构造的配置（from_db=True）；system_prompt 解析为空时返回 None，
        调用方按各自语义兜底（registry 跳过该行保留文件系统版本，
        factory 返回 None 由上层回退内存旧配置）。
    """
    from src.prompts.prompt_resolver import prompt_resolver

    prompt_content = prompt_resolver.resolve(scope="subagent", scope_id=agent_id)
    if not prompt_content:
        return None

    provider, model_codes = extract_llm_config(row.get("llm_provider"))
    return SubagentConfig(
        name=row["name"],
        dir_name=agent_id,
        description=row.get("description") or "",
        name_i18n=row.get("name_i18n") or None,
        description_i18n=row.get("description_i18n") or None,
        version=row.get("version", "1.0.0"),
        author=row.get("author") or "unknown",
        triggers=row.get("triggers", {}),
        tools=row.get("tools", {}),
        skills=row.get("skills", {}),
        context=row.get("context", {}),
        system_prompt=prompt_content,
        delegatable_to=row.get("delegatable_to", []),
        allow_delegation=row.get("allow_delegation", True),
        llm_provider=provider,
        llm_model_codes=model_codes,
        enable_thinking=row.get("enable_thinking"),
        reply_style=row.get("reply_style"),
        business_pages=row.get("business_pages"),
        chat_toolbar=row.get("chat_toolbar") or [],
        upload_accept=row.get("upload_accept"),
        knowledge_sources=row.get("knowledge_sources") or [],
        recap=row.get("recap") or {},
        from_db=True,
    )
