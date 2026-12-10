import { recoveryObservation } from './recoveryObservation.js'
import { closeSync, existsSync, fstatSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, readSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { randomBytes, randomUUID } from 'node:crypto'
import { ApiClient, ApiError, NetworkError } from './apiClient.js'
import { registrationBlocksExecution } from './connectionRegistration.js'
import {
  deviceCapabilities,
  loadConfig,
  machineFingerprint,
  PLATFORM,
  resolveProviderEntries,
  RUNTIME_VERSION,
  runtimeHomeDir,
} from './config.js'
import { loadDeviceToken } from './credentials.js'
import { checkDesktopInteractive, type DesktopCheckResult } from './desktopCheck.js'
import { deriveResourceKey } from './desktopLock.js'
import { PollLoop } from './pollLoop.js'
import { inspectWecomToolSchemas, ProviderCheckError, ProviderSet } from './providerManager.js'
import { ResultOutbox, resultOutboxDir } from './resultOutbox.js'
import { dpapiProtect, dpapiUnprotect } from './dpapi.js'
import { logInfo } from './log.js'
import { readdirSync } from 'node:fs'


import { ManagementError, RuntimeHost, PACKAGE_LIMITS, sha256, type ActiveExecution, type ConnectionStatus,
  type HostAdapter, type PublisherTrust, type RecentExecution, type RuntimePlatform } from '@aid/local-tool-host-core'
import { PluginStore } from '@aid/local-tool-host-core/plugins/store'
import { ScreenSessionController, type ScreenShellPort, type ScreenSummary } from '@aid/local-tool-host-core/screen/session'
import type { FromPageMessage } from '@aid/local-tool-host-core/screen/messages'
import { ScreenSignalingClient, ScreenTransportError, type ScreenTransport } from '@aid/local-tool-host-core/screen/signaling'
import { localAddresses, resolveHost } from '@aid/local-tool-host-core/screen/hostNetwork'
import { readLocalPorts } from '@aid/local-tool-host-core/screen/localPorts'
import { createCpuBusyReader } from '@aid/local-tool-host-core/screen/cpuUsage'
import { SCREEN_SESSION_PATH, SCREEN_STREAM_CAPABILITY, SCREEN_STREAM_VERSION, type PortProtocol } from '@aid/local-tool-host-core/screen/protocol'
import { configureRuntimeHome, type RuntimeConfig } from './config.js'
import { join } from 'node:path'
import { dirname, posix, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { atomicWrite, recoverPairing } from './pairingStore.js'
import { assertNoLegacyRuntimeProcess } from './legacyProcessCheck.js'
import { probePlugin } from './pluginProbe.js'
import { loadPackagedTrust, providerIdsOfTrust } from './productTrust.js'
import { hasJournalCompletionProof } from '@aid/local-tool-host-core/legacy/completionProof'
import { hasSessionCompletion } from './sessionTasks/completionProof.js'
import { ProcessSupervision } from './processSupervision.js'
import { resumeConnectionRecovery, recoverManagementRepairExecution } from './connectionRecoveryStore.js'
import { connectionFailure } from './connectionDiagnosis.js'
import { recordFreshConnectionEpoch } from './connectionRecoveryResources.js'
import { getProviderManifest, assembleStoreManifests, setManifestOverride, weixinV2Manifest } from './providers.js'
import { weixinMarketingProviderCall } from './weixinMarketingBridge.js'
import { prepareWeixinHostService, supportsWeixinHostServices, WEIXIN_HOST_SERVICES } from './weixinHostServices.js'

function providerEnvironment(): Record<string, string> {
  const env: Record<string, string> = {}
  for (const key of ['PATH','Path','SystemRoot','WINDIR','COMSPEC','PATHEXT','TEMP','TMP','APPDATA','LOCALAPPDATA','USERPROFILE','USERNAME','SESSIONNAME','PROCESSOR_ARCHITECTURE']) {
    if (process.env[key] !== undefined) env[key] = process.env[key]!
  }
  return env
}

/** 受管画面通道（契约 2.25）：一个对象同时承担 Host→Main 的 shell 端口与 Main→Host 的帧入口 */
export interface RuntimeScreenIpc extends ScreenShellPort {
  /** Main→Host：采集页消息（kind + 字段平铺；字段类型由画面会话逐条校验） */
  onShellMessage(listener: (sessionId: string, message: unknown) => void): void
  /** Main→Host：采集窗口渲染进程异常退出 */
  onWindowCrashed(listener: (sessionId: string) => void): void
}

/** 画面接口的错误分类（设计 5.4）：503 SCREEN_STREAM_BUSY→busy、409 SCREEN_SESSION_ENDED→ended、
 *  404→not_found、其余 ApiError→rejected、网络错误→network。鉴权失败同样归为被拒：
 *  画面这一路不能触发设备撤销停机（设计 4.4） */
export function classifyScreenTransportError(error: unknown): ScreenTransportError {
  if (error instanceof ScreenTransportError) return error
  if (error instanceof ApiError) {
    if (error.status === 503 && error.code === 'SCREEN_STREAM_BUSY') return new ScreenTransportError('busy')
    if (error.status === 409 && error.code === 'SCREEN_SESSION_ENDED') return new ScreenTransportError('ended')
    if (error.status === 404) return new ScreenTransportError('not_found')
    return new ScreenTransportError('rejected')
  }
  if (error instanceof NetworkError) return new ScreenTransportError('network')
  return new ScreenTransportError('rejected')
}

/** ApiClient 的两个画面方法 → core 的画面传输层（错误在此分类） */
export function screenTransport(api: Pick<ApiClient, 'postScreenSession' | 'postScreenSignal'>): ScreenTransport {
  return {
    post: async (path, body) => {
      const params = body as Record<string, unknown>
      try {
        if (path === SCREEN_SESSION_PATH) return await api.postScreenSession(String(params['session_id']), Number(params['after_seq']))
        return await api.postScreenSignal(String(params['session_id']), String(params['type']), params['payload'])
      } catch (error) { throw classifyScreenTransportError(error) }
    },
  }
}

/** 管理界面刷新的对比键（契约 2.25）：可见状态变化才触发刷新；renewing 状态纳入没有续期的
 *  秒数，使快照逐秒刷新、横幅秒数跳动；其余状态的秒级读数不触发 */
export function screenSummaryKey(summary: ScreenSummary | null): string {
  if (!summary) return ''
  const seconds = summary.state === 'renewing' ? `|${summary.secondsSinceRenewal ?? 0}` : ''
  return `${summary.sessionId}|${summary.state}|${summary.degraded}${seconds}`
}

/** 契约 2.25：画面端口装配——把传输层、壳通道与本机证据端口接到 core 的画面会话控制器。
 *  LegacyExecution.beginScreen 与测试共用同一装配；controller 内的异常全部自行消化。
 *  desktopInteractive 缺省用现有的锁屏检测；测试注入固定结果或错误 */
export function assembleScreenPorts(transport: ScreenTransport, shell: RuntimeScreenIpc, deps: {
  taskRunning: () => boolean
  desktopInteractive?: () => Promise<DesktopCheckResult>
  pairedServer?: string
}): ScreenSessionController {
  // 同机判定的端口表查询（netstat 约 30ms）按端口逐个问：UDP/TCP 各缓存约 250ms 的结果
  const portTables = new Map<PortProtocol, { at: number; ok: boolean; ports: Set<number> }>()
  const controller = new ScreenSessionController({
    signaling: new ScreenSignalingClient(transport),
    shell,
    network: { localAddresses: () => localAddresses(), resolveHost },
    isLocalPort: async (port, protocol) => {
      if (process.platform !== 'win32') return null
      const cached = portTables.get(protocol)
      if (cached && Date.now() - cached.at < 250) return cached.ok ? cached.ports.has(port) : null
      const table = await readLocalPorts(protocol)
      portTables.set(protocol, { at: Date.now(), ok: table.ok, ports: table.ports })
      return table.ok ? table.ports.has(port) : null
    },
    // 检测失败（带 error）按异常抛出：core 的 checkLock 按「没有变化」处理，不把失败当锁屏
    desktopInteractive: async () => {
      const check = await (deps.desktopInteractive ?? checkDesktopInteractive)()
      if (check.error) throw new Error(check.error)
      return check.interactive
    },
    cpuBusyPercent: createCpuBusyReader(),
    taskRunning: deps.taskRunning,
    stunUrls: [],
    loopbackOrigin: deps.pairedServer,
    // 一行一条 [screen] 日志；字段只有 core 给的白名单（会话编号、状态、计数、毫秒）
    log: (event, fields) => logInfo(`[screen] ${event} ${JSON.stringify(fields)}`),
  })
  // 帧里的消息是未知形状：controller.onShellMessage 首行就按 isRecord 校验并忽略坏消息
  shell.onShellMessage((sessionId, message) => controller.onShellMessage(sessionId, message as FromPageMessage))
  shell.onWindowCrashed(sessionId => controller.windowCrashed(sessionId))
  return controller
}

const executionId = /^[a-z0-9_-]{1,128}$/i
const executionTool = /^[a-z0-9_.:-]{1,128}$/i
function readRecentExecution(file: string, deviceId: string): RecentExecution | null {
  try {
    const stat = lstatSync(file)
    if (!stat.isFile() || stat.size > 4096) return null
    const stored = JSON.parse(readFileSync(file, 'utf8'))
    const item = stored?.recent
    if (stored?.version !== 1 || stored.device_id !== deviceId || !item
      || typeof item.invocation_id !== 'string' || !executionId.test(item.invocation_id)
      || typeof item.tool_name !== 'string' || !executionTool.test(item.tool_name)
      || typeof item.parallel !== 'boolean' || !Number.isSafeInteger(item.started_at) || item.started_at < 0
      || !Number.isSafeInteger(item.finished_at) || item.finished_at < item.started_at
      || !['succeeded', 'failed', 'cancelled', 'unconfirmed'].includes(item.status)) return null
    const { invocation_id, tool_name, parallel, started_at, finished_at, status } = item
    return { invocation_id, tool_name, parallel, started_at, finished_at, status }
  } catch { return null }
}

export class LegacyExecution implements HostAdapter {
  private pluginStore: PluginStore | null = null
  private pluginsChanged: (() => void) | undefined
  private screenChanged: (() => void) | undefined
  private executionChanged: (() => void) | undefined
  private executionDevice: string | undefined
  private inFlight = new Map<string, ActiveExecution>()
  private recent: RecentExecution | null = null
  executionSummary?: HostAdapter['executionSummary']
  mutatePlugin?: HostAdapter['mutatePlugin']
  preparePluginImport?: HostAdapter['preparePluginImport']
  private loop: PollLoop | null = null
  private providers: ProviderSet | null = null
  private runPromise: Promise<void> | null = null
  private backgroundChecks: { controller: AbortController; done?: Promise<void> } | null = null
  private runFailure: unknown = null
  private stopping = false
  private supervision: ProcessSupervision
  /** 契约 2.25：画面会话装配。start 时创建；注入即代表本形态支持采集窗口（上报画面能力） */
  private screen: { controller: ScreenSessionController; changeTimer: ReturnType<typeof setInterval>; lastSummaryKey: string } | null = null
  constructor(private nodeExecutable: string, private home: string = runtimeHomeDir(), private pluginOptions?: { trust: PublisherTrust[]; platform?: RuntimePlatform }, private cleanGeneration = false, private readonly screenShell?: RuntimeScreenIpc, private readonly onDesktopOccupancy?: (occupied: boolean) => void, private readonly runtimeProductVersion?: string) {
    this.supervision = new ProcessSupervision(home, nodeExecutable)
    if (cleanGeneration) this.executionSummary = () => {
      this.setExecutionDevice(this.device()?.device_id)
      return { active: [...this.inFlight.values()], recent: this.recent }
    }
    if (pluginOptions?.platform) {
      this.preparePluginImport = async (params, context) => {
        const snapshot = await pluginOptions.platform!.takeSelectedPackage({ selection_ref: params.selection_ref!, request_key: params.request_key!, instance_id: context.instance_id })
        if (!Number.isSafeInteger(snapshot.size) || snapshot.size < 1 || snapshot.size > PACKAGE_LIMITS.archive || lstatSync(snapshot.staged_path).isSymbolicLink()) throw new ManagementError(8, '选择的插件文件无效或过大')
        const fd = openSync(snapshot.staged_path, 'r')
        let bytes: Buffer
        try {
          const before = fstatSync(fd)
          if (!before.isFile() || before.size !== snapshot.size) throw new ManagementError(7, '选择的插件文件已变化，请重新选择')
          bytes = Buffer.alloc(snapshot.size)
          let offset = 0
          while (offset < bytes.length) {
            const read = readSync(fd, bytes, offset, bytes.length - offset, null)
            if (!read) throw new ManagementError(7, '选择的插件文件已变化，请重新选择')
            offset += read
          }
          if (readSync(fd, Buffer.alloc(1), 0, 1, null)) throw new ManagementError(7, '选择的插件文件已变化，请重新选择')
          const after = fstatSync(fd)
          if (after.size !== before.size || after.mtimeMs !== before.mtimeMs || bytes.length !== snapshot.size || sha256(bytes) !== snapshot.sha256) throw new ManagementError(7, '选择的插件文件已变化，请重新选择')
        } finally { closeSync(fd) }
        const directory = join(this.home, 'management-imports')
        if (existsSync(directory) && lstatSync(directory).isSymbolicLink()) throw new ManagementError(11, 'Host离线包暂存目录需要核对')
        mkdirSync(directory, { recursive: true })
        const snapshot_id = randomUUID(); const file = join(directory, `${snapshot_id}.zip`)
        writeFileSync(file, bytes, { flag: 'wx', mode: 0o600 })
        const persisted = openSync(file, 'r+'); try { fsyncSync(persisted) } finally { closeSync(persisted) }
        return { snapshot_id, sha256: snapshot.sha256, ...(snapshot.online_release ? { online_release: snapshot.online_release } : {}) }
      }
      this.mutatePlugin = async (method, params, context) => {
        const store = this.pluginStore!
        if (method === 'plugins.import') {
          const prepared = context.prepared_import
          if (!prepared || !/^[0-9a-f-]{36}$/.test(prepared.snapshot_id)) throw new ManagementError(11, '已接单离线包快照缺失，需核对')
          const file = join(this.home, 'management-imports', `${prepared.snapshot_id}.zip`)
          if (lstatSync(file).isSymbolicLink() || lstatSync(file).size > PACKAGE_LIMITS.archive) throw new ManagementError(11, '已接单离线包快照无效，需核对')
          const bytes = readFileSync(file)
          if (sha256(bytes) !== prepared.sha256) throw new ManagementError(11, '已接单离线包快照已变化，需核对')
          await store.import(bytes, prepared.online_release)
        } else if (method === 'plugins.enable') await store.enable(params.installation_id!)
      else if (method === 'plugins.disable') await store.disable(params.installation_id!)
      else if (method === 'plugins.uninstall') await store.uninstall(params.installation_id!)
      else throw new ManagementError(3, '不支持此插件管理动作')
      }
    }
  }
  observePlugins(listener: () => void): void { this.pluginsChanged = listener }
  observeExecution(listener: () => void): void { this.executionChanged = listener }
  private setExecutionDevice(deviceId?: string): void {
    if (this.executionDevice === deviceId) return
    this.executionDevice = deviceId
    this.inFlight.clear()
    this.recent = deviceId ? readRecentExecution(join(this.home, 'execution-summary-v1.json'), deviceId) : null
  }
  observeScreen(listener: () => void): void { this.screenChanged = listener }
  /** host-state 的可选 screen 对象（wire 候选 0.4，snake_case）；无会话返回 null */
  screenSummary(): Record<string, unknown> | null {
    const summary = this.screen?.controller.summary()
    if (!summary) return null
    return { session_id: summary.sessionId, state: summary.state, degraded: summary.degraded,
      started_at: summary.startedAt, seconds_since_renewal: summary.secondsSinceRenewal }
  }
  /** 本机用户停止/拒绝查看（screen.stop）：出画面前按拒绝、出画面后按停止。可重复调用；
   *  对不存在或不匹配的会话编号没有效果 */
  screenStop(sessionId: string): void { this.screen?.controller.reject(sessionId) }
  beforeManagementInit = async () => {
    await resumeConnectionRecovery(this.home, this.nodeExecutable)
    if (process.platform === 'win32' && readdirSync(this.home).length === 0) await recordFreshConnectionEpoch(this.home, this.nodeExecutable)
  }
  pauseForConnectionRecovery(): void {
    this.loop?.stopClaiming()
    this.providers?.stopAdmission()
  }
  plugins() { return this.pluginStore?.list() ?? [] }
  cleanupPluginImports(retained: readonly string[]): void {
    const directory = join(this.home, 'management-imports')
    if (!existsSync(directory)) return
    if (lstatSync(directory).isSymbolicLink()) throw new Error('插件暂存目录需要检查')
    const keep = new Set(retained.map(id => `${id}.zip`))
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.zip$/.test(entry.name) || keep.has(entry.name)) continue
      if (entry.isFile() && !entry.isSymbolicLink()) rmSync(join(directory, entry.name), { force: true })
    }
  }
  async refreshPlugins() { await this.pluginStore?.refresh() }
  async canChangePlugins(method?: string): Promise<boolean> {
    // Management drains these execution lanes before switching a release. Historical
    // journals/outbox stay authoritative, but do not prevent unrelated maintenance.
    return !this.loop && !this.providers && !this.runPromise
  }
  async initialize(): Promise<void> {
    configureRuntimeHome(this.home)
    if (!this.cleanGeneration) await assertNoLegacyRuntimeProcess()
    try { await recoverPairing() } catch { throw new ManagementError(11, '设备配对资料未能恢复，原身份文件和待处理事务已保留') }
    if (this.pluginOptions) {
      const makeStore = () => new PluginStore({ home: this.home, trust: this.pluginOptions!.trust,
        deferStartupChecks: true,
        // 契约 2.20 修订：安装白名单由产品信任配置驱动（trust roots 覆盖的 provider_id
        // 并集）——往信任配置加新 provider 身份即可安装接入，无需改源码；无信任配置的
        // CLI/A1 资产不产生安装权限，PluginStore 维持 FIRST_PARTY_PROVIDERS 默认
        ...(this.pluginOptions!.trust ? { providers: providerIdsOfTrust(this.pluginOptions!.trust) } : {}),
        platform: { platform: process.platform, arch: process.arch, node_version: process.versions.node, node_abi: process.versions.modules, runtime_version: RUNTIME_VERSION },
        probe: (root, manifest, context) => probePlugin(this.nodeExecutable, root, manifest, providerEnvironment(), context),
        onCheckTiming: ({ pluginId, pass, phase, elapsedMs, succeeded, files }) => {
          // Only fixed stages and the allowlisted plugin identity leave the store.
          logInfo(`[runtime-startup-plugin] provider=${pluginId} pass=${pass} phase=${phase} elapsed_ms=${elapsedMs} result=${succeeded ? 'ok' : 'failed'}${files === undefined ? '' : ` files=${files}`}`)
        },
        onChanged: () => this.pluginsChanged?.() })
      try { this.pluginStore = makeStore(); await this.pluginStore.initialize() } catch (error) {
        if (this.cleanGeneration && existsSync(join(this.home, 'plugins')) && !lstatSync(join(this.home, 'plugins')).isSymbolicLink()) {
          // A corrupt plugin inventory is isolated from device connectivity.
          renameSync(join(this.home, 'plugins'), join(this.home, `plugins-invalid-${randomUUID()}`))
          this.pluginStore = makeStore(); await this.pluginStore.initialize()
          return
        }
        if (error instanceof ManagementError) throw error
        throw new ManagementError(11, '插件目录无法初始化，安装记录已保留')
      }
    } else if (existsSync(join(this.home, 'plugins/inventory.json'))) {
      throw new ManagementError(9, '此配置目录含受管插件，需使用具备发布信任配置的Runtime产品')
    }
  }
  onDisposed(): void { compositionOpen = false; configureRuntimeHome(undefined) }
  protect = dpapiProtect
  unprotect = dpapiUnprotect
  executionMarker = (instanceId: string) => this.supervision.marker(instanceId)
  recoverPreviousExecution = async (marker: string) => await this.supervision.recover(marker) || await recoverManagementRepairExecution(this.home, this.nodeExecutable)
  device() {
    const config = loadConfig()
    return config ? { device_id: config.device_id, ...(typeof config.name === 'string' && config.name ? { name: config.name } : {}) } : undefined
  }
  async canReplaceIdentity(): Promise<boolean> {
    const home = runtimeHomeDir()
    if (existsSync(join(home, 'identity-reconciliation.bin'))) throw new ManagementError(11, '旧任务结果待核对；原设备可以继续连接，暂不能更换配对身份')
    if (existsSync(join(home, 'pairing.pending.json'))) return false
    // Historical records without original ACK evidence stay blocked. New known-effect
    // journals can settle only through the proof written before outbox deletion.
    for (const dir of ['result-outbox', 'journal', 'session-tasks']) {
      const location = join(home, dir)
      try {
        const files = existsSync(location) ? readdirSync(location) : []
        const settled = dir === 'journal' ? files.every(file => hasJournalCompletionProof(home, file))
          : dir === 'session-tasks' ? (await Promise.all(files.map(file => hasSessionCompletion(join(location, file), file, { protect: dpapiProtect, unprotect: dpapiUnprotect })))).every(Boolean)
          : files.length === 0
        if (!settled) {
          throw new ManagementError(11, dir === 'result-outbox' ? '旧设备结果尚需确认' : '历史执行事实缺少结案证明')
        }
      } catch (error) {
        if (error instanceof ManagementError) throw error
        throw new ManagementError(11, '历史执行事实无法读取，需核对')
      }
    }
    return true
  }
  async pair(params: { server: string; device_name: string; pairing_code: string }): Promise<void> {
    if (await registrationBlocksExecution(runtimeHomeDir())) throw new ManagementError(11, '新注册尚未完成，请在客户端完成连接配置，不要重复配对')
    let url: URL
    try { url = new URL(params.server) } catch { throw new ManagementError(1, '服务地址无效') }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new ManagementError(1, '服务地址无效')
    const config = loadConfig()
    let result
    try {
      result = await new ApiClient(params.server).pair({ code: params.pairing_code.trim(), name: params.device_name,
        platform: PLATFORM, runtime_version: RUNTIME_VERSION,
        capabilities: deviceCapabilities(this.effectiveConfig(config), false, false, false, false, false, this.storeDeclarations()),
        machine_fingerprint: machineFingerprint() })
    } catch (error) {
      const failure = connectionFailure(error, true)
      throw new ManagementError(failure.category === 'PAIRING_CODE_INVALID' ? 1 : 11, [failure.summary, ...failure.steps].join('。'))
    }
    // 历史 config 可能仍携带已移除的 skills 键：解构丢弃，新配对事务从源头干净
    // （白名单外的键会让存量 pending 在 recoverPairing 被拒，卡住下一次启动）。
    const { skills: _legacySkills, ...carried } = { ...config } as RuntimeConfig & { skills?: unknown }
    const next: RuntimeConfig = { ...carried, server: params.server, device_id: result.device_id, name: params.device_name }
    const pending = join(runtimeHomeDir(), 'pairing.pending.json')
    atomicWrite(pending, JSON.stringify({ config: next, encrypted_token: await dpapiProtect(result.device_token) }))
    await recoverPairing()
  }
  async start(connection: (value: ConnectionStatus) => void, executionEnded: () => void): Promise<void> {
    const started = performance.now()
    if (await registrationBlocksExecution(runtimeHomeDir())) throw new ManagementError(11, '新注册尚未完成，请在客户端完成连接配置；可正常退出')
    await recoverPairing()
    const config = loadConfig()
    if (!config) throw new ManagementError(5, '请先配对设备')
    const server = config.server
    let token: string
    try { token = await loadDeviceToken() } catch { throw new ManagementError(9, '设备凭证不可用，请核对本机身份') }
    const declared = () => this.pluginStore?.declaredPlugins() ?? []
    const plugins = declared()
    const store = this.storeDeclarations(plugins)
    const { manifests: storeManifests, parallelTools } = store
    const usableEntries = (manifests: typeof storeManifests) => Object.fromEntries(
      Object.entries(this.resolveEntries(config)).filter(([key, entry]) =>
        Boolean(manifests[key] || (getProviderManifest(key) && existsSync(entry)))))
    const entries = usableEntries(storeManifests)
    const api = new ApiClient(server, token)
    if (this.screenShell) this.beginScreen(api, server)
    const wecomLegacyEnv: Record<string, string> = {}
    for (const key of ['AID_WECOM_SERVER_URL', 'AID_WECOM_SERVER_TOKEN']) {
      if (process.env[key] !== undefined) wecomLegacyEnv[key] = process.env[key]!
    }
    // Keep legacy WeCom credentials for already delivered plugins; new plugins use pairing.
    const pairedEnv = { AIDWORK_RUNTIME_SERVER: server, AIDWORK_RUNTIME_DEVICE_TOKEN: token }
    const marketingBridgeKey = storeManifests.weixin?.protocol_version === 2 ? randomBytes(32).toString('hex') : undefined
    const weixinHostServices = supportsWeixinHostServices(plugins.find(plugin => plugin.provider_key === 'weixin'))
    const providers = new ProviderSet(entries, { nodeExecutable: this.nodeExecutable, baseEnv: providerEnvironment(),
      ...(this.supervision.enabled ? { prepareLaunch: (entry: string) => this.supervision.prepareLaunch(entry) } : {}),
      verifyProvider: async (key, entry, atLaunch) => {
        try { await this.pluginStore?.verifyForExecution(key, entry, atLaunch) }
        catch { throw new ProviderCheckError() }
      },
      providerEnv: { wecom: { ...wecomLegacyEnv, ...pairedEnv }, 'boss-recruiting': pairedEnv,
        ...(storeManifests.weixin ? { weixin: {
          AID_WEIXIN_SERVER_URL: server,
          ...(marketingBridgeKey ? { AID_WEIXIN_MARKETING_BRIDGE_KEY: marketingBridgeKey } : {}),
          ...(!weixinHostServices && storeManifests.weixin.tools.includes('weixin_friend_add') ? pairedEnv : {}),
        } } : {}) } })
    this.providers = providers
    this.runFailure = null
    this.stopping = false
    // 签名商店声明同时约束运行与能力上报。旧 v2Send 标志只用于仍在运行的遗留直配。
    setManifestOverride('weixin', null)
    if (!storeManifests.weixin && entries.weixin && config.providers?.['weixin']?.v2Send === true) {
      setManifestOverride('weixin', weixinV2Manifest())
      logInfo('[runtime] weixin 遗留直配显式配置 v2Send=true，采用兼容 manifest')
    }
    if (store.hasDeclarations) logInfo(`[runtime] 商店声明插件: ${Object.keys(storeManifests).join(', ')}`)
    logInfo(`[runtime] providers: ${Object.keys(entries).join(', ')}`)
    // v2 写路径数据目录（journal/ + result-outbox/，跟随 runtime home；启动重投共用同一 outbox 实例）
    const dataDir = runtimeHomeDir()
    if (this.executionSummary) this.setExecutionDevice(config.device_id)
    const recoveryCapabilities = (available: Record<string, string>, active: ReturnType<typeof declared>) => {
      const boss = active.find(plugin => plugin.provider_key === 'boss-recruiting')?.manifest
      const probe = '../main/operations/bossRecoveryProbe.js'
      const bossRecoveryReady = boss
        ? boss.distribution.required_files.some(file => file?.path === posix.join(posix.dirname(boss.entrypoint[0]!), probe))
        : Boolean(available['boss-recruiting'] && existsSync(resolve(dirname(available['boss-recruiting']), probe)))
      const wecomRecoveryReady = Boolean(available.wecom && this.supervision.enabled
        && (active.some(plugin => plugin.provider_key === 'wecom') || existsSync(available.wecom)))
      return { recoveryReady: bossRecoveryReady || wecomRecoveryReady, wecomRecoveryReady }
    }
    const capabilities = () => {
      const active = declared()
      const activeStore = this.storeDeclarations(active)
      const available = usableEntries(activeStore.manifests)
      const signedWecom = active.find(plugin => plugin.provider_key === 'wecom')
      const signedFlags = signedWecom ? inspectWecomToolSchemas(signedWecom.manifest.tools) : undefined
      const value = deviceCapabilities(this.effectiveConfig(config, available), signedFlags?.businessSupported,
        signedFlags?.directorySupported, signedFlags?.directorySearchSupported,
        signedFlags?.configDoctorSupported, signedFlags?.configCalibrateSupported,
        activeStore)
      if (weixinHostServices && available.weixin && supportsWeixinHostServices(active.find(plugin => plugin.provider_key === 'weixin'))) {
        value.capabilities = [...(value.capabilities as string[]), WEIXIN_HOST_SERVICES]
      }
      const { recoveryReady, wecomRecoveryReady } = recoveryCapabilities(available, active)
      if (recoveryReady && this.supervision.enabled) value.capabilities = [...(value.capabilities as string[]), 'runtime_recovery_stop_v1']
      if (wecomRecoveryReady) value.capabilities = [...(value.capabilities as string[]), 'runtime_recovery_wecom_v1']
      if (recoveryReady) { value.providers = [...(value.providers as string[]), 'runtime-recovery']; value.capabilities = [...(value.capabilities as string[]), 'runtime_recovery_observe_v2'] }
      // 契约 2.25：只有带采集窗口的受管形态（注入了画面通道）才上报画面能力；CLI 路径不上报
      if (this.screen) {
        value.capabilities = [...(value.capabilities as string[]), SCREEN_STREAM_CAPABILITY]
        value.screen_stream = { version: SCREEN_STREAM_VERSION }
      }
      if (this.runtimeProductVersion) value.runtime_product_version = this.runtimeProductVersion
      return value
    }
    let firstHeartbeat = true
    const backgroundChecks: NonNullable<LegacyExecution['backgroundChecks']> = { controller: new AbortController() }
    this.backgroundChecks = backgroundChecks
    const loop = new PollLoop({
      api,
      runnerDeps: {
        providers,
        manifests: storeManifests,
        prepareProviderCall: weixinMarketingProviderCall(api, marketingBridgeKey),
        ...(weixinHostServices ? { prepareLocalToolService: prepareWeixinHostService(api) } : {}),
        beforeProviderCall: async (inv) => {
          const provider = inv.provider ?? 'boss-recruiting'
          if (provider === 'boss-recruiting' && inv.tool_name !== 'boss_recovery_probe'
              || provider === 'wecom' && !['wecom_probe', 'wecom_send_status'].includes(inv.tool_name)) {
            await this.supervision.noteBusinessExecution()
          }
        },
        ...(recoveryCapabilities(entries, plugins).recoveryReady ? { recoveryObservation: recoveryObservation(providers, this.supervision) } : {}),
        desktopCheck: async () => (await checkDesktopInteractive()).interactive,
        desktopResourceKey: deriveResourceKey(),
        ...(this.onDesktopOccupancy ? { onDesktopOccupancy: this.onDesktopOccupancy } : {}),
        onDesktopPhase: this.executionSummary ? (invocationId, desktopPhase) => {
          const execution = this.inFlight.get(invocationId)
          if (this.executionDevice !== config.device_id || !execution || execution.parallel) return
          this.inFlight.set(invocationId, { ...execution, desktop_phase: desktopPhase })
          this.executionChanged?.()
        } : undefined,
        runtimeDataDir: dataDir,
        resultOutbox: new ResultOutbox(resultOutboxDir(dataDir)),
      },
      // 2026-09-10 排障整改：invocation 生命周期行（领取/开始/终态回传/重试）此前只 console.log 到
      // stdout，服务化启动无重定向时文件日志全无回传链路痕迹（2026-09-10 客户现场诊断包实证）。
      // logInfo = stderr + %APPDATA% 文件双写，前缀格式不变。
      onEvent: (msg) => logInfo(msg),
      ...(this.executionSummary ? {
        onInvocationStart: (inv, parallel) => {
          if (this.executionDevice !== config.device_id || !executionId.test(inv.invocation_id) || !executionTool.test(inv.tool_name)) return
          this.inFlight.set(inv.invocation_id, { invocation_id: inv.invocation_id, tool_name: inv.tool_name, started_at: Date.now(), parallel })
          this.executionChanged?.()
        },
        onInvocationEnd: (inv, status) => {
          if (this.executionDevice !== config.device_id) return
          const execution = this.inFlight.get(inv.invocation_id)
          if (!execution) return
          this.inFlight.delete(inv.invocation_id)
          const { invocation_id, tool_name, started_at, parallel } = execution
          this.recent = { invocation_id, tool_name, started_at, parallel, finished_at: Math.max(Date.now(), started_at), status }
          try { atomicWrite(join(this.home, 'execution-summary-v1.json'), JSON.stringify({ version: 1, device_id: config.device_id, recent: this.recent })) }
          catch { logInfo('[runtime] 无法保存最近本机执行摘要') }
          this.executionChanged?.()
        },
      } satisfies Partial<ConstructorParameters<typeof PollLoop>[0]> : {}),
      capabilities,
      // 契约 2.25：心跳成功后把响应交给画面会话（设计 4.4 隔离；回调异常由 PollLoop 消化）
      onScreenHeartbeat: hb => { this.screen?.controller.onHeartbeatScreen(hb) },
      pluginManifests: () => Object.fromEntries(declared().map(({ provider_key, envelope, manifest }) => [provider_key, { envelope, manifest }])),
      canClaim: () => Object.keys(usableEntries(this.storeDeclarations(declared()).manifests)).length > 0,
      onConnection: value => {
        const firstOnline = value === 'online' && firstHeartbeat
        if (firstOnline) {
          firstHeartbeat = false
          logInfo(`[runtime-startup] phase=heartbeat_online elapsed_ms=${Math.round(performance.now() - started)} host_elapsed_ms=${Math.round(performance.now())}`)
        }
        connection(value)
        if (firstOnline && !backgroundChecks.controller.signal.aborted) {
          backgroundChecks.done = Promise.resolve().then(() => this.pluginStore?.verifyEnabledPlugins(backgroundChecks.controller.signal))
            .catch(() => { logInfo('[runtime-startup] phase=background_plugins_failed') })
        }
      },
      // 契约 2.20：并行接单——与能力上报同源（assembleStoreManifests 派生），PollLoop
      // 据此判定领到的作业是否后台并行执行；无声明插件 parallel_tools 为空 → 行为与现状一致
      parallelTools,
    })

    if (config.sessionTasks === true) {
      logInfo('[session-tasks] 微信自动回复已停用，聊天正文仅在本机读取')
    }
    this.loop = loop
    logInfo(`[runtime-startup] phase=execution_prepared elapsed_ms=${Math.round(performance.now() - started)}`)
    this.runPromise = loop.run().then(() => {
      backgroundChecks.controller.abort()
      if (!this.stopping) executionEnded()
    }, error => {
      backgroundChecks.controller.abort()
      this.runFailure = error; loop.shutdown()
      if (!this.stopping) executionEnded()
    })
  }
  /** 契约 2.25：画面会话装配（设计 4.4、6.1）。画面是心跳成败之外的一段独立异步流程：
   *  模块内异常全部自行消化，不改变在线离线状态与退避，也不挡回执补传 */
  private beginScreen(api: ApiClient, pairedServer: string): void {
    const shell = this.screenShell!
    const controller = assembleScreenPorts(screenTransport(api), shell, {
      pairedServer, taskRunning: () => this.loop?.hasRunningInvocation === true,
    })
    const wiring: NonNullable<LegacyExecution['screen']> = { controller, changeTimer: undefined as unknown as ReturnType<typeof setInterval>, lastSummaryKey: '' }
    // 可见状态变化（连接/观看/锁屏/续期告急/降画质）触发管理界面刷新；renewing 状态的秒数
    // 逐秒刷新（横幅秒数跳动），其余秒级读数不触发
    wiring.changeTimer = setInterval(() => {
      const key = screenSummaryKey(controller.summary())
      if (key === wiring.lastSummaryKey) return
      wiring.lastSummaryKey = key
      this.screenChanged?.()
    }, 1000)
    wiring.changeTimer.unref()
    this.screen = wiring
  }

  async stop(): Promise<void> {
    this.stopping = true
    // Host 停止执行：先关采集窗口并结束画面会话（设计 6.1 停止时机），不等任务收尾
    if (this.screen) { this.screen.controller.dispose(); clearInterval(this.screen.changeTimer); this.screen = null }
    this.backgroundChecks?.controller.abort()
    this.loop?.stopClaiming()
    await this.loop?.drain()
    await this.runPromise
    // All lanes have stopped admitting work; accepted calls may still resolve their Provider first.
    this.providers?.stopAdmission()
    await this.providers?.waitForIdle()
    await this.providers?.shutdownAll()
    await this.backgroundChecks?.done
    this.backgroundChecks = null
    this.pluginStore?.resetExecutionChecks()
    this.loop = null; this.providers = null; this.runPromise = null
    // A loop error is not proof of an active process after every execution lane
    // and provider has drained. Business journals/outbox remain unchanged.
    this.runFailure = null
  }
  private resolveEntries(config: RuntimeConfig | null): Record<string, string> {
    const entries = resolveProviderEntries(config)
    return this.pluginStore?.resolveEntries(entries) ?? entries
  }
  private storeDeclarations(declared = this.pluginStore?.declaredPlugins() ?? []) {
    return { ...assembleStoreManifests(declared), hasDeclarations: declared.length > 0 }
  }
  private effectiveConfig(config: RuntimeConfig | null, entries = this.resolveEntries(config)): RuntimeConfig {
    return { ...(config ?? { server: '', device_id: '' }), bossCliEntry: undefined, providers: Object.fromEntries(Object.entries(entries).map(([key, entry]) => [key, { ...config?.providers?.[key], entry }])) }
  }
}

let compositionOpen = false
export async function openRuntimeHost(options: { home?: string; nodeExecutable?: string; supervisor?: 'cli' | 'desktop' | 'runtime_app'; platform?: RuntimePlatform; trust?: PublisherTrust[]; cleanGeneration?: boolean; screen?: RuntimeScreenIpc; onDesktopOccupancy?: (occupied: boolean) => void; runtimeProductVersion?: string } = {}) {
  // Legacy helpers have process-wide home state; a Node child owns one composition.
  if (compositionOpen) throw new ManagementError(4, '本进程已有Runtime Host')
  compositionOpen = true
  const started = performance.now()
  const home = resolve(options.home ?? runtimeHomeDir())
  try {
    // Core preflight may enter read-only mode before adapter.initialize runs.
    // Its device snapshot must still read this composition's explicitly bound home.
    configureRuntimeHome(home)
    const trust = options.trust ?? loadPackagedTrust(dirname(fileURLToPath(import.meta.url)))
    const host = await RuntimeHost.open({ home, version: RUNTIME_VERSION, supervisor: options.supervisor ?? 'cli', readOnlyOnFailure: options.supervisor === 'runtime_app',
      adapter: new LegacyExecution(options.nodeExecutable ?? process.execPath, home, trust ? { platform: options.platform, trust } : undefined,
        options.supervisor === 'runtime_app' && options.cleanGeneration === true, options.screen, options.onDesktopOccupancy,
        options.supervisor === 'runtime_app' ? options.runtimeProductVersion : undefined) })
    logInfo(`[runtime-startup] phase=host_open elapsed_ms=${Math.round(performance.now() - started)}`)
    return host
  } catch (error) {
    compositionOpen = false; configureRuntimeHome(undefined)
    throw error
  }
}
