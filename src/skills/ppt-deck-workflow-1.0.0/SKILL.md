---
name: ppt-deck-workflow
description: 按用户材料制作、套用品牌或模板、编辑原生可修改的 PPTX。适合经营汇报、培训、方案汇报，以及要求复用模板页或修改已有文稿的任务。
version: "1.0.0"
author: aid-work-agent
requires_tools: [ppt_process, cp]
metadata:
  opt_in: true
---

# PPT 制作与编辑

先确认受众、汇报目的、素材及用户想保留的内容。材料足以判断时直接制作。短简报从结论和行动入手。业务数字、单位、期间、来源及已知限制按原材料保留。仅有主题时写方法、判断和行动，企业业绩与案例须有资料。

数值关系先逐项核对再写到页稿。按原始观测保留期间、数值、单位和来源。每项变化需要本期及真实基期；首个观测缺上期时仅作基线，N 个相邻观测对应 N−1 个相邻变化。先把相邻变化填在有上一期数据的表格行，再写结论。趋势标题优先写“从期初值升至期末值”或“相邻比较的方向一致”。提交 slides 前，逐页对照数据表检查标题、导语和总结中所有含“环比”“同比”“连续”的表述。比较次数只按有基期的行计算；每个区间增减明确标出起点和终点。

长材料按事项保留行动、责任人、向谁汇报、时点与期限、证据及触发条件。拆页后仍按原材料逐项核对这些内容。

## 选择制作方式

| 用户需要 | 操作 |
|---|---|
| 从零制作，或沿用上传模板的颜色、Logo 和字体 | 编写结构化页稿，调用 `ppt_process(operation="generate_vi", slides=[...])`。需要品牌时传 `template`，否则使用默认视觉。 |
| 复用指定模板原页或母版占位符 | 先调用 `analyze_template` 取得来源页或版式及可填对象，再调用 `fill_template`。若分析返回目录，用 `analysis_cursor` 读取相关索引。 |
| 修改现有 PPTX | 以原稿为 `source`，按要求提交 `edit` 的 `ops`。编辑页码从 1 开始，检查命中数和逐项结果。 |
| 用户需要原生可编辑趋势图，或提供现成的大纲且希望自动规划 | 调用 `generate` 传正文、任务目的与已有图表数据。传入原始序列、单位和来源；如需嵌入已上传图片，使用 `images: [{path,title,caption}]`。 |

制作新稿时判断模板用途。提取品牌色、字体与 Logo 直接把附件传入 `generate_vi`。用户说“用模板原页”“保持原版式”“保留背景、图标和位置”时，按 `analyze_template` → `fill_template` 执行。沿用整页时每页使用 `{"mode":"copy","template_slide_index":0,"replacements":{"原文字":"新文字"}}`，来源页索引以分析结果为准。针对已交付原稿的局部修改才用 `edit`。

## 编写页稿

每页写一句读者要记住的判断，再放足以支持判断的内容。指标选 `stats`（最多四项），需要逐个读数时用 `table`，对照两种方案用 `twocol`，按日期排列用 `timeline`，讲解步骤用 `process`。图片与一组要点对应时用 `image_text`，并排比较两到四张图时用 `image_grid`。长中文按观点拆页，数据表续页时复用表头及单位。行动页用 `bullets` 或 `timeline`，结尾用 `end`。说明下一步和责任人。

- `bullets` 的 `items` 每项含 `h` 和具体说明 `d`。 `timeline` 也用 `items`，`process` 用 `steps`，各项含 `h`。
- `twocol` 的 `left`、`right` 分别形如 `{"h":"栏标题","items":["业务要点"]}`。
- `stats` 每项用 `num`、`label`、`desc`。 `table` 用 `head` 与 `rows`，每行与表头列数一致。
- `image`、`image_text` 的 `image` 用当前工作区已登记的图片路径。 `image` 页用 `caption`，`image_text` 页用 `lead` 或 `points` 写明图注。 `image_grid` 的 `images` 使用路径或 `{src,caption}`。
- 模板或原稿用当前执行中附件给出的实际路径。历史会话附件可先检出。输入、分析和操作字段示例见 [参数示例](references/examples.md)。

## 检查与交付

优先一次提交完整页稿。检查工具的页数、QA、warnings 与 partial。编辑零命中或操作未应用时，根据实际文本或页码修正，或如实说明剩余问题。模板分析本身只有结构结果；只有生成或编辑成功才登记成品。

用 `cp(source_file_path="工具返回的 file_path", display_name="成品.pptx", register_download=true)` 交付。聊天回复使用 cp 返回的下载链接，简要写出实际页数和已完成的编辑。需要预览时在 VI 生成传 `preview=true`，预览用于快速核对版式。
