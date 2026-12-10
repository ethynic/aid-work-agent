"""乐享知识库导入适配层（骨架对齐 src/services/tencent_docs/）

- client.LexiangClient：OpenAPI 客户端（token Redis 缓存 + JSON API 解析）
- credentials：租户级 AK/SK 凭据（Fernet 加密，绑定入口限租户管理员）
- import_service：批次预检/创建 + item 执行（page 转 Markdown / file 下载原件）
- 调度器复用 src/services/tencent_docs/import_scheduler.py（DB 类注入）
"""

from .client import (
    LexiangClient,
    LexiangAuthError,
    LexiangCredentials,
    LexiangError,
    LexiangPermissionError,
    LexiangRateLimitError,
)
from .credentials import (
    CredentialsNotBoundError,
    delete_credentials,
    get_credentials,
    get_status,
    save_credentials,
)

__all__ = [
    "LexiangClient",
    "LexiangAuthError",
    "LexiangCredentials",
    "LexiangError",
    "LexiangPermissionError",
    "LexiangRateLimitError",
    "CredentialsNotBoundError",
    "delete_credentials",
    "get_credentials",
    "get_status",
    "save_credentials",
]
