# Navigation-only probe: does Ctrl+F open the native search popover depending on where keyboard focus is?
# Phase A: current focus (expected: composer of the open test group). Phase B: focus moved with UIA SetFocus
# to another element of the same window, then Ctrl+F again. No typing into the composer, no send.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [ValidateSet('helper','group')][string]$Target = 'group'
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
if ($Target -eq 'group') { Set-P1TargetGroup }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext

function Get-P1FocusInfo {
    try {
        $f = [Windows.Automation.AutomationElement]::FocusedElement
        if ($null -eq $f) { return 'none' }
        return ('{0}/{1}/pid={2}' -f $f.Current.ClassName, $f.Current.ControlType.ProgrammaticName, $f.Current.ProcessId)
    } catch { return 'error' }
}
function Invoke-P1CtrlFProbe([string]$Phase) {
    $guard = { [WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $script:P1Main }
    Write-Output ('[{0}] before: fg_is_main={1} focus={2} overlay={3}' -f $Phase, (& $guard), (Get-P1FocusInfo), (Get-WeixinSearchOverlayHwnd))
    if (-not (& $guard)) { Write-Output ('[{0}] WeChat not in foreground; skip' -f $Phase); return }
    $t0 = Ts
    Send-WeixinKeyChord @('CTRL','F') $guard
    $found = [int64]0
    for ($i = 0; $i -lt 5 -and -not $found; $i++) {
        Start-Sleep -Milliseconds 150
        $found = Get-WeixinSearchOverlayHwnd
        Write-Output ('[{0}] poll {1}: overlay={2} fg_is_main={3} focus={4} t+{5}' -f $Phase, ($i + 1), $found, (& $guard), (Get-P1FocusInfo), ((Ts) - $t0))
    }
    if ($found) {
        $ok = $true
        try { Send-WeixinKeyChord @('ESC') $guard } catch { $ok = $false }
        Start-Sleep -Milliseconds 400
        Write-Output ('[{0}] popover opened; closed with ESC ok={1} overlay_after={2}' -f $Phase, $ok, (Get-WeixinSearchOverlayHwnd))
    } else { Write-Output ('[{0}] popover did NOT open within {1} ms' -f $Phase, ((Ts) - $t0)) }
}

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort'; exit 0 }
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$pid0 = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Write-Output ('before: foreground={0} main={1}' -f $fgBefore, $script:P1Main)
try {
    if (-not (Invoke-WeixinActivation $script:P1Main)) { Write-Output 'activation failed; stop'; }
    else {
        Start-Sleep -Milliseconds 300
        Invoke-P1CtrlFProbe 'A: current focus'
        # Phase B: move keyboard focus inside the same window without sending keys.
        $candidates = @(
            @{ Name = 'session_list'; Prop = ([Windows.Automation.AutomationElement]::AutomationIdProperty); Value = 'session_list' },
            @{ Name = 'chat_name_label'; Prop = ([Windows.Automation.AutomationElement]::ClassNameProperty); Value = 'mmui::XTextView' }
        )
        $moved = $false
        foreach ($c in $candidates) {
            if ($moved) { break }
            foreach ($e in @(Get-WeixinNativeElements $script:P1Main $c.Prop $c.Value)) {
                if ($moved) { break }
                $cur = $e.Current
                if ($cur.ProcessId -ne $pid0 -or $cur.IsOffscreen) { continue }
                if ($c.Name -eq 'chat_name_label' -and -not ([string]$cur.AutomationId).EndsWith('current_chat_name_label', [StringComparison]::Ordinal)) { continue }
                if ($c.Name -eq 'session_list' -and $cur.ClassName -cne 'mmui::XTableView') { continue }
                try { $e.SetFocus(); $moved = $true; Write-Output ('focus moved via UIA SetFocus to {0} ({1})' -f $c.Name, $cur.ClassName) } catch { Write-Output ('SetFocus {0} failed: {1}' -f $c.Name, $_.Exception.Message) }
            }
        }
        if ($moved) {
            Start-Sleep -Milliseconds 400
            if ([P1.Native]::GetForegroundWindow().ToInt64() -ne $script:P1Main) { [void](Invoke-WeixinActivation $script:P1Main) }
            Invoke-P1CtrlFProbe 'B: focus moved away'
        }
    }
} finally {
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex(); $mutex.Dispose()
}
