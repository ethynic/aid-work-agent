import { execFile, spawn, type ChildProcess } from 'node:child_process'
import path from 'node:path'
import { randomUUID } from 'node:crypto'
import type { RuntimePlatformRequest, RuntimePlatformResponse, SelectedPackageSnapshot } from '@aid/local-tool-host-core'
import type { ToPageMessage } from '@aid/local-tool-host-core/screen/messages'
import { validRecoveryInspection, type RecoveryInspection } from './runtimeConnectionRecovery.js'

interface Request { request_id: string; method: string; params: Record<string, string> }
interface Reply { request_id: string; method: string; code: number; error: string; result: unknown }
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const methods: Record<string, string[]> = {
  describe: [], getState: [], 'execution.summary': [], 'plugins.list': [], 'operations.get': ['operation_id'],
  start: ['request_key'], stop: ['request_key'], pair: ['request_key', 'server', 'device_name', 'pairing_code'],
  'plugins.import': ['request_key', 'selection_ref'], 'plugins.enable': ['request_key', 'installation_id'],
  'plugins.disable': ['request_key', 'installation_id'], 'plugins.uninstall': ['request_key', 'installation_id'],
  'screen.stop': ['request_key', 'session_id'],
}
export function parseRuntimeRequest(value: unknown): Request {
  if (!object(value) || Object.keys(value).sort().join(',') !== 'method,params,request_id'
    || typeof value.request_id !== 'string' || !value.request_id || value.request_id.length > 200
    || typeof value.method !== 'string' || !Object.hasOwn(methods, value.method) || !object(value.params)) throw new Error('Runtime管理请求无效')
  const fields = methods[value.method]!
  if (Object.keys(value.params).length !== fields.length || fields.some(key => typeof (value.params as Record<string, unknown>)[key] !== 'string' || !(value.params as Record<string, string>)[key] || (value.params as Record<string, string>)[key]!.length > 4096)) throw new Error('Runtime管理参数无效')
  return value as unknown as Request
}

// ---- runtime_screen 私有帧（契约 2.25）。不受管理通道 4096 字符限制：SDP 与地址候选按帧转发 ----

/** Host→Main：让壳建窗 / 转交采集页消息 / 关窗 */
export type RuntimeScreenHostFrame =
  | { event: 'runtime_screen'; version: 1; action: 'open'; session_id: string; stun_urls: string[] }
  | { event: 'runtime_screen'; version: 1; action: 'send'; session_id: string; message: ToPageMessage }
  | { event: 'runtime_screen'; version: 1; action: 'close'; session_id: string }

const TO_PAGE_KINDS = ['answer', 'candidate', 'resolved', 'verdict', 'degrade', 'restore']
export function parseRuntimeScreenHostFrame(value: unknown): RuntimeScreenHostFrame | null {
  if (!object(value) || value.event !== 'runtime_screen' || value.version !== 1
    || typeof value.session_id !== 'string' || !value.session_id || value.session_id.length > 200) return null
  if (value.action === 'open') {
    if (Object.keys(value).sort().join(',') !== 'action,event,session_id,stun_urls,version'
      || !Array.isArray(value.stun_urls) || !value.stun_urls.every(url => typeof url === 'string' && url)) return null
    return { event: 'runtime_screen', version: 1, action: 'open', session_id: value.session_id, stun_urls: value.stun_urls }
  }
  if (value.action === 'send') {
    const message = value.message
    if (Object.keys(value).sort().join(',') !== 'action,event,message,session_id,version'
      || !object(message) || typeof message.kind !== 'string' || !TO_PAGE_KINDS.includes(message.kind)) return null
    return { event: 'runtime_screen', version: 1, action: 'send', session_id: value.session_id, message: message as unknown as ToPageMessage }
  }
  if (value.action === 'close' && Object.keys(value).sort().join(',') === 'action,event,session_id,version') {
    return { event: 'runtime_screen', version: 1, action: 'close', session_id: value.session_id }
  }
  return null
}

const FROM_PAGE_KINDS = ['offer', 'candidate', 'mapped', 'remote-candidate', 'connected', 'peer-ports', 'streaming', 'closed', 'cpu-limited']
/** 采集窗口（C 轮接线）→ Host 的画面帧：kind 是采集页消息或窗口崩溃通知；字段深校验在 Host 画面会话 */
export function parseRuntimeScreenPageFrame(value: unknown): Record<string, unknown> | null {
  if (!object(value) || value.event !== 'runtime_screen' || value.version !== 1
    || typeof value.session_id !== 'string' || !value.session_id || value.session_id.length > 200
    || typeof value.kind !== 'string'
    || (value.kind !== 'window-crashed' && !FROM_PAGE_KINDS.includes(value.kind))) return null
  return value
}
interface Pending { method: string; shutdownInstance?: string; connectionInstance?: string; resolve(reply: Reply): void; reject(error: Error): void; timer: ReturnType<typeof setTimeout> }
export interface RuntimeSupervisorOptions {
  nodeExecutable: string; hostEntry: string; home: string; supervisor: 'desktop' | 'runtime_app'
  runtimeProductVersion?: string
  takeSelectedPackage(request: RuntimePlatformRequest['params']): Promise<SelectedPackageSnapshot>
  onEvent(event: unknown): void; onDisconnect(): void
  beforeManagementRequest?(method: string): void
  requestTimeoutMs?: number; drainTimeoutMs?: number
  /** 契约 2.25：本产品形态带采集窗口时为 true，spawn 参数据此声明 --screen-capture=1 */
  screenCapture?: boolean
  /** Host→Main 画面帧的 B 轮去处：校验通过后交付（C 轮接采集窗口）；缺省校验后丢弃 */
  onScreenFrame?: (frame: RuntimeScreenHostFrame) => void
  onDesktopOccupancy?: (occupied: boolean) => void
  /** Test seam; production always starts the trusted absolute Node/entry. */
  spawnChild?: (node: string, args: string[], options: Parameters<typeof spawn>[2]) => ChildProcess
}

export class RuntimeSupervisor {
  private child?: ChildProcess
  private ready?: Promise<Reply>
  private exited?: Promise<number | null>
  private childExited = true
  private generation = 0
  private pending = new Map<string, Pending>()
  private platformPending = new Set<string>()
  private stopOperation?: string
  private accepting = true
  instanceId = ''
  private recoveredInstanceId = ''
  private lifecycleInstanceId = ''
  get recoveredAfterInterruption(): boolean { return !!this.instanceId && this.recoveredInstanceId === this.instanceId }
  constructor(private options: RuntimeSupervisorOptions) {}

  private ensure(): Promise<Reply> {
    if (this.ready) return this.ready
    if (this.child && !this.childExited) return this.handshake(this.generation)
    const generation = ++this.generation
    this.childExited = false; this.instanceId = ''; this.stopOperation = undefined; this.recoveredInstanceId = ''; this.lifecycleInstanceId = ''
    const env: NodeJS.ProcessEnv = {}
    for (const key of ['PATH', 'Path', 'SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'USERNAME', 'SESSIONNAME', 'PROCESSOR_ARCHITECTURE', 'AID_WECOM_SERVER_URL', 'AID_WECOM_SERVER_TOKEN']) if (process.env[key] !== undefined) env[key] = process.env[key]
    env.AIDWORK_RUNTIME_HOME = this.options.home
    if (this.options.supervisor === 'runtime_app') env.AIDWORK_RUNTIME_CLEAN_GENERATION = '1'
    const child = (this.options.spawnChild ?? spawn)(this.options.nodeExecutable,
      [this.options.hostEntry, `--supervisor=${this.options.supervisor}`, ...(this.options.screenCapture ? ['--screen-capture=1'] : []),
        ...(this.options.supervisor === 'runtime_app' && this.options.onDesktopOccupancy ? ['--desktop-occupancy=1'] : []),
        ...(this.options.supervisor === 'runtime_app' && this.options.runtimeProductVersion
          ? [`--runtime-product-version=${this.options.runtimeProductVersion}`] : [])],
      { env, shell: false, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe', 'ipc'] })
    this.child = child
    let occupancySequence = 0
    // Consume diagnostics without retaining package paths, pairing data or arbitrary logs.
    child.stdout?.resume(); child.stderr?.resume()
    this.exited = new Promise(resolve => child.once('exit', code => {
      this.childExited = true
      const wasReady = !!this.instanceId
      this.instanceId = ''; this.ready = undefined
      this.failPending('Runtime进程已退出，操作结果需核对')
      this.platformPending.clear(); child.stdout?.destroy(); child.stderr?.destroy()
      if (child.connected) child.disconnect()
      if (wasReady) this.options.onDisconnect()
      resolve(code)
    }))
    child.once('error', () => {
      this.failPending('Runtime无法启动，请核对安装资源'); this.ready = undefined; this.childExited = true
      if (occupancySequence) this.options.onDesktopOccupancy?.(false)
    })
    child.on('disconnect', () => {
      this.failPending('Runtime管理连接已断开，操作结果需核对')
      const wasReady = !!this.instanceId
      this.instanceId = ''; this.ready = undefined
      if (wasReady) this.options.onDisconnect()
    })
    child.on('message', message => {
      if (generation !== this.generation || this.childExited) return
      if (object(message) && message.kind === 'runtime_desktop_occupancy') {
        if (this.options.supervisor !== 'runtime_app' || !child.connected || !this.instanceId || message.instance_id !== this.instanceId
          || Object.keys(message).sort().join(',') !== 'instance_id,kind,occupied,sequence,version' || message.version !== 1
          || !Number.isSafeInteger(message.sequence) || Number(message.sequence) <= occupancySequence
          || typeof message.occupied !== 'boolean') return
        occupancySequence = Number(message.sequence)
        this.options.onDesktopOccupancy?.(message.occupied)
        return
      }
      if (object(message) && message.kind === 'runtime_lifecycle') {
        if (Object.keys(message).sort().join(',') === 'idle_exit,instance_id,kind,version' && message.idle_exit === true && message.version === 1 && typeof message.instance_id === 'string' && message.instance_id) this.lifecycleInstanceId = message.instance_id
        return
      }
      if (object(message) && message.kind === 'runtime_recovery') {
        if (Object.keys(message).sort().join(',') === 'instance_id,kind,processes_stopped' && typeof message.instance_id === 'string' && message.instance_id && message.processes_stopped === true) this.recoveredInstanceId = message.instance_id
        return
      }
      if (object(message) && message.kind === 'runtime_platform_request') { void this.platformRequest(message, child, generation); return }
      if (object(message) && message.event === 'runtime_screen') {
        // Host→Main 画面帧（契约 2.25）：校验后交给 onScreenFrame（C 轮接采集窗口），收到不了的忽略。
        // 私有帧不受管理通道 4096 字符限制，SDP 与地址候选按帧转发
        const frame = parseRuntimeScreenHostFrame(message)
        if (frame && generation === this.generation && !this.childExited) this.options.onScreenFrame?.(frame)
        return
      }
      if (object(message) && message.event === 'state_changed') { this.options.onEvent(message); return }
      if (!object(message) || typeof message.request_id !== 'string') return
      const pending = this.pending.get(message.request_id)
      if (!pending) return
      if (pending.shutdownInstance !== undefined) {
        if (message.kind !== 'runtime_shutdown_response' || Object.keys(message).sort().join(',') !== 'code,error,instance_id,kind,method,request_id,result'
          || message.instance_id !== pending.shutdownInstance || message.method !== 'runtime.shutdown'
          || (message.code === 0 && (!object(message.result) || Object.keys(message.result).join(',') !== 'closed' || message.result.closed !== true))) return
      } else if (pending.connectionInstance !== undefined) {
        if (message.kind !== 'runtime_connection_response' || message.version !== 1 || Object.keys(message).sort().join(',') !== 'code,error,instance_id,kind,method,request_id,result,version'
          || message.instance_id !== pending.connectionInstance || message.method !== 'runtime.connection' || message.code === 0 && !validRecoveryInspection(message.result)) return
      } else if (message.kind === 'runtime_shutdown_response' || message.kind === 'runtime_connection_response') return
      this.pending.delete(message.request_id); clearTimeout(pending.timer)
      if (message.method !== pending.method || !Number.isSafeInteger(message.code) || Number(message.code) < 0 || typeof message.error !== 'string' || !Object.hasOwn(message, 'result')
        || (message.code === 0 ? message.error !== '' : !message.error || message.result !== null)) { pending.reject(new Error('Runtime管理回复格式不兼容')); return }
      pending.resolve(message as unknown as Reply)
    })
    return this.handshake(generation)
  }

  private handshake(generation: number): Promise<Reply> {
    this.ready = this.send('describe', {}).then(reply => {
      if (generation === this.generation && reply.code === 0) {
        if (!object(reply.result) || reply.result.api_major !== 1 || typeof reply.result.instance_id !== 'string' || !reply.result.instance_id) throw new Error('Runtime管理版本不兼容')
        this.instanceId = reply.result.instance_id
      }
      return reply
    }).catch(error => { if (generation === this.generation) this.ready = undefined; throw error })
    return this.ready
  }

  private send(method: string, params: Record<string, string>, shutdown = false): Promise<Reply> {
    const child = this.child
    if (!child?.connected || this.childExited) return Promise.reject(new Error('Runtime管理连接不可用'))
    const id = randomUUID()
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('Runtime管理请求超时，操作结果尚未确认')) }, this.options.requestTimeoutMs ?? 120_000)
      this.pending.set(id, { method, ...(shutdown ? { shutdownInstance: this.instanceId } : {}), resolve, reject, timer })
      child.send(shutdown ? { kind: 'runtime_shutdown_request', request_id: id, instance_id: this.instanceId } : { request_id: id, method, params }, error => {
        if (!error) return
        const item = this.pending.get(id)
        if (item) { clearTimeout(item.timer); this.pending.delete(id); item.reject(new Error('Runtime管理连接已断开')) }
      })
    })
  }

  async request(value: unknown, signal?: AbortSignal): Promise<Reply> {
    const request = parseRuntimeRequest(value)
    signal?.throwIfAborted()
    if (!this.accepting) throw new Error('Runtime正在退出，请等待执行收尾')
    const startup = await this.ensure()
    signal?.throwIfAborted()
    if (!this.accepting) throw new Error('Runtime正在退出，请等待执行收尾')
    if (startup.code !== 0) return { ...startup, request_id: request.request_id, method: request.method }
    // Main can enter a local connection transaction while this request waits
    // for the trusted child handshake. Reapply its admission decision at send.
    this.options.beforeManagementRequest?.(request.method)
    const reply = await this.send(request.method, request.params)
    if (request.method === 'start' && reply.code === 0) this.stopOperation = undefined
    return { ...reply, request_id: request.request_id }
  }

  private async platformRequest(raw: Record<string, unknown>, child: ChildProcess, generation: number): Promise<void> {
    if (typeof raw.id !== 'string' || !raw.id || raw.id.length > 200 || this.platformPending.has(raw.id)) return
    const id = raw.id
    this.platformPending.add(id)
    let response: RuntimePlatformResponse
    try {
      if (Object.keys(raw).sort().join(',') !== 'id,kind,method,params' || raw.method !== 'takeSelectedPackage' || !object(raw.params)
        || Object.keys(raw.params).sort().join(',') !== 'instance_id,request_key,selection_ref'
        || !this.instanceId || raw.params.instance_id !== this.instanceId
        || ['instance_id', 'request_key', 'selection_ref'].some(key => typeof (raw.params as Record<string, unknown>)[key] !== 'string' || !(raw.params as Record<string, string>)[key])) throw new Error('选包引用已失效')
      const result = await this.options.takeSelectedPackage(raw.params as unknown as RuntimePlatformRequest['params'])
      response = { kind: 'runtime_platform_response', id, code: 0, error: '', result }
    } catch { response = { kind: 'runtime_platform_response', id, code: 7, error: '选包引用已失效或文件改变，请重新选择', result: null } }
    finally { this.platformPending.delete(id) }
    if (generation === this.generation && !this.childExited && child.connected) child.send(response, () => {})
  }

  private failPending(message: string): void {
    for (const item of this.pending.values()) { clearTimeout(item.timer); item.reject(new Error(message)) }
    this.pending.clear()
  }

  /** 采集窗口（C 轮接线）→ Host 的画面帧转发：统一校验，非法帧丢弃；Host 未连接时返回 false */
  sendScreenFrame(frame: unknown): boolean {
    const parsed = parseRuntimeScreenPageFrame(frame)
    const child = this.child
    if (!parsed || !child?.connected || this.childExited) return false
    child.send(parsed, () => {})
    return true
  }

  suspend(value: boolean): void { this.accepting = !value }
  async recoveryManagementRequest(method: string, params: Record<string, string>): Promise<Reply> {
    const request = parseRuntimeRequest({ request_id: randomUUID(), method, params })
    const ready = await this.ensure()
    return ready.code === 0 ? this.send(request.method, request.params) : ready
  }
  async connectionInspection(action: 'diagnose' | 'prepare_preserve' | 'prepare_new' | 'prepare_reboot' | 'pairing_ready'): Promise<RecoveryInspection> {
    if (typeof action !== 'string' || !['diagnose', 'prepare_preserve', 'prepare_new', 'prepare_reboot', 'pairing_ready'].includes(action)) throw new Error('连接恢复操作无效')
    if (this.options.supervisor !== 'runtime_app') throw new Error('当前产品不支持连接恢复')
    const ready = await this.ensure()
    if (ready.code !== 0 || !this.instanceId || !this.child?.connected || this.childExited) throw new Error('管理连接未建立')
    const id = randomUUID(); const instance = this.instanceId
    const reply = await new Promise<Reply>((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('连接检查未完成')) }, action === 'pairing_ready' ? 15_000 : 120_000)
      this.pending.set(id, { method: 'runtime.connection', connectionInstance: instance, resolve, reject, timer })
      this.child!.send({ kind: 'runtime_connection_request', version: 1, request_id: id, instance_id: instance, action }, error => {
        if (!error) return
        const pending = this.pending.get(id); if (pending) { clearTimeout(pending.timer); this.pending.delete(id); reject(new Error('管理连接已断开')) }
      })
    })
    if (reply.code !== 0 || !validRecoveryInspection(reply.result)) throw new Error('连接检查被拒绝，请按当前执行状态处理')
    return reply.result
  }
  async closeForConnectionRecovery(): Promise<void> {
    if (!this.instanceId || this.lifecycleInstanceId !== this.instanceId) throw new Error('当前实例不支持安全连接恢复')
    const closed = await this.send('runtime.shutdown', {}, true)
    if (closed.code !== 0 || !object(closed.result) || closed.result.closed !== true) throw new Error('当前实例尚未安全退出')
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      const exit = await Promise.race([this.exited, new Promise<never>((_, reject) => { timer = setTimeout(() => reject(new Error('当前实例退出未确认')), 15000) })])
      if (exit !== 0 || !this.childExited) throw new Error('当前实例退出未确认')
    } finally { clearTimeout(timer) }
  }

  /** Explicit clean replacement only; this exact child was launched by this supervisor.
   * Historical journals never decide whether a new identity can be installed. */
  async exitForReplacement(): Promise<void> {
    this.accepting = false
    if (!this.child || this.childExited) return
    const child = this.child
    if (process.platform === 'win32') {
      if (!child.pid || !process.env.SystemRoot) throw new Error('无法确认本产品执行进程，请检查系统进程权限')
      const executable = path.join(process.env.SystemRoot, 'System32', 'taskkill.exe')
      await new Promise<void>((resolve, reject) => execFile(executable, ['/PID', String(child.pid), '/T', '/F'],
        { windowsHide: true, timeout: 15_000 }, error => {
          if (error && !this.childExited) reject(new Error('本产品旧执行进程无法停止，请检查当前用户进程权限'))
          else resolve()
        }))
    } else child.kill('SIGKILL')
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      await Promise.race([this.exited, new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('本产品旧执行进程退出未确认')), 15_000)
      })])
    } finally { clearTimeout(timer) }
    if (!this.childExited) throw new Error('本产品旧执行进程退出未确认')
  }

  async stopAndExit(drainTimeoutMs?: number, beforeStop?: (state: Record<string, unknown>) => Promise<void>): Promise<void> {
    this.accepting = false
    let confirmed = false
    try {
      if (!this.child || this.childExited) { await beforeStop?.({ state: 'stopped' }); confirmed = true; return }
      const startup = await this.ready
      if (startup?.code === 0) {
        let idleClosed = false
        if (beforeStop || this.lifecycleInstanceId === this.instanceId) {
          const snapshot = await this.send('getState', {})
          if (snapshot.code !== 0 || !object(snapshot.result) || snapshot.result.instance_id !== this.instanceId) throw new Error('Runtime升级状态未确认')
          await beforeStop?.(snapshot.result)
          if (this.lifecycleInstanceId === this.instanceId && ['stopped', 'reconciling', 'blocked'].includes(String(snapshot.result.state))) {
            const closed = await this.send('runtime.shutdown', {}, true)
            if (closed.code === 0 && object(closed.result) && closed.result.closed === true) idleClosed = true
            else if (closed.code !== 11) throw new Error('Runtime退出结果未确认')
          }
        }
        if (!idleClosed) {
          if (!this.stopOperation) {
            const stop = await this.send('stop', { request_key: randomUUID() })
            if (stop.code !== 0 || !object(stop.result) || typeof stop.result.operation_id !== 'string') throw new Error('Runtime停止请求未确认')
            this.stopOperation = stop.result.operation_id
          }
          const deadline = Date.now() + (drainTimeoutMs ?? this.options.drainTimeoutMs ?? 30_000)
          for (;;) {
            const operation = await this.send('operations.get', { operation_id: this.stopOperation })
            if (operation.code !== 0 || !object(operation.result)) throw new Error('Runtime停止结果未确认')
            if (operation.result.status === 'succeeded') break
            if (operation.result.status !== 'running') {
              // Terminal operations remain historical facts; a later explicit exit may request a fresh stop check.
              this.stopOperation = undefined
              throw new Error('Runtime仍在收尾或需要核对，暂不能退出或更新')
            }
            if (Date.now() >= deadline) throw new Error('Runtime仍在收尾或需要核对，暂不能退出或更新')
            await new Promise(resolve => setTimeout(resolve, 100))
          }
          const state = await this.send('getState', {})
          if (state.code !== 0 || !object(state.result) || state.result.instance_id !== this.instanceId || state.result.state !== 'stopped') throw new Error('Runtime尚未安全停止')
          if (this.child.connected) this.child.disconnect()
        }
      }
      let timer: ReturnType<typeof setTimeout> | undefined
      try {
        await Promise.race([this.exited, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Runtime进程退出尚未确认')), 15_000) })])
        confirmed = true
      } finally { clearTimeout(timer) }
    } finally { this.accepting = !confirmed }
  }
}
