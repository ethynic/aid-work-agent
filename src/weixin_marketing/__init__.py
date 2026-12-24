"""微信营销自动化场景模块（P2-A，宪章 R39-R48）

仅承载微信任务/版本、内容包、账号/群绑定、触发配置与场景授权；
执行链（subject/schedule/occurrence/run/delivery/attempt/permit/quota/outbox）
复用 src/desktop_automation 与 src/local_tools 底座，经 TrustedAdapterRegistry
注册 weixin.fixed_content.v1 适配器（registration.ensure_registered，enabled 门控）。

惰性 __init__：任何子模块 import 不触发副作用（不建表、不注册适配器、不拉起调度）。

2026-12-24 起，本功能原执行端（Windows 微信 CLI `clients/weixin-cli` 及其
Runtime 插件）已删除，个人微信以 `wechat_rpa` 为准。本模块暂无可用执行端，
保留待接入 `wechat_rpa_connector`，见 docs/plans/plan-weixin-cli-removal.md。
"""

from typing import Any


def __getattr__(name: str) -> Any:
    if name == "SCENARIO_KEY":
        from src.weixin_marketing.constants import SCENARIO_KEY

        return SCENARIO_KEY
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["SCENARIO_KEY"]
