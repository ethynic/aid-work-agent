import { lstatSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { CodedOperationError } from '../operations/types.js'

export class LocalCacheError extends CodedOperationError {
  constructor(message: string) { super('INTERNAL_ERROR', message) }
}

/** Check actual directory entries before creating a cache under TEMP. A junction
 * is a link under lstat, while a Windows 8.3 alias is an ordinary directory. */
export function ensureCacheDirectory(path: string, label: string): void {
  try {
    let missing = false
    for (let dir = resolve(path); dir !== dirname(dir); dir = dirname(dir)) {
      const entry = lstatSync(dir, { throwIfNoEntry: false })
      if (!entry) missing = true
      else if (!entry.isDirectory()) throw new LocalCacheError(label + '不是普通本机目录')
    }
    if (missing) mkdirSync(path, { recursive: true, mode: 0o700 })
  } catch (error) {
    if (error instanceof LocalCacheError) throw error
    throw new LocalCacheError(label + '无法访问或创建')
  }
}
