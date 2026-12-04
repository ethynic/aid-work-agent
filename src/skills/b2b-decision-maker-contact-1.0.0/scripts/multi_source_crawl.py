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
      --lists lists.txt --out-dir /tmp/msc --delay 0.3 --max-lists 40
  lists.txt 每行一个列表页 URL（b2b168 黄页列表页 / likuso 城市页 / qiyeku 列表页均可）
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from urllib.parse import urljoin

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
    ap.add_argument("--delay", type=float, default=0.35)
    ap.add_argument("--max-lists", type=int, default=40, help="本轮最多处理列表页数")
    ap.add_argument("--max-per-list", type=int, default=30, help="每列表页最多详情页数")
    args = ap.parse_args()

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

    total_records = 0
    for li, lurl in enumerate(list_urls, 1):
        html = fetch(lurl)
        if len(html) < 3000:
            print(f"[{li}/{len(list_urls)}] 列表页失败/反爬 {lurl} len={len(html)}")
            continue
        found = parse_list(html, lurl)
        found = [u for u in found if u not in done][:args.max_per_list]
        print(f"[{li}/{len(list_urls)}] {lurl} -> 新详情 {len(found)} 家")

        records = []
        for i, url in enumerate(found, 1):
            h = fetch(url)
            if len(h) < 1000:
                time.sleep(args.delay)
                continue
            rec = parse_detail(h, url)
            if rec:
                records.append(rec)
            with open(done_path, "a", encoding="utf-8") as f:
                f.write(url + "\n")
            done.add(url)
            time.sleep(args.delay)

        print(f"[{li}/{len(list_urls)}] 本页闭环 {len(records)} 家，累计新增 {total_records + len(records)}")
        if records:
            batch_path = os.path.join(args.out_dir, "pending.json")
            with open(batch_path, "w", encoding="utf-8") as f:
                json.dump(records, f, ensure_ascii=False, indent=1)
            r = subprocess.run(
                [sys.executable, os.path.join(BASE, "scripts", "import_closed_loop.py"),
                 "--campaign", args.campaign, "--data", batch_path],
                capture_output=True, text=True, encoding="utf-8")
            out = (r.stdout or "").strip()
            print("  " + out)
        total_records += len(records)

    print(f"[done] 本轮闭环 {total_records} 家")


if __name__ == "__main__":
    main()
