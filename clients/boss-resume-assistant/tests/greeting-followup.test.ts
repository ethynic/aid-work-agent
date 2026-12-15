import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildChatSnapshot, conversationItem, type FixtureNode } from './chatReadFixture.js'
import { loadedSnapshot } from './loadedCandidateFixture.js'
import { createBossFollowupBatchOperation } from '../src/main/operations/bossFollowupBatch.js'
import { createBossGreetOperation } from '../src/main/operations/bossGreet.js'
import { avatarDigest, loadedCandidates } from '../src/main/boss/LoadedCandidateNavigation.js'
import { membershipAccountKey } from '../src/main/boss/MembershipInspector.js'
import { createBossSendToOperation } from '../src/main/operations/bossSendTo.js'
import { createBossReadChatOperation } from '../src/main/operations/bossReadChat.js'
import type { BossSession } from '../src/main/operations/bossContext.js'

const name = '离线测试'
const job = '研发'
const src = 'https://example.invalid/avatar.jpg'
function fixture(opts: { badge?: number; disabled?: boolean; reverse?: boolean; duplicate?: boolean; account?: string
  stale?: boolean; requested?: string; overlay?: boolean; otherJob?: boolean } = {}) {
  const node = (cls: string, y: number, children: FixtureNode[] = [], x=700): FixtureNode =>
    ({ tag: 'DIV', cls, bounds: [x,y,90,20], children })
  const label = (cls: string, text: string, y: number, x=700) =>
    node(cls, y, [{ tag:'#text',text,bounds:[x,y,80,20] }], x)
  const image = (url: string, cls='image-square', x=260, y=300): FixtureNode =>
    ({ tag:'IMG', cls, attrs:{src:url}, bounds:[x,y,20,20] })
  const item = conversationItem({ y:290, name, selected:true, count:opts.badge })
  item.children!.push(image(src), label('source-job',job,320,312))
  const me = node('item-myself',420,[label('text-content','你好',420)])
  const them = node('item-friend',500,[label('text-content','谢谢',opts.reverse ? 395 : 500),
    node('figure',500,[image(opts.stale ? src+'2' : src)])])
  const button = (text: string, y: number) => node('operate-icon-item',y,[
    label('operate-btn'+(opts.disabled?' disabled':''),text,y)])
  const snap = buildChatSnapshot([
    node('avatar-content',20,[image(opts.account ?? 'user', 'account',1040,20)],1040),
    node('user-list',200,opts.duplicate ? [item,item] : [item],200),
    node('base-info-single-container',135,[label('name-box',name,135),label('position-name',opts.otherJob ? '其他' : job,160)]),
    node('conversation-message',350,[me,them,label('item-system','系统通知',550),
      ...(opts.requested ? [label('item-system',opts.requested,570)] : [])]),
    node('operate-exchange-left',640,[button('换电话',640),button('换微信',680)]),
    ...(opts.overlay ? [node('dialog',640)] : []),
  ])
  return snap
}

const followup = { name, job, account:membershipAccountKey(fixture())!, avatar:avatarDigest(src)!, resume_id:1 }
const ctx = { signal:new AbortController().signal, progress() {} }
function session(before=fixture(), after=before) {
  const clicks: number[] = []
  const factory = async () => ({
    snapshot:async()=>clicks.length ? after : before, getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async(p:{y:number})=>{clicks.push(p.y)}, close:async()=>{},
  } as unknown as BossSession)
  return { clicks, read:createBossReadChatOperation(factory), send:createBossSendToOperation(factory) }
}
test('confirmed card carries the same scoped target as the read without raw platform ids or URLs',async()=>{
  let sent = false
  const snapshot = () => loadedSnapshot([{ name, y:250, avatar:src, geekId:'fixture-id', sent, advantage:'经验' }])
  const card = loadedCandidates(snapshot())[0]!
  const op = createBossGreetOperation(async()=>({
    snapshot:async()=>snapshot(),getUrl:async()=>'https://www.zhipin.com/web/chat/recommend',
    click:async()=>{sent=true},close:async()=>{},
  } as unknown as BossSession), {sleep:async()=>{}})
  const result = await op.execute({names:[name]}, ctx)
  assert.equal(result.effect,'applied',result.message)
  assert.equal(card.greetingTarget?.avatar, avatarDigest(src))
  assert.equal(card.greetingTarget?.job,'PHP 开发工程师')
  assert.deepEqual(result.data.confirmed_items,[{ name, greeted:true, boss_target:card.greetingTarget }])
  assert.doesNotMatch(JSON.stringify(result.data), /fixture-id|example.invalid/)
})

test('read follows message direction, ignores system notices and never clicks exchange',async()=>{
  for (const reverse of [true,false]) {
    const s=session(fixture({reverse}))
    const result=await s.read.execute({followup},ctx)
    assert.equal(result.data.replied,!reverse,result.message)
    assert.deepEqual(s.clicks,[])
    assert.equal(JSON.stringify(result.data).includes('谢谢'),false)
  }
})
test('account, name ambiguity, job, stale message, order, disabled and occlusion all stop before input',async()=>{
  for (const opts of [{account:'other'}, {duplicate:true}, {otherJob:true}, {stale:true}, {reverse:true}, {disabled:true}, {overlay:true}]) {
    const s=session(fixture(opts))
    const result=await s.send.execute({to:name,followup,exchange:'phone'},ctx)
    assert.equal(result.effect,'none',JSON.stringify(opts))
    assert.deepEqual(s.clicks,[])
  }
})
test('each channel requires a new same-conversation system confirmation; wrong post-target stays unknown',async()=>{
  for (const exchange of ['phone','wechat'] as const) {
    const confirmed = session(fixture(),fixture({requested:exchange==='phone'?'已发送换电话申请':'已发送换微信申请'}))
    const result=await confirmed.send.execute({to:name,followup,exchange},ctx)
    assert.equal(result.effect,'applied',result.message)
    assert.equal(result.data.status,'requested')
    assert.deepEqual(confirmed.clicks,[exchange==='phone'?650:690])
  }
  const lost=session(fixture(),fixture({stale:true}))
  assert.equal((await lost.send.execute({to:name,followup,exchange:'wechat'},ctx)).effect,'unknown')
  assert.deepEqual(lost.clicks,[690])
})
test('batch preserves a verified badge after selection, skips unconfirmed and expired rows, only requests WeChat',async()=>{
  let reads = 0
  const clicks: number[] = []
  const factory = async()=>({
    snapshot:async()=>fixture({reverse:true, badge:reads++===0 ? 1 : undefined,
      requested:clicks.length ? '已发送换微信申请' : undefined}),
    getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async(p:{y:number})=>{clicks.push(p.y)},close:async()=>{},
  } as unknown as BossSession)
  const target = { ...followup, expires_at:Date.now()+60000, replied:false }
  const op=createBossFollowupBatchOperation(factory)
  const result=await op.execute({items:[target,{...target,resume_id:2,account:'f'.repeat(64)},
    {...target,resume_id:3,job:'过期',expires_at:1}],channel:'wechat'},ctx)
  assert.equal(result.effect,'partial')
  assert.deepEqual(clicks,[690])
  assert.deepEqual(result.data.items,[
    {resume_id:1,replied:true,wechat:'requested'},
    {resume_id:2,replied:false,wechat:'not_sent',issue:'unverified'},
    {resume_id:3,replied:false,wechat:'not_sent',issue:'expired'},
  ])
  assert.match(result.message,/未核验 2/)
  assert.equal((await op.execute({items:[target,target],channel:'wechat'},ctx)).code,'INVALID_ARGUMENT')
})

test('either existing application blocks all automatic exchange, including the opposite channel',async()=>{
  const clicks: number[] = []
  const factory = async()=>({
    snapshot:async()=>fixture({requested:'已发送换电话申请'}),
    getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async(p:{y:number})=>{clicks.push(p.y)},close:async()=>{},
  } as unknown as BossSession)
  const target = { ...followup, expires_at:Date.now()+60000, replied:false }
  const result = await createBossFollowupBatchOperation(factory).execute({items:[target],channel:'wechat'},ctx)
  assert.deepEqual(clicks,[])
  assert.deepEqual(result.data.items,[{resume_id:1,replied:true,wechat:'not_sent',existing:'phone'}])
})

test('both channels allow the first confirmed request in this round only',async()=>{
  const clicks: number[] = []
  const factory = async()=>({
    snapshot:async()=>fixture({requested:clicks.length===2?'已发送换电话申请':clicks.length?'已发送换微信申请':undefined}),
    getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async(p:{y:number})=>{clicks.push(p.y)},close:async()=>{},
  } as unknown as BossSession)
  const target = { ...followup, expires_at:Date.now()+60000, replied:false }
  const result = await createBossFollowupBatchOperation(factory).execute({items:[target],channel:'both'},ctx)
  assert.deepEqual(clicks,[690,650])
  assert.deepEqual(result.data.items,[{resume_id:1,replied:true,wechat:'requested',phone:'requested'}])
})

test('single chat preserves the original badge, disabled follow-up can later rely on prior proof',async()=>{
  let first = true
  let clicked = false
  const factory = async()=>({
    snapshot:async()=>{
      const badge = first ? 1 : undefined
      first=false
      return fixture({reverse:true,badge,requested:clicked?'已发送换微信申请':undefined})
    },
    getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async()=>{clicked=true},close:async()=>{},
  } as unknown as BossSession)
  const read=await createBossReadChatOperation(factory).execute({followup},ctx)
  assert.equal(read.data.replied,true)
  assert.equal(clicked,false)
  const result=await createBossSendToOperation(factory).execute({to:name,followup,reply_verified:true,exchange:'wechat'},ctx)
  assert.equal(result.effect,'applied')
})

test('message cannot be mixed into an exchange',async()=>{
  const s=session()
  assert.equal((await s.send.execute({to:name,followup,exchange:'phone',message:'x'},ctx)).code,'INVALID_ARGUMENT')
  assert.deepEqual(s.clicks,[])
})
