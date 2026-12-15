import { CancelledError, CodedOperationError } from '../operations/types.js'
import type { BossSession } from '../operations/bossContext.js'
import { classOf, indexedValues, isDescendantOf, parentMapOf, type DomSnapshot } from './domSnapshot.js'
import { snapshotNodeVisible } from './SnapshotVisibility.js'
import { FilterSetter, FILTER_SNAPSHOT_OPTIONS, viewportOf } from './FilterSetter.js'
import { JobSwitcher, FILTER_BUTTON_PATTERN } from './JobSwitcher.js'
import { attrsOf, membershipAccountKey } from './MembershipInspector.js'
import { assertNotBossLoginPage, isBossPage } from './PageNavigator.js'

const LABEL = '仅推荐期望城市为本城市的牛人'
type CityDeps = Pick<BossSession, 'snapshot' | 'click' | 'getUrl'> & {
  signal?: AbortSignal
  sleep?(ms: number): Promise<void>
}

function invalid(reason: string): never {
  throw new CodedOperationError('UI_CHANGED', '无法核验本城市期望筛选：' + reason)
}

function inspect(snap: DomSnapshot, deps: CityDeps) {
  const box = new JobSwitcher(deps).locateJobBox(snap)
  const di = box.documentIndex
  if (di === undefined || !box.name || !box.city || !box.point || box.nodeIndex === null
    || !snapshotNodeVisible(snap, di, box.nodeIndex)) return invalid('未找到唯一可见的当前职位')
  const doc = snap.documents[di]!, parents = parentMapOf(doc)
  if (!parents || !doc.nodes.nodeName) return invalid('城市控件结构不可读')
  const tags = new Map(indexedValues(doc.nodes.nodeName, 'nodeName'))
  const texts = indexedValues(doc.nodes.nodeValue, 'nodeValue')
  const has = (node: number, cls: string) => classOf(snap, di, node)?.split(/\s+/).includes(cls)
  const parent = (node: number) => parents.get(node) ?? -1
  const tag = (node: number) => snap.strings[tags.get(node) ?? -1]
  const inside = (node: number, root: number) => root >= 0 && isDescendantOf(doc, node, root)
  const entryTexts = new Set(texts.filter(([node, value]) => value >= 0 && has(parent(node), 'city-or-area-name'))
    .map(([, value]) => snap.strings[value]!.trim()))
  const filter = new FilterSetter(deps)
  const visible = filter.viewportTextHits(snap, t => entryTexts.has(t) || FILTER_BUTTON_PATTERN.test(t) || t === LABEL || t === '确认')
  const hits = visible.filter(h => h.documentIndex === di)
  const point = (hit: typeof hits[number]) => filter.toGlobalPoint(snap, hit)
  const buttons = visible.filter(h => FILTER_BUTTON_PATTERN.test(h.text))
  const entries = hits.filter(h => h.text && has(parent(h.nodeIndex), 'city-or-area-name'))
  if (buttons.length !== 1 || buttons[0]!.documentIndex !== di || entries.length !== 1) return invalid('城市入口或筛选按钮不唯一')
  const entry = entries[0]!, trigger = point(entry)
  if (trigger.x <= box.point.x || trigger.x >= point(buttons[0]!).x || Math.abs(trigger.y - box.point.y) > 24) {
    return invalid('城市入口不在当前职位和筛选按钮之间')
  }
  const wraps = [...parents.keys()].filter(n => has(n, 'trade-entry-warp') && inside(entry.nodeIndex, n))
  if (wraps.length !== 1) return invalid('城市面板归属不明')
  const wrap = wraps[0]!, open = !!has(wrap, 'isShwoTradeList')
  // 收起时面板没有布局，仍能从同一入口的原生 inputChecked 和 LABEL 交叉核验。
  const labels = texts.filter(([n, v]) => snap.strings[v]?.trim() === LABEL && inside(n, wrap))
  if (labels.length !== 1) return invalid('期望城市选项缺失或重复')
  const text = labels[0]![0], label = parent(parent(text)), left = parent(label), bottom = parent(left)
  if (tag(label) !== 'LABEL' || !has(left, 'check-area-bottom-left') || !has(bottom, 'check-area-bottom')) {
    return invalid('无法确定城市面板底部的复选框')
  }
  const inputs = [...tags.keys()].filter(n => tag(n) === 'INPUT' && inside(n, label))
  const input = inputs[0], checkedNodes = doc.nodes.inputChecked?.index
  if (inputs.length !== 1 || input === undefined || attrsOf(snap, input, di).get('type') !== 'checkbox'
    || !Array.isArray(checkedNodes)) return invalid('原生复选框状态不可读')
  const checked = checkedNodes.includes(input)
  if (checked !== !!has(label, 'checked') || (!checked && entry.text.startsWith('仅看'))) return invalid('选中状态冲突')
  const option = hits.find(h => h.nodeIndex === text)
  const confirms = hits.filter(h => h.text === '确认' && inside(h.nodeIndex, bottom)
    && tag(parent(h.nodeIndex)) === 'BUTTON' && has(parent(h.nodeIndex), 'confirm-btn'))
  if (open && (!option || confirms.length !== 1)) return invalid('城市面板未能唯一定位可见选项和确认按钮')
  if (!open && (option || confirms.length)) return invalid('城市面板尚未收起')
  return { snap, job: box.name, city: box.city, account: membershipAccountKey(snap), open, checked, trigger,
    option: option && point(option), confirm: confirms[0] && point(confirms[0]) }
}

/** 已建立的候选人范围只核对、不刷新。每次输入后重新定位，不重放勾选或确认。 */
export async function ensureExpectedCity(deps: CityDeps, expectedJob?: string, opts: {
  initial?: DomSnapshot; city?: string; account?: string | null; verifyOnly?: boolean
} = {}): Promise<DomSnapshot> {
  const checkCancelled = () => { if (deps.signal?.aborted) throw new CancelledError() }
  const read = async (initial?: DomSnapshot) => {
    checkCancelled()
    const snap = initial ?? await deps.snapshot(FILTER_SNAPSHOT_OPTIONS)
    const url = await deps.getUrl()
    assertNotBossLoginPage(url)
    if (!isBossPage(url, 'recommend')) throw new CodedOperationError('WRONG_PAGE', '城市筛选需要在推荐牛人页执行')
    checkCancelled()
    return inspect(snap, deps)
  }
  let state = await read(opts.initial)
  const { job, city, account } = state
  if ((expectedJob && job !== expectedJob) || (opts.city && city !== opts.city) || (opts.account && account !== opts.account)) {
    return invalid('账号、职位或城市已变化')
  }
  if (!state.open && state.checked) return state.snap
  if (opts.verifyOnly) return invalid('原列表的城市条件未选中或尚未确认，请恢复原条件再续筛')
  const sleep = deps.sleep ?? ((ms: number) => new Promise<void>(r => setTimeout(r, ms)))
  const clickAndWait = async (point: typeof state.trigger, done: (s: typeof state) => boolean, failure: string) => {
    checkCancelled()
    await deps.click(point, viewportOf(state.snap))
    for (let i = 0; i < 8; i++) {
      checkCancelled()
      await sleep(250)
      state = await read()
      if (state.job !== job || state.city !== city || (account && state.account !== account)) return invalid('账号、职位或城市已变化')
      if (done(state)) return
    }
    invalid(failure)
  }
  if (!state.open) await clickAndWait(state.trigger, s => s.open, '城市面板未展开')
  if (!state.checked) await clickAndWait(state.option!, s => s.open && s.checked, '勾选未生效，未重复点击')
  await clickAndWait(state.confirm!, s => !s.open && s.checked, '未确认城市条件生效')
  return state.snap
}
