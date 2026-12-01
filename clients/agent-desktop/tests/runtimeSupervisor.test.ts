import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdtemp, writeFile, rm } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { RuntimeSupervisor, parseRuntimeRequest, parseRuntimeScreenHostFrame } from '../electron/runtimeSupervisor.js'

const host = `
let state='stopped', importing; const ops=new Map();
process.on('message',m=>{
 if(m.kind==='runtime_platform_response'){process.send({request_id:importing.request_id,method:'plugins.import',code:m.code,error:m.error,result:m.code?null:{operation_id:'install',operation:'import',status:'succeeded',code:0,error:''}});return}
 if(m.method==='plugins.import'){importing=m;process.send({kind:'runtime_platform_request',id:'platform-selection',method:'takeSelectedPackage',params:{...m.params,instance_id:'fixture-instance'}});return}
 let result;
 if(m.method==='describe')result={api_major:1,host_version:'fixture',features:['events'],instance_id:'fixture-instance',revision:0};
 if(m.method==='getState')result={instance_id:'fixture-instance',revision:0,supervisor:'desktop',state,connection:'unpaired'};
 if(m.method==='stop'){const op={operation_id:'stop-id',operation:'stop',status:'succeeded',code:0,error:''};ops.set(op.operation_id,op);result=op;state='stopped'}
 if(m.method==='operations.get')result=ops.get(m.params.operation_id);
 process.send({request_id:m.request_id,method:m.method,code:0,error:'',result});
});process.on('disconnect',()=>process.exit(0));
`

function controlledHost() {
  const child = new EventEmitter() as ChildProcess & { sent: Record<string, unknown>[] }
  let connected = true
  Object.defineProperty(child, 'connected', { get: () => connected }); child.sent = []
  child.send = ((message: Record<string, unknown>, callback?: (error: Error | null) => void) => {
    child.sent.push(message); callback?.(null); return true
  }) as ChildProcess['send']
  child.disconnect = () => { connected = false; child.emit('disconnect'); child.emit('exit', 0) }
  const respond = (result: unknown, index = child.sent.length - 1) => {
    const request = child.sent[index]!
    child.emit('message', { request_id: request.request_id, method: request.method, code: 0, error: '', result })
  }
  return { child, respond }
}
const description = { api_major: 1, host_version: 'fixture', features: ['events'], instance_id: 'fixture-instance', revision: 0 }
const flush = () => new Promise<void>(resolve => setImmediate(resolve))

test('desktop occupancy accepts only the negotiated Runtime child, instance and increasing sequence', async () => {
  const fixture = controlledHost()
  const state: string[] = []
  const supervisor = new RuntimeSupervisor({
    nodeExecutable: process.execPath, hostEntry: 'isolated-occupancy-fixture', home: os.tmpdir(), supervisor: 'runtime_app',
    spawnChild(_node, args) {
      assert.ok(args.includes('--desktop-occupancy=1'))
      return fixture.child
    },
    takeSelectedPackage: async () => { throw new Error('unused selection') }, onEvent() {},
    onDesktopOccupancy: occupied => state.push(occupied ? 'held' : 'released'),
    onDisconnect: () => state.push('disconnected'),
  })
  const frame = { kind: 'runtime_desktop_occupancy', version: 1, instance_id: 'fixture-instance', sequence: 10, occupied: true }
  try {
    const connection = supervisor.request({ request_id: 'occupancy-handshake', method: 'describe', params: {} })
    fixture.child.emit('message', frame)
    assert.deepEqual(state, [], 'before the Host handshake there is no authorized owner')
    fixture.respond(description)
    await flush()
    fixture.respond(description)
    await connection
    fixture.child.emit('message', { ...frame, instance_id: 'earlier-instance' })
    fixture.child.emit('message', { ...frame, occupied: 'true' })
    fixture.child.emit('message', { ...frame, extra: 'private task data' })
    fixture.child.emit('message', frame)
    fixture.child.emit('message', { ...frame, sequence: 9, occupied: false })
    fixture.child.emit('message', { ...frame, occupied: false })
    assert.deepEqual(state, ['held'])
    fixture.child.emit('message', { ...frame, sequence: 11, occupied: false })
    fixture.child.disconnect()
    fixture.child.emit('message', { ...frame, sequence: 12 })
    assert.deepEqual(state, ['held', 'released', 'disconnected'])
  } finally { if (fixture.child.connected) fixture.child.disconnect() }
})

test('a normal mutation awaiting handshake is rechecked before it reaches a pairing-protected Host', async () => {
  const f = controlledHost()
  let pairing = false
  const supervisor = new RuntimeSupervisor({
    nodeExecutable: process.execPath, hostEntry: 'isolated-pairing-fixture', home: os.tmpdir(), supervisor: 'runtime_app',
    spawnChild: () => f.child, takeSelectedPackage: async () => { throw new Error('unused selection') }, onEvent() {}, onDisconnect() {},
    beforeManagementRequest(method) { if (pairing && method === 'start') throw new Error('pairing in progress') },
  })
  try {
    const start = supervisor.request({ request_id: 'delayed-start', method: 'start', params: { request_key: 'fixture-start' } })
    assert.equal(f.child.sent[0]?.method, 'describe')
    pairing = true
    f.respond(description)
    await assert.rejects(start, /pairing in progress/)
    assert.equal(f.child.sent.some(request => request.method === 'start'), false)
  } finally { f.child.disconnect() }
})

function lifecycleHost(advert: 'valid' | 'malformed' | 'absent', proof: 'closed' | 'refused' | 'unbound') {
  const f = controlledHost(); let state = 'reconciling'; let kills = 0, events = 0
  f.child.kill = (() => { kills++; return false }) as ChildProcess['kill']
  f.child.send = ((request: Record<string, unknown>, callback?: (error: Error | null) => void) => {
    f.child.sent.push(request); callback?.(null)
    queueMicrotask(() => {
      if (request.kind === 'runtime_shutdown_request') {
        const reply = { kind: 'runtime_shutdown_response', instance_id: 'fixture-instance', request_id: request.request_id, method: 'runtime.shutdown', code: 0, error: '', result: { closed: true } }
        if (proof === 'unbound') {
          f.child.emit('message', { ...reply, instance_id: 'previous-instance' })
          f.child.emit('message', { ...reply, extra: true })
          const { kind: _kind, instance_id: _instance, ...normalH1 } = reply
          f.child.emit('message', normalH1)
          f.child.disconnect() // Actual exit without the private proof is insufficient.
        } else if (proof === 'refused') f.child.emit('message', { ...reply, code: 11, error: 'owned execution still active', result: null })
        else { f.child.emit('message', reply); f.child.disconnect() }
        return
      }
      let result: unknown
      if (request.method === 'describe') {
        if (advert !== 'absent') f.child.emit('message', { kind: 'runtime_lifecycle', instance_id: 'fixture-instance', idle_exit: true, version: 1, ...(advert === 'malformed' ? { extra: true } : {}) })
        result = description
      }
      if (request.method === 'getState') result = { instance_id: 'fixture-instance', state }
      if (request.method === 'stop') { state = 'stopped'; result = { operation_id: 'stop', operation: 'stop', status: 'succeeded', code: 0, error: '' } }
      if (request.method === 'operations.get') result = { operation_id: 'stop', operation: 'stop', status: 'succeeded', code: 0, error: '' }
      f.child.emit('message', { request_id: request.request_id, method: request.method, code: 0, error: '', result })
    })
    return true
  }) as ChildProcess['send']
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: 'isolated-lifecycle-fixture', home: os.tmpdir(), supervisor: 'runtime_app', spawnChild: () => f.child,
    takeSelectedPackage: async () => { throw new Error('unused selection') }, onEvent: () => { events++ }, onDisconnect() {} })
  return { ...f, supervisor, counts: () => ({ kills, events }) }
}

test('historical management close requires advertised private proof and never synthesizes a stop operation', async () => {
  const f = lifecycleHost('valid', 'closed')
  try {
    await f.supervisor.request({ request_id: 'describe', method: 'describe', params: {} }); await f.supervisor.stopAndExit()
    assert.equal(f.child.sent.filter(request => request.kind === 'runtime_shutdown_request').length, 1)
    assert.equal(f.child.sent.some(request => request.method === 'stop'), false)
    assert.deepEqual(f.counts(), { kills: 0, events: 0 })
  } finally { if (f.child.connected) f.child.disconnect() }
})

test('unbound, extra-field or ordinary H1-shaped replies cannot prove private shutdown even when child exits', async () => {
  const f = lifecycleHost('valid', 'unbound')
  try {
    await f.supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
    await assert.rejects(f.supervisor.stopAndExit(), /退出|断开|不兼容|未确认/)
    assert.deepEqual(f.counts(), { kills: 0, events: 0 })
  } finally { if (f.child.connected) f.child.disconnect() }
})

test('old Host without advert, malformed advert and owned refusal all retain the normal stop-and-drain path', async () => {
  for (const [advert, proof] of [['absent', 'closed'], ['malformed', 'closed'], ['valid', 'refused']] as const) {
    const f = lifecycleHost(advert, proof)
    try {
      await f.supervisor.request({ request_id: 'describe', method: 'describe', params: {} }); await f.supervisor.stopAndExit()
      assert.equal(f.child.sent.filter(request => request.method === 'stop').length, 1)
      assert.equal(f.child.sent.filter(request => request.kind === 'runtime_shutdown_request').length, advert === 'valid' ? 1 : 0)
      assert.equal(f.counts().kills, 0)
    } finally { if (f.child.connected) f.child.disconnect() }
  }
  assert.throws(() => parseRuntimeRequest({ request_id: 'renderer', method: 'runtime.shutdown', params: {} }), /无效/)
})

test('trusted supervisor handshakes through normal H1 and waits for stop plus actual exit', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'h3-supervisor-'))
  const entry = path.join(root, 'host.cjs'); await writeFile(entry, host)
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: entry, home: root, supervisor: 'desktop', takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {} })
  try {
    const reply = await supervisor.request({ request_id: 'ui-description', method: 'describe', params: {} })
    assert.equal(reply.request_id, 'ui-description')
    assert.equal(supervisor.instanceId, 'fixture-instance')
    await supervisor.stopAndExit()
    assert.equal(supervisor.instanceId, '')
    await assert.rejects(supervisor.request({ request_id: 'late-start', method: 'start', params: { request_key: 'late' } }), /正在退出/,
      'Final window cleanup must not let the renderer recreate a consumer after a confirmed shutdown')
  } finally { await supervisor.stopAndExit(); await rm(root, { recursive: true, force: true }) }
})

test('startup error stays associated with caller describe instead of being inferred from stderr', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'h3-supervisor-'))
  const entry = path.join(root, 'host.cjs')
  await writeFile(entry, `process.on('message',m=>process.send({request_id:m.request_id,method:m.method,code:4,error:'已有Runtime实例',result:null},()=>process.exit(1)))`)
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: entry, home: root, supervisor: 'desktop', takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {} })
  try {
    const result = await supervisor.request({ request_id: 'caller', method: 'describe', params: {} })
    assert.deepEqual(result, { request_id: 'caller', method: 'describe', code: 4, error: '已有Runtime实例', result: null })
    await supervisor.stopAndExit()
  } finally { await rm(root, { recursive: true, force: true }) }
})

test('a canceled automatic start never reaches the Host even if bootstrap finishes after a manual stop', async () => {
  const { child, respond } = controlledHost()
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: 'controlled', home: os.tmpdir(), supervisor: 'runtime_app', spawnChild: () => child,
    takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {} })
  const autoStart = new AbortController()
  try {
    const automatic = supervisor.request({ request_id: 'auto', method: 'start', params: { request_key: 'auto' } }, autoStart.signal)
    autoStart.abort()
    const manual = supervisor.request({ request_id: 'user', method: 'stop', params: { request_key: 'user' } })
    respond(description)
    await assert.rejects(automatic, { name: 'AbortError' })
    await flush()
    assert.deepEqual(child.sent.map(request => request.method), ['describe', 'stop'])
    respond({ operation_id: 'stop', operation: 'stop', status: 'succeeded', code: 0, error: '' })
    assert.equal((await manual).code, 0)
  } finally { child.disconnect() }
})

test('renderer cannot turn the management channel into shell or filesystem access', () => {
  for (const value of [
    { request_id: 'r', method: 'spawn', params: { command: 'anything' } },
    { request_id: 'r', method: 'plugins.import', params: { request_key: 'k', selection_ref: 'ref', path: 'C:/private' } },
    { request_id: 'r', method: 'describe', params: {}, kind: 'runtime_platform_request' },
  ]) assert.throws(() => parseRuntimeRequest(value), /无效/)
})

test('package callbacks use the private frame and only the bound current instance', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'h3-supervisor-'))
  const entry = path.join(root, 'host.cjs'); await writeFile(entry, host)
  let calls = 0
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: entry, home: root, supervisor: 'desktop', onEvent: () => {}, onDisconnect: () => {},
    takeSelectedPackage: async input => {
      calls++; assert.deepEqual(input, { instance_id: 'fixture-instance', selection_ref: 'ref', request_key: 'key' })
      return { staged_path: path.join(root, 'frozen.zip'), size: 10, sha256: 'a'.repeat(64) }
    } })
  try {
    const result = await supervisor.request({ request_id: 'import', method: 'plugins.import', params: { selection_ref: 'ref', request_key: 'key' } })
    assert.equal(result.code, 0); assert.equal(calls, 1)
    assert.equal(Object.hasOwn(result.result as object, 'staged_path'), false, 'Private filesystem capabilities must not escape through the renderer result')
  } finally { await supervisor.stopAndExit(); await rm(root, { recursive: true, force: true }) }
})

test('retrying a timed out bootstrap reuses the living Host rather than creating another consumer', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'h3-supervisor-'))
  const entry = path.join(root, 'host.cjs')
  await writeFile(entry, `let first=true; ${host.replace("if(m.method==='describe')result=", "if(m.method==='describe'&&first){first=false;return} if(m.method==='describe')result=")}`)
  let spawned = 0
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: entry, home: root, supervisor: 'desktop', requestTimeoutMs: 500,
    spawnChild: (node, args, options) => { spawned++; return spawn(node, args, options) },
    takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {} })
  try {
    await assert.rejects(supervisor.request({ request_id: 'first', method: 'describe', params: {} }), /超时/)
    const retry = await supervisor.request({ request_id: 'retry', method: 'describe', params: {} })
    assert.equal(retry.code, 0)
    assert.equal(spawned, 1, 'A timeout is not proof that the original consumer exited')
  } finally { await supervisor.stopAndExit(); await rm(root, { recursive: true, force: true }) }
})

test('uncertain stop preserves its historical operation and requires a new explicit stop check before exiting', async () => {
  const root = await mkdtemp(path.join(os.tmpdir(), 'h3-supervisor-'))
  const entry = path.join(root, 'host.cjs')
  await writeFile(entry, `let stops=0; ${host
    .replace("if(m.method==='stop'){const op={operation_id:'stop-id',operation:'stop',status:'succeeded',code:0,error:''};", "if(m.method==='stop'){stops++;const op={operation_id:'stop-'+stops,operation:'stop',status:stops===1?'reconciling':'succeeded',code:0,error:''};")}`)
  let disconnected = 0
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: entry, home: root, supervisor: 'desktop',
    takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => { disconnected++ } })
  try {
    await supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
    await assert.rejects(supervisor.stopAndExit(), /需要核对/)
    assert.equal(disconnected, 0, 'Uncertain business effects must not be turned into process termination')
    assert.equal(supervisor.instanceId, 'fixture-instance')
    assert.equal((await supervisor.request({ request_id: 'state', method: 'getState', params: {} })).code, 0)
    await supervisor.stopAndExit()
    assert.equal(disconnected, 1, 'One closed management connection should invalidate consumers once')
    assert.equal(supervisor.instanceId, '')
  } finally { await supervisor.stopAndExit(); await rm(root, { recursive: true, force: true }) }
})

test('slow local bootstrap and list can exceed fifteen seconds within the bounded management budget', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { child, respond } = controlledHost()
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: 'controlled', home: os.tmpdir(), supervisor: 'desktop', spawnChild: () => child,
    takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {} })
  try {
    let completed = false
    const pending = supervisor.request({ request_id: 'slow-bootstrap', method: 'describe', params: {} }).then(reply => { completed = true; return reply })
    t.mock.timers.tick(16_000); await flush()
    assert.equal(completed, false, 'Initial resource checks may legitimately exceed the obsolete fifteen-second budget')
    respond(description); await flush(); respond(description)
    assert.equal((await pending).code, 0)
    const list = supervisor.request({ request_id: 'slow-list', method: 'plugins.list', params: {} })
    await flush(); t.mock.timers.tick(45_000); await flush()
    respond({ instance_id: 'fixture-instance', revision: 0, plugins: [] })
    assert.equal((await list).code, 0, 'Signed package refresh under scanning pressure must keep its current-instance result')
  } finally { child.disconnect(); await supervisor.stopAndExit(); t.mock.timers.reset() }
})

test('budget exhaustion finishes waiting while a late bootstrap cannot establish the old request', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { child, respond } = controlledHost(); let spawned = 0
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: 'controlled', home: os.tmpdir(), supervisor: 'desktop', spawnChild: () => { spawned++; return child },
    takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {} })
  try {
    const expired = assert.rejects(supervisor.request({ request_id: 'expired', method: 'describe', params: {} }), /超时/)
    t.mock.timers.tick(120_001); await expired
    respond(description, 0); assert.equal(supervisor.instanceId, '', 'Expired correlation IDs cannot refresh the connection')
    const retry = supervisor.request({ request_id: 'fresh-query', method: 'describe', params: {} })
    respond(description); await flush(); respond(description)
    assert.equal((await retry).code, 0)
    assert.equal(spawned, 1, 'A waiting budget is not proof of process exit or permission to create a second consumer')
  } finally { child.disconnect(); await supervisor.stopAndExit(); t.mock.timers.reset() }
})

test('disconnect finishes pending queries immediately rather than keeping the full management budget', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { child, respond } = controlledHost(); let disconnected = 0
  const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: 'controlled', home: os.tmpdir(), supervisor: 'desktop', spawnChild: () => child,
    takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => { disconnected++ } })
  try {
    const connected = supervisor.request({ request_id: 'connected', method: 'describe', params: {} })
    respond(description); await flush(); respond(description); await connected
    const cancelled = assert.rejects(supervisor.request({ request_id: 'pending-list', method: 'plugins.list', params: {} }), /断开|退出/)
    await flush(); child.disconnect(); await cancelled
    respond({ instance_id: 'fixture-instance', revision: 99, plugins: [] })
    assert.equal(supervisor.instanceId, '')
    assert.equal(disconnected, 1)
  } finally { await supervisor.stopAndExit(); t.mock.timers.reset() }
})


for (const product of ['desktop', 'runtime_app'] as const) {
  for (const configured of [true, false]) {
    test(`${product} Host keeps legacy WeCom settings for installed old plugins and isolates other credentials when configured=${configured}`, async () => {
      const root = await mkdtemp(path.join(os.tmpdir(), 'h3-boss-env-'))
      const entry = path.join(root, 'host.cjs')
      const excluded = ['OPENAI_API_KEY', 'ZHIPUAI_API_KEY', 'DEVICE_TOKEN', 'AIDWORK_DEVICE_TOKEN',
        'AIDWORK_RUNTIME_DEVICE_TOKEN', 'AID_BOSS_DEVICE_TOKEN',
        'NODE_OPTIONS', 'NODE_PATH', 'AID_BOSS_SERVER_EXTRA', 'AIDWORK_RUNTIME_SERVER', 'AIDWORK_RUNTIME_DEVICE_TOKEN']
      const keys = [...excluded, 'AID_BOSS_SERVER_URL', 'AID_BOSS_SERVER_TOKEN', 'AID_WECOM_SERVER_URL', 'AID_WECOM_SERVER_TOKEN', 'AIDWORK_RUNTIME_HOME', 'AIDWORK_RUNTIME_CLEAN_GENERATION', 'APPDATA']
      const previous = new Map(keys.map(key => [key, process.env[key]]))
      const url = 'https://vision-backend.invalid', token = 'fixture-boss-token-not-a-real-credential'
      const wecomUrl = 'https://wecom-calibration.invalid', wecomToken = 'fixture-wecom-token-not-a-real-credential'
      const evidence = `{
        boss_url: process.env.AID_BOSS_SERVER_URL === undefined,
        boss_token: process.env.AID_BOSS_SERVER_TOKEN === undefined,
        wecom_url: process.env.AID_WECOM_SERVER_URL === ${JSON.stringify(wecomUrl)},
        wecom_token: process.env.AID_WECOM_SERVER_TOKEN === ${JSON.stringify(wecomToken)},
        unrelated_secrets_absent: ${JSON.stringify(excluded)}.every(key => process.env[key] === undefined),
        controlled_home: process.env.AIDWORK_RUNTIME_HOME === ${JSON.stringify(root)},
        controlled_generation: process.env.AIDWORK_RUNTIME_CLEAN_GENERATION === ${product === 'runtime_app' ? "'1'" : 'undefined'},
        system_environment_preserved: process.env.APPDATA === 'fixture-system-appdata'
      }`
      await writeFile(entry, host.replace("host_version:'fixture',", `host_version:'fixture',environment_evidence:${evidence},`))
      const supervisor = new RuntimeSupervisor({ nodeExecutable: process.execPath, hostEntry: entry, home: root, supervisor: product,
        takeSelectedPackage: async () => { throw new Error('no selection') }, onEvent: () => {}, onDisconnect: () => {}, requestTimeoutMs: 5000 })
      try {
        for (const key of excluded) process.env[key] = key === 'NODE_OPTIONS' ? '--no-warnings' : 'fixture-unrelated-sensitive-value'
        process.env.AIDWORK_RUNTIME_HOME = 'parent-home-must-not-override-product-home'
        process.env.AIDWORK_RUNTIME_CLEAN_GENERATION = 'parent-generation-must-not-override-product'
        process.env.APPDATA = 'fixture-system-appdata'
        process.env.AID_WECOM_SERVER_URL = wecomUrl; process.env.AID_WECOM_SERVER_TOKEN = wecomToken
        if (configured) { process.env.AID_BOSS_SERVER_URL = url; process.env.AID_BOSS_SERVER_TOKEN = token }
        else { delete process.env.AID_BOSS_SERVER_URL; delete process.env.AID_BOSS_SERVER_TOKEN }
        const reply = await supervisor.request({ request_id: 'environment-proof', method: 'describe', params: {} })
        assert.equal(reply.code, 0)
        assert.deepEqual((reply.result as { environment_evidence: unknown }).environment_evidence, {
          boss_url: true, boss_token: true, wecom_url: true, wecom_token: true,
          unrelated_secrets_absent: true, controlled_home: true,
          controlled_generation: true, system_environment_preserved: true,
        })
      } finally {
        try { await supervisor.stopAndExit() }
        finally {
          for (const [key, value] of previous) { if (value === undefined) delete process.env[key]; else process.env[key] = value }
          await rm(root, { recursive: true, force: true })
        }
      }
    })
  }
}

test('renderer management requests cannot supply backend credential or environment overrides', () => {
  for (const key of ['AID_BOSS_SERVER_URL', 'AID_BOSS_SERVER_TOKEN', 'env', 'token']) {
    assert.throws(() => parseRuntimeRequest({ request_id: 'renderer-env', method: 'start',
      params: { request_key: 'start', [key]: 'fixture-cannot-inject-main-environment' } }), /无效/)
  }
})

// ---- 契约 2.25：runtime_screen 私有帧与 screen.stop ----

function screenSupervisor(child: ChildProcess & { sent: Record<string, unknown>[] }, options: { frames?: unknown[]; screenCapture?: boolean; args?: string[]; supervisor?: 'desktop' | 'runtime_app'; runtimeProductVersion?: string } = {}) {
  // describe（握手与读取请求）自动应答；其余 H1 请求由测试用 respond() 手动应答
  child.send = ((message: Record<string, unknown>, callback?: (error: Error | null) => void) => {
    child.sent.push(message); callback?.(null)
    if (message.method === 'describe') queueMicrotask(() => child.emit('message', { request_id: message.request_id, method: 'describe', code: 0, error: '', result: description }))
    return true
  }) as ChildProcess['send']
  return new RuntimeSupervisor({
    nodeExecutable: process.execPath, hostEntry: 'controlled', home: os.tmpdir(), supervisor: options.supervisor ?? 'desktop',
    runtimeProductVersion: options.runtimeProductVersion,
    spawnChild: (_node, args) => { if (options.args) options.args.push(...args); return child },
    takeSelectedPackage: async () => { throw new Error('no selection') },
    onEvent: () => {}, onDisconnect: () => {},
    ...(options.frames ? { onScreenFrame: frame => { options.frames!.push(frame) } } : {}),
    ...(options.screenCapture ? { screenCapture: true } : {}),
  })
}

test('only Runtime App passes its package product version on managed child argv', async () => {
  for (const [kind, version, expected] of [
    ['runtime_app', '2.0.8', ['--runtime-product-version=2.0.8']],
    ['runtime_app', undefined, []],
    ['desktop', '2.0.8', []],
  ] as const) {
    const { child } = controlledHost()
    const args: string[] = []
    const supervisor = screenSupervisor(child, { args, supervisor: kind, runtimeProductVersion: version })
    try {
      await supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
      assert.deepEqual(args, ['controlled', `--supervisor=${kind}`, ...expected])
    } finally { if (child.connected) child.disconnect() }
  }
})

test('runtime_screen host frames are validated and delivered to the screen handler', async () => {
  const { child } = controlledHost()
  const frames: unknown[] = []
  const supervisor = screenSupervisor(child, { frames })
  try {
    await supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
    child.emit('message', { event: 'runtime_screen', version: 1, action: 'open', session_id: 'sess-1', stun_urls: ['stun:stun.example:3478'] })
    child.emit('message', { event: 'runtime_screen', version: 1, action: 'send', session_id: 'sess-1', message: { kind: 'answer', sdp: 'v=0' } })
    child.emit('message', { event: 'runtime_screen', version: 1, action: 'close', session_id: 'sess-1' })
    await flush()
    assert.deepEqual(frames, [
      { event: 'runtime_screen', version: 1, action: 'open', session_id: 'sess-1', stun_urls: ['stun:stun.example:3478'] },
      { event: 'runtime_screen', version: 1, action: 'send', session_id: 'sess-1', message: { kind: 'answer', sdp: 'v=0' } },
      { event: 'runtime_screen', version: 1, action: 'close', session_id: 'sess-1' },
    ])
    for (const bad of [
      { event: 'runtime_screen', version: 1, action: 'open', session_id: 'sess-1' },
      { event: 'runtime_screen', version: 1, action: 'open', session_id: 'sess-1', stun_urls: 'stun:example' },
      { event: 'runtime_screen', version: 1, action: 'send', session_id: 'sess-1', message: { kind: 'not-a-page-message' } },
      { event: 'runtime_screen', version: 1, action: 'send', session_id: 'sess-1' },
      { event: 'runtime_screen', version: 1, action: 'close', session_id: 'sess-1', extra: true },
      { event: 'runtime_screen', version: 2, action: 'close', session_id: 'sess-1' },
      { event: 'runtime_screen', version: 1, action: 'close', session_id: '' },
      { event: 'runtime_screen', version: 1, action: 'pause', session_id: 'sess-1' },
    ]) child.emit('message', bad)
    await flush()
    assert.equal(frames.length, 3, 'invalid frames are dropped without reaching the handler')
    assert.equal(parseRuntimeScreenHostFrame({ event: 'runtime_screen', version: 1, action: 'send', session_id: 's', message: { kind: 'degrade' } })?.action, 'send')
    assert.equal(parseRuntimeScreenHostFrame({ event: 'runtime_screen', version: 1, action: 'close', session_id: 'x'.repeat(201) }), null)
    assert.equal(parseRuntimeScreenHostFrame({ event: 'runtime_screen', version: 1, action: 'close', session_id: 's', stun_urls: [] }), null)
  } finally { if (child.connected) child.disconnect() }
})

test('screen page frames forward to the Host only after validation and with a live child', async () => {
  const { child } = controlledHost()
  const supervisor = screenSupervisor(child)
  try {
    await supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
    assert.equal(supervisor.sendScreenFrame({ event: 'runtime_screen', version: 1, session_id: 'sess-1', kind: 'offer', sdp: 'v=0' }), true)
    assert.equal(supervisor.sendScreenFrame({ event: 'runtime_screen', version: 1, session_id: 'sess-1', kind: 'window-crashed' }), true)
    assert.deepEqual(child.sent.filter(frame => (frame as Record<string, unknown>).event === 'runtime_screen'), [
      { event: 'runtime_screen', version: 1, session_id: 'sess-1', kind: 'offer', sdp: 'v=0' },
      { event: 'runtime_screen', version: 1, session_id: 'sess-1', kind: 'window-crashed' },
    ])
    for (const bad of [
      { event: 'runtime_screen', version: 1, session_id: 'sess-1', kind: 'unknown-kind' },
      { event: 'runtime_screen', version: 1, session_id: '', kind: 'offer' },
      { event: 'runtime_screen', version: 2, session_id: 'sess-1', kind: 'connected' },
      null,
    ]) assert.equal(supervisor.sendScreenFrame(bad), false, 'invalid page frames are dropped')
    assert.equal(child.sent.filter(frame => (frame as Record<string, unknown>).event === 'runtime_screen').length, 2)
  } finally { if (child.connected) child.disconnect() }
  assert.equal(supervisor.sendScreenFrame({ event: 'runtime_screen', version: 1, session_id: 'sess-1', kind: 'connected' }), false, 'no forwarding without a live Host')
})

test('screen.stop passes validation and forwards to the Host; unknown methods stay rejected', async () => {
  const { child, respond } = controlledHost()
  const supervisor = screenSupervisor(child)
  try {
    await supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
    const reply = supervisor.request({ request_id: 'ui-screen', method: 'screen.stop', params: { request_key: 'rk-1', session_id: 'sess-1' } })
    await flush()
    const forwarded = child.sent.find(request => (request as Record<string, unknown>).method === 'screen.stop') as Record<string, unknown>
    assert.deepEqual({ ...forwarded, request_id: 'any' }, { request_id: 'any', method: 'screen.stop', params: { request_key: 'rk-1', session_id: 'sess-1' } })
    respond({ operation_id: 'screen-op', operation: 'screen.stop', status: 'succeeded', code: 0, error: '' })
    const settled = await reply
    assert.equal(settled.code, 0)
    assert.deepEqual(settled.result, { operation_id: 'screen-op', operation: 'screen.stop', status: 'succeeded', code: 0, error: '' })
    assert.throws(() => parseRuntimeRequest({ request_id: 'ui', method: 'screen.stop', params: { session_id: 's' } }), /参数无效/)
    assert.throws(() => parseRuntimeRequest({ request_id: 'ui', method: 'screen.pause', params: { request_key: 'k', session_id: 's' } }), /无效/)
  } finally { if (child.connected) child.disconnect() }
})

test('screen capture capability is declared through the spawn arguments only when configured', async () => {
  for (const screenCapture of [true, false]) {
    const { child } = controlledHost()
    const args: string[] = []
    const supervisor = screenSupervisor(child, { screenCapture, args })
    try {
      await supervisor.request({ request_id: 'describe', method: 'describe', params: {} })
      assert.equal(args.includes('--screen-capture=1'), screenCapture)
    } finally { if (child.connected) child.disconnect() }
  }
})
