import { runVerifiedPageOperation } from './pageOperation.js'
/**
 * boss_inbound_scan operation（设计 §5.1，牛人主动打招呼 Phase 1）：沟通页选定职位与
 * 「牛人发起」标签后扫描主动打招呼名单（只读）。
 *
 * 「牛人发起」标签下是主动向我方打招呼的候选人。步骤：ensureChatPage → 选职位（已是目标
 * 零点击）→ 选「牛人发起」（已是零点击）→ 快照列表 → 每条产出姓名/职位/时间/未读数/身份
 * 四元组摘要与 candidate_ref。job_name 必须与沟通页职位下拉「 _ 」前文本精确一致，匹配 0 或
 * 多个报 UI_CHANGED 并列出可选项。
 *
 * 只读（effect=none），但选职位/标签借用真实鼠标（下拉点开与选项点击），期间用户不能动鼠标。
 * 处理后页面保持所选职位与「牛人发起」标签，不自动还原。取列表当前窗口全部条目，由服务端
 * 过滤已处理后再截取 limit（limit 是服务端工具入参，CLI 不截断）。
 *
 * boss_target 只含摘要（name/job/account/avatar），服务端入库用，不进模型上下文。
 */
import { ensureChatPage, defaultSessionFactory, runBossOperation, type BossSessionFactory } from './bossContext.js'
import { ChatFilterSelectors } from '../boss/ChatFilterSelectors.js'
import { inboundConversations, inboundReference, scrollInboundListToTop } from '../boss/ChatInboundExecutor.js'
import { WinClickError } from '../input/WinMouseClicker.js'
import type { DomSnapshot } from '../boss/domSnapshot.js'
import { type BossOperation, type OperationResult, type OpContext } from './types.js'

/** 选择发生变化后轮询等列表重载稳定：每 500ms 一次、最多 12 次（约 6 秒；真机选职位后约 2.5 秒稳定为 40 条） */
const LIST_STABLE_POLL_INTERVAL = 500
const LIST_STABLE_POLLS = 12

export interface BossInboundScanArgs {
  /** 职位名（沟通页职位下拉「 _ 」前文本，精确匹配；非空且不超过 100 字） */
  job_name?: string
}

export function createBossInboundScanOperation(
  sessionFactory: BossSessionFactory = defaultSessionFactory,
  opts?: { sleep?: (ms: number) => Promise<void> },
): BossOperation<BossInboundScanArgs> {
  return {
    name: 'boss_inbound_scan',
    execute(args: BossInboundScanArgs, ctx: OpContext): Promise<OperationResult> {
      const rawJob = args?.job_name
      const jobName = typeof rawJob === 'string' ? rawJob.trim() : ''
      // 可注入 sleep（测试提速）：缺省真实 setTimeout，列表稳定等待的真实节奏不变
      const sleep = opts?.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)))
      return runBossOperation(
        { kind: 'readonly', name: 'boss_inbound_scan' },
        ctx,
        sessionFactory,
        // 参数前置校验（connect Chrome 之前 fail-fast）
        () => {
          if (!jobName) return 'job_name（职位名）必传：请传沟通页职位下拉中的精确职位名（「 _ 」前文本）'
          if (jobName.length > 100) return `job_name（职位名）最多 100 字（当前 ${jobName.length} 字）`
          return null
        },
        async (session) => {
          const verified = await runVerifiedPageOperation(
            {
              name: 'boss_inbound_scan',
              operationClass: 'page_state',
              target: jobName,
              goal: '在沟通页选定职位与「牛人发起」标签并读取会话名单',
              expected: '职位与标签读回一致，名单条目身份四元组完整可读',
            },
            async (attempt) => {
              await ensureChatPage(session, ctx)
              const selectors = new ChatFilterSelectors({
                snapshot: session.snapshot,
                click: (point, viewport) => attempt.input(() => session.click(point, viewport)),
                signal: ctx.signal,
                // 可注入 sleep（测试提速）：缺省真实 setTimeout，风控节奏不变
                sleep: opts?.sleep,
              })
              ctx.progress({ stage: 'execute', message: `核对并选择职位「${jobName}」与「牛人发起」标签（借用真实鼠标，请勿移动）` })
              const jobChanged = await selectors.selectJob(jobName)
              const labelChanged = await selectors.selectInboundLabel()
              let listSnapshot = await session.snapshot()
              if (jobChanged || labelChanged) {
                // 选择发生变化 → 列表重新加载：轮询到条目身份序列（姓名+职位+头像摘要）连续两次一致
                const identityOf = (snap: DomSnapshot) =>
                  inboundConversations(snap).map((item) => `${item.name}|${item.job}|${item.boss_target.avatar}`).join('|')
                let previous = identityOf(listSnapshot)
                for (let poll = 1; poll < LIST_STABLE_POLLS; poll++) {
                  await sleep(LIST_STABLE_POLL_INTERVAL)
                  listSnapshot = await session.snapshot()
                  const current = identityOf(listSnapshot)
                  if (current === previous) break
                  previous = current
                }
              }
              // 读取条目前先回顶（真机 P1）：窗口化列表可能停在任意位置（上次读取滚动后），
              // 回顶保证每次扫描结果都是「最近的一窗」，与列表当前被滚到哪里无关
              if (!session.physicalWheel) {
                throw new WinClickError('当前会话不支持 Win32 真实滚轮（physicalWheel 缺失），无法回顶会话列表')
              }
              ctx.progress({ stage: 'execute', message: '会话列表回顶（借用真实滚轮，请勿移动）' })
              listSnapshot = await scrollInboundListToTop({
                snapshot: session.snapshot,
                physicalWheel: (point, pointViewport, deltaY, notches) => attempt.input(() => session.physicalWheel!(point, pointViewport, deltaY, notches)),
                signal: ctx.signal,
                sleep,
              })
              const items = inboundConversations(listSnapshot).map((item) => {
                const bossTarget = item.boss_target
                const entry: Record<string, unknown> = {
                  name: item.name,
                  job: item.job,
                  ...(item.time !== undefined ? { time: item.time } : {}),
                  unread: item.unread,
                  candidate_ref: inboundReference(bossTarget),
                  boss_target: bossTarget,
                }
                return entry
              })
              attempt.verified({
                status: 'met',
                evidence: [
                  `职位「${jobName}」与标签「牛人发起」读回一致，会话名单 ${items.length} 条且身份四元组完整`,
                ],
              })
              return {
                message: `完成：已选职位「${jobName}」与「牛人发起」，当前名单 ${items.length} 条主动打招呼会话`,
                data: {
                  selection: { job: jobName, label: '牛人发起' },
                  items,
                },
                effect: 'none' as const,
              }
            },
            ctx.previousPageExecution,
          )
          return { ...verified.value, data: { ...verified.value.data, operation_recovery: verified.facts } }
        },
      )
    },
  }
}
