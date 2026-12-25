"""wechat_rpa 渠道每日总结（简版，2026-12-25，参考企微 wecom_conversation 每日总结）。

与企微版的差异（设计决策见 docs/ideas.md 对应条目）：
- 企微版数据在客户机、必须经本地 CLI 实时读取，因此走 scheduled_tasks 用户级
  计划 + Runner 业务工作流 + checkpoint 执行事实的重架构；本渠道消息双向全量
  已落 channel_messages（含 assistant 回复行），数据来源为库内查询，简版采用
  渠道级 APScheduler 定时任务（复用 alerts 的 job_wechat_rpa_alerts 先例）。
- 粒度：每个监控群/会话一份日报（用户裁决 2026-12-25），存
  bs_wechat_rpa_daily_summaries（对齐企微 bs_wecom_daily_summaries 命名先例），
  唯一键 (tenant_id, bind_id, target_id, business_date)，UPSERT 幂等可重跑。
- 投递：仅租户管理员通知（用户裁决），新增事件 wechat_rpa.daily_summary 走
  notification_rules/notification_targets 成熟链路（复用 binding_alert 单规则
  先例，预置规则经 repository._ensure_preset_rules_in_tx 惰性补插，租户需自行
  配置外发目标）。不推回微信群（proactive 出站为 Phase 2 预留，简版不启用）。
- 「对话记录」子功能无需开发：企微的旁路归档（bs_wecom_messages）源于客户机
  数据不可直查；本渠道 channel_messages 即全量记录，后续工作台页面直接读它。

计费（billing_audit.md §3.5 条件 A）：非 Runner 主循环的后台 LLM 调用，逐次
record_background_llm_usage（无 SessionRecordService 的调度线程自动降级独立
落库 source_type=wechat_rpa_daily_summary），租户/用户归属显式传入
（tenant_id + account_wxid，与判定计费 pipeline.record_trigger_billing 同口径）。

时间口径：business_date 为北京时间自然日（昨日）；channel_messages.created_at
为服务器本地时间（部署时区北京），按 naive 界值查询。

LLM 调用走 chat_no_thinking + private_provider_call（复用 local_tools/
weixin_summary.py 微信群聊总结的既有口径），长短两路径参考企微
wecom_business_flow._analyze_conversation：≤12000 字符直接总结；超长按字符
预算分组出中间结论再合成，合成输入有界（单轮归并收敛，仍超限按内容缺口失败
并保留旧状态，绝不无限调用模型）。
"""

import asyncio
import json
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from loguru import logger

from src.core.cache_utils import CacheKeys, redis_client

CHANNEL_TYPE = "wechat_rpa"
BUSINESS_TZ = ZoneInfo("Asia/Shanghai")

# 长短路径预算（对齐企微 wecom_business_flow 常量口径）
DIRECT_SUMMARY_CHAR_LIMIT = 12000
CHUNK_CHAR_LIMIT = 8000
SYNTHESIS_INPUT_CHAR_LIMIT = 24000
PER_ITEM_CAP = SYNTHESIS_INPUT_CHAR_LIMIT // 4

MODEL_TIMEOUT_SEC = 120
# 单群当日消息上限（防异常超大群拖垮整轮：超过即截断并在输入末尾如实说明）
MAX_MESSAGES_PER_GROUP = 2000
# 汇总通知 digest 上限（notification parameters digest 字段 1600）
DIGEST_MAX_CHARS = 1500

SUMMARY_ERROR_OVERSIZE = "WECHAT_RPA_SUMMARY_OVERSIZE"
SUMMARY_ERROR_MODEL = "WECHAT_RPA_SUMMARY_MODEL_INVALID"

# 启用态绑定（同 alerts.ENABLED_STATUSES 口径：draft 未连接不总结）
ENABLED_STATUSES = (None, "", "active", "enabled", "verified", "pending")

SUMMARY_SYSTEM_TEMPLATE = """你是微信会话日报分析引擎，负责把一个会话当日聊天记录整理为简洁、可读的日报。只依据给出的消息，不得编造。

输出必须是合法 JSON（UTF-8，不带其它文字），结构：
{
  "overview": ["一件独立事情的概览，不带序号"],
  "pending_human": [{"detail": "需本账号或团队跟进的下一步", "evidence": [3, 7]}],
  "anomalies": [{"detail": "已发生且需关注的异常", "evidence": [3]}],
  "notes": "确实影响理解的读取缺口（无则省略）"
}
判定纪律：
- 根据当日实际消息判断内容，不按会话名称预设主题。overview 按时间顺序列出独立事情，每件一项、一项一句；同一人连续咨询并推进的同一件事合并为一项，不拆成分类统计，也不固定项数。只有寒暄、普通系统通知等无实质内容时，overview 为 ["当日无实质内容"]，其余列表为空；
- overview 只交代主要事情及进展；pending_human 只写本账号或团队确需继续处理的具体下一步，不重复概览经过，不把群友之间尚未回复的交流自动变成待办；
- anomalies 只收录消息中已发生且需关注的问题，不写泛泛风险、商机、正常操作或无关的系统通知；没有异常则为空列表；
- 只描述本会话中可见的事实，不推断会话外、私聊或外部系统的状态；不为凑内容追加通用建议或说明；
- evidence 填输入中该条消息标注的序号，必须是 JSON 整数，不要写成带引号的字符串；没有消息依据的条目不要写；
- 附件/媒体仅以占位说明出现时只依据文本，不得假装已看过图片/文件内容。"""

CHUNK_SYSTEM_TEMPLATE = """你是微信会话日报的分组分析引擎。对一组当日消息提取紧凑的中间结论，供最终日报合成使用。按实际内容合并同一件事，只保留实质进展、明确待跟进事项和已发生异常；不要分类计数、重复叙述或推断会话外状态。只依据给出的消息，不编造。输出 JSON：
{"digest": "每件独立事情一句话", "items": [{"kind": "event|pending|anomaly", "detail": "...", "evidence": [整数序号]}]}"""


def _day_window(business_date: str) -> Tuple[datetime, datetime]:
    """北京时间自然日 -> naive 界值（channel_messages.created_at 无时区）。"""
    day = datetime.strptime(business_date, "%Y-%m-%d").date()
    start = datetime(day.year, day.month, day.day)
    return start, start + timedelta(days=1)


def default_business_date() -> str:
    """默认总结「昨天」（北京时间）。"""
    return (datetime.now(BUSINESS_TZ) - timedelta(days=1)).strftime("%Y-%m-%d")


def acquire_run_lock(business_date: str, ttl_sec: int = 4 * 3600) -> bool:
    """整轮互斥锁：定时触发与未来手动重跑并发时只执行一轮（未占到即跳过）。"""
    try:
        key = redis_client.make_key(CacheKeys.WECHAT_RPA_DAILY_SUMMARY, business_date)
        return bool(redis_client.set_nx(key, int(time.time()), ex=ttl_sec))
    except Exception:
        # Redis 异常放行（APScheduler max_instances=1 已挡同容器并发）
        return True


def list_active_binds() -> List[Dict[str, Any]]:
    """启用态绑定清单（同 alerts 扫描口径；draft/disabled/deleted 排除）。"""
    from src.saas.db.channel_config_db import ChannelConfigDB

    binds = ChannelConfigDB.list_by_channel_type(CHANNEL_TYPE)
    rows = []
    for bind in binds:
        status = bind.get("status")
        if status in ("disabled", "deleted") or status not in ENABLED_STATUSES:
            continue
        config = bind.get("config") or {}
        if not isinstance(config, dict):
            continue
        rows.append({
            "bind_id": bind.get("config_id") or "",
            "tenant_id": bind.get("tenant_id") or "",
            "account_wxid": config.get("account_wxid") or "",
            "monitored_targets": config.get("monitored_targets") or [],
        })
    return [b for b in rows if b["bind_id"] and b["tenant_id"]]


def fetch_day_messages(tenant_id: str, bind_id: str,
                       start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """绑定当日双向消息（user + assistant；recalled/suppressed/failed 行排除）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor(cursor_factory=None)  # RealDictCursor（database.py 默认）
        cursor.execute(
            """SELECT role, content, metadata, created_at
               FROM channel_messages
               WHERE tenant_id = %s
                 AND created_at >= %s AND created_at < %s
                 AND metadata->>'bind_id' = %s
                 AND is_recalled IS NOT TRUE
                 AND (status IS NULL OR status NOT IN ('suppressed', 'failed'))
               ORDER BY created_at ASC""",
            (tenant_id, start, end, bind_id))
        rows = cursor.fetchall()
    return [
        {
            "role": row.get("role") or "user",
            "content": row.get("content") or "",
            "metadata": row.get("metadata") or {},
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


def group_by_target(messages: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按 chat_id 分组（组内保持时间升序）。metadata 缺 chat_id 的行丢弃。"""
    groups: Dict[str, Dict[str, Any]] = {}
    for msg in messages:
        meta = msg["metadata"] if isinstance(msg["metadata"], dict) else {}
        chat_id = (meta.get("chat_id") or "").strip()
        if not chat_id:
            continue
        group = groups.setdefault(chat_id, {
            "chat_id": chat_id,
            "chat_type": meta.get("chat_type") or ("group" if chat_id.endswith("@chatroom") else "direct"),
            "chat_name": meta.get("chat_name") or "",
            "messages": [],
        })
        if not group["chat_name"] and meta.get("chat_name"):
            group["chat_name"] = meta["chat_name"]
        group["messages"].append(msg)
    return groups


def filter_configured_targets(bind_targets: List[Any],
                              groups: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """只保留绑定 monitored_targets 内的会话（chat_id 精确匹配，或仅配名的
    目标按当日消息里的 chat_name 兜底匹配——同 connector/ingest.target_matches
    口径）。未配置 monitored_targets 的绑定视为无监控范围，跳过（不总结全量）。"""
    id_set, name_set = set(), set()
    for item in bind_targets or []:
        if not isinstance(item, dict):
            continue
        cfg_id = (item.get("chat_id") or "").strip()
        cfg_name = (item.get("chat_name") or "").strip()
        if cfg_id:
            id_set.add(cfg_id)
        elif cfg_name:
            name_set.add(cfg_name)
    if not id_set and not name_set:
        return {}
    return {
        chat_id: group for chat_id, group in groups.items()
        if chat_id in id_set
        or (group["chat_name"] and group["chat_name"] in name_set)
    }


def _render_line(index: int, msg: Dict[str, Any]) -> str:
    """单条消息 -> 模型输入行：[序号][HH:MM] 发送者: 正文。"""
    meta = msg["metadata"] if isinstance(msg["metadata"], dict) else {}
    created = msg.get("created_at")
    time_text = created.strftime("%H:%M") if created is not None else "--:--"
    if msg["role"] == "assistant":
        who = "本人"
    else:
        who = meta.get("sender_name") or meta.get("sender_wxid") or "群成员"
    body = (msg.get("content") or "").strip()
    if not body:
        body = "[非文本消息，仅占位]"
    return "[{}][{}] {}: {}".format(index, time_text, who, body)


def build_summary_input(chat_name: str, business_date: str,
                        messages: List[Dict[str, Any]]) -> str:
    """模型输入：会话名 + 日期 + 带序号当日消息（超上限截断并如实标注）。"""
    truncated = False
    if len(messages) > MAX_MESSAGES_PER_GROUP:
        messages = messages[-MAX_MESSAGES_PER_GROUP:]
        truncated = True
    lines = ["会话：{}".format(chat_name or "未知会话"),
             "业务日期：{}（时区 Asia/Shanghai）".format(business_date),
             "以下为当日消息（方括号首数为证据序号）："]
    lines.extend(_render_line(i + 1, m) for i, m in enumerate(messages))
    if truncated:
        lines.append("读取说明：当日消息超过 {} 条，仅保留最近 {} 条。".format(
            MAX_MESSAGES_PER_GROUP, MAX_MESSAGES_PER_GROUP))
    return "\n".join(lines)


def _split_chunks(messages: List[Dict[str, Any]]) -> List[List[str]]:
    """按字符预算分组，返回各组预渲染行（序号全局唯一，跨组连续）。"""
    chunks: List[List[str]] = []
    current: List[str] = []
    used = 0
    for i, msg in enumerate(messages):
        line = _render_line(i + 1, msg)
        if current and used + len(line) > CHUNK_CHAR_LIMIT:
            chunks.append(current)
            current, used = [], 0
        current.append(line)
        used += len(line)
    if current:
        chunks.append(current)
    return chunks


def _chunk_input(chat_name: str, business_date: str, chunk: List[str],
                 part: int, total: int) -> str:
    lines = ["会话：{}".format(chat_name or "未知会话"),
             "业务日期：{}（时区 Asia/Shanghai）".format(business_date),
             "以下为当日消息第 {}/{} 组（方括号首数为证据序号，仅分析本组）：".format(part, total)]
    lines.extend(chunk)
    return "\n".join(lines)


async def _model_call(system_prompt: str, user_input: str,
                      usage_acc: List[Dict[str, Any]]) -> str:
    """单次模型调用（chat_no_thinking + private_provider_call，同
    local_tools/weixin_summary.summarize 口径）；usage/model 累加进 usage_acc
    供调用方整批计费。返回 content 或抛异常。"""
    from src.llm.gateway import LLMGateway
    from src.llm.llm_call_logger import private_provider_call

    gateway = LLMGateway(use_failover=False)
    with private_provider_call():
        result = await asyncio.wait_for(gateway.chat_no_thinking(
            messages=[{"role": "system", "content": system_prompt},
                      {"role": "user", "content": user_input}],
            temperature=0.2,
        ), timeout=MODEL_TIMEOUT_SEC)
    usage_acc.append({"usage": result.get("usage"),
                      "model": result.get("model") or gateway.get_model_name()})
    content = result.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError(SUMMARY_ERROR_MODEL)
    return content.strip()


def bill_usage_calls(tenant_id: str, user_id: str,
                     usage_acc: List[Dict[str, Any]]) -> None:
    """整批 usage 落账（billing_audit §4.1 条件 A：逐笔显式计费，调度线程
    无 SessionRecordService 自动降级独立落库）。"""
    from src.services.session_record import record_background_llm_usage
    from src.wechat_mp.summarize import extract_usage

    for item in usage_acc:
        record_background_llm_usage(
            extract_usage(item.get("usage")),
            tenant_id=tenant_id,
            user_id=str(user_id or ""),
            source="wechat_rpa_daily_summary",
            user_message="微信渠道每日总结",
            model=item.get("model"),
        )


def _parse_summary_json(content: str) -> Dict[str, Any]:
    """解析日报模型输出 JSON（容忍 Markdown 围栏，同企微 D11 修复口径）。"""
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(SUMMARY_ERROR_MODEL)
    overview = data.get("overview")
    if not isinstance(overview, list):
        raise ValueError(SUMMARY_ERROR_MODEL)
    return {
        "overview": [str(item) for item in overview],
        "pending_human": data.get("pending_human") if isinstance(data.get("pending_human"), list) else [],
        "anomalies": data.get("anomalies") if isinstance(data.get("anomalies"), list) else [],
        "notes": data.get("notes") if isinstance(data.get("notes"), str) else "",
    }


def _parse_chunk_json(content: str) -> Dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(SUMMARY_ERROR_MODEL)
    items = data.get("items") if isinstance(data.get("items"), list) else []
    return {"digest": str(data.get("digest") or ""), "items": items}


async def analyze_group(chat_name: str, business_date: str,
                        messages: List[Dict[str, Any]],
                        usage_acc: List[Dict[str, Any]]) -> Dict[str, Any]:
    """单群日报分析：短内容直接总结；超长分组 -> 有界合成（参考企微
    _analyze_conversation，简化为单轮归并收敛）。"""
    if not messages:
        return {"summary": {"overview": ["当日无消息"], "pending_human": [],
                            "anomalies": [], "notes": ""},
                "message_count": 0}
    direct_input = build_summary_input(chat_name, business_date, messages)
    if len(direct_input) <= DIRECT_SUMMARY_CHAR_LIMIT:
        content = await _model_call(SUMMARY_SYSTEM_TEMPLATE, direct_input, usage_acc)
        return {"summary": _parse_summary_json(content),
                "message_count": len(messages)}

    # 分组中间结论
    chunks = _split_chunks(messages)
    digests: List[str] = []
    for part, chunk in enumerate(chunks, start=1):
        content = await _model_call(CHUNK_SYSTEM_TEMPLATE,
                                    _chunk_input(chat_name, business_date, chunk,
                                                 part, len(chunks)), usage_acc)
        digests.append(json.dumps(_parse_chunk_json(content), ensure_ascii=False))
    # 单条中间结论超 per-item 预算先压缩一次，仍超即内容缺口失败（不无限归并）
    for i, digest in enumerate(digests):
        if len(digest) <= PER_ITEM_CAP:
            continue
        content = await _model_call(CHUNK_SYSTEM_TEMPLATE,
                                    "以下中间结论超出单组预算（{} 字符），请压缩为同结构 JSON"
                                    "（保留关键事实，丢弃冗余引述），总长不超过预算：\n{}".format(
                                        PER_ITEM_CAP, digest), usage_acc)
        compressed = json.dumps(_parse_chunk_json(content), ensure_ascii=False)
        if len(compressed) > PER_ITEM_CAP:
            raise ValueError(SUMMARY_ERROR_OVERSIZE)
        digests[i] = compressed
    header = ("会话：{}\n业务日期：{}（时区 Asia/Shanghai）\n当日消息总数：{}\n\n"
              "以下是按时间分组的中间结论：\n").format(chat_name or "未知会话", business_date,
                                                    len(messages))
    # 归并收敛：单轮合并到预算内；一轮后仍超限按内容缺口失败（保留旧状态）
    rounds = 0
    while len(header) + sum(len(d) for d in digests) > SYNTHESIS_INPUT_CHAR_LIMIT:
        rounds += 1
        if rounds > 1:
            raise ValueError(SUMMARY_ERROR_OVERSIZE)
        merged: List[List[str]] = []
        current: List[str] = []
        used = 0
        for digest in digests:
            if current and used + len(digest) > PER_ITEM_CAP * 2:
                merged.append(current)
                current, used = [], 0
            current.append(digest)
            used += len(digest)
        if current:
            merged.append(current)
        if len(merged) >= len(digests):
            raise ValueError(SUMMARY_ERROR_OVERSIZE)
        new_digests = []
        for group in merged:
            content = await _model_call(CHUNK_SYSTEM_TEMPLATE,
                                        "以下同会话中间结论需要合并压缩为一份同结构 JSON"
                                        "（保留关键事实），总长不超过 {} 字符：\n{}".format(
                                            PER_ITEM_CAP, "\n---\n".join(group)), usage_acc)
            merged_digest = json.dumps(_parse_chunk_json(content), ensure_ascii=False)
            if len(merged_digest) > PER_ITEM_CAP:
                raise ValueError(SUMMARY_ERROR_OVERSIZE)
            new_digests.append(merged_digest)
        digests = new_digests
    synthesis = header + "\n---\n".join(digests) + \
        "\n\n请合成该会话本日的最终结构化日报（沿用输出 JSON 结构；最终日报的 " \
        "evidence 填空数组——中间结论序号已不能对应原始消息，缺口写入 notes）。"
    content = await _model_call(SUMMARY_SYSTEM_TEMPLATE, synthesis, usage_acc)
    return {"summary": _parse_summary_json(content),
            "message_count": len(messages)}


def save_daily_summary(tenant_id: str, bind_id: str, group: Dict[str, Any],
                       business_date: str, analysis: Optional[Dict[str, Any]],
                       status: str = "generated", error_code: Optional[str] = None,
                       model: Optional[str] = None,
                       account_wxid: str = "") -> None:
    """UPSERT 单群日报（幂等可重跑：唯一键覆盖写）。analysis 为 None 时仅记失败态。"""
    from src.db.database import get_db_connection

    target_id = "{}:{}".format(group.get("chat_type") or "group", group["chat_id"])
    summary_json = json.dumps(analysis["summary"], ensure_ascii=False) if analysis else None
    message_count = (analysis or {}).get("message_count") or len(group.get("messages") or [])
    with get_db_connection() as conn:
        cursor = conn.cursor(cursor_factory=None)
        cursor.execute(
            """INSERT INTO bs_wechat_rpa_daily_summaries
               (tenant_id, bind_id, target_id, chat_id, chat_name, chat_type,
                business_date, summary, message_count, status, error_code,
                model, account_wxid, user_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (tenant_id, bind_id, target_id, business_date) DO UPDATE SET
                 chat_name = EXCLUDED.chat_name,
                 summary = EXCLUDED.summary,
                 message_count = EXCLUDED.message_count,
                 status = EXCLUDED.status,
                 error_code = EXCLUDED.error_code,
                 model = EXCLUDED.model,
                 updated_at = CURRENT_TIMESTAMP""",
            (tenant_id, bind_id, target_id, group["chat_id"],
             (group.get("chat_name") or "")[:256], group.get("chat_type") or "group",
             business_date, summary_json, message_count, status, error_code,
             model, account_wxid[:128], account_wxid[:128]))
        conn.commit()


def build_digest(items: List[Dict[str, Any]]) -> str:
    """通知正文附加摘要：每群一行「群名：第一条概览」，总量截断。"""
    lines = []
    for item in items:
        overview = item.get("overview") or []
        first = str(overview[0]).strip() if overview else ""
        name = item.get("chat_name") or item.get("chat_id") or "未知会话"
        lines.append("「{}」{}".format(name, first or "当日无实质内容"))
    text = "\n".join(lines)
    if len(text) > DIGEST_MAX_CHARS:
        text = text[:DIGEST_MAX_CHARS] + "…"
    return text


async def run_daily_summary(business_date: Optional[str] = None) -> Dict[str, Any]:
    """整轮入口：逐启用绑定 -> 逐监控群 -> 分析 -> 计费落表 -> 租户聚合通知。

    单群失败不中断（记 failed 行继续）；单绑定查询失败记录日志继续；整轮结束
    按租户聚合发布 wechat_rpa.daily_summary 通知（generated=0 且 failed=0 的
    租户不通知）。"""
    from src.notifications.wechat_rpa_producer import publish_daily_summary

    business_date = business_date or default_business_date()
    started = time.time()
    binds = list_active_binds()
    logger.debug("微信渠道每日总结开始 date={} binds={}", business_date, len(binds))
    if not binds:
        return {"business_date": business_date, "binds": 0,
                "generated": 0, "failed": 0, "notified": 0}

    start, end = _day_window(business_date)
    tenant_stats: Dict[str, Dict[str, Any]] = {}
    for bind in binds:
        tenant_id, bind_id = bind["tenant_id"], bind["bind_id"]
        try:
            messages = await asyncio.to_thread(
                fetch_day_messages, tenant_id, bind_id, start, end)
        except Exception:
            logger.opt(exception=True).error(
                "微信渠道每日总结读取消息失败 bind={}", bind_id)
            continue
        groups = group_by_target(messages)
        targets = filter_configured_targets(bind["monitored_targets"], groups)
        stats = tenant_stats.setdefault(
            tenant_id, {"generated": 0, "failed": 0, "items": []})
        for chat_id, group in targets.items():
            usage_acc: List[Dict[str, Any]] = []
            try:
                analysis = await analyze_group(group.get("chat_name") or chat_id,
                                               business_date, group["messages"],
                                               usage_acc)
                await asyncio.to_thread(
                    bill_usage_calls, tenant_id, bind["account_wxid"], usage_acc)
                await asyncio.to_thread(
                    save_daily_summary, tenant_id, bind_id, group, business_date,
                    analysis, model=usage_acc[-1]["model"] if usage_acc else None,
                    account_wxid=bind["account_wxid"])
                stats["generated"] += 1
                stats["items"].append({
                    "chat_id": chat_id, "chat_name": group.get("chat_name") or "",
                    "overview": analysis["summary"].get("overview") or [],
                })
            except Exception as error:
                # 单群失败不中断整轮：usage 已产生的部分照常计费，落 failed 行
                # （错误码：预算/解析类 ValueError 用其值，其余落库后置空）
                logger.opt(exception=True).error(
                    "微信渠道每日总结单群分析失败 bind={} chat={}", bind_id, chat_id)
                try:
                    if usage_acc:
                        await asyncio.to_thread(
                            bill_usage_calls, tenant_id, bind["account_wxid"], usage_acc)
                    code = str(error) if isinstance(error, ValueError) else None
                    await asyncio.to_thread(
                        save_daily_summary, tenant_id, bind_id, group,
                        business_date, None, "failed",
                        error_code=(code or "")[:64] or None, model=None,
                        account_wxid=bind["account_wxid"])
                except Exception:
                    logger.opt(exception=True).error(
                        "微信渠道每日总结失败态落库失败 bind={} chat={}", bind_id, chat_id)
                stats["failed"] += 1

    notified = 0
    for tenant_id, stats in tenant_stats.items():
        if stats["generated"] == 0 and stats["failed"] == 0:
            continue
        ok = await asyncio.to_thread(
            publish_daily_summary, tenant_id, business_date,
            generated=stats["generated"], failed=stats["failed"],
            digest=build_digest(stats["items"]))
        if ok:
            notified += 1
    elapsed = int((time.time() - started) * 1000)
    total_generated = sum(s["generated"] for s in tenant_stats.values())
    total_failed = sum(s["failed"] for s in tenant_stats.values())
    logger.info("微信渠道每日总结完成 date={} binds={} 生成={} 失败={} 通知={} 耗时={}ms",
                business_date, len(binds), total_generated, total_failed,
                notified, elapsed)
    return {"business_date": business_date, "binds": len(binds),
            "generated": total_generated, "failed": total_failed,
            "notified": notified, "elapsed_ms": elapsed}
