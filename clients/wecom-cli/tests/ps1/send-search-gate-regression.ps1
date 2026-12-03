param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference='Stop'
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class WeComWin32 {
    public static uint GetWindowThreadProcessId(IntPtr hwnd, ref uint pid) { pid=7; return 11; }
    public static bool OldMenuVisible;
    public static bool IsWindowVisible(IntPtr hwnd) { return hwnd.ToInt64() == 301 && OldMenuVisible; }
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
        } else if (vk == 0x41 && control && SearchPosted) {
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
function Focus-WeComSearchBox($MainHwnd) {
    [void]$script:actions.Add('focus')
    $script:focusCount++
    if ($script:AttachNoSearch) { [WeComSearchFocusWin32]::Caret = [IntPtr]::Zero }
    return 'shortcut'
}
function Clear-WeComFocusedInput($Hwnd) {
    Assert-True (-not [WeComForegroundInput]::SearchPosted) 'native recovery must not clear with the background chord'
    [void]$script:actions.Add('clear')
    $script:cleared=$true
    if ($script:lossAfterClear) { [WeComSearchFocusWin32]::Y=700 }
    return $true
}
function Get-Panel([int]$Hwnd,[string]$Class) {
    return @{ Hwnd=$Hwnd; Class=$Class; Visible=$true; Pid=7; W=$script:panelWidth; H=160;
        X=([WeComSearchFocusWin32]::ScreenX + $script:menuX);
        Y=([WeComSearchFocusWin32]::ScreenY + $script:menuY) }
}
function Get-WeComTopLevelWindows {
    $cleared = $script:cleared -or [WeComForegroundInput]::SearchCleared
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
function Send-WeComText { param($Hwnd,$Text) [void]$script:actions.Add('query');Assert-True ($Text -eq '陆伟') 'must type the requested query' }
function Test-WeComSearchClipboardEcho { throw 'retired clipboard echo must not run' }
function Wait-WeComWindow { param($ClassName,$TimeoutMs) [void]$script:actions.Add('wait');if ($script:overlay) {return 202};return 0 }
function Test-WeComSearchWindowUnchanged { param($Before,$After) return $true }
function Send-WeComEnter { param($Hwnd) [void]$script:actions.Add('enter') }
function Start-Sleep { param($Milliseconds) }
function Invoke-Scenario([switch]$AfterColdCalibration) {
    $script:actions=[WeComForegroundInput]::Actions; $script:actions.Clear()
    [WeComForegroundInput]::SearchPosted=$false
    [WeComForegroundInput]::SearchCleared=$false
    $script:focusCount=0
    $script:menuDismissedAtFocus=0
    $script:cleared=$false
    $failure='';try { Open-WeComNamedChat -Hwnd 101 -Name '陆伟' -AfterColdCalibration:$AfterColdCalibration } catch { $failure=$_.Exception.Message }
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
$normal='focus,clear,query,wait,enter'
Assert-Actions (Invoke-Scenario) $normal 'original 200% layout follows the live menu, current caret and fresh result'

[WeComSearchFocusWin32]::ScreenX=-1001; [WeComSearchFocusWin32]::ScreenY=64
[WeComSearchFocusWin32]::X=115; [WeComSearchFocusWin32]::Y=27; [WeComSearchFocusWin32]::Height=19
$script:menuX=79; $script:menuY=53; $script:panelWidth=217
Assert-Actions (Invoke-Scenario) $normal 'shifted narrow-navigation layout works outside the old hard-coded range'

[WeComSearchFocusWin32]::Y=700
Assert-Actions (Invoke-Scenario) 'focus' 'same HWND chat editor caret does not authorize clearing its draft' -Rejected
[WeComSearchFocusWin32]::Y=27; [WeComSearchFocusWin32]::Caret=[IntPtr]0
Assert-Actions (Invoke-Scenario) 'focus' 'missing caret does not authorize clearing' -Rejected
[WeComSearchFocusWin32]::Caret=[IntPtr]101; [WeComSearchFocusWin32]::Focus=[IntPtr]909
Assert-Actions (Invoke-Scenario) 'focus' 'caret and key target HWND must agree before clearing' -Rejected
[WeComSearchFocusWin32]::Focus=[IntPtr]101; [WeComSearchFocusWin32]::ForeignOwner=302
Assert-Actions (Invoke-Scenario) 'focus' 'same-PID popup owned by another window cannot authorize clearing' -Rejected
[WeComSearchFocusWin32]::ForeignOwner=0; $script:duplicateMenu=$true
Assert-Actions (Invoke-Scenario) 'focus' 'multiple adjacent menus do not identify the search box' -Rejected
$script:duplicateMenu=$false

[WeComWin32]::OldMenuVisible=$true; $script:menuDismisses=$false
Assert-Actions (Invoke-Scenario) 'focus,esc' 'an unchanged pre-existing menu cannot count as Ctrl+F evidence' -Rejected
$script:menuDismisses=$true
Assert-Actions (Invoke-Scenario) 'focus,esc,focus,clear,query,wait,enter' 'already open empty search is re-established before clearing'

$script:existingQuery=$true
Assert-Actions (Invoke-Scenario) $normal 'existing nonempty query is cleared via its search-result anchor, without Escape'
$script:reopenAfterClear=$true
Assert-Actions (Invoke-Scenario) 'focus,clear,focus,query,wait,enter' 'empty hints delayed until refocus can be recovered'
$script:existingQuery=$false; $script:reopenAfterClear=$false

$script:lossAfterClear=$true
Assert-Actions (Invoke-Scenario) 'focus,clear,focus' 'loss of the caret anchor after clearing prevents typing' -Rejected
$script:lossAfterClear=$false; [WeComSearchFocusWin32]::Y=27

$script:overlay=$false
Assert-Actions (Invoke-Scenario) 'focus,clear,query,wait' 'missing new result panel must not Enter' -Rejected
$script:overlay=$true; $script:staleResult=$true
Assert-Actions (Invoke-Scenario) 'focus,clear' 'stale result panel must not reuse an old selection' -Rejected
$script:staleResult=$false; $script:foreignResult=$true
Assert-Actions (Invoke-Scenario) 'focus,clear,query,wait' 'foreign result panel must not Enter' -Rejected
$script:foreignResult=$false; [WeComSearchFocusWin32]::ForeignOwner=202
Assert-Actions (Invoke-Scenario) 'focus,clear,query,wait' 'a result panel owned by a different window must not Enter' -Rejected

[WeComSearchFocusWin32]::ForeignOwner=0
Assert-Actions (Invoke-Scenario -AfterColdCalibration) $normal 'cold calibration with existing attached proof must not send an extra Ctrl+F'
[WeComWin32]::OldMenuVisible=$true; $script:menuDismisses=$true
Assert-Actions (Invoke-Scenario -AfterColdCalibration) 'focus,esc,focus,clear,query,wait,enter' (
    'cold calibration must preserve the existing anchored-menu dismissal path')
$script:AttachNoSearch=$true
Assert-Actions (Invoke-Scenario) 'focus' 'an unconfirmed hot search must not try the cold foreground fallback' -Rejected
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
