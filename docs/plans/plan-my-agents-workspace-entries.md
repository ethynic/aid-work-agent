# 「我的数字员工」集成企业微信Agent / 微信Agent 工作台入口开发计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|---|---|---|---|
| Phase 1 | 门户页追加两张工作台卡片（组件 + 中英文案 + 单测） | ✅ 完成（2026-12-04） | 单测 25 项、回归 55 项通过，前端构建通过；独立验证无 P0–P2。同日合并进 master，agent2 手动部署后验收。 |

## 需求来源

飞书《项目需求及修改清单》「智能客服」表第 6 行（2026-11-30，P1）：【企微聊天AI客服】这个也要作为 1 个智能体，展示在爱定义租户里面。

产品澄清（2026-12-04）：租户门户页面列出所有可用智能体，企业微信Agent 与微信Agent 也要放进去。这两者与其他智能体不同，有独立落地页而不是 web 聊天框，点击后要打开各自的页面。

## 现状

- 门户页是「我的数字员工」：`frontend/web/components/MyDigitalEmployees.vue`，路由 `/t/:tenant_id/my-agents`。调 `GET /api/subagents`，过滤 `main`，直用在前、副本在后，点卡片跳 `/t/{tenant_id}/chat/{agent_id}`。
- 企业微信Agent：命名路由 `tenant-wecom-agent`（`/t/:tenant_id/wecom-agent/:tab?`，`WecomAgentHub.vue`，会话记录 / 每日总结 / 自动聊天配置 / 定时消息发送）。
- 微信Agent：命名路由 `tenant-weixin-agent`（`/t/:tenant_id/weixin-agent`，`WeixinAgent.vue`）。
- 两个入口目前只挂在侧边栏「连接中心」子菜单（菜单键 `wecom_agent`、`weixin_agent`），全体租户用户可见，可被部署配置 `tenant_hidden_menus` 隐藏。
- 数字员工列表接口及共享缓存 `useSubagentList` 被 ChatContainer、MenuSidebar、ChannelConfig、WecomProxyTasks 等页面共用。

## 方案

只改门户页组件，不改接口、共享缓存、后端和数据库。

1. 页面本地追加两条工作台入口，排在数字员工列表最后，直用与副本的顺序不变。
2. 点击走命名路由 `tenant-wecom-agent`（默认会话记录 Tab）、`tenant-weixin-agent`，不进聊天框。
3. 可见性跟随侧边栏：`useTenantAuth().hiddenMenus` 含对应菜单键时不显示。所有租户一致，不单独为爱定义租户做开关。
4. 卡片名称复用侧边栏文案 `menu.connection.wecomAgent` / `weixinAgent`，图标复用侧边栏 SVG path（`MenuIcon` 渲染；`agentIcons.ts` 的图标数组按其文件头约定不可修改），简介与「进入」按钮新增中英文案。不显示 `agent_id` 小字，不出「定制」「删除」。
5. 无可用数字员工时保持原空状态，工作台入口仍可从侧边栏进入。

## 不做

- 不把两条入口并入 `GET /api/subagents` 或 `useSubagentList`：渠道绑定、代理任务选智能体、新会话页等下拉框会出现这两个非聊天智能体。
- 不改 `MenuSidebar.vue`。
- 不新增按租户的显示开关。

## 验收

- 单元测试 `frontend/web/__tests__/components/MyDigitalEmployees.test.ts`：
  - 两张工作台卡片渲染在数字员工之后，名称为侧边栏文案；
  - 点击卡片或「进入」跳对应命名路由，不跳 `/chat/...`；
  - 工作台卡片无「定制」「删除」按钮；
  - `hiddenMenus` 含菜单键时对应卡片不渲染；
  - 无可用数字员工时仍是原空状态；
  - 原有用例改用卡片类型选择器后继续通过。
- 容器内 `npm test -- web/__tests__/components/MyDigitalEmployees.test.ts web/__tests__/i18n` 与 `npm run build` 通过。
- 页面走查：租户前台 `/t/{tenant_id}/my-agents` 中英文各看一次，窄屏无溢出。
