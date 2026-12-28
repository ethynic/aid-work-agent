# wechat_rpa_connector（微信 RPA 连接器）

平台端 aid-work-agent 的 `wechat_rpa` 渠道连接器：跑在 wechat-selkies 所在主机，
管「微信消息怎么进出」——读路径 = 解密监控器直读 WCDB，写路径 = RPA 敲入（M3）。
业务判定/租户/LLM/计费全在平台端，见 [渠道接入设计 V1.1](../docs/design/weixin/wechat-rpa-channel-design.md)。

## 硬边界（设计 §3.2）

- **禁止 import 平台 `src/` 下任何模块**——静态检查见
  `tests/test_import_boundary.py`，CI 接入：`python -m pytest wechat_rpa_connector/tests -q`
  （仓库当前无 CI workflow，先以该测试为门禁，接入 CI 后加入必跑集）
- 依赖面：stdlib + httpx + cryptography + 系统 zstd；无 DB、无 Redis、无 LLM
- 监控器为子进程，与连接器互不 import，只走 stdout JSON 行 + 状态文件（vendor 纪律见 [vendor/README.md](vendor/README.md)）

## 目录结构

```
wechat_rpa_connector/
├── connector/            # 连接器主体（python -m connector）
│   ├── config.py         # 环境变量配置（WRC_*）
│   ├── bootstrap.py      # 引导文件（bind_id+token+主机拓扑，0600）
│   ├── state.py          # 本地 SQLite（入站缓冲/出站暂存/ACK 去重）
│   ├── ingest.py         # 监控器行→平台消息（at_self U+2005、目标过滤、截断）
│   ├── buffer.py         # 攒批上报（2-5s/50 条、at_self 即时单发、失败整批重试）
│   ├── monitor_client.py # 监控器子进程生命周期（崩溃独立重启）
│   ├── runner.py         # 绑定实例管理器（一进程 N 绑定）
│   ├── platform_client.py# 平台 HTTPS 客户端（inbound/outbound/heartbeat/bind）
│   ├── keysop.py         # 密钥扫描/验证/静态加密（WRCKEY1 容器）
│   └── doctor.py         # doctor 自检
├── vendor/               # my_wechat 交付物（vendored，台账见其中 README）
├── tests/                # 独立单测（不 import src）
└── deploy/               # compose 服务片段
```

## connector_data 目录规范

```
connector_data/            # 0700
├── bootstrap.json         # 引导凭据，0600：[{bind_id, connector_token, local{db_storage, keys_file, account_wxid, account_name}}]
├── state.db               # 本地 SQLite（水位缓冲/去重）
├── keys/                  # 密钥 JSON（0600；生产默认 WRCKEY1 加密容器）
└── status/                # 监控器状态文件（每轮刷新）
```

## 使用

```bash
# 录入绑定凭据（运营操作；token 明文只在平台创建绑定时显示一次）
python -m connector bootstrap add --bind-id bind_xxx --token <token> \
    --db-storage /path/selkies-1/config/xwechat_files/<wxid>/db_storage \
    --keys-file /data/keys/keys_<wxid>.json --account-wxid <wxid>

python -m connector run        # 守护进程
python -m connector doctor --check-keys [bind_id]   # 自检（探活/密钥/水位/磁盘）
python -m pytest tests -q      # 单测（含 import 边界检查）
```

环境变量（差异值写部署 .env，禁 export 覆盖）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `WRC_PLATFORM_BASE_URL` | 必填 | 平台地址，如 `https://agent2.aidingyi.cn` |
| `WRC_CONNECTOR_DATA_DIR` | `<包>/connector_data` | 数据目录 |
| `WRC_BATCH_WINDOW_SEC` / `WRC_BATCH_MAX_MSGS` / `WRC_BATCH_HARD_LIMIT` | 3 / 50 / 100 | 攒批策略（设计 §5.1） |
| `WRC_TEXT_TRUNCATE_CHARS` | 2000 | 单条 text 截断上限 |
| `WRC_HEARTBEAT_INTERVAL_SEC` | 60 | 心跳间隔（=绑定配置缓存 TTL 上界） |

## 密钥提取与保管（M0 定版，禁用验证环境 /tmp/wxbin/ 做法）

**提取**（sidecar 一次性容器，被动扫描首选 / keytrap 兜底，操作命令见
[my_wechat 交接文档 §7]）：

```bash
# sidecar 内执行（--pid=container:<selkies> --cap-add=SYS_PTRACE），密钥 JSON 直落连接器 keys/ 目录
python3 -I vendor/passive_scan_poc.py <db_storage> --json-out /out/keys_<wxid>.json
# 验证（HMAC 判据）
python -m connector validate-keys --db-root <db_storage> --keys /out/keys_<wxid>.json
```

**保管与分发**：

1. 密钥 JSON 只存两处：连接器主机 `connector_data/keys/`（0600）+ 运营侧平台外密库（备份），**禁止入库/入代码/进日志**
2. 静态加密：分发前用 `python -m connector encrypt-keys --src keys.json --dst keys.json.enc`（口令经 `WRC_KEYS_PASSPHRASE` 环境变量注入，AES-256-GCM + PBKDF2），连接器主机启动前 `decrypt-keys` 解到 tmpfs（`/dev/shm`）再挂路径
3. 受控分发：`scp` + `install -m 600` 到连接器主机 `connector_data/keys/`，不走对象存储/IM/工单系统
4. 生产禁用验证环境的 `/tmp/wxbin/`（易失、全局可读、无审计）

## 部署

compose 片段见 [deploy/wechat-rpa-connector.compose.yml](deploy/wechat-rpa-connector.compose.yml)，
与 wechat-selkies 同 compose 项目；聊天库为文件级读取，不需要共享容器网络。

### 守护脚本（M5，设计 §9.2）

`scripts/wechat_guardian.sh`：宿主机常驻（或 systemd timer），周期探测 selkies 容器内
微信进程 + desktop API；进程缺失立即拉起、desktop API 连续 3 次探测失败判定卡死后
杀进程重新 launch，并打印「手机确认」提示。**不自动重启 selkies 容器**（避免误伤
登录态）；容器异常属人工处置。配置项见脚本头部注释（SELKIES_CONTAINER /
SELKIES_DESKTOP_API / SELKIES_LAUNCH_CMD 等全部走环境变量，差异写 .env）。

### 更新脚本（M5，设计 §14）

`deploy/update.sh`：以部署用户运行（禁 sudo/root）；更新前 .env 快照（仓库外保留
10 份）；脚本不 export 任何 WRC_* 变量（.env 为唯一来源）；`compose build` +
`up -d --force-recreate --no-deps` 只重建连接器服务，**不触碰 selkies 容器**。
支持 `update.sh <远程分支名>` 直接切分支发布。改用 registry 镜像后把 build 步骤
替换为 `compose pull`。


## 媒体支持挂载（M1，2026-12-28）

图片消息读取 wxgf（`cache/{YYYY-MM}/Message/{chat_md5}/ImageTemp/`）需新增 **cache 只读挂载**，
容器内路径必须与 db_storage 同父目录（提取器按 `wx_root = dirname(db_storage)` 定位 cache）：

```yaml
volumes:
  - .../xwechat_files/<wxid>_<suffix>/db_storage:/selkies/wx1/db_storage:ro   # 既有
  - .../xwechat_files/<wxid>_<suffix>/cache:/selkies/wx1/cache:ro            # M1 新增
```

- 语音走 `media_0.db`（在已挂载 db_storage 内），无需新挂载
- 镜像依赖新增 `ffmpeg`（wxgf → JPEG 解码，Dockerfile 已加）；SILK→WAV 优先
  pysilk-mod（可选依赖，未装时可用 `WRC_SILK_DECODE_CMD` 外部命令兜底）
- 提取失败/文件缺失一律 fail-closed 降级占位（`[图片]` / `[语音]`），不阻塞文本链路

## 接口契约

连接器 ↔ 平台端三接口 + 绑定详情拉取，报文以设计文档 §5 为准（平台端实现于
`src/saas/api/wechat_rpa.py`，M2）。
