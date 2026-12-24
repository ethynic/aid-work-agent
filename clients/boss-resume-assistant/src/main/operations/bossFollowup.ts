import { BusinessOperationState, withBusinessRecovery } from '../boss/BusinessOperationState.js'
import { ChatOpenExecutor } from '../boss/ChatOpenExecutor.js'
import { greetingBadge, inspectGreeting, exchangeNoticeKind } from '../boss/ChatReadExecutor.js'
import type { ClickPoint } from '../boss/domSnapshot.js'
import { FILTER_SNAPSHOT_OPTIONS, viewportOf } from '../boss/FilterSetter.js'
import type { GreetingTarget } from '../boss/LoadedCandidateNavigation.js'
import { ensureChatPage, type BossSession } from './bossContext.js'
import { CodedOperationError, type OpContext } from './types.js'

export type Followup = Omit<GreetingTarget, 'card'> & { resume_id: number }
export type Exchange = 'phone' | 'wechat'

export function validFollowup(f?: Followup): f is Followup {
  return !!f && Number.isInteger(f.resume_id) && f.resume_id > 0 && !!f.name?.trim() && !!f.job?.trim()
    && /^[a-f0-9]{64}$/.test(f.account) && /^[a-f0-9]{64}$/.test(f.avatar)
}

export interface FollowupEvidence {
  replied: boolean
  expires_at: number
  sent?: Exchange[]
  existing?: Exchange
}

function inViewport(point: ClickPoint, viewport: ReturnType<typeof viewportOf>) {
  return point.x >= 0 && point.y >= 0 && point.x < viewport.width && point.y < viewport.height
}

/**
 * 新增系统提示认不出时只在插件本机日志（stderr，经 providerManager 落 runtime.log）留提示文字，
 * 供页面文案变化后排障；绝不放进返回服务端的数据。与 bossContext 的 [boss-op] 行同通道同截断口径。
 */
function logUnrecognizedNotices(exchange: Exchange, notices: string[]): void {
  const joined = notices.join('｜')
  process.stderr.write(`[boss-op] 交换申请回执未能识别 channel=${exchange} 提示=${joined.length > 200 ? `${joined.slice(0, 200)}…` : joined}\n`)
}

export async function checkFollowup(session: BossSession, ctx: OpContext, target: Followup, exchange?: Exchange,
  evidence: FollowupEvidence = { replied: false, expires_at: Infinity }, state = new BusinessOperationState(),
  inbound = false) {
  const intent = { name: exchange ? 'boss_send_to' : 'boss_read_chat', target: target.name,
    goal: exchange ? '核实回复后申请交换联系方式' : '核实招呼后是否回复',
    expected: exchange ? '当前候选人会话新增本渠道申请确认' : '同一会话消息方向可核实',
    operationClass: exchange ? 'external_effect' as const : 'readonly' as const }
  return withBusinessRecovery(state,intent,async()=>{
    await ensureChatPage(session,ctx)
    const snapshot = () => session.snapshot({ ...FILTER_SNAPSHOT_OPTIONS, includePaintOrder:true,
      computedStyles:[...FILTER_SNAPSHOT_OPTIONS.computedStyles,'pointer-events'] })
    // inbound=true：牛人主动回复的交换核验按身份四元组收窄同名条目（评审修复问题 4），
    // 列表里有同名不同头像的会话时仍能唯一核验；打开的不是目标会话仍由选中项/头部核验拒绝。
    const badge = greetingBadge(await snapshot(),target,inbound)
    const opener = new ChatOpenExecutor({ snapshot, click:session.click, clickAndType:session.clickAndType,
      mouseWheel:session.mouseWheel, pressEscape:session.pressEscape, clearInput:session.clearInput,
      ordinaryRetry:()=>state.retry(), signal:ctx.signal })
    await opener.open({contact:target.name})
    const before = await snapshot()
    state.bindContact(before,ctx.expectedContactRef)
    const knownReply = evidence.replied || badge
    const observed = inspectGreeting(before,target,exchange,knownReply,inbound)
    const replied = observed.replied
    evidence.replied = replied
    if (evidence.sent) {
      // In a batch, only the first request of this same two-channel round may already be present.
      evidence.existing = observed.confirmed.find(key=>!evidence.sent!.includes(key))
      if (evidence.existing) return { message:'会话已有交换记录，未申请',
        data:{replied,status:'not_sent'},effect:'none' as const }
    }
    if (!exchange || !replied) return { message: replied ? '已确认对方回复' : '未观察到招呼后的对方回复',
      data:{replied}, effect:'none' as const }
    const viewport = viewportOf(before)
    const point = 'point' in observed ? observed.point : undefined
    if (!point || !inViewport(point,viewport)) {
      return { message:'按钮禁用、已申请或无法安全定位，未点击', data:{replied,status:'disabled'}, effect:'none' as const }
    }
    if (Date.now() >= evidence.expires_at) return { message:'跟进时间已过，未操作',
      data:{replied,status:'not_sent'},effect:'none' as const }
    if (ctx.signal.aborted) throw new CodedOperationError('CANCELLED','操作已取消')
    // 点击交换按钮前记录系统提示条数作为基线；点「确定」后以基线之后新增的系统提示为页面
    // 已给出结果的依据（2026-12-24 真机：电话回执「请求交换联系方式已发送」，文案按关键词分类）。
    const baselineNotices = observed.systemNotices.length
    await state.input(()=>session.click(point,viewport),true)
    let confirmationClicked = false
    let unrecognizedNotices: string[] = []
    let polls = 0
    while (polls < 6 && !ctx.signal.aborted) {
      polls++
      await new Promise(resolve=>setTimeout(resolve,350))
      const after = await snapshot()
      state.bindContact(after)
      const result = inspectGreeting(after,target,exchange,knownReply,inbound)
      if (result.replied && result.confirmations > observed.confirmations) {
        evidence.sent?.push(exchange)
        state.confirmed({ exchange }, '原会话新增本渠道交换确认')
        return { message:'已确认发送交换申请',data:{replied,status:'requested'},effect:'applied' as const }
      }
      if (confirmationClicked) {
        // 新增提示按关键词分类（未发出词优先）：全部带未发出词 → 本次申请未发出（登记
        // notSubmitted 零效果，不重试）；其余继续轮询，认不出的提示只留本机日志。
        const fresh = result.systemNotices.slice(baselineNotices)
        const kinds = fresh.map(text=>exchangeNoticeKind(text))
        if (fresh.length && kinds.every(kind=>kind === 'refused')) {
          state.notSubmitted('页面系统提示本次交换申请未发出')
          return { message:'页面提示本次交换申请未发出，未重试',data:{replied,status:'not_sent'},effect:'none' as const }
        }
        unrecognizedNotices = fresh.filter((text,i)=>kinds[i] === null)
        continue
      }
      if (evidence.sent && result.confirmed.some(key=>!evidence.sent!.includes(key))) break
      if (!('confirmPoint' in result) || !result.confirmPoint) continue
      if (ctx.signal.aborted || Date.now() >= evidence.expires_at) break
      const confirm = result.confirmPoint
      const currentViewport = viewportOf(after)
      if (!inViewport(confirm,currentViewport)) continue
      await state.input(()=>session.click(confirm,currentViewport),true)
      confirmationClicked = true
      polls = 0 // Even a late prompt needs a full post-click receipt check.
    }
    if (unrecognizedNotices.length) logUnrecognizedNotices(exchange,unrecognizedNotices)
    throw new CodedOperationError('EXECUTION_UNKNOWN','已尝试点击，未核实申请发送，请人工核对，不重复操作')
  })
}
