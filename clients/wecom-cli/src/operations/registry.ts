/**
 * OPERATIONS 注册表：tool 名 → operation + CLI renderer 元数据（强制分层）。
 *
 * CLI command 与 MCP tool handler 都从这里取 operation，保证业务能力只实现一次。
 * Provider 工具由当前 registry 明确注册；
 * M3 增加 wecom_unread_list / wecom_history_read / wecom_watch_poll；M5 增加 wecom_chat_select
 * （CLI 按动作处理打 ⚠️ 前置提示：进会话清角标/切换当前会话视图，但 effect 恒 none）；
 * M7 增加 wecom_send_image（写：向 target_ref 目标发送 1 张本地图片）；
 * M8 增加 wecom_send_file（写：向 target_ref 目标发送 1 个本地文件）；
 * M9 将 wecom_history_read 改名为 wecom_read_session（CLI 动词 read → read-session，
 * 旧名直接废弃无别名）；M11b 起进 MCP toolDefs（撤销 M3「不进 MCP」决策：runtime
 * 模式调用方是 agent，低频理性，且模型通道已把长滚动抓取变快）。
 * 代理任务 P2 增加 wecom_config_doctor / wecom_config_calibrate（受信配置流程专用，
 * 无 CLI 动词，沿 wecom_session_directory 的 registry-only 接线先例）。
 */
import { createWecomChatSearchOperation } from './chatSearch.js'
import { createWecomChatSelectOperation } from './chatSelect.js'
import { createWecomConfigDoctorOperation, createWecomConfigCalibrateOperation } from './configCheck.js'
import { createWecomMessageSendOperation } from './messageSend.js'
import { createWecomSendStatusOperation } from './sendStatus.js'
import { createWecomProbeOperation } from './probe.js'
import { createWecomReadSessionOperation } from './readSession.js'
import { createWecomReadSessionsOperation } from './readSessions.js'
import { createWecomSessionDirectoryOperation } from './sessionDirectory.js'
import { createWecomSendFileOperation } from './sendFile.js'
import { createWecomSendImageOperation } from './sendImage.js'
import { createWecomUnreadListOperation } from './unreadList.js'
import { createWecomWatchPollOperation } from './watchPoll.js'
import { createWecomGroupListOperation, createWecomGroupReadOperation, createWecomGroupPollOperation } from './groups.js'
import type { WecomOperation } from './types.js'
import type { RunPowerShellDriverFn } from '../platform/powershell.js'

export interface OperationEntry {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  operation: WecomOperation<any>
  /** CLI renderer 元数据 */
  cli: {
    /** 是否有外部写副作用（CLI 执行前打印 ⚠️ 提示） */
    write: boolean
  }
}

const messageSend = createWecomMessageSendOperation()
export const OPERATIONS: Record<string, OperationEntry> = {
  wecom_probe: { operation: createWecomProbeOperation(), cli: { write: false } },
  wecom_chat_search: { operation: createWecomChatSearchOperation(), cli: { write: false } },
  wecom_chat_select: { operation: createWecomChatSelectOperation(), cli: { write: true } },
  wecom_message_send: { operation: messageSend, cli: { write: true } },
  wecom_send_status: { operation: createWecomSendStatusOperation(), cli: { write: false } },
  wecom_send_image: { operation: createWecomSendImageOperation(), cli: { write: true } },
  wecom_send_file: { operation: createWecomSendFileOperation(), cli: { write: true } },
  wecom_unread_list: { operation: createWecomUnreadListOperation(), cli: { write: false } },
  wecom_read_session: { operation: createWecomReadSessionOperation(), cli: { write: false } },
  wecom_read_sessions: { operation: createWecomReadSessionsOperation(), cli: { write: false } },
  wecom_session_directory: { operation: createWecomSessionDirectoryOperation(), cli: { write: false } },
  wecom_watch_poll: { operation: createWecomWatchPollOperation(), cli: { write: false } },
  wecom_group_list: { operation: createWecomGroupListOperation(), cli: { write: false } },
  wecom_group_read: { operation: createWecomGroupReadOperation(), cli: { write: false } },
  wecom_group_poll: { operation: createWecomGroupPollOperation(), cli: { write: false } },
  wecom_config_doctor: { operation: createWecomConfigDoctorOperation(), cli: { write: false } },
  wecom_config_calibrate: { operation: createWecomConfigCalibrateOperation(), cli: { write: true } },
}

export const OPERATION_NAMES = Object.keys(OPERATIONS)

/**
 * tool 名 → entry（toolDefs ↔ registry 一致性守卫）：未注册时 fail-loud 抛错，
 * 供 MCP server 启动期校验（漂移即启动失败，而非运行期 TypeError 裸错发给 Host）。
 */
export function getOperationEntry(name: string, sendDriver?: RunPowerShellDriverFn): OperationEntry {
  const entry = OPERATIONS[name]
  if (!entry) throw new Error(`toolDefs 与 registry 漂移：tool「${name}」未在 OPERATIONS 注册`)
  // Bind only the default sender. A Provider may already have injected its own operation.
  return sendDriver && entry.operation === messageSend
    ? { ...entry, operation: createWecomMessageSendOperation({ runDriverFn: sendDriver }) }
    : entry
}
