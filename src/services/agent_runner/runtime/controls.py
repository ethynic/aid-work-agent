"""Plan, skill and delegation effects, outside the execution state machine."""

import asyncio
import json
from loguru import logger
from src.core.agent_engine.contracts import AgentMode, DispatchResult
from src.core.agent_events import make_event
from src.core.agent_logger import log_skill_execute
from src.tools.context import tool_execution_scope


class ControlToolAdapter:
    def __init__(self, *, controls, skills, registry, plan_manager, clarification_store,
                 context, user_input, task_record=None, durable_owner=False, attachments=None):
        self.controls, self.skills, self.registry = controls, skills, registry
        self.plan_manager, self.clarification_store = plan_manager, clarification_store
        self.context, self.user_input, self.task_record = context, user_input, task_record
        self.durable_owner = durable_owner
        self.attachments = attachments

    def _locale(self) -> str:
        """进度文案语言：Runner 无 HTTP 链路，按 agent 默认链解析后显式传给 t()。

        ToolExecutionContext 的 subagent_id 即实例行 agent_id（副本实例 dir_name
        已切为实例 id），与 prompt_sources 语言规则解析同一口径；fail-open 回落 zh-CN。
        """
        from src.services.locale_resolver import resolve_agent_default_locale
        return resolve_agent_default_locale(
            getattr(self.context, "tenant_id", None),
            getattr(self.context, "subagent_id", None),
        )

    def _text(self, key: str, **kwargs) -> str:
        """控制工具的用户可见文案（progress 事件 / response / final_output）统一出口。"""
        from src.core.i18n import t
        return t(f"runner.progress.{key}", locale=self._locale(), **kwargs)

    async def execute(self, state, call):
        args = json.loads(json.dumps(call.arguments))
        name = call.name
        if name == 'agent_sleep':
            from src.config.settings import settings
            from src.tools.agent.sleep_tool import SleepInput
            from pydantic import ValidationError
            if (not self.durable_owner or state.identity.source!='chat'
                    or state.identity.session_kind!='web'
                    or not settings.agent_runner.durable_sleep_enabled):
                yield DispatchResult({'success':False,'error_code':'DURABLE_SLEEP_UNSUPPORTED'},success=False)
                return
            try:
                validated = SleepInput.model_validate(args)
            except ValidationError:
                yield DispatchResult({'success':False,'error_code':'SLEEP_ARGUMENT_INVALID'},success=False)
                return
            state.resources['durable_sleep_version'] = 1
            yield DispatchResult({'success':True},wait={'kind':'timer','version':1,
                'tool_call_id':call.id,'seconds':validated.seconds,'reason':validated.reason})
            return
        confirm_continuous = name == 'ask_user' and args.get('purpose') == 'confirm_continuous'
        if confirm_continuous:
            from ..continuous import supported, confirmation_arguments
            if not self.durable_owner or not supported(state.identity.source, state.identity.session_kind):
                yield DispatchResult({'success': False, 'error_code': 'CONTINUOUS_SOURCE_UNSUPPORTED'}, success=False)
                return
            args = confirmation_arguments()
        if name == "skill_complete":
            yield DispatchResult({"success": True, "message": "skill_complete 已废弃，无需调用"})
            return
        if name == "create_plan":
            args.update(session_id=state.identity.session_id, user_query=self.user_input)
        elif name == "use_skill":
            skill = self.registry.get(args.get("skill", ""))
            args["_substitutions"] = {
                "session_id": state.identity.session_id,
                "skill_dir": str(skill.dir) if skill else "",
                "user_id": state.identity.user_id or "",
                "arguments": args.get("arguments", ""),
            }
        elif name == "skill_execute":
            blocked = self.skills.check(state, args.get("skill", ""))
            if blocked:
                yield DispatchResult(blocked, success=False)
                return
            # 仅在 LLM 未提供有效 workdir（缺省或显式 null）时兜底注入执行工作区；
            # 显式传参不被覆盖（2026-11-04 trace tr_runner_a7392491 事故：无条件
            # 覆盖 + 工具层 fail-closed 校验叠加，导致带附件工作区的执行中
            # skill_execute 全拒）
            if args.get("workdir") is None:
                args["workdir"] = state.resources.get("workspace")
            args["session_id"] = state.identity.session_id
            args["user_id"] = state.identity.user_id
            args["command"] = args.get("command") or None
        elif name == "checkout_session_file":
            # 按需惰性创建执行工作区：检出文件落在 state.resources["workspace"] 下，
            # 随 worker._cleanup_completed_resources 自动清理，后续 skill_execute 自动共享该 workdir。
            ws = state.resources.get("workspace")
            if not ws:
                if self.attachments is not None:
                    ws_path = await asyncio.to_thread(
                        self.attachments._create_session_workspace, state.identity
                    )
                else:
                    from .attachments import AttachmentAssembler
                    ws_path = await asyncio.to_thread(
                        AttachmentAssembler()._create_session_workspace, state.identity
                    )
                ws = str(ws_path)
                state.resources["workspace"] = ws
            args["_workspace_dir"] = ws
            args["_session_kind"] = state.identity.session_kind
        elif name == "delegate_to_subagent":
            args.update(session_id=state.identity.session_id, user_id=state.identity.user_id)
            yield make_event("progress", data=self._text("delegate_started", name=args.get('subagent_name', '')))

        tool = self.controls.get(name)
        with tool_execution_scope(self.context.derive(
                tool_call_id=call.id,
                skill_workdir=state.resources.get("workspace") if name == "skill_execute" else None)):
            result = await tool.execute(**args)
        success = result.get("success", True) if isinstance(result, dict) else True
        if name == "create_plan":
            plan = self.plan_manager.get_plan(state.identity.session_id)
            state.plan_ref = getattr(plan, "plan_id", None)
            yield make_event("progress", data=self._text("plan_created"))
        elif name == "use_skill":
            skill = self.registry.get(args.get("skill", ""))
            if success and skill and skill.hooks:
                from src.core.skill_hooks import SkillHooks
                environment = await asyncio.to_thread(self.registry.environment, skill.name,
                    tenant_id=state.identity.tenant_id, env_vars=self.context.env_vars, context=self.context)
                hook = await SkillHooks.run_on_load(skill.hooks, skill.dir, env=environment)
                if hook:
                    result["content"] = result.get("content", "") + f"\n\n**Hook output:**\n{hook}"
            if success and result.get("skill_version"):
                state.loaded_skills[args.get("skill", "")] = result["skill_version"]
            yield make_event("progress", data=self._text("skill_loaded", name=args.get('skill', '')))
        elif name == "skill_execute":
            log_skill_execute(skill_name=args.get("skill", ""), command=args.get("command") or "",
                session_id=state.identity.session_id, user_id=state.identity.user_id or "",
                success=success, exit_code=result.get("exit_code", 0),
                stdout=result.get("stdout", ""), stderr=result.get("stderr", ""),
                error=result.get("error", ""), duration=result.get("duration", 0),
                input_content=str(args.get("content") or ""))
            preview = result.get("stdout", "")[:100] if success else (result.get("stderr") or result.get("error") or self._text("unknown_error"))[-300:]
            yield make_event("progress", data=self._text(
                "skill_execute_done" if success else "skill_execute_failed",
                name=args.get('skill', ''), preview=preview))
        elif name == "clarify":
            question = result.get("question", "")
            yield make_event("progress", data=self._text("clarify_needed", question=question[:50]))
            # root（MASTER/STANDALONE）durable 链路的 clarification 等待与子执行
            # 契约一致，经真实 park/reply 受理/恢复应用/续跑验证并沉淀为正式
            # 用例（设计 §11.1）；task_record 仅属于子执行，root 不写澄清任务
            # 状态。legacy 非 durable 链路没有 reply 恢复消费方，root clarify
            # 保持「继续模型」行为不变。
            if state.role == AgentMode.SUBAGENT and self.task_record:
                self.task_record.request_clarification(question)
            if self.durable_owner or state.role == AgentMode.SUBAGENT:
                yield DispatchResult(result, wait={"kind": "clarification", "question": question,
                    "missing_info": args.get("missing_info", []), "tool_call_id": call.id})
                return
        elif name == "ask_user":
            form = result.get("form") if success and isinstance(result, dict) else None
            if isinstance(form, dict) and form.get("questions"):
                first_prompt = form["questions"][0].get("prompt", "")
                question = str(form.get("title") or first_prompt)[:50]
                yield make_event("progress", data=self._text("clarify_needed", question=question[:50]))
                # 与 clarify 同一等待管道：wait 附 ask_user 生成的 form（kind 保持
                # clarification，受理/恢复按 kind+form 识别，canonical 经 reply 载荷
                # answer 键回注为本工具的 tool result，设计 §4.4）。root 不调
                # task_record.request_clarification（§11.1 已验证语义）；校验失败
                # （success=False）不产生等待，错误结果交回模型修正重试。
                if state.role == AgentMode.SUBAGENT and self.task_record:
                    self.task_record.request_clarification(question)
                if self.durable_owner or state.role == AgentMode.SUBAGENT:
                    # 提问生命周期埋点（Phase 3，设计 §9）：produced。
                    logger.info('[ask] produced form_id={} session={} role={}',
                                form.get('form_id'),
                                getattr(state, 'identity', None) and state.identity.session_id,
                                state.role)
                    wait = {"kind": "clarification", "question": question,
                        "form": form, "tool_call_id": call.id}
                    if confirm_continuous:
                        wait['continuous_confirmation'] = {'version': 1, 'purpose': 'confirm_continuous',
                            'execution_id': state.execution_id, 'tool_call_id': call.id,
                            'form_id': form['form_id'], 'question_id': 'q1', 'positive_key': 'q1o1'}
                    yield DispatchResult(result, wait=wait)
                    return
        elif name == "checkout_session_file":
            preview = result.get("file_name") if success and isinstance(result, dict) else (result.get("error") if isinstance(result, dict) else self._text("checkout_failed_error"))
            yield make_event("progress", data=self._text(
                "checkout_done" if success else "checkout_failed", preview=str(preview)[:80]))
        elif name == "delegate_to_subagent":
            execution_id = result.get("execution_id")
            if execution_id:
                state.children.setdefault(call.id, {}).update(execution_id=execution_id, status=result.get("status"))
            if result.get("status") in {"waiting", "paused"}:
                yield DispatchResult(result, success=False, wait={"kind": "child_wait",
                    "tool_call_id": call.id, "execution_id": execution_id,
                    "child_wait": result.get("waiting"), "child_status": result["status"]})
                return
            if result.get("status") == "clarifying":
                question = result.get("question") or self._text("clarify_fallback")
                if not self.durable_owner:
                    self.clarification_store.save(state.identity, {
                        "subagent_name": args.get("subagent_name", ""),
                        "execution_id": execution_id or "", "task_description": args.get("task_description", ""),
                        "question": question,
                    })
                child_form = (result.get("waiting") or {}).get("form") \
                    if isinstance(result.get("waiting"), dict) else None
                # Phase 3 form 透传：子执行 ask_user 的结构化表单随 clarification
                # 事件与 child_clarification wait 一并上抛（legacy SSE 帧据此携带
                # 表单数据；作答方式不变）。
                yield make_event("clarification", subagentName=args.get("subagent_name", ""),
                                 question=question, form=child_form)
                yield make_event("response", data=self._text(
                    "clarify_response", name=args.get('subagent_name', ''), question=question))
                from .history_projection import waiting_messages
                yield make_event("tool_messages", messages=waiting_messages(state))
                yield DispatchResult(result, success=False, wait={"kind": "child_clarification",
                    "tool_call_id": call.id, "execution_id": execution_id, "question": question,
                    "form": child_form})
                return
            else:
                preview = (result.get("summary") or result.get("error") or "")[:100]
                yield make_event("progress", data=self._text(
                    "delegate_done" if success else "delegate_failed",
                    name=args.get('subagent_name', ''), preview=preview))
        if name == "delegate_to_subagent" and state.resources.get("clarification_reply_call_id") == call.id:
            self.clarification_store.clear(state.identity)
            content = result.get("result") or {}
            output = content if isinstance(content, str) else content.get("content", "")
            if not success:
                output = self._text("reexec_failed",
                                    error=result.get('error') or self._text("reexec_failed_error"))
            yield DispatchResult(result, success=success, final_output=str(output).strip())
            return
        # 与普通工具路径（tools.py 的 _no_truncate pop）对齐：控制工具（如
        # skill_execute）声明的截断豁免同样生效，且该键不残留进 LLM 内容
        preserve = name == "use_skill" or bool(isinstance(result, dict) and result.pop("_no_truncate", False))
        yield DispatchResult(result, success=success, preserve_content=preserve)
