"""客户端 runtime/llm_judge 的座机语义提示词与 6 字段协议单元测试。

通过 monkeypatch.syspath_prepend 加载 clients/association-client-cli/runtime/llm_judge，
并与 clients/wechat-souyisou-rpa/scripts/llm_judge.py 的自包含副本比对指令常量。
"""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)
RPA_JUDGE_PATH = (
    Path(__file__).resolve().parents[3]
    / "clients" / "wechat-souyisou-rpa" / "scripts" / "llm_judge.py"
)


@pytest.fixture()
def cli_judge_module(monkeypatch):
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    sys.modules.pop("runtime.llm_judge", None)
    import runtime.llm_judge as judge

    yield judge
    sys.modules.pop("runtime.llm_judge", None)


def _load_rpa_judge_module():
    spec = importlib.util.spec_from_file_location(
        "wechat_llm_judge_instructions", RPA_JUDGE_PATH
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


class _CaptureGateway:
    def __init__(self, content):
        self.content = content
        self.kwargs = None

    async def chat(self, **kwargs):
        self.kwargs = kwargs
        return {"content": self.content}


def test_runtime_and_rpa_judge_instructions_are_identical(cli_judge_module):
    """两份 judge 脚本的指令提示词常量必须逐字相同（单源约束）。"""
    rpa_module = _load_rpa_judge_module()

    assert cli_judge_module.JUDGE_INSTRUCTIONS
    assert (
        cli_judge_module.JUDGE_INSTRUCTIONS == rpa_module.JUDGE_INSTRUCTIONS
    )


def test_judge_prompt_contains_landline_rules_and_mobile_priority(
    cli_judge_module,
):
    gateway = _CaptureGateway(json.dumps({
        "matched": False, "person_name": "", "mobile": "",
        "evidence_quote": "", "confidence": 0.1, "reason": "none",
    }))

    asyncio.run(cli_judge_module.run_judge(
        {
            "association_name": "测试协会",
            "person_name": "王承展",
            "text": "秘书处电话 010-12345678",
        },
        gateway,
    ))

    prompt = gateway.kwargs["messages"][1]["content"]
    assert "座机" in prompt
    assert "带区号的固定电话" in prompt
    assert "同时有可用手机号和座机时" in prompt
    assert "必须返回手机号" in prompt
    assert "传真号码" in prompt
    assert "400/800" in prompt
    assert "协会总机" in prompt
    # 联系人组规则保持真机调过的原句（多人共用或同时服务其他人）
    assert "即使该号码为多人共用或同时服务其他人" in prompt


def test_judge_accepts_landline_in_mobile_field_with_unchanged_protocol(
    cli_judge_module,
):
    """座机也放在 mobile 字段返回：6 字段协议不变，命中结果原样透传。"""
    expected = {
        "matched": True,
        "person_name": "王承展",
        "mobile": "010-12345678",
        "evidence_quote": "秘书处电话 010-12345678，联系人王承展",
        "confidence": 0.9,
        "reason": "座机归属秘书处，含目标人所在部门",
    }
    gateway = _CaptureGateway(json.dumps(expected, ensure_ascii=False))

    import asyncio

    result = asyncio.run(cli_judge_module.run_judge(
        {
            "association_name": "测试协会",
            "person_name": "王承展",
            "text": expected["evidence_quote"],
        },
        gateway,
    ))

    assert result == expected
    assert gateway.kwargs["temperature"] == 0
