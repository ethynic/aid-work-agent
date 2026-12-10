#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""绕过 done.txt 的 qiyeku 详情页直导（搜索通道降级用）。

2026-12-09 扩量改造（tr_runner_2197f04b844549668ec2fcbdca837f85 事故驱动：原串行版
机房 IP 下 22 条 URL 反爬连环 000/503，白耗 253s 一无所获）：
  - --workers 并发抓取（默认 4，上限 24；workbuddy 实测 24 并发可扛）
  - out-dir/done.txt 断点续跑（成功页记录，反爬失败不标 done，重发同一命令续跑）
  - AdaptiveGate 降速自适应（连续反爬自动指数休眠，level 逐级恢复）
  - --exclude-values 已库号码预排除（命中不导入不浪费闭环）
  - --target 达标即停
  - m.qiyeku.cn/hy<id> 优先（移动黄页 90% 命中），失败回退原 URL 形态

用法: python scripts/qy_import_fresh.py --urls <file> --campaign <name> --workers 4
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
from qiyeku_crawl import fetch, parse_detail, AdaptiveGate, verify_proxy_tunnel  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_WORKERS = 24
MOBILE_TPL = "https://m.qiyeku.cn/hy{hid}"


def norm_mobile(raw):
    """与 lead_scout_db.norm_value('call') 同口径：仅保留数字，+86 前缀归一。"""
    import re
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 13 and digits.startswith("86") and digits[2:].startswith("1"):
        digits = digits[2:]
    return digits


def load_exclude_set(path):
    if not path:
        return set()
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        print(f"[warn] --exclude-values 文件不存在，跳过预排除: {p}")
        return set()
    with open(p, encoding="utf-8") as f:
        return set(l.strip() for l in f if l.strip())


def mobile_candidate(url):
    """www.qiyeku.cn/huangye/<id>.html → m.qiyeku.cn/hy<id>（其他形态原样返回）。"""
    import re
    m = re.search(r"qiyeku\.cn/huangye/(\d+)\.html$", url)
    return MOBILE_TPL.format(hid=m.group(1)) if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls", required=True)
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--delay", type=float, default=0.4)
    ap.add_argument("--workers", type=int, default=4, help="并发抓取 1-%d（默认 4）" % MAX_WORKERS)
    ap.add_argument("--out-dir", default="/tmp/b2b_batch")
    ap.add_argument("--target", type=int, default=0, help="目标闭环条数，达标提前停止（0=跑完全部）")
    ap.add_argument("--exclude-values", default="",
                    help="已库坐标文件（lead_scout_db.py known-values --out 导出），命中号码跳过")
    args = ap.parse_args()

    workers = max(1, min(args.workers, MAX_WORKERS))
    # 反向隧道生效验证：出口 IP 对比，未生效立即暴露而非等抓取全败才排查
    _tunnel_ok, _tunnel_msg = verify_proxy_tunnel()
    print("[proxy] " + _tunnel_msg)
    exclude = load_exclude_set(args.exclude_values)

    with open(args.urls, encoding="utf-8") as f:
        urls = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    urls = list(dict.fromkeys(urls))

    # 断点：out-dir/done_fresh.txt 记录已成功 URL，重发同一命令自动跳过
    os.makedirs(args.out_dir, exist_ok=True)
    done_path = os.path.join(args.out_dir, "done_fresh.txt")
    done = set()
    if os.path.exists(done_path):
        with open(done_path, encoding="utf-8") as f:
            done = set(l.strip() for l in f if l.strip())
    todo = [u for u in urls if u not in done]
    print(f"[qy] URL 总数 {len(urls)}（绕过 done.txt 直抓），待抓 {len(todo)}，断点 {len(done)}")

    records = []
    skipped_existing = 0
    stat = {"done": 0, "fail": 0, "miss": 0}
    write_lock = threading.Lock()
    gate = AdaptiveGate()

    def mark_done(url):
        done.add(url)
        with open(done_path, "a", encoding="utf-8") as f:
            f.write(url + "\n")

    def stop_now():
        return args.target > 0 and len(records) >= args.target

    def fetch_one(url):
        murl = mobile_candidate(url)
        if murl and murl not in done:
            h = fetch(murl)
            if len(h) >= 1000:
                return ("ok", url, parse_detail(h, murl))
        h = fetch(url)
        if len(h) < 1000:
            return ("fail", url, None)
        return ("ok", url, parse_detail(h, url))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_one, u): u for u in todo}
        for fut in as_completed(futures):
            status, url, rec = fut.result()
            with write_lock:
                stat["done"] += 1
                if status == "ok":
                    gate.on_ok()
                    mark_done(url)
                    if rec:
                        if norm_mobile(rec.get("phone")) in exclude:
                            skipped_existing += 1
                        else:
                            records.append(rec)
                            print(f"  [{stat['done']}/{len(todo)}] OK {rec['company'][:24]} "
                                  f"{rec['name']} {rec['phone']}")
                    else:
                        stat["miss"] += 1
                        print(f"  [{stat['done']}/{len(todo)}] 无闭环 {url}")
                else:
                    stat["fail"] += 1
                    gate.on_fail()
                    print(f"  [{stat['done']}/{len(todo)}] 反爬/空 len<1000 {url}")
            if stop_now():
                break
        if stop_now():
            for f2 in futures:
                f2.cancel()
            pool.shutdown(wait=True, cancel_futures=True)

    print(f"[qy] 闭环 {len(records)} 条（预排除跳过 {skipped_existing}，反爬 {stat['fail']}，"
          f"无闭环 {stat['miss']}），导入…")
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
    if stat["fail"]:
        print(f"[done] 反爬失败 {stat['fail']} 条未标 done，重发同一命令断点续跑"
              f"（或配 AID_SCRAPE_PROXY 出口）")


if __name__ == "__main__":
    main()
