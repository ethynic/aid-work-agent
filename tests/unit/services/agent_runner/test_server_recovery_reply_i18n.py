"""server_recovery_reply 核对问题/选项 i18n（P2-2：外部核对流程硬编码中文）。

契约：
- 核对问题与选项 label 按作用域 A 链（users.locale > tenants.default_locale > zh-CN）
  渲染；identity 缺失或 DB 异常 fail-open 回落 zh-CN。
- 回复校验（validate_reply 自由文本分支）接受全语言 label 并集——英文界面可能
  回填 zh label（存量快照/渠道侧），反之亦然；选项键（q1oN）与数字索引匹配不变。
- _operation_label 的会话任务/发邮件/HTTP 三类操作名随语言渲染；脱敏正则不变。
"""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.agent

from src.services.agent_runner import server_recovery_reply as srr


def _identity(user_id=None, tenant_id=None):
    return SimpleNamespace(user_id=user_id, tenant_id=tenant_id, source='chat',
                           session_kind='web', session_id='s1', execution_id='exec-1')


class TestChoiceLabels:
    def test_labels_zh_by_default_without_identity(self):
        """无用户/租户身份时 fail-open 回落 zh-CN（与存量快照兼容）。"""
        state = SimpleNamespace(identity=_identity())
        assert srr._ui_locale(state) == 'zh-CN'
        assert srr._labels('zh-CN') == {'confirmed_done': '已完成',
                                        'retry': '未完成，按原操作重试',
                                        'skipped': '无法确认，跳过此步骤'}

    def test_labels_en(self):
        assert srr._labels('en')['skipped'] == 'Cannot confirm -- skip this step'

    def test_all_choice_texts_union_covers_both_locales(self):
        for choice in srr._CHOICE_KEYS:
            texts = srr._all_choice_texts(choice)
            assert srr._label(choice, 'zh-CN') in texts
            assert srr._label(choice, 'en') in texts


class TestOperationLabel:
    def test_session_task(self):
        call = SimpleNamespace(name='session_task_publish', arguments={})
        assert srr._operation_label(call, None, 'task-42', 'zh-CN') == '发布会话任务（任务编号 task-42）'
        assert srr._operation_label(call, None, 'task-42', 'en') == 'publish session task (task task-42)'

    def test_email_with_recipient_and_subject(self):
        call = SimpleNamespace(name='email_process',
                               arguments={'action': 'send', 'to': 'a@b.com,c@d.com', 'subject': '报价单'})
        label = srr._operation_label(call, None, None, 'zh-CN')
        assert label == '发送邮件（收件人 a@b.com 等 2 人，主题《报价单》）'
        label_en = srr._operation_label(call, None, None, 'en')
        assert label_en == 'Send email (recipient a@b.com (2 recipients in total), subject "报价单")'

    def test_email_subject_with_secret_masked(self):
        call = SimpleNamespace(name='email_process',
                               arguments={'action': 'send', 'to': 'a@b.com', 'subject': 'my api-key inside'})
        assert srr._operation_label(call, None, None, 'zh-CN') == '发送邮件（收件人 a@b.com）'

    def test_http_api(self):
        call = SimpleNamespace(name='http_api', arguments={'method': 'post', 'url': 'https://api.example.com/v1'})
        assert srr._operation_label(call, None, None, 'zh-CN') == '发送 HTTP POST 请求（api.example.com）'
        assert srr._operation_label(call, None, None, 'en') == 'Send HTTP POST request to api.example.com'

    def test_fallback_name_passthrough(self):
        call = SimpleNamespace(name='other_tool', arguments={})
        assert srr._operation_label(call, 'run skill quotation-pricing', None, 'en') == \
            'run skill quotation-pricing'


class TestExternalCheckQuestion:
    @pytest.mark.asyncio
    async def test_question_and_options_render_in_resolved_locale(self):
        """locale 解析为 en 时问题与选项均为英文；wait 语义（choices 键）不变。"""
        state = SimpleNamespace(identity=_identity(user_id='u1', tenant_id='t1'), execution_id='exec-1')

        class _FakeAskUserTool:
            async def execute(self, **kwargs):
                q = kwargs['questions'][0]
                return {'success': True,
                        'form': {'questions': [{**q, 'question_id': 'q1'}]}}

        with patch('src.services.locale_resolver.resolve_user_locale', return_value='en') as mock_locale, \
             patch('src.tools.agent.ask_user_tool.AskUserTool', _FakeAskUserTool):
            result = await srr.request_external_check(
                state, SimpleNamespace(id='call-1', name='unknown_tool', arguments={}),
                SimpleNamespace(runner_id='r1', number=1), 'run skill web-search-pro')
        assert result.wait['kind'] == 'clarification'
        assert result.wait['recovery_reply']['choices'] == ['confirmed_done', 'skipped']
        question = result.wait['question']
        assert question.startswith('The operation "run skill web-search-pro" was interrupted')
        labels = [option['label'] for option in result.wait['form']['questions'][0]['options']]
        assert labels == ['Confirmed done', 'Cannot confirm -- skip this step']
        mock_locale.assert_called_once_with('u1', 't1')

    @pytest.mark.asyncio
    async def test_question_zh_without_identity(self):
        state = SimpleNamespace(identity=_identity(), execution_id='exec-1')

        class _FakeAskUserTool:
            async def execute(self, **kwargs):
                return {'success': True, 'form': {'questions': [kwargs['questions'][0]]}}

        with patch('src.tools.agent.ask_user_tool.AskUserTool', _FakeAskUserTool):
            result = await srr.request_external_check(
                state, SimpleNamespace(id='call-1', name='unknown_tool', arguments={}),
                SimpleNamespace(runner_id='r1', number=1), 'run skill web-search-pro')
        assert '执行时服务发生中断' in result.wait['question']
        assert result.wait['form']['questions'][0]['options'][0]['label'] == '已完成'


class TestReplyMatching:
    # validate_reply 的自由文本分支要求 wait['form'] 存在（AskUserTool 生成的
    # wait 均携带 form）；空 form 时 canonical_text 不参与匹配，仅 label 并集生效
    _WAIT = {'kind': 'clarification', 'form': {},
             'recovery_reply': {'purpose': srr.EXTERNAL_WAIT,
                                'choices': ['confirmed_done', 'skipped']}}

    def test_validate_reply_accepts_en_label_text(self):
        """自由文本回复按全语言 label 并集匹配：英文界面回英文 label 命中。"""
        payload = {'answer': 'Cannot confirm -- skip this step'}
        decision = srr.validate_reply(None, {'attempt': 1}, self._WAIT, payload)
        assert decision == {'decision': 'skipped'}

    def test_validate_reply_still_accepts_zh_label_text(self):
        """存量中文 label（历史快照）继续可匹配，不回归。"""
        payload = {'answer': ' 无法确认，跳过此步骤 '}
        decision = srr.validate_reply(None, {'attempt': 1}, self._WAIT, payload)
        assert decision == {'decision': 'skipped'}
