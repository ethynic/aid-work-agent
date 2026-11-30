# Word Markdown 原生渲染器开发计划

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
| --- | --- | --- | --- |
| Phase 1 | Word Service 实现及内容、参考模板和性能独立评测 | ✅ 完成（2026-11-30） | 内容与参考版式、性能独立验证及源码审查通过 |
| Phase 2 | 接入 word_process 与 REST API | ✅ 完成（2026-11-30） | 296 项回归、4 项隔离数据库图片测试与源码审查通过 |
| Phase 3 | 移除 Pandoc 和相关部署依赖 | ✅ 完成（2026-11-30） | 新镜像构建与无 Pandoc 双入口回归通过 |

## 基线与环境

在 `codex/word-markdown-renderer` 独立工作区开发，基于已有 Word DOCX 服务提交 `80f3bafd`。使用 WSL2 Ubuntu-22.04 Linux Docker，在目标工作区运行 `docker-compose.dev-tools.yml` 挂载至 `/app`。 [Word 工具设计第 13 节](../tools/word/word_tool_design.md#13-markdown-转-word-原生渲染) · [开发环境手册](../guides/development/local-dev-environments.md)

当前开发镜像 `pandoc 3.1.11.1` 和数据包安装后约占 190 MiB。合成样本转换加保存中位数为短文档 150 ms、8 表含图报告 193 ms、300 行表格 576 ms。基线只含本地文件处理和保存。独评需在同次运行重测两个引擎。

## Phase 1 独立服务

1. 在运行时依赖声明 `markdown-it-py`。实现同步 Markdown 节点到 DOCX 渲染及参考文档样式继承。
2. 添加独立服务测试。检查内容、OOXML 版式、合成客模复用、临时目录与只读输入。用固定环境对照渲染参考模板样本，记录差异和覆盖范围。
3. 在同容器以三个代表样本做新旧性能对照，使用 python-docx 回读确认内容和对象。独立评测和源码审查通过后再切调用方。

独测在相同容器以 Pandoc 3.1.11.1 对照候选实现，预热 2 次后交替执行，每种样本各引擎 20 次。回读核对正文及可见图注、全量表格单元格、嵌入图数量。内容与版式通过独立 OOXML 和 LibreOffice 验证，覆盖首节页眉页脚和变量、页尺寸、中文字体、原生编号、表格和媒体。独占图片图注、自闭合换行和不再引用的模板文档变量已修复并复验。相关 Word 回归 166 项通过，最后窄修的两套服务测试 35 项通过。编译与隔离导入通过。版式验证范围为 OOXML 和 LibreOffice。

| 样本 | Pandoc p50 / p90 | Word Service p50 / p90 |
| --- | --- | --- |
| 短文档 | 151.71 / 161.56 ms | 20.13 / 23.83 ms |
| 8 表、72 行、1 张带图注图片 | 269.18 / 290.68 ms | 67.54 / 83.62 ms |
| 300 条表格数据 | 583.89 / 600.06 ms | 95.88 / 132.84 ms |

## Phase 2 Tool 与 REST

1. 通过已有 Word 转换适配器接 Word Service，沿用已授权图片和参考模板、文件名、入参与输出约定。Tool 保留 `cp`，REST 用现有共用下载登记。
2. 回归 Word 工具、REST 实际请求、图片流程、参考模板、下载与授权，验证文本输出和媒体实际可回读。

独测使用真实 ASGI 请求、WordProcessTool 和 cp 产出 DOCX，回读正文、图片和模板样式。验证登记失败清理、身份校验和租户隔离。图片解析从实际 Markdown 节点取址，围栏和行内代码保持原文。隔离 DNS/HTTP 替身确认 Word 的远程图片以校验后的地址逐跳获取，缓存按租户隔离。Word 与相邻工具回归 296 项通过，PDF 用例单列。隔离 PostgreSQL 的旅行图片回归 4 项通过。未使用实际远程网络或模型。

## Phase 3 清理 Pandoc

删除旧转换和探测项，调整 Dockerfile、安装检查及开发文档。历史报告保留可辨识的原测量条件。用 Pandoc 不可用的隔离环境验证两个真实入口和相邻 PDF 能力探测，检查构建或启动边界与安装结果。

独测在一次性 WSL2 Linux 容器卸载 `pandoc`、`pandoc-data`，确认证明命令不可用后以应用用户执行。Word 相关 188 项通过，真实入口保存的 DOCX 与 HTTP 下载字节一致。PDF 相关 145 项通过，旧测试镜像缺 `pdf2docx` 跳过一个 PDF 样版用例。PyMuPDF 实际完成 PDF 转 PNG。隔离 PostgreSQL 旅行图片 4 项通过，Python 编译通过。

用最终 Dockerfile 和开发手册的阿里云 apt 镜像构建本地验证镜像 `aid-agent-api:word-no-pandoc-phase3-20261130`。构建完成后分别检查两个 apt 包和可执行文件均不存在，`markdown-it-py` 4.3.0、`python-docx` 1.2.0、`pdf2docx` 0.5.13 导入成功。新镜像实际生成并回读 Word 工具和 REST 的文档。新镜像的 Word 服务、交付及 PDF 定向回归 34 项通过，包含补跑此前跳过的 PDF 样版用例。PDF 用例结果限其固定样本。未进行 Word/WPS 图形界面或部署验证。
