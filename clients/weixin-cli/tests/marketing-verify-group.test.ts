import assert from 'node:assert/strict'
import test from 'node:test'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { createWeixinMarketingVerifyGroupOperation } from '../src/operations/marketingVerifyGroup.js'
import { CodedOperationError } from '../src/operations/types.js'

const ctx = { signal: new AbortController().signal, progress() {} }
const fingerprint = 'b'.repeat(64)

test('marketing group verification uses local-only native evidence for the selected exact group', async () => {
  const target = { target_name: ' 项目群🤝 ' }
  const operation = createWeixinMarketingVerifyGroupOperation({
    runDriverFn: async ({ script, stdin, args, useVisionProxy }) => {
      assert.match(script, /marketing-verify-group\.ps1$/)
      assert.equal(args, undefined)
      assert.equal(useVisionProxy, false)
      assert.deepEqual(JSON.parse(stdin!), target)
      return { ...target, target_type: 'group', account_fingerprint: fingerprint, private_field: 'not part of the contract' }
    },
  })
  const receipt = await operation.execute(target, ctx)
  assert.equal(receipt.success, true)
  assert.equal(receipt.effect, 'none')
  assert.deepEqual(receipt.data, { ...target, target_type: 'group', account_fingerprint: fingerprint })
})

test('marketing group verification leaves mismatched or ambiguous targets unverified', async () => {
  const target = { target_name: '项目群' }
  for (const response of [
    { target_name: '同事群', target_type: 'group', account_fingerprint: fingerprint },
    { target_name: '项目群', target_type: 'friend', account_fingerprint: fingerprint },
    { target_name: '项目群', target_type: 'group' },
  ]) {
    const operation = createWeixinMarketingVerifyGroupOperation({ runDriverFn: async () => response })
    const receipt = await operation.execute(target, ctx)
    assert.equal(receipt.success, false)
    assert.equal(receipt.code, 'TARGET_AMBIGUOUS')
    assert.deepEqual(receipt.data, {})
    assert.equal(receipt.effect, 'none')
  }
  const ambiguous = createWeixinMarketingVerifyGroupOperation({
    runDriverFn: async () => { throw new CodedOperationError('TARGET_AMBIGUOUS', '两个同名群') },
  })
  assert.equal((await ambiguous.execute(target, ctx)).code, 'TARGET_AMBIGUOUS')
})

test('marketing group verifier driver selects the strict native group path and returns no raw evidence', {
  skip: process.platform !== 'win32',
}, () => {
  const driver = fileURLToPath(new URL('../../drivers/ps1/marketing-verify-group.ps1', import.meta.url))
    .replaceAll("'", "''")
  const script = `
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile('${driver}', [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw $errors[0] }
$entry = $ast.Find({ param($node)
  $node -is [Management.Automation.Language.CommandAst] -and $node.GetCommandName() -ceq 'Invoke-DriverMain'
}, $true)
$body = $entry.CommandElements[-1].ScriptBlock.GetScriptBlock()
function Open-WeixinNativeSearchTarget([string]$TargetName, [string]$TargetType, [switch]$VerifyGroupCandidate) {
  if ($TargetName -cne 'project group' -or $TargetType -cne 'group' -or -not $VerifyGroupCandidate) {
    throw 'marketing binding must verify a unique native group'
  }
  @{ Title = $TargetName; PrivateData = 'not part of the contract' }
}
function Get-WeixinMarketingAccountFingerprint($Session) {
  if ($Session.Title -cne 'project group') { throw 'unexpected session' }
  return 'b' * 64
}
& $body | ConvertTo-Json -Compress
`
  const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-EncodedCommand',
    Buffer.from(script, 'utf16le').toString('base64')], { encoding: 'utf8', input: '{"target_name":"project group"}' })
  assert.equal(result.status, 0, result.stderr)
  assert.deepEqual(JSON.parse(result.stdout), { target_name: 'project group', target_type: 'group', account_fingerprint: fingerprint })
})

test('account profile retries an ignored avatar click once and never reopens an observed or wrong window', {
  skip: process.platform !== 'win32',
}, () => {
  const accountDriver = fileURLToPath(new URL('../../drivers/ps1/marketing-account.ps1', import.meta.url))
    .replaceAll("'", "''")
  const script = `
$ErrorActionPreference = 'Stop'
. '${accountDriver}'
Add-Type -TypeDefinition 'using System; public static class WeixinProbeWin32 { public static int Foreground = 1; public static IntPtr GetForegroundWindow() { return new IntPtr(Foreground); } }'
function Throw-DriverError($Code, $Message) { throw $Code }
function Assert-WeixinNativeSelectedSession($Session) {}
function Test-WeixinForeground($Handle) { return [WeixinProbeWin32]::Foreground -eq $Handle }
function Get-WeixinMarketingProfile($Session) {
  if ([WeixinProbeWin32]::Foreground -eq 2) { return @{ Handle = 2 } }
}
function Read-WeixinMarketingProfileAccount($Profile) {
  if ($script:scenario -ne 'incomplete') { return 'fixture_account' }
}
function Get-WeixinMarketingAvatarPoint($Session) {
  $script:pointChecks++
  if ($script:scenario -eq 'changedAvatar' -and $script:pointChecks -eq 2) { throw 'UI_CHANGED' }
  return @{ ScreenX = 5; ScreenY = 5 }
}
function Send-WeixinPostMessageClick($Hwnd, $ScreenX, $ScreenY) {
  $script:clicks++
  if ($Hwnd -ne 1 -or $ScreenX -ne 5 -or $ScreenY -ne 5) { throw 'unexpected click' }
  if ($script:scenario -eq 'wrongWindow') { [WeixinProbeWin32]::Foreground = 3 }
  elseif ($script:scenario -eq 'incomplete' -or $script:clicks -eq 2) { [WeixinProbeWin32]::Foreground = 2 }
}
function Get-WindowIdentityByHwnd($Hwnd) { return @{ ProcessId = 77; ClassName = 'OtherWindow' } }
function Send-WeixinKeyChord($Keys, $Guard) {
  if ($Keys[0] -cne 'ESC' -or -not (& $Guard)) { throw 'unexpected key' }
  $script:closes++
  [WeixinProbeWin32]::Foreground = 1
}
function Get-WeixinMarketingAccountKey { return ,([byte[]]::new(32)) }
$result = @{}
foreach ($case in @('ignoredFirst','incomplete','wrongWindow','changedAvatar')) {
  [WeixinProbeWin32]::Foreground = 1
  $script:scenario = $case
  $script:pointChecks = 0
  $script:clicks = 0
  $script:closes = 0
  $code = 'OK'
  $fingerprint = $null
  try { $fingerprint = Get-WeixinMarketingAccountFingerprint @{ Handle = 1; ProcessId = 42 } }
  catch { $code = $_.Exception.Message }
  $result[$case] = @{
    generated = ($fingerprint -cmatch '^[a-f0-9]{64}$')
    code = $code
    clicks = $script:clicks
    closes = $script:closes
    pointChecks = $script:pointChecks
  }
}
ConvertTo-Json -InputObject $result -Compress
`
  const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-EncodedCommand',
    Buffer.from(script, 'utf16le').toString('base64')], { encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr)
  assert.deepEqual(JSON.parse(result.stdout), {
    ignoredFirst: { generated: true, code: 'OK', clicks: 2, closes: 1, pointChecks: 2 },
    incomplete: { generated: false, code: 'UI_CHANGED', clicks: 1, closes: 1, pointChecks: 1 },
    wrongWindow: { generated: false, code: 'FOREGROUND_LOST', clicks: 1, closes: 0, pointChecks: 1 },
    changedAvatar: { generated: false, code: 'UI_CHANGED', clicks: 1, closes: 0, pointChecks: 2 },
  })
})
