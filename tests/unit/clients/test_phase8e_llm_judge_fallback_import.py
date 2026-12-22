"""Phase 8e 复验：runtime/llm_judge 的 purpose 传参与开发期回退导入路径。

P1 修复复验（独立断言，不依赖 test_llm_judge_dev_entry_import.py）：
- run_judge 显式传入带 accepts_billing_purpose 标记的网关：首次与重试两次
  chat 都收到 purpose == 「协会信息收集·微信搜一搜判断联系电话」。
- run_judge 传入无标记网关（如项目 llm_gateway）：chat 不收到 purpose。
- 开发期环境（sys.path 只有 CLI 根 + 站点包、src.*/runtime.* 缓存已清）下
  run_judge(payload, gateway=None) 走通回退分支：函数内 import src.* 发生在
  仓库根加入 sys.path 之后，不抛 ModuleNotFoundError。
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_ROOT = REPO_ROOT / "clients" / "association-client-cli"

_JUDGE_OK = json.dumps(
    {
        "matched": True,
        "person_name": "张三",
        "mobile": "13900000000",
        "evidence_quote": "张三 13900000000",
        "confidence": 0.9,
        "reason": "号码与姓名同段出现且归属明确",
    },
    ensure_ascii=False,
)


def _payload():
    return {"association_name": "测试协会", "person_name": "张三", "text": "张三 13900000000"}


class _MarkedGateway:
    """带 accepts_billing_purpose 标记的假网关：记录每次 purpose。"""

    accepts_billing_purpose = True

    def __init__(self, contents):
        self.contents = list(contents)
        self.purposes: list = []

    async def chat(self, **kwargs):
        self.purposes.append(kwargs.get("purpose"))
        if len(self.contents) > 1:
            return {"content": self.contents.pop(0)}
        return {"content": self.contents[0]}


class _PlainGateway:
    """无标记网关：记录每次 chat kwargs（不应收到 purpose）。"""

    def __init__(self):
        self.kwargs_seen: list = []

    async def chat(self, **kwargs):
        self.kwargs_seen.append(kwargs)
        return {"content": _JUDGE_OK}


def _load_judge(monkeypatch):
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("runtime.llm_judge", None)
    import runtime.llm_judge as judge

    yield judge
    sys.modules.pop("runtime.llm_judge", None)


@pytest.mark.asyncio
async def test_run_judge_marked_gateway_gets_purpose_on_both_calls(monkeypatch):
    """首次输出不合法 JSON 后重试：两次 chat 的 purpose 都是「微信搜一搜判断联系电话」。"""
    judge = next(_load_judge(monkeypatch))
    gateway = _MarkedGateway(["这不是JSON", _JUDGE_OK])

    result = await judge.run_judge(_payload(), gateway=gateway)

    assert result["matched"] is True
    assert result["mobile"] == "13900000000"
    from src.services.association_billing_stage import WECHAT_MOBILE_JUDGE

    assert gateway.purposes == [WECHAT_MOBILE_JUDGE, WECHAT_MOBILE_JUDGE]


@pytest.mark.asyncio
async def test_run_judge_plain_gateway_receives_no_purpose(monkeypatch):
    """无标记网关（项目 llm_gateway 那类）：purpose 不进入 chat kwargs，
    不会被转给模型提供商。"""
    judge = next(_load_judge(monkeypatch))
    gateway = _PlainGateway()

    result = await judge.run_judge(_payload(), gateway=gateway)

    assert result["matched"] is True
    assert len(gateway.kwargs_seen) == 1
    assert "purpose" not in gateway.kwargs_seen[0]


def _site_paths_only():
    return [
        entry for entry in list(sys.path)
        if "site-packages" in entry or "dist-packages" in entry
    ]


def _src_and_runtime_names():
    return [
        name for name in list(sys.modules)
        if name == "src" or name.startswith("src.")
        or name == "runtime" or name.startswith("runtime.")
    ]


@pytest.mark.asyncio
async def test_run_judge_none_gateway_works_in_dev_entry_environment(monkeypatch):
    """开发期环境（sys.path 无仓库根）下 gateway=None：回退分支把仓库根加进
    sys.path 之后才函数内 import src.*，全程不抛 ModuleNotFoundError。

    src.llm.gateway 用预置桩模块顶替（避免真实网关因无 Key 报错），
    桩里的 llm_gateway 返回合法判定 JSON。"""
    from src.services import association_billing_stage as real_billing

    saved_path = list(sys.path)
    saved_modules = {name: sys.modules[name] for name in _src_and_runtime_names()}

    class _FallbackGateway:
        def __init__(self):
            self.called = 0

        async def chat(self, **kwargs):
            self.called += 1
            return {"content": _JUDGE_OK}

    fallback = _FallbackGateway()
    mod_src = types.ModuleType("src")
    mod_llm = types.ModuleType("src.llm")
    mod_gateway = types.ModuleType("src.llm.gateway")
    mod_gateway.llm_gateway = fallback
    mod_services = types.ModuleType("src.services")
    mod_billing = types.ModuleType("src.services.association_billing_stage")
    mod_billing.WECHAT_MOBILE_JUDGE = real_billing.WECHAT_MOBILE_JUDGE
    mod_billing.billing_chat_kwargs = real_billing.billing_chat_kwargs

    # 模拟开发期包装入口：sys.path 只剩 CLI 根 + 站点包，无仓库根、无 cwd
    sys.path[:] = [str(CLI_ROOT), *_site_paths_only()]
    for name in _src_and_runtime_names():
        del sys.modules[name]
    sys.modules.update({
        "src": mod_src,
        "src.llm": mod_llm,
        "src.llm.gateway": mod_gateway,
        "src.services": mod_services,
        "src.services.association_billing_stage": mod_billing,
    })
    try:
        import runtime.llm_judge as judge

        result = await judge.run_judge(_payload(), gateway=None)

        assert result["matched"] is True
        assert fallback.called == 1  # 回退网关确实被调用了一次（首次即合法，无重试）
        assert str(REPO_ROOT) in sys.path  # 回退分支已把仓库根加进 sys.path
    finally:
        sys.path[:] = saved_path
        for name in _src_and_runtime_names():
            del sys.modules[name]
        sys.modules.update(saved_modules)
