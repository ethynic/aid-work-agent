# 数据分析连接关系数据库真机准入审计

**交付复核（2026-12-01）**　下文记录修复前基线的问题。功能分支已修复这些准入阻断，完成 PostgreSQL 16.15、MySQL 8.4.13 真库与浏览器验证，可以安排目标环境用户测试。最终测试证据、CR 修复及真机步骤见[交测计划](../plans/plan-data-analysis-relational-readiness.md)。

初审对应飞书「智能客服」第 14 行。基线版本中，租户管理员从「数据源管理 → 数据库连接器」无法把选中的表导入审核。业务方已验证 Excel 上传路径，初审使用本地 PostgreSQL 核对底层读取。

## 正常入口及可复现结果

| 用户操作 | 核对结果与原因 |
|---|---|
| 在新建窗口填完连接信息，点击「测试连接」 | 页面提交连接参数时省略名称，后端复用创建模型并要求 `name`，实际 HTTP 422，位置为 `body.name`。直接保存会另作连通检查并可以成功。成功响应字段为 `version`，页面读取 `version_info`，两者也需对齐。 |
| 保存并列出远端表，选中后导入 | 初始化 DDL 的连接器主键为 UUID。用真实创建返回的 UUID 调用导入接口，得到 422，位置为 `path.connector_id`。导入路由把参数声明为整数。页面同时发送 `{tables: [...]}`，后端只取 `table_names`。单独隔离请求体校验可复现 400「请选择要导入的表」。 |
| 审核时修改数据表名称 | 导入只返回顶层 `connector_id`、来源说明和推断的表名，未构造结构化 `source`。前端允许改名称，再按审核值保存。运行时兼容路径会把保存的展示名当物理表名。前两处导入错误修复后，改名即可寻址错误；未改名且同名的小表可以读取。此项由调用链确认。 |
| 选择已列出的 PostgreSQL 混合大小写表 | 隔离库中 `ReviewOrdersHistory` 可以枚举，选表后直接调用实际采样函数返回数据库错误。列反射使用真实名称，采样和分析读取拼接未按方言引用的表名。行数回退查询同样直接使用表名。 |
| 询问业务总数、总金额 | 加载 SQL 固定 `LIMIT 10000`。对 10,001 行的隔离表，实际只加载 10,000 行；在这些行上计算无法得到可靠的全表总数。当前已验证真实读取边界，未运行真实模型，也未观测线上答复。 |

导入已打通后还须核对测试数据清理。「删除连接器」按固定栏目和 metadata 文本匹配，匹配表达式没有 UUID 字符串的 JSON 引号；文档移动栏目后也不满足原栏目条件。处理关联表时应按租户和结构化连接器 ID 精确定位，覆盖存量顶层字段。[删除入口](../../src/api/data_analysis.py)

## 证据与边界

- 本地源码 `b182052d4`。刷新远程引用后，对比 `origin/master` 的 `5ae15d5fc`，本次涉及的页面、前端 API、后端导入和分析代码、主初始化 DDL、驱动依赖无差异。目标测试服务器的运行版本待测试时核对。
- WSL2 Docker、挂载当前仓库的 API 容器中，使用 FastAPI TestClient 挂载产品路由，按页面字段实测上述 422、422、400。整数路径仅用于单独观察请求体错误；用户页面的首个导入错误是 UUID 校验。
- 使用 `docker compose -f docker-compose.test-db.yml run --rm -T sql <临时审计用例> -p no:cacheprovider -q -s`，隔离库使用仓库初始化 DDL。设置测试租户上下文后，连通、保存、列出表、对普通表采样成功。以真实连接器 UUID、正确物理表名及来源租户直接调用 `DataAnalyzer.load_table`，两条金额 12.50、7.50 加载后求和为 20。扩展探针同时复现大小写表采样错误和万行边界，退出 0。首次探针缺少租户上下文导致列表示例 404，补上上下文后返回 200。探针与临时数据库已清理。
- 无数据库的既有回归命令为 `docker compose -f docker-compose.dev-tools.yml run --rm -T python tests/unit/tools/test_data_analyzer.py tests/unit/api/test_data_analysis_agent_scope.py -k database -p no:cacheprovider -q`。4 项通过，214 项未选中。现有加载成功用例替换了远端读取，不能单独作为用户端到端验收。未实测 MySQL、浏览器完整提交流程、真实模型或部署环境。

入口与消费链见 [页面](../../frontend/web/pages/DataSourceManager.vue)、[前端请求](../../frontend/web/api/dataSource.ts)、[数据源 API](../../src/api/data_analysis.py)、[保存表文档](../../src/services/data_analysis/schema_saver.py)、[来源解析](../../src/tools/data_analysis/analysis_agent.py)、[远端采样](../../src/services/data_analysis/db_connector.py)、[执行器](../../src/tools/data_analysis/data_analyzer.py)。后续工作见[开发计划](../plans/plan-data-analysis-relational-readiness.md)。
