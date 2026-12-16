"""runtime.wenxin_collector._send_and_wait 回答块过滤的单元测试。

文心页面改版（真机 2026-12-16）：每条回答有两个 .cosd-markdown-content——
正文块（.ai-markdown 容器内）与「追问建议」块（.ai-follow-up 容器内，比
正文晚 0.5~1s 出现）。旧逻辑取最后一个块，正文刚稳定时翻到追问句，连续
1.5s 不变即误判完成、把追问建议当回答返回。

通过 monkeypatch.syspath_prepend 加载 clients/association-client-cli 下真实
的 runtime.wenxin_collector。假 page 只模拟 DOM 语义（计数/取末块文本），
并按 evaluate 调用次序推进时间线；对不含追问块过滤的旧表达式返回未过滤
结果——即改版前「取最后一个」的旧行为，修改前本测试失败、修改后通过。
"""

import asyncio
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)

# 时间线文本：正文长度跨过 len>20 的稳定阈值；追问句 29 字，形如真机 34 字追问
_BODY_PARTIAL = "地址：北京市朝阳区"
_BODY_FULL = (
    "地址：北京市西城区月坛南街26号院。官网网址：www.example.cn。"
    "主管单位：国务院国资委。单位等级：国家级行业协会。秘书长：张三。"
    "会员数量：1200家。分支机构数量：8个。公众号名称：协会服务号。"
)
_PREV_BODY = (
    "地址：上海市浦东新区世纪大道100号。官网网址：www.prev-example.cn。"
    "秘书长：李四。会员数量：900家。"
)
_FOLLOWUP = "需要我补充该协会的官网备案信息或最近一届品牌会议的详情吗？"


@pytest.fixture()
def collector_module(monkeypatch):
    """加载真实的 runtime.wenxin_collector（每次全新 import）。"""
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    for name in ("runtime.wenxin_collector", "runtime"):
        sys.modules.pop(name, None)
    import runtime.wenxin_collector as collector

    yield collector
    for name in ("runtime.wenxin_collector", "runtime"):
        sys.modules.pop(name, None)


@pytest.fixture()
def instant_sleep(monkeypatch):
    """把 asyncio.sleep 换成立即返回：0.5s 轮询节拍改由 evaluate 调用次序推进。"""

    async def _instant(_seconds):
        pass

    monkeypatch.setattr(asyncio, "sleep", _instant)


class _FakeTextarea:
    """page.locator(...).first 的假元素：记录交互调用。"""

    def __init__(self, page):
        self._page = page

    @property
    def first(self):
        return self

    async def click(self):
        self._page.clicked = True

    async def fill(self, text):
        self._page.filled = text

    async def press(self, key):
        self._page.pressed = key


class _FakePage:
    """模拟文心 DOM 语义的假 page。

    timeline 每个元素是一次 evaluate 调用时刻的块列表 [(text, in_follow_up)]，
    调用次数超出后停留在最后一个状态。evaluate 按表达式内容分支：
    - 验证码检测（含「安全验证」）→ captcha 标志；
    - 取末块文本（含 innerText）→ 最后一个块的 innerText.trim()；
    - 其余（.cosd-markdown-content 计数）→ 块数量。
    只有表达式含 .ai-follow-up 过滤时才排除追问块——旧表达式返回未过滤结果。
    """

    def __init__(self, timeline, captcha=False):
        self._timeline = timeline
        self._calls = 0
        self.captcha = captcha
        self.clicked = False
        self.filled = None
        self.pressed = None

    def locator(self, selector):
        assert selector == "textarea.ci-textarea"
        return _FakeTextarea(self)

    @staticmethod
    def _visible(state, expr):
        if ".ai-follow-up" in expr:
            return [b for b in state if not b[1]]
        return state

    async def evaluate(self, expression):
        expr = str(expression)
        state = self._timeline[min(self._calls, len(self._timeline) - 1)]
        self._calls += 1
        if "安全验证" in expr:
            return self.captcha
        if "innerText" in expr:
            blocks = self._visible(state, expr)
            return blocks[-1][0].strip() if blocks else ""
        return len(self._visible(state, expr))


def _run_send_and_wait(collector_module, timeline, before_count):
    page = _FakePage(timeline)
    text, count, note = asyncio.run(
        collector_module._send_and_wait(page, "查询协会信息", before_count)
    )
    return page, text, count, note


def test_follow_up_block_is_excluded_from_answer(collector_module, instant_sleep):
    """正文稳定后追问块才出现：必须返回正文而非追问句，计数只算正文块。

    真机时间线（2026-12-16）：正文 28.2s 开始输出、31.3s 停止增长（549 字），
    0.5~1s 后（32.3s）追问块才出现（34 字）。旧逻辑此刻取最后一个块翻到
    追问句，连续 1.5s 不变即判完成，返回追问文本而非正文。
    """
    timeline = [
        [],                                         # 1 验证码检测（DOM 仍为空）
        [(_BODY_PARTIAL, False)],                   # 2 计数：正文出现 → 新回答开始
        [(_BODY_PARTIAL, False)],                   # 3 取文：正文输出中（过短不计稳定）
        [(_BODY_FULL, False)],                      # 4 取文：正文增长
        [(_BODY_FULL, False), (_FOLLOWUP, True)],   # 5 取文：正文稳定后追问块出现
        [(_BODY_FULL, False), (_FOLLOWUP, True)],   # 6 取文
        [(_BODY_FULL, False), (_FOLLOWUP, True)],   # 7 取文
        [(_BODY_FULL, False), (_FOLLOWUP, True)],   # 8 取文（旧逻辑在此翻到追问句）
    ]
    page, text, count, note = _run_send_and_wait(
        collector_module, timeline, before_count=0
    )

    assert note == ""
    assert text == _BODY_FULL, "必须返回正文，而不是追问建议句"
    assert count == 1, "返回计数应只算正文块（追问块不计入）"
    assert page.filled == "查询协会信息"
    assert page.pressed == "Enter"


def test_retry_resend_counts_only_body_blocks(collector_module, instant_sleep):
    """同会话重发（before_count=首答正文块数）：追问块不得触发「新回答开始」。

    首答后页面残留 [正文1, 追问1]，重发计数须仍为 1（不大于 before_count），
    新正文出现后计数变 2 才算开始；返回计数也只算正文块。
    """
    timeline = [
        [(_PREV_BODY, False), (_FOLLOWUP, True)],   # 1 验证码检测
        [(_PREV_BODY, False), (_FOLLOWUP, True)],   # 2 计数：1 不大于 1 → 未开始
        [(_PREV_BODY, False), (_FOLLOWUP, True)],   # 3 计数：仍未开始
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_PARTIAL, False)],                   # 4 计数：新正文出现 → 2 > 1
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_PARTIAL, False)],                   # 5 取文：正文输出中
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_FULL, False)],                      # 6 取文：正文增长
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_FULL, False), (_FOLLOWUP, True)],   # 7 取文：追问块再次出现
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_FULL, False), (_FOLLOWUP, True)],   # 8 取文
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_FULL, False), (_FOLLOWUP, True)],   # 9 取文
        [(_PREV_BODY, False), (_FOLLOWUP, True),
         (_BODY_FULL, False), (_FOLLOWUP, True)],   # 10 取文（旧逻辑翻到追问句）
    ]
    page, text, count, note = _run_send_and_wait(
        collector_module, timeline, before_count=1
    )

    assert note == ""
    assert text == _BODY_FULL, "重发必须取到新正文，而不是追问建议句"
    assert count == 2, "返回计数应只算正文块（正文1 + 正文2，追问块不计入）"
    assert page.filled == "查询协会信息"


def test_answer_not_started_note_unchanged(collector_module, instant_sleep):
    """新回答一直未出现：note=answer_not_started，文本与计数保持原样（既有行为）。"""
    timeline = [[]]  # 始终空 DOM
    _page, text, count, note = _run_send_and_wait(
        collector_module, timeline, before_count=0
    )

    assert text == ""
    assert count == 0
    assert note == "answer_not_started"


def test_empty_answer_note_unchanged(collector_module, instant_sleep):
    """回答块出现但正文为空：等满超时后 note=empty_answer（既有行为）。"""
    timeline = [
        [],
        [("", False)],  # 回答块出现但 innerText 为空
    ]
    _page, text, count, note = _run_send_and_wait(
        collector_module, timeline, before_count=0
    )

    assert text == ""
    assert count == 0
    assert note == "empty_answer"
