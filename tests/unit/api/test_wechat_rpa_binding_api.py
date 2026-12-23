"""wechat_rpa 绑定管理 API 单测（M5）：

- _normalize_wechat_rpa_config：trigger_mode 白名单 / monitored_targets 去重规整 /
  token 明文剔除
- _generate_connector_token：明文与 sha256 哈希配对（verify_connector_token 可验）
- 状态机流转表：submit/disable/enable 的 from→to 合法性
- 草稿确认/丢弃：隔离库用例见 tests/integration/test_wechat_rpa_outbound_sql.py
  （本文件为纯函数层，不起 FastAPI）

参照 tests/unit/api 现有手法，直接调用模块级纯函数。
"""
import pytest

from src.saas.api import channel_config as cc
from src.channels.wechat_rpa.pipeline import verify_connector_token


class TestNormalizeWechatRpaConfig:
    def test_defaults_and_dedup(self):
        cfg = {
            "trigger_mode": "",
            "monitored_targets": [
                {"chat_id": "1@chatroom", "chat_name": "群1"},
                {"chat_id": "1@chatroom", "chat_name": "重复"},
                {"chat_id": "wxid_1", "chat_name": "单聊"},
                {"chat_id": "", "chat_name": "无效"},
                "not-a-dict",
            ],
            "connector_token": "should-be-dropped",
        }
        cc._normalize_wechat_rpa_config(cfg)
        assert cfg["trigger_mode"] == "mention_or_business"
        assert [t["chat_id"] for t in cfg["monitored_targets"]] == ["1@chatroom", "wxid_1"]
        assert cfg["monitored_targets"][0]["target_type"] == "group"
        assert cfg["monitored_targets"][1]["target_type"] == "direct"
        assert "connector_token" not in cfg

    def test_invalid_trigger_mode_rejected(self):
        from src.api.api_errors import ApiError
        with pytest.raises(ApiError) as exc:
            cc._normalize_wechat_rpa_config({"trigger_mode": "everything"})
        assert exc.value.status_code == 400

    def test_targets_must_be_list(self):
        from src.api.api_errors import ApiError
        with pytest.raises(ApiError) as exc:
            cc._normalize_wechat_rpa_config({"monitored_targets": "1@chatroom"})
        assert exc.value.status_code == 400


class TestGenerateConnectorToken:
    def test_token_hash_pairing(self):
        token, token_hash = cc._generate_connector_token()
        assert token_hash.startswith("sha256:")
        assert verify_connector_token({"connector_token_hash": token_hash}, token)
        assert not verify_connector_token({"connector_token_hash": token_hash}, "wrong-token")
        # 两次生成不同
        token2, _ = cc._generate_connector_token()
        assert token != token2


class TestStatusTransitions:
    def test_submit_only_from_draft(self):
        rule = cc._WECHAT_RPA_TRIGGER_MODES  # 引用模块常量确认存在
        assert "mention_or_business" in rule
        from src.saas.api.wechat_rpa_admin import STATUS_TRANSITIONS
        assert STATUS_TRANSITIONS["submit"]["from"] == ("draft",)
        assert STATUS_TRANSITIONS["submit"]["to"] == "pending"
        assert "active" in STATUS_TRANSITIONS["disable"]["from"]
        assert STATUS_TRANSITIONS["disable"]["to"] == "disabled"
        assert STATUS_TRANSITIONS["enable"]["from"] == ("disabled",)
        assert STATUS_TRANSITIONS["enable"]["to"] == "pending"
