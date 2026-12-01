"""带 error_code 的 API 错误辅助（设计见 docs/system/design-i18n-multilanguage-support.md §5.2）。

- ApiError 继承 HTTPException，保持既有 `except HTTPException` 兼容
- 响应体统一结构：{"success": False, "error_code": ..., "error": 原文,
  "detail": 原文, "debug": 脱敏后调试信息}——detail 键与 error 同值，
  兼容现有前端 `body.detail || body.error` 的读取习惯
- error_code 取值必须来自 src/saas/models/enums.py 的 ErrorCode 枚举，
  前端 frontend/web/i18n/errorCodes.ts 按 code 本地化，无映射回退 error 原文
"""

from typing import Optional

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from src.utils import sanitize_error_info


class ApiError(HTTPException):
    """带 error_code 的 API 错误（设计 §5.2）

    :param status_code: HTTP 状态码（不改既有接口的状态码约定）
    :param error: 中文错误原文（保留作 fallback 与日志）
    :param error_code: 机器可读错误码，取值见 ErrorCode 枚举；None 时响应体省略该字段
    :param debug: 调试信息，响应前经 sanitize_error_info 脱敏
    """

    def __init__(
        self,
        status_code: int,
        error: str,
        error_code: Optional[str] = None,
        debug: Optional[str] = None,
    ):
        super().__init__(status_code=status_code, detail=error)
        self.error_code = error_code
        self.debug = debug


def install_api_error_handler(app) -> None:
    """注册 ApiError 的异常处理器（main.py 生命周期调用一次）"""

    @app.exception_handler(ApiError)
    async def api_error_handler(request, exc: ApiError):
        content = {
            "success": False,
            "error": str(exc.detail),
            # detail 与 error 同值：兼容现有前端 body.detail || body.error 读取习惯
            "detail": str(exc.detail),
            "debug": sanitize_error_info(exc.debug or ""),
        }
        if exc.error_code:
            content["error_code"] = exc.error_code
        return JSONResponse(status_code=exc.status_code, content=content)
