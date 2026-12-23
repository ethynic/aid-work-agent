"""Public requests and persistent application states, independent of transport IO."""

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator
from src.core.agent_engine.contracts import Identity


class RunnerStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = {RunnerStatus.COMPLETED.value, RunnerStatus.FAILED.value, RunnerStatus.CANCELLED.value}


class SessionRef(BaseModel):
    kind: Literal["web", "channel"]
    session_id: str = Field(min_length=1, max_length=256)

    class Config:
        extra = "forbid"


class AttachmentRef(BaseModel):
    """File IDs are resolved under the authenticated storage scope by the worker."""
    file_id: Optional[str] = Field(default=None, max_length=128)
    name: str = Field(default="unknown", max_length=512)
    type: Literal["file", "image"] = "file"
    mime_type: str = Field(default="", max_length=128)
    content: Optional[str] = None
    size: Optional[int] = Field(default=None, ge=0)

    class Config:
        extra = "forbid"


class SessionQuery(BaseModel):
    session: SessionRef
    # scheduled = 定时任务来源（任务专属会话，scheduler 服务身份提交，设计 §5.1）
    # wecom_proxy = 企微代理批次来源（代理任务契约 §6：内部受信提交，无用户
    # Bearer，非零历史，身份按 bs_wecom_proxy_tasks 持久行核定）
    source: Literal["chat", "wecom_kf", "feishu", "dingtalk", "wecom", "scheduled",
                    "wecom_proxy", "web_c", "wechat_rpa"] = "chat"
    profile_id: str = Field(default="main", min_length=1, max_length=128)
    # Only platform identifiers are submitted for a channel actor. The internal
    # tenant/user are derived from the registered session, never supplied here.
    channel_user_id: Optional[str] = Field(default=None, max_length=256)
    channel_chat_id: Optional[str] = Field(default=None, max_length=256)

    @field_validator("channel_chat_id", mode="before")
    @classmethod
    def direct_chat(cls, value):
        return None if value == "" else value
    class Config:
        extra = "forbid"


# 渠道新消息取代在途执行的取消来源标记（repository.cancel 写入 checkpoint，
# worker._persist_trace 据此投影 obs_traces=superseded；public_runner 据此向
# web_c 前端透出，供被取消端区分「用户主动停止」与「被新消息/其他端取代」）。
SUPERSEDED_CANCEL_REASON = 'superseded_by_new_message'
SUPERSEDED_BY_OTHER_CLIENT_CANCEL_REASON = 'superseded_by_other_client'
SUPERSEDED_CANCEL_REASONS = frozenset({
    SUPERSEDED_CANCEL_REASON,
    SUPERSEDED_BY_OTHER_CLIENT_CANCEL_REASON,
})


class RunnerCancelRequest(BaseModel):
    """取消请求（可选 body）：reason 记录取消来源供观测投影（如渠道侧新消息
    取代在途执行 -> superseded_by_new_message）；用户主动停止不传，投影不变。"""
    reason: Optional[str] = Field(default=None, max_length=64)
    class Config:
        extra = "forbid"


class RunnerSubmit(SessionQuery):
    client_request_id: str = Field(min_length=1, max_length=128)
    text: str = Field(max_length=1_000_000)
    attachments: list[AttachmentRef] = Field(default_factory=list, max_length=100)
    prompt_augmentations: list[str] = Field(default_factory=list, max_length=100)
    request_data: dict[str, Any] = Field(default_factory=dict)
    instance_id: Optional[str] = Field(default=None, max_length=256)
    routing_policy: Literal["explicit", "default_single"] = "explicit"
    execution_mode: Optional[Literal["continuous"]] = None

    def intent(self):
        data = self.model_dump(mode="json")
        data.pop("client_request_id")
        # Additive fields must not change the immutable intent of accepted M2
        # requests when omitted or empty. Nonempty request data remains covered.
        if not data["request_data"]:
            data.pop("request_data")
        if data["instance_id"] is None:
            data.pop("instance_id")
        if data["routing_policy"] == "explicit":
            data.pop("routing_policy")
        if data["execution_mode"] is None:
            data.pop("execution_mode")
        for attachment in data["attachments"]:
            if attachment["size"] is None:
                attachment.pop("size")
        return data

    def digest(self):
        return hashlib.sha256(canonical_json(self.intent()).encode("utf-8")).hexdigest()

    def transport(self):
        data = self.model_dump(mode='json')
        if self.execution_mode is None:
            data.pop('execution_mode')
        return data


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def scope_key(tenant_id):
    return "global" if tenant_id is None else "tenant:" + tenant_id


@dataclass(frozen=True)
class Principal:
    identity: Identity
    actor_kind: str
    actor_id: str
    service_id: str

    @property
    def scope_key(self):
        return scope_key(self.identity.tenant_id)


class RunnerError(Exception):
    def __init__(self, code, status=400, errors=None):
        super().__init__(code)
        self.code, self.status = code, status
        # 受理前表单校验失败的逐题明细（{question_id,code,message}，见
        # contracts/runtime-host/v1 ask-form-errors.schema.json）。仅在 422
        # 响应中输出，一般错误为 None；任何一层不得降级为通用错误字符串。
        self.errors = errors
