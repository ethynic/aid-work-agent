# vendor 台账（my_wechat 交付物移植）

> 上游出处：`my_wechat/docs/decode-prep-linux/`（解密直读生产化交接 v2，2026-12-22）。
> 上游目录中 `archive/`（21 个已证伪路线存档）按上游 README 纪律**不移植**。

## 文件清单与本地改动

| 文件 | 上游状态 | 本地改动（补丁） |
|---|---|---|
| `wx_monitor_v2.py` | 现役监控器，369 行 | **补丁 A（输出层）**：`WX_MONITOR_JSON=1` 时消息行输出 JSON Lines（新增 chat_id/local_id/sort_seq/local_type/sender_wxid/msg_ts 字段、正文不截断 150 字符），状态日志改走 stderr；`WX_MONITOR_STATUS_FILE` 每轮原子写状态文件（水位表/seen_chats/last_error），供连接器心跳 recent_chats 与 doctor 消费。**补丁 C（读取层兼容）**：密钥 JSON 兼容 `{"databases": {...}}` 嵌套（补丁 B 输出）与顶层平铺两种格式。核心解密/水位/分表漂移逻辑**未动** |
| `passive_scan_poc.py` | 密钥提取首选（被动扫描） | **补丁 B（输出层）**：新增 `--json-out <path>`，把解出的 库↔密钥映射 写 JSON（`{"databases": {...}}`，权限 600）。判据/扫描逻辑未动。2026-12-25 头部注释的判据出处改为归档路径 `clients/experiments/weixin-cli-decode-prep/docs/weixin-cli-decode-prep.md`（仅注释，逻辑未动） |
| `wx_key_validate.py` | HMAC 判据配对验证 | 原样 |
| `keytrap.c` | 兜底路线（ptrace 断点） | 原样；Dockerfile 构建期 `gcc -O2` 编译到 `/usr/local/bin/keytrap` |
| `trap_runner.sh` | keytrap 轮询包装 | 原样（容器内路径 `/out/keytrap`，sidecar 挂载时保持 `-v <dir>:/out`） |

## 上游 bug 修复对照

- 无：上游交接文档 v2 双实例实测通过（19+17 库、keytrap 真值 28/28 一致），本地补丁仅限输出层，未发现需修复的上游 bug。

## 已知边界（沿上游，如实登记）

- 水位在监控器内存（重启 = 重新基线，跳过停机期间消息，不回退不重复）；状态文件仅观测用
- 依赖 `cryptography` + 系统 `zstd` 二进制；`passive_scan_poc.py` 纯 stdlib
- 微信版本判据钉 4.1.13.29；升级 SOP = 被动扫描页 1 判据先试，失败再重定位 keytrap 偏移
- codec_ctx 空闲清除行为 Linux 长期未观察；`db_unavailable` 语义经状态文件 `last_error` 上报

## 同步纪律

上游出新版时按 [.claude/rules/skill_integration.md](../../.claude/rules/skill_integration.md) 流程：
先 diff 上游与本目录，核对补丁 A/B 三选一（需重移植 / 被上游取代 / 不适用），再整体覆盖后重放补丁；
结论回写本表与项目记忆。
