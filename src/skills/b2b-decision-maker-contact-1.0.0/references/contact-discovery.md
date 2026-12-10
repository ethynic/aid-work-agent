# 联系人与邮箱挖掘手册

第 8 步使用。本文件只讲**「去哪里找联系人 / 邮箱」**——即官网、名录、社媒、新闻稿等
公开渠道的查找路径与优先级。**邮箱有效性检测（格式校验、MX 查询、职能/相关性判定）
由外层智能体按需提供**，本技能不内置、不捆绑验证，也不再做「对口性」闸门。

> 需要判断某个邮箱是否真实可投递、是否值得触达时，由外层智能体按需提供
> 相应的校验能力；本技能不内置这些实现。

## 〇、官网邮箱反混淆（第 7-8 步必做，优先于判定「无邮箱」）

德国 / DACH 制造业官网普遍用 WordPress 插件把邮箱做 ROT13 后塞进 `data-enc-email`
等属性，页面既没有 `mailto:` 也没有明文地址：

```html
<a href="#" data-enc-email="vasb[ng]orvfcvry.qr">E-Mail</a>
<!-- 还原 -> info@beispiel.de；[at]/[dot] 也会被编码成 [ng]/[qbg] -->
```

只跑「mailto + 纯文本正则」会把这类站点**整批判成无邮箱**；补做反混淆后，
原本被误判为无邮箱的站点里会有相当一部分重新进入可发送队列。

标准实现是技能自带的 `scripts/email_deobfuscate.py`（纯标准库）：

```bash
python scripts/email_deobfuscate.py --selftest          # 内置解码用例
python scripts/email_deobfuscate.py --fetch https://firma.de/impressum --json
```

```python
from email_deobfuscate import extract_emails
# -> {addr: (method, page_url)}，method ∈ plain / rot13 / cloudflare_hex / obfuscated
```

覆盖形态与判定纪律：

| 形态 | 页面示例 | 还原 |
|---|---|---|
| ROT13 + 双编码占位符 | `data-enc-email="vasb[ng]orvfcvry.qr"` | `info@beispiel.de` |
| ROT13 + 未编码占位符 | `vasb[at]orvfcvry.qr` | `info@beispiel.de` |
| Cloudflare 保护 | `data-cfemail="<hex>"`、`email-protection#<hex>` | 明文地址 |
| 占位符 / 实体 | `name(at)firma.de`、`name&#64;firma.de`、`a[dot]b@firma.de` | 规范地址 |
| JSON-LD | `"email": "..."` | 规范地址 |

- **反混淆是还原页面已给出的信息，不是按姓名+域名猜测**，不违反铁律 1 / 8。
  每个地址都带 `method` 与来源页，可回溯到 `probe/*.json`。
- TLD 白名单挡掉「把明文邮箱误 rot13 成伪地址」（`.de` → `.qr`）；噪声域
  （`example.com` / `sentry.io` 等）一律剔除。
- 深层路径：德语站邮箱常在 `/footer/imprint`、`/de/impressum`、`/contact/...`、
  `/ansprechpartner` 等非标准路径，路径发现不能只看首页链接；SSL / DNS 失败
  还要做 www / http / 忽略证书变体重试。
- **品牌域名闸门（必做）**：反混淆会顺带抓到经销商与海外分部邮箱
  （如 `subsidiary.co.uk`、`branch.sh.cn`、`partner.es` 等非同域地址）。入库前只保留与目标官网
  同域 / 子域，或「品牌前缀 + 欧洲通用 TLD」的地址，否则会把别家公司写进队列。
- 顺序：反混淆 → 深层路径 → 变体重试 → 品牌域名闸门 → 仍无结果才标
  `status=rejected, reason=no_email`。**不要把可还原的地址丢去走搜索降级**。

## 一、联系人优先级

按决策权与采购影响力排序。**每家公司最多取 2 个联系人，且职位必须不同。**

| 优先级 | 职位 | 英文常见称谓 | 本地语言常见称谓 | 适用场景 |
|---|---|---|---|---|
| 1 | 创始人/老板/总经理 | Founder, Owner, CEO, Managing Director, Geschäftsführer, PDG, Direttore | 法定代表人、董事长、总经理 | 中小企业、无采购部门时直接拍板人 |
| 2 | 采购总监/采购经理 | Purchasing Director, Procurement Manager, Head of Purchasing, Sourcing Manager | 采购总监、采购经理、供应链总监 | 你卖的是"要采购的东西" |
| 3 | 运营总监/工厂经理 | Operations Director, COO, Operations Manager, Plant Manager | 运营总监、生产厂长、运营经理 | 你卖生产设备/耗材/工艺服务 |
| 4 | 产品/技术负责人 | Head of Product, CTO, Technical Director, R&D Manager | 产品总监、技术总监、研发经理 | 卖技术方案、软件、定制开发 |
| 5 | 采购部门其他 | Procurement Specialist, Buyer, Sourcing | 采购专员、采购工程师 | 大公司采购分工细时的切入口 |
| 6 | 商务/市场负责人 | Business Development, Sales Director, Marketing Manager | 商务总监、市场经理 | 对方走渠道/代理路线 |

## 二、联系人查找路径（按可靠性排序）

### 总体导向：优先个人企业邮箱

- **优先个人企业邮箱**：在符合目标国法规的前提下，优先为目标联系人找到其**个人企业邮箱**——公司域名（@company.com）下、归属具体员工个人的邮箱，如 `j.doe@company.com`。它兼具"可个性化"与"可识别企业归属"两大优点，回复率显著高于职能/通用邮箱。私人邮箱（gmail/gmx/web.de/hotmail 等个人邮箱服务）合规风险高，仅在确无公司邮箱且其本人公开用于商务时慎用。
- **多路径兜底找邮箱**：官网无 contact 页或只看到公开窗口（info@/contact@）时，
  不要停在公开窗口。继续扩展到其他公开资源找对口负责人/部门邮箱：行业名录站详情页、
  LinkedIn 等社媒公司页成员、新闻稿与公开报道、搜索引擎公开引用
  （`"<姓名>" "<公司>" email`）。

### 哪些算「官网没找到」

外层巡检执行器会明确报出官网只有公开窗口、或无法抓取等情况。**本技能只负责
"没有邮箱就不发"**：若所有路径都拿不到任何邮箱，按 `reason=no_email` 标记并剔除，
是否"值得触达"的核验交给 外层智能体按需提供的邮箱校验能力处理。

> **批量纪律（200 家规模必读）**：路径 1 / 路径 2 的补查在 200 家里通常涉及几十家。
> 宿主每次 `WebFetch` 都要过一次模型做页面摘要，**逐页读取会额外产生几百次模型调用**。
> 正确做法：把所有待查 URL 写进一个列表文件，交外层智能体一次批量读取并落盘
> （可带全文与间隔参数），或用 `batch_delegate.py search` 批量补查；
> 结果落盘后只读汇总，模型不逐页参与。
> 只有批量读取抓不到的 JS 渲染页，才把少数几个 URL 合并成**一个**降级批次交给浏览器能力；
> **该批次仅执行一次**，仍失败即标 `blocked` / `needs_manual` 并如实上报，不再重复降级
> （见 `SKILL.md` 批量护栏第 3 条）。

### 路径 1：官网（最可靠，confidence=high）
把这些页面路径合并进批量 URL 列表，**不要逐页 `WebFetch`**：
```
/contact  /contact-us  /kontakt  /contacto  /contatti  /お問い合わせ /문의
/about  /about-us  /über-uns  /impressum  /a-propos  /chi-siamo  /会社概要
/team  /our-team  /leadership  /management  /mitarbeiter
/company  /profile  /organization
```
要点：
- 德语网站必看 **Impressum**（法定要求，含负责人姓名）
- `Impressum` / `Mentions légales` / `公司情報` 在日韩是法定公开页，几乎必含法人姓名
- 很多公司把总经理照片+名字放在首页团队区

### 路径 2：行业名录站（confidence=high）
展会名录、B2B 平台、协会会员页常直接给联系人字段。把企业详情页 URL 合并进批量
列表，交外层智能体一次批量抓取并抽取字段；**不要逐页 `WebFetch`**。

### 路径 3：邮箱模式推断 + 验证（官网无明示邮箱时找个人企业邮箱）
先从官网已知邮箱（或同行业公司）反推公司邮箱模式，再套用到目标联系人姓名，
生成候选个人企业邮箱。务必经验证工具（Hunter/Snov/Apollo）或公开引用核验。
常见模式：`first.last@` `first@` `flast@` `firstl@` `first_last@` `last.first@`
`firstlast@` `f.last@` `first-last@`。

### 路径 4：社媒公司页成员列表（confidence=medium）
LinkedIn 公司页 → People → 按职位搜，或把 `site:linkedin.com/in "<公司名>" purchasing`
写进批量 `queries.txt` 一起跑（**不逐条调宿主 WebSearch**）。

### 路径 5：新闻稿与公开报道（confidence=high）
公司官网 News/Press 页、行业媒体报道常引述负责人姓名+职位，且常附邮箱。

### 路径 6：招聘 JD（判断而非获取）
招聘网站上的职位描述能推断出：公司在做什么、在解决什么问题、找什么样的人。用于第 7 步痛点分析。

## 三、contacts.csv 字段规范

`scripts/lead_db.py` 使用以下列，勿改列名：

```csv
company,name,title,email,email_source,email_type,email_function,email_relevance,phone,linkedin,confidence,language,notes
```

`email_source` 取值：`official_site` / `directory` / `verified_pattern` / `guessed` / `manual`。
`confidence` 取值：`high`（官网明示）/ `medium`（模式+验证通过）/ `low`（仅模式猜测）。
巡检报告的 `emails` 条目用的是 `type` / `function` / `relevance`，**没有**
`email_` 前缀，也没有 `company` / `email_source` / `confidence`；入库前必须先跑
`batch_delegate.py contacts --probe <campaign>/probe --out <entries>.json` 做映射，
再 `lead_db.py add-contact`（详见 `SKILL.md` 第 8 步）。
`email_type` / `email_function` / `email_relevance` 由该映射补齐，
其含义与判定口径由外层校验能力提供（本技能不再在此判定或拒收）。

`notes` 字段记录社媒洞察（第 9 步），格式：
```
[社媒] 2024年在X上发布关于Y的文章；关注Z技术
[痛点] 官网招聘显示正在扩产
[偏好] 公开表示倾向本地供应商
```

## 四、决策链补充技巧

找到一个人后，顺藤摸瓜找第二个：
1. 搜索 `"<公司名>" "procurement"` / `"<公司名>" "operations manager"`
2. 查 LinkedIn 员工列表里同部门的人
3. 看官网新闻稿里被引述的多个人（通常涵盖不同职能）
4. 查公司是否有"某某事业部/某某分公司"负责人

## 五、隐私与合规红线

- 只采集公开可得的信息
- 不访问需登录/付费墙/明确禁止抓取的页面
- 不采集与业务无关的个人信息（家庭、爱好、健康、政治、宗教）
- 社媒分析仅限公开职业内容
- **区分"个人企业邮箱"与"私人邮箱"**：
  - 个人企业邮箱 = 公司域名下归属具体员工个人的邮箱（`j.doe@company.com`）。可识别企业归属、便于收件人管理与退订，是优先目标。
  - 私人邮箱 = 个人邮箱服务（`gmail.com` / `gmx.de` / `web.de` / `hotmail.com` / `outlook.com` / `yahoo.com` 等）。各国合规风险更高，德国对个人邮箱冷邮件尤为敏感，仅在确无公司邮箱且其本人公开用于商务时慎用。
- 联系人为个人企业邮箱时，在欧盟/英国仍需做合法利益评估（个人化触达提升了"利益平衡测试"要求），见 `email-compliance.md`；德国等地区优先改发公司职能邮箱。
</content>
