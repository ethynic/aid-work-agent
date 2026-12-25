"""退出重登执行器单测（2026-12-25 定版：整容器重启原语）。"""

import pytest

import connector.logout as lo
from connector.logout import execute_logout, resolve_wechat_container


class FakeTime:
    def __init__(self):
        self.t = 0.0

    def sleep(self, x):
        self.t += float(x)

    def time(self):
        return self.t


class FakeDocker:
    def __init__(self, desktop=None, fail=False):
        self.desktop = desktop
        self.restarts = []
        self.fail = fail

    def restart(self, container):
        if self.fail:
            raise RuntimeError("daemon down")
        self.restarts.append(container)
        if self.desktop is not None:
            self.desktop.restart_tick()


class FakeDesktop:
    """桌面状态机：每次容器重启推进一格；格内所有轮询状态不变
    （语义 = 重启后的窗口形态持续到下次重启）。"""

    def __init__(self, states):
        self.states = states  # 每格：None（desktop 不可达）或 "login"/"main"
        self.i = 0

    def restart_tick(self):
        if self.i < len(self.states) - 1:
            self.i += 1

    def find_wechat_window(self):
        state = self.states[self.i]
        return 99 if state in ("login", "main") else None

    def is_login_window(self, window=None):
        return self.states[self.i] == "login"


class TestResolveContainer:
    def test_explicit_name(self):
        assert resolve_wechat_container(
            {"wechat_container": "wechat-selkies-2", "db_storage": "/selkies/wx1/x"}) == "wechat-selkies-2"

    def test_infer_from_db_storage(self):
        assert resolve_wechat_container({"db_storage": "/selkies/wx1/db_storage"}) == "wechat-selkies-1"

    def test_whitelist_rejects_arbitrary(self):
        assert resolve_wechat_container({"wechat_container": "aid-agent-api"}) == ""
        assert resolve_wechat_container({"wechat_container": "wechat-selkies-x;rm"}) == ""
        assert resolve_wechat_container({}) == ""
        assert resolve_wechat_container({"db_storage": "/other/path"}) == ""

    def test_numeric_suffix_required(self):
        assert resolve_wechat_container({"wechat_container": "wechat-selkies-abc"}) == ""


class TestExecuteLogout:
    def _run(self, states, docker=None, container="wechat-selkies-1"):
        desktop = FakeDesktop(states)
        if docker is None:
            docker = FakeDocker(desktop=desktop)
        return execute_logout(desktop, container, docker=docker)

    def test_login_window_first_restart(self):
        d = FakeDocker()
        out = self._run(["login"], docker=d)
        assert out["ok"] is True and out["restarts"] == 1
        assert d.restarts == ["wechat-selkies-1"]

    def test_auto_resume_then_second_restart(self):
        # 第 1 次重启后微信静默恢复旧会话（主窗），第 2 次出现登录窗
        out = self._run([None, "main", "login"])  # 重启1→主窗(静默恢复)，重启2→登录窗
        assert out["ok"] is True and out["restarts"] == 2

    def test_exhausted_retries_reports_resume(self):
        out = self._run([None, "main", "main", "main", "main"])  # 三次重启均静默恢复
        assert out["ok"] is False and out["restarts"] == 3
        assert "auto-resumed" in out["error"]

    def test_desktop_never_ready(self, monkeypatch):
        fake_time = FakeTime()
        monkeypatch.setattr(lo, "time", fake_time)
        out = self._run([None] * 4)
        assert out["ok"] is False and "not ready" in out["error"]

    def test_docker_failure(self):
        out = self._run(["login"], docker=FakeDocker(FakeDesktop(["login"]), fail=True))
        assert out["ok"] is False and "docker restart failed" in out["error"]

    def test_container_name_not_allowed(self):
        out = execute_logout(FakeDesktop(["login"]), "aid-agent-api")
        assert out["ok"] is False and "not allowed" in out["error"]

    def test_no_desktop(self):
        out = execute_logout(None, "wechat-selkies-1")
        assert out["ok"] is False and out["restarts"] == 0
