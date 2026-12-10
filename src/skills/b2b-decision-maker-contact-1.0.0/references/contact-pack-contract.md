# Contact Pack v1 · 决策链联系人数据包契约

> 本技能与下游（邮件/电话技能）之间的交接格式。**只含企业、负责人、邮箱/电话坐标**，
> 不含话术、不含企业业务综述、不含发送队列。

## 0. 设计目标与边界

- 输入两种：① 已有企业名单 → 直接找负责人联系方式；② 只给 ICP/行业/地区 → 先找企业再找负责人。
- 输出终点 = `Contact Pack v1`（`contacts_ready.csv` + `contact_pack.json`）。
- **不生成话术**（无 `messages.jsonl` / `talk_tracks/` / `subject` / `hook`）。
- **不分析企业特点**（无 `profiles/` / `summary` 分析 / 痛点钩子）。
- **不发送任何消息**：不碰 SMTP、不拨号、不点发送。触达由 `b2b-email-sender` 等下游技能负责。
- 用户是唯一决策人，答复即定稿；推荐值直接生效，不设审批/签字/复核流程。

## 1. 目录结构

```
<campaign>/  （我方 = <storage_root>/tenants/{tid}/lead-gen/contact-packs/<name>/）
├── brief.md                 需求说明（目标市场/行业/规模/负责人范围/渠道=email+call）
├── meta.json                business / market / segment / lang / timezone / legal_basis / consent_status / channels
├── sources.md               搜索引擎 + 行业名录 + 渠道偏好
├── leads.csv                企业清单（无 summary 分析列）
├── contacts.csv             决策链联系人（contact_id 为主键）
├── channel_evidence.jsonl   ★ 邮箱/电话坐标，每条带 source/source_url/confidence/evidence
├── evidence/                检索与官网巡检落盘（search/ probe/ intel/）
├── suppression.csv          免打扰名单
├── contacts_ready.csv       ★ 最终交付：一行一个可用坐标（联系人 × 渠道）
└── contact_pack.json         ★ 包索引：版本 + 统计 + 校验结论
```

`★` 文件是契约的一部分，字段名不可改。

## 2. schema_version

当前 `1.0`。消费端必须先校验主版本，不一致即报错，不猜测兼容。

## 3. 字段定义

### 3.1 `meta.json`

| 字段 | 说明 |
|---|---|
| `business` | 业务分区键，小写短横线 |
| `market` | 2 位国家码（CN / DE / US …） |
| `segment` | 客群细分 |
| `default_lang` | 目标语言码 |
| `timezone` | IANA 时区，供电话窗口 |
| `legal_basis` | `legitimate_interest` / `consent` / `other` |
| `consent_status` | `recorded` / `not_recorded`（手机类渠道工程参数，可单点调整） |
| `channels` | 由问答/上下文确定的启用渠道，如 `["email"]` / `["call"]` / `["email","call"]`；缺省 `["email","call"]` |
| `phone_types` | 启用的电话子类型，取值 `mobile`/`landline`/`toll_free`/`switchboard`；加微信/发短信场景只开 `["mobile"]`；缺省全开 |

### 3.2 `leads.csv`

`company,country,city,website,industry,employees,founded,source,source_url,score,status,reason,notes`

- `status`：`new | qualified | rejected`
- `score`：0-100，按「业务相关 + 规模匹配 + 联系方式可得性」排序，不参与合规判定。
- 本技能**不写业务综述、不写痛点分析**；`notes` 只放可回溯的证据摘录或检索备注。

### 3.3 `contacts.csv`

`company,contact_id,name,title,role_level,source,source_url,notes`

- `contact_id` 全包唯一，建议 `slug(company)-slug(name)`；无姓名用 `contact-0001`。
- `role_level`：`owner | c_level | director | manager | staff | unknown`，用于决策链排序。
- **每家公司最多 2 个联系人且职位不同**（铁律，`build` 强制 `company_cap`）。
- 本技能聚焦决策链关键人：创始人/董事长/总经理/CEO 优先，其次客服/运营/技术/采购等业务负责人。
- 找不到具体人名时，允许写 1 条 `name=公开联系方式`、`role_level=unknown`，把官网明示的通用邮箱/总机挂上；**不得把通用邮箱伪装成负责人个人邮箱**。

### 3.4 `channel_evidence.jsonl`（每行一条）

```json
{
  "contact_id": "example-gmbh-jane-doe",
  "company": "Example GmbH",
  "channel": "email",
  "value": "j.doe@beispiel.de",
  "phone_type": "",
  "source": "official_site",
  "source_url": "https://beispiel.de/de/team",
  "confidence": "high",
  "verified": false,
  "evidence": "官网领导团队页明示该人邮箱",
  "consent_ref": "",
  "collected_at": "2026-12-02T07:00:00Z"
}
```

- `channel` 仅 `email` / `call`。
- `value`：邮箱原文；电话必须 **E.164**（`+8613800138000`）。
- `phone_type`：仅 `call` 行必填，取值 `mobile`（手机，可加微信/发短信）/ `landline`（固话）/ `toll_free`（400/800）/ `switchboard`（总机）；`email` 行留空。显式标注优先，缺省时脚本按号码推断。不同后续动作可用号码不同：加微信/发短信**只能 mobile**。
- `source`：`official_site | directory | social_profile | public_document | verified_pattern | manual | guessed`。
- `confidence`：`high`（官网/公开文档明示）/ `medium`（名录或模式+验证）/ `low`（仅推断）。
- `verified`：挖掘阶段一律 `false`。
- `evidence`：一句话说明怎么拿到的；每条必须可回溯。
- 红线：`guessed` 只能来自「有明确邮箱格式证据 + 标注推断」且必须 `confidence=low`；
  手机号一律不许推断；不许把官网总机写成负责人直线。

### 3.5 `contacts_ready.csv`（最终交付）

列：`company,country,city,industry,contact_id,name,title,role_level,channel,value,phone_type,source,source_url,confidence,evidence,status,status_note,notes`

- 每行 = 一个「决策链联系人 × 渠道」坐标。
- `status`：`ready | needs_verification | suppressed | company_cap`。
- **只有 `ready` 可被下游消费**；非 `ready` 需按 `status_note` 处理（核验/免打扰/超上限）。

### 3.6 `contact_pack.json`

```json
{
  "schema_version": "1.0",
  "campaign": "CN-cx-20261202",
  "generated_at": "...",
  "market": "CN",
  "counts": {"leads": 100, "contacts": 120, "coordinates": 180,
             "ready": 160, "ready_by_channel": {"email": 90, "call": 70},
             "ready_by_phone_type": {"mobile": 40, "landline": 20, "toll_free": 8, "switchboard": 2}},
  "files": {"contacts_ready": "contacts_ready.csv", ...},
  "validation": {"status": "pass", "issues": []}
}
```

## 4. 内置工程规则（脚本判定，不是审批流程）

1. `source=guessed` 或 `confidence=low` → `needs_verification`，不进 `ready`。
2. 命中 `suppression.csv` → `suppressed`。
3. 邮箱格式非法 / 电话非 E.164 → `needs_verification`。
4. 同公司同渠道同地址只保留优先级最高的联系人（角色级别优先）。
5. 同公司 `ready` 联系人 > 2 → 超出标 `company_cap`。
6. EU/EEA/UK/CA 的 `call` 渠道且 `consent_status != recorded` 或缺 `consent_ref` → `needs_verification`。
7. `ready` 坐标必须有 `source_url` 与 `evidence`，否则 `validate` FAIL。
8. `meta.channels` / `meta.phone_types` 决定产出范围：未启用的渠道/电话类型不进 `contacts_ready.csv`。
9. `ready` 的 `call` 坐标必须有合法 `phone_type`，否则 `validate` FAIL。

## 5. 置信度表

| 情况 | source | confidence |
|---|---|---|
| 官网明示负责人邮箱/电话 | `official_site` | `high` |
| 官网明示通用窗口 `info@`/总机 | `official_site` | `medium` |
| 反混淆还原出的地址（有原始页面） | `official_site` | `high` |
| 行业名录/黄页企业详情页 | `directory` | `medium` |
| 公开 PDF / 展会名录 | `public_document` | `medium` |
| 邮箱模式 + 第三方验证通过 | `verified_pattern` | `medium` |
| 仅凭姓名 + 域名推断 | `guessed` | `low` |

## 6. 交付终点

一句话摘要：企业数 / 联系人数 / 各渠道 ready 坐标数 / 校验结论 + 数据包路径 + 下游命令。
**不粘贴名单全文，不发送任何消息。**
