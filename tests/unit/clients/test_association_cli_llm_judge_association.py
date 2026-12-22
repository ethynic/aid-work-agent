"""cmd_llm_judge 的协会名同步单测（Phase 8e 补修）。

第 4 步 judge 由 wechat-souyisou.ps1 的 `New-ExternalJudge $CliExe @('llm-judge')`
另起 `association-cli.exe llm-judge` 进程调用：该子进程没有 progress_reporter，
cmd_llm_judge 必须把 payload 的 association_name 显式同步到
gateway.current_association，否则这类计费流水没有协会名、积分明细看不出
是哪家协会。

通过 monkeypatch.syspath_prepend 加载真实 main 模块；配置读取与 HTTP 全部
mock（httpx.MockTransport 拦截 POST /api/client/v1/llm/chat），无真实令牌、
无真实服务端、不读写真实 cli-config.json。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)

WECHAT_MOBILE_JUDGE = "协会信息收集·微信搜一搜判断联系电话"

_JUDGE_RESULT = {
    "matched": True,
    "person_name": "张三",
    "mobile": "13900000000",
    "evidence_quote": "张三 13900000000",
    "confidence": 0.9,
    "reason": "号码与姓名同段出现且归属明确",
}


@pytest.fixture()
def cli_main_module(monkeypatch):
    """加载真实 CLI main 模块。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("main", None)
    import main as cli_main

    yield cli_main
    sys.modules.pop("main", None)


def _run_cmd_llm_judge(cli_main, monkeypatch, capsys, association_name):
    """mock 配置与 HTTP 后运行 cmd_llm_judge，返回捕获的请求体列表。"""
    monkeypatch.setattr(cli_main, "get_access_token", lambda: "test-token")
    monkeypatch.setattr(cli_main, "get_server_url", lambda _url=None: "http://127.0.0.1:9")

    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "content": json.dumps(_JUDGE_RESULT, ensure_ascii=False),
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                "model": "deepseek-flash",
                "provider": "deepseek",
                "billing": {"raw_credit_cost": 0.01, "credit_cost": 0.1, "balance_after": 99.9},
            },
        )

    class _MockTransportGateway(cli_main.ProxyLLMGateway):
        """真实网关语义 + MockTransport 拦截 HTTP，不发真实请求。"""

        def __init__(self, server_url, access_token, **kwargs):
            super().__init__(server_url, access_token, **kwargs)
            self._client = httpx.Client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(cli_main, "ProxyLLMGateway", _MockTransportGateway)

    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps({
            "association_name": association_name,
            "person_name": "张三",
            "text": "张三 13900000000",
        }, ensure_ascii=False)),
    )

    result = asyncio.run(
        cli_main.cmd_llm_judge(argparse.Namespace(server_url="http://test-server"))
    )
    return result, requests, capsys.readouterr().out


def test_cmd_llm_judge_sends_association_and_purpose(
    cli_main_module, monkeypatch, capsys
):
    """另起进程无 reporter：cmd_llm_judge 把 association_name 同步到网关，
    请求体带协会名与计费段名称；stdout 是一行合法 judge JSON、返回 0。"""
    result, requests, out = _run_cmd_llm_judge(
        cli_main_module, monkeypatch, capsys, "测试协会"
    )

    assert result == 0
    assert len(requests) == 1
    assert requests[0]["association"] == "测试协会"
    assert requests[0]["purpose"] == WECHAT_MOBILE_JUDGE
    # stdout 恰好一行、可解析为 judge 协议 JSON
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["matched"] is True
    assert parsed["person_name"] == "张三"


def test_cmd_llm_judge_strips_association_name(
    cli_main_module, monkeypatch, capsys
):
    """payload 的 association_name 带首尾空白：同步的是去空白后的值。"""
    result, requests, _out = _run_cmd_llm_judge(
        cli_main_module, monkeypatch, capsys, "  测试协会  "
    )

    assert result == 0
    assert len(requests) == 1
    assert requests[0]["association"] == "测试协会"
