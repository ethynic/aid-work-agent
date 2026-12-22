"""wechat_search_leader_name 的 RPA 失败识别。

背景：批量采集停止/超时后搜一搜窗口残留，脚本直接报
SOUYISOU_WINDOW_UNTRUSTED（ok=false）。此前 Python 不检查 payload 的
ok/session_closed/error_code，列表文本为空就被当成「微信未搜索到」，把失败
降级成普通 not_found 继续跑完整批。现在非 ok / 会话未关闭必须抛
WechatRpaError（session_fatal=True），由批量层中止整批并保存部分结果。
"""

from __future__ import annotations

import json

import pytest

import src.services.association_enrichment_providers as providers_module
from src.services.association_batch_enrichment import WechatRpaError
from src.services.association_enrichment_providers import (
    ProjectAssociationProviders,
)


class _CompletedProcess:
    """伪造 asyncio.create_subprocess_exec 返回的 PowerShell 子进程。"""

    def __init__(self, payload: dict):
        self.returncode = 0
        self._stdout = json.dumps(payload).encode("utf-8")

    async def communicate(self):
        return self._stdout, b""


def _make_provider(tmp_path, audits: list) -> ProjectAssociationProviders:
    return ProjectAssociationProviders(
        repository_root=tmp_path,
        audit_callback=lambda **event: audits.append(event),
    )


@pytest.mark.asyncio
async def test_wechat_search_leader_name_raises_on_non_ok_payload(
    monkeypatch, tmp_path
):
    """两次都返回非 ok payload → 抛 WechatRpaError 并审计 wechat_failed。"""
    failure_payload = {
        "ok": False,
        "error_code": "SOUYISOU_WINDOW_UNTRUSTED",
        "stage": "open",
        "session_closed": False,
    }
    processes = iter([_CompletedProcess(failure_payload), _CompletedProcess(failure_payload)])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    audits: list = []
    provider = _make_provider(tmp_path, audits)
    monkeypatch.setattr(providers_module.asyncio, "create_subprocess_exec", fake_subprocess)

    with pytest.raises(WechatRpaError) as excinfo:
        await provider.wechat_search_leader_name("测试协会", "秘书长")

    assert excinfo.value.error_code == "SOUYISOU_WINDOW_UNTRUSTED"
    assert excinfo.value.stage == "open"
    assert excinfo.value.session_fatal is True
    failed = [event for event in audits if event.get("kind") == "wechat_failed"]
    assert failed and failed[-1]["summary"] == "SOUYISOU_WINDOW_UNTRUSTED"
    assert failed[-1]["detail"]["rpa_stage"] == "open"


@pytest.mark.asyncio
async def test_wechat_search_leader_name_still_retries_once_after_failure(
    monkeypatch, tmp_path
):
    """第一次失败、第二次成功返回带 artifact 的 payload → 仍重试一次并解析出姓名。"""
    processes = iter([
        _CompletedProcess({
            "ok": False,
            "error_code": "SOUYISOU_WINDOW_UNTRUSTED",
            "stage": "open",
            "session_closed": False,
        }),
        _CompletedProcess({
            "ok": True,
            "session_closed": True,
            "status": "captured",
            "artifact_ref": "artifact.dpapi",
        }),
    ])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    async def fake_read_list_text(_artifact_ref: str) -> str:
        return "测试协会 秘书长 张三 联系方式 13900000000"

    async def fake_strict_json_chat(*_args, **_kwargs) -> dict:
        return {"name": " 张三 "}

    audits: list = []
    provider = _make_provider(tmp_path, audits)
    monkeypatch.setattr(providers_module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(provider, "_read_wechat_search_list_text", fake_read_list_text)
    monkeypatch.setattr(provider, "_strict_json_chat", fake_strict_json_chat)

    assert await provider.wechat_search_leader_name("测试协会", "秘书长") == "张三"
    retries = [
        event for event in audits if event.get("kind") == "list_text_empty_retry"
    ]
    assert retries, "第一次失败后应沿用既有的一次重试"


@pytest.mark.asyncio
async def test_wechat_search_leader_name_raises_when_session_not_closed(
    monkeypatch, tmp_path
):
    """ok=true 但 session_closed=false → WECHAT_SESSION_NOT_CLOSED，session_fatal。"""
    payload = {
        "ok": True,
        "session_closed": False,
        "status": "captured",
        "stage": "cleanup",
    }
    processes = iter([_CompletedProcess(payload), _CompletedProcess(payload)])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    audits: list = []
    provider = _make_provider(tmp_path, audits)
    monkeypatch.setattr(providers_module.asyncio, "create_subprocess_exec", fake_subprocess)

    with pytest.raises(WechatRpaError) as excinfo:
        await provider.wechat_search_leader_name("测试协会", "秘书长")

    assert excinfo.value.error_code == "WECHAT_SESSION_NOT_CLOSED"
    assert excinfo.value.stage == "cleanup"
    assert excinfo.value.session_fatal is True
    failed = [event for event in audits if event.get("kind") == "wechat_failed"]
    assert failed and failed[-1]["summary"] == "WECHAT_SESSION_NOT_CLOSED"


@pytest.mark.asyncio
async def test_wechat_search_leader_name_returns_none_when_list_empty_after_clean_run(
    monkeypatch, tmp_path
):
    """ok=true 且会话已关闭但列表文本为空 → 沿用 list_text_empty 返回 None（行为不变）。"""
    payload = {"ok": True, "session_closed": True, "status": "captured"}
    processes = iter([_CompletedProcess(payload), _CompletedProcess(payload)])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    audits: list = []
    provider = _make_provider(tmp_path, audits)
    monkeypatch.setattr(providers_module.asyncio, "create_subprocess_exec", fake_subprocess)

    assert await provider.wechat_search_leader_name("测试协会", "秘书长") is None
    assert [
        event for event in audits if event.get("kind") == "list_text_empty"
    ], "干净的空列表仍走 list_text_empty 审计"
    assert not [
        event for event in audits if event.get("kind") == "wechat_failed"
    ], "干净的空列表不是 RPA 失败"
