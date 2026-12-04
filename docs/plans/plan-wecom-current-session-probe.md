# 企微当前会话实验归档与启用计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
| --- | --- | --- | --- |
| Phase 1 | 验证并归档实验源码 | ✅ 完成（2026-12-04） | 原稿临时叠加通过 525 项 CLI 测试和 21 项 Python 测试。正式暂存的 88 个文件与基线一致，MCP 仍为原 17 个工具。 |
| Phase 2 | 评估并启用 | 📋 待开发 | 获得明确启用授权后，再核对客户端版本、行为和接线方案。 |

## 已归档内容

[实验目录](../../clients/experiments/wecom-current-session-probe/README.md)保留原驱动、CLI 包装、两份测试和入口补丁。正式企微 CLI、打包资产、工具清单和 Runtime 路径沿用合并前的实现。

## 启用前核对

- 在独立开发分支恢复或调整入口，重新验证版本、普通单聊、备注名、多窗口、账号切换以及企微重启后的会话身份。ID、名称和证据不明确时沿原功能保留可验证的标题核对。 [设计限制](../design/wecom/wecom-current-session-memory-probe-design.md#11-已知限制与启用前待办)
- 若需要接入标题校验或 Runtime，先补设计、能力边界和兼容验证。沿[共同契约](../system/runner-desktop-runtime-integration-contract.md)和[客户端输入规范](../guides/development/desktop-client-operation-reliability.md)走独测、评审和验包。覆盖原发送、选会话、标定与回执，在获授权前维持归档状态。
