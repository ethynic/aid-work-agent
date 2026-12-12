import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createServer } from 'node:http'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { resolve, dirname } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import WebSocket, { WebSocketServer } from 'ws'
import { withPage } from '../dist/cdp.js'
import { Records } from '../dist/records.js'
import { inspect } from '../dist/status.js'
import { execute } from '../dist/commands.js'
import { fillEditor } from '../dist/input.js'

test('真实 CLI 观察链只接受同一企业域，敏感 URL 不出现在结果，连接按次释放', async t => {
  let url = 'https://rd6.zhaopin.com/app?private'
  const server = createServer((_, res) => res.end(JSON.stringify([
    { id: 'T', type: 'page', url, webSocketDebuggerUrl: 'ws://invalid.invalid' },
  ])))
  const ws = new WebSocketServer({ server, path: '/devtools/page/T' })
  let live = url
  ws.on('connection', socket => socket.on('message', raw => {
    const {method, id} = JSON.parse(raw.toString())
    assert.equal(method, 'Page.getFrameTree')
    socket.send(JSON.stringify({ method:'Page.frameAttached' }))
    socket.send(JSON.stringify({ id, result: { frameTree: { frame: { url: live } } } }))
  }))
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => { ws.close(); server.close() })
  const check = () => inspect(server.address().port, AbortSignal.timeout(2000))
  const ok = await check()
  assert.equal(ok.success, true)
  assert.equal(ok.data.logged_in, null)
  assert.doesNotMatch(JSON.stringify(ok), /private|https/)
  live = 'https://unrelated.invalid/'
  assert.equal((await check()).code, 'TARGET_CHANGED')
  live = url = 'https://passport.zhaopin.com/org/login'
  assert.equal((await check()).code, 'LOGIN_REQUIRED')
  await delay(100)
  assert.equal(ws.clients.size, 0)
})

const page = `<!doctype html><meta charset="utf-8">
  <button id="J1">开发</button><button id="J2" onclick="document.body.dataset.job=this.id">开发</button>
  <input id="editor">
  <article id="C1" data-kind="application">Java</article>
  <article id="C2" data-kind="application"></article>
  <article id="C3" data-kind="greeting">Go</article>
  <script>document.body.dataset.job='J1';fetch('/ready')</script>`

test('隔离 Chrome 读合成页，职位同名仍可定位，批读关闭项后续读与控件回读', { timeout: 35000 }, async t => {
  const chrome = process.env.CHROME_PATH ?? 'C:/Program Files/Google/Chrome/Application/chrome.exe'
  assert.ok(existsSync(chrome), '请设置 CHROME_PATH 指向已安装的 Chrome')
  const server = createServer((req, res) => {
    if (req.url === '/ready') {
      server.emit('loaded')
      res.end()
    } else {
      res.setHeader('Content-Type','text/html')
      res.end(page)
    }
  })
  const signal = AbortSignal.timeout(22000)
  const loaded = once(server, 'loaded', {signal})
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const origin = 'http://127.0.0.1:' + server.address().port
  const dist = resolve('dist')
  const profile = await mkdtemp(resolve(dist, 'chrome-'))
  const child = spawn(chrome, ['--headless=new','--no-first-run','--disable-default-apps','--disable-extensions',
    '--disable-background-networking','--disable-sync','--user-data-dir=' + profile, '--remote-debugging-port=0', origin],
    { windowsHide:true, stdio:'ignore' })
  const exited = once(child, 'exit')
  let browser
  t.after(async () => {
    server.close()
    if (browser?.readyState === WebSocket.OPEN) {
      browser.send(JSON.stringify({ id:1, method:'Browser.close' }))
      await Promise.race([exited, delay(3000, undefined, { ref:false })])
    }
    browser?.terminate()
    if (child.exitCode === null) child.kill()
    await exited
    assert.equal(dirname(profile), dist)
    await rm(profile, { recursive:true, force:true, maxRetries:10, retryDelay:150 })
  })
  const file = resolve(profile, 'DevToolsActivePort')
  while (!existsSync(file)) await delay(100, undefined, {signal})
  const [number, path] = (await readFile(file, 'utf8')).split(/\r?\n/)
  const port = Number(number)
  browser = new WebSocket('ws://127.0.0.1:' + port + path)
  await once(browser, 'open', { signal })
  const identify = u => u.origin === origin ? 'enterprise' : undefined
  await loaded
  await withPage(port, signal, identify, async call => {
    const evaluate = async expression => {
      const out = await call('Runtime.evaluate', { expression, returnByValue:true })
      assert.equal(out.exceptionDetails, undefined)
      return out.result.value
    }
    while (await evaluate('document.readyState') !== 'complete') await delay(100, undefined, {signal})
    const jobs = await evaluate('[...document.querySelectorAll("button")].map(b=>({job_ref:b.id,name:b.innerText}))')
    const observe = () => evaluate(`(() => {
      const {x,y}=J2.getBoundingClientRect()
      return {account:'A', selected:document.body.dataset.job, target:document.elementFromPoint(x+3,y+3).id,
        point:{x:x+3,y:y+3,cssW:innerWidth,cssH:innerHeight}}
    })()`)
    const click = async ({x,y},s,verify) => {
      await verify()
      await evaluate('document.elementFromPoint(' + x + ',' + y + ').click()')
    }
    const scope = {enterprise:'E',account:'A',job:'J1',source:'inbox'}
    const pageAdapter = {
      scope, jobs:async () => ({rows:jobs,exhausted:true}),
      selection:() => ({port,observe,click}), marksRead:false,
    }
    const context = { page:pageAdapter, store:new Records(resolve(profile,'test-state')) }
    const run = (name,args) => execute(context,name,args,signal)
    assert.equal((await run('list-jobs',{keyword:'开发'})).data.items.length, 2)
    assert.equal((await run('select-job',{job_ref:'J2'})).code,'OK')
    scope.job = await evaluate('document.body.dataset.job')
    const raw = await evaluate('[...document.querySelectorAll("article")].map(a=>({inbox_ref:a.id,kind:a.dataset.kind,unread:true}))')
    pageAdapter.inbox = async () => ({rows:raw,exhausted:true})
    const refs = (await run('list-inbox',{job_ref:'J2'})).data.items.map(row => row.inbox_ref)
    pageAdapter.read = async ref => {
      const summary = await evaluate('document.getElementById(' + JSON.stringify(ref) + ').innerText')
      return { ...scope, job:await evaluate('document.body.dataset.job'), ref, state: summary ? 'ready' : 'closed', summary }
    }
    const first = await run('resume-batch', {candidate_refs: refs, limit:2})
    assert.equal(first.data.items[0].summary, 'Java')
    assert.equal(first.data.items[1].status, 'skipped')
    const rest = await run('resume-batch', {cursor:first.data.next_cursor})
    assert.deepEqual(rest.data.items.map(row => row.summary), ['Go'])
    await evaluate('editor.focus()')
    const state = () => evaluate('({key: editor.id, focused:editor===document.activeElement, value:editor.value})')
    await fillEditor('editor','你好 😊', state, (key, text) => evaluate(
      'if(editor.id===' + JSON.stringify(key) + '&&editor===document.activeElement&&!editor.value)editor.value=' + JSON.stringify(text)
    ),signal)
    assert.equal((await state()).value, '你好 😊')
  })
  assert.equal(child.exitCode, null)
})
