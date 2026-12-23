# 企微当前会话实验归档与启用计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
| --- | --- | --- | --- |
| Phase 1 | 验证并归档实验源码 | ✅ 完成（2026-12-04） | 原稿临时叠加通过 525 项 CLI 测试和 21 项 Python 测试。正式暂存的 88 个文件与基线一致，MCP 仍为原 17 个工具。 |
| Phase 2 | 发送前优先核对实时 ID | ✅ 完成（2026-12-17） | 154 项 Node/PowerShell、3 项 Python 通过。修复媒体草稿清理和微信联系人回退误拒，独测及复审通过。真机 6 个会话核对一致，未实发、未打包。 |
| Phase 3 | 聊天页锚点链备用驱动 | ✅ 完成（2026-12-22，分支 `dev/wecom-chat-views`，未启用） | 单测 26 项通过（容器 24 过 2 跳过，宿主机全过）；独立验证 47 项探针通过、评审无 P0/P1，两处 P2 已修复并复核；真机只读实测主窗口、独立窗口、单聊名称与四类失败路径一致。未注册、未接入发送核对。 |

## Phase 3 聊天页锚点链备用驱动

[P74](../design/wecom/wecom-current-session-memory-probe-design.md#p74-窗口会话核对)停用进程会话读数后，[2026-12-22 实验](../research/wecom-current-session-detection-research.md#18-2026-12-22-聊天页锚点链稳定性实验)找到与聊天窗口绑定的 `InstantMessaging` 对象链。按[设计](../design/wecom/wecom-current-session-memory-probe-design.md#2026-12-22-聊天页锚点链备用驱动)在实验目录新增驱动 `drivers/py/wecom_chat_views.py` 与合成内存单测。驱动不进入正式 CLI，不注册，不随包交付，不接入发送核对。

- 先写单测并确认驱动不存在时失败，实现后通过。
- 本机对在线企微只读运行，核对主窗口群聊、独立聊天窗口、单聊名称解析，以及非企微进程、企微子进程、无效 PID、参数错误四类失败路径。
- 遗留：企微重启、锁屏与睡眠、切换账号、过夜、其他机器与版本、并发来信、最小化均未验证。启用须另立设计。

## 已归档内容

[实验目录](../../clients/experiments/wecom-current-session-probe/README.md)保留原驱动、CLI 包装、两份测试和入口补丁。Phase 2 在正式企微 CLI 内使用精简的 ID 比对驱动，复用现有插件内 Python 和驱动打包路径。原实验命令、名称解析与工具注册保持隔离。

## 验证范围

- 真机通过已登录的主窗口切换群聊和单聊，在写入正文之前结束。独立核对标题，记录首次、缓存命中和失效恢复耗时。相同名称配错误 ID 时应在输入前拒绝，模拟驱动不可用时应核对标题。
- 沿[共同契约](../system/runner-desktop-runtime-integration-contract.md)和[客户端输入规范](../guides/development/desktop-client-operation-reliability.md)核对发送、草稿、提及和回执回归。图片和文件复用空草稿检查，已有草稿退出。其他版本、账号切换和多窗口等未完成的真机项单列。
- [真机记录及未验证项](../research/wecom-current-session-detection-research.md#12-2026-12-17-发送驱动接入后的真机对照)。Windows 构建、版本加载、21 个 PowerShell 脚本解析通过。13 个测试文件 154 项通过，回修后重新跑受影响的 11 项，其余复用。探针 3 项分别在开发及便携 Python 环境通过。未改动 Runtime、服务端、计费和协议。
