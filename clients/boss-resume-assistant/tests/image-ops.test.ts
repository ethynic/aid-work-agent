/** imageOps 的 Node 回归测试。 */
import assert from 'node:assert/strict'
import { existsSync, mkdtempSync, rmSync, writeFileSync, readFileSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import zlib from 'node:zlib'
import {
  decodePng,
  segdiffMisrate,
  encodePng,
  cropRect,
  downscaleToWidth180,
  findOverlap,
  mathRoundHalfEven,
  stitchVertical,
  stitchPartsImage,
  regionExactEqual,
  regionExactEqualFiles,
  ImageOpsError,
  type RgbaImage,
} from '../src/main/boss/imageOps.js'
import { sameViewAt, stitchParts } from '../src/main/operations/bossResumeDetail.js'

// ---------------------------------------------------------------------------
// 合成图工具（确定性 PRNG；不含任何真实简历内容）
// ---------------------------------------------------------------------------

function mulberry32(seed: number): () => number {
  let s = seed | 0
  return () => {
    s = (s + 0x6d2b79f5) | 0
    let t = Math.imul(s ^ (s >>> 15), 1 | s)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

function baseResumeLike(width: number, totalHeight: number, seed = 42): Buffer {
  /** 仿简历画布：按 40 行「文字块」伪随机取色（块间色差 ≫ 60 保证错位即可判错配，块内
   * 平滑保证真对齐 mis≈0 不受降采样盒相位影响；块色由块号散列 → 无周期性，对齐唯一）。 */
  const px = Buffer.alloc(width * totalHeight * 4)
  const rnd = mulberry32(seed)
  const bandH = 40
  for (let y = 0; y < totalHeight; y++) {
    const band = Math.floor(y / bandH)
    const r0 = (band * 89 + seed) % 256
    const g0 = (band * 157 + seed * 3) % 256
    const b0 = (band * 233 + seed * 7) % 256
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 4
      const stroke = ((x * 13 + band * 7) % 53) < 26 ? 70 : 0   // 块内横向笔画纹理（随块变化）
      px[i] = Math.max(0, Math.min(255, r0 - stroke))
      px[i + 1] = Math.max(0, Math.min(255, g0 - stroke))
      px[i + 2] = Math.max(0, Math.min(255, b0 - stroke))
      px[i + 3] = 255
      if (rnd() < 0.01) px[i] = px[i]! ^ 0x03
    }
  }
  return px
}

function noiseImage(width: number, height: number, seed: number): Buffer {
  const px = Buffer.alloc(width * height * 4)
  const rnd = mulberry32(seed)
  for (let i = 0; i < width * height; i++) {
    px[i * 4] = rnd() * 256 | 0
    px[i * 4 + 1] = rnd() * 256 | 0
    px[i * 4 + 2] = rnd() * 256 | 0
    px[i * 4 + 3] = 255
  }
  return px
}

/** 从底图截取段图：段 k 显示底图行 [k*step, k*step+H)（已知重叠 = H - step） */
function segmentOf(base: Buffer, width: number, segHeight: number, step: number, k: number): RgbaImage {
  const start = k * step
  const data = Buffer.alloc(width * segHeight * 4)
  base.copy(data, 0, start * width * 4, (start + segHeight) * width * 4)
  return { width, height: segHeight, data }
}

/** 单像素增量（dr/dg/db/da，钳到 0..255）；构造区域内外/通道级最小差异 */
function withPixelDelta(img: RgbaImage, x: number, y: number, dr: number, dg: number, db: number, da = 0): RgbaImage {
  const data = Buffer.from(img.data)
  const i = (y * img.width + x) * 4
  data[i] = Math.max(0, Math.min(255, data[i]! + dr))
  data[i + 1] = Math.max(0, Math.min(255, data[i + 1]! + dg))
  data[i + 2] = Math.max(0, Math.min(255, data[i + 2]! + db))
  data[i + 3] = Math.max(0, Math.min(255, data[i + 3]! + da))
  return { width: img.width, height: img.height, data }
}

// ---------------------------------------------------------------------------
// 纯 Node 单测（无 PS，恒跑）
// ---------------------------------------------------------------------------

test('mathRoundHalfEven 复刻 .NET Math.Round（银行家舍入）', () => {
  assert.equal(mathRoundHalfEven(0.5), 0)
  assert.equal(mathRoundHalfEven(1.5), 2)
  assert.equal(mathRoundHalfEven(2.5), 2)
  assert.equal(mathRoundHalfEven(3.5), 4)
  assert.equal(mathRoundHalfEven(2.4), 2)
  assert.equal(mathRoundHalfEven(2.6), 3)
  assert.equal(mathRoundHalfEven(0), 0)
  // o = round(bestO*W/180) 的典型 tie：bestO=150, W=727 → 605.83；bestO=90·? 制造 .5：150*727/180 = 605.833
  // 直接验证 606.5 → 606（偶）、605.5 → 606
  assert.equal(mathRoundHalfEven(606.5), 606)
  assert.equal(mathRoundHalfEven(605.5), 606)
})

test('PNG 编解码 roundtrip（自适应滤镜）', () => {
  const img = { width: 61, height: 43, data: noiseImage(61, 43, 7) }
  const png = encodePng(img)
  const back = decodePng(png)
  assert.equal(back.width, 61)
  assert.equal(back.height, 43)
  assert.ok(back.data.equals(img.data))
})

test('decodePng 拒绝非 8-bit / 隔行 / 非 PNG 输入（fail-loud，不静默降级）', () => {
  assert.throws(() => decodePng(Buffer.from('not a png')), ImageOpsError)
  const img = { width: 4, height: 4, data: Buffer.alloc(4 * 4 * 4, 255) }
  const png = encodePng(img)
  // 篡改 bitDepth=16
  png[24] = 16
  assert.throws(() => decodePng(png), /位深/)
  const png2 = encodePng({ width: 4, height: 4, data: Buffer.alloc(4 * 4 * 4, 255) })
  png2[28] = 1 // interlace
  assert.throws(() => decodePng(png2), /隔行/)
})

test('cropRect 裁剪与越界 fail-loud（ps1 exit 1 语义）', () => {
  const img = { width: 100, height: 80, data: noiseImage(100, 80, 3) }
  const crop = cropRect(img, 10, 20, 50, 60)
  assert.equal(crop.width, 50)
  assert.equal(crop.height, 60)
  assert.equal(crop.data[(5 * 50 + 5) * 4], img.data[((20 + 5) * 100 + 10 + 5) * 4])
  assert.throws(() => cropRect(img, 10, 20, 91, 60), /超出图像/)
  assert.throws(() => cropRect(img, -1, 0, 10, 10), /X\/Y/)
  assert.throws(() => cropRect(img, 0, 0, 0, 10), /W\/H/)
})

test('downscaleToWidth180：常量图不变、宽恒 180、高按银行家舍入', () => {
  const flat = { width: 727, height: 1237, data: (() => { const b = Buffer.alloc(727 * 1237 * 4); for (let i = 0; i < 727 * 1237; i++) { b[i * 4] = 90; b[i * 4 + 1] = 120; b[i * 4 + 2] = 200; b[i * 4 + 3] = 255 } return b })() }
  const small = downscaleToWidth180(flat)
  assert.equal(small.width, 180)
  assert.equal(small.height, 306)
  for (let i = 0; i < 180 * 306; i++) {
    assert.equal(small.data[i * 4], 90)
    assert.equal(small.data[i * 4 + 1], 120)
    assert.equal(small.data[i * 4 + 2], 200)
  }
  // 高度 tie 案例：h*180/w = k+0.5 时取偶（1237*180/727=306.06→306；构造 359*180/716=90.225…）
  const img2 = { width: 716, height: 359, data: Buffer.alloc(716 * 359 * 4) }
  assert.equal(downscaleToWidth180(img2).height, 90)
})

test('findOverlap / stitchVertical 纯函数：已知平移恢复重叠与总高', () => {
  const W = 727, H = 900, step = 360
  const base = baseResumeLike(W, H + step, 11)
  const a = segmentOf(base, W, H, step, 0)
  const b = segmentOf(base, W, H, step, 1)
  const r = findOverlap(a, b)
  assert.deepEqual(r, { overlap: H - step, mis: 0 })
  const stitched = stitchVertical([a, b], [r.overlap])
  assert.equal(stitched.width, W)
  assert.equal(stitched.height, H + step)
  assert.ok(stitched.data.equals(base))
})

test('设备宽 1548 的三段简历：常规接缝取整和 85 行短尾均不重复正文', () => {
  const width = 1548, height = 2456
  const base = baseResumeLike(width, 4208)
  const parts = [0, 1667, 1752].map(y => segmentOf(base, width, height, y, 1))
  const seams = parts.slice(1).map((part, i) => findOverlap(parts[i]!, part))
  assert.deepEqual(seams, [{ overlap: 789, mis: 0 }, { overlap: 2371, mis: 0 }])
  const stitched = stitchVertical(parts, seams.map(s => s.overlap))
  assert.equal(stitched.height, 4208)
  assert.ok(stitched.data.equals(base))
})

for (const pattern of [20, 17, '非周期文字'] as const) {
  test(`相似的局部内容误导降采样时仍可找回 1833 行重叠：${pattern}`, () => {
    const width = 1548, height = 2456, step = 623, total = height + step
    const base = Buffer.alloc(width * total * 4, 255)
    const rnd = mulberry32(42)
    const ink = Buffer.from([42, 42, 42, 255])
    if (pattern === '非周期文字') {
      // 行距、行宽与字块内的横画都不同，白底留空。
      for (let top = 20; top < total - 24; top += 30 + Math.floor(rnd() * 26)) {
        const right = 100 + Math.floor(rnd() * (width - 160))
        for (let x = 40; x < right; x += 20) {
          const strokes = 1 + Math.floor(rnd() * 6)
          for (let i = 0; i < strokes; i++) {
            const y = top + Math.floor(rnd() * 17)
            base.fill(ink, (y * width + x) * 4, (y * width + x + 16) * 4)
          }
        }
      }
    } else {
      for (let y = 0; y < total; y += pattern) {
        const color = Buffer.from([rnd() * 256, rnd() * 256, rnd() * 256, 255])
        base.fill(color, y * width * 4, Math.min(total, y + pattern) * width * 4)
      }
    }
    // 末尾 292 行与下一屏开头局部相似，但左栏不同，不应取代有完整原图证据的长接缝。
    base.copy(base, (height - 292) * width * 4, step * width * 4, (step + 292) * width * 4)
    const left = pattern === '非周期文字' ? 55 : 227
    for (let y = height - 292; y < height; y++) base.fill(ink, y * width * 4, (y * width + left) * 4)
    const a = segmentOf(base, width, height, step, 0), b = segmentOf(base, width, height, step, 1)
    for (let i = step * width * 4; i < a.data.length; i += 4 * 499) a.data[i] = a.data[i]! ^ 255
    const seam = findOverlap(a, b)
    assert.deepEqual(seam, { overlap: 1833, mis: 0 })
    assert.ok(stitchVertical([a, b], [seam.overlap]).data.equals(base))
  })
}

/** 20 行色带的不同局部在 RGB 容差内近似，只有真实平移才逐字节一致。 */
function similarBands(width: number, height: number, color: number[], period = Infinity): Buffer {
  const base = Buffer.alloc(width * height * 4)
  for (let y = 0; y < height; y += 20) {
    const band = (y / 20) % period
    const rgba = Buffer.from([...color.map(n => n * band % 256), 255])
    base.fill(rgba, y * width * 4, Math.min(y + 20, height) * width * 4)
  }
  return base
}

for (const start of [1666, 1667]) {
  test(`抽样零错配并列：第二屏起点 ${start}，短尾唯一精确匹配时不重复正文`, () => {
    const width = 1548, height = 2456
    const base = similarBands(width, height + 1752, [83, 139, 229])
    const parts = [0, start, 1752].map(y => segmentOf(base, width, height, y, 1))
    const seams = parts.slice(1).map((b, i) => findOverlap(parts[i]!, b))
    assert.deepEqual(seams, [{ overlap: height - start, mis: 0 }, { overlap: height - (1752 - start), mis: 0 }])
    assert.ok(stitchVertical(parts, seams.map(s => s.overlap)).data.equals(base))
  })
}

test('抽样零错配并列：常规接缝仅在 RGBA 全等时以 951 行替代 211 行', () => {
  const width = 760, height = 1237, step = 286
  const base = similarBands(width, height + step, [69, 89, 173])
  const a = segmentOf(base, width, height, step, 0), b = segmentOf(base, width, height, step, 1)
  assert.deepEqual(findOverlap(a, b), { overlap: 951, mis: 0 })
  assert.deepEqual(findOverlap(a, withPixelDelta(b, 0, 0, 0, 0, 0, -1)), { overlap: 211, mis: 0 })
})

test('原图周期为 2100 行，270 和 2370 行都精确匹配时保持粗定位', () => {
  const width = 1548, height = 2456
  const base = similarBands(width, height + 1752, [83, 139, 229], 105)
  const a = segmentOf(base, width, height, 1666, 1), b = segmentOf(base, width, height, 1752, 1)
  assert.deepEqual(findOverlap(a, b), { overlap: 267, mis: 0.27 })
})

test('末段轻微重绘后仍按已知平移拼接，保留尾段末行', () => {
  const width = 760, height = 1264, step = 39
  const base = baseResumeLike(width, height + step)
  const a = segmentOf(base, width, height, step, 0), b = segmentOf(base, width, height, step, 1)
  for (let i = 0; i < b.data.length; i += 4 * 499) b.data[i] = b.data[i]! ^ 255
  const seam = findOverlap(a, b)
  assert.deepEqual(seam, { overlap: height - step, mis: 0 })
  const stitched = stitchVertical([a, b], [seam.overlap])
  assert.ok(stitched.data.equals(Buffer.concat([base.subarray(0, step * width * 4), b.data])))
})

test('短尾段与其他重叠高度同为周期图，不扩大原有重叠删去内容', () => {
  const width = 360, height = 600
  const band = noiseImage(width, 10, 17)
  const base = Buffer.alloc(width * 2 * height * 4).fill(band)
  const a = segmentOf(base, width, height, 20, 0), b = segmentOf(base, width, height, 20, 1)
  assert.deepEqual(findOverlap(a, b), { overlap: 60, mis: 0 })
})

test('白底上仅一条短线，不足以证明两张图几乎全部重叠', () => {
  const width = 720, height = 1200
  const base = Buffer.alloc(width * (height + 33) * 4, 255)
  base.fill(0, (260 * width + 300) * 4, (260 * width + 400) * 4)
  const a = segmentOf(base, width, height, 33, 0), b = segmentOf(base, width, height, 33, 1)
  assert.deepEqual(findOverlap(a, b), { overlap: 120, mis: 0 })
})

test('零错配并列时按原图复核：六行色带跨五个接缝不重复像素行', () => {
  const width = 360, height = 2100, bandBytes = 6 * width * 4
  const colors = noiseImage(1, height / 6, 42)
  const base = Buffer.alloc(width * height * 4)
  for (let i = 0; i < height / 6; i++) {
    base.fill(colors.subarray(i * 4, i * 4 + 4), i * bandBytes, (i + 1) * bandBytes)
  }
  const parts = Array.from({ length: 6 }, (_, i) => segmentOf(base, width, 600, 300, i))
  const overlaps = parts.slice(1).map((b, i) => findOverlap(parts[i]!, b).overlap)
  const stitched = stitchVertical(parts, overlaps)
  assert.equal(stitched.height, height)
  assert.ok(stitched.data.equals(base))
  // 仅 alpha 改变，降采样仍然并列，但原图无精确匹配，沿用首个候选。
  const redraw = withPixelDelta(parts[1]!, 0, 0, 0, 0, 0, -1)
  assert.deepEqual(findOverlap(parts[0]!, redraw), { overlap: 296, mis: 0 })
})

test('整片白色的多个重叠高度都完全一致，保留最早的候选', () => {
  const white = { width: 360, height: 600, data: Buffer.alloc(360 * 600 * 4, 255) }
  assert.deepEqual(findOverlap(white, white), { overlap: 60, mis: 0 })
  // 所有接缝都错配时，不能把并列误认为零错配。
  const black = { ...white, data: Buffer.alloc(white.data.length) }
  assert.deepEqual(findOverlap(white, black), { overlap: 60, mis: 1 })
})

test('sameViewAt / stitchParts 调用方契约（Node 通道，无 PS）', async () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'image-ops-contract-'))
  try {
    const img = { width: 64, height: 48, data: baseResumeLike(64, 48, 5) }
    const fileA = path.join(dir, 'a.png')
    const fileB = path.join(dir, 'b.png')
    writeFileSync(fileA, encodePng(img))
    writeFileSync(fileB, encodePng(img))
    const rect = { x: 0, y: 0, w: 64, h: 48 }
    assert.equal(await sameViewAt(fileA, fileB, rect), true)
    const out = path.join(dir, 'stitched.png')
    assert.deepEqual(await stitchParts([fileA], rect, out), { width: 64, height: 48, overlaps: [], seamMis: [] })
    assert.ok(existsSync(out))
    // 裁剪越界 → ResumeReadError fail-loud（对应 ps1 exit 1 包装路径）
    await assert.rejects(sameViewAt(fileA, fileB, { x: 0, y: 0, w: 65, h: 48 }), /裁剪区域|比对失败/)
    await assert.rejects(stitchParts([fileA], { x: 1, y: 1, w: 64, h: 48 }, out), /裁剪区域|拼接失败/)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('regionExactEqual：区域全等 / 区域外噪声 / alpha 通道 + 非法区域 fail-loud（visual-region-compare.ps1 语义）', () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'image-ops-region-'))
  try {
    const img: RgbaImage = { width: 40, height: 40, data: noiseImage(40, 40, 55) }
    const rect = { x: 4, y: 4, w: 32, h: 32 }
    assert.equal(regionExactEqual(img, img, rect), true)
    // 区域外差异（光标/插入符像素）不进入比较；区域首/末像素与 alpha-only 差异均判不等
    assert.equal(regionExactEqual(img, withPixelDelta(img, 3, 4, 40, 0, 0), rect), true)
    assert.equal(regionExactEqual(img, withPixelDelta(img, 36, 5, 0, -40, 0), rect), true)
    assert.equal(regionExactEqual(img, withPixelDelta(img, 4, 4, 1, 0, 0), rect), false)
    assert.equal(regionExactEqual(img, withPixelDelta(img, 35, 35, 0, 1, 0), rect), false)
    assert.equal(regionExactEqual(img, withPixelDelta(img, 20, 20, 0, 0, 0, -1), rect), false)
    // 文件级：合法路径 + 各非法口径（对应 ps1 单一 'Invalid visual comparison region' / 加载失败 exit 1）
    const fileA = path.join(dir, 'a.png')
    const fileB = path.join(dir, 'b.png')
    writeFileSync(fileA, encodePng(img))
    writeFileSync(fileB, encodePng(img))
    const read = (f: string) => readFileSync(f)
    assert.equal(regionExactEqualFiles(fileA, fileB, rect, read), true)
    assert.equal(regionExactEqualFiles(fileA, fileB, { x: 0, y: 0, w: 32, h: 1 }, read), true)
    // ps1 [int] 绑定口径：小数经 double→Math.Round 银行家舍入强转（4.5→4、5.5→6）
    assert.equal(regionExactEqualFiles(fileA, fileB, { x: 4.5, y: 4, w: 32, h: 32 }, read), true)
    assert.equal(regionExactEqualFiles(fileA, fileB, { x: 5.5, y: 4.4, w: 32, h: 32 }, read), true)
    assert.throws(() => regionExactEqualFiles(fileA, fileB, { x: 0, y: 0, w: 33, h: 32 }, read), /Invalid visual comparison region/)
    assert.throws(() => regionExactEqualFiles(fileA, fileB, { x: 0, y: 0, w: 32, h: 0 }, read), /Invalid visual comparison region/)
    assert.throws(() => regionExactEqualFiles(fileA, fileB, { x: -1, y: 0, w: 32, h: 32 }, read), /Invalid visual comparison region/)
    assert.throws(() => regionExactEqualFiles(fileA, fileB, { x: 9, y: 9, w: 32, h: 32 }, read), /Invalid visual comparison region/)
    assert.throws(() => regionExactEqualFiles(fileA, fileB, { x: Number.NaN, y: 4, w: 32, h: 32 }, read), /Invalid visual comparison region/)
    const mismatched = path.join(dir, 'mismatched.png')
    writeFileSync(mismatched, encodePng({ width: 40, height: 41, data: noiseImage(40, 41, 56) }))
    assert.throws(() => regionExactEqualFiles(fileA, mismatched, rect, read), /Invalid visual comparison region/)
    assert.throws(() => regionExactEqualFiles(fileA, path.join(dir, 'missing.png'), rect, read), ImageOpsError)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('性能：7 段 760x1264 拼接（Node 通道毫秒~百毫秒级，不劣于 ps1 降采样口径）', { timeout: 120_000 }, () => {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'image-ops-perf-'))
  try {
    const W = 760, H = 1264, step = 632
    const base = baseResumeLike(W, H + step * 6, 9)
    const files: string[] = []
    for (let k = 0; k < 7; k++) {
      const f = path.join(dir, `seg-${k}.png`)
      writeFileSync(f, encodePng(segmentOf(base, W, H, step, k)))
      files.push(f)
    }
    const out = path.join(dir, 'stitched.png')
    const t0 = process.hrtime.bigint()
    const r = stitchPartsImage(files, { x: 0, y: 0, w: W, h: H }, out, { readFile: (f) => readFileSync(f), writeFile: (f, d) => writeFileSync(f, d) })
    const ms = Number(process.hrtime.bigint() - t0) / 1e6
    assert.equal(r.overlaps.length, 6)
    assert.equal(r.width, W)
    // 总高自洽：H + Σ(H - ovl)（对齐值由内容决定，不预设步距）
    assert.equal(r.height, 7 * H - r.overlaps.reduce((a, o) => a + o, 0))
    // ps1 同输入实测 ~秒级；Node 需求：760xN 长图毫秒~百毫秒级。上限放宽到 3s 防 CI 抖动。
    assert.ok(ms < 3000, `拼接耗时 ${ms.toFixed(0)}ms 超上限`)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

// ---- 首行滤镜解码回归（2026-10-21 外部评审 P1）----
// fixture 由 python 标准库（zlib/struct/binascii.crc32）独立编码生成，不依赖本模块自编码回环；
// 首行 Up/Average/Paeth 在 PNG 规格里上方像素按全 0——曾因空 prevRow（undefined→NaN）解码错。

const FIRST_ROW_FILTER_FIXTURES: Record<string, { w: number; h: number; rgba: number[] }> = {
  up3x2: {
    w: 3, h: 2,
    rgba: [10,20,30,255, 40,50,60,255, 70,80,90,255, 1,2,3,255, 4,5,6,255, 7,8,9,255],
  },
  avg3x2: {
    w: 3, h: 2,
    rgba: [17,99,200,255, 3,128,255,255, 60,61,62,255, 9,8,7,255, 6,5,4,255, 3,2,1,255],
  },
  paeth4x3: {
    w: 4, h: 3,
    rgba: [
      5,250,7,255, 200,100,50,255, 1,2,3,255, 254,253,252,255,
      11,22,33,255, 44,55,66,255, 77,88,99,255, 10,20,30,255,
      255,0,128,255, 64,64,64,255, 7,7,7,255, 200,200,1,255,
    ],
  },
}
const FIXTURE_PNG: Record<string, string> = {
  up3x2: 'iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAHElEQVR4nGPiEpHTMLJxC4hiYGRiZmFlY+fgBAAY5wHyogkEjAAAAABJRU5ErkJggg==',
  avg3x2: 'iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAHElEQVR4nGMWTD7x23+29d/9DJwc7GysLMxMjABKyQVJe6QERgAAAABJRU5ErkJggg==',
  paeth4x3: 'iVBORw0KGgoAAAANSUhEUgAAAAQAAAADCAIAAAA7ljmRAAAAMElEQVR4nGNh/cV+OEvbct7Fv79/MnCLKeqYO/lGJHOJyDH8Z2hwcHBgZ2c/cYIRAB7TDQykBOIrAAAAAElFTkSuQmCC',
  repA: 'iVBORw0KGgoAAAANSUhEUgAAAAgAAAADCAIAAAAhqtkfAAAAMElEQVR4nGP5//8/Axhwi8rv27rG3My0sbHx1u07LEzMLAwwYGlpCWezsLEiJJABAIZpCuGo+DKJAAAAAElFTkSuQmCC',
  repB: 'iVBORw0KGgoAAAANSUhEUgAAAAgAAAADCAIAAAAhqtkfAAAAMklEQVR4nGP59+8/IyMDEHCLyu/busbczLSxsfHW7TsszCwsDDBgaWkJZ7OwsSIkkAEAhsQK4wY+G1AAAAAASUVORK5CYII=',
}

for (const [name, expected] of Object.entries(FIRST_ROW_FILTER_FIXTURES)) {
  test(`首行 ${name.startsWith('up') ? 'Up' : name.startsWith('avg') ? 'Average' : 'Paeth'} 滤镜解码：上方像素按全 0（独立 fixture）`, () => {
    const img = decodePng(Buffer.from(FIXTURE_PNG[name]!, 'base64'))
    assert.equal(img.width, expected.w)
    assert.equal(img.height, expected.h)
    assert.deepEqual([...img.data], expected.rgba)
  })
}

test('首行 Paeth 轻微重绘（255→254）sameView 判定不翻转（评审复现最小化）', () => {
  const a = decodePng(Buffer.from(FIXTURE_PNG.repA!, 'base64'))
  const b = decodePng(Buffer.from(FIXTURE_PNG.repB!, 'base64'))
  // 两图仅首行一个像素通道 255→254（差 1 << 容差 60）：正确解码下 misrate 必为 0，
  // 修复前首行 Paeth 解码错会产生大量假差异（评审实测 727x1237 样本 misrate 0.0305 误判不同画面）
  const misrate = segdiffMisrate(a, b, { x: 0, y: 0, w: a.width, h: a.height })
  assert.equal(misrate, 0)
})

// ---- PNG 编码 CRC 回归（2026-10-21 外部评审 P1）----
// crc32 表索引曾缺 & 0xff 导致全部 chunk CRC 错（Pillow UnidentifiedImageError，
// 云端 slice_stitched_image 识别前置失败）。用 node:zlib 的 crc32 做独立校验源。

test('encodePng 输出的每个 chunk CRC 正确（node:zlib.crc32 独立校验）', () => {
  const w = 7, h = 5
  const data = Buffer.alloc(w * h * 4)
  for (let i = 0; i < data.length; i++) data[i] = (i * 37 + 11) & 0xff
  const png = encodePng({ width: w, height: h, data })
  let pos = 8
  let chunks = 0
  while (pos + 12 <= png.length) {
    const length = png.readUInt32BE(pos)
    const typeAndData = png.subarray(pos + 4, pos + 8 + length)
    const stored = png.readUInt32BE(pos + 8 + length)
    assert.equal(stored, zlib.crc32(typeAndData), `chunk #${chunks}（${png.subarray(pos + 4, pos + 8).toString('ascii')}）CRC 与 zlib.crc32 不一致`)
    chunks++
    pos += 12 + length
  }
  assert.ok(chunks >= 3, `至少 IHDR/IDAT/IEND 三块（got ${chunks}）`)
})
