# Word 服务层抽取与独立评测调研

调研日期 2026-11-30，源码基线为 `origin/master` 上的 `f6e7f2ffb`。

DOCX 样版复刻的现行接入方案见设计第 12 节。原技能继续独立运行，Word Service 支撑 `word_process`，待替代验收后再决定入口切换。 [现行设计](../tools/word/word_tool_design.md#12-docx-样版复刻服务)

建议将通用 Word 操作逐步抽到进程内 Python 包 `src/services/word/`，让 `word_process` 成为 Agent 的统一 Word 工具。先用原样版分析、定位回填和结果校验验证服务边界。候选服务通过独立评测后，再让现有工具、技能和 HTTP API 按各自契约调用它。合同定价、知识库取数和分轮问答继续由各自的业务流程负责。

## 现有能力与重复实现

`word_process` 已把处理逻辑拆成读取、转换、修改、格式设置、占位符和对比等模块。这些模块留在 `src/tools/word/`，工具入口负责解析附件、确定性或 LLM 路由、编排步骤和组装结果。其中 `WordFileHandler` 还负责 Redis 文件引用解析和会话目录输出。REST 入口直接导入工具目录中的实现，写操作还实例化工具登记下载。原设计描述的是工具内分层，可以作为后续设计的更新起点。 [Word 工具设计](../tools/word/word_tool_design.md) · [工具入口](../../src/tools/word/word_process_tool.py) · [文件操作](../../src/tools/word/word_lib.py) · [HTTP API](../../src/api/word.py)

| 用户意图 | 现有入口和语义 | 共用后的边界 |
| --- | --- | --- |
| 按某份 Word 的样式生成新稿 | `md_to_word` 以 Markdown 为正文，Pandoc 使用 `.docx` 作为样式参考。 | 接收正文与可选样式参考，生成新的正文和表格结构。 |
| 填写制式占位符模板 | `scan_placeholders` / `fill_template` 识别显式占位符，按变量和表格行循环标记回填。 | 保留占位符语法、行循环、未匹配字段和剩余占位符报告。 |
| 保留历史样版的版式，替换实际内容 | `doc-layout-clone` 先提取结构及锚点，再根据分析结果对原样版副本定位回填，可增减动态清单行。PDF 样版先转换成可编辑 Word。 | 独立的样版检查和回填能力。调用方显式区分样版、事实来源与已经确认的值。 |

[Markdown 转 Word](../../src/tools/word/md_to_word.py) · [占位符模板管理](../../src/tools/word/template_manager.py) · [样版技能](../../src/skills/doc-layout-clone-1.0.0/SKILL.md)

`doc-layout-clone` 的 `prep.py` 扫描和选定样版，必要时转换 PDF，并输出结构、段落与表格锚点、表结构和分析缓存命中信息。模型在缓存未命中时生成 `analysis.json`。技能接着从已授权资料取数，必要时收集答案。最后 `fill_doc.py` 按定位规则写入副本，给出命中、缺失、残留、来源及版式检查结果。当前技能提示在 `skill_execute` 启动时触发。迁移后的纯工具入口需要继续在用户可见的执行路径上提供等待提示。 [样版准备脚本](../../src/skills/doc-layout-clone-1.0.0/scripts/prep.py) · [回填脚本](../../src/skills/doc-layout-clone-1.0.0/scripts/fill_doc.py) · [分析与答案格式](../../src/skills/doc-layout-clone-1.0.0/references/analysis_schema.md) · [等待提示机制](../system/agent-application-architecture-design.md#64-用户可见中间消息verbose)

| 下游 | 适合复用的能力 | 业务侧职责 |
| --- | --- | --- |
| `contract-generator` | 样版转储、锚点定位、跨 Run 文本替换、样板行克隆。脚本中可见与 `doc-layout-clone` 相近的实现。 | 授权合同模板来源、固定条款、价格来源与合同计算。 |
| 投标生成及评估技能 | 页眉页脚、页码域、表格样式、按文档块或章节填充等有明确复用需求时再抽取。 | 资格审核、评估结论、报价清单、投标章节和交付件。 |
| `quote-price-comparison` | 报告生成与指定 Word 单元格标注。 | 报价抽取、匹配、对比、价格判断以及 Excel/PDF 标注分流。 |
| `supplier-qualification-review` | 已调用 `word_process` 把 Markdown 正文生成 Word，可随工具适配获得服务能力。 | 报告内容、审查依据和两份交付件的结构。 |

[合同回填](../../src/skills/contract-generator-1.0.0/scripts/fill_contract.py) · [投标文档渲染](../../src/skills/bid-doc-generator-1.0.0/scripts/render_docs.py) · [评估报告模板映射](../../src/skills/bid-opportunity-evaluator-1.0.0/scripts/fill_template.py) · [比价原件标注](../../src/skills/quote-price-comparison-1.0.0/scripts/mark_sources.py) · [供应商审查技能](../../src/skills/supplier-qualification-review-1.1.0/SKILL.md)

## 建议的服务边界

```mermaid
flowchart LR
    Agent["Agent"] --> Tool["word_process"]
    Skill["业务技能"] --> Adapter["技能脚本适配"]
    API["Word REST API"] --> Service["Word Python 服务"]
    Tool --> Service
    Adapter --> Service
    Tool --> Delivery["会话文件交付"]
    API --> Delivery
    Adapter --> Delivery
```

- **Word 服务**提供同步文档函数。输入是调用方已确认权限的本地文件、明确的操作或值，以及输出位置。返回结构化结果、诊断和可交付文件。服务可以直接在测试进程、Runner 或技能子进程中导入，依赖限定在文档引擎和显式传入的本地资源。包导入无需启动 Agent、模型、Redis、数据库或网络服务。沿用仓库的平台服务放置约定。 [系统架构规范](../../.claude/rules/architecture.md#模块放置约定2026-09-21-定版)
- **首个候选实现**可从样版结构提取、按有类型的定位计划回填、动态清单行和独立验收报告入手。先复用可测试的现有实现，避免同时替换文档库和文件结构。已有读取、Markdown 转换、占位符填充等能力按模块纳入评测，按最后调用方完成迁移的节奏收敛。先保留跨 Run 替换和定位回填各自语义，覆盖混合样式、超链接、域或图片后再决定共用哪些内部函数。
- **定位计划与事实分离**。计划记录样版及转换结果的身份、定位规则、动态行定义，值来自当前任务已确认数据。现有 `analysis.json` 同时含提问、依赖和表达式，可以由技能适配器转换成服务入参。业务定价和派生值计算留在上层，候选服务接收算好的值。已有表达式、旧字段名和条件默认值纳入 CLI 兼容测试，避免原格式隐式改变。服务可校验是否缺字段、是否命中、是否有样例残留，事实来源的真实性由业务调用方确认。
- **统一工具与调用适配**。保留 `word_process` 的名称、旧输入和返回契约。样式参考、占位符回填、原样版回填需明确分派，尤其是用户同时给样版与参考资料时。资料不足时返回可用于询问的缺项，由 Agent 或技能使用现有问答流程。样版转换和生成耗时应在执行前沿现有反馈机制提示。技能可保留脚本入口及 JSON 报告，并从其临时 cwd 导入服务。REST 适配器沿现有文件服务完成下载登记，补测现行入口的实际返回。 [工具入参和路由](../../src/tools/word/word_process_tool.py) · [技能执行环境](../../src/core/skill_executor.py) · [文件下载登记](../../src/services/files/download_registry.py)
- **文件与缓存归属**。文件 ID 解析、授权、会话目录、上传和 `cp` 交付留在适配器，处理函数写入指定输出。首轮评测可用调用方的工作目录，无需新增共享缓存。以后若复用样版分析，按租户作用域、模板内容、页范围与转换参数、分析格式版本识别缓存。现行 PDF 转换标记只比较源文件 hash，分析缓存名也只依赖源样版 hash。选页或转换版本变化时，缓存与定位计划必须和本次工作样版匹配。 [PDF 转换](../../src/skills/doc-layout-clone-1.0.0/scripts/pdf_to_docx.py#L142) · [样版分析缓存](../../src/skills/doc-layout-clone-1.0.0/scripts/prep.py) · [会话文件解析](../../src/services/files/session_file_checkout.py)

进程内服务可以先验证文件处理质量。异步适配器按项目规范隔离阻塞工作。批量和高页数 PDF 转换单独测耗时、CPU、峰值内存与超时回收，再按仓库现有重工具标准判断执行位置。已有技能超时事故记录将其根因归为执行环境间歇性卡死，抽取后的耗时需要重新测量。 [后端规范](../../.claude/rules/backend_dev.md#L58) · [工具接入规范](../../.claude/rules/architecture.md#L84) · [既有超时排查](../deploy/liaoyi/错误日志排查_20261124.md#L58)

## 独立评测方案

用容器直接导入候选服务，固定脱敏或合成的 DOCX/PDF 样版、人工标注的定位计划、答案及期望结果。使用同一组输入分别运行现有实现和候选服务，分别和人工期望核对。保留一组未用于实现调试的样版。服务测试与 Agent 的路由、资料检索、模型生成定位计划、渠道交付测试分开执行，使错误可定位到具体层。

| 评测项 | 样本和判定 |
| --- | --- |
| 既有 Word 能力 | 读取、分析、转 Markdown、Markdown 转 Word、修改、格式化、对比和占位符任务，核对内容顺序、表格、变量命中及现有支持范围内的结果。参考样式生成、占位符模板、原样版回填各有独立用例。 |
| 回填正确性 | 覆盖同名多处、多个定位、正文与页眉页脚、合并单元格、动态表 0/1/多行、跨 Run、中英文、零值和 `False`。要求每个预期字段写到目标位置，未授权的位置不变化，源文件 hash 一致。缺失必填、过期定位计划、未命中、带有预埋样例事实的产物须返回可诊断结果，不能被当成可交付成品。 |
| DOCX 版式保真 | 独立读取 OOXML，比较节、分页、表格网格及合并、列宽、段落及 Run 样式、页眉页脚、图片关系、编号和域。用长短内容区分自然换行与非预期版式变化。涉及多节、复杂表格和页眉页脚的样本在固定字体和渲染器下核对页面，可交付前用目标 Word/WPS 抽查。 |
| PDF 转换 | 文本型 PDF、指定页、表格/图片、扫描件或低覆盖率分别建样本。核对选页、关键字段可编辑、转换质量和降级状态。文本流降级与版式复刻分别记录，扫描件明确是否需要 OCR 或 Word 原件。 |
| 文件边界与可重复性 | 同名文件并行任务、输出失败/重试、跨作用域缓存、损坏或不支持的文件。验证未完成产物不会被声明为可交付，输出不会污染另一任务。断网执行仍可完成固定本地输入的处理。 |
| 性能 | 在同一镜像和字体环境中记录检查、转换、回填的冷/热耗时、输出规模与峰值 RSS。按页数、动态行规模和并发比较新旧实现。用基线先定发布阈值，单独判定 PDF 的资源预算。 |

准入以固定样本的目标字段、允许变更范围和交付状态为准，关键样本全部达到期望再切入口。报告可保留现有结构指纹作为快速信号，独立验收仍要检查当前指纹看不到的细节。额外的 Agent 验收覆盖意图分派、资料不全时发起问答、等待提示、`cp` 下载卡片及老用法。技能兼容验收覆盖临时目录、脚本参数、缓存续跑和报告，REST 验收覆盖鉴权后的文件处理与下载返回。

## 当前实现的实测基线

测试在本地 WSL2 Docker 环境，以 `f6e7f2ffb` 的独立工作区挂载到 `/app`。复现命令在仓库根运行。

```bash
docker compose -f docker-compose.dev-tools.yml run --rm -T python \
  tests/unit/tools/test_word_tool.py tests/unit/tools/test_word_template_reference.py \
  tests/unit/tools/test_word_process_tool_tenant.py tests/unit/tools/test_word_process_resolve_file.py \
  tests/unit/tools/test_word_fill_template.py tests/unit/tools/test_md_to_word_inliner.py \
  tests/unit/test_doc_layout_clone.py tests/unit/test_contract_generator.py \
  tests/unit/test_bid_doc_generator.py -p no:cacheprovider -q -rs

docker compose -f docker-compose.dev-tools.yml run --rm -T python \
  tests/unit/test_bid_opportunity_evaluator.py tests/unit/test_quote_price_comparison.py \
  -p no:cacheprovider -q -rs
```

- Word 工具六个测试文件、`test_doc_layout_clone.py`、`test_contract_generator.py` 和 `test_bid_doc_generator.py` 合计 **214 通过，1 跳过**。现有镜像缺少 `pdf2docx`，跳过的是可编辑 PDF 转换用例。工具用例中含替身，结果用于迁移回归基线。
- 用临时依赖卷补装 `pdf2docx 0.5.8` 后，单独运行 PDF 用例，`prep.py` 退出码为 0，但标准输出含 `fitz` 弃用警告，导致整段 JSON 解析失败。另用两页合成 PDF 验证文本流降级：同一工作目录从 `--pages 1` 改为 `--pages 2`，仍返回只含第 1 页的缓存文件，报告覆盖率为 0.833。这说明平均文本覆盖率还需要搭配指定页和关键字段断言。可编辑转换的版式保真仍待评测。 [PDF 现有用例](../../tests/unit/test_doc_layout_clone.py#L625) · [转换复用判断](../../src/skills/doc-layout-clone-1.0.0/scripts/pdf_to_docx.py#L156)
- 投标可行性评估及报价比价两个测试文件合计 **11 通过，1 失败**。失败用例已生成报告，业务结论实际为 `CAUTION`，断言期待 `GO`。单列此现状，Word 输出质量要由独立样本评估。 [评估技能测试](../../tests/unit/test_bid_opportunity_evaluator.py#L156)
- 用含正文和表格的 Word 样版运行真实 Pandoc 参考文档转换，只生成给定的新 Markdown 正文，样版的正文表格未带入。用同一份样版修改正文 Run 的加粗与表格列宽，现有 `compare_layout` 仍返回 `identical=true`。这两点分别验证样式参考和原样版复刻的语义差别，以及现有结构指纹覆盖范围。 [样式参考转换](../../src/tools/word/md_to_word.py) · [结构指纹定义](../../src/skills/doc-layout-clone-1.0.0/scripts/dump_template.py#L42)
- 直接调用 `/api/word/fill-template` 的 handler，用真实样版回填占位符，只把会话输出目录替换成临时目录。文件保存且回读内容正确，handler 在调用 `WordProcessTool._register_download` 时返回 `success=false`，该方法已不在工具类上。此结果覆盖 handler，HTTP 鉴权和前端调用另行验证。 [REST 回填](../../src/api/word.py#L246) · [实际使用的下载登记](../../src/tools/file/cp_tool.py#L460)

## 实施顺序建议

1. 用现有 Word 工具设计补齐服务边界，选定首批样本与预期。抽出样版检查、回填和验收的最小候选服务，阶段内保持生产调用路径。
2. 单独评测候选服务并记录与旧实现的差异。先确认原样版 DOCX 能力，PDF 以可编辑性及版式单独验收。结果不满足约定时，先修服务或收缩其承诺范围。
3. 通过后，把同一组服务函数接到 `word_process` 和 `doc-layout-clone` 的兼容适配器，验证普通按样版任务可从统一工具完成。随后按受影响范围接 REST，迁移其他现有操作及技能可共享的组件。每个入口切换后按已有真实调用流程回归，确认无旧调用方后清理重复逻辑。
