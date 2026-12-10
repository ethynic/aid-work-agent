/**
 * MCP tool 契约定义（设计 §4/§5；上位规范 §5）。
 *
 * zodShape 是 registerTool 的输入；manifest digest 用同一来源推导的 JSON Schema，
 * 保证「Host 看到的 schema」与「manifest digest 的 schema」同源（SDK 1.30.0 内部同样
 * 用 zod v4 toJSONSchema 生成 list_tools 的 inputSchema）。
 *
 * M1 只有 weixin_probe（只读环境探测）。M2 新增 chat_search / message_send /
 * history_read / unread_list（底层为已真机验证的 PowerShell 驱动）。
 * 未过 probe 门禁的能力不得在此占位（设计 §10.3）。
 */
import { z } from 'zod'
import { dailySummaryShape } from '../operations/groupDailySummary.js'
import { rangeSummaryShape } from '../operations/groupRangeSummary.js'
import { marketingVerifyGroupShape } from '../operations/marketingVerifyGroup.js'
import { marketingMessageSendShape } from '../operations/marketingMessageSend.js'

export interface WeixinToolDef {
  name: string
  /** 中文标题 */
  title: string
  description: string
  /** registerTool 的 zod raw shape */
  zodShape: Record<string, z.ZodTypeAny>
  strictInput?: true
  annotations: {
    title: string
    readOnlyHint: boolean
    destructiveHint: boolean
    idempotentHint: boolean
    openWorldHint: boolean
  }
}

export function toolInputSchema(def: WeixinToolDef) {
  return def.strictInput ? z.strictObject(def.zodShape) : z.object(def.zodShape)
}

export const TOOL_DEFS: WeixinToolDef[] = [
  {
    name: 'weixin_probe',
    title: '微信运行诊断',
    description:
      '只读诊断微信运行条件：Windows 平台、交互桌面会话、PowerShell、进程、主窗口状态和原生会话列表就绪度。' +
      '不激活窗口、不发送输入、不改剪贴板，无外部写副作用。',
    zodShape: {
      verbose: z.boolean().optional().describe('返回更多诊断字段（系统版本/Node 版本），默认 false'),
    },
    annotations: { title: '微信运行诊断', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  {
    name: 'weixin_chat_search',
    title: '微信聊天搜索',
    description:
      '在微信主窗口全局搜索好友/群（只读，不打开会话、不读历史消息）。' +
      '返回结果列表（label/section），每个结果附带 5 分钟有效的 target_ref，' +
      '供 weixin_message_send 定位目标。',
    zodShape: {
      query: z.string().min(1).max(100).describe('搜索词（好友昵称/群名关键字）'),
      type: z.enum(['friend', 'group', 'any']).optional().describe('结果类型过滤：friend 联系人 / group 群聊 / any 全部，默认 any'),
      limit: z.number().int().min(1).max(20).optional().describe('返回结果上限，默认 10，最大 20'),
    },
    annotations: { title: '微信聊天搜索', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
  },
  {
    name: 'weixin_message_send',
    title: '微信发送消息',
    description:
      '向 target_ref 指定的会话发送 1 条文本消息（写动作，单次单目标，1..500 字）。' +
      'target_ref 必须先经 weixin_chat_search 获取且未过期。使用服务端视觉定位并核对微信操作。' +
      'effect=unknown 表示消息可能已发出但无法确认，系统不会自动重试。',
    zodShape: {
      target_ref: z.string().min(1).describe('weixin_chat_search 返回的 target_ref（5 分钟有效）'),
      text: z.string().min(1).max(500).describe('要发送的文本（1..500 字，不支持换行）'),
    },
    annotations: { title: '微信发送消息', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'weixin_history_read',
    title: '微信聊天记录读取',
    description:
      '用本机 UIA 读取已打开会话的聊天历史，target_name 必须与会话全名一致。' +
      '返回 messages[{sender: me|peer|time|unknown, text}]；群成员昵称无法核实时 sender_name 为 null。' +
      '内联最多 200 条，超出时返回最新 200 条与本机完整文本 file 路径。',
    zodShape: {
      target_ref: z.string().min(1).optional().describe('已弃用。请手动打开目标会话，并改传 target_name'),
      target_name: z.string().min(1).max(128).optional().describe('当前已打开的微信会话全名'),
      since_days: z.number().positive().optional().describe('遇到早于 N 天的日期分隔线时停止继续翻页（可选）'),
      max_pages: z.number().int().min(1).max(10).optional().describe('最多向上翻页数，默认 3，最大 10'),
    },
    annotations: { title: '微信聊天记录读取', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
  },
  {
    name: 'weixin_session_observe',
    title: '微信会话观察（session_observer_v1）',
    description:
      '在本机读取、对齐已绑定会话的 UIA 消息并核对观察水位，返回 session_observer_v1 契约结果。' +
      '断层或目标不可达时返回 gap 或 unavailable。',
    zodShape: {
      conversation_binding_id: z.string().min(1).describe('会话绑定 ID'),
      target_name: z.string().min(1).max(128).optional().describe('当前登录微信的已绑定会话名称'),
      binding_version: z.number().int().min(0).describe('绑定版本（期望值，观察结果回显核对）'),
      account_identity_version: z.number().int().min(0).describe('账号身份版本（期望值）'),
      watermark: z
        .object({ last_local_message_id: z.string().nullable(), window_fingerprint: z.string() })
        .nullable()
        .describe('上次水位（null=建基线）'),
    },
    annotations: { title: '微信会话观察', readOnlyHint: true, destructiveHint: false, idempotentHint: false, openWorldHint: true },
  },
  {
    name: 'weixin_unread_list',
    title: '微信未读消息列表',
    description:
      '读取主窗口会话列表中的未读会话（只读，不打开会话、不清除未读角标）。' +
      '返回 unread[{name, preview, unread_count}]；没有未读的会话不出现。',
    zodShape: {
      name: z.string().optional().describe('按会话名过滤（子串匹配，可选）'),
    },
    annotations: { title: '微信未读消息列表', readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
  },
]

TOOL_DEFS.push(
  { name:'weixin_chat_latest', title:'同步微信最新消息', description:'同步当前已打开会话的本机加密副本。仅返回同步状态、扫描页数和新增条数，正文与截图保留在本机。', zodShape:{target_name:z.string().min(1).max(128)}, annotations:{title:'同步微信最新消息',readOnlyHint:true,destructiveHint:false,idempotentHint:false,openWorldHint:true}},
)
TOOL_DEFS.push({
  name: 'weixin_group_daily_summary', title: '生成微信群聊今日总结',
  description: '核对已打开群聊，仅将用户授权的当天文字交给本次调用的本机服务生成总结。回执仅含摘要和覆盖统计。',
  zodShape: dailySummaryShape,
  strictInput: true,
  annotations: { title: '生成微信群聊今日总结', readOnlyHint: true, destructiveHint: false, idempotentHint: false, openWorldHint: true },
})
TOOL_DEFS.push({
  name: 'weixin_group_range_summary', title: '生成微信群聊时段总结',
  description: '连接中心专用。原生核对群聊，仅向本次调用的本机服务提交获准固定区间的文字。回执仅含摘要和覆盖统计。',
  zodShape: rangeSummaryShape,
  strictInput: true,
  annotations: { title: '生成微信群聊时段总结', readOnlyHint: true, destructiveHint: false, idempotentHint: false, openWorldHint: true },
})
TOOL_DEFS.push({
  name: 'weixin_friend_add', title: '提交微信好友申请',
  description: '连接中心专用。按单个手机号或微信号提交好友申请，回执报告已确认的微信操作结果。',
  zodShape: { identifier: z.string().min(1).max(64), verify_message: z.string().min(1).optional() },
  annotations: { title: '提交微信好友申请', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
})
TOOL_DEFS.push({
  name: 'weixin_marketing_verify_group', title: '核验定时推送微信群',
  description: '微信定时推送专用。原生核对当前账号和唯一精确匹配的群聊，返回目标及本机生成的账号指纹。',
  zodShape: marketingVerifyGroupShape,
  annotations: { title: '核验定时推送微信群', readOnlyHint: true, destructiveHint: false, idempotentHint: false, openWorldHint: true },
})
TOOL_DEFS.push({
  name: 'weixin_message_send_v2', title: '执行微信定时推送',
  description: 'Runtime 专用。凭本机签名执行上下文核对微信账号、群聊和正文，再提交一条已授权消息。',
  zodShape: marketingMessageSendShape,
  annotations: { title: '执行微信定时推送', readOnlyHint: false, destructiveHint: false, idempotentHint: false, openWorldHint: true },
})
export const TOOL_NAMES = TOOL_DEFS.map((t) => t.name)
