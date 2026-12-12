import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { spawnSync } from 'node:child_process'
import { day, digest, Records } from '../dist/records.js'
import { execute } from '../dist/commands.js'

const signal = AbortSignal.timeout(60000)
const page = { scope:{ enterprise:'E',account:'A',job:'J',source:'recommend' },
  async greeting(candidate) { return { candidate,thread:'H',last:'X',template:'招呼',units:0,contacted:false } } }

function folder(t) {
  const dist = resolve('dist')
  const root = mkdtempSync(resolve(dist,'retention-'))
  t.after(() => {
    assert.equal(dirname(root),dist)
    rmSync(root,{recursive:true,force:true,maxRetries:5})
  })
  return root
}

test('诊断和版本只读，业务默认使用用户目录，CLI 不允许指定路径', async t => {
  const local = folder(t)
  const root = resolve(local,'AidWork','zhaopin-cli','v1')
  const old = process.env.LOCALAPPDATA
  t.after(() => { process.env.LOCALAPPDATA = old })
  process.env.LOCALAPPDATA = local
  for (const args of [['version'],['doctor'],['doctor','--storage',local]]) {
    const run = spawnSync(process.execPath,['dist/cli/index.js',...args,'--json'],{
      env:{...process.env,ZHAOPIN_CDP_PORT:'1'},timeout:5000,encoding:'utf8',
    })
    assert.equal(run.status,args.length > 1 ? 2 : args[0] === 'version' ? 0 : 1)
  }
  assert.equal(existsSync(root),false)
  const preview = await execute({page},'greet',{candidate_ref:'C'},signal)
  assert.equal(preview.code,'OK')
  const key = 'preview:' + preview.data.candidate_ref
  assert.ok(await new Records(root).get(key))
  process.env.LOCALAPPDATA = resolve(local,'second-user')
  assert.equal(await new Records().get(key),undefined)
})

test('清理只移除明确超时记录，避开同资源的活动进程、未知数据和损坏文件', async t => {
  const root = folder(t)
  let now = Date.now()
  const store = new Records(root,()=>now)
  const key = 'preview:old'
  await store.put(key,{expires:now+day})
  await store.put('unknown',{expires:now+day})
  const corrupted = resolve(root,digest('page:broken')+'.dat')
  writeFileSync(corrupted,'broken')
  now += day-1
  await store.cleanup()
  assert.ok(await store.get(key))
  now++
  await store.exclusive(key,signal,async () => {
    await store.cleanup()
    assert.ok(await store.get(key))
  })
  await store.cleanup()
  assert.equal(await store.get(key),undefined)
  assert.ok(await store.get('unknown'))
  assert.equal(readFileSync(corrupted,'utf8'),'broken')
})

test('回执自首次确定起算七天，查证不续期，未决跨越普通游标和已决历史的过期时间', async t => {
  const root = folder(t)
  let now = Date.now(), last = 'M1', draft = '', state = 'pending'
  const store = new Records(root,()=>now)
  const ctx = {store,page:{...page,replyTarget:async ()=>'H',
    observe:async () => ({thread:'H',last,draft}),
    fill:async (_,text)=>{ draft = text },
    submit:async ()=>{ draft = '' },
    evidence:async (thread,after)=>({thread,after,id:'N'+after,text:'你好',fromMe:true,confirmed:state==='confirmed',rejected:state==='rejected'}),
  }}
  const send = async () => (await execute(ctx,'send-to',{chat_ref:'H',message:'你好',expected_last:last,commit:true},signal)).data.receipt_ref
  const verify = receipt_ref => execute(ctx,'verify-send',{receipt_ref},signal)
  const first = await send()
  now += 9*day
  assert.equal((await verify(first)).data.status,'inconclusive')
  state = 'confirmed'
  assert.equal((await verify(first)).data.status,'confirmed')
  now += day
  last = 'M2'
  state = 'rejected'
  const second = await send()
  last = 'M3'
  state = 'pending'
  const third = await send()
  now += 6*day-1
  assert.equal((await verify(first)).data.status,'confirmed')
  now++
  assert.equal((await verify(first)).code,'RECEIPT_NOT_FOUND')
  assert.equal((await verify(second)).data.status,'rejected')
  now += day
  await store.cleanup()
  assert.equal((await verify(second)).code,'RECEIPT_NOT_FOUND')
  assert.equal((await verify(third)).data.status,'inconclusive')
  assert.equal((await store.get('send:'+third.split('.')[0])).length,1)
})
