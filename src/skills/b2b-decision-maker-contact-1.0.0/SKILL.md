---
name: b2b-decision-maker-contact
description: >
  B2B 目标企业决策链负责人联系方式快挖技能（只挖不发、不分析企业）。两种输入
  模式——已有企业名单则直接找负责人，或只给行业/地区/规模则先找企业再找负责人；
  聚焦创始人/董事长/总经理/CEO 及客服/运营/技术/采购等关键决策人，采集其公开
  邮箱与电话（E.164，电话区分手机/固话/400/总机），每条坐标带来源与证据，
  输出 Contact Pack v1（contacts_ready.csv + contact_pack.json 文件数据包）。
  CN 场景挖手机号支持「同页姓名一致闭环」批量法（qiyeku/b2b168/likuso 等名录
  黄页站列表页批量抓取，多来源脚本 + 每小时双通道执行器，见
  references/bulk-multi-source-playbook.md）。
  另含「角色漏斗」模式（v1.4.0，源自 workbuddy b2b-role-contact-finder）：
  企业名录 → 岗位人 → 联系方式三段漏斗，面向「指定岗位/部门的人（如设计管理部
  负责人）」「国央企/头部覆盖」「先建企业池再找人」场景——role_funnel.py 台账
  （role_type 口径体系 + owner_basis 归属判定 + 一号一人冲突）+ 98 家房企起步
  名录 + 四份 CN 参考文档。
  明确不生成话术、不分析对方企业特点或痛点、不触碰发送、不写 AI获客 业务库
  （bs_ai_lead_gen_*）。build 后经 lead_scout_db.py 把结果导入寻客专表
  bs_ai_lead_scout_*（跨轮去重，租户前台「寻客记录」页可预览）。
  适用于快速找负责人联系方式、找老板电话、找决策人邮箱、企业关键人名单等场景；
  与 b2b-lead-research 的分工：本技能轻量快挖（文件包交付、无综述/话术/DB 链路），
  需要企业综述、话术成品或发送衔接时改用 b2b-lead-research。
version: 1.4.0
requires_tools: [web_search, web_fetch]
init_script: lead_scout_db.py
metadata:
  openclaw:
    emoji: "📇"
    requires:
      bins: ["python"]
---

# B2B 决策链负责人 · 邮箱电话联系方式快挖（b2b-decision-maker-contact）

## 用途与边界

把「企业名单 或 目标行业/地区」变成一份**可回溯、可校验**的负责人联系方式
数据包，以最快路径交付。

- **两种输入**：① 已有企业名单 → 直接找负责人联系方式；② 只给 ICP/行业/地区 → 先找企业再找负责人。
- **负责人范围**：默认决策链关键人（创始人/董事长/总经理/CEO 优先，兼顾客服/运营/技术/采购负责人，每家 ≤2 人且职位不同）；用户可选「只找最高决策人」或「所有公开联系人」。
- **采集渠道由问答/上下文决定**：邮箱、电话都可采，但**不强制每单都找全**——用户要加微信/发短信就聚焦手机号（mobile），只要邮件触达就聚焦邮箱，没明说才默认 email + call 全量。写入 `meta.channels` 与 `meta.phone_types`。电话必须区分手机/固话/400/总机（见铁律 10），不同后续动作可用号码不同。不做社媒/IM。
- **明确不做**：不生成话术（无邮件正文/短信/电话脚本/主题行/钩子）、不分析对方企业特点（无业务综述/痛点/画像分析）、不发送任何消息、**不写 bs_ai_lead_gen_* 业务数据库**。
- 产出终点 = 寻客结果**落库**（`bs_ai_lead_scout_*` 专表，跨轮去重）+ 回复中的「寻客记录」页跳转链接。`Contact Pack v1`（`contacts_ready.csv` + `contact_pack.json`）文件数据包仅留在租户存储备查（数据源与人工核对用），**不作为附件交付给用户**——用户在寻客记录页查看全部结果，无需下载文件。
- 触达交给下游：`b2b-email-sender`（DB 链路）等；本技能不碰 SMTP、不拨号、不写 emails 表。
- 与 `b2b-lead-research` 的关系：复用其检索纪律、官网巡检、邮箱反混淆与联系人查找路径，裁掉综述与话术链路，专注「人 + 联系方式」的快挖交付。

**决策口径**：用户是唯一决策人，答复即定稿。推荐值直接生效；不引入审批/签字/复核。法规按事实口径写成脚本规则，注明「以最新公告为准」。

**两种执行模式（按场景选，其余流程共用）**：

- **快挖模式（默认）**：下方 7 步流程 + CN 名录闭环批量法，适合「找老板/决策人电话邮箱」「快速出名单」。
- **角色漏斗模式**：「角色漏斗模式」一节的三段漏斗，适合用户**指定岗位/部门**（如设计管理部负责人、采购总监）、要求**国央企/行业头部覆盖**、或「先给公司名单再找人」——搜索驱动的快挖法会系统性漏掉国央企（组织信息埋在集团官网/招采公示/行业榜单里），必须先建企业池。

## 我方环境差异（与上游包差异必读）

1. **campaign 目录解析**：`--campaign` 传**纯名称**（如 `de-bath-2026`，只允许字母/数字/下划线/连字符，≤64 字符），脚本自动解析到租户存储
   `<storage_root>/tenants/{tenant}/lead-gen/contact-packs/{name}/`
   （`AID_TENANT_ID` 由 skill_executor 注入，缺身份时 fail-fast）。**不要传相对路径**——skill_execute 的 CWD 是 /tmp 临时目录，相对路径会写错位置。批量命令里引用 campaign 子目录时，先跑一次 `contact_pack.py init` 拿到 stdout 里的实际路径，或用 `--campaign <名称>` 的同一解析规则拼绝对路径。
2. **检索执行器注入**：批量检索经 `scripts/batch_delegate.py`，执行器由环境变量注入，**在本技能的命令里内联赋值**：
   - `B2B_WEB_SEARCH` → `web-search-pro` 技能的 `web_search.py`（接口完全吻合：
     `search <query> --json --limit --companies-only --engine --insecure`）；
   - `B2B_WEB_SCRAPE` → 本技能 `scripts/aid_scrape_executor.py`（复用
     web-search-pro 的抓取实现 + 邮箱反混淆 + 邮箱职能分类 + 电话分类，支持
     `--json --out --company --country --insecure`）。
   命令模板（先定位 web_search.py 再注入，容忍技能目录版本号变化）：

   ```bash
   WS=$(ls /app/src/skills/web-search-pro-*/scripts/web_search.py | sort | tail -1)
   B2B_WEB_SEARCH="$WS" AID_WEB_SEARCH_PY="$WS" \
   python scripts/batch_delegate.py search --input <campaign>/queries.txt \
       --out-dir <campaign>/evidence/search --region CN --per-query 10 --companies-only
   B2B_WEB_SCRAPE=$(ls /app/src/skills/b2b-decision-maker-contact-*/scripts/aid_scrape_executor.py | sort | tail -1) AID_WEB_SEARCH_PY="$WS" \
   python scripts/batch_delegate.py scrape --input <campaign>/leads.csv \
       --out-dir <campaign>/evidence/probe --workers 2
   ```

   本技能 skill_execute 中的 `scripts/` 前缀会被替换为本技能脚本绝对路径；
   **不要**在本技能命令里直接写 web-search-pro 的相对路径。
   **批量命令必须前台运行**：禁止 `nohup ... &` 挂后台后用 `sleep`/`tail`
   轮询。批量脚本自身有断点续跑（默认跳过已落盘结果），命令超时后直接重发
   同一条命令即可续跑；挂后台会让 Runner 的子进程记账引导失效，导致整个任务
   被标记中断。
3. **数据落地形态**：Contact Pack 文件数据包（CSV/JSONL/JSON），**不入**
   `bs_ai_lead_gen_*` 表。需要把坐标转入数据库链路（综述/话术/发送衔接）时，
   由用户明确要求后经 `b2b-lead-research` 的 `lead_db.py add-lead/add-contact/add-channel`
   以 JSON 导入（`contact_pack.py export --format json` 可产出导入源），本技能不自动写库。
4. **对 `b2b-email-sender` 的关系**：其发送队列消费数据库 emails 表草稿，本技能
   文件包不直接进发送队列；下游只消费 `status=ready` 坐标，**不得**自己重抓官网、
   改 `contacts_ready.csv`、绕过 `suppression.csv`。
5. **CN 闭环批量脚本 campaign 口径**：`import_closed_loop.py` / `hourly_b2b_crawl.py`
   与其余批量脚本一样统一走第 1 条的 campaign 解析规则（纯名称 → 租户存储）；
   上游默认示例 campaign（CN-mfg-sme-20261203）已移除，`--campaign` 必填。批量脚本
   抓取临时落盘仍在 `/tmp`（out-dir 默认值），闭环记录经导入脚本进租户存储。

## 铁律（违反会导致任务失败）

1. **不发送任何消息**，不写 `send_log`，不调投递接口，不写 emails 表。
2. **不编造负责人、邮箱、电话**。人名必须有职位 + 来源 URL + 摘录；联系方式必须有 `source` + `source_url` + `evidence`。推断邮箱只能 `guessed` + `low`，由 `build` 挡在 ready 外；手机号一律不许推断。
3. **检索结果必须相关才入库**。无关页整批丢弃，宁可 `search_failed` 也不污染名单。
4. **官网邮箱必做反混淆**：`aid_scrape_executor.py` 已内置 `email_deobfuscate.py`（覆盖 ROT13 / `data-enc-email` / Cloudflare / `[at]` / JSON-LD）；人工补抓的页面须跑 `python scripts/email_deobfuscate.py <url>`。未反混淆就判 `no_email` 属误判。
5. **首轮官网只抓一次**：第 1 层巡检时，负责人姓名与官网当场可见的邮箱/电话在同一次报告里一起拿。后续第 4 层「带姓名回官网深挖」是针对具体人的补页（新闻/团队/公告等不同页面），与首轮目的不同，不算重复抓同一页。
6. **只采集公开商业信息**，不访问需登录页，不采个人生活/敏感信息。
7. **每家公司 ≤2 个联系人且职位不同**，`build` 强制 `company_cap`。
8. **通用邮箱/总机不得伪装成负责人本人联系方式**。
9. **合规是脚本规则不是审批**：免打扰、EU/EEA/UK/CA 电话同意记录、每公司联系人上限，全由 `contact_pack.py build` 判定写进 `status`；下游只消费 `ready`。
10. **电话必须分类**：每条 call 坐标带 `phone_type` = `mobile`（手机，可加微信/发短信）/ `landline`（固话）/ `toll_free`（400/800）/ `switchboard`（总机）。显式标注优先，缺失时脚本按号码推断；下游按动作选号——加微信/发短信**只能 mobile**，建联电话可用 landline/400/总机。不把总机当负责人直线，400 不当个人号。
11. **数据库零依赖**：本技能不建表、不连库；需要身份的只有 campaign 目录解析（`AID_TENANT_ID`）。
12. **禁止猜测任何文件路径**。campaign 实际落盘路径以 `contact_pack.py init` 输出与目录列表为准，不凭记忆拼路径。
13. **只挖手机号（加微信/发短信场景）时，中国法人/高管手机走「同页姓名一致闭环」**：名录/黄页详情页同一页面同时显示「联系人姓名+手机」与「法定代表人（或高管职位）同姓名」，姓名一致才算证明归属，才可标 `verified=true` 入库；仅显示「联系人+电话」而无法人/高管身份的，不能证明归属，一律不入库（宁慢勿滥）。方法与 evidence 模板见 `references/cn-directory-mobile-playbook.md`，导入用 `scripts/import_closed_loop.py`。
14. **CN 手机号场景，名录直抓优先于搜索引擎（企业清单环节的第一条命令）**：目标市场 CN 且只挖 mobile 时，第 3 步「找企业清单」直接用 `qy_pipeline.py --city <省> --industry <行业> --target N` 一条命令跑完（站点发现 → 并发抓取 → 闭环 → 导入全在脚本内部，抓取循环零 LLM 参与）。**禁止**先跑大规模搜索引擎批查询再转名录——2026-12-08 生产 trace（tr_runner_2197f04b844549668ec2fcbdca837f85）实证：36 条搜索 18 败白烧 7 分钟才转名录，全程 28 分钟仅出 19 条。搜索引擎只在名录源打不开/目标品类确实不在名录时兜底，且批查询必须带运行预算（见检索纪律）。脚本匹配不到省/行业会打印候选名并以 exit 3 退出——**用候选里的准确名称重发同一命令**，禁止盲试 URL 编码。
15. **达标即停，不自行扩量**：brief 里的目标数量 N 就是抓取脚本的 `--target`（可上浮至 ≤2N 覆盖预排除与无效页，禁止不传 target 跑全量）；达标立刻导入、汇报、收工。2026-12-08 生产 trace 实证：用户要 3 家挖到 19 家才收工，多花的 15 分钟与 3.5M tokens 全是浪费。扩量必须用户明确提出后再重发同一命令（断点续跑，已抓不浪费）。

## 输出契约：Contact Pack v1（先读）

权威文档：`references/contact-pack-contract.md`。

```
<campaign>/
├── brief.md / meta.json / sources.md
├── leads.csv                 企业清单（无 summary 分析）
├── contacts.csv              决策链联系人
├── channel_evidence.jsonl    ★ 邮箱/电话坐标（带来源与证据）
├── evidence/                 检索与巡检落盘（search/ probe/ intel/）
├── suppression.csv           免打扰
├── contacts_ready.csv        ★ 最终交付：一行一个「联系人 × 渠道」坐标
└── contact_pack.json          ★ 包索引：版本 + 统计 + 校验结论
```

- `channel` 仅 `email` / `call`；电话必须 E.164，且 call 坐标带 `phone_type`（mobile/landline/toll_free/switchboard）。
- `meta.channels` / `meta.phone_types` 决定采集与导出范围（见第 1 步），不强制两渠道都找。
- `status`：`ready | needs_verification | suppressed | company_cap`，**只有 `ready` 可被下游消费**。
- 无 `messages.jsonl` / `talk_tracks/` / `profiles/` / `channel_queue.jsonl` / `outreach_pack.json`。

## 角色漏斗模式（三段漏斗：企业名录 → 岗位人 → 联系方式）

> 源自 workbuddy `b2b-role-contact-finder`（b2b-lead-research 的后继版，2026-12-28 整合）。
> 找的是**企业里坐在用户指定角色上的那个人**：用户说「设计管理部负责人」就找设计管理部
> 负责人——角色口径由用户定，技能不自带偏好。执行顺序是硬约束：
> **Stage 1 企业名录（只建池，不查人）→ Stage 2 岗位人定位（人-岗-雇主三证）→ Stage 3 联系方式（只对人找号）**。
> 跳过 Stage 1 直接搜「行业 + 岗位 + 电话」会被搜索引擎热度牵引，系统性漏掉央企/国企/头部。

### 第 0 步：先问清四件事（一次性问完，用户答「你定」按默认）

1. **企业范围**：行业/主营 + 所有制（是否必须含央企、地方国企）+ 规模 + 地域；
2. **目标岗位**：岗位族（设计管理/产品研发/精装/成本招采…，见 `references/role-mapping.md`）+ **角色类型**（要不要法人/实控人/董事长/总经理，还是只要部门负责人/经办人）+ 职级下限；
3. **目标数量**：多少家**企业**（去重到集团）+ 每家几个人；
4. **联系方式类型**：只要手机 / 手机+固话 / 含邮箱。

口径写进 `brief.md`，配置由 `init` 写进 `funnel.json`（`--target-role` 决定 role_type 口径，
默认经营路径全要：`legal_rep,actual_controller,chairman,board_secretary,gm,executive,dept_head,professional,handler`；
只要部门岗位人用 `dept_head,professional,handler`，只要老板层用 `legal_rep,actual_controller,chairman,gm`，
含 HR/行政用 `all`）。不在口径内的人**不拉黑**，台账标 `off_target`，改口径后重跑 `build` 即纳入。

### 命令速查（脚本 `scripts/role_funnel.py`，纯标准库；campaign 解析同第 1 条我方适配）

```bash
SEED=$(ls /app/src/skills/b2b-decision-maker-contact-*/assets/cn-realestate-developers-seed.csv | sort | tail -1)
C=<campaign 纯名称>

python scripts/role_funnel.py init          --campaign $C --market CN --target 30 \
    --role-family design_management --phone-type mobile [--require-ownership 央企,地方国企]
python scripts/role_funnel.py seed          --campaign $C --file $SEED   # 98 家房企起步池（央企22/地方国企40/混合5/民营21/外资港资10）
python scripts/role_funnel.py add-companies --campaign $C --data roster_batch.json    # Stage 1 L1-L4 补池
python scripts/role_funnel.py add-persons   --campaign $C --data persons_batch.json   # Stage 2（role_type 可省略，脚本按抬头自动判）
python scripts/role_funnel.py add-phones    --campaign $C --data phones_batch.jsonl   # Stage 3（自动 E.164 规范化 + phone_type 推断）
python scripts/role_funnel.py report        --campaign $C    # 漏斗/覆盖度/缺口，随时可跑
python scripts/role_funnel.py build         --campaign $C    # 生成 contacts_ready.csv + funnel_report.json
python scripts/role_funnel.py validate      --campaign $C    # 交付前必跑，必须 PASS
python scripts/lead_scout_db.py import-funnel --campaign $C --label <目标摘要> --validation-status PASS
```

### 三阶段要点（细则读对应参考文档）

- **Stage 1（`references/company-roster-sources-cn.md`）**：四层来源按序补池——L1 权威名录/榜单（国资委央企名录、省属国企名单、行业综合实力榜，解决国央企缺席的根本问题）→ L2 集团官网「成员企业/区域公司」页（岗位人常在**区域公司**层）→ L3 招采平台主体库（「采购人」是法定主体且天然带经办部门与联系人）→ L4 工商注册库（校验/去重/所有制判定）。**达标线（硬性）**：池 ≥ 目标×1.5；三张分布表（所有制/规模/城市）不空；用户要求国央企时 央企+地方国企 ≥ 池的 1/3，否则不交付、回 Stage 1 补池；`group` 必填（同一集团只算 1 个集团，报告双计数防刷量）。
- **Stage 2（`references/person-evidence.md` + `references/role-mapping.md`）**：先做岗位映射（同一职能在不同房企叫法不同），再逐企业取证——**三证原则**（雇主证/岗位证/时效证），一个人至少一条可点开的证据，`quote` 必须原文摘录；`title` 抄原文不做美化（原文「联系人：王五」就写经办联系人，**职级未公示写「未知」，不许抬成「负责人」**）；判伪清单（同名不同人/外部人/已离职/代词式联系人）命中任一条不能 active。每企业 ≤2 人（1 主 1 备，岗位或职级不同）。
- **Stage 3（`references/phone-resolution-cn.md`）**：先有 Stage 2 的 active 人，再对人找号，禁止倒推。`owner_basis` 四档必填：`person_direct`（本人）/ `role_contact`（岗位对外经办号，可 ready）/ `dept_window`（部门窗口号，**不进 ready**）/ `unknown`；**一号一人**——同一号码出现于 ≥2 人全部标 `conflict` 不进 ready（先查是否同一人该合并）；`guessed`/`low` 永不进 ready。拿不到手机号记 `dept_window` 待核验，不用推断号填坑。

### 交付规范（与快挖模式同口径，且更严格）

- `build`/`validate` 的全部产物（`funnel.json` / `roster.csv` / `persons.csv` / `phones.jsonl` / `contacts_ready.csv` / `funnel_report.json`，以及 brief.md 等过程文档）**只落租户存储备查，禁止作为附件/文件卡片交付给用户**——用户不需要 brief.md、funnel_report.json、contacts_ready.csv 这些过程文件。
- 交付终点 = `import-funnel` 落寻客专表（跨轮去重，`conflict` 自动降级为待核验且 `status_note` 保留原因）+ 回复中一句话摘要（企业数/集团数/岗位人数/可用坐标数/各档置信度/缺口原因）+ `[查看寻客记录](record_page_url)` markdown 链接（原样引用返回值，禁止改换/拼接域名）。
- 汇报口径如实：主体数与集团数分开报；国央企占比不达标要说明并回补池；岗位人无号的进缺口说明，不用部门人凑数。
- 话术规范沿用第 7 步：面向用户的回复禁止 ready/issues/campaign/owner_basis 等内部术语。

## 检索委托协议与效率纪律

沿用 `references/retrieval-layer.md`。要点：

- **一次停等覆盖整批**：`queries.txt` 每行一条纯文本 query；scrape 复用 `leads.csv`。结果只落盘，对话里只回一行 `[batch] ...` 摘要。搜索批量加 `--workers 2`（默认串行，8 条 query 串行约 3 分钟；worker 上限 3，名录/官网会限流不宜更高）。
- **批量搜索的风控节奏（2026-12-08 定版）**：search 模式默认启用**任务级出口分片**——按 `WEBSEARCH_BAIDU_PROXY` 把任务序号轮转到各代理出口（web_search.py 的轮换 cursor 是进程级的，批量脚本不做分片时每个任务的第一发 baidu 都会打向同一出口）；同一出口相邻任务至少间隔 `--exit-delay`（默认 10s）。单次命令有 `--max-runtime`（默认 540s）运行预算，到点优雅停下，摘要行 `remaining=N` 表示未跑完——**重发同一命令即可断点续跑**（已 ok 的自动跳过），不要把大批查询硬塞进一条命令。
- **禁止手搓抓取循环**：不得用 `python3 -c` / heredoc / urllib / curl 内联脚本替代批量脚本逐站抓取——2026-12-04 agent2 trace（tr_runner_e50fd301）实证该模式 59 轮迭代仅出 3 家；2026-12-08 生产 trace（tr_runner_2197f04b844549668ec2fcbdca837f85）再次复犯（heredoc python 盲试 10 种列表页 URL 编码 + 串行 curl，25 分钟仅出十余条）。CN 名录挖手机一律走 `qy_pipeline.py`（首选，一条命令全链）/ `multi_source_crawl.py` / `import_closed_loop.py`，列表页发现、URL 编码、分页规律全部交给脚本，LLM 不在循环里试错。
- **批量护栏**：停等一次，最多催一次；重查合并成一批、最多 2 轮；失败站合并一个降级批次、只降级 1 次；仍失败标 `blocked` / `needs_manual` 如实上报。
- 宿主 `WebSearch` / `WebFetch` 豁免仅限整个 campaign 累计查询 ≤3 条，或单页人工核对。
- **同一 URL 只抓一次**：负责人、邮箱、电话共用一份 `evidence/probe/<company>.json`。
- 200 家规模按 25 家切块落盘，静态资料只读一次，不逐块重读。

```bash
# 执行器注入方式见「我方环境差异」第 2 条，命令模板原样使用
python scripts/batch_delegate.py search --input <campaign>/queries.txt \
    --out-dir <campaign>/evidence/search --region CN --per-query 10 --companies-only
python scripts/batch_delegate.py scrape --input <campaign>/leads.csv \
    --out-dir <campaign>/evidence/probe --status qualified --workers 2
```

## 执行流程（7 步）

### 第 1 步：brief 与信息类型（已提供就不问）

用户已给出目标市场/行业/规模与负责人范围时，直接写 `brief.md` 开工。缺关键要素才澄清，固定顺序、最多 2 轮、每轮 ≤4 问，推荐值直接生效：

1. 先问目标国家/地区（2 位码）——决定搜索源与渠道偏好。
2. 再问负责人范围（决策链关键人 / 只最高决策人 / 所有公开联系人）与输入模式（已有名单 / 从零找）。
3. **渠道按问答/上下文确定，不强制 email+call 都找**：用户提到「加微信/发短信/手机号/WhatsApp」→ 聚焦 `channels=["call"]` + `phone_types=["mobile"]`（中国法人/高管手机走第 5 步层 3b「同页姓名一致闭环」法，见 `references/cn-directory-mobile-playbook.md`）；提到「发邮件/邮箱」→ 只开 `email`；提到「打电话/建联」→ 开 `call`（手机/固话/400/总机按需）；**都没说才默认** `["email","call"]` + 全 phone_types。下游动作直接决定采集口径，这一步不要漏判。不生成话术、不分析企业特点属固定边界，无需确认。

`brief.md` 至少含：目标市场、ICP（行业/规模/地域/排除）、负责人范围、**渠道与电话类型范围**、目标数量、business_key、segment。
同时写 `meta.json`（`business` / `market` / `segment` / `default_lang` / `timezone` /
`legal_basis` / `consent_status` / `channels` / `phone_types`）。

```bash
python scripts/contact_pack.py init --campaign <campaign> --market CN
```

### 第 2 步：搜索源与渠道偏好

读 `references/search-engine-map.md`，列 3-5 个本地搜索引擎、4-8 个行业名录/协会/展会、地区渠道偏好，写 `sources.md`。渠道偏好与第 1 步 `meta.channels`/`meta.phone_types` 保持一致：只挖已启用渠道（如只要手机就不把固话/400 计入交付）。

### 第 3 步：找目标企业清单（已有名单则跳过）

按 `references/lead-search-playbook.md` 组织 query，全部写进一个 `queries.txt` 一次批量委托。一轮 30-50 家原始候选；结果逐份相关性质检，无关整批丢弃重查（最多 2 轮）。合格企业写入 `leads.csv`：

```bash
python scripts/contact_pack.py upsert-lead --campaign <campaign> --data leads_batch.json
```

### 第 4 步：交叉定位官网 + 筛选打分

`<公司名> <国家> official site` 合并成一批 query；URL 与公司名一致性校验，排除黄页/社媒/中间商。找不到官网标 `rejected / no_official_site`。按 4 项（地域/规模/业务相关/联系方式可得性）打分写 `score`。

### 第 5 步：分层寻人 + 姓名驱动找联系方式（核心）

官网通常只公开核心人员姓名、不列其本人联系方式。因此本步是 **「官网定人 → 按姓名外查联系方式 → 逐级回退」** 的四层漏斗，每层命中即停、未命中才进下一层：

```
层1 官网定人：抽目标岗位负责人姓名（姓名+职位+来源URL+摘录，过中文人名闸门）
      ↓ 有姓名但无本人联系方式
层2 搜索引擎按人名找："<公司名>" "<姓名>" 邮箱 OR 电话 OR 手机 / contact / 名片
      ↓ 未命中
层3 企业信息站找：企查查 / 天眼查 / 爱企查 / 企信通 的「主要人员 / 联系人 / 企业邮箱」
      ↓ 未命中
层4 回官网深挖：新闻稿署名 / 团队页深层 / 招聘JD / PDF手册 / 展会名录 / 页面源码反混淆
      ↓ 仍未命中 → 留空或挂通用邮箱总机（name=公开联系方式），不得伪装成本人
```

**四层执行细则：**

- **层 1（官网）**：按 `references/decision-maker-playbook.md` 的 6 条路径与优先级抽姓名，每条必须有姓名 + 职位 + 来源 URL + 摘录；过中文人名形态闸门。官网当场可见的邮箱/电话一并记录。
- **层 2（搜索引擎按人名）**：拿到姓名后，把 `<公司名> + <姓名> + 联系方式词` 合并成一批 query 检索；可命中官网新闻稿、行业媒体报道、展会名录、公开 PDF、公开职业页署名。**只认公开商业信息**，命中人名的电话/邮箱必须有原文摘录与 URL，能证明是该人的才挂到该联系人。
- **层 3（企业信息站）**：企查查/天眼查/爱企查/企信通等公开详情页的「主要人员 / 联系人 / 企业邮箱 / 联系电话」，只取公开可见内容，不绕过登录墙。这类站点常给的是企业总机或通用邮箱 → 标注 `directory` + `medium`，如实写成「企业总机/公开联系窗口」，**不得当成该人本人直线**。
- **层 3b（中国名录/黄页站闭环挖法人手机）**：目标市场 CN 且只挖 `mobile`（加微信/发短信场景）时，优先走 `references/cn-directory-mobile-playbook.md` 的「同页姓名一致闭环」法——qiyeku.cn / b2b168.com / yunhuangye.com / likuso.com 等名录黄页详情页**同一页面**同时给出「联系人姓名+手机」与「法定代表人（或高管职位）同姓名」，姓名一致才证明归属（2026-12-04 放宽：联系人≠法人姓名时照常入库，身份如实标「联系人」不冒认法人，见 playbook 判定规则节）。三种闭环模式：A 商铺页「联系人=法定代表人同名」；B 黄页页「法人：X 电话：Y」且在线联系同号；C 高管职位（总经理/董事长/厂长/执行董事）+姓名。闭环通过才入库（`verified=true`、`confidence=high`、`source=directory`），逐批用 `import_closed_loop.py` 幂等导入；仅「联系人+电话」无身份字段的一律不入库。
  - **批量扩量（数十~数千家/轮，CN mobile 默认首选）**：走 `references/bulk-multi-source-playbook.md` —— **qiyeku 源首选 `qy_pipeline.py`（关键词一条命令全链：`--city 上海 --industry 房地产 --target N --workers 8`）**；跨来源或已有列表页 URL 时用 `multi_source_crawl.py` 批量闭环（b2b168 省-市-行业黄页为主、qiyeku 黄页为辅），`hourly_b2b_crawl.py` 每小时双通道轮转执行；搜索发现的详情 URL 用 `b2b_urls_import.py` / `qy_import_fresh.py` 直导。批量参数：`--workers 8~24`（workbuddy 2026-12-04 实测 qiyeku 详情页 24 并发可扛）、`--target N` 达标即停（铁律 15）、`--exclude-values` 传 `lead_scout_db.py known-values --channel call --out <绝对路径>` 导出的已库号码（抓取前预排除，重跑不浪费抓取）。出现无「法人」字段模板页 = 该源被限流信号——脚本已内置自适应降速（AdaptiveGate 指数休眠），持续恶化时换数据源不硬刷；机房 IP 被名录站限流可配环境变量 `AID_SCRAPE_PROXY`（住宅代理/反向隧道出口，脚本层零改动，配了即生效；脚本启动自动做出口 IP 对比验证——代理出口≠直连出口才算生效——并记录经代理结果流到 `log/temp/qiyeku-tunnel.log`，隧道断/半死会话活但通道 0 字节的形态靠它识别）。来源站清单与反爬纪律见 `references/search-engine-map.md`「中国名录/黄页批量来源站」节。**代理纪律（2026-12-15 生产事故）：`AID_SCRAPE_PROXY` 已配置时严禁在命令行内联清空（`AID_SCRAPE_PROXY= python ...`）转直连——直连机房出口只会更快触发限流；代理出口也不可达时（discover 报「主机不可达 http=000」）说明源站主机死亡，换出口无效，唯一出路是换数据源或传 `--lists`。单源单轮连续抓取 ≤10 分钟，单轮内连续多页 len=0 说明限流已触发，立即换源轮转（`hourly_b2b_crawl.py` 双通道已内置），不硬刷。**
- **层 4（回官网深挖）**：带姓名回官网找新闻稿署名、团队页深层路径、招聘 JD 联系人、产品手册 PDF、展会名录、`email_deobfuscate.py` 反混淆还原。这是「带着人去找」，与层 1 的广撒网不同。
- **仍未命中**：写 1 条 `name=公开联系方式`、`role_level=unknown`，挂官网明示的通用邮箱/总机；或保留已找到的姓名但联系方式留空。**绝不编造，手机号一律不推断。**

**邮箱/电话处理**：`aid_scrape_executor.py` 已内置反混淆 + 邮箱职能分类（`cmd_contacts` 映射口径：relevant+personal→medium（个人归属需核验）/ relevant+generic→high（官网明示）/ generic→medium）+ 电话 `phone_type` 初判（CN 规则 + 北美 800 段；海外判不出的留空，由证据显式标注）。电话统一 E.164 后再写 `channel_evidence`。标注写进坐标的 `phone_type` 字段，同时在 evidence 里注明判断依据（如「官网标 Mobil」「400-xxx 企业热线」「0510 区号固话」）。

先写联系人主表，再逐条追加坐标（**名录站闭环批量导入可直接走 `import_closed_loop.py`，一次写齐三张表**）：

```bash
python scripts/import_closed_loop.py --campaign <campaign> --data ver_batchN.json
# 或逐条手动路径：


```bash
python scripts/contact_pack.py upsert-contact --campaign <campaign> --data contacts_batch.json
python scripts/contact_pack.py add-channel --campaign <campaign> --data channel_evidence.jsonl
python scripts/contact_pack.py suppress --campaign <campaign> --scope address \
    --value optout@example.com --reason "明确拒绝"
```

巡检执行器返回的邮箱条目用 `type / function / relevance`，不含 `company / source_url / confidence`；先跑 `batch_delegate.py contacts` 做映射，再按契约字段落盘，不要直接喂进包里。

**效率纪律**：层 1 官网巡检仍是一次 `batch_delegate.py scrape` 覆盖全批；层 2-4 只对「有姓名但缺本人联系方式」的联系人发起定向补查，按人名合并成一批 query，不做逐家停等。

### 第 6 步：质检

逐项过 `references/decision-maker-playbook.md` §5 与 `references/multi-channel-email-phone.md` 的清单：每家 ≤2 人且职位不同、每个坐标有来源与证据、邮箱已反混淆、电话 E.164、**call 坐标已标 phone_type 且手机/400/总机分类正确**、通用邮箱/总机未伪装、无编造。证据不足写「证据不足」，不脑补。若下游要加微信/短信，确认导出的 mobile 坐标确实是手机号而非固话/400。

### 第 7 步：打包、校验、导出

```bash
python scripts/contact_pack.py build --campaign <campaign>
python scripts/contact_pack.py validate --campaign <campaign>
python scripts/contact_pack.py status --campaign <campaign>
python scripts/contact_pack.py export --campaign <campaign> --channel email \
    --out <campaign>/queue/email.csv --format csv
python scripts/contact_pack.py export --campaign <campaign> --channel call \
    --out <campaign>/queue/call.csv --format csv
# 只导手机号（加微信/发短信场景）：
python scripts/contact_pack.py export --campaign <campaign> --channel call \
    --phone-type mobile --out <campaign>/queue/mobile.csv --format csv
```

`build` 执行内置工程规则（免打扰、推断邮箱拦截、每公司 ≤2 人、EU/EEA/UK/CA 电话同意记录、E.164 校验、缺证据拦截），把不合规坐标标成非 `ready` 并写进 `contact_pack.json.validation`。

**交付终点**：`build` 成功后执行 `python scripts/lead_scout_db.py import-pack --campaign <campaign>` 落库（跨轮去重，返回 JSON 报新增/跳过已库数与 `record_page_url`），然后一句话摘要（企业数 / 联系人数 / 各渠道可用联系方式数 / 校验结论）+ 用 markdown 链接给出寻客记录页跳转（`[查看寻客记录](record_page_url)`，链接原样引用 import-pack 返回值（已是含域名的完整绝对 URL，已带 run_id 批次过滤参数，新 Tab 打开；**禁止自行增删改链接的任何部分，尤其禁止改换/拼接域名**——拼错域名会落到无关站点 404））。**不粘贴名单全文，不发送任何消息，不把 CSV/JSON 文件作为附件交付**（文件数据包仅在租户存储备查）。

**面向用户的话术规范**：给用户看的回复用自然语言（如「3 条号码均校验通过，可直接拨打/加微信」），**禁止**出现 ready / issues / campaign / status / 坐标 等内部术语与 `(ready 3 / issues 0)` 这类计数格式——这些术语只留在文件内容与控制台输出里。

## 脚本清单（经 skill_execute 调用）

| 脚本 | 用途 |
|------|------|
| `contact_pack.py` | Contact Pack v1 生产端：init / upsert / add-channel / suppress / build / validate / export / status；campaign 目录解析进租户存储。上游 v1.0.1：跨公司 contact_id 冲突拦截、add-channel 即时 E.164 校验、增量追加、坏行容错、export --columns |
| `batch_delegate.py` | 批量 search / scrape / contacts 字段映射（执行器经 `B2B_WEB_SEARCH` / `B2B_WEB_SCRAPE` 注入） |
| `aid_scrape_executor.py` | 官网巡检执行器：bridge web-search-pro 抓取实现 + 邮箱反混淆/职能分类 + 电话分类 |
| `email_deobfuscate.py` | 邮箱反混淆（ROT13 / Cloudflare / `[at]` / JSON-LD），纯标准库，`--selftest` 自检 |
| `import_closed_loop.py` | ★ 闭环法人手机批量导入（幂等，三种闭环模式校验，CN 名录站专用；campaign 解析同租户存储规则） |
| `multi_source_crawl.py` | ★ 多来源批量闭环抓取（b2b168 + qiyeku + likuso 列表页→详情页→自动导入，done.txt 断点去重） |
| `hourly_b2b_crawl.py` | ★ 每小时双通道执行器（b2b168+qiyeku 轮转、自动递增 rotate、供定时任务调用；campaign 解析同租户存储规则） |
| `b2b_urls_import.py` | ★ qiyeku b2b 商铺页 URL 批量导入（搜索通道，断点去重） |
| `qy_pipeline.py` | ★ qiyeku 一条命令全链（2026-12-09 新增）：`--city/--industry` 中文关键词自动发现省/行业列表页（匹配不到打印候选名单 exit 3，用候选名重发，禁止盲试 URL）→ 并发抓详情（AdaptiveGate 降速、移动黄页优先失败回退桌面页）→ 闭环 → 导入，`--target` 达标即停，末尾 `[pipeline] {...}` summary 一行汇报 |
| `qy_import_fresh.py` | ★ 绕过 done.txt 的 qiyeku 详情页直导（搜索通道降级用；2026-12-09 升级：--workers 并发 + done_fresh.txt 断点 + 降速自适应 + --exclude-values + --target） |
| `qiyeku_mass_crawl.py` / `qiyeku_crawl.py` | qiyeku 黄页列表批量 / 单页抓取解析（含 m.qiyeku.cn 移动黄页闭环；fetch 统一支持 `AID_SCRAPE_PROXY` 代理出口与 AdaptiveGate 降速） |
| `role_funnel.py` | ★ 角色漏斗台账（v1.4.0 新增，源自上游 b2b-role-contact-finder）：init/seed/add-companies/add-persons/add-phones/report/build/validate；role_type 自动判定、target_roles 口径过滤（off_target 不拉黑）、owner_basis 归属判定、一号一人 conflict、每公司 1主1备 上限、集团双计数；campaign 解析同租户存储规则 |
| `lead_scout_db.py` | ★ 寻客专表落库（init_tables 自启动建表；import-pack 幂等导入 contacts_ready.csv、import-funnel 导入角色漏斗交付物，租户级 dedup_key 跨轮去重，conflict 降级待核验且 status_note 保留原因；list-companies 已库公司清单供下一轮排除重挖；known-values 抓取前预排除；stats 汇总） |

## 资源索引

| 文件 | 用途 |
|---|---|
| `references/contact-pack-contract.md` | 数据契约（权威） |
| `references/decision-maker-playbook.md` | 负责人定义、6 条查找路径、中文人名闸门、质检清单 |
| `references/multi-channel-email-phone.md` | 邮箱/电话采集口径与置信度表 |
| `references/contact-discovery.md` | 联系人通用路径（官网/名录/报道） |
| `references/retrieval-layer.md` | 检索层总纲、降级链、批量护栏 |
| `references/search-engine-map.md` | 各国搜索引擎、名录、渠道偏好 + 中国名录/黄页批量来源站清单 |
| `references/cn-directory-mobile-playbook.md` | ★ 中国名录/黄页站法人手机号「同页姓名一致闭环」法（CN 挖 mobile 首选） |
| `references/bulk-multi-source-playbook.md` | ★ 批量多来源名录抓取（b2b168/qiyeku 列表页批量闭环、来源站全景、反爬纪律、每小时执行器用法） |
| `references/lead-search-playbook.md` | 搜索词模板 |
| `references/email-compliance.md` | 各地区冷邮件法规（合规标记依据） |
| `references/company-roster-sources-cn.md` | ★ 角色漏斗 Stage 1：中国大陆企业名录四层来源（L1 权威名录/L2 集团官网/L3 招采平台/L4 工商库）与枚举路径 |
| `references/role-mapping.md` | ★ 角色漏斗 Stage 2：业务 → role_type（11 类口径）→ 岗位族词典 → 职级判定 → 组织层级矩阵 |
| `references/person-evidence.md` | ★ 角色漏斗 Stage 2：人岗匹配三证原则、证据类型判定表、判伪清单 |
| `references/phone-resolution-cn.md` | ★ 角色漏斗 Stage 3：手机号来源层级、owner_basis 归属判定、一号一人冲突处理 |
| `assets/cn-realestate-developers-seed.csv` | ★ 98 家中国大陆房企起步名录（央企 22/地方国企 40/混合 5/民营 21/外资港资 10，91 个集团），角色漏斗 Stage 1 seed |
| `assets/brief_template.md` | brief 模板 |
| 外层检索能力 | `WebSearch` / `WebFetch` 或注入的执行器，不属于本技能 |

## 与下游技能的接口

下游只消费 `ready` 坐标，**不得**自己重抓官网、改 `contacts_ready.csv`、绕过 `suppression.csv`：

```bash
python scripts/contact_pack.py validate --campaign <campaign>
python scripts/contact_pack.py export --campaign <campaign> --channel email \
    --out <campaign>/queue/email.csv --format csv
# 投递后按下游技能自己的回执表写结果
```

- 坐标转入数据库链路（b2b-lead-research / b2b-email-sender 的 DB 表）时，用
  `export --format json` 产出导入源，经 `lead_db.py add-lead/add-contact/add-channel`
  显式导入，本技能不自动写库。
- 本技能输出不含话术：下游邮件/电话技能若需要正文/开场白，须由用户另行提供或调用话术类技能，本技能不生成也不补写。
