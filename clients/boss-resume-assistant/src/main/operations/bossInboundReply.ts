import { checkFollowup, validFollowup, type Exchange, type Followup, type FollowupEvidence } from './bossFollowup.js'
import { BusinessOperationState, withBusinessRecovery } from '../boss/BusinessOperationState.js'
/**
 * boss_inbound_reply operation（设计 §5.3，牛人主动打招呼 Phase 3）：对已核验的牛人主动会话
 * 原样发送「主动应答」话术，随后按渠道申请交换微信、电话（写动作，external_effect）。
 *
 * 入参由服务端组装（模型不接触正文改写权）：followup 为身份四元组 + resume_id（服务端取自
 * 简历行 boss_target），message 为话术原文，exchange 决定交换渠道（both/wechat/phone，缺省
 * both）。定位靠身份四元组（引用 30 分钟就过期，回复可能发生在读取之后很久）。
 *
 * 步骤：参数校验（connect Chrome 前 fail-fast）→ withBusinessRecovery 写动作状态机 →
 * ensureChatPage → 核对并恢复职位与「牛人发起」选择（变化时等列表稳定）→ 按四元组唯一定位
 * （找不到先回顶再找一次；仍找不到或不止一条报 UI_CHANGED，不输入不发送）→ 逐格滚入可视区
 * → 真实鼠标点开 → inspectInbound 轮询核验 → 必须 initiated && !replied（否则 not_sent/skipped、
 * effect none、零输入）→ ChatSendExecutor.sendMessage（dry_run 只输入并清空，不点发送不点交换）
 * → 消息确认发出后按微信 → 电话顺序 checkFollowup 申请交换；任一步结果未知即停止后续步骤，
 * 没轮到的渠道记 skipped，不重复输入、不盲发。发送后的歧义沿用 ChatSendError → EXECUTION_UNKNOWN
 * 的既有映射，不吞掉。
 */
import { ChatSendExecutor, editorText, type SendCheckpoint } from '../boss/ChatSendExecutor.js'
import { inboundConversations, inspectInbound, scrollInboundTargetIntoView } from '../boss/ChatInboundExecutor.js'
import { ChatReadError } from '../boss/ChatReadExecutor.js'
import { ensureChatPage, defaultSessionFactory, runBossOperation, type BossSessionFactory } from './bossContext.js'
import { ChatFilterSelectors } from '../boss/ChatFilterSelectors.js'
import { WinClickError } from '../input/WinMouseClicker.js'
import type { DomSnapshot } from '../boss/domSnapshot.js'
import { CodedOperationError, type BossOperation, type OperationResult, type OpContext } from './types.js'

/** 选择发生变化后轮询等列表重载稳定：每 500ms 一次、最多 12 次（与 boss_inbound_scan 同节奏） */
const LIST_STABLE_POLL_INTERVAL = 500
const LIST_STABLE_POLLS = 12
/** 点击条目后轮询等会话切换完成：每 500ms 一次、最多 10 次（与 boss_inbound_read 同节奏） */
const ITEM_OPEN_POLL_INTERVAL = 500
const ITEM_OPEN_POLLS = 10

/** 话术正文长度上限（服务端同口径） */
const MESSAGE_MAX_LENGTH = 2000

/** 渠道回执状态；skipped 表示本次没轮到（消息未发出或前面某步未知而停止） */
type ChannelStatus = 'requested' | 'disabled' | 'not_sent' | 'unknown' | 'skipped'

export interface BossInboundReplyArgs {
  /** 服务端已核验的简历身份绑定：resume_id + 身份四元组 */
  followup?: Followup
  /** 要原样发送的话术正文（非空，≤2000 字，不允许 {{ 占位符） */
  message?: string
  /** 交换渠道：both（缺省，微信→电话）/ wechat / phone */
  exchange?: 'both' | Exchange
  /** 只输入不点发送不点交换（测试链路），默认 false */
  dry_run?: boolean
}

export function createBossInboundReplyOperation(
  sessionFactory: BossSessionFactory = defaultSessionFactory,
  opts?: { sleep?: (ms: number) => Promise<void> },
): BossOperation<BossInboundReplyArgs> {
  return {
    name: 'boss_inbound_reply',
    execute(args: BossInboundReplyArgs, ctx: OpContext): Promise<OperationResult> {
      const followup = args?.followup
      const message = typeof args?.message === 'string' ? args.message : ''
      const exchange = args?.exchange ?? 'both'
      const dryRun = args?.dry_run === true
      // 可注入 sleep（测试提速）：缺省真实 setTimeout，列表稳定/会话切换的真实节奏不变
      const sleep = opts?.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)))
      // 整个回复共用一个写动作状态机与发送检查点：任一步结果未知即停、不重复输入、不盲发
      const state = new BusinessOperationState()
      const checkpoint: SendCheckpoint = {}
      return runBossOperation(
        { kind: 'write', name: 'boss_inbound_reply' },
        ctx,
        sessionFactory,
        // 参数前置校验（connect Chrome 之前 fail-fast）
        () => {
          if (!validFollowup(followup)) {
            return 'followup（简历身份绑定）必传且须含 resume_id、name、job 与 64 位 account/avatar 摘要（服务端按简历行 boss_target 组装）'
          }
          if (!message.trim()) return 'message（话术正文）不能为空'
          if (message.length > MESSAGE_MAX_LENGTH) {
            return `message（话术正文）最多 ${MESSAGE_MAX_LENGTH} 字（当前 ${message.length} 字）`
          }
          if (message.includes('{{')) return 'message（话术正文）不能包含 {{ 占位符：主动应答只原样发送成品话术'
          if (exchange !== 'both' && exchange !== 'wechat' && exchange !== 'phone') {
            return 'exchange 只支持 both | wechat | phone（缺省 both）'
          }
          return null
        },
        (session, tracker) => withBusinessRecovery(state, {
          name: 'boss_inbound_reply',
          operationClass: 'external_effect' as const,
          target: followup!.name,
          goal: '向牛人主动会话原样发送主动应答话术并按渠道申请交换联系方式',
          expected: '同一会话编辑区清空且新增同文出站消息，已点击的每个渠道新增本渠道交换确认',
        }, async () => {
          await ensureChatPage(session, ctx)
          // 1. 核对并恢复职位与「牛人发起」标签（与 scan/read 同款；变化时等列表稳定）
          const selectors = new ChatFilterSelectors({
            snapshot: session.snapshot,
            click: (point, viewport) => state.input(() => session.click(point, viewport)),
            signal: ctx.signal,
            sleep,
          })
          ctx.progress({ stage: 'execute', message: `核对职位「${followup!.job}」与「牛人发起」标签（借用真实鼠标，请勿移动）` })
          const jobChanged = await selectors.selectJob(followup!.job)
          const labelChanged = await selectors.selectInboundLabel()
          let listSnapshot = await session.snapshot()
          if (jobChanged || labelChanged) {
            // 选择发生变化 → 列表重新加载：轮询到条目身份序列（姓名+职位+头像摘要）连续两次一致
            const identityOf = (snap: DomSnapshot) => {
              try {
                return inboundConversations(snap).map((item) => `${item.name}|${item.job}|${item.boss_target.avatar}`).join('|')
              } catch {
                return '' // 列表尚未渲染出条目（重载中）：与上一轮比较即可
              }
            }
            let previous = identityOf(listSnapshot)
            for (let poll = 1; poll < LIST_STABLE_POLLS; poll++) {
              await sleep(LIST_STABLE_POLL_INTERVAL)
              listSnapshot = await session.snapshot()
              const current = identityOf(listSnapshot)
              if (current === previous) break
              previous = current
            }
          }
          // 2. 按身份四元组唯一定位（找不到先回顶再找一次），逐格滚入可视区
          if (!session.physicalWheel) {
            throw new WinClickError('当前会话不支持 Win32 真实滚轮（physicalWheel 缺失），无法滚动会话列表定位条目')
          }
          ctx.progress({ stage: 'execute', message: `定位会话「${followup!.name}」（按身份四元组，视口外自动逐格滚动）` })
          const { item, viewport } = await scrollInboundTargetIntoView({
            snapshot: session.snapshot,
            physicalWheel: (point, pointViewport, deltaY, notches) => state.input(() => session.physicalWheel!(point, pointViewport, deltaY, notches)),
            signal: ctx.signal,
            sleep,
          }, followup!)
          // 3. 真实鼠标点开条目，轮询核验身份与消息方向（与 read 相同的轮询）
          ctx.progress({ stage: 'execute', message: `打开「${followup!.name}」的会话并核验牛人主动状态` })
          await state.input(() => session.click(item.point, viewport))
          let opened: DomSnapshot | null = null
          let observation: { initiated: boolean; replied: boolean } | undefined
          let verifyError: unknown
          for (let poll = 0; poll < ITEM_OPEN_POLLS; poll++) {
            if (poll > 0) await sleep(ITEM_OPEN_POLL_INTERVAL)
            opened = await session.snapshot()
            try {
              observation = inspectInbound(opened, followup!)
              break
            } catch (error) {
              if (!(error instanceof ChatReadError)) throw error
              verifyError = error
            }
          }
          if (observation === undefined || opened === null) throw verifyError
          if (!observation.initiated || observation.replied) {
            // 核验不过不发送：零输入零点击，渠道全部 skipped，effect none
            const reason = !observation.initiated ? 'not_inbound' : 'already_replied'
            const reasonText = !observation.initiated
              ? '没有「牛人{name}向您发起了沟通」系统行且首条消息不是对方发送'
              : '存在我方（me）消息'
            state.notSubmitted(`会话核验不通过（${reason}），未输入未发送`)
            return {
              message: `「${followup!.name}」的会话${reasonText}，未发送任何消息或交换申请`,
              data: { replied: false, reason, message: 'not_sent', wechat: 'skipped', phone: 'skipped' },
              effect: 'none' as const,
            }
          }
          // 4. 输入并发送话术（dry_run 只输入并清空，不点发送不点交换）
          const sender = new ChatSendExecutor({ state, checkpoint,
            snapshot: session.snapshot,
            click: session.click,
            clickAndType: session.clickAndType,
            signal: ctx.signal,
          })
          ctx.progress({
            stage: 'execute',
            message: dryRun ? '输入话术（dry-run 不发送）' : '输入并发送主动应答话术',
          })
          const sent = await sender.sendMessage({ message, dryRun, contact: followup!.name, expectedContactRef: ctx.expectedContactRef })
          if (dryRun) {
            // dry_run：sendMessage 已核实编辑区内容等于话术；再用 clearInput 清空并核实已清空
            const clearInput = session.clearInput
            if (!clearInput) throw new CodedOperationError('UI_CHANGED', '当前会话不支持清空输入框（clearInput 缺失），dry-run 无法收尾')
            await state.input(() => clearInput())
            const cleared = editorText(await session.snapshot())
            if (cleared !== '') {
              state.unconfirmed('dry-run 清空编辑区未核实（草稿可能仍在输入框，未发送任何消息）')
              throw new CodedOperationError('UI_CHANGED', 'dry-run 清空编辑区未核实（草稿可能仍在输入框，未发送任何消息）：请人工查看页面')
            }
            state.execution.stage = 'postcheck'
            state.execution.verification = { status: 'met', evidence: ['dry-run：编辑区内容与话术一致且已清空核实；未点击发送，未申请交换'] }
            return {
              message: `完成：已向「${followup!.name}」输入话术（dry-run 未发送、未申请交换）`,
              data: { replied: true, message: 'dry_run', wechat: 'skipped', phone: 'skipped' },
              effect: 'none' as const,
            }
          }
          tracker.completed = sent.sent ? 1 : 0
          // 5. 消息确认发出后，按微信 → 电话顺序逐个申请交换；任一步未知即停止后续步骤
          const channels: Exchange[] = exchange === 'both' ? ['wechat', 'phone'] : [exchange]
          const statuses: Record<Exchange, ChannelStatus> = { wechat: 'skipped', phone: 'skipped' }
          let unknown = false
          let issue: 'unknown' | undefined
          const evidence: FollowupEvidence = { replied: true, expires_at: Infinity, sent: [] }
          for (const channel of channels) {
            if (unknown) { statuses[channel] = 'skipped'; continue }
            try {
              // inbound=true：交换核验按身份四元组收窄同名条目（评审修复问题 4）
              const result = await checkFollowup(session, ctx, followup!, channel, evidence, state, true)
              if (result.effect === 'applied') {
                statuses[channel] = 'requested'
                tracker.completed++
              } else {
                statuses[channel] = (result.data.status as ChannelStatus | undefined) ?? 'not_sent'
              }
            } catch (error) {
              // 仅「点击后结果未知」记 unknown 并停止；输入前的页面异常/取消原样上抛（不吞掉）
              if (state.businessEffect.status !== 'unknown') throw error
              statuses[channel] = 'unknown'
              issue = 'unknown'
              unknown = true
            }
          }
          const requested = channels.some((channel) => statuses[channel] === 'requested')
          const messageStatus = sent.sent ? 'sent' : 'not_sent'
          const effect = unknown ? ('unknown' as const) : (sent.sent || requested) ? ('applied' as const) : ('none' as const)
          const applied = channels.filter((channel) => statuses[channel] === 'requested')
          const parts = [`已向「${followup!.name}」发送主动应答话术`]
          if (applied.length) parts.push(`已申请交换${applied.join('、')}`)
          if (unknown) parts.push('有步骤结果未知，已停止后续操作，请人工核对')
          return {
            message: `完成：${parts.join('，')}`,
            data: { replied: true, message: messageStatus, wechat: statuses.wechat, phone: statuses.phone, ...(issue ? { issue } : {}) },
            effect,
          }
        }),
      )
    },
  }
}
