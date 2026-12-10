/**
 * OPERATIONS 注册表：tool 名 → operation + CLI renderer 元数据（设计 §3.2 强制分层）。
 *
 * CLI command 与 MCP tool handler 都从这里取 operation，保证业务能力只实现一次。
 * M1 只有 weixin_probe；M2 加入 chat_search / message_send / history_read / unread_list。
 */
import { createWeixinChatSearchOperation } from './chatSearch.js'
import { createWeixinHistoryReadOperation } from './historyRead.js'
import { createWeixinMessageSendOperation } from './messageSend.js'
import { createWeixinProbeOperation } from './probe.js'
import { createWeixinUnreadListOperation } from './unreadList.js'
import { createNameOperations } from './nameOperations.js'
import { createWeixinChatLatestOperation } from './chatLatest.js'
import { createWeixinGroupDailySummaryOperation } from './groupDailySummary.js'
import { createWeixinGroupRangeSummaryOperation } from './groupRangeSummary.js'
import { createWeixinFriendAddOperation } from './friendAdd.js'
import { createWeixinMarketingVerifyGroupOperation } from './marketingVerifyGroup.js'
import { createWeixinMarketingMessageSendOperation } from './marketingMessageSend.js'
import type { WeixinOperation } from './types.js'

export interface OperationEntry {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  operation: WeixinOperation<any>
  /** CLI renderer 元数据 */
  cli: {
    /** 是否有外部写副作用（CLI 执行前打印 ⚠️ 提示） */
    write: boolean
  }
}

const nameOperations = createNameOperations()
const friendAdd = createWeixinFriendAddOperation()
export const OPERATIONS: Record<string, OperationEntry> = {
  weixin_probe: { operation: createWeixinProbeOperation(), cli: { write: false } },
  weixin_chat_search: { operation: createWeixinChatSearchOperation(), cli: { write: false } },
  weixin_message_send: { operation: createWeixinMessageSendOperation(), cli: { write: true } },
  weixin_history_read: { operation: createWeixinHistoryReadOperation(), cli: { write: false } },
  weixin_unread_list: { operation: createWeixinUnreadListOperation(), cli: { write: false } },
  weixin_session_observe: { operation: nameOperations.observe, cli: { write: false } },
  weixin_chat_latest: { operation: createWeixinChatLatestOperation(), cli: { write: false } },
  weixin_group_daily_summary: { operation: createWeixinGroupDailySummaryOperation(), cli: { write: false } },
  weixin_group_range_summary: { operation: createWeixinGroupRangeSummaryOperation(), cli: { write: false } },
  weixin_friend_add: {
    operation: {
      name: friendAdd.name,
      execute: ({ identifier, verify_message }, context) =>
        friendAdd.execute({ identifier, verifyMessage: verify_message }, context),
    },
    cli: { write: true },
  },
  weixin_marketing_verify_group: { operation: createWeixinMarketingVerifyGroupOperation(), cli: { write: false } },
  weixin_message_send_v2: { operation: createWeixinMarketingMessageSendOperation(), cli: { write: true } },
}

export const OPERATION_NAMES = Object.keys(OPERATIONS)

/**
 * tool 名 → entry（toolDefs ↔ registry 一致性守卫）：未注册时 fail-loud 抛错，
 * 供 MCP server 启动期校验（漂移即启动失败，而非运行期 TypeError 裸错发给 Host）。
 */
export function getOperationEntry(name: string): OperationEntry {
  const entry = OPERATIONS[name]
  if (!entry) throw new Error(`toolDefs 与 registry 漂移：tool「${name}」未在 OPERATIONS 注册`)
  return entry
}
