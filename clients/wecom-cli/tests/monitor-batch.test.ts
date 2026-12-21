import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { channel } from 'node:diagnostics_channel'
import { mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { createWecomReadSessionsOperation } from '../src/operations/readSessions.js'
import { sessionLocator } from '../src/platform/localdb/sessions.js'
import { saveKey } from '../src/platform/localdb/keystore.js'
import { changeGroupFixture, groupMonitorFixture } from './helpers/groupMonitorFixture.js'

const ctx = () => ({ signal: new AbortController().signal, progress() {} })

test('only a monitor capture needs a DPAPI child, shared readers can cancel independently', {
  skip: process.platform !== 'win32',
}, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-batch-dpapi-'))
  const controller = new AbortController()
  let starts = 0, exits = 0
  const children = channel('child_process')
  const observe = (event: unknown) => {
    const child = (event as { process: import('node:child_process').ChildProcess }).process
    child.once('spawn', () => {
      if (!child.spawnargs.some(arg => arg.endsWith('dpapiChild.js'))) return
      starts++
      child.on('close', () => exits++)
      controller.abort()
    })
  }
  try {
    const { deps, current } = await groupMonitorFixture(dir)
    const binding = { user_id: current.account, data_dir: current.dataDir.dir!, algorithm: 'wxaes128cbc-nonlegacy' }
    const key = await deps.loadKeyFn!(binding)
    assert.ok(await saveKey({ binding, keyHex: key!.keyHex, dir: deps.keyDir }))
    delete deps.loadKeyFn
    deps.detectRunningFn = async () => { throw new Error('no scan for a valid cache') }
    const op = createWecomReadSessionsOperation(deps)
    const session = sessionLocator(current.account, 'R:fixture-a')
    children.subscribe(observe)
    const first = await op.execute({ sessions: [session] }, ctx())
    assert.equal(starts, 0, 'ordinary reads still use the legacy path')
    const targets = [{ session, cursor: first.data!.cursor as string }]
    const monitor_batch = { version: 1 as const, targets }
    const [cancelled, healthy] = await Promise.all([op.execute({ monitor_batch }, { ...ctx(), signal: controller.signal }),
      op.execute({ monitor_batch }, ctx())])
    assert.equal(starts, 1)
    assert.equal(exits, 1)
    assert.equal(cancelled.code, 'CANCELLED')
    assert.equal(healthy.code, 'OK')
  } finally { children.unsubscribe(observe); rmSync(dir, { recursive: true, force: true }) }
})

test('one monitor snapshot hints only supplied current-account conversations, newest first', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-batch-priority-'))
  try {
    const { deps, current } = await groupMonitorFixture(dir)
    const op = createWecomReadSessionsOperation(deps)
    const id = (cid: string, account = current.account) => createHash('sha256')
      .update(sessionLocator(account, cid)).digest('hex').slice(0, 16)
    const session = sessionLocator(current.account, 'R:fixture-a')
    const start = await op.execute({ sessions: [session] }, ctx())
    const targets = [{ session, cursor: start.data!.cursor as string }]
    for (const conversation_id of ['R:fixture-a', 'R:fixture-b', 'R:fixture-b']) {
      changeGroupFixture(dir, 'append', { conversation_id, text: 'synthetic ' + conversation_id })
    }
    const read = (priority_candidates: string[]) => {
      const monitor_batch = { version: 1 as const, targets, priority_candidates }
      return op.execute({ monitor_batch }, ctx())
    }
    const a = id('R:fixture-a'), b = id('R:fixture-b')
    const result = await read([a, b, id('R:fixture-b', 'other')])
    assert.ok(result.success, result.message)
    const batch = result.data!.monitor_batch as { priority_matches: string[]; targets: unknown[] }
    assert.deepEqual(batch.priority_matches, [b, a])
    assert.equal(batch.targets.length, 1)
    assert.doesNotMatch(JSON.stringify(result.data), /fixture-b/)
    const filtered = await read([a, id('R:fixture-b', 'other')])
    assert.deepEqual((filtered.data!.monitor_batch as typeof batch).priority_matches, [a])
    assert.equal((await read([a.repeat(2)])).code, 'INVALID_ARGUMENT')
    assert.equal((await read(Array(501).fill(a))).code, 'INVALID_ARGUMENT')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('recall at a saved wb1 boundary preserves the next question for both single and batch reads', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-recall-'))
  try {
    const { deps, current } = await groupMonitorFixture(dir)
    changeGroupFixture(dir, 'verify-wechat-sender')
    const op = createWecomReadSessionsOperation(deps)
    const session = sessionLocator(current.account, 'R:fixture-a')
    const read = (cursor?: string) => op.execute({ sessions: [session], cursor }, ctx())
    const first = await read()
    changeGroupFixture(dir, 'append', { text: 'about to be recalled' })
    const before = await read(first.data!.cursor as string)
    const cursor = before.data!.cursor as string
    changeGroupFixture(dir, 'recall-last')
    changeGroupFixture(dir, 'append', { text: 'recalled before being read' })
    changeGroupFixture(dir, 'recall-last')
    changeGroupFixture(dir, 'append', { text: 'actual question' })
    type Page = { messages: { msg_id: number; side: string; text: string }[] }
    const after = await read(cursor)
    assert.equal(after.code, 'OK')
    const messages = (after.data!.sessions as Page[])[0]!.messages
    assert.deepEqual(messages.map(m => m.side), ['timeline', 'peer'])
    assert.equal(messages[1]!.text, 'actual question')
    const pending = after.data!.pending_sessions as { message_ids: number[] }[]
    assert.deepEqual(pending[0]!.message_ids, [messages[1]!.msg_id])
    const batch = await op.execute({ monitor_batch: { version: 1, targets: [{ session, cursor }] } }, ctx())
    const target = (batch.data!.monitor_batch as { targets: (Page & { next_cursor: string })[] }).targets[0]!
    assert.deepEqual(target.messages, messages)
    for (const next of [target.next_cursor, after.data!.cursor as string]) {
      assert.deepEqual((await read(next)).data!.sessions, [], 'new question is processed once')
    }
  } finally { rmSync(dir, { recursive: true, force: true }) }
})

test('pending voice holds only its group without an empty cursor or change wait, then resumes in order', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-voice-'))
  try {
    const { deps, current } = await groupMonitorFixture(dir)
    changeGroupFixture(dir, 'verify-wechat-sender')
    changeGroupFixture(dir, 'voice-table')
    const op = createWecomReadSessionsOperation(deps)
    const targets: { session: string; cursor: string }[] = []
    for (const cid of ['R:fixture-a', 'R:fixture-b']) {
      const session = sessionLocator(current.account, cid)
      const start = await op.execute({ sessions: [session] }, ctx())
      targets.push({ session, cursor: start.data!.cursor as string })
    }
    changeGroupFixture(dir, 'voice')
    changeGroupFixture(dir, 'append', { text: 'same group' })
    changeGroupFixture(dir, 'append', { text: 'other group', conversation_id: 'R:fixture-b' })
    type Page = { targets: { messages?: { text: string; kind: string; parse_trusted: boolean }[]; next_cursor?: string }[]; change_token?: string }
    const read = async () => {
      const page = await op.execute({ monitor_batch: { version: 1, targets } }, ctx())
      assert.equal(page.code, 'OK')
      return page.data!.monitor_batch as Page
    }
    const held = await read()
    assert.deepEqual(held.targets[0], { index: 0, status: 'ok' })
    assert.equal(held.change_token, undefined)
    assert.equal(held.targets[1]!.messages![0]!.text, 'other group')
    targets[1]!.cursor = held.targets[1]!.next_cursor!
    changeGroupFixture(dir, 'transcribe')
    const ready = await read()
    const messages = ready.targets[0]!.messages!
    assert.deepEqual(messages.map(m => m.text), ['[语音转文字] 合成语音', 'same group'])
    assert.equal(messages[0]!.kind, 'voice')
    assert.equal(messages[0]!.parse_trusted, true)
    assert.equal(ready.targets[1]!.messages, undefined)
    targets[0]!.cursor = ready.targets[0]!.next_cursor!
    assert.equal((await read()).targets[0]!.messages, undefined)
  } finally { rmSync(dir, { recursive: true, force: true }) }
})

test('monitor wait wakes on WAL creation or a pre-registration change without taking a snapshot', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-batch-wait-'))
  try {
    const { deps, current } = await groupMonitorFixture(dir)
    const op = createWecomReadSessionsOperation(deps)
    const session = sessionLocator(current.account, 'R:fixture-a')
    const start = await op.execute({ sessions: [session] }, ctx())
    const targets = [{ session, cursor: start.data!.cursor as string }]
    const page = await op.execute({ monitor_batch: { version: 1, targets } }, ctx())
    const token = (page.data!.monitor_batch as { change_token: string }).change_token
    assert.match(token, /^[0-9a-f]{64}$/)
    let probes = 0
    deps.probeAccountFn = async () => {
      if (++probes === 2) utimesSync(current.dataDir.db_paths!.message!, 1, 1)
      return current
    }
    const interrupted = await op.execute({ monitor_batch: { version: 1, targets } }, ctx())
    assert.ok(interrupted.success)
    assert.equal((interrupted.data!.monitor_batch as { change_token?: string }).change_token, undefined)
    const stable = await op.execute({ monitor_batch: { version: 1, targets } }, ctx())
    const stableToken = (stable.data!.monitor_batch as { change_token: string }).change_token
    assert.notEqual(stableToken, token)
    deps.loadKeyFn = async () => { throw new Error('a change hint must not decrypt a snapshot') }
    const wait = async (ms: number, context = ctx()) => {
      const monitor_batch = { version: 1 as const, targets, wait_for_change_ms: ms, change_token: stableToken }
      const outcome = await op.execute({ monitor_batch }, context)
      if (!outcome.success) return outcome.code
      const result = outcome.data!.monitor_batch as { targets: unknown[]; change_status: string }
      assert.deepEqual(result.targets, [])
      return result.change_status
    }
    assert.equal(await wait(55001), 'INVALID_ARGUMENT')
    assert.equal(await wait(20), 'timeout')
    const controller = new AbortController()
    const cancelled = wait(5000, { ...ctx(), signal: controller.signal })
    setTimeout(() => controller.abort(), 50)
    assert.equal(await cancelled, 'CANCELLED')
    const change = wait(5000)
    setTimeout(() => writeFileSync(current.dataDir.db_paths!.message! + '-wal', 'new'), 100)
    assert.equal(await change, 'changed')
    assert.equal(await wait(1000), 'changed')
    probes = 0
    deps.probeAccountFn = async () => ++probes === 1 ? current : { ...current, account: 'changed' }
    assert.equal(await wait(1000), 'IDENTITY_UNCONFIRMED')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('concurrent batches open one snapshot but a later batch observes fresh messages', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-batch-share-'))
  try {
    const { deps, current } = await groupMonitorFixture(dir)
    changeGroupFixture(dir, 'verify-wechat-sender')
    const op = createWecomReadSessionsOperation(deps)
    const session = sessionLocator(current.account, 'R:fixture-a')
    const start = await op.execute({ sessions: [session] }, ctx())
    const cursor = start.data!.cursor as string
    const read = (context = ctx()) => op.execute({ monitor_batch: { version: 1, targets: [{ session, cursor }] } }, context)
    const load = deps.loadKeyFn!
    let snapshots = 0
    deps.loadKeyFn = async binding => {
      snapshots++
      return load(binding)
    }
    const results = await Promise.all([read(), read(), read(), read()])
    assert.ok(results.every(result => result.success))
    assert.equal(snapshots, 1)
    changeGroupFixture(dir, 'append', { text: 'new inbound', conversation_id: 'R:fixture-a' })
    const fresh = await read()
    assert.equal(snapshots, 2)
    assert.match(JSON.stringify(fresh.data), /new inbound/)
    const controller = new AbortController()
    deps.loadKeyFn = async binding => {
      snapshots++
      await new Promise<void>(resolve => setImmediate(resolve))
      controller.abort()
      return load(binding)
    }
    const [cancelled, healthy] = await Promise.all([read({ ...ctx(), signal: controller.signal }), read()])
    assert.equal(snapshots, 3)
    assert.equal(cancelled.code, 'CANCELLED')
    assert.equal(healthy.code, 'OK')
    assert.match(JSON.stringify(healthy.data), /new inbound/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('monitor batch admits a healthy original cursor beside a stale cursor and its continuation works in the old path', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-batch-test-'))
  try {
    const fixture = await groupMonitorFixture(dir)
    changeGroupFixture(dir, 'verify-wechat-sender')
    const op = createWecomReadSessionsOperation(fixture.deps)
    const left = sessionLocator(fixture.current.account, 'R:fixture-a')
    const right = sessionLocator(fixture.current.account, 'R:fixture-b')
    const before = await op.execute({ sessions: [left] }, ctx())
    assert.equal(before.success, true, before.message)
    const cursor = before.data?.cursor as string
    changeGroupFixture(dir, 'append', { text: 'first insertion', conversation_id: 'R:fixture-a' })
    changeGroupFixture(dir, 'append', { text: 'second insertion', conversation_id: 'R:fixture-a' })
    const page = await op.execute({ monitor_batch: { version: 1,
      targets: [{ session: right, cursor }, { session: left, cursor }] }, limit: 1 }, ctx())
    assert.equal(page.success, true, page.message)
    const batch = page.data?.monitor_batch as { targets: Array<{ status: string; next_cursor: string;
      has_more: boolean; messages: Array<{ text: string }> }> }
    assert.equal(batch.targets[0]?.status, 'failed')
    const accepted = batch.targets[1]!
    assert.equal(accepted.status, 'ok', JSON.stringify(accepted))
    assert.deepEqual(accepted.messages.map(message => message.text), ['first insertion'])
    assert.equal(accepted.has_more, true)
    const resumed = await op.execute({ sessions: [left], cursor: accepted.next_cursor }, ctx())
    assert.equal(resumed.success, true, resumed.message)
    const sessions = resumed.data?.sessions as Array<{ messages: Array<{ text: string }> }>
    assert.deepEqual(sessions[0]?.messages.map(message => message.text), ['second insertion'])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('both responding groups get their nearest history before one spends the shared result budget', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-batch-context-'))
  try {
    const fixture = await groupMonitorFixture(dir)
    changeGroupFixture(dir, 'verify-wechat-sender')
    const conversations = ['R:fixture-a', 'R:fixture-b']
    const op = createWecomReadSessionsOperation(fixture.deps)
    for (const conversation_id of conversations) {
      changeGroupFixture(dir, 'append', { text: '前文'.repeat(350), conversation_id, count: 28 })
    }
    const targets = await Promise.all(conversations.map(async conversation => {
      const session = sessionLocator(fixture.current.account, conversation)
      let result = await op.execute({ sessions: [session] }, ctx())
      assert.equal(result.success, true, result.message)
      while (result.data?.has_more) {
        result = await op.execute({ sessions: [session], cursor: result.data.cursor as string }, ctx())
        assert.equal(result.success, true, result.message)
      }
      return { session, cursor: result.data?.cursor as string }
    }))
    for (const conversation_id of conversations) changeGroupFixture(dir, 'append', { text: '新入站', conversation_id })
    const reply = await op.execute({ monitor_batch: { version: 1, targets } }, ctx())
    assert.equal(reply.success, true, reply.message)
    const data = reply.data as { monitor_batch: { targets: Array<{ messages: Array<{ msg_id: number }>;
      recent_context: { before_msg_id: number; messages: Array<{ msg_id: number }> } }> } }
    assert.ok(Buffer.byteLength(JSON.stringify(data), 'utf8') <= 16 * 1024)
    for (const row of data.monitor_batch.targets) {
      const current = row.messages[0]!.msg_id
      assert.equal(row.recent_context.before_msg_id, current)
      const preceding = row.recent_context.messages.map(message => message.msg_id)
      assert.ok(preceding.length > 0)
      assert.ok(preceding.every(id => id < current))
      assert.deepEqual(preceding, [...preceding].sort((a, b) => a - b))
    }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
