param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference='Stop'
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class WeComWin32 {
    public static uint GetWindowThreadProcessId(IntPtr hwnd, ref uint pid) { pid=7; return 11; }
    public static bool OldMenuVisible, ResultVisible;
    public static bool IsWindowVisible(IntPtr hwnd) { return hwnd.ToInt64() == 301 ? OldMenuVisible : hwnd.ToInt64() == 202 && ResultVisible; }
    public static IntPtr GetForegroundWindow() { return (IntPtr)WeComSearchFocusWin32.Front; }
}
public static class WeComSearchFocusWin32 {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
        public uint cbSize, flags;
        public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
        public RECT rcCaret;
    }
    public static IntPtr Focus, Caret;
    public static int X, Y, Height, ScreenX, ScreenY, ForeignOwner, Front = 101;
    public static bool GetGUIThreadInfo(uint thread, ref GUITHREADINFO info) {
        info.hwndActive=(IntPtr)101; info.hwndFocus=Focus; info.hwndCaret=Caret;
        info.rcCaret.Left=X; info.rcCaret.Right=X+1;
        info.rcCaret.Top=Y; info.rcCaret.Bottom=Y+Height;
        return true;
    }
    public static IntPtr GetAncestor(IntPtr hwnd, uint flags) {
        return hwnd == IntPtr.Zero || hwnd.ToInt64() == ForeignOwner ? IntPtr.Zero : (IntPtr)101;
    }
    public static bool ClientToScreen(IntPtr hwnd, ref POINT point) {
        point.X += ScreenX; point.Y += ScreenY; return true;
    }
}
public static class WeComForegroundInput {
    public static List<string> Actions = new List<string>();
    public static bool SearchPosted, SearchCleared;
    public static ushort RejectedKey;
    public static bool KeyPress(IntPtr target, ushort vk, bool control, IntPtr expectedFocus) {
        if (target != (IntPtr)101 || expectedFocus != target) {
            throw new InvalidOperationException("expected foreground keys guarded by the original main HWND");
        }
        if (target != (IntPtr)WeComSearchFocusWin32.Front || target != WeComSearchFocusWin32.Focus || vk == RejectedKey) return false;
        if (vk == 0x46 && control) {
            Actions.Add("foreground-focus");
            SearchPosted = true;
            WeComSearchFocusWin32.Caret = target;
        } else if (vk == 0x41 && control) {
            Actions.Add("foreground-select");
        } else if (vk == 0x2e && !control && Actions[Actions.Count - 1] == "foreground-select") {
            Actions.Add("foreground-delete");
            SearchCleared = true;
        } else throw new InvalidOperationException("unexpected foreground search key or order");
        return true;
    }
}
'@
function Assert-True($Value,[string]$Why) { if (-not $Value) { throw $Why } }
function Throw-DriverError { param($Code,$Message) throw ('WECOMDRIVE|'+$Code+'|'+$Message) }
function Get-WeComWindowInfo($Hwnd) {
    return @{ Hwnd=$Hwnd.ToInt64(); Pid=$(if ($Hwnd.ToInt64() -eq 202 -and $script:foreignResult) {8} else {7}); Visible=$true;
        X=[WeComSearchFocusWin32]::ScreenX; Y=[WeComSearchFocusWin32]::ScreenY; W=2234; H=1536 }
}
function Set-WeComWindowForeground($Hwnd) { return $Hwnd -eq 101 }
function Focus-WeComSearchBox($MainHwnd) {
    [void]$script:actions.Add('focus')
    $script:focusCount++
    if ($script:AttachNoSearch) { [WeComSearchFocusWin32]::Caret = [IntPtr]::Zero }
    return 'shortcut'
}

function Get-Panel([int]$Hwnd,[string]$Class) {
    return @{ Hwnd=$Hwnd; Class=$Class; Visible=$true; Pid=7; W=$script:panelWidth; H=160;
        X=([WeComSearchFocusWin32]::ScreenX + $script:menuX);
        Y=([WeComSearchFocusWin32]::ScreenY + $script:menuY) }
}
function Get-WeComTopLevelWindows {
    if ($script:actions.Contains('enter')) {
        $script:timer.ElapsedMilliseconds += $script:probeMs
        if ($script:state -eq 'probe-error') { throw 'private-probe-error' }
        if ($script:state -eq 'replacement') { Get-Panel 303 'SearchResultWindow2' }
        if ($script:state -eq 'menu') { Get-Panel 304 'DuiMenuWnd' }
        return
    }
    $cleared = [WeComForegroundInput]::SearchCleared
    if ($cleared -and $script:lossAfterClear) { [WeComSearchFocusWin32]::Y=700 }
    if ($script:focusCount -gt 0) { $script:panelChecks++ }
    if ($script:state -eq 'delayed-hint' -and $script:panelChecks -eq 1) { return }
    if ($script:state -eq 'old-result' -and $script:focusCount -eq 0) { Get-Panel 202 'SearchResultWindow2' }
    if ($script:panelChecks -gt 1) {
        if ($script:state -eq 'replaced-hint') { Get-Panel 303 'DuiMenuWnd'; return }
        if ($script:state -eq 'lost-focus') { [WeComSearchFocusWin32]::Focus=[IntPtr]909 }
        if ($script:state -eq 'lost-foreground') { [WeComSearchFocusWin32]::Front=909 }
        if ($script:state -eq 'caret-shift') { [WeComSearchFocusWin32]::X+=5 }
        if ($script:state -eq 'late-result') { Get-Panel 202 'SearchResultWindow2' }
    }
    if ($script:state -eq 'stale-before-query' -and $script:panelChecks -eq 3) { Get-Panel 202 'SearchResultWindow2' }
    if ([WeComWin32]::OldMenuVisible) { Get-Panel 301 'DuiMenuWnd' }
    if (($script:staleResult -and $cleared) -or ($script:existingQuery -and -not $cleared) -or
            $script:AlreadyVisibleResult) {
        Get-Panel 202 'SearchResultWindow2'
    }
    if ($script:focusCount -gt 0 -and -not [WeComWin32]::OldMenuVisible -and $script:menuAvailable -and
            (-not $script:AttachNoSearch -or [WeComForegroundInput]::SearchPosted) -and
            $script:focusCount -gt $script:menuDismissedAtFocus -and
            (-not $script:existingQuery -or $cleared) -and
            (-not ($cleared -and $script:reopenAfterClear) -or $script:focusCount -gt 1)) {
        Get-Panel 302 'DuiMenuWnd'
        if ($script:duplicateMenu) { Get-Panel 303 'DuiMenuWnd' }
    }
}
function Send-WeComPostedKey($Hwnd,$Vk,[switch]$SkipUpIfDownRejected) {
    Assert-True ($Hwnd -eq 301 -and $Vk -eq 0x1B) 'Esc must target only the adjacent existing menu HWND'
    [void]$script:actions.Add('esc')
    if ($script:menuDismisses) {
        [WeComWin32]::OldMenuVisible=$false
        $script:menuDismissedAtFocus=$script:focusCount
    }
    return @{ down=$true;up=$false }
}
function Send-WeComText { param($Hwnd,$Text) [void]$script:actions.Add('query');Assert-True ($Text -ceq $script:query) 'must type the requested query' }
function Test-WeComSearchClipboardEcho { throw 'retired clipboard echo must not run' }
function Wait-WeComWindow { param($ClassName,$TimeoutMs)
    $script:queryMs = $script:timer.ElapsedMilliseconds
    [void]$script:actions.Add('wait');if ($script:overlay) {return 202};return 0
}
function Test-WeComSearchWindowUnchanged { param($Before,$After)
    return -not ($script:actions.Contains('enter') -and $script:state -eq 'moved')
}
function Send-WeComEnter { param($Hwnd)
    [void]$script:actions.Add('enter')
    if ($script:state -eq 'background') { [WeComSearchFocusWin32]::Front=909 }
}
# Only time advances. Never load the real input adapter or touch a desktop.
$navigation = (Get-Command Open-WeComNamedChat).Definition.Replace('[Diagnostics.Stopwatch]::StartNew()', '$script:timer')
Set-Item Function:Open-WeComNamedChat ([scriptblock]::Create($navigation))
function Start-Sleep { param($Milliseconds)
    Assert-True ($Milliseconds -gt 0) 'expired budgets must not sleep'
    $script:timer.ElapsedMilliseconds += $Milliseconds
}
function Initialize-WeComForegroundInput {
    if ($script:actions.Contains('query')) {
        [void]$script:actions.Add('init')
        $script:timer.ElapsedMilliseconds += $script:initMs
    }
}
function Write-DriverLog($Message) {
    if ($Message -like 'search_navigation *') { $script:navigationLog = $Message }
}
function Invoke-Scenario([switch]$AfterColdCalibration, [switch]$CachedTextSend, [string]$State, [int]$InitMs=125, [int]$ProbeMs=0, [string]$Name='陆伟') {
    $script:timer = @{ ElapsedMilliseconds = 0 }
    $script:navigationLog = ''
    $script:state=$State; $script:initMs=$InitMs; $script:probeMs=$ProbeMs
    [WeComWin32]::ResultVisible = $State -eq 'visible'
    [WeComSearchFocusWin32]::Front=101
    $script:actions=[WeComForegroundInput]::Actions; $script:actions.Clear()
    [WeComForegroundInput]::SearchPosted=$false
    [WeComForegroundInput]::SearchCleared=$false
    $script:focusCount=0
    $script:panelChecks=0
    $script:query=$Name
    $script:menuDismissedAtFocus=0
    $failure='';try { Open-WeComNamedChat -Hwnd 101 -Name $Name -AfterColdCalibration:$AfterColdCalibration -CachedTextSend:$CachedTextSend } catch { $failure=$_.Exception.Message }
    return @{failure=$failure;actions=($script:actions -join ',')}
}
function Assert-Actions($Result,[string]$Expected,[string]$Why,[switch]$Rejected) {
    $statusMatches = if ($Rejected) { $Result.failure -like 'WECOMDRIVE|UI_CHANGED|*' } else { -not $Result.failure }
    Assert-True ($statusMatches -and $Result.actions -eq $Expected) "$Why (actions=$($Result.actions), failure=$($Result.failure))"
}

[WeComSearchFocusWin32]::Focus=[IntPtr]101; [WeComSearchFocusWin32]::Caret=[IntPtr]101
[WeComSearchFocusWin32]::ScreenX=431; [WeComSearchFocusWin32]::ScreenY=233
[WeComSearchFocusWin32]::X=424; [WeComSearchFocusWin32]::Y=54; [WeComSearchFocusWin32]::Height=38
$script:menuX=350; $script:menuY=104; $script:panelWidth=434
$script:overlay=$true; $script:menuAvailable=$true
$normal='focus,foreground-select,foreground-delete,query,wait,enter'
Assert-Actions (Invoke-Scenario) $normal 'original 200% layout follows the live menu, current caret and fresh result'
Assert-True ($script:queryMs -eq 400 -and $script:timer.ElapsedMilliseconds -eq 1100 -and -not $script:navigationLog) 'other drivers keep both waits'
$cached='focus,query,init,wait,enter'
Assert-Actions (Invoke-Scenario -CachedTextSend) $cached 'a new stable empty search hint needs no select or delete'
Assert-True ($script:queryMs -eq 400 -and $script:timer.ElapsedMilliseconds -eq 750 -and
    $script:navigationLog -ceq 'search_navigation path=closed init_ms=125 query_wait_ms=400 enter_wait_ms=350 elapsed_ms=750 skip_clear=True') (
    'only the closed search panel shortens the Enter wait, without logging a query')
Assert-Actions (Invoke-Scenario -CachedTextSend -InitMs 530) $cached 'a slow input setup does not repeat the query wait'
Assert-True ($script:queryMs -eq 530 -and $script:timer.ElapsedMilliseconds -eq 880) 'slow setup is charged once'
foreach ($state in @('visible','replacement','menu','moved','background','probe-error')) {
    Assert-Actions (Invoke-Scenario -CachedTextSend -State $state -ProbeMs 42) $cached "unconfirmed state keeps the original navigation: $state"
    Assert-True ($script:timer.ElapsedMilliseconds -eq 1100 -and
        $script:navigationLog -ceq 'search_navigation path=fallback init_ms=125 query_wait_ms=400 enter_wait_ms=700 elapsed_ms=1100 skip_clear=True') (
        "the 700ms budget includes probing when state is uncertain: $state")
}
Assert-Actions (Invoke-Scenario -CachedTextSend -State replacement -ProbeMs 390) $cached 'a delayed probe must not cause another wait'
Assert-True ($script:timer.ElapsedMilliseconds -eq 1140) 'no further sleep once the Enter budget has elapsed'

[WeComSearchFocusWin32]::ScreenX=-1001; [WeComSearchFocusWin32]::ScreenY=64
[WeComSearchFocusWin32]::X=115; [WeComSearchFocusWin32]::Y=27; [WeComSearchFocusWin32]::Height=19
$script:menuX=79; $script:menuY=53; $script:panelWidth=217
Assert-Actions (Invoke-Scenario) $normal 'shifted narrow-navigation layout works outside the old hard-coded range'
Assert-Actions (Invoke-Scenario -CachedTextSend -Name ('测试群abc' * 8)) $cached 'the whole long group name is typed even on a shifted layout'
foreach ($state in @('replaced-hint','late-result','stale-before-query','lost-focus','lost-foreground','caret-shift')) {
    Assert-Actions (Invoke-Scenario -CachedTextSend -State $state) 'focus' "changed evidence before typing must stop: $state" -Rejected
    [WeComSearchFocusWin32]::Focus=[IntPtr]101; [WeComSearchFocusWin32]::X=115
}
$withClear='focus,foreground-select,foreground-delete,query,init,wait,enter'
Assert-Actions (Invoke-Scenario -CachedTextSend -State delayed-hint) $withClear 'a delayed hint still uses normal clearing'
Assert-Actions (Invoke-Scenario -CachedTextSend -State old-result) $withClear 'a result visible before Ctrl+F requires clearing even when replaced by a hint'
Assert-True ($script:navigationLog -like '* skip_clear=False') 'the log distinguishes a real clear from an empty search'

[WeComSearchFocusWin32]::Y=700
Assert-Actions (Invoke-Scenario) 'focus,foreground-focus' 'same HWND chat editor caret does not authorize clearing its draft' -Rejected
[WeComSearchFocusWin32]::Y=27; [WeComSearchFocusWin32]::Caret=[IntPtr]0
Assert-Actions (Invoke-Scenario) 'focus,foreground-focus' 'missing caret does not authorize clearing' -Rejected
[WeComSearchFocusWin32]::Caret=[IntPtr]101; [WeComSearchFocusWin32]::Focus=[IntPtr]909
Assert-Actions (Invoke-Scenario) 'focus' 'caret and key target HWND must agree before clearing' -Rejected
[WeComSearchFocusWin32]::Focus=[IntPtr]101; [WeComSearchFocusWin32]::ForeignOwner=302
Assert-Actions (Invoke-Scenario) 'focus,foreground-focus' 'same-PID popup owned by another window cannot authorize clearing' -Rejected
Assert-Actions (Invoke-Scenario -CachedTextSend) 'focus,foreground-focus' 'a foreign hint cannot authorize typing without clearing' -Rejected
[WeComSearchFocusWin32]::ForeignOwner=0; $script:duplicateMenu=$true
Assert-Actions (Invoke-Scenario) 'focus,foreground-focus' 'multiple adjacent menus do not identify the search box' -Rejected
Assert-Actions (Invoke-Scenario -CachedTextSend) 'focus,foreground-focus' 'a generic popup alongside the hint cannot authorize typing' -Rejected
$script:duplicateMenu=$false

[WeComWin32]::OldMenuVisible=$true; $script:menuDismisses=$false
Assert-Actions (Invoke-Scenario) 'focus,esc' 'an unchanged pre-existing menu cannot count as Ctrl+F evidence' -Rejected
$script:menuDismisses=$true
Assert-Actions (Invoke-Scenario) 'focus,esc,focus,foreground-select,foreground-delete,query,wait,enter' 'already open empty search is re-established before clearing'
[WeComWin32]::OldMenuVisible=$true
Assert-Actions (Invoke-Scenario -CachedTextSend) 'focus,esc,focus,foreground-select,foreground-delete,query,init,wait,enter' 'reopening a generic menu cannot bypass clearing'

$script:existingQuery=$true
Assert-Actions (Invoke-Scenario -CachedTextSend) $withClear 'a cached locator does not imply an empty query'
Assert-Actions (Invoke-Scenario) $normal 'existing nonempty query is cleared via its search-result anchor, without Escape'
$script:reopenAfterClear=$true
Assert-Actions (Invoke-Scenario) 'focus,foreground-select,foreground-delete,focus,query,wait,enter' 'empty hints delayed until refocus can be recovered'
$script:existingQuery=$false; $script:reopenAfterClear=$false

$script:lossAfterClear=$true
Assert-Actions (Invoke-Scenario) 'focus,foreground-select,foreground-delete,focus' 'loss of the caret anchor after clearing prevents typing' -Rejected
$script:lossAfterClear=$false; [WeComSearchFocusWin32]::Y=27

$script:overlay=$false
Assert-Actions (Invoke-Scenario) 'focus,foreground-select,foreground-delete,query,wait' 'missing new result panel must not Enter' -Rejected
$script:overlay=$true; $script:staleResult=$true
Assert-Actions (Invoke-Scenario) 'focus,foreground-select,foreground-delete' 'stale result panel must not reuse an old selection' -Rejected
$script:staleResult=$false; $script:foreignResult=$true
Assert-Actions (Invoke-Scenario) 'focus,foreground-select,foreground-delete,query,wait' 'foreign result panel must not Enter' -Rejected
Assert-Actions (Invoke-Scenario -CachedTextSend) 'focus,query,init,wait' 'warm text navigation must still reject a foreign result' -Rejected
$script:foreignResult=$false; [WeComSearchFocusWin32]::ForeignOwner=202
Assert-Actions (Invoke-Scenario) 'focus,foreground-select,foreground-delete,query,wait' 'a result panel owned by a different window must not Enter' -Rejected

[WeComSearchFocusWin32]::ForeignOwner=0
Assert-Actions (Invoke-Scenario -AfterColdCalibration) $normal 'cold calibration with existing attached proof must not send an extra Ctrl+F'
Assert-True ($script:queryMs -eq 400 -and $script:timer.ElapsedMilliseconds -eq 1100 -and -not $script:navigationLog) 'cold navigation retains the full budget'
[WeComWin32]::OldMenuVisible=$true; $script:menuDismisses=$true
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,esc,focus,foreground-select,foreground-delete,query,wait,enter' (
    'cold calibration must preserve the existing anchored-menu dismissal path')
$script:AttachNoSearch=$true
Assert-Actions (Invoke-Scenario) 'focus,foreground-focus,foreground-select,foreground-delete,query,wait,enter' (
    'standalone calibration can recover missing search focus with a verified foreground shortcut')
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,foreground-focus,foreground-select,foreground-delete,query,wait,enter' (
    'only a fresh anchored panel after the cold foreground shortcut allows foreground clearing')
[WeComForegroundInput]::RejectedKey=0x41
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,foreground-focus' 'a rejected selection must not delete or type' -Rejected
[WeComForegroundInput]::RejectedKey=0x2e
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,foreground-focus,foreground-select' 'a rejected deletion must not type' -Rejected
[WeComForegroundInput]::RejectedKey=0
$script:menuAvailable=$false
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,foreground-focus' 'posting the foreground shortcut without a panel never clears' -Rejected
$script:AlreadyVisibleResult=$true
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,foreground-focus' 'posting the foreground shortcut cannot reuse a previously visible result panel' -Rejected
$script:AlreadyVisibleResult=$false
[WeComSearchFocusWin32]::Focus=[IntPtr]909
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus' 'the cold shortcut must not post with focus in another HWND' -Rejected
Write-Output 'PS_SEND_SEARCH_GATE_OK'
