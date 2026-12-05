# Cross-process clipboard availability experiment (no WeChat involved; clipboard text saved and restored).
# Owner: sets a marker text, then idles for a while either WITHOUT pumping window messages (Start-Sleep)
#        or WITH pumping (WinForms DoEvents). Reader: a separate process reads the clipboard as soon as the
#        trial flag changes, using raw Win32, and logs length + latency. Content printed is the marker only.
param(
    [Parameter(Mandatory)][ValidateSet('owner','reader')][string]$Role,
    [Parameter(Mandatory)][string]$FlagDir,
    [ValidateSet('nosleep','pump')][string]$Mode = 'nosleep',
    [int]$Trials = 10,
    [int]$HoldMs = 1500,
    [ValidateSet('win32','ole')][string]$ReaderKind = 'win32'
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -Namespace P1X -Name Native -MemberDefinition @'
[DllImport("user32.dll", SetLastError=true)] public static extern bool OpenClipboard(IntPtr h);
[DllImport("user32.dll")] public static extern bool CloseClipboard();
[DllImport("user32.dll")] public static extern IntPtr GetClipboardData(uint fmt);
[DllImport("kernel32.dll")] public static extern IntPtr GlobalLock(IntPtr h);
[DllImport("kernel32.dll")] public static extern bool GlobalUnlock(IntPtr h);
[DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
'@
function Read-ClipText([int]$RetryMs) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        if ([P1X.Native]::OpenClipboard([IntPtr]::Zero)) {
            try {
                $h = [P1X.Native]::GetClipboardData(13)
                if ($h -eq [IntPtr]::Zero) { return @{ ok = $false; why = 'no_unicode_text'; ms = $sw.ElapsedMilliseconds } }
                $p = [P1X.Native]::GlobalLock($h)
                try { $s = [Runtime.InteropServices.Marshal]::PtrToStringUni($p) } finally { [void][P1X.Native]::GlobalUnlock($h) }
                return @{ ok = $true; text = $s; ms = $sw.ElapsedMilliseconds }
            } finally { [void][P1X.Native]::CloseClipboard() }
        }
        if ($sw.ElapsedMilliseconds -gt $RetryMs) { return @{ ok = $false; why = 'open_failed'; ms = $sw.ElapsedMilliseconds } }
        Start-Sleep -Milliseconds 5
    }
}
$flag = Join-Path $FlagDir 'trial.flag'
$stop = Join-Path $FlagDir 'stop.flag'
$results = Join-Path $FlagDir 'results.log'
# The flag files are polled by another process while they are being rewritten: always open with
# FileShare.ReadWrite, otherwise the reader can hit a sharing violation on a half-written flag.
function Read-P1Flag([string]$Path) {
    $fs = [IO.File]::Open($Path, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try { $sr = New-Object IO.StreamReader($fs); try { return $sr.ReadToEnd() } finally { $sr.Dispose() } } finally { $fs.Dispose() }
}
function Write-P1Flag([string]$Path, [string]$Value) {
    $fs = [IO.File]::Open($Path, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)
    try { $bytes = [Text.Encoding]::UTF8.GetBytes($Value); $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Dispose() }
}

if ($Role -eq 'reader') {
    if ($ReaderKind -eq 'ole') { Add-Type -AssemblyName System.Windows.Forms }
    $seen = ''
    while (-not (Test-Path $stop)) {
        $now = ''
        try { $now = (Read-P1Flag $flag).Trim() } catch {}
        if ($now -and $now -ne $seen) {
            $seen = $now
            if ($ReaderKind -eq 'ole') {
                # OLE data-object path (what a Qt application uses): cross-process COM call into the owner.
                $sw = [Diagnostics.Stopwatch]::StartNew()
                $s = $null
                try { $s = [Windows.Forms.Clipboard]::GetText() } catch {}
                $ms = $sw.ElapsedMilliseconds
                $expect = 'P1-X-' + $now
                $verdict = if ($null -eq $s) { 'ole_read_null' } elseif ($s -ceq $expect) { 'EXACT' } else { 'len=' + $s.Length }
                $r = @{ ok = ($null -ne $s); ms = $ms }
            } else {
                $r = Read-ClipText 3000
                $expect = 'P1-X-' + $now
                $verdict = if ($r.ok -and $r.text -ceq $expect) { 'EXACT' } elseif ($r.ok) { 'len=' + $r.text.Length } else { $r.why }
            }
            [IO.File]::AppendAllText($results, ('trial {0} read={1} ms={2}' -f $now, $verdict, $r.ms) + "`r`n")
        }
        Start-Sleep -Milliseconds 5
    }
    return
}

Add-Type -AssemblyName System.Windows.Forms
$saved = $null
try { if ([Windows.Forms.Clipboard]::ContainsText()) { $saved = [Windows.Forms.Clipboard]::GetText() } } catch {}
try {
    for ($i = 1; $i -le $Trials; $i++) {
        Write-P1Flag $flag ''
        Start-Sleep -Milliseconds 400
        $text = 'P1-X-' + $i
        [Windows.Forms.Clipboard]::SetText($text)
        Write-P1Flag $flag ([string]$i)
        $sw = [Diagnostics.Stopwatch]::StartNew()
        while ($sw.ElapsedMilliseconds -lt $HoldMs) {
            if ($Mode -eq 'pump') { [Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 5 }
            else { Start-Sleep -Milliseconds 20 }
        }
    }
} finally {
    # Stop the reader first, then put the user's clipboard text back (retried: the reader or another process
    # may hold the clipboard open for a moment).
    Write-P1Flag $stop 'stop'
    if ($null -ne $saved) {
        $restored = $false
        for ($i = 0; $i -lt 20 -and -not $restored; $i++) {
            try { [Windows.Forms.Clipboard]::SetText($saved); $restored = $true } catch { Start-Sleep -Milliseconds 100 }
        }
        Write-Output ('clipboard text restored: {0}' -f $restored)
    }
}
