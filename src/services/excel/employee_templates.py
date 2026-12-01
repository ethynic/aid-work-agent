"""已授权员工 Excel 模板的草稿、试填和私有成品。"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from hashlib import file_digest, sha256
from pathlib import Path, PurePosixPath
from shutil import copyfileobj, rmtree
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from loguru import logger
from openpyxl.worksheet.cell_range import CellRange

from src.core.storage import get_excel_private_dir
from src.db import excel_template_db as db
from src.services.excel.template_dispatch import fill_template_async, inspect_template_async
from src.services.excel.template_mapping import FieldContract, TemplateMapping, excel_range, parse_request, table_output_slots
from src.services.subagent_assets import templates_dir

_FILE_ID = re.compile(r"file_[A-Za-z0-9_-]{1,100}\Z")
_ARTIFACT_ID = re.compile(r"xlt_[0-9a-f]{32}\Z")
_STAGING_ID = re.compile(r"[0-9a-f]{32}\Z")
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,59}\Z")
_DAY = timedelta(days=1)
_DOWNLOAD_ROOT = "/api/saas/tenant/excel-template-artifacts"
_ACTIVE_PARTS = ("xl/vbaproject", "xl/macrosheets/", "xl/activex/", "xl/embeddings/",
                 "xl/externallinks/", "xl/connections.xml", "xl/querytables/")


def _check_source_package(path):
    """Check package limits and active parts before XML expansion or browser preview."""
    try:
        with ZipFile(path) as archive:
            parts = archive.infolist()
            names = {part.filename.casefold() for part in parts}
            if "[content_types].xml" not in names or "xl/workbook.xml" not in names or len(names) != len(parts):
                raise db.ExcelBindingError("invalid_workbook", "文件不是有效的 Excel 工作簿")
            if len(parts) > 4096 or sum(part.file_size for part in parts) > 128 * 1024**2:
                raise db.ExcelBindingError("workbook_too_large", "工作簿解压后的体积超出模板上限")
            for part in parts:
                name = PurePosixPath(part.filename)
                if (name.is_absolute() or ".." in name.parts or chr(92) in part.filename
                        or part.flag_bits & 1 or part.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                    raise db.ExcelBindingError("invalid_workbook", "工作簿包含无法安全解析的内容")
                if part.file_size > 48 * 1024**2:
                    raise db.ExcelBindingError("workbook_too_large", "工作簿单个部件解压后的体积超出模板上限")
                if part.filename.casefold().startswith(_ACTIVE_PARTS):
                    raise db.ExcelBindingError("active_workbook_content", "模板不能包含宏、嵌入对象或外部数据连接")
    except (BadZipFile, OSError) as exc:
        raise db.ExcelBindingError("invalid_workbook", "文件不是有效的 Excel 工作簿") from exc


def _safe_source(connection, tenant_id, agent_id, file_id):
    metadata = (db.registered_template(connection, tenant_id, agent_id, file_id)
                if _FILE_ID.fullmatch(file_id or "") else None)
    if not metadata or Path(metadata.get("original_name") or "").suffix.lower() != ".xlsx":
        raise db.ExcelBindingError("template_not_accessible", "该员工没有可用的 .xlsx 模板文件", 404)
    root = templates_dir(tenant_id)
    path = root / f"{file_id}.xlsx"
    if root.resolve() != root or not path.is_file() or path.resolve() != path:
        raise db.ExcelBindingError("template_not_accessible", "模板文件已失效，请重新上传", 404)
    return path, metadata


def source_for_admin(tenant_id, agent_id, file_id):
    with db.tenant_template_transaction(tenant_id) as connection:
        path, metadata = _safe_source(connection, tenant_id, agent_id, file_id)
    _check_source_package(path)
    return path, metadata


def _private_root(tenant_id, *scenes):
    try:
        return get_excel_private_dir(tenant_id, *scenes)
    except ValueError as exc:
        raise db.ExcelBindingError("invalid_workspace", "无法分配受保护的 Excel 工作区", 500) from exc


def _capture_source(tenant_id, agent_id, *, key=None, revision=None, file_id=None, published=False, previous=False):
    """锁内确定版本并打开源文件，锁外复制。不依赖换版后仍可读取旧路径。"""
    source_fd = None
    try:
        with db.tenant_template_transaction(tenant_id) as connection:
            row = db._binding(connection, tenant_id, agent_id, key) if key else None
            version = None
            if key:
                if published:
                    version = row["previous" if previous else "active"] if row else None
                    if not version:
                        raise db.ExcelBindingError("template_not_configured", "该用途没有可用的发布版本", 404)
                else:
                    db.check_revision(row, revision)
                    version = row["draft"]
                file_id = version["file_id"]
            path, _ = _safe_source(connection, tenant_id, agent_id, file_id)
            source_fd = path.open("rb")
        workdir = _private_root(tenant_id, "staging") / uuid4().hex
        workdir.mkdir(parents=True)
        try:
            target = workdir / "template.xlsx"
            with target.open("wb") as output:
                copyfileobj(source_fd, output, length=1024 * 1024)
            return target, version
        except BaseException:
            rmtree(workdir, ignore_errors=True)
            raise
    finally:
        if source_fd:
            source_fd.close()


def _hash(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def _validate_keys(fields, tables):
    keys = set(fields) | set(tables) | {key for table in tables.values() for key in table.columns}
    if any(not _KEY.fullmatch(key) or key in {"__proto__", "constructor", "prototype"} for key in keys):
        raise db.ExcelBindingError("invalid_field_contract", "字段、明细及列键须使用字母、数字或下划线")


def _normalize_draft(body, inspection):
    contract = parse_request(FieldContract, body["field_contract"], "field_contract")
    _validate_keys(contract.fields, contract.tables)
    mapping = parse_request(TemplateMapping, {**body["mapping"], "template_sha256": inspection["template_sha256"]},
                            "mapping")
    if set(mapping.fields).difference(contract.fields) or set(mapping.tables).difference(contract.tables):
        raise db.ExcelBindingError("invalid_mapping", "映射包含未在业务字段中声明的键")
    for key, table in contract.tables.items():
        if table.max_rows is not None and table.max_rows < table.min_rows:
            raise db.ExcelBindingError("invalid_field_contract", "最大行数不能小于最小行数", table=key)
    return {"title": body["title"], "field_contract": contract.model_dump(), "mapping": mapping.model_dump(),
            "labels": body["labels"], "file_id": body["file_id"], "inspection": inspection,
            "formula_review": _normalize_formula_review(body.get("formula_review"), inspection),
            "template_sha256": inspection["template_sha256"], "diagnostics": _diagnostics(contract, mapping, inspection)}


def _formula_target(target):
    bounds = excel_range(target["cell"], "formula_review.targets.cell")
    if bounds.size != {"columns": 1, "rows": 1}:
        raise db.ExcelBindingError("invalid_formula_check", "公式验收目标必须是一个原件单元格")
    return target["sheet"], bounds.coord


def _normalize_formula_review(review, inspection):
    if not review:
        return None
    sheets = {sheet["name"] for sheet in inspection["sheets"]}
    targets = [_formula_target(target) for target in review["targets"]]
    if (any(sheet not in sheets for sheet, _ in targets) or len(set(targets)) != len(targets)
            or review["mode"] == "preserve" and targets):
        raise db.ExcelBindingError("invalid_formula_check", "公式验收目标重复、不属于原件或与验收方式冲突")
    return {"mode": review["mode"], "targets": [{"sheet": sheet, "cell": cell} for sheet, cell in targets]}


def _formula_review_status(snapshot, rendered_has_formulas=False):
    has_formulas = rendered_has_formulas or any(
        sheet.get("formula_count", len(sheet["formulas"])) for sheet in snapshot["inspection"]["sheets"]
    )
    review = snapshot.get("formula_review")
    if not review:
        return "choice_required" if has_formulas else "none"
    if review["mode"] == "verify_results" and not review["targets"]:
        return "targets_required"
    return review["mode"]


def _prepare_formula_checks(snapshot, checks):
    if _formula_review_status(snapshot) != "verify_results":
        return checks
    targets = [_formula_target(target) for target in snapshot["formula_review"]["targets"]]
    provided = {_formula_target(check): check["expected"] for check in checks}
    if set(targets) != set(provided) or len(provided) != len(checks):
        raise db.ExcelBindingError("formula_expectations_required", "请为每个已声明的关键公式输入本场景的独立预期值")
    return [{"sheet": sheet, "cell": cell, "expected": provided[(sheet, cell)]} for sheet, cell in targets]


def _diagnostics(contract, mapping, inspection):
    sheets = {sheet["name"]: sheet for sheet in inspection["sheets"]}
    merge_ranges = {name: [CellRange(region) for region in sheet["merged_ranges"]] for name, sheet in sheets.items()}
    booked = []
    issues = []
    for part, definitions in (("fields", contract.fields), ("tables", contract.tables)):
        for key, definition in definitions.items():
            binding = getattr(mapping, part).get(key)
            entry = {"part": part, "key": key}
            if not binding:
                if part == "tables" or definition.required:
                    issues.append({**entry, "message": "尚未绑定必填项"})
                continue
            target = binding.cell if part == "fields" else binding.area
            entry.update(sheet=binding.sheet, target=target)
            sheet = sheets.get(binding.sheet)
            if not sheet:
                issues.append({**entry, "message": "原件不存在该工作表"})
                continue
            try:
                bounds = excel_range(target, f"mapping.{part}.{key}")
            except ValueError as exc:
                issues.append({**entry, "message": str(exc)})
                continue
            if part == "fields":
                if bounds.size != {"columns": 1, "rows": 1}:
                    issues.append({**entry, "message": "字段必须指向一个单元格"})
                if any(formula["address"] == bounds.coord for formula in sheet["formulas"]):
                    issues.append({**entry, "message": "单元格包含模板公式"})
                for region in merge_ranges[binding.sheet]:
                    if not region.isdisjoint(bounds) and (region.min_col, region.min_row) != (bounds.min_col, bounds.min_row):
                        issues.append({**entry, "message": "合并格只能绑定左上角锚点"})
                        break
            if any(other_sheet == binding.sheet and not other.isdisjoint(bounds) for other_sheet, other in booked):
                issues.append({**entry, "message": "此位置与另一字段或明细区域重叠"})
            booked.append((binding.sheet, bounds))
    return issues


def _verify_service_result(result):
    if not result.get("success"):
        details = {k: v for k, v in result.items() if k not in {"success", "error_code", "error"}}
        code = result.get("error_code") or "processor_unavailable"
        status = 503 if code in {"processor_busy", "processor_unavailable"} else 400
        raise db.ExcelBindingError(code, result.get("error") or "工作簿处理未完成", status, **details)
    return result


async def save_draft(tenant_id, agent_id, key, body, context):
    existing = await asyncio.to_thread(db.get_binding, tenant_id, agent_id, key) if key else None
    if key:
        db.check_revision(existing, body["revision"], require_draft=False)
    prior = (existing["draft"] or existing["active"]) if existing else None
    path, _ = await asyncio.to_thread(_capture_source, tenant_id, agent_id, file_id=body["file_id"])
    try:
        fingerprint = await asyncio.to_thread(_hash, path)
        if (prior and prior["template_sha256"] == fingerprint
                and all("formula_count" in sheet for sheet in prior["inspection"]["sheets"])):
            inspection = prior["inspection"]
        else:
            await asyncio.to_thread(_check_source_package, path)
            inspection = _verify_service_result(await inspect_template_async(path, context=context, structured_errors=True))
        draft = _normalize_draft(body, inspection)
        return await asyncio.to_thread(db.save_draft, tenant_id, agent_id, key, body["revision"], body["title"], draft)
    finally:
        await asyncio.to_thread(rmtree, path.parent, True)


def _required_coverage(snapshot):
    return set(_scenario_counts(snapshot))


def _scenario_counts(snapshot):
    baseline = {}
    rules = []
    for key, binding in snapshot["mapping"]["tables"].items():
        contract = snapshot["field_contract"]["tables"][key]
        area = excel_range(binding["area"], f"mapping.tables.{key}.area")
        sample_count = area.max_row - area.min_row + 1
        minimum, maximum = contract["min_rows"], contract["max_rows"]
        if binding["resize"] == "fixed":
            maximum = sample_count if maximum is None else min(maximum, sample_count)
        if maximum is not None and minimum > maximum:
            raise db.ExcelBindingError("invalid_field_contract", "明细最小行数超出模板容量", table=key)
        baseline[key] = min(max(sample_count, minimum), maximum) if maximum is not None else max(sample_count, minimum)
        if binding["resize"] == "whole_rows":
            if minimum == 0 and not binding["empty_rows"]:
                raise db.ExcelBindingError("invalid_mapping", "允许零行的伸缩区须选择移除或保留空白行", table=key)
            if maximum is None or maximum > sample_count:
                rules.append((f"{key}:grow", key, max(sample_count + 1, minimum)))
            smaller = sample_count - 1 if maximum is None else min(sample_count - 1, maximum)
            if smaller >= minimum and table_output_slots(sample_count, True, smaller, binding["empty_rows"]) < sample_count:
                rules.append((f"{key}:shrink", key, smaller))
        if minimum == 0:
            rules.append((f"{key}:empty", key, 0))
    scenarios = {"baseline": baseline}
    for scenario, key, count in rules:
        choice = {**baseline, key: count}
        if choice not in scenarios.values():
            scenarios[scenario] = choice
    return scenarios


def _trial_coverage(snapshot, rendered):
    coverage = ["baseline"]
    for key, binding in snapshot["mapping"]["tables"].items():
        if binding["resize"] == "whole_rows":
            area = excel_range(binding["area"], f"mapping.tables.{key}.area")
            sample_count = area.max_row - area.min_row + 1
            slots = rendered["table_output_slots"][key]
            if slots > sample_count:
                coverage.append(f"{key}:grow")
            elif slots < sample_count:
                coverage.append(f"{key}:shrink")
        if not rendered["table_row_counts"][key]:
            coverage.append(f"{key}:empty")
    return sorted(coverage)


def public_artifact(row):
    return {
        "id": row["id"], "file_name": row["name"], "size_bytes": row["size_bytes"],
        "download_url": f"{_DOWNLOAD_ROOT}/{row['id']}/download",
        "revision": row["revision"], "version": row["version"],
        "report": row["report"], "confirmed_at": row["confirmed_at"], "expires_at": row["expires_at"],
    }


def open_artifact(tenant_id, user_id, artifact_id):
    row = db.get_artifact(tenant_id, user_id, artifact_id) if _ARTIFACT_ID.fullmatch(artifact_id) else None
    if not row:
        raise db.ExcelBindingError("artifact_not_found", "文件不存在或已过期", 404)
    root = _private_root(tenant_id, "artifacts", artifact_id)
    path = (root / row["relative_path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise db.ExcelBindingError("artifact_not_found", "文件不存在或已过期", 404)
    return path, row


def clean_expired(tenant_id):
    parent = _private_root(tenant_id, "artifacts")
    for artifact_id in db.prune_expired(tenant_id):
        if _ARTIFACT_ID.fullmatch(artifact_id):
            rmtree(parent / artifact_id, ignore_errors=True)


def clean_expired_for_all_tenants():
    """Remove expired records and abandoned worker output after a one-day grace period."""
    cutoff = (datetime.now(timezone.utc) - _DAY).timestamp()
    for tenant in db.cleanup_tenants():
        try:
            clean_expired(tenant)
            known = db.artifact_ids(tenant)
            for scene, pattern in (("staging", _STAGING_ID), ("artifacts", _ARTIFACT_ID)):
                parent = _private_root(tenant, scene)
                if not parent.is_dir():
                    continue
                for path in parent.iterdir():
                    if (path.name not in known and pattern.fullmatch(path.name) and not path.is_symlink()
                            and path.is_dir() and path.stat().st_mtime < cutoff):
                        rmtree(path, ignore_errors=True)
        except Exception:
            logger.opt(exception=True).warning("清理 Excel 模板试填与成品失败")


async def _produce(tenant_id, agent_id, user_id, key, data, context, *, revision=None, output_name=None, checks=None):
    trial = revision is not None
    await asyncio.to_thread(clean_expired, tenant_id)
    source, version = await asyncio.to_thread(
        _capture_source, tenant_id, agent_id, key=key, revision=revision, published=not trial,
    )
    artifact_id = f"xlt_{uuid4().hex}"
    target = _private_root(tenant_id, "artifacts") / artifact_id
    committed = False
    try:
        if trial:
            _scenario_counts(version)
            checks = _prepare_formula_checks(version, checks or [])
        if not output_name:
            output_name = version["title"] + ("_试填.xlsx" if trial else ".xlsx")
        rendered = _verify_service_result(await fill_template_async(
            source, version["mapping"], data, context=context, field_contract=version["field_contract"],
            output_dir=target, output_name=output_name, verify_preview=trial, formula_checks=checks if trial else None,
            structured_errors=True,
        ))
        path = Path(rendered["file_path"]).resolve()
        if not path.is_relative_to(target) or not path.is_file():
            raise db.ExcelBindingError("invalid_workspace", "成品未写入当前私有目录", 500)
        report = {"table_row_counts": rendered["table_row_counts"], "formula_status": rendered["formula_status"],
                  "renderer_version": rendered["renderer_version"]}
        if trial:
            features = version["inspection"]["features"]
            review_status = _formula_review_status(version, rendered["formula_status"] != "none")
            report.update(coverage=_trial_coverage(version, rendered), readback=rendered["readback"],
                          fields=rendered["fields"], formula_checks=rendered["formula_checks"],
                          formulas=rendered["formulas"], formula_review_status=review_status,
                          table_output_slots=rendered["table_output_slots"],
                          requires_desktop=bool(rendered["formula_checks"]) or bool({"charts", "pivot_tables", "print_layout"} & set(features)))
        item = {"id": artifact_id, "name": rendered["file_name"], "size_bytes": rendered["file_size"],
                "relative_path": str(path.relative_to(target)), "report": report,
                "input_sha256": sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                "expires_at": datetime.now(timezone.utc) + (_DAY if trial else 7 * _DAY)}
        registration = asyncio.create_task(asyncio.to_thread(
            db.register_artifact, tenant_id, agent_id, user_id, key, "trial" if trial else "generated",
            revision, None if trial else version["version"], item,
        ))
        try:
            registered = await asyncio.shield(registration)
        except asyncio.CancelledError:
            await registration
            committed = True
            raise
        committed = True
        return public_artifact(registered)
    finally:
        await asyncio.to_thread(rmtree, source.parent, True)
        if not committed:
            await asyncio.to_thread(rmtree, target, True)


async def trial(tenant_id, agent_id, user_id, key, revision, data, *, checks, context):
    return await _produce(tenant_id, agent_id, user_id, key, data, context, revision=revision, checks=checks)


async def generate(tenant_id, agent_id, user_id, key, data, *, output_name=None, context=None):
    return await _produce(tenant_id, agent_id, user_id, key, data, context, output_name=output_name)


def publish(tenant_id, agent_id, user_id, key, revision):
    row = db.get_binding(tenant_id, agent_id, key)
    db.check_revision(row, revision, require_draft=False)
    if row["draft"]:
        source, draft = _capture_source(tenant_id, agent_id, key=key, revision=revision)
        try:
            if _formula_review_status(draft) in {"choice_required", "targets_required"}:
                raise db.ExcelBindingError("formula_review_required", "请先保存公式验收方式及需要核对的关键公式", 409)
            fingerprint, required = _hash(source), _required_coverage(draft)
        finally:
            rmtree(source.parent, ignore_errors=True)
    elif row["active"] and row["active"]["published_revision"] == revision:
        fingerprint, required = row["active"]["template_sha256"], set()
    else:
        raise db.ExcelBindingError("draft_missing", "请先创建或修改草稿", 409)
    return db.publish(tenant_id, agent_id, key, revision, user_id, required, fingerprint)


def rollback(tenant_id, agent_id, key, revision, current_version, previous_version):
    source, previous = _capture_source(tenant_id, agent_id, key=key, published=True, previous=True)
    try:
        fingerprint = _hash(source)
        parse_request(FieldContract, previous["field_contract"], "field_contract")
        parse_request(TemplateMapping, previous["mapping"], "mapping")
        return db.rollback(tenant_id, agent_id, key, revision, current_version, previous_version, fingerprint)
    finally:
        rmtree(source.parent, ignore_errors=True)
