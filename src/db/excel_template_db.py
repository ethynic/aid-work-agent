"""数字员工 Excel 模板的租户隔离、草稿修订和发布事务。"""

from contextlib import contextmanager
from datetime import datetime, timezone
from math import isclose
from uuid import uuid4

from psycopg2.extras import Json

from src.db.database import get_db_connection


class ExcelBindingError(ValueError):
    def __init__(self, code, message, status=400, **details):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details

    def as_result(self):
        return {"success": False, "error_code": self.code, "error": str(self), **self.details}


@contextmanager
def tenant_template_transaction(tenant_id):
    """短事务序列化同租户模板关联变更和源资产读取。"""
    with get_db_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"excel-template:{tenant_id}",))
        yield db
        db.commit()


def _binding(db, tenant_id, agent_id, key):
    db.execute(
        """SELECT tenant_id, agent_id, template_key, title, revision, version_seq, draft, active, previous
           FROM excel_template_bindings WHERE tenant_id=%s AND agent_id=%s AND template_key=%s""",
        (tenant_id, agent_id, key),
    )
    row = db.fetchone()
    return dict(row) if row else None


def get_binding(tenant_id, agent_id, key):
    with get_db_connection() as db:
        return _binding(db, tenant_id, agent_id, key)


def list_bindings(tenant_id, agent_id):
    with get_db_connection() as db:
        db.execute(
            """SELECT template_key, title, revision, draft, active, previous FROM excel_template_bindings
               WHERE tenant_id=%s AND agent_id=%s ORDER BY updated_at DESC""",
            (tenant_id, agent_id),
        )
        return [dict(row) for row in db.fetchall()]


def registered_template(db, tenant_id, agent_id, file_id):
    db.execute("SELECT files FROM subagent_template_files WHERE tenant_id=%s AND subagent_name=%s",
               (tenant_id, agent_id))
    row = db.fetchone()
    return next((item for item in row["files"] or [] if item.get("file_id") == file_id), None) if row else None


def referenced_file(db, tenant_id, file_id):
    """保护任何员工的草稿、生效版和可回切版本的资产。"""
    db.execute(
        """SELECT 1 FROM excel_template_bindings WHERE tenant_id=%s AND
           (draft->>'file_id'=%s OR active->>'file_id'=%s OR previous->>'file_id'=%s) LIMIT 1""",
        (tenant_id, file_id, file_id, file_id),
    )
    return db.fetchone() is not None


def detach_template_file(tenant_id, agent_id, file_id):
    with tenant_template_transaction(tenant_id) as db:
        db.execute("SELECT files FROM subagent_template_files WHERE tenant_id=%s AND subagent_name=%s",
                   (tenant_id, agent_id))
        row = db.fetchone()
        files = row["files"] or [] if row else []
        if not any(item.get("file_id") == file_id for item in files):
            return files, False
        if referenced_file(db, tenant_id, file_id):
            raise ExcelBindingError("template_in_use", "此模板用于 Excel 草稿、生效版或上一版，无法删除", 409)
        remaining = [item for item in files if item.get("file_id") != file_id]
        db.execute(
            """UPDATE subagent_template_files SET files=%s,updated_at=NOW()
               WHERE tenant_id=%s AND subagent_name=%s""",
            (Json(remaining), tenant_id, agent_id),
        )
        return remaining, True


def append_template_file(tenant_id, agent_id, item):
    with tenant_template_transaction(tenant_id) as db:
        db.execute(
            """INSERT INTO subagent_template_files (tenant_id,subagent_name,files)
               VALUES (%s,%s,%s) ON CONFLICT (tenant_id,subagent_name)
               DO UPDATE SET files=COALESCE(subagent_template_files.files,'[]'::jsonb) || EXCLUDED.files,
                 updated_at=NOW() RETURNING files""",
            (tenant_id, agent_id, Json([item])),
        )
        return db.fetchone()["files"]


def list_published_uses(tenant_id, agent_id):
    with get_db_connection() as db:
        db.execute(
            """SELECT template_key,active->>'title' AS title,active->'field_contract' AS field_contract,
                      active->'mapping' AS mapping,active->'labels' AS labels
               FROM excel_template_bindings WHERE tenant_id=%s AND agent_id=%s AND active IS NOT NULL
               ORDER BY active->>'title'""", (tenant_id, agent_id),
        )
        return [dict(row) for row in db.fetchall()]


def check_revision(row, revision, *, require_draft=True):
    if not row:
        raise ExcelBindingError("template_not_configured", "模板用途不存在", 404)
    if row["revision"] != revision:
        raise ExcelBindingError("draft_conflict", "草稿已更新，请重新加载后再操作", 409)
    if require_draft and not row["draft"]:
        raise ExcelBindingError("draft_missing", "请先创建或修改草稿", 409)


def save_draft(tenant_id, agent_id, key, revision, title, draft):
    with tenant_template_transaction(tenant_id) as db:
        if not registered_template(db, tenant_id, agent_id, draft["file_id"]):
            raise ExcelBindingError("template_not_accessible", "模板不属于该数字员工或已删除", 404)
        if key is None:
            key = f"excel_{uuid4().hex[:16]}"
            db.execute(
                """INSERT INTO excel_template_bindings (tenant_id,agent_id,template_key,title)
                   VALUES (%s,%s,%s,%s)""",
                (tenant_id, agent_id, key, title),
            )
        row = _binding(db, tenant_id, agent_id, key)
        check_revision(row, revision, require_draft=False)
        draft = {**draft, "base_version": row["active"]["version"] if row["active"] else None}
        if row["draft"] == draft and row["title"] == title:
            return row
        db.execute(
            """UPDATE excel_template_bindings SET title=%s,draft=%s,revision=revision+1,updated_at=NOW()
               WHERE tenant_id=%s AND agent_id=%s AND template_key=%s""",
            (title, Json(draft), tenant_id, agent_id, key),
        )
        return _binding(db, tenant_id, agent_id, key)


def publish(tenant_id, agent_id, key, revision, user_id, required, verified_sha):
    with tenant_template_transaction(tenant_id) as db:
        row = _binding(db, tenant_id, agent_id, key)
        check_revision(row, revision, require_draft=False)
        if not row["draft"] and row["active"] and row["active"]["published_revision"] == revision:
            return row
        check_revision(row, revision)
        active_version = row["active"]["version"] if row["active"] else None
        draft = row["draft"]
        if draft["base_version"] != active_version or draft["template_sha256"] != verified_sha:
            raise ExcelBindingError("draft_conflict", "确认对象已改变，请重新试填", 409)
        db.execute(
            """SELECT id, user_id, input_sha256, report, confirmed_at FROM excel_template_artifacts
               WHERE tenant_id=%s AND agent_id=%s AND template_key=%s AND kind='trial' AND revision=%s
                 AND confirmed_at IS NOT NULL AND expires_at > NOW()""",
            (tenant_id, agent_id, key, revision),
        )
        covered = set()
        evidence = []
        for item in db.fetchall():
            report = item["report"]
            if _formula_review_pending(report):
                continue
            mode = (draft.get("formula_review") or {}).get("mode")
            if mode and report.get("formula_review_status") != mode:
                continue
            covered.update(report["coverage"])
            evidence.append({"id": item["id"], "input_sha256": item["input_sha256"],
                             "coverage": item["report"]["coverage"], "confirmed_by": item["user_id"],
                             "confirmed_at": item["confirmed_at"].isoformat(),
                             "desktop_confirmed": item["report"].get("confirmation", {}).get("desktop_confirmed", False)})
        if set(required) - covered:
            raise ExcelBindingError("trial_required", "仍有试填场景待确认", 409, missing=sorted(set(required) - covered))
        version = row["version_seq"] + 1
        publication = {
            **draft, "title": row["title"], "version": version, "published_revision": revision, "published_by": user_id,
            "published_at": datetime.now(timezone.utc).isoformat(), "acceptance": evidence,
        }
        db.execute(
            """UPDATE excel_template_bindings SET active=%s,previous=active,draft=NULL,version_seq=%s,updated_at=NOW()
               WHERE tenant_id=%s AND agent_id=%s AND template_key=%s""",
            (Json(publication), version, tenant_id, agent_id, key),
        )
        return _binding(db, tenant_id, agent_id, key)


def rollback(tenant_id, agent_id, key, revision, current_version, previous_version, verified_sha):
    with tenant_template_transaction(tenant_id) as db:
        row = _binding(db, tenant_id, agent_id, key)
        check_revision(row, revision, require_draft=False)
        previous = row["previous"]
        if (not row["active"] or not previous or row["active"]["version"] != current_version
                or previous["version"] != previous_version or previous["template_sha256"] != verified_sha):
            raise ExcelBindingError("version_conflict", "生效版或上一版已变化，请重新加载", 409)
        if row["active"]["field_contract"] != previous["field_contract"]:
            raise ExcelBindingError("incompatible_contract", "上一版与当前业务字段契约不同，请将它作为草稿重新试填", 409)
        db.execute(
            """UPDATE excel_template_bindings SET active=previous,previous=active,revision=revision+1,
                 draft=CASE WHEN draft IS NULL THEN NULL ELSE jsonb_set(draft,'{base_version}',to_jsonb(%s::bigint)) END,
                 updated_at=NOW() WHERE tenant_id=%s AND agent_id=%s AND template_key=%s""",
            (previous_version, tenant_id, agent_id, key),
        )
        return _binding(db, tenant_id, agent_id, key)


def register_artifact(tenant_id, agent_id, user_id, key, kind, revision, version, artifact):
    with tenant_template_transaction(tenant_id) as db:
        if kind == "trial":
            check_revision(_binding(db, tenant_id, agent_id, key), revision)
        db.execute(
            """INSERT INTO excel_template_artifacts
               (id,tenant_id,agent_id,user_id,template_key,kind,revision,version,name,relative_path,size_bytes,
                input_sha256,report,expires_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (artifact["id"], tenant_id, agent_id, user_id, key, kind, revision, version, artifact["name"],
             artifact["relative_path"], artifact["size_bytes"], artifact["input_sha256"],
             Json(artifact["report"]), artifact["expires_at"]),
        )
        return dict(db.fetchone())


def list_trials(tenant_id, agent_id, key, revision, user_id):
    with get_db_connection() as db:
        db.execute(
            """SELECT * FROM excel_template_artifacts
               WHERE tenant_id=%s AND agent_id=%s AND template_key=%s AND kind='trial' AND revision=%s
                 AND user_id=%s AND expires_at>NOW() ORDER BY created_at DESC""",
            (tenant_id, agent_id, key, revision, user_id),
        )
        return [dict(row) for row in db.fetchall()]


def get_artifact(tenant_id, user_id, artifact_id):
    with get_db_connection() as db:
        db.execute("SELECT * FROM excel_template_artifacts WHERE id=%s AND tenant_id=%s AND user_id=%s AND expires_at>NOW()",
                   (artifact_id, tenant_id, user_id))
        row = db.fetchone()
        return dict(row) if row else None


def _formula_review_pending(report):
    status = report.get("formula_review_status")
    return status in {"choice_required", "targets_required"} or (
        status is None and report["formula_status"] == "pending_recalculation"
    )


def confirm_trial(tenant_id, agent_id, user_id, key, revision, artifact_id, measured, desktop_confirmed):
    with tenant_template_transaction(tenant_id) as db:
        check_revision(_binding(db, tenant_id, agent_id, key), revision)
        db.execute(
            """SELECT * FROM excel_template_artifacts WHERE id=%s AND tenant_id=%s AND agent_id=%s AND user_id=%s
               AND template_key=%s AND revision=%s AND kind='trial' AND expires_at>NOW()""",
            (artifact_id, tenant_id, agent_id, user_id, key, revision),
        )
        artifact = db.fetchone()
        if not artifact:
            raise ExcelBindingError("trial_expired", "试填已过期或不属于该会话，请重新试填", 404)
        report = artifact["report"]
        if _formula_review_pending(report):
            raise ExcelBindingError("formula_review_required", "请保存公式验收方式及关键公式，再重新生成试填件", 409)
        if report["requires_desktop"] and not desktop_confirmed:
            raise ExcelBindingError("desktop_required", "请在桌面 Excel 打开并重算该试填件")
        checks = report["formula_checks"]
        if len(measured) != len(checks) or any(
            not isclose(actual, check["expected"], rel_tol=1e-9, abs_tol=1e-8)
            for actual, check in zip(measured, checks)
        ):
            raise ExcelBindingError("formula_mismatch", "桌面重算值与独立预期不符")
        if artifact["confirmed_at"]:
            return dict(artifact)
        confirmation = {"desktop_confirmed": desktop_confirmed, "measured": measured}
        db.execute("""UPDATE excel_template_artifacts SET confirmed_at=NOW(), report=report || %s::jsonb
                      WHERE id=%s AND tenant_id=%s AND user_id=%s RETURNING *""",
                   (Json({"confirmation": confirmation}), artifact_id, tenant_id, user_id))
        return dict(db.fetchone())


def prune_expired(tenant_id):
    with get_db_connection() as db:
        db.execute("DELETE FROM excel_template_artifacts WHERE tenant_id=%s AND expires_at<=NOW() RETURNING id", (tenant_id,))
        deleted = [row["id"] for row in db.fetchall()]
        db.commit()
        return deleted


def cleanup_tenants():
    """Global scheduler traversal. Each cleanup operation is tenant-scoped."""
    with get_db_connection() as db:
        db.execute("SELECT tenant_id FROM tenants WHERE tenant_id IS NOT NULL")
        return [row["tenant_id"] for row in db.fetchall()]


def artifact_ids(tenant_id):
    with get_db_connection() as db:
        db.execute("SELECT id FROM excel_template_artifacts WHERE tenant_id=%s", (tenant_id,))
        return {row["id"] for row in db.fetchall()}
