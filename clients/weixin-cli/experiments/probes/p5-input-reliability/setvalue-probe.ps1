# Feasibility of UIA ValuePattern.SetValue on the real WeChat search box (the implementation the input guide
# prefers over key injection when the control supports it). Opens the search panel with the production chord,
# sets the target name through ValuePattern instead of typing, reads the value back, and checks whether the
# result list reacted (the production result reader must find the exact candidate). No clipboard, no click on
# any candidate, nothing typed, nothing sent. Names and message text are never printed (lengths only).
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [int]$Runs = 1,
    [int]$MinIdleMs = 1500,   # the machine must have been quiet this long, or WeChat is not brought to the front
    [ValidateSet('helper','group')][string]$Target = 'group'
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
$TargetType = 'other'
if ($Target -eq 'group') { Set-P1TargetGroup; $TargetType = 'group' }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
Install-P1SearchWrappers
# Value lengths of the chat composer(s) under the main window (shows that nothing leaked into the open chat).
function Get-P1SVComposerLengths([int64]$MainHwnd) {
    $items = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
        Where-Object { $_.Current.ProcessId -eq $script:P1Pid -and $_.Current.ClassName -ceq 'mmui::ChatInputField' })
    $lens = foreach ($e in $items) { $v = $null; if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { ([string]$v.Current.Value).Length } else { -1 } }
    return ('count={0} lens={1}' -f $items.Count, (@($lens) -join ','))
}
# The production close has a global ESC fallback: run it only while a WeChat window is still in front.
function Close-P1SVPanel([int64]$Overlay) {
    if ($Overlay -and (Test-P1ForegroundIsWeixin)) { Close-WeixinSearchOverlay $Overlay }
    elseif ($Overlay) { Write-Output '  close skipped: WeChat is not in front; the panel is left to the cleanup step' }
}

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
$session = @{ Handle = $script:P1Main; ProcessId = $script:P1Pid; Title = $script:P1Target }
try {
    for ($run = 1; $run -le $Runs; $run++) {
        $t0 = Ts
        Write-Output ('=== run {0}: fg_is_main={1} overlay={2} idle_ms={3} ===' -f $run, ([P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main), (Get-WeixinSearchOverlayHwnd), (Get-P1IdleMs))
        if ((Get-WeixinSearchOverlayHwnd) -ne 0) { Write-Output '  SKIPPED: a search panel is already open; left untouched'; continue }
        $null = Invoke-WeixinActivation $script:P1Main
        Send-WeixinKeyChord -Keys @('CTRL','F') -ForegroundGuard { [P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main }
        $ov = 0
        for ($p = 0; $p -lt 20 -and -not $ov; $p++) { Start-Sleep -Milliseconds 150; $ov = Get-WeixinSearchOverlayHwnd }
        if (-not $ov) { Write-Output '  ABORT: the search panel did not open'; continue }
        $edit = $null
        for ($p = 0; $p -lt 20 -and $null -eq $edit; $p++) { $edit = Get-WeixinNativeSearchEdit $session; if ($null -eq $edit) { Start-Sleep -Milliseconds 100 } }
        if ($null -eq $edit) { Write-Output '  ABORT: the search box is not focused; nothing set'; Close-P1SVPanel $ov; continue }
        $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$ov)
        Write-Output ('  panel open t+{0} ms: uia_class={1} value_len_before={2}' -f ((Ts) - $t0), $root.Current.ClassName, ([string]$edit.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value).Length)
        $value = $edit.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern)
        Write-Output ('  value pattern: readonly={0} enabled={1}' -f $value.Current.IsReadOnly, $edit.Current.IsEnabled)
        $t1 = Ts
        $failure = $null
        try { $value.SetValue($script:P1Target) } catch { $failure = $_.Exception.Message }
        Write-Output ('  SetValue returned in {0} ms error={1}' -f ((Ts) - $t1), $(if ($failure) { $failure } else { 'none' }))
        $landed = $false; $landMs = -1
        for ($p = 0; $p -lt 50 -and -not $landed; $p++) {
            $cur = [string]$edit.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value
            if ($cur -ceq $script:P1Target) { $landed = $true; $landMs = ((Ts) - $t1) } else { Start-Sleep -Milliseconds 100 }
        }
        Write-Output ('  read-back equals target={0} after {1} ms' -f $landed, $landMs)
        # Did the result list react to a programmatic value change? The production reader throws when it did not.
        $outcome = 'not tested (value did not land)'
        if ($landed) {
            $outcome = 'no decision'
            for ($p = 0; $p -lt 6; $p++) {
                Start-Sleep -Milliseconds 500
                try { $null = Get-WeixinNativeSearchResult $session $ov $TargetType; $outcome = ('result list shows the exact candidate t+{0} ms after SetValue' -f ((Ts) - $t1)); break }
                catch { $outcome = 'result reader: ' + ($_.Exception.Message -replace '^WXDRIVE\|', '') }
            }
        }
        Write-Output ('  {0}' -f $outcome)
        Assert-P1NoForeignInput
        Close-P1SVPanel $ov
        Start-Sleep -Milliseconds 400
        $after = Get-P1SearchEditState $script:P1Main
        Write-Output ('  after close: overlay={0} search_edit {1} composer {2} total_ms={3}' -f (Get-WeixinSearchOverlayHwnd), $after, (Get-P1SVComposerLengths $script:P1Main), ((Ts) - $t0))
    }
} finally {
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
