# 企微当前会话实验归档与启用计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
| --- | --- | --- | --- |
| Phase 1 | 验证并归档实验源码 | ✅ 完成（2026-12-04） | 原稿临时叠加通过 525 项 CLI 测试和 21 项 Python 测试。正式暂存的 88 个文件与基线一致，MCP 仍为原 17 个工具。 |
| Phase 2 | 发送前优先核对实时 ID | ✅ 完成（2026-12-17） | 154 项 Node/PowerShell、3 项 Python 通过。修复媒体草稿清理和微信联系人回退误拒，独测及复审通过。真机 6 个会话核对一致，未实发、未打包。 |

## 已归档内容

[实验目录](../../clients/experiments/wecom-current-session-probe/README.md)保留原驱动、CLI 包装、两份测试和入口补丁。Phase 2 在正式企微 CLI 内使用精简的 ID 比对驱动，复用现有插件内 Python 和驱动打包路径。原实验命令、名称解析与工具注册保持隔离。

## 验证范围

- 真机通过已登录的主窗口切换群聊和单聊，在写入正文之前结束。独立核对标题，记录首次、缓存命中和失效恢复耗时。相同名称配错误 ID 时应在输入前拒绝，模拟驱动不可用时应核对标题。
- 沿[共同契约](../system/runner-desktop-runtime-integration-contract.md)和[客户端输入规范](../guides/development/desktop-client-operation-reliability.md)核对发送、草稿、提及和回执回归。图片和文件复用空草稿检查，已有草稿退出。其他版本、账号切换和多窗口等未完成的真机项单列。
- [真机记录及未验证项](../research/wecom-current-session-detection-research.md#12-2026-12-17-发送驱动接入后的真机对照)。Windows 构建、版本加载、21 个 PowerShell 脚本解析通过。13 个测试文件 154 项通过，回修后重新跑受影响的 11 项，其余复用。探针 3 项分别在开发及便携 Python 环境通过。未改动 Runtime、服务端、计费和协议。
