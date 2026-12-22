/** Media send intent and reconciliation with an encrypted local DB fixture; no real UI or attachment send. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createWecomSendImageOperation } from '../src/operations/sendImage.js'
import { createWecomSendFileOperation } from '../src/operations/sendFile.js'
import { createWecomSendStatusOperation } from '../src/operations/sendStatus.js'
import { CodedOperationError, type OpContext } from '../src/operations/types.js'
import type { LocaldbReadDeps } from '../src/platform/localdb/readSession.js'
import { locateDataDir } from '../src/platform/localdb/datadir.js'
import type { CurrentAccount } from '../src/platform/localdb/identity.js'
import { writeLocalState } from '../src/platform/localdb/matrix.js'
import { runLocaldbPy } from '../src/platform/localdb/driver.js'
import { captureSnapshot } from '../src/platform/localdb/snapshot.js'
import type { RunPowerShellDriverFn, PowerShellScriptOptions } from '../src/platform/powershell.js'

const root = fileURLToPath(new URL('../../', import.meta.url))
const python = join(root, '..', '..', 'venv', 'Scripts', 'python.exe')
const helper = join(root, 'tests', 'py', 'read_session_fixture.py')
const SELF = '9007199254740997'
const VERSION = '5.0.13.8023'
const ctx = (): OpContext => ({ signal: new AbortController().signal, progress: () => {} })
const crypto = { protect: async (s: string) => Buffer.from(s).toString('base64'),
  unprotect: async (s: string) => Buffer.from(s, 'base64').toString('utf8') }

async function fixture() {
  const base = mkdtempSync(join(tmpdir(), 'wecom-media-send-'))
  execFileSync(python, [helper, base, 'unread-setup'], { windowsHide: true })
  const data = await locateDataDir({ cefLogDir: null, candidateRoots: [],
    activeAccount: { pid: 4242, message_db: join(base, SELF, 'Data', 'message.db') } })
  const current: CurrentAccount = { account: SELF, windowPid: 4242, windowVersion: VERSION, dataDir: data }
  const stateDir = join(base, 'state')
  writeLocalState({ mode: 'db', version: VERSION, checked_at: 'fixture-epoch' }, stateDir)
  const deps: LocaldbReadDeps = {
    probeAccountFn: async () => current,
    detectInstallFn: async opts => ({ installed: true, pid: opts?.processPid ?? 4242,
      exe_path: 'C:\\synthetic\\WXWork.exe', install_dir: 'C:\\synthetic', version: VERSION,
      version_source: 'process', process_started_at: null, upgrade_signals: [] }),
    loadMatrixFn: () => ({ entries: { [VERSION]: { status: 'validated', algorithm: 'wxaes128cbc-nonlegacy',
      page_size: 4096, db_magic: readFileSync(data.db_paths!.message!).subarray(0, 8).toString('hex') } } }),
    loadKeyFn: async () => ({ keyHex: '000102030405060708090a0b0c0d0e0f', savedAt: 'fixture' }),
    stateDir, keyDir: stateDir, workBaseDir: join(base, 'work'), logFn: () => true,
    now: () => 1700000014000, snapshotRetryMs: 1,
  }
  const image = join(base, 'tiny.png')
  const file = join(base, 'a')
  writeFileSync(image, Buffer.from('synthetic image'))
  writeFileSync(file, Buffer.from('synthetic file'))
  return { base, deps, current, image, file, artifacts: join(base, 'artifacts'), close: () => rmSync(base, { recursive: true, force: true }) }
}

function mediaRow(kind: 'image' | 'file', name = 'a', id = 13) {
  return { message_id: id, conversation_id: `S:${SELF}_PEER`, sender_id: SELF,
    content_type: kind === 'image' ? 101 : 102, send_time: 1700000014,
    trusted: false, attachment: kind === 'image' ? { kind: 'image', status: 'not_cached' } : { kind: 'file', name, status: 'not_cached' } }
}

function withRows(deps: LocaldbReadDeps, rows: Record<string, unknown>[] | 'error', onRead?: () => void): LocaldbReadDeps {
  return { ...deps, runPyFn: async (params, opts) => {
    if (params[params.indexOf('--task') + 1] !== 'send-messages') return runLocaldbPy(params, opts)
    onRead?.()
    if (rows === 'error') return { ok: true, raw_last_line: '', data: { ok: false, error: 'SCHEMA_UNSUPPORTED' } }
    const conv = params[params.indexOf('--conv') + 1]
    return { ok: true, raw_last_line: '', data: { ok: true, conversation_id: conv,
      messages: rows.map(row => ({ ...row, conversation_id: conv })) } }
  } }
}

async function execute(kind: 'image' | 'file', rows: Record<string, unknown>[] | 'error',
  options: { driverError?: Error; switchAccount?: boolean; abortDuringPoll?: boolean; firstSnapshotRace?: boolean } = {}) {
  const f = await fixture()
  let probes = 0
  const controller = new AbortController()
  let reads = 0
  let capturesAfterEnter = 0
  const calls: PowerShellScriptOptions[] = []
  const local = withRows({ ...f.deps, probeAccountFn: async () => {
    probes++
    return options.switchAccount && probes >= 2 ? { ...f.current, account: 'other' } : f.current
  }, ...(options.firstSnapshotRace ? { captureFn: async (db, wal, dir) => {
    if (calls.length > 0 && ++capturesAfterEnter <= 3) {
      return { ok: false, reason: 'wal-shrunk', detail: 'synthetic checkpoint', concurrentChange: true } as const
    }
    return captureSnapshot(db, wal, dir)
  } } : {}) }, rows, options.abortDuringPoll ? () => {
    if (++reads === 1) setTimeout(() => controller.abort(), 50)
  } : undefined)
  const driver = (async (opts: PowerShellScriptOptions) => {
    calls.push(opts)
    if (options.driverError) throw options.driverError
    return { sent: true, verified: false, title: 'Peer', input_point: { x: 760, y: 1245, source: 'cache' } }
  }) as RunPowerShellDriverFn
  const common = { localdb: local, runDriverFn: driver, artifactDirFn: () => f.artifacts,
    verifyRefFn: () => ({ name: 'Peer', type: 'contact' as const, subtitle: '', account: SELF }),
    receiptCrypto: crypto, localdbVerifyPoll: { attempts: options.abortDuringPoll || options.firstSnapshotRace ? 2 : 1,
      delayMs: options.abortDuringPoll ? 1000 : 0 } }
  const op = kind === 'image' ? createWecomSendImageOperation(common) : createWecomSendFileOperation(common)
  const result = await op.execute({ target_ref: 'synthetic-ref', [kind === 'image' ? 'image_path' : 'file_path']:
    kind === 'image' ? f.image : f.file }, { signal: controller.signal, progress: () => {} })
  return { f, calls, result, local }
}

test('图片唯一 101 出站记录才确认客户端记录，不声称原图片字节一致', async () => {
  const x = await execute('image', [mediaRow('image')])
  try {
    assert.equal(x.result.success, true, JSON.stringify(x.result))
    assert.equal(x.result.data.verification, 'local-record')
    assert.match(x.result.message, /不证明与原图片字节一致/)
    assert.equal(x.calls.length, 1)
    assert.match(x.calls[0]!.script, /send-image\.ps1$/)
    assert.ok(x.calls[0]!.args!.includes('-SelfName'))
    assert.ok(!x.calls[0]!.args!.includes('-SessionDigest'), 'media requires the window title too')
    assert.equal(x.calls[0]!.args![x.calls[0]!.args!.indexOf('-SessionPid') + 1], '4242')
    assert.ok(!x.calls[0]!.args!.includes('-ImageHash'))
    const status = createWecomSendStatusOperation({ artifactDirFn: () => x.f.artifacts, localdb: x.local, receiptCrypto: crypto })
    const checked = await status.execute({ receipt_id: x.result.data.receipt_id as string }, ctx())
    assert.equal(checked.data.send_status, 'confirmed')
    assert.match(checked.message, /不证明与原图片字节一致/)
    assert.equal(x.calls.length, 1)
  } finally { x.f.close() }
})

test('文件名全等的唯一 102 出站记录确认；短文件名不再因 OCR 限制拒发', async () => {
  const x = await execute('file', [mediaRow('file')])
  try {
    assert.equal(x.result.success, true, JSON.stringify(x.result))
    assert.ok(!x.calls[0]!.args!.includes('-SessionDigest'), 'media requires the window title too')
    assert.equal(x.calls[0]!.args![x.calls[0]!.args!.indexOf('-SessionPid') + 1], '4242')
    const status = createWecomSendStatusOperation({ artifactDirFn: () => x.f.artifacts, localdb: x.local, receiptCrypto: crypto })
    assert.equal((await status.execute({ receipt_id: x.result.data.receipt_id as string }, ctx())).data.send_status, 'confirmed')
    assert.equal(x.calls.length, 1)
  }
  finally { x.f.close() }
})

for (const [kind, rows] of [
  ['image', []], ['image', [mediaRow('image'), mediaRow('image', 'a', 14)]],
  ['file', [mediaRow('file', 'wrong')]], ['file', [mediaRow('file'), mediaRow('file', 'a', 14)]],
  ['image', 'error'],
] as const) {
  test(`${kind} 无唯一合格记录保持 unknown 且 send-status 只读`, async () => {
    const x = await execute(kind, rows as Record<string, unknown>[] | 'error')
    try {
      assert.equal(x.result.code, 'EXECUTION_UNKNOWN')
      assert.equal(x.result.effect, 'unknown')
      assert.equal(x.calls.length, 1)
      assert.equal(typeof x.result.data.receipt_id, 'string')
      const status = createWecomSendStatusOperation({ artifactDirFn: () => x.f.artifacts, localdb: x.local, receiptCrypto: crypto })
      const checked = await status.execute({ receipt_id: x.result.data.receipt_id as string }, ctx())
      assert.equal(checked.data.send_status, 'unknown')
      assert.equal(x.calls.length, 1, 'read-only recovery cannot dispatch a second send')
    } finally { x.f.close() }
  })
}

test('首轮快照发生 WAL 竞争，媒体仅续查并在下一轮确认唯一同名文件', async () => {
  const x = await execute('file', [mediaRow('file')], { firstSnapshotRace: true })
  try {
    assert.equal(x.calls.length, 1, 'verification must not re-dispatch the send driver')
    assert.equal(x.result.code, 'OK')
    assert.equal(x.result.data.verification, 'local-record')
  } finally { x.f.close() }
})

test('Enter 阶段超时留下 unknown receipt，不自动重发', async () => {
  const x = await execute('image', [], { driverError: new CodedOperationError('RESULT_TIMEOUT', 'synthetic timeout') })
  try {
    assert.equal(x.result.code, 'EXECUTION_UNKNOWN')
    assert.equal(x.result.effect, 'unknown')
    assert.equal(typeof x.result.data.receipt_id, 'string')
    assert.equal(x.calls.length, 1)
  } finally { x.f.close() }
})

test('Enter 已投递后第二轮等待期间取消仍是 unknown 且保留 receipt，只读恢复不重发', async () => {
  const x = await execute('image', [], { abortDuringPoll: true })
  try {
    assert.equal(x.result.code, 'EXECUTION_UNKNOWN')
    assert.equal(x.result.effect, 'unknown')
    assert.equal(typeof x.result.data.receipt_id, 'string')
    assert.equal(x.calls.length, 1)
    const status = createWecomSendStatusOperation({ artifactDirFn: () => x.f.artifacts, localdb: x.local, receiptCrypto: crypto })
    assert.equal((await status.execute({ receipt_id: x.result.data.receipt_id as string }, ctx())).data.send_status, 'unknown')
    assert.equal(x.calls.length, 1)
  } finally { x.f.close() }
})

test('账号在发送驱动前切换，零 UI 派发且不保留可确认凭据', async () => {
  const x = await execute('file', [], { switchAccount: true })
  try { assert.equal(x.result.code, 'TARGET_REF_STALE'); assert.equal(x.result.effect, 'none'); assert.equal(x.calls.length, 0) }
  finally { x.f.close() }
})

test('图片类型与大小约束在任何 UI 前拒绝', async () => {
  const f = await fixture()
  try {
    const op = createWecomSendImageOperation({ artifactDirFn: () => f.artifacts,
      runDriverFn: async () => { throw new Error('UI must not run') } })
    const r = await op.execute({ target_ref: 'x', image_path: join(f.base, 'wrong.txt') }, ctx())
    assert.equal(r.code, 'INVALID_ARGUMENT')
  } finally { f.close() }
})
