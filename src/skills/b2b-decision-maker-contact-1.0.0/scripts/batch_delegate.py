#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量委托执行器：把 N 次「停等 + 贴回 JSON」压缩成 1 次 Bash + 1 行摘要。

背景
----
本技能 v3.0.0 起把搜索/爬取委托给外层智能体。若按「每家公司发一个
SEARCH_TASK / SCRAPE_TASK，停下等待、贴回结果」执行，一轮 40 家客户的
campaign 会产生 150~300 次模型 turn，且每次都要重放完整 SKILL.md 与历史
上下文 —— 这才是"反复调用大模型"的真实来源。脚本本身零 AI 依赖。

本脚本是纯本地子进程编排（不调用任何大模型）：一次吃下整批任务，逐个/按
小并发调用**外层智能体注入的检索执行器**（B2B_WEB_SEARCH / B2B_WEB_SCRAPE），
结果全部落盘到 --out-dir，stdout 只输出一行摘要。外层智能体只需执行一次
Bash，再按需读取落盘文件，不必把几十份 JSON 贴回对话。

v3.3.8 起本技能不捆绑、也不假设任何检索技能：执行脚本必须由外层智能体
显式注入；未注入时直接报错并提示走宿主检索能力，不再静默回退到本机路径。

用法
----
# 第 3/4/5-6 步：批量搜索（queries.txt 每行一条纯文本 query，# 开头为注释）
python scripts/batch_delegate.py search \
    --input workspace/campaigns/de-bath-2026/queries.txt \
    --out-dir workspace/campaigns/de-bath-2026/search \
    --region DE --per-query 10 --companies-only

# 第 7+8 步：批量巡检官网（直接吃 leads.csv，同时拿 site_text 与 emails）
python scripts/batch_delegate.py scrape \
    --input workspace/campaigns/de-bath-2026/leads.csv \
    --out-dir workspace/campaigns/de-bath-2026/probe

# 第 8 步：把 probe 报告转成 contacts 标准行（字段映射 + 补 company/来源/置信度）
python scripts/batch_delegate.py contacts \
    --probe workspace/campaigns/de-bath-2026/probe \
    --out   workspace/campaigns/de-bath-2026/contacts_entries.json
python scripts/lead_db.py add-contact <campaign> contacts_entries.json

**必需：由外层智能体注入检索执行器**（本技能不自带、不分发检索实现）
  B2B_WEB_SEARCH     search 模式执行脚本的完整路径（须支持 `search <query> --json`）
  B2B_WEB_SCRAPE     scrape 模式执行脚本的完整路径（须支持 `<url> --json [--out <file>]`；
                     `--out` 可写文件，脚本若已支持 stdout JSON 亦可忽略该参数）
  contacts 子命令是纯本地映射，不需要注入任何执行器。
未注入时脚本以退出码 3 明确报错，外层智能体应改用宿主 WebSearch/WebFetch
完成本批检索，或提供符合上述接口的执行脚本。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlparse

def _injected_executor(env_name: str):
    """检索执行器只能由外层智能体注入；返回 None 表示未注入。"""
    raw = (os.environ.get(env_name) or "").strip()
    return Path(raw).expanduser() if raw else None


SEARCH_SCRIPT = _injected_executor("B2B_WEB_SEARCH")
PROBE_SCRIPT = _injected_executor("B2B_WEB_SCRAPE")


def log(msg: str) -> None:
    """进度信息一律走 stderr，保证 stdout 只有最后一行摘要。"""
    print(msg, file=sys.stderr, flush=True)


# ---- 代理出口/反向隧道 tlog（独立落盘 log/temp/websearch-tunnel.log） ----
# 与 web_search.py 的 websearch-tunnel 主题共用同一文件：本层记批量分片计划
# 与整批结果（ok/failed/remaining），子进程 web_search.py 记单请求级
# 代理失败熔断与成功里程碑。同款自落盘实现（独立子进程，不 import
# src.core.temp_logger），按脚本位置解析项目根，不可写时回落 /tmp。
_TUNNEL_TOPIC = "websearch-tunnel"
_tlog_dir = None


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


def _proxy_label(proxy):
    """日志展示用代理标识：去 BasicAuth 凭据，仅保留 host:port。"""
    try:
        netloc = urlparse(proxy).netloc.rsplit("@", 1)[-1]
        return netloc or "proxy"
    except Exception:
        return "proxy"


class ExitPacer:
    """出口级限速：同一代理出口的相邻任务至少间隔 delay 秒再派生。

    百度风控是行为级的：换出口只能分摊速率，压不住速率本身。批量脚本
    在任务派生前按出口记账，保证每个出口的查询节奏可配（--exit-delay）。
    """

    def __init__(self, delay: float):
        self.delay = max(0.0, float(delay))
        self._last: dict = {}
        self._lock = threading.Lock()

    def wait(self, exit_key) -> None:
        if not exit_key or self.delay <= 0:
            return
        with self._lock:
            now = time.time()
            last = self._last.get(exit_key, 0.0)
            wait_s = last + self.delay - now
            self._last[exit_key] = max(now, last + self.delay)
        if wait_s > 0:
            time.sleep(wait_s)


def _baidu_proxy_list() -> list:
    """读 WEBSEARCH_BAIDU_PROXY（与 web_search.py 同一来源），逗号分隔。"""
    raw = os.environ.get("WEBSEARCH_BAIDU_PROXY", "")
    return [p.strip() for p in raw.split(",") if p.strip()]


def slugify(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:48] or fallback)


def parse_json_loose(text: str):
    """外部脚本的 stdout 可能夹有 [口径] / 进度行，从中提取 JSON。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    tried = 0
    for i, ch in enumerate(text):
        if ch not in "{[":
            continue
        if tried >= 20:
            break
        tried += 1
        try:
            return json.loads(text[i:])
        except (ValueError, TypeError):
            continue
    return None


def load_scrape_tasks(input_path: Path, status_filter: str):
    """从 leads.csv / jsonl / txt 读取待巡检的官网。"""
    tasks = []
    suffix = input_path.suffix.lower()
    if suffix == ".csv":
        with input_path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                url = (row.get("website") or row.get("url") or row.get("domain") or "").strip()
                status = (row.get("status") or "").strip().lower()
                if not url:
                    continue
                if status_filter and status and status not in status_filter:
                    continue
                tasks.append({
                    "url": url,
                    "company": (row.get("company") or "").strip(),
                    "country": (row.get("country") or "").strip(),
                })
    else:
        with input_path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("{"):
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    url = (obj.get("url") or obj.get("website") or "").strip()
                    if url:
                        tasks.append({
                            "url": url,
                            "company": (obj.get("company") or "").strip(),
                            "country": (obj.get("country") or "").strip(),
                        })
                else:
                    tasks.append({"url": line, "company": "", "country": ""})
    return tasks


def load_search_tasks(input_path: Path):
    """每行一条纯文本 query（# 为注释）；兼容 SEARCH_TASK JSON 对象行。

    v3.3.7：旧文档曾把 TASK JSON 写进 queries.txt，会被整行当成搜索词，
    导致全部查询无关并触发无意义的重查。这里补上解析：JSON 行只取 query，
    region / limit / companies_only 一律由本脚本 CLI 统一控制。
    """
    tasks = []
    with input_path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("{"):
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                query = (obj.get("query") or "").strip()
                if query:
                    tasks.append({"query": query})
                continue
            tasks.append({"query": line})
    return tasks


def run_one(mode: str, task: dict, out_dir: Path, args, idx: int,
            shard=None, pacing: "ExitPacer | None" = None):
    """执行单个子任务，结果写盘；返回 (文件名, ok, 摘要, 错误)。

    shard：本任务的代理出口分片（轮转后的 WEBSEARCH_BAIDU_PROXY 列表，
    本任务出口排在首位）——子进程 env 注入该列表，消除 web_search.py
    进程级 cursor 归零导致「每任务第一发 baidu 都打同一出口」的结构性
    连击。pacing：出口级限速记账（见 ExitPacer）。
    """
    name = f"{idx:03d}-{slugify(task.get('company') or task.get('url') or task.get('query', ''))}"
    dest = out_dir / f"{name}.json"
    if args.skip_existing and dest.exists():
        # 只跳过「上次确实成功」的记录。失败/损坏的旧报告必须重跑，
        # 否则 failed 站会被无声洗白成 ok（v3.3.7 修复）。
        try:
            prev = json.loads(dest.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            prev = None
        if isinstance(prev, dict) and prev.get("ok") is True:
            # 跳过的记录也要带上原有命中数，否则断点续跑后摘要会误报 hits=0
            skipped_summary = {"skipped": True}
            prev_result = prev.get("result")
            if isinstance(prev_result, dict):
                if mode == "search":
                    skipped_summary["hits"] = len(prev_result.get("results") or [])
                else:
                    skipped_summary["emails"] = len(prev_result.get("emails") or [])
            return name, True, skipped_summary, None

    tmp_out = out_dir / f".{name}.tmp.json"
    if mode == "scrape":
        cmd = [sys.executable, str(PROBE_SCRIPT), task["url"],
               "--json", "--out", str(tmp_out)]
        if task.get("company"):
            cmd += ["--company", task["company"]]
        if task.get("country"):
            cmd += ["--country", task["country"]]
    else:
        cmd = [sys.executable, str(SEARCH_SCRIPT), "search", task["query"],
               "--limit", str(args.per_query), "--json"]
        if args.companies_only:
            cmd.append("--companies-only")
        if args.engine != "auto":
            cmd += ["--engine", args.engine]
    if args.insecure:
        cmd.append("--insecure")

    started = time.time()
    cmd_env = None
    if shard:
        cmd_env = dict(os.environ)
        cmd_env["WEBSEARCH_BAIDU_PROXY"] = ",".join(shard)
    if pacing is not None:
        pacing.wait(shard[0] if shard else None)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=args.timeout, env=cmd_env)
    except subprocess.TimeoutExpired:
        return name, False, {}, f"timeout after {args.timeout}s"
    except OSError as e:
        return name, False, {}, f"spawn failed: {e}"

    payload = None
    if mode == "scrape" and tmp_out.exists():
        try:
            payload = json.loads(tmp_out.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            payload = None
        finally:
            try:
                tmp_out.unlink()
            except OSError:
                pass
    if payload is None:
        payload = parse_json_loose(proc.stdout)

    # 成功判定按模式区分（v3.3.7）：
    # - search：外层搜索执行器无命中时同样打印合法 JSON 并 exit 2；只看
    #   "payload 能否解析" 会把空结果算成成功，外层永远发现不了检索失败。
    # - scrape：巡检执行器拿不到邮箱时 exit 2，但报告仍有效，不算失败。
    error = None
    if payload is None:
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        ok, error = False, f"exit={proc.returncode}; no JSON parsed; stderr={tail}"
    elif mode == "search":
        results = payload.get("results") if isinstance(payload, dict) else None
        if results is None:
            ok, error = False, "unexpected search payload (missing results)"
        elif not results:
            ok, error = False, f"no hits (exit={proc.returncode})"
        else:
            ok = True
    elif mode == "scrape" and not isinstance(payload, (dict, list)):
        ok, error = False, "unexpected payload type"
    else:
        ok = True

    record = {
        "ok": ok,
        "task": task,
        "result": payload,
        "error": error,
        "elapsed_sec": round(time.time() - started, 2),
        "returncode": proc.returncode,
    }
    dest.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    if isinstance(payload, dict) and mode == "search":
        summary = {"hits": len(payload.get("results") or []),
                   "errors": len(payload.get("errors") or [])}
    elif isinstance(payload, dict):
        summary = {"emails": len(payload.get("emails") or []),
                   "pages": len(payload.get("pages_fetched") or []),
                   "site_text_chars": len(payload.get("site_text") or ""),
                   "valid_targets": payload.get("valid_target_count", 0),
                   "fallback": bool(payload.get("needs_fallback_search"))}
    elif isinstance(payload, list):
        summary = {"items": len(payload)}
    else:
        summary = {}
    return name, ok, summary, error


def cmd_contacts(args) -> int:
    """把 probe/*.json 的 emails 转成 lead_db.py add-contact 可用的标准行。

    v3.3.7：外层巡检执行器返回的 emails 条目字段是 type / function /
    relevance，且没有 company / email_source / confidence。旧文档要求
    「原样保留 email_type / ...」直接入库，实测会丢光元信息、company 全空
    被当成同一家公司（每公司最多 2 人 → 整表只剩 2 行）、email_source
    被判 guessed、confidence 降为 low。这里做一次显式映射，补齐这些字段，
    但按 SKILL.md 第 8 步**不因相关性拒收**。
    """
    probe_dir = Path(args.probe).expanduser()
    if not probe_dir.is_dir():
        log(f"[错误] probe 目录不存在: {probe_dir}")
        return 3
    files = sorted(p for p in probe_dir.glob("*.json")
                   if p.name != "index.json" and not p.name.startswith("."))
    rows, seen = [], set()
    for path in files:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(record, dict) or not record.get("ok"):
            continue
        result = record.get("result")
        if not isinstance(result, dict):
            continue
        task = record.get("task") or {}
        company = (task.get("company") or result.get("company") or "").strip()
        country = (task.get("country") or "").strip()
        if not company:
            host = urlparse(result.get("base_url") or task.get("url") or "").netloc
            company = re.sub(r"^www\.", "", host).split(".")[0] if host else ""
        phones = result.get("phones") or []
        # 执行器可能返回字符串或单元素，统一成列表；取首个为「主电话」
        if isinstance(phones, str):
            phones = [phones]
        elif isinstance(phones, dict):
            phones = [phones.get("value") or ""]
        phone = ""
        phone_type = ""
        for p in phones[:1]:
            if isinstance(p, dict):
                phone = (p.get("value") or p.get("number") or "").strip()
                phone_type = (p.get("phone_type") or "").strip().lower()
            else:
                phone = str(p or "").strip()
        for e in result.get("emails") or []:
            if not isinstance(e, dict):
                continue
            addr = (e.get("email") or "").strip().lower()
            if not addr or addr in seen:
                continue
            seen.add(addr)
            relevance = (e.get("relevance") or e.get("email_relevance") or "").strip().lower()
            etype = (e.get("type") or e.get("email_type") or "unknown").strip()
            function = (e.get("function") or e.get("email_function") or "").strip()
            # relevance 只决定来源与置信度，形态不明的地址绝不冒充「官网明示」
            if relevance == "relevant":
                src = "official_site"
                conf = "medium" if etype == "personal" else "high"
            elif relevance == "generic":
                src, conf = "official_site", "medium"
            else:
                src, conf = "guessed", "low"
            sources = e.get("sources") or []
            if not isinstance(sources, list):
                sources = [str(sources)]
            note = f"职能={function or 'unknown'}；形态={etype}；相关性={relevance or 'unknown'}"
            if sources:
                note += "；来源: " + " | ".join(str(s) for s in sources[:3])
            rows.append({
                "company": company,
                "name": (e.get("name") or "").strip(),
                "title": (e.get("title") or "").strip(),
                "email": addr,
                "email_source": src,
                "email_type": etype,
                "email_function": function,
                "email_relevance": relevance,
                "phone": phone,
                "phone_type": phone_type,
                "linkedin": "",
                "confidence": conf,
                "language": country,
                "notes": note,
            })
    out = Path(args.out).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[contacts] reports={len(files)} rows={len(rows)} "
          f"relevant={sum(1 for r in rows if r['email_relevance'] == 'relevant')} "
          f"out={out.resolve()}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="批量执行 SEARCH_TASK / SCRAPE_TASK，结果落盘，stdout 只回一行摘要")
    sub = ap.add_subparsers(dest="mode", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", required=True, help="输入文件（scrape: leads.csv / jsonl / txt；search: queries.txt）")
    common.add_argument("--out-dir", required=True, help="每份报告与 index.json 的落盘目录")
    common.add_argument("--limit", type=int, default=0, help="最多处理多少条任务，0=全部")
    common.add_argument("--workers", type=int, default=1, help="并发数，1-3（默认串行；搜索/官网会限流）")
    common.add_argument("--delay", type=float, default=0.8, help="任务之间的间隔秒数")
    common.add_argument("--timeout", type=int, default=120, help="单任务超时秒数")
    common.add_argument("--no-skip-existing", action="store_true", help="不跳过已落盘的结果（默认跳过，支持断点续跑）")
    common.add_argument("--insecure", action="store_true", help="跳过 TLS 校验（内网自签证书）")
    common.add_argument("--no-exit-shard", action="store_true",
                        help="search 模式关闭出口分片（默认按 WEBSEARCH_BAIDU_PROXY 任务级轮转出口，均衡各出口压力）")
    common.add_argument("--exit-delay", type=float, default=10.0,
                        help="同一代理出口的相邻任务最小间隔秒数（出口级限速，0=不限）")
    common.add_argument("--max-runtime", type=int, default=540,
                        help="单次命令运行预算秒数（0=不限）：到点停下并在 index.json 记 remaining，重发同一命令断点续跑。默认 540s，为技能命令 600s 超时预留单任务余量")

    p = sub.add_parser("scrape", parents=[common], help="批量巡检官网（第7+8步合并，一次拿 site_text + emails）")
    p.add_argument("--status", default="", help="只处理指定 status，逗号分隔，如 qualified,new；默认不过滤")

    p = sub.add_parser("search", parents=[common], help="批量搜索（第3/4/5-6步）")
    p.add_argument("--region", default="", help="目标国家码，仅写入 index.json 备查")
    p.add_argument("--per-query", type=int, default=8, help="每条 query 的结果条数")
    p.add_argument("--companies-only", action="store_true", help="过滤社媒/黄页/电商噪音域名")
    p.add_argument("--engine", default="auto", help="搜索引擎，默认 auto")

    p = sub.add_parser("contacts", help="第8步：把 probe 报告映射成 contacts 标准行")
    p.add_argument("--probe", required=True, help="probe 目录（含各站 *.json 报告）")
    p.add_argument("--out", required=True, help="输出 entries JSON 路径")

    args = ap.parse_args()
    if args.mode == "contacts":
        return cmd_contacts(args)
    args.skip_existing = not args.no_skip_existing
    if not hasattr(args, "status"):
        args.status = ""
    if not hasattr(args, "region"):
        args.region = ""
    if not hasattr(args, "per_query"):
        args.per_query = 8
    if not hasattr(args, "companies_only"):
        args.companies_only = False
    if not hasattr(args, "engine"):
        args.engine = "auto"

    input_path = Path(args.input).expanduser()
    out_dir = Path(args.out_dir).expanduser()
    if not input_path.exists():
        log(f"[错误] 输入文件不存在: {input_path}")
        return 3
    out_dir.mkdir(parents=True, exist_ok=True)

    is_scrape = args.mode == "scrape"
    script = PROBE_SCRIPT if is_scrape else SEARCH_SCRIPT
    env_name = "B2B_WEB_SCRAPE" if is_scrape else "B2B_WEB_SEARCH"
    label = "官网巡检" if is_scrape else "搜索"
    if script is None:
        log(f"[错误] 未注入{label}执行器：外层智能体需设置 {env_name}=<执行脚本完整路径>。\n"
            f"        本技能不捆绑、不假设任何检索技能；也可改用宿主 WebSearch/WebFetch\n"
            f"        完成本批检索并把结果写入 --out-dir。")
        return 3
    if not script.exists():
        log(f"[错误] {env_name} 指向的脚本不存在: {script}")
        return 3

    status_filter = {s.strip().lower() for s in args.status.split(",") if s.strip()}
    tasks = (load_scrape_tasks(input_path, status_filter)
             if args.mode == "scrape" else load_search_tasks(input_path))
    if args.limit > 0:
        tasks = tasks[:args.limit]
    if not tasks:
        log("[错误] 没有可执行的任务（检查输入文件与 --status 过滤）")
        return 3

    workers = max(1, min(3, args.workers))

    # 出口分片（仅 search 模式）：按任务序号轮转代理出口列表，本任务出口排首位。
    # 任务序号在断点续跑间稳定（按输入顺序），同一任务每次都落到同一出口。
    proxies = _baidu_proxy_list()
    shard_plan = None
    pacing = None
    if args.mode == "search" and not args.no_exit_shard and proxies:
        n = len(proxies)
        # 任务 1 落首个出口（与 web_search.py cursor 归零行为对齐），此后逐任务轮转
        shard_plan = {i: proxies[(i - 1) % n:] + proxies[:(i - 1) % n]
                      for i in range(1, len(tasks) + 1)}
        if args.exit_delay > 0:
            pacing = ExitPacer(args.exit_delay)
        log(f"[批量] 出口分片: {n} 个出口, 出口限速 {args.exit_delay}s")
        _tlog(_TUNNEL_TOPIC,
              f"批量分片: tasks={len(tasks)} exits={n} exit_delay={args.exit_delay}s "
              f"exits={[_proxy_label(p) for p in proxies]}")

    deadline = (time.time() + args.max_runtime) if args.max_runtime > 0 else None

    def _budget_left() -> bool:
        # results 非空才判预算：保证至少执行一个任务；预留 args.timeout 余量，
        # 使整批运行时间严格 < deadline（默认 540s < 技能命令 600s 超时）
        if deadline is None or not results:
            return True
        if time.time() + args.timeout > deadline:
            return False
        return True

    log(f"[批量] mode={args.mode} tasks={len(tasks)} workers={workers} "
        f"max_runtime={args.max_runtime}s -> {out_dir.resolve()}")

    results = []
    started = time.time()
    remaining = 0
    if workers == 1:
        for i, task in enumerate(tasks, 1):
            if not _budget_left():
                remaining = len(tasks) - i + 1
                log(f"[批量] 达到运行预算，剩余 {remaining} 条未执行；重发同一命令续跑（已 ok 的自动跳过）")
                break
            name, ok, summary, error = run_one(args.mode, task, out_dir, args, i,
                                               shard=shard_plan.get(i) if shard_plan else None,
                                               pacing=pacing)
            results.append({"file": f"{name}.json", "ok": ok, "task": task,
                            "summary": summary, "error": error})
            log(f"  [{i}/{len(tasks)}] {'OK ' if ok else 'FAIL'} {name}"
                + (f" {summary}" if summary else ""))
            if args.delay and i < len(tasks):
                time.sleep(args.delay)
    else:
        queue = deque(enumerate(tasks, 1))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            inflight = {}
            while True:
                while (queue and len(inflight) < workers and _budget_left()):
                    i, t = queue.popleft()
                    fut = pool.submit(run_one, args.mode, t, out_dir, args, i,
                                      shard=shard_plan.get(i) if shard_plan else None,
                                      pacing=pacing)
                    inflight[fut] = (i, t)
                if not inflight:
                    break
                done, _ = wait(set(inflight), return_when=FIRST_COMPLETED)
                for fut in done:
                    i, task = inflight.pop(fut)
                    try:
                        name, ok, summary, error = fut.result()
                    except Exception as e:  # noqa: BLE001 - 单任务失败不拖垮整批
                        name, ok, summary, error = f"{i:03d}-error", False, {}, str(e)
                    results.append({"file": f"{name}.json", "ok": ok, "task": task,
                                    "summary": summary, "error": error})
                    log(f"  [{i}/{len(tasks)}] {'OK ' if ok else 'FAIL'} {name}")
                    if args.delay:
                        time.sleep(args.delay / workers)
            remaining = len(queue)
            if remaining:
                log(f"[批量] 达到运行预算，剩余 {remaining} 条未执行；重发同一命令续跑（已 ok 的自动跳过）")

    results.sort(key=lambda r: r["file"])
    ok_n = sum(1 for r in results if r["ok"])
    skipped_n = sum(1 for r in results if r.get("summary", {}).get("skipped"))
    index = {
        "mode": args.mode,
        "region": args.region,
        "total": len(tasks),
        "processed": len(results),
        "remaining": remaining,
        "ok": ok_n,
        "failed": len(results) - ok_n,
        "skipped": skipped_n,
        "elapsed_sec": round(time.time() - started, 1),
        "input": str(input_path.resolve()),
        "out_dir": str(out_dir.resolve()),
        "results": results,
    }
    if args.mode == "search":
        index["hits"] = sum(r["summary"].get("hits", 0) for r in results)
        extra = f" hits={index['hits']}"
    else:
        index["emails"] = sum(r["summary"].get("emails", 0) for r in results)
        index["fallback"] = sum(1 for r in results if r["summary"].get("fallback"))
        extra = f" emails={index['emails']} fallback={index['fallback']}"

    index_path = out_dir / "index.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

    _tlog(_TUNNEL_TOPIC,
          f"批量完成: mode={args.mode} total={len(tasks)} ok={ok_n} "
          f"failed={len(results) - ok_n} skipped={skipped_n} remaining={remaining} "
          f"elapsed={index['elapsed_sec']}s",
          level="INFO" if ok_n else "ERROR")

    # stdout 唯一一行：外层智能体只需把这一行贴回，不要把几十份 JSON 灌进上下文。
    # hits/emails/fallback 让「整批成功但零命中」在摘要里一眼可见（v3.3.7）；
    # remaining>0 表示运行预算截断，重发同一命令即可断点续跑。
    print(f"[batch] mode={args.mode} total={len(tasks)} ok={ok_n} "
          f"failed={len(results) - ok_n} skipped={skipped_n}{extra} "
          f"remaining={remaining} elapsed={index['elapsed_sec']}s "
          f"index={index_path.resolve()}")
    return 0 if ok_n else 2


if __name__ == "__main__":
    sys.exit(main())
