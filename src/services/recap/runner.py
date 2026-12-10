#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Recap 运行时 runner

职责：读取 agent.subagent_config.recap 配置 -> 校验系统级开关 -> Redis SET NX 幂等 ->
分发到 tasks 注册表中的适配器 -> 单任务故障隔离（异常吞掉不上抛，不影响对话主流程）。
主日志每轮至多一条 INFO 汇总。
"""

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from loguru import logger

from src.core.cache_utils import CacheKeys
from src.core.redis_client import redis_client

# 幂等键 TTL：recap_task:{tenant_id}:{task_name}:{round_message_id}
RECAP_IDEMPOTENT_TTL = 86400  # 24h

# 队列消息最大滞留时长：超过后消费侧丢弃。滞留超过幂等键 TTL（24h）的陈旧任务
# 会绕过 SET NX 防重，且用过期对话内容推送跟进对客户无意义
RECAP_MAX_QUEUE_AGE_SECONDS = 3600  # 1h

# 触发时机白名单：当前仅支持 every_round
VALID_WHEN = ("every_round",)

# 冷却跳过补推：到期时间在冷却剩余 TTL 基础上加缓冲（保证补推执行时冷却键已过期），
# payload 键 TTL 在补推延迟基础上再加冗余，防止 zset 成员到期时 payload 已被误删
RECAP_DEFER_BUFFER_SECONDS = 5
RECAP_DEFERRED_PAYLOAD_EXTRA_TTL = 300


@dataclass
class RecapTaskConfig:
    """SUBAGENT.md recap.tasks 单任务配置"""
    name: str
    when: str = "every_round"
    enabled: bool = True


@dataclass
class RecapPayload:
    """传给适配器的本轮上下文（runner 构造，不查 DB——DB 采集是适配器自己的事）

    user_id/trace_id 由 trigger_recap 从 record_service 提取，供 background 进程
    执行时使用（background 进程拿不到 record_service 对象）。
    """
    tenant_id: str
    session_id: str
    subagent_name: str
    round_message_id: Any
    user_content: str
    assistant_reply: str
    task_config: Optional[List[Dict[str, Any]]] = None
    record_service: Any = None
    user_id: Optional[str] = None
    trace_id: Optional[str] = None
    enqueued_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        """序列化为可 JSON 化的 dict（不含 record_service 对象）"""
        return {
            "tenant_id": self.tenant_id,
            "session_id": self.session_id,
            "subagent_name": self.subagent_name,
            "round_message_id": self.round_message_id,
            "user_content": self.user_content,
            "assistant_reply": self.assistant_reply,
            "task_config": self.task_config,
            "user_id": self.user_id,
            "trace_id": self.trace_id,
            "enqueued_at": self.enqueued_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RecapPayload":
        """从 JSON dict 重建（background 进程消费队列时使用）"""
        return cls(
            tenant_id=data.get("tenant_id") or "",
            session_id=data.get("session_id") or "",
            subagent_name=data.get("subagent_name") or "",
            round_message_id=data.get("round_message_id"),
            user_content=data.get("user_content") or "",
            assistant_reply=data.get("assistant_reply") or "",
            task_config=data.get("task_config"),
            record_service=None,
            user_id=data.get("user_id"),
            trace_id=data.get("trace_id"),
            enqueued_at=data.get("enqueued_at"),
        )


def parse_recap_tasks(recap_config: Optional[Dict[str, Any]]) -> List[RecapTaskConfig]:
    """解析 SUBAGENT.md recap 块为任务配置列表

    规则（设计文档 §3）：
    - 无 recap 块 / tasks 为空 -> 返回空列表（行为与现状一致）
    - 未知 name 不在此校验（分发时由注册表跳过 + warning）
    - when 不在白名单 / enabled=false 的任务过滤掉
    """
    if not recap_config or not isinstance(recap_config, dict):
        return []
    raw_tasks = recap_config.get("tasks")
    if not raw_tasks or not isinstance(raw_tasks, list):
        return []

    tasks: List[RecapTaskConfig] = []
    for raw in raw_tasks:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            logger.warning("[recap] recap.tasks 存在缺少 name 的任务项，已跳过")
            continue
        when = str(raw.get("when") or "every_round").strip()
        if when not in VALID_WHEN:
            logger.warning(f"[recap] 任务 {name} 的 when={when} 不支持（仅 {VALID_WHEN}），已跳过")
            continue
        enabled = raw.get("enabled", True)
        if not enabled:
            continue
        tasks.append(RecapTaskConfig(name=name, when=when, enabled=True))
    return tasks


def _system_switch_enabled(task_name: str) -> bool:
    """系统级开关（config.yaml），任一任务的总闸映射在此维护

    external_push / external_push_human -> settings.external_push.pre_sales.enabled
    （kill switch，回滚手段；人工期推送与 AI 期推送共用同一 settings 块）
    """
    if task_name in ("external_push", "external_push_human"):
        try:
            from src.config.settings import settings
            return bool(settings.external_push.pre_sales.enabled)
        except Exception as e:
            logger.warning(f"[recap] 读取 external_push 系统开关失败，默认放行: {e}")
            return True
    return True


def _subagent_name_from_session(session_id: str) -> str:
    """session_id 末段即 subagent_id（tenant_{tid}_{channel}_{user}_{subagent} 格式）"""
    if not session_id:
        return ""
    return session_id.rsplit("_", 1)[-1]


def trigger_recap(
    agent: Any,
    session_id: str,
    tenant_id: str,
    user_content: str,
    assistant_reply: str,
    round_message_id: Any,
    record_service: Any = None,
    trace_id: Optional[str] = None,
) -> None:
    """轮后 recap 触发入口（同步函数，内部 create_task 异步执行，不阻塞回复链路）

    由 ChannelSessionManager.process_and_persist 在 send_ok=True 时调用（设计文档 §4.3）。
    任何异常都不允许上抛——recap 是沉淀任务，失败不能影响对话。

    trace_id：调用方显式提供的当轮 trace id（Runner 路径 AgentResponse.trace_id =
    'tr_'+runner_id）。Runner 执行在独立 worker，渠道进程的 record_service 无
    trace_collector，若既无显式 trace_id 也无 collector，recap LLM/工具 span 将
    静默跳过（2026-12-01 修复的观测缺口）。兼容 Agent 路径缺省走 record_service
    提取。
    """
    try:
        subagent_config = getattr(agent, "subagent_config", None)
        recap_config = getattr(subagent_config, "recap", None) if subagent_config else None
        tasks = parse_recap_tasks(recap_config)
        if not tasks:
            return
        # 幂等键依赖本轮落库的 user message_id；缺失（极端写库失败场景）时无法防重，放弃执行
        if not round_message_id:
            logger.warning(
                f"[recap] round_message_id 缺失，放弃本轮 recap 任务 session={session_id}"
            )
            return

        subagent_name = ""
        if subagent_config is not None:
            subagent_name = getattr(subagent_config, "name", "") or getattr(subagent_config, "dir_name", "")
        if not subagent_name:
            subagent_name = _subagent_name_from_session(session_id)

        # 从 record_service 提取归属用户与当轮 trace_id（background 进程执行时
        # 拿不到 record_service，必须在触发时捕获；trace_id 供 recap 追加 span）。
        # 显式传入的 trace_id（Runner 路径）优先于 collector 提取（兼容 Agent 路径）
        record_user_id = getattr(record_service, "user_id", None) if record_service else None
        trace_collector = getattr(record_service, "trace_collector", None) if record_service else None
        collector_trace_id = getattr(trace_collector, "trace_id", None) if trace_collector else None
        trace_id = trace_id or collector_trace_id

        payload = RecapPayload(
            tenant_id=tenant_id,
            session_id=session_id,
            subagent_name=subagent_name,
            round_message_id=round_message_id,
            user_content=user_content or "",
            assistant_reply=assistant_reply or "",
            record_service=record_service,
            user_id=record_user_id,
            trace_id=trace_id,
        )

        # 任务列表序列化进 payload，background 进程消费时无需再解析 agent 配置
        payload.task_config = [
            {"name": t.name, "when": t.when, "enabled": t.enabled} for t in tasks
        ]
        payload.enqueued_at = time.time()

        # 优先入队到 background runner 进程执行（与 HTTP worker 重启解耦，
        # 2026-09-08 事故：worker max_requests 自重启杀掉进行中的推送）；
        # Redis 不可用时降级为进程内 asyncio 任务（保持功能可用）。
        # 直接传 dict（rpush 内部统一 json.dumps，避免双重编码）
        enqueued = False
        try:
            enqueued = redis_client.rpush(
                redis_client.make_key(CacheKeys.RECAP_QUEUE),
                payload.to_dict(),
            )
        except Exception as e:
            logger.warning(f"[recap] 入队异常（将降级进程内执行）: {e}")

        if enqueued:
            return

        # 自持引用 + done_callback 丢弃，防止任务被 GC（仿 channel_routes._dingtalk_background_tasks）
        bg_task = asyncio.create_task(_run_tasks(tasks, payload))
        _background_tasks.add(bg_task)
        bg_task.add_done_callback(_background_tasks.discard)
    except Exception as e:
        logger.opt(exception=True).error(f"[recap] 触发入口异常（不影响对话）: {e}")


# 后台任务自持引用集（仅防 GC，无其他语义）
_background_tasks: set = set()


def trigger_recap_for_runner(runner: Any, result: Any) -> None:
    """Runner worker finalize 后的 web_c 轮 recap 触发（入口 C，2026-12-07）

    web_c 不经渠道 process_and_persist（渠道侧只观察，回复由 finalizer 事务内
    落库），原入口 A（session.py trigger_recap）覆盖不到 web_c 轮——外部推送
    （external_push）与线索意向度刷新（lead_refresh）对 web_c 全部失效。
    本入口在 finalizer 提交后调用，以 runner 行为准取会话定位信息：
    - round_message_id = runner_id：web_c 一轮执行对应一个 runner（追问回复
      消费同一 runner），幂等键与消息 id 语义等价；任务侧仅用作幂等与 trace 标签；
    - trace_id 与 finalizer._after_commit 同口径（'tr_'+runner_id，连续会话
      附 attempt 后缀）；
    - record_service=None（worker 侧无会话记录上下文），user_id 留空——
      external_push 的计费归属退到租户级，与人工期入口一致。

    仅 source=web_c 且终态 completed 且回复非空时触发（failed/cancelled/waiting
    不触发，与 wecom_kf 仅 send_ok 轮触发的语义一致）；wecom_kf 等渠道轮由
    入口 A 触发，此处不重复。任何异常吞掉，不影响 finalize 链路。
    """
    try:
        if not isinstance(runner, dict) or (runner.get("source") or "") != "web_c":
            return
        if not isinstance(result, dict) or result.get("status") != "completed":
            return
        assistant_reply = str(result.get("output") or "").strip()
        if not assistant_reply:
            return
        tenant_id = str(runner.get("tenant_id") or "").strip()
        session_id = str(runner.get("session_id") or "").strip()
        runner_id = str(runner.get("runner_id") or "").strip()
        if not (tenant_id and session_id and runner_id):
            logger.warning(
                f"[recap] web_c runner 轮触发缺关键字段，放弃 runner={runner_id}"
            )
            return

        # 复用渠道侧 ChannelRunnerAgent.subagent_config 的解析口径：
        # 必须带 tenant_id（副本实例无租户上下文会 PROFILE_NOT_FOUND，
        # recap 配置读取被 trigger_recap 静默吞掉、外部推送停摆）
        from src.services.agent_runner.profiles import MainProfileCatalog

        subagent_config = MainProfileCatalog().resolve(
            str(runner.get("profile_id") or "main"), tenant_id=tenant_id
        )[0]

        from types import SimpleNamespace

        agent_ref = SimpleNamespace(subagent_config=subagent_config)

        raw_input = runner.get("input") if isinstance(runner.get("input"), dict) else {}
        user_content = str(raw_input.get("text") or "").strip() or "（见附件）"

        trace_id = "tr_" + runner_id
        try:
            from src.services.agent_runner.continuous import feature_enabled

            if feature_enabled(runner.get("checkpoint")):
                trace_id += ":" + str(runner.get("attempt"))
        except Exception:
            pass

        trigger_recap(
            agent=agent_ref,
            session_id=session_id,
            tenant_id=tenant_id,
            user_content=user_content,
            assistant_reply=assistant_reply,
            round_message_id=runner_id,
            record_service=None,
            trace_id=trace_id,
        )
    except Exception as e:
        logger.warning(
            f"[recap] web_c runner 轮 recap 触发失败（不影响对话）"
            f"runner={(runner or {}).get('runner_id') if isinstance(runner, dict) else '?'}: {e}"
        )


def enqueue_human_period_tasks(tenant_id: str, session_id: str, round_message_id: Any) -> None:
    """人工期消息落库后的沉淀任务入队（轻量，不依赖 agent 实例）

    人工期（转人工后）无智能体轮次，trigger_recap 不会被调用——入口 B 在
    channel_routes._persist_kf_context_customer_message 落库成功后调用本函数，
    构造最小 RecapPayload rpush 到 RECAP_QUEUE，由 background_runner 消费。
    任务均为拉模式（执行时自采 DB），user_content / assistant_reply 留空：
    - lead_refresh：留资线索意向度/需求刷新（未留资会话 no-op；
      已声明外部系统入口的租户跳过，见 lead_refresh 模块注释）
    - external_push_human：人工期对话推送第三方系统（未对接租户文档 no-op）

    任何异常吞掉不阻断消息链路；Redis 不可用时直接放弃（不降级进程内执行——
    消息处理协程在 API worker 中，进程内执行会把 LLM 分析拖回 worker 生命周期，
    且下一条客户消息会再次触发，无需补偿）。
    """
    try:
        # round_message_id（企微回调 msgid）仅作幂等键成分；缺失时幂等键退化为
        # 固定串，首条 SET NX 占坑 24h 会把该租户所有线索的入口 B 消息全部
        # dedup 掉（功能静默停摆），必须与 trigger_recap 同款守卫放弃执行
        if not round_message_id:
            logger.warning(
                f"[recap] enqueue_human_period_tasks round_message_id 缺失，放弃入队 session={session_id}"
            )
            return

        payload = RecapPayload(
            tenant_id=tenant_id,
            session_id=session_id,
            # session_id 末段即 subagent_id（与 trigger_recap 的回退逻辑一致）
            subagent_name=_subagent_name_from_session(session_id),
            round_message_id=round_message_id,
            user_content="",
            assistant_reply="",
            # 人工期消息无系统用户上下文，user_id 不设置——计费归属仅到租户
            # （chat_records.user_id 为空，与 external_push 请求期触发不同）
            task_config=[
                {"name": "lead_refresh", "when": "every_round", "enabled": True},
                {"name": "external_push_human", "when": "every_round", "enabled": True},
            ],
            enqueued_at=time.time(),
        )
        redis_client.rpush(
            redis_client.make_key(CacheKeys.RECAP_QUEUE),
            payload.to_dict(),
        )
    except Exception as e:
        logger.warning(f"[recap] 人工期任务入队异常（不影响消息链路）: {e}")


def defer_recap_task(payload: RecapPayload, task_name: str, delay_seconds: float) -> bool:
    """冷却跳过后登记延迟补推（冷却剩余到期后由 background runner 消费者取出执行）

    解决「冷却期内跳过后客户再无新消息，最后一批消息永不推送」的缺口：
    - round_message_id 加 -defer 后缀生成新幂等键（原轮幂等键已被跳过那次占坑）
    - 同会话同任务重复跳过时 latest-wins：payload 键覆盖 + zset member 复用
    - Redis 不可用时返回 False（退化为原行为：等下一次触发一并覆盖）。
      这是跨进程队列（API worker 写、background runner 消费），与 rpush 同款
      禁降级进程内内存——降级写入对消费者进程永远不可见，等于静默丢补推
    """
    try:
        if not redis_client.is_available():
            return False
        deferred = payload.to_dict()
        deferred["round_message_id"] = f"{payload.round_message_id}-defer"
        deferred["enqueued_at"] = time.time()
        member = f"{payload.tenant_id}:{payload.session_id}:{task_name}"
        queue_key = redis_client.make_key(CacheKeys.RECAP_DEFERRED_QUEUE)
        payload_key = redis_client.make_key(CacheKeys.RECAP_DEFERRED_PAYLOAD, member)
        payload_ttl = int(delay_seconds) + RECAP_DEFER_BUFFER_SECONDS + RECAP_DEFERRED_PAYLOAD_EXTRA_TTL
        redis_client.set(payload_key, deferred, ex=max(payload_ttl, 60))
        redis_client.zadd(queue_key, {member: time.time() + delay_seconds})
        # set/zadd 失败只记 warning 无有效返回值：zscore 回读确认已入队，
        # 避免「payload 已写但未入队」返回 True 导致到期后静默丢补推
        enqueued = redis_client.zscore(queue_key, member) is not None
        if not enqueued:
            redis_client.delete(payload_key)
        stored = enqueued and redis_client.get(payload_key) is not None
        return stored
    except Exception as e:
        logger.warning(f"[recap] 延迟补推登记异常（退化为跳过不补推）: {e}")
        return False


def poll_due_deferred_tasks() -> int:
    """取出到期的延迟补推任务并派发执行（background runner recap 消费者每轮调用）

    先按 score 范围取出成员、再整段移除（非原子，多副本竞争由 RECAP_TASK_DEDUP
    幂等键兜底）；payload 用 getdel 原子取出——避免 get 与 delete 之间并发
    re-defer 刚覆盖的新 payload 被误删（已登记补推被静默取消）。
    payload 键缺失（已过期/已消费）时跳过该成员。
    执行失败不回队，与主队列「消费即出队」语义一致。
    """
    now = time.time()
    queue_key = redis_client.make_key(CacheKeys.RECAP_DEFERRED_QUEUE)
    try:
        due = redis_client.zrangebyscore(queue_key, 0, now)
    except Exception as e:
        logger.warning(f"[recap] 延迟补推队列读取异常: {e}")
        return 0
    if not due:
        return 0

    redis_client.zremrangebyscore(queue_key, 0, now)
    dispatched = 0
    for member in due:
        payload_key = redis_client.make_key(CacheKeys.RECAP_DEFERRED_PAYLOAD, member)
        try:
            data = redis_client.getdel(payload_key)
            if not data:
                continue
            payload = RecapPayload.from_dict(data)
            task_name = member.rsplit(":", 1)[-1]
            payload.task_config = [{"name": task_name, "when": "every_round", "enabled": True}]
            bg_task = asyncio.create_task(_run_tasks(rebuild_tasks(payload.task_config), payload))
            _background_tasks.add(bg_task)
            bg_task.add_done_callback(_background_tasks.discard)
            dispatched += 1
        except Exception as e:
            logger.opt(exception=True).error(f"[recap] 延迟补推任务派发异常 member={member}: {e}")
    return dispatched


def rebuild_tasks(task_config: Optional[List[Dict[str, Any]]]) -> List[RecapTaskConfig]:
    """从序列化的 task_config 重建任务配置列表（background 进程消费队列时使用）"""
    if not task_config or not isinstance(task_config, list):
        return []
    tasks: List[RecapTaskConfig] = []
    for raw in task_config:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        when = str(raw.get("when") or "every_round").strip()
        if when not in VALID_WHEN:
            logger.warning(f"[recap] 重建任务 {name} 的 when={when} 不支持（仅 {VALID_WHEN}），已跳过")
            continue
        tasks.append(RecapTaskConfig(
            name=name,
            when=when,
            enabled=bool(raw.get("enabled", True)),
        ))
    return tasks


async def _run_tasks(tasks: List[RecapTaskConfig], payload: RecapPayload) -> None:
    """串行分发执行，任务间故障隔离"""
    from src.services.recap.tasks import RECAP_TASK_ADAPTERS

    # 清空任务内拷贝的 SessionRecord ContextVar：trigger_recap 由请求协程
    # create_task 派生，ContextVar 指向的主对话 record 此时已 save 落库，
    # 后续 record_background_llm_usage 走 add_llm_usage 累加只会丢失（计费缺口）。
    # 清空后走独立落库分支（source_type=background_llm）。仅影响本任务拷贝的
    # 上下文，不影响调用方请求协程。
    try:
        from src.services.session_record import SessionRecordManager

        SessionRecordManager.set_current_record(None)
    except Exception:
        logger.debug("recap 清空 SessionRecord ContextVar 失败（不影响任务执行）")

    results: List[str] = []
    for task in tasks:
        # 1) 系统级开关
        if not _system_switch_enabled(task.name):
            results.append(f"{task.name}=skipped(disabled)")
            continue

        # 2) 幂等：Redis SET NX，同轮重入/回调重放直接跳过
        dedup_key = redis_client.make_key(
            CacheKeys.RECAP_TASK_DEDUP,
            f"{payload.tenant_id}:{task.name}:{payload.round_message_id}",
        )
        if not redis_client.acquire_lock(dedup_key, "1", ex=RECAP_IDEMPOTENT_TTL):
            results.append(f"{task.name}=skipped(dup)")
            continue

        # 3) 分发
        adapter = RECAP_TASK_ADAPTERS.get(task.name)
        if adapter is None:
            logger.warning(f"[recap] 未知 recap 任务名 {task.name}（未注册适配器），已跳过")
            results.append(f"{task.name}=skipped(unknown)")
            continue

        try:
            await adapter.execute(payload)
            results.append(f"{task.name}=ok")
        except Exception as e:
            # 不重试、不上抛——下一轮问答自然产生新的 recap
            logger.opt(exception=True).error(f"[recap] task={task.name} 失败（不影响对话）: {e}")
            results.append(f"{task.name}=failed")

    logger.info(f"[recap] 会话 {payload.session_id} 轮后任务完成: {', '.join(results)}")


async def dispatch_persisted_task(name,payload):
    """PG caller already owns this exact job; preserve the original adapter.

    No Redis pre-dispatch dedup is repeated here. The void return says only that
    the original adapter returned; caller must not infer lead/push completion.
    """
    from src.services.recap.tasks import RECAP_TASK_ADAPTERS
    from src.services.session_record import SessionRecordManager
    if name not in RECAP_TASK_ADAPTERS or not _system_switch_enabled(name):
        raise RuntimeError('RECAP_ADAPTER_UNAVAILABLE')
    SessionRecordManager.set_current_record(None)
    await RECAP_TASK_ADAPTERS[name].execute(payload)
