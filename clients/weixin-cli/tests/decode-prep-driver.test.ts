import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const DIST_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const CLI = path.join(DIST_ROOT, 'src', 'cli', 'index.js')

function runCli(args: string[]): { status: number | null; stdout: string; stderr: string } {
  const r = spawnSync(process.execPath, [CLI, ...args], {
    encoding: 'utf8', timeout: 30000,
    env: { ...process.env, AID_WEIXIN_MUTEX_SCOPE: 'decode-prep-test-' + process.pid },
  })
  return { status: r.status, stdout: r.stdout ?? '', stderr: r.stderr ?? '' }
}

test('decode-prep driver result branches map target, data root and outcome onto 不能解码 codes',
  { skip: process.platform !== 'win32' }, () => {
    const dir = mkdtempSync(join(tmpdir(), 'weixin-decode-prep-driver-'))
    const script = join(dir, 'test.ps1')
    const driver = fileURLToPath(new URL('../../drivers/ps1/decode-prep.ps1', import.meta.url)).replaceAll("'", "''")
    try {
      writeFileSync(script, `\ufeff
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$null = Add-Type -AssemblyName System.Security
$driverPath = '${driver}'
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($driverPath, [ref]$null, [ref]$errors)
if ($errors) { throw 'PowerShell driver parse failed' }
foreach ($definition in $ast.FindAll({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
  . ([ScriptBlock]::Create($definition.Extent.Text))
}
$bodyExpression = $ast.FindAll({ param($n) $n -is [Management.Automation.Language.ScriptBlockExpressionAst] }, $false) | Select-Object -Last 1
$bodyText = $bodyExpression.Extent.Text
$body = [ScriptBlock]::Create($bodyText.Substring(1, $bodyText.Length - 2))

function Add-Type { }
function Throw-DriverError([string]$Code, [string]$Message) { throw ('WXDRIVE|' + $Code + '|' + $Message) }
function Invoke-DriverMain {
  param([string]$MutexName, [scriptblock]$Body)
  try {
    $data = & $Body
    return (@{ ok = $true; data = $data } | ConvertTo-Json -Compress -Depth 6)
  } catch {
    $raw = [string]$_.Exception.Message
    if ($raw -match '^WXDRIVE\\|([A-Z_]+)\\|([\\s\\S]*)$') {
      return (@{ ok = $false; code = $Matches[1]; message = $Matches[2] } | ConvertTo-Json -Compress -Depth 6)
    }
    throw
  }
}
function Get-WeixinDecodeTarget { return $script:target }
function Get-WeixinDecodeDataRoot { return $script:dataRoot }
function Get-WeixinDecodeOutcome([uint32]$ProcessId, [string]$DataRoot) { return $script:outcome }

$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
function RandomHex([int]$n) { $b = [byte[]]::new($n); $rng.GetBytes($b); return (-join ($b | ForEach-Object { $_.ToString('x2') })) }

function Run-Case {
  return ((Invoke-DriverMain -MutexName 'm' -Body $body) | ConvertFrom-Json)
}
function Fail-Row($case) {
  return @{ ok = $case.ok; code = $case.code; message = $case.message }
}

$rows = @{}
$script:target = $null
$rows.targetNull = Fail-Row (Run-Case)
$script:target = [uint32]42
$script:dataRoot = $null
$rows.noRoot = Fail-Row (Run-Case)
$script:dataRoot = 'C:\\fixture-root'
$script:outcome = $null
$rows.outcomeNull = Fail-Row (Run-Case)
$script:outcome = [pscustomobject]@{ Ready = $false; Databases = @() }
$rows.notReady = Fail-Row (Run-Case)

$key1 = RandomHex 32; $salt1 = RandomHex 16
$key2 = RandomHex 32; $salt2 = RandomHex 16
$script:outcome = [pscustomobject]@{
  Ready = $true
  Databases = @(
    [pscustomobject]@{ Path = 'acct\\db_storage\\a\\one.db'; Salt = $salt1; Key = $key1 },
    [pscustomobject]@{ Path = 'acct\\db_storage\\b\\two.db'; Salt = $salt2; Key = $key2 }
  )
}
$case = Run-Case
$blob = [Convert]::FromBase64String([string]$case.data.encrypted_key)
$plain = [Text.Encoding]::UTF8.GetString([Security.Cryptography.ProtectedData]::Unprotect($blob, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser))
$payload = ConvertFrom-Json $plain
$dbList = @($payload.databases)
$names = @($case.data.PSObject.Properties.Name) | Sort-Object
$dataJson = [string]($case.data | ConvertTo-Json -Compress -Depth 6)
$rows.ready = @{
  ok = $case.ok
  ready = $case.data.ready
  count = $case.data.database_count
  names = $names
  dataRoot = [string]$case.data.data_root
  version = $payload.version
  dbCount = $dbList.Count
  firstOk = ($dbList[0].path -eq 'acct\\db_storage\\a\\one.db' -and $dbList[0].salt -eq $salt1 -and $dbList[0].key -eq $key1)
  secondOk = ($dbList[1].path -eq 'acct\\db_storage\\b\\two.db' -and $dbList[1].salt -eq $salt2 -and $dbList[1].key -eq $key2)
  leakOk = (-not $dataJson.Contains($key1) -and -not $dataJson.Contains($key2))
  blobLength = ([string]$case.data.encrypted_key).Length
}

$key3 = RandomHex 32; $salt3 = RandomHex 16
$script:outcome = [pscustomobject]@{
  Ready = $true
  Databases = @([pscustomobject]@{ Path = 'acct\\db_storage\\c\\three.db'; Salt = $salt3; Key = $key3 })
}
$case = Run-Case
$blob = [Convert]::FromBase64String([string]$case.data.encrypted_key)
$plain = [Text.Encoding]::UTF8.GetString([Security.Cryptography.ProtectedData]::Unprotect($blob, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser))
$payload = ConvertFrom-Json $plain
$singleList = @($payload.databases)
$singleDataJson = [string]($case.data | ConvertTo-Json -Compress -Depth 6)
$rows.single = @{
  ok = $case.ok
  ready = $case.data.ready
  count = $case.data.database_count
  payloadIsArray = $plain.Contains('"databases":[')
  dbCount = $singleList.Count
  firstOk = ($singleList[0].path -eq 'acct\\db_storage\\c\\three.db' -and $singleList[0].salt -eq $salt3 -and $singleList[0].key -eq $key3)
  leakOk = (-not $singleDataJson.Contains($key3))
  blobLength = ([string]$case.data.encrypted_key).Length
}
ConvertTo-Json -Compress -Depth 6 -InputObject $rows
`, 'utf8')
      const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script],
        { encoding: 'utf8', timeout: 60_000, windowsHide: true })
      assert.equal(result.status, 0, result.stderr)
      const rows = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)!) as {
        targetNull: { ok: boolean; code: string; message: string }
        noRoot: { ok: boolean; code: string; message: string }
        outcomeNull: { ok: boolean; code: string; message: string }
        notReady: { ok: boolean; code: string; message: string }
        ready: {
          ok: boolean; ready: boolean; count: number; names: string[]; dataRoot: string; version: number; dbCount: number
          firstOk: boolean; secondOk: boolean; leakOk: boolean; blobLength: number
        }
        single: {
          ok: boolean; ready: boolean; count: number; payloadIsArray: boolean; dbCount: number
          firstOk: boolean; leakOk: boolean; blobLength: number
        }
      }

      for (const [name, row] of [['targetNull', rows.targetNull], ['noRoot', rows.noRoot], ['outcomeNull', rows.outcomeNull], ['notReady', rows.notReady]] as const) {
        assert.equal(row.ok, false, name)
        assert.equal(row.message, '不能解码', name)
      }
      assert.equal(rows.targetNull.code, 'WEIXIN_NOT_FOUND')
      assert.equal(rows.noRoot.code, 'CONTENT_UNAVAILABLE')
      assert.equal(rows.outcomeNull.code, 'CONTENT_UNAVAILABLE')
      assert.equal(rows.notReady.code, 'CONTENT_UNAVAILABLE')

      assert.equal(rows.ready.ok, true)
      assert.equal(rows.ready.ready, true)
      assert.equal(rows.ready.count, 2)
      assert.deepEqual(rows.ready.names, ['data_root', 'database_count', 'encrypted_key', 'ready'])
      assert.equal(rows.ready.dataRoot, 'C:\\fixture-root')
      assert.equal(rows.ready.version, 1)
      assert.equal(rows.ready.dbCount, 2)
      assert.equal(rows.ready.firstOk, true)
      assert.equal(rows.ready.secondOk, true)
      assert.equal(rows.ready.leakOk, true)
      assert.ok(rows.ready.blobLength > 0)

      assert.equal(rows.single.ok, true)
      assert.equal(rows.single.ready, true)
      assert.equal(rows.single.count, 1)
      assert.equal(rows.single.payloadIsArray, true)
      assert.equal(rows.single.dbCount, 1)
      assert.equal(rows.single.firstOk, true)
      assert.equal(rows.single.leakOk, true)
      assert.ok(rows.single.blobLength > 0)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })

test('lab stays hidden: only --domain decode-prep dispatches, every other form is an unknown subcommand', () => {
  for (const args of [['lab'], ['lab', '--domain', 'other'], ['lab', 'decode-prep']]) {
    const { status, stderr } = runCli(args)
    assert.equal(status, 2, args.join(' '))
    assert.ok(stderr.includes('未知子命令'), args.join(' '))
  }
  for (const args of [
    ['lab', '--domain', 'decode-prep', '--extra'],
    ['lab', '--domain', 'decode-prep', 'x'],
    ['lab', '--domain', 'decode-prep', '--domain', 'decode-prep'],
  ]) {
    const { status, stderr } = runCli(args)
    assert.equal(status, 2, args.join(' '))
    assert.ok(stderr.includes('用法：lab --domain decode-prep'), args.join(' '))
  }
})

test('usage output never mentions the hidden lab command or the decode-prep domain', () => {
  for (const args of [[], ['help']]) {
    const { status, stdout } = runCli(args)
    assert.ok(!stdout.includes('decode-prep'), args.join(' ') + ' must not mention decode-prep')
    assert.ok(!stdout.includes('lab'), args.join(' ') + ' must not mention lab')
    assert.equal(status, args.length === 0 ? 2 : 0)
  }
})

test('decode prep stays out of CLI domains, the operation registry and MCP tool defs', async () => {
  const { CLI_DOMAINS } = await import('../src/cli/args.js')
  const { OPERATION_NAMES } = await import('../src/operations/registry.js')
  const { TOOL_NAMES } = await import('../src/mcp/toolDefs.js')
  assert.ok(!(CLI_DOMAINS as readonly string[]).includes('decode-prep'))
  assert.ok(!OPERATION_NAMES.includes('weixin_decode_prep'))
  assert.ok(!OPERATION_NAMES.some((n) => n.toLowerCase().includes('decode')))
  assert.ok(!TOOL_NAMES.includes('weixin_decode_prep'))
  assert.ok(!TOOL_NAMES.some((n) => n.toLowerCase().includes('decode')))
})
