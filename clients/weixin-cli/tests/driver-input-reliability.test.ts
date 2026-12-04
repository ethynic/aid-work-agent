import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

// 微信 CLI 输入可靠性 Phase 2（批次 A/B/C）的不占桌面测试：
// 全部用例只做 Add-Type / AST 提取 / 函数桩替换，守卫从一开始就为假或发送器为桩，
// 不会向真实桌面注入 SendInput / keybd_event / 剪贴板 / 前台切换。
const ps1Dir = fileURLToPath(new URL('../../drivers/ps1', import.meta.url))
const win32Lib = fileURLToPath(new URL('../../drivers/ps1/win32-lib.ps1', import.meta.url))
const chatSearchDriver = fileURLToPath(new URL('../../drivers/ps1/chat-search.ps1', import.meta.url))
const messageSendDriver = fileURLToPath(new URL('../../drivers/ps1/message-send.ps1', import.meta.url))

function psString(path: string): string {
  // JSON.stringify 保留双引号与反斜杠转义，还原成 PowerShell 双引号字符串。
  return JSON.stringify(path).replaceAll('\\\\', '\\')
}

function runScript(script: string): Record<string, unknown> {
  const result = spawnSync(
    'powershell.exe',
    ['-NoProfile', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')],
    { encoding: 'utf8', windowsHide: true },
  )
  assert.equal(result.status, 0, result.stderr)
  return JSON.parse(result.stdout.trim()) as Record<string, unknown>
}

test('Unicode key events are built in C# with the correct KEYEVENTF_UNICODE fields', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
. ${psString(win32Lib)}
Initialize-WeixinProbeWin32
$down = [WeixinProbeWin32]::UnicodeKey([uint16]0x54C8, $false)
$up = [WeixinProbeWin32]::UnicodeKey([uint16]0x54C8, $true)
ConvertTo-Json @{
  downType = $down.type
  downVk = $down.u.ki.wVk
  downScan = $down.u.ki.wScan
  downFlags = $down.u.ki.dwFlags
  downTime = $down.u.ki.time
  downExtra = $down.u.ki.dwExtraInfo.ToInt64()
  upType = $up.type
  upVk = $up.u.ki.wVk
  upScan = $up.u.ki.wScan
  upFlags = $up.u.ki.dwFlags
} -Compress
`
  assert.deepEqual(runScript(script), {
    downType: 1,
    downVk: 0,
    downScan: 0x54c8,
    downFlags: 4,
    downTime: 0,
    downExtra: 0,
    upType: 1,
    upVk: 0,
    upScan: 0x54c8,
    upFlags: 6,
  })
})

test('guard failures throw WXDRIVE FOREGROUND_LOST before any input and the chord table contains C', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
. ${psString(win32Lib)}
function Throw-DriverError($Code, $Message) { throw ('WXDRIVE|' + $Code + '|' + $Message) }
$out = [ordered]@{}
try { [void](Send-WeixinUnicodeChar -Char 'x' -ForegroundGuard { $false }) }
catch { $out.unicodeGuard = [string]$_.Exception.Message }
try { Send-WeixinKeyChord -Keys @('CTRL','C') -ForegroundGuard { $false } }
catch { $out.chordGuard = [string]$_.Exception.Message }
$out.pasteTextRemoved = ($null -eq (Get-Command Send-WeixinPasteText -ErrorAction SilentlyContinue))
$keys = [ordered]@{}
foreach ($name in @('CTRL','ALT','F','V','A','C','DEL','ESC','ENTER','DOWN')) { $keys[$name] = $script:WeixinKeyChordVks[$name] }
$out.keys = $keys
ConvertTo-Json $out -Compress -Depth 4
`
  const result = runScript(script) as Record<string, unknown>
  assert.equal(String(result.unicodeGuard).startsWith('WXDRIVE|FOREGROUND_LOST|'), true, String(result.unicodeGuard))
  assert.equal(String(result.chordGuard).startsWith('WXDRIVE|FOREGROUND_LOST|'), true, String(result.chordGuard))
  assert.equal(result.pasteTextRemoved, true)
  assert.deepEqual(result.keys, {
    CTRL: 0x11,
    ALT: 0x12,
    F: 0x46,
    V: 0x56,
    A: 0x41,
    C: 0x43,
    DEL: 0x2e,
    ESC: 0x1b,
    ENTER: 0x0d,
    DOWN: 0x28,
  })
})

test('search overlay detection requires the search panel UIA class', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
. ${psString(win32Lib)}
$script:wnd = [int64]777
$script:popover = [int64]0
function Get-VisibleWindowList {
    return @([pscustomobject]@{ Hwnd = $script:wnd; MainWindowHwnd = $script:wnd; Visible = $true; ProcessPath = 'C:\\apps\\Weixin.exe' })
}
function Get-WindowIdentityByHwnd([int64]$Hwnd) {
    return [pscustomobject]@{ Hwnd = $Hwnd; ProcessPath = 'C:\\apps\\Weixin.exe'; ProcessId = [uint32]42; ClassName = 'Qt51514QWindowToolSaveBits'; Title = 'wx' }
}
function Test-WeixinSearchContentPopover([int64]$Hwnd) { return ($script:popover -eq $Hwnd) }
$notPopover = Get-WeixinSearchOverlayHwnd
$script:popover = [int64]777
$hit = Get-WeixinSearchOverlayHwnd
ConvertTo-Json @{ notPopover = $notPopover; hit = $hit } -Compress
`
  assert.deepEqual(runScript(script), { notPopover: 0, hit: 777 })
})

const openSearchHarness = `
$ErrorActionPreference = 'Stop'
$ps1Dir = ${psString(ps1Dir)}
. (Join-Path $ps1Dir '_common.ps1')
. (Join-Path $ps1Dir 'native-messages.ps1')
. (Join-Path $ps1Dir 'native-session-search.ps1')

$script:calls = New-Object Collections.Generic.List[string]
$script:overlay = [int64]0
$script:searchBox = ''
$script:fg = $true
$script:editAvailable = $true
$script:landChars = $true
$script:charsSent = 0
$script:closeFailed = $false
$script:chordGuardFail = $false
$script:fgFlipsAfterFirst = $false
$script:fgLostAfterClick = $false

function Start-Sleep($Milliseconds) {}
function Resolve-WeixinMainWindowHwnd { return [int64]100 }
function Get-WindowIdentityByHwnd([int64]$Hwnd) {
    return @{ Hwnd = $Hwnd; ProcessId = [uint32]42; ClassName = 'Qt51514QWindowIcon'; Title = 'wx'; ProcessPath = 'C:\\apps\\Weixin.exe' }
}
function Test-WeixinMainIdentity($Identity, [int64]$MainHwnd) { return $true }
function Invoke-WeixinActivation([int64]$Hwnd) { $script:calls.Add('activate'); return $true }
function Test-WeixinForeground([int64]$Handle) { return $script:fg }
function Get-WeixinSearchOverlayHwnd { $script:calls.Add('overlayScan'); return $script:overlay }
function Close-WeixinSearchOverlay([int64]$OverlayHwnd) {
    $script:calls.Add('close')
    if (-not $script:closeFailed) { $script:overlay = [int64]0 }
}
function Send-WeixinKeyChord($Keys, $ForegroundGuard) {
    $label = 'chord:' + ($Keys -join '+')
    $script:calls.Add($label)
    if ($script:chordGuardFail) { throw 'WXDRIVE|FOREGROUND_LOST|chord guard failed' }
    if ($Keys -contains 'F') { $script:overlay = [int64]200 }
}
function Send-WeixinUnicodeChar($Char, $ForegroundGuard) {
    $script:charsSent++
    $script:calls.Add('char')
    if ($script:landChars) { $script:searchBox += [string]$Char }
    if ($script:fgFlipsAfterFirst) { $script:fg = $false }
    return 2
}
function Get-WeixinNativeSearchEdit($Session) {
    $script:calls.Add('edit')
    if ($script:fg -and $script:editAvailable) { return @{ Stub = $true } }
    return $null
}
function Get-WeixinNativeSearchEditElement($Session) { return @{ Stub = $true } }
function Get-WeixinNativeSearchEditValue($Session, $Edit) { return [string]$script:searchBox }
function Get-WeixinNativeSearchResult($Session, [int64]$Overlay, [string]$TargetType, [switch]$VerifyGroupCandidate) {
    $script:calls.Add('result')
    return @{ Id = 'cand1'; Bounds = 'bounds-stub' }
}
function Send-WeixinPostMessageClick($Hwnd, $ScreenX, $ScreenY) {
    $script:calls.Add('click')
    $script:overlay = [int64]0
    if ($script:fgLostAfterClick) { $script:fg = $false }
}
function Get-WeixinNativeElementIdAtPoint([int]$X, [int]$Y) { return 'cand1' }
function Get-WeixinNativeTitleInfo($Session) {
    $script:calls.Add('title')
    return @{ title = $Session.Title; is_group = $false }
}
function Get-WeixinNativeSelectedSessionId($Session) {
    $script:calls.Add('session')
    return 'sess-1'
}

function Get-Code([string]$Raw) {
    if (-not $Raw.StartsWith('WXDRIVE|')) { return 'RAW' }
    $rest = $Raw.Substring(8)
    $idx = $rest.IndexOf('|')
    if ($idx -lt 0) { return 'RAW' }
    return $rest.Substring(0, $idx)
}
function Get-DriverMessage([string]$Raw) {
    if (-not $Raw.StartsWith('WXDRIVE|')) { return $Raw }
    $rest = $Raw.Substring(8)
    $idx = $rest.IndexOf('|')
    if ($idx -lt 0) { return '' }
    return $rest.Substring($idx + 1)
}

function Run([string]$case) {
    $script:calls = New-Object Collections.Generic.List[string]
    $script:overlay = [int64]0
    $script:searchBox = ''
    $script:fg = $true
    $script:editAvailable = $true
    $script:landChars = $true
    $script:charsSent = 0
    $script:closeFailed = $false
    $script:chordGuardFail = $false
    $script:fgFlipsAfterFirst = $false
    $script:fgLostAfterClick = $false
    switch ($case) {
        'panelLeftOpen' { $script:overlay = [int64]300 }
        'closeStuck' { $script:overlay = [int64]300; $script:closeFailed = $true }
        'chordGuardFail' { $script:chordGuardFail = $true }
        'noLand' { $script:landChars = $false }
        'focusLostMid' { $script:fgFlipsAfterFirst = $true }
        'fgLostAfterClick' { $script:fgLostAfterClick = $true }
    }
    $code = 'OK'
    $message = ''
    $receipt = $null
    try { $receipt = Open-WeixinNativeSearchTarget -TargetName 'alex' -TargetType 'friend' }
    catch {
        $m = [string]$_.Exception.Message
        $code = Get-Code $m
        $message = Get-DriverMessage $m
    }
    $seq = ($script:calls | Where-Object { $_ -notin @('overlayScan','edit') }) -join '>'
    return [ordered]@{
        code = $code
        identity = $(if ($null -ne $receipt) { [string]$receipt.Identity } else { '' })
        sequence = $seq
        chars = $script:charsSent
        closes = @($script:calls | Where-Object { $_ -eq 'close' }).Count
        esc = @($script:calls | Where-Object { $_ -eq 'chord:ESC' }).Count
        results = @($script:calls | Where-Object { $_ -eq 'result' }).Count
        clicks = @($script:calls | Where-Object { $_ -eq 'click' }).Count
        titles = @($script:calls | Where-Object { $_ -eq 'title' }).Count
        singleOutput = ($null -ne $receipt -and @($receipt).Count -eq 1 -and $receipt -is [hashtable])
        msgCounts = (($message -like '*期望*') -and ($message -like '*实际*'))
        msgPartial = ($message -like '*已输入 1/4 个字*')
        msgSwitched = ($message -like '*会话可能已切换*')
        msgStuck = ($message -like '*手动关闭后重试*')
    }
}
$result = @{}
foreach ($c in @('normal','panelLeftOpen','closeStuck','chordGuardFail','noLand','focusLostMid','fgLostAfterClick')) {
    $result[$c] = Run $c
}
ConvertTo-Json $result -Compress -Depth 4
`

test('Open-WeixinNativeSearchTarget closes leftover panels, types with full-text readback and checks foreground after the click', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(openSearchHarness) as Record<string, Record<string, unknown>>
  const normal = result.normal as Record<string, unknown>
  assert.equal(normal.code, 'OK')
  assert.equal(normal.identity, 'sess-1')
  assert.equal(normal.sequence, 'activate>chord:CTRL+F>char>char>char>char>result>result>click>title>session')
  assert.equal(normal.chars, 4)
  assert.equal(normal.closes, 0)
  assert.equal(normal.esc, 0)
  assert.equal(normal.singleOutput, true)

  assert.deepEqual(result.panelLeftOpen, {
    ...normal,
    sequence: 'activate>close>chord:CTRL+F>char>char>char>char>result>result>click>title>session',
    closes: 1,
  })

  const closeStuck = result.closeStuck as Record<string, unknown>
  assert.equal(closeStuck.code, 'UI_CHANGED')
  assert.equal(closeStuck.msgStuck, true)
  assert.equal(closeStuck.closes, 1)
  assert.equal(closeStuck.sequence, 'activate>close')
  assert.equal(closeStuck.chars, 0)

  const chordGuardFail = result.chordGuardFail as Record<string, unknown>
  assert.equal(chordGuardFail.code, 'FOREGROUND_LOST')
  assert.equal(chordGuardFail.sequence, 'activate>chord:CTRL+F')
  assert.equal(chordGuardFail.chars, 0)
  assert.equal(chordGuardFail.clicks, 0)

  const noLand = result.noLand as Record<string, unknown>
  assert.equal(noLand.code, 'UI_CHANGED')
  assert.equal(noLand.msgCounts, true)
  assert.equal(noLand.chars, 4)
  assert.equal(noLand.results, 0)
  assert.equal(noLand.clicks, 0)

  const focusLostMid = result.focusLostMid as Record<string, unknown>
  assert.equal(focusLostMid.code, 'FOREGROUND_LOST')
  assert.equal(focusLostMid.msgPartial, true)
  assert.equal(focusLostMid.chars, 1)

  const fgLostAfterClick = result.fgLostAfterClick as Record<string, unknown>
  assert.equal(fgLostAfterClick.code, 'FOREGROUND_LOST')
  assert.equal(fgLostAfterClick.msgSwitched, true)
  assert.equal(fgLostAfterClick.identity, '')
  assert.equal(fgLostAfterClick.titles, 0)
})

const chatSearchHarness = `
$ErrorActionPreference = 'Stop'
$ps1Dir = ${psString(ps1Dir)}
. (Join-Path $ps1Dir '_common.ps1')
. (Join-Path $ps1Dir 'native-messages.ps1')
. (Join-Path $ps1Dir 'native-session-search.ps1')
[void](Initialize-WeixinProbeWin32)
$ast = [Management.Automation.Language.Parser]::ParseFile(${psString(chatSearchDriver)}, [ref]$null, [ref]$null)
$fn = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-WeixinChatSearch' }, $true)
. ([ScriptBlock]::Create($fn.Extent.Text))

$script:calls = New-Object Collections.Generic.List[string]
$script:overlay = [int64]0
$script:searchBox = ''
$script:composerId = 'c1'
$script:composerIdAfterClick = 'c1'
$script:composerText = ''
$script:composerFocused = $true
$script:fg = $true
$script:editAvailable = $true
$script:typedChars = 0
$script:dropLastChar = $false
$script:routeFirstToComposer = $false
$script:composerGetsZ = $false
$script:fgLostAfterClick = $false
$script:searchBoxAfterClose = ''
$script:snapshots = 0
$script:visions = 0
$script:backspaces = 0

function Start-Sleep($Milliseconds) {}
function Resolve-WeixinMainWindowHwnd { return [int64]100 }
function Get-WindowIdentityByHwnd([int64]$Hwnd) {
    return @{ Hwnd = $Hwnd; ProcessId = [uint32]42; ClassName = 'Qt51514QWindowIcon'; Title = 'wx'; ProcessPath = 'C:\\apps\\Weixin.exe' }
}
function Test-WeixinMainIdentity($Identity, [int64]$MainHwnd) { return $true }
function Invoke-WeixinActivation([int64]$Hwnd) { $script:calls.Add('activate'); return $true }
function Assert-WeixinTwoColumnLayout([int64]$MainHwnd) { $script:calls.Add('layout') }
function Test-WeixinForeground([int64]$Handle) { return $script:fg }
function Get-WeixinSearchOverlayHwnd { $script:calls.Add('overlayScan'); return $script:overlay }
function Close-WeixinSearchOverlay([int64]$OverlayHwnd) {
    $script:calls.Add('close')
    $script:overlay = [int64]0
    $script:searchBox = [string]$script:searchBoxAfterClose
}
function Get-WeixinNativeSearchEdit($Session) {
    $script:calls.Add('edit')
    if ($script:editAvailable) { return @{ Stub = $true } }
    return $null
}
function Get-WeixinNativeSearchEditElement($Session) { return @{ Stub = $true } }
function Get-WeixinNativeSearchEditValue($Session, $Edit) { return [string]$script:searchBox }
function Get-WeixinNativeComposer($Session) {
    return @{ Id = [string]$script:composerId; Bounds = 'bounds-stub'; Text = [string]$script:composerText; Focused = $script:composerFocused }
}
function Test-WeixinNativeFocused($Session, [string]$RuntimeId) {
    $script:calls.Add('focusCheck')
    return $script:composerFocused
}
function Send-WeixinPostMessageClick($Hwnd, $ScreenX, $ScreenY) {
    $script:calls.Add('click')
    $script:composerId = [string]$script:composerIdAfterClick
    if ($script:fgLostAfterClick) { $script:fg = $false }
}
function Send-WeixinPostMessageText($Hwnd, $Text, $BeforeEachChar) {
    $chars = [string]$Text
    for ($i = 0; $i -lt $chars.Length; $i++) {
        if ($BeforeEachChar) { & $BeforeEachChar $i }
        $script:calls.Add('char')
        $script:typedChars++
        if ($script:routeFirstToComposer -and ($i -lt 2)) { $script:composerText += [string]$chars[$i] }
        elseif ($script:composerGetsZ) { $script:composerText += 'z' }
        elseif (-not ($script:dropLastChar -and ($i -eq ($chars.Length - 1)))) { $script:searchBox += [string]$chars[$i] }
        if ($script:searchBox.Length -gt 0) { $script:overlay = [int64]200 }
    }
}
function Send-WeixinPostMessageKey($Hwnd, $Vk, $ScanCode) {
    $script:calls.Add('backspace')
    $script:backspaces++
    if ($Vk -eq 0x08) { $script:composerText = $script:composerText.Substring(0, $script:composerText.Length - 1) }
}
function Get-WeixinWindowSnapshot($Hwnd, $Path, $Crop) {
    $script:snapshots++
    $script:calls.Add('snapshot')
    return @()
}
function Invoke-KimiVision($ImagePath, $ImageBytes, $SystemPrompt, $UserText, $ArtifactPrefix, $ProxyOnly, $RuntimeFriendStep) {
    $script:visions++
    $script:calls.Add('vision')
    return @{ items = @(@{ label = 'alex'; section = 'recent'; kind = 'friend' }) }
}

function Get-Code([string]$Raw) {
    if (-not $Raw.StartsWith('WXDRIVE|')) { return 'RAW' }
    $rest = $Raw.Substring(8)
    $idx = $rest.IndexOf('|')
    if ($idx -lt 0) { return 'RAW' }
    return $rest.Substring(0, $idx)
}
function Get-DriverMessage([string]$Raw) {
    if (-not $Raw.StartsWith('WXDRIVE|')) { return $Raw }
    $rest = $Raw.Substring(8)
    $idx = $rest.IndexOf('|')
    if ($idx -lt 0) { return '' }
    return $rest.Substring($idx + 1)
}

function Run([string]$case) {
    $script:calls = New-Object Collections.Generic.List[string]
    $script:overlay = [int64]0
    $script:searchBox = ''
    $script:composerId = 'c1'
    $script:composerIdAfterClick = 'c1'
    $script:composerText = ''
    $script:composerFocused = $true
    $script:fg = $true
    $script:editAvailable = $true
    $script:typedChars = 0
    $script:dropLastChar = $false
    $script:routeFirstToComposer = $false
    $script:composerGetsZ = $false
    $script:fgLostAfterClick = $false
    $script:searchBoxAfterClose = ''
    $script:snapshots = 0
    $script:visions = 0
    $script:backspaces = 0
    switch ($case) {
        'residualText' { $script:searchBox = 'old-query' }
        'residualPanelCleared' { $script:overlay = [int64]300; $script:searchBox = 'old-query' }
        'residualPanelSticky' { $script:overlay = [int64]300; $script:searchBox = 'old-query'; $script:searchBoxAfterClose = 'old-query' }
        'fgLostAfterClick' { $script:fgLostAfterClick = $true }
        'focusNotReady' { $script:editAvailable = $false }
        'partialLand' { $script:dropLastChar = $true }
        'leakCleared' { $script:routeFirstToComposer = $true }
        'leakKeptSeed' { $script:routeFirstToComposer = $true; $script:composerText = 'seed' }
        'leakKeptChanged' { $script:routeFirstToComposer = $true; $script:composerIdAfterClick = 'c2' }
        'leakKeptZ' { $script:composerGetsZ = $true; $script:dropLastChar = $true }
    }
    $code = 'OK'
    $message = ''
    $receipt = $null
    try { $receipt = Invoke-WeixinChatSearch -Query 'alex' -Type 'any' -Limit 10 }
    catch {
        $m = [string]$_.Exception.Message
        $code = Get-Code $m
        $message = Get-DriverMessage $m
    }
    $seq = ($script:calls | Where-Object { $_ -notin @('overlayScan','edit','char','focusCheck') }) -join '>'
    $focusBeforeBackspace = $true
    for ($i = 0; $i -lt $script:calls.Count; $i++) {
        if ($script:calls[$i] -eq 'backspace' -and ($i -eq 0 -or $script:calls[$i - 1] -ne 'focusCheck')) { $focusBeforeBackspace = $false }
    }
    return [ordered]@{
        code = $code
        query = $(if ($null -ne $receipt) { [string]$receipt.query } else { '' })
        items = $(if ($null -ne $receipt) { @($receipt.items).Count } else { 0 })
        sequence = $seq
        typed = $script:typedChars
        backspaces = $script:backspaces
        snapshots = $script:snapshots
        visions = $script:visions
        clicks = @($script:calls | Where-Object { $_ -eq 'click' }).Count
        closes = @($script:calls | Where-Object { $_ -eq 'close' }).Count
        composerLeft = [string]$script:composerText.Length
        focusBeforeBackspace = $focusBeforeBackspace
        msgResidual = ($message -like '*残留内容*')
        msgFocus = ($message -like '*未获得输入焦点*')
        msgSwitched = ($message -like '*不在前台*')
        msgCleared = ($message -like '*已清除漏入*')
        msgKept = ($message -like '*请人工核对*')
        msgCounts = (($message -like '*期望*') -and ($message -like '*实际*'))
    }
}
$result = @{}
foreach ($c in @('normal','residualText','residualPanelCleared','residualPanelSticky','fgLostAfterClick','focusNotReady','partialLand','leakCleared','leakKeptSeed','leakKeptChanged','leakKeptZ')) {
    $result[$c] = Run $c
}
ConvertTo-Json $result -Compress -Depth 4
`

test('Invoke-WeixinChatSearch verifies focus and the full query text before any capture', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(chatSearchHarness) as Record<string, Record<string, unknown>>

  const normal = result.normal as Record<string, unknown>
  assert.equal(normal.code, 'OK')
  assert.equal(normal.query, 'alex')
  assert.equal(normal.items, 1)
  assert.equal(normal.sequence, 'activate>layout>click>snapshot>vision>close')
  assert.equal(normal.typed, 4)
  assert.equal(normal.snapshots, 1)
  assert.equal(normal.visions, 1)

  const residualText = result.residualText as Record<string, unknown>
  assert.equal(residualText.code, 'UI_CHANGED')
  assert.equal(residualText.msgResidual, true)
  assert.equal(residualText.clicks, 0)
  assert.equal(residualText.typed, 0)
  assert.equal(residualText.sequence, 'activate>layout')

  const residualPanelCleared = result.residualPanelCleared as Record<string, unknown>
  assert.equal(residualPanelCleared.code, 'OK')
  assert.equal(residualPanelCleared.sequence, 'activate>layout>close>click>snapshot>vision>close')
  assert.equal(residualPanelCleared.closes, 2)

  const residualPanelSticky = result.residualPanelSticky as Record<string, unknown>
  assert.equal(residualPanelSticky.code, 'UI_CHANGED')
  assert.equal(residualPanelSticky.msgResidual, true)
  assert.equal(residualPanelSticky.closes, 1)
  assert.equal(residualPanelSticky.clicks, 0)
  assert.equal(residualPanelSticky.typed, 0)

  const fgLostAfterClick = result.fgLostAfterClick as Record<string, unknown>
  assert.equal(fgLostAfterClick.code, 'FOREGROUND_LOST')
  assert.equal(fgLostAfterClick.msgSwitched, true)
  assert.equal(fgLostAfterClick.typed, 0)
  assert.equal(fgLostAfterClick.snapshots, 0)
  assert.equal(fgLostAfterClick.visions, 0)

  const focusNotReady = result.focusNotReady as Record<string, unknown>
  assert.equal(focusNotReady.code, 'UI_CHANGED')
  assert.equal(focusNotReady.msgFocus, true)
  assert.equal(focusNotReady.msgSwitched, false)
  assert.equal(focusNotReady.typed, 0)

  const partialLand = result.partialLand as Record<string, unknown>
  assert.equal(partialLand.code, 'UI_CHANGED')
  assert.equal(partialLand.msgCounts, true)
  assert.equal(partialLand.typed, 4)
  assert.equal(partialLand.snapshots, 0)
  assert.equal(partialLand.visions, 0)
  assert.equal(partialLand.backspaces, 0)
  assert.equal(partialLand.composerLeft, '0')

  const leakCleared = result.leakCleared as Record<string, unknown>
  assert.equal(leakCleared.code, 'UI_CHANGED')
  assert.equal(leakCleared.msgCleared, true)
  assert.equal(leakCleared.backspaces, 2)
  assert.equal(leakCleared.composerLeft, '0')
  assert.equal(leakCleared.focusBeforeBackspace, true)
  assert.equal(leakCleared.snapshots, 0)
  assert.equal(leakCleared.visions, 0)

  const leakKeptSeed = result.leakKeptSeed as Record<string, unknown>
  assert.equal(leakKeptSeed.code, 'UI_CHANGED')
  assert.equal(leakKeptSeed.msgKept, true)
  assert.equal(leakKeptSeed.msgCleared, false)
  assert.equal(leakKeptSeed.backspaces, 0)
  assert.equal(leakKeptSeed.composerLeft, '6')

  const leakKeptChanged = result.leakKeptChanged as Record<string, unknown>
  assert.equal(leakKeptChanged.code, 'UI_CHANGED')
  assert.equal(leakKeptChanged.msgKept, true)
  assert.equal(leakKeptChanged.backspaces, 0)
  assert.equal(leakKeptChanged.composerLeft, '2')

  const leakKeptZ = result.leakKeptZ as Record<string, unknown>
  assert.equal(leakKeptZ.code, 'UI_CHANGED')
  assert.equal(leakKeptZ.msgKept, true)
  assert.equal(leakKeptZ.backspaces, 0)
  assert.equal(leakKeptZ.composerLeft, '4')
})

const ownDraftHarness = `
$ErrorActionPreference = 'Stop'
$ps1Dir = ${psString(ps1Dir)}
. (Join-Path $ps1Dir '_common.ps1')
. (Join-Path $ps1Dir 'native-messages.ps1')
. (Join-Path $ps1Dir 'native-session-search.ps1')
$ast = [Management.Automation.Language.Parser]::ParseFile(${psString(messageSendDriver)}, [ref]$null, [ref]$null)
foreach ($definition in $ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    . ([ScriptBlock]::Create($definition.Extent.Text))
}

$script:composerId = 'c1'
$script:composerText = ''
$script:composerFocused = $true
$script:backspaces = 0
$script:trimSurrogate = $false

function Start-Sleep($Milliseconds) {}
function Get-WeixinNativeComposer($Session) {
    return @{ Id = [string]$script:composerId; Bounds = 'bounds-stub'; Text = [string]$script:composerText; Focused = $script:composerFocused }
}
function Test-WeixinNativeFocused($Session, [string]$RuntimeId) { return $script:composerFocused }
function Send-WeixinPostMessageKey($Hwnd, $Vk, $ScanCode) {
    if ($Vk -eq 0x08) {
        $script:backspaces++
        if ($script:trimSurrogate -and ($script:composerText.Length -ge 2)) {
            $last = [int]$script:composerText[$script:composerText.Length - 1]
            if ($last -ge 0xDC00 -and $last -le 0xDFFF) {
                $script:composerText = $script:composerText.Substring(0, $script:composerText.Length - 2)
                return
            }
        }
        $script:composerText = $script:composerText.Substring(0, $script:composerText.Length - 1)
    }
}

function Run([string]$case) {
    $script:composerId = 'c1'
    $script:composerText = ''
    $script:composerFocused = $true
    $script:backspaces = 0
    $script:trimSurrogate = $false
    $ownText = 'hello world'
    $composerBefore = @{ Id = 'c1'; Bounds = 'bounds-stub'; Text = ''; Focused = $true }
    switch ($case) {
        'prefixCleared' { $script:composerText = 'hello wo' }
        'equalCleared' { $script:composerText = 'hello world' }
        'surrogateCleared' {
            $ownText = [string][char]0xD83D + [char]0xDE00 + 'ab'
            $script:composerText = $ownText
            $script:trimSurrogate = $true
        }
        'foreignText' { $script:composerText = 'zzz' }
        'idChanged' { $script:composerId = 'c2'; $script:composerText = 'hel' }
        'noFocus' { $script:composerText = 'hel'; $script:composerFocused = $false }
    }
    $result = Clear-WeixinOwnSendDraft @{ Handle = [int64]100; ProcessId = [uint32]42 } $composerBefore $ownText
    return [ordered]@{
        result = [string]$result
        backspaces = $script:backspaces
        left = [string]$script:composerText.Length
    }
}
$out = @{}
foreach ($c in @('prefixCleared','equalCleared','surrogateCleared','foreignText','idChanged','noFocus','emptyComposer')) { $out[$c] = Run $c }
ConvertTo-Json $out -Compress -Depth 4
`

test('Clear-WeixinOwnSendDraft removes only its own partial draft and never without focus', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(ownDraftHarness) as Record<string, Record<string, unknown>>
  assert.deepEqual(result.prefixCleared, { result: 'cleared', backspaces: 8, left: '0' })
  assert.deepEqual(result.equalCleared, { result: 'cleared', backspaces: 11, left: '0' })
  // U+1F600 是代理对（2 个 UTF-16 代码单元）：清掉 'a'、'b' 后，最后一次退格长度
  // 一次减 2（4→3→2→0），必须继续清到空而不是停住（kept）。
  assert.deepEqual(result.surrogateCleared, { result: 'cleared', backspaces: 3, left: '0' })
  assert.deepEqual(result.foreignText, { result: 'kept', backspaces: 0, left: '3' })
  assert.deepEqual(result.idChanged, { result: 'kept', backspaces: 0, left: '3' })
  assert.deepEqual(result.noFocus, { result: 'kept', backspaces: 0, left: '3' })
  assert.deepEqual(result.emptyComposer, { result: 'none', backspaces: 0, left: '0' })
})
