
param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class WeComSearchFocusWin32 {
    public static int Front = 101;
    public static int Samples;
    public static string[] States;
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
        public uint cbSize, flags;
        public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
        public RECT rcCaret;
    }
    public static IntPtr GetForegroundWindow() { return (IntPtr)Front; }
    public static bool GetGUIThreadInfo(uint thread, ref GUITHREADINFO info) {
        var state = States[Math.Min(Samples++, States.Length - 1)];
        if (state == "query-failed") return false;
        info.hwndActive = (IntPtr)Front;
        info.hwndFocus = (IntPtr)(state == "other-control" ? 202 : Front);
        info.hwndCaret = (IntPtr)(state == "no-caret" ? 0 : state == "other-caret" ? 202 : Front);
        info.rcCaret.Left = state == "pasted" ? 650 : 438;
        info.rcCaret.Top = state == "selection" ? -32000 : state == "search-position" ? 27 : 561;
        info.rcCaret.Bottom = state == "no-height" ? info.rcCaret.Top : info.rcCaret.Top + 19;
        return true;
    }
}
public static class WeComForegroundInput {
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    public static bool ClientToScreen(IntPtr hwnd, ref POINT point) { return true; }
}
"@

function Throw-DriverError([string]$Code, [string]$Message) { throw "WECOMDRIVE|$Code|$Message" }
function Get-WeComWindowInfo([IntPtr]$Hwnd) { return @{ Hwnd = $Hwnd; X = $script:ObservedX } }
function Test-WeComSearchWindowUnchanged($Original, $Current) { return $Original.X -eq $Current.X }
. (Join-Path $DriverDir '_mention-composer.ps1')

$main = @{ Hwnd = [IntPtr]101; X = 0; Y = 0; W = 1117; H = 768 }
$point = @{ divider_x = 408 }
$editor = @{ focus = [IntPtr]101; caret = [IntPtr]101 }
$empty = @{ Left = 438; Top = 561 }

function Reset-Focus([string[]]$States, [int]$Front = 101, [int]$ObservedX = 0) {
    [WeComSearchFocusWin32]::States = $States
    [WeComSearchFocusWin32]::Samples = 0
    [WeComSearchFocusWin32]::Front = $Front
    $script:ObservedX = $ObservedX
}

# The real editor briefly reports stale and transient caret positions after
# Delete. A sample interrupted by an invalid caret does not count as stable.
Reset-Focus @('pasted', 'selection', 'no-caret', 'empty', 'no-height', 'empty', 'empty')
$selectedTemplate = @{ State = 'ready'; Left = 650; Top = 561 }
$clear = Wait-WeComMentionCaret $main $point $editor $selectedTemplate 'settled' 1000 'after-delete'
if ($clear.State -ne 'ready' -or $clear.Left -ne 438 -or [WeComSearchFocusWin32]::Samples -ne 7) {
    throw 'did not wait for the same settled editor position away from the template caret'
}

# The same live window can briefly fail the UI thread query after a paste.
Reset-Focus @('empty', 'query-failed', 'no-caret', 'pasted')
$paste = Wait-WeComMentionCaret $main $point $editor $empty 'filled' 1200 'after-paste'
if ($paste.State -ne 'ready' -or $paste.Left -ne 650 -or [WeComSearchFocusWin32]::Samples -ne 4) {
    throw 'copy would have started before the original editor completed its paste'
}

# A known wrong HWND or a search caret inside the same native window must
# terminate immediately, even if the original editable would resume later.
foreach ($changed in @('other-control', 'other-caret', 'search-position')) {
    Reset-Focus @($changed, 'empty')
    try {
        [void](Wait-WeComMentionCaret $main $point $editor $empty 'empty' 1000 'after-delete')
        throw "accepted a $changed change"
    } catch {
        if ($_.Exception.Message -notlike 'WECOMDRIVE|UI_CHANGED|*') { throw }
    }
    if ([WeComSearchFocusWin32]::Samples -ne 1) { throw 'known different editor was polled again' }
}
foreach ($windowChange in @(@{ Front = 404; X = 0 }, @{ Front = 101; X = 40 })) {
    Reset-Focus @('empty') -Front $windowChange.Front -ObservedX $windowChange.X
    try {
        [void](Wait-WeComMentionCaret $main $point $editor $empty 'empty' 1000 'after-delete')
        throw 'accepted a replaced or moved foreground window'
    } catch {
        if ($_.Exception.Message -notlike 'WECOMDRIVE|UI_CHANGED|*') { throw }
    }
    if ([WeComSearchFocusWin32]::Samples -ne 0) { throw 'changed main window should not sample its editor' }
}

Reset-Focus @('no-caret')
if ($null -ne (Wait-WeComMentionCaret $main $point $editor $empty 'filled' 160 'after-paste')) {
    throw 'a caret still pending at deadline cannot justify copying or another paste'
}

Write-Output 'PS_MENTION_CARET_OK cases=8'
