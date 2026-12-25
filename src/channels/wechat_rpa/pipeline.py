"""wechat_rpa 后台管线：触发判定 → 同群合并 → 委托数字员工 → 出站队列。

设计依据 docs/design/weixin/wechat-rpa-channel-design.md §5.4/§6：
- 入站同步收口后（API 层已落库），判定与回答全部在后台任务
- 触发判定三模式（mention_only / mention_or_business / all），判定 LLM 独立落账
  source_type='wechat_rpa_trigger'（2026-12-22 裁决单独计费）
- 同群 30s 合并窗口：窗口占坑 SETNX，到期统一判定（窗口内多条合并一次 LLM 调用）
- 判定结果（triggered + reason）落 channel_messages metadata；不触发
  0 积分审计记录落 chat_records（source_type='wechat_rpa_audit'）
- 回答走既有渠道调用链（ChannelRunnerAgent + SessionRecordManager，source_type='wechat_rpa'），
  回复直接进出站队列
- 「低置信/敏感词人工草稿」闸门已按产品裁决移除（2026-12-24）：哪些问题如何回答
  由智能体提示词与知识库承担，渠道层不再二次判定
"""

import asyncio
import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional

from loguru import logger

from src.core.cache_utils import CacheKeys, redis_client
from src.db.database import get_db_connection
from src.models.message import ChannelType

# ---- 常量（设计 §6.4/§8.1）----
MERGE_WINDOW_SEC = 30          # 刷屏合并窗口（实验验证值）
MERGE_SETNX_TTL = MERGE_WINDOW_SEC + 5
REPLY_EXPIRE_SEC = 600         # 出站回复过期放弃（10 分钟后不再发送）
TRIGGER_MODES = ("mention_only", "mention_or_business", "all")
U2005 = "\u2005"

TRIGGER_PROMPT = """你是微信群消息触发判定器。判断这条用户消息是否是值得商家数字员工回复的「业务咨询/产品问题」。
业务咨询示例：询问价格、规格、库存、售后、使用方法、购买流程等。
不是业务咨询：纯寒暄、表情、刷屏重复、与商品/服务无关的闲聊。
消息内容：
{messages}
只输出 JSON：{{"triggered": true/false, "reason": "一句话理由"}}"""


def verify_connector_token(config: Dict[str, Any], token: str) -> bool:
    """连接器 token 校验（设计 §4.1）：sha256 哈希比对，明文不落库。"""
    import hashlib
    stored = (config or {}).get("connector_token_hash") or ""
    if not stored or not token:
        return False
    prefix = "sha256:"
    if stored.startswith(prefix):
        return hashlib.sha256(token.encode()).hexdigest() == stored[len(prefix):]
    return False


def strip_own_mention(text: str, account_name: str) -> str:
    """剥离消息开头的机器人自身 @提及（微信群原生形态：@昵称 + U+2005/空格分隔）。

    背景：@ 直答路径若把 "@小团长 你好" 原样传给 LLM，回复会模仿开头回显 @机器人，
    导致 render_reply 判定 "以 @ 开头" 跳过补 @提问者 前缀（2026-12-24 真机事故）。
    """
    text = (text or "").strip()
    if not account_name or not text.startswith("@" + account_name):
        return text
    rest = text[len(account_name) + 1:]
    return rest.lstrip(" \t" + U2005).strip()


def strip_reply_mention_echo(reply_text: str, account_name: str, sender_name: str) -> str:
    """剥离回复开头的 @提及 回显（机器人自身名或提问者名），便于统一补 @提问者 前缀。"""
    text = (reply_text or "").strip()
    for name in (account_name, sender_name):
        if name and text.startswith("@" + name):
            return strip_own_mention(text, name)
    return text


def strip_leading_mention(text: str) -> str:
    """剥离回复开头的 @提及 token（@名 + U+2005/空格 分隔），不论 @的是谁。

    F1（2026-12-24 真机）：LLM 模仿上下文回复了历史提问者（@夜未央），render_reply
    旧口径「@ 开头跳过补前缀」导致本次提问者收不到指向自己的回复。渠道纪律：群聊
    回复统一指向 @本次提问者，LLM 回显任何成员的 @ 都剥掉。
    保守边界：@ 后无分隔符（U+2005/空格）的形态不剥（如 @xxx正文 连写，区分不了
    提及与正文，误剥会吃掉正文）；有意 @所有人 的场景会被本口径覆盖为 @提问者
    （渠道回复统一指向提问者，属预期行为）。
    """
    text = (text or "").lstrip()
    if not text.startswith("@"):
        return text
    rest = text[1:]
    for i, ch in enumerate(rest):
        if ch in (" ", "\t") or ch == U2005:
            stripped = rest[i:].lstrip(" \t" + U2005)
            return stripped if stripped else text
    return text


def render_reply(reply_text: str, sender_name: str, chat_type: str) -> str:
    """回复渲染（设计 §6.2）：群聊 @提问者（U+2005 文字 @），平台端完成后下发。

    F1 口径（2026-12-24）：统一剥掉 LLM 回显的开头 @提及（@机器人/@提问者/@任意
    历史成员），再补 @本次提问者——@ 开头不再跳过补前缀。
    """
    text = strip_leading_mention(reply_text or "")
    if text.startswith("@"):
        # 剥不掉的 @ 形态（@后无分隔符，保守不剥）——沿用旧口径原样返回，不补前缀
        return text
    if chat_type == "group" and sender_name:
        return "@%s%s%s" % (sender_name, U2005, text)
    return text


def resolve_chat_id(target_id: str) -> tuple:
    """target_id 'group:123@chatroom' -> (chat_type, chat_id)；兼容缺 target_type 前缀。"""
    if ":" in target_id:
        chat_type, chat_id = target_id.split(":", 1)
        return chat_type, chat_id
    return ("group" if target_id.endswith("@chatroom") else "direct"), target_id


def coarse_filter(msg: Dict[str, Any], account_wxid: str,
                  account_name: str = "") -> Optional[str]:
    """零成本粗筛（设计 §6.4）：命中返回跳过原因，通过返回 None。

    self_message 判定：DB sender_wxid 是裸 wxid（wxid_xxx），配置 account_wxid
    取自 xwechat_files 目录名带实例后缀（wxid_xxx_b255）——裸 wxid 是目录名前缀，
    两者都要比对；再以账号昵称兜底（lan-72 实测机器人回复被读回后 wxid 两形
    态不一致，漏判导致回复自环）。
    """
    sender_wxid = msg.get("sender_wxid") or ""
    if account_wxid and sender_wxid and (
            sender_wxid == account_wxid
            or account_wxid.startswith(sender_wxid + "_")):
        return "self_message"
    if account_name and (msg.get("sender_name") or "") == account_name:
        return "self_message"
    text = (msg.get("text") or "").strip()
    if not text:
        return "empty_text"
    # 短文本且全部为表情符号区段（U+1F000+）→ 纯表情
    if len(text) <= 6 and all(ord(c) >= 0x1F000 for c in text):
        return "emoji_only"
    return None


def mode_triggered(mode: str, at_self: bool, chat_type: str) -> Optional[tuple]:
    """按 trigger_mode 短路判定。返回 (triggered, reason) 或 None（需 LLM 判定）。"""
    if mode not in TRIGGER_MODES:
        mode = "mention_or_business"
    if mode == "all":
        return (True, "mode_all")
    if mode == "mention_only":
        return (at_self, "at_self" if at_self else "not_at_self")
    # mention_or_business：单聊默认全部回复（设计 §6.1）
    if chat_type == "direct":
        return (True, "direct_chat")
    if at_self:
        return (True, "at_self")
    return None  # 群聊非 @ → LLM 判定


# ---- 落库辅助 ----

def update_messages_metadata(msg_ids: List[str], patch: Dict[str, Any]) -> None:
    """判定结果合并进 channel_messages.metadata（审计「为什么回了/没回」）。"""
    if not msg_ids:
        return
    placeholders = ",".join(["%s"] * len(msg_ids))
    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            for mid in msg_ids:
                cur.execute(
                    "SELECT metadata FROM channel_messages WHERE message_id = %s", (mid,))
                row = cur.fetchone()
                meta = (row["metadata"] if row else None) if isinstance(row, dict) else (row[0] if row else None)
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except (ValueError, TypeError):
                        meta = None
                merged = dict(meta) if isinstance(meta, dict) else {}
                merged.update(patch)
                cur.execute(
                    "UPDATE channel_messages SET metadata = %s WHERE message_id = %s",
                    (json.dumps(merged, ensure_ascii=False), mid))
            conn.commit()
    except Exception:
        logger.opt(exception=True).error("wechat_rpa 判定结果落 metadata 失败: %s", msg_ids)


def write_audit_record(session_id: str, tenant_id: str, user_message: str,
                       verdict: str, reason: str) -> None:
    """0 积分审计记录落 chat_records（不触发/转人工，「没回」可审计）。"""
    try:
        from src.db.models import ChatRecordDB
        ChatRecordDB.create(
            session_id=session_id,
            tenant_id=tenant_id,
            user_message="[微信触发判定] %s" % (user_message or "")[:200],
            assistant_message=None,
            source_type="wechat_rpa_audit",
            credit_cost=0.0,
            execution_details={"verdict": verdict, "reason": reason},
            status="completed",
        )
    except Exception:
        logger.opt(exception=True).debug("wechat_rpa 审计记录落库失败 session=%s", session_id)


def enqueue_outbound(bind_id: str, tenant_id: str, target_id: str, chat_type: str,
                     text: str, reply_to_client_msg_id: Optional[str],
                     status: str = "pending") -> Optional[int]:
    """写出站队列（设计 §5.2/§11）。"""
    expire_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + REPLY_EXPIRE_SEC))
    metadata: Dict[str, Any] = {}
    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO wechat_rpa_outbound "
                "(bind_id, tenant_id, target_id, chat_type, kind, reply_to_client_msg_id,"
                " text, status, expire_at, metadata) VALUES (%s,%s,%s,%s,'reply',%s,%s,%s,%s,%s)"
                " RETURNING id",
                (bind_id, tenant_id, target_id, chat_type, reply_to_client_msg_id,
                 text, status, expire_at, json.dumps(metadata, ensure_ascii=False)))
            row = cur.fetchone()
            if not row:
                conn.rollback()
                return None
            outbound_id = row["id"] if isinstance(row, dict) else row[0]
            # outbound_id 语义列 = id（显式落列，连接器 cursor 以此为准）
            cur.execute("UPDATE wechat_rpa_outbound SET outbound_id = %s WHERE id = %s",
                        (outbound_id, outbound_id))
            conn.commit()
            return outbound_id
    except Exception:
        logger.opt(exception=True).error("wechat_rpa 出站队列入队失败 bind=%s", bind_id)
        return None


# ---- 触发判定 ----

async def llm_judge(question_messages: List[Dict[str, Any]], max_attempts: int = 2) -> tuple:
    """LLM 业务判定（flash 级）。返回 (triggered, reason, usage)。

    计费（billing_audit.md §3，2026-12-22 裁决）：判定 LLM 独立落账并计积分，
    source_type='wechat_rpa_trigger'；调用点身份经参数显式传入。
    输出解析失败（parse_failed）重试一次再从严——2026-12-25 真机出现输出顶满
    max_tokens 截断导致 JSON 解析失败、业务提问被静默吞掉（completion_tokens=512）。
    usage 为各次尝试用量之和，落账保证审计完整。
    """
    lines = []
    for m in question_messages:
        lines.append("%s: %s" % (m.get("sender_name") or m.get("sender_wxid") or "?",
                                 (m.get("text") or "")[:500]))
    prompt = TRIGGER_PROMPT.format(messages="\n".join(lines)[:3000])
    from src.llm.gateway import llm_gateway
    usage_total: Dict[str, int] = {}
    triggered, reason = False, "parse_failed"
    for attempt in range(1, max_attempts + 1):
        response = await llm_gateway.chat(
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=512,
        )
        usage = response.get("usage") if isinstance(response, dict) else {}
        for k in ("prompt_tokens", "completion_tokens"):
            if isinstance(usage, dict) and isinstance(usage.get(k), int):
                usage_total[k] = usage_total.get(k, 0) + usage[k]
        content = response.get("content", "") if isinstance(response, dict) else ""
        triggered, reason = _parse_judge_content(content)
        if reason != "parse_failed":
            break
    # 独立落账（专用函数，条件 D；调用方保证 tenant_id/user_id/session_id 可信）
    return triggered, reason, usage_total


def _extract_judge_json(content: str) -> Optional[Dict[str, Any]]:
    """从模型输出提取判定 JSON 对象：剥代码围栏、截取首个 {...} 片段。

    背景（2026-12-25 真机）：模型偶发在 JSON 外附带解释文字或 ```` ```json ```` 围栏，
    严格 json.loads 整串会 parse_failed → 从严不触发，业务提问被静默吞掉。
    """
    text = (content or "").strip()
    if not text:
        return None
    candidates = []
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        candidates.append(fence.group(1))
    i, j = text.find("{"), text.rfind("}")
    if i >= 0 and j > i:
        candidates.append(text[i:j + 1])
    candidates.append(text)
    for cand in candidates:
        try:
            data = json.loads(cand)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and "triggered" in data:
            return data
    return None


def _parse_judge_content(content: str) -> tuple:
    data = _extract_judge_json(content)
    if data is not None:
        return bool(data.get("triggered")), str(data.get("reason", ""))[:100]
    # 截断兜底：completion 顶满 max_tokens 被截断时 JSON 不完整，
    # 正则直接抓 triggered 字段（2026-12-25 真机 parse_failed 实测形态）
    m = re.search(r'"triggered"\s*:\s*(true|false)', content or "", re.I)
    if m:
        rm = re.search(r'"reason"\s*:\s*"([^"]{0,100})', content or "")
        return m.group(1).lower() == "true", (rm.group(1) if rm else "regex_fallback")
    return False, "parse_failed"


def record_trigger_billing(tenant_id: str, user_id: str, session_id: str,
                            usage: Optional[dict], judge_messages: List[dict]) -> None:
    """触发判定 LLM 计积分落账（source_type='wechat_rpa_trigger'）。

    usage 缺失（网关异常/未返回用量）也落 0 费记录，保证判定可审计。
    """
    try:
        from src.db.models import ChatRecordDB
        from src.services.billing import calculate_credit_cost
        prompt_tokens = (usage or {}).get("prompt_tokens", 0)
        completion_tokens = (usage or {}).get("completion_tokens", 0)
        try:
            credit_cost = calculate_credit_cost(
                prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
        except Exception:
            credit_cost = 0.0
        ChatRecordDB.create(
            session_id=session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            user_message="[触发判定] %s" % (" | ".join(
                (m.get("text") or "")[:60] for m in judge_messages[:3]))[:300],
            total_token_count=prompt_tokens + completion_tokens,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            source_type="wechat_rpa_trigger",
            credit_cost=credit_cost,
            status="completed",
        )
    except Exception:
        logger.opt(exception=True).error(
            "wechat_rpa 触发判定计费落库失败 tenant=%s session=%s", tenant_id, session_id)


# ---- 合并窗口与回答 ----

def _merge_key(bind_id: str, session_id: str) -> str:
    return redis_client.make_key(CacheKeys.WECHAT_RPA_MERGE_WINDOW, "%s:%s" % (bind_id, session_id))


def try_acquire_merge_window(bind_id: str, session_id: str) -> bool:
    """同群合并窗口占坑（设计 §6.4）：SETNX TTL 35s；未占到 = 已有判定在途。"""
    return bool(redis_client.set_nx(_merge_key(bind_id, session_id), int(time.time()),
                                    ex=MERGE_SETNX_TTL))


def fetch_window_messages(session_id: str, window_start_ts: float) -> List[Dict[str, Any]]:
    """取合并窗口内落库的本群 user 消息（channel_messages，metadata.client_msg_id 回带）。"""
    start = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(window_start_ts))
    rows: List[Dict[str, Any]] = []
    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT message_id, content, metadata, created_at FROM channel_messages"
                " WHERE session_id = %s AND role = 'user' AND created_at >= %s"
                " ORDER BY created_at ASC LIMIT 50",
                (session_id, start))
            for r in cur.fetchall():
                # DictCursor（dict 行）/ tuple 游标双形态兼容：列名取值优先，禁位置索引
                if isinstance(r, dict):
                    message_id = r.get("message_id")
                    text = r.get("content") or ""
                    meta = r.get("metadata")
                    created_at = r.get("created_at")
                else:  # pragma: no cover - tuple 游标兜底
                    message_id, text, meta, created_at = r[0], r[1], r[2], r[3]
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except (ValueError, TypeError):
                        meta = {}
                rows.append({
                    "message_id": message_id, "text": text,
                    "metadata": meta or {}, "created_at": created_at,
                })
    except Exception:
        logger.opt(exception=True).error("wechat_rpa 合并窗口消息读取失败 session=%s", session_id)
    return rows


def _merge_question(messages: List[Dict[str, Any]], account_name: str = "") -> str:
    """窗口内多条触发消息合并为一次回答的问题文本（发送者前缀拼接）。

    account_name 用于剥离消息文本开头的机器人自身 @提及，防止 LLM 模仿回显。
    """
    lines = []
    for m in messages:
        sender = (m.get("metadata") or {}).get("sender_name") or ""
        text = strip_own_mention(m.get("text") or "", account_name)
        if not text:
            continue
        lines.append("%s: %s" % (sender, text) if sender else text)
    return "\n".join(lines)[:4000]


async def answer_session(bind: Dict[str, Any], session_id: str, tenant_id: str,
                         chat_id: str, chat_type: str, question: str,
                         msg_ids: List[str], source_client_msg_id: Optional[str] = None) -> None:
    """委托数字员工回答 → 置信度分级 → 出站队列（设计 §6 管线下半段）。

    计费：回答链路复用渠道既有通路（SessionRecordManager source_type='wechat_rpa'
    主循环计费 + 工具内统一计费 + RAG embedding 条件累加），本函数不重复计费。
    """
    subagent_id = bind.get("subagent_type") or "main"
    config = bind.get("config") or {}
    bind_id = bind.get("config_id") or ""
    account_wxid = config.get("account_wxid") or ""

    # 积分余额拦截（复用渠道既有通路；不调智能体不计费）
    from src.saas.services.credit_gate import check_tenant_credit_blocked
    blocked = check_tenant_credit_blocked(tenant_id)
    if blocked:
        update_messages_metadata(msg_ids, {"triggered": True, "answer": "credit_blocked"})
        write_audit_record(session_id, tenant_id, question, "credit_blocked", "积分余额不足，暂停回复")
        return

    from src.channels.runner_agent import ChannelRunnerAgent
    from src.services.session_record import SessionRecordManager
    # 群聊会话归属=绑定账号视角（设计 §6）
    session_user_id = account_wxid or chat_id
    agent = ChannelRunnerAgent(
        source=ChannelType.WECHAT_RPA.value,
        session_id=session_id,
        channel_user_id=session_user_id,
        channel_chat_id=chat_id,
        profile_id=subagent_id,
        config_id=bind_id,
        tenant_id=tenant_id,
    )
    record_service = SessionRecordManager.start_record(
        session_id=session_id,
        user_id=session_user_id,
        user_message=question,
        tenant_id=tenant_id,
        source_type=ChannelType.WECHAT_RPA.value,
    )
    # 用户消息已在入站同步路径落库，此处跳过用户消息重复落库（工具/回复照常落）
    record_service.skip_save = True
    reply_text = ""
    try:
        resp = await agent.process_message_sync(user_input=question, session_id=session_id)
        reply_text = str(resp) if resp is not None else ""
    except Exception as e:
        logger.opt(exception=True).error("wechat_rpa 回答失败 bind=%s session=%s: %s",
                                         bind_id, session_id, e)
        update_messages_metadata(msg_ids, {"triggered": True, "answer": "error", "error": str(e)[:200]})
        write_audit_record(session_id, tenant_id, question, "error", "回答执行失败")
        return
    finally:
        SessionRecordManager.end_record()

    reply_text = (reply_text or "").strip()
    if not reply_text:
        update_messages_metadata(msg_ids, {"triggered": True, "answer": "empty"})
        write_audit_record(session_id, tenant_id, question, "empty_reply", "模型未返回内容")
        return

    sender_name = _last_sender_name(msg_ids)
    # 剥离 LLM 可能回显的 @提及（@机器人 / @提问者），统一由 render_reply 补 @提问者
    reply_text = strip_reply_mention_echo(
        reply_text, (config.get("account_name") or ""), sender_name)
    rendered = render_reply(reply_text, sender_name, chat_type)
    target_id = ("group:%s" % chat_id) if chat_type == "group" else ("direct:%s" % chat_id)
    # 风控计数与熔断（设计 §8.1，M4）：熔断/超限期间入站照常落库、只暂停回复，
    # 恢复不补发（suppressed_rate_limit 落库标注）
    from src.channels.wechat_rpa.rate_limit import SUPPRESS_RATE_LIMIT, check_and_count
    limited = check_and_count(bind_id, chat_id)
    if limited:
        enqueue_outbound(bind_id, tenant_id, target_id, chat_type, rendered,
                         source_client_msg_id, status="suppressed")
        update_messages_metadata(msg_ids, {"triggered": True, "answer": "suppressed_rate_limit"})
        write_audit_record(session_id, tenant_id, question, "suppressed",
                           limited.get("detail") or limited.get("reason") or "rate_limit")
        return
    outbound_id = enqueue_outbound(bind_id, tenant_id, target_id, chat_type, rendered,
                                   source_client_msg_id)
    # 助手回复落 channel_messages（幂等键=出站 id 派生）：finalizer 对 wechat_rpa
    # 不走 write_history（与 wecom_kf 同理由，避免入站 user 行双写），下一轮上下文
    # 重建按渠道消息表口径需要 assistant 行在此补齐
    if outbound_id:
        try:
            with get_db_connection() as conn:
                cur = conn.cursor()
                now = time.strftime("%Y-%m-%d %H:%M:%S")
                cur.execute(
                    "INSERT INTO channel_messages"
                    " (message_id, session_id, tenant_id, role, content, message_type,"
                    "  metadata, created_at)"
                    " VALUES (%s, %s, %s, 'assistant', %s, 'text', %s, %s)"
                    " ON CONFLICT (message_id) DO NOTHING",
                    ("msg_out_%s" % outbound_id, session_id, tenant_id, rendered,
                     json.dumps({"bind_id": bind_id, "outbound_id": outbound_id,
                                 "source_client_msg_id": source_client_msg_id},
                                ensure_ascii=False), now))
                cur.execute(
                    "UPDATE channel_sessions SET last_message_at = %s, updated_at = %s"
                    " WHERE session_id = %s", (now, now, session_id))
                conn.commit()
        except Exception:
            logger.opt(exception=True).error(
                "wechat_rpa 回复落 channel_messages 失败 bind=%s outbound=%s",
                bind_id, outbound_id)
    update_messages_metadata(msg_ids, {"triggered": True, "answer": "queued",
                                       "outbound_id": outbound_id})


def _last_sender_name(msg_ids: List[str]) -> str:
    """回复 @ 提问者取最后一条触发消息的发送者（需要时读取 metadata）。"""
    if not msg_ids:
        return ""
    try:
        with get_db_connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT metadata FROM channel_messages WHERE message_id = %s", (msg_ids[-1],))
            row = cur.fetchone()
            meta = (row["metadata"] if row else None) if isinstance(row, dict) else (row[0] if row else None)
            if isinstance(meta, str):
                meta = json.loads(meta)
            return (meta or {}).get("sender_name") or ""
    except Exception:
        return ""


# ---- 后台任务入口 ----

async def delayed_merged_judgment(bind: Dict[str, Any], session_id: str, tenant_id: str,
                                  chat_id: str, chat_type: str, window_start_ts: float,
                                  anchor_msg: Dict[str, Any]) -> None:
    """合并窗口到期统一判定（同群一次 LLM 调用）。由入站路径 create_task 调度。"""
    await asyncio.sleep(MERGE_WINDOW_SEC)
    try:
        msgs = fetch_window_messages(session_id, window_start_ts)
        if not msgs:
            return
        msg_ids = [m["message_id"] for m in msgs]
        triggered, reason, usage = await llm_judge(msgs)
        account_wxid = (bind.get("config") or {}).get("account_wxid") or ""
        record_trigger_billing(tenant_id, account_wxid, session_id, usage, msgs)
        if not triggered:
            update_messages_metadata(msg_ids, {"triggered": False, "judge_reason": reason})
            write_audit_record(session_id, tenant_id, _merge_question(msgs),
                               "not_triggered", reason or "llm_not_business")
            return
        update_messages_metadata(msg_ids, {"triggered": True, "judge_reason": reason})
        question = _merge_question(msgs, (bind.get("config") or {}).get("account_name") or "")
        if not question.strip():
            # 窗口内全是 @机器人 空消息（无正文），不回答避免噪音
            update_messages_metadata(msg_ids, {"triggered": False, "judge_reason": "own_mention_only"})
            return
        await answer_session(bind, session_id, tenant_id, chat_id, chat_type, question,
                             msg_ids, source_client_msg_id=anchor_msg.get("client_msg_id"))
    except Exception:
        logger.opt(exception=True).error(
            "wechat_rpa 合并判定任务异常 bind=%s session=%s", bind.get("config_id"), session_id)


async def schedule_judgment(bind: Dict[str, Any], msg: Dict[str, Any], session_id: str,
                            tenant_id: str, chat_id: str, chat_type: str) -> None:
    """入站路径调用（async，请求 p95 预算内只做模式短路判定与任务调度，无 LLM/落库等待）。

    短路触发（at_self / all / direct）→ create_task 立即回答；
    群聊非 @ → 合并窗口占坑，占到则调度到期统一判定任务。
    """
    verdict = mode_triggered(bind.get("config", {}).get("trigger_mode") or "mention_or_business",
                             bool(msg.get("at_self")), chat_type)
    if verdict is not None:
        triggered, reason = verdict
        # 配置漂移门控（设计 §4.2）：账号昵称与绑定配置不符期间不自动回复
        from .alerts import is_drift
        if triggered and is_drift(bind.get("config_id") or ""):
            update_messages_metadata([msg["message_id"]],
                                     {"triggered": False, "judge_reason": "config_drift"})
            write_audit_record(session_id, tenant_id, msg.get("text") or "",
                               "not_triggered", "config_drift")
            return
        if triggered:
            # 剥离自身 @提及后再传给 LLM，防止回复回显 @机器人（2026-12-24 真机事故）
            question = strip_own_mention(msg.get("text") or "",
                                         (bind.get("config") or {}).get("account_name") or "")
            if not question and chat_type == "group":
                # 纯 @机器人 无正文（如只发了个 @），不回答避免噪音
                update_messages_metadata([msg["message_id"]],
                                         {"triggered": False, "judge_reason": "own_mention_only"})
                write_audit_record(session_id, tenant_id, msg.get("text") or "",
                                   "not_triggered", "own_mention_only")
                return
            update_messages_metadata([msg["message_id"]], {"triggered": True, "judge_reason": reason})
            asyncio.create_task(
                answer_session(bind, session_id, tenant_id, chat_id, chat_type,
                               question, [msg["message_id"]],
                               source_client_msg_id=msg.get("client_msg_id")))
        else:
            update_messages_metadata([msg["message_id"]], {"triggered": False, "judge_reason": reason})
            write_audit_record(session_id, tenant_id, msg.get("text") or "",
                               "not_triggered", reason)
        return
    # 群聊非 @：合并窗口占坑，窗口内多条由到期判定任务统一覆盖
    window_start = time.time() - MERGE_WINDOW_SEC
    if try_acquire_merge_window(bind.get("config_id") or "", session_id):
        asyncio.create_task(
            delayed_merged_judgment(bind, session_id, tenant_id, chat_id, chat_type,
                                    window_start, msg))
