"""Runner 子进程注册文件生命周期：命令退出不再删除，attempt 收尾统一清理。

背景（2026-12-07 ai-lead-scout 反复中断事故）：
- LLM 把批量搜索 nohup 挂后台 + sleep/tail 轮询，命令 shell 提前退出；
- 原实现在 release_process 立即删除注册文件，后台批处理继续派生的 python
  孙进程 sitecustomize bootstrap 读不到注册内容 -> 写共享 guard 失败文件
  （RUNNER_CHILD_BOOTSTRAP_FAILED）-> worker UsageScope.check() 探测到非空
  -> CheckpointFailure 中断整个 attempt，继续任务后复发；
- 修复：release_process 不再删除注册文件；guard 与注册文件（前缀同 guard
  文件名，含 attempt 号）延迟到 attempt 收尾由 worker 统一清理。
"""

import pytest
from types import SimpleNamespace

pytestmark = pytest.mark.unit

from src.services.agent_runner.usage_context import UsageScope
from src.services.agent_runner.worker import RunnerWorker


class TestReleaseProcessKeepsRegistration:
    def test_release_process_keeps_registration_file(self, tmp_path):
        """命令退出后注册文件必须保留：nohup 后台孙进程 bootstrap 仍需读取。"""
        registration = tmp_path / 'runner_x.1.failure.child.abc123'
        registration.write_text('{"pid": 100, "group": 100}')
        scope = UsageScope(
            SimpleNamespace(runner_id='runner_x', worker_id='w1', number=1),
            None, 'exec-1')
        scope.release_process({'AID_RUNNER_PROCESS_FILE': str(registration)})
        assert registration.exists()
        assert registration.read_text() == '{"pid": 100, "group": 100}'

    def test_release_process_tolerates_missing_file(self):
        scope = UsageScope(
            SimpleNamespace(runner_id='runner_x', worker_id='w1', number=1),
            None, 'exec-1')
        # 不抛异常、不写失败信号（scope 保持健康）
        scope.release_process({'AID_RUNNER_PROCESS_FILE': '/nonexistent/path'})
        assert scope.fatal_error is None

    def test_release_process_noop_without_env(self):
        scope = UsageScope(
            SimpleNamespace(runner_id='runner_x', worker_id='w1', number=1),
            None, 'exec-1')
        scope.release_process({})
        assert scope.fatal_error is None


class TestAttemptGuardFilesCleanup:
    def test_cleanup_removes_guard_and_registrations_only_for_attempt(self, tmp_path):
        """attempt 收尾清理 guard + 全部注册文件，不触碰其他 attempt 的文件。"""
        guard = tmp_path / 'runner_x.1.failure'
        guard.write_text('')
        same_attempt = tmp_path / 'runner_x.1.failure.child.deadbeef'
        same_attempt.write_text('{"pid": 100, "group": 100}')
        other_attempt = tmp_path / 'runner_x.2.failure'
        other_attempt.write_text('')
        other_runner = tmp_path / 'runner_y.1.failure'
        other_runner.write_text('')

        RunnerWorker._cleanup_attempt_guard_files(guard)

        assert not guard.exists()
        assert not same_attempt.exists()
        assert other_attempt.exists()
        assert other_runner.exists()

    def test_cleanup_missing_guard_is_harmless(self, tmp_path):
        RunnerWorker._cleanup_attempt_guard_files(tmp_path / 'runner_absent.9.failure')
