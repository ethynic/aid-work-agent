#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成图片母版的背景图（火山方舟 Agent Plan 通道 / doubao-seedream-5.0-flash）。

用法
----
    python tools/gen_master_bg.py                    # 补齐全部缺失（20 标签 × 5 槽 = 100 张）
    python tools/gen_master_bg.py --tags 商务,科技    # 只跑指定标签
    python tools/gen_master_bg.py --slots 1,2        # 只跑指定槽位
    python tools/gen_master_bg.py --force            # 已存在也重新生成
    python tools/gen_master_bg.py --dry-run          # 只打印计划，不调用接口

密钥
----
优先读环境变量 ARK_PLAN_API_KEY；没有则依次尝试 ./.env、../.env、--env-file 指定文件。

**必须用 plan 通道的 ARK_PLAN_API_KEY**：payg 通道的 ARK_API_KEY 打这个端点会 401；
反之 plan key 打 payg 端点也会失败。两个 key 不通用。

要点
----
* body 带 ``watermark: false`` → 原生无水印，无需事后裁边；
* 输出 1920×1080 JPEG q86，中心裁 16:9，轻度降饱和（0.92）以免抢文字；
* 断点续跑：目标文件已存在且体积正常则跳过；失败重试 3 次；
* 全程内存流处理，不落临时文件（避免批量删除触发安全保护）。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image, ImageEnhance

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
sys.path.insert(0, SKILL_ROOT)

from pptx_gen.master_bg_assets import PHOTO_TAGS, TAG_PROMPTS  # noqa: E402

ENDPOINT = "https://ark.cn-beijing.volces.com/api/plan/v3/images/generations"
MODEL = "doubao-seedream-5-0-flash-260915"
OUT_ROOT = os.path.join(SKILL_ROOT, "assets", "master_bg")

# 5 个构图变体：同一标签出 5 张不同构图，且都留出文字安全区
VARIANTS = [
    ", wide flowing light waves across lower third, upper area clean for text",
    ", soft glow orb cluster on right side, left area clean for text",
    ", diagonal soft gradient sweep from bottom-left, center clean for text",
    ", scattered gentle bokeh particles top and bottom edges, middle clean for text",
    ", horizon glow line near lower quarter, vast clean upper area for text",
]

MIN_VALID_BYTES = 20 * 1024


def find_key(env_file: str | None) -> str:
    key = os.environ.get("ARK_PLAN_API_KEY", "").strip()
    if key:
        return key
    candidates = [env_file] if env_file else []
    # Q165：只查工作目录与技能目录附近的 .env，不再硬编码某个项目的绝对路径
    # （那会让技能只在作者机器上可用）。
    candidates += [os.path.join(os.getcwd(), ".env"),
                   os.path.join(SKILL_ROOT, ".env"),
                   os.path.join(os.path.dirname(SKILL_ROOT), ".env")]
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        m = re.search(r"^ARK_PLAN_API_KEY\s*=\s*(\S+)", text, re.M)
        if m:
            print("[key] 取自 %s" % path)
            return m.group(1).strip().strip("\"'")
    raise SystemExit("找不到 ARK_PLAN_API_KEY：请设置环境变量，或用 --env-file 指定 .env")


def build_prompt(tag: str, slot: int) -> str:
    base = TAG_PROMPTS.get(tag)
    if not base:
        raise SystemExit("未知标签 %r（可用：%s）" % (tag, "、".join(PHOTO_TAGS)))
    return base + VARIANTS[(slot - 1) % len(VARIANTS)]


def call_api(key: str, prompt: str, seed: int, size: str = "2K") -> bytes:
    body = json.dumps({
        "model": MODEL,
        "prompt": prompt,
        "response_format": "url",
        "size": size,
        "watermark": False,
        "seed": seed,
    }).encode("utf-8")
    req = urllib.request.Request(
        ENDPOINT, data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        payload = json.loads(resp.read())
    item = payload["data"][0]
    if item.get("b64_json"):
        import base64
        return base64.b64decode(item["b64_json"])
    return urllib.request.urlopen(item["url"], timeout=120).read()


def postprocess(raw: bytes, dst: str) -> tuple[int, int]:
    """中心裁 16:9 → 1920×1080 → 轻度降饱和 → JPEG q86，纯内存完成。"""
    with Image.open(io.BytesIO(raw)) as im:
        im = im.convert("RGB")
        w, h = im.size
        target = 16 / 9
        if w / h > target:
            nw = int(round(h * target))
            im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
        else:
            nh = int(round(w / target))
            im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
        im = im.resize((1920, 1080), Image.LANCZOS)
        im = ImageEnhance.Color(im).enhance(0.92)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=86, optimize=True, progressive=True)
    data = buf.getvalue()
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as fh:
        fh.write(data)
    return len(data), 1920


def one_task(key: str, tag: str, slot: int, force: bool) -> tuple[str, str]:
    dst = os.path.join(OUT_ROOT, tag, "%d.jpg" % slot)
    label = "%s/%d" % (tag, slot)
    if not force and os.path.isfile(dst) and os.path.getsize(dst) >= MIN_VALID_BYTES:
        return label, "skip"
    prompt = build_prompt(tag, slot)
    seed = zlib.crc32(("%s|%d" % (tag, slot)).encode("utf-8")) % (2 ** 31)
    last = ""
    for attempt in range(1, 4):
        try:
            t0 = time.time()
            raw = call_api(key, prompt, seed)
            size, _ = postprocess(raw, dst)
            return label, "ok %.1fs %dKB" % (time.time() - t0, size // 1024)
        except urllib.error.HTTPError as exc:
            last = "HTTP %s %s" % (exc.code, exc.read()[:160].decode("utf-8", "ignore"))
            if exc.code in (401, 403):
                break
        except Exception as exc:  # noqa: BLE001
            last = "%s: %s" % (type(exc).__name__, str(exc)[:160])
        if attempt < 3:
            time.sleep(2 * attempt)
    return label, "FAIL " + last


def main() -> int:
    ap = argparse.ArgumentParser(description="生成图片母版背景图（方舟 plan 通道）")
    ap.add_argument("--tags", help="逗号分隔的标签名，默认全部 20 个")
    ap.add_argument("--slots", help="逗号分隔的槽位 1-5，默认 1,2,3,4,5")
    ap.add_argument("--force", action="store_true", help="已存在也重新生成")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--env-file", help="指定含 ARK_PLAN_API_KEY 的 .env 路径")
    args = ap.parse_args()

    tags = [t.strip() for t in args.tags.split(",")] if args.tags else list(PHOTO_TAGS)
    slots = [int(s) for s in args.slots.split(",")] if args.slots else [1, 2, 3, 4, 5]
    tasks = [(t, s) for t in tags for s in slots]

    todo = []
    for tag, slot in tasks:
        dst = os.path.join(OUT_ROOT, tag, "%d.jpg" % slot)
        done = os.path.isfile(dst) and os.path.getsize(dst) >= MIN_VALID_BYTES
        if args.force or not done:
            todo.append((tag, slot))
    print("计划 %d 张，待生成 %d 张 → %s" % (len(tasks), len(todo), OUT_ROOT))
    if args.dry_run or not todo:
        return 0

    key = find_key(args.env_file)
    ok = skip = fail = 0
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        futures = {pool.submit(one_task, key, t, s, args.force): (t, s) for t, s in todo}
        for fut in as_completed(futures):
            label, status = fut.result()
            print("  %-16s %s" % (label, status), flush=True)
            if status == "skip":
                skip += 1
            elif status.startswith("ok"):
                ok += 1
            else:
                fail += 1
    print("\n完成：成功 %d，跳过 %d，失败 %d" % (ok, skip, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
