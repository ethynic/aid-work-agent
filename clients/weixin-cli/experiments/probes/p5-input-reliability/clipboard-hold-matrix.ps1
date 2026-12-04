# Does an open clipboard block other processes, and for whom? A 2x2 matrix: the holder opens the clipboard with a
# NULL handle or with a real window handle; a reader process then tries OpenClipboard(NULL) and OpenClipboard(hwnd)
# while the holder keeps it open. This decides whether a probe's injected hold could have blocked a real
# application's paste. Only the clipboard is touched: a marker text is set for the duration and the text that was
# there before is put back and read back afterwards (in-memory copy only). ASCII only.
#   clipboard-hold-matrix.ps1                 runs both holder modes
#   clipboard-hold-matrix.ps1 -Role holder ... used internally by the script itself
param(
    [ValidateSet('parent','holder')][string]$Role = 'parent',
    [ValidateSet('null','window')][string]$HolderMode = 'null',
    [int]$HoldMs = 3000,
    [string]$ReadyFile = ''
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -Namespace P1M -Name Native -MemberDefinition @'
[DllImport("user32.dll", SetLastError=true)] public static extern bool OpenClipboard(IntPtr h);
[DllImport("user32.dll", SetLastError=true)] public static extern bool CloseClipboard();
[DllImport("user32.dll")] public static extern IntPtr GetClipboardData(uint f);
[DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint f);
'@
$zero = [IntPtr]::Zero
$hostForm = New-Object System.Windows.Forms.Form
$hostHwnd = $hostForm.Handle     # a real window handle of this process

if ($Role -eq 'holder') {
    $handle = if ($HolderMode -eq 'window') { $hostHwnd } else { $zero }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $opened = $false
    # Listeners open the clipboard right after a change: keep trying, like any real reader would.
    while (-not $opened -and $clock.ElapsedMilliseconds -lt 10000) { $opened = [P1M.Native]::OpenClipboard($handle); if (-not $opened) { Start-Sleep -Milliseconds 10 } }
    [IO.File]::WriteAllText($ReadyFile, ('opened={0} after_ms={1}' -f $opened, $clock.ElapsedMilliseconds))
    Start-Sleep -Milliseconds $HoldMs
    if ($opened) { $null = [P1M.Native]::CloseClipboard() }
    exit 0
}

function Set-P1MText([string]$Text, [int]$TimeoutMs) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        try { [Windows.Forms.Clipboard]::SetText($Text); return } catch {}
        Start-Sleep -Milliseconds 100
    } while ($clock.ElapsedMilliseconds -lt $TimeoutMs)
    throw ('clipboard write failed within {0} ms' -f $TimeoutMs)
}
$saved = $null; $hadText = $false
for ($i = 0; $i -lt 50 -and -not $hadText; $i++) { try { $hadText = [Windows.Forms.Clipboard]::ContainsText() } catch {}; if (-not $hadText) { Start-Sleep -Milliseconds 100 } }
if ($hadText) { $saved = [Windows.Forms.Clipboard]::GetText() }
else { Write-Output 'refuse: the clipboard holds no readable text before the run; not replaced'; exit 2 }
try {
    foreach ($mode in @('null','window')) {
        Set-P1MText 'P1-HOLD-MATRIX' 15000
        Start-Sleep -Milliseconds 400     # let the listeners' burst after the change settle before the holder starts
        $ready = Join-Path $env:TEMP ('aid-weixin-p1-hold-' + [Guid]::NewGuid().ToString('N') + '.txt')
        $args = '-NoProfile -STA -ExecutionPolicy Bypass -File "{0}" -Role holder -HolderMode {1} -HoldMs {2} -ReadyFile "{3}"' -f $PSCommandPath, $mode, $HoldMs, $ready
        $holder = Start-Process -FilePath 'powershell.exe' -ArgumentList $args -WindowStyle Hidden -PassThru
        for ($i = 0; $i -lt 200 -and -not (Test-Path -LiteralPath $ready); $i++) { Start-Sleep -Milliseconds 50 }
        if (-not (Test-Path -LiteralPath $ready)) { try { $holder.Kill() } catch {}; Write-Output ('holder {0}: did not become ready' -f $mode); continue }
        $info = [IO.File]::ReadAllText($ready)
        Start-Sleep -Milliseconds 400     # the holder's own open made the listeners retry: let that settle too
        $rNull = 0; $rHwnd = 0; $dNull = 0; $dHwnd = 0; $n = 0
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while ($clock.ElapsedMilliseconds -lt ($HoldMs - 1500)) {
            $n++
            if ([P1M.Native]::OpenClipboard($zero)) {
                $rNull++
                if ([P1M.Native]::GetClipboardData(13) -ne [IntPtr]::Zero) { $dNull++ }
                $null = [P1M.Native]::CloseClipboard()
            }
            if ([P1M.Native]::OpenClipboard($hostHwnd)) {
                $rHwnd++
                if ([P1M.Native]::GetClipboardData(13) -ne [IntPtr]::Zero) { $dHwnd++ }
                $null = [P1M.Native]::CloseClipboard()
            }
            Start-Sleep -Milliseconds 20
        }
        $null = $holder.WaitForExit(15000)
        Remove-Item -LiteralPath $ready -ErrorAction SilentlyContinue
        Write-Output ('holder={0,-6} ({1}) reader: OpenClipboard(NULL) ok {2}/{3} with text {4}/{3}; OpenClipboard(hwnd) ok {5}/{3} with text {6}/{3}' -f $mode, $info, $rNull, $n, $dNull, $rHwnd, $dHwnd)
        Start-Sleep -Milliseconds 600
    }
} finally {
    if ($null -ne $saved) {
        $clock = [Diagnostics.Stopwatch]::StartNew(); $ok = $false
        while (-not $ok -and $clock.ElapsedMilliseconds -lt 60000) {
            try { [Windows.Forms.Clipboard]::SetText($saved); if ([Windows.Forms.Clipboard]::GetText() -ceq $saved) { $ok = $true; break } } catch {}
            Start-Sleep -Milliseconds 250
        }
        Write-Output ('clipboard text restored: ok={0} after={1} ms length={2}' -f $ok, $clock.ElapsedMilliseconds, $saved.Length)
    }
}
