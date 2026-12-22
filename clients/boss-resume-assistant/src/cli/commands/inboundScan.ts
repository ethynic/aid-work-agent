/**
 * CLI 子命令 inbound-scan：扫描「牛人发起」主动打招呼名单（薄 renderer，业务能力在 boss_inbound_scan operation）。
 *
 * 用法：
 *   node dist/src/cli/index.js inbound-scan --job <职位名>
 *
 * 只读：在沟通页选定职位与「牛人发起」标签，返回当前窗口全部主动打招呼会话
 * （姓名/职位/时间/未读数/candidate_ref）。选职位与标签借用真实鼠标，期间勿动鼠标。
 */
import { OPERATIONS } from '../../main/operations/index.js'
import { runCliOperation } from '../render.js'

export interface InboundScanCommandOptions {
  job?: string
  cdpPort?: number
}

export async function inboundScanCommand(opts: InboundScanCommandOptions): Promise<number> {
  const job = opts.job?.trim() ?? ''
  console.log(`扫描职位「${job}」下主动打招呼的牛人名单（只读；选职位与标签借用真实鼠标，期间勿动鼠标）。`)
  return runCliOperation(
    OPERATIONS.boss_inbound_scan!.operation,
    { job_name: job },
    {
      cdpPort: opts.cdpPort,
      onSuccess: (result) => {
        const items = (result.data.items ?? []) as Array<{ name: string; job?: string; time?: string; unread?: number; candidate_ref: string }>
        if (items.length === 0) {
          console.log('\n当前「牛人发起」名单为空。')
          return
        }
        console.log(`\n牛人主动名单（${items.length} 条，按 candidate_ref 逐人调用 inbound-read）：`)
        items.forEach((item, i) => {
          const parts = [`  ${i + 1}. ${item.name}`]
          if (item.job) parts.push(item.job)
          if (item.time) parts.push(item.time)
          if (item.unread) parts.push(`${item.unread} 条未读`)
          console.log(parts.join(' · '))
          console.log(`     candidate_ref: ${item.candidate_ref}`)
        })
      },
    },
  )
}
