# Word 基础设施独立评审

评审对象为 Word Service、`word_process`、`/api/word` 和现用、候选复刻技能的调用边界。评审基于功能分支 `317bcad61`，开发前同步到 `009aebca`。过程与状态登记在[开发计划](../plans/plan-word-docx-service.md)。

## 2026-12-12 上线前复审

本轮以 `0212b7aa0` 为基线，验证现用复刻技能、使用 Word 的业务技能与工具并存。按用户要求，在已有功能分支上处理，推送和合并须另行批准。

| 实际入口与触发条件 | 基线表现 | 验收要求 |
| --- | --- | --- |
| `inspect` 后将 `coord: P000` 和原文用于字面量定位，签约方和见证方名称相同 | 两段名称被同时改写 | 仅替换签约方，拒绝未知或矛盾坐标 |
| `fill` 仅含缺值的可选字段，或仅有零次命中断言 | 工具交付原样例，或把零次匹配算作已填 | 提示无写入并允许重试，保留零行明细、0、false 和服务层检查模式 |
| 工具或 REST 请求查找原文，原文缺失，或传入空批次 | 成品没有目标修改，仍返回成功 | 有效操作如实计数，失败时返回诊断并保留原件 |
| 原生 Markdown 生成的链接独占段落，随后设置字体；或整段替换混排链接 | 前者整段内容消失，后者留下原链接文字 | 字体修改保留可点击链接，整段替换准确移除旧文字并保留内嵌图片 |
| `set_page_size` 指定 Letter 或切换方向 | 声明支持的 Letter 被拒，部分文档页面方向与宽高不符 | 保存重开后尺寸和方向均符合请求 |
| 正文、表格含 `C:\new\notes.docx` 等路径 | 路径中的反斜杠被当作换行 | 明确的盘符路径与 UNC 保留，兼容已有转义换行和代码 |
| `diff` 对比第一段 | 人读报告显示第 0 段 | 文本、Markdown 和长报告附录从第 1 段开始，结构化索引沿用 0 基 |

### 修复与复测范围

- 坐标从本次样版的区域索引取值，限制字面量、正则、标签和整段整格替换。坐标冲突直接返回诊断。回填允许零次匹配断言，只有实际命中的字段才计数。工具拒绝没有写入目标的计划，服务保留纯检查用法。
- 普通修改未找到原文时，整批不发布，可用原件重试。格式化跳过不存在的可选作用域，只计入有效操作。链接文字和普通文字按文档顺序处理，整段替换复用服务的文本节点编辑逻辑。纸张方向写入节属性。
- 第一轮独立测试在真实工具入口发现两个遗漏。方括号目录下的路径丢失分隔符。文件名后紧跟转义换行的说明文字也可能被当成同一路径，例如 `C:\work\config.ini\nRead this.`。后者在仅换回基线解析器时恢复。

### 与现用技能并存

现用 `doc-layout-clone` 仍按自身流程执行。与接入前的 `80f3bafd0^` 对比，原技能目录没有差异。问卷、资料来源和金额计算均由上层流程负责。

同一份服务合同分别用原技能的 `prep.py → fill_doc.py` 和工具的 `inspect → fill` 生成成品。将 3 行明细分别缩为 2 行和扩为 5 行，回读确认双方的签约方、日期、明细文本、行数、合计数值一致，原件字节未变。工具按调用方提供的字符串保留两位小数，技能公式将整数显示为无小数。此项测试使用合成数据，没有通过外部渠道发消息。

### Microsoft Word 和无 Pandoc 环境

在无网络、无 Pandoc、包含 `pdf2docx` 的本地镜像 `aid-agent-api:word-no-pandoc-phase3-20261130` 中只读挂载功能分支。运行两项技能测试文件及 DOCX、Markdown 服务、样版工具和 REST 交付测试，158 项通过，退出 0。与离线矩阵有重叠，不累加。原技能 PDF 用例确认转换后的文本覆盖率，未验证 PDF 版式。另行编译本次变更的 12 个 Python 文件，导入 6 个业务模块，均通过。

Microsoft Word 16.0 只读打开并重新分页以下五份成品，导出固定版式供抽查。核对 31 页的可提取文字，未发现全空页或文字坐标越出纸张。抽看合同、两份业务模板、格式样例和架构文档第 1、2、8、17、27 页，未逐页对比像素。

| 成品 | 验收结果 |
| --- | --- |
| 合同 | 只改第一段签约方，同名见证方及原页眉不变 |
| 供应商资质审查报告及补交材料清单 | 直接取业务技能中的 Markdown 模板生成，两份各 1 页、各 2 张表。风险标题中的彩色圆点在本机 Word 输出中统一呈蓝色，仍有高、中、低文字可辨。仅验证模板渲染 |
| 仓库架构文档 | 从 Markdown 附件生成，回读 228 个正文段落，Word 重新分页后有 27 页、10 张表、2 个链接 |
| 链接与路径样例 | 横向 Letter 纸张宽高正确，链接目标及加粗显示文字正确，方括号路径、换行后的说明文字回读正确 |

同一隔离镜像中将 Markdown 渲染并保存到内存，预热一次再测三次。架构文档耗时中位数 181 ms，含方括号路径和后续说明的 300 段样本为 178 ms。每轮保存后回读检查，不含模型调用或网络耗时。

### 最终独立验证与审查

开发和独立验证均使用高思考强度的 `gpt-6.2-sol`。主控核对了最终解析器及其测试的文件摘要，复核了样版定位、节点编辑、未命中返回值、工具和 REST 保存分支及交付路径。未发现阻断当前 Word 工具与原独立技能并存的新增问题。

| 最终验证 | 结果 |
| --- | --- |
| 离线回归 | 在下文离线命令中增加 `tests/unit/{test_supplier_qualification_review,test_image_asset}.py` 和 `tests/unit/tools/{test_web_fetch_tool,test_pdf_validation}.py`，690 项通过，退出 0。2 项图片集成离线跳过，1 项 PDF 转换分开验证 |
| 专用 PostgreSQL | 下文图片集成 2 项通过。另在临时库、模拟模式下启动应用，健康检查、工具注册及未登录转换请求返回 401 均通过 |
| 独立入口验证 | 8 项上传、并发同名保存、编辑、下载和 `cp` 验证通过。走实际路由，合成输入，鉴权、文件元数据存储和模型调用使用替身。另以实际工具回读验证定点回填、坐标冲突、纯检查拒绝交付和 5 条路径，其中首轮失败的 3 条已通过 |
| Runner 子进程 | 租户、全局用户两项仍缺少证明文件，退出 1。与下文记录的基线一致，沿用[独立修复计划](../plans/plan-runner-skill-child-document-identity.md) |

最后复测针对功能分支。未合入最新 `origin/master`，未部署，未做实际业务样版和目标渠道的替代验收。路径中的字面量 `\n` 同时可能是分隔符和换行，缺少后续说明或结构标志时优先保留识别到的路径。明确的原样内容可用 Markdown 行内代码表示。

## 2026-12-01 基线发现

| 入口 | 基线发现及影响 |
| --- | --- |
| REST 文件操作 | 旧读取、转换、对比和编辑端点直接消费请求路径。`get_current_user` 可返回空值，旧端点没有按 Markdown 下载端点的方式校验登录身份并解析文件归属。 |
| REST 成品发布 | 修改、格式化、模板填充在写文件后调用 `WordProcessTool._register_download`。该方法不存在，正常请求进入失败分支，已写出的文件缺少下载登记。 |
| Agent 文件处理 | 旧工具路径与复刻路径使用不同的解析逻辑。普通写操作按展示名在会话目录保存，重复导出同名文件会覆盖此前内容。 |
| Markdown 附件 | 指令与正文拼入路由上下文，再被当作待渲染正文。用户给出转换指令及 Markdown 附件时，实际附件可以被跳过。正文清理还可能截去合法前言或缩进。明确转换、已确认为 Markdown 的单附件改为支持路径和无后缀文件 ID 直接渲染。 |
| 批量编辑 | 合成 DOCX 上删除不存在的表格，子操作明确失败，批次仍报成功并计为完成一次。格式化使用相同的汇总方式。 |
| DOCX 对比 | 实现按所有表格的总行数遍历顶层表格索引。一张有多行的表格就可能导致索引超出范围。增加或删除整表时，可读报告只有数量，漏掉表序和行数。 |
| 旧占位符填充 | 源段落 `{{A}} / {{B}}` 中 A 的实际值为 `{{B}}`，B 的值为 `final`，原实现生成 `final / final` 并报告三次替换。循环行也存在条目填入后被全局遍历再次处理的路径。 |
| 文本替换与版式 | 在同一 run 中放置文本和内嵌 Logo，旧模板填充或普通查找替换会重写整个 run，成品丢失图片。两个入口已复用 Word Service 的 XML 局部写入，保留相邻图片、文字样式和行内控制节点。 |

## 架构边界

Markdown 原生渲染、默认样式、参考样式提取、列表编号及 DOCX 复刻的确定性处理已有服务入口。独立将仓库架构文档渲染并回读，得到 228 个正文段落和 10 张表。另一份合成 DOCX 从 `inspect` 取得定位后由 `fill` 写入并通过回读。内置 Word 工具继续承担附件、意图路由及产物适配。现有读取、格式化、修改、旧式占位符填充等实现仍在 `src/tools/word`；这些纯文档操作与 HTTP 入口之间仍有反向依赖，适合逐项迁移并保留兼容入口。

纯业务说明候选 Skill 仍处于验收目录。真实业务样版、目标渠道的问卷恢复和下载交付属于正式替代验收。首页或奇偶页页眉页脚、嵌套表格的可编辑定位，以及纵向合并的动态样板行仍受现有复刻范围限制。PDF 按原有独立评测记录管理。

## Microsoft Word 实物回读

在离线容器调用 `word_process.execute`，传入“把附件转换为 Word”、Markdown 类型和实际架构文档的路径。保存后逐段与独立服务产物对照，并逐格对照全部表格。Microsoft Word 16 以只读方式正常打开，重新分页得到 27 页、10 张表，标题为“AgentRunner 服务架构设计（独立执行 + 事件订阅 + 中断续接）”，首表首格为“当前位置”。

对同一份带 Logo、粗体名称和固定页眉的合成 DOCX，分别执行普通修改、旧占位符填充和样版检查后回填。三份成品均在 Microsoft Word 16 中打开，逐份确认替换后的名称、粗体、内嵌图片数量、原页眉和下一段固定条款。源文件字节一致。这是指定对象及分页的实物核对，未逐页做像素对比。

## Runner 技能子进程

在专用 PostgreSQL 中执行 `tests/integration/agent_runner_service/test_worker_documents.py`，租户用户和全局用户两项均失败。开发者使用修改前的干净 `009aebcaa` 快照执行同一命令，同样缺少证明文件。定位到子进程在首次模型调用前取得的工具上下文为空，未通过脚本中的身份断言。源码链为 `install_subprocess_observer → _ensure_subprocess_runtime`，后者在首次模型调用时才安装工具上下文。此时文档工具选择目录可能使用进程中的 SaaS 身份。测试证明了共享文件工具的子进程场景，未观察到真实客户文件归属异常。按用户决定，登记[独立 Runner 修复](../plans/plan-runner-skill-child-document-identity.md)。

## 独立验证与审查结论

开发和独立测试均使用高思考强度的 `gpt-6.2-sol`。主控逐项审查最终源码，核对登录身份、输入解析、展示名与成品路径、批量操作反馈、XML 文本范围、差异报告、实际保存与下载链路。Word 修复通过本轮验收，原技能与接入前版本逐字节一致。正式替换候选技能仍以业务样版和目标渠道验收为准。

| 验证范围 | 结果 |
| --- | --- |
| WSL2 Docker 离线回归 | 537 通过，2 项需 PG 的图片集成在此环境跳过，1 项 PDF 单列 |
| 专用 PostgreSQL 图片集成 | 在同一源码上补跑上述 2 项，均通过 |
| 独立实际入口验证 | 8 项通过。经真实上传、Word REST、工具、`cp` 和下载路由回读成品，覆盖 12 个并发同名请求、重复生成、Markdown 附件 ID、两步编辑、图片与前言。合成用户和文档，鉴权、文件元数据存储及需要模型的操作使用替身 |
| 编译、导入和原技能 | 9 个变更的运行时模块离线编译、导入通过，`git diff --check` 和原技能比对通过 |
| Runner 与 PDF | Runner 2 项基线失败，另行登记。PDF 转换用例单独执行，当前镜像缺少 `pdf2docx`，1 项跳过，本轮没有新的 PDF 保真结论 |

离线回归在功能工作区的 WSL2 目录执行。测试容器无外部网络，专用 PG 各轮独立建库清理。

```bash
docker compose -f docker-compose.dev-tools.yml run --rm -T -e QWEN_API_KEYS=local-dev-placeholder python \
  tests/unit/api/test_word_markdown_delivery.py tests/unit/services/{test_word_docx_service,test_word_markdown,test_download_registry}.py \
  tests/unit/{test_doc_layout_clone,test_skill_executor_path,test_tenant_storage_paths,test_tenant_path_guard,test_uploaded_file_disk_fallback}.py \
  tests/unit/tools/{test_cp_tool,test_cp_tool_work_outcome,test_md_to_word_inliner,test_word_diff,test_word_fill_template,test_word_process_layout,test_word_process_resolve_file,test_word_process_tool_tenant,test_word_template_reference,test_word_tool}.py \
  tests/integration/test_travel_image_pipeline.py::{test_inline_file_id_to_word,test_e2e_attraction_search_to_word_pipeline} \
  -k 'not pdf_template_conversion' -p no:cacheprovider -q --tb=short
docker compose -f docker-compose.test-db.yml run --rm -T -e QWEN_API_KEYS=local-dev-placeholder -e TZ=UTC sql \
  tests/integration/test_travel_image_pipeline.py::{test_inline_file_id_to_word,test_e2e_attraction_search_to_word_pipeline} \
  -p no:cacheprovider -q -rs --tb=short
docker compose -f docker-compose.test-db.yml run --rm -T -e QWEN_API_KEYS=local-dev-placeholder -e TZ=UTC sql \
  tests/integration/agent_runner_service/test_worker_documents.py -p no:cacheprovider -q --tb=short
```
