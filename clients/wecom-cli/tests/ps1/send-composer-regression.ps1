param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
public static class WeComWin32 {
    public static uint Sequence;
    public static long Owner;
    public static int Reads;
    public static string Text;
    public static string Mode;
    public static bool GeometryChanged;
    public static List<string> Keys = new List<string>();
    public static uint GetClipboardSequenceNumber() { return Sequence; }
    public static IntPtr GetClipboardOwner() { return (IntPtr)Owner; }
    public static uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid) {
        pid = hwnd.ToInt64() == 202 ? 7u : 49232u; return 1;
    }
    public static uint MapVirtualKeyW(uint vk, uint mapType) { return vk; }
    public static bool PostMessageW(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam) {
        if (hwnd.ToInt64() != 101) throw new InvalidOperationException("unexpected target");
        Keys.Add(wParam.ToInt64() + ":" + message);
        return wParam.ToInt64() != 13 || (Mode != "enter-down-rejected" || message != 0x100) &&
            (Mode != "enter-up-rejected" || message != 0x101);
    }
}
public static class ComposerClipboard {
    public static string GetText(object format) {
        WeComWin32.Reads++;
        if (WeComWin32.Mode == "read-failed") throw new InvalidOperationException("scrub-me-private-text");
        if (WeComWin32.Mode == "during-read-change") { WeComWin32.Owner = 404; WeComWin32.Sequence++; }
        if (WeComWin32.Mode == "owner-only-change") WeComWin32.Owner = 404;
        if (WeComWin32.Mode == "window-moved") WeComWin32.GeometryChanged = true;
        return WeComWin32.Text;
    }
}
'@

$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $DriverDir 'message-send.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
$trace = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Write-WeComTextSendTrace' }, $true)
$confirm = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Confirm-WeComComposerText' }, $true)
. ([scriptblock]::Create($trace.Extent.Text))
. ([scriptblock]::Create($confirm.Extent.Text.Replace('[Windows.Forms.Clipboard]', '[ComposerClipboard]')))
$run = $ast.Find({ param($n) $n -is [Management.Automation.Language.CommandAst] -and $n.GetCommandName() -eq 'Invoke-DriverMain' }, $true)
$body = ($run.CommandElements | Where-Object { $_ -is [Management.Automation.Language.ScriptBlockExpressionAst] }).ScriptBlock.GetScriptBlock()

function Initialize-WeComWin32 {}
function Resolve-WeComMainWindow { return 101 }
function Get-WeComCachedPoints { return @{ x = 438; y = 38; input_x = 762; input_y = 634; source = 'cache' } }
function Get-WeComWindowInfo { return @{ Hwnd = 101; Pid = 7; Visible = $true; Class = 'WeWorkWindow'; X = [int][WeComWin32]::GeometryChanged; Y = 0; W = 1117; H = 768 } }
function Open-WeComNamedChat { param($Hwnd, $Name) [void]$script:Actions.Add('navigate') }
function Get-WeComCopiedTitle { param($Hwnd, $Section, $Point) [void]$script:Actions.Add('title'); return $TargetName }
function Test-WeComSendTitleMatch { param($Title, $Expected, $Section) return $Title -ceq $Expected }
function Send-WeComClick { param($Hwnd, $ScreenX, $ScreenY) [void]$script:Actions.Add('input-click') }
function Clear-WeComFocusedInput { param($Hwnd) [void]$script:Actions.Add('clear'); return $true }
function Set-Clipboard { param($Value)
    [void]$script:Actions.Add('set-clipboard')
    [WeComWin32]::Text = $Value; [WeComWin32]::Owner = 404; [WeComWin32]::Sequence++
}
function Send-WeComAttachChordKey { param($Hwnd, $Vk)
    [void]$script:Actions.Add(('ctrl-{0:X}' -f [int]$Vk))
    if ($Vk -eq 0x56 -and [WeComWin32]::Mode -eq 'paste-not-posted') { return $false }
    if ($Vk -eq 0x43) {
        if ([WeComWin32]::Mode -eq 'stale-clipboard') { return $true }
        if ([WeComWin32]::Mode -eq 'copy-not-posted') { return $false }
        [WeComWin32]::Sequence++
        [WeComWin32]::Owner = if ([WeComWin32]::Mode -eq 'foreign-clipboard') { 404 } else { 202 }
        [WeComWin32]::Text = switch ([WeComWin32]::Mode) {
            'empty-copy' { '' }
            'wrong-composer' { 'another-private-draft' }
            'trimmed-composer' { $script:Text.Trim() }
            'different-case' { $script:Text.Replace('Exact', 'exact') }
            default { $script:Text.Replace("`r`n", "`n").Replace("`r", "`n") }
        }
    }
    return $true
}
function Start-Sleep { param($Milliseconds) if ($Milliseconds -eq 75) { Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds $Milliseconds } }
function Get-WeComCopyFocusTrace($Copy) {
    if ([WeComWin32]::Mode -eq 'diagnostic-focus-failed') { throw 'scrub-me-private-text' }
    return 'focus_hwnd=101 caret_hwnd=101'
}
function Write-DriverLog { param($Msg)
    if ([WeComWin32]::Mode -eq 'diagnostic-log-failed') { throw 'scrub-me-private-text' }
    [void]$script:Logs.Add($Msg)
}
function Assert-True($Value, [string]$Why) { if (-not $Value) { throw $Why } }

$TargetName = 'Synthetic group'
$Section = 'group'
$Text = "  Exact测试$([char]::ConvertFromUtf32(0x1F642))  `r`n Second`rThird `nEnd  "
function Run-Case([string]$Mode) {
    [WeComWin32]::Sequence = 10; [WeComWin32]::Owner = 0; [WeComWin32]::Reads = 0
    [WeComWin32]::Mode = $Mode; [WeComWin32]::GeometryChanged = $false; [WeComWin32]::Keys.Clear()
    $script:Actions = New-Object Collections.ArrayList
    $script:Logs = New-Object Collections.ArrayList
    $result = $null; $failure = ''
    try { $result = & $body } catch { $failure = $_.Exception.Message }
    $output = ($script:Logs -join ';') + ';' + $failure
    Assert-True ($output -notmatch 'Exact|another-private-draft|scrub-me-private-text') ('diagnostics exposed input or clipboard data in ' + $Mode)
    return @{ result = $result; failure = $failure; keys = ([WeComWin32]::Keys -join ',');
        actions = ($script:Actions -join ','); reads = [WeComWin32]::Reads; logs = ($script:Logs -join ';') }
}

$expectedActions = 'navigate,title,input-click,clear,set-clipboard,ctrl-56,ctrl-41,ctrl-43'
$normal = Run-Case 'exact'
Assert-True ($normal.result.sent -and $normal.failure -eq '' -and $normal.reads -eq 1 -and
    $normal.actions -eq $expectedActions -and $normal.keys -eq '39:256,39:257,13:256,13:257' -and
    $normal.logs -match 'composer_text_confirmed.*enter_posted' -and
    $normal.logs -match 'composer_copy_begin[^;]*seq_before=11 seq=11 first_change_observed_ms=none[^;]*focus_hwnd=101 caret_hwnd=101' -and
    $normal.logs -match 'composer_copy_end[^;]*seq_before=11 seq=12 first_change_observed_ms=\d+ owner_hwnd=202 owner_pid=7') 'fresh exact Unicode composer permits one Enter and records copy metadata without contents'

$failures = @(
    @('stale-clipboard', 'composer_copy_unconfirmed', 0),
    @('foreign-clipboard', 'composer_clipboard_changed', 0),
    @('during-read-change', 'composer_clipboard_changed', 1),
    @('owner-only-change', 'composer_clipboard_changed', 1),
    @('read-failed', 'composer_clipboard_read_failed', 1),
    @('wrong-composer', 'composer_text_mismatch', 1),
    @('empty-copy', 'composer_text_mismatch', 1),
    @('trimmed-composer', 'composer_text_mismatch', 1),
    @('different-case', 'composer_text_mismatch', 1),
    @('window-moved', 'enter_window_changed', 1),
    @('copy-not-posted', 'composer_copy_not_posted', 0),
    @('paste-not-posted', 'paste_not_posted', 0)
)
foreach ($case in $failures) {
    $r = Run-Case $case[0]
    $actions = if ($case[0] -eq 'paste-not-posted') { 'navigate,title,input-click,clear,set-clipboard,ctrl-56' } else { $expectedActions }
    Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.logs -match ('phase=' + $case[1]) -and
        $null -eq $r.result -and $r.keys -notmatch '13:' -and $r.reads -eq $case[2] -and $r.actions -eq $actions) ('no Enter or retry when pre-Enter evidence fails: ' + $case[0])
    if ($case[0] -eq 'stale-clipboard') {
        Assert-True ($r.logs -match 'composer_copy_unconfirmed[^;]*seq_before=11 seq=11 first_change_observed_ms=none') 'timeout must record the unchanged clipboard sequence'
    }
}
$down = Run-Case 'enter-down-rejected'
Assert-True ($down.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $null -eq $down.result -and
    $down.keys -eq '39:256,39:257,13:256' -and $down.logs -match 'enter_down_not_posted') 'a rejected Enter keydown never emits keyup or claims an attempt'
$up = Run-Case 'enter-up-rejected'
Assert-True ($up.result.sent -and $up.failure -eq '' -and $up.keys -eq '39:256,39:257,13:256,13:257' -and
    $up.logs -match 'enter_up_not_posted') 'an accepted Enter keydown still reaches DB reconciliation when keyup fails'
foreach ($mode in @('diagnostic-focus-failed', 'diagnostic-log-failed')) {
    $r = Run-Case $mode
    Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -eq $expectedActions -and
        $r.reads -eq 1 -and $r.keys -eq '39:256,39:257,13:256,13:257') 'failed diagnostic reads/writes must not affect composer proof or send'
    if ($mode -eq 'diagnostic-focus-failed') {
        Assert-True ($r.logs -match 'composer_copy_end[^;]*seq=12[^;]*focus_sample=unavailable') 'clipboard observations survive a focus sampling failure'
    }
}
Write-Output 'PS_SEND_COMPOSER_OK cases=17'
