import { test } from 'node:test'
import assert from 'node:assert/strict'
import { after } from 'node:test'
import { resolve, dirname } from 'node:path'
import { mkdtempSync, rmSync } from 'node:fs'
import { execute } from '../dist/commands.js'
import { Records, StorageError } from '../dist/records.js'
import { BatchReader, listInbox, listJobs } from '../dist/recruiting.js'
import { selectJob, fillEditor } from '../dist/input.js'
import { reply } from '../dist/reply.js'

const scope = { enterprise:'E', account: 'A', job: 'J', source: 'inbox' }
const home = mkdtempSync(resolve('dist','batch-'))
after(() => {
  assert.equal(dirname(home), resolve('dist'))
  rmSync(home, { recursive:true, force:true })
})
const reader = new BatchReader(new Records(home))
const readBatch = reader.read.bind(reader)
const normal = async (ref, signal) => {
  signal.throwIfAborted()
  return { ...scope, ref, state: 'ready', summary: 'Java' }
}
const signal = AbortSignal.timeout(120000)

test('10 份中 1 份关闭，1 份重绘恢复，保留其余 9 份且不重开关闭项', async () => {
  const calls = []
  const refs = Array.from({length: 10}, (_, i) => 'C' + i)
  const result = await readBatch(scope, { candidate_refs: [...refs, refs[0]], limit: 10 }, async (ref, s) => {
    const retry = calls.includes(ref)
    calls.push(ref)
    if (ref === 'C1') return { ...scope, ref, state: 'closed' }
    if (ref === 'C4' && !retry) return { ...scope, ref, state: 'loading' }
    return normal(ref, s)
  }, signal)
  assert.equal(result.code, 'PARTIAL_RESULT')
  assert.equal(result.data.items.filter(i => i.status === 'completed').length, 9)
  assert.equal(result.data.items[1].code, 'RESUME_UNAVAILABLE')
  assert.equal(calls.filter(r => r === 'C1').length, 1)
  assert.equal(calls.filter(r => r === 'C4').length, 2)
  assert.equal(result.data.remaining, 0)
})

test('读完前两份即限流，恢复仅读剩余；不能跨企业复用游标', async () => {
  const page = await readBatch(scope, { candidate_refs: ['a','b','c','d'] }, async (ref, s) => {
    if (ref === 'c') return { ...scope, ref, state: 'limit' }
    return normal(ref, s)
  }, signal)
  assert.equal(page.data.stop_reason, 'VIEW_LIMIT')
  assert.equal(page.data.remaining, 2)
  const cursor = page.data.next_cursor
  assert.equal((await readBatch({ ...scope, account: 'B' }, { cursor }, normal, signal)).code, 'CURSOR_STALE')
  const next = await readBatch(scope, { cursor }, normal, signal)
  assert.deepEqual(next.data.items.map(r => r.candidate_ref), ['c', 'd'])
})

test('归属不符、全部关闭、读取超时和取消不能报完成；坏参数不会打开详情', async () => {
  const args = { candidate_refs: ['a','b'] }
  for (const input of [{ ...args, cursor: {} }, { ...args, limit: 11 }, {candidate_refs: [' ']}, {}]) {
    assert.equal((await readBatch(scope, input, assert.fail, signal)).code, 'INVALID_ARGUMENT')
  }
  const wrong = await readBatch(scope, args, async () => ({...scope, state: 'ready', ref: 'x', summary: 'private'}), signal)
  assert.equal(wrong.success, false)
  assert.doesNotMatch(JSON.stringify(wrong), /private/)
  const denied = await readBatch(scope, {candidate_refs:['c','d']}, async ref => ({...scope, ref, state: 'closed'}), signal)
  assert.equal(denied.code, 'RESUME_UNAVAILABLE')
  const abort = new AbortController()
  const cancelled = await readBatch(scope, {candidate_refs:['e','b']}, async (ref, s) => {
    if (ref === 'b') abort.abort()
    return normal(ref, s)
  }, abort.signal)
  assert.equal(cancelled.data.stop_reason, 'CANCELLED')
  assert.equal(cancelled.data.items[0].summary, 'Java')
  assert.equal(cancelled.data.remaining, 1)
  const interrupted = new AbortController()
  const timeout = await readBatch(scope, {candidate_refs:['f']}, async () => {
    setTimeout(() => interrupted.abort(new DOMException('timeout','TimeoutError')), 40)
    return new Promise(() => {})
  }, interrupted.signal)
  assert.equal(timeout.data.stop_reason, 'TIMEOUT')
})

test('职位同名不合并，收件严格区分来源与未读，不将未知当作未读', () => {
  const jobs = [{job_ref:'j1', name:'开发'}, {job_ref:'j2', name:'开发'}]
  assert.deepEqual(listJobs(jobs, {keyword:'开'}), jobs)
  const inbox = [{inbox_ref:'a', kind:'application', unread:true}, {inbox_ref:'b', kind:'unknown', unread:null}]
  assert.deepEqual(listInbox(inbox, { kind:'application', unread_only:true }), [inbox[0]])
  assert.throws(() => listInbox(inbox, { kind: 'invalid' }))
})

const point = { x: 30, y: 20, cssW: 900, cssH: 620 }
test('共享点击只在原职位仍选中时重新定位一次，已切换不重复点击', async () => {
  let current = 'a'
  let count = 0
  const observe = async () => ({ account: 'A', selected: current, target: 'b', point })
  const click = async (request, s, verify) => {
    await verify()
    assert.equal(request.cdpPort, 9222)
    assert.equal(request.x, point.x)
    if (++count === 2) current = 'b'
  }
  for (let i = 0; i < 2; i++) await selectJob(9222, 'A', 'b', observe, signal, click)
  assert.equal(count, 2)
  await assert.rejects(selectJob(9222, 'B', 'b', observe, signal, assert.fail), /TARGET_CHANGED/)
})

test('投递前重绘后旧坐标失效；同窗换焦、他人草稿不写，首次忽略可恢复', async () => {
  let moved = false
  const observe = async () => ({ account:'A', selected:'a', target:'b', point:{ ...point, x: moved ? 77 : 33 } })
  await assert.rejects(selectJob(9222,'A','b',observe,signal,async (_,s,verify) => {
    moved = true
    await verify()
    assert.fail()
  }), /TARGET_CHANGED/)
  const editor = { focused: true, key: 'chat', value: '' }
  let attempts = 0
  const write = async (key, value) => {
    assert.equal(key, editor.key)
    if (++attempts > 1) editor.value = value
  }
  await fillEditor('chat','中文 é 😊', async () => editor,write,signal)
  assert.equal(editor.value, '中文 é 😊')
  assert.equal(attempts, 2)
  await assert.rejects(fillEditor('chat','x',async () => editor,assert.fail,signal),/DRAFT_PRESENT/)
  await assert.rejects(fillEditor('other','x',async () => editor,assert.fail,signal),/TARGET_CHANGED/)
})

const expected = { thread: 'H', last: 'M', message: '相同消息' }
const baseline = { thread: 'H', last: 'M', draft: '' }

for (const stuck of ['observe', 'fill', 'submit', 'verify']) {
  test('取消或超时可结束悬挂的 ' + stuck + '，迟到返回不会继续输入或补发', async () => {
    const controller = new AbortController()
    const calls = []
    let release, received
    const gate = new Promise(resolve => { release = resolve })
    const step = async (stage, signal) => {
      calls.push(stage)
      if (stage !== stuck) return
      received = signal
      setImmediate(() => controller.abort(
        stage === 'verify' ? new DOMException('timeout', 'TimeoutError') : undefined
      ))
      await gate
      signal.throwIfAborted()
    }
    let draft = ''
    const pending = reply(expected, true, {
      observe: async s => { await step('observe', s); return { ...baseline, draft } },
      fill: async (text, s) => { await step('fill', s); draft = text },
      submit: async s => step('submit', s),
      verify: async s => step('verify', s),
    }, controller.signal)
    let timer
    try {
      const outcome = await Promise.race([pending, new Promise((_, reject) => {
        timer = setTimeout(() => reject(Error('未在取消后结束')), 500)
      })])
      const crossed = stuck === 'submit' || stuck === 'verify'
      assert.equal(outcome.code, crossed ? 'EXECUTION_UNKNOWN' : 'CANCELLED')
      assert.equal(outcome.effect, crossed ? 'unknown' : 'none')
      assert.equal(outcome.retryable, false)
      assert.equal(received.aborted, true)
      release()
      await new Promise(resolve => setImmediate(resolve))
      assert.equal(calls.filter(c => c === 'submit').length, crossed ? 1 : 0)
      assert.equal(calls.includes('verify'), stuck === 'verify')
      if (!crossed) assert.equal(draft, '')
    } finally {
      clearTimeout(timer)
      release()
    }
  })
}

test('预览、同事抢先回复、已有草稿均不输入不发送', async () => {
  for (const [snapshot, commit, code] of [
    [baseline, false, 'OK'], [{...baseline,last:'changed'},true,'STALE_THREAD'], [{...baseline,draft:'已有'},true,'DRAFT_PRESENT'],
  ]) {
    const result = await reply(expected, commit, { observe: async () => snapshot, fill: assert.fail, submit: assert.fail, verify: assert.fail }, signal)
    assert.equal(result.code, code)
  }
})

test('写前拒绝越界正文，输入后若会话已更新则零提交', async () => {
  const forbidden = { observe:assert.fail, fill:assert.fail, submit:assert.fail, verify:assert.fail }
  for (const message of [' ', 'first\nsecond', 'x'.repeat(501)]) {
    assert.equal((await reply({ ...expected, message }, true, forbidden, signal)).code, 'INVALID_ARGUMENT')
  }
  let current = baseline
  const result = await reply(expected, true, {
    ...forbidden, observe:async () => current,
    fill:async draft => { current = { ...baseline, last:'new', draft } },
  }, signal)
  assert.equal(result.code, 'STALE_THREAD')
})

test('已进入提交阶段，旧同文、未确认气泡或断连一律不能重发，只有新消息确认成功', async () => {
  for (const scenario of ['old', 'pending', 'disconnect', 'sent']) {
    let sends = 0
    let draft = ''
    const result = await reply(expected, true, {
      observe: async () => ({...baseline, draft}), fill: async text => { draft = text },
      submit: async () => { sends++; if (scenario === 'disconnect') throw Error('private') },
      verify: async () => ({ thread:'H', id:scenario === 'old' ? 'M' : 'N', after:'M', fromMe:true, text:draft, confirmed:scenario !== 'pending' }),
    }, signal)
    assert.equal(sends, 1)
    assert.equal(result.effect, scenario === 'sent' ? 'applied' : 'unknown')
    assert.equal(result.retryable, false)
    assert.doesNotMatch(JSON.stringify(result), /private|相同消息/)
  }
})

test('写前存储故障和持久化期间换会话均停止提交，保留其他会话可用', async () => {
  for (const mode of ['disk','changed']) {
    let draft = '', persisted = false, count = 0
    const page = {
      scope, replyTarget:async ()=>'H',
      observe:async () => ({ thread:'H', last:persisted ? 'new' : 'M', draft }),
      fill:async (_, text) => { draft = text },
      submit:async () => { count++ },
    }
    const store = {
      exclusive:(_, __, run) => run(),
      get:async () => undefined,
      put:async () => {
        if (mode === 'disk') throw new StorageError()
        persisted = true
      },
    }
    const out = await execute({ page, store }, 'send-to', { chat_ref:'H', expected_last:'M', message:'你好', commit:true }, signal)
    assert.equal(count,0)
    assert.equal(out.code, mode === 'disk' ? 'STORAGE_ERROR' : 'STALE_THREAD')
  }
})

for (const operation of ['greet','send-to']) {
  test(operation + ' 写入预记后在提交前中断，只撤本次记录并允许恢复', async () => {
    const abort = new AbortController()
    let draft = '', submits = 0, interrupt = true, failObserve = false, last = 'M'
    const page = {
      scope:{ ...scope, account:operation, source:'recommend' },
      greeting:async candidate => ({candidate,thread:'H',last:'M',template:'你好',units:0,contacted:false}),
      replyTarget:async () => 'H',
      observe:async () => {
        if (failObserve) throw Error('页面已断开')
        return {thread:'H',last,draft}
      },
      fill:async (_, text) => { draft = text },
      submit:async () => { submits++ },
      evidence:async () => ({thread:'H',after:last,id:'N',fromMe:true,confirmed:true,text:'你好'}),
    }
    const store = new Records(home)
    const ctx = {page,store}
    const history = []
    if (operation === 'send-to') {
      last = 'earlier'
      const previous = await execute(ctx,operation,{chat_ref:'H',expected_last:last,message:'你好',commit:true},signal)
      assert.equal(previous.effect,'applied')
      history.push(previous.data.receipt_ref)
      last = 'M'
      draft = ''
      submits = 0
    }
    const put = store.put.bind(store)
    let ledger
    store.put = async (key,data) => {
      await put(key,data)
      if (key.startsWith('send:') && interrupt) {
        ledger = key
        interrupt = false
        if (operation === 'greet') abort.abort()
        else failObserve = true
      }
    }
    const args = operation === 'greet'
      ? {candidate_ref:(await execute(ctx,'greet',{candidate_ref:'A'},signal)).data.candidate_ref,commit:true}
      : {chat_ref:'H',expected_last:'M',message:'你好',commit:true}
    const stopped = await execute(ctx,operation,args,abort.signal)
    assert.equal(stopped.code,operation === 'greet' ? 'CANCELLED' : 'PAGE_UNAVAILABLE')
    assert.equal(submits,0)
    assert.deepEqual((await store.get(ledger)).map(row=>row.receipt_ref),history)
    failObserve = false
    draft = ''
    assert.equal((await execute(ctx,operation,args,signal)).effect,'applied')
    assert.equal(submits,1)
  })
}
