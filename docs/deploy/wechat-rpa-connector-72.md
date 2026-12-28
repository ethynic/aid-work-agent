# 微信 RPA 连接器部署（lan-72 实例1 wx1）

> **状态**：✅ 已部署并验证（2026-12-23，连接器运行中，绑定 active，doctor 通过）
> **架构**：连接器跑在 wechat-selkies 所在主机（lan-72），读路径 = 解密监控器直读 WCDB，
> 写路径 = desktop API RPA 敲入；单向出站 HTTPS 连平台，无第三方回调。
> 设计依据：[wechat_rpa 渠道接入设计 V1.1](../design/weixin/wechat-rpa-channel-design.md)、
> [渠道开发计划](../plans/plan-wechat-rpa-channel.md)。

## 1. 拓扑与凭据登记

| 项 | 值 |
|---|---|
| 主机 | 192.168.200.72（lan-72，ssh ubuntu@，BatchMode 密钥登录） |
| 微信容器 | `wechat-selkies-1`（wx1，SELKIES1_URL=`https://192.168.200.72:3101`） |
| desktop API | `https://192.168.200.72:3101/api/pelorus`（HTTPS 自签 + Basic；**实测 http 不可用**） |
| 聊天库 | `/home/ubuntu/wechat-selkies/selkies-1/config/xwechat_files/wxid_2lovw3p8zqrs22_b255/db_storage` |
| 微信账号 | wxid_2lovw3p8zqrs22_b255「小团长」，微信版本 4.1.13.29 |
| 绑定 | bind_id=`chan_e31060b29e6f`，租户 `tenant_1dc997a1806b`，平台 agent2（124.222.3.254） |
| 连接器目录 | `/home/ubuntu/wechat-selkies/wechat_rpa_connector/`（代码）+ `/home/ubuntu/wechat-selkies/connector/`（compose 项目） |
| 密钥文件 | `connector/connector_data/keys/keys_wx1.json`（0600 uid 1000，被动扫描 JSON 格式） |
| selkies 密码 | `connector/secrets.env`（0600；源：仓库外 `my_wechat/secret/lan-72.env`） |
| 平台 token | 创建绑定页一次显示，已写入 bootstrap.json（哈希存平台端） |

实例2（wx2 / wechat-selkies-2，:3201）部署同一套流程，仅路径/端口/绑定不同——本文命令均按此参数化。

## 2. 前置条件（每次部署前核对）

1. **平台端已部署**含 `src/saas/api/wechat_rpa.py` 四接口的 master（M0~M5 合并 f1085cd79 起）；
   探测：`curl -H "Authorization: Bearer <token>" https://<平台>/api/channels/wechat_rpa/bind/<bind_id>` 返回 200。
2. **绑定状态非 draft**：渠道配置页创建后需提交（submit）转 pending；draft 会被 `_load_bind` 拒 403。
3. 微信容器内微信进程在跑（`docker exec wechat-selkies-1 ps aux | grep wechat`）。
4. desktop API 可达：`curl -sk -u <user>:<pass> https://<主机>:<端口>/api/pelorus/desktop` 返回 200。

## 3. 标准化部署步骤

以下命令在**工作机**执行（ssh 到 72），`<wx>` = wx1；新增实例替换路径/端口/bind 参数。

### 3.1 同步代码 + 建 compose 项目

```bash
# 代码（rsync，不含 tests/git/数据）
rsync -az --delete --exclude '__pycache__' --exclude 'connector_data' \
  --exclude '.git' --exclude 'tests' -e ssh \
  wechat_rpa_connector/ ubuntu@192.168.200.72:/home/ubuntu/wechat-selkies/wechat_rpa_connector/

# compose 项目目录（0700）
ssh ubuntu@192.168.200.72 'mkdir -p /home/ubuntu/wechat-selkies/connector && chmod 700 \
  /home/ubuntu/wechat-selkies/connector && mkdir -p \
  /home/ubuntu/wechat-selkies/connector/connector_data/{keys,status}'
```

compose 文件（`/home/ubuntu/wechat-selkies/connector/docker-compose.yml`，完整内容见
**服务器上现网文件**——与仓库 `deploy/wechat-rpa-connector.compose.yml` 片段的差异见 §5 坑 8）：

```yaml
services:
  wechat_rpa_connector:
    build: ../wechat_rpa_connector
    image: wechat_rpa_connector:latest
    container_name: wechat_rpa_connector
    restart: unless-stopped
    env_file: .env
    volumes:
      - ./connector_data:/data
      # 聊天库只读挂载（bootstrap local.db_storage 写容器内路径）
      - /home/ubuntu/wechat-selkies/selkies-1/config/xwechat_files/wxid_2lovw3p8zqrs22_b255/db_storage:/selkies/wx1/db_storage:ro
      # 媒体支持（M1，2026-12-28）新增：cache 只读挂载（wxgf ImageTemp 图片读取）。
      # 容器内路径必须与 db_storage 同父目录（wx_root = dirname(db_storage)）。
      # 语音走 media_0.db（在 db_storage 内）无需新挂载；镜像需含 ffmpeg。
      - /home/ubuntu/wechat-selkies/selkies-1/config/xwechat_files/wxid_2lovw3p8zqrs22_b255/cache:/selkies/wx1/cache:ro
    network_mode: bridge
    logging: { driver: json-file, options: { max-size: "10m", max-file: "5" } }
```

`.env`（0600，禁 export 纪律）：

```
WRC_PLATFORM_BASE_URL=https://agent2.aidingyi.cn

> **漂移恢复「退出并重新登录」（2026-12-25 定版）**：租户管理员在绑定详情页触发，
> 连接器经 docker.sock 重启 `wechat-selkies-*` 微信容器（代码强制
> `^wechat-selkies-\d+$` 白名单）→ 回到登录窗 → 心跳抓登录二维码上报 →
> 正确账号扫码恢复。连接器 compose 须挂载 `/var/run/docker.sock`（见
> `wechat_rpa_connector/deploy/wechat-rpa-connector.compose.yml`）；72 现网
> compose 已加。注意：微信 4.x Linux 的 ≡ 菜单没有「退出登录」，关窗只进托盘，
> RPA 退出不可行——整容器重启是唯一可靠原语；静默恢复旧会话时执行器自动再重启
> （有界 3 次）。

WRC_LOG_LEVEL=INFO
```

### 3.2 构建镜像

```bash
ssh ubuntu@192.168.200.72 'cd /home/ubuntu/wechat-selkies/connector && docker compose build'
```

### 3.3 密钥提取（被动扫描 sidecar，一次性容器）

```bash
ssh ubuntu@192.168.200.72 'docker run --rm --pid=container:wechat-selkies-1 \
  --user root --cap-add=SYS_PTRACE --entrypoint python3 \
  -v /home/ubuntu/wechat-selkies/selkies-1/config/xwechat_files/<wxid>_<suffix>/db_storage:/scan/db:ro \
  -v /home/ubuntu/wechat-selkies/connector/connector_data/keys:/out \
  wechat_rpa_connector:latest -I vendor/passive_scan_poc.py /scan/db --json-out /out/keys_<wx>.json'
# 修正属主（sidecar 以 root 跑，产物是 root 属主；容器内连接器是 uid 1000）
ssh ubuntu@192.168.200.72 'docker run --rm --user root --entrypoint sh \
  -v /home/ubuntu/wechat-selkies/connector/connector_data:/fix \
  wechat_rpa_connector:latest -c "chown 1000:1000 /fix/keys/keys_<wx>.json"'
```

- 预期输出「被动扫描解出 N/N 库」；1 个库未解出（未打开）属正常。
- **验证口径**：扫描自身的页 1 判据即验证（`validate-keys` 是 keytrap 文本格式工具，
  见 §5 坑 6，不用它验证扫描产物）。
- 密钥 JSON 只存连接器主机 + 运营侧密库两处，禁入库/入日志（README 密钥保管节）。

### 3.4 录入绑定凭据（bootstrap）

selkies 密码经 stdin 落服务器 `secrets.env`（0600，不经命令行参数）：

```bash
grep '^SELKIES1_PASSWORD=' /mnt/d/workbase/projects/my_wechat/secret/lan-72.env | \
  ssh ubuntu@192.168.200.72 'umask 077; cat > /home/ubuntu/wechat-selkies/connector/secrets.env'
```

```bash
ssh ubuntu@192.168.200.72 '. /home/ubuntu/wechat-selkies/connector/secrets.env && \
  docker run --rm -v /home/ubuntu/wechat-selkies/connector/connector_data:/data \
  wechat_rpa_connector:latest bootstrap add \
  --bind-id <bind_id> --token <token明文> \
  --db-storage /selkies/<wx>/db_storage \
  --keys-file /data/keys/keys_<wx>.json \
  --account-wxid <wxid>_<suffix> --account-name "<账号昵称>" \
  --desktop-api-base "https://192.168.200.72:<端口>/api/pelorus" \
  --selkies-user <selkies用户> --selkies-password "$SELKIES1_PASSWORD"'
```

注意：`--db-storage` 写**容器内**挂载路径（`/selkies/<wx>/db_storage`），不是宿主路径。

### 3.5 启动与验证

```bash
ssh ubuntu@192.168.200.72 'cd /home/ubuntu/wechat-selkies/connector && \
  docker compose up -d --force-recreate --no-deps && sleep 12 && \
  docker logs wechat_rpa_connector 2>&1 | tail -15'
```

验证清单（全部通过才算部署完成）：

- [ ] 日志无 `monitor 退出 ... 重启` 循环（一次启动即稳定）
- [ ] `详情已拉取 status=active`（首次心跳自动核对，pending→active，账号昵称回填）
- [ ] bind / heartbeat / outbound 请求全 200
- [ ] doctor 自检通过：

```bash
ssh ubuntu@192.168.200.72 'docker run --rm \
  -v /home/ubuntu/wechat-selkies/connector/connector_data:/data \
  -v /home/ubuntu/wechat-selkies/selkies-1/config/xwechat_files/<wxid>_<suffix>/db_storage:/selkies/wx1/db_storage:ro \
  wechat_rpa_connector:latest doctor --check-keys <bind_id>'
# 预期：matched_dbs=N-1（未打开库 1 个属 WARN 正常）、doctor: OK
```

- [ ] 监控器状态文件新鲜：`connector/connector_data/status/monitor_<bind_id>.json`
      （`baseline_ready: true`、`last_error: null`、水位表非空、`status_age_sec` < 300）
- [ ] 端到端联调：在监控群里 @ 数字员工发消息 → 平台落库 → 回复出站

## 4. 更新流程

代码更新 = 重跑 §3.1 rsync（或 `deploy/update.sh <远程分支>`）→ `docker compose build` →
`up -d --force-recreate --no-deps`（只动连接器容器，**不触碰 selkies 容器**）。
监控器水位在内存，连接器重启 = 重新基线，跳过停机期间消息（已知边界，非故障）。

## 5. 踩坑记录（2026-12-23 首次部署实测）

1. **sidecar 必须 `--user root --cap-add=SYS_PTRACE`**：以镜像默认 connector 用户跑时
   `readlink /proc/<pid>/exe` 无权限，「未找到 wechat 进程」假象。
2. **镜像 ENTRYPOINT 是 `python3 -m connector`**：sidecar 手跑 vendor 脚本必须
   `--entrypoint python3` 覆盖，否则参数被当成 connector 子命令。
3. **密钥格式三处断层（已修，分支 fix/wechat-rpa-monitor-keys-format）**：
   - 监控器按顶层平铺读密钥 JSON，被动扫描补丁 B 输出 `{"databases": {...}}` 嵌套
     → 补丁 C 兼容两种（9619bb17c）；
   - `wx_key_validate.check` 用 `list(p[:8]) in OK_SETS`——list 与 set 永不相等，判定恒
     False（上游移植 bug），改 `set(p[:8])`（5d82f4ffc）；
   - 命中时进度行打到 stdout 破坏 doctor 的 JSON 解析契约，移 stderr（23c426270）。
4. **Docker Hub 不可达**（72 出网受限）：不能用 `alpine` 等新镜像做 chown 等杂务，
   一律复用本地 `wechat_rpa_connector:latest` + `--entrypoint sh`。
5. **服务器 sudo 需密码**（BatchMode ssh 不可用）：属主修正等特权操作走 root 容器替代。
6. **`validate-keys` 工具口径**：面向 keytrap 文本格式（`key=<hex>` 行）；被动扫描产物
   以扫描自身页 1 判据为准，勿用 validate-keys 互验（补丁 D 已兼容 JSON 输入）。
7. **http/https**：desktop API 3101 端口仅 HTTPS（http 探测直接失败），
   `desktop_api_base` 必须带 `https://` 与 `/api/pelorus` 前缀。
8. **仓库 compose 片段缺口**：`deploy/wechat-rpa-connector.compose.yml` 未挂载
   db_storage（连接器容器读不到聊天库），现网 compose 已补只读挂载；后续按仓库片段
   部署时必须补同款挂载。
9. **`python -I` 使 PYTHONUNBUFFERED 失效（读链路根因，补丁 E）**：连接器以
   `python -I` 启动监控器，isolated mode 忽略 PYTHONUNBUFFERED，stdout 8KB 块缓冲
   下少量消息行永远攒不满 → pump 线程 pipe_read 阻塞收不到任何行；水位/状态文件走
   独立文件写入所以表象全部正常。症状三证据：水位推进 + pump 零行 + 线程 wchan
   = pipe_read。修复 = 消息行写后显式 flush（2026-12-23）。
10. **pelorus API 实际口径（M3 sender 整体重写）**：动作面 = `/tool` 的
    look/click/type/key/scroll/window/screenshot/wait；控件引用 `[eN]` 只来自
    look 输出且重新 look 后失效；`GET /window/{id}/tree` 控件树**无 ref 字段**
    不可用于点击；`key` 工具参数名是 **keys**（复数）；窗口列表字段是 **title**
    （原实现读 name，find_wechat_window 恒 None）。聊天输入框 = look 输出中带
    `[focused]` 标记的 text 控件；@ 选人弹层 = list item 精确名匹配。
11. **平台端联调修复清单（2026-12-23 夜，分支 fix/wechat-rpa-inbound-persist）**：
    ① `_persist_batch` 缺 bind_id 参数 NameError → 入站 500；② SETNX 预检失败
    不回滚 → 重试被幂等吞掉（消息静默丢失），已加落库异常回滚；③ runner source
    枚举缺 wechat_rpa（contracts/api 两处 Literal）→ list_session 422；④ history
    session_kind 判定缺 → 上下文重建读错表；⑤ finalizer 双写排除 + 回复幂等落
    channel_messages（msg_out_{outbound_id}）；⑥ tools/context、trace_semantics、
    anti_abuse、auto_register 渠道登记补齐。
12. **监控器水位语义**：连接器/监控器重启 = 重新基线跳过历史消息；绑定配置
    （监控对象）经心跳 60s 内下发，配置晚于消息到达时消息按目标过滤丢弃——
    添加监控对象后应重发一条消息验证，不要用配置前的消息。

## 6. 运维入口

| 操作 | 命令 |
|---|---|
| 日志 | `docker logs -f wechat_rpa_connector`（json-file 10m×5） |
| 自检 | §3.5 doctor 命令（可去 `--check-keys` 只查拓扑/水位/磁盘） |
| 绑定列表 | `docker run --rm -v .../connector_data:/data wechat_rpa_connector:latest bootstrap list` |
| 密钥轮换 | 重跑 §3.3 扫描覆盖 keys JSON → 重启连接器（平台侧 rotate-token 走绑定详情页） |
| 停止/启停 selkies | 连接器 `docker compose stop wechat_rpa_connector`；selkies 异常属人工处置（守护脚本 `scripts/wechat_guardian.sh` 只管微信进程，不重启容器） |

## 7. 真机调优补录（2026-12-24 验收轮）

13. **搜一搜弹窗抢焦点清空主窗口 a11y 树**：搜索定位会话会唤起搜一搜弹窗
    （WeChatAppEx，窗口标题同为「微信」）且发送后不自动关闭；弹窗持有焦点
    期间主窗口 look 间歇只剩窗口头（实测最长 37s+），会话定位全部扑空。
    修复：sender 每次发送前/搜索后按 `app_id=WeChatAppEx` 关闭残留弹窗，
    窗口选择优先 `app_id=wechat`（master 3015b540a）。
14. **出站轮询间隔配置链**：平台绑定 config `poll_interval_sec` 经绑定详情/
    心跳响应下发；连接器 sender 已接（master aa4f2f580），lan-72 .env 另有
    `WRC_POLL_INTERVAL_SEC=10` 兜底。当前绑定下发 10s。
15. **wx2 发送驱动**：`/home/ubuntu/wechat-selkies/wx2_send.sh "<群名>" "<文本>"`
    （驱动 wx2 desktop API :3201 敲入，凭据 `connector/secrets.env.wx2` 0600）。
    仅供真机测试用。
16. **expire_at 时区定版**：出站过期一律由平台 api 进程内转绝对 epoch 下发
    （master 0cbf97060）；`extract(epoch from ...)` 与下发字符串两种形态均已
    证伪（PG 对无时区 timestamp 按 UTC 解释 / 连接器容器时区可能为 UTC）。
17. **出站游标恒以 serial id 为基准**（master a6f2920ff）：手工/外部数据
    outbound_id≠id 会把游标顶死（响应无 items 时 cursor 原样回显，无法自愈），
    需手工改连接器 state.db `meta.outbound_cursor:{bind_id}`。
