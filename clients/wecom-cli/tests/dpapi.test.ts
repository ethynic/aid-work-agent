import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createDpapiSession, protectText, runDpapiCommand, unprotectText } from '../src/security/dpapi.js'

const windows = { skip: process.platform !== 'win32' }
const payload = JSON.stringify({ text: '合成数据\n模拟 🐳', version: 1 })

test('current-user native DPAPI reads legacy ciphertext and writes a receipt readable by the legacy driver', windows, async () => {
  const legacy = await protectText(payload)
  let fallbacks = 0
  const session = createDpapiSession(new AbortController().signal, {
    fallback: async () => { fallbacks++; throw new Error('no fallback expected') },
  })
  try {
    assert.ok(await unprotectText(legacy, session.runFn) === payload)
    const encrypted = await protectText(payload, session.runFn)
    assert.ok(await unprotectText(encrypted) === payload)
    assert.ok(await unprotectText(legacy, session.runFn) === payload)
    assert.equal(fallbacks, 0)
  } finally { await session.close() }
  await assert.rejects(protectText(payload, session.runFn))
})

test('an unavailable or exited child does not make a valid cache look corrupt', windows, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-dpapi-fixture-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const blob = await protectText(payload)
  for (const source of ["import 'absent-native-module'", "process.on('message', () => process.exit(1))",
    "process.on('message', () => process.send({id: 0, data: Buffer.from('stale')}))"]) {
    const childPath = join(dir, 'stub.mjs')
    writeFileSync(childPath, source)
    let fallbacks = 0
    const session = createDpapiSession(new AbortController().signal, { childPath, fallback: (...args) => {
      fallbacks++
      return runDpapiCommand(...args)
    } })
    try {
      assert.ok(await unprotectText(blob, session.runFn) === payload)
      assert.equal(fallbacks, 1)
    } finally { await session.close() }
  }
})

test('cancellation, timeout and close terminate an outstanding native call without fallback or data in errors', windows, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-dpapi-wait-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const childPath = join(dir, 'wait.mjs')
  writeFileSync(childPath, "process.on('message', () => {})")
  for (const reason of ['cancel', 'close', 'timeout']) {
    const ctl = new AbortController()
    let fallbacks = 0
    const session = createDpapiSession(ctl.signal, { childPath, timeoutMs: reason === 'timeout' ? 100 : 3000,
      fallback: async () => { fallbacks++; return payload } })
    const request = protectText(payload, session.runFn)
    const check = assert.rejects(request, err => err instanceof Error && !err.message.includes('合成数据'))
    if (reason === 'cancel') ctl.abort(new Error(payload))
    if (reason === 'close') await session.close()
    await check
    await session.close()
    assert.equal(fallbacks, 0)
  }
})

test('corrupt protected data fails without including the caller payload', windows, async () => {
  const session = createDpapiSession(new AbortController().signal)
  const bad = Buffer.from(payload).toString('base64')
  try {
    const valid = await protectText(payload)
    await assert.rejects(unprotectText(valid + '!', session.runFn), 'Node must not silently ignore trailing garbage')
    await assert.rejects(unprotectText(bad, session.runFn), err =>
      err instanceof Error && !err.message.includes(bad) && !err.message.includes('合成数据'))
  } finally { await session.close() }
})
