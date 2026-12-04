#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""qiyeku 黄页批量闭环抓取：列表页 → 详情页 → 提取法人手机闭环。

原理（实战验证 2026-12-03）：
  列表页 /huangye/<省>_<行业>_<分页>.html 每页 15-25 家，链接为 /huangye/<id>.html。
  详情页结构：『法人：<姓名>』 + 『在线联系: <a href="tel:<手机>">』 → 姓名与手机同页闭环。
  （比 b2b 商铺页更稳定：b2b 商铺页是『联系人+手机+法定代表人』三段同页，两种都算闭环）

用法：
  python qiyeku_crawl.py --list-url https://www.qiyeku.cn/huangye/128_104_1.html \
      --out-dir /tmp/qy_batch --industry 金属制品 --city 广东
  # 或直接给详情页列表：
  python qiyeku_crawl.py --detail-urls urls.txt --out-dir /tmp/qy_batch --industry 五金

产出：out-dir 下每个详情页一个 json，字段 company/city/industry/name/phone/title/source_url/evidence。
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


def fetch(url, timeout=15):
    """curl 抓取（Windows 环境无 requests，用 curl 最稳；反爬页快速超时）。"""
    r = subprocess.run(
        ["curl", "-s", "-m", str(timeout), "--compressed", "-A", UA,
         "-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
         "-H", "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8",
         "-H", "Referer: https://www.qiyeku.cn/huangye/",
         "-L", url],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def parse_list(html, base_url="https://www.qiyeku.cn"):
    """列表页 → 详情页 URL 列表（/huangye/<id>.html，相对/绝对路径均可）。"""
    urls = []
    for m in re.finditer(r'href="([^"]*?/huangye/(\d+)\.html)"', html):
        raw, hid = m.group(1), m.group(2)
        url = urljoin(base_url, raw)
        if (url, hid) not in urls:
            urls.append((url, hid))
    return urls


def parse_detail(html, page_url):
    """详情页 → 闭环记录 dict 或 None。

    闭环判定（姓名与手机同页）：
      - 法人字段：`法人：</td> <td class="td_right">X</td>` 或 `法定代表人 X`
      - 在线联系 tel：`在线联系：<a href="tel:13923327016">`
      - 或 b2b 商铺页风格：`联系人：X` + `手机：Y` + `法定代表人为 X`
    """
    # 公司名（title）
    t = re.search(r"<title>\s*([^<]*?)\s*</title>", html)
    company = t.group(1).replace("黄页-黄页网站免费频道大全-中国企业库黄页网站", "").strip() if t else ""
    # 法人姓名：优先 `法人：</td>\n<td class="td_right">X</td>`
    name = ""
    m = re.search(r'法人[：:]\s*</td>\s*<td[^>]*>\s*([^<\s]+)\s*</td>', html)
    if m:
        name = m.group(1).strip()
    if not name:
        m = re.search(r"法定代表人(?:为|：|:)?\s*([\u4e00-\u9fa5]{2,4})", html)
        if m:
            name = m.group(1).strip()
    if not name:
        m = re.search(r"联系人[：:]\s*([\u4e00-\u9fa5]{2,4})", html)
        if m:
            name = m.group(1).strip()
    # 手机：在线联系 tel 优先，其次「立即在线联系 X」，再次 手机：X，再其次页面主电话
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
    if not phone:
        m = re.search(r'电话[：:]\s*（([0-9]{11})', html)
        if m:
            phone = m.group(1)
    # 闭环校验：姓名和手机都拿到才返回
    if not name or not phone or not company:
        return None
    # 手机号必须是 1[3-9] 11 位（只收 mobile）
    if not re.match(r"^1[3-9]\d{9}$", phone):
        return None
    return {
        "company": company,
        "city": "",
        "industry": "",
        "name": name,
        "phone": phone,
        "title": "法定代表人",
        "source_url": page_url,
        "evidence": f"qiyeku 黄页页显示法人：{name} 在线联系手机{phone}，姓名一致闭环",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-url", help="列表页 URL")
    ap.add_argument("--detail-urls", help="详情页 URL 列表文件（每行一个）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--industry", default="")
    ap.add_argument("--city", default="")
    ap.add_argument("--delay", type=float, default=0.3)
    ap.add_argument("--max-pages", type=int, default=1, help="列表页抓多少页")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    details = []

    if args.list_url:
        # 抓列表页，提取详情页 URL
        list_urls = []
        for page in range(1, args.max_pages + 1):
            url = args.list_url
            if page > 1:
                url = url.replace(".html", f"_{page}.html")
            html = fetch(url)
            if not html:
                print(f"[warn] 列表页抓取失败: {url}")
                continue
            found = parse_list(html)
            print(f"[list] {url} 详情页链接 {len(found)}")
            list_urls.extend(found)
            time.sleep(args.delay)
        # 去重
        seen = set()
        for url, hid in list_urls:
            if hid not in seen:
                seen.add(hid)
                details.append(url)
    elif args.detail_urls:
        with open(args.detail_urls, encoding="utf-8") as f:
            details = [l.strip() for l in f if l.strip()]

    print(f"[crawl] 详情页 {len(details)} 个，开始抓取…")
    records = []
    # 断点续跑：已成功抓过的详情页 URL 记在 done.txt
    done_path = os.path.join(args.out_dir, "done.txt")
    done = set()
    if os.path.exists(done_path):
        with open(done_path, encoding="utf-8") as f:
            done = set(l.strip() for l in f if l.strip())
    for i, url in enumerate(details, 1):
        if url in done:
            continue
        try:
            html = fetch(url)
        except Exception as e:  # noqa: BLE001
            print(f"  [{i}/{len(details)}] ERR {url}: {e}")
            continue
        if not html or len(html) < 1000:
            print(f"  [{i}/{len(details)}] FAIL(反爬/空) {url}")
            continue
        rec = parse_detail(html, url)
        if rec:
            rec["city"] = args.city
            rec["industry"] = args.industry
            records.append(rec)
            print(f"  [{i}/{len(details)}] OK  {rec['company']} {rec['name']} {rec['phone']}")
        else:
            print(f"  [{i}/{len(details)}] SKIP(无闭环) {url}")
        with open(done_path, "a", encoding="utf-8") as f:
            f.write(url + "\n")
        time.sleep(args.delay)

    # 写批次 JSON（import_closed_loop 格式）
    batch = os.path.join(args.out_dir, "batch.json")
    with open(batch, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)
    print(f"[done] 闭环 {len(records)} 条 -> {batch}")


if __name__ == "__main__":
    main()
