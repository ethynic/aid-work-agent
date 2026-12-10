/** Real synthetic encrypted DBs, production query bridge, no UI or real messages. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createWecomReadSessionOperation } from '../src/operations/readSession.js'
import { createWecomReadSessionsOperation } from '../src/operations/readSessions.js'
import { createWecomSessionDirectoryOperation } from '../src/operations/sessionDirectory.js'
import { createWecomMessageSendOperation } from '../src/operations/messageSend.js'
import { createWecomSendStatusOperation } from '../src/operations/sendStatus.js'
import { CodedOperationError } from '../src/operations/types.js'
import { readLocaldbSession } from '../src/platform/localdb/readSession.js'
import { loadMatrix } from '../src/platform/localdb/matrix.js'
import { runLocaldbPy } from '../src/platform/localdb/driver.js'
import { groupMonitorFixture, changeGroupFixture } from './helpers/groupMonitorFixture.js'
import type { OpContext } from '../src/operations/types.js'

const ctx = (): OpContext => ({ signal: new AbortController().signal, progress() {} })
const windows = { skip: process.platform !== 'win32' }

test('picker directory lists empty targets without monitor cursor and validates selected stable IDs', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-directory-'))
  try {
    const f = await groupMonitorFixture(base)
    const op = createWecomSessionDirectoryOperation(f.deps)
    const first = await op.execute({ mode: 'list', limit: 1 }, ctx())
    assert.equal(first.success, true, first.message)
    const second = await op.execute({ mode: 'list', limit: 1, cursor: first.data.next_cursor as string }, ctx())
    assert.equal(second.success, true, second.message)
    const rows = [...(first.data.conversations as { session: string }[]), ...(second.data.conversations as { session: string }[])]
    assert.equal(rows.length, 2)
    assert.ok(rows.every(row => row.session.startsWith('ws1.')))
    assert.equal(first.data.cursor, undefined, 'catalog must not produce a monitoring cursor')
    const empty = rows.find(row => row.session !== (first.data.conversations as { session: string }[])[0]!.session)!
    const preview = await op.execute({ mode: 'preview', session: empty.session }, ctx())
    assert.equal(preview.success, true, preview.message)
    const resolved = await op.execute({ mode: 'resolve', sessions: rows.map(row => row.session) }, ctx())
    assert.deepEqual((resolved.data.resolved_targets as { session: string }[]).map(row => row.session), rows.map(row => row.session))
    assert.deepEqual(f.calls, [], 'picker cannot navigate or send')
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('same major.minor builds allow full compatibility including first-time cache initialization while rejecting other series or broken entries', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-compat-'))
  try {
    const f = await groupMonitorFixture(base)
    const install = await f.deps.detectInstallFn!()
    const fixtureKey = '000102030405060708090a0b0c0d0e0f'
    let cachedKey: string | null = null
    let keyscanCalls = 0
    const savedKeys: string[] = []
    // Unregistered 5.0.14.8035 (different 3rd & 4th segments, same 5.0 first two segments)
    // and prior state recorded on 5.0.13.6005 (same 5.0 series).
    f.deps.detectInstallFn = async () => ({ ...install, version: '5.0.14.8035' })
    f.deps.detectRunningFn = async () => ({ running: true, pids: [install.pid!], probe: 'ok' })
    f.deps.loadMatrixFn = loadMatrix
    f.deps.readStateFn = () => ({ mode: 'db', version: '5.0.13.6005', checked_at: 'fixture' })
    f.deps.loadKeyFn = async () => (cachedKey ? { keyHex: cachedKey, savedAt: 'fixture' } : null)
    f.deps.saveKeyFn = async (keyHex) => { cachedKey = keyHex; savedKeys.push(keyHex); return true }
    f.deps.runPyFn = async (args, opts) => {
      if (args[0] === 'keyscan') {
        keyscanCalls++
        return { ok: true, data: { ok: true, key_hex: fixtureKey }, raw_last_line: null }
      }
      return runLocaldbPy(args, opts)
    }

    // 1) First-time use without existing cache initializes cache via keyscan + saveKey
    const directory = createWecomSessionDirectoryOperation(f.deps)
    const listed = await directory.execute({ mode: 'list' }, ctx())
    assert.equal(listed.success, true, listed.message)
    assert.equal(keyscanCalls, 1, 'first-time compatible 5.0.x.y build should initialize cache via keyscan')
    assert.deepEqual(savedKeys, [fixtureKey])

    const listedRows = listed.data.conversations as { session: string; name: string }[]
    const group = listedRows.find(row => row.name === '合成群甲')
    assert.ok(group)
    // 2) Subsequent read and send verification reuse the initialized cache without rescanning
    const read = await readLocaldbSession({ name: group.name }, ctx(), f.current, f.deps)
    assert.equal(read.data?.channel, 'local-db')
    const sent = await f.send.execute({ session: group.session, text: 'synthetic compatibility check' }, ctx())
    assert.equal(sent.success, true, sent.message)
    assert.equal(sent.data.verification, 'local-record')
    assert.equal(keyscanCalls, 1)

    // 3) Different major.minor (5.1.0.1000) is rejected before keyscan
    cachedKey = null
    f.deps.detectInstallFn = async () => ({ ...install, version: '5.1.0.1000' })
    const otherSeries = await directory.execute({ mode: 'list' }, ctx())
    assert.equal(otherSeries.code, 'VERSION_UNSUPPORTED', otherSeries.message)
    assert.equal(keyscanCalls, 1)

    // 4) Explicitly broken 5.0.x.y entry still takes precedence and rejects
    f.deps.detectInstallFn = async () => ({ ...install, version: '5.0.14.9999' })
    const realMatrix = loadMatrix()!
    f.deps.loadMatrixFn = () => ({ ...realMatrix, entries: { ...realMatrix.entries, '5.0.14.9999': { status: 'broken' } } })
    const explicitBroken = await directory.execute({ mode: 'list' }, ctx())
    assert.equal(explicitBroken.code, 'VERSION_UNSUPPORTED', explicitBroken.message)
    assert.equal(keyscanCalls, 1)
    assert.deepEqual(f.calls, ['message-send.ps1'], 'only the validated fixture may reach the synthetic send driver')
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('one read API handles groups, stable session survives rename, independent cursors keep new records', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const op = createWecomReadSessionOperation({ localdb: f.deps })
    const first = await op.execute({ session: '合成群甲' }, ctx())
    assert.equal(first.success, true, first.message)
    assert.equal(first.data.baseline, true)
    assert.deepEqual(first.data.new_messages, [])
    const locator = first.data.session as string
    changeGroupFixture(base, 'reuse-name')
    changeGroupFixture(base, 'append', { text: 'new in original group' })
    const next = await op.execute({ session: locator, cursor: first.data.cursor as string }, ctx())
    assert.equal(next.success, true, next.message)
    assert.equal(next.data.title, '已改名')
    assert.deepEqual((next.data.messages as { text: string }[]).map(row => row.text), ['new in original group'])
    assert.equal(next.data.session, locator)
    assert.deepEqual(f.calls, [], 'DB reads must never navigate UI')
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('batch returns successful contents and per-target failures; total page limit preserves backlog', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const op = createWecomReadSessionsOperation(f.deps)
    const targets = ['合成群甲', '不存在的会话']
    const first = await op.execute({ sessions: targets }, ctx())
    assert.equal(first.success, true, first.message)
    assert.equal((first.data.failed as unknown[]).length, 1)
    changeGroupFixture(base, 'append', { text: 'new', count: 3 })
    const second = await op.execute({ sessions: targets, cursor: first.data.cursor as string, limit: 2 }, ctx())
    assert.equal(second.success, true, second.message)
    assert.equal(second.data.has_more, true)
    assert.equal((second.data.sessions as { messages: unknown[] }[]).reduce((n, row) => n + row.messages.length, 0), 2)
    const third = await op.execute({ sessions: targets, cursor: second.data.cursor as string, limit: 2 }, ctx())
    assert.equal(third.success, true, third.message)
    assert.equal((third.data.sessions as { messages: unknown[] }[]).reduce((n, row) => n + row.messages.length, 0), 1)
    assert.ok(Buffer.byteLength(JSON.stringify(second.data)) <= 16384)
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('session send avoids search when current target matches and returns canonical session', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const read = await createWecomReadSessionOperation({ localdb: f.deps }).execute({ session: '合成群甲' }, ctx())
    assert.equal(read.success, true, read.message)
    const sent = await f.send.execute({ session: read.data.session as string, text: 'one synthetic reply' }, ctx())
    assert.equal(sent.success, true, sent.message)
    assert.equal(sent.data.session, read.data.session)
    assert.equal(sent.data.verification, 'local-record')
    assert.deepEqual(f.calls, ['message-send.ps1'])
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('incremental recent context uses normalized messages and keeps the exact ordinary cursor', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-recent-context-'))
  try {
    const f = await groupMonitorFixture(base)
    const op = createWecomReadSessionsOperation(f.deps)
    const initial = await op.execute({ sessions: ['合成群甲'] }, ctx())
    const { session } = (initial.data.resolved_targets as { session: string }[])[0]!
    assert.equal((await op.execute({ sessions: [session], include_recent_context: true }, ctx())).code, 'INVALID_ARGUMENT')
    changeGroupFixture(base, 'append', { text: 'recent history '.repeat(185), count: 10 })
    const baseline = await op.execute({ sessions: [session], limit: 1 }, ctx())
    changeGroupFixture(base, 'append', { text: 'question after the monitoring cursor' })
    const args = { sessions: [session], cursor: baseline.data.cursor as string }
    const plain = await op.execute(args, ctx())
    const enriched = await op.execute({ ...args, include_recent_context: true }, ctx())
    assert.equal(enriched.success, true, enriched.message)
    const [{ recent_context: recent, messages }] = enriched.data.sessions as [{
      messages: { msg_id: number }[]
      recent_context: { before_msg_id: number; complete: boolean; messages: { msg_id: number; text: string; side: string }[] }
    }]
    assert.equal(recent.before_msg_id, messages[0]!.msg_id)
    assert.equal(recent.complete, true)
    assert.ok(recent.messages.length > 0 && recent.messages.every(row =>
      row.msg_id < recent.before_msg_id && typeof row.text === 'string' && Boolean(row.side)))
    assert.ok(recent.messages.length < 10, 'a long history must retain the newest suffix instead of failing or truncating a message')
    assert.deepEqual(recent.messages.map(row => row.msg_id).sort((a, b) => a - b),
      Array.from({ length: recent.messages.length }, (_, index) => recent.before_msg_id - recent.messages.length + index))
    assert.ok(Buffer.byteLength(JSON.stringify(enriched.data), 'utf8') <= 16384)
    const [row] = enriched.data.sessions as [Record<string, unknown>]
    delete row.recent_context
    assert.deepEqual(enriched.data, plain.data)
    const noSpareCapacity = await op.execute({ ...args, limit: 1, include_recent_context: true }, ctx())
    assert.equal((noSpareCapacity.data.sessions as Record<string, unknown>[])[0]?.recent_context, undefined)
    changeGroupFixture(base, 'append', { text: 'x'.repeat(8000) })
    const longBaseline = await op.execute({ sessions: [session], limit: 1 }, ctx())
    changeGroupFixture(base, 'append', { text: 'y'.repeat(8000) })
    const longArgs = { sessions: [session], cursor: longBaseline.data.cursor as string }
    const plainLong = await op.execute(longArgs, ctx())
    const enrichedLong = await op.execute({ ...longArgs, include_recent_context: true }, ctx())
    assert.equal(enrichedLong.success, true, enrichedLong.message)
    assert.deepEqual(enrichedLong.data, plainLong.data, 'do not jump past a newest preceding row that cannot fit')
    assert.deepEqual(f.calls, [], 'history and increments must stay on the read-only local DB path')
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('internal resolution returns canonical metadata even when the latest body exceeds the read budget', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    changeGroupFixture(base, 'append', { text: 'x'.repeat(20000) })
    const op = createWecomReadSessionOperation({ localdb: f.deps })
    const read = await op.execute({ session: '合成群甲', limit: 1 }, ctx())
    assert.equal(read.code, 'CONTENT_UNAVAILABLE', 'this fixture must actually exceed the ordinary read budget')
    const resolved = await op.execute({ session: '合成群甲', limit: 1, resolve_only: true }, ctx())
    assert.equal(resolved.success, true, resolved.message)
    assert.match(resolved.data.session as string, /^ws1\./)
    assert.equal(resolved.data.title, '合成群甲')
    assert.equal(resolved.data.kind, 'group')
    assert.equal(resolved.data.resolve_only, true)
    assert.equal(resolved.data.cursor, undefined)
    assert.equal(resolved.data.messages, undefined)
    assert.deepEqual(f.calls, [], 'identity resolution cannot navigate or send')
    const invalid = await op.execute({ session: resolved.data.session as string, resolve_only: true, cursor: 'wb1.invalid' }, ctx())
    assert.equal(invalid.code, 'INVALID_ARGUMENT', 'resolution cannot consume or manufacture a message cursor')
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('cursor inherits its original subset and a temporarily missing target cannot block other sessions', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const op = createWecomReadSessionsOperation(f.deps)
    const first = await op.execute({ sessions: ['合成群甲'] }, ctx())
    changeGroupFixture(base, 'append', { text: 'other group', conversation_id: 'R:fixture-b' })
    changeGroupFixture(base, 'append', { text: 'original group' })
    const next = await op.execute({ cursor: first.data.cursor as string }, ctx())
    assert.equal(next.success, true, next.message)
    assert.deepEqual((next.data.sessions as { messages: { text: string }[] }[]).flatMap(s => s.messages.map(m => m.text)), ['original group'])

    // An empty second group can disappear from the synchronized session table without deleting A's anchor.
    const another = await groupMonitorFixture(join(base, 'partial'))
    const batch = createWecomReadSessionsOperation(another.deps)
    const initial = await batch.execute({ sessions: ['合成群甲', '合成群乙'] }, ctx())
    changeGroupFixture(join(base, 'partial'), 'session-visible', { visible: false })
    changeGroupFixture(join(base, 'partial'), 'append', { text: 'A continues' })
    const partial = await batch.execute({ cursor: initial.data.cursor as string }, ctx())
    assert.equal(partial.success, true, partial.message)
    assert.equal((partial.data.failed as unknown[]).length, 1)
    assert.deepEqual((partial.data.sessions as { messages: { text: string }[] }[]).flatMap(s => s.messages.map(m => m.text)), ['A continues'])
    changeGroupFixture(join(base, 'partial'), 'session-visible', { visible: true })
    changeGroupFixture(join(base, 'partial'), 'append', { text: 'B recovered', conversation_id: 'R:fixture-b' })
    const recovered = await batch.execute({ cursor: partial.data.cursor as string }, ctx())
    assert.equal(recovered.success, true, recovered.message)
    assert.deepEqual((recovered.data.sessions as { messages: { text: string }[] }[]).flatMap(s => s.messages.map(m => m.text)), ['B recovered'])
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('unknown sender recovery cursor rereads the original record after it leaves recent context', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const op = createWecomReadSessionOperation({ localdb: f.deps })
    const first = await op.execute({ session: '合成群甲' }, ctx())
    const pending = (first.data.pending_sessions as { session: string; unknown_messages: { msg_id: number; sender_id: string; recovery_cursor: string; baseline: boolean }[] }[])[0]!
    const original = pending.unknown_messages[0]!
    assert.equal(original.baseline, true)
    changeGroupFixture(base, 'append', { text: 'later context', count: 70 })
    changeGroupFixture(base, 'verify-wechat-sender')
    const recovered = await op.execute({ session: pending.session, cursor: original.recovery_cursor, limit: 1 }, ctx())
    assert.equal(recovered.success, true, recovered.message)
    const message = (recovered.data.messages as { msg_id: number; sender_id: string; sender_platform: string }[])[0]!
    assert.equal(message.msg_id, original.msg_id)
    assert.equal(message.sender_id, original.sender_id)
    assert.equal(message.sender_platform, 'wechat')
    assert.deepEqual(recovered.data.new_messages, [], 'refreshing old identity cannot turn startup history into a new customer message')
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('baseline byte retry never enters new_messages while later records in the same session remain new', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    changeGroupFixture(base, 'append', { text: 'old large context ' + 'x'.repeat(5500), count: 3 })
    const op = createWecomReadSessionOperation({ localdb: f.deps })
    const first = await op.execute({ session: '合成群甲', limit: 50 }, ctx())
    assert.equal(first.success, true, first.message)
    assert.equal(first.data.has_more, true)
    assert.deepEqual(first.data.new_messages, [])
    changeGroupFixture(base, 'append', { text: 'after start' })
    let cursor = first.data.cursor as string
    const fresh: string[] = []
    const seen = (first.data.messages as { msg_id: number }[]).map(m => m.msg_id)
    for (let page = 0; page < 5; page++) {
      const next = await op.execute({ session: first.data.session as string, cursor, limit: 50 }, ctx())
      assert.equal(next.success, true, next.message)
      fresh.push(...(next.data.new_messages as { text: string }[]).map(m => m.text))
      seen.push(...(next.data.messages as { msg_id: number }[]).map(m => m.msg_id))
      cursor = next.data.cursor as string
      if (!next.data.has_more) break
    }
    assert.deepEqual(fresh, ['after start'])
    assert.deepEqual([...seen].sort(), [1, 2, 3, 4, 5])
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('unknown session send keeps canonical target and original receipt for read-only reconciliation', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const crypto = { protect: async (plain: string) => Buffer.from(plain).toString('base64'),
      unprotect: async (cipher: string) => Buffer.from(cipher, 'base64').toString() }
    let physicalCalls = 0
    const op = createWecomMessageSendOperation({ ...f.refDeps, localdb: f.deps, artifactDirFn: () => f.artifacts, receiptCrypto: crypto,
      runDriverFn: async options => {
        assert.ok(options.script.endsWith('message-send.ps1'))
        physicalCalls++
        changeGroupFixture(base, 'append', { text: 'recorded but ack lost', self: true })
        throw new CodedOperationError('EXECUTION_UNKNOWN', 'synthetic post-Enter uncertainty', 'unknown')
      },
    })
    const unknown = await op.execute({ session: '合成群甲', text: 'recorded but ack lost' }, ctx())
    assert.equal(unknown.effect, 'unknown')
    assert.equal(unknown.code, 'EXECUTION_UNKNOWN')
    assert.match(unknown.data.session as string, /^ws1\./)
    assert.equal(typeof unknown.data.receipt_id, 'string')
    const status = await createWecomSendStatusOperation({ localdb: f.deps, artifactDirFn: () => f.artifacts, receiptCrypto: crypto })
      .execute({ receipt_id: unknown.data.receipt_id as string }, ctx())
    assert.equal(status.success, true, status.message)
    assert.equal(status.data.send_status, 'confirmed')
    assert.equal(physicalCalls, 1)
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('a known empty group has a stable session and can receive its first confirmed record', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const read = await createWecomReadSessionOperation({ localdb: f.deps }).execute({ session: '合成群乙' }, ctx())
    assert.equal(read.success, true, read.message)
    assert.deepEqual(read.data.messages, [])
    const sent = await f.send.execute({ session: read.data.session as string, text: 'first synthetic message' }, ctx())
    assert.equal(sent.success, true, sent.message)
    assert.equal(sent.data.verification, 'local-record')
    assert.deepEqual(f.calls, ['message-send.ps1'])
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('a stable session uses DB confirmation even without a saved doctor state', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    f.deps.readStateFn = () => null
    const result = await f.send.execute({ session: '合成群甲', text: 'state-free DB send' }, ctx())
    assert.equal(result.success, true, result.message)
    assert.equal(result.data.verification, 'local-record')
    assert.deepEqual(f.calls, ['message-send.ps1'])
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('a stale doctor version cannot force a stable session back to OCR confirmation', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    f.deps.readStateFn = () => ({ mode: 'ui', kind: 'compat', version: 'older-doctor-version' })
    const result = await f.send.execute({ session: '合成群甲', text: 'process version wins' }, ctx())
    assert.equal(result.success, true, result.message)
    assert.equal(result.data.verification, 'local-record')
    assert.deepEqual(f.calls, ['message-send.ps1'])
  } finally { rmSync(base, { recursive: true, force: true }) }
})

test('a stable session with DB baseline failure never falls back to OCR sending', windows, async () => {
  const base = mkdtempSync(join(tmpdir(), 'wecom-business-'))
  try {
    const f = await groupMonitorFixture(base)
    const validMatrix = f.deps.loadMatrixFn!
    let admissions = 0
    f.deps.loadMatrixFn = () => ++admissions === 1 ? validMatrix() : { entries: {} }
    const result = await f.send.execute({ session: '合成群甲', text: 'must not send' }, ctx())
    assert.equal(result.success, false)
    assert.equal(result.effect, 'none')
    assert.equal(result.code, 'VERSION_UNSUPPORTED')
    assert.deepEqual(f.calls, [], 'no UI driver may run after DB baseline admission fails')
  } finally { rmSync(base, { recursive: true, force: true }) }
})
