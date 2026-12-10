# 检索层 —— 搜索与爬取的委托协议

本文件定义 b2b-decision-maker-contact 技能**如何拿到互联网信息**。第 2-9 步的全部产出
（客户清单、官网情报、联系人邮箱）都依赖这一层。

> **能力归属（v3.3.8 口径）**：搜索、页面读取、官网巡检与联系人抽取能力
> **全部由外层智能体提供**（宿主 `WebSearch`/`WebFetch`，或外层注入的批量执行器）。
> 本技能不自带、不捆绑、不分发任何检索实现，只定义委托协议、结果判定与限速纪律，
> 拿到外层落盘的结果后继续编排。

---

## 一、能力归属（谁能打包，谁不能）

| 能力 | 归属 | 是否随本技能分发 | 在本流程中的角色 |
|---|---|---|---|
| `WebSearch` / `WebFetch` | 宿主（智能体平台）内置工具 | **否** | 仅累计查询 ≤3 或单页人工核对时用；**不是批量阶段的主通道** |
| 批量搜索执行器 | 外层智能体注入（`B2B_WEB_SEARCH`） | **否** | 成批 query 的检索与落盘 |
| 官网巡检执行器 | 外层智能体注入（`B2B_WEB_SCRAPE`） | **否** | 成批官网巡检 + 联系人抽取 |
| 浏览器能力 | 外层智能体按需提供 | **否** | JS 渲染站 / WAF / 交互页兜底 |

**结论**：以上检索 / 爬取能力都不属于本技能，不随技能包分发。
本技能专注于编排：决定"搜什么 / 爬谁 / 怎么判 / 怎么发"，检索执行交给外层智能体。

---

## 二、委托协议（Delegation Protocol）—— 核心机制

本技能**不自己搜索、不自己爬**。当流程走到需要检索/爬取的步骤时，按下面的规矩：

1. **成批产出任务**：把本批所有 `SEARCH_TASK` / `SCRAPE_TASK` 写成一个任务文件
   （`queries.txt`，scrape 直接复用 `leads.csv`），**禁止每家客户发一个任务块**。
   `queries.txt` **每行一条纯文本 query**，`#` 开头为注释；下方 `SEARCH_TASK` 的
   JSON 只是任务描述结构，**不要写进 queries.txt**（`region` / `limit` /
   `companies_only` 由 `batch_delegate.py` 的 CLI 统一控制）。
2. **只停等一次**：明确告诉外层智能体执行一条批量命令，结果自动落盘，
   **只需贴回 stdout 那一行 `[batch] ...` 摘要**，不要把几十份 JSON 贴进对话。
   **停等与重试的硬护栏见 `SKILL.md` 委托协议的「⛔ 批量护栏」**：未贴回摘要
   最多再催一次即如实上报并跳过本步；重查最多 2 轮；失败站只降级 1 次。
   **不得无限停等或反复重查**：

   ```bash
   python scripts/batch_delegate.py search --input <campaign>/queries.txt --out-dir <campaign>/search
   python scripts/batch_delegate.py scrape --input <campaign>/leads.csv  --out-dir <campaign>/probe
   ```

3. **消费落盘结果续跑**：按 `--out-dir/index.json` 定点读取单份报告，用
   `scripts/contact_pack.py upsert-lead / upsert-contact / add-channel` 落盘，继续后续补查与打包。

> **为什么 v3.3.2 改为批量**：v3.0.0 的「一个 TASK 一次停等」在 40 家客户的
> campaign 里会产生 170-300 次模型 turn —— 每次停等都结束本轮 reply，下一轮
> 重放完整 SKILL.md 与历史上下文。脚本层本身零 AI 依赖，瓶颈完全在编排层。
> 批量后整批检索只剩 1 次 turn，且 token 不再随客户数平方增长。
> 详见 `SKILL.md` 的「⚡ 效率纪律」。

> 设计理由：检索执行依赖网络与平台相关能力，统一交给外层智能体（宿主工具或
> 注入的执行器），技能包只保留编排规则，既避免每个获客技能各带一份抓取实现，
> 也避免技能包对某个独立技能产生隐式依赖。

### SEARCH_TASK（找客户清单 / 找官网）

> 下面是任务的**描述结构**；`queries.txt` 只写 `query` 的纯文本行（见第二节第 1 条）。

```json
{
  "task": "search",
  "query": "\"<行业词>\" importer site:.ae",
  "region": "AE",
  "limit": 10,
  "companies_only": true,
  "purpose": "第3步：找目标行业进口商客户清单"
}
```

- `query`：搜索词（模板见 `references/lead-search-playbook.md`）。
- `region`：目标国家/地区，**仅写入 `index.json` 备查**。实际搜索引擎与语言由
  由外层搜索执行器按 query 里的 `site:` 后缀与语种自动判定，或用 `--engine` 指定；
  各市场用词见 `references/search-engine-map.md`。
- `limit` / `companies_only` / `purpose`：TASK 内字段**不被脚本读取**，实际由
  `batch_delegate.py` 的 `--per-query` / `--companies-only` 统一控制；
  `purpose` 仅供人阅读。
- 结果：一组 `{title, url, snippet}`，由本技能用 `contact_pack.py upsert-lead` 落盘（去重）。
  `[batch]` 摘要会给出 `hits=`；`hits=0` 时该批判为失败，按批量护栏处理。

### SCRAPE_TASK（找官网联系人 / 写情报）

```json
{
  "task": "scrape",
  "url": "https://example.com",
  "company": "Example GmbH",
  "country": "DE",
  "purpose": "第7-8步：抽取官网情报与联系人邮箱"
}
```

- `url`：**已确定的官网 URL**（先由 `SEARCH_TASK` 或用户给出，巡检执行器不负责找官网）。
- 结果：外层巡检执行器返回的 JSON（含 `emails` 列表及其形态分类）。
  **不能原样写入 `contacts.csv`**：先经 `batch_delegate.py contacts` 把
  `type`/`function`/`relevance` 映射成 `email_*` 字段并补齐 `company` /
  `email_source` / `confidence`，再 `contact_pack.py add-channel`；不再做相关性筛选。
  详见 `SKILL.md` 第 8 步。

---

## 三、降级链（严格按顺序）

```
第一级：宿主 WebSearch / WebFetch
    │ 不可用 / 结果不足 / 报网络错
    ↓  外层智能体改走批量执行器
第二级：外层注入的批量检索 / 巡检执行器（经 batch_delegate.py 成批执行）
    │ 仍失败 / 被判无关 / JS 渲染空壳
    ↓
第三级：agent-browser 技能（真实浏览器，处理 JS/WAF/交互）
    │ 站点需登录、需交互、有 WAF
    ↓
放弃并如实上报：把该客户标记 blocked / needs_manual，不要编造
```

> **终止条件（v3.3.7，与 `SKILL.md` 批量护栏第 3 条一致）**：每一级最多执行
> **一个批次**；失败站合并成一个降级批次走完第三级后若仍失败，直接跳到
> 「放弃并如实上报」并标 `blocked` / `needs_manual`，**不再发起第二个降级批次**。
> 宿主未提供 `agent-browser` 能力时跳过第三级，直接放弃。

**为什么分级**：搜客户清单 → WebSearch 最快；已知官网找邮箱 → 外层巡检执行器一次拿全；
JS 渲染站（WAF、多语言站群）→ 浏览器技能唯一可靠。

> **批量优先于分级（v3.3.5）**：常规 campaign 一律先走
> `scripts/batch_delegate.py`（调用外层注入的执行器）；第一级的
> 宿主 `WebSearch`/`WebFetch` **只在整个 campaign 累计查询 ≤3 条、或单页人工
> 核对时使用**。禁止因为「宿主有 WebSearch」就对几十条 query / 几十个联系人
> 逐条调用 —— 每一次调用都是一次模型 turn，会直接抵消第二节的批量收益。
> 降级到 `agent-browser` 时同样把失败站合并成一个批次，不逐家发任务。
> **例外**：JS 渲染 / WAF 站的单页人工核对、以及 `index.json` 里少数
> `failed` 站的定点复查不受累计查询数限制，该开的页还是要开 ——
> 批量优化不能以减少采集到的事实为代价。

---

## 四、邮箱有效性检测（已外置）

邮箱类型/相关性判定、格式校验、MX 查询由外层智能体按需提供，本技能不内置。
本技能只负责"没有邮箱就不发"，**不做邮箱检测或对口性闸门**；需要核验收件邮箱是否
真实可投递、是否值得触达时，请外层智能体执行相应校验，本技能不捆绑该实现。

---

## 五、并发与限速（委托时的纪律）

搜索引擎和官网都会对高频请求做风控。委托外层智能体执行时仍须遵守：

- 搜索通道：串行，失败按退避重试（执行器内部 1.5s / 3s，最多 2 次）
- 官网巡检：页面间隔 ≥ 1.2s，单站最多抓 6 页（由外层巡检执行器控制）
- 批量子任务（找客户清单）：**并发不超过 3**，分组不超过 25 家
- `scripts/batch_delegate.py` 默认串行（`--workers 1`），`--workers 2|3` 才开小并发，
  `--delay` 控制任务间隔（默认 0.8s）；单任务失败不拖垮整批，失败清单在 `index.json`
- **断点续跑**：默认**只跳过 `ok=true` 的** `<nnn>-<slug>.json`（失败报告会
  自动重抓，不会把 `index.json` 的 `failed` 洗白）；中断后原命令重跑即可；
  需要连成功记录也强制重跑才加 `--no-skip-existing`
- 触发频控时：换关键词、换语言、加 `--engine bing`，或降级到浏览器技能

### 200 家规模的实际耗时（非模型延迟，如实估算）

| 环节 | 串行 | `--workers 3` | 说明 |
|---|---|---|---|
| 40-60 条搜索 query | ~2 分钟 | — | 搜索通道本身建议串行，避免限流 |
| 200 站官网巡检 | ~24 分钟 | ~8-10 分钟 | 每站最多 6 页 × 1.2s；另有站间 `--delay 0.8s` × 200 ≈ 2.7 分钟 |
| 事实表压缩 | < 5 秒 | — | `facts_builder.py` 纯本地，无网络无模型 |
| 情报 + 邮件生成 | 8-10 个 turn | — | 按 25 家一块，每块约 7500 字输入 |
| 200 封发送 | 5-8 小时 | — | 90-150 秒/封（数量与间隔均由用户配置）；无预热期分档，另有每域 24h ≤ 3 封防轰炸红线 |

> 抓取与发送是**网络耗时与防轰炸红线**，不是模型延迟；数量与间隔由用户决定，
> 压缩间隔有风控代价。
> 检索层能优化的只有「模型 turn 数」与「上下文体积」，本次已把二者从
> 800-1200 turn / 160 万字符降到 25-30 turn / 每 turn 约 7500 字。

---

## 六、搜索质量的四个实测坑

这几条是真实项目里踩出来的。检索实现属于外层智能体一侧，本技能不维护实现文档；
此处只列对本编排有约束力的结论：

1. **Bing 会把英文 query 当单词查词典** → 按 query 语言自动切市场。
2. **Bing 结果 URL 是 base64 跳转链接** → 必须解 base64 还原真实地址。
3. **代理污染会返回完全无关的结果**（例如查某行业关键词却返回地铁时刻表等无关页面）→
   结果相关性低于阈值整批丢弃，**宁可失败也不放行无关结果**（`relevance_ok`）。
4. **中文网页的负责人字段极易误命中网页文案** → 落库前过形态闸门，避免把文案当人名。

---

## 七、失败时的动作

| 症状 | 判定 | 动作 |
|---|---|---|
| 搜索返回词典/百科页 | 市场语言错配 | 换词/换语言后合并进**一个重查批次**（最多 2 轮），禁止逐条重发 |
| 结果与 query 无关 | 代理/缓存污染 | 丢弃并合并进重查批次；2 轮仍无结果即标 `search_failed` 如实上报，绝不入库 |
| 摘要未贴回 / `[batch] ok=0` | 检索通道不可用或整批失败 | 最多再催一次；仍无摘要即上报并跳过本步，不无限停等 |
| 官网抓到空壳、无邮箱 | JS 渲染 | 合并成一个降级批次改走 agent-browser；仍失败标 `blocked`，不重复降级 |
| 连续路径 404 | 官网结构非预设 | 由外层巡检执行器指定真实 `--paths` |
| 官网无联系页 | 小微企业 | 转 SCRAPE_TASK 其他来源 / 路径 2→5 |

**任何一种失败都不要编造邮箱。** 空着就是空着，在 `leads.csv` 标注
`reason=no_contact_page` 是正确做法，编一个通用邮箱是严重错误。

---

## 相关文件

- `references/search-engine-map.md` —— 各国搜索引擎与行业名录（第 2 步）
- `references/lead-search-playbook.md` —— 搜索词模板（构造 SEARCH_TASK.query）
- `references/contact-discovery.md` —— 联系人查找路径（第 8 步）
- 外层注入的执行器：`B2B_WEB_SEARCH`（搜索）、`B2B_WEB_SCRAPE`（官网巡检）
  —— 由外层智能体提供，不属于本技能、不随技能包分发
- 外层按需提供的邮箱校验能力 —— 格式/MX 校验与职能/相关性判定，不在本工作流内
- `scripts/contact_pack.py` —— Contact Pack v1 落盘存取（本技能保留）
