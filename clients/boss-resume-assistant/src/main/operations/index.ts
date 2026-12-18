/**
 * OPERATIONS 注册表：tool 名 → operation + CLI renderer 元数据（实施规格 m02 §1）。
 *
 * CLI command 与 MCP tool handler 都从这里取 operation，保证业务能力只实现一次。
 * cli 元数据供薄 renderer 使用：write=true 的命令在执行前打印 ⚠️ 写动作提示。
 */
import { createBossRecoveryProbeOperation } from './bossRecoveryProbe.js'
import { createBossFilterOperation, createBossClearFilterOperation } from './bossFilter.js'
import { createBossFilterOptionsOperation } from './bossFilterOptions.js'
import { createBossGotoOperation } from './bossGoto.js'
import { createBossGreetOperation } from './bossGreet.js'
import { createBossLookupCandidatesOperation, createBossGreetSelectedOperation } from './bossCandidateSelection.js'
import { createBossAcceptResumeOperation } from './bossAcceptResume.js'
import { createBossRejectCurrentOperation } from './bossRejectCurrent.js'
import { createBossInterviewDemoOperation } from './bossInterviewDemo.js'
import { createBossSendToOperation } from './bossSendTo.js'
import { createBossSendCurrentOperation } from './bossSendCurrent.js'
import { createBossFollowupBatchOperation } from './bossFollowupBatch.js'
import { createBossReadChatOperation } from './bossReadChat.js'
import { createBossInboundScanOperation } from './bossInboundScan.js'
import { createBossInboundReadOperation } from './bossInboundRead.js'
import { createBossInboundReplyOperation } from './bossInboundReply.js'
import { createBossOpenChatOperation } from './bossOpenChat.js'
import { createBossListJobsOperation } from './bossListJobs.js'
import { createBossSelectJobOperation } from './bossSelectJob.js'
import { createBossResumeDetailOperation } from './bossResumeDetail.js'
import { createBossResumeBatchOperation } from './bossResumeBatch.js'
import { createBossOpenDetailOperation } from './bossOpenDetail.js'
import { createBossGreetDetailOperation } from './bossGreetDetail.js'
import { createBossCloseDetailOperation } from './bossCloseDetail.js'
import { createBossOverlayInspectOperation } from './bossOverlayInspect.js'
import { createBossOverlayDismissOperation } from './bossOverlayDismiss.js'
import type { BossOperation } from './types.js'
import { withLocalRecovery } from '../boss/localOperationRecovery.js'

export interface OperationEntry {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  operation: BossOperation<any>
  /** CLI renderer 元数据 */
  cli: {
    /** 是否有外部写副作用（CLI 执行前打印 ⚠️ 提示） */
    write: boolean
  }
}

export const OPERATIONS: Record<string, OperationEntry> = {
  boss_filter: { operation: createBossFilterOperation(), cli: { write: true } },
  boss_filter_options: { operation: createBossFilterOptionsOperation(), cli: { write: false } },
  boss_clear_filter: { operation: createBossClearFilterOperation(), cli: { write: true } },
  boss_goto: { operation: createBossGotoOperation(), cli: { write: false } },
  boss_lookup_candidates: { operation: createBossLookupCandidatesOperation(), cli: { write: false } },
  boss_greet_selected: { operation: createBossGreetSelectedOperation(), cli: { write: true } },
  boss_greet: { operation: createBossGreetOperation(), cli: { write: true } },
  boss_accept_resume: { operation: createBossAcceptResumeOperation(), cli: { write: true } },
  boss_reject_current: { operation: createBossRejectCurrentOperation(), cli: { write: true } },
  boss_interview_demo: { operation: createBossInterviewDemoOperation(), cli: { write: false } },
  boss_send_to: { operation: createBossSendToOperation(), cli: { write: true } },
  boss_send_current: { operation: createBossSendCurrentOperation(), cli: { write: true } },
  boss_followup_batch: { operation: createBossFollowupBatchOperation(), cli: { write: true } },
  boss_read_chat: { operation: createBossReadChatOperation(), cli: { write: false } },
  // 牛人主动打招呼 Phase 1（设计 §5.1/§5.2）：沟通页「牛人发起」扫描与单人读取，均只读
  boss_inbound_scan: { operation: createBossInboundScanOperation(), cli: { write: false } },
  boss_inbound_read: { operation: createBossInboundReadOperation(), cli: { write: false } },
  // Phase 3（设计 §5.3）：对达标牛人主动会话原样发送「主动应答」话术并申请交换（真实写动作）
  boss_inbound_reply: { operation: createBossInboundReplyOperation(), cli: { write: true } },
  boss_open_chat: { operation: createBossOpenChatOperation(), cli: { write: false } },
  boss_list_jobs: { operation: createBossListJobsOperation(), cli: { write: false } },
  boss_select_job: { operation: createBossSelectJobOperation(), cli: { write: true } },
  boss_resume_detail: { operation: createBossResumeDetailOperation(), cli: { write: false } },
  boss_resume_batch: { operation: createBossResumeBatchOperation(), cli: { write: false } },
  boss_resume_next: { operation: createBossResumeBatchOperation(undefined, true), cli: { write: false } },
  // 详情页打招呼三件套（2026-09-28 筛选主路径，plan-boss-detail-greet）：open/close 借真实鼠标
  // 但无外部写副作用（与 resume-batch 同款 readonly 先例，USAGE 保留「期间勿动鼠标」提示）
  boss_open_detail: { operation: createBossOpenDetailOperation(), cli: { write: false } },
  boss_greet_detail: { operation: createBossGreetDetailOperation(), cli: { write: true } },
  boss_close_detail: { operation: createBossCloseDetailOperation(), cli: { write: false } },
  // 恢复原语保持原始入口，禁止递归进入本地恢复。
  boss_overlay_inspect: { operation: createBossOverlayInspectOperation(), cli: { write: false } },
  boss_overlay_dismiss: { operation: createBossOverlayDismissOperation(), cli: { write: false } },
}

// CLI 与 MCP 都消费同一注册表；本地恢复不依赖 Agent 或服务器再次派发。
for (const entry of Object.values(OPERATIONS)) entry.operation = withLocalRecovery(entry.operation)

// Host recovery observation must never enter automatic visual dismiss.
OPERATIONS.boss_recovery_probe = { operation: createBossRecoveryProbeOperation(), cli: { write: false } }

export const OPERATION_NAMES = Object.keys(OPERATIONS)
