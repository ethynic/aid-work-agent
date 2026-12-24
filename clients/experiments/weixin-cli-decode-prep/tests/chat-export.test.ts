import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { zstdCompressSync } from 'node:zlib'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { DatabaseSync } from 'node:sqlite'
import { createWeixinChatExportOperation, type ReadFileFn } from '../src/operations/chatExport.js'
import { CodedOperationError, type OpContext } from '../src/operations/types.js'
import type { RunPowerShellDriverFn } from '../src/platform/powershell.js'
import { createPlainDb, encryptSqlcipherDb, readPlainDb, shiftForReserved } from './fixtures/localdb.js'

const DATA_ROOT = 'R:\\root'
const CONTACT_REL = 'acct\\db_storage\\contact\\contact.db'
const MSG0_REL = 'acct\\db_storage\\message\\message_0.db'
const MSG1_REL = 'acct\\db_storage\\message\\message_1.db'
const SESSION_REL = 'acct\\db_storage\\session\\session.db'
const GROUP_USERNAME = '12345678@chatroom'

const CONTACT_SQL = `CREATE TABLE contact(id INTEGER PRIMARY KEY, username TEXT, local_type INTEGER, alias TEXT, encrypt_username TEXT, flag INTEGER, delete_flag INTEGER, verify_flag INTEGER, remark TEXT, remark_quan_pin TEXT, remark_pin_yin_initial TEXT, nick_name TEXT, pin_yin_initial TEXT, quan_pin TEXT, big_head_url TEXT, small_head_url TEXT, head_img_md5 TEXT, chat_room_notify INTEGER, is_in_chat_room INTEGER, description TEXT, extra_buffer BLOB, chat_room_type INTEGER)`
const NAME2ID_SQL = 'CREATE TABLE Name2Id(user_name TEXT PRIMARY KEY, is_session INTEGER)'

function msgTableSql(table: string): string {
  return `CREATE TABLE ${table}(local_id INTEGER PRIMARY KEY AUTOINCREMENT, server_id INTEGER, local_type INTEGER, sort_seq INTEGER, real_sender_id INTEGER, create_time INTEGER, status INTEGER, upload_status INTEGER, download_status INTEGER, server_seq INTEGER, origin_source INTEGER, source TEXT, message_content TEXT, compress_content TEXT, packed_info_data BLOB, WCDB_CT_message_content INTEGER DEFAULT NULL, WCDB_CT_source INTEGER DEFAULT NULL)`
}

interface MessageSpec {
  localType: number | bigint
  sortSeq: bigint
  createTime: number
  senderId: number
  content: string | Buffer
  ct?: number
}

function msgTable(username: string): string {
  return `Msg_${createHash('md5').update(username, 'utf8').digest('hex')}`
}

function insertMessages(db: DatabaseSync, table: string, specs: MessageSpec[]): void {
  const stmt = db.prepare(
    `INSERT INTO ${table}(local_type, sort_seq, create_time, real_sender_id, message_content, WCDB_CT_message_content) VALUES (?, ?, ?, ?, ?, ?)`,
  )
  for (const spec of specs) {
    stmt.run(spec.localType, spec.sortSeq, spec.createTime, spec.senderId, spec.content, spec.ct ?? null)
  }
}

function fixtureMessages(): MessageSpec[] {
  return [
    { localType: 1, sortSeq: 1000000000000000001n, createTime: 1760000001, senderId: 1, content: 'wxid_alice:\r\n大家下午好' },
    { localType: 3, sortSeq: 1000000000000000002n, createTime: 1760000002, senderId: 2, content: '<msg><img aeskey="k"/></msg>' },
    { localType: 34, sortSeq: 1000000000000000003n, createTime: 1760000003, senderId: 1, content: '<msg><voicemsg voicelength="2300" voicformat="amr"/></msg>' },
    { localType: 43, sortSeq: 1000000000000000004n, createTime: 1760000004, senderId: 2, content: '<msg><videomsg /></msg>' },
    { localType: 47, sortSeq: 1000000000000000005n, createTime: 1760000005, senderId: 1, content: '<msg><emoji /></msg>' },
    { localType: 48, sortSeq: 1000000000000000006n, createTime: 1760000006, senderId: 2, content: '<msg><location x="1" y="2"><label>中关村大街1号</label><poiname>大树咖啡</poiname></location></msg>' },
    { localType: 49, sortSeq: 1000000000000000007n, createTime: 1760000007, senderId: 1, content: '<appmsg appid=""><type>57</type><title>收到</title><refermsg><displayname>爱丽丝</displayname><content>大家下午好</content></refermsg></appmsg>' },
    { localType: 49, sortSeq: 1000000000000000008n, createTime: 1760000008, senderId: 2, content: '<appmsg appid=""><type>6</type><title><![CDATA[报告.pdf]]></title></appmsg>' },
    { localType: 49, sortSeq: 1000000000000000009n, createTime: 1760000009, senderId: 1, content: '<appmsg appid=""><type>4</type><title>新闻</title><appname>腾讯新闻</appname></appmsg>' },
    { localType: 49, sortSeq: 1000000000000000010n, createTime: 1760000010, senderId: 2, content: '<appmsg appid=""><type>33</type><title>名片</title></appmsg>' },
    { localType: 49, sortSeq: 1000000000000000011n, createTime: 1760000011, senderId: 1, content: '<appmsg appid=""><type>2000</type><title>转账</title></appmsg>' },
    { localType: 49, sortSeq: 1000000000000000012n, createTime: 1760000012, senderId: 2, content: '<appmsg appid=""><type>2001</type><title>红包</title></appmsg>' },
    { localType: 49, sortSeq: 1000000000000000013n, createTime: 1760000013, senderId: 1, content: '<appmsg appid=""><type>2003</type><title>通话</title></appmsg>' },
    { localType: 10000, sortSeq: 1000000000000000014n, createTime: 1760000014, senderId: 0, content: '<content>你已加入群聊</content>' },
    { localType: 9999999, sortSeq: 1000000000000000015n, createTime: 1760000015, senderId: 1, content: '<unknown/>' },
    { localType: 17179869233n, sortSeq: 1000000000000000016n, createTime: 1760000016, senderId: 2, content: '<appmsg appid=""><type>57</type><title>转发</title><refermsg><displayname>老鲍</displayname><content>多行\n引用内容   压缩</content></refermsg></appmsg>' },
    { localType: 1, sortSeq: 1000000000000000017n, createTime: 1760000017, senderId: 2, content: zstdCompressSync(Buffer.from('zstd压缩的正文')), ct: 4 },
    { localType: 1, sortSeq: 1000000000000000018n, createTime: 1760000018, senderId: 1, content: 'wxid_carol:\n不是我说的' },
    { localType: (2001n << 32n) | 49n, sortSeq: 1000000000000000019n, createTime: 1760000019, senderId: 2, content: '<appmsg appid=""><title>红包标题</title></appmsg>' },
    {
      localType: 10000,
      sortSeq: 1000000000000000020n,
      createTime: 1760000020,
      senderId: 0,
      content: `${GROUP_USERNAME}:\n<sysmsg type="sysmsgtemplate"><sysmsgtemplate><content_template type="tmpl_type_profile"><plain><![CDATA[]]></plain><template><![CDATA["$adder$"邀请"$from$"加入了群聊]]></template><link_list><link name="adder" type="link_profile"><memberlist><member><username><![CDATA[wxid_adder]]></username><nickname><![CDATA[张三]]></nickname></member></memberlist></link><link name="from" type="link_profile"><memberlist><member><username><![CDATA[wxid_a]]></username><nickname><![CDATA[李四]]></nickname></member><member><username><![CDATA[wxid_b]]></username><nickname><![CDATA[王五]]></nickname></member></memberlist><separator><![CDATA[、]]></separator></link></link_list></content_template></sysmsgtemplate></sysmsg>`,
    },
    {
      localType: 10000,
      sortSeq: 1000000000000000021n,
      createTime: 1760000021,
      senderId: 0,
      content: `${GROUP_USERNAME}:\n<sysmsg type="sysmsgtemplate"><template><![CDATA["$adder$"邀请$unknown$加入了群聊]]></template><link_list><link name="adder" type="link_profile"><memberlist><member><username><![CDATA[wxid_u1]]></username><nickname><![CDATA[赵六]]></nickname></member></memberlist></link></link_list></sysmsg>`,
    },
    {
      localType: 1,
      sortSeq: 1000000000000000022n,
      createTime: 1760000022,
      senderId: 1,
      content: `${GROUP_USERNAME}:\n这条消息带群自身前缀`,
    },
  ]
}

interface Fixture {
  files: Map<string, Buffer>
  payload: string
}

function buildFixture(dir: string, messageSpecs: MessageSpec[], overrides: {
  msg1Salt?: string
  payload?: string
} = {}): Fixture {
  const contactPath = join(dir, 'contact.db')
  const msg0Path = join(dir, 'msg0.db')
  const msg1Path = join(dir, 'msg1.db')
  const contactKey = Buffer.alloc(32, 0xaa)
  const contactSalt = Buffer.alloc(16, 0x11)
  createPlainDb(contactPath, (db) => {
    db.exec(CONTACT_SQL)
    const stmt = db.prepare('INSERT INTO contact(username, nick_name, remark) VALUES (?, ?, ?)')
    stmt.run(GROUP_USERNAME, '项目群', null)
    stmt.run('wxid_alice', '爱丽丝', null)
    stmt.run('wxid_bob', '鲍勃', '老鲍')
    stmt.run('wxid_direct', '张三', '老板')
    stmt.run('dup_a@chatroom', '重名群', null)
    stmt.run('dup_b@chatroom', '重名群', null)
    stmt.run('backup@chatroom', '项目群备用', null)
    stmt.run('abc_case@chatroom', 'ABC群', null)
  })
  const table = msgTable(GROUP_USERNAME)
  const buildMsgDb = (path: string, specs: MessageSpec[], key: Buffer, salt: Buffer): Buffer => {
    createPlainDb(path, (db) => {
      db.exec(NAME2ID_SQL)
      db.exec(msgTableSql(table))
      const stmt = db.prepare('INSERT INTO Name2Id(user_name, is_session) VALUES (?, ?)')
      stmt.run('wxid_alice', 1)
      stmt.run('wxid_bob', 1)
      insertMessages(db, table, specs)
    })
    return encryptSqlcipherDb(shiftForReserved(readPlainDb(path)), key, salt)
  }
  const msg0Key = Buffer.alloc(32, 0xbb)
  const msg0Salt = Buffer.alloc(16, 0x22)
  const msg1Key = Buffer.alloc(32, 0xcc)
  const msg1Salt = Buffer.alloc(16, 0x33)
  const enc0 = buildMsgDb(msg0Path, messageSpecs.filter((_, i) => i % 2 === 0), msg0Key, msg0Salt)
  const enc1 = buildMsgDb(msg1Path, messageSpecs.filter((_, i) => i % 2 === 1), msg1Key, msg1Salt)
  const encContact = encryptSqlcipherDb(shiftForReserved(readPlainDb(contactPath)), contactKey, contactSalt)
  const files = new Map<string, Buffer>()
  files.set(join(DATA_ROOT, CONTACT_REL), encContact)
  files.set(join(DATA_ROOT, MSG0_REL), enc0)
  files.set(join(DATA_ROOT, MSG1_REL), enc1)
  const databases = [
    { path: CONTACT_REL, salt: contactSalt.toString('hex'), key: contactKey.toString('hex') },
    { path: MSG0_REL, salt: msg0Salt.toString('hex'), key: msg0Key.toString('hex') },
    { path: MSG1_REL, salt: overrides.msg1Salt ?? msg1Salt.toString('hex'), key: msg1Key.toString('hex') },
    { path: SESSION_REL, salt: Buffer.alloc(16, 0x44).toString('hex'), key: Buffer.alloc(32, 0x44).toString('hex') },
  ]
  const payload = overrides.payload ?? JSON.stringify({ version: 1, databases })
  return { files, payload }
}

function makeDeps(fixture: Fixture): {
  runDriverFn: RunPowerShellDriverFn
  runDpapiFn: (command: string, stdinText: string) => Promise<string>
  readFile: ReadFileFn
} {
  return {
    runDriverFn: async () => ({ ready: true, encrypted_key: 'BLOB', database_count: 4, data_root: DATA_ROOT }),
    runDpapiFn: async () => fixture.payload,
    readFile: async (path) => {
      const buf = fixture.files.get(path)
      if (!buf) {
        const err = new Error(`not found: ${path}`) as NodeJS.ErrnoException
        err.code = 'ENOENT'
        throw err
      }
      return buf
    },
  }
}

function expectedTime(seconds: number): string {
  const d = new Date(seconds * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

const noProgressCtx = (): OpContext => ({ signal: new AbortController().signal, progress() {} })

test('chat-export merges both message dbs oldest-first and renders every kind', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages())
    const operation = createWeixinChatExportOperation(makeDeps(fixture))
    const result = await operation.execute({ name: '项目群', limit: 100 }, noProgressCtx())
    assert.equal(result.success, true)
    assert.equal(result.code, 'OK')
    assert.equal(result.effect, 'none')
    assert.ok(result.message.includes('项目群'))
    assert.ok(result.message.includes('22 条'))
    const chat = result.data.chat as { name: string; username: string }
    assert.deepEqual(chat, { name: '项目群', username: GROUP_USERNAME })
    const messages = result.data.messages as Array<Record<string, unknown>>
    assert.equal(result.data.count, 22)
    assert.equal(messages.length, 22)
    assert.deepEqual(messages[0], {
      timestamp: 1760000001,
      time: expectedTime(1760000001),
      sender: '爱丽丝',
      kind: 'text',
      text: '大家下午好',
    })
    assert.equal(messages[1]!.kind, 'image')
    assert.equal(messages[1]!.sender, '老鲍')
    assert.deepEqual(messages[2], {
      timestamp: 1760000003,
      time: expectedTime(1760000003),
      sender: '爱丽丝',
      kind: 'voice',
      text: '',
      duration_ms: 2300,
    })
    assert.equal(messages[3]!.kind, 'video')
    assert.equal(messages[4]!.kind, 'sticker')
    assert.deepEqual(messages[5], {
      timestamp: 1760000006,
      time: expectedTime(1760000006),
      sender: '老鲍',
      kind: 'location',
      text: '',
      title: '中关村大街1号',
    })
    assert.deepEqual(messages[6], {
      timestamp: 1760000007,
      time: expectedTime(1760000007),
      sender: '爱丽丝',
      kind: 'quote',
      text: '收到',
      title: '引用 爱丽丝：大家下午好',
    })
    assert.equal(messages[7]!.kind, 'file')
    assert.equal(messages[7]!.title, '报告.pdf')
    assert.equal(messages[8]!.kind, 'link')
    assert.equal(messages[8]!.title, '新闻（腾讯新闻）')
    assert.equal(messages[9]!.kind, 'card')
    assert.equal(messages[9]!.title, '名片')
    assert.equal(messages[10]!.kind, 'transfer')
    assert.equal(messages[10]!.title, '转账')
    assert.equal(messages[11]!.kind, 'red_packet')
    assert.equal(messages[11]!.title, '红包')
    assert.equal(messages[12]!.kind, 'call')
    assert.equal(messages[12]!.title, '通话')
    assert.deepEqual(messages[13], {
      timestamp: 1760000014,
      time: expectedTime(1760000014),
      sender: '',
      kind: 'system',
      text: '你已加入群聊',
    })
    assert.equal(messages[14]!.kind, 'other')
    assert.deepEqual(messages[15], {
      timestamp: 1760000016,
      time: expectedTime(1760000016),
      sender: '老鲍',
      kind: 'quote',
      text: '转发',
      title: '引用 老鲍：多行 引用内容 压缩',
    })
    assert.equal(messages[16]!.kind, 'text')
    assert.equal(messages[16]!.text, 'zstd压缩的正文')
    assert.equal(messages[17]!.kind, 'text')
    assert.equal(messages[17]!.text, 'wxid_carol:\n不是我说的')
    assert.deepEqual(messages[18], {
      timestamp: 1760000019,
      time: expectedTime(1760000019),
      sender: '老鲍',
      kind: 'red_packet',
      text: '',
      title: '红包标题',
    })
    const systemTemplate = messages[19] as { timestamp: number; sender: string; kind: string; text: string }
    assert.equal(systemTemplate.timestamp, 1760000020)
    assert.equal(systemTemplate.sender, '')
    assert.equal(systemTemplate.kind, 'system')
    assert.ok(!systemTemplate.text.includes(GROUP_USERNAME))
    assert.ok(!systemTemplate.text.includes('$'))
    assert.equal(systemTemplate.text, '"张三"邀请"李四、王五"加入了群聊')
    const unknownPlaceholder = messages[20] as { timestamp: number; sender: string; kind: string; text: string }
    assert.equal(unknownPlaceholder.timestamp, 1760000021)
    assert.equal(unknownPlaceholder.sender, '')
    assert.equal(unknownPlaceholder.kind, 'system')
    assert.equal(unknownPlaceholder.text, '"赵六"邀请$unknown$加入了群聊')
    assert.deepEqual(messages[21], {
      timestamp: 1760000022,
      time: expectedTime(1760000022),
      sender: '爱丽丝',
      kind: 'text',
      text: '这条消息带群自身前缀',
    })
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('chat-export limit keeps the newest messages and reports them oldest-first', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages())
    const operation = createWeixinChatExportOperation(makeDeps(fixture))
    const result = await operation.execute({ name: '项目群', limit: 3 }, noProgressCtx())
    assert.equal(result.success, true)
    const messages = result.data.messages as Array<Record<string, unknown>>
    assert.equal(result.data.count, 3)
    assert.deepEqual(messages.map((m) => m.timestamp), [1760000020, 1760000021, 1760000022])
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('chat-export falls back to contained matches only when no exact match exists', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages())
    const deps = makeDeps(fixture)
    const exact = await createWeixinChatExportOperation(deps).execute({ name: '项目群', limit: 1 }, noProgressCtx())
    assert.equal(exact.success, true)
    assert.equal((exact.data.chat as { username: string }).username, GROUP_USERNAME)
    const loose = await createWeixinChatExportOperation(deps).execute({ name: '项目', limit: 1 }, noProgressCtx())
    assert.equal(loose.success, false)
    assert.equal(loose.code, 'TARGET_AMBIGUOUS')
    const byRemark = await createWeixinChatExportOperation(deps).execute({ name: '老板', limit: 1 }, noProgressCtx())
    assert.equal(byRemark.success, true)
    assert.equal((byRemark.data.chat as { username: string }).username, 'wxid_direct')
    assert.equal(byRemark.data.count, 0)
    const caseInsensitive = await createWeixinChatExportOperation(deps).execute({ name: 'abc', limit: 1 }, noProgressCtx())
    assert.equal(caseInsensitive.success, true)
    assert.equal((caseInsensitive.data.chat as { username: string }).username, 'abc_case@chatroom')
    const exactCase = await createWeixinChatExportOperation(deps).execute({ name: 'ABC群', limit: 1 }, noProgressCtx())
    assert.equal(exactCase.success, true)
    assert.equal((exactCase.data.chat as { username: string }).username, 'abc_case@chatroom')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('chat-export reports missing and ambiguous chat names with stable codes', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages())
    const operation = createWeixinChatExportOperation(makeDeps(fixture))
    const missing = await operation.execute({ name: '不存在的群', limit: 5 }, noProgressCtx())
    assert.equal(missing.success, false)
    assert.equal(missing.code, 'TARGET_NOT_FOUND')
    assert.equal(missing.effect, 'none')
    const ambiguous = await operation.execute({ name: '重名群', limit: 5 }, noProgressCtx())
    assert.equal(ambiguous.success, false)
    assert.equal(ambiguous.code, 'TARGET_AMBIGUOUS')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('chat-export passes decode-prep failures through unchanged', async () => {
  for (const [code, message, retryable] of [
    ['CONTENT_UNAVAILABLE', '不能解码', false],
    ['BUSY', '解码准备进行中', true],
  ] as const) {
    const operation = createWeixinChatExportOperation({
      runDriverFn: async () => {
        throw new CodedOperationError(code, message)
      },
    })
    const result = await operation.execute({ name: 'x', limit: 5 }, noProgressCtx())
    assert.equal(result.success, false)
    assert.equal(result.code, code)
    assert.equal(result.message, message)
    assert.equal(result.retryable, retryable)
  }
})

test('chat-export maps salt mismatch to INTERNAL_ERROR without leaking key material', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages(), { msg1Salt: 'a'.repeat(32) })
    const result = await createWeixinChatExportOperation(makeDeps(fixture)).execute({ name: '项目群', limit: 5 }, noProgressCtx())
    assert.equal(result.success, false)
    assert.equal(result.code, 'INTERNAL_ERROR')
    assert.ok(result.message.includes('salt'))
    assert.ok(!result.message.includes('bbbb'))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('chat-export maps unparsable DPAPI output to INTERNAL_ERROR', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages())
    const deps = makeDeps(fixture)
    const badJson = await createWeixinChatExportOperation({ ...deps, runDpapiFn: async () => 'not-json' })
      .execute({ name: '项目群', limit: 5 }, noProgressCtx())
    assert.equal(badJson.success, false)
    assert.equal(badJson.code, 'INTERNAL_ERROR')
    assert.equal(badJson.message, '解码结果不可解析')
    const badShape = await createWeixinChatExportOperation({ ...deps, runDpapiFn: async () => JSON.stringify({ databases: 'x' }) })
      .execute({ name: '项目群', limit: 5 }, noProgressCtx())
    assert.equal(badShape.code, 'INTERNAL_ERROR')
    const dpapiFailure = await createWeixinChatExportOperation({
      ...deps,
      runDpapiFn: async () => {
        throw new Error('powershell exploded with secrets')
      },
    }).execute({ name: '项目群', limit: 5 }, noProgressCtx())
    assert.equal(dpapiFailure.success, false)
    assert.equal(dpapiFailure.code, 'INTERNAL_ERROR')
    assert.equal(dpapiFailure.message, 'DPAPI 解密失败')
    assert.ok(!dpapiFailure.message.includes('secrets'))
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('chat-export validates arguments', async () => {
  const operation = createWeixinChatExportOperation({
    runDriverFn: async () => {
      throw new Error('must not run')
    },
  })
  const emptyName = await operation.execute({ name: '', limit: 5 }, noProgressCtx())
  assert.equal(emptyName.success, false)
  assert.equal(emptyName.code, 'INVALID_ARGUMENT')
  const badLimit = await operation.execute({ name: 'x', limit: 0 }, noProgressCtx())
  assert.equal(badLimit.success, false)
  assert.equal(badLimit.code, 'INVALID_ARGUMENT')
})

test('chat-export reports progress through the execute stage', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'weixin-chat-export-'))
  try {
    const fixture = buildFixture(dir, fixtureMessages())
    const progress: Array<{ stage: string; message: string }> = []
    const operation = createWeixinChatExportOperation(makeDeps(fixture))
    await operation.execute({ name: '项目群', limit: 1 }, {
      signal: new AbortController().signal,
      progress: (p) => progress.push({ stage: p.stage, message: p.message }),
    })
    assert.deepEqual(progress.slice(0, 2), [
      { stage: 'execute', message: '解码准备' },
      { stage: 'execute', message: '读取本地库' },
    ])
    assert.equal(progress.length, 3)
    assert.equal(progress[2]!.stage, 'done')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
