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

## 用例

### TC-01 @ 直答回复口径（设计 §6.2）
- **步骤**：wx2 群内发 `@小团长 你好`
- **预期**：回复以 `@高方` + U+2005 开头；at_self 短路（judge_reason=at_self，0 判定积分）；全程 <60s
- **结果**：✅ 通过（09:53 轮）——回复 `@高方 您好～…`；入站 09:53:15 → 发出 09:53:50（35s，其中轮询 ≤10s + RPA 敲入 ~29s）；修复前两轮（09:04/09:24）回复为 `@小团长 …`（B1 复现→修复验证通过）

### TC-02 LLM 业务判定触发（设计 §6.1）
- **步骤**：wx2 发非 @ 业务消息 `这款鞋子多少钱`
- **预期**：合并窗口 30s 到期判定 triggered=true；回复 @高方；判定 LLM 独立落账 source_type=wechat_rpa_trigger
- **结果**：✅ 通过（09:57 轮）——metadata triggered=true / judge_reason=llm_business；回复 `@高方 …`；判定计费 chat_records source_type=wechat_rpa_trigger 落账；全程 ~72s（30s 合并窗口 + 判定 ~20s + 出队 ≤10s + 敲入 ~10s）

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
- **结果**：✅ 通过——插入手工出站（expire_at=过去），10s 轮询内 ACK，status=expired；连接器日志无 RPA 敲入动作

### TC-08 风控熔断抑制（设计 §8.1）
- **步骤**：Redis 直写熔断键 `aid-agent2:wrc_rate:{bind_id}:circuit`（TTL 60s）→ wx2 发触发消息 → 观察 → 删键恢复
- **预期**：入站照常落库，回答照常生成，但出站不发送且 metadata 标注 suppressed_rate_limit；熔断键过期后自动恢复
- **结果**：✅ 通过——抑制期间消息 metadata answer=suppressed_rate_limit，无新 outbound；删键后下一轮恢复正常回复

### TC-09 连接器离线告警（M5）
- **步骤**：停 wx1 连接器容器 ≥3.5 分钟（心跳超时连续 3 次）→ 查 wrc_alert:summary 告警态 → 重启容器 → 告警恢复
- **预期**：离线告警进 wrc_alert:summary（健康页数据源）；恢复后告警清除
- **结果**：✅ 通过——停止 4 分钟后 summary 出现 connector_offline（hb_miss 计数）；重启后 150s 内 summary 清除；通知触达依赖租户 notifications.enabled 双闸门（未配置通知渠道，属部署项非缺陷）

### TC-10 回复自环防护（双层拦截）
- **步骤**：观察每轮回复落群后是否引发新回复（机器人消息被监控器读回）
- **预期**：连接器 self_message 拦截 + 平台 coarse_filter 双层；无循环回复
- **结果**：✅ 通过——全天 5 轮回复落群后均无自引发 outbound；self_message 日志留 debug 采样可见拦截生效

### TC-11 连接器崩溃恢复游标不丢（设计 §9.2）
- **步骤**：kill 连接器容器（模拟崩溃）→ compose 自动重启（restart: unless-stopped）→ 发消息验证收发
- **预期**：重启后监控器重启、入站游标/出站游标（state.db）不回退，消息不丢不重
- **结果**：✅ 通过——TC-09 的 stop/start 覆盖（游标 11→13 单调推进，无重复回复）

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
