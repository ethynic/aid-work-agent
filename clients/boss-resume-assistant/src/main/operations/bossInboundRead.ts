import { runVerifiedPageOperation, retainedReadCleanupFailure } from './pageOperation.js'
/**
 * boss_inbound_read operation（设计 §5.2，牛人主动打招呼 Phase 1）：打开「牛人发起」名单中的
 * 一个会话，核验确属牛人主动且我方未回复后读取在线简历（只读，effect 恒为 none）。
 *
 * 步骤：ensureChatPage → 核对并恢复职位与「牛人发起」选择 → 按引用唯一定位（找不到报
 * NO_MATCHING_CANDIDATES）→ 条目不在列表可视区则逐格滚动（真实滚轮）→ 真实鼠标点击条目 →
 * inspectInbound 核验身份四元组与消息方向：非牛人主动 skipped='not_inbound'；我方已回复
 * skipped='already_replied'（两种都不读简历）→ 点「在线简历」→ 无大画布 skipped='no_online_resume'
 * → ResumeReader 分段截图拼接（沟通页浮层画布中间滚动位有 1 像素裁剪差，matchesCanvas 已放行）
 * → 无论成败都关闭浮层（close-btn 主路径，Esc 兜底）。
 *
 * 成功 data = buildResumePayload(name, job_name, result, 'param') + boss_target + inbound 标记。
 * 读取成功但浮层关闭失败：保留读取结果并附 cleanup_error（retainedReadCleanupFailure 同款）。
 * 读简历按份识别费在云端姓名门后扣，与本 CLI 无关；本操作永不 reject，失败走 CodedOperationError
 * 与 errorMapping。
 */
import { RESUME_SNAPSHOT_OPTIONS, ResumeReader, locateResumeCanvas, type ResumeReadResult } from '../boss/ResumeReader.js'
import { viewportOf } from '../boss/FilterSetter.js'
import { ensureChatPage, defaultSessionFactory, runBossOperation, type BossSessionFactory } from './bossContext.js'
import { ChatFilterSelectors } from '../boss/ChatFilterSelectors.js'
import {
  closeResumeOverlay,
  inspectInbound,
  resumeButtonPoint,
  resumeDialogVisible,
  scrollInboundItemIntoView,
} from '../boss/ChatInboundExecutor.js'
import { ChatReadError } from '../boss/ChatReadExecutor.js'
import type { DomSnapshot } from '../boss/domSnapshot.js'
import { buildResumePayload, sameViewAt, stitchParts, wheelCenter } from './bossResumeDetail.js'
import { WinClickError } from '../input/WinMouseClicker.js'
import { CodedOperationError, type BossOperation, type OperationResult, type OpContext } from './types.js'

/** 点击「在线简历」后轮询等浮层与 iframe 渲染：每 500ms 一次、最多 6 次（真机探查点开后约 3 秒出画布） */
const RESUME_OPEN_POLL_INTERVAL = 500
const RESUME_OPEN_POLLS = 6
/** 点击条目后轮询等会话切换完成：每 500ms 一次、最多 10 次（约 5 秒；真机切换异步完成，立即快照读到旧选中态） */
const ITEM_OPEN_POLL_INTERVAL = 500
const ITEM_OPEN_POLLS = 10

export interface BossInboundReadArgs {
  /** 候选人姓名（与扫描名单一致；非空且不超过 30 字） */
  name?: string
  /** boss_inbound_scan 返回的候选人引用（不可按姓名猜选） */
  candidate_ref?: string
  /** 职位名（与扫描一致；页面选择被改动时按扫描同款恢复） */
  job_name?: string
}

export function createBossInboundReadOperation(
  sessionFactory: BossSessionFactory = defaultSessionFactory,
  opts?: { sleep?: (ms: number) => Promise<void> },
): BossOperation<BossInboundReadArgs> {
  return {
    name: 'boss_inbound_read',
    execute(args: BossInboundReadArgs, ctx: OpContext): Promise<OperationResult> {
      const rawName = args?.name
      const name = typeof rawName === 'string' ? rawName.trim() : ''
      const ref = typeof args?.candidate_ref === 'string' ? args.candidate_ref : ''
      const rawJob = args?.job_name
      const jobName = typeof rawJob === 'string' ? rawJob.trim() : ''
      // 可注入 sleep（测试提速）：缺省真实 setTimeout，等浮层渲染/列表重排的真实节奏不变
      const sleep = opts?.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)))
      const intent = {
        name: 'boss_inbound_read',
        // 读取并返回结果（boss_resume_detail 同类）：与 retainedReadCleanupFailure 产出的
        // result_kind 'business_result' 同属 readonly 策略，服务端 visual_recovery_policy
        // 亦为 "readonly"，恢复事实才能被两侧 admit。
        operationClass: 'readonly' as const,
        target: name,
        goal: '打开牛人主动会话并核验后读取在线简历',
        expected: '身份四元组核验一致、牛人主动且我方未回复，拼接图已产生且简历浮层已关闭',
      }
      return runBossOperation(
        { kind: 'readonly', name: 'boss_inbound_read' },
        ctx,
        sessionFactory,
        // 参数前置校验（connect Chrome 之前 fail-fast）
        () => {
          if (!name) return 'name（候选人姓名）必传：请传 boss_inbound_scan 名单中的姓名'
          if (name.length > 30) return `name（候选人姓名）最多 30 字（当前 ${name.length} 字）`
          if (!/^boss-inbound-v1:\d{13}:[a-f0-9]{64}$/.test(ref)) {
            return 'candidate_ref 必须是 boss_inbound_scan 返回的引用（boss-inbound-v1:13 位时间戳:64 位摘要），不可按姓名猜选'
          }
          if (!jobName) return 'job_name（职位名）必传：须与扫描时的职位一致，用于核对并恢复页面选择'
          if (jobName.length > 100) return `job_name（职位名）最多 100 字（当前 ${jobName.length} 字）`
          return null
        },
        async (session) => {
          const verified = await runVerifiedPageOperation(intent, async (attempt) => {
            await ensureChatPage(session, ctx)
            const selectors = new ChatFilterSelectors({
              snapshot: session.snapshot,
              click: (point, viewport) => attempt.input(() => session.click(point, viewport)),
              signal: ctx.signal,
              sleep: opts?.sleep,
            })
            ctx.progress({ stage: 'execute', message: `核对职位「${jobName}」与「牛人发起」标签（借用真实鼠标，请勿移动）` })
            await selectors.selectJob(jobName)
            await selectors.selectInboundLabel()

            // 定位条目：不在列表可视区则逐格滚动（真实滚轮），每格后按引用重新定位
            if (!session.physicalWheel) {
              throw new WinClickError('当前会话不支持 Win32 真实滚轮（physicalWheel 缺失），无法滚动会话列表定位条目')
            }
            ctx.progress({ stage: 'execute', message: `定位会话「${name}」（视口外自动逐格滚动）` })
            const { item, viewport } = await scrollInboundItemIntoView({
              snapshot: session.snapshot,
              physicalWheel: (point, pointViewport, deltaY, notches) => attempt.input(() => session.physicalWheel!(point, pointViewport, deltaY, notches)),
              signal: ctx.signal,
              sleep: opts?.sleep,
            }, name, ref)

            // 真实鼠标点击条目打开会话，轮询核验身份四元组与消息方向。
            // 真机（2026-12-18 P1）：点击后会话切换异步完成，立即快照会读到「未选中联系人」或
            // 旧选中项 → inspectInbound 抛身份核验类错误（ChatReadError）。此类错误在时限内
            // 等待重试；inspectInbound 正常返回（含 initiated=false / replied=true 的跳过判定）
            // 不重试；超过时限仍失败才抛最后一次错误。
            await attempt.input(() => session.click(item.point, viewport))
            const target = item.boss_target
            let opened: DomSnapshot | null = null
            let observation: { initiated: boolean; replied: boolean } | undefined
            let verifyError: unknown
            for (let poll = 0; poll < ITEM_OPEN_POLLS; poll++) {
              if (poll > 0) await sleep(ITEM_OPEN_POLL_INTERVAL)
              opened = await session.snapshot()
              try {
                observation = inspectInbound(opened, target)
                break
              } catch (error) {
                if (!(error instanceof ChatReadError)) throw error
                verifyError = error
              }
            }
            if (observation === undefined || opened === null) throw verifyError
            if (!observation.initiated) {
              attempt.verified({ status: 'met', evidence: [`会话「${name}」已打开并核验身份，但没有「牛人{name}向您发起了沟通」系统行，首条消息也不是对方发送`] })
              return {
                message: `「${name}」的会话不是牛人主动发起，未读取简历`,
                data: { skipped: 'not_inbound', boss_target: target },
                effect: 'none' as const,
              }
            }
            if (observation.replied) {
              attempt.verified({ status: 'met', evidence: [`会话「${name}」已打开并核验身份，存在我方（me）消息`] })
              return {
                message: `「${name}」的会话我方已回复，未读取简历`,
                data: { skipped: 'already_replied', boss_target: target },
                effect: 'none' as const,
              }
            }

            // 打开在线简历：入口必须唯一；点击后轮询快照等浮层渲染（大画布出现即继续）
            const buttonPoint = resumeButtonPoint(opened)
            await attempt.input(() => session.click(buttonPoint, viewportOf(opened)))
            let overlaySnap = await session.snapshot(RESUME_SNAPSHOT_OPTIONS)
            let rect = locateResumeCanvas(overlaySnap)
            for (let poll = 1; !rect && poll < RESUME_OPEN_POLLS; poll++) {
              await sleep(RESUME_OPEN_POLL_INTERVAL)
              overlaySnap = await session.snapshot(RESUME_SNAPSHOT_OPTIONS)
              rect = locateResumeCanvas(overlaySnap)
            }
            if (!rect) {
              // 轮询结束仍无画布：浮层壳存在才判「未开放在线简历」；连浮层都没出现是点击未生效
              if (!resumeDialogVisible(overlaySnap)) {
                throw new CodedOperationError(
                  'UI_CHANGED',
                  `点击「在线简历」后浮层未出现（等待约 ${RESUME_OPEN_POLLS * RESUME_OPEN_POLL_INTERVAL}ms 仍无 dialog-wrap.active）：点击可能未生效，请人工查看页面`,
                )
              }
              await closeResumeOverlay({
                snapshot: session.snapshot,
                click: (point, pointViewport) => attempt.input(() => session.click(point, pointViewport)),
                pressEscape: session.pressEscape,
                signal: ctx.signal,
                sleep: opts?.sleep,
              })
              attempt.verified({ status: 'met', evidence: [`「${name}」会话已核验为牛人主动且我方未回复，浮层已打开但未出现简历画布（未开放在线简历），浮层已关闭`] })
              return {
                message: `「${name}」未开放在线简历，未读取`,
                data: { skipped: 'no_online_resume', boss_target: target },
                effect: 'none' as const,
              }
            }

            // 分段截图拼接（同 boss_resume_detail 口径：滚轮落点取画布中心、sameViewAt、stitchParts）
            const reader = new ResumeReader({
              snapshot: () => session.snapshot(RESUME_SNAPSHOT_OPTIONS),
              captureFullpage: session.captureFullpage,
              wheel: (deltaY, notches) => attempt.input(() => {
                if (!session.physicalWheel) throw new WinClickError('当前会话不支持 Win32 真实滚轮（physicalWheel 缺失）')
                return session.physicalWheel(wheelCenter(rect), viewportOf(overlaySnap), deltaY, notches)
              }),
              sameView: (a, b) => sameViewAt(a, b, rect),
              stitch: stitchParts,
              signal: ctx.signal,
              sleep: opts?.sleep,
              onProgress: (stage, info) => {
                if (stage === 'stitch') ctx.progress({ stage: 'execute', message: `拼接 ${info.segments} 段截图（云端识别准备）` })
              },
            })
            ctx.progress({ stage: 'execute', message: '读取在线简历：回顶并分段截图（借用真实鼠标，请勿移动）' })
            let result: ResumeReadResult
            try {
              result = await reader.readResume()
            } catch (readError) {
              // 读取失败也要关闭浮层；关闭再失败以其错误覆盖（浮层残留是更需人工处理的状态）
              await closeResumeOverlay({
                snapshot: session.snapshot,
                click: (point, pointViewport) => attempt.input(() => session.click(point, pointViewport)),
                pressEscape: session.pressEscape,
                signal: ctx.signal,
                sleep: opts?.sleep,
              })
              throw readError
            }
            const payload = {
              ...buildResumePayload(name, jobName, result, 'param'),
              boss_target: target,
              inbound: { initiated: 'candidate', replied: false },
            }
            attempt.verified({
              status: result.segments > 0 && result.width > 0 && result.height > 0 && result.imageBuffer.length > 0 ? 'met' : 'inconclusive',
              evidence: [`已采集${result.segments}段并拼接${result.width}x${result.height}图像，底部确认${result.bottomReached}`],
            })
            // 收尾：浮层必须关闭；关闭失败保留读取结果（retainedReadCleanupFailure 同款）
            try {
              await closeResumeOverlay({
                snapshot: session.snapshot,
                click: (point, pointViewport) => attempt.input(() => session.click(point, pointViewport)),
                pressEscape: session.pressEscape,
                signal: ctx.signal,
                sleep: opts?.sleep,
              })
            } catch (closeError) {
              const pending = retainedReadCleanupFailure(closeError, intent, attempt.execution)
              return {
                message: `完成：读取「${name}」牛人主动简历拼接图（${result.segments} 段）；已保留读取结果，浮层关闭尚未确认，请人工关闭`,
                data: { ...payload, operation_recovery: pending.facts, cleanup_error: pending.cleanupError },
                effect: 'none' as const,
              }
            }
            const seamWarn = result.suspectSeams.length > 0
              ? `；⚠️ 可疑拼接接缝（错位：${result.suspectSeams.join('、')}）：拼接图内容可能有重复/缺失，请人工核对拼接图`
              : ''
            return {
              message: `完成：读取「${name}」牛人主动简历拼接图（${result.segments} 段，${result.width}x${result.height}，云端识别后入库）${seamWarn}`,
              data: payload,
              effect: 'none' as const,
            }
          }, ctx.previousPageExecution)
          // body 内已带 operation_recovery（保留读取的收尾事实）时优先；否则用本次验证事实
          const bodyData: Record<string, unknown> = verified.value.data
          const recovery = bodyData.operation_recovery ?? verified.facts
          return { ...verified.value, data: { ...bodyData, operation_recovery: recovery } }
        },
      )
    },
  }
}
