# content.json 契约与容量约束（对接 pptx-vi-gen）

用途：策划稿转写为 `content.json` 时查阅。本文件是 `pptx-vi-gen` 技能 `references/usage.md` 的策划侧精简版 + **实测容量上限**；完整字段说明以 `pptx-vi-gen-1.0.0/references/usage.md` 为权威来源。

## 顶层结构

```json
{
  "theme": "business_navy",
  "master": "side_rail",
  "colors": {"bg": "#0B1E3A", "accent": "#FFB545", "accent2": "#4FA8FF", "ink": "#F5F7FA"},
  "slides": [ {"role": "cover", "...": "..."} ]
}
```

- `theme`：`business_navy`（默认）/ `creative_amber` / `tech_dark` / `minimal_gray`。
- `master`：120 种 = 100 几何 + 20 图片（`photo_*`，封面/目录带全幅背景图），默认 `side_rail`；常用 `top_band`（汇报）、`diagonal_cut`（发布会）、`bento_grid`（产品）、`card_stack`（方案套餐）、`data_wall`（数据看板）。完整清单见 `pptx-vi-gen-1.0.0/references/master-catalog.md`。
- `colors`：`bg` 与 `ink` 对比度须 ≥4.5:1；`accent` 只用于强调。
- **模板来源**：客户上传模板 → 出片传 `--template`，content 不写 `colors`；**无模板** → 顶层 `theme` / `master` / `colors` 三项必填，是唯一视觉来源，选择方法见 `references/theme-selection.md`。

## 角色字段速查（14 种 role）

| role | 必填字段 | 可选字段 |
|---|---|---|
| `cover` | `title` | `subtitle` `date` `org` `bg_image` `bg_image_tag`（仅 photo_* 母版） |
| `toc` | `items` | `title` `lead` `columns` `org` |
| `section` | `title` | `no` `lead` `org` |
| `bullets` | `title` `items[{h,d}]` | `lead` `variant` `org` |
| `stats` | `title` `stats[{num,label,desc}]` | `lead` `variant` `org` |
| `twocol` | `title` `left{h,items[]}` `right{h,items[]}` | `lead` `variant` `org` |
| `image` | `title` | `image` `caption` `lead` `org` |
| `table` | `title` `head[]` `rows[[]]` | `lead` `caption` `variant` |
| `image_text` | `title` | `image` `side` `h` `points[{h,d}]` `chips` `lead` `variant` |
| `image_grid` | `title` `images[{src,caption}]` | `caption` `lead` `variant` |
| `timeline` | `title` `items[{t,h,d}]` | `lead` `variant` |
| `process` | `title` `steps[{h,d}]` | `lead` `variant` |
| `quote` | `quote` | `author` `title` `variant` |
| `end` | — | `title` `subtitle` `contact` |

## 变体 → 容量上限（关键：硬上限超限会被静默截断）

> 下表来自 pptx-vi-gen 渲染器源码实测（`native.py` 的 `[:N]` 切片）与版式目录（`variant_catalog.py` 的 `n_seg`）。**标"截断"的条目超出上限时渲染器只取前 N 条，多余内容不会显示，也不会报错。** 转写 content.json 前必须逐页核对。

| role.variant | 容量 | 类型 | 说明 |
|---|---|---|---|
| `bullets.stack` | 2–6 | 建议 | 不截断，超过 6 条行高过小 |
| `bullets.cards` | ≤4 | **截断** | 源码 `items[:4]` |
| `bullets.image_text` | ≤4 | **截断** | `points[:4]`；`chips` ≤2 |
| `bullets.image_grid` | ≤4 | **截断** | `points[:4]` |
| `bullets.icon_grid` | ≤4 | **截断** | `items[:4]` |
| `bullets.pyramid` | ≤4 | **截断** | `items[:4]` |
| `bullets.icon_rows` | 2–7 | 建议 | 图标横条行，动态布局不截断 |
| `bullets.icon_cols` | 3–5 | **截断** | `items[:5]` |
| `bullets.icon_tiles` | 2–7 | 建议 | 动态布局 |
| `bullets.tiles` | 2–7 | 建议 | 编号方格，动态布局 |
| `bullets.ladder` | 3–5 | **截断** | `items[:5]` |
| `bullets.hex6` | 恒 6 | 补占位 | 不足 6 条自动补占位项 |
| `stats.cards` | 2–4 | 建议 | 动态布局 |
| `stats.compare` | 2–6 | 建议 | 动态布局 |
| `stats.hero_number` | 1 主 + ≤4 副 | 建议 | 副指标过多会拥挤 |
| `stats.dashboard` | 3–4 | **截断** | `stats[:4]` |
| `stats.icon_cards` | 2–4 | **截断** | `stats[:4]` |
| `stats.strip` | 3–6 | **截断** | `stats[:6]` |
| `twocol.*`（三种） | 每栏 ≤4 | stack/versus **截断** | 每栏 `items[:4]`；cards 动态 |
| `image_text.side` | ≤4 | 建议 | points 动态布局 |
| `image_text.overlay` | ≤4 | **截断** | `points[:4]` |
| `image_text.split_2_1` | ≤3 | 建议 | 杂志式分栏 |
| `image_grid.grid` | 2–4 张 | 硬约束 | 4 张=2×2、3 张=1×3、2 张=1×2 |
| `image_grid.mosaic` | 3 张 | 硬约束 | 第 1 张为主图 |
| `image_grid.film_strip` | 3 张 | 硬约束 | 横向三格连排 |
| `timeline.axis` | 3–5 | 建议 | 动态布局 |
| `timeline.cards` | 3–4 | 建议 | 动态布局 |
| `timeline.roadmap` | 恒 4 | 补占位 | 固定四象限，不足补占位 |
| `timeline.dense` | 4–7 | **截断** | `items[:7]` |
| `process.cards` | 2–4 | 建议 | 动态布局 |
| `process.rail` | 3–5 | 建议 | 动态布局 |
| `process.funnel` | 3–5 | **截断** | `steps[:5]` |
| `process.loop` | 3–5 | **截断** | 源码 `steps[:5]`（目录标 6，以渲染器实测为准） |
| `process.chevron` | 3–6 | **截断** | `steps[:6]` |
| `process.grid` | 4–6 | **截断** | `steps[:6]` |
| `quote.*` / `cover` / `section` / `end` | 无条目 | — | — |
| `table.*` | 列 ≤6，行建议 ≤8 | 建议 | 列多自动缩字号（最小 8pt） |
| `toc` | ≤6 单列，≥7 自动两列 | 建议 | 不截断 |

**超限处理**：优先拆成两页；确实是并列清单且条数 >4 时，改用 `bullets.stack`（建议 ≤6）或 `bullets.icon_rows`（2–7），或把同类项合并成 4 条。

## 变体选择依据（43 种）

| role | 合法 variant（首个为默认） |
|---|---|
| `bullets` | `stack` `cards` `image_text` `image_grid` `icon_grid` `pyramid` `icon_rows` `icon_cols` `icon_tiles` `tiles` `ladder` `hex6` |
| `stats` | `cards` `compare` `hero_number` `dashboard` `icon_cards` `strip` |
| `twocol` | `cards` `stack` `versus` |
| `image_text` | `side` `overlay` `split_2_1` |
| `image_grid` | `grid` `mosaic` `film_strip` |
| `timeline` | `axis` `cards` `roadmap` `dense` |
| `process` | `cards` `rail` `funnel` `loop` `chevron` `grid` |
| `quote` | `callout` `banner` `sidebar` |
| `table` | `zebra` `matrix` `ledger` |

每种变体的"适合什么内容"判断句见 `pptx-vi-gen-1.0.0/scripts/pptx_gen/variant_catalog.py` 的 `VARIANT_CATALOG`（含 `n_seg` 段数区间与五维标签）。选不出时省略 `variant`，走该 role 默认版式。

## 配图规范

- 优先用用户提供的真实图片：`image`（单图）或 `images[].src`（多图），写文件路径；相对路径按 content 基目录解析。
- 无真实图时写配图说明（配什么内容、什么风格），出片时渲染管线生成确定性占位图；文生图为 opt-in 能力，须用户明确要求才启用。
- 禁止要求图内出现具体文字、数字、Logo；禁止版权角色。

## 转写检查清单

- [ ] 每页 `role` 合法（14 种之一），字段齐全（`quote` 用 `quote` 而非 `title` 作正文）。
- [ ] 每页条目数 ≤ 上表容量上限（标"截断"的绝不超）。
- [ ] `stats` 的 `num` 带原文单位，`desc` 交代口径。
- [ ] `image_grid` 的 `images` 数量符合所选 variant 的硬约束。
- [ ] 未填字段不写空字符串占位（直接省略）。
- [ ] 待补信息以文字标注（如「数据待补」），不编造数字。
- [ ] 无模板时顶层 `theme` / `master` / `colors` 三项齐全。
- [ ] 运行 `scripts/validate_content.py` 通过后再进入出片环节。
