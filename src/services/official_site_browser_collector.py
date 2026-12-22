"""目标导向采集协会官网：LLM 从导航里选页，必要时定向搜索一次再选。

打开入口并按 resolve_entry_target 采纳换域名后，LLM 从首页导航里选出
最可能含「协会概况 / 领导与组织机构 / 秘书处联系方式」的页面（最多 4 个）
打开收录；已收录页面仍没有领导页特征时，限定官网域名定向搜索一次
「{协会名} 秘书长 组织机构 领导」，LLM 再从「搜索命中 + 未访问导航」里选
最多 3 个。领导页判定函数在本模块定义，领导页逐层搜索（official_site_
leadership_search）共用。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import re
from time import monotonic
from typing import Awaitable, Callable, Protocol
from urllib.parse import urlparse

import httpx

from src.services.association_browser_endpoint import CDP_URL
from src.services.association_billing_stage import (
    OFFICIAL_NAV_PICK,
    OFFICIAL_TARGETED_PICK,
    billing_chat_kwargs,
)
from src.services.association_profile_extractor import (
    MAX_PAGE_COUNT,
    MAX_TOTAL_CONTENT_CHARS,
    VerifiedOfficialPage,
    _parse_json_object,
)
from src.services.official_site_page_collector import (
    DEFAULT_MAX_PAGES,
    _normalized_same_domain_url,
)


NAVIGATION_SELECTOR = (
    "a, button, [role='button'], [onclick], nav li, "
    "[class*='menu' i] li, [class*='nav' i] li, "
    "[class*='nav' i] div, [class*='nav' i] span, "
    "[class*='menu' i] div, [class*='menu' i] span, "
    "[class*='bar' i] div, [class*='bar' i] span, "
    "[class*='side' i] div, [class*='side' i] span, [class*='tab' i]"
)
# class 匹配必须带 i 标志（大小写不敏感）：真机（残疾人康复协会）侧栏容器
# class 为「MenuList」（大写 M），大小写敏感的 [class*='menu'] 匹配不上，
# 整个侧栏（含「理事会领导」）从导航探测里消失。
MAX_NAVIGATION_TARGETS_PER_STATE = 200
MAX_COLLECTION_SECONDS = 75.0
MAX_SINGLE_PATH_SECONDS = 20.0
# 送 LLM 的候选导航上限（防 token 爆炸）
MAX_GOAL_DIRECTED_CANDIDATES = 60
# 两轮 LLM 选航的选中上限：第 1 轮最多 4 个、第 2 轮最多 3 个
MAX_GOAL_PICKS = (4, 3)
# 第 1 轮 LLM 选得少于这个数时，用词表权重最高的未选候选补足
# （真机：焊接协会 14 个候选 LLM 只选 1 个，且没打开新页面）
MIN_GOAL_PICKS = 3
UNSAFE_NAVIGATION_ACTION_TERMS = (
    "登录",
    "注册",
    "退出",
    "删除",
    "提交",
    "报名",
    "支付",
    "下载",
    "login",
    "register",
    "logout",
    "delete",
    "submit",
    "pay",
    "download",
)


@dataclass(frozen=True)
class BrowserNavigationTarget:
    text: str
    href: str | None
    occurrence: int
    locator_index: int | None = None

    @property
    def identity(self) -> tuple[str, str, int]:
        return (self.text, self.href or "", self.occurrence)


@dataclass(frozen=True)
class BrowserPageState:
    url: str
    title: str
    content: str
    navigation_targets: tuple[BrowserNavigationTarget, ...]

    @property
    def fingerprint(self) -> str:
        navigation = "\n".join(
            repr(target.identity) for target in self.navigation_targets
        )
        payload = f"{self.url}\n{self.content}\n{navigation}".encode("utf-8")
        return sha256(payload).hexdigest()


class BrowserNavigationDriver(Protocol):
    async def open(self, url: str) -> BrowserPageState: ...

    async def activate(
        self,
        target: BrowserNavigationTarget,
        previous_state: BrowserPageState,
    ) -> BrowserPageState | None: ...


@dataclass(frozen=True)
class GoalCandidate:
    """第 2 轮候选：有 url 直接打开；否则是 JS 导航项，回到 source_state.url 后点击 target。

    整站 JS 导航的悬浮菜单站（真机：焊接协会）点开上级菜单后才注入子项，且子项
    同样没有链接，只能点击。
    """

    label: str
    kind: str  # "search" | "nav"
    text: str
    url: str | None = None
    weight: int = 0  # 导航词表权重；搜索命中恒为 0
    target: BrowserNavigationTarget | None = None
    source_state: BrowserPageState | None = None

    @property
    def toppable(self) -> bool:
        """LLM 选得太少时可用来补选：搜索命中，或词表权重 >0 的导航。"""
        return self.kind == "search" or self.weight > 0


# 判定「这一页是领导页」的强标记。会长/负责人/理事/理事长/秘书处单独出现
# 太常见（首页新闻标题「理事长出席…」、页脚「秘书处联系方式」都曾把普通页
# 误判成领导页并占满采集名额，真机教训），只作为弱标记。
LEADERSHIP_STRONG_MARKERS = (
    "秘书长",
    "领导班子",
    "驻会",
    "现任领导",
)
LEADERSHIP_WEAK_MARKERS = ("会长", "负责人", "理事", "理事长", "秘书处")

# 名单页内容长度门槛：侧栏/导航文字本身就含「现任领导」等强标记，纯导航壳
# 页面（真机：人口学会关于页壳 235 字）会误判；真实名单页正文都较长。
MIN_LEADERSHIP_CONTENT_CHARS = 300

# 标题里的领导词：标题命中即视为已找到领导页信号（无需再定向搜索）
LEADERSHIP_TITLE_TERMS = (
    "秘书长", "领导", "理事会", "会长", "理事长", "负责人",
    "组织机构", "机构", "秘书处",
)

# 导航文字命中这些词的栏目是领导名单页（理事会/组织机构/秘书处/现任领导…）。
# 第 2 轮 LLM 没选到时也保底打开一个：真机（焊接协会）第 2 轮 LLM 时而点
# 「历届理事会」、时而把名额全给搜索命中（2021 年换届记录与新闻页），现任
# 秘书长只在名单页上，结果随模型摇摆。「会长」不在内——「会长致辞」不是名单。
ROSTER_NAV_TERMS = (
    "理事会", "理事长", "监事会", "组织架构", "组织机构", "秘书处", "秘书长",
    "领导", "负责人",
)


def _is_roster_nav(text: str) -> bool:
    return any(term in text for term in ROSTER_NAV_TERMS)


def looks_like_leadership_page(content: str) -> bool:
    """内容含强领导标记（秘书长/秘书处/领导班子/驻会/现任领导）即视为领导页。

    弱标记需 ≥2 个不同标记同时出现；子串重叠的标记去重计数（「理事」是
    「理事长」的子串，理事长单独出现不能算 2 个弱命中——真机教训：首页
    新闻标题「理事长出席…」曾把首页误判成领导页）。
    导航壳页面（正文 < 300 字，标记只来自侧栏菜单文字）不算。
    """
    if not content or len(content.strip()) < MIN_LEADERSHIP_CONTENT_CHARS:
        return False
    if any(marker in content for marker in LEADERSHIP_STRONG_MARKERS):
        return True
    matched_weak = [
        marker
        for marker in LEADERSHIP_WEAK_MARKERS
        if marker in content
    ]
    # 剔除作为其他已命中标记子串的标记
    distinct = [
        marker
        for marker in matched_weak
        if not any(
            marker != other and marker in other for other in matched_weak
        )
    ]
    return len(distinct) >= 2


# 秘书长-姓名绑定模式：名单页的标志性表述（「秘书长为李连胜」「秘书长：王建琪」，
# 以及职务行+姓名行分离的「秘书长\n孙建林（兼）」，真机：冶金教育学会）。
# 新闻标题只出现「秘书长工作会议」这类无绑定用法（真机：焊接协会首页新闻
# 秘书长×3 把真名单页挤到榜尾），绑定计数是比裸词计数锐利得多的排序信号。
_SECRETARY_BINDING_PATTERNS = (
    re.compile(r"秘书长[为：:]\s*[一-龥·]{2,4}"),
    re.compile(r"秘书长[ \t]*\n+[ \t]*[一-龥·（(][一-龥·()（）]{1,7}"),
    # 名册行「秘书长（以姓氏笔画为序） 郭枭」「秘书长（兼）张三」：职务与姓名之间
    # 夹一段括号说明（真机：焊接协会「历届理事会」第九届名单）；姓名后不能再接汉字，
    # 排除「秘书长（以下简称秘书处）负责日常工作」这类括号后并非姓名的写法
    re.compile(
        r"秘书长[ \t]*[（(][^（）()\n]{1,16}[）)][ \t]*\n?[ \t]*[一-龥·]{2,4}(?![一-龥·])"
    ),
)


def _secretary_binding_count(content: str) -> int:
    if not content:
        return 0
    return sum(len(pattern.findall(content)) for pattern in _SECRETARY_BINDING_PATTERNS)


def has_leadership_signal(
    title: str, content: str, *, is_entry: bool = False
) -> bool:
    """这一页是否已可用于提取领导姓名（决定要不要再做定向搜索）。

    标题含领导词，或正文有「秘书长：X」式绑定，或（非入口页）内容像领导页。
    入口页不用 looks_like_leadership_page：首页新闻标题里的「秘书长出席…」
    会让它为真（真机：焊接协会），第 2 轮定向搜索就被跳过，最后只能靠
    300s 的逐层搜索。
    """
    if any(term in title for term in LEADERSHIP_TITLE_TERMS):
        return True
    if _secretary_binding_count(content) > 0:
        return True
    return not is_entry and looks_like_leadership_page(content)


def _parse_pick_indices(content: str, limit: int) -> list[int]:
    """解析 LLM 选航输出 {"click":[...]}，返回合法下标（按出现顺序去重）。

    limit 为候选数量：越界（<0 或 ≥limit）、布尔、非整数下标丢弃；返回
    个数不超过 limit。无法解析为 JSON 对象时抛 ValueError（调用方兜底）。
    """
    parsed = _parse_json_object(content)
    picks = parsed.get("click") if isinstance(parsed, dict) else None
    if not isinstance(picks, list):
        return []
    valid: list[int] = []
    for pick in picks:
        if isinstance(pick, bool):
            continue
        try:
            index = int(pick)
        except (TypeError, ValueError):
            continue
        if 0 <= index < limit and index not in valid:
            valid.append(index)
    return valid[:limit]


async def _llm_pick(gateway, messages, limit: int, *, stage: str) -> list[int]:
    """一次 LLM 调用从候选列表里挑下标；gateway 缺失或任何异常返回 []。

    limit 为候选数量（下标合法性上界）；调用方按轮次截断选中个数。
    stage 是这段调用的计费名称（src/services/association_billing_stage）。
    """
    if gateway is None:
        return []
    try:
        # max_tokens 必须给足：deepseek-v4-pro 带思考链，上限烧穿会空输出
        # （真机：60 目标列表时 300/800 都打满、空输出，选航静默退化）。
        # 按实际生成量计费，上限只是保险丝。
        response = await gateway.chat(
            messages=messages,
            temperature=0,
            max_tokens=4000,
            enable_thinking=False,  # 选航小任务关思考（真机 95s→1.2s，防烧穿 max_tokens）
            **billing_chat_kwargs(gateway, stage),
        )
        content = response.get("content") if isinstance(response, dict) else None
        if not isinstance(content, str):
            return []
        return _parse_pick_indices(content, limit)
    except Exception:
        return []


def _navigation_candidates(
    state: BrowserPageState,
    base_url: str,
    verified_domain: str,
) -> list[BrowserNavigationTarget]:
    """当前页的目标导向候选导航：安全、去重、剔除跨域直链，权重高的排前。

    文字命中不安全动作词的目标剔除；带直链（非 javascript:/#/void( 开头）
    但解析不到域内 URL 的跨域目标剔除（route guard 必拦，浪费预算）；无
    href / JS href 保留（走 activate 点击）。按 (文字, 归一化链接) 去重；
    权重 >0 的按权重降序排前（稳定排序），其余保持 DOM 顺序在后；截断到
    MAX_GOAL_DIRECTED_CANDIDATES。
    """
    candidates: list[BrowserNavigationTarget] = []
    seen: set[tuple[str, str]] = set()
    for target in state.navigation_targets:
        target_text = target.text.lower()
        if any(
            (
                term in target_text
                if not term.isascii()
                else re.search(
                    rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])",
                    target_text,
                )
            )
            for term in UNSAFE_NAVIGATION_ACTION_TERMS
        ):
            continue
        normalized_href = ""
        if target.href and not target.href.lower().startswith(
            ("javascript:", "#", "void(")
        ):
            normalized = _normalized_same_domain_url(
                target.href, base_url, verified_domain
            )
            if normalized is None:
                continue
            normalized_href = normalized
        key = (target.text, normalized_href)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(target)
    candidates.sort(key=_target_business_priority, reverse=True)
    return candidates[:MAX_GOAL_DIRECTED_CANDIDATES]


def _target_business_priority(target: BrowserNavigationTarget) -> int:
    haystack = f"{target.text} {target.href or ''}".lower()
    # 新闻/通知类噪声零分（同 page_collector.NEWS_NOISE_TERMS）——真机教训：
    # 「…相关负责人答记者问」新闻标题会拿满领导词权重，挤占采集预算。
    if any(
        (
            term in haystack
            if not term.isascii()
            else re.search(
                rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])",
                haystack,
            )
        )
        for term in (
            "通知", "新闻", "动态", "公告", "报道", "资讯", "快讯", "会议",
            "活动", "专题", "答记者问", "声明", "公示", "征集", "申报",
            "要闻", "媒体", "news", "notice", "announcement", "event", "press",
        )
    ):
        return 0
    # 2026-08 扩充：领导页是秘书长姓名第一优先来源，领导类词全部提到 120/105，
    # 学会镜像 + 机构泛化词 + 裸词兜底（与 HIGH_VALUE_LINK_TERMS 同步演进）。
    weighted_terms = (
        (120, ("秘书长", "现任领导", "学会领导", "领导简介", "现任负责人",
               "驻会负责人", "主要负责人", "负责人",
               "组织领导", "驻会领导", "领导集体", "领导班子", "领导机构",
               "协会领导", "leadership", "leader")),
        (105, ("理事长", "理事会", "会长", "秘书处", "秘书局",
               "办事机构", "职能部门", "内设机构", "部门设置", "工作机构",
               "机构设置", "协会设置", "学会设置", "组织架构", "组织机构",
               "organization", "organisational", "organizational",
               "secretariat", "council", "governance")),
        (85, ("协会简介", "协会介绍", "协会概况", "关于协会",
              "学会简介", "学会介绍", "学会概况", "关于学会",
              "关于我们", "关于",
              "章程", "概况", "简介",
              "about", "profile", "introduction", "overview")),
        # 80：历程/大事记类页面常载换届记录（「选举XX为会长、秘书长为XX」），
        # 是名单页缺席时的来源（2026-08 真机：焊接协会秘书长曾只见于
        # 「关于协会→发展历程」；名单页与换届记录冲突时取更新的一方）。
        (80, ("历程", "大事记", "沿革", "会史", "年鉴", "milestone")),
        (70, ("联系我们", "联系方式", "contact")),
        (60, ("分支机构", "专业委员会", "branch", "committee")),
        (20, ("会员", "member", "members", "membership")),
    )
    return max(
        (
            weight
            for weight, terms in weighted_terms
            if any(term in haystack for term in terms)
        ),
        default=0,
    )


def resolve_entry_target(
    entry_url: str,
    verified_domain: str,
    state_url: str,
    state_title: str,
    state_content: str,
    association_name: str,
) -> tuple[str, str] | None:
    """判定入口打开后的落地页可否继续采集，返回 (规范化入口 URL, 可信域名)。

    落地页仍在可信域名内 → (落地页规范化 URL, verified_domain)。落地页被整站
    302 到新域名时（真机：www.cmif.org.cn → www.mei.net.cn，「中国机械工业
    联合会机经网」），把「标题+正文」与协会名各自去掉全部空白后正文里包含
    协会名，即认为跳转目标仍是该协会官网 → (落地页规范化 URL, 落地页主机名)，
    由调用方采纳新域名继续采集。其余情况返回 None。
    """
    in_domain = _normalized_same_domain_url(state_url, entry_url, verified_domain)
    if in_domain is not None:
        return (in_domain, verified_domain)
    if not association_name.strip():
        return None
    landing_host = urlparse(state_url).hostname
    if not landing_host:
        return None
    needle = "".join(association_name.split())
    haystack = "".join(f"{state_title}{state_content}".split())
    if not needle or needle not in haystack:
        return None
    normalized_landing = _normalized_same_domain_url(
        state_url, state_url, landing_host
    )
    if normalized_landing is None:
        return None
    return (normalized_landing, landing_host)


async def collect_official_pages_goal_directed_with_browser_driver(
    entry_url: str,
    verified_domain: str,
    driver: BrowserNavigationDriver,
    gateway=None,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_total_chars: int = MAX_TOTAL_CONTENT_CHARS,
    audit_callback: Callable[..., None] | None = None,
    association_name: str = "",
    entry_adopted_callback: Callable[[str, str], None] | None = None,
    web_search: Callable[[str], Awaitable[list[dict] | None]] | None = None,
) -> list[VerifiedOfficialPage]:
    """目标导向采集：LLM 选页打开，必要时定向搜索一次再选。

    第 1 轮：从入口导航里选最多 4 个最可能含「协会概况 / 领导与组织机构 /
    秘书处联系方式」的页面打开收录；LLM 空选或异常（含 gateway 为 None）时
    按 _target_business_priority 取权重最高的前 4 个（确定性兜底）。
    第 2 轮：已收录页面都没有领导页特征时，限定官网域名定向搜索一次
    「{协会名} 秘书长 组织机构 领导」，LLM 再从「搜索命中 + 未访问导航」里
    选最多 3 个；搜索不可用时只有导航候选。返回页面按收录顺序，
    VerifiedOfficialPage(verified_official=True)。
    """
    if (
        max_pages < 1
        or max_pages > MAX_PAGE_COUNT
        or max_total_chars < 1
        or max_total_chars > MAX_TOTAL_CONTENT_CHARS
    ):
        raise ValueError("invalid browser collector limits")
    normalized_entry = _normalized_same_domain_url(
        entry_url, entry_url, verified_domain
    )
    if normalized_entry is None:
        raise ValueError("entry URL is outside verified domain")

    def audit(**event) -> None:
        if audit_callback is None:
            return
        try:
            audit_callback(**event)
        except Exception:
            pass

    collection_deadline = monotonic() + MAX_COLLECTION_SECONDS
    entry_deadline = min(
        collection_deadline,
        monotonic() + MAX_SINGLE_PATH_SECONDS,
    )
    audit(
        stage="官网采集",
        kind="web_open",
        summary="打开官网入口",
        detail={"url": normalized_entry},
    )
    entry_state = await asyncio.wait_for(
        driver.open(normalized_entry),
        timeout=max(0.001, entry_deadline - monotonic()),
    )
    resolved_target = resolve_entry_target(
        entry_url,
        verified_domain,
        entry_state.url,
        entry_state.title,
        entry_state.content,
        association_name,
    )
    if resolved_target is None or not entry_state.content.strip():
        raise ValueError("browser entry page is not trusted or empty")
    adopted_entry, adopted_domain = resolved_target
    if adopted_domain != verified_domain:
        # 旧域名整站 302 到新域名：采纳新域名继续采集，后续同域判断/导航
        # 预算全部换到新域名（route guard 由 entry_adopted_callback 放行）。
        audit(
            stage="官网采集",
            kind="web_redirect",
            summary="官网入口跳转到新域名",
            detail={"from": normalized_entry, "url": adopted_entry},
        )
        if entry_adopted_callback is not None:
            entry_adopted_callback(adopted_entry, adopted_domain)
    normalized_entry = adopted_entry
    verified_domain = adopted_domain

    page_order: list[str] = []
    page_titles: dict[str, str] = {}
    page_contents: dict[str, str] = {}
    total_chars = 0

    def include(state: BrowserPageState) -> None:
        nonlocal total_chars
        normalized = _normalized_same_domain_url(
            state.url, normalized_entry, verified_domain
        )
        content = state.content.strip()
        if normalized is None or not content:
            return
        existing = page_contents.get(normalized)
        if existing is not None:
            if content in existing:
                return
            merged = f"{existing}\n\n{content}"
            added_chars = len(merged) - len(existing)
            if total_chars + added_chars > max_total_chars:
                return
            page_contents[normalized] = merged
            total_chars += added_chars
            return
        if len(page_order) >= max_pages or total_chars + len(content) > max_total_chars:
            return
        page_order.append(normalized)
        page_titles[normalized] = state.title.strip() or normalized
        page_contents[normalized] = content
        total_chars += len(content)
        audit(
            stage="官网采集",
            kind="web_page",
            summary=f"已读取 {page_titles[normalized]}",
            detail={
                "url": normalized,
                "title": page_titles[normalized],
                "content": content,
            },
        )

    include(entry_state)
    visited_fingerprints = {entry_state.fingerprint}
    opened_states: list[BrowserPageState] = [entry_state]
    browser_state = entry_state
    activated: set[tuple[str, str, int]] = set()  # 已点击过的 JS 导航项

    def budget_left() -> bool:
        return (
            monotonic() < collection_deadline
            and len(page_order) < max_pages
            and total_chars < max_total_chars
        )

    async def reposition(url: str) -> BrowserPageState | None:
        """浏览器不在 url 页时重开该页（activate 依赖当前页的 DOM）。

        悬浮菜单在重开后是收起的，由驱动在 activate 里悬停展开再点。
        """
        nonlocal browser_state
        if browser_state.url == url:
            return browser_state
        try:
            fresh = await asyncio.wait_for(
                driver.open(url),
                timeout=max(0.001, collection_deadline - monotonic()),
            )
        except Exception:
            return None
        browser_state = fresh
        return fresh

    async def collect_state(next_state: BrowserPageState | None) -> None:
        """打开结果按规则处理：None/跨域跳过；已访问（fingerprint 已见过）跳过；
        否则收录并记入 opened_states。

        网址已收录但页面变了（点「关于协会」展开悬浮菜单）的状态，正文不重复
        收录，但记入 opened_states——展开后的子菜单要留给第 2 轮做候选
        （真机：焊接协会「历届理事会」只在点开后的菜单里）。
        """
        nonlocal browser_state
        if next_state is None:
            return
        normalized = _normalized_same_domain_url(
            next_state.url, normalized_entry, verified_domain
        )
        if normalized is None:
            return
        # 无论结果是否收录，浏览器物理上都已停在该页
        browser_state = next_state
        if next_state.fingerprint in visited_fingerprints:
            return
        visited_fingerprints.add(next_state.fingerprint)
        opened_states.append(next_state)
        if normalized not in page_contents:
            include(next_state)

    # ---- 第 1 轮：LLM 从入口导航里选最多 4 个页面 ----
    if budget_left():
        candidates = _navigation_candidates(
            entry_state, entry_state.url, verified_domain
        )
        if candidates:
            lines = [
                f"{index}|{target.text[:50]}|{target.href or ''}"
                for index, target in enumerate(candidates)
            ]
            picks = await _llm_pick(
                gateway,
                [
                    {
                        "role": "system",
                        "content": (
                            "你在浏览一个协会官网首页，要找三类页面："
                            "① 协会概况/简介（成立时间、业务范围、主管单位、会员数量等）；"
                            "② 领导与组织机构（现任秘书长、会长、负责人名单、理事会、组织架构）；"
                            "③ 秘书处/联系我们（地址、电话）。"
                            "从可选导航里选最可能直接通向这些页面的链接，最多4个、按可能性从高到低；"
                            "优先「协会简介/关于我们/协会概况/领导/理事会/组织机构/秘书处/联系我们」；"
                            "「发展历程/大事记」类常载换届记录，可作备选；"
                            "跳过新闻、通知、活动、下载、登录、业务办理、会员服务等无关栏目。"
                            '只输出严格JSON：{"click":[链接序号,...]}，'
                            '没有合适的输出 {"click":[]}'
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"协会：{association_name}\n"
                            f"当前页面：{entry_state.title}\n"
                            "可选导航（序号|文字|链接）：\n" + "\n".join(lines)
                        ),
                    },
                ],
                len(candidates),
                stage=OFFICIAL_NAV_PICK,
            )
            source = "llm" if picks else "fallback"
            topped_up = 0
            if not picks:
                # 确定性兜底：candidates 已按权重降序稳定排序，取权重 >0 的前 4 个
                picks = [
                    index
                    for index, target in enumerate(candidates)
                    if _target_business_priority(target) > 0
                ][:MAX_GOAL_PICKS[0]]
                if not picks:
                    source = "none"
            elif len(picks) < MIN_GOAL_PICKS:
                # LLM 选得太少：按权重从高到低补未选的词表候选到 3 个
                for index, target in enumerate(candidates):
                    if len(picks) >= MIN_GOAL_PICKS:
                        break
                    if index not in picks and _target_business_priority(target) > 0:
                        picks.append(index)
                        topped_up += 1
            audit(
                stage="官网采集",
                kind="web_nav_decision",
                summary=(
                    f"第1轮：候选{len(candidates)}，选中{len(picks)}，来源 {source}"
                ),
                detail={
                    "round": 1,
                    "candidates": len(candidates),
                    "picks": [candidates[index].text for index in picks],
                    "source": source,
                    "topped_up": topped_up,
                },
            )
            for index in picks:
                if not budget_left():
                    break
                target = candidates[index]
                direct_url = None
                if target.href and not target.href.lower().startswith(
                    ("javascript:", "#", "void(")
                ):
                    direct_url = _normalized_same_domain_url(
                        target.href, entry_state.url, verified_domain
                    )
                audit(
                    stage="官网采集",
                    kind="web_open",
                    summary=f"打开导航：{target.text}",
                    detail={
                        "url": direct_url,
                        "navigation_text": target.text,
                    },
                )
                try:
                    if direct_url is not None:
                        next_state = await asyncio.wait_for(
                            driver.open(direct_url),
                            timeout=max(0.001, collection_deadline - monotonic()),
                        )
                    else:
                        position = await reposition(entry_state.url)
                        if position is None:
                            continue
                        # activate 以 previous_state 的指纹判断点击是否生效：
                        # 必须传刚回位的页面，首页内容有轮播时旧入口页指纹已过期
                        next_state = await asyncio.wait_for(
                            driver.activate(target, position),
                            timeout=max(0.001, collection_deadline - monotonic()),
                        )
                        activated.add(target.identity)
                except Exception:
                    # 单次打开失败不中断其余目标
                    continue
                await collect_state(next_state)

    # ---- 第 2 轮：已收录页面都还不能提取领导姓名时，定向搜索一次再选 ----
    if budget_left() and not any(
        has_leadership_signal(
            page_titles[url],
            page_contents[url],
            is_entry=url == normalized_entry,
        )
        for url in page_order
    ):
        search_hits: list[dict] = []
        if association_name.strip() and web_search is not None:
            unavailable_reason: str | None = None
            try:
                data = await web_search(
                    f"{association_name} 秘书长 组织机构 领导"
                )
            except (
                ConnectionError,
                TimeoutError,
                OSError,
                httpx.HTTPError,
            ) as exc:
                unavailable_reason = (
                    getattr(exc, "code", None) or type(exc).__name__
                )
                data = None
            except Exception as exc:
                code = getattr(exc, "code", None)
                if not code:
                    # 计费/鉴权类异常（无 code 属性）原样抛出，与第 1 步口径一致
                    raise
                unavailable_reason = code
                data = None
            if isinstance(data, list):
                search_hits = data
                audit(
                    stage="官网采集",
                    kind="web_targeted_search",
                    summary=(
                        f"限定 {verified_domain}，命中 {len(search_hits)} 条"
                    ),
                    detail={
                        "domain": verified_domain,
                        "hits": len(search_hits),
                    },
                )
            else:
                # 搜索不可用（适配器返回 None 或抛「搜索不可用」类异常）：
                # 记原因（None 返回说明适配器已自行审计真实原因）并视为无命中
                audit(
                    stage="官网采集",
                    kind="web_search_unavailable",
                    summary=unavailable_reason or "unavailable",
                )
        # 第 2 轮候选：领导名单类导航在前，其后是搜索命中，再是已打开页面（含点开的
        # 悬浮菜单）里其余未访问的域内导航——有链接的直接打开，没有链接的 JS 导航项
        # 点击；权重 >0 的排前；上限 60
        hits: list[GoalCandidate] = []
        navs: list[GoalCandidate] = []
        seen_urls: set[str] = set()
        seen_texts: set[str] = set()
        for hit in search_hits:
            url = _normalized_same_domain_url(
                str(hit.get("url") or "").strip(),
                normalized_entry,
                verified_domain,
            )
            if url is None or url in page_contents or url in seen_urls:
                continue
            seen_urls.add(url)
            title = " ".join(str(hit.get("title") or "").split())
            content = " ".join(str(hit.get("content") or "").split())
            hits.append(GoalCandidate(
                f"搜索结果|{title[:50]}|{content[:100]}", "search", title, url=url,
            ))
        for opened in opened_states:
            for candidate in _navigation_candidates(
                opened, opened.url, verified_domain
            ):
                href = candidate.href
                if href and not href.lower().startswith(
                    ("javascript:", "#", "void(")
                ):
                    url = _normalized_same_domain_url(
                        href, opened.url, verified_domain
                    )
                    if url is None or url in page_contents or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    navs.append(GoalCandidate(
                        f"导航|{candidate.text[:50]}", "nav", candidate.text,
                        url=url, weight=_target_business_priority(candidate),
                    ))
                    continue
                # JS 导航项：同一文字只留一个；第 1 轮已点过的不再点
                if candidate.identity in activated or candidate.text in seen_texts:
                    continue
                seen_texts.add(candidate.text)
                navs.append(GoalCandidate(
                    f"导航|{candidate.text[:50]}", "nav", candidate.text,
                    weight=_target_business_priority(candidate),
                    target=candidate, source_state=opened,
                ))
        roster_navs: list[GoalCandidate] = []
        plain_navs: list[GoalCandidate] = []
        for item in navs:
            if item.weight > 0 and _is_roster_nav(item.text):
                roster_navs.append(item)
            else:
                plain_navs.append(item)
        roster_navs.sort(key=lambda item: -item.weight)
        round2: list[GoalCandidate] = [
            *roster_navs,
            *hits,
            *[item for item in plain_navs if item.weight > 0],
            *[item for item in plain_navs if item.weight <= 0],
        ][:MAX_GOAL_DIRECTED_CANDIDATES]
        if round2:
            picks2 = await _llm_pick(
                gateway,
                [
                    {
                        "role": "system",
                        "content": (
                            "你在浏览一个协会官网，目标只有「领导与组织机构」页面——"
                            "现任秘书长等负责人名单、理事会、组织机构、秘书处。"
                            "从候选（搜索命中与未访问导航，序号|标签|链接）里选最可能"
                            "直接就是这类页面的项，最多3个、按可能性从高到低；"
                            "优先现任领导名单页（协会领导/现任领导/理事会/组织机构/秘书处）；"
                            "「发展历程/大事记」类只是换届记录、可能已过时，排在名单页之后；"
                            "跳过新闻、通知、活动等无关栏目。"
                            '只输出严格JSON：{"click":[序号,...]}，'
                            '没有合适的输出 {"click":[]}'
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"协会：{association_name}\n"
                            "候选（序号|标签|链接；没有链接的靠点击打开）：\n"
                            + "\n".join(
                                f"{index}|{item.label}|{item.url or '需点击'}"
                                for index, item in enumerate(round2)
                            )
                        ),
                    },
                ],
                len(round2),
                stage=OFFICIAL_TARGETED_PICK,
            )
            source = "llm" if picks2 else "fallback"
            topped_up = 0
            if not picks2:
                # 兜底：按候选顺序取前 3（搜索命中在前，其次权重 >0 的导航；
                # 词表外的导航不点，与第 1 轮兜底一致）
                picks2 = [
                    index for index, item in enumerate(round2) if item.toppable
                ][:MAX_GOAL_PICKS[1]]
                if not picks2:
                    source = "none"
            elif len(picks2) < MIN_GOAL_PICKS:
                # LLM 选得太少：按候选顺序补到 3 个（真机：焊接协会 5 条命中只选了
                # 「协会发展历程」——2021 年的换届记录，漏掉现任名单页「历届理事会」）
                for index, item in enumerate(round2):
                    if len(picks2) >= MIN_GOAL_PICKS:
                        break
                    if index not in picks2 and item.toppable:
                        picks2.append(index)
                        topped_up += 1
            guaranteed = ""
            if picks2 and not any(
                round2[index].kind == "nav"
                and _is_roster_nav(round2[index].text)
                for index in picks2
            ):
                # 保底：站内有领导名单类栏目而 LLM 没选到，追加权重最高的一个
                # （候选按名单类导航在前排好，取第一个未选中的即是）
                for index, item in enumerate(round2):
                    if (
                        item.kind == "nav"
                        and item.weight > 0
                        and _is_roster_nav(item.text)
                        and index not in picks2
                    ):
                        picks2.append(index)
                        guaranteed = item.text
                        break
            audit(
                stage="官网采集",
                kind="web_nav_decision",
                summary=(
                    f"第2轮：候选{len(round2)}，选中{len(picks2)}，来源 {source}"
                    + (f"，保底打开「{guaranteed}」" if guaranteed else "")
                ),
                detail={
                    "round": 2,
                    "candidates": len(round2),
                    "picks": [round2[index].label for index in picks2],
                    "source": source,
                    "topped_up": topped_up,
                    "guaranteed": guaranteed,
                },
            )
            for index in picks2:
                if not budget_left():
                    break
                item = round2[index]
                audit(
                    stage="官网采集",
                    kind="web_open",
                    summary=(
                        f"打开搜索命中：{item.text[:40]}"
                        if item.kind == "search"
                        else f"打开导航：{item.text}"
                    ),
                    detail={"url": item.url},
                )
                try:
                    if item.url is not None:
                        next_state = await asyncio.wait_for(
                            driver.open(item.url),
                            timeout=max(0.001, collection_deadline - monotonic()),
                        )
                    else:
                        position = await reposition(item.source_state.url)
                        if position is None:
                            continue
                        next_state = await asyncio.wait_for(
                            driver.activate(item.target, position),
                            timeout=max(0.001, collection_deadline - monotonic()),
                        )
                        activated.add(item.target.identity)
                except Exception:
                    continue
                await collect_state(next_state)

    return [
        VerifiedOfficialPage(
            url=url,
            title=page_titles[url],
            content=page_contents[url],
            verified_official=True,
        )
        for url in page_order
    ]


class PlaywrightNavigationDriver:
    """Browser driver 的 Playwright 实现；浏览器生命周期由调用方管理。"""

    # SPA 加载占位文案（出现在正文开头时视为页面未渲染完成，继续轮询）
    _LOADING_MARKERS = ("正在加载", "加载中", "请稍候", "载入中", "loading…", "loading...")
    # 页面脚本二次跳转瞬间读 DOM 的报错特征（真机：chinaisa.org.cn 首页
    # domcontentloaded 后 0.5s 内脚本跳到 portal index，title/DOM 读取全抛）
    _CONTEXT_DESTROYED_MARKERS = (
        "Execution context was destroyed",
        "Cannot find context with specified id",
    )

    @classmethod
    def _is_loading_placeholder(cls, content: str) -> bool:
        head = (content or "").strip()[:200].lower()
        return any(marker in head for marker in cls._LOADING_MARKERS)

    def __init__(self, page, *, navigation_timeout_ms: int = 8_000):
        if (
            not isinstance(navigation_timeout_ms, int)
            or isinstance(navigation_timeout_ms, bool)
            or navigation_timeout_ms < 1
        ):
            raise ValueError("navigation_timeout_ms must be a positive integer")
        self._page = page
        self._navigation_timeout_ms = navigation_timeout_ms

    async def _state(self) -> BrowserPageState:
        locator = self._page.locator(NAVIGATION_SELECTOR)
        targets: list[BrowserNavigationTarget] = []
        occurrences: dict[tuple[str, str], int] = {}
        if hasattr(locator, "evaluate_all"):
            # 可见性策略：可见元素全收；不可见元素只收带 href 的锚点——
            # 悬浮菜单（hover 展开）的子项 display:none 但 DOM 里有 <a href>，
            # 带 href 的目标可走 URL 直开不需要点击可见（真机教训：冶金教育
            # 学会/人口学会官网导航全藏在悬浮菜单，targets=0/1 导致搜索空转）。
            # 可见目标排序在前再截断，隐藏锚点永不挤掉可见目标。
            snapshots = await locator.evaluate_all(
                """(elements, limit) => elements.map((element, index) => {
                    const style = window.getComputedStyle(element);
                    const rect = element.getBoundingClientRect();
                    const visible = style.visibility !== 'hidden'
                        && style.display !== 'none'
                        && rect.width > 0 && rect.height > 0;
                    // div/span 导航项必须是叶子（无子元素）——避开 nav 容器的
                    // 包装层；a/li 豁免（折叠子菜单的 li 含子 span 仍要捕获）。
                    const leafOk = element.tagName === 'A'
                        || element.tagName === 'LI'
                        || element.children.length === 0;
                    return {
                        index,
                        visible,
                        leafOk,
                        text: (element.innerText || element.textContent || ''),
                        href: element.getAttribute('href')
                    };
                }).filter((item) => item.leafOk
                    && (item.visible || (item.href && item.text.trim())))
                  .sort((a, b) => (b.visible ? 1 : 0) - (a.visible ? 1 : 0))
                  .slice(0, limit)""",
                MAX_NAVIGATION_TARGETS_PER_STATE,
            )
        else:
            visible_snapshots = []
            hidden_snapshots = []
            target_count = await locator.count()
            for index in range(target_count):
                element = locator.nth(index)
                visible = await element.is_visible()
                href = await element.get_attribute("href")
                if not visible and not href:
                    continue
                snapshot = {
                    "index": index,
                    "visible": visible,
                    "text": await element.inner_text(),
                    "href": href,
                }
                (visible_snapshots if visible else hidden_snapshots).append(snapshot)
                if (
                    len(visible_snapshots) >= MAX_NAVIGATION_TARGETS_PER_STATE
                    and len(hidden_snapshots) >= MAX_NAVIGATION_TARGETS_PER_STATE
                ):
                    break
            snapshots = (
                visible_snapshots[:MAX_NAVIGATION_TARGETS_PER_STATE]
                + hidden_snapshots[:MAX_NAVIGATION_TARGETS_PER_STATE]
            )
        for snapshot in snapshots:
            href = snapshot.get("href")
            href = str(href) if href is not None else None
            if not snapshot.get("visible") and not href:
                # 无 href 的不可见元素（纯按钮/li）无法直开也无法点击，跳过
                continue
            text = " ".join(str(snapshot.get("text") or "").split())[:500]
            if not text:
                continue
            key = (text, href or "")
            occurrence = occurrences.get(key, 0)
            occurrences[key] = occurrence + 1
            targets.append(
                BrowserNavigationTarget(
                    text=text,
                    href=href,
                    occurrence=occurrence,
                    locator_index=int(snapshot["index"]),
                )
            )
        return BrowserPageState(
            url=self._page.url,
            title=await self._page.title(),
            content=await self._page.locator("body").inner_text(),
            navigation_targets=tuple(targets),
        )

    @staticmethod
    def _is_context_destroyed(exc: Exception) -> bool:
        text = str(exc)
        return any(marker in text for marker in PlaywrightNavigationDriver._CONTEXT_DESTROYED_MARKERS)

    async def open(self, url: str) -> BrowserPageState:
        recovered_state = None
        try:
            await self._page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self._navigation_timeout_ms,
            )
        except Exception as exc:
            # Lazy import keeps the deterministic collector usable without
            # Playwright installed while distinguishing navigation timeouts
            # from DNS, TLS and connection failures.
            try:
                from playwright.async_api import (
                    TimeoutError as PlaywrightTimeoutError,
                )
            except ImportError:
                raise exc

            if not isinstance(exc, PlaywrightTimeoutError):
                raise
            try:
                candidate_state = await self._state()
            except Exception:
                raise exc
            requested_url = url.split("#", 1)[0].rstrip("/")
            loaded_url = candidate_state.url.split("#", 1)[0].rstrip("/")
            if requested_url != loaded_url or not candidate_state.content.strip():
                raise exc
            recovered_state = candidate_state
        poll_count = max(0, min(self._navigation_timeout_ms, 9_000) // 250)
        # goto 之后的整个阶段（慢页轮询 + 上下文销毁重读）共用一份等待预算：
        # 最多 poll_count 次 wait_for_timeout(250)，等待次数 ≤ poll_count、
        # 状态读取次数 ≤ poll_count + 1，最坏耗时与旧实现一致。不用墙钟截止：
        # 每次读取本身有耗时（逐个取菜单属性 + body 文本），慢 SPA 一次读取
        # 可达数百 ms，墙钟会把有效等待窗口挤没（冶金教育学会首页菜单 8s 才
        # 渲染，按读取次数计数才不受读取快慢影响）。
        waits_left = poll_count

        async def read_state() -> BrowserPageState:
            """读页面状态；脚本二次跳转销毁执行上下文时按等待预算重读。

            首页加载后立刻脚本二次跳转（真机：chinaisa.org.cn）会让 goto
            返回后的第一次 _state() 抛 Execution context was destroyed——
            此时页面还在，消耗 1 次等待预算等 250ms 重读即可，不让异常冒泡。
            预算耗尽仍读不到时抛最后一次的异常；其他异常照旧冒泡。
            """
            nonlocal waits_left
            while True:
                try:
                    return await self._state()
                except Exception as exc:
                    if not self._is_context_destroyed(exc) or waits_left <= 0:
                        raise
                    waits_left -= 1
                    await self._page.wait_for_timeout(250)

        state = recovered_state or await read_state()
        prev_nav_count = -1
        while waits_left > 0:
            # 慢 SPA 等待窗口 9s；内容仍是加载占位（真机：冶金教育学会
            # 「正在加载系统资源」占位 + 1 个备案链接，菜单 8s 才渲染）时
            # 继续等菜单渲染
            if (
                state.content.strip()
                and state.navigation_targets
                and not self._is_loading_placeholder(state.content)
            ):
                if recovered_state is not None:
                    # goto 超时恢复路径：已等满整个导航超时，页面可读即返回
                    return state
                # 菜单渐进渲染（真机：冶金教育学会 open 返回时 targets=1，
                # +3s 才到 8，首轮条件即满足导致提前返回壳状态）：导航数量
                # 仍在增长时继续等，连续两轮一致才算渲染完成
                if len(state.navigation_targets) == prev_nav_count:
                    return state
                prev_nav_count = len(state.navigation_targets)
            waits_left -= 1
            await self._page.wait_for_timeout(250)
            state = await read_state()
        return state

    async def activate(
        self,
        target: BrowserNavigationTarget,
        previous_state: BrowserPageState,
    ) -> BrowserPageState | None:
        locator = self._page.locator(NAVIGATION_SELECTOR)
        if hasattr(locator, "evaluate_all"):
            snapshots = await locator.evaluate_all(
                """(elements, limit) => elements.map((element, index) => {
                    const style = window.getComputedStyle(element);
                    const rect = element.getBoundingClientRect();
                    return {
                        index,
                        visible: style.visibility !== 'hidden'
                            && style.display !== 'none'
                            && rect.width > 0 && rect.height > 0,
                        text: (element.innerText || element.textContent || ''),
                        href: element.getAttribute('href')
                    };
                }).filter((item) => item.visible).slice(0, limit)""",
                MAX_NAVIGATION_TARGETS_PER_STATE,
            )
        else:
            snapshots = []
            target_count = await locator.count()
            for index in range(target_count):
                element = locator.nth(index)
                visible = await element.is_visible()
                if not visible:
                    continue
                snapshots.append({
                    "index": index,
                    "visible": True,
                    "text": await element.inner_text(),
                    "href": await element.get_attribute("href"),
                })
                if len(snapshots) >= MAX_NAVIGATION_TARGETS_PER_STATE:
                    break
        matches = []
        for index, snapshot in enumerate(snapshots):
            if not snapshot.get("visible"):
                continue
            text = " ".join(str(snapshot.get("text") or "").split())[:500]
            href = snapshot.get("href")
            if text == target.text and (href or "") == (target.href or ""):
                matches.append(int(snapshot["index"]))
        if not matches and target.occurrence == 0:
            # 悬浮菜单站（真机：焊接协会）：hover 展开的子菜单在页面重载/回位后
            # 收起，目标文字在可见元素里扫不到。逐个 hover 导航项展开菜单再找，
            # 模拟真人操作。
            matches = await self._hover_sweep_for(locator, target)
        if target.occurrence >= len(matches):
            return None
        match_index = (
            target.locator_index
            if target.locator_index in matches
            else matches[target.occurrence]
        )
        # 点击被加载遮罩拦截时（真机：cpaw.org.cn 的 el-loading-mask 拦截
        # pointer events 10s 超时）改用 force 直发事件重试一次
        try:
            await locator.nth(match_index).click(
                timeout=min(self._navigation_timeout_ms, 5_000)
            )
        except Exception:
            await locator.nth(match_index).click(
                timeout=min(self._navigation_timeout_ms, 3_000), force=True
            )
        # 等加载遮罩消失（Element UI 的 el-loading-mask 覆盖期间内容未渲染）
        for mask_selector in (".el-loading-mask", "[class*='loading-mask']"):
            try:
                await self._page.wait_for_selector(
                    mask_selector, state="hidden",
                    timeout=min(self._navigation_timeout_ms, 5_000),
                )
            except Exception:
                pass
        try:
            await self._page.wait_for_load_state(
                "domcontentloaded",
                timeout=min(self._navigation_timeout_ms, 6_000),
            )
        except Exception:
            pass
        # 点击后 SPA 路由切换的正文（名单等）是异步请求的，页面壳先出：等网络
        # 空闲再采样，避免把半渲染页面当结果（真机：焊接协会「历届理事会」
        # 583 字无名单，完整页 1352 字）。轮播/长连接站点等不到，超时后按
        # 下面的稳定规则继续
        try:
            await self._page.wait_for_load_state(
                "networkidle", timeout=min(self._navigation_timeout_ms, 3_000)
            )
        except Exception:
            pass
        # Vue/React SPA 路由切换后内容是异步渲染的，需要等到 content 稳定才返回，
        # 避免拿到空白或半加载页面。
        poll_count = max(0, min(self._navigation_timeout_ms, 6_000) // 250)
        state = await self._state()
        if state.fingerprint != previous_state.fingerprint:
            return await self._settle(state, poll_count)
        for _attempt in range(poll_count):
            await self._page.wait_for_timeout(250)
            state = await self._state()
            if state.fingerprint != previous_state.fingerprint:
                break
        if state.fingerprint == previous_state.fingerprint:
            return None
        return await self._settle(state, poll_count)

    # 点击后判定渲染完成的连续一致采样次数（250ms 一次）：只看两次时，页面壳
    # 渲染完、数据请求还没回来的那一小段停顿就会被当成「已稳定」
    _ACTIVATE_STABLE_SAMPLES = 3

    async def _settle(
        self, state: BrowserPageState, poll_count: int
    ) -> BrowserPageState:
        """等点击后的页面渲染稳定：连续 _ACTIVATE_STABLE_SAMPLES 次采样指纹一致
        才返回；等待预算（poll_count 次 250ms）用尽返回最后一次采样。"""
        same = 1
        for _attempt in range(poll_count):
            await self._page.wait_for_timeout(250)
            next_state = await self._state()
            if next_state.fingerprint == state.fingerprint:
                same += 1
                if same >= self._ACTIVATE_STABLE_SAMPLES:
                    break
                continue
            same = 1
            state = next_state
        return state

    # 分页控件文本：精确匹配这些短文本的可见元素视为「下一页」按钮
    _PAGER_NEXT_TEXTS = ("下一页", "下页", "›", "»", ">", "next")

    async def _hover_sweep_for(self, locator, target: BrowserNavigationTarget) -> list[int]:
        """逐个 hover 导航项展开悬浮子菜单，在其中寻找目标文字。

        悬浮菜单站（真机：焊接协会 china-weldnet.com）的「关于协会」子菜单
        （协会介绍/发展历程/组织架构…）只在 hover 时展开，页面重载或 BFS 回位
        后收起，activate 在可见元素里匹配不到目标会静默失败、浪费点击预算。
        hover 后子菜单成为可见 DOM，重新扫描即可命中。
        """
        try:
            nav_count = await locator.count()
        except Exception:
            return []
        swept = 0
        for index in range(min(nav_count, MAX_NAVIGATION_TARGETS_PER_STATE)):
            try:
                await locator.nth(index).hover(timeout=600)
            except Exception:
                continue
            swept += 1
            # hover 后等子菜单展开动画
            await self._page.wait_for_timeout(300)
            try:
                snapshots = await locator.evaluate_all(
                    """(elements, limit) => elements.map((element, index) => {
                        const style = window.getComputedStyle(element);
                        const rect = element.getBoundingClientRect();
                        return {
                            index,
                            visible: style.visibility !== 'hidden'
                                && style.display !== 'none'
                                && rect.width > 0 && rect.height > 0,
                            text: (element.innerText || element.textContent || ''),
                            href: element.getAttribute('href')
                        };
                    }).filter((item) => item.visible).slice(0, limit)""",
                    MAX_NAVIGATION_TARGETS_PER_STATE,
                )
            except Exception:
                continue
            for snapshot in snapshots:
                if not snapshot.get("visible"):
                    continue
                text = " ".join(
                    str(snapshot.get("text") or "").split()
                )[:500]
                href = snapshot.get("href")
                if text == target.text and (href or "") == (target.href or ""):
                    return [int(snapshot["index"])]
        return []

    async def flip_next(self, previous_state: BrowserPageState) -> BrowserPageState | None:
        """点击分页控件的「下一页」（领导名单分页，真机：人口学会现任领导
        第 3 页才是秘书长）。无分页控件、点击无效或已到末页返回 None。
        """
        try:
            clicked = await self._page.evaluate(
                """(texts) => {
                    const els = document.querySelectorAll(
                        'button, a, li, span, div, i'
                    );
                    for (const element of els) {
                        const style = window.getComputedStyle(element);
                        const rect = element.getBoundingClientRect();
                        if (style.visibility === 'hidden'
                            || style.display === 'none'
                            || rect.width <= 0 || rect.height <= 0) continue;
                        const cls = String(element.className || '');
                        // 类名匹配不要求叶子——Element UI 的 btn-next 内含 <i>
                        // 图标子元素、无文字，真机（人口学会翻页）曾因此漏点
                        if (/btn-next/.test(cls)
                            || /pagination[^ ]*next/i.test(cls)
                            || /(?:^|\\s)next(?:\\s|$)/i.test(cls)) {
                            element.click();
                            return true;
                        }
                        if (element.children.length > 0) continue;
                        const text = (element.innerText || '').trim();
                        if (texts.includes(text) && text.length <= 4) {
                            element.click();
                            return true;
                        }
                    }
                    return false;
                }""",
                list(self._PAGER_NEXT_TEXTS),
            )
        except Exception:
            return None
        if not clicked:
            return None
        await self._page.wait_for_timeout(800)
        # 等加载遮罩消失（与 activate 同款；慢 SPA 点击后遮罩覆盖期间内容未渲染）
        for mask_selector in (".el-loading-mask", "[class*='loading-mask']"):
            try:
                await self._page.wait_for_selector(
                    mask_selector, state="hidden",
                    timeout=min(self._navigation_timeout_ms, 5_000),
                )
            except Exception:
                pass
        state = await self._state()
        # 先等「内容开始变化」——慢 SPA 点击后渲染延迟 2~3s，若直接进入稳定
        # 轮询会把「尚未变化」误判为「已稳定」而放弃翻页（真机：人口学会
        # 现任领导第 2→3 页，庄亚儿在第 3 页曾被这样丢掉）
        change_polls = max(0, min(self._navigation_timeout_ms, 4_000) // 250)
        for _attempt in range(change_polls):
            if state.fingerprint != previous_state.fingerprint:
                break
            await self._page.wait_for_timeout(250)
            state = await self._state()
        if state.fingerprint == previous_state.fingerprint:
            return None
        # 再等内容稳定（防半加载）
        poll_count = max(0, min(self._navigation_timeout_ms, 3_000) // 250)
        for _attempt in range(poll_count):
            await self._page.wait_for_timeout(250)
            next_state = await self._state()
            if next_state.fingerprint == state.fingerprint:
                break
            state = next_state
        if state.fingerprint != previous_state.fingerprint:
            return state
        return None


async def _guard_main_frame_navigation(
    route,
    request,
    *,
    entry_url: str,
    verified_domain: str,
) -> None:
    """在请求发出前阻断跨域导航，包括尚未创建 frame 的 popup 请求。"""
    if (
        request.is_navigation_request()
        and _normalized_same_domain_url(
            request.url,
            entry_url,
            verified_domain,
        )
        is None
    ):
        await route.abort()
        return
    await route.continue_()


async def collect_official_pages_with_playwright(
    entry_url: str,
    verified_domain: str,
    *,
    headless: bool,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_total_chars: int = MAX_TOTAL_CONTENT_CHARS,
    navigation_timeout_ms: int = 8_000,
    audit_callback: Callable[..., None] | None = None,
    association_name: str = "",
    entry_adopted_callback: Callable[[str, str], None] | None = None,
    gateway=None,
    web_search: Callable[[str], Awaitable[list[dict] | None]] | None = None,
) -> list[VerifiedOfficialPage]:
    """复用常驻 CDP 浏览器采集官网，避免 launch 新 chromium。

    打包 exe 不带 chromium 二进制，``launch`` 会报 Executable doesn't exist。
    改为 ``connect_over_cdp`` 复用 ``ensure_collector_browser`` 拉起的有头浏览器
    （端口见 src/services/association_browser_endpoint.py）。
    ``headless`` 参数在 attach 模式下不生效（常驻浏览器为有头窗口），保留仅为兼容调用链。
    """
    if not isinstance(headless, bool):
        raise ValueError("headless must be an explicit boolean")
    if (
        not isinstance(navigation_timeout_ms, int)
        or isinstance(navigation_timeout_ms, bool)
        or navigation_timeout_ms < 1
    ):
        raise ValueError("navigation_timeout_ms must be a positive integer")
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        # 复用 ensure_collector_browser 拉起的常驻 CDP 浏览器(9333)，
        # 避免 launch 新 chromium——打包 exe 不带 chromium 二进制会 launch 失败。
        browser = await playwright.chromium.connect_over_cdp(CDP_URL)
        try:
            page = await browser.new_page()
            # guard 的信任域可更新：官网入口整站 302 到新域名被采纳后，放行
            # 新域名上的导航（第三个域名的跨域导航仍然拦截）。
            trusted = {"entry_url": entry_url, "verified_domain": verified_domain}

            async def guard_navigation(route):
                await _guard_main_frame_navigation(
                    route,
                    route.request,
                    entry_url=trusted["entry_url"],
                    verified_domain=trusted["verified_domain"],
                )

            def adopt_entry(adopted_url: str, adopted_domain: str) -> None:
                trusted["entry_url"] = adopted_url
                trusted["verified_domain"] = adopted_domain
                # 同步通知外部回调：调用方（如 collect_official_profile）需要
                # 采纳后的域名做后续提取与审计
                if entry_adopted_callback is not None:
                    entry_adopted_callback(adopted_url, adopted_domain)

            await page.context.route("**/*", guard_navigation)
            driver = PlaywrightNavigationDriver(
                page,
                navigation_timeout_ms=navigation_timeout_ms,
            )
            return await collect_official_pages_goal_directed_with_browser_driver(
                entry_url,
                verified_domain,
                driver,
                gateway,
                max_pages=max_pages,
                max_total_chars=max_total_chars,
                audit_callback=audit_callback,
                association_name=association_name,
                entry_adopted_callback=adopt_entry,
                web_search=web_search,
            )
        finally:
            await browser.close()
