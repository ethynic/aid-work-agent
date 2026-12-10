/**
 * MCP stdio Provider 生命周期管理。
 *
 * - spawn `node <entry> mcp --stdio`（不用 shell，entry 固定为本地 config，禁止云端下发）
 * - 单飞：串行 lane 进程级同时只执行一个 tool call（云端协议一设备一任务，本地仍兜底）；
 *   并行 lane（契约 2.20，opts.parallel）绕过单飞门——MCP stdio 按请求 id 关联并发，
 *   同 Provider 可与串行/并行调用并发，isBusy/waitForIdle 覆盖并行在途
 * - 崩溃处理：MCP 进程退出/stdio 断开 → 进行中的调用抛 ProviderCrashError，
 *   随后 ensureStarted() 自动 respawn 供下一个 invocation
 * - 回收：shutdown() 关 stdin（SDK close 内部 2s 后 SIGTERM），限时 5s 未退出再 SIGKILL
 */
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'
import type { Tool } from '@modelcontextprotocol/sdk/types.js'
import { randomUUID } from 'node:crypto'
import { logError, logInfo, logProviderChunk } from './log.js'
import { decodeProviderResult } from './providerResult.js'

export class ProviderCrashError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ProviderCrashError'
  }
}

export class ProviderBusyError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ProviderBusyError'
  }
}

/** Provider 未安装/未配置入口（调用方映射 PROVIDER_NOT_AVAILABLE，可重试） */
export class ProviderNotAvailableError extends Error {
  constructor(readonly providerKey: string) {
    super(`Provider ${providerKey} 未配置入口（未安装），无法执行该 invocation`)
    this.name = 'ProviderNotAvailableError'
  }
}

/** Only the local trusted launch guard raises this before plugin execution. */
export class ProviderCheckError extends Error {
  constructor() { super('插件未通过首次使用检查，请检查或重新导入该插件'); this.name = 'ProviderCheckError' }
}

export interface ProviderProgress {
  progress?: number
  total?: number
  message?: string
}

export interface ProviderCallOptions {
  onProgress?: (p: ProviderProgress) => void
  signal?: AbortSignal
  /** 单次调用超时（默认 10 分钟；进度通知不重置） */
  timeoutMs?: number
  /** 契约 2.20：并行 lane 调用——绕过串行单飞门（MCP stdio 按请求 id 关联并发，响应
   *  路由正确），不占用串行 busy 标志；计入并行在途（isBusy/waitForIdle/shutdown 覆盖）。
   *  缺省串行 lane：busy 门行为与现状完全不变。 */
  parallel?: boolean
  /** 执行回执标准 1.1（2026-11-18）：注入 MCP tools/call 请求级 _meta（如
   *  {"aidwork/receipt_version":"1.1"}）。仅协商调用传入；不进业务 arguments、
   *  不进工具输入 schema（协议探针实证 SDK 1.30.0 params._meta 透传为 handler extra._meta）。
   *  缺省不注入 _meta（请求与现状逐字节一致）。 */
  requestMeta?: Record<string, unknown>
}

export interface ProviderOptions {
  /** Trusted composition only; containment intent must be durable before launch. */
  prepareLaunch?: (entry: string) => Promise<{ command: string; args: string[] }>
  verifyProvider?: (entry: string, atLaunch: boolean) => Promise<void>
  shutdownTimeoutMs?: number
  env?: Record<string, string>
  nodeExecutable?: string
  baseEnv?: Record<string, string>
  /** Trusted local receive budget; no Device/LLM argument can override it. */
  stdioMaxBufferBytes?: number
}

/** Per-transport unread stdio budget; parsed objects and process RSS are not bounded by this. */
export const MCP_STDIO_MAX_BUFFER_BYTES = 128 * 1024 * 1024
const MCP_STDIO_MIN_BUFFER_BYTES = 1024 * 1024
const WECOM_BUSINESS_TOOLS = ['wecom_read_session', 'wecom_message_send', 'wecom_read_sessions']

/** Only the new argument shapes need negotiation; legacy calls keep their original path. */
function wecomBusinessTools(tools: Tool[]): ReadonlySet<string> {
  return new Set(tools.filter(tool => {
    const props = tool.inputSchema.properties as Record<string, { type?: string; items?: { type?: string } }> | undefined
    if (tool.name === 'wecom_read_sessions') return props?.sessions?.type === 'array' && props.sessions.items?.type === 'string'
      && props.cursor?.type === 'string' && props.limit?.type === 'integer'
    if (tool.name === 'wecom_read_session') return props?.session?.type === 'string'
    if (tool.name === 'wecom_message_send') return props?.session?.type === 'string' && props.text?.type === 'string'
    return false
  }).map(tool => tool.name))
}

/** The same schema rules serve legacy discovery and authenticated offline manifests. */
export function inspectWecomToolSchemas(toolDefinitions: readonly unknown[]) {
  const tools = toolDefinitions.filter((value): value is Tool => {
    const candidate = value as Partial<Tool> | null | undefined
    return typeof candidate?.name === 'string' && candidate.inputSchema?.type === 'object'
  })
  const businessTools = wecomBusinessTools(tools)
  const directory = tools.find(tool => tool.name === 'wecom_session_directory')
  const directoryProps = directory?.inputSchema.properties as Record<string, { type?: string; enum?: string[]; items?: { type?: string } }> | undefined
  const directorySupported = directory?.annotations?.readOnlyHint === true &&
    directoryProps?.mode?.type === 'string' && directoryProps?.session?.type === 'string' &&
    directoryProps?.sessions?.type === 'array' && directoryProps?.sessions?.items?.type === 'string'
  const directorySearchSupported = directorySupported &&
    Array.isArray(directoryProps?.mode?.enum) && directoryProps.mode.enum.includes('search') &&
    directoryProps.query?.type === 'string' && directoryProps.type?.type === 'string' &&
    Array.isArray(directoryProps.type.enum) && ['contact', 'group', 'any'].every(value => directoryProps?.type?.enum?.includes(value)) &&
    directoryProps.limit?.type === 'integer'
  const doctor = tools.find(tool => tool.name === 'wecom_config_doctor')
  const configDoctorSupported = doctor?.annotations?.readOnlyHint === true && Object.keys(doctor.inputSchema.properties ?? {}).length === 0
  const configCalibrateSupported = tools.some(tool => tool.name === 'wecom_config_calibrate')
  const props = tools.find(tool => tool.name === 'wecom_read_session')?.inputSchema.properties
  type AttachmentSchema = { type?: string; properties?: Record<string, { type?: string }>; anyOf?: AttachmentSchema[] }
  const attachment = props?.attachment as AttachmentSchema | undefined
  const object = attachment?.type === 'object' ? attachment : Array.isArray(attachment?.anyOf) ? attachment.anyOf.find(item => item?.type === 'object') : undefined
  return { businessTools, businessSupported: WECOM_BUSINESS_TOOLS.every(name => businessTools.has(name)), directorySupported, directorySearchSupported,
    configDoctorSupported, configCalibrateSupported, attachmentSupported: object?.properties?.message_id?.type === 'integer' }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function isProcessAlive(pid: number): boolean {
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

export class ProviderManager {
  private readonly entry: string
  private readonly shutdownTimeoutMs: number
  private client: Client | null = null
  private transport: StdioClientTransport | null = null
  private crashed = false
  private busy = false
  /** 并行 lane 在途调用数（契约 2.20）：不占 busy 标志，但覆盖 stop/waitForIdle 语义 */
  private parallelInFlight = 0
  private shuttingDown = false
  private resumeNextSupported: boolean | undefined
  private sendStatusSupported: boolean | undefined
  private groupPollSupported: boolean | undefined
  private groupSendSupported: boolean | undefined
  private directorySupported: boolean | undefined
  private directorySearchSupported: boolean | undefined
  private configDoctorSupported: boolean | undefined
  private configCalibrateSupported: boolean | undefined
  private readonly providerEnv: Record<string, string>
  private readonly nodeExecutable: string
  private readonly baseEnv: Record<string, string>
  private readonly stdioMaxBufferBytes: number
  private transportFailure: string | null = null
  private transportGeneration = 0
  private readonly prepareLaunch: ProviderOptions['prepareLaunch']
  private readonly verifyProvider: ProviderOptions['verifyProvider']
  private starting: Promise<void> | null = null
  private wecomTools: ReadonlySet<string> | undefined
  private wecomAttachmentReadSupported: boolean | undefined
  private wecomInspection: Promise<ReadonlySet<string>> | null = null

  constructor(entry: string, opts: ProviderOptions = {}) {
    this.entry = entry
    this.prepareLaunch = opts.prepareLaunch
    this.verifyProvider = opts.verifyProvider
    this.shutdownTimeoutMs = opts.shutdownTimeoutMs ?? 5_000
    this.providerEnv = opts.env ?? {}
    this.nodeExecutable = opts.nodeExecutable ?? process.execPath
    this.baseEnv = opts.baseEnv ?? process.env as Record<string, string>
    this.stdioMaxBufferBytes = opts.stdioMaxBufferBytes ?? MCP_STDIO_MAX_BUFFER_BYTES
    if (!Number.isInteger(this.stdioMaxBufferBytes)
      || this.stdioMaxBufferBytes < MCP_STDIO_MIN_BUFFER_BYTES
      || this.stdioMaxBufferBytes > MCP_STDIO_MAX_BUFFER_BYTES) {
      throw new RangeError('stdioMaxBufferBytes 必须是 1–128MiB 范围内的整数字节数')
    }
  }

  /** 串行单飞占用或并行 lane 在途（recoverIdlePool 等资源停止路径据此拒绝并发恢复） */
  get isBusy(): boolean { return this.busy || this.parallelInFlight > 0 }

  get childPid(): number | null {
    return this.transport?.pid ?? null
  }

  get isRunning(): boolean {
    return this.client !== null && !this.crashed
  }

  /** Check local integrity before occupying the desktop or acquiring a write permit. */
  async prepareExecution(atLaunch = false): Promise<void> { await this.verifyProvider?.(this.entry, atLaunch) }

  /** 启动 Provider（已运行则复用；崩溃后自动 respawn） */
  async ensureStarted(): Promise<void> {
    if (this.starting) return this.starting
    const starting = this.start()
    this.starting = starting
    try { await starting } finally { if (this.starting === starting) this.starting = null }
  }

  private async start(): Promise<void> {
    if (this.shuttingDown) throw new ProviderCrashError('ProviderManager 正在关闭，不再启动 Provider')
    if (this.client && !this.crashed) return
    await this.disposeDead()
    if (this.shuttingDown) throw new ProviderCrashError('Provider is shutting down')
    await this.prepareExecution(true)
    if (this.shuttingDown) throw new ProviderCrashError('Provider is shutting down')
    const launch = await this.prepareLaunch?.(this.entry)
    if (this.shuttingDown) throw new ProviderCrashError('Provider is shutting down')
    const transport = new StdioClientTransport({
      command: launch?.command ?? this.nodeExecutable,
      args: launch?.args ?? [this.entry, 'mcp', '--stdio'],
      // pipe 而非 inherit：[boss-mcp] 工具调用行经 logProviderChunk 转发（控制台 + 文件落盘），
      // 脱离 start_runtime.bat 重定向启动时排障证据不再丢失（2026-09-01）
      stderr: 'pipe',
      // SDK 默认仅透传白名单环境变量（PATH/HOME 等）——Provider 配置类变量
      // （如联测桩 STUB_HOME、后续 Provider 侧配置）会被剥掉；显式继承完整环境
      env: { ...this.baseEnv, ...this.providerEnv },
      maxBufferSize: this.stdioMaxBufferBytes,
    })
    // SDK exposes this PassThrough before spawn. Subscribe before the MCP handshake:
    // a launcher/module failure can close stdio before connect ever succeeds.
    transport.stderr?.on('data', (chunk: Buffer) => logProviderChunk(chunk.toString()))
    const client = new Client(
      { name: 'agent-tool-runtime', version: '0.1.0' },
      { capabilities: {} },
    )
    this.crashed = false
    this.transportFailure = null
    const generation = ++this.transportGeneration
    client.onerror = (error) => {
      // JSON parse errors may contain page content. Only log a fixed category and local budget.
      if (generation !== this.transportGeneration || this.transportFailure !== null) return
      const exceeded = error.message === `ReadBuffer exceeded maximum size of ${this.stdioMaxBufferBytes} bytes`
      this.transportFailure = exceeded
        ? `MCP stdio 接收超出预算（${this.stdioMaxBufferBytes} bytes）`
        : 'MCP transport error'
      logError(this.transportFailure)
    }
    // 注意：不能设置 transport.onclose（会被 Protocol.connect 覆盖），用 client.onclose 观测断开
    client.onclose = () => {
      if (generation !== this.transportGeneration) return
      this.crashed = true
      logInfo('Provider 进程已退出/stdio 断开')
    }
    this.transport = transport
    try {
      await client.connect(transport)
    } catch (err) {
      // 握手失败时子进程也可能已经启动，关闭本次 transport，避免遗留进程。
      try {
        await transport.close()
      } catch {
        // 忽略关闭错误
      }
      if (this.transport === transport) this.transport = null
      const detail = err instanceof Error ? err.message : String(err)
      throw new ProviderCrashError(`Provider 启动失败（entry=${this.entry}）: ${detail}`)
    }
    if (this.shuttingDown) {
      await transport.close()
      this.transport = null
      throw new ProviderCrashError('Provider stopped during connect')
    }
    this.client = client
    this.transport = transport
    logInfo(`Provider 已启动 pid=${transport.pid ?? '?'} entry=${this.entry}`)
  }

  get wecomBusinessReady(): boolean {
    return Boolean(this.isRunning && WECOM_BUSINESS_TOOLS.every(name => this.wecomTools?.has(name)))
  }

  get wecomDirectoryReady(): boolean {
    return this.isRunning && this.directorySupported === true
  }

  get wecomDirectorySearchReady(): boolean {
    return this.wecomDirectoryReady && this.directorySearchSupported === true
  }

  /** 代理任务配置检查（契约 §3）：真实 schema 校验通过才上报，旧插件/被裁剪 → false */
  get wecomConfigDoctorReady(): boolean {
    return this.isRunning && this.configDoctorSupported === true
  }

  /** 代理任务坐标标定（契约 §3）：插件存在该工具才上报，旧插件/被裁剪 → false */
  get wecomConfigCalibrateReady(): boolean {
    return this.isRunning && this.configCalibrateSupported === true
  }

  /** Read-only MCP discovery shares the existing process and retries on the next ordinary heartbeat after transport failure. */
  async inspectWecomBusinessTools(): Promise<ReadonlySet<string>> {
    if (this.wecomInspection) return this.wecomInspection
    const inspection = (async () => {
      await this.ensureStarted()
      if (this.wecomTools) return this.wecomTools
      const listed = await this.client!.listTools({}, { timeout: 5000 })
      const capabilities = inspectWecomToolSchemas(listed.tools)
      this.wecomTools = capabilities.businessTools
      this.directorySupported = capabilities.directorySupported
      this.directorySearchSupported = capabilities.directorySearchSupported
      this.configDoctorSupported = capabilities.configDoctorSupported
      this.configCalibrateSupported = capabilities.configCalibrateSupported
      this.wecomAttachmentReadSupported = capabilities.attachmentSupported
      return this.wecomTools
    })()
    this.wecomInspection = inspection
    try { return await inspection } finally { if (this.wecomInspection === inspection) this.wecomInspection = null }
  }

  /**
   * 调用 Provider 工具，返回 structuredContent（boss OperationResult 形态）。
   * Provider 崩溃 → ProviderCrashError；串行 lane 并发占用 → ProviderBusyError。
   * 并行 lane（opts.parallel）：绕过串行单飞门（MCP stdio 按 id 关联并发），可与任何调用并发。
   */
  async callTool(name: string, args: Record<string, unknown>, opts: ProviderCallOptions = {}): Promise<Record<string, unknown>> {
    const parallel = opts.parallel === true
    if (parallel) {
      this.parallelInFlight++
    } else {
      if (this.busy) {
        throw new ProviderBusyError(`Provider 正在执行其他调用（单飞兜底）`)
      }
      this.busy = true
    }
    try {
      if (name === 'wecom_read_sessions' || name === 'wecom_session_directory' || (['wecom_read_session', 'wecom_message_send'].includes(name) && args.session !== undefined)) {
        let supported: ReadonlySet<string>
        try { supported = await this.inspectWecomBusinessTools() }
        catch { return {
          success: false, code: 'PROVIDER_NOT_AVAILABLE', effect: 'none', retryable: true, run_id: randomUUID(),
          message: '企业微信插件能力读取未完成，可重试连接；尚未执行读取、搜索或发送',
        } }
        if (name === 'wecom_session_directory'
          ? !this.directorySupported || (args.mode === 'search' && !this.directorySearchSupported)
          : !supported.has(name)) return {
          success: false, code: 'TOOL_NOT_SUPPORTED', effect: 'none', retryable: false, run_id: randomUUID(),
          message: '当前企业微信插件不支持该会话接口，请升级企业微信插件后继续；未执行读取、搜索或发送',
        }
        if (name === 'wecom_read_session' && args.attachment != null && !this.wecomAttachmentReadSupported) return {
          success: false, code: 'TOOL_NOT_SUPPORTED', effect: 'none', retryable: false, run_id: randomUUID(),
          message: '当前企业微信插件暂不支持读取附件内容；普通会话读取和发送仍可使用',
        }
      }
      await this.ensureStarted()
      const client = this.client!
      if (name === 'wecom_message_send' && args.mentions !== undefined &&
          (!Array.isArray(args.mentions) || args.mentions.length > 0)) {
        if (!Array.isArray(args.mentions)) return { success: false, code: 'INVALID_ARGUMENT', effect: 'none',
          retryable: false, run_id: randomUUID(), message: '成员提及必须是数组，未发送消息' }
        let supported = false
        try {
          const listed = await client.listTools({}, { signal: opts.signal, timeout: opts.timeoutMs ?? 30_000 })
          const mentions = listed.tools.find(tool => tool.name === name)?.inputSchema.properties?.mentions
          const field = mentions as { type?: string; items?: { properties?: { user_id?: { type?: string } } } }
            | undefined
          supported = field?.type === 'array' && field.items?.properties?.user_id?.type === 'string'
        } catch {
          return { success: false, code: 'PROVIDER_NOT_AVAILABLE', effect: 'none', retryable: true, run_id: randomUUID(),
            message: '无法确认企业微信插件的成员提及能力，未发送消息' }
        }
        if (!supported) return { success: false, code: 'WECOM_MENTION_CAPABILITY_REQUIRED', effect: 'none',
          retryable: false, run_id: randomUUID(), message: '当前企业微信插件不支持成员提及，未发送消息；请升级插件' }
      }
      if (name === 'wecom_group_poll' || (name === 'wecom_message_send' && args.group_cursor !== undefined)) {
        const poll = name === 'wecom_group_poll'
        const cached = poll ? this.groupPollSupported : this.groupSendSupported
        let supported = cached
        if (supported === undefined) {
          const listed = await client.listTools({}, { signal: opts.signal, timeout: opts.timeoutMs ?? 30_000 })
          const tool = listed.tools.find(item => item.name === name)
          const schema = tool?.inputSchema
          const props = schema?.properties as Record<string, { type?: string }> | undefined
          const required = schema?.required ?? []
          supported = poll
            ? required.length === 1 && required[0] === 'target_name' && props?.['target_name']?.type === 'string'
              && props?.['cursor']?.type === 'string' && tool?.annotations?.readOnlyHint === true
            : required.length === 1 && required[0] === 'text' && props?.['group_cursor']?.type === 'string'
              && props?.['target_name']?.type === 'string' && tool?.annotations?.readOnlyHint === false
          if (poll) this.groupPollSupported = supported
          else this.groupSendSupported = supported
        }
        if (!supported) return { success: false, code: 'TOOL_NOT_ALLOWED', effect: 'none', retryable: false,
          run_id: randomUUID(), message: '当前企业微信插件缺少持续群聊的游标或发送目标校验能力，请升级插件；未执行调用' }
      }
      // A trusted Runtime may be newer than its installed WeCom CLI. Only this new read
      // capability needs a preflight; legacy tools retain their existing lazy call path.
      if (name === 'wecom_send_status') {
        if (this.sendStatusSupported === undefined) {
          const listed = await client.listTools({}, { signal: opts.signal, timeout: opts.timeoutMs ?? 30_000 })
          const tool = listed.tools.find(item => item.name === name)
          const schema = tool?.inputSchema
          const properties = schema?.properties as Record<string, { type?: string }> | undefined
          this.sendStatusSupported = schema?.required?.length === 1 && schema.required[0] === 'receipt_id'
            && properties?.['receipt_id']?.type === 'string' && tool?.annotations?.readOnlyHint === true
        }
        if (!this.sendStatusSupported) return {
          success: false, code: 'TOOL_NOT_ALLOWED', effect: 'none', retryable: false,
          run_id: randomUUID(), data: { send_status: 'unknown' },
          message: '当前企业微信插件不支持只读发送对账，请升级插件；未发送或重发消息，原发送结果仍未知',
        }
      }
      // A new Runtime may still have an older BOSS CLI installed. Reject before
      // callTool rather than turning an unknown-tool error into unknown effect.
      if (name === 'boss_resume_next') {
        if (this.resumeNextSupported === undefined) {
          const listed = await client.listTools({}, { signal: opts.signal, timeout: opts.timeoutMs ?? 30_000 })
          const schema = listed.tools.find((tool) => tool.name === name)?.inputSchema
          const required = schema?.required ?? []
          const properties = schema?.properties as Record<string, { type?: string }> | undefined
          this.resumeNextSupported = required.includes('exclude_names') && required.includes('expected_job_name')
            && properties?.['exclude_names']?.type === 'array' && properties?.['expected_job_name']?.type === 'string'
        }
        if (!this.resumeNextSupported) {
          return { success: false, code: 'TOOL_NOT_ALLOWED', effect: 'none', retryable: false,
            message: '当前 BOSS CLI 不支持安全续筛，请更新 BOSS 插件后恢复；未重新读取简历' }
        }
      }
      let result
      try {
        // _meta 是请求级元数据（CallToolRequest params 顶层字段），不混入业务 arguments——
        // 旧 CLI 忽略未知 _meta（既有回执），新 CLI 从 extra._meta 读取协商态
        result = await client.callTool(
          { name, arguments: args, ...(opts.requestMeta ? { _meta: opts.requestMeta } : {}) },
          undefined,
          {
            onprogress: opts.onProgress
              ? (p) => opts.onProgress!({ progress: p.progress, total: p.total, message: p.message })
              : undefined,
            signal: opts.signal,
            timeout: opts.timeoutMs ?? 10 * 60 * 1000,
            resetTimeoutOnProgress: true,
          },
        )
      } catch (err) {
        if (this.crashed) {
          throw new ProviderCrashError(`Provider 执行中崩溃: ${this.transportFailure ?? (err instanceof Error ? err.message : String(err))}`)
        }
        throw err
      }
      const decoded = decodeProviderResult(result)
      if (decoded.diagnostic) logError(`Provider result rejected ${JSON.stringify(decoded.diagnostic)}`)
      return decoded.result
    } finally {
      if (parallel) this.parallelInFlight--
      else this.busy = false
    }
  }

  private async disposeDead(): Promise<void> {
    this.wecomTools = undefined
    this.directorySupported = undefined
    this.directorySearchSupported = undefined
    this.configDoctorSupported = undefined
    this.configCalibrateSupported = undefined
    this.wecomAttachmentReadSupported = undefined
    this.resumeNextSupported = undefined
    this.sendStatusSupported = undefined
    this.groupPollSupported = undefined
    this.groupSendSupported = undefined
    if (!this.client && !this.transport) return
    const pid = this.transport?.pid ?? null
    try {
      if (this.client) await this.client.close()
      else await this.transport?.close()
    } catch {
      // 忽略关闭错误
    }
    this.client = null
    this.transport = null
    if (pid !== null) await this.ensureChildReaped(pid, this.shutdownTimeoutMs)
  }

  /** 关闭并限时回收子进程（stdin 关闭 → SDK 2s SIGTERM → 本层限时 SIGKILL） */
  async shutdown(): Promise<void> {
    this.shuttingDown = true
    await this.disposeDead()
    // A heartbeat may still be connecting; its transport is closed above before
    // resource-stop can certify that this manager has no remaining launch.
    await this.starting?.catch(() => {})
  }

  async waitForIdle(): Promise<void> {
    while (this.busy || this.parallelInFlight > 0) await sleep(25)
  }

  private async ensureChildReaped(pid: number, timeoutMs: number): Promise<void> {
    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline && isProcessAlive(pid)) {
      await sleep(50)
    }
    if (isProcessAlive(pid)) {
      logError(`Provider 子进程 pid=${pid} ${timeoutMs}ms 内未退出，SIGKILL`)
      try {
        process.kill(pid, 'SIGKILL')
      } catch {
        // 已退出
      }
      // 再等一次确保死掉
      const killDeadline = Date.now() + 2_000
      while (Date.now() < killDeadline && isProcessAlive(pid)) {
        await sleep(50)
      }
      if (isProcessAlive(pid)) {
        throw new ProviderCrashError('Provider实际停止尚未确认')
      }
    }
  }
}

/**
 * 多 Provider 聚合：按 key 惰性创建 ProviderManager（未用到的 Provider 不 spawn）。
 *
 * - 未配置入口的 key 调 get() 抛 ProviderNotAvailableError（清晰失败，不静默降级）
 * - shutdownAll() 回收全部已创建的 Provider 子进程
 */
export type ProviderSetOptions = Omit<ProviderOptions, 'env' | 'verifyProvider'> & {
  providerEnv?: Record<string, Record<string, string>>
  verifyProvider?: (key: string, entry: string, atLaunch: boolean) => Promise<void>
}

export class ProviderSet {
  private readonly entries: Record<string, string>
  private readonly managerOpts: ProviderSetOptions
  private readonly managers = new Map<string, ProviderManager>()
  private accepting = true
  private recoveringPool = false

  constructor(entries: Record<string, string>, opts: ProviderSetOptions = {}) {
    this.entries = { ...entries }
    this.managerOpts = opts
  }

  /** 是否已配置入口（capabilities 上报与 claim 路由前置判断） */
  has(key: string): boolean {
    return Boolean(this.entries[key])
  }

  /** 已配置入口的全部 provider key */
  keys(): string[] {
    return Object.keys(this.entries)
  }

  /** 取（必要时创建）指定 Provider 的 Manager；未配置入口抛 ProviderNotAvailableError */
  get(key: string): ProviderManager {
    if (!this.accepting || this.recoveringPool) throw new ProviderNotAvailableError(key)
    const existing = this.managers.get(key)
    if (existing) return existing
    const entry = this.entries[key]
    if (!entry) throw new ProviderNotAvailableError(key)
    const manager = new ProviderManager(entry, { ...this.managerOpts, env: this.managerOpts.providerEnv?.[key],
      verifyProvider: (entry, atLaunch) => this.managerOpts.verifyProvider?.(key, entry, atLaunch) ?? Promise.resolve() })
    this.managers.set(key, manager)
    return manager
  }

  async shutdownAll(): Promise<void> {
    const managers = [...this.managers.values()]
    await Promise.all(managers.map(m => m.shutdown()))
    this.managers.clear()
  }

  /** Explicit recovery of this Runtime's idle managed pool, never another live call. */
  async recoverIdlePool<T>(stopResources: () => Promise<T>): Promise<T> {
    if (!this.accepting || this.recoveringPool || [...this.managers.values()].some(manager => manager.isBusy)) throw new Error('LOCAL_RECOVERY_BUSY')
    this.recoveringPool = true
    const managers = [...this.managers.values()]
    try {
      const stopped = await Promise.allSettled(managers.map(manager => manager.shutdown()))
      this.managers.clear()
      if (stopped.some(result => result.status === 'rejected')) throw new Error('LOCAL_RECOVERY_STOP_UNPROVED')
      return await stopResources()
    } finally { this.managers.clear(); this.recoveringPool = false }
  }

  stopAdmission(): void { this.accepting = false }
  async waitForIdle(): Promise<void> { await Promise.all([...this.managers.values()].map(manager => manager.waitForIdle())) }
}
