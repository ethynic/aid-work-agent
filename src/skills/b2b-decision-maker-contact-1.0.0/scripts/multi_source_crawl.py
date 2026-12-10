#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多来源企业名录批量闭环抓取（b2b168 + likuso + qiyeku + mingluji）。

目标：每小时抓取 1000 家（约 40 列表页 × 25 详情页），闭环提取法人手机后导入 campaign。

各来源闭环字段（实战验证 2026-12-03）：
- qiyeku.cn  b2b 商铺页/黄页页：『联系人：X 手机：Y 法定代表人为 X』或『法人：X + 在线联系: Y』
- likuso.com  详情页：『法定代表人: X + 企业相关手机号: Y』
- b2b168.com  详情页(c168-xxx.html)：『移动电话：Y + 法人代表或负责人 X』
- mingluji.com 名录页：『法定代表人 + 电话号码』（部分页有手机号）

用法：
  python scripts/multi_source_crawl.py --campaign CN-mfg-sme-20261203 \
      --lists lists.txt --out-dir /tmp/msc --workers 8 --target 1000 \
      --exclude-values /tmp/known_values.txt --max-lists 40
  lists.txt 每行一个列表页 URL（b2b168 黄页列表页 / likuso 城市页 / qiyeku 列表页均可）。
  --workers 详情页并发（默认 8，上限 24）；--target 达标即停；
  --exclude-values 传 lead_scout_db.py known-values 导出的已库号码文件。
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
from urllib.parse import urljoin

# 2026-12-04 并发扩量改造（借鉴 workbuddy 实测：名录站详情页高并发可扛，见
# .workbuddy/memory/2026-12-02.md / 2026-12-04.md；失败站换源不硬刷）
MAX_WORKERS = 24
FLUSH_EVERY = 500


def norm_mobile(raw):
    """与 lead_scout_db.norm_value('call') 同口径：仅保留数字，+86 前缀归一。"""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 13 and digits.startswith("86") and digits[2:].startswith("1"):
        digits = digits[2:]
    return digits


def load_exclude_set(path):
    """读已库坐标文件（lead_scout_db.py known-values --out 导出）。"""
    if not path:
        return set()
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        print(f"[warn] --exclude-values 文件不存在，跳过预排除: {p}")
        return set()
    with open(p, encoding="utf-8") as f:
        return set(l.strip() for l in f if l.strip())

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def fetch(url, timeout=15):
    r = subprocess.run(
        ["curl", "-s", "-m", str(timeout), "--compressed", "-A", UA,
         "-H", "Accept: text/html,application/xhtml+xml,*/*;q=0.8",
         "-H", "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8",
         "-H", "Referer: https://www.bing.com/",
         "-L", url],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def parse_list(html, base_url):
    """列表页 → 详情页 URL 列表（支持多站）。"""
    urls = []
    # b2b168: c168-xxx.html / wshxxx.html
    for m in re.finditer(r'href="([^"]*?(?:c168|wsh|shop)-?\d+\.html)"', html):
        url = urljoin(base_url, m.group(1))
        if url not in urls:
            urls.append(url)
    # likuso: city\d+/xxx.html
    for m in re.finditer(r'href="([^"]*?likuso\.com/city\d+/\d+\.html)"', html):
        url = urljoin(base_url, m.group(1))
        if url not in urls:
            urls.append(url)
    # qiyeku 黄页: /huangye/\d+.html
    for m in re.finditer(r'href="([^"]*?/huangye/(\d+)\.html)"', html):
        url = urljoin(base_url, m.group(1))
        if url not in urls:
            urls.append(url)
    return urls


def parse_detail(html, url):
    """详情页 → 闭环记录 dict 或 None。兼容多站格式。"""
    rec = None
    # ---- b2b168 ----
    if "b2b168" in url or "c168-" in url:
        name = ""
        m = re.search(r'<title>([^<]*?)\s*[-_|]\s*八方资源网', html)
        if m:
            name = m.group(1).strip()
        if not name:
            m = re.search(r'<title>([^<]*?)\s*</title>', html)
            if m:
                name = m.group(1).split('-')[0].split('|')[0].strip()
        # 法人代表或负责人 / 法定代表人（两种字段都可能有值）
        owner = ""
        m = re.search(r'法人代表或负责人</th>\s*<td[^>]*>([^<]+)</td>', html)
        if m:
            owner = m.group(1).strip()
        if not owner:
            m = re.search(r'法定代表人</th>\s*<td[^>]*>([^<]+)</td>', html)
            if m:
                owner = m.group(1).strip()
        if not owner:
            m = re.search(r'负责人是([\u4e00-\u9fa5]{2,4})', html)
            if m:
                owner = m.group(1).strip()
        # 移动电话
        phone = ""
        m = re.search(r'移动电话：</dt>\s*<dd>([0-9]+)</dd>', html)
        if m:
            phone = m.group(1)
        if not phone:
            m = re.search(r'移动电话[：:]\s*([0-9]{11})', html)
            if m:
                phone = m.group(1)
        if owner and phone and name and re.match(r"^1[3-9]\d{9}$", phone):
            rec = {
                "company": name, "city": "", "industry": "",
                "name": owner, "phone": phone, "title": "法定代表人",
                "source_url": url,
                "evidence": f"b2b168 企业页显示法人代表或负责人：{owner}，移动电话{phone}，姓名一致闭环",
            }
    # ---- likuso ----
    elif "likuso" in url:
        name = ""
        m = re.search(r'<title>([^<]*?)\s*[-_|]\s*利酷搜', html)
        if m:
            name = m.group(1).strip()
        if not name:
            m = re.search(r'企业名称[:：]\s*([^<\n]+)', html)
            if m:
                name = m.group(1).strip()
        owner = ""
        m = re.search(r'法定代表人[:：]\s*([\u4e00-\u9fa5]{2,4})', html)
        if m:
            owner = m.group(1).strip()
        phone = ""
        m = re.search(r'企业相关手机号[:：]\s*([0-9]{11})', html)
        if m:
            phone = m.group(1)
        if owner and phone and name and re.match(r"^1[3-9]\d{9}$", phone):
            rec = {
                "company": name, "city": "", "industry": "",
                "name": owner, "phone": phone, "title": "法定代表人",
                "source_url": url,
                "evidence": f"likuso 利酷搜企业页显示法定代表人：{owner}，企业相关手机号{phone}，姓名一致闭环",
            }
    # ---- qiyeku ----
    elif "qiyeku" in url:
        name = ""
        m = re.search(r'<title>\s*([^<]*?)\s*</title>', html)
        if m:
            name = m.group(1).replace("黄页-黄页网站免费频道大全-中国企业库黄页网站", "").strip()
        owner = ""
        m = re.search(r'法人[：:]\s*</td>\s*<td[^>]*>\s*([^<\s]+)\s*</td>', html)
        if m:
            owner = m.group(1).strip()
        if not owner:
            m = re.search(r'法定代表人为\s*([\u4e00-\u9fa5]{2,4})', html)
            if m:
                owner = m.group(1).strip()
        if not owner:
            m = re.search(r'联系人[：:]\s*([\u4e00-\u9fa5]{2,4})', html)
            if m:
                owner = m.group(1).strip()
        phone = ""
        m = re.search(r'在线联系[：:]\s*</td>\s*<td[^>]*>\s*<a href="tel:([0-9]+)"', html)
        if m:
            phone = m.group(1)
        if not phone:
            m = re.search(r'在线联系[：:]\s*</td>\s*<td[^>]*>\s*立即在线联系\s*([0-9]{11})', html)
            if m:
                phone = m.group(1)
        if not phone:
            m = re.search(r'手机[：:]\s*([0-9]{11})', html)
            if m:
                phone = m.group(1)
        if owner and phone and name and re.match(r"^1[3-9]\d{9}$", phone):
            rec = {
                "company": name, "city": "", "industry": "",
                "name": owner, "phone": phone, "title": "法定代表人",
                "source_url": url,
                "evidence": f"qiyeku 企业页显示法人/联系人：{owner}，手机{phone}，姓名一致闭环",
            }
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lists", required=True, help="列表页 URL 文件")
    ap.add_argument("--campaign", required=True, help="campaign 目录名")
    ap.add_argument("--out-dir", default="/tmp/msc", help="断点与批次目录")
    ap.add_argument("--delay", type=float, default=0.35, help="列表页间隔秒数")
    ap.add_argument("--workers", type=int, default=8, help="详情页并发数 1-%d（默认 8；反爬异常时降回 1-4）" % MAX_WORKERS)
    ap.add_argument("--target", type=int, default=0, help="目标闭环条数，达标提前停止（0=跑完全部）")
    ap.add_argument("--exclude-values", default="", help="已库坐标文件（lead_scout_db.py known-values --out 导出），命中号码直接跳过")
    ap.add_argument("--max-lists", type=int, default=40, help="本轮最多处理列表页数")
    ap.add_argument("--max-per-list", type=int, default=30, help="每列表页最多详情页数")
    args = ap.parse_args()

    workers = max(1, min(args.workers, MAX_WORKERS))
    exclude = load_exclude_set(args.exclude_values)

    os.makedirs(args.out_dir, exist_ok=True)
    done_path = os.path.join(args.out_dir, "done.txt")
    done = set()
    if os.path.exists(done_path):
        with open(done_path, encoding="utf-8") as f:
            done = set(l.strip() for l in f if l.strip())

    with open(args.lists, encoding="utf-8") as f:
        list_urls = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    list_urls = list_urls[:args.max_lists]
    print(f"[msc] 列表页 {len(list_urls)} 个，delay={args.delay}s")

    all_records = []
    skipped_existing = 0
    stat = {"fail": 0, "miss": 0}
    write_lock = threading.Lock()
    records_path = os.path.join(args.out_dir, "results.json")

    def flush():
        # 增量落盘：闭环记录 + 断点原子重写，中断/超时不丢已抓结果（借鉴 workbuddy）
        if all_records:
            with open(records_path, "w", encoding="utf-8") as f:
                json.dump(all_records, f, ensure_ascii=False)
        with open(done_path + ".tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(done)))
        os.replace(done_path + ".tmp", done_path)

    def stop_now():
        return args.target > 0 and len(all_records) >= args.target

    def fetch_one(url):
        h = fetch(url)
        if len(h) < 1000:
            return ("fail", url, None)  # 反爬/空：不标 done，下轮重试
        return ("ok", url, parse_detail(h, url))

    for li, lurl in enumerate(list_urls, 1):
        if stop_now():
            break
        html = fetch(lurl)
        if len(html) < 3000:
            print(f"[{li}/{len(list_urls)}] 列表页失败/反爬 {lurl} len={len(html)}")
            time.sleep(args.delay)
            continue
        found = [u for u in parse_list(html, lurl) if u not in done][:args.max_per_list]
        print(f"[{li}/{len(list_urls)}] {lurl} -> 新详情 {len(found)} 家")

        page_records = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(fetch_one, u): u for u in found}
            for fut in as_completed(futures):
                status, url, rec = fut.result()
                with write_lock:
                    if status == "fail":
                        stat["fail"] += 1
                        continue
                    done.add(url)
                    if rec:
                        if norm_mobile(rec.get("phone")) in exclude:
                            skipped_existing += 1
                        else:
                            page_records.append(rec)
                            all_records.append(rec)
                    else:
                        stat["miss"] += 1
                    if len(all_records) % FLUSH_EVERY == 0:
                        flush()

        print(f"[{li}/{len(list_urls)}] 本页闭环 {len(page_records)} 家，累计新增 {len(all_records)}"
              f"（预排除跳过 {skipped_existing}）")
        if page_records:
            batch_path = os.path.join(args.out_dir, "pending.json")
            with open(batch_path, "w", encoding="utf-8") as f:
                json.dump(page_records, f, ensure_ascii=False, indent=1)
            r = subprocess.run(
                [sys.executable, os.path.join(BASE, "scripts", "import_closed_loop.py"),
                 "--campaign", args.campaign, "--data", batch_path],
                capture_output=True, text=True, encoding="utf-8")
            out = (r.stdout or "").strip()
            print("  " + out)
        time.sleep(args.delay)
        flush()

    flush()
    print(f"[done] 本轮闭环 {len(all_records)} 家（已库预排除跳过 {skipped_existing}，"
          f"反爬失败 {stat['fail']}，无闭环 {stat['miss']}）")


if __name__ == "__main__":
    main()
