import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import test from 'node:test'
import { CancelledError } from '../src/operations/types.js'
import { refreshCachedKey, type StoredKey } from '../src/platform/localdb/keystore.js'

test('Windows 跨进程密钥修复互斥，取消等待者不会终止持有者', { skip: process.platform !== 'win32', timeout: 10_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-cache-refresh-'))
  const storedPath = join(dir, 'synthetic-key.json')
  const child = spawn(process.execPath, ['--input-type=module', '-e', `
    import { once } from 'node:events'
    import { writeFileSync } from 'node:fs'
    import { refreshCachedKey } from ${JSON.stringify(new URL('../src/platform/localdb/keystore.js', import.meta.url).href)}
    const [dir, storedPath] = process.argv.slice(1)
    await refreshCachedKey({
      dir, load: async () => null, clear() {}, reuse: stored => stored,
      scan: async () => {
        console.log('scanning')
        await once(process.stdin, 'data')
        writeFileSync(storedPath, JSON.stringify({ keyHex: 'synthetic', savedAt: 'new' }))
      },
    })
  `, dir, storedPath], { stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true })
  const exited = once(child, 'exit')
  const reader = createInterface({ input: child.stdout })
  try {
    await Promise.race([once(reader, 'line').then(([line]) => assert.equal(line, 'scanning')),
      exited.then(() => assert.fail('子进程未取得缓存修复锁'))])
    let loaded = 0
    const options = {
      dir,
      load: async () => { loaded++; return JSON.parse(readFileSync(storedPath, 'utf8')) as StoredKey },
      clear: () => assert.fail('取消等待者或复用者不能清除缓存'),
      reuse: (stored: StoredKey) => stored,
      scan: async () => assert.fail('不能重复扫描'),
    }
    await assert.rejects(refreshCachedKey({ ...options, signal: AbortSignal.timeout(150) }), CancelledError)
    assert.equal(loaded, 0, '持有者未发布缓存时，另一个进程仍在锁外等待')
    assert.equal(child.exitCode, null)
    const next = refreshCachedKey(options)
    child.stdin.end('publish\n')
    assert.equal((await exited)[0], 0)
    assert.deepEqual(await next, { keyHex: 'synthetic', savedAt: 'new' })
    assert.equal(loaded, 1)
  } finally {
    reader.close()
    if (child.exitCode === null) child.kill()
    await exited.catch(() => {})
    rmSync(dir, { recursive: true, force: true })
  }
})
