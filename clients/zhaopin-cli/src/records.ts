import { createHash, randomUUID } from 'node:crypto'
import { mkdir, readFile, rename, unlink, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { dpapiProtect, dpapiUnprotect } from '@aid/local-tool-host-core/legacy/dpapi'
import { desktopLockName, withDesktopLock } from '@aid/local-tool-host-core/legacy/desktopLock'

export function digest(...parts: unknown[]) {
  return createHash('sha256').update(JSON.stringify(parts)).digest('hex')
}

export class StorageError extends Error {}
export const day = 24 * 60 * 60 * 1000

// 根目录由宿主提供，不接受命令参数。记录键按作用域派生，文件与锁均不出现业务文本。
export class Records {
  constructor(private readonly root: string, readonly now = Date.now) {
    this.root = resolve(root)
  }

  exclusive<T>(key: string, signal: AbortSignal, fn: () => Promise<T>) {
    const name = desktopLockName('zhaopin_' + digest(this.root.toLowerCase(), key))
    return withDesktopLock(name, fn, { timeoutMs: 0, signal })
  }

  private file(key: string) {
    return join(this.root, digest(key) + '.dat')
  }

  async get<T>(key: string): Promise<T | undefined> {
    let raw: string
    try {
      raw = await readFile(this.file(key), 'utf8')
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined
      throw new StorageError()
    }
    try {
      const row = JSON.parse(await dpapiUnprotect(raw))
      if (row.version !== 1 || row.key !== key || !row.data) throw new StorageError()
      return row.data as T
    } catch {
      throw new StorageError()
    }
  }

  async put(key: string, data: object) {
    const file = this.file(key)
    const temp = file + '.' + randomUUID() + '.tmp'
    try {
      const raw = await dpapiProtect(JSON.stringify({ version: 1, key, data }))
      await mkdir(this.root, { recursive: true })
      await writeFile(temp, raw, { flag: 'wx', flush: true })
      await rename(temp, file)
    } catch {
      await unlink(temp).catch(() => {})
      throw new StorageError()
    }
  }
}
