## 项目概览

本项目是企业员工智能代理系统，通过对话式 AI 处理企业员工的日常任务。系统使用国内大模型提供商（Qwen 和 ZhipuAI），支持多渠道接入（企业微信、钉钉、飞书）。系统支持多租户，可承载数百并发用户。

**设计原则**：稳定性和可预测性优先于创造力。专业、简洁的回复。不确定时诚实承认。不幽默、不娱乐、不学术猜测。

**安全原则**：敏感信息必须加密，不以明文形式返回给用户。

## 开发规范

**LLM 参数原则**：`max_tokens` 等参数仅用于限定单次生成的 token 上限（是否包含思考 token 以模型和提供商语义为准），不能替代费用或任务预算控制，严禁为了控制预算而压低该参数，否则可能截断必要的思考与结果，导致输出不完整甚至无实际输出；预算应通过实际用量计费、调用准入等机制管理。

详细规范见 [.claude/rules/](.claude/rules/) 目录：

| 文档 | 内容 |
|------|------|
| [.claude/rules/backend_dev.md](.claude/rules/backend_dev.md) | 后端开发规范，日志、错误处理、异步/Gunicorn、API 命名规范 |
| [受信技能与知识库导入接入指南](docs/guides/development/skill-db-and-knowledge-import.md) | 新增技能查库、文件上传、外部知识库导入或后台任务恢复时先读。优先复用 `ensure_db_pool`、`ImportLease` 和现有调度器。 |
| [.claude/rules/frontend_dev.md](.claude/rules/frontend_dev.md) | 前端开发规范 |
| [.claude/rules/testing.md](.claude/rules/testing.md) | 测试目录结构、分层规则、Fixtures、运行命令 |
| [.claude/rules/architecture.md](.claude/rules/architecture.md) | 系统架构、核心组件、扩展点 |
| [.claude/rules/database_dev.md](.claude/rules/database_dev.md) | 数据库表开发规范，包括表分类、租户隔离要求、变更记录 |
**开发流程**：三智能体开发流程由个人安装的 dev-workflow skill 承载（仓库不含），非平凡任务必读；项目特化约定见 [AGENTS.md 开发流程节](AGENTS.md#开发流程)。
| [.claude/rules/skill_integration.md](.claude/rules/skill_integration.md) | **外部技能包整合规范**：第三方（workbuddy/豆包等）技能包移植与增量合并流程，补丁清单核对、合并策略、三层验证、登记闭环。整合新技能必读 |
| [.claude/rules/billing_audit.md](.claude/rules/billing_audit.md) | **计费审计规范**：LLM/Embedding/ASR/视频调用点全量扫描 + 已计费五条件核对 + 工具入口 vs 渠道入口分离 + 同步/异步核对。新增计费调用点、修改计费函数、定期审计必读 |
| [.claude/rules/powershell.md](.claude/rules/powershell.md) | **PowerShell 脚本规范**：UTF-8 BOM、字符串插值用 `-f`、HTTP 用 curl.exe、外部 API 重试、写完强制 ParseFile 检查 |
| [.claude/rules/docs_style.md](.claude/rules/docs_style.md) | **文档写作规范**：箭头统一用 `->`（U+2192）、破折号统一用 `--`；编辑文档前先探测实际字符，避免视觉相同字符导致 Edit 失败 |
| [.claude/rules/knowledge_retrieval.md](.claude/rules/knowledge_retrieval.md) | **知识库检索规范**：所有搜索/读取知识库的工具、技能、独立 API 必须支持跨租户共享搜索（`load_shared_ranges` 三种模式 A/B/C），新增检索入口必读 |
| [.claude/rules/git_parallel_sessions.md](.claude/rules/git_parallel_sessions.md) | **并行会话 Git 协作纪律**：多会话共享工作区时 stash/rebase 前先盘点他方改动（遇脏区先问用户）、勤提交缩小脏区窗口、误丢先查 stash list/reflog |
| [.claude/rules/i18n.md](.claude/rules/i18n.md) | **多语言支持规范**：所有用户交互界面必须支持多国语言——前端文案走 `$t()` 禁止硬编码中文、后端 API 错误响应带 `error_code`、帮助文字中英同步；新增 UI 文案/接口/模板必读 |

**回答简洁**：每个响应不超过 5000 个 token
**代码输出**：只输出修改的部分，不要输出完整文件
**拒绝废话**：不要输出"让我们一步步分析"等开场白，直接给出解决方案
**不要复述问题**：直接回答，不要重复用户的问题
**避免长输出**：一次性输出 32000 个 token，会触发"output token maximum"错误

## 开发环境与验证

开始需要运行项目或自测的开发任务时，遵循 [AGENTS.md 开发环境与验证](AGENTS.md#开发环境与验证)。Windows 优先在 WSL2 内运行 Docker，其次使用 Docker Desktop。macOS 使用 Docker Desktop，Linux 使用 Docker Engine。本地容器无法满足验证时使用 agent3，并遵守 [真机部署授权](AGENTS.md#真机部署授权)。具体命令见 [开发环境手册](docs/guides/development/local-dev-environments.md)。

## Git 提交规范
**Git 提交与推送以 [AGENTS.md Git 提交规范](AGENTS.md#git-提交规范) 为准：master 禁止直接提交，合并须用户明确确认；其他分支可以按所用开发流程提交并推送。**
1. 提交前执行 `git fetch` 拉取远程最新代码
2. 提交/合并/cherry-pick 前先 `git branch --show-current` 确认当前分支，注意不要搞错分支——`codex/*` 是 luwei 的 codex 工作分支，其他成员偶尔可在其上做修补，但个人改动默认落 master 或自己的分支；发现误落他人在 `codex/*` 上的提交应及时迁回
3. 检查是否有冲突，如有冲突先解决冲突再提交
4. 提交后立即 `git push` 推送到远程

## 文档登记规范

所有调研、设计、开发计划文档都必须在 `docs/ideas.md` 中登记，包括：
- 新增调研报告 → 登记到「调研报告索引」或对应功能分区
- 新增设计文档 → 在对应分区添加条目，关联设计文档链接
- 新增开发计划 → 在对应条目补充开发计划链接

**不得遗漏登记**，确保 `docs/ideas.md` 始终是项目所有文档的完整索引。

### ideas.md 纯索引格式规范（强制）

`docs/ideas.md` 与 `docs/ideas_finished.md` 是**纯索引**，不是开发日志。**新增或更新条目时必须遵守**：

- 每个任务一行；`说明` 列只写**一句话（≤60 字）**，`状态` 列只写状态短语（可带 ≤20 字括号备注）；
- 开发进度、阶段明细、CR/测试结论等详情一律写入条目链接的设计/计划文档，**禁止在索引表格里写长文本**；
- 每次开发后先更新详情文档，再同步索引行的状态与一句话说明。

此规则以 [AGENTS.md](AGENTS.md#ideasmd-纯索引格式规范) 为详细出处，写入此处是为了强制生效——历史上多次出现条目说明膨胀到几百字的情况。

### 开发状态更新规范

- **开发完成时**：将条目从 `docs/ideas.md` 移动到 `docs/ideas_finished.md`，状态标记为 ✅ 已完成开发
- **部分完成时**：在 `docs/ideas.md` 中更新状态为 🔧 部分完成，并在说明中补充完成进度
- **开始开发时**：在 `docs/ideas.md` 中更新状态为 🔧 部分完成
- **新增开发内容时**：在 `docs/ideas.md` 对应分区添加新条目

