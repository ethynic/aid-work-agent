import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { runConformance } from '../../shared/mcp-conformance/suite.mjs'

const entry = 'dist/cli/index.js'
function cli(...args) {
  const result = spawnSync(process.execPath, [entry, ...args, '--json'], {
    env: { ...process.env, ZHAOPIN_CDP_PORT: '1' }, encoding: 'utf8', timeout: 6000,
  })
  assert.equal(result.stderr, '')
  return { exit: result.status, json: JSON.parse(result.stdout) }
}

test('version 只声明真实可运行的只读状态，未知参数和未开放发送在连接前失败', () => {
  const { exit, json } = cli('version')
  assert.equal(exit, 0)
  assert.equal(json.provider_id, 'ai.aidwork.zhaopin-recruiting')
  assert.match(json.schema_digest, /^sha256:[0-9a-f]{64}$/)
  assert.deepEqual(json.tool_declaration.tools, [{ name: 'zhaopin_status' }])
  assert.deepEqual(json.tools.map(t => t.name), ['zhaopin_status'])
  assert.equal(json.tools[0].annotations.readOnlyHint, true)
  for (const args of [['status', '--url', 'do-not-log'], ['send-to', '--message', 'do-not-log']]) {
    const result = cli(...args)
    assert.equal(result.exit, 2)
    assert.equal(result.json.code, 'INVALID_ARGUMENT')
    assert.doesNotMatch(JSON.stringify(result), /do-not-log/)
  }
})

test('断开 Chrome 时 doctor 独立加载原生模块，报告检查结果与修复提示', () => {
  const { exit, json } = cli('doctor')
  assert.equal(exit, 1)
  assert.equal(json.runtime_readiness.ready,false)
  assert.ok(json.runtime_readiness.reason)
  assert.equal(json.code, 'CHROME_UNAVAILABLE')
  assert.equal(json.effect, 'none')
  assert.equal(json.data.native_input, process.platform === 'win32')
  assert.match(json.message, /Chrome/)
})

test('第一方 stdio 契约含单飞、取消后释放与关闭，无业务参数注入 CDP 端口', { timeout: 45000 }, async () => {
  const tool = { name: 'zhaopin_status', arguments: {} }
  const makeSpawn = port => ({
    command: process.execPath, args: [entry, 'mcp', '--stdio'],
    env: { ZHAOPIN_CDP_PORT: String(port) },
  })
  const report = await runConformance({
    requireBase: import.meta.url, spawn: makeSpawn(1), expectTools: [tool.name], callProbe: tool,
    invalidProbe: { ...tool, arguments: { cdp_port: 1 } }, busyProbe: { makeSpawn, tool },
  })
  assert.equal(report.failed, 0, JSON.stringify(report.results))
  assert.ok(report.passed >= 8)
})

test('不能把相似域名当作企业页，多个标签时在握手前退出，不回显隐私', async t => {
  const { inspect } = await import('../dist/status.js')
  const rows = ['https://rd6.zhaopin.com.invalid/?private=1', 'https://www.zhaopin.com/', 'http://rd6.zhaopin.com/', 'blob:https://rd6.zhaopin.com/x']
  const server = createServer((req, res) => res.end(JSON.stringify(rows.map((url, i) => ({
    type: 'page', url, id: String(i), title: 'private',
  })))))
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => server.close())
  const check = () => inspect(server.address().port, AbortSignal.timeout(3000))
  assert.equal((await check()).code, 'TARGET_NOT_FOUND')
  rows.push('https://rd5.zhaopin.com/', 'https://rd6.zhaopin.com/')
  const result = await check()
  assert.equal(result.code, 'TARGET_AMBIGUOUS')
  assert.doesNotMatch(JSON.stringify(result), /private|https:/)
})

test('doctor 在 Runtime 的 5 秒探测期限内结算挂起的本机连接', async t => {
  const { spawn } = await import('node:child_process')
  const server = createServer(() => {})
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => server.close())
  const child = spawn(process.execPath, [entry, 'doctor','--json'], {
    env:{...process.env,ZHAOPIN_CDP_PORT:String(server.address().port)}, timeout:5000, windowsHide:true,
  })
  let output = ''
  child.stdout.on('data', bytes => { output += bytes })
  assert.equal((await once(child,'close'))[0],1)
  const report = JSON.parse(output)
  assert.equal(report.code,'TIMEOUT')
  assert.equal(report.runtime_readiness.ready,false)
})
