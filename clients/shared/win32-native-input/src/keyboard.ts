import type { NativeApi, Rect } from './types.js'

type Key = { wVk: number; wScan: number; dwFlags: number }

/** Additive interface: existing NativeApi implementations do not need keyboard or clipboard access. */
export interface KeyboardApi extends Pick<NativeApi, 'getForegroundWindow' | 'getAncestor'> {
  /** Thread 0 is the foreground thread. caretRect uses the caret window's client coordinates. */
  getGuiThreadInfo(threadId?: number): { active: number; focus: number; caret: number; caretRect: Rect } | undefined
  getClipboardState(): { sequence: number; owner: number } | undefined
  sendKeyInputs(keys: Key[]): number
}

const KEY_UP = 0x0002
const UNICODE = 0x0004
const LEFT_CONTROL = 0xa2

function focused(api: KeyboardApi, main: number, focus: number): boolean {
  if (!main || !focus) return false
  const info = api.getGuiThreadInfo()
  return info?.active === main && info.focus === focus &&
    api.getAncestor(focus, 2) === main && api.getForegroundWindow() === main
}

/** True means queued, not confirmed. The caller still needs to verify the entire editor value. */
export function sendUnicodeText(api: KeyboardApi, main: number, focus: number, text: string): boolean {
  if (!text || text.length > 128 || /[\p{Cc}\p{Cs}\u2028\u2029]/u.test(text)) return false
  const keys: Key[] = []
  for (let i = 0; i < text.length; i++) {
    // Check BMP format controls by code unit so supplementary emoji tags remain intact.
    if (/\p{Cf}/u.test(text[i]!)) return false
    const wScan = text.charCodeAt(i)
    keys.push({ wVk: 0, wScan, dwFlags: UNICODE }, { wVk: 0, wScan, dwFlags: UNICODE | KEY_UP })
  }
  if (!focused(api, main, focus)) return false
  const sent = api.sendKeyInputs(keys)
  if (sent % 2 === 1) api.sendKeyInputs([keys[sent]!])
  return sent === keys.length
}

/** A partial chord may already have taken effect. Release held keys only and report failure. */
export function sendCtrlChord(api: KeyboardApi, main: number, focus: number, vk: number): boolean {
  if (!Number.isInteger(vk) || vk < 1 || vk > 0xfe) return false
  const ctrl = { wVk: LEFT_CONTROL, wScan: 0, dwFlags: 0 }
  const key = { wVk: vk, wScan: 0, dwFlags: 0 }
  const keyUp = { ...key, dwFlags: KEY_UP }
  const ctrlUp = { ...ctrl, dwFlags: KEY_UP }
  if (!focused(api, main, focus)) return false
  const sent = api.sendKeyInputs([ctrl, key, keyUp, ctrlUp])
  if (sent > 0 && sent < 4) api.sendKeyInputs(sent === 2 ? [keyUp, ctrlUp] : [ctrlUp])
  return sent === 4
}
