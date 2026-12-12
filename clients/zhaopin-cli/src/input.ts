import { setTimeout as delay } from 'node:timers/promises'
import type { PhysicalInputRequest } from '@aid/win32-native-input'

type Point = Pick<PhysicalInputRequest, 'x' | 'y' | 'cssW' | 'cssH'>
type Click = (request: Point & { cdpPort: number }, signal: AbortSignal, verify: () => Promise<void>) => Promise<void>

const physicalClick: Click = async (request, signal, verifyObservation) => {
  const native = await import('@aid/win32-native-input')
  const api = native.createKoffiApi()
  await native.performPhysicalInput({ api, signal, verifyObservation }, request)
}

// observe 须重新核实原标签和目标控件的命中位置，不能复用旧 DOM 坐标。
type Selection = { account: string; selected: string; target: string; point: Point }
export async function selectJob(cdpPort: number, account: string, job: string,
  observe: () => Promise<Selection>, signal: AbortSignal, click: Click = physicalClick) {
  async function inspect() {
    signal.throwIfAborted()
    const state = await observe()
    if (state.account !== account || state.target !== job) throw Error('TARGET_CHANGED')
    return state
  }
  const original = (await inspect()).selected
  if (original === job) return
  for (let attempt = 0; attempt < 2; attempt++) {
    const { selected, point } = await inspect()
    if (selected === job) return
    if (selected !== original) throw Error('TARGET_CHANGED')
    await click({ x: point.x, y: point.y, cssW: point.cssW, cssH: point.cssH, cdpPort }, signal, async () => {
      const now = await inspect()
      if (now.selected !== original || now.point.x !== point.x || now.point.y !== point.y
        || now.point.cssW !== point.cssW || now.point.cssH !== point.cssH) throw Error('TARGET_CHANGED')
    })
    for (const ms of [0, 150, 300, 600]) {
      if (ms) await delay(ms, undefined, { signal })
      const now = await inspect()
      if (now.selected === job) return
      if (now.selected !== original) throw Error('TARGET_CHANGED')
    }
  }
  throw Error('SELECTION_UNCONFIRMED')
}

type Editor = { key: string; focused: boolean; value: string }

export function validText(text: string) {
  return !!text.trim() && !/[\p{Cc}\u2028\u2029]/u.test(text) && [...text].length <= 500
}

// replace 必须在同一目标上原子核对身份、焦点、草稿为空后设置控件值，不发系统快捷键。
export async function fillEditor(key: string, text: string, observe: () => Promise<Editor>,
  replace: (key: string, text: string) => Promise<void>, signal: AbortSignal) {
  if (!validText(text)) throw Error('INVALID_ARGUMENT')
  async function current() {
    signal.throwIfAborted()
    const state = await observe()
    if (!state.focused || state.key !== key) throw Error('TARGET_CHANGED')
    return state.value
  }
  if (await current()) throw Error('DRAFT_PRESENT')
  for (let attempt = 0; attempt < 2; attempt++) {
    signal.throwIfAborted()
    await replace(key, text)
    for (const ms of [0, 150, 300, 600]) {
      if (ms) await delay(ms, undefined, { signal })
      const value = await current()
      if (value === text) return
      if (value) throw Error('DRAFT_CHANGED')
    }
  }
  throw Error('INPUT_UNCONFIRMED')
}
