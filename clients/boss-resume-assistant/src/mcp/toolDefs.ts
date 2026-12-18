/**
 * 21 个 MCP tool 的契约定义（实施规格 m02 §6 / 标准 §5 / 设计 §10.8 / §10.9；boss_open_chat
 * 2026-08-27；boss_overlay_inspect/dismiss 弹层自愈原语 2026-08-31；详情页打招呼三件套
 * boss_open_detail/boss_greet_detail/boss_close_detail 2026-09-28 筛选主路径）。
 *
 * zodShape 是 registerTool 的输入；manifest digest 用同一来源推导的 JSON Schema，
 * 保证「Host 看到的 schema」与「manifest digest 的 schema」同源（SDK 1.30.0 内部同样
 * 用 zod v4 toJSONSchema 生成 list_tools 的 inputSchema）。
 *
 * 写动作硬上限在 schema 层收紧（设计 §14）：greet 单次最大 3、accept 最大 1、reject 固定 1；
 * resume_batch 上限 3。2026-12-14 本机首批 3 份耗时 53.76 秒，含打开、滚动、拼接和关闭。
 * 实际耗时随设备和简历长度变化，完整样本见 docs/plans/plan-boss-resume-read-speedup.md。
 * CLI/operation 层的上限（10）不变。
 */
import { z } from 'zod'
import { CARD_ACTIVITIES, rankedReference } from '../main/boss/LoadedCandidateNavigation.js'

const followupTarget = z.object({
  resume_id: z.number().int().positive(), name: z.string().min(1), job: z.string().min(1),
  account: z.string().regex(/^[a-f0-9]{64}$/), avatar: z.string().regex(/^[a-f0-9]{64}$/),
}).strict()
const followup = followupTarget.optional().describe('服务端已核验的招呼简历绑定，跟进时打开并复核会话')
const activity = z.array(z.enum(CARD_ACTIVITIES)).min(1).optional()
  .describe('点击前按姓名旁活跃度精确匹配任一所选标签，无标记或不匹配则跳过，无需 VIP')
const cardAge = z.object({ min: z.number().int().min(16).max(80).optional(), max: z.number().int().min(16).max(80).nullable().optional() }).strict().optional()

const ranked = z.object({
  job_id: z.string().uuid(), contact_limit: z.number().int().positive(),
  screen_limit: z.number().int().positive().optional(), segment_size: z.number().int().positive().optional(),
  segment_limit: z.number().int().positive().optional(),
}).strict().optional()
import { sanitizeBossFilterInput } from '../main/operations/bossFilterSanitize.js'

/**
 * boss_filter 维持预处理字段的容错预处理（设计「插件独立容错」2026-11-13）：MCP 严格校验前
 * 清洗 filters/age/引用类字段，与 CLI filter 命令、operation 入口共用同一 sanitizeBossFilterInput 规则。
 * zod v4 下 preprocess 字段的 JSON Schema 输出取 inner（io:'input'，与 SDK list_tools 同源）。
 *
 * R5（2026-11-13）：experience/salary/educations/first_degree_only 不再走预处理——这四处放宽为
 * 云端 BossFilterInput 同形态（null / 任意字符串项）后，原始形态经 zod 到达 operation 清洗并出具
 * filter_evidence（回执核对豁免依据）；仍在预处理层删除的值穿不过 SDK、无法出具请求项证据。
 */
function bossFilterField(key: 'filters' | 'options_ref' | 'age'
  | 'membership_hint' | 'membership_account_ref', inner: z.ZodTypeAny): z.ZodTypeAny {
  return z.preprocess((value) => sanitizeBossFilterInput({ [key]: value }).input[key], inner)
}

export interface BossToolDef {
  name: string
  /** 中文标题 */
  title: string
  description: string
  /** registerTool 的 zod raw shape */
  zodShape: Record<string, z.ZodTypeAny>
  annotations: {
    title: string
    readOnlyHint: boolean
    destructiveHint: boolean
    idempotentHint: boolean
    openWorldHint: boolean
  }
}

const TOOL_DEFINITIONS: BossToolDef[] = [
  { name: 'boss_recovery_probe', title: '恢复只读观察', description: 'Host专用：只连接已有Chrome并读取固定标签，不点击、不激活、不恢复业务',
    zodShape: { expectation: z.discriminatedUnion('kind', [z.object({ kind: z.literal('navigation'), target: z.enum(['recommend', 'chat']) }).strict(), z.object({ kind: z.literal('clear_filter') }).strict(), z.object({ kind: z.literal('filter'), count: z.number().int().nonnegative().optional() }).strict()]).optional() }, annotations: { title: '恢复只读观察', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  {
    name: 'boss_filter',
    title: '设置筛选条件',
    description:
      '在 BOSS 直聘「推荐牛人」页设置筛选面板：旧经验/学历/薪资或当前页面动态filters行（替换语义，先清除残留再选）。' +
      '写动作：会改动页面上的筛选状态。至少提供一个条件，未提供的维度会清空，不保留原值。' +
      '先用 boss_filter_options 查实际行与档位，将职位默认要求与用户当轮补充条件合并，不回写职位库；新增行使用精确filters。' +
      'age 仅在该次 boss_filter_options 返回的 supported_fields 含 age 时可用（旧设备）；否则传入会在触达页面前被拒绝，年龄条件在 boss_resume_batch 传 age。' +
      '只提交探查中已确认且可匹配的条件；未匹配或不可读的条件跳过，简要告知并继续其余筛选，不声称全部满足。全部未匹配时不调用空筛选或清除。' +
      '结果 substitutions 如有档位替换，须向用户转述实际档位；' +
      '扩展行不做模糊映射。经验/学历/求职状态可在filters中多选；先查membership/groups，未知会员有高级请求须先询问用户，再传membership_hint。' +
      '真实非VIP或确定付费证据优先于提示；只执行普通项并明确回报skipped_filters。院校附属第一学历用first_degree_only。',
    zodShape: {
      // R5 放宽四处（与云端 BossFilterInput 可放行形态对齐）：null/空白串原样到达 operation，
      // 由统一清洗跳过并出具 filter_evidence；其余无效形态（非字符串等）云端本就拒绝，不放宽
      experience: z.string().nullable().optional().describe('经验档位，如 "5-10年"；省略会清空该维度'),
      educations: z.array(z.string()).nullable().optional().describe('学历档位列表，可多选，如 ["本科","硕士"]；省略会清空该维度'),
      salary: z.string().nullable().optional().describe('薪资档位，如 "10-20K"；省略会清空该维度'),
      filters: bossFilterField('filters', z.array(z.object({ label: z.string().min(1), options: z.array(z.string().min(1)).min(1) }).strict()).optional()
        .describe('当轮扩展条件，使用 boss_filter_options 返回的实际行标签和精确选项；如 [{label:"性别",options:["男"]}]。与职位默认条件合并，同一行只传一次，不回写职位库')),
      options_ref: bossFilterField('options_ref', z.string().min(1).optional().describe('云端能力探查引用，Provider接受但不消费；保持调用与恢复意图一致')),
      age: bossFilterField('age', z.object({ min: z.number().int().min(16).max(45).optional(), max: z.number().int().min(16).max(45).nullable().optional() }).strict().optional()
        .describe('仅当同次 boss_filter_options 返回的 supported_fields 含 age 时使用：16至45岁整数范围，如25岁以上传{min:25,max:null}；否则传入会在触达页面前被拒绝，年龄改在 boss_resume_batch / boss_resume_next 传 age')),
      membership_hint: bossFilterField('membership_hint', z.enum(['vip', 'non_vip']).optional().describe('仅在头像无法可靠判断会员时使用用户本次明确回答；不能覆盖真实非VIP或付费证据，不能跨账号沿用')),
      membership_account_ref: bossFilterField('membership_account_ref', z.string().regex(/^[a-f0-9]{64}$/).optional().describe('使用未知会员的用户提示时必传最近boss_filter_options返回的account_ref；当前账号不匹配则动作前停止')),
      first_degree_only: z.boolean().nullable().optional().describe('院校筛选附属的只看第一学历；true必须同时选择院校，需VIP权益，结果回显实际勾选值'),
    },
    annotations: { title: '设置筛选条件', readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_clear_filter',
    title: '清空筛选条件',
    description: '清空 BOSS 直聘「推荐牛人」页的全部筛选条件（开面板 → 清除 → 确定，徽章计数归零校验）。写动作。',
    zodShape: {},
    annotations: { title: '清空筛选条件', readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_goto',
    title: '跳转页面',
    description:
      '点击 BOSS 直聘左侧导航菜单跳转页面：recommend=推荐牛人，chat=沟通（看打招呼回复/附件简历请求）。' +
      '已在目标页时自动跳过（幂等）。无外部写副作用。',
    zodShape: {
      target: z.enum(['recommend', 'chat']).describe('目标页面：recommend=推荐牛人，chat=沟通'),
    },
    annotations: { title: '跳转页面', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_greet',
    title: '打招呼',
    description:
      '在 BOSS 直聘「推荐牛人」页逐个点击「打招呼」向候选人发起沟通（外部写动作，单次最大 3 人）。' +
      '当前屏点完自动向下滚动，到底或达到 limit 结束；触发付费墙（职位无开聊权益）会立即停止并返回 PAYWALL。' +
      '定向模式：传 names 姓名清单时先配对卡片姓名再点击，只向姓名精确匹配（trim 相等）的候选人打招呼，' +
      '配对失败的卡片一律跳过（宁可不打，不能打错）；结果返回 greeted_names（实际打过的人）与' +
      ' missing_names（当前已加载列表未找到或卡片变化后无法定位的人），汇报时必须以此为准、绝不声称给未打的人打过招呼。' +
      '已加载列表支持直接上下定位；重名和未找到项跳过，先完成其他唯一目标。ambiguous_names包含各卡片的编号、card_info摘要、优势与candidate_ref；用户澄清后用boss_greet_selected精确选择，用于事后请用户确认；不要求初始名单带优势。' +
      '前置要求：当前在推荐牛人列表页，否则返回 WRONG_PAGE。',
    zodShape: {
      limit: z
        .number()
        .int()
        .min(1)
        .max(3)
        .default(1)
        .describe('打招呼人数上限：默认 1，单次最大 3；定向模式（传 names）自动取 max(limit, names 数量)，默认 1 不会截断名单'),
      names: z
        .array(z.string().min(1))
        .min(1)
        .max(3)
        .optional()
        .describe(
          '定向打招呼：候选人姓名清单（1-3 个，精确匹配卡片上的姓名）。' +
            '推荐/筛选后向指定候选人打招呼必须传（列表顺序与名单顺序不保证一致，不传会打错人）；' +
            '姓名配对失败的卡片一律跳过，打给谁以返回的 greeted_names 为准',
        ),
    },
    annotations: { title: '打招呼', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_lookup_candidates',
    title: '查询同名候选人卡片',
    description: '只读查询推荐牛人页已加载的指定姓名（1-3 个），返回卡片摘要、编号、优势及candidate_ref。初始名单仍用boss_greet先处理唯一目标；引用过期用本工具刷新并重新对应。不会滚动或打招呼，不包含非筛选结果推荐。',
    zodShape: { names: z.array(z.string().trim().min(1).max(30)).min(1).max(3).describe('待澄清的姓名，初始不要求用户提供优势') },
    annotations: { title: '查询同名候选人卡片', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_greet_selected',
    title: '向选定卡片打招呼',
    description: '按评分模式仅按云端分段回执的原引用逐人发送。人工名单仅向用户明确选定的单个同名候选人打招呼（外部写动作）。Agent根据用户口语与之前展示的编号/card_info唯一对应，将原工具回执的name和candidate_ref原样传入。不得编造引用、猜选、退回姓名-only或详情页绕过；无法唯一对应继续询问。引用过期先boss_lookup_candidates刷新并重新确认对象。effect=unknown禁止重试。',
    zodShape: {
      name: z.string().trim().min(1).max(30).describe('用户选定的卡片姓名'),
      candidate_ref: z.union([z.string().length(91).regex(/^boss-card-v1:\d{13}:[a-f0-9]{64}$/), z.string().regex(rankedReference)]).describe('原卡片工具回执中的精确引用，用户不必输入该引用'),
    },
    annotations: { title: '向选定卡片打招呼', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_accept_resume',
    title: '同意接收附件简历',
    description:
      '在 BOSS 直聘「沟通」页逐个打开「对方想发送附件简历」的会话并点「同意」接收简历（外部写动作，单次固定 1 人）。' +
      '同意后默认点开附件预览再关闭（preview 可关）。不在沟通页时自动先跳转。',
    zodShape: {
      limit: z.number().int().min(1).max(1).default(1).describe('同意人数：固定 1（产品硬上限）'),
      preview: z.boolean().default(true).describe('同意后点开附件简历预览再关闭（默认开启）'),
    },
    annotations: { title: '同意接收附件简历', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_reject_current',
    title: '标记当前候选人不合适',
    description:
      '把 BOSS 直聘「沟通」页当前会话的候选人标记为「不合适」（外部写动作，每次固定 1 人）。' +
      '弹确认层自动点确定；若弹出原因选择层会停止并提示人工处理（绝不自动乱选原因）。',
    zodShape: {},
    annotations: { title: '标记当前候选人不合适', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_interview_demo',
    title: '约面试表单填充演示',
    description:
      '演示填充 BOSS 直聘「沟通」页当前会话的约面试表单：逐字填备注 + 面试时间选明天，然后点「取消」关闭。' +
      '⚠️ 只填不发送（sent 恒为 false），无外部写副作用。',
    zodShape: {
      remark: z.string().min(1).max(140).optional().describe('备注内容（缺省用默认文案，表单上限 140 字）'),
    },
    // 注解与 runtime 受信写集合（BOSS_WRITE_TOOLS）对齐：interview_demo 沿用历史归类为写（契约 2.20 注解审计）
    annotations: { title: '约面试表单填充演示', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  },
  {
    name: 'boss_send_to',
    title: '打开联系人会话并发送消息',
    description:
      '在 BOSS 直聘「沟通」页打开指定联系人的会话后逐字输入消息并发送（外部写动作）。' +
      '打开会话走统一切换链路（与 boss_open_chat 同源）：已在目标会话零点击（via=already）/' +
      '搜索找人（via=search）/ 会话列表兜底（via=list），带头部身份校验防止串错会话。' +
      '默认真发送；dry_run=true 时只输入不点发送（测试链路）。' +
      '前置要求：当前在沟通页（不在时自动跳转）；联系人存在且可达，否则报错。',
    zodShape: {
      to: z.string().min(1).describe('联系人姓名（精确，与会话列表/头部姓名 trim 全等）'),
      followup,
      reply_verified: z.boolean().optional().describe('服务端已核验原简历回复'),
      exchange: z.enum(['phone','wechat']).optional().describe('仅明确授权时，与 followup 一同传入，单渠道申请交换，不附正文'),
      message: z.string().min(1).optional().describe('要发送的消息内容'),
      dry_run: z.boolean().default(false).describe('只输入不点发送（测试链路，默认 false 真发送）'),
    },
    annotations: { title: '打开联系人会话并发送消息', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_send_current',
    title: '向当前会话发送消息',
    description:
      '在 BOSS 直聘「沟通」页向当前已选中的会话逐字输入消息并发送（外部写动作）。' +
      '默认真发送；dry_run=true 时只输入不点发送（测试链路）。' +
      '前置要求：当前在沟通页且已选中一个会话（右侧面板有发送按钮），否则返回 WRONG_PAGE（请先选会话）。',
    zodShape: {
      message: z.string().min(1).describe('要发送的消息内容'),
      dry_run: z.boolean().default(false).describe('只输入不点发送（测试链路，默认 false 真发送）'),
    },
    annotations: { title: '向当前会话发送消息', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_followup_batch',
    title: '按后台主动招呼记录检查回复和申请交换',
    description: '限后台授权的一次批量操作。逐人核验身份、未读角标或已确认回复，仅申请授权渠道。',
    zodShape: {
      channel: z.enum(['phone','wechat','both']),
      items: z.array(followupTarget.extend({ replied: z.boolean(), expires_at: z.number().int().positive() })).min(1).max(5),
    },
    annotations: { title: '批量跟进', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_read_chat',
    title: '读取会话消息与未读清单',
    description:
      '读取 BOSS 直聘「沟通」页当前会话的消息流（谁发了什么：me/them/system + 正文 + 时间 + 我方消息已读状态）' +
      '与左侧列表全部未读会话清单（姓名/未读条数/时间/最后一条预览，含视口外全部）及左导航「沟通」总未读徽章。' +
      '纯只读：单次快照，不点击、不输入、不切换会话。可选 contact 校验当前打开的会话是否为该联系人（trim 全等），' +
      '不匹配时报错（会话存在但未打开请先切换；不存在则返回可用联系人名单）——本工具绝不自动切换会话。' +
      '前置要求：当前已在沟通页（不在时返回 WRONG_PAGE，请先 boss_goto chat，不自动跳转）且已打开一个会话。',
    zodShape: {
      followup,
      contact: z.string().min(1).max(30).optional().describe(
        '可选：联系人姓名。校验当前打开的会话是否为该联系人；不匹配时报错并列出可用联系人，绝不自动切换会话',
      ),
    },
    annotations: { title: '读取会话消息与未读清单', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_inbound_scan',
    title: '扫描牛人主动打招呼名单',
    description:
      '在 BOSS 直聘「沟通」页选定职位并切到「牛人发起」标签，返回主动向我方打招呼的候选人名单' +
      '（姓名/职位/时间/未读数/candidate_ref 与服务端入库用身份摘要）。' +
      'job_name 必须与沟通页职位下拉的职位名一致（「 _ 」前文本精确匹配）；匹配 0 或多个会报错并列出可选项。' +
      '只读：不打开会话、不读简历；选职位与标签借用真实鼠标约 3-6 秒，期间勿动鼠标。' +
      '返回列表当前窗口的全部条目，由服务端过滤已处理后再截取；引用 30 分钟内有效，' +
      '对同一会话用 boss_inbound_read 打开。前置：不在沟通页时自动先跳转。',
    zodShape: {
      job_name: z.string().min(1).max(100).describe('目标职位名（精确，沟通页职位下拉「 _ 」前文本，与职位库职位名一致）'),
    },
    annotations: { title: '扫描牛人主动打招呼名单', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_inbound_read',
    title: '读取牛人主动会话简历',
    description:
      '打开「牛人发起」名单中的一个会话：按 candidate_ref 唯一定位（同名牛人靠引用区分；过期或已不在名单返回 ' +
      'NO_MATCHING_CANDIDATES，提示重新扫描），核验身份四元组、牛人主动且我方未回复后读取在线简历' +
      '（滚动分段截图拼接，文本由云端多模态模型识别）。' +
      '非牛人主动返回 skipped=not_inbound；我方已回复返回 skipped=already_replied；未开放在线简历返回 ' +
      'skipped=no_online_resume——三种都不读简历、不入库、不扣费。' +
      '成功返回与 boss_resume_detail 同契约的拼接长图，另带 boss_target 与 inbound 标记（来源=牛人主动）。' +
      '列表视口外自动逐格滚动（真实滚轮），点击/滚动借用真实鼠标约 30 秒，期间勿动鼠标；读完自动关闭简历浮层。',
    zodShape: {
      name: z.string().min(1).max(30).describe('候选人姓名（与 boss_inbound_scan 名单一致）'),
      candidate_ref: z.string().regex(/^boss-inbound-v1:\d{13}:[a-f0-9]{64}$/).describe('boss_inbound_scan 返回的引用；不可按姓名猜选'),
      job_name: z.string().min(1).max(100).describe('职位名（与扫描一致；页面选择被改动时自动核对并恢复）'),
    },
    annotations: { title: '读取牛人主动会话简历', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_inbound_reply',
    title: '回复牛人主动会话并申请交换',
    description:
      '在 BOSS 直聘「沟通」页对已核验的牛人主动会话原样发送职位管理里配置的「主动应答」话术' +
      '（正文由服务端按简历关联职位解析后随调用下发），随后按微信→电话顺序' +
      '申请交换联系方式（真实写动作）。按身份四元组唯一定位会话，发送前再次核验牛人主动且我方' +
      '未回复；非牛人主动（not_inbound）或我方已回复（already_replied）时不发送任何内容。' +
      '每份简历至多回复一次；任一步结果未知即停止后续步骤（渠道记 unknown/skipped），绝不重复' +
      '输入或盲发。仅对评分达标、已关联职位且配置了「主动应答」话术的牛人主动简历使用。',
    zodShape: {
      // 服务端派发前解析后随调用下发的参数（Runtime 原样交给 MCP tools/call，按本 shape 校验）
      followup: followupTarget.describe('服务端按简历行 boss_target 组装的简历身份绑定（含 resume_id）'),
      message: z.string().min(1).max(2000).describe('要原样发送的话术正文（服务端解析的「主动应答」话术原文）'),
      exchange: z.enum(['both', 'wechat', 'phone']).optional().describe('申请交换的渠道：both=微信+电话 / wechat / phone；缺省 both'),
    },
    annotations: { title: '回复牛人主动会话并申请交换', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'boss_open_chat',
    title: '打开指定联系人的会话',
    description:
      '在 BOSS 直聘「沟通」页切换到指定联系人的会话（不发任何消息）：已在目标会话时零点击返回（via=already）；' +
      '否则优先搜索找人进入对话，搜索失败回退点击左侧会话列表项（视口外自动滚动）。' +
      '返回 via=already/search/list 告知实际路径；打开后用 boss_read_chat 读取消息。' +
      '联系人不存在/同名多命中/切换未生效会报错（附可用联系人名单），绝不盲点。' +
      '前置要求：当前已在沟通页（不在时返回 WRONG_PAGE，请先 boss_goto chat，不自动跳转）。' +
      '无外部写副作用（只切换显示的会话），但搜索/列表点击与姓名输入借用真实鼠标约 3-10 秒，期间勿动鼠标。',
    zodShape: {
      contact: z.string().min(1).max(30).describe('联系人姓名（精确，与头部/会话列表姓名 trim 全等）'),
    },
    annotations: { title: '打开指定联系人的会话', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_overlay_inspect',
    title: '导出弹层识别候选清单',
    description:
      '采集当前页面主文档全部文本节点（text + 坐标 + class），供上层判断是否存在遮挡弹层' +
      '（广告/功能引导弹窗）并定位关闭控件。纯只读单次快照，不点击、不输入、不滚屏，无页面前置。' +
      '弹层盖顶导致其它工具失败（UI_CHANGED/BUSY）时，先调本工具导出候选再决定关闭动作。' +
      '传 request_id 与 visual_context 时通过后台 API 诊断网页截图并按后台费率计费；返回页面判断、独立动作错误及单次 recovery_ref。' +
      '视觉模式复用同一恢复原语，是否可重做原业务由 CLI 本地策略决定；同请求回执未知时用原 request_id 取回。',
    zodShape: {
      request_id: z.string().uuid().optional().describe('视觉请求 UUID；取回时必须复用同一值'),
      visual_context: z.record(z.string(), z.unknown()).optional().describe('视觉 API v2 的操作事实与可用鼠标关闭能力；后态验证不可建议动作'),
      observation_mode: z.enum(['page', 'window']).optional().describe('默认网页截图；window 激活绑定 BOSS 标签后观察其 Chrome 窗口，同请求不能换观察空间'),
      retrieve_only: z.boolean().optional().describe('只取回同一请求回执，不重新截图或调用模型'),
    },
    annotations: { title: '导出弹层识别候选清单', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_overlay_dismiss',
    title: '关闭页面弹层',
    description:
      '点击关闭当前页面最上层的弹窗/引导弹层：按传入的关闭控件文本定位并真实鼠标点击，' +
      '点击后校验弹层已消失。⚠️ 仅接受关闭语义白名单文案（关闭/知道了/我知道了/以后再说/下次再说/' +
      '暂不/取消/跳过/不再提醒/残忍拒绝/稍后再说/× 等），非白名单文本直接拒绝——' +
      '绝不点击「领取/立即打开/开通」类按钮，不产生任何业务副作用。' +
      '也可仅传 inspect 返回的 recovery_ref：按后台已校验的关闭点击建议核验绑定观察后消费一次；只返回输入已投递，必须再做视觉后态验证。',
    zodShape: {
      text: z.string().min(1).max(20).optional().describe('关闭控件的精确文本（与 recovery_ref 互斥）'),
      recovery_ref: z.string().uuid().optional().describe('inspect 返回的本机单次视觉关闭引用；不能传任意坐标'),
    },
    annotations: { title: '关闭页面弹层', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_list_jobs',
    title: '列出当前招聘者所有职位',
    description:
      '在 BOSS 直聘「推荐牛人」页打开职位下拉，解析并返回当前招聘者的全部职位列表（职位名/城市/薪资/点击坐标/是否待开放）。' +
      '只读：不改变任何职位状态（但会借用真实鼠标点开下拉，操作期间勿动鼠标）。' +
      '每个职位标注 pending（待开放/未发布，项右侧有「待」徽章）——切到待开放职位会导致页面异常，select-job 会拒绝这类职位。' +
      '用于在 select-job 前确认精确职位名（用户口述的职位名可能不精确）。前置要求：当前在推荐牛人页，否则返回 WRONG_PAGE。',
    zodShape: {},
    annotations: { title: '列出当前招聘者所有职位', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_select_job',
    title: '切换当前招聘职位',
    description:
      '在 BOSS 直聘「推荐牛人」页切换当前招聘职位到指定职位名（精确匹配，外部写动作）。' +
      '仅切职位，不加载云端职位要求、不设置筛选条件；改变职位会改变候选列表。' +
      'job_name 必须是 list-jobs 返回的精确职位名（CLI 内部不做模糊匹配，匹配 0 或多个都报错）。' +
      '若目标职位待开放（pending=true），点击前直接拒绝（切到未发布职位会致页面异常），请改选已开放职位。' +
      '前置要求：当前在推荐牛人页，否则返回 WRONG_PAGE。切换后会校验职位框文本已变更，未生效则报错。',
    zodShape: {
      job_name: z.string().min(1).describe('目标职位名（精确，用 list-jobs 查看，如 "PHP开发工程师"）'),
    },
    annotations: { title: '切换当前招聘职位', readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_filter_options',
    title: '查询筛选可选档位',
    description:
      '只读探查 BOSS 直聘「推荐牛人」页会员三态、普通/VIP分组及当前可见行与控件（含多选标记）；推广VIP标记不是会员证明，非VIP不展开高级区。年龄条件不在页面筛选里设置，有年龄要求时在 boss_resume_batch 传 age。' +
      '读完后自动收起面板还原页面。用于把用户口语化的筛选要求（如 15k-20k、5年以上、本科及以上）' +
      '映射成页面实际存在的精确档位，再调 boss_filter。前置要求：当前在推荐牛人页，否则返回 WRONG_PAGE。' +
      '局部不可读时返回probe_complete=false与unreadable_rows，rows中的已确认条件仍可继续使用；只提交可匹配子集，未匹配跳过并简要告知，不声称全部满足。全部未匹配时不调用空筛选或清除。' +
      '开/收面板借用真实鼠标约 2 秒，期间勿动鼠标。',
    zodShape: {},
    annotations: { title: '查询筛选可选档位', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_resume_detail',
    title: '读取候选人简历详情入库',
    description:
      '读取 BOSS 直聘当前打开的候选人在线简历详情（推荐牛人页或沟通页均可，前提已点开候选人详情，否则 WRONG_PAGE）。' +
      '简历是 canvas 像素渲染（DOM 抓不到文字），通过「滚动分段截图 → 重叠拼接」采集拼接长图，' +
      '文本由云端多模态模型识别（2026-09-17 去 OCR 化，客户端零本地 OCR 依赖）。' +
      '结果按简历库契约返回：candidate_name（必传，缺省直接报错）、' +
      'job_name（推荐页当前招聘职位）、拼接长图 base64（云端识别后入库，图片绝不进对话上下文）。' +
      '姓名来源=非截图识别（显式入参）：云端识别后会做姓名交叉校验，未在识别文本头部命中会报错（疑似打开的不是该候选人的简历）。' +
      '只读：无外部写副作用；但滚动借用真实鼠标约 1-2 秒，操作期间勿动鼠标、勿遮挡 Chrome 窗口。' +
      '可选 save_image_to 保存拼接长图（PNG）。',
    zodShape: {
      candidate_name: z.string().min(1).max(30).optional().describe(
        '必传：智能体会话上下文已知的候选人姓名；未传直接报错。姓名来源=非截图识别（显式入参+云端交叉校验）',
      ),
      save_image_to: z.string().min(1).optional().describe('可选：拼接长图保存路径（PNG）；缺省不保留图片'),
    },
    // 入库为外部写（runtime 受信写集合含 resume_detail，契约 2.20 注解审计对齐）
    annotations: { title: '读取候选人简历详情入库', readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_resume_batch',
    title: '批量读取牛人简历入库',
    description:
      '在 BOSS 直聘「推荐牛人」页逐个点开当前视口的牛人卡片 → 读取在线简历（滚动分段截图拼接，文本由云端多模态模型识别）→ 自动关闭 → 下一份。' +
      '结果 resumes 数组按简历库契约返回（姓名=卡片 DOM 配对，唯一来源；' +
      '配对失败的记 failures 跳过，绝不错名入库；job_name 取当前招聘职位；' +
      '含拼接长图 base64，云端识别文本后逐份存入简历库，只返回紧凑摘要）。' +
      '单份失败（打开超时/读取失败/姓名无法确定/云端姓名交叉校验不过）记入 failures 后继续下一份。' +
      '前置要求：当前在推荐牛人列表页，否则返回 WRONG_PAGE。' +
      '只读当前视口，不排除历史，重复调用可能重读；不改变职位或筛选条件。limit为单批容量，不是任务总量。' +
      'data.continuation包含available、reason、tool、arguments；available=true时arguments可传给tool续读，limit另行指定。' +
      'processed_names包括失败尝试；stop_reason为本批停止原因，no_progress/search_limit不代表全列表读完。' +
      '只读：无外部写副作用；但每份简历滚动借用真实鼠标约 30 秒，操作期间勿动鼠标、勿遮挡 Chrome 窗口。',
    zodShape: {
      ranked,
      limit: z.number().int().min(1).max(3).default(1).describe('本次调用最多读取1～3份，省略为1；不是整项任务总量，实际成功数可能更少'),
      save_dir: z.string().min(1).optional().describe('可选：拼接长图保存目录（每份存 <姓名>.png）；缺省不保留图片'),
      activity,
      age: cardAge
        .describe('年龄条件：职位要求或用户条件含年龄时必须传（点击候选人卡片进入详情前先按列表卡片上的年龄匹配，不符合则跳过不点击；如25-35岁传{min:25,max:35}，25岁以上传{min:25,max:null}），没有年龄条件时不传；不受会员状态影响'),
    },
    // 入库为外部写（runtime 受信写集合含 resume_batch，契约 2.20 注解审计对齐）
    annotations: { title: '批量读取牛人简历入库', readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_resume_next',
    title: '继续读取未处理简历',
    description: '在推荐牛人页排除已尝试姓名并读取新候选人，当前视口耗尽后自动滚动，最多扫描30屏。' +
      '不切职位、不修改筛选；职位不符拒绝，筛选档位尚未硬校验。按姓名排除可能跳过同名不同人。' +
      'limit为单批容量；返回结构与boss_resume_batch一致，data.continuation给出累计排除后的下一批参数。' +
      'available=false表示不能直接续读，reason说明原因；无进展或搜索上限不等于全列表读完。旧版本拒绝新工具。',
    zodShape: {
      limit: z.number().int().min(1).max(3).default(3).describe('本次最多读取1～3份，省略为3；不是任务总量，按剩余份数设置'),
      ranked,
      ranked_scope: z.string().regex(/^[a-f0-9]{64}$/).optional(),
      exclude_cards: z.array(z.string().regex(/^[a-f0-9]{64}$/)).max(999).optional(),
      exclude_names: z.array(z.string().trim().min(1).max(30)).min(1).max(999).describe('本轮累计已尝试姓名，包含成功与失败项；来自上一批continuation.arguments，累计到1000停止'),
      expected_job_name: z.string().trim().min(1).max(100).describe('原页面职位的精确名称；与当前页面不符时拒绝读取'),
      activity,
      age: cardAge
        .describe('可选：年龄沿用本轮首批 boss_resume_batch 的 age（续筛参数自动继承，无需改动）；点击候选人卡片前先匹配卡片年龄，不符合则跳过不点击'),
      continue_from: z.string().uuid().optional().describe('云端历史引用，仅用于可信历史关联'),
    },
    // 入库为外部写（runtime 受信写集合含 resume_next，契约 2.20 注解审计对齐）
    annotations: { title: '继续读取未处理简历', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: false },
  },
  {
    name: 'boss_open_detail',
    title: '打开候选人简历详情',
    description:
      '在 BOSS 直聘「推荐牛人」页按姓名找到候选人卡片并点开其在线简历详情（详情保持打开，供 boss_resume_detail 读取）。' +
      '当前屏没有目标时自动滚动查找（上限 30 屏），找不到会报错并列出当前屏可见姓名。' +
      '打开后校验详情画布顶部区候选人姓名与预期一致（防打错人）。' +
      '默认boss_open_detail → boss_resume_detail评分入库 → boss_close_detail，等待人工审核名单；用户明确选择直接打招呼才启用boss_greet_detail。' +
      '前置：已在推荐牛人页（不在时先 boss_goto recommend）。点击与找人滚动借用真实鼠标，期间勿动鼠标。',
    zodShape: {
      activity,
      age: cardAge.describe('按卡片年龄筛选，人工点名不套用岗位条件'),
      name: z.string().min(1).max(30).describe('候选人姓名（精确，与推荐列表卡片姓名 trim 全等）'),
    },
    // 只切换显示的详情页，无外部写副作用（runtime 受信写集合不含 open_detail，契约 2.20 注解审计对齐）
    annotations: { title: '打开候选人简历详情', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_greet_detail',
    title: '详情页打招呼',
    description:
      '在当前打开的简历详情页点「打招呼」（校验详情属于指定姓名候选人，防止打错人；已打过则幂等返回；打完自动关闭详情）。' +
      'greet_in_detail默认false，缺少显式true不执行；仅用户主动选择本轮评分合格后直接打招呼且已matched时传true。' +
      '默认人工审核后给出名单，在列表页用boss_greet；dry_run=true只核验不发送，必要时关闭重开详情，不代替启用参数。写动作，期间勿动鼠标。',
    zodShape: {
      name: z.string().min(1).max(30).describe('候选人姓名（校验当前打开的详情属于该候选人，防止打错人）'),
      greet_in_detail: z.boolean().optional().default(false).describe('默认关闭；仅用户明确选择本轮合格后直接打招呼才传true'),
      // 键名必须与 operation 入参一致（boss_send_to 同款 snake_case）：MCP SDK 用 zodShape 解析
      // 输入后原样传给 operation.execute，此前误写 dryRun 会被 zod strip 掉且 operation 读
      // dry_run → dry-run 请求静默变真实点击（安全缺陷，测试智能体 2026-09-28 修正）
      dry_run: z.boolean().optional().describe('只核验不发送，必要时关闭重开详情（默认不传即真实打招呼）'),
    },
    annotations: { title: '详情页打招呼', readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'boss_close_detail',
    title: '关闭简历详情',
    description:
      '关闭当前打开的简历详情弹层（默认评分入库后关闭并等待人工审核，无业务副作用；详情未打开时幂等成功）。' +
      '优先点击详情自身关闭按钮，缺少唯一可见控件时沿用原业务Escape，期间勿动鼠标键盘。',
    zodShape: {},
    annotations: { title: '关闭简历详情', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
]

// One transport field for all operations; stripped before business argument validation.
export const TOOL_DEFS: BossToolDef[] = TOOL_DEFINITIONS.map(def => ({ ...def, zodShape: {
  ...def.zodShape,
  _boss_target_ref: z.string().uuid().optional().describe('内部恢复绑定：只沿用先前结果的 opaque 引用，不传标签ID或另选页面'),
  _boss_expected_contact_ref: z.string().regex(/^[a-f0-9]{64}$/).optional().describe('内部恢复绑定：沿用原当前会话身份摘要，不得改换联系人'),
} }))

export const TOOL_NAMES = TOOL_DEFS.map((t) => t.name)
