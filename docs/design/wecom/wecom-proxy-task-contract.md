# 企业微信代理任务跨模块契约（P1）

## P43 忙群结案后优先复查

P42 预读提示等到下一次调度才能复查。已准备回复的原批成功完成并提交后，如本会话有可信待查提示，通知所属设备和账号的现有监控作业尽快复查。原批还有后续回复、仍在重试或核对、任务停止、没有提示等情况不额外唤醒。若预读回执在结案后到达，继续走 P42 既有回执唤醒。仍以当前会话实际提交的游标重新读取真实往来，探测内容不能直接用于回答。

复用单实例调度及运行中唤醒合并。优先安排有提示的会话，不能由此反复扫描静默群、抢占其他任务的读取名额或延后普通轮询。唤醒只影响调度时间，失效时保留持久状态及原轮询补偿，不能影响本次发送结论、其他群继续派发和原有恢复能力。不更改设备协议、桌面操作、输入间隔或授权。[开发和验收](../../plans/plan-wecom-proxy-event-driven.md#p43-忙群结案后优先复查)

实现沿设备派发作业向 run_tick 提供可选回调，在 settle_send 原有任务锁下读取本会话的 inbound 待查标志，不另发查询。一次发送推进计划也可能只是重试或中间回复。只有原批运行中、计划全部回复均有已发送结果、任务和目标仍可用时，才在原事务成功提交并释放连接后唤醒。监控仍按租户、设备、账号分组受理，沿用 batch_deferred 排序和回执轮补位，不新注册作业。若其他群有到期工作，同轮仍可处理。准备作业、非试点的旧路径和未传回调的入口不改变。

## P42 高频群后续入站提前发现

P18 在上一轮回答占用会话时跳过下一轮监控，保证回复上下文包含结案前后的真实往来。P42 只为现有批量监控与准备回复试点增加只读探测。选择同一目标有冻结读取范围、仍处在正常回答中的会话，使用冻结末游标探测后续入站。优先利用普通扫描的空位，仍受原设备并发、批大小、账号与任务归属限制。不得为了预读延后普通读取或反复唤醒自己。旧设备、单读、恢复、失败重读、对账与停用继续走原路径。

在普通非等待批次的最后一批有剩余目标及参数空间时追加，普通目标在前。沿用四个在途读名额、50 个目标、64 KiB 请求上限及原回执分页，不单独派发探测。只有已绑定 Runner 的正常 prepare 回答可以参加，含正在准备和准备完成后等待写入的阶段。监控独占维护 monitor_scan，沿用批内位置，增加 probe_batch_id 与 probe_revision，绑定原批和任务版本。试点关闭时不再追加，不依赖新客户端。

探测回执仍须经过原批内索引、游标、任务、来源和账号校验。仅识别比当前批入站上界更新的对方非系统消息，部分页也可提供有新消息的证据。匹配后用原 batch_deferred 提示，未释放前不重复探测该提示。空页、本人出站、异常和停止不能提供该证据。不得据此推进原会话游标、已处理位置、修改当前批、创建回复、核定发送或占用下一轮模型。原批结案前不改变回复顺序。先到的有效入站可留下有界待查提示，结案后必须从实际提交的位置重新取最新往来，确保较晚出现的本人出站仍在上下文内。处理并发结案、迟到回执、重启、停止、错误和来源变更时以当前数据库事实为准。沿用现有 Runtime 和 CLI 字段，不增加协议和库表。

[开发计划](../../plans/plan-wecom-proxy-event-driven.md#p42-高频群后续入站提前发现)区分提前发现、正式建批和确认，核对客户端新增开销。

## P41 300 群批量监控空回执处理

同一来源的消息库发生变化不能证明只有本人出站。其他群可能同时收到消息，不能因设备正在写入、最近活跃提示缺失或上一轮空读而取消游标核对。即使没有本群消息，CLI 也可以返回绑定原会话的新游标。沿用签名批量监控和原生消息编号，不改变协议和轮询期限。

在同一批正常终态读取中，将已核实无消息且无后续页的普通入站合并处理。仍按租户、用户、设备、账号、调用与批内位置核对绑定，每群按自身游标、来源代次、任务版本与实际占用提交。先按原顺序锁任务再锁目标。仅结清仍属于同次读取的空项，保存各自合法游标、空读时间和变化标记，不能修改已处理入站上界。保留活跃提示和正常读取的组级行为。非空、有待处理入站、待核对、失败、恢复、停止或并发修改等情况沿原路径处理。无全局缓存，不让一个异常项阻断同批其他群。

[开发与对照](../../plans/plan-wecom-proxy-event-driven.md#p41-300-群批量监控空回执处理)按固定读取量和固定聊天负载分别评估服务端处理成本和持续运行时的实际读量。

空回执处理加快后，频繁变化可能增加整组复查次数。对支持等待的签名批读，回执唤醒时若可读项全部为空读、超过一批（50 群）、距最早空读不足 2 秒，且没有变化通知或在途变化等待，则把下一次复查合并到最早空读后 2 秒。2 秒取自本机 300 群一次扫描约 1.6 至 1.9 秒，限制的是合并等待时间，不保证端到端延迟。普通在途批仍按原路径收取。新目标、待续页和已报告的变化优先，不推迟定期巡检。先持久保留待查项，新的回执和更早的监控作业可随时提前处理。调度不可用时保持即时受理。不得占用调度线程睡眠，不影响派发或准备作业。变化标记不能用来证明另一群没有消息，所有待查项仍须从自身游标继续。

## P40 300 群持续来信与回复积压

P39 验证单次突发。本轮让同一批 300 个群持续来信，区分未读、待准备、待设备写和最终回执。对热点与低频群分别统计从消息到达到确认的等待，不能只看已建批或已发送项。停止来信后继续运行至清空，检查全部原始消息与最终位置。

同一群在一个读取范围内已有多条入站时，现有回复计划允许一条正文覆盖多个原始 ID。只对确实可共答的合成问题比较逐条与合并两种计划。独立问题、不同群、不同批次不合并，不推测不同提及对象可互换。比较预先绑定的一台与多台设备时保持入站轨迹相同，每个群从建任务起只归属于一个账号。比较按群数与按来信负载分配的差异，不能把既有账号的任务临时转交其他账号。

[开发与验证](../../plans/plan-wecom-proxy-event-driven.md#p40-300-群持续来信与回复积压)分开报告真实调度模拟和长时间容量估算。估算按每个独立设备串行工作，不能据此承诺生产服务水平。

监控处理批量回执期间，其他群可能刚刚完成一轮回答。若此时已读取更新的监控位置，原候选不得再以过期游标占据本轮可读名额。只在回执后的既有重载范围内核对原目标，保留任务和归属限制、原轮换顺序、最终加锁校验与旧客户端回退。若仍有并发变化，以事务内验证为准，不能据此推进游标或重发。当旧候选恰好是唯一可立即读取的群时，使用旧游标会让批读与回退单读都被拒绝，已观察到其他群的变更也因此推迟至定时轮。

## P39 300 群监控与自动回复调度

以同一设备账号 6 个任务各 50 群为主场景。已有批量读取在途时，只有已确认属于原目标、原游标且未到期的正常等待可以省去重复的逐群用途查询。等待不改变游标、任务、批次或在途占用。终态回执仍须按当前用途处理，写入时重新核对任务和目标。异常绑定、超时、用途发生变化、退回单读与恢复等情况不得放宽原有校验。保留四批并行读取、两个回复准备名额与设备串行写入。

[模拟验收](../../plans/plan-wecom-proxy-event-driven.md#p39-300-群监控与自动回复调度)区分真实服务端开销、模拟设备和模型时间，不按本人会话的连续发送速度推断跨群容量。

## P32 近期活跃群优先读取

500 群读取需三轮，库变化唤醒后排在末轮的活跃群等候较久。利用原本就要读取的首轮快照，把同一设备账号下近期有活动的候选会话提前，保留原批次上限、独立游标、在途确认、积压与失败处理。

沿用 P30 的签名协商，monitor_batch.priority_candidates 为至多 500 个稳定会话标识的 SHA-256 前 16 位十六进制摘要。已达 64 KiB 请求预算时先舍弃提示。待调度目标超过 200 个且收到变化回执时，首轮各批附上前 500 个候选摘要。查询仅在同一份快照中查看最近 256 行，priority_matches 只返回候选中命中的至多 50 个不同摘要，按近期顺序排列。摘要用于调序，不能替代原会话定位或用来建批。未命中的目标仍须全部核对。旧签名、无匹配、缺少提示均保留原读取路径。

## P30 变化唤醒与空闲巡检

P27 已启用、设备允许并行读、可信签名声明 monitor_batch v1 的两项可选参数 wait_for_change_ms 和 change_token 时，已追平的群可共用同账号消息库变化提示。CLI 在读取前后取得消息库及 WAL 的状态，仅对稳定来源签发提示。该提示没有授权和业务游标语义。文件变化只触发原会话的受信增量读取，不直接建批或推进位置。

空闲等待通过现有并行读取受理，每设备账号只保持一个等待。等待受原超时及租约约束，并保留取消与丢失唤醒后的定时收取。变化触发时覆盖同来源其他目标，仍分别核对各自游标。新增、积压、恢复、失败转单读和迟到回执不依赖空闲等待。长时间没有变化也需周期性重读，目标间隔 120 秒。旧版设备没有新签名时仍走原路径。监控不占桌面写锁。

等待调用只带一个绑定原游标的目标，wait_for_change_ms 为 1 到 55000 的整数，change_token 为 CLI 对会话账号、进程、路径、消息库和 WAL 文件状态生成的 64 位十六进制摘要。正常读仅在快照前后摘要一致时返回该提示。等待返回 monitor_batch.version=1、空 targets 与 change_status（changed 或 timeout）。等待不解密消息库。目录通知不可用时每秒检查上述两个文件，结束时复核当前账号。服务端以最早空读时间约束巡检，不能用等待回执刷新时间。积压分页和新目标先读，空闲等待不会占满四个并行读取名额。

## P31 发送前后的只读准备

沿用 W49 和 P29 的稳定会话入口。将同一份快照内的多次 Python 解密启动合并，逐库处理校验和恢复。发送前准备与发送后确认必须独立。原账号、会话归属、目标标题、编辑器焦点、全文回读、提交一次及未知回执只读核对的规则不变。保持已有键鼠间隔和串行写入。见[计划与验证](../../plans/plan-wecom-proxy-event-driven.md#p30p31-变化监控与发送准备)。

## P29 积压期间的监控与派发

同一设备上，监控受理和已准备发送都遵循租户操作准入、设备、任务和目标的锁序。锁外按会话占用和检查时间筛选可读项，锁内核对实际用途、归属和游标。只把应读取的群计入批量预算。先收取在途回执，仍需对账、恢复及单群重试的任务沿原用途处理。不同绑定设备独立调度，不能把一台设备上的排队任务交给其他账号。

保留 P27 单群游标、当前签名、回执体积和原生消息 ID。最多四个同时在途的批次，每批至多 50 个目标。CLI 在同进程、同一读取配置和账号、相同进程身份与库来源下合并正在创建的快照，按调用单独查询及核对。最后一名使用者释放临时目录。相同读取来源的并行监控只允许在身份、来源和时序成立时共用只读准备，过期快照不得供后续发送使用。活跃群按页冻结已读入站，按原上下文顺序和预算读取前文。保留 P28 每组两个生成名额、单群一个未决批与设备实际串行发送，派发仅装载当前需要的批次和终态。设备忙时保留队列，原始回执不明仍仅核对原调用。

[开发与模拟验收](../../plans/plan-wecom-proxy-event-driven.md#p29-多群调度与桌面准备提效)

## 2026-12-11 批量发现与回复准备

P27 沿 `wecom_proxy.batch_monitor_groups` 按租户、设备和企微账号启用，默认关闭。实际调用同时核对原认证用户，已受理调用按原流程处理。P28 沿独立的试点配置实施，下文保留其编码约定。现有 50 会话配置上限沿用，200 群样本使用同账号的四条配置。

### P27 同次读取多个原游标

- 沿用签名读取角色 v1。`wecom_read_sessions` 增加可选对象 `monitor_batch`，含 `version:1` 及 `targets:[{session,cursor}]`。`session` 为唯一的 `ws1` 稳定标识，`cursor` 是该目标最近一次已核定读取所用的单会话 `wb1` 或本模式上次安全返回的单会话 `wb1`。专用模式与顶层 `sessions`、`cursor`、历史日期、附件、定位和基线互斥。`limit` 沿用原范围。示例为 `{monitor_batch:{version:1,targets:[{session:"ws1.x",cursor:"wb1.x"},{session:"ws1.y",cursor:"wb1.y"}]},limit:50}`。只有已经核验的签名声明支持该版本且设备具备原并行只读准入时才发该参数。有已到期的可读目标就发请求，每次最多 50 个，受原四个在途读名额及实际字节预算约束。
- CLI 按原账户、源库代次、会话范围、锚点及原 retry/start fence 验证每个输入。读共用一次解密、身份核对和同一 SQLite 快照。公共下界用于一次有界查询，各目标再以自己的已验证下界筛选。保留目标的失败区间与未识别发送人证据。基线未完成、需要恢复或不能验证的游标交还原单目标流程，沿原位置修复。遇源库整体不可信，整页不得推进。
- 回执沿现有外层，`data` 保留 `self_user_id`、`source_generation`，增加 `monitor_batch:{version:1,targets:[…]}`。目标项按输入下标 `index` 关联冻结请求，禁止重复下标或归属不匹配。`status:ok` 带连续区间内的消息，按需带 `recent_context`，可带该目标安全的 `next_cursor` 和 `has_more`。`status:failed` 带原错误码与可用原始恢复证据。`status:deferred` 表示本页尚无可提交区间，保留原位置并优先续查。`ok` 空结果可省略未变化的游标。独立域的游标仍由 CLI 生成，服务端逐个原样保存。成功、失败和暂缓必须逐目标可区分，未报告目标按暂缓处理。回执上限维持 50 条增量、16 KiB，给游标、错误和续读状态预留空间。缩短前文、分页或按字节预算减小请求后提交可完整表示的区间。不得靠截断推进游标。积压时优先轮转尚未交付进度的目标，单一热点不得耗尽其他组读取机会。
- 后台持久化每次读取的调用 ID、冻结目标与原游标，对每项在事务内重核身份、目标归属、用途、版本和预期原位置。有入站工作的会话使用现有建批事务，把原消息、时间线、前文和下一段读取位置同时冻结在 `input_snapshot`。无入站工作的连续区间可以推进单目标读取位置。每一项独立提交，已消费的回执不能重复建批。同一会话仍只保留一个未决批。停止、改用途、被其他任务接管或迟到的回执未通过原位置核对时，该项不推进。同一消息以源库代次、稳定会话和原生消息 ID 去重，原因不明的身份片段保留原恢复点。
- 批量一次调用只是读取运输边界。`processed_position` 仍由真实回执核定或明确无需回复后推进。有入站的批次结案前，原目标 `wb1` 保持原位，结案后从冻结的 `read_range` 接续。停止和改用途时解除相应目标绑定，共用排队调用只在最后一个有效目标离开时取消。权限拒绝只解除仍排队的读取，沿用原来已领取的调用和未绑定调用的恢复状态。旧的已停止配置由用户启动后补读。关闭试点、降级插件或用途切换时，可以使用当前兼容 `wb1` 回到单目标。旧服务端回滚前先关闭试点并排空批量在途，新批次使用的 `read_range` 仍是旧版可消费的单目标游标。
- 已受理的批量回执通过独立 Redis 通道唤醒对应监控任务。忙时在本轮完成后补跑，补跑略过近期已经查空的目标并填充空出来的读取名额。常规轮询沿 10 秒节奏检查目标。批量补跑建批时，通过 P26 的同组忙时补派发逻辑交接。旧逐会话监控的回执和派发路径沿用原行为。

### P28 生成、发送与核定

- 新批在进入既有设备账号组派发事务时冻结 `reply_mode`。试点准备槽为 2 个，组锁内持久计数。占用从受理准备开始，包括 Runner ID 尚未回写或终态尚未写入回复计划的时间。原 P24 批按原流程结案。同一稳定会话的单未决批唯一约束覆盖准备、就绪、发送和对账。只要存在可准备的会话和空出的生成名额，调度就继续接纳。完成的回复留在数据库批次中，积压、设备离线和已开始的写入不占生成名额。
- 沿用受信 `wecom_proxy` Runner、固定 `web_session_id`、历史、知识和允许的受信只读能力。按冻结的准备模式从工具装配层和实际工具派发层阻止向设备写入。准备结束需给出同一冻结批的结构化结果 `schema_version:1`、入站消息处理决定和有序的 `replies:[{message_ids,text,mentions?}]`。回复只能引用本批消息；当前目标从持久批次取得。结构化提及沿当前签名企微发送 schema 校验，同名成员使用已核实的 ID，邮件按正文保留。无需回复规则、明确 @我 的约束及未回复明细沿企微核定。无效计划保存错误并按明确未发送分流。
- Runner 是准备结果和模型用量的唯一生产者。后台核对原 Runner 终态及计划，事务内把规范化回复与稳定发送键写入现有批次的业务队列，再释放准备名额。每组使用现有调度器的独立准备和设备派发作业。任务提交或补读前文期间，设备派发仍可接收原回执并启动下一条就绪写入。原 P26 提示和 10 秒兜底持续推动进度。无回复决定持久核定后释放。回复尚未出站时保留待发送状态。禁用试点只禁止新批进入准备模式，旧准备、就绪和待核对项由原流程继续恢复。
- 自动聊天投递器在原设备写准入下挑选已就绪回复，经 `operations.enqueue_in_tx` 的签名 `SEND_TEXT` 角色进入原 `local_tool_invocations`。派发事务一并保存原调用 ID。以租户、用户、批次、代次、目标、规范正文和回复序号核定幂等，批内相同正文按 P25 合并，提及数组变化不能让同一正文再发一次。每台设备自动聊天最多排一条实际待写，实际开始和续租遵循原 Runtime 串行及桌面锁。保留已有定时和开场白优先准入以及人工调用的已有队序。企微专属产品策略核验任务、目标、身份、授权与开工事实，沿用原调用完成、续租、迟到结果接收和只读核对通路。Runner 按实际模型用量计费，自动聊天读、发、核对沿用企微 `bill_invocation=False` 的零工具费。定时发送保留独立计费策略。
- 已发确认仅取原调用的可信回执或随后只读核对结果。确认未执行的单条按既有上限以原正文重试；同批已确认项保留原证据。结果不明按原调用只读核对，不切换成纯文本重发。回复详情保留逐条证据和未回复原因，所有计划项均确定后按原批核定规则推进到冻结上界。停止先冻结新领取；已开工写入允许核定，排队或已领取未开工的写入按可靠的未执行状态退回原计划。原任务重启时继续处理。停止期间更换任务指令或移除目标，先核定已开工写入，再处理未开工回复与入站归属。任何作废或接管都有持久记录，不能丢掉未处理消息，也不能让新配置重发已有确认的正文。

[开发与验证](../../plans/plan-wecom-proxy-event-driven.md#p27-按原游标批量发现)

## 2026-12-11 Runner 终态唤醒核定

Runner 在首次进入 `completed`、`failed` 或 `cancelled` 的事务提交后提供可选应用提示。企微自动聊天从原受信 Runner 和冻结的批次核实目标，向服务器实例和 Redis DB 隔离下的 `wecom_proxy_dispatch_wake` 发布 JSON 数组 `[tenant_id,device_id,wecom_account_id]`。消息仅供单持有者调度器提前已登记的派发作业。两个相邻终态允许合并为一次唤醒，忙时等待作业完成后再调度。发布或订阅故障时沿原 10 秒轮询。Runner、企微核定和调度器分别是终态、批次结案及进程内待办标记的唯一写入者。数据库、Device API 和插件协议字段沿用现有版本。 [开发计划](../../plans/plan-wecom-proxy-event-driven.md#p26-runner-终态唤醒企微批次核定)

## 2026-12-10 同次监控读取的近期前文

兼容扩展 `wecom_read_sessions` 的版本 1 角色。只有已验证的签名工具 schema 声明布尔 `include_recent_context` 时，服务端才可给已有原增量游标、单个稳定目标、用途为入站的监控请求增加 `include_recent_context: true`。例如 `{sessions:["ws1.…"],cursor:"wb1.…",limit:50,include_recent_context:true}`。CLI 是前文的唯一生产者，在同一个已核验的本地快照中读取目标在该页首条增量消息之前的最近消息。

匹配目标的 `data.sessions[]` 项可增加 `recent_context:{before_msg_id:100,complete:true,messages:[…]}`。`before_msg_id` 是本页最小增量消息编号。所有前文编号严格小于该值，行沿用现行消息结构。前文分享原结果上限，最多 50 条及 16 KiB。预算不足时仅从最旧的完整消息开始缩短，`complete:true` 表示已确认这是紧邻边界、无遗漏的有界窗口。空列表配合完成标记表示在正确边界确认无前文。该页非增量、无增量、前文存在遗漏或连最近一条也无法纳入预算时省略此字段，保留原增量、候选、分页和游标。

服务端仅消费已受理回执的同账号同来源代次同稳定目标前文。从首次有效入站页携带前文，续页不覆盖此前证据。在同一监控事务冻结前文，其边界必须覆盖最终建批最早入站。派发从前文与本轮时间线选择严格早于本批首条入站的最近记录并去重。前文缺失、截断、越界或不匹配时按旧路径补读。监控仍是批次输入和扫描前文的唯一写入者。已有持久提交逐字节重提，前文不用于生成入站候选、推进游标或判定已回复。旧回执、旧插件、原 Runtime 和 Device API 可继续工作。

[开发计划](../../plans/plan-wecom-proxy-event-driven.md#p22p24-agent2-多会话响应优化)

## 2026-12-08 监控入站回执唤醒

成功回执提交后，企微通过现有产品结果回调检查仍绑定原在途读取且含新入站候选的并行监控回执。API 进程经实例命名空间内的 Redis 发布同租户、设备和企微账号的调度提示。提示不含消息、游标或回执内容。调度器仅提前该组已登记且空闲的监控任务，实际回执和建批仍由监控按原身份、任务状态和持久游标核对。空读和其他用途不发提示。监控正在运行、提示丢失或 Redis 不可用时沿用已有 10 秒轮询，调度器停机最多等待订阅线程 2 秒。接口、CLI 清单和持久结构均沿用现有版本。

[开发与验证](../../plans/plan-wecom-proxy-event-driven.md#p21-监控入站回执唤醒)

## 2026-12-08 自动聊天建批唤醒派发

监控提交新 `pending` 批次并释放设备组后，唤醒该组现有派发任务。后台仍每 10 秒检查派发与结算。唤醒只影响该设备和企微账号的调度时间。派发沿用原设备组占用、任务停止检查、批次幂等和持久化提交意图。监控空读和观察回执保持原周期。

[开发和验证](../../plans/plan-wecom-proxy-event-driven.md#p20-自动聊天建批后立即派发2026-12-08)

## 2026-12-03 自动聊天暂停检测与原地恢复

恢复 API 沿用现有 Web 路径，请求体加性支持 `mode=probe` 与 `mode=rebaseline`。旧页面无请求体的零发送耗尽恢复继续走原启动衔接。监控与派发分别写入客户端读取和服务端拒单的内部退避，沿用 `monitor_scan`，Web 通过 `monitor_retry` 与 `recovery_actions` 读取投影。自动恢复沿用固定租户、用户、设备、企微账号及会话归属检查。手动从最新消息恢复在既有会话归属锁内核对，未决发送由原核定链路处理。Device API、Runtime 与 CLI wire 保持现有版本。

任务仍在 `running` 时，历史 `halted` 会话升级后进入自动检测。历史 `stopped` 保持停止，用户点击一次启动后进入检测，旧拒单批次按原 ID 和冻结输入续跑。已受理批次沿原 Runner 接续或核定。[设计与验收范围](wecom-proxy-halt-recovery-design.md)

## 2026-12-03 自动聊天暂时读失败恢复

沿用 `wecom_read_sessions` 的受信调用和既有 Runtime 结果协议。CLI 产出 `OperationResult`，Runtime 回传既有 `success/code/effect/data`，服务端从已接受的终态读取 `LOCALDB_UNAVAILABLE` 的 `data.reason`。精确匹配 `VERSION_PROBE_TIMEOUT` 时按暂时错处理。监控仍为游标与读段进度的唯一写入者，在原目标和读位置的事务核对后，用既有 `monitor_scan={purpose,retry_at}` 持久记录下一次可读时刻（Unix 秒）。历史目标的归属核对与状态恢复在同一事务内进行。入站补读在该事务接受；待核对发送的有效观察先恢复原目标，再交由既有发送核定事务，以便保存已确认发送对应的位点。原授权、设备调用、能力协商、发送核定、计费及批次 schema 沿用既有契约。已交付 Runtime 和 CLI 可继续使用。[设计](wecom-conversation-operations-design.md#2026-12-03-自动聊天暂时读失败恢复)

跨任务结案只推进该批的原目标。后续入站持久化时，监控在同租户、同用户、同账号、同稳定会话、同 `source_generation` 的 `succeeded` 批次中，按 `input_snapshot.messages[].msg_id` 匹配待处理候选。成功发送、无需回复及已按现有规则结案的部分发送批次均遵循相同边界。每个目标继续使用自己的游标和已处理位置。

## 2026-12-02 自动聊天逐轮消费契约

服务端持久化内部批次输入扩展 `input_snapshot.read_range={start_cursor,end_cursor}` 和 `input_snapshot.timeline`。两个游标为本轮可信读取的原始工具游标，分段达到页数上限时以当前页游标作为 `end_cursor`。`timeline` 保存同轮读取的原始消息和可核实的本人出站，`messages` 仍只保存待处理入站。缺少扩展字段的历史快照沿原入口恢复。派发器首次保存提交意图时一同冻结 `input_snapshot.reply_policy`，历史已持久化提交沿用原请求，实现幂等恢复。监控唯一写入批次读取范围和时间线，核定服务在成功事务内推进 `wb1_cursor` 和 `processed_position`。进行中的分页用 `monitor_scan` 存续页游标和已有页面消息。失败重读达到分段上限后可用 `monitor_scan.retry_inbound` 保存本次重新读到的原入站，继续查询后续页，主游标保持未提交。等待结案的发送读走 `purpose=observation`，供原调用独立核对。核定服务可在 `send_results[].outbound` 保存已确认的原出站消息供下一轮作为上下文。原 Device API、CLI 与 Runtime 协议保持当前版本。

普通回复续批、失效回执和智能体决定以[逐轮消费设计](wecom-conversation-operations-design.md#2026-12-02-自动聊天按会话逐轮消费)为准。以下是旧 P17 核定历史。

## 2026-12-02 自动聊天发送核定补充

P17 新增 `bs_wecom_proxy_batches.send_results`，缺省空数组，由自动聊天批次核定服务唯一写入。每项 `{invocation_id, receipt_id?, status:'sent'|'not_sent', evidence, text?}` 来自同批的受信发送调用。Runner 的原 `end_json` 保存回复与决定，无需回复可列消息 ID 和简短业务原因。页面按调用 ID、原回执 ID 或唯一文本对应显示已发送或未发送。历史旧数据缺少逐条核定时保留原决策记录。

下轮有效监控读先核旧 `reconcile_hold` 和首次发送未结案记录，使用原回执、原作用域下的核验回执、已归属的消息记录和同账号同会话同设备的唯一可信本人出站证据。并行读取发生在发送完成前时留待下一轮取证，跨页观察等待结束页。在途调用保持该会话原顺序。原调用确认未发送或完整新鲜观测没有出站时，当前运行任务的普通回复和首次发送各可重试一次。多重候选、部分已发、证据不完整或旧任务已停时，原调用结案并保留诊断。新消息缓冲与只读并行规则见[修订设计](wecom-conversation-operations-design.md#2026-12-02-自动聊天持续读入与发送恢复)。原 Device API 和 Runtime 工具协议延续既有语义。

状态：**P1 已冻结（2026-11-08 编码基线）。经设计者三轮评审定稿：首轮五项冲突与 Q1–Q6 裁决落地；二轮修订 needs_reply 分流、停止标志检查点与批次输入快照；终轮删除 `send_effect` 转述字段，规则 3/4 以"发送调用事实＋原回执"分流（无调用或全部证明未发送→重试一次；有调用且任一次无法证明未发送→只读对账）。后续变更须升 schema_version 并登记兼容影响。**
依据：[设计 §9](wecom-conversation-operations-design.md#9-企业微信代理任务新消息触发回答2026-11-08设计待开发)、[开发计划](../../plans/plan-wecom-proxy-event-driven.md)、[共同契约 2.17](../../system/runner-desktop-runtime-integration-contract.md)。
本文件只冻结跨模块输入/输出 schema、能力协商、身份边界、失败语义与生产消费样例；模块内部实现由 P2–P7 各自细化，不在本文展开。所有新业务结构带 `schema_version:1`，且均为 MCP `structuredContent` 外层 `OperationResult`（`success/code/message/effect/data/retryable/run_id`）中 **`data` 字段内的业务报告**；本文样例直接展示 `data` 内容，外层沿现有 OperationResult 语义不再重复。旧客户端缺新能力只影响代理任务对应环节，不改原 Device wire 字段结构或全局最低版本。

## 1. 唯一写入者与身份边界

| 事实 | 唯一写入者/生产者 | 边界 |
|---|---|---|
| 配置检查/标定受信 invocation | 服务端代理任务 API（创建检查、编辑加入水位读取） | 仅受信配置流程可发起；不加入 Agent 工具集，模型不可见（同 D1 `wecom_session_directory` 页面专用先例） |
| 监控读受信 invocation | 服务端代理监控循环 | `wecom_read_sessions` 只读调用；固定任务＋设备＋企微账号；用户保存授权下的读，不扩大授权 |
| `wb1` 游标、已处理位置、批次事实 | 服务端 `bs_wecom_proxy_*` 表 | CLI 只返回当次读取游标；服务端是进度唯一权威，崩溃后从持久事实恢复 |
| 批次结束 JSON | 代理回答 Runner 产出、服务端核定后落库 | 服务端按 §5 规则核定推进/重试；@我事实按监控读取消息核定，不信任模型自报 |
| 企微消息发送 | Runner 内 Agent 经现有 `wecom_message_send` | 沿原发送核验、`unknown` 不自动重发语义；无新发送通道 |

调用身份：tenant/user 来自认证；设备为任务配置固定的 Runtime 设备（不是页面"当前选定设备"）；企微账号为创建时核定的账号。LLM、prompt、自由 request_data 不创造权限（共同契约 C08）。代理 Runner 的执行身份由服务端从持久任务行核定（§6），不经用户请求令牌。

## 2. CLI 配置检查工具契约（P2 落点）

新增两个 wecom provider 受信 MCP 工具，与既有 `aid-wecom doctor --localdb` / `aid-wecom calibrate` 子命令同逻辑、同实现，只补结构化本地入口；**不加入 Agent 模型工具集**，不改原发送、读取、OCR 边界与三业务工具 schema。

### 2.1 `wecom_config_doctor` v1

- 输入：无参数（固定执行 localdb 深检语义）。
- 结果：`OperationResult.data` 内复用现有 doctor `--localdb` 报告形状（`DoctorReport`＋`LocaldbDoctorReport`）加性字段：

```json
{
  "schema_version": 1,
  "self_user_id": "1688xxxx",
  "success": true,
  "checks": [{"name": "…", "ok": true, "severity": "gate|info", "detail": "…"}],
  "runtime_readiness": {"ready": true, "reason": "…"},
  "localdb": {
    "success": true,
    "steps": [{"step": 1, "name": "…", "ok": true, "kind": null, "detail": "…", "elapsed_ms": 120}],
    "localdb_ready": true,
    "mode_decision": {"mode": "db", "kind": null, "version": "…", "checked_at": "…"},
    "ui_ready": {"ready": true, "platform_ok": true, "interactive_session": true, "powershell_available": true},
    "state_saved": true,
    "guidance": ["…"]
  }
}
```

- 保留现有诊断字段（含 `state_saved`、`guidance`、`steps`）；`state_saved=false` 不单独否定就绪，但须在页面提示"结论未落本机状态"。
- `self_user_id`：identity probe 可确认时返回当前登录账号，**是创建页账号的核定值**；不可确认时缺省，创建检查不得通过。创建检查通过时该值必须与后续标定、目录来源账号一致。
- **就绪判定（服务端消费规则，全部满足才算通过创建检查）**：`data.success===true && data.localdb.localdb_ready===true && data.localdb.mode_decision.mode==='db' && data.runtime_readiness.ready===true && data.self_user_id 非空`。CLI 退出码不进入 invocation 通路，退出 0 不代表就绪（深检结论 ui 也退出 0）；任何单项不满足须向页面返回具体不满足项。
- 检查未完成（引导阶段失败）时仍返回结构化报告（`success=false`＋steps＋guidance），不用 invocation 错误替代诊断内容；invocation 级错误仅用于传输/身份异常，沿现有 OperationResult：`IDENTITY_UNCONFIRMED`、`LOCALDB_UNAVAILABLE`、`VERSION_UNSUPPORTED`、`INTERNAL_ERROR`、`CANCELLED`。

### 2.2 `wecom_config_calibrate` v1

- 输入：无参数。执行与 `aid-wecom calibrate` 相同的身份预核＋双点标定（独占运行，走 CLI 既有互斥）。
- 真机创建检查必须能访问标定服务。按共同契约 2.18，新版 Desktop Runtime 从现有配对配置取得服务端地址和设备凭据，注入受信 WeCom Provider；CLI 通过设备鉴权的专用标定 API 请求 GLM。用户无需另配服务域名或直连 Token。旧已交付插件的 Runtime 旧变量透传和服务端原路径均保留；标定失败仍不创建任务。
- 结果：`OperationResult.data` 内：

```json
{
  "schema_version": 1,
  "self_user_id": "1688xxxx",
  "title_point": {"x": 1310, "y": 218},
  "input_point": {"x": 1310, "y": 976},
  "width": 2560, "height": 1440, "dpi": 96
}
```

- 驱动原始结果中的本机 `cache_path` 等**不进入契约字段**：仅存本机诊断，云端不读、页面不展示为契约内容。
- 身份预核失败返回 `IDENTITY_UNCONFIRMED`（现有行为）；驱动失败返回 `INTERNAL_ERROR`。坐标为整数像素。
- 创建流程必须真实执行 2.1 与 2.2 并双双通过；"插件已安装/能力已上报"不等于检查成功。

## 3. Runtime 能力上报与受信调用（P3 落点）

- **能力字符串＝MCP 工具名**（沿用现有粒度对齐约定）：`wecom_config_doctor`、`wecom_config_calibrate` 纳入 wecom manifest 工具名单；`deviceCapabilities` 在真实检查插件 MCP listTools 后上报对应能力串——`wecom_config_doctor` 须 schema 校验通过（`readOnlyHint=true` 且无参输入），`wecom_config_calibrate` 从实际 listTools **确认工具存在即上报**（存在性检查；P4 创建检查会真实执行该工具并核对坐标字段，安全兜底）。插件已安装但工具缺失/被裁剪 → 不上报对应能力串；能力上报不使配置工具进入模型工具集。**修改 P2 配置工具的输入格式时，须同步更新 Runtime 能力判断、后台调用与对应测试。**
- 心跳能力数组为加性元素，Device wire 无字段结构变化；manifest digest 按实际工具集合变化属既有协商机制的正常演进，旧客户端按旧 digest 正常运行，不强制升级。
- 两个配置工具与监控读共用**原 local-tool invocation/result 通路**（Device API → Runtime → MCP → CLI），不新建通道、不建本地 Agent loop、不让浏览器直连 CLI。
- **创建检查与启动运行条件分别定义**：
  - 创建检查（新任务保存时）：真实执行 §2.1＋§2.2，双双通过才允许保存。缺配置工具能力 → 仅新任务创建被明确拒绝并提示"客户端需升级"。
  - 启动运行条件（任务启动时）：核对固定设备在线、`self_user_id` 与账号一致、监控读取/历史读取/发送能力（均为既有工具能力）。**不要求配置工具能力**；已存在任务不因运行环境后来缺少创建专用配置能力而失去运行路径。后续坐标缓存缺失由现有 CLI 发送路径按原逻辑重标定，不额外阻断启动。
- 监控读受信调用语义：单次 invocation 只传一个稳定会话 `wecom_read_sessions({sessions:["ws1.…"], cursor?, limit?})`，逐目标独立 `wb1` 游标、按 `has_more` 排空分页；读取结果按现有 D1/W30 已冻结语义消费（`sessions`/`failed`/`cursor`/`has_more`/`resolved_targets`/`source_generation`），本文不重复冻结消息结构。监控读不推进目录、不触发旁路自动登记。

## 4. 后台数据与状态 schema（P4 落点，逻辑字段级；DDL/迁移/初始化 SQL 在 P4 按数据库规范产出）

| 表 | 字段（逻辑） | 说明 |
|---|---|---|
| `bs_wecom_proxy_tasks` | id, tenant_id, user_id, profile_id, instance_id, device_id, wecom_account_id, self_user_id, title, agent_id, instruction, status(`stopped`\|`running`\|`deleted`), stop_requested, revision, created_at, updated_at, deleted_at | Runtime/账号/智能体创建后固定，换任何一项须另建任务；`stop_requested=true` 持久表达"已请求停止、当前批仍在执行"，重启后不得派新批，当前批结束或进入等待后落 `stopped`；软删除仅可从已停止（无执行中、无待恢复派发）到达 |
| `bs_wecom_proxy_task_sessions` | id, task_id, session(ws1. 稳定 locator), web_session_id, source_generation, wb1_cursor(可空=未建基线), baseline_origin(`initial`\|`edit_join_read`), processed_position, latest_seen_msg_id, idle_read_count（2026-11-08 评审补充，加性）, last_checked_at（2026-11-08 评审补充，加性：最近一次实际监控读取时刻，仅真实读取写入，新建/核定不写）, status(`active`\|`halted`\|`removed`), halted_reason, halted_at, created_at, updated_at | 一任务多目标，一工作项一会话；每目标独立游标；`web_session_id` 按任务＋目标固定，新任务不复用旧智能体会话历史；`halted`＝零发送重试再失败、源库代际/游标失效等停住待人工，其他会话继续，页面展示 `halted_reason`；**`idle_read_count`（2026-11-08 评审补充，加性）＝空闲读取轮次计数**：监控读无候选仅推进游标的同事务 `idle_read_count=idle_read_count+1`（零回答 Runner、零模型请求的监控轮），列表按任务 SUM 展示，不做费用依据（监控读定价 0 积分） |
| `bs_wecom_proxy_batches` | id, task_id, session, batch_end_msg_id, input_snapshot JSONB, agent_id, instruction_snapshot, web_session_id, runner_id, status(`pending`\|`running`\|`waiting`\|`reconcile_hold`\|`succeeded`\|`failed`\|`ended_by_removal`\|`ended_by_delete`), submit_text TEXT, end_json JSONB, cli_error, retry_count, credit_cost（2026-11-08 评审补充，加性）, created_at, updated_at, started_at, finished_at | 批次表即持久队列（一行一工作项，`pending` 即排队项），**不另建队列表**；`waiting`＝Runner 持久等待、任务运行中可自动恢复重排；`reconcile_hold`＝发送 unknown 待对账，**不可自动恢复**，与 `waiting` 严格区分。**`input_snapshot`＝本批入站消息原文与身份**（msg_id、send_time、sender_id/sender_name/sender_platform、text、mentions、mentions_complete），建批时从已持久化的受信监控读回执写入；游标前移或服务端重启后，派发与恢复 Runner 均从该快照取得本批内容，不重读最新页猜测内容。**`submit_text`（2026-11-08 评审补充，加性）＝持久化提交意图**：首次派发在 HTTP 提交前构建（含本批之前的近期往来段，best-effort）并落库，Runner 提交受理后回写 runner_id 前服务端重启时，孤儿重提原样使用持久化文本——不重读最新页、不重渲染，同幂等键重试意图逐字节一致（幂等 digest 覆盖 text，漂移即 IDEMPOTENCY_INPUT_MISMATCH）。**`credit_cost`（2026-11-08 评审补充，加性）＝本批回答积分累计**：核定落库时取被核定 Runner 终态公共结果 `public_result.credit_cost`（finalizer 结算写入 `agent_runners.result`，权威仍在 chat_records），跨重试在同一批次行累加，列表按任务 SUM 展示；中断未结算（无终态 result）不写不猜 0 |

**位置三事实**（不可混用）：① `wb1_cursor`＋`source_generation`＝下次监控读起点与源库代际（编辑加入水位读取同样保存二者）；② `processed_position`＝已确认处理到的消息位置（推进语义见 §5）；③ `latest_seen_msg_id`＝最近一次实际读取观测的库内最新位置。派发批次时冻结 `batch_end_msg_id`。

**状态机要点**：创建后 `stopped`，首次启动为 `initial` 目标建基线（当前水位，历史不算新事件）；`running` 期间拒绝一切编辑；停止＝置 `stop_requested`，等当前 Runner 结束或进入 `waiting` 后任务落 `stopped`；停止期间可改标题/会话/指令，新增目标在编辑加入时由编辑 API 经同一受信读取能力一次性读取记水位（`baseline_origin='edit_join_read'`，保存 `wb1_cursor`＋`source_generation`＋当时水位，后续启动不得覆盖；该读取与监控循环共用同设备/账号串行占用）；软删除或移除目标使对应未决批次（含 `waiting`、`reconcile_hold` 中的未发送批次）转 `ended_by_*`，不得再恢复发送。并发启动仅允许同账号同稳定会话一个 `running` 且目标为 `active` 的归属，冲突在启动时明确报错。

2026-11-09 加性恢复入口：仅 `stopped` 任务中 `halted_reason='zero_send_retry_exhausted'` 的目标可由当前用户明确请求恢复。恢复请求只将目标置 `active`，保留 `halted_reason` 作为待重试标记，不建批；设备离线等启动失败时不会留下停止任务的 `pending` 批占用其他任务。随后原启动 API 核对设备/账号/权限和会话归属成功，在启动事务内新建 `pending/retry_count=0` 批，复制原失败批的冻结 `input_snapshot`、`batch_end_msg_id`、固定 `web_session_id`，使用当前任务的智能体/指令快照，并清除标记；原失败批及回执留作历史。`wb1_cursor`、`source_generation`、`processed_position`、`latest_seen_msg_id` 不变。失败批次无快照或已处理位置已达到批次上界时拒绝恢复；初始空会话的已处理位置可以是 `NULL`，其首条失败消息仍可恢复。同会话已有未决批拒绝启动建批。普通启动将其他 `halted` 目标纳入各自的恢复流程，`reconcile_hold` 仍沿原发送核定处理。仅增加后台与页面 API，不改 Device/Runtime/CLI wire 或既有批次 JSON schema。

只读监控缺回执时，`EXECUTION_UNKNOWN` 或 `TIMEOUT` 的目标继续保留游标、水位及未读消息。运行中的任务由原设备组补读，停止的任务在用户重新启动后补读。停止和读取用途切换可以清理 `monitor_scan` 与在途读槽，已保存的 `wb1_cursor` 始终用于下一次读取，包括此前按旧规则停住的目标。只有缺少已保存游标的目标才进入自动建基线，已失效的原游标由用户确认从最新消息恢复后替换。账号、源代次、会话归属和未决发送仍按既有规则核定。

### 4.1 Web 任务详情只读投影

既有 `GET /api/wecom-proxy-tasks/{task_id}` 由 Web 代理任务服务维护。详情增量返回可空的设备名称、企微账号名称、会话名称以及批次原消息摘要。设备名按任务的租户、用户及设备取配对记录。账号名取同租户、用户及企微账号已归档的本人可信显示名；会话名按同租户、用户、账号及会话标识取登记名称。

每批只投影该批结束记录中回复引用的消息 ID、发言人显示名及原文，原文取同一批的冻结输入。完整输入快照、其他消息及原始发言人 ID 不进入投影。名称或原文缺失时页面明确标示。投影字段为加性，既有客户端可继续读取原字段，旧服务端缺少新增字段时页面显示缺失态。数据库结构、Device API、Runtime、CLI 和批次结束 JSON v1 契约沿用既有版本。

## 5. 批次结束 JSON v1 与核定规则（P6 落点）

Runner 正常结束输出（服务端核定后存 `end_json`，页面据此展示）：

```json
{
  "schema_version": 1,
  "batch_id": "bpb_…",
  "task_id": "…", "session": "ws1.…", "runner_id": "runner_…",
  "batch_end_msg_id": 100,
  "needs_reply": true,
  "replies": [{
    "inbound_msg_ids": [97, 99],
    "text": "…",
    "receipt_id": "…",
    "verification": "local-record",
    "verification_detail": {"method": "local-record", "message_id": 110, "source_generation": "…"}
  }],
  "unanswered": [{"msg_id": 98, "reason": "send_failed", "cli_error": {"code": "…", "invocation_id": "…"}}]
}
```

- 字段来源：`receipt_id`/`verification`/`verification_detail.message_id`/`source_generation` 直接引用现有发送回执实际字段（`verification='local-record'`），页面文案仅称"本机客户端已记录发送"；`unanswered` 记原消息 ID、原因、CLI 错误码与调用/日志编号。**结束 JSON 不含发送状态转述字段**：Agent 只做"回复／不回复"二元决定与成功/未成功罗列，规则 3/4 的分流由后台依据**本批发送工具调用事实与已保存的原 CLI 发送回执**判定，不经 Agent 转述。非 JSON、缺必需字段记批次失败，不猜成功。
- **明确 @我是服务端核定事实，不是 Runner 自报**：服务端按本批监控读取消息的 `mentions`/`mentions_complete` 事实核定该批是否存在明确 @当前账号（`mentions_complete=false` 时不仅凭缺 @ 标记判定无人提及，结合原文交由智能体判断，不因此卡批）；核定结果不依赖结束 JSON 的自报字段。
- **服务端核定规则（按序判定）**：
  1. **正常无需回复**：`needs_reply===false`、`replies` 为空、零发送，且服务端核定本批无明确 @我 → 推进 `processed_position` 到 `batch_end_msg_id`，正常结束。`needs_reply===true` 的零发送批次不适用本条，落入规则 3 或 4。
  2. **至少一条确认发送即推进**：`replies` 中至少一条 `verification==='local-record'` → 推进本批上界；其余回复失败或仍为 `unknown` 只在 `unanswered` 展示，不阻塞推进；`unknown` 仅禁止**对该条发送**自动重发。此为设计 §9.3"个别未处理可丢失"规则，不以全批无 unknown 为推进前提。
  3. **重试一次**：不满足 1/2、零发送，且**本批没有发送工具调用，或所有发送调用的原回执都明确证明未执行发送动作**（明确失败、无副作用；含 @我门槛拒绝情形）→ 自动重试一次（新 `runner_id`、同批次冻结上界、指令快照与输入快照）；再失败该会话转 `halted` 停住并告知用户，其他会话继续。
  4. **只读对账、不重发**：本批**发生过发送调用，且有任何一次无法证明未执行发送动作**（含 `unknown`、`partial` 等结果不明或部分不明），且无任何已确认发送 → 批次转 `reconcile_hold` 只读对账；不自动重发、不推进，等待人工处理。
  5. **@我窄门槛**：仅拒绝"服务端核定的明确 @我＋全批无需回复＋零发送"作为正常结束（落入规则 3 重试路径）；**不设逐条 @ 门槛**，部分漏答由 `unanswered` 如实展示。

## 6. 受信 Runner 提交身份契约（P6 落点，本轮评审新增冻结）

- **受信 source：新增内部来源 `wecom_proxy`**（P1 冻结名称）。现有 `chat` 需用户 Bearer token、`scheduled` 为零历史，均不适配；`wecom_proxy` 由服务端内部提交，无用户请求令牌，**非零历史**——按固定 `web_session_id` 加载该会话历史＋活动摘要（区别于 `scheduled` 的 `zero_history` 语义）。
- **身份核定**：tenant/user 从 `bs_wecom_proxy_tasks` 持久行核定（创建时已认证固定），不经请求参数或模型上下文传入；模型用量与积分按该 tenant/user 记账（与 chat 同语义）。
- **Web session 登记与恢复**：`web_session_id` 由服务端在任务首次启动建基线时登记（复用现有 Web 会话存储语义）；跨批次、服务端重启、`waiting` 恢复均沿用同一 `web_session_id`；新任务新会话，不复用旧智能体的会话历史。
- **核对检查点（区分两处）**：`stop_requested` **仅在新批派发与 `waiting` 恢复排队时**核对为 `false`，停止请求不阻断已运行批次；已运行批次（含每次企微工具派发时）仅核对任务未软删、目标仍 `active`、智能体仍有权限，允许其完成至正常结束或进入持久等待。新批的确定性提交拒单触发持久退避。运行中任务在恢复权限后续跑原批次，已停止任务由用户重新启动。已受理批次在企微工具调用前遭遇撤权时，沿原授权检查拒绝本次调用并停止任务，由原发送核定处理已发生的动作。
- 任务指令经内部 `prompt_augmentations` 追加（现有 Web 网关不接受该字段，属内部受信路径既有机制，不新增 wire）。每批新 `runner_id`；批次创建时冻结 `instruction_snapshot`/`agent_id`/`batch_end_msg_id`，等待恢复沿旧快照，编辑后新指令只用于新批次。
- 工具装配：仅装配租户有权且该任务选定智能体的工具集＋企微读发（企微调用限定当前目标会话），不改智能体共享 profile；业务提示词不当设备/会话授权，工具调用仍按原 tenant/user、设备与目标校验。

## 7. 生产/消费可核对样例（CLI → Runtime → 后台）

1. **CLI（P2）**：`wecom_config_doctor` 的 `OperationResult.data` 展示 §2.1 结构（`mode='db'`＋`localdb_ready=true`＋`self_user_id` 非空＝通过样例；`mode='ui'` 且其余通过＝创建被拒并显示具体项样例）；`wecom_config_calibrate` 返回 §2.2 双点坐标样例与 `IDENTITY_UNCONFIRMED` 失败样例（外层 `code` 非 `OK`）。
2. **Runtime（P3）**：心跳 `capabilities` 含两个新能力串样例（新版插件）与缺失样例（旧版插件，其余能力串不变）；`wecom_config_doctor` invocation 请求/结果经原 Device 通路的样例；启动运行条件核对不要求配置工具能力的样例（旧客户端上已存在任务可启动）。
3. **后台（P4–P6）**：创建落库样例（任务＋两目标）；首次启动建基线样例（`wb1_cursor`＋`source_generation` 置当前水位、历史不计新事件）；停止请求样例（`stop_requested=true` 期间不派新批、**已运行批次不受阻断**、当前批结束后落 `stopped`）；监控读发现新 peer 消息 → 建 `pending` 批次（冻结上界＋**`input_snapshot` 写入本批消息原文与身份**）→ 派发 Runner → `end_json` 落库 → `processed_position` 推进样例；服务端重启后从 `input_snapshot` 恢复同批内容样例（游标已前移仍不重读最新页）；消息 100/101–109/本人 110 位置样例（推进只到 100，下批从 101 起）；"部分回复 unknown 但有一条 local-record 确认→仍推进"样例；**`needs_reply=true` 零发送、回执证明未发送→重试一次→`halted`** 与 **回执无法证明未发送（unknown/partial）→`reconcile_hold`** 的分流样例（两者不得互混）；软删除仅在停止后执行样例；编辑加入目标保存 `wb1_cursor`＋代际＋水位样例。

## 8. 兼容与回退

- 本契约全部为**加性**能力：Device wire 仅能力数组新增元素；invocation/result、binding、claim/permit、ACK、恢复与计费通路不变；不提高旧客户端全局最低版本。
- 旧 Runtime＋旧 CLI（缺两个配置工具能力串）：仅**新任务创建检查**不可用并给出具体原因；已存在任务的启动、运行、恢复不受影响（启动只核对 §3 运行条件）。原三业务工具、页面目录、发送对账、任务恢复、结果上报、计费全部保持。发布兼容验证覆盖"只升级服务端、客户机保持旧版本"组合。
- 回退：服务端关闭代理功能入口**并停止后台派发**——监控循环不再发起监控读、不再建批/派发；已存在任务按既定停止语义处理：执行中 Runner 跑完或进入 `waiting` 后任务落 `stopped`，`waiting`/`reconcile_hold` 批次保留、不自动恢复发送，功能恢复后经用户"启动"再排队。无 schema 回滚需求。

## 9. 决议记录（2026-11-08 设计者评审裁决）

| # | 决议点 | 裁决 |
|---|---|---|
| Q1 | 监控循环宿主 | **现有 `background_runner` 进程**内按设备＋账号运行逻辑监控循环；"专属监控服务"指内部职责，不是新部署单元 |
| Q2 | doctor 账号核定 | doctor 返回 `self_user_id`（`data.self_user_id`）作为创建时当前登录账号核定值；创建检查通过时必须非空，且与标定、目录来源账号一致 |
| Q3 | 编辑加入水位读取 | **编辑 API 经同一受信读取能力发起一次性读取**（停止期间无运行监控循环），共用设备串行占用；须保存返回的 `wb1_cursor`、源库代际和当时水位——仅 `latest_seen_msg_id` 不足以保证启动后从编辑时点继续读；无需新 CLI 工具或独立通道 |
| Q4 | 队列载体 | 批次表即回答队列，不建独立队列表；监控读与 Runner 的互斥由同设备/账号队列占用规则保证 |
| Q5 | 能力串命名 | 工具名即能力串；能力上报不使配置工具进入模型工具集 |
| Q6 | 配置工具 schema 形状 | 复用现有 doctor/calibrate 结果加字段；按真实 `OperationResult.data` 结构呈现样例，不另造精简格式 |
