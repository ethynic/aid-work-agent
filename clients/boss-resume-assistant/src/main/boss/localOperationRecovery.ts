/** CLI/MCP share this local recovery owner; backend only diagnoses and bills vision. */
import { randomUUID } from 'node:crypto'
import { createBossOverlayInspectOperation } from '../operations/bossOverlayInspect.js'
import { createBossOverlayDismissOperation } from '../operations/bossOverlayDismiss.js'
import { failResult, type BossOperation, type OpContext, type OperationResult } from '../operations/types.js'
import { validateVisualArgs, type VisualInspectArgs, type VisualContext } from './visualRecovery.js'
import { isTransientCdpError } from '../cdp/errors.js'
import { setTimeout as delay } from 'node:timers/promises'

type Dict = Record<string, unknown>
type Policy = 'page_state' | 'readonly' | 'observe_only'
export const LOCAL_RECOVERY_POLICIES: Readonly<Record<string, Policy>> = Object.freeze({
  boss_filter: 'page_state', boss_clear_filter: 'page_state', boss_goto: 'page_state',
  boss_open_chat: 'page_state', boss_select_job: 'page_state', boss_open_detail: 'page_state',
  boss_close_detail: 'page_state', boss_interview_demo: 'page_state',
  boss_filter_options: 'readonly', boss_lookup_candidates: 'readonly', boss_read_chat: 'readonly',
  boss_list_jobs: 'readonly', boss_resume_detail: 'readonly', boss_resume_batch: 'readonly', boss_resume_next: 'readonly',
  // 牛人主动（2026-12，boss-inbound-greeting Phase 2/3）：scan 改页面选择、read 读取返回结果、
  // reply 真实写动作（与 send_to 同款 observe_only：任一步未知即停，绝不重放）
  boss_inbound_scan: 'page_state', boss_inbound_read: 'readonly', boss_inbound_reply: 'observe_only',
  boss_greet: 'observe_only', boss_greet_selected: 'observe_only', boss_greet_detail: 'observe_only',
  boss_accept_resume: 'observe_only', boss_reject_current: 'observe_only', boss_send_to: 'observe_only', boss_send_current: 'observe_only',
})
export interface LocalRecoveryDeps {
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>
  inspect?: BossOperation<VisualInspectArgs>
  dismiss?: BossOperation<{ recovery_ref?: string; text?: string }>
  env?: NodeJS.ProcessEnv
  requestId?: () => string
}
const object = (v: unknown): v is Dict => !!v && typeof v === 'object' && !Array.isArray(v)
const dict = (v: unknown): Dict => object(v) ? v : {}
const CODES = new Set(['UI_CHANGED', 'BUSY', 'EXECUTION_UNKNOWN', 'CHROME_UNAVAILABLE'])
const CONTACT_TOOLS = new Set(['boss_send_current', 'boss_reject_current', 'boss_accept_resume'])
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/
const API_REJECTIONS: Readonly<Record<number, readonly string[]>> = {
  401: ['缺少设备 token', '设备 token 无效或设备已撤销'],
  403: ['设备租户不存在或已停用', '设备用户不存在、已停用或不属于当前租户'],
}
interface Admitted { facts: Dict; context: VisualContext; policy: Policy | 'preserve_result'; target: string }

function admit(name: string, result: OperationResult): Admitted | undefined {
  const policy = LOCAL_RECOVERY_POLICIES[name]
  const f = dict(result.data.operation_recovery), op = dict(f.operation), ex = dict(f.execution), verify = dict(f.verification)
  const expectedClass = policy === 'observe_only' ? 'external_effect' : policy
  const target = result.data.browser_target_ref
  if (!policy || f.schema_version !== 1 || f.operation_class !== expectedClass || op.name !== name
    || typeof target !== 'string' || !UUID.test(target) || f.browser_target_ref !== undefined && f.browser_target_ref !== target) return
  if (!['prepared', 'input', 'postcheck'].includes(String(ex.stage)) || !['not_started', 'attempted', 'unknown'].includes(String(ex.input_status))
    || !Number.isInteger(ex.attempts_used) || Number(ex.attempts_used) < 1 || !Number.isInteger(ex.ordinary_retries_used)
    || Number(ex.ordinary_retries_used) < 0 || Number(ex.ordinary_retries_used) >= Number(ex.attempts_used)
    || !['satisfied', 'not_satisfied', 'inconclusive'].includes(String(verify.status))
    || !Array.isArray(verify.evidence) || verify.evidence.length > 10
    || verify.evidence.some(v => typeof v !== 'string' || !v || v.length > 500)
    || verify.status !== 'inconclusive' && !verify.evidence.length) return
  if (['goal', 'expected'].some(k => typeof op[k] !== 'string' || !op[k] || String(op[k]).length > 1000)
    || op.target_label !== undefined && (typeof op.target_label !== 'string' || !op.target_label || op.target_label.length > 200)) return
  if (policy === 'page_state' && op.result_kind !== 'page_state' || policy === 'observe_only' && op.result_kind !== 'business_result'
    || policy === 'readonly' && !['page_state', 'business_result'].includes(String(op.result_kind))) return
  const retained = policy === 'readonly' && op.result_kind === 'business_result'
  if (retained && !result.success) return
  const code = result.success ? dict(f.error).code : result.code
  if (!CODES.has(String(code)) || result.success && !retained && policy !== 'observe_only') return
  const context: VisualContext = { operation: structuredClone(op), execution: structuredClone(ex), verification: structuredClone(verify) }
  if (object(f.error)) context.error = structuredClone(f.error)
  if (retained) dict(context.operation).result_kind = 'page_state'
  // Apply the same API context validation used by the actual observation primitive before any paid request.
  if (validateVisualArgs({ request_id: '00000000-0000-4000-8000-000000000000',
    visual_context: { ...context, purpose: 'diagnose', available_actions: ['dismiss_click'] } })) return
  return { facts: f, context, policy: retained ? 'preserve_result' : policy, target }
}

/** Domain executors already own their one ordinary retry. This wrapper never adds another. */
export function withLocalRecovery<Args>(operation: BossOperation<Args>, deps: LocalRecoveryDeps = {}): BossOperation<Args> {
  if (!LOCAL_RECOVERY_POLICIES[operation.name]) return operation
  return { name: operation.name, async execute(args, ctx) {
    // A follow-up must never fall back to generic chat recovery or replay an exchange.
    if (dict(args).followup && ['boss_read_chat','boss_send_to'].includes(operation.name)) return operation.execute(args,ctx)
    const continuation: NonNullable<OpContext['recoveryContinuation']> = {}
    const executionCtx = { ...ctx, recoveryContinuation: continuation, windowCaptureBudget: ctx.windowCaptureBudget ?? { repositionsUsed: 0 } }
    let original: OperationResult
    try { original = await operation.execute(args, executionCtx) }
    catch { original = failResult(randomUUID(), 'INTERNAL_ERROR', '操作未取得结构化结果，执行结果未知', 'unknown') }
    const initialResult = original
    const deterministicSteps: Dict[] = []
    // The domain continuation retains its Reader checkpoint and payloads. It
    // reconnects within this invocation; never re-enter operation.execute or vision.
    let reconnects = 0
    let nativeReconnects = 0
    let lastCompleted = -1
    const deterministic = LOCAL_RECOVERY_POLICIES[operation.name] !== 'observe_only'
    const transientResult = () => original.code === 'CHROME_UNAVAILABLE'
      || isTransientCdpError(new Error(original.message))
      || isTransientCdpError(new Error(String(dict(dict(original.data.operation_recovery).error).summary ?? '')))
    const nativeFailure = () => original.effect === 'none'
      && ['render_widget_hidden', 'render_widget_unavailable', 'foreground_unavailable', 'target_activation_failed'].includes(String(dict(original.data.operation_recovery).native_input_failure))
    const completedReads = () => Array.isArray(original.data.resumes) ? original.data.resumes.length : 0
    while (deterministic && continuation.resume
      && (transientResult() || nativeFailure() && (nativeReconnects < 2 || completedReads() > lastCompleted)) && !ctx.signal.aborted) {
      const completed = Array.isArray(original.data.resumes) ? original.data.resumes.length : 0
      if (completed > lastCompleted) { reconnects = 0; nativeReconnects = 0; lastCompleted = completed }
      const native = nativeFailure()
      if (native) nativeReconnects++
      const ms = [1000, 2000, 5000, 10000][Math.min(reconnects++, 3)]!
      ctx.progress({ stage: 'recover', current: completed, message: `${native ? '浏览器原生窗口暂不可用' : '浏览器连接暂时中断'}，正在自动恢复并保留已读取的 ${completed} 份资料（${ms / 1000}秒后重连）` })
      deterministicSteps.push({ branch: native ? 'native_window' : 'transport', code: original.code,
        ...(native ? { native_input_failure: dict(original.data.operation_recovery).native_input_failure } : {}), completed, backoff_ms: ms })
      if (deterministicSteps.length > 10) deterministicSteps.shift()
      try {
        await (deps.sleep ? deps.sleep(ms, ctx.signal) : delay(ms, undefined, { signal: ctx.signal }))
        if (ctx.signal.aborted) break
        const target = typeof original.data.browser_target_ref === 'string' ? original.data.browser_target_ref : ctx.browserTargetRef
        original = await continuation.resume({ ...executionCtx, recoverBrowserTarget: true,
          ...(target ? { browserTargetRef: target } : {}) })
      } catch (error) {
        if (ctx.signal.aborted) break
        throw error
      }
    }
    const receipts: unknown[] = [], observations: Dict[] = [], steps: Dict[] = []
    const seen = new Set<string>()
    let policy: string = LOCAL_RECOVERY_POLICIES[operation.name]!
    const finish = (result: OperationResult, state: string, extra: Dict = {}): OperationResult => {
      // Old servers only accept schema 1 for server-owned recovery. Version 2 also blocks their legacy fallback.
      const data = { ...result.data, operation_recovery: { ...dict(result.data.operation_recovery), schema_version: 2, owner: 'cli' } }
      if (object(result.data.page_operation)) Object.assign(data, { page_operation: { ...result.data.page_operation, schema_version: 2, owner: 'cli' } })
      return { ...result, data: { ...data, visual_recovery: { schema_version: 1, owner: 'cli', state, receipts, observations, steps: [...deterministicSteps, ...steps].slice(-10),
        original_run_id: initialResult.run_id, original_code: initialResult.code, original_effect: initialResult.effect,
        original_execution: dict(initialResult.data.operation_recovery).execution, policy, ...extra } } }
    }
    if (ctx.signal.aborted || original.code === 'CANCELLED') return finish(original, 'cancelled')
    const admitted = admit(operation.name, original)
    if (!admitted || ctx.browserTargetRef && ctx.browserTargetRef !== admitted.target) return finish(original, original.success ? 'not_needed' : 'not_eligible')
    policy = admitted.policy
    const env = deps.env ?? process.env
    if (!env.AIDWORK_RUNTIME_SERVER?.trim() || !env.AIDWORK_RUNTIME_DEVICE_TOKEN?.trim()) return finish(original, 'not_configured',
      { message: '缺少Runtime配对上下文，请通过已配对的Runtime启动BOSS工具，并确认Runtime与BOSS插件版本匹配；保留原操作结果' })
    const inspect = deps.inspect ?? createBossOverlayInspectOperation()
    const dismiss = deps.dismiss ?? createBossOverlayDismissOperation()
    const boundCtx: OpContext = { ...executionCtx, browserTargetRef: admitted.target }
    let context = admitted.context, mode: 'page' | 'window' = 'page'
    const abort = () => { if (ctx.signal.aborted) throw new Error('cancelled') }
    const assess = (r: OperationResult) => {
      const data = r.data, visual = dict(data.visual)
      return { data, visual, diagnosis: visual.http_status === 200 && visual.state === 'completed' && object(visual.diagnosis) ? visual.diagnosis : undefined, result: r }
    }
    const observe = async (branch: string, visualContext: VisualContext, observationMode: 'page' | 'window') => {
      abort()
      const id = (deps.requestId ?? randomUUID)()
      const repositionsBefore = executionCtx.windowCaptureBudget.repositionsUsed
      let a = assess(await inspect.execute({ request_id: id, visual_context: visualContext, observation_mode: observationMode }, boundCtx))
      const receipt = () => { if (a.visual.receipt && !seen.has(id)) { receipts.push(a.visual.receipt); seen.add(id) } }
      receipt()
      for (let i = 0; i < 2 && (['pending', 'unknown'].includes(String(a.visual.state)) || a.visual.http_status === 202); i++) {
        abort()
        a = assess(await inspect.execute({ request_id: id, retrieve_only: true }, boundCtx))
        receipt()
      }
      abort()
      const observation: Dict = { branch, mode: observationMode, ...Object.fromEntries(['request_id', 'http_status', 'state', 'diagnosis', 'diagnosis_error', 'action_error'].map(k => [k, a.visual[k]])) }
      observation.operation_code = a.result.code
      observation.model_called = a.visual.receipt ? true : null
      observation.failure_stage = a.result.success ? undefined : observationMode === 'page' ? 'page_capture_or_diagnosis' : 'window_capture_or_diagnosis'
      const failure = dict(a.result.data.visual_failure)
      if (['window_activate', 'window_capture', 'window_read', 'window_identity'].includes(String(failure.stage))) {
        observation.failure_stage = failure.stage
        if (['INTERNAL_ERROR', 'UI_CHANGED', 'CHROME_UNAVAILABLE', 'EXECUTION_UNKNOWN', 'CANCELLED'].includes(String(failure.original_code))) observation.original_code = failure.original_code
        if (['ENOENT', 'EACCES', 'EBUSY', 'ETIMEDOUT'].includes(String(failure.machine_code))) observation.machine_code = failure.machine_code
        if (['window_outside_screen', 'window_identity_changed', 'window_reposition_failed', 'window_geometry_unavailable', 'window_capture_failed', 'window_capture_cancelled'].includes(String(failure.reason))) {
          observation.reason = failure.reason
          const g = dict(failure.geometry)
          if (['window', 'screen', 'work'].every(k => Array.isArray(g[k]) && (g[k] as unknown[]).length === 4 && (g[k] as unknown[]).every(Number.isSafeInteger))
            && Number.isInteger(g.dpi) && Number(g.dpi) > 0 && Number(g.dpi) <= 960) observation.geometry = { window: g.window, screen: g.screen, work: g.work, dpi: g.dpi }
        }
      }
      const status = a.visual.http_status, error = dict(a.visual.detail).error
      if (status === 401 || status === 403) {
        // Only known public refusals enter tool results; never forward arbitrary detail/debug.
        observation.api_error = typeof error === 'string' && API_REJECTIONS[status]!.includes(error)
          ? error : `视觉恢复接口拒绝访问（HTTP ${status}）`
      }
      const image = dict(a.data.observation)
      const captureCompleted = observationMode === 'window' && a.result.success && a.result.code === 'OK'
        && a.data.browser_target_ref === admitted.target && image.mode === 'window' && image.space === 'window_image_px'
        && [image.width, image.height].every(value => Number.isSafeInteger(value) && Number(value) > 0)
        && a.data.recovery_action_error == null
      const repositionsAfter = executionCtx.windowCaptureBudget.repositionsUsed
      if (observationMode === 'window') Object.assign(observation, {
        repositions_before: repositionsBefore, repositions_after: repositionsAfter, capture_completed: captureCompleted,
      })
      observations.push(observation)
      // A spent budget alone proves only an attempt, including uncertain/failed native moves.
      return { ...a, repositionedWindowReady: repositionsBefore === 0 && repositionsAfter === 1 && captureCompleted
        && a.visual.request_id === id && a.visual.diagnosis_error == null && a.visual.action_error == null }
    }
    const resume = async (): Promise<OperationResult> => {
      abort()
      if (policy === 'preserve_result' && !continuation.resume) return finish(original, 'page_restored_result_preserved', { page_restored: true })
      const op = dict(context.operation)
      if (policy === 'readonly' && operation.name === 'boss_read_chat' && !op.target_label) return finish(original, 'page_restored_target_unbound', { page_restored: true })
      const recordedContact = admitted.facts.recovery_contact_ref, expectedContact = boundCtx.expectedContactRef
      const domainAccept = operation.name === 'boss_accept_resume' && !!continuation.resume
      const contact = recordedContact === undefined ? expectedContact : recordedContact
      const contactBound = typeof contact === 'string' && /^[a-f0-9]{64}$/.test(contact)
        && (recordedContact === undefined || expectedContact === undefined || recordedContact === expectedContact)
      if (policy === 'observe_only' && CONTACT_TOOLS.has(operation.name) && operation.name !== 'boss_accept_resume' && !contactBound) {
        return finish(original, 'page_restored_target_unbound', { page_restored: true })
      }
      if (!domainAccept && recordedContact !== undefined && expectedContact !== undefined && recordedContact !== expectedContact) {
        return finish(original, 'page_restored_target_unbound', { page_restored: true })
      }
      if (policy === 'observe_only' && !continuation.resume) {
        const business = dict(admitted.facts.business_effect)
        const safe = business.status === 'not_started' && business.completed_count === 0 && original.effect === 'none'
          && original.code !== 'EXECUTION_UNKNOWN' && (!CONTACT_TOOLS.has(operation.name) || contactBound)
        if (!safe) return finish(original, business.status === 'confirmed' ? 'page_restored_business_preserved' : 'page_restored_business_unconfirmed', { page_restored: true })
      }
      const resumeArgs = operation.name === 'boss_read_chat' && !dict(args).contact && op.target_label
        ? { ...args, contact: op.target_label } : { ...args }
      const previous = dict(admitted.facts.execution), verification = dict(admitted.facts.verification)
      const resumeContact = domainAccept ? expectedContact ?? recordedContact : contact
      const resumeCtx: OpContext = { ...boundCtx, ...(typeof resumeContact === 'string' ? { expectedContactRef: resumeContact } : {}),
        previousPageExecution: { attemptsUsed: Number(previous.attempts_used), ordinaryRetriesUsed: Number(previous.ordinary_retries_used),
          inputStatus: previous.input_status as 'not_started' | 'attempted' | 'unknown', stage: previous.stage as 'prepared' | 'input' | 'postcheck',
          verification: { status: verification.status === 'satisfied' ? 'met' : verification.status === 'not_satisfied' ? 'unmet' : 'inconclusive',
            evidence: verification.evidence as string[] } } }
      // Raw operation only: do not enter another recovery cycle after the original goal is resumed.
      let result: OperationResult
      try {
        const resume = continuation.resume
        continuation.resume = undefined // A continuation belongs to this invocation and is consumed once.
        result = resume ? await resume(resumeCtx) : await operation.execute(resumeArgs, resumeCtx)
      }
      catch {
        // The resumed call may have crossed its commit boundary. Never resurrect the earlier not_started proof.
        const facts = { ...admitted.facts, execution: { ...previous, stage: 'input', input_status: 'unknown' },
          verification: { status: 'inconclusive', evidence: ['恢复后原操作未取得结构化结果，不能确认最终业务状态'] },
          ...(policy === 'observe_only' ? { business_effect: { ...dict(admitted.facts.business_effect), status: 'unknown' } } : {}) }
        result = failResult(randomUUID(), 'EXECUTION_UNKNOWN', '恢复后原操作未取得结构化结果，执行状态未知',
          policy === 'observe_only' ? 'unknown' : 'none', { ...original.data, browser_target_ref: admitted.target, operation_recovery: facts })
      }
      if (!result.success && !object(result.data.operation_recovery)) {
        // A fresh connection/target guard can fail before the domain continuation starts. Its
        // zero-input result says nothing about the earlier business submission or retained reads.
        const unknown = policy === 'observe_only' && dict(admitted.facts.business_effect).status === 'unknown'
        result = { ...result, code: unknown ? 'EXECUTION_UNKNOWN' : result.code, effect: original.effect,
          retryable: policy === 'observe_only' && (unknown || original.effect !== 'none') ? false : result.retryable,
          data: { ...original.data, ...result.data, browser_target_ref: admitted.target,
            operation_recovery: { ...admitted.facts,
              verification: { status: 'inconclusive', evidence: ['恢复后原领域核验未开始；保留先前业务状态与已取得成果'] },
              error: { code: result.code, source: 'prepared', summary: result.message.slice(0, 1000) } } } }
      }
      const facts = dict(result.data.operation_recovery)
      const incomplete = result.data.cleanup_error || result.data.recovery || facts.error && dict(facts.verification).status !== 'satisfied'
      const partial = result.effect === 'partial' || ['failures', 'missing_names', 'ambiguous_names', 'unavailable_names'].some(
        key => Array.isArray(result.data[key]) && (result.data[key] as unknown[]).length > 0)
      return finish(result, !result.success || incomplete ? 'original_goal_unconfirmed' : partial ? 'recovered_with_partial_result' : 'recovered', { page_restored: true, resumed: true,
        resume_execution: dict(result.data.operation_recovery).execution })
    }
    const appendEvidence = (evidence: string) => { context = { ...context, verification: {
      ...dict(context.verification), evidence: [...dict(context.verification).evidence as string[], evidence].slice(-10) } } }
    let lastState = 'diagnosis_unavailable'
    const filterDraft = policy === 'page_state' && ['boss_filter', 'boss_clear_filter'].includes(operation.name)
      && Array.isArray(dict(context.verification).evidence) && (dict(context.verification).evidence as unknown[]).includes('filter_phase=draft_edited')
    const filterPhases = (dict(context.verification).evidence as string[]).filter(value => value.startsWith('filter_phase='))
    const filterNotStarted = policy === 'page_state' && ['boss_filter', 'boss_clear_filter'].includes(operation.name)
      && original.code === 'UI_CHANGED' && original.effect === 'none'
      && dict(context.execution).stage === 'input' && dict(context.execution).input_status === 'not_started'
      && filterPhases.length === 1 && filterPhases[0] === 'filter_phase=not_started'
    const normalFilterControls = new Set(['关闭筛选面板', '收起筛选面板', '取消筛选面板', '筛选面板关闭按钮', '关闭筛选条件面板', '筛选面板右上角关闭按钮'])
    try {
      for (let index = 0; index < 3; index++) {
        const diagnoseContext = { ...context, purpose: 'diagnose', available_actions: ['dismiss_click'] }
        let a = await observe(`step${index}.diagnose`, diagnoseContext, mode)
        if (filterDraft && mode === 'page' && a.diagnosis?.obstruction === 'absent' && a.diagnosis.goal_state === 'satisfied') return await resume()
        if (filterDraft && mode === 'page' && a.diagnosis?.obstruction === 'present'
          && normalFilterControls.has(String(dict(a.diagnosis.proposed_action).target_label))) return await resume()
        if ((policy === 'readonly' || policy === 'preserve_result') && (dict(context.execution).input_status === 'not_started' || nativeFailure())
          && a.diagnosis?.obstruction === 'absent' && a.diagnosis.goal_state === 'satisfied') return await resume()
        if (policy === 'observe_only' && a.diagnosis?.obstruction === 'absent' && (mode === 'window' || dict(context.execution).stage !== 'input')) return await resume()
        const captureFailed = !Object.keys(a.visual).length && ['CHROME_UNAVAILABLE', 'UI_CHANGED', 'INTERNAL_ERROR'].includes(a.result.code)
        const unexplained = a.diagnosis && (a.diagnosis.obstruction === 'unknown'
          || dict(context.execution).stage === 'input' && a.diagnosis.obstruction === 'absent'
          || a.diagnosis.goal_state !== 'satisfied' && !a.data.recovery_ref)
        if (mode === 'page' && (captureFailed || unexplained)) { mode = 'window'; a = await observe(`step${index}.diagnose.window`, diagnoseContext, mode) }
        if (!a.diagnosis) return finish(original, 'diagnosis_unavailable')
        if (filterDraft && a.diagnosis.obstruction === 'present'
          && normalFilterControls.has(String(dict(a.diagnosis.proposed_action).target_label))) return await resume()
        if (filterNotStarted && continuation.resume && a.repositionedWindowReady
          && a.diagnosis.obstruction === 'absent' && a.diagnosis.goal_state === 'inconclusive' && a.diagnosis.proposed_action == null) {
          // Window readiness permits execution; only the fresh domain postcheck can confirm the business goal.
          steps.push({ branch: 'window_reposition_resume', mode: 'window', input_status: 'not_started' })
          return await resume()
        }
        if (a.diagnosis.obstruction === 'absent' && (policy === 'observe_only' || a.diagnosis.goal_state === 'satisfied')) return await resume()
        const action = dict(a.diagnosis.proposed_action)
        if (typeof a.data.recovery_ref !== 'string' || action.kind !== 'dismiss' || a.diagnosis.obstruction !== 'present') return finish(original, 'no_supported_action')
        abort()
        const closed = await dismiss.execute({ recovery_ref: a.data.recovery_ref }, boundCtx)
        const reason = closed.data.recovery_action_error
        const unknown = closed.code === 'EXECUTION_UNKNOWN' || reason === 'ALREADY_CONSUMED'
        const step: Dict = { index, mode, action_kind: action.kind, input_status: closed.success ? 'attempted' : unknown ? 'unknown' : 'not_started' }
        steps.push(step)
        abort()
        if (!closed.success && !unknown) {
          step.action_error = reason
          if (reason === 'STALE_OBSERVATION') { lastState = 'observation_changed'; appendEvidence('恢复观察已失效，守卫零输入拒绝；重新采图定位'); continue }
          return finish(original, 'dismiss_unconfirmed')
        }
        const post: VisualContext = { purpose: 'verify', available_actions: [], operation: { name: 'boss_overlay_dismiss', result_kind: 'page_state',
          goal: '核验刚才建议关闭的阻挡界面是否消失', expected: '刚才的阻挡界面及遮罩已消失，露出被遮挡的页面；原操作尚未重新执行' },
        execution: { stage: 'postcheck', input_status: step.input_status, attempts_used: 1, ordinary_retries_used: 0 },
        verification: { status: 'inconclusive', evidence: [closed.success ? '关闭输入正常返回，等待只读核验；原操作尚未重做' : '关闭输入响应未知；只读核验，不重放关闭输入；原操作尚未重做'] } }
        let after = await observe(`step${index}.postcheck`, post, mode)
        const postCaptureFailed = !Object.keys(after.visual).length && ['CHROME_UNAVAILABLE', 'UI_CHANGED', 'INTERNAL_ERROR'].includes(after.result.code)
        if (mode === 'page' && (postCaptureFailed || after.diagnosis?.obstruction === 'unknown')) { mode = 'window'; after = await observe(`step${index}.postcheck.window`, post, mode) }
        step.post_obstruction = after.diagnosis?.obstruction ?? 'unknown'
        step.post_goal_state = after.diagnosis?.goal_state ?? 'inconclusive'
        if (!after.diagnosis || after.diagnosis.obstruction === 'unknown') return finish(original, 'postcheck_inconclusive')
        if (after.diagnosis.obstruction === 'present') {
          lastState = 'obstruction_remains'
          appendEvidence(`恢复步骤${index + 1}动作${String(step.action_kind)}；fresh后态仍有遮挡，选择适合当前状态的动作，不重放旧引用`)
          continue
        }
        if (after.diagnosis.goal_state === 'inconclusive') return finish(original, 'postcheck_inconclusive')
        if (after.diagnosis.obstruction !== 'absent' || after.diagnosis.goal_state !== 'satisfied') return finish(original, 'postcheck_not_satisfied')
        return await resume()
      }
      return finish(original, 'recovery_limit_reached', { last_state: lastState, max_steps: 3 })
    } catch {
      // Recovery errors must never replace completed reads or confirmed/unknown external outcomes.
      return finish(original, ctx.signal.aborted ? 'cancelled' : 'recovery_error')
    }
  } }
}
