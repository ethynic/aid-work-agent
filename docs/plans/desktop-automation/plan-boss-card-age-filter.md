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
| Phase 8 | 服务端修正：显式 `min: null` 归一化；能力未确认时停止并告知，不引导丢弃年龄条件；登记信任根运行前提 | ✅ 完成（2026-12-09） | 独立验证 `tests/unit/local_tools` 及相邻回归共 1283 通过，无 P0–P2；分支 `fix/boss-age-gate-server` 已推送，未合并 master；生产信任根待配置，真机验收待做 |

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
3. `boss_resume_next` 不向模型开放 `age`；`prepare_next` 从上一步调用的可信参数继承 `age`。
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

## 验证

- CLI 单测：年龄拒绝不连 Chrome；`supported_fields` 不含 `age`；点击前匹配（命中、未命中、无年龄、未设置条件）；续筛参数带 `age`。
- 服务端单测：探查门禁新旧两种回执；能力门禁声明与未声明两种设备；`prepare_next` 继承与不继承；`age` 入参校验。
- 回归：`tests/unit/local_tools/` 下 boss 与续筛相关用例；CLI 全量测试。
- 旧插件组合：用已交付的 1.2.1 构建核对其清单（`boss_resume_batch` 无 `age`、`boss_filter_options` 的 `supported_fields` 含 `age`），不以下发参数变更。
- 真机：卡片年龄解析与跳过行为需在已登录 BOSS 的客户机上验收，本轮自动化不覆盖。

## 不在本计划范围

- 删除 `FilterSetter` 的滑块实现。
- 打招呼（`boss_greet`）与单份详情读取（`boss_open_detail` / `boss_resume_detail`）的年龄过滤，二者按姓名定向，不经过列表筛选。
