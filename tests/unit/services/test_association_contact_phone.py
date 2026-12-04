"""协会联系电话共享工具：手机/座机识别、标准化、候选提取与脱敏。"""

import pytest

from src.services.association_profile_extractor import (
    classify_contact_phone,
    extract_landline_candidates,
    extract_mobile_candidates,
    is_valid_mobile,
    normalize_contact_phone,
    normalize_landline,
    redact_contact_phones,
)


pytestmark = pytest.mark.unit


def test_is_valid_mobile_accepts_eleven_digits_and_strips_separators():
    assert is_valid_mobile("13812345678") is True
    assert is_valid_mobile(" 138 1234-5678 ") is True
    assert is_valid_mobile("185－1159－7486") is True
    assert is_valid_mobile("12812345678") is False
    assert is_valid_mobile("1381234567") is False
    assert is_valid_mobile("010-12345678") is False


def test_normalize_landline_supports_parenthesized_area_and_host_separators():
    assert normalize_landline("（010）1234 5678") == "010-12345678"
    assert normalize_landline("(021) 12345678") == "021-12345678"
    assert normalize_landline("010 12345678") == "010-12345678"
    assert normalize_landline("010－1234－5678") == "010-12345678"
    assert normalize_landline("0571-88888888 转 801") == "0571-88888888转801"
    assert normalize_landline("0571-88888888-801") == "0571-88888888转801"
    assert normalize_landline("0571-88888888 ext.801") == "0571-88888888转801"
    assert normalize_landline("0571-88888888分机801") == "0571-88888888转801"
    assert normalize_landline("0571-1234567") == "0571-1234567"


def test_normalize_landline_rejects_numbers_without_valid_area_code():
    assert normalize_landline("12345678") is None
    assert normalize_landline("400-1234567") is None
    assert normalize_landline("800-1234567") is None
    assert normalize_landline("021-6666666") is None
    assert normalize_landline("010-1234567") is None
    assert normalize_landline("13812345678") is None
    assert normalize_landline("2026-12-04") is None
    assert normalize_landline("110123456789012345") is None


def test_classify_contact_phone_splits_mobile_and_landline():
    assert classify_contact_phone(" 13812345678 ") == "mobile"
    assert classify_contact_phone("185 1159 7486") == "mobile"
    assert classify_contact_phone("010-12345678") == "landline"
    assert classify_contact_phone("0571-1234567转801") == "landline"
    assert classify_contact_phone("400-1234567") is None
    assert classify_contact_phone(None) is None
    assert classify_contact_phone("") is None


def test_normalize_contact_phone_normalizes_mobile_and_landline():
    assert normalize_contact_phone("185 1159-7486") == "18511597486"
    assert normalize_contact_phone("（010）1234 5678") == "010-12345678"
    assert normalize_contact_phone("0571-88888888 转 801") == "0571-88888888转801"
    assert normalize_contact_phone("400-1234567") is None
    assert normalize_contact_phone(None) is None


def test_extract_mobile_candidates_dedupes_and_keeps_order():
    text = "张三 13812345678；李四 13900000000； again 13812345678"
    assert extract_mobile_candidates(text) == ["13812345678", "13900000000"]


def test_extract_landline_candidates_dedupes_and_keeps_order():
    text = (
        "办公室 010-12345678；传真同号 010 1234 5678；"
        "会员部 0571-88888888转801；重复 010-12345678"
    )
    assert extract_landline_candidates(text) == [
        "010-12345678",
        "0571-88888888转801",
    ]


def test_extract_landline_candidates_skips_fax_only_occurrences():
    text = (
        "传真：010-87654321\n"
        "秘书处电话：010-87654321\n"
        "会员部传真 0571-12345678"
    )
    assert extract_landline_candidates(text, skip_fax_lines=True) == [
        "010-87654321"
    ]
    assert extract_landline_candidates(text, skip_fax_lines=False) == [
        "010-87654321",
        "0571-12345678",
    ]


def test_extract_landline_candidates_skips_fax_lines_marks_all_fax_numbers():
    text = "Fax: 021-66000000\n传真 010-12345678"
    assert extract_landline_candidates(text, skip_fax_lines=True) == []


def test_redact_contact_phones_masks_mobile_and_landline_with_extension():
    text = (
        "手机 13812345678；座机 010-12345678转801；"
        "七位座机 0571-1234567；无关 400-1234567"
    )
    redacted = redact_contact_phones(text)
    assert "13812345678" not in redacted
    assert "138****5678" in redacted
    assert "010-12345678" not in redacted
    assert "010-****5678" in redacted
    assert "转801" not in redacted
    assert "0571-***4567" in redacted
    assert "400-1234567" in redacted
