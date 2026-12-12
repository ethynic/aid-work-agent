import { createHash, randomUUID } from 'node:crypto'
import { lstat, mkdir, readFile, readdir, rename, unlink, utimes, writeFile } from 'node:fs/promises'
import { isAbsolute, join, resolve } from 'node:path'
import { dpapiProtect, dpapiUnprotect } from '@aid/local-tool-host-core/legacy/dpapi'
import { desktopLockName, withDesktopLock } from '@aid/local-tool-host-core/legacy/desktopLock'

export function digest(...parts: unknown[]) {
  return createHash('sha256').update(JSON.stringify(parts)).digest('hex')
}

export class StorageError extends Error {}
export const day = 24 * 60 * 60 * 1000

export const receiptRetention = 7 * day

function defaultRoot() {
  const local = process.env.LOCALAPPDATA
  if (!local || !isAbsolute(local)) throw new StorageError()
  return join(local, 'AidWork', 'zhaopin-cli', 'v1')
}

// 只回收格式可识别、已明确结算的回执。旧记录缺少确定时间时不猜测。
function expiresAt(row: { status?: string; settledAt?: number }) {
  return (row?.status === 'confirmed' || row?.status === 'rejected') && Number.isSafeInteger(row.settledAt)
    ? row.settledAt! + receiptRetention : Infinity
}

// 仅内部测试可注入根目录和时钟。业务参数不参与本机路径构造。
export class Records {
  constructor(private readonly root = defaultRoot(), readonly now = Date.now) {
    this.root = resolve(root)
  }

  private lock(id: string) {
    return desktopLockName('zhaopin_' + digest(this.root.toLowerCase(), id))
  }

  exclusive<T>(key: string, signal: AbortSignal, fn: () => Promise<T>) {
    return withDesktopLock(this.lock(digest(key)), fn, { timeoutMs: 0, signal })
  }

  private async load(id: string) {
    let raw: string
    try {
      raw = await readFile(join(this.root, id + '.dat'), 'utf8')
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined
      throw new StorageError()
    }
    try {
      const row = JSON.parse(await dpapiUnprotect(raw))
      if (row.version !== 1 || typeof row.key !== 'string' || digest(row.key) !== id || !row.data) throw new StorageError()
      return row as { key: string; data: object & { expires?: number } }
    } catch {
      throw new StorageError()
    }
  }

  async get<T>(key: string): Promise<T | undefined> {
    const data = (await this.load(digest(key)))?.data
    if (key.startsWith('send:') && Array.isArray(data)) {
      return data.filter(row => expiresAt(row) > this.now()) as T
    }
    return data as T | undefined
  }

  async put(key: string, data: object) {
    const file = join(this.root, digest(key) + '.dat')
    const temp = file + '.' + randomUUID() + '.tmp'
    try {
      const raw = await dpapiProtect(JSON.stringify({ version: 1, key, data }))
      await mkdir(this.root, { recursive: true })
      await writeFile(temp, raw, { flag: 'wx', flush: true })
      // 修改时间只作下一次回收检查的提示，实际删除必须重新读取受保护的期限。
      const due = key.startsWith('send:') && Array.isArray(data)
        ? data.reduce((time, row) => Math.min(time, expiresAt(row)), this.now() + receiptRetention)
        : 'expires' in data ? data.expires : undefined
      if (typeof due === 'number') await utimes(temp, new Date(), new Date(due))
      await rename(temp, file)
    } catch {
      await unlink(temp).catch(() => {})
      throw new StorageError()
    }
  }

  // 按文件名抽样，跨 CLI 进程不总是取相同的首批。每轮最多检查 32 个时间提示、解密 3 份。
  async cleanup(signal?: AbortSignal) {
    let entries: string[]
    try { entries = (await readdir(this.root)).filter(file => /^[a-f0-9]{64}\.dat$/.test(file)) }
    catch { return }
    const start = Math.floor(Math.random() * entries.length)
    let budget = 3
    for (let i = 0; i < Math.min(entries.length, 32) && budget && !signal?.aborted; i++) {
      const file = entries[(start + i) % entries.length]!
      const id = file.slice(0, -4)
      const path = join(this.root, file)
      try {
        const stat = await lstat(path)
        if (!stat.isFile() || Math.floor(stat.mtimeMs) > this.now()) continue
        await withDesktopLock(this.lock(id), async () => {
          budget--
          const row = await this.load(id)
          if (!row) return
          const { key, data } = row
          if (key.startsWith('send:') && Array.isArray(data)) {
            const kept = data.filter(item => expiresAt(item) > this.now())
            if (!kept.length) await unlink(path)
            else if (kept.length < data.length) await this.put(key, kept)
          } else if (/^(page|batch|preview):/.test(key) && Number.isSafeInteger(data.expires) && data.expires! <= this.now()) {
            await unlink(path)
          }
        }, { timeoutMs: 0, signal })
      } catch { /* 活动、损坏或不可访问的文件不影响当前任务 */ }
    }
  }
}
