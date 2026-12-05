# Bring back the window that was in front before a run (same AttachThreadInput approach as the driver's
# activation). Without -Hwnd it only prints the current foreground window handle, so a caller can capture it
# before a run. No WeChat interaction.
#   restore-foreground.ps1
#   restore-foreground.ps1 -Hwnd <handle> [-OnlyIfForegroundProcess <process name>]
# -OnlyIfForegroundProcess: restore only while the foreground still belongs to that process (the application a
# run activated). When the user has moved on to another application, the foreground is theirs and is left alone.
param([int64]$Hwnd = 0, [string[]]$OnlyIfForegroundProcess = @())
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -Namespace P1F -Name Native -MemberDefinition @'
public delegate bool EnumWindowsProc(IntPtr h, IntPtr p);
[DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
[DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
[DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
[DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool v);
'@
if ($Hwnd -le 0) { Write-Output ([P1F.Native]::GetForegroundWindow().ToInt64()); exit 0 }
if (-not [P1F.Native]::IsWindow([IntPtr]$Hwnd)) { Write-Output 'restore-foreground: window gone'; exit 0 }
if ($OnlyIfForegroundProcess.Count -gt 0 -and [P1F.Native]::GetForegroundWindow().ToInt64() -ne $Hwnd) {
    $foregroundProcessId = [uint32]0
    [void][P1F.Native]::GetWindowThreadProcessId([P1F.Native]::GetForegroundWindow(), [ref]$foregroundProcessId)
    $foregroundName = ''
    try { $foregroundName = (Get-Process -Id $foregroundProcessId -ErrorAction Stop).ProcessName } catch {}
    if ($OnlyIfForegroundProcess -cnotcontains $foregroundName) {
        Write-Output ('restore-foreground: LEFT (the foreground belongs to another application: {0})' -f $foregroundName)
        exit 0
    }
}
if ([P1F.Native]::IsIconic([IntPtr]$Hwnd)) { [void][P1F.Native]::ShowWindow([IntPtr]$Hwnd, 9) }
$settled = $false
for ($attempt = 0; $attempt -lt 4 -and -not $settled; $attempt++) {
    $attached = @()
    $current = [uint32][P1F.Native]::GetCurrentThreadId()
    $targetPid = [uint32]0
    $target = [P1F.Native]::GetWindowThreadProcessId([IntPtr]$Hwnd, [ref]$targetPid)
    $foregroundPid = [uint32]0
    $foreground = [P1F.Native]::GetWindowThreadProcessId([P1F.Native]::GetForegroundWindow(), [ref]$foregroundPid)
    try {
        foreach ($thread in @($foreground, $target)) {
            if ($thread -and $thread -ne $current -and $attached -notcontains $thread -and [P1F.Native]::AttachThreadInput($current, $thread, $true)) { $attached += $thread }
        }
        [void][P1F.Native]::BringWindowToTop([IntPtr]$Hwnd)
        [void][P1F.Native]::SetActiveWindow([IntPtr]$Hwnd)
        [void][P1F.Native]::SetForegroundWindow([IntPtr]$Hwnd)
    } finally {
        [array]::Reverse($attached)
        foreach ($thread in $attached) { [void][P1F.Native]::AttachThreadInput($current, $thread, $false) }
    }
    # WeChat re-activates its own window shortly after its last interaction: only a settled result counts.
    Start-Sleep -Milliseconds 800
    $settled = ([P1F.Native]::GetForegroundWindow().ToInt64() -eq $Hwnd)
}
if ($settled) { Write-Output ('restore-foreground: OK hwnd={0}' -f $Hwnd); exit 0 }
Write-Output 'restore-foreground: FAILED'
