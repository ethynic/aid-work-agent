import { appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { runCli } from '../dist/cli/main.js'
import { Records } from '../dist/records.js'
import { fillEditor } from '../dist/input.js'

const [, , root, ...args] = process.argv
const env = process.env
env.ZHAOPIN_CDP_PORT = '1'
const store = new Records(root, () => Date.now() + (env.TOMORROW ? 86400000 : 0))
const log = key => appendFileSync(join(root, 'calls'), key + '\n')
const scope = { enterprise: env.ENTERPRISE || 'E', account: env.ACCOUNT || 'R', job: env.JOB || 'J', source: env.SOURCE || 'inbox' }
let draft = env.DRAFT || ''
let selected = env.FILTERED ? ['本科'] : []
const page = {
  scope, marksRead: !!env.MARKS,
  async jobs() {
    const rows = [{ job_ref:'J', name:'软件开发' }, { job_ref:'J2', name:'软件开发' }, { job_ref:'J3', name:'产品' }]
    if (env.REORDER) rows.reverse()
    if (env.REMOVE) rows.shift()
    return { rows, exhausted:true }
  },
  selection(job) {
    return {
      port:1,
      observe: async () => ({ account:scope.account, selected:scope.job, target:job, point:{ x:30, y:30, cssW:500, cssH:500 } }),
      click: async (_, signal, verify) => {
        await verify()
        signal.throwIfAborted()
        scope.job = job
      },
    }
  },
  async inbox() {
    return { exhausted:true, rows:[
      { inbox_ref:'I', kind:'greeting', unread:true },
      { inbox_ref:'I2', kind:'greeting', unread:null },
      { inbox_ref:'I3', kind:'application', unread:true },
    ] }
  },
  async fields() { return [{label:'学历',options:['本科','硕士'],selected,multiple:false,enabled:true}] },
  async setFilters(filters) { if (!env.IGNORE) selected = filters[0]?.options ?? [] },
  async candidates(keywords) { return { rows:keywords === '研发' || !keywords ? [{candidate_ref:'A'}] : [], exhausted:true } },
  async read(ref, signal) {
    if (env.CRASH === ref) process.exit(72)
    log(ref)
    if (env.SLOW) await delay(2000, undefined, {signal})
    return { ...scope, ref, state:ref === 'B' ? 'closed' : 'ready', summary:'private-summary' }
  },
  async chats() {
    return { exhausted:true, rows:[
      {chat_ref:'H',job_ref:'J',unread:true}, {chat_ref:'H2',job_ref:null,unread:true},
    ] }
  },
  async history(chat_ref) {
    return { chat_ref: env.MISMATCH ? 'other' : chat_ref, latest:'M', marksRead:false,
      messages:['M1','M2','M'].map(message_ref => ({ message_ref })) }
  },
  async replyTarget({chat_ref, inbox_ref}) { return chat_ref || (inbox_ref === 'I' ? 'H' : null) },
  async observe(thread) { return {thread,last:env.STALE ? 'newer' : 'M',draft} },
  async fill(thread, text, signal) {
    await fillEditor(thread,text,async () => ({key:thread,focused:true,value:draft}),async () => {
      log('fill:' + thread)
      draft = text
    },signal)
  },
  async greeting(candidate) {
    return { candidate, thread:candidate, last:'X', template:env.TEMPLATE || 'default', units:1, contacted:false }
  },
  async submit({thread}, signal) {
    signal.throwIfAborted()
    log('send:' + thread)
    if (env.CRASH === 'submit') process.exit(73)
    if (env.SLOW) await delay(2000, undefined, {signal})
  },
  async evidence(thread, after) {
    if (env.EVIDENCE === 'absent') return null
    return { thread, after, fromMe:true, confirmed:env.EVIDENCE !== 'rejected', rejected:env.EVIDENCE === 'rejected', id:'NEW', text:after === 'X' ? 'default' : 'private-message' }
  },
}

await runCli(args, { page, store })
