# Read-only timing of the production window enumeration used by Get-WeixinSearchOverlayHwnd. No WeChat interaction.
param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
Initialize-WeixinProbeWin32
$clock = [Diagnostics.Stopwatch]::StartNew()
$total = 0; $visible = 0
$cb = [WeixinProbeWin32+EnumWindowsProc]{ param($h, $p) $script:total++; if ([WeixinProbeWin32]::IsWindowVisible($h)) { $script:visible++ }; return $true }
[void][WeixinProbeWin32]::EnumWindows($cb, [IntPtr]::Zero)
Write-Output ('EnumWindows with a no-op callback: total={0} visible={1} ms={2}' -f $total, $visible, $clock.ElapsedMilliseconds)
$clock.Restart()
$null = Get-VisibleWindowList
Write-Output ('Get-VisibleWindowList (production): ms={0}' -f $clock.ElapsedMilliseconds)
$clock.Restart()
$null = Get-WeixinSearchOverlayHwnd
Write-Output ('Get-WeixinSearchOverlayHwnd (production): ms={0}' -f $clock.ElapsedMilliseconds)
# Per-window cost of what the production list does for every visible window: process lookup, Path and
# MainWindowHandle. Reports the total and the five slowest processes.
$clock.Restart()
$costs = foreach ($w in @(Get-VisibleWindowList)) {
    $t0 = $clock.ElapsedMilliseconds
    $identity = Get-WindowIdentityByHwnd ([int64]$w.Hwnd)
    $name = 'pid' + $identity.ProcessId
    try { $p = Get-Process -Id $identity.ProcessId -ErrorAction Stop; $null = $p.Path; $null = $p.MainWindowHandle; $name = $p.ProcessName } catch {}
    [pscustomobject]@{ Name = $name; Ms = ($clock.ElapsedMilliseconds - $t0) }
}
Write-Output ('per-window lookup for {0} visible windows: total_ms={1}' -f @($costs).Count, $clock.ElapsedMilliseconds)
foreach ($c in @($costs | Sort-Object Ms -Descending | Select-Object -First 5)) { Write-Output ('  slowest: {0} ms={1}' -f $c.Name, $c.Ms) }
