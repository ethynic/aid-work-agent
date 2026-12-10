import { reactive } from 'vue'
import { decodeResponse, decodeSelection, decodeConnectionDiagnosis, decodeConnectionRecoveryResult, isDescription, isHostEvent, isHostState, isOperation, isPluginList, isExecutionSummary, type ConnectionDiagnosis, type ConnectionRecoveryInput, type Description, type ExecutionSummary, type HostState, type ManagementMethod, type ManagementOperation, type PluginList, type RuntimeManagementPort } from './contracts'

class RejectedManagementRequest extends Error {}

export class RuntimeController {
  readonly recovery = reactive({ busy: false, diagnosis: null as ConnectionDiagnosis | null, error: '', newDevice: false, registered: false })
  private recoverySequence = 0
  readonly view = reactive({ connected: false, connecting: false, refreshing: false, server: null as string | null, state: null as HostState | null, execution: null as ExecutionSummary | null, plugins: null as PluginList | null, description: null as Description | null, stateDirty: true, pluginsDirty: true, error: '', operation: null as ManagementOperation | null, busy: false, retryAvailable: false, selectionLabel: '' })
  private generation = 0
  private instance = ''
  private knownInstance = ''
  private watermark = -1
  private handshakeRevisions = new Map<string, number>()
  private handshakeOverflow = false
  private sequence = 0
  private appliedState = 0
  private appliedList = 0
  private executionSequence = 0
  private stateFailed = false
  private listFailed = false
  private operationQuery = 0
  private appliedOperationQuery = 0
  private cancellations = new Set<() => void>()
  private unsubscribe?: () => void
  private disconnectListener?: () => void
  private refreshTimer?: ReturnType<typeof setTimeout>
  private operationTimer?: ReturnType<typeof setTimeout>
  private refreshPromise?: Promise<void>
  private intent?: { method: ManagementMethod; params: Record<string, string>; instance: string }
  private disposed = false
  private automaticTimer?: ReturnType<typeof setTimeout>

  // Signed offline OCR packages require full integrity scans, including on reconnect.
  constructor(private port: RuntimeManagementPort, private readonly timeoutMs = 120_000) {}
  get supportsPlugins() { return this.view.description?.features.includes('first_party_plugins') === true }
  get supportsRecovery() { return typeof this.port.diagnoseConnection === 'function' && typeof this.port.reconfigureConnection === 'function' }
  get supportsRegistration() { return typeof this.port.registrationStatus === 'function' }
  get automaticConnection() { return this.port.automaticConnection === true }
  private scheduleAutomaticStatus() {
    if (!this.automaticConnection || this.disposed || this.automaticTimer) return
    this.automaticTimer = setTimeout(() => {
      this.automaticTimer = undefined
      void (async () => {
        if (this.recovery.busy || this.view.busy) { this.scheduleAutomaticStatus(); return }
        const sequence = this.recoverySequence
        try {
          const pending = await this.port.registrationStatus?.()
          if (this.disposed || sequence !== this.recoverySequence) return
          this.recovery.diagnosis = pending ? decodeConnectionDiagnosis(pending) : null
          if (!this.view.connected) await this.connect()
          else await this.refresh()
        } catch { /* The next status check reconnects after a transient Main/Host transition. */ }
        if (!this.disposed && (!this.view.connected || this.recovery.diagnosis?.category === 'CONNECTING')) this.scheduleAutomaticStatus()
      })()
    }, 2000)
  }
  private async recoveryRequest<T>(request: Promise<T>): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined
    try { return await Promise.race([request, new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new Error('连接恢复结果尚未确认')), Math.max(this.timeoutMs, 300_000)) })]) }
    finally { clearTimeout(timer) }
  }
  async diagnoseConnection() {
    if (!this.supportsRecovery || this.recovery.busy || this.view.busy || this.disposed) return
    const sequence = ++this.recoverySequence
    this.recovery.busy = true; this.recovery.error = ''
    try {
      const value = await this.recoveryRequest(this.port.diagnoseConnection!())
      if (sequence === this.recoverySequence && !this.disposed) this.recovery.diagnosis = decodeConnectionDiagnosis(value)
    } catch { if (sequence === this.recoverySequence) this.recovery.error = '连接检查未完成。请检查旧Runtime是否已退出、当前Windows用户与安装文件，再检查连接。' }
    finally { if (sequence === this.recoverySequence) { this.recovery.busy = false; if (this.recovery.diagnosis?.category === 'CONNECTING') this.scheduleAutomaticStatus() } }
  }
  async reconfigureConnection(input: ConnectionRecoveryInput) {
    if (!this.supportsRecovery || this.recovery.busy || this.view.busy || this.disposed) return
    const sequence = ++this.recoverySequence
    this.recovery.busy = true; this.recovery.error = ''
    try {
      const raw = await this.recoveryRequest(this.port.reconfigureConnection!(input))
      if (sequence !== this.recoverySequence || this.disposed) return
      const result = decodeConnectionRecoveryResult(raw)
      this.recovery.diagnosis = result.diagnosis; this.recovery.newDevice = result.new_device
      if (this.supportsRegistration) {
        const pending = await this.port.registrationStatus!()
        if (sequence !== this.recoverySequence || this.disposed) return
        this.recovery.registered = pending !== null && ['REGISTRATION_PENDING', 'REGISTRATION_CLEANUP_PENDING'].includes(decodeConnectionDiagnosis(pending).category)
      }
      if (this.automaticConnection && this.view.state?.device && result.status !== 'complete') await this.refresh()
      else {
        this.resetConnection(true)
        await this.connect(this.port, true)
      }
      return result
    } catch { if (sequence === this.recoverySequence) this.recovery.error = '恢复请求的结果尚未确认。重新打开客户端会继续本机恢复；点击检查连接，不要自动重复配对。' }
    finally { if (sequence === this.recoverySequence) { this.recovery.busy = false; if (this.recovery.diagnosis?.category === 'CONNECTING') this.scheduleAutomaticStatus() } }
  }
  async connect(port = this.port, recovering = false) {
    if (this.recovery.busy && !recovering) return
    if (!recovering && !this.supportsRegistration) this.recovery.diagnosis = null
    this.resetConnection()
    this.disposed = false
    this.port = port
    const generation = this.generation
    this.view.connecting = true
    this.view.error = ''
    this.unsubscribe = port.observe((event) => {
      if (generation !== this.generation) return
      if (!isHostEvent(event)) { this.view.error = 'Runtime 状态通知格式不兼容'; return }
      if (!this.instance) {
        // describe may be late: retain this generation's watermarks until it confirms identity.
        const previous = this.handshakeRevisions.get(event.instance_id)
        if (previous !== undefined) this.handshakeRevisions.set(event.instance_id, Math.max(previous, event.revision))
        else if (this.handshakeRevisions.size < 8) this.handshakeRevisions.set(event.instance_id, event.revision)
        else this.handshakeOverflow = true
        return
      }
      if (event.instance_id !== this.instance) { if (!this.recovery.busy) void this.connect().catch(() => {}); return }
      this.advance(event.revision)
      this.scheduleRefresh()
    })
    this.disconnectListener = port.onDisconnect?.(() => {
      if (generation !== this.generation) return
      this.resetConnection()
      this.view.error = 'Runtime 管理连接已断开，请重新连接。'
      this.scheduleAutomaticStatus()
    })
    try {
      // Pending registration is independent of the old Host handshake/lease.
      // This reads no server or historic execution resource and survives faults.
      if (!recovering && this.supportsRegistration) {
        const pending = await this.port.registrationStatus!()
        if (generation !== this.generation || this.disposed) return
        this.recovery.diagnosis = pending === null ? null : decodeConnectionDiagnosis(pending)
        this.recovery.registered = !!this.recovery.diagnosis && ['REGISTRATION_PENDING', 'REGISTRATION_CLEANUP_PENDING'].includes(this.recovery.diagnosis.category)
      }
      const result = await this.query('describe')
      if (!isDescription(result) || generation !== this.generation) return
      if (this.handshakeOverflow) throw new Error('Runtime 握手期间出现过多实例通知，请重新连接核对。')
      const instanceChanged = this.knownInstance !== '' && this.knownInstance !== result.instance_id
      this.knownInstance = result.instance_id
      this.instance = result.instance_id
      this.view.description = result
      this.advance(Math.max(result.revision, this.handshakeRevisions.get(result.instance_id) ?? -1))
      this.handshakeRevisions.clear()
      this.view.connected = true
      await this.refresh()
      if (instanceChanged && this.intent) {
        this.intent = undefined; this.view.retryAvailable = false; this.view.selectionLabel = ''
        this.view.error = 'Runtime 实例已变更，旧请求结果需要核对；未自动重放管理操作。'
      } else if (this.intent?.instance === this.instance) this.view.retryAvailable = true
      if (this.view.operation) { await this.refreshOperation(); this.trackOperation() }
    } catch (error) {
      if (generation === this.generation) { this.resetConnection(); this.view.error = this.message(error) }
    }
    finally {
      if (generation === this.generation) this.view.connecting = false
      if (!this.view.connected || this.recovery.diagnosis?.category === 'CONNECTING') this.scheduleAutomaticStatus()
    }
  }
  private resetConnection(clearIntent = false) {
    ++this.generation
    this.unsubscribe?.(); this.unsubscribe = undefined
    this.disconnectListener?.(); this.disconnectListener = undefined
    for (const cancel of this.cancellations) cancel()
    clearTimeout(this.refreshTimer); clearTimeout(this.operationTimer)
    this.refreshTimer = undefined; this.operationTimer = undefined
    this.refreshPromise = undefined
    this.instance = ''; this.watermark = -1; this.sequence = 0; this.appliedState = 0; this.appliedList = 0
    this.handshakeRevisions.clear(); this.handshakeOverflow = false
    this.stateFailed = false; this.listFailed = false
    this.operationQuery = 0; this.appliedOperationQuery = 0
    if (clearIntent) { this.intent = undefined; this.knownInstance = ''; this.view.operation = null; this.view.selectionLabel = '' }
    Object.assign(this.view, { connected: false, connecting: false, refreshing: false, server: null, state: null, execution: null, plugins: null, description: null, stateDirty: true, pluginsDirty: true, busy: false, retryAvailable: false })
  }
  dispose() { this.disposed = true; clearTimeout(this.automaticTimer); ++this.recoverySequence; this.recovery.busy = false; this.resetConnection(true) }
  private message(error: unknown) { return error instanceof Error ? error.message : 'Runtime 管理操作失败' }
  private query(method: ManagementMethod, params: Record<string, string> = {}) {
    const request = { request_id: crypto.randomUUID(), method, params }
    const generation = this.generation
    const port = this.port
    return new Promise<unknown>((resolve, reject) => {
      let settled = false
      const finish = (error?: Error, value?: unknown) => {
        if (settled) return
        settled = true; clearTimeout(timer); this.cancellations.delete(cancel)
        if (error) reject(error); else resolve(value)
      }
      const cancel = () => finish(new Error('Runtime 管理连接已变更'))
      const timer = setTimeout(() => finish(new Error('Runtime 管理请求超时，操作结果尚未确认。')), method === 'execution.summary' ? Math.min(5000, this.timeoutMs) : this.timeoutMs)
      this.cancellations.add(cancel)
      Promise.resolve().then(() => port.request(request)).then((raw) => {
        if (generation !== this.generation) { cancel(); return }
        try {
          const reply = decodeResponse(raw, request)
          if (reply.code !== 0) throw new RejectedManagementRequest(`${reply.error}（代码 ${reply.code}）`)
          finish(undefined, reply.result)
        } catch (error) { finish(error instanceof Error ? error : new Error('Runtime 管理回复不可用')) }
      }, (error) => finish(new Error(this.message(error))))
    })
  }
  private advance(revision: number) {
    this.watermark = Math.max(this.watermark, revision)
    this.view.stateDirty = this.stateFailed || !this.view.state || this.view.state.revision < this.watermark
    this.view.pluginsDirty = this.supportsPlugins && (this.listFailed || !this.view.plugins || this.view.plugins.revision < this.watermark)
  }
  async refreshState() {
    const sequence = ++this.sequence
    const generation = this.generation
    const state = await this.query('getState').catch((error) => { if (generation === this.generation) { this.stateFailed = true; this.view.stateDirty = true }; throw error })
    if (generation !== this.generation || !isHostState(state)) return
    if (state.instance_id !== this.instance) { this.stateFailed = true; this.view.stateDirty = true; throw new Error('Runtime 实例已变更，请重新连接。') }
    if (state.revision < this.watermark || (state.revision === this.view.state?.revision && sequence < this.appliedState)) return
    if (this.view.state?.device?.device_id !== state.device?.device_id) this.view.execution = null
    this.view.state = state; this.appliedState = sequence; this.stateFailed = false; this.advance(state.revision)
    const device = state.device?.device_id
    if (device && this.view.description?.features.includes('execution_summary_v1')) void this.refreshExecution(device)
  }
  private async refreshExecution(device: string) {
    const generation = this.generation
    const sequence = ++this.executionSequence
    try {
      const result = await this.query('execution.summary')
      if (generation !== this.generation || sequence !== this.executionSequence || this.view.state?.device?.device_id !== device) return
      if (isExecutionSummary(result) && result.instance_id === this.instance && result.revision >= this.watermark) this.view.execution = result
      else if (this.view.execution && this.view.execution.revision < this.watermark) this.view.execution = null
    } catch {
      if (generation === this.generation && sequence === this.executionSequence && this.view.state?.device?.device_id === device) this.view.execution = null
    }
  }
  async refreshPlugins() {
    if (!this.supportsPlugins) { this.view.plugins = null; this.listFailed = false; this.view.pluginsDirty = false; return }
    const sequence = ++this.sequence
    const generation = this.generation
    const list = await this.query('plugins.list').catch((error) => { if (generation === this.generation) { this.listFailed = true; this.view.pluginsDirty = true }; throw error })
    if (generation !== this.generation || !isPluginList(list)) return
    if (list.instance_id !== this.instance) { this.listFailed = true; this.view.pluginsDirty = true; throw new Error('Runtime 实例已变更，请重新连接。') }
    if (list.revision < this.watermark || (list.revision === this.view.plugins?.revision && sequence < this.appliedList)) return
    this.view.plugins = list; this.appliedList = sequence; this.listFailed = false; this.advance(list.revision)
  }
  private async refreshConnectionInfo() {
    if (!this.port.connectionInfo) return
    const generation = this.generation
    try {
      const info = await this.port.connectionInfo()
      if (generation === this.generation) this.view.server = typeof info?.server === 'string' ? info.server : null
    } catch { if (generation === this.generation) this.view.server = null }
  }
  refresh(): Promise<void> {
    if (!this.view.connected) return Promise.resolve()
    if (this.refreshPromise) return this.refreshPromise
    const generation = this.generation
    void this.refreshConnectionInfo()
    this.view.refreshing = true
    const current = Promise.allSettled([this.refreshState(), this.refreshPlugins()]).then((results) => {
      if (generation !== this.generation) return
      const error = results.find((result) => result.status === 'rejected')
      this.view.error = error?.status === 'rejected' ? this.message(error.reason) : ''
      // Stale replies are not successful refreshes; preserve dirty and repair the other snapshot.
      if (!error && (this.view.stateDirty || this.view.pluginsDirty)) this.scheduleRefresh()
    }).finally(() => { if (this.refreshPromise === current) { this.refreshPromise = undefined; this.view.refreshing = false } })
    this.refreshPromise = current
    return current
  }
  private scheduleRefresh() {
    if (this.disposed || !this.view.connected || this.refreshTimer) return
    this.refreshTimer = setTimeout(() => { this.refreshTimer = undefined; void this.refresh() }, 100)
  }
  async mutate(method: Exclude<ManagementMethod, 'describe' | 'getState' | 'plugins.list' | 'operations.get'>, params: Record<string, string> = {}, requestKey = crypto.randomUUID()) {
    if (!this.view.connected || this.view.busy || this.recovery.busy || this.intent || this.view.operation?.status === 'running') return
    if (method.startsWith('plugins.') && !this.supportsPlugins) { this.view.error = '此 Runtime 尚不支持第一方插件管理'; return }
    this.recovery.diagnosis = null
    this.intent = { method, params: { ...params, request_key: requestKey }, instance: this.instance }
    await this.retry()
  }
  async retry() {
    if (!this.intent || this.view.busy || this.recovery.busy || this.intent.instance !== this.instance || !this.view.connected) return
    const intent = this.intent
    const generation = this.generation
    this.view.busy = true; this.view.retryAvailable = false; this.view.error = ''
    try {
      const operation = await this.query(intent.method, intent.params)
      if (generation !== this.generation || !isOperation(operation)) return
      this.view.operation = operation
      this.operationQuery = 0; this.appliedOperationQuery = 0
      this.intent = undefined // Once accepted, query the operation; never install a second time.
      this.trackOperation()
      await this.refresh()
    } catch (error) {
      if (generation === this.generation) {
        this.view.error = this.message(error)
        this.view.retryAvailable = !(error instanceof RejectedManagementRequest)
        if (!this.view.retryAvailable) this.intent = undefined
      }
    } finally { if (generation === this.generation) this.view.busy = false }
  }
  /** 本机停止/拒绝画面查看（契约 2.25）：走既有变更通道，mutate 自动补 request_key；可重复调用 */
  async stopScreen(sessionId: string) {
    await this.mutate('screen.stop', { session_id: sessionId })
  }
  async importPackage() {
    if (!this.supportsPlugins || !this.view.connected || this.view.busy || this.recovery.busy || this.intent || this.view.operation?.status === 'running') return
    const generation = this.generation
    const instance = this.instance
    const requestKey = crypto.randomUUID()
    this.view.busy = true; this.view.error = ''
    try {
      const selection = decodeSelection(await this.choosePackage(instance, requestKey))
      if (!selection || generation !== this.generation) return
      this.view.selectionLabel = selection.label
      this.view.busy = false
      await this.mutate('plugins.import', { selection_ref: selection.selection_ref }, requestKey)
    } catch (error) { if (generation === this.generation) this.view.error = this.message(error) }
    finally { if (generation === this.generation) this.view.busy = false }
  }
  private choosePackage(instance: string, requestKey: string) {
    const generation = this.generation
    const port = this.port
    return new Promise<unknown>((resolve, reject) => {
      let settled = false
      const finish = (error?: Error, result?: unknown) => {
        if (settled) return
        settled = true; clearTimeout(timer); this.cancellations.delete(cancel)
        if (error) reject(error); else resolve(result)
      }
      const cancel = () => finish(new Error('Runtime 管理连接已变更'))
      const timer = setTimeout(() => finish(new Error('选择离线包超时，请重新选择。')), this.timeoutMs)
      this.cancellations.add(cancel)
      Promise.resolve().then(() => port.choosePackage({ instance_id: instance, request_key: requestKey })).then((result) => {
        if (generation !== this.generation) cancel(); else finish(undefined, result)
      }, (error) => finish(new Error(this.message(error))))
    })
  }
  async refreshOperation() {
    const previous = this.view.operation
    if (!previous || !this.view.connected) return
    const generation = this.generation
    const query = ++this.operationQuery
    try {
      const operation = await this.query('operations.get', { operation_id: previous.operation_id })
      if (generation !== this.generation || !isOperation(operation) || this.view.operation?.operation_id !== previous.operation_id) return
      if (operation.operation_id !== previous.operation_id || operation.operation !== previous.operation) throw new Error('Runtime 管理操作回复不匹配')
      if (query < this.appliedOperationQuery) return
      this.appliedOperationQuery = query
      this.view.operation = operation
      await this.refresh()
      this.trackOperation()
    } catch (error) { if (generation === this.generation) this.view.error = this.message(error) }
  }
  private trackOperation() {
    clearTimeout(this.operationTimer)
    if (this.view.operation?.status === 'running') this.operationTimer = setTimeout(() => { void this.refreshOperation() }, 750)
  }
}
