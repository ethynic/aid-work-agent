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
import { exchangeChannelsOf, exchangeNoticeKind } from '../src/main/boss/ChatReadExecutor.js'
import type { BossSession } from '../src/main/operations/bossContext.js'
import { classOf } from '../src/main/boss/domSnapshot.js'

const name = '离线测试'
const job = '研发'
const src = 'https://example.invalid/avatar.jpg'
interface Tooltip {
  owner: '电话' | '微信'
  channel?: string
  /** 真机电话确认浮层（2026-12-22）：文案不在 span.text 本层，嵌在子节点 span.phone-tip */
  nested?: boolean
  disabled?: boolean
  duplicate?: boolean
  disabledItem?: boolean
  offscreen?: boolean
}
function fixture(opts: { badge?: number; disabled?: boolean; reverse?: boolean; duplicate?: boolean; account?: string
  stale?: boolean; requested?: string; overlay?: boolean; otherJob?: boolean; body?: string; tip?: Tooltip
  transparent?: boolean; interactiveChild?: boolean; covered?: boolean; noPointer?: string
  /** 真机：同一交换组里常驻一个 display:none 的「求简历」确认浮层（无布局，按钮同样是 取消/确定） */
  hiddenResumeTip?: boolean } = {}) {
  const node = (cls: string, y: number, children: FixtureNode[] = [], x=700): FixtureNode =>
    ({ tag: 'DIV', cls, bounds: [x,y,90,20], children })
  const label = (cls: string, text: string, y: number, x=700) =>
    node(cls, y, [{ tag:'#text',text,bounds:[x,y,80,20] }], x)
  const image = (url: string, cls='image-square', x=260, y=300): FixtureNode =>
    ({ tag:'IMG', cls, attrs:{src:url}, bounds:[x,y,20,20] })
  const item = conversationItem({ y:290, name, selected:true, count:opts.badge })
  item.children!.push(image(src), label('source-job',job,320,312))
  const me = node('item-myself',420,[label('text-content','你好',420)])
  const them = node('item-friend',500,[label('text-content',opts.body ?? '谢谢',opts.reverse ? 395 : 500),
    node('figure',500,[image(opts.stale ? src+'2' : src)])])
  const button = (text: string, y: number) => {
    const item = node('operate-icon-item',y,[label('operate-btn'+(opts.disabled?' disabled':''),text,y)])
    const tip = opts.tip
    if (tip && text === '换'+tip.owner) {
      if (tip.disabledItem) item.attrs = { 'aria-disabled':'true' }
      const top = tip.offscreen ? -80 : y - 100
      const confirm = label('boss-btn-primary boss-btn','确定',top+30,850)
      if (tip.disabled) confirm.attrs = { disabled:'' }
      const question = '确定与对方交换'+(tip.channel ?? tip.owner)+'吗？'
      const tooltip = node('exchange-tooltip',top,[
        tip.nested ? node('text',top,[label('phone-tip',question,top,850)],850) : label('text',question,top,850),
        node('btn-box',top+30,[confirm,...(tip.duplicate ? [confirm] : []),
          label('boss-btn-outline boss-btn','取消',top+30,960)],850),
      ],850)
      tooltip.bounds = [840,top-5,220,60]
      item.children!.push(tooltip)
    }
    return item
  }
  const hiddenResumeItem = (): FixtureNode => ({ tag:'DIV', cls:'operate-icon-item', bounds:[700,600,90,20], children:[
    label('operate-btn','求简历',600),
    { tag:'DIV', cls:'exchange-tooltip', children:[
      { tag:'SPAN', cls:'text', children:[{ tag:'#text', text:'确定向牛人索取简历吗？' }] },
      { tag:'DIV', cls:'btn-box', children:[
        { tag:'SPAN', cls:'boss-btn-outline boss-btn', children:[{ tag:'#text', text:'取消' }] },
        { tag:'SPAN', cls:'boss-btn-primary boss-btn', children:[{ tag:'#text', text:'确定' }] },
      ] },
    ] },
  ] })
  const snap = buildChatSnapshot([
    node('avatar-content',20,[image(opts.account ?? 'user', 'account',1040,20)],1040),
    node('user-list',200,opts.duplicate ? [item,item] : [item],200),
    node('base-info-single-container',135,[label('name-box',name,135),label('position-name',opts.otherJob ? '其他' : job,160)]),
    node('conversation-message',350,[me,them,label('item-system','系统通知',550),
      ...(opts.requested ? [label('item-system',opts.requested,570)] : [])]),
    node('operate-exchange-left',640,[...(opts.hiddenResumeTip ? [hiddenResumeItem()] : []),button('换电话',640),button('换微信',680)]),
    ...(opts.overlay ? [node('dialog',640)] : []),
    ...(opts.covered ? [node('dialog',610,[],850)] : []),
    ...(opts.transparent ? [{tag:'DIV',cls:'screen',bounds:[0,0,1249,1277] as [number,number,number,number],
      children:opts.interactiveChild ? [node('dialog',680)] : []}] : []),
  ])
  if (opts.transparent || opts.noPointer) {
    const {layout} = snap.documents[0]!
    const none = snap.strings.push('none') - 1
    const auto = snap.strings.push('auto') - 1
    layout.paintOrders = layout.nodeIndex.map(n=>['screen','dialog'].includes(classOf(snap,0,n) ?? '') ? 100 : 1)
    layout.styles = layout.nodeIndex.map(n=>{
      const cls = classOf(snap,0,n)
      return [...Array(8).fill(-1),cls === 'screen' || (opts.noPointer && cls === opts.noPointer) ? none : auto]
    })
  }
  return snap
}

const followup = { name, job, account:membershipAccountKey(fixture())!, avatar:avatarDigest(src)!, resume_id:1 }
const ctx = { signal:new AbortController().signal, progress() {} }
function session(before=fixture(), after=before, confirmed=after) {
  const clicks: number[] = []
  const points: {x:number;y:number}[] = []
  const factory = async () => ({
    snapshot:async()=>clicks.length >= 2 ? confirmed : clicks.length ? after : before, getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async(p:{x:number;y:number})=>{clicks.push(p.y);points.push(p)}, close:async()=>{},
  } as unknown as BossSession)
  return { clicks, points, read:createBossReadChatOperation(factory), send:createBossSendToOperation(factory),
    batch:createBossFollowupBatchOperation(factory) }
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
const wechatReceipt = '请求交换微信已发送'
const phoneReceipt = '请求交换电话已发送'
/** 真机（2026-12-24）电话申请成功的系统提示，不在旧逐字白名单里 */
const realPhoneReceipt = '请求交换联系方式已发送'
const sendWechat = {to:name,followup,exchange:'wechat' as const}

/** 临时接管 process.stderr.write 收集本机日志（finally 还原，与 boss-context-perf.test.ts 同款） */
async function captureStderr(fn: () => Promise<void>): Promise<string[]> {
  const chunks: string[] = []
  const orig = process.stderr.write.bind(process.stderr)
  process.stderr.write = ((chunk: Uint8Array | string) => {
    chunks.push(typeof chunk === 'string' ? chunk : Buffer.from(chunk).toString())
    return true
  }) as unknown as typeof process.stderr.write
  try {
    await fn()
  } finally {
    process.stderr.write = orig
  }
  return chunks
}

test('the 2026-12-24 real-device phone receipt counts as requested and never reaches server data',async()=>{
  const s = session(fixture(),fixture({tip:{owner:'电话',channel:'手机',nested:true}}),fixture({requested:realPhoneReceipt}))
  const result = await s.send.execute({to:name,followup,exchange:'phone'},ctx)
  assert.equal(result.effect,'applied',result.message)
  assert.equal(result.data.status,'requested')
  assert.deepEqual(s.clicks,[650,580])
  assert.equal(JSON.stringify(result.data).includes(realPhoneReceipt),false)
  assert.equal(JSON.stringify(result.data).includes('谢谢'),false)
})

test('a future sent-receipt wording still counts as requested',async()=>{
  const s = session(fixture(),fixture({tip:{owner:'电话',channel:'手机',nested:true}}),fixture({requested:'已向对方发起联系方式交换请求'}))
  const result = await s.send.execute({to:name,followup,exchange:'phone'},ctx)
  assert.equal(result.effect,'applied',result.message)
  assert.equal(result.data.status,'requested')
  assert.deepEqual(s.clicks,[650,580])
})

test('a refused notice after confirmation reports not_sent with zero effect and no retry',async()=>{
  const s = session(fixture(),fixture({tip:{owner:'电话',channel:'手机',nested:true}}),fixture({requested:'操作频繁，请稍后再试'}))
  const result = await s.send.execute({to:name,followup,exchange:'phone'},ctx)
  assert.equal(result.effect,'none',result.message)
  assert.equal(result.data.status,'not_sent')
  assert.deepEqual(s.clicks,[650,580],'确认只点一次，不重试')
  const facts = result.data.operation_recovery as Record<string,unknown>
  assert.equal((facts.business_effect as Record<string,unknown>).status,'not_started')
})

test('an unrelated new system notice stays unknown, logged locally but absent from server data',async()=>{
  const s = session(fixture(),fixture({tip:{owner:'电话',channel:'手机',nested:true}}),fixture({requested:'您的简历已被查看'}))
  let result: Awaited<ReturnType<typeof s.send.execute>> | undefined
  const lines = await captureStderr(async()=>{ result = await s.send.execute({to:name,followup,exchange:'phone'},ctx) })
  assert.equal(result!.effect,'unknown')
  assert.deepEqual(s.clicks,[650,580],'确认只点一次')
  assert.match(lines.join(''),/您的简历已被查看/)
  assert.equal(JSON.stringify(result!.data).includes('您的简历已被查看'),false)
})

test('an existing real-device phone receipt precludes another phone request',async()=>{
  const s = session(fixture({requested:realPhoneReceipt}))
  const result = await s.send.execute({to:name,followup,exchange:'phone'},ctx)
  assert.equal(result.effect,'none',result.message)
  assert.deepEqual(s.clicks,[])
})

test('the contact-way tooltip question matches by keyword inside its own channel',async()=>{
  const s = session(fixture(),fixture({tip:{owner:'电话',channel:'联系方式'}}),fixture({requested:realPhoneReceipt}))
  const result = await s.send.execute({to:name,followup,exchange:'phone'},ctx)
  assert.equal(result.effect,'applied',result.message)
  assert.deepEqual(s.clicks,[650,580])
})

test('receipt keywords classify channels and outcomes without exact page wording',()=>{
  assert.deepEqual(exchangeChannelsOf(realPhoneReceipt),['phone'])
  assert.deepEqual(exchangeChannelsOf(wechatReceipt),['wechat'])
  assert.deepEqual(exchangeChannelsOf('已向对方发起联系方式和微信交换请求'),['phone','wechat'])
  assert.deepEqual(exchangeChannelsOf('您的简历已被查看'),[])
  assert.equal(exchangeNoticeKind(realPhoneReceipt),'sent')
  assert.equal(exchangeNoticeKind(wechatReceipt),'sent')
  assert.equal(exchangeNoticeKind('操作频繁，请稍后再试'),'refused')
  assert.equal(exchangeNoticeKind('申请提交失败'),'refused')
  assert.equal(exchangeNoticeKind('交换申请未成功'),'refused')
  assert.equal(exchangeNoticeKind('发送未成功，请稍后重试'),'refused')
  assert.equal(exchangeNoticeKind('12月18日 沟通的职位-研发'),null)
  assert.equal(exchangeNoticeKind('您好，方便发一下联系方式吗'),null)
})

test('a high paint-order pointer-transparent layer passes clicks, but its interactive child and disabled targets stop them',async()=>{
  for (const opts of [{interactiveChild:true},{noPointer:'operate-btn'},{noPointer:'operate-icon-item'},{disabled:true}]) {
    const blocked = session(fixture({transparent:true,...opts}))
    await blocked.send.execute(sendWechat,ctx)
    assert.deepEqual(blocked.clicks,[],JSON.stringify(opts))
  }
  const s = session(fixture({transparent:true}),fixture({requested:'已发送换微信申请'}))
  assert.equal((await s.send.execute(sendWechat,ctx)).effect,'applied')
  assert.deepEqual(s.clicks,[690])
})

test('a new system receipt proves direct delivery and prevents any second request for that channel',async()=>{
  for (const exchange of ['wechat','phone'] as const) {
    const sent = fixture({requested:exchange === 'wechat' ? wechatReceipt : phoneReceipt})
    const s = session(fixture(),sent)
    assert.equal((await s.send.execute({to:name,followup,exchange},ctx)).effect,'applied')
    assert.deepEqual(s.clicks,[exchange === 'wechat' ? 690 : 650])
    const existing = session(sent)
    await existing.send.execute({to:name,followup,exchange},ctx)
    assert.deepEqual(existing.clicks,[])
  }
})

test('the single request confirms only the new matching sibling tooltip above the item, then requires a receipt',async()=>{
  const s = session(fixture({transparent:true}),fixture({transparent:true,tip:{owner:'微信'}}),fixture({requested:wechatReceipt}))
  const result = await s.send.execute(sendWechat,ctx)
  assert.equal(result.effect,'applied',result.message)
  assert.deepEqual(s.points,[{x:745,y:690},{x:895,y:620}])
  assert.deepEqual(result.data.confirmed_items,[{exchange:'wechat'}])
  // 真机（2026-12-22）：电话确认浮层文案是「确定与对方交换手机吗？」且嵌在 span.phone-tip，
  // 同组常驻一个隐藏的「求简历」确认浮层；只点电话浮层的确定。
  const phone = session(fixture({hiddenResumeTip:true}),
    fixture({hiddenResumeTip:true,tip:{owner:'电话',channel:'手机',nested:true}}),
    fixture({hiddenResumeTip:true,requested:phoneReceipt}))
  assert.equal((await phone.send.execute({...sendWechat,exchange:'phone'},ctx)).effect,'applied')
  assert.deepEqual(phone.points,[{x:745,y:650},{x:895,y:580}])
})

test('batch both preserves prior reply evidence and allows the first channel of this round during phone confirmation',async()=>{
  const clicks: number[] = []
  const states = [
    fixture({reverse:true}),
    fixture({reverse:true,tip:{owner:'微信'}}),
    fixture({reverse:true,requested:wechatReceipt}),
    fixture({reverse:true,requested:wechatReceipt,tip:{owner:'电话',channel:'手机号'}}),
    fixture({reverse:true,requested:phoneReceipt}),
  ]
  const op = createBossFollowupBatchOperation(async()=>({
    snapshot:async()=>states[clicks.length],getUrl:async()=>'https://www.zhipin.com/web/chat/index',
    click:async(p:{y:number})=>{clicks.push(p.y)},close:async()=>{},
  } as unknown as BossSession))
  const target = {...followup,replied:true,expires_at:Date.now()+60000}
  const result = await op.execute({items:[target],channel:'both'},ctx)
  assert.deepEqual(clicks,[690,620,650,580])
  assert.deepEqual(result.data.items,[{resume_id:1,replied:true,wechat:'requested',phone:'requested'}])
})

test('a stale prompt cannot initiate an exchange, and neither an unrelated nor an unsafe prompt is confirmed',async()=>{
  const tip = {owner:'微信' as const}
  const stale = session(fixture({tip}))
  await stale.send.execute(sendWechat,ctx)
  assert.deepEqual(stale.clicks,[])
  await Promise.all([
    fixture({tip:{...tip,channel:'电话'}}),fixture({tip:{owner:'电话',channel:'微信'}}),
    fixture({tip:{...tip,duplicate:true}}),fixture({tip:{...tip,disabled:true}}),
    fixture({tip:{...tip,disabledItem:true}}),fixture({tip:{...tip,offscreen:true}}),
    fixture({tip,noPointer:'boss-btn-primary boss-btn'}),fixture({tip,noPointer:'btn-box'}),
    fixture({tip,covered:true}),fixture({tip,otherJob:true}),fixture({tip,stale:true}),fixture({tip,reverse:true}),
  ].map(async after=>{
    const s = session(fixture(),after)
    assert.equal((await s.send.execute(sendWechat,ctx)).effect,'unknown')
    assert.deepEqual(s.clicks,[690])
  }))
})

test('batch checks expiry, cancellation and new opposite-channel applications before committing a prompt',async()=>{
  await Promise.all(['expired','cancelled','existing'].map(async stop=>{
    const controller = new AbortController()
    const now = Date.now()
    const clicks: number[] = []
    const op = createBossFollowupBatchOperation(async()=>({
      snapshot:async()=>{
        if (!clicks.length) return fixture()
        if (stop === 'cancelled') controller.abort()
        return fixture({tip:{owner:'微信'},requested:stop === 'existing' ? phoneReceipt : undefined})
      }, getUrl:async()=>'https://www.zhipin.com/web/chat/index',
      click:async(p:{y:number})=>{clicks.push(p.y)},close:async()=>{},
    } as unknown as BossSession))
    const target = {...followup,replied:true,expires_at:now+(stop === 'expired' ? 250 : 60000)}
    const result = await op.execute({items:[target],channel:'both'},{...ctx,signal:controller.signal})
    assert.deepEqual(clicks,[690],stop)
    assert.equal(result.effect,'unknown',stop)
  }))
})

test('a lingering or dismissed prompt, a user echo and the wrong receipt never count as delivery or cause replay',async()=>{
  const prompt = fixture({tip:{owner:'微信'}})
  await Promise.all([prompt,fixture(),fixture({body:wechatReceipt}),fixture({requested:phoneReceipt})].map(async after=>{
    const s = session(fixture(),prompt,after)
    const target = {...followup,replied:true,expires_at:Date.now()+60000}
    const result = await s.batch.execute({items:[target],channel:'both'},ctx)
    assert.deepEqual(s.clicks,[690,620])
    assert.deepEqual(result.data.items,[{resume_id:1,replied:true,wechat:'unknown',phone:'not_sent',issue:'unknown'}])
  }))
})

test('a late phone prompt still gets a receipt check, while an uncertain confirmation click cannot be replayed',async()=>{
  await Promise.all([true,false].map(async lost=>{
    const clicks: number[] = []
    let reads = 0
    const op = createBossSendToOperation(async()=>({
      snapshot:async()=>{
        if (clicks.length === 2) return fixture({requested:phoneReceipt})
        if (clicks.length === 1 && ++reads === 6) return fixture({tip:{owner:'电话'}})
        return fixture()
      },
      getUrl:async()=>'https://www.zhipin.com/web/chat/index',
      click:async(p:{y:number})=>{
        clicks.push(p.y)
        if (lost && clicks.length === 2) throw new Error('native confirmation outcome unknown')
      },close:async()=>{},
    } as unknown as BossSession))
    const result = await op.execute({...sendWechat,exchange:'phone'},ctx)
    assert.deepEqual(clicks,[650,580])
    assert.equal(result.effect,lost ? 'unknown' : 'applied')
  }))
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
