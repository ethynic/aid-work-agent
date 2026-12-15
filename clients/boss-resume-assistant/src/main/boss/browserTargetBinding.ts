/** Local opaque references keep a recovery sequence on its original CDP target. */
import { createHash, randomUUID } from 'node:crypto'
import { readFile, writeFile, lstat, realpath, unlink, rename } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { CodedOperationError } from '../operations/types.js'
import { ensureCacheDirectory, LocalCacheError } from './cacheDirectory.js'
import type { FilterSpec } from './FilterSetter.js'

const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i
export interface BrowserPageContext {
  entry_url: string
  account_ref?: string
  job_name?: string
  filters?: { clear: true } | { spec: FilterSpec }
  browser_instance?: string
  managed_profile_dir?: string
}
export interface BrowserTargetBinding { target_id: string; cdp_port: number; page_context?: BrowserPageContext; restore_pending?: boolean }
const root = join(tmpdir(), 'aid-boss-targets')
const targetIndex = (port: number, target: string) => join(root, `${createHash('sha256').update(`${port}:${target}`).digest('hex')}.target`)
async function bindingLockName(ref: string): Promise<string> {
  const identity = `${process.platform === 'win32' ? (await realpath(root)).toLowerCase() : resolve(root)}:${ref.toLowerCase()}`
  const digest = createHash('sha256').update(identity).digest('hex')
  if (process.platform === 'win32') return `\\\\.\\pipe\\AidWorkAgent.BossTarget.${digest}`
  const [major, minor] = process.versions.node.split('.').map(Number)
  if (process.platform === 'linux' && (major! > 20 || major === 20 && minor! >= 8)) return `\0aid-boss-target-${digest}`
  throw new CodedOperationError('INTERNAL_ERROR', '本机页面绑定锁需要 Windows，或使用 Node 20.8+ 的 Linux 开发环境')
}
export function targetBindingStale(): CodedOperationError {
  return new CodedOperationError('UI_CHANGED', '原 BOSS 标签绑定已失效，未重新选择其他标签或投递输入', { recovery_action_error: 'STALE_OBSERVATION', input_status: 'not_started' })
}
function validBinding(value: unknown): value is BrowserTargetBinding {
  if (!value || typeof value !== 'object') return false
  const b = value as BrowserTargetBinding
  return typeof b.target_id === 'string' && !!b.target_id && b.target_id.length <= 256 && !/[\x00-\x1f]/.test(b.target_id)
    && Number.isInteger(b.cdp_port) && b.cdp_port > 0 && b.cdp_port <= 65535
    && (b.restore_pending === undefined || typeof b.restore_pending === 'boolean')
    && (b.page_context === undefined || validPageContext(b.page_context))
}
function validPageContext(value: BrowserPageContext): boolean {
  if (!value || typeof value !== 'object' || value.account_ref !== undefined && !/^[a-f0-9]{64}$/.test(value.account_ref)) return false
  if (!['https://www.zhipin.com/web/chat/recommend', 'https://www.zhipin.com/web/chat/index'].includes(value.entry_url)) return false
  return (value.job_name === undefined || typeof value.job_name === 'string' && !!value.job_name.trim() && value.job_name.length <= 100)
    && (value.browser_instance === undefined || /^[a-f0-9]{64}$/.test(value.browser_instance))
    && (value.managed_profile_dir === undefined || typeof value.managed_profile_dir === 'string' && /^[A-Za-z]:[\\/]/.test(value.managed_profile_dir))
}
function storageError(error: unknown): never {
  if (error instanceof CodedOperationError || !(error as NodeJS.ErrnoException)?.code) throw error
  throw new LocalCacheError('本机 BOSS 标签绑定文件读写失败')
}
function damaged(): CodedOperationError {
  return new LocalCacheError('本机 BOSS 标签绑定记录损坏')
}
async function readBindingFile(path: string): Promise<string> {
  if (!(await lstat(path)).isFile()) throw new LocalCacheError('本机 BOSS 标签绑定路径不是普通文件')
  return readFile(path, 'utf8')
}
export async function rememberBrowserTarget(targetId: string, cdpPort: number): Promise<string> {
  const binding = { target_id: targetId, cdp_port: cdpPort }
  if (!validBinding(binding)) throw targetBindingStale()
  ensureCacheDirectory(root, '本机 BOSS 标签绑定目录')
  return remember(binding).catch(storageError)
}
async function remember(binding: BrowserTargetBinding): Promise<string> {
  const { target_id: targetId, cdp_port: cdpPort } = binding
  const index = targetIndex(cdpPort, targetId)
  const existing = async (): Promise<string> => {
    const ref = await readBindingFile(index)
    if (!UUID.test(ref)) throw damaged()
    const value = await readBinding(ref, cdpPort, damaged)
    if (value.target_id !== targetId) throw damaged()
    return ref
  }
  try { return await existing() }
  catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error }
  const ref = randomUUID(), file = join(root, `${ref}.json`)
  await writeFile(file, JSON.stringify(binding), { flag: 'wx', mode: 0o600 })
  try { await writeFile(index, ref, { flag: 'wx', mode: 0o600 }); return ref }
  catch (error) {
    await unlink(file)
    if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error
    return existing()
  }
}
export async function resolveBrowserTarget(ref: string, cdpPort: number): Promise<BrowserTargetBinding> {
  if (!UUID.test(ref)) throw targetBindingStale()
  ensureCacheDirectory(root, '本机 BOSS 标签绑定目录')
  return readBinding(ref, cdpPort)
}
async function readBinding(ref: string, cdpPort: number, mismatch = targetBindingStale): Promise<BrowserTargetBinding> {
  try {
    const file = join(root, `${ref.toLowerCase()}.json`)
    const binding: unknown = JSON.parse(await readBindingFile(file))
    if (!validBinding(binding)) throw damaged()
    if (binding.cdp_port !== cdpPort) throw mismatch()
    return binding
  } catch (error) {
    if (error instanceof SyntaxError) throw damaged()
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') throw mismatch()
    storageError(error)
  }
}

/** Same opaque business binding; a changed target is installed only by its guarded recovery owner. */
export async function updateBrowserTarget(ref: string, port: number, expectedTarget: string,
  update: (binding: BrowserTargetBinding) => BrowserTargetBinding): Promise<void> {
  if (!UUID.test(ref)) throw targetBindingStale()
  ensureCacheDirectory(root, '本机 BOSS 标签绑定目录')
  const name = await bindingLockName(ref).catch(storageError)
  // Kernel-owned IPC reservation follows the existing Runtime desktop-lock
  // pattern. A crashed owner leaves no file to reap, so contenders cannot race
  // while deleting a dead owner's lock or steal an old but live lock by TTL.
  const lock = createServer(socket => socket.destroy())
  let lockError: Error | undefined
  lock.on('error', error => { lockError = error })
  try {
    await new Promise<void>((accept, reject) => {
      lock.once('error', reject)
      lock.listen(name, () => { lock.off('error', reject); accept() })
    })
  } catch (error) {
    lock.close()
    if ((error as NodeJS.ErrnoException).code === 'EADDRINUSE') throw new CodedOperationError('BUSY', '原 BOSS 页面绑定正在更新，请稍后接续')
    throw new LocalCacheError('本机页面绑定锁无法创建')
  }
  const assertHeld = () => {
    if (lockError || !lock.listening) throw new LocalCacheError('本机页面绑定锁已失效，未提交绑定更新')
  }
  const temporary = join(root, `${ref.toLowerCase()}.${randomUUID()}.tmp`)
  let createdIndex: string | undefined
  let installed = false
  try {
    const current = await readBinding(ref, port)
    if (current.target_id !== expectedTarget) throw targetBindingStale()
    const next = update(current)
    assertHeld()
    if (!validBinding(next) || next.cdp_port !== port) throw damaged()
    if (next.target_id !== current.target_id) {
      const index = targetIndex(port, next.target_id)
      try { await writeFile(index, ref, { flag: 'wx', mode: 0o600 }); createdIndex = index }
      catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error
        if (await readBindingFile(index) !== ref) throw targetBindingStale()
      }
    }
    await writeFile(temporary, JSON.stringify(next), { flag: 'wx', mode: 0o600 })
    assertHeld()
    await rename(temporary, join(root, `${ref.toLowerCase()}.json`))
    installed = true
    if (next.target_id !== current.target_id) {
      const oldIndex = targetIndex(port, current.target_id)
      if (await readBindingFile(oldIndex).catch(() => undefined) === ref) await unlink(oldIndex)
    }
  } catch (error) {
    storageError(error)
  } finally {
    if (createdIndex && !installed) await unlink(createdIndex).catch(() => {})
    await unlink(temporary).catch(() => {})
    await new Promise<void>((accept, reject) => lock.close(error => error ? reject(error) : accept()))
  }
}
