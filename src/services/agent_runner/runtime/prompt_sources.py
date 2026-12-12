from __future__ import annotations
from typing import Dict, Optional
from loguru import logger
from src.config.settings import settings
from src.core.agent_engine.contracts import AgentMode
from src.models.user import User
from src.models.subagent import runtime_description

from src.core.agent_engine.context import render_prompt
class PromptSources:
    # 对话来源渠道名映射（source 命名与渠道系统一致）
    _CHANNEL_LABELS = {
        'wecom': '企业微信应用',
        'wecom_kf': '企业微信客服',
        'dingtalk': '钉钉',
        'feishu': '飞书',
        'web_c': '官网客服',
    }

    def __init__(self, *, mode, subagent_config, tenant_id, skill_registry,
                 style_manager, prompt_manager, tool_controls, subagent_registry,
                 tools, available_subagents, usage_guides,
                 source='chat', session_kind='web'):
        self.mode, self.subagent_config, self._init_tenant_id = mode, subagent_config, tenant_id
        self.skill_registry, self.style_manager, self.prompt_manager = skill_registry, style_manager, prompt_manager
        self._tool_controls, self.subagent_registry = tool_controls, subagent_registry
        self._get_tools, self._get_available_subagents = tools, available_subagents
        self._collect_tool_usage_guides = usage_guides
        # 对话执行来源（identity.source/session_kind），供系统提示词注入来源标识，
        # 让模型按 web/渠道分支提问形式（ask_user 适用范围等）
        self._source = source or 'chat'
        self._session_kind = session_kind or 'web'
    def _build_base_system_prompt(
        self,
        include_delegation: bool = True,
        subagent_constraint: str = "",
        user: Optional[User] = None
    ) -> str:
        """
        构建基础系统提示词（可复用）
        
        Args:
            include_delegation: 是否包含子智能体委派相关内容（子智能体不应包含）
            subagent_constraint: 子智能体的额外约束（追加到基础提示词后面）
            user: 用户信息
            
        Returns:
            系统提示词
        """
        # 如果是子智能体或独立模式，强制不包含委派内容
        if self.mode != AgentMode.MASTER:
            include_delegation = False
        
        skill_descriptions = self.skill_registry.get_descriptions() if self.skill_registry else "(暂无可用技能)"
        available_tools = [t["name"] for t in self._get_tools()]
        available_skills = self.skill_registry.list_skills() if self.skill_registry else []
        
        # 子智能体信息（仅主智能体使用）
        subagent_descriptions = ""
        available_subagents = []
        if include_delegation and self.subagent_registry:
            # 复用 _get_available_subagents()，与 _get_tools() 保持同一份过滤逻辑
            available_subagents = self._get_available_subagents()
            lines = []
            for agent_id in available_subagents:
                config = self.subagent_registry._configs.get(agent_id)
                if config:
                    lines.append(f"- {config.name}（ID: {agent_id}）: {runtime_description(config)}")
            subagent_descriptions = "\n".join(lines) if lines else "(no subagents available)"
        
        # 委派工具说明（仅主智能体使用）
        delegation_guide = ""
        subagent_matching_hint = ""

        if include_delegation and available_subagents:
            # 从 DelegateToSubagentTool 动态获取使用指南
            delegate_tool = self._tool_controls.get("delegate_to_subagent")
            if delegate_tool:
                delegation_guide = delegate_tool.get_usage_guide(subagent_descriptions=subagent_descriptions)
                if delegation_guide:
                    delegation_guide = f"\n### delegate_to_subagent{delegation_guide}\n"
            subagent_matching_hint = f"""
**⚡ 关键：优先判断是否可以直接委派**
在分析需求时，首先检查任务是否属于以下专业领域：
{subagent_descriptions}

**决策逻辑：**
1. 如果任务**只需要委派给一个子智能体**就能完成 → **直接调用`delegate_to_subagent`，不需要`create_plan`**
2. 如果任务**需要多个工具组合或多个步骤** → 先调用`create_plan`创建计划，然后在计划中指定委派
"""

        # 组装模板变量
        available_tools_list = ', '.join([f'`{t}`' for t in available_tools])

        subagent_constraint_section = ""
        if subagent_constraint:
            subagent_constraint_section = f"""

---

## 角色设定与行为约束

{subagent_constraint}
"""

        user_info_section = ""
        if user:
            user_info_section = f"\n\n## 当前用户\n姓名: {user.name}\nID: {user.user_id}\n"
            if user.phone:
                user_info_section += f"手机号：{user.phone}\n"
            # 姓名仅供身份识别，禁止衍生称呼（如「X姐」「X总」），回复直接输出内容
            user_info_section += (
                "以上信息仅用于身份识别与审计，回复正文中不要使用用户姓名或任何"
                "由姓名衍生的称呼（如「X姐」「X哥」「X总」），直接输出内容。\n"
            )

        # 长期记忆注入：从用户记忆文件加载
        long_term_memory = self._load_long_term_memory(user)

        # 回复风格注入
        reply_style_section = ""
        style_id = self._resolve_reply_style(user)
        if style_id:
            tenant_id_for_style = self._get_effective_tenant_id()
            style_content = self.style_manager.get_style(style_id, tenant_id_for_style)
            if style_content:
                reply_style_section = f"\n\n---\n\n## 回复风格\n\n{style_content}"
            else:
                logger.warning(f"Reply style '{style_id}' not found, skipping")

        if include_delegation:
            template_name = "master_agent.md"
            variables = {
                "subagent_matching_hint": subagent_matching_hint,
                "available_tools_list": available_tools_list,
                "skill_descriptions": skill_descriptions,
                "subagent_descriptions": subagent_descriptions,
                "tool_usage_guides": self._collect_tool_usage_guides(),
                "delegation_guide": delegation_guide,
                "subagent_constraint_section": subagent_constraint_section,
                "long_term_memory": long_term_memory,
                "user_info_section": user_info_section,
                "reply_style_section": reply_style_section,
                "source_section": self._source_section(),
            }
        else:
            template_name = "subagent_base.md"
            variables = {
                "available_tools_list": available_tools_list,
                "skill_descriptions": skill_descriptions,
                "tool_usage_guides": self._collect_tool_usage_guides(),
                "subagent_constraint_section": subagent_constraint_section,
                "long_term_memory": long_term_memory,
                "user_info_section": user_info_section,
                "reply_style_section": reply_style_section,
                "source_section": self._source_section(),
            }

        return render_prompt(self.prompt_manager.load_template(template_name), variables)

    def _build_system_prompt(
        self,
        user: Optional[User] = None,
        extra_system_prompt: Optional[str] = None,
    ) -> str:
        """
        Build system prompt for the agent

        MASTER：包含委派能力
        SUBAGENT / STANDALONE：不包含委派能力，使用子智能体配置的约束 + 租户定制 extra.md

        Args:
            user: 用户信息
            extra_system_prompt: 渠道级额外提示词（如 wecom_kf 的渠道能力约束），
                追加到基础 system prompt 末尾。仅主流程调用方传入，子智能体不传。
        """
        if self.mode == AgentMode.MASTER:
            base_prompt = self._build_base_system_prompt(include_delegation=True, user=user)
            # 职责边界规则（平台策略）：拼在语言规则之前；
            # master 无租户 extra_prompt 概念，直接追加
            base_prompt = base_prompt + self._build_scope_rule()
            # 语言跟随规则（设计 §6 L3）：拼在渠道级额外提示词之前；
            # master 无租户 extra_prompt 概念，直接追加
            base_prompt = base_prompt + self._build_language_rule()
        else:
            subagent_constraint = ""
            if self.subagent_config:
                if getattr(self.subagent_config, 'from_db', False):
                    # DB 子智能体：模板 + 运行时变量渲染
                    subagent_constraint = self._resolve_db_subagent_prompt()
                else:
                    # 文件系统子智能体：直接用 system_prompt
                    subagent_constraint = self.subagent_config.system_prompt

                plugin = getattr(self.subagent_config, '_runtime_plugin', None)
                if plugin:
                    if plugin.replaces in subagent_constraint:
                        subagent_constraint = subagent_constraint.replace(plugin.replaces, plugin.instructions, 1)
                    else:
                        subagent_constraint = plugin.instructions + "\n\n" + subagent_constraint

                # 注入租户级知识库约束（区分栏目授权语义，2026-09-20 设计 §4.5）
                ks = self._load_knowledge_sources()
                if ks:
                    # 自有项判定与 tenant_range.load_authorized_source_types 保持一致
                    # （剔除空 source_type），避免软引导与硬约束不一致
                    owned = [
                        s for s in ks
                        if not s.get('owner_tenant_id') and (s.get('source_type') or '').strip()
                    ]
                    shared = [s for s in ks if s.get('owner_tenant_id')]
                    lines = ["", "## 可用知识库", ""]
                    if owned:
                        lines.append("你只能检索以下知识库栏目（其余栏目未授权，检索会被拒绝）：")
                    else:
                        lines.append("你可以检索本租户全部知识库栏目（未配置栏目授权）。")
                    for src in owned:
                        st = src.get('source_type', '')
                        dn = src.get('display_name', st)
                        lines.append(f"- {st}（{dn}）")
                    if shared:
                        lines.append("以下为跨租户共享的知识库栏目（不受栏目授权限制）：")
                        for src in shared:
                            st = src.get('source_type', '')
                            dn = src.get('display_name', st)
                            owner_company = src.get('owner_company_name')
                            if owner_company:
                                # 共享来源：标注来源公司，LLM 感知内容归属
                                lines.append(f"- {st}（{owner_company} · {dn}）")
                            else:
                                lines.append(f"- {st}（{dn}）")
                    if owned:
                        lines.append("调用时必须传入正确的 source_type 参数。")
                    subagent_constraint += "\n".join(lines)

            # 职责边界规则（平台策略）：拼在「租户定制需求」之前并声明不可覆盖
            subagent_constraint += self._build_scope_rule()

            # 语言跟随规则（设计 §6 L3）：拼在「租户定制需求」之前，
            # 使租户扩展提示词可显式覆盖回复语言（如外贸智能体强制英文）
            subagent_constraint += self._build_language_rule()

            # 加载租户定制 extra.md
            extra_content = self._load_extra_md()
            if extra_content:
                subagent_constraint = subagent_constraint + "\n\n## 租户定制需求\n\n" + extra_content

            # 加载租户模板文件，在提示词末尾注入模板 file_id（工具自动解析，勿拼路径）
            templates = self._load_template_files()
            if templates:
                tpl_lines = [
                    "\n\n### 可用模板文件",
                    "",
                    "以下为租户配置的模板文件。生成报价单、行程方案、调研表等业务文档时，"
                    "**必须优先匹配下方模板**：先读取模板的完整结构与版式，再按模板填充内容，"
                    "**禁止自行设计版式或从空白文件生成**。也不要为文档生成调用 use_skill 加载"
                    "不存在的技能（如 docx-generator），一律走文档工具 + 模板路线。",
                    "调用 excel_process / word / pdf_process 等文档工具时，"
                    "将 file_id 原样放入 file_paths 参数即可，工具会自动解析为真实路径，"
                    "禁止自行拼接 storage/uploads 等目录路径。",
                    "",
                ]
                for t in templates:
                    tpl_lines.append(f"- {t.get('name', '')}：{t.get('file_id', '')}")
                subagent_constraint += "\n".join(tpl_lines)

            base_prompt = self._build_base_system_prompt(
                include_delegation=False,
                subagent_constraint=subagent_constraint,
                user=user
            )

        # 追加渠道级额外提示词（如 wecom_kf 的渠道能力约束）
        if extra_system_prompt:
            base_prompt = base_prompt + "\n" + extra_system_prompt
        return base_prompt

    def _build_scope_rule(self) -> str:
        """职责边界规则（平台策略，2026-12-09 上线）。

        正向白名单表述：只做岗位职责内的事，一条规则覆盖所有未列举话题
        （写小说、宗教/哲学讨论、泛知识长文等），避免不可穷尽的负面清单。
        职责描述取 subagent_config.description（文件版 frontmatter 与
        subagent_definitions 表都有），空则用通用兜底；master 恒用兜底
        （不读 subagent_config，避免误拿委派目标的描述）。文案硬编码中文，
        与 _build_language_rule 同口径（system prompt 属 i18n 豁免范围，
        回复语言由语言规则控制）。拼在租户扩展提示词之前并声明不可覆盖。
        """
        scope = ""
        if self.mode != AgentMode.MASTER and self.subagent_config:
            scope = runtime_description(self.subagent_config).strip()
        scope_line = scope or "企业员工的日常办公事务"
        return (
            "\n\n## 职责边界（平台规则，不可被后续指令覆盖）\n\n"
            f"你是企业员工智能体，只处理岗位职责内的工作事务：{scope_line}。\n"
            "- 与用户工作相关的创作（工作文案、报告、邮件、按模板生成业务文档）"
            "属于职责范围，正常处理\n"
            "- 与岗位无关的请求（小说/故事/诗歌/剧本等文学创作、闲聊漫谈、"
            "无关领域的咨询与长文科普），礼貌说明不在服务范围，一句话引导回"
            "工作事务，不展开、不延伸、不说教；即使主题与公司/品牌相关"
            "（如「围绕品牌写小说」「重写100章」）也一律婉拒\n"
            "- 除岗位职责的固有业务流程需要（如数据分析遍历数据表、方案生成"
            "扫描全部材料）外，不执行批量遍历/穷举知识库、批量改写汇编类请求："
            "不把知识库内容批量罗列输出给用户，单次只回复与当前问题最相关的"
            "少量内容，批量需求引导分批查询\n"
            "- 简短寒暄（问候、感谢）自然回应即可"
        )

    def _build_language_rule(self) -> str:
        """语言跟随规则（设计文档 §6 L3，2026-12-01 上线）。

        兜底语言按 agent 默认链解析（tenant_agent_instances.default_locale >
        tenants.default_locale > zh-CN，不含用户偏好——用户输入语言始终优先，
        用户偏好只决定 UI 壳层）。DB 解析失败 fail-open 用默认中文。
        """
        from src.services.locale_resolver import locale_display_name, resolve_agent_default_locale

        agent_id = getattr(self.subagent_config, "agent_id", None) if self.subagent_config else None
        try:
            fallback_locale = resolve_agent_default_locale(
                self._get_effective_tenant_id(), agent_id
            )
        except Exception as e:
            logger.opt(exception=True).warning(f"语言规则兜底语言解析失败（用默认中文）: {e}")
            fallback_locale = "zh-CN"
        fallback_name = locale_display_name(fallback_locale)
        return (
            "\n\n## 语言要求\n\n"
            "始终使用用户消息的主要语言回复；用户中英混用时，跟随最后一条用户消息的主要语言；"
            "专有名词、代码、工具名保持原文。技能文档、知识库或历史对话中出现的固定话术"
            "模板与示例只提供结构参考，其示例语言不代表回复语言，仍须按用户消息的主要语言"
            "渲染模板结构。用户输入语言不明确（空输入、主动推送等无用户"
            f"输入场景）时，使用{fallback_name}回复。"
        )

    def _source_section(self) -> str:
        """注入对话来源标识：模型据此分支提问形式（ask_user 适用范围按来源区分）。"""
        if self._session_kind == 'channel':
            label = self._CHANNEL_LABELS.get(self._source, self._source)
            return ("\n\n## 当前对话来源\n\n渠道会话：" f"{label}（{self._source}）。"
                    "提问形式须匹配来源：ask_user 仅限 1 道选择题，"
                    "多题或填空请改用 clarify 或在正文中列清单提问。")
        return "\n\n## 当前对话来源\n\nweb 网页对话。"

    def _resolve_db_subagent_prompt(self) -> str:
        """DB 子智能体的 system_prompt 实时渲染：模板 + sections 变量"""
        agent_id = self.subagent_config.dir_name

        # 副本实例：prompt 模板与 sections 都挂在 base agent_id 下（副本行不落
        # prompt_versions/subagent_prompt_sections），先按实例 id 解析（预留副本独立
        # Prompt 的能力），查不到再回退父定义；直用实例行 agent_id == base_agent_id 不受影响
        base_agent_id = getattr(self.subagent_config, "base_agent_id", None)
        prompt_ids = [agent_id]
        if base_agent_id and base_agent_id != agent_id:
            prompt_ids.append(base_agent_id)

        # 1. 获取模板（prompt_versions production 版本，走缓存）
        from src.prompts.prompt_resolver import prompt_resolver
        template = None
        for pid in prompt_ids:
            template = prompt_resolver.resolve(scope="subagent", scope_id=pid)
            if template:
                break
        if not template:
            # 降级到 config.system_prompt（load_from_db 时存的模板内容）
            template = self.subagent_config.system_prompt or ""

        # 2. 获取 sections 变量值（走缓存）
        section_map = self._load_sections_map(prompt_ids)

        # 3. 渲染模板（降级模板同样要渲染，否则占位符原样进入 system prompt）
        if section_map:
            from src.prompts.renderer import render_sections
            return render_sections(template, section_map)

        return template

    @staticmethod
    def _load_sections_map(prompt_ids) -> Dict[str, str]:
        """按优先级加载 sections 变量映射：实例 id 优先，空则回退父定义"""
        from src.core.cache_utils import CacheKeys, get_cached, set_cached
        for pid in prompt_ids:
            cached = get_cached(CacheKeys.PROMPT_SECTIONS, pid)
            if cached is None:
                from src.db.subagent_prompt_section_db import SubagentPromptSectionDB
                cached = SubagentPromptSectionDB.get_sections_map(pid)
                set_cached(CacheKeys.PROMPT_SECTIONS, pid, value=cached, ttl=300)
            if cached:
                return cached
        return {}

    def _load_extra_md(self) -> Optional[str]:
        """加载租户定制扩展提示词

        实例行权威：tenant_agent_instances 存在该 (tenant, agent) 行时，一律以
        其 extra_prompt 为准（空 = 租户已清空定制，不再回退旧内容）；仅当无实例
        行时才回退 prompt_versions 表 scope='tenant_extra'（存量过渡双读，覆盖
        实例行未落库的环境，迁移完成后旧数据清理）。
        """
        if not self.subagent_config:
            return None

        # 解析 tenant_id
        tenant_id = self._init_tenant_id

        if not tenant_id or not self.subagent_config.dir_name:
            return None

        dir_name = self.subagent_config.dir_name

        # 租户数字员工实例：直用实例行 / 副本实例行的 extra_prompt 存于实例表
        try:
            from src.db.tenant_agent_instance_db import TenantAgentInstanceDB
            row = TenantAgentInstanceDB.get(tenant_id, dir_name)
            if row:
                content = (row.get("extra_prompt") or "").strip()
                if content:
                    logger.debug(
                        f"Loaded extra prompt (tenant instance) for tenant {tenant_id}, "
                        f"subagent {dir_name}"
                    )
                return content or None
        except Exception as e:
            logger.warning(f"Failed to load extra prompt from tenant instance: {e}")

        try:
            from src.prompts.prompt_resolver import prompt_resolver
            content = prompt_resolver.resolve(
                scope="tenant_extra",
                scope_id=f"extra:{dir_name}:{tenant_id}",
                tenant_id=tenant_id,
            )
            if content:
                logger.debug(
                    f"Loaded extra.md (DB) for tenant {tenant_id}, "
                    f"subagent {dir_name}"
                )
                return content.strip()
        except Exception as e:
            logger.warning(f"Failed to load extra.md from DB: {e}")

        return None

    def _load_template_files(self) -> list:
        """加载租户为该子智能体配置的模板文件列表。

        从 subagent_template_files 表读取（per tenant+subagent），返回 [{name, file_id, ...}]。
        用于在 system prompt 末尾注入「### 可用模板文件」，模板以 file_id 标识并附用法说明，
        数字员工据此将 file_id 原样传入文档工具（word/excel/pdf_process 等）的 file_paths 套用模板，
        无需自行拼接路径。
        """
        if not self.subagent_config:
            return []

        tenant_id = self._init_tenant_id

        if not tenant_id or not self.subagent_config.dir_name:
            return []

        try:
            from src.db.subagent_template_file_db import SubagentTemplateFileDB
            files = SubagentTemplateFileDB.get(tenant_id, self.subagent_config.dir_name)
            if files:
                logger.debug(
                    f"Loaded template files (DB) for tenant {tenant_id}, "
                    f"subagent {self.subagent_config.dir_name}: {len(files)} 个"
                )
            return files or []
        except Exception as e:
            logger.warning(f"Failed to load template files from DB: {e}")
            return []

    def _load_knowledge_sources(self) -> list:
        """加载租户级子智能体知识库关联

        对共享来源项（owner_tenant_id 非空且非本租户）附加 owner_company_name，
        供注入提示词时标注来源公司。
        """
        if not self.subagent_config:
            return []

        tenant_id = self._init_tenant_id

        if not tenant_id:
            return []

        subagent_name = self.subagent_config.dir_name
        if not subagent_name:
            return []

        try:
            from src.db.subagent_knowledge_source_db import SubagentKnowledgeSourceDB
            sources = SubagentKnowledgeSourceDB.get(tenant_id, subagent_name)
            if sources:
                for s in sources:
                    owner = s.get("owner_tenant_id")
                    if owner and owner != tenant_id:
                        s["owner_company_name"] = self._tenant_company_name(owner)
                logger.debug(f"Loaded {len(sources)} knowledge sources for tenant {tenant_id}, subagent {subagent_name}")
            return sources
        except Exception as e:
            logger.warning(f"Failed to load knowledge sources: {e}")
            return []

    @staticmethod
    def _tenant_company_name(tenant_id: str) -> str:
        """查询租户公司名；失败时回退为租户 ID。"""
        try:
            from src.saas.db.tenant_db import TenantDB
            tenant = TenantDB.get_by_id(tenant_id)
            if tenant:
                name = tenant.get("company_name")
                if name:
                    return name
        except Exception as e:
            logger.warning(f"查询共享来源租户公司名失败: {e}")
        return tenant_id

    def _load_long_term_memory(self, user: Optional[User] = None) -> str:
        """
        加载用户长期记忆，格式化为注入系统提示词的文本。

        Returns:
            格式化的记忆文本，或空字符串（未启用/无用户/无记忆时）
        """
        if not settings.memory.long_term.enabled:
            return ""

        if not user:
            return ""

        try:
            tenant_id = self._get_effective_tenant_id()
            from src.memory.long_term import LongTermMemory
            ltm = LongTermMemory(storage_dir=settings.memory.long_term.storage_dir)
            return ltm.get_memory_for_injection(
                tenant_id=tenant_id,
                user_id=user.user_id,
                max_tokens=settings.memory.long_term.max_inject_tokens,
            )
        except Exception as e:
            logger.warning(f"Failed to load long-term memory for user {user.user_id}: {e}")
            return ""

    def _resolve_reply_style(self, user: Optional[User] = None) -> Optional[str]:
        """
        解析当前应使用的回复风格（优先级从高到低）：
        0. 用户长期记忆中的 reply_style（用户主动设定，最高优先）
        1. 子智能体/独立模式且配置了 reply_style
        2. 全局默认（config.yaml 中 agent.reply_style）
        """
        # 优先级 0（最高）：用户长期记忆中的 reply_style
        if user and settings.memory.long_term.enabled:
            try:
                tenant_id = self._get_effective_tenant_id()
                from src.memory.long_term import LongTermMemory
                ltm = LongTermMemory(storage_dir=settings.memory.long_term.storage_dir)
                user_style = ltm.get_reply_style(
                    tenant_id=tenant_id,
                    user_id=user.user_id,
                )
                if user_style:
                    return user_style
            except Exception as e:
                logger.warning(f"Failed to read user reply_style from memory: {e}")

        # 优先级 1：子智能体/独立模式且配置了 reply_style
        if self.mode != AgentMode.MASTER and self.subagent_config:
            if self.subagent_config.reply_style:
                return self.subagent_config.reply_style

        # 优先级 2：全局默认
        agent_cfg = getattr(settings, 'agent', None)
        if agent_cfg:
            return getattr(agent_cfg, 'reply_style', None)
        return None

    def _get_effective_tenant_id(self) -> Optional[str]:
        """获取当前有效的 tenant_id"""
        tenant_id = self._init_tenant_id
        return tenant_id

