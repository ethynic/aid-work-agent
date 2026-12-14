"""Markdown-to-Word image resolution without rewriting source text."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core import image_asset
from src.tools.word.md_to_word import convert, convert_async


pytestmark = pytest.mark.tools


@pytest.mark.asyncio
async def test_convert_async_uses_alt_when_remote_image_download_fails(monkeypatch):
    registry = MagicMock(fetch_to_local=AsyncMock(side_effect=OSError("fixture unavailable")))
    monkeypatch.setattr(image_asset, "get_image_registry", lambda: registry)
    source = "https://images.example/missing.png"

    doc = await convert_async(f"![Missing photo]({source})", tenant_id="tenant_a", user_id="user_b")

    registry.fetch_to_local.assert_awaited_once_with(
        source, tenant_id="tenant_a", user_id="user_b", public_only=True,
    )
    assert [p.text for p in doc.paragraphs] == ["Missing photo"]
    assert not doc.inline_shapes


@pytest.mark.asyncio
async def test_convert_async_without_tenant_does_not_fetch_remote_images(monkeypatch):
    get_registry = MagicMock()
    monkeypatch.setattr(image_asset, "get_image_registry", get_registry)

    doc = await convert_async("![Draft photo](https://images.example/photo.png)")

    get_registry.assert_not_called()
    assert [p.text for p in doc.paragraphs] == ["Draft photo"]
    assert not doc.inline_shapes


def test_sync_convert_without_tenant_keeps_local_image_support(tmp_path):
    from PIL import Image

    photo = tmp_path / "photo.png"
    Image.new("RGB", (2, 1)).save(photo)
    doc = convert(f"![Draft photo]({photo.as_posix()})", template="default.docx")

    assert len(doc.inline_shapes) == 1
    assert doc.paragraphs[-1].text == "Draft photo"
