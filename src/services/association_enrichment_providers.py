"""批量协会 CLI 使用的项目基础设施适配器。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Callable
from urllib.parse import urldefrag, urlparse, urlunparse

import httpx

from src.llm.gateway import llm_gateway
from src.services.association_billing_stage import (
    BASIC_INFO_EXTRACT,
    LEADERSHIP_EXTRACT,
    WECHAT_LEADER_NAME,
    billing_chat_kwargs,
)
from src.services.association_profile_extractor import (
    MOBILE_FIELDS,
    PROFILE_FIELDS,
    _parse_json_object,
    extract_association_profile,
    normalize_contact_phone,
)
from src.services.official_site_browser_collector import (
    _secretary_binding_count,
    collect_official_pages_with_playwright,
)
from src.services.llm_usage_meter import record_usage
from src.services.association_batch_enrichment import WechatRpaError
from src.services.association_evidence_log import evidence_log


_WECHAT_SESSION_FATAL_CODES = {
    "SESSION_CLEANUP_FAILED",
    "PLUGIN_IDENTITY_INVALID",
    "PLUGIN_ACTIVATION_FAILED",
    "PLUGIN_CLOSE_REJECTED",
    "PLUGIN_CLOSE_TIMEOUT",
    "MAIN_WINDOW_MISSING",
    "MAIN_WINDOW_UNTRUSTED",
    "MAIN_ACTIVATION_FAILED",
    "MAIN_FOREGROUND_NOT_RESTORED",
    "FOREGROUND_LOST",
    "SOUYISOU_WINDOW_UNTRUSTED",
    "WECHAT_RPA_TIMEOUT",
    "WECHAT_WORK_TIMEOUT",
}
_WECHAT_INPUT_FAILURE_CODES = {
    "SEARCH_INPUT_FOCUS_FAILED",
    "SEARCH_INPUT_LOCATOR_FAILED",
    "SEARCH_INPUT_CLICK_STRUCTURE_INVALID",
    "SEARCH_INPUT_READBACK_MISMATCH",
    "SEARCH_INPUT_FINAL_STRUCTURE_INVALID",
    "INPUT_FOCUS_LOST",
}
_WECHAT_RPA_TIMEOUT_SECONDS = 600
# 第 1 步单次联网搜索返回的结果条数上限（服务端允许 1-10，默认 8）
_WEB_SEARCH_MAX_RESULTS = 8
# 交给 LLM 的编号列表长度上限（字符）
_WEB_SEARCH_LISTING_LIMIT = 8000
# 每条搜索结果摘要截断长度（字符）
_WEB_SEARCH_SNIPPET_LIMIT = 500


def _load_stop_flag():
    """客户端 CLI 的协作式停止标志模块（runtime.stop_flag）。

    仓库内其他入口（enrichment-ui / enrichment-cli / 服务端）没有该模块，
    返回 None 时 _communicate_with_timeout 走原 wait_for 路径，行为零变化。
    """
    try:
        from runtime import stop_flag
    except Exception:
        return None
    return stop_flag


def _website_root_url(url: str) -> str:
    """官网地址归一到站点根 scheme://netloc/（保留链接里的 scheme 与端口）。"""
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/"


# 结果标题/摘要里出现的链接（主机部分；端口可选）
_URL_IN_TEXT = re.compile(r"https?://[A-Za-z0-9.-]+(?::\d+)?")


def _verified_website_root(website: str, results: list[dict]) -> str | None:
    """LLM 给的官网主机与可核对的链接一致时，返回该链接的站点根；对不上返回 None。

    可核对的链接 = 结果链接，以及结果标题/摘要里出现的链接（主站不在结果链接里、
    只在第三方页面摘要里被提到的情况，真机：船舶行业协会）。只核对主机（含端口）：
    真实搜索结果的链接常带「#1」片段或深层路径，LLM 照抄时只写站点根、去掉片段
    甚至改写协议（真机 16 家里 2 家因此被误判成编造而丢了官网）。协议取被核对
    链接的——它才是真实抓取到的地址。
    """
    candidate = website.strip().rstrip(" \t\r\n\u3000。，、；：！？.,;:!?")
    if "://" not in candidate:
        candidate = f"//{candidate}"
    try:
        host = urlparse(candidate).netloc.lower()
    except ValueError:
        return None
    if not host:
        return None
    for item in results:
        urls = [urldefrag(str(item.get("url") or "").strip())[0]]
        # 摘要里的链接常被转成全角冒号，按原文核对前先还原
        text = f"{item.get('title') or ''} {item.get('content') or ''}".replace(
            "：", ":"
        )
        urls.extend(match.group(0).rstrip(".") for match in _URL_IN_TEXT.finditer(text))
        for url in urls:
            try:
                if urlparse(url).netloc.lower() == host:
                    return _website_root_url(url)
            except ValueError:
                continue
    return None


def _proxy_web_search_error_types() -> tuple:
    """客户端 CLI 注入的 web_search 可调用抛出的稳定异常类型。

    ProxyLLMGateway（runtime.proxy_gateway）定义了 WebSearchError；仓库内
    其他入口（enrichment-ui / enrichment-cli / 服务端）没有 runtime 包，
    返回空元组，_web_search 只按通用异常类型兜底。
    """
    try:
        from runtime.proxy_gateway import WebSearchError
    except Exception:
        return ()
    return (WebSearchError,)


async def _kill_and_reap_process(
    process: asyncio.subprocess.Process,
    communicate_task: "asyncio.Task[tuple[bytes, bytes]]",
) -> None:
    """kill 子进程并收割 communicate 任务（避免悬挂任务告警）。"""
    try:
        process.kill()
    except ProcessLookupError:
        pass
    try:
        await process.wait()
    except Exception:
        pass
    if not communicate_task.done():
        communicate_task.cancel()
        try:
            await communicate_task
        except BaseException:
            pass


class ProjectAssociationProviders:
    """复用 llm_gateway、联网搜索、可见 Playwright 与微信 PowerShell。"""

    def __init__(
        self,
        *,
        repository_root: str | Path,
        audit_callback: Callable[..., None] | None = None,
        gateway=None,
        web_search: Callable[..., object] | None = None,
    ):
        self._root = Path(repository_root)
        self._audit_callback = audit_callback
        # gateway=None 时走模块级 llm_gateway（延迟解析，便于测试 monkeypatch）；
        # 客户端 CLI 传 ProxyLLMGateway 走服务端代理计费。
        self._gateway_override = gateway
        # 联网搜索可调用（签名同 ProxyLLMGateway.web_search）。未注入时运行期
        # 从 gateway 解析；服务端内部模式（真 LLMGateway）没有该方法 → 不联网。
        self._web_search_override = web_search
        # Provider 在 CLI 单批次/UI 单次运行内创建一次，微信调用由 enricher 串行执行。
        self._wechat_query_index = 0

    @property
    def _gateway(self):
        """延迟解析：传了 gateway 用传的，否则取模块级 llm_gateway（兼容测试 monkeypatch）。"""
        return self._gateway_override if self._gateway_override is not None else llm_gateway

    @property
    def _web_search_callable(self):
        """延迟解析联网搜索可调用；不可用时返回 None（调用方走不联网直出）。"""
        if self._web_search_override is not None:
            return self._web_search_override
        return getattr(self._gateway, "web_search", None)

    def _audit(self, **event) -> None:
        if self._audit_callback is None:
            return
        try:
            self._audit_callback(**event)
        except Exception:
            # 审计展示故障不能改变资料采集结果。
            pass

    @staticmethod
    def _validated_wechat_artifact_path(artifact_ref: str) -> Path:
        artifact_root = (
            Path(os.environ["LOCALAPPDATA"])
            / "AidWorkAgent"
            / "wechat-souyisou-rpa"
            / "artifacts"
        ).resolve()
        candidate = Path(artifact_ref).resolve()
        if (
            candidate.parent != artifact_root
            or not re.fullmatch(r"[a-f0-9]{32}\.dpapi", candidate.name)
            or not candidate.is_file()
        ):
            raise ValueError("WECHAT_ARTIFACT_REF_INVALID")
        return candidate

    async def _strict_json_chat(
        self, messages: list[dict], *, max_tokens: int, stage: str
    ) -> dict:
        """Retry once when a provider returns non-JSON or a non-object.

        stage 是这段模型调用的计费名称（src/services/association_billing_stage），
        经 billing_chat_kwargs 只传给认识 purpose 的客户端网关。
        """
        retry_messages = list(messages)
        for attempt in range(2):
            response = await self._gateway.chat(
                messages=retry_messages,
                temperature=0,
                max_tokens=max_tokens,
                enable_thinking=False,  # 严格JSON抽取小任务关思考（提速+防思考烧穿max_tokens）
                **billing_chat_kwargs(self._gateway, stage),
            )
            try:
                content = response["content"]
                if not isinstance(content, str):
                    raise TypeError("LLM_CONTENT_NOT_STRING")
                parsed = _parse_json_object(content)
                if not isinstance(parsed, dict):
                    raise TypeError("LLM_JSON_NOT_OBJECT")
                return parsed
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                if attempt:
                    raise ValueError("LLM_STRICT_JSON_INVALID") from exc
                retry_messages = messages + [
                    {
                        "role": "user",
                        "content": (
                            "上一次输出不是符合要求的严格 JSON 对象。"
                            "请重新输出且只输出 JSON 对象，不要 Markdown 或解释。"
                        ),
                    }
                ]
        raise RuntimeError("LLM_JSON_RETRY_EXHAUSTED")

    @staticmethod
    def _validate_fallback_evidence(
        parsed: dict,
        candidates: list[dict],
        rejected: list[str] | None = None,
    ) -> dict[str, str | None]:
        """网络回退路径的结构安全校验。

        只校验 schema、字段类型、手机号业务隔离和 value 非空；不再校验
        evidence_quote 是否在 source_text 中或 value 是否在 quote 中。模型解析出的
        字段一律接受，evidence_quote/source_url 仅作审计记录。
        """
        if set(parsed) - set(PROFILE_FIELDS):
            raise ValueError("WEB_FALLBACK_SCHEMA_INVALID")
        rejected = rejected if rejected is not None else []
        result: dict[str, str | None] = {}
        for name in PROFILE_FIELDS:
            evidence = parsed.get(name)
            if not isinstance(evidence, dict) or set(evidence) != {
                "value", "evidence_quote", "source_url",
            }:
                result[name] = None
                rejected.append(f"{name}:WEB_FALLBACK_FIELD_SCHEMA_INVALID")
                continue
            value = evidence["value"]
            quote = evidence["evidence_quote"]
            source_url = evidence["source_url"]
            if value is None:
                if quote is not None or source_url is not None:
                    rejected.append(f"{name}:WEB_FALLBACK_NULL_EVIDENCE_INVALID")
                result[name] = None
                continue
            if name in MOBILE_FIELDS:
                result[name] = None
                rejected.append(f"{name}:WEB_FALLBACK_MOBILE_FORBIDDEN")
                continue
            if not isinstance(value, str) or not value.strip():
                result[name] = None
                rejected.append(f"{name}:WEB_FALLBACK_EVIDENCE_INVALID")
                continue
            result[name] = value.strip()
        return result

    @staticmethod
    async def _communicate_with_timeout(
        process: asyncio.subprocess.Process,
        *,
        timeout_seconds: float,
        error_code: str,
    ) -> tuple[bytes, bytes]:
        stop_flag = _load_stop_flag()
        if stop_flag is None or not stop_flag.configured():
            try:
                return await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout_seconds,
                )
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    # The child may exit between wait_for timing out and kill().
                    # It still exceeded the caller's deadline, so preserve the
                    # stable timeout contract while reaping it below.
                    pass
                await process.wait()
                raise RuntimeError(error_code) from None
        # 客户端协作式停止：轮询等待（进程退出 / 停止文件 / 超时）。
        # 命中停止文件则 kill 子进程并抛 UserStoppedError（穿透业务层
        # except Exception，由 enrich_many 收尾保存部分结果）。
        communicate_task = asyncio.ensure_future(process.communicate())
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_seconds
        try:
            while True:
                if stop_flag.is_set():
                    await _kill_and_reap_process(process, communicate_task)
                    raise stop_flag.UserStoppedError("USER_STOPPED")
                if communicate_task.done():
                    return communicate_task.result()
                if loop.time() >= deadline:
                    await _kill_and_reap_process(process, communicate_task)
                    raise RuntimeError(error_code) from None
                await asyncio.sleep(1.0)
        finally:
            if not communicate_task.done():
                communicate_task.cancel()

    async def collect_official_profile(
        self, entry_url: str, headless: bool, *, association_name: str = ""
    ) -> dict[str, str | None]:
        domain = urlparse(entry_url).hostname
        if not domain:
            raise ValueError("OFFICIAL_SITE_URL_INVALID")
        # 官网旧域名整站 302 到新域名时，采集器会采纳新域名继续采集（回调带
        # 采纳后的入口与域名）。页面 URL 落在新域名上，extract_association_
        # profile 逐页校验 verified_domain，传旧域名会判 UNVERIFIED_INPUT、
        # 全部字段拿不到——后续提取与审计一律用采纳后的域名。
        adopted = {"domain": domain}

        def on_entry_adopted(_adopted_url: str, adopted_domain: str) -> None:
            adopted["domain"] = adopted_domain

        # 第 2 轮定向搜索适配器：限定当前可信域名（入口被采纳到新域名后，
        # adopted["domain"] 已更新，闭包在调用时读取）。
        async def targeted_search(query: str) -> list[dict] | None:
            return await self._web_search(
                query,
                association_name=association_name,
                include_domains=[adopted["domain"]],
                max_results=5,
                stage="官网采集",
            )

        # 目标导向采集：LLM 从首页导航选页（最多 4 个），仍无领导页时定向
        # 搜索一次再选（最多 3 个；站内名单类导航没被选到时保底再加 1 个）；
        # gateway 为 None 时采集器走确定性兜底。
        pages = await collect_official_pages_with_playwright(
            entry_url,
            domain,
            headless=headless,
            max_pages=8,
            navigation_timeout_ms=10_000,
            audit_callback=self._audit,
            association_name=association_name,
            entry_adopted_callback=on_entry_adopted,
            gateway=self._gateway,
            web_search=targeted_search,
        )
        trusted_domain = adopted["domain"]
        # 主提取抛异常（如 PROFILE_SCHEMA_INVALID）不应拖垮整步——页面已采到，
        # 领导页兜底提取仍可产出秘书长。真机教训：家具协会曾因 schema 异常
        # 整个 Step2 报错，损失全部官网字段。
        try:
            result = await extract_association_profile(
                pages, trusted_domain, gateway=self._gateway
            )
            if result.status != "success" and result.reason_code in {
                "STRICT_JSON_INVALID", "PROFILE_SCHEMA_INVALID", "INVALID_EVIDENCE",
            }:
                result = await extract_association_profile(
                    pages, trusted_domain, gateway=self._gateway
                )
        except Exception:
            result = None
        values = {name: None for name in PROFILE_FIELDS}
        if (
            result is not None
            and result.status == "success"
            and result.profile is not None
        ):
            values.update({
                name: getattr(result.profile, name)
                for name in PROFILE_FIELDS
            })
        if not (
            values.get("secretary_general_name")
            and values.get("member_director_name")
            and values.get("office_director_name")
        ):
            # 标题命中领导词的页面优先（「第六届理事会名单」这类真领导页
            # 排在仅正文提及的页面之前），内容命中作为准入；标题分不出先后时
            # （真机：焊接协会全站标题是同一句站点口号）按「秘书长-姓名绑定」数排，
            # 名单页排到首页新闻和图片页前面，否则会被截断挤出专项提取
            leadership_title_terms = (
                "秘书长", "领导", "理事会", "会长", "理事长", "负责人",
                "组织机构", "机构", "秘书处", "会员部", "会员服务", "办公室",
            )
            leadership_content_terms = leadership_title_terms + ("综合办", "驻会")

            def _leadership_rank(page):
                title_hit = any(
                    term in page.title for term in leadership_title_terms
                )
                return (
                    0 if title_hit else 1,
                    -_secretary_binding_count(page.content),
                    -page.content.count("秘书长"),
                )

            leadership_pages = sorted(
                (
                    page
                    for page in pages
                    if any(
                        term in f"{page.title}\n{page.content}"
                        for term in leadership_content_terms
                    )
                ),
                key=_leadership_rank,
            )
            try:
                focused = await self._extract_leadership(
                    leadership_pages[:3], trusted_domain
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                self._audit(
                    association=trusted_domain,
                    stage="官网领导独立提取",
                    kind="official_leadership_failed",
                    summary=(str(exc) if re.fullmatch(r"[A-Z][A-Z0-9_]+", str(exc)) else type(exc).__name__),
                )
                focused = {}
            for name, value in focused.items():
                if value and not values.get(name):
                    values[name] = value
        # 秘书长是官网必须优先拿到的字段（第 1 步联网搜索给的姓名可能过期/错误，靠官网纠正）。
        # 目标导向采集（LLM 选页 + 必要时定向搜索一次）没拿到秘书长时，
        # 用 LLM 逐层导航搜索领导页作为最后手段，找到后再跑一次领导提取。
        # 仅补秘书长缺失，不重复跑已命中的字段。
        if not values.get("secretary_general_name"):
            try:
                from src.services.official_site_leadership_search import (
                    search_leadership_pages_with_playwright,
                )

                # 注意：这里保持传原始 entry_url / domain——搜索函数自己会
                # 打开入口并按同一规则采纳新域名，不需要外部代劳。
                found_pages = await search_leadership_pages_with_playwright(
                    entry_url,
                    domain,
                    self._gateway,
                    association_name=association_name,
                    audit_callback=self._audit,
                )
            except Exception as exc:
                self._audit(
                    association=trusted_domain,
                    stage="领导页搜索",
                    kind="leadership_search_failed",
                    summary=type(exc).__name__,
                )
                found_pages = []
            if found_pages:
                try:
                    # 搜索侧已按强标记密度排序并截断到 MAX_FOUND_PAGES，
                    # 这里全量交给提取器——真机教训（人口学会）：取前 3 会把
                    # 「秘书长在第 3 页」的翻页尾部页挤掉。
                    focused_search = await self._extract_leadership(
                        found_pages, trusted_domain
                    )
                except (
                    KeyError, TypeError, ValueError, json.JSONDecodeError
                ) as exc:
                    self._audit(
                        association=trusted_domain,
                        stage="官网领导独立提取",
                        kind="official_leadership_failed",
                        summary=(str(exc) if re.fullmatch(r"[A-Z][A-Z0-9_]+", str(exc)) else type(exc).__name__),
                    )
                    focused_search = {}
                for name, value in focused_search.items():
                    if value and not values.get(name):
                        values[name] = value
        if (
            result is None or result.status != "success"
        ) and not any(values.values()):
            raise ValueError(
                (result.reason_code if result is not None else None)
                or "OFFICIAL_EXTRACTION_FAILED"
            )
        # 官网未拿到秘书长：记审计事件供后续程序优化（客户端经遥测上报到
        # 服务端 client_usage_logs，stage=官网采集 + audit_kind=
        # official_secretary_miss，SQL 可按协会/官网域名聚合统计）
        if not values.get("secretary_general_name"):
            self._audit(
                association=association_name or trusted_domain,
                stage="官网采集",
                kind="official_secretary_miss",
                summary=f"官网未拿到秘书长：{trusted_domain}",
                detail={
                    "official_url": entry_url,
                    "association_name": association_name,
                },
            )
        return values

    async def _extract_leadership(
        self,
        pages,
        verified_domain: str,
    ) -> dict[str, str | None]:
        if not pages:
            return {
                "secretary_general_name": None,
                "member_director_name": None,
                "office_director_name": None,
            }
        parsed = await self._strict_json_chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "只从给定协会官网页面提取现任秘书长、会员服务相关部门负责人、"
                        "办公室或综合办负责人的姓名，只输出严格JSON。"
                        "判定规则："
                        "①只提取现任——换届/历任/名誉/顾问名单里的人不取，同一人多届"
                        "任职时取最新表述；「发展历程/大事记」类页面里**最新一次**"
                        "选举/换届记录（如「会议选举XX为会长、秘书长为XX」）就是现任"
                        "领导班子，照常提取，更早年份条目里的人才是前任不取；"
                        "名单页（理事会/组织机构/领导名单）与换届记录给出不同的人时，"
                        "取届次或时间更新的，无法比较时以名单页为准；"
                        "「历届理事会/历任领导」这类名单页展示的是届次最高（最新）的"
                        "一届，其中的秘书长就是现任；"
                        "②秘书长优先取正式「秘书长」；若无正式秘书长，「代秘书长」或"
                        "「主持秘书处工作的副秘书长」按秘书长提取；同时存在正式与"
                        "代秘书长时（如换届过渡期），正式秘书长填秘书长字段；"
                        "③兼职秘书长（如高校教授兼任）正常提取；"
                        "④一人兼任多职时按其实际职务填对应字段——如「胡艳 代秘书长"
                        "兼办公室主任」在有正式秘书长的情况下，胡艳填办公室负责人"
                        "字段而非秘书长字段；"
                        "⑤会员服务相关部门指会员部/会员服务部/会员组织部等，"
                        "办公室指办公室/综合办公室/综合办。"
                        "顶层键必须恰好为secretary_general_name、member_director_name、"
                        "office_director_name；"
                        "每个值必须恰好包含value、evidence_quote、source_url。"
                        "未找到时三个值均为null，不得输出其他字段。"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        [
                            {
                                "url": str(page.url),
                                "title": page.title,
                                "content": page.content,
                            }
                            for page in pages
                        ],
                        ensure_ascii=False,
                    ),
                },
            ],
            max_tokens=4000,
            stage=LEADERSHIP_EXTRACT,
        )
        if set(parsed) != {
            "secretary_general_name",
            "member_director_name",
            "office_director_name",
        }:
            raise ValueError("LEADERSHIP_SCHEMA_INVALID")
        result: dict[str, str | None] = {}
        for field_name in (
            "secretary_general_name",
            "member_director_name",
            "office_director_name",
        ):
            try:
                evidence = parsed[field_name]
                if not isinstance(evidence, dict) or set(evidence) != {
                    "value", "evidence_quote", "source_url",
                }:
                    raise ValueError("LEADERSHIP_FIELD_SCHEMA_INVALID")
                value = evidence["value"]
                if value is None:
                    result[field_name] = None
                    continue
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("LEADERSHIP_EVIDENCE_INVALID")
                result[field_name] = value.strip()
            except (KeyError, TypeError, ValueError):
                result[field_name] = None
        return result

    def _wechat_script_path(self, filename: str) -> Path:
        """wechat ps1 路径：打包下从 _MEIPASS/scripts/，dev 下从源码仓库解析。

        build.spec 把 scripts/*.ps1 打成扁平 _MEIPASS/scripts/（非源码的
        clients/wechat-souyisou-rpa/scripts/ 嵌套结构），故打包后不能照
        self._root 模式解析——照 runtime.powershell_runner.scripts_dir() 做
        frozen-aware 解析。dev 态与打包态同源，都指向
        clients/association-client-cli/scripts/（脚本单源主线，消除两份漂移）。
        """
        import sys
        if getattr(sys, "frozen", False):
            base = (
                Path(sys._MEIPASS)
                if hasattr(sys, "_MEIPASS")
                else Path(sys.executable).parent
            )
            return base / "scripts" / filename
        return (
            self._root
            / "clients"
            / "association-client-cli"
            / "scripts"
            / filename
        )

    async def _web_search(
        self,
        query: str,
        *,
        association_name: str,
        include_domains: list[str] | None = None,
        max_results: int | None = None,
        stage: str = "基础信息·联网搜索",
    ) -> list[dict] | None:
        """联网搜索一次；不可用时审计并返回 None（调用方走不联网直出）。

        NoCreditError / UnauthorizedError 原样抛出（与 _strict_json_chat 的
        计费异常口径一致，由批次熔断与余额守卫处理），这里只吞「搜索不可用」
        类异常（WebSearchError / 连接失败 / 超时）。审计事件的 stage 用
        ``stage``（默认基础信息；第 2 步官网定向搜索传「官网采集」）。
        """
        search = self._web_search_callable
        if search is None:
            return None
        evidence_log(association_name, "联网搜索·问句", query)
        try:
            data = await search(
                query,
                association=association_name,
                include_domains=include_domains,
                max_results=max_results,
            )
        except (
            ConnectionError,
            TimeoutError,
            OSError,
            httpx.HTTPError,
            *_proxy_web_search_error_types(),
        ) as exc:
            self._audit(
                association=association_name,
                stage=stage,
                kind="web_search_unavailable",
                summary=getattr(exc, "code", None) or type(exc).__name__,
            )
            return None
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            results = []
        results = [item for item in results if isinstance(item, dict)]
        self._audit(
            association=association_name,
            stage=stage,
            kind="web_search_collected",
            summary=f"结果 {len(results)} 条",
        )
        # 证据日志只记标题与链接（截断），供人工核对官网判定依据
        evidence_log(
            association_name,
            "联网搜索·结果",
            "\n".join(
                f"{index}. {str(item.get('title') or '')[:200]} "
                f"{str(item.get('url') or '')[:300]}"
                for index, item in enumerate(results, 1)
            ) or "<空>",
        )
        return results

    async def _extract_profile_from_search_results(
        self,
        association_name: str,
        results: list[dict],
    ) -> dict[str, str | None]:
        """LLM 从编号搜索结果列表抽取基础字段；官网做防幻觉校验并归一到站点根。

        official_website 的主机必须与某条可核对的链接一致（_verified_website_root），
        对不上任何一条就置 None 并审计 web_search_url_rejected——官网网址必须
        可核对，编造不可容忍。校验通过后取该链接的站点根 scheme://netloc/
        （第 2 步官网采集要从首页进入）。
        """
        search_fields = [
            name for name in PROFILE_FIELDS if name not in MOBILE_FIELDS
        ]
        listing_lines = []
        for index, item in enumerate(results, 1):
            site = str(item.get("source") or "").strip()
            title = str(item.get("title") or "").strip()
            url = urldefrag(str(item.get("url") or "").strip())[0]
            snippet = str(
                item.get("content") or ""
            ).strip()[:_WEB_SEARCH_SNIPPET_LIMIT]
            listing_lines.append(f"{index}|{site}|{title}|{url}|{snippet}")
        listing = "\n".join(listing_lines)[:_WEB_SEARCH_LISTING_LIMIT]
        system_prompt = (
            "你是协会信息提取器。下面是联网搜索结果的编号列表（序号|站点名|标题|链接|摘要），"
            "请只依据这些结果提取字段，结果未提及的值返回 null，不要编造或补全。"
            f"只输出严格 JSON 对象，键恰好为：{','.join(search_fields)}。"
            "每个值是字符串或 null。"
            "official_website 取自某条结果的链接：照抄该链接，或只写它的站点根（协议+域名），"
            "选该协会自己的官方网站：站点名是判断是否为协会自有官网的重要依据，"
            "标题含协会名称、域名是协会自有域名的优先；"
            "同一主域名下优先主站，会员系统、报名系统等子系统（如 member. 开头的子域名）不是官网；"
            "站点名为百科、政府网站、新闻媒体、公众号、目录/黄页、SEO 查询站的结果不是官网；"
            "确定不了就设为 null，严禁猜测结果里没有的域名。"
            "基础字段只从标题与摘要中抽取，未提及为 null。"
            "secretary_general_name、member_director_name、office_director_name 只取摘要"
            "明确写明的现任秘书长、会员服务相关部门负责人、办公室或综合办负责人姓名，"
            "注意区分现任与前任，摘要未明确给出则设为 null。"
            "不要返回手机号。"
        )
        parsed = await self._strict_json_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": listing},
            ],
            max_tokens=4000,
            stage=BASIC_INFO_EXTRACT,
        )
        values: dict[str, str | None] = {}
        for name in PROFILE_FIELDS:
            value = parsed.get(name)
            if isinstance(value, str) and value.strip():
                values[name] = value.strip()
            else:
                values[name] = None
        # 手机号恒为 None——人员手机号由微信搜一搜精确取证，不让模型猜测
        for locked in MOBILE_FIELDS:
            values[locked] = None
        # 防幻觉校验：LLM 给的官网主机必须与某条结果的链接一致，否则置 None
        # （编造的网址交第 2 步打开必然失败）
        website = values.get("official_website")
        if website is not None:
            root = _verified_website_root(website, results)
            if root is None:
                values["official_website"] = None
                self._audit(
                    association=association_name,
                    stage="基础信息·联网搜索",
                    kind="web_search_url_rejected",
                    summary=website,
                )
            else:
                # 归一到站点根：真实结果常是深层页面（官网首页才有导航可走
                # 第 2 步），保留被核对链接的 scheme 与端口，去掉 path/query/fragment。
                # 不做备选域名机制。
                values["official_website"] = root
        return values

    async def search_profile(self, association_name: str) -> dict[str, str | None]:
        """第1步：联网搜索协会官网与基础信息 → LLM 从搜索结果抽取结构化字段。

        官网只从搜索结果里选出（主机必须与结果链接或摘要里出现的链接一致，
        防幻觉校验），确定不了官网时换关键词再搜一次，每家协会最多 2 次搜索。
        搜索不可用（旧服务端、provider
        报错、无联网能力）时退回原不联网直出（保底，无浏览器/服务端环境
        仍可运行，不至于整步空）。对外接口（dict[str, str|None]）不变。
        """
        # 手机号恒不由本步返回——人员手机号由微信搜一搜精确取证，避免幻觉。
        # 联系角色姓名：有搜索结果时返回（联网核实，可靠）；直出兜底时不返回
        # （不联网，姓名易过期/幻觉，交给官网或微信精确获取）。
        leader_name_locked = (
            "secretary_general_name",
            "member_director_name",
            "office_director_name",
        )

        # 1) 联网搜索「{协会名} 官网」
        results = await self._web_search(
            f"{association_name} 官网",
            association_name=association_name,
            max_results=_WEB_SEARCH_MAX_RESULTS,
        )
        if not results:
            # 2b) 搜索不可用（None）或无结果（[]）：走原不联网直出分支（保底）。
            #     不联网，姓名易过期/幻觉，故只抽基础信息，联系人姓名交给
            #     官网/微信取证。
            search_fields = [
                name for name in PROFILE_FIELDS if name not in MOBILE_FIELDS
            ]
            self._audit(
                association=association_name,
                stage="基础信息·联网搜索",
                kind="web_search_fallback",
                summary=(
                    "web_search_unavailable" if results is None
                    else "web_search_empty"
                ),
            )
            system_prompt = (
                "你是一个协会信息提取器。只输出JSON，不要其他文字。"
                f"键必须恰好为：{','.join(search_fields)}。"
                "每个值是字符串或null。找不到的值为null。"
                "official_website 是最重要的字段，必须返回该协会真实的、可访问的官方网站完整网址（含 https://）。"
                "绝对不能猜测或编造网址。如果不确定官网地址，official_website 必须设为 null。"
                "不要返回人员姓名或手机号。"
            )
            user_content = (
                f"给出{association_name}的以下信息："
                "地址、邮箱、官网网址、主管单位、单位等级、会员数量、"
                "分支机构数量、公众号名称。"
            )
            # 严格 JSON 解析（自带围栏去除 + 一次重试）
            parsed = await self._strict_json_chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                max_tokens=4000,
                stage=BASIC_INFO_EXTRACT,
            )
            values: dict[str, str | None] = {}
            for name in PROFILE_FIELDS:
                value = parsed.get(name)
                if isinstance(value, str) and value.strip():
                    values[name] = value.strip()
                else:
                    values[name] = None
            # 手机号恒为 None；直出不联网易幻觉，三个联系人姓名强制 null
            # （交给官网组织领导页或微信搜一搜精确获取）
            for locked in (*MOBILE_FIELDS, *leader_name_locked):
                values[locked] = None
            return values

        # 2a) 有搜索结果：一次严格 JSON 抽取（官网主机核对 + 基础字段 + 联系人姓名）
        values = await self._extract_profile_from_search_results(
            association_name, results
        )
        # 3) 官网仍为空且第一次有结果：换「官方网站」再搜一次，两次结果按
        #    url 去重合并后重新抽取；每家协会第 1 步最多 2 次搜索。
        if not values.get("official_website"):
            second_results = await self._web_search(
                f"{association_name} 官方网站",
                association_name=association_name,
                max_results=_WEB_SEARCH_MAX_RESULTS,
            )
            if second_results:
                seen_urls: set[str] = set()
                merged: list[dict] = []
                for item in [*results, *second_results]:
                    url = str(item.get("url") or "").strip()
                    if url in seen_urls:
                        continue
                    seen_urls.add(url)
                    merged.append(item)
                second_values = await self._extract_profile_from_search_results(
                    association_name, merged
                )
                # 非空字段只回填第一次为空的字段
                for name, second_value in second_values.items():
                    if second_value and not values.get(name):
                        values[name] = second_value
        return values

    async def wechat_mobile(
        self, association_name: str, person_name: str, role: str
    ) -> str | None:
        script = self._wechat_script_path("wechat-souyisou.ps1")
        import sys

        child_environment = os.environ.copy()
        child_environment["PATH"] = (
            str(Path(sys.executable).parent)
            + os.pathsep
            + child_environment.get("PATH", "")
        )
        self._audit(
            association=association_name,
            stage=f"微信搜一搜·{role}",
            kind="wechat_start",
            summary=f"开始检索 {person_name}",
            detail={"query_index": self._wechat_query_index + 1},
        )
        # ps1 collect 正常返回但 status != found（搜一搜焦点丢失/返回空/未匹配
        # 到手机号）时，重试一次——等于重发 Ctrl+F/下/回车 组合键重搜，兜住偶
        # 发焦点/加载问题。fatal 错误（超时、returncode!=0、非 dict 响应、会话
        # 未关闭）在 _run_wechat_collect_once 内直接 raise，不会走到重试。
        for mobile_attempt in range(2):
            evidence_log(
                association_name,
                f"微信搜手机·第{mobile_attempt + 1}次·查询词（{role}）",
                f"{association_name} {person_name} 联系人",
            )
            payload = await self._run_wechat_collect_once(
                script,
                child_environment,
                association_name,
                person_name,
                role,
            )
            status = payload.get("status")
            if status == "found":
                return await self._extract_wechat_mobile(
                    script,
                    str(payload.get("artifact_ref") or ""),
                    association_name,
                    person_name,
                    role=role,
                )
            # 只在「没读到搜一搜列表/没进详情」(inconclusive + checked=0)时重试一次。
            # 进过详情(checked>0)说明已尽力搜过，重搜结果一样；not_found 等也不重试。
            if status != "inconclusive" or payload.get("checked") or mobile_attempt > 0:
                return None
            # 重试时脚本自身重新激活微信主窗口并确认搜索框焦点，不再向未知前台发 Alt+Tab。
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_mobile_empty_retry",
                summary="搜一搜结果为空，重发组合键重试",
            )
        return None

    async def _run_wechat_collect_once(
        self,
        script: Path,
        child_environment: dict,
        association_name: str,
        person_name: str,
        role: str,
    ) -> dict:
        """运行一次 ps1 collect 子进程，返回通过校验的 payload。

        payload 此时 ok=True、session_closed=True，status 是已知枚举值。任何
        fatal 错误（超时、returncode!=0、非 dict 响应、会话未关闭）直接 raise，
        不在此重试——只有「正常返回但 status != found」才由调用方重试。
        """
        import sys
        # 打包 exe（PyInstaller frozen）下，ps1 collect 的 LLM judge 改用 cli exe
        # 的 llm-judge 子命令（内含 ProxyLLMGateway，走服务端代理计费），避免依赖
        # 客户机 python / 本地 key。dev 下不传，ps1 走 python + llm_judge.py。
        judge_args = (
            ["-CliExe", sys.executable] if getattr(sys, "frozen", False) else []
        )
        process = await asyncio.create_subprocess_exec(
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-Command",
            "collect",
            "-AssociationName",
            association_name,
            "-PersonName",
            person_name,
            "-Execute",
            "-UseProjectLlm",
            *judge_args,
            "-Limit",
            "3",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_environment,
        )
        self._wechat_query_index += 1
        try:
            stdout, stderr = await self._communicate_with_timeout(
                process,
                timeout_seconds=_WECHAT_RPA_TIMEOUT_SECONDS,
                error_code="WECHAT_RPA_TIMEOUT",
            )
        except Exception as exc:
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary=(
                    str(exc)
                    if re.fullmatch(r"[A-Z][A-Z0-9_]+", str(exc))
                    else type(exc).__name__
                ),
            )
            code = str(exc) if str(exc) in _WECHAT_SESSION_FATAL_CODES else "WECHAT_RPA_TIMEOUT"
            raise WechatRpaError(
                code, stage="timeout", session_fatal=True
            ) from exc
        stderr_diagnostic = {
            "stderr_bytes": len(stderr),
            "stderr_sha256": hashlib.sha256(stderr).hexdigest() if stderr else None,
        }
        payload = None
        try:
            payload = json.loads(
                stdout.decode("utf-8-sig").strip().splitlines()[-1]
            )
        except (IndexError, UnicodeDecodeError, json.JSONDecodeError):
            pass
        artifact_ref = (
            payload.get("artifact_ref") if isinstance(payload, dict) else None
        )
        if isinstance(artifact_ref, str):
            try:
                await self._audit_wechat_artifact(
                    artifact_ref,
                    association_name=association_name,
                    person_name=person_name,
                    role=role,
                )
            except Exception as exc:
                self._audit(
                    association=association_name,
                    stage=f"微信搜一搜·{role}",
                    kind="wechat_audit_failed",
                    summary=type(exc).__name__,
                )
        if process.returncode != 0:
            error_code = (
                str(payload.get("error_code"))
                if isinstance(payload, dict)
                and re.fullmatch(r"[A-Z][A-Z0-9_]+", str(payload.get("error_code")))
                else "WECHAT_RPA_FAILED"
            )
            failure_stage = (
                str(payload.get("stage"))
                if isinstance(payload, dict)
                and re.fullmatch(r"[a-z][a-z0-9_]+", str(payload.get("stage")))
                else "unknown"
            )
            recovered_mobile = None
            if (
                isinstance(payload, dict)
                and payload.get("result_status") == "found"
                and isinstance(artifact_ref, str)
            ):
                try:
                    recovered_mobile = await self._extract_wechat_mobile(
                        script, artifact_ref, association_name, person_name
                    )
                except Exception as exc:
                    self._audit(
                        association=association_name,
                        stage=f"微信搜一搜·{role}",
                        kind="wechat_recovery_failed",
                        summary=type(exc).__name__,
                    )
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary=error_code,
                detail={"rpa_stage": failure_stage, **stderr_diagnostic},
            )
            raise WechatRpaError(
                error_code,
                stage=failure_stage,
                session_fatal=(
                    failure_stage == "cleanup"
                    or error_code in _WECHAT_SESSION_FATAL_CODES
                    or (
                        error_code in _WECHAT_INPUT_FAILURE_CODES
                        and payload.get("session_closed") is not True
                    )
                ),
                recovered_mobile=recovered_mobile,
            )
        if not isinstance(payload, dict):
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary="WECHAT_RPA_RESPONSE_INVALID",
            )
            raise RuntimeError("WECHAT_RPA_RESPONSE_INVALID")
        reported_status = payload.get("status")
        if reported_status not in {
            "captured",
            "failed",
            "found",
            "inconclusive",
            "not_found",
        }:
            reported_status = "unknown"
        self._audit(
            association=association_name,
            stage=f"微信搜一搜·{role}",
            kind="wechat_returned",
            summary=(
                f"status={reported_status}; "
                f"session_closed={bool(payload.get('session_closed'))}"
            ),
        )
        if not payload.get("ok") or not payload.get("session_closed"):
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary="WECHAT_SESSION_NOT_CLOSED",
            )
            raise WechatRpaError(
                "WECHAT_SESSION_NOT_CLOSED",
                stage=str(payload.get("stage") or "cleanup"),
                session_fatal=True,
            )
        return payload

    async def wechat_search_leader_name(
        self, association_name: str, role: str
    ) -> str | None:
        """用微信搜一搜搜索协会联系人姓名。

        搜 "协会名 秘书长" 等角色词，复制列表文本，让 LLM 解析出姓名。
        搜索完关闭搜一搜窗口。不进详情、不找手机号。
        """
        script = self._wechat_script_path("wechat-souyisou.ps1")
        import sys

        child_environment = os.environ.copy()
        child_environment["PATH"] = (
            str(Path(sys.executable).parent)
            + os.pathsep
            + child_environment.get("PATH", "")
        )
        self._audit(
            association=association_name,
            stage=f"微信搜领导·{role}",
            kind="wechat_start",
            summary=f"搜索{role}姓名",
            detail={"query_index": self._wechat_query_index + 1},
        )
        list_text = ""
        for search_attempt in range(2):
            evidence_log(
                association_name,
                f"微信搜姓名·第{search_attempt + 1}次·查询词",
                f"{association_name} {role}",
            )
            process = await asyncio.create_subprocess_exec(
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-Command",
                "search",
                "-AssociationName",
                association_name,
                "-PersonName",
                role,
                "-Execute",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=child_environment,
            )
            self._wechat_query_index += 1
            try:
                stdout, stderr = await self._communicate_with_timeout(
                    process,
                    timeout_seconds=_WECHAT_RPA_TIMEOUT_SECONDS,
                    error_code="WECHAT_RPA_TIMEOUT",
                )
            except Exception as exc:
                code = str(exc) if str(exc) in _WECHAT_SESSION_FATAL_CODES else "WECHAT_RPA_TIMEOUT"
                raise WechatRpaError(
                    code, stage="timeout", session_fatal=True
                ) from exc
            payload = None
            try:
                payload = json.loads(
                    stdout.decode("utf-8-sig").strip().splitlines()[-1]
                )
            except (IndexError, UnicodeDecodeError, json.JSONDecodeError):
                pass
            artifact_ref = (
                payload.get("artifact_ref") if isinstance(payload, dict) else None
            )
            if isinstance(artifact_ref, str):
                try:
                    list_text = await self._read_wechat_search_list_text(artifact_ref)
                except Exception:
                    pass
            evidence_log(
                association_name,
                f"微信搜姓名·第{search_attempt + 1}次·列表文本（{role}）",
                list_text or "<空>",
            )
            if list_text.strip():
                break
            # 搜索列表为空（搜一搜结果没读到/没加载）：重试一次，等于重发
            # Ctrl+F/下/回车 组合键 + 重输 + 重搜。偶发焦点/加载问题靠它兜底。
            if search_attempt == 0:
                # 重试时脚本自身重新激活微信主窗口并确认搜索框焦点，不再向未知前台发 Alt+Tab。
                self._audit(
                    association=association_name,
                    stage=f"微信搜领导·{role}",
                    kind="list_text_empty_retry",
                    summary="搜索列表为空，重发组合键重试",
                )
        # RPA 失败不再被当成「未搜索到」：列表为空的既有重试跑完后，按最后一次
        # payload 判定。非 ok / 会话未关闭与 collect 路径（_run_wechat_collect_once）
        # 同口径抛 WechatRpaError，批量层才能中止整批并保存部分结果，而不是把
        # 每个角色都白跑一遍。只有 ok 且会话已关闭、列表仍为空才走 list_text_empty。
        if not isinstance(payload, dict) or not payload.get("ok"):
            error_code = (
                str(payload.get("error_code"))
                if isinstance(payload, dict)
                and re.fullmatch(r"[A-Z][A-Z0-9_]+", str(payload.get("error_code")))
                else "WECHAT_RPA_RESPONSE_INVALID"
            )
            failure_stage = (
                str(payload.get("stage"))
                if isinstance(payload, dict)
                and re.fullmatch(r"[a-z][a-z0-9_]+", str(payload.get("stage")))
                else "unknown"
            )
            self._audit(
                association=association_name,
                stage=f"微信搜领导·{role}",
                kind="wechat_failed",
                summary=error_code,
                detail={"rpa_stage": failure_stage},
            )
            raise WechatRpaError(
                error_code, stage=failure_stage, session_fatal=True
            )
        if not payload.get("session_closed"):
            self._audit(
                association=association_name,
                stage=f"微信搜领导·{role}",
                kind="wechat_failed",
                summary="WECHAT_SESSION_NOT_CLOSED",
            )
            raise WechatRpaError(
                "WECHAT_SESSION_NOT_CLOSED",
                stage=str(payload.get("stage") or "cleanup"),
                session_fatal=True,
            )
        if not list_text.strip():
            self._audit(
                association=association_name,
                stage=f"微信搜领导·{role}",
                kind="list_text_empty",
                summary="搜索列表文本为空",
            )
            return None
        # LLM 从列表文本解析联系人姓名
        parsed = await self._strict_json_chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        f"从下面微信搜一搜的搜索结果中，找出这个协会现任{role}的姓名。"
                        "只输出JSON：{\"name\":\"姓名\"}。找不到时输出{\"name\":null}。"
                        "注意区分现任和前任，只提取最新的。"
                    ),
                },
                {
                    "role": "user",
                    "content": f"协会：{association_name}\n角色：{role}\n\n搜索结果：\n{list_text[:4000]}",
                },
            ],
            max_tokens=2000,
            stage=WECHAT_LEADER_NAME,
        )
        name = parsed.get("name")
        if isinstance(name, str) and name.strip():
            self._audit(
                association=association_name,
                stage=f"微信搜领导·{role}",
                kind="leader_name_found",
                summary=name.strip(),
            )
            return name.strip()
        self._audit(
            association=association_name,
            stage=f"微信搜领导·{role}",
            kind="leader_name_not_found",
            summary="LLM未能从搜索结果解析出姓名",
        )
        return None

    async def _read_wechat_search_list_text(self, artifact_ref: str) -> str:
        """读取微信 search 命令保存的列表文本（DPAPI artifact）。"""
        artifact_path = Path(artifact_ref)
        if not artifact_path.exists():
            return ""
        import subprocess
        result = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File",
                str(self._wechat_script_path("read-artifact.ps1")),
                "-ArtifactPath", str(artifact_path),
            ],
            capture_output=True, timeout=15,
        )
        if result.returncode != 0:
            return ""
        import json as _json
        try:
            data = _json.loads(result.stdout.decode("utf-8-sig"))
            return str(data.get("text") or "")
        except Exception:
            return ""

    async def _extract_wechat_mobile(
        self,
        script: Path,
        artifact_ref: str,
        association_name: str,
        person_name: str,
        *,
        role: str = "负责人",
    ) -> str | None:
        try:
            artifact_path = self._validated_wechat_artifact_path(artifact_ref)
        except (KeyError, OSError, ValueError) as exc:
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary="WECHAT_ARTIFACT_REF_INVALID",
            )
            raise RuntimeError("WECHAT_ARTIFACT_REF_INVALID") from exc
        helper = script.with_name("extract-mobile.ps1")
        extraction = await asyncio.create_subprocess_exec(
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(helper),
            "-ArtifactPath",
            str(artifact_path),
            "-AssociationName",
            association_name,
            "-PersonName",
            person_name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            private_stdout, _private_stderr = await self._communicate_with_timeout(
                extraction,
                timeout_seconds=30,
                error_code="WECHAT_ARTIFACT_READ_TIMEOUT",
            )
        except Exception as exc:
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary=(
                    str(exc)
                    if re.fullmatch(r"[A-Z][A-Z0-9_]+", str(exc))
                    else type(exc).__name__
                ),
            )
            raise
        if extraction.returncode != 0:
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary="WECHAT_ARTIFACT_READ_FAILED",
            )
            raise RuntimeError("WECHAT_ARTIFACT_READ_FAILED")
        try:
            evidence = json.loads(private_stdout.decode("utf-8-sig").strip())
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_failed",
                summary="WECHAT_ARTIFACT_INVALID",
            )
            raise RuntimeError("WECHAT_ARTIFACT_INVALID") from exc
        mobile = evidence.get("mobile") if evidence.get("matched") else None
        if mobile is not None:
            normalized = normalize_contact_phone(str(mobile))
            if normalized is None:
                self._audit(
                    association=association_name,
                    stage=f"微信搜一搜·{role}",
                    kind="wechat_failed",
                    summary="WECHAT_ARTIFACT_INVALID",
                )
                raise RuntimeError("WECHAT_ARTIFACT_INVALID")
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_complete",
                summary="已完成微信取证",
            )
            return normalized
        self._audit(
            association=association_name,
            stage=f"微信搜一搜·{role}",
            kind="wechat_complete",
            summary="已完成微信取证",
        )
        return None

    async def _audit_wechat_artifact(
        self,
        artifact_ref: str,
        *,
        association_name: str,
        person_name: str,
        role: str,
    ) -> None:
        helper = self._wechat_script_path("read-artifact.ps1")
        if not helper.is_file():
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_audit_failed",
                summary="WECHAT_AUDIT_HELPER_NOT_FOUND",
            )
            return
        try:
            artifact_path = self._validated_wechat_artifact_path(artifact_ref)
            process = await asyncio.create_subprocess_exec(
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(helper),
                "-ArtifactPath",
                str(artifact_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _stderr = await self._communicate_with_timeout(
                process,
                timeout_seconds=15,
                error_code="WECHAT_AUDIT_READ_TIMEOUT",
            )
            if process.returncode != 0:
                raise RuntimeError("WECHAT_AUDIT_READ_FAILED")
            artifact = json.loads(stdout.decode("utf-8-sig"))
        except Exception as exc:
            self._audit(
                association=association_name,
                stage=f"微信搜一搜·{role}",
                kind="wechat_audit_failed",
                summary=type(exc).__name__,
            )
            return
        list_artifact = artifact.get("list_artifact")
        if not isinstance(list_artifact, dict):
            list_artifact = {}
        records = artifact.get("records")
        if not isinstance(records, list):
            records = []
        # 证据日志：列表页复制文本 + 每条详情页复制文本（含 OCR 兜底文本），
        # 与 ps1 侧复制的内容一一对应，供人工核对取证依据。
        evidence_log(
            association_name,
            f"微信搜手机·列表文本（{person_name}）",
            list_artifact.get("text") or artifact.get("text") or "<空>",
        )
        for record in records:
            if not isinstance(record, dict):
                continue
            ordinal = record.get("ordinal") or "?"
            detail_text = record.get("text") or "<空>"
            ocr_text = record.get("ocr_text")
            if ocr_text:
                detail_text = f"{detail_text}\n---- OCR 文本 ----\n{ocr_text}"
            evidence_log(
                association_name,
                f"微信搜手机·详情文本·第{ordinal}条（{person_name}）",
                detail_text,
            )
        llm_usages = artifact.get("llm_usages")
        if isinstance(llm_usages, list):
            for usage in llm_usages:
                record_usage(usage)
        self._audit(
            association=association_name,
            stage=f"微信搜一搜·{role}",
            kind="wechat_artifact",
            summary=f"{person_name}：列表及详情记录 {len(records)} 条",
            detail={
                "query": artifact.get("query"),
                "source": artifact.get("source"),
                "list_text": list_artifact.get("text") or artifact.get("text"),
                "records": [
                    {
                        "ordinal": record.get("ordinal"),
                        "text": record.get("text"),
                        "ocr_text": record.get("ocr_text"),
                        "ocr_performed": bool(record.get("ocr_hashes")),
                    }
                    for record in records
                    if isinstance(record, dict)
                ],
            },
        )
