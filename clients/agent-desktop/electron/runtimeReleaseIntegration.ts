import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { constants } from 'node:fs'
import { copyFile, lstat, mkdir, readFile, rename, rm } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { RuntimeReleaseError, compareReleaseVersions, validReleaseVersion, type RuntimeReleaseEntry } from './runtimeReleaseIndex.js'
import { readReleaseState, releaseBaseUrl, writeReleaseState, type ReleaseBinding } from './runtimeReleaseFiles.js'
import type { RuntimePluginInventory } from './runtimeReleases.js'
import type { RuntimeSelections } from './runtimeSelection.js'

export interface OnlineHost {
  readonly instanceId: string | null
  request(request: { request_id: string; method: string; params: Record<string, string> }): Promise<{ code: number; result: unknown }>
}

const object = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value))
const recordId = /^[0-9a-f-]{36}$/i
const readHost = (host: OnlineHost, method: string, params: Record<string, string> = {}) => host.request({ request_id: randomUUID(), method, params })

async function privateFile(file: string): Promise<string> {
  const stat = await lstat(file)
  if (!stat.isFile() || stat.size < 1 || stat.size > 64 * 1024) throw new Error('Invalid Runtime release identity file')
  return readFile(file, 'utf8')
}

export async function readRuntimeReleaseBinding(home: string | null, unprotect: (value: string) => Promise<string>): Promise<ReleaseBinding | null> {
  if (!home) return null
  try {
    const config = JSON.parse(await privateFile(path.join(home, 'config.json')))
    if (!object(config) || typeof config.server !== 'string' || typeof config.device_id !== 'string'
        || !recordId.test(config.device_id) || !releaseBaseUrl(config.server)) {
      if (object(config) && typeof config.server === 'string' && typeof config.device_id === 'string' && recordId.test(config.device_id)) {
        throw new RuntimeReleaseError('在线发行功能仅支持 HTTPS 配对服务器。')
      }
      return null
    }
    const token = await unprotect(await privateFile(path.join(home, 'credentials.bin')))
    if (!/^[^\x00-\x20\x7f]{1,4096}$/.test(token)) return null
    return { server: config.server, deviceId: config.device_id, token }
  } catch (error) {
    if (error instanceof RuntimeReleaseError) throw error
    return null
  }
}

export async function readRuntimeReleaseInventory(host: OnlineHost): Promise<RuntimePluginInventory> {
  const description = await readHost(host, 'describe')
  const replies = await readHost(host, 'plugins.list')
  if (description.code !== 0 || !object(description.result) || replies.code !== 0
      || !object(replies.result) || replies.result.instance_id !== host.instanceId || !Array.isArray(replies.result.plugins)) {
    throw new RuntimeReleaseError('本机插件清单暂时不可用。')
  }
  const plugins: RuntimePluginInventory['plugins'] = []
  for (const entry of replies.result.plugins) {
    if (!object(entry) || typeof entry.plugin_id !== 'string' || (entry.version !== undefined && typeof entry.version !== 'string')) {
      throw new RuntimeReleaseError('本机插件清单格式无效。')
    }
    plugins.push({ plugin_id: entry.plugin_id, version: entry.version })
  }
  return { hostVersion: typeof description.result.host_version === 'string' ? description.result.host_version : undefined, plugins }
}

interface PluginIntent { requestKey: string; selectionRef: string; operationId?: string }
function readPluginIntent(file: string): PluginIntent | undefined {
  const input = readReleaseState(file)
  if (input === undefined) return undefined
  if (!object(input) || typeof input.requestKey !== 'string' || !recordId.test(input.requestKey)
      || typeof input.selectionRef !== 'string' || !recordId.test(input.selectionRef)
      || (input.operationId !== undefined && (typeof input.operationId !== 'string' || !recordId.test(input.operationId)))) {
    throw new RuntimeReleaseError('本机插件操作记录格式无效。')
  }
  return { requestKey: input.requestKey, selectionRef: input.selectionRef, operationId: input.operationId }
}

export async function installApprovedPlugin(options: {
  host: OnlineHost; selections: Pick<RuntimeSelections, 'choose'>; current: () => boolean; owner: number;
  entry: RuntimeReleaseEntry; file: string; operationFile: string
  requireInstalled: boolean
}): Promise<'installed' | 'waiting'> {
  const { host, selections, current, owner, entry, file, operationFile } = options
  const assertCurrent = () => {
    if (!current()) throw new RuntimeReleaseError('本机连接已变更，请重新检查插件。')
  }
  const doRequest = async (method: string, params?: Record<string, string>) => {
    assertCurrent()
    const answer = await readHost(host, method, params)
    assertCurrent()
    return answer
  }
  const inventory = await readRuntimeReleaseInventory(host)
  assertCurrent()
  const installed = inventory.plugins.find(plugin => plugin.plugin_id === entry.id)
  if (installed && (!validReleaseVersion(installed.version) || compareReleaseVersions(installed.version, entry.version) >= 0)) return 'installed'
  if (!installed && options.requireInstalled) throw new RuntimeReleaseError('插件已从本机卸载，升级已取消。')
  let intent = readPluginIntent(operationFile)
  if (!intent) {
    const state = await doRequest('getState')
    if (state.code !== 0 || !object(state.result) || state.result.instance_id !== host.instanceId) throw new RuntimeReleaseError('无法核对 Runtime 的执行状态。')
    if (state.result.state === 'running') {
      const summary = await doRequest('execution.summary')
      if (summary.code !== 0 || !object(summary.result) || summary.result.instance_id !== host.instanceId
          || !Array.isArray(summary.result.active) || summary.result.active.length) return 'waiting'
    } else if (state.result.state !== 'stopped') return 'waiting'
    const instance = host.instanceId
    if (!instance) throw new RuntimeReleaseError('本机 Runtime 尚未就绪。')
    const requestKey = randomUUID()
    const selection = await selections.choose(file, owner, instance, requestKey, { size: entry.bytes, sha256: entry.sha256,
      onlineRelease: { plugin_id: entry.id, version: entry.version, require_installed: options.requireInstalled } })
    assertCurrent()
    if (instance !== host.instanceId) throw new RuntimeReleaseError('本机 Runtime 已重新连接，请重试。')
    intent = { requestKey, selectionRef: selection.selection_ref }
    writeReleaseState(operationFile, intent)
  }
  if (!intent.operationId) {
    const accepted = await doRequest('plugins.import', { request_key: intent.requestKey, selection_ref: intent.selectionRef })
    if (accepted.code !== 0) {
      // A verified reply rejecting admission has no operation to poll.
      await rm(operationFile, { force: true })
      throw new RuntimeReleaseError('本机插件安装未受理，请重试。')
    }
    const operation = accepted.result
    if (!object(operation) || typeof operation.operation_id !== 'string' || !recordId.test(operation.operation_id)) {
      throw new RuntimeReleaseError('无法核对插件安装结果，已保留原请求。')
    }
    intent.operationId = operation.operation_id
    writeReleaseState(operationFile, intent)
  }
  for (let attempt = 0; attempt < 15; attempt++) {
    const checked = await doRequest('operations.get', { operation_id: intent.operationId })
    if (checked.code !== 0 || !object(checked.result) || checked.result.operation_id !== intent.operationId || checked.result.operation !== 'import') {
      throw new RuntimeReleaseError('无法核对插件安装结果，已保留原请求。')
    }
    if (checked.result.status === 'succeeded') {
      const refreshed = await readRuntimeReleaseInventory(host)
      assertCurrent()
      const version = refreshed.plugins.find(plugin => plugin.plugin_id === entry.id)?.version
      if (version !== entry.version) throw new RuntimeReleaseError('插件实际版本与批准的发行记录不匹配。')
      await rm(operationFile, { force: true })
      return 'installed'
    }
    if (checked.result.status === 'reconciling') return 'waiting'
    if (checked.result.status !== 'running') {
      if (checked.result.status === 'failed') await rm(operationFile, { force: true })
      throw new RuntimeReleaseError('插件更新未完成，请查看本机插件状态后重试。')
    }
    await delay(1_000)
  }
  return 'waiting'
}

/** Spawn the user's interactive installer only after this App has really exited. */
export async function scheduleRuntimeInstaller(file: string, entry: RuntimeReleaseEntry, options: {
  nodeExecutable: string; stateDirectory: string; systemRoot: string; pid: number; executable: string; expiresAt: number
}): Promise<void> {
  const prompt = Buffer.from(JSON.stringify({ file, pid: options.pid, executable: options.executable, bytes: entry.bytes,
    sha256: entry.sha256, expiresAt: options.expiresAt }), 'utf8').toString('base64')
  const script = [
    "$ErrorActionPreference='Stop'",
    "$spec=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + prompt + "')) | ConvertFrom-Json",
    '$owner=Get-Process -Id $spec.pid -ErrorAction SilentlyContinue',
    'if ($owner) { if ($owner.Path -ne $spec.executable -or -not $owner.WaitForExit(45000)) { exit 1 } }',
    '$stream=[IO.File]::Open($spec.file,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)',
    'try {',
    'if ($stream.Length -ne $spec.bytes) { exit 1 }',
    '$hash=[Security.Cryptography.SHA256]::Create()',
    "if ([BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-','') -ne $spec.sha256) { exit 1 }",
    'if ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -ge $spec.expiresAt) { exit 1 }',
    'Start-Process -FilePath $spec.file -Wait',
    '} finally { $stream.Dispose() }',
  ].join('\r\n')
  const executable = path.join(options.systemRoot, 'System32/WindowsPowerShell/v1.0/powershell.exe')
  // Windows PowerShell 5.1 needs a non-detached process. The bundled Node
  // keeps that process and the interactive installer alive beyond this App.
  const launcher = [
    "const { spawnSync } = require('node:child_process')",
    'const [executable, ...args] = process.argv.slice(1)',
    "const result = spawnSync(executable, args, { windowsHide: true, stdio: 'ignore' })",
    'process.exitCode = result.status ?? 1',
  ].join('\n')
  const env = { ...process.env }
  for (const key of Object.keys(env)) if (/^NODE_(OPTIONS|PATH)$/i.test(key)) delete env[key]
  // An executing Windows image locks its file. Keep the helper outside the
  // installation tree so the installer can replace the bundled Node.
  const helperDirectory = path.join(options.stateDirectory, 'windows-handoff')
  await mkdir(helperDirectory, { recursive: true })
  if (!(await lstat(helperDirectory)).isDirectory()) throw new RuntimeReleaseError('本机安装交接目录不可用。')
  const stagedNode = path.join(helperDirectory, 'node.exe')
  const temporary = path.join(helperDirectory, randomUUID() + '.tmp')
  try {
    await copyFile(options.nodeExecutable, temporary, constants.COPYFILE_EXCL)
    await rename(temporary, stagedNode)
  } finally { await rm(temporary, { force: true }).catch(() => {}) }
  await new Promise<void>((resolve, reject) => {
    const child = spawn(stagedNode,
      ['-e', launcher, '--', executable, '-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')],
      { cwd: helperDirectory, detached: true, windowsHide: true, stdio: 'ignore', env })
    child.once('error', () => reject(new RuntimeReleaseError('无法打开 Windows 安装包。')))
    child.once('spawn', () => { child.unref(); resolve() })
  })
}
