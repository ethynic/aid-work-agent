"""兼容旧图片助手的租户根目录解析。"""

import os
from typing import Any

from src.services.ppt.image_assets import (
    ALLOWED_IMAGE_EXTENSIONS as ALLOWED_IMAGE_EXTENSIONS,
    MAX_IMAGE_COUNT as MAX_IMAGE_COUNT,
    MAX_IMAGE_SIZE_BYTES as MAX_IMAGE_SIZE_BYTES,
    ImageAsset as ImageAsset,
    format_image_resources as format_image_resources,
    normalize_spec_image_paths as _normalize_spec_image_paths,
    reconcile_image_slides as reconcile_image_slides,
    validate_images as _validate_images,
)


def resolve_tenant_root() -> str:
    """当前租户存储根 storage/tenants/{tid}；无租户上下文时 _anonymous。

    与 _get_tenant_upload_dir 的租户解析口径一致：tool 执行上下文优先，
    退化 saas request context，最终 _anonymous。
    """
    tenant_id = None
    from src.tools.context import current_tool_execution_context

    context = current_tool_execution_context()
    if context is not None and context.tenant_id:
        tenant_id = context.tenant_id
    if not tenant_id:
        try:
            from src.saas.context import get_current_tenant_id

            tenant_id = get_current_tenant_id()
        except Exception:
            tenant_id = None

    from src.core.storage import get_tenants_storage_root, normalize_tenant_id

    return os.path.join(
        get_tenants_storage_root(), normalize_tenant_id(tenant_id or "_anonymous")
    )


def validate_images(raw_images: list[dict[str, Any]], tenant_root: str | os.PathLike[str] | None = None):
    return _validate_images(raw_images, tenant_root or resolve_tenant_root())


def normalize_spec_image_paths(spec: Any, tenant_root: str | os.PathLike[str] | None = None):
    return _normalize_spec_image_paths(spec, tenant_root or resolve_tenant_root())
