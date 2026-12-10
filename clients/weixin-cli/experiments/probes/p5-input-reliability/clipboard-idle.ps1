# Idle clipboard observation, read-only: sample the clipboard sequence number and owner for N ms.
# No clipboard content is read. No window is activated.
param([int]$Ms = 6000, [int]$IntervalMs = 50)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -Namespace P1C -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
[DllImport("user32.dll")] public static extern IntPtr GetClipboardOwner();
[DllImport("user32.dll")] public static extern IntPtr GetOpenClipboardWindow();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
'@
function Get-P1OwnerName([IntPtr]$h) {
    if ($h -eq [IntPtr]::Zero) { return '<none>' }
    $procId = [uint32]0
    [void][P1C.Native]::GetWindowThreadProcessId($h, [ref]$procId)
    try { return (Get-Process -Id $procId -ErrorAction Stop).ProcessName + '#' + $procId } catch { return 'pid#' + $procId }
}
$clock = [Diagnostics.Stopwatch]::StartNew()
$last = [P1C.Native]::GetClipboardSequenceNumber()
Write-Output ('t+0 seq={0} owner={1} open_by={2}' -f $last, (Get-P1OwnerName ([P1C.Native]::GetClipboardOwner())), (Get-P1OwnerName ([P1C.Native]::GetOpenClipboardWindow())))
$changes = 0
while ($clock.ElapsedMilliseconds -lt $Ms) {
    Start-Sleep -Milliseconds $IntervalMs
    $now = [P1C.Native]::GetClipboardSequenceNumber()
    if ($now -ne $last) {
        $changes++
        Write-Output ('t+{0} seq {1}->{2} owner={3}' -f $clock.ElapsedMilliseconds, $last, $now, (Get-P1OwnerName ([P1C.Native]::GetClipboardOwner())))
        $last = $now
    }
}
Write-Output ('idle observation: changes={0} over {1} ms' -f $changes, $Ms)
