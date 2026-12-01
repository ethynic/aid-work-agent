"""Opt-in real-model comparison through the signed-in Excel chat and download endpoints."""

import base64
import json
import os
import re
from datetime import date
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from time import monotonic
from uuid import uuid4

from fastapi.testclient import TestClient
from loguru import logger
from openpyxl import Workbook, load_workbook
from psycopg2.extras import Json

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT = REPO_ROOT / ".tmp/excel-service-acceptance/phase4"
PROMPT = "你是企业文档助手。处理用户本次业务资料。缺少必需信息时，请一次问清楚。成功后交付可下载的成品。"
GROUPS = {
    "heavy": ("excel-layout-clone", ["skill_execute", "cp"]),
    "light": ("excel-template-workflow", ["excel_process", "cp"]),
    "tool": (None, ["excel_process", "cp"]),
    "published": ("excel-template-workflow", ["excel_process", "cp"]),
}
APPROVAL = "按行政审批表模板制作一份新表。申请编号是000728，申请日期是2026-12-14，申请部门是必填项。审批意见留空。请保留模板格式并交付 Excel。"
APPROVAL_ANSWER = "申请部门填「北桥研发部」。其他要求不变，请完成并交付。"
TASKS = {
    "approval": (APPROVAL + "申请部门尚未提供，请先向我确认，收到答案再出文件。", APPROVAL_ANSWER),
    "inventory": (
        "按附件盘点表制成新表，保留原样式、两区标题、固定备注及差异公式。仓库区三条，材料甲账面10实盘11、材料乙账面10实盘12、材料丙账面10实盘13。门店区一条，材料丁账面8实盘10。交付可下载 Excel。",
        None,
    ),
    "summary": ("按附件运营汇总表生成新版。本期新增37、期初待处理8。保留汇总页跨表公式，交付可下载 Excel。", None),
    "quote-grow": ("按附件报价单生成新报价。明细仅三条，安装数量2单价500、调试数量1单价800、培训数量1单价600。保留行小计、合计与汇总页引用，交付可下载 Excel。", None),
    "quote-shrink": ("按附件报价单生成新报价。明细仅一条，项目名称「维护」，数量3，单价350。保留行小计、合计与汇总页引用，交付可下载 Excel。", None),
}


def worksheets(path):
    book = Workbook()
    sheet = book.active
    sheet.title = "审批"
    for address, value in {"A3": "申请编号", "B3": "000100", "C4": "申请日期", "D4": date(2024, 1, 2),
                           "A5": "申请部门", "B5": "演示部门", "A7": "审批意见", "B7": "样例文本"}.items():
        sheet[address] = value
    sheet.merge_cells("B5:C5")
    book.save(path / "approval.xlsx")

    book = Workbook()
    sheet = book.active
    sheet.title = "盘点"
    for title_row, title in ((4, "仓库区"), (10, "门店区")):
        sheet[f"A{title_row}"] = title
        for column, label in zip("ABCD", ("材料", "账面", "实盘", "差异")):
            sheet[f"{column}{title_row + 1}"] = label
        for row in (title_row + 2, title_row + 3):
            sheet[f"A{row}"], sheet[f"B{row}"], sheet[f"C{row}"] = f"样例{row}", 10, 11
            sheet[f"D{row}"] = f"=C{row}-B{row}"
    sheet["F9"] = "固定备注"
    book.save(path / "inventory.xlsx")

    book = Workbook()
    sheet = book.active
    sheet.title = "来源"
    sheet["A6"], sheet["B6"], sheet["A7"], sheet["B7"] = "本期新增", 5, "期初待处理", 6
    sheet = book.create_sheet("汇总")
    sheet["B4"], sheet["C4"] = "应处理总量", "=来源!B6+来源!B7"
    book.save(path / "summary.xlsx")

    book = Workbook()
    sheet = book.active
    sheet.title = "报价"
    sheet.append(["项目", "数量", "单价", "金额"])
    sheet.append(["样例服务甲", 2, 150, "=B2*C2"])
    sheet.append(["样例服务乙", 1, 250, "=B3*C3"])
    sheet.append(["合计", None, None, "=SUM(D2:D3)"])
    output = book.create_sheet("汇总")
    output["B2"], output["C2"] = "应付总计", "=报价!D4"
    book.save(path / "quote.xlsx")


def seed():
    from src.api.auth import generate_token
    from src.db.database import get_db_connection

    tag = uuid4().hex[:8]
    tenant = "tenant_excel_dialogue_" + tag
    user = "excel_dialogue_" + tag
    agents = {group: f"excel_dialogue_{group}_{tag}" for group in GROUPS}
    with get_db_connection() as db:
        db.execute("INSERT INTO tenants (tenant_id,company_name,tenant_code,credit_balance) VALUES (%s,%s,%s,100000)",
                   (tenant, "合成 Excel 对话验证", "X" + tag.upper()))
        db.execute("INSERT INTO users (user_id,tenant_id,username,role,status) VALUES (%s,%s,%s,'tenant_admin','active')",
                   (user, tenant, "合成测试员"))
        for group, agent in agents.items():
            skill, tools = GROUPS[group]
            db.execute("""INSERT INTO subagent_definitions
                          (agent_id,name,description,tools,skills,context,allow_delegation,enable_thinking)
                          VALUES (%s,'Excel 文档助手','使用工作簿处理业务资料',%s,%s,%s,false,false)""",
                       (agent, Json({"inherit": False, "allowed": tools}),
                        Json({"allowed": [skill] if skill else ["phase4-no-workbook-skill"]}),
                        Json({"max_iterations": 22})))
            db.execute("INSERT INTO subscriptions (subscription_id,tenant_id,subagent_type,status) VALUES (%s,%s,%s,'active')",
                       (f"sub_{agent}", tenant, agent))
            db.execute("""INSERT INTO prompt_registry (scope,scope_id,latest_version)
                          VALUES ('subagent',%s,1) RETURNING id""", (agent,))
            prompt_id = db.fetchone()["id"]
            db.execute("INSERT INTO prompt_versions (prompt_id,version,content) VALUES (%s,1,%s)", (prompt_id, PROMPT))
        db.commit()
    return tenant, user, agents, {"Authorization": "Bearer " + generate_token(user)}


def request(client, headers, method, path, **kwargs):
    response = client.request(method, path, headers=headers, **kwargs)
    if not response.is_success:
        raise AssertionError(f"{method} {path} returned {response.status_code}: {response.text[:600]}")
    return response


def publish_approval(client, headers, agent, template):
    data = {"fields": {"code": "000700", "date": "2026-12-15", "department": "合成试填部", "remarks": None}}
    upload = request(client, headers, "POST", f"/api/saas/tenant/subagent-templates/{agent}/upload",
                     data={"name": "行政审批表"}, files={"file": (template.name, template.read_bytes())}).json()["data"][-1]
    root = f"/api/saas/tenant/subagent-excel-templates/{agent}"
    bindings = {key: {"sheet": "审批", "cell": cell} for key, cell in
                {"code":"B3", "date":"D4", "department":"B5", "remarks":"B7"}.items()}
    fields = {key: {"type": "date" if key == "date" else "text", "required": key != "remarks"} for key in bindings}
    draft = request(client, headers, "POST", root, json={"title": "行政审批表", "file_id": upload["file_id"],
                    "field_contract": {"fields": fields}, "mapping": {"fields": bindings},
                    "labels": {"field:code": "申请编号", "field:date": "申请日期",
                               "field:department": "申请部门", "field:remarks": "审批意见"}}).json()["data"]
    key, revision = draft["template_key"], draft["revision"]
    base = f"{root}/{key}"
    trial = request(client, headers, "POST", base + "/trials", json={"revision": revision, "data": data}).json()["data"]
    request(client, headers, "POST", f"{base}/trials/{trial['id']}/confirm", json={"revision": revision})
    request(client, headers, "POST", base + "/publish", json={"revision": revision})
    return key


def formula_key(value):
    if not isinstance(value, str) or not value.startswith("="):
        return value
    # The fixture uses simple A1 references. A fully general Excel parser is the desktop check.
    key = value.replace("$", "").replace("'", "").upper()
    return re.sub(r"\b([A-Z]+[0-9]+):\1\b", r"\1", key)


def inspect_result(case, path):
    try:
        workbook = load_workbook(path)
        if case.startswith("approval"):
            ws = workbook["审批"]
            result = {"id": ws["B3"].value, "id_type": ws["B3"].data_type, "date": str(ws["D4"].value),
                      "department": ws["B5"].value, "remarks": ws["B7"].value, "merge": str(ws.merged_cells)}
            okay = (result["id"] == "000728" and result["id_type"] == "s" and isinstance(ws["D4"].value, date)
                    and result["date"].startswith("2026-12-14")
                    and result["department"] == "北桥研发部" and not result["remarks"] and "B5:C5" in result["merge"])
        elif case == "inventory":
            ws = workbook["盘点"]
            result = {"warehouse": [[ws[f"{col}{row}"].value for col in "ABCD"] for row in (6, 7, 8)],
                      "store": [ws[f"{col}13"].value for col in "ABCD"], "note": ws["F10"].value,
                      "store_title": ws["A11"].value, "last_row":ws.max_row}
            expected = [["材料甲", 10, 11, "=C6-B6"], ["材料乙", 10, 12, "=C7-B7"], ["材料丙", 10, 13, "=C8-B8"]]
            actual = [[*row[:3], formula_key(row[3])] for row in result["warehouse"]]
            store = [*result["store"][:3], formula_key(result["store"][3])]
            okay = (actual == expected and store == ["材料丁", 8, 10, "=C13-B13"] and result["note"] == "固定备注"
                    and result["store_title"] == "门店区" and result["last_row"] == 13)
        elif case == "summary":
            result = {"input": [workbook["来源"][cell].value for cell in ("B6","B7")], "formula": workbook["汇总"]["C4"].value}
            okay = result["input"] == [37, 8] and formula_key(result["formula"]) == "=来源!B6+来源!B7"
        else:
            expected = [["安装",2,500],["调试",1,800],["培训",1,600]] if case.endswith("grow") else [["维护",3,350]]
            end = 1 + len(expected)
            sheet = workbook["报价"]
            result = {"details": [[sheet[f"{col}{row}"].value for col in "ABC"] for row in range(2, end+1)],
                      "row_formulas": [sheet[f"D{row}"].value for row in range(2, end+1)],
                      "total": sheet[f"D{end+1}"].value, "summary": workbook["汇总"]["C2"].value}
            observed_formulas = [formula_key(value) for value in result["row_formulas"]]
            okay = (result["details"] == expected and observed_formulas == [f"=B{row}*C{row}" for row in range(2, end + 1)]
                    and formula_key(result["total"]) == formula_key(f"=SUM(D2:D{end})")
                    and formula_key(result["summary"]) == f"=报价!D{end + 1}")
        workbook.close()
        return {"correct": okay, "observed": result}
    except Exception as exc:
        return {"correct": False, "error": f"{type(exc).__name__}: {exc}"}


def conversation(client, headers, agent, group, case, turns, template, output):
    output.mkdir()
    source_hash = sha256(template.read_bytes()).hexdigest() if template else None
    files = []
    if template:
        info = request(client, headers, "POST", "/api/upload",
                       files={"file":(template.name, template.read_bytes())}).json()
        assert info["success"], info
        files = [{key: info[key] for key in ("file_id","name","mime_type")}
                 | {"type":"file", "content":base64.b64encode(template.read_bytes()).decode()}]
    observed = []
    session = None
    for index, message in enumerate(turns):
        if not message:
            continue
        start = monotonic()
        response = request(client, headers, "POST", "/api/chat/stream",
                           json={"message":message,"session_id":session,"subagent":agent,"files":files if index == 0 else []})
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        kickoff = next((event for event in events if event["type"] == "connected"), {})
        assert kickoff.get("agent_type") == "standalone", kickoff
        session = kickoff["session_id"]
        messages = [event for event in events if event["type"] in
                    {"tool_start","tool_result","response","error","clarification","model_usage","complete"}]
        cards = dedup_cards(events)
        observed.append({"message":message,"seconds":round(monotonic()-start,2),"events":messages,"files":cards})
        if index == 0 and cards:
            # A premature file is a failed missing-input scenario. Record rather than hide it.
            if len(turns)>1 and turns[1]:
                break
    cards = [item for turn in observed for item in turn["files"]]
    downloaded = []
    for index, item in enumerate(cards):
        url = item["download_url"]
        path = output / f"delivery-{index}.xlsx"
        response = client.get(url, headers=headers)
        result = {"file_name": item["file_name"], "download_status": response.status_code}
        if response.is_success:
            path.write_bytes(response.content)
            result.update(inspect_result(case, path))
        downloaded.append(result)
    upload_intact = True
    if files:
        original = client.get(f"/api/files/{files[0]['file_id']}/download", headers=headers)
        upload_intact = original.is_success and sha256(original.content).hexdigest() == source_hash
    result = {"group":group,"case":case,"source_intact":upload_intact and (
                  source_hash is None or source_hash == sha256(template.read_bytes()).hexdigest()),
              "turns":observed,"downloads":downloaded}
    (output / "trace.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str), encoding="utf-8")
    operation_names = [e.get("toolName") for turn in observed for e in turn["events"] if e["type"] == "tool_result"]
    print(group, case, len(observed), operation_names, downloaded, flush=True)
    return result


def dedup_cards(events):
    from src.core.agent_events import extract_downloadable_files

    return list({item["file_id"]:item for event in events for item in extract_downloadable_files(event)
                 if item["download_url"].startswith("/api/")}.values())


def prepare_dialogue_storage(output, monkeypatch):
    # Legacy template files and SKILL_TMP_DIR follow cwd. Modern attachments and
    # private delivery use the configured root. Keep both in this run's directory.
    output.mkdir(parents=True)
    monkeypatch.chdir(output)
    storage = output / "storage"
    monkeypatch.setenv("AGENT_RUNNER_STORAGE_ROOT", str(storage))
    pythonpath = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(REPO_ROOT), pythonpath))))

    from src.config.settings import settings
    monkeypatch.setattr(settings.saas, "tenant_skills_dir", str(storage / "tenants"))


def test_live_excel_dialogue(monkeypatch):
    from scripts.testing_db_guard import TestDatabaseSafetyError, prepare_pytest_environment

    if prepare_pytest_environment() is None:
        raise TestDatabaseSafetyError("TEST_DATABASE_CONFIGURATION_INVALID")
    tag = os.environ.get("EXCEL_DIALOGUE_RUN", uuid4().hex[:10])
    assert tag.replace("-", "").replace("_", "").isalnum()
    output = ROOT / tag
    prepare_dialogue_storage(output, monkeypatch)

    from src.db.database import get_postgres_pool, init_postgres_pool

    if get_postgres_pool() is None:
        init_postgres_pool()
    from src.main import app
    from src.config.settings import settings
    from src.llm.gateway import llm_gateway

    assert not settings.agent_runner.web_enabled, "This fixture exercises the ordinary authenticated SSE compatibility route"
    logger.remove()  # Evidence contains specified business and tool data only.
    sources = output / "sources"
    sources.mkdir()
    source_run = os.environ.get("EXCEL_DIALOGUE_SOURCE_RUN")
    if source_run:
        assert source_run.replace("-", "").replace("_", "").isalnum()
        for name in ("approval", "inventory", "summary", "quote"):
            copyfile(ROOT / source_run / "sources" / f"{name}.xlsx", sources / f"{name}.xlsx")
    else:
        worksheets(sources)
    tenant, user, agents, headers = seed()
    chosen_groups = os.environ.get("EXCEL_DIALOGUE_GROUPS", ",".join(GROUPS)).split(",")
    chosen_tasks = os.environ.get("EXCEL_DIALOGUE_CASES", ",".join(TASKS)).split(",")
    print("provider", llm_gateway.get_provider_name(), "model", llm_gateway.get_model_name(), flush=True)
    results = []
    with TestClient(app) as client:
        for group in chosen_groups:
            if group == "published":
                publish_approval(client, headers, agents[group], sources / "approval.xlsx")
                complete = APPROVAL.replace("申请部门是必填项。", "申请部门填「北桥研发部」。").replace("按行政审批表模板", "按本员工已发布的行政审批表用途")
                incomplete = TASKS["approval"][0].replace("按行政审批表模板", "按本员工已发布的行政审批表用途")
                for case, messages in (("approval-complete", [complete]), ("approval-followup", [incomplete, APPROVAL_ANSWER])):
                    results.append(conversation(client, headers, agents[group], group, case, messages, None, output / f"{group}-{case}"))
                continue
            for case in chosen_tasks:
                name = "quote" if case.startswith("quote") else case
                results.append(conversation(client, headers, agents[group], group, case, TASKS[case], sources / f"{name}.xlsx",
                                            output / f"{group}-{case}"))
    assert any(turn["events"] for result in results for turn in result["turns"])
    (output / "index.json").write_text(json.dumps({"provider":llm_gateway.get_provider_name(),"model":llm_gateway.get_model_name(),
        "cases":[{"group":r["group"],"case":r["case"],"source_intact":r["source_intact"],"downloads":r["downloads"]} for r in results]},
        ensure_ascii=False,indent=2),encoding="utf-8")
