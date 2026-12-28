"""Runtime 插件清单验签失败日志：退役 provider 去重降噪，常规失败保持 WARNING"""

import json

import pytest
from loguru import logger

from src.local_tools.plugin_manifests import (
    _RETIRED_PROVIDER_LOGGED,
    sync_plugin_manifests,
)
from tests.fixtures.runtime_plugin_registry import signed_registry


@pytest.fixture(autouse=True)
def _clear_retired_logged():
    _RETIRED_PROVIDER_LOGGED.clear()
    yield
    _RETIRED_PROVIDER_LOGGED.clear()


@pytest.fixture
def log_records():
    records = []
    sink_id = logger.add(lambda message: records.append(message), level='DEBUG')
    yield records
    logger.remove(sink_id)


def _rewrite_trust_roots(root, providers):
    """覆盖 fixture 写出的信任根文件，模拟当前信任根不再覆盖某些 provider（插件退役）。"""
    trust = json.loads((root / 'trust-roots.json').read_text(encoding='utf8'))
    trust['roots'] = [r for r in trust['roots'] if r['providers'][0] in providers]
    (root / 'trust-roots.json').write_text(json.dumps(trust, ensure_ascii=False), encoding='utf8')


def _warning_messages(records):
    return [r.record['message'] for r in records if r.record['level'].name == 'WARNING']


def _debug_messages(records):
    return [r.record['message'] for r in records if r.record['level'].name == 'DEBUG']


def test_retired_provider_logged_once(tmp_path, log_records):
    """信任根已移除的 provider：首次 WARNING，其后心跳重试降级 DEBUG；missing 语义不变"""
    sign = signed_registry(tmp_path, provider='weixin')
    manifest = sign({'name': 'weixin_action', 'type': 'object'})
    digest = manifest['envelope']['manifest_digest']
    _rewrite_trust_roots(tmp_path, {'wecom'})  # 信任根只覆盖 wecom，weixin 已退役

    capabilities = {'plugin_manifest_digests': {'weixin': digest}}
    bundles = {'weixin': manifest}

    _, missing = sync_plugin_manifests(str(tmp_path / 'trust-roots.json'), 'device-1',
                                       capabilities, None, bundles)
    assert missing == ['weixin']
    warnings = _warning_messages(log_records)
    assert len(warnings) == 1
    assert '已退役' in warnings[0]
    assert 'provider=weixin' in warnings[0]

    # 第二轮心跳（5 秒后）：不再产生新 WARNING，降级 DEBUG
    _, missing = sync_plugin_manifests(str(tmp_path / 'trust-roots.json'), 'device-1',
                                       capabilities, None, bundles)
    assert missing == ['weixin']
    assert len(_warning_messages(log_records)) == 1
    debugs = _debug_messages(log_records)
    assert len(debugs) == 1 and '已退役' in debugs[0]


def test_retired_provider_new_digest_rewarns(tmp_path, log_records):
    """插件清单变化（digest 变化）时重新告警一次，避免长期静默掩盖新版本残留"""
    sign = signed_registry(tmp_path, provider='weixin')
    manifest_a = sign({'name': 'weixin_action', 'type': 'object'})
    manifest_b = sign({'name': 'weixin_action_v2', 'type': 'object'})  # 清单内容变化 -> 新 digest
    _rewrite_trust_roots(tmp_path, {'wecom'})
    path = str(tmp_path / 'trust-roots.json')

    sync_plugin_manifests(path, 'device-1',
                          {'plugin_manifest_digests': {'weixin': manifest_a['envelope']['manifest_digest']}},
                          None, {'weixin': manifest_a})
    _, missing = sync_plugin_manifests(path, 'device-1',
                                       {'plugin_manifest_digests': {'weixin': manifest_b['envelope']['manifest_digest']}},
                                       None, {'weixin': manifest_b})
    assert missing == ['weixin']
    assert len(_warning_messages(log_records)) == 2


def test_covered_provider_failure_still_warns_each_round(tmp_path, log_records):
    """信任根仍覆盖的 provider 验签失败（真实异常）：每轮保持 WARNING，不降噪"""
    sign = signed_registry(tmp_path, provider='wecom')
    manifest = sign({'name': 'wecom_action', 'type': 'object'})
    wrong_digest = 'sha256:' + '0' * 64  # 与清单摘要不匹配 -> ValueError
    path = str(tmp_path / 'trust-roots.json')

    for _ in range(2):
        _, missing = sync_plugin_manifests(path, 'device-1',
                                           {'plugin_manifest_digests': {'wecom': wrong_digest}},
                                           None, {'wecom': manifest})
        assert missing == ['wecom']
    warnings = _warning_messages(log_records)
    assert len(warnings) == 2
    assert all('已退役' not in message for message in warnings)


def test_valid_bundle_unaffected(tmp_path, log_records):
    """正常可验签的插件不受降噪改动影响：saved 且无任何日志"""
    sign = signed_registry(tmp_path, provider='wecom')
    manifest = sign({'name': 'wecom_action', 'type': 'object'})
    digest = manifest['envelope']['manifest_digest']

    capabilities, missing = sync_plugin_manifests(str(tmp_path / 'trust-roots.json'), 'device-1',
                                                  {'plugin_manifest_digests': {'wecom': digest}},
                                                  None, {'wecom': manifest})
    assert missing == []
    from src.local_tools.plugin_manifests import VERIFIED_MANIFESTS
    assert VERIFIED_MANIFESTS in capabilities
    assert _warning_messages(log_records) == [] and _debug_messages(log_records) == []
