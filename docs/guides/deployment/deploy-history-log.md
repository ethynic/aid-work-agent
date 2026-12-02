# 发布日志（deploy_history.log）使用说明

> **目的**：各环境的发布脚本在每次发布结束（成功或失败）时，向服务器本地文件追加一行发布记录。排查线上问题时先看该日志，即可得知各环境当前版本、最近发布时间线与失败情况，不必翻发布过程的终端输出。

- **上线时间**：2026-12-02（agent2 当日实测验证通过；其余环境随发布脚本首次更新生效）
- **实现位置**：各发布脚本内的 `deploy_log_exit` 函数 + `trap ... EXIT`（失败自动记录）+ 成功尾部显式记录
- **实现提交**：09ed602e（agent2 首发）-> 3f7767ab（版本区间修正）-> 8f5aebc1（重入显示修正）-> 本批次推广到其余环境

## 各环境日志路径

| 环境 | 服务器 | 脚本 | 日志路径 |
|------|--------|------|---------|
| 生产 | 129.211.65.243:10167 | `agent_update.sh` | `/var/www/agent/log/deploy_history.log` |
| 仿真（agent1） | 129.211.65.243:10167（与生产同机混部） | `agent1_update.sh` | `/var/www/agent1/log/deploy_history.log` |
| 测试（agent2） | 124.222.3.254 | `agent2_update.sh` | `/var/www/agent2/log/deploy_history.log` |
| 在线开发（agent3） | 124.222.3.254 | `agent3_update.sh` | `/var/www/agent3/log/deploy_history.log` |
| 诺度私有云 | agent.jzzysd.com（139.129.48.30） | `agent_update_nd.sh` | `/var/www/agent/app/log/deploy_history.log` |

`update_postgres.sh` 为数据库初始化脚本，不产生发布记录，未纳入。

## 日志格式

```
YYYY-MM-DD HH:MM:SS | STATUS | <目标标签> | <发布前SHA8>..<发布后SHA8> | <耗时>s
```

示例：

```
2026-12-02 19:23:48 | SUCCESS | branch=master | 3f7767ab..8f5aebc1 | 83s
2026-12-02 19:09:33 | FAILED | branch=master |  | 320s |   （早期失败，未到检出步骤，SHA 为空）
```

- **STATUS**：`SUCCESS` / `FAILED`
- **目标标签**：
  - `branch=<分支名>`（agent2/agent3，agent3 由交互菜单或参数选择）
  - `ref=<ref名>`（agent1/生产/诺度，默认 `origin/master`，可传指定提交）
  - `mode=recreate`（生产/诺度的 `recreate` 模式：仅重建容器使 .env 生效，无代码变更，SHA 区间为空）
- **版本区间**：发布前..发布后（短 SHA，8 位）；同一 SHA 重复 = 无新提交的重跑/容器重建
- **耗时**：从脚本启动到记录时刻的总秒数

## 排查用法

1. **确认线上版本**：取该环境日志最后一行 SUCCESS 的发布后 SHA，与 git 历史对照即可知道线上跑的是什么
2. **发布时间线**：日志为追加式，天然是各环境的发布历史（含时间点、目标分支、耗时）
3. **失败定位**：FAILED 行的时间点 + 耗时可与该环境主日志（`log/agent/aid-work-agent_*.log`）对齐；发布中途失败的行不含发布后 SHA，耗时即失败时刻

## 已知边界（读取日志时注意）

1. **FAILED 行的版本区间可能为空**：在 git 检出步骤之前失败（参数校验、凭据自愈失败等）没有 SHA 可记；有 SHA 时 `发布前..` 后为空表示检出步骤失败
2. **首次生效的过渡发布**：某环境第一次跑带发布日志的新脚本时，若触发脚本自更新重入（旧脚本 exec 重启），该次记录的版本区间可能是「发布后..发布后」（旧脚本 exec 行不传 `AID_DEPLOY_ORIG_HEAD`）；从下一次发布起恢复正常。如需避免，可先把新脚本 scp 到服务器仓库对应 deploy/ 路径再执行发布
3. **写日志失败不影响发布**：记录动作带 `|| true` 兜底；日志文件缺失/不可写时发布照常进行
4. **日志无清理机制**：追加式单行记录，单次发布一行，无需轮转；如需清空可直接 truncate

## 关联

- 各脚本变更记录见脚本头部注释；agent2 首发验证记录见 git 提交 09ed602e / 3f7767ab / 8f5aebc1
- 环境与访问速查：[weekly-inspection.md §0](../audit/weekly-inspection.md)、[服务器部署现状.md](../../deploy/服务器部署现状.md)（注：243 私钥实际文件为 `deploy/id_rsa`，非文中所述 `deploy/ssh_key`）
