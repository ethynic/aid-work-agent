param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type @'
using System;
using System.Text;
public static class WeComWin32 {
    public delegate bool EnumWindowsProc(IntPtr hwnd, IntPtr state);
    public static int Front, X, W, Result, Foreign;
    public static bool Move, Resize, LoseFocus;
    public static bool EnumWindows(EnumWindowsProc visit, IntPtr state) {
        if (Move) X = 104;
        if (Resize) W = 1200;
        if (LoseFocus) Front = 999;
        if (Foreign != 0) visit((IntPtr)Foreign, state);
        if (Result != 0) visit((IntPtr)Result, state);
        return true;
    }
    public static int GetClassNameW(IntPtr hwnd, StringBuilder value, int max) {
        value.Append("SearchResultWindow2"); return value.Length;
    }
    public static bool IsWindowVisible(IntPtr hwnd) { return true; }
    public static IntPtr GetForegroundWindow() { return (IntPtr)Front; }
}
public static class WeComSearchFocusWin32 {
    public static IntPtr GetAncestor(IntPtr hwnd, uint relation) {
        return (IntPtr)(hwnd.ToInt64() == 302 ? 102 : 101);
    }
}
'@
function Initialize-WeComWin32 {}
function Initialize-WeComSearchFocusWin32 {}
function Assert-True($Value, [string]$Why) { if (-not $Value) { throw $Why } }
function Resolve-WeComMainWindow { return 101 }
function Set-WeComWindowForeground($Hwnd) { [WeComWin32]::Front = $Hwnd; return $true }
function Get-WeComWindowInfo([IntPtr]$Hwnd) {
    return @{ Hwnd = $Hwnd.ToInt64(); Pid = 7; Visible = $true; X = [WeComWin32]::X; Y = 50;
        W = [WeComWin32]::W; H = 800; Class = $(if ($Hwnd.ToInt64() -eq 101) { 'WeWorkWindow' } else { 'SearchResultWindow2' }) }
}
function Get-WeComTopLevelWindows {
    if ([WeComWin32]::Foreign) { Get-WeComWindowInfo ([IntPtr][WeComWin32]::Foreign) }
}
function Focus-WeComSearchBox($MainHwnd) {}
function Wait-WeComSearchPanel($Main, $Phase, [switch]$Empty) { return @{ Hwnd = 400; Class = 'DuiMenuWnd' } }
function Clear-WeComFocusedInput($Hwnd) { return $true }
function Send-WeComText($Hwnd, $Text) { Assert-True ($Hwnd -eq 101 -and $Text -ceq 'Self') 'must search original self name' }
function Send-WeComEnter($Hwnd, [switch]$PassThru) {
    Assert-True ($Hwnd -eq 101) 'must open only in the original main window'
    $script:enters++
    if ($PassThru) { return @{ down = $true; up = $true } }
}
function Start-Sleep { param($Milliseconds) }
function Get-WeComPointCachePath { return Join-Path $env:TEMP ('unused-self-calibration-' + [Guid]::NewGuid()) }
function Get-WeComWindowSnapshot($Hwnd, $Path) {
    Assert-True ($Hwnd -eq 101) 'snapshot must use the original main window'
    $script:captureX = [WeComWin32]::X
    $script:captureW = [WeComWin32]::W
}
function Get-WeComTitlePoint($Hwnd, $ImagePath) { return @{ x = 440; y = 38; w = [WeComWin32]::W } }
function Get-WeComCopiedTitle($Hwnd, $Section, $Point, [switch]$Calibration, [switch]$RetryUnconfirmed, [switch]$RequireForeground) {
    if ($script:loseFocusAfterCopy) { [WeComWin32]::Front = 999 }
    return $script:title
}
function Save-WeComTitlePoint($Point) { $script:saves++ }

function Invoke-Case([switch]$Move, [switch]$Resize, [switch]$Foreign, [switch]$LoseFocus, [switch]$WrongTitle, [switch]$LoseFocusAfterCopy) {
    [WeComWin32]::Front = 101
    [WeComWin32]::X = 100
    [WeComWin32]::W = 1000
    [WeComWin32]::Result = 301
    [WeComWin32]::Foreign = if ($Foreign) { 302 } else { 0 }
    [WeComWin32]::Move = $Move.IsPresent
    [WeComWin32]::Resize = $Resize.IsPresent
    [WeComWin32]::LoseFocus = $LoseFocus.IsPresent
    $script:enters = 0
    $script:saves = 0
    $script:captureX = 0
    $script:captureW = 0
    $script:title = if ($WrongTitle) { 'Someone else' } else { 'Self' }
    $script:loseFocusAfterCopy = $LoseFocusAfterCopy.IsPresent
    $failure = ''
    try { Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $env:TEMP | Out-Null }
    catch { $failure = $_.Exception.Message }
    return @{ failure = $failure; enters = $script:enters; saves = $script:saves; x = $script:captureX; w = $script:captureW }
}

$normal = Invoke-Case
Assert-True (-not $normal.failure -and $normal.enters -eq 1 -and $normal.saves -eq 1) "normal calibration must open once and save ($($normal.failure))"
$moved = Invoke-Case -Move
Assert-True (-not $moved.failure -and $moved.enters -eq 1 -and $moved.saves -eq 1 -and $moved.x -eq 104) (
    "the same result after a four-pixel move must open once and snapshot the current window (enters=$($moved.enters), $($moved.failure))")
$resized = Invoke-Case -Resize -Foreign
Assert-True (-not $resized.failure -and $resized.enters -eq 1 -and $resized.saves -eq 1 -and $resized.w -eq 1200) (
    "a same-PID other-owner panel must not mask the owned result or prevent resizing ($($resized.failure))")
$lost = Invoke-Case -LoseFocus
Assert-True ($lost.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $lost.enters -eq 0 -and $lost.saves -eq 0) 'lost focus must not press Enter'
$wrong = Invoke-Case -WrongTitle
Assert-True ($wrong.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $wrong.enters -eq 1 -and $wrong.saves -eq 0) 'wrong opened title must not save'
$late = Invoke-Case -LoseFocusAfterCopy
Assert-True ($late.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $late.enters -eq 1 -and $late.saves -eq 0) 'focus lost after copying must not save'
Write-Output 'PS_CALIBRATION_SEARCH_OK cases=6'
