import { RESUME_SNAPSHOT_OPTIONS } from '../boss/ResumeReader.js'
import { isBossPage } from '../boss/PageNavigator.js'
import { operationRecoveryFacts, operationRecoveryFailure } from './pageOperation.js'
/**
 * boss_resume_batch operation：推荐牛人页逐个点开当前视口牛人卡片 → 读取简历 → 自动关闭 → 下一份。
 *
 * 「打开简历→读拼接图」串联的最后一环：模仿 greet 的逐个模式，每张卡
 * CDP 浏览类点击打开详情（真机 2026-08-17 实证卡片点击 CDP 有效）→ 复用 ResumeReader
 * 读取管线（Win32 滚轮回顶 → 分段截图 → 拼接，见 ResumeBatchReader 头注释）→ Escape 关闭。
 * 文本识别在云端（boss_resume_batch 工具层逐份调多模态模型，2026-09-17 去 OCR 化）。
 *
 * 只读（effect=none），但每份简历的滚动借用真实鼠标约 30 秒，执行期间用户手不能碰鼠标。
 * 输出契约：data = { resumes: [单份契约 payload（buildResumePayload，与 boss_resume_detail 同契约，
 * name_source='dom'，无 ocr_text——云端识别后回填）], failures: [{name, error}], attempted }。
 * 云端 BossResumeBatchTool 逐份识别+入简历库。
 * 单份失败（打开超时/读取失败/姓名无法确定）记 failures 后继续下一份；全部失败仍 success（信息在 data）。
 */
import fsp from 'node:fs/promises'
import { ResumeBatchReader, type ResumeBatchCheckpoint, type BatchResumeResult } from '../boss/ResumeBatchReader.js'
import { loadedCandidates, validateCardFilters, type AgeRangeFilter } from '../boss/LoadedCandidateNavigation.js'
import { mapExecutorError } from './errorMapping.js'
import { membershipAccountKey } from '../boss/MembershipInspector.js'
import { ensureExpectedCity } from '../boss/CityFilter.js'
import { JobSwitcher, FILTER_BUTTON_PATTERN } from '../boss/JobSwitcher.js'
import { viewportOf } from '../boss/FilterSetter.js'
import { buildResumePayload, wheelCenter, sameViewAt, stitchParts } from './bossResumeDetail.js'
import { WinClickError } from '../input/WinMouseClicker.js'
import type { ReceiptPartialItem } from './receipt.js'
import {
  defaultSessionFactory,
  runBossOperation,
  type BossSessionFactory,
} from './bossContext.js'
import { CodedOperationError, okResult, type BossOperation, type OperationResult, type OpContext } from './types.js'

export interface BossResumeBatchArgs {
  /** 读取份数上限（默认 1；CLI 层最大 10，MCP schema 收紧到 3） */
  limit?: number
  /** 可选：拼接长图保存目录（每份存 `<姓名>.png`，目录自动创建） */
  save_dir?: string
  exclude_names?: string[]
  expected_job_name?: string
  ranked?: { job_id: string; contact_limit: number; screen_limit?: number; segment_size?: number; segment_limit?: number }
  ranked_scope?: string
  exclude_cards?: string[]
  /** 年龄条件（职位要求或用户条件含年龄时必须传，没有年龄条件时不传）：点击候选人卡片进入详情前先按列表卡片年龄匹配，不符合则跳过不点击 */
  age?: AgeRangeFilter
  activity?: string[]
}

/** operation 层 limit 上限；MCP schema 用 maximum=3 收紧（每份约 30 秒滚动截图，设计 §14 同 greet） */
const LIMIT_MAX = 10

/** Capability result: arguments can be passed to the next operation, with limit chosen by the caller. */
export function buildResumeContinuation(
  processedNames: string[], excludedNames: string[], jobName: string | null, stopReason: string, age?: AgeRangeFilter, activity?: string[],
) {
  const names = [...new Set([...excludedNames, ...processedNames].map((name) => name.trim()).filter(Boolean))]
  const reason = ['no_matching_candidates', 'recommendations_boundary'].includes(stopReason) ? stopReason
    : !names.length || !jobName ? 'missing_context' : names.length >= 1000 ? 'history_limit' : stopReason
  const available = reason === 'limit_reached' || reason === 'viewport_complete'
  return {
    available, reason,
    tool: available ? 'boss_resume_next' : null,
    arguments: available ? { exclude_names: names, expected_job_name: jobName, ...(age ? { age } : {}), ...(activity ? { activity } : {}) } : null,
    processed_count: names.length,
    deduplication: 'candidate_name',
    filters_verified: false,
  }
}

export function createBossResumeBatchOperation(
  sessionFactory: BossSessionFactory = defaultSessionFactory,
  continuation = false,
): BossOperation<BossResumeBatchArgs> {
  const operationName = continuation ? 'boss_resume_next' : 'boss_resume_batch'
  return {
    name: operationName,
    execute(args: BossResumeBatchArgs, ctx: OpContext): Promise<OperationResult> {
      const limit = args?.limit ?? (continuation ? 3 : 1)
      const saveDir = (args?.save_dir ?? '').trim()
      const checkpoint: ResumeBatchCheckpoint = {}
      let rankedScope = args.ranked_scope
      const rankedHistory = () => rankedScope
        ? { ranked_scope: rankedScope, processed_cards: [...checkpoint.processedCards ?? []] } : {}
      const payloads = new Map<BatchResumeResult, Record<string, unknown>>()
      const payloadFor = (resume: BatchResumeResult, job: string | null): Record<string, unknown> => {
        let payload = payloads.get(resume)
        if (!payload) {
          payload = buildResumePayload(resume.name, job, resume.readResult, 'dom')
          if (resume.greetingTarget) payload.boss_target = resume.greetingTarget
          if (resume.cardKey) payload.card_key = resume.cardKey
          payloads.set(resume, payload)
        }
        return payload
      }
      const partialResults = (): ReceiptPartialItem[] => {
        const items = new Map<string, ReceiptPartialItem>()
        for (const failure of checkpoint.failures ?? []) {
          if (failure.itemRef) items.set(failure.itemRef, { item_ref: failure.itemRef, status: 'failed',
            known_effect: 'none', reason: { code: 'RESUME_READ_FAILED', message: failure.error } })
        }
        for (const resume of checkpoint.resumes ?? []) {
          if (resume.itemRef) items.set(resume.itemRef, { item_ref: resume.itemRef, status: 'completed', known_effect: 'none' })
        }
        return [...items.values()]
      }
      const failuresForResult = () => (checkpoint.failures ?? []).map(({ itemRef, ...failure }) => failure)
      let originalJob: string | null | undefined
      let originalAccount: string | undefined
      const runSession = (ctx: OpContext): Promise<OperationResult> => runBossOperation(
        { kind: 'readonly', name: operationName },
        { ...ctx, recoveryJobName: originalJob ?? (typeof args.expected_job_name === 'string' ? args.expected_job_name.trim() : undefined) },
        sessionFactory,
        () => {
          if (!Number.isInteger(limit) || limit <= 0 || limit > LIMIT_MAX) {
            return `limit 必须是 1-${LIMIT_MAX} 的整数：${String(args?.limit)}`
          }
          if (args?.save_dir !== undefined && !saveDir) {
            return 'save_dir（拼接图保存目录）不能为空'
          }
          const filterError = validateCardFilters(args)
          if (filterError) return filterError
          if (continuation && (!Array.isArray(args.exclude_names) || !args.exclude_names.length
            || args.exclude_names.length >= 1000 || args.exclude_names.some((n) => typeof n !== 'string' || !n.trim() || n.length > 30)
            || typeof args.expected_job_name !== 'string' || !args.expected_job_name.trim() || args.expected_job_name.trim().length > 100)) {
            return '续筛必须提供有效 exclude_names（1-999项）及 expected_job_name（1-100字）'
          }
          return null
        },
        async (session) => {
          try {
            if (!isBossPage(await session.getUrl(), 'recommend')) {
              throw new CodedOperationError('WRONG_PAGE', '续筛必须在原推荐牛人列表页，请先恢复该页面')
            }
            // 前置校验：必须在推荐牛人列表页（无「筛选」按钮即 WRONG_PAGE）。
            // 已知局限（坑 17）：仍用文案判定——沟通页 DOM 内嵌推荐 iframe 时文案同样命中、会误通过
            // （本 op 只读、无外部写副作用）；boss_greet 已于 2026-08-26 改 URL 判定（/web/chat/recommend），
            // 本 op 待跟进同样改造。
            // 已打开的简历详情弹层不算错页：boss_resume_detail 读完不关详情，ResumeBatchReader
            // 入口会先 Escape 关掉残留弹层再点卡片（关不掉 fail-loud，防止把残留简历误记到卡片姓名下）。
            const probe = await session.snapshot(args.ranked ? RESUME_SNAPSHOT_OPTIONS : undefined)
            if (!probe.strings.some((s) => FILTER_BUTTON_PATTERN.test(s.trim()))) {
              throw new CodedOperationError(
                'WRONG_PAGE',
                '当前页面不是推荐牛人列表页（未找到「筛选」按钮）：请先用 boss_goto 切换到「推荐牛人」页',
              )
            }
            // job_name 一次取足：推荐页职位框当前职位（非推荐页为 null，契约可选）
            const jobBox = new JobSwitcher({ snapshot: session.snapshot, click: session.click }).locateJobBox(probe)
            const jobName = jobBox.name ?? null
            const account = membershipAccountKey(probe)
            if (args.ranked) {
              const currentScope = loadedCandidates(probe)[0]?.rankedScope
              if ((currentScope && rankedScope && currentScope !== rankedScope) || (continuation && !rankedScope)) {
                throw new CodedOperationError('UI_CHANGED', '原账号、职位或筛选范围变化，停止按评分筛选')
              }
              rankedScope ??= currentScope ?? undefined
              if (!rankedScope) throw new CodedOperationError('UI_CHANGED', '无法核对原筛选范围，未读取')
            }
            if (originalAccount && account && account !== originalAccount) throw new CodedOperationError('UI_CHANGED', '恢复后原账号已变化，保留已读资料，不改读其他账号候选人')
            originalAccount ??= account ?? undefined
            if (originalJob !== undefined && originalJob !== jobName) throw new CodedOperationError('JOB_CHANGED', '恢复后职位已变化，保留已读资料，不改读新职位候选人')
            originalJob ??= jobName
            if (continuation && jobName !== args.expected_job_name?.trim()) {
              throw new CodedOperationError('JOB_CHANGED', '当前职位与上次筛选不一致，请恢复原职位或开始新一轮筛选')
            }

            if (saveDir) {
              await fsp.mkdir(saveDir, { recursive: true })
            }
            ctx.progress({
              stage: 'execute',
              current: 0,
              total: limit,
              message: `逐个打开简历并读取（借用真实鼠标滚动，请勿移动）0/${limit}`,
            })
            const reader = new ResumeBatchReader({
              ensureCity: (initial, click) => ensureExpectedCity({ ...session, click, signal: ctx.signal }, jobName ?? undefined, {
                initial, city: jobBox.city, account,
                verifyOnly: continuation || !!args.ranked_scope || !!checkpoint.current || !!checkpoint.attempted,
              }),
              checkpoint,
              snapshot: () => session.snapshot(RESUME_SNAPSHOT_OPTIONS),
              click: (point, viewport) => session.click(point, viewport),
              clickBrowse: session.clickBrowse,
              pressEscape: session.pressEscape,
              captureFullpage: session.captureFullpage,
              wheel: (rect, viewport, deltaY, notches) => {
                if (!session.physicalWheel) throw new WinClickError('当前会话不支持 Win32 真实滚轮（physicalWheel 缺失）')
                return session.physicalWheel(wheelCenter(rect), viewport, deltaY, notches)
              },
              sameView: (a, b, rect) => sameViewAt(a, b, rect),
              stitch: stitchParts,
              scroll: session.mouseWheel,
              signal: ctx.signal,
              onProgress: (done) => {
                ctx.progress({
                  stage: 'execute',
                  current: done,
                  total: limit,
                  message: `逐个打开简历并读取（借用真实鼠标滚动，请勿移动）${done}/${limit}`,
                })
              },
            })
            const result = await reader.readBatch({ limit, saveDir: saveDir || undefined,
              rankedScope, excludeCards: args.exclude_cards,
              excludeNames: args.exclude_names?.map((n) => n.trim()), scanMore: continuation || !!args.ranked, age: args.age, activity: args.activity })
            const failures = result.failures.map(({ execution, itemRef, ...failure }) => ({
              ...failure,
              ...(execution ? { operation_recovery: {
                ...operationRecoveryFacts({ name: operationName, operationClass: 'readonly', target: failure.name ?? undefined,
                  goal: '读取当前候选人简历并关闭详情', expected: '当前份拼接图已产生且详情已关闭' }, execution),
                error: { code: 'UI_CHANGED', source: execution.stage, summary: failure.error.slice(0, 1000) },
              } } : {}),
            }))
            const facts = operationRecoveryFacts({ name: operationName, operationClass: 'readonly',
              resultKind: result.resumes.length > 0 ? 'business_result' : 'page_state',
              goal: result.resumes.length > 0 && result.recovery ? '保留已读取资料，完成关闭详情及恢复列表的收尾' : '逐项读取简历并恢复推荐列表',
              expected: result.resumes.length > 0 && result.recovery ? '详情画布和详情操作列关闭，原推荐列表可访问' : '每份原详情已验证并产生拼接图，收尾后详情画布消失' },
              result.recovery?.execution ?? { ...reader.batchExecution, stage: 'postcheck',
                verification: { status: 'met', evidence: [`逐项处理完成，读取${result.resumes.length}份，失败${result.failures.length}项，停止原因${result.stop_reason}`] } })
            if (result.recovery) {
              facts.error = { code: result.recovery.code, source: result.recovery.execution.stage, summary: result.recovery.summary.slice(0, 1000) }
              if (result.recovery.nativeInputFailure) facts.native_input_failure = result.recovery.nativeInputFailure
              if (result.resumes.length === 0) operationRecoveryFailure(new CodedOperationError(
                result.recovery.code as import('./types.js').ErrorCode, result.recovery.summary), facts,
                { resumes: [], failures, attempted: result.attempted, processed_names: result.processed_names, stop_reason: result.stop_reason })
            }
            const names = result.resumes.map((r) => r.name).join('、')
            let message: string
            if (result.stop_reason === 'no_matching_candidates') {
              message = '当前筛选条件没有符合的牛人，已停止读取；下方为推荐内容，未读取或打开推荐卡片'
            } else if (result.stop_reason === 'recommendations_boundary') {
              message = `已读取 ${result.resumes.length} 份筛选结果简历，到达推荐内容边界，已停止继续读取`
            } else if (result.resumes.length === 0 && result.failures.length === 0 && result.skipped_by_activity) {
              message = `完成：无符合卡片条件的候选人，未读取简历（活跃度跳过 ${result.skipped_by_activity} 人，年龄跳过 ${result.skipped_by_age ?? 0} 人）`
            } else if (result.resumes.length === 0 && result.failures.length === 0 && result.skipped_by_age) {
              message = `完成：可见候选人均不符合年龄条件（跳过 ${result.skipped_by_age} 人），未读取简历`
            } else if (result.resumes.length === 0 && result.failures.length > 0) {
              const first = result.failures[0]!
              message = `完成：未能读取任何简历（尝试 ${result.attempted} 张卡片全部失败，第一个失败：${first.name ?? '未知姓名'}—${first.error}）`
            } else {
              message = `完成：成功读取 ${result.resumes.length} 份简历（${names}）`
              if (result.failures.length > 0) {
                const first = result.failures[0]!
                message += `，失败 ${result.failures.length} 个（第一个：${first.name ?? '未知姓名'}—${first.error}）`
              }
            }
            // P1 接缝质量警告：任一份存在可疑接缝（错位）→ 提示人工核对（元信息随各份 payload 带）
            const seamSuspect = result.resumes.filter((r) => r.readResult.suspectSeams.length > 0)
            if (seamSuspect.length > 0) {
              const namesSuspect = seamSuspect.map((r) => r.name).join('、')
              message += `；⚠️ ${seamSuspect.length} 份存在可疑拼接接缝（${namesSuspect}）：拼接图内容可能有重复/缺失，请人工核对拼接图`
            }
            // 「可见候选人均不符合年龄条件」分支已含跳过数，不重复追加
            if (result.skipped_by_activity && (result.resumes.length || result.failures.length)) {
              message += `；点击前按活跃度过滤跳过 ${result.skipped_by_activity} 人`
            }
            if (result.skipped_by_age && !(result.resumes.length === 0 && result.failures.length === 0)) {
              message += `；点击前按年龄过滤跳过 ${result.skipped_by_age} 人`
            }
            return {
              message,
              data: {
                operation_recovery: facts,
                resumes: result.resumes.map((r) => payloadFor(r, jobName)),
                failures,
                attempted: result.attempted,
                processed_names: result.processed_names,
                ...(result.skipped_by_age ? { skipped_by_age: result.skipped_by_age } : {}),
                ...(args.age ? { age: args.age } : {}),
                ...(result.skipped_by_activity ? { skipped_by_activity: result.skipped_by_activity } : {}),
                ...(args.activity ? { activity: args.activity } : {}),
                stop_reason: result.stop_reason,
                job_name: jobName,
                ...rankedHistory(),
                continuation: buildResumeContinuation(result.processed_names, args.exclude_names ?? [], jobName, result.stop_reason, args.age, args.activity),
              },
              effect: 'none',
              ...(result.failures.length || result.recovery ? { receipt: {
                step: 'postcheck',
                reason: { code: result.recovery?.code ?? 'RESUME_BATCH_INCOMPLETE', message },
                partialResults: partialResults(),
              } } : {}),
            }
          } catch (error) {
            if (error instanceof CodedOperationError && error.data?.operation_recovery) throw error
            if (checkpoint.resumes?.length) {
              const mapped = mapExecutorError(error)
              throw new CodedOperationError(mapped.code, mapped.message, {
                ...rankedHistory(),
                resumes: checkpoint.resumes.map(r => payloadFor(r, originalJob ?? null)),
                failures: failuresForResult(), attempted: checkpoint.attempted ?? 0,
                processed_names: [...checkpoint.processedNames ?? []], job_name: originalJob,
              })
            }
            return operationRecoveryFailure(error, operationRecoveryFacts({ name: operationName, operationClass: 'readonly', goal: '逐项读取简历并恢复推荐列表', expected: '推荐列表可读且可继续逐项打开详情' },
              { attemptsUsed: 1, ordinaryRetriesUsed: 0, inputStatus: 'not_started', stage: 'prepared', verification: { status: 'inconclusive', evidence: ['批次入口页面尚未通过校验，未开始读取'] } }))
          }
        },
      )
      const run = async (current: OpContext): Promise<OperationResult> => {
        const result = await runSession(current)
        if (result.success || !checkpoint.resumes?.length) return result
        // Connection/login/cancellation can fail before body() starts. The
        // retained batch still contains genuine read results and must reach the
        // original receipt for per-item processing, without claiming full work.
        const facts = operationRecoveryFacts({ name: operationName, operationClass: 'readonly',
          resultKind: 'business_result', goal: '保留本批已读取资料，恢复原列表后继续剩余数量',
          expected: '已读图片保留，未完成数量及当前依赖明确' }, checkpoint.execution ?? {
            attemptsUsed: 1, ordinaryRetriesUsed: 0, stage: 'prepared', inputStatus: 'not_started',
            verification: { status: 'inconclusive', evidence: ['恢复连接尚未完成，保留已读取成果'] } })
        facts.error = { code: result.code, source: 'prepared', summary: result.message.slice(0, 1000) }
        const partial = okResult(result.run_id, `已读取 ${checkpoint.resumes.length} 份；剩余工作尚未完成：${result.message}`, 'none', {
          ...result.data, ...rankedHistory(), operation_recovery: facts,
          resumes: checkpoint.resumes.map(item => payloadFor(item, originalJob ?? null)),
          failures: failuresForResult(), processed_names: [...checkpoint.processedNames ?? []],
          attempted: checkpoint.attempted ?? 0, job_name: originalJob,
          stop_reason: current.signal.aborted || result.code === 'CANCELLED' ? 'cancelled' : 'page_operation_failed',
          cleanup_error: { code: result.code, message: result.message },
          cleanup_warning: `剩余工作需要恢复（${result.code}）：${result.message}`,
        })
        if (current.executionReceipt !== '1.1' || result.data.receipt_version !== '1.1') return partial
        // Failure has already captured any authorized screenshot before the session was closed.
        return { ...partial, data: { ...partial.data, partial_results: partialResults() } }
      }
      if (ctx.recoveryContinuation) ctx.recoveryContinuation.resume = run
      return run(ctx)
    },
  }
}
