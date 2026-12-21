"""
知识库大文档分块数准入闸门

事故背景（诺度 2026-12-11）：4.78MB xlsx 解析出 40251 个 chunk，同步嵌入
850 万 token 耗时 5-12 分钟，nginx 60s 超时引发用户重试，重复入库两份
（doc 34/35）重复计费。回归点：分块数超限必须在嵌入前拒绝（嵌入是成本
与耗时大头），返回 error_code=document_too_large。

设计：docs/system/knowledge-base/excel-large-upload-memory-audit.md §3 P0-B
"""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

pytestmark = pytest.mark.unit

from src.config.settings import settings
from src.knowledge.parsers import ParsedChunk, ParseResult


def _make_precomputed(n: int):
    return [
        ParsedChunk(text=f"行{i}", metadata={"chunk_type": "excel_row", "row_number": i + 1})
        for i in range(n)
    ]


class TestUploadChunkGate:
    """分块数超限在嵌入前拒绝，返回 document_too_large"""

    @pytest.mark.asyncio
    async def test_reject_over_limit_before_embedding(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings.storage, "max_knowledge_chunks", 5)
        from src.knowledge.service import KnowledgeBaseService

        file_path = tmp_path / "超大.xlsx"
        file_path.write_bytes(b"fake")
        fake_parser = MagicMock()
        fake_parser.parse = AsyncMock(return_value=ParseResult(
            text="原始文本", metadata={}, precomputed_chunks=_make_precomputed(6)))

        with patch("src.knowledge.service.parser_factory.get_parser", return_value=fake_parser), \
             patch("src.knowledge.service.TextEmbeddingV3Client") as mock_emb, \
             patch.object(KnowledgeBaseService, "_validate_sub_category"), \
             patch.object(KnowledgeBaseService, "generate_summary", new=AsyncMock(return_value="")):
            mock_emb.return_value.embed_batch = AsyncMock(return_value=[])
            service = KnowledgeBaseService()
            result = await service.upload_document(
                file_path=str(file_path), file_filename="超大.xlsx",
                tenant_id="t1", source_type="file")

        assert result["success"] is False
        assert result["error_code"] == "document_too_large"
        assert "拆分" in result["error"]
        assert result["document_id"] is None
        # 嵌入前拒绝：不创建 embedding 客户端，不烧 token
        mock_emb.assert_not_called()

    @pytest.mark.asyncio
    async def test_at_limit_passes(self, tmp_path, monkeypatch):
        """恰好达到上限的文档正常走完整链路"""
        monkeypatch.setattr(settings.storage, "max_knowledge_chunks", 5)
        from src.knowledge.service import KnowledgeBaseService

        file_path = tmp_path / "临界.xlsx"
        file_path.write_bytes(b"fake")
        fake_parser = MagicMock()
        fake_parser.parse = AsyncMock(return_value=ParseResult(
            text="原始文本", metadata={}, precomputed_chunks=_make_precomputed(5)))

        def fake_persist(self, **kwargs):
            return 100

        with patch("src.knowledge.service.parser_factory.get_parser", return_value=fake_parser), \
             patch("src.config.settings.get_embedding_api_key", return_value="sk-test"), \
             patch("src.knowledge.service.TextEmbeddingV3Client") as mock_emb, \
             patch("src.knowledge.service.get_vector_db"), \
             patch("src.knowledge.service.ChatRecordDB.create"), \
             patch.object(KnowledgeBaseService, "_validate_sub_category"), \
             patch.object(KnowledgeBaseService, "_get_db_connection", return_value=MagicMock()), \
             patch.object(KnowledgeBaseService, "_record_knowledge_embedding_billing"), \
             patch.object(KnowledgeBaseService, "_persist_document_sync", fake_persist), \
             patch.object(KnowledgeBaseService, "generate_summary", new=AsyncMock(return_value="")):
            mock_emb.return_value.embed_batch = AsyncMock(return_value=[[0.0] * 4] * 5)
            mock_emb.return_value.reset_usage = MagicMock()
            mock_emb.return_value.last_usage_tokens = 10
            service = KnowledgeBaseService()
            result = await service.upload_document(
                file_path=str(file_path), file_filename="临界.xlsx",
                tenant_id="t1", source_type="file")

        assert result["success"] is True
        assert result["document_id"] == 100

    @pytest.mark.asyncio
    async def test_gate_uses_configured_threshold(self, tmp_path, monkeypatch):
        """阈值读 settings.storage.max_knowledge_chunks（可经 STORAGE_MAX_KNOWLEDGE_CHUNKS 覆盖）"""
        monkeypatch.setattr(settings.storage, "max_knowledge_chunks", 3)
        from src.knowledge.service import KnowledgeBaseService

        file_path = tmp_path / "超限.xlsx"
        file_path.write_bytes(b"fake")
        fake_parser = MagicMock()
        fake_parser.parse = AsyncMock(return_value=ParseResult(
            text="原始文本", metadata={}, precomputed_chunks=_make_precomputed(4)))

        with patch("src.knowledge.service.parser_factory.get_parser", return_value=fake_parser), \
             patch("src.knowledge.service.TextEmbeddingV3Client") as mock_emb, \
             patch.object(KnowledgeBaseService, "_validate_sub_category"), \
             patch.object(KnowledgeBaseService, "generate_summary", new=AsyncMock(return_value="")):
            service = KnowledgeBaseService()
            result = await service.upload_document(
                file_path=str(file_path), file_filename="超限.xlsx",
                tenant_id="t1", source_type="file")

        assert result["success"] is False
        assert result["error_code"] == "document_too_large"
        assert "上限 3" in result["error"]
        mock_emb.assert_not_called()
