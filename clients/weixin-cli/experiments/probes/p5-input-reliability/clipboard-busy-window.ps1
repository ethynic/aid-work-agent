# Who else opens the clipboard, and when? Clipboard listeners (remote-desktop clients, input methods, clipboard
# history, managers) open the clipboard after each change to read it, and a paste or read that runs inside such an
# interval gets nothing. This probe sets a marker text N times and measures the intervals in which the clipboard
# cannot be opened. It touches no application.
#   -Mode dense  (default): after each change, try OpenClipboard(NULL)/CloseClipboard about once per millisecond
#                 for -WindowMs and log every failure with its offset, duration and the opening window.
#   -Mode single: after each change, make exactly ONE open attempt at each delay in -OffsetsMs (-Runs samples
#                 each). One attempt per change hardly disturbs the listeners: the failure rate at a delay is the
#                 risk of a paste whose consumer opens the clipboard that many milliseconds after the write.
# The text on the clipboard before the run is put back and read back afterwards (in-memory copy only). When the
# clipboard holds non-text data the probe refuses to run unless -AllowNonTextOverwrite is given. ASCII only.
#   clipboard-busy-window.ps1 -Mode dense -Runs 40 -WindowMs 300
#   clipboard-busy-window.ps1 -Mode single -Runs 25 -OffsetsMs 2,5,10,20,50,100
param(
    [ValidateSet('dense','single')][string]$Mode = 'dense',
    [int]$Runs = 40,
    [int]$WindowMs = 300,
    [string]$OffsetsMs = '2,5,10,20,50,100',   # comma separated: powershell.exe -File passes it as one string
    [int]$GapMs = 200,
    [switch]$AllowNonTextOverwrite
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -Namespace P1B -Name Native -MemberDefinition @'
[DllImport("user32.dll", SetLastError=true)] public static extern bool OpenClipboard(IntPtr h);
[DllImport("user32.dll", SetLastError=true)] public static extern bool CloseClipboard();
[DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
[DllImport("user32.dll")] public static extern IntPtr GetOpenClipboardWindow();
[DllImport("user32.dll")] public static extern uint EnumClipboardFormats(uint f);
[DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h, System.Text.StringBuilder s, int n);
'@
$zero = [IntPtr]::Zero
$spin1ms = [Diagnostics.Stopwatch]::Frequency / 1000
function Test-P1BHasAnyFormat {
    for ($i = 0; $i -lt 50; $i++) {
        if ([P1B.Native]::OpenClipboard($zero)) {
            try { return ([P1B.Native]::EnumClipboardFormats([uint32]0) -ne 0) } finally { $null = [P1B.Native]::CloseClipboard() }
        }
        Start-Sleep -Milliseconds 100
    }
    throw 'the clipboard could not be opened within 5 s'
}
# WinForms SetText gives up after about one second of a busy clipboard. The clipboard on this machine is opened
# by several listeners after every change, sometimes for seconds, so keep trying. -NoReadBack is for the timed
# marker writes: the clock starts when the write returns, and a read right after a write can itself miss.
function Set-P1BText([string]$Text, [int]$TimeoutMs, [switch]$NoReadBack) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        try {
            [Windows.Forms.Clipboard]::SetText($Text)
            if ($NoReadBack) { return }
            if ([Windows.Forms.Clipboard]::GetText() -ceq $Text) { return $clock.ElapsedMilliseconds }
        } catch {}
        Start-Sleep -Milliseconds 100
    } while ($clock.ElapsedMilliseconds -lt $TimeoutMs)
    throw ('clipboard write not confirmed within {0} ms' -f $TimeoutMs)
}
function Wait-P1BFree([Diagnostics.Stopwatch]$Since) {
    # Called right after a failed open: keep trying without pause; reports the opening window and how long it stayed.
    $t0 = $Since.ElapsedMilliseconds
    $holder = [P1B.Native]::GetOpenClipboardWindow().ToInt64()
    $opened = $false; $timedOut = $false
    while ($true) {
        if ([P1B.Native]::OpenClipboard($zero)) { $opened = $true; break }
        if (($Since.ElapsedMilliseconds - $t0) -gt 3000) { $timedOut = $true; break }
    }
    if ($opened) { $null = [P1B.Native]::CloseClipboard() }
    return [pscustomobject]@{ OffsetMs = $t0; DurationMs = $(if ($timedOut) { -1 } else { $Since.ElapsedMilliseconds - $t0 }); HolderHwnd = $holder }
}
function Get-P1BHolderName([int64]$Hwnd) {
    if ($Hwnd -eq 0) { return '(no window handle)' }
    $p = [uint32]0
    if (-not [P1B.Native]::IsWindow([IntPtr]$Hwnd)) { return 'hwnd {0} (window gone)' -f $Hwnd }
    $null = [P1B.Native]::GetWindowThreadProcessId([IntPtr]$Hwnd, [ref]$p)
    $sb = New-Object System.Text.StringBuilder 256
    $null = [P1B.Native]::GetClassName([IntPtr]$Hwnd, $sb, 256)
    $name = ''; try { $name = (Get-Process -Id $p -ErrorAction Stop).ProcessName } catch {}
    return '{0} [{1}]' -f $name, $sb.ToString()
}
# The owner of each distinct opening window. Windows that live across runs are identified afterwards; handles used
# only once are gone by then.
function Get-P1BHolderNames([object[]]$Intervals) {
    $map = @{}
    foreach ($g in ($Intervals | Group-Object HolderHwnd)) { $map[[int64]$g.Name] = Get-P1BHolderName ([int64]$g.Name) }
    return $map
}

# Text on the clipboard before the run. ContainsText reports "no text" while another window has the clipboard
# open, so it is retried; non-text data is not replaced without -AllowNonTextOverwrite.
$hadText = $false
for ($i = 0; $i -lt 20 -and -not $hadText; $i++) { try { $hadText = [Windows.Forms.Clipboard]::ContainsText() } catch {}; if (-not $hadText) { Start-Sleep -Milliseconds 100 } }
$wasEmpty = $false
if ($hadText) { $saved = [Windows.Forms.Clipboard]::GetText() }
else {
    $hasOtherData = Test-P1BHasAnyFormat
    if ($hasOtherData -and -not $AllowNonTextOverwrite) { Write-Output 'refuse: the clipboard holds non-text data; pass -AllowNonTextOverwrite to replace it'; exit 2 }
    $wasEmpty = -not $hasOtherData
}

$intervals = New-Object System.Collections.ArrayList
try {
    if ($Mode -eq 'dense') {
        for ($i = 1; $i -le $Runs; $i++) {
            $null = Set-P1BText ('P1-BUSY-{0}' -f $i) 15000 -NoReadBack
            $sw = [Diagnostics.Stopwatch]::StartNew()
            $busy = @(); $probes = 0; $next = $spin1ms
            while ($sw.ElapsedTicks -lt ($WindowMs * $spin1ms)) {
                if ($sw.ElapsedTicks -lt $next) { continue }
                $next = $sw.ElapsedTicks + $spin1ms
                $probes++
                if ([P1B.Native]::OpenClipboard($zero)) { $null = [P1B.Native]::CloseClipboard() }
                else { $b = Wait-P1BFree $sw; $busy += $b; $null = $intervals.Add($b) }
            }
            $text = if ($busy.Count) { ($busy | ForEach-Object { '{0}+{1}' -f $_.OffsetMs, $_.DurationMs }) -join ' ' } else { 'no busy interval' }
            Write-Output ('run {0,3}: probes={1} busy@offset+ms: {2}' -f $i, $probes, $text)
            Start-Sleep -Milliseconds $GapMs
        }
    } else {
        $offsets = @($OffsetsMs -split ',' | ForEach-Object { [int]$_.Trim() })
        foreach ($offset in $offsets) {
            $failed = 0; $total = 0; $details = @()
            for ($i = 1; $i -le $Runs; $i++) {
                $null = Set-P1BText ('P1-BUSY-{0}' -f $i) 15000 -NoReadBack
                $sw = [Diagnostics.Stopwatch]::StartNew()
                while ($sw.ElapsedTicks -lt ($offset * $spin1ms)) { }
                $total++
                if ([P1B.Native]::OpenClipboard($zero)) { $null = [P1B.Native]::CloseClipboard() }
                else { $failed++; $b = Wait-P1BFree $sw; $null = $intervals.Add($b); $details += ('{0}+{1}' -f $b.OffsetMs, $b.DurationMs) }
                Start-Sleep -Milliseconds $GapMs
            }
            Write-Output ('one open attempt at +{0} ms after the change: failed {1}/{2}{3}' -f $offset, $failed, $total, $(if ($details.Count) { '  (offset+ms: ' + ($details -join ' ') + ')' } else { '' }))
        }
    }
} finally {
    # Put the clipboard back: the saved text, or empty when it was empty. Never give up on a busy clipboard.
    $restoreFailed = $false
    if ($hadText) {
        try { $ms = Set-P1BText $saved 60000; Write-Output ('clipboard text restored: read back after {0} ms' -f $ms) }
        catch { $restoreFailed = $true; Write-Output 'clipboard text restore FAILED: the text that was on the clipboard before the run is lost' }
    } elseif ($wasEmpty) {
        $clock = [Diagnostics.Stopwatch]::StartNew()
        do { try { [Windows.Forms.Clipboard]::Clear(); break } catch {}; Start-Sleep -Milliseconds 100 } while ($clock.ElapsedMilliseconds -lt 60000)
        Write-Output 'clipboard cleared again: it was empty before the run'
    }
}

$all = @($intervals)
Write-Output ('summary: mode={0} runs={1} busy_intervals={2}' -f $Mode, $Runs, $all.Count)
if ($all.Count) {
    $names = Get-P1BHolderNames $all
    foreach ($g in ($all | Group-Object HolderHwnd | Sort-Object Count -Descending)) {
        $dur = @($g.Group | ForEach-Object { $_.DurationMs })
        $long = @($dur | Where-Object { $_ -lt 0 }).Count
        $known = @($dur | Where-Object { $_ -ge 0 })
        Write-Output ('  opener {0,-48} opens={1,4} busy_ms>={2,4} max_ms={3,3} long(>=3s)={4}' -f $names[[int64]$g.Name], $g.Count, (($known | Measure-Object -Sum).Sum), $(if ($known.Count) { ($known | Measure-Object -Maximum).Maximum } else { 0 }), $long)
    }
    $known = @($all | Where-Object { $_.DurationMs -ge 0 })
    $offsets = @($known | ForEach-Object { $_.OffsetMs } | Sort-Object)
    $durations = @($known | ForEach-Object { $_.DurationMs } | Sort-Object)
    Write-Output ('  onset after the change (ms): min={0} median={1} max={2}; duration (ms): median={3} max={4}' -f $offsets[0], $offsets[[int]($offsets.Count / 2)], $offsets[-1], $durations[[int]($durations.Count / 2)], $durations[-1])
}
