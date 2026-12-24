/**
 * 插件调度声明（契约 2.20 修订：声明即调度授权）：清单 tool_declaration 宽松解析、
 * 通用 ProviderManifest 派生（受信面 = 声明 tools 全集，无历史名单交集锚定）、
 * 已交付插件派生结果与 TRUSTED_MANIFESTS 逐字段一致。
 *
 * boss fixture 工具名单与 readOnlyHint 镜像 boss CLI 的 buildManifest 实况
 * （boss 25 工具/14 写），与 boss CLI tests/manifest.test.ts 的「注解派生写集合 ==
 * 原写集合清单」断言互为锁。
 */
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseToolDeclaration } from '../dist/plugins/package.js'
import { assembleStoreManifests, deriveProviderManifest, isToolAllowedFor, providerKeyOfPlugin, TRUSTED_MANIFESTS } from '../dist/legacy/providers.js'

// 与 boss CLI TOOL_DEFS 一致（含 boss_recovery_probe）；写集合 = BOSS_WRITE_TOOLS（14）
const BOSS_TOOLS = [
  'boss_recovery_probe', 'boss_filter', 'boss_clear_filter', 'boss_goto', 'boss_greet',
  'boss_lookup_candidates', 'boss_greet_selected', 'boss_accept_resume', 'boss_reject_current',
  'boss_interview_demo', 'boss_send_to', 'boss_send_current', 'boss_read_chat', 'boss_open_chat',
  'boss_overlay_inspect', 'boss_overlay_dismiss', 'boss_list_jobs', 'boss_select_job',
  'boss_filter_options', 'boss_resume_detail', 'boss_resume_batch', 'boss_resume_next',
  'boss_open_detail', 'boss_greet_detail', 'boss_close_detail',
]
const BOSS_WRITE = [
  'boss_filter', 'boss_clear_filter', 'boss_greet', 'boss_greet_selected', 'boss_greet_detail',
  'boss_accept_resume', 'boss_reject_current', 'boss_interview_demo', 'boss_send_to',
  'boss_send_current', 'boss_select_job', 'boss_resume_detail', 'boss_resume_batch', 'boss_resume_next',
]

const tools = (names, write) => names.map(name => ({ name, annotations: { readOnlyHint: !write.includes(name) } }))
const declaration = (names, parallel = []) => ({
  version: 1, tools: names.map(name => (parallel.includes(name) ? { name, parallel: true } : { name })),
})
const pluginManifest = (pluginId, names, write, parallel = [], declared = names, extra = {}) => ({
  manifest_version: 1, provider_id: pluginId, provider_version: '1.0.0',
  tools: tools(names, write), tool_declaration: declaration(declared, parallel), ...extra,
})

test('parseToolDeclaration：合法声明原样保留（含 parallel 标记）', () => {
  const parsed = parseToolDeclaration(pluginManifest('ai.aidwork.wecom', ['a', 'b'], [], ['b']))
  assert.deepEqual(parsed, { version: 1, tools: [{ name: 'a' }, { name: 'b', parallel: true }] })
})

test('parseToolDeclaration：缺失、损坏、版本不符、未知或重复名一律按无声明处理', () => {
  const base = { manifest_version: 1, provider_id: 'x', tools: [{ name: 'a' }, { name: 'b' }] }
  assert.equal(parseToolDeclaration(base), undefined, '声明缺失 = 无声明')
  for (const broken of [
    undefined, null, 'declaration', 7, [], {},
    { version: 2, tools: [{ name: 'a' }] }, { version: '1', tools: [{ name: 'a' }] },
    { version: 1 }, { version: 1, tools: [] }, { version: 1, tools: 'a' },
    { version: 1, tools: ['a'] }, { version: 1, tools: [{}] }, { version: 1, tools: [{ name: 3 }] },
    { version: 1, tools: [{ name: 'missing' }] }, { version: 1, tools: [{ name: 'a' }, { name: 'a' }] },
    { version: 1, tools: [{ name: 'a', parallel: 'yes' }] },
  ]) {
    assert.equal(parseToolDeclaration({ ...base, tool_declaration: broken }), undefined, JSON.stringify(broken) ?? String(broken))
  }
  // tools 数组缺失（清单损坏）时声明也按无声明处理
  assert.equal(parseToolDeclaration({ manifest_version: 1, provider_id: 'x', tool_declaration: { version: 1, tools: [{ name: 'a' }] } }), undefined)
})

test('providerKeyOfPlugin：去除 ai.aidwork. 前缀，其余原样', () => {
  assert.equal(providerKeyOfPlugin('ai.aidwork.boss-recruiting'), 'boss-recruiting')
  assert.equal(providerKeyOfPlugin('ai.aidwork.wecom'), 'wecom')
  assert.equal(providerKeyOfPlugin('ai.aidwork.test-tool'), 'test-tool')
  assert.equal(providerKeyOfPlugin('vendor.plugin'), 'vendor.plugin')
})

test('BOSS 派生结果保留 legacy manifest 兼容性', () => {
  const derived = deriveProviderManifest(pluginManifest('ai.aidwork.boss-recruiting', BOSS_TOOLS, BOSS_WRITE, [], BOSS_TOOLS))
  const trusted = TRUSTED_MANIFESTS['boss-recruiting']
  assert.ok(trusted, 'TRUSTED_MANIFESTS 必须含 boss-recruiting')
  assert.equal(derived.provider_key, trusted.provider_key)
  assert.equal(derived.provider_id, trusted.provider_id)
  assert.equal(derived.execution_target, trusted.execution_target)
  assert.equal(derived.protocol_version, trusted.protocol_version)
  assert.equal(derived.shared_lock_capable, trusted.shared_lock_capable)
  assert.deepEqual([...derived.tools].sort(), [...trusted.tools].sort(), 'boss-recruiting tools 逐工具一致')
  assert.deepEqual([...derived.write_tools].sort(), [...trusted.write_tools].sort(), 'boss-recruiting 写集合逐工具一致')
})

test('未预知插件与已交付插件同一逻辑：受信面 = 声明 tools 全集', () => {
  // 未知插件：无历史名单可比对，工具名单与写集合完全来自声明
  const unknown = deriveProviderManifest(pluginManifest('ai.aidwork.test-tool', ['test_tool_status', 'test_tool_send'], ['test_tool_send']))
  assert.equal(unknown.provider_key, 'test-tool')
  assert.deepEqual([...unknown.tools].sort(), ['test_tool_send', 'test_tool_status'])
  assert.deepEqual([...unknown.write_tools], ['test_tool_send'])
  assert.equal(unknown.protocol_version, 1)
  assert.equal(unknown.shared_lock_capable, false)
  assert.equal(unknown.execution_target, 'local_required')
})

test('清单未声明的本机工具不进云端受信面', () => {
  const current = pluginManifest('ai.aidwork.wecom', ['demo_read', 'demo_send', 'demo_internal'],
    ['demo_send', 'demo_internal'], ['demo_read'], ['demo_read', 'demo_send'])
  const wecom = deriveProviderManifest(current)
  assert.equal(TRUSTED_MANIFESTS.wecom, undefined)
  assert.deepEqual(wecom.tools, ['demo_read', 'demo_send'])
  assert.deepEqual([...wecom.write_tools], ['demo_send'])
})

test('assembleStoreManifests：派生 manifest、并行工具与声明全集同源上报（legacy 直配不参与）', () => {
  const declared = [
    { plugin_id: 'ai.aidwork.wecom', manifest: pluginManifest('ai.aidwork.wecom', ['demo_read', 'demo_local'], [], ['demo_read'], ['demo_read']),
      declaration: declaration(['demo_read'], ['demo_read']) },
    { plugin_id: 'ai.aidwork.test-tool', manifest: pluginManifest('ai.aidwork.test-tool', ['test_tool_status'], []), declaration: declaration(['test_tool_status']) },
  ]
  const assembled = assembleStoreManifests(declared)
  assert.deepEqual(Object.keys(assembled.manifests).sort(), ['test-tool', 'wecom'])
  assert.deepEqual(assembled.parallelTools, { wecom: ['demo_read'] },
    '全串行插件不出现在 parallel_tools')
  assert.deepEqual(assembled.declaredTools, {
    wecom: ['demo_read'],
    'test-tool': ['test_tool_status'],
  }, 'declared_tools = 声明全集映射，与 parallel_tools 同源')
})
