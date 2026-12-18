import { accumulateOwnerOffset, classOf, indexedValues, parentMapOf, type DomSnapshot, type ClickPoint } from './domSnapshot.js'
import { viewportOf } from './FilterSetter.js'
import { excludedRecommendationNode } from './RecommendationResultBoundary.js'
import { snapshotNodeVisible } from './SnapshotVisibility.js'
import { createHash } from 'node:crypto'
import { membershipAccountKey } from './MembershipInspector.js'

export interface AgeRangeFilter {
  min?: number
  max?: number | null
}

/** 校验候选人卡片年龄筛选范围（16-80岁整数，max=null 表示不限上限，至少提供一端）。 */
export function validateAgeRangeFilter(age: unknown): string | null {
  if (!age || typeof age !== 'object' || Array.isArray(age)) return 'age 必须是范围对象，如 {"min":25,"max":35} 或 {"min":25,"max":null}'
  const obj = age as Record<string, unknown>
  if (Object.keys(obj).some((k) => !['min', 'max'].includes(k)) || Object.keys(obj).length === 0) {
    return 'age 仅支持 min/max 字段，且至少提供一端'
  }
  const min = obj.min, max = obj.max
  if (min !== undefined && (typeof min !== 'number' || !Number.isInteger(min) || min < 16 || min > 80)) {
    return 'age.min 必须是 16 至 80 的整数'
  }
  if (max !== undefined && max !== null && (typeof max !== 'number' || !Number.isInteger(max) || max < 16 || max > 80)) {
    return 'age.max 必须是 16 至 80 的整数或 null'
  }
  if (typeof min === 'number' && typeof max === 'number' && max < min) {
    return 'age.max 不能小于 age.min'
  }
  return null
}

/** 从候选人列表卡片的 base_info（如 "28岁 | 5年 | 本科"）解析整数年龄；解析不到返回 null。 */
export function parseCandidateAge(cardInfo: CandidateCardInfo | null | undefined): number | null {
  const base = cardInfo?.base_info?.trim()
  if (!base) return null
  for (const part of base.split(/[|｜/·,，]/)) {
    const m = /^(\d{1,2})\s*岁$/.exec(part.trim())
    if (m) return Number(m[1])
  }
  const fallback = /(?:^|\s)(\d{1,2})\s*岁(?:\s|$)/.exec(base)
  return fallback ? Number(fallback[1]) : null
}

/** 判断候选人年龄是否符合年龄筛选条件；未设置筛选时直接返回 true。 */
export function matchesAgeFilter(age: number | null, filter?: AgeRangeFilter): boolean {
  if (!filter) return true
  if (age === null) return false
  if (filter.min !== undefined && age < filter.min) return false
  if (filter.max !== undefined && filter.max !== null && age > filter.max) return false
  return true
}

export const CARD_ACTIVITIES = ['在线', '刚刚活跃', '今日活跃', '3日内活跃', '本周活跃', '本月活跃'] as const

export interface CardFilters {
  age?: AgeRangeFilter
  activity?: string[]
}

export function validateCardFilters(filters: CardFilters): string | null {
  const { age, activity } = filters
  if (activity !== undefined && (!Array.isArray(activity) || !activity.length
    || activity.some(value => !CARD_ACTIVITIES.some(label => label === value)))) {
    return 'activity 必须是非空的卡片活跃度标签数组'
  }
  return age !== undefined ? validateAgeRangeFilter(age) : null
}

export function skippedByCardFilter(card: LoadedCandidate | undefined, filters: CardFilters): 'age' | 'activity' | null {
  if (filters.age && !matchesAgeFilter(parseCandidateAge(card?.cardInfo), filters.age)) return 'age'
  if (filters.activity && (!card?.activity || !filters.activity.includes(card.activity))) return 'activity'
  return null
}

export interface CandidateCardInfo {
  base_info: string | null
  salary: string | null
  expectation: string | null
  work_experience: string[]
  education: string[]
  tags: string[]
  advantage: string | null
}

export interface GreetingTarget {
  name: string
  job: string
  account: string
  avatar: string
  card: string
}

export function avatarDigest(src: string): string | null {
  try {
    const path = new URL(src, 'https://www.zhipin.com').pathname
    return path.length > 1 ? digest(path) : null
  } catch { return null }
}

export interface LoadedCandidate {
  greetingTarget?: GreetingTarget
  name: string
  advantage: string | null
  cardInfo: CandidateCardInfo
  /** 瞬时状态，不能放入 cardInfo 或候选人引用。 */
  activity?: string | null
  /** Opaque identity fingerprint; no position, active status or action label participates. */
  identityDigest: string | null
  scopeDigest?: string | null
  rankedScope?: string | null
  cardKey?: string | null
  excluded: boolean
  documentIndex: number
  buttonText: string | null
  point: ClickPoint | null
  /** Effective frame viewport and sticky list header, in device pixels. */
  top: number
  bottom: number
  left: number
  right: number
  buttonBounds: number[] | null
  /** Same-card name anchor from this snapshot, never a nearby page label. */
  namePoint?: ClickPoint | null
}
const has = (s: DomSnapshot, di: number, ni: number, token: string): boolean => (classOf(s, di, ni) ?? '').split(/\s+/).includes(token)
const rect = (b: number[] | undefined): b is number[] => !!b && b.length === 4 && b.every(Number.isFinite) && b[2]! > 0 && b[3]! > 0
export const normalizeAdvantage = (text: string): string => text.replace(/\s+/gu, ' ').trim()
export const CANDIDATE_REF_TTL_MS = 30 * 60 * 1000

export function candidateReference(c: LoadedCandidate, issuedAt = Date.now()): string | null {
  const digest = c.identityDigest ? createHash('sha256').update(JSON.stringify([issuedAt,c.identityDigest])).digest('hex') : null
  return digest ? `boss-card-v1:${issuedAt}:${digest}` : null
}

export const rankedReference = /^boss-ranked-v1:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}:([a-f0-9]{64}):([a-f0-9]{64})$/
const digest = (value: unknown) => createHash('sha256').update(JSON.stringify(value)).digest('hex')

export function resolveCandidateReference(s: DomSnapshot, name: string, ref: string, now = Date.now()): LoadedCandidate | null {
  const ranked = rankedReference.exec(ref)
  if (ranked) {
    const cards = loadedCandidates(s).filter(c => c.rankedScope === ranked[1] && c.cardKey === ranked[2])
    return cards.length === 1 && !cards[0]!.excluded && cards[0]!.name === name ? cards[0]! : null
  }
  const match = ref.length === 91 ? /^boss-card-v1:(\d{13}):([a-f0-9]{64})$/.exec(ref) : null
  if (!match || Number(match[1]) > now || now - Number(match[1]) > CANDIDATE_REF_TTL_MS) return null
  const cards = loadedCandidates(s).filter(c => c.name === name && !c.excluded && candidateReference(c,Number(match[1])) === ref)
  return cards.length === 1 ? cards[0]! : null
}


/** A child document's size is not its visible owner size. Intersect every owner and overflow clip. */
export function frameViewport(s: DomSnapshot, documentIndex: number): { left: number; right: number; top: number; bottom: number } {
  const vp = viewportOf(s), area = { left: 0, right: vp.width, top: 0, bottom: vp.height }, seen = new Set<number>()
  let current = documentIndex
  const invalid = () => ({ left: 0, right: 0, top: 0, bottom: 0 })
  while (current !== 0) {
    if (seen.has(current)) return invalid()
    seen.add(current)
    const owners: Array<{di: number; node: number}> = []
    s.documents.forEach((d, di) => {
      for (const [node, child] of indexedValues(d.nodes.contentDocumentIndex, 'contentDocumentIndex')) if (child === current) owners.push({di,node})
    })
    if (owners.length !== 1) return invalid()
    const owner = owners[0]!, d = s.documents[owner.di]!, parents = parentMapOf(d)
    const offset = accumulateOwnerOffset(s, owner.di), visited = new Set<number>()
    let node: number | undefined = owner.node
    while (node !== undefined && node >= 0 && !visited.has(node)) {
      visited.add(node)
      const i = d.layout.nodeIndex.indexOf(node), b = d.layout.bounds[i], styles = d.layout.styles?.[i]
      const clipX = node === owner.node || ['hidden','clip','auto','scroll'].includes(s.strings[styles?.[0] ?? -1] ?? '')
      const clipY = node === owner.node || ['hidden','clip','auto','scroll'].includes(s.strings[styles?.[1] ?? -1] ?? '')
      if (clipX || clipY) {
        if (!rect(b) || !snapshotNodeVisible(s,owner.di,node)) return invalid()
        const x = offset.x + b[0]! - (d.scrollOffsetX ?? 0), y = offset.y + b[1]! - (d.scrollOffsetY ?? 0)
        if (clipX) { area.left = Math.max(area.left,x); area.right = Math.min(area.right,x+b[2]!) }
        if (clipY) { area.top = Math.max(area.top,y); area.bottom = Math.min(area.bottom,y+b[3]!) }
      }
      node = parents?.get(node)
    }
    current = owner.di
  }
  return area
}

/** Fresh full-document index; coordinates are never retained between snapshots or invocations. */
export function loadedCandidates(s: DomSnapshot): LoadedCandidate[] {
  const out: LoadedCandidate[] = []
  const account = membershipAccountKey(s)
  s.documents.forEach((d, di) => {
    const parents = parentMapOf(d)
    if (!parents || !d.nodes.attributes || !d.nodes.nodeName) return
    const values = indexedValues(d.nodes.nodeValue, 'nodeValue')
    const children = new Map<number, number[]>()
    for (const [node, parent] of parents) { const siblings = children.get(parent) ?? []; siblings.push(node); children.set(parent, siblings) }
    const tags = new Map(indexedValues(d.nodes.nodeName, 'nodeName'))
    const layout = new Map(d.layout.nodeIndex.map((n, i) => [n, i]))
    const nearestCard = (n: number): number | null => {
      const seen = new Set<number>()
      let current: number | undefined = n
      while (current !== undefined && current >= 0 && !seen.has(current)) {
        seen.add(current)
        if (has(s, di, current, 'card-item')) return current
        current = parents.get(current)
      }
      return null
    }
    const descendants = (anchor: number): number[] => {
      const found: number[] = [], pending = [anchor], seen = new Set<number>()
      while (pending.length) {
        const node = pending.pop()!
        if (seen.has(node)) continue
        seen.add(node)
        if (!snapshotNodeVisible(s,di,node)) continue
        found.push(node); pending.push(...(children.get(node) ?? []).slice().reverse())
      }
      return found
    }
    const nodeValues = new Map(values)
    const textOf = (anchor: number): string => descendants(anchor)
      .map(n => s.strings[nodeValues.get(n) ?? -1] ?? '').map(normalizeAdvantage).filter(Boolean).join(' | ')
    const heads = d.layout.nodeIndex.filter(n => has(s,di,n,'head-wrap') && snapshotNodeVisible(s,di,n))
    const jobs = heads.flatMap(head => descendants(head)).filter(n => {
      const label = parents.get(n), selector = label === undefined ? undefined : parents.get(label)
      return label !== undefined && selector !== undefined && has(s,di,label,'ui-dropmenu-label') && has(s,di,selector,'job-selecter-wrap')
    }).map(n => (s.strings[nodeValues.get(n) ?? -1] ?? '').trim())
      .filter(text => /^.+? _ \S+ .+$/.test(text))
    const scope = account && jobs.length === 1 ? JSON.stringify([account,jobs[0]]) : null
    // Bind only to the actual account, job and visible filter selections, never scroll position.
    const filters = heads.flatMap(descendants).filter(n => has(s,di,n,'recommend-filter'))
    const selectedFilters = filters.flatMap(descendants)
      .filter(n => has(s,di,n,'option') && has(s,di,n,'active') || has(s,di,n,'check-box') && has(s,di,n,'checked'))
      .map(n => [classOf(s,di,n), textOf(n)])
    const rankedScope = scope ? digest([scope, filters.map(textOf), selectedFilters]) : null
    const attributes = new Map(indexedValues(d.nodes.attributes,'attributes'))
    const actions = new Map<number, Array<{ text: string; node: number }>>()
    const advantageSections = new Map<number, string[]>()
    const valueMap = new Map(values)
    for (const [node, v] of values) {
      if (s.strings[v]?.trim() !== '优势' || !snapshotNodeVisible(s,di,node)) continue
      const label = parents.get(node), row = label === undefined ? undefined : parents.get(label)
      if (label === undefined || row === undefined || !has(s,di,label,'label') || !has(s,di,row,'geek-desc')) continue
      const card = nearestCard(row), content = (children.get(row) ?? []).filter((n) => has(s,di,n,'content') && snapshotNodeVisible(s,di,n))
      if (card === null) continue
      const sections = advantageSections.get(card) ?? []
      if (content.length !== 1) { sections.push(''); advantageSections.set(card,sections); continue }
      const pending = [content[0]!], seen = new Set<number>(), texts: string[] = []
      while (pending.length) {
        const child = pending.pop()!
        if (seen.has(child)) continue
        seen.add(child)
        if (!snapshotNodeVisible(s,di,child)) continue
        const value = valueMap.get(child), text = value === undefined ? undefined : s.strings[value]
        if (text) texts.push(text)
        pending.push(...(children.get(child) ?? []).slice().reverse())
      }
      sections.push(normalizeAdvantage(texts.join(''))); advantageSections.set(card,sections)
    }
    for (const [node, v] of values) {
      const text = s.strings[v]?.trim()
      if (text !== '打招呼' && text !== '继续沟通') continue
      // Confirm the native action element; company/experience text is never an action anchor.
      const button = parents.get(node)
      if (button === undefined || s.strings[tags.get(button) ?? -1] !== 'BUTTON') continue
      // The real list replaces btn-greet with btn-continue after sending.
      // Keep the action class tied to its label; unrelated text is never success evidence.
      const actionClass = text === '打招呼'
        ? has(s, di, button, 'btn-greet')
        : has(s, di, button, 'btn-continue') || has(s, di, button, 'btn-greet')
      if (!actionClass) continue
      if (!snapshotNodeVisible(s, di, node)) continue
      const card = nearestCard(node)
      if (card === null) continue
      const list = actions.get(card) ?? []; list.push({ text, node: button }); actions.set(card, list)
    }
    let offset: ClickPoint
    try { offset = accumulateOwnerOffset(s, di) } catch { return }
    const area = frameViewport(s, di), { left, right, bottom } = area
    let top = area.top
    for (const [node, i] of layout) {
      if (!has(s, di, node, 'head-wrap') || !snapshotNodeVisible(s, di, node)) continue
      const b = d.layout.bounds[i], position = s.strings[d.layout.styles?.[i]?.[3] ?? -1]
      if (rect(b) && (position === 'fixed' || position === 'sticky')) top = Math.max(top, offset.y + b[1]! + b[3]! - (d.scrollOffsetY ?? 0))
    }
    const visibleNamePoint = (node: number, parent: number, wrap: number): ClickPoint | null => {
      const text = d.layout.bounds[layout.get(node) ?? -1]
      if (!rect(text)) return null
      const center = (axis: 0 | 1, origin: number, scroll: number) => {
        let start = text[axis]!, end = start + text[axis + 2]!
        for (const owner of [parent, wrap]) {
          const i = layout.get(owner) ?? -1
          const overflow = s.strings[d.layout.styles?.[i]?.[axis] ?? -1]
          if (!['hidden','clip','auto','scroll'].includes(overflow ?? '')) continue
          const box = d.layout.bounds[i]
          if (!box) continue
          start = Math.max(start, box[axis]!)
          end = Math.min(end, box[axis]! + box[axis + 2]!)
        }
        if (start === text[axis] && end === start + text[axis + 2]!) return origin + start + text[axis + 2]! / 2 - scroll
        if (!(end > start)) return null
        const value = origin + (start + end) / 2 - scroll
        // WinMouseClicker rounds the global device point before sending it to native input.
        const rounded = Math.round(value) - origin + scroll
        return rounded >= start && rounded < end ? value : null
      }
      const x = center(0, offset.x, d.scrollOffsetX ?? 0), y = center(1, offset.y, d.scrollOffsetY ?? 0)
      return x === null || y === null ? null : { x, y }
    }
    for (const [node, v] of values) {
      const name = s.strings[v]?.trim(), parent = parents.get(node), wrap = parent === undefined ? undefined : parents.get(parent)
      if (!name || parent === undefined || wrap === undefined || !has(s, di, parent, 'name')
        || !has(s, di, wrap, 'name-wrap') || !snapshotNodeVisible(s, di, node)) continue
      const card = nearestCard(wrap), list = card === null ? undefined : parents.get(card)
      const body = list === undefined ? undefined : parents.get(list), container = body === undefined ? undefined : parents.get(body)
      if (card === null || list === undefined || body === undefined || container === undefined
        || !has(s, di, list, 'card-list') || !has(s, di, body, 'list-body')
        || !has(s, di, container, 'list-wrap') || !has(s, di, container, 'card-list-wrap')) continue
      const action = actions.get(card), selected = action?.length === 1 ? action[0] : undefined
      const b = selected ? d.layout.bounds[layout.get(selected.node) ?? -1] : undefined
      const namePoint = visibleNamePoint(node, parent, wrap)
      const screen = rect(b) ? [offset.x + b[0]! - (d.scrollOffsetX ?? 0), offset.y + b[1]! - (d.scrollOffsetY ?? 0), b[2]!, b[3]!] : null
      const advantages = advantageSections.get(card)
      const advantage = advantages?.length === 1 && advantages[0] ? advantages[0] : null
      const nodes = descendants(card)
      const section = (token: string): string | null => {
        const anchors = nodes.filter(n => has(s,di,n,token))
        return anchors.length === 1 ? textOf(anchors[0]!) || null : null
      }
      const history = (token: string): string[] => nodes.filter(n => has(s,di,n,token))
        .flatMap(anchor => descendants(anchor).filter(n => has(s,di,n,'timeline-item')).map(textOf)).filter(Boolean)
      const cardInfo: CandidateCardInfo = { base_info: section('base-info'), salary: section('salary-wrap'),
        expectation: section('expect-wrap'), work_experience: history('work-exps'), education: history('edu-exps'),
        tags: nodes.filter(n => has(s,di,n,'tag-item')).map(textOf).filter(Boolean), advantage }
      // Use avatar only inside the card, and hash it locally; never return raw URLs or identifiers.
      const avatarSources = nodes.filter(n => s.strings[tags.get(n) ?? -1] === 'IMG' && has(s,di,n,'avatar'))
        .map(n => {
          const attrs = indexedValues(d.nodes.attributes,'attributes').find(([ni])=>ni===n)?.[1] ?? []
          for (let i=0;i<attrs.length;i+=2) if (s.strings[attrs[i]!] === 'src') return s.strings[attrs[i+1]!] ?? ''
          return ''
        }).filter(Boolean)
      const hasDescription = Object.values(cardInfo).some(v => Array.isArray(v) ? v.length > 0 : !!v)
      const identityDigest = scope && hasDescription ? createHash('sha256')
        .update(JSON.stringify({ scope,name,cardInfo,avatarSources })).digest('hex') : null
      const ids = nodes.filter(n => has(s,di,n,'card-inner')).flatMap(n => {
        const attrs = attributes.get(n) ?? []
        for (let i = 0; i < attrs.length; i += 2) {
          if (s.strings[attrs[i]!] === 'data-geekid') return s.strings[attrs[i+1]!] || []
        }
        return []
      })
      const cardKey = rankedScope && ids.length === 1 ? digest([rankedScope,ids[0]]) : null
      // 只看本行实际排版的状态标记。在线是无文本图片，空标签和歧义均视为无法确认。
      const labels = descendants(wrap).filter(n => rect(d.layout.bounds[layout.get(n) ?? -1]))
        .flatMap(n => {
          if (has(s,di,n,'online-marker') && s.strings[tags.get(n) ?? -1] === 'IMG') return ['在线']
          if (has(s,di,n,'active-text')) return [textOf(n)]
          return []
        }).filter(Boolean)
      const activity = labels.length === 1 ? labels[0]! : null
      const avatar = avatarSources.length === 1 ? avatarDigest(avatarSources[0]!) : null
      const job = jobs.length === 1 ? jobs[0]!.split(' _ ')[0]?.trim() : null
      const cardDigest = account && ids.length === 1 ? digest([account,ids[0]]) : identityDigest
      const greetingTarget = account && avatar && job && cardDigest
        ? { name, account, avatar, job, card: cardDigest } : undefined
      out.push({ name, advantage, cardInfo, activity, greetingTarget, identityDigest, cardKey, rankedScope, scopeDigest: scope ? createHash('sha256').update(scope).digest('hex') : null,
        excluded: excludedRecommendationNode(s, di, node), documentIndex: di,
        buttonText: selected?.text ?? null, point: screen ? { x: screen[0]! + screen[2]! / 2, y: screen[1]! + screen[3]! / 2 } : null,
        buttonBounds: screen, namePoint, top, bottom, left, right })
    }
  })
  return out
}

export function candidateOption(c: LoadedCandidate, optionIndex: number): {
  option_index: number; candidate_ref: string | null; card_info: CandidateCardInfo; advantage: string | null
} {
  return { option_index: optionIndex, candidate_ref: candidateReference(c), card_info: c.cardInfo, advantage: c.advantage }
}

/** Even an empty loaded list is authoritative for a historical name-only request. */
export function hasLoadedRecommendationList(s: DomSnapshot): boolean {
  return s.documents.some((d,di) => {
    const parents = parentMapOf(d)
    if (!parents || !d.nodes.attributes) return false
    return d.layout.nodeIndex.some((node) => {
      const body = parents.get(node), wrap = body === undefined ? undefined : parents.get(body)
      return body !== undefined && wrap !== undefined && has(s,di,node,'card-list') && has(s,di,body,'list-body')
        && has(s,di,wrap,'list-wrap') && has(s,di,wrap,'card-list-wrap') && snapshotNodeVisible(s,di,node)
    })
  })
}


export function candidateButtonVisible(c: LoadedCandidate): boolean {
  const b = c.buttonBounds
  return !!b && b[0]! >= c.left && b[0]! + b[2]! <= c.right && b[1]! >= c.top + 8 && b[1]! + b[3]! <= c.bottom - 8
}

/** 同一根 HTML 节点的设备像素与 CSS 像素比，仅在两轴一致且匹配视口时可用。 */
export function rootHtmlScale(s: DomSnapshot) {
  const d = s.documents[0]
  if (!d?.nodes.nodeName || !d.layout.clientRects) return null
  const html = indexedValues(d.nodes.nodeName, 'nodeName').filter(([, v]) => s.strings[v] === 'HTML')
  if (html.length !== 1) return null
  const i = d.layout.nodeIndex.indexOf(html[0]![0]), b = d.layout.bounds[i], css = d.layout.clientRects[i], vp = viewportOf(s)
  if (!rect(b) || !rect(css) || Math.abs(b[0]!) > .01 || Math.abs(b[1]!) > .01
    || Math.abs(css[0]!) > .01 || Math.abs(css[1]!) > .01 || Math.abs(b[2]! - vp.width) > .01
    || Math.abs(b[3]! - vp.height) > .01 || (d.scrollOffsetX ?? 0) !== 0 || (d.scrollOffsetY ?? 0) !== 0) return null
  const sx = b[2]! / css[2]!, sy = b[3]! / css[3]!
  if (!Number.isFinite(sx) || !Number.isFinite(sy) || sx <= 0 || sy <= 0 || Math.abs(sx - sy) > Math.max(sx, sy) * .001) return null
  return { vp, sx, sy }
}

/** Bridge only mouse-wheel input from fresh snapshot device geometry to CDP CSS pixels. */
export function candidateScrollEvent(s: DomSnapshot, deltaY: number): { x: number; y: number; deltaY: number } {
  const scale = rootHtmlScale(s)
  if (!scale || !Number.isFinite(deltaY)) throw new Error('列表缺少有效根 HTML CSS 几何，未发送滚动')
  const { vp, sx, sy } = scale
  return { x: vp.width * .55 / sx, y: vp.height * .65 / sy, deltaY: deltaY / sy }
}
