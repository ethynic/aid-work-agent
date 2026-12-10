# Preview only: build the input-only copy of the production send driver and show what changed. No WeChat access.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
$sealed = New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')
Write-Output ('original sha256={0}' -f $sealed.OriginalHash)
foreach ($pair in @(@('Functions', $sealed.Functions), @('Main', $sealed.Main))) {
    $errs = $null
    $null = [System.Management.Automation.Language.Parser]::ParseInput($pair[1], [ref]$null, [ref]$errs)
    Write-Output ('{0}: chars={1} parse_errors={2}' -f $pair[0], $pair[1].Length, @($errs).Count)
    foreach ($e in @($errs | Select-Object -First 5)) { Write-Output ('  L{0}: {1}' -f $e.Extent.StartLineNumber, $e.Message) }
}
Write-Output 'function names in Functions part:'
[regex]::Matches($sealed.Functions, '(?m)^function ([A-Za-z-]+)') | ForEach-Object { Write-Output ('  ' + $_.Groups[1].Value) }
Write-Output '--- sealed Main (tail, from the exact-text check) ---'
$idx = $sealed.Main.IndexOf('    Assert-WeixinSameSendComposer $session $composer $text -RequireFocus')
if ($idx -lt 0) { Write-Output 'exact-text check line not found' } else { Write-Output $sealed.Main.Substring($idx) }
