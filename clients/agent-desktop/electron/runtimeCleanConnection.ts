import { join, dirname, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import type { RuntimeSupervisor } from './runtimeSupervisor.js'
import type { ConnectionDiagnosis, ConnectionRecoveryResult } from './runtimeConnectionRecovery.js'
import { resumeRuntimeAtLogin } from './runtimeStartup.js'
import { randomUUID } from 'node:crypto'
import { closeSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'

const defaultRuntimeServer = 'https://agent.aidingyi.cn'

/** Runtime-only preference for the next first pairing, outside any connection home. */
export class RuntimeServerPreference {
  private readonly file: string
  constructor(private readonly directory: string) { this.file = join(directory, 'runtime-server-v1.json') }
  read(): string {
    try {
      const stat = lstatSync(this.file)
      if (!stat.isFile() || stat.size > 4096) return defaultRuntimeServer
      const current = JSON.parse(readFileSync(this.file, 'utf8'))
      if (current?.version === 1) return this.validate(current.server)
    } catch { /* An old, missing or damaged preference must not hide first pairing. */ }
    return defaultRuntimeServer
  }
  save(value: unknown): string {
    const server = this.validate(value)
    const temporary = `${this.file}.${randomUUID()}.tmp`
    mkdirSync(this.directory, { recursive: true })
    try {
      writeFileSync(temporary, JSON.stringify({ version: 1, server }), { flag: 'wx', mode: 0o600 })
      const descriptor = openSync(temporary, 'r+')
      try { fsyncSync(descriptor) } finally { closeSync(descriptor) }
      renameSync(temporary, this.file)
    } finally { rmSync(temporary, { force: true }) }
    return server
  }
  private validate(value: unknown): string {
    if (typeof value !== 'string' || value.length > 2000 || /[\u0000-\u0020\u007f]/.test(value)) throw new Error('企业服务地址无效')
    const url = new URL(value)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error('企业服务地址无效')
    return value.replace(/\/+$/, '')
  }
}

/** Read only the active server's public origin; never return credentials or other configuration. */
export function readRuntimeConnectionInfo(home: string | null): { server: string | null } {
  if (!home) return { server: null }
  try {
    const file = join(home, 'config.json')
    const stat = lstatSync(file)
    if (!stat.isFile() || stat.isSymbolicLink() || stat.size > 65_536) return { server: null }
    const config = JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, ''))
    if (typeof config?.server !== 'string') return { server: null }
    const url = new URL(config.server)
    return { server: ['http:', 'https:'].includes(url.protocol) ? url.origin : null }
  } catch { return { server: null } }
}

const issue = (category: string, summary: string, service_verified = false): ConnectionDiagnosis => ({ version: 1, category, summary,
  steps: [], service_verified, can_preserve: false, can_reconfigure: true, requires_reboot: false })
/** Independent Runtime uses clean generations. Legacy recovery remains for older clients. */
export class RuntimeCleanConnection {
  private active = false
  private error: ConnectionDiagnosis | null = null
  private retry?: ReturnType<typeof setTimeout>
  private disposed = false
  get busy() { return this.active }
  constructor(private options: {
    metadataHome: string; hostEntry: string; legacyHome: string; previousHome: string | null
    home(): string; supervisor(): RuntimeSupervisor
    replaceHome(target: string | undefined, prepare: (home: string) => Promise<void>): Promise<string>
    beforeChange(): Promise<void>
    afterChange?(): Promise<void>
  }) {}
  private module(name: string): Promise<Record<string, any>> { return import(pathToFileURL(join(dirname(this.options.hostEntry), name)).href) }
  async registrationBlocksExecution(): Promise<boolean> {
    if (this.active) return true
    try {
      const registration = await (await this.module('cleanRegistration.js')).readCleanRegistration(this.options.metadataHome)
      return this.active || !!registration && registration.phase !== 'requested'
    }
    catch { return false } // Corrupt old registration cannot disable a fresh, unpaired Host.
  }
  async registrationStatus(): Promise<ConnectionDiagnosis | null> { return this.error }
  private failure(error: unknown): ConnectionDiagnosis {
    const e = error as { code?: string | number; status?: number; message?: string; name?: string }
    if (e.code === 'PAIRING_CODE_REQUIRED') return issue('PAIRING_REQUIRED', '尚未完成配对，请输入新的配对码')
    if (e.code === 'PAIRING_PROTOCOL_UNSUPPORTED' || e.status === 422) return issue('SERVER_UPDATE_REQUIRED', '服务端尚未支持自动连接切换，请发布配套服务端后重新配对')
    if (e.status === 400) return issue('PAIRING_CODE_INVALID', '配对码无效、过期或已使用，请生成新的配对码')
    if (e.status === 401 || e.name === 'DeviceRevokedError') return issue('PAIRING_REQUIRED', '设备授权已失效，请使用新配对码连接')
    if (e.status === 403) return issue('SERVER_FORBIDDEN', '配对身份或服务访问权限不匹配，请检查登录账号和服务地址')
    if (e.code === 'PAIRING_EXECUTION_ACTIVE') return issue('EXECUTION_ACTIVE', '请先停止当前执行并等待任务收尾，再配对新的连接。原连接资料已保留。')
    if (e.status && e.status >= 500 || e.name === 'NetworkError') return issue('CONNECTING', '企业服务暂时不可连接，网络恢复后会自动继续，无需重复配对')
    if (e.code === 11 && e.message) return issue('LOCAL_SYSTEM_ERROR', e.message)
    return issue('LOCAL_SYSTEM_ERROR', '连接未完成，请检查安装文件、当前用户目录权限和Windows凭据保护')
  }
  private schedule() {
    if (this.disposed || this.retry || this.error?.category !== 'CONNECTING') return
    this.retry = setTimeout(() => { this.retry = undefined; void this.resume() }, 10_000)
    this.retry.unref?.()
  }
  async resume(): Promise<void> {
    if (this.active || this.disposed) return
    this.active = true
    try {
      const store = await this.module('cleanRegistration.js')
      const r = await store.readCleanRegistration(this.options.metadataHome)
      if (!r) {
        if (await store.finishLegacyRegistration(this.options.metadataHome, this.options.home())) {
          await resumeRuntimeAtLogin(request => this.options.supervisor().recoveryManagementRequest((request as { method: string }).method, (request as { params: Record<string, string> }).params))
        }
        this.error = null
        clearTimeout(this.retry); this.retry = undefined
        return
      }
      await store.withCleanRegistration(this.options.metadataHome, async () => {
        if (r.phase === 'requested') await this.requireStoppedExecution()
        await store.pairCleanRegistration(this.options.metadataHome, r)
        await this.activate(store, r)
      })
    } catch (error) { this.error = this.failure(error) }
    finally { this.active = false; this.schedule() }
  }
  private async requireStoppedExecution(): Promise<void> {
    const home = this.options.home()
    const supervisor = this.options.supervisor()
    if (!supervisor.instanceId && !readRuntimeConnectionInfo(home).server) return
    // Protocol 3 can revoke a replaced identity when the ticket commits. Wait
    // for mutations already admitted by the Host before trusting an idle state.
    const inspection = await supervisor.connectionInspection('pairing_ready').catch(() => null)
    if (!inspection?.resources_safe) throw Object.assign(new Error('Runtime执行尚未停稳'), { code: 'PAIRING_EXECUTION_ACTIVE' })
  }
  private async activate(store: Record<string, any>, r: { home: string | null; phase: string }): Promise<void> {
    const current = resolve(this.options.home())
    const installed = r.phase === 'installed' && r.home && resolve(r.home) === current
    if (!installed) {
      // A durable receipt can arrive after a previous attempt lost its response.
      // The original Host may have resumed while the outcome was unconfirmed.
      await this.requireStoppedExecution()
      await this.options.replaceHome(r.home ?? undefined, async home => {
        await store.installCleanRegistration(this.options.metadataHome, r, home)
        await this.options.beforeChange()
      })
    }
    await resumeRuntimeAtLogin(request => this.options.supervisor().recoveryManagementRequest((request as { method: string }).method, (request as { params: Record<string, string> }).params))
    store.finishCleanRegistration(this.options.metadataHome)
    await this.options.afterChange?.()
    this.error = null
  }
  async diagnose(): Promise<ConnectionDiagnosis> {
    await this.resume()
    if (this.error) return this.error
    try {
      const result = await (await this.module('connectionDiagnosis.js')).diagnoseConnection(this.options.home())
      return { ...result, can_preserve: false, requires_reboot: false,
        steps: result.service_verified ? [] : ['请检查当前服务地址和网络；需要更换身份时直接输入新配对码。'] }
    }
    catch (error) { return this.failure(error) }
  }
  async reconfigure(value: unknown): Promise<ConnectionRecoveryResult> {
    const input = value as Record<string, unknown> | null
    if (!input || input.confirmed !== true || !['register_new', 'new_device', 'continue_registration'].includes(String(input.mode))
      || (input.mode !== 'continue_registration' && (Object.keys(input).sort().join(',') !== 'confirmed,device_name,mode,pairing_code,server'
        || typeof input.server !== 'string' || typeof input.device_name !== 'string' || typeof input.pairing_code !== 'string' || !input.pairing_code))) throw new Error('请填写服务地址、设备名称和有效配对码')
    if (this.active) return { version: 1, status: 'action_required', new_device: false, diagnosis: issue('CONNECTING', '正在配置连接，请等待完成') }
    if (input.mode === 'continue_registration') {
      await this.resume()
      return { version: 1, status: this.error ? 'action_required' : 'complete', new_device: !this.error, diagnosis: this.error ?? issue('VERIFIED', '设备连接已完成', true) }
    }
    this.active = true; clearTimeout(this.retry); this.retry = undefined
    try {
      const store = await this.module('cleanRegistration.js')
      await store.withCleanRegistration(this.options.metadataHome, async () => {
        // An uncertain request is resumed before accepting another code.
        let r = await store.readCleanRegistration(this.options.metadataHome).catch(() => null)
        // A deliberate new server is a new connection intent. An unavailable
        // former enterprise must not prevent registering with the new one.
        if (r && String(input.server).replace(/\/+$/, '') !== r.server.replace(/\/+$/, '')) r = null
        if (r) {
          if (r.phase === 'requested') await this.requireStoppedExecution()
          try { await store.pairCleanRegistration(this.options.metadataHome, r) }
          catch (error) {
            const e = error as { code?: string; status?: number; name?: string }
            if (!(e.code === 'PAIRING_CODE_REQUIRED' || e.name === 'DeviceRevokedError' || e.status === 400 || e.status === 401 || e.status === 422)) throw error
            r = null
          }
        }
        if (!r) {
          await this.requireStoppedExecution()
          r = await store.beginCleanRegistration(this.options.metadataHome, input, [this.options.home(), this.options.previousHome, this.options.legacyHome].filter(Boolean))
          await store.pairCleanRegistration(this.options.metadataHome, r, input.pairing_code)
        }
        await this.activate(store, r)
      })
      this.error = null
      return { version: 1, status: 'complete', new_device: true, diagnosis: issue('VERIFIED', '新设备已连接，旧配置已停止使用', true) }
    } catch (error) {
      this.error = this.failure(error)
      return { version: 1, status: 'action_required', new_device: false, diagnosis: this.error }
    } finally { this.active = false; this.schedule() }
  }
  dispose(): void { this.disposed = true; clearTimeout(this.retry) }
}
