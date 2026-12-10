#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量抓取 b2b 商铺页 URL → 闭环提取 → 导入 campaign。

用法：
  python scripts/b2b_urls_import.py --urls urls.txt --campaign CN-mfg-sme-20261203 --delay 0.4
  urls.txt 每行一个 qiyeku b2b 商铺页 URL（www.qiyeku.cn/b2b/xxx.html 或 m.qiyeku.cn/xxx/aboutus.html）

流程：逐个抓取 → parse_detail 闭环提取 → 自动 import_closed_loop 导入（幂等去重）。
"""
import argparse
import json
import os
import subprocess
import sys
import time

from qiyeku_crawl import fetch, parse_detail

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", required=True, help="URL 列表文件（每行一个）")
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--delay", type=float, default=0.4)
    ap.add_argument("--out-dir", default="/tmp/b2b_batch", help="断点与批次目录")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    with open(args.urls, encoding="utf-8") as f:
        urls = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    # 去重
    urls = list(dict.fromkeys(urls))
    print(f"[b2b] URL 总数 {len(urls)}")

    done_path = os.path.join(args.out_dir, "done.txt")
    done = set()
    if os.path.exists(done_path):
        with open(done_path, encoding="utf-8") as f:
            done = set(l.strip() for l in f if l.strip())

    records = []
    for i, url in enumerate(urls, 1):
        if url in done:
            continue
        h = fetch(url)
        if len(h) < 1000:
            print(f"  [{i}/{len(urls)}] 反爬/空 len={len(h)}")
            time.sleep(args.delay)
            continue
        rec = parse_detail(h, url)
        if rec:
            records.append(rec)
            print(f"  [{i}/{len(urls)}] OK {rec['company']} {rec['name']} {rec['phone']}")
        else:
            print(f"  [{i}/{len(urls)}] 无闭环 {url}")
        with open(done_path, "a", encoding="utf-8") as f:
            f.write(url + "\n")
        done.add(url)
        time.sleep(args.delay)

    print(f"[b2b] 闭环 {len(records)} 条，导入…")
    if records:
        batch_path = os.path.join(args.out_dir, "batch.json")
        with open(batch_path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=1)
        r = subprocess.run(
            [sys.executable, os.path.join(BASE, "scripts", "import_closed_loop.py"),
             "--campaign", args.campaign, "--data", batch_path],
            capture_output=True, text=True, encoding="utf-8")
        print("  " + (r.stdout or "").strip())
        if r.stderr.strip():
            print("  [err] " + r.stderr.strip()[:200])
    print(f"[done] 闭环 {len(records)} 条")


if __name__ == "__main__":
    main()
