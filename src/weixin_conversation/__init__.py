"""微信会话任务场景（weixin.conversation.v1，C1 骨架）。

场景适配器（compile_operations/authorize 等）在 C3 接底座执行时注册；C1 只
交付会话绑定骨架（pending → verified 仅接受受信 Provider 真机证据）与场景常量。

2026-12-24 起，本功能原执行端（Windows 微信 CLI `clients/weixin-cli` 及其
Runtime 插件）已删除，个人微信以 `wechat_rpa` 为准。本模块暂无可用执行端，
保留待接入 `wechat_rpa_connector`，见 docs/plans/plan-weixin-cli-removal.md。
"""
