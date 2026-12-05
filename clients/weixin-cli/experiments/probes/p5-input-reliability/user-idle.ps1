# Print how many milliseconds ago the last keyboard or mouse input happened. With -MinIdleMs exit 1 when input
# is more recent than that, so a probe that would bring WeChat to the front can refuse to start while the user
# is typing. Touches no window. ASCII only.
param([int]$MinIdleMs = 0)
$ErrorActionPreference = 'Stop'
Add-Type -Namespace P1Idle -Name Native -MemberDefinition @'
[StructLayout(LayoutKind.Sequential)] public struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
[DllImport("user32.dll")] public static extern bool GetLastInputInfo(ref LASTINPUTINFO p);
'@
$info = New-Object P1Idle.Native+LASTINPUTINFO
$info.cbSize = 8
$null = [P1Idle.Native]::GetLastInputInfo([ref]$info)
$idle = (([int64][Environment]::TickCount -band 0xFFFFFFFFL) - [int64]$info.dwTime)
Write-Output $idle
if ($MinIdleMs -gt 0 -and $idle -lt $MinIdleMs) { exit 1 }
