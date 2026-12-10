# Navigation only: open one named conversation through the PRODUCTION native-search function (the one the send
# driver uses) and verify that the selected session carries the target title. Nothing is typed into the composer
# and nothing is sent. ASCII only; the target name is passed in as an argument.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [Parameter(Mandatory)][string]$TargetName,
    [ValidateSet('friend','group','other')][string]$TargetType = 'other',
    [int]$MinIdleMs = 1500   # the machine must have been quiet this long, or WeChat is not brought to the front
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
Initialize-WeixinProbeWin32   # the production functions use the probe's P/Invoke helpers (same as the other probes)
Set-WeixinProbeDpiContext

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 1 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
try {
    $t0 = Ts
    $session = Open-WeixinNativeSearchTarget -TargetName $TargetName -TargetType $TargetType
    Assert-WeixinNativeSelectedSession $session
    $titleOk = [string]::Equals([string]$session.Title, $TargetName, [StringComparison]::Ordinal)
    Write-Output ('OPENED title_ok={0} ms={1}' -f $titleOk, ((Ts) - $t0))
    if (-not $titleOk) { exit 1 }
} catch {
    Write-Output ('ERROR {0}' -f $_.Exception.Message)
    exit 1
} finally {
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
