#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""qiyeku 黄页规模化闭环抓取（列表页 → 移动黄页详情页 → 自动导入）。

原理（实战验证 2026-12-03，90% 命中率）：
  列表页 /huangye/<省>_<行业>_<分页>.html 每页约 20 家，链接 /huangye/<id>.html。
  移动黄页页 m.qiyeku.cn/hy<id> 含『法人：X』+『在线联系 手机号』同页闭环字段。

用法：
  python scripts/qiyeku_mass_crawl.py --lists lists.txt --industry 金属制品 --city 广东 \
      --campaign CN-mfg-sme-20261203 --workers 8 --target 1000 \
      --exclude-values /tmp/known_values.txt
  lists.txt 每行一个列表页 URL（可含分页 _N.html）。
  --workers 详情页并发（默认 8，上限 24；workbuddy 2026-12-04 实测 24 并发可扛）。
  --target 达标即停；--exclude-values 传 lead_scout_db.py known-values 导出的已库
  号码文件，命中直接跳过不导入（重跑不浪费抓取）。

产出：自动把闭环记录写入 campaign（leads/contacts/evidence），打印新增计数。
断点续跑：out-dir 下 done.txt 记录已抓详情页，重跑自动跳过。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from qiyeku_crawl import fetch, parse_list, parse_detail, verify_proxy_tunnel

# 2026-12-04 并发扩量改造（借鉴 workbuddy 实测：qiyeku 详情页 24 并发可扛，
# 见 .workbuddy/memory/2026-12-04.md；两阶段 ID 池 + ThreadPool + target 提前停）
MAX_WORKERS = 24
FLUSH_EVERY = 500


def norm_mobile(raw):
    """与 lead_scout_db.norm_value('call') 同口径：仅保留数字，+86 前缀归一。"""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 13 and digits.startswith("86") and digits[2:].startswith("1"):
        digits = digits[2:]
    return digits


def load_exclude_set(path):
    """读已库坐标文件（lead_scout_db.py known-values 导出，每行一个规范化值）。"""
    if not path:
        return set()
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        print(f"[warn] --exclude-values 文件不存在，跳过预排除: {p}")
        return set()
    with open(p, encoding="utf-8") as f:
        return set(l.strip() for l in f if l.strip())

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
    ap.add_argument("--delay", type=float, default=0.35, help="列表页间隔秒数")
    ap.add_argument("--workers", type=int, default=8, help="详情页并发数 1-%d（默认 8；高并发实测可扛，反爬异常时降回 1-4）" % MAX_WORKERS)
    ap.add_argument("--target", type=int, default=0, help="目标闭环条数，达标提前停止（0=跑完全部）")
    ap.add_argument("--exclude-values", default="", help="已库坐标文件（lead_scout_db.py known-values --out 导出），命中号码直接跳过")
    ap.add_argument("--max-per-list", type=int, default=0, help="每列表页最多抓多少家，0=全部")
    ap.add_argument("--limit-lists", type=int, default=0, help="最多处理几个列表页，0=全部")
    args = ap.parse_args()

    workers = max(1, min(args.workers, MAX_WORKERS))
    # 反向隧道生效验证：出口 IP 对比，未生效立即暴露而非等抓取全败才排查
    _tunnel_ok, _tunnel_msg = verify_proxy_tunnel()
    print("[proxy] " + _tunnel_msg)
    exclude = load_exclude_set(args.exclude_values)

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

    # ---- 阶段 1：串行抓列表页，收集详情页任务池（列表页少，串行+delay 稳妥）----
    tasks = []
    for li, lurl in enumerate(list_urls, 1):
        html = fetch(lurl)
        if len(html) < 5000:
            print(f"[{li}/{len(list_urls)}] 列表页反爬/失败 {lurl}")
            time.sleep(args.delay)
            continue
        found = parse_list(html)
        if args.max_per_list > 0:
            found = found[:args.max_per_list]
        fresh = [f"https://m.qiyeku.cn/hy{hid}" for _, hid in found if f"https://m.qiyeku.cn/hy{hid}" not in done]
        tasks.extend(fresh)
        print(f"[{li}/{len(list_urls)}] {lurl} -> {len(found)} 家（未抓 {len(fresh)}）")
        time.sleep(args.delay)
    print(f"[mass] 详情页任务 {len(tasks)} 个，workers={workers}，已库预排除 {len(exclude)} 条")

    # ---- 阶段 2：并发抓详情页，闭环记录增量落盘，达标即停 ----
    records = []
    skipped_existing = 0
    stat = {"done": 0, "fail": 0, "miss": 0}
    write_lock = threading.Lock()

    def flush():
        if records:
            with open(os.path.join(args.out_dir, "results.json"), "w", encoding="utf-8") as f:
                json.dump(records, f, ensure_ascii=False)
        with open(done_path + ".tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(done)))
        os.replace(done_path + ".tmp", done_path)

    def stop_now():
        return args.target > 0 and len(records) >= args.target

    def fetch_one(murl):
        h = fetch(murl)
        if len(h) < 1000:
            return ("fail", murl, None)  # 反爬/空：不标 done，下轮重试
        rec = parse_detail(h, murl)
        return ("ok", murl, rec)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_one, u): u for u in tasks}
        for fut in as_completed(futures):
            status, murl, rec = fut.result()
            with write_lock:
                stat["done"] += 1
                if status == "fail":
                    stat["fail"] += 1
                else:
                    done.add(murl)
                    if rec:
                        if norm_mobile(rec.get("phone")) in exclude:
                            skipped_existing += 1
                        else:
                            rec["city"] = args.city
                            rec["industry"] = args.industry
                            records.append(rec)
                    else:
                        stat["miss"] += 1
                if stat["done"] % FLUSH_EVERY == 0:
                    flush()
                    print(f"[progress] 已抓 {stat['done']} 闭环 {len(records)} "
                          f"预排除跳过 {skipped_existing} 反爬 {stat['fail']} 无闭环 {stat['miss']}", flush=True)
            if stop_now():
                break
        if stop_now():
            # 达标：取消未开始的任务（进行中的允许完成，结果仍计入）
            for f2 in futures:
                f2.cancel()
            pool.shutdown(wait=True, cancel_futures=True)

    flush()
    if records and args.campaign:
        # 分批导入（每批 1000，避免单命令参数/文件过大）
        for i in range(0, len(records), 1000):
            import_batch(args.campaign, records[i:i + 1000], args.out_dir)
    print(f"[done] 本轮闭环 {len(records)} 家（已库预排除跳过 {skipped_existing}，"
          f"反爬失败 {stat['fail']}，无闭环 {stat['miss']}，断点 {done_path}）")


if __name__ == "__main__":
    main()
