"""web_c 渠道顾问二维码落库前处理单元测试（2026-12-07）

验证 _apply_web_c_advisor_qr：
- base64（含 data URL 前缀）注册 ImageRegistry -> advisor_qr_file_id，base64 键不落库
- 魔数/大小校验（png/jpg、1MB 上限）
- 替换/清空清理旧资产；未上传时按提交值规整
"""
import base64
import pytest
from unittest.mock import AsyncMock, patch

pytestmark = [pytest.mark.unit, pytest.mark.api]

from src.saas.api.channel_config import (
    ApiError,
    _apply_web_c_advisor_qr,
)

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _png_b64(size_bytes=100) -> str:
    return base64.b64encode(_PNG_MAGIC + b"\x00" * (size_bytes - 8)).decode()


def _jpg_b64() -> str:
    return base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 96).decode()


class TestApplyWebCAdvisorQr:
    @pytest.mark.asyncio
    async def test_png_base64_registers_and_pops_key(self):
        config = {"advisor_qr_base64": _png_b64()}
        with patch("src.saas.api.wecom_kf_account._register_employee_qr",
                   new=AsyncMock(return_value="file_new")) as mock_reg, \
                patch("src.saas.api.wecom_kf_account._cleanup_employee_qr", new=AsyncMock()) as mock_clean:
            await _apply_web_c_advisor_qr(config, {}, "t1", "admin_1")

        assert mock_reg.await_count == 1
        assert config["advisor_qr_file_id"] == "file_new"
        assert "advisor_qr_base64" not in config
        mock_clean.assert_not_called()

    @pytest.mark.asyncio
    async def test_data_url_prefix_stripped(self):
        config = {"advisor_qr_base64": f"data:image/png;base64,{_png_b64()}"}
        with patch("src.saas.api.wecom_kf_account._register_employee_qr",
                   new=AsyncMock(return_value="file_new")), \
                patch("src.saas.api.wecom_kf_account._cleanup_employee_qr", new=AsyncMock()):
            await _apply_web_c_advisor_qr(config, {}, "t1", "admin_1")
        assert config["advisor_qr_file_id"] == "file_new"

    @pytest.mark.asyncio
    async def test_jpg_accepted_webp_rejected(self):
        config = {"advisor_qr_base64": _jpg_b64()}
        with patch("src.saas.api.wecom_kf_account._register_employee_qr",
                   new=AsyncMock(return_value="file_jpg")), \
                patch("src.saas.api.wecom_kf_account._cleanup_employee_qr", new=AsyncMock()):
            await _apply_web_c_advisor_qr(config, {}, "t1", "admin_1")
        assert config["advisor_qr_file_id"] == "file_jpg"

        bad = {"advisor_qr_base64": base64.b64encode(b"GIF89a" + b"\x00" * 94).decode()}
        with pytest.raises(ApiError):
            await _apply_web_c_advisor_qr(bad, {}, "t1", "admin_1")

    @pytest.mark.asyncio
    async def test_oversized_rejected(self):
        big = {"advisor_qr_base64": _png_b64(1024 * 1024 + 1)}
        with pytest.raises(ApiError):
            await _apply_web_c_advisor_qr(big, {}, "t1", "admin_1")

    @pytest.mark.asyncio
    async def test_replace_cleans_old_asset(self):
        config = {"advisor_qr_base64": _png_b64()}
        existing = {"advisor_qr_file_id": "file_old"}
        with patch("src.saas.api.wecom_kf_account._register_employee_qr",
                   new=AsyncMock(return_value="file_new")), \
                patch("src.saas.api.wecom_kf_account._cleanup_employee_qr",
                      new=AsyncMock()) as mock_clean:
            await _apply_web_c_advisor_qr(config, existing, "t1", "admin_1")
        mock_clean.assert_awaited_once_with("file_old")

    @pytest.mark.asyncio
    async def test_clear_removes_old_asset(self):
        """前端清空（file_id 空串且无 base64）-> 清理旧资产，落库空串"""
        config = {"advisor_qr_file_id": ""}
        existing = {"advisor_qr_file_id": "file_old"}
        with patch("src.saas.api.wecom_kf_account._register_employee_qr", new=AsyncMock()) as mock_reg, \
                patch("src.saas.api.wecom_kf_account._cleanup_employee_qr",
                      new=AsyncMock()) as mock_clean:
            await _apply_web_c_advisor_qr(config, existing, "t1", "admin_1")
        mock_reg.assert_not_called()
        mock_clean.assert_awaited_once_with("file_old")
        assert config["advisor_qr_file_id"] == ""

    @pytest.mark.asyncio
    async def test_no_upload_keeps_submitted_file_id(self):
        """无 base64 且 file_id 未变：保持提交值，不触发注册与清理"""
        config = {"advisor_qr_file_id": "file_keep"}
        existing = {"advisor_qr_file_id": "file_keep"}
        with patch("src.saas.api.wecom_kf_account._register_employee_qr", new=AsyncMock()) as mock_reg, \
                patch("src.saas.api.wecom_kf_account._cleanup_employee_qr", new=AsyncMock()) as mock_clean:
            await _apply_web_c_advisor_qr(config, existing, "t1", "admin_1")
        mock_reg.assert_not_called()
        mock_clean.assert_not_called()
        assert config["advisor_qr_file_id"] == "file_keep"
