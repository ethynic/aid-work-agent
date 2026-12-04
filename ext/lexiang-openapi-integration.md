# 腾讯乐享开放平台对接资料（应用注册 + 接口文档）

> 目标场景：通过乐享 OpenAPI 读取客户现有乐享知识库内容，导入到自有系统。
> 官方文档站：https://lexiang.tencent.com/wiki/api/ （旧站 https://www.lexiangla.com/wiki/api/ 内容同步）
> API 网关统一域名：`https://lxapi.lexiangla.com`

---

## 一、应用注册流程（获取 AppKey / AppSecret）

1. **登录乐享知识库，以管理员身份进入企业管理后台**
   一键直达：`https://lexiangla.com/s/interface`
2. 进入【开发】→【接口凭证管理】，点击**添加凭证**
3. 弹窗中输入接口凭证名称并确认。初始化成功会显示 **AppSecret**，**切勿泄漏**（弹窗关闭后不再显示，需立即保存）
4. **给 AppKey 分配接口权限**：创建凭证成功后点击「修改权限」，勾选该 AK/SK 允许调用的接口并保存
5. **设置知识授权范围**：
   - 默认 = 公司内所有知识（含全部团队）
   - 若指定团队：团队管理、知识库管理、自定义属性管理、AI 助手等接口的可读写实体范围将受限
   - 注意：绑定团队授权后，**「获取团队列表」「跨知识库移动」等公司维度接口不可调用**

得到 `app_key` + `app_secret` 后即可获取 access_token 开始调用。

---

## 二、认证：获取 access_token

```
POST https://lxapi.lexiangla.com/cgi-bin/token
Content-Type: application/json; charset=utf-8
```

请求体：

```json
{
  "grant_type": "client_credentials",
  "app_key": "xxx",
  "app_secret": "xxx"
}
```

响应（200）：

```json
{
  "token_type": "Bearer",
  "expires_in": 7200,
  "access_token": "XXXXXXXXX"
}
```

| 要点 | 说明 |
|---|---|
| 有效期 | 2 小时（7200s），**必须缓存复用**，避免触发限流 |
| token 获取频率限制 | **20 次 / 10 分钟** |
| 业务接口频率限制 | 绝大多数接口 **3000 次/分钟** |
| 携带方式 | Header：`Authorization: Bearer {access_token}` |
| 失效返回 | 401 Unauthorized |

**错误返回**：
- 400：`{"errors":{"app_key":["app key 是无效的."]}}`
- 401：`{"errors":{"detail":"app_secret错误,请核对"}}`
- 429：请求超出频率限制

**x-staff-id（写操作必需）**：一般写操作接口、AI 搜索/问答、文件上传接口需以某个员工身份请求，放 Header：

```
x-staff-id: LX001
```

部分接口支持固定值 `system-bot` 忽略权限校验（AI 问答匿名模式只能取「公开」知识）。

**可信 IP**：由乐享向企业服务器发起的请求（SSO、回调事件）来源 IP 固定为：
`111.230.70.44`、`111.230.156.88`

---

## 三、通用说明（JSON API 规范）

- 所有接口请求/响应遵循 **JSON API 1.0** 格式（`data` / `attributes` / `relationships` / `included`）
- 列表接口通用参数：`include`（关联资源）、`sort`（排序，降序加 `-`）、`page`/`per_page`（旧接口，per_page 1~500 默认 20）、`filter`（过滤）
- 时间范围过滤：`?filter[created_at][since]=2021-08-01&filter[created_at][until]=2021-09-01`
- 新版 kb 接口用游标分页：`limit`（每页条数）+ `page_token`（取上一页响应 `meta.page_token`，为空串表示无下一页）
- 通用错误码：400 参数错误、401 凭证无效、403 权限不足、404 资源不存在、429 限流、500 服务内部错误

---

## 四、导入「客户现有知识」核心接口链路

数据模型层级：**Team（团队）→ Space（知识库）→ Entry（知识节点树：page/folder/file/video/audio）**

推荐读取链路：

```
获取团队列表 → 获取团队下知识库列表 → 逐层拉取知识节点树 → 按 entry_type 读取内容
  page     → 获取线上文档内容（HTML）
  file/video/audio → 获取知识详情拿下载链接 → 下载原文件
  （可选）获取知识解析切片（JSONL，适合喂给 RAG/LLM）
```

### 4.1 获取团队列表

```
GET https://lxapi.lexiangla.com/cgi-bin/v1/kb/teams
Authorization: Bearer {token}
```

| 参数 | 必须 | 说明 |
|---|---|---|
| limit | 否 | 每页条数，默认 100，最大 500 |
| page_token | 否 | 游标分页 |

> 权限要求「团队管理」；**AppKey 绑定团队时不可调用**。按 created_at 倒序。

响应关键字段：`data[].id`（团队 UUID）、`attributes.name`、`attributes.code`（如 k100022）、`attributes.is_secret`（0 可见 / 1 不可见）、`meta.page_token`。

### 4.2 获取团队下知识库列表

```
GET https://lxapi.lexiangla.com/cgi-bin/v1/kb/spaces?team_id={team_id}&limit=100
```

| 参数 | 必须 | 说明 |
|---|---|---|
| team_id | 是 | 团队 ID |
| limit / page_token | 否 | 游标分页 |

响应关键字段：`data[].id`（space_id）、`attributes.name`、`relationships.root_entry.data.id`（知识库根节点，遍历树的起点）。

单知识库详情：`GET /cgi-bin/v1/kb/spaces/{space_id}`（含 name/description/logo/visible_type/team/root_entry）。

### 4.3 获取知识列表（遍历目录树）

```
GET https://lxapi.lexiangla.com/cgi-bin/v1/kb/entries?space_id={space_id}&parent_id={parent_id}&limit=100
```

| 参数 | 必须 | 说明 |
|---|---|---|
| space_id | 是 | 知识库 ID |
| parent_id | 否 | 节点 ID，默认查知识库根目录 |
| limit | 否 | 1~100，默认 100 |
| page_token | 否 | 游标 |

响应关键字段：

```json
{
  "data": [{
    "type": "kb_entry",
    "id": "0e75db22d07c4ad5...",
    "attributes": {
      "name": "知识节点标题",
      "entry_type": "page",        // folder / file / video / audio / page / smartsheet
      "created_at": "...",
      "updated_at": "...",
      "has_children": false         // true 则继续下钻
    }
  }],
  "meta": { "page_token": "..." }
}
```

递归遍历：从 `root_entry_id` 开始，`has_children=true` 的 folder 节点继续用 `parent_id` 下钻。

### 4.4 获取知识详情

```
GET https://lxapi.lexiangla.com/cgi-bin/v1/kb/entries/{entry_id}
```

关键字段：
- `parse_status`：finished / failed / unsupported / processing / unprocessed（附件解析状态）
- `links.download`：**文件下载链接，有效期 60 分钟**（非上传文件不返回）
- `included`：父节点、owner、所属知识库信息

### 4.5 获取线上文档内容（page 正文）

```
GET https://lxapi.lexiangla.com/cgi-bin/v1/kb/entries/{entry_id}/content?content_type=html
```

- 仅支持 `entry_type=page`，`content_type` 固定 `html`
- 响应（200）：`name`、`html_content`（正文 HTML）、`has_children`
- `html_content` 中的附件链接形如 `/kb_files/{file_id}`，可取 file_id 再走「获取知识详情/附件详情」下载

### 4.6 获取知识解析切片（适合 RAG 导入）

```
GET https://lxapi.lexiangla.com/cgi-bin/v1/kb/entries/{entry_id}/chunked-content
```

- 权限要求「AI 助手」；目录节点不支持
- 响应：`links.download` 为 JSONL 文件下载地址，**有效期 60 分钟**
- JSONL 每行一个 JSON：`page_content`（切片内容）、`org_data`（原始内容）、`page_nums`（覆盖页码）
- 附件（PDF/Word 等）的切片：先从 `html_content` 取附件 file_id，再调附件解析切片接口
- 400 = 切片未找到或解析未完成；可先调 `POST /cgi-bin/v1/kb/entries/{entry_id}/parse` 重新发起解析（异步，结果经回调事件 `entry/parse_finish` 通知）

### 4.7 搜索知识节点

```
POST https://lxapi.lexiangla.com/cgi-bin/v1/kb/entries/search
```

| 参数 | 说明 |
|---|---|
| keyword | ≤200 字符，命中标题/内容/标签名 |
| team_id / space_id | 限定范围；**AppKey 绑定授权范围时必须经 URL query 传递** |
| sort_by | created_at / edited_at 及其降序，默认按相关性 |
| filters.tag_ids | 标签 ID 数组（OR） |
| filters.properties | 自定义属性筛选（AND） |

### 4.8 AI 搜索 / AI 问答（可选，直接取答案+引用）

```
POST https://lxapi.lexiangla.com/cgi-bin/v1/ai/search    # 检索切片
POST https://lxapi.lexiangla.com/cgi-bin/v1/ai/qa        # 生成式问答
Content-Type: application/json; charset=utf-8
Authorization: Bearer {token}
x-staff-id: {staff_id}          # 必填；问答支持 system-bot 匿名（仅公开知识）
```

AI 搜索参数：`query`（≤1024）、`targets[]`（type: space/team/kb_entry，≤20 个限定范围）、`top_n`、`with_score`、`retrieval_config`（混合检索权重、top_k、rerank、相似度阈值）。

AI 问答参数：`query`、`stream`（流式）、`session_id`/`new_session`（多轮）、`qa_mode`、`max_chars`、`targets[]`（支持 tag_ids 过滤）。

---

## 五、旧版「文档（docs）」接口（对照参考，老客户环境可能仍是旧体系）

> 旧体系模型：文档 doc（富文本/上传文件）+ 分类 category + K吧 team + 目录 directory。

| 操作 | 接口 |
|---|---|
| 获取文档列表 | `GET /cgi-bin/v1/docs`（list_type=public/hot/all；支持 category_id、team_id、directory_id、tag_id、is_recommended、is_star、page/per_page、sort=-created_at、时间过滤） |
| 获取单个文档 | `GET /cgi-bin/v1/docs/{doc_id}`（富文本含 `content`/`md_content`；文件类型返回 `file.links.download`，**有效期仅 3 分钟**） |
| 创建文档 | `POST /cgi-bin/v1/docs`（title/content/is_markdown：0=HTML 1=Markdown；privilege_type：0 公开/1 部分人/2 仅创建者） |
| 上传文档 | 先文件直传取 `state`，再 `POST /cgi-bin/v1/docs/upload?state={STATE}` |
| 编辑/删除 | `PATCH /cgi-bin/v1/docs/{doc_id}?target_type=document|file`、`DELETE /cgi-bin/v1/docs/{doc_id}` |

新旧判断：客户后台若为「知识库/空间」形态用 kb 系列接口；若仍是「文档/K吧」形态用 docs 系列。

---

## 六、回调事件 / SDK

- **回调事件**：乐享可向企业服务器推送事件（如 `entry/parse_finish` 解析完成），需开发接收接口并用来源 IP 白名单校验（见可信 IP）
- **SDK**：PHP 官方包 `composer require lexiangla/openapi:~v1.0`（`$Lxapi->get('docs',[...])` / `postDoc(...)`），token 缓存需自行实现（建议缓存 90 分钟）
- 文档目录：`https://lexiang.tencent.com/wiki/api/` 侧边栏含团队、知识库、知识节点、文件上传、通讯录、AI、任务等全部接口页

---

## 七、对接注意事项清单

1. **token 缓存**：2 小时有效，全局缓存复用；获取接口本身限 20 次/10 分钟
2. **AK/SK 保密**：AppSecret 只显示一次；建议放配置中心/.env，不硬编码
3. **授权范围**：AppKey 绑定团队后，公司维度接口（团队列表、跨知识库移动、个人知识库）不可用；需确认客户给凭证时的授权范围
4. **接口权限**：凭证创建后必须手动勾选接口权限，漏勾会 403
5. **下载链接时效**：kb 文件 60 分钟、旧 docs 文件 3 分钟，取到即下载，不要存 URL
6. **分页**：kb 接口用 page_token 游标（注意 URL decode），旧接口用 page/per_page
7. **限流**：业务接口 3000 次/分钟，批量拉取建议加并发控制与 429 退避重试
8. **写操作**：需要 `x-staff-id` 且该员工需有对应角色（viewer/downloader/editor/manager）；部分接口支持 `system-bot`
9. **附件解析**：要拿文件切片内容前先看 `parse_status=finished`，否则先触发 `POST .../parse` 并等回调
10. **链接生成**：给用户展示的乐享链接必须用企业专属域名（如 `{company}.lexiangla.com`）并带 `company_from` 参数，不要用 `lexiang.tencent.com/wiki/{id}`
