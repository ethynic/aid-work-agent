---
name: ppt-content-planner
description: >
  PPT 内容策划前置技能。当用户要"做一份 PPT"但主题、受众、核心信息尚不清晰，
  或希望"先讨论内容再出片"、"先定架构和每页要点"、"别直接生成，先给策划方案"时使用。
  通过结构化多轮访谈（ask_user 工具）明确需求，产出叙事架构、逐页核心内容与
  符合 pptx-vi-gen 契约的 content.json，经用户确认后交接 pptx-vi-gen 出片。
  仅负责策划与交接，不直接渲染 PPT。
metadata:
  version: "1.0.0"
  author: aid-work-agent
  trigger_keywords:
    - 先讨论PPT内容
    - PPT策划
    - PPT大纲
    - 先出方案再生成PPT
    - PPT逐页内容
    - 帮我规划PPT
    - PPT架构
---

# PPT 内容策划（ppt-content-planner）

## 目的

把"我要做一份 PPT"这类模糊诉求，转成一份**用户确认过的、可直接出片的内容策划**：
明确的叙事结构、章节划分、逐页标题/导语/要点，以及一份通过校验的 `content.json`。
本技能是 `pptx-vi-gen` 的前置环节，只做策划与交接，不渲染 PPT。

**与 pptx-vi-gen 的分工**：本技能回答"讲什么、按什么顺序讲、每页讲什么"；
pptx-vi-gen 回答"怎么画出来"。两者解耦，策划稿可脱离出片工具单独评审。

## 何时使用

- 用户要做 PPT，但受众/目标/页数/核心主张尚未明确。
- 用户明确要求"先讨论内容"、"先给大纲/架构"、"先策划再生成"。
- 用户提供的素材零散（多个文件、一堆想法），需要先梳理成叙事。
- 用户对直接生成的 PPT 不满意，想从内容层面重做。

**不要使用本技能**：
- 用户已给出完整逐页内容，只要求出片 → 直接 `skill_execute` 调用 `pptx-vi-gen` 的 `generate.py`。
- 用户对**本技能出片的 deck** 提局部修改（改字/加页/删页）→ 用 `pptx-vi-gen` 的 `edit.py`，不要重新策划生成。

## 工作流（四阶段，按顺序推进）

### 阶段 1 · 结构化访谈

加载 `references/interview-guide.md`，按其中的必问维度用 `ask_user` 工具分 2–3 轮提问（每轮 2–4 题）：

1. **第一轮**：主题背景、目标受众、场景与行动目标、篇幅时长。
2. **第二轮**：核心主张、必含内容、素材与证据。
3. **第三轮**：风格/品牌/模板、禁忌、补充确认。**必问"是否上传模板"**：上传则记录模板路径，出片时传 `--template`；未上传则走"无模板"路径，在策划阶段按内容自选 theme/master/colors。

规则：
- 每题带一个合理默认选项，用户答"随意/你定"即采用默认值并记录为假设。
- 每轮结束复述结论并请用户确认；维度 1–5 必须有答案才进入下一阶段。
- 用访谈笔记模板维护记录（见 `references/interview-guide.md` 末尾）。

### 阶段 2 · 架构策划

加载 `references/narrative-frameworks.md`，依次完成：

1. 按"受众 × 行动目标"选**一种**主叙事结构（PSEA / SCQA / 结论先行 / 能力递进 / 时间演进 / 对比选型）。
2. 按页数区间规划章节，页面节奏符合"内容页占 60%–75%"。
3. 逐页写五要素：标题（结论式）、导语（这页证明什么）、内容、版式理由、配图说明。
4. 按 `references/content-schema.md` 的变体容量表选 role + variant，逐页核对条目数。
5. **选视觉骨架**：加载 `references/theme-selection.md`，按模板来源决策——
   - 客户上传模板：尊重模板 VI，出片时传 `--template`，content 不强行覆盖配色。
   - **无模板**：按行业/受众/内容显式选定 `theme`（4 套）、`master`（120 种 = 100 几何 + 20 图片）、`colors`（bg/accent/ink 三色），禁止写死"深蓝+金"。这三项是无模板时的唯一视觉来源，必须写进 content.json 顶层。

**关键约束**：渲染器对多数版式的条目数有硬上限（超限**静默截断**，内容丢失且不报错），
如 `bullets.cards/icon_grid/pyramid` 等最多 4 条、`bullets.icon_cols/ladder` 与 `process.funnel/loop` 最多 5 条。
转写前必须逐页核对 `references/content-schema.md` 的容量上限表；条数多时改用 `bullets.stack`（不截断）、`bullets.icon_rows`（2–7）或拆页。

### 阶段 3 · 产出策划稿与 content.json

1. 用 `assets/plan_template.md` 写出人可读策划稿，保存到用户会话工作目录，文件名 `<主题>-策划稿.md`。
2. 严格按 `references/content-schema.md` 转写 `content.json`，保存到同目录。字段缺失就直接省略，不要填空字符串。无模板时顶层必须带 `theme` / `master` / `colors` 三项。
3. 运行校验：

```
skill_execute(skill="ppt-content-planner", command='python scripts/validate_content.py content.json')
```

4. 修正所有 ERROR（WARN 可保留但需在策划稿"已知限制"中说明）。
5. 向用户展示策划稿要点（叙事结构、章节、页数、每页标题一句话），**明确询问是否确认出片**（可用 `ask_user`）。收到确认前不得进入阶段 4。

### 阶段 4 · 确认后交接出片

用户确认后运行（handoff 脚本会再次校验、定位同目录部署的 pptx-vi-gen、生成原生可编辑 PPT 与 QA 预览图）：

```
skill_execute(skill="ppt-content-planner", command='python scripts/handoff.py content.json 输出.pptx')
```

- 客户上传了模板时加 `--template "模板.pptx"`；**不传时由 content 顶层的 theme/master/colors 决定全部视觉**（content 缺这三项会降级默认 VI 并告警——这是策划失职，不要让它发生）。
- 出片后用返回的预览图做一次视觉检查（空白页、溢出、截断），发现问题回到阶段 2–3 修改策划稿并重跑。
- 最终交付 PPT 与预览，并说明哪些信息仍为占位/待补。

## 用户修改策划稿时

- 改结构/换叙事 → 回到阶段 2，重写出受影响章节的逐页策划。
- 只改某页文案/数据 → 直接改 `content.json` 对应页，重跑校验。
- 加页/删页 → 同步更新策划稿的页面总览与页码，重跑校验。
- deck 已生成且用户手工改过 → 不要用本技能重生成，改用 `pptx-vi-gen` 的 `edit.py` 做局部修改。

## 资源

| 文件 | 用途 |
|---|---|
| `references/interview-guide.md` | 访谈维度、问题清单、追问策略、笔记模板 |
| `references/narrative-frameworks.md` | 叙事结构库、页数规划、逐页写作规范、自检清单 |
| `references/content-schema.md` | content.json 字段速查、43 种变体、**容量上限表** |
| `references/theme-selection.md` | 按行业/受众/内容选 theme/master/colors 的决策表与配色参考 |
| `assets/plan_template.md` | 策划稿 Markdown 模板 |
| `scripts/validate_content.py` | 结构/字段/容量校验，拦截静默截断 |
| `scripts/handoff.py` | 确认后调用同级 pptx-vi-gen 出片并生成 QA 预览 |

完整字段说明以 `pptx-vi-gen` 技能的 `references/usage.md` 为权威来源。

## 边界

- 不杜撰数据、案例、客户名；缺失信息标注"待补"。
- 不写死任何默认配色；无模板时必须按内容为每份 deck 重新选 theme/master/colors。
- 不跳过用户确认直接出片。
- 不直接渲染 PPT；渲染由 `pptx-vi-gen` 负责。
- 用户诉求超出 PPT 范畴（视频、交互、实时数据）时说明边界并给出替代方案。
