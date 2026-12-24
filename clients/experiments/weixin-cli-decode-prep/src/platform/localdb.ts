import { createDecipheriv } from 'node:crypto'

const CIPHER_PAGE_SIZE = 4096
const CIPHER_RESERVED = 80
const CIPHER_USABLE = CIPHER_PAGE_SIZE - CIPHER_RESERVED
const SQLITE_MAGIC = Buffer.from('SQLite format 3\0', 'latin1')
const WAL_FRAME_HEADER_SIZE = 24
const WAL_HEADER_SIZE = 32
const BTREE_MAX_DEPTH = 64

export interface SqlitePageSource {
  readonly pageCount: number
  readonly pageSize: number
  page(pgno: number): Buffer
}

export type SqlValue = null | number | bigint | string | Buffer

export interface SqlRow {
  rowid: number
  values: (SqlValue | undefined)[]
}

export interface TableSchema {
  name: string
  rootPage: number
  columns: string[]
}

const SAFE_MIN = BigInt(Number.MIN_SAFE_INTEGER)
const SAFE_MAX = BigInt(Number.MAX_SAFE_INTEGER)

function toSafeNumber(v: bigint, what: string): number {
  if (v < SAFE_MIN || v > SAFE_MAX) throw new Error(`${what}超出安全整数范围`)
  return Number(v)
}

function readVarint(buf: Buffer, offset: number, end: number): { value: bigint; next: number } {
  let value = 0n
  for (let i = 0; i < 9; i++) {
    const at = offset + i
    if (at >= end) throw new Error('varint 越界')
    const byte = buf[at]!
    if (i === 8) {
      value = (value << 8n) | BigInt(byte)
      return { value: value & 0xffffffffffffffffn, next: at + 1 }
    }
    value = (value << 7n) | BigInt(byte & 0x7f)
    if ((byte & 0x80) === 0) return { value, next: at + 1 }
  }
  throw new Error('varint 越界')
}

function toSigned64(v: bigint): bigint {
  return v >= 0x8000000000000000n ? v - 0x10000000000000000n : v
}

function serialValueSize(serial: number): number {
  if (serial === 0 || serial === 8 || serial === 9) return 0
  if (serial >= 1 && serial <= 4) return serial
  if (serial === 5) return 6
  if (serial === 6 || serial === 7) return 8
  if (serial >= 12) return (serial - 12 - (serial % 2)) / 2
  throw new Error(`非法序列类型：${serial}`)
}

function readSignedInt(buf: Buffer, offset: number, size: number): number | bigint {
  let v = 0n
  for (let i = 0; i < size; i++) v = (v << 8n) | BigInt(buf[offset + i]!)
  if (v >> BigInt(size * 8 - 1) === 1n) v -= 1n << BigInt(size * 8)
  return v >= SAFE_MIN && v <= SAFE_MAX ? Number(v) : v
}

function walChecksum(buf: Buffer, s1: number, s2: number, bigEndian: boolean): [number, number] {
  for (let i = 0; i + 8 <= buf.length; i += 8) {
    const a = bigEndian ? buf.readUInt32BE(i) : buf.readUInt32LE(i)
    const b = bigEndian ? buf.readUInt32BE(i + 4) : buf.readUInt32LE(i + 4)
    s1 = (s1 + a + s2) >>> 0
    s2 = (s2 + b + s1) >>> 0
  }
  return [s1, s2]
}

function decryptCipherPage(key: Buffer, src: Buffer, pgno: number, out: Buffer): void {
  if (src.length !== CIPHER_PAGE_SIZE) throw new Error('加密页长度不完整')
  const decipher = createDecipheriv('aes-256-cbc', key, src.subarray(CIPHER_USABLE, CIPHER_USABLE + 16))
  decipher.setAutoPadding(false)
  if (pgno === 1) {
    SQLITE_MAGIC.copy(out, 0)
    decipher.update(src.subarray(16, CIPHER_USABLE)).copy(out, 16)
  } else {
    decipher.update(src.subarray(0, CIPHER_USABLE)).copy(out, 0)
  }
  decipher.final()
  src.copy(out, CIPHER_USABLE, CIPHER_USABLE, CIPHER_PAGE_SIZE)
}

interface WalReplay {
  pages: Map<number, number>
  pageCount: number
}

function replayWal(wal: Buffer | null, key: Buffer): WalReplay | null {
  if (!wal || wal.length < WAL_HEADER_SIZE) return null
  const magic = wal.readUInt32BE(0)
  const bigEndian = (magic & 1) === 1
  if (wal.readUInt32BE(4) !== 3007000 || wal.readUInt32BE(8) !== CIPHER_PAGE_SIZE) return null
  const salt1 = wal.readUInt32BE(16)
  const salt2 = wal.readUInt32BE(20)
  let [c1, c2] = walChecksum(wal.subarray(0, 24), 0, 0, bigEndian)
  let [p1, p2] = [c1, c2]
  const frameSize = WAL_FRAME_HEADER_SIZE + CIPHER_PAGE_SIZE
  const total = Math.floor((wal.length - WAL_HEADER_SIZE) / frameSize)
  const frames: Array<{ pgno: number; pageOffset: number; commit: number }> = []
  let mode: 'cipher' | 'plain' | null = null
  const plainBuf = Buffer.alloc(CIPHER_PAGE_SIZE)
  for (let i = 0; i < total; i++) {
    const offset = WAL_HEADER_SIZE + i * frameSize
    if (wal.readUInt32BE(offset + 8) !== salt1 || wal.readUInt32BE(offset + 12) !== salt2) break
    const pgno = wal.readUInt32BE(offset)
    if (pgno < 1) break
    const commit = wal.readUInt32BE(offset + 4)
    const stored1 = wal.readUInt32BE(offset + 16)
    const stored2 = wal.readUInt32BE(offset + 20)
    const frameHeader = wal.subarray(offset, offset + 8)
    ;[c1, c2] = walChecksum(frameHeader, c1, c2, bigEndian)
    ;[p1, p2] = walChecksum(frameHeader, p1, p2, bigEndian)
    let okCipher = false
    let okPlain = false
    if (mode !== 'plain') {
      ;[c1, c2] = walChecksum(wal.subarray(offset + WAL_FRAME_HEADER_SIZE, offset + frameSize), c1, c2, bigEndian)
      okCipher = c1 === stored1 && c2 === stored2
    }
    if (mode !== 'cipher') {
      decryptCipherPage(key, wal.subarray(offset + WAL_FRAME_HEADER_SIZE, offset + frameSize), pgno, plainBuf)
      ;[p1, p2] = walChecksum(plainBuf, p1, p2, bigEndian)
      okPlain = p1 === stored1 && p2 === stored2
    }
    if (mode === null) {
      if (okCipher) mode = 'cipher'
      else if (okPlain) mode = 'plain'
    }
    const ok = mode === 'cipher' ? okCipher : mode === 'plain' ? okPlain : false
    if (!ok) break
    frames.push({ pgno, commit, pageOffset: offset + WAL_FRAME_HEADER_SIZE })
  }
  let lastCommit = -1
  let commitPages = 0
  for (let i = frames.length - 1; i >= 0; i--) {
    if (frames[i]!.commit !== 0) {
      lastCommit = i
      commitPages = frames[i]!.commit
      break
    }
  }
  if (lastCommit < 0 || commitPages < 1) return null
  const pages = new Map<number, number>()
  for (let i = 0; i <= lastCommit; i++) {
    const frame = frames[i]!
    pages.set(frame.pgno, frame.pageOffset)
  }
  return { pages, pageCount: Math.max(commitPages, 1) }
}

export function createSqlcipherPageSource(db: Buffer, wal: Buffer | null, key: Buffer, salt: string): SqlitePageSource {
  if (db.length < CIPHER_PAGE_SIZE) throw new Error('库文件不完整（不足一页）')
  if (key.length !== 32) throw new Error('密钥长度非法')
  if (typeof salt !== 'string' || !/^[0-9a-fA-F]{32}$/.test(salt)) throw new Error('salt 非法')
  if (db.subarray(0, 16).toString('hex').toLowerCase() !== salt.toLowerCase()) {
    throw new Error('库文件与密钥不对应（salt 不一致）')
  }
  const mainPageCount = Math.floor(db.length / CIPHER_PAGE_SIZE)
  const replay = replayWal(wal, key)
  const pageCount = replay ? replay.pageCount : mainPageCount
  const cache = new Map<number, Buffer>()
  const plainBuf = Buffer.alloc(CIPHER_PAGE_SIZE)
  return {
    pageCount,
    pageSize: CIPHER_PAGE_SIZE,
    page(pgno: number): Buffer {
      if (!Number.isInteger(pgno) || pgno < 1 || pgno > pageCount) throw new Error(`页号越界：${pgno}`)
      const cached = cache.get(pgno)
      if (cached) return cached
      const frameOffset = replay?.pages.get(pgno)
      const src = frameOffset !== undefined
        ? wal!.subarray(frameOffset, frameOffset + CIPHER_PAGE_SIZE)
        : db.subarray((pgno - 1) * CIPHER_PAGE_SIZE, pgno * CIPHER_PAGE_SIZE)
      const plain = Buffer.from(plainBuf)
      decryptCipherPage(key, src, pgno, plain)
      cache.set(pgno, plain)
      return plain
    },
  }
}

export function parseCreateTableColumns(sql: string): string[] {
  const open = sql.indexOf('(')
  const close = sql.lastIndexOf(')')
  if (open < 0 || close <= open) throw new Error('建表语句缺少列定义')
  const body = sql.slice(open + 1, close)
  const parts: string[] = []
  let depth = 0
  let start = 0
  for (let i = 0; i < body.length; i++) {
    const ch = body[i]
    if (ch === '(') depth++
    else if (ch === ')') depth--
    else if (ch === ',' && depth === 0) {
      parts.push(body.slice(start, i))
      start = i + 1
    }
  }
  parts.push(body.slice(start))
  const columns: string[] = []
  for (const part of parts) {
    const def = part.trim()
    if (!def) continue
    if (/^(?:primary\s+key|unique|check|foreign\s+key|constraint)\b/i.test(def)) continue
    columns.push(firstIdentifier(def))
  }
  return columns
}

function firstIdentifier(def: string): string {
  if (def[0] === '"') {
    const m = /^"((?:[^"]|"")+)"/.exec(def)
    if (m) return m[1]!.replace(/""/g, '"')
  }
  if (def[0] === '[') {
    const end = def.indexOf(']')
    if (end > 0) return def.slice(1, end)
  }
  const m = /^[A-Za-z_][A-Za-z0-9_$]*/.exec(def)
  if (!m) throw new Error(`无法解析列名：${def.slice(0, 40)}`)
  return m[0]
}

interface BtreePage {
  type: number
  cells: number[]
  rightChild: number
}

export class SqliteReader {
  private readonly source: SqlitePageSource
  private readonly usableSize: number

  constructor(source: SqlitePageSource) {
    this.source = source
    const first = this.page(1)
    if (!first.subarray(0, 16).equals(SQLITE_MAGIC)) throw new Error('不是 SQLite 数据库页')
    const rawPageSize = first.readUInt16BE(16)
    const pageSize = rawPageSize === 1 ? 65536 : rawPageSize
    if (pageSize !== source.pageSize) throw new Error('页大小与数据来源不一致')
    const reserved = first[20]!
    if (reserved < 0 || pageSize - reserved < 480) throw new Error('保留区字节数非法')
    this.usableSize = pageSize - reserved
    if (first.readUInt32BE(56) !== 1) throw new Error('暂不支持该文本编码')
  }

  findTable(name: string): TableSchema | undefined {
    for (const row of this.walkBtree(1, 0)) {
      const values = this.parseRecord(row.payload)
      if (values[0] !== 'table' || values[1] !== name) continue
      const rootPage = values[3]
      const sql = values[4]
      if (typeof rootPage !== 'number' || typeof sql !== 'string') throw new Error('sqlite_master 记录非法')
      return { name, rootPage, columns: parseCreateTableColumns(sql) }
    }
    return undefined
  }

  rows(table: TableSchema): Generator<SqlRow> {
    const self = this
    return (function* () {
      for (const item of self.walkBtree(table.rootPage, 0)) {
        yield { rowid: item.rowid, values: self.parseRecord(item.payload, table.columns.length) }
      }
    })()
  }

  findRow(table: TableSchema, rowid: number): SqlRow | undefined {
    if (!Number.isInteger(rowid)) return undefined
    const payload = this.searchBtree(table.rootPage, BigInt(rowid), 0)
    if (!payload) return undefined
    return { rowid, values: this.parseRecord(payload, table.columns.length) }
  }

  private page(pgno: number): Buffer {
    if (!Number.isInteger(pgno) || pgno < 1 || pgno > this.source.pageCount) throw new Error(`页号越界：${pgno}`)
    return this.source.page(pgno)
  }

  private parseBtreePage(page: Buffer, headerOffset: number): BtreePage {
    const type = page[headerOffset]!
    if (type !== 5 && type !== 13) throw new Error(`非法的表 B-tree 页类型：${type}`)
    const cellCount = page.readUInt16BE(headerOffset + 3)
    const rightChild = type === 5 ? page.readUInt32BE(headerOffset + 8) : 0
    const arrayStart = headerOffset + (type === 5 ? 12 : 8)
    const arrayEnd = arrayStart + cellCount * 2
    if (arrayEnd > this.usableSize) throw new Error('单元指针数组越界')
    const cells: number[] = []
    for (let i = 0; i < cellCount; i++) {
      const offset = page.readUInt16BE(arrayStart + i * 2)
      if (offset < arrayEnd || offset >= this.usableSize) throw new Error('单元偏移越界')
      cells.push(offset)
    }
    if (type === 5 && (rightChild < 1 || rightChild > this.source.pageCount)) throw new Error('子页页号越界')
    return { type, cells, rightChild }
  }

  private *walkBtree(pgno: number, depth: number): Generator<{ rowid: number; payload: Buffer }> {
    if (depth > BTREE_MAX_DEPTH) throw new Error('B-tree 层级过深')
    const page = this.page(pgno)
    const headerOffset = pgno === 1 ? 100 : 0
    const parsed = this.parseBtreePage(page, headerOffset)
    if (parsed.type === 13) {
      for (const cellOffset of parsed.cells) {
        yield this.parseLeafCell(page, cellOffset)
      }
      return
    }
    for (const cellOffset of parsed.cells) {
      const { child } = this.parseInteriorCell(page, cellOffset)
      yield* this.walkBtree(child, depth + 1)
    }
    yield* this.walkBtree(parsed.rightChild, depth + 1)
  }

  private searchBtree(pgno: number, rowid: bigint, depth: number): Buffer | undefined {
    if (depth > BTREE_MAX_DEPTH) throw new Error('B-tree 层级过深')
    const page = this.page(pgno)
    const headerOffset = pgno === 1 ? 100 : 0
    const parsed = this.parseBtreePage(page, headerOffset)
    if (parsed.type === 13) {
      let lo = 0
      let hi = parsed.cells.length - 1
      let found = -1
      while (lo <= hi) {
        const mid = (lo + hi) >> 1
        const key = this.leafRowid(page, parsed.cells[mid]!)
        if (key === rowid) {
          found = mid
          break
        }
        if (key < rowid) lo = mid + 1
        else hi = mid - 1
      }
      if (found < 0) return undefined
      const cell = this.parseLeafCell(page, parsed.cells[found]!)
      return cell.rowid === Number(rowid) ? cell.payload : undefined
    }
    let lo = 0
    let hi = parsed.cells.length - 1
    let target = -1
    while (lo <= hi) {
      const mid = (lo + hi) >> 1
      if (this.parseInteriorCell(page, parsed.cells[mid]!).key >= rowid) {
        target = mid
        hi = mid - 1
      } else {
        lo = mid + 1
      }
    }
    const child = target >= 0 ? this.parseInteriorCell(page, parsed.cells[target]!).child : parsed.rightChild
    return this.searchBtree(child, rowid, depth + 1)
  }

  private leafRowid(page: Buffer, cellOffset: number): bigint {
    const payloadLen = readVarint(page, cellOffset, this.usableSize)
    return toSigned64(readVarint(page, payloadLen.next, this.usableSize).value)
  }

  private parseLeafCell(page: Buffer, cellOffset: number): { rowid: number; payload: Buffer } {
    const payloadLen = readVarint(page, cellOffset, this.usableSize)
    const rowidVar = readVarint(page, payloadLen.next, this.usableSize)
    const rowid = toSigned64(rowidVar.value)
    const p = payloadLen.value
    if (p < 0n || p > SAFE_MAX) throw new Error('负载长度越界')
    const total = Number(p)
    const usable = this.usableSize
    const maxLocal = usable - 35
    const minLocal = Math.floor(((usable - 12) * 32) / 255) - 23
    let local: number
    if (total <= maxLocal) {
      local = total
    } else {
      const k = minLocal + ((total - minLocal) % (usable - 4))
      local = k <= maxLocal ? k : minLocal
    }
    const afterRowid = rowidVar.next
    if (afterRowid + local > usable) throw new Error('单元负载越界')
    const payload = this.assemblePayload(page, afterRowid, total, local)
    return { rowid: toSafeNumber(rowid, 'rowid'), payload }
  }

  private parseInteriorCell(page: Buffer, cellOffset: number): { child: number; key: bigint } {
    if (cellOffset + 4 > this.usableSize) throw new Error('单元偏移越界')
    const child = page.readUInt32BE(cellOffset)
    if (child < 1 || child > this.source.pageCount) throw new Error('子页页号越界')
    const key = toSigned64(readVarint(page, cellOffset + 4, this.usableSize).value)
    return { child, key }
  }

  private assemblePayload(page: Buffer, localOffset: number, total: number, local: number): Buffer {
    const payload = Buffer.alloc(total)
    page.copy(payload, 0, localOffset, localOffset + local)
    let written = local
    let remaining = total - local
    let next = remaining > 0 ? page.readUInt32BE(localOffset + local) : 0
    const visited = new Set<number>()
    while (remaining > 0) {
      if (next < 2 || next > this.source.pageCount) throw new Error('溢出页页号越界')
      if (visited.has(next)) throw new Error('溢出页链成环')
      visited.add(next)
      const overflow = this.page(next)
      const chunk = Math.min(remaining, this.usableSize - 4)
      overflow.copy(payload, written, 4, 4 + chunk)
      written += chunk
      remaining -= chunk
      next = overflow.readUInt32BE(0)
    }
    return payload
  }

  private parseRecord(payload: Buffer, columnCount?: number): (SqlValue | undefined)[] {
    const headerLen = readVarint(payload, 0, payload.length)
    const headerSize = headerLen.value
    if (headerSize > SAFE_MAX) throw new Error('记录头长度越界')
    const headerEnd = Number(headerSize)
    if (headerEnd < headerLen.next || headerEnd > payload.length) throw new Error('记录头长度越界')
    const serials: number[] = []
    let pos = headerLen.next
    while (pos < headerEnd) {
      const serial = readVarint(payload, pos, headerEnd)
      if (serial.value > SAFE_MAX) throw new Error('序列类型越界')
      serials.push(Number(serial.value))
      pos = serial.next
    }
    if (pos !== headerEnd) throw new Error('记录头长度不齐')
    const limit = columnCount ?? serials.length
    const values: (SqlValue | undefined)[] = new Array(limit).fill(undefined)
    let dataPos = headerEnd
    for (let i = 0; i < serials.length; i++) {
      const size = serialValueSize(serials[i]!)
      if (dataPos + size > payload.length) throw new Error('列数据越界')
      if (i < limit) values[i] = this.decodeValue(payload, dataPos, serials[i]!, size)
      dataPos += size
    }
    return values
  }

  private decodeValue(payload: Buffer, offset: number, serial: number, size: number): SqlValue {
    if (serial === 0) return null
    if (serial === 8) return 0
    if (serial === 9) return 1
    if (serial >= 1 && serial <= 6) return readSignedInt(payload, offset, size)
    if (serial === 7) return payload.readDoubleBE(offset)
    const bytes = payload.subarray(offset, offset + size)
    return serial % 2 === 0 ? Buffer.from(bytes) : bytes.toString('utf8')
  }
}
