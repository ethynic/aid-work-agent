# Word DOCX 样版复刻服务开发计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
| --- | --- | --- | --- |
| Phase 1 | 独立 DOCX 服务与内容、版式评测 | ✅ 完成（2026-11-30） | 内容 16、版式 7、旧 DOCX 18 通过，独立渲染与源码审查通过 |
| Phase 2 | 为 word_process 增加 DOCX 样版能力 | ✅ 完成（2026-11-30） | 保留工具入口；原技能曾接入，按 Phase 3 调整 |
| Phase 3 | 恢复独立技能，验证 Word 工具能力 | ✅ 完成（2026-11-30） | 原技能逐字节恢复；合成和报价样本双链路验证通过 |
| 替代验收 | 用代表性实际 DOCX 和对话验证工具工作流 | 📋 待开发 | 通过后再决定入口切换，PDF 单独评测 |
| PDF 评测 | 现有 PDF 样版路径独立评测 | ✅ 完成（2026-11-30） | 文本可部分使用，版式复刻未通过 |

## 范围和验证环境

首批实现 DOCX 样版复刻的结构检查、定位、动态清单和结果校验。按 [Word 工具设计第 12 节](../tools/word/word_tool_design.md#12-docx-样版复刻服务) 执行，其他 Word 功能按现有契约回归。

开发与验证在 `codex/word-docx-service` 独立工作区进行。使用 WSL2 Ubuntu-22.04 Docker Linux 引擎，`docker-compose.dev-tools.yml` 将所选工作区挂载到 `/app`，测试隔离网络和业务数据库。 [开发环境手册](../guides/development/local-dev-environments.md)

## Phase 1 独立服务和评测

1. 在 `src/services/word/` 提供结构检查与确定性回填。计划错误、关键字段缺失或输出验收失败时给出诊断。
2. 内容正确性与版式保真分别评测。覆盖正文、表格、页眉页脚、重复定位、跨 Run、0/False、0/1/多行、样例残留、样版绑定、失败无输出与源文件不变。对独立 OOXML 断言加入改动加粗和列宽的对照，固定渲染器核对复杂样本。
3. 验证 import 边界和既有 DOCX 技能基线。开发自测、独立验证和源码审查通过后标记完成，再进入 Phase 2。

独立验证使用 `tests/unit/services/test_word_docx_service.py::TestContent`、`::TestLayout` 和 `tests/unit/test_doc_layout_clone.py -k 'not pdf_template_conversion'`，均以容器 `-p no:cacheprovider -q` 执行。编译及离线导入通过。独立合成样本覆盖 0、1、2 行、标签后制表符、跨槽停止位置和多行内容。LibreOffice 对照保留页数、固定锚点和图片位置。修改加粗、列宽与页面位置的负向对照可检出差异。复测验证多行和标签旧值残留两个发现已修复。评测范围为 OOXML 和 LibreOffice 渲染。

## Phase 2 工具接入及历史验证

1. 为 `word_process` 增加显式 DOCX 样版操作和等待文案，兼容既有入参、返回和 `cp` 交付，验证实际工具入口和文件授权。
2. 回归典型旧 Word 入口和原 DOCX 技能。初版曾让技能脚本导入服务并兼容旧计划，这部分在 Phase 3 撤回。

独立回归在 WSL2 容器运行 `tests/unit/tools/test_word_process_layout.py tests/unit/test_doc_layout_clone.py tests/unit/services/test_word_docx_service.py -k 'not pdf_template_conversion' -p no:cacheprovider -q`，50 项通过、1 项 PDF 单列。六份现有 Word 工具测试与 `test_skill_executor_path.py`、`test_tenant_storage_paths.py` 合计 251 项通过，使用手册中的本地占位模型配置。服务、工具和技能脚本均通过编译。独立 DOCX 样本验证两入口的正文 OOXML 一致，技能子进程临时目录、旧计划、stdin 和缓存可用，局部命中后公式覆盖保留原顺序，实际失配给出诊断且无成品。真实 Agent 执行引擎与测试模型验证等待先于执行且每轮一次。文件授权拒绝跨租户引用。`cp` 实际复制并通过模拟登记回读。评测覆盖容器与 LibreOffice，渠道、真实模型、Word/WPS 界面和线上发布另计。

## Phase 3 独立技能与工具对照

1. 将产品技能和它的原回归测试恢复为接入前版本，保留等待提示、报告、CLI 和缓存。核对与原文件逐字节一致。
2. 用同一 DOCX 样版分别以原技能 CLI 和 `word_process` 的 `inspect → fill → cp` 执行代表性回填，对照各级锚点、已确认字段、动态表与合计、保留内容和样版原件。验证工具提交未命中的样例时返回诊断且不交付。
3. 将已验证的更改同步到 DOCX 服务分支和 Markdown 渲染分支，复验工具和原技能。

实物对照使用仓库投标回归样本 `tests/fixtures/bid_doc_lxy/repro/docx/02-报价一览表.docx`。用同一测试资料分别走原技能 CLI 和 `word_process` 的检查、回填与 `cp`，下载登记使用隔离替身。两份成品的 40 段正文和全表单元格一致，表头及合计行保留，11 条原明细替换为 2 条验收明细，两列合计分别为 130 和 143。核对了非目标正文、原件字节、列宽和节设置。Microsoft Word 16 正常打开两份成品，均为 4 页、4 行 × 12 列，合计在 Word 中可读。该验证覆盖已给定字段和值的 DOCX 工具链。

独立 Docker 回归通过 45 项服务、工具和原技能用例，以及 251 项 Word、技能执行和存储回归。合成对照覆盖跨 Run 字段、页眉、两条动态明细、公式合计和格式，定位失配时未留下成品。原技能脚本和原测试与接入前逐字节一致，保留等待提示。PDF 用例单列，标准测试镜像缺 `pdf2docx` 时跳过。

## PDF 独立评测

使用合成样本评估现有 `pdf2docx` 主转换与 PyMuPDF 文本降级。验证文本型和图像型 PDF、指定页、重复提交不同页范围、输出 JSON、生成物可编辑性及版式。记录依赖版本、覆盖率和实际变化。DOCX 按自身准入条件接入。

评测基线 `d3dc687fd`，使用 WSL2 Docker 中临时依赖卷运行，`pdf2docx 0.5.8`、`PyMuPDF 1.28.2`、`python-docx 1.2.0`、`opencv-python-headless 5.1.0.95`。分别使用两页文本和表格 PDF、同页栅格化的扫描件及强制转换器失败的文本降级样本。

| 验证项 | 结果 |
| --- | --- |
| 文本 PDF 全新输出，指定第 2 页 | 文本覆盖率 1.0。输出只含第 2 页，Word 中 2×2 表格可编辑。LibreOffice 重渲染保留 6 条矢量路径及 18 pt 标题，标题基线下移约 5.4 pt。 |
| 重复转换，同一输出路径由第 1 页切到第 2 页 | 转换器命中缓存，文档仍为第 1 页。覆盖率 0.667，报告无警告。 |
| 扫描件 | 文档保留一张图，正文可编辑文字为零，覆盖率无值。有提示建议提供 Word 原件或先 OCR。 |
| 强制文本流降级，指定第 2 页 | 文本覆盖率 1.0，输出为第 2 页。可编辑文字保留，表格结构丢失。报告明确说明降级。 |
| 现有 `prep.py` CLI 转换用例 | `tests/unit/test_doc_layout_clone.py -k test_pdf_template_conversion` 显式补依赖后失败。命令返回成功，标准输出含 `fitz` 警告，整段 JSON 解析失败。 |

结论为 PDF 版式复刻尚不具备接入条件。重新评测至少覆盖缓存按选页和转换参数隔离、机器可读输出和扫描件可编辑性。
