# BOSS 简历读取链路提速（一期）— 开发计划

> 关联设计：[boss-resume-read-speedup-design.md](../system/boss-resume-read-speedup-design.md)
> ideas 条目：20261110-1003（docs/ideas.md 数字员工 / 子智能体分区）
> 流程：高风险（风控敞口 + 简历读取正确性）→ 三智能体（开发 → 独立测试 → CR）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| 指针可见性 | 通用 Win32 鼠标操作期间显示高对比度定位环 | 🔧 进行中 | 离线回归与隔离窗口验证通过，源码评审无阻断项，待本地打包。 |
| 连续读取 | 处理画布与框架反向移动的像素误差，验证跨窗口尺寸续读 | ✅ 完成（2026-12-14） | 原有 2/4 因几何误判失败。修复后独立回归 329 项和 29 组额外检查通过，评审通过。真机两个视口下 2+3 份全部到底、关闭并恢复列表，另发现尾段拼接重复。 |
| 尾段拼接 | 修复最后一次滚动很短时的内容重复，核对输出高度 | ✅ 完成（2026-12-14） | 真实长图从 4831 行修正为 4208 行。5 份输出高度和 8 个接缝已核对。独立回归 333 项通过，评审无阻断项，合成图已知局限见下。 |
| 本地验收包 | 构建 BOSS 1.2.5 | ✅ 完成（2026-12-14） | 基于 8bbb9f974 隔离打包，验签、原生模块、目标 Runtime 和 ZIP 摘要通过。未安装或发布，见[打包日志](../guides/deployment/release-logs/boss.md)。 |
| 详情操作列比例 | 修复高缩放下打开简历误判 | ✅ 完成（2026-12-14） | 2 倍缩放的操作列识别通过。独立定向回归 421 项通过，额外 66 组几何检查通过，源码评审无阻断问题。 |
| 拼接接缝 | 复核零错配并列的原图重叠区域 | ✅ 完成（2026-12-12） | 合成图原有 20 行偏差已消除，48 组逐像素对照通过。 |
| 姓名可见范围 | 核对姓名和所在行的裁切 | ✅ 完成（2026-12-12） | 开详情新增 4 例从失败转通过，批量读取离线核对 60 组。 |
| 输入准备 | 核对前台和光标状态 | ✅ 完成（2026-12-12） | 8 组 CLI 输入对照通过。本阶段独立回归共 412 项通过，源码评审无阻断问题。 |
| 回顶优化 | 分组上滚并核对连续画面 | ✅ 完成（2026-12-12） | 旧实现 4 个新用例失败，改后定向 128 项通过，独立回归 191 项通过。源码评审未发现阻断问题。 |
| 真机验收 | 2 倍缩放、从顶部及滚动后读取、关闭恢复 | ✅ 完成（2026-12-14） | 两条入口均读到 2 段并确认到底，详情关闭。实际姓名裁切、连续吞滚和长批次回退率未覆盖。 |
| Phase 1 | 等待参数随机化 + 轮询间隔收紧（决策 2-7） | ✅ 完成（2026-11-10） | commit 1774adf1；新增 timing.ts jitter；定向测试 69/69 过；回归 90 文件仅 4 个基线预存失败（独立基线对照核实） |
| Phase 2 | 快照校验精简（决策 8） | ✅ 完成（2026-11-10） | commit 579ea16d；capturePart 增 first 参数，后续段仅截后单校验；定向 99/99 过；相关回归 30 文件 491 用例全绿 |
| Phase 3 | 首开慢加载、客户端回归、真机验收及本地交付 | ✅ 完成（2026-12-14） | 连读 30 份，发现 1 份接缝偏差，修复后复测末 3 份。最终独立回归 1210 通过、1 跳过。1.2.7 已在本地验包，未部署。 |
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

## 登录后真机验收（2026-12-14）

Windows 本地工作区从 `origin/master` 同步至 `740019082`，按该工作区构建 1.2.4 CLI。仅操作已登录的推荐页面，不改变筛选、不发送消息。通过 CLI 生产操作和原生会话记录脱敏几何、耗时和画面比较，在内存比较图像，不导出候选人资料。

独立离线回归设置 `AID_BOSS_AUTO_CHROME=0`。沿用上节 BOSS 23 文件命令，355 项通过。共享输入包沿用上节两文件命令并追加 `tests/keyboard.test.mjs`，66 项通过。两个包的类型检查、构建、CLI 版本检查及上述回归均退出 0，0 跳过、0 取消。额外验证 66 组比例及滚动边界。未运行全量真实桌面套件和读取进程映像的 `file-version.test.mjs`。

- 修复前，根 HTML 设备尺寸 2826×2536、CSS 尺寸 1413×1268。点击姓名约 0.5 秒后出现画布，约 1 秒后出现经历概览，操作列 570×216 一直被原宽度限制拒绝，详情未就绪。诊断限制每次只点一次卡片，未放行自动重击。离线 `openDetail` 测试复现同一错误。
- 修复后，6 张可见卡片均成功配对，6 个落点在文字内，均无裁切。批量入口 `boss_resume_batch` 限 1 份，单击一次，2.36 秒确认打开，连同额外采图和关闭共 15.80 秒。三次各上滚 5 格，画面均与上滚前一致。第一段顶部 100 行与拼接图一致，Escape 后回到列表。
- 指定姓名入口 `boss_open_detail` 打开后，主动向下滚动 5 格并核对画面已变化。`boss_resume_detail` 读取耗时 12.68 秒，不含打开和关闭。回顶后整屏画布与原首屏逐像素一致，拼接图首尾 100 行分别与初始画面和下滚后画面一致。`boss_close_detail` 关闭成功。两次均为 1548×3906、2 段、到底已确认、接缝错配率 0.04，无可疑接缝。两项计时范围不同，不作速度对比。
- 初次导航和首次指定姓名打开各有一次 `STALE_OBSERVATION`，重新观察后成功。未留存足以判定两次原因的证据，未放宽窗口守卫。未实测长姓名裁切、移动时接管、长简历从深处补足 50 格、连续丢滚轮、其他缩放和长批次。该样本不证明整张长图逐像素无误。未进行打招呼等写操作，也未打包或部署。

## 2026-12-14 连续读取与拼接复核

Windows 2 倍缩放，使用推荐页生产会话和批量读取操作，首批 2 份、续读 3 份。两个视口分别为 2826×2536、2454×1974。记录时间、画布位置与比较结果，不保存候选人资料。独立测试通过 `npm run typecheck`、`node dist/src/cli/index.js version --json` 和 `node --test --test-reporter=spec` 定向回归（21 文件 329 项），另验证 29 组几何、遮挡、兼容与像素对照。退出码均为 0。

- 画布修复后、尾段修复前，首批 32.573 秒，续读 50.856 秒，合计 83.429 秒，含额外验收截图，不含调整窗口和最终离线核对。5 份不重复，滚动列表一次，5 次关闭，列表滚动位置和窗口尺寸还原。5 份都在 3 组上滚后结束回顶，确认到底。第 2 份首尾正确但中间重复，见设计文档。
- 34 次滚轮调用累计 29.848 秒，5 次打开点击 4.799 秒，生产截图 5.342 秒。按固定等待和取值范围，回顶重绘等待共 10 至 11 秒，下滚与到底确认共 12 至 13.4 秒。其余包含页面打开、快照、关闭、拼接与验收开销。没有证据说明可以安全缩短重绘和确认等待，保留原参数。
- 首次窗口观测失效未稳定复现。追加 10 次后台只读检查，内容区与页面尺寸一致。未证明切回前台的瞬间总是稳定，不增加盲重试或放宽窗口守卫。
- 尾段修复后的真机复核分两轮。原窗口首张未打开，列表有 333 像素偏移，未复现 `STALE_OBSERVATION`，原因未确认。之后两份成功。恢复列表后补读首张，缩小窗口再续读两份。累计 6 次尝试、5 次成功，不能算作连续 5 次首开成功。未改变自动重试策略。
- 5 份长图高度分别为 3904、4208、4980、2144 和 4240 像素，均等于首段高度加末帧画布内层纵坐标。原 4831 行的长图改为 4208 行，两处重叠 789 行和 2371 行。全部 8 处接缝在上下 12 行内做亮度采样对照，均在所选行取得最小差值。逐份确认到底、首尾各 100 行与原截图一致，最后一次关闭后列表回顶、窗口恢复。只在合成图上做整图逐像素比对。未发消息、修改筛选或业务记录。

- 尾段版本 `npm run build:main`、4 文件 128 项自测通过。独立重复上述 21 文件 333 项回归、类型和入口检查，均退出 0，无跳过。额外 31 组常规和短尾合成图中 30 组精确还原。1548×2456 的每 17 行换色、平移 1326 行合成图在新旧版中均误判为重叠 1763 行，正确值为 1130，错配率 0.41 会触发现有警告。9 组纯色与 18 组周期图未见新增大幅扩大重叠。未做全仓测试。

## 第三阶段补充验收（2026-12-14）

首开修复后首批 3 份均一次点击打开，2 份先出现画布再出现完整详情，未提前关闭。用末帧位置交叉检查发现 1 份疑似重复 1622 行，已停止该轮验收。独立合成图只在画布外改变内容，整页大小变化 53876 字节，原管线输出 2465 行，正确为 1972 行。补充重复段回归后重新验收。

首组规则图案在静态背景下也有旧版接缝误差，不能把全部行差归因于背景。改用 760×1264、位移 708 的非周期色块对照，静态背景还原 1972 行，画布外变化 53515 字节时输出 2894 行，末段错配率 0.28，未触发 0.35 告警。

改后两种背景均输出 1972 行，与源图逐像素相同。新旧实现对照还发现补滚确认取图时取消可误报成功，已补取消检查。带有效引用的卡片完全消失仍按原逻辑中止当前批次，防止操作其他人。20 行规则色带的合成图仍可出现旧算法错位且不告警，不能用接缝告警数代替完整性校验。

Windows Node 24，工作目录 `clients/boss-resume-assistant`，`AID_BOSS_AUTO_CHROME=0`。最终 `npm run build:main` 和 9 个文件定向测试 224 项通过。独立核对 95 份源码测试与 dist 一一对应，逐文件 `node --test --test-reporter=tap dist/tests/<文件名>.test.js`，6 并发、每份 90 秒上限，全部退出 0。1203 通过，0 失败，1 跳过（未设置 AID_WIN32_REAL_INPUT 的独立真实键鼠夹具）。两份 MCP 测试均通过。独立 26 组 PNG 对照、`npm run typecheck`、`node dist/src/cli/index.js version --json` 和 `git diff --check` 均退出 0。复核两个入口的等待、重试、分段确认、取消和清理，未发现新增阻断问题。

第三阶段长批采用 2826×2536 视口、2 倍缩放，每批 3 份，共 10 批。工作区构建运行期间只增加了取消检查，该次未取消，最终取消路径另做独立测试。10 批用时 555.413 秒，按 30 份摊分为 18.514 秒。单份从打开至发出关闭的均值 16.914 秒、中位数 17.040 秒、P90 19.602 秒。单批均值 55.541 秒，中位数 54.080 秒，P90 61.448 秒。统计不含批后图像核对。与历史生产 trace 设备及样本不同，不计算同比提升比例。

30 个不同姓名，30 次首击打开和关闭，25 份出现过画布先就绪，0 重击，0 失败，全部确认到底。列表滚动 7 次后还原。82 段，首尾各 100 行核对一致，0 接缝告警。29 份高度与末段位移一致。第 28 份多 1541 行，见设计 §3.10。1.2.6 作为本地中间包，修复后再交付。

### 第 28 份复核

从同一推荐列表续读最后 3 份，用同一组内存截图同时运行提交 `e2f0a46dd` 的旧拼接和扩大搜索后的拼接。列表已恢复。位置 28 的末缝由 292 行改为 1833 行，亮度抽样平均绝对差从 22.18 降至 0.014，附近其他偏移的最小差为 7.839。长图从 7953 行修正为 6412 行，与实际位移一致。位置 29 和 30 分别为 2224 和 3564 行，前后相同。3 份均确认到底，首尾一致。此轮没有复跑前 27 份，也没有把截图或身份信息存入仓库。

后续独立合成图检查发现少数 20 行色带出现两个抽样零错配位置。最后补充仅针对这种并列的原图逐字节核对；真机第 28 份的重叠结果在该修订之前已验证。未用最终安装包重读全部 30 份。不能从一次真机样本推断所有页面状态、设备或账号表现。

最终开发构建和 9 文件定向回归 231 项通过。独立回归沿用本节 95 文件逐个限时命令，1210 通过、0 失败、0 超时、1 个真实键鼠夹具跳过。类型、版本及差异检查退出 0。扩展合成对照 92 组逐像素一致，24 组纯色与 18 组周期图保持基线结果。按第 28 份重建的 3 组样本均恢复 1833 行重叠。7 段内存搜索与拼接（不含 PNG 编解码）在 17 行、20 行色带和稀疏文字上分别用时 308、289、781 毫秒。复核搜索范围、提前排除条件、并列与整屏处理，未见新增阻断项。

本地交付 1.2.7。按打包手册先执行 `release-batch.ps1 -Component Boss -BossVersion 1.2.7 -TargetRuntimeResources <本机Runtime资源目录> -Plan`，再移除 `-Plan` 构建，均退出 0。交付包的源码提交为 `efca1a49c`。离线验签、原生模块加载、Runtime 0.2.25 兼容性和 ZIP SHA-256 通过。解包后 `ResumeReader.js`、`ResumeBatchReader.js`、`imageOps.js`、`toolDefs.js` 的 SHA-256 与通过测试的工作区构建一致。版本仅覆盖隔离副本，源码版本号不变。见[打包日志](../guides/deployment/release-logs/boss.md)。

### 1.2.7 隔离安装与异常处理补验（2026-12-14）

在 Windows 本机使用已安装 Runtime 0.2.25 自带的 Node、PluginStore、公开信任配置和 probePlugin，将交付的签名包导入空的临时运行目录。安装后就绪，禁用后无法解析或启动，重新启用并重建插件存储实例后仍可核验执行入口。只读诊断通过，版本为 1.2.7，声明 25 个工具。随后卸载并清理临时目录，退出 0。没有替换日常插件、操作桌面安装界面、重启日常 Runtime 或执行安装后的批量业务读取。

设置 `AID_BOSS_AUTO_CHROME=0` 和 `AID_WIN32_REAL_INPUT=0`，分别在共享输入和 BOSS 客户端目录执行以下定向测试，退出码均为 0。66 项和 82 项通过，无跳过。BOSS 的 82 项属于前述全量回归的子集。

```powershell
node --test --test-reporter=tap tests/sequence.test.mjs tests/keyboard.test.mjs tests/widget-hidden-independent.test.mjs
node --test --test-reporter=tap dist/tests/win-mouse-clicker.test.js dist/tests/widget-hidden-recovery.test.js dist/tests/widget-hidden-recovery-independent.test.js dist/tests/independent-recovery-boundaries.test.js dist/tests/visual-recovery.test.js dist/tests/browser-page-recovery.test.js dist/tests/operations-progress-cancel.test.js
```

这些测试覆盖视口、前台或焦点变化时的拒绝、取消及异常恢复。检查本机当日可用的 Runtime 日志，未找到与历史两次 `STALE_OBSERVATION` 对应的事件。两次具体原因仍未确认。此项验证没有评估平台识别效果。

## Win32 鼠标位置提示验收（2026-12-14）

Windows Node 24，使用共享输入包的实际 Win32 绑定，在本进程创建无焦点的白色及深灰色测试窗，按 192 DPI 读取两处标记的横向像素。定位环可见外径 93 个设备像素，中心保持测试窗底色，黄色和深色描边可辨。窗口命中检查在中心及彩色边缘均返回下层测试窗，前台句柄未改变。移位后旧位置还原，关闭后新位置还原，额外 50 次创建与关闭前后进程 GDI 和 USER 对象计数一致。

用同一测试窗和真实圆环驱动共享输入序列，替换实际键鼠投递与光标读写，覆盖移动、已在目标位置、拖动、滚轮、点击后键入、取消和光标偏移 7 种场景。最后两种拒绝投递，键入前已移除圆环。未在业务页面投递真实输入，不改变系统指针或 Windows 设置。

独立验证时关闭两个真实输入开关。共享包执行 `npm run typecheck`、`npm run build`、`node --test --test-reporter=tap tests/*.test.mjs tests/real/*.test.mjs`，82 项通过、真实输入 1 项跳过。BOSS 执行 `npm run typecheck`、`npm run build:main`、`node dist/src/cli/index.js version --json` 和上述 95 文件限时回归，1210 项通过、真实 Chrome 输入 1 项跳过。另做模拟串联的 7 组基准与 140 组对照，覆盖不同缩放、显示故障和取消，输入调用及等待记录保持一致。全部命令退出 0。源码评审核对了图层资源释放、失败隔离和鼠标阶段生命周期。

## 二期预登记（本期交付后评估）

1. 拼接对齐算法升级（特征匹配）+ 滚动步长回 8 格：预期再省 2-3s/份
2. 评分耗时埋点（服务端编排层）→ 数据出来后评估评分并行化/读评流水线
