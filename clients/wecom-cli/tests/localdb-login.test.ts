/**
 * 1.10 轻量登录探测原语单测（全 mock runner，零 PowerShell/企微依赖）。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { copyFileSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as login from '../src/platform/localdb/login.js'
import { visibleLogin } from '../src/platform/localdb/loginNative.js'
import { probeLoginState, type LocaldbLoginState } from '../src/platform/localdb/login.js'
import type { PowerShellScriptOptions } from '../src/platform/powershell.js'
import { probeCurrentAccount } from '../src/platform/localdb/identity.js'
import { admitLocaldbVersion } from '../src/platform/localdb/access.js'
import type { DataDirInfo } from '../src/platform/localdb/datadir.js'

type Runner = (opts: PowerShellScriptOptions) => Promise<Record<string, unknown>>

/** 固定返回 payload 的 runner 替身 */
function runnerReturning(payload: Record<string, unknown>): Runner {
  return async () => payload
}

const windows = { skip: process.platform !== 'win32' }

test('only a complete single visible main-window observation can avoid the login driver', () => {
  let pid = 41
  const api = {
    snapshotProcesses: () => [{ pid, exeName: 'WXWork.exe' }, { pid: 7, exeName: 'other.exe' }],
    enumWindows: (visit: (hwnd: number) => boolean) => [1, 2].every(visit),
    getWindowThreadProcessId: (h: number) => ({ pid: h === 1 ? pid : 7, thread: 9 }),
    isWindowVisible: () => true, isIconic: () => false,
    getClassName: () => 'WeWorkWindow', getWindowText: () => '企业微信',
    getWindowRect: () => ({ left: -600, right: 0, top: 10, bottom: 410 }),
  }
  const version = (p: number, exe: string) => {
    assert.equal(exe.toLowerCase(), 'wxwork.exe')
    return '5.0.11.' + p
  }
  for (pid of [41, 52]) {
    assert.deepEqual(visibleLogin(api, version), { login_state: 'online', window_pid: pid, window_version: '5.0.11.' + pid })
  }
  assert.equal(visibleLogin(api, () => undefined), undefined, 'an unreadable process version requires the driver')
  for (const incomplete of [
    { getWindowThreadProcessId: () => ({ pid, thread: 9 }) }, // two matching windows, even on the same PID
    { isWindowVisible: () => false }, { isIconic: () => true }, { getWindowText: () => '企业微信 - 其他' },
    { getClassName: () => 'WeChatLogin' }, { getWindowRect: () => ({ left: 0, right: 599, top: 0, bottom: 399 }) },
    { enumWindows: (visit: (h: number) => boolean) => { visit(1); return false } },
  ]) assert.equal(visibleLogin({ ...api, ...incomplete }, version), undefined)
})

const fakeWorker = (body: string) => new URL('data:text/javascript,' + encodeURIComponent(
  "import { parentPort as port } from 'node:worker_threads';" + body))

test('serial native reads share only the worker, preserving fresh evidence and PowerShell fallback', windows, async () => {
  let fallbacks = 0
  const worker = login.createNativeLoginProbe(async () => {
    fallbacks++
    return { login_state: 'online', window_error: 'WINDOW_AMBIGUOUS' }
  }, fakeWorker(`let n=0;port.on('message',()=>port.postMessage(++n===2 ? undefined :
    {login_state:'online', window_pid:40+n, window_version:'5.0.11.'+n}))`))
  const signal = new AbortController().signal
  try {
    const first = worker.probeLoginStateFn(signal)
    assert.equal((await worker.probeLoginStateFn(signal)).login_state, 'unknown', 'overlap cannot consume the first observation')
    assert.equal((await first).window_pid, 41)
    assert.equal((await worker.probeLoginStateFn(signal)).window_error, 'WINDOW_AMBIGUOUS')
    assert.equal((await worker.probeLoginStateFn(signal)).window_version, '5.0.11.3')
    assert.equal(fallbacks, 1)
  } finally { await worker.close() }
  assert.equal((await worker.probeLoginStateFn(signal)).login_state, 'unknown')
  assert.equal(fallbacks, 1, 'no new process after close')
})

test('native module unavailable falls back, cancelled or expired worker cannot start another probe', windows, async () => {
  let fallbacks = 0
  const fallback = async () => { fallbacks++; return { login_state: 'need_login' } }
  for (const mode of ['missing', 'pre-cancel', 'cancel', 'timeout', 'close']) {
    const ctl = new AbortController()
    const worker = login.createNativeLoginProbe(fallback, fakeWorker(
      mode === 'missing' ? "import 'missing-native-input'" : "port.on('message',()=>{})"), mode === 'timeout' ? 30 : 3000)
    try {
      if (mode === 'pre-cancel') ctl.abort()
      const pending = worker.probeLoginStateFn(ctl.signal)
      if (mode === 'cancel') ctl.abort()
      if (mode === 'close') await worker.close()
      assert.equal((await pending).login_state, mode === 'missing' ? 'need_login' : 'unknown')
      assert.equal(fallbacks, 1)
    } finally { await worker.close() }
  }
})

test('one isolated login process enumerates and checks the executable again for every request, then exits at EOF', windows, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'wecom-login-worker-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const driverPath = join(dir, 'localdb-login.ps1')
  const log = join(dir, 'started')
  copyFileSync(fileURLToPath(new URL('../../drivers/ps1/localdb-login.ps1', import.meta.url)), driverPath)
  // Only the loop and its login decision are real. No desktop, process list or clipboard access.
  writeFileSync(join(dir, '_common.ps1'), `
$script:round = 0
function Initialize-WeComWin32 { Add-Content (Join-Path $PSScriptRoot 'started') 'init' }
function Set-WeComDpiContext {}
function Get-WeComTopLevelWindows { $script:round++; return @{ Visible = $true; Pid = 40 + $script:round } }
function Get-WeComMainWindows($Windows) { return $Windows }
function Test-WeComMainWindowAmbiguous { return $false }
function Get-Process($Id) { return @{Id = $Id; Path = 'C:\\fixture\\WXWork.exe'} }
function Get-Item($LiteralPath) { return @{VersionInfo = @{ FileVersion = '5.0.11.' + $script:round }} }
function Write-DriverJson($Payload) { Write-Output ('DRIVER_JSON: ' + (ConvertTo-Json -Compress -InputObject $Payload)) }
`)
  const worker = login.createSendLoginProbe({ driverPath, timeoutMs: 4000 })
  const signal = new AbortController().signal
  assert.equal(existsSync(log), false)
  try {
    for (const n of [1, 2, 3, 4]) {
      const result = await worker.probeLoginStateFn(signal)
      assert.equal(result.window_pid, 40 + n)
      assert.equal(result.window_version, '5.0.11.' + n)
    }
    assert.equal(readFileSync(log, 'utf8').trim(), 'init', 'only one process performed Win32 initialization')
  } finally { await worker.close() }
  assert.equal((await worker.probeLoginStateFn(signal)).login_state, 'unknown')
  const run = (input: string) => spawnSync('powershell.exe',
    ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', driverPath, '-ProbeLoop'],
    { windowsHide: true, input, encoding: 'utf8', timeout: 5000 })
  const ended = run('probe 1\n')
  assert.equal(ended.status, 0, 'stdin EOF must release the worker')
  assert.match(ended.stdout, /"probe_id":1/)
  const invalid = run('Write-Output unexpected\nprobe 1\n')
  assert.doesNotMatch(invalid.stdout, /unexpected|DRIVER_JSON/)
  assert.equal((await probeLoginState({ driverPath })).window_pid, 41, 'the original one-shot entry remains usable')
})

for (const failure of ['stale', 'exit', 'timeout', 'abort']) {
  test('failed send login probe must release its worker without reusing previous evidence: ' + failure, windows, async t => {
    const dir = mkdtempSync(join(tmpdir(), 'wecom-login-fault-'))
    t.after(() => rmSync(dir, { recursive: true, force: true }))
    const driverPath = join(dir, 'stub.ps1')
    const response = `Write-Output 'DRIVER_JSON: {"ok":true,"data":{"probe_id":1,"login_state":"online","window_pid":42}}'`
    const second = failure === 'stale' ? response : failure === 'exit' ? 'exit 1' : 'Start-Sleep -Seconds 20'
    writeFileSync(driverPath, `param([switch]$ProbeLoop)
$null = [Console]::In.ReadLine()
${response}
$null = [Console]::In.ReadLine()
${second}
`)
    const worker = login.createSendLoginProbe({ driverPath, timeoutMs: 3000 })
    const controller = new AbortController()
    try {
      assert.equal((await worker.probeLoginStateFn(controller.signal)).window_pid, 42)
      const start = Date.now()
      const result = worker.probeLoginStateFn(controller.signal)
      if (failure === 'abort') controller.abort()
      assert.equal((await result).login_state, 'unknown')
      assert.ok(Date.now() - start < (failure === 'timeout' ? 6000 : 2500))
    } finally { await worker.close() }
  })
}

test('probeLoginState：三态驱动返回逐一归一（online / need_login / offline）', async () => {
  for (const expected of ['online', 'need_login', 'offline'] as const) {
    const result = await probeLoginState({ runDriverFn: runnerReturning({ login_state: expected }) })
    assert.equal(result.login_state, expected)
    assert.equal(result.source, 'localdb-login-driver')
  }
})

test('probeLoginState：驱动抛错 → unknown，不抛出', async () => {
  const runner: Runner = async () => {
    throw new Error('driver boom')
  }
  const result = await probeLoginState({ runDriverFn: runner })
  assert.equal(result.login_state, 'unknown')
  assert.equal(result.source, 'localdb-login-driver')
})

test('probeLoginState：驱动返回非法 login_state → unknown（防御性归一）', async () => {
  const result = await probeLoginState({ runDriverFn: runnerReturning({ login_state: 'hacked' }) })
  assert.equal(result.login_state, 'unknown')
})

test('probeLoginState：驱动返回空对象 / 非字符串 → unknown', async () => {
  assert.equal((await probeLoginState({ runDriverFn: runnerReturning({}) })).login_state, 'unknown')
  assert.equal((await probeLoginState({ runDriverFn: runnerReturning({ login_state: 123 }) })).login_state, 'unknown')
})

test('probeLoginState：嵌套 data.login_state 形态也容忍（runner 直返完整 DRIVER_JSON 时不断链）', async () => {
  const result = await probeLoginState({
    runDriverFn: runnerReturning({ ok: true, data: { login_state: 'need_login' } }),
  })
  assert.equal(result.login_state, 'need_login')
})

test('probeLoginState：默认 driver 路径指向包根 drivers/ps1/localdb-login.ps1，且不透传 args', async () => {
  const seen: PowerShellScriptOptions[] = []
  const runner: Runner = async (opts) => {
    seen.push(opts)
    return { login_state: 'online' as LocaldbLoginState }
  }
  await probeLoginState({ runDriverFn: runner })
  assert.equal(seen.length, 1)
  // Windows 分隔符归一后比对（dist 运行态路径为反斜杠）
  const normalized = seen[0]!.script.replace(/\\/g, '/')
  assert.ok(normalized.endsWith('drivers/ps1/localdb-login.ps1'), `实际 script=${seen[0]!.script}`)
})

test('probeLoginState：仅在线且无窗口歧义的有效 PID 可用于直接账号查询', async () => {
  const good = await probeLoginState({ runDriverFn: runnerReturning({ login_state: 'online', window_pid: 42 }) })
  assert.equal(good.window_pid, 42)
  for (const payload of [
    { login_state: 'online', window_pid: '42' },
    { login_state: 'offline', window_pid: 42 },
    { login_state: 'online', window_pid: 42, window_error: 'WINDOW_AMBIGUOUS' },
  ]) {
    const rejected = await probeLoginState({ runDriverFn: runnerReturning({ ...payload, window_version: '5.0.11.6029' }) })
    assert.equal(rejected.window_pid, null)
    assert.equal('window_version' in rejected, false)
  }
})

test('matrix admission uses the verified login PID version once and respects an explicit process detector', async () => {
  const ctx = { signal: new AbortController().signal, progress() {} }
  const version = '5.0.11.6029'
  const current = await probeCurrentAccount(ctx, {
    probeLoginStateFn: () => probeLoginState({ runDriverFn: runnerReturning({
      login_state: 'online', window_pid: 42, window_version: version,
    }) }),
    runPyFn: async () => ({ ok: true, raw_last_line: null, data: { ok: true, pid: 42, message_db: 'synthetic.db' } }),
    locateDataDirFn: async () => ({ dir: 'fixture', user_id: 'synthetic', db_paths: { message: 'synthetic.db' },
      identity: { identity_confirmed: true, process_pid: 42 } } as DataDirInfo),
  })
  assert.equal(current.windowVersion, version)
  assert.equal((await admitLocaldbVersion(ctx, current, null, { forced: true })).version, version)
  await assert.rejects(admitLocaldbVersion(ctx, { ...current, windowVersion: '1.0.0.1' }, null, { forced: true }),
    { code: 'VERSION_UNSUPPORTED' })
  await assert.rejects(admitLocaldbVersion(ctx, current, null, {}, { detectInstallFn: async options => {
    assert.equal(options?.processPid, 42)
    throw new Error('process override')
  } }), /process override/)
})
