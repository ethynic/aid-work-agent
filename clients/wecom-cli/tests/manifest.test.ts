/**
 * manifest digest 稳定性 + 字段完整性 + 静态 provider-manifest.json 同源 + version --json。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { z } from 'zod'
import {
  buildManifest,
  canonicalSerialize,
  computeSchemaDigest,
  manifestTools,
  staticManifestFields,
} from '../src/mcp/manifest.js'
import { TOOL_DEFS, TOOL_NAMES } from '../src/mcp/toolDefs.js'
import { getOperationEntry, OPERATION_NAMES } from '../src/operations/registry.js'
import { createWecomSessionDirectoryOperation } from '../src/operations/sessionDirectory.js'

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
  assert.equal(canonicalSerialize({ a: undefined, b: 1 }), '{"b":1}')
})

test('manifest 字段完整且与静态 provider-manifest.json 同源', () => {
  const m = buildManifest()
  const staticFields = staticManifestFields()
  const staticFile = JSON.parse(readFileSync(path.join(ROOT, 'provider-manifest.json'), 'utf8'))

  assert.equal(m.provider_id, 'ai.aidwork.wecom')
  assert.equal(staticFile.provider_id, 'ai.aidwork.wecom')
  assert.deepEqual(
    { protocol: m.protocol, transport: m.transport, platforms: m.platforms, entrypoint: m.entrypoint, execution_target: m.execution_target, min_mcp_protocol_version: m.min_mcp_protocol_version },
    { protocol: staticFields.protocol, transport: staticFields.transport, platforms: staticFields.platforms, entrypoint: staticFields.entrypoint, execution_target: staticFields.execution_target, min_mcp_protocol_version: staticFields.min_mcp_protocol_version },
  )
  assert.deepEqual(m.platforms, ['win32-x64'])
  assert.deepEqual(m.entrypoint, ['aid-wecom.exe', 'mcp', '--stdio'])
  assert.equal(m.execution_target, 'local_required')

  const pkg = JSON.parse(readFileSync(path.join(ROOT, 'package.json'), 'utf8'))
  const lock = JSON.parse(readFileSync(path.join(ROOT, 'package-lock.json'), 'utf8'))
  assert.equal(lock.version, pkg.version, 'the release version must not diverge between manifest and lock metadata')
  assert.equal(lock.packages[''].version, pkg.version)
  assert.equal(m.provider_version, pkg.version)
  assert.equal(m.schema_digest, computeSchemaDigest())

  // M1：wecom_probe + wecom_add_customer；M2：wecom_chat_search + wecom_message_send；
  // M3：wecom_unread_list + wecom_watch_poll；M5：wecom_chat_select（半写：清角标/切视图）；
  // M7：wecom_send_image（写：发图片）；M8：wecom_send_file（写：发文件）；
  // M11b：wecom_read_session 进 MCP（撤销 M3 决策——runtime 模式调用方是 agent，
  // 低频理性，模型通道已把长滚动抓取变快）；
  // 代理任务 P2：wecom_config_doctor / wecom_config_calibrate（受信配置流程专用，
  // 不加入 Agent 模型工具集，沿 wecom_session_directory 页面专用先例）
  assert.deepEqual(TOOL_NAMES, ['wecom_probe', 'wecom_chat_search', 'wecom_chat_select', 'wecom_message_send', 'wecom_send_status', 'wecom_send_image', 'wecom_send_file', 'wecom_unread_list', 'wecom_read_session', 'wecom_session_directory', 'wecom_read_sessions', 'wecom_watch_poll', 'wecom_group_list', 'wecom_group_read', 'wecom_group_poll', 'wecom_config_doctor', 'wecom_config_calibrate'])
  assert.equal(m.tools.length, 17)
  const probe = m.tools[0]!
  assert.equal(probe.name, 'wecom_probe')
  assert.ok(probe.title.length > 0 && probe.description.length > 0)
  assert.equal(probe.inputSchema.type, 'object')
  assert.equal(probe.annotations.readOnlyHint, true)

  // 注解语义：add_customer / message_send / send_image / send_file 是写动作（readOnly=false 且非幂等），search 只读幂等
  const byName = new Map(m.tools.map((t) => [t.name, t]))
  for (const n of ['wecom_message_send', 'wecom_send_image', 'wecom_send_file']) {
    assert.equal(byName.get(n)!.annotations.readOnlyHint, false, `${n} 应为写动作`)
    assert.equal(byName.get(n)!.annotations.idempotentHint, false, `${n} 应非幂等`)
  }
  assert.equal(byName.get('wecom_chat_search')!.annotations.readOnlyHint, true)
  assert.equal(byName.get('wecom_chat_search')!.annotations.idempotentHint, true)
  const status = byName.get('wecom_send_status')!
  assert.deepEqual(status.inputSchema.required, ['receipt_id'])
  assert.equal(status.annotations.readOnlyHint, true)
  assert.equal(status.annotations.idempotentHint, true)
  assert.equal(status.annotations.openWorldHint, false)
  assert.equal(status.annotations.destructiveHint, false)
  // M3 读工具注解：unread_list 只读幂等；watch_poll 只读但非幂等（推进水位）
  assert.equal(byName.get('wecom_unread_list')!.annotations.readOnlyHint, true)
  assert.equal(byName.get('wecom_unread_list')!.annotations.idempotentHint, true)
  assert.equal(byName.get('wecom_watch_poll')!.annotations.readOnlyHint, true)
  assert.equal(byName.get('wecom_watch_poll')!.annotations.idempotentHint, false)
  // M5：wecom_chat_select 半写注解——无出站消息（readOnly）但清角标/切视图（非幂等）
  assert.equal(byName.get('wecom_chat_select')!.annotations.readOnlyHint, true)
  assert.equal(byName.get('wecom_chat_select')!.annotations.idempotentHint, false)
  // M11b：read_session 进 MCP——只读消息内容（readOnly），但进会话清角标/切视图（非幂等）
  assert.equal(byName.get('wecom_read_session')!.annotations.readOnlyHint, true)
  assert.equal(byName.get('wecom_read_session')!.annotations.idempotentHint, false)
})

test('tool schema 单一来源：manifestTools 的 inputSchema 由 toolDefs 推导（改 toolDefs 即改 digest）', () => {
  const tools = manifestTools()
  const probeProps = tools[0]!.inputSchema.properties as Record<string, { type?: string }>
  assert.equal(probeProps.verbose!.type, 'boolean')
  const searchSchema = tools[1]!.inputSchema
  assert.deepEqual(searchSchema.required, ['query'])
  const selectSchema = tools[2]!.inputSchema
  assert.deepEqual(selectSchema.required, ['target_ref'])
  // M11a：send 三工具的 target_ref 转可选（target_name 二选一，XOR 在 operation 层校验）
  const sendSchema = tools[3]!.inputSchema
  assert.deepEqual(sendSchema.required, ['text'])
  const sendProps = sendSchema.properties as Record<string, { type?: string }>
  assert.equal(sendProps.target_name!.type, 'string')
  assert.equal(sendProps.subtitle!.type, 'string')
  const internalReadSchema = tools.find(tool => tool.name === 'wecom_read_session')!.inputSchema
  assert.equal((internalReadSchema.properties as Record<string, { type?: string }>).resolve_only!.type, 'boolean')
  const sendImageSchema = tools.find(tool => tool.name === 'wecom_send_image')!.inputSchema
  assert.deepEqual(sendImageSchema.required, ['image_path'])
  assert.equal(
    (sendImageSchema.properties as Record<string, { type?: string }>).target_name!.type,
    'string',
  )
  const sendFileSchema = tools.find(tool => tool.name === 'wecom_send_file')!.inputSchema
  assert.deepEqual(sendFileSchema.required, ['file_path'])
  assert.equal(
    (sendFileSchema.properties as Record<string, { type?: string }>).target_name!.type,
    'string',
  )
  // M11b：read_session 进 MCP——target_ref/target_name 二选一（XOR 在 operation 层），
  // max_pages/since_days 可选，schema 无 required 字段
  const readSchema = tools.find(tool => tool.name === 'wecom_read_session')!.inputSchema
  assert.equal(readSchema.required, undefined)
  const readProps = readSchema.properties as Record<string, { type?: string }>
  assert.equal(readProps.target_ref!.type, 'string')
  assert.equal(readProps.target_name!.type, 'string')
  assert.equal(readProps.max_pages!.type, 'integer')
  assert.equal(readProps.since_days!.type, 'integer')
})

test('directory MCP input accepts name search while preserving page modes', () => {
  const definition = TOOL_DEFS.find(tool => tool.name === 'wecom_session_directory')!
  const input = z.object(definition.zodShape)
  for (const args of [
    { mode: 'list' }, { mode: 'preview', session: 'ws1.x' },
    { mode: 'resolve', sessions: ['ws1.x'] },
    { mode: 'search', query: '孙程' },
    { mode: 'search', query: '沟通', type: 'group', limit: 50 },
  ]) assert.equal(input.safeParse(args).success, true, JSON.stringify(args))
  for (const args of [
    { mode: 'search', query: '沟通', type: 'unknown' },
    { mode: 'search', query: '沟通', limit: 51 },
  ]) assert.equal(input.safeParse(args).success, false, JSON.stringify(args))
  const props = manifestTools().find(tool => tool.name === 'wecom_session_directory')!.inputSchema.properties as
    Record<string, { type?: string; enum?: string[] }>
  assert.ok(props.mode!.enum!.includes('search'))
  assert.deepEqual(props.type!.enum, ['contact', 'group', 'any'])
  assert.equal(props.query!.type, 'string')
  assert.equal(props.limit!.type, 'integer')
})

test('directory operation rejects incomplete search before opening local data', async () => {
  const op = createWecomSessionDirectoryOperation()
  const context = { signal: new AbortController().signal, progress() {} }
  for (const args of [
    { mode: 'search', query: '  ' },
    { mode: 'search', query: '沟通', cursor: 'wdir1.old' },
    { mode: 'search', query: '沟通', type: 'unknown' },
    { mode: 'search', query: '沟通', limit: 51 },
  ]) {
    const result = await op.execute(args as never, context)
    assert.equal(result.code, 'INVALID_ARGUMENT', JSON.stringify(args))
  }
})

test('toolDefs ↔ registry 一致性守卫：每个 toolDef 可取到 operation，未注册名 fail-loud', () => {
  // 意图：toolDefs 与 OPERATIONS 是两个手工列表，漂移时必须启动期就失败；
  // 若守卫失效，MCP 运行期会以 TypeError 裸错回 Host（无结构化 code）
  for (const name of TOOL_NAMES) {
    assert.equal(getOperationEntry(name).operation.name, name)
  }
  // registry ⊇ toolDefs：registry 与 MCP toolDefs 同长（代理任务 P2 起含受信配置
  // 工具 doctor/calibrate；watch_poll 留 CLI——runtime 受信清单不含
  // watch_poll/add_customer，见 agent-tool-runtime providers.ts）
  assert.equal(OPERATION_NAMES.length, 17)
  assert.ok(OPERATION_NAMES.includes('wecom_read_session'))
  for (const name of TOOL_NAMES) {
    assert.ok(OPERATION_NAMES.includes(name), `MCP tool「${name}」必须在 OPERATIONS 注册`)
  }
  assert.throws(() => getOperationEntry('wecom_nonexistent'), /漂移/)
})

test('写入和标定的 MCP 注解保留外部副作用', () => {
  const runtimeWriteTools = ['wecom_message_send', 'wecom_send_image', 'wecom_send_file', 'wecom_config_calibrate']
  const derived = manifestTools().filter((t) => t.annotations.readOnlyHint !== true).map((t) => t.name).sort()
  assert.deepEqual(derived, [...runtimeWriteTools].sort())
})

test('signed Runtime declaration follows TOOL_DEFS and only parallelizes local database reads', () => {
  const m = buildManifest()
  assert.equal(m.tool_declaration.version, 1)
  assert.deepEqual(m.tool_declaration.tools.map(tool => tool.name), TOOL_DEFS.filter(tool => tool.runtime).map(tool => tool.name))
  const parallel = m.tool_declaration.tools.filter(tool => tool.parallel).map(tool => tool.name)
  assert.deepEqual(parallel, ['wecom_read_session', 'wecom_read_sessions'])
  assert.ok(parallel.every(name => m.tools.find(tool => tool.name === name)?.annotations.readOnlyHint === true))
})

test('signed operation roles are unambiguous and keep internal actions out of Agent definitions', () => {
  const entries = buildManifest().tool_declaration.tools
  const operations = entries.flatMap(entry => entry.operation ? [entry.operation] : [])
  assert.equal(new Set(operations.map(entry => entry.role)).size, operations.length)
  assert.ok(operations.every(entry => entry.version === 1))
  assert.equal(entries.find(entry => entry.operation?.role === 'send_text')?.name, 'wecom_message_send')
  assert.ok(!entries.find(entry => entry.operation?.role === 'reconcile_send')?.agent)
  assert.ok(entries.find(entry => entry.operation?.role === 'read_many')?.agent?.aliases?.includes('wecom_read_session'))
})

test('Agent projection keeps canonical session and native mentions but excludes dispatch-only input', () => {
  const manifest = buildManifest()
  const exposed = new Map(manifest.tool_declaration.tools.flatMap(tool => tool.agent ? [[tool.name, tool.agent]] : []))
  const send = exposed.get('wecom_message_send')!
  assert.match(send.description, /sender_id/)
  assert.match(send.description, /普通@/)
  assert.deepEqual(send.inputSchema.required, ['session', 'text'])
  assert.deepEqual(Object.keys(send.inputSchema.properties as object), ['session', 'text', 'mentions'])
  const read = exposed.get('wecom_read_session')!
  assert.deepEqual(read.inputSchema.required, ['session'])
  assert.ok(Object.hasOwn(read.inputSchema.properties as object, 'attachment'))
  const nativeReadMany = manifest.tools.find(tool => tool.name === 'wecom_read_sessions')!
  assert.equal((nativeReadMany.inputSchema.properties as Record<string, { type: string }>).include_recent_context?.type, 'boolean')
  for (const definition of exposed.values()) {
    assert.equal(definition.inputSchema.additionalProperties, false)
    for (const field of ['target_ref', 'target_name', 'group_cursor', 'resolve_only', 'image_path', 'file_path', 'include_recent_context']) {
      assert.ok(!Object.hasOwn(definition.inputSchema.properties as object, field))
    }
  }
  assert.ok(!exposed.has('wecom_config_calibrate') && !exposed.has('wecom_send_status'))
})

test('tool_declaration：内部命令不声明（chat_search/chat_select/watch_poll/group_list/group_read 仅开放命令进程内调用）', () => {
  const m = buildManifest()
  const declared = new Set(m.tool_declaration.tools.map((t) => t.name))
  for (const internal of ['wecom_chat_search', 'wecom_chat_select', 'wecom_watch_poll', 'wecom_group_list', 'wecom_group_read']) {
    assert.ok(!declared.has(internal), `${internal} 为内部命令，不得进调度声明`)
    assert.ok(TOOL_NAMES.includes(internal), `${internal} 仍是 CLI 真实 MCP 工具（清单 tools 不动）`)
  }
  // 清单 tools 数组本身不动：仍是全部 17 个工具，schema_digest 不变
  assert.equal(TOOL_NAMES.length, 17)
  assert.equal(m.tools.length, 17)
  assert.equal(m.schema_digest, computeSchemaDigest())
})

test('version --json 输出与 buildManifest/computeSchemaDigest 同源', () => {
  const cli = path.join(ROOT, 'dist', 'src', 'cli', 'index.js')
  const out = execFileSync(process.execPath, [cli, 'version', '--json'], { encoding: 'utf8' })
  const parsed = JSON.parse(out)
  assert.equal(parsed.schema_digest, computeSchemaDigest())
  assert.equal(parsed.provider_id, 'ai.aidwork.wecom')
  assert.deepEqual(
    parsed.tools.map((t: { name: string }) => t.name),
    TOOL_NAMES,
  )
  assert.deepEqual(parsed.tool_declaration, buildManifest().tool_declaration)
})
