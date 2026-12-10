import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

// 微信 CLI 输入可靠性 Phase 2（R1-R3 适配 + 批次 A/B/C）的不占桌面测试：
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
$down = [WeixinProbeWin32]::UnicodeKey([uint16]0x4E2D, $false)
$up = [WeixinProbeWin32]::UnicodeKey([uint16]0x4E2D, $true)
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
  paste = @([WeixinProbeWin32]::PasteKeys() | ForEach-Object { $_.u.ki.wVk.ToString() + ':' + $_.u.ki.dwFlags })
} -Compress
`
  assert.deepEqual(runScript(script), {
    downType: 1,
    downVk: 0,
    downScan: 0x4e2d,
    downFlags: 4,
    downTime: 0,
    downExtra: 0,
    upType: 1,
    upVk: 0,
    upScan: 0x4e2d,
    upFlags: 6,
    paste: ['162:0', '86:0', '86:2', '162:2'],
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

// Set-WeixinNativeSearchText：SetValue 首选 + Unicode 按键后备。
const setSearchTextHarness = `
$ErrorActionPreference = 'Stop'
$ps1Dir = ${psString(ps1Dir)}
. (Join-Path $ps1Dir '_common.ps1')
. (Join-Path $ps1Dir 'native-messages.ps1')
. (Join-Path $ps1Dir 'native-session-search.ps1')

$script:searchBox = ''
$script:setValueMode = 'ok'
$script:setValueCalls = 0
$script:charsSent = 0
$script:fg = $true
$script:editAvailable = $true

function Start-Sleep($Milliseconds) {}
function Get-WeixinNativeSearchEditElement($Session) { return @{ Stub = $true } }
function Get-WeixinNativeSearchEditValue($Session, $Edit) { return [string]$script:searchBox }
function Get-WeixinNativeSearchEdit($Session) { if ($script:editAvailable) { return @{ Stub = $true } }; return $null }
function Test-WeixinForeground([int64]$Handle) { return $script:fg }
function Set-WeixinNativeSearchEditValue($Edit, [string]$Text) {
    $script:setValueCalls++
    if ($script:setValueMode -eq 'throw') { throw 'SETVALUE_FAILED' }
    if ($script:setValueMode -eq 'readonly') { return $false }
    if ($script:setValueMode -eq 'silent') { return $true }
    if ($script:setValueMode -eq 'wrong') { $script:searchBox = 'zzzz'; return $true }
    $script:searchBox = [string]$Text
    return $true
}
function Send-WeixinUnicodeChar($Char, $ForegroundGuard) {
    $script:charsSent++
    $script:searchBox += [string]$Char
    return 2
}

function Run([string]$case) {
    $script:searchBox = ''
    $script:setValueMode = 'ok'
    $script:setValueCalls = 0
    $script:charsSent = 0
    switch ($case) {
        'readonly' { $script:setValueMode = 'readonly' }
        'setValueThrows' { $script:setValueMode = 'throw' }
        'setValueSilent' { $script:setValueMode = 'silent' }
        'setValueWrong' { $script:setValueMode = 'wrong' }
    }
    $code = 'OK'
    $message = ''
    try { Set-WeixinNativeSearchText @{ Handle = [int64]100; ProcessId = [uint32]42 } 'alex' }
    catch {
        $m = [string]$_.Exception.Message
        if ($m.StartsWith('WXDRIVE|')) {
            $rest = $m.Substring(8)
            $idx = $rest.IndexOf('|')
            $code = $rest.Substring(0, $idx)
            $message = $rest.Substring($idx + 1)
        } else { $code = 'RAW' }
    }
    return [ordered]@{
        code = $code
        chars = $script:charsSent
        setValueCalls = $script:setValueCalls
        box = [string]$script:searchBox
        msgCounts = (($message -like '*期望*') -and ($message -like '*实际*'))
    }
}
$result = @{}
foreach ($c in @('setValueLands','readonly','setValueThrows','setValueSilent','setValueWrong')) { $result[$c] = Run $c }
ConvertTo-Json $result -Compress -Depth 4
`

test('Set-WeixinNativeSearchText prefers ValuePattern.SetValue and falls back to Unicode keys only when allowed', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(setSearchTextHarness) as Record<string, Record<string, unknown>>
  const lands = result.setValueLands as Record<string, unknown>
  assert.equal(lands.code, 'OK')
  assert.equal(lands.chars, 0)
  assert.equal(lands.setValueCalls, 1)
  assert.equal(lands.box, 'alex')

  const readonly = result.readonly as Record<string, unknown>
  assert.equal(readonly.code, 'OK')
  assert.equal(readonly.chars, 4)
  assert.equal(readonly.setValueCalls, 1)
  assert.equal(readonly.box, 'alex')

  const throws = result.setValueThrows as Record<string, unknown>
  assert.equal(throws.code, 'OK')
  assert.equal(throws.chars, 4)
  assert.equal(throws.box, 'alex')

  const silent = result.setValueSilent as Record<string, unknown>
  assert.equal(silent.code, 'OK')
  assert.equal(silent.chars, 4)
  assert.equal(silent.box, 'alex')

  const wrong = result.setValueWrong as Record<string, unknown>
  assert.equal(wrong.code, 'UI_CHANGED')
  assert.equal(wrong.chars, 0)
  assert.equal(wrong.msgCounts, true)
  assert.equal(wrong.box, 'zzzz')
})

// Open-WeixinNativeSearchTarget 流程（残留面板 → SetValue 写入 → 等列表加载完 → 采样 → 点击）。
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
$script:landChars = $true
$script:charsSent = 0
$script:closeFailed = $false
$script:chordGuardFail = $false
$script:fgFlipsAfterFirst = $false
$script:fgLostAfterClick = $false
$script:setValueMode = 'ok'
$script:setValueCalls = 0
$script:listComplete = $true
$script:listCompleteCalls = 0
$script:listCompleteReadyAt = 3
$script:resultCounts = @(7, 7)
$script:resultCallIndex = 0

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
    return @{ Stub = $true }
}
function Get-WeixinNativeSearchEditElement($Session) { return @{ Stub = $true } }
function Get-WeixinNativeSearchEditValue($Session, $Edit) { return [string]$script:searchBox }
function Set-WeixinNativeSearchEditValue($Edit, [string]$Text) {
    $script:setValueCalls++
    $script:calls.Add('setValue')
    if ($script:setValueMode -eq 'silent') { return $true }
    $script:searchBox = [string]$Text
    return $true
}
function Test-WeixinNativeSearchListComplete($Session, [int64]$Overlay) {
    # 只在返回真的那次记录标签：deadline 轮询在 Start-Sleep 被桩掉时会全速空转，
    # 逐次记录会让调用列表和序列字符串膨胀到不可用。
    $script:listCompleteCalls++
    if (-not $script:listComplete) { return $false }
    if ($script:listCompleteCalls -ge $script:listCompleteReadyAt) { $script:calls.Add('listWait'); return $true }
    return $false
}
function Get-WeixinNativeSearchResult($Session, [int64]$Overlay, [string]$TargetType, [switch]$VerifyGroupCandidate) {
    $script:calls.Add('result')
    $idx = [Math]::Min($script:resultCallIndex, $script:resultCounts.Count - 1)
    $count = $script:resultCounts[$idx]
    $script:resultCallIndex++
    return @{ Id = 'cand1'; Bounds = 'bounds-stub'; Count = $count }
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
    $script:landChars = $true
    $script:charsSent = 0
    $script:closeFailed = $false
    $script:chordGuardFail = $false
    $script:fgFlipsAfterFirst = $false
    $script:fgLostAfterClick = $false
    $script:setValueMode = 'ok'
    $script:setValueCalls = 0
    $script:listComplete = $true
    $script:listCompleteCalls = 0
    $script:listCompleteReadyAt = 3
    $script:resultCounts = @(7, 7)
    $script:resultCallIndex = 0
    switch ($case) {
        'panelLeftOpen' { $script:overlay = [int64]300 }
        'closeStuck' { $script:overlay = [int64]300; $script:closeFailed = $true }
        'chordGuardFail' { $script:chordGuardFail = $true }
        'noLand' { $script:setValueMode = 'silent'; $script:landChars = $false }
        'focusLostMid' { $script:setValueMode = 'silent'; $script:fgFlipsAfterFirst = $true }
        'listNeverComplete' { $script:listComplete = $false }
        'resultCountChanged' { $script:resultCounts = @(7, 8) }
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
    $seq = ($script:calls | Where-Object { $_ -notin @('overlayScan','edit','char') }) -join '>'
    return [ordered]@{
        code = $code
        identity = $(if ($null -ne $receipt) { [string]$receipt.Identity } else { '' })
        sequence = $seq
        chars = $script:charsSent
        setValueCalls = $script:setValueCalls
        listWaits = $script:listCompleteCalls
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
        msgIncomplete = ($message -like '*结果已完整加载*')
        msgUpdating = ($message -like '*仍在更新*')
    }
}
$result = @{}
foreach ($c in @('normal','panelLeftOpen','closeStuck','chordGuardFail','noLand','focusLostMid','listNeverComplete','resultCountChanged','fgLostAfterClick')) {
    $result[$c] = Run $c
}
ConvertTo-Json $result -Compress -Depth 4
`

test('Open-WeixinNativeSearchTarget writes via SetValue, waits for the list to load and checks foreground after the click', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(openSearchHarness) as Record<string, Record<string, unknown>>
  const normal = result.normal as Record<string, unknown>
  assert.equal(normal.code, 'OK')
  assert.equal(normal.identity, 'sess-1')
  assert.equal(normal.sequence, 'activate>chord:CTRL+F>setValue>listWait>result>result>click>title>session')
  assert.equal(normal.chars, 0)
  assert.equal(normal.setValueCalls, 1)
  assert.equal(normal.listWaits, 3)
  assert.equal(normal.closes, 0)
  assert.equal(normal.esc, 0)
  assert.equal(normal.singleOutput, true)

  assert.deepEqual(result.panelLeftOpen, {
    ...normal,
    sequence: 'activate>close>chord:CTRL+F>setValue>listWait>result>result>click>title>session',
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

  const listNeverComplete = result.listNeverComplete as Record<string, unknown>
  assert.equal(listNeverComplete.code, 'UI_CHANGED')
  assert.equal(listNeverComplete.msgIncomplete, true)
  assert.equal(listNeverComplete.results, 0)
  assert.equal(listNeverComplete.clicks, 0)
  assert.equal(listNeverComplete.chars, 0)

  const resultCountChanged = result.resultCountChanged as Record<string, unknown>
  assert.equal(resultCountChanged.code, 'UI_CHANGED')
  assert.equal(resultCountChanged.msgUpdating, true)
  assert.equal(resultCountChanged.results, 2)
  assert.equal(resultCountChanged.clicks, 0)
  assert.equal(resultCountChanged.chars, 0)

  const fgLostAfterClick = result.fgLostAfterClick as Record<string, unknown>
  assert.equal(fgLostAfterClick.code, 'FOREGROUND_LOST')
  assert.equal(fgLostAfterClick.msgSwitched, true)
  assert.equal(fgLostAfterClick.identity, '')
  assert.equal(fgLostAfterClick.titles, 0)
})

// Invoke-WeixinChatSearch 流程（残留 → 点击 → 焦点 → SetValue/后备 → 列表轮询 → 截图）。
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
$script:charsSent = 0
$script:queryLen = 4
$script:dropLastChar = $false
$script:routeFirstToComposer = $false
$script:composerGetsZ = $false
$script:fgLostAfterClick = $false
$script:searchBoxAfterClose = ''
$script:setValueMode = 'ok'
$script:setValueCalls = 0
$script:listComplete = $true
$script:listCompleteCalls = 0
$script:overlayScans = 0
$script:snapshots = 0
$script:visions = 0
$script:backspaces = 0
$script:searchBounds = [Windows.Rect]::new(300,90,160,40)

function Start-Sleep($Milliseconds) {}
function Resolve-WeixinMainWindowHwnd { return [int64]100 }
function Get-WindowIdentityByHwnd([int64]$Hwnd) {
    return @{ Hwnd = $Hwnd; ProcessId = [uint32]42; ClassName = 'Qt51514QWindowIcon'; Title = 'wx'; ProcessPath = 'C:\\apps\\Weixin.exe' }
}
function Test-WeixinMainIdentity($Identity, [int64]$MainHwnd) { return $true }
function Invoke-WeixinActivation([int64]$Hwnd) { $script:calls.Add('activate'); return $true }
function Assert-WeixinTwoColumnLayout([int64]$MainHwnd) { $script:calls.Add('layout') }
function Test-WeixinForeground([int64]$Handle) { return $script:fg }
function Get-WeixinSearchOverlayHwnd {
    $script:overlayScans++
    $script:calls.Add('overlayScan')
    return $script:overlay
}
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
function Get-WeixinNativeSearchEditElement($Session) {
    $edit = [pscustomobject]@{ Current = @{ BoundingRectangle = $script:searchBounds } }
    $edit | Add-Member -MemberType ScriptMethod -Name GetRuntimeId -Value { @(4,2) }
    return $edit
}
function Get-WeixinNativeElementIdAtPoint($X, $Y) {
    if (-not $script:searchCovered -and $script:searchBounds.Contains([Windows.Point]::new($X,$Y))) { return '4.2' }
}
function Get-WeixinNativeSearchEditValue($Session, $Edit) { return [string]$script:searchBox }
function Set-WeixinNativeSearchEditValue($Edit, [string]$Text) {
    $script:setValueCalls++
    $script:calls.Add('setValue')
    if ($script:setValueMode -eq 'silent') { return $true }
    if ($script:setValueMode -eq 'wrong') { $script:searchBox = 'zzzz'; $script:overlay = [int64]200; return $true }
    $script:searchBox = [string]$Text
    $script:overlay = [int64]200
    return $true
}
function Test-WeixinNativeSearchListComplete($Session, [int64]$Overlay) {
    # 只在返回真的一次记录标签：deadline 轮询在 Start-Sleep 被桩掉时会全速空转。
    $script:listCompleteCalls++
    if (-not $script:listComplete) { return $false }
    $script:calls.Add('listWait')
    return $true
}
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
    $script:editAvailable = $script:editAvailable -and $script:searchBounds.Contains([Windows.Point]::new($ScreenX,$ScreenY))
    if ($script:fgLostAfterClick) { $script:fg = $false }
}
function Send-WeixinUnicodeChar($Char, $ForegroundGuard) {
    $script:calls.Add('char')
    $i = $script:charsSent
    $script:charsSent++
    if ($script:routeFirstToComposer -and ($i -lt 2)) { $script:composerText += [string]$Char }
    elseif ($script:composerGetsZ) { $script:composerText += 'z' }
    elseif (-not ($script:dropLastChar -and ($i -eq ($script:queryLen - 1)))) { $script:searchBox += [string]$Char }
    if ($script:searchBox.Length -gt 0) { $script:overlay = [int64]200 }
    return 2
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
    $script:charsSent = 0
    $script:dropLastChar = $false
    $script:routeFirstToComposer = $false
    $script:composerGetsZ = $false
    $script:fgLostAfterClick = $false
    $script:searchBoxAfterClose = ''
    $script:setValueMode = 'ok'
    $script:setValueCalls = 0
    $script:listComplete = $true
    $script:listCompleteCalls = 0
    $script:overlayScans = 0
    $script:snapshots = 0
    $script:visions = 0
    $script:backspaces = 0
    $script:searchBounds = [Windows.Rect]::new(300,90,160,40)
    $script:searchCovered = $false
    switch ($case) {
        'coveredSearchBox' { $script:searchCovered = $true }
        'shiftedSearchBox' { $script:searchBounds = [Windows.Rect]::new(106,46,174,20) }
        'residualText' { $script:searchBox = 'old-query' }
        'residualPanelCleared' { $script:overlay = [int64]300; $script:searchBox = 'old-query' }
        'residualPanelSticky' { $script:overlay = [int64]300; $script:searchBox = 'old-query'; $script:searchBoxAfterClose = 'old-query' }
        'fgLostAfterClick' { $script:fgLostAfterClick = $true }
        'focusNotReady' { $script:editAvailable = $false }
        'partialLand' { $script:setValueMode = 'silent'; $script:dropLastChar = $true }
        'leakCleared' { $script:setValueMode = 'silent'; $script:routeFirstToComposer = $true }
        'leakKeptSeed' { $script:setValueMode = 'silent'; $script:routeFirstToComposer = $true; $script:composerText = 'seed' }
        'leakKeptChanged' { $script:setValueMode = 'silent'; $script:routeFirstToComposer = $true; $script:composerIdAfterClick = 'c2' }
        'leakKeptZ' { $script:setValueMode = 'silent'; $script:composerGetsZ = $true }
        'setValueWrong' { $script:setValueMode = 'wrong' }
        'listWaitTimeout' { $script:listComplete = $false }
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
    $seq = ($script:calls | Where-Object { $_ -notin @('overlayScan','edit','char','focusCheck','backspace') }) -join '>'
    $focusBeforeBackspace = $true
    for ($i = 0; $i -lt $script:calls.Count; $i++) {
        if ($script:calls[$i] -eq 'backspace' -and ($i -eq 0 -or $script:calls[$i - 1] -ne 'focusCheck')) { $focusBeforeBackspace = $false }
    }
    return [ordered]@{
        code = $code
        query = $(if ($null -ne $receipt) { [string]$receipt.query } else { '' })
        items = $(if ($null -ne $receipt) { @($receipt.items).Count } else { 0 })
        sequence = $seq
        chars = $script:charsSent
        setValueCalls = $script:setValueCalls
        listWaits = $script:listCompleteCalls
        overlayScans = $script:overlayScans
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
foreach ($c in @('normal','shiftedSearchBox','coveredSearchBox','residualText','residualPanelCleared','residualPanelSticky','fgLostAfterClick','focusNotReady','partialLand','leakCleared','leakKeptSeed','leakKeptChanged','leakKeptZ','setValueWrong','listWaitTimeout')) {
    $result[$c] = Run $c
}
ConvertTo-Json $result -Compress -Depth 4
`

test('Invoke-WeixinChatSearch writes via SetValue, waits for the list, closes the panel on failure', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(chatSearchHarness) as Record<string, Record<string, unknown>>

  const normal = result.normal as Record<string, unknown>
  assert.equal(normal.code, 'OK')
  assert.equal(normal.query, 'alex')
  assert.equal(normal.items, 1)
  assert.equal(normal.sequence, 'activate>layout>click>setValue>listWait>snapshot>vision>close')
  assert.equal(normal.chars, 0)
  assert.equal(normal.setValueCalls, 1)
  assert.equal(normal.snapshots, 1)
  assert.equal(normal.visions, 1)
  assert.equal(normal.closes, 1)
  // 成功路径的枚举 = 入口残留处置 1 次 + 面板等待 1 次；Close 之后 finally 被
  // $panelClosed 跳过，不再出现第二次枚举（旧实现这里是 3）。
  assert.equal(normal.overlayScans, 2)

  // 微信 4.2.1.10 真机复现的搜索框几何。只有点击实际编辑器后才会取得焦点。
  const shiftedSearchBox = result.shiftedSearchBox
  assert.ok(shiftedSearchBox)
  assert.equal(shiftedSearchBox.code, 'OK', 'a shifted native search editor must still be found')
  assert.equal(shiftedSearchBox.setValueCalls, 1)
  const coveredSearchBox = result.coveredSearchBox
  assert.ok(coveredSearchBox)
  assert.equal(coveredSearchBox.code, 'UI_CHANGED')
  assert.equal(coveredSearchBox.clicks, 0)
  assert.equal(coveredSearchBox.setValueCalls, 0)

  const residualText = result.residualText as Record<string, unknown>
  assert.equal(residualText.code, 'UI_CHANGED')
  assert.equal(residualText.msgResidual, true)
  assert.equal(residualText.clicks, 0)
  assert.equal(residualText.chars, 0)
  assert.equal(residualText.sequence, 'activate>layout')
  // 入口残留处置（Reset）的 1 次枚举；点击尚未发生
  assert.equal(residualText.overlayScans, 1)

  const residualPanelCleared = result.residualPanelCleared as Record<string, unknown>
  assert.equal(residualPanelCleared.code, 'OK')
  assert.equal(residualPanelCleared.sequence, 'activate>layout>close>click>setValue>listWait>snapshot>vision>close')
  assert.equal(residualPanelCleared.closes, 2)

  const residualPanelSticky = result.residualPanelSticky as Record<string, unknown>
  assert.equal(residualPanelSticky.code, 'UI_CHANGED')
  assert.equal(residualPanelSticky.msgResidual, true)
  assert.equal(residualPanelSticky.closes, 1)
  assert.equal(residualPanelSticky.clicks, 0)
  assert.equal(residualPanelSticky.chars, 0)

  const fgLostAfterClick = result.fgLostAfterClick as Record<string, unknown>
  assert.equal(fgLostAfterClick.code, 'FOREGROUND_LOST')
  assert.equal(fgLostAfterClick.msgSwitched, true)
  assert.equal(fgLostAfterClick.chars, 0)
  assert.equal(fgLostAfterClick.snapshots, 0)
  assert.equal(fgLostAfterClick.visions, 0)
  assert.equal(fgLostAfterClick.closes, 0)
  // 输入前失败：入口残留处置 1 次 + finally 1 次，等待循环没跑
  assert.equal(fgLostAfterClick.overlayScans, 2)

  const focusNotReady = result.focusNotReady as Record<string, unknown>
  assert.equal(focusNotReady.code, 'UI_CHANGED')
  assert.equal(focusNotReady.msgFocus, true)
  assert.equal(focusNotReady.msgSwitched, false)
  assert.equal(focusNotReady.chars, 0)

  const partialLand = result.partialLand as Record<string, unknown>
  assert.equal(partialLand.code, 'UI_CHANGED')
  assert.equal(partialLand.msgCounts, true)
  assert.equal(partialLand.msgCleared, false)
  assert.equal(partialLand.msgKept, false)
  assert.equal(partialLand.chars, 4)
  assert.equal(partialLand.backspaces, 0)
  assert.equal(partialLand.snapshots, 0)
  assert.equal(partialLand.visions, 0)
  assert.equal(partialLand.closes, 1)
  assert.equal(partialLand.composerLeft, '0')
  // 输入失败在等待循环之前抛出：入口残留处置 1 次 + finally 1 次（关面板）
  assert.equal(partialLand.overlayScans, 2)

  const leakCleared = result.leakCleared as Record<string, unknown>
  assert.equal(leakCleared.code, 'UI_CHANGED')
  assert.equal(leakCleared.msgCleared, true)
  assert.equal(leakCleared.backspaces, 2)
  assert.equal(leakCleared.composerLeft, '0')
  assert.equal(leakCleared.focusBeforeBackspace, true)
  assert.equal(leakCleared.snapshots, 0)
  assert.equal(leakCleared.visions, 0)
  assert.equal(leakCleared.closes, 1)
  assert.equal(leakCleared.overlayScans, 2)

  const leakKeptSeed = result.leakKeptSeed as Record<string, unknown>
  assert.equal(leakKeptSeed.code, 'UI_CHANGED')
  assert.equal(leakKeptSeed.msgKept, true)
  assert.equal(leakKeptSeed.msgCleared, false)
  assert.equal(leakKeptSeed.backspaces, 0)
  assert.equal(leakKeptSeed.composerLeft, '6')
  assert.equal(leakKeptSeed.closes, 1)

  const leakKeptChanged = result.leakKeptChanged as Record<string, unknown>
  assert.equal(leakKeptChanged.code, 'UI_CHANGED')
  assert.equal(leakKeptChanged.msgKept, true)
  assert.equal(leakKeptChanged.backspaces, 0)
  assert.equal(leakKeptChanged.composerLeft, '2')
  assert.equal(leakKeptChanged.closes, 1)

  const leakKeptZ = result.leakKeptZ as Record<string, unknown>
  assert.equal(leakKeptZ.code, 'UI_CHANGED')
  assert.equal(leakKeptZ.msgKept, true)
  assert.equal(leakKeptZ.backspaces, 0)
  assert.equal(leakKeptZ.composerLeft, '4')
  assert.equal(leakKeptZ.closes, 0)

  const setValueWrong = result.setValueWrong as Record<string, unknown>
  assert.equal(setValueWrong.code, 'UI_CHANGED')
  assert.equal(setValueWrong.msgCounts, true)
  assert.equal(setValueWrong.chars, 0)
  assert.equal(setValueWrong.snapshots, 0)
  assert.equal(setValueWrong.visions, 0)
  assert.equal(setValueWrong.closes, 1)
  assert.equal(setValueWrong.overlayScans, 2)

  const listWaitTimeout = result.listWaitTimeout as Record<string, unknown>
  assert.equal(listWaitTimeout.code, 'OK')
  assert.equal(listWaitTimeout.items, 1)
  assert.equal(listWaitTimeout.snapshots, 1)
  assert.equal(listWaitTimeout.visions, 1)
  assert.equal(listWaitTimeout.closes, 1)
  assert.equal(listWaitTimeout.sequence, 'activate>layout>click>setValue>snapshot>vision>close')
  assert.equal(Number(listWaitTimeout.listWaits) >= 10, true)
  // 成功路径（含列表超时继续截图）：入口残留处置 1 次 + 面板等待 1 次，Close 之后不再枚举
  assert.equal(listWaitTimeout.overlayScans, 2)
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
function Get-WeixinSendComposer($Session) { return (Get-WeixinNativeComposer $Session) }
function Test-WeixinNativeFocused($Session, [string]$RuntimeId) { return $script:composerFocused }
function Send-WeixinPostMessageKey($Hwnd, $Vk, $ScanCode) {
    if ($Vk -eq 0x08) {
        $script:backspaces++
        if ($script:case -eq 'textReplacedDuringCleanup') {
            $script:composerText = 'zzz'
            return
        }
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
    $script:case = $case
    $ownText = 'hello world'
    $composerBefore = @{ Id = 'c1'; Bounds = 'bounds-stub'; Text = ''; Focused = $true }
    switch ($case) {
        'prefixCleared' { $script:composerText = 'hello wo' }
        'equalCleared' { $script:composerText = 'hello world' }
        'surrogateCleared' {
            $script:case = $case
    $ownText = [string][char]0xD83D + [char]0xDE00 + 'ab'
            $script:composerText = $ownText
            $script:trimSurrogate = $true
        }
        'textReplacedDuringCleanup' { $script:composerText = 'hello wo' }
        'changedBeforeFirstBackspace' { $script:composerText = 'hell' }
        'foreignText' { $script:composerText = 'zzz' }
        'idChanged' { $script:composerId = 'c2'; $script:composerText = 'hel' }
        'noFocus' { $script:composerText = 'hel'; $script:composerFocused = $false }
    }
    $composerBefore.Text = $script:composerText
    if ($case -eq 'changedBeforeFirstBackspace') { $composerBefore.Text = 'hello' }
    $result = try {
        Clear-WeixinOwnSendDraft @{ Handle = [int64]100; ProcessId = [uint32]42 } $composerBefore $ownText
    } catch {
        if ($_.Exception.Message -notlike 'WXDRIVE|UI_CHANGED|*') { throw }
        $false
    }
    return [ordered]@{
        result = [string]$result
        backspaces = $script:backspaces
        left = [string]$script:composerText.Length
    }
}
$out = @{}
foreach ($c in @('prefixCleared','equalCleared','surrogateCleared','foreignText','idChanged','noFocus','emptyComposer','textReplacedDuringCleanup','changedBeforeFirstBackspace')) { $out[$c] = Run $c }
ConvertTo-Json $out -Compress -Depth 4
`

test('Clear-WeixinOwnSendDraft removes only its own partial draft and never without focus', { skip: process.platform !== 'win32' }, () => {
  const result = runScript(ownDraftHarness) as Record<string, Record<string, unknown>>
  assert.deepEqual(result.prefixCleared, { result: 'True', backspaces: 8, left: '0' })
  assert.deepEqual(result.equalCleared, { result: 'True', backspaces: 11, left: '0' })
  // U+1F600 是代理对（2 个 UTF-16 代码单元）：清掉 'a'、'b' 后，最后一次退格长度
  // 一次减 2（4→3→2→0），必须继续清到空而不是停住（kept）。
  assert.deepEqual(result.surrogateCleared, { result: 'True', backspaces: 3, left: '0' })
  assert.deepEqual(result.foreignText, { result: 'False', backspaces: 0, left: '3' })
  assert.deepEqual(result.idChanged, { result: 'False', backspaces: 0, left: '3' })
  assert.deepEqual(result.noFocus, { result: 'False', backspaces: 0, left: '3' })
  assert.deepEqual(result.emptyComposer, { result: 'True', backspaces: 0, left: '0' })
  assert.deepEqual(result.textReplacedDuringCleanup, { result: 'False', backspaces: 1, left: '3' })
  assert.deepEqual(result.changedBeforeFirstBackspace, { result: 'False', backspaces: 0, left: '4' })
})

// Test-WeixinNativeSearchListComplete：完成分组出现且子项数与上一次轮询相同才算加载完。
const listCompleteHarness = `
$ErrorActionPreference = 'Stop'
[void](Add-Type -AssemblyName UIAutomationClient)
[void](Add-Type -AssemblyName UIAutomationTypes)
$ps1Dir = ${psString(ps1Dir)}
. (Join-Path $ps1Dir '_common.ps1')
. (Join-Path $ps1Dir 'native-messages.ps1')
. (Join-Path $ps1Dir 'native-session-search.ps1')

$script:WeixinSearchListLastCount = -1
$script:listRows = @()

function Start-Sleep($Milliseconds) {}
function Get-WeixinNativeList($Session, $Id, $Class) {
    return [pscustomobject]@{} | Add-Member -MemberType ScriptMethod -Name FindAll -Value { @($script:listRows) } -PassThru
}

function RunStep([int]$RowCount, [bool]$WithSection) {
    $script:listRows = @()
    if ($WithSection) { $script:listRows += , @{ Current = @{ ProcessId = 42; ClassName = 'mmui::XTableCell'; Name = '聊天记录' } } }
    for ($i = 1; $i -lt $RowCount; $i++) {
        $script:listRows += , @{ Current = @{ ProcessId = 42; ClassName = 'mmui::XTableCell'; Name = 'row' + $i } }
    }
    return [bool](Test-WeixinNativeSearchListComplete @{ Handle = [int64]100; ProcessId = [uint32]42 } 200)
}

$script:WeixinSearchListLastCount = -1
$first = RunStep 5 $true
$stable = RunStep 5 $true
$script:WeixinSearchListLastCount = -1
$growing1 = RunStep 2 $true
$growing2 = RunStep 3 $true
$growing3 = RunStep 3 $true
$script:WeixinSearchListLastCount = -1
$noSection1 = RunStep 3 $false
$noSection2 = RunStep 3 $false
ConvertTo-Json @{
    firstCall = $first
    stableWithSection = $stable
    growing1 = $growing1
    growing2 = $growing2
    growing3 = $growing3
    noSectionStable1 = $noSection1
    noSectionStable2 = $noSection2
} -Compress
`

test('search list completion needs the section marker and a stable child count across polls', { skip: process.platform !== 'win32' }, () => {
  assert.deepEqual(runScript(listCompleteHarness), {
    firstCall: false,
    stableWithSection: true,
    growing1: false,
    growing2: false,
    growing3: true,
    noSectionStable1: false,
    noSectionStable2: false,
  })
})
