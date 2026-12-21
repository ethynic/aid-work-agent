import type { DomSnapshot } from '../src/main/boss/domSnapshot.js'
import { buildChatSnapshot } from './chatReadFixture.js'

export const cityLabel = '仅推荐期望城市为本城市的牛人'

/** 保留已有列表与面板，补推荐页工具栏。收起时城市面板仍在 DOM，只有入口有布局。 */
export function withCity(snapshot: DomSnapshot = buildChatSnapshot([]), options: {
  open?: boolean; checked?: boolean; job?: string; duplicate?: boolean; filter?: boolean; filterX?: number; documentIndex?: number; x?: number; y?: number
} = {}): DomSnapshot {
  const { open = false, checked = true, job = '开发 _ 苏州  5-6K', filter = true, documentIndex = 0, x = 600, y = 20 } = options
  const s = structuredClone(snapshot), d = s.documents[documentIndex]!, n = d.nodes
  if (!Array.isArray(n.nodeValue)) n.nodeValue.index = [...n.nodeValue.index]
  const values = Array.isArray(n.nodeValue) ? n.nodeValue : n.nodeValue.value
  const str = (v: string) => s.strings.push(v) - 1
  const tags = n.nodeName = Array.from(values, (_, i) => (Array.isArray(n.nodeName) ? n.nodeName : n.nodeName?.value)?.[i] ?? -1)
  const parents = (n.parentIndex ??= values.map(() => 0)) as number[]
  const attrs = (n.attributes ??= values.map(() => [])) as number[][]
  const add = (parent: number, tag: string, cls = '', text = '', bounds?: number[]) => {
    const i = values.length
    if (!Array.isArray(n.nodeValue)) n.nodeValue.index.push(i)
    values.push(text ? str(text) : -1)
    parents[i] = parent
    tags[i] = str(tag)
    attrs[i] = cls ? [str('class'), str(cls)] : []
    if (bounds) {
      d.layout.nodeIndex.push(i)
      d.layout.bounds.push(bounds)
    }
    return i
  }
  if (job) add(0, '#text', '', job, [300, y, 200, 20])
  if (filter) add(0, '#text', '', '筛选', [options.filterX ?? (documentIndex ? 710 : 800), y, 60, 20])
  const wrap = add(0, 'DIV', open ? 'trade-entry-warp isShwoTradeList' : 'trade-entry-warp')
  const entry = add(wrap, 'DIV', 'trade-entry')
  add(add(entry, 'SPAN', 'city-or-area-name'), '#text', '', checked ? '仅看苏州' : '苏州', [x, y, 80, 20])
  const area = add(wrap, 'DIV', 'check-area-warp')
  const bottom = add(area, 'DIV', 'check-area-bottom')
  const left = add(bottom, 'DIV', 'check-area-bottom-left')
  const right = add(bottom, 'DIV', 'check-area-bottom-right')
  const inputChecked = { index: [] as number[] }
  n.inputChecked = inputChecked
  const checkbox = (parent: number, label: string, selected: boolean, y: number) => {
    const box = add(parent, 'LABEL', 'checkbox my-checkbox' + (selected ? ' checked' : ''))
    const input = add(add(box, 'SPAN', 'checkbox-shape'), 'INPUT', 'checkbox-input')
    attrs[input]!.push(str('type'), str('checkbox'))
    if (selected) inputChecked.index.push(input)
    add(add(box, 'SPAN', 'checkbox-text'), '#text', '', label, open ? [300, y, 200, 20] : undefined)
  }
  checkbox(area, '不限', true, 200)
  checkbox(left, cityLabel, checked, 300)
  if (options.duplicate) checkbox(left, cityLabel, checked, 330)
  add(add(right, 'BUTTON', 'btn clear-btn'), '#text', '', '清除', open ? [600, 300, 80, 20] : undefined)
  add(add(right, 'BUTTON', 'btn confirm-btn'), '#text', '', '确认', open ? [700, 300, 80, 20] : undefined)
  return s
}

/** 旧列表夹具只在左上角放了一个筛选占位符，补成完整的职位工具栏。 */
export function withListCity(snap: DomSnapshot): DomSnapshot {
  const d = snap.documents[0]!
  if (!Array.isArray(d.nodes.nodeValue)) return withCity(snap)
  const filter = d.nodes.nodeValue.findIndex(v => snap.strings[v] === '筛选')
  if (filter < 0) return snap
  d.layout.bounds[d.layout.nodeIndex.indexOf(filter)] = [800, 20, 60, 20]
  return withCity(snap, { filter: false })
}

export function withLoadedCity(snap: DomSnapshot): DomSnapshot {
  return snap.documents[1] ? withCity(snap, { job: '', documentIndex: 1, y: (snap.documents[1].scrollOffsetY ?? 0) + 20 }) : snap
}
