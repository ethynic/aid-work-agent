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
from pathlib import Path
from urllib.parse import urljoin

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

# ---- 反向隧道验证日志（tlog 同款独立文件，写 log/temp/{topic}.log） ----
# 背景：qiyeku 走 151/46 反向隧道出口（AID_SCRAPE_PROXY -> socat 18080/18081）时，
# 隧道常见故障是「SSH 会话活但通道 0 字节」——TCP 可达不代表流量真的走了隧道。
# 本模块记录两类证据，供人工核对隧道是否真实生效：
#   1. 启动时出口 IP 对比：直连出口 IP vs 代理出口 IP（不同 = 生效）
#   2. 抓取期经代理请求的结果流（失败逐条记，成功每 100 条记里程碑）
# 技能脚本是独立子进程（CWD 可能是 /tmp），故不 import src.core.temp_logger，
# 自带落盘实现并按脚本位置解析项目根，不可写时回落 /tmp。

_TUNNEL_TOPIC = "qiyeku-tunnel"
_PROXY_EXIT_URLS = ("https://ifconfig.me/ip", "https://api.ipify.org")
_tlog_dir: Path = None
_fetch_stat = {"ok": 0, "fail": 0}


def _tlog(topic, message, level="INFO"):
    """独立子进程版 tlog：绝对路径落盘，失败静默（临时日志不影响主流程）。"""
    global _tlog_dir
    try:
        if _tlog_dir is None:
            candidates = [Path(__file__).resolve().parents[4] / "log" / "temp",
                          Path("/tmp") / "log" / "temp"]
            for cand in candidates:
                try:
                    cand.mkdir(parents=True, exist_ok=True)
                    probe = cand / ".tlog_write_probe"
                    probe.touch()
                    probe.unlink()
                    _tlog_dir = cand
                    break
                except Exception:  # noqa: BLE001
                    continue
        if _tlog_dir is None:
            return
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {level:<8} | {message}\n"
        with open(_tlog_dir / f"{topic}.log", "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:  # noqa: BLE001
        pass


def mask_proxy(proxy):
    """去掉代理 URL 中的凭据，仅留 scheme://host:port（日志与摘要安全）。"""
    return re.sub(r"(://)[^@/]+@", r"\1", proxy or "")


def exit_ip(proxy=None, timeout=8):
    """查询当前出口 IP：传 proxy 走代理出口，否则直连出口。失败返回空串。"""
    cmd = ["curl", "-s", "-m", str(timeout), "--compressed"]
    if proxy:
        cmd += ["-x", proxy]
    for url in _PROXY_EXIT_URLS:
        try:
            r = subprocess.run(cmd + [url], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout + 5)
            out = (r.stdout or "").strip().splitlines()[0].strip() if r.stdout else ""
            if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", out):
                return out
        except Exception:  # noqa: BLE001
            continue
    return ""


def verify_proxy_tunnel():
    """AID_SCRAPE_PROXY 配置时验证反向隧道是否真实生效（出口 IP 对比）。

    判定：代理出口 IP 查得到且 != 直连出口 IP -> 生效；相同或查不到 = 流量
    没走隧道（隧道断/退化直连）。结果写 tlog（log/temp/qiyeku-tunnel.log）
    并返回 (ok, 摘要文本)——摘要含日志落盘位置，供 stdout 展示。
    """
    proxy = os.environ.get("AID_SCRAPE_PROXY", "").strip()
    if not proxy:
        return True, "AID_SCRAPE_PROXY 未配置，qiyeku 走本机直连出口（不记录隧道日志）"
    direct = exit_ip(None)
    via = exit_ip(proxy)
    ok = bool(via) and via != direct
    if ok:
        msg = f"tunnel check OK: proxy={mask_proxy(proxy)} 直连出口={direct} 代理出口={via}"
    elif via == direct and via:
        msg = (f"tunnel check FAIL: 代理出口与直连出口相同（{via}），流量未走隧道"
               f" proxy={mask_proxy(proxy)}")
    else:
        msg = (f"tunnel check FAIL: 代理出口 IP 查询失败（隧道断/半死），"
               f"直连出口={direct or 'UNKNOWN'} proxy={mask_proxy(proxy)}")
    _tlog(_TUNNEL_TOPIC, msg, level="INFO" if ok else "ERROR")
    log_path = f"{_tlog_dir}/{_TUNNEL_TOPIC}.log" if _tlog_dir else "(落盘失败)"
    return ok, msg + f" [log: {log_path}]"


def probe_url_status(url, timeout=15):
    """探测 URL 连接层状态码，用于区分「主机不可达」与「限流/反爬」。

    返回 curl 的 %{http_code}：000 = 连接层无响应（DNS/超时/RST，换任何出口都无效，
    只能换源或传 --lists）；2xx/3xx = 通道可达，失败是限流/反爬（降速或代理出口）。
    """
    cmd = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
           "-m", str(timeout), "-A", UA, url]
    proxy = os.environ.get("AID_SCRAPE_PROXY", "").strip()
    if proxy:
        cmd[1:1] = ["-x", proxy]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        return (r.stdout or "").strip()
    except Exception:
        return "000"


def _log_fetch_result(url, proxy, ok, rc, length, dur_s):
    """抓取期经代理的结果流：失败逐条记 ERROR，成功每 100 条记里程碑。"""
    masked = mask_proxy(proxy)
    if not ok:
        _fetch_stat["fail"] += 1
        _tlog(_TUNNEL_TOPIC,
              f"proxy fetch FAIL {url} via {masked} rc={rc} len={length} {dur_s:.1f}s",
              level="ERROR")
        return
    _fetch_stat["ok"] += 1
    if _fetch_stat["ok"] % 100 == 0:
        _tlog(_TUNNEL_TOPIC,
              f"proxy fetch x100 milestone: ok={_fetch_stat['ok']} fail={_fetch_stat['fail']} "
              f"via {masked}（最近 100 条内隧道持续可用）")


def fetch(url, timeout=15):
    """curl 抓取（Windows 环境无 requests，用 curl 最稳；反爬页快速超时）。

    环境变量 AID_SCRAPE_PROXY 非空时走该代理出口（如 http://user:pass@host:port），
    用于机房 IP 被名录站限流时切换住宅代理出口——部署层配环境变量即可，脚本零改动
    （workbuddy 2026-12-04 实测桌面网络 24 并发可扛，机房 IP 是反爬差距的根源）。
    经代理的请求结果流写 tlog（qiyeku-tunnel 主题），验证反向隧道真实生效。
    """
    cmd = ["curl", "-s", "-m", str(timeout), "--compressed", "-A", UA,
           "-H", "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "-H", "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8",
           "-H", "Referer: https://www.qiyeku.cn/huangye/",
           "-L", url]
    proxy = os.environ.get("AID_SCRAPE_PROXY", "").strip()
    if proxy:
        cmd[1:1] = ["-x", proxy]
    started = time.time()
    r = subprocess.run(
        cmd,
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = r.stdout if r.returncode == 0 else ""
    if proxy:
        _log_fetch_result(url, proxy, bool(out) and len(out) >= 1000,
                          r.returncode, len(out or ""), time.time() - started)
    return out


class AdaptiveGate:
    """反爬自适应降速门：连续失败（空页/000/5xx）时插入递增休眠，缓解机房 IP 限流。

    用法（串行循环或并发 worker 内均可，线程安全靠 GIL 的计数原子性）：
        gate = AdaptiveGate()
        html = fetch(url)
        if len(html) < 1000:
            gate.on_fail()   # 触发时内部 sleep 并打印提示
        else:
            gate.on_ok()     # 成功后逐级恢复
    """

    def __init__(self, threshold=5, base_sleep=10.0, max_sleep=60.0):
        self.threshold = max(1, threshold)
        self.base_sleep = base_sleep
        self.max_sleep = max_sleep
        self._consec_fail = 0
        self._level = 0

    def on_fail(self):
        """记录一次失败；连续失败达到 threshold 时按 level 指数休眠（10/20/40/60s 封顶）。"""
        self._consec_fail += 1
        if self._consec_fail >= self.threshold:
            self._level = min(self._level + 1, 4)
            self._consec_fail = 0
            sleep_s = min(self.base_sleep * (2 ** (self._level - 1)), self.max_sleep)
            print(f"[adaptive] 连续反爬触发降速，休眠 {sleep_s:.0f}s（level={self._level}，"
                  f"持续恶化请换数据源或配 AID_SCRAPE_PROXY 出口）", flush=True)
            time.sleep(sleep_s)
            return sleep_s
        return 0.0

    def on_ok(self):
        """成功一次：清零连败计数，并逐级恢复降速档位。"""
        self._consec_fail = 0
        if self._level > 0:
            self._level -= 1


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

    # 反向隧道生效验证：出口 IP 对比，未生效立即暴露而非等抓取全败才排查
    _tunnel_ok, _tunnel_msg = verify_proxy_tunnel()
    print("[proxy] " + _tunnel_msg)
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
