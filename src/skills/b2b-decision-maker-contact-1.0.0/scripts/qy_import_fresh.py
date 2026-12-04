#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""绕过 done.txt 的 qiyeku b2b 商铺页直接导入（搜索通道降级用）。
用法: python scripts/qy_import_fresh.py --urls <file> --campaign <name> --delay 0.4
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from qiyeku_crawl import fetch, parse_detail  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", required=True)
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--delay", type=float, default=0.4)
    ap.add_argument("--out-dir", default="/tmp/b2b_batch")
    args = ap.parse_args()

    with open(args.urls, encoding="utf-8") as f:
        urls = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    urls = list(dict.fromkeys(urls))
    print(f"[qy] URL 总数 {len(urls)}（绕过 done.txt 直抓）")

    records = []
    for i, url in enumerate(urls, 1):
        h = fetch(url)
        if len(h) < 1000:
            print(f"  [{i}/{len(urls)}] 反爬/空 len={len(h)}")
            time.sleep(args.delay)
            continue
        rec = parse_detail(h, url)
        if rec:
            records.append(rec)
            print(f"  [{i}/{len(urls)}] OK {rec['company'][:24]} {rec['name']} {rec['phone']}")
        else:
            print(f"  [{i}/{len(urls)}] 无闭环 {url}")
        time.sleep(args.delay)

    print(f"[qy] 闭环 {len(records)} 条，导入…")
    if records:
        batch_path = os.path.join(args.out_dir, "batch_fresh.json")
        with open(batch_path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=1)
        r = subprocess.run(
            [sys.executable, os.path.join(BASE, "scripts", "import_closed_loop.py"),
             "--campaign", args.campaign, "--data", batch_path],
            capture_output=True, text=True, encoding="utf-8")
        print("  " + (r.stdout or "").strip())
        if r.stderr.strip():
            print("  [err] " + r.stderr.strip()[:300])
    print(f"[done] 闭环 {len(records)} 条")


if __name__ == "__main__":
    main()
