# 微信 CLI「解码准备」代码归档

这里保存已删除的 Windows 微信 CLI（`clients/weixin-cli/`，`aid-weixin`）中「解码准备」部分的源码：定位 Windows 微信进程提取数据库密钥（DPAPI 保护）、Linux 容器内微信进程的密钥提取、SQLCipher 聊天库解密与聊天记录导出。个人微信现由 `wechat_rpa_connector` 承载，容器内密钥提取与解密的 Python 实现见 `wechat_rpa_connector/vendor/`（`passive_scan_poc.py`、`wx_monitor_v2.py` 等），台账见 `wechat_rpa_connector/vendor/README.md`。

## 来源与状态

- 文件取自提交 `e32f2dc65`（删除前最后一个版本），逐字节一致；子路径与原先相对于 CLI 根目录的路径一致。`docs/` 下两份是当时的设计与计划原文，其中链接按原路径书写，多数已失效。
- 只读归档：不参与任何构建、测试和打包；目录里没有 `package.json`/`tsconfig`，`tests/` 不能在这里直接运行。
- 未归档的间接依赖：`src/platform/serverProxy.ts`、`src/operations/errorMapping.ts`、`src/cli/args.ts`、`src/cli/render.ts`（CLI 通用基础设施，与密钥提取无关）。整目录可用 `git archive e32f2dc65 clients/weixin-cli` 取回。
- 判据出处：`wechat_rpa_connector/vendor/passive_scan_poc.py` 头部注释引用的「§7.2」在本目录 [docs/weixin-cli-decode-prep.md](docs/weixin-cli-decode-prep.md)（原路径 `docs/design/weixin/weixin-cli-decode-prep.md` 已删除并归档至此）。

## 文件说明

| 文件 | 内容 |
| --- | --- |
| [src/platform/linuxmem.ts](src/platform/linuxmem.ts) | Linux 容器内微信进程的密钥提取：只读 `/proc/<pid>/maps` 与 `/proc/<pid>/mem`，按 `codec_ctx` 特征（kdf_iter=256000、fast_kdf_iter=2）与 movabs 代码段掩码定位密钥块，用磁盘库页 1 的 salt 验证 |
| [src/platform/localdb.ts](src/platform/localdb.ts) | SQLCipher 页解密（AES-256-CBC，页 4096/保留 80 字节）与最小 SQLite 读取器：varint/记录解析、WAL 帧读取、B 树遍历，仅支持本目录用到的读取路径 |
| [src/platform/powershell.ts](src/platform/powershell.ts) | PowerShell 驱动执行器：spawn `powershell.exe -NoProfile`，约定驱动最后一行 stdout 输出 `DRIVER_JSON: {...}`，超时与取消时 kill 子进程 |
| [src/security/dpapi.ts](src/security/dpapi.ts) | DPAPI 本机密文存取（CurrentUser 作用域）：Node 通过 `powershell.exe -Command` 调 .NET ProtectedData，payload 走 stdin |
| [src/operations/decodePrep.ts](src/operations/decodePrep.ts) | `weixin_decode_prep` operation：Windows 侧经驱动返回 DPAPI 加密的各库密钥，Linux 侧直接返回密钥条目数（`linuxmem.ts`） |
| [src/operations/chatExport.ts](src/operations/chatExport.ts) | `weixin_chat_export` operation：取密钥后解密 `contact.db` 与 `message_*.db`，读取联系人、消息与会话表，导出指定会话的聊天记录（含文本/图片/语音等类型渲染） |
| [src/operations/context.ts](src/operations/context.ts) | operation 执行骨架：永不 throw、参数校验 fail-fast、统一 `OperationResult`，取消信号传播 |
| [src/operations/types.ts](src/operations/types.ts) | 结构化 operation 统一契约：`OperationResult`、`OpContext`、稳定错误码表、`CancelledError`/`CodedOperationError` |
| [src/cli/commands/lab.ts](src/cli/commands/lab.ts) | CLI 的 `lab --domain decode-prep|chat-export` 命令入口（隐藏实验区动词），区分 Windows/Linux 参数面 |
| [drivers/ps1/decode-prep.ps1](drivers/ps1/decode-prep.ps1) | Windows 侧驱动：内嵌 C# 的 AES 实现，`OpenProcess`+`VirtualQueryEx`+`ReadProcessMemory` 只读采集微信进程内存，按特征定位 `codec_ctx` 密钥字段，输出 DPAPI 密文与库数量 |
| [drivers/ps1/_common.ps1](drivers/ps1/_common.ps1) | 驱动公共底座：`DRIVER_JSON` 输出约定与单飞 mutex、统一错误映射、主窗口解析与两栏布局校验 |
| [tests/linuxmem.test.ts](tests/linuxmem.test.ts) | Linux 密钥提取的单元测试：合成内存映射与密钥块，验证 salt 配对与失败分支 |
| [tests/localdb.test.ts](tests/localdb.test.ts) | 页解密与 SQLite 读取器测试：真实建库后按 SQLCipher 参数加密回读对照 |
| [tests/decode-prep.test.ts](tests/decode-prep.test.ts) | decode-prep operation 测试：驱动返回值的封装、Linux 分支与错误映射 |
| [tests/decode-prep-driver.test.ts](tests/decode-prep-driver.test.ts) | Windows 驱动端到端测试（仅 win32 生效）：对真实微信进程的只读内存采集与输出契约 |
| [tests/chat-export.test.ts](tests/chat-export.test.ts) | 聊天导出 operation 测试：合成密钥与库文件下的消息读取、类型渲染与导出边界 |
| [tests/chat-export-cli.test.ts](tests/chat-export-cli.test.ts) | `lab --domain chat-export` 命令行参数解析与端到端子进程测试 |
| [tests/dpapi-cancel.test.ts](tests/dpapi-cancel.test.ts) | DPAPI 执行器的超时终止与已取消调用不启动进程 |
| [tests/fixtures/localdb.ts](tests/fixtures/localdb.ts) | 测试夹具：用 `node:sqlite` 建明文库，按页大小与保留字节加密成 SQLCipher 参数一致的密文库 |
| [docs/weixin-cli-decode-prep.md](docs/weixin-cli-decode-prep.md) | 当时设计原文：解码准备（§1–§5）、本地库聊天记录导出（§6）、Linux 容器内解码准备（§7，`passive_scan_poc.py` 引用的 §7.2 在此） |
| [docs/plan-weixin-cli-decode-prep.md](docs/plan-weixin-cli-decode-prep.md) | 当时开发计划原文 |
