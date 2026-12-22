# 企业微信当前会话实验归档

这里保存备用驱动、原始实验记录和入口补丁。子路径与原先相对于企微 CLI 的路径一致。正式企微 CLI 的 TypeScript 编译、Provider 打包、MCP 工具表和 Runtime 派发入口都不引用这里的文件，驱动不随插件包交付。

## 备用驱动：聊天页锚点链

[驱动](drivers/py/wecom_chat_views.py)按聊天页对象读取每个企微窗口当前打开的会话，2026-12-22 在本机企微 5.0.13.8035 上验证，见[实验记录](../../../docs/research/wecom-current-session-detection-research.md#18-2026-12-22-聊天页锚点链稳定性实验)。**未注册、未启用**：正式发送链路仍按 [P75](../../../docs/design/wecom/wecom-current-session-memory-probe-design.md#p75-标题复制重采样)复制标题核对。原理、输出契约和限制见[设计](../../../docs/design/wecom/wecom-current-session-memory-probe-design.md#2026-12-22-聊天页锚点链备用驱动)。

```
python -I -B drivers/py/wecom_chat_views.py --pid <企微主进程PID> [--self-vid <本人vid>] [--cache <路径>]
```

- 只读：`OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ)` 与 `ReadProcessMemory`，不写目标进程，不操作界面和剪贴板。
- 输出一行 `LOCALDB_JSON: {...}`，任何结果都退出码 0。读到时 `ok: true`，`status` 为 `found`、`id_only` 或 `no_chat`；结构不符或读不到时 `ok: false`，带 `error` 与 `stage`。
- 单测在 `tests/py/test_wecom_chat_views.py`，使用合成内存，不依赖真实企微。

## 原实验记录（已停用）

| 文件 | 内容 |
| --- | --- |
| [原驱动](drivers/py/wecom_current_session.py) | 读草稿查询语句的绑定值。该读数与聊天窗口没有绑定，[P74](../../../docs/design/wecom/wecom-current-session-memory-probe-design.md#p74-窗口会话核对)已停用，保留作记录 |
| [命令包装](src/cli/commands/currentSession.ts) | 原 CLI 参数和结果包装，依赖正式 CLI 源码，在本目录不可编译 |
| [CLI 测试](tests/current-session-command.test.ts) · [Python 测试](tests/py/test_wecom_current_session.py) | 原测试及合成数据。Python 测试引用的 `python_bootstrap.py` 在归档后不在本目录，`test_bad_args_protocol_and_exit_zero` 因此失败，属归档时既有状态 |
| [CLI 入口补丁](cli-index.patch) | 原手动命令分支，作为恢复参考保留 |

未来获准启用时，在独立开发分支复核当时适用的版本、会话身份和失败恢复，为备用驱动增加正式 CLI 的命令包装，再决定是否接入发送核对。恢复工作按[开发计划](../../../docs/plans/plan-wecom-current-session-probe.md)和[设计](../../../docs/design/wecom/wecom-current-session-memory-probe-design.md#2026-12-22-聊天页锚点链备用驱动)执行。
