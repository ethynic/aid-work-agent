"""客户端 CLI 批次熔断提示文案（纯函数）的单元测试。

通过 monkeypatch.syspath_prepend 把 clients/association-client-cli 加入
sys.path，加载真实 main 模块；只测文案拼装，不启动采集。
"""

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


@pytest.fixture()
def cli_main_module(monkeypatch):
    """加载真实 CLI main 模块（含待测的熔断文案纯函数）。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("main", None)
    import main as cli_main

    yield cli_main
    sys.modules.pop("main", None)


class TestAbortErrorMessage:
    def test_credit_guard_reason_mentions_recharge(self, cli_main_module):
        message = cli_main_module._abort_error_message(
            "credit_guard", "NO_CREDIT", ["协会一", "协会二"]
        )
        assert message == (
            "余额不足，批次已停止（NO_CREDIT），"
            "未处理协会：协会一、协会二；充值后重新运行即可继续"
        )

    def test_session_error_reason_is_generic(self, cli_main_module):
        message = cli_main_module._abort_error_message(
            "session_error", "FOREGROUND_LOST", ["协会三"]
        )
        assert message == (
            "批次已停止（FOREGROUND_LOST），"
            "未处理协会：协会三；重新运行即可继续"
        )

    def test_missing_reason_falls_back_to_generic(self, cli_main_module):
        message = cli_main_module._abort_error_message(
            None, "BATCH_ABORTED", ["协会四"]
        )
        assert message == (
            "批次已停止（BATCH_ABORTED），"
            "未处理协会：协会四；重新运行即可继续"
        )

    def test_empty_remaining_list_reports_none(self, cli_main_module):
        message = cli_main_module._abort_error_message("credit_guard", "NO_CREDIT", [])
        assert "未处理协会：无" in message
        assert message.endswith("充值后重新运行即可继续")

    def test_empty_remaining_list_generic_reason(self, cli_main_module):
        message = cli_main_module._abort_error_message(
            "session_error", "FOREGROUND_LOST", []
        )
        assert "未处理协会：无" in message
        assert message.endswith("重新运行即可继续")
