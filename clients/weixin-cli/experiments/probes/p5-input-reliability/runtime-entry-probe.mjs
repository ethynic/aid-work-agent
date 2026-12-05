// Phase-1 probe: invoke the Weixin tools through the real Runtime Host code (the same classes the shipped
// host runs) against an in-memory loopback cloud. The Weixin provider is an ISOLATED COPY of the installed
// plugin whose send driver had its commit step removed (make-sealed-plugin.ps1), so nothing can be sent.
//
//   node runtime-entry-probe.mjs --runtime-dist <agent-tool-runtime/dist> --entry <isolated>/dist/src/cli/index.js
//        --drivers <weixin-cli/drivers/ps1> --home <new work dir> --target <name> --text P1-FILL-<run>-<hhmmss>
//        [--type group|any] [--kind friend|group|other] [--cleanup-target group|helper|private]
//
// 1) weixin_chat_search  (production chat-search.ps1; vision answered by the loopback stand-in)
// 2) weixin_message_send (isolated copy: production flow up to the exact-text check, then a hard stop)
// 3) clear-probe-draft.ps1 removes the draft step 2 left (prefix check + Backspace) and the window that was
//    in front before the run is brought back.
//
// What is substituted, and why:
// - Cloud: FakeCloud behind a loopback front that answers the vision calls (screenshots never leave the
//   machine). Pairing, heartbeat, claim and result reporting are the real Host code.
// - Plugin store: only payload verification (the sealed copy differs from the signed payload in one file).
//   Dispatch metadata is the installed plugin's real manifest.
// - Proxy binding: a stand-in binding for the loopback server in the isolated %APPDATA%, written with the
//   plugin's own DPAPI helper (the Runtime forwards AID_WEIXIN_SERVER_URL but never an activation code).
// - Per-user directories: %APPDATA%, %LOCALAPPDATA% and the runtime home point into --home, so the user's
//   real binding, target_ref key, evidence and runtime config are neither read nor changed.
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
const text = opt('text')
const type = opt('type', 'any')
// What the stand-in answers as the result's kind. It decides the type carried in target_ref, and the send driver
// checks it against the section the native search finds the target in: the product prompt asks for "other" for a
// function icon such as the file transfer assistant, so that target needs --kind other.
const kind = opt('kind', type === 'group' ? 'group' : 'friend')
if (!['friend', 'group', 'other'].includes(kind)) { console.error('--kind must be friend, group or other'); process.exit(2) }
const cleanupTarget = opt('cleanup-target', 'group')
if (!runtimeDist || !entry || !drivers || !home || !target || !text) {
  console.error('required: --runtime-dist --entry --drivers --home --target --text')
  process.exit(2)
}
// The draft cleaner deletes only a prefix of this text.
if (!/^P1-FILL-\d+-\d+$/.test(text)) {
  console.error('--text must look like P1-FILL-<run>-<hhmmss>')
  process.exit(2)
}
// The stand-in binding is tied to this run's loopback port: a used home would carry a stale one.
if (existsSync(home)) {
  console.error('--home must be a new directory')
  process.exit(2)
}
const out = (line) => console.log(line)
const started = Date.now()
const stamp = () => `t+${Date.now() - started}`
const load = (rel) => import(pathToFileURL(join(runtimeDist, ...rel)).href)
const runPowerShell = (file, psArgs) => execFileSync('powershell.exe',
  ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', file, ...psArgs], { encoding: 'utf8', windowsHide: true }).trim()
const pluginRoot = dirname(dirname(dirname(dirname(entry))))   // <plugin>/dist/src/cli/index.js

// Structural guarantee that nothing can be sent: the entry must point at a SEALED isolated copy. Its send
// driver must carry the hard stop and none of the commit code, and must be the file the build manifest
// recorded. The installed plugin fails here.
const sendDriverFile = join(pluginRoot, 'drivers', 'ps1', 'message-send.ps1')
const sendDriverBytes = existsSync(sendDriverFile) ? readFileSync(sendDriverFile) : Buffer.alloc(0)
const sendDriverText = sendDriverBytes.toString('utf8')
let recordedSha = null
let commitCapable = null
try {
  const recorded = JSON.parse(readFileSync(join(dirname(pluginRoot), basename(pluginRoot) + '.manifest.json'), 'utf8'))
  recordedSha = recorded.send_sha256
  commitCapable = recorded.commit_capable
} catch {}
const sealedOk = commitCapable === false && sendDriverText.includes('aid-weixin-p1-hardstop.txt') && recordedSha !== null &&
  recordedSha === createHash('sha256').update(sendDriverBytes).digest('hex') &&
  !/Send-WeixinPostMessageKey|EXECUTION_UNKNOWN|0x0D/i.test(sendDriverText) && !/-Vk\s+(0x0?D|13)\b/i.test(sendDriverText)
if (!sealedOk) {
  console.error('refuse: --entry must be the sealed isolated copy built by make-sealed-plugin.ps1 (its send driver cannot commit)')
  process.exit(2)
}

// The provider process inherits these directories and this environment: drop every direct-call vision
// credential and provider override, so the driver's non-proxy vision calls can only fail, never reach an
// external API.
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
// The isolated copy's own helper: the same DPAPI (CurrentUser) protection the plugin applies to its binding.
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

// Loopback front: vision is answered here; everything else goes to the in-memory cloud.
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
      out(`${stamp()} loopback: vision step=${step} body=${body.length} png=${size ? `${size.width}x${size.height}` : 'none'}`)
      reply(200, { content: answer })
      return
    }
    const headers = { ...req.headers }
    delete headers.host   // set for the in-memory cloud's port instead of this front's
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
out(`${stamp()} loopback cloud ${cloudBaseUrl} via ${proxyBaseUrl}`)

// The production state is "already activated": the Runtime forwards AID_WEIXIN_SERVER_URL only, so the
// provider must find a binding for exactly that URL. The stand-in token is not a real credential.
const bindingDir = join(process.env.APPDATA, 'aid-weixin')
mkdirSync(bindingDir, { recursive: true })
writeFileSync(join(bindingDir, 'binding.json'), JSON.stringify({
  server_url: proxyBaseUrl, token_blob: await protectText('p1-loopback-stub'), tenant_name: 'p1-probe', activated_at: new Date().toISOString(),
}), { mode: 0o600 })
out(`${stamp()} stand-in binding written to the isolated appdata`)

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
  out(`${stamp()} enqueued ${name} invocation=${id}`)
  await cloud.waitFor(() => cloud.callsFor(id).some((c) => c.type === 'operation_result' || c.type === 'result'), timeoutMs, name)
  const calls = cloud.callsFor(id)
  const result = calls.find((c) => c.type === 'operation_result' || c.type === 'result')
  for (const call of calls) {
    const summary = JSON.stringify(call.payload)
    out(`${stamp()}   ${call.type}: ${summary.length > 600 ? summary.slice(0, 600) + '...' : summary}`)
  }
  return { id, result: result?.payload ?? null, state: cloud.getInvocation(id)?.state }
}

// Evidence of what a run adds: the window in front, the sealed stop's marker, and the driver's own temp
// artifacts (screenshots and request bodies under %TEMP%\weixin-driver-*). Only what this run added is
// removed afterwards.
const foregroundScript = join(import.meta.dirname, 'restore-foreground.ps1')
const fgBefore = Number(runPowerShell(foregroundScript, []))
out(`${stamp()} foreground before the run: hwnd=${fgBefore}`)
const driverTempPrefix = 'weixin-driver-'
const tempBefore = new Set(readdirSync(tmpdir()).filter((name) => name.startsWith(driverTempPrefix)))
function removeDriverTempArtifacts() {
  for (const name of readdirSync(tmpdir()).filter((n) => n.startsWith(driverTempPrefix) && !tempBefore.has(n))) {
    try {
      rmSync(join(tmpdir(), name), { recursive: true, force: true })
      out(`${stamp()} removed driver temp artifact ${name}`)
    } catch (err) {
      out(`${stamp()} driver temp artifact ${name} not removed: ${String(err.code ?? err.message)}`)
    }
  }
}
const hardStopMarkerPath = join(tmpdir(), 'aid-weixin-p1-hardstop.txt')
rmSync(hardStopMarkerPath, { force: true })   // a marker from an earlier run must not count for this one
function readHardStopMarker() {
  try {
    const marker = readFileSync(hardStopMarkerPath, 'utf8').trim()
    rmSync(hardStopMarkerPath, { force: true })
    return marker
  } catch {
    return null
  }
}

let sendAttempted = false
// The user works on this machine: like the PowerShell probes, do not bring WeChat to the front while they are
// typing. --min-idle-ms is how long the machine must have been quiet (default 1500 ms).
const minIdleMs = Number(opt('min-idle-ms', '1500'))
let idleMs = null
try { idleMs = runPowerShell(join(import.meta.dirname, 'user-idle.ps1'), ['-MinIdleMs', String(minIdleMs)]) } catch {}
if (idleMs === null) {
  out(`${stamp()} refused: keyboard or mouse input within the last ${minIdleMs} ms (somebody may be operating); WeChat not touched`)
  process.exit(3)
}
out(`${stamp()} input idle for ${idleMs} ms`)
const adapter = new LegacyExecution(process.execPath, home, undefined, true)
try {
  await adapter.initialize()
  // Production (management start) writes the execution marker before any tool runs; the supervised provider
  // launch requires it.
  await adapter.executionMarker(randomUUID())
  saveConfig({ server: proxyBaseUrl, device_id: 'p1-probe', providers: { weixin: { entry } } })
  const manifest = JSON.parse(readFileSync(join(pluginRoot, 'runtime-manifest.json'), 'utf8'))
  Object.assign(adapter, { pluginStore: {
    async verifyEnabledPlugins() {},
    async verifyForExecution() {},
    resetExecutionChecks() {},
    resolveEntries: () => ({ weixin: entry }),
    declaredPlugins: () => [{ plugin_id: manifest.provider_id, provider_key: 'weixin', manifest,
      declaration: manifest.tool_declaration, envelope: { manifest_digest: manifestDigestOf(deriveProviderManifest(manifest)) } }],
  } })
  cloud.issueCode('P1PROBE')
  await adapter.pair({ server: proxyBaseUrl, device_name: 'p1-input-probe', pairing_code: 'P1PROBE' })
  await adapter.start(() => {}, () => {})
  const token = cloud.lastPairToken
  await cloud.waitFor(() => Boolean(cloud.lastHeartbeatBody(token)), 15_000, 'first heartbeat')
  out(`${stamp()} paired and heartbeating`)
  // --dry-run stops here: wiring verified, no tool is invoked and WeChat is not touched.
  if (args.includes('--dry-run')) {
    out(`${stamp()} dry run: heartbeat ${JSON.stringify(cloud.lastHeartbeatBody(token)).slice(0, 900)}`)
  } else {
    const search = await runTool('weixin_chat_search', { query: target, type, limit: 5 }, 90_000)
    const targetRef = findValue(search.result, 'target_ref')
    out(`${stamp()} search state=${search.state} target_ref_obtained=${typeof targetRef === 'string'}`)
    if (typeof targetRef !== 'string') {
      out('no target_ref from the search step; the send step is skipped')
    } else {
      sendAttempted = true
      const send = await runTool('weixin_message_send', { target_ref: targetRef, text }, 150_000)
      // The sealed driver returns no receipt on purpose, so the provider reports EXECUTION_UNKNOWN here.
      out(`${stamp()} send state=${send.state} (the isolated driver stops before Enter; this is not a send receipt)`)
      const marker = readHardStopMarker()
      out(`${stamp()} hard-stop marker: ${marker ?? 'NOT FOUND (the sealed stop was not reached)'}`)
    }
  }
} finally {
  try { await adapter.stop() } catch (err) { out(`adapter.stop error: ${String(err?.message ?? err)}`) }
  try { adapter.onDisposed() } catch {}
  try { await cloud.stop() } catch (err) { out(`cloud.stop error: ${String(err?.message ?? err)}`) }
  proxy.close()
  removeDriverTempArtifacts()
  if (sendAttempted) {
    try {
      const cleaned = runPowerShell(join(import.meta.dirname, 'clear-probe-draft.ps1'),
        ['-DriverDir', drivers, '-Lib', join(import.meta.dirname, 'p1-lib.ps1'), '-Target', cleanupTarget, '-ProbeText', text])
      for (const line of cleaned.split(/\r?\n/)) out(`${stamp()} cleanup: ${line}`)
    } catch (err) { out(`${stamp()} draft cleanup failed: ${String(err.message).split(/\r?\n/)[0]}`) }
  }
  if (fgBefore > 0) out(`${stamp()} ${runPowerShell(foregroundScript, ['-Hwnd', String(fgBefore), '-OnlyIfForegroundProcess', 'Weixin'])}`)
}
