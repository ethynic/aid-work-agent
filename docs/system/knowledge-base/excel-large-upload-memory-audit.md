# 知识库大 Excel 上传内存放大审计与优化方案

> 状态：P0 已实现（待部署），P1/P2 待排期
> 来源事故：2026-12-11 诺度环境 `1高考生智能体.xlsx`（4.78MB）上传报错，api 容器两次 memcg OOM，文档重复入库两份（doc 34/35）、重复计费各 4.27 积分
> 事故排查记录：项目记忆 `project-nuodu-kb-upload-40k-chunk-incident`

## 1. 问题定性：4MB 文件为何 OOM

xlsx 是 zip 压缩格式，**文件体积 ≠ 内容体积**。该文件实测放大链：

| 阶段 | 度量 | 说明 |
|------|------|------|
| 文件落盘 | 4.78MB | zip 压缩的 XML |
| 解析出文本 | **561 万字符**（documents.metadata.char_count 实测） | 约 6 部长篇小说的体量 |
| 行级分块 | **40251 chunks** | 「高考志愿数据」sheet 约 4 万行，一行一 chunk（excel-row-chunking 设计行为） |
| 嵌入 token | **850 万 tokens** | 单次上传的 embedding 成本 |

4MB xlsx 解出 561 万字符本身正常（压缩比约 12:1），问题在**解析与嵌入全链路的内存形态**。

## 2. 内存放大点清单（按嫌疑排序）

### P0-A：embed_batch 以 Python float 对象整批积累向量（爆点实锤）

`src/knowledge/embedding/embedding_client.py` `embed_batch()`（:125-146）：

```python
all_embeddings = []
...
all_embeddings.extend(batch_embeddings)   # List[List[float]]，元素是 Python float 对象
```

40251 chunks × 1024 维（text-embedding-v3）= 4118 万个 Python float。每个 float 对象 24 字节 + list 指针 8 字节 ≈ 32 字节 → **约 1.3GB**。若为 numpy float32 矩阵仅 **165MB**，差 8 倍。这是 OOM 的第一大头，且整批向量与全部 chunk 文本在 `upload_document`（service.py :635-658）中同时驻留。

### P0-B：大文档无准入闸门，同步链路打爆 + 重复计费

上传接口同步完成「解析 → 40251 chunk 入库 → 850 万 token 嵌入 → 4 万向量插入」，单请求 5~12 分钟：

- nginx（宝塔 vhost）`proxy_read_timeout` 60s 超时 → 用户看到「服务器响应异常」→ 重试 → 后端继续跑完 → **静默重复入库 + 重复计费**（doc 34/35 事故实锤）
- api 容器 memcg 上限 2.5G（诺度混部环境）必然被顶破：dmesg 两次 `CONSTRAINT_MEMCG`，victim=gunicorn

### P1-A：解析侧文本多份驻留

`src/knowledge/parsers/excel_parser.py`：

- `sheet_rows` + `cell_rows`（共享引用）+ `sheet_text`（全量文本再拼一份）三形态并存，且整个 `sheets` 列表存活到 `_assemble_result_sync` 结束
- `_detect_layout` :106 `{_row_text(r) for r in data_rows}` 对 4 万行再生成一遍行文本集合（约 11MB 级）
- `ParseResult.text`（561 万字符）一路带到 service 写入 `documents.raw_text`——5.6MB 大字段直接进 DB（与 DB 大字段治理 901ca897 同向）
- `table_chunks`：40251 个 ParsedChunk（text + metadata dict + 对象头）约 30-50MB

### P1-B：向量插入的字符串化峰值

`src/knowledge/vector_db/vector_db.py` `insert_sync`（:185-214）`execute_batch` 逐行把 Python float 列表经 psycopg2 adapter 字符串化（每向量约 10KB 文本），4 万向量在适配层形成第二份字符串形态峰值。

## 3. 修复方向

| 优先级 | 项 | 内容 |
|--------|-----|------|
| P0 | embed_batch 向量内存形态 | 改 numpy float32 批量返回（embedding API JSON → np.asarray(dtype=float32)），`insert_sync` 适配 pgvector 字符串化或 COPY；或改为「边嵌入边分批入库」，不整批积累 |
| P0 | 大文档准入闸门 | 上传时预估 chunk 数（如 >10000）即拒绝并提示拆分，或转异步队列；同时是防重复计费的根——nginx 超时后用户重试不再产生第二份完整成本 |
| P1 | 同步上传异步化 | 解析/嵌入迁后台容器，前端轮询状态；一并消除 nginx 60s 超时问题（独立立项评估，涉及前端交互） |
| P1 | 解析侧驻留削减 | `_detect_layout` 复用已拼行文本；`_assemble_result_sync` 消费完 sheet_rows 后释放；`raw_text` 超限截断（联动 901ca897 大字段治理） |
| P2 | 向量批量插入优化 | `execute_values`（单语句多 VALUES）替代 `execute_batch`，减少往返与适配峰值 |
| P2 | 诺度 vhost 临时缓解 | `/api/knowledge/upload` 单独调大 `proxy_read_timeout`（同步 `deploy/nuodu/agent.jzzysd.com.conf`） |

## 3.1 实现状态（2026-12-11 P0 完成）

| 项 | 实现方式 | 涉及文件 |
|-----|---------|---------|
| P0-A 向量内存形态 | `embed_batch` 返回 float32 numpy 矩阵（N×1024，40251 chunk 约 165MB，原 List[List[float]] 约 1.3GB）；`insert_sync` 双形态兼容：numpy 行惰性逐页转 Python list（500 行/页，float 对象只在单页驻留），历史 list 输入零转换透传；`embed()`/`embed_sync()` 单向量契约不变（Python list） | `src/knowledge/embedding/embedding_client.py`、`src/knowledge/vector_db/vector_db.py`、`src/knowledge/service.py` |
| P0-B 准入闸门 | `upload_document` 分块后、嵌入前校验 `settings.storage.max_knowledge_chunks`（默认 20000，`STORAGE_MAX_KNOWLEDGE_CHUNKS` 可覆盖），超限返回 `error_code=document_too_large`（400），嵌入客户端零调用不烧 token；路由透传 error_code，单传/批量两条路径同步 | `src/knowledge/service.py`、`src/knowledge/api.py`、`src/config/settings.py` |
| error_code 四处登记 | `document_too_large` 按既有 `file_too_large` 先例登记：后端 ErrorCode 枚举、前端 API_ERROR_CODES、zh-CN/en errors.ts、locales/{zh-CN,en}.json | `src/saas/models/enums.py`、`frontend/web/api/enums.ts`、`frontend/web/i18n/locales/{zh-CN,en}/errors.ts`、`locales/{zh-CN,en}.json` |

精度说明：向量按 float32 存储与历史 float64 有 ~1e-7 相对精度差，对余弦相似度检索排序无可感知影响。

验证：受影响单测全绿（embedding retry、上传闸门新增 3 例、numpy 写入新增 4 例、excel 行级分块、upload sanitize/offloop、vector_db ensure_table、schema_saver、data_analysis agent_scope、knowledge parsers）；隔离库集成回归（knowledge_categories_tree、data_analysis relational/import_wizard）通过；`npm run check:i18n` 通过。

## 3.2 异步上传与并发嵌入（2026-12-11 第二轮 P0+A 实现，待部署）

诺度真机复测（doc 36，40251 chunk）实测：内存峰值 990MB（P0 生效），但**总耗时 31.5 分钟**（嵌入 22min 串行 + 落库 9.3min），nginx 1800s 仍超时——同步 HTTP 对万行级 Excel 结构性不可行，升级为异步上传根治。

| 项 | 实现方式 | 涉及文件 |
|-----|---------|---------|
| A 并发嵌入 | `embed_batch` 批间并发 4 路（信号量），嵌入 22min → ~6min；批内重试/计费累加逻辑不变（事件循环内累加天然串行安全） | `src/knowledge/embedding/embedding_client.py` |
| B1 任务队列 | 新表 `knowledge_ingest_tasks`（db_update.yaml 2026-12-11 20:30 批次 + init-postgres.sql）：pending/processing/succeeded/failed + content_hash 判重 | `src/db/knowledge_ingest.py` |
| B2 后台调度器 | 单副本 Redis 锁（对齐 tdoc/lxkb 模式）+ 10s 扫描 + 并发闸门（`knowledge_ingest.concurrency` 默认 1，`KNOWLEDGE_INGEST_CONCURRENCY` 可覆盖）+ processing 超时回收（90min）+ 终态任务 7 天清理（仅 unlink 失败残留文件）；处理复用 `upload_document` 全管线（解析→闸门→嵌入→落库→计费） | `src/knowledge/ingest_scheduler.py`、`src/background_runner.py` |
| B3 API 秒回 | `/api/knowledge/upload` 与 `/upload/batch` 改为保存文件 + md5 判重 + 入队秒回（同 hash 在队/在处理 409 `document_ingest_in_progress`，已成功且文档 active 409 `document_duplicate_exists`）；新增 `GET /api/knowledge/ingest/tasks` 供前端轮询 | `src/knowledge/api.py` |
| B4 前端轮询 | 上传秒回后弹框内展示任务状态徽章（排队中/处理中/已完成/失败），5s 轮询，成功自动刷新列表；新 error_code 四处登记 | `KnowledgeBase.vue`、`api/knowledge.ts`、两 locale `knowledge.ts` |

「1 分钟传 10 个大 Excel」行为：全部秒回入队排队，串行逐个处理，内存峰值恒为单文档量级；同内容文件第二个起直接 409 拒绝。

## 3.3 客户端限速（2026-12-11 第三轮，官方静态配额确认后）

阿里云官方文档（ext/qwen-llm-rate-limit.md）确认：text-embedding-v3 为**静态限流，不可提额**——RPM 1,800 / TPM 1,200,000（仅输入 token），且按秒级 RPS=30 / **TPS=20,000** 执行。真机实测并发 4 路打到 1.147M TPM（96% 贴线）、~19k tokens/s 贴秒级 TPS 上限，偶发单批被拒。

实现：`embedding_client.py` 进程级滑动窗口限速器 `_EMBED_RATE_LIMITER`，按**字符数保守估算**输入 token（CJK ≈1 字 1 token，英文高估安全），预算 **14,000 tokens/s（70%）**。所有 embed_batch 调用方（上传队列、wechat_mp、内容同步、检索查询向量）共享限速（配额按主账号+模型合并计算）。单笔超预算的批等窗口清空后放行（不死等）。预期 40k chunk 嵌入 ~6min → ~8min，换零 429。

遗留选项：客户批量导入大量文件时可改走 **Batch API**（官方注明不受限流限制），需异步作业架构改造，暂不立项。

## 4. 验证方案（真机复测项）

1. 单测回归：`tests/unit/` 既有 excel parser / embedding / vector_db 用例全绿
2. 内存基线：用同规模合成数据（4 万行 × 若干列）tracemalloc/ru_maxrss 对比改造前后峰值；目标峰值 < 500MB
3. 功能等值：chunk 数、向量维度、检索命中与改造前一致（隔离库集成用例）
4. 诺度真机复测同文件上传成功、无 OOM、计费单次
