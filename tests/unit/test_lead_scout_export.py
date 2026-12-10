"""AI寻客记录导出单测：_write_rows_to_xlsx 流式写 + 标签翻译口径

命名游标流式拉行（_stream_rows_to_xlsx）依赖真实 PG，归 SQL 集成层；
这里覆盖纯逻辑：write_only 工作簿生成、中文列头、枚举标签、明文导出口径。
"""

import io
from datetime import datetime

import openpyxl
import pytest

from src.api.lead_scout import (
    _EXPORT_COLUMNS,
    _EXPORT_STATUS_LABELS,
    _write_rows_to_xlsx,
)

pytestmark = pytest.mark.tools


def _fake_row(**overrides):
    row = {
        "id": 1,
        "company_name": "苏州贝之特真空设备有限公司",
        "contact_name": "饶平华",
        "title": "法定代表人",
        "channel": "call",
        "value": "13914076689",  # 导出必须明文（列表接口才是掩码）
        "phone_type": "mobile",
        "country": "中国",
        "city": "苏州",
        "industry": "真空设备",
        "status": "ready",
        "status_note": "",
        "source": "directory",
        "source_url": "https://www.b2b168.com/detail/1",
        "evidence": "页面同页：法定代表人 饶平华 电话 13914076689",
        "created_at": datetime(2026, 12, 8, 10, 54, 21),
    }
    row.update(overrides)
    return row


class TestWriteRowsToXlsx:
    def _read_workbook(self, rows):
        buf, total = _write_rows_to_xlsx(iter(rows))
        assert total == len(rows)
        wb = openpyxl.load_workbook(io.BytesIO(buf.getvalue()))
        return wb

    def test_headers_and_row_values(self):
        wb = self._read_workbook([_fake_row()])
        ws = wb["寻客记录"]
        headers = [c.value for c in ws[1]]
        assert headers == [h for h, _ in _EXPORT_COLUMNS]
        first = [c.value for c in ws[2]]
        by_col = dict(zip(headers, first))
        assert by_col["公司"] == "苏州贝之特真空设备有限公司"
        assert by_col["号码/邮箱"] == "13914076689"  # 明文，不掩码
        assert by_col["联系方式类型"] == "电话"
        assert by_col["号码类型"] == "手机"
        assert by_col["校验状态"] == "校验通过"
        assert by_col["导入时间"] == "2026-12-08 10:54:21"

    def test_unknown_enum_values_fall_back_to_raw(self):
        wb = self._read_workbook([
            _fake_row(channel="weird", phone_type="??", status="??"),
        ])
        ws = wb["寻客记录"]
        headers = [c.value for c in ws[1]]
        row = dict(zip(headers, [c.value for c in ws[2]]))
        assert row["联系方式类型"] == "weird"
        assert row["号码类型"] == "??"
        assert row["校验状态"] == "??"

    def test_empty_export_produces_header_only(self):
        wb = self._read_workbook([])
        ws = wb["寻客记录"]
        assert ws.max_row == 1
        assert [c.value for c in ws[1]] == [h for h, _ in _EXPORT_COLUMNS]

    def test_status_labels_cover_all_known_values(self):
        assert set(_EXPORT_STATUS_LABELS) == {
            "ready", "needs_verification", "suppressed", "company_cap"}
