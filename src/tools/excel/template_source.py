"""显式模板请求沿用当前会话文件、执行工作区和员工附件权限。"""

from pathlib import Path

from loguru import logger


def resolve_template_attachment(reference, context, *, allow_workspace):
    if not reference or context is None:
        return None

    if allow_workspace and context.skill_workdir:
        workspace = Path(context.skill_workdir).absolute()
        candidate = (workspace / reference).resolve()
        if workspace.resolve() == workspace and candidate.is_relative_to(workspace) and candidate.is_file():
            return str(candidate)

    if not reference.startswith("file_") or Path(reference).name != reference or "\\" in reference:
        return None

    from src.services.files.session_file_checkout import resolve_tenant_file_record, verify_session_file_ownership

    session_kind = {"chat": "web", "web": "web", "wecom": "channel", "dingtalk": "channel",
                    "feishu": "channel", "wecom_kf": "channel"}.get(context.channel)
    authorized = verify_session_file_ownership(
        reference, tenant_id=context.tenant_id, user_id=context.user_id,
        session_id=context.session_id, session_kind=session_kind,
    )
    if not authorized and context.tenant_id and context.subagent_id:
        try:
            from src.db.subagent_template_file_db import SubagentTemplateFileDB

            files = SubagentTemplateFileDB.get(context.tenant_id, context.subagent_id)
            authorized = any(item.get("file_id") == reference for item in files)
        except Exception:
            logger.opt(exception=True).warning("[ExcelTemplate] 无法核对员工模板附件")
    if not authorized:
        return None
    record = resolve_tenant_file_record(reference, context.tenant_id)
    return record["path"] if record else None
