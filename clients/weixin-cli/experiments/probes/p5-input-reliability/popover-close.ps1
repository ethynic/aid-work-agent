# Inspect an open WeChat search popover (lengths/flags only, no content printed) and close it with ESC.
# If the search box holds text that is not the expected target, its length is reported but never printed.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [ValidateSet('helper','group')][string]$Target = 'group',
    [int]$MaxEsc = 3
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
$main = [int64](Resolve-WeixinMainWindowHwnd)
$procId = (Get-WindowIdentityByHwnd $main).ProcessId
$overlay = Get-WeixinSearchOverlayHwnd
$fg = [P1.Native]::GetForegroundWindow().ToInt64()
Write-Output ('main={0} overlay={1} weixin_is_foreground={2}' -f $main, $overlay, ($fg -eq $main))
$edits = @(Get-WeixinNativeElements $main ([Windows.Automation.AutomationElement]::ClassNameProperty) 'mmui::XValidatorTextEdit')
foreach ($e in $edits) {
    $v = $null; $value = $null
    if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { $value = [string]$v.Current.Value }
    $len = if ($null -ne $value) { $value.Length } else { -1 }
    Write-Output ('search box: value_len={0} equals_target={1} focus={2}' -f $len, ($value -ceq $script:P1Target), $e.Current.HasKeyboardFocus)
}
if ($overlay -eq 0) { Write-Output 'no popover to close'; exit 0 }
if ($fg -ne $main) { Write-Output 'WeChat is not in the foreground; not sending keys'; exit 0 }
$session = @{Handle=$main;ProcessId=$procId;Title=$script:P1Target}
for ($i = 1; $i -le $MaxEsc; $i++) {
    if ((Get-WeixinSearchOverlayHwnd) -eq 0) { break }
    if ($null -eq (Get-WeixinNativeSearchEdit $session)) { Write-Output 'search box lost focus; stop sending keys'; break }
    try { Send-WeixinKeyChord @('ESC') { $null -ne (Get-WeixinNativeSearchEdit $session) }; Write-Output ('esc {0} sent' -f $i) } catch { Write-Output ('esc {0} not sent: {1}' -f $i, $_.Exception.Message); break }
    Start-Sleep -Milliseconds 500
}
Write-Output ('overlay after={0}' -f (Get-WeixinSearchOverlayHwnd))
