import koffi, { type LibraryHandle } from 'koffi'
import type { CursorRing } from '../types.js'

// 亮黄描边的内外两侧均留深色轮廓。分层窗口要求预乘 alpha 的 BGRA，中心完全透明。
function ringPixels(center: number): Buffer {
  const side = center * 2 + 1, scale = center / 24
  const pixels = Buffer.alloc(side * side * 4)
  const coverage = (distance: number) => Math.max(0, Math.min(1, distance + 0.5))
  for (let y = 0; y < side; y++) {
    for (let x = 0; x < side; x++) {
      const distance = Math.abs(Math.hypot(x - center, y - center) - 19 * scale)
      const alpha = coverage(4 * scale - distance)
      if (!alpha) continue
      const yellow = coverage(2 * scale - distance)
      const offset = (y * side + x) * 4
      pixels[offset] = Math.round((36 - 24 * yellow) * alpha)
      pixels[offset + 1] = Math.round((27 + 201 * yellow) * alpha)
      pixels[offset + 2] = Math.round((24 + 231 * yellow) * alpha)
      pixels[offset + 3] = Math.round(255 * alpha)
    }
  }
  return pixels
}

/** 鼠标阶段才加载。系统 STATIC 窗口仅保存一次上传的图层，不注册回调或修改系统光标。 */
export function bindCursorRing(user32: LibraryHandle) {
  const gdi = koffi.load('gdi32.dll')
  const getDpi = user32.func('uint32 __stdcall GetDpiForWindow(intptr)')
  const createWindow = user32.func('intptr __stdcall CreateWindowExW(uint32, str16, str16, uint32, int, int, int, int, intptr, intptr, intptr, void *)')
  const destroyWindow = user32.func('int __stdcall DestroyWindow(intptr)')
  const setWindowPos = user32.func('int __stdcall SetWindowPos(intptr, intptr, int, int, int, int, uint32)')
  const updateLayer = user32.func('int __stdcall UpdateLayeredWindow(intptr, intptr, void *, void *, intptr, void *, uint32, void *, uint32)')
  const createDC = gdi.func('intptr __stdcall CreateCompatibleDC(intptr)')
  const deleteDC = gdi.func('int __stdcall DeleteDC(intptr)')
  const createDib = gdi.func('intptr __stdcall CreateDIBSection(intptr, void *, uint32, _Out_ void **, intptr, uint32)')
  const select = gdi.func('intptr __stdcall SelectObject(intptr, intptr)')
  const deleteObject = gdi.func('int __stdcall DeleteObject(intptr)')

  function upload(hwnd: number, center: number) {
    const side = center * 2 + 1
    const header = Buffer.alloc(40) // BITMAPINFOHEADER, top-down 32bpp BI_RGB
    header.writeUInt32LE(header.length, 0)
    header.writeInt32LE(side, 4)
    header.writeInt32LE(-side, 8)
    header.writeUInt16LE(1, 12)
    header.writeUInt16LE(32, 14)
    const dc = createDC(0)
    if (!dc) throw new Error('CreateCompatibleDC failed')
    let bitmap = 0, previous = 0
    try {
      const bits = [null]
      bitmap = createDib(dc, header, 0, bits, 0, 0)
      if (!bitmap || !bits[0]) throw new Error('CreateDIBSection failed')
      const pixels = ringPixels(center)
      koffi.encode(bits[0], 'uint8_t', pixels, pixels.length)
      previous = select(dc, bitmap)
      if (!previous) throw new Error('SelectObject failed')
      const size = new Int32Array([side, side]), origin = new Int32Array(2)
      const blend = Buffer.from([0, 0, 255, 1]) // AC_SRC_OVER, AC_SRC_ALPHA
      if (!updateLayer(hwnd, 0, null, size, dc, origin, 0, blend, 2)) throw new Error('UpdateLayeredWindow failed')
    } finally {
      if (previous) select(dc, previous)
      if (bitmap) deleteObject(bitmap)
      deleteDC(dc)
    }
  }

  return (target: number): CursorRing => {
    const center = Math.round(24 * (getDpi(target) || 96) / 96)
    const side = center * 2 + 1
    // WS_EX_LAYERED | TRANSPARENT | NOACTIVATE | TOOLWINDOW，WS_POPUP | WS_DISABLED。
    const style = 0x80000 | 0x20 | 0x08000000 | 0x80
    const hwnd = createWindow(style, 'STATIC', '', 0x88000000, 0, 0, side, side, 0, 0, 0, null)
    if (!hwnd) throw new Error('CreateWindowExW failed')
    try {
      upload(hwnd, center)
    } catch (error) {
      destroyWindow(hwnd)
      throw error
    }
    let closed = false
    return {
      move(x, y) {
        // HWND_TOPMOST + SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOSIZE
        if (!closed && !setWindowPos(hwnd, -1, x - center, y - center, 0, 0, 0x51)) throw new Error('SetWindowPos failed')
      },
      close() {
        if (!closed) destroyWindow(hwnd)
        closed = true
      },
    }
  }
}
