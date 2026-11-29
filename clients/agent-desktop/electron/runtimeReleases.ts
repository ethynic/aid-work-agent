import type { KeyObject } from 'node:crypto'
import path from 'node:path'
import { compatibleRelease, compareReleaseVersions, releasePublicKey, RuntimeReleaseError, validReleaseVersion, verifyReleaseIndex,
  type ReleaseChannel, type RuntimeReleaseEntry, type RuntimeReleaseIndex } from './runtimeReleaseIndex.js'
import { downloadRuntimeRelease, fetchReleaseEnvelope, readReleaseState, releaseBaseUrl, releaseScope, verifyReleaseFile, writeReleaseState,
  type ReleaseBinding } from './runtimeReleaseFiles.js'

export interface RuntimeUpdatePreferences { runtime: boolean; plugins: boolean }
export interface RuntimeCatalogEntry {
  id: string
  version: string
  installedVersion?: string
  action: 'install' | 'upgrade' | 'installed'
}
export interface RuntimeReleaseView {
  channel: ReleaseChannel
  currentVersion: string
  preferences: RuntimeUpdatePreferences
  available: boolean
  busy: boolean
  catalog: RuntimeCatalogEntry[]
  runtime?: { version: string; status: 'available' | 'downloading' | 'downloaded'; percent?: number }
  plugin?: { id: string; version: string; status: 'downloading' | 'waiting' | 'installing' | 'installed'; percent?: number }
  install?: { version: string; status: 'awaiting' | 'completed' }
  message?: string
}

export interface RuntimePluginInventory {
  hostVersion?: string
  plugins: { plugin_id: string; version?: string }[]
}

interface ReleaseOptions {
  channel: ReleaseChannel
  currentVersion: string
  directory: string
  publicKey?: string
  binding(): Promise<ReleaseBinding | null>
  inventory(): Promise<RuntimePluginInventory>
  installPlugin(entry: RuntimeReleaseEntry, file: string, operationFile: string, requireInstalled: boolean): Promise<'installed' | 'waiting'>
  openInstaller(entry: RuntimeReleaseEntry, file: string, markPending: () => void, expiresAt: number): Promise<void>
  onChange?(view: RuntimeReleaseView): void
  transport?: typeof globalThis.fetch
  now?: () => number
}

interface ReleaseSession { baseUrl: string; scope: string; binding: ReleaseBinding; signal: AbortSignal }
interface ReleaseCatalog { session: ReleaseSession; expiresAt: number; runtime?: RuntimeReleaseEntry; entries: Map<string, RuntimeReleaseEntry> }
const DEFAULT_PREFERENCES: RuntimeUpdatePreferences = { runtime: false, plugins: false }
const CHECK_INTERVAL_MS = 15 * 60_000

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : undefined
}

function preferences(value: unknown): RuntimeUpdatePreferences | null {
  const input = record(value)
  return input && Object.keys(input).length === 2 && typeof input.runtime === 'boolean' && typeof input.plugins === 'boolean'
    ? { runtime: input.runtime, plugins: input.plugins } : null
}

function safeMessage(error: unknown): string {
  return error instanceof RuntimeReleaseError ? error.message : '本机更新操作未完成，请检查网络或重试。'
}

function newestReleases(entries: RuntimeReleaseEntry[], runtime: string, host?: string): Map<string, RuntimeReleaseEntry> {
  const latest = new Map<string, RuntimeReleaseEntry>()
  for (const entry of entries) {
    if (!compatibleRelease(entry, runtime, host)) continue
    const key = entry.kind + '/' + entry.id
    const prior = latest.get(key)
    if (!prior || compareReleaseVersions(entry.version, prior.version) > 0) latest.set(key, entry)
  }
  return latest
}

export class RuntimeReleases {
  private key?: KeyObject
  private active?: AbortController
  private timer?: ReturnType<typeof setInterval>
  private stopped = false
  private bindingVersion = 0
  private view: RuntimeReleaseView
  private readonly transport: typeof globalThis.fetch
  private readonly now: () => number
  private readonly preferencesFile: string
  private readonly artifactDirectory: string

  constructor(private readonly options: ReleaseOptions) {
    this.transport = options.transport ?? globalThis.fetch
    this.now = options.now ?? Date.now
    this.preferencesFile = path.join(options.directory, 'preferences.json')
    this.artifactDirectory = path.join(options.directory, 'artifacts')
    try { if (options.publicKey) this.key = releasePublicKey(options.publicKey) } catch { /* An invalid public resource disables online updates. */ }
    let saved: RuntimeUpdatePreferences | null = null
    try { saved = preferences(readReleaseState(this.preferencesFile)) } catch { /* Preserve the old file and fall back to manual updates. */ }
    this.view = {
      channel: options.channel, currentVersion: options.currentVersion, preferences: saved ?? { ...DEFAULT_PREFERENCES },
      available: false, busy: false, catalog: [],
      ...(this.key ? {} : { message: '本安装包尚未配置在线发行公钥。' }),
    }
  }

  snapshot(): RuntimeReleaseView { return structuredClone(this.view) }

  private update(patch: Partial<RuntimeReleaseView>): void {
    Object.assign(this.view, patch)
    try { this.options.onChange?.(this.snapshot()) } catch { /* An unavailable window does not change release processing. */ }
  }

  start(): void {
    if (this.timer || this.stopped) return
    this.timer = setInterval(() => { void this.backgroundCheck() }, CHECK_INTERVAL_MS)
    this.timer.unref()
    void this.restoreInstallIntent()
    void this.backgroundCheck()
  }

  dispose(): void {
    this.stopped = true
    clearInterval(this.timer)
    this.active?.abort()
  }

  bindingChanged(): void {
    this.bindingVersion++
    this.active?.abort()
    this.update({ available: false, catalog: [], runtime: undefined, plugin: undefined, install: undefined,
      message: this.key ? undefined : '本安装包尚未配置在线发行公钥。' })
    void this.restoreInstallIntent()
    if (this.active) return
    void this.backgroundCheck()
  }

  setPreferences(value: unknown): void {
    const result = preferences(value)
    if (!result) throw new RuntimeReleaseError('更新设置格式无效。')
    writeReleaseState(this.preferencesFile, result)
    this.update({ preferences: result })
    void this.backgroundCheck()
  }

  private async backgroundCheck(): Promise<void> {
    if (!this.key || this.active || this.stopped || !Object.values(this.view.preferences).some(Boolean)) return
    await this.run(async signal => {
      const checked = await this.lookup(signal)
      if (checked.runtime && this.view.preferences.runtime && this.view.runtime?.status !== 'downloaded') {
        try { await this.download(checked.session, checked.runtime) }
        catch (error) { signal.throwIfAborted(); this.reportFailure(error) }
      }
      if (this.view.preferences.plugins) {
        const targets = this.view.catalog.filter(entry => entry.action === 'upgrade')
        for (const target of targets) {
          if (!this.view.preferences.plugins) break
          try {
            const fresh = await this.lookup(signal)
            const entry = fresh.entries.get('plugin/' + target.id)
            if (entry && this.view.catalog.some(item => item.id === target.id && item.action === 'upgrade')) {
              await this.applyPlugin(fresh.session, entry, true, true)
            }
          } catch (error) { signal.throwIfAborted(); this.reportFailure(error) }
        }
      }
    })
  }

  async check(): Promise<void> {
    await this.run(async signal => { await this.lookup(signal) })
  }

  async downloadRuntime(): Promise<void> {
    await this.run(async signal => {
      const checked = await this.lookup(signal)
      if (!checked.runtime) throw new RuntimeReleaseError('当前没有适用的 Runtime 更新。')
      await this.download(checked.session, checked.runtime)
    })
  }

  async openRuntimeInstaller(expectedVersion: unknown): Promise<void> {
    await this.run(async signal => {
      const checked = await this.lookup(signal)
      const entry = checked.runtime
      if (!entry || entry.version !== expectedVersion || this.view.runtime?.status !== 'downloaded') throw new RuntimeReleaseError('请先下载并校验当前批准的 Runtime 更新。')
      const file = this.artifactPath(entry)
      if (!await verifyReleaseFile(file, entry)) throw new RuntimeReleaseError('安装包已改变，请重新下载。')
      await this.assertCurrent(checked.session)
      if (this.now() >= checked.expiresAt) throw new RuntimeReleaseError('发行索引已过期，请重新检查。')
      await this.options.openInstaller(entry, file, () => {
        checked.session.signal.throwIfAborted()
        if (this.now() >= checked.expiresAt) throw new RuntimeReleaseError('发行索引已过期，请重新检查。')
        // This is an intent only. A process may stop before the installer applies.
        writeReleaseState(this.scopedFile(checked.session.scope, 'install'), { version: entry.version })
        this.update({ install: { version: entry.version, status: 'awaiting' } })
      }, checked.expiresAt)
    })
  }

  async installPlugin(value: unknown): Promise<void> {
    await this.run(async signal => {
      const input = record(value)
      if (!input || Object.keys(input).length !== 2 || typeof input.id !== 'string' || !validReleaseVersion(input.version)) {
        throw new RuntimeReleaseError('无法识别要安装的插件。')
      }
      const { id, version } = input
      const wasUpgrade = this.view.catalog.some(item => item.id === id && item.version === version && item.action === 'upgrade')
      const checked = await this.lookup(signal)
      const entry = checked.entries.get('plugin/' + id)
      const listed = this.view.catalog.find(item => item.id === id)
      if (entry?.version !== version || !listed || listed.action === 'installed' || (wasUpgrade && listed.action !== 'upgrade')) {
        throw new RuntimeReleaseError('当前版本无需升级，或该插件已从发行索引撤回。')
      }
      await this.applyPlugin(checked.session, entry, listed.action === 'upgrade')
    })
  }

  private async run(action: (signal: AbortSignal) => Promise<void>): Promise<void> {
    if (this.active || this.stopped) return
    const abort = new AbortController()
    this.active = abort
    this.update({ busy: true, message: undefined })
    try { await action(abort.signal) }
    catch (error) { if (!abort.signal.aborted) this.reportFailure(error) }
    finally { this.active = undefined; this.update({ busy: false }) }
  }

  private reportFailure(error: unknown): void {
    this.update({ message: safeMessage(error),
      ...(this.view.runtime?.status === 'downloading' ? { runtime: { version: this.view.runtime.version, status: 'available' } } : {}),
      ...(this.view.plugin?.status === 'downloading' || this.view.plugin?.status === 'installing' ? { plugin: undefined } : {}) })
  }

  private async session(signal: AbortSignal): Promise<ReleaseSession> {
    if (!this.key) throw new RuntimeReleaseError('本安装包尚未配置在线发行公钥。')
    const binding = await this.options.binding()
    if (!binding) throw new RuntimeReleaseError('配对设备后可访问插件中心和 Runtime 更新。')
    const baseUrl = releaseBaseUrl(binding.server)
    if (!baseUrl) throw new RuntimeReleaseError('在线发行功能仅支持 HTTPS 配对服务器。')
    signal.throwIfAborted()
    return { baseUrl, scope: releaseScope(baseUrl, binding.deviceId, this.options.channel), binding, signal }
  }

  private async assertCurrent(session: ReleaseSession): Promise<void> {
    session.signal.throwIfAborted()
    const current = await this.options.binding()
    session.signal.throwIfAborted()
    if (!current || current.deviceId !== session.binding.deviceId || current.token !== session.binding.token
        || releaseBaseUrl(current.server) !== session.baseUrl) {
      throw new RuntimeReleaseError('设备连接已变更，请重新检查发行版本。')
    }
  }

  private scopedFile(scope: string, kind: 'index' | 'install'): string {
    return path.join(this.options.directory, 'connections', scope, kind + '.json')
  }

  private rememberIndex(session: ReleaseSession, index: RuntimeReleaseIndex): void {
    const file = this.scopedFile(session.scope, 'index')
    const saved = readReleaseState(file)
    if (saved !== undefined) {
      const old = record(saved)
      if (!old || old.tenantId !== index.tenantId || typeof old.sequence !== 'number' || !Number.isSafeInteger(old.sequence)
          || old.sequence < 1 || typeof old.digest !== 'string' || !/^[a-f0-9]{64}$/.test(old.digest)) {
        throw new RuntimeReleaseError('本机发行范围记录无法确认。')
      }
      if (old.sequence > index.sequence || (old.sequence === index.sequence && old.digest !== index.digest)) {
        throw new RuntimeReleaseError('发行索引版本回退或内容冲突。')
      }
      if (old.sequence === index.sequence) return
    }
    writeReleaseState(file, { tenantId: index.tenantId, sequence: index.sequence, digest: index.digest })
  }

  private async lookup(signal: AbortSignal): Promise<ReleaseCatalog> {
    try { return await this.readApprovedCatalog(signal) }
    catch (error) {
      this.update({ available: false, catalog: [], runtime: undefined })
      throw error
    }
  }

  private async readApprovedCatalog(signal: AbortSignal): Promise<ReleaseCatalog> {
    const session = await this.session(signal)
    this.readInstallIntent(session.scope)
    const raw = await fetchReleaseEnvelope(this.transport, session.baseUrl, this.options.channel, session.binding.token, signal)
    const index = verifyReleaseIndex(raw, this.key!, { channel: this.options.channel, deviceId: session.binding.deviceId, now: this.now() })
    await this.assertCurrent(session)
    this.rememberIndex(session, index)
    const inventory = await this.options.inventory().catch(() => ({ plugins: [] as RuntimePluginInventory['plugins'], unavailable: true }))
    await this.assertCurrent(session)
    const currentVersion = this.options.currentVersion
    const entries = newestReleases(index.entries, currentVersion, 'hostVersion' in inventory ? inventory.hostVersion : undefined)
    const candidate = entries.get('runtime/runtime')
    const runtime = candidate && candidate.kind === 'runtime' && compareReleaseVersions(candidate.version, currentVersion) > 0
      ? candidate : undefined
    const catalog: RuntimeCatalogEntry[] = []
    if (!('unavailable' in inventory)) {
      for (const entry of entries.values()) {
        if (entry.kind !== 'plugin') continue
        const installed = inventory.plugins.find(plugin => plugin.plugin_id === entry.id)
        const action = !installed ? 'install' : validReleaseVersion(installed.version)
          && compareReleaseVersions(entry.version, installed.version) > 0 ? 'upgrade' : 'installed'
        catalog.push({ id: entry.id, version: entry.version, installedVersion: installed?.version, action })
      }
    }
    const downloaded = runtime && await verifyReleaseFile(this.artifactPath(runtime), runtime)
    await this.assertCurrent(session)
    const pending = this.view.plugin
    const installed = pending?.status === 'waiting' && inventory.plugins.some(item => item.plugin_id === pending.id && item.version === pending.version)
    this.update({ available: true, catalog,
      runtime: runtime ? { version: runtime.version, status: downloaded ? 'downloaded' : 'available' } : undefined,
      ...(installed ? { plugin: { ...pending, status: 'installed' } } : {}),
    })
    return { session, entries, runtime, expiresAt: index.expiresAt }
  }

  private readInstallIntent(scope: string): void {
    const pending = record(readReleaseState(this.scopedFile(scope, 'install')))
    this.update({ install: validReleaseVersion(pending?.version) ? {
      version: pending.version, status: compareReleaseVersions(this.options.currentVersion, pending.version) >= 0 ? 'completed' : 'awaiting',
    } : undefined })
  }

  private async restoreInstallIntent(): Promise<void> {
    if (!this.key || this.stopped) return
    const bindingVersion = this.bindingVersion
    try {
      const binding = await this.options.binding()
      if (!binding || this.stopped || bindingVersion !== this.bindingVersion) return
      const baseUrl = releaseBaseUrl(binding.server)
      if (baseUrl) this.readInstallIntent(releaseScope(baseUrl, binding.deviceId, this.options.channel))
    } catch { /* A manual check can surface binding or disk errors. */ }
  }

  private artifactPath(entry: RuntimeReleaseEntry): string {
    return path.join(this.artifactDirectory, entry.artifact_id, entry.filename)
  }

  private async download(session: ReleaseSession, entry: RuntimeReleaseEntry): Promise<string> {
    await this.assertCurrent(session)
    let previousPercent = -1
    const file = await downloadRuntimeRelease({
      directory: this.artifactDirectory, entry, baseUrl: session.baseUrl, token: session.binding.token, channel: this.options.channel,
      transport: this.transport, signal: session.signal, progress: received => {
        const percent = Math.floor(received * 100 / entry.bytes)
        if (percent === previousPercent) return
        previousPercent = percent
        if (entry.kind === 'runtime') this.update({ runtime: { version: entry.version, status: 'downloading', percent } })
        else this.update({ plugin: { id: entry.id, version: entry.version, status: 'downloading', percent } })
      },
    })
    await this.assertCurrent(session)
    if (entry.kind === 'runtime') this.update({ runtime: { version: entry.version, status: 'downloaded' } })
    return file
  }

  private async applyPlugin(session: ReleaseSession, entry: RuntimeReleaseEntry, requireInstalled: boolean, automatic = false): Promise<void> {
    const file = await this.download(session, entry)
    const current = await this.lookup(session.signal)
    if (current.session.scope !== session.scope || current.entries.get('plugin/' + entry.id)?.artifact_id !== entry.artifact_id
        || !this.view.catalog.some(item => item.id === entry.id && (requireInstalled ? item.action === 'upgrade' : item.action !== 'installed'))) {
      throw new RuntimeReleaseError('插件发行已变更或撤回，请重新检查。')
    }
    await this.assertCurrent(session)
    if (this.now() >= current.expiresAt) throw new RuntimeReleaseError('发行索引已过期，请重新检查。')
    if (automatic && !this.view.preferences.plugins) { this.update({ plugin: undefined }); return }
    this.update({ plugin: { id: entry.id, version: entry.version, status: 'installing' } })
    const operationFile = path.join(this.options.directory, 'connections', session.scope, 'plugin-' + entry.artifact_id + '.json')
    const result = await this.options.installPlugin(entry, file, operationFile, requireInstalled)
    await this.assertCurrent(session)
    this.update({ plugin: { id: entry.id, version: entry.version, status: result } })
    if (result === 'installed') await this.lookup(session.signal)
  }
}
