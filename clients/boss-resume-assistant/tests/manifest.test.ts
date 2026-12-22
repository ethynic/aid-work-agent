/**
 * manifest digest 稳定性 + 字段完整性 + version --json 与 digest 函数同源（规格 m02 §7）。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  buildManifest,
  canonicalSerialize,
  computeSchemaDigest,
  manifestTools,
} from '../src/mcp/manifest.js'
import { TOOL_NAMES } from '../src/mcp/toolDefs.js'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')

test('digest 稳定：同输入同 digest，格式 sha256:<64 hex>', () => {
  const d1 = computeSchemaDigest()
  const d2 = computeSchemaDigest()
  assert.equal(d1, d2)
  assert.match(d1, /^sha256:[0-9a-f]{64}$/)
})

test('canonicalSerialize：key 递归排序，与声明顺序无关', () => {
  assert.equal(canonicalSerialize({ b: 1, a: { d: 2, c: 3 } }), canonicalSerialize({ a: { c: 3, d: 2 }, b: 1 }))
  assert.equal(canonicalSerialize({ b: 1, a: 2 }), '{"a":2,"b":1}')
  // undefined 字段被剔除（与 JSON.stringify 对对象的行为一致）
  assert.equal(canonicalSerialize({ a: undefined, b: 1 }), '{"b":1}')
})

test('manifest 字段完整（标准 §6）', () => {
  const m = buildManifest()
  assert.equal(m.provider_id, 'ai.aidwork.boss-recruiting')
  const pkg = JSON.parse(readFileSync(path.join(ROOT, 'package.json'), 'utf8'))
  assert.match(pkg.version, /\S/, '打包元数据必须具有版本号')
  assert.equal(m.provider_version, pkg.version, 'Provider 清单版本必须随打包元数据更新')
  assert.equal(m.protocol, 'mcp')
  assert.equal(m.transport, 'stdio')
  assert.deepEqual(m.platforms, ['win32-x64'])
  assert.deepEqual(m.entrypoint, ['dist/src/cli/index.js', 'mcp', '--stdio'])
  assert.equal(m.execution_target, 'local_required')
  assert.equal(m.min_mcp_protocol_version, '2024-11-05')
  assert.equal(m.schema_digest, computeSchemaDigest())
  // tool 名单与 runtime TRUSTED_MANIFESTS['boss-recruiting'] 一致（含 boss_recovery_probe，
  // 2026-10-20 本地恢复；详情页打招呼三件套 2026-09-28；牛人主动 scan/read 2026-12-18）
  assert.deepEqual(
    m.tools.map((t) => t.name).sort(),
    [
      'boss_accept_resume',
      'boss_clear_filter',
      'boss_filter',
      'boss_goto',
      'boss_greet',
      'boss_lookup_candidates',
      'boss_greet_selected',
      'boss_interview_demo',
      'boss_list_jobs',
      'boss_followup_batch',
      'boss_inbound_read',
      'boss_inbound_reply',
      'boss_inbound_scan',
      'boss_read_chat',
      'boss_recovery_probe',
      'boss_open_chat',
      'boss_overlay_inspect',
      'boss_overlay_dismiss',
      'boss_resume_batch',
      'boss_resume_next',
      'boss_resume_detail',
      'boss_reject_current',
      'boss_select_job',
      'boss_filter_options',
      'boss_send_current',
      'boss_send_to',
      'boss_open_detail',
      'boss_greet_detail',
      'boss_close_detail',
    ].sort(),
  )
  assert.equal(m.tools.length, 29)
  for (const tool of m.tools) {
    assert.ok(tool.title.length > 0 && tool.description.length > 0)
    assert.equal(tool.inputSchema.type, 'object')
    assert.ok(tool.annotations)
  }
})

test('签名清单注解派生写集合含批量跟进与牛人主动回复（16 项，契约 2.20 注解审计防回归）', () => {
  const runtimeWriteTools = [
    'boss_filter',
    'boss_clear_filter',
    'boss_greet',
    'boss_greet_selected',
    'boss_greet_detail',
    'boss_accept_resume',
    'boss_reject_current',
    'boss_interview_demo',
    'boss_send_to',
    'boss_followup_batch',
    'boss_send_current',
    'boss_inbound_reply',
    'boss_select_job',
    'boss_resume_detail',
    'boss_resume_batch',
    'boss_resume_next',
  ]
  const derived = manifestTools().filter((t) => t.annotations.readOnlyHint !== true).map((t) => t.name).sort()
  assert.deepEqual(derived, [...runtimeWriteTools].sort())
})

test('tool_declaration：version 1、名字与 tools 一一对应、无重复；BOSS 全串行无 parallel', () => {
  const m = buildManifest()
  assert.equal(m.tool_declaration.version, 1)
  assert.equal(m.tool_declaration.tools.length, m.tools.length)
  const names = m.tools.map((t) => t.name)
  assert.deepEqual(m.tool_declaration.tools.map((t) => t.name), names, '声明顺序与清单 tools 同源')
  assert.equal(new Set(names).size, m.tool_declaration.tools.length, '声明名不重复')
  for (const declared of m.tool_declaration.tools) {
    assert.ok(names.includes(declared.name), `${declared.name} 必须出现在清单 tools 内`)
    assert.equal(declared.parallel, undefined, 'BOSS 全部桌面操作，整插件串行')
  }
  // 调度声明不计入 schema_digest（digest 沿用旧规则只覆盖 tools 数组）
  assert.equal(m.schema_digest, computeSchemaDigest())
})

test('写动作硬上限进入 schema（设计 §14）：greet 最大 3 / accept 最大 1 / reject 无 limit 字段', () => {
  const tools = manifestTools()
  const greet = tools.find((t) => t.name === 'boss_greet')!
  const props = greet.inputSchema.properties as Record<string, { maximum?: number; default?: number }>
  assert.equal(props.limit!.maximum, 3)
  assert.equal(props.limit!.default, 1)
  const accept = tools.find((t) => t.name === 'boss_accept_resume')!
  const acceptProps = accept.inputSchema.properties as Record<string, { maximum?: number; default?: number }>
  assert.equal(acceptProps.limit!.maximum, 1)
  assert.equal(acceptProps.limit!.default, 1)
  const reject = tools.find((t) => t.name === 'boss_reject_current')!
  const { _boss_target_ref: binding, _boss_expected_contact_ref: contactBinding, ...rejectBusinessProps } = reject.inputSchema.properties as Record<string, { type?: string }>
  assert.deepEqual(rejectBusinessProps, {})
  assert.equal(binding?.type, 'string')
  assert.equal(contactBinding?.type, 'string')
  assert.equal((reject.inputSchema.required as string[] | undefined)?.includes('_boss_expected_contact_ref') ?? false, false)
  assert.equal((reject.inputSchema.required as string[] | undefined)?.includes('_boss_target_ref') ?? false, false)
  assert.equal(TOOL_NAMES.length, 29)
})

test('boss_filter 放宽四处进入真实 manifest schema（R5）：digest 随公开 schema 更新', () => {
  const filter = manifestTools().find((t) => t.name === 'boss_filter')!
  const props = filter.inputSchema.properties as Record<string, {
    anyOf?: Array<{ type?: string; items?: { type?: string; minLength?: number } }>
    items?: { type?: string; minLength?: number }
  } & Record<string, unknown>>
  assert.deepEqual(props.experience!.anyOf, [{ type: 'string' }, { type: 'null' }])
  assert.deepEqual(props.salary!.anyOf, [{ type: 'string' }, { type: 'null' }])
  assert.deepEqual(props.educations!.anyOf, [{ type: 'array', items: { type: 'string' } }, { type: 'null' }], 'educations 接受 null（云端 Optional[List[str]] 同形态）与任意字符串项')
  assert.deepEqual(props.first_degree_only!.anyOf, [{ type: 'boolean' }, { type: 'null' }])
  // 其余字段保持现状，digest 变化只能来自这四处放宽
  assert.equal((props.filters!.items as { additionalProperties?: boolean }).additionalProperties, false)
  assert.equal(props.membership_account_ref!.pattern, '^[a-f0-9]{64}$')
  // tool_declaration 不变（boss 全串行），digest 只覆盖 tools 数组
  const m = buildManifest()
  assert.deepEqual(m.tool_declaration.tools.map((t) => t.name), m.tools.map((t) => t.name))
})

test('version --json 输出与 buildManifest/computeSchemaDigest 同源', () => {
  const cli = path.join(ROOT, 'dist', 'src', 'cli', 'index.js')
  const out = execFileSync(process.execPath, [cli, 'version', '--json'], { encoding: 'utf8' })
  const parsed = JSON.parse(out)
  assert.equal(parsed.schema_digest, computeSchemaDigest())
  assert.equal(parsed.provider_id, 'ai.aidwork.boss-recruiting')
  assert.equal(parsed.tools.length, 29)
  assert.deepEqual(parsed.tool_declaration, buildManifest().tool_declaration)
})
