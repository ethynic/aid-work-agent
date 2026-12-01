# Word 基础设施独立评审

评审对象为 Word Service、`word_process`、`/api/word` 和现用、候选复刻技能的调用边界。评审基于功能分支 `317bcad61`，开发前同步到 `009aebca`。过程与状态登记在[开发计划](../plans/plan-word-docx-service.md)。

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
