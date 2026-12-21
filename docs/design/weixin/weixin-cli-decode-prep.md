# weixin-cli 内部命令：解码准备与本地库聊天记录导出

> 状态：解码准备（§1–§5）✅ 已完成开发（2026-12-11）；本地库聊天记录导出（§6）✅ 已完成开发（2026-12-21）
>
> 上位设计：[weixin-cli 设计](weixin-cli-design.md)；同类先例：[wecom-cli 本地库数据通道](../wecom/wecom-cli-localdb-design.md)（keyscan 只读扫描）
>
> **内部命令，不对外公开**：不进 `help`/USAGE，不进 README，不登记 MCP tool，不改 schema digest。

## 1. 目的

为将来更高效地读取微信本机聊天记录预留“解码准备”能力：判断当前能否解密微信本机数据库，能则返回一份加密保护的各库密钥，不能则返回“不能解码”。本命令只做密钥准备，不读取、不导出、不解密任何聊天内容。

## 2. 命令面

- 入口：`aid-weixin lab --domain decode-prep`，不接受其他标志。`lab` 是命名规则里保留的实验区动词，未在帮助中列出；`lab` 的其他用法与未知子命令同样报错（退出码 2）。
- 输出固定为一行 `OperationResult` JSON（进度走 stderr）。成功：`success=true`，`data.encrypted_key` 为 DPAPI（CurrentUser）Base64 密文，`data.database_count` 为库数量，`data.data_root` 为密文内各库 `path` 的基准目录，`message` 为 `解码就绪（N 个数据库）`。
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

- **掩码只在微信使用数据库期间存在于内存。** 真机观察（2026-12-10/11，微信 4.2.1.10，同一进程）：用户 22:56 离开电脑后，命令到 23:13 为止持续成功，23:41–23:59 实测返回「不能解码」；期间微信保持登录、库文件句柄未关闭，但全内存已无可用掩码。00:00–00:03 微信有过后台数据库写入，00:05 起实测恢复成功；此后用户仍未操作，到 00:39 为止连续 34 次成功，期间微信有间歇的后台数据库写入。推断：微信长时间没有数据库活动后清除掩码，下次活动时重新生成。因此微信长时间空闲时命令会返回「不能解码」，稍后重试或在微信里收发一条消息后重试即可；空闲多久会清除掩码尚未测定。2026-12-21 补充观察：消息库最后写入在 13:57，其后会话库（14:05）和朋友圈库（14:22）仍有写入，但 14:24–14:42 命令持续返回「不能解码」；14:44–14:47 成功，14:50–14:51 又失败，14:51:45 起再次成功。14:22–14:46 之间没有任何库文件写入，可见掩码的存续取决于微信自身对数据库的使用（读或写），不只是落盘写入；空闲时按分钟级波动。
- 掩码不在时要把两个参照库各扫两轮（对齐、逐字节）才放弃，真机实测整条失败路径约 10 秒（采集 0.3 秒，逐字节扫描每轮约 4.5 秒）。
- 结构偏移按微信 4.2.1.10 核对。微信升级后若结构变化，命令返回“不能解码”，不会给出错误密钥。
- 只处理当前会话中工作集最大的微信主进程；多开时其余实例的库不在输出内。
- 掩码在内存且按对齐存放时，真机实测单次 1.1–1.6 秒。

## 6. 内部命令：本地库聊天记录导出（chat-export）

### 6.1 目的

基于解码准备的结果，直接从微信本机数据库读出指定会话最近的聊天记录，不经过微信界面、不逐页翻动。与解码准备一样不对外公开。

### 6.2 命令面

- 入口：`aid-weixin lab --domain chat-export --name <会话名> [--limit N]`。`--name` 必填，取联系人的昵称或备注（群聊为群名），先精确匹配（区分大小写），没有精确匹配时按包含匹配（不区分大小写）；`--limit` 是条数，默认 100，必须是正整数。其他标志、位置参数、重复标志一律报错（退出码 2）。
- 输出一行 `OperationResult` JSON。成功时 `data.chat` 为 `{name, username}`，`data.count` 为条数，`data.messages` 按时间从旧到新排列，每条为 `{timestamp, time, sender, kind, text}`；语音带 `duration_ms`；链接、文件、卡片、位置、转账、红包、通话带 `title`（链接和卡片在有来源名时带「（来源）」后缀）；引用消息的 `text` 是回复文字，`title` 是被引用内容的摘要。`kind` 取 text / image / voice / video / sticker / location / link / file / quote / card / transfer / red_packet / call / system / other；系统消息的 `sender` 为空。
- 失败：解码准备阶段的失败原样返回（含「不能解码」与 `BUSY`）；找不到会话为 `TARGET_NOT_FOUND`，名称对应多个会话为 `TARGET_AMBIGUOUS`；库文件与密钥不对应（salt 不一致）、读取期间库文件持续变化、解码结果不可解析、当前 Node 不支持 zstd 解压为 `INTERNAL_ERROR`。
- 退出码沿用 CLI 约定。

### 6.3 实现

1. 调用 decode-prep 驱动取得 DPAPI 密文和 `data_root`，用 CLI 既有的 DPAPI 模块（`src/security/dpapi.ts`）解保护，得到各库密钥。
2. 只读入 `contact.db`、`message_*.db` 及其 `-wal`。读取前后比对文件大小和修改时间，有变化就重读，最多三次。按 SQLCipher 布局在内存里按页解密（AES-256-CBC，IV 在页尾保留区）；WAL 只回放 salt 与头部一致、累计校验通过且位于最后一个提交帧之前的帧。明文只存在于进程内存，不写任何文件。
3. 用内置的只读 SQLite 页读取器（表 B-tree、记录格式、溢出页）读取三张表：`contact`（会话名到 username，以及发送者显示名）、各消息库里的 `Name2Id`（发送者 rowid 到 username）和 `Msg_<md5(username)>`。
4. 消息按 `sort_seq` 跨消息库合并后取最新的 N 条，只对选出的消息解压和渲染正文；`sort_seq` 相同时按写入顺序（`local_id` 从小到大）。`local_type` 的低 32 位是消息类型，高 32 位是应用消息的子类型（正文里没有 `<type>` 标签时用它判断，实测红包就是这样）。`message_content` 是文本时直接使用，是二进制时经 zstd 解压（`WCDB_CT_message_content=4`）。群聊正文带「发送者 username:」前缀，系统消息的前缀是会话自己的 username；只在正文以发送者或会话的 username 加冒号换行开头时去掉。标题类字段上的 CDATA 包裹会被去掉。系统消息依次取 `<content>` 文字、模板消息填入成员昵称后的文字（`<template>` 里的 `$名字$` 占位符用 link_list 中同名 link 的成员昵称替换）、去掉标签后的文字。
5. 不依赖 `node:sqlite`（它要求 Node ≥ 22.5，高于 CLI 声明的 Node ≥ 22）。正文解压用 Node 自带的 zstd（Node ≥ 22.15）；当前 Node 没有它时返回 `INTERNAL_ERROR`，不输出空正文。

### 6.4 安全与边界

- 密钥明文只在 CLI 进程内存里经管道传递和使用，不进日志、错误信息、输出或文件。
- 不改动微信的任何文件，不打开微信界面。
- 输出的是聊天内容本身，如何使用和留存由调用方决定。

### 6.5 已知限制

- 继承载码准备的全部限制（微信版本、掩码存活、只处理一个微信进程）。
- 只能读出库文件里已有的内容：语音只有时长，图片和视频只有类型；撤回的消息只留下撤回提示。
- 模板类系统消息（入群通知等）按模板把成员昵称填入；个别带未知占位符的模板原样保留占位符。
- 未识别的消息类型（实测有名片、音视频通话的原始类型等）只给出 `kind=other`，不带正文。
- 会话名依赖 `contact` 表的昵称与备注，不在通讯录里的会话找不到。
- 表结构按微信 4.2.1.10 核对。
- 相关测试依赖 Node ≥ 22.15（`node:sqlite` 与 zstd 压缩只在测试里用）。
