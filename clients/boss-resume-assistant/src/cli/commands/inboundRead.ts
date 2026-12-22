/**
 * CLI 子命令 inbound-read：读取一个牛人主动会话的在线简历（薄 renderer，业务能力在 boss_inbound_read operation）。
 *
 * 用法：
 *   node dist/src/cli/index.js inbound-read --name <姓名> --ref <candidate_ref> --job <职位名>
 *
 * 只读：按引用打开「牛人发起」名单中的一个会话，核验牛人主动且我方未回复后读取在线简历
 * （滚动分段截图拼接，文本在云端识别）。点击/滚动借用真实鼠标，期间勿动鼠标；读完自动关闭浮层。
 */
import { OPERATIONS } from '../../main/operations/index.js'
import { runCliOperation } from '../render.js'

export interface InboundReadCommandOptions {
  name?: string
  ref?: string
  job?: string
  cdpPort?: number
}

export async function inboundReadCommand(opts: InboundReadCommandOptions): Promise<number> {
  const name = opts.name?.trim() ?? ''
  console.log(`读取「${name}」的牛人主动简历（只读；点击与滚动借用真实鼠标，期间勿动鼠标）。`)
  return runCliOperation(
    OPERATIONS.boss_inbound_read!.operation,
    { name, candidate_ref: opts.ref ?? '', job_name: opts.job?.trim() ?? '' },
    {
      cdpPort: opts.cdpPort,
      onSuccess: (result) => {
        const skipped = result.data.skipped
        if (typeof skipped === 'string') {
          console.log(`\n跳过：${skipped}（未读取简历）`)
          return
        }
        const segments = result.data.segments
        console.log(`\n简历拼接图已生成（${typeof segments === 'number' ? `${segments} 段，` : ''}文本由云端识别后入库）。`)
      },
    },
  )
}
