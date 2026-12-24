"""本地代理工具（LocalToolProxy）：云端 LLM 工具 → 用户本机 Runtime 执行

设计：docs/design/recruiting/recruiting-cli-agent-integration-design.md §4/§11/§14
实施规格：docs/plans/recruiting/m05-implementation-spec.md §3

boss_* 代理工具为 LOCAL_REQUIRED：execute() 不直接操作 BOSS，
而是经「设备闸门 → 创建 invocation → 轮询 events/state → 终态映射」
驱动本机 Runtime 执行，进度事件推入 agent 注入的 _progress_queue。
例外（混合模式）：boss_jobs_list 覆写 execute 为纯云端逻辑（直查职位管理库，
不查设备、不建 invocation），仅为复用 SUBAGENT tools.allowed 按名称交集的注册机制
而留在 LOCAL_PROXY_TOOL_CLASSES（注册只看名称，execute 自决）；返回 jobs 数组外，
非空时附 data.options 编号选择元数据（key/label/description，设计 §5.1，供
LLM/前端直接渲染编号选择列表）。

其中 boss_resume_detail / boss_resume_batch 额外做云端后处理（2026-09-17 去 OCR 化
v2，docs/design/desktop-automation/boss-resume-vl-recognition-design.md）：CLI 成功结果
（截图拼接 payload，一律无文本）在工具层逐份「云端 VL 评估（姓名+总结+评分+key_info
一次调用）→ 姓名门 → 落简历库+回写 match_* → 按份扣简历识别费」，只把紧凑摘要返回给
LLM（图片字节不进上下文）。截图免费（价目表 detail/batch=0），识别费单价
settings.boss_tool_billing.resume_recognition_price；客户端文本不可信（设计 §6 防造假）.

计费（2026-09-01 时机迁移，docs/design/billing/client-billing-integration-design.md §4.1）：
按次计费已从本模块轮询侧迁到 repository.write_result（Runtime 回写结果权威落库点，
同事务计费，会话断开/轮询死亡不再漏计费）。本模块只负责：扣费前余额预检（NO_CREDIT
不建 invocation）、把 invocation.credit_cost 实扣金额附进 LLM 可见的 data、弹层自愈
专项费（无独立 invocation，仍走 record_tool_usage 直记）。

安全约束：
- 设备闸门在 create_invocation 之前（repository.create_invocation 本身不校验
  设备归属，属 M0.3 CR 遗留，本层必须先校验 selected+active+在线+provider）
- 授权上限由 Pydantic InputModel 硬校验（greet le=3 / accept le=1）
"""

import asyncio
import json
import re
from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple

from loguru import logger
from pydantic import BaseModel, Field, StrictBool, WithJsonSchema, field_validator, model_validator

from src.config.settings import settings
from src.db.client_binding_db import ClientUsageLogDB
from src.local_tools import catalog, repository
from src.local_tools.plugin_manifests import PLUGIN_CHANGED_CODE, PLUGIN_CHANGED_MESSAGE, load_device_tools
from src.local_tools.pricing import (
    RESUME_RECOGNITION_TOOL_NAME,
    overlay_heal_price,
    resume_recognition_price,
    tool_credit_price,
)
from src.services import (
    overlay_heal_service,
    recruiting_job_service,
    recruiting_match_service,
    recruiting_notify_service,
    recruiting_resume_service,
    recruiting_resume_timeline_service,
    resume_vl_service,
)
from src.services.recruiting_resume_service import resolve_owner_user_id
from src.tools.base import BaseTool, ExecutionTarget

ONLINE_THRESHOLD_SECONDS = 30  # last_seen_at 距今 ≤30s 视为在线（与 api.py 一致）
POLL_INTERVAL_SECONDS = 0.5
UNKNOWN_EFFECT_NOTICE = "实际效果未知，禁止重试，请提示用户人工检查"

# effect 附加提示（message 已含则不重复）
_TERMINAL_SUCCEEDED = "succeeded"

# 弹层自愈（overlay heal，2026-08-31）：触发错误码——弹层遮挡的典型症状。
# EXECUTION_UNKNOWN（写后结果不明）/ WRONG_PAGE（前置不满足）等绝不自愈重试
HEALABLE_ERROR_CODES = frozenset({"UI_CHANGED", "BUSY"})
# 自愈专项费在台账中的 tool_name（非真实工具；仅在自愈真正救回操作时收取）
OVERLAY_HEAL_TOOL_NAME = "boss_overlay_heal"
# 简历识别费台账 tool_name：常量归 pricing（计费唯一取价口），本模块与解析接口共用同科目
# （RESUME_RECOGNITION_TOOL_NAME 自 pricing import，见文件头 import）


async def _evaluate_resume_via_vl(
    tenant_id: str, payload: Dict[str, Any], invocation_id: Optional[str] = None,
    device_id: Optional[str] = None, session_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
    """云端 VL 评估单份简历（v2：姓名 + 总结 + 评分 + key_info 一次调用，设计 §4.2）。

    客户端 payload 一律只交图：**ocr_text 信任已撤销**——payload 带文本（旧客户端）
    记 warning 观测后丢弃，文本/评分唯一来源是服务端 VL 看图（设计 §6 防造假）。

    流程：切片 → evaluate_resume（candidate_name 传入提示词，决策⑨）→ 姓名门：
    resume_name_matches(candidate_name, name_seen) 不符 → RESUME_NAME_MISMATCH +
    全量日志（name_seen 供区分「识别误读」与「真点错人」），不入库不扣费不打分。

    返回 (None, None, evaluation) 表示成功（payload 已回填 resume_summary/key_info/
    ocr_engine，evaluation 供入库后回写 match_*）；失败返回 (错误码, 中文原因, None)：
    - VL 重试后仍失败 → RESUME_VL_FAILED；
    - 姓名门不过 → RESUME_NAME_MISMATCH（张冠李戴防护，用户铁律：候选人姓名绝不能错）。
    """
    candidate_name = str(payload.get("candidate_name") or "").strip()
    # ocr_text 信任撤销（v2 设计 §6）：CLI 文本一律不可信，带上也只是丢弃 + 观测。
    # 必须覆盖入库层全部文本别名（create_resume_record_from_tool_result 按别名组
    # ocr_text/ocr/text 解析 ocr_text 列）——只丢 ocr_text 会留下「换个别名即绕过
    # 姓名门把客户端文本当 ocr_text 写库」的旁路（文本唯一来源=服务端 VL）
    dropped_text_keys = [
        k for k in ("ocr_text", "ocr", "text")
        if isinstance(payload.get(k), str) and payload[k].strip()
    ]
    if dropped_text_keys:
        logger.warning(
            f"后端日志：旧客户端 payload 携带识别文本（{'+'.join(dropped_text_keys)}）已丢弃"
            f"（文本以云端 VL 评分为准） tenant={tenant_id} candidate={candidate_name} "
            f"ocr_chars={len(payload.get('ocr_text') or '')}"
        )
    for key in ("ocr_text", "ocr", "text", "ocr_chars"):
        payload.pop(key, None)

    images = payload.get("images") or []
    # images 限定 list：契约外形状（如 dict）按缺图转错误码，绝不在此抛异常
    # （batch 逐份循环里该调用在 per-item try 之外，KeyError 会中断整批）
    stitched_b64 = (
        images[0].get("base64")
        if isinstance(images, list) and images and isinstance(images[0], dict)
        else None
    )
    if not (stitched_b64 or "").strip():
        return "RESUME_VL_FAILED", "payload 缺拼接长图（images[0].base64），云端无法识别", None

    # 职位上下文：payload 带 job_id/job_name 即评分（职位库命中 → 结构化要求/备注/话术；
    # 未命中 → 最小上下文（仅职位名）走隐含要求路径，沿袭 v1「带职位名就评」语义；
    # 两者皆无 → job_ctx=None，VL 提示词要求 score=null（只出总结，沿袭「未关联职位跳过评分」）
    job_ctx = None
    if (payload.get("job_id") or payload.get("job_name") or "").strip():
        job_ctx = await asyncio.to_thread(
            recruiting_match_service._load_job_context,
            tenant_id,
            payload.get("job_id"),
            payload.get("job_name"),
        ) or {"job_name": payload.get("job_name")}

    # 切片（Pillow，同步 CPU 活放线程池）与 VL 调用都失败-loud，此处统一转错误码
    try:
        bands = await asyncio.to_thread(resume_vl_service.slice_stitched_image, stitched_b64)
        evaluation = await resume_vl_service.evaluate_resume(
            bands, candidate_name, job_ctx
        )
    except resume_vl_service.ResumeVLModelError as e:
        # 模型配置不自洽（改了缺省 model 没同步白名单等）：batch 该调用在 per-item try
        # 之外，不接住会整批中断——统一转错误码 fail-loud
        logger.error(f"后端日志：简历 VL 模型配置非法 tenant={tenant_id} candidate={candidate_name}: {e}")
        return "RESUME_VL_FAILED", f"简历识别模型配置非法：{e}", None
    except resume_vl_service.ResumeVLError as e:
        logger.error(f"后端日志：简历云端评估失败 tenant={tenant_id} candidate={candidate_name}: {e}")
        return "RESUME_VL_FAILED", f"简历云端识别失败（重试后仍失败）：{e}", None

    # 姓名门（决策⑨，评分第一道门）：不符直接返回，不入库不扣费不打分；全量日志
    # 必含 name_seen——排障区分「识别误读」（重试可救）与「真点错人」（流程问题）
    name_seen = evaluation.get("name_seen") or ""
    if not resume_vl_service.resume_name_matches(candidate_name, name_seen):
        logger.error(
            f"后端日志：简历姓名核对不匹配（不入库不扣费不打分） tenant={tenant_id} "
            f"device={device_id} invocation={invocation_id} session={session_id} user={user_id} "
            f"candidate_name={candidate_name} name_seen={name_seen} bands={len(bands)} "
            f"model={evaluation.get('model')}——长图见 invocation result_json 可人工核对"
        )
        return "RESUME_NAME_MISMATCH", (
            f"姓名核对不匹配（页面候选人「{candidate_name}」与简历所示「{name_seen}」不一致）："
            "疑似点击错位打开了其他候选人的简历，已跳过不入库不扣费，请人工核对后重试"
        ), None

    # 回填（ocr_text/ocr_chars 不再存在；ocr_engine=实际模型名，决策④）
    payload["resume_summary"] = evaluation.get("resume_summary")
    payload["key_info"] = evaluation.get("key_info")
    payload["ocr_engine"] = evaluation.get("model") or "unknown"
    payload.pop("ocr_accel", None)
    # 阈值随 evaluation 带出（入库后回写 match_status 用；无职位 None → 不回写 match_*）
    evaluation["match_threshold"] = (job_ctx or {}).get("match_threshold")
    return None, None, evaluation


async def _bill_resume_recognition(
    tenant_id: str,
    user_id: Optional[str],
    session_id: Optional[str],
    invocation_id: Optional[str],
    device_id: Optional[str] = None,
) -> None:
    """简历识别费按份直记（复用弹层自愈「编排层直记」模式，2026-09-17 去 OCR 化设计 §4.3）。

    时机（v2）：**VL 评估成功且姓名门通过后即扣**（评分成功 = 服务已交付；其后入库失败
    不退，成本真实发生，失败场景日志告警可对账）。无独立 invocation，走 record_tool_usage
    直记台账。计费失败只告警不影响入库结果（台账可对账）；价格 ≤0（总开关关/配置 0）不落账。
    """
    price = resume_recognition_price()
    if price <= 0:
        return
    try:
        await asyncio.to_thread(
            ClientUsageLogDB.record_tool_usage,
            tenant_id=tenant_id,
            tool_name=RESUME_RECOGNITION_TOOL_NAME,
            credit_cost=price,
            invocation_id=invocation_id,
            session_id=session_id,
            user_id=user_id,
            device_id=device_id,
        )
    except Exception as e:  # noqa: BLE001 计费失败不影响入库结果
        logger.opt(exception=True).error(
            f"后端日志：简历识别费落账失败（不影响入库结果）tenant={tenant_id} "
            f"invocation={invocation_id}: {e}"
        )


class LocalToolProxyTool(BaseTool):
    """LOCAL_REQUIRED 本地代理工具基类：云端创建 invocation，本机 Runtime 执行"""

    # 候选实现由Assembly按受信目录/角色配置注册；Runtime再按actor设备能力投影。
    catalog = False
    execution_target = ExecutionTarget.LOCAL_REQUIRED
    category = "local_boss"
    provider_key = "boss-recruiting"
    # invocation 行 provider_key（claim 过滤键）：None → 行 NULL（boss 既有行为，
    # 任意设备可领 + claim 侧 catalog 校验兜底）；其他 Provider 覆写为自己的
    # key，让行级 claim 过滤只派给覆盖该 provider 的设备（weixin_name_resolve 先例）
    invocation_provider_key: Optional[str] = None
    # 设备能力不含本工具 provider 时的引导文案（BOSS 使用基类原文案）
    unsupported_provider_message = (
        "选定设备不支持 BOSS 招聘操作。请确认本机 Runtime 已启用 boss-recruiting 能力后再试"
    )
    # 非 durable 旧路径的观察窗（超时 request_cancel+TIMEOUT）；Phase 4 起 durable
    # 路径不把它持久化为任务总时限（见 _poll_invocation），写动作子类仍改 10 分钟
    timeout_seconds = 180
    # 弹层自愈主体标记：False 的工具失败后不再触发自愈（overlay 原语自身防递归）
    heal_eligible = True
    # Server-owned adapter policy; CLI facts and model output cannot grant replay.
    visual_recovery_policy: Optional[str] = None
    unknown_effect_notice = UNKNOWN_EFFECT_NOTICE
    boss_login_recovery = True

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from src.local_tools.lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from src.local_tools.overlay_flow import run_base
            return await run_base(self,operation,kwargs)
        tenant_id = kwargs.get("_trusted_tenant_id")
        user_id = kwargs.get("_trusted_user_id")
        session_id = kwargs.get("_session_id")
        progress_queue = kwargs.get("_progress_queue")

        if not tenant_id or not user_id:
            return {"success": False, "code": "NO_IDENTITY",
                    "message": "无法确定用户身份，请重新登录后再试"}

        # 参数级业务校验（如 boss_filter 至少一个条件）
        args = {k: v for k, v in kwargs.items() if not k.startswith("_")}
        args_error = self._validate_args(args)
        if args_error:
            return {"success": False, "code": "INVALID_ARGS", "message": args_error}

        # 1. 设备闸门（不通过则不创建 invocation）
        try:
            device, gate_error = await self._find_ready_device(tenant_id, user_id)
        except Exception as e:
            # 表未迁移（relation does not exist）等基础设施异常不应把 psycopg2 原文抛给用户
            logger.opt(exception=True).error(f"后端日志：本地工具设备闸门查询失败 tool={self.name}: {e}")
            return {"success": False, "code": "DEVICE_UNAVAILABLE",
                    "message": "本地工具服务未就绪（云端未完成初始化），请联系管理员"}
        if device is None:
            return {'success': False, 'code': 'DEVICE_UNAVAILABLE', 'effect': 'none',
                'recovery_action': 'connect_original_device',
                'message': f'{gate_error or "原执行设备不可用"}。请确认原执行电脑的 Runtime 已启动、联网且设备可用，再在本会话继续。'}

        if kwargs.get('_resume_expected_device_id') is not None and str(device['id']) != kwargs['_resume_expected_device_id']:
            return {'success': False, 'code': 'DEVICE_UNAVAILABLE', 'message': '原筛选设备已变更，未重新读取'}

        # 2. 计费预检（仅收费工具：SaaS 模式下余额 ≤0 阻断，不建 invocation、设备不出工）
        credit_price = self._tool_credit_price()
        if credit_price > 0:
            blocked_message = await self._tenant_credit_blocked(tenant_id)
            if blocked_message:
                return {"success": False, "code": "NO_CREDIT", "message": blocked_message,
                        "effect": None, "data": None, "invocation_id": None}

        # 3. 下发 + 轮询终态
        result = await self._dispatch_and_wait(tenant_id, user_id, session_id, device, args, progress_queue)

        if args.get("followup_resume_id"):
            return result
        from .boss_visual_recovery import cli_owns_recovery, is_visual_failure, recover_operation, recovery_arguments
        from .execution_receipts import has_receipt_effect_conflict
        if has_receipt_effect_conflict(result):
            return result
        if cli_owns_recovery(result):
            return result
        if is_visual_failure(self, result):
            async def dispatch(name, branch, visual_args):
                tool = self if name == self.name else BossOverlayInspectTool() if name == 'boss_overlay_inspect' else BossOverlayDismissTool()
                return await tool._dispatch_and_wait(tenant_id, user_id, session_id, device,
                    recovery_arguments(result, args, visual_args), progress_queue)
            return await recover_operation(self, result, dispatch)

        if isinstance(result.get('data'), dict) and 'operation_recovery' in result['data']:
            return result  # Invalid/new facts never downgrade into legacy text recovery/replay.

        # 4. 弹层自愈：失败且为可自愈码（UI_CHANGED/BUSY，弹层遮挡的典型症状）→ 关闭弹层后重试一次
        if not result.get("success") and result.get("code") in HEALABLE_ERROR_CODES and self.heal_eligible:
            result = await self._heal_overlay(tenant_id, user_id, session_id, device, args, progress_queue, result)
        return result

    async def _dispatch_and_wait(
        self,
        tenant_id: str,
        user_id: str,
        session_id: Optional[str],
        device: Dict[str, Any],
        args: Dict[str, Any],
        progress_queue: Optional[asyncio.Queue],
        *,
        plugin_manifest_digest: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建 invocation + 轮询 events/state 至终态/超时：终态映射（计费在 write_result 落库侧）

        创建经 LocalInvocationService.enqueue（本地操作通道统一入口，聊天代理与场景执行器
        共用；对外行为/envelope 不变——此处不传 business_kind/dedupe_key，走普通插入路径）。
        """
        from src.local_tools.service import LocalInvocationService

        from src.local_tools.lifecycle import current_local_operation
        operation = current_local_operation()
        try:
            if self.name in ('boss_read_chat', 'boss_send_to') and any(
                    k in args for k in ('followup_resume_id', 'exchange', 'followup')):
                from .boss_followup import STOP, resolve
                rid = args.get('followup_resume_id')
                sending = self.name == 'boss_send_to'
                if (type(rid) is not int or set(args) != (
                        {'to', 'exchange', 'followup_resume_id'} if sending else {'followup_resume_id'})
                        or sending and args.get('exchange') not in ('phone', 'wechat')):
                    return dict(success=False, code='INVALID_ARGS', effect='none',
                                message='跟进仅传 followup_resume_id；交换申请另传 to 和 exchange，不附消息或其他参数')
                if (not _declares_card_field(device, self.name, 'followup')
                        or sending and not _declares_card_field(device, self.name, 'exchange')):
                    return dict(success=False, code='LOCAL_DEVICE_UNSUPPORTED', effect='none',
                                message='当前插件未声明招呼跟进能力，未执行，请升级 BOSS 插件')
                plugin_manifest_digest = device['capabilities_json']['plugin_manifest_digests'][self.provider_key]
                bound = await asyncio.to_thread(resolve, tenant_id, user_id, rid)
                if not bound or sending and args['to'] != bound['name']:
                    raise repository.DeviceOperationUnresolved(STOP)
                bound = dict(bound)
                replied = bound.pop('reply_verified', False)
                args = {'followup': bound, **({k:args[k] for k in ('to','exchange')} if sending else {})}
                if sending and replied and _declares_card_field(device, self.name, 'reply_verified'):
                    args['reply_verified'] = True
            if operation is not None:
                from src.local_tools.durable_flow import original_invocation
                invocation = await original_invocation(self, operation, device, args,
                    **({'plugin_manifest_digest': plugin_manifest_digest}
                       if plugin_manifest_digest is not None else {}))
            else:
                invocation = await asyncio.to_thread(
                    LocalInvocationService().enqueue,
                    tenant_id=tenant_id, user_id=user_id, device_id=str(device["id"]),
                    tool_name=self.name, arguments=args, session_id=session_id,
                    provider_key=self.provider_key if plugin_manifest_digest else self.invocation_provider_key,
                    **({'business_ref': {'plugin_manifest_digest': plugin_manifest_digest}}
                       if plugin_manifest_digest is not None else {}),
                )
        except repository.ResumeContinuationConflict as conflict:
            return {'success': False, 'code': 'STALE_CONTINUATION', 'effect': 'none',
                'message': '该筛选引用已有后续批次，请使用最新结果；原调用未完成时先等待，不重读',
                'data': {'latest_invocation_id': conflict.invocation_id}, 'invocation_id': None}
        except repository.DeviceOperationUnresolved as error:
            from .ranked_greeting import MESSAGE, STOP
            from . import boss_followup
            messages = {
                boss_followup.STOP: boss_followup.stop_message(self.name),
                STOP: MESSAGE,
                PLUGIN_CHANGED_CODE: PLUGIN_CHANGED_MESSAGE,
                'LOCAL_DEVICE_NOT_SELECTED': '已选 Runtime 发生变化，本次操作未派发。',
                'LOCAL_DEVICE_OFFLINE': '原执行设备离线，未派发；请保持原 Runtime 在线。',
                'LOCAL_DEVICE_UNSUPPORTED': '原设备不支持此工具，未派发；请检查原设备插件版本。',
                'LOCAL_DEVICE_NOT_READY': '原设备已撤销或未就绪，未派发；请检查原设备连接。',
                'LOCAL_RECOVERY_BUSY': '原设备正在核对或停止旧执行，未派发；请等待核对完成。',
            }
            return {'success': False, 'code': str(error), 'effect': 'none',
                'invocation_id': None, 'data': None,
                'message': messages.get(str(error), '原设备仍有未决操作，未派发；请核对原回执或结束旧等待。')}
        invocation_id = str(invocation["id"])
        logger.info(
            f"后端日志：本地工具 invocation 已创建 id={invocation_id} "
            f"tool={self.name} device={device['id']} tenant={tenant_id} session={session_id}"
        )
        self._push_progress(progress_queue, {
            "type": "started",
            "invocation_id": invocation_id,
            "text": f"⏳ 已下发到本机执行：{self.display_name}",
        })

        return await self._poll_invocation(invocation, tenant_id, progress_queue,
            durable=operation is not None)

    async def _poll_invocation(self, invocation, tenant_id, progress_queue, *, durable=False):
        if durable:
            from src.local_tools.lifecycle import current_local_operation
            from src.services.agent_runner.auto_local_recovery import enabled, poll_owned
            operation = current_local_operation()
            if (operation is not None and operation.branch == 'main' and operation.ordinal == 0
                    and enabled(operation.owner, self.provider_key)):
                return await poll_owned(self, operation, invocation, tenant_id, progress_queue)
        return await self._poll_invocation_once(invocation, tenant_id, progress_queue, durable=durable)

    async def _poll_invocation_once(self, invocation, tenant_id, progress_queue, *, durable=False, observe_queue=None):
        """Keep the original wire/event polling; durable owners observe the persisted call.

        Phase 4（观察与执行解耦）：durable 观察不再有 Runner 侧墙钟总时限。
        - 行上存有旧 deadline（存量投影）：到期仍进 LOCAL_DEADLINE_VERIFICATION_REQUIRED，
          既有持久事实不忽略；
        - 无 deadline（新绑定）：执行健康性以设备活动续租为准——租约停续且无回执时
          交给权威清扫器 expire_stale_claims 收敛为 unknown（效果未知保护保留）；
          queued 尚无执行归属，继续等待（出口：设备领取 / 显式取消）；
        - 非 durable 旧路径：本地 timeout_seconds 观察窗 + request_cancel + TIMEOUT 不变。
        """
        invocation_id = str(invocation['id'])

        seq_cursor = 0
        loop = asyncio.get_event_loop()
        deadline = loop.time() + self.timeout_seconds
        durable_deadline = invocation.get('deadline_at') if durable else None
        while True:
            events = await asyncio.to_thread(repository.list_events, invocation_id, seq_cursor)
            for event in events:
                seq_cursor = max(seq_cursor, event["seq"])
                self._push_progress(progress_queue, {
                    "type": "progress",
                    "invocation_id": invocation_id,
                    "text": self._format_event_text(event),
                })

            invocation = await asyncio.to_thread(
                repository.get_invocation, invocation_id, tenant_id
            )
            if invocation and invocation["state"] in repository.TERMINAL_STATES:
                result = self._map_terminal(invocation)
                return self._attach_credit_cost(invocation, result)

            if observe_queue is not None and invocation and invocation['state'] == 'queued':
                await observe_queue(invocation)
            if durable:
                if ((invocation or {}).get("state") == "cancel_requested"
                        and not (invocation or {}).get("result_json")
                        and self._stop_verified_covered(invocation_id)):
                    # R10 停稳已核（契约「停止与接续」）：v3 停稳证明已覆盖本原调用
                    # （受管停止已证明执行停稳），行仍 cancel_requested 且无回执——
                    # 继续轮询只是等租约过期（生产领取租约 60s，用户多等剩余租约）。
                    # 立即把「业务效果未知」事实交回原任务（与租约收敛同一
                    # EXECUTION_UNKNOWN 形态，overlay_flow._known 按同一停稳事实放行），
                    # 不等 deadline/租约、不重放该调用；已有回执仍走上方既有终态消费。
                    # 无停稳证明保持原等待（回归锚）。
                    result = self._map_terminal({**invocation, "state": "unknown",
                        "effect": "unknown", "result_json": None,
                        "error_message": "原操作已停稳但业务回执未送达"})
                    return self._attach_credit_cost(invocation, result)
                if durable_deadline is not None:
                    if datetime.now(durable_deadline.tzinfo) >= durable_deadline:
                        from src.local_tools.durable_flow import LocalContinuationRequired
                        raise LocalContinuationRequired('LOCAL_DEADLINE_VERIFICATION_REQUIRED', invocation_id)
                elif (invocation or {}).get("state") in ('claimed', 'running', 'cancel_requested'):
                    stale = await asyncio.to_thread(
                        repository.claim_lease_expired, invocation_id, tenant_id)
                    if stale:
                        # 活动续租停止且无回执：权威清扫器把租约过期执行收敛为
                        # unknown，下一轮读到终态走 EXECUTION_UNKNOWN（效果未知保护）。
                        await asyncio.to_thread(repository.expire_stale_claims)
                        continue
            elif loop.time() >= deadline:
                # TIMEOUT 是 proxy 本地码：云端状态机由 request_cancel 推进，不受影响
                await asyncio.to_thread(repository.request_cancel, invocation_id, tenant_id)
                logger.warning(
                    f"后端日志：本地工具 invocation 超时 id={invocation_id} tool={self.name}，已请求取消"
                )
                return {
                    "success": False,
                    "code": "TIMEOUT",
                    "message": f"等待本机执行超时（约 {self.timeout_seconds // 60} 分钟）。"
                               "请确认本机 Runtime 在线后重试",
                    "effect": None,
                    "data": None,
                    "invocation_id": invocation_id,
                }

            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    @staticmethod
    def _stop_verified_covered(invocation_id: str) -> bool:
        """R10（契约「停止与接续」）：原调用是否被本 Worker checkpoint
        verified_local_invocations（v3 受管停稳已核）覆盖。

        判定数据来自 Worker 直接持有的 owner（DurableControl.envelope 随领取载入，
        与 overlay_flow._known 同一读取方式），不做服务端查询；无 owner 上下文
        （旧链路）视为未覆盖，语义不变。
        """
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        envelope = getattr(getattr(getattr(operation, 'owner', None), 'root', None),
            'envelope', None) or {}
        return str(invocation_id) in (envelope.get('verified_local_invocations') or [])

    # ==================== 设备闸门 ====================

    async def _find_ready_device(
        self, tenant_id: str, user_id: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """查 selected + active + 在线（≤30s）+ capabilities 含本工具 provider 的设备。

        返回 (device, None) 或 (None, 中文引导文案)。任一条件不满足都不允许创建 invocation。
        """
        devices = await asyncio.to_thread(repository.list_devices, tenant_id, user_id)
        if not devices:
            return None, "未找到已配对的本地设备。请点击左侧菜单栏底部的用户名，在弹出菜单中选择『本地工具』，在打开的页面生成配对码并启动本机 Runtime 完成绑定，然后再试"

        selected = [d for d in devices if d.get("selected") and d.get("status") == "active"]
        if not selected:
            return None, "尚未选定本地设备。请点击左侧菜单栏底部的用户名，在弹出菜单中选择『本地工具』，在页面中选定一台已配对的设备，然后再试"

        device = selected[0]
        from src.local_tools.device_policy import device_ready_error
        from datetime import timezone
        ready_error = device_ready_error(device, self.name, datetime.now(timezone.utc),
            declared_provider=self.provider_key if getattr(self, 'requires_device_declaration', False) else None)
        if ready_error == 'offline':
            return None, "本机 Runtime 当前离线。请在本机启动 Runtime 并保持运行，然后再试"

        # 多 Provider 解析（M11c）：设备可同时覆盖多个 provider，
        # 本工具只需其中任一 provider 的 catalog 白名单放行即可。对 boss 单
        # Provider 设备与旧解析（get_provider_key_for_device 单键）结论一致：
        # boss 设备 → boss 键放行 boss 工具；非 boss 设备对 boss 工具同样拒绝。
        if ready_error == 'unsupported':
            return None, self.unsupported_provider_message

        return device, None

    # ==================== 终态映射 ====================

    def _map_terminal(self, invocation: Dict[str, Any]) -> Dict[str, Any]:
        """云端终态 → 工具结果 {success, code, message, effect, data, invocation_id}"""
        from .product_policy import product_policy

        original = invocation
        invocation = repository.observed_invocation(invocation)
        state = invocation.get("state")
        result_json = invocation.get("result_json") or {}
        effect = invocation.get("effect")
        error_code = invocation.get("error_code") or result_json.get("code")
        error_message = invocation.get("error_message") or result_json.get("message")
        base = {
            "effect": effect,
            "data": result_json.get("data"),
            "invocation_id": str(invocation.get("id")),
        }
        if (self.name in ('boss_greet','boss_greet_detail','boss_greet_selected')
                and isinstance(base['data'], dict) and isinstance(base['data'].get('confirmed_items'), list)):
            base['data'] = {**base['data'], 'confirmed_items': [
                {k:v for k,v in item.items() if k != 'boss_target'} if isinstance(item, dict) else item
                for item in base['data']['confirmed_items']]}
        if project_data := product_policy(invocation.get('provider_key') or self.provider_key).get('terminal_data'):
            base['data'] = project_data(original, base['data'])

        if state == _TERMINAL_SUCCEEDED:
            result = {
                "success": True,
                "code": None,
                "message": result_json.get("message") or f"{self.display_name}执行成功",
                **base,
            }
        elif state == "cancelled" or error_code == "CANCELLED":
            result = {"success": False, "code": "CANCELLED",
                      "message": "操作已取消", **base}
        elif state == "unknown":
            # 租约过期/执行结果无法确认：必须 fail-loud，禁止重试
            result = {"success": False, "code": "EXECUTION_UNKNOWN",
                      "message": error_message or "本机执行结果无法确认", **base}
        elif state == "expired":
            result = {"success": False, "code": "EXPIRED",
                      "message": "本机执行租约过期", **base}
        else:
            # failed：DESKTOP_NOT_INTERACTIVE / CHROME_UNAVAILABLE / NOT_LOGGED_IN /
            # WRONG_PAGE / PAYWALL / UI_CHANGED / BUSY 等中文文案直传（已是用户可读）
            result = {"success": False, "code": error_code or "FAILED",
                      "message": error_message or "本机执行失败", **base}

        if self.boss_login_recovery and self.name.startswith('boss_') and result.get('code') == 'NOT_LOGGED_IN' and effect == 'none':
            result['message'] = '请在原执行电脑的原 Chrome 浏览器登录 BOSS 直聘，完成后在本会话回复“已登录，继续”。本次操作未执行。'
            result['recovery_action'] = 'login_original_browser'

        if (state in {'unknown', 'expired'} or effect == 'unknown') and self.unknown_effect_notice:
            if self.unknown_effect_notice not in result['message']:
                result['message'] = f"{result['message']}；{self.unknown_effect_notice}"
        return result

    # ==================== 计费（落库侧 write_result 同事务计费，本模块只预检/附带金额） ====================

    def _tool_credit_price(self) -> float:
        """当前工具单次积分价格（取价统一走 pricing 模块，与 write_result 落库计费同源）"""
        return tool_credit_price(self.name, provider_key=self.provider_key)

    async def _tenant_credit_blocked(self, tenant_id: str) -> Optional[str]:
        """扣费前余额预检（语义同 main._check_tenant_credit_blocked）：返回阻断文案或 None。

        租户不存在：不阻断；余额 ≤0：阻断（invocation 不创建，设备不出工）；
        检查异常：不阻断避免误伤（与对话入口同一容错取向）。
        私有云部署：跳过（客户自购 key，无积分概念，余额恒 0 不得阻断）。
        """
        if settings.deployment.private_cloud:
            return None
        try:
            from src.saas.db.tenant_db import TenantDB
            tenant = await asyncio.to_thread(TenantDB.get_by_id, tenant_id)
            if not tenant:
                return None
            if float(tenant.get("credit_balance") or 0) <= 0:
                logger.warning(
                    f"后端日志：租户 {tenant_id} 积分余额耗尽，阻断本地工具调用 tool={self.name}"
                )
                return "积分余额已耗尽，无法执行该操作，请联系管理员充值后再试"
        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：本地工具计费预检异常 tool={self.name}: {e}")
            return None
        return None

    @staticmethod
    def _attach_credit_cost(invocation: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        """把 write_result 落库侧同事务计费的实扣金额附进 LLM 可见的 data。

        仅成功结果且实扣金额存在（>0）时附加；credit_cost 为 NULL（计费降级/历史行）
        或 0（免费工具）时保持 data 原形，不给上下文添噪音。
        """
        credit_cost = invocation.get("credit_cost")
        if not result.get("success") or not credit_cost:
            return result
        data = result.get("data")
        if isinstance(data, dict):
            return {**result, "data": {**data, "credit_cost": float(credit_cost)}}
        return result

    # ==================== 弹层自愈（overlay heal，2026-08-31） ====================

    async def _heal_overlay(
        self,
        tenant_id: str,
        user_id: str,
        session_id: Optional[str],
        device: Dict[str, Any],
        args: Dict[str, Any],
        progress_queue: Optional[asyncio.Queue],
        original_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        """失败后的弹层自愈：导出候选 → 启发式/LLM 选关闭控件 → 关闭 → 重试原操作一次。

        设计（docs/design/recruiting/boss-overlay-heal-design.md）：
        - 仅 UI_CHANGED/BUSY 触发（execute 已保证）；EXECUTION_UNKNOWN 副作用不明绝不重试
        - 自愈任何环节失败都返回原结果（data.heal 附加说明），绝不掩盖原始错误
        - 关闭控件双重白名单校验（本服务 + CLI 端），LLM 只能挑关闭语义控件，绝不误点领取/开通
        - 重试成功才收自愈专项费 overlay_heal_price（LLM 成本），原工具费按重试结果正常计
        """
        cfg = settings.boss_tool_billing
        if not cfg.overlay_heal_enabled:
            return original_result
        logger.warning(
            f"后端日志：本地工具失败且疑似弹层遮挡，触发弹层自愈 tool={self.name} "
            f"code={original_result.get('code')}"
        )
        self._push_progress(progress_queue, {
            "type": "progress",
            "text": "检测到页面异常（疑似弹层遮挡），正在尝试智能识别关闭…",
        })
        try:
            inspect_result = await BossOverlayInspectTool().execute(
                _trusted_tenant_id=tenant_id, _trusted_user_id=user_id, _progress_queue=progress_queue)
            inspect_data = (inspect_result.get("data") or {}) if inspect_result.get("success") else {}
            candidates = inspect_data.get("candidates")
            icon_candidates = inspect_data.get("icon_candidates")
            if not candidates and not icon_candidates:
                logger.info(f"后端日志：弹层自愈放弃（候选清单为空/导出失败）tool={self.name}")
                return self._with_heal_info(original_result, dismissed_text=None, llm_used=False)

            dismiss_text = overlay_heal_service.pick_heuristic(candidates or [], icon_candidates)
            llm_used = False
            if not dismiss_text:
                llm_used = True
                dismiss_text = await overlay_heal_service.pick_dismiss_text_with_llm(
                    tenant_id, user_id, candidates or [], icon_candidates)
            if not dismiss_text:
                self._push_progress(progress_queue, {
                    "type": "progress",
                    "text": "未识别到可安全关闭的弹层，请人工查看页面",
                })
                return self._with_heal_info(original_result, dismissed_text=None, llm_used=llm_used)

            dismiss_result = await BossOverlayDismissTool().execute(
                _trusted_tenant_id=tenant_id, _trusted_user_id=user_id,
                _progress_queue=progress_queue, text=dismiss_text)
            if not dismiss_result.get("success"):
                self._push_progress(progress_queue, {
                    "type": "progress",
                    "text": f"弹层「{dismiss_text}」关闭失败，请人工查看页面",
                })
                return self._with_heal_info(original_result, dismissed_text=dismiss_text,
                                            llm_used=llm_used, dismissed=False)

            self._push_progress(progress_queue, {
                "type": "progress",
                "text": f"已关闭弹层「{dismiss_text}」，正在重试：{self.display_name}",
            })
            retry_result = await self._dispatch_and_wait(
                tenant_id, user_id, session_id, device, args, progress_queue)
            healed = bool(retry_result.get("success"))
            if healed:
                heal_price = self._heal_price()
                if heal_price > 0:
                    try:
                        await asyncio.to_thread(
                            ClientUsageLogDB.record_tool_usage,
                            tenant_id=tenant_id,
                            tool_name=OVERLAY_HEAL_TOOL_NAME,
                            credit_cost=heal_price,
                            device_id=str(device["id"]),
                            invocation_id=retry_result.get("invocation_id"),
                            session_id=session_id,
                            user_id=user_id,
                        )
                    except Exception as e:  # noqa: BLE001 计费失败不影响自愈结果
                        logger.opt(exception=True).error(
                            f"后端日志：弹层自愈计费落账失败 tool={self.name}: {e}")
            else:
                self._push_progress(progress_queue, {
                    "type": "progress",
                    "text": "弹层已关闭但重试仍失败，请人工查看页面",
                })
            return self._with_heal_info(retry_result, dismissed_text=dismiss_text,
                                        llm_used=llm_used, dismissed=True, healed=healed)
        except Exception as e:  # noqa: BLE001 自愈异常绝不吞掉原错误
            logger.opt(exception=True).error(
                f"后端日志：弹层自愈异常（返回原错误）tool={self.name}: {e}")
            return self._with_heal_info(original_result, dismissed_text=None, llm_used=False)

    @staticmethod
    def _with_heal_info(
        result: Dict[str, Any],
        dismissed_text: Optional[str],
        llm_used: bool,
        dismissed: Optional[bool] = None,
        healed: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """把自愈过程信息附进 data.heal（data 为 None/dict 时合并；其余形状保持原样）"""
        info: Dict[str, Any] = {"attempted": True, "dismissed_text": dismissed_text, "llm_used": llm_used}
        if dismissed is not None:
            info["dismissed"] = dismissed
        if healed is not None:
            info["healed"] = healed
        data = result.get("data")
        if data is None or isinstance(data, dict):
            return {**result, "data": {**(data or {}), "heal": info}}
        return result

    def _heal_price(self) -> float:
        return overlay_heal_price()

    # ==================== 进度 ====================

    @staticmethod
    def _push_progress(progress_queue: Optional[asyncio.Queue], event: Dict[str, Any]) -> None:
        if progress_queue is not None:
            progress_queue.put_nowait(event)

    def _format_event_text(self, event: Dict[str, Any]) -> str:
        message = (event.get("message") or "").strip()
        current, total = event.get("current"), event.get("total")
        if not message:
            message = f"{self.display_name}进行中"
        if current is not None and total:
            return f"⏳ {message} {current}/{total}"
        return f"⏳ {message}"

    # ==================== 子类钩子 ====================

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        """参数级业务校验，返回中文错误文案；None 表示通过"""
        return None


# ==================== 8 个 BOSS 工具 ====================


class BossFilterRowInput(BaseModel):
    model_config = {"extra": "forbid"}
    label: str = Field(..., min_length=1, description="boss_filter_options 返回的真实行标签")
    options: List[str] = Field(..., min_length=1, description="该行真实精确选项；不支持模糊值或范围控件")

    @field_validator("label", "options")
    @classmethod
    def nonblank(cls, value):
        values = value if isinstance(value, list) else [value]
        if any(not item.strip() for item in values):
            raise ValueError("筛选标签与选项不得为空白")
        return value


class BossAgeRangeInput(BaseModel):
    model_config = {"extra": "forbid"}
    min: Optional[int] = Field(None, ge=16, le=45, strict=True)
    max: Optional[int] = Field(None, ge=16, le=45, strict=True, description="null代表页面不限，不是46岁")

    @model_validator(mode="after")
    def valid_range(self):
        if not self.model_fields_set or ("min" in self.model_fields_set and self.min is None) or (self.max is not None and self.max < (self.min or 16)):
            raise ValueError("年龄范围至少提供一端，且下限不得大于上限")
        return self


class BossCardAgeRangeInput(BaseModel):
    """boss_resume_batch 的卡片年龄范围（点击候选人卡片前按列表卡片年龄匹配，不操作页面滑块）。"""
    model_config = {"extra": "forbid"}
    min: Optional[int] = Field(None, ge=16, le=80, strict=True)
    max: Optional[int] = Field(None, ge=16, le=80, strict=True, description="null表示不限上限")

    @model_validator(mode="after")
    def valid_range(self):
        # 显式 min=null 只在 max 也未给出有效值时才算「未提供一端」：{"min": null, "max": 40} 合法，
        # 与文档示例 {"min": 25, "max": null} 对称；下发前由 json_age 去掉 min。
        if not self.model_fields_set or ("min" in self.model_fields_set and self.min is None and self.max is None) or (self.max is not None and self.max < (self.min or 16)):
            raise ValueError("年龄范围至少提供一端，且下限不得大于上限")
        return self


def _filter_label(label: str) -> str:
    return label.replace("[单选]", "").strip()


def _is_vip_filter(label: str) -> bool:
    # 未知动态行按高级处理，避免旧设备静默忽略会员门禁。
    return _filter_label(label) not in {"经验要求", "学历要求", "求职状态", "薪资待遇"}


def _vip_filter_args(args: Dict[str, Any]) -> bool:
    return bool(args.get("age") or args.get("membership_account_ref")) or args.get("first_degree_only") is not None or any(_is_vip_filter(row["label"]) for row in args.get("filters") or [])


def _extended_filter_args(args: Dict[str, Any]) -> bool:
    return bool(args.get("filters") or args.get("age") or args.get("membership_hint") or args.get("membership_account_ref")) or args.get("first_degree_only") is not None


def _filter_probe_covers_request(data: Dict[str, Any], args: Dict[str, Any]) -> bool:
    """部分探查仅证明已读行可用；未读行不能阻塞已确认的筛选子集。"""
    if data.get("probe_complete") is True:
        return True
    if data.get("probe_complete") is not False or not isinstance(data.get("rows"), list) or not data["rows"]:
        return False
    unreadable = data.get("unreadable_rows", [])
    if not isinstance(unreadable, list):
        return False

    def readable_row(label):
        if any(isinstance(row, dict) and isinstance(row.get("label"), str)
               and _filter_label(row["label"]) == _filter_label(label)
               for row in unreadable):
            return None
        matches = [row for row in data["rows"] if isinstance(row, dict)
                   and isinstance(row.get("label"), str) and _filter_label(row["label"]) == _filter_label(label)]
        return matches[0] if len(matches) == 1 else None

    requested = list(args.get("filters") or [])
    for key, label in (("experience", "经验要求"), ("educations", "学历要求"), ("salary", "薪资待遇")):
        value = args.get(key)
        if value:
            requested.append({"label": label, "options": value if isinstance(value, list) else [value]})
    for item in requested:
        row = readable_row(item["label"])
        if not row or row.get("control") != "options" or not isinstance(row.get("options"), list):
            return False
        if not all(isinstance(option, str) and option.strip() in row["options"] for option in item["options"]):
            return False
        if len(item["options"]) > 1 and row.get("selection") != "multiple":
            return False
    if args.get("age"):
        row = readable_row("年龄")
        limits = row.get("range") if row else None
        if not row or row.get("control") != "range" or not isinstance(limits, dict):
            return False
        if type(limits.get("min")) is not int or type(limits.get("max")) is not int:
            return False
        age = args["age"]
        minimum, maximum = age.get("min", 16), age.get("max")
        if not limits["min"] <= minimum <= limits["max"]:
            return False
        if maximum is None:
            if limits.get("unlimited") is not True:
                return False
        elif not minimum <= maximum <= limits["max"]:
            return False
    if args.get("first_degree_only") is not None:
        school = readable_row("院校")
        if not school or school.get("control") != "options":
            return False
    return True


def _filter_evidence_skips(data: Dict[str, Any]) -> Optional[set]:
    """回执 data.filter_evidence（version=1）声明的「无效跳过」请求项集合 {(field, path)}。

    CLI 是业务回执唯一生产者：清洗跳过的请求项凭此声明豁免逐行核验（设计「BOSS 筛选参数
    容错」R5）。版本未知、形状异常或含未登记字段 → 返回 None，按旧回执处理不豁免任何项
    （已交付旧 CLI 无此字段，行为逐字不变）。
    """
    evidence = data.get("filter_evidence")
    if not isinstance(evidence, dict) or type(evidence.get("version")) is not int or evidence["version"] != 1:
        return None
    skipped = evidence.get("skipped")
    if not isinstance(skipped, list):
        return None
    records = set()
    for item in skipped:
        if not isinstance(item, dict):
            return None
        field, path = item.get("field"), item.get("path")
        if field not in ("experience", "salary", "educations", "first_degree_only") \
                or not isinstance(path, str) or item.get("reason") != "invalid_value":
            return None
        records.add((field, path))
    return records


def _verify_core_filter_rows(args: Dict[str, Any], data: Dict[str, Any]) -> bool:
    """高级项跳过时，普通核心条件仍须由真实逐行回执证明生效。

    回执 filter_evidence 声明为「无效跳过」的请求项豁免核验（CLI 已按未填写处理并出具
    证据）；某维度全部请求项被豁免时不要求该行出现在回执（替换语义下该维度未被设置）。
    其余请求项照旧逐项核验，核验强度不降。
    """
    rows = data.get("applied_rows")
    if not isinstance(rows, list):
        return False
    substitutions = data.get("substitutions", [])
    if not isinstance(substitutions, list):
        return False
    skips = _filter_evidence_skips(data)
    for key, label in (("experience", "经验要求"), ("educations", "学历要求"), ("salary", "薪资待遇")):
        raw = args.get(key)
        if not raw:
            continue
        values = raw if isinstance(raw, list) else [raw]
        expected = []
        all_skipped = True
        for index, requested in enumerate(values):
            if skips is not None and (key, f"{key}[{index}]" if isinstance(raw, list) else key) in skips:
                continue
            all_skipped = False
            requested = requested.strip()
            changes = [s for s in substitutions if isinstance(s, dict) and isinstance(s.get("row"), str)
                       and _filter_label(s["row"]) == label and s.get("requested") == requested]
            if len(changes) > 1 or (changes and (not isinstance(changes[0].get("matched"), str) or not changes[0]["matched"].strip())):
                return False
            matched = changes[0]["matched"].strip() if changes else requested
            if matched != "不限":
                expected.append(matched)
        if all_skipped:
            continue
        matches = [r for r in rows if isinstance(r, dict) and isinstance(r.get("label"), str) and _filter_label(r["label"]) == label]
        if len(matches) != 1 or not isinstance(matches[0].get("options"), list):
            return False
        actual = matches[0]["options"]
        if any(not isinstance(option, str) for option in actual):
            return False
        # 旧education支持“中专/中技”与页面“中专/中技”等空白变体；范围映射必须有substitutions。
        normalize = lambda value: "".join(value.split()).replace("K", "").replace("k", "").upper()
        if [normalize(s) for s in actual] != [normalize(s) for s in expected]:
            return False
    return True


class BossFilterInput(BaseModel):
    experience: Optional[str] = Field(None, description="经验档位，如「3-5年」；省略会清空该维度")
    educations: Optional[List[str]] = Field(None, description="学历档位列表，可多选，如 [\"本科\", \"硕士\"]；省略会清空该维度")
    salary: Optional[str] = Field(None, description="薪资档位，如「10-20K」；省略会清空该维度")
    filters: Optional[List[Annotated[Dict[str, Any], WithJsonSchema(BossFilterRowInput.model_json_schema())]]] = Field(None, description="用户当轮补充的页面精确行筛选；与职位默认条件合并，不回写数据库")
    options_ref: Optional[str] = Field(None, description="扩展条件必填：本次 boss_filter_options 成功结果的 invocation_id，用于确认同设备支持扩展参数")
    age: Optional[Annotated[Dict[str, Any], WithJsonSchema(BossAgeRangeInput.model_json_schema())]] = Field(None, description="仅当同次 boss_filter_options 返回的 supported_fields 含 age 时可用；不含 age 的设备传入会在触达页面前被拒绝，年龄条件改在 boss_resume_batch 传 age（点击候选人卡片前按卡片年龄匹配），不要因此放弃年龄条件")
    first_degree_only: Optional[bool] = Field(None, strict=True, description="院校筛选附加的只看第一学历；需先选院校，属于VIP条件")
    membership_hint: Optional[Literal["vip", "non_vip"]] = Field(None, description="仅用户明确确认当前登录账号会员状态后传入；只在页面身份未知时使用，不覆盖非VIP或付费弹窗证据")
    membership_account_ref: Optional[str] = Field(None, min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$", description="使用会员提示必填：同一次boss_filter_options返回的account_ref；绑定用户确认的登录账号，换账号失效")

    @field_validator("filters")
    @classmethod
    def json_rows(cls, value):
        return [BossFilterRowInput(**item).model_dump(exclude_unset=True) for item in value] if value is not None else None

    @field_validator("age")
    @classmethod
    def json_age(cls, value):
        return BossAgeRangeInput(**value).model_dump(exclude_unset=True) if value is not None else None


class BossFilterTool(LocalToolProxyTool):
    visual_recovery_policy = "page_state"
    name = "boss_filter"
    display_name = "BOSS 筛选牛人"
    description = (
        "在用户本机 BOSS 直聘「推荐牛人」页设置筛选条件（旧三维或页面动态行，至少一项）。"
        "替换语义：先清除原筛选，再设置提供的维度，未提供的维度不保留。"
        "先用 boss_filter_options 查询当前账号页面，将职位默认条件与聊天补充条件合并，用户当轮要求优先；"
        "活跃度只在 boss_resume_batch 或 boss_open_detail 传 activity，不用页面筛选，不依赖会员。性别、求职状态等用 filters 精确行设置，无需先入库。扩展条件须传查询结果 invocation_id 为 options_ref。"
        "仅提交探查中可匹配的行与精确选项；未匹配或不可读的条件跳过（年龄条件除外），简要告知后继续简历筛选，无需确认忽略。"
        "全部条件未匹配时不调用本工具或清除原筛选，按当前页面结果继续并说明；跳过条件仍保留在原有职位评分要求中。"
        "发生档位映射时返回 substitutions，必须说明实际档位；不可把未解析说成页面不存在。"
        "年龄条件必须生效，与会员状态无关，按设备能力选择入口：本次探查 supported_fields 含 age 时经本工具传 age；"
        "不含 age 时本工具不接受 age（传入会被拒绝），年龄条件改在 boss_resume_batch 传 age（点击候选人卡片前按卡片年龄匹配），续筛自动沿用。"
        "普通条件为经验、学历、求职状态、薪资；其他高级条件需VIP。会员未知且请求高级条件时先询问用户，"
        "用户确认后用membership_hint；非VIP或付费弹窗会屏蔽高级项并返回skipped_filters，必须告知哪些未执行。"
        "前置：已在推荐牛人页（不在时先 boss_goto recommend）。仅改变页面筛选，无外部副作用"
    )
    InputModel = BossFilterInput

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        if set(args) - {"experience", "educations", "salary", "filters", "options_ref", "age", "first_degree_only", "membership_hint", "membership_account_ref"}:
            return "不支持的筛选参数"
        try:
            BossFilterInput(**args)
        except Exception:
            return "筛选参数格式无效，请使用真实行标签与非空精确选项"
        if args.get("membership_hint") and not args.get("membership_account_ref"):
            return "会员提示必须绑定本次探查的account_ref，请重新查询当前登录账号"
        if not any(args.get(k) for k in ("experience", "educations", "salary", "filters", "age")) and args.get("first_degree_only") is not True:
            return "请至少提供一个筛选条件（经验、学历、薪资或页面动态行）"
        if _extended_filter_args(args) and not args.get("options_ref"):
            return "扩展筛选需先调用 boss_filter_options 并传 options_ref=查询结果 invocation_id"
        if args.get("options_ref"):
            from uuid import UUID
            try:
                UUID(args["options_ref"])
            except (ValueError, TypeError, AttributeError):
                return "options_ref 必须是本次成功查询的 invocation_id"
        return None

    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, args, progress_queue):
        # 两条执行入口共用此处：旧 Provider 可能静默丢弃未知字段，必须在派发前核验同设备探查结果。
        if _extended_filter_args(args) or args.get("options_ref"):
            try:
                probe = await asyncio.to_thread(repository.get_invocation, args.get("options_ref"), tenant_id)
                if probe:
                    probe = repository.observed_invocation(probe)
            except Exception:
                logger.opt(exception=True).error("后端日志：扩展筛选能力探查引用查询失败")
                return {"success": False, "code": "FILTER_CAPABILITY_REQUIRED", "effect": "none", "message": "无法核验设备扩展筛选能力，原筛选未改动，请重新查询后再试"}
            result = (probe or {}).get("result_json") or {}
            data = result.get("data") if isinstance(result, dict) else None
            created = (probe or {}).get("created_at")
            recent = isinstance(created, datetime) and 0 <= (datetime.now(created.tzinfo) - created).total_seconds() <= 600
            if (not probe or str(probe.get("tenant_id")) != str(tenant_id) or str(probe.get("user_id")) != str(user_id)
                    or str(probe.get("device_id")) != str(device["id"])
                    or probe.get("session_id") != session_id or probe.get("tool_name") != "boss_filter_options"
                    or probe.get("state") != "succeeded" or not recent
                    or not isinstance(data, dict) or type(data.get("filter_schema_version")) is not int
                    or data.get("filter_schema_version") not in (2, 3)
                    or data.get("filter_schema_version", 0) < (3 if _vip_filter_args(args) or args.get("membership_hint") else 2)
                    or not _filter_probe_covers_request(data, args)
                    or not isinstance(data.get("supported_fields"), list)
                    or (args.get("filters") and "filters" not in data.get("supported_fields", []))
                    or (args.get("first_degree_only") is not None and "first_degree_only" not in data.get("supported_fields", []))
                    or (args.get("membership_hint") and "membership_hint" not in data.get("supported_fields", []))
                    or (args.get("membership_account_ref") and "membership_account_ref" not in data.get("supported_fields", []))
                    or (args.get("membership_hint") and not args.get("membership_account_ref"))
                    or (args.get("membership_account_ref") and data.get("account_ref") != args.get("membership_account_ref"))):
                return {"success": False, "code": "FILTER_CAPABILITY_REQUIRED", "effect": "none",
                        "message": "当前探查尚未确认请求中的筛选条件；请只提交已识别行与精确选项，跳过未匹配条件，原筛选未改动"}
            # 探查引用有效且声明不含 age（插件已停用页面年龄滑块）：单独给出可恢复文案，
            # 覆盖「age 是唯一筛选条件」情形，避免模型去掉 age 后再调一次空 boss_filter；
            # 旧设备探查仍含 age，照旧走滑块，不经此分支。
            if args.get("age") and "age" not in data.get("supported_fields", []):
                return {"success": False, "code": "FILTER_CAPABILITY_REQUIRED", "effect": "none",
                        "message": "当前设备的 BOSS 插件不在页面设置年龄，原筛选未改动。请去掉 age 重新设置其余筛选（没有其他筛选条件时无需再调用本工具）；"
                            "年龄条件改在 boss_resume_batch 传 age（点击候选人卡片前按卡片年龄匹配），续筛自动沿用"}
        # 保留引用字段在原始 intent / durable request / replay 中一致；Provider 接受但不使用此云端引用。
        return await super()._dispatch_and_wait(tenant_id, user_id, session_id, device, args, progress_queue)

    def _map_terminal(self, invocation):
        result = super()._map_terminal(invocation)
        args = invocation.get("arguments_json") or {}
        terminal_data = result.get("data") if isinstance(result.get("data"), dict) else {}
        if result.get("success") and (_extended_filter_args(args) or args.get("options_ref") or terminal_data.get("filter_schema_version") is not None):
            data = result.get("data") if isinstance(result.get("data"), dict) else {}
            version = data.get("filter_schema_version") if isinstance(data, dict) else None
            valid = type(version) is int and version in (2, 3) and version >= (3 if _vip_filter_args(args) or args.get("membership_hint") else 2)
            rows = data.get("applied_rows") if isinstance(data, dict) else None
            skipped = data.get("skipped_filters", []) if isinstance(data, dict) else []
            member = data.get("membership", {}) if isinstance(data, dict) else {}
            member_status = member.get("status") if isinstance(member, dict) else None
            if args.get("membership_account_ref"):
                valid = valid and data.get("account_ref") == args.get("membership_account_ref")
            valid = valid and isinstance(skipped, list)
            if not isinstance(skipped, list):
                skipped = []
            skip_labels = [_filter_label(s["label"]) for s in skipped if isinstance(s, dict) and isinstance(s.get("label"), str) and s["label"].strip()]
            skip_by_label = {_filter_label(s["label"]): s for s in skipped if isinstance(s, dict) and isinstance(s.get("label"), str) and s["label"].strip()}
            requested_vip = {_filter_label(r["label"]) for r in args.get("filters") or [] if _is_vip_filter(r["label"])}
            if args.get("age"):
                requested_vip.add("年龄")
            if args.get("first_degree_only") is True:
                requested_vip.add("只看第一学历")
            valid = valid and len(skip_labels) == len(skipped) == len(set(skip_labels)) and set(skip_labels) <= requested_vip
            valid = valid and all(s.get("reason") in ("non_vip", "paywall") for s in skipped if isinstance(s, dict))
            if skip_labels:
                valid = valid and member_status == "non_vip"
            if requested_vip - set(skip_labels):
                valid = valid and member_status == "vip"
            for requested in args.get("filters") or []:
                if _filter_label(requested["label"]) in skip_labels:
                    matched_skip = skip_by_label[_filter_label(requested["label"])]
                    valid = valid and matched_skip.get("options") == [option.strip() for option in requested["options"]]
            if args.get("filters"):
                valid = valid and isinstance(rows, list)
                verified_rows = rows if isinstance(rows, list) else []
                for requested in args["filters"]:
                    label = requested["label"].replace("[单选]", "").strip()
                    matches = [row for row in verified_rows if isinstance(row, dict) and str(row.get("label", "")).replace("[单选]", "").strip() == label]
                    expected = [option.strip() for option in requested["options"] if option.strip() != "不限"]
                    if label in skip_labels:
                        valid = valid and not matches
                    else:
                        valid = valid and len(matches) == 1 and matches[0].get("options") == expected
            if version == 3:
                valid = valid and _verify_core_filter_rows(args, data)
            if args.get("age"):
                expected = {"min": args["age"].get("min", 16), "max": args["age"].get("max")}
                valid = valid and (data.get("age") is None if "年龄" in skip_labels else data.get("age") == expected)
                if "年龄" in skip_labels:
                    valid = valid and skip_by_label["年龄"].get("range") == args["age"]
            if args.get("first_degree_only") is not None:
                valid = valid and (data.get("first_degree_only") is False if "只看第一学历" in skip_labels else data.get("first_degree_only") is args["first_degree_only"])
                if "只看第一学历" in skip_labels:
                    valid = valid and skip_by_label["只看第一学历"].get("options") == ["true"]
            if not valid:
                return {**result, "success": False, "code": "EXECUTION_UNKNOWN", "effect": "unknown",
                        "message": "设备未返回完整扩展筛选的逐行校验结果，实际筛选效果未知，禁止自动重试，请核对页面"}
        return result


class BossClearFilterTool(LocalToolProxyTool):
    visual_recovery_policy = "page_state"
    name = "boss_clear_filter"
    display_name = "BOSS 清空筛选"
    description = (
        "清空用户本机 BOSS 直聘「推荐牛人」页的筛选条件。"
        "前置：已在推荐牛人页（不在时先 boss_goto recommend）。仅改变页面筛选，无外部副作用"
    )

    class InputModel(BaseModel):
        pass


class BossGotoInput(BaseModel):
    target: Literal["recommend", "chat"] = Field(
        ..., description="目标页面：recommend=推荐牛人页，chat=沟通聊天页"
    )


class BossFilterOptionsTool(LocalToolProxyTool):
    name = "boss_filter_options"
    visual_recovery_policy = "readonly"
    display_name = "BOSS 查询筛选可选档位"
    description = (
        "在用户本机 BOSS 直聘「推荐牛人」页只读探查筛选面板可识别的档位"
        "（含会员动态行与控件类型），读完自动收起面板。用于把用户口语化筛选要求"
        "（如 15k-20k、5年以上、本科及以上）映射成页面实际存在的精确档位后再调 boss_filter。"
        "部分行不可读时返回已识别rows及unreadable_rows，probe_complete=false不阻塞已识别条件；"
        "只提交rows中可匹配的条件，未匹配项跳过并继续任务，不要求用户刷新或确认忽略，不编造不可读行的数量、名称或原因。"
        "活跃度在 boss_resume_batch 或 boss_open_detail 传 activity，不按页面 VIP 条件处理。rows里的年龄行不是页面筛选项：年龄条件不在这里匹配，也不受会员状态影响；supported_fields 含 age 时在 boss_filter 传 age，"
        "不含时在 boss_resume_batch 传 age。"
        "扩展筛选使用本工具成功结果的 invocation_id 作为 boss_filter.options_ref；未解析不等于页面不存在。"
        "前置：已在推荐牛人页（不在时先 boss_goto recommend）"
    )

    class InputModel(BaseModel):
        pass


class BossGotoTool(LocalToolProxyTool):
    name = "boss_goto"
    visual_recovery_policy = "page_state"
    display_name = "BOSS 切换页面"
    description = (
        "切换用户本机 BOSS 直聘页面（recommend 推荐牛人页 / chat 沟通聊天页）。"
        "跨页面操作前必须先切换，无外部副作用。点击菜单失败时自动直跳目标页 URL 兜底，"
        "登录态有效即可到达（返回 via=url-jump 表示走了兜底）"
    )
    InputModel = BossGotoInput


class BossGreetInput(BaseModel):
    limit: int = Field(1, ge=1, le=3, description="打招呼人数，单次最多 3 人（授权上限，不可突破）")
    names: Optional[List[str]] = Field(
        None,
        min_length=1,
        max_length=3,
        description=(
            "定向打招呼：matched 候选人姓名清单（1-3 人）。传入后 CLI 先配对卡片姓名再点击，"
            "只向姓名精确匹配的候选人打招呼，配对失败的卡片一律跳过（宁可不打，不能打错）；"
            "结果按实际打过的人返回（greeted_names / missing_names），汇报必须以此为准"
        ),
    )

    @field_validator("names")
    @classmethod
    def _normalize_names(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        """定向名单规整：strip 非空校验 + 去重（保持顺序）后透传 CLI，云端不解析姓名语义"""
        if v is None:
            return v
        stripped = [name.strip() for name in v]
        if any(not name for name in stripped):
            raise ValueError("names 中每个姓名都必须是非空字符串")
        deduped = list(dict.fromkeys(stripped))
        if not deduped:
            raise ValueError("names 去重后为空")
        return deduped


class BossGreetTool(LocalToolProxyTool):
    name = "boss_greet"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 打招呼"
    description = (
        "在用户本机 BOSS 直聘「推荐牛人」页向牛人发起打招呼。"
        "前置：已在推荐牛人页（不在时先 boss_goto recommend）。"
        "外部可见写动作，单次最多 3 人，需用户在对话中明确授权数量。"
        "定向模式：传 names 候选人姓名清单时先匹配卡片姓名再点击，"
        "只向名单内的人打招呼（配对失败的卡片跳过），打给谁以返回的 greeted_names 为准，"
        "missing_names 是当前已加载列表未找到或卡片变化后无法定位的人。"
        "默认筛选只评分入库并等待人工审核；用户提供批准的打招呼名单后，用本工具在列表页定向打招呼。"
        "用户明确选择合格后立即打招呼时，才走详情页boss_greet_detail(greet_in_detail=true)。"
        "初始只需姓名；重名和未找到项跳过，先完成其他唯一目标。结果ambiguous_names附各卡片编号、card_info摘要、优势和candidate_ref用于事后确认，missing_names提示可能输入有误或页面已刷新移除。"
    )
    InputModel = BossGreetInput
    timeout_seconds = 600


class BossLookupCandidatesInput(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    names: List[str] = Field(..., min_length=1, max_length=3,
        description="待澄清姓名（1-3 个）；只读返回每张卡片的编号、摘要与精确引用")

    @field_validator("names")
    @classmethod
    def valid_names(cls, value):
        if any(not name.strip() or len(name) > 30 for name in value):
            raise ValueError("每个姓名须非空且最多30字")
        return value


class BossLookupCandidatesTool(LocalToolProxyTool):
    name = "boss_lookup_candidates"
    visual_recovery_policy = "readonly"
    display_name = "BOSS 查询同名卡片"
    description = (
        "只读查询推荐牛人页已加载指定姓名的卡片，返回编号、card_info摘要、优势和candidate_ref。"
        "初始只需姓名，仍用boss_greet先完成唯一目标；本工具用于重名澄清或刷新过期引用，"
        "不滚动、不打招呼，不含非筛选结果推荐。用户不需要提供优势或精确原文。"
    )
    InputModel = BossLookupCandidatesInput
    heal_eligible = True

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        try:
            self.InputModel.model_validate(args)
        except ValueError:
            return "names须为1-3个非空姓名（每个最多30字），不接受其他参数"
        return None


class BossGreetSelectedInput(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    name: str = Field(..., min_length=1, max_length=30,
        description="用户明确选定卡片的姓名（原工具回执）")
    candidate_ref: str = Field(..., min_length=91, max_length=182,
        pattern=r"^(boss-card-v1:\d{13}:[a-f0-9]{64}|boss-ranked-v1:[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}:[a-f0-9]{64}:[a-f0-9]{64})$",
        description="工具回执对应卡片的精确引用；由Agent传入，用户不必提供")

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value):
        if not value.strip():
            raise ValueError("姓名不得为空白")
        return value


class BossGreetSelectedTool(LocalToolProxyTool):
    name = "boss_greet_selected"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 向选定卡片打招呼"
    description = (
        "按评分分段时仅原样执行最新data.ranking指定的单人参数，禁止猜测、改序、改用姓名。"
        "人工名单场景向用户明确选定的单张同名卡片打招呼（外部写动作，单次固定1人）。"
        "Agent将用户口语选择结合已展示编号/card_info唯一对应，传原卡片name及candidate_ref，"
        "不要求用户精确复述信息。无法唯一对应则继续询问，禁止猜选、编造引用、"
        "退回name-only或greet-detail绕过。引用过期用boss_lookup_candidates只读刷新后重新对应；"
        "不能证明仍是原选定对象则再确认。effect=unknown禁止重试。"
    )
    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, args, progress_queue):
        if args['candidate_ref'].startswith('boss-ranked-v1:') and not _declares_card_field(device, 'boss_resume_batch', 'ranked'):
            return _ranked_unavailable()
        return await super()._dispatch_and_wait(tenant_id, user_id, session_id, device, args, progress_queue)

    async def _poll_invocation(self, invocation, tenant_id, progress_queue, *, durable=False):
        result = await super()._poll_invocation(invocation, tenant_id, progress_queue, durable=durable)
        ref = (invocation.get('arguments_json') or {}).get('candidate_ref', '')
        if ref.startswith('boss-ranked-v1:') and result.get('success'):
            from .ranked_greeting import after_greeting
            step = await asyncio.to_thread(after_greeting, invocation)
            return {**result, 'data': {**(result.get('data') or {}), 'ranking': step}}
        return result

    InputModel = BossGreetSelectedInput
    timeout_seconds = 600
    heal_eligible = True

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        try:
            self.InputModel.model_validate(args)
        except ValueError:
            return "需要非空name（最多30字）及原工具返回的candidate_ref，不接受其他参数或按姓名猜选"
        return None


class BossAcceptResumeInput(BaseModel):
    limit: int = Field(1, ge=1, le=1, description="接收简历份数，单次固定 1 份（授权上限，不可突破）")
    preview: bool = Field(True, description="是否先预览简历再接收")


class BossAcceptResumeTool(LocalToolProxyTool):
    name = "boss_accept_resume"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 接收简历"
    description = "在用户本机 BOSS 直聘「沟通」页接收当前候选人简历。外部可见写动作，单次固定 1 份，需用户明确授权"
    InputModel = BossAcceptResumeInput
    timeout_seconds = 600


class BossRejectCurrentTool(LocalToolProxyTool):
    name = "boss_reject_current"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 标记不合适"
    description = "在用户本机 BOSS 直聘「沟通」页将当前候选人标记为不合适。外部可见写动作，每次固定当前 1 人，需用户明确授权"

    class InputModel(BaseModel):
        pass


class BossInterviewDemoInput(BaseModel):
    remark: Optional[str] = Field(None, max_length=140, description="面试备注（可选，最多 140 字）")


class BossInterviewDemoTool(LocalToolProxyTool):
    name = "boss_interview_demo"
    visual_recovery_policy = "page_state"
    display_name = "BOSS 约面试演示"
    description = "在用户本机 BOSS 直聘「沟通」页演示填写约面试信息。只填写不发送，不属于外部写动作"
    InputModel = BossInterviewDemoInput


# ============== 面试邀约企微通知（两点式，Phase 1，设计 recruiting-interview-notify §2） ==============


class BossInterviewNotifyCandidate(BaseModel):
    """候选人条目：pre 用 name/score/highlight/time（拟时间），done 用 name/time（实际时间）"""

    name: str = Field(..., min_length=1, max_length=30, description="候选人姓名")
    score: Optional[int] = Field(None, ge=0, le=100, description="匹配分 0-100（pre 模板展示）")
    highlight: Optional[str] = Field(None, max_length=100, description="候选人亮点一句话（pre 模板展示）")
    time: Optional[str] = Field(None, max_length=50, description="面试时间（pre=拟安排 / done=实际安排）")


class BossInterviewNotifyInput(BaseModel):
    kind: Literal["pre", "done"] = Field(
        ..., description="通知类型：pre=邀约前知会（拟邀名单+分数亮点+拟时间）/ done=邀约后通报（实际名单+面试时间）"
    )
    job_name: str = Field(..., min_length=1, max_length=50, description="职位名称")
    candidates: List[BossInterviewNotifyCandidate] = Field(
        ..., min_length=1, max_length=10, description="候选人名单（1-10 人，姓名与时间来自对话上下文）"
    )
    note: Optional[str] = Field(None, max_length=200, description="备注（pre 模板附加说明，可选）")


class BossInterviewNotifyTool(LocalToolProxyTool):
    """面试邀约企微通知（混合模式：纯云端发送，不查设备、不建 invocation）。

    同 boss_jobs_list 的混合模式：覆写 execute 为纯云端逻辑（读通知配置 → 调
    recruiting_notify_service.push_interview_notify 发企微群机器人 → 写留痕），
    仅为复用 SUBAGENT tools.allowed 名称交集注册机制而留在 LOCAL_PROXY_TOOL_CLASSES。

    设计调整（2026-08-19）：boss_interview_demo 入参只有 remark，无候选人名/日期，
    候选人名只存在于 agent 对话上下文——因此事前知会与事后通报统一为本工具的
    两种 kind（pre/done），由 SUBAGENT 链路规定调用；通知失败不阻塞邀约。
    """

    name = "boss_interview_notify"
    display_name = "BOSS 面试邀约企微通知"
    description = (
        "向企微群机器人发送面试邀约通知（只发群知会，不操作 BOSS、不碰设备）。"
        "kind=pre 事前知会：用户同意邀面后、执行邀约前调用，传拟邀候选人名单"
        "（name/score/highlight）与拟安排时间（time）；kind=done 事后通报："
        "boss_interview_demo 逐人完成后调用，传实际邀约名单与面试时间。"
        "通知失败不阻塞邀约（工具仍返回 success，message 会说明失败原因，转告用户后继续）"
    )
    # 纯云端一次 HTTP 推送，留短 timeout；不走基类设备转发路
    timeout_seconds = 30

    InputModel = BossInterviewNotifyInput

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self,operation,kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        tenant_id = kwargs.get("_trusted_tenant_id")
        if not tenant_id:
            return {"success": False, "code": "NO_IDENTITY",
                    "message": "无法确定用户身份，请重新登录后再试"}
        kind = kwargs.get("kind")
        job_name = kwargs.get("job_name") or ""
        # ToolExecutor 会按 InputModel 规范化参数（executor.py 强转），嵌套模型
        # candidates 到达这里是 BossInterviewNotifyCandidate 实例而非 dict——
        # 服务层按 dict 取值（c.get），此处统一 model_dump 为 dict（exclude_none
        # 与服务层 _normalize_candidates 只留非 None 键的语义一致）
        candidates = [
            c.model_dump(exclude_none=True) if isinstance(c, BaseModel) else c
            for c in (kwargs.get("candidates") or [])
        ]
        # 单候选人推送 → 按姓名解析简历 id 关联留痕（简历详情页「企微通知留痕」联动，2026-09-01）。
        # 多候选人不解析（留痕列语义：单候选人才关联）；解析失败/无简历 → None，绝不阻塞推送
        resume_id: Optional[int] = None
        if len(candidates) == 1:
            name = str((candidates[0] or {}).get("name") or "").strip()
            if name:
                try:
                    resume_id = await asyncio.to_thread(
                        _find_resume_id_by_name, tenant_id, name,
                        resolve_owner_user_id(kwargs.get("_trusted_user_id")),
                    )
                except Exception as e:  # noqa: BLE001 简历解析失败不影响通知推送
                    logger.opt(exception=True).error(
                        f"后端日志：boss_interview_notify 解析候选人简历失败（不阻塞推送）: {e}"
                    )
                    resume_id = None
        try:
            result = await recruiting_notify_service.push_interview_notify(
                tenant_id,
                kind=kind,
                job_name=job_name,
                candidates=candidates,
                note=kwargs.get("note"),
                resume_id=resume_id,
            )
        except Exception as e:  # noqa: BLE001 通知失败不阻塞邀约：转用户可读文案
            logger.opt(exception=True).error(f"后端日志：boss_interview_notify 推送异常: {e}")
            result = {"pushed": False, "error": f"通知服务异常: {type(e).__name__}"}

        pushed = bool(result.get("pushed"))
        if pushed:
            message = "事前知会已发送至企微群" if kind == "pre" else "面试邀约通报已发送至企微群"
        elif result.get("reason") == "未启用":
            message = "企微通知未启用（可在通知设置开启），本次未发送群通知"
        else:
            message = f"通知发送失败（不影响邀约，可继续）：{result.get('error') or result.get('reason') or '未知原因'}"

        data = {"pushed": pushed, "log_id": result.get("log_id")}
        return {"success": True, "code": None, "message": message, "data": data}


# ============== 职位切换与云端职位库（要求驱动闭环 Phase 3，设计 §5） ==============


class BossListJobsTool(LocalToolProxyTool):
    name = "boss_list_jobs"
    visual_recovery_policy = "readonly"
    display_name = "BOSS 列出页面职位"
    description = (
        "在用户本机 BOSS 直聘「推荐牛人」页点开职位下拉，列出当前招聘者在 BOSS 页面上的全部职位"
        "（职位名/城市/薪资/是否待开放，只读，读完自动收起）。用于 boss_select_job 前确认页面职位的"
        "精确名（用户口述可能不精确）并避开待开放职位。与 boss_jobs_list（查云端「职位管理」职位库）"
        "区分：本工具查的是 BOSS 页面上实际发布的职位。前置：已在推荐牛人页（不在时先 boss_goto recommend）"
    )
    timeout_seconds = 180

    class InputModel(BaseModel):
        pass


class BossSelectJobInput(BaseModel):
    job_name: str = Field(
        ..., min_length=1, max_length=100,
        description="目标职位名（精确名，建议先用 boss_list_jobs 确认）",
    )


class BossSelectJobTool(LocalToolProxyTool):
    name = "boss_select_job"
    visual_recovery_policy = "page_state"
    display_name = "BOSS 切换招聘职位"
    description = (
        "在用户本机 BOSS 直聘「推荐牛人」页把当前招聘职位切换为指定职位名（页面写动作，无对外消息副作用）。"
        "前置：已在推荐牛人页（不在时先 boss_goto recommend）。"
        "job_name 必须是 boss_list_jobs 返回的精确职位名（不做模糊匹配，0 个或多个匹配都报错）；"
        "仅切换页面职位，不加载云端职位要求、不设置筛选条件；改变职位会改变候选列表。"
        "待开放（pending）职位会被拒绝（切到未发布职位会致页面异常）；切换后校验职位框已变更，未生效报错"
    )
    InputModel = BossSelectJobInput
    timeout_seconds = 300


def _job_option_description(job: Dict[str, Any], resume_count: int, matched_count: int) -> str:
    """拼 boss_jobs_list options.description（设计 §5.1 选择交互）。

    要求三维度：experience / educations（顿号连接）/ salary 按序以「/」连接，
    三维度全缺（含 job_requirements 为 null）时写「要求未配置」；
    再接「 · 简历 N · 匹配 M」统计。keywords/notes 不进 description（不参与筛选）。
    """
    reqs = job.get("job_requirements") or {}
    dims = []
    experience = "、".join(reqs.get("experiences") or []) or (reqs.get("experience") or "").strip()
    if experience:
        dims.append(experience)
    educations = [e.strip() for e in (reqs.get("educations") or []) if (e or "").strip()]
    if educations:
        dims.append("、".join(educations))
    salary_range = reqs.get("salary_range") or {}
    salary = _salary_range_text(salary_range) if salary_range else (reqs.get("salary") or "").strip()
    if salary:
        dims.append(salary)
    if reqs.get("job_statuses"):
        dims.append("、".join(reqs["job_statuses"]))
    defaults = _job_filter_defaults(reqs)
    if age := defaults.get("age"):
        dims.append(f"{age.get('min', 16)}–{age.get('max') or '不限'}岁")
    if defaults.get("activity"):
        dims.append("、".join(defaults["activity"]))
    if defaults["vip"]:
        dims.append("含VIP专享条件")
    req_part = f"要求 {'/'.join(dims)}" if dims else "要求未配置"
    return f"{req_part} · 简历 {resume_count} · 匹配 {matched_count}"


def _salary_range_text(value: Dict[str, Any]) -> str:
    low, high = value.get("min"), value.get("max")
    number = str
    if low is not None and high is not None:
        return f"{number(low)}-{number(high)}K"
    if low is not None:
        return f"{number(low)}K以上"
    return f"{number(high)}K以下" if high is not None else ""


def _job_filter_defaults(reqs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """仅投影执行默认值；页面能力和会员资格仍由当次探查决定。

    age 和 activity 沿用旧模板存储路径，单独投影，不随会员权益取舍。
    """
    reqs = reqs or {}
    ordinary: Dict[str, Any] = {}
    rows = []
    experience = reqs.get("experiences") or ([reqs["experience"]] if reqs.get("experience") else [])
    for label, values in (("经验要求", experience), ("求职状态", reqs.get("job_statuses"))):
        if values:
            rows.append({"label": label, "options": values})
    if rows:
        ordinary["filters"] = rows
    if reqs.get("educations"):
        ordinary["educations"] = reqs["educations"]
    if reqs.get("salary_range") or reqs.get("salary"):
        ordinary["salary"] = _salary_range_text(reqs["salary_range"]) if reqs.get("salary_range") else reqs["salary"]
    vip_req = reqs.get("vip_filters") or {}
    vip: Dict[str, Any] = {}
    labels = {"gender": "性别", "not_viewed": "近期没有看过", "not_exchanged": "是否与同事交换简历", "job_hopping": "跳槽频率[单选]", "schools": "院校", "boss_keywords": "牛人关键词"}
    vip_rows = []
    for key, label in labels.items():
        value = vip_req.get(key)
        if value and value != "不限":
            options = value if isinstance(value, list) else [value]
            vip_rows.append({"label": label, "options": options})
    if vip_rows:
        vip["filters"] = vip_rows
    if vip_req.get("first_degree_only"):
        vip["first_degree_only"] = True
    defaults: Dict[str, Any] = {"ordinary": ordinary, "vip": vip}
    if vip_req.get("age"):
        defaults["age"] = vip_req["age"]
    activity = vip_req.get("activity")
    if activity and activity != "不限":
        defaults["activity"] = activity if isinstance(activity, list) else [activity]
    return defaults


def _inbound_reply_script_view(job_id: str, script: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """职位「主动应答」首条话术 → 对模型暴露的 {title, content, token}（正文原样，正文
    只读不改）；token 是「职位 + strip 正文」的内容指纹，回复派发前据此核对。未配置返回 None。"""
    if not script:
        return None
    return {"title": script.get("title"), "content": script.get("content"),
            "token": recruiting_job_service.inbound_reply_script_token(job_id, script)}


GREETING_RULES = """## 岗位自动打招呼补充规则
- 跟进已招呼简历时用 boss_jobs_list(include_followups=true)，有 next_after_resume_id 则用 after_resume_id 继续。逐人 boss_read_chat(followup_resume_id=resume_id) 只读检查，禁止因只读请求发送申请。只有用户明确要求交换且核验 replied=true 后，才调用 boss_send_to(to=候选人姓名,followup_resume_id=resume_id,exchange=phone 或 wechat)，不传正文。两项均要求时按渠道依次调用，已申请或结果未知的渠道不重复，禁用或身份不符跳过。只报告申请状态，不声称已获得联系方式。
- 以下卡片条件规则适用于本轮所有筛选，替代上文活跃度用页面 filters 的旧规则。职位 filter_defaults.age 和 filter_defaults.activity 均是普通条件，历史 vip_filters 仅为存储位置。用户当轮指令优先，不因这两项询问会员或跳过条件。仅对实际要设置的其他高级条件确认权益。
- 有活跃度要求时，首批 boss_resume_batch（含 ranked）或逐人筛选的每次 boss_open_detail 必须传 activity 数组，续筛自动继承。多选按卡片标签精确匹配任一项，同时满足年龄。若年龄不在页面设置，同时传 age。不得把活跃度传给 boss_filter，不得省略后继续读取。opened=false 且 skipped_by 时只跳过该人，继续下一位，不读详情、不打招呼、不占读取名额。无活跃度要求沿用原年龄规则，只有年龄条件时按原流程在 boss_resume_batch 或 boss_filter 传 age。人工点名不套用岗位筛选。
- 本条明确区分人工名单与授权自动模式。上文名单、重名选择规则只适用于人工流程；按评分模式仅按云端分段回执逐人调用 boss_greet_selected，不要求再次人工点名。设置方式后不重复询问方式，缺少自动发送意图或数量上限时不能发送。按钮打招呼不含另发聊天消息。
- 岗位自动打招呼方式见 boss_jobs_list.greeting_mode，仅在用户授权本轮自动联系且明确总人数上限后生效。immediate 为合格立即打招呼，ranked 为按评分从高到低打招呼。只筛选或人工名单优先，均不启用 ranked，不对人工名单外的候选人递补。未设置沿用原确认流程。
- 按评分模式仅在原推荐列表执行。首批 boss_resume_batch 传 ranked={job_id:职位库ID,contact_limit:用户授权的总联系人数}，另指定总筛选份数传 screen_limit。默认每段筛 20 份、最多联系 5 位，可按用户指令传 segment_size 和 segment_limit。首批 limit 取 3、段大小、总筛选数中的最小值。后续只按最新 data.ranking 的 tool 和 arguments 原样逐次调用 boss_resume_next 或 boss_greet_selected，不能改序、重开首批、提前发送、按姓名群发、切换页面、收藏或查浏览历史。段内合格者分高优先，同分按读取顺序，已沟通或明确缺失时按服务端下一步递补。ranking.tool 为空或失败即停止，实际发送数以 contacted 为准。未知结果先核对，不重试，不降级。仅点击平台打招呼，不另发聊天话术。"""


class BossJobsListTool(LocalToolProxyTool):
    """云端查询「职位管理」职位库（混合模式，设计 §5.1 数据层）。

    覆写 execute 为纯云端逻辑：不查设备、不建 invocation、不轮询（与 BossSendToTool
    话术模式的云端分支同思路）。仍注册在 LOCAL_PROXY_TOOL_CLASSES——消费方
    src/core/agent.py 按 SUBAGENT tools.allowed 名称交集注册，注册只看名称，
    execute 自决是否走本机转发，两种模式互不干扰。

    Phase 4（设计 §5.1 选择交互）：非空 active 时 data 附 options 数组（与 jobs 同序，
    key=job_id / label=job_name / description=要求三维度+简历/匹配统计），供 LLM/前端
    直接渲染编号选择列表；空 active 不带 options 键。
    """

    name = "boss_jobs_list"
    display_name = "BOSS 查询职位库"
    description = (
        "跟进已招呼简历传 include_followups=true（分页 after_resume_id），仅查跟进清单。"
        "自动联系前先查岗位，配置了方式的岗位按greeting_rules执行。仅筛选、人工批准名单不自动联系，未配置按原确认流程。"
        "查询云端「职位管理」里的在招职位（status=active，暂停职位不返回）：每个职位返回 "
        "job_id/job_name/match_threshold/greeting_mode（immediate合格立即、ranked按分数降序、空为未配置，均需当次授权）/job_requirements（普通/VIP完整配置）及filter_defaults"
        "（ordinary/vip是页面筛选的执行默认值；activity 是卡片活跃度多选，在 boss_resume_batch 或 boss_open_detail 传，不走页面 VIP；age是年龄条件，不属于页面VIP筛选、不受会员状态影响，按设备能力在boss_resume_batch或boss_filter传age），"
        "resume_count/matched_count（该职位简历数与匹配数），以及 inbound_reply_script："
        "该职位「主动应答」分类排序第一条话术（title/content/token 内容指纹），null 表示未配置"
        "——牛人主动处理的开局提问卡据此带话术原文问用户。先查boss_filter_options确认当前账号权益与精确选项，"
        "将默认值和聊天覆盖合并，同维度只传一次；salary手填范围只能映射页面档位时须汇报实际范围。"
        "仅实际要设置其他高级条件且身份未知时询问用户，非VIP跳过高级条件并告知。"
        "并附与 jobs 同序的 data.options（key=job_id/label=job_name/description=要求与统计摘要）"
        "——data.options 可直接用于向用户渲染编号选择列表。"
        "「筛选简历」入口先用它确认职位与要求；查 BOSS 页面职位请用 boss_list_jobs，两者区分"
    )
    # 云端直查不轮询 invocation，timeout 仅对基类转发路有意义；留短值防误走转发
    timeout_seconds = 30

    class InputModel(BaseModel):
        include_followups: StrictBool = False
        after_resume_id: int = Field(0, ge=0)

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self, operation, kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        tenant_id = kwargs.get("_trusted_tenant_id")
        if not tenant_id:
            return {"success": False, "code": "NO_IDENTITY",
                    "message": "无法确定用户身份，请重新登录后再试"}
        try:
            if kwargs.get('include_followups') is True:
                from .boss_followup import list_followups
                user_id = kwargs.get('_trusted_user_id')
                if not user_id:
                    return dict(success=False, code='NO_IDENTITY', message='无法确定用户身份')
                data = await asyncio.to_thread(list_followups, tenant_id, user_id, kwargs.get('after_resume_id', 0))
                return dict(success=True, effect='none', data=data, message='已读取当前用户的招呼跟进清单')
            # list_jobs 已附 resume_count/matched_count（内部调共享 count_job_resumes），
            # 无需再单独查一次统计（Phase 5 下沉共享后消除重复查询）；
            # 统计按当前账号可见简历范围（普通账号只统计本人简历）
            jobs = await asyncio.to_thread(
                recruiting_job_service.list_jobs, tenant_id,
                owner_user_id=resolve_owner_user_id(kwargs.get("_trusted_user_id")),
            )
            # 各职位「主动应答」首条话术（2026-12-24 无人值守调整）：一次查询带全部职位，
            # 供开局提问卡把话术原文问清；未配置的职位补 None
            inbound_scripts = await asyncio.to_thread(
                recruiting_job_service.first_inbound_reply_scripts, tenant_id)
        except Exception as e:  # noqa: BLE001 基础设施异常转用户可读文案，不把 psycopg2 原文抛给 LLM
            logger.opt(exception=True).error(f"后端日志：boss_jobs_list 查询职位库失败: {e}")
            return {"success": False, "code": "FAILED",
                    "message": "职位库查询失败，请稍后重试或联系管理员"}

        items = [
            {
                "job_id": job["id"],
                "job_name": job["job_name"],
                "status": job["status"],
                "match_threshold": job.get("match_threshold"),
                **({"greeting_mode": job["greeting_mode"]} if job.get("greeting_mode") else {}),
                "job_requirements": job.get("job_requirements"),
                "filter_defaults": _job_filter_defaults(job.get("job_requirements")),
                "resume_count": job.get("resume_count", 0),
                "matched_count": job.get("matched_count", 0),
                "inbound_reply_script": _inbound_reply_script_view(
                    job["id"], inbound_scripts.get(job["id"])),
            }
            for job in jobs
            if job.get("status") == "active"
        ]
        if not items:
            return {
                "success": True,
                "code": None,
                "message": "职位管理里还没有在招（active）职位。请先到「职位管理」页面创建职位并维护职位要求与话术",
                "data": {"jobs": []},
            }
        names = "、".join(j["job_name"] for j in items)
        # 编号选择元数据（设计 §5.1）：与 jobs 同序，LLM 按序号渲染「1. label · description」
        options = [
            {
                "key": item["job_id"],
                "label": item["job_name"],
                "description": _job_option_description(
                    item, item["resume_count"], item["matched_count"]
                ),
            }
            for item in items
        ]
        return {
            "success": True,
            "code": None,
            "message": f"当前在招职位 {len(items)} 个：{names}",
            "data": {"jobs": items, "options": options,
                     **({"greeting_rules": GREETING_RULES} if any(j.get("greeting_mode") for j in items) else {})},
        }


# ============== 简历评分回写（v2：评分已合并进 VL 评估调用，此处只做落库回写） ==============


async def _match_fields_from_evaluation(
    evaluation: Optional[Dict[str, Any]], tenant_id: str, record: Dict[str, Any]
) -> Dict[str, Any]:
    """VL 评估结果 → match_* 四列回写 + 摘要用 match_result dict。

    v2 起评分在 VL 调用内完成（recruiting_match_service.evaluate_and_update 的自动评分
    路径退役，仅前端重评的无图 fallback 保留），本函数只把 evaluation 里的 score/
    match_summary/key_info 按职位阈值落库。失败不阻塞工具返回（评分是增强信息）：
    score=None（无职位/未评）或异常 → match_* 不动 + match_note 说明。
    """
    base: Dict[str, Any] = {
        "resume_id": record["id"],
        "match_score": None,
        "match_status": None,
        "match_summary": None,
    }
    score = (evaluation or {}).get("score")
    if score is None:
        base["match_note"] = "未评分"
        return base
    try:
        # 显式 None 判断：threshold=0 合法（全员及格），不能被 or 兜底吞成默认 70
        threshold = (evaluation or {}).get("match_threshold")
        if threshold is None:
            threshold = recruiting_job_service.DEFAULT_MATCH_THRESHOLD
        status = recruiting_match_service._decide_match_status(score, threshold)
        updated = await asyncio.to_thread(
            recruiting_match_service._update_match_fields,
            tenant_id,
            record["id"],
            score,
            (evaluation or {}).get("match_summary"),
            status,
            (evaluation or {}).get("key_info"),
        )
        if not updated:
            base["match_note"] = "简历不存在（评分期间被删除）"
            return base
        base.update({
            "match_score": score,
            "match_status": status,
            "match_summary": (evaluation or {}).get("match_summary"),
        })
        return base
    except Exception as e:  # noqa: BLE001 评分回写是增强信息，任何异常都不拖垮入库结果
        logger.opt(exception=True).error(
            f"后端日志：简历评分回写异常 resume_id={record['id']}: {e}"
        )
        base["match_note"] = f"评分回写异常: {e}"
        return base


def _apply_match_fields(summary: Dict[str, Any], match_result: Dict[str, Any]) -> None:
    """把评分结果并入紧凑摘要：增加 match_score / match_status / match_summary 三键。

    评分失败（score None，含未关联职位跳过）时 match_score=null 且附 match_note「未评分」。
    """
    summary["match_score"] = match_result.get("match_score")
    summary["match_status"] = match_result.get("match_status")
    summary["match_summary"] = match_result.get("match_summary")
    if summary["match_score"] is None:
        summary["match_note"] = "未评分"


class BossResumeDetailTool(LocalToolProxyTool):
    """BOSS 读取简历入库：CLI 截图拼接结果在云端工具层识别+落库，图片字节绝不进 LLM 上下文。

    2026-09-17 去 OCR 化 v2（设计 §4.2）：客户端只滚动截图+拼接（截图免费，payload
    无任何文本），云端一次 VL 评估产出姓名/总结/评分/key_info；姓名门（页面姓名 vs 图中
    姓名，≤1 字容差）不过 → RESUME_NAME_MISMATCH 不入库不扣费并打全量日志；通过后即扣
    简历识别费（评分成功=服务交付），再入库+回写 match_*。

    注意：工具实例是共享单例（tool_registry.register(tool_cls())），
    禁止把每次调用的状态存 self；tenant/user 一律从 kwargs 的 _trusted_* 取。
    """
    name = "boss_resume_detail"
    visual_recovery_policy = "readonly"
    display_name = "BOSS 读取简历入库"
    description = (
        "在用户本机 BOSS 直聘「沟通」页读取当前候选人简历详情（滚动截图拼接，云端识别），"
        "结果自动存入简历库，返回紧凑摘要（不含图片与简历全文）"
    )

    class InputModel(BaseModel):
        candidate_name: Optional[str] = Field(
            None,
            max_length=30,
            description=(
                "必传：当前会话候选人的姓名（姓名唯一来源=非截图识别，"
                "云端识别后会与识别文本交叉校验，不符会报错）"
            ),
        )

    timeout_seconds = 600

    def _tool_credit_price(self) -> float:
        # 截图免费（价目表 detail/batch=0，write_result 不扣），预检与扣费口径改为按份简历识别费
        return resume_recognition_price()

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self, operation, kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        tenant_id = kwargs.get("_trusted_tenant_id")
        user_id = kwargs.get("_trusted_user_id")
        session_id = kwargs.get("_session_id")
        result = await super().execute(**kwargs)
        from .boss_visual_recovery import public_recovery_metadata
        recovery = public_recovery_metadata(result)

        # CLI 失败/非 success：message/code 透传（message 已带失败原因），不落库。
        # data 一律置 None：CLI 失败结果 data 形状未约定（可能夹带部分截图 base64），
        # 「图片字节绝不进 LLM 上下文」的保证必须覆盖所有返回路径
        if not result.get("success"):
            return {**result, "data": recovery or None}

        # 成功：结果 payload（invocation result_json.data）云端 VL 评估（姓名+总结+评分，
        # v2 合并调用）再落库。契约外形状（非 dict）归空：回填/日志不碰 payload 字段，
        # 入库层宽容解析抛 ResumePayloadError（RESUME_PAYLOAD_INVALID）
        payload = result.get("data")
        if not isinstance(payload, dict):
            payload = {}
        # 姓名门前置校验：无姓名可核对时绝不进 VL（也不浪费一次评估调用）——放行给入库层
        # 的契约校验抛 ResumePayloadError（RESUME_PAYLOAD_INVALID），fail-loud 语义不变
        if not (payload.get("candidate_name") or "").strip():
            logger.error("后端日志：boss_resume_detail payload 缺 candidate_name，不进 VL 评估")
            return {
                "success": False,
                "code": "RESUME_PAYLOAD_INVALID",
                "message": "payload 缺 candidate_name：姓名唯一来源=非截图识别，缺省不评估不入库",
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        error_code, error_message, evaluation = await _evaluate_resume_via_vl(
            tenant_id, payload,
            invocation_id=result.get("invocation_id"),
            session_id=session_id, user_id=user_id,
        )
        if error_code:
            # fail-loud：评估失败/姓名门不过不入库不扣费（识别费在姓名门通过后才扣）
            logger.error(
                f"后端日志：boss_resume_detail 云端评估未通过 code={error_code} "
                f"candidate={payload.get('candidate_name')}"
            )
            return {
                "success": False,
                "code": error_code,
                "message": error_message,
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        # 姓名门通过 → 按份扣简历识别费（v2：评分成功=服务交付，其后入库失败不退）
        await _bill_resume_recognition(
            tenant_id, user_id, session_id, result.get("invocation_id")
        )
        try:
            record = await asyncio.to_thread(
                recruiting_resume_service.create_resume_record_from_tool_result,
                tenant_id, user_id, payload, "boss",
            )
        except recruiting_resume_service.ResumePayloadError as e:
            # fail-loud：payload 不符契约，不落任何库/盘数据
            logger.error(f"后端日志：boss_resume_detail 结果入库失败 payload 不符契约: {e}")
            return {
                "success": False,
                "code": "RESUME_PAYLOAD_INVALID",
                "message": f"{e}",
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：boss_resume_detail 结果入库失败: {e}")
            return {
                "success": False,
                "code": "RESUME_STORE_FAILED",
                "message": "简历读取成功但入库失败，请稍后重试或联系管理员",
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        # 入库成功留痕（2026-09-10 排障整改：「存没存进库」服务端日志可直接回答；
        # 识别费已在姓名门通过后扣除，v2 起不再有「仅云端识别/旧客户端文本」双路径）
        logger.info(
            f"后端日志：boss_resume_detail 入库成功 resume_id={record['id']} "
            f"candidate={record.get('candidate_name')} images={len(record.get('images') or [])} "
            f"summary_len={len(record.get('resume_summary') or '')}"
        )

        # 返回给 LLM 的 data 只含紧凑摘要（recruiting-operator 上下文预算仅 8000 token，
        # 图片字节/简历全文绝不进上下文，完整内容到简历库页面看）。
        # job_warning 为服务层职位关联解析的临时字段（0 命中时「未关联职位」提示）
        summary = {
            "resume_id": record["id"],
            "candidate_name": record.get("candidate_name"),
            "job_name": record.get("job_name"),
            "job_id": record.get("job_id"),
            "image_count": len(record.get("images") or []),
            "summary_preview": (record.get("resume_summary") or "")[:80],
        }
        message = f"简历已存入简历库：{summary['candidate_name']}"
        if summary["job_name"]:
            message += f" · {summary['job_name']}"
        message += f" · {summary['image_count']} 张截图"
        if record.get("job_warning"):
            summary["warning"] = record["job_warning"]
            message += f"；{record['job_warning']}"
        # 回写 match_*（v2：评分已合并进 VL 调用，不再调用 recruiting_match_service 自动评分；
        # score=None（无职位/未评）→ match_* 不回写，摘要注明未评分，失败不阻塞工具返回）
        _apply_match_fields(
            summary,
            await _match_fields_from_evaluation(evaluation, tenant_id, record),
        )
        # 基类在 effect=unknown 时已给 message 追加「实际效果未知」提示，覆写摘要时必须保留
        if UNKNOWN_EFFECT_NOTICE in (result.get("message") or ""):
            message = f"{message}；{UNKNOWN_EFFECT_NOTICE}"
        return {**result, "data": {**recovery, **summary}, "message": message}


class RankedGreetingInput(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    job_id: str = Field(pattern=r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')
    contact_limit: int = Field(gt=0, description="用户明确授权的总联系人数上限")
    screen_limit: Optional[int] = Field(None, gt=0, description="用户另指定的总筛选份数")
    segment_size: int = Field(20, gt=0)
    segment_limit: int = Field(5, gt=0)


def _ranked_unavailable():
    return dict(success=False, code='RANKED_CAPABILITY_REQUIRED', effect='none',
                message='当前设备未声明按评分分段打招呼能力，未派发；仅此模式需要新版 BOSS 插件，禁止改用姓名或立即发送')


def _device_declares_card_age_filter(device) -> bool:
    return _declares_card_field(device, 'boss_resume_batch', 'age')


def _declares_card_field(device, tool_name, field) -> bool:
    """设备已验签插件清单是否声明卡片工具的指定入参（能力上报协商，无版本号门禁）。

    用法同 weixin_tracking.check_device：清单缺失、格式异常或验签失败由 load_device_tools
    自行处理并返回空清单，此处按未声明处理，旧插件与无清单设备不会收到该参数。
    """
    capabilities = device.get("capabilities_json") or {}
    declared = catalog.declared_tools_for_device(capabilities) or {}
    signed = load_device_tools(settings.agent_runner.plugin_trust_roots, capabilities,
                               {'boss-recruiting': declared.get('boss-recruiting')})
    for provider, tool in signed:
        if provider == 'boss-recruiting' and tool.get('name') == tool_name:
            schema = tool.get('inputSchema') if isinstance(tool.get('inputSchema'), dict) else {}
            properties = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
            return field in properties
    return False


# ============== 牛人主动处理（boss_inbound_scan / boss_inbound_read，设计 §6） ==============

# 已验签清单未声明牛人主动工具时的统一文案（能力协商，无版本号门禁）
_INBOUND_UNSUPPORTED_MESSAGE = (
    "当前 BOSS 插件未声明牛人主动处理能力，未执行，请升级 BOSS 插件"
)

# boss_inbound_read skipped 三种原因的模型可读说明（不读简历、不扣费、不入库）
_INBOUND_SKIPPED_REASONS = {
    "not_inbound": "该会话不是牛人主动发起",
    "already_replied": "我方已回复过该会话",
    "no_online_resume": "对方未开放在线简历",
}


def _declares_inbound_tool(device, tool_name) -> bool:
    """设备已验签插件清单是否声明牛人主动工具本体（判定方式同 _declares_card_field）。

    清单缺失、格式异常或验签失败由 load_device_tools 自行处理并返回空清单，此处按
    未声明处理：旧插件（静态目录回退过闸）与无清单设备都不会派发牛人主动工具。
    """
    capabilities = device.get("capabilities_json") or {}
    declared = catalog.declared_tools_for_device(capabilities) or {}
    signed = load_device_tools(settings.agent_runner.plugin_trust_roots, capabilities,
                               {'boss-recruiting': declared.get('boss-recruiting')})
    return any(provider == 'boss-recruiting' and tool.get('name') == tool_name
               for provider, tool in signed)


def _inbound_target_of(payload):
    """核验牛人主动 payload 的身份四元组（设计 §6.3，须在扣识别费前通过）。

    CLI 核验过的 boss_target 只含摘要（name/job/account/avatar，无 card），既有
    prepare_resume_record_from_tool_result 只保留带 card 的完整身份，四元组会在这里
    之外被丢弃，因此单独核验后由调用方随入库显式带上。返回 (target, None) 或 (None, 中文原因)。
    """
    from .boss_followup import valid_target
    target = payload.get("boss_target")
    if not valid_target(target, recommendation=False):
        return None, "简历结果缺少身份四元组（boss_target 需含 name/job/account/avatar 四项）"
    if (target["name"] != str(payload.get("candidate_name") or "").strip()
            or target["job"] != payload.get("job_name")):
        return None, "身份四元组与候选人姓名/职位不一致（boss_target 与 payload 姓名或职位不符）"
    return target, None


def inbound_skipped_result(result, skipped):
    """boss_inbound_read skipped → INBOUND_SKIPPED：未读简历、未扣费、未入库。

    data 只含 skipped 原因，绝不含 boss_target 与图片（图片字节不进模型上下文）。
    """
    reason = _INBOUND_SKIPPED_REASONS.get(skipped) or f"原因未知（{skipped}）"
    return {
        "success": False,
        "code": "INBOUND_SKIPPED",
        "effect": result.get("effect"),
        "data": {"skipped": skipped},
        "message": f"已跳过，未读取简历、未扣费、未入库：{reason}",
        "invocation_id": result.get("invocation_id"),
    }


def inbound_already_stored_result(result, recovery, stored):
    """牛人主动读取查重命中（评审修复问题 3）：返回既有简历摘要 + already_stored，
    不识别、不扣费、不入库。data 只含摘要字段，绝不含图片与 boss_target。"""
    summary = {**recovery, "resume_id": stored["resume_id"],
               "candidate_name": stored["candidate_name"], "job_name": stored["job_name"],
               "job_id": stored["job_id"], "image_count": stored["image_count"],
               "summary_preview": stored["summary_preview"], "source": "boss_inbound",
               "already_stored": True,
               "match_score": stored["match_score"], "match_status": stored["match_status"],
               "match_summary": stored["match_summary"]}
    if summary["match_score"] is None:
        summary["match_note"] = "未评分"
    message = f"该牛人简历已在简历库（此前已处理），未重复识别、未重复计费：{summary['candidate_name']}"
    if summary["job_name"]:
        message += f" · {summary['job_name']}"
    # 基类在 effect=unknown 时已给 message 追加「实际效果未知」提示，覆写摘要时必须保留
    if UNKNOWN_EFFECT_NOTICE in (result.get("message") or "") and UNKNOWN_EFFECT_NOTICE not in message:
        message = f"{message}；{UNKNOWN_EFFECT_NOTICE}"
    return {**result, "data": summary, "message": message}


async def finalize_inbound_scan(kwargs, result):
    """boss_inbound_scan 结果处理（legacy 与 durable 两条路径共用）。

    CLI 失败：code/message 原样透传，data 只保留恢复元信息（与 boss_resume_detail 一致）。
    CLI 成功：按本租户本用户既有入库（source='boss_inbound' 且 boss_target 四元组全等，
    一条 SQL，不逐条查库）过滤已处理，按页面原顺序截取 limit 条；返回给模型的 data 只含
    { job_name, pending[{ name, time?, unread, candidate_ref }], total, processed, reply_script }，
    reply_script 是该职位「主动应答」分类排序第一条话术原文（title/content/token，source=job），
    未配置且模型传了 reply_script_content（开局提问卡的用户话术，派发前已校验）时为用户话术
    （title=None、source=user，仅本次有效），两者皆无时为 null；
    boss_target 只用于服务端判定，绝不进模型上下文。
    """
    from .boss_visual_recovery import public_recovery_metadata
    recovery = public_recovery_metadata(result)
    if not result.get("success"):
        return {**result, "data": recovery or None}
    data = result.get("data")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return {"success": False, "code": "RESUME_PAYLOAD_INVALID",
                "message": "CLI 扫描结果缺少 items 数组，未返回名单",
                "effect": result.get("effect"), "data": recovery or None,
                "invocation_id": result.get("invocation_id")}
    selection = data.get("selection") if isinstance(data.get("selection"), dict) else {}
    job_name = selection.get("job")
    items = [it for it in items if isinstance(it, dict)]
    targets = [it["boss_target"] for it in items if isinstance(it.get("boss_target"), dict)]
    processed = set()
    if targets:
        from .boss_followup import filter_processed_targets
        rows = await asyncio.to_thread(filter_processed_targets,
            kwargs.get("_trusted_tenant_id"), kwargs.get("_trusted_user_id"), targets)
        processed = {tuple(sorted(t.items())) for t in rows}
    pending = []
    for item in items:
        target = item.get("boss_target")
        if isinstance(target, dict) and tuple(sorted(target.items())) in processed:
            continue
        entry = {"name": item.get("name"), "candidate_ref": item.get("candidate_ref")}
        if item.get("time") is not None:
            entry["time"] = item["time"]
        if item.get("unread") is not None:
            entry["unread"] = item["unread"]
        pending.append(entry)
    total = len(items)
    untouched = len(pending)
    # limit 是模型入参（默认 10），不进 durable 阶段；过滤后按原顺序截取
    pending = pending[:kwargs.get("limit") or 10]
    # 该职位「主动应答」分类排序第一条话术原文随名单返回（只读）：
    # 智能体据此把话术原文展示给用户并取得明确同意；null = 未配置，本次只筛选入库。
    # token 是「职位 + 正文」的内容指纹（评审修复问题 1）：回复派发前据此核对
    # 用户确认的话术未被编辑/换序（BossInboundReplyTool._dispatch_and_wait）。
    # source=job/user（2026-12-24 无人值守调整）：职位已配置话术时原样返回并忽略用户
    # 填写的 reply_script_content；未配置时使用开局提问卡里用户填写的话术（仅本次有效）。
    reply_script = None
    script = await asyncio.to_thread(recruiting_job_service.first_inbound_reply_script,
        kwargs.get("_trusted_tenant_id"), kwargs.get("job_id"))
    if script:
        reply_script = {**_inbound_reply_script_view(kwargs.get("job_id"), script),
                        "source": "job"}
    elif kwargs.get("reply_script_content"):
        content = str(kwargs["reply_script_content"]).strip()
        reply_script = {"title": None, "content": content,
                        "token": recruiting_job_service.inbound_reply_script_token(
                            kwargs.get("job_id"), {"content": content}),
                        "source": "user"}
    prefix = f"{job_name}：" if job_name else ""
    if untouched:
        message = f"{prefix}待处理 {len(pending)} 人（列表共 {total} 条，已处理 {total - untouched} 条）"
    else:
        message = f"{prefix}当前没有待处理的牛人主动会话（列表共 {total} 条）"
    # 基类在 effect=unknown 时已给 message 追加「实际效果未知」提示，覆写摘要时必须保留
    if UNKNOWN_EFFECT_NOTICE in (result.get("message") or "") and UNKNOWN_EFFECT_NOTICE not in message:
        message = f"{message}；{UNKNOWN_EFFECT_NOTICE}"
    return {**result, "data": {"job_name": job_name, "pending": pending,
                               "total": total, "processed": total - untouched,
                               "reply_script": reply_script},
            "message": message}


class BossCardFilterInput(BaseModel):
    activity: Optional[List[recruiting_job_service.CardActivity]] = Field(
        None, min_length=1, description="筛选时按姓名旁活跃度精确匹配任一标签，未标注跳过。职位或用户有活跃度要求时必须传，无需 VIP。")
    age: Optional[Annotated[Dict[str, Any], WithJsonSchema(BossCardAgeRangeInput.model_json_schema())]] = Field(
        None,
        description="年龄条件（批量筛选或按活跃度逐人筛选时，职位要求或用户条件含年龄时必须传；16-80整数，max=null 不限上限，至少提供一端），如 {\"min\": 25, \"max\": 35}、{\"max\": 40} 或 {\"min\": 25, \"max\": null}。"
            "设置后在点击候选人卡片进入详情页前先按列表卡片年龄匹配，不符合则跳过不点击；没有年龄条件时不传。不受会员状态影响。"
            "若同次 boss_filter_options 返回的 supported_fields 含 age，年龄改在 boss_filter 传 age，不在本工具传",
    )

    @field_validator("age")
    @classmethod
    def json_age(cls, value):
        if value is None:
            return None
        normalized = BossCardAgeRangeInput(**value).model_dump(exclude_unset=True)
        # 插件侧 age.min 不接受 null（只有 max=null 表示不限上限）：显式 min=null 等同于不传，下发前去掉
        if normalized.get("min") is None:
            normalized.pop("min", None)
        return normalized


def _card_filter_unavailable(field):
    return dict(success=False, code="FILTER_CAPABILITY_REQUIRED", effect="none",
                message=f"当前 BOSS 插件未声明按{field}筛选的能力，未打开候选人。请升级插件后重试，不要去掉条件继续。")


class BossResumeBatchTool(LocalToolProxyTool):
    """BOSS 批量读取简历入库：CLI 批量 payload 逐份「识别→入库→记账」，图片字节绝不进 LLM 上下文。

    与 BossResumeDetailTool 同语义的批量版：CLI（boss_resume_batch）在推荐牛人页逐个点开
    卡片读取简历，返回 data.resumes 契约 payload 数组 + data.failures；云端逐份串行执行
    「VL 评估 → 姓名门 → 扣识别费 → 入库 → 回写 match_* → push 进度」（决策⑤逐份推进），
    单份任何环节失败记入 failures 继续（不中断循环，与 CLI 侧 failures 合并语义），
    只返回紧凑摘要列表。全部失败才 RESUME_STORE_FAILED（现有语义保留）。

    注意：工具实例是共享单例（tool_registry.register(tool_cls())），
    禁止把每次调用的状态存 self；tenant/user 一律从 kwargs 的 _trusted_* 取。
    """
    name = "boss_resume_batch"
    visual_recovery_policy = "readonly"
    display_name = "BOSS 批量读取简历入库"
    description = (
        "仅在岗位 greeting_mode=ranked 且用户授权自动联系并明确总上限时，首批传 ranked。"
        "默认每段20份最多联系5位，limit不超过首段份数和总筛选份数，严格按data.ranking.tool和arguments逐步执行。"
        "在用户本机 BOSS 直聘「推荐牛人」页逐个点开牛人卡片批量读取简历（滚动截图拼接，云端识别），"
        "结果逐份自动存入简历库，返回紧凑摘要列表（不含图片与简历全文）。"
        "前置：已在推荐牛人页；不改变当前职位或筛选条件。只读取当前视口，没有历史排除，重复调用可能重读。"
        "limit 是单批容量，不是用户任务总份数。返回 data.resumes（成功入库及评分摘要）、failures（失败项）、"
        "attempted（卡片尝试数）、stop_reason（本批停止原因），以及 continuation。"
        "职位或当轮含活跃度时必须传 activity（包括 ranked），不依赖会员。"
        "职位要求或用户条件含年龄时必须传 age（16-80整数，max=null 不限上限，至少一端）：在点击候选人卡片进入详情页前先按列表卡片年龄匹配，"
        "不符合跳过不点击；没有年龄条件时不传。该筛选不受会员状态影响。设备插件未确认支持该能力时明确失败不下发，"
        "此时不要去掉 age 继续读取，先告知用户本机暂时无法按年龄筛选。"
        "若同次 boss_filter_options 返回的 supported_fields 含 age，年龄改在 boss_filter 传 age，不在本工具传。"
        "no_matching_candidates表示当前条件无匹配，recommendations_boundary表示已到补充推荐区；"
        "下方推荐不作为筛选结果，不读取不入库，此时停止并告知用户。"
        "continuation.available=true 时，tool 和 arguments 给出续筛调用；可按任务剩余数量指定下一批 limit。"
        "available=false 表示本轮不能直接续筛，reason 给出原因；no_progress/search_limit 不代表全部候选人已读完。"
        "每份约30秒，借用真实鼠标；识别按份计费，筛选不包含打招呼或发送消息。"
    )

    class InputModel(BossCardFilterInput):
        limit: Optional[int] = Field(
            None,
            ge=1,
            le=3,
            description="本次调用最多读取的份数，1～3，省略为1；不是整项任务总量。返回成功数可能少于该值",
        )
        ranked: Annotated[Optional[Dict[str, Any]], WithJsonSchema(RankedGreetingInput.model_json_schema())] = Field(
            None, description="只用于用户已授权的按评分分段任务，禁止用于仅筛选或人工名单")

        @field_validator("ranked")
        @classmethod
        def ranked_config(cls, value):
            return RankedGreetingInput.model_validate(value).model_dump(exclude_none=True, exclude_unset=True)

    timeout_seconds = 600

    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, args, progress_queue):
        # legacy 与 domain 两条执行流程都经过此处：下发前按设备已验签清单核对 age 能力声明，
        # 旧插件与无清单设备不会收到该参数（能力上报协商，无版本号门禁）。
        # 未确认能力时不引导「去掉 age 继续」：那会读入年龄范围外的候选人并按份计费，
        # 且续筛会继承「无年龄」。页面滑块设备（探查 supported_fields 含 age）才指向 boss_filter。
        args = {k: v for k, v in args.items() if k not in ("ranked", "activity") or v is not None}
        if args.get("ranked") is not None:
            if not _declares_card_field(device, 'boss_resume_batch', 'ranked'):
                return _ranked_unavailable()
            try:
                RankedGreetingInput.model_validate(args["ranked"])
            except ValueError:
                return dict(success=False, code='INVALID_ARGS', effect='none', message='职位及分段人数无效，未派发')
            if not session_id:
                return dict(success=False, code='NO_IDENTITY', effect='none', message='按评分任务需要原会话')
        if args.get("activity") and not _declares_card_field(device, self.name, "activity"):
            return _card_filter_unavailable("活跃度")
        if args.get("age") and not _device_declares_card_age_filter(device):
            return {"success": False, "code": "FILTER_CAPABILITY_REQUIRED", "effect": "none",
                "message": "当前设备未能确认 BOSS 插件支持在读取时按年龄筛选，未读取候选人。"
                           "同次 boss_filter_options 返回的 supported_fields 含 age 时，年龄改在 boss_filter 传；"
                           "否则不要去掉 age 继续读取，先告诉用户：本机 BOSS 插件暂时无法按年龄筛选，本轮未读取，"
                           "请升级 BOSS 插件后再试，已是最新版时联系管理员"}
        return await super()._dispatch_and_wait(tenant_id, user_id, session_id, device, args, progress_queue)

    def _tool_credit_price(self) -> float:
        # 截图免费（价目表 detail/batch=0，write_result 不扣），预检与扣费口径改为按份简历识别费
        return resume_recognition_price()

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self, operation, kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        from .resume_continuation import (prepare_next, batch_metadata, duplicate_failure,
            filter_terminal_result, filter_stop_message)
        if self.name == 'boss_resume_next':
            kwargs, failure = await prepare_next(kwargs)
            if failure:
                return failure
        tenant_id = kwargs.get("_trusted_tenant_id")
        user_id = kwargs.get("_trusted_user_id")
        session_id = kwargs.get("_session_id")
        progress_queue = kwargs.get("_progress_queue")
        result = await super().execute(**kwargs)
        from .boss_visual_recovery import public_recovery_metadata

        # CLI 失败/非 success：message/code 透传，不落库；data 一律置 None（图片字节绝不进上下文）
        if not result.get("success"):
            return {**result, "data": result.get("data") if result.get("code") == "STALE_CONTINUATION" else public_recovery_metadata(result) or None}

        data = result.get("data") or {}
        from .ranked_greeting import check_ranked_page, finish_batch
        if failure := await check_ranked_page(kwargs, data):
            return {**result, **failure}
        metadata = batch_metadata(result, kwargs)
        resumes = data.get("resumes")
        terminal = filter_terminal_result(result, metadata)
        if terminal is not None:
            return await finish_batch(kwargs, result, terminal)
        if resumes == [] and data.get('stop_reason') in ('no_progress', 'search_limit', 'viewport_complete') and not data.get('failures'):
            return {**result, 'data': {**metadata, 'resumes': [], 'failures': []},
                'message': '当前列表未找到更多未处理候选人；已停止，请检查列表或调整条件'}
        if not isinstance(resumes, list) or not resumes:
            # 无简历可入库：data.failures 是客户端逐卡失败现场（含画布等元信息的定位线索），
            # 必须随 message/data 透出给 LLM 与 trace——2026-09-10 客户现场排障时该分支把 data
            # 置 None 吞掉证据，只能翻 invocation 原始表才拿到失败原因。纯文本无图片，
            # 不违反「图片字节绝不进 LLM 上下文」约束。
            attempted = data.get("attempted")
            raw_failures = [f for f in (data.get("failures") or []) if isinstance(f, dict)]
            failure_summary = [
                {"name": f.get("name"), "error": str(f.get("error") or "")[:120]}
                for f in raw_failures[:5]
            ]
            # bool 是 int 子类：客户端异常回传 True/False 时不当作份数
            tried = (
                f"尝试 {attempted} 张卡片"
                if isinstance(attempted, int) and not isinstance(attempted, bool)
                else "客户端未返回尝试数"
            )
            first = failure_summary[0] if failure_summary else None
            first_note = f"，第一个失败：{first.get('name') or '未知姓名'}—{first['error']}" if first else ""
            logger.error(
                f"后端日志：boss_resume_batch 结果无简历可入库 attempted={attempted} "
                f"failures={json.dumps(failure_summary, ensure_ascii=False)}"
            )
            return {
                "success": False,
                "code": "RESUME_PAYLOAD_INVALID",
                "message": f"CLI 批量结果缺少 resumes 数组或为空（未读取到任何简历，{tried}{first_note}）",
                "effect": result.get("effect"),
                "data": {**metadata, "failures": failure_summary},
                "invocation_id": result.get("invocation_id"),
            }
        # CLI 侧单份失败（打开超时/读取失败等）与云端识别/入库失败合并到同一 failures 列表
        failures: List[Dict[str, Any]] = [
            f for f in (data.get("failures") or []) if isinstance(f, dict)
        ]

        # 逐份串行「VL 评估→姓名门→扣费→入库→回写评分→进度」（v2 设计 §4.2，决策⑤）：
        # 单份任何环节失败捕获记录，不中断循环（尽量多收简历）
        summaries: List[Dict[str, Any]] = []
        ordinals = []
        excluded = set(kwargs.get('exclude_names') or [])
        seen = set()
        for idx, payload in enumerate(resumes):
            duplicate = duplicate_failure(payload, excluded, seen, kwargs.get('expected_job_name'), kwargs)
            if duplicate:
                failures.append(duplicate)
                continue
            name = payload.get("candidate_name") if isinstance(payload, dict) else None
            evaluation: Optional[Dict[str, Any]] = None
            # 非 dict payload 不进 VL（放行给入库契约校验转 ResumePayloadError，原语义）
            if isinstance(payload, dict):
                if not (payload.get("candidate_name") or "").strip():
                    failures.append({"name": None, "error": "payload 缺候选人姓名（candidate_name）：姓名唯一来源=非截图识别，不评估不入库"})
                    continue
                error_code, error_message, evaluation = await _evaluate_resume_via_vl(
                    tenant_id, payload,
                    invocation_id=result.get("invocation_id"),
                    session_id=session_id, user_id=user_id,
                )
                if error_code:
                    logger.error(
                        f"后端日志：boss_resume_batch 第 {idx + 1} 份云端评估未通过 "
                        f"code={error_code} candidate={name}"
                    )
                    failures.append({"name": name, "error": error_message})
                    continue
                # 姓名门通过 → 按份扣识别费（v2：评分成功=服务交付，入库失败不退）
                await _bill_resume_recognition(
                    tenant_id, user_id, session_id, result.get("invocation_id")
                )
            try:
                record = await asyncio.to_thread(
                    recruiting_resume_service.create_resume_record_from_tool_result,
                    tenant_id, user_id, payload, "boss",
                )
            except recruiting_resume_service.ResumePayloadError as e:
                logger.error(f"后端日志：boss_resume_batch 第 {idx + 1} 份入库失败 payload 不符契约: {e}")
                failures.append({"name": name, "error": f"{e}"})
                continue
            except Exception as e:
                logger.opt(exception=True).error(f"后端日志：boss_resume_batch 第 {idx + 1} 份入库失败: {e}")
                failures.append({"name": name, "error": "简历入库失败（数据库或存储异常）"})
                continue
            ordinals.append(idx)
            summaries.append({
                "resume_id": record["id"],
                "candidate_name": record.get("candidate_name"),
                "job_name": record.get("job_name"),
                "job_id": record.get("job_id"),
                "image_count": len(record.get("images") or []),
                "summary_preview": (record.get("resume_summary") or "")[:80],
            })
            if record.get("job_warning"):
                summaries[-1]["warning"] = record["job_warning"]
            # 回写 match_*（v2：评分已在 VL 调用内完成，此处仅落库；失败不阻塞）
            _apply_match_fields(
                summaries[-1],
                await _match_fields_from_evaluation(evaluation, tenant_id, record),
            )
            self._push_progress(progress_queue, {
                "type": "progress",
                "invocation_id": result.get("invocation_id"),
                "text": f"✅ 第 {idx + 1}/{len(resumes)} 份已入库：{record.get('candidate_name')}",
            })

        # 入库留痕（2026-09-10 排障整改：成功几份、哪几份，服务端日志直接可查）
        logger.info(
            f"后端日志：boss_resume_batch 入库完成 成功 {len(summaries)}/{len(resumes)} 份 "
            f"resume_ids={[s['resume_id'] for s in summaries]} failures={len(failures)}"
        )

        # 全部失败 → fail-loud；部分/全部成功 → success=True（失败信息在 failures）
        if not summaries:
            return {
                "success": False,
                "code": "RESUME_STORE_FAILED",
                "message": f"批量读取 {len(resumes)} 份简历但全部入库失败，请稍后重试或联系管理员",
                "effect": result.get("effect"),
                "data": {**metadata, "resumes": [], "failures": failures},
                "invocation_id": result.get("invocation_id"),
            }

        # 返回给 LLM 的 data 只含紧凑摘要 + failures（绝不含 base64/简历全文，
        # recruiting-operator 上下文预算仅 8000 token，完整内容到简历库页面看）
        names = "、".join(s["candidate_name"] or "?" for s in summaries)
        message = f"已存入简历库 {len(summaries)} 份：{names}"
        if stop_note := filter_stop_message(data.get('stop_reason')):
            message += f"；{stop_note}"
        if failures:
            first = failures[0]
            message += f"；{len(failures)} 份失败（第一个：{first.get('name') or '未知姓名'}—{first.get('error')}）"
        # 基类在 effect=unknown 时已给 message 追加「实际效果未知」提示，覆写摘要时必须保留
        if UNKNOWN_EFFECT_NOTICE in (result.get("message") or ""):
            message = f"{message}；{UNKNOWN_EFFECT_NOTICE}"
        return await finish_batch(kwargs, result, {**result,
            "data": {**metadata, "resumes": summaries, "failures": failures}, "message": message}, ordinals=ordinals)


class BossResumeNextTool(BossResumeBatchTool):
    name = 'boss_resume_next'
    display_name = 'BOSS 继续筛选简历'
    description = (
        '读取同一筛选链中未处理的候选人，当前视口耗尽后滚动列表，最多扫描30屏。'
        '不切职位、不修改筛选；页面职位不符拒绝，筛选档位尚未硬校验。'
        '从 continue_from 的可信历史累计排除已尝试姓名（含失败项），限定原用户、会话及设备；'
        '按姓名去重，可能跳过同名不同人，不提供跨轮全局候选人去重。'
        '引用串行消费，过期引用返回 STALE_CONTINUATION，不重复派发。'
        'limit 是单批容量；输出与 boss_resume_batch 相同，每次 continuation.arguments 是下一批引用。'
        '年龄和活跃度沿用本轮首批 boss_resume_batch 的 age 和 activity（续筛参数自动继承，不单独设置）。'
        'continuation.available=false 时停止推进，reason 表明原因；无进展不等于全列表读完。'
        'no_matching_candidates为当前条件无匹配；recommendations_boundary为无更多匹配，补充推荐不读取。'
        '读取并识别入库，不打招呼或发送消息；每份约30秒并按份计识别费。'
    )

    class InputModel(BaseModel):
        continue_from: str = Field(..., min_length=36, max_length=36,
            pattern=r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
            description='最新结果 continuation.arguments.continue_from（同 continuation_id）；UUID 引用，不接受自行提供的排除名单')
        limit: int = Field(3, ge=1, le=3, description='本次最多读取1～3份，省略为3；不是用户任务总量，可按剩余份数设置')

    # 一批可能扫描多屏；停止仍受 CLI 搜索上限约束。
    timeout_seconds = 900
    heal_eligible = True  # Typed recovery keeps the original cursor, job and exclusion history.


# ============== 详情页打招呼三件套（筛选主路径，2026-09-28，见 docs/ideas_finished.md 20261011-1456） ==============
# 纯代理工具（无计费、无云端后处理）：云端 AI 编排筛选主流程，每候选人四步——
# boss_open_detail（开详情）→ boss_resume_detail（既有，读取+VL 评估入库）→
# 默认 boss_close_detail（评分入库后等人工审核）；明确直接模式才启用boss_greet_detail。


class BossOpenDetailInput(BossCardFilterInput):
    name: str = Field(
        ..., min_length=1, max_length=30,
        description="候选人姓名（精确，与推荐列表卡片姓名一致）",
    )


class BossOpenDetailTool(LocalToolProxyTool):
    """打开指定候选人的简历详情（纯代理：本机 Runtime 执行，无云端后处理、无计费）。"""

    visual_recovery_policy = "page_state"
    name = "boss_open_detail"
    display_name = "BOSS 打开简历详情"
    description = (
        "打开指定姓名候选人的简历详情（推荐牛人页按姓名找人并点开，保持详情打开）。"
        "逐人筛选有活跃度条件时传 activity，并传适用的卡片年龄 age，人工点名不套用岗位条件。opened=false 且 skipped_by 时跳过该人，不读取或联系。"
        "默认流程：boss_open_detail → boss_resume_detail评分入库 → boss_close_detail，等待人工审核。"
        "只有用户明确选择评分合格后立即打招呼，才调boss_greet_detail(greet_in_detail=true)。"
        "前置：已在推荐牛人页。打开借用真实鼠标，期间勿动鼠标"
    )
    InputModel = BossOpenDetailInput
    timeout_seconds = 300

    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, args, progress_queue):
        args = {k: v for k, v in args.items() if v is not None}
        for field, label in (("activity", "活跃度"), ("age", "年龄")):
            if args.get(field) and not _declares_card_field(device, self.name, field):
                return _card_filter_unavailable(label)
        return await super()._dispatch_and_wait(tenant_id, user_id, session_id, device, args, progress_queue)


class BossGreetDetailInput(BaseModel):
    name: str = Field(
        ..., min_length=1, max_length=30,
        description="候选人姓名（校验当前打开的详情属于该候选人，防止打错人）",
    )
    dry_run: bool = Field(
        False, description="只定位不点击（测试链路，默认 false 真实点击）",
    )
    greet_in_detail: StrictBool = Field(False,
        description="默认关闭；仅用户明确选择本轮评分合格后直接打招呼时传true，人工审核模式不传")


class BossGreetDetailTool(LocalToolProxyTool):
    """在当前打开的简历详情页点「打招呼」（纯代理：本机 Runtime 执行，无云端后处理、无计费）。"""

    name = "boss_greet_detail"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 详情页打招呼"
    description = (
        "在当前打开的简历详情页点「打招呼」（校验详情属于指定姓名候选人，防止打错人；"
        "已打过则幂等返回；打完自动关闭详情）。greet_in_detail默认false，未显式true不执行。"
        "仅用户主动选择本轮合格后直接打招呼且评分已matched时传true；"
        "默认人工审核后给出名单，用列表页boss_greet。dry_run=true只定位，不代替显式启用。"
        "写动作，期间勿动鼠标"
    )
    InputModel = BossGreetDetailInput
    timeout_seconds = 600

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        if args.get('greet_in_detail') is not True:
            return '详情页打招呼默认关闭；仅用户明确选择评分合格后直接打招呼时传greet_in_detail=true。默认评分入库后等待人工审核名单'
        return None


class BossCloseDetailTool(LocalToolProxyTool):
    """关闭当前打开的简历详情弹层（纯代理：本机 Runtime 执行，无业务副作用）。"""

    name = "boss_close_detail"
    visual_recovery_policy = "page_state"
    display_name = "BOSS 关闭简历详情"
    description = (
        "关闭当前打开的简历详情弹层（默认评分入库后关闭并等待人工审核，无业务副作用）"
    )

    class InputModel(BaseModel):
        pass


# ============== 话术发送闭环（职位管理 → boss_send_to / boss_send_current，2026-08-17） ==============

# 简历摘录上限（字符）：供 LLM 填话术 {{占位符}} 用，够提炼亮点且省上下文
SCRIPT_RESUME_EXCERPT_CHARS = 600


def _resolve_job_script(
    tenant_id: str, job_name: Optional[str], title: str
) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
    """在「职位管理」里定位话术（标题精确 → 包含兜底）。返回 (script, error)。

    话术只在所属职位下解析，绝不跨职位（简历-职位匹配设计 §4.3）：
    - 必须先定位唯一职位：job_name 必传（精确匹配，包含兜底需唯一命中）；
      租户恰好只有一个职位时可省略 job_name
    - 定位不到职位（无职位 / 名字不存在 / 多职位未传 / 包含匹配多义）→ 报错并列出现有职位名
    - 定位到职位后只在该职位的 scripts 里找（标题精确 → 包含兜底，逻辑不变）
    """
    jobs = recruiting_job_service.list_jobs(tenant_id)
    if not jobs:
        return None, "职位管理里还没有职位，请先在「职位管理」页面添加职位与话术"

    all_names = "、".join(j["job_name"] for j in jobs)
    if job_name:
        matched = [j for j in jobs if j["job_name"] == job_name] or [
            j for j in jobs if job_name in j["job_name"]
        ]
        if not matched:
            return None, f"职位管理中没有职位「{job_name}」，现有：{all_names}"
        if len(matched) > 1:
            names = "、".join(j["job_name"] for j in matched)
            return None, f"职位「{job_name}」匹配到多个职位（{names}），请传完整职位名"
    elif len(jobs) == 1:
        matched = jobs
    else:
        return None, f"职位管理里有 {len(jobs)} 个职位，必须传 job_name 定位话术所属职位；现有：{all_names}"

    job = matched[0]
    detail = recruiting_job_service.get_job(tenant_id, job["id"])
    scripts = (detail or {}).get("scripts", [])
    for s_ in scripts:  # 标题精确
        if s_.get("title") == title:
            return {"job_name": job["job_name"], "category": s_.get("category", ""),
                    "title": s_.get("title", ""), "content": s_.get("content", "")}, None
    for s_ in scripts:  # 标题包含兜底
        if title in s_.get("title", ""):
            return {"job_name": job["job_name"], "category": s_.get("category", ""),
                    "title": s_.get("title", ""), "content": s_.get("content", "")}, None
    available = [s_.get("title", "") for s_ in scripts]
    return None, f"职位「{job['job_name']}」里没找到话术「{title}」，可选：{'、'.join(available) or '（无）'}"


# key_info 截断上限（防 OCR 注入文本借道评分提炼结果进上下文，Phase 2 CR 遗留）：
# str 字段 ≤200 字、数组每项 ≤50 字、数组 ≤8 项
KEY_INFO_STR_MAX_CHARS = 200
KEY_INFO_LIST_ITEM_MAX_CHARS = 50
KEY_INFO_LIST_MAX_ITEMS = 8


def _truncate_key_info(key_info: Any) -> Optional[Dict[str, Any]]:
    """key_info 长度截断：str 字段 ≤200 字、数组每项 ≤50 字、数组 ≤8 项。

    key_info 源自评分 LLM 对 OCR 正文的提炼，可能夹带超长原文片段；截断防注入文本借道。
    保留 str/数字/数组（仅 str/数字项）/null 值，其余类型丢弃；非 dict 输入返回 None。
    """
    if not isinstance(key_info, dict):
        return None
    truncated: Dict[str, Any] = {}
    for key, val in key_info.items():
        if isinstance(val, str):
            truncated[key] = val[:KEY_INFO_STR_MAX_CHARS]
        elif isinstance(val, list):
            items: List[Any] = []
            for item in val[:KEY_INFO_LIST_MAX_ITEMS]:
                if isinstance(item, str):
                    items.append(item[:KEY_INFO_LIST_ITEM_MAX_CHARS])
                elif isinstance(item, (int, float)) and not isinstance(item, bool):
                    items.append(item)
            truncated[key] = items
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            truncated[key] = val
        elif val is None:
            truncated[key] = None
    return truncated


def _resume_match_brief(
    tenant_id: str, candidate_name: str, owner_user_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """按姓名定位简历（可见范围内精确同名才定位，同名多条取最新），取评分结果 + OCR 摘录。

    无精确同名返回 None（不回退到模糊近似名结果，避免「张三」误关联「张三丰」，
    评审修复 2026-12-20）。owner_user_id 非 None（普通账号）只在本人简历内定位
    （管理员 None = 全租户）。返回 {resume_id, match_score, key_info（截断版）, ocr_excerpt}；
    match_score / key_info 为 None 表示该简历未评分（评分失败留 NULL 的设计 §3 兜底路径）。
    """
    latest = recruiting_resume_service.latest_resume_by_exact_name(
        tenant_id, candidate_name, owner_user_id=owner_user_id
    )
    if not latest:
        return None
    full = recruiting_resume_service.get_resume(tenant_id, latest["id"], owner_user_id=owner_user_id)
    if not full:
        return None
    return {
        "resume_id": full.get("id"),
        "match_score": full.get("match_score"),
        "key_info": _truncate_key_info(full.get("key_info")),
        "ocr_excerpt": (full.get("ocr_text") or "")[:SCRIPT_RESUME_EXCERPT_CHARS] or None,
    }


def _find_resume_id_by_name(
    tenant_id: str, candidate_name: str, owner_user_id: Optional[str] = None
) -> Optional[int]:
    """按姓名定位简历 id（可见范围内精确同名才关联 + 同名取最新），无同名返回 None。

    不回退到模糊近似名结果（避免「张三」误关联「张三丰」，评审修复 2026-12-20）。
    owner_user_id 非 None（普通账号）只在本人简历内定位（同名取最新也只取本人范围内的最新）。
    _resume_match_brief 的轻量版：boss_send_to 发送成功后回写沟通记录只用 resume_id，
    不取评分/摘录。
    """
    latest = recruiting_resume_service.latest_resume_by_exact_name(
        tenant_id, candidate_name, owner_user_id=owner_user_id
    )
    return latest["id"] if latest else None


async def _writeback_send_to_comm_log(kwargs: Dict[str, Any], result: Dict[str, Any]) -> None:
    """boss_send_to 真发送成功后，尽力把本次 message 回写为该候选人简历的沟通记录（2026-09-01）。

    触发条件（全部满足才写）：工具结果 success + 设备真发送（data.sent=true）+ 非试跑
    （data.dry_run=false）+ 受信租户身份非空 + to / message 非空。
    落库：direction='out' / channel='boss' / content=message 全文 / user_id=受信用户（可空）/
    occurred_at 缺省（NOW）。简历库无该姓名 → 静默跳过（debug 留痕）。
    回写是「发送成功后的留痕」：任何异常（DB 不可用等）只 warning 吞掉，绝不改变发送结果的
    success / 返回值，也不向 data 加键（不改结果契约）。
    """
    try:
        if not result.get("success"):
            return
        data = result.get("data") or {}
        if not (isinstance(data, dict) and data.get("sent") and not data.get("dry_run")):
            return
        tenant_id = kwargs.get("_trusted_tenant_id")
        candidate_name = (kwargs.get("to") or "").strip()
        message = (kwargs.get("message") or "").strip()
        if not tenant_id or not candidate_name or not message:
            return
        owner_user_id = resolve_owner_user_id(kwargs.get("_trusted_user_id"))
        resume_id = await asyncio.to_thread(
            _find_resume_id_by_name, tenant_id, candidate_name, owner_user_id
        )
        if not resume_id:
            # 当前账号可见范围内没有该姓名：静默跳过（发送已成功，不能因无简历报错）
            logger.debug(
                f"后端日志：boss_send_to 回写沟通记录跳过（当前账号可见范围内无该姓名）"
                f"tenant={tenant_id} to={candidate_name}"
            )
            return
        await asyncio.to_thread(
            recruiting_resume_timeline_service.create_comm_log,
            tenant_id, resume_id, "out", "boss", message,
            kwargs.get("_trusted_user_id"),
        )
    except Exception as e:
        logger.opt(exception=True).warning(
            f"后端日志：boss_send_to 发送成功但沟通记录回写失败（不影响发送结果）"
            f"to={kwargs.get('to')}: {e}"
        )


class BossSendToTool(LocalToolProxyTool):
    """向指定联系人发消息（外部写动作）。会话打开复用统一切换链路（already/搜索/列表兜底+身份校验，
    与 boss_open_chat 同源）；话术模式：script_title 引用「职位管理」话术，
    返回话术原文 + 该候选人简历摘录（SCRIPT_NEEDS_FILL），LLM 填好 {{占位符}} 后带 message 重调完成发送。"""

    name = "boss_send_to"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 向联系人发消息"
    description = (
        "仅用户明确要求且已确认回复时，可改传 to、followup_resume_id 和 exchange 单独申请交换，不传其他参数。"
        "在用户本机 BOSS 直聘「沟通」页打开指定联系人的会话（统一会话切换：已在目标会话零点击/"
        "搜索找人/会话列表兜底，头部身份校验防串会话，返回 via 路径），逐字输入消息并发送（外部写动作；"
        "dry_run=true 只输入不发送）。话术模式：不传 message 而传 script_title（「职位管理」里的话术标题）时，"
        "返回话术原文与该候选人简历摘录（code=SCRIPT_NEEDS_FILL），把 {{占位符}} 替换成具体内容后，"
        "再带完整 message 调用本工具完成发送。前置：当前在沟通页（不在时自动跳转）。"
    )
    timeout_seconds = 300

    class InputModel(BaseModel):
        followup_resume_id: Optional[int] = Field(None, gt=0)
        exchange: Optional[Literal['phone', 'wechat']] = None
        to: str = Field(..., min_length=1, max_length=30, description="联系人姓名（搜索关键词）")
        message: Optional[str] = Field(None, max_length=2000, description="最终消息全文（话术占位符已替换完毕）")
        script_title: Optional[str] = Field(
            None, max_length=100, description="「职位管理」里的话术标题（话术模式，与 message 二选一）"
        )
        job_name: Optional[str] = Field(
            None, max_length=100, description="话术所属职位名（租户有多个职位时必传定位；仅一个职位时可省略）"
        )
        dry_run: bool = Field(False, description="只输入不发送（测试链路，默认 false 真发送）")

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self, operation, kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        if 'exchange' in kwargs or 'followup_resume_id' in kwargs or 'followup' in kwargs:
            return await super().execute(**kwargs)
        tenant_id = kwargs.get("_trusted_tenant_id")
        script_title = (kwargs.get("script_title") or "").strip()
        if script_title:
            if kwargs.get("message"):
                return {"success": False, "code": "INVALID_ARGS",
                        "message": "script_title（话术模式）与 message 只能二选一：要么传 script_title 取话术填占位符，要么直接传最终 message"}
            if not tenant_id:
                return {"success": False, "code": "NO_IDENTITY", "message": "无法确定用户身份，请重新登录后再试"}
            script, err = await asyncio.to_thread(
                _resolve_job_script, tenant_id, kwargs.get("job_name"), script_title
            )
            if err:
                return {"success": False, "code": "NOT_FOUND", "message": err}
            brief = await asyncio.to_thread(
                _resume_match_brief, tenant_id, kwargs["to"],
                resolve_owner_user_id(kwargs.get("_trusted_user_id")),
            )
            result: Dict[str, Any] = {
                "success": False,
                "code": "SCRIPT_NEEDS_FILL",
                "message": (
                    f"话术已定位（{script['job_name']}·{script['category']}·{script['title']}）："
                    "请把 content 里的 {{占位符}} 替换为具体内容——优先用 key_info.highlights"
                    "（评分时已提炼），其次 resume_excerpt，均无证据时据实说明或询问用户，严禁编造；"
                    "确认最终文案并征得用户同意后，带完整 message 重新调用本工具发送"
                ),
                "script": script,
                # 评分结果恒返回（未评分/无简历为 null，设计 §5 升级）
                "match_score": None,
                "key_info": None,
            }
            if brief:
                result["match_score"] = brief["match_score"]
                result["key_info"] = brief["key_info"]
                if brief["ocr_excerpt"]:
                    result["resume_excerpt"] = brief["ocr_excerpt"]
                else:
                    result["resume_hint"] = (
                        f"简历库有「{kwargs['to']}」的简历但 OCR 正文为空，无法提供摘录。"
                        "占位符必须有真实证据：改用无占位符的话术，或会话中确有其信息时据实填写——严禁编造"
                    )
            else:
                result["resume_hint"] = (
                    f"简历库暂无「{kwargs['to']}」的简历。占位符必须有真实证据，三选一："
                    "① 改用无占位符的话术（如 开场·技术栈匹配 / 开场·活跃候选人）；"
                    "② 先用 boss_resume_detail 读取其简历入库后再填；"
                    "③ 会话中确有其信息时据实填写——严禁凭空编造亮点"
                )
            return result
        if not (kwargs.get("message") or "").strip():
            return {"success": False, "code": "INVALID_ARGS",
                    "message": "缺少 message（最终消息全文）；或改用 script_title 话术模式"}
        # 走到这里必为 message 模式（话术模式在前面已 return），设备结果 data={to, via, sent, dry_run}
        result = await super().execute(**kwargs)
        # 发送成功后尽力回写沟通记录（真发送才写；失败只留日志，绝不影响发送结果）
        await _writeback_send_to_comm_log(kwargs, result)
        return result


class BossSendCurrentTool(LocalToolProxyTool):
    """向当前会话发消息（外部写动作）。话术模式同 BossSendToTool（无候选人姓名，不带简历摘录）。

    不做发送后沟通记录自动回写：设备结果 data 仅 {sent, dry_run}，无联系人姓名，
    无法定位简历（2026-09-01 决策，暂不回写）。
    """

    name = "boss_send_current"
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 向当前会话发消息"
    description = (
        "在用户本机 BOSS 直聘「沟通」页向当前已选会话逐字输入消息并发送（外部写动作；dry_run 只输入不发送）。"
        "话术模式：不传 message 而传 script_title（「职位管理」里的话术标题）时，返回话术原文"
        "（code=SCRIPT_NEEDS_FILL），把 {{占位符}} 替换后带完整 message 重调完成发送。"
        "前置：当前在沟通页且已选中会话（右侧有发送按钮）。"
    )
    timeout_seconds = 300

    class InputModel(BaseModel):
        message: Optional[str] = Field(None, max_length=2000, description="最终消息全文（话术占位符已替换完毕）")
        script_title: Optional[str] = Field(
            None, max_length=100, description="「职位管理」里的话术标题（话术模式，与 message 二选一）"
        )
        job_name: Optional[str] = Field(
            None, max_length=100, description="话术所属职位名（租户有多个职位时必传定位；仅一个职位时可省略）"
        )
        dry_run: bool = Field(False, description="只输入不发送（测试链路，默认 false 真发送）")

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self, operation, kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        tenant_id = kwargs.get("_trusted_tenant_id")
        script_title = (kwargs.get("script_title") or "").strip()
        if script_title:
            if kwargs.get("message"):
                return {"success": False, "code": "INVALID_ARGS",
                        "message": "script_title（话术模式）与 message 只能二选一"}
            if not tenant_id:
                return {"success": False, "code": "NO_IDENTITY", "message": "无法确定用户身份，请重新登录后再试"}
            script, err = await asyncio.to_thread(
                _resolve_job_script, tenant_id, kwargs.get("job_name"), script_title
            )
            if err:
                return {"success": False, "code": "NOT_FOUND", "message": err}
            return {
                "success": False,
                "code": "SCRIPT_NEEDS_FILL",
                "message": (
                    f"话术已定位（{script['job_name']}·{script['category']}·{script['title']}）："
                    "请结合当前会话上下文把 {{占位符}} 替换为具体内容，征得用户同意后带完整 message 重新调用本工具发送"
                ),
                "script": script,
            }
        if not (kwargs.get("message") or "").strip():
            return {"success": False, "code": "INVALID_ARGS",
                    "message": "缺少 message（最终消息全文）；或改用 script_title 话术模式"}
        return await super().execute(**kwargs)


# ============== 沟通会话读取与切换（只读，2026-08-27 随 boss-cli read-chat/open-chat 新增） ==============


class BossReadChatInput(BaseModel):
    followup_resume_id: Optional[int] = Field(None, gt=0, description="单独传此参数，打开已招呼简历对应的会话核验回复，不发送申请")
    contact: Optional[str] = Field(
        None, min_length=1, max_length=30,
        description="可选：联系人姓名，校验当前打开的会话是否为该联系人；不匹配时报错并列出可用联系人，绝不自动切换会话",
    )


class BossReadChatTool(LocalToolProxyTool):
    """读取当前会话消息流 + 全部未读会话清单（只读，设备执行单次快照）。"""

    name = "boss_read_chat"
    visual_recovery_policy = "readonly"
    display_name = "BOSS 读取会话消息"
    description = (
        "读取用户本机 BOSS 直聘「沟通」页当前会话的消息流（谁发了什么：me/them/system + 正文 + 时间 + 我方已读状态）"
        "与左侧全部未读会话清单（姓名/未读条数/最后一条预览）及总未读徽章。纯只读，不点击、不切换会话；"
        "传 contact 时校验当前会话身份，不匹配报错。前置：已在沟通页（不在时先 boss_goto chat）且已打开一个会话"
    )
    InputModel = BossReadChatInput


class BossOpenChatInput(BaseModel):
    contact: str = Field(
        ..., min_length=1, max_length=30,
        description="联系人姓名（精确，与头部/会话列表姓名 trim 全等）",
    )


class BossOpenChatTool(LocalToolProxyTool):
    """切换到指定联系人会话（无外部写副作用）：already 零点击 / search 搜索优先 / list 会话列表兜底。"""

    name = "boss_open_chat"
    visual_recovery_policy = "page_state"
    display_name = "BOSS 打开会话"
    description = (
        "在用户本机 BOSS 直聘「沟通」页切换到指定联系人的会话（不发消息，无外部写副作用）。"
        "已在目标会话时零点击返回；优先搜索找人进入对话，失败回退点击左侧会话列表项（视口外自动滚动），"
        "返回 via=already/search/list 告知实际路径。打开后用 boss_read_chat 读取消息。"
        "前置：已在沟通页（不在时先 boss_goto chat）。操作借用真实鼠标约 3-10 秒，期间勿动鼠标"
    )
    InputModel = BossOpenChatInput


class BossInboundToolBase(LocalToolProxyTool):
    """牛人主动（boss_inbound_scan / boss_inbound_read）共用基座（设计 §6.1/§6.6）。

    durable 阶段参数恰为 CLI 参数，且每次都能由模型入参确定性重新导出
    （job_id → 本租户职位名），恢复时重新导出与保存的参数完全相等。
    注意：工具实例是共享单例，禁止把每次调用的状态存 self；tenant/user 一律取 _trusted_*。
    """

    visual_recovery_policy = "readonly"

    async def _find_ready_device(self, tenant_id, user_id):
        device, error = await super()._find_ready_device(tenant_id, user_id)
        if device is None and error == self.unsupported_provider_message:
            # 声明接管调度授权的设备缺本工具时，闸门只会给出「不支持 BOSS」通用文案；
            # 若同一设备可跑既有 BOSS 工具（provider 本身就绪），放行到 _dispatch_and_wait
            # 的能力声明检查，统一返回牛人主动升级提示（§6.6）。
            from src.local_tools.device_policy import device_ready_error
            from datetime import timezone
            devices = await asyncio.to_thread(repository.list_devices, tenant_id, user_id)
            selected = next((d for d in devices if d.get("selected") and d.get("status") == "active"), None)
            if selected is not None and device_ready_error(
                    selected, "boss_read_chat", datetime.now(timezone.utc)) is None:
                return selected, None
        return device, error

    @classmethod
    def resolve_phase_arguments(cls, tenant_id, args):
        """模型入参 → durable 阶段参数的同步核心推导（恰为 CLI 参数）。

        job_id 每次按本租户职位库重新解析为职位名（与「我发起」链路同一约定：职位库职位名
        = BOSS 沟通页职位名）；scan 的 limit 不进阶段，结果后处理时从模型入参取；read 额外
        带 name/candidate_ref。职位不存在或非本租户抛 ValueError。派发侧
        derive_phase_arguments 与恢复预检（agent_runner.local_recovery.can_restore）共用
        同一推导：恢复时保存的阶段参数必须能由模型入参重导，重导不一致即意图已变化。
        """
        _, job_name = recruiting_resume_service._lookup_job_id(tenant_id, args.get("job_id"))
        phase = {"job_name": job_name}
        if cls.name == "boss_inbound_read":
            phase["name"] = args.get("name")
            phase["candidate_ref"] = args.get("candidate_ref")
        return phase

    async def derive_phase_arguments(self, kwargs):
        """模型入参 → durable 阶段参数。返回 (phase_kwargs, None) 或 (None, 失败结果)。

        核心推导见 resolve_phase_arguments（同步、与恢复预检共用）；本方法补充保留
        下划线开头的受信注入参数（_trusted_*/_session_id/_progress_queue 等），并把
        ValueError 转成不派发的失败结果。
        """
        phase = {key: value for key, value in kwargs.items() if key.startswith("_")}
        try:
            resolved = await asyncio.to_thread(
                self.resolve_phase_arguments, kwargs.get("_trusted_tenant_id"),
                {key: value for key, value in kwargs.items() if not key.startswith("_")})
        except ValueError as e:
            return None, {"success": False, "code": "INVALID_ARGS", "effect": "none",
                          "message": f"{e}；未派发"}
        phase.update(resolved)
        return phase, None

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        # 兼容两种参数形状：legacy/模型入参（job_id 等，job_name 缺省跳过）与
        # durable 阶段参数（CLI 形状，job_name 必须非空）
        if "job_name" in args and not str(args.get("job_name") or "").strip():
            return "job_name 不能为空：请传本租户职位库中的职位名（与 BOSS 沟通页职位下拉名一致）"
        return None

    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, args, progress_queue):
        # legacy 与 durable 两条流程都经过此处：模型入参先解析成本租户职位名转成 CLI 参数；
        # 下发前按设备已验签插件清单核对牛人主动能力声明（判定方式同 _declares_card_field，
        # 旧插件与无清单设备都算未声明），未声明不派发、不建 invocation。
        if args.get("job_name") is None:
            try:
                _, job_name = await asyncio.to_thread(
                    recruiting_resume_service._lookup_job_id, tenant_id, args.get("job_id"))
            except ValueError as e:
                return {"success": False, "code": "INVALID_ARGS", "effect": "none",
                        "message": f"{e}；未派发"}
            args = ({"name": args.get("name"), "candidate_ref": args.get("candidate_ref"),
                     "job_name": job_name} if self.name == "boss_inbound_read"
                    else {"job_name": job_name})
        if not _declares_inbound_tool(device, self.name):
            return {"success": False, "code": "LOCAL_DEVICE_UNSUPPORTED", "effect": "none",
                    "message": _INBOUND_UNSUPPORTED_MESSAGE}
        return await super()._dispatch_and_wait(tenant_id, user_id, session_id, device, args, progress_queue)


class BossInboundScanTool(BossInboundToolBase):
    """BOSS 牛人主动扫描：沟通页选职位 + 「牛人发起」标签，返回待处理名单（只读，设计 §5.1/§6.2）。"""

    name = "boss_inbound_scan"
    # scan 改页面选择（职位下拉/发起方标签），与 CLI 恢复事实 operationClass 'page_state' 同策略
    visual_recovery_policy = "page_state"
    display_name = "BOSS 牛人主动扫描"
    description = (
        "在用户本机 BOSS 直聘「沟通」页选定指定职位并发起方标签切到「牛人发起」，扫描当前会话列表，"
        "返回牛人主动打招呼的待处理名单（姓名/时间/未读数/candidate_ref 引用），"
        "本后台已处理过的牛人自动剔除不重复出现。"
        "job_id 传职位管理里的职位 ID，职位名须与 BOSS 沟通页职位下拉名一致；"
        "limit 为本次最多返回的待处理人数（按最近优先截取）。"
        "reply_script_content 可选：该职位没有配置「主动应答」话术时传用户在开局提问卡里"
        "填写的话术正文（1-2000 字，派发前校验，仅本次使用）；职位已配置时不要传。"
        "返回 pending 为空时说明当前没有待处理的牛人主动会话。"
        "返回里的 reply_script 是本轮确认的话术原文（title/content/token），"
        "source=job 表示取自职位配置，source=user 表示用户本次填写（title 为 null），"
        "为 null 表示没有可用话术，本次只筛选入库、不回复；"
        "把 reply_script 原文展示给用户并取得明确同意后，才对评分达标者调用 boss_inbound_reply"
        "（script_token 与 script_content 原样取自 reply_script）。"
        "拿到名单后对每人调用 boss_inbound_read 读取简历入库。"
        "扫描过程借用真实鼠标约 10-30 秒（选职位/选标签/列表回顶），期间勿动鼠标"
    )

    class InputModel(BaseModel):
        job_id: str = Field(
            ..., pattern=r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$',
            description="职位管理里的职位 ID（UUID），必须是本租户职位",
        )
        limit: int = Field(
            10, ge=1, le=50,
            description="本次最多返回的待处理人数，1-50，省略为 10",
        )
        reply_script_content: Optional[str] = Field(
            None, min_length=1, max_length=2000,
            description="可选：职位未配置「主动应答」话术时，用户在开局提问卡里填写、"
                        "达标后原样发送的话术正文（1-2000 字，仅本次使用）；职位已配置时不传",
        )

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        error = super()._validate_args(args)
        if error:
            return error
        content = args.get("reply_script_content")
        if content is None:
            return None
        text = str(content).strip()
        if not text:
            return "reply_script_content 不能为空白：请填写话术正文，或省略该参数"
        if "{{" in text:
            return "reply_script_content 含 {{ 占位符，不支持自动发送；请填写成品话术"
        if len(text.encode("utf-16-le")) // 2 > _REPLY_SCRIPT_MAX_LENGTH:
            return f"reply_script_content 超过 {_REPLY_SCRIPT_MAX_LENGTH} 字，不支持自动发送；请缩短"
        return None

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            # durable 阶段参数不含 reply_script_content（同 limit），派发前在这里校验模型入参
            args_error = self._validate_args(
                {key: value for key, value in kwargs.items() if not key.startswith("_")})
            if args_error:
                return {"success": False, "code": "INVALID_ARGS", "effect": "none",
                        "message": f"{args_error}；未派发"}
            return await execute_domain(self, operation, kwargs)
        result = await super().execute(**kwargs)
        return await finalize_inbound_scan(kwargs, result)


class BossInboundReadTool(BossInboundToolBase):
    """BOSS 牛人主动读取入库：按引用打开牛人主动会话，核验身份后读在线简历，
    云端识别、评分、入库并记录处理标记（只读，设计 §5.2/§6.3/§6.5）。

    计费口径与 boss_resume_detail 相同：按份简历识别费，姓名门通过后扣；
    skipped 三种原因不读简历、不扣费、不入库。
    """

    name = "boss_inbound_read"
    display_name = "BOSS 牛人主动读取入库"
    description = (
        "在用户本机 BOSS 直聘「沟通」页按 candidate_ref 引用定位牛人主动会话（引用来自 "
        "boss_inbound_scan 返回的名单，30 分钟内有效），核验确属牛人发起且我方未回复后，"
        "打开「在线简历」读取（滚动截图拼接，云端识别），识别、评分并自动存入简历库"
        "（来源记为「牛人主动」），返回紧凑摘要（不含图片与简历全文）。"
        "name/candidate_ref 必须原样来自 boss_inbound_scan 同一条名单；job_id 为本租户职位 ID。"
        "不是牛人主动发起（not_inbound）、我方已回复（already_replied）或对方未开放在线简历"
        "（no_online_resume）时直接跳过，不读简历、不扣费、不入库。"
        "每份约 1-2 分钟，借用真实鼠标（列表滚动定位/点开会话/读简历/关浮层），期间勿动鼠标；"
        "识别按份计费"
    )
    timeout_seconds = 600

    class InputModel(BaseModel):
        job_id: str = Field(
            ..., pattern=r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$',
            description="职位管理里的职位 ID（UUID），必须是本租户职位",
        )
        name: str = Field(
            ..., min_length=1, max_length=30,
            description="候选人姓名，原样取自 boss_inbound_scan 名单同一条目",
        )
        candidate_ref: str = Field(
            ..., pattern=r'^boss-inbound-v1:\d{13}:[a-f0-9]{64}$',
            description="boss_inbound_scan 返回的候选人引用（30 分钟内有效），在列表中唯一定位该会话",
        )

    def _tool_credit_price(self) -> float:
        # 与 boss_resume_detail 同口径：按份识别费预检；实际扣费仍由既有识别费链路负责
        return resume_recognition_price()

    async def execute(self, **kwargs) -> Dict[str, Any]:
        from .lifecycle import current_local_operation
        operation = current_local_operation()
        if operation is not None:
            from .domain_flow import execute_domain
            return await execute_domain(self, operation, kwargs)
        return await self._execute_legacy(**kwargs)

    async def _execute_legacy(self, **kwargs) -> Dict[str, Any]:
        tenant_id = kwargs.get("_trusted_tenant_id")
        user_id = kwargs.get("_trusted_user_id")
        session_id = kwargs.get("_session_id")
        result = await super().execute(**kwargs)
        from .boss_visual_recovery import public_recovery_metadata
        recovery = public_recovery_metadata(result)

        # CLI 失败/非 success：message/code 透传（message 已带失败原因），不落库；
        # data 一律只留恢复元信息：图片字节绝不进 LLM 上下文（覆盖所有返回路径）
        if not result.get("success"):
            return {**result, "data": recovery or None}

        payload = result.get("data")
        if not isinstance(payload, dict):
            payload = {}
        skipped = payload.get("skipped")
        if skipped:
            return inbound_skipped_result(result, skipped)
        # 姓名门前置校验（同 boss_resume_detail）：无姓名不进 VL，转入库契约校验语义 fail-loud
        if not (payload.get("candidate_name") or "").strip():
            logger.error("后端日志：boss_inbound_read payload 缺 candidate_name，不进 VL 评估")
            return {
                "success": False,
                "code": "RESUME_PAYLOAD_INVALID",
                "message": "payload 缺 candidate_name：姓名唯一来源=非截图识别，缺省不评估不入库",
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        # 身份四元组核验（设计 §6.3）：必须在扣识别费之前，不过则不入库不扣费
        target, target_error = _inbound_target_of(payload)
        if target_error:
            logger.error(f"后端日志：boss_inbound_read 身份四元组核验未通过: {target_error}")
            return {
                "success": False,
                "code": "RESUME_PAYLOAD_INVALID",
                "message": target_error,
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        # 旧名单查重（评审修复问题 3）：同一四元组此前已入库（另一份名单又发一次 read）时
        # 直接返回既有摘要，不再识别、不再扣费、不再入库；排除本次 invocation。
        from src.local_tools import boss_followup as boss_followup_module
        invocation_id = str(result.get("invocation_id"))
        stored = await asyncio.to_thread(
            boss_followup_module.find_stored_inbound, tenant_id, user_id, target,
            exclude_invocation=invocation_id)
        if stored is not None:
            logger.info(
                f"后端日志：boss_inbound_read 查重命中，跳过识别与计费 resume_id={stored['resume_id']} "
                f"candidate={stored['candidate_name']}")
            return inbound_already_stored_result(result, recovery, stored)
        error_code, error_message, evaluation = await _evaluate_resume_via_vl(
            tenant_id, payload,
            invocation_id=result.get("invocation_id"),
            session_id=session_id, user_id=user_id,
        )
        if error_code:
            # fail-loud：评估失败/姓名门不过不入库不扣费（识别费在姓名门通过后才扣）
            logger.error(
                f"后端日志：boss_inbound_read 云端评估未通过 code={error_code} "
                f"candidate={payload.get('candidate_name')}"
            )
            return {
                "success": False,
                "code": error_code,
                "message": error_message,
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        # 计费前复查（评审修复问题 3）：两个调用并行识别同一牛人时，后到者不得再扣费入库；
        # 同样排除本次 invocation，并行窗口收敛到「查重 → 计费」之间。
        stored = await asyncio.to_thread(
            boss_followup_module.find_stored_inbound, tenant_id, user_id, target,
            exclude_invocation=invocation_id)
        if stored is not None:
            logger.info(
                f"后端日志：boss_inbound_read 计费前查重命中，跳过计费与入库 "
                f"resume_id={stored['resume_id']} candidate={stored['candidate_name']}")
            return inbound_already_stored_result(result, recovery, stored)
        # 姓名门通过 → 按份扣简历识别费（评分成功=服务交付，其后入库失败不退）
        await _bill_resume_recognition(
            tenant_id, user_id, session_id, result.get("invocation_id")
        )
        try:
            record = await asyncio.to_thread(
                recruiting_resume_service.create_resume_record_from_tool_result,
                tenant_id, user_id, payload, "boss_inbound",
                boss_target=target,
                boss_followup={"inbound_invocation": str(result.get("invocation_id"))},
            )
        except recruiting_resume_service.ResumePayloadError as e:
            logger.error(f"后端日志：boss_inbound_read 结果入库失败 payload 不符契约: {e}")
            return {
                "success": False,
                "code": "RESUME_PAYLOAD_INVALID",
                "message": f"{e}",
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        except Exception as e:
            logger.opt(exception=True).error(f"后端日志：boss_inbound_read 结果入库失败: {e}")
            return {
                "success": False,
                "code": "RESUME_STORE_FAILED",
                "message": "简历读取成功但入库失败，请稍后重试或联系管理员",
                "effect": result.get("effect"),
                "data": recovery or None,
                "invocation_id": result.get("invocation_id"),
            }
        logger.info(
            f"后端日志：boss_inbound_read 入库成功 resume_id={record['id']} "
            f"candidate={record.get('candidate_name')} images={len(record.get('images') or [])} "
            f"summary_len={len(record.get('resume_summary') or '')}"
        )
        # 返回给 LLM 的 data 只含紧凑摘要（与 boss_resume_detail 同款，另带来源标记；
        # 图片字节/简历全文/boss_target 绝不进上下文，完整内容到简历库页面看）
        summary = {
            "resume_id": record["id"],
            "candidate_name": record.get("candidate_name"),
            "job_name": record.get("job_name"),
            "job_id": record.get("job_id"),
            "image_count": len(record.get("images") or []),
            "summary_preview": (record.get("resume_summary") or "")[:80],
            "source": "boss_inbound",
        }
        message = f"简历已存入简历库：{summary['candidate_name']}"
        if summary["job_name"]:
            message += f" · {summary['job_name']}"
        message += f" · {summary['image_count']} 张截图"
        if record.get("job_warning"):
            summary["warning"] = record["job_warning"]
            message += f"；{record['job_warning']}"
        _apply_match_fields(
            summary,
            await _match_fields_from_evaluation(evaluation, tenant_id, record),
        )
        if UNKNOWN_EFFECT_NOTICE in (result.get("message") or "") and UNKNOWN_EFFECT_NOTICE not in message:
            message = f"{message}；{UNKNOWN_EFFECT_NOTICE}"
        return {**result, "data": {**recovery, **summary}, "message": message}


# 牛人主动回复的派发前拒绝（boss-inbound-greeting 设计 §6.4）：来源/达标/职位/话术不满足
_REPLY_BLOCKED_CODE = "REPLY_NOT_ALLOWED"
# 用户确认的话术已变化（评审修复问题 1）：派发前 token 失配时的专用拒绝码，
# 与 REPLY_NOT_ALLOWED（范围类拒绝）区分，提示智能体重新扫描并重新取得同意
REPLY_SCRIPT_CHANGED = "REPLY_SCRIPT_CHANGED"
# 「主动应答」话术正文长度上限：与 CLI bossInboundReply.ts 的 MESSAGE_MAX_LENGTH、
# mcp/toolDefs.ts 里 boss_inbound_reply message 的 max(2000) 同口径，且同为 UTF-16 码元
# 计数（JS 字符串 length）——emoji 等增补平面字符 1 码点占 2 码元，按码点计数会出现
# 「服务端放行、CLI 入口拒收」的区间。超长话术必须在派发前拒绝并给出业务原因，
# 否则每次回复都会在 CLI 协议层被拒（模型看到 -32602 而非原因）
_REPLY_SCRIPT_MAX_LENGTH = 2000


def _reply_blocked(message: str, code: str = _REPLY_BLOCKED_CODE) -> Dict[str, Any]:
    return {"success": False, "code": code, "effect": "none",
            "invocation_id": None, "data": None, "message": message}


class BossInboundReplyTool(BossInboundToolBase):
    """BOSS 牛人主动回复（外部写动作，boss-inbound-greeting 设计 §5.3/§6.4）：对达标的牛人主动
    简历原样发送「主动应答」话术并按渠道申请交换联系方式。

    模型提供 resume_id、exchange（缺省 both）、script_token，以及可选 min_score（本轮分数线）
    与 script_content（开局确认的话术正文，2026-12-24 无人值守调整）；话术正文由服务端按指纹
    核对后下发（script_content 缺省时按简历关联职位的「主动应答」分类解析），模型不能改写、
    不能向未达标简历发送。派发前解析（legacy 与 durable 两条流程都经过 _dispatch_and_wait）：
    能力声明 → 来源与处理记录 → 回复状态（每份至多回复一次；unknown 交给预留判断）→ 达标
    → 已关联职位且话术存在（正文为空或含 {{ 占位符拒绝），任一不满足即拒绝且不建 invocation。
    回复状态的预留/回执写在 boss_followup.py。
    """

    name = "boss_inbound_reply"
    # 真实写动作：与 boss_send_to 同款 observe_only——任一步未知即停，绝不重放（CLI 同策略）
    visual_recovery_policy = "observe_only"
    display_name = "BOSS 牛人主动回复"
    description = (
        "对达到本轮分数线的「牛人主动」简历，在用户本机 BOSS 直聘沟通页按身份四元组唯一定位其会话，"
        "原样发送开局确认的话术（正文由服务端按指纹核对后下发，不接受 message 输入），"
        "随后按微信→电话顺序申请交换联系方式（真实写动作）。仅对来源为牛人主动、"
        "已关联职位的简历可用；每份简历至多回复一次。发送前再次核验"
        "牛人主动且我方未回复；非牛人主动（not_inbound）或我方已回复（already_replied）时不发送"
        "任何内容。script_token 与 script_content 都原样取自本轮 boss_inbound_scan 返回的 "
        "reply_script（title/content/token）：script_token 是内容指纹，script_content 是话术正文"
        "——两者缺省时按该职位当前「主动应答」首条话术解析（兼容旧流程）。"
        "min_score 可选：本轮分数线（0-100），传入后按 match_score≥min_score 判达标；"
        "省略时沿用 match_status=matched 口径。指纹与带回话术不一致时返回 REPLY_SCRIPT_CHANGED"
        "（该简历不回复，带回的话术与开局确认的不一致）。"
        "任一步结果未知即停止后续步骤（渠道记 unknown/skipped），绝不重复输入或盲发。"
        "借用真实鼠标约 10-30 秒，期间勿动鼠标"
    )
    timeout_seconds = 300

    class InputModel(BaseModel):
        resume_id: int = Field(
            ..., gt=0,
            description="简历库简历 ID（boss_inbound_read 入库返回的 resume_id）",
        )
        script_token: str = Field(
            ..., pattern=r'^[a-f0-9]{64}$',
            description="原样取自本轮 boss_inbound_scan 返回的 reply_script.token",
        )
        script_content: Optional[str] = Field(
            None, min_length=1, max_length=2000,
            description="原样取自本轮 boss_inbound_scan 返回的 reply_script.content"
                        "（开局确认的话术正文，服务端按指纹核对后原样发送）；省略时按该职位当前话术解析",
        )
        min_score: Optional[int] = Field(
            None, ge=0, le=100,
            description="本轮分数线（0-100）：传入后按 match_score≥min_score 判达标；"
                        "省略时沿用 match_status=matched 口径",
        )
        exchange: Literal['both', 'wechat', 'phone'] = Field(
            'both',
            description="申请交换的渠道：both=微信+电话（缺省）/ wechat / phone",
        )

        @model_validator(mode="after")
        def _fill_default_exchange(self) -> "BossInboundReplyTool.InputModel":
            # 缺省渠道写回 fields_set：normalize_provided_parameters 会带上它，durable 恢复时
            # 模型入参（含缺省值）与 original_intent 投影逐键相等，不会误判意图变化
            self.exchange = self.exchange or 'both'
            return self

    def _validate_args(self, args: Dict[str, Any]) -> Optional[str]:
        # 真实链路的入参恒为模型入参（durable 走基类 execute → run_base）
        if type(args.get("resume_id")) is not int or args.get("resume_id", 0) <= 0:
            return "resume_id 必须是正整数（boss_inbound_read 入库返回的简历 ID）"
        if args.get("exchange", "both") not in ("both", "wechat", "phone"):
            return "exchange 只支持 both | wechat | phone（缺省 both）"
        token = args.get("script_token")
        if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token):
            return "script_token 必须原样取自本轮 boss_inbound_scan 返回的 reply_script.token"
        return None

    async def _dispatch_and_wait(self, tenant_id, user_id, session_id, device, args, progress_queue):
        # 下发前解析（设计 §6.4）：模型入参 { resume_id, exchange } → CLI 入参
        # { followup, message, exchange }；任一不满足即返回失败，不建 invocation。
        # 能力声明与清单摘要在解析前无条件核对（真实链路的入参恒为模型入参）。
        if not _declares_inbound_tool(device, self.name):
            return {"success": False, "code": "LOCAL_DEVICE_UNSUPPORTED", "effect": "none",
                    "message": _INBOUND_UNSUPPORTED_MESSAGE}
        plugin_manifest_digest = (device.get("capabilities_json") or {}).get(
            "plugin_manifest_digests", {}).get(self.provider_key)
        if not plugin_manifest_digest:
            return {"success": False, "code": "LOCAL_DEVICE_UNSUPPORTED", "effect": "none",
                    "message": _INBOUND_UNSUPPORTED_MESSAGE}
        from src.local_tools import boss_followup
        rid = args.get("resume_id")
        if type(rid) is not int or rid <= 0:
            return {"success": False, "code": "INVALID_ARGS", "effect": "none",
                    "message": "resume_id 必须是正整数（boss_inbound_read 入库返回的简历 ID）；未派发"}
        record = await asyncio.to_thread(boss_followup.resolve_inbound, tenant_id, user_id, rid)
        if record is None:
            return _reply_blocked(
                "原记录不是「牛人主动」入库或缺少处理记录，无法回复；请核对原记录（先经 "
                "boss_inbound_scan / boss_inbound_read 处理）")
        if record.get("job_mismatch"):
            # 评审修复问题 2：A 岗会话的简历被改绑到 B 岗后，旧达标结果/旧话术/旧会话
            # 三者错位，绝不能把 B 岗话术发给 A 岗候选人；只拒绝这份简历的回复。
            return _reply_blocked(
                "简历当前关联职位与原会话职位不一致（可能改绑过职位），不自动回复；请核对简历")
        status = record["boss_followup"]
        if status.get("reply_status") == "sent":
            return _reply_blocked("该简历已回复过（每份简历至多回复一次），未派发")
        min_score = args.get("min_score")
        if min_score is not None:
            # 2026-12-24 无人值守调整：本轮分数线由开局提问卡确认，按分数判定达标
            # （match_score 在库里为 INT，空表示未评分），不再看 match_status
            score = record.get("match_score")
            if score is None or score < min_score:
                return _reply_blocked(
                    f"该简历评分未达到本轮分数线（分数：{score if score is not None else '未评分'}，"
                    f"分数线：{min_score}），不自动回复；只对达到本轮分数线的牛人主动简历回复")
        elif record["match_status"] != "matched":
            return _reply_blocked(
                f"该简历未达标（match_status={record.get('match_status') or '未评分'}），"
                "不自动回复；只对达标（matched）的牛人主动简历回复")
        job_id = record.get("job_id")
        if not job_id:
            return _reply_blocked("该简历未关联职位，无法定位「主动应答」话术；请先在简历库完成职位关联")
        script_content = args.get("script_content")
        if script_content is not None:
            # 2026-12-24 无人值守调整：话术正文随扫描返回经 script_content 带回（开局确认的
            # 那份），派发前按「职位 + strip 正文」重算指纹核对，一致即原样下发——不再读取
            # 职位当前话术，处理途中同事改话术不影响本轮。
            content = str(script_content).strip()
            expected_token = recruiting_job_service.inbound_reply_script_token(
                str(job_id), {"content": content})
            if args.get("script_token") != expected_token:
                return _reply_blocked(
                    "带回的话术与开局确认的不一致（指纹核对失败），未发送；"
                    "该简历本轮不回复，继续处理其余简历并在结束时如实说明",
                    REPLY_SCRIPT_CHANGED)
        else:
            script = await asyncio.to_thread(
                recruiting_job_service.first_inbound_reply_script, tenant_id, str(job_id))
            if script is None:
                return _reply_blocked("该职位未配置「主动应答」话术；请先在职位管理里配置后再回复")
            # 用户确认的话术不可被替换（评审修复问题 1）：派发前按当前首条话术重算指纹，与扫描
            # 返回给用户确认的 token 比对。失配说明话术被编辑/换序或简历已改绑职位，拒绝本次回复
            # （只影响这份简历，不建 invocation、不预留、不扣费），由智能体重新扫描、重新展示
            # 当前话术并重新取得同意。
            expected_token = recruiting_job_service.inbound_reply_script_token(str(job_id), script)
            if args.get("script_token") != expected_token:
                return _reply_blocked(
                    "该职位的『主动应答』话术或简历职位已变化，与用户确认的不一致，未发送；"
                    "请重新执行 boss_inbound_scan，展示当前话术并重新取得同意", REPLY_SCRIPT_CHANGED)
            content = (script.get("content") or "").strip()
        if not content or "{{" in content:
            return _reply_blocked(
                "「主动应答」话术正文为空或含 {{ 占位符，不支持自动发送；"
                "请先在职位管理里改成成品话术")
        if len(content.encode("utf-16-le")) // 2 > _REPLY_SCRIPT_MAX_LENGTH:
            return _reply_blocked(
                f"「主动应答」话术超过 {_REPLY_SCRIPT_MAX_LENGTH} 字，不支持自动发送；"
                "请先在职位管理里缩短")
        exchange = args.get("exchange") or "both"
        target = {k: v for k, v in record["boss_target"].items() if k != "card"}
        args = {"followup": {**target, "resume_id": rid},
                "message": content, "exchange": exchange}
        # 调用绑定设备已验签插件的清单摘要（与招呼跟进的交换申请同一做法，设计 §6.4）。
        # 显式调用 LocalToolProxyTool 实现：MRO 上的 BossInboundToolBase._dispatch_and_wait
        # 是 scan/read 的模型入参解析，不接受 plugin_manifest_digest。
        return await LocalToolProxyTool._dispatch_and_wait(
            self, tenant_id, user_id, session_id, device, args, progress_queue,
            plugin_manifest_digest=plugin_manifest_digest)


# ============== 弹层自愈原语（2026-08-31，仅供云端自愈编排内部调用，不进 SUBAGENT 白名单） ==============


class BossOverlayInspectTool(LocalToolProxyTool):
    """导出主文档文本节点清单（只读）：弹层识别原料，是否弹层/点哪个的判断在云端做。"""

    name = "boss_overlay_inspect"
    display_name = "BOSS 导出弹层候选"
    description = (
        "采集用户本机 BOSS 直聘页面主文档全部文本节点（text/坐标/class），供上层判断是否存在"
        "遮挡弹层并定位关闭控件。纯只读单次快照，不点击不输入。仅供弹层自愈编排内部调用"
    )
    heal_eligible = False  # overlay 原语自身失败不再递归自愈

    class InputModel(BaseModel):
        request_id: Optional[str] = None
        visual_context: Optional[Dict[str, Any]] = None
        retrieve_only: Optional[bool] = None
        observation_mode: Optional[Literal["page", "window"]] = None


class BossOverlayDismissInput(BaseModel):
    text: Optional[str] = Field(
        None, min_length=1, max_length=20,
        description="关闭控件的精确文本（必须在关闭语义白名单内，与页面文本 trim 全等）",
    )
    recovery_ref: Optional[str] = None


class BossOverlayDismissTool(LocalToolProxyTool):
    """按白名单关闭文案点击弹层关闭控件并校验消失（页面内 UI 状态变化，无外部业务副作用）。"""

    name = "boss_overlay_dismiss"
    display_name = "BOSS 关闭弹层"
    description = (
        "点击关闭当前页面最上层的弹窗/引导弹层：按传入的关闭控件文本定位并真实鼠标点击，"
        "点击后校验弹层消失。仅接受关闭语义白名单文案（关闭/知道了/以后再说/取消/跳过/× 等，"
        "非白名单直接拒绝），绝不点击领取/开通类按钮。仅供弹层自愈编排内部调用"
    )
    heal_eligible = False

    InputModel = BossOverlayDismissInput





class WeixinChatLatestTool(LocalToolProxyTool):
    name = catalog.WEIXIN_CHAT_LATEST
    display_name = "同步微信会话最新消息"
    description = (
        "在选定设备的 Windows 微信中，按完整名称同步当前已打开的单聊或群聊。"
        "本机保存聊天正文，只返回同步状态、扫描页数和新增条数。"
    )
    category = "weixin"
    provider_key = "weixin"
    invocation_provider_key = "weixin"
    heal_eligible = False
    unsupported_provider_message = "选定设备尚未声明微信最新消息同步。请更新本机微信插件"

    class InputModel(BaseModel, extra="forbid"):
        target_name: str = Field(min_length=1, max_length=128, description="当前已打开的微信会话全名")

        @field_validator("target_name")
        @classmethod
        def valid_name(cls, value: str) -> str:
            if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
                raise ValueError("微信会话名称无效")
            return value

    async def _find_ready_device(self, tenant_id, user_id):
        device, error = await super()._find_ready_device(tenant_id, user_id)
        if not device:
            return None, error
        declared = catalog.declared_tools_for_device(device.get("capabilities_json")) or {}
        if self.name not in declared.get(self.provider_key, []):
            return None, self.unsupported_provider_message
        return device, None


LOCAL_PROXY_TOOL_CLASSES = (
    BossFilterTool,
    BossClearFilterTool,
    BossFilterOptionsTool,
    BossGotoTool,
    BossGreetTool,
    BossLookupCandidatesTool,
    BossGreetSelectedTool,
    BossAcceptResumeTool,
    BossRejectCurrentTool,
    BossInterviewDemoTool,
    BossInterviewNotifyTool,
    BossListJobsTool,
    BossSelectJobTool,
    BossJobsListTool,
    BossResumeDetailTool,
    BossResumeBatchTool,
    BossResumeNextTool,
    BossOpenDetailTool,
    BossGreetDetailTool,
    BossCloseDetailTool,
    BossSendToTool,
    BossSendCurrentTool,
    BossReadChatTool,
    BossOpenChatTool,
    BossInboundScanTool,
    BossInboundReadTool,
    BossInboundReplyTool,
    BossOverlayInspectTool,
    BossOverlayDismissTool,
    WeixinChatLatestTool,
)

LOCAL_PROXY_TOOL_NAMES = frozenset(cls.name for cls in LOCAL_PROXY_TOOL_CLASSES)
