"""Prepare execution once; a checkpoint resumes directly without history cleaning."""

import asyncio
import json
import shutil
import uuid
from datetime import datetime
from loguru import logger
from src.core.agent_engine.contracts import AgentMode, ExecutionState
from src.core.agent_engine.context import reorder_history


class ContextAssembler:
    def __init__(self, *, identity, role, profile_config, history, compression,
                 prompt_sources, skills, remember, attachments, visibility):
        self.identity, self.role, self.profile_config = identity, role, profile_config
        self.history, self.compression, self.prompt_sources = history, compression, prompt_sources
        self.skills, self.remember, self.attachments, self.visibility = skills, remember, attachments, visibility

    async def prepare(self, text, execution_id=None, user=None, attachments=None,
                      request_context=None, extra_system_prompt=None, continuation=None,
                      image_paths=None):
        workspace = None
        # continuation 分支不装配图片附件，必须预置 None——公开续跑路径
        # （agent.continue_tool_call）走 continuation 分支，缺省会 UnboundLocalError
        image_artifacts = None
        handed_off = False
        try:
            await asyncio.to_thread(self.history.reader.assert_authorized)
            await asyncio.to_thread(self.skills._ensure_tenant_skills_loaded)
            await self.visibility.prime()
            events = []
            # 零历史（设计 §5.5）：scheduled 执行的任务定义自包含，不读会话
            # 历史/摘要——历次结果是展示账本，消息仅含本次任务 prompt 与
            # 补充指令（prompt_augmentations），压缩阶段同样跳过。
            zero_history = self.identity.source == 'scheduled'
            if self.role != AgentMode.SUBAGENT and not zero_history:
                if continuation is None:
                    await self.compression._run_compression_phase(self.identity.session_id)
                    if self.compression.event:
                        events.append(self.compression.event)
                await asyncio.to_thread(self.history._reload_memory_from_db, self.identity.session_id, text)
                raw_history = self.history.memory.get_context(self.identity.session_id)
                # 跨轮 workspace 旧路径改写：必须在 append incoming/resumed_tool 之前，
                # 保证当轮有效路径（incoming 附件路径、continuation 工具结果）不被误改
                from src.services.agent_runner.runtime.workspace_path_rewriter import rewrite_history_workspace_paths
                raw_history = await rewrite_history_workspace_paths(
                    raw_history, self.identity.tenant_id)
            else:
                raw_history = []
            incoming = None
            if continuation:
                call_id = str(continuation.get("tool_call_id") or "")
                unresolved = {call.get("id") for message in raw_history
                              for call in message.get("tool_calls", [])}
                unresolved -= {message.get("tool_call_id") for message in raw_history if message.get("role") == "tool"}
                if not call_id or call_id not in unresolved:
                    raise RuntimeError("CONTINUATION_CONTEXT_LOST")
                content = continuation.get("content")
                content = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                resumed_tool = {"role": "tool", "tool_call_id": call_id, "content": content}
                raw_history.append(resumed_tool)
                # The incoming tool result is new persistence input, although it
                # belongs to the initial model context rather than this Loop's ledger.
                from src.core.agent_events import make_event
                events.append(make_event("tool_messages", messages=[resumed_tool]))
            else:
                now = datetime.now()
                timestamp = f"[当前时间: {now.strftime('%Y年%m月%d日 %H:%M:%S')}, {now.strftime('%A')}, 今年是{now.year}年]\n\n"
                # 会话已有文件清单（含用户上传与助手生成交付物）：仅读取轻量元数据，
                # 不预复制文件本体；模型按需通过 checkout_session_file(file_id) 检出。
                # reader 内部 fail-open（异常返回 []），此处仅兜底进程级异常。
                history_attachments = None
                if self.role != AgentMode.SUBAGENT and not zero_history:
                    try:
                        reader = self.history.reader
                        fetch_files = getattr(reader, "read_session_files", None) or reader.read_user_attachments
                        history_attachments = await asyncio.to_thread(
                            fetch_files,
                            self.identity.session_id, self.history.memory.short_term.max_messages)
                    except Exception:
                        logger.opt(exception=True).warning(
                            "[context_assembler] 会话文件元数据读取失败，跳过清单注入")
                enhanced, injection, workspace = await asyncio.to_thread(
                    self.attachments.prepare, timestamp + text, attachments, self.identity,
                    self.skills.skill_registry, history_attachments=history_attachments)
                content, image_artifacts = await asyncio.to_thread(
                    self.attachments.build_image_reference_content, enhanced, image_paths)
                if content is None:
                    # 无 owner workspace（旧内存路径）或图片全部无效时回退 wire 形态。
                    content = await asyncio.to_thread(
                        self.attachments._build_multimodal_user_content, enhanced, image_paths)
                incoming = {"role": "user", "content": content if content is not None else enhanced}
                raw_history.append(incoming)
                await self.remember._handle_remember_intent(text, user)
            markers = [message for message in raw_history if message.get("role") == "system"]
            history = [message for message in raw_history if message.get("role") != "system"]
            # Ordinary historical pairs may be cleaned. Continuation input is paired
            # before cleaning; saved execution/checkpoint never takes this path.
            messages = reorder_history(history)
            if incoming is not None and incoming.get("metadata"):
                # Clean only the old history. Preserve the actual incoming object
                # rather than trying to identify it after the formatter drops metadata.
                if not any(message.get("role") == "user" for message in messages):
                    messages = []
                if messages and messages[-1].get("role") == "user":
                    messages.pop()
                messages.append(incoming)
            if self.role != AgentMode.SUBAGENT and not zero_history:
                summary = await asyncio.to_thread(self.history.active_summary, self.identity.session_id)
                if summary:
                    messages = [{"role": "user", "content": f"[📋 之前对话摘要]\n{summary}"},
                        {"role": "assistant", "content": "好的，已了解之前对话的要点。"}, *messages]
            prompt = await asyncio.to_thread(self.prompt_sources._build_system_prompt, user,
                                             extra_system_prompt=extra_system_prompt)
            if markers:
                prompt += "\n\n" + "\n".join(message.get("content", "") for message in markers)
            if request_context:
                messages.extend({"role": "user", "content": augmentation}
                                for augmentation in request_context.prompt_augmentations)
            if not continuation and injection:
                messages.append({"role": "user", "content": injection})
            state = ExecutionState(identity=self.identity, execution_id=execution_id or f"ae_{uuid.uuid4().hex}",
                role=self.role, system_prompt=prompt, messages=messages, initial_len=len(messages),
                max_iterations=self.profile_config.get_max_iterations() if self.profile_config else 50,
                profile_id=getattr(self.profile_config, "dir_name", "main"),
                profile_version=getattr(self.profile_config, "version", None))
            if self.role != AgentMode.SUBAGENT and incoming is not None:
                # 记录本轮实发形态（2026-12-21 前缀缓存失配修复）：write_history
                # 把这些字段写进主 user 消息 metadata，下一轮重建时经
                # replay_wire_group 复现，消除跨轮前缀失配。content 为多模态
                # parts 时存 None（跳过重放，与旧行为一致）。
                wire_content = incoming.get("content")
                state.resources["wire_user"] = {
                    "content": wire_content if isinstance(wire_content, str) else None,
                    "augmentations": [a for a in (request_context.prompt_augmentations
                                                  if request_context else ())
                                      if isinstance(a, str) and a],
                    "injection": injection if isinstance(injection, str) and injection else None,
                }
            if not continuation and workspace:
                state.resources["workspace"] = workspace
            if image_artifacts:
                # 引用登记随 'prepared' control.save 一并持久化；部件本身只含
                # name/mime_type/size_bytes/sha256，checkpoint 不再携带 data URL。
                state.resources["image_artifacts"] = image_artifacts
            handed_off = True
            return state, events
        finally:
            if workspace and not handed_off:
                await asyncio.to_thread(shutil.rmtree, workspace, True)
