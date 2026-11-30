import { createHash, randomUUID } from 'node:crypto'
import { closeSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { open, lstat, mkdir, rename, rm } from 'node:fs/promises'
import path from 'node:path'
import { MAX_ENVELOPE_BYTES, RuntimeReleaseError, type ReleaseChannel, type RuntimeReleaseEntry } from './runtimeReleaseIndex.js'

export interface ReleaseBinding { server: string; deviceId: string; token: string }

export function releaseBaseUrl(server: string): string | null {
  try {
    if (/[\u0000-\u0020\u007f]/.test(server)) return null
    const parsed = new URL(server)
    if (parsed.protocol !== 'https:' || parsed.username || parsed.password || parsed.search || parsed.hash) return null
    return parsed.origin + parsed.pathname.replace(/\/+$/, '')
  } catch { return null }
}

export function releaseScope(baseUrl: string, deviceId: string, channel: ReleaseChannel): string {
  return createHash('sha256').update(JSON.stringify([baseUrl, deviceId, channel])).digest('hex')
}

export function readReleaseState(file: string): unknown {
  try {
    const info = lstatSync(file)
    if (!info.isFile() || info.size > 32 * 1024) throw new RuntimeReleaseError('本机更新记录格式无效。')
    return JSON.parse(readFileSync(file, 'utf8'))
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined
    throw error instanceof RuntimeReleaseError ? error : new RuntimeReleaseError('本机更新记录不可读取。')
  }
}

export function writeReleaseState(file: string, value: unknown): void {
  const directory = path.dirname(file)
  const temporary = path.join(directory, '.release-' + randomUUID() + '.tmp')
  try {
    mkdirSync(directory, { recursive: true })
    if (!lstatSync(directory).isDirectory()) throw new RuntimeReleaseError('本机更新记录目录不可用。')
    writeFileSync(temporary, JSON.stringify(value), { flag: 'wx', mode: 0o600 })
    const descriptor = openSync(temporary, 'r+')
    try { fsyncSync(descriptor) } finally { closeSync(descriptor) }
    renameSync(temporary, file)
  } catch { throw new RuntimeReleaseError('本机更新记录保存失败。') }
  finally { try { rmSync(temporary, { force: true }) } catch { /* A temporary file never becomes a readable release record. */ } }
}

function releaseUrl(baseUrl: string, channel: ReleaseChannel, segment: string): URL {
  return new URL(baseUrl + '/api/local-tools/runtime/releases/' + channel + '/' + segment)
}

async function fetchRelease(
  transport: typeof globalThis.fetch, baseUrl: string, channel: ReleaseChannel, segment: string,
  token: string, signal: AbortSignal, range?: number,
): Promise<Response> {
  const url = releaseUrl(baseUrl, channel, segment)
  let response: Response
  try {
    response = await transport(url, {
      method: 'GET', credentials: 'omit', redirect: 'error', cache: 'no-store', signal,
      headers: {
        Authorization: 'Bearer ' + token, 'Accept-Encoding': 'identity',
        ...(range ? { Range: 'bytes=' + range + '-' } : {}),
      },
    })
  } catch { throw new RuntimeReleaseError('无法连接配对服务器的发行入口。') }
  if (response.redirected || (response.url && response.url !== url.href) || ![null, 'identity'].includes(response.headers.get('content-encoding'))) {
    await response.body?.cancel().catch(() => {})
    throw new RuntimeReleaseError('发行服务器响应无效。')
  }
  return response
}

function statusError(status: number): RuntimeReleaseError {
  return new RuntimeReleaseError(status === 401 || status === 403 ? '当前设备无权下载此发行制品。'
    : status === 404 ? '配对服务器未提供此发行版或制品已撤回。' : '发行服务器暂时不可用。')
}

export async function fetchReleaseEnvelope(
  transport: typeof globalThis.fetch, baseUrl: string, channel: ReleaseChannel, token: string, signal: AbortSignal,
): Promise<Buffer> {
  const response = await fetchRelease(transport, baseUrl, channel, 'index', token, AbortSignal.any([signal, AbortSignal.timeout(15_000)]))
  if (response.status !== 200 || !response.body) {
    await response.body?.cancel().catch(() => {})
    throw statusError(response.status)
  }
  const reader = response.body.getReader()
  let length = 0
  const chunks: Uint8Array[] = []
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      length += value.byteLength
      if (length > MAX_ENVELOPE_BYTES) throw new RuntimeReleaseError('发行索引大小超出限制。')
      chunks.push(value)
    }
    return Buffer.concat(chunks, length)
  } catch (error) {
    throw error instanceof RuntimeReleaseError ? error : new RuntimeReleaseError('读取发行索引失败。')
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
}

async function localFileSize(file: string): Promise<number | null> {
  try {
    const info = await lstat(file)
    if (!info.isFile()) throw new RuntimeReleaseError('本机制品路径不可用。')
    return info.size
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return null
    throw error
  }
}

export async function verifyReleaseFile(file: string, entry: RuntimeReleaseEntry): Promise<boolean> {
  if (await localFileSize(file) !== entry.bytes) return false
  const source = await open(file, 'r')
  try {
    const hash = createHash('sha256')
    let size = 0
    for await (const chunk of source.createReadStream({ autoClose: false })) {
      size += chunk.length
      if (size > entry.bytes) return false
      hash.update(chunk)
    }
    return size === entry.bytes && hash.digest('hex') === entry.sha256
  } finally { await source.close() }
}

function checkArtifactRange(response: Response, offset: number, total: number): number {
  if (response.status !== 206 && response.status !== 200) throw statusError(response.status)
  if (response.status === 206 && (!offset
      || response.headers.get('content-range') !== 'bytes ' + offset + '-' + (total - 1) + '/' + total)) {
    throw new RuntimeReleaseError('服务器返回了不匹配的续传区间。')
  }
  const start = response.status === 206 ? offset : 0
  const length = response.headers.get('content-length')
  if (length !== null && (!/^\d+$/.test(length) || Number(length) !== total - start)) {
    throw new RuntimeReleaseError('制品长度与签名记录不匹配。')
  }
  return start
}

/** An incomplete, same-artifact file may be kept for Range recovery. Only a full hash-verified file is returned. */
export async function downloadRuntimeRelease(options: {
  directory: string; entry: RuntimeReleaseEntry; baseUrl: string; channel: ReleaseChannel; token: string
  transport: typeof globalThis.fetch; signal: AbortSignal; progress: (received: number) => void
}): Promise<string> {
  const { directory, entry, baseUrl, channel, token, transport, signal, progress } = options
  const artifactDirectory = path.join(directory, entry.artifact_id)
  await mkdir(directory, { recursive: true, mode: 0o700 })
  if (!(await lstat(directory)).isDirectory()) throw new RuntimeReleaseError('本机制品目录不可用。')
  await mkdir(artifactDirectory, { recursive: true, mode: 0o700 })
  if (!(await lstat(artifactDirectory)).isDirectory()) throw new RuntimeReleaseError('本机制品目录不可用。')
  const final = path.join(artifactDirectory, entry.filename)
  const partial = path.join(artifactDirectory, 'artifact.part')
  signal.throwIfAborted()
  if (await verifyReleaseFile(final, entry)) { progress(entry.bytes); return final }
  await rm(final, { force: true })
  const previous = (await localFileSize(partial)) ?? 0
  if (previous >= entry.bytes) {
    if (previous === entry.bytes && await verifyReleaseFile(partial, entry)) {
      signal.throwIfAborted()
      await rename(partial, final)
      progress(entry.bytes)
      return final
    }
    await rm(partial, { force: true })
  }
  const offset = previous >= entry.bytes ? 0 : previous
  const stall = new AbortController()
  const idleTimeout = setTimeout(() => stall.abort(), 30_000)
  const downloadSignal = AbortSignal.any([signal, stall.signal])
  let response: Response | undefined
  try {
    response = await fetchRelease(transport, baseUrl, channel, 'artifacts/' + entry.artifact_id, token, downloadSignal, offset)
    const start = checkArtifactRange(response, offset, entry.bytes)
    if (!response.body) throw new RuntimeReleaseError('制品下载响应为空。')
    const output = await open(partial, start ? 'a' : 'w', 0o600)
    const reader = response.body.getReader()
    let received = start
    try {
      progress(received)
      for (;;) {
        downloadSignal.throwIfAborted()
        const { done, value } = await reader.read()
        if (done) break
        idleTimeout.refresh()
        received += value.byteLength
        if (received > entry.bytes) throw new RuntimeReleaseError('制品长度与签名记录不匹配。')
        await output.writeFile(value)
        progress(received)
      }
      await output.sync()
    } finally { await output.close(); await reader.cancel().catch(() => {}); reader.releaseLock() }
    clearTimeout(idleTimeout)
    if (received !== entry.bytes) throw new RuntimeReleaseError('制品下载中断，可继续下载。')
    if (!await verifyReleaseFile(partial, entry)) {
      await rm(partial, { force: true })
      throw new RuntimeReleaseError('制品摘要校验失败。')
    }
    signal.throwIfAborted()
    await rename(partial, final)
    return final
  } catch (error) {
    if (stall.signal.aborted) throw new RuntimeReleaseError('制品下载超时，可继续下载。')
    throw error
  } finally {
    clearTimeout(idleTimeout)
    await response?.body?.cancel().catch(() => {})
  }
}
