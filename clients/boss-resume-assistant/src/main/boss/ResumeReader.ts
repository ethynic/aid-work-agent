/**
 * 候选人在线简历读取执行器（设计文档 §10.8，CLI resume-detail 命令 / boss_resume_detail tool）。
 *
 * 推荐牛人页点开候选人后，简历详情渲染在 /web/frame/c-resume/ iframe 内的一个 <CANVAS> 上
 * （WASM fillText 画像素），DOM/Shadow DOM/DOMSnapshot 任何手段都读不到文字（真机 2026-08-14
 * 实证：captureShadowTrees、DOM.getDocument pierce 全 0 命中）。因此链路是：
 *   Win32 滚轮回顶 → 分段整页截图（每段向下滚 5 格）→ 相邻段重叠像素对齐拼接 → 返回拼接长图。
 * 文本识别在云端（GLM-5.3-Flash 多模态，2026-09-17 去 OCR 化）：客户端整条本地 OCR 链路
 * （RapidOCR 主引擎 / WinRT 兜底 / ocr-python 捆绑包）已下线——本地 OCR 在大量客户机报
 * DLL/DirectML 环境错误，是简历链路最大的不稳定源，云端识别质量更高且零本地依赖。
 *
 * 真机校准（2026-08-14，窗口 1249x1277，简历总高 3062、canvas 727x1237，3 段覆盖全文）：
 *
 * ⚠️ 坐标系大坑（本项目最重要的坑之一）：Page.captureScreenshot 无 clip 整页截图的输出就是
 * **device px，与 DOMSnapshot bounds 同一坐标系**（真机实证：整页 1249x1277 = viewport bounds）。
 * 截图后按 device 坐标直接裁剪，**绝不做 DPI 换算**——曾按 ÷1.5 换算导致右侧截掉一半内容。
 * DPI 缩放只在「device px → 屏幕物理像素」一步发生（native 输入用 GetWindowRect 比例换算），
 * 本执行器内不出现。
 *
 * 为什么滚动走 Win32 而不是 CDP（真机实证）：BOSS 风控拦截合成事件——CDP
 * Input.dispatchMouseEvent mouseWheel + 键盘 PageDown/ArrowDown/Space 全部无效（canvas
 * scrollOffsetY 纹丝不动），只有 Win32 mouse_event(MOUSEEVENTF_WHEEL) 真实滚轮有效。
 *
 * 为什么到底检测用「文件字节大小 + 像素确认 + 双重确认」而不是 scrollOffset：canvas 是 WASM
 * 虚拟滚动，DOMSnapshot 的 scrollOffsetY 恒为 0 不变，滚动时 canvas 整体重绘对应内容——不能靠
 * scrollOffset 判断滚动/到底。P0 用「相邻两段整页 PNG 字节数差 < 200 即到底」，但 2026-09-02 真机
 * 发现假到底：滚动被吞（Win32 滚轮事件偶发失效，重试即成功）或 canvas 懒加载未跟上时相邻截图也
 * 相同 ≠ 真到底，两份真机简历都在 3-4 段处被误判、底部「专业技能」被切半。P1 加固为三层：
 *   ① 字节差 ≥ BOTTOM_SIZE_EPSILON → 仅当画布原始像素完全一致才判相同，排除画布外变化；
 *   ② 字节差 < epsilon → sameView 裁剪 canvas 区域做容差比对；
 *   ③ 像素相同不立即判到底——再滚一次、等更久（懒加载留时间）再截一张，仍相同才确认到底
 *     （连续两次相同），否则说明上次滚动被吞，把确认截图入列继续。
 *
 * 拼接对齐为什么用颜色距离容差：canvas WASM 重绘有亚像素差异，严格像素相等永远 ~20% 不匹配，
 * 必须用 |dR|+|dG|+|dB|>60 视为不匹配找重叠最小的对齐（实现见 scripts/cv-stitch.ps1，降采样加速）。
 * 每个接缝输出 overlapNN/mis，mis 大 = 接缝错位（内容重复/缺失）→ suspectSeams 元信息警告
 * （存库拼接图质量仍有意义，云端据此可提示人工核对）。
 *
 * fail-loud：找不到大尺寸 CANVAS、0 段都抛 ResumeReadError，绝不返回半成品；
 * 打满 MAX_SEGMENTS 段仍未到底时不报错但置 bottomReached=false，由调用方显式警告可能截断。
 */
import { randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import {
  type DomSnapshot,
  accumulateOwnerOffset,
  indexedValues,
  classOf,
  isDescendantOf,
  parentMapOf,
} from './domSnapshot.js'
import { viewportOf, FILTER_SNAPSHOT_OPTIONS } from './FilterSetter.js'
import { snapshotNodeVisible } from './SnapshotVisibility.js'
import { frameViewport } from './LoadedCandidateNavigation.js'
import { cropRect, decodePng } from './imageOps.js'
import { jitter, type DelayRange } from './timing.js'
import { CancelledError } from '../operations/types.js'

export class ResumeReadError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ResumeReadError'
  }
}

/** A page obstruction needs shared recovery, not per-resume skip/cleanup. */
export class ResumeObstructedError extends ResumeReadError {}

export interface ResumeReadDeps {
  /** 采集 fresh DOMSnapshot（定位简历 canvas） */
  snapshot(): Promise<DomSnapshot>
  /** 无 clip 整页截图（PNG 字节，device px，与 DOMSnapshot bounds 同坐标系） */
  captureFullpage(): Promise<Buffer>
  /** Win32 滚轮（真实实现经 WinMouseClicker.wheel 走 native FFI；deltaY<0 向下，单位=格×120） */
  wheel(deltaY: number, notches: number): Promise<void>
  /** 相邻段字节差 < BOTTOM_SIZE_EPSILON 时，按画布区域容差比对 */
  sameView(a: string, b: string): Promise<boolean>
  /** 大字节差时提取画布原始 RGBA，默认从整页 PNG 按设备坐标裁剪 */
  canvasPixels?(buf: Buffer, rect: DeviceRect): Buffer
  /** 裁剪 + 重叠对齐 + 垂直拼接（真实实现调 scripts/cv-stitch.ps1） */
  stitch(
    parts: string[],
    rect: { x: number; y: number; w: number; h: number },
    outFile: string,
  ): Promise<{ width: number; height: number; overlaps: number[]; seamMis: number[] }>
  /** 协作式取消信号：入口与分段循环（含到底确认路径）检查，触发即抛 CancelledError */
  signal?: AbortSignal
  /** 阶段进度回调（operation 层转发 ctx.progress；可选，测试省略） */
  onProgress?: (stage: 'stitch', info: { segments: number }) => void
  /** 可注入 sleep（测试） */
  sleep?(ms: number): Promise<void>
}

export interface ResumeReadResult {
  /** 分段截图段数 */
  segments: number
  /** 是否确认滚到了简历底部（字节差 + 像素级 + 连续两次相同）。false = 打满上限仍未到底，内容可能截断 */
  bottomReached: boolean
  /** 拼接图宽（device px） */
  width: number
  /** 拼接图高（device px） */
  height: number
  /** 拼接长图 PNG 字节（返回给调用方做 base64 入库；临时文件在 finally 已清理）。
   *  文本识别在云端（多模态模型读这张图），客户端不产出文本 */
  imageBuffer: Buffer
  /** 每接缝错配率（cv-stitch.ps1 输出 mis=，按接缝顺序） */
  seamMis: number[]
  /** 可疑接缝序号（1-based）：mis > SEAM_MIS_SUSPECT 的接缝，非空时调用方应警告人工核对 */
  suspectSeams: number[]
}

/** 回顶总预算。分组上滚后画面有变化时，补足余量再取首段。 */
export const SCROLL_TOP_NOTCHES = 50
const TOP_PROBE_NOTCHES = 5
const TOP_CONFIRM_DELAY = 1000
/** 回顶后等 canvas 重绘稳定（ms）。2026-11-10 提速 Phase 1：定值 1500 → 区间 {500,600} 随机抖动
 *  （固定间隔是可被识别的机器人特征，区间随机化拟人；重绘实测 ~500ms 内完成，500 保底不截早图） */
export const SCROLL_TOP_SETTLE_DELAY: DelayRange = { min: 500, max: 600 }
/**
 * 每段向下滚 5 格（-120×5）：真机校准 2026-09-02（黄钰鑫简历）——旧值 8 格 ≈ 1000px 接近整视口
 * （canvas ~1230px），wheel 惯性/累积时不时会跃过整整一个视口 → 相邻段**零重叠** → cv-stitch 在
 * 空白区滑到假对齐（mis~0.21，密文区真对齐是 0.03）。5 格 ≈ 625px 保证 ≥~50% 重叠，
 * 代价是段数增多（~3662px 简历 4 段→约 6-7 段，每段 +~1.2s）。
 */
export const SEGMENT_WHEEL_NOTCHES = 5
/** 滚动后等 canvas WASM 重绘（ms）。太早截图会拿到上一段内容。2026-11-10 提速 Phase 1：
 *  定值 900 → 区间 {500,600} 随机抖动（固定间隔是机器人特征，拟人化；重绘下限经真机 ~500ms 校准） */
export const SEGMENT_REPAINT_DELAY: DelayRange = { min: 500, max: 600 }
/** 整页 PNG 字节差低于阈值时允许容差比对，其余只认画布原始像素全等 */
export const BOTTOM_SIZE_EPSILON = 200
/** 到底确认路径的额外等待（ms）：比常规重绘等待更久，给 canvas 懒加载留时间（假到底主因之一）。
 *  2026-11-10 提速 Phase 1：1800 → 1000（保持定值语义不变——确认路径判到底必须稳，
 *  不做随机化，避免到底误判；懒加载窗口实测 1000ms 足够） */
export const BOTTOM_CONFIRM_DELAY = 1000
/** 分段数上限（防护：异常页面无限不重复时终止）。P1 2026-09-02 从 12 提到 16：假到底修复后
 *  （滚动被吞不再被误判到底），单份简历实际段数会比 P0 观测值更多 */
export const MAX_SEGMENTS = 16
/** 总截图次数安全上限（含到底确认路径的额外截图）：防「确认截图永远不同」等异常页死循环 */
export const MAX_CAPTURES = 2 * MAX_SEGMENTS + 8
/** 接缝错配率可疑阈值：mis > 0.35 的接缝进 suspectSeams（cv-stitch 真机正常接缝 mis ≤ ~0.15） */
export const SEAM_MIS_SUSPECT = 0.35
/** 简历 canvas 最小尺寸（**随视口自适应**，不再写死固定像素）。
 *  职责：把几十像素的图标 canvas 与简历详情画布区分开。画布尺寸随窗口自适应
 *  （参考机 760×572~1264，占视口宽 ~61%/高 ~45%+；小屏笔记本同比例缩小），固定值
 *  无法覆盖不同分辨率——历史两次踩坑：固定 600 误杀 572 高真实画布（2026-08-18），
 *  固定 400 对小屏笔记本偏高（2026-09-11 客户机）。规则：宽/高各 ≥ 视口对应边 ×25%，
 *  另设 200px 绝对下限防极端小视口放进图标 canvas。 */
export function canvasMinSize(viewport: { width: number; height: number }): {
  minW: number
  minH: number
} {
  return {
    minW: Math.max(200, Math.round(viewport.width * 0.25)),
    minH: Math.max(200, Math.round(viewport.height * 0.25)),
  }
}

/** 屏幕上的 device px 矩形 */
export interface DeviceRect {
  x: number
  y: number
  w: number
  h: number
}

/**
 * 定位简历详情 canvas：遍历所有 document（隐藏 iframe 的 owner 无可见 bounds，
 * accumulateOwnerOffset 抛错则跳过），找 nodeName=CANVAS 且超过自适应最小尺寸（canvasMinSize）的可见节点中
 * **面积最大**者（详情 iframe 里通常只有一个大 canvas；页面其他小 canvas 是图标）。
 *
 * 屏幕区域（device px）= accumulateOwnerOffset(documentIndex) + bounds[0,1] − scrollOffset。
 * 真机：canvas 在 iframe 顶部，scrollOffset 恒为 0，但公式上仍按 − scrollOffset 处理保持与
 * 项目其他定位一致。
 *
 * 2026-09-11 小屏修复：返回矩形与视口求交（截断出屏部分）。开发机大屏画布恰好完整可见；
 * 客户小屏笔记本弹层画布底部出屏 → 原样返回会导致 cv-segdiff/cv-stitch 裁剪越界（报
 * 「像素级同画面比对失败」）或 Win32 滚轮落到视口外。滚轮点取交集中心恒在可见区内；
 * 裁剪恒在截图内。交集为空返回 null。
 */
export const RESUME_SNAPSHOT_OPTIONS = { ...FILTER_SNAPSHOT_OPTIONS, includePaintOrder: true }

export function locateResumeCanvas(snap: DomSnapshot): DeviceRect | null {
  return resumeCanvasOf(snap)?.rect ?? null
}

export function resumeCanvasOf(snap: DomSnapshot): { rect: DeviceRect; di: number; ni: number } | null {
  let best: DeviceRect | null = null
  let bestArea = 0
  let selected = { di: 0, ni: 0 }
  const vp = viewportOf(snap)
  const { minW, minH } = canvasMinSize(vp)
  const documents = snap.documents
  for (let documentIndex = 0; documentIndex < documents.length; documentIndex++) {
    const document = documents[documentIndex]!
    if (!document.nodes.nodeName) continue
    let offset: { x: number; y: number }
    try {
      offset = accumulateOwnerOffset(snap, documentIndex)
    } catch {
      continue // 隐藏 iframe owner 无可见 bounds（后台标签页），跳过
    }
    for (const [nodeIndex, nameValueIndex] of indexedValues(document.nodes.nodeName, 'nodeName')) {
      if (snap.strings[nameValueIndex] !== 'CANVAS' || !snapshotNodeVisible(snap, documentIndex, nodeIndex)) continue
      const layoutIndex = document.layout.nodeIndex.indexOf(nodeIndex)
      if (layoutIndex < 0) continue
      const b = document.layout.bounds[layoutIndex]
      if (!b || b[2]! <= minW || b[3]! <= minH) continue // 小图标 canvas / 无 bounds
      const area = b[2]! * b[3]!
      if (area <= bestArea) continue
      bestArea = area
      selected = { di: documentIndex, ni: nodeIndex }
      best = {
        x: Math.round(offset.x + b[0]! - (document.scrollOffsetX ?? 0)),
        y: Math.round(offset.y + b[1]! - (document.scrollOffsetY ?? 0)),
        w: Math.round(b[2]!),
        h: Math.round(b[3]!),
      }
    }
  }
  if (!best) return null
  // 与视口求交（2026-09-11 小屏修复）：出屏部分截断，滚轮/裁剪恒在可见区内
  const x1 = Math.max(0, best.x)
  const y1 = Math.max(0, best.y)
  const x2 = Math.min(vp.width, best.x + best.w)
  const y2 = Math.min(vp.height, best.y + best.h)
  if (x2 - x1 <= 0 || y2 - y1 <= 0) return null
  return { ...selected, rect: { x: x1, y: y1, w: x2 - x1, h: y2 - y1 } }
}

/**
 * 诊断用：页面全部可见 CANVAS 尺寸（面积降序，最多 5 个，只取 w/h 不含坐标——坐标不进日志）。
 * 「详情未打开」排障关键：若列表里出现接近阈值的大画布（如 380x560），说明弹层实际已打开、
 * 只是没过 canvasMinSize 自适应门槛；全是几十像素的图标 canvas 则是详情真的没开。
 */
export function canvasCandidates(snap: DomSnapshot): Array<{ w: number; h: number }> {
  const out: Array<{ w: number; h: number }> = []
  snap.documents.forEach((document) => {
    if (!document.nodes.nodeName) return
    for (const [nodeIndex, nameValueIndex] of indexedValues(document.nodes.nodeName, 'nodeName')) {
      if (snap.strings[nameValueIndex] !== 'CANVAS') continue
      const layoutIndex = document.layout.nodeIndex.indexOf(nodeIndex)
      if (layoutIndex < 0) continue
      const b = document.layout.bounds[layoutIndex]
      if (!b || b[2]! <= 0 || b[3]! <= 0) continue
      out.push({ w: Math.round(b[2]!), h: Math.round(b[3]!) })
    }
  })
  return out.sort((a, b) => b.w * b.h - a.w * a.h).slice(0, 5)
}

/** A modal outside the original canvas tree must not become the resume image or a false bottom. */
export function assertResumeUnobstructed(snap: DomSnapshot, rect: DeviceRect): void {
  const target = resumeCanvasOf(snap)
  if (!target) return // The caller separately rejects a missing or changed original canvas.
  const owners = new Map<number, Array<{ di: number; ni: number }>>()
  snap.documents.forEach((doc, di) => {
    for (const [ni, child] of indexedValues(doc.nodes.contentDocumentIndex, 'contentDocumentIndex')) {
      if (!Number.isInteger(child) || child < 0) continue
      const entries = owners.get(child) ?? []; entries.push({ di, ni }); owners.set(child, entries)
    }
  })
  const pathOf = (di: number, ni: number): Map<number, number> | null => {
    const result = new Map<number, number>()
    for (;;) {
      if (result.has(di)) return null
      result.set(di, ni)
      if (di === 0) return result
      const links = owners.get(di)
      if (links?.length !== 1) return null
      di = links[0]!.di; ni = links[0]!.ni
    }
  }
  const targetPath = pathOf(target.di, target.ni)
  if (!targetPath) return
  snap.documents.forEach((doc, di) => {
    let offset: { x: number; y: number }, clip: ReturnType<typeof frameViewport>
    try { offset = accumulateOwnerOffset(snap, di); clip = frameViewport(snap, di) } catch { return }
    const attrs = doc.nodes.attributes ? new Map(indexedValues(doc.nodes.attributes, 'attributes')) : new Map<number, number[]>()
    const parents = parentMapOf(doc)
    for (let i = 0; i < doc.layout.nodeIndex.length; i++) {
      const ni = doc.layout.nodeIndex[i]!, b = doc.layout.bounds[i]
      if (!b || b.length !== 4 || !b.every(Number.isFinite) || b[2]! <= 0 || b[3]! <= 0 || !snapshotNodeVisible(snap, di, ni)) continue
      const pairs = attrs.get(ni) ?? []
      const role = pairs.findIndex((value, index) => index % 2 === 0 && snap.strings[value] === 'role')
      if (!(role >= 0 && ['dialog', 'alertdialog'].includes(snap.strings[pairs[role + 1]!] ?? ''))
        && !/(?:^|[-_\s])(?:dialog|modal|popup|mask|overlay)(?:[-_\s]|$)/i.test(classOf(snap, di, ni) ?? '')) continue
      // Exclude the resume's own dialog/iframe ancestors before considering any overlap.
      const targetNode = targetPath.get(di)
      if (targetNode !== undefined && isDescendantOf(doc, targetNode, ni) === true) continue
      const x = offset.x + b[0]! - (doc.scrollOffsetX ?? 0), y = offset.y + b[1]! - (doc.scrollOffsetY ?? 0)
      const visible = { ...clip }, visited = new Set<number>()
      let ancestor = parents?.get(ni)
      while (ancestor !== undefined && ancestor >= 0 && !visited.has(ancestor)) {
        visited.add(ancestor)
        const index = doc.layout.nodeIndex.indexOf(ancestor), bounds = doc.layout.bounds[index], styles = doc.layout.styles?.[index]
        if (bounds?.length === 4 && bounds.every(Number.isFinite)) {
          const ax = offset.x + bounds[0]! - (doc.scrollOffsetX ?? 0), ay = offset.y + bounds[1]! - (doc.scrollOffsetY ?? 0)
          if (['hidden', 'clip', 'auto', 'scroll'].includes(snap.strings[styles?.[0] ?? -1] ?? '')) {
            visible.left = Math.max(visible.left, ax); visible.right = Math.min(visible.right, ax + bounds[2]!)
          }
          if (['hidden', 'clip', 'auto', 'scroll'].includes(snap.strings[styles?.[1] ?? -1] ?? '')) {
            visible.top = Math.max(visible.top, ay); visible.bottom = Math.min(visible.bottom, ay + bounds[3]!)
          }
        }
        ancestor = parents?.get(ancestor)
      }
      if (Math.min(rect.x + rect.w, x + b[2]!, visible.right) <= Math.max(rect.x, x, visible.left)
        || Math.min(rect.y + rect.h, y + b[3]!, visible.bottom) <= Math.max(rect.y, y, visible.top)) continue
      const candidatePath = pathOf(di, ni)
      if (!candidatePath) continue
      // Compare only in their nearest common document: other frames project to their visible owners.
      const common = [...candidatePath.keys()].find(document => targetPath.has(document))
      if (common === undefined) continue
      const shared = snap.documents[common]!, candidateNode = candidatePath.get(common)!, canvasNode = targetPath.get(common)!
      if (candidateNode === canvasNode || isDescendantOf(shared, canvasNode, candidateNode) === true) continue
      const order = shared.layout.paintOrders
      const candidateOrder = order?.[shared.layout.nodeIndex.indexOf(candidateNode)]
      const canvasOrder = order?.[shared.layout.nodeIndex.indexOf(canvasNode)]
      // Older snapshots did not request paint order. Their DOM sequence alone cannot prove occlusion.
      if (!Number.isFinite(candidateOrder) || !Number.isFinite(canvasOrder) || candidateOrder! <= canvasOrder!) continue
      throw new ResumeObstructedError('原简历采集区域被上层弹窗遮挡，未将遮罩图像作为简历或滚动到底证据；需要先恢复页面')
    }
  })
}

/** 为本次读取记录画布身份和裁剪前的几何，不持有整份快照。 */
function canvasObservation(snap: DomSnapshot) {
  const target = resumeCanvasOf(snap)
  if (!target) return null
  const { rect, di, ni } = target
  const doc = snap.documents[di]!
  const id = doc.nodes.backendNodeId?.[ni]
  const bounds = doc.layout.bounds[doc.layout.nodeIndex.indexOf(ni)]!
  const owner = accumulateOwnerOffset(snap, di)
  return {
    rect, viewport: viewportOf(snap), id: id !== undefined && Number.isSafeInteger(id) && id > 0 ? id : null,
    x: owner.x + bounds[0]! - (doc.scrollOffsetX ?? 0), width: bounds[2]!, height: bounds[3]!,
    innerY: bounds[1]!, ownerY: owner.y, scrollY: doc.scrollOffsetY ?? 0,
  }
}

type CanvasObservation = NonNullable<ReturnType<typeof canvasObservation>>

interface CapturedPart {
  buf: Buffer
  file: string
  pixels?: Buffer
}

function canvasPixels(buf: Buffer, { x, y, w, h }: DeviceRect): Buffer {
  return cropRect(decodePng(buf), x, y, w, h).data
}

function matchesCanvas(base: CanvasObservation, current: CanvasObservation): boolean {
  const a = base.rect, b = current.rect
  if (a.x !== b.x || a.w !== b.w) return false
  // 沟通页在线简历浮层（真机探查 2026-12-18）：外层容器滚动到中间位置时画布上沿在视口上方
  // 1 像素，裁剪后 h 少 1 而 y 不变；画布原始 x/width/height/backendNodeId 都不变。
  // 只放行这一种裁剪差：裁剪后 y 与 h 的差都不超过 1 像素；其余差异照常拒绝。
  if (a.h !== b.h && (Math.abs(a.h - b.h) > 1 || Math.abs(a.y - b.y) > 1)) return false
  if (base.id === null) return a.y === b.y
  if (current.id !== base.id || current.viewport.width !== base.viewport.width || current.viewport.height !== base.viewport.height) return false
  if (a.y === b.y) return true
  // 内层画布与框架反向移动时，两个坐标取整可能相差一个设备像素。单独挪动画布或窗口不适用。
  const innerDelta = current.innerY - base.innerY, ownerDelta = current.ownerY - base.ownerY
  return Math.abs(a.y - b.y) <= 1 && innerDelta * ownerDelta < 0 && Math.abs(innerDelta + ownerDelta) <= 1
    && base.scrollY === current.scrollY && base.x === current.x && base.width === current.width && base.height === current.height
}

export class ResumeReader {
  private activeCanvas?: CanvasObservation
  private readonly sleep: (ms: number) => Promise<void>

  constructor(private readonly deps: ResumeReadDeps) {
    this.sleep = deps.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)))
  }

  private checkCancelled(message?: string): void {
    if (this.deps.signal?.aborted) throw new CancelledError(message)
  }

  /** 定位简历 canvas（代理到模块级 locateResumeCanvas，便于单测/operation 前置校验复用） */
  locateCanvas(snap: DomSnapshot): DeviceRect | null {
    return locateResumeCanvas(snap)
  }

  /**
   * 读取当前打开的候选人在线简历拼接长图：回顶 → 分段截图（到底自动停止）→ 拼接 → 返回图片。
   * 文本识别在云端（boss_resume_detail/batch 工具层调多模态模型）。
   * 任何一步失败抛 ResumeReadError / CancelledError（fail-loud），临时目录在 finally 清理。
   */
  async readResume(opts: { saveImageTo?: string } = {}): Promise<ResumeReadResult> {
    this.checkCancelled()
    const snap0 = await this.deps.snapshot()
    const canvas = canvasObservation(snap0)
    if (!canvas) {
      throw new ResumeReadError(
        '未找到简历详情画布（页面中无大尺寸 CANVAS）：请先在推荐牛人页点开一个候选人的在线简历详情，再执行读取',
      )
    }
    const rect = canvas.rect
    assertResumeUnobstructed(snap0, rect)
    this.activeCanvas = canvas

    const tmpDir = path.join(os.tmpdir(), `boss-cv-${randomUUID()}`)
    await fs.mkdir(tmpDir, { recursive: true })
    try {
      // 首段采图时回顶，随后分段循环（P1 三层到底判定，见类头注释）：
      //    截图 → 按整页字节差选择严格或容差画布比对 →
      //    相同则进入确认路径（再滚 5 格 + 等更久 + 再截一张），确认截图仍相同才判到底并丢弃两张
      //    重复截图；不同则说明上次滚动被吞，确认截图入列继续。段数由 parts.length < MAX_SEGMENTS
      //    控制，总截图次数另设 MAX_CAPTURES 安全上限（防确认路径死循环）。
      const parts: string[] = []
      let previous: CapturedPart | undefined
      let bottomReached = false
      let captures = 0
      for (;;) {
        this.checkCancelled('已取消：分段截图阶段中止')
        if (parts.length >= MAX_SEGMENTS) break // 段数上限：未确认到底，bottomReached=false（调用方警告）
        if (captures >= MAX_CAPTURES) break // 总截图次数安全上限（同上，不静默当到底）
        let cap = await this.capturePart(tmpDir, captures++)
        if (previous) {
          const same = await this.sameViewOrFail(cap, previous, rect)
          if (same) {
            // 疑似到底 → 确认路径：再滚一次（同段距）+ 等更久（懒加载）+ 再截一张
            this.checkCancelled('已取消：分段截图阶段中止')
            if (captures >= MAX_CAPTURES) {
              await fs.rm(cap.file, { force: true })
              break
            }
            await this.deps.wheel(-120, SEGMENT_WHEEL_NOTCHES)
            await this.sleep(BOTTOM_CONFIRM_DELAY)
            this.checkCancelled()
            // 到底确认路径只在 parts.length ≥ 1 时进入，恒为后续段（截后单快照校验）
            const cap2 = await this.capturePart(tmpDir, captures++)
            const confirmed = await this.sameViewOrFail(cap2, previous, rect)
            this.checkCancelled()
            if (confirmed) {
              // 连续两次相同 → 真到底：丢弃两张重复截图（本张 + 确认截图）
              await fs.rm(cap.file, { force: true })
              await fs.rm(cap2.file, { force: true })
              bottomReached = true
              break
            }
            // 确认截图与上一段不同 → 上次滚动被吞（真机已知「重试即成功」）：
            // 丢弃第一张重复截图，确认截图入列代替它，继续正常循环
            await fs.rm(cap.file, { force: true })
            cap = cap2
          }
        }
        parts.push(cap.file)
        previous = cap
        if (parts.length >= MAX_SEGMENTS) break // 已满段：后面不允许再截图，不再滚动（滚了也白滚）
        this.checkCancelled()
        await this.deps.wheel(-120, SEGMENT_WHEEL_NOTCHES)
        await this.sleep(jitter(SEGMENT_REPAINT_DELAY.min, SEGMENT_REPAINT_DELAY.max))
      }
      if (parts.length === 0) {
        throw new ResumeReadError('分段截图 0 段：未产出任何截图，请人工查看页面（Chrome 窗口是否可见）')
      }

      // 3. 拼接（scripts/cv-stitch.ps1：按 canvas device 区域裁剪 + 颜色容差重叠对齐 + 垂直拼接），
      //    取回每接缝错配率 seamMis（质量元信息，mis 大的接缝内容可能重复/缺失）。
      this.checkCancelled()
      this.deps.onProgress?.('stitch', { segments: parts.length })
      this.checkCancelled()
      const stitchedFile = path.join(tmpDir, 'stitched.png')
      const { width, height, seamMis } = await this.deps.stitch(parts, rect, stitchedFile)
      this.checkCancelled()
      if (opts.saveImageTo) {
        await fs.copyFile(stitchedFile, opts.saveImageTo)
      }

      // 接缝质量元信息：错配率可疑接缝（图像层）非空时调用方警告人工核对
      const suspectSeams = seamMis.map((mis, i) => (mis > SEAM_MIS_SUSPECT ? i + 1 : 0)).filter((v) => v > 0)
      // 拼接图读进内存返回（调用方 base64 入库/保存）；临时文件在 finally 清理
      const imageBuffer = await fs.readFile(stitchedFile)
      return {
        segments: parts.length,
        bottomReached,
        width,
        height,
        imageBuffer,
        seamMis,
        suspectSeams,
      }
    } finally {
      // 临时目录清理（失败路径也清；清理本身的错误吞掉，不掩盖业务错误）
      await fs.rm(tmpDir, { recursive: true, force: true }).catch(() => {})
    }
  }

  /** 虚拟滚动没有可靠的位置读数。连续三次上滚后整页 PNG 完全相同才提前结束，
   *  末次延长等待，避免把一次滚轮未生效当作到顶。探测帧只在内存中比较。 */
  private async captureTop(): Promise<Buffer> {
    let remaining = SCROLL_TOP_NOTCHES
    const scrollAndCapture = async (notches: number, confirm = false) => {
      if (this.deps.signal?.aborted) throw new CancelledError()
      await this.deps.wheel(120, notches)
      remaining -= notches
      await this.sleep(confirm ? TOP_CONFIRM_DELAY : jitter(SCROLL_TOP_SETTLE_DELAY.min, SCROLL_TOP_SETTLE_DELAY.max))
      if (this.deps.signal?.aborted) throw new CancelledError()
      const frame = await this.captureFrame(true)
      if (this.deps.signal?.aborted) throw new CancelledError()
      return frame
    }
    const first = await scrollAndCapture(TOP_PROBE_NOTCHES)
    const second = await scrollAndCapture(TOP_PROBE_NOTCHES)
    if (first.equals(second)) {
      const third = await scrollAndCapture(TOP_PROBE_NOTCHES, true)
      if (second.equals(third)) return third
    }
    return scrollAndCapture(remaining)
  }

  private async capturePart(tmpDir: string, index: number): Promise<CapturedPart> {
    const buf = index === 0 ? await this.captureTop() : await this.captureFrame(false)
    this.checkCancelled()
    const file = path.join(tmpDir, `part-raw-${index}.png`)
    await fs.writeFile(file, buf)
    this.checkCancelled()
    return { buf, file }
  }

  /** 始终与入口基准比较，避免逐段累积偏差。遮挡检查覆盖实际画布和固定裁剪范围的并集。 */
  private checkFrame(snap: DomSnapshot, error: string): void {
    const base = this.activeCanvas, current = canvasObservation(snap)
    if (!base || !current || !matchesCanvas(base, current)) throw new ResumeReadError(error)
    const a = base.rect, b = current.rect
    assertResumeUnobstructed(snap, { ...a, y: Math.min(a.y, b.y), h: a.h + Math.abs(a.y - b.y) })
  }

  /** 回顶与首段保留截图前后双校验，后续段仅在截图后校验，失败不落盘。 */
  private async captureFrame(first: boolean): Promise<Buffer> {
    if (first) this.checkFrame(await this.deps.snapshot(), '分段采图前原简历画布消失或几何已变化，未继续采集其他页面')
    const buf = await this.deps.captureFullpage()
    this.checkFrame(await this.deps.snapshot(), '分段采图期间原简历画布消失或几何已变化，未保存当前截图')
    return buf
  }

  /** 候选和补滚帧都与上一入列段比较。按需缓存裁剪结果，避免重复解码。 */
  private async sameViewOrFail(a: CapturedPart, b: CapturedPart, rect: DeviceRect): Promise<boolean> {
    try {
      if (Math.abs(a.buf.length - b.buf.length) < BOTTOM_SIZE_EPSILON) {
        return await this.deps.sameView(a.file, b.file)
      }
      const pixels = this.deps.canvasPixels ?? canvasPixels
      a.pixels ??= pixels(a.buf, rect)
      b.pixels ??= pixels(b.buf, rect)
      return a.pixels.equals(b.pixels)
    } catch (err) {
      if (err instanceof CancelledError) throw err
      throw new ResumeReadError(
        `像素级同画面比对失败（${a.file} vs ${b.file}）：${err instanceof Error ? err.message : String(err)}`,
      )
    }
  }
}
