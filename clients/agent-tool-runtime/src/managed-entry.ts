/** Trusted direct Node child entry for H3; no TCP listener or CLI side effects. */
import { randomUUID } from 'node:crypto'
import { ManagementError, validSelectedOnlineRelease, type RuntimeHost, type RuntimePlatform, type RuntimePlatformResponse } from '@aid/local-tool-host-core'
import { openRuntimeHost, type RuntimeScreenIpc } from './runtimeHost.js'
import { runtimeHomeDir } from './config.js'
import { inspectConnectionRecovery, type RecoveryAction } from './connectionRecoveryInspection.js'

export interface ManagementIpc {
  send(message: Record<string, unknown>, delivered?: () => void): void
  close?(): void
  onMessage(listener: (message: unknown) => void): void
  onDisconnect(listener: () => void): void
}

/** 受管画面通道（契约 2.25）：Host↔Main 的 runtime_screen 私有帧。SDP 与地址候选走这条
 *  私有帧，不受管理通道 4096 字符限制；私有帧带固定键集合校验，不进 H1 管理解析。 */
export interface ScreenShellChannel extends RuntimeScreenIpc {
  /** 校验并分发一条 Main→Host 的画面帧（采集页消息或窗口崩溃通知）；返回是否为本通道的帧 */
  handleFrame(frame: unknown): boolean
}

export function createScreenShellChannel(channel: ManagementIpc): ScreenShellChannel {
  const shellMessages = new Set<(sessionId: string, message: unknown) => void>()
  const crashes = new Set<(sessionId: string) => void>()
  return {
    open({ sessionId, stunUrls }) { channel.send({ event: 'runtime_screen', version: 1, action: 'open', session_id: sessionId, stun_urls: [...stunUrls] }) },
    send(sessionId, message) { channel.send({ event: 'runtime_screen', version: 1, action: 'send', session_id: sessionId, message }) },
    close(sessionId) { channel.send({ event: 'runtime_screen', version: 1, action: 'close', session_id: sessionId }) },
    onShellMessage(listener) { shellMessages.add(listener) },
    onWindowCrashed(listener) { crashes.add(listener) },
    handleFrame(frame) {
      if (!frame || typeof frame !== 'object' || Array.isArray(frame)) return false
      const value = frame as Record<string, unknown>
      if (value.event !== 'runtime_screen' || value.version !== 1 || typeof value.session_id !== 'string'
        || !value.session_id || value.session_id.length > 200) return false
      if (value.kind === 'window-crashed') { for (const listener of crashes) listener(value.session_id); return true }
      // FromPageMessage 形态（kind + 字段平铺）：字段类型由画面会话逐条校验，不认识的 kind 忽略
      const { event: _event, version: _version, session_id, ...message } = value
      if (typeof message.kind !== 'string') return false
      for (const listener of shellMessages) listener(session_id, message)
      return true
    },
  }
}

export function attachManagementIpc(host: RuntimeHost, channel: ManagementIpc, screen?: ScreenShellChannel): void {
  let disconnected = false
  let closing = false
  const send = (message: Record<string, unknown>) => {
    if (!disconnected) channel.send(message)
  }
  const unsubscribe = host.observe(send)
  channel.onMessage(message => {
    const frame = message as Record<string, unknown> | null
    // 私有画面帧（契约 2.25）不进 H1 管理解析；Main→Host 方向由画面通道分发
    if (frame?.event === 'runtime_screen') { screen?.handleFrame(message); return }
    if (frame?.kind === 'runtime_connection_request') {
      if (frame.version !== 1 || Object.keys(frame).sort().join(',') !== 'action,instance_id,kind,request_id,version'
        || frame.instance_id !== host.instanceId || typeof frame.request_id !== 'string' || !frame.request_id || frame.request_id.length > 200
        || typeof frame.action !== 'string' || !['diagnose', 'prepare_preserve', 'prepare_new', 'prepare_reboot', 'pairing_ready'].includes(frame.action) || disconnected || closing) return
      closing = true
      void inspectConnectionRecovery(host, runtimeHomeDir(), process.execPath, frame.action as RecoveryAction).then(result => {
        send({ kind: 'runtime_connection_response', version: 1, request_id: frame.request_id, instance_id: host.instanceId, method: 'runtime.connection', code: 0, error: '', result })
      }).catch(() => {
        send({ kind: 'runtime_connection_response', version: 1, request_id: frame.request_id, instance_id: host.instanceId, method: 'runtime.connection', code: 11, error: '连接检查未完成，请停止当前执行或按系统提示修复后重试', result: null })
      }).finally(() => { closing = false })
      return
    }
    if (frame?.kind === 'runtime_shutdown_request') {
      if (!frame || Object.keys(frame).sort().join(',') !== 'instance_id,kind,request_id'
        || frame.instance_id !== host.instanceId || typeof frame.request_id !== 'string' || !frame.request_id || frame.request_id.length > 200) return
      if (disconnected || closing) return
      closing = true
      void host.dispose().then(() => {
        channel.send({ kind: 'runtime_shutdown_response', request_id: frame.request_id, instance_id: host.instanceId,
          method: 'runtime.shutdown', code: 0, error: '', result: { closed: true } }, () => channel.close?.())
      }).catch(() => {
        closing = false
        send({ kind: 'runtime_shutdown_response', request_id: frame.request_id, instance_id: host.instanceId,
          method: 'runtime.shutdown', code: 11, error: '当前进程仍有执行需要收尾', result: null })
      })
      return
    }
    if ((message as { kind?: unknown } | null)?.kind === 'runtime_platform_response') return
    if (!disconnected) void host.request(message).then(send).catch(() => {
      console.error('受管Runtime管理请求未完成，需核对')
    })
  })
  channel.onDisconnect(() => {
    if (disconnected) return
    disconnected = true
    unsubscribe()
    // The same queue closes admission and drains accepted work, including result delivery.
    void (async () => {
      await host.request({ request_id: 'parent-disconnect', method: 'stop', params: { request_key: randomUUID() } })
      await host.dispose()
    })().catch(() => { console.error('受管Runtime停止事实尚需核对，保留实例保护') })
  })
}

function readRuntimeProductVersion(args: string[]): string | undefined {
  const prefix = '--runtime-product-version='
  const version = args.find(arg => arg.startsWith(prefix))?.slice(prefix.length)
  if (version && version === version.trim() && /^(?:0|[1-9][0-9]{0,15})(?:\.(?:0|[1-9][0-9]{0,15})){2}$/.test(version)
    && version.split('.').every(part => Number.isSafeInteger(Number(part)))) return version
}

async function main(): Promise<void> {
  if (!process.send) throw new Error('受管Runtime需要直属父进程私有IPC')
  // H3 launches this entry with its fixed Node executable and trusted home environment.
  // Runtime never accepts executable/home paths through renderer management messages.
  const supervisor = process.argv.includes('--supervisor=desktop') ? 'desktop' : 'runtime_app'
  const runtimeProductVersion = supervisor === 'runtime_app' && process.argv.includes('--supervisor=runtime_app')
    ? readRuntimeProductVersion(process.argv) : undefined
  const messages = new Set<(message: unknown) => void>()
  const disconnects = new Set<() => void>()
  const channel: ManagementIpc = {
    send(message, delivered) { if (process.connected) process.send!(message, error => { if (error) console.error('Runtime管理IPC发送失败'); else delivered?.() }) },
    close() { if (process.connected) process.disconnect() },
    onMessage(listener) { messages.add(listener) },
    onDisconnect(listener) { disconnects.add(listener) },
  }
  // 契约 2.25：壳在 spawn 参数里声明采集窗口能力；CLI 路径不传、不上报画面能力
  const screen = process.argv.includes('--screen-capture=1') ? createScreenShellChannel(channel) : undefined
  const platform = createRuntimePlatformIpc(channel)
  const describes: Record<string, unknown>[] = []
  let host: RuntimeHost | undefined
  let failure: ManagementError | undefined
  let failureTimer: NodeJS.Timeout | undefined
  let connected = true
  let desktopOccupancySequence = 0
  const onDesktopOccupancy = supervisor === 'runtime_app' && process.argv.includes('--desktop-occupancy=1')
    ? (occupied: boolean) => {
      if (host) channel.send({ kind: 'runtime_desktop_occupancy', version: 1, instance_id: host.instanceId,
        sequence: ++desktopOccupancySequence, occupied })
    } : undefined
  const failHandshake = (request: Record<string, unknown>) => {
    clearTimeout(failureTimer)
    const response = { request_id: request.request_id, method: 'describe', code: failure!.code, error: failure!.message, result: null }
    process.send!(response, () => { process.disconnect(); process.exitCode = 1 })
  }
  // Listen before lease/DPAPI initialization: even an early conflict answers the parent's
  // real describe request through the existing H1 failure shape.
  process.on('message', message => {
    const frame = message as Record<string, unknown> | null
    if (frame?.kind === 'runtime_platform_response') { for (const listener of messages) listener(message); return }
    if (host) { for (const listener of messages) listener(message); return }
    if (frame?.method === 'describe' && typeof frame.request_id === 'string' && frame.request_id
      && frame.params && typeof frame.params === 'object' && !Array.isArray(frame.params) && Object.keys(frame.params).length === 0) {
      if (failure) failHandshake(frame)
      else if (describes.length < 16) describes.push(frame)
    } else if (typeof frame?.request_id === 'string' && typeof frame.method === 'string') {
      channel.send({ request_id: frame.request_id, method: frame.method, code: 4, error: 'Runtime尚未完成启动握手', result: null })
    }
  })
  process.once('disconnect', () => { connected = false; for (const listener of disconnects) listener() })
  try {
    host = await openRuntimeHost({ nodeExecutable: process.execPath, supervisor, platform, runtimeProductVersion,
      cleanGeneration: supervisor === 'runtime_app' && process.env.AIDWORK_RUNTIME_CLEAN_GENERATION === '1',
      ...(screen ? { screen } : {}), ...(onDesktopOccupancy ? { onDesktopOccupancy } : {}) })
    attachManagementIpc(host, channel, screen)
    channel.send({ kind: 'runtime_lifecycle', instance_id: host.instanceId, idle_exit: true, version: 1 })
    if (host.recoveredAfterInterruption) channel.send({ kind: 'runtime_recovery', instance_id: host.instanceId, processes_stopped: true })
    if (!connected) { await host.dispose(); return }
    for (const request of describes) for (const listener of messages) listener(request)
  } catch (error) {
    failure = error instanceof ManagementError ? error : new ManagementError(11, '受管Runtime启动失败，需核对本机配置')
    if (!connected) { process.exitCode = 1; return }
    if (describes.length) failHandshake(describes[0]!)
    else failureTimer = setTimeout(() => { if (process.connected) process.disconnect(); process.exitCode = 1 }, 30_000)
  }
}

/** Platform frames are private Main replies, never routed to the H1 management parser. */
export function createRuntimePlatformIpc(channel: ManagementIpc, timeoutMs = 30_000): RuntimePlatform {
  const pending = new Map<string, { resolve: (value: import('@aid/local-tool-host-core').SelectedPackageSnapshot) => void; reject: (error: Error) => void; timer: NodeJS.Timeout }>()
  let connected = true
  channel.onMessage(value => {
    const response = value as RuntimePlatformResponse | null
    if (response?.kind !== 'runtime_platform_response' || typeof response.id !== 'string') return
    const item = pending.get(response.id)
    if (!item) return
    pending.delete(response.id); clearTimeout(item.timer)
    if (!Number.isInteger(response.code) || typeof response.error !== 'string'
      || (response.code === 0 ? response.error !== '' : response.code < 1 || !response.error || response.result !== null)) {
      item.reject(new ManagementError(11, '本机文件选择通道返回无效')); return
    }
    if (response.code !== 0) { item.reject(new ManagementError(response.code, response.error)); return }
    const snapshot = response.result
    if (!snapshot || typeof snapshot.staged_path !== 'string' || !snapshot.staged_path || !Number.isSafeInteger(snapshot.size)
      || snapshot.size < 1 || typeof snapshot.sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(snapshot.sha256)
      || (snapshot.online_release !== undefined && !validSelectedOnlineRelease(snapshot.online_release))) {
      item.reject(new ManagementError(11, '本机文件选择快照无效')); return
    }
    item.resolve(snapshot)
  })
  channel.onDisconnect(() => {
    connected = false
    for (const item of pending.values()) { clearTimeout(item.timer); item.reject(new ManagementError(11, '本机文件选择通道已断开')) }
    pending.clear()
  })
  return { takeSelectedPackage(params) {
    if (!connected) return Promise.reject(new ManagementError(11, '本机文件选择通道已断开'))
    return new Promise((resolve, reject) => {
      const id = randomUUID()
      const timer = setTimeout(() => { pending.delete(id); reject(new ManagementError(7, '本机文件选择等待超时，请重新选择')) }, timeoutMs)
      pending.set(id, { resolve, reject, timer })
      try { channel.send({ kind: 'runtime_platform_request', id, method: 'takeSelectedPackage', params }) }
      catch { pending.delete(id); clearTimeout(timer); reject(new ManagementError(11, '本机文件选择请求未发送')) }
    })
  } }
}

if (process.argv[1]?.replace(/\\/g, '/').endsWith('/managed-entry.js')) {
  void main().catch(() => { console.error('受管Runtime启动失败，请检查实例冲突、配置和系统保护'); process.exitCode = 1 })
}
