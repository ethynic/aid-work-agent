"""wechat_rpa 每日总结通知事件单测（简版每日总结，2026-12-25）：
参数校验、站内信/外发渲染、发布参数 gate。"""

from unittest.mock import patch

import pytest
from pydantic import ValidationError

from src.notifications.events import (EVENTS, WechatRpaDailySummaryParameters,
                                      render_inbox_text)

PARAMS = {'summary_date': '2026-12-24', 'generated': 3, 'failed': 1,
          'digest': '「客户群」客户咨询了产品价格'}


class TestDailySummaryEvent:
    def test_registered(self):
        assert 'wechat_rpa.daily_summary' in EVENTS.definitions

    def test_params_validation(self):
        parsed = WechatRpaDailySummaryParameters(**PARAMS)
        assert parsed.generated == 3 and parsed.failed == 1
        with pytest.raises(ValidationError):
            WechatRpaDailySummaryParameters(**dict(PARAMS, summary_date='20261224'))

    def test_inbox_render_with_failure_and_digest(self):
        title, body = render_inbox_text('wechat_rpa.daily_summary', PARAMS)
        assert title == '微信渠道每日总结'
        assert '2026-12-24' in body and '3 个会话日报' in body
        assert '1 个会话生成失败' in body
        assert '「客户群」客户咨询了产品价格' in body

    def test_inbox_render_no_failure_no_digest(self):
        params = dict(PARAMS, failed=0, digest='')
        _, body = render_inbox_text('wechat_rpa.daily_summary', params)
        assert '生成失败' not in body
        assert body.strip().endswith('个会话日报。')

    def test_preset_rule_registered(self):
        from src.notifications.repository import PRESET_RULES, RULE_EVENT_TYPES
        assert any(event == 'wechat_rpa.daily_summary' and name == '微信渠道每日总结'
                   for event, name, _c, _m in PRESET_RULES)
        assert 'wechat_rpa.daily_summary' in RULE_EVENT_TYPES

    def test_publish_daily_summary_gates(self):
        from src.notifications.wechat_rpa_producer import publish_daily_summary
        # 空 tenant_id 直接 False
        assert publish_daily_summary('', '2026-12-24', generated=1, failed=0) is False
        # tenant_events_enabled 关闭时静默跳过
        with patch('src.notifications.wechat_rpa_producer.notification_repository') as repo:
            repo.return_value.config.tenant_events_enabled = False
            assert publish_daily_summary('t1', '2026-12-24',
                                         generated=1, failed=0) is False
