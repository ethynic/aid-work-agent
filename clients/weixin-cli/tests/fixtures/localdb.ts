import { createCipheriv, randomBytes } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import type { SqlitePageSource } from '../../src/platform/localdb.js'

export const PAGE_SIZE = 4096
export const RESERVED = 80
export const USABLE = PAGE_SIZE - RESERVED

export function createPlainDb(filePath: string, setup: (db: DatabaseSync) => void): void {
  const db = new DatabaseSync(filePath)
  try {
    db.exec('PRAGMA page_size = 4096')
    setup(db)
  } finally {
    db.close()
  }
}

export function readPlainDb(filePath: string): Buffer {
  return readFileSync(filePath)
}

export function shiftForReserved(db: Buffer, reserve: number = RESERVED): Buffer {
  const out = Buffer.from(db)
  const pages = Math.floor(db.length / PAGE_SIZE)
  for (let p = 0; p < pages; p++) {
    const base = p * PAGE_SIZE
    const headerOffset = p === 0 ? 100 : 0
    const type = db[base + headerOffset]!
    const cellCount = db.readUInt16BE(base + headerOffset + 3)
    let contentStart = db.readUInt16BE(base + headerOffset + 5)
    if (contentStart === 0) contentStart = 65536
    const ptrArrayStart = headerOffset + (type === 2 || type === 5 ? 12 : 8)
    db.copy(out, base + contentStart - reserve, base + contentStart, base + PAGE_SIZE)
    for (let i = 0; i < cellCount; i++) {
      const at = base + ptrArrayStart + i * 2
      out.writeUInt16BE(db.readUInt16BE(at) - reserve, at)
    }
    out.writeUInt16BE(contentStart - reserve, base + headerOffset + 5)
  }
  if (pages > 0) out.writeUInt8(reserve, 20)
  return out
}

export function encryptSqlcipherPage(plain: Buffer, key: Buffer, pgno: number, salt: Buffer | null): Buffer {
  const iv = randomBytes(16)
  const cipher = createCipheriv('aes-256-cbc', key, iv)
  cipher.setAutoPadding(false)
  const out = Buffer.alloc(PAGE_SIZE)
  if (pgno === 1) {
    if (salt === null) throw new Error('page 1 needs a salt')
    salt.copy(out, 0)
    cipher.update(plain.subarray(16, USABLE)).copy(out, 16)
  } else {
    cipher.update(plain.subarray(0, USABLE)).copy(out, 0)
  }
  cipher.final()
  iv.copy(out, USABLE)
  randomBytes(PAGE_SIZE - USABLE - 16).copy(out, USABLE + 16)
  return out
}

export function encryptSqlcipherDb(plain: Buffer, key: Buffer, salt: Buffer): Buffer {
  const pages = Math.floor(plain.length / PAGE_SIZE)
  const parts: Buffer[] = []
  for (let p = 0; p < pages; p++) {
    parts.push(encryptSqlcipherPage(plain.subarray(p * PAGE_SIZE, (p + 1) * PAGE_SIZE), key, p + 1, p === 0 ? salt : null))
  }
  return Buffer.concat(parts)
}

export interface WalFrameSpec {
  pgno: number
  commit: number
  plain: Buffer
  salts?: [number, number]
  corruptChecksum?: boolean
}

export function buildWalBuffer(
  key: Buffer,
  frames: WalFrameSpec[],
  opts: { mode?: 'plain' | 'cipher'; bigEndian?: boolean; salt1?: number; salt2?: number } = {},
): Buffer {
  const mode = opts.mode ?? 'cipher'
  const bigEndian = opts.bigEndian ?? false
  const salt1 = opts.salt1 ?? 0x11111111
  const salt2 = opts.salt2 ?? 0x22222222
  const header = Buffer.alloc(32)
  header.writeUInt32BE(bigEndian ? 0x377f0683 : 0x377f0682, 0)
  header.writeUInt32BE(3007000, 4)
  header.writeUInt32BE(PAGE_SIZE, 8)
  header.writeUInt32BE(1, 12)
  header.writeUInt32BE(salt1, 16)
  header.writeUInt32BE(salt2, 20)
  const [h1, h2] = walChecksum(header.subarray(0, 24), 0, 0, bigEndian)
  header.writeUInt32BE(h1, 24)
  header.writeUInt32BE(h2, 28)
  const parts: Buffer[] = [header]
  let [s1, s2] = [h1, h2]
  for (const spec of frames) {
    const enc = encryptSqlcipherPage(spec.plain, key, spec.pgno, spec.pgno === 1 ? randomBytes(16) : null)
    const pageForChecksum = Buffer.from(spec.plain)
    enc.copy(pageForChecksum, USABLE, USABLE, PAGE_SIZE)
    const content = mode === 'cipher' ? enc : pageForChecksum
    const frameHeader = Buffer.alloc(24)
    frameHeader.writeUInt32BE(spec.pgno, 0)
    frameHeader.writeUInt32BE(spec.commit, 4)
    const [fSalt1, fSalt2] = spec.salts ?? [salt1, salt2]
    frameHeader.writeUInt32BE(fSalt1, 8)
    frameHeader.writeUInt32BE(fSalt2, 12)
    ;[s1, s2] = walChecksum(frameHeader.subarray(0, 8), s1, s2, bigEndian)
    ;[s1, s2] = walChecksum(content, s1, s2, bigEndian)
    frameHeader.writeUInt32BE(spec.corruptChecksum ? (s1 ^ 0xff) >>> 0 : s1, 16)
    frameHeader.writeUInt32BE(s2, 20)
    parts.push(frameHeader, enc)
  }
  return Buffer.concat(parts)
}

export function walChecksum(buf: Buffer, s1: number, s2: number, bigEndian: boolean): [number, number] {
  for (let i = 0; i + 8 <= buf.length; i += 8) {
    const a = bigEndian ? buf.readUInt32BE(i) : buf.readUInt32LE(i)
    const b = bigEndian ? buf.readUInt32BE(i + 4) : buf.readUInt32LE(i + 4)
    s1 = (s1 + a + s2) >>> 0
    s2 = (s2 + b + s1) >>> 0
  }
  return [s1, s2]
}

export function diffPageFrames(before: Buffer, after: Buffer): WalFrameSpec[] {
  const beforePages = Math.floor(before.length / PAGE_SIZE)
  const afterPages = Math.floor(after.length / PAGE_SIZE)
  const frames: WalFrameSpec[] = []
  for (let p = 0; p < afterPages; p++) {
    const page = after.subarray(p * PAGE_SIZE, (p + 1) * PAGE_SIZE)
    const oldPage = p < beforePages ? before.subarray(p * PAGE_SIZE, (p + 1) * PAGE_SIZE) : null
    if (!oldPage || !oldPage.equals(page)) frames.push({ pgno: p + 1, commit: 0, plain: Buffer.from(page) })
  }
  if (frames.length > 0) frames[frames.length - 1]!.commit = afterPages
  return frames
}

export function createPlainPageSource(db: Buffer): SqlitePageSource {
  const raw = db.readUInt16BE(16)
  const pageSize = raw === 1 ? 65536 : raw
  const pageCount = Math.floor(db.length / pageSize)
  return {
    pageCount,
    pageSize,
    page(pgno: number): Buffer {
      if (!Number.isInteger(pgno) || pgno < 1 || pgno > pageCount) throw new Error(`页号越界：${pgno}`)
      return db.subarray((pgno - 1) * pageSize, pgno * pageSize)
    },
  }
}
