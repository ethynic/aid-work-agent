#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""qiyeku 黄页规模化闭环抓取（列表页 → 移动黄页详情页 → 自动导入）。

原理（实战验证 2026-12-03，90% 命中率）：
  列表页 /huangye/<省>_<行业>_<分页>.html 每页约 20 家，链接 /huangye/<id>.html。
  移动黄页页 m.qiyeku.cn/hy<id> 含『法人：X』+『在线联系 手机号』同页闭环字段。

用法：
  python scripts/qiyeku_mass_crawl.py --lists lists.txt --industry 金属制品 --city 广东 \
      --campaign CN-mfg-sme-20261203 --delay 0.3
  lists.txt 每行一个列表页 URL（可含分页 _N.html）。

产出：自动把闭环记录写入 campaign（leads/contacts/evidence），打印新增计数。
断点续跑：out-dir 下 done.txt 记录已抓详情页，重跑自动跳过。
"""
import argparse
import json
import os
import subprocess
import sys
import time

from qiyeku_crawl import fetch, parse_list, parse_detail

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def import_batch(campaign, records, work_dir):
    """把闭环记录写入 campaign（复用 import_closed_loop）。"""
    if not records:
        print("  无新增，跳过导入")
        return 0
    batch_path = os.path.join(work_dir, "pending_batch.json")
    with open(batch_path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)
    r = subprocess.run(
        [sys.executable, os.path.join(BASE, "scripts", "import_closed_loop.py"),
         "--campaign", campaign, "--data", batch_path],
        capture_output=True, text=True, encoding="utf-8")
    print("  " + (r.stdout or "").strip())
    if r.stderr.strip():
        print("  [err] " + r.stderr.strip()[:200])
    # 导入后清空，避免重复
    os.remove(batch_path) if os.path.exists(batch_path) else None
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lists", required=True, help="列表页 URL 文件（每行一个）")
    ap.add_argument("--industry", default="")
    ap.add_argument("--city", default="")
    ap.add_argument("--campaign", default="", help="campaign 目录名；缺省只落盘不导入")
    ap.add_argument("--out-dir", default="/tmp/qy_mass", help="断点与批次落盘目录")
    ap.add_argument("--delay", type=float, default=0.35, help="详情页间隔秒数")
    ap.add_argument("--max-per-list", type=int, default=0, help="每列表页最多抓多少家，0=全部")
    ap.add_argument("--limit-lists", type=int, default=0, help="最多处理几个列表页，0=全部")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    done_path = os.path.join(args.out_dir, "done.txt")
    done = set()
    if os.path.exists(done_path):
        with open(done_path, encoding="utf-8") as f:
            done = set(l.strip() for l in f if l.strip())

    with open(args.lists, encoding="utf-8") as f:
        list_urls = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    if args.limit_lists > 0:
        list_urls = list_urls[:args.limit_lists]
    print(f"[mass] 列表页 {len(list_urls)} 个，delay={args.delay}s")

    total_records = 0
    for li, lurl in enumerate(list_urls, 1):
        # 抓列表页
        html = fetch(lurl)
        if len(html) < 5000:
            print(f"[{li}/{len(list_urls)}] 列表页反爬/失败 {lurl}")
            continue
        found = parse_list(html)
        if args.max_per_list > 0:
            found = found[:args.max_per_list]
        print(f"[{li}/{len(list_urls)}] {lurl} -> {len(found)} 家")

    records = []
    for i, (url, hid) in enumerate(found, 1):
        murl = f"https://m.qiyeku.cn/hy{hid}"
        if murl in done:
            continue
        h = fetch(murl)
        if len(h) < 1000:
            # 反爬/空：快速跳过不标记 done（下轮可重试），避免永久丢失
            print(f"    [{i}/{len(found)}] 反爬/空 len={len(h)}")
            time.sleep(args.delay)
            continue
        rec = parse_detail(h, murl)
        if rec:
            rec["city"] = args.city
            rec["industry"] = args.industry
            records.append(rec)
        with open(done_path, "a", encoding="utf-8") as f:
            f.write(murl + "\n")
        done.add(murl)
        time.sleep(args.delay)

        print(f"[{li}/{len(list_urls)}] 本页闭环 {len(records)} 家，累计新增 {total_records + len(records)}")
        if args.campaign:
            import_batch(args.campaign, records, args.out_dir)
        total_records += len(records)

    print(f"[done] 本轮新增闭环 {total_records} 家")


if __name__ == "__main__":
    main()
