# 企业微信当前会话实验归档

这里保存原始实验驱动、CLI 包装、测试和入口补丁。子路径与原先相对于企微 CLI 的路径一致。正式企微 CLI 的 TypeScript 编译、Provider 打包、MCP 工具表和 Runtime 派发入口都不引用这里的文件。

| 文件 | 内容 |
| --- | --- |
| [驱动](drivers/py/wecom_current_session.py) | 原只读实验驱动 |
| [命令包装](src/cli/commands/currentSession.ts) | 原 CLI 参数和结果包装 |
| [CLI 测试](tests/current-session-command.test.ts) · [Python 测试](tests/py/test_wecom_current_session.py) | 原测试及合成数据 |
| [CLI 入口补丁](cli-index.patch) | 原手动命令分支，作为恢复参考保留 |

未来获准启用时，在独立开发分支复核当时适用的版本、会话身份和失败恢复，再决定恢复原入口或采用新接线。恢复工作按[开发计划](../../../docs/plans/plan-wecom-current-session-probe.md)和[设计](../../../docs/design/wecom/wecom-current-session-memory-probe-design.md#11-已知限制与启用前待办)执行。
