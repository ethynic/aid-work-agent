import { createHash } from 'node:crypto'
import { readFile as fsReadFile, stat as fsStat } from 'node:fs/promises'
import * as zlib from 'node:zlib'
import { join } from 'node:path'
import { runWeixinOperation } from './context.js'
import { CodedOperationError, type OperationResult, type OpContext, type WeixinOperation } from './types.js'
import { fetchDecodePrepData, runLinuxDecode, type RunLinuxDecodeFn } from './decodePrep.js'
import { runPowerShellDriver, type RunPowerShellDriverFn } from '../platform/powershell.js'
import { runDpapiCommand, unprotectText, type DpapiRunnerFn } from '../security/dpapi.js'
import { createSqlcipherPageSource, SqliteReader, type SqlValue, type TableSchema } from '../platform/localdb.js'
import type { LinuxDbKey } from '../platform/linuxmem.js'

const maybeZstd = zlib as unknown as { zstdDecompressSync?: (buf: Buffer) => Buffer }

const CONTACT_DB_RE = /[\\/]db_storage[\\/]contact[\\/]contact\.db$/i
const MESSAGE_DB_RE = /[\\/]db_storage[\\/]message[\\/]message_\d+\.db$/i

export interface ChatExportArgs {
  name: string
  limit: number
  data_root?: string
}

export type ReadFileFn = (path: string) => Promise<Buffer>

export interface ChatExportDeps {
  runDriverFn?: RunPowerShellDriverFn
  runDpapiFn?: DpapiRunnerFn
  readFile?: ReadFileFn
  runLinuxFn?: RunLinuxDecodeFn
  platform?: () => NodeJS.Platform
}

type KeyEntry = LinuxDbKey

interface ChatMessage {
  timestamp: number
  time: string
  sender: string
  kind: string
  text: string
  duration_ms?: number
  title?: string
}

interface RenderedMessage {
  kind: string
  text: string
  duration_ms?: number
  title?: string
}

interface ChatTarget {
  username: string
  displayName: string
}

interface CollectedMessage {
  sortSeq: bigint
  createTime: number
  localType: bigint
  content: SqlValue | undefined
  userName: string
}

async function readStableFile(path: string): Promise<Buffer> {
  for (let attempt = 0; attempt < 3; attempt++) {
    const before = await fsStat(path)
    const data = await fsReadFile(path)
    const after = await fsStat(path)
    if (data.length === before.size && before.size === after.size && before.mtimeMs === after.mtimeMs) return data
  }
  throw new CodedOperationError('INTERNAL_ERROR', '库文件读取期间持续变化')
}

async function readOptionalFile(readFile: ReadFileFn, path: string): Promise<Buffer | null> {
  try {
    return await readFile(path)
  } catch (err) {
    if ((err as NodeJS.ErrnoException | null)?.code === 'ENOENT') return null
    throw err
  }
}

function decodeKeyPayload(plaintext: string): KeyEntry[] {
  let payload: unknown
  try {
    payload = JSON.parse(plaintext)
  } catch {
    throw new CodedOperationError('INTERNAL_ERROR', '解码结果不可解析')
  }
  const databases = (payload as { databases?: unknown } | null)?.databases
  if (!Array.isArray(databases)) throw new CodedOperationError('INTERNAL_ERROR', '解码结果不可解析')
  const entries: KeyEntry[] = []
  for (const item of databases) {
    const row = item as { path?: unknown; salt?: unknown; key?: unknown } | null
    if (
      typeof row?.path !== 'string'
      || typeof row?.salt !== 'string'
      || typeof row?.key !== 'string'
      || !/^[0-9a-fA-F]{32}$/.test(row.salt)
      || !/^[0-9a-fA-F]{64}$/.test(row.key)
    ) {
      throw new CodedOperationError('INTERNAL_ERROR', '解码结果不可解析')
    }
    entries.push({ path: row.path, saltHex: row.salt.toLowerCase(), key: Buffer.from(row.key, 'hex') })
  }
  return entries
}

async function openDatabase(readFile: ReadFileFn, dataRoot: string, entry: KeyEntry): Promise<SqliteReader> {
  const dbPath = join(dataRoot, entry.path)
  const db = await readFile(dbPath)
  const wal = await readOptionalFile(readFile, `${dbPath}-wal`)
  return new SqliteReader(createSqlcipherPageSource(db, wal, entry.key, entry.saltHex))
}

function asString(v: SqlValue | undefined): string {
  return typeof v === 'string' ? v : ''
}

function asNumber(v: SqlValue | undefined): number | null {
  if (typeof v === 'number') return v
  if (typeof v === 'bigint') {
    const n = Number(v)
    return Number.isSafeInteger(n) ? n : null
  }
  return null
}

function asBigInt(v: SqlValue | undefined): bigint | null {
  if (typeof v === 'bigint') return v
  if (typeof v === 'number' && Number.isInteger(v)) return BigInt(v)
  return null
}

function decodeEntities(s: string): string {
  return s
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&#(\d+);/g, (_m, n: string) => String.fromCodePoint(Number(n)))
    .replace(/&amp;/g, '&')
}

function stripCdata(s: string): string {
  const m = /^<!\[CDATA\[([\s\S]*)\]\]>/.exec(s.trim())
  return m ? m[1]! : s
}

function tagText(body: string, re: RegExp): string {
  const m = re.exec(body)
  return m ? decodeEntities(stripCdata(m[1]!)).trim() : ''
}

function squash(s: string): string {
  return s.replace(/\s+/g, ' ').trim()
}

function decodeContent(value: SqlValue | undefined): string {
  if (typeof value === 'string') return value
  if (value instanceof Uint8Array) {
    const decompress = maybeZstd.zstdDecompressSync
    if (!decompress) throw new CodedOperationError('INTERNAL_ERROR', '当前 Node 不支持 zstd 解压')
    return decompress(Buffer.from(value)).toString('utf8')
  }
  return ''
}

function renderAppMessage(subType: number, body: string): RenderedMessage {
  const typeMatch = /<type>\s*(\d+)\s*<\/type>/.exec(body)
  const inner = typeMatch ? Number(typeMatch[1]) : subType
  const title = tagText(body, /<title>([\s\S]*?)<\/title>/)
  const source = tagText(body, /<appname>([\s\S]*?)<\/appname>/) || tagText(body, /<sourcedisplayname>([\s\S]*?)<\/sourcedisplayname>/)
  const titleWithSource = title ? (source ? `${title}（${source}）` : title) : undefined
  if (inner === 57) {
    const referContent = tagText(body, /<refermsg>[\s\S]*?<content>([\s\S]*?)<\/content>/)
    const referWho = tagText(body, /<refermsg>[\s\S]*?<displayname>([\s\S]*?)<\/displayname>/)
    const quoteTitle = referContent || referWho ? `引用 ${referWho}：${squash(referContent).slice(0, 80)}` : undefined
    return { kind: 'quote', text: title, title: quoteTitle }
  }
  if (inner === 6) return { kind: 'file', text: '', title: title || undefined }
  if (inner === 4 || inner === 5) return { kind: 'link', text: '', title: titleWithSource }
  if (inner === 33 || inner === 36 || inner === 51 || inner === 19) return { kind: 'card', text: '', title: titleWithSource }
  if (inner === 2000) return { kind: 'transfer', text: '', title: title || undefined }
  if (inner === 2001) return { kind: 'red_packet', text: '', title: title || undefined }
  if (inner === 2003) return { kind: 'call', text: '', title: title || undefined }
  return { kind: 'other', text: '' }
}

function renderSystemTemplate(body: string): string {
  const template = tagText(body, /<template>([\s\S]*?)<\/template>/)
  if (!template) return ''
  return template.replace(/\$([A-Za-z0-9_]+)\$/g, (placeholder: string, name: string) => {
    const linkMatch = new RegExp(`<link\\s+[^>]*\\bname="${name}"[^>]*>([\\s\\S]*?)</link>`).exec(body)
    if (!linkMatch) return placeholder
    const link = linkMatch[1]!
    const nicknames = Array.from(link.matchAll(/<nickname>([\s\S]*?)<\/nickname>/g), (m) => decodeEntities(stripCdata(m[1]!)).trim())
    if (nicknames.length > 0) {
      const separator = tagText(link, /<separator>([\s\S]*?)<\/separator>/) || '、'
      return nicknames.join(separator)
    }
    return tagText(link, /<title>([\s\S]*?)<\/title>/)
  })
}

function renderMessage(baseType: number, subType: number, body: string): RenderedMessage {
  switch (baseType) {
    case 1:
      return { kind: 'text', text: body }
    case 3:
      return { kind: 'image', text: '' }
    case 34: {
      const ms = Number(tagText(body, /voicelength="(\d+)"/))
      return { kind: 'voice', text: '', duration_ms: Number.isFinite(ms) && ms > 0 ? ms : undefined }
    }
    case 43:
      return { kind: 'video', text: '' }
    case 47:
      return { kind: 'sticker', text: '' }
    case 48: {
      const place = tagText(body, /<label>([\s\S]*?)<\/label>/) || tagText(body, /<poiname>([\s\S]*?)<\/poiname>/)
      return { kind: 'location', text: '', title: place || undefined }
    }
    case 49:
      return renderAppMessage(subType, body)
    case 10000:
    case 10002: {
      const direct = tagText(body, /<content>([\s\S]*?)<\/content>/)
      const text = direct || renderSystemTemplate(body) || squash(decodeEntities(body.replace(/<[^>]+>/g, ' ')))
      return { kind: 'system', text }
    }
    default:
      return { kind: 'other', text: '' }
  }
}

function formatLocalTime(seconds: number): string {
  const d = new Date(seconds * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

function resolveChat(reader: SqliteReader, name: string): ChatTarget {
  const table: TableSchema | undefined = reader.findTable('contact')
  const usernameIdx = table?.columns.indexOf('username') ?? -1
  const nickIdx = table?.columns.indexOf('nick_name') ?? -1
  const remarkIdx = table?.columns.indexOf('remark') ?? -1
  if (!table || usernameIdx < 0) throw new CodedOperationError('TARGET_NOT_FOUND', `找不到会话「${name}」`)
  const exact: ChatTarget[] = []
  const loose: ChatTarget[] = []
  const needle = name.toLowerCase()
  for (const row of reader.rows(table)) {
    const username = asString(row.values[usernameIdx])
    if (!username) continue
    const nick = nickIdx >= 0 ? asString(row.values[nickIdx]) : ''
    const remark = remarkIdx >= 0 ? asString(row.values[remarkIdx]) : ''
    const target: ChatTarget = { username, displayName: remark || nick || username }
    if (nick === name || remark === name) exact.push(target)
    else if (nick.toLowerCase().includes(needle) || remark.toLowerCase().includes(needle)) loose.push(target)
  }
  const hits = exact.length > 0 ? exact : loose
  if (hits.length === 0) throw new CodedOperationError('TARGET_NOT_FOUND', `找不到会话「${name}」`)
  if (hits.length > 1) throw new CodedOperationError('TARGET_AMBIGUOUS', `会话名「${name}」对应 ${hits.length} 个联系人`)
  return hits[0]!
}

function buildContactDisplayMap(reader: SqliteReader | null): Map<string, string> {
  const map = new Map<string, string>()
  if (!reader) return map
  const table = reader.findTable('contact')
  if (!table) return map
  const usernameIdx = table.columns.indexOf('username')
  const nickIdx = table.columns.indexOf('nick_name')
  const remarkIdx = table.columns.indexOf('remark')
  if (usernameIdx < 0) return map
  for (const row of reader.rows(table)) {
    const username = asString(row.values[usernameIdx])
    if (!username) continue
    const nick = nickIdx >= 0 ? asString(row.values[nickIdx]) : ''
    const remark = remarkIdx >= 0 ? asString(row.values[remarkIdx]) : ''
    map.set(username, remark || nick || username)
  }
  return map
}

function stripGroupPrefix(body: string, userName: string, chatUserName: string): string {
  for (const owner of [userName, chatUserName]) {
    if (!owner) continue
    for (const sep of ['\r\n', '\n'] as const) {
      const prefix = `${owner}:${sep}`
      if (body.startsWith(prefix)) return body.slice(prefix.length)
    }
  }
  return body
}

function validateChatExportArgs(args: ChatExportArgs): string | null {
  if (typeof args.name !== 'string' || args.name.length === 0) return '会话名不能为空'
  if (!Number.isInteger(args.limit) || args.limit < 1) return 'limit 必须为正整数'
  return null
}

export function createWeixinChatExportOperation(deps: ChatExportDeps = {}): WeixinOperation<ChatExportArgs> {
  const runDriverFn = deps.runDriverFn ?? runPowerShellDriver
  const runDpapiFn = deps.runDpapiFn ?? runDpapiCommand
  const readFile = deps.readFile ?? readStableFile
  const runLinuxFn = deps.runLinuxFn ?? runLinuxDecode
  const platform = deps.platform ?? (() => process.platform)
  return {
    name: 'weixin_chat_export',
    execute(args: ChatExportArgs, ctx: OpContext): Promise<OperationResult> {
      return runWeixinOperation(
        'readonly',
        ctx,
        () => validateChatExportArgs(args),
        async () => {
          ctx.progress({ stage: 'execute', message: '解码准备' })
          let entries: KeyEntry[]
          let dataRoot: string
          if (platform() === 'linux') {
            const payload = await runLinuxFn(args.data_root as string, ctx.signal)
            entries = payload.entries
            dataRoot = payload.dataRoot
          } else {
            const prep = await fetchDecodePrepData(runDriverFn, ctx.signal)
            let plaintext: string
            try {
              plaintext = await unprotectText(prep.encrypted_key, runDpapiFn)
            } catch {
              throw new CodedOperationError('INTERNAL_ERROR', 'DPAPI 解密失败')
            }
            entries = decodeKeyPayload(plaintext)
            dataRoot = prep.data_root
          }
          const contactEntry = entries.find((e) => CONTACT_DB_RE.test(e.path)) ?? null
          const messageEntries = entries.filter((e) => MESSAGE_DB_RE.test(e.path))
          ctx.progress({ stage: 'execute', message: '读取本地库' })
          const contactReader = contactEntry ? await openDatabase(readFile, dataRoot, contactEntry) : null
          if (!contactReader) throw new CodedOperationError('TARGET_NOT_FOUND', `找不到会话「${args.name}」`)
          const target = resolveChat(contactReader, args.name)
          const displayByUserName = buildContactDisplayMap(contactReader)
          const msgTableName = `Msg_${createHash('md5').update(target.username, 'utf8').digest('hex')}`
          const collected: CollectedMessage[] = []
          for (const entry of messageEntries) {
            const reader = await openDatabase(readFile, dataRoot, entry)
            const table = reader.findTable(msgTableName)
            if (!table) continue
            const localTypeIdx = table.columns.indexOf('local_type')
            const sortSeqIdx = table.columns.indexOf('sort_seq')
            const createTimeIdx = table.columns.indexOf('create_time')
            const senderIdIdx = table.columns.indexOf('real_sender_id')
            const contentIdx = table.columns.indexOf('message_content')
            const name2id = reader.findTable('Name2Id') ?? null
            const userNameIdx = name2id?.columns.indexOf('user_name') ?? -1
            for (const row of reader.rows(table)) {
              const createTime = asNumber(createTimeIdx >= 0 ? row.values[createTimeIdx] : undefined)
              if (createTime === null) continue
              const senderId = asNumber(senderIdIdx >= 0 ? row.values[senderIdIdx] : undefined)
              let userName = ''
              if (name2id && userNameIdx >= 0 && senderId !== null) {
                userName = asString(reader.findRow(name2id, senderId)?.values[userNameIdx])
              }
              collected.push({
                sortSeq: asBigInt(sortSeqIdx >= 0 ? row.values[sortSeqIdx] : undefined) ?? 0n,
                createTime,
                localType: asBigInt(localTypeIdx >= 0 ? row.values[localTypeIdx] : undefined) ?? 0n,
                content: contentIdx >= 0 ? row.values[contentIdx] : undefined,
                userName,
              })
            }
          }
          collected.sort((a, b) => (a.sortSeq < b.sortSeq ? -1 : a.sortSeq > b.sortSeq ? 1 : 0))
          const picked = collected.slice(Math.max(0, collected.length - args.limit))
          const messages: ChatMessage[] = picked.map((item) => {
            const baseType = Number(item.localType & 0xffffffffn)
            const subType = Number(item.localType >> 32n)
            const rendered = renderMessage(baseType, subType, stripGroupPrefix(decodeContent(item.content), item.userName, target.username))
            const message: ChatMessage = {
              timestamp: item.createTime,
              time: formatLocalTime(item.createTime),
              sender: rendered.kind === 'system' ? '' : displayByUserName.get(item.userName) ?? item.userName,
              kind: rendered.kind,
              text: rendered.text,
            }
            if (rendered.duration_ms !== undefined) message.duration_ms = rendered.duration_ms
            if (rendered.title !== undefined) message.title = rendered.title
            return message
          })
          return {
            message: `已导出「${target.displayName}」最近 ${messages.length} 条聊天记录`,
            data: { chat: { name: target.displayName, username: target.username }, count: messages.length, messages },
          }
        },
      )
    },
  }
}
