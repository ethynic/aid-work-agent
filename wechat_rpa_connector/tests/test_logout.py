"""RPA 退出登录执行器单测：自校正菜单遍历（脚本化桌面，不触真机）。"""

import pytest
from unittest.mock import MagicMock

import connector.logout as lo
from connector.logout import execute_logout
from connector.sender import SelkiesDesktop

MAIN_WID = 4


class FakeDesktop:
    """脚本化 SelkiesDesktop：脚本序列控制 look/窗口清单/窗口开关。"""

    def __init__(self, script):
        self.script = script  # 每步：{"windows": [...], "look": {wid: text}}
        self.clicks = []
        self.keys = []
        self.closed = []
        self.step = 0

    def _get(self, path):
        s = self.script[min(self.step, len(self.script) - 1)]
        return {"windows": s["windows"]}

    def _look(self, window=None):
        s = self.script[min(self.step, len(self.script) - 1)]
        return (s.get("look") or {}).get(window, "")

    def _tool(self, name, **args):
        if name == "window":
            self.closed.append(args.get("window"))

    def find_wechat_window(self):
        s = self.script[min(self.step, len(self.script) - 1)]
        for w in s["windows"]:
            if w.get("app_id") == "wechat":
                return w["id"]
        return None

    def is_login_window(self, window=None):
        look = self._look(window)
        return "进入微信" in look or "扫码登录" in look

    # 与 SelkiesDesktop 相同的 look 行解析（logout 直接调 desktop._parse_lines）
    _parse_lines = staticmethod(SelkiesDesktop._parse_lines)

    def click(self, ref):
        self.clicks.append(ref)
        self.step += 1

    def press(self, key):
        self.keys.append(key)


MORE = '[e1] text "搜索"\n[e2] button "更多"\n  [e3] button "更多"\n'
EXIT_DIALOG = '[e1] text "退出后需重新扫码登录"\n[e2] button "取消"\n[e3] button "退出登录"\n'


def _w(wid, title="微信", focused=False):
    return {"id": wid, "app_id": "wechat", "title": title, "focused": focused}


class FakeTime:
    """可控时钟：sleep 推进 time()，配合 _get 步进快速走完超时轮询。"""

    def __init__(self):
        self.t = 0.0

    def sleep(self, x):
        self.t += float(x)

    def time(self):
        return self.t


def _login_window_script():
    """最终出现登录窗的窗口序列。"""
    return [
        {"windows": [_w(MAIN_WID)], "look": {MAIN_WID: MORE}},          # 初始
        {"windows": [_w(MAIN_WID)]},                                     # step1 后（无新窗）
        {"windows": [_w(MAIN_WID)]},
        {"windows": [_w(MAIN_WID)]},
        {"windows": [_w(MAIN_WID)]},
        {"windows": [_w(MAIN_WID)]},
        {"windows": [_w(9, "微信", True)], "look": {9: '[e1] button "进入微信"'}},  # 登录窗
    ]


LOCKED = '[e1] button\nlabel "Linux 微信已被锁定"\n[e2] button "解锁以继续使用" [focused]'


class TestExecuteLogout:
    def test_locked_unlocked_then_exit(self, monkeypatch):
        # 锁定态：点解锁 → a11y 恢复 → 菜单退出（真机 2026-12-24 盲区分支）
        fake_time = FakeTime()
        monkeypatch.setattr(lo, "time", fake_time)
        d = FakeDesktop([
            {"windows": [_w(MAIN_WID)], "look": {MAIN_WID: LOCKED}},   # 锁定
            {"windows": [_w(MAIN_WID)], "look": {MAIN_WID: MORE}},      # 解锁完成
            {"windows": [_w(MAIN_WID), _w(8, "", True)], "look": {8: EXIT_DIALOG}},
            {"windows": [_w(9, "微信", True)], "look": {9: '[e1] button "进入微信"'}},
        ])
        out = execute_logout(d)
        assert out["ok"] is True and "exit" in out["via"]
        # 点击序列含解锁按钮（至少：解锁 + 更多菜单 + 退出确认）
        assert len(d.clicks) >= 3

    def test_locked_stays_locked_reports_error(self, monkeypatch):
        fake_time = FakeTime()
        monkeypatch.setattr(lo, "time", fake_time)
        d = FakeDesktop([{"windows": [_w(MAIN_WID)], "look": {MAIN_WID: LOCKED}}] * 8)
        out = execute_logout(d)
        assert out["ok"] is False and out["via"] == "locked"

    def test_exit_dialog_on_first_item(self, monkeypatch):
        import connector.logout as lo
        fake_time = FakeTime()
        monkeypatch.setattr(lo, "time", fake_time)
        d = FakeDesktop([
            {"windows": [_w(MAIN_WID)], "look": {MAIN_WID: MORE}},            # 初始基线
            {"windows": [_w(MAIN_WID), _w(8, "", True)],                       # 菜单开
             "look": {8: EXIT_DIALOG}},
            {"windows": [_w(9, "微信", True)],                                 # 退出后主窗消失
             "look": {9: '[e1] button "进入微信"'}},
        ])
        out = execute_logout(d)
        assert out["ok"] is True and "exit" in out["via"]
        # 点了菜单 + 退出登录按钮
        assert len(d.clicks) >= 2
        assert "Down" in d.keys and "Return" in d.keys

    def test_benign_dialog_skipped_then_exit(self, monkeypatch):
        import connector.logout as lo
        fake_time = FakeTime()
        monkeypatch.setattr(lo, "time", fake_time)
        # 第 1 项开迁移备份（关掉重试），第 2 项开退出确认
        d = FakeDesktop([
            {"windows": [_w(MAIN_WID)], "look": {MAIN_WID: MORE}},
            {"windows": [_w(MAIN_WID), _w(8, "聊天记录迁移与备份", True)],
             "look": {8: '[e1] button "关闭"'}},                                # 第1项无害对话框
            {"windows": [_w(MAIN_WID), _w(9, "", True)], "look": {9: EXIT_DIALOG}},  # 第2项退出确认
            {"windows": [_w(10, "微信", True)], "look": {10: '[e1] button "进入微信"'}},  # 退出后
        ])
        out = execute_logout(d)
        assert out["ok"] is True
        assert 8 in d.closed  # 迁移备份窗口被关

    def test_no_exit_entry_reports_failure(self, monkeypatch):
        import connector.logout as lo
        fake_time = FakeTime()
        monkeypatch.setattr(lo, "time", fake_time)
        # 每项都只开迁移备份（枚举穷尽仍找不到退出）
        script = [{"windows": [_w(MAIN_WID)], "look": {MAIN_WID: MORE}}]
        for i in range(6):
            script.append({"windows": [_w(MAIN_WID), _w(20 + i, "聊天记录迁移与备份", True)],
                           "look": {20 + i: '[e1] button "关闭"'}})
            script.append({"windows": [_w(MAIN_WID)]})
        d = FakeDesktop(script)
        out = execute_logout(d)
        assert out["ok"] is False and "not found" in out["error"]

    def test_no_desktop(self):
        assert execute_logout(None)["ok"] is False

    def test_no_more_button(self):
        d = FakeDesktop([{"windows": [_w(MAIN_WID)], "look": {MAIN_WID: '[e1] text "搜索"'}}])
        out = execute_logout(d)
        assert out["ok"] is False and "更多" in out["error"]

    def test_exception_swallows(self):
        d = MagicMock()
        d.find_wechat_window.side_effect = RuntimeError("api down")
        out = execute_logout(d)
        assert out["ok"] is False
