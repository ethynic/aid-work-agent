"""摄入层：监控器 JSON 行 → 平台入站消息。含 at_self 解析（U+2005）与目标群过滤。"""

import json
import logging
import re

# 临时调试：摄入丢弃原因日志（定位 22:09 消息静默丢弃，修复后删除）
log = logging.getLogger("wrc.ingest")

# 微信 @ 渲染使用的特殊空格（设计 §5.1/§6.2）
U2005 = "\u2005"


def build_client_msg_id(chat_id, local_id) -> str:
    """幂等键（设计 §5.1）：{chat_id}_{local_id}，分表 rowid 保证稳定。"""
    return "%s_%s" % (chat_id, local_id)


def build_target_id(chat_type, chat_id) -> str:
    return "%s:%s" % (chat_type, chat_id)


def parse_at_self(text, account_name, account_wxid="") -> bool:
    """@本人 判定：文本中出现 @<账号昵称或 wxid>，其后跟 U+2005 特殊空格或文本结束/普通空白。

    微信客户端 @ 渲染格式为 `@昵称\\u2005`；部分客户端只发普通空格，一并兼容。
    """
    if not text or not (account_name or account_wxid):
        return False
    for name in (account_name, account_wxid):
        if not name:
            continue
        pattern = "@" + re.escape(name) + r"(?=[%s\s]|$)" % U2005
        if re.search(pattern, text):
            return True
    return False


def truncate_text(text, limit) -> str:
    if limit and text and len(text) > limit:
        return text[:limit]
    return text or ""


def target_matches(target_cfg, chat_id, chat_name) -> bool:
    """监控对象匹配：chat_id 已回填按 id 精确匹配；未回填回退按群名匹配（审计提示待回填）。"""
    cfg_id = (target_cfg.get("chat_id") or "").strip()
    if cfg_id:
        return cfg_id == chat_id
    cfg_name = (target_cfg.get("chat_name") or "").strip()
    return bool(cfg_name) and cfg_name == chat_name


class TargetFilter:
    """按绑定 monitored_targets 过滤监控器输出。"""

    def __init__(self, monitored_targets):
        self.targets = list(monitored_targets or [])

    def match(self, chat_id, chat_name) -> bool:
        return any(target_matches(t, chat_id, chat_name) for t in self.targets)


def message_from_monitor_obj(obj, account_name, account_wxid, target_filter,
                             text_limit) -> dict:
    """监控器 JSON 消息对象 → 平台入站消息体；不匹配/非文本返回 None。

    过滤口径（设计 §6.4 粗筛）：本人消息丢弃（机器人自己的回复被监控器读回，
    不拦会造成回复自环——lan-72 实测；DB sender_wxid 是裸 wxid，目录名形态的
    account_wxid 带实例后缀，两种形态比对 + 昵称兜底）；目标外群丢弃；text 为空
    （纯图片等占位类）丢弃，媒体占位由平台端落库，连接器不上报空消息。
    """
    if not isinstance(obj, dict) or obj.get("kind") != "msg":
        # 临时调试：非 msg 对象
        log.info("临时调试 ingest drop kind=%r chat_id=%r", obj.get("kind") if isinstance(obj, dict) else type(obj).__name__,
                 obj.get("chat_id") if isinstance(obj, dict) else "")
        return None
    sender_wxid = obj.get("sender_wxid") or ""
    sender_name = obj.get("sender_name") or ""
    if (account_wxid and sender_wxid
            and (sender_wxid == account_wxid
                 or account_wxid.startswith(sender_wxid + "_"))):
        log.info("临时调试 ingest drop self_message wxid=%r", sender_wxid)
        return None
    # wxid 侧判定优先；昵称兜底仅在 wxid 缺失时生效（避免同昵称成员误杀）
    if account_name and not sender_wxid and sender_name == account_name:
        log.info("临时调试 ingest drop self_message name=%r", sender_name)
        return None
    chat_id = obj.get("chat_id") or ""
    chat_name = obj.get("chat_name") or ""
    chat_type = obj.get("chat_type") or ("group" if chat_id.endswith("@chatroom") else "direct")
    if not target_filter.match(chat_id, chat_name):
        # 临时调试：目标外群丢弃（监控对象=%r）
        log.info("临时调试 ingest drop 目标外 chat_id=%r chat_name=%r targets=%r",
                 chat_id, chat_name, [(t.get("chat_id"), t.get("chat_name")) for t in target_filter.targets])
        return None
    text = obj.get("text") or ""
    if not text.strip():
        # 临时调试：空文本丢弃
        log.info("临时调试 ingest drop 空文本 chat_id=%r local_type=%r", chat_id, obj.get("local_type"))
        return None
    local_id = obj.get("local_id")
    if local_id is None or not chat_id:
        # 临时调试：缺 local_id/chat_id
        log.info("临时调试 ingest drop 缺键 chat_id=%r local_id=%r", chat_id, local_id)
        return None
    # 临时调试：成功摄入
    log.info("临时调试 ingest ok chat_id=%r at_self=%r text_len=%s", chat_id,
             parse_at_self(text, account_name, account_wxid), len(text))
    return {
        "client_msg_id": build_client_msg_id(chat_id, local_id),
        "target_id": build_target_id(chat_type, chat_id),
        "chat_type": chat_type,
        "sender_name": obj.get("sender_name") or "",
        "sender_wxid": obj.get("sender_wxid") or "",
        "text": truncate_text(text, text_limit),
        "msg_ts": int(obj.get("msg_ts") or 0),
        "at_self": parse_at_self(text, account_name, account_wxid),
        "sort_seq": obj.get("sort_seq"),
        "local_type": obj.get("local_type"),
    }


def parse_monitor_line(line: bytes):
    """监控器 stdout 一行 → JSON 对象；非 JSON 行返回 None（状态日志走 stderr，不应出现）。"""
    s = line.decode("utf-8", errors="replace").strip()
    if not s.startswith("{"):
        return None
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return None
