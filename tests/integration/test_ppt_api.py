"""Acceptance through the mounted PPT and upload routes with real file ownership."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


@pytest.fixture
def users(tmp_path, monkeypatch):
    from src.api.auth import generate_token
    from src.core import storage
    from src.db.database import get_db_connection
    from src.db.models import UserDB
    from src.saas.db.tenant_db import TenantDB

    monkeypatch.setattr(storage, "configured_storage_root", lambda: tmp_path)
    tenants = []
    accounts = []
    try:
        for _ in range(2):
            code = f"PPT{uuid4().hex[:9]}"
            tenants.append(TenantDB.create(code, code, tenant_type="test")["tenant_id"])
        for tenant in (tenants[0], tenants[0], tenants[1]):
            user = UserDB.create(username=f"ppt_{uuid4().hex[:12]}", role="user", tenant_id=tenant)
            accounts.append((tenant, user["user_id"], {"Authorization": f"Bearer {generate_token(user['user_id'])}"}))
        yield accounts
    finally:
        with get_db_connection() as db:
            db.execute("DELETE FROM chat_records WHERE tenant_id = ANY(%s)", (tenants,))
            db.execute("DELETE FROM file_assets WHERE tenant_id = ANY(%s)", (tenants,))
            db.execute("DELETE FROM users WHERE tenant_id = ANY(%s)", (tenants,))
            db.execute("DELETE FROM tenants WHERE tenant_id = ANY(%s)", (tenants,))


@pytest.fixture
async def client():
    from src.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as test_client:
        yield test_client


def source_deck():
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.title.text = "Original text"
    blob = BytesIO()
    deck.save(blob)
    return blob.getvalue()


async def upload(client, headers, name, data, mime):
    response = await client.post("/api/upload", headers=headers, files={"file": (name, data, mime)})
    assert response.status_code == 200, response.text
    assert response.json()["success"], response.text
    return response.json()["file_id"]


async def test_ppt_needs_login_and_validates_operations(client, users):
    body = {"operation": "analyze_template", "template": "file_missing"}
    response = await client.post("/api/ppt/process", json=body)
    assert response.status_code == 401, response.text
    response = await client.post("/api/ppt/process", headers=users[0][2], json={"operation": "edit"})
    assert response.status_code == 422, response.text
    response = await client.post("/api/ppt/process", headers=users[0][2], json=body)
    assert response.status_code == 404, response.text
    invalid = await upload(client, users[0][2], "broken.pptx", b"invalid ZIP", PPTX)
    response = await client.post("/api/ppt/process", headers=users[0][2], json={**body, "template": invalid})
    assert response.status_code == 422, response.text


async def test_ppt_owned_upload_edit_and_download(client, users):
    owner, same_tenant, other_tenant = [record[2] for record in users]
    source = await upload(client, owner, "template.pptx", source_deck(), PPTX)
    analyze = {"operation": "analyze_template", "template": source}
    analysis = await client.post("/api/ppt/process", headers=owner, json=analyze)
    assert analysis.status_code == 200, analysis.text
    assert analysis.json()["details"]["analysis"]["slides"][0]["index"] == 0
    for headers in (same_tenant, other_tenant):
        denied = await client.post("/api/ppt/process", headers=headers, json=analyze)
        assert denied.status_code == 404, denied.text

    edit = {
        "operation": "edit", "source": source, "output_name": "修改稿",
        "ops": [{"op": "replace_text", "find": "Original text", "replace": "Updated text"}],
    }
    first, second = await asyncio.gather(*(
        client.post("/api/ppt/process", headers=owner, json=edit) for _ in range(2)
    ))
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    artifact = first.json()["artifacts"][0]
    assert artifact["file_id"] != second.json()["artifacts"][0]["file_id"]
    assert artifact["name"] == "修改稿.pptx"
    download = await client.get(artifact["download_url"], headers=owner)
    assert download.status_code == 200
    assert "filename*=utf-8" in download.headers["content-disposition"]
    assert Presentation(BytesIO(download.content)).slides[0].shapes.title.text == "Updated text"
    original = await client.get(f"/api/files/{source}/download", headers=owner)
    assert Presentation(BytesIO(original.content)).slides[0].shapes.title.text == "Original text"
    assert (await client.get(artifact["download_url"])).status_code == 401
    ticket_url = artifact["download_url"] + "_ticket"
    assert (await client.post(ticket_url)).status_code == 401
    for headers in (same_tenant, other_tenant):
        assert (await client.get(artifact["download_url"], headers=headers)).status_code == 404
        assert (await client.post(ticket_url, headers=headers)).status_code == 404
    issued = await client.post(ticket_url, headers=owner)
    assert issued.status_code == 200
    params = {"ticket": issued.json()["ticket"]}
    by_ticket = await client.get(artifact["download_url"], params=params)
    assert by_ticket.status_code == 200 and by_ticket.content == download.content
    other_url = second.json()["artifacts"][0]["download_url"]
    assert (await client.get(other_url, params=params)).status_code == 401
    from src.services.files.asset_store import get_owned_file_asset

    stored = get_owned_file_asset(artifact["file_id"], *users[0][:2])
    for headers in ({}, owner, same_tenant):
        for key in (artifact["file_id"], Path(stored["path"]).name):
            for tail in ("", "/download"):
                response = await client.get(f"/api/files/{key}{tail}", headers=headers)
                assert response.status_code == 404


def image_bytes(color="#224466"):
    data = BytesIO()
    Image.new("RGB", (180, 140), color).save(data, "PNG")
    return data.getvalue()


def slide_parts(deck):
    return [[(shape.shape_type, shape.text if shape.has_text_frame else None,
              shape.image.blob if shape.shape_type == MSO_SHAPE_TYPE.PICTURE else None,
              [item.get("val") for item in shape._element.xpath(".//a:srgbClr")])
             for shape in slide.shapes] for slide in deck.slides]


@pytest.fixture
def no_model(monkeypatch):
    from src.llm.gateway import llm_gateway

    calls = []

    async def unexpected(**kwargs):
        calls.append(kwargs)
        raise AssertionError("Structured PPT must not call the model")

    monkeypatch.setattr(llm_gateway, "chat", unexpected)
    yield
    assert not calls


async def test_structured_vi_matches_tool_and_scopes_nested_images(client, users, no_model, tmp_path, monkeypatch):
    from src.tools.ppt import PptProcessTool

    owner, same_tenant = users[0][2], users[1][2]
    good_image = image_bytes()
    owned_id = await upload(client, owner, "owned.png", good_image, "image/png")
    foreign_id = await upload(client, same_tenant, "private.png", image_bytes("#aa0000"), "image/png")
    image_path = tmp_path / "owned.png"
    image_path.write_bytes(good_image)
    operation = {"operation": "generate_vi", "brand": "#14395F", "preview": True, "slides": [
        {"role": "cover", "title": "经营复盘"},
        {"role": "image", "title": "证据页", "image": owned_id},
        {"role": "image_grid", "title": "原生图组", "images": [
            {"src": owned_id, "caption": "业务资料"}, owned_id,
        ]},
    ]}
    denied = {**operation, "slides": [{"role": "image_grid", "title": "素材", "images": [owned_id, {"src": foreign_id}]}]}
    assert (await client.post("/api/ppt/process", headers=owner, json=denied)).status_code == 404
    denied["slides"][0]["images"][1]["src"] = "/app/storage/forbidden.png"
    assert (await client.post("/api/ppt/process", headers=owner, json=denied)).status_code == 422
    response = await client.post("/api/ppt/process", headers=owner, json=operation)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["slide_count"] == 3
    assert result["details"]["vi_summary"]["brand"] == "#14395F"
    assert str(tmp_path) not in response.text
    assert [item["role"] for item in result["artifacts"]] == ["primary", "preview", "preview", "preview"]
    comparisons = json.loads(json.dumps(operation).replace(owned_id, str(image_path)))
    monkeypatch.setattr(PptProcessTool, "_get_output_dir", lambda self: tmp_path)
    tool_deck = await PptProcessTool().execute(**comparisons)
    assert tool_deck["success"], tool_deck
    api_deck = await client.get(result["artifacts"][0]["download_url"], headers=owner)
    assert api_deck.status_code == 200
    assert slide_parts(Presentation(BytesIO(api_deck.content))) == slide_parts(Presentation(tool_deck["file_path"]))
    preview = result["artifacts"][1]["download_url"]
    assert (await client.get(preview, headers=same_tenant)).status_code == 404
    assert (await client.get(preview, headers=owner)).content.startswith(b"\x89PNG")

    edit = {"operation": "edit", "source": result["artifacts"][0]["file_id"], "ops": [
        {"op": "add_slide", "page": {"role": "image", "title": "补充", "image": foreign_id}},
    ]}
    assert (await client.post("/api/ppt/process", headers=owner, json=edit)).status_code == 404
    edit["ops"][0]["page"]["image"] = owned_id
    response = await client.post("/api/ppt/process", headers=owner, json=edit)
    assert response.status_code == 200, response.text
    assert response.json()["slide_count"] == 4


async def test_fill_and_legacy_spec_are_deterministic_and_scoped(client, users, no_model):
    owner, same_tenant = users[0][2], users[1][2]
    source = await upload(client, owner, "template.pptx", source_deck(), PPTX)
    request = {"operation": "fill_template", "template": source, "deck_spec": {"slides": [
        {"mode": "copy", "template_slide_index": 0, "replacements": {"Original text": "Filled text"}},
    ]}}
    response = await client.post("/api/ppt/process", headers=owner, json=request)
    assert response.status_code == 200, response.text
    download = await client.get(response.json()["artifacts"][0]["download_url"], headers=owner)
    assert Presentation(BytesIO(download.content)).slides[0].shapes.title.text == "Filled text"

    owned_id = await upload(client, owner, "owned.png", image_bytes(), "image/png")
    foreign_id = await upload(client, same_tenant, "private.png", image_bytes("#990000"), "image/png")
    rect = {"x": 1, "y": 1, "w": 2, "h": 1}
    request = {"operation": "generate", "content_type": "slide_deck_spec", "content": {
        "title": "规格页", "slides": [{"id": "one", "nodes": [
            {**rect, "type": "text", "text": "原生内容"},
            {**rect, "x": 5, "type": "raster", "path": foreign_id},
        ]}],
    }}
    assert (await client.post("/api/ppt/process", headers=owner, json=request)).status_code == 404
    request["content"]["slides"][0]["nodes"][1]["path"] = owned_id
    invalid = await client.post("/api/ppt/process", headers=owner, json={**request, "file_paths": [source]})
    assert invalid.status_code == 422
    response = await client.post("/api/ppt/process", headers=owner, json=request)
    assert response.status_code == 200, response.text
    download = await client.get(response.json()["artifacts"][0]["download_url"], headers=owner)
    slide = Presentation(BytesIO(download.content)).slides[0]
    assert any(shape.has_text_frame and "原生内容" in shape.text for shape in slide.shapes)
    assert any(shape.shape_type == MSO_SHAPE_TYPE.PICTURE for shape in slide.shapes)


HTML = """<!doctype html><html><head><style>
html, body { margin:0; width:100%; height:100%; }
section.slide { position:relative; width:100vw; height:100vh; background:#f7f8fa; }
h1 { position:absolute; left:40px; top:20px; margin:0; font:700 40px Arial; color:#123456; }
</style></head><body><section class="slide"><h1>Editable title</h1></section></body></html>"""


async def test_html_both_downloads_two_rendered_decks_or_rolls_back_delivery(client, users, no_model, tmp_path, monkeypatch):
    from src.api import ppt
    from src.core.storage import normalize_tenant_id
    from src.db.database import get_db_connection

    tenant, _, owner = users[0]
    body = {"content_type": "html", "content": HTML, "export_mode": "both", "output_name": "演示"}
    monkeypatch.setenv("PPT_ENABLE_HTML_EXPORT", "false")
    failed = await client.post("/api/ppt/process", headers=owner, json=body)
    assert failed.status_code == 503
    monkeypatch.setenv("PPT_ENABLE_HTML_EXPORT", "true")
    response = await client.post("/api/ppt/process", headers=owner, json=body)
    assert response.status_code == 200, response.text
    artifacts = response.json()["artifacts"]
    assert [artifact["role"] for artifact in artifacts] == ["editable", "high_fidelity"]
    downloads = [await client.get(item["download_url"], headers=owner) for item in artifacts]
    assert all(item.status_code == 200 for item in downloads)
    editable, fidelity = [Presentation(BytesIO(item.content)).slides[0] for item in downloads]
    assert any(shape.has_text_frame and shape.text == "Editable title" for shape in editable.shapes)
    assert any(shape.shape_type == MSO_SHAPE_TYPE.PICTURE for shape in fidelity.shapes)
    storage = tmp_path / "tenants" / normalize_tenant_id(tenant)
    export = storage / "export" / "ppt_api"
    prior = set(export.rglob("*.pptx"))
    insert = ppt.insert_owned_file_assets

    def fail_second(assets, **owner_args):
        assert len(assets) == 2
        # The second INSERT violates the PK, so the first must roll back as well.
        insert([assets[0], {**assets[1], "file_id": assets[0]["file_id"]}], **owner_args)

    monkeypatch.setattr(ppt, "insert_owned_file_assets", fail_second)
    failed = await client.post("/api/ppt/process", headers=owner, json=body)
    assert failed.status_code == 503
    assert failed.json()["detail"]["code"] == "delivery_unavailable"
    assert set(export.rglob("*.pptx")) == prior
    assert not list((storage / "temp" / "ppt_api").iterdir())
    with get_db_connection() as db:
        db.execute("SELECT file_id FROM file_assets WHERE tenant_id=%s AND source='ppt_api'", (tenant,))
        assert {row["file_id"] for row in db.fetchall()} == {item["file_id"] for item in artifacts}



@pytest.fixture
def provider_transport(monkeypatch, tmp_path):
    from src.llm import gateway, llm_call_logger
    from src.llm.providers import qwen

    model = "qwen3.8-flash"
    monkeypatch.setattr(gateway, "llm_gateway", gateway.LLMGateway(
        provider_name="qwen", model_codes={"qwen": model}, use_failover=False,
    ))
    monkeypatch.setattr(llm_call_logger, "_LOG_DIR", tmp_path / "llm")

    def install(handle):
        def intercept(request):
            assert request.url.path.endswith("/chat/completions")
            payload = json.loads(request.content)
            assert payload["model"] == model
            return httpx.Response(200, json=handle(payload))

        transport = httpx.MockTransport(intercept)
        monkeypatch.setattr(qwen, "httpx", SimpleNamespace(
            AsyncClient=lambda **kwargs: httpx.AsyncClient(transport=transport, **kwargs),
            HTTPStatusError=httpx.HTTPStatusError,
        ))
        return model

    return install


def credit_tenant(tenant):
    from src.core.cache_utils import invalidate_tenant_cache
    from src.db.database import get_db_connection

    with get_db_connection() as db:
        db.execute("UPDATE tenants SET credit_balance=1000 WHERE tenant_id=%s", (tenant,))
        db.commit()
    invalidate_tenant_cache(tenant)


async def test_model_uses_actual_provider_model_and_bills_http_owner(client, users, provider_transport):
    from src.db.database import get_db_connection

    tenant, user, headers = users[0]
    calls = []

    def provider_call(payload):
        prompt = json.dumps(payload["messages"][-1]["content"])
        calls.append((prompt, payload.get("enable_thinking")))
        plan = json.dumps({"title": "Practical guide", "slides": [
            {"layout": "cover", "title": "Practical guide", "subtitle": "For team leads"},
            {"layout": "bullets", "title": "Start with risks", "points": ["Read the source"]},
        ]})
        # A valid provider reply may use null when thought produced no final content.
        content = None if len(calls) == 3 else plan
        return {
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 200000, "completion_tokens": 25000, "total_tokens": 225000},
        }

    model = provider_transport(provider_call)
    credit_tenant(tenant)
    responses = []
    for content in ("Quarterly risk workshop", "# Quarterly risk workshop\n- Ask for the source",
                    "Quarterly risk workshop, retry planning"):
        responses.append(await client.post("/api/ppt/process", headers=headers, json={"content": content}))
    assert all(response.status_code == 200 for response in responses), [response.text for response in responses]
    assert [response.json()["mode"] for response in responses] == [
        "topic_to_pptx", "outline_to_pptx", "topic_to_pptx",
    ]
    assert len(calls) == 4 and all("Quarterly risk workshop" in prompt for prompt, _ in calls)
    assert calls[-1][1] is False
    with get_db_connection() as db:
        db.execute("""SELECT session_id, tenant_id, user_id, model, provider,
                      prompt_tokens, completion_tokens, credit_cost
                      FROM chat_records WHERE tenant_id=%s AND source_type='ppt_api'""", (tenant,))
        rows = db.fetchall()
        assert len(rows) == 4 and len({row["session_id"] for row in rows}) == 3
        for row in rows:
            assert (row["tenant_id"], row["user_id"], row["model"], row["provider"]) == (tenant, user, model, "qwen")
            assert (row["prompt_tokens"], row["completion_tokens"]) == (200000, 25000)
            assert row["credit_cost"] > 0
        db.execute("SELECT credit_balance FROM tenants WHERE tenant_id=%s", (tenant,))
        assert float(db.fetchone()["credit_balance"]) == pytest.approx(1000 - sum(float(row["credit_cost"]) for row in rows))


async def test_missing_provider_usage_and_empty_credit_stop_model_delivery(client, users, provider_transport):
    from src.db.database import get_db_connection

    tenant, _, headers = users[0]
    calls = []

    def provider_call(payload):
        calls.append(1)
        return {"choices": [{"message": {"content": '{"title":"Draft","slides":[{"layout":"cover","title":"Draft"}]}'}}],
                # Normalized completion defaults to zero, but the provider omitted it.
                "usage": {"prompt_tokens": 200000, "total_tokens": 200000}}

    provider_transport(provider_call)
    request = {"content": "Model-backed outline"}
    denied = await client.post("/api/ppt/process", headers=headers, json=request)
    assert denied.status_code == 403 and denied.json()["code"] == "NO_CREDIT"
    assert calls == []
    credit_tenant(tenant)
    unavailable = await client.post("/api/ppt/process", headers=headers, json=request)
    assert unavailable.status_code == 503
    assert unavailable.json()["artifacts"] == []
    assert calls == [1]
    with get_db_connection() as db:
        db.execute("SELECT 1 FROM chat_records WHERE tenant_id=%s AND source_type='ppt_api'", (tenant,))
        assert db.fetchone() is None


async def test_paid_text_attachments_reach_the_model_without_losing_chinese(client, users, provider_transport):
    tenant, _, headers = users[0]
    calls = []
    text = "# 渠道季度经营复盘\n- 华南区负责核对回款"
    plan = {"title": "季度经营复盘", "slides": [
        {"layout": "cover", "title": "季度经营复盘", "subtitle": "汇报材料"},
    ]}

    def provider_call(payload):
        calls.append(json.dumps(payload["messages"][-1]["content"], ensure_ascii=False))
        return {"choices": [{"message": {"content": json.dumps(plan, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 100}}

    provider_transport(provider_call)
    credit_tenant(tenant)
    for encoding in ("gbk", "utf-16"):
        file_id = await upload(client, headers, "材料.txt", text.encode(encoding), "text/plain")
        response = await client.post("/api/ppt/process", headers=headers, json={"file_paths": [file_id]})
        assert response.status_code == 200, response.text
        assert response.json()["mode"] == "outline_to_pptx"
    assert len(calls) == 2
    assert all("华南区负责核对回款" in call for call in calls)


async def test_invalid_paid_inputs_are_rejected_before_the_provider_and_debit(client, users, provider_transport):
    from src.db.database import get_db_connection

    tenant, _, headers = users[0]
    calls = []

    def provider_call(payload):
        calls.append(payload)
        return {"choices": [{"message": {"content": '{"title":"Draft","slides":[{"layout":"cover","title":"Draft"}]}'}}],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 100}}

    provider_transport(provider_call)
    broken = await upload(client, headers, "损坏模板.pptx", b"this is not a PPTX package", PPTX)
    template_request = {"content": "季度复盘", "file_paths": [broken]}
    invalid_without_credit = await client.post("/api/ppt/process", headers=headers, json=template_request)
    assert invalid_without_credit.status_code == 422
    credit_tenant(tenant)

    broken_xml = BytesIO()
    with ZipFile(BytesIO(source_deck())) as good, ZipFile(broken_xml, "w") as bad:
        for name in good.namelist():
            bad.writestr(name, b"<unclosed" if name == "ppt/presentation.xml" else good.read(name))
    invalid_xml = await upload(client, headers, "XML损坏模板.pptx", broken_xml.getvalue(), PPTX)
    invalid_text = await upload(client, headers, "损坏材料.txt", b"\xff\x00\x01", "text/plain")
    empty_text = await upload(client, headers, "空白材料.txt", b" \t\n", "text/plain")
    responses = [
        await client.post("/api/ppt/process", headers=headers, json=template_request),
        await client.post("/api/ppt/process", headers=headers, json={**template_request, "file_paths": [invalid_xml]}),
        await client.post("/api/ppt/process", headers=headers, json={"file_paths": [invalid_text]}),
        await client.post("/api/ppt/process", headers=headers, json={"file_paths": [empty_text]}),
    ]
    assert all(response.status_code == 422 for response in responses), [response.text for response in responses]
    assert [response.json()["code"] for response in responses] == [
        "invalid_template", "invalid_template", "invalid_text_attachment", "invalid_text_attachment",
    ]
    assert calls == []
    with get_db_connection() as db:
        db.execute("SELECT 1 FROM chat_records WHERE tenant_id=%s AND source_type='ppt_api'", (tenant,))
        assert db.fetchone() is None
        db.execute("SELECT credit_balance FROM tenants WHERE tenant_id=%s", (tenant,))
        assert float(db.fetchone()["credit_balance"]) == 1000


async def test_paid_auto_template_reuses_the_analysis_for_real_rendering(client, users, provider_transport, monkeypatch):
    from src.services.ppt.template_analyzer import TemplateAnalyzer

    tenant, _, headers = users[0]
    order = []
    analyze = TemplateAnalyzer.analyze

    def record_analysis(self, *args, **kwargs):
        order.append("audit")
        return analyze(self, *args, **kwargs)

    def provider_call(payload):
        order.append("model")
        plan = {"title": "Quarterly review", "slides": [
            {"layout": "cover", "title": "Quarterly review", "subtitle": "Verified results"},
        ]}
        return {"choices": [{"message": {"content": json.dumps(plan)}}],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 100}}

    monkeypatch.setattr(TemplateAnalyzer, "analyze", record_analysis)
    provider_transport(provider_call)
    credit_tenant(tenant)
    file_id = await upload(client, headers, "template.pptx", source_deck(), PPTX)
    response = await client.post("/api/ppt/process", headers=headers, json={
        "content": "Quarterly review", "file_paths": [file_id],
    })
    assert response.status_code == 200, response.text
    assert order == ["audit", "model"]
    artifact = response.json()["artifacts"][0]
    download = await client.get(artifact["download_url"], headers=headers)
    assert download.status_code == 200
    assert Presentation(BytesIO(download.content)).slides[0].shapes.title.text == "Quarterly review"
