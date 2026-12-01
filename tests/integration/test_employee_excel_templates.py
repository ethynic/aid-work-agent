"""Real PostgreSQL and workbook proofs for the digital employee Excel lifecycle."""

import asyncio
import json
from datetime import date, datetime
from io import BytesIO
from threading import Event

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from src.api import subagent_excel_template as api, subagent_template_file as assets
from src.core.agent_events import extract_downloadable_files
from src.db import excel_template_db as db
from src.saas.middleware import TenantContextMiddleware
from src.services.excel import employee_templates as service
from src.tools.context import ToolExecutionContext
from src.tools.excel.excel_process_tool import ExcelProcessTool
from src.tools.executor import ToolExecutor
from src.tools.registry import ToolRegistry

pytestmark = pytest.mark.integration
TENANT = "tenant_excel_workflow"
OTHER_TENANT = "tenant_excel_other"
EMPLOYEE = "excel_workflow_employee"
ADMIN = {"x-fixture-user": "excel_admin", "x-fixture-tenant": TENANT}
OWNER = {**ADMIN, "x-fixture-user": "excel_owner", "x-fixture-role": "user"}
PEER = {**OWNER, "x-fixture-user": "excel_peer"}
STRANGER = {**OWNER, "x-fixture-tenant": OTHER_TENANT}
ROUTE = f"/api/saas/tenant/subagent-excel-templates/{EMPLOYEE}"
ASSET_ROUTE = f"/api/saas/tenant/subagent-templates/{EMPLOYEE}"


@pytest.fixture
def excel_api(monkeypatch, tmp_path):
    def identity(request: Request):
        if user := request.headers.get("x-fixture-user"):
            return {"user_id": user, "tenant_id": request.headers["x-fixture-tenant"],
                    "role": request.headers.get("x-fixture-role", "tenant_admin")}
        raise HTTPException(401)

    def templates_dir(tenant):
        path = tmp_path / "templates" / tenant
        path.mkdir(parents=True, exist_ok=True)
        return path

    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(tmp_path / "store"))
    monkeypatch.setattr(api, "get_allowed_agent_ids_for_user",
                        lambda _user, **_: [EMPLOYEE])
    monkeypatch.setattr(assets, "get_current_tenant_id", lambda: TENANT)
    monkeypatch.setattr(assets, "templates_dir", templates_dir)
    monkeypatch.setattr(service, "templates_dir", templates_dir)
    app = FastAPI()
    app.add_middleware(TenantContextMiddleware)
    app.include_router(api.router)
    app.include_router(assets.router)
    app.dependency_overrides[api.require_admin] = identity
    monkeypatch.setattr(api, "require_admin", identity)
    with TestClient(app) as client:
        yield client


def _contents(workbook):
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def _request(client, method, path, *, headers=ADMIN, **kwargs):
    response = client.request(method, path, headers=headers, **kwargs)
    assert response.is_success, response.text
    return response.json()["data"]


def _upload(client, workbook, name):
    items = _request(client, "POST", ASSET_ROUTE + "/upload", data={"name": name},
                     files={"file": (name + ".xlsx", _contents(workbook))})
    return items[-1]["file_id"]


def _spec(kind, required=True):
    return {"type": kind, "required": required}


def _draft(client, file_id, fields, targets, tables=None, formula_review=None):
    return _request(client, "POST", ROUTE, json={
        "title": file_id, "file_id": file_id,
        "field_contract": {"fields": fields, "tables": {k: item[0] for k, item in (tables or {}).items()}},
        "mapping": {"fields": targets, "tables": {k: item[1] for k, item in (tables or {}).items()}},
        "labels": {"field:code": "申请编号"},
        "formula_review": formula_review,
    })


def _target(sheet, cell):
    return {"sheet": sheet, "cell": cell}


def _path(binding, action=""):
    return f"{ROUTE}/{binding['template_key']}" + ("/" + action if action else "")


def _trial(client, binding, data, checks=()):
    return _request(client, "POST", _path(binding, "trials"), json={
        "revision": binding["revision"], "data": data, "formula_checks": list(checks),
    })


def _accept(client, binding, artifact, measured=(), desktop=False):
    return _request(client, "POST", _path(binding, f"trials/{artifact['id']}/confirm"), json={
        "revision": binding["revision"], "measured": list(measured), "desktop_confirmed": desktop,
    })


def _publish(client, binding):
    return _request(client, "POST", _path(binding, "publish"), json={"revision": binding["revision"]})


def _download(client, artifact, identity=ADMIN, *, data_only=False):
    response = client.get(artifact["download_url"], headers=identity)
    assert response.is_success, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return load_workbook(BytesIO(response.content), data_only=data_only)


def _approval(coordinate):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "审批"
    sheet["A3"] = "申请编号"
    sheet[coordinate] = "样例"
    sheet["D4"] = date(2024, 1, 1)
    sheet.merge_cells("B5:C5")
    sheet["B5"] = "样例部门"
    sheet["B7"] = "样例意见"
    return workbook


def test_admin_trial_published_tool_private_download_and_inflight_switch(excel_api, monkeypatch):
    """Uploads, program readback, immutable in-flight version and both official callers use the real file."""
    client = excel_api
    initial = _upload(client, _approval("B3"), "审批原件")
    fields = {"code": _spec("text"), "day": _spec("date"), "dept": _spec("text"), "opinion": _spec("text", False)}
    mapping = {key: _target("审批", cell) for key, cell in
               {"code": "B3", "day": "D4", "dept": "B5", "opinion": "B7"}.items()}
    binding = _draft(client, initial, fields, mapping)

    assert client.get(ROUTE, headers=OWNER).status_code == 403
    assert _request(client, "GET", ROUTE, headers=STRANGER | {"x-fixture-role": "tenant_admin"}) == []
    assert client.delete(ASSET_ROUTE + "/" + initial, headers=ADMIN).status_code == 409
    assert client.post(_path(binding, "publish"), headers=ADMIN, json={"revision": binding["revision"]}).json()["detail"]["missing"] == ["baseline"]

    user_data = {"fields": {"code": "000812", "day": "2026-12-05", "dept": "虚构部门", "opinion": None}}
    rendered = _trial(client, binding, user_data)
    proof = {point["key"]: point for point in rendered["report"]["fields"]}
    assert proof["code"]["input"] == proof["code"]["value"] == "000812"
    assert proof["dept"]["cell"] == "B5"
    assert proof["day"]["type"] == "date"
    assert proof["opinion"]["value"] is None
    assert not rendered["report"]["requires_desktop"]
    book = _download(client, rendered)
    assert book["审批"]["D4"].value == datetime(2026, 12, 5)
    assert "B5:C5" in book["审批"].merged_cells
    assert book["审批"]["B7"].value is None
    _accept(client, binding, rendered)
    first = _publish(client, binding)
    assert _publish(client, binding)["active"]["version"] == first["active"]["version"] == 1

    from src.llm.gateway import llm_gateway

    async def forbid_llm(**_):
        pytest.fail("A published template must not call a model")

    monkeypatch.setattr(llm_gateway, "chat_no_thinking", forbid_llm)
    response = client.post(_path(first, "generate"), headers=OWNER, json={"data": {"fields": {}}})
    assert response.status_code == 400 and response.json()["detail"]["needs_data"]
    generated = _request(client, "POST", _path(first, "generate"), headers=OWNER,
                         json={"data": user_data, "output_name": "批准 812"})
    assert generated["version"] == 1
    assert client.get(generated["download_url"], headers=PEER).status_code == 404
    assert client.get(generated["download_url"], headers=STRANGER).status_code == 404
    assert client.post(generated["download_url"] + "_ticket", headers=PEER).status_code == 404
    ticket = client.post(generated["download_url"] + "_ticket", headers=OWNER).json()["ticket"]
    assert client.get(generated["download_url"], params={"ticket": ticket}).is_success
    assert client.get(generated["download_url"].replace("/download", "/preview"), params={"ticket": ticket}).status_code == 401

    registry = ToolRegistry()
    registry.register(ExcelProcessTool())
    executor = ToolExecutor(registry)
    execution_context = ToolExecutionContext(tenant_id=TENANT, user_id="excel_owner", instance_id=EMPLOYEE)
    args = {"template_key": first["template_key"], "data": user_data, "output_name": "批准 812"}
    tool = asyncio.run(executor.execute("excel_process", args, context=execution_context))
    cards = extract_downloadable_files({"type": "tool_result", "success": True, "result": tool})
    assert cards and tool["template_version"] == generated["version"]
    assert cards[0]["file_id"] != generated["id"]
    assert _download(client, tool, OWNER)["审批"]["B3"].value == _download(client, generated, OWNER)["审批"]["B3"].value
    foreign = execution_context.derive(tenant_id=OTHER_TENANT)
    assert asyncio.run(executor.execute("excel_process", args, context=foreign))["error_code"] == "template_not_configured"

    next_file = _upload(client, _approval("D3"), "审批新版")
    body = {"title": "审批新版", "file_id": next_file, "revision": first["revision"], "field_contract": {"fields": fields},
            "mapping": {"fields": {**mapping, "code": _target("审批", "D3")}}}
    draft = _request(client, "PUT", _path(first), json=body)
    from types import SimpleNamespace
    from src.core.agent_engine.contracts import AgentMode
    from src.services.agent_runner.runtime.prompt_sources import PromptSources
    prompts = PromptSources(
        mode=AgentMode.STANDALONE, subagent_config=SimpleNamespace(dir_name=EMPLOYEE, system_prompt="审批助手"),
        tenant_id=TENANT, skill_registry=None, style_manager=None, prompt_manager=None, tool_controls=None,
        subagent_registry=None, tools=lambda: [], available_subagents=lambda: [], usage_guides=lambda: "",
    )
    monkeypatch.setattr(prompts, "_build_base_system_prompt", lambda **kwargs: kwargs["subagent_constraint"])
    runtime_prompt = prompts._build_system_prompt()
    assert first["template_key"] in runtime_prompt and "缺项先补问" in runtime_prompt
    assert f'"title": "{first["active"]["title"]}"' in runtime_prompt
    assert '"title": "审批新版"' not in runtime_prompt and '"cell":' not in runtime_prompt
    assert client.put(_path(first), headers=ADMIN, json=body).status_code == 409
    assert client.post(_path(first, f"trials/{rendered['id']}/confirm"), headers=ADMIN,
                       json={"revision": first["revision"]}).status_code == 409
    _accept(client, draft, _trial(client, draft, user_data))

    captured = Event()
    resume = Event()
    renderer = service.fill_template_async
    async def pause_in_flight(*a, **kw):
        if kw.get("output_name") == "inflight.xlsx":
            captured.set()
            assert await asyncio.to_thread(resume.wait, 10)
        return await renderer(*a, **kw)
    monkeypatch.setattr(service, "fill_template_async", pause_in_flight)

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor() as pool:
        flight = pool.submit(_request, client, "POST", _path(first, "generate"), headers=OWNER,
                             json={"data": user_data, "output_name": "inflight.xlsx"})
        try:
            assert captured.wait(10)
            second = _publish(client, draft)
            assert second["previous"]["version"] == 1
            assert second["active"]["version"] == 2
            assert client.delete(ASSET_ROUTE + "/" + initial, headers=ADMIN).status_code == 409
        finally:
            resume.set()
        original = flight.result(timeout=10)
    assert original["version"] == 1
    assert _download(client, original, OWNER)["审批"]["B3"].value == "000812"
    changed = _request(client, "POST", _path(second, "generate"), headers=OWNER, json={"data": user_data})
    assert changed["version"] == 2
    assert _download(client, changed, OWNER)["审批"]["D3"].value == "000812"
    rolled = _request(client, "POST", _path(second, "rollback"),
                      json={"revision": second["revision"], "current_version": 2, "previous_version": 1})
    assert rolled["active"]["version"] == 1
    back = _request(client, "POST", _path(rolled, "generate"), headers=OWNER, json={"data": user_data})
    assert _download(client, back, OWNER)["审批"]["B3"].value == "000812"
    with db.get_db_connection() as conn:
        conn.execute("UPDATE excel_template_artifacts SET expires_at=NOW() WHERE id=%s AND tenant_id=%s", (back["id"], TENANT))
        conn.commit()
    assert client.get(back["download_url"], headers=OWNER).status_code == 404
    service.clean_expired(TENANT)
    assert not (service._private_root(TENANT, "artifacts") / back["id"]).exists()


def test_two_original_detail_areas_and_cross_sheet_numeric_approval(excel_api, monkeypatch):
    client = excel_api
    workbook = Workbook()
    detail = workbook.active
    detail.title = "盘点"
    workbook.create_sheet("汇总")["C4"] = "=SUM(盘点!D6:D7,盘点!D12:D13)"
    for row in (6, 7, 12, 13):
        detail[f"A{row}"] = "样例"
        detail[f"B{row}"] = 2
        detail[f"C{row}"] = 3
        detail[f"D{row}"] = f"=C{row}-B{row}"
    detail["F10"] = "固定备注"
    file_id = _upload(client, workbook, "仓库和门店")
    cols = {"item": _spec("text"), "book": _spec("integer"), "count": _spec("integer")}
    tables = {key: ({"columns": cols, "min_rows": 1, "max_rows": 3},
                    {"sheet": "盘点", "area": f"A{top}:D{top + 1}", "resize": "whole_rows",
                     "sample_rows": [top, top + 1], "columns": {"item": "A", "book": "B", "count": "C"},
                     "column_actions": {"D": "keep_formula"}})
              for key, top in {"store": 12, "warehouse": 6}.items()}
    binding = _draft(client, file_id, {}, {}, tables,
                     {"mode": "verify_results", "targets": [_target("汇总", "C4")]})
    expected_coverage = _request(client, "GET", _path(binding, "scenarios"), params={"revision": binding["revision"]})
    assert set(expected_coverage) == {"baseline", "warehouse:grow", "warehouse:shrink", "store:grow", "store:shrink"}

    def rows(prefix, count):
        return [{"item": f"{prefix}{n}", "book": 10, "count": n + 10} for n in range(1, count + 1)]

    check = _target("汇总", "C4") | {"expected": 7}
    one = {"tables": {"warehouse": rows("库", 3), "store": rows("店", 1)}}
    item = _trial(client, binding, one, [check])
    assert item["report"]["coverage"] == ["baseline", "store:shrink", "warehouse:grow"]
    assert item["report"]["formula_checks"][0]["actual_cell"] == "C4"
    result = _download(client, item)
    assert result["盘点"]["A13"].value == "店1"
    assert result["盘点"]["F11"].value == "固定备注"
    assert result["盘点"]["D8"].value == "=C8-B8"
    assert all(ref in result["汇总"]["C4"].value for ref in ("D6:D8", "D13:D13"))
    path = _path(binding, f"trials/{item['id']}/confirm")
    assert client.post(path, headers=ADMIN, json={"revision": binding["revision"], "measured": [7]}).json()["detail"]["error_code"] == "desktop_required"
    assert client.post(path, headers=ADMIN, json={"revision": binding["revision"], "measured": [6], "desktop_confirmed": True}).json()["detail"]["error_code"] == "formula_mismatch"
    _accept(client, binding, item, [7], True)
    assert client.post(_path(binding, "publish"), headers=ADMIN, json={"revision": binding["revision"]}).json()["detail"]["error_code"] == "trial_required"
    other = _trial(client, binding, {"tables": {"warehouse": rows("库", 1), "store": rows("店", 3)}}, [check])
    result = _download(client, other)
    assert result["盘点"]["A11"].value == "店1"
    assert result["盘点"]["F9"].value == "固定备注"
    _accept(client, binding, other, [7], True)
    active = _publish(client, binding)
    assert active["active"]["version"] == 1

    before = set(service._private_root(TENANT, "artifacts").iterdir())
    def fail_registration(*_):
        raise db.ExcelBindingError("registration_failed", "test failure", 503)
    monkeypatch.setattr(db, "register_artifact", fail_registration)
    assert client.post(_path(active, "generate"), headers=OWNER, json={"data": one}).status_code == 503
    assert set(service._private_root(TENANT, "artifacts").iterdir()) == before


def test_ai_candidates_without_evidence_cannot_change_a_revision_and_usage_tracks_actor(excel_api, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from src.llm.gateway import llm_gateway
    from src.services import session_record

    client = excel_api
    workbook = _approval("B3")
    workbook["审批"]["C6"] = "旧编号"
    file_id = _upload(client, workbook, "多个编号标签")
    fields = {"code": _spec("text"), "department": _spec("text")}
    targets = {"department": _target("审批", "B5")}
    binding = _draft(client, file_id, fields, targets)
    begun = Event()
    resume = Event()
    block = False
    charged = []

    async def fake_model(**kwargs):
        prompt = kwargs["messages"][-1]["content"]
        if "完全虚构" in prompt:
            content = {"baseline": {"fields": {"code": "S-0812", "department": "示例财务部"}}}
        else:
            if block:
                begun.set()
                assert await asyncio.to_thread(resume.wait, 10)
            content = {
                "fields": {"code": _target("审批", "B3"), "department": _target("审批", "C5")},
                "alternatives": {"fields": {"code": [_target("审批", "D6"), _target("审批", "XFD100")]}},
            }
        return {"content": json.dumps(content, ensure_ascii=False),
                "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100}}

    monkeypatch.setattr(llm_gateway, "chat_no_thinking", fake_model)
    record_usage = session_record.record_admin_llm_usage
    def meter(result, **actor):
        charged.append((result["usage"], actor))
        record_usage(result, **actor)
    monkeypatch.setattr(session_record, "record_admin_llm_usage", meter)
    body = {"revision": binding["revision"], "hint": "不同编号不要混填"}
    suggestion = _request(client, "POST", _path(binding, "suggest"), json=body)
    assert suggestion["fields"]["code"]["cell"] == "B3"
    assert "审批!A3" in suggestion["evidence"]["fields.code"]
    assert [item["binding"]["cell"] for item in suggestion["alternatives"]["fields"]["code"]] == ["D6"]
    assert "department" not in suggestion["fields"]
    assert any("department" in warning for warning in suggestion["warnings"])
    assert db.get_binding(TENANT, EMPLOYEE, binding["template_key"])["draft"]["mapping"]["fields"] == binding["draft"]["mapping"]["fields"]

    block = True
    with ThreadPoolExecutor() as pool:
        response = pool.submit(client.post, _path(binding, "suggest"), headers=ADMIN, json=body)
        try:
            assert begun.wait(10)
            updated = _request(client, "PUT", _path(binding), json={
                "revision": binding["revision"], "file_id": file_id, "title": "管理员实地核对",
                "field_contract": {"fields": fields}, "mapping": {"fields": {**targets, "code": _target("审批", "D6")}},
            })
        finally:
            resume.set()
        assert response.result(10).json()["detail"]["error_code"] == "draft_conflict"
    scenarios = _request(client, "POST", _path(updated, "trial-data"), json={"revision": updated["revision"]})
    assert scenarios["data"]["baseline"]["fields"]["code"] == "S-0812"
    report = _trial(client, updated, scenarios["data"]["baseline"])["report"]
    assert {(point["key"], point["cell"]) for point in report["fields"]} == {("code", "D6"), ("department", "B5")}
    assert [actor["source_label"] for _, actor in charged] == [
        "excel_template_mapping", "excel_template_mapping", "excel_template_trial_data",
    ]
    assert all(actor["tenant_id"] == TENANT and actor["user_id"] == "excel_admin" for _, actor in charged)
    with db.get_db_connection() as conn:
        conn.execute("""SELECT user_message, usage_breakdown FROM chat_records
                        WHERE tenant_id=%s AND user_id=%s AND source_type='admin_llm_ops' ORDER BY id""",
                     (TENANT, "excel_admin"))
        usage_rows = conn.fetchall()
    assert len(usage_rows) == 3
    assert all(row["usage_breakdown"]["chat"]["total_tokens"] == 100 for row in usage_rows)


def test_active_package_is_blocked_before_structural_parsing(excel_api, monkeypatch):
    from zipfile import ZipFile
    binary = BytesIO(_contents(_approval("B3")))
    with ZipFile(binary, "a") as archive:
        archive.writestr("xl/externalLinks/externalLink1.xml", b"<externalLink/>")
    item = _request(excel_api, "POST", ASSET_ROUTE + "/upload", data={"name": "表格"},
                    files={"file": ("active.xlsx", binary.getvalue())})[-1]
    async def forbidden_inspection(*args, **kwargs):
        pytest.fail("The private template editor must screen active content before parsing it")
    monkeypatch.setattr(service, "inspect_template_async", forbidden_inspection)
    response = excel_api.post(ROUTE, headers=ADMIN, json={"title": "表格", "file_id": item["file_id"]})
    assert response.status_code == 400 and response.json()["detail"]["error_code"] == "active_workbook_content"
    assert excel_api.get(ROUTE + "/source/" + item["file_id"], headers=ADMIN).status_code == 400


def test_cross_sheet_result_requires_saved_choice_and_independent_desktop_confirmation(excel_api):
    client = excel_api
    workbook = Workbook()
    workbook.active.title = "Input"
    workbook.active["B1"] = 1
    workbook.create_sheet("Summary")["D3"] = "=Input!B1*2"
    file_id = _upload(client, workbook, "Cross-sheet outcome")
    fields = {"units": _spec("integer")}
    targets = {"units": _target("Input", "B1")}
    draft = _draft(client, file_id, fields, targets)
    data = {"fields": {"units": 12}}
    check = _target("Summary", "D3")
    evidence = _trial(client, draft, data)
    report = evidence["report"]
    assert report["formula_status"] == "pending_recalculation"
    assert report["formula_review_status"] == "choice_required"
    assert report["formulas"] == [check | {"formula": "=Input!B1*2", "cache_status": "pending_recalculation",
                                           "reference_check": "matched"}]
    assert _download(client, evidence, data_only=True)["Summary"]["D3"].value is None
    response = client.post(_path(draft, f"trials/{evidence['id']}/confirm"), headers=ADMIN,
                           json={"revision": draft["revision"], "measured": [], "desktop_confirmed": False})
    assert response.status_code == 409 and response.json()["detail"]["error_code"] == "formula_review_required"
    response = client.post(_path(draft, "publish"), headers=ADMIN, json={"revision": draft["revision"]})
    assert response.status_code == 409 and response.json()["detail"]["error_code"] == "formula_review_required"

    def set_review(binding, mode, formula_targets):
        return _request(client, "PUT", _path(binding), json={
            "title": "Cross-sheet outcome", "file_id": file_id, "revision": binding["revision"],
            "field_contract": {"fields": fields}, "mapping": {"fields": targets},
            "formula_review": {"mode": mode, "targets": formula_targets},
        })

    unbound = set_review(draft, "verify_results", [])
    assert _trial(client, unbound, data)["report"]["formula_review_status"] == "targets_required"
    response = client.post(_path(unbound, "publish"), headers=ADMIN, json={"revision": unbound["revision"]})
    assert response.status_code == 409 and response.json()["detail"]["error_code"] == "formula_review_required"
    critical = set_review(unbound, "verify_results", [check])
    response = client.post(_path(critical, "trials"), headers=ADMIN, json={"revision": critical["revision"], "data": data})
    assert response.status_code == 400 and response.json()["detail"]["error_code"] == "formula_expectations_required"
    evidence = _trial(client, critical, data, [check | {"expected": 24}])
    assert evidence["report"]["requires_desktop"]
    assert evidence["report"]["formula_checks"][0]["reference_check"] == "matched"
    response = client.post(_path(critical, "publish"), headers=ADMIN, json={"revision": critical["revision"]})
    assert response.status_code == 409 and response.json()["detail"]["error_code"] == "trial_required"
    approval_path = _path(critical, f"trials/{evidence['id']}/confirm")
    for measured, checked, code in ((24, False, "desktop_required"), (23, True, "formula_mismatch")):
        response = client.post(approval_path, headers=ADMIN, json={"revision": critical["revision"],
                               "measured": [measured], "desktop_confirmed": checked})
        assert response.json()["detail"]["error_code"] == code
    _accept(client, critical, evidence, [24], True)
    assert _publish(client, critical)["active"]["formula_review"]["targets"] == [check]

    preserve = set_review(critical, "preserve", [])
    evidence = _trial(client, preserve, data)
    assert evidence["report"]["formula_review_status"] == "preserve"
    assert not evidence["report"]["requires_desktop"]
    _accept(client, preserve, evidence)
    assert _publish(client, preserve)["active"]["formula_review"]["mode"] == "preserve"


@pytest.mark.parametrize("sample_count, maximum, scenarios, coverage", [
    (2, 0, {"baseline": {"rows": 0}}, ["baseline", "rows:empty", "rows:shrink"]),
    (1, 0, {"baseline": {"rows": 0}}, ["baseline", "rows:empty"]),
    (1, 1, {"baseline": {"rows": 1}, "rows:empty": {"rows": 0}}, ["baseline", "rows:empty"]),
])
def test_zero_row_keep_blank_publishes_with_the_occupied_template_slots(excel_api, sample_count, maximum, scenarios, coverage):
    client = excel_api
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Detail"
    sheet["A1"] = "Item"
    for row in range(2, 2 + sample_count):
        sheet[f"A{row}"] = "Sample"
    sheet[f"A{2 + sample_count}"] = "Footer"
    file_id = _upload(client, workbook, "Zero row")
    table = ({"columns": {"item": _spec("text")}, "min_rows": 0, "max_rows": maximum},
             {"sheet": "Detail", "area": f"A2:A{1 + sample_count}", "resize": "whole_rows",
              "sample_rows": list(range(2, 2 + sample_count)), "columns": {"item": "A"}, "empty_rows": "keep_blank"})
    draft = _draft(client, file_id, {}, {}, {"rows": table})
    actual = _request(client, "GET", _path(draft, "scenarios"), params={"revision": draft["revision"]})
    assert actual == scenarios
    evidence = _trial(client, draft, {"tables": {"rows": []}})
    assert evidence["report"]["coverage"] == coverage
    assert evidence["report"]["table_row_counts"] == {"rows": 0}
    assert evidence["report"]["table_output_slots"] == {"rows": 1}
    output = _download(client, evidence)["Detail"]
    assert output["A2"].value is None and output["A3"].value == "Footer"
    _accept(client, draft, evidence)
    assert _publish(client, draft)["active"]["version"] == 1


def test_remote_handler_readback_matches_local_and_unavailable_does_not_render_locally(excel_api, monkeypatch):
    from src.config.settings import settings
    from src.services.heavy_tool_service import client as heavy_client, handlers

    client = excel_api
    workbook = _approval("B3")
    file_id = _upload(client, workbook, "远程试填")
    fields = {"code": _spec("text")}
    targets = {"code": _target("审批", "B3")}
    local = _draft(client, file_id, fields, targets)
    data = {"fields": {"code": "local-remote"}}
    local_artifact = _trial(client, local, data)
    calls = []

    async def actual_worker(*, tool, handler, params, context):
        calls.append(handler)
        assert context.tenant_id == TENANT
        assert params["template_file"].startswith(str(service._private_root(TENANT, "staging")))
        return await asyncio.to_thread(handlers.dispatch, tool, handler, params)

    monkeypatch.setenv("HEAVY_TOOLS_MODE", "remote")
    monkeypatch.setattr(settings.agent_runner, "heavy_tools", ["excel_process"])
    monkeypatch.setattr(heavy_client, "execute", actual_worker)
    remote = _draft(client, file_id, fields, targets)
    remote_artifact = _trial(client, remote, data)
    assert calls == ["inspect_template", "fill_template_render"]
    assert remote["draft"]["inspection"] == local["draft"]["inspection"]
    assert remote_artifact["report"] == local_artifact["report"]
    assert _download(client, remote_artifact)["审批"]["B3"].value == "local-remote"

    async def unavailable(**_):
        raise heavy_client.HeavyToolUnavailable("unavailable")
    monkeypatch.setattr(heavy_client, "execute", unavailable)
    response = client.post(_path(remote, "trials"), headers=ADMIN, json={"revision": remote["revision"], "data": data})
    assert response.status_code == 503 and response.json()["detail"]["error_code"] == "processor_unavailable"

    async def busy(**_):
        raise heavy_client.HeavyToolBusy()
    monkeypatch.setattr(heavy_client, "execute", busy)
    response = client.post(_path(remote, "trials"), headers=ADMIN, json={"revision": remote["revision"], "data": data})
    assert response.status_code == 503 and response.json()["detail"]["error_code"] == "processor_busy"
