"""CLI 隐藏子命令 self-check 的单元测试（打包门禁用）。

self-check 从 stdin 读模块名 JSON 数组逐个导入，并启动一次 Playwright 驱动
（不起浏览器），stdout 只输出一行 JSON。这里 monkeypatch 导入失败与
Playwright 驱动，不联网、不读激活配置。
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import sys
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


@pytest.fixture()
def cli_main_module(monkeypatch):
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("main", None)
    import main as cli_main

    yield cli_main
    sys.modules.pop("main", None)


def _run_cmd(cli_main_module, monkeypatch, capsys, stdin_names):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin_names)))
    exit_code = asyncio.run(cli_main_module.cmd_self_check())
    out = capsys.readouterr().out
    return exit_code, json.loads(out.strip().splitlines()[-1]), out


def _run_main_entry(cli_main_module, monkeypatch, capsys, stdin_names):
    """以真实入口调用 main()：argv 首参 self-check，stdin 传模块名 JSON 数组。"""
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(stdin_names)))
    monkeypatch.setattr(sys, "argv", ["association-cli", "self-check"])
    exit_code = cli_main_module.main()
    out = capsys.readouterr().out
    return exit_code, json.loads(out.strip().splitlines()[-1]), out


def _stub_playwright_module(monkeypatch, *, start_raises: Exception | None = None):
    """伪造 playwright.async_api（不起真实驱动进程）。"""
    driver = types.SimpleNamespace(
        stop=lambda: asyncio.sleep(0),
    )
    if start_raises is None:
        ctx = types.SimpleNamespace(
            start=lambda: asyncio.sleep(0, result=driver),
        )
    else:
        def _start():
            raise start_raises
        ctx = types.SimpleNamespace(start=_start)
    factory = types.SimpleNamespace(async_playwright=lambda: ctx)
    module = types.ModuleType("playwright.async_api")
    module.async_playwright = factory.async_playwright
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.async_api", module)


class TestSelfCheck:
    def test_module_import_failure_reported_exit_1(
        self, cli_main_module, monkeypatch, capsys
    ):
        original = importlib.import_module

        def stub_import(name, *args, **kwargs):
            if name == "src.services.nonexistent_gate_module":
                raise ImportError("No module named 'src.services.nonexistent_gate_module'")
            return original(name, *args, **kwargs)

        monkeypatch.setattr(importlib, "import_module", stub_import)
        _stub_playwright_module(monkeypatch)

        exit_code, payload, _ = _run_cmd(
            cli_main_module, monkeypatch, capsys,
            ["json", "src.services.nonexistent_gate_module"],
        )
        assert exit_code == 1
        assert payload["ok"] is False
        assert payload["failed"] == [
            {
                "module": "src.services.nonexistent_gate_module",
                "error": "ImportError: No module named "
                         "'src.services.nonexistent_gate_module'",
            }
        ]
        assert payload["playwright"] == "ok"

    def test_all_success_exit_0(self, cli_main_module, monkeypatch, capsys):
        _stub_playwright_module(monkeypatch)
        exit_code, payload, _ = _run_cmd(
            cli_main_module, monkeypatch, capsys, ["json", "httpx"]
        )
        assert exit_code == 0
        assert payload == {"ok": True, "failed": [], "playwright": "ok"}

    def test_playwright_driver_failure_reported(
        self, cli_main_module, monkeypatch, capsys
    ):
        _stub_playwright_module(
            monkeypatch, start_raises=RuntimeError("driver not found")
        )
        exit_code, payload, _ = _run_cmd(
            cli_main_module, monkeypatch, capsys, ["json"]
        )
        assert exit_code == 1
        assert payload["ok"] is False
        assert payload["playwright"] == "RuntimeError: driver not found"
        assert payload["failed"] == []

    def test_single_line_json_on_stdout(self, cli_main_module, monkeypatch, capsys):
        _stub_playwright_module(monkeypatch)
        _, _, out = _run_cmd(cli_main_module, monkeypatch, capsys, ["json"])
        assert len(out.strip().splitlines()) == 1

    def test_self_check_hidden_from_help(self, cli_main_module):
        # self-check 不登记进子命令列表：--help 输出整体不得出现
        # （help=argparse.SUPPRESS 在部分 Python 版本会显示 ==SUPPRESS== 行并列入 choices）
        parser = cli_main_module.build_parser()
        assert "self-check" not in parser.format_help()

    def test_entry_success_exit_0(self, cli_main_module, monkeypatch, capsys):
        """入口级：argv 首参 self-check 直接进门禁分支，不走子命令解析。"""
        _stub_playwright_module(monkeypatch)
        exit_code, payload, out = _run_main_entry(
            cli_main_module, monkeypatch, capsys, ["json", "httpx"]
        )
        assert exit_code == 0
        assert payload == {"ok": True, "failed": [], "playwright": "ok"}
        assert len(out.strip().splitlines()) == 1

    def test_entry_import_failure_exit_1(self, cli_main_module, monkeypatch, capsys):
        original = importlib.import_module

        def stub_import(name, *args, **kwargs):
            if name == "src.services.nonexistent_gate_module":
                raise ImportError(
                    "No module named 'src.services.nonexistent_gate_module'"
                )
            return original(name, *args, **kwargs)

        monkeypatch.setattr(importlib, "import_module", stub_import)
        _stub_playwright_module(monkeypatch)
        exit_code, payload, _ = _run_main_entry(
            cli_main_module, monkeypatch, capsys,
            ["json", "src.services.nonexistent_gate_module"],
        )
        assert exit_code == 1
        assert payload["ok"] is False
        assert payload["failed"] == [
            {
                "module": "src.services.nonexistent_gate_module",
                "error": "ImportError: No module named "
                         "'src.services.nonexistent_gate_module'",
            }
        ]
