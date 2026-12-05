// Phase-3 probe: REAL SENDS through the real Runtime Host code (the same classes the shipped host runs) against
// an in-memory loopback cloud. Unlike runtime-entry-probe.mjs the isolated plugin copy keeps the production send
// driver, so weixin_message_send really submits. Run it only for targets and counts the user authorized, and pass
// that authorization in --authorization: it is printed with the results and the script refuses to run without it.
//
//   node runtime-send-batch.mjs --runtime-dist <agent-tool-runtime/dist> --entry <isolated>/dist/src/cli/index.js
//        --drivers <weixin-cli/drivers/ps1> --home <new work dir> --target <name> --kind friend|group|other
//        --prefix P3-SELF --count 20 --authorization "<who authorized what, when>"
//        [--start 1] [--pause-ms 800] [--min-idle-ms 1500] [--ref-max-age-ms 100000] [--dry-run]
//
// --start is the first marker number (default 1): a batch that was stopped is continued from the next number, so
// no marker text is ever sent twice. Before the first send the bottom page of the conversation is read, and the
// batch refuses to start when one of its own markers is already there.
//
// Per message: weixin_chat_search (target_ref is refreshed before it can expire) -> weixin_message_send with the
// text <prefix>-<nn> -> the bottom page is read through the local CLI entry of the read tool and must show that
// text exactly once with sender "me". The batch stops at the first message that is not sent and confirmed; nothing
// is ever retried.
//
// What is substituted, and why (same as runtime-entry-probe.mjs):
// - Cloud: FakeCloud behind a loopback front; the vision calls are answered by fixed stand-in answers, so no
//   screenshot leaves the machine and no external API is called. Pairing, heartbeat, claim and result reporting
//   are the real Host code.
// - Per-user directories point into --home: the user's real binding, evidence and runtime config are untouched.
// Logs print the sent marker texts (probe literals), the driver's result codes and counts only; no other message
// text from the conversation is printed.
import http from 'node:http'
import { execFileSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const args = process.argv.slice(2)
const opt = (name, fallback = null) => {
  const i = args.indexOf('--' + name)
  return i >= 0 && i + 1 < args.length ? args[i + 1] : fallback
}
const runtimeDist = opt('runtime-dist')
const entry = opt('entry')
const drivers = opt('drivers')
const home = opt('home')
const target = opt('target')
const kind = opt('kind')
const prefix = opt('prefix')
const count = Number(opt('count'))
const start = Number(opt('start', '1'))
const authorization = opt('authorization')
const pauseMs = Number(opt('pause-ms', '800'))
const minIdleMs = Number(opt('min-idle-ms', '1500'))
const refMaxAgeMs = Number(opt('ref-max-age-ms', '100000'))
const dryRun = args.includes('--dry-run')
for (const [name, value] of Object.entries({ runtimeDist, entry, drivers, home, target, kind, prefix, authorization })) {
  if (!value) console.error(`required: --${name}`)
}
if (!['friend', 'group', 'other'].includes(kind)) { console.error('--kind must be friend, group or other'); process.exit(2) }
if (!/^P3-[A-Z]+$/.test(prefix ?? '')) { console.error('--prefix must look like P3-SELF'); process.exit(2) }
if (!Number.isInteger(count) || count < 1 || count > 50) { console.error('--count must be 1..50'); process.exit(2) }
if (!Number.isInteger(start) || start < 1 || start + count - 1 > 999) { console.error('--start must be 1..999 and leave room for --count'); process.exit(2) }
if (!runtimeDist || !entry || !drivers || !home || !target || !authorization) process.exit(2)
if (existsSync(home)) { console.error('--home must be a new directory'); process.exit(2) }

const out = (line) => console.log(line)
const started = Date.now()
const stamp = () => `t+${Date.now() - started}`
const load = (rel) => import(pathToFileURL(join(runtimeDist, ...rel)).href)
const runPowerShell = (file, psArgs) => execFileSync('powershell.exe',
  ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', file, ...psArgs], { encoding: 'utf8', windowsHide: true }).trim()
const sha256 = (buf) => createHash('sha256').update(buf).digest('hex')
const pluginRoot = dirname(dirname(dirname(dirname(entry))))   // <plugin>/dist/src/cli/index.js

// The entry must be an ISOLATED COPY built with make-sealed-plugin.ps1 -Commit: its send driver is the unmodified
// production driver, it is the file the build manifest recorded, and that file is the one under --drivers.
const sendDriverFile = join(pluginRoot, 'drivers', 'ps1', 'message-send.ps1')
const sendDriverBytes = existsSync(sendDriverFile) ? readFileSync(sendDriverFile) : Buffer.alloc(0)
let recorded = null
try { recorded = JSON.parse(readFileSync(join(dirname(pluginRoot), basename(pluginRoot) + '.manifest.json'), 'utf8')) } catch {}
const worktreeDriverSha = sha256(readFileSync(join(drivers, 'message-send.ps1')))
if (recorded?.commit_capable !== true || recorded?.send_sha256 !== sha256(sendDriverBytes) || recorded.send_sha256 !== worktreeDriverSha) {
  console.error('refuse: --entry must be an isolated copy built with make-sealed-plugin.ps1 -Commit from the drivers under --drivers')
  process.exit(2)
}
out(`${stamp()} authorization: ${authorization}`)
out(`${stamp()} isolated copy: commit_capable=true, send driver sha256=${recorded.send_sha256.slice(0, 12)} (= worktree driver)`)

for (const name of ['AID_WEIXIN_ZHIPU_API_KEY', 'AID_WEIXIN_KIMI_API_KEY', 'AID_WEIXIN_VISION_PROVIDER', 'AID_WEIXIN_PROXY_ERROR']) {
  delete process.env[name]
}
mkdirSync(home, { recursive: true })
process.env.AIDWORK_RUNTIME_HOME = home
process.env.APPDATA = join(home, 'appdata')
process.env.LOCALAPPDATA = join(home, 'localappdata')
mkdirSync(process.env.APPDATA, { recursive: true })
mkdirSync(process.env.LOCALAPPDATA, { recursive: true })

const { LegacyExecution } = await load(['src', 'runtimeHost.js'])
const { saveConfig } = await load(['src', 'config.js'])
const { deriveProviderManifest, manifestDigestOf } = await load(['src', 'providers.js'])
const { FakeCloud } = await load(['tests', 'helpers', 'fakeCloud.js'])
const { protectText } = await import(pathToFileURL(join(pluginRoot, 'dist', 'src', 'security', 'dpapi.js')).href)

const cloud = new FakeCloud()
const cloudBaseUrl = await cloud.start()

function pngSize(body) {
  const marker = 'base64,'
  const at = body.indexOf(marker)
  if (at < 0) return null
  const head = Buffer.from(body.slice(at + marker.length, at + marker.length + 44), 'base64')
  if (head.length < 24 || head[1] !== 0x50 || head[2] !== 0x4e || head[3] !== 0x47) return null
  return { width: head.readUInt32BE(16), height: head.readUInt32BE(20) }
}
let visionCalls = 0
const proxy = http.createServer((req, res) => {
  const chunks = []
  req.on('data', (c) => chunks.push(c))
  req.on('end', () => {
    const body = Buffer.concat(chunks)
    const path = (req.url ?? '').split('?')[0]
    const reply = (status, payload) => {
      const data = Buffer.from(JSON.stringify(payload))
      res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': data.length })
      res.end(data)
    }
    if (req.method === 'POST' && path === '/api/client/v1/llm/chat') {
      const text0 = body.toString('utf8')
      let step = 'other'
      if (text0.includes('UI layout inspector')) step = 'layout'
      else if (text0.includes('result-list extractor')) step = 'list'
      else if (text0.includes('Locate an editable control')) step = 'composer'
      const size = pngSize(text0)
      let answer = '{}'
      if (step === 'layout') answer = JSON.stringify({ two_column: true })
      if (step === 'list') answer = JSON.stringify({ items: [{ label: target, section: 'probe', kind }] })
      if (step === 'composer') {
        const x = size ? Math.floor(size.width / 2) : 20
        const y = size ? Math.floor(size.height / 2) : 20
        answer = JSON.stringify({ x, y })
      }
      visionCalls++
      reply(200, { content: answer })
      return
    }
    const headers = { ...req.headers }
    delete headers.host
    try {
      const forwarded = http.request(cloudBaseUrl + req.url, { method: req.method, headers }, (up) => {
        res.writeHead(up.statusCode ?? 502, up.headers)
        up.pipe(res)
      })
      forwarded.on('error', (err) => reply(502, { error: String(err.message) }))
      forwarded.end(body)
    } catch (err) { reply(502, { error: String(err.message) }) }
  })
})
await new Promise((resolve) => proxy.listen(0, '127.0.0.1', resolve))
const proxyBaseUrl = `http://127.0.0.1:${proxy.address().port}`

const bindingDir = join(process.env.APPDATA, 'aid-weixin')
mkdirSync(bindingDir, { recursive: true })
writeFileSync(join(bindingDir, 'binding.json'), JSON.stringify({
  server_url: proxyBaseUrl, token_blob: await protectText('p3-loopback-stub'), tenant_name: 'p3-probe', activated_at: new Date().toISOString(),
}), { mode: 0o600 })

function findValue(node, key) {
  if (node === null || typeof node !== 'object') return undefined
  if (Object.prototype.hasOwnProperty.call(node, key)) return node[key]
  for (const value of Object.values(node)) {
    const found = findValue(value, key)
    if (found !== undefined) return found
  }
  return undefined
}

async function runTool(name, toolArgs, timeoutMs) {
  const id = cloud.enqueueInvocation(name, toolArgs, { provider: 'weixin' })
  await cloud.waitFor(() => cloud.callsFor(id).some((c) => c.type === 'operation_result' || c.type === 'result'), timeoutMs, name)
  const calls = cloud.callsFor(id)
  const result = calls.find((c) => c.type === 'operation_result' || c.type === 'result')
  return { id, result: result?.payload ?? null, state: cloud.getInvocation(id)?.state }
}

// The user works on this machine: no message is sent while they are typing. Each wait allows a few minutes of
// activity before the batch gives up, so an accidental mouse move does not waste a long batch.
function idleMs() {
  try { return Number(runPowerShell(join(import.meta.dirname, 'user-idle.ps1'), [])) } catch { return NaN }
}
async function waitQuiet(context) {
  const deadline = Date.now() + 5 * 60_000
  for (;;) {
    const idle = idleMs()
    if (idle >= minIdleMs) return idle
    if (Date.now() > deadline) throw new Error(`${context}: keyboard or mouse input kept coming for 5 minutes (USER_ACTIVE)`)
    if (!waitQuiet.warned?.[context] || Date.now() - waitQuiet.warned[context] > 30_000) {
      out(`${stamp()} waiting: ${context}, the machine has had input within the last ${minIdleMs} ms`)
      waitQuiet.warned = { ...(waitQuiet.warned ?? {}), [context]: Date.now() }
    }
    await new Promise((resolve) => setTimeout(resolve, 2000))
  }
}

const foregroundScript = join(import.meta.dirname, 'restore-foreground.ps1')
const fgBefore = Number(runPowerShell(foregroundScript, []))
const driverTempPrefix = 'weixin-driver-'
const tempBefore = new Set(readdirSync(tmpdir()).filter((name) => name.startsWith(driverTempPrefix)))
function removeDriverTempArtifacts() {
  for (const name of readdirSync(tmpdir()).filter((n) => n.startsWith(driverTempPrefix) && !tempBefore.has(n))) {
    try { rmSync(join(tmpdir(), name), { recursive: true, force: true }) } catch {}
  }
}

const searchType = kind === 'friend' ? 'friend' : 'any'
// A batch marker as its own whitespace-delimited token (the reader may append layout text to a row).
const markerRe = /(?:^|\s)P3-[A-Z]+-(\d{1,3})(?=\s|$)/
const records = []
const summary = { target, kind, prefix, start, count, authorization, sent: 0, confirmed: 0, stoppedBecause: null, visionCalls: 0 }
const adapter = new LegacyExecution(process.execPath, home, undefined, true)
let targetRef = null
let targetRefAt = 0
async function ensureTargetRef(reason) {
  if (targetRef && Date.now() - targetRefAt < refMaxAgeMs) return
  const idle = await waitQuiet(`search before ${reason}`)
  out(`${stamp()} search (${reason}) idle=${idle}ms`)
  const t0 = Date.now()
  const search = await runTool('weixin_chat_search', { query: target, type: searchType, limit: 5 }, 90_000)
  const items = findValue(search.result, 'items')
  const list = Array.isArray(items) ? items : []
  const exact = list.find((it) => it && typeof it === 'object' && it.label === target && typeof it.target_ref === 'string')
  const ref = exact?.target_ref ?? (typeof findValue(search.result, 'target_ref') === 'string' ? findValue(search.result, 'target_ref') : null)
  out(`${stamp()} search state=${search.state} items=${list.length} exact_item=${Boolean(exact)} kinds=${list.map((it) => it?.kind).join(',')} success=${search.result?.success} code=${search.result?.code ?? ''} ${search.result?.message ?? ''} ms=${Date.now() - t0}`)
  if (!ref) throw new Error(`search failed before ${reason}: success=${search.result?.success} code=${search.result?.code} ${search.result?.message ?? ''}`)
  targetRef = ref
  targetRefAt = Date.now()
}

// Bottom page of the open conversation through the product's own read tool at its LOCAL CLI entry. The Runtime's
// scheduling declaration is a whitelist (contract 2.20): weixin_history_read is local-only by design, so the Runtime
// refuses it (TOOL_NOT_ALLOWED, seen 2026-12-04). Only rows that carry a batch marker are looked at; nothing else
// from the page is printed.
function historyReadCli() {
  let stdout = ''
  try {
    stdout = execFileSync(process.execPath,
      [join(pluginRoot, 'dist', 'src', 'cli', 'index.js'), 'read', '--domain', 'chat-history', '--target-name', target, '--max-pages', '1', '--json'],
      { encoding: 'utf8', windowsHide: true, timeout: 90_000, maxBuffer: 32 * 1024 * 1024 })
  } catch (err) { stdout = String(err?.stdout ?? '') }
  const last = stdout.trim().split(/\r?\n/).at(-1) ?? ''
  try { return JSON.parse(last) } catch { return null }
}
async function readMarkers() {
  const t0 = Date.now()
  const read = historyReadCli()
  if (read?.success !== true) throw new Error(`history read failed: success=${read?.success} code=${read?.code} ${read?.message ?? 'no JSON on stdout'}`)
  const messages = findValue(read, 'messages')   // the CLI puts the operation data in the top-level "data" field
  const found = new Map()   // marker number -> number of occurrences with sender "me"
  let me = 0
  for (const m of Array.isArray(messages) ? messages : []) {
    const text = typeof m?.text === 'string' ? m.text.trim() : ''
    const match = markerRe.exec(text)
    if (!match) continue
    if (m?.sender === 'me') {
      me++
      found.set(Number(match[1]), (found.get(Number(match[1])) ?? 0) + 1)
    }
  }
  return { found, me, ms: Date.now() - t0, total: Array.isArray(messages) ? messages.length : 0 }
}
// weixin_chat_search only lists results, it does not open the conversation, and the read tool reads the conversation
// that is open now. So the target is opened first, by navigation only (open-target.ps1: the production
// native-search function the send driver uses; nothing typed, nothing sent).
function openTarget() {
  let text
  try {
    text = runPowerShell(join(import.meta.dirname, 'open-target.ps1'),
      ['-DriverDir', drivers, '-Lib', join(import.meta.dirname, 'p1-lib.ps1'), '-TargetName', target, '-TargetType', kind, '-MinIdleMs', String(minIdleMs)])
  } catch (err) { text = `${String(err?.stdout ?? '')} ${String(err?.stderr ?? '').split(/\r?\n/)[0]}` }
  const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
  return lines.find((l) => /^(OPENED|ERROR|BUSY|SKIPPED)/.test(l)) ?? lines[0] ?? 'no output'
}
// Before the first send: the page must be readable here, and none of this batch's markers may be in the
// conversation yet. The read shows the bottom page only, so --start itself is still chosen from the earlier batch
// records. A stopped batch is continued with --start; a marker is never sent a second time.
const readPageBefore = async () => {
  let opened
  for (;;) {
    await waitQuiet('open before the batch')
    opened = openTarget()
    out(`${stamp()} open before the batch (navigation only): ${opened}`)
    if (!/^SKIPPED/.test(opened)) break   // input arrived between the two idle checks: wait for quiet and try again
  }
  if (!/^OPENED title_ok=True/.test(opened)) throw new Error(`target could not be opened for the read before the batch: ${opened}`)
  await waitQuiet('read before the batch')
  const pre = await readMarkers()
  const numbers = [...pre.found.keys()].sort((a, b) => a - b)
  out(`${stamp()} page before the batch: markers from me=${numbers.join(',') || 'none'} read_ms=${pre.ms}`)
  const clash = numbers.filter((n) => n >= start && n < start + count)
  if (clash.length) throw new Error(`marker ${clash.join(',')} ${clash.length === 1 ? 'is' : 'are'} already in the conversation; continue with a higher --start`)
  return pre
}

try {
  await waitQuiet('start')
  await adapter.initialize()
  await adapter.executionMarker(randomUUID())
  saveConfig({ server: proxyBaseUrl, device_id: 'p3-probe', providers: { weixin: { entry } } })
  const manifest = JSON.parse(readFileSync(join(pluginRoot, 'runtime-manifest.json'), 'utf8'))
  Object.assign(adapter, { pluginStore: {
    async verifyEnabledPlugins() {},
    async verifyForExecution() {},
    resetExecutionChecks() {},
    resolveEntries: () => ({ weixin: entry }),
    declaredPlugins: () => [{ plugin_id: manifest.provider_id, provider_key: 'weixin', manifest,
      declaration: manifest.tool_declaration, envelope: { manifest_digest: manifestDigestOf(deriveProviderManifest(manifest)) } }],
  } })
  cloud.issueCode('P3PROBE')
  await adapter.pair({ server: proxyBaseUrl, device_name: 'p3-send-probe', pairing_code: 'P3PROBE' })
  await adapter.start(() => {}, () => {})
  await cloud.waitFor(() => Boolean(cloud.lastHeartbeatBody(cloud.lastPairToken)), 15_000, 'first heartbeat')
  out(`${stamp()} paired and heartbeating; target=${target} kind=${kind} texts=${prefix}-${String(start).padStart(2, '0')}..${String(start + count - 1).padStart(2, '0')}`)
  if (dryRun) {
    out(`${stamp()} dry run: wiring verified, nothing sent`)
  } else if (args.includes('--rehearse')) {
    // The search step and the page read only, through the entries the batch uses: proves the target resolves and
    // the page is readable before a real batch is started.
    await ensureTargetRef('rehearsal')
    await readPageBefore()
    out(`${stamp()} rehearsal done: target_ref obtained and page read, nothing sent`)
  } else {
    await readPageBefore()
    for (let n = 0; n < count; n++) {
      const i = start + n
      const text = `${prefix}-${String(i).padStart(2, '0')}`
      await ensureTargetRef(`message ${i}`)
      await waitQuiet(`message ${i}`)
      const t0 = Date.now()
      const send = await runTool('weixin_message_send', { target_ref: targetRef, text }, 150_000)
      const ms = Date.now() - t0
      const r = send.result ?? {}
      const record = { i, text, ms, state: send.state, success: r.success, code: r.code ?? '', effect: r.effect ?? '', message: r.message ?? '', verified: null }
      summary.sent++
      // The read brings WeChat to the front too, so it also waits for a quiet machine. Whatever happens after the
      // send, the sent marker stays in the records.
      let read = null
      try { await waitQuiet(`read message ${i}`) } catch (err) { record.readError = String(err.message) }
      if (!record.readError) {
        try { read = await readMarkers() } catch (err) {
          try { await new Promise((resolve) => setTimeout(resolve, 1500)); read = await readMarkers() } catch (err2) { record.readError = String(err2.message) }
        }
      }
      if (read) {
        const mine = read.found.get(i) ?? 0
        const dup = [...read.found.entries()].filter(([, c]) => c > 1).map(([n]) => n)
        record.verified = mine === 1 && dup.length === 0
        record.pageMarkers = read.found.size
        record.readMs = read.ms
        if (!record.verified) record.verifyDetail = `marker ${i} with sender me: ${mine} time(s); duplicates on page: ${dup.join(',') || 'none'}`
      }
      records.push(record)
      out(`${stamp()} ${String(n + 1).padStart(2, '0')}/${count} ${text} send_ms=${ms} success=${record.success} code=${record.code} effect=${record.effect} verified=${record.verified}${record.verifyDetail ? ` (${record.verifyDetail})` : ''}${record.readError ? ` read_error=${record.readError}` : ''}${record.code ? ` msg=${record.message}` : ''}`)
      if (record.success !== true || record.code === 'EXECUTION_UNKNOWN' || record.verified !== true) {
        summary.stoppedBecause = `message ${i}: success=${record.success} code=${record.code} effect=${record.effect} verified=${record.verified}`
        break
      }
      summary.confirmed++
      if (n < count - 1) await new Promise((resolve) => setTimeout(resolve, pauseMs))
    }
    // Markers from me on the final bottom page.
    try {
      await waitQuiet('final read')
      const last = await readMarkers()
      const numbers = [...last.found.keys()].sort((a, b) => a - b)
      summary.finalPageMarkers = numbers.length
      summary.finalPageMin = numbers[0] ?? 0
      summary.finalPageMax = numbers.at(-1) ?? 0
      summary.finalPageContainsLast = numbers.includes(start + count - 1)
    } catch (err) { summary.finalReadError = String(err.message) }
  }
} catch (err) {
  summary.stoppedBecause ??= String(err?.message ?? err)
  out(`${stamp()} stopped: ${summary.stoppedBecause}`)
} finally {
  try { await adapter.stop() } catch (err) { out(`adapter.stop error: ${String(err?.message ?? err)}`) }
  try { adapter.onDisposed() } catch {}
  try { await cloud.stop() } catch (err) { out(`cloud.stop error: ${String(err?.message ?? err)}`) }
  proxy.close()
  removeDriverTempArtifacts()
  if (fgBefore > 0) out(`${stamp()} ${runPowerShell(foregroundScript, ['-Hwnd', String(fgBefore), '-OnlyIfForegroundProcess', 'Weixin'])}`)
  const times = records.filter((r) => r.verified).map((r) => r.ms).sort((a, b) => a - b)
  summary.sendMs = times.length ? { min: times[0], median: times[Math.floor(times.length / 2)], max: times.at(-1) } : null
  summary.codes = records.reduce((acc, r) => `${acc}${acc ? ',' : ''}${r.code || (r.success ? 'OK' : 'NONE')}`, '')
  summary.visionCalls = visionCalls
  writeFileSync(join(home, 'send-batch.json'), JSON.stringify({ summary, records }, null, 2))
  out(`${stamp()} SUMMARY ${JSON.stringify(summary)}`)
  process.exitCode = (dryRun || summary.stoppedBecause === null && summary.sent === 0 && records.length === 0 && args.includes('--rehearse'))
    ? 0 : (summary.stoppedBecause || summary.confirmed !== count ? 1 : 0)
}
