"""cmd_collect 浏览器不可用时的批次失败行为单测。

浏览器探测失败（没装 Chrome/Edge、调试端口被占用）时批次必须明确失败：
emit session_fatal 的 error 事件、退出码 1，不再静默继续跑批次（此前仅打
WARNING 继续，官网采集被跳过、积分照扣）。前端按 cliRunner.ts 的 error 事件
+ close 退出码处理，与现有 NOT_ACTIVATED 分支同构。

通过 monkeypatch.syspath_prepend 加载真实 main 模块；ensure_wenxin_browser、
enricher、providers、事件输出全部 mock，全程无真实浏览器与网络。
"""

import argparse
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)

BROWSER_NOT_FOUND_MESSAGE = (
    "未找到可用的浏览器。打开文心和协会官网都需要浏览器，"
    "请安装 Google Chrome 或 Microsoft Edge 后重新运行。"
)
BROWSER_NOT_READY_MESSAGE = (
    "浏览器已启动但调试端口未就绪，可能被其他程序占用或被系统策略禁用。"
    "请关闭本工具后重试，仍不行请重启电脑。"
)


@pytest.fixture()
def cli_main_module(monkeypatch):
    """加载真实 CLI main 模块。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("main", None)
    import main as cli_main

    yield cli_main
    sys.modules.pop("main", None)


@pytest.fixture()
def cli_harness(cli_main_module, monkeypatch):
    """mock cmd_collect 的公共依赖：token、余额、providers、事件输出。"""
    import src.services.association_enrichment_providers as providers_module

    events = {"error": [], "log": [], "start": [], "complete": []}

    monkeypatch.setattr(
        cli_main_module,
        "emit_error",
        lambda **kwargs: events["error"].append(kwargs),
    )
    monkeypatch.setattr(
        cli_main_module,
        "emit_log",
        lambda level, message, **kwargs: events["log"].append((level, message)),
    )
    monkeypatch.setattr(
        cli_main_module,
        "emit_start",
        lambda *args, **kwargs: events["start"].append(args),
    )
    monkeypatch.setattr(
        cli_main_module,
        "emit_complete",
        lambda **kwargs: events["complete"].append(kwargs),
    )
    monkeypatch.setattr(cli_main_module, "get_access_token", lambda: "token")
    monkeypatch.setattr(cli_main_module, "_query_balance", lambda *_a, **_k: None)

    class FakeProviders:
        def __init__(self, **_kwargs):
            # cmd_collect 把这些 provider 注入 enricher；成功用例需要属性存在
            self.collect_official_profile = None
            self.search_profile = None
            self.wechat_mobile = None
            self.wechat_search_leader_name = None
            self.wenxin_search_secretary_mobile = None

    monkeypatch.setattr(providers_module, "ProjectAssociationProviders", FakeProviders)

    def fake_parse_association_input(**_kwargs):
        return ["协会一"]

    import src.services.association_batch_enrichment as batch_module

    monkeypatch.setattr(
        batch_module, "parse_association_input", fake_parse_association_input
    )
    return cli_main_module, events, monkeypatch


def _collect_args(tmp_path):
    return argparse.Namespace(
        associations=["协会一"],
        input=None,
        output=str(tmp_path / "out.xlsx"),
        server_url="http://test-server",
        no_wechat=False,
    )


def _forbid_enricher(monkeypatch):
    import src.services.association_batch_enrichment as batch_module

    def _no_enricher(**_kwargs):
        pytest.fail("浏览器不可用时不应构造 enricher")

    monkeypatch.setattr(batch_module, "AssociationBatchEnricher", _no_enricher)


@pytest.mark.asyncio
async def test_cmd_collect_fails_batch_when_browser_not_found(cli_harness, tmp_path):
    cli_main, events, monkeypatch = cli_harness

    async def failing_browser():
        raise RuntimeError(
            "BROWSER_NOT_FOUND: 未找到 Google Chrome 或 Microsoft Edge 浏览器"
        )

    monkeypatch.setattr(
        "runtime.wenxin_browser.ensure_wenxin_browser", failing_browser
    )
    _forbid_enricher(monkeypatch)

    result = await cli_main.cmd_collect(_collect_args(tmp_path))

    assert result == 1
    assert len(events["error"]) == 1
    error = events["error"][0]
    assert error["association"] == ""
    assert error["error_code"] == "BROWSER_NOT_FOUND"
    assert error["message"] == BROWSER_NOT_FOUND_MESSAGE
    assert error["session_fatal"] is True
    assert events["complete"] == []


@pytest.mark.asyncio
async def test_cmd_collect_fails_batch_when_debug_port_not_ready(
    cli_harness, tmp_path
):
    cli_main, events, monkeypatch = cli_harness

    async def not_ready():
        raise RuntimeError(
            "WENXIN_BROWSER_NOT_READY: http://localhost:9333 未在 15s 内就绪"
        )

    monkeypatch.setattr("runtime.wenxin_browser.ensure_wenxin_browser", not_ready)
    _forbid_enricher(monkeypatch)

    result = await cli_main.cmd_collect(_collect_args(tmp_path))

    assert result == 1
    error = events["error"][0]
    assert error["error_code"] == "WENXIN_BROWSER_NOT_READY"
    assert error["message"] == BROWSER_NOT_READY_MESSAGE
    assert error["session_fatal"] is True


@pytest.mark.asyncio
async def test_cmd_collect_unexpected_browser_error_uses_stable_code(
    cli_harness, tmp_path
):
    """不带「CODE: 文案」前缀的意外异常：错误码用稳定的
    WENXIN_BROWSER_UNAVAILABLE，原始文本附在文案里（码与文案不脱节）。"""
    cli_main, events, monkeypatch = cli_harness

    async def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr("runtime.wenxin_browser.ensure_wenxin_browser", broken)
    _forbid_enricher(monkeypatch)

    result = await cli_main.cmd_collect(_collect_args(tmp_path))

    assert result == 1
    error = events["error"][0]
    assert error["error_code"] == "WENXIN_BROWSER_UNAVAILABLE"
    assert error["message"] == "浏览器启动失败：boom"
    assert error["session_fatal"] is True


@pytest.mark.asyncio
async def test_cmd_collect_success_keeps_ready_log_and_runs_batch(
    cli_harness, tmp_path
):
    """浏览器就绪：INFO 日志保留（地址用专用端口常量），批次正常继续。"""
    from src.services.association_batch_enrichment import (
        AssociationBatchResult,
        AssociationEnrichmentRow,
    )
    from src.services.association_browser_endpoint import CDP_URL

    cli_main, events, monkeypatch = cli_harness
    import src.services.association_batch_enrichment as batch_module

    async def ready_browser():
        return CDP_URL

    monkeypatch.setattr("runtime.wenxin_browser.ensure_wenxin_browser", ready_browser)

    class FakeEnricher:
        def __init__(self, **_kwargs):
            self.calls = []

        async def enrich_many(self, names, partial_path=None):
            self.calls.append(list(names))
            return AssociationBatchResult(
                [
                    AssociationEnrichmentRow(
                        association_name=names[0], processing_status="complete"
                    )
                ]
            )

    enrichers = []

    def make_enricher(**kwargs):
        enricher = FakeEnricher(**kwargs)
        enrichers.append(enricher)
        return enricher

    monkeypatch.setattr(batch_module, "AssociationBatchEnricher", make_enricher)
    monkeypatch.setattr(
        batch_module, "write_enrichment_workbook", lambda rows, output: output
    )

    result = await cli_main.cmd_collect(_collect_args(tmp_path))

    assert result == 0
    assert enrichers[0].calls == [["协会一"]]
    assert any(
        level == "INFO" and f"文心采集浏览器已就绪({CDP_URL})" in message
        for level, message in events["log"]
    )
