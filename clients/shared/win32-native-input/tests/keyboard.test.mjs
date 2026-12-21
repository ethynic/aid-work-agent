import test from 'node:test'
import assert from 'node:assert/strict'
import koffi from 'koffi'
import { createKoffiApi, sendCtrlChord, sendUnicodeText } from '../dist/index.js'

// Fake the DLLs themselves, exercising INPUT/GUI structures without a desktop or clipboard.
function fixture(t) {
  const calls = []
  const state = { active: 10, focus: 11, root: 10, foreground: 10, sequence: 100, sent: null }
  const functions = {
    GetGUIThreadInfo(thread, info) {
      state.thread = thread
      assert.equal(info.cbSize, 72)
      info.hwndActive = state.active
      info.hwndFocus = state.focus
      info.hwndCaret = 12
      info.rcCaret = { left: 1, top: 2, right: 3, bottom: 20 }
      return !state.unavailable
    },
    GetAncestor(hwnd, flag) { assert.equal(hwnd, 11); assert.equal(flag, 2); return state.root },
    GetForegroundWindow() { return state.foreground },
    GetClipboardSequenceNumber() { return state.sequence },
    GetClipboardOwner() { if (state.changed) state.sequence++; return 13 },
    SendInput(n, inputs, size) {
      assert.equal(size, 40)
      assert.equal(n, inputs.length)
      const bytes = Buffer.alloc(size * n)
      koffi.encode(bytes, 'WniINPUT', inputs, n)
      calls.push(inputs.map((_, i) => {
        const offset = i * size
        assert.equal(bytes.readUInt32LE(offset), 1)
        return [bytes.readUInt16LE(offset + 8), bytes.readUInt16LE(offset + 10), bytes.readUInt32LE(offset + 12)]
      }))
      return state.sent ?? n
    },
  }
  const load = t.mock.method(koffi, 'load', () => ({
    func: signature => functions[/(\w+)\(/.exec(signature)[1]],
  }))
  const api = createKoffiApi()
  assert.ok(load.mock.callCount() >= 3, 'all native bindings must use the fake DLLs')
  return { api, calls, state }
}

test('a single SendInput preserves UTF-16 surrogate pairs and ordinary text', t => {
  const { api, calls } = fixture(t)
  assert.equal(sendUnicodeText(api, 10, 11, '中🐳'), true)
  assert.deepEqual(calls, [[[0, 0x4e2d, 4], [0, 0x4e2d, 6], [0, 0xd83d, 4], [0, 0xd83d, 6],
    [0, 0xdc33, 4], [0, 0xdc33, 6]]])
  assert.equal(sendUnicodeText(api, 10, 11, '🐳'.repeat(64)), true)
  assert.equal(calls[1].length, 256)
  for (const bad of ['', '\t', '\r', '\n', '\u2028', '\u2029', '\u200b', '\ud800', 'x'.repeat(129)]) {
    assert.equal(sendUnicodeText(api, 10, 11, bad), false)
  }
  assert.equal(calls.length, 2)
  assert.equal(sendUnicodeText(api, 10, 11, '🏴\u{e0067}\u{e0062}\u{e0065}\u{e006e}\u{e0067}\u{e007f}'), true,
    'supplementary emoji tags are UTF-16 pairs, not BMP format characters')
})

test('a partial text batch releases only the final down event, never the following character', t => {
  const { api, calls, state } = fixture(t)
  for (state.sent of [0, 1, 2, 3]) {
    calls.length = 0
    assert.equal(sendUnicodeText(api, 10, 11, 'ab'), false)
    assert.deepEqual(calls.slice(1), state.sent % 2 ? [[calls[0][state.sent]]] : [])
  }
})

test('Ctrl chords are one ordered batch and only held keys are released after partial delivery', t => {
  const { api, calls, state } = fixture(t)
  const keys = [[0xa2, 0, 0], [0x41, 0, 0], [0x41, 0, 2], [0xa2, 0, 2]]
  for (state.sent of [0, 1, 2, 3, 4]) {
    calls.length = 0
    assert.equal(sendCtrlChord(api, 10, 11, 0x41), state.sent === 4)
    const release = [[], [[keys[3]]], [[keys[2], keys[3]]], [[keys[3]]], []][state.sent]
    assert.deepEqual(calls, [keys, ...release])
  }
})

test('wrong foreground, focus, root, active window or missing GUI information forbids all keys', t => {
  const { api, calls, state } = fixture(t)
  for (const field of ['foreground', 'focus', 'root', 'active', 'unavailable']) {
    const before = state[field]
    state[field] = 999
    assert.equal(sendUnicodeText(api, 10, 11, 'x'), false)
    assert.equal(sendCtrlChord(api, 10, 11, 0x43), false)
    state[field] = before
  }
  assert.equal(sendCtrlChord(api, 10, 0, 0x43), false)
  assert.equal(sendCtrlChord(api, 10, 11, 0x141), false)
  assert.equal(calls.length, 0)
})

test('caret coordinates belong to the requested GUI thread and a changed clipboard has no stable owner sample', t => {
  const { api, state } = fixture(t)
  assert.deepEqual(api.getGuiThreadInfo(23), { active: 10, focus: 11, caret: 12,
    caretRect: { left: 1, top: 2, right: 3, bottom: 20 } })
  assert.equal(state.thread, 23)
  assert.equal(api.getFocusedWindow(), 11)
  assert.equal(state.thread, 0)
  state.unavailable = true
  assert.equal(api.getGuiThreadInfo(), undefined)
  assert.throws(() => api.getFocusedWindow())
  assert.deepEqual(api.getClipboardState(), { sequence: 100, owner: 13 })
  state.changed = true
  assert.equal(api.getClipboardState(), undefined)
})
