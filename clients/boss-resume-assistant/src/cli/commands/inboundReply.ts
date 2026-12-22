/**
 * CLI 子命令 inbound-reply：向一个牛人主动会话原样发送「主动应答」话术并申请交换联系方式
 * （薄 renderer，业务能力在 boss_inbound_reply operation；真实写动作，Phase 3 联调用）。
 *
 * 用法：
 *   node dist/src/cli/index.js inbound-reply --resume-id <id> --name <姓名> --job <职位名> \
 *     --account <64位账号摘要> --avatar <64位头像摘要> --message <话术正文> \
 *     [--exchange both|wechat|phone] [--dry-run]
 *
 * 默认真发送并申请交换（微信→电话）；--dry-run 只输入话术后清空编辑区，不点发送不点交换。
 * 按身份四元组唯一定位会话；任一步结果未知即停止，不重复输入、不盲发。
 */
import { OPERATIONS } from '../../main/operations/index.js'
import { runCliOperation } from '../render.js'

export interface InboundReplyCommandOptions {
  resumeId?: string
  name?: string
  job?: string
  account?: string
  avatar?: string
  message?: string
  exchange?: string
  dryRun?: boolean
  cdpPort?: number
}

export async function inboundReplyCommand(opts: InboundReplyCommandOptions): Promise<number> {
  const name = opts.name?.trim() ?? ''
  const exchange = opts.exchange ?? 'both'
  console.log(`回复牛人「${name}」：原样发送主动应答话术${exchange === 'both' ? '并按微信→电话申请交换' : `并申请交换${exchange}`}。`)
  if (opts.dryRun) {
    console.log('dry-run 模式：只输入话术并清空编辑区（不点发送、不点交换）。')
  } else {
    console.log('⚠️ 这是真实写动作（会向对方发送消息并申请交换联系方式），且借用真实鼠标：请勿移动鼠标，勿遮挡 BOSS 窗口。')
  }
  return runCliOperation(
    OPERATIONS.boss_inbound_reply!.operation,
    {
      followup: {
        resume_id: Number(opts.resumeId),
        name,
        job: opts.job?.trim() ?? '',
        account: opts.account?.trim() ?? '',
        avatar: opts.avatar?.trim() ?? '',
      },
      message: opts.message ?? '',
      exchange: exchange as 'both' | 'wechat' | 'phone',
      dry_run: opts.dryRun === true,
    },
    {
      cdpPort: opts.cdpPort,
      onSuccess: (result) => {
        const data = result.data as { replied?: boolean; reason?: string; message?: string; wechat?: string; phone?: string }
        if (data.replied === false && data.reason) {
          console.log(`\n未发送：${data.reason === 'not_inbound' ? '会话不是牛人主动发起' : '我方已回复过'}。`)
          return
        }
        console.log(`\n消息：${data.message}；微信：${data.wechat}；电话：${data.phone}。`)
      },
    },
  )
}
