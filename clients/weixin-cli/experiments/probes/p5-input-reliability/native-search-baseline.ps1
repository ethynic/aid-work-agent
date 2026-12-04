# Navigation-only run through the PRODUCTION native-search function (no composer typing, no send).
# With -Fault, one realistic disturbance is replayed at a time. Every fault names its business source.
# ASCII only; Chinese literals are built from code points in p1-lib.ps1.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [int]$Runs = 1,
    [int]$MinIdleMs = 1500,   # the machine must have been quiet this long, or WeChat is not brought to the front
    [string]$TargetType = 'other',
    [ValidateSet('helper','hani','wayne')][string]$Target = 'helper',
    [ValidateSet('none','stale_popover','context_menu','partial_unicode','setvalue_wrong','setvalue_throws','clipboard_held_input','clipboard_hijack','clipboard_held','focus_steal_chord','focus_steal_after_click')]
    [string]$Fault = 'none',
    [string]$ReceiverScript,
    [string]$WorkDir = (Join-Path $env:TEMP 'aid-weixin-p1')
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
if ($Target -eq 'hani') { Set-P1TargetHani; $TargetType = 'group' }
if ($Target -eq 'wayne') { $script:P1Target = [string]::Join('', @('W','a','y','n','e','L','u')); $TargetType = 'friend' }   # the private chat the user named for the Phase 3 send test (2026-12-04)
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
# clipboard_held_input keeps the clipboard open across the search-word input. The two Ctrl+V faults belong to the
# paste path production no longer has: they are kept to show that a run with the new code no longer meets them.
# 'partial_unicode' is the same disturbance on the key fallback: SetValue reports success and writes nothing, then the
# last character of the target name is not delivered. 'setvalue_wrong' / 'setvalue_throws': SetValue writes one
# character less / throws. clipboard_held_input keeps the clipboard open around the SetValue call.
$faultName = if ($Fault -eq 'partial_unicode') { 'fallback_partial' }
    elseif ($Fault -cin @('setvalue_wrong','setvalue_throws','clipboard_held_input','clipboard_hijack','clipboard_held')) { $Fault }
    else { 'none' }
Set-P1Fault $faultName

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$receiver = $null
$stealMoment = if ($Fault -eq 'focus_steal_chord') { 'before_chord_ctrl_f' } else { 'after_overlay_click' }
function Start-RunReceiver {
    if (-not (Test-Path -LiteralPath $WorkDir)) { New-Item -ItemType Directory -Path $WorkDir | Out-Null }
    $script:RunReceiver = Start-P1Receiver $ReceiverScript $WorkDir
    Set-P1FocusStealFault $script:RunReceiver $stealMoment
}
if ($Fault -like 'focus_steal*') {
    if (-not $ReceiverScript) { Write-Output 'focus-steal faults need -ReceiverScript <fixtures\key-receiver.ps1>'; exit 1 }
    Start-RunReceiver
    $receiver = $script:RunReceiver
    Write-Output ('receiver fixture started: pid={0} thief_hwnd={1}' -f $receiver.Process.Id, $receiver.B)
}
# Production no longer writes the clipboard in the search flow: it is saved and restored only for the Ctrl+V faults,
# so an ordinary run does not put the user's clipboard text into the clipboard history a second time.
$clip = if ($Fault -cin @('clipboard_held','clipboard_hijack')) { Save-P1ClipboardText } else { [pscustomobject]@{ seq = [P1.Native]::GetClipboardSequenceNumber(); had_text = $false } }
Write-Output ('before: foreground={0} main={1} clipboard_seq={2} had_text={3} idle_ms={4}' -f $fgBefore, $script:P1Main, $clip.seq, $clip.had_text, (Get-P1IdleMs))
try {
    for ($i = 1; $i -le $Runs; $i++) {
        $t0 = Ts
        $session = $null
        $code = 'OK'
        $precondition = '-'
        $classesBefore = @(); $classesAfter = @()
        $script:P1FaultFired = $false
        $script:P1UnicodeSeen = 0   # Unicode key characters are counted per run
        $rxIndex = 0
        if ($receiver) { $rxIndex = (Get-P1ReceiverKeySummary $receiver 0).Lines }
        if ($Fault -eq 'stale_popover') {
            # Business source: the user, or an earlier failed run, left the search panel open.
            $null = Invoke-WeixinActivation $script:P1Main
            Send-WeixinKeyChord @('CTRL','F') { [WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $script:P1Main }
            $stale = 0
            for ($p = 0; $p -lt 8 -and -not $stale; $p++) { Start-Sleep -Milliseconds 150; $stale = Get-WeixinSearchOverlayHwnd }
            $precondition = 'stale_panel_open={0}' -f ($stale -ne 0)
        }
        if ($Fault -eq 'context_menu') {
            # Business source: a context menu is open in WeChat (user right-click, or another automation).
            $null = Invoke-WeixinActivation $script:P1Main
            $classesBefore = Get-P1WeixinWindowClasses $script:P1Pid
            $nav = @{ Handle = $script:P1Main; ProcessId = $script:P1Pid; Title = $script:P1Target }
            $list = Get-WeixinNativeList $nav 'session_list' 'mmui::XTableView'
            $sel = $null; $item = $null
            if ($list.TryGetCurrentPattern([Windows.Automation.SelectionPattern]::Pattern, [ref]$sel)) { $item = @($sel.Current.GetSelection()) | Select-Object -First 1 }
            if (-not $item) { $precondition = 'context_menu=no selected session cell' }
            else {
                $b = $item.Current.BoundingRectangle
                Send-P1PostMessageRightClick -Hwnd $script:P1Main -ScreenX ([int]($b.Left + $b.Width/2)) -ScreenY ([int]($b.Top + $b.Height/2))
                Start-Sleep -Milliseconds 800
                $classesAfter = Get-P1WeixinWindowClasses $script:P1Pid
                $new = @($classesAfter | Where-Object { $classesBefore -notcontains $_ })
                $precondition = 'context_menu_new_windows={0}' -f $(if ($new.Count) { $new -join '|' } else { 'none' })
            }
        }
        try { $session = Open-WeixinNativeSearchTarget -TargetName $script:P1Target -TargetType $TargetType }
        catch { $code = Convert-P1ToDriverResult ([string]$_.Exception.Message) }
        Write-Output ('run {0}: fault={1} precondition={2} result={3} total_ms={4} fault_fired={5} overlay_after={6} fg_is_main={7}' -f `
            $i, $Fault, $precondition, $code, ((Ts) - $t0), $script:P1FaultFired, (Get-WeixinSearchOverlayHwnd), ([P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main))
        Write-Output ('  search edit after: {0}' -f (Get-P1SearchEditState $script:P1Main))
        if ($session) {
            try { Assert-WeixinNativeSelectedSession $session; Write-Output '  selected_session=VERIFIED' }
            catch { Write-Output ('  selected_session=ERROR {0}' -f $_.Exception.Message) }
            $composer = @(Get-WeixinNativeElements $session.Handle ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
                Where-Object { $_.Current.ProcessId -eq $session.ProcessId -and $_.Current.ClassName -ceq 'mmui::ChatInputField' })
            Write-Output ('  composer count={0}' -f $composer.Count)
            foreach ($c in $composer) {
                $cur = $c.Current
                $v = $null
                $hasValue = $c.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)
                $len = -1
                if ($hasValue) { $len = ([string]$v.Current.Value).Length }
                Write-Output ('    offscreen={0} focused={1} value_pattern={2} value_len={3}' -f $cur.IsOffscreen, $cur.HasKeyboardFocus, $hasValue, $len)
            }
        }
        if ($Fault -eq 'stale_popover') {
            $ov = Get-WeixinSearchOverlayHwnd
            if ($ov -and (Test-P1ForegroundIsWeixin)) { Close-WeixinSearchOverlay $ov }
            elseif ($ov) { Write-Output '  stale panel NOT closed: WeChat is not in front' }
            Start-Sleep -Milliseconds 400
            Write-Output ('  stale panel closed afterwards: {0}' -f ((Get-WeixinSearchOverlayHwnd) -eq 0))
        }
        if ($Fault -eq 'context_menu') {
            # Close the menu again: ESC, only while a WeChat window is in front.
            $fgId = Get-WindowIdentityByHwnd ([P1.Native]::GetForegroundWindow().ToInt64())
            if ($null -ne $fgId -and $fgId.ProcessId -eq $script:P1Pid) {
                Send-WeixinKeyChord @('ESC') { (Get-WindowIdentityByHwnd ([WeixinProbeWin32]::GetForegroundWindow().ToInt64())).ProcessId -eq $script:P1Pid }
                Start-Sleep -Milliseconds 500
            }
            $classesEnd = Get-P1WeixinWindowClasses $script:P1Pid
            Write-Output ('  menu closed afterwards: {0}' -f (@($classesEnd | Where-Object { $classesBefore -notcontains $_ }).Count -eq 0))
        }
        if ($receiver) {
            Stop-P1Receiver $receiver
            Write-Output ('  receiver window received: {0}' -f (Get-P1ReceiverKeySummary $receiver $rxIndex).Text)
            $null = Invoke-WeixinActivation $script:P1Main
            if ($i -lt $Runs) { Start-RunReceiver; $receiver = $script:RunReceiver }
        }
    }
} finally {
    Stop-P1Receiver $script:P1LastReceiver   # whatever went wrong, no fixture window is left on the desktop
    Restore-P1ClipboardText
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
