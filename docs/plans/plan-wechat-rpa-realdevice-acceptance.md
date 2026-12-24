# wechat_rpa 真机验收测试用例（lan-72 双实例）

> **依据**：[wechat_rpa 渠道接入设计 V1.1](../design/weixin/wechat-rpa-channel-design.md) §12 Phase 1 验收清单（真机可执行子集）。
> **环境**：lan-72 wx1（小团长，绑定 chan_e31060b29e6f，agent2 租户 tenant_1dc997a1806b，群「智能体测试」57383926156@chatroom）+ wx2（高方，发送驱动）。
> **驱动**：72 上 `wechat-selkies/wx2_send.sh "<群名>" "<文本>"`（wx2 desktop API RPA 敲入）。
> **断言**：agent2 库（channel_messages / wechat_rpa_outbound / chat_records / channel_message_dedup）+ 72 连接器日志。
> **首轮执行**：2026-12-24 09:00-11:00（真机调优 + 验收，执行人 Claude）。

## 已修复的阻塞 bug（本轮真机发现，修复均已合并 master）

| # | 症状 | 根因 | 修复 |
|---|------|------|------|
| B1 | 群聊回复 @机器人自己 而非提问者 | at_self 直答路径把 `@小团长 你好` 原样传 LLM，回复回显 @机器人；render_reply 见 `@` 开头跳过补前缀 | 剥离自身 @提及（问题+回复两侧），统一补 @提问者（aa4f2f580） |
| B2 | 回复延迟 ~1.5 分钟 | 出站轮询 60s + 平台下发的 poll_interval_sec 未注入 sender（配置断链） | 断链修复 + 绑定配置 poll_interval_sec=10 + .env 兜底（aa4f2f580） |
| B3 | 第二次发送起「search box not found」极速失败 | 搜一搜弹窗（WeChatAppEx）搜索后残留持焦点，主窗口 a11y 树间歇清空（实测最长 37s+） | 发送前/搜索后按 app_id 关弹窗；窗口选择优先 app_id=wechat；定位重试 3 次（3015b540a） |
| B4 | 非 @ 消息全部不判定不回复（09:57 TC-02 首轮卡死） | `fetch_window_messages` 位置索引 r[2] 踩 DictCursor（dict 行）KeyError，合并窗口判定任务异常（第 5 处同类陷阱漏网） | 列名取值 + tuple 兜底 + 3 例回归单测（82448e7c1） |
| B5 | 过期出站照常敲入群（TC-07 两轮失败） | ① `extract(epoch from expire_at)` 按 UTC 解释 naive timestamp（+8h 永不过期）；② 下发字符串后连接器容器 TZ=UTC 再歪 8h；③ 手工数据 outbound_id≠id 顶死游标 | 三段修复：`_expire_epoch` 进程内转绝对 epoch（0cbf97060）+ 游标恒以 serial id 推进（a6f2920ff）+ 重置连接器 state.db 游标自救 |

## 用例

### TC-01 @ 直答回复口径（设计 §6.2）
- **步骤**：wx2 群内发 `@小团长 你好`
- **预期**：回复以 `@高方` + U+2005 开头；at_self 短路（judge_reason=at_self，0 判定积分）；全程 <60s
- **结果**：✅ 通过（09:53 轮）——回复 `@高方 您好～…`；入站 09:53:15 → 发出 09:53:50（35s，其中轮询 ≤10s + RPA 敲入 ~29s）；修复前两轮（09:04/09:24）回复为 `@小团长 …`（B1 复现→修复验证通过）

### TC-02 LLM 业务判定触发（设计 §6.1）
- **步骤**：wx2 发非 @ 业务消息 `这款鞋子多少钱`
- **预期**：合并窗口 30s 到期判定 triggered=true；回复 @高方；判定 LLM 独立落账 source_type=wechat_rpa_trigger
- **结果**：✅ 通过（第二轮，修复 B4 后）——首轮（09:57）暴露 **B4：`fetch_window_messages` DictCursor KeyError（r[2] 位置索引）→ 合并窗口判定任务异常，非 @ 消息全部不判定不回复**（82448e7c1 修复+3 例回归单测）；复测（鞋子有什么尺码）triggered=true、回复 `@高方 …尺码…`、wechat_rpa_trigger 落账（226 tokens，量级小舍入 0.00）、全程 75s（30s 窗口+判定 32s+投递+敲入）

### TC-03 LLM 非业务不触发（设计 §6.1）
- **步骤**：wx2 发纯寒暄 `哈哈哈哈`（无 @）
- **预期**：triggered=false；不回复；审计落 chat_records（source_type=wechat_rpa_audit，0 积分）
- **结果**：✅ 通过——metadata triggered=false / judge_reason=llm_not_business（纯寒暄）；channel_messages 无 assistant 回复；审计记录落库

### TC-04 敏感词转人工草稿（设计 §6.3）
- **步骤**：wx2 发 `我要退款`（无 @）
- **预期**：判定触发后敏感词命中 → outbound metadata.draft=true，不出群；answer=draft_sensitive
- **结果**：✅ 通过——outbound status=pending 且 metadata.draft=true（草稿态），群内无回复；草稿经管理后台「确认发送」后才出队（闭环走查人工执行）

### TC-05 同群合并窗口（设计 §6.4）
- **步骤**：wx2 于 30s 内连发 2 条非 @ 消息（`在吗` / `有优惠吗`）
- **预期**：窗口内消息合并为一次判定/一次回答；单条回复覆盖两问
- **结果**：✅ 通过——两条 user 消息 triggered=true（同一 judge_reason），仅 1 条 outbound；回复 @高方 涵盖两问

### TC-06 入站幂等重放（设计 §5.4）
- **步骤**：取已入库消息的 client_msg_id，携带连接器 token 重放 POST /api/channels/wechat_rpa/inbound/{bind_id}（同 batch 内容）
- **预期**：响应 duplicates≥1、accepted 不含该条；channel_messages / channel_message_dedup 无新增行；不触发新回答
- **结果**：✅ 通过——重放响应 `{"accepted": [], "duplicates": 1, ...}`；DB 无新增；无新 outbound（Redis SETNX 预检 + channel_message_dedup DB 主键双防线均生效）

### TC-07 出站过期放弃（设计 §6.2 REPLY_EXPIRE_SEC）
- **步骤**：DB 插入一条 expire_at 已过期的 pending outbound
- **预期**：连接器轮询拾取后 ACK expired；status=expired；不敲入微信
- **结果**：✅ 通过（第三轮，B5 三段修复后）——**首轮 900001 被正常敲入群（时区错位 bug 实锤）；二轮 900002 再次照发（连接器容器 TZ=UTC）；修复后 900003 于 ~40s 内 ACK expired（error="expire_at passed"），未敲入**。副作用登记：两轮失败消息已落群（测试群，可忽略）；手工大号 outbound_id 曾顶死游标（已重置 + 代码加固）

### TC-08 风控熔断抑制（设计 §8.1）
- **步骤**：`open_circuit()`（api 容器内产品函数）开熔断 → wx2 发触发消息 → 删键恢复 → 再发消息验证
- **预期**：入站照常落库，回答照常生成，但出站不发送且 metadata 标注 suppressed_rate_limit；恢复后正常回复
- **结果**：✅ 通过——熔断期消息 answer=suppressed_rate_limit、outbound status=suppressed（连接器轮询不可见，群无回复）；删键后恢复消息正常回复 `@高方 …` 并 sent（10:22:37）

### TC-09 连接器离线告警（M5）
- **步骤**：停 wx1 连接器容器（10:23:49）→ 观察 wrc_alert:summary → 重启（10:29:57）→ 验证恢复
- **预期**：离线告警进 wrc_alert:summary（健康页数据源）；恢复后告警清除
- **结果**：✅ 通过——10:29:30 扫描出现 `connector_offline: heartbeat_miss_3`（停机 10:23:49 + 3×60s 陈旧 + 连续 3 次扫描 ≈ 5.7 分钟，符合阈值设计）；重启后 10:30:34 扫描清除（hb_miss 归零，~37s）；通知触达依赖租户 notifications.enabled 双闸门（未配置通知渠道，属部署项非缺陷）

### TC-10 回复自环防护（双层拦截）
- **步骤**：观察每轮回复落群后是否引发新回复（机器人消息被监控器读回）
- **预期**：连接器 self_message 拦截 + 平台 coarse_filter 双层；无循环回复
- **结果**：✅ 通过（全天数据核实）——7 条 assistant 回复落群后均无自引发 inbound/outbound；channel_messages 全天 17 行中无 sender=小团长 的 user 行（双层拦截生效）

### TC-11 连接器崩溃恢复游标不丢（设计 §9.2）
- **步骤**：stop/start 连接器容器（TC-09 演练覆盖）→ 核对 state.db 游标与 sent_records
- **预期**：重启后监控器重启、入站游标/出站游标（state.db）不回退，消息不丢不重
- **结果**：✅ 通过——游标跨多次重启单调推进（12→15→18），sent_records 14 条幂等台账完好；重启后 inbound/outbound 正常（TC-08 恢复消息即时投递佐证）

## 待真机走查（登记，非本轮范围）

- 草稿管理后台确认→发送闭环（需租户管理员登录态，浏览器走查）
- 通知触达（需租户配置 notifications.enabled + 通知渠道）
- wx2 作为绑定实例的收发（M6，wx2 目前仅作发送驱动）
- 50 群 ≥7 天 checkpoint 长跑 + 100 群压测（启用前置，另行安排）
- 真实掉线→扫码恢复演练（需手机端配合）
- wechat_guardian.sh 守护脚本真机验证（SELKIES_LAUNCH_CMD 对齐）

## 时延基线（B1/B2 修复后实测）

| 环节 | 耗时 |
|------|------|
| @ 直答：入站→出站生成（LLM） | 6~8s |
| @ 直答：出站→连接器拾取（轮询） | ≤10s |
| LLM 判定路径：合并窗口 | 固定 30s + 判定 ~20s |
| 连接器 RPA 敲入+核实 | 7~30s（弹窗/搜索分支多耗时） |
| **@ 直答全程** | **~35s**（修复前 ~90s） |

## 第二轮真机回归（2026-12-24 下午，发布 04aa88d21 后）

> **范围**：验证「低置信草稿闸门移除」发布（agent2 + 连接器，merge 04aa88d21）。
> **环境波折**：wx1/wx2 两实例微信客户端午后双双死亡（wx1 停在 11:56，wx2 停在 14:02 前），
> 逐实例恢复（容器重启 → 登录确认页程序化点击 → 手机确认登录）后执行；恢复手册见项目记忆
> wx2-recovery-playbook（PNG/X 坐标空间换算陷阱、AT-SPI 随窗口隐藏失效、任务栏绿图标污染检测）。

| # | 结果 | 断言要点 |
|---|------|---------|
| TC-01 | ✅ 链路 / ⚠️ 口径 | 入站 15:34:50 judge=at_self（0 判定积分）→ 出站 31 sent+acked；**发现 F1**：回复 @夜未央 而非提问者 @高方（见下）；延迟 6.5min 系熔断降级压住所致，正常口径 35s 不变 |
| TC-02 | ✅ | 判定 triggered（LLM reason 正确）、回复 @高方 前缀正确、trigger 落账 125+48 tokens、全程 ~36s |
| TC-03 | ✅ | 「哈哈哈」judge=寒暄不触发、无回复、audit 0 积分落账 |
| TC-04 | ✅ **本轮核心** | 「我要退款」直接判答出群，outbound metadata={} **无任何 draft 标记**——草稿闸门移除生效；15:52 判答 → 15:52:59 sent |
| TC-05 | ✅ | 「在吗」+「有优惠吗」合并窗口一条回复（id 35）覆盖 |
| TC-06 | ✅ | 重放 duplicates=1、accepted=0、channel_message_dedup/channel_messages 无新增、无新回复 |
| TC-07 | ✅ | 插入过期 pending（id 36）→ ACK expired（error="expire_at passed"）、未敲群 |
| TC-08 | ✅（变体） | 平台侧形态本轮无改动不重跑；今日真机全程发生连接器侧熔断降级→重启恢复（见 F2），语义互证 |
| TC-09 | ⚠️ | 连接器离线告警未重跑；**发现 F3**：微信客户端死亡未触发 account_offline（见下） |
| TC-10 | ✅ | 15:30 后 5 条 assistant 回复，sender_name=小团长 的 user 行 0 条——双层自环防护生效 |
| TC-11 | ✅ | 连接器重启两次 + 客户端死亡，游标单调（23→30→31→35）、sent_records 幂等台账完好 |

### 本轮发现（登记待办）

- **F1 @前缀回显历史成员**：LLM 回复以 @夜未央 开头（模仿上下文里上一轮提问者），render_reply 见 `@` 开头跳过补 @提问者 → 提问者高方看不到指向自己的回复。B1 修复（strip_own_mention）只剥离 @机器人/@提问者 回显，不覆盖 @其他成员。
  **✅ 已修复并真机验证**（分支 fix/wechat-rpa-f1-mention-f2-unverified-circuit，5257ed7e5，已合并 master 66671d68c 并发布 agent2）：render_reply 统一 strip_leading_mention 剥任何开头 @提及 再补 @本次提问者（@后无分隔符保守形态沿用旧口径）。真机：@小团长 你好 → 回复 37 `@高方 …` sent（33s）。
- **F2 sent_unverified 连锁熔断误伤**：微信客户端重登后渲染慢，`_sent_check` look 回读连续 5 次找不到新消息文本 → verified=0 从严计入 → 熔断降级（fails=5）→ sender 压住全部后续发送（日志「人工介入后重启恢复」，重启连接器才恢复；outbound 31 被压 6.5 分钟）。消息实际均已落群，无真实失败。
  **✅ 已修复并真机验证**（同分支）：failed 维持原阈值（5）熔断；sent_unverified 单独 unverified_streak 计数、3 倍阈值（15）才熔断；verified 恢复双清零；心跳 sender 快照透出 unverified_streak。真机：37 unverified（streak=1，心跳实证 circuit_open=false）→ 38 照常 sent（16:45:10）不再压住。
- **F3 account_offline 告警盲区**：wx1 微信客户端死亡近 3.5h（11:56-15:25），连接器容器健康心跳照常，告警扫描未报 account_offline——心跳 wechat_online 语义未覆盖「客户端进程死亡但连接器活着」形态，仅事后留 connector_send_fail 熔断痕迹。
  **✅ 已修复并真机验证**（分支 fix/wechat-rpa-account-offline-window-check，3cec435cc）：连接器 `_wechat_online` 补 desktop 主窗口存在性判据（与 sender 发送路径同源；desktop 异常保持在线语义防抖）。真机验证：16:08:42 杀 wx1 微信进程 → 16:11:54 告警快照出现 `account_offline: wechat_online_false_3`（3 轮心跳×60s+扫描，~3 分钟，符合设计阈值）→ 手机确认登录恢复后 `online=True`、告警自动清除。待合并 master。
- **环境**：wx1/wx2 微信客户端同日死亡（根因未查，疑似长时间运行资源问题）——M6 长跑验收需把「客户端进程存活监控+自动恢复」纳入 guardian.sh 职责。
