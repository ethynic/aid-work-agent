"""Connection Center workbench for a manual, read-only Xiaohongshu scan."""

import json
import re
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.config.settings import settings
from src.db.database import get_db_connection
from src.local_tools import catalog, device_policy, repository
from src.local_tools.plugin_manifests import MANIFEST_DIGESTS, load_device_tools
from src.local_tools.security import sha256_hex

PROVIDER = "xiaohongshu"
KIND = "xiaohongshu_connector"
LIST_NOTES = "xiaohongshu_list_notes"
LIST_COMMENTS = "xiaohongshu_list_comments"
READ_TOOLS = {LIST_NOTES, LIST_COMMENTS}
MAX_PROFILES = 20
NOTE_LIMIT = 3
COMMENT_LIMIT = 20
PAGE_SIZE = 20
CHINA_TIMEZONE = timezone(timedelta(hours=8))
NoteAgeWindow = Literal["7d", "14d", "1m", "2m", "3m"]
ACTIVE = {"queued", "running"}
ACTIVE_INVOCATION = {"queued", "claimed", "running", "cancel_requested"}
ORIGIN = "https://www.xiaohongshu.com"
PROFILE = re.compile(r"https://www\.xiaohongshu\.com/user/profile/([0-9a-fA-F]{24})/?(?:\?[^\s#]*)?")
PUBLIC_ID = re.compile(r"[0-9a-f]{24}")
COMMENT_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
URL_OR_PHONE = re.compile(r"https?://\S+|(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
BUSINESS_HINTS = ("我们公司", "我们企业", "我们团队", "我们部门", "我们店", "我们工厂",
                  "我公司", "我司", "我厂", "我店", "我们门店", "我们单位")
DEMAND_HINTS = ("需要", "想做", "想用", "想接", "想部署", "有没有", "怎么接", "怎么做",
                "能不能", "能接", "可以接", "报价", "预算", "采购", "求推荐", "怎么部署")
OFFER_HINTS = ("我们提供", "我们主营", "主营业务", "加我微信", "加我微", "接单", "承接项目", "招代理")
NEGATIVE_INTENT = ("不需要", "没有需求", "暂不考虑", "不考虑接入", "不用部署", "不打算采购")
STOP_CODES = {"XHS_LOGIN_REQUIRED", "XHS_CHROME_UNAVAILABLE", "XHS_BROWSER_UNAVAILABLE",
              "XHS_PROFILE_IN_USE", "XHS_VERIFICATION_REQUIRED", "PROVIDER_NOT_AVAILABLE",
              "TOOL_NOT_ALLOWED"}
PUBLIC_FAILURE_CODES = STOP_CODES | {
    "XHS_PAGE_UNCONFIRMED", "XHS_NOTE_NOT_FOUND", "XHS_NOTE_UNCONFIRMED", "XHS_BUSY",
    "XHS_CANCELLED", "XHS_TARGET_MISMATCH", "EXECUTION_UNKNOWN", "RESULT_TIMEOUT",
}
DEFAULT_FIRST_MESSAGE_TEMPLATE = (
    "您好，看到您在评论里提到的需求。我们是爱定义科技，已有成熟的企业级 AI 智能体产品，可以支持您描述的场景。"
    "有兴趣的话，欢迎关注我们或直接在小红书回复，我们可以进一步沟通方案。"
)
DEFAULT_KEYWORDS = ("AI员工", "智能体", "企微", "企业微信", "客服", "知识库", "报表", "流程", "私有化", "采购比价")


class Unavailable(ValueError):
    """Expected workbench error with a safe public code."""


def profile_key(tenant_id, user_id, device_id):
    return sha256_hex(json.dumps([1, str(tenant_id), str(user_id), str(device_id)], separators=(",", ":")))


def canonical_profile(value):
    match = PROFILE.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= 2048 else None
    if not match:
        raise ValueError("请提供小红书 www.xiaohongshu.com 的完整用户主页链接")
    return f"{ORIGIN}/user/profile/{match.group(1).lower()}"


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    device_id: UUID
    profile_urls: list[str] = Field(min_length=1, max_length=MAX_PROFILES)
    keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_KEYWORDS), min_length=1, max_length=20)

    note_age_window: NoteAgeWindow = "1m"
    first_message_template: str | None = Field(default=None, max_length=2000)

    @field_validator("first_message_template")
    @classmethod
    def message_template(cls, value):
        if value is None:
            return None
        if "\0" in value:
            raise ValueError("首联私信文案不能包含空字符")
        return value.strip() or None

    @field_validator("profile_urls")
    @classmethod
    def profile_list(cls, values):
        return list(dict.fromkeys(canonical_profile(value) for value in values))

    @field_validator("keywords")
    @classmethod
    def keyword_list(cls, values):
        terms = [re.sub(r"\s+", " ", value).strip() for value in values]
        if any(not term or len(term) > 36 for term in terms):
            raise ValueError("每个筛选词需为 1 到 36 个字符")
        return list(dict.fromkeys(terms))


def _window_start(today: date, window: NoteAgeWindow) -> date:
    if window.endswith("d"):
        return today - timedelta(days=int(window[:-1]) - 1)
    year, month_index = divmod(today.year * 12 + today.month - 1 - int(window[:-1]), 12)
    month = month_index + 1
    return date(year, month, min(today.day, monthrange(year, month)[1]))


def _date_filter_supported(tool):
    props = tool["inputSchema"].get("properties")
    return isinstance(props, dict) and all(
        isinstance(props.get(key), dict) and props[key].get("type") == "string"
        for key in ("published_since", "published_through")
    )


def _readiness(device):
    now = datetime.now(timezone.utc)
    readiness = device_policy.device_ready_error(device, LIST_NOTES, now, declared_provider=PROVIDER)
    if readiness in {"offline", "not_selected"}:
        return readiness, None, False
    caps = device.get("capabilities_json") or {}
    declared = (catalog.declared_tools_for_device(caps) or {}).get(PROVIDER, ())
    if readiness or not READ_TOOLS <= set(declared):
        return "missing_plugin", None, False
    signed = load_device_tools(settings.agent_runner.plugin_trust_roots, caps,
                               {PROVIDER: list(READ_TOOLS)})
    signed_reads = {tool["name"]: tool for provider, tool in signed if provider == PROVIDER
                    and isinstance(tool.get("annotations"), dict) and tool["annotations"].get("readOnlyHint") is True}
    if signed_reads.keys() != READ_TOOLS or READ_TOOLS & set(catalog.parallel_tools_for_device(caps).get(PROVIDER, ())):
        return "missing_plugin", None, False
    return "ready", caps[MANIFEST_DIGESTS][PROVIDER], _date_filter_supported(signed_reads[LIST_NOTES])


def device_status(device):
    if not device:
        return "no_device", False
    status, _, date_filter = _readiness(device)
    return status, date_filter


def _check_device(cursor, tenant_id, user_id, device_id, expected_digest=None, *, require_date_filter=False):
    if not repository.lock_selected_device(cursor, tenant_id, user_id, device_id):
        raise Unavailable("DEVICE_NOT_SELECTED")
    cursor.execute("""SELECT id,selected,status,last_seen_at,capabilities_json
        FROM local_tool_devices WHERE tenant_id=%s AND user_id=%s AND id=%s AND status='active' FOR SHARE""",
                   (tenant_id, user_id, device_id))
    current = cursor.fetchone()
    if not current:
        raise Unavailable("DEVICE_NOT_SELECTED")
    status, digest, date_filter = _readiness(current)
    if status == "offline":
        raise Unavailable("DEVICE_OFFLINE")
    if status != "ready":
        raise Unavailable("XHS_RADAR_PLUGIN_UNAVAILABLE")
    if expected_digest is not None and digest != expected_digest:
        raise Unavailable("XHS_RADAR_PLUGIN_CHANGED")
    if require_date_filter and not date_filter:
        raise Unavailable("XHS_RADAR_DATE_FILTER_UNAVAILABLE")
    return digest


def _source(url):
    return {"profile_url": url, "state": "queued", "notes_complete": None, "notes": []}


def _next(sources):
    for source_index, source in enumerate(sources):
        if source["state"] == "queued":
            return source_index, None
        for note_index, note in enumerate(source["notes"]):
            if note["state"] == "queued":
                return source_index, note_index
    return None


def _finish_state(sources):
    notes = [note for source in sources for note in source["notes"]]
    coverage = notes + sources
    if not any(item["state"] == "succeeded" for item in coverage):
        return "failed"
    if any(item["state"] != "succeeded" or item.get("complete", item.get("notes_complete")) is False
           for item in coverage):
        return "partial"
    return "succeeded"


def _stop_remaining(sources):
    for source in sources:
        if source["state"] == "queued":
            source["state"] = "skipped"
        for note in source["notes"]:
            if note["state"] == "queued":
                note["state"] = "skipped"


def _target(sources, step):
    source_index, note_index = step
    source = sources[source_index]
    return source, source["notes"][note_index] if note_index is not None else None


def _redact_display(value, maximum):
    return URL_OR_PHONE.sub("[已隐去]", value[:1600]).strip()[:maximum]


def _published_through(row):
    return row["created_at"].astimezone(CHINA_TIMEZONE).date()


def _extract_notes(data, row):
    start = row["published_since"]
    end = _published_through(row) if start else None
    date_unconfirmed = 0
    if start:
        if data.get("published_since") != start.isoformat() or data.get("published_through") != end.isoformat():
            raise ValueError("XHS_RESULT_INVALID")
        date_unconfirmed = data.get("unverified_date_count", 0)
        if type(date_unconfirmed) is not int or not 0 <= date_unconfirmed <= 12:
            raise ValueError("XHS_RESULT_INVALID")
    raw = data.get("notes")
    if not isinstance(raw, list) or len(raw) > NOTE_LIMIT:
        raise ValueError("XHS_RESULT_INVALID")
    notes = {}
    for note in raw:
        if not isinstance(note, dict):
            raise ValueError("XHS_RESULT_INVALID")
        note_id, title = note.get("note_id"), note.get("title")
        if not isinstance(note_id, str) or not PUBLIC_ID.fullmatch(note_id) or not isinstance(title, str):
            raise ValueError("XHS_RESULT_INVALID")
        entry = {"note_id": note_id, "title": _redact_display(title, 160),
                 "state": "queued", "complete": None, "comment_count": 0}
        if start:
            raw_date = note.get("published_on")
            try:
                published_on = date.fromisoformat(raw_date)
            except (TypeError, ValueError):
                date_unconfirmed += 1
                continue
            if raw_date != published_on.isoformat():
                date_unconfirmed += 1
                continue
            if not start <= published_on <= end:
                continue
            entry["published_on"] = raw_date
        notes.setdefault(note_id, entry)
    return list(notes.values()), date_unconfirmed


def _evidence(candidate, keywords, source, note):
    if not isinstance(candidate, dict) or not isinstance(candidate.get("author"), dict):
        raise ValueError("XHS_RESULT_INVALID")
    text, comment_id = candidate.get("text"), candidate.get("comment_id")
    author = candidate["author"]
    if (not isinstance(text, str) or not isinstance(comment_id, str) or not COMMENT_ID.fullmatch(comment_id)
            or not isinstance(author.get("nickname"), str)):
        raise ValueError("XHS_RESULT_INVALID")
    target = canonical_profile(author.get("profile_url"))
    folded = text.casefold()
    keywords_matched = [term for term in keywords if term.casefold() in folded]
    if not keywords_matched or any(term in text for term in (*OFFER_HINTS, *NEGATIVE_INTENT)):
        return None
    business = next((term for term in BUSINESS_HINTS if term in text), None)
    demand = next((term for term in DEMAND_HINTS if term in text), None)
    if not business and not demand:
        return None
    reasons = [{"kind": "keywords", "value": "、".join(keywords_matched)}]
    if business:
        reasons.append({"kind": "business", "value": business})
    if demand:
        reasons.append({"kind": "intent", "value": demand})
    quote = _redact_display(text, 240)
    if any(term.casefold() not in quote.casefold() for term in (business, demand) if term):
        start = min((folded.find(term.casefold()) for term in (business, demand, *keywords_matched) if term), default=0)
        quote = _redact_display(text[max(0, start - 24):], 240)
    return target, {
        "profile_url": target, "nickname": _redact_display(author["nickname"], 80),
        "level": "qualified" if business and demand else "review",
        "evidence": [{"source_profile_url": source["profile_url"], "note_id": note["note_id"],
                      "note_title": note["title"], "comment_id": comment_id, "quote": quote, "reasons": reasons}],
    }


def _extract_candidates(data, keywords, source, note):
    raw = data.get("comments")
    if not isinstance(raw, list) or len(raw) > COMMENT_LIMIT or data.get("note_id") != note["note_id"]:
        raise ValueError("XHS_RESULT_INVALID")
    evidence, seen = [], set()
    for comment in raw:
        candidate = _evidence(comment, keywords, source, note)
        comment_id = comment["comment_id"]
        if comment_id in seen:
            continue
        seen.add(comment_id)
        if candidate:
            evidence.append(candidate)
    return len(seen), evidence


def _consume(row, sources, candidates, inv, step):
    source, note = _target(sources, step)
    item = note if note is not None else source
    receipt = inv.get("result_json") or {}
    data = receipt.get("data")
    try:
        if inv["state"] != "succeeded":
            code = inv.get("error_code")
            raise ValueError(code if code in PUBLIC_FAILURE_CODES else "XHS_READ_FAILED")
        if (receipt.get("success") is not True or not isinstance(data, dict) or data.get("schema_version") != 1
                or data.get("profile_url") != source["profile_url"] or type(data.get("complete")) is not bool):
            raise ValueError("XHS_RESULT_INVALID")
        if note is None:
            notes, date_unconfirmed = _extract_notes(data, row)
            source.update(state="succeeded", notes_complete=data["complete"] and not date_unconfirmed, notes=notes)
            if date_unconfirmed:
                source["unverified_date_count"] = date_unconfirmed
        else:
            count, leads = _extract_candidates(data, row["keywords"], source, note)
            note.update(state="succeeded", complete=data["complete"], comment_count=count)
            for key, lead in leads:
                existing = candidates.get(key)
                if existing is None:
                    candidates[key] = lead
                else:
                    old = existing["evidence"]
                    if not any(ev["comment_id"] == lead["evidence"][0]["comment_id"]
                               and ev["note_id"] == note["note_id"] for ev in old):
                        old.extend(lead["evidence"])
                    if lead["level"] == "qualified":
                        existing["level"] = "qualified"
    except ValueError as error:
        code = str(error)
        if code not in PUBLIC_FAILURE_CODES | {"XHS_READ_FAILED", "XHS_RESULT_INVALID"}:
            code = "XHS_RESULT_INVALID"
        item.update(state="failed", error_code=code)
        if code in STOP_CODES:
            _stop_remaining(sources)


def _read_invocation(cursor, row, sources, step):
    source, note = _target(sources, step)
    tool = LIST_COMMENTS if note is not None else LIST_NOTES
    cursor.execute("""SELECT state,result_json,error_code,
            COALESCE(deadline_at <= clock_timestamp(), FALSE) AS timed_out,
            COALESCE(lease_expires_at <= clock_timestamp(), FALSE) AS stale_lease
        FROM local_tool_invocations
        WHERE id=%s AND tenant_id=%s AND user_id=%s AND device_id=%s AND provider_key=%s
          AND business_kind=%s AND business_ref->>'batch_id'=%s AND business_ref->>'plugin_manifest_digest'=%s AND tool_name=%s
          AND arguments_json->>'profile_url'=%s
          AND arguments_json->>'note_id' IS NOT DISTINCT FROM %s""",
                   (row["active_invocation_id"], row["tenant_id"], row["user_id"], str(row["device_id"]),
                    PROVIDER, KIND, str(row["id"]), row["manifest_digest"], tool, source["profile_url"], note["note_id"] if note else None))
    inv = cursor.fetchone()
    if inv is None:
        return {"state": "failed", "error_code": "XHS_RESULT_INVALID"}
    if (inv["state"] == "queued" and inv["timed_out"]) or (inv["state"] in ACTIVE_INVOCATION and inv["stale_lease"]):
        return {"state": "expired", "error_code": "RESULT_TIMEOUT"}
    return inv


def _enqueue(cursor, row, sources, step):
    source, note = _target(sources, step)
    device_id, batch_id = str(row["device_id"]), str(row["id"])
    arguments = {"profile_key": profile_key(row["tenant_id"], row["user_id"], device_id),
                 "profile_url": source["profile_url"], "limit": COMMENT_LIMIT if note else NOTE_LIMIT}
    if note:
        arguments["note_id"] = note["note_id"]
    elif row["published_since"]:
        arguments["published_since"] = row["published_since"].isoformat()
        arguments["published_through"] = _published_through(row).isoformat()
    return repository.create_invocation_in_tx(
        cursor, row["tenant_id"], row["user_id"], device_id, LIST_COMMENTS if note else LIST_NOTES, arguments,
        provider_key=PROVIDER, business_kind=KIND,
        business_ref={"version": 1, "batch_id": batch_id, "plugin_manifest_digest": row["manifest_digest"]},
        dedupe_key=sha256_hex(json.dumps([row["tenant_id"], row["user_id"], batch_id, *step])),
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=120),
    )


def _view(row, *, detail=True):
    sources = row["sources"]
    counts = {"source_count": len(sources), "notes_read": sum(len(source["notes"]) for source in sources),
              "comments_read": sum(note["comment_count"] for source in sources for note in source["notes"]),
              "candidate_count": len(row["candidates"])}
    result = {key: row[key] for key in ("id", "device_id", "state", "pause_code", "created_at", "updated_at")}
    result.update(counts, note_age_window=row["note_age_window"], published_since=row["published_since"],
                  published_through=_published_through(row) if row["published_since"] else None)
    if detail:
        leads = list(row["candidates"].values())
        leads.sort(key=lambda lead: lead["level"] != "qualified")
        result.update(sources=sources, candidates=leads, keywords=row["keywords"],
                      note_limit=NOTE_LIMIT, comment_limit=COMMENT_LIMIT,
                      first_message_template=row["first_message_template"])
    return result


def _load(cursor, tenant_id, user_id, batch_id, *, lock=False):
    cursor.execute("""SELECT * FROM bs_xiaohongshu_radar_batches WHERE tenant_id=%s AND user_id=%s AND id=%s"""
                   + (" FOR UPDATE" if lock else ""), (tenant_id, user_id, batch_id))
    return cursor.fetchone()


def create_batch(tenant_id, user_id, body):
    device_id, batch_id = str(body.device_id), str(body.request_id)
    template = body.first_message_template or DEFAULT_FIRST_MESSAGE_TEMPLATE
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, tenant_id)
        prior = _load(cursor, tenant_id, user_id, batch_id, lock=True)
        if prior:
            same_window = (prior["note_age_window"] == body.note_age_window if prior["published_since"]
                           else "note_age_window" not in body.model_fields_set)
            saved_template = prior["first_message_template"]
            same_template = (saved_template == template if saved_template is not None
                             else body.first_message_template is None)
            if (str(prior["device_id"]) != device_id or prior["keywords"] != body.keywords
                    or not same_window or not same_template
                    or [s["profile_url"] for s in prior["sources"]] != body.profile_urls):
                raise Unavailable("XHS_BATCH_REQUEST_CONFLICT")
            conn.commit()
            return _view(prior)
        digest = _check_device(cursor, tenant_id, user_id, device_id, require_date_filter=True)
        sources = [_source(url) for url in body.profile_urls]
        created_at = datetime.now(timezone.utc)
        published_since = _window_start(created_at.astimezone(CHINA_TIMEZONE).date(), body.note_age_window)
        cursor.execute("""INSERT INTO bs_xiaohongshu_radar_batches
            (id,tenant_id,user_id,device_id,manifest_digest,keywords,sources,note_age_window,published_since,created_at,
             first_message_template)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                       (batch_id, tenant_id, user_id, device_id, digest, Json(body.keywords), Json(sources),
                        body.note_age_window, published_since, created_at, template))
        row = cursor.fetchone()
        invocation_id = _enqueue(cursor, row, sources, (0, None))
        cursor.execute("""UPDATE bs_xiaohongshu_radar_batches SET active_invocation_id=%s
            WHERE tenant_id=%s AND user_id=%s AND id=%s RETURNING *""", (invocation_id, tenant_id, user_id, batch_id))
        row = cursor.fetchone()
        conn.commit()
        return _view(row)


def advance_batch(tenant_id, user_id, batch_id):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        repository.lock_operation_admission(cursor, tenant_id)
        row = _load(cursor, tenant_id, user_id, batch_id, lock=True)
        if not row:
            raise Unavailable("XHS_BATCH_NOT_FOUND")
        if row["state"] not in ACTIVE:
            conn.commit()
            return _view(row)
        sources, candidates = row["sources"], row["candidates"]
        step = _next(sources)
        if row["active_invocation_id"]:
            inv = _read_invocation(cursor, row, sources, step)
            if inv["state"] in ACTIVE_INVOCATION:
                conn.commit()
                return _view(row)
            _consume(row, sources, candidates, inv, step)
            step = _next(sources)
        invocation_id = pause_code = None
        if step:
            try:
                _check_device(cursor, tenant_id, user_id, str(row["device_id"]), row["manifest_digest"],
                              require_date_filter=bool(row["published_since"]))
                invocation_id = _enqueue(cursor, row, sources, step)
            except Unavailable as error:
                pause_code = str(error)
            except repository.DeviceOperationUnresolved:
                pause_code = "DEVICE_OPERATION_UNRESOLVED"
        state = "running" if step else _finish_state(sources)
        cursor.execute("""UPDATE bs_xiaohongshu_radar_batches
            SET state=%s,sources=%s,candidates=%s,active_invocation_id=%s,pause_code=%s,updated_at=clock_timestamp()
            WHERE tenant_id=%s AND user_id=%s AND id=%s RETURNING *""",
                       (state, Json(sources), Json(candidates), invocation_id, pause_code, tenant_id, user_id, batch_id))
        row = cursor.fetchone()
        conn.commit()
        return _view(row)


def get_batch(tenant_id, user_id, batch_id):
    with get_db_connection() as conn:
        row = _load(conn.cursor(), tenant_id, user_id, batch_id)
        if not row:
            raise Unavailable("XHS_BATCH_NOT_FOUND")
        return _view(row)


def list_batches(tenant_id, user_id, offset):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""SELECT * FROM bs_xiaohongshu_radar_batches WHERE tenant_id=%s AND user_id=%s
            ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s""", (tenant_id, user_id, PAGE_SIZE + 1, offset))
        rows = cursor.fetchall()
        return {"batches": [_view(row, detail=False) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}
