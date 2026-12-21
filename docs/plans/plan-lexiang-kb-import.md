# 乐享知识库导入开发计划

2026-12-12 追加的任务接管、原子入库与结算规则见[三类导入计划](plan-knowledge-import-reliability.md)。乐享继续复用腾讯文档调度器，替换失败保留原有映射与文档。

> 2026-12-04 立项。对接资料快照：`ext/lexiang-openapi-integration.md`（官方站 https://lexiang.tencent.com/wiki/api/）。
> 目标：通过乐享 OpenAPI 读取客户现有乐享知识库内容，导入自有知识库。整体骨架复用腾讯文档导入（`src/services/tencent_docs/`）。

## 1. 与腾讯文档导入的差异

| 维度 | 腾讯文档 | 乐享知识库 |
|---|---|---|
| 凭据 | OAuth（用户级，tenant+user 绑定） | AppKey/AppSecret（**租户级**，租户管理员在后台上传） |
| Token | OAuth access_token + refresh 懒刷新 | client_credentials 换 token，2h 有效，**必须 Redis 缓存**（token 接口限 20 次/10 分钟） |
| 目录 | drive 平铺文件夹列表 | Team（团队）→ Space（知识库）→ Entry 树（递归） |
| 内容 | doc v3 tree / 400010 降级导出 DOCX | page → `content?content_type=html`（HTML 转 Markdown）；file → 详情 `links.download`（60 分钟有效，取到即下载） |
| 变更检测 | last_modify_time | entry `updated_at`（ISO 字符串，TEXT 原样存比对） |
| 写操作头 | 无 | 仅写操作/AI 需要 x-staff-id（导入纯读，不需要） |

## 2. 范围（Phase 1，用户已确认 2026-12-04）

- 凭据粒度：**租户级**（`lxkb_credentials` 按 tenant_id 唯一；绑定入口限租户管理员）
- 导入类型：**page + file**。page 拉 HTML 转 Markdown 入库；file 取下载链接下载原文件走 `knowledge_service.upload_document` 管线；video/audio/smartsheet 预检即拒绝并给出明确文案
- page 内联附件（`/kb_files/{id}`）Phase 1 不跟进下载（树上 file 节点单独覆盖），计划文档登记限制

## 3. 实现结构

| 模块 | 说明 |
|---|---|
| `src/db/lxkb_import.py` | 四表 CRUD：`lxkb_credentials`（tenant 唯一，app_key + app_secret_enc Fernet 加密）/ `lxkb_import_batches` / `lxkb_import_items` / `lxkb_imported_docs`；增量进 `deploy/db_update.yaml` + 全量进 `deploy/init-postgres.sql` |
| `src/services/lexiang_kb/client.py` | `LexiangClient`：token 获取（Redis 缓存 per app_key，TTL 7000s，解绑失效）、teams/spaces/entries/entry/content/download、429 退避、JSON API 解析；错误类 LexiangError/RateLimitError/AuthError |
| `src/services/lexiang_kb/credentials.py` | 租户级 save/get/status/delete（脱敏视图，secret 不出 API） |
| `src/services/lexiang_kb/import_service.py` | create_batch（预检：类型支持 + 无变化跳过）/ execute_item（page→markdownify→.md；file→下载→upload_document）；source_type=`lexiang_kb`，分类「乐享知识库导入」 |
| `src/services/tencent_docs/import_scheduler.py` | 构造函数扩展注入 batch_db/item_db/lock 前缀（默认 tdoc，零回归），乐享复用同一调度器（Redis 单副本锁 + 10s 扫描 + 并发 2 + 退避重试全部复用） |
| `src/api/knowledge_lxkb.py` | `/api/knowledge/lxkb`：auth（GET/POST/DELETE，POST/DELETE 限租户管理员）/ teams / spaces / entries（树浏览代理，token 不下发）/ imports（创建/列表/详情/重试）；error_code 按 i18n 规范 |
| 前端 | `frontend/web/components/knowledge/LexiangImport.vue` + 路由 `knowledge/lxkb-imports`；凭据绑定卡片（管理员）+ 团队/知识库/树浏览 + 选择导入 + 批次进度；文案全走 `$t()`（zh-CN/en 同步） |
| `src/background_runner.py` | 启动乐享调度器实例 |

## 4. 已知限制与风险

1. **AppKey 绑定团队授权时 `/kb/teams` 不可调用**：浏览依赖团队列表，此场景报明确指引（让客户改授权范围）；手动 space_id 高级入口留 Phase 2
2. token 频率限制 20 次/10 分钟 -> 缓存键进 `CacheKeys`、更新 `cache_usage.md`、解绑时主动失效
3. 附件解析切片（chunked-content）Phase 1 不接：file 直接下载原件走自有解析管线，不依赖乐享 parse_status
4. AppSecret 只落加密库，不进仓库/日志；本次会话中出现的测试 AK/SK 视为测试凭证，禁止写进任何文件

## 5. 验证

- 单测：`tests/unit/services/test_lexiang_*.py`（client token 缓存/错误分类、credentials 加密与脱敏、import_service 预检与执行、调度器注入）
- 前端 build + `npm run check:i18n`
- 真机联调用测试 AK/SK（用户已注册），跑通：绑定 → 浏览树 → 选 page+file 导入 → 知识库检索可见

## 6. 进度

- [x] 计划文档 + ideas.md 登记
- [x] DB 表 + 增量
- [x] client / credentials / import_service
- [x] 调度器复用改造（TdocImportScheduler 注入 batch_db/item_db/lock_prefix/log_name/task_name）
- [x] API + 路由注册（/api/knowledge/lxkb，凭据上传限租户管理员）
- [x] 前端页面 + i18n（LexiangImport.vue + 路由 + 知识库页导入菜单；build/check:i18n 过）
- [x] 单测（38 个新用例全绿；tdoc 回归 59 个全绿）
- [x] 独立 CodeReview（2026-12-04：P0-1 execute_item 未注入/P1-1 entry_updated_at 取值反序已修，6 条 P2 全部处理；租户隔离/敏感信息/调度器回归/迁移合规/前端守卫均无问题）
- [ ] 真机联调（测试凭证）
