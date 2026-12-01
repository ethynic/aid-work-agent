# 独立后台运行时设计（Background Runner）

> 日期：2026-07-21
> 状态：已落地（`src/background_runner.py` + `docker-compose.{prod,test,dev,local}.yml` 的 `aid-agent-background` 服务）
> 关联消费方：[S1 发布调度执行框架](../system/publish-dispatcher-design.md)
>
> **2026-10-28 更新**：用户定时任务已随[定时任务重构（Runner 化）](../system/scheduled-task-runner-refactor-design.md)改为 `src/scheduler/dispatch.py` 到期循环提交 Runner（同进程，不再经 APScheduler/executor）。本文"用户 cron 任务经 APScheduler 迁移"的表述为迁移当时现状，系统任务部分仍然有效。

## 1. 背景与目标

### 1.1 改造前
- 生产部署：单容器 `aid-agent-api`，Gunicorn + UvicornWorker（默认 9 worker），入口固定 `gunicorn src.main:app`。
- 后台任务分两类：
  - **APScheduler**（`src/scheduler/manager.py`）：靠 Redis 分布式锁，仅抢到锁的 1 个 worker 启动调度器，承载用户 cron 任务 + 每日记忆总结 + 上下文压缩扫描。**但调度器线程仍跑在那个 HTTP worker 进程内。**
  - **`asyncio.create_task` 循环**（main.py lifespan）：4 个循环（memory/dedup/kf-timeout/instance-lock）每个 worker 都跑一份（#38 待处理）。

### 1.2 问题（用户定调）
后台定时任务与 FastAPI worker 绑定：
1. **占用 worker**：调度器 + 后台循环跑在 HTTP worker 进程内，消耗其内存/CPU，且与请求处理争抢资源。
2. **生命周期耦合**：worker 重启/崩溃 → 后台任务中断；滚动部署时新旧 worker 的后台任务交叉。
3. **无法独立扩缩**：加 worker 处理 HTTP 会同时增加后台任务副本（即便有锁也增加争抢与开销）。

### 1.3 目标
**后台定时任务运行在完全独立于 HTTP worker 的进程中**，不占用任何 worker；HTTP worker 只管 HTTP。后台运行时可独立部署、独立重启、独立扩缩。

## 2. 迁移范围

原 HTTP Worker 中的记忆清理、消息去重清理和企微客服人工会话超时检查已转为独立后台进程的 APScheduler 系统任务。同步清理仍由原函数执行，企微客服超时检查改为单次异步 tick。旧企微个人号存档轮询随渠道清退移除。

与消息请求生命周期绑定的 session queue 锁续期仍由处理请求的一侧负责。用户定时任务的到期认领和提交已由同一后台进程中的 `ScheduledTaskDispatcher` 承担，执行交给 AgentRunner。

## 3. 方案选型

| 方案 | 新依赖 | 是否占用 worker | 独立扩缩 | 评估 |
|------|--------|----------------|---------|------|
| **A. 独立 APScheduler 进程**（复用现有） | 0 | 否（独立进程） | 是 | ✅ **推荐**：零新依赖，复用已建好的 APScheduler+Redis 锁+系统任务+用户 cron，只是换个进程启动 |
| B. arq（Redis 队列） | arq + 新 worker 进程 | 否 | 是 | ❌ #38 已论证：当前全是周期 cron，无延迟任务/结果持久化需求，为不存在场景加依赖+双轨调度 |
| C. 自写 asyncio 轮询进程 | 0 | 否 | 是 | ❌ 丢掉 APScheduler 已有的 cron/interval/misfire/持久化能力，重复造轮子 |

**结论：方案 A**。后台运行时 = 一个独立进程，入口 `python -m src.background_runner`，启动 `BackgroundScheduler` + 注册全部后台任务，**不启动 FastAPI/Gunicorn**。最轻量、零新依赖，符合「轻量优先」。

## 4. 架构与进程模型

```
改造前：
  aid-agent-api 容器
    └── Gunicorn
          ├── Worker 1 (HTTP + APScheduler[抢到锁] + asyncio loops)  ← 后台任务寄生
          ├── Worker 2 (HTTP + asyncio loops)                         ← 循环重复
          ├── Worker 3 (HTTP + asyncio loops)                         ← 循环重复
          └── Worker 4 (HTTP + asyncio loops)                         ← 循环重复

改造后：
  aid-agent-api 容器（HTTP）
    └── Gunicorn
          ├── Worker 1 (纯 HTTP)
          ├── Worker 2 (纯 HTTP)
          └── Worker N (纯 HTTP)              ← 不再启动调度器/后台循环

  aid-agent-background 容器（后台运行时，独立）       ← 新增
    └── python -m src.background_runner
          ├── BackgroundScheduler（系统任务、清理及发布调度）
          ├── ScheduledTaskDispatcher（用户定时任务到期认领与提交）
          └── recap 等后台消费者
```

后台运行时进程负责调度和后台消费。健康状态由容器读取心跳文件判断。

## 5. 部署形态（已确认：A 新增独立 Docker 服务）

**A：新增独立 Docker 服务 `aid-agent-background`**
- `docker-compose.prod.yml` 加 `aid-agent-background`：同镜像，`command` 覆盖为 `sh -c "/usr/local/bin/fix_tmp.sh && exec gosu appuser python -m src.background_runner"`，复用同一套 volumes/env（代码、配置、日志、storage、redis），不映射 HTTP 端口。
- 健康检查：每 30 秒更新 `storage/.bg_runner_alive`，生产 Compose 以两分钟内的文件更新时间判活。
- 资源限额独立配置（cpu/memory reservations 低于 HTTP 容器）。
- 与 HTTP 容器完全解耦：独立重启/扩缩/资源限额。部署团队多管 1 个容器。

## 6. 任务归属

| 任务 | 归属 |
|---|---|
| 每日记忆总结、上下文压缩扫描、记忆清理、去重清理、企微客服超时检查、S1 发布调度 | 后台进程内的 APScheduler |
| 用户定时任务（到期认领、恢复驱动与提交） | 后台进程内的 `ScheduledTaskDispatcher`，见[定时任务重构设计](../system/scheduled-task-runner-refactor-design.md) |
| session queue 锁续期 | 处理请求的一侧 |

## 7. 单实例与启停

- 后台进程启动 `scheduled_task_manager`。APScheduler 通过 `CacheKeys.SCHEDULER_LOCK` 对应的 Redis 锁协调启动，锁被占用时后台重试接管。
- 用户任务的到期调度由数据库行锁与 `occurrence_key` 条件协调，与 APScheduler 的启动锁分别生效。
- 收到停机信号后，后台进程停止调度器和消费者并关闭数据库连接池。

## 8. S1 发布调度接入

S1 的 `PublishJobDispatcher` **注册到 background runner 的 APScheduler**（每分钟 interval 系统任务），**不再写进 main.py lifespan**。

- `src/background_runner.py`：初始化资源 → `scheduled_task_manager.start()` → 在 `_register_system_jobs` 新增 `PublishJobDispatcher` interval 任务。
- `main.py` lifespan：HTTP Worker 负责 API 生命周期，调度器由后台进程启动。
- 对应更新 [publish-dispatcher-design.md](../system/publish-dispatcher-design.md) §8/§9。

## 9. 配置

Compose 用 `SERVER_MODE=background` 标记后台服务，实际由 `python -m src.background_runner` 入口启动。

## 10. 迁移与回滚

原 `RUN_BACKGROUND_IN_WORKER` 开关回退方案已撤销。当前进程入口和健康检查以目标环境的 Compose 配置为准。

## 11. 运行检查

- 后台容器退出后的重启策略和心跳健康检查由目标环境 Compose 管理。
- 容器健康仅说明后台进程持续写入心跳。定位系统任务异常时，需看 APScheduler 是否取得启动锁及目标任务日志。
- 用户定时任务的提交与恢复按[定时任务重构设计](../system/scheduled-task-runner-refactor-design.md)核对。
