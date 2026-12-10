import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { copyFileSync, cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const desktop = fileURLToPath(new URL('../../', import.meta.url))
const electron = process.env.AID_RUNTIME_SCREEN_TEST_ELECTRON ?? path.join(desktop, 'node_modules/electron/dist/electron.exe')

// The compiled product Main, preload and both renderer entries run unchanged.
// This observer keeps the fixture offline and records only protocol facts.
const observeWindows = String.raw`
import { app, session } from 'electron'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import './dist/electron/main.js'

app.commandLine.appendSwitch('disable-background-networking')
app.on('browser-window-created', (_event, window) => {
  const contents = window.webContents
  const windowSession = contents.session
  windowSession.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*'] }, (_details, reply) => reply({ cancel: true }))
  if (windowSession !== session.defaultSession) {
    contents.once('did-start-navigation', () => {
      // The fixture must never reach desktopCapturer, even on a regression.
      windowSession.setDisplayMediaRequestHandler((_request, reply) => {
        writeFileSync(join(app.getAppPath(), 'unexpected-capture'), '')
        reply({})
      })
    })
  }
  contents.once('did-finish-load', async () => {
    const directory = app.getAppPath()
    const url = contents.getURL()
    const isDefault = windowSession === session.defaultSession
    if (url === 'aidagent://app/t/smoke/chat') {
      writeFileSync(join(directory, 'main-window.json'), JSON.stringify({ isDefault, url }))
    } else if (url === 'aidagent://app/screen.html') {
      const probes = await Promise.all([
        windowSession.fetch(url),
        windowSession.fetch('aidagent://app/t/smoke/chat'),
        windowSession.fetch('aidagent://app/assets/%252e%252e%252findex.html'),
      ])
      writeFileSync(join(directory, 'capture-window.json'), JSON.stringify({
        isDefault, inMemory: windowSession.storagePath === null,
        status: probes[0].status, csp: probes[0].headers.get('Content-Security-Policy'),
        routeStatus: probes[1].status, traversalStatus: probes[2].status,
      }))
    }
  })
})
`

const fakeHost = String.raw`
const { existsSync, writeFileSync } = require('node:fs')
const { join, resolve } = require('node:path')
if (!process.argv.includes('--screen-capture=1')) process.exit(2)
const directory = resolve(__dirname, '../../../..')
const frame = { event: 'runtime_screen', version: 1, session_id: 'fixture-screen' }
const items = { instance_id: 'fixture-host', revision: 0 }
const results = {
  describe: { ...items, api_major: 1, host_version: '0.0.0', features: ['events', 'first_party_plugins'] },
  getState: { ...items, supervisor: 'runtime_app', state: 'stopped', connection: 'unpaired' },
  'plugins.list': { ...items, plugins: [] },
}
function reply(request) {
  const result = results[request.method] ?? null
  process.send({ request_id: request.request_id, method: request.method, code: result ? 0 : 1, error: result ? '' : 'unsupported', result })
}
let opened = false
let terminal = false
const pending = []
process.on('message', message => {
  if (message.method === 'plugins.list' && !terminal) {
    // Hold completion of the existing renderer smoke until the capture outcome.
    pending.push(message)
    if (!opened) { opened = true; process.send({ ...frame, action: 'open', stun_urls: [] }) }
    return
  }
  if (message.method) { reply(message); return }
  if (terminal || message.event !== 'runtime_screen' || !['offer', 'window-crashed', 'closed'].includes(message.kind)) return
  terminal = true
  writeFileSync(join(directory, 'screen-result.json'), JSON.stringify({
    kind: message.kind, sessionId: message.session_id,
    hasVideoOffer: typeof message.sdp === 'string' && /^v=0\r?\n/.test(message.sdp) && /^m=video /m.test(message.sdp),
  }))
  if (message.kind !== 'offer') { pending.splice(0).forEach(reply); return }
  // Only invite the page. Never answer the offer or authorize capture.
  const proof = setInterval(() => {
    if (!existsSync(join(directory, 'capture-window.json'))) return
    clearInterval(proof)
    process.send({ ...frame, action: 'close' })
    pending.splice(0).forEach(reply)
  }, 20)
})
process.on('disconnect', () => process.exit(0))
`

test('Windows Runtime main and isolated capture windows load their built pages and the capture window emits an offer', { skip: process.platform !== 'win32' }, () => {
  assert.ok(existsSync(electron), 'Use the installed Electron or set AID_RUNTIME_SCREEN_TEST_ELECTRON to an Electron executable')
  const root = mkdtempSync(path.join(tmpdir(), 'aid-runtime-screen-protocol-'))
  try {
    const put = (relative, data) => {
      const destination = path.join(root, relative)
      mkdirSync(path.dirname(destination), { recursive: true })
      writeFileSync(destination, typeof data === 'string' ? data : JSON.stringify(data))
    }
    const read = file => JSON.parse(readFileSync(path.join(root, file), 'utf8'))
    put('package.json', { name: 'runtime-screen-protocol-fixture', version: '0.0.0', type: 'module', main: 'observer.mjs' })
    put('observer.mjs', observeWindows)
    cpSync(path.join(desktop, 'dist/electron'), path.join(root, 'dist/electron'), { recursive: true })
    cpSync(path.join(desktop, 'dist/renderer'), path.join(root, 'dist/renderer'), { recursive: true })
    symlinkSync(path.join(desktop, 'node_modules'), path.join(root, 'node_modules'), 'junction')
    const resources = 'build/runtime-resources'
    put(resources + '/config/runtime-product.json', { schemaVersion: 1, productKind: 'runtime', profile: 'acceptance' })
    put(resources + '/runtime/host/managed-entry.js', fakeHost)
    put(resources + '/runtime/host/package.json', { type: 'commonjs' })
    put(resources + '/runtime/host/cleanRegistration.js', 'exports.readCleanRegistration = async () => null; exports.finishLegacyRegistration = async () => false')
    copyFileSync(path.join(desktop, '../../configs/runtime-plugin-trust/acceptance-roots.json'), path.join(root, resources, 'runtime/trust-roots.json'))
    const nodeDir = path.join(root, resources, 'runtime/node/win-x64')
    mkdirSync(nodeDir, { recursive: true })
    copyFileSync(process.execPath, path.join(nodeDir, 'node.exe'))
    const userData = 'app-data/aidwork-runtime-app-acceptance'
    const home = path.join(root, userData, 'rt')
    mkdirSync(home, { recursive: true })
    put(userData + '/installation-v2/current.json', { version: 2, id: randomUUID(), home, initialized: true, priorHome: null,
      installDirectory: path.join(root, 'build') })
    const env = { ...process.env, AID_AGENT_DESKTOP_SMOKE: '1', AID_AGENT_DESKTOP_SMOKE_USER_DATA: path.join(root, 'app-data') }
    delete env.ELECTRON_RUN_AS_NODE
    const child = spawnSync(electron, [root], { env, windowsHide: true, encoding: 'utf8', timeout: 30_000 })
    assert.ifError(child.error)
    assert.equal(child.status, 0, child.stderr + child.stdout)
    assert.match(child.stdout, /AGENT_DESKTOP_SMOKE_PASS/)
    assert.deepEqual(read('main-window.json'), { isDefault: true, url: 'aidagent://app/t/smoke/chat' })
    assert.deepEqual(read('screen-result.json'), { kind: 'offer', sessionId: 'fixture-screen', hasVideoOffer: true }, child.stderr)
    const capture = read('capture-window.json')
    assert.equal(capture.isDefault, false)
    assert.equal(capture.inMemory, true)
    assert.equal(capture.status, 200)
    assert.match(capture.csp, /script-src 'self'/)
    assert.equal(capture.routeStatus, 404, 'the capture partition must not serve management routes')
    assert.equal(capture.traversalStatus, 404)
    assert.equal(existsSync(path.join(root, 'unexpected-capture')), false, 'the invitation must not request any desktop pixels')
  } finally { rmSync(root, { recursive: true, force: true, maxRetries: 8, retryDelay: 250 }) }
})
