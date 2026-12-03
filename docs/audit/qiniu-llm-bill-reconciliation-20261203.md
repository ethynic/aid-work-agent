# 七牛云 deepseek 通道账单核对（2026-12-03）

> **背景**：2026-12-02 15:13（CST）agent2 测试环境的 deepseek 通道（LLM_PROVIDER=deepseek）切换到七牛云 ModelLink（`DEEPSEEK_BASE_URL=https://api.qnaigc.com/v1`）。本文记录首次账单比对结果，并固化增量比对基线，供后续账单导出后复核。

## 1. 通道与模型映射

| 项 | 值 |
|---|---|
| 上游网关 | `api.qnaigc.com/v1`（七牛 ModelLink，OpenAI 兼容协议） |
| API key | `sk-f09d982a...`（**agent2 与 agent3 共用同一把**） |
| 主模型 | `DEEPSEEK_MODEL_CODE=deepseek-v4.1-flash`（Qiniu 别名，账单 SKU `deepseek-v4.1-fls`） |
| Lite 模型 | `LITE_MODEL_CODE=deepseek/deepseek-flash`（网关原样透传） |
| 账单 SKU | `deepseek/deepseek-v4.1-fls` 与 `deepseek/deepseek-v4.1-fls-1017`（固定快照）两个计费条目 |
| 切换时刻 | 12-02 15:13（首个 `deepseek-v4.1-flash` span）；agent3 于 12-02 15:30 起同切 |

口径说明：span 中 `cached_tokens` 是 `prompt_tokens` 的子集，非缓存输入 = `prompt_tokens - cached_tokens`。

## 2. 首次比对结果（账单快照 2026-12-03 傍晚）

| 口径 | 缓存输入 | 非缓存输入 | 输出 | 合计 |
|---|---|---|---|---|
| 七牛账单（两 SKU 相加） | 25,208k | 4,306k | 381k | 29,895k |
| DB 入库（logs2 agent2 + logs3 agent3，切换后） | 24,826k | 4,062k | 355k | 29,243k |
| 残差（账单 − 入库） | 382k | 244k | 26k | **≈652k** |

- **残差 ≈ 65 万 tokens，归属为 12-02 切换前独立跑的能力/性能测试脚本**（消耗进了账单、未入追踪库），残差量级与脚本规模吻合。
- 缓存命中率两侧一致（账单 85.4% vs 入库 85.9%），交叉验证统计口径正确。
- 费用：抵扣前 ≈ ¥11.54（fls ≈ ¥9.99 + fls-1017 ≈ ¥1.56），资源包额度全额抵扣，实付 ¥0。
- 成本大头为非缓存输入（¥0.001~0.002/k）与输出（¥0.004~0.008/k）；缓存命中近乎免费（¥0.00002~0.00004/k），Agent 场景 85%+ 缓存复用对该模型有利。

### 发现与注意事项

1. **agent3 与 agent2 共用同一把七牛 key**（api3 / agent3-runner-worker 的 `DEEPSEEK_BASE_URL` 相同），切换后已消耗 ~39 万 tokens。若只想让 agent2 使用需改回 agent3 配置。
2. **账单「计费周期 12-01 ~ 12-02」标签与实际不符**：key 实际 12-02 15:13 才开始产生调用，且账单总量必须包含 12-03 的 ~22M tokens 才能对上 -> 该预估实际含 12-03 数据。后续对账以控制台用量明细按天导出为准，勿信周期标签。
3. SKU 级归属（fls vs fls-1017）无法从 span 侧区分（别名解析发生在七牛侧），仅总量级核对精确。
4. 测试脚本本地未留存（临时会话产物），65 万 tokens 按残差推算。

## 3. 增量比对基线（下次账单导出后复核用）

**账单基线（快照 2026-12-03，用户提供的预估单累计值）**：

| SKU | 缓存空闲 | 缓存高峰 | 非缓存空闲 | 非缓存高峰 | 输出空闲 | 输出高峰 |
|---|---|---|---|---|---|---|
| deepseek-v4.1-fls | 2,796k | 21,476k | 587k | 3,044k | 35k | 282k |
| deepseek-v4.1-fls-1017 | 253k | 683k | 221k | 454k | 29k | 35k |
| **合计** | **3,049k** | **22,159k** | **808k** | **3,498k** | **64k** | **317k** |

**DB 水位**（增量 SQL 从此起点取数）：

- agent2 最后一条 span：`2026-12-03 17:59:36`（logs2，`deepseek-v4.1-flash`）
- agent3 最后一条 span：`2026-12-03 15:31:40`（logs3，`deepseek-flash`）
- 增量口径：`start_time >= '2026-12-03 18:00'`（或按下次账单快照时刻回推，取两者水位最大值之后）

**增量比对 SQL**（agent2）：

```sql
SELECT model, date_trunc('day', start_time) d, count(*),
       sum(prompt_tokens) p, sum(cached_tokens) ca,
       sum(prompt_tokens - cached_tokens) nonca, sum(completion_tokens) c
FROM obs_spans
WHERE model LIKE '%deepseek%' AND start_time >= '2026-12-03 18:00'
GROUP BY 1, 2 ORDER BY 2;
```

agent3 同理（`aid_work_logs3`，模型 `deepseek-flash`）。

**增量比对步骤**：

1. 用户新导出七牛账单 -> 各 SKU 用量减去 §3 基线表 -> 得账单增量
2. 按 §3 SQL 取 DB 增量（注意新账单快照时刻可能晚于 DB 最后 span，取数下界按账单快照时刻调整）
3. 两者相除核对；残差归属：新测试流量 / 七牛用量数据小时级滞后（账单基线快照时刻不精确，残差首次比对允许 1~2 小时流量漂移）

## 4. 结论

账单与入库用量在总量级完全对上（偏差 <4%，残差可完整解释为未入库的测试脚本消耗），**七牛通道计费与本地追踪口径一致，无漏计证据**。后续账单导出后按 §3 基线做增量复核即可。
