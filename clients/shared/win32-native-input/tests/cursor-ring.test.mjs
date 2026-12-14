import assert from 'node:assert/strict'
import test from 'node:test'
import koffi from 'koffi'
import { createKoffiApi } from '../dist/index.js'

// Replace every DLL, including GDI. No window is created and no input is sent.
function fixture(t, dpi, failAt) {
  const calls = []
  let pixels
  const functions = {
    GetDpiForWindow: () => dpi,
    CreateWindowExW: () => 101,
    CreateCompatibleDC: () => 102,
    CreateDIBSection(dc, header, usage, bits) {
      const size = header.readInt32LE(4)
      assert.equal(header.readInt32LE(8), -size)
      assert.equal(header.readUInt16LE(14), 32)
      bits[0] = pixels = Buffer.alloc(size * size * 4)
      return 103
    },
    SelectObject: () => 104,
  }
  t.mock.method(koffi, 'load', () => ({
    func: signature => (...args) => {
      const name = /(\w+)\(/.exec(signature)[1]
      calls.push([name, ...args])
      return name === failAt ? 0 : functions[name]?.(...args) ?? 1
    },
  }))
  return { api: createKoffiApi(), calls, get pixels() { return pixels } }
}

for (const dpi of [96, 192]) {
  test(`指针环 ${dpi} DPI：中心与四角透明、黄圈深边、物理点居中且无激活`, t => {
    const f = fixture(t, dpi)
    const ring = f.api.createCursorRing(99)
    ring.move(-800, 500)
    ring.move(400, 600)
    ring.close()
    ring.close()
    const calls = name => f.calls.filter(c => c[0] === name)
    assert.deepEqual(calls('GetDpiForWindow'), [['GetDpiForWindow', 99]])
    const style = calls('CreateWindowExW')[0][1]
    const required = 0x80000 | 0x20 | 0x08000000 | 0x80
    assert.equal(style & required, required)
    const size = Math.sqrt(f.pixels.length / 4), center = (size - 1) / 2
    assert.equal(center, 24 * dpi / 96)
    const pixel = (x, y = center) => [...f.pixels.subarray(4 * (size * y + x), 4 * (size * y + x + 1))]
    assert.equal(pixel(center)[3], 0)
    assert.equal(pixel(0, 0)[3], 0)
    const colors = Array.from({ length: center }, (_, x) => pixel(x))
    const yellow = colors.findIndex(([b, g, r, a]) => b < 60 && g > 205 && r > 245 && a === 255)
    const dark = ([b, g, r, a]) => Math.max(b, g, r) < 70 && a === 255
    assert.ok(yellow > 0 && colors.slice(0, yellow).some(dark) && colors.slice(yellow).some(dark))
    assert.equal(calls('UpdateLayeredWindow').length, 1)
    assert.deepEqual(calls('SetWindowPos').map(([, , , x, y, , , flags]) => [x + center, y + center, flags & 0x50]),
      [[-800, 500, 0x50], [400, 600, 0x50]])
    assert.deepEqual(calls('DestroyWindow'), [['DestroyWindow', 101]])
    assert.deepEqual(calls('DeleteDC'), [['DeleteDC', 102]])
    assert.deepEqual(calls('DeleteObject'), [['DeleteObject', 103]])
    assert.deepEqual(calls('SelectObject').at(-1), ['SelectObject', 102, 104])
  })
}

for (const failure of ['CreateCompatibleDC', 'CreateDIBSection', 'SelectObject', 'UpdateLayeredWindow']) {
  test(`指针环部分创建失败时释放已分配资源：${failure}`, t => {
    const f = fixture(t, 144, failure)
    assert.throws(() => f.api.createCursorRing(99))
    const count = name => f.calls.filter(c => c[0] === name).length
    assert.equal(count('DestroyWindow'), 1)
    assert.equal(count('DeleteDC'), failure === 'CreateCompatibleDC' ? 0 : 1)
    assert.equal(count('DeleteObject'), ['SelectObject', 'UpdateLayeredWindow'].includes(failure) ? 1 : 0)
  })
}
