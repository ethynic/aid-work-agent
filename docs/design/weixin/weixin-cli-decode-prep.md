# weixin-cli 内部命令：解码准备（decode-prep）

> 状态：✅ 已完成开发（2026-12-11）
>
> 上位设计：[weixin-cli 设计](weixin-cli-design.md)；同类先例：[wecom-cli 本地库数据通道](../wecom/wecom-cli-localdb-design.md)（keyscan 只读扫描）
>
> **内部命令，不对外公开**：不进 `help`/USAGE，不进 README，不登记 MCP tool，不改 schema digest。

## 1. 目的

为将来更高效地读取微信本机聊天记录预留“解码准备”能力：判断当前能否解密微信本机数据库，能则返回一份加密保护的各库密钥，不能则返回“不能解码”。本命令只做密钥准备，不读取、不导出、不解密任何聊天内容。

## 2. 命令面

- 入口：`aid-weixin lab --domain decode-prep`，不接受其他标志。`lab` 是命名规则里保留的实验区动词，未在帮助中列出；`lab` 的其他用法与未知子命令同样报错（退出码 2）。
- 输出固定为一行 `OperationResult` JSON（进度走 stderr）。成功：`success=true`，`data.encrypted_key` 为 DPAPI（CurrentUser）Base64 密文，`data.database_count` 为库数量，`message` 为 `解码就绪（N 个数据库）`。
- 失败：`message` 为 `不能解码`；`code` 为 `WEIXIN_NOT_FOUND`（当前会话没有可识别的微信主进程）或 `CONTENT_UNAVAILABLE`（其余情况）。
- 并发调用撞上驱动单飞 mutex 时返回 `BUSY`（`retryable=true`），沿用驱动通用约定：这是“稍后重试”，不归入「不能解码」。
- 退出码沿用 CLI 约定：成功 0，参数错误 2，其余 1。

密文明文结构（JSON）：`{"version":1,"databases":[{"path":"<账号目录>\\db_storage\\…db","salt":"<16 字节 hex>","key":"<32 字节 hex>"}]}`，`path` 相对数据根目录。密文只能由同一 Windows 用户在同一台机器上解保护。

## 3. 实现

驱动 `drivers/ps1/decode-prep.ps1` 内嵌 C#（随 `scripts/pack-portable.mjs` 的 `drivers/ps1` 整目录打包）；TS 侧为不进 `OPERATIONS` 注册表的 `src/operations/decodePrep.ts` 与 `src/cli/commands/lab.ts`。

1. 定位当前会话中持有 `Weixin.dll` 模块、工作集最大的 `Weixin.exe` 进程。数据根目录取 `%APPDATA%\Tencent\xwechat\config\*.ini` 指向目录下的 `xwechat_files`，回退到「文档」目录。
2. 用 `OpenProcess(QUERY_INFORMATION|VM_READ)`、`VirtualQueryEx`、`ReadProcessMemory` 只读采集目标进程已提交的可写内存区（单区上限 256MB）。全程只读观察：不注入、不写目标进程、不提权、不激活窗口。
3. 按特征定位 WCDB/SQLCipher 的 `codec_ctx`（`kdf_iter`=256000、`fast_kdf_iter`=2、page=4096、reserve=80），经 `read_ctx`/`write_ctx` 取 `cipher_ctx` 的密钥字段，按库 salt 分组；salt 与磁盘库文件页 1 的 salt 对应。
4. 密钥字段在内存中与一个 32 字节随机掩码异或存放。掩码不在堆和模块数据里，而在微信某个工作线程的栈上，可写内存中没有任何指针引用，只能扫描定位：判据是“某库页 1 的首块用候选密钥解密后等于 SQLite 文件头”。先按 16 字节对齐扫描，未命中再逐字节扫描，最多换用两个参照库。掩码不固定在某个地址：实测两次观察分别位于不同线程的栈内（距栈顶 14–17KB），扫描方式不受影响。
5. 每个库的密钥都经页 1 判据复核后才输出；复核不通过的库不输出。
6. 密钥明文只存在于驱动进程内存，随即用 DPAPI（CurrentUser）加密并经 `DRIVER_JSON` 返回；不落盘、不写日志、不进 stderr。

判据高频调用 AES-256 单块解密，驱动内自带查表实现（Windows PowerShell 5.1 自带的 C# 5 编译器可用）。正确性由测试对照 .NET 实现验证。

## 4. 安全与边界

- 上位设计 §6“不 Hook、不注入、不碰私有协议”不变。本命令新增“只读访问微信进程内存”，是 weixin-cli 中唯一接触进程内存的步骤，与 wecom-cli 的 keyscan 同类。
- 不读取消息正文，不打开数据库做查询，不改动微信的任何文件；数据库文件只读页 1 的 salt、IV 与首块密文。
- 驱动内命名 mutex `Local\AidWorkAgent.WeixinCli.DecodePrep` 单飞；不占用 UI 操作的跨进程互斥。
- 掩码在微信同一次运行内也会变化（见 §5），输出只在取得时有效；微信重启或换过一轮数据库活动后需重新执行。

## 5. 已知限制

- **掩码只在微信使用数据库期间存在于内存。** 真机观察（2026-12-10/11，微信 4.2.1.10，同一进程）：用户 22:56 离开电脑后，命令到 23:13 为止持续成功，23:41–23:59 实测返回「不能解码」；期间微信保持登录、库文件句柄未关闭，但全内存已无可用掩码。00:00–00:03 微信有过后台数据库写入，00:05 起实测恢复成功；此后用户仍未操作，到 00:39 为止连续 34 次成功，期间微信有间歇的后台数据库写入。推断：微信长时间没有数据库活动后清除掩码，下次活动时重新生成。因此微信长时间空闲时命令会返回「不能解码」，等微信产生活动（收发消息或其后台同步）后重试即可；空闲多久会清除掩码尚未测定。
- 掩码不在时要把两个参照库各扫两轮（对齐、逐字节）才放弃，真机实测整条失败路径约 10 秒（采集 0.3 秒，逐字节扫描每轮约 4.5 秒）。
- 结构偏移按微信 4.2.1.10 核对。微信升级后若结构变化，命令返回“不能解码”，不会给出错误密钥。
- 只处理当前会话中工作集最大的微信主进程；多开时其余实例的库不在输出内。
- 掩码在内存且按对齐存放时，真机实测单次 1.1–1.6 秒。
