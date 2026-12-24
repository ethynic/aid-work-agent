"""微信营销自动化聊天工具模块（P3-B，R54③/R56）

2026-12-24 起，本功能原执行端（Windows 微信 CLI `clients/weixin-cli` 及其
Runtime 插件）已删除，个人微信以 `wechat_rpa` 为准。本模块暂无可用执行端，
保留待接入 `wechat_rpa_connector`，见 docs/plans/plan-weixin-cli-removal.md。
"""

from .weixin_automation_tools import (
    WeixinAutomationManageTool,
    WeixinAutomationPrepareTool,
    WeixinAutomationPublishTool,
)

__all__ = [
    "WeixinAutomationPrepareTool",
    "WeixinAutomationPublishTool",
    "WeixinAutomationManageTool",
]
