import { BusinessOperationState } from '../boss/BusinessOperationState.js'
import { defaultSessionFactory, runBossOperation, type BossSessionFactory } from './bossContext.js'
import { checkFollowup, validFollowup, type Exchange, type Followup, type FollowupEvidence } from './bossFollowup.js'
import type { BossOperation } from './types.js'

interface BatchArgs {
  items: (Followup & { replied: boolean; expires_at: number })[]
  channel: Exchange | 'both'
}

type Status = 'requested' | 'unknown' | 'not_sent' | 'disabled'
type Observation = {
  resume_id: number
  replied: boolean
  issue?: 'unverified' | 'expired' | 'cancelled' | 'unknown'
  existing?: Exchange
} & Partial<Record<Exchange, Status>>

function validate(args: BatchArgs) {
  if (!['wechat','phone','both'].includes(args?.channel) || !Array.isArray(args.items)
      || !args.items.length || args.items.length > 5 || args.items.some(t=>!validFollowup(t)
        || !Number.isSafeInteger(t.expires_at) || t.expires_at <= 0 || typeof t.replied !== 'boolean')
      || new Set(args.items.map(t=>t.resume_id)).size !== args.items.length
      || new Set(args.items.map(t=>JSON.stringify([t.name,t.job,t.account,t.avatar]))).size !== args.items.length) {
    return '须提供后台授权渠道及一至五个不同的完整招呼目标'
  }
  return null
}

export function createBossFollowupBatchOperation(
  sessionFactory: BossSessionFactory = defaultSessionFactory,
): BossOperation<BatchArgs> {
  return {
    name: 'boss_followup_batch',
    execute(args,ctx) {
      return runBossOperation({name:'boss_followup_batch',kind:'write'},ctx,sessionFactory,()=>validate(args),
        async(session,tracker)=>{
          const channels: Exchange[] = args.channel === 'both' ? ['wechat','phone'] : [args.channel]
          const items: Observation[] = []
          let uncertain = false
          for (const target of args.items) {
            const evidence: FollowupEvidence = { replied:target.replied, expires_at:target.expires_at, sent:[] }
            const item: Observation = { resume_id:target.resume_id, replied:target.replied }
            items.push(item)
            for (const channel of channels) item[channel]='not_sent'
            ctx.progress({stage:'execute',message:'核验主动招呼与申请状态',current:items.length,total:args.items.length})
            for (const channel of channels) {
              if (ctx.signal.aborted || Date.now() >= target.expires_at) {
                item.issue = ctx.signal.aborted ? 'cancelled' : 'expired'
                break
              }
              const state = new BusinessOperationState()
              try {
                const result = await checkFollowup(session,ctx,target,channel,evidence,state)
                if (evidence.existing) {
                  item.existing = evidence.existing
                  break
                }
                if (!evidence.replied) break
                if (result.effect === 'applied') {
                  item[channel]='requested'
                  tracker.completed++
                } else if (result.data.status === 'disabled') item[channel]='disabled'
              } catch {
                // Never repeat final input. Preserve other candidates' confirmed receipts.
                if (state.businessEffect.status==='unknown') {
                  item[channel]='unknown'
                  item.issue='unknown'
                  uncertain=true
                } else item.issue = ctx.signal.aborted ? 'cancelled' : 'unverified'
                break
              }
            }
            item.replied=evidence.replied
          }
          const failed = items.filter(item=>item.issue && item.issue!=='unknown').length
          return { data:{items}, message:`已核验 ${items.length-failed} 份，未核验 ${failed} 份，确认发出 ${tracker.completed} 项申请${uncertain ? '，有结果待核对' : ''}`,
            effect:tracker.completed ? tracker.completed===items.length*channels.length ? 'applied' : 'partial'
              : uncertain ? 'unknown' : 'none' }
        })
    },
  }
}
