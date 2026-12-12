# BOSS 简历读取链路提速（一期）— 开发计划

> 关联设计：[boss-resume-read-speedup-design.md](../system/boss-resume-read-speedup-design.md)
> ideas 条目：20261110-1003（docs/ideas.md 数字员工 / 子智能体分区）
> 流程：高风险（风控敞口 + 简历读取正确性）→ 三智能体（开发 → 独立测试 → CR）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| 拼接接缝 | 复核零错配并列的原图重叠区域 | ✅ 完成（2026-12-12） | 合成图原有 20 行偏差已消除，48 组逐像素对照通过。 |
| 姓名可见范围 | 核对姓名和所在行的裁切 | ✅ 完成（2026-12-12） | 开详情新增 4 例从失败转通过，批量读取离线核对 60 组。 |
| 输入准备 | 核对前台和光标状态 | ✅ 完成（2026-12-12） | 8 组 CLI 输入对照通过。本阶段独立回归共 412 项通过，源码评审无阻断问题。 |
| 回顶优化 | 分组上滚并核对连续画面 | ✅ 完成（2026-12-12） | 旧实现 4 个新用例失败，改后定向 128 项通过，独立回归 191 项通过。源码评审未发现阻断问题。 |
| 真机验收 | 首段、接缝、裁切、前台切换、时延和回退频率 | 🔧 进行中 | 回顶独立离线模拟 36 组通过。真实页面和桌面输入未测，未打包或部署。 |
| Phase 1 | 等待参数随机化 + 轮询间隔收紧（决策 2-7） | ✅ 完成（2026-11-10） | commit 1774adf1；新增 timing.ts jitter；定向测试 69/69 过；回归 90 文件仅 4 个基线预存失败（独立基线对照核实） |
| Phase 2 | 快照校验精简（决策 8） | ✅ 完成（2026-11-10） | commit 579ea16d；capturePart 增 first 参数，后续段仅截后单校验；定向 99/99 过；相关回归 30 文件 491 用例全绿 |
| Phase 3 | 回归测试 + 真机验收 | 🔧 进行中（仓库内回归完成，待真机试用） | 87/90 绿（3 个基线预存失败已核实）；0.3.30 试用包已交付（AID-Work-BOSS-0.3.30-20261110-162545.zip，cli-v1 签署验签通过），真机数据回收后登记 |
| 二期 | 拼接算法升级（8 格）+ 评分埋点与并行化（决策 9/10） | 📋 待评估 | 本期交付后立项 |

## Phase 1 — 等待参数（对应设计 §3.1/§3.2）

1. 新增 `src/main/boss/timing.ts`：`jitter(minMs, maxMs)` 均匀随机整数，导出供单测
2. `src/main/boss/ResumeReader.ts`：
   - `SEGMENT_REPAINT_DELAY` 900 → 区间 {500,600}，`:406` 调用点改 `jitter`
   - `SCROLL_TOP_SETTLE_DELAY` 1500 → 区间 {500,600}，`:354` 同上
   - `BOTTOM_CONFIRM_DELAY` 1800 → 1000，`:383` 定值不变
3. `src/main/boss/ResumeBatchReader.ts`：
   - `CARD_PACE_DELAY` 2000 → 区间 {500,600}，`:341` 改 `jitter`（风控权衡项，独立常量可一键调回）
   - `OPEN_POLL_INTERVAL` 600 → 400（`:532` 循环不变）
   - `CLOSE_POLL_INTERVAL` 500 → 250（`:660` 循环不变）
4. perf 埋点 `sleep:{ms}` 名称随实际值变化，属预期，不改统计口径
5. 单测：jitter 边界；各调用点 sleep 入参区间；`openAttempts` 随新间隔的正确性

## Phase 2 — 快照校验精简（对应设计 §3.3）

1. `ResumeReader.capturePart` 增加 `first: boolean`：首段前后双快照+双遮挡断言；后续段仅截后一次（rect 比对 + `assertResumeUnobstructed`）
2. 中止语义不变：画布消失/几何变化/遮挡 → fail-loud 抛 `ResumeReadError`
3. 单测：首段 2 次/后续段 1 次快照计数；消失/遮挡中止回归；重复段补滚补拍路径回归

## Phase 3 — 回归与真机验收

1. 客户端全量相关回归（Node 测试，容器/宿主按客户端既有命令；不涉及 aid-agent-api pytest）
2. 真机验收（依赖用户提供 BOSS 账号客户机）：
   - 同场景对比单份耗时（基线按设计表区分：**均值 46.6s / P50 46.1s / P90 58.2s**，目标单份 ~37-39s）与单批总时长
   - 质量不升：suspectSeams 出现率、bottomReached=false 次数、失败率
   - 风控观察：连续筛选 30+ 份无列表刷新异常/账号受限
   - 开详情轮询观察（2026-11-10 独立评审项）：间隔 600→400ms 后重点前名义等待 1.8s→1.2s，观察是否出现「画布已出现、详情控件仍在加载」被误判为未打开而提前 Escape 重击；若出现，评估 OPEN_RECLICK_AFTER/OPEN_CLICK_ATTEMPTS 触发条件或间隔回调（评审模拟已确认该分支行为，真机是否进入该状态待观察，不要求先改代码）
3. 收尾：本计划进度表、ideas.md 状态同步、`toolDefs.ts:11` 的"约 30 秒"注释更新为实测口径
4. 部署由用户当场指示；提交关联 `文档: docs/plans/plan-boss-resume-read-speedup.md`

## 回顶优化离线对照（2026-12-12）

Windows Node v24.22.3，工作目录 `clients/boss-resume-assistant`。独立验证的 `npm run typecheck`、`npm run build:main`、`node dist/src/cli/index.js version --json` 和以下 PowerShell 定向回归均退出 0，191 通过，0 失败、跳过或取消。未跑全量。

```powershell
$suites = 'resume-reader','resume-obstruction-independent','resume-batch','resume-batch-age-filter','resume-consent','image-ops','batch-success-facts-independent','recommendation-boundary-operations','recommendation-result-boundary','operations-progress-cancel','retained-read-cleanup','independent-recovery-boundaries','age-card-filter','timing','candidate-scroll-recovery'
$tests = $suites | ForEach-Object { "dist/tests/$_.test.js" }
node --test --test-reporter=spec @tests
```

以 1.2.4 为基线，在内存中生成 360×600 视口和 360×2100 的测试长图，每格位移 60 像素。滚动、页面快照和等待使用模拟输入，PNG 编解码、分段、到底比对和拼接走客户端实现。另用单屏图测试短简历。

| 起点与故障 | 原上滚格数 | 新上滚格数 | 结果 |
|---|---|---|---|
| 已在顶部、距顶部 120 像素、单屏 | 50 | 15 | 拼接前首段与原图顶部一致 |
| 距顶部 900 像素 | 50 | 5 + 5 + 40 | 画面变化，回退后首段完整 |
| 距顶部 1200 像素，第二组滚轮未生效 | 50 | 5 + 5 + 5 + 35 | 第三帧变化，回退后首段完整 |

每两行换色时五组最终输出均与源图逐像素相同。每六行换色时，长图基线及新版同为 2120 像素高，像素摘要相同，五处接缝共多 20 像素。原有重叠匹配存在采样误差，本次不改拼接算法。以上仅为合成输入对照，不能推断实机提速或误判率。

## 接缝与输入准备离线对照（2026-12-12）

独立回归在两个包中分别执行 `npm run typecheck`。共享输入包执行 `npm run build` 和 `node --test --test-reporter=spec tests/sequence.test.mjs tests/widget-hidden-independent.test.mjs`，61 项通过。BOSS CLI 执行 `npm run build:main`、`node dist/src/cli/index.js version --json`（1.2.4）和下列定向测试，351 项通过。以上命令和 `git diff --check` 均退出 0，无跳过或取消。独立验证另覆盖 75 组姓名裁切与滚动偏移、15 组拼接对照。未跑全量或真实输入。

```powershell
$env:AID_BOSS_AUTO_CHROME = '0'
$suites = 'image-ops','resume-reader','resume-obstruction-independent','resume-batch','resume-batch-age-filter','resume-consent','detail-loaded-navigation-independent','loaded-candidate-navigation','detail-greet-executor','detail-greet-opt-in','detail-close-fallback-independent','boss-detail-greet-ops','dom-snapshot-owner-scroll','candidate-scroll-recovery','candidate-selection','candidate-selection-wiring','greet-executor','win-mouse-clicker','operations-progress-cancel','recommendation-boundary-operations','recommendation-result-boundary','batch-success-facts-independent','age-card-filter'
$tests = $suites | ForEach-Object { "dist/tests/$_.test.js" }
node --test --test-reporter=spec @tests
```

回顶阶段保留的六行色带样本在本阶段重新验证。原版输出 2120 行，接缝复核后输出 2100 行，五个回顶场景的长图或单屏图均与源图逐像素相同。测试通过 `ResumeReader.readResume`，使用客户端 PNG 编解码、比对与拼接实现。

另以 360、540、720、900 像素宽度分别生成每 1、2、3、4、5、6、9、12、15、18、24、30 行换色的图像。段高为宽度的 5/3，重叠半屏。取相邻两段调用 `findOverlap` 和 `stitchVertical`，与源图逐字节一致的样本从 37/48 变为 48/48。这组样本验证整数位移下的采样并列，不能外推为实机准确率。

候选人卡片通过 `ResumeBatchReader.locateCards` 复核。合成快照组合水平偏移 0 / 5.5、垂直偏移 0 / 7.25、五种 overflow 值和三组姓名容器矩形。旧版有 48 组未按裁切范围取点，修正后 60 组均符合预期。开详情测试另覆盖嵌套文档偏移、无交集和取整后落点越界。

通过 `WinMouseClicker.click` 调用 `performPhysicalInput`，以模拟 Win32 API 和注入的等待函数做 8 组对照。当前台与目标主窗不同时，原有激活、移动、悬停和按压合计安排 1220ms 等待。前台已匹配时为 820ms，光标也在目标时为 570ms。移动首步后取消、核验时失焦、悬停时光标被移动、目标被遮挡、页面视口变化五组均未按下，DPI 上下文和内容区引用正常释放。等待总量不含系统执行、窗口解析与页面校验耗时。

真机待验收项目包括实际卡片长姓名与省略号、不同显示缩放比例、滚动后首段与接缝、切回浏览器后的首击和用户中途接管。没有使用真实账号、桌面键鼠或实机性能数据。

## 二期预登记（本期交付后评估）

1. 拼接对齐算法升级（特征匹配）+ 滚动步长回 8 格：预期再省 2-3s/份
2. 评分耗时埋点（服务端编排层）→ 数据出来后评估评分并行化/读评流水线
