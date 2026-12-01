"""显式模板从已注册执行器进入现有重工具和 cp 交付。"""

import asyncio
import json
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from openpyxl import Workbook, load_workbook

from src.config.settings import settings
from src.services.excel import inspect_template
from src.services.heavy_tool_service import client, handlers, server
from src.tools.context import ToolExecutionContext
from src.tools.excel.excel_process_tool import ExcelProcessTool
from src.tools.executor import ToolExecutor
from src.tools.file.cp_tool import CpTool
from src.tools.registry import ToolRegistry


@pytest.fixture
def call(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path))
    workspace = tmp_path / "tenant-workspace"
    workspace.mkdir()
    fixture = workspace / "approval.xlsx"
    workbook = Workbook()
    workbook.active.title = "审批"
    workbook.active["B3"] = "样例编号"
    workbook.active["C5"] = True
    workbook.save(fixture)
    workbook.close()

    registry = ToolRegistry()
    registry.register(ExcelProcessTool())
    registry.register(CpTool())
    context = ToolExecutionContext(tenant_id="t_excel", user_id="user", session_id="session",
                                   channel="chat", tool_call_id="mapped-fill", skill_workdir=str(workspace))
    args = {
        "file_paths": [str(fixture)],
        "mapping": {
            "template_sha256": sha256(fixture.read_bytes()).hexdigest(),
            "fields": {"code": {"sheet": "审批", "cell": "B3"}, "ok": {"sheet": "审批", "cell": "C5"}},
        },
        "field_contract": {"fields": {"code": {"type": "text", "required": True}, "ok": {"type": "boolean"}}},
        "data": {"fields": {"code": "000100", "ok": False}},
        "output_name": "审批结果.xlsx",
    }
    return registry, ToolExecutor(registry), context, fixture, args


@pytest.mark.asyncio
@pytest.mark.parametrize("remote", [False, True])
async def test_executor_mapped_template_keeps_model_and_delivery_boundaries(call, monkeypatch, tmp_path, remote):
    registry, executor, context, fixture, args = call
    tool = registry.get_tool("excel_process")
    monkeypatch.setenv("HEAVY_TOOLS_MODE", "remote" if remote else "local")
    monkeypatch.setattr(settings.agent_runner, "heavy_tools", ["excel_process"])

    async def unexpected_model(*args, **kwargs):
        pytest.fail("显式映射不得进入原模型路由")

    monkeypatch.setattr(tool, "_resolve_task", unexpected_model)
    definitions = registry.get_tool_definitions()
    schema = next(item for item in definitions if item["name"] == "excel_process")
    names = set(schema["input_schema"]["properties"])
    assert {"template_file_id", "template_key", "mapping", "field_contract", "inspect_template"} <= names

    dispatched = []
    original_dispatch = handlers.dispatch

    def observe_dispatch(tool, handler, params, cancel_event=None):
        dispatched.append((tool, handler, params))
        return original_dispatch(tool, handler, params, cancel_event)

    monkeypatch.setattr(handlers, "dispatch", observe_dispatch)
    if remote:
        monkeypatch.setenv("AGENT_RUNNER_WEB_SERVICE_TOKEN", "test-token")
        monkeypatch.setenv("HEAVY_TOOLS_STORAGE_ROOT", str(tmp_path))
        monkeypatch.setattr(server, "_semaphore", asyncio.Semaphore(1))
        transport = httpx.ASGITransport(app=server.app)
        real_client = httpx.AsyncClient
        monkeypatch.setattr(client.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))

    inspection = await executor.execute(
        "excel_process", {"file_paths": [str(fixture)], "inspect_template": True}, context=context
    )
    assert inspection == inspect_template(str(fixture))
    assert dispatched == ([("excel_process", "inspect_template", {"template_file": str(fixture)})] if remote else [])
    incomplete = await executor.execute("excel_process", {**args, "data": {"fields": {}}}, context=context)
    assert incomplete["error_code"] == "missing_data"
    assert incomplete["field_path"] == "data.fields.code"
    result = await executor.execute("excel_process", args, context=context)
    assert result["success"], result
    assert result["file_name"] == "审批结果.xlsx"
    assert result["formula_status"] == "none"

    product = Path(result["file_path"])
    assert product.is_relative_to(tmp_path / "tenants" / "t_excel" / "conversation")
    workbook = load_workbook(product)
    assert workbook.active["B3"].value == "000100"
    assert workbook.active["C5"].value is False
    workbook.close()
    assert sha256(fixture.read_bytes()).hexdigest() == inspection["template_sha256"]

    from src.services.files import download_registry

    registered = []
    monkeypatch.setattr(download_registry, "register_download_metadata",
                        lambda path, **metadata: registered.append((path, metadata)))
    delivery = await executor.execute("cp", {"source_file_path": str(product)}, context=context)
    assert delivery.get("success", True), delivery
    assert delivery["download_url"] == f"/api/files/{delivery['file_id']}/download"
    assert registered[0][1]["display_name"] == "审批结果.xlsx"
    assert Path(delivery["file_path"]).read_bytes() == product.read_bytes()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,message", [(429, "重工具服务繁忙，请稍后重试"), (503, "处理未完成，请稍后重试")])
async def test_remote_inspection_does_not_parse_in_light_process_on_service_failure(
    call, monkeypatch, tmp_path, status, message,
):
    from src.services.excel import template

    _, executor, context, fixture, _ = call
    monkeypatch.setenv("HEAVY_TOOLS_MODE", "remote")
    monkeypatch.setattr(settings.agent_runner, "heavy_tools", ["excel_process"])
    monkeypatch.setenv("AGENT_RUNNER_WEB_SERVICE_TOKEN", "test-token")
    monkeypatch.setenv("HEAVY_TOOLS_STORAGE_ROOT", str(tmp_path))

    def forbidden_parse(*args, **kwargs):
        pytest.fail("远程检查失败后轻端不能解析 Excel")

    monkeypatch.setattr(template, "inspect_template", forbidden_parse)
    if status == 429:
        monkeypatch.setattr(server, "_semaphore", asyncio.Semaphore(0))
        transport = httpx.ASGITransport(app=server.app)
    else:
        def unavailable(request):
            assert request.url.path == "/internal/heavy-tools/execute"
            assert json.loads(request.content)["handler"] == "inspect_template"
            return httpx.Response(status)

        transport = httpx.MockTransport(unavailable)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(client.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))

    result = await executor.execute(
        "excel_process", {"file_paths": [str(fixture)], "inspect_template": True}, context=context
    )

    assert result == {"success": False, "error": message}


@pytest.mark.asyncio
async def test_scope_denial_and_exclusive_sources_fail_before_model_or_render(call, monkeypatch, tmp_path):
    _, executor, context, fixture, args = call
    other = tmp_path / "other-user.xlsx"
    other.write_bytes(fixture.read_bytes())
    output = await executor.execute("excel_process", {**args, "file_paths": [str(other)]}, context=context)
    assert output["error_code"] == "template_not_accessible"

    from src.services.files import session_file_checkout

    record = tmp_path / "tenants" / "t_excel" / "conversation" / "file_business.xlsx"
    record.parent.mkdir(parents=True)
    record.write_bytes(fixture.read_bytes())
    file_id = record.stem
    monkeypatch.setattr(session_file_checkout, "verify_session_file_ownership",
                        lambda value, **kwargs: kwargs["session_id"] == "session" and value == file_id)
    monkeypatch.setattr(session_file_checkout, "resolve_tenant_file_record",
                        lambda value, tenant_id: {"path": str(record)} if value == file_id and tenant_id == "t_excel" else None)
    file_args = {**args, "file_paths": None, "template_file_id": file_id}
    result = await executor.execute("excel_process", file_args, context=context)
    assert result["success"], result
    result = await executor.execute("excel_process", file_args, context=context.derive(session_id="other"))
    assert result["error_code"] == "template_not_accessible"
    result = await executor.execute("excel_process", {**args, "template_file_id": file_id}, context=context)
    assert result["error_code"] == "invalid_template_source"

    result = await executor.execute("excel_process", {"template_key": "sales", "data": args["data"]}, context=context)
    assert result["error_code"] == "template_not_configured"
    result = await executor.execute("excel_process", {**args, "template_key": "sales"}, context=context)
    assert result["error_code"] == "invalid_template_source"


@pytest.mark.parametrize("handler", ["fill_template_render", "inspect_template"])
def test_worker_template_operations_respect_existing_precancel(call, handler):
    import threading

    _, _, _, fixture, args = call
    event = threading.Event()
    event.set()
    params = {"template_file": str(fixture)}
    if handler == "fill_template_render":
        params.update(mapping=args["mapping"], data=args["data"])
    result = handlers.dispatch("excel_process", handler, params, cancel_event=event)
    assert result["cancelled"] is True
