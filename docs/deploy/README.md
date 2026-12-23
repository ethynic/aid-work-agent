# 部署文档索引

服务器部署相关**文档**统一放在本目录；`deploy/` 只保留服务器运行必需的配置文件与脚本（服务器开启了 sparse-checkout，`docs/` 不落工作区，见 [sparse-checkout-工作区瘦身.md](./sparse-checkout-工作区瘦身.md)）。

## 文档索引

| 文档 | 用途 |
|------|------|
| [服务器部署现状.md](./服务器部署现状.md) | 已部署环境运维入口：端口/目录/容器、日志、巡检、待办 |
| [生产发布备忘.md](./生产发布备忘.md) | 每批次发布的专项事项清单（随发布更新） |
| [生产环境部署.md](./生产环境部署.md) | 243 迁移历史档案（含存量库迁移踩坑、回滚步骤） |
| [生产环境部署指南.md](../guides/deployment/生产环境部署指南.md) | 通用新环境部署标准动作 |
| [sparse-checkout-工作区瘦身.md](./sparse-checkout-工作区瘦身.md) | 服务器 sparse-checkout 配置、回滚与踩坑 |
| [web-push-agent2.md](./web-push-agent2.md) | agent2 Web Push 启用步骤 |
| [myhongtao-image-proxy.md](./myhongtao-image-proxy.md) | 宏陶图片反向代理说明 |
| [wechat-rpa-connector-72.md](./wechat-rpa-connector-72.md) | 微信 RPA 连接器部署（lan-72 wx1，含标准化步骤与踩坑） |
| [济南诺度私有云部署.md](./济南诺度私有云部署.md) | 济南诺度混部私有云实例记录 |
| [济南诺度私有云验收报告.md](./济南诺度私有云验收报告.md) | 济南诺度交付验收记录 |
| [liaoyi/聊易私有云部署.md](./liaoyi/聊易私有云部署.md) | 聊易私有云（agent.0635easy.com）部署记录 |
| [liaoyi/错误日志排查_20261117.md](./liaoyi/错误日志排查_20261117.md) | 聊易上线首日错误日志排查 |
| [image-gen/README.md](./image-gen/README.md) | image-gen 生图推理容器（独立部署） |
| [redis/README.md](./redis/README.md) | Redis 配置说明 |

## deploy/ 运行时资产（不随文档迁移）

| 类别 | 文件 |
|------|------|
| Nginx 配置 | `agent.aidingyi.cn.conf`、`agent1/2/3.aidingyi.cn.conf`、`myhongtao.aidingyi.cn.conf`、`192.168.200.72.conf`、`liaoyi/`、`nuodu/` 下各 conf |
| Compose | `docker-compose.*.yml`、`liaoyi/`、`nuodu/`、`redis/`、`image-gen/` 下各 compose |
| 更新/部署脚本 | `agent_update*.sh`、`agent1/2/3_update.sh`、`deploy.sh`、`check_deployment.sh`、`sim.sh`、`test2dev.sh` |
| 备份/恢复 | `backup.sh`、`backup_daily.sh`、`backup_postgres.sh`、`restore_postgres.sh`、`nuodu/backup_daily_nd.sh`、`liaoyi/backup_daily_li.sh` |
| 启动/运行时 | `gunicorn.conf.py`、`fix_tmp.sh`、`kill_connections.py`、`env.sim.example` |
| 数据库 | `init-postgres.sql`、`init-postgres-logs.sql`、`db_update.yaml`、`nuodu/init-postgres*.sql`、一次性运维 SQL |

## Compose 文件分布约定（2026-11-30 定版）

**分界**：仓库根目录放**通用环境定义**（本地/测试/生产/Runner 主体），`deploy/` 及其子目录放**按服务器/按客户的覆盖层与独立部署资产**。两者不集中合并——compose 内的 build context、volume 挂载按文件所在目录解析，`scripts/` 与 `deploy/*.sh` 中 60+ 处引用按现有路径写死，移动需全量核对，收益不成比例。

| 位置 | 文件 | 用途 |
|------|------|------|
| 根目录 | `docker-compose.local.yml` + `local-data.yml`（可选叠加 `local.hostnet.yml`） | 本地开发（见开发环境手册） |
| 根目录 | `docker-compose.dev.yml` / `dev-tools.yml` | 开发调试工具 |
| 根目录 | `docker-compose.test.yml` / `test-db.yml` | 测试（test-db 由 SQL 测试自动管理临时库） |
| 根目录 | `docker-compose.prod.yml` | 生产 243 主体 |
| 根目录 | `docker-compose.agent-runner.yml` | Runner overlay（生产/各环境叠加） |
| 根目录 | `docker-compose.runtime-releases.yml` | 生产可选 overlay（runtime-releases 只读挂载） |
| deploy/ | `docker-compose.sim.yml` + `docker-compose.agent-runner.sim.yml` | 仿真环境（`sim.sh` 会拷贝到服务器工作区根目录使用） |
| deploy/ | `docker-compose.postgres.yml` | 独立 PostgreSQL 维护 |
| 不在仓库 | `docker-compose.main.yml`（诺度/聊易私有云） | 只存在于各私有云服务器工作区，由其更新脚本使用 |

**规则**：

1. 新增**通用环境**定义放根目录；按服务器/客户定制放 `deploy/`（含子目录），以 overlay 形式叠加主体定义，不复制主体 service 声明
2. 命名统一 `docker-compose.<环境或用途>.yml`；废弃的环境文件及时删除（git 历史可找回），不长期滞留根目录
3. 移动/重命名 compose 文件前必须全量核对引用：`grep -rn "docker-compose.<名>" scripts/ deploy/ docs/`
4. 服务器 sparse-checkout 不含根级文件时，根级 compose 由更新脚本拷贝或手工同步（同 `sim.sh` 模式）；私有云 `docker-compose.main.yml` 属服务器侧资产，仓库只留部署文档记录

## 常用入口

- 日常运维、日志、巡检：先读 [服务器部署现状.md](./服务器部署现状.md)
- 每次发布前：过一遍 [生产发布备忘.md](./生产发布备忘.md)
- 本地开发环境：见 [开发环境手册](../guides/development/local-dev-environments.md)