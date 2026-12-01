# 金山文档知识库导入接入计划（Phase 2A：kdocs 个人版）

> 创建：2026-11-30。前置调研：`ext/kdocs-integration/`（两份对接方案 + 官方文档快照 docs-official-kdocs/ 10 篇 + docs-official/ 29 篇，均带 raw HTML 可溯源）。前置计划：[腾讯文档知识库导入](plan-tencent-docs-knowledge-import.md)（Phase 1，复用其沉淀）。

## 1. 背景与体系决策

产品需求延续：租户用户把既有文档系统的文档导入本系统知识库。金山体系经调研（2026-11-30）确认为**两套完全独立的开放平台**，凭据与 API 互不通用：

| 体系 | 平台 | 面向 | 对接模式 |
|------|------|------|---------|
| **金山文档个人版（kdocs.cn）** | developer.kdocs.cn | C 端个人用户 | OAuth 用户授权，读用户个人文档 |
| **WPS 365（wps.cn）** | open.wps.cn | B 端企业租户 | 企业自建应用（client_credentials 读团队盘 + 用户授权读个人盘） |

**范围决策（2026-11-30，用户确认）：先 kdocs 后 WPS365。**

- kdocs 与腾讯文档形态几乎同构（OAuth 用户授权 + 个人文件枚举 + 下载），可直接复用 Phase 1 沉淀的 oauth / credentials / scheduler / 前端模式，落地最快 → 定为 Phase 2A（本计划）
- WPS365 前置审核周期长（权限申请 + 数据权限圈定两道审核），审核发起应尽早，方案细化为 Phase 2B（见 §8，Phase 2A 收尾后展开）

## 2. 关键技术事实（已对照官方快照核实，2026-11-30）

| 维度 | 现状 |
|------|------|
| 开放平台 | https://developer.kdocs.cn ，需注册「服务商」并创建应用，**审核通过后发 APPID（SX 开头）+ APPKEY**；建议开发期用测试应用（审核快、限频低），上线换正式应用 |
| OAuth 授权页 | `GET https://developer.kdocs.cn/h5/auth?app_id=&scope=,&redirect_uri=&state=`；回调带 `code&state`，**code 5 分钟有效**（过期 20001） |
| 换 token | `GET /api/v1/oauth2/access_token?code=&app_id=&app_key=`（**GET + query 拼 app_key**，与 WPS365 POST form 不同） |
| token 有效期 | access_token **24h**；refresh_token **90 天**；**刷新返回新 access_token、旧 token 立即失效** → 凭据层必须 single-flight + 原子替换（并发各自刷新会互相覆盖失效，生产表现为偶发整批 401） |
| 凭证传递 | 所有 OpenAPI 调用 **access_token 走 query 参数**（无 Authorization header） |
| scope（只读最小集） | `user_basic`（用户信息）+ `access_personal_files`（列表）+ `download_personal_files`（下载）；scope 须应用申请时勾选，授权页才放行 |
| 文件枚举 | `GET /api/v1/openapi/personal/files`（按目录，`parent_id` 空=我的文档根）与 `.../files/flat`（扁平全量）；分页 `count/offset`，`next_offset=-1` 表示结束；`order_by=mtime` |
| 内容读取（主路径） | `GET /api/v1/openapi/personal/files/:file_token/download` 返回**临时下载地址（10 分钟有效）** + 文件大小 + checksums；拿到即用不落库缓存 |
| 内容读取（待验证） | 04 号 API 总览另有「文档内容提取」（`POST /office/extract/plaintext` + 异步 task 查询）、「格式转换」（`POST /office/convert/files/to/docx`）、「在线文档导出结构化数据」（`POST /outline/:file_token/export/full_json`）——**子页面未抓取，scope 归属与适用范围未知**，见任务 #0 |
| 用户身份 | `GET /api/v1/openapi/user/basic`（scope user_basic）返回 open_id 等身份字段 |
| 限频 | **单接口、单日限额**：测试应用下载/OAuth 类 500 次/天、查询类 1 万次/天；正式应用下载类 10 万次/天、查询类 100 万次/天 |
| 搜索限制 | 文档内容搜索**仅限本应用文件夹内**，不能搜用户全部文档；全局搜索靠目录遍历自建索引 |
| 回调地址 | 应用配置**精确回调地址**（非域名级），OAuth 强依赖；改动需重新配置 → 环境域名定下来不要频繁改 |

## 3. 总体设计

复用腾讯文档 Phase 1 架构（[plan-tencent-docs-knowledge-import.md §3](plan-tencent-docs-knowledge-import.md)），平移到 kdocs：

```
租户用户（知识库页）
  -> 授权金山文档账号（OAuth，跳 /h5/auth -> code 换 token）
  -> 系统加密存储 token（(tenant_id, user_id) 维度，open_id 建档）
  -> 选择文档（personal/files 目录树浏览 + 扁平列表，多选）
  -> 创建导入任务（复用 runner 异步任务模式，限速频控）
  -> 逐篇拉取：download 接口拿临时地址 -> 下载源文件 -> 按类型走既有解析管线
       在线文档（验证通过后）：extract/convert 接口 -> Markdown/docx -> 既有管线
  -> KnowledgeService 入库 / 向量化
```

与腾讯实现的差异点（实现时注意，禁止照抄）：

| 差异 | 腾讯 | kdocs | 实现要求 |
|------|------|-------|---------|
| 凭证传递 | 请求头三元组 | **query 参数** | client 层统一拼参 |
| token 刷新 | 刷新不换新 refresh_token | **刷新失效旧 access_token** | credentials 层 single-flight + 原子替换（Redis 锁或进程内锁 + DB 原子 UPDATE） |
| 换 token | GET + query | GET + query（含 app_key） | 相同形态 |
| 导出兜底 | async-export（9 次/天） | 无独立导出配额（下载类 500/天测试、10 万/天正式） | 无需降级双路径，主路径即下载 |
| 树转换器 | doc v3 属性树 -> Markdown（自写） | 无结构化读取（待验证项除外） | **不需要**；下载源文件走既有解析管线 |
| ID 体系 | fileID（`300000000$xxx`） | file_token 混合 ID + open_id | 幂等键 = (source=kdocs, open_id, file_token) + mtime |
| 分页 | offset/next_offset（-1=结束） | 相同 | 相同模式 |

### 3.1 多租户授权模型

- 与腾讯一致：每租户用户独立 OAuth 授权，token 按 `(tenant_id, user_id)` 加密存储；refresh_token 失效（90 天未刷新）标记授权失效，前端引导重新授权，不做无谓重试。
- APPKEY 仅存服务端 `.env`（`KDOCS_APP_KEY`），禁入代码/配置仓库/前端；token 相关调用全部服务端发起（官方强制）。
- state 防 CSRF（复用腾讯 oauth.py 的 Redis state 存取模式，TTL 适配）。

### 3.2 导入任务

- 异步任务队列 + 限速复用腾讯 `import_scheduler` 模式（Redis 驱动锁 + 扫描轮 + 并发执行），DB 表平行新建；单篇失败不阻塞整批，状态落库前端可见。
- 限速闸门按下载类配额设：测试应用期 500 次/天（开发联调注意配额）、正式应用期保护性限速（参考 `KDOCS_DOWNLOAD_QPS=5`）。

### 3.3 范围（对齐腾讯 Phase 1 口径）

- **做**：OAuth 授权流、文件列表浏览与多选、下载导入管线、导入任务框架、前端独立页面
- **不做（后续）**：定时增量同步（文档变更自动更新）、搜索接口集成（受「仅本应用文件夹」限制，价值低）、WPS365（Phase 2B）

## 4. Phase 2A 任务分解

| # | 任务 | 说明 | 状态 |
|---|------|------|------|
| 0 | 官方文档补抓 + 内容路径实测 | 补抓「文档内容提取 / 格式转换 / 导出结构化数据」3 个子页面快照；实测：①在线文档（kdocs 在线创建）走 download 返回什么格式；②extract/convert 是否适用个人文档、scope 要求。**决定在线文档是否需要第二内容路径** | 📋 待开始（快照已就绪部分无需重抓） |
| 1 | 服务商 + 测试应用 + 正式应用注册 | 用户侧：developer.kdocs.cn 注册服务商 -> 创建测试应用（回调精确地址）-> 勾选 3 个 scope 送审 -> 正式应用同流程发起。**审核是当前最长前置，尽早发起** | 📋 待开始 |
| 2 | 配置层 | `src/config/settings.py` 新增 `KdocsConfig`（app_id/app_key/redirect_uri/scope/限速参数）+ `configs/config.yaml` `kingsoft_kdocs` 段（`${KDOCS_*}` 占位符）；APPKEY 只落服务器 .env | 📋 待任务 #1 凭据 |
| 3 | OAuth + 凭据模块 | `src/services/kdocs/oauth.py`（授权页构造、state、code 换 token、refresh）+ `credentials.py`（**single-flight 刷新 + 原子替换**，加密存储复用腾讯加密口径）+ `models.py` | 📋 待开始（可先行开发，凭测试应用联调） |
| 4 | client + 文件枚举 | `src/services/kdocs/client.py`：user/basic、personal/files（目录树 + flat）、download（临时地址获取 + 下载落盘 + checksum 校验）；query 传 token | 📋 可先行（测试应用过审后联调） |
| 5 | DB 表 + 导入服务 | `kdoc_credentials` / `kdoc_import_batches` / `kdoc_import_items` / `kdoc_imported_docs` 4 表（`deploy/init-postgres.sql` + `db_update.yaml` 增量批次）；`import_service.py`（批次创建/预检/逐项执行/入库复用 KnowledgeService）；幂等键 (open_id, file_token, mtime) | 📋 可先行 |
| 6 | 导入调度器 | 复制腾讯 `import_scheduler.py` 平行改造（表名/限速参数化），`background_runner.py` 注册启动/停机 | 📋 可先行 |
| 7 | API 路由 | `src/api/knowledge_kdoc.py`，prefix `/api/knowledge/kdoc`，端点对齐腾讯（/auth、/oauth/start、/oauth/callback、/files、/imports 系列）；main.py 注册 | 📋 可先行 |
| 8 | 前端页面 | `components/knowledge/KdocsImport.vue`（复制 TencentDocsImport.vue 模式改 kdocs 命名）+ 路由 `knowledge/kdoc-imports` + `docs/ideas.md`/页面元数据核对 | 📋 可先行 |
| 9 | 测试 | 单测：oauth（code 换 token / **single-flight 并发刷新仅一次** / refresh 失效标记）、models、列表分页（next_offset=-1）、预检 scope 拒绝；集成：调度器扫描轮 + 逐项执行（mock client） | 📋 随开发推进 |
| 10 | 真机验收 | 测试应用回调指向 agent2 域名（精确回调地址，**agent2 与生产需两个应用或两套回调**，对齐腾讯 §7 测试环境应用先例）；真实账号金路径联调 | 📋 随开发推进 |

**执行顺序**：#1（审核发起，最长前置）与 #0 并行 -> #3/#4/#5/#6/#7/#8 凭测试应用推进 -> #9 -> #10。

## 5. 官方文档资料

`ext/kdocs-integration/`：
- `金山文档个人版对接方案.md` —— 调研智能体产出 v1.0（2026-11-30），已核对修正（见 §2 备注：其 §9.5「Word 内容级读取暂未开放」口径不准，以本计划 §2「内容读取（待验证）」为准）
- `docs-official-kdocs/` 10 篇快照（01 Web 授权 -> 12 用户信息），编号即阅读顺序
- `docs-official/` 29 篇 WPS365 快照 + `WPS365云文档对接方案.md`（Phase 2B 输入，见 §8）
- `docs-raw/` raw HTML + 抓取脚本（fetch_kdocs.sh / extract.js），可溯源重抓

## 6. 决策点与风险

| # | 决策点 | 当前倾向 |
|---|--------|---------|
| 1 | 应用/服务商主体 | 公司名义注册（应用主体影响信任展示与配额）；测试应用先行，正式应用并行送审 |
| 2 | 在线文档内容路径 | 待任务 #0 实测：download 能拿到可用格式则单路径；否则 extract/convert 作第二路径（注意其配额属「内容编撰类」，测试 1 万/天） |
| 3 | 回调域名规划 | 测试应用回调 agent2 域名、正式应用回调生产域名——需**两个应用**（对齐腾讯测试/生产双应用先例）；回调地址定稿后不再改 |
| 4 | 导入去重语义 | 对齐腾讯决策点 #4（覆盖更新 vs 新建副本），与腾讯一并交产品定 |
| 5 | 刷新失效传播 | single-flight 刷新失败（refresh_token 过期）时正在执行的导入项标记 skipped + 授权失效标记，引导重授权；不做重试风暴 |

风险：
1. **应用审核周期未知**（服务商 + 应用 + 正式化三道）——任务 #1 尽早发起，审核期间可先行开发全部「可先行」任务
2. **测试应用配额低**（OAuth/下载类 500 次/天）——联调节约调用，列表结果缓存
3. token 刷新即失效是 kdocs 特有陷阱，凭据层实现必须过并发单测（任务 #9）再上真机

## 7. 计费核对说明

本 Phase **不新增 LLM/Embedding/ASR 调用点**：下载与解析走既有知识库管线（其内部计费已按 billing_audit.md 收口）。任务 #0 若引入 extract/convert 接口亦为纯 HTTP 调用，无计费影响。已按 billing_audit.md §3 自检确认无需补计费点。

## 8. Phase 2B：WPS 365（占位，Phase 2A 收尾后细化）

输入：`ext/kdocs-integration/WPS365云文档对接方案.md` + `docs-official/` 29 篇快照。要点备忘：

- **前置审核尽早发起**（与 Phase 2A 并行）：企业超管 -> open.wps.cn 开发者后台 -> 企业自建应用（AK 开头 APPID）-> 申请 `kso.file.read` -> **数据权限圈定并送审**（API 权限 ≠ 数据权限，最大变数）
- **主路径**：`GET /v7/drives/{drive_id}/files/{file_id}/content`（format=markdown/plain + include_elements + sync/async/auto）直接产 Markdown 对接知识库管线；download + sha256 为兜底
- **鉴权双轨**：团队盘/文档库走 client_credentials（2h）；用户个人盘走 OAuth 授权码（refresh 1 年）——优先推动文档放团队盘，运维成本低
- **生产建议开启接口签名**（X-Kso-Date / X-Kso-Authorization，算法见快照 14 号文档）；未开启时禁止携带该头
- 三层模型：文档库 -> drive -> file；个人盘也是 drive（allotee_type=user）
