#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""qiyeku 黄页一条命令整链抓取（关键词 → 列表页发现 → 详情并发抓取 → 闭环导入）。

2026-12-08 生产 trace（tr_runner_2197f04b844549668ec2fcbdca837f85）实证：LLM 在主
循环里逐轮盲试列表页 URL 编码（一个 span 试 10 种变体）+ 串行 curl + 搜索引擎先败
7 分钟，28 分钟仅出 19 条。本脚本把「发现→抓取→闭环→导入」全部收进一次
skill_execute，LLM 只在开始给参数、结束时读 summary 行，抓取循环零 LLM 参与。

发现链（2026-12-09 站点实测快照，勿凭记忆拼 URL）：
  /huangye/                            省级索引：/huangye/province-<pid>.html，
                                       链接文本「上海市黄页名录大全」
  /huangye/province-<pid>.html         省内行业列表：/huangye/<pid>_<iid>.html，
                                       链接文本「上海市房地产业黄页名录大全[9091]」
                                       （方括号为该行业公司数，可用于排序/规模预估）
  /huangye/<pid>_<iid>.html            行业列表页第 1 页；第 N 页（N>=2）为
                                       /huangye/<pid>_<iid>_<N>.html
  详情页 /huangye/<id>.html            闭环抓取优先 m.qiyeku.cn/hy<id>（移动黄页，
                                       同 ID，实测 90% 命中率），失败回退 www 桌面页

用法（一条命令跑完全链）：
  python scripts/qy_pipeline.py --city 上海 --industry 房地产 --campaign sh-dev-cabinet \
      --target 10 --workers 8 --max-pages 5 --exclude-values /tmp/known_values.txt

  --lists 传入列表页文件时跳过发现阶段（兼容已拿到列表 URL 的场景）。

匹配不到省/行业时不盲试：stdout 打印站点候选名清单并以 exit code 3 退出，
LLM 下一轮用候选里的准确名称重发同一命令即可（一轮反馈，不是 URL 试错）。

输出：stdout 末尾一行 `[pipeline] {...}` summary JSON（LLM 直接引用汇报），
其余过程行供排查。达标即停（--target）；AID_SCRAPE_PROXY 环境变量非空时走代理出口。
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from qiyeku_crawl import fetch, parse_list, parse_detail, AdaptiveGate, verify_proxy_tunnel, probe_url_status  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HUANGYE_INDEX = "https://www.qiyeku.cn/huangye/"
MOBILE_TPL = "https://m.qiyeku.cn/hy{hid}"
DESKTOP_TPL = "https://www.qiyeku.cn/huangye/{hid}.html"
MAX_WORKERS = 24
FLUSH_EVERY = 500

EXIT_NO_MATCH = 3


def norm_mobile(raw):
    """与 lead_scout_db.norm_value('call') 同口径：仅保留数字，+86 前缀归一。"""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 13 and digits.startswith("86") and digits[2:].startswith("1"):
        digits = digits[2:]
    return digits


# ---- 发现阶段解析（纯函数，可单测） ----

def parse_provinces(html):
    """/huangye/ 索引页 → [(url, 省名)]（省名已剥「黄页名录大全」后缀）。"""
    out = []
    for m in re.finditer(r'href="(/huangye/province-\d+\.html)"[^>]*>([^<]+)<', html):
        name = m.group(2).replace("黄页名录大全", "").strip()
        out.append((m.group(1), name))
    return list(dict.fromkeys(out))


def keyword_match(keyword, name):
    """中文关键词双向子串匹配（「上海」↔「上海市黄页名录」均命中）。"""
    kw = (keyword or "").strip()
    return bool(kw) and (kw in name or name in kw)


def pick_province(entries, city):
    """按中文关键词选省份，返回 (url, name) 或 (None, 候选清单文本)。"""
    for url, name in entries:
        if keyword_match(city, name):
            return url, name
    return None, "、".join(n for _, n in entries[:40])


def parse_industries(html):
    """省份页 → [(url, 行业名, 公司数)]（行业名剥省市前缀与「黄页名录大全[计数]」后缀）。"""
    out = []
    for m in re.finditer(r'href="(/huangye/(\d+)_(\d+)\.html)"[^>]*>([^<]+)<', html):
        raw_name = m.group(4)
        cm = re.search(r'\[(\d+)\]', raw_name)
        cnt = int(cm.group(1)) if cm else 0
        name = re.sub(r'黄页名录大全\s*\[\d+\]\s*$', '', raw_name).strip()
        # 剥省市前缀（如「上海市房地产业」→「房地产业」），便于与用户关键词双向匹配
        name = re.sub(r'^.+?(?:省|市|自治区|特别行政区)', '', name, count=1) or name
        out.append(("https://www.qiyeku.cn" + m.group(1), name, cnt))
    return list(dict.fromkeys(out))


def pick_industries(entries, industry, limit=3):
    """按中文关键词选行业，命中按「名字更短（更精确）优先、公司数大优先」排序取前 limit。

    返回 (命中列表, 候选清单文本)；未命中时命中列表为空。
    """
    hits = [(u, n, c) for u, n, c in entries if keyword_match(industry, n)]
    hits.sort(key=lambda x: (len(x[1]), -x[2]))
    hits = hits[:limit]
    cands = sorted(entries, key=lambda x: -x[2])[:40]
    return hits, "、".join(n for _, n, _ in cands)


def list_page_urls(industry_url, max_pages):
    """行业列表页 → 含分页的 URL 列表（第 1 页为不带分页后缀的原始 URL）。"""
    urls = [industry_url]
    if max_pages > 1:
        base = industry_url[:-len(".html")] if industry_url.endswith(".html") else industry_url
        for p in range(2, max_pages + 1):
            urls.append(f"{base}_{p}.html")
    return urls


# ---- 抓取与导入 ----

def import_batch(campaign, records, work_dir):
    """闭环记录写入 campaign（复用 import_closed_loop）。"""
    if not records:
        print("  无新增，跳过导入")
        return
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
    if os.path.exists(batch_path):
        os.remove(batch_path)


def load_exclude_set(path):
    if not path:
        return set()
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        print(f"[warn] --exclude-values 文件不存在，跳过预排除: {p}")
        return set()
    with open(p, encoding="utf-8") as f:
        return set(l.strip() for l in f if l.strip())


def discover_list_urls(args):
    """发现阶段：省/行业匹配 → 列表页 URL（含分页）。失败打印候选并返回 None。"""
    idx_html = fetch(HUANGYE_INDEX)
    if len(idx_html) < 5000:
        # 区分两种失败形态（2026-12-15 生产 trace 实证：www.qiyeku.cn 主机整体
        # 不可达时，配任何代理出口都无效，误导 LLM 反复重试/清空代理）
        status = probe_url_status(HUANGYE_INDEX)
        if status in ("000", ""):
            print(f"[discover] 黄页索引主机不可达（{HUANGYE_INDEX} 连接层无响应 http=000，"
                  f"换出口无效），勿重试本命令：换数据源（b2b168/likuso/11467），"
                  f"或用 multi_source_crawl.py --lists 直接传列表页 URL")
        else:
            print(f"[discover] 黄页索引抓取失败 len={len(idx_html)}（http={status}，"
                  f"限流/反爬），降速重试或配 AID_SCRAPE_PROXY 出口")
        return None
    prov_url, prov_hint = pick_province(parse_provinces(idx_html), args.city)
    if not prov_url:
        print(f"[discover] 省级未匹配 --city '{args.city}'，站点候选：{prov_hint}")
        return None
    print(f"[discover] 省份命中: {prov_url}")

    prov_html = fetch("https://www.qiyeku.cn" + prov_url)
    if len(prov_html) < 5000:
        status = probe_url_status("https://www.qiyeku.cn" + prov_url)
        if status in ("000", ""):
            print(f"[discover] 省份页主机不可达（http=000，换出口无效），"
                  f"换数据源或用 multi_source_crawl.py --lists 传列表页 URL")
        else:
            print(f"[discover] 省份页抓取失败 len={len(prov_html)}（http={status}，限流/反爬）")
        return None
    hits, ind_hint = pick_industries(parse_industries(prov_html), args.industry)
    if not hits:
        print(f"[discover] 行业未匹配 --industry '{args.industry}'，"
              f"该省规模前 40 候选：{ind_hint}")
        return None
    for u, n, c in hits:
        print(f"[discover] 行业命中: {n}（{c} 家）-> {u}")

    urls = []
    for u, _, _ in hits:
        urls.extend(list_page_urls(u, args.max_pages))
    return urls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--city", default="", help="省份中文关键词（如 上海 / 广东）")
    ap.add_argument("--industry", default="", help="行业中文关键词（如 房地产 / 金属制品）")
    ap.add_argument("--lists", default="", help="列表页 URL 文件（传了则跳过发现阶段）")
    ap.add_argument("--campaign", default="", help="campaign 目录名；缺省只落盘不导入")
    ap.add_argument("--out-dir", default="/tmp/qy_pipeline", help="断点与批次落盘目录")
    ap.add_argument("--workers", type=int, default=8, help="详情页并发 1-%d（默认 8）" % MAX_WORKERS)
    ap.add_argument("--delay", type=float, default=0.35, help="列表页间隔秒数")
    ap.add_argument("--max-pages", type=int, default=3, help="每行业列表页抓多少页（每页约 20 家）")
    ap.add_argument("--target", type=int, default=0, help="目标闭环条数，达标提前停止（0=跑完全部）")
    ap.add_argument("--exclude-values", default="",
                    help="已库坐标文件（lead_scout_db.py known-values --out 导出），命中号码跳过")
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

    # ---- 阶段 0/1：发现或读列表页文件，收集详情页任务池 ----
    if args.lists:
        with open(args.lists, encoding="utf-8") as f:
            list_urls = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        if args.limit_lists > 0:
            list_urls = list_urls[:args.limit_lists]
    else:
        if not args.city or not args.industry:
            print("[pipeline] 未传 --lists 时 --city 与 --industry 必填")
            sys.exit(2)
        list_urls = discover_list_urls(args)
        if list_urls is None:
            sys.exit(EXIT_NO_MATCH)
        if args.limit_lists > 0:
            list_urls = list_urls[:args.limit_lists]

    tasks = []
    seen_hids = set(done)  # 断点：已抓详情页直接跳过
    for li, lurl in enumerate(list_urls, 1):
        html = fetch(lurl)
        if len(html) < 5000:
            print(f"[list {li}/{len(list_urls)}] 列表页反爬/失败 {lurl}")
            time.sleep(args.delay)
            continue
        found = parse_list(html)
        fresh = 0
        for _, hid in found:
            murl = MOBILE_TPL.format(hid=hid)
            if murl not in done and hid not in seen_hids:
                seen_hids.add(hid)
                tasks.append(murl)
                fresh += 1
        print(f"[list {li}/{len(list_urls)}] {lurl} -> {len(found)} 家（新增 {fresh}）")
        # 达标前瞻：任务池够 target 的 4 倍就停止翻列表页，别为长尾多烧列表请求
        if args.target > 0 and len(tasks) >= args.target * 4:
            print(f"[list] 任务池 {len(tasks)} 已达 target×{args.target} 的 4 倍，停止翻页")
            break
        time.sleep(args.delay)
    print(f"[pipeline] 详情任务 {len(tasks)} 个，workers={workers}，断点 {len(done)}，已库预排除 {len(exclude)}")

    # ---- 阶段 2：并发抓详情页，闭环记录增量落盘，达标即停，自适应降速 ----
    records = []
    skipped_existing = 0
    stat = {"done": 0, "fail": 0, "miss": 0}
    write_lock = threading.Lock()
    gate = AdaptiveGate()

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
            # 移动黄页失败回退桌面页（同 ID，www.qiyeku.cn/huangye/<id>.html）
            hm = re.search(r'/hy(\d+)$', murl) or re.search(r'/huangye/(\d+)\.html$', murl)
            if hm:
                h2 = fetch(DESKTOP_TPL.format(hid=hm.group(1)))
                if len(h2) >= 1000:
                    return ("ok", murl, parse_detail(h2, DESKTOP_TPL.format(hid=hm.group(1))))
            return ("fail", murl, None)
        rec = parse_detail(h, murl)
        return ("ok", murl, rec)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_one, u): u for u in tasks}
        for fut in as_completed(futures):
            status, murl, rec = fut.result()
            with write_lock:
                stat["done"] += 1
                if status == "ok":
                    gate.on_ok()
                    done.add(murl)
                    if rec:
                        if norm_mobile(rec.get("phone")) in exclude:
                            skipped_existing += 1
                        else:
                            rec["industry"] = args.industry
                            records.append(rec)
                    else:
                        stat["miss"] += 1
                else:
                    stat["fail"] += 1
                    gate.on_fail()
                if stat["done"] % FLUSH_EVERY == 0:
                    flush()
                    print(f"[progress] 已抓 {stat['done']} 闭环 {len(records)} "
                          f"预排除 {skipped_existing} 反爬 {stat['fail']} 无闭环 {stat['miss']}", flush=True)
            if stop_now():
                break
        if stop_now():
            for f2 in futures:
                f2.cancel()
            pool.shutdown(wait=True, cancel_futures=True)

    flush()

    # ---- 阶段 3：导入 campaign ----
    if records and args.campaign:
        for i in range(0, len(records), 1000):
            import_batch(args.campaign, records[i:i + 1000], args.out_dir)

    summary = {
        "city": args.city, "industry": args.industry,
        "list_pages": len(list_urls), "detail_tasks": len(tasks),
        "closed_loop": len(records), "skipped_existing": skipped_existing,
        "fail": stat["fail"], "miss": stat["miss"], "target": args.target,
        "campaign": args.campaign,
    }
    print("[pipeline] " + json.dumps(summary, ensure_ascii=False))
    if args.target > 0 and len(records) < args.target:
        print(f"[pipeline] 达标 {len(records)}/{args.target} 未满足：反爬失败 {stat['fail']} 条未标 done，"
              f"重发同一命令断点续跑；持续失败请换 --industry 候选名或配代理出口")


if __name__ == "__main__":
    main()
