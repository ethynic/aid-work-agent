#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""官网巡检执行器（B2B_WEB_SCRAPE 注入用）—— bridge 到 web-search-pro 的抓取实现。

上游 b2b-decision-maker-contact 的 batch_delegate.py 要求巡检执行器支持::

    <url> --json --out <file> [--company C] [--country CC] [--insecure]

并按如下 payload 结构消费（cmd_contacts 映射 + run_one 摘要）::

    {"url": ..., "base_url": ..., "emails": [{email, type, function, relevance, sources}],
     "phones": [{value, phone_type}], "pages_fetched": [...], "site_text": "...",
     "valid_target_count": N, "needs_fallback_search": bool}

web-search-pro 的 ``web_search.py extract`` 只输出纯字符串邮箱列表（无
type/function/relevance，phones 无分类），且不支持 ``--out``，不能直接注入。
本适配器复用其 ``fetch_raw`` / ``extract_contacts``（抓取、反劫持、tel: / 标签
电话抽取、渲染兜底等全部能力），再做三件补齐：

1. **邮箱反混淆**：每页跑 ``email_deobfuscate.extract_emails``（ROT13 /
   Cloudflare / data-enc-email / [at] / JSON-LD），带 method + 来源页 URL，
   对齐 SKILL.md 铁律 4「官网邮箱必做反混淆」。
2. **邮箱分类**：按前缀职能词典判 ``type``（personal/generic）与
   ``function``，relevance ∈ {relevant, generic}——对齐 batch_delegate
   ``cmd_contacts`` 的置信度映射口径（personal→high / generic→medium）。
3. **电话分类**：输出 ``phone_type``（mobile/landline/toll_free/switchboard），
   显式规则优先、判不出的留空由上层按证据标注（SKILL.md 铁律 10）。

本脚本只巡检给定 URL，不搜索。搜索执行器见 SKILL.md（web_search.py 注入
``B2B_WEB_SEARCH``）。

用法::

    python aid_scrape_executor.py https://example.com --json --out /tmp/r.json \
        [--company "ACME"] [--country DE] [--insecure]

退出码：0 有结构化结果（即使零邮箱也有效）；3 依赖/参数错误。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from email_deobfuscate import extract_emails as deob_extract_emails  # noqa: E402

# 常见联系页路径（同域有限探测，控制抓取量）
CONTACT_PATHS = (
    "/contact", "/contact-us", "/contact.html", "/about", "/about-us",
    "/about/contact", "/kontakt", "/contato", "/lianxi", "/contact/",
)

# 职能前缀词典 → function 标注；命中即 generic（公开窗口/职能邮箱，非个人直线）
FUNCTION_PREFIXES = (
    ("hr", "HR"), ("jobs", "招聘"), ("career", "招聘"), ("recruit", "招聘"),
    ("info", "综合窗口"), ("contact", "综合窗口"), ("hello", "综合窗口"),
    ("office", "综合窗口"), ("sales", "销售"), ("service", "客服"),
    ("support", "技术支持"), ("tech", "技术"), ("it.", "技术"),
    ("admin", "行政"), ("finance", "财务"), ("billing", "财务"),
    ("accounting", "财务"), ("marketing", "市场"), ("press", "公关"),
    ("media", "公关"), ("legal", "法务"), ("purchase", "采购"),
    ("procurement", "采购"), ("buying", "采购"), ("sourcing", "采购"),
    ("noreply", "系统"), ("no-reply", "系统"), ("postmaster", "系统"),
    ("webmaster", "系统"), ("notice", "系统"), ("verify", "系统"),
)

# 电话分类规则（显式规则优先；判不出留空，由上层按页面证据标注）
_MOBILE_CN = re.compile(r"^1[3-9]\d{9}$")
_LANDLINE_CN = re.compile(r"^0\d{2,3}\d{7,8}$")


def classify_email(addr: str):
    """按前缀职能词典判 (type, function, relevance)。"""
    local = addr.split("@", 1)[0].lower()
    for prefix, fn in FUNCTION_PREFIXES:
        if local == prefix or local.startswith(prefix + ".") or local.startswith(prefix + "-") \
                or local.startswith(prefix + "_"):
            return "generic", fn, "generic"
    return "personal", "", "relevant"


def normalize_phone(raw: str, country: str = "") -> str:
    """轻量规范化：去空白/括号；00 前缀转 +；CN 场景补 +86；不可判保持原样。"""
    v = re.sub(r"[\s()\-\.]", "", (raw or "").strip())
    if not v:
        return ""
    if v.startswith("00"):
        v = "+" + v[2:]
    digits = re.sub(r"\D", "", v)
    cc = (country or "").strip().upper()
    if not v.startswith("+"):
        if cc == "CN":
            if _MOBILE_CN.match(digits) or digits.startswith(("400", "800")):
                v = "+86" + digits
            elif _LANDLINE_CN.match(digits):
                # E.164 大陆固话去区号前导 0：0510-86685808 -> +8651086685808
                v = "+86" + digits.lstrip("0")
            elif digits.startswith("86") and len(digits) > 11:
                v = "+" + digits
        elif re.fullmatch(r"\d{10,15}", digits):
            # 已含国家码形态（国际站常见全数字写法），无法可靠判国家码，保守加 +
            v = "+" + digits
    return v


def classify_phone(value: str, country: str = "") -> str:
    """phone_type 推断：mobile/landline/toll_free/switchboard；判不出返回空串。"""
    v = (value or "").strip()
    digits = re.sub(r"\D", "", v)
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("+"):
        digits = digits[1:]
    cc = (country or "").strip().upper()
    if cc == "CN" or digits.startswith("86"):
        d = digits[2:] if digits.startswith("86") and len(digits) > 11 else digits
        if _MOBILE_CN.match(d):
            return "mobile"
        if d.startswith(("400", "800")):
            return "toll_free"
        if _LANDLINE_CN.match(d) or re.fullmatch(r"\d{10,12}", d):
            # ^\d{10,12}$ 兜底覆盖 E.164 无前导 0 的固话（+8651086685808）；
            # 总机无法从号码本身判定，留空由证据标注
            return "landline"
        return ""
    # 海外：北美 800/833/844/855/866/877/888 免费电话段 → toll_free；其余不判
    if cc in ("US", "CA") and len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    if cc in ("US", "CA") and len(digits) == 10 and \
            digits[:3] in ("800", "833", "844", "855", "866", "877", "888"):
        return "toll_free"
    return ""


def _load_web_search():
    """定位 web_search.py：环境变量优先，其次容器约定路径 glob。"""
    cand = (os.environ.get("AID_WEB_SEARCH_PY") or "").strip()
    if cand and Path(cand).exists():
        return str(Path(cand).resolve())
    import glob
    for pat in ("/app/src/skills/web-search-pro-*/scripts/web_search.py",
                str(SCRIPT_DIR.parent.parent / "web-search-pro-*/scripts/web_search.py")):
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    print("[错误] 未找到 web-search-pro 的 web_search.py：请设 AID_WEB_SEARCH_PY="
          "<web_search.py 绝对路径>（与 B2B_WEB_SEARCH 同一文件）", file=sys.stderr)
    raise SystemExit(3)


def _same_host(base: str, url: str) -> bool:
    try:
        return urlparse(url).netloc.replace("www.", "") == \
            urlparse(base).netloc.replace("www.", "")
    except ValueError:
        return False


def probe_site(url: str, company: str = "", country: str = "", insecure: bool = False):
    """抓首页 + 有限联系页，产出 batch_delegate 契约 payload。"""
    ws_dir = Path(_load_web_search()).parent
    sys.path.insert(0, str(ws_dir))
    import web_search  # noqa: E402

    verify = not insecure
    emails: dict[str, dict] = {}
    phones: dict[str, dict] = {}
    pages_fetched = []
    site_text_parts = []

    base = url if urlparse(url).scheme else "https://" + url
    fetch_list = [base]
    try:
        home_html = web_search.fetch_raw(base, verify=verify)
    except Exception as e:  # noqa: BLE001 - 上游 fetch_raw 可能抛 requests 异常
        return {
            "url": url, "base_url": base, "company": company, "country": country,
            "emails": [], "phones": [], "pages_fetched": [{"url": base, "status": "error"}],
            "site_text": "", "valid_target_count": 0, "needs_fallback_search": True,
            "error": f"{type(e).__name__}: {str(e)[:160]}",
        }

    # 首页找联系页链接（同域有限探测）
    contact_links = []
    for m in re.finditer(r'href=["\']([^"\'#]+)["\']', home_html or "", re.I):
        href = m.group(1)
        if re.search(r"contact|kontakt|lianxi|about", href, re.I) and href not in contact_links:
            joined = urljoin(base + "/", href)
            if _same_host(base, joined):
                contact_links.append(joined)
    fetch_list += contact_links[:2]
    fetch_list += [urljoin(base, p) for p in CONTACT_PATHS[:3]]
    seen_pages = set()
    fetched_html: dict[str, str] = {}

    for page_url in fetch_list:
        page_url = page_url.rstrip("/")
        key = page_url or base
        if key in seen_pages or len(seen_pages) >= 6:
            continue
        seen_pages.add(key)
        try:
            html = home_html if page_url == base.rstrip("/") else None
            if html is None:
                html = web_search.fetch_raw(page_url, verify=verify)
        except Exception:  # noqa: BLE001 - 单页失败不拖垮整站巡检
            pages_fetched.append({"url": page_url, "status": "error"})
            continue
        fetched_html[page_url] = html
        pages_fetched.append({"url": page_url, "status": "ok"})
        if page_url == base.rstrip("/"):
            site_text_parts.append(web_search.extract_text(html)[:4000])

        # 邮箱：反混淆抽取（带 method + 来源页 URL）
        for addr, (method, src_url) in deob_extract_emails(html, page_url).items():
            etype, fn, rel = classify_email(addr)
            entry = emails.setdefault(addr, {
                "email": addr, "type": etype, "function": fn, "relevance": rel,
                "sources": [],
            })
            tag = f"{src_url or page_url}#{method}"
            if tag not in entry["sources"]:
                entry["sources"].append(tag)

        # 电话：extract_contacts 的 tel:/标签/号码模式 + phone_type 分类
        d = web_search.extract_contacts(html, page_url)
        for p in d.get("phones") or []:
            val = normalize_phone(p, country)
            if not val or len(re.sub(r"\D", "", val)) < 7:
                continue
            if val not in phones:
                phones[val] = {
                    "value": val,
                    "phone_type": classify_phone(val, country),
                    "source_url": page_url,
                }

    site_text = "\n".join(site_text_parts)
    return {
        "url": url,
        "base_url": base,
        "company": company,
        "country": country,
        "title": web_search.page_title(home_html) if home_html else "",
        "emails": list(emails.values()),
        "phones": list(phones.values()),
        "pages_fetched": pages_fetched,
        "site_text": site_text,
        "valid_target_count": 1 if any(p["status"] == "ok" for p in pages_fetched) else 0,
        "needs_fallback_search": not emails,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="官网巡检执行器（B2B_WEB_SCRAPE 适配 web-search-pro）")
    ap.add_argument("url")
    ap.add_argument("--json", action="store_true", help="恒为 JSON 输出（兼容上游约定，默认即 JSON）")
    ap.add_argument("--out", default="", help="结果写入该文件（batch_delegate 传入）")
    ap.add_argument("--company", default="")
    ap.add_argument("--country", default="")
    ap.add_argument("--insecure", action="store_true", help="跳过 TLS 校验（内网自签证书）")
    args = ap.parse_args()

    payload = probe_site(args.url, company=args.company, country=args.country,
                         insecure=args.insecure)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
