# Read-only: state of the currently open chat in WeChat (lengths and flags only, no content printed).
param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
$main = [int64](Resolve-WeixinMainWindowHwnd)
$procId = (Get-WindowIdentityByHwnd $main).ProcessId
$hani = [string]::Join('', @([char]0x54C8, [char]0x5C3C))
$helper = [string]::Join('', @([char]0x6587,[char]0x4EF6,[char]0x4F20,[char]0x8F93,[char]0x52A9,[char]0x624B))
Write-Output ('weixin_is_foreground={0} overlay={1}' -f ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $main), (Get-WeixinSearchOverlayHwnd))
$title = Get-WeixinNativeTitleInfo @{Handle=$main;ProcessId=$procId;Title=$hani}
if ($title) { Write-Output ('current chat: is_hani={0} is_helper={1} is_group={2} title_len={3}' -f ($title.title -ceq $hani), ($title.title -ceq $helper), $title.is_group, $title.title.Length) } else { Write-Output 'current chat: no title' }
$composer = @(Get-WeixinNativeElements $main ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
    Where-Object { $_.Current.ProcessId -eq $procId -and $_.Current.ClassName -ceq 'mmui::ChatInputField' })
Write-Output ('composer count={0}' -f $composer.Count)
foreach ($c in $composer) {
    $v = $null; $len = -1
    if ($c.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { $len = ([string]$v.Current.Value).Length }
    Write-Output ('  draft_len={0} focused={1}' -f $len, $c.Current.HasKeyboardFocus)
}
$dump = @(Get-WeixinUiaDump -Hwnd $main)
Write-Output ('uia nodes={0}' -f $dump.Count)
