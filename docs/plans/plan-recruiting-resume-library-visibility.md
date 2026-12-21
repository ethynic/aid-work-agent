# BOSS 直聘简历库按账号可见（开发计划）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 服务层与 API：简历列表/详情/改删/评分/时间线/职位统计按可见范围过滤 | ✅ 完成（2026-12-18） | 服务层新增 `owner_user_id`，API 15 个简历端点与 `GET /jobs` 透传 |
| Phase 2 | 智能体工具层：按姓名取简历、职位库统计按可见范围 | ✅ 完成（2026-12-18） | legacy 三处与 durable 流两处（独立测试补修）同口径 |
| Phase 3 | 独立测试与 CodeReview（旧基线 `feat/boss-card-age-filter`） | ✅ 完成（2026-12-18） | 集成 224 通过（基线 211 + 新增 13）、相关单测 900+ 通过、启动检查三项通过；CR 无 P0/P1；16 个历史/环境失败经基线对照确认无关 |
| Phase 4 | 移植到 master 基线并重新回归 | ✅ 完成（2026-12-18） | 分支 `feat/resume-library-visibility`（基于 origin/master `5ba94b9e9`，提交 `60252452b`，源码自动合并无冲突）；招聘集成 224 通过、跟进/轮询集成 4 通过 1 跳过、`tests/unit/local_tools` 1264 通过 8 跳过、compileall/import/app 导入通过。环境遗留：本机镜像缺 `rfc8785`，`test_plugin_operations.py`、`test_runtime_plugin_tools.py` 收集失败（与本次无关，需按环境手册重建镜像） |
| Phase 5 | 合并前同步 master 并回归 | ✅ 完成（2026-12-19） | 合入 origin/master `93b9cb203`（合并提交 `1f357ed8f`，无冲突，仅 `docs/ideas_finished.md` 自动合并）；合并后招聘集成 7 个文件 157 通过、`tests/unit/local_tools/test_proxy_tool.py` 28 通过，退出码均为 0 |
| Phase 6 | 评审修复：简历图片按可见范围校验、按姓名自动关联改精确同名 | ✅ 完成（2026-12-20） | 开发（含一次回炉）→ 独立测试 → 只读 CR 通过，无 P0/P1。独立测试：图片可见范围 10、近似姓名 76、招聘回归 98、文件路由回归 43 + 64、`tests/unit/local_tools` 1268 通过 8 跳过、前端 12 通过；compileall、`import src.main`、前端构建与 i18n 检查通过。合并前组合验证（与 `feat/boss-inbound-greeting` 的合并结果）：PostgreSQL 集成 17 个文件 340 用例通过（其中 1 个 master 既有用例按新口径调整后复跑，见问题 5） |
| Phase 7 | 评审修复后同步 master 并合并 | ✅ 完成（2026-12-21） | 先合入 origin/master `f476a9170`（无冲突）。master 候选提交（含 `3ed5c3769`）上启动检查通过，CLI 12 个测试文件、`tests/unit/local_tools` 1308 通过 8 跳过、`tests/unit/services/agent_runner` 625 通过、PostgreSQL 集成 18 个文件 343 通过。用户确认后合并进 master，部署验证待指示 |

## 评审修复（2026-12-19 评审，2026-12-20 修复）

### 问题 5 [P1] 简历图片未纳入账号权限

- **触发条件**：`GET /api/files/{file_id}`（内联预览）与 `/api/files/{file_id}/download`（下载）没有任何权限依赖；普通用户手里留有他人简历图片的旧链接（升级前同租户列表接口已返回 `images.file_id`），或拿到任何泄露的 file_id，即可匿名或登录态直接预览/下载他人简历截图。
- **改动**：
  - `src/services/recruiting_resume_service.py` 新增只读函数 `resume_file_visible(tenant_id, file_id, *, owner_user_id)`：`images @> %s::jsonb` 查是否有简历引用该文件（带 tenant_id 时限本租户），`owner_user_id` 非 None 追加 `user_id = %s`；没有任何简历引用返回 `None`（非简历文件保持原有投递行为），有引用返回 `True/False`；`tenant_id` 为 None（无租户上下文）时 `owner_user_id is None`（已认证管理员的全局视图语义）可见，其余（匿名占位、无租户的普通账号——简历是租户功能）不可见。
  - `src/main.py` 两个文件路由增加 `request` 参数，`_ensure_resume_file_visible` 按 `src/api/recruiting_operator._resume_owner_user_id` 同口径（`is_tenant_admin` 判定管理员）解析身份三态——匿名传永不匹配的空串占位（不落 `owner_user_id=None`，避免被当成管理员）、管理员传 None、普通账号传 user_id——并调用上述函数，不可见按原「文件不存在或已过期」404，不泄露存在性；文件不存在仍是 404；同步 DB 查询经 `asyncio.to_thread` 在 async 路由中执行。
- **匿名消费方核对**：`recruiting_notify_service`（企微通知只发文本，无图片 URL）、`recruiting_resume_timeline_service` 均不外发简历图片的 `/api/files/...` 地址；前端仅 `ResumeDetail.vue` 渲染简历图片（列表页只显示张数）。无合法的匿名简历图片消费方。
- **前端改动**：`ResumeDetail.vue` 预览改为带 `Authorization` 头 fetch blob 后用对象 URL 展示（卸载/重载时统一 revoke；加载失败的主图区与缩略图降级提示，不白屏不静默），下载改为带鉴权头 fetch blob 后复用 `frontend/web/utils/download.ts` 的 `downloadViaBlob` 保存；`zh-CN`/`en` 新增 `recruiting.resume.detail.imageUnavailable` 文案。职位详情、数据看板等非简历页面的图片直链不动。
- **测试**：新增 `tests/integration/test_recruiting_file_visibility.py`（10 用例：他人 manual/boss/boss_inbound 图片与无归属简历图片 404、本人与管理员 200、已登录管理员无租户上下文 200、匿名简历图片 404、非简历文件普通用户与匿名保持 200、共享文件任一可见引用即可见），修复前拒绝用例全失败（路由当时尚无 request 鉴权链路），修复后 10 通过；`ResumeDetail.test.ts` 覆盖预览/下载带 Authorization 头、404 降级、卸载释放，12 用例通过。
- **master 既有用例的调整**：合并前组合验证（2026-12-20，与 `feat/boss-inbound-greeting` 的合并结果）暴露出 master 既有用例 `tests/integration/agent_runner_service/test_local_resume_flow.py::test_actual_detail_vl_covered_fee_insert_match_and_shared_image_delivery` 仍按旧行为匿名下载简历图片并断言 200，组合状态下 1 失败 / 339 通过。该用例验证的是「落盘的简历图片能经文件路由原样投递」，与本修复的预期不冲突，只改测试：下载探针 `file_download_probe.py` 挂上与 `src/main.py` 相同的 `TenantContextMiddleware`，用例改为断言匿名 404、简历所属账号（真实 token + `X-Tenant-Id`）200 且字节一致。调整前在本分支单独复现为 404 失败，调整后 `test_local_resume_flow.py` 与 `test_shared_worker_artifacts.py` 共 6 通过（非简历文件的匿名投递仍为 200）；同步到合并结果后复跑 `test_local_resume_flow.py`、`test_shared_worker_artifacts.py`、`test_local_inbound_flow.py`、`test_recruiting_file_visibility.py` 共 25 通过。这次调整顺带补上了真实中间件链路的覆盖：此前的可见范围用例直接替换 `get_current_tenant_id`，不经过中间件；现在验证了普通账号经真实 `TenantContextMiddleware` 能取到本人简历图片。
- **遗留风险**：每次 `/api/files` 投递多一次只读查询（含匿名的非简历公开文件），文件投递从此依赖数据库可用；`bs_recruiting_operator_resumes.images` 没有索引，`images @> %s::jsonb` 在已登录请求里是本租户范围内的扫描、匿名请求里是跨全部租户的扫描——当前数据量下可接受，数据量上来后再评估给 `images` 建 GIN 索引（本次不做迁移）。没有「已登录普通账号但无租户上下文」的用例（服务层该分支返回不可见，逻辑直接）。

### 问题 6 [P2] 权限过滤后可能误关联近似姓名

- **触发条件**：`_resume_match_brief` / `_find_resume_id_by_name` 用 `list_resumes(keyword=姓名)` 模糊包含搜索，精确同名列表为空时回退全部模糊结果——乙账号有「张三」、甲（普通账号）只有「张三丰」时，甲向「张三」发消息会把沟通记录回写、话术摘要挂到本人「张三丰」上。
- **改动**：`recruiting_resume_service.py` 新增 `latest_resume_by_exact_name(tenant_id, candidate_name, *, owner_user_id)`（`candidate_name = %s` 区分大小写全等，`ORDER BY created_at DESC, id DESC LIMIT 1` 轻量行）；两个 helper 改用它，可见范围无精确同名返回 `None`，不再回退模糊结果；签名与返回结构不变，`cloud_flow.py` / `domain_flow.py` / legacy 调用方零改动；`list_resumes(keyword=...)` 模糊搜索保持不变。
- **测试**：`test_recruiting_send_writeback.py`（legacy + durable 发消息回写各 3 用例）、`test_recruiting_send_script.py`（legacy + durable 话术摘要各若干用例）、`test_recruiting_notify.py`（legacy + durable 单人通知）覆盖近似名不关联、精确名照常、同名取最新、管理员跨账号精确关联；修复前 6 个「近似名不得关联」用例失败（resume_id 被解析到近似名简历），修复后三文件 76 用例全通过。
- **遗留风险**：自动关联口径收紧后，候选人 BOSS 昵称与简历库姓名不完全一致时不再自动关联（旧行为也只在模糊命中时才偶发关联，属预期收紧）。

## 背景与目标

客户反馈：【Boss直聘】简历库需要增加权限，管理员能看到所有的，普通账号只能看到自己账号爬下来的；现在同租户下谁都能看到全部。

现状：简历表 `bs_recruiting_operator_resumes` 自首版起就有 `user_id` 列，三条入库路径（页面补录、CLI 工具 `boss_resume_detail`、领域流 `recruiting_writers.write_resume`）都写入当前账号；但服务层所有查询只按 `tenant_id` 过滤，没有用到 `user_id`。

目标：

1. 管理员可见、可操作本租户全部简历，行为不变。
2. 普通账号只见、只操作自己账号采集或录入的简历。

## 规则

- **管理员**：`role` 为 `tenant_admin` 或 `platform_admin`，判定复用 `src/saas/permissions/checker.is_tenant_admin`；平台管理员带 `X-Tenant-Id` 代管租户时同样全量可见。
- **普通账号**：其余角色，仅可见 `user_id` 等于本人的简历。
- **按 ID 越权**：普通账号访问他人简历及其子资源（详情、修改、删除、重新评分、沟通记录、邀约、企微通知留痕）一律按「简历不存在」返回 404，与现有跨租户口径一致，不泄露存在性。
- **简历图片同口径**：`GET /api/files/{file_id}` 与 `/api/files/{file_id}/download` 对被简历 `images` 引用的文件按同一可见范围校验（管理员全租户、普通账号仅本人、匿名一律拒绝）；没有任何简历引用的普通文件（聊天图片、视频、素材等）不受影响，保持原有投递行为。
- **按姓名自动关联**：发消息回写沟通记录、话术模式取简历摘要、单人通知留痕等自动关联只在可见范围内取精确同名（区分大小写全等）的最新一份简历，无精确同名不关联、不带摘要、不回写；列表页 `keyword` 模糊搜索是产品功能，保持不变。
- **无归属人的简历**：`user_id` 为空的记录仅管理员可见。
- **页面补录**：`source=manual` 的简历归创建人。

## 改动点

服务层沿用现有约定：`tenant_id` / `user_id` 显式传参。新增关键字参数 `owner_user_id`，`None` 表示不过滤（管理员与内部调用），非 `None` 表示追加 `user_id = %s` 条件。

1. `src/services/recruiting_resume_service.py`：`list_resumes`、`list_distinct_jobs`、`get_resume`、`update_resume`、`delete_resume` 增加 `owner_user_id`。
2. `src/services/recruiting_job_service.py`：`count_job_resumes`、`list_jobs` 增加 `owner_user_id`，职位卡「简历 N · 匹配 M」按可见范围统计，与下钻简历列表一致。
3. `src/services/recruiting_resume_timeline_service.py`：`delete_comm_log`、`update_invitation`、`delete_invitation` 按 `resume_id` 关联简历属主过滤；其余时间线函数由 API 层的 `get_resume` 存在性校验兜住。
4. `src/api/recruiting_operator.py`：新增 `_resume_owner_user_id(request)`，全部简历端点与 `GET /jobs` 传入可见范围。
5. `src/local_tools/proxy_tool.py`：`_resume_match_brief`、`_find_resume_id_by_name`、`BossJobsListTool` 按受信 `user_id` 解析可见范围（角色查 `users` 表后复用 `is_tenant_admin`）。普通账号经智能体按姓名取简历时只命中本人简历。

不改表结构、不做数据迁移、不改前端。简历列表与详情响应中的 `user_id` 字段保持原样。

## 不在本次范围

- 通知设置与通知补推、职位与话术：租户内共享的配置，不属于简历数据。
- BOSS 候选人绑定接口（`/api/boss-conversation/bindings`）引用他人简历 ID 的归属校验：该路径不展示简历内容，作为后续加固项单独处理。

## 验证

真实 PostgreSQL 集成测试（改动前基线：招聘相关 9 个集成测试文件 211 通过）：

- 管理员：列表、详情、统计为全租户，行为与改动前一致。
- 普通账号：列表、筛选、职位下拉只见本人；他人简历 ID 的详情、修改、删除、重新评分、沟通记录、邀约、通知留痕读写均 404；按 ID 改删他人简历的沟通记录、邀约均 404。
- 无归属人的简历仅管理员可见。
- 职位列表的简历数与匹配数按可见范围统计。
- 智能体工具：普通账号按姓名只命中本人简历，管理员仍为全租户。
