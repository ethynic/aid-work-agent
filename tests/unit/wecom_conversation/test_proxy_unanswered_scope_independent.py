"""P81 独立验证：unanswered 只列本批待处理入站的规则仅由 unanswered_policy 驱动。

独立于 test_proxy_prepared.py 的既有用例：直接构造快照调用渲染函数，
证明规则的出现与否只取决于 input_snapshot.unanswered_policy，
与 repeat_policy/mention_policy 是否存在无关，并核对规则文本与普通路径的落点。
"""

from unittest.mock import Mock

import pytest

from src.wecom_conversation import proxy_dispatcher


def _batch(reply_mode=None, snapshot=None):
    """最小可渲染批次；reply_mode=None 走普通路径，'prepare' 走准备路径。"""
    return {'tenant_id': 'tenant', 'id': 1, 'task_id': 2, 'session': 'group', 'batch_end_msg_id': 102,
            'agent_id': 'assistant', 'web_session_id': 'web', 'device_id': 'device', 'reply_mode': reply_mode,
            'instruction_snapshot': '', 'submit_text': '本批提交意图',
            'input_snapshot': snapshot if snapshot is not None else {}}


@pytest.mark.parametrize('reply_mode', [None, 'prepare'])
def test_rule_depends_only_on_unanswered_policy(reply_mode):
    """旧快照缺少 repeat_policy/mention_policy：无 unanswered_policy 不含规则，补上后恰好一次。"""
    legacy_prompts = proxy_dispatcher.build_submit_body(_batch(reply_mode))['prompt_augmentations'][1]
    assert proxy_dispatcher._UNANSWERED_RULE not in legacy_prompts
    inbound = _batch(reply_mode, {'unanswered_policy': 'inbound_only'})
    assert 'repeat_policy' not in inbound['input_snapshot'] and 'mention_policy' not in inbound['input_snapshot']
    prompts = proxy_dispatcher.build_submit_body(inbound)['prompt_augmentations'][1]
    assert prompts.count(proxy_dispatcher._UNANSWERED_RULE) == 1


def test_rule_text_segments():
    """规则文本包含本批待处理入站、不再列入 unanswered、不在回复正文复述三段约束。"""
    rule = proxy_dispatcher._UNANSWERED_RULE
    for expected in ('本批待处理入站', '不再列入 unanswered', '不要在回复正文里复述'):
        assert expected in rule
    # 规则同时约束 replies 引用与 unanswered 两处的消息 ID 范围。
    assert 'replies 引用的消息 ID 和 unanswered 的 msg_id' in rule


@pytest.mark.parametrize('snapshot', [
    {'unanswered_policy': 'inbound_only'},
    {'reply_policy': 'ai_decides', 'audience_policy': 'platform_neutral',
     'repeat_policy': 'answer_again', 'mention_policy': 'mentions_only',
     'unanswered_policy': 'inbound_only'},
])
def test_normal_path_rule_sits_after_no_reply_clause(snapshot):
    """普通路径：规则位于“全批无需回复时 replies 为空数组”之后且是纪律文本结尾。"""
    discipline = proxy_dispatcher.reply_discipline_augmentation(_batch(None, snapshot))
    assert discipline.count(proxy_dispatcher._UNANSWERED_RULE) == 1
    assert discipline.index('全批无需回复时 replies 为空数组') < discipline.index(proxy_dispatcher._UNANSWERED_RULE)
    assert discipline.endswith('\n' + proxy_dispatcher._UNANSWERED_RULE)


def test_normal_path_rule_precedes_audience_block():
    """普通路径完整提交体：规则在免回复条款之后、平台中立块之前，全篇恰好一次。"""
    snapshot = {'reply_policy': 'ai_decides', 'audience_policy': 'platform_neutral',
                'repeat_policy': 'answer_again', 'mention_policy': 'mentions_only',
                'unanswered_policy': 'inbound_only'}
    prompts = proxy_dispatcher.build_submit_body(_batch(None, snapshot))['prompt_augmentations'][1]
    rule = proxy_dispatcher._UNANSWERED_RULE
    assert prompts.count(rule) == 1
    assert prompts.index('全批无需回复时 replies 为空数组') < prompts.index(rule)
    assert prompts.index(rule) < prompts.index('本批逐条判断服务对象')


@pytest.mark.asyncio
@pytest.mark.parametrize('reply_mode', [None, 'prepare'])
async def test_resolve_freezes_unanswered_policy_for_snapshot_missing_other_policies(monkeypatch, reply_mode):
    """端到端：预提交快照只有本批消息（无 repeat/mention），解析提交文本后冻结 unanswered_policy。"""
    monkeypatch.setattr(proxy_dispatcher, '_persist_submit_text', Mock())
    batch = _batch(reply_mode)
    del batch['submit_text']
    batch['input_snapshot'] = {'messages': [{'msg_id': 102}]}
    text = await proxy_dispatcher._resolve_submit_text(batch)
    assert batch['input_snapshot']['unanswered_policy'] == 'inbound_only'
    prompts = proxy_dispatcher.build_submit_body({**batch, 'submit_text': text})['prompt_augmentations'][1]
    assert prompts.count(proxy_dispatcher._UNANSWERED_RULE) == 1
