# AskUser 多题交互优化开发计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 0 | 原卡片上的逐题推进预览 | ✅ 完成（2026-12-01） | Edge 验证必答停留、自动推进、末题原位提交和右上角忽略入口。 |
| Phase 1 | Web 对话卡片接入 | ✅ 完成（2026-12-01） | 独立 Web 164 项、后端 56 项和 Web 构建通过，真实页面经模拟 API 浏览器验证。 |

## Phase 0 交互验证

[现有设计与本次调整](../system/design-ask-user-interactive-question.md#web-multi-question-ui) · [预览生成脚本](../prototypes/ask-user/preview.mjs)

安装项目现有前端依赖后，从仓库根目录运行 `node docs/prototypes/ask-user/preview.mjs <输出文件.html>`。脚本编译当前版本的实际组件与样式，提交入口使用本地模拟。

用 Playwright 和 Edge 在 320、390、736 px 下检查左上角标题只出现一次，题头下方直接显示题目。验证必答单选与多选空答停留、文字空白停留、单选自动前进、返回保留草稿、末题原位提交，以及右上角灰色「忽略这些问题」触发整组跳过。真实提交链路留到 Phase 1 验证。

## Phase 1 Web 对话卡片接入

1. 在 `QuestionCard.vue` 将表单标题合并到左上角，将分页右箭头标为「下一题」，加入必答前进校验、多题单选显式确认后自动前进，并让末题在同一位置显示「提交」。复用现有布局、草稿和校验。
2. 让末题单选确认调用既有 `submit()`，将整组忽略入口移到卡片右上角，使用灰色文字「忽略这些问题」。核对同一次作答只提交一次、必答定位、失败重试、选填、整组跳过和历史回显。
3. 按常规风险流程完成自测和独立验证。在项目容器运行相关组件测试与 Web 构建，通过真实 Web 对话入口验证单题和 2–5 题、桌面和窄屏、键盘切题、返回修改及末题提交。完成后更新本计划和索引。

开发基线为 `origin/master` 的 `a96880edb`，工作分支为 `codex/ask-user-card-flow`。容器使用 WSL2 Docker，Compose 项目为 `aid-ask-user-card-check`，挂载该分支工作区。

- 前端先更新交互断言，旧实现有 5 项因交互缺失失败。最终独立回归 164 项通过，覆盖卡片、消息投影、会话控制和历史回显。`docker compose -p aid-ask-user-card-check -f docker-compose.dev-tools.yml run --rm web run build` 退出 0。
- 后端容器运行 `tests/unit/tools/test_ask_user_tool.py` 和 `tests/unit/services/agent_runner/test_ask_form.py`，56 项通过。工具参数描述提示仅按需生成补充说明。
- Edge 在真实租户聊天页面用模拟 API 验证 1–5 题、1280 与 390 px、等待身份绑定、单次结构化提交、整组忽略和应用后的历史。组件另在 320、390、736 px 验证键盘与窄屏。在线环境留待部署验收。
- 源码审查发现活跃卡片和聊天正文重复显示同一标题，已修复并独立复验。历史摘要和不同的澄清正文继续显示。最终审查无阻断项。
