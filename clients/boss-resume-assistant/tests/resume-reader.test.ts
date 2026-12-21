/**
 * ResumeReader 单测：在线简历读取链路（定位 canvas → 回顶 → 分段截图到底 → 拼接 → 返回拼接长图）。
 * fake 注入 snapshot/captureFullpage/wheel/sameView/stitch（参照 job-switcher.test.ts 风格）。
 *
 * 到底判定：字节差 ≥ BOTTOM_SIZE_EPSILON 时严格比较画布原始像素（不调
 * sameView）；字节差 < epsilon 调 sameView 像素确认；像素相同再滚一次 + 等更久再截一张，仍相同
 * （连续两次相同）才确认到底并丢弃两张重复截图；不同则滚动被吞恢复，确认截图入列继续。
 * 2026-09-17 去 OCR 化：读取结果只含拼接长图与截图/拼接元信息，无任何文本字段
 * （文本识别在云端多模态模型，客户端不再产出 text/chars/ocr* 字段）。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { existsSync } from 'node:fs'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { randomUUID } from 'node:crypto'
import {
  ResumeReader,
  ResumeReadError,
  ResumeObstructedError,
  locateResumeCanvas,
  canvasCandidates,
  SCROLL_TOP_NOTCHES,
  SEGMENT_WHEEL_NOTCHES,
  SCROLL_TOP_SETTLE_DELAY,
  SEGMENT_REPAINT_DELAY,
  BOTTOM_CONFIRM_DELAY,
  MAX_SEGMENTS,
  MAX_CAPTURES,
  SEAM_MIS_SUSPECT,
  type DeviceRect,
  type ResumeReadDeps,
} from '../src/main/boss/ResumeReader.js'
import type { DomSnapshot } from '../src/main/boss/domSnapshot.js'
import { encodePng } from '../src/main/boss/imageOps.js'

/**
 * 构造 snapshot：根视口默认 1249x1277（doc0，owner 偏移 0），可用 viewport 覆盖（自适应门槛测试用）。
 * canvases：CANVAS 元素节点 bounds 列表（nodeName 稀疏表指向 strings 里的 'CANVAS' 字符串）。
 */
function canvasSnap(
  opts: { canvases?: Array<[number, number, number, number]>; viewport?: [number, number] } = {},
): DomSnapshot {
  const strings: string[] = ['']
  const nvIndex: number[] = [0]
  const nvValue: number[] = [0]
  const nameIndex: number[] = [0]
  const nameValue: number[] = [0]
  const layoutNodeIndex: number[] = [0]
  const layoutBounds: Array<[number, number, number, number]> = [
    [0, 0, opts.viewport?.[0] ?? 1249, opts.viewport?.[1] ?? 1277],
  ]

  const intern = (s: string): number => {
    let i = strings.indexOf(s)
    if (i < 0) {
      strings.push(s)
      i = strings.length - 1
    }
    return i
  }
  let nextNi = 1
  for (const b of opts.canvases ?? []) {
    const nameSi = intern('CANVAS')
    const ni = nextNi++
    nvIndex.push(ni)
    nvValue.push(0) // 元素节点无文本
    nameIndex.push(ni)
    nameValue.push(nameSi)
    layoutNodeIndex.push(ni)
    layoutBounds.push(b)
  }
  return {
    strings,
    documents: [
      {
        nodes: {
          nodeValue: { index: nvIndex, value: nvValue },
          nodeName: { index: nameIndex, value: nameValue },
          contentDocumentIndex: { index: [], value: [] },
        },
        layout: { nodeIndex: layoutNodeIndex, bounds: layoutBounds },
        scrollOffsetY: 0,
      },
    ],
  }
}

const CANVAS_BOUNDS: [number, number, number, number] = [0, 0, 727, 1237] // 真机：详情 iframe 顶部 canvas
const CANVAS_RECT: DeviceRect = { x: 0, y: 0, w: 727, h: 1237 }
const STITCHED_PNG = Buffer.from('fake-stitched-png-bytes')

/**
 * 构造「全屏弹窗盖住简历画布」的快照（Phase 2 后续段截后遮挡回归用，构造方式参照
 * resume-obstruction-independent.test.ts 的 paint order 手法）：单文档内 CANVAS（paint 10）+
 * role=dialog 遮罩节点（paint 20，全屏覆盖）→ assertResumeUnobstructed 应抛 ResumeObstructedError。
 */
function obstructedSnap(): DomSnapshot {
  return {
    strings: ['', 'HTML', 'BODY', 'CANVAS', 'DIV', 'role', 'dialog'],
    documents: [
      {
        nodes: {
          nodeValue: [-1, -1, -1, -1],
          nodeName: [1, 2, 3, 4], // HTML / BODY / CANVAS / DIV（strings 下标）
          contentDocumentIndex: [],
          parentIndex: [-1, 0, 1, 1],
          attributes: [[], [], [], [5, 6]], // 仅遮罩节点带 role=dialog
        },
        layout: {
          nodeIndex: [0, 1, 2, 3],
          bounds: [
            [0, 0, 1249, 1277], // 根视口
            [0, 0, 1249, 1277],
            [0, 0, 727, 1237], // 简历画布（与 CANVAS_BOUNDS 同）
            [0, 0, 1249, 1277], // 全屏遮罩
          ],
          paintOrders: [0, 1, 10, 20], // 遮罩 paint 高于画布 → 盖住
        },
        scrollOffsetY: 0,
      },
    ],
  }
}

/** fake 依赖容器：captureSizes 按次序给出每段整页 PNG 字节数（越界取末值）；stitch 落盘假 PNG 供 copyFile。 */
interface Fake {
  wheels: Array<{ deltaY: number; notches: number }>
  captures: number[]
  /** readerDeps.snapshot（默认实现）被调用次数；测试覆写 snapshot 后此计数不再增长 */
  snapshots: number
  sleeps: number[]
  sameViewCalls: Array<{ a: string; b: string }>
  /** sameView 返回值队列（shift 消费；空则恒 true） */
  sameViewResults: boolean[]
  /** 非空时 sameView 抛该错误（测试 fail-loud 路径） */
  sameViewError?: Error
  stitchCalls: Array<{ parts: string[]; rect: DeviceRect; outFile: string }>
  progress: string[]
  /** stitch 返回的每接缝错配率（越界取 0.08） */
  seamMis: number[]
  readerDeps: Omit<ResumeReadDeps, 'signal'>
}

function makeFake(captureSizes: number[]): Fake {
  const f: Fake = {
    wheels: [],
    captures: [],
    snapshots: 0,
    sleeps: [],
    sameViewCalls: [],
    sameViewResults: [],
    stitchCalls: [],
    progress: [],
    seamMis: [],
    readerDeps: undefined!,
  }
  let captureIdx = 0
  f.readerDeps = {
    snapshot: async () => {
      f.snapshots++
      return canvasSnap({ canvases: [CANVAS_BOUNDS] })
    },
    captureFullpage: async () => {
      // 默认从顶部开始。上滚期间反复看到首屏，仅下滚时推进分段脚本。
      if (f.wheels.at(-1)!.deltaY < 0) captureIdx++
      const size = captureSizes[Math.min(captureIdx, captureSizes.length - 1)]!
      f.captures.push(size)
      return Buffer.alloc(size)
    },
    wheel: async (deltaY, notches) => {
      f.wheels.push({ deltaY, notches })
    },
    canvasPixels: buf => buf, // 脚本化字节数测试直接用假帧表示画布内容
    sameView: async (a, b) => {
      f.sameViewCalls.push({ a, b })
      if (f.sameViewError) throw f.sameViewError
      return f.sameViewResults.length > 0 ? f.sameViewResults.shift()! : true
    },
    stitch: async (parts, rect, outFile) => {
      f.stitchCalls.push({ parts, rect, outFile })
      await fs.writeFile(outFile, STITCHED_PNG)
      const seams = Math.max(0, parts.length - 1)
      return {
        width: 727,
        height: 2827,
        overlaps: Array.from({ length: seams }, () => 746),
        seamMis: Array.from({ length: seams }, (_, i) => f.seamMis[i] ?? 0.08),
      }
    },
    sleep: async (ms) => {
      f.sleeps.push(ms)
    },
    onProgress: (stage) => {
      f.progress.push(stage)
    },
  }
  return f
}

function makeReader(f: Fake, opts: { signal?: AbortSignal } = {}): ResumeReader {
  return new ResumeReader({ ...f.readerDeps, signal: opts.signal })
}

const DOWN = { deltaY: -120, notches: SEGMENT_WHEEL_NOTCHES }
const TOP = Array.from({ length: 3 }, () => ({ deltaY: 120, notches: 5 }))
const EXTRA_PROBES = TOP.length - 1 // 第三次采图复用作首段

/** 同一 iframe 内画布随滚动重新定位，设备坐标来自 2 倍缩放下的几何记录。 */
function framedCanvas(innerY: number, ownerY: number, id = 42, maskY?: number): DomSnapshot {
  const canvasNodes = { nodeValue: [-1], nodeName: [2], backendNodeId: [id], contentDocumentIndex: [] }
  return {
    strings: ['HTML', 'IFRAME', 'CANVAS', 'DIV', 'role', 'dialog'],
    documents: [{
      nodes: { nodeValue: [-1, -1, -1], nodeName: [0, 1, 3], contentDocumentIndex: [-1, 1, -1],
        parentIndex: [-1, 0, 0], attributes: [[], [], maskY === undefined ? [] : [4, 5]] },
      layout: { nodeIndex: [0, 1, 2], paintOrders: [0, 1, 2],
        bounds: [[0, 0, 2826, 2536], [453, ownerY, 1548, 5000], [453, maskY ?? 0, 1548, 1]] },
    }, {
      nodes: canvasNodes, layout: { nodeIndex: [0], bounds: [[0, innerY, 1548, 2456]] },
    }],
  }
}

test('同一画布与框架滚动互相抵消差 1px，仍以入口坐标拼接全部分段', async () => {
  const f = makeFake([1000, 2000, 3000, 3000, 3000])
  f.readerDeps.snapshot = async () => f.wheels.at(-1)?.deltaY === -120 ? framedCanvas(1666, -1587) : framedCanvas(0, 80)
  const result = await makeReader(f).readResume()
  assert.equal(result.segments, 3)
  assert.equal(result.bottomReached, true)
  assert.deepEqual(f.stitchCalls[0]!.rect, { x: 453, y: 80, w: 1548, h: 2456 })
})

// 沟通页在线简历浮层（真机探查 2026-12-18）：外层容器滚动到中间位置时画布上沿被视口
// 裁掉 1 像素，裁剪后 h 少 1 而 y 不变；画布原始 x/width/height/backendNodeId 都不变。
test('沟通页浮层：外层滚动把画布上沿裁掉 1 像素（h 少 1，y 不变）仍视为同一画布，全部分段拼接', async () => {
  const f = makeFake([1000, 2000, 3000, 3000, 3000])
  f.readerDeps.snapshot = async () => f.wheels.at(-1)?.deltaY === -120 ? framedCanvas(0, -1) : framedCanvas(0, 0)
  const result = await makeReader(f).readResume()
  assert.equal(result.segments, 3)
  assert.equal(result.bottomReached, true)
  assert.deepEqual(f.stitchCalls[0]!.rect, { x: 453, y: 0, w: 1548, h: 2456 })
})

test('分段拒绝：裁剪高度差超过 1 像素（h 少 2）仍视为几何变化，不保存错误画面', async () => {
  const f = makeFake([1000])
  f.readerDeps.snapshot = async () => f.wheels.at(-1)?.deltaY === -120 ? framedCanvas(0, -2) : framedCanvas(0, 0)
  await assert.rejects(makeReader(f).readResume(), /画布消失或几何已变化/)
  assert.equal(f.stitchCalls.length, 0)
})

for (const [label, changed] of [
  ['节点被等尺寸画布替换', framedCanvas(0, 80, 43)],
  ['仅框架上移一像素', framedCanvas(0, 79)],
  ['仅画布上移一像素', framedCanvas(-1, 80)],
  ['缺少有效节点标识', framedCanvas(1666, -1587, 0)],
  ['窗口宽度变化', framedCanvas(1666, -1587)],
] as const) {
  test(`分段拒绝：${label}，不保存错误画面`, async () => {
    const f = makeFake([1000])
    if (label === '窗口宽度变化') changed.documents[0]!.layout.bounds[0]![2] = 2827
    f.readerDeps.snapshot = async () => f.wheels.at(-1)?.deltaY === -120 ? changed : framedCanvas(0, 80)
    await assert.rejects(makeReader(f).readResume(), /画布消失或几何已变化/)
    assert.equal(f.stitchCalls.length, 0)
  })
}

test('逐段补偿偏差不得累积，第二次下滚偏离入口两像素时中止', async () => {
  const f = makeFake([1000, 2000, 3000])
  f.readerDeps.snapshot = async () => {
    const steps = f.wheels.filter(w => w.deltaY < 0).length
    return framedCanvas(steps * 1666, 80 - steps * 1667)
  }
  await assert.rejects(makeReader(f).readResume(), /画布消失或几何已变化/)
  assert.equal(f.wheels.filter(w => w.deltaY < 0).length, 2)
  assert.equal(f.stitchCalls.length, 0)
})

for (const y of [79, 2535]) {
  test(`偏移一像素后遮罩只覆盖实际画布或原裁剪的边缘（y=${y}）也必须中止`, async () => {
    const f = makeFake([1000])
    f.readerDeps.snapshot = async () => f.wheels.at(-1)?.deltaY === -120
      ? framedCanvas(1666, -1587, 42, y) : framedCanvas(0, 80)
    await assert.rejects(makeReader(f).readResume(), ResumeObstructedError)
    assert.equal(f.stitchCalls.length, 0)
  })
}

// ---------- locateResumeCanvas ----------

test('locateResumeCanvas：唯一大 canvas → 屏幕 device 区域（owner 偏移 0，真机 727x1237）', () => {
  const rect = locateResumeCanvas(canvasSnap({ canvases: [CANVAS_BOUNDS] }))
  assert.deepEqual(rect, CANVAS_RECT)
})

test('locateResumeCanvas：多个 canvas 取面积最大者（排除小图标 canvas）', () => {
  const rect = locateResumeCanvas(
    canvasSnap({
      canvases: [
        [900, 1200, 80, 80], // 小图标 canvas
        [500, 900, 500, 700], // 中等 canvas
        CANVAS_BOUNDS, // 简历 canvas（最大）
      ],
    }),
  )
  assert.deepEqual(rect, CANVAS_RECT)
})

test('locateResumeCanvas：无 canvas / 只有小 canvas / 低于自适应门槛 → null', () => {
  assert.equal(locateResumeCanvas(canvasSnap({})), null)
  assert.equal(locateResumeCanvas(canvasSnap({ canvases: [[0, 0, 100, 100]] })), null)
  // 视口 1249x1277 → 门槛 312x319：h=250 未过
  assert.equal(locateResumeCanvas(canvasSnap({ canvases: [[0, 0, 727, 250]] })), null)
  // 真机 2026-08-18：572 高的合法弹层画布（旧固定门槛 600 曾误杀）必须识别
  assert.notEqual(locateResumeCanvas(canvasSnap({ canvases: [[0, 0, 760, 572]] })), null)
})

test('locateResumeCanvas：门槛随视口自适应，不写死像素（2026-09-11 客户小屏教训）', () => {
  // 参考视口：门槛 312x319，572 高画布过、320 以下不过
  assert.notEqual(locateResumeCanvas(canvasSnap({ canvases: [[0, 0, 727, 572]] })), null)
  assert.equal(locateResumeCanvas(canvasSnap({ canvases: [[0, 0, 727, 318]] })), null)
  // 小屏视口 800x600 → 门槛 200x150：450x300 的合法弹层画布必须识别
  // （写死 400 的时代它在客户小屏上会被误判「详情未打开」）
  assert.notEqual(
    locateResumeCanvas(canvasSnap({ viewport: [800, 600], canvases: [[100, 80, 450, 300]] })),
    null,
  )
  // 同一小屏视口下几十像素图标 canvas 仍被排除
  assert.equal(
    locateResumeCanvas(canvasSnap({ viewport: [800, 600], canvases: [[0, 0, 120, 90]] })),
    null,
  )
})

test('locateResumeCanvas：画布底部出屏 → 与视口求交（小屏修复：裁剪/滚轮恒在可见区内）', () => {
  // 弹层画布 727x1000 @ y=600，底部 1600 出屏（视口 1277）→ 截断为可见部分
  assert.deepEqual(
    locateResumeCanvas(canvasSnap({ canvases: [[100, 600, 727, 1000]] })),
    { x: 100, y: 600, w: 727, h: 677 },
  )
  // 画布整体在视口下方（完全不可见）→ null
  assert.equal(locateResumeCanvas(canvasSnap({ canvases: [[100, 1300, 727, 500]] })), null)
})

test('canvasCandidates：全部 CANVAS 尺寸面积降序（含未过阈值的，供打开失败诊断；不含坐标）', () => {
  assert.deepEqual(
    canvasCandidates(
      canvasSnap({
        canvases: [
          [900, 1200, 80, 80], // 小图标 canvas
          [0, 0, 380, 560], // 差一点过阈值的弹层画布（诊断关键现场）
          CANVAS_BOUNDS,
        ],
      }),
    ),
    [{ w: 727, h: 1237 }, { w: 380, h: 560 }, { w: 80, h: 80 }],
  )
  assert.deepEqual(canvasCandidates(canvasSnap({})), [])
})

test('回顶：三次上滚后画面完全一致，提前结束并复用确认帧，不消耗分段或到底确认', async () => {
  const f = makeFake([1000])
  const result = await makeReader(f).readResume()
  assert.deepEqual(f.wheels.filter(w => w.deltaY > 0).map(w => w.notches), [5, 5, 5])
  assert.equal(f.captures.length, 5)
  assert.equal(result.segments, 1)
  assert.ok(result.bottomReached)
  assert.equal(f.sameViewCalls.length, 2)
})

for (const [reason, frames, up] of [
  ['相同字节数但内容变化', [1, 2], [5, 5, 40]],
  ['一次滚动被吞，延长等待后画面变化', [1, 1, 2], [5, 5, 5, 35]],
] as const) {
  test(`回顶：${reason}，补足原预算且仅拼接补滚后的首段`, async () => {
    const f = makeFake([1000])
    let index = 0
    f.readerDeps.captureFullpage = async () => Buffer.alloc(1000, frames[index++] ?? 3)
    const stitch = f.readerDeps.stitch
    f.readerDeps.stitch = async (parts, rect, out) => {
      assert.equal(parts.length, 1)
      assert.deepEqual(await fs.readFile(parts[0]!), Buffer.alloc(1000, 3))
      return stitch(parts, rect, out)
    }
    await makeReader(f).readResume()
    const notches = f.wheels.filter(w => w.deltaY > 0).map(w => w.notches)
    assert.deepEqual(notches, up)
    assert.equal(notches.reduce((sum, n) => sum + n, 0), SCROLL_TOP_NOTCHES)
  })
}

test('回顶：在探测帧取消后不再滚动或拼接', async () => {
  const f = makeFake([1000])
  const controller = new AbortController()
  f.readerDeps.captureFullpage = async () => { controller.abort(); return Buffer.alloc(1000) }
  await assert.rejects(makeReader(f, { signal: controller.signal }).readResume(), { name: 'CancelledError' })
  assert.deepEqual(f.wheels, [{ deltaY: 120, notches: 5 }])
  assert.equal(f.stitchCalls.length, 0)
})

test('回顶：第二次上滚后原画布位移，截前终止，不补滚至其他页面', async () => {
  const f = makeFake([1000])
  f.readerDeps.snapshot = async () => canvasSnap({ canvases: [f.wheels.length < 2 ? CANVAS_BOUNDS : [50, 30, 727, 1237]] })
  await assert.rejects(makeReader(f).readResume(), /分段采图前原简历画布消失或几何已变化/)
  assert.equal(f.captures.length, 1)
  assert.deepEqual(f.wheels, TOP.slice(0, 2))
  assert.equal(f.stitchCalls.length, 0)
})

test('回顶：即使三帧完全相同，确认帧截后被遮挡也不得作为首段', async () => {
  const f = makeFake([1000])
  f.readerDeps.snapshot = async () => f.captures.length < 3 ? canvasSnap({ canvases: [CANVAS_BOUNDS] }) : obstructedSnap()
  await assert.rejects(makeReader(f).readResume(), ResumeObstructedError)
  assert.deepEqual(f.wheels, TOP)
  assert.equal(f.stitchCalls.length, 0)
})

// ---------- readResume 主链路（按整页字节差选择画布比对方式，连续两次相同才确认到底） ----------

for (const scenario of ['外部变化', '仅补滚时外部变化', '补滚恢复正文', '补滚截图时取消'] as const) {
  test(`整页 PNG 大差异只按画布原始像素判重：${scenario}`, async () => {
    const width = 400, height = 300
    const data = Buffer.alloc(width * height * 4, 255)
    const png = () => encodePng({ data, width, height })
    const first = png()
    for (let i = 0; i < width * 10; i++) data[4 * i] = (i * i) % 251 // 顶部栏在画布外
    const outside = png()
    data[4 * (269 * width + 319)] = 0 // 画布右下角仅一个色道改变，不能被降采样吞掉
    const tail = png()
    assert.ok(outside.length - first.length >= 200 && tail.length - first.length >= 200)
    const recovered = scenario === '补滚恢复正文'
    const cancel = scenario === '补滚截图时取消'
    const frames = [first, cancel || scenario === '仅补滚时外部变化' ? first : outside, recovered ? tail : outside]
    const f = makeFake([1000])
    delete f.readerDeps.canvasPixels // 真实 PNG 解码与裁剪
    f.readerDeps.snapshot = async () => canvasSnap({ viewport: [width, height], canvases: [[40, 20, 280, 250]] })
    f.readerDeps.captureFullpage = async () => frames[Math.min(2, f.wheels.filter(w => w.deltaY < 0).length)]!
    if (cancel) {
      const controller = new AbortController()
      const capture = f.readerDeps.captureFullpage
      f.readerDeps.captureFullpage = async () => {
        const frame = await capture()
        if (frame === outside) controller.abort()
        return frame
      }
      await assert.rejects(makeReader(f, { signal: controller.signal }).readResume(), { name: 'CancelledError' })
      assert.deepEqual(f.wheels, [...TOP, DOWN, DOWN])
      assert.equal(f.stitchCalls.length, 0)
      assert.equal(existsSync(path.dirname(f.sameViewCalls[0]!.a)), false)
      return
    }
    const result = await makeReader(f).readResume()
    assert.equal(result.bottomReached, true)
    assert.equal(result.segments, recovered ? 2 : 1)
    assert.deepEqual(f.wheels.filter(w => w.deltaY < 0), Array(recovered ? 4 : 2).fill(DOWN))
    if (recovered) assert.match(f.stitchCalls[0]!.parts[1]!, /part-raw-2\.png$/)
  })
}

test('正常 3 段：第 4 段字节相同 → sameView 确认 → 再滚再截仍相同 → 确认到底（丢弃 2 张重复截图）', async () => {
  const f = makeFake([1000, 2000, 3000, 3000, 3000]) // 第 4/5 次截图与第 3 段相同
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, 3)
  assert.equal(res.bottomReached, true)
  assert.equal(res.width, 727)
  assert.equal(res.height, 2827)
  assert.equal(f.captures.length, EXTRA_PROBES + 5) // 回顶探测 + 3 段 + 2 张重复截图
  assert.deepEqual(f.wheels, [...TOP, DOWN, DOWN, DOWN, DOWN])
  // sameView 调用两次（候选 + 确认），都比对「当前截图 vs 上一入列段 part-raw-2」
  assert.deepEqual(
    f.sameViewCalls.map((c) => [path.basename(c.a), path.basename(c.b)]),
    [
      ['part-raw-3.png', 'part-raw-2.png'],
      ['part-raw-4.png', 'part-raw-2.png'],
    ],
  )
  // 确认路径等待 BOTTOM_CONFIRM_DELAY（懒加载留时间，定值 1000）；回顶 settle 与各段间 repaint
  // 为 {500,600} 区间抖动（2026-11-10 提速 Phase 1 随机化，区间语义见 timing.test.ts）
  assert.equal(f.sleeps.length, EXTRA_PROBES + 5)
  assert.equal(f.sleeps.at(-1), BOTTOM_CONFIRM_DELAY)
  assert.ok(
    f.sleeps[0]! >= SCROLL_TOP_SETTLE_DELAY.min && f.sleeps[0]! <= SCROLL_TOP_SETTLE_DELAY.max,
    `回顶 settle 等待 ${f.sleeps[0]}ms 不在抖动区间`,
  )
  for (const ms of f.sleeps.slice(TOP.length, -1)) {
    assert.ok(
      ms >= SEGMENT_REPAINT_DELAY.min && ms <= SEGMENT_REPAINT_DELAY.max,
      `段间 repaint 等待 ${ms}ms 不在抖动区间`,
    )
  }
  assert.equal(f.stitchCalls.length, 1)
  assert.equal(f.stitchCalls[0]!.parts.length, 3)
  assert.match(f.stitchCalls[0]!.parts[0]!, /part-raw-0\.png$/)
  assert.match(f.stitchCalls[0]!.parts[2]!, /part-raw-2\.png$/)
  assert.deepEqual(f.stitchCalls[0]!.rect, CANVAS_RECT)
  assert.deepEqual(f.progress, ['stitch'])
  // P1 元信息：接缝错配率（fake 默认 0.08）低于可疑阈值 → 无可疑接缝
  assert.deepEqual(res.seamMis, [0.08, 0.08])
  assert.deepEqual(res.suspectSeams, [])
  // 拼接图字节随结果返回（供 base64 入库；临时文件已清理）
  assert.deepEqual(res.imageBuffer, STITCHED_PNG)
  const tmpDir = path.dirname(f.stitchCalls[0]!.parts[0]!)
  assert.equal(existsSync(tmpDir), false)
})

test('Phase 1 等待抖动：多次运行，settle/repaint 恒落区间、确认路径恒定值（随机性覆盖）', async () => {
  for (let round = 0; round < 8; round++) {
    const f = makeFake([1000, 2000, 3000, 3000, 3000])
    await makeReader(f).readResume()
    assert.equal(f.sleeps.length, EXTRA_PROBES + 5)
    for (const [i, ms] of f.sleeps.entries()) {
      if (i === TOP.length - 1) {
        assert.equal(ms, 1000) // 回顶确认额外等待重绘
      } else if (i === f.sleeps.length - 1) {
        assert.equal(ms, BOTTOM_CONFIRM_DELAY) // 到底确认路径不做随机化（判到底必须稳）
      } else {
        assert.ok(
          ms >= SCROLL_TOP_SETTLE_DELAY.min && ms <= SCROLL_TOP_SETTLE_DELAY.max,
          `第 ${round} 轮第 ${i} 个等待 ${ms}ms 不在 [${SCROLL_TOP_SETTLE_DELAY.min},${SCROLL_TOP_SETTLE_DELAY.max}] 抖动区间`,
        )
      }
    }
  }
})

test('单段：第 2 段即到底（简历一屏放得下），只拼 1 段（连续两次相同才确认）', async () => {
  const f = makeFake([1000, 1000, 1000]) // 第 2/3 次截图均与第 1 段相同
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, 1)
  assert.equal(res.bottomReached, true)
  assert.deepEqual(f.wheels, [...TOP, DOWN, DOWN])
  assert.equal(f.captures.length, EXTRA_PROBES + 3)
  assert.equal(f.stitchCalls[0]!.parts.length, 1)
  assert.deepEqual(res.seamMis, []) // 单段无接缝
  const tmpDir = path.dirname(f.stitchCalls[0]!.parts[0]!)
  assert.equal(existsSync(tmpDir), false)
})

test('① 字节相同 → sameView true → 确认再滚仍相同 → 到底：wheel 次数 = 回顶 + 推进 + 确认', async () => {
  const f = makeFake([5000, 5000, 5000])
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, 1)
  assert.equal(res.bottomReached, true)
  assert.equal(f.wheels.length, TOP.length + 2)
  assert.deepEqual(f.wheels.filter((w) => w.deltaY < 0), [DOWN, DOWN])
  assert.equal(f.sameViewCalls.length, 2)
})

test('② 滚动被吞恢复：字节相同 → 确认再滚后不同 → 确认截图入列继续（假到底不截断简历）', async () => {
  // cap1 字节同 cap0（滚轮被吞）→ sameView true → 确认滚动后 cap2=2000 不同 → cap2 入列继续；
  // 之后 cap3/cap4 连续与 cap2 相同 → 真到底
  const f = makeFake([1000, 1000, 2000, 2000, 2000])
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, 2) // parts = [cap0, cap2]；被吞的 cap1 与确认用的 cap3/cap4 均不入列
  assert.equal(res.bottomReached, true)
  assert.equal(f.captures.length, EXTRA_PROBES + 5)
  assert.match(f.stitchCalls[0]!.parts[0]!, /part-raw-0\.png$/)
  assert.match(f.stitchCalls[0]!.parts[1]!, /part-raw-2\.png$/) // 恢复的确认截图
  assert.equal(f.wheels.length, TOP.length + 4) // 回顶 + cap0 后推进 + 确认滚动 + cap2 后推进 + 确认滚动
  assert.equal(f.sameViewCalls.length, 3) // (cap1,cap0) (cap3,cap2) (cap4,cap2)
})

test('②b 字节相同但像素不同（canvas 重绘噪声）→ 不判到底，该段正常入列继续', async () => {
  const f = makeFake([1000, 1000, 3000, 3000, 3000])
  f.sameViewResults = [false, true, true] // cap1 像素不同 → 入列；cap3/cap4 连续相同 → 到底
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, 3) // parts = [cap0, cap1(字节同但像素异), cap2]
  assert.equal(res.bottomReached, true)
  assert.equal(f.wheels.length, TOP.length + 4)
  assert.equal(f.sameViewCalls.length, 3)
})

test('③ 字节差 ≥ epsilon 的相邻段严格比较画布，不调 sameView', async () => {
  // 恰好达到阈值，每段均有新内容。持续滚动时，上一入列段的原始画布不应反复解码。
  const sizes = Array.from({ length: 30 }, (_, i) => 1000 + i * 200)
  const f = makeFake(sizes)
  let crops = 0
  f.readerDeps.canvasPixels = buf => { crops++; return buf }
  const res = await makeReader(f).readResume()
  assert.equal(f.sameViewCalls.length, 0)
  assert.equal(crops, MAX_SEGMENTS)
  assert.equal(res.segments, MAX_SEGMENTS)
  assert.equal(res.bottomReached, false)
})

test('④ sameView 抛错（cv-segdiff.ps1 失败/裁剪越界）→ ResumeReadError fail-loud', async () => {
  const f = makeFake([1000, 1000])
  f.sameViewError = new Error('cv-segdiff.ps1 执行失败(exit=1): crop rect exceeds image')
  await assert.rejects(makeReader(f).readResume(), (e: unknown) => {
    assert.ok(e instanceof ResumeReadError)
    assert.match(e.message, /像素级同画面比对失败/)
    assert.match(e.message, /crop rect exceeds image/)
    return true
  })
  assert.equal(f.captures.length, EXTRA_PROBES + 2)
  assert.equal(f.stitchCalls.length, 0)
})

test('取消（signal 已 abort）：入口抛 CancelledError，不触达页面', async () => {
  const f = makeFake([1000])
  await assert.rejects(makeReader(f, { signal: AbortSignal.abort() }).readResume(), (e: unknown) => {
    assert.equal((e as Error).name, 'CancelledError')
    return true
  })
  assert.equal(f.wheels.length, 0)
  assert.equal(f.captures.length, 0)
})

test('取消（signal 在到底确认路径中触发）：确认滚动前检查，抛 CancelledError', async () => {
  const f = makeFake([1000, 1000])
  const controller = new AbortController()
  const orig = f.readerDeps.sameView
  f.readerDeps.sameView = async (a, b) => {
    controller.abort() // 首次像素确认即请求取消
    return orig(a, b)
  }
  await assert.rejects(makeReader(f, { signal: controller.signal }).readResume(), (e: unknown) => {
    assert.equal((e as Error).name, 'CancelledError')
    return true
  })
  assert.deepEqual(f.wheels, [...TOP, DOWN]) // 确认路径的额外滚动未发生
  assert.equal(f.captures.length, EXTRA_PROBES + 2)
})

for (const stage of ['补滚等待', '补滚比对相同', '补滚比对不同', '拼接前', '拼接中'] as const) {
  test(`取消读取（${stage}）：不再滚动、启动拼接或保存长图`, async () => {
    const f = makeFake([1000, 1000, 1000])
    const controller = new AbortController()
    const saveImageTo = path.join(os.tmpdir(), `boss-cv-cancel-${randomUUID()}.png`)
    const { sameView, stitch } = f.readerDeps
    f.readerDeps.sleep = async () => {
      if (stage === '补滚等待' && f.wheels.length === TOP.length + 2) controller.abort()
    }
    f.readerDeps.sameView = async (a, b) => {
      await sameView(a, b)
      if (f.sameViewCalls.length < 2) return true
      if (stage === '补滚比对相同' || stage === '补滚比对不同') controller.abort()
      return stage !== '补滚比对不同'
    }
    f.readerDeps.onProgress = () => { if (stage === '拼接前') controller.abort() }
    f.readerDeps.stitch = async (...args) => {
      if (stage === '拼接中') controller.abort()
      return stitch(...args)
    }
    try {
      await assert.rejects(makeReader(f, { signal: controller.signal }).readResume({ saveImageTo }), { name: 'CancelledError' })
      assert.deepEqual(f.wheels, [...TOP, DOWN, DOWN])
      if (stage === '补滚等待') assert.equal(f.captures.length, EXTRA_PROBES + 2)
      assert.equal(f.stitchCalls.length, stage === '拼接中' ? 1 : 0)
      assert.equal(existsSync(saveImageTo), false)
      assert.equal(existsSync(path.dirname(f.sameViewCalls[0]!.a)), false)
    } finally {
      await fs.rm(saveImageTo, { force: true })
    }
  })
}

test('saveImageTo：拼接图被复制到目标路径（内容一致）', async () => {
  const f = makeFake([1000, 1000, 1000])
  const saveTo = path.join(os.tmpdir(), `boss-cv-save-${randomUUID()}.png`)
  try {
    await makeReader(f).readResume({ saveImageTo: saveTo })
    assert.equal(existsSync(saveTo), true)
    assert.deepEqual(await fs.readFile(saveTo), STITCHED_PNG)
  } finally {
    await fs.rm(saveTo, { force: true }).catch(() => {})
  }
})

test(`⑥ 段数上限 MAX_SEGMENTS=${MAX_SEGMENTS}：一直不到底时最多 ${MAX_SEGMENTS} 段（防护），bottomReached=false`, async () => {
  const sizes = Array.from({ length: 30 }, (_, i) => 1000 + i * 500) // 每段字节差 ≥ 200 → 永不到底
  const f = makeFake(sizes)
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, MAX_SEGMENTS)
  assert.equal(res.bottomReached, false) // 未确认到底：调用方必须警告可能截断，绝不静默当完整简历
  assert.equal(f.captures.length, EXTRA_PROBES + MAX_SEGMENTS)
  assert.equal(f.sameViewCalls.length, 0) // 字节差 ≥ epsilon 不调容差比对
  assert.equal(f.stitchCalls[0]!.parts.length, MAX_SEGMENTS)
  assert.deepEqual(res.suspectSeams, []) // fake 默认接缝错配率 0.08 < 阈值
  // 最后一段入库后不再多滚：回顶 + 每段后滚 15 次
  assert.equal(f.wheels.length, TOP.length + MAX_SEGMENTS - 1)
  assert.deepEqual(
    f.wheels.filter((w) => w.deltaY < 0),
    Array.from({ length: MAX_SEGMENTS - 1 }, () => DOWN),
  )
  // 总截图次数安全上限（防确认路径死循环；正常路径数学上不可达，仅 belt-and-braces）
  assert.equal(MAX_CAPTURES, 2 * MAX_SEGMENTS + 8)
})

test('接缝错配率超阈值 → suspectSeams 元信息（调用方据此警告人工核对）', async () => {
  const f = makeFake([1000, 2000, 3000, 3000, 3000])
  f.seamMis = [0.5, 0.36] // 均超 SEAM_MIS_SUSPECT=0.35
  const res = await makeReader(f).readResume()
  assert.deepEqual(res.seamMis, [0.5, 0.36])
  assert.deepEqual(res.suspectSeams, [1, 2]) // 1-based 接缝序号
  assert.equal(SEAM_MIS_SUSPECT, 0.35)
})

test('去 OCR 化契约：readResume 结果不含任何文本字段（文本识别在云端）', async () => {
  const f = makeFake([1000, 2000, 3000, 3000, 3000])
  const res = await makeReader(f).readResume() as unknown as Record<string, unknown>
  for (const gone of ['text', 'chars', 'ocrEngine', 'ocrAccel', 'ocrEmptySegments', 'textSeamUnmatched']) {
    assert.equal(gone in res, false, `结果不应再含 ${gone}（本地 OCR 链路已下线）`)
  }
  // 只保留截图/拼接契约字段
  assert.deepEqual(
    Object.keys(res).sort(),
    ['bottomReached', 'height', 'imageBuffer', 'seamMis', 'segments', 'suspectSeams', 'width'],
  )
})

test('canvas 未找到 → ResumeReadError（fail-loud），不滚不截不拼', async () => {
  const f = makeFake([1000])
  const reader = new ResumeReader({
    ...f.readerDeps,
    snapshot: async () => canvasSnap({}), // 页面没有大 canvas（未打开简历详情）
    captureFullpage: async () => {
      throw new Error('不应被调用')
    },
    stitch: async () => {
      throw new Error('不应被调用')
    },
  })
  await assert.rejects(reader.readResume(), (e: unknown) => {
    assert.ok(e instanceof ResumeReadError)
    assert.match(e.message, /未找到简历详情画布/)
    return true
  })
  assert.equal(f.wheels.length, 0)
  assert.equal(f.captures.length, 0)
  assert.equal(f.stitchCalls.length, 0)
})


test('分段中原详情画布消失时停止采图，不把列表页当简历拼接', async () => {
  const fake = makeFake([1000, 2000])
  fake.readerDeps.snapshot = async () => fake.captures.length === 0 ? canvasSnap({ canvases: [CANVAS_BOUNDS] }) : canvasSnap({})
  await assert.rejects(makeReader(fake).readResume(), /原简历画布消失或几何已变化/)
  assert.equal(fake.captures.length, 1)
  assert.equal(fake.stitchCalls.length, 0)
})

// ---------- Phase 2 快照校验精简（设计 §3.3 决策 8：首段前后双校验基准，后续段仅截后一次） ----------

test('Phase 2 快照计数：回顶各帧双校验，正常 3 段的后续段和到底确认只需截后校验', async () => {
  const f = makeFake([1000, 2000, 3000, 3000, 3000]) // 场景与「正常 3 段」用例一致：3 段 + 2 张确认截图
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, 3)
  assert.equal(f.captures.length, EXTRA_PROBES + 5)
  assert.equal(f.snapshots, 1 + 2 * TOP.length + 1 + 1 + 1 + 1)
})

test('Phase 2 快照计数：打满 MAX_SEGMENTS 未到底时回顶双校验，后续段只需截后校验', async () => {
  const sizes = Array.from({ length: 30 }, (_, i) => 1000 + i * 500) // 每段字节差 ≥ 200，永不到底
  const f = makeFake(sizes)
  const res = await makeReader(f).readResume()
  assert.equal(res.segments, MAX_SEGMENTS)
  assert.equal(f.captures.length, EXTRA_PROBES + MAX_SEGMENTS)
  assert.equal(f.snapshots, 1 + 2 * TOP.length + (MAX_SEGMENTS - 1))
})

test('Phase 2 后续段截后画布几何变化 → ResumeReadError（单快照路径仍拦截，基准 activeRect）', async () => {
  const fake = makeFake([1000, 2000])
  const moved = canvasSnap({ canvases: [[50, 30, 727, 1237]] }) // 画布漂移 ≠ activeRect {0,0,727,1237}
  fake.readerDeps.snapshot = async () => fake.captures.length <= TOP.length ? canvasSnap({ canvases: [CANVAS_BOUNDS] }) : moved
  await assert.rejects(makeReader(fake).readResume(), (e: unknown) => {
    assert.ok(e instanceof ResumeReadError)
    assert.match(e.message, /分段采图期间原简历画布消失或几何已变化/)
    return true
  })
  assert.equal(fake.captures.length, EXTRA_PROBES + 2) // 第 2 段已截图，但截后校验拒绝 → 不写盘、不拼接
  assert.equal(fake.stitchCalls.length, 0)
})

test('Phase 2 后续段截后画布消失 → ResumeReadError（不把列表页当简历拼接）', async () => {
  const fake = makeFake([1000, 2000])
  fake.readerDeps.snapshot = async () => fake.captures.length <= TOP.length ? canvasSnap({ canvases: [CANVAS_BOUNDS] }) : canvasSnap({})
  await assert.rejects(makeReader(fake).readResume(), /分段采图期间原简历画布消失或几何已变化/)
  assert.equal(fake.captures.length, EXTRA_PROBES + 2)
  assert.equal(fake.stitchCalls.length, 0)
})

test('Phase 2 后续段截后被弹窗遮挡 → ResumeObstructedError（截后遮挡断言仍全量执行）', async () => {
  const fake = makeFake([1000, 2000])
  fake.readerDeps.snapshot = async () => fake.captures.length <= TOP.length ? canvasSnap({ canvases: [CANVAS_BOUNDS] }) : obstructedSnap()
  await assert.rejects(makeReader(fake).readResume(), (e: unknown) => {
    assert.ok(e instanceof ResumeObstructedError)
    assert.match(e.message, /原简历采集区域被上层弹窗遮挡/)
    return true
  })
  assert.equal(fake.captures.length, EXTRA_PROBES + 2) // 截图已发生但被截后遮挡断言拦下，不入列
  assert.equal(fake.stitchCalls.length, 0)
})
