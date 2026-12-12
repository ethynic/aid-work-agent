import { test } from 'node:test'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'
import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { readFileSync, readdirSync, writeFileSync, existsSync, mkdtempSync, rmSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { once } from 'node:events'
import { setTimeout as delay } from 'node:timers/promises'
import { dpapiUnprotect } from '@aid/local-tool-host-core/legacy/dpapi'
import { decodeProviderResult } from '@aid/local-tool-host-core/legacy/providerResult'

function scene(t) {
  const dist = resolve('dist')
  const home = mkdtempSync(resolve(dist, 'recovery-test-'))
  t.after(() => {
    assert.equal(dirname(home), dist)
    rmSync(home, {recursive:true, force:true, maxRetries:5})
  })
  const log = resolve(home,'calls')
  const calls = () => existsSync(log) ? readFileSync(log,'utf8').trim().split('\n') : []
  const args = command => ['tests/fixture.mjs', home, ...command, '--json']
  const options = overrides => ({ encoding:'utf8', env:{ ...process.env, ...overrides }, timeout:20000, windowsHide:true })
  function run(command, overrides = {}, expected = 0) {
    const child = spawnSync(process.execPath, args(command), options(overrides))
    assert.equal(child.status, expected, child.stderr || child.stdout || String(child.error))
    assert.equal(child.stderr,'')
    return child.stdout ? JSON.parse(child.stdout) : undefined
  }
  const start = command => spawn(process.execPath,args(command), options({SLOW:'yes'}))
  const files = () => readdirSync(home).filter(file => file.endsWith('.dat')).map(file => resolve(home,file))
  return {run,start,calls,files,home}
}

const first = ['resume-batch','--candidate-refs','A,B,A,C,D','--limit','2']
const resume = cursor => ['resume-batch','--cursor',cursor,'--limit','1']
const message = ['send-to','--chat-ref','H','--expected-last','M','--message','private-message','--commit']

for (const partial of [false,true]) {
  test('Runtime 解码保留' + (partial ? '批读部分结果与续读游标' : '真实状态入口的浏览器断连错误和重试标识'), async t => {
    const entry = partial ? ['tests/fixture.mjs',scene(t).home] : ['dist/cli/index.js']
    const client = new Client({name:'runtime-decode',version:'1.0'})
    t.after(() => client.close())
    await client.connect(new StdioClientTransport({
      command:process.execPath, args:[...entry,'mcp','--stdio'], env:{...process.env,ZHAOPIN_CDP_PORT:'1'},
    }))
    const reply = await client.callTool(partial
      ? {name:'zhaopin_resume_batch',arguments:{candidate_refs:['A','B','C'],limit:2}}
      : {name:'zhaopin_status',arguments:{}})
    const decoded = decodeProviderResult(reply)
    const report = decoded.result
    assert.equal(report.code,partial ? 'PARTIAL_RESULT' : 'CHROME_UNAVAILABLE')
    assert.equal(decoded.diagnostic,undefined)
    assert.equal(report.success,false)
    assert.equal(report.effect,'none')
    assert.equal(report.retryable,!partial)
    assert.deepEqual(report,reply.structuredContent)
    assert.deepEqual(decodeProviderResult({content:reply.content}).result,report)
    if (partial) {
      assert.equal(report.data.items[0].summary,'private-summary')
      assert.equal(report.data.items[1].status,'skipped')
      assert.equal(report.data.remaining,1)
      assert.ok(report.data.next_cursor)
    }
  })
}

test('独立进程按有序清单续读，旧游标、换身份和损坏一律零多读', async t => {
  const {run,calls,files} = scene(t)
  const out = run(first,{},1)
  assert.equal(out.data.remaining,2)
  const next = resume(out.data.next_cursor)
  for (const key of ['ENTERPRISE','ACCOUNT','JOB','SOURCE']) {
    assert.equal(run(next,{[key]:'changed'},1).code,'CURSOR_STALE')
  }
  const third = run(next)
  assert.deepEqual(third.data.items.map(row=>row.candidate_ref),['C'])
  assert.equal(run(next,{},1).code,'CURSOR_STALE')
  assert.equal(run(resume(third.data.next_cursor)).data.remaining,0)
  assert.deepEqual(calls(),['A','B','C','D'])
  const [file] = files()
  assert.doesNotMatch(await dpapiUnprotect(readFileSync(file,'utf8')),/private-summary/)
  writeFileSync(file,'broken')
  assert.equal(run(first,{},1).code,'STORAGE_ERROR')
  assert.deepEqual(calls(),['A','B','C','D'])
})

test('隔天重启的过期批次拒绝续读并清理，不能自动打开下一份', t => {
  const {run,calls,files} = scene(t)
  const next = resume(run(first,{},1).data.next_cursor)
  assert.equal(run(next,{TOMORROW:'yes'},1).code,'CURSOR_STALE')
  assert.deepEqual(calls(),['A','B'])
  assert.deepEqual(files(),[])
})

test('回执丢失和中途被杀后重交同一清单，从已持久化项后继续，历史只报状态', t => {
  const {run,calls} = scene(t)
  run([...first.slice(0,3),'--limit','4'],{CRASH:'C'},72)
  const recovered = run(first)
  assert.deepEqual(recovered.data.previous.map(r=>r.status),['completed','skipped'])
  assert.doesNotMatch(JSON.stringify(recovered.data.previous),/private-summary/)
  assert.deepEqual(calls(),['A','B','C','D'])
  const duplicate = run(first,{},1)
  assert.equal(duplicate.code,'PARTIAL_RESULT')
  assert.equal(duplicate.data.items.length,0)
  assert.deepEqual(calls(),['A','B','C','D'])
  assert.equal(run(['resume-detail','--candidate-ref','A']).data.summary,'private-summary')
})

test('两个独立进程不能同时消费同一续读游标', async t => {
  const {run,start,calls} = scene(t)
  const next = resume(run(first,{},1).data.next_cursor)
  const child = start(next)
  const exited = once(child,'exit')
  const until = Date.now()+8000
  while (!calls().includes('C') && Date.now() < until) await delay(50)
  assert.ok(calls().includes('C'))
  assert.equal(run(next,{},1).code,'BUSY')
  assert.equal((await exited)[0],0)
  assert.deepEqual(calls(),['A','B','C'])
})

test('触达前持久化，提交后崩溃和次日重试均只查证，独立会话继续发送', async t => {
  const {run,calls,files} = scene(t)
  run(message,{CRASH:'submit'},73)
  const pending = run(message,{TOMORROW:'yes',EVIDENCE:'absent'},1)
  assert.equal(pending.effect,'unknown')
  assert.equal(pending.retryable,false)
  const ref = pending.data.receipt_ref
  assert.ok(ref)
  assert.equal(run(['verify-send','--receipt-ref',ref],{ACCOUNT:'other'},1).code,'RECEIPT_NOT_FOUND')
  const other = message.map(v=>v==='H'?'H2':v)
  assert.equal(run(other).effect,'applied')
  assert.equal(run(['verify-send','--receipt-ref',ref]).data.status,'confirmed')
  assert.equal(run(message).effect,'applied')
  assert.deepEqual(calls().filter(c=>c.startsWith('send')),['send:H','send:H2'])
  for (const file of files()) assert.doesNotMatch(await dpapiUnprotect(readFileSync(file,'utf8')),/private-message/)
})

test('预览不填草稿，招呼绑定模板与额度，只接收核实过的最新版本', t => {
  const {run,calls} = scene(t)
  const preview = run(['greet','--candidate-ref','A'],{SOURCE:'recommend'})
  const commit = ['greet','--candidate-ref',preview.data.candidate_ref,'--commit','--max-chat-units','1']
  assert.equal(run(commit,{SOURCE:'recommend',TEMPLATE:'changed'},1).code,'PREVIEW_STALE')
  assert.equal(run(commit.slice(0,-2),{SOURCE:'recommend'},1).code,'CHAT_LIMIT')
  assert.deepEqual(calls(),[])
  assert.equal(run(commit,{SOURCE:'recommend'}).effect,'applied')
  assert.equal(run(commit,{SOURCE:'recommend'}).effect,'applied')
  assert.deepEqual(calls().filter(c=>c.startsWith('send')),['send:A'])
})

test('分页按稳定引用而非下标，过滤与来源变化、锚点失效均显式报错', t => {
  const {run} = scene(t)
  const list = ['list-jobs','--keyword','开发','--limit','1']
  const page = run(list)
  assert.equal(page.data.items[0].job_ref, 'J')
  const next = [...list,'--cursor',page.data.next_cursor]
  assert.equal(run(next,{REORDER:'yes'}).data.items[0].job_ref,'J2')
  assert.equal(run(next,{REMOVE:'yes'},1).code,'CURSOR_STALE')
  assert.equal(run(next.map(a=>a==='开发'?'产品':a),{},1).code,'CURSOR_STALE')
  assert.equal(run(['select-job','--job-ref','J2']).data.job_ref,'J2')
  const inbox = run(['list-inbox','--job-ref','J','--kind','greeting','--unread-only'])
  assert.deepEqual(inbox.data.items.map(i=>i.inbox_ref),['I'])
  assert.equal(inbox.data.unknown_unread,1)
  assert.equal(run(['list-inbox','--job-ref','J2'],{},1).code,'JOB_CHANGED')
})

test('筛选整组校验、读回并绑定，搜索与推荐参数不得混用', t => {
  const {run} = scene(t)
  const env = {SOURCE:'search'}
  const query = ['--job-ref','J','--source','search']
  assert.equal(run(['filter-options',...query],env).data.fields[0].label,'学历')
  const filter = ['filter',...query,'--filters',JSON.stringify([{label:'学历',options:['本科']}])]
  assert.equal(run(filter,{...env,IGNORE:'yes'},1).code,'FILTER_CHANGED')
  assert.equal(run([...filter,'--clear'],env,2).code,'INVALID_ARGUMENT')
  assert.equal(run([...filter.slice(0,-1),'[{"label":"学历","options":["未给出"]}]'],env,1).code,'FILTER_UNAVAILABLE')
  const ref = run(filter,env).data.filter_ref
  const list = ['list-candidates',...query,'--filter-ref',ref]
  assert.equal(run(list,env,2).code,'INVALID_ARGUMENT')
  list.push('--keywords','研发')
  assert.equal(run(list,env,1).code,'FILTER_CHANGED')
  assert.equal(run(list,{...env,FILTERED:'yes'}).data.items[0].candidate_ref,'A')
  assert.ok(run(['filter',...query,'--clear'],{...env,FILTERED:'yes'}).data.filter_ref)
})

test('历史分页排除锚点并保留最新基线，回复前预览、目标和草稿保护', t => {
  const {run,calls} = scene(t)
  assert.deepEqual(run(['list-chats','--job-ref','J','--unread-only']).data.items.map(i=>i.chat_ref),['H'])
  const read = ['read-chat','--chat-ref','H','--before','M','--limit','1']
  const history = run(read).data
  assert.deepEqual(history.items.map(i=>i.message_ref),['M2'])
  assert.equal(history.latest,'M')
  assert.equal(run(read,{MISMATCH:'yes'},1).code,'TARGET_CHANGED')
  assert.equal(run(message.slice(0,-1)).effect,'none')
  assert.equal(run(message,{DRAFT:'yes'},1).code,'DRAFT_PRESENT')
  assert.equal(run(message,{STALE:'yes'},1).code,'STALE_THREAD')
  assert.equal(run([...message,'--inbox-ref','I'],{},2).code,'INVALID_ARGUMENT')
  assert.deepEqual(calls(),[])
  const inbox = message.map(v=>v==='--chat-ref'?'--inbox-ref':v==='H'?'I':v)
  assert.equal(run(inbox).effect,'applied')
  assert.equal(run(message).effect,'applied')
  assert.deepEqual(calls(),['fill:H','send:H'])
})

test('可能置已读时，异常退出后的原项单列为未决，不自动重开', t => {
  const {run,calls} = scene(t)
  run(first,{CRASH:'A',MARKS:'yes'},72)
  const resumed = run(first,{MARKS:'yes'},1)
  assert.equal(resumed.data.previous[0].code,'READ_UNKNOWN')
  assert.equal(resumed.effect,'unknown')
  assert.deepEqual(calls(),['B','C'])
})

test('回复正在提交时同会话立即返回忙；重启遇到损坏的回执不能补发', async t => {
  const {run,start,calls,files} = scene(t)
  const child = start(message)
  const exited = once(child,'exit')
  const until = Date.now()+8000
  while (!calls().includes('send:H') && Date.now() < until) await delay(50)
  assert.ok(calls().includes('send:H'))
  assert.equal(run(message,{},1).code,'BUSY')
  assert.equal((await exited)[0],0)
  writeFileSync(files()[0],'broken')
  assert.equal(run(message,{},1).code,'STORAGE_ERROR')
  assert.deepEqual(calls(),['fill:H','send:H'])
})

test('MCP 与人工入口复用同一清单、业务校验和跨进程游标', async t => {
  const {run,home,calls} = scene(t)
  const client = new Client({name:'offline-zhaopin',version:'1.0'})
  t.after(() => client.close())
  await client.connect(new StdioClientTransport({
    command:process.execPath, args:['tests/fixture.mjs',home,'mcp','--stdio'],
    env:{...process.env,ZHAOPIN_CDP_PORT:'1'},
  }))
  const list = (await client.listTools()).tools
  assert.equal(list.length,14)
  assert.deepEqual(list.map(t=>t.name),run(['version']).tools.map(t=>t.name))
  const call = async (name,params) => (await client.callTool({name:'zhaopin_'+name, arguments:params})).structuredContent
  assert.equal((await call('send_to',{chat_ref:'H',inbox_ref:'I',message:'不可发送',expected_last:'M',commit:true})).code,'INVALID_ARGUMENT')
  assert.equal((await call('resume_batch',{candidate_refs:['A'],limit:'2'})).code,'INVALID_ARGUMENT')
  assert.deepEqual(calls(),[])
  const cursor = run(first,{},1).data.next_cursor
  assert.equal((await call('resume_batch',{cursor,limit:1})).data.items[0].candidate_ref,'C')
  assert.deepEqual(calls(),['A','B','C'])
})

test('权威拒绝回执和证据不足必须区分，重复同一意图仍不重发', t => {
  const {run,calls} = scene(t)
  const denied = run(message,{EVIDENCE:'rejected'},1)
  assert.equal(denied.data.status,'rejected')
  assert.equal(run(['verify-send','--receipt-ref',denied.data.receipt_ref],{},1).data.status,'rejected')
  assert.equal(run(message,{},1).data.status,'rejected')
  assert.deepEqual(calls(),['fill:H','send:H'])
})

test('同一基线拒绝后允许更正正文，未决或已确认时换文案仍不能补发', t => {
  const {run,calls} = scene(t)
  const change = body => message.map(v => v === 'private-message' ? body : v)
  const rejected = run(message,{EVIDENCE:'rejected'},1)
  assert.equal(rejected.code,'REJECTED')
  const corrected = run(change('corrected'),{EVIDENCE:'absent'},1)
  assert.equal(corrected.effect,'unknown')
  assert.notEqual(corrected.data.receipt_ref,rejected.data.receipt_ref)
  for (const last of ['M','newer']) {
    const blocked = run(change('other').map(v => v === 'M' ? last : v),{},1)
    assert.equal(blocked.data.receipt_ref,corrected.data.receipt_ref)
    assert.equal(blocked.effect,'unknown')
  }
  const other = message.map(v => v === 'H' ? 'H2' : v)
  assert.equal(run(other).effect,'applied')
  assert.equal(run(other.map(v => v === 'private-message' ? 'other' : v),{},1).code,'STALE_THREAD')
  assert.deepEqual(calls(),['fill:H','send:H','fill:H','send:H','fill:H2','send:H2'])
})

test('耗尽清单重交只复用历史状态，全跳过不能当作成功，全成功不再打开', t => {
  const {run,calls} = scene(t)
  for (const [candidate, expected, exit] of [['B','RESUME_UNAVAILABLE',1],['A','OK',0]]) {
    const args = ['resume-batch','--candidate-refs',candidate]
    assert.equal(run(args,{},exit).code,expected)
    const replay = run(args,{},exit)
    assert.equal(replay.code,expected)
    assert.equal(replay.data.items.length,0)
    assert.equal(replay.data.previous.length,1)
    assert.equal(replay.data.remaining,0)
  }
  assert.deepEqual(calls(),['B','A'])
})
