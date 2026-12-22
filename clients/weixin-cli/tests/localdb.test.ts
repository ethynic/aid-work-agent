import assert from 'node:assert/strict'
import { createDecipheriv, randomBytes } from 'node:crypto'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { DatabaseSync } from 'node:sqlite'
import {
  createSqlcipherPageSource,
  SqliteReader,
  type SqlValue,
  type TableSchema,
} from '../src/platform/localdb.js'
import {
  buildWalBuffer,
  createPlainDb,
  createPlainPageSource,
  diffPageFrames,
  encryptSqlcipherDb,
  PAGE_SIZE,
  readPlainDb,
  shiftForReserved,
} from './fixtures/localdb.js'

interface NormCell {
  kind: 'null' | 'int' | 'float' | 'text' | 'blob'
  int?: bigint
  float?: number
  text?: string
  blob?: string
}

function normalize(v: unknown): NormCell {
  if (v === null || v === undefined) return { kind: 'null' }
  if (typeof v === 'bigint') return { kind: 'int', int: v }
  if (typeof v === 'number') {
    if (Number.isInteger(v)) return { kind: 'int', int: BigInt(v) }
    return { kind: 'float', float: v }
  }
  if (typeof v === 'string') return { kind: 'text', text: v }
  if (v instanceof Uint8Array) return { kind: 'blob', blob: Buffer.from(v).toString('hex') }
  throw new Error(`unexpected value type: ${typeof v}`)
}

function queryAll(db: DatabaseSync, sql: string, params: (string | number | bigint | Buffer | null)[] = []): unknown[][] {
  const stmt = db.prepare(sql)
  stmt.setReadBigInts(true)
  return stmt.all(...params).map((row) => Object.values(row as Record<string, unknown>))
}

function compareRows(actual: Array<{ rowid: number; values: (SqlValue | undefined)[] }>, expected: unknown[][], ipkColumn: number): void {
  assert.equal(actual.length, expected.length)
  for (let i = 0; i < expected.length; i++) {
    const row = actual[i]!
    const exp = expected[i]!
    assert.equal(row.values.length, exp.length, `row ${i} column count`)
    if (ipkColumn >= 0) assert.equal(BigInt(row.rowid), exp[ipkColumn] as bigint, `row ${i} rowid`)
    for (let c = 0; c < exp.length; c++) {
      const expectedCell: NormCell = c === ipkColumn ? { kind: 'null' } : normalize(exp[c])
      assert.deepEqual(normalize(row.values[c]), expectedCell, `row ${i} column ${c}`)
    }
  }
}

function scanAndCompare(reader: SqliteReader, db: DatabaseSync, table: TableSchema, selectSql: string, ipkColumn: number): void {
  const actual = [...reader.rows(table)]
  const expected = queryAll(db, selectSql)
  compareRows(actual, expected, ipkColumn)
}

test('reader walks multi-page multi-level b-trees and matches SQL row for row', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    createPlainDb(file, (db) => {
      db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT, score REAL, flag INTEGER)')
      const stmt = db.prepare('INSERT INTO t(body, score, flag) VALUES (?, ?, ?)')
      for (let i = 1; i <= 3000; i++) {
        stmt.run(`正文-${i}-${'内容'.repeat(400)}`, i % 2 === 0 ? i + 0.5 : null, i % 3)
      }
    })
    const buf = readPlainDb(file)
    const reader = new SqliteReader(createPlainPageSource(buf))
    const table = reader.findTable('t')
    assert.ok(table)
    assert.deepEqual(table.columns, ['id', 'body', 'score', 'flag'])
    const db = new DatabaseSync(file, { readOnly: true })
    try {
      scanAndCompare(reader, db, table!, 'SELECT id, body, score, flag FROM t ORDER BY rowid', 0)
      assert.ok(buf.length > 100 * PAGE_SIZE)
      for (const rowid of [1, 2, 1500, 2999, 3000]) {
        const row = reader.findRow(table!, rowid)
        assert.ok(row, `rowid ${rowid}`)
        const expected = queryAll(db, 'SELECT id, body, score, flag FROM t WHERE id = ?', [rowid])[0]!
        assert.equal(row!.rowid, rowid)
        for (let c = 0; c < expected.length; c++) {
          const expectedCell: NormCell = c === 0 ? { kind: 'null' } : normalize(expected[c])
          assert.deepEqual(normalize(row!.values[c]), expectedCell, `rowid ${rowid} column ${c}`)
        }
      }
      assert.equal(reader.findRow(table!, 3001), undefined)
      assert.equal(reader.findRow(table!, 0), undefined)
    } finally {
      db.close()
    }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('reader follows overflow chains for long text and blob values', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const longText = '长'.repeat(60_000) + '🎉' + 'x'.repeat(60_000)
    const longBlob = randomBytes(50_000)
    createPlainDb(file, (db) => {
      db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, txt TEXT, bin BLOB)')
      const stmt = db.prepare('INSERT INTO t(txt, bin) VALUES (?, ?)')
      stmt.run('短', null)
      stmt.run(longText, longBlob)
      stmt.run(null, randomBytes(0))
      stmt.run('a'.repeat(16340), null)
    })
    const buf = readPlainDb(file)
    assert.ok(buf.length > 40 * PAGE_SIZE)
    const reader = new SqliteReader(createPlainPageSource(buf))
    const table = reader.findTable('t')
    assert.ok(table)
    const db = new DatabaseSync(file, { readOnly: true })
    try {
      scanAndCompare(reader, db, table!, 'SELECT id, txt, bin FROM t ORDER BY rowid', 0)
    } finally {
      db.close()
    }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('reader decodes null, signed ints of every size, floats, big ints, unicode text and blobs', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    createPlainDb(file, (db) => {
      db.exec(`CREATE TABLE t(
        id INTEGER PRIMARY KEY,
        n1 INTEGER, n2 INTEGER, n3 INTEGER, n4 INTEGER, n6 INTEGER, n8 INTEGER,
        zero INTEGER, one INTEGER,
        f REAL,
        big INTEGER, negbig INTEGER,
        txt TEXT, emoji TEXT, empty TEXT,
        bin BLOB
      )`)
      db.exec(`INSERT INTO t(n1, n2, n3, n4, n6, n8, zero, one, f, big, negbig, txt, emoji, empty, bin) VALUES (
        -1, -300, -70000, -1700000000, -140000000000000, -4611686018427387904,
        0, 1,
        3.14159,
        123456789012345678, -123456789012345678,
        '中文文本', '群聊🎉表情👍', '',
        x'00ff10aa'
      )`)
      db.exec(`INSERT INTO t(n1, n2, n3, n4, n6, n8, zero, one, f, big, negbig, txt, emoji, empty, bin) VALUES (
        127, 32767, 8388607, 2147483647, 140737488355327, 9223372036854775807,
        0, 1,
        -0.5,
        9007199254740993, -9007199254740993,
        'row2', 'negative🎉', NULL,
        NULL
      )`)
    })
    const buf = readPlainDb(file)
    const reader = new SqliteReader(createPlainPageSource(buf))
    const table = reader.findTable('t')
    assert.ok(table)
    const rows = [...reader.rows(table)]
    assert.equal(rows.length, 2)
    const first = rows[0]!
    assert.equal(first.rowid, 1)
    assert.equal(first.values[0], null)
    assert.equal(first.values[1], -1)
    assert.equal(first.values[2], -300)
    assert.equal(first.values[3], -70000)
    assert.equal(first.values[4], -1700000000)
    assert.equal(first.values[5], -140000000000000)
    assert.equal(first.values[6], -4611686018427387904n)
    assert.equal(first.values[7], 0)
    assert.equal(first.values[8], 1)
    assert.equal(first.values[9], 3.14159)
    assert.equal(first.values[10], 123456789012345678n)
    assert.equal(first.values[11], -123456789012345678n)
    assert.equal(first.values[12], '中文文本')
    assert.equal(first.values[13], '群聊🎉表情👍')
    assert.equal(first.values[14], '')
    assert.ok(first.values[15] instanceof Buffer)
    assert.equal((first.values[15] as Buffer).toString('hex'), '00ff10aa')
    const db = new DatabaseSync(file, { readOnly: true })
    try {
      scanAndCompare(reader, db, table!, 'SELECT * FROM t ORDER BY rowid', 0)
    } finally {
      db.close()
    }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('records with fewer serials than table columns expose missing trailing columns as undefined', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    createPlainDb(file, (db) => {
      db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, a TEXT, b INTEGER)')
      db.exec("INSERT INTO t(a, b) VALUES ('old', 7)")
      db.exec('ALTER TABLE t ADD COLUMN c TEXT')
      db.exec("INSERT INTO t(a, b, c) VALUES ('new', 8, 'added')")
    })
    const reader = new SqliteReader(createPlainPageSource(readPlainDb(file)))
    const table = reader.findTable('t')
    assert.ok(table)
    assert.deepEqual(table.columns, ['id', 'a', 'b', 'c'])
    const rows = [...reader.rows(table)]
    assert.equal(rows.length, 2)
    assert.equal(rows[0]!.rowid, 1)
    assert.deepEqual([rows[0]!.values[0], rows[0]!.values[1], rows[0]!.values[2], rows[0]!.values[3]], [null, 'old', 7, undefined])
    assert.equal(rows[1]!.rowid, 2)
    assert.deepEqual([rows[1]!.values[1], rows[1]!.values[2], rows[1]!.values[3]], ['new', 8, 'added'])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('empty tables scan to nothing and findRow misses cleanly', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    createPlainDb(file, (db) => {
      db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, a TEXT)')
    })
    const reader = new SqliteReader(createPlainPageSource(readPlainDb(file)))
    const table = reader.findTable('t')
    assert.ok(table)
    assert.equal([...reader.rows(table)].length, 0)
    assert.equal(reader.findRow(table!, 1), undefined)
    assert.equal(reader.findTable('missing'), undefined)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('invalid page types and corrupt headers throw instead of being swallowed', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    createPlainDb(file, (db) => {
      db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, a TEXT)')
      const stmt = db.prepare('INSERT INTO t(a) VALUES (?)')
      for (let i = 1; i <= 50; i++) stmt.run(`v${i}`)
    })
    const buf = readPlainDb(file)
    const badMagic = Buffer.alloc(PAGE_SIZE, 0x41)
    badMagic.writeUInt16BE(PAGE_SIZE, 16)
    assert.throws(() => new SqliteReader(createPlainPageSource(badMagic)), /SQLite/)
    const corrupted = Buffer.from(buf)
    corrupted.writeUInt8(0x07, PAGE_SIZE)
    const reader = new SqliteReader(createPlainPageSource(corrupted))
    const table = reader.findTable('t')
    assert.ok(table)
    assert.throws(() => [...reader.rows(table!)], /页类型/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

function padBody(i: number): string {
  return String(i).padStart(4, '0') + 'y'.repeat(1980)
}

function makeCipherDb(file: string, rowCount: number): { plain: Buffer; shifted: Buffer; key: Buffer; salt: Buffer } {
  createPlainDb(file, (db) => {
    db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT)')
    const stmt = db.prepare('INSERT INTO t(body) VALUES (?)')
    for (let i = 1; i <= rowCount; i++) stmt.run(padBody(i))
  })
  const plain = readPlainDb(file)
  const shifted = shiftForReserved(plain)
  return { plain, shifted, key: randomBytes(32), salt: randomBytes(16) }
}

test('sqlcipher page source decrypts pages lazily and the reader walks the reserved-size layout', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { shifted, key, salt } = makeCipherDb(file, 500)
    const enc = encryptSqlcipherDb(shifted, key, salt)
    const wrongKeySource = createSqlcipherPageSource(enc, null, randomBytes(32), salt.toString('hex'))
    assert.throws(() => new SqliteReader(wrongKeySource))
    const source = createSqlcipherPageSource(enc, null, key, salt.toString('hex'))
    assert.equal(source.pageCount, Math.floor(shifted.length / PAGE_SIZE))
    const reader = new SqliteReader(source)
    const table = reader.findTable('t')
    assert.ok(table)
    const rows = [...reader.rows(table)]
    assert.equal(rows.length, 500)
    assert.equal(rows[0]!.values[1], padBody(1))
    assert.equal(rows[499]!.values[1], padBody(500))
    const found = reader.findRow(table!, 234)
    assert.ok(found)
    assert.equal(found!.values[1], padBody(234))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('sqlcipher page source rejects salt mismatch and short files', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { shifted, key, salt } = makeCipherDb(file, 10)
    const enc = encryptSqlcipherDb(shifted, key, salt)
    assert.throws(() => createSqlcipherPageSource(enc, null, key, randomBytes(16).toString('hex')), /salt/)
    assert.throws(() => createSqlcipherPageSource(enc.subarray(0, 100), null, key, salt.toString('hex')), /salt|完整/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

function buildWalScenario(dir: string, rowCountV1: number, rowCountV2: number) {
  const v1File = join(dir, 'v1.db')
  const v2File = join(dir, 'v2.db')
  const make = (file: string, count: number) => {
    createPlainDb(file, (db) => {
      db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, body TEXT)')
      const stmt = db.prepare('INSERT INTO t(body) VALUES (?)')
      for (let i = 1; i <= count; i++) stmt.run(padBody(i))
    })
    return shiftForReserved(readPlainDb(file))
  }
  const v1 = make(v1File, rowCountV1)
  const v2 = make(v2File, rowCountV2)
  return { v1, v2 }
}

function readBodies(reader: SqliteReader): string[] {
  const table = reader.findTable('t')
  assert.ok(table)
  return [...reader.rows(table!)].map((r) => String(r.values[1]))
}

test('wal replay applies committed cipher-checksummed frames including db growth', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 400)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const wal = buildWalBuffer(key, diffPageFrames(v1, v2), { mode: 'cipher' })
    const source = createSqlcipherPageSource(enc, wal, key, salt.toString('hex'))
    assert.equal(source.pageCount, Math.floor(v2.length / PAGE_SIZE))
    const reader = new SqliteReader(source)
    assert.deepEqual(readBodies(reader), Array.from({ length: 400 }, (_, i) => padBody(i + 1)))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('wal replay applies committed plain-checksummed frames', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 300)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const wal = buildWalBuffer(key, diffPageFrames(v1, v2), { mode: 'plain' })
    const reader = new SqliteReader(createSqlcipherPageSource(enc, wal, key, salt.toString('hex')))
    assert.deepEqual(readBodies(reader), Array.from({ length: 300 }, (_, i) => padBody(i + 1)))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('wal replay honors big-endian checksum words', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 200)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const wal = buildWalBuffer(key, diffPageFrames(v1, v2), { mode: 'cipher', bigEndian: true })
    const reader = new SqliteReader(createSqlcipherPageSource(enc, wal, key, salt.toString('hex')))
    assert.deepEqual(readBodies(reader), Array.from({ length: 200 }, (_, i) => padBody(i + 1)))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('wal frames after the last commit frame are ignored', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 300)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const frames = diffPageFrames(v1, v2)
    const last = frames[frames.length - 1]!
    const postCommitPlain = Buffer.from(v2.subarray(0, PAGE_SIZE))
    frames.push({ pgno: 2, commit: 0, plain: postCommitPlain })
    last.commit = Math.floor(v2.length / PAGE_SIZE)
    const wal = buildWalBuffer(key, frames, { mode: 'cipher' })
    const reader = new SqliteReader(createSqlcipherPageSource(enc, wal, key, salt.toString('hex')))
    assert.deepEqual(readBodies(reader), Array.from({ length: 300 }, (_, i) => padBody(i + 1)))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('stale frames whose salts differ from the wal header replay nothing', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 300)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const frames = diffPageFrames(v1, v2).map((f) => ({ ...f, salts: [0xdeadbeef, 0x0badc0de] as [number, number] }))
    const wal = buildWalBuffer(key, frames, { mode: 'cipher' })
    const source = createSqlcipherPageSource(enc, wal, key, salt.toString('hex'))
    assert.equal(source.pageCount, Math.floor(v1.length / PAGE_SIZE))
    assert.deepEqual(readBodies(new SqliteReader(source)), Array.from({ length: 100 }, (_, i) => padBody(i + 1)))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('a checksum failure terminates replay and later frames are not applied', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 300)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const frames = diffPageFrames(v1, v2)
    const commitIndex = frames.length - 1
    const committedPages = frames[commitIndex]!.commit
    frames[commitIndex]!.commit = 0
    frames.splice(1, 0, { pgno: 2, commit: 0, plain: Buffer.from(v2.subarray(0, PAGE_SIZE)), corruptChecksum: true })
    frames[frames.length - 1]!.commit = committedPages
    const wal = buildWalBuffer(key, frames, { mode: 'cipher' })
    const source = createSqlcipherPageSource(enc, wal, key, salt.toString('hex'))
    assert.equal(source.pageCount, Math.floor(v1.length / PAGE_SIZE))
    const bodies = readBodies(new SqliteReader(source))
    assert.equal(bodies.length, 100)
    assert.equal(bodies[0], padBody(1))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('wal without a commit frame replays nothing and missing wal keeps the main db', () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-localdb-'))
  const file = join(dir, 'plain.db')
  try {
    const { v1, v2 } = buildWalScenario(dir, 100, 300)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    const enc = encryptSqlcipherDb(v1, key, salt)
    const frames = diffPageFrames(v1, v2).map((f) => ({ ...f, commit: 0 }))
    const noCommit = createSqlcipherPageSource(enc, buildWalBuffer(key, frames, { mode: 'cipher' }), key, salt.toString('hex'))
    assert.equal(noCommit.pageCount, Math.floor(v1.length / PAGE_SIZE))
    const noWal = createSqlcipherPageSource(enc, null, key, salt.toString('hex'))
    assert.equal(noWal.pageCount, Math.floor(v1.length / PAGE_SIZE))
    assert.deepEqual(readBodies(new SqliteReader(noWal)), Array.from({ length: 100 }, (_, i) => padBody(i + 1)))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
