/**
 * P2 任务 3.4 message_send 本地库发送核验编排（合成链：真实三库 + 独立加密 + Python 驱动，
 * runDriverFn 注入发送驱动 mock——绝不触达真实企微窗口）。
 *
 * 覆盖：db 核验命中（local-record + 匹配 message_id；基线-发送-匹配时序由「发送 mock 落库
 * 后仍命中」证明——基线若晚于发送则 after-id 查不到新记录）/ 未命中与快照失败保持
 * EXECUTION_UNKNOWN（effect=unknown，不调用 OCR 补验或重入发送）/ localdb 不可用时发送前拒绝 / 取消（发送后）→ CANCELLED partial。
 * 第八轮评审修复：跨账号 target_ref 发送前拒绝（TARGET_REF_STALE / 驱动零调用，校验在本地
 * 库兜底 try 之外；含真实签发+真实验签、仅 payload.account 为他账号的整链形态）/ 账号匹配
 * ref 正常发送 / probe 身份失败按自身错误码透传不静默 / 标题核对先于清草稿。
 */
import test from 'node:test'
import { createHash } from 'node:crypto'
import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { channel } from 'node:diagnostics_channel'
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createWecomMessageSendOperation } from '../src/operations/messageSend.js'
import { CancelledError, CodedOperationError, type OpContext } from '../src/operations/types.js'
import type { PowerShellScriptOptions, RunPowerShellDriverFn } from '../src/platform/powershell.js'
import type { LocaldbReadDeps } from '../src/platform/localdb/readSession.js'
import { locateDataDir } from '../src/platform/localdb/datadir.js'
import type { CurrentAccount } from '../src/platform/localdb/identity.js'
import { writeLocalState } from '../src/platform/localdb/matrix.js'
import { captureSnapshot, WAL_HEADER_BYTES } from '../src/platform/localdb/snapshot.js'
import { fileIdentity } from '../src/platform/localdb/access.js'
import { createTargetRef, verifyTargetRef } from '../src/platform/targetRef.js'
import { createWecomSendStatusOperation } from '../src/operations/sendStatus.js'
import { loadSendReceipt } from '../src/platform/sendReceipt.js'
import { saveKey } from '../src/platform/localdb/keystore.js'
import { runLocaldbPy } from '../src/platform/localdb/driver.js'
import { sessionLocator } from '../src/platform/localdb/sessions.js'

const root = fileURLToPath(new URL('../../', import.meta.url))
const python = join(root, '..', '..', 'venv', 'Scripts', 'python.exe')
const helper = join(root, 'tests', 'py', 'read_session_fixture.py')
const SELF = '9007199254740997'
const PEER = '9007199254740999'
const KEY = '000102030405060708090a0b0c0d0e0f'
const VERSION = '5.0.11.6029'
const windows = { skip: process.platform !== 'win32' }

const SKIP_OK = {
  navigate_required: false,
  title: 'Peer',
  sent_verification: { method: 'skipped', result: 'unverified' },
  input_point: { x: 640, y: 648, source: 'jev' },
  timing_ms: { total: 5000 },
  screenshot_paths: ['a.png'],
}

interface Fixture {
  base: string
  current: CurrentAccount
  deps: LocaldbReadDeps
  stateDir: string
  artifactRoot: string
  /** 模拟发送后消息落库（unread-setup 基础上 append 2 条到 S:SELF_PEER：id13=peer、id14=self） */
  appendTwo(): void
  close(): void
}

async function fixture(setup = 'unread-setup', version = VERSION): Promise<Fixture> {
  const base = mkdtempSync(join(tmpdir(), 'wecom-p2-sendverify-'))
  execFileSync(python, [helper, base, setup], { windowsHide: true })
  const data = await locateDataDir({ cefLogDir: null, candidateRoots: [],
    activeAccount: { pid: 4242, message_db: join(base, SELF, 'Data', 'message.db') } })
  const current: CurrentAccount = { account: SELF, windowPid: 4242, dataDir: data }
  const stateDir = join(base, 'state')
  writeLocalState({ mode: 'db', version, checked_at: 'fixture-epoch' }, stateDir)
  const deps: LocaldbReadDeps = {
    probeAccountFn: async () => current,
    detectInstallFn: async opts => ({ installed: true, pid: opts?.processPid ?? 4242,
      exe_path: 'C:\\synthetic\\WXWork.exe', install_dir: 'C:\\synthetic', version,
      version_source: 'process', process_started_at: null, upgrade_signals: [] }),
    loadMatrixFn: () => ({ entries: { [version]: { status: 'validated', algorithm: 'wxaes128cbc-nonlegacy',
      page_size: 4096, db_magic: readFileSync(data.db_paths!.message!).subarray(0, 8).toString('hex') } } }),
    loadKeyFn: async () => ({ keyHex: KEY, savedAt: 'fixture' }),
    stateDir, keyDir: stateDir, workBaseDir: join(base, 'work'), logFn: () => true,
    now: () => 1700000014000, snapshotRetryMs: 1,
  }
  return { base, current, deps, stateDir, artifactRoot: join(base, 'artifacts'),
    appendTwo: () => execFileSync(python, [helper, base, 'append', '2'], { windowsHide: true }),
    close() { rmSync(base, { recursive: true, force: true }) } }
}

interface DriverMock {
  calls: PowerShellScriptOptions[]
  /** message-send.ps1 各次调用的响应队列（Error 原样抛出） */
  stages: Array<Record<string, unknown> | Error>
  /** 发送阶段回调（模拟「Enter 后消息落库」等副作用） */
  onSend?: (call: PowerShellScriptOptions) => void
}

function makeRunDriver(mock: DriverMock): RunPowerShellDriverFn {
  return (async (opts: PowerShellScriptOptions) => {
    mock.calls.push(opts)
    const base = opts.script.replace(/^.*[\\/]/, '')
    if (base === 'message-send.ps1') {
      mock.onSend?.(opts)
      const stage = mock.stages.shift()
      if (stage === undefined) throw new Error('message-send.ps1 出现未预期的额外调用')
      if (stage instanceof Error) throw stage
      return stage
    }
    throw new Error(`未预期的驱动脚本：${base}`)
  }) as RunPowerShellDriverFn
}

function silentCtx(signal = new AbortController().signal): OpContext {
  return { signal, progress: () => {} }
}

const driverArgs = (call: PowerShellScriptOptions): string[] => call.args ?? []

for (const [setup, plainAllowed] of [
  ['external-unique-setup', true], ['external-internal-setup', false], ['external-group-setup', false],
  ['external-unknown-platform-setup', false],
] as const) {
  test('标记微信的发送仅在全库无同名且已证实微信平台时许可纯标题：' + setup, windows, async () => {
    const f = await fixture(setup)
    try {
      const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }], onSend: () => f.appendTwo() }
      const crypto = { protect: async (s: string) => Buffer.from(s).toString('base64'),
        unprotect: async (s: string) => Buffer.from(s, 'base64').toString('utf8') }
      const accountContext = { keyDir: f.stateDir, account: SELF }
      const op = createWecomMessageSendOperation({
        runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, accountContext),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot, localdb: f.deps, receiptCrypto: crypto,
        localdbVerifyPoll: { attempts: 1, delayMs: 0 },
      })
      const r = await op.execute({ target_name: 'Peer@微信', text: 'synthetic-14' }, silentCtx())
      assert.equal(r.code, 'OK', JSON.stringify(r))
      assert.equal(mock.calls.length, 1)
      const args = driverArgs(mock.calls[0]!)
      assert.equal(args[args.indexOf('-TargetName') + 1], 'Peer@微信')
      assert.equal(args.includes('-AllowPlainWechatTitle'), plainAllowed)
      assert.equal(args.includes('-StableGroup'), false, 'contacts keep exact title rules')
      assert.equal(args.includes('-CurrentChatState'), false, 'special WeChat targets keep normal navigation')
      const receipt = await loadSendReceipt(f.artifactRoot, r.data.receipt_id as string, crypto)
      assert.ok(receipt)
      assert.equal('allowPlainWechatTitle' in receipt, false, '驱动许可不写入持久化恢复凭据')
    } finally { f.close() }
  })
}

test('db 核验命中：发送 → 本地记录匹配 → applied + verification=local-record + 匹配 message_id', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    // 发送动作落库（时序证明：基线必须在发送前记录——基线若含 id13/14，after-id 查询将
    // 查不到新记录，核验只能保持 unknown；命中 local-record 即证明基线先于发送）
    mock.onSend = () => f.appendTwo()
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'synthetic-14' }, silentCtx())
    assert.equal(r.success, true)
    assert.equal(r.code, 'OK')
    assert.equal(r.effect, 'applied')
    assert.equal(r.data.verification, 'local-record')
    const detail = r.data.verification_detail as {method: string;message_id: number;source_generation: string}
    assert.equal(detail.method, 'local-record')
    assert.equal(detail.message_id, 14)
    assert.match(detail.source_generation, /^[a-f0-9]{64}$/)
    assert.equal(r.data.verification_local_note, undefined)
    assert.match(r.message, /不代表对方已收到/)
    // 发送驱动只调用一次；无旧 OCR 核验开关。
    assert.equal(mock.calls.length, 1)
    const args = driverArgs(mock.calls[0]!)
    assert.ok(!args.includes('-SkipVerify'))
    assert.ok(!args.includes('-VerifyOnly'))
  } finally { f.close() }
})

test('按名称发送先由本地库唯一解析，驱动只调用一次且收到本人名', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    mock.onSend = () => f.appendTwo()
    let resolves = 0
    f.deps.runPyFn = async (args, opts) => {
      if (args[args.indexOf('--task') + 1] === 'resolve') resolves++
      return runLocaldbPy(args, opts)
    }
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      verifyRefFn: () => ({ name: 'Peer', type: 'contact', subtitle: '' }),
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_name: 'Peer', text: 'synthetic-14' }, silentCtx())
    assert.equal(r.success, true)
    assert.equal(r.data.verification, 'local-record')
    assert.equal(mock.calls.length, 1, '文本发送不得调用 OCR search/select 驱动')
    const args = driverArgs(mock.calls[0]!)
    assert.equal(args[args.indexOf('-SelfName') + 1], 'Self')
    assert.ok(!args.includes('-SkipVerify'))
    assert.ok(!args.includes('-AllowPlainWechatTitle'))
    assert.equal(args[args.indexOf('-SessionDigest') + 1], createHash('sha256').update('S:' + SELF + '_' + PEER).digest('hex'),
      'a name resolved on another admitted version still has an ID to verify')
    assert.equal(resolves, 2, '未标记目标沿用原来的名称解析与基线，不增加查库')
  } finally { f.close() }
})

for (const [conversationId, isSelf] of [[`S:${SELF}_${SELF}`, true], [`S:${SELF}_${PEER}`, false]] as const) {
  test('稳定会话标识决定自会话标题复制方式：' + (isSelf ? '本人' : '同名联系人'), windows, async () => {
    const f = await fixture()
    try {
      if (!isSelf) {
        f.deps.runPyFn = async (args, opts) => {
          const result = await runLocaldbPy(args, opts)
          if (args[0] === 'sessions' && result.data?.send_context) {
            result.data.send_context = { ...result.data.send_context, self_name: 'Peer' }
          }
          return result
        }
      }
      const target = { keyDir: f.stateDir, account: SELF }
      const mock: DriverMock = { calls: [], stages: [new CodedOperationError('UI_CHANGED', 'synthetic title failure', 'none')] }
      const op = createWecomMessageSendOperation({
        runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, target),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot,
        localdb: f.deps,
      })
      const r = await op.execute({ session: sessionLocator(SELF, conversationId), text: 'synthetic' }, silentCtx())
      assert.equal(r.code, 'UI_CHANGED', r.message)
      assert.equal(mock.calls.length, 1)
      const args = driverArgs(mock.calls[0]!)
      if (!isSelf) assert.equal(args[args.indexOf('-TargetName') + 1], args[args.indexOf('-SelfName') + 1])
      assert.equal(args.includes('-SelfConversation'), isSelf)
    } finally { f.close() }
  })
}

test('发送基线探测超时保留旧服务端已知未发错误码，且不调用发送驱动', windows, async () => {
  const f = await fixture()
  try {
    const detectInstall = f.deps.detectInstallFn!
    f.deps.detectInstallFn = async opts => ({
      ...await detectInstall(opts), pid: null, version: null, version_source: null, process_probe_timed_out: true,
    })
    const mock: DriverMock = { calls: [], stages: [] }
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'synthetic text' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.code, 'LOCALDB_UNAVAILABLE')
    assert.equal(r.data.reason, 'VERSION_PROBE_TIMEOUT')
    assert.equal(r.effect, 'none')
    assert.equal(r.retryable, true)
    assert.match(r.message, /运行版本探测超时（15 秒）.*重试/)
    assert.equal(mock.calls.length, 0)
  } finally { f.close() }
})

test('本地库正文不匹配：即使截图核验可能成功也保持 unknown', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    mock.onSend = () => f.appendTwo() // 库内正文包含预期短前缀，但不是完整的本次消息
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 2, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'synthetic' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.code, 'EXECUTION_UNKNOWN')
    assert.equal(r.effect, 'unknown')
    assert.equal(r.data.verification, undefined)
    assert.equal(typeof r.data.receipt_id, 'string')
    assert.equal(mock.calls.length, 1)
    assert.ok(!driverArgs(mock.calls[0]!).includes('-SkipVerify'))
    assert.ok(!mock.calls.some(call => driverArgs(call).includes('-VerifyOnly')), '数据库不匹配不得被 OCR 前缀覆盖')
    const status = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
      .execute({ receipt_id: r.data.receipt_id as string }, silentCtx())
    assert.equal(status.data.send_status, 'unknown', '凭据仍可只读对账，但相似前缀不能确认发送')
  } finally { f.close() }
})

const unreadableSnapshots: Record<string, typeof captureSnapshot> = {
  '复制失败': async () => ({ ok: false, reason: 'copy-failed', detail: 'synthetic-after-send' }),
  'WAL 在位但不可读': (db, _wal, dir) => captureSnapshot(db, `${db}-wal`, dir, {
    statSize: path => path === db ? statSync(db).size : WAL_HEADER_BYTES,
    readRange: () => null,
  }),
  '主库复读 stat 失败': (db, _wal, dir) => {
    let dbStats = 0
    return captureSnapshot(db, null, dir, { statSize: () => ++dbStats === 1 ? statSync(db).size : null })
  },
}

for (const [name, captureFailure] of Object.entries(unreadableSnapshots)) {
  test('本地库快照失败且无法证明并发变化：保持 unknown 供原凭据只读对账，' + name, windows, async () => {
    const f = await fixture()
    try {
      const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
      mock.onSend = () => f.appendTwo()
      let capturesAfterEnter = 0
      const localdb: LocaldbReadDeps = { ...f.deps, captureFn: async (db, wal, dir) => {
        if (mock.calls.length > 0 && ++capturesAfterEnter <= 3) return captureFailure(db, wal, dir)
        return captureSnapshot(db, wal, dir)
      } }
      const op = recoverySend(f, mock, { localdb, localdbVerifyPoll: { attempts: 2, delayMs: 1 } })
      const r = await op.execute({ target_ref: 'ref-peer', text: 'synthetic-14' }, silentCtx())
      assert.equal(r.success, false)
      assert.equal(r.code, 'EXECUTION_UNKNOWN')
      assert.equal(r.effect, 'unknown')
      assert.equal(typeof r.data.receipt_id, 'string')
      assert.equal(mock.calls.length, 1)
      assert.equal(capturesAfterEnter, 3, '读取失败只耗尽本轮的捕获尝试')
    } finally { f.close() }
  })
}

for (const scenario of [
  // Three raced attempts, then a fresh message + user pair without a session snapshot.
  { name: '后续确认', writesRecord: true, raceCaptures: 3, expectedCaptures: 5 },
  { name: '未命中', writesRecord: false, raceCaptures: 3, expectedCaptures: 5, error: /未找到唯一匹配/ },
  { name: '竞争持续', writesRecord: true, raceCaptures: Infinity, expectedCaptures: 6, error: /SNAPSHOT_UNSTABLE/ },
  { name: '换源库', writesRecord: true, raceCaptures: 3, expectedCaptures: 3, error: /LOCALDB_UNAVAILABLE/, replaceSource: true },
]) {
  test('首轮快照发生 WAL 竞争，文本回查且不重发：' + scenario.name, windows, async () => {
    const f = await fixture()
    try {
      const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
      if (scenario.writesRecord) mock.onSend = () => f.appendTwo()
      let capturesAfterEnter = 0
      const localdb: LocaldbReadDeps = { ...f.deps, captureFn: async (db, wal, dir) => {
        if (mock.calls.length > 0 && ++capturesAfterEnter <= scenario.raceCaptures) {
          return { ok: false, reason: 'wal-header-changed', detail: 'synthetic checkpoint', concurrentChange: true }
        }
        return captureSnapshot(db, wal, dir)
      } }
      if (scenario.replaceSource) {
        localdb.fileIdentityFn = path => fileIdentity(path) + (mock.calls.length > 0 ? ':replacement' : '')
      }
      const operation = recoverySend(f, mock, { localdb, localdbVerifyPoll: { attempts: 2, delayMs: 0 } })
      const result = await operation.execute({ target_ref: 'ref', text: 'synthetic-14' }, silentCtx())
      assert.equal(mock.calls.length, 1)
      assert.equal(capturesAfterEnter, scenario.expectedCaptures)
      if (!scenario.error) {
        assert.equal(result.code, 'OK')
        assert.equal((result.data.verification_detail as { message_id: number }).message_id, 14)
      } else {
        assert.equal(result.code, 'EXECUTION_UNKNOWN')
        assert.equal(result.effect, 'unknown')
        assert.match(result.message, scenario.error)
      }
    } finally { f.close() }
  })
}

test('数据库未命中 → EXECUTION_UNKNOWN，不重入发送或补验驱动', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    mock.onSend = () => f.appendTwo()
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: '完全不同的文本' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.code, 'EXECUTION_UNKNOWN')
    assert.equal(r.effect, 'unknown')
    assert.equal(r.data.verification, undefined, 'EXECUTION_UNKNOWN 时 verification 缺省（三值语义）')
    assert.equal(mock.calls.length, 1, '仅发送 1 次，绝不重入发送或 OCR 补验')
    assert.ok(!driverArgs(mock.calls[0]!).includes('-SkipVerify'))
  } finally { f.close() }
})

test('本地库准入失败时发送前拒绝，不调用 UI 驱动或 OCR 回退', async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [] }
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: { ...f.deps, loadKeyFn: async () => { throw new CodedOperationError('KEY_SCAN_FAILED', '测试密钥不可用') } },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'hello' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.effect, 'none')
    assert.equal(mock.calls.length, 0)
  } finally { f.close() }
})

test('发送后取消：CANCELLED + effect=partial（completed=1），不重入核验与发送', windows, async () => {
  const f = await fixture()
  try {
    const ac = new AbortController()
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    mock.onSend = () => {
      f.appendTwo()
      ac.abort() // 发送动作完成后、本地库核验前取消
    }
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 3, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'synthetic-14' }, silentCtx(ac.signal))
    assert.equal(r.success, false)
    assert.equal(r.code, 'CANCELLED')
    assert.equal(r.effect, 'partial', '发送已完成（completed=1），取消按 partial 归并')
    assert.equal(mock.calls.length, 1, '取消后不重入核验（无 -VerifyOnly）与发送')
  } finally { f.close() }
})

test('取消发生在基线阶段（未发送）→ CANCELLED effect=none，未触达发送驱动', windows, async () => {
  const f = await fixture()
  try {
    const ac = new AbortController()
    const mock: DriverMock = { calls: [], stages: [] }
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: { ...f.deps, probeAccountFn: async () => {
        ac.abort()
        throw new CancelledError()
      } },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'hello' }, silentCtx(ac.signal))
    assert.equal(r.code, 'CANCELLED')
    assert.equal(r.effect, 'none', '未发送任何消息')
    assert.equal(mock.calls.length, 0)
  } finally { f.close() }
})

test('跨账号 target_ref：发送/降级之前拒绝（TARGET_REF_STALE / effect=none），发送驱动零调用', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [] } // 任何驱动调用都视为失败信号
    let probeCalls = 0
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '', account: 'someone-else' }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      // 落盘状态为 db（fixture）：若校验被 planLocaldb 的兜底 catch 吞掉，流程会回退老路径
      // 并调用发送驱动——零调用断言同时钉死「校验在本地库 try 之外」的落点
      localdb: {
        ...f.deps,
        probeAccountFn: async () => {
          probeCalls++
          return f.current
        },
      },
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'hello' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.code, 'TARGET_REF_STALE', '跨账号签发的有效 ref 不得 OK/applied')
    assert.equal(r.effect, 'none', '未发送任何消息')
    assert.equal(r.data.completed, undefined)
    assert.equal(mock.calls.length, 0, '发送驱动零调用（不被本地库核验失败兜底转旧发送路径）')
    assert.equal(probeCalls, 1, '校验用当前账号直接证据')
  } finally { f.close() }
})

test('跨账号真实签名 ref（真实签发+验签，仅 payload.account 为他账号）：发送/降级之前拒绝，发送驱动零调用', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [] } // 任何驱动调用都视为失败信号
    // ref 用真实本机密钥签发（签名有效、未过期、可正常 verify），仅 payload.account 是另一账号：
    // 钉死「真实验签链路把 account 交给发送侧账号核对」，而非仅 mock verifyRefFn 的操作内逻辑
    const ref = createTargetRef('Peer', 'contact', '', { keyDir: f.stateDir, account: 'the-other-account' })
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: (r) => verifyTargetRef(r, { keyDir: f.stateDir }),
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: ref, text: 'hello' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.code, 'TARGET_REF_STALE', '有效签名的跨账号 ref 不得 OK/applied，必须在任何发送/降级前拒绝')
    assert.equal(r.effect, 'none', '未发送任何消息')
    assert.equal(r.data.completed, undefined)
    assert.equal(mock.calls.length, 0, '发送驱动零调用（含旧 OCR search/select 导航）')
  } finally { f.close() }
})

test('probe 身份失败透传不静默：NOT_LOGGED_IN 原样抛出、不跳过账号核对、不发送', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [] }
    // 真实签名、账号匹配的 ref：账号核对触发 probe；probe 抛 NOT_LOGGED_IN 必须原样透传
    // （这段核对在 planLocaldb 兜底 catch 之外，不得静默跳过核对转发送）
    const ref = createTargetRef('Peer', 'contact', '', { keyDir: f.stateDir, account: SELF })
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: (r) => verifyTargetRef(r, { keyDir: f.stateDir }),
      artifactDirFn: () => f.artifactRoot,
      localdb: { ...f.deps, probeAccountFn: async () => { throw new CodedOperationError('NOT_LOGGED_IN', '企微未登录') } },
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: ref, text: 'hello' }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.code, 'NOT_LOGGED_IN', 'probe 失败按其自身错误码透传（不静默跳过账号核对转发送）')
    assert.equal(mock.calls.length, 0, '核对未完成绝不进入发送')
  } finally { f.close() }
})

test('账号匹配 target_ref：核对通过正常发送（local-record 命中，行为不变）', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    mock.onSend = () => f.appendTwo()
    const op = createWecomMessageSendOperation({
      runDriverFn: makeRunDriver(mock),
      verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '', account: SELF }),
      createRefFn: (name, type, subtitle) => `ref:${name}:${type}:${subtitle}`,
      artifactDirFn: () => f.artifactRoot,
      localdb: f.deps,
      localdbVerifyPoll: { attempts: 1, delayMs: 1 },
    })
    const r = await op.execute({ target_ref: 'ref-peer', text: 'synthetic-14' }, silentCtx())
    assert.equal(r.success, true)
    assert.equal(r.effect, 'applied')
    assert.equal(r.data.verification, 'local-record')
    assert.equal(mock.calls.length, 1)
  } finally { f.close() }
})

test('文本发送先核对目标并清稿，回读正文后才能 Enter，终态不走 OCR', () => {
  const src = readFileSync(fileURLToPath(new URL('../../drivers/ps1/message-send.ps1', import.meta.url)), 'utf8')
  const titleCheck = src.indexOf('Test-WeComSendTitleMatch -Title $title')
  const empty = src.indexOf('Clear-WeComComposerDraft $main $currentPoint $editor')
  const text = src.indexOf('Send-WeComComposerText $main $currentPoint $editor')
  const mention = src.indexOf('Set-WeComMentionComposer $main $currentPoint $editor')
  const confirm = src.indexOf('Confirm-WeComComposerText @composerProof -Attempt 1', text)
  const enter = src.indexOf('Send-WeComEnter -Hwnd $mainHwnd -PassThru', confirm)
  assert.ok(titleCheck > -1 && empty > titleCheck && mention > empty && text > empty)
  assert.equal(src.includes('Send-WeComTextComposerKey $main $currentPoint $editor 0x2E'), false)
  assert.ok(confirm > text && enter > confirm && enter > mention)
  assert.equal(src.includes('Invoke-WeComChatOcr'), false)
  assert.equal(src.includes('Invoke-WeComJev'), false)
})

function recoverySend(f: Fixture, mock: DriverMock, overrides: Parameters<typeof createWecomMessageSendOperation>[0] = {}) {
  return createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
    verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
    artifactDirFn: () => f.artifactRoot, localdb: f.deps,
    localdbVerifyPoll: { attempts: 1, delayMs: 0 }, ...overrides })
}

async function unknownReceipt(f: Fixture): Promise<string> {
  const mock: DriverMock = { calls: [], stages: [new CodedOperationError('RESULT_TIMEOUT', 'synthetic timeout')] }
  const result = await recoverySend(f, mock).execute({ target_ref: 'ref', text: 'synthetic-14' }, silentCtx())
  assert.equal(result.effect, 'unknown')
  assert.equal(mock.calls.length, 1)
  assert.equal(typeof result.data.receipt_id, 'string')
  return result.data.receipt_id as string
}

test('繁忙会话超过50条仍可核验尾部，diagnostics明确分页且不含正文', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }], onSend: () => {
      execFileSync(python, [helper, f.base, 'append', '64'], { windowsHide: true })
    } }
    const r = await recoverySend(f, mock).execute({ target_ref: 'ref', text: 'synthetic-76' }, silentCtx())
    assert.equal(r.data.verification, 'local-record')
    const detail = r.data.verification_detail as {method: string;message_id: number;source_generation: string}
    assert.equal(detail.method, 'local-record')
    assert.equal(detail.message_id, 76)
    assert.match(detail.source_generation, /^[a-f0-9]{64}$/)
    assert.equal((r.data.localdb_verification as Array<{pages: number}>)[0]!.pages, 2)
    assert.ok(!JSON.stringify(r.data.localdb_verification).includes('synthetic-76'))
    assert.equal(mock.calls.length, 1)
  } finally { f.close() }
})

test('checkpoint加密失败在派发前终止，effect=none且驱动零调用', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [] }
    const r = await recoverySend(f, mock, { receiptCrypto: { protect: async () => { throw new Error('secret must not leak') } } })
      .execute({ target_ref: 'ref', text: 'synthetic-14' }, silentCtx())
    assert.equal(r.code, 'INTERNAL_ERROR')
    assert.equal(r.effect, 'none')
    assert.equal(mock.calls.length, 0)
    assert.ok(!JSON.stringify(r).includes('secret must not leak'))
  } finally { f.close() }
})

test('save自清失败unknown及receipt ID必须穿透两层派发前错误包装，驱动零调用', windows, async () => {
  const f = await fixture()
  try {
    const id = 'send-2026-10-26T00-00-00-000Z'
    const mock: DriverMock = { calls: [], stages: [] }
    const r = await recoverySend(f, mock, { receiptCrypto: { protect: async () => {
      throw new CodedOperationError('INTERNAL_ERROR', 'synthetic save cleanup failed', 'unknown',
        { receipt_id: id, receipt_invalidation_failed: true })
    } } }).execute({ target_ref: 'ref', text: 'synthetic-14' }, silentCtx())
    assert.equal(r.effect, 'unknown')
    assert.equal(r.data.receipt_id, id)
    assert.equal(r.data.receipt_invalidation_failed, true)
    assert.equal(mock.calls.length, 0)
  } finally { f.close() }
})

test('驱动超时返回恢复ID；迟到落库后只读对账收敛，重复查询零重发', windows, async () => {
  const f = await fixture()
  try {
    const id = await unknownReceipt(f)
    const status = createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
    let result = await status.execute({ receipt_id: id }, silentCtx())
    assert.equal(result.data.send_status, 'unknown')
    assert.equal(result.effect, 'none')
    f.appendTwo()
    for (let i = 0; i < 2; i++) {
      result = await status.execute({ receipt_id: id }, silentCtx())
      assert.equal(result.data.send_status, 'confirmed')
      assert.equal(result.effect, 'none')
    }
    const receipt = await loadSendReceipt(f.artifactRoot, id)
    assert.ok('text' in receipt)
    assert.equal(receipt.text, 'synthetic-14')
    const disk = readFileSync(join(f.artifactRoot, id, 'send-receipt.dpapi'), 'utf8')
    assert.ok(!disk.includes(receipt.text) && !disk.includes(SELF), '真实DPAPI密文不得包含正文或账号明文')
  } finally { f.close() }
})

test('换账号、换源库、原地基线重写均拒绝旧凭据，不误报confirmed', windows, async () => {
  for (const mode of ['account', 'replace', 'reuse'] as const) {
    const f = await fixture()
    try {
      const id = await unknownReceipt(f)
      f.appendTwo()
      if (mode !== 'account') execFileSync(python, [helper, f.base, mode, '0'], { windowsHide: true })
      const status = createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot,
        localdb: mode === 'account' ? { ...f.deps, probeAccountFn: async () => ({ ...f.current, account: 'other' }) } : f.deps })
      const r = await status.execute({ receipt_id: id }, silentCtx())
      assert.equal(r.success, false, mode)
      assert.equal(r.effect, 'none')
      assert.equal(r.data.send_status, 'unknown')
    } finally { f.close() }
  }
})

test('凭据丢失、损坏和路径穿越都不当作未发送', windows, async () => {
  const f = await fixture()
  try {
    const id = await unknownReceipt(f)
    const status = createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
    writeFileSync(join(f.artifactRoot, id, 'send-receipt.dpapi'), 'corrupt', 'utf8')
    const broken = await status.execute({ receipt_id: id }, silentCtx())
    assert.equal(broken.code, 'CONTENT_UNAVAILABLE')
    assert.equal(broken.data.send_status, 'unknown')
    rmSync(join(f.artifactRoot, id, 'send-receipt.dpapi'))
    assert.equal((await status.execute({ receipt_id: id }, silentCtx())).data.send_status, 'unknown')
    assert.equal((await status.execute({ receipt_id: '../outside' }, silentCtx())).code, 'INVALID_ARGUMENT')
  } finally { f.close() }
})

test('文本换行等价才能确认，发后回查和旧格式凭据只读对账均保留其他正文限制', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    const sentText = '第一行\r\n第二行\r第三行'
    let rowText = '第一行\n第二行\n第三行'
    let rowTrusted = true
    const localdb: LocaldbReadDeps = { ...f.deps, runPyFn: async (params, opts) => {
      if (params[params.indexOf('--task') + 1] !== 'send-messages') return runLocaldbPy(params, opts)
      const conv = params[params.indexOf('--conv') + 1]
      const after = Number(params[params.indexOf('--after-id') + 1])
      return { ok: true, raw_last_line: '', data: { ok: true, conversation_id: conv, messages: [{
        message_id: after + 1, conversation_id: conv, sender_id: SELF, content_type: 2,
        text: rowText, trusted: rowTrusted, send_time: 1700000014,
      }] } }
    } }
    const result = await recoverySend(f, mock, { localdb }).execute({ target_ref: 'ref', text: sentText }, silentCtx())
    assert.equal(result.code, 'OK', 'equivalent stored line endings must confirm the original send')
    const receiptId = result.data.receipt_id as string
    const receipt = await loadSendReceipt(f.artifactRoot, receiptId)
    assert.equal(receipt.version, 1)
    assert.ok('text' in receipt && receipt.text === sentText, 'keep the original receipt body and schema')
    const status = createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb })
    assert.equal((await status.execute({ receipt_id: receiptId }, silentCtx())).data.send_status, 'confirmed')
    rowText = '第一行\n第二行\n第三行 '
    assert.equal((await status.execute({ receipt_id: receiptId }, silentCtx())).data.send_status, 'unknown')
    rowText = '第一行\n第二行\n第三行'
    rowTrusted = false
    assert.equal((await status.execute({ receipt_id: receiptId }, silentCtx())).data.send_status, 'unknown')
    assert.equal(mock.calls.length, 1)
  } finally { f.close() }
})

test('同文歧义、时间窗外相同文本和扫描上限都保持unknown', windows, async () => {
  const f = await fixture()
  try {
    const id = await unknownReceipt(f)
    const receipt = await loadSendReceipt(f.artifactRoot, id)
    assert.ok('text' in receipt)
    for (const mode of ['ambiguous', 'outside', 'limit'] as const) {
      let pages = 0
      const localdb: LocaldbReadDeps = { ...f.deps, runPyFn: async (params, opts) => {
        if (params[params.indexOf('--task') + 1] !== 'send-messages') return runLocaldbPy(params, opts)
        pages++
        const after = Number(params[params.indexOf('--after-id') + 1])
        const messages = Array.from({ length: mode === 'limit' ? 50 : mode === 'ambiguous' ? 2 : 1 }, (_, i) => ({
          message_id: after + i + 1, conversation_id: receipt.conversationId, sender_id: SELF,
          content_type: 2, text: receipt.text, trusted: true, send_time: mode === 'outside' ? receipt.until + 1 : receipt.since + 1,
        }))
        return { ok: true, raw_last_line: '', data: { ok: true, conversation_id: receipt.conversationId, messages,
          next_cursor_id: messages.at(-1)!.message_id, next_anchor: 'a'.repeat(64) } }
      } }
      const r = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb })
        .execute({ receipt_id: id }, silentCtx())
      assert.equal(r.data.send_status, 'unknown', mode)
      assert.equal((r.data.reconciliation as {reason: string}).reason,
        mode === 'limit' ? 'scan_limit' : mode === 'ambiguous' ? 'ambiguous' : 'not_observed')
      assert.equal(pages, mode === 'limit' ? 20 : 1)
    }
  } finally { f.close() }
})

test('回执优先采用唯一精确命中，其次仅接受请求多一个末尾换行的唯一可信出站', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
    const exact = '第一行\n第二行\n'
    const missingNewline = '第一行\n第二行'
    type Row = { text: string; sender_id?: string; offset?: number; trusted?: boolean; content_type?: number }
    let rows: Row[] = [{ text: missingNewline }]
    const localdb: LocaldbReadDeps = { ...f.deps, runPyFn: async (params, opts) => {
      if (params[params.indexOf('--task') + 1] !== 'send-messages') return runLocaldbPy(params, opts)
      const conversation_id = params[params.indexOf('--conv') + 1]
      const after = Number(params[params.indexOf('--after-id') + 1])
      const messages = rows.map(({ offset = 0, ...row }, i) => ({
        message_id: 13 + i, conversation_id, sender_id: SELF, content_type: 2,
        trusted: true, send_time: 1700000014 + offset, ...row,
      })).filter(row => row.message_id > after).slice(0, 50)
      return { ok: true, raw_last_line: '', data: { ok: true, conversation_id, messages,
        next_cursor_id: messages.at(-1)?.message_id, next_anchor: 'a'.repeat(64) } }
    } }
    const result = await recoverySend(f, mock, { localdb }).execute({ target_ref: 'ref', text: exact }, silentCtx())
    assert.equal(result.code, 'OK', 'a dropped trailing newline confirms the original send without repeating it')
    const receiptId = result.data.receipt_id as string
    const status = createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb })
    const cases: Array<{ rows: Row[]; expected: string; messageId?: number }> = [
      { rows: [{ text: missingNewline }, ...Array<Row>(49).fill({ text: 'other' }), { text: exact }],
        expected: 'confirmed', messageId: 63 },
      { rows: [{ text: missingNewline }, { text: missingNewline }], expected: 'unknown' },
      { rows: [{ text: exact }, { text: exact }, { text: missingNewline }], expected: 'unknown' },
      { rows: [{ text: exact + '\n' }, { text: missingNewline + ' ' }, { text: '第一行 第二行' }], expected: 'unknown' },
      { rows: [{ text: missingNewline, sender_id: 'peer' }, { text: missingNewline, trusted: false },
        { text: missingNewline, offset: 600 }, { text: missingNewline, content_type: 13 }], expected: 'unknown' },
      { rows: [{ text: missingNewline }, { text: missingNewline, sender_id: 'peer' }], expected: 'confirmed', messageId: 13 },
    ]
    for (const item of cases) {
      rows = item.rows
      const check = await status.execute({ receipt_id: receiptId }, silentCtx())
      assert.equal(check.data.send_status, item.expected, JSON.stringify(rows))
      assert.equal((check.data.reconciliation as { message_id?: number }).message_id, item.messageId)
    }
    assert.equal(mock.calls.length, 1)
  } finally { f.close() }
})

test('可读卡片和系统事件即使同文且trusted也不能确认普通文本发送', windows, async () => {
  const f = await fixture()
  try {
    const id = await unknownReceipt(f)
    const receipt = await loadSendReceipt(f.artifactRoot, id)
    assert.ok('text' in receipt)
    for (const ct of [80, 1001, 2]) {
      const localdb: LocaldbReadDeps = { ...f.deps, runPyFn: async (params, opts) => {
        if (params[params.indexOf('--task') + 1] !== 'send-messages') return runLocaldbPy(params, opts)
        return { ok: true, raw_last_line: '', data: { ok: true, conversation_id: receipt.conversationId,
          messages: [{ message_id: receipt.baseline + 1, conversation_id: receipt.conversationId,
            sender_id: SELF, content_type: ct, text: receipt.text, trusted: true, send_time: receipt.since + 1 }] } }
      } }
      const r = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb })
        .execute({ receipt_id: id }, silentCtx())
      assert.equal(r.data.send_status, ct === 2 ? 'confirmed' : 'unknown', `content_type=${ct}`)
    }
  } finally { f.close() }
})

test('发送子进程落库后立即退出，父进程只靠已flush凭据恢复；无原结果且不重派发送', windows, async () => {
  const f = await fixture()
  try {
    const moduleUrl = new URL('../src/operations/messageSend.js', import.meta.url).href
    const script = `
      import { createWecomMessageSendOperation } from ${JSON.stringify(moduleUrl)};
      import { readFileSync, existsSync } from 'node:fs';
      import { execFileSync } from 'node:child_process';
      import { join } from 'node:path';
      const p = JSON.parse(readFileSync(0, 'utf8'));
      let receipt;
      const localdb = { probeAccountFn: async () => p.current,
        detectInstallFn: async () => ({ installed: true, pid: 4242, version: p.version,
          exe_path: 'C:/synthetic/WXWork.exe', install_dir: 'C:/synthetic', version_source: 'process',
          process_started_at: null, upgrade_signals: [] }),
        loadMatrixFn: () => ({ entries: { [p.version]: { status: 'validated', algorithm: 'wxaes128cbc-nonlegacy', page_size: 4096,
          db_magic: readFileSync(p.current.dataDir.db_paths.message).subarray(0,8).toString('hex') } } }),
        loadKeyFn: async () => ({ keyHex: p.key, savedAt: 'fixture' }),
        stateDir: p.stateDir, keyDir: p.stateDir, workBaseDir: join(p.base, 'child-work'), logFn: () => true,
        now: () => 1700000014000, snapshotRetryMs: 1 };
      await createWecomMessageSendOperation({ localdb, artifactDirFn: () => p.artifactRoot,
        verifyRefFn: () => ({ name: 'Peer', type: 'other', subtitle: '' }),
        runDriverFn: async options => {
          if (!receipt || !existsSync(join(p.artifactRoot, receipt, 'send-receipt.dpapi'))) process.exit(91);
          execFileSync(p.python, [p.helper, p.base, 'append', '2'], { windowsHide: true });
          process.exit(17);
        } }).execute({ target_ref: 'ref', text: 'synthetic-14' }, { signal: new AbortController().signal,
          progress: event => { if (event.stage === 'checkpoint') {
            receipt = event.message.match(/send-[0-9TZ-]+/)[0]; console.log(receipt);
          } } });
      process.exit(92);
    `
    const child = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
      input: JSON.stringify({ ...f, deps: undefined, python, helper, version: VERSION, key: KEY }), encoding: 'utf8', windowsHide: true,
    })
    assert.equal(child.status, 17, '必须已进入合成发送落库并硬退出，而非正常返回或基线失败')
    const id = child.stdout.trim()
    assert.ok(existsSync(join(f.artifactRoot, id, 'send-receipt.dpapi')))
    const r = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
      .execute({ receipt_id: id }, silentCtx())
    assert.equal(r.success, true)
    assert.equal(r.data.send_status, 'confirmed')
    assert.equal(r.effect, 'none')
  } finally { f.close() }
})

test('checkpoint处取消或进度回调失败：驱动零调用，原凭据失效，后到同文不能误确认', windows, async () => {
  for (const mode of ['abort', 'progress-error'] as const) {
    const f = await fixture()
    try {
      const controller = new AbortController()
      let id = ''
      const mock: DriverMock = { calls: [], stages: [] }
      const r = await recoverySend(f, mock).execute({ target_ref: 'ref', text: 'synthetic-14' }, {
        signal: controller.signal, progress: event => {
          if (event.stage === 'checkpoint') {
            id = event.message.match(/send-[0-9TZ-]+/)![0]
            if (mode === 'abort') controller.abort()
            else throw new Error('synthetic progress failure')
          }
        },
      })
      assert.equal(r.effect, 'none')
      assert.equal(r.code, mode === 'abort' ? 'CANCELLED' : 'INTERNAL_ERROR')
      assert.equal(mock.calls.length, 0)
      assert.ok(id)
      assert.equal(existsSync(join(f.artifactRoot, id, 'send-receipt.dpapi')), false)
      f.appendTwo()
      const later = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
        .execute({ receipt_id: id }, silentCtx())
      assert.equal(later.data.send_status, 'unknown')
    } finally { f.close() }
  }
})

test('navigate_required或明确发送前拒绝的阶段立刻失效，后续同文不使旧凭据确认', windows, async () => {
  const stages = [
    new CodedOperationError('UI_CHANGED', '无法确认企业微信输入框已收到完整正文（composer_clipboard_changed），未按 Enter'),
    { navigate_required: true },
    new CodedOperationError('UI_CHANGED', '无法确认企业微信输入框已收到完整正文（composer_text_mismatch），未按 Enter'),
  ]
  for (const stage of stages) {
    const f = await fixture()
    try {
      const mock: DriverMock = { calls: [], stages: [stage] }
      let id = ''
      const r = await recoverySend(f, mock).execute({ target_ref: 'ref', text: 'synthetic-14' }, {
        signal: new AbortController().signal,
        progress: event => { if (event.stage === 'checkpoint') id = event.message.match(/send-[0-9TZ-]+/)![0] },
      })
      assert.equal(r.success, false)
      assert.equal(r.effect, 'none')
      assert.equal(mock.calls.length, 1)
      assert.deepEqual(r.data.localdb_verification, [])
      assert.equal(Object.hasOwn(r.data, 'receipt_id'), false, '明确未发送时不能返回已经失效的发送凭据')
      assert.equal(Object.hasOwn(r.data, 'send_status'), false, '明确未发送时不能标为待对账')
      assert.ok(id)
      assert.equal(existsSync(join(f.artifactRoot, id, 'send-receipt.dpapi')), false)
      f.appendTwo()
      const later = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
        .execute({ receipt_id: id }, silentCtx())
      assert.equal(later.data.send_status, 'unknown')
    } finally { f.close() }
  }
})

test('已知none但凭据删除失败立即报unknown并停止，不继续搜索导航或第二次派发', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ navigate_required: true }], onSend: call => {
      const dir = call.args![call.args!.indexOf('-ArtifactDir') + 1]!
      const path = join(dir, 'send-receipt.dpapi')
      rmSync(path)
      mkdirSync(path) // Real unlink must fail for a directory; no mocked successful invalidation.
    } }
    const r = await recoverySend(f, mock).execute({ target_ref: 'ref', text: 'synthetic-14' }, silentCtx())
    assert.equal(r.code, 'INTERNAL_ERROR')
    assert.equal(r.effect, 'unknown')
    assert.equal(r.data.receipt_invalidation_failed, true)
    assert.equal(mock.calls.length, 1)
  } finally { f.close() }
})

test('只读核验期间原阶段已失效：返回confirmed前复核存在性，不使用内存中的旧凭据确认', windows, async () => {
  const f = await fixture()
  try {
    const id = await unknownReceipt(f)
    f.appendTwo()
    const localdb: LocaldbReadDeps = { ...f.deps, runPyFn: async (params, opts) => {
      const result = await runLocaldbPy(params, opts)
      if (params[params.indexOf('--task') + 1] === 'send-messages') rmSync(join(f.artifactRoot, id, 'send-receipt.dpapi'))
      return result
    } }
    const r = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb })
      .execute({ receipt_id: id }, silentCtx())
    assert.equal(r.success, false)
    assert.equal(r.data.send_status, 'unknown')
  } finally { f.close() }
})


for (const stage of ['append-mention', 'append-wrong-mention', 'append-plain-group'] as const) {
  test('mention intent is confirmed only by the same structured recipient: ' + stage, windows, async () => {
    const f = await fixture('unread-setup', '5.0.13.8035')
    try {
      const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }] }
      mock.onSend = () => execFileSync(python, [helper, f.base, stage], { windowsHide: true })
      const messageSnapshots: Array<'before Enter' | 'after Enter'> = []
      f.deps.captureFn = async (db, wal, dir) => {
        if (basename(db) === 'message.db') messageSnapshots.push(mock.calls.length ? 'after Enter' : 'before Enter')
        return captureSnapshot(db, wal, dir)
      }
      const op = createWecomMessageSendOperation({
        runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot,
        localdb: f.deps, mentionPythonFn: () => python,
        localdbVerifyPoll: { attempts: 1, delayMs: 0 },
      })
      const result = await op.execute({ session: sessionLocator(SELF, 'R:project'),
        mentions: [{ user_id: PEER }, { user_id: PEER }], text: 'mail person@example.invalid' }, silentCtx())
      const matched = stage === 'append-mention'
      assert.equal(result.code, matched ? 'OK' : 'EXECUTION_UNKNOWN', JSON.stringify(result))
      assert.equal(result.effect, matched ? 'applied' : 'unknown')
      assert.equal(mock.calls.length, 1, 'read-only verification never retries a write')
      assert.deepEqual(messageSnapshots, ['before Enter', 'after Enter'],
        'a stable locator shares its preparation snapshot and requires a fresh post-Enter snapshot')
      const args = driverArgs(mock.calls[0]!)
      assert.equal(args.includes('-CurrentChatState'), false, 'native mentions must navigate')
      assert.equal(args[args.indexOf('-SessionPid') + 1], '4242')
      assert.equal(args[args.indexOf('-SessionScope') + 1], createHash('sha256').update(SELF).digest('hex'))
      assert.equal(args[args.indexOf('-SessionDigest') + 1], createHash('sha256').update('R:project').digest('hex'))
      assert.equal(args.includes('R:project'), false, 'use the stable target without passing its raw ID')
      assert.deepEqual(JSON.parse(Buffer.from(args[args.indexOf('-MentionMembersBase64') + 1]!, 'base64').toString()),
        [{ user_id: PEER, name: 'Peer' }])
      const saved = await loadSendReceipt(f.artifactRoot, result.data.receipt_id as string)
      assert.ok('text' in saved)
      assert.deepEqual(saved.mentionIds, [PEER])
      const reconciled = await createWecomSendStatusOperation({ artifactDirFn: () => f.artifactRoot, localdb: f.deps })
        .execute({ receipt_id: result.data.receipt_id as string }, silentCtx())
      assert.equal(reconciled.data.send_status, matched ? 'confirmed' : 'unknown')
    } finally { f.close() }
  })
}

for (const changed of ['account', 'pid', 'directory', 'message.db', 'user.db', 'session.db'] as const) {
  test('stable session withholds Enter after its prepared identity or source changed: ' + changed, windows, async () => {
    const f = await fixture()
    try {
      const mock: DriverMock = { calls: [], stages: [] }
      let current = f.current
      f.deps.probeAccountFn = async () => current
      const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot, localdb: f.deps })
      let checkpoint = false
      const result = await op.execute({ session: sessionLocator(SELF, 'R:project'), text: 'synthetic', mentions: [] }, {
        ...silentCtx(), progress: ({ stage }) => {
          if (stage !== 'checkpoint') return
          checkpoint = true
          if (changed === 'account') current = { ...current, account: PEER }
          else if (changed === 'pid') current = { ...current, windowPid: 4243 }
          else if (changed === 'directory') current = { ...current, dataDir: { ...current.dataDir, dir: join(f.base, 'other') } }
          else {
            const path = join(f.base, SELF, 'Data', changed)
            renameSync(path, path + '.old')
            copyFileSync(path + '.old', path)
          }
        },
      })
      assert.equal(checkpoint, true, 'the original identity must have passed preparation')
      assert.equal(result.code, changed.endsWith('.db') ? 'SNAPSHOT_UNSTABLE' : 'IDENTITY_UNCONFIRMED')
      assert.equal(result.effect, 'none')
      assert.equal(result.data.receipt_id, undefined)
      assert.equal(result.data.send_status, undefined)
      assert.deepEqual(mock.calls, [], 'no UI effects can occur on a changed identity/source')
    } finally { f.close() }
  })
}

test('mention requests to a private chat or unobserved member never run the driver', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [] }
    const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
      createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
      artifactDirFn: () => f.artifactRoot, localdb: f.deps, mentionPythonFn: () => python })
    for (const [session, user_id, code] of [[sessionLocator(SELF, 'S:' + SELF + '_' + PEER), PEER, 'INVALID_ARGUMENT'],
      [sessionLocator(SELF, 'R:project'), '12345678', 'TARGET_NOT_FOUND']] as const) {
      const result = await op.execute({ session, text: 'reply', mentions: [{ user_id }] }, silentCtx())
      assert.equal(result.code, code)
      assert.equal(result.effect, 'none')
      assert.equal(result.data.receipt_id, undefined)
    }
    assert.equal(mock.calls.length, 0)
  } finally { f.close() }
})

for (const setup of ['mention-renamed', 'mention-same-group-title', 'mention-same-contact-title'] as const) {
  test('stable group mentions honor the live ID despite a renamed or ambiguous title: ' + setup, windows, async () => {
    const f = await fixture(setup, setup === 'mention-renamed' ? '5.0.13.8023' : '5.0.13.8035')
    try {
      const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }],
        onSend: () => execFileSync(python, [helper, f.base, 'append-mention'], { windowsHide: true }) }
      const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot, localdb: f.deps, mentionPythonFn: () => python,
        localdbVerifyPoll: { attempts: 1 } })
      const result = await op.execute({ session: sessionLocator(SELF, 'R:project'),
        text: 'mail person@example.invalid', mentions: [{ user_id: PEER }] }, silentCtx())
      assert.equal(result.code, 'OK', result.message)
      const args = mock.calls[0]!.args!
      assert.equal(args[args.indexOf('-SessionDigest') + 1], createHash('sha256').update('R:project').digest('hex'))
      assert.ok(args.includes('-StableGroup'))
      assert.equal(args.includes('-RequireSessionId'), setup !== 'mention-renamed',
        'an ambiguous title must never authorize an edit when the live ID is unavailable')
    } finally { f.close() }
  })
}

for (const setup of ['mention-same-group-title', 'mention-same-contact-title'] as const) {
  test('a stable mention target cannot authorize edits through an ambiguous UI title: ' + setup, windows, async () => {
    const f = await fixture(setup)
    try {
      const noId = () => new CodedOperationError('TARGET_AMBIGUOUS', 'live ID unavailable', 'none')
      const mock: DriverMock = { calls: [], stages: [noId(), noId()] }
      const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot, localdb: f.deps, mentionPythonFn: () => python,
        localdbVerifyPoll: { attempts: 1 } })
      const session = sessionLocator(SELF, 'R:project')
      const text = 'mail person@example.invalid'
      const mentioned = await op.execute({ session, text, mentions: [{ user_id: PEER }] }, silentCtx())
      assert.equal(mentioned.code, 'TARGET_AMBIGUOUS')
      assert.equal(mentioned.effect, 'none')
      assert.equal(mentioned.data.receipt_id, undefined)

      const plain = await op.execute({ session, text, mentions: [] }, silentCtx())
      assert.equal(plain.code, 'TARGET_AMBIGUOUS', plain.message)
      assert.equal(plain.effect, 'none')
      assert.equal(mock.calls.length, 2)
      for (const call of mock.calls) {
        assert.ok(driverArgs(call).includes('-SessionDigest'))
        assert.ok(driverArgs(call).includes('-StableGroup'), 'plain text and mentions use identical group title rules')
        assert.ok(driverArgs(call).includes('-RequireSessionId'), 'no fallback to an ambiguous title if probing fails')
      }
    } finally { f.close() }
  })
}

test('each stable send owns one login worker and rechecks active-account even after its checkpoint and Enter', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }, { ...SKIP_OK }], onSend: () => f.appendTwo() }
    const probes: string[][] = []
    const createLoginProbeFn = () => {
      const trace: string[] = []
      const run = probes.push(trace)
      let checks = 0
      return {
        probeLoginStateFn: async () => {
          trace.push('login')
          checks++
          return { login_state: 'online' as const, window_pid: 4242, source: 'localdb-login-driver' as const }
        },
        runPyFn: async (params: string[]) => {
          trace.push(params.join(' '))
          return { ok: true, raw_last_line: null, data: { ok: true, pid: 4242, message_db: f.current.dataDir.db_paths!.message } }
        },
        locateDataDirFn: async () => {
          trace.push('dir')
          const switched = (run === 1 && checks === 3) || (run === 3 && checks === 4)
          return { ...f.current.dataDir, user_id: switched ? PEER : SELF }
        },
        close: async () => { trace.push('closed') },
      }
    }
    const deps = { runDriverFn: makeRunDriver(mock), createLoginProbeFn,
      createRefFn: (name: string, type: string, subtitle?: string) =>
        createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: (ref: string) => verifyTargetRef(ref, { keyDir: f.stateDir }),
      artifactDirFn: () => f.artifactRoot, localdb: f.deps, localdbVerifyPoll: { attempts: 1 } }
    const args = { session: sessionLocator(SELF, `S:${SELF}_${PEER}`), text: 'synthetic-14' }
    const op = createWecomMessageSendOperation({ ...deps, localdb: { ...f.deps, probeAccountFn: undefined } })
    assert.equal((await op.execute(args, silentCtx())).code, 'IDENTITY_UNCONFIRMED')
    assert.equal(mock.calls.length, 0, 'the pre-Enter account switch forbids any write')
    assert.equal((await op.execute(args, silentCtx())).code, 'OK')
    assert.equal((await op.execute(args, silentCtx())).code, 'EXECUTION_UNKNOWN')
    assert.equal(mock.calls.length, 2, 'a failed post-Enter check cannot trigger another write')
    assert.deepEqual(probes, [3, 4, 4].map(n => [...Array(n).fill(['login', 'active-account 4242', 'dir']).flat(), 'closed']))
    const overridden = createWecomMessageSendOperation({ ...deps, localdb: { ...f.deps,
      probeAccountFn: async () => { throw new CodedOperationError('NOT_LOGGED_IN', 'synthetic') } } })
    assert.equal((await overridden.execute(args, silentCtx())).code, 'NOT_LOGGED_IN')
    assert.equal(probes.length, 3, 'an injected account probe must not start a login worker')
  } finally { f.close() }
})

for (const invalid of [{ self_user_id: PEER }, { schema_version: null }, { self_name: '' }]) {
  test('stable metadata refuses unproven send identity: ' + Object.keys(invalid)[0], windows, async () => {
    const f = await fixture()
    try {
      const mock: DriverMock = { calls: [], stages: [] }
      f.deps.runPyFn = async (params, opts) => {
        const result = await runLocaldbPy(params, opts)
        if (params[0] === 'sessions' && result.data?.send_context) {
          result.data.send_context = { ...result.data.send_context, ...invalid }
        }
        return result
      }
      const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
        createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
        verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
        artifactDirFn: () => f.artifactRoot, localdb: f.deps })
      const result = await op.execute({ session: sessionLocator(SELF, `S:${SELF}_${PEER}`), text: 'synthetic' }, silentCtx())
      assert.equal(result.code, 'IDENTITY_UNCONFIRMED')
      assert.equal(result.effect, 'none')
      assert.equal(mock.calls.length, 0)
      assert.doesNotMatch(JSON.stringify(result.data), /send_context|self_name/)
    } finally { f.close() }
  })
}

test('current chat hint follows only the confirmed stable baseline and is never part of the result', windows, async () => {
  const f = await fixture()
  try {
    const state = '4242.101.0.0.1117.768.96.934.12'
    const first = { ...SKIP_OK, current_chat_state: state }
    const saved = join(f.artifactRoot, 'current-chat.json')
    const mock: DriverMock = { calls: [], stages: [first, { ...first, navigated: false }, first],
      onSend: () => { if (mock.calls.length < 3) f.appendTwo() } }
    const op = recoverySend(f, mock, {
      createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
    })
    const session = sessionLocator(SELF, `S:${SELF}_${PEER}`)
    const sent = (text: string) => op.execute({ session, text }, silentCtx())
    const hint = (index: number) => {
      const args = driverArgs(mock.calls[index]!)
      return args.includes('-CurrentChatState') ? args[args.indexOf('-CurrentChatState') + 1] : undefined
    }
    const initial = await sent('synthetic-14')
    assert.equal(initial.code, 'OK', initial.message)
    assert.equal(initial.data.navigated, true)
    assert.equal(hint(0), '0', 'no previous proof, only collect the window state')
    const raw = readFileSync(saved, 'utf8')
    assert.doesNotMatch(raw, /Peer|900719925474099|synthetic|ws1|S:/)
    const next = await sent('synthetic-16')
    assert.equal(next.code, 'OK', next.message)
    assert.equal(hint(1), state)
    assert.equal(next.data.navigated, false)
    assert.doesNotMatch(JSON.stringify(next.data), /current_chat_state|unique_title|4242\.101\./)
    const confirmed = readFileSync(saved, 'utf8')
    assert.notEqual(confirmed, raw)
    f.appendTwo()
    const unknown = await sent('not-written')
    assert.equal(unknown.code, 'EXECUTION_UNKNOWN')
    assert.equal(hint(2), '0', 'the same title no longer proves the most recent message')
    assert.equal(readFileSync(saved, 'utf8'), confirmed, 'an unconfirmed send cannot refresh the hint')
  } finally { f.close() }
})

test('current chat hint cannot cross a window, source, session or expiry and never blocks normal navigation', windows, async () => {
  const f = await fixture()
  try {
    const state = '4242.101.-100.0.1117.768.96.934.12'
    const saved = join(f.artifactRoot, 'current-chat.json')
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK, current_chat_state: state }],
      onSend: () => { if (mock.calls.length === 1) f.appendTwo() } }
    const op = recoverySend(f, mock, {
      createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
    })
    const session = sessionLocator(SELF, `S:${SELF}_${PEER}`)
    assert.equal((await op.execute({ session, text: 'synthetic-14' }, silentCtx())).code, 'OK')
    const valid = JSON.parse(readFileSync(saved, 'utf8'))
    async function expectSearch(target = session) {
      mock.stages.push(new CodedOperationError('UI_CHANGED', 'stop before input'))
      const result = await op.execute({ session: target, text: 'check navigation' }, silentCtx())
      assert.equal(result.code, 'UI_CHANGED', result.message)
      const args = driverArgs(mock.calls.at(-1)!)
      assert.equal(args[args.indexOf('-CurrentChatState') + 1], '0')
    }
    await expectSearch(sessionLocator(SELF, 'R:project'))
    for (const override of [{ state: state.replace('4242', '4243') }, { at: valid.at - 61_000 }, { state: 'bad token' }]) {
      writeFileSync(saved, JSON.stringify({ ...valid, ...override }))
      await expectSearch()
    }
    writeFileSync(saved, JSON.stringify(valid))
    execFileSync(python, [helper, f.base, 'replace'], { windowsHide: true })
    await expectSearch()
    rmSync(saved)
    mkdirSync(saved)
    mock.onSend = f.appendTwo
    mock.stages.push({ ...SKIP_OK, current_chat_state: state })
    assert.equal((await op.execute({ session, text: 'synthetic-16' }, silentCtx())).code, 'OK',
      'a hint read/write failure cannot invalidate a confirmed send')
  } finally { f.close() }
})

test('stable send uses one private DPAPI process for both key reads and the durable pre-send receipt', windows, async () => {
  const f = await fixture()
  const trace: string[] = []
  const children = channel('child_process')
  const observe = (message: unknown) => {
    const child = (message as { process: import('node:child_process').ChildProcess }).process
    child.once('spawn', () => {
      if (!child.spawnargs.some(arg => arg.endsWith('dpapiChild.js'))) return
      trace.push(child.spawnargs.length === 2 ? 'started' : 'extra-args')
      child.on('message', () => trace.push('protected-data'))
      child.on('close', () => trace.push('closed'))
    })
  }
  try {
    const binding = { user_id: SELF, data_dir: f.current.dataDir.dir!, algorithm: 'wxaes128cbc-nonlegacy' }
    assert.ok(await saveKey({ binding, keyHex: KEY, dir: f.stateDir }))
    delete f.deps.loadKeyFn
    f.deps.detectRunningFn = async () => { throw new Error('must not scan a valid cache') }
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }], onSend: () => { trace.push('driver'); f.appendTwo() } }
    const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
      createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
      artifactDirFn: () => f.artifactRoot, localdb: f.deps, localdbVerifyPoll: { attempts: 1 } })
    children.subscribe(observe)
    const target = sessionLocator(SELF, 'S:' + SELF + '_' + PEER)
    const result = await op.execute({ session: target, text: 'synthetic-14' }, silentCtx())
    assert.equal(result.code, 'OK')
    assert.deepEqual(trace, ['started', 'protected-data', 'protected-data', 'driver', 'protected-data', 'closed'])
    const receipt = await loadSendReceipt(f.artifactRoot, result.data.receipt_id as string)
    assert.ok('text' in receipt && receipt.text === 'synthetic-14')
  } finally {
    children.unsubscribe(observe)
    f.close()
  }
})

test('stable receipt protection cancellation stays pre-dispatch and reports cancellation', windows, async () => {
  const f = await fixture()
  try {
    const controller = new AbortController()
    f.deps.dpapiRunFn = async () => { controller.abort(); throw new Error('cancelled protection') }
    const mock: DriverMock = { calls: [], stages: [] }
    const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
      createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }), artifactDirFn: () => f.artifactRoot, localdb: f.deps })
    const session = sessionLocator(SELF, 'S:' + SELF + '_' + PEER)
    const result = await op.execute({ session, text: 'synthetic-14' }, silentCtx(controller.signal))
    assert.equal(result.code, 'CANCELLED')
    assert.equal(result.effect, 'none')
    assert.equal(result.data.receipt_id, undefined)
    assert.equal(mock.calls.length, 0)
  } finally { f.close() }
})

test('stable session with empty mentions uses the plain-text path and still verifies from a fresh snapshot', windows, async () => {
  const f = await fixture()
  try {
    const mock: DriverMock = { calls: [], stages: [{ ...SKIP_OK }], onSend: () => f.appendTwo() }
    const op = createWecomMessageSendOperation({ runDriverFn: makeRunDriver(mock),
      createRefFn: (name, type, subtitle) => createTargetRef(name, type, subtitle, { keyDir: f.stateDir, account: SELF }),
      verifyRefFn: ref => verifyTargetRef(ref, { keyDir: f.stateDir }),
      artifactDirFn: () => f.artifactRoot, localdb: f.deps, localdbVerifyPoll: { attempts: 1 },
      mentionPythonFn: () => { throw new Error('plain text must not need the mention composer') } })
    const target = sessionLocator(SELF, `S:${SELF}_${PEER}`)
    const workdirs: string[] = []
    const decrypts: string[] = []
    const captures: string[] = []
    const contextDirs: string[] = []
    f.deps.captureFn = async (db, wal, dir) => {
      captures.push(basename(db))
      return captureSnapshot(db, wal, dir)
    }
    let outerPreparation = 0
    f.deps.runPyFn = async (params, opts) => {
      if (params[0] === 'decrypt') decrypts.push(params[3]!)
      if (params[params.indexOf('--task') + 1] === 'context') contextDirs.push(params[params.indexOf('--workdir') + 1]!)
      if (params[0] === 'sessions' || ['conversations', 'send-messages'].includes(params[params.indexOf('--task') + 1]!)) {
        workdirs.push(params[params.indexOf('--workdir') + 1]!)
      }
      const begin = performance.now()
      const data = await runLocaldbPy(params, opts)
      if (params[0] === 'sessions') outerPreparation = performance.now() - begin
      return data
    }
    const result = await op.execute({ session: target, text: 'synthetic-14', mentions: [] }, silentCtx())
    assert.equal(result.code, 'OK', result.message)
    assert.equal(result.data.session, target)
    assert.equal(result.data.verification, 'local-record')
    const timing = result.data.timing_ms as Record<string, number>
    assert.equal(timing.total, SKIP_OK.timing_ms.total)
    const phases = ['prepare', 'receipt', 'precheck', 'driver_wall', 'verify']
    assert.ok(phases.every(key => Number.isInteger(timing[key]) && timing[key]! >= 0))
    assert.equal(timing.cli_total, phases.reduce((sum, key) => sum + timing[key]!, 0))
    assert.ok(outerPreparation > 0 && timing.prepare! >= Math.floor(outerPreparation),
      'the outer stable session lookup must count towards CLI preparation time')
    assert.equal(mock.calls.length, 1)
    assert.ok(!driverArgs(mock.calls[0]!).includes('-MentionMembersBase64'))
    assert.equal(workdirs.length, 2, 'stable resolution must include the target baseline without listing every chat')
    assert.notEqual(workdirs[0], workdirs[1], 'outbound confirmation must open its own fresh workdir')
    assert.deepEqual(contextDirs, [workdirs[1]], 'only post-Enter verification needs an independent context query')
    assert.deepEqual(decrypts, [workdirs[0], workdirs[1]], 'each snapshot decrypts its required databases once')
    assert.deepEqual(captures, ['message.db', 'user.db', 'session.db', 'message.db', 'user.db'])
    assert.doesNotMatch(JSON.stringify(result.data), /send_context|self_name/)
  } finally { f.close() }
})
