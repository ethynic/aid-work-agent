# PPT 工具设计（ppt_process）

> 版本：v3.0（整合版）｜日期：2026-10-09｜状态：✅ 已实现并持续维护
> 设计参考: [MiniMax pptx-generator](https://github.com/MiniMax-AI/skills/blob/main/skills/pptx-generator/SKILL.md) (MIT License，基础版设计参考)
>
> 本文档是 PPT 工具的唯一现行架构与设计文档，按当前代码库实际实现整合撰写，
> 并已并入以下历史文档的有效内容（原件已删除，过程细节见 git 历史）：
> - 基础版设计（2026-05-09，python-pptx 单渲染器时代，条目 20260512-1711）
> - 增强设计与开发计划（2026-06-30，Node/PptxGenJS 双运行时 + HTML 导出，条目 20260630-2158）
> - 图片资产接入设计与计划（2026-09-23，images 入参，条目 20260923-2340）
> - 深度调研报告（2026-05-09，结论均已落地，无需独立保留）

## 1. 工具定位与演进

`ppt_process` 是 Agent 生成/转换 PPT 的唯一工具入口（`PptProcessTool`，category="file"）。
演进脉络：

| 阶段 | 时间 | 交付 |
|------|------|------|
| 基础版 | 2026-05 | python-pptx 单渲染器、planner LLM 编排、模板基础分析 |
| 增强 | 2026-06/07 | Node + PptxGenJS 主渲染器、SlideDeckSpec 中间协议、HTML 双路径导出、模板跟随审计、QA 闭环 |
| 图片资产 | 2026-09 | `images` 结构化入参（分析图表嵌入），租户根域校验 + 确定性 reconcile |

## 2. 对外契约（入参）

`PptProcessInput`（`ppt_process_tool.py:47-106`）：

| 字段 | 类型/约束 | 说明 |
|------|-----------|------|
| `instruction` / `content` / `output_name` / `context` | Optional[str]，strip 后空串归 None | instruction 用户目的；content 待处理正文；output_name 业务文件名（优先级最高）；context 仅兼容旧调用，由 normalizer 拆分 |
| `content_type` | `auto/text/markdown/html/slide_deck_spec/md/json/spec` | auto 由 normalizer 推断：HTML 起始标签→html；JSON 含 title+slides→slide_deck_spec；markdown 标题→markdown；否则 text |
| `export_mode` | `editable/high_fidelity/both` | HTML 转 PPTX 时使用；both 返回 `file_path` + `alternate_file_path` 双产物 |
| `file_paths` | Optional[List[str]]，剔空白项 | .pptx 模板 / .html 文件；外部文件须先 `cp` 进 workspace |
| `images` | Optional[List[ImageAssetInput]]，≤20 项 | 图片资产（见 §5） |

- 校验：content/context/file_paths 全空直接打回。
- `ImageAssetInput`（`ppt_process_tool.py:22-44`）：`path/title/caption` 三字段必填、strip 非空。
- 工具描述（TOOL_DESCRIPTION）契约要点：instruction+content 优先；HTML 转换须 content_type="html" + export_mode；外部文件先 cp；生成后必须调 `cp` 注册下载（both 模式两条路径分别 cp）。
- 标题优先级：`output_name` 去扩展名 → content 中 Markdown H1/H2 → `SlideDeckSpec.title` → planner 返回 title → "演示文稿"。

## 3. 模式体系与路由

`_detect_mode`（`ppt_process_tool.py:217-231`）优先级：

1. file_paths 含 .pptx → `template`
2. file_paths 含 .html/.htm → `html_to_pptx`
3. content_type=="html" → `html_to_pptx`
4. content_type=="slide_deck_spec" → `spec_to_pptx`
5. content 满足 `_looks_like_outline`（markdown 标题/编号列表/长度>200）→ `outline_to_pptx`
6. 否则 → `topic_to_pptx`

`images` 仅支持 `topic_to_pptx` / `outline_to_pptx`；其余模式传入即整体打回
（"images 仅支持主题/大纲生成模式；模板、HTML 与 spec 模式不支持传入图片资产"，
`ppt_process_tool.py:181-185`）。

## 4. 端到端架构

Python 编排 + Node 渲染的双运行时架构：

```text
PptProcessInput
  → PptInputNormalizer.normalize（context 拆分、content_type 推断、标题抽取）
  → _detect_mode 路由
  → 四路分发：
      auto(topic/outline)  planner → SlideDeckSpec → NodePptRenderer / python-pptx 兜底
      template             planner → TemplateAnalyzer → generate_from_template（python-pptx）
      html_to_pptx         HtmlExporter(Playwright) → spec → _render_node_spec
      spec_to_pptx         SlideDeckSpec 校验（不经 planner）→ _render_node_spec
  → _apply_quality_validation（strict 失败删产物并阻止交付）
  → file_path + qa_summary + warnings
```

### 4.1 auto 模式（topic/outline）

- `PPTPlanner.plan_from_topic / plan_from_content`（LLM 将主题或 Markdown 规划为统一 JSON 大纲；
  images 资源清单注入见 §5）→ `reconcile_image_slides` → `_generate_ppt`。
- `_generate_ppt`（`ppt_process_tool.py:472-510`）：
  - **主路径**：`PPT_RENDERER`（默认 pptxgenjs，`ppt_config.py:25`）且 Node 渲染器可用时，
    `SlideDeckSpecBuilder.from_planner` → `NodePptRenderer.render`（调
    `renderer-node/dist/render.js` 子进程）。
  - **兜底**：任何异常且 `PPT_RENDERER_FALLBACK`（默认 true）时，`get_theme` +
    `PPTGenerator.generate`（python-pptx，按 type/layout 分发 `layouts/*.py` 渲染器），
    结果附回退 warning。

双运行时边界（增强阶段确立，仍然有效）：Node 渲染器是工具内部子进程，只接收
spec JSON 文件路径、输出目录和渲染参数，不访问会话、租户、数据库或 LLM；Python 侧
负责超时、错误捕获、日志、临时目录清理、文件命名和交付。

### 4.2 SlideDeckSpec 语义模型

自研轻量 JSON 中间协议（`spec.py` + renderer-node 侧 `spec.ts`），统一 1280×720 px
坐标（Node 渲染器内部 `px/96` 转 inch）。设计原则：

- 字段尽量贴近 PptxGenJS API（`addText/addShape/addImage/addTable/addChart` 同名 options），减少转译成本。
- 节点类型：Text/Shape/Image/Table/Chart/Group/RasterLayer；每个节点带 `position/id/name`。
- LLM 不直接生成渲染代码，只生成或修正 spec；渲染确定性由 Node renderer 保证。
- 结构校验：节点越界（x+w>width 等）抛错；`extra=forbid`、`slides≥1`。
- WebGL、复杂滤镜等无法稳定映射的视觉效果用 `RasterLayerNode`（图片层），结果元数据中显式说明。

`spec_builder.py`：planner JSON → SlideDeckSpec；未知名 layout 回落 bullets、字段截断、
超限拆页（`_split_slide/_split_table/_split_chart`）；确定性坐标来自 `layout_registry.py`
的 Frame 注册表，共 11 种布局：cover/toc/section/bullets/stat/comparison/timeline/
chart/table/image/summary。

### 4.3 template 模式（模板跟随）

`_handle_template`（`ppt_process_tool.py:391-446`）：planner.plan_from_content →
`TemplateAnalyzer.analyze`（模板审计）→ match_content_to_layouts →
`generate_from_template`（python-pptx 直接克隆源幻灯片/套版式生成，不经 pptxgenjs）。

模板跟随哲学（增强阶段确立）：

- 内部产物 `template-audit.json`（尺寸/母版/layout/placeholder/字体/颜色摘要）、
  `template-frame-map.json`（输出页 → 模板页映射与 editTargets）、`deviation-log.json`
  （不可继承/需新增/降级记录），保存在临时目录随会话销毁，不作为用户交付文件；
  qa_summary 记录三个 created 标志与 deviation_count，deviation 进 warnings。
- 编辑边界：模板作为视觉来源时不混用内置主题；尽量编辑已有 placeholder/继承对象；
  不删除母版、页脚、页码、品牌 chrome。
- 模板大小上限 50MB（`template_analyzer.py:23`）。

### 4.4 html_to_pptx 模式（双路径导出）

`_handle_html`（`ppt_process_tool.py:233-331`）：需 `PPT_ENABLE_HTML_EXPORT`（默认
false，`ppt_config.py:32`）。`HtmlExporter.export`（Playwright）：

- **high_fidelity**：整页截图铺满 PPTX，视觉还原优先，作为可靠降级结果。
- **editable**：DOM/computedStyle 抽取 → SlideDeckSpec 原生重建（文本/shape/table
  原生对象），canvas/backdrop-filter 等复杂区域局部截图为 RasterLayer；统计
  editable_ratio 与 raster_layer_count。
- **both**：双产物（file_path + alternate_file_path），供人工审核。

QA：输出文件须存在且 ≥10KB（`:313`）；截图临时目录在 QA 通过后即删；
`screenshots` 返回 manifest 不含本地路径。

### 4.5 QA 质检闭环

`_apply_quality_validation`（`ppt_process_tool.py:536-613`，`PPTQualityValidator`）：
所有模式成功后统一检查——文件存在、页数正确、非空页、对象数量、文本越界/截断、
形状重叠、图片有效；strict 失败删除产物并返回"PPT 质量检查未通过，已阻止交付"。
pptxgenjs 路径另有渲染 QA（`renderer.py:104-115`）：qa.version=="1.0"、slide_count/
node_count 与 spec 一致；产物旁发布 `.layout.json` / `.qa-report.json` 副产物。

## 5. 图片资产链路（images）

场景：agent 自主调度 `analyze_data` → 整理结论 → `ppt_process`，把分析图表 PNG 作为
图片资产嵌入 PPT。设计原则（图片资产阶段确立）：**契约而非引导**（不加链式提示词，
只在入参契约声明"能吃什么"，何时调由 agent 自主判断）；**语义随图传递**（title+caption
必填，语义来源是刚读过 conclusion 的调用方 agent，不做 VL 图片理解）。

链路（`image_assets.py`）：

1. **租户根域解析** `resolve_tenant_root`（`:34-58`）：tool 执行上下文 tenant_id →
   saas `get_current_tenant_id()` → `_anonymous` 兜底；根域 =
   `storage/tenants/{tenant_id}`。
2. **校验** `validate_images`（`:68-110`）：>20 张整体打回；逐项 path/title/caption
   非空 → 根域包含检查（`normcase(realpath)` 前缀，`_within_root`，防穿越/跨租户）→
   扩展名 {.png,.jpg,.jpeg} → 文件存在 → 非空文件 → ≤20MB；通过者 realpath 绝对化；
   任何错误整体打回、逐条列出。
3. **planner 注入** `format_image_resources`（`planner.py:82-97`）：user prompt 末尾
   追加"可用图片资源"编号清单（《标题》——caption + 路径）；system prompt 硬性规则
   第 11 条：image 页的 image_path 必须原样取自清单路径，不得编造或修改。
4. **确定性回收** `reconcile_image_slides`：模型生成的页稿在渲染前统一按授权图片清单回收，
   空清单也执行。仅匹配完整路径或同名且唯一的授权素材，回写已校验的绝对路径和调用方图注。
   未匹配的图片页改为保留标题、要点和图注的文字页，其他版式清除图片路径字段。
   重复引用去重，遗漏图片补在最后一页总结前（无总结则放到末尾）。
5. **渲染**：
   - 主路径 `spec_builder._image`（`:502-521`）：PIL 读实际像素等比 contain 居中，
     白色 roundRect 承托 + 图注卡片。
   - python-pptx 兜底 `layouts/image.py::render_image`：标题 + add_picture 等比适配
     （高 4.4" 框、超宽按宽 9.6" 缩放）+ caption；文件缺失降级为文字页不中断。
6. **spec 模式堵漏** `normalize_spec_image_paths`（`:218-245`）：spec 内 image/raster
   节点路径做同样校验与绝对化，堵住绕过 `images` 的路径；错误含 slide[id] 与 basename，
   不泄全路径。
7. **反馈闭环**：成功 message 追加"编排图片 N 页"；reconcile warnings 并入结果。

## 6. 安全设计

| 面 | 机制 |
|----|------|
| images/spec 路径 | 租户根域 `normcase(realpath)` 包含检查（模式同 `analysis_artifacts.py`），LLM 可控路径不能直通任意文件读取 |
| 跨租户 | 根域含 tenant_id，穿越与跨租户引用同被拦截 |
| HTML 导出 | 内容与文件双重 ≤10MB；仅本地 .html/.htm；`_restrict_requests` 仅放行 data/blob/about 与同目录 file 请求；`PPT_ENABLE_HTML_EXPORT` 默认关 |
| 模板 | ≤50MB |
| 错误脱敏 | `_format_user_error` 按异常类型映射固定文案；安全类异常用消息白名单（命中原文，未命中通用语），该模式被其他工具参照（`_helpers.py:10`） |

## 7. 输出与交付约定

- 输出目录：`get_current_conversation_dir()`，ImportError 回落 `storage/ppt`。
- 结果 JSON：`success/file_path/slide_count/renderer`（"pptxgenjs" 或
  "python_pptx"）/`message`（"已生成PPT，共 N 页"）/可选 `warnings`/`qa_summary`；
  html both 额外 `alternate_file_path` + `alternate_qa_summary`。
- 交付规则不变：工具只返回 `file_path`，Agent 后续调用 `cp` 注册下载。

## 8. 主题体系

两套并存：`themes.py` 4 个 pptxgenjs 主题（midnight_gold 默认/teal_tech/indigo_clean/
crimson_warm，供主路径）；`theme.py` 的 python-pptx 主题体系
（`get_theme(theme_id, style)`，供兜底路径）。

## 9. 测试与质量基线

`tests/unit/tools/` 合计 117 个用例：test_ppt_tool(26) / test_ppt_spec(19) /
test_ppt_image_assets(16) / test_ppt_quality_validator(12) / test_ppt_template(11) /
test_ppt_input_normalizer(11) / test_ppt_html_export(11) /
test_ppt_html_editable_export(6) / test_ppt_renderer(5)。

## 10. 非目标（现行边界）

- 不承诺任意网页 100% 转原生可编辑 PPTX；不导出动画/转场。
- 不接入第三方商业 PPT API；不做 Google Slides 导入/导出。
- 图片资产不做 VL 图片理解、不做裁剪/美化；不改 planner 布局体系与模式路由逻辑。
- 不替换 `guizang-ppt-skill` 的 HTML 主流程（HTML PPT 生成与 ppt_process 是两条并行能力）。

<a id="ppt-service"></a>

## 11. PPT 共享服务设计（2026-12-01）

第 1–10 节记录原工具设计。本节以仓库源码为基线，定义下一版的共用能力与迁移边界。[开发计划](../../plans/plan-ppt-service.md)

### 11.1 当前能力分布

| 实际入口 | 当前调用链和能力 | 对设计的影响 |
|---|---|---|
| `ppt_process` | `execute → normalize → _detect_mode → _handle_* → QA`。主题和大纲走 planner，可接分析图；spec 直接渲染；模板走自动匹配；HTML 支持 editable、high_fidelity、both。 | 保留默认路由、回退、QA 和 `cp` 下载约定。 |
| `pptx-vi-gen`（目录 1.0.0，元数据 2.2.0） | `skill_execute → generate.py → generate_from_vi` 从模板或默认 VI 生成 14 种原生版式；`template_fill.py` 分析模板、填占位符或复制整页；`edit.py → edit_deck` 修改生成件。 | 版式引擎、字体、素材、校验与编辑器均是可复用的服务能力。 |
| API、读取和其他技能 | 现有 Word 有 FastAPI 路由，部分端点直接调用工具私有方法。当前没有同类 PPT 路由。另有文件读取器、知识库解析器、以 PPT 为输入的项目进度技能及支持发送 PPT 的消息技能。 | 本次聚焦制作、转换与修改。独立读取、索引、发送及 HTML 演示创作流程沿已有入口。 |

源码入口：[PPT 工具](../../../src/tools/ppt/ppt_process_tool.py) · [VI 技能](../../../src/skills/pptx-vi-gen-1.0.0/SKILL.md) · [版式与编辑协议](../../../src/skills/pptx-vi-gen-1.0.0/references/usage.md) · [Word API](../../../src/api/word.py)。

### 11.2 调用关系与部署

```mermaid
flowchart LR
    Old["原 pptx-vi-gen（对照）"] --> CLI["原技能脚本"]
    Skill["新流程 Skill"] --> Tool["ppt_process"]
    Agent["普通 Agent"] --> Tool
    Tool --> Service["src/services/ppt"]
    API["鉴权 PPT API"] --> Service
    Service --> General["通用规划、模板与 HTML 导出"]
    Service --> Brand["VI 原生版式、填充与编辑"]
    General --> QA["质检与产物"]
    Brand --> QA
```

首版采用进程内 Python 服务，API 与 Runner 共用同一包。调用方传入本次任务的工作目录、已授权素材和按需规划的模型依赖。Tool 负责旧参数适配、工具上下文和结果文案；API 负责请求身份、文件引用与下载；Service 持有操作契约、渲染选择与质检。Node 继续作为子进程。先迁出已有函数及资源，保留有调用者的旧导入路径作转发；Service 无须实例化 BaseTool、读取技能安装目录或经 HTTP 回调自己。

Phase 1 中，[PptService](../../../src/services/ppt/service.py) 已接管通用规划、资源处理、渲染与 QA。模型网关、用量回调和目录由入口传入。Node 包及构建产物继续使用 [renderer-node](../../../src/tools/ppt/renderer-node/) 下的既有目录和构建命令，Python 的依赖探测与 Node 启动共用同一路径。应用镜像提供 Node 和 Chromium，渲染器依赖及 dist 由工作区提供。

Phase 2 的 VI 实现在 [vi_engine](../../../src/services/ppt/vi_engine/) 中，沿用已有 14 种原生版式和字体度量。服务及旧技能共用源码发行包内已有的思源黑体、Noto Sans 和 OFL 许可证，加载与技能注册无关。服务的字体嵌入将字体封装为 EOT，并写入呈现文档的 OPC package 关系。对旧生成稿编辑时，新副本会转换历史透明度并保留嵌入字体。[Microsoft 的字体部件说明](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/ea097c57-5794-4624-b08e-017b47051b1d) · [EOT 文件格式](https://www.w3.org/submissions/EOT/)

### 11.3 操作与输入

服务入口为 `PptService.process(request, context)`。Tool 支持可选 `operation`，省略时沿第 2–3 节处理；显式操作按各自 schema 验证，优先于按扩展名猜测。HTTP 以 `POST /api/ppt/process` 接受同一操作语义，省略 `operation` 时默认 `generate`。按操作选定输入模型，避免要求编辑或分析请求提供旧的 `content`。

| operation | 输入 | 服务动作和输出 |
|---|---|---|
| `generate`（旧调用默认） | 原有 instruction/content/content_type/file_paths/images/export_mode 等 | 无模板主题、大纲进入 §11.4 的制作流程；模板自动套版、spec 与 HTML 继续按原语义执行。HTML both 返回两份有角色标记的产物。 |
| `generate_vi` | `slides`（沿用 role 和对应槽位）、可选 `template`、brand/accent、preview、embed_fonts | 提取或选用默认 VI，按 role 排版，生成原生 PPTX；按需返回分页预览、字体处理与 VI 摘要。结构化页直接渲染。 |
| `analyze_template` | `template`，Tool 可加 `analysis_cursor` | 返回版式、来源页和可填对象。Tool 大模板按目录、页或版式索引读取，Service 返回完整分析。 |
| `fill_template` | `template`、现有 template_fill 的 `deck_spec`、keep_template_slides | 按模板分析结果填指定占位符，或复制指定页并替换内容。 |
| `edit` | `source`、沿用 edit_spec 的 `ops` 和可选 palette | 对已生成的 VI 文稿依次应用改字、设文本、加页、换页、删页、移页、换色。页码从 1 开始，返回新文件及逐项结果。 |

Tool 的模板分析单次响应最多 16,000 字符。常规模板一调用返回完整 JSON，超过上限返回目录。可传 `analysis_cursor="slides:7"` 或 `"layouts:1"` 读取零基索引对应的完整条目，超限条目沿响应的 `next_cursor` 逐段读取。Tool 复用 Runner 已有的完整内容标记，避免通用截断拆坏此 JSON。

三种结构化输入分开校验：通用 SlideDeckSpec 描述节点和坐标，VI slides 描述内容角色，模板 deck_spec 引用模板自身对象。它们各有既有渲染器，保留原表示可避免丢失母版关系或把文字栅格化。已有 VI 成品可直接作为编辑源，兼容性不依赖新加的标识。

### 11.4 无模板制作与按模板制作

**无模板是普通 Agent 的默认制作场景。** 现有通用 planner 已有主题目录、布局和槽位约束，VI 引擎也能在模板为空时调用 default_vi，从空白 16:9 画布生成原生可编辑页。这证明无客户模板可以生成 PPTX。成品能否比旧 Tool 更好看，要用相同材料比较。既有调研记录过空图表、默认占位文案和遮挡，可作为回归样本。[历史产物分析](../../research/ppt-generation-quality-research.md)

| 环节 | Service 如何从零制作 |
|---|---|
| 写页稿 | 沿用 planner，根据受众、目的和给定材料写出每页要回答的问题、结论和依据。仅有主题时生成方法、步骤或决策要点；企业业绩、客户案例及具体指标须有来源。短简报直接入题，长稿按叙事需要加目录或章节。 |
| 选择视觉表达 | 两个选项用左右对照；有时间序列和数值用原生趋势图；读者需查精确值时用表格；里程碑用时间轴。缺数据时改用有依据的定性内容。没有图片时，用文字层级、对照和可编辑形状构图；有图时依据清单和图注匹配。 |
| 排整套稿 | 主题/大纲沿用通用 Node 引擎的主题、Frame 和原生图表。一份稿固定字体、底色、强调色及图表色板；同类指标始终同色，每页突出一个结论。封面、证据页、行动页按内容形成节奏。时间轴以完整事件为单位按原序分页，过长的事件用有序要点页及续页展开。普通要点优先在原文本框内换行，超长内容移至续页，保留数字与对应结论。长表续页，保留标题、单位和证据。显式 VI 页稿直接走 VI 引擎。 |
| 检查成品 | 渲染前检查必填槽位、占位文案和容量，可确定修正的页先换版或拆页。渲染后复用 PPTQualityValidator 查空页、越界、遮挡并报告页码。质量对比从最终 PPTX 用 LibreOffice 导出逐页图，先看整套缩略图，再看原尺寸文字和图表；测试过程单独保存图片，现行预览检查会清理临时目录。 |

例如，同样输入“渠道毛利复盘”，仅有题目时制作“如何定位毛利变化”的分析方法稿；提供各渠道收入、成本与期间数据后，才能生成含真实差异和行动建议的经营汇报。两种输入都可直接调用 ppt_process，无需启用 Skill。

**客户模板作为可选输入。**

以“用公司模板做季度汇报”为例，Skill 从业务材料提炼受众、逐页结论和证据，将经营指标写入 stats，把阶段进展写入 timeline。需要品牌风格时，一次调用 `generate_vi` 即完成提取品牌色和 Logo、匹配字体、选择对应原生版式、排版、质检和可选预览。要求保留客户原页时，先 `analyze_template`，再引用选定对象 `fill_template`。已有文件只改一处文字时直接 `edit`。普通 Agent 也可调用同一套操作。

例如，Skill 已提炼出一页结论后，可直接发出以下 Tool 请求（模板可选）。

```json
{"operation":"generate_vi","output_name":"季度回款","slides":[{"role":"stats","title":"一季度回款达成预算","lead":"财务已核对到账金额","stats":[{"num":"102%","label":"回款达成率","desc":"实际到账 510 万元，预算 500 万元"}]}],"preview":true}
```

工具内置上述可重复的排版流程，实现在 Service。字号层级、对齐、图片适配、字体替换和既有溢出处理沿用对应引擎；业务叙事、素材选择、是否按用户反馈改页留在 Skill。规划将原始观测与推导分开，按可用基期计算相邻比较次数，并逐页核对标题、导语和总结。长材料随事项保留责任人、汇报对象、期限和证据。拆分时开括号随下段，句读和闭括号随前段。通用主题/大纲才触发相应规划，显式 VI 页稿无需再让模型重写。VI 的现有 PNG 是根据内容另绘的近似预览，返回结果标明预览来源；实际 PPTX 的文字可编辑性和版面质量另用成品验证。

### 11.5 文件、结果与失败语义

- HTTP 的模板、源文档和图片均以文件 ID 引用。入口使用已登录主体核对现有文件访问权，将文件物化至请求目录；VI 页、编辑新增页、底层 spec 等嵌套图片同样解析。内联 HTML 保留资源访问限制。默认生成沿用图片根目录和旧 file_paths 读取行为。显式 VI、填充和编辑按调用方的授权工作区与输出目录解析模板、原稿及嵌套图片。Runner 将当前执行已登记的附件工作区注入 ppt_process，同一执行的上传附件和会话检出文件可直接传入。Tool 仍可通过 cp 准备输入，HTTP 入口按文件权属解析 file ID。
- API 每次写入独立目录，输出名只影响下载名。Tool 的传统生成沿用会话产物目录。显式 VI、填充和编辑使用会话目录下独立的请求子目录，编辑始终生成新副本。现有编辑器可能部分成功，保留 applied 和逐项警告，响应明确标记 partial；未匹配文本须报告零命中。失败不能被表述为全部完成。
- 服务返回产物角色、内部路径、页数、渲染器、QA 与 warnings，分析操作仅返回结构。Tool 投影为原有 file_path、alternate_file_path 等字段，由 Agent 用 cp 登记。API 仅将通过 QA 的产物登记到 `file_assets`，同一请求的 PPTX 和预览共用一个登记事务。响应提供 `artifacts[]` 的 `file_id`、`download_url`、`role`、文件名、大小和 MIME 类型。登记失败返回 503，并清理本次临时和未交付文件。现有严格 QA 拒交条件继续用于对应模式；VI 按原生版式验证，预期的品牌装饰叠放不能直接判作失败。
- HTTP 入参错误或 QA 拒交返回 422，未登录返回 401，无权访问的文件返回 404，依赖不可用返回 503。错误含可公开的错误码和提示。能力依赖按操作加载，HTML 开关只约束 HTML 转换，公开响应过滤路径和原始异常。
- Tool 从工具执行上下文绑定网关；PPT 规划器通过入口注入的回调分别记录首次与重试的用量。API 的结构化、分析、编辑和 HTML 操作直接执行。主题、大纲和自动套版复用默认模型网关及租户余额准入，从实际供应商调用边界记录模型、供应商与用量，并按发起人的用户和租户写入现有会话账务。用量缺失或登记失败时停止交付。模型调用前使用原模板分析校验自动套版模板，只运行一次分析。主题/大纲文本附件严格支持 UTF-8、GB18030（包含 GBK 与 GB2312）以及带 BOM 的 UTF-16/32。HTTP 对空白或无法无损解码的文本以及无效模板返回 422。CPU/阻塞渲染移出 API 事件循环，沿用渲染超时。首版复用当前执行环境，按计划用代表性输入测量是否达到重工具接入条件。


HTTP 请求携带登录 Bearer，项目允许的平台管理员仍须指定有效租户。模板、源稿和素材引用使用对应请求字段（`template`、`source`、`file_paths[]`、`images[].path`、VI 页 `image`/`images[].src`、编辑新增或替换页的同名字段、SlideDeckSpec 图片或栅格节点的 `path`），值均为实际所有者可读的 `file_id`。相同租户内也要求相同用户所有者。通用 SlideDeckSpec 的 `content` 可传 JSON 字符串或对象，素材在节点内引用。需要随后的编辑可直接用已交付主稿的 `file_id`。

下载通过 `GET /api/ppt/artifacts/{file_id}/download`，携带同一所有者的 Bearer。浏览器原生下载可先用 Bearer 请求 `POST /api/ppt/artifacts/{file_id}/download_ticket`，然后向下载链接传 `ticket`。票据按既有机制绑定文件路径、租户、用户和角色，有效期五分钟，下载时再次检查登记所有者。成品保存在租户私有导出子目录，不进入通用文件下载和分享索引。

### 11.6 新旧 Skill 并行验证

现有 pptx-vi-gen 继续以原名、原脚本和资源运行，作为独立对照。独立流程 Skill [ppt-deck-workflow](../../../src/skills/ppt-deck-workflow-1.0.0/SKILL.md) 声明 `requires_tools: [ppt_process, cp]`，内容仅含操作流程、选版依据和参数示例。主智能体与已有员工的启用配置沿用原配置。流程 Skill 声明 `metadata.opt_in: true`，运行时须在当前 Agent 白名单中明确列名，目录选择器继续展示。测试员工使用各自的技能白名单。服务在自身目录复用必要实现并携带资源许可，对照期冻结原技能实现。为测试数字员工分别启用指定技能，防止同一提示误选另一个入口。

Tool 和 API 可直接接入 Service，接入进度独立于技能对比。对比同时观察旧 Tool 与新 Tool 的无模板质量，以及新旧 Skill 的端到端表现。后续是否替换旧技能由用户依据成品另行决定。[对比方法与验收](../../plans/plan-ppt-service.md)
