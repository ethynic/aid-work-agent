import { createDecipheriv } from 'node:crypto'
import { closeSync, openSync, readdirSync, readFileSync, readlinkSync, readSync, type Dirent } from 'node:fs'
import { basename, join, relative, sep } from 'node:path'
import { CancelledError, CodedOperationError } from '../operations/types.js'

export interface LinuxDbKey {
  path: string
  saltHex: string
  key: Buffer
}

export interface MemReader {
  read(address: bigint, length: number): Buffer
  close?(): void
}

export interface LinuxMemDeps {
  listWeixinPids?: () => number[]
  readExePath?: (pid: number) => string
  readMaps?: (pid: number) => string
  openMem?: (pid: number) => MemReader
  readFileRange?: (path: string, start: number, end: number) => Buffer
  listDatabaseFiles?: (dataRoot: string) => string[]
  chunkSize?: number
}

export interface MapsRegion {
  start: bigint
  end: bigint
  perms: string
  path: string
}

interface SaltEntry {
  absPath: string
  relPath: string
}

interface CodecContext {
  saltHex: string
  blocks: Set<string>
}

const SQLITE_MAGIC = Buffer.from('SQLite format 3\0', 'latin1')
const CODEC_FEATURE = Buffer.from([0x00, 0xe8, 0x03, 0x00, 0x02, 0x00, 0x00, 0x00])
const DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024
const DATA_CHUNK_TAIL = 16
const CODE_CHUNK_TAIL = 0x40
const MASK_SIZE = 32
const POINTER_MIN = 0x1000n
const POINTER_MAX = 0x800000000000n

export async function recoverLinuxDatabaseKeys(
  dataRoot: string,
  deps: LinuxMemDeps,
  signal: AbortSignal,
): Promise<LinuxDbKey[]> {
  const pids = (deps.listWeixinPids ?? defaultListWeixinPids)()
  if (pids.length === 0) throw new CodedOperationError('WEIXIN_NOT_FOUND', '不能解码')
  const saltTable = collectSaltTable(dataRoot, deps)
  if (saltTable.size === 0) throw new CodedOperationError('CONTENT_UNAVAILABLE', '不能解码')
  for (const pid of pids) {
    checkSignal(signal)
    let solved: LinuxDbKey[] | null
    try {
      solved = solveForPid(pid, saltTable, deps, signal)
    } catch (err) {
      if (err instanceof CancelledError) throw err
      continue
    }
    if (solved) return solved
  }
  throw new CodedOperationError('CONTENT_UNAVAILABLE', '不能解码')
}

function solveForPid(pid: number, saltTable: Map<string, SaltEntry>, deps: LinuxMemDeps, signal: AbortSignal): LinuxDbKey[] | null {
  const reader = (deps.openMem ?? defaultOpenMem)(pid)
  try {
    const regions = parseMapsRegions((deps.readMaps ?? defaultReadMaps)(pid))
    const exePath = (deps.readExePath ?? defaultReadExePath)(pid)
    const candidates = scanCodeMasks(reader, regions, exePath, deps, signal)
    if (candidates.size === 0) return null
    const contexts = collectCodecContexts(reader, regions, saltTable, deps, signal)
    return solveKeys(saltTable, contexts, [...candidates], deps)
  } finally {
    reader.close?.()
  }
}

function collectSaltTable(dataRoot: string, deps: LinuxMemDeps): Map<string, SaltEntry> {
  const readRange = deps.readFileRange ?? defaultReadFileRange
  const files = (deps.listDatabaseFiles ?? defaultListDatabaseFiles)(dataRoot)
  const table = new Map<string, SaltEntry>()
  for (const absPath of files) {
    let head: Buffer
    try {
      head = readRange(absPath, 0, 16)
    } catch {
      continue
    }
    if (head.length < 16 || head.equals(SQLITE_MAGIC)) continue
    const saltHex = head.toString('hex').toLowerCase()
    if (!table.has(saltHex)) {
      table.set(saltHex, { absPath, relPath: relative(dataRoot, absPath).split(sep).join('/') })
    }
  }
  return table
}

export function parseMapsRegions(text: string): MapsRegion[] {
  const regions: MapsRegion[] = []
  for (const line of text.split('\n')) {
    const m = /^([0-9a-f]+)-([0-9a-f]+)\s+(\S+)\s+\S+\s+\S+\s+\S+\s*(.*)$/.exec(line.trim())
    if (!m) continue
    regions.push({
      start: BigInt('0x' + m[1]!),
      end: BigInt('0x' + m[2]!),
      perms: m[3]!,
      path: m[4]!.trim(),
    })
  }
  return regions
}

function isScannableRegion(region: MapsRegion): boolean {
  if (region.path.startsWith('/dev/') && !region.path.startsWith('/dev/shm/')) return false
  return !region.path.startsWith('[vvar') && !region.path.startsWith('[vdso') && !region.path.startsWith('[vsyscall')
}

function collectCodecContexts(
  reader: MemReader,
  regions: MapsRegion[],
  saltTable: Map<string, SaltEntry>,
  deps: LinuxMemDeps,
  signal: AbortSignal,
): Map<string, CodecContext> {
  const chunkSize = deps.chunkSize ?? DEFAULT_CHUNK_SIZE
  const contexts = new Map<string, CodecContext>()
  for (const region of regions) {
    if (!isScannableRegion(region) || !region.perms.startsWith('rw')) continue
    checkSignal(signal)
    let pos = region.start
    while (pos < region.end) {
      checkSignal(signal)
      const length = Math.min(chunkSize, Number(region.end - pos))
      let buffer: Buffer
      try {
        buffer = reader.read(pos, length)
      } catch {
        break
      }
      let idx = buffer.indexOf(CODEC_FEATURE)
      while (idx !== -1) {
        collectContextBlocks(reader, pos + BigInt(idx) - 4n, saltTable, contexts)
        idx = buffer.indexOf(CODEC_FEATURE, idx + 1)
      }
      if (pos + BigInt(length) >= region.end) break
      pos += BigInt(length - DATA_CHUNK_TAIL)
    }
  }
  return contexts
}

function collectContextBlocks(
  reader: MemReader,
  ctx: bigint,
  saltTable: Map<string, SaltEntry>,
  contexts: Map<string, CodecContext>,
): void {
  try {
    if (readU32(reader, ctx + 0x10n) !== 32) return
    if (readU32(reader, ctx + 0x1cn) !== 4096) return
    if (readU32(reader, ctx + 0x24n) !== 80) return
    const saltPtr = readU64(reader, ctx + 0x48n)
    if (!isPlausiblePointer(saltPtr)) return
    const saltHex = reader.read(saltPtr, 16).toString('hex').toLowerCase()
    if (!saltTable.has(saltHex)) return
    let context = contexts.get(saltHex)
    if (!context) {
      context = { saltHex, blocks: new Set<string>() }
      contexts.set(saltHex, context)
    }
    for (const slot of [0x68n, 0x70n]) {
      const provider = readU64(reader, ctx + slot)
      if (!isPlausiblePointer(provider)) continue
      const fields = reader.read(provider, 0x18)
      for (const offset of [8n, 0x10n]) {
        const blockPtr = fields.readBigUInt64LE(Number(offset))
        if (!isPlausiblePointer(blockPtr)) continue
        try {
          context.blocks.add(reader.read(blockPtr, MASK_SIZE).toString('hex'))
        } catch {
          continue
        }
      }
    }
  } catch {
    return
  }
}

function scanCodeMasks(
  reader: MemReader,
  regions: MapsRegion[],
  exePath: string,
  deps: LinuxMemDeps,
  signal: AbortSignal,
): Set<string> {
  const chunkSize = deps.chunkSize ?? DEFAULT_CHUNK_SIZE
  const candidates = new Set<string>()
  for (const region of regions) {
    if (!isScannableRegion(region) || region.perms[0] !== 'r' || region.perms[2] !== 'x') continue
    if (region.path !== exePath) continue
    checkSignal(signal)
    let pos = region.start
    while (pos < region.end) {
      checkSignal(signal)
      const length = Math.min(chunkSize, Number(region.end - pos))
      let buffer: Buffer
      try {
        buffer = reader.read(pos, length)
      } catch {
        break
      }
      for (const mask of extractMovabsMaskCandidates(buffer)) candidates.add(mask.toString('hex'))
      if (pos + BigInt(length) >= region.end) break
      pos += BigInt(length - CODE_CHUNK_TAIL)
    }
  }
  return candidates
}

interface MovabsImmediate {
  offset: number
  bytes: Buffer
}

export function extractMovabsMaskCandidates(buffer: Buffer): Buffer[] {
  const immediates: MovabsImmediate[] = []
  for (let i = 0; i + 10 <= buffer.length; i++) {
    const rex = buffer[i]!
    if (rex !== 0x48 && rex !== 0x49) continue
    const opcode = buffer[i + 1]!
    if (opcode < 0xb8 || opcode > 0xbf) continue
    immediates.push({ offset: i, bytes: buffer.subarray(i + 2, i + 10) })
  }
  const masks: Buffer[] = []
  const seen = new Set<string>()
  const chain: MovabsImmediate[] = []
  const extendFrom = (lastIndex: number): void => {
    if (chain.length === 4) {
      const mask = Buffer.concat(chain.map((hit) => hit.bytes))
      const hex = mask.toString('hex')
      if (!seen.has(hex)) {
        seen.add(hex)
        masks.push(mask)
      }
      return
    }
    const lastOffset = immediates[lastIndex]!.offset
    for (let j = lastIndex + 1; j < immediates.length; j++) {
      const gap = immediates[j]!.offset - lastOffset
      if (gap < 10) continue
      if (gap > 18) break
      chain.push(immediates[j]!)
      extendFrom(j)
      chain.pop()
    }
  }
  for (let i = 0; i < immediates.length; i++) {
    chain.push(immediates[i]!)
    extendFrom(i)
    chain.pop()
  }
  return masks
}

function solveKeys(
  saltTable: Map<string, SaltEntry>,
  contexts: Map<string, CodecContext>,
  candidates: string[],
  deps: LinuxMemDeps,
): LinuxDbKey[] | null {
  const mask = findMask(saltTable, contexts, candidates, deps)
  if (!mask) return null
  const readRange = deps.readFileRange ?? defaultReadFileRange
  const solved: LinuxDbKey[] = []
  for (const [saltHex, context] of contexts) {
    const entry = saltTable.get(saltHex)
    if (!entry) continue
    const page1 = readPage1Cipher(readRange, entry.absPath)
    if (!page1) continue
    for (const blockHex of context.blocks) {
      const key = xorBlock(Buffer.from(blockHex, 'hex'), mask)
      if (page1HeaderMatches(key, page1.cipher, page1.iv)) {
        solved.push({ path: entry.relPath, saltHex, key })
        break
      }
    }
  }
  return solved.length > 0 ? solved : null
}

function findMask(
  saltTable: Map<string, SaltEntry>,
  contexts: Map<string, CodecContext>,
  candidates: string[],
  deps: LinuxMemDeps,
): Buffer | null {
  const readRange = deps.readFileRange ?? defaultReadFileRange
  for (const [saltHex, context] of contexts) {
    const entry = saltTable.get(saltHex)
    if (!entry) continue
    const page1 = readPage1Cipher(readRange, entry.absPath)
    if (!page1) continue
    for (const maskHex of candidates) {
      const mask = Buffer.from(maskHex, 'hex')
      for (const blockHex of context.blocks) {
        if (page1HeaderMatches(xorBlock(Buffer.from(blockHex, 'hex'), mask), page1.cipher, page1.iv)) return mask
      }
    }
  }
  return null
}

interface Page1Cipher {
  cipher: Buffer
  iv: Buffer
}

function readPage1Cipher(readRange: (path: string, start: number, end: number) => Buffer, absPath: string): Page1Cipher | null {
  try {
    const cipher = readRange(absPath, 16, 48)
    const iv = readRange(absPath, 4016, 4032)
    if (cipher.length < 32 || iv.length < 16) return null
    return { cipher, iv: iv.subarray(0, 16) }
  } catch {
    return null
  }
}

function page1HeaderMatches(key: Buffer, cipher: Buffer, iv: Buffer): boolean {
  const decipher = createDecipheriv('aes-256-cbc', key, iv)
  decipher.setAutoPadding(false)
  const plain = decipher.update(cipher)
  decipher.final()
  return plain.readUInt16BE(0) === 4096
    && (plain[2] === 1 || plain[2] === 2)
    && (plain[3] === 1 || plain[3] === 2)
    && plain[4] === 80
    && plain[5] === 0x40
    && plain[6] === 0x20
    && plain[7] === 0x20
}

function xorBlock(block: Buffer, mask: Buffer): Buffer {
  const out = Buffer.alloc(MASK_SIZE)
  for (let i = 0; i < MASK_SIZE; i++) out[i] = block[i]! ^ mask[i]!
  return out
}

function readU32(reader: MemReader, address: bigint): number {
  return reader.read(address, 4).readUInt32LE(0)
}

function readU64(reader: MemReader, address: bigint): bigint {
  return reader.read(address, 8).readBigUInt64LE(0)
}

function isPlausiblePointer(value: bigint): boolean {
  return value > POINTER_MIN && value < POINTER_MAX
}

function checkSignal(signal: AbortSignal): void {
  if (signal.aborted) throw new CancelledError()
}

function defaultListWeixinPids(): number[] {
  let entries: string[]
  try {
    entries = readdirSync('/proc')
  } catch {
    return []
  }
  const pids: number[] = []
  for (const name of entries) {
    if (!/^\d+$/.test(name)) continue
    let exe: string
    try {
      exe = readlinkSync(`/proc/${name}/exe`)
    } catch {
      continue
    }
    if (basename(exe).toLowerCase() === 'wechat') pids.push(Number(name))
  }
  return pids
}

function defaultReadExePath(pid: number): string {
  return readlinkSync(`/proc/${pid}/exe`)
}

function defaultReadMaps(pid: number): string {
  return readFileSync(`/proc/${pid}/maps`, 'latin1')
}

function defaultOpenMem(pid: number): MemReader {
  const fd = openSync(`/proc/${pid}/mem`, 'r')
  return {
    read(address: bigint, length: number): Buffer {
      const buf = Buffer.alloc(length)
      let total = 0
      while (total < length) {
        const got = readSync(fd, buf, total, length - total, address + BigInt(total))
        if (got <= 0) throw new Error(`读取进程内存失败：${address}`)
        total += got
      }
      return buf
    },
    close(): void {
      closeSync(fd)
    },
  }
}

function defaultReadFileRange(path: string, start: number, end: number): Buffer {
  const fd = openSync(path, 'r')
  try {
    const length = end - start
    const buf = Buffer.alloc(length)
    let total = 0
    while (total < length) {
      const got = readSync(fd, buf, total, length - total, start + total)
      if (got <= 0) break
      total += got
    }
    return total === length ? buf : buf.subarray(0, total)
  } finally {
    closeSync(fd)
  }
}

function defaultListDatabaseFiles(dataRoot: string): string[] {
  const files: string[] = []
  let accounts: Dirent[]
  try {
    accounts = readdirSync(dataRoot, { withFileTypes: true })
  } catch {
    return files
  }
  for (const account of accounts) {
    if (!account.isDirectory()) continue
    collectDbFiles(join(dataRoot, account.name, 'db_storage'), files)
  }
  return files.sort()
}

function collectDbFiles(dir: string, files: string[]): void {
  let entries: Dirent[]
  try {
    entries = readdirSync(dir, { withFileTypes: true })
  } catch {
    return
  }
  for (const entry of entries) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) collectDbFiles(full, files)
    else if (entry.isFile() && entry.name.toLowerCase().endsWith('.db')) files.push(full)
  }
}
