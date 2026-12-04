# Which text the REAL WeChat search box ends up holding, per input path, for synthetic strings with spaces and
# punctuation (the Phase 2 scope check found two strings that came back with the same length but different
# content after Unicode keys). Path 1: UIA ValuePattern.SetValue. Path 2: the production Unicode key function.
# The strings are probe literals (no user data), so they and their read-back are printed. Nothing is clicked,
# nothing is sent, no clipboard. Each string starts from a freshly opened, empty search box.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [int]$Runs = 1,
    [int]$MinIdleMs = 1500,   # the machine must have been quiet this long, or WeChat is not brought to the front
    [string]$Only = ''        # comma separated labels; empty = all strings
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
Install-P1SearchWrappers

function P1S([int[]]$CodePoints) { [string]::Join('', @($CodePoints | ForEach-Object { [char]$_ })) }
$cases = @(
    @{ Label = 'space_lower'; Text = 'a b-c_d.e' }
    @{ Label = 'space_word'; Text = 'ab cd' }
    @{ Label = 'double_space'; Text = 'test  group' }
    @{ Label = 'title_words'; Text = 'Test Group' }
    @{ Label = 'underscore'; Text = 'x_y' }
    @{ Label = 'comma_space'; Text = 'a, b' }
    @{ Label = 'dot_upper'; Text = 'A.B' }
    @{ Label = 'at_dot'; Text = 'a@b.com' }
    @{ Label = 'cjk_fullwidth_punct'; Text = (P1S @(0x54C8,0xFF0C,0x3002,0x5C3C)) }
    @{ Label = 'cjk_hyphen'; Text = (P1S @(0x7FA4,0x2D,0x6D4B,0x8BD5)) }
    @{ Label = 'fullwidth_parens'; Text = (P1S @(0xFF08,0x62EC,0x53F7,0xFF09)) }
    @{ Label = 'cjk_space_lower'; Text = ((P1S @(0x54C8,0x5C3C)) + ' ab') }
    @{ Label = 'emoji_space'; Text = ('x ' + (P1S @(0xD83D,0xDE00)) + ' y') }
    @{ Label = 'cjk_only'; Text = (P1S @(0x54C8,0x5C3C)) }
)
if ($Only) { $cases = @($cases | Where-Object { $Only.Split(',') -contains $_.Label }) }
function Get-P1SearchEditBox([int64]$MainHwnd) {
    $edits = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::ClassNameProperty) 'mmui::XValidatorTextEdit')
    if ($edits.Count -ne 1) { return @{ Count = $edits.Count; Text = $null } }
    $v = $null; $text = $null
    if ($edits[0].TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { $text = [string]$v.Current.Value }
    return @{ Count = 1; Text = $text }
}
function Show([string]$s) { if ($null -eq $s) { return '<null>' } return (ConvertTo-Json -InputObject $s -Compress) }
function Close-P1IPPanel([int64]$Overlay) {
    if ($Overlay -and (Test-P1ForegroundIsWeixin)) { Close-WeixinSearchOverlay $Overlay }
    elseif ($Overlay) { Write-Output '  close skipped: WeChat is not in front; the panel is left to the cleanup step' }
}
function Open-P1IPPanel {
    # Production chord, then the panel and its focused empty box. Returns the overlay hwnd or 0.
    Send-WeixinKeyChord -Keys @('CTRL','F') -ForegroundGuard { [P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main }
    $ov = 0
    for ($p = 0; $p -lt 20 -and -not $ov; $p++) { Start-Sleep -Milliseconds 150; $ov = Get-WeixinSearchOverlayHwnd }
    if (-not $ov) { return 0 }
    for ($p = 0; $p -lt 20 -and $null -eq (Get-WeixinNativeSearchEdit $script:IPSession); $p++) { Start-Sleep -Milliseconds 100 }
    $box = Get-P1SearchEditBox $script:P1Main
    if ($box.Count -ne 1 -or $box.Text.Length -ne 0) { Close-P1IPPanel $ov; return 0 }
    return $ov
}

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$script:IPSession = @{ Handle = $script:P1Main; ProcessId = $script:P1Pid }
$guard = { (Test-WeixinForeground $script:P1Main) -and $null -ne (Get-WeixinNativeSearchEdit $script:IPSession) }
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
try {
    for ($run = 1; $run -le $Runs; $run++) {
        Write-Output ('=== run {0}: fg_is_main={1} overlay={2} idle_ms={3} ===' -f $run, ([P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main), (Get-WeixinSearchOverlayHwnd), (Get-P1IdleMs))
        if ((Get-WeixinSearchOverlayHwnd) -ne 0) { Write-Output '  SKIPPED: a search panel is already open; left untouched'; continue }
        $null = Invoke-WeixinActivation $script:P1Main
        foreach ($case in $cases) {
            $t0 = Ts
            $sv = 'not run'; $svText = $null; $svMs = -1
            $ov = Open-P1IPPanel
            if (-not $ov) { Write-Output ('  {0}: panel not available; ABORT' -f $case.Label); break }
            $edit = Get-WeixinNativeSearchEdit $script:IPSession
            $pattern = $edit.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern)
            $t1 = Ts
            $failure = $null
            try { $pattern.SetValue($case.Text) } catch { $failure = $_.Exception.Message }
            for ($p = 0; $p -lt 30; $p++) {
                $svText = [string]$pattern.Current.Value
                if ($svText -ceq $case.Text) { break }
                Start-Sleep -Milliseconds 50
            }
            $svMs = ((Ts) - $t1)
            $sv = if ($failure) { 'ERROR ' + $failure } elseif ($svText -ceq $case.Text) { 'equal' } else { 'DIFFERENT' }
            Assert-P1NoForeignInput
            Close-P1IPPanel $ov
            Start-Sleep -Milliseconds 500
            $left = Get-P1SearchEditBox $script:P1Main
            if ((Get-WeixinSearchOverlayHwnd) -ne 0 -or $left.Text.Length -ne 0) { Write-Output '  ABORT: the panel or the box did not reset; nothing else typed'; break }

            $uk = 'not run'; $ukText = $null; $ukMs = -1
            $ov = Open-P1IPPanel
            if (-not $ov) { Write-Output ('  {0}: panel not available; ABORT' -f $case.Label); break }
            $t1 = Ts
            try { $null = Send-WeixinNativeSearchText $script:IPSession $case.Text $guard; $uk = 'equal' }
            catch { $uk = 'ERROR ' + (([string]$_.Exception.Message) -replace '^WXDRIVE\|', '') }
            $ukMs = ((Ts) - $t1)
            $ukText = [string](Get-P1SearchEditBox $script:P1Main).Text
            Assert-P1NoForeignInput
            Close-P1IPPanel $ov
            Start-Sleep -Milliseconds 500
            $left = Get-P1SearchEditBox $script:P1Main
            if ((Get-WeixinSearchOverlayHwnd) -ne 0 -or $left.Text.Length -ne 0) { Write-Output '  ABORT: the panel or the box did not reset; nothing else typed'; break }
            Write-Output ('  {0}: sent={1}' -f $case.Label, (Show $case.Text))
            Write-Output ('      SetValue: {0} in {1} ms -> {2}' -f $sv, $svMs, (Show $svText))
            Write-Output ('      Unicode:  {0} in {1} ms -> {2}' -f $uk, $ukMs, (Show $ukText))
        }
    }
} finally {
    $ov = Get-WeixinSearchOverlayHwnd
    if ($ov) { Close-P1IPPanel $ov }
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
