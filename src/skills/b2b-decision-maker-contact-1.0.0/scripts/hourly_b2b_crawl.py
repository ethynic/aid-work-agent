#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每小时定时任务：多来源批量抓取闭环企业手机（目标每小时 1000 家）。

逻辑：
  1. 读取主清单 /tmp/msc_master.txt（60+ 列表页）
  2. 每轮选 40 个列表页（轮转，保证每页最终都被抓过），delay=0.12s
  3. 抓详情页 -> 闭环提取 -> 自动导入 campaign（幂等去重）
  4. 每轮结束写日志到 campaign 目录 hourly_run.log

用法（由 automation 每小时调用）：
  python scripts/hourly_b2b_crawl.py --campaign CN-mfg-sme-20261203
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _campaign_dir(campaign):
    """campaign 目录解析（我方适配）：复用 contact_pack.resolve_campaign_root——
    纯名称解析进租户存储（AID_TENANT_ID 注入，缺身份 fail-fast），绝对路径仅调试/单测。"""
    from contact_pack import resolve_campaign_root
    return str(resolve_campaign_root(campaign))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--lists", default="")
    ap.add_argument("--qy-lists", default="")
    ap.add_argument("--max-lists", type=int, default=40)
    ap.add_argument("--max-per-list", type=int, default=60)
    ap.add_argument("--delay", type=float, default=0.12)
    ap.add_argument("--rotate", type=int, default=-1, help="轮转偏移；-1=自动递增（读 rotate_state 文件）")
    args = ap.parse_args()

    camp_dir = _campaign_dir(args.campaign)
    os.makedirs(os.path.join(camp_dir, "sources"), exist_ok=True)
    if not args.lists:
        args.lists = os.path.join(camp_dir, "sources", "b2b168_lists.txt")
    if not args.qy_lists:
        args.qy_lists = os.path.join(camp_dir, "sources", "qiyeku_lists.txt")

    # 自动递增 rotate：读上次状态 +1，写回
    state_file = os.path.join(camp_dir, "sources", "rotate_state.txt")
    if args.rotate < 0:
        try:
            with open(state_file, encoding="utf-8") as f:
                args.rotate = int(f.read().strip() or "0") + 1
        except Exception:
            args.rotate = 1
        with open(state_file, "w", encoding="utf-8") as f:
            f.write(str(args.rotate))

    # 读取主清单（b2b168 为主）
    if not os.path.exists(args.lists):
        print("[hourly] 主清单不存在:", args.lists)
        return 2
    with open(args.lists, encoding="utf-8") as f:
        all_lists = [l.strip() for l in f if l.strip() and not l.startswith("#")]

    # qiyeku 备用清单
    qy_lists = []
    if os.path.exists(args.qy_lists):
        with open(args.qy_lists, encoding="utf-8") as f:
            qy_lists = [l.strip() for l in f if l.strip() and not l.startswith("#")]

    if not all_lists and not qy_lists:
        print("[hourly] 主清单为空")
        return 2

    # 轮转：从 rotate 偏移处取 max_lists 个 b2b168（保证覆盖全部清单），
    # 再补入 qiyeku 列表页（每轮取 rotate % len(qy) 起的 8 个），双通道并行
    selected = []
    if all_lists:
        for i in range(args.max_lists):
            selected.append(all_lists[(args.rotate + i) % len(all_lists)])
    if qy_lists:
        qy_n = min(8, len(qy_lists))
        for i in range(qy_n):
            selected.append(qy_lists[(args.rotate + i) % len(qy_lists)])
    sel_file = "/tmp/hourly_lists.txt"
    with open(sel_file, "w", encoding="utf-8") as f:
        f.write("\n".join(selected))

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[hourly] {stamp} 开始：本轮 {len(selected)} 列表页（b2b168 {min(args.max_lists, len(all_lists))} + qiyeku {min(8, len(qy_lists))}，offset={args.rotate}）")

    # 调 multi_source_crawl
    out_dir = "/tmp/msc_hourly"
    r = subprocess.run(
        [sys.executable, os.path.join(BASE, "scripts", "multi_source_crawl.py"),
         "--lists", sel_file, "--campaign", args.campaign,
         "--out-dir", out_dir, "--delay", str(args.delay),
         "--max-lists", str(len(selected)), "--max-per-list", str(args.max_per_list)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stdout[-3000:] if r.stdout else "")
    if r.stderr.strip():
        print("[stderr]", r.stderr.strip()[-500:])

    # 统计本轮新增
    camp = camp_dir
    try:
        import csv
        with open(os.path.join(camp, "leads.csv"), encoding="utf-8-sig") as f:
            n = sum(1 for _ in csv.DictReader(f))
        print(f"[hourly] 完成，当前 leads 总数 = {n}")
    except Exception as e:
        print(f"[hourly] 统计失败: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
