"""兼容旧 PPT 模块的导入路径。"""

from src.services.ppt.html_exporter import (
    HtmlExportDependencyError as HtmlExportDependencyError,
    HtmlExportError as HtmlExportError,
    HtmlExportResult as HtmlExportResult,
    HtmlExportSecurityError as HtmlExportSecurityError,
    HtmlExportTimeoutError as HtmlExportTimeoutError,
    HtmlExporter as HtmlExporter,
    HtmlScreenshot as HtmlScreenshot,
)
