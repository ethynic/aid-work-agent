# 企业 Web 会话执行过程优化计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|---|---|---|---|
| 交互稿 | [设计](../system/web-chat-progress-design.md)与[离线原型](../prototypes/web-chat-progress/index.html) | ✅ 完成（2026-12-12） | 48 个场景，Edge 和容器 Chromium 各检查 3 种宽度，Edge 演示与主要控件交互通过 |
| Phase 1 | 会话执行过程与正文流式展示 | ✅ 完成（2026-12-12） | Web 282 例、构建和浏览器验证通过，独立回归有两项既有异常。源码评审通过，未部署 |
| Phase 2 | 有明确总量的业务进度 | 📋 待开发 | 可选，需先确认业务数据源 |

## 实施与验证

1. 依据[调研](../research/web-chat-execution-progress-20261212.md)和评审意见，先覆盖现有快照的状态优先级、孤立与重复工具事件、历史压缩和部分产物。展示逻辑独立于文件和回复提取。
2. 在 MessageItem 同一消息内更新当前动作与折叠活动。复用 QuestionCard、DurableTaskStatus 和已有控制入口。验证普通、调试、旧会话、窄屏、键盘展开、切换会话及恢复任务。按项目要求执行相关容器测试、构建和独立验证。
3. 实现正文增量预览。先验证模型生成完成前可见首段，工具参数、思考内容不可见，累计快照可重连、可替换，终态正文和用量仅确认一次。覆盖原有非流式模型和旧客户端。
4. 有明确计数和范围时再评估场景 14。缺少总量时保留动作描述。若需改动跨模块契约，另行核对兼容性和验证范围。

## Phase 1 验收范围

本地 WSL2 Docker Engine，工作区 `dev/web-chat-progress`，开发基线为 `3f38092ab`，交付前快进到 `origin/master` 的 `350463a77`。使用 [开发环境手册](../guides/development/local-dev-environments.md) 的容器入口。真实浏览器测试由回环 HTTP 服务模拟外部模型，无真实付费请求或部署。

### 结果与限制

- 自测新增用例先失败再通过。Python 定向 214 项、Web 213 项、生产构建、存储 18 项和浏览器 1 项通过。独立 Web 验证扩大到 27 个文件、282 项，均退出 0。生产构建保留现有包体积提示。
- 独立 Python 回归 820 项断言通过，但容器退出 87。单独复现既有 `test_ensure_runtime_lease_lost_fails_scope` 注册进程退出钩子。排除此例重跑 819 项退出 0。独立 PG 回归 27 项通过、1 项失败，原 `test_real_original_local_ack_ready_sweep_publishes_once_and_event_fault_keeps_blocked_claim` 的 Worker 测试配置缺少 `slot_concurrency`，在通知逻辑前退出。排除此例后 27 项退出 0。两处对应代码与主分支一致。
- 新基线没有更改前端、Runner 或模型模块。独立复验正文与推理回传 24 项、存储 18 项、浏览器 1 项、7 个模块编译导入均退出 0。只读评审核对了根调用范围、工具分片、用量归属、快照写入与重连、终态覆盖和前端展示，未发现新增阻断问题。

### 复现命令

- 模型增量、工具分片、异常、用量和已有推理回传。运行 `docker compose -f docker-compose.dev-tools.yml run --rm -T python tests/unit/services/agent_runner/test_web_draft.py tests/unit/services/agent_runner/test_deepseek_reasoning_roundtrip.py tests/unit/llm -p no:cacheprovider -q`，既有智谱视觉单测需非空本地占位配置。
- 进度展示、消息归并、会话恢复及观察协议。运行 `docker compose -f docker-compose.dev-tools.yml run --rm -T web test -- web/__tests__/components/MessageItem web/__tests__/utils/runnerMessages web/__tests__/utils/runnerAskMessages web/__tests__/composables/useAgentRunner web/__tests__/composables/useAgentMultiSession web/__tests__/composables/useAgentVerbose web/__tests__/api/runner` 和同容器 `web run build`。
- 写入与归属。运行 `docker compose -f docker-compose.test-db.yml run --rm -T sql tests/integration/agent_runner_service/test_storage.py -p no:cacheprovider -q`。
- 构建产物验证。运行 `docker compose -f docker-compose.test-db.yml run --rm -T sql tests/integration/agent_runner_service/test_runner_events_real_ui.py::test_actual_built_ui_event_stream_queries_original_worker_then_refresh_detach_and_find_terminal -m real_browser -p no:cacheprovider -q`。首段到达后暂停模型，刷新仍显示同一首段，放行后仅一份最终回复。1280px 和 390px 截图验证正文，窄屏原有顶部标题空间有限，未调整导航。
