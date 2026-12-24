import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { DatabaseSync } from 'node:sqlite'
import { parseArgs } from '../src/cli/args.js'
import { labCommand } from '../src/cli/commands/lab.js'
import { createWeixinChatExportOperation, type ChatExportArgs } from '../src/operations/chatExport.js'
import { createWeixinDecodePrepOperation, runLinuxDecode } from '../src/operations/decodePrep.js'
import { CancelledError, CodedOperationError, type OpContext, type OperationResult, type WeixinOperation } from '../src/operations/types.js'
import { extractMovabsMaskCandidates, recoverLinuxDatabaseKeys, type LinuxDbKey, type LinuxMemDeps } from '../src/platform/linuxmem.js'
import { createPlainDb, encryptSqlcipherDb, readPlainDb, shiftForReserved } from './fixtures/localdb.js'

const CODE_BASE = 0x00400000n
const ANON_BASE = 0x01000000n
const ANON2_BASE = 0x02000000n
const DEV_BASE = 0x03000000n
const SHM_BASE = 0x03100000n
const VDSO_BASE = 0x03200000n
const VVAR_BASE = 0x03300000n
const VSYS_BASE = 0x03400000n
const REGION_SIZE = 0x10000
const EXE_PATH = '/opt/wechat/wechat'

interface Segment {
  base: bigint
  data: Buffer
}

interface ProviderSpec {
  at: number
  blocks: number[]
}

interface DbMemorySpec {
  ctxAt: number
  saltAt: number
  salt: Buffer
  saltPtr?: bigint
  providers: ProviderSpec[]
  maskedBlocks: Buffer[]
}

class FakeMem {
  readonly reads: Array<{ start: bigint; length: number }> = []

  constructor(private readonly segments: Segment[]) {}

  read(address: bigint, length: number): Buffer {
    this.reads.push({ start: address, length })
    const seg = this.segments.find((s) => address >= s.base && address + BigInt(length) <= s.base + BigInt(s.data.length))
    if (!seg) throw new Error(`unmapped read at 0x${address.toString(16)}`)
    const offset = Number(address - seg.base)
    return seg.data.subarray(offset, offset + length)
  }

  covered(start: bigint, end: bigint): number {
    return this.reads.filter((r) => r.start >= start && r.start < end).length
  }
}

function makeSeg(base: bigint, size: number = REGION_SIZE): Segment {
  return { base, data: randomBytes(size) }
}

function seedDb(seg: Segment, spec: DbMemorySpec): void {
  const d = seg.data
  spec.salt.copy(d, spec.saltAt)
  const blockOffsets = spec.providers.flatMap((p) => p.blocks)
  spec.maskedBlocks.forEach((block, i) => block.copy(d, blockOffsets[i]!))
  d.set([0x00, 0xe8, 0x03, 0x00, 0x02, 0x00, 0x00, 0x00], spec.ctxAt + 4)
  d.writeUInt32LE(32, spec.ctxAt + 0x10)
  d.writeUInt32LE(4096, spec.ctxAt + 0x1c)
  d.writeUInt32LE(80, spec.ctxAt + 0x24)
  d.writeBigUInt64LE(spec.saltPtr ?? seg.base + BigInt(spec.saltAt), spec.ctxAt + 0x48)
  spec.providers.forEach((provider, i) => {
    d.writeBigUInt64LE(seg.base + BigInt(provider.at), spec.ctxAt + (i === 0 ? 0x68 : 0x70))
  })
  for (const provider of spec.providers) {
    provider.blocks.forEach((blockAt, i) => {
      d.writeBigUInt64LE(seg.base + BigInt(blockAt), provider.at + 8 + i * 8)
    })
  }
}

function xor32(a: Buffer, b: Buffer): Buffer {
  const out = Buffer.alloc(32)
  for (let i = 0; i < 32; i++) out[i] = a[i]! ^ b[i]!
  return out
}

function fixtureMaps(): string {
  const line = (base: bigint, perms: string, path = '') =>
    `${base.toString(16).padStart(8, '0')}-${(base + BigInt(REGION_SIZE)).toString(16).padStart(8, '0')} ${perms} 00000000 08:05 1234 ${path}`.trimEnd()
  return [
    line(CODE_BASE, 'r-xp', EXE_PATH),
    line(ANON_BASE, 'rw-p'),
    line(ANON2_BASE, 'rw-p', '/home/u/xwechat_files/acct/db_storage/message/message_0.db-wal'),
    line(DEV_BASE, 'rw-p', '/dev/nvidia0'),
    line(SHM_BASE, 'rw-p', '/dev/shm/sem.wechat'),
    line(VDSO_BASE, 'rw-p', '[vdso]'),
    line(VVAR_BASE, 'rw-p', '[vvar]'),
    line(VSYS_BASE, 'rw-p', '[vsyscall]'),
  ].join('\n') + '\n'
}

function writeMaskRun(d: Buffer, mask: Buffer, offset = 0x100): void {
  let off = offset
  for (let i = 0; i < 4; i++) {
    d[off] = i % 2 === 0 ? 0x48 : 0x49
    d[off + 1] = 0xb8 + i
    mask.subarray(i * 8, i * 8 + 8).copy(d, off + 2)
    off += 10
    if (i < 3) {
      d.set([0x48, 0x89, 0x46, 0x10], off)
      off += 4
    }
  }
}

function writeBrokenMaskRun(codeSeg: Segment): void {
  const d = codeSeg.data
  for (const at of [0x100, 0x10a, 0x114]) {
    d[at] = 0x48
    d[at + 1] = 0xb8
    randomBytes(8).copy(d, at + 2)
  }
  d[0x500] = 0x48
  d[0x501] = 0xbb
  randomBytes(8).copy(d, 0x502)
}

function buildSegments(mask: Buffer | null, specs: DbMemorySpec[]): Segment[] {
  const code = makeSeg(CODE_BASE)
  if (mask) writeMaskRun(code.data, mask)
  else writeBrokenMaskRun(code)
  const data = makeSeg(ANON_BASE)
  for (const spec of specs) seedDb(data, spec)
  return [code, data, makeSeg(ANON2_BASE), makeSeg(SHM_BASE)]
}

function buildDeps(segments: Segment[], opts: { pids?: number[]; exe?: string; chunkSize?: number } = {}): { mem: FakeMem; deps: LinuxMemDeps } {
  const mem = new FakeMem(segments)
  const deps: LinuxMemDeps = {
    listWeixinPids: () => opts.pids ?? [4242],
    readExePath: () => opts.exe ?? EXE_PATH,
    readMaps: () => fixtureMaps(),
    openMem: () => ({ read: (address, length) => mem.read(address, length) }),
    chunkSize: opts.chunkSize,
  }
  return { mem, deps }
}

function twoDbSpecs(key1: Buffer, salt1: Buffer, key2: Buffer, salt2: Buffer, mask: Buffer): DbMemorySpec[] {
  return [
    {
      ctxAt: 0x100,
      saltAt: 0x200,
      salt: salt1,
      providers: [
        { at: 0x300, blocks: [0x340, 0x380] },
        { at: 0x3c0, blocks: [0x400] },
      ],
      maskedBlocks: [xor32(key1, mask), randomBytes(32), xor32(key1, mask)],
    },
    {
      ctxAt: 0x1000,
      saltAt: 0x1100,
      salt: salt2,
      providers: [{ at: 0x1200, blocks: [0x1240, 0x1280] }],
      maskedBlocks: [xor32(key2, mask), xor32(key1, mask)],
    },
  ]
}

function writeEncryptedDb(root: string, rel: string, key: Buffer, salt: Buffer): void {
  const abs = join(root, rel)
  mkdirSync(dirname(abs), { recursive: true })
  createPlainDb(abs, (db) => {
    db.exec('CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)')
    db.prepare('INSERT INTO t(v) VALUES (?)').run('x')
  })
  writeFileSync(abs, encryptSqlcipherDb(shiftForReserved(readPlainDb(abs)), key, salt))
}

function opCtx(): OpContext {
  return { signal: new AbortController().signal, progress() {} }
}

function captureConsole(): { logs: string[]; errors: string[]; restore: () => void } {
  const logs: string[] = []
  const errors: string[] = []
  const origLog = console.log
  const origError = console.error
  console.log = (line?: unknown) => logs.push(String(line))
  console.error = (line?: unknown) => errors.push(String(line))
  return {
    logs,
    errors,
    restore: () => {
      console.log = origLog
      console.error = origError
    },
  }
}

function expectedTime(seconds: number): string {
  const d = new Date(seconds * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

function movabsRunBuffer(gaps: number[]): Buffer {
  const buf = Buffer.alloc(gaps.reduce((a, g) => a + g, 10) + 16)
  let off = 0
  for (let i = 0; i <= gaps.length; i++) {
    buf[off] = i % 2 === 0 ? 0x48 : 0x49
    buf[off + 1] = 0xb8 + i
    Buffer.alloc(8, i + 1).copy(buf, off + 2)
    if (i < gaps.length) {
      Buffer.alloc(Math.max(gaps[i]! - 10, 0), 0x90).copy(buf, off + 10)
      off += gaps[i]!
    }
  }
  return buf
}

function maskOf(indices: number[]): Buffer {
  return Buffer.concat(indices.map((i) => Buffer.alloc(8, i + 1)))
}

test('movabs run extraction needs four immediates spaced 10..18 bytes apart', () => {
  assert.deepEqual(extractMovabsMaskCandidates(movabsRunBuffer([14, 14, 14])), [maskOf([0, 1, 2, 3])])
  assert.deepEqual(extractMovabsMaskCandidates(movabsRunBuffer([10, 10, 10])), [maskOf([0, 1, 2, 3])])
  assert.deepEqual(extractMovabsMaskCandidates(movabsRunBuffer([12, 12, 12, 12])), [maskOf([0, 1, 2, 3]), maskOf([1, 2, 3, 4])])
  assert.deepEqual(extractMovabsMaskCandidates(movabsRunBuffer([19, 12, 12])), [])
  assert.deepEqual(extractMovabsMaskCandidates(movabsRunBuffer([9, 12, 12])), [])
  assert.deepEqual(extractMovabsMaskCandidates(movabsRunBuffer([14, 14])), [])
  const withPseudo = Buffer.alloc(64)
  const imm0 = Buffer.from([1, 1, 0x48, 0xbc, 1, 1, 1, 1])
  withPseudo[0] = 0x48
  withPseudo[1] = 0xb8
  imm0.copy(withPseudo, 2)
  withPseudo[14] = 0x48
  withPseudo[15] = 0xbb
  Buffer.alloc(8, 2).copy(withPseudo, 16)
  withPseudo[28] = 0x49
  withPseudo[29] = 0xbc
  Buffer.alloc(8, 3).copy(withPseudo, 30)
  withPseudo[42] = 0x48
  withPseudo[43] = 0xbd
  Buffer.alloc(8, 4).copy(withPseudo, 44)
  assert.deepEqual(
    extractMovabsMaskCandidates(withPseudo),
    [
      Buffer.concat([imm0, Buffer.alloc(8, 2), Buffer.alloc(8, 3), Buffer.alloc(8, 4)]),
      Buffer.concat([Buffer.from([1, 1, 1, 1, 0, 0, 0, 0]), Buffer.alloc(8, 2), Buffer.alloc(8, 3), Buffer.alloc(8, 4)]),
    ],
  )
})

test('a pseudo movabs right before the real run no longer hides the real candidate', () => {
  const mask = Buffer.alloc(32, 0x5a)
  const run = Buffer.alloc(64)
  writeMaskRun(run, mask, 0)
  const repro = Buffer.concat([Buffer.from([0x48, 0xb8, 0, 0, 0, 0]), run])
  assert.deepEqual(extractMovabsMaskCandidates(repro), [mask])
})

test('linux scan recovers every database key through the shared decode path', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key1 = randomBytes(32)
    const salt1 = randomBytes(16)
    const key2 = randomBytes(32)
    const salt2 = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/contact/contact.db', key1, salt1)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key2, salt2)
    const segments = buildSegments(mask, twoDbSpecs(key1, salt1, key2, salt2, mask))
    const { deps } = buildDeps(segments)
    const keys = await recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal)
    assert.equal(keys.length, 2)
    const contact = keys.find((k) => k.path === 'acct/db_storage/contact/contact.db')
    const message = keys.find((k) => k.path === 'acct/db_storage/message/message_0.db')
    assert.ok(contact && message)
    assert.equal(contact.saltHex, salt1.toString('hex'))
    assert.deepEqual([...contact.key], [...key1])
    assert.equal(message.saltHex, salt2.toString('hex'))
    assert.deepEqual([...message.key], [...key2])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('linux decode-prep reports readiness without any key, mask or encrypted_key material', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key1 = randomBytes(32)
    const salt1 = randomBytes(16)
    const key2 = randomBytes(32)
    const salt2 = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/contact/contact.db', key1, salt1)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key2, salt2)
    const segments = buildSegments(mask, twoDbSpecs(key1, salt1, key2, salt2, mask))
    const { deps } = buildDeps(segments)
    const stages: string[] = []
    const operation = createWeixinDecodePrepOperation({
      platform: () => 'linux',
      runLinuxFn: (root, signal) => runLinuxDecode(root, signal, deps),
    })
    const result = await operation.execute({ data_root: dir }, {
      signal: new AbortController().signal,
      progress: (p) => stages.push(p.stage),
    })
    assert.equal(result.success, true)
    assert.equal(result.code, 'OK')
    assert.ok(result.message.includes('2 个数据库'))
    assert.deepEqual(result.data, { ready: true, platform: 'linux', database_count: 2, data_root: dir })
    assert.ok(stages.includes('execute'))
    const serialized = JSON.stringify(result)
    for (const secret of [key1, key2, mask]) {
      assert.ok(!serialized.includes(secret.toString('hex')))
    }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('linux scan finds codec contexts that straddle chunk boundaries', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key, salt)
    const segments = buildSegments(mask, [
      {
        ctxAt: 88,
        saltAt: 0x200,
        salt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ])
    const { deps } = buildDeps(segments, { chunkSize: 96 })
    const keys = await recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal)
    assert.equal(keys.length, 1)
    assert.equal(keys[0]!.path, 'acct/db_storage/message/message_0.db')
    assert.deepEqual([...keys[0]!.key], [...key])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('a codec ctx feature with only six leading bytes inside the previous chunk is still found', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key, salt)
    const segments = buildSegments(mask, [
      {
        ctxAt: 86,
        saltAt: 0x200,
        salt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ])
    const { deps } = buildDeps(segments, { chunkSize: 96 })
    const keys = await recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal)
    assert.equal(keys.length, 1)
    assert.equal(keys[0]!.path, 'acct/db_storage/message/message_0.db')
    assert.deepEqual([...keys[0]!.key], [...key])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('a movabs group starting within the last 40 bytes of a code chunk still yields the mask', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key, salt)
    const code = makeSeg(CODE_BASE)
    writeMaskRun(code.data, mask, 96 - 40)
    const data = makeSeg(ANON_BASE)
    seedDb(data, {
      ctxAt: 0x100,
      saltAt: 0x200,
      salt,
      providers: [{ at: 0x300, blocks: [0x340] }],
      maskedBlocks: [xor32(key, mask)],
    })
    const { deps } = buildDeps([code, data, makeSeg(ANON2_BASE), makeSeg(SHM_BASE)], { chunkSize: 96 })
    const keys = await recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal)
    assert.equal(keys.length, 1)
    assert.deepEqual([...keys[0]!.key], [...key])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('salt pointers at or beyond the upper bound are never dereferenced and fail as 不能解码', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key, salt)
    const segments = buildSegments(mask, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt,
        saltPtr: 0x800000000000n,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
      {
        ctxAt: 0x1000,
        saltAt: 0x1100,
        salt,
        saltPtr: 0x800000000001n,
        providers: [{ at: 0x1200, blocks: [0x1240] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ])
    const { mem, deps } = buildDeps(segments)
    await assert.rejects(
      () => recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal),
      (err: unknown) => err instanceof CodedOperationError && err.code === 'CONTENT_UNAVAILABLE' && err.message === '不能解码',
    )
    assert.ok(!mem.reads.some((r) => r.start >= 0x800000000000n))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('plain sqlite files under db_storage are skipped and not counted', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key, salt)
    const plainAbs = join(dir, 'acct/db_storage/message/plain.db')
    mkdirSync(dirname(plainAbs), { recursive: true })
    writeFileSync(plainAbs, Buffer.concat([Buffer.from('SQLite format 3\0', 'latin1'), randomBytes(64)]))
    const segments = buildSegments(mask, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ])
    const { deps } = buildDeps(segments)
    const keys = await recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal)
    assert.equal(keys.length, 1)
    assert.equal(keys[0]!.path, 'acct/db_storage/message/message_0.db')
    const operation = createWeixinDecodePrepOperation({
      platform: () => 'linux',
      runLinuxFn: (root, signal) => runLinuxDecode(root, signal, deps),
    })
    const result = await operation.execute({ data_root: dir }, opCtx())
    assert.equal(result.success, true)
    assert.equal(result.data.database_count, 1)
    assert.ok(!JSON.stringify(result).includes('plain.db'))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('linux scan never reads forbidden regions but reads /dev/shm', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/contact/contact.db', key, salt)
    const segments = buildSegments(mask, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ])
    const { mem, deps } = buildDeps(segments)
    const keys = await recoverLinuxDatabaseKeys(dir, deps, new AbortController().signal)
    assert.equal(keys.length, 1)
    for (const base of [DEV_BASE, VDSO_BASE, VVAR_BASE, VSYS_BASE]) {
      assert.equal(mem.covered(base, base + BigInt(REGION_SIZE)), 0, `region at 0x${base.toString(16)} must never be read`)
    }
    assert.ok(mem.covered(SHM_BASE, SHM_BASE + BigInt(REGION_SIZE)) > 0)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('linux scan fails as 不能解码 when no weixin process, no movabs run or no salt matches', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const key = randomBytes(32)
    const salt = randomBytes(16)
    writeEncryptedDb(dir, 'acct/db_storage/message/message_0.db', key, salt)
    const signal = new AbortController().signal
    const missingProcess = buildDeps(buildSegments(mask, twoDbSpecs(key, salt, randomBytes(32), randomBytes(16), mask)), { pids: [] })
    await assert.rejects(
      () => recoverLinuxDatabaseKeys(dir, missingProcess.deps, signal),
      (err: unknown) => err instanceof CodedOperationError && err.code === 'WEIXIN_NOT_FOUND' && err.message === '不能解码',
    )
    const noMask = buildDeps(buildSegments(null, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(randomBytes(32), randomBytes(32))],
      },
    ]))
    await assert.rejects(
      () => recoverLinuxDatabaseKeys(dir, noMask.deps, signal),
      (err: unknown) => err instanceof CodedOperationError && err.code === 'CONTENT_UNAVAILABLE' && err.message === '不能解码',
    )
    const saltMismatch = buildDeps(buildSegments(mask, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt: randomBytes(16),
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ]))
    await assert.rejects(
      () => recoverLinuxDatabaseKeys(dir, saltMismatch.deps, signal),
      (err: unknown) => err instanceof CodedOperationError && err.code === 'CONTENT_UNAVAILABLE' && err.message === '不能解码',
    )
    const abort = new AbortController()
    abort.abort()
    const cancelDeps = buildDeps(buildSegments(mask, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(key, mask)],
      },
    ])).deps
    await assert.rejects(
      () => recoverLinuxDatabaseKeys(dir, cancelDeps, abort.signal),
      (err: unknown) => err instanceof CancelledError,
    )
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('linux chat-export exports messages identical to the reference fixture', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-linuxmem-'))
  try {
    const mask = randomBytes(32)
    const contactKey = randomBytes(32)
    const contactSalt = randomBytes(16)
    const msgKey = randomBytes(32)
    const msgSalt = randomBytes(16)
    const groupUsername = '999888@chatroom'
    const msgTable = `Msg_${createHash('md5').update(groupUsername, 'utf8').digest('hex')}`
    const contactAbs = join(dir, 'acct/db_storage/contact/contact.db')
    mkdirSync(dirname(contactAbs), { recursive: true })
    createPlainDb(contactAbs, (db) => {
      db.exec('CREATE TABLE contact(id INTEGER PRIMARY KEY, username TEXT, nick_name TEXT, remark TEXT)')
      const stmt = db.prepare('INSERT INTO contact(username, nick_name, remark) VALUES (?, ?, ?)')
      stmt.run(groupUsername, '合成群', null)
      stmt.run('wxid_alice', '爱丽丝', null)
      stmt.run('wxid_bob', '鲍勃', null)
    })
    const msgAbs = join(dir, 'acct/db_storage/message/message_0.db')
    mkdirSync(dirname(msgAbs), { recursive: true })
    createPlainDb(msgAbs, (db: DatabaseSync) => {
      db.exec('CREATE TABLE Name2Id(user_name TEXT PRIMARY KEY, is_session INTEGER)')
      db.exec(`CREATE TABLE ${msgTable}(local_id INTEGER PRIMARY KEY AUTOINCREMENT, local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT)`)
      const n2i = db.prepare('INSERT INTO Name2Id(user_name, is_session) VALUES (?, ?)')
      n2i.run('wxid_alice', 1)
      n2i.run('wxid_bob', 1)
      const msg = db.prepare(`INSERT INTO ${msgTable}(local_type, sort_seq, create_time, real_sender_id, message_content) VALUES (?, ?, ?, ?, ?)`)
      msg.run(1, 1, 1760000001, 1, '第一条')
      msg.run(1, 2, 1760000002, 2, 'wxid_bob:\r\n第二条')
      msg.run(1, 3, 1760000003, 1, '第三条')
    })
    writeFileSync(contactAbs, encryptSqlcipherDb(shiftForReserved(readPlainDb(contactAbs)), contactKey, contactSalt))
    writeFileSync(msgAbs, encryptSqlcipherDb(shiftForReserved(readPlainDb(msgAbs)), msgKey, msgSalt))
    const segments = buildSegments(mask, [
      {
        ctxAt: 0x100,
        saltAt: 0x200,
        salt: contactSalt,
        providers: [{ at: 0x300, blocks: [0x340] }],
        maskedBlocks: [xor32(contactKey, mask)],
      },
      {
        ctxAt: 0x1000,
        saltAt: 0x1100,
        salt: msgSalt,
        providers: [{ at: 0x1200, blocks: [0x1240] }],
        maskedBlocks: [xor32(msgKey, mask)],
      },
    ])
    const { deps } = buildDeps(segments)
    const operation = createWeixinChatExportOperation({
      platform: () => 'linux',
      runLinuxFn: (root, signal) => runLinuxDecode(root, signal, deps),
    })
    const result = await operation.execute({ name: '合成群', limit: 100, data_root: dir }, opCtx())
    assert.equal(result.success, true)
    assert.equal(result.code, 'OK')
    assert.deepEqual(result.data.chat, { name: '合成群', username: groupUsername })
    assert.equal(result.data.count, 3)
    assert.deepEqual(result.data.messages, [
      { timestamp: 1760000001, time: expectedTime(1760000001), sender: '爱丽丝', kind: 'text', text: '第一条' },
      { timestamp: 1760000002, time: expectedTime(1760000002), sender: '鲍勃', kind: 'text', text: '第二条' },
      { timestamp: 1760000003, time: expectedTime(1760000003), sender: '爱丽丝', kind: 'text', text: '第三条' },
    ])
    const serialized = JSON.stringify(result)
    for (const secret of [contactKey, msgKey, mask]) {
      assert.ok(!serialized.includes(secret.toString('hex')))
    }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('lab on linux requires --data-root for decode-prep with exit code 2', async () => {
  const { errors, restore } = captureConsole()
  try {
    const missing = await labCommand(parseArgs(['lab', '--domain', 'decode-prep']), { platform: () => 'linux' })
    assert.equal(missing, 2)
    assert.equal(errors.length, 1)
    assert.ok(errors[0]!.includes('用法：lab --domain decode-prep --data-root <数据根目录>'))
    const extra = await labCommand(parseArgs(['lab', '--domain', 'decode-prep', '--data-root', '/dr', '--extra']), { platform: () => 'linux' })
    assert.equal(extra, 2)
    assert.equal(errors.length, 2)
    const empty = await labCommand(parseArgs(['lab', '--domain', 'decode-prep', '--data-root']), { platform: () => 'linux' })
    assert.equal(empty, 2)
  } finally {
    restore()
  }
})

test('lab on linux requires --data-root for chat-export and dispatches with it', async () => {
  const { logs, errors, restore } = captureConsole()
  try {
    const missing = await labCommand(parseArgs(['lab', '--domain', 'chat-export', '--name', '群']), { platform: () => 'linux' })
    assert.equal(missing, 2)
    assert.equal(errors.length, 1)
    assert.ok(errors[0]!.includes('用法：lab --domain chat-export --name <会话名> [--limit N] --data-root <数据根目录>'))
    const captured: ChatExportArgs[] = []
    const factory = (args: ChatExportArgs): WeixinOperation<ChatExportArgs> => {
      captured.push(args)
      const result: OperationResult = {
        success: true,
        code: 'OK',
        message: '已导出',
        effect: 'none',
        data: { count: 0, messages: [] },
        retryable: false,
        run_id: 'test-run',
      }
      return { name: 'fake_chat_export', execute: async () => result }
    }
    const withLimit = await labCommand(
      parseArgs(['lab', '--domain', 'chat-export', '--name', '群', '--limit', '5', '--data-root', '/dr']),
      { platform: () => 'linux', createChatExportOperation: factory },
    )
    assert.equal(withLimit, 0)
    const defaultLimit = await labCommand(
      parseArgs(['lab', '--domain', 'chat-export', '--name', '群', '--data-root', '/dr']),
      { platform: () => 'linux', createChatExportOperation: factory },
    )
    assert.equal(defaultLimit, 0)
    assert.deepEqual(captured, [
      { name: '群', limit: 5, data_root: '/dr' },
      { name: '群', limit: 100, data_root: '/dr' },
    ])
    assert.equal(errors.length, 1)
    assert.equal(logs.length, 2)
  } finally {
    restore()
  }
})

test('lab on linux dispatches decode-prep and reports a missing weixin process deterministically', async () => {
  const { logs, restore } = captureConsole()
  try {
    const exit = await labCommand(parseArgs(['lab', '--domain', 'decode-prep', '--data-root', '/dr']), { platform: () => 'linux' })
    assert.equal(exit, 1)
    assert.equal(logs.length, 1)
    const parsed = JSON.parse(logs[0]!) as { success: boolean; code: string; message: string }
    assert.equal(parsed.success, false)
    assert.equal(parsed.code, 'WEIXIN_NOT_FOUND')
    assert.equal(parsed.message, '不能解码')
    assert.ok(!('encrypted_key' in parsed))
  } finally {
    restore()
  }
})

const DIST_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const CLI = join(DIST_ROOT, 'src', 'cli', 'index.js')
const README = join(DIST_ROOT, '..', 'README.md')

function runCli(args: string[]): { status: number | null; stdout: string; stderr: string } {
  const r = spawnSync(process.execPath, [CLI, ...args], {
    encoding: 'utf8',
    timeout: 30000,
    env: { ...process.env, AID_WEIXIN_MUTEX_SCOPE: 'linuxmem-test-' + process.pid },
  })
  return { status: r.status, stdout: r.stdout ?? '', stderr: r.stderr ?? '' }
}

test('lab on windows rejects --data-root with exit code 2', { skip: process.platform !== 'win32' }, () => {
  for (const args of [
    ['lab', '--domain', 'decode-prep', '--data-root', 'x'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--data-root', 'x'],
  ]) {
    const { status, stderr } = runCli(args)
    assert.equal(status, 2, args.join(' '))
    assert.ok(stderr.includes('用法：lab --domain'), args.join(' '))
    assert.equal(stderr.trim().split(/\r?\n/).length, 1, args.join(' '))
  }
})

test('lab stays hidden from help and README including --data-root', () => {
  for (const args of [[], ['help']]) {
    const { status, stdout } = runCli(args)
    for (const word of ['decode-prep', 'chat-export', 'data-root', 'lab']) {
      assert.ok(!stdout.includes(word), `${args.join(' ')} must not mention ${word}`)
    }
    assert.equal(status, args.length === 0 ? 2 : 0)
  }
  const readme = readFileSync(README, 'utf8')
  for (const word of ['decode-prep', 'chat-export', 'chat_export', 'data-root']) {
    assert.ok(!readme.includes(word), `README must not mention ${word}`)
  }
})
