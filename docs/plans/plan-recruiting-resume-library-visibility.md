# BOSS 直聘简历库按账号可见（开发计划）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 服务层与 API：简历列表/详情/改删/评分/时间线/职位统计按可见范围过滤 | ✅ 完成（2026-12-18） | 服务层新增 `owner_user_id`，API 15 个简历端点与 `GET /jobs` 透传 |
| Phase 2 | 智能体工具层：按姓名取简历、职位库统计按可见范围 | ✅ 完成（2026-12-18） | legacy 三处与 durable 流两处（独立测试补修）同口径 |
| Phase 3 | 独立测试与 CodeReview（旧基线 `feat/boss-card-age-filter`） | ✅ 完成（2026-12-18） | 集成 224 通过（基线 211 + 新增 13）、相关单测 900+ 通过、启动检查三项通过；CR 无 P0/P1；16 个历史/环境失败经基线对照确认无关 |
| Phase 4 | 移植到 master 基线并重新回归 | ✅ 完成（2026-12-18） | 分支 `feat/resume-library-visibility`（基于 origin/master `5ba94b9e9`，提交 `60252452b`，源码自动合并无冲突）；招聘集成 224 通过、跟进/轮询集成 4 通过 1 跳过、`tests/unit/local_tools` 1264 通过 8 跳过、compileall/import/app 导入通过。环境遗留：本机镜像缺 `rfc8785`，`test_plugin_operations.py`、`test_runtime_plugin_tools.py` 收集失败（与本次无关，需按环境手册重建镜像） |
| Phase 5 | 合并前同步 master 并回归 | ✅ 完成（2026-12-19） | 合入 origin/master `93b9cb203`（合并提交 `1f357ed8f`，无冲突，仅 `docs/ideas_finished.md` 自动合并）；合并后招聘集成 7 个文件 157 通过、`tests/unit/local_tools/test_proxy_tool.py` 28 通过，退出码均为 0 |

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
