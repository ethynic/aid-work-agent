# 受信技能数据库访问与知识库导入接入指南

新增技能、文件上传入口、外部知识库来源或可重试的后台任务时，先按下表找已有实现。修改公共能力时，在公共组件和相应回归测试中修复，业务入口只保留自己特有的规则。

| 正在开发什么 | 首选入口 | 业务代码负责什么 |
|---|---|---|
| 内置受信 Python 技能在独立进程查库，包括查用户、校验验证码和余额预检 | [`ensure_db_pool()`](../../../src/core/skill_database.py) | 先验证调用身份，按需建池，区分数据库故障和合法空结果 |
| 给已有知识库增加文件上传入口 | [`_enqueue_upload_task`](../../../src/knowledge/api.py) 和 [`KnowledgeIngestScheduler`](../../../src/knowledge/ingest_scheduler.py) | 鉴权、租户与分类、文件保存、重复响应和临时文件清理 |
| 像腾讯文档、乐享一样按批导入，按来源 ID 覆盖旧文档 | [`ImportBatches`、`ImportItems`](../../../src/db/knowledge_import.py) 和 [`TdocImportScheduler`](../../../src/services/tencent_docs/import_scheduler.py) | 来源授权、版本预检、取数、转换、频控和重试分类 |
| 其他持久化后台任务 | 先对照 [`ImportLease`、`keep_import_lease`](../../../src/db/knowledge_import.py) 的领取和续租条件 | 判断任务表、提交事务和失败恢复是否匹配。对话沿用 AgentRunner，外部发送沿用业务回执核定 |

## 1. 受信技能首次访问数据库

`skill_execute` 会启动新进程，父进程的 PostgreSQL 连接池不会随之传入。即使上一个脚本刚查过用户，下一条命令也可能在缓存失效后直接访问数据库。

以下片段放在同步脚本已有的身份校验之后，`user_id` 来自可信执行上下文。数据库错误走独立分支，不能作为“用户未绑定”继续登录。

```python
from src.core.skill_database import ensure_db_pool
from src.db.models import UserDB

def lookup_current_user(user_id):
    try:
        ensure_db_pool()
        user = UserDB.get_by_id(user_id)
    except Exception:
        return {"success": False, "reason": "db_unavailable"}
    return {"success": True, "bound": bool(user and user.get("phone"))}
```

- 直接读写时，在第一次可能访问数据库的操作前调用。已有连接池会被复用。查缓存可能回源，余额预检也会查库。参照[查号与绑定](../../../src/skills/form-filling-api-1.0.0/scripts/get_user_phone.py)、[委托登录](../../../src/skills/form-filling-api-1.0.0/scripts/delegate_login.py)和[短信发送](../../../src/skills/sms-verification-1.0.0/scripts/sms_cli.py)。
- 多个脚本通过同一服务间接访问数据库时，在服务入口统一处理。已有入口如 [`tenant_api_doc`](../../../src/services/tenant_api_doc.py) 保留自己的错误语义。无需在每个调用方复制建池逻辑。
- 该函数只准备连接池，不提供租户授权或身份校验。保留业务侧租户过滤，失败时不输出连接信息。异步入口将同步建池和查询一起放进 `asyncio.to_thread`。纯文件命令、参数检查和模块导入不用建池，不改 Runner 的 `sitecustomize`。

## 2. 给知识库增加文件上传入口

单文件和批量上传都参照 [`src/knowledge/api.py`](../../../src/knowledge/api.py) 的现有调用。每次请求先将文件保存到当前租户的独立路径，再调用 `_enqueue_upload_task`。它返回 `(task, dup_error)`。成功后返回 `task["task_uuid"]` 供轮询，后台负责解析、嵌入、入库和计费。

[`KnowledgeIngestTaskDB.create`](../../../src/db/knowledge_ingest.py) 在同一事务中按租户和内容哈希串行判重与插入。重复时只清理本次新保存的文件，保留已有任务和文档的文件。

| 情况 | 入口行为 |
|---|---|
| 同租户同内容正在排队或处理 | 返回重复原因 `document_ingest_in_progress`，沿用原任务 |
| 有效文档仍在，即使成功任务历史已清理 | 返回 `document_duplicate_exists`，判重依据是 `documents.upload_content_hash` |
| 只有失败记录、原文档已删除，或属于另一租户 | 允许独立入队 |

不要拆成先查后插，也不要在入队后再次调用 `upload_document`。文件任务由现有调度器统一领取、续租并回收过期任务。

## 3. 接入新的外部知识库来源

以[乐享](../../../src/services/lexiang_kb/import_service.py)为接入样例。若只是增加一种文件格式，扩展现有解析或转换逻辑即可。只有需要独立批次、来源版本和覆盖关系时才按以下步骤接入。

1. **先核对表结构和覆盖语义。** 参照[乐享仓储](../../../src/db/lxkb_import.py)和[建表脚本](../../../deploy/init-postgres.sql)。批次类继承 `ImportBatches`，提供 `source`、创建和查询方法。明细类继承 `ImportItems`，固定 `source`、`table`、`external_key`、`external_revision`。表名和列名由代码声明，不能取自请求。批次 ID 全局唯一，来源映射按租户和外部 ID 唯一。明细要有 `claim_version`、`lease_until`、重试次数和下次重试时间等字段。新装和升级遵循[数据库规范](../../../.claude/rules/database_dev.md)。
2. **实现来源预检和执行函数。** 参考 `create_batch` 和 `execute_item`。预检判断来源版本能否跳过，执行函数接收调度器传入的完整领取行 `item`。用其中的租户和批次身份取凭据、下载文件、转换内容。不要用任务行的 `updated_at` 代替来源版本。
3. **把结果交给上传事务。** 以下是[乐享执行函数](../../../src/services/lexiang_kb/import_service.py)中取数成功后的关键调用。异常、失败返回和限流处理仍由外层执行函数负责。

```python
from functools import partial
from src.db.lxkb_import import LxkbImportItemDB
from src.knowledge.service import knowledge_service

async def persist_item(item, file_path, upload_name, source_type):
    return await knowledge_service.upload_document(
        file_path=file_path,
        file_filename=upload_name,
        tenant_id=item["tenant_id"],
        user_id=item.get("user_id") or None,
        source_type=source_type,
        on_persist=partial(LxkbImportItemDB.mark_succeeded, item),
    )
```

4. **注册和关闭调度器。** 照 [`background_runner.py` 中的 `_lxkb_scheduler`](../../../src/background_runner.py) 创建实例。在同一处传入新来源的 `batch_db`、`item_db`、`execute_item` 和专用 `lock_prefix`，设置可区分的 `task_name`、`log_name`，配对调用 `start()` 和 `stop()`。只换数据库类会误用默认的腾讯文档执行器。
5. **处理失败。** 凭据不可用、上传返回失败等分支调用 `await asyncio.to_thread(ItemDB.mark_failed, item, message)`，其中 `ItemDB` 代表本来源的明细类。只有可安全重试的暂时错误才传 `retry_delay_seconds`。批次汇总随明细提交完成，无需在 `finally` 再更新。手动重试前按当前租户核验批次归属，参照[乐享 API](../../../src/api/knowledge_lxkb.py)。

### 三个容易引入重复执行的地方

- **领取和等槽。** Redis 锁协调扫描，数据库中的租户、任务 ID、运行状态、领取轮次和租约期限共同决定谁可以提交。沿用调度器的等槽续租及取得槽位后的再次确认。续租失败只影响当前项，不启动该项的外部请求。已发出的请求不会因租约失效自动撤销。
- **成功和计费。** `on_persist` 在文档事务内同步执行，绑定 `item` 后接收 `(cursor, doc_id)`。沿用传入的游标，失权时抛错回滚。文档、分块、向量、映射、批次进度和本次用量落账一起提交。不要在回调中另开连接提交、调用网络、删磁盘文件，或在返回后再写成功、再扣费。回调返回值用于提交后清理被替换的旧文件，不能返回任意结果对象。
- **恢复和重放。** 领取轮次保护同一条任务，不能为两个独立提交的批次去重，也不能撤销外部服务已经消耗的配额。共享的映射逻辑会替换旧文档，需要保留历史版本的来源不能直接套用。升级遗留任务先核对已发生的业务结果，证据不足时避免自动重做有副作用的操作。

## 4. 其他后台任务能复用到哪一步

例如后台生成报表，只需要保存结果引用，不会覆盖知识库文档。先看[文件任务仓储](../../../src/db/knowledge_ingest.py)如何单独继承 `ImportLease`，不要直接继承会替换文档的 `ImportItems`。

1. 若任务表具备 `id`、`tenant_id`、`status`、`claim_version`、`lease_until`、`updated_at`，可以在仓储子类固定 `table` 和运行态 `running`。业务仓储仍要实现领取、过期接管和结果写入。领取时原子递增轮次、设置租约，返回带轮次的任务行。
2. 在异步执行期间用 `async with keep_import_lease(repo, item)` 保持续租。它仅负责心跳，不能自动取消正在执行的工作。若要排队等槽，将等待也放在该上下文中，取得槽位后用 `await asyncio.to_thread(repo.renew, item)` 核实执行权。返回假值或发生异常时跳过当前项，参考[调度器的 `_scan_round`](../../../src/services/tencent_docs/import_scheduler.py)。
3. 仓储内部用 `_finish(item, cur, fields, args)` 在业务事务中按轮次和租约条件更新。更新表达式由代码固定，业务值通过参数传入。未返回行说明本轮无权写回，已写入的业务结果必须随事务回滚。提交前不发布结果引用。

若任务涉及发消息、付款等跨系统操作，先查已有业务幂等键、回执和核定逻辑。收到超时或租约到期只能说明本地失去确认，不能据此直接重发。

## 5. 提交前按改动范围验证

按[本地开发环境手册](local-dev-environments.md)选择普通测试或隔离 PostgreSQL，优先扩展以下用例。

| 改动 | 应验证的结果 | 可复用测试 |
|---|---|---|
| 技能查库 | 全新子进程关闭 Redis 后仍能查号和核实绑定，身份不符或建池失败拒绝登录，无数据库路径不建池 | [新进程集成](../../../tests/integration/test_skill_subprocess_db_access.py)、[表单脚本](../../../tests/unit/skills/test_form_filling_scripts.py) |
| 上传入口 | 两次并发提交只受理一次，跨租户互不影响，清理任务历史后仍判重，删除文档后可重传 | [上传队列](../../../tests/integration/test_knowledge_ingest_queue.py)、[导入可靠性](../../../tests/integration/test_knowledge_import_reliability.py) |
| 外部来源 | 等槽失权不发起导出，旧轮次不能写回，正常任务继续，扣费失败保留旧文档和余额，全部跳过也能收尾 | [调度器复用](../../../tests/unit/services/test_lexiang_scheduler_reuse.py)、[等槽与续租](../../../tests/unit/services/test_tdoc_import_scheduler.py)、[事务与升级](../../../tests/integration/test_knowledge_import_reliability.py) |
