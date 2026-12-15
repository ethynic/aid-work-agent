import { BusinessOperationState, withBusinessRecovery } from '../boss/BusinessOperationState.js'
import { ChatOpenExecutor } from '../boss/ChatOpenExecutor.js'
import { inspectGreeting } from '../boss/ChatReadExecutor.js'
import { FILTER_SNAPSHOT_OPTIONS, viewportOf } from '../boss/FilterSetter.js'
import type { GreetingTarget } from '../boss/LoadedCandidateNavigation.js'
import { membershipAccountKey } from '../boss/MembershipInspector.js'
import { ensureChatPage, type BossSession } from './bossContext.js'
import { CodedOperationError, type OpContext } from './types.js'

export type Followup = Omit<GreetingTarget, 'card'> & { resume_id: number }
export type Exchange = 'phone' | 'wechat'

export function validFollowup(f?: Followup): f is Followup {
  return !!f && Number.isInteger(f.resume_id) && f.resume_id > 0 && !!f.name?.trim() && !!f.job?.trim()
    && /^[a-f0-9]{64}$/.test(f.account) && /^[a-f0-9]{64}$/.test(f.avatar)
}

export async function checkFollowup(session: BossSession, ctx: OpContext, target: Followup, exchange?: Exchange) {
  const state = new BusinessOperationState()
  const intent = { name: exchange ? 'boss_send_to' : 'boss_read_chat', target: target.name,
    goal: exchange ? '核实回复后申请交换联系方式' : '核实招呼后是否回复',
    expected: exchange ? '当前候选人会话新增本渠道申请确认' : '同一会话消息方向可核实',
    operationClass: exchange ? 'external_effect' as const : 'readonly' as const }
  return withBusinessRecovery(state,intent,async()=>{
    await ensureChatPage(session,ctx)
    const snapshot = () => session.snapshot({ ...FILTER_SNAPSHOT_OPTIONS, includePaintOrder:true,
      computedStyles:[...FILTER_SNAPSHOT_OPTIONS.computedStyles,'pointer-events'] })
    if (membershipAccountKey(await snapshot()) !== target.account) {
      throw new CodedOperationError('WRONG_PAGE','当前账号与原招呼不符，未操作')
    }
    const opener = new ChatOpenExecutor({ snapshot, click:session.click, clickAndType:session.clickAndType,
      mouseWheel:session.mouseWheel, pressEscape:session.pressEscape, clearInput:session.clearInput,
      ordinaryRetry:()=>state.retry(), signal:ctx.signal })
    await opener.open({contact:target.name})
    const before = await snapshot()
    state.bindContact(before,ctx.expectedContactRef)
    const observed = inspectGreeting(before,target,exchange)
    const replied = observed.replied
    if (!exchange || !replied) return { message: replied ? '已确认对方回复' : '未观察到招呼后的对方回复',
      data:{replied}, effect:'none' as const }
    const viewport = viewportOf(before)
    const point = 'point' in observed ? observed.point : undefined
    if (!point || point.x < 0 || point.y < 0 || point.x >= viewport.width || point.y >= viewport.height) {
      return { message:'按钮禁用、已申请或无法安全定位，未点击', data:{replied,status:'disabled'}, effect:'none' as const }
    }
    if (ctx.signal.aborted) throw new CodedOperationError('CANCELLED','操作已取消')
    await state.input(()=>session.click(point,viewport),true)
    for (let i=0;i<6 && !ctx.signal.aborted;i++) {
      await new Promise(resolve=>setTimeout(resolve,350))
      const after = await snapshot()
      state.bindContact(after)
      const result = inspectGreeting(after,target,exchange)
      if (result.replied && result.confirmations > observed.confirmations) {
        state.confirmed({ exchange }, '原会话新增本渠道交换确认')
        return { message:'已确认发送交换申请',data:{replied,status:'requested'},effect:'applied' as const }
      }
    }
    throw new CodedOperationError('EXECUTION_UNKNOWN','已尝试点击，未核实申请发送，请人工核对，不重复操作')
  })
}
