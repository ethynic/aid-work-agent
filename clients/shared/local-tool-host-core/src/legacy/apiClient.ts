/**
 * 云端 Runtime API 客户端（M0.3 契约，前缀 /api/local-tools）。
 *
 * - 网络错误抛 NetworkError（可重试）；HTTP 非 2xx 抛 ApiError（带 status）。
 * - 401 抛 DeviceRevokedError（设备 token 无效/已撤销，主循环停止）。
 * - 日志绝不输出 token / claim_token。
 */

import type { SignedPluginManifest } from '../plugins/package.js'
import { SCREEN_SESSION_PATH, SCREEN_SIGNAL_PATH } from '../screen/protocol.js'

export class NetworkError extends Error {
  constructor(message: string, readonly failureKind: 'dns' | 'tls' | 'network' = 'network') {
    super(message)
    this.name = 'NetworkError'
  }
}

export class ApiError extends Error {
  readonly status: number
  readonly serverMessage?: string
  readonly code?: string
  constructor(status: number, message: string, serverMessage?: string, code?: string, readonly retryAfterMs?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.serverMessage = serverMessage
    this.code = code
  }
}

export class DeviceRevokedError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'DeviceRevokedError'
  }
}

/** 主循环主动中止（shutdown），非网络错误，不重试 */
export class AbortLoopError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'AbortLoopError'
  }
}

/** Only transport failures may be retried with the original invocation identity. */
export function isRetryableTransportError(error: unknown): boolean {
  if (error instanceof NetworkError) return true
  if (!(error instanceof ApiError)) return false
  if (error.code && new Set(['DEVICE_REVOKED', 'CLAIM_MISMATCH', 'LEASE_EXPIRED', 'REQUEST_ID_MISMATCH', 'PERMIT_BINDING_INVALID', 'INVOCATION_NOT_FOUND', 'INVOCATION_NOT_CLAIMED']).has(error.code)) return false
  return [408, 429, 500, 502, 503, 504].includes(error.status)
}

/** Retry-After is either seconds or an HTTP date; invalid values do not change backoff. */
function retryAfterMs(response: Response): number | undefined {
  const value = response.headers.get('retry-after')?.trim()
  if (!value) return undefined
  if (/^\d+(?:\.\d+)?$/.test(value)) {
    const milliseconds = Number(value) * 1000
    return Number.isFinite(milliseconds) ? milliseconds : undefined
  }
  const date = Date.parse(value)
  return Number.isFinite(date) ? Math.max(0, date - Date.now()) : undefined
}

export interface PairResponse {
  device_id: string
  device_token: string
  replacement_pending?: boolean
}

export interface CleanPairRequest {
  code?: string; pairing_protocol: 3; registration_id: string; registration_token: string
  name: string; platform: string; runtime_version: string; capabilities: Record<string, unknown>
  machine_fingerprint: string; previous_device_token?: string
}

export interface HeartbeatResponse {
  selected: boolean
  server_time?: string
  /** 契约 2.20 支持协商：服务端实现 parallel_only 领取时返回 true；旧服务端缺省 → 视为不支持 */
  parallel_claim?: boolean
  missing_plugin_manifests?: string[]
  /** 契约 2.25：服务端支持画面时回带；缺省 = 旧服务端或查询失败（设计 4.4 按缺失处理） */
  screen_stream?: { version: number }
  /** 契约 2.25：画面会话通知（pending/streaming/ended）；可能缺失，解析与校验在 screen/protocol */
  screen_session?: { id: string; state: string }
}

export interface ClaimedInvocation {
  invocation_id: string
  tool_name: string
  arguments: Record<string, unknown>
  claim_token: string
  lease_expires_at?: string
  provider?: string
  /** 执行回执标准 1.1（2026-11-18）：服务端在标准结果通道按宿主能力附加；缺省=未协商走既有回执 */
  receipt_version?: string
}

export interface ProgressAck {
  seq: number
  cancel: boolean
}

export interface InvocationResultPayload {
  claim_token: string
  success: boolean
  code?: string
  message?: string
  effect?: string
  data?: Record<string, unknown>
  retryable?: boolean
}

export interface WriteAuthorizePayload {
  claim_token: string
  request_id: string
  target_version?: string
  payload_hash?: string
}

export interface WriteAuthorizeResponse {
  permit_id: string
  permit_token: string
  deadline_at: string
}

/** v2 operation-result 回传 payload（服务端 effect/phase 优先于 success/code 解释，R10） */
export interface OperationResultPayload {
  claim_token: string
  request_id: string
  effect: string
  phase?: string
  safe_to_retry?: boolean
  evidence_ref?: string
  permit_id?: string
  permit_token?: string
  success?: boolean
  code?: string
  message?: string
  data?: Record<string, unknown>
  /** 与 safe_to_retry 同值的兼容字段（服务端 OperationResultRequest 未定义，extra 默认忽略） */
  retryable?: boolean
}

export interface OperationResultAck {
  state: string
  effect: string
  run_state?: string | null
  late?: boolean
}

const JSON_HEADERS = { 'Content-Type': 'application/json' }

/** 端侧会话任务设备协议类型（C2，设计 §9） */
export interface SessionTaskControl {
  status: string
  control_epoch: number
  server_control_seq: number
  completion_reason: string | null
  blocked_reason: string | null
}

export interface SessionTaskClaim {
  input_version_base?: number
  fresh_baseline?: boolean
  assignment_id: string
  task_id: string
  spec: Record<string, unknown>
  spec_revision: number
  fence: number
  control_epoch: number
  server_control_seq: number
  lease_seconds: number
  conversation_binding_id: string
  binding_version: number
  account_identity_version: number
}

export interface SessionTaskControlAck {
  lease_seconds: number
  control: SessionTaskControl
}

export interface SessionTaskDecision {
  decision_id: string
  status: string
  decision_kind: string
  batch_id: string
  input_version: number
  /** C3：冻结的模型动作（reply/wait/handoff/done；null=未冻结） */
  action: string | null
}

/** prepare-send 响应（C3 §9）：invocation_id 为 null 表示决策已不可发送 */
export interface SessionTaskPrepareSendResult {
  invocation_id: string | null
  decision_status: string | null
  run_id: string | null
}

export interface WeixinHostReply {
  status: number
  body: Record<string, unknown>
}

/** 定向 claim 响应（C3 §9）：invocation 为 null 时 state 携带当前状态 */
export interface SessionTaskTargetedClaim {
  invocation: ClaimedInvocation | null
  state: string
}

export class ApiClient {
  private readonly baseUrl: string
  private readonly token: string | null

  constructor(baseUrl: string, token?: string) {
    this.baseUrl = baseUrl.replace(/\/+$/, '')
    this.token = token ?? null
  }

  private async post(path: string, body: unknown, opts: { auth?: boolean; timeoutMs?: number; signal?: AbortSignal } = {}): Promise<unknown> {
    const headers: Record<string, string> = { ...JSON_HEADERS }
    if (opts.auth !== false) {
      if (!this.token) throw new Error('缺少设备 token')
      headers['Authorization'] = `Bearer ${this.token}`
    }
    const timeoutSignal = AbortSignal.timeout(opts.timeoutMs ?? 15_000)
    const signal = opts.signal ? AbortSignal.any([timeoutSignal, opts.signal]) : timeoutSignal
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method: 'POST',
        redirect: 'error',
        headers,
        body: JSON.stringify(body ?? {}),
        signal,
      })
    } catch (err) {
      if (opts.signal?.aborted) throw new AbortLoopError('请求被中止（Runtime 关闭）')
      const detail = err instanceof Error ? err.message : String(err)
      const cause = (err as { cause?: { code?: unknown } } | null)?.cause?.code
      const kind = ['ENOTFOUND', 'EAI_AGAIN'].includes(String(cause)) ? 'dns'
        : /CERT|TLS|SSL/.test(String(cause)) || ['UNABLE_TO_VERIFY_LEAF_SIGNATURE', 'UNABLE_TO_GET_ISSUER_CERT', 'UNABLE_TO_GET_ISSUER_CERT_LOCALLY', 'DEPTH_ZERO_SELF_SIGNED_CERT', 'SELF_SIGNED_CERT_IN_CHAIN'].includes(String(cause)) ? 'tls' : 'network'
      throw new NetworkError(`网络请求失败: ${detail}`, kind)
    }
    let responseText: string
    try {
      responseText = await response.text()
    } catch (err) {
      if (opts.signal?.aborted) throw new AbortLoopError('请求被中止（Runtime 关闭）')
      const detail = err instanceof Error ? err.message : String(err)
      throw new NetworkError(`响应正文读取失败: ${detail}`)
    }
    let parsed: Record<string, unknown> = {}
    try {
      parsed = JSON.parse(responseText) as Record<string, unknown>
    } catch {
      // 非 JSON 响应按无 body 处理
    }
    if (response.status === 401 && opts.auth !== false) {
      throw new DeviceRevokedError('设备 token 无效或已撤销，请重新 pair')
    }
    if (!response.ok) {
      const errorBody = parsed && typeof parsed['detail'] === 'object' && parsed['detail'] !== null
        ? parsed['detail'] as Record<string, unknown>
        : parsed
      const detail = typeof parsed['detail'] === 'string'
        ? parsed['detail']
        : typeof errorBody['error'] === 'string' ? errorBody['error'] : ''
      const code = typeof errorBody['code'] === 'string' ? errorBody['code'] : undefined
      throw new ApiError(response.status, `云端返回 HTTP ${response.status}${detail ? `: ${detail}` : ''}`, detail || undefined, code, retryAfterMs(response))
    }
    return parsed
  }

  async weixinSummarize(grant: string, body: unknown, signal: AbortSignal): Promise<WeixinHostReply> {
    const base = new URL(this.baseUrl)
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(base.hostname)
    if (base.username || base.password || (base.protocol !== 'https:' && !(loopback && base.protocol === 'http:'))) {
      return { status: 502, body: {} }
    }
    return this.weixinServiceRequest(new URL('/api/local-tools/runtime/weixin-summary', base),
      grant, body, 'summary', 65_000, signal)
  }

  async weixinFriendLocate(body: unknown, signal: AbortSignal): Promise<WeixinHostReply> {
    if (!this.token) return { status: 401, body: {} }
    return this.weixinServiceRequest(new URL(this.baseUrl + '/api/local-tools/runtime/weixin/visual-locate'),
      this.token, body, 'content', 180_000, signal)
  }

  private async weixinServiceRequest(url: URL, token: string, body: unknown, field: 'summary' | 'content',
                                    timeoutMs: number, signal: AbortSignal): Promise<WeixinHostReply> {
    const response = await fetch(url, {
      method: 'POST', redirect: 'error',
      headers: { ...JSON_HEADERS, Authorization: `Bearer ${token}` },
      body: JSON.stringify(body), signal: AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]),
    })
    const reader = response.body?.getReader()
    if (!reader) return { status: response.ok ? 502 : response.status, body: {} }
    // Never forward an upstream validation error that can echo the submitted screenshot or chat text.
    if (!response.ok && !(field === 'summary' && response.status === 403)) {
      await reader.cancel()
      return { status: response.status, body: {} }
    }
    const chunks: Uint8Array[] = []
    let size = 0
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.length
      if (size > 64 * 1024) {
        await reader.cancel()
        return { status: 502, body: {} }
      }
      chunks.push(value)
    }
    const data = JSON.parse(Buffer.concat(chunks).toString('utf8')) as Record<string, unknown> | null
    if (!response.ok) {
      return { status: response.status, body: data?.code === 'NO_CREDIT' ? { code: 'NO_CREDIT' } : {} }
    }
    return typeof data?.[field] === 'string'
      ? { status: 200, body: { [field]: data[field] } }
      : { status: 502, body: {} }
  }

  /** GET 请求（决策状态查询等；错误分类与 post 一致） */
  private async get(path: string, opts: { signal?: AbortSignal } = {}): Promise<unknown> {
    const headers: Record<string, string> = { ...JSON_HEADERS }
    if (!this.token) throw new Error('缺少设备 token')
    headers['Authorization'] = `Bearer ${this.token}`
    const timeoutSignal = AbortSignal.timeout(15_000)
    const signal = opts.signal ? AbortSignal.any([timeoutSignal, opts.signal]) : timeoutSignal
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}${path}`, { method: 'GET', headers, signal })
    } catch (err) {
      if (opts.signal?.aborted) throw new AbortLoopError('请求被中止（Runtime 关闭）')
      const detail = err instanceof Error ? err.message : String(err)
      throw new NetworkError(`网络请求失败: ${detail}`)
    }
    let parsed: Record<string, unknown> = {}
    try {
      parsed = (await response.json()) as Record<string, unknown>
    } catch {
      // 非 JSON 响应按无 body 处理
    }
    if (response.status === 401) throw new DeviceRevokedError('设备 token 无效或已撤销，请重新 pair')
    if (!response.ok) throw new ApiError(response.status, `云端返回 HTTP ${response.status}`)
    return parsed
  }

  /** 配对码换设备 token（无 token 调用） */
  async pair(req: {
    code: string
    name?: string
    platform: string
    runtime_version: string
    capabilities: Record<string, unknown>
    machine_fingerprint: string
    pairing_protocol?: 2
  }): Promise<PairResponse> {
    const res = (await this.post('/api/local-tools/runtime/pair', req, { auth: false })) as Record<string, unknown>
    const deviceId = res['device_id']
    const deviceToken = res['device_token']
    if (res.success === false || typeof deviceId !== 'string' || !deviceId || typeof deviceToken !== 'string' || !deviceToken) {
      throw new ApiError(500, '配对响应缺少 device_id/device_token')
    }
    if (res.replacement_pending !== undefined && typeof res.replacement_pending !== 'boolean') throw new ApiError(502, '设备替换响应不兼容')
    return { device_id: deviceId, device_token: deviceToken, ...(res.replacement_pending === undefined ? {} : { replacement_pending: res.replacement_pending as boolean }) }
  }

  async completeReplacement(): Promise<void> {
    const res = await this.post('/api/local-tools/runtime/replacement/complete', {}) as Record<string, unknown>
    if (res.success !== true || res.replacement_completed !== true) throw new ApiError(502, '旧设备注销尚未确认')
  }

  /** Protocol 3 is explicit: never consume a code through an older server. */
  async pairClean(req: CleanPairRequest): Promise<PairResponse> {
    const res = await this.post('/api/local-tools/runtime/pair', req, { auth: false }) as Record<string, unknown>
    if (res.success !== true || res.pairing_protocol !== 3 || res.registration_completed !== true
      || typeof res.device_id !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(res.device_id)
      || res.device_token !== req.registration_token) throw new ApiError(502, '服务器未完成新版连接注册，请升级配套服务端', undefined, 'PAIRING_PROTOCOL_UNSUPPORTED')
    return { device_id: res.device_id, device_token: req.registration_token }
  }

  async activateDevice(): Promise<void> {
    const res = await this.post('/api/local-tools/runtime/activate', {}) as Record<string, unknown>
    if (res.success !== true || res.selected !== true) throw new ApiError(502, '设备选定尚未确认')
  }

  async heartbeat(req: { runtime_version: string; capabilities: Record<string, unknown>; manifest_digest: string;
    plugin_manifests?: Record<string, SignedPluginManifest> }, signal?: AbortSignal): Promise<HeartbeatResponse> {
    const res = (await this.post('/api/local-tools/runtime/heartbeat', req, { signal })) as Record<string, unknown>
    const missing = res['missing_plugin_manifests']
    // 画面字段只做对象形态透传（契约 2.25），深层校验在 screen/protocol；旧服务端/查询失败缺省
    const screenStream = res['screen_stream']
    const screenSession = res['screen_session']
    return {
      selected: Boolean(res['selected']),
      server_time: res['server_time'] as string | undefined,
      parallel_claim: res['parallel_claim'] === true,
      ...(Array.isArray(missing) ? { missing_plugin_manifests: missing.filter((key): key is string => typeof key === 'string') } : {}),
      ...(screenStream !== null && typeof screenStream === 'object' && !Array.isArray(screenStream) ? { screen_stream: screenStream as { version: number } } : {}),
      ...(screenSession !== null && typeof screenSession === 'object' && !Array.isArray(screenSession) ? { screen_session: screenSession as { id: string; state: string } } : {}),
    }
  }

  /** Existing heartbeat with optional metadata omitted: no claim or capability overwrite. */
  async checkConnection(): Promise<HeartbeatResponse> {
    const res = await this.post('/api/local-tools/runtime/heartbeat', {}) as Record<string, unknown>
    if (!res || typeof res !== 'object' || Array.isArray(res) || res.success !== true || typeof res.selected !== 'boolean') throw new ApiError(502, 'Runtime连接验证响应不兼容')
    return { selected: res.selected }
  }

  // ----- 设备侧画面接口（设计 5.3，契约 2.25）：错误如实抛出，分类在画面适配层 -----

  /** 取画面会话状态与编号大于 afterSeq 的网页信令 */
  async postScreenSession(sessionId: string, afterSeq: number, signal?: AbortSignal): Promise<unknown> {
    return await this.post(SCREEN_SESSION_PATH, { session_id: sessionId, after_seq: afterSeq }, { signal })
  }

  /** 追加一条 Runtime 信令（成功响应含 seq） */
  async postScreenSignal(sessionId: string, type: string, payload: unknown, signal?: AbortSignal): Promise<unknown> {
    return await this.post(SCREEN_SIGNAL_PATH, { session_id: sessionId, type, payload }, { signal })
  }

  /** 长轮询领取 invocation（服务端最长 wait 秒；超时返回 null）。
   *  parallelOnly（契约 2.20）：true 时仅领取并行可领作业——仅在心跳读到服务端
   *  parallel_claim 支持标记后才由调用方传入；旧服务端不传该参数（行为不变）。 */
  async claim(waitSeconds: number, parallelOnly?: boolean, signal?: AbortSignal,
    pluginManifestDigests?: Record<string, string>): Promise<ClaimedInvocation | null> {
    const query = `wait=${waitSeconds}${parallelOnly ? '&parallel_only=true' : ''}`
    const res = (await this.post(`/api/local-tools/runtime/claim?${query}`,
      pluginManifestDigests ? { plugin_manifest_digests: pluginManifestDigests } : {}, {
      timeoutMs: (waitSeconds + 15) * 1000,
      signal,
    })) as Record<string, unknown>
    if (res['invocation'] === null) return null
    if (typeof res['invocation_id'] !== 'string') return null
    return {
      invocation_id: res['invocation_id'],
      tool_name: String(res['tool_name'] ?? ''),
      arguments: (res['arguments'] as Record<string, unknown>) ?? {},
      claim_token: String(res['claim_token'] ?? ''),
      lease_expires_at: res['lease_expires_at'] as string | undefined,
      provider: res['provider'] as string | undefined,
      // 旧服务端缺键 → undefined（未协商）；非字符串形态同样视为未协商
      receipt_version: typeof res['receipt_version'] === 'string' ? res['receipt_version'] : undefined,
    }
  }

  async started(invocationId: string, claimToken: string, signal?: AbortSignal): Promise<void> {
    await this.post(`/api/local-tools/runtime/invocations/${invocationId}/started`, { claim_token: claimToken }, { signal })
  }

  /** Frozen text payload, device-authenticated; never follows caller supplied URLs. */
  async invocationPayload(invocationId: string, signal?: AbortSignal): Promise<Uint8Array> {
    if (!/^[a-f0-9-]{36}$/i.test(invocationId) || !this.token) throw new Error('无效的载荷请求')
    let response: Response
    try {
      response = await fetch(`${this.baseUrl}/api/local-tools/runtime/invocations/${invocationId}/payload`, {
        headers: { Authorization: `Bearer ${this.token}` },
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15_000)]) : AbortSignal.timeout(15_000),
        redirect: 'error',
      })
    } catch { throw new NetworkError('冻结载荷请求失败') }
    if (response.status === 401) throw new DeviceRevokedError('设备已失效')
    if (!response.ok) throw new ApiError(response.status, '冻结载荷不可用')
    const reader = response.body?.getReader()
    if (!reader) throw new Error('冻结载荷为空')
    const chunks: Uint8Array[] = []
    let size = 0
    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        size += value.length
        if (size > 2000) throw new Error('冻结文本载荷超过上限')
        chunks.push(value)
      }
    } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
    const bytes = new Uint8Array(size)
    let offset = 0
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length }
    return bytes
  }

  async progress(invocationId: string, payload: {
    claim_token: string
    stage?: string
    current?: number
    total?: number
    message?: string
  }): Promise<ProgressAck> {
    const res = (await this.post(`/api/local-tools/runtime/invocations/${invocationId}/progress`, payload)) as Record<string, unknown>
    return { seq: Number(res['seq'] ?? 0), cancel: Boolean(res['cancel']) }
  }

  async result(invocationId: string, payload: InvocationResultPayload, signal?: AbortSignal): Promise<void> {
    await this.post(`/api/local-tools/runtime/invocations/${invocationId}/result`, payload, { signal })
  }

  /** v2 写动作许可申请（Runtime 内部 API，不暴露给 LLM；§5.2） */
  async writeAuthorize(invocationId: string, payload: WriteAuthorizePayload): Promise<WriteAuthorizeResponse> {
    const res = (await this.post(`/api/local-tools/runtime/invocations/${invocationId}/write-authorize`, payload)) as Record<string, unknown>
    const permitId = res['permit_id']
    const permitToken = res['permit_token']
    const deadlineAt = res['deadline_at']
    if (typeof permitId !== 'string' || !permitId || typeof permitToken !== 'string' || !permitToken) {
      throw new ApiError(500, '许可响应缺少 permit_id/permit_token')
    }
    return {
      permit_id: permitId,
      permit_token: permitToken,
      deadline_at: typeof deadlineAt === 'string' ? deadlineAt : '',
    }
  }

  /** v2 操作结果回传（持久 ACK 幂等；迟到只对账不改判） */
  async operationResult(invocationId: string, payload: OperationResultPayload, signal?: AbortSignal): Promise<OperationResultAck> {
    const res = (await this.post(`/api/local-tools/runtime/invocations/${invocationId}/operation-result`, payload, { signal })) as Record<string, unknown>
    return {
      state: String(res['state'] ?? ''),
      effect: String(res['effect'] ?? ''),
      run_state: (res['run_state'] as string | null | undefined) ?? null,
      late: Boolean(res['late']),
    }
  }

  // ----- 端侧会话任务设备端点（C2，设计 §9；envelope {success,data} 剥壳） -----

  private sessionData(res: unknown): Record<string, unknown> {
    const env = res as Record<string, unknown>
    const data = env && typeof env['success'] === 'boolean' ? env['data'] : env
    return (data && typeof data === 'object' ? data : {}) as Record<string, unknown>
  }

  /** 领取会话任务（无任务返回 null；短轮询，engine 自控节奏） */
  async sessionTaskClaim(runtimeInstanceId: string, signal?: AbortSignal): Promise<SessionTaskClaim | null> {
    const res = (await this.post('/api/local-tools/runtime/session-tasks/claim', {
      runtime_instance_id: runtimeInstanceId,
    }, { signal, timeoutMs: 20_000 })) as Record<string, unknown>
    if (Object.keys(res).length === 0) return null // 204 无任务
    const data = this.sessionData(res)
    const assignmentId = data['assignment_id']
    if (typeof assignmentId !== 'string' || !assignmentId) return null
    return {
      input_version_base: Number(data['input_version_base'] ?? 0),
      fresh_baseline: data['fresh_baseline'] === true,
      assignment_id: assignmentId,
      task_id: String(data['task_id'] ?? ''),
      spec: (data['spec'] as Record<string, unknown>) ?? {},
      spec_revision: Number(data['spec_revision'] ?? 0),
      fence: Number(data['fence'] ?? 0),
      control_epoch: Number(data['control_epoch'] ?? 0),
      server_control_seq: Number(data['server_control_seq'] ?? 0),
      lease_seconds: Number(data['lease_seconds'] ?? 60),
      conversation_binding_id: String(data['conversation_binding_id'] ?? ''),
      binding_version: Number(data['binding_version'] ?? 0),
      account_identity_version: Number(data['account_identity_version'] ?? 0),
    }
  }

  /** 续租并取回最新控制（暂停/终态如实返回，Runtime 停止新副作用） */
  async sessionTaskRenew(assignmentId: string, payload: { fence: number; control_epoch: number }, signal?: AbortSignal): Promise<SessionTaskControlAck> {
    const res = (await this.post(`/api/local-tools/runtime/session-tasks/${assignmentId}/renew`, payload, { signal })) as Record<string, unknown>
    const data = this.sessionData(res)
    const control = (data['control'] as Record<string, unknown>) ?? {}
    return {
      lease_seconds: Number(data['lease_seconds'] ?? 0),
      control: {
        status: String(control['status'] ?? ''),
        control_epoch: Number(control['control_epoch'] ?? 0),
        server_control_seq: Number(control['server_control_seq'] ?? 0),
        completion_reason: (control['completion_reason'] as string | null | undefined) ?? null,
        blocked_reason: (control['blocked_reason'] as string | null | undefined) ?? null,
      },
    }
  }

  /** events 连续前缀上报（≤100 条/批；返回 ack_seq 与控制） */
  async sessionTaskEvents(assignmentId: string, payload: {
    fence: number
    records: Array<{ local_seq: number; event_id: string; type: string; payload: unknown }>
  }, signal?: AbortSignal): Promise<{ ack_seq: number; historical?: boolean; control: SessionTaskControl }> {
    const res = (await this.post(`/api/local-tools/runtime/session-tasks/${assignmentId}/events`, payload, { signal, timeoutMs: 30_000 })) as Record<string, unknown>
    const data = this.sessionData(res)
    const control = (data['control'] as Record<string, unknown>) ?? {}
    return {
      ack_seq: Number(data['ack_seq'] ?? 0),
      historical: Boolean(data['historical']),
      control: {
        status: String(control['status'] ?? ''),
        control_epoch: Number(control['control_epoch'] ?? 0),
        server_control_seq: Number(control['server_control_seq'] ?? 0),
        completion_reason: (control['completion_reason'] as string | null | undefined) ?? null,
        blocked_reason: (control['blocked_reason'] as string | null | undefined) ?? null,
      },
    }
  }

  /** 创建决策（202；携带冻结版本/控制代，旧请求被拒 STALE） */
  async sessionTaskCreateDecision(assignmentId: string, payload: {
    fence: number
    batch_id: string
    decision_kind: string
    input_version: number
    control_epoch: number
    spec_revision: number
  }, signal?: AbortSignal): Promise<{ decision_id: string; status: string }> {
    const res = (await this.post(`/api/local-tools/runtime/session-tasks/${assignmentId}/decisions`, payload, { signal })) as Record<string, unknown>
    const data = this.sessionData(res)
    return { decision_id: String(data['decision_id'] ?? ''), status: String(data['status'] ?? '') }
  }

  /** 决策状态查询（普通网络轮询，不是 LLM 调用） */
  async sessionTaskGetDecision(assignmentId: string, decisionId: string, signal?: AbortSignal): Promise<SessionTaskDecision> {
    const res = (await this.get(`/api/local-tools/runtime/session-tasks/${assignmentId}/decisions/${decisionId}`, { signal })) as Record<string, unknown>
    const data = this.sessionData(res)
    return {
      decision_id: String(data['decision_id'] ?? decisionId),
      status: String(data['status'] ?? ''),
      decision_kind: String(data['decision_kind'] ?? ''),
      batch_id: String(data['batch_id'] ?? ''),
      input_version: Number(data['input_version'] ?? 0),
      action: (data['action'] as string | null | undefined) ?? null,
    }
  }

  /** prepare-send（C3 §9）：ready reply/opening → 幂等物化单条底座执行单元。
   * 决策已 superseded/失配时返回 {invocation_id: null, decision_status}（200）。 */
  async sessionTaskPrepareSend(assignmentId: string, decisionId: string, fence: number, signal?: AbortSignal): Promise<SessionTaskPrepareSendResult> {
    const res = (await this.post(
      `/api/local-tools/runtime/session-tasks/${assignmentId}/decisions/${decisionId}/prepare-send`,
      { fence },
      { signal, timeoutMs: 30_000 },
    )) as Record<string, unknown>
    const data = this.sessionData(res)
    const invocationId = data['invocation_id']
    return {
      invocation_id: typeof invocationId === 'string' && invocationId ? invocationId : null,
      decision_status: (data['decision_status'] as string | null | undefined) ?? null,
      run_id: (data['run_id'] as string | null | undefined) ?? null,
    }
  }

  /** 定向领取 session 道 invocation（§9：不领取任意 invocation；复用 v2 claim token）。
   * 不可领取（非 queued/任务非 active）返回 {invocation: null, state}，不抛错。 */
  async sessionTaskClaimInvocation(assignmentId: string, invocationId: string, fence: number, signal?: AbortSignal): Promise<SessionTaskTargetedClaim> {
    const res = (await this.post(
      `/api/local-tools/runtime/session-tasks/${assignmentId}/invocations/${invocationId}/claim`,
      { fence },
      { signal },
    )) as Record<string, unknown>
    const data = this.sessionData(res)
    if (!data['invocation_id']) {
      return { invocation: null, state: String(data['state'] ?? '') }
    }
    const leaseExpires = data['lease_expires_at']
    return {
      invocation: {
        invocation_id: String(data['invocation_id']),
        tool_name: String(data['tool_name'] ?? ''),
        arguments: (data['arguments'] as Record<string, unknown>) ?? {},
        claim_token: String(data['claim_token'] ?? ''),
        lease_expires_at: typeof leaseExpires === 'string' ? leaseExpires : undefined,
        provider: (data['provider'] as string | undefined) ?? undefined,
      },
      state: 'claimed',
    }
  }
}
