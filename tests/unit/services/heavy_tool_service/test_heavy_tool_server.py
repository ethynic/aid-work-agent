"""重工具服务 HTTP 面单测（server.py，设计 §4.1/§4.3/§8）。

覆盖：认证（缺 token fail-closed / 错 token 401 / 恒等比较通过）、路径 allowlist
（绝对路径 + 共享卷前缀）、busy 语义（信号量满 429）、同 tool_call_id 重复提交
协作取消旧 job（恢复重放 §4.3）、health 免认证计数。"""

import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from src.services.heavy_tool_service import handlers, server


@pytest.fixture
def rest_client(monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_WEB_SERVICE_TOKEN", "tok")
    monkeypatch.setenv("HEAVY_TOOLS_CONCURRENCY", "1")
    monkeypatch.delenv("HEAVY_TOOLS_STORAGE_ROOT", raising=False)
    monkeypatch.delenv("HEAVY_TOOLS_UPLOADS_ROOT", raising=False)
    server._semaphore = None
    server._jobs.clear()
    with TestClient(server.app) as test_client:
        yield test_client
    server._jobs.clear()


AUTH = {"Authorization": "Bearer tok"}


def _post_execute(rest_client, payload, headers=AUTH):
    return rest_client.post("/internal/heavy-tools/execute", json=payload, headers=headers)


class TestAuth:
    def test_missing_token_rejects_all(self, monkeypatch):
        monkeypatch.delenv("AGENT_RUNNER_WEB_SERVICE_TOKEN", raising=False)
        server._jobs.clear()
        with TestClient(server.app) as rest_client:
            response = _post_execute(rest_client, {"tool": "excel_process"})
        assert response.status_code == 401

    def test_wrong_token_401(self, rest_client):
        response = _post_execute(rest_client, {"tool": "excel_process"},
                                 headers={"Authorization": "Bearer wrong"})
        assert response.status_code == 401

    def test_health_requires_no_auth(self, rest_client):
        response = rest_client.get("/internal/heavy-tools/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert "running_jobs" in body and "busy" in body


class TestPathAllowlist:
    def test_relative_path_rejected(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "paddleocr_doc_parsing",
            "params": {"file_path": "relative/file.pdf"}})
        assert response.status_code == 400
        assert "绝对路径" in response.json()["error"]

    def test_outside_shared_volume_rejected(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "paddleocr_doc_parsing",
            "params": {"file_path": "/etc/passwd"}})
        assert response.status_code == 400
        assert "允许范围" in response.json()["error"]

    def test_storage_path_accepted(self, rest_client):
        # 校验通过后进入 handler（文件不存在 -> 业务级失败，仍为 200）
        response = _post_execute(rest_client, {
            "tool": "paddleocr_doc_parsing",
            "params": {"file_path": "/app/storage/tenants/t/a.pdf"}})
        assert response.status_code == 200
        assert response.json()["success"] is False  # 文件不存在

    def test_uploads_path_accepted(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "paddleocr_doc_parsing",
            "params": {"file_path": "/app/uploads/file_x.pdf"}})
        assert response.status_code == 200

    def test_skill_workdir_validated(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "excel_process",
            "params": {},
            "context": {"skill_workdir": "/root/private"}})
        assert response.status_code == 400

    @pytest.mark.parametrize("path,message", [
        ("relative/template.xlsx", "绝对路径"),
        ("/root/template.xlsx", "允许范围"),
    ])
    def test_inspect_template_uses_existing_path_allowlist(self, rest_client, path, message):
        response = _post_execute(rest_client, {
            "tool": "excel_process", "handler": "inspect_template", "params": {"template_file": path},
        })
        assert response.status_code == 400
        assert message in response.json()["error"]


class TestExecute:
    def test_unknown_tool_rejected(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "not_registered", "params": {}})
        assert response.status_code == 200
        assert response.json()["success"] is False

    def test_upload_parse_missing_file(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "upload_data_file", "handler": "parse",
            "params": {"file_path": "/app/storage/tenants/t/missing.xlsx"}})
        assert response.status_code == 200
        assert response.json()["success"] is False

    def test_fill_template_data_mode_rejected_remotely(self, rest_client):
        # 结构分析（LLM）必须在轻容器完成（§3/§7 计费前提）
        response = _post_execute(rest_client, {
            "tool": "excel_process", "handler": "fill_template",
            "params": {"data": {"rows": [{"a": 1}]}},
            "context": {}})
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is False
        assert "fill_template_render" in body["result"]["error"]

    def test_success_wraps_result(self, rest_client, monkeypatch):
        monkeypatch.setattr(handlers, "dispatch",
                            lambda tool, handler, params, cancel_event=None:
                            {"success": True, "value": 1})
        response = _post_execute(rest_client, {
            "tool": "excel_process", "handler": "read", "params": {}})
        body = response.json()
        assert body["success"] is True
        assert body["result"] == {"success": True, "value": 1}

    @pytest.mark.parametrize(
        "route_params, expected",
        [
            ({}, {"current_sheet": "首表"}),
            ({"sheet_name": "活跃表"}, {"current_sheet": "活跃表"}),
            ({"range": "A2:A3"}, {"headers": ["区域标题"], "rows": [[7]]}),
            ({"range": "B3", "include_formulas": True}, {"formulas": {"B3": "=1+1"}}),
        ],
    )
    def test_excel_read_uses_same_projection_without_constructing_worker_tool(
        self, rest_client, monkeypatch, tmp_path, route_params, expected,
    ):
        from openpyxl import Workbook

        from src.tools.excel import excel_process_tool

        monkeypatch.setenv("HEAVY_TOOLS_STORAGE_ROOT", str(tmp_path / "shared"))
        shared = tmp_path / "shared"
        shared.mkdir()
        path = shared / "fixture.xlsx"
        workbook = Workbook()
        workbook.active.title = "首表"
        workbook.active["A1"] = "文档预览"
        target = workbook.create_sheet("活跃表")
        target["A2"] = "区域标题"
        target["A3"] = 7
        target["B3"] = "=1+1"
        workbook.active = target
        workbook.save(path)
        workbook.close()

        tool = excel_process_tool.ExcelProcessTool()
        pipeline = excel_process_tool.PipelineContext(file_paths=[str(path)])
        local = asyncio.run(tool._handle_read(pipeline, route_params))

        def fail_on_reconstruction():
            pytest.fail("重工具已经拿到文件绝对路径，不应再构造 ExcelProcessTool")

        monkeypatch.setattr(excel_process_tool, "ExcelProcessTool", fail_on_reconstruction)
        payload = {
            "tool": "excel_process",
            "handler": "read",
            "params": {"file_paths": [str(path)], "route_params": route_params},
        }
        remote = _post_execute(rest_client, payload)

        assert remote.status_code == 200
        assert remote.json() == {"success": True, "result": local}
        assert {key: local[key] for key in expected} == expected

        payload["params"]["file_paths"] = [str(tmp_path / "outside.xlsx")]
        assert _post_execute(rest_client, payload).status_code == 400

    def test_excel_read_duration_retains_original_http_seconds(self, rest_client, monkeypatch, tmp_path):
        from datetime import timedelta
        from openpyxl import Workbook

        monkeypatch.setenv("HEAVY_TOOLS_STORAGE_ROOT", str(tmp_path))
        path = tmp_path / "duration.xlsx"
        workbook = Workbook()
        workbook.active["A1"] = "时长"
        workbook.active["A2"] = timedelta(days=1, seconds=6)
        workbook.active["A2"].number_format = "[h]:mm:ss"
        workbook.save(path)
        workbook.close()

        response = _post_execute(rest_client, {"tool": "excel_process", "handler": "read",
                                 "params": {"file_paths": [str(path)], "route_params": {"range": "A1:A2"}}})

        assert response.status_code == 200
        assert response.json()["result"]["rows"] == [[86406.0]]

    def test_dispatch_thread_sees_tool_context(self, rest_client, monkeypatch):
        # run_in_executor 不传播 ContextVar；server 必须用 copy_context().run
        # 恢复，否则远程段拿不到租户身份、产物兜底落 _anonymous
        # （2026-11-16 tr_runner_93506544 事故根因）
        from src.tools.context import current_tool_execution_context

        def _probe(tool, handler, params, cancel_event=None):
            ctx = current_tool_execution_context()
            return {"success": True,
                    "tenant_id": ctx.tenant_id if ctx else None,
                    "user_id": ctx.user_id if ctx else None}

        monkeypatch.setattr(handlers, "dispatch", _probe)
        response = _post_execute(rest_client, {
            "tool": "excel_process", "handler": "read", "params": {},
            "context": {"tenant_id": "tenant_e9b2fab93a2f",
                        "user_id": "user_x"}})
        body = response.json()
        assert body["success"] is True
        assert body["result"]["tenant_id"] == "tenant_e9b2fab93a2f"
        assert body["result"]["user_id"] == "user_x"


class TestBusy:
    def test_busy_when_semaphore_full(self, monkeypatch):
        # 占满信号量后第二个请求应立即 429（不排队直接拒绝，§8）
        monkeypatch.setenv("AGENT_RUNNER_WEB_SERVICE_TOKEN", "tok")
        monkeypatch.setenv("HEAVY_TOOLS_CONCURRENCY", "1")
        server._semaphore = None
        server._jobs.clear()
        import time as _time
        monkeypatch.setattr(handlers, "dispatch",
                            lambda tool, handler, params, cancel_event=None:
                            (_time.sleep(0.4), {"success": True})[1])

        import httpx

        async def _run():
            transport = httpx.ASGITransport(app=server.app)
            results = {}
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                task_1 = asyncio.create_task(c.post(
                    "/internal/heavy-tools/execute", json={"tool": "excel_process"},
                    headers=AUTH))
                await asyncio.sleep(0.1)
                results["second"] = await c.post(
                    "/internal/heavy-tools/execute", json={"tool": "excel_process"},
                    headers=AUTH)
                results["first"] = await task_1
            return results

        try:
            results = asyncio.run(_run())
            assert results["first"].status_code == 200
            assert results["second"].status_code == 429
            body = results["second"].json()
            assert body["error_code"] == "busy"
            assert "稍后重试" in body["error"]
        finally:
            server._jobs.clear()

    def test_cancel_unknown_id_still_ok(self, rest_client):
        response = rest_client.post("/internal/heavy-tools/cancel",
                                    json={"tool_call_id": "nope"}, headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"success": True, "found": False}

    def test_replay_same_id_takes_over_instead_of_busy(self, monkeypatch):
        """§4.3 重放接管优先于 busy 快败：旧 job 执行中收到同 tool_call_id 重复
        提交，新请求不被 429 拒绝，而是协作取消旧 job 后排队接手（等待时长受
        旧 job 剩余超时约束，实际并发不超信号量上限）。"""
        monkeypatch.setenv("AGENT_RUNNER_WEB_SERVICE_TOKEN", "tok")
        monkeypatch.setenv("HEAVY_TOOLS_CONCURRENCY", "1")
        server._semaphore = None
        server._jobs.clear()
        import time as _time
        observed_events = []

        def _dispatch(tool, handler, params, cancel_event=None):
            # 旧 job 被同 id 新提交协作取消后，dispatch 入口检查点应感知取消；
            # 新 job 正常执行
            if cancel_event is not None and cancel_event.is_set():
                observed_events.append("cancelled")
                return {"success": False, "cancelled": True}
            observed_events.append("run")
            _time.sleep(0.4)
            return {"success": True}

        monkeypatch.setattr(handlers, "dispatch", _dispatch)
        import httpx

        async def _run():
            transport = httpx.ASGITransport(app=server.app)
            results = {}
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                payload = {"tool": "excel_process",
                           "context": {"tool_call_id": "replay_busy"}}
                task_1 = asyncio.create_task(c.post(
                    "/internal/heavy-tools/execute", json=payload, headers=AUTH))
                await asyncio.sleep(0.1)  # 旧 job 已取得信号量并进入执行
                results["replay"] = await c.post(
                    "/internal/heavy-tools/execute", json=payload, headers=AUTH)
                results["first"] = await task_1
            return results

        try:
            results = asyncio.run(_run())
            # 核心断言：重放请求不被 busy 429 拒绝，排队接手后成功执行
            assert results["replay"].status_code == 200
            assert results["replay"].json()["success"] is True
            # 旧请求也正常收尾（结果被新登记覆盖后按身份清理，不误删）
            assert results["first"].status_code == 200
            # 旧 job 与新 job 都真正跑过 dispatch（旧 job 已过入口检查点，
            # 协作取消标志只能影响其后续检查点——本 mock 无后续检查点）
            assert observed_events.count("run") == 2
            assert results["replay"].json()["result"] == {"success": True}
        finally:
            server._jobs.clear()


class TestDuplicateToolCallId:
    def test_duplicate_id_cancels_previous_registration(self, rest_client):
        entry_1 = server._register_job("call_dup")
        assert not entry_1["cancel_event"].is_set()
        server._register_job("call_dup")  # 恢复重放撞车：upsert + 旧 job 协作取消
        assert entry_1["cancel_event"].is_set()
        with server._jobs_lock:
            assert list(server._jobs.keys()) == ["call_dup"]
            # 登记条目必须是新 job 的对象：execute 收尾按身份 pop，
            # 旧 job 的 finally 不得误删新 job 的登记
            assert server._jobs["call_dup"] is not entry_1

    def test_late_finish_keeps_new_registration(self, rest_client):
        """旧 job 收尾（身份不匹配）不得移除新 job 的登记。"""
        entry_1 = server._register_job("call_race")
        entry_2 = server._register_job("call_race")
        server._unregister_job("call_race", entry_1)  # 旧 job 收尾
        with server._jobs_lock:
            assert server._jobs.get("call_race") is entry_2
        server._unregister_job("call_race", entry_2)  # 新 job 收尾
        with server._jobs_lock:
            assert "call_race" not in server._jobs


class TestJobTtl:
    def test_sweep_respects_per_job_ttl(self, monkeypatch):
        """合法长任务（如 paddleocr 900s）登记不因运行超过固定短 TTL 被误删。"""
        monkeypatch.setattr(server.config, "JOB_TTL_GRACE_SECONDS", 120)
        server._register_job("long_job", timeout_seconds=900)
        with server._jobs_lock:
            server._jobs["long_job"]["started_at"] -= 700  # 运行 700s < 900+120
        assert server._sweep_jobs() == 0
        with server._jobs_lock:
            server._jobs["long_job"]["started_at"] -= 400  # 累计 1100s > 1020
        assert server._sweep_jobs() == 1


class TestHandlersCancel:
    def test_dispatch_cancelled_event_short_circuits(self):
        event = threading.Event()
        event.set()
        result = handlers.dispatch("excel_process", "read", {}, cancel_event=event)
        assert result["success"] is False
        assert result["cancelled"] is True

    def test_dispatch_without_event_executes(self, monkeypatch):
        monkeypatch.setattr(handlers, "_excel_process",
                            lambda handler, params, cancel_event=None: {"success": True})
        result = handlers.dispatch("excel_process", "read", {})
        assert result == {"success": True}


class TestHandlersPathCollect:
    def test_collect_known_path_keys_only(self):
        paths = handlers.collect_request_paths(
            {"file_path": "/app/storage/a.pdf", "file_paths": ["/app/uploads/b.xlsx"],
             "template_file": None, "content": "/etc/自由文本不校验", "instruction": "x"},
            {"skill_workdir": "/app/storage/agent_runner/workspaces/ws1"})
        assert set(paths) == {"/app/storage/a.pdf", "/app/uploads/b.xlsx",
                              "/app/storage/agent_runner/workspaces/ws1"}

    def test_collect_route_params_nested_paths(self):
        """excel payload 的路径字段嵌在 route_params 内，必须同样纳入校验范围。"""
        paths = handlers.collect_request_paths(
            {"route_params": {"template_file": "/app/storage/t.xlsx",
                              "output_dir": "/app/storage/out",
                              "content": "/etc/自由文本不校验"}},
            {"skill_workdir": ""})
        assert set(paths) == {"/app/storage/t.xlsx", "/app/storage/out"}

    def test_route_params_nested_outside_path_rejected(self, rest_client):
        response = _post_execute(rest_client, {
            "tool": "excel_process",
            "params": {"route_params": {"template_file": "/etc/shadow"}}})
        assert response.status_code == 400
        assert "允许范围" in response.json()["error"]


def _occupy_async_holder():
    return _occupy_coroutine()


async def _occupy_coroutine():
    async with server._get_semaphore():
        await asyncio.sleep(0.3)
