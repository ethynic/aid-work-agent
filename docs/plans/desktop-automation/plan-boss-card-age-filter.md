# BOSS 年龄筛选改为点击候选人前按卡片年龄匹配（开发计划）

## 开发进度

| 阶段 | 内容 | 状态 | 完成记录 |
|------|------|------|---------|
| Phase 1 | 方案定稿与计划文档 | ✅ 完成（2026-12-05） | 按能力上报门禁，不新造版本门禁 |
| Phase 2 | CLI（插件 1.2.2）：`boss_filter(age)` 前置拒绝、`boss_filter_options` 声明、续筛工具支持 `age` | ✅ 完成（2026-12-05） | CLI 全量 1196 通过；独立审查无 P0/P1，P2 与 nit 已修 |
| Phase 3 | 服务端：能力门禁、`prepare_next` 继承 `age`、工具文案 | ✅ 完成（2026-12-05） | `tests/unit/local_tools/` 等 1284 通过；CR 无阻断项 |
| Phase 4 | 独立测试与审查（含旧插件兼容组合） | ✅ 完成（2026-12-05） | 已交付 1.2.1 实包核对通过；PG 集成 81 通过；真机验收未做 |
| Phase 5 | 打包 1.2.2、登记打包日志、合并 master | ✅ 完成（2026-12-05） | 批次 `AID-Work-BOSS-1.2.2-20261205-181621` 验包通过；打包日志已登记；按用户指示合并 master |
| Phase 6 | 重新打包 1.2.3：更换发行 ID，可在已装 12-04 中间包的机器上覆盖安装 | ✅ 完成（2026-12-09） | 批次 `AID-Work-BOSS-1.2.3-20261209-095747` 验包通过，打包日志已登记；真机验收待做 |
| Phase 7 | 源码版本号升至 1.2.3，合并 master | ✅ 完成（2026-12-09） | `package.json` 与 `package-lock.json` 根版本同步为 1.2.3；按用户指示合并 master 并推送，本地 master 同步 |
| Phase 8 | 服务端修正：显式 `min: null` 归一化；能力未确认时停止并告知，不引导丢弃年龄条件；登记信任根运行前提 | ✅ 完成（2026-12-09） | 独立验证 `tests/unit/local_tools` 及相邻回归共 1283 通过，无 P0–P2；已随年龄条件路由修复合并 master；生产信任根已配置，本修正未发布生产，真机验收待做 |
| Phase 9 | 生产复测缺陷：职位年龄要求被当成 VIP 页面筛选丢弃 | ✅ 完成（2026-12-09） | 单元 1912 通过、PG 集成 101 通过，采纳审查意见后复跑 1256 通过；独立测试与独立审查通过，无 P0–P1；按用户指示合并 master，生产未发布，真机验收待做 |
| Phase 10 | 生产复测缺陷：带年龄条件的续筛在识别前被证明中断 | ✅ 完成（2026-12-09） | 单测与 PG 集成先复现生产同款错误码后转绿；独立测试、独立审查通过（无 P0–P2）；按用户指示合并 master，生产未发布 |
| Phase 11 | 插件 1.2.4：面向模型的文案去掉「年龄滑块」并写明年龄条件必须传；会员识别失败带分项诊断 | ✅ 完成（2026-12-09） | 插件全量 1157 通过（1 跳过），独立测试与审查通过，无阻断项；批次 `AID-Work-BOSS-1.2.4-20261209-150139` 离线验签通过，已发布 agent2（sequence 15）；目标 Runtime 验包与真机验收未做 |

## 背景与目标

BOSS 直聘「推荐牛人」页的年龄筛选控件是双端可拖动的横向滑块。CLI 用真实鼠标拖动滑块精确定位，容易失败，页面改版换控件后也会整体失效。

目标：

1. 插件不再操作页面年龄滑块。
2. 年龄筛选改为在点击候选人卡片进入详情页**之前**完成：设置了年龄条件时，先读取列表卡片上的年龄，符合才点击；未设置年龄条件时直接点击。

## 已知前提

- 列表卡片的 `cardInfo.base_info` 形如 `28岁 | 5年 | 本科`（`LoadedCandidateNavigation.ts` 的 `loadedCandidates` 已提取）。
- 批量读取（`ResumeBatchReader.readBatch`）每轮点击前都会重新采集 `loadedCandidates`。

## 2026-12-04 首版（b660b5d6f）的问题

首版只在插件侧把年龄滑块「跳过并继续」，未核对服务端契约，合并前核对发现三处不成立：

1. 服务端 `BossFilterTool._map_terminal` 只接受 `skipped_filters[].reason ∈ {non_vip, paywall}`，且只要有跳过项就要求账号为非 VIP。首版回执的 `reason: "disabled"` 会被改写为 `EXECUTION_UNKNOWN`（禁止自动重试）。
2. `resume_continuation.prepare_next` 只从可信历史重建 `continue_from / limit / exclude_names / expected_job_name`，不带 `age`；模型传给 `boss_resume_next` 的 `age` 也被丢弃。续筛批次实际没有年龄过滤。
3. 服务端会把 `age` 原样下发给不认识该参数的旧插件，年龄条件不生效而简历照读、照计费。

## 2026-12-09 生产复测：带年龄条件的续筛中断

现象（`tr_runner_1c16aa79b5d84c07b613991977779163`）：首批 `boss_resume_batch`（`age.max=35`）正常；随后的 `boss_resume_next` 在设备上读取成功（3 份，按年龄跳过 8 人），服务端在识别计费前抛出 `LOCAL_RESUME_CONTINUATION_PROOF_INVALID`，任务中断并要求用户确认。

原因：`prepare_next`（派发）把继承的 `age` 写进续筛参数，而设备读完后的续筛证明 `resume_next_proof.continuation_arguments`（识别计费前授权、恢复、停稳接续、旧执行收敛四个入口共用）重算参数时没有带 `age`。证明按参数严格比较，两者必然不等。此前未暴露：生产在配置插件信任根之前，年龄参数一律被能力门禁拦下，没有真正走到带年龄的续筛。

影响：中断发生在模型调用发起之前，该批简历未识别、未入库、未产生识别费用；首批已正常入库。修复发布前，任何带年龄条件的续筛都会这样中断。

修复：两处共用 `resume_continuation.inherited_age`，只从父调用的可信参数继承 `age`。证明的严格性不变（保存的 `age` 与父调用不一致仍拒绝），不新增门禁，不涉及配置与插件，只需发布服务端。

## 设计

### 契约原则

- 遵守[后端规范「Runtime / CLI 服务端升级兼容」](../../../.claude/rules/backend_dev.md#runtime--cli-服务端升级兼容)：新功能经能力上报协商按需启用，不新造版本门禁，不强制升级。
- 能力证据只用两处已有机制：
  - `boss_filter_options` 回执的 `supported_fields`（扩展筛选的既有能力探查）；
  - 设备心跳里已验签的插件清单（`load_device_tools`，用法同 `weixin_tracking.py`）。
- 页面滑块实现（`FilterSetter.setAge` 等）保留不删，入口拒绝后不可达；待真机稳定后可单独清理。

### CLI（插件 1.2.2，`clients/boss-resume-assistant`）

1. `boss_filter` 携带有效 `age`：在连接页面之前返回结构化失败（`INVALID_ARGUMENT` / `effect=none`，形态同零输入回执），文案引导到 `boss_resume_batch` / `boss_resume_next` 传 `age`。其余条件一并不执行，由调用方去掉 `age` 后重试。
2. `boss_filter_options`：`supported_fields` 去掉 `age`；`hint` 与年龄行的可读文案改为说明年龄改在续筛工具里传。
3. `boss_resume_batch` / `boss_resume_next` 新增可选 `age: {min?, max?}`（16–80 整数，`max: null` 表示不限上限，至少提供一端）。
4. 点击前匹配（`ResumeBatchReader.readBatch`）：设置了 `age` 时，卡片年龄不在范围内的直接记入已处理并跳过，不点击、不为其滚动；卡片上解析不到年龄同样跳过。回执带 `skipped_by_age` 计数。
5. CLI 的 `continuation.arguments` 带上 `age`，供直接使用 CLI 的续筛沿用。

### 服务端

1. `boss_filter(age)`：新插件的探查结果 `supported_fields` 不含 `age`，命中既有探查门禁，返回 `FILTER_CAPABILITY_REQUIRED`；为此单独给出文案——去掉 `age` 重新设置其余筛选，年龄改在 `boss_resume_batch` 传。旧插件探查仍含 `age`，照旧走滑块，`_map_terminal` 不变。
2. `boss_resume_batch` 新增可选 `age`（`BossCardAgeRangeInput`）。下发前核对设备已验签清单中 `boss_resume_batch` 的 `inputSchema.properties` 含 `age`；未声明时返回 `FILTER_CAPABILITY_REQUIRED` / `effect=none`，不下发、不读取。旧插件与无清单设备因此不会收到该参数。
3. `boss_resume_next` 不向模型开放 `age`；`prepare_next` 从上一步调用的可信参数继承 `age`，设备读完后的续筛证明（`continuation_arguments`）按同一口径复算。
4. 工具描述改为按可观察事实表述的双路径说明，不写版本号。

### 兼容矩阵

| 组合 | `boss_filter(age)` | `boss_resume_batch(age)` | `boss_resume_next` |
|------|--------------------|--------------------------|--------------------|
| 旧插件 + 新服务端 | 探查含 `age`，走滑块，行为不变 | 清单未声明，下发前明确失败 | 可信历史无 `age`，行为不变 |
| 新插件 + 新服务端 | 探查不含 `age`，明确失败并引导 | 清单已声明，正常下发 | 继承首批 `age` |
| 新插件 + 旧服务端 | 旧服务端同一条探查门禁同样拒绝 | 旧服务端无门禁，原样下发，首批生效 | 旧服务端不带 `age`，续筛批次不按年龄过滤 |

「新插件 + 旧服务端」的续筛批次不按年龄过滤是已知局限：应先升级服务端再分发插件。

## 2026-12-09 生产复测：年龄条件被服务端拦下

复测 trace `tr_runner_9723f2fbe01e449e96399df64be1647a`（插件 1.2.3）：模型按职位库带了 `age`，两次被服务端在派发前拒绝，随后按拒绝文案去掉 `age` 重试成功，续筛继承「无年龄」，共读了 18 份未按年龄过滤的简历。

1. **运行前提：服务端信任根，生产未配置。** 能力门禁读取设备心跳写入的已验签清单投影，验签用的信任文件由 `agent_runner.plugin_trust_roots` 指定。默认值只对 `aid-network2`（agent2）生效；生产（`aid-network`）与 agent3（`aid-network3`）须在服务器 `.env` 显式配置，否则对任何插件版本都返回 `FILTER_CAPABILITY_REQUIRED`：

   ```dotenv
   AGENT_RUNNER_PLUGIN_TRUST_ROOTS=/app/configs/runtime-plugin-trust/acceptance-roots.json
   ```

   修改 `.env` 后执行 `bash deploy/agent_update.sh recreate` 重建容器（`docker restart` 不会重读 env），设备下一次心跳后生效。该项同时启用企微、微信、浏览器插件的签名清单机制，agent2 自 2026-11-20 起一直开启。
2. **校验器不对称。** `{"min": null, "max": 40}` 被拒，`{"min": 25, "max": null}` 却被接受。修正为显式 `min: null` 与不传等同，下发前去掉 `min`（插件侧 `age.min` 不接受 null）。
3. **拒绝文案引导丢条件。** 原文案「可去掉 age 继续读取」使模型读入范围外简历并按份计费；「改在 boss_filter 传」在新插件上与探查门禁互相推。修正为只有探查 `supported_fields` 含 `age`（页面滑块设备）才指向 `boss_filter`，否则要求停下来告知用户，不得去掉 `age` 继续读取。

本节修正不是年龄筛选生效的前提。用与生产一致的代码（`proxy_tool.py` 哈希 `4da473c3`）、仓库内信任文件和 1.2.3 真实签名包离线模拟：只配置信任根、不发本修正时，门禁放行，`{"max": 40}` 正常下发；`{"min": null, "max": 40}` 仍会被入参校验拒绝，模型需去掉 `min` 重试一次（2026-12-09 复测中模型 2 秒内自行重试成功）。

## 2026-12-09 生产复测：职位年龄要求未生效

现象：用户让智能体「帮我筛选简历」，只回答了职位、数量、模式三个问题，年龄来自职位库。`tr_runner_eb5208ec959342bcb03924a329285323` 读入 6 份，全部未按年龄筛选，回复称「页面上的年龄滑块没法用，所以这次没有按年龄过滤」。

同一 VIP 账号、同一职位当天 4 次运行，规律一致：

| 时间 | 插件识别会员 | 职位默认年龄 | 是否传给 `boss_resume_batch` |
|------|--------------|--------------|------------------------------|
| 13:14 | 识别为 VIP | 35 岁以内 | 传了 |
| 13:28 | 未识别（未知） | 38 岁以内 | 没传 |
| 13:38 | 识别为 VIP | 35 岁以内 | 传了 |
| 13:45 | 未识别（未知） | 20–40 岁 | 没传 |

原因（按触发顺序）：

1. **触发点：插件会员识别不稳定。** 同一 VIP 账号 4 次探查漏判 2 次。识别逻辑要求在 iframe 内按严格几何条件观察到头像下方的 VIP 徽标，漏判当时返回「已定位导航头像，但未观察到可靠会员状态」。漏判原因需拿到当时的页面结构才能定位，本节不下结论。
2. **服务端仍把年龄归在 VIP 页面筛选。** `boss_jobs_list` 的 `filter_defaults.vip.age`、探查 `rows` 里的年龄行都在 VIP 分组。会员报未知时，模型按「匹配不到的条件忽略并告知」把年龄和其它 VIP 条件一起放弃，而新插件的年龄筛选并不依赖会员权益。
3. **指引未同步。** 提示词仍写「年龄范围用 age（传给 boss_filter）」，工具描述把 `age` 写成「可选」，没有「有年龄条件必须生效」的规则。年龄功能上线时只改了工具，这几处未同步。

修正（服务端，兼容已装的 1.2.3，只需发布服务端）：

- 提示词新增规则：年龄条件必须生效，不属于页面筛选，不受会员状态影响；探查 `supported_fields` 不含 `age` 时在首批 `boss_resume_batch` 传 `age`，续筛自动沿用，含 `age` 的旧插件才在 `boss_filter` 传。删除「年龄范围用 age」的旧指引。
- `_job_filter_defaults` 把年龄投影为顶层 `filter_defaults.age`，不再放进 `vip`。职位库存储结构（`job_requirements.vip_filters.age`）不变。
- `boss_filter`、`boss_filter_options`、`boss_jobs_list`、`boss_resume_batch` 的描述改为「有年龄条件必须传 `age`、与会员状态无关」，去掉「页面滑块」说法。
- 提示词变更后按既有约定刷新 `tests/fixtures/agent_runner_master_v1` 冻结快照。发布前受理、发布后才恢复的任务会被拒绝恢复（`RECOVERY_PROFILE_CHANGED`），需重新发起。

验证：用与生产相同的模型（`deepseek-flash`）回放事故现场到 `boss_filter` 为止的真实工具返回，让模型给出下一步，各 8 次：旧文案 7 次不带 `age`，新文案 8 次全部带上职位默认年龄。会员识别成功的回放下，新文案 6 次全部带上 `age`。该模拟未包含 Runner 运行期附加上下文，也不能替代真机验收。

遗留：已交付的旧插件（探查 `supported_fields` 含 `age`）遇到会员未知或非 VIP 时，年龄仍按 VIP 页面条件被跳过，模型按 `skipped_filters` 如实告知，服务端文案无法单方面解决。插件侧残留（会员识别漏判无诊断信息，`hint` 与 `readable_lines` 仍写「页面年龄滑块」）在插件 1.2.4 处理，见打包日志；探查 `rows` 继续保留年龄行（服务端校验依赖该结构）。

## 验证

- CLI 单测：年龄拒绝不连 Chrome；`supported_fields` 不含 `age`；点击前匹配（命中、未命中、无年龄、未设置条件）；续筛参数带 `age`。
- 服务端单测：探查门禁新旧两种回执；能力门禁声明与未声明两种设备；`prepare_next` 继承与不继承；`age` 入参校验。
- 年龄路由：职位默认年龄投影在 VIP 分组之外；提示词与工具描述含「年龄条件必须生效、不受会员状态影响」，且不再出现「滑块」。
- 续筛证明：父批带与不带 `age` 两种情况下，派发参数与证明结果一致；保存的 `age` 与父调用不一致时拒绝。真实 PostgreSQL 下按派发口径绑定设备调用后，恢复证明能找回原绑定。
- 回归：`tests/unit/local_tools/` 下 boss 与续筛相关用例；CLI 全量测试。
- 旧插件组合：用已交付的 1.2.1 构建核对其清单（`boss_resume_batch` 无 `age`、`boss_filter_options` 的 `supported_fields` 含 `age`），不以下发参数变更。
- 真机：卡片年龄解析与跳过行为需在已登录 BOSS 的客户机上验收，本轮自动化不覆盖。

## 不在本计划范围

- 删除 `FilterSetter` 的滑块实现。
- 原方案未覆盖定向打招呼与单份详情读取。2026-12-15 [卡片普通筛选计划](plan-boss-card-activity-filter.md)补充立即模式的 `boss_open_detail` 点击前检查，`boss_resume_detail` 仍只读已打开的详情，人工点名操作不变。
