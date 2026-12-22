import csv
import asyncio
import json
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from src.services.association_batch_enrichment import (
    AssociationBatchEnricher,
    parse_association_input,
    write_enrichment_workbook,
)
from src.services.association_enrichment_providers import ProjectAssociationProviders
from src.services.association_profile_extractor import PROFILE_FIELDS


pytestmark = pytest.mark.unit


class _SearchStub:
    def __init__(self, responses):
        self.responses = list(responses)
        self.keywords = []

    async def execute(self, *, keyword, **_kwargs):
        self.keywords.append(keyword)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class _GatewayStub:
    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0

    async def chat(self, **_kwargs):
        self.calls += 1
        return {"content": self.contents.pop(0)}


def test_text_csv_and_excel_inputs_produce_one_ordered_deduplicated_list(tmp_path):
    csv_path = tmp_path / "input.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["协会名称", "备注"])
        writer.writerow(["中国日用玻璃协会", "重复"])
        writer.writerow(["中国缝制机械协会", "新增"])

    assert parse_association_input(
        text_values=["中国日用玻璃协会，中国  日用玻璃协会"],
        input_path=csv_path,
    ) == ["中国日用玻璃协会", "中国缝制机械协会"]

    xlsx_path = tmp_path / "input.xlsx"
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.append(["单位名称"])
    worksheet.append(["中国物资再生协会"])
    workbook.save(xlsx_path)
    assert parse_association_input(input_path=xlsx_path) == ["中国物资再生协会"]


def test_input_without_association_column_fails_loud(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("姓名\n张三\n", encoding="utf-8")
    with pytest.raises(ValueError, match="INPUT_ASSOCIATION_COLUMN_NOT_FOUND"):
        parse_association_input(input_path=path)


def test_empty_and_corrupt_input_files_fail_loud(tmp_path):
    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="INPUT_ASSOCIATION_LIST_EMPTY"):
        parse_association_input(input_path=empty_csv)

    corrupt_xlsx = tmp_path / "corrupt.xlsx"
    corrupt_xlsx.write_bytes(b"not an xlsx archive")
    with pytest.raises(Exception):
        parse_association_input(input_path=corrupt_xlsx)


@pytest.mark.asyncio
async def test_batch_falls_back_from_https_to_http_and_then_enriches_wechat():
    attempts = []

    async def resolve(_name):
        return "https://legacy.example.org/"

    async def collect(url, headless, **kwargs):
        attempts.append((url, headless))
        if url.startswith("https://"):
            raise ConnectionError("old site")
        return {
            "secretary_general_name": "王秘书",
            "official_website": url,
        }

    async def fallback(_name):
        raise AssertionError("official HTTP fallback succeeded")

    async def wechat(association, person, role):
        assert (association, person, role) == ("测试协会", "王秘书", "秘书长")
        return "18612345678"

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        headless=False,
    )
    row = await enricher.enrich_one("测试协会")

    assert attempts == [
        ("https://legacy.example.org/", False),
        ("http://legacy.example.org/", False),
    ]
    assert row.values["secretary_general_mobile"] == "18612345678"
    assert row.processing_status == "partial"
    assert "profile:member_director_not_found" in row.errors


@pytest.mark.asyncio
async def test_one_failed_association_does_not_stop_later_associations():
    async def resolve(name):
        if name == "坏协会":
            raise RuntimeError("resolver down")
        return None

    async def collect(_url, _headless, **kwargs):
        raise AssertionError("no official URL")

    async def fallback(name):
        if name == "坏协会":
            raise RuntimeError("search down")
        return {"address": "北京市"}

    async def wechat(_association, _person, _role):
        return None

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )
    rows = await enricher.enrich_many(["坏协会", "好协会"])

    assert [row.association_name for row in rows] == ["坏协会", "好协会"]
    assert rows[0].processing_status == "failed"
    assert rows[1].values["address"] == "北京市"


@pytest.mark.asyncio
async def test_cleanup_failure_keeps_verified_mobile_and_stops_batch():
    from src.services.association_batch_enrichment import WechatRpaError

    calls = []

    async def resolve(_name):
        return "https://association.example.cn/"

    async def collect(_url, _headless, **kwargs):
        return {
            "secretary_general_name": "陈戟",
        }

    async def fallback(_name):
        raise AssertionError("official collection succeeded")

    async def wechat(_association, person, _role):
        calls.append(person)
        if person == "陈戟":
            raise WechatRpaError(
                "PLUGIN_CLOSE_TIMEOUT",
                stage="cleanup",
                session_fatal=True,
                recovered_mobile="18512345678",
            )
        return "18612345678"

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )

    rows = await enricher.enrich_many(["测试协会", "不得继续协会"])

    assert calls == ["陈戟"]
    assert rows.aborted is True
    assert rows.abort_error_code == "PLUGIN_CLOSE_TIMEOUT"
    assert rows.abort_reason == "session_error"
    assert [row.association_name for row in rows] == ["测试协会", "不得继续协会"]
    assert rows[0].values["secretary_general_mobile"] == "18512345678"
    assert "wechat:秘书长" in rows[0].sources
    assert any(
        error == "wechat:秘书长:PLUGIN_CLOSE_TIMEOUT:cleanup"
        for error in rows[0].errors
    )
    # 未开始的协会必须以 aborted 占位行存在（errors 带错误码），不能凭空消失
    assert rows[1].processing_status == "aborted"
    assert rows[1].errors == ["aborted:PLUGIN_CLOSE_TIMEOUT"]


@pytest.mark.asyncio
async def test_nonfatal_wechat_failure_allows_next_person():
    calls = []

    async def resolve(_name):
        return "https://example.cn"

    async def collect(_url, _headless, **kwargs):
        return {
            "secretary_general_name": "秘书长乙",
            "member_director_name": "会员丙",
            "office_director_name": "办公室丁",
        }

    async def fallback(_name):
        return {}

    async def wechat(_association, person, _role):
        calls.append(person)
        if person == "秘书长乙":
            raise RuntimeError("CARD_LOCATE_FAILED")
        return None

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )

    await enricher.enrich_one("测试协会")

    assert calls == ["秘书长乙", "会员丙", "办公室丁"]


@pytest.mark.asyncio
async def test_last_association_session_failure_is_explicitly_aborted():
    from src.services.association_batch_enrichment import WechatRpaError

    async def resolve(_name):
        return "https://example.cn"

    async def collect(_url, _headless, **kwargs):
        return {"secretary_general_name": "秘书甲"}

    async def fallback(_name):
        return {}

    async def wechat(association, _person, _role):
        if association == "最后协会":
            raise WechatRpaError(
                "SESSION_CLEANUP_FAILED",
                stage="cleanup",
                session_fatal=True,
            )
        return None

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )

    rows = await enricher.enrich_many(["正常协会", "最后协会"])

    assert len(rows) == 2
    assert rows.aborted is True
    assert rows.abort_error_code == "SESSION_CLEANUP_FAILED"
    assert rows.abort_reason == "session_error"
    # 中止发生在最后一家：不产生多余占位行
    assert [row.association_name for row in rows] == ["正常协会", "最后协会"]


@pytest.mark.asyncio
async def test_session_abort_records_remaining_associations_as_aborted(tmp_path):
    """会话级错误中止：剩余协会全部记为 aborted 占位行（partial jsonl 和
    Excel 都有），abort_reason 标 session_error，已完成行保持原状态。

    真机教训：第 33 家 FOREGROUND_LOST 中止后，剩余 17 家在事件和 Excel
    里都不存在，GUI 收到 complete 把输入框清空，未处理名单凭空消失。
    """
    from src.services.association_batch_enrichment import WechatRpaError

    final_reports = []

    class _Reporter:
        def __call__(self, _message):
            pass

        def report_final(self, association, status):
            final_reports.append((association, status))

    async def resolve(_name):
        return "https://example.cn"

    async def collect(_url, _headless, **kwargs):
        return {"secretary_general_name": "秘书甲"}

    async def fallback(_name):
        return {"address": "北京市"}

    async def wechat(association, _person, _role):
        if association == "中断协会":
            raise WechatRpaError(
                "FOREGROUND_LOST",
                stage="chord",
                session_fatal=True,
            )
        return "18612345678"

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        progress_reporter=_Reporter(),
    )
    partial_path = tmp_path / "result.xlsx.partial.jsonl"

    rows = await enricher.enrich_many(
        ["前协会", "中断协会", "后协会一", "后协会二"],
        partial_path=partial_path,
    )

    assert rows.aborted is True
    assert rows.abort_error_code == "FOREGROUND_LOST"
    assert rows.abort_reason == "session_error"
    assert [row.association_name for row in rows] == [
        "前协会", "中断协会", "后协会一", "后协会二",
    ]
    # 已完成行保持原有状态与数据
    assert rows[0].processing_status == "partial"
    assert rows[0].values["secretary_general_mobile"] == "18612345678"
    assert rows[1].processing_status == "partial"
    # 剩余协会都是 aborted 占位行，errors 带中止错误码
    assert rows[2].processing_status == "aborted"
    assert rows[2].errors == ["aborted:FOREGROUND_LOST"]
    assert rows[3].processing_status == "aborted"
    assert rows[3].errors == ["aborted:FOREGROUND_LOST"]
    # 占位行不触发 report_final（与 stopped 行一致，只上报真实处理过的行）
    assert [name for name, _status in final_reports] == ["前协会", "中断协会"]
    # partial jsonl 每行都落盘（含 aborted 占位行）
    lines = partial_path.read_text(encoding="utf-8").strip().splitlines()
    assert [json.loads(line)["processing_status"] for line in lines] == [
        "partial", "partial", "aborted", "aborted",
    ]
    # Excel 同样包含 aborted 占位行
    output = write_enrichment_workbook(rows, tmp_path / "result.xlsx")
    workbook = load_workbook(output, data_only=True)
    try:
        worksheet = workbook.active
        table_rows = list(worksheet.iter_rows(values_only=True))
        header = list(table_rows[0])
        status_column = header.index("处理状态")
        statuses = [row[status_column] for row in table_rows[1:]]
    finally:
        workbook.close()
    assert statuses == ["partial", "partial", "aborted", "aborted"]


def test_excel_contains_business_and_audit_columns_but_error_is_redacted(tmp_path):
    from src.services.association_batch_enrichment import AssociationEnrichmentRow

    row = AssociationEnrichmentRow(
        association_name="测试协会",
        processing_status="partial",
        errors=[
            "provider returned 18612345678",
            "office phone 010-12345678转801",
        ],
        processed_at="2026-07-29T00:00:00+00:00",
    )
    row.values["secretary_general_mobile"] = "18612345678"
    path = write_enrichment_workbook([row], tmp_path / "result.xlsx")
    workbook = load_workbook(path, data_only=True)
    try:
        worksheet = workbook.active
        headers = [cell.value for cell in worksheet[1]]
        values = dict(zip(headers, [cell.value for cell in worksheet[2]]))
    finally:
        workbook.close()

    # 表头输出中文标签（3 个目标联系角色列，表头为「联系电话」）。
    from src.services.association_batch_enrichment import _EXCEL_HEADERS
    assert headers == [label for label, _ in _EXCEL_HEADERS]
    assert "秘书长\n联系电话" in headers
    assert "会员服务负责人\n联系电话" in headers
    assert "办公室/综合办负责人\n联系电话" in headers
    assert values["秘书长\n联系电话"] == "18612345678"
    # 未命中的联系角色列存在且为空
    assert "会员服务负责人\n姓名" in values
    assert values["会员服务负责人\n姓名"] is None
    # 错误摘要中手机与座机（含分机）都被脱敏（error_summary 仅内部记录，不进 Excel）
    error_summary = row.as_excel_row()["error_summary"]
    assert "18612345678" not in error_summary
    assert "186****5678" in error_summary
    assert "010-12345678" not in error_summary
    assert "010-****5678" in error_summary


def test_excel_headers_use_contact_phone_labels():
    from src.services.association_batch_enrichment import _EXCEL_HEADERS

    labels = [label for label, _field in _EXCEL_HEADERS]
    assert "秘书长\n手机" not in labels
    assert "会员服务负责人\n手机" not in labels
    assert "办公室/综合办负责人\n手机" not in labels
    assert labels.count("秘书长\n联系电话") == 1
    assert labels.count("会员服务负责人\n联系电话") == 1
    assert labels.count("办公室/综合办负责人\n联系电话") == 1


def test_excel_treats_external_formula_prefixes_as_text(tmp_path):
    from src.services.association_batch_enrichment import AssociationEnrichmentRow

    row = AssociationEnrichmentRow(
        association_name="=HYPERLINK(\"https://evil.invalid\")",
        processing_status="partial",
        sources=["+cmd"],
        errors=["@payload"],
        processed_at="-1",
    )
    row.values["address"] = "=1+1"
    path = write_enrichment_workbook([row], tmp_path / "safe.xlsx")
    workbook = load_workbook(path, data_only=False)
    try:
        worksheet = workbook.active
        headers = [cell.value for cell in worksheet[1]]
        cells = dict(zip(headers, [cell.value for cell in worksheet[2]]))
        types = dict(zip(headers, [cell.data_type for cell in worksheet[2]]))
    finally:
        workbook.close()

    for header_name in (
        "客户名称",
        "单位地址",
        "处理时间",
    ):
        assert cells[header_name].startswith("'")
        assert types[header_name] == "s"


def test_web_fallback_accepts_model_values_without_verbatim_quote_check():
    """删除逐字校验后，fallback 路径只做 schema/类型/手机号禁止校验；
    模型给出的 value 一律接受，不再要求 value 逐字出现在 quote 中。"""
    parsed = {
        name: {"value": None, "evidence_quote": None, "source_url": None}
        for name in PROFILE_FIELDS
    }
    parsed["secretary_general_name"] = {
        "value": "潘华",
        "evidence_quote": "秘书长：潘  华",
        "source_url": "https://example.org/profile",
    }
    result = ProjectAssociationProviders._validate_fallback_evidence(
        parsed,
        [{
            "url": "https://example.org/profile",
            "title": "协会简介",
            "content": "第九届理事会秘书长：潘  华",
        }],
    )
    assert result["secretary_general_name"] == "潘华"

    parsed["secretary_general_name"]["value"] = "虚构姓名"
    rejected = []
    result = ProjectAssociationProviders._validate_fallback_evidence(
        parsed,
        [{
            "url": "https://example.org/profile",
            "title": "协会简介",
            "content": "第九届理事会秘书长：潘  华",
        }],
        rejected,
    )
    assert result["secretary_general_name"] == "虚构姓名"
    assert rejected == []


@pytest.mark.asyncio
async def test_timed_out_child_process_is_killed_and_reaped():
    class HangingProcess:
        def __init__(self):
            self.killed = False
            self.waited = False

        async def communicate(self):
            await asyncio.Event().wait()

        def kill(self):
            self.killed = True

        async def wait(self):
            self.waited = True

    process = HangingProcess()
    with pytest.raises(RuntimeError, match="CHILD_TIMEOUT"):
        await ProjectAssociationProviders._communicate_with_timeout(
            process,
            timeout_seconds=0.001,
            error_code="CHILD_TIMEOUT",
        )
    assert process.killed is True
    assert process.waited is True


@pytest.mark.asyncio
async def test_timed_out_child_preserves_code_when_it_exits_before_kill():
    class ExitedProcess:
        def __init__(self):
            self.waited = False

        async def communicate(self):
            await asyncio.Event().wait()

        def kill(self):
            raise ProcessLookupError

        async def wait(self):
            self.waited = True

    process = ExitedProcess()
    with pytest.raises(RuntimeError, match="WECHAT_RPA_TIMEOUT"):
        await ProjectAssociationProviders._communicate_with_timeout(
            process,
            timeout_seconds=0.001,
            error_code="WECHAT_RPA_TIMEOUT",
        )
    assert process.waited is True


@pytest.mark.asyncio
async def test_wechat_audit_failure_does_not_discard_found_mobile(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        def __init__(self, stdout):
            self.returncode = 0
            self._stdout = stdout

        async def communicate(self):
            return self._stdout, b""

    processes = iter(
        [
            CompletedProcess(
                json.dumps(
                    {
                        "ok": True,
                        "session_closed": True,
                        "status": "found",
                        "artifact_ref": "artifact.dpapi",
                    }
                ).encode("utf-8")
            ),
            CompletedProcess(
                json.dumps(
                    {"matched": True, "mobile": "13912345678"}
                ).encode("utf-8")
            ),
        ]
    )

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    providers = ProjectAssociationProviders(repository_root=tmp_path)

    async def broken_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(providers, "_audit_wechat_artifact", broken_audit)
    monkeypatch.setattr(
        providers,
        "_validated_wechat_artifact_path",
        lambda _ref: tmp_path / "artifact.dpapi",
    )

    assert (
        await providers.wechat_mobile("测试协会", "张三", "会长")
        == "13912345678"
    )


@pytest.mark.asyncio
async def test_wechat_mobile_retries_when_souyisou_empty(monkeypatch, tmp_path):
    """搜一搜结果为空（inconclusive：没读到列表）时重发组合键重搜一次；第二轮搜到 → 返回手机号。

    业务意图：用户要「搜一搜空才重试，有结果不重试」。inconclusive = 搜一搜没读到列表
    （焦点丢失/没加载），该重试；not_found = 有列表但没匹配手机号，算成功不重试。
    """
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        def __init__(self, stdout):
            self.returncode = 0
            self._stdout = stdout

        async def communicate(self):
            return self._stdout, b""

    processes = iter([
        # 第一轮 collect：没搜到 → 触发重试
        CompletedProcess(
            json.dumps({"ok": True, "session_closed": True, "status": "inconclusive", "checked": 0}).encode("utf-8")
        ),
        # 第二轮 collect：搜到
        CompletedProcess(
            json.dumps({
                "ok": True, "session_closed": True, "status": "found",
                "artifact_ref": "artifact.dpapi",
            }).encode("utf-8")
        ),
        # extract-mobile.ps1
        CompletedProcess(
            json.dumps({"matched": True, "mobile": "13912345678"}).encode("utf-8")
        ),
    ])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    async def noop(*_args, **_kwargs):
        return None

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(providers, "_audit_wechat_artifact", noop)
    monkeypatch.setattr(
        providers,
        "_validated_wechat_artifact_path",
        lambda _ref: tmp_path / "artifact.dpapi",
    )

    assert await providers.wechat_mobile("测试协会", "张三", "会长") == "13912345678"


@pytest.mark.asyncio
async def test_wechat_mobile_returns_none_after_retry_exhausted(monkeypatch, tmp_path):
    """两轮搜一搜都为空（inconclusive）→ 返回 None（重试一次仍空，不无限重试）。"""
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        def __init__(self, stdout):
            self.returncode = 0
            self._stdout = stdout

        async def communicate(self):
            return self._stdout, b""

    processes = iter([
        CompletedProcess(
            json.dumps({"ok": True, "session_closed": True, "status": "inconclusive", "checked": 0}).encode("utf-8")
        ),
        CompletedProcess(
            json.dumps({"ok": True, "session_closed": True, "status": "inconclusive", "checked": 0}).encode("utf-8")
        ),
    ])

    async def fake_subprocess(*_args, **_kwargs):
        return next(processes)

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)

    assert await providers.wechat_mobile("测试协会", "张三", "会长") is None


@pytest.mark.asyncio
async def test_wechat_mobile_no_retry_when_not_found(monkeypatch, tmp_path):
    """搜一搜有列表但没匹配到手机号（not_found）→ 直接返回 None，不重试。

    业务意图：not_found 算「搜一搜成功」（有结果），不该重发组合键。回归保护用户报告的
    「有结果也搜两遍」bug——若重试条件误用 status != found，not_found 也会搜两次。
    """
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        def __init__(self, stdout):
            self.returncode = 0
            self._stdout = stdout

        async def communicate(self):
            return self._stdout, b""

    call_count = 0

    async def fake_subprocess(*_args, **_kwargs):
        nonlocal call_count
        call_count += 1
        return CompletedProcess(
            json.dumps({"ok": True, "session_closed": True, "status": "not_found"}).encode("utf-8")
        )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)

    assert await providers.wechat_mobile("测试协会", "张三", "会长") is None
    assert call_count == 1  # not_found 不重试，只搜一次


@pytest.mark.asyncio
async def test_wechat_mobile_no_retry_after_detail_checked(monkeypatch, tmp_path):
    """进过详情页（inconclusive + checked>0）→ 不重试，直接返回 None。

    业务意图：checked>0 说明已经打开过详情尽力搜过，重搜结果一样。回归保护用户报告的
    「秘书长手机搜两次」——首版重试条件 status==inconclusive 没看 checked，导致进过详情
    也重搜一遍。
    """
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        def __init__(self, stdout):
            self.returncode = 0
            self._stdout = stdout

        async def communicate(self):
            return self._stdout, b""

    call_count = 0

    async def fake_subprocess(*_args, **_kwargs):
        nonlocal call_count
        call_count += 1
        return CompletedProcess(
            json.dumps({"ok": True, "session_closed": True, "status": "inconclusive", "checked": 1}).encode("utf-8")
        )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)

    assert await providers.wechat_mobile("测试协会", "张三", "会长") is None
    assert call_count == 1  # 进过详情(checked>0)不重试，只搜一次


def test_wechat_provider_source_has_no_alt_tab_handoff():
    """查询间的 Alt+Tab 交接已整体移除：Python 侧不得再向未知前台发裸组合键。

    窗口激活与搜索框焦点确认收敛到 PowerShell 脚本自身（Invoke-WeixinActivation
    + 可信主窗口重开搜一搜），provider 只负责启动脚本和消费返回值。
    """
    source_path = (
        Path(__file__).resolve().parents[3]
        / "src"
        / "services"
        / "association_enrichment_providers.py"
    )
    source = source_path.read_text(encoding="utf-8")
    for banned in (
        "keybd_event",
        "_send_alt_tab_once",
        "_prepare_wechat_query_handoff",
        "WECHAT_HANDOFF_FAILED",
    ):
        assert banned not in source, f"provider source must not contain {banned}"


def test_wechat_artifact_ref_is_scoped_to_local_uuid_directory(
    monkeypatch, tmp_path
):
    artifact_root = (
        tmp_path / "AidWorkAgent" / "wechat-souyisou-rpa" / "artifacts"
    )
    artifact_root.mkdir(parents=True)
    valid = artifact_root / f"{'a' * 32}.dpapi"
    valid.write_bytes(b"encrypted")
    outside = tmp_path / f"{'b' * 32}.dpapi"
    outside.write_bytes(b"encrypted")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert (
        ProjectAssociationProviders._validated_wechat_artifact_path(str(valid))
        == valid.resolve()
    )
    with pytest.raises(ValueError, match="WECHAT_ARTIFACT_REF_INVALID"):
        ProjectAssociationProviders._validated_wechat_artifact_path(str(outside))
    with pytest.raises(ValueError, match="WECHAT_ARTIFACT_REF_INVALID"):
        ProjectAssociationProviders._validated_wechat_artifact_path(
            str(artifact_root / ".." / valid.name)
        )


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_website_only_official_profile_uses_fallback_then_wechat():
    async def resolve(_name):
        return "https://association.example.cn/"

    async def collect(url, _headless, **kwargs):
        return {"official_website": url}

    async def fallback(_name):
        return {"secretary_general_name": "潘华"}

    async def wechat(association, person, role):
        assert (association, person, role) == ("测试协会", "潘华", "秘书长")
        return "18612345678"

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )

    row = await enricher.enrich_one("测试协会")

    assert row.values["official_website"] == "https://association.example.cn/"
    assert row.values["secretary_general_name"] == "潘华"
    assert row.values["secretary_general_mobile"] == "18612345678"
    assert "web_search" in row.sources


CLI_ROOT = (
    Path(__file__).resolve().parents[3] / "clients" / "association-client-cli"
)


@pytest.fixture()
def web_search_errors(monkeypatch):
    """加载 runtime.proxy_gateway 的稳定异常类型（容器/本地都可 import）。

    服务端模块不能静态 import runtime 包（服务端环境没有该顶层包），
    测试通过 syspath 前缀加载真实异常类，模拟客户端 CLI 注入的
    web_search 可调用抛出的异常。
    """
    monkeypatch.syspath_prepend(str(CLI_ROOT))
    for name in ("runtime.proxy_gateway", "runtime"):
        sys.modules.pop(name, None)
    import runtime.proxy_gateway as proxy

    yield proxy
    for name in ("runtime.proxy_gateway", "runtime"):
        sys.modules.pop(name, None)


class _FakeWebSearch:
    """按次序返回预设结果/异常的可注入 web_search，记录每次入参。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.queries = []
        self.kwargs = []

    async def __call__(self, query, **kwargs):
        self.queries.append(query)
        self.kwargs.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    @property
    def calls(self):
        return len(self.queries)


def _audit_events(events):
    return [event.get("kind") for event in events]


@pytest.mark.asyncio
async def test_search_profile_website_taken_verbatim_from_results(
    monkeypatch, tmp_path
):
    """官网必须逐字取自某条搜索结果的链接；基础字段从标题与摘要抽取。

    联网路径返回三个联系人姓名（搜索结果明确写明）；手机号恒为 None。
    官网已定 → 不再发起第二次搜索。结果本身就是根地址时保持不变。
    """
    import src.services.association_enrichment_providers as module

    results = [
        {
            "title": "测试协会官方网站",
            "url": "https://www.cst.org.cn/",
            "source": "测试协会",
            "content": "测试协会官方网站。现任秘书长：李四。会员部主任：王五。办公室主任：赵六。地址：北京市测试路1号。",
            "score": 2.5,
        },
        {
            "title": "测试协会 - 百度百科",
            "url": "https://baike.baidu.com/item/测试协会",
            "source": "百度百科",
            "content": "测试协会是全国性社会组织。",
            "score": 1.0,
        },
    ]
    search = _FakeWebSearch([{"results": results, "provider": "deepseek", "count": 2}])
    parsed = {name: None for name in PROFILE_FIELDS}
    parsed["address"] = "北京市测试路1号"
    parsed["official_website"] = "https://www.cst.org.cn/"
    parsed["secretary_general_name"] = "李四"
    parsed["member_director_name"] = "王五"
    parsed["office_director_name"] = "赵六"
    gateway = _RecordingGateway(json.dumps(parsed, ensure_ascii=False))
    monkeypatch.setattr(module, "llm_gateway", gateway)
    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, web_search=search, audit_callback=lambda **e: events.append(e)
    )

    result = await providers.search_profile("测试协会")

    assert search.queries == ["测试协会 官网"]
    assert search.kwargs[0]["max_results"] == 8
    assert result["official_website"] == "https://www.cst.org.cn/"
    assert result["address"] == "北京市测试路1号"
    assert result["secretary_general_name"] == "李四"
    assert result["member_director_name"] == "王五"
    assert result["office_director_name"] == "赵六"
    assert result["secretary_general_mobile"] is None
    assert result["member_director_mobile"] is None
    assert result["office_director_mobile"] is None
    # LLM 输入是编号列表：序号|站点名|标题|链接|摘要（摘要截断 500 字）
    user_content = gateway.messages[1]["content"]
    assert "1|测试协会|测试协会官方网站|https://www.cst.org.cn/|" in user_content
    assert "2|百度百科|测试协会 - 百度百科|https://baike.baidu.com/item/测试协会|" in user_content
    assert _audit_events(events) == ["web_search_collected"]
    assert "2" in str(events[0].get("summary"))


@pytest.mark.asyncio
async def test_search_profile_deep_page_normalized_to_site_root(
    monkeypatch, tmp_path
):
    """结果链接是深层页面 → 校验通过后归一为 scheme://netloc/ 站点根。

    真机结果里协会自有域名多为深层页（如 content.html?articleId=…），
    第 2 步要从首页进入才拿得到导航；归一发生在防幻觉校验之后，
    LLM 编造的深层网址仍然被置空。
    """
    import src.services.association_enrichment_providers as module

    results = [
        {
            "title": "协会概况 - 中国钢铁工业协会",
            "url": "https://www.chinaisa.org.cn/gxportal/xfgl/portal/content.html?articleId=123",
            "source": "中国钢铁工业协会",
            "content": "中国钢铁工业协会官方网站",
            "score": 2.5,
        },
    ]
    search = _FakeWebSearch([{"results": results, "provider": "deepseek", "count": 1}])
    parsed = {name: None for name in PROFILE_FIELDS}
    # LLM 逐字返回结果链接（含协议与端口时同样保留）
    parsed["official_website"] = (
        "https://www.chinaisa.org.cn/gxportal/xfgl/portal/content.html?articleId=123"
    )
    gateway = _RecordingGateway(json.dumps(parsed, ensure_ascii=False))
    monkeypatch.setattr(module, "llm_gateway", gateway)
    providers = ProjectAssociationProviders(repository_root=tmp_path, web_search=search)

    result = await providers.search_profile("测试协会")

    assert result["official_website"] == "https://www.chinaisa.org.cn/"


@pytest.mark.asyncio
async def test_search_profile_root_url_with_port_kept_on_normalize(
    monkeypatch, tmp_path
):
    """根归一保留结果里的 scheme 与端口；结果就是根地址时不变。"""
    import src.services.association_enrichment_providers as module

    results = [
        {
            "title": "测试协会官网（8000 端口）",
            "url": "http://www.cst.org.cn:8000/portal/index.html",
            "source": "",
            "content": "测试协会官方网站",
            "score": 2.5,
        },
        {
            "title": "测试协会（无路径根地址）",
            "url": "https://cst.example.org",
            "source": "",
            "content": "测试协会官方网站",
            "score": 2.0,
        },
    ]
    search = _FakeWebSearch([
        {"results": results[:1], "provider": "deepseek", "count": 1},
        {"results": results, "provider": "deepseek", "count": 2},
    ])
    gateway = _RecordingGateway([
        json.dumps({name: None for name in PROFILE_FIELDS}, ensure_ascii=False),
        json.dumps(
            {**{name: None for name in PROFILE_FIELDS},
             "official_website": "http://www.cst.org.cn:8000/portal/index.html"},
            ensure_ascii=False,
        ),
    ])
    monkeypatch.setattr(module, "llm_gateway", gateway)
    providers = ProjectAssociationProviders(repository_root=tmp_path, web_search=search)

    result = await providers.search_profile("测试协会")

    assert result["official_website"] == "http://www.cst.org.cn:8000/"


@pytest.mark.asyncio
async def test_search_profile_rejects_website_not_in_results(
    monkeypatch, tmp_path
):
    """LLM 编造（改写）的官网网址被置 None 并审计 web_search_url_rejected。"""
    import src.services.association_enrichment_providers as module

    results = [
        {
            "title": "测试协会官网",
            "url": "https://www.cst.org.cn/",
            "content": "测试协会官方网站",
            "score": 2.5,
        },
    ]
    search = _FakeWebSearch([
        {"results": results, "provider": "deepseek", "count": 1},
        [],  # 第二次搜索无结果（官网被拒后触发重搜）
    ])
    parsed = {name: None for name in PROFILE_FIELDS}
    # 模型编造了结果里没有的域名（主机对不上任何一条结果链接）
    parsed["official_website"] = "http://www.cst-fake.org.cn/about"
    gateway = _RecordingGateway(json.dumps(parsed, ensure_ascii=False))
    monkeypatch.setattr(module, "llm_gateway", gateway)
    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, web_search=search, audit_callback=lambda **e: events.append(e)
    )

    result = await providers.search_profile("测试协会")

    assert result["official_website"] is None
    assert "web_search_url_rejected" in _audit_events(events)
    assert search.calls == 2  # 官网被拒后重搜一次，仍无果 → 保持 None


class _RecordingGateway:
    """记录 LLM 收到的 messages，供验证联网搜索/降级分支用。

    content 传 list 时按调用次序依次返回（最后一次调用重复返回末项）；
    传 str 时所有调用返回同一内容。
    """

    def __init__(self, content):
        self.contents = list(content) if isinstance(content, list) else [content]
        self.messages = None

    async def chat(self, **kwargs):
        self.messages = kwargs.get("messages")
        if len(self.contents) > 1:
            return {"content": self.contents.pop(0)}
        return {"content": self.contents[0]}


@pytest.mark.asyncio
async def test_search_profile_second_search_merges_dedupes_and_backfills(
    monkeypatch, tmp_path
):
    """第一次没定出官网 → 换「官方网站」再搜一次；两次结果按 url 去重合并。

    第二次抽取的非空字段回填第一次为空的字段；每家协会第 1 步最多 2 次搜索。
    """
    import src.services.association_enrichment_providers as module

    first_results = [
        {
            "title": "测试协会 - 百度百科",
            "url": "https://baike.baidu.com/item/测试协会",
            "content": "测试协会是全国性社会组织。",
            "score": 1.0,
        },
    ]
    second_results = [
        {
            "title": "测试协会官方网站",
            "url": "https://www.cst.org.cn/",
            "content": "测试协会官方网站，现任秘书长李四。",
            "score": 2.5,
        },
        {
            "title": "测试协会 - 百度百科（重复）",
            "url": "https://baike.baidu.com/item/测试协会",
            "content": "重复条目，应按 url 去重。",
            "score": 0.5,
        },
    ]
    search = _FakeWebSearch([
        {"results": first_results, "provider": "deepseek", "count": 1},
        {"results": second_results, "provider": "deepseek", "count": 2},
    ])
    first_parsed = {name: None for name in PROFILE_FIELDS}
    first_parsed["address"] = "北京市测试路1号"
    second_parsed = {name: None for name in PROFILE_FIELDS}
    second_parsed["official_website"] = "https://www.cst.org.cn/"
    second_parsed["secretary_general_name"] = "李四"
    gateway = _RecordingGateway([
        json.dumps(first_parsed, ensure_ascii=False),
        json.dumps(second_parsed, ensure_ascii=False),
    ])
    monkeypatch.setattr(module, "llm_gateway", gateway)
    providers = ProjectAssociationProviders(repository_root=tmp_path, web_search=search)

    result = await providers.search_profile("测试协会")

    assert search.queries == ["测试协会 官网", "测试协会 官方网站"]
    # 合并后的第二次抽取输入：两个 url 各出现一次
    merged_content = gateway.messages[1]["content"]
    assert merged_content.count("https://baike.baidu.com/item/测试协会") == 1
    assert "https://www.cst.org.cn/" in merged_content
    # 官网来自第二次抽取；地址保留第一次的值（回填只填空字段）
    assert result["official_website"] == "https://www.cst.org.cn/"
    assert result["secretary_general_name"] == "李四"
    assert result["address"] == "北京市测试路1号"
    assert search.calls == 2  # 最多两次


@pytest.mark.asyncio
async def test_search_profile_unavailable_falls_back_to_direct(
    monkeypatch, tmp_path, web_search_errors
):
    """搜索不可用（旧服务端 404）→ 审计后走原不联网直出，联系人姓名强制 None。"""
    import src.services.association_enrichment_providers as module

    search = _FakeWebSearch([
        web_search_errors.WebSearchError("Not Found", code="WEB_SEARCH_HTTP_404"),
    ])
    parsed = {name: None for name in PROFILE_FIELDS}
    parsed["address"] = "北京市测试路1号"
    parsed["official_website"] = "https://example.cn"
    # 模型直出瞎给的姓名/手机号——直出分支必须强制清掉
    parsed["secretary_general_name"] = "李四"
    parsed["member_director_name"] = "王五"
    parsed["office_director_name"] = "赵六"
    parsed["secretary_general_mobile"] = "13800000000"
    gateway = _RecordingGateway(json.dumps(parsed, ensure_ascii=False))
    monkeypatch.setattr(module, "llm_gateway", gateway)
    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path, web_search=search, audit_callback=lambda **e: events.append(e)
    )

    result = await providers.search_profile("测试协会")

    assert result["address"] == "北京市测试路1号"
    assert result["official_website"] == "https://example.cn"
    assert result["secretary_general_name"] is None
    assert result["member_director_name"] is None
    assert result["office_director_name"] is None
    assert result["secretary_general_mobile"] is None
    assert _audit_events(events)[:2] == ["web_search_unavailable", "web_search_fallback"]
    assert str(events[0].get("summary")) == "WEB_SEARCH_HTTP_404"
    assert search.calls == 1  # 不可用后不重搜
    # 直出 prompt 原样保留：泛泛提问，不含编号列表
    assert "给出测试协会的以下信息" in gateway.messages[1]["content"]


@pytest.mark.asyncio
async def test_search_profile_no_credit_error_propagates(
    monkeypatch, tmp_path, web_search_errors
):
    """余额不足必须原样抛出（与 _strict_json_chat 的 NoCreditError 口径一致）。"""
    import src.services.association_enrichment_providers as module

    search = _FakeWebSearch([
        web_search_errors.NoCreditError("积分余额不足"),
    ])
    providers = ProjectAssociationProviders(repository_root=tmp_path, web_search=search)

    with pytest.raises(web_search_errors.NoCreditError):
        await providers.search_profile("测试协会")


@pytest.mark.asyncio
async def test_search_profile_without_web_search_capability_direct_out(
    monkeypatch, tmp_path
):
    """未注入 web_search 且网关没有该方法（服务端内部模式）→ 不联网直出。"""
    import src.services.association_enrichment_providers as module

    parsed = {name: None for name in PROFILE_FIELDS}
    parsed["official_website"] = "https://example.cn"
    gateway = _RecordingGateway(json.dumps(parsed, ensure_ascii=False))
    assert not hasattr(gateway, "web_search")
    monkeypatch.setattr(module, "llm_gateway", gateway)
    providers = ProjectAssociationProviders(repository_root=tmp_path)

    result = await providers.search_profile("测试协会")

    assert "给出测试协会的以下信息" in gateway.messages[1]["content"]
    assert result["official_website"] == "https://example.cn"


@pytest.mark.asyncio
async def test_search_profile_resolves_web_search_from_proxy_gateway(
    monkeypatch, tmp_path, web_search_errors
):
    """未显式注入时，从 ProxyLLMGateway 的 web_search 方法解析（客户端模式）。"""
    import src.services.association_enrichment_providers as module

    class _ProxyGatewayStub:
        def __init__(self):
            self.search_calls = []

        async def web_search(self, query, **kwargs):
            self.search_calls.append((query, kwargs))
            raise web_search_errors.WebSearchError(
                "old server", code="WEB_SEARCH_HTTP_404"
            )

        async def chat(self, **kwargs):
            parsed = {name: None for name in PROFILE_FIELDS}
            parsed["address"] = "北京市"
            return {"content": json.dumps(parsed, ensure_ascii=False)}

    proxy_gateway = _ProxyGatewayStub()
    monkeypatch.setattr(module, "llm_gateway", proxy_gateway)
    providers = ProjectAssociationProviders(repository_root=tmp_path)

    result = await providers.search_profile("测试协会")

    assert proxy_gateway.search_calls[0][0] == "测试协会 官网"
    assert result["address"] == "北京市"


@pytest.mark.asyncio
async def test_progress_reports_stages_and_redacts_mobile():
    messages = []

    async def resolve(_name):
        return "https://association.example.cn/"

    async def collect(_url, _headless, **kwargs):
        return {"member_director_name": "张三"}

    async def fallback(_name):
        return {"member_director_name": "张三"}

    async def wechat(_association, _person, _role):
        return "18612345678"

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        progress_reporter=messages.append,
    )
    row = await enricher.enrich_one("测试协会 18612345678")

    assert row.values["member_director_mobile"] == "18612345678"
    assert any("DeepSeek" in m or "基础信息" in m for m in messages)
    assert any("官网" in m for m in messages)
    assert any("微信检索" in m or "手机号" in m for m in messages)
    assert all("18612345678" not in message for message in messages)
    assert any("186****5678" in message for message in messages)


@pytest.mark.asyncio
async def test_progress_reporter_failure_does_not_interrupt_enrichment():
    async def resolve(_name):
        return None

    async def fallback(_name):
        return {"address": "北京市"}

    async def wechat(_association, _person, _role):
        return None

    def broken_reporter(_message):
        raise RuntimeError("terminal closed")

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=lambda *_args: None,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        progress_reporter=broken_reporter,
    )

    row = await enricher.enrich_one("测试协会")

    assert row.values["address"] == "北京市"
    assert row.processing_status == "partial"


@pytest.mark.asyncio
async def test_official_profile_passes_hostname_as_verified_domain(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        AssociationProfile,
        ExtractionResult,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    captured = {}

    async def collect(entry_url, domain, *, headless, **budgets):
        captured["collector"] = (entry_url, domain, headless, budgets)
        return []

    async def extract(pages, verified_domain, gateway=None):
        captured["extractor"] = (pages, verified_domain)
        return ExtractionResult(
            status="success",
            profile=AssociationProfile(
                **{name: None for name in PROFILE_FIELDS}
            ),
        )

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)

    await providers.collect_official_profile(
        "https://www.example.cn/about/index.html", False
    )

    assert captured["collector"][1] == "www.example.cn"
    assert captured["extractor"][1] == "www.example.cn"


@pytest.mark.asyncio
async def test_official_profile_retries_invalid_llm_evidence_once(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        AssociationProfile,
        ExtractionResult,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    calls = []

    async def collect(_entry_url, _domain, *, headless, **_budgets):
        assert headless is False
        return []

    async def extract(pages, verified_domain, gateway=None):
        calls.append((pages, verified_domain))
        if len(calls) == 1:
            return ExtractionResult(
                status="inconclusive",
                reason_code="INVALID_EVIDENCE",
            )
        return ExtractionResult(
            status="success",
            profile=AssociationProfile(
                **{name: None for name in PROFILE_FIELDS}
            ),
        )

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)

    result = await providers.collect_official_profile(
        "https://www.example.cn/about/index.html", False
    )

    assert len(calls) == 2
    assert calls[0][1] == calls[1][1] == "www.example.cn"
    assert set(result) == set(PROFILE_FIELDS)


@pytest.mark.asyncio
async def test_official_main_extraction_failure_still_runs_leadership_fallback(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        ExtractionResult,
        VerifiedOfficialPage,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    leadership_page = VerifiedOfficialPage(
        url="https://example.cn/leaders",
        title="领导机构",
        content="现任秘书长张秘书",
        verified_official=True,
    )

    async def collect(*_args, **_kwargs):
        return [leadership_page]

    async def extract(*_args, **_kwargs):
        return ExtractionResult(
            status="inconclusive",
            reason_code="STRICT_JSON_INVALID",
        )

    async def focused(pages, domain):
        assert pages == [leadership_page]
        assert domain == "example.cn"
        return {
            "secretary_general_name": "张秘书",
            "member_director_name": None,
            "office_director_name": None,
        }

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)
    monkeypatch.setattr(providers, "_extract_leadership", focused)

    result = await providers.collect_official_profile("https://example.cn", False)

    assert result["secretary_general_name"] == "张秘书"
    assert set(result) == set(PROFILE_FIELDS)


@pytest.mark.asyncio
async def test_official_missing_secretary_triggers_llm_leadership_search(
    monkeypatch, tmp_path
):
    """词表采集没拿到秘书长 → 触发 LLM 逐层导航搜索，找到后纠错（覆盖第 1 步错值）。

    这是官网纠正联网搜索错秘书长姓名的主链路：搜索找到的页面交给
    _extract_leadership，提取结果经 enricher override=True 覆盖第 1 步的值。
    """
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        ExtractionResult,
        VerifiedOfficialPage,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)

    async def collect(*_args, **_kwargs):
        return []  # 词表采集一页没拿到

    async def extract(*_args, **_kwargs):
        return ExtractionResult(status="inconclusive", reason_code="STRICT_JSON_INVALID")

    search_calls = []

    async def fake_search(entry_url, domain, gateway, *, association_name="", **_kw):
        search_calls.append((entry_url, association_name))
        return [
            VerifiedOfficialPage(
                url="https://example.cn/about/leaders",
                title="现任领导",
                content="会长：张会长\n秘书长：王建琪",
                verified_official=True,
            )
        ]

    async def focused(pages, _domain):
        if not pages:
            # 第一次调用：词表采集没页面，leadership_pages 为空 → 返回空
            return {}
        # 第二次调用：LLM 搜索找到的现任领导页
        assert len(pages) == 1
        assert "王建琪" in pages[0].content
        return {
            "secretary_general_name": "王建琪",
            "member_director_name": None,
            "office_director_name": None,
        }

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)
    monkeypatch.setattr(
        "src.services.official_site_leadership_search.search_leadership_pages_with_playwright",
        fake_search,
    )
    monkeypatch.setattr(providers, "_extract_leadership", focused)

    result = await providers.collect_official_profile(
        "https://example.cn", False, association_name="测试学会"
    )

    assert search_calls == [("https://example.cn", "测试学会")]
    assert result["secretary_general_name"] == "王建琪"


@pytest.mark.asyncio
async def test_official_focused_leadership_prefers_secretary_binding_pages(
    monkeypatch, tmp_path
):
    """领导专项提取的页面：标题命中领导词的在前，同类按「秘书长-姓名绑定数」排，取前 3。

    真机（焊接协会）：全站页面标题是同一句站点口号，只按标题排序时名单页
    （「协会秘书长（以姓氏笔画为序） 郭枭」）被首页新闻挤出前 2，专项提取
    拿不到名单页，秘书长为空后又去跑 300s 的逐层搜索。
    """
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        ExtractionResult,
        VerifiedOfficialPage,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    slogan = "协会网站—行业最权威的专业网站"

    def page(path, content):
        return VerifiedOfficialPage(
            url=f"https://example.cn{path}",
            title=slogan,
            content=content,
            verified_official=True,
        )

    homepage = page("/", "秘书长出席年会。秘书长带队调研。" * 20)
    image_org = page("/structure", "协会组织机构（图片）秘书处")
    roster = page(
        "/councils",
        "第九届 第八届 第七届 协会会长（以姓氏笔画为序） 刘清勇 "
        "协会秘书长（以姓氏笔画为序） 郭枭 协会副秘书长（以姓氏笔画为序） 方乃文" * 5,
    )
    intro = page("/intro", "协会简介。" * 100)

    async def collect(*_args, **_kwargs):
        return [homepage, image_org, roster, intro]

    async def extract(*_args, **_kwargs):
        return ExtractionResult(status="inconclusive", reason_code="STRICT_JSON_INVALID")

    captured = []

    async def focused(pages, _domain):
        captured.append(list(pages))
        return {
            "secretary_general_name": "郭枭",
            "member_director_name": None,
            "office_director_name": None,
        }

    async def no_last_resort(*_args, **_kwargs):
        raise AssertionError("名单页必须进入专项提取，不应再跑逐层搜索")

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)
    monkeypatch.setattr(
        "src.services.official_site_leadership_search.search_leadership_pages_with_playwright",
        no_last_resort,
    )
    monkeypatch.setattr(providers, "_extract_leadership", focused)

    result = await providers.collect_official_profile(
        "https://example.cn", False, association_name="测试协会"
    )

    assert result["secretary_general_name"] == "郭枭"
    assert captured[0][0] is roster
    assert captured[0] == [roster, homepage, image_org]


@pytest.mark.asyncio
async def test_official_secretary_found_skips_llm_leadership_search(
    monkeypatch, tmp_path
):
    """词表采集/领导兜底已拿到秘书长 → 不再触发 LLM 搜索（省 LLM 调用）。"""
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        AssociationProfile,
        ExtractionResult,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)

    async def collect(*_args, **_kwargs):
        return []

    profile_kwargs = {name: None for name in PROFILE_FIELDS}
    profile_kwargs["secretary_general_name"] = "王建琪"
    profile = AssociationProfile(**profile_kwargs)

    async def extract(*_args, **_kwargs):
        return ExtractionResult(status="success", profile=profile)

    async def fake_search(*_args, **_kwargs):
        raise AssertionError("secretary already found; search must not run")

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)
    monkeypatch.setattr(
        "src.services.official_site_leadership_search.search_leadership_pages_with_playwright",
        fake_search,
    )

    result = await providers.collect_official_profile("https://example.cn", False)

    assert result["secretary_general_name"] == "王建琪"


@pytest.mark.asyncio
async def test_credit_guard_stops_batch_before_next_association():
    """余额守卫抛异常 → 当前协会标 aborted、批次熔断，后续协会不再处理。

    真机教训：中途 402（NoCreditError）被当单协会失败吞掉后，后续协会仍会
    白跑微信等不计费步骤且无提醒——守卫把透支/白跑范围压到一个协会。
    """

    async def collect(_url, _headless, **_kwargs):
        raise AssertionError("no official URL")

    async def fallback(_name):
        return {"address": "北京市"}

    async def wechat(_association, _person, _role):
        return None

    guard_calls = []

    class _NoCredit(RuntimeError):
        error_code = "NO_CREDIT"

    async def guard():
        guard_calls.append(1)
        if len(guard_calls) >= 2:
            raise _NoCredit("积分余额不足（0.00）")

    enricher = AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        credit_guard=guard,
    )
    rows = await enricher.enrich_many(["协会一", "协会二", "协会三"])

    assert guard_calls and len(guard_calls) == 2  # 第二个协会开始前拦停
    assert [r.association_name for r in rows] == ["协会一", "协会二", "协会三"]
    assert rows[0].processing_status == "partial"
    assert rows[1].processing_status == "aborted"
    assert "credit_guard:NO_CREDIT" in rows[1].errors
    assert rows.aborted is True
    assert rows.abort_error_code == "NO_CREDIT"
    assert rows.abort_reason == "credit_guard"
    # 守卫拦停时未开始的协会也记为 aborted 占位行（errors 带 aborted 前缀）
    assert rows[2].processing_status == "aborted"
    assert rows[2].errors == ["aborted:NO_CREDIT"]


@pytest.mark.asyncio
async def test_credit_guard_pass_keeps_batch_running():
    """守卫通过（余额充足）→ 批次正常跑完全部协会。"""

    async def collect(_url, _headless, **_kwargs):
        raise AssertionError("no official URL")

    async def fallback(_name):
        return {"address": "北京市"}

    async def wechat(_association, _person, _role):
        return None

    async def guard():
        return None

    enricher = AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        credit_guard=guard,
    )
    rows = await enricher.enrich_many(["协会一", "协会二"])

    assert [r.association_name for r in rows] == ["协会一", "协会二"]
    assert rows.aborted is False


@pytest.mark.asyncio
async def test_official_secretary_miss_emits_audit_event(monkeypatch, tmp_path):
    """官网跑完整链路（词表+LLM搜索）仍无秘书长 → 记 official_secretary_miss
    审计事件（协会名+官网 URL），供后续程序优化统计。"""
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        AssociationProfile,
        ExtractionResult,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    events = []
    providers._audit = lambda **event: events.append(event)

    async def collect(*_args, **_kwargs):
        return []

    async def extract(*_args, **_kwargs):
        return ExtractionResult(
            status="success",
            profile=AssociationProfile(**{name: None for name in PROFILE_FIELDS}),
        )

    async def fake_search(*_args, **_kwargs):
        return []

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)
    monkeypatch.setattr(
        "src.services.official_site_leadership_search.search_leadership_pages_with_playwright",
        fake_search,
    )

    result = await providers.collect_official_profile(
        "https://example.cn", False, association_name="测试学会"
    )

    assert result["secretary_general_name"] is None
    miss_events = [e for e in events if e.get("kind") == "official_secretary_miss"]
    assert len(miss_events) == 1
    assert miss_events[0]["detail"] == {
        "official_url": "https://example.cn",
        "association_name": "测试学会",
    }


@pytest.mark.asyncio
async def test_official_secretary_found_no_miss_audit(monkeypatch, tmp_path):
    """拿到秘书长 → 不发 official_secretary_miss（避免噪声）。"""
    import src.services.association_enrichment_providers as module
    from src.services.association_profile_extractor import (
        AssociationProfile,
        ExtractionResult,
    )

    providers = ProjectAssociationProviders(repository_root=tmp_path)
    events = []
    providers._audit = lambda **event: events.append(event)

    async def collect(*_args, **_kwargs):
        return []

    profile_kwargs = {name: None for name in PROFILE_FIELDS}
    profile_kwargs["secretary_general_name"] = "王建琪"

    async def extract(*_args, **_kwargs):
        return ExtractionResult(
            status="success", profile=AssociationProfile(**profile_kwargs)
        )

    monkeypatch.setattr(module, "collect_official_pages_with_playwright", collect)
    monkeypatch.setattr(module, "extract_association_profile", extract)

    await providers.collect_official_profile(
        "https://example.cn", False, association_name="测试学会"
    )

    assert not [e for e in events if e.get("kind") == "official_secretary_miss"]


@pytest.mark.asyncio
async def test_wechat_nonzero_exit_audits_failure_and_available_artifact(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module

    class FailedProcess:
        returncode = 1

        async def communicate(self):
            return (
                json.dumps(
                    {
                        "ok": False,
                        "session_closed": False,
                        "status": "failed",
                        "artifact_ref": "failure.dpapi",
                    }
                ).encode("utf-8"),
                b"",
            )

        def kill(self):
            pass

        async def wait(self):
            pass

    async def fake_subprocess(*_args, **_kwargs):
        return FailedProcess()

    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path,
        audit_callback=lambda **event: events.append(event),
    )
    artifact_reads = []

    async def fake_audit_artifact(ref, **_kwargs):
        artifact_reads.append(ref)

    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(providers, "_audit_wechat_artifact", fake_audit_artifact)

    with pytest.raises(RuntimeError, match="WECHAT_RPA_FAILED"):
        await providers.wechat_mobile("测试协会", "张三", "会长")

    assert artifact_reads == ["failure.dpapi"]
    assert [event["kind"] for event in events] == [
        "wechat_start",
        "wechat_failed",
    ]


def test_workbook_token_usage_uses_separate_sheet_without_changing_main_contract(tmp_path):
    from src.services.association_batch_enrichment import AssociationEnrichmentRow

    path = write_enrichment_workbook(
        [AssociationEnrichmentRow(association_name="协会一")],
        tmp_path / "tokens.xlsx",
        token_usage={
            "associations": {
                "协会一": {
                    "input_tokens": 100,
                    "cached_input_tokens": 40,
                    "output_tokens": 20,
                    "total_tokens": 120,
                    "call_count": 1,
                }
            },
            "batch_overhead": {
                "input_tokens": 10,
                "cached_input_tokens": 2,
                "output_tokens": 3,
                "total_tokens": 13,
                "call_count": 1,
            },
            "batch": {
                "input_tokens": 110,
                "cached_input_tokens": 42,
                "output_tokens": 23,
                "total_tokens": 133,
                "call_count": 2,
                "average_input_tokens": 110,
                "average_cached_input_tokens": 42,
                "average_output_tokens": 23,
                "average_total_tokens": 133,
            },
        },
    )
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        from src.services.association_batch_enrichment import _EXCEL_HEADERS
        assert workbook["协会信息"].max_column == len(_EXCEL_HEADERS)
        token_sheet = workbook["Token用量"]
        assert token_sheet.cell(2, 1).value == "协会一"
        assert token_sheet.cell(2, 2).value == 100
        assert token_sheet.cell(2, 3).value == 40
        assert token_sheet.cell(3, 1).value == "批次开销（清单解析）"
        assert token_sheet.cell(3, 5).value == 13
        assert token_sheet.cell(7, 1).value == "cached_input_tokens"
    finally:
        workbook.close()


@pytest.mark.asyncio
async def test_wechat_session_cleanup_failure_keeps_original_error_after_audit(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        returncode = 1

        async def communicate(self):
            return (
                json.dumps(
                    {
                        "ok": False,
                        "session_closed": False,
                        "status": "failed",
                        "error_code": "PLUGIN_CLOSE_TIMEOUT",
                        "stage": "cleanup",
                        "result_status": "found",
                        "artifact_ref": "cleanup.dpapi",
                    }
                ).encode("utf-8"),
                "可能包含手机号 18512345678".encode("utf-8"),
            )

    async def fake_subprocess(*_args, **_kwargs):
        return CompletedProcess()

    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path,
        audit_callback=lambda **event: events.append(event),
    )

    async def broken_audit_artifact(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(providers, "_audit_wechat_artifact", broken_audit_artifact)
    async def recovered_mobile(*_args, **_kwargs):
        return "18512345678"

    monkeypatch.setattr(providers, "_extract_wechat_mobile", recovered_mobile)

    with pytest.raises(RuntimeError, match="PLUGIN_CLOSE_TIMEOUT") as caught:
        await providers.wechat_mobile("测试协会", "张三", "会长")

    assert caught.value.stage == "cleanup"
    assert caught.value.session_fatal is True
    assert caught.value.recovered_mobile == "18512345678"

    assert [event["kind"] for event in events] == [
        "wechat_start",
        "wechat_audit_failed",
        "wechat_failed",
    ]
    assert events[-1]["summary"] == "PLUGIN_CLOSE_TIMEOUT"
    assert events[-1]["detail"]["stderr_bytes"] > 0
    assert len(events[-1]["detail"]["stderr_sha256"]) == 64
    assert "18512345678" not in json.dumps(events[-1], ensure_ascii=False)


@pytest.mark.asyncio
async def test_wechat_unsubmitted_input_failure_is_nonfatal_after_clean_close(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        returncode = 1

        async def communicate(self):
            return (
                json.dumps(
                    {
                        "ok": False,
                        "error_code": "SEARCH_INPUT_READBACK_MISMATCH",
                        "stage": "input_verify",
                        "session_closed": True,
                    }
                ).encode("utf-8"),
                b"",
            )

    async def fake_subprocess(*_args, **_kwargs):
        return CompletedProcess()

    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    providers = ProjectAssociationProviders(repository_root=tmp_path)

    with pytest.raises(RuntimeError, match="SEARCH_INPUT_READBACK_MISMATCH") as caught:
        await providers.wechat_mobile("测试协会", "张三", "会长")

    assert caught.value.stage == "input_verify"
    assert caught.value.session_fatal is False
    assert caught.value.recovered_mobile is None


@pytest.mark.asyncio
async def test_wechat_input_failure_is_fatal_when_cleanup_is_not_confirmed(
    monkeypatch, tmp_path
):
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        returncode = 1

        async def communicate(self):
            return (
                json.dumps(
                    {
                        "ok": False,
                        "error_code": "SEARCH_INPUT_LOCATOR_FAILED",
                        "stage": "input_verify",
                        "session_closed": False,
                    }
                ).encode("utf-8"),
                b"",
            )

    async def fake_subprocess(*_args, **_kwargs):
        return CompletedProcess()

    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    providers = ProjectAssociationProviders(repository_root=tmp_path)

    with pytest.raises(RuntimeError, match="SEARCH_INPUT_LOCATOR_FAILED") as caught:
        await providers.wechat_mobile("测试协会", "张三", "会长")

    assert caught.value.session_fatal is True


@pytest.mark.asyncio
async def test_wechat_timeout_audits_stable_code_and_reraises(monkeypatch, tmp_path):
    import src.services.association_enrichment_providers as module

    class HangingProcess:
        returncode = None

    async def fake_subprocess(*_args, **_kwargs):
        return HangingProcess()

    timeout_calls = []

    async def fake_communicate(*_args, **kwargs):
        timeout_calls.append(kwargs)
        raise RuntimeError("WECHAT_RPA_TIMEOUT")

    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path,
        audit_callback=lambda **event: events.append(event),
    )
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(
        providers,
        "_communicate_with_timeout",
        fake_communicate,
    )

    with pytest.raises(RuntimeError, match="WECHAT_RPA_TIMEOUT"):
        await providers.wechat_mobile("测试协会", "张三", "会长")

    assert [event["kind"] for event in events] == [
        "wechat_start",
        "wechat_failed",
    ]
    assert events[-1]["summary"] == "WECHAT_RPA_TIMEOUT"
    assert timeout_calls == [{
        "timeout_seconds": 600,
        "error_code": "WECHAT_RPA_TIMEOUT",
    }]


@pytest.mark.asyncio
async def test_wechat_invalid_json_audits_response_error(monkeypatch, tmp_path):
    import src.services.association_enrichment_providers as module

    class CompletedProcess:
        returncode = 0

        async def communicate(self):
            return b"not-json", b""

    async def fake_subprocess(*_args, **_kwargs):
        return CompletedProcess()

    events = []
    providers = ProjectAssociationProviders(
        repository_root=tmp_path,
        audit_callback=lambda **event: events.append(event),
    )
    monkeypatch.setattr(module.asyncio, "create_subprocess_exec", fake_subprocess)

    with pytest.raises(RuntimeError, match="WECHAT_RPA_RESPONSE_INVALID"):
        await providers.wechat_mobile("测试协会", "张三", "会长")

    assert events[-1]["kind"] == "wechat_failed"
    assert events[-1]["summary"] == "WECHAT_RPA_RESPONSE_INVALID"


# ---- 第4步：秘书长与其他角色一致，直接走微信搜一搜 ----


@pytest.mark.asyncio
async def test_secretary_without_mobile_goes_straight_to_wechat():
    """联网查电话的快速路径已移除：秘书长无手机号时直接进入微信检索。"""
    wechat_calls = []

    async def collect(_url, _headless, **kwargs):
        return {}

    async def fallback(_name):
        return {"secretary_general_name": "秘书长乙"}

    async def wechat(_association, _person, role):
        wechat_calls.append(role)
        if role == "秘书长":
            return "13812345678"
        return None

    enricher = AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )
    row = await enricher.enrich_one("测试协会")

    assert wechat_calls[0] == "秘书长"
    assert row.values["secretary_general_mobile"] == "13812345678"
    assert "wechat:秘书长" in row.sources


def test_landline_source_priority_official_and_wechat_only():
    """座机回填只保留官网与微信两个来源。"""
    from src.services.association_batch_enrichment import (
        _LANDLINE_SOURCE_LABELS,
        _LANDLINE_SOURCE_PRIORITY,
    )

    assert set(_LANDLINE_SOURCE_PRIORITY) == {"official", "wechat"}
    assert set(_LANDLINE_SOURCE_LABELS) == {"official", "wechat"}


@pytest.mark.asyncio
async def test_step_one_progress_message_is_web_search_wording():
    """第 1 步进度文案换成联网搜索措辞，保留「基础信息」四个字。

    progress_reporter 靠「基础信息」推断计费阶段 search_profile，措辞改了
    但关键词丢了会导致第 1 步 LLM 计费行错标阶段。
    """
    messages = []

    async def collect(_url, _headless, **kwargs):
        return {}

    async def fallback(_name):
        return {"address": "北京市"}

    async def wechat(_association, _person, _role):
        return None

    enricher = AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        progress_reporter=messages.append,
    )
    await enricher.enrich_one("测试协会")

    assert messages[0] == "[测试协会] 【1/4】正在联网搜索协会基础信息与官网"
    assert "基础信息" in messages[0]


def test_wechat_script_path_uses_cli_scripts_directory():
    """dev 态 ps1 与打包目录同源：一律指向 clients/association-client-cli/scripts/。"""
    repo_root = Path(__file__).resolve().parents[3]
    providers = ProjectAssociationProviders(repository_root=repo_root)

    path = providers._wechat_script_path("wechat-souyisou.ps1")
    assert path == (
        repo_root / "clients" / "association-client-cli" / "scripts" / "wechat-souyisou.ps1"
    )


# ---- 第4步「手机优先，无手机用座机」编排测试 ----


def _landline_enricher(collect_result, wechat_phone,
                       *, wechat_calls=None, wechat_leader_name=None):
    async def collect(_url, _headless, **kwargs):
        return collect_result

    async def fallback(_name):
        return {
            "secretary_general_name": "秘书长乙",
            "member_director_name": "会员丙",
            "office_director_name": "办公室丁",
            "official_website": "https://association.example.cn/",
        }

    async def wechat(_association, _person, role):
        if wechat_calls is not None:
            wechat_calls.append(role)
        return wechat_phone

    return AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
        wechat_leader_name_provider=wechat_leader_name,
    )


@pytest.mark.asyncio
async def test_official_landline_with_wechat_mobile_prefers_mobile():
    """官网只采到座机 + 微信查到手机 → 用手机，不落座机备选。"""
    enricher = _landline_enricher(
        {"secretary_general_name": "秘书长乙",
         "secretary_general_mobile": "010-12345678"},
        wechat_phone="13900000000",
    )
    row = await enricher.enrich_one("测试协会")

    assert row.values["secretary_general_mobile"] == "13900000000"
    assert "wechat:秘书长" in row.sources
    assert "landline:official:秘书长" not in row.sources


@pytest.mark.asyncio
async def test_official_landline_used_when_no_mobile_found_anywhere():
    """官网座机 + 微信无手机 → 回填官网座机，不记 not_found。"""
    async def collect(_url, _headless, **kwargs):
        return {
            "secretary_general_name": "秘书长乙",
            "secretary_general_mobile": "010-12345678",
            "member_director_name": "会员丙",
            "member_director_mobile": "13911112222",
            "office_director_name": "办公室丁",
            "office_director_mobile": "13933334444",
        }

    async def fallback(_name):
        return {"official_website": "https://association.example.cn/"}

    async def wechat(_association, _person, _role):
        return None

    enricher = AssociationBatchEnricher(
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )
    row = await enricher.enrich_one("测试协会")

    assert row.values["secretary_general_mobile"] == "010-12345678"
    assert "landline:official:秘书长" in row.sources
    assert "wechat:秘书长:not_found" not in row.errors
    # 行状态不因「缺手机」降级：姓名与座机齐全且无错误 → complete
    assert row.processing_status == "complete"


@pytest.mark.asyncio
async def test_wechat_landline_used_when_wechat_finds_only_landline():
    """微信只采到座机 → 用微信座机回填，不记 not_found。"""
    enricher = _landline_enricher(
        {},
        wechat_phone="010-88888888",
    )
    row = await enricher.enrich_one("测试协会")

    assert row.values["secretary_general_mobile"] == "010-88888888"
    assert "landline:wechat:秘书长" in row.sources
    assert "wechat:秘书长:not_found" not in row.errors


@pytest.mark.asyncio
async def test_official_mobile_still_skips_step_four():
    """官网已采到手机号 → 第 4 步该角色直接跳过，不再微信补查。"""
    wechat_calls = []
    enricher = _landline_enricher(
        {"member_director_name": "会员丙",
         "member_director_mobile": "13911112222"},
        wechat_phone="13900000000",
    )
    original_wechat = enricher._wechat_mobile

    async def wechat(_association, _person, role):
        wechat_calls.append(role)
        return await original_wechat(_association, _person, role)

    enricher._wechat_mobile = wechat
    row = await enricher.enrich_one("测试协会")

    assert row.values["member_director_mobile"] == "13911112222"
    assert "会员部主任" not in wechat_calls


@pytest.mark.asyncio
async def test_non_secretary_official_landline_still_searches_wechat():
    """非秘书长角色的官网座机 → 仍走微信找手机号。"""
    wechat_calls = []
    enricher = _landline_enricher(
        {"member_director_name": "会员丙",
         "member_director_mobile": "010-12345678"},
        wechat_phone="13900000000",
        wechat_calls=wechat_calls,
    )
    row = await enricher.enrich_one("测试协会")

    assert "会员部主任" in wechat_calls
    assert row.values["member_director_mobile"] == "13900000000"
    assert "wechat:会员部主任" in row.sources


@pytest.mark.asyncio
async def test_no_phone_anywhere_records_wechat_not_found():
    """微信无手机、也无官网座机 → 仍记 wechat:角色:not_found。"""
    enricher = _landline_enricher({}, wechat_phone=None)
    row = await enricher.enrich_one("测试协会")

    assert row.values["secretary_general_mobile"] is None
    assert "wechat:秘书长:not_found" in row.errors


@pytest.mark.asyncio
async def test_wechat_exception_recovered_landline_backfills_without_not_found():
    """微信异常但恢复出座机 → 座机作为微信备选回填，错误码保留、不记 not_found。"""
    from src.services.association_batch_enrichment import WechatRpaError

    async def resolve(_name):
        return "https://association.example.cn/"

    async def collect(_url, _headless, **kwargs):
        return {"secretary_general_name": "秘书长乙"}

    async def fallback(_name):
        return {}

    async def wechat(_association, _person, _role):
        raise WechatRpaError(
            "CARD_LOCATE_FAILED",
            stage="detail",
            recovered_mobile="010-12345678",
        )

    enricher = AssociationBatchEnricher(
        official_site_resolver=resolve,
        official_profile_collector=collect,
        fallback_profile_provider=fallback,
        wechat_mobile_provider=wechat,
    )
    row = await enricher.enrich_one("测试协会")

    assert row.values["secretary_general_mobile"] == "010-12345678"
    assert "landline:wechat:秘书长" in row.sources
    assert "wechat:秘书长:CARD_LOCATE_FAILED:detail" in row.errors
    assert "wechat:秘书长:not_found" not in row.errors


@pytest.mark.asyncio
async def test_progress_redacts_landline_numbers():
    """进度文本中的座机（含分机）被脱敏。"""
    messages = []
    enricher = _landline_enricher({}, wechat_phone=None)
    enricher._progress_reporter = messages.append

    await enricher.enrich_one("测试协会 010-12345678转801")

    assert all("010-12345678" not in m for m in messages)
    assert any("010-****5678" in m for m in messages)
