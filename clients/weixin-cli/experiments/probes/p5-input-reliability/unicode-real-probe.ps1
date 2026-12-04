# Unicode key input into the REAL WeChat search box through the production function (since Phase 2:
# Send-WeixinNativeSearchText, per-character guard, completion = full-text read-back). Scope check of what the
# search box accepts: ASCII, digits, Chinese, emoji (surrogate pair), combining mark, long text. For each string
# the panel is opened with the production chord, the string is typed, the read-back is compared, and the panel is
# closed the production way (that also empties the box). No click on any candidate, nothing sent, no clipboard.
# Names and text are never printed: strings are identified by a label and lengths only.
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
# The search box of the open panel: count, text length, focus and the text itself (callers print counts only).
function Get-P1SearchEditBox([int64]$MainHwnd) {
    $edits = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::ClassNameProperty) 'mmui::XValidatorTextEdit')
    if ($edits.Count -ne 1) { return @{ Count = $edits.Count; Len = -1; Focused = $false; Text = $null } }
    $v = $null; $text = $null
    if ($edits[0].TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { $text = [string]$v.Current.Value }
    return @{ Count = 1; Len = $text.Length; Focused = $edits[0].Current.HasKeyboardFocus; Text = $text }
}
# Code points of the test strings: 0x54C8,0x5C3C = the test group name; 0x5FAE,0x4FE1 / 0x53EF,0x9760 / 0x8F93,0x5165 / 0x6D4B,0x8BD5 = common two-character words
$cases = @(
    @{ Label = 'ascii_lower'; Text = 'abc' }
    @{ Label = 'ascii_upper_digits'; Text = 'XYZ09' }
    @{ Label = 'ascii_punct_space'; Text = 'a b-c_d.e' }
    @{ Label = 'cjk_2'; Text = (P1S @(0x54C8,0x5C3C)) }
    @{ Label = 'mixed'; Text = ('a' + (P1S @(0x54C8)) + 'b' + (P1S @(0x5C3C)) + 'c') }
    @{ Label = 'emoji_pair'; Text = (P1S @(0xD83D,0xDE00)) }
    @{ Label = 'emoji_between_cjk'; Text = (P1S @(0x54C8,0xD83D,0xDE00,0x5C3C)) }
    @{ Label = 'combining'; Text = ('e' + [char]0x0301) }
    @{ Label = 'fullwidth_punct'; Text = (P1S @(0x54C8,0xFF0C,0x3002,0x5C3C)) }
    @{ Label = 'long_20'; Text = (P1S @((0x5FAE,0x4FE1,0x53EF,0x9760,0x8F93,0x5165,0x6D4B,0x8BD5,0x54C8,0x5C3C) * 2)) }
)
if ($Only) { $cases = @($cases | Where-Object { $Only.Split(',') -contains $_.Label }) }

function Close-P1USPanel([int64]$Overlay) {
    # The production close has a global ESC fallback: run it only while a WeChat window is still in front.
    if ($Overlay -and (Test-P1ForegroundIsWeixin)) { Close-WeixinSearchOverlay $Overlay }
    elseif ($Overlay) { Write-Output '  close skipped: WeChat is not in front; the panel is left to the cleanup step' }
}
function Get-P1USComposerLens([int64]$MainHwnd) {
    $items = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
        Where-Object { $_.Current.ProcessId -eq $script:P1Pid -and $_.Current.ClassName -ceq 'mmui::ChatInputField' })
    $lens = foreach ($e in $items) { $v = $null; if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { ([string]$v.Current.Value).Length } else { -1 } }
    return ('count={0} lens={1}' -f $items.Count, (@($lens) -join ','))
}

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$session = @{ Handle = $script:P1Main; ProcessId = $script:P1Pid }
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
Write-Output ('production win32-lib.ps1 sha256={0}' -f (Get-FileHash -Algorithm SHA256 -Path (Join-Path $DriverDir 'win32-lib.ps1')).Hash.ToLower().Substring(0, 16))
Write-Output ('production native-session-search.ps1 sha256={0}' -f (Get-FileHash -Algorithm SHA256 -Path (Join-Path $DriverDir 'native-session-search.ps1')).Hash.ToLower().Substring(0, 16))
try {
    for ($run = 1; $run -le $Runs; $run++) {
        $composer0 = Get-P1USComposerLens $script:P1Main
        Write-Output ('=== run {0}: fg_is_main={1} overlay={2} idle_ms={3} composer {4} ===' -f $run, ([P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main), (Get-WeixinSearchOverlayHwnd), (Get-P1IdleMs), $composer0)
        if ((Get-WeixinSearchOverlayHwnd) -ne 0) { Write-Output '  SKIPPED: a search panel is already open; left untouched'; continue }
        $null = Invoke-WeixinActivation $script:P1Main
        $guard = { (Test-WeixinForeground $script:P1Main) -and $null -ne (Get-WeixinNativeSearchEdit $session) }
        $open = $false
        foreach ($case in $cases) {
            $t0 = Ts
            if (-not $open) {
                Send-WeixinKeyChord -Keys @('CTRL','F') -ForegroundGuard { [P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main }
                $ov = 0
                for ($p = 0; $p -lt 20 -and -not $ov; $p++) { Start-Sleep -Milliseconds 150; $ov = Get-WeixinSearchOverlayHwnd }
                if (-not $ov) { Write-Output '  ABORT: the search panel did not open'; break }
                $open = $true
            }
            $box = Get-P1SearchEditBox $script:P1Main
            $editMs = $null
            $g0 = Ts; $null = Get-WeixinNativeSearchEdit $session; $editMs = ((Ts) - $g0)
            if ($box.Count -ne 1 -or $box.Len -ne 0) { Write-Output ('  ABORT: the search box is not the single empty box ({0}/{1}); nothing typed' -f $box.Count, $box.Len); break }
            $outcome = 'typed'
            $t1 = Ts
            try { $null = Send-WeixinNativeSearchText $session $case.Text $guard }
            catch { $outcome = 'ERROR ' + (Convert-P1ToDriverResult ([string]$_.Exception.Message)) }
            $typeMs = ((Ts) - $t1)
            $final = Get-P1SearchEditBox $script:P1Main
            $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$ov)
            Write-Output ('  {0}: units={1} outcome={2} read_back_equal={3} len={4} type_ms={5} guard_call_ms={6} panel_uia_class={7}' -f `
                $case.Label, $case.Text.Length, $outcome, ($final.Text -ceq $case.Text), $final.Len, $typeMs, $editMs, $root.Current.ClassName)
            Assert-P1NoForeignInput
            Close-P1USPanel $ov
            Start-Sleep -Milliseconds 500
            $after = Get-P1SearchEditBox $script:P1Main
            $stillOpen = (Get-WeixinSearchOverlayHwnd) -ne 0
            Write-Output ('    after close: overlay_open={0} box_len={1} total_ms={2}' -f $stillOpen, $after.Len, ((Ts) - $t0))
            if ($stillOpen -or $after.Len -ne 0) { Write-Output '  ABORT: the panel or the box did not reset; nothing else typed'; break }
            $open = $false
        }
        Write-Output ('  composer after the run: {0} (before: {1})' -f (Get-P1USComposerLens $script:P1Main), $composer0)
    }
} finally {
    $ov = Get-WeixinSearchOverlayHwnd
    if ($ov) { Close-P1USPanel $ov }
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
