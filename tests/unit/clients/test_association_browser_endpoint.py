"""协会专用调试端口常量（9333）的一致性单测。

9222 与 BOSS 简历助手（clients/boss-resume-assistant，--remote-debugging-port=9222）
的调试浏览器同端口，同机运行时协会客户端会借用对方的浏览器。所有连接 CDP
的使用方必须引用 src/services/association_browser_endpoint.py 的同一常量。
"""

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


def _load_runtime_module(monkeypatch, name):
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    for module_name in (name, "runtime"):
        sys.modules.pop(module_name, None)
    module = __import__(name, fromlist=[""])
    yield module
    for module_name in (name, "runtime"):
        sys.modules.pop(module_name, None)


@pytest.fixture()
def browser_module(monkeypatch):
    yield from _load_runtime_module(monkeypatch, "runtime.wenxin_browser")


@pytest.fixture()
def collector_module(monkeypatch):
    yield from _load_runtime_module(monkeypatch, "runtime.wenxin_collector")


def test_endpoint_constants_are_dedicated_port():
    from src.services.association_browser_endpoint import CDP_PORT, CDP_URL

    assert CDP_PORT == 9333
    assert CDP_URL == "http://localhost:9333"


def test_wenxin_browser_reuses_endpoint_constant(browser_module):
    from src.services.association_browser_endpoint import CDP_PORT, CDP_URL

    assert browser_module.CDP_URL is CDP_URL
    assert browser_module.CDP_PORT is CDP_PORT


def test_wenxin_collector_reuses_endpoint_constant(collector_module):
    from src.services.association_browser_endpoint import CDP_URL

    assert collector_module.CDP_URL is CDP_URL


def test_cdp_connect_sites_use_endpoint_constant():
    """两个 connect_over_cdp 调用点不得再出现 localhost:9222 字面量。"""
    from src.services.association_browser_endpoint import CDP_URL

    import src.services.official_site_browser_collector as browser_collector
    import src.services.official_site_leadership_search as leadership_search

    for module in (browser_collector, leadership_search):
        source = module.__file__
        with open(source, encoding="utf-8") as fh:
            text = fh.read()
        assert "localhost:9222" not in text
        assert "connect_over_cdp(CDP_URL)" in text
