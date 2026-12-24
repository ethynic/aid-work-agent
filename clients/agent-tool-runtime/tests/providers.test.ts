/**
 * Provider manifest 注册表：boss 25 工具逐项一致、历史 digest 兼容锚点、
 * 显式协商变体（setManifestOverride）与跨 Provider 白名单隔离。
 */
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { test } from 'node:test'
import { TRUSTED_MANIFEST, isToolAllowed, isWriteTool, manifestDigest } from '../src/manifestVerifier.js'
import { getProviderManifest, isToolAllowedFor, isWriteToolFor, manifestDigestFor, TRUSTED_MANIFESTS, type ProviderManifest } from '../src/providers.js'

/** 多 Provider 改造前实测的 boss digest（云端核对锚点，逐字节不得漂移） */
const BOSS_DIGEST_BASELINE = '322acbcb1a74724c54917c0ff88fe1fb106253077b176d234bc600d8bd71fe7e'
/** 既有续筛注册增加 boss_resume_next 后的当前锚点；传输预算不改变此值。 */
const BOSS_DIGEST_WITH_CONTINUATION = '9bef64b53e3ed2c35a903c96490553c3a0f705e35f4f6b2edf7c849dd958f216'
const BOSS_DIGEST_WITH_SELECTION = 'f1b9dd6d72cc7afa1d462ea56cefb7b269d96a594f4b4f064465febcc9ed522f'
const BOSS_DIGEST_WITH_OPEN_DETAIL = '93eccd9f4b9168343b5283cc650d643f0413c6b8cbb9fbedcdf4b15aa3be140c'
/** 详情操作与只读恢复探测均已发布的当前工具集；历史锚点继续独立保留。 */
const BOSS_DIGEST_WITH_RECOVERY_PROBE = 'ef0b8cf5a875cf8cb3dacf3aa65b8d857f39b35c07d7f7af24b7c84090d16644'

const BOSS_TOOLS_EXPECTED = [
  'boss_recovery_probe',
  'boss_filter',
  'boss_clear_filter',
  'boss_filter_options',
  'boss_goto',
  'boss_greet',
  'boss_lookup_candidates',
  'boss_greet_selected',
  'boss_accept_resume',
  'boss_reject_current',
  'boss_interview_demo',
  'boss_send_to',
  'boss_send_current',
  'boss_list_jobs',
  'boss_select_job',
  'boss_resume_detail',
  'boss_resume_batch',
  'boss_resume_next',
  'boss_read_chat',
  'boss_open_chat',
  'boss_overlay_inspect',
  'boss_overlay_dismiss',
  'boss_open_detail',
  'boss_greet_detail',
  'boss_close_detail',
]

const BOSS_WRITE_TOOLS_EXPECTED = new Set([
  'boss_filter',
  'boss_clear_filter',
  'boss_greet',
  'boss_greet_selected',
  'boss_greet_detail',
  'boss_accept_resume',
  'boss_reject_current',
  'boss_interview_demo',
  'boss_send_to',
  'boss_send_current',
  'boss_select_job',
  'boss_resume_detail',
  'boss_resume_batch',
  'boss_resume_next',
])

test('boss manifest：25 个工具包含只读恢复探测和详情操作（顺序与集合）', () => {
  const boss = getProviderManifest('boss-recruiting')!
  assert.deepEqual([...boss.tools], BOSS_TOOLS_EXPECTED)
  assert.equal(boss.provider_id, 'ai.aidwork.boss-recruiting')
  assert.equal(boss.execution_target, 'local_required')
  // 兼容导出与注册表同一份内容
  assert.deepEqual([...TRUSTED_MANIFEST.tools], BOSS_TOOLS_EXPECTED)
  assert.equal(TRUSTED_MANIFEST.provider_id, boss.provider_id)
})

test('boss 写集合：详情打招呼保持外部写属性，关闭详情无外发副作用', () => {
  const boss = getProviderManifest('boss-recruiting')!
  for (const tool of BOSS_TOOLS_EXPECTED) {
    const expected = BOSS_WRITE_TOOLS_EXPECTED.has(tool)
    assert.equal(isWriteToolFor(boss, tool), expected, `${tool} 写属性应=${expected}`)
    assert.equal(isWriteTool(tool), expected, `兼容 isWriteTool(${tool}) 应=${expected}`)
  }
})

test('boss digest：新增精确选择工具锚点固定，移除新增工具仍匹配历史基线', () => {
  assert.equal(manifestDigest(), manifestDigestFor('boss-recruiting'))
  assert.equal(manifestDigestFor('boss-recruiting'), BOSS_DIGEST_WITH_RECOVERY_PROBE)
  // Recovery probing was introduced after these releases. Project only its
  // addition away, keeping the original historical hashes as compatibility proof.
  const boss = getProviderManifest('boss-recruiting')!
  const historicalTools = boss.tools.filter(tool => tool !== 'boss_recovery_probe')
  const prior = JSON.stringify({ provider_id: TRUSTED_MANIFEST.provider_id,
    tools: historicalTools.filter(tool => !['boss_open_detail', 'boss_greet_detail', 'boss_close_detail'].includes(tool)).sort(), execution_target: 'local_required' })
  assert.equal(createHash('sha256').update(prior).digest('hex'), BOSS_DIGEST_WITH_SELECTION)
  assert.notEqual(manifestDigestFor('boss-recruiting'), BOSS_DIGEST_WITH_SELECTION)
  const beforeDetailActions = JSON.stringify({ provider_id: boss.provider_id,
    tools: historicalTools.filter(tool => !['boss_greet_detail', 'boss_close_detail'].includes(tool)).sort(), execution_target: boss.execution_target })
  assert.equal(createHash('sha256').update(beforeDetailActions).digest('hex'), BOSS_DIGEST_WITH_OPEN_DETAIL)
  const preSelectionTools = historicalTools.filter((tool) => !['boss_open_detail', 'boss_greet_detail', 'boss_close_detail', 'boss_lookup_candidates', 'boss_greet_selected'].includes(tool))
  const preSelection = JSON.stringify({ provider_id: boss.provider_id, tools: [...preSelectionTools].sort(), execution_target: boss.execution_target })
  assert.equal(createHash('sha256').update(preSelection).digest('hex'), BOSS_DIGEST_WITH_CONTINUATION)
  const legacy = JSON.stringify({ provider_id: boss.provider_id,
    tools: preSelectionTools.filter((tool) => tool !== 'boss_resume_next').sort(), execution_target: boss.execution_target })
  assert.equal(createHash('sha256').update(legacy).digest('hex'), BOSS_DIGEST_BASELINE)
})

/** 中性 v2 会话变体夹具（显式协商机制用；生产注册表无此条目，真 v2 交付前保持 v1） */
const FIXTURE_V2_MANIFEST: ProviderManifest = {
  provider_key: 'fixture',
  provider_id: 'ai.aidwork.fixture',
  tools: ['fixture_probe', 'fixture_message_send_v2'],
  execution_target: 'local_required',
  protocol_version: 2,
  shared_lock_capable: true,
  write_tools: new Set(['fixture_message_send_v2']),
}

test('v2 会话变体：仅显式协商后生效（setManifestOverride），运行期判断同源（#6）', async () => {
  const { setManifestOverride } = await import('../src/providers.js')
  try {
    setManifestOverride('fixture', FIXTURE_V2_MANIFEST)
    const v2 = getProviderManifest('fixture')!
    assert.equal(v2.protocol_version, 2)
    assert.equal(v2.shared_lock_capable, true)
    assert.ok(isToolAllowedFor(v2, 'fixture_message_send_v2'), 'v2 发送在 v2 变体')
    assert.ok(isWriteToolFor(v2, 'fixture_message_send_v2'), 'v2 发送为写')
    assert.ok(!isWriteToolFor(v2, 'fixture_probe'), '读取工具只读')
  } finally {
    setManifestOverride('fixture', null)
  }
  assert.equal(getProviderManifest('fixture'), undefined, '撤销协商后无覆盖条目')
})

test('WeCom has no built-in dispatch manifest', () => {
  assert.equal(getProviderManifest('wecom'), undefined)
  assert.throws(() => manifestDigestFor('wecom'))
})

test('白名单：跨 Provider 工具不串道，未知 provider 无 manifest', () => {
  const boss = getProviderManifest('boss-recruiting')!
  const recovery = getProviderManifest('runtime-recovery')!
  assert.ok(!isToolAllowedFor(recovery, 'boss_greet'), 'recovery manifest 不得放行 boss 工具')
  assert.ok(!isToolAllowedFor(boss, 'runtime_recovery_observe'), 'boss manifest 不得放行 recovery 工具')
  assert.ok(!isToolAllowedFor(boss, 'wecom_message_send'), 'boss manifest 不得放行 wecom 工具')
  assert.ok(!isToolAllowedFor(recovery, 'wecom_message_send'), 'recovery manifest 不得放行 wecom 工具')
  assert.ok(!isToolAllowed('other_provider_send'), '兼容 isToolAllowed 仍按 boss 白名单判断')
  assert.equal(getProviderManifest('nope-unknown'), undefined)
  assert.deepEqual(Object.keys(TRUSTED_MANIFESTS).sort(), ['boss-recruiting', 'runtime-recovery'])
  assert.ok(isToolAllowedFor(recovery, 'runtime_recovery_observe'))
  assert.equal(isWriteToolFor(recovery, 'runtime_recovery_observe'), false)
  assert.equal(isWriteToolFor(boss, 'boss_recovery_probe'), false)
  assert.ok(!isToolAllowedFor(recovery, 'boss_greet'))
  assert.ok(!isToolAllowedFor(boss, 'runtime_recovery_observe'))
})
