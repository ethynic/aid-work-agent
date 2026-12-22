"""Phase 8e 追加复验：cmd_llm_judge 子进程的请求体契约（独立断言）。

第 4 步 judge 由 wechat-souyisou.ps1 的 New-ExternalJudge 另起
`association-cli.exe llm-judge` 进程（无 progress_reporter）。复验：
- POST /api/client/v1/llm/chat 请求体同时带
  association == payload 的 association_name 与 purpose == 「微信搜一搜判断联系电话」；
- max_tokens 仍是 JUDGE_MAX_TOKENS（2500）、temperature 0，无其他计费参数混入；
- payload 缺 association_name 键时协议校验前置（退出码 2、零 HTTP 请求）。
配置读取与 HTTP 全 mock（不读真实 cli-config.json、不发真实请求）。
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


@pytest.fixture()
def cli_main(monkeypatch):
    """加载真实 CLI main 模块（配置与 HTTP 由各用例自行 mock）。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("main", None)
    import main as cli_main

    yield cli_main
    sys.modules.pop("main", None)


def _run_cmd(cli_main, monkeypatch, capsys, payload: dict) -> tuple[int, list[dict], str]:
    """mock 配置与 HTTP 后运行 cmd_llm_judge，返回 (退出码, 请求体列表, stdout)。"""
    monkeypatch.setattr(cli_main, "get_access_token", lambda: "test-token")
    monkeypatch.setattr(cli_main, "get_server_url", lambda _url=None: "http://127.0.0.1:9")

    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={
            "content": json.dumps({
                "matched": True, "person_name": "张三", "mobile": "13900000000",
                "evidence_quote": "张三 13900000000", "confidence": 0.9, "reason": "同段出现",
            }, ensure_ascii=False),
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "model": "deepseek-flash",
            "provider": "deepseek",
            "billing": {"raw_credit_cost": 0.01, "credit_cost": 0.1, "balance_after": 99.9},
        })

    class _MockGateway(cli_main.ProxyLLMGateway):
        def __init__(self, server_url, access_token):
            super().__init__(server_url, access_token)
            self._client = httpx.Client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(cli_main, "ProxyLLMGateway", _MockGateway)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload, ensure_ascii=False)))

    code = asyncio.run(cli_main.cmd_llm_judge(argparse.Namespace(server_url=None)))
    return code, requests, capsys.readouterr().out


def test_request_carries_association_and_purpose_with_unchanged_billing_params(
    cli_main, monkeypatch, capsys,
):
    """请求体同时带协会名与计费段名称；max_tokens=2500、temperature=0，
    除网关协议字段外无其他键混入（计费金额全部由服务端决定）。"""
    import runtime.llm_judge as judge
    from src.services.association_billing_stage import WECHAT_MOBILE_JUDGE

    code, requests, out = _run_cmd(cli_main, monkeypatch, capsys, {
        "association_name": "测试协会",
        "person_name": "张三",
        "text": "张三 13900000000",
    })

    assert code == 0
    assert len(requests) == 1
    body = requests[0]
    assert body["association"] == "测试协会"
    assert body["purpose"] == WECHAT_MOBILE_JUDGE
    assert body["max_tokens"] == judge.JUDGE_MAX_TOKENS == 2500
    assert body["temperature"] == 0
    # 网关请求体只含协议字段；计费参数（如 credit_cost_override）不属于请求契约
    assert set(body) == {"messages", "temperature", "max_tokens", "purpose", "association"}
    # stdout 恰好一行合法 judge JSON
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])["matched"] is True


def test_missing_association_name_fails_before_any_http_request(cli_main, monkeypatch, capsys):
    """payload 缺 association_name 键：run_judge 的必填校验前置（ValueError →
    退出码 2、stderr judge_failed:ValueError），不会发出任何无协会名的 HTTP 请求。"""
    code, requests, _out = _run_cmd(cli_main, monkeypatch, capsys, {
        "person_name": "张三",
        "text": "张三 13900000000",
    })

    assert code == 2
    assert requests == []
