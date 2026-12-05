# p5-input-reliability fixture: receiver-harness.ps1
# Drives the PRODUCTION Weixin CLI PowerShell input helpers
# (clients/weixin-cli/drivers/ps1/_common.ps1 + win32-lib.ps1) against the
# key-receiver.ps1 fixture and records what actually arrived at the receiver.
#
# Launch (must be STA for the WinForms clipboard helpers):
#   powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File receiver-harness.ps1 `
#       -DriverDir <clients\weixin-cli\drivers\ps1> -OutDir <dir> [-Only input]
# -DriverDir defaults to the repo drivers\ps1 relative to this script.
#
# Output: <OutDir>\summary.json (cases + totals + environment) and one
# PASS/FAIL line per case. Exit code 0 only if every case passes.
#
# The harness touches ONLY the fixture's two windows: it briefly brings them
# to the foreground (expected on this desktop), restores the previous
# foreground window and the previous clipboard text at the end (never printed).

param(
    [string]$DriverDir = '',
    [Parameter(Mandatory = $true)][string]$OutDir,
    [int]$PasteProbeN = 30,
    # Comma separated case names or groups. 'noclipboard' = the four cases that never read or write the clipboard
    # (focus-stolen, unicode-char, postmessage-char, postmessage-key). 'input' = everything except the two
    # clipboard stress cases. Empty = all cases. The chord cases set a clipboard marker per sub-run, so they need
    # a writable clipboard (saved and restored by the harness). The stress cases write markers about 50 times; on
    # a machine whose clipboard listeners can keep the clipboard open for minutes (seen 2026-12-04, UU remote),
    # run them apart from everything else.
    [string]$Only = ''
)

$ErrorActionPreference = 'Stop'
$script:StartedAt = [DateTime]::UtcNow

# --- driver library ----------------------------------------------------------
if ([string]::IsNullOrWhiteSpace($DriverDir)) {
    # Spec default is <script dir>\..\..\..\drivers\ps1; fixtures sits one
    # level deeper (probes\p5-input-reliability\fixtures), so also accept the
    # four-level path and use whichever actually contains _common.ps1.
    $candidates = @(
        [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..\drivers\ps1')),
        [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..\..\drivers\ps1'))
    )
    foreach ($cand in $candidates) {
        if (Test-Path -LiteralPath (Join-Path $cand '_common.ps1')) { $DriverDir = $cand; break }
    }
}
if ([string]::IsNullOrWhiteSpace($DriverDir) -or
    -not (Test-Path -LiteralPath (Join-Path $DriverDir '_common.ps1'))) {
    throw ('DRIVER_DIR_NOT_FOUND: ' + $DriverDir)
}
. (Join-Path $DriverDir '_common.ps1')
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext

if (-not ('P1HarnessNative' -as [type])) {
    $hCs = @'
using System;
using System.Runtime.InteropServices;
public static class P1HarnessNative {
 [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
 [DllImport("user32.dll", SetLastError = true)] public static extern bool OpenClipboard(IntPtr h);
 [DllImport("user32.dll", SetLastError = true)] public static extern bool CloseClipboard();
 [DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint format);
 [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr GetClipboardData(uint format);
 [DllImport("user32.dll")] public static extern int CountClipboardFormats();
 [DllImport("user32.dll")] public static extern bool EmptyClipboard();
 [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GlobalLock(IntPtr h);
 [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GlobalUnlock(IntPtr h);
}
'@
    Add-Type -TypeDefinition $hCs
}

function Get-ClipboardTextWithRetry {
    # Raw Win32 read that survives a busy clipboard: on this machine msrdc,
    # GameViewer, the Weixin IME and clipboard history open the clipboard
    # dozens of times per second, so WinForms ContainsText/GetText can lie
    # ("no text") while the clipboard is merely locked. Returns the STATE so
    # the caller can tell "no text" apart from "could not look at all".
    param([int]$TimeoutMs = 5000)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt $TimeoutMs) {
        if ([P1HarnessNative]::OpenClipboard([IntPtr]::Zero)) {
            try {
                if ([P1HarnessNative]::IsClipboardFormatAvailable(13)) {
                    $h = [P1HarnessNative]::GetClipboardData(13)
                    if ($h -ne [IntPtr]::Zero) {
                        $p = [P1HarnessNative]::GlobalLock($h)
                        if ($p -ne [IntPtr]::Zero) {
                            try {
                                return @{ state = 'text'; text = [System.Runtime.InteropServices.Marshal]::PtrToStringUni($p) }
                            } finally {
                                [void][P1HarnessNative]::GlobalUnlock($h)
                            }
                        }
                    }
                    return @{ state = 'unknown'; why = 'cf_unicode_text_unreadable' }
                }
                $formats = [int][P1HarnessNative]::CountClipboardFormats()
                if ($formats -gt 0) { return @{ state = 'nontext' } }
                return @{ state = 'empty' }
            } finally {
                [void][P1HarnessNative]::CloseClipboard()
            }
        }
        Start-Sleep -Milliseconds 10
    }
    return @{ state = 'unknown'; why = 'open_failed' }
}

function Clear-ClipboardRaw {
    param([int]$TimeoutMs = 5000)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt $TimeoutMs) {
        if ([P1HarnessNative]::OpenClipboard([IntPtr]::Zero)) {
            try {
                [void][P1HarnessNative]::EmptyClipboard()
            } finally {
                [void][P1HarnessNative]::CloseClipboard()
            }
            return $true
        }
        Start-Sleep -Milliseconds 10
    }
    return $false
}

# --- output layout -----------------------------------------------------------
[System.IO.Directory]::CreateDirectory($OutDir) | Out-Null
$script:LogPath = Join-Path $OutDir 'receiver-log.jsonl'
$script:ReadyPath = Join-Path $OutDir 'receiver-ready.json'
$summaryPath = Join-Path $OutDir 'summary.json'
foreach ($stale in @($script:LogPath, $script:ReadyPath, ($script:ReadyPath + '.error'))) {
    if (Test-Path -LiteralPath $stale) { Remove-Item -LiteralPath $stale -Force }
}

$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:ClipMarker = 'P1-CLIP-BASE-001'
$script:PasteProbeN = [Math]::Max(1, $PasteProbeN)
$script:Cases = New-Object System.Collections.Generic.List[object]

function ConvertTo-AsciiJson([string]$Json) {
    return [regex]::Replace($Json, '[^\x00-\x7F]', { param($m) ('\u{0:x4}' -f [int][char]$m.Value) })
}

# --- receiver process --------------------------------------------------------
$script:HoldEventName = 'Local\P1Hold_' + [Guid]::NewGuid().ToString('N')
$script:HoldEvent = New-Object System.Threading.EventWaitHandle(
    $false, [System.Threading.EventResetMode]::ManualReset, $script:HoldEventName)

function Start-Receiver {
    $rxScript = Join-Path $PSScriptRoot 'key-receiver.ps1'
    $psExe = Join-Path $PSHOME 'powershell.exe'
    $rxArgs = @(
        '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File',
        ('"{0}"' -f $rxScript),
        '-LogPath', ('"{0}"' -f $script:LogPath),
        '-ReadyFile', ('"{0}"' -f $script:ReadyPath),
        '-EventName', ('"{0}"' -f $script:HoldEventName)
    )
    $proc = Start-Process -FilePath $psExe -ArgumentList $rxArgs -WindowStyle Hidden -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($proc.HasExited) { break }
        if (Test-Path -LiteralPath $script:ReadyPath) {
            try {
                $ready = [System.IO.File]::ReadAllText($script:ReadyPath) | ConvertFrom-Json
            } catch { $ready = $null }
            if (($null -ne $ready) -and ([int64]$ready.a_form -gt 0)) {
                return @{ proc = $proc; ready = $ready }
            }
        }
        Start-Sleep -Milliseconds 100
    }
    $errFile = $script:ReadyPath + '.error'
    $why = 'ready file timeout'
    if ($proc.HasExited) { $why = ('receiver exited code {0}' -f $proc.ExitCode) }
    if (Test-Path -LiteralPath $errFile) { $why = [System.IO.File]::ReadAllText($errFile) }
    throw ('RECEIVER_START_FAILED: ' + $why)
}

# --- log access --------------------------------------------------------------
$script:LogCache = $null
$script:LogCacheCount = 0

function Read-LogLines {
    if (-not (Test-Path -LiteralPath $script:LogPath)) { return @() }
    $lines = $null
    try {
        # The receiver holds the log open for writing; open with matching
        # sharing rights or every read fails with "file in use".
        $fs = New-Object System.IO.FileStream($script:LogPath,
            [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read,
            [System.IO.FileShare]::ReadWrite)
        try {
            $reader = New-Object System.IO.StreamReader($fs)
            try { $content = $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $fs.Dispose() }
        $lines = @($content -split "`r?`n" | Where-Object { $_ -ne '' })
    } catch { return @() }
    if (($null -ne $script:LogCache) -and ($lines.Count -lt $script:LogCacheCount)) {
        $script:LogCache.Clear()
        $script:LogCacheCount = 0
    }
    if ($null -eq $script:LogCache) {
        $script:LogCache = New-Object System.Collections.Generic.List[object]
        $script:LogCacheCount = 0
    }
    $safeCount = $lines.Count
    if ($safeCount -gt 0) {
        # The receiver appends whole lines with AutoFlush, but a poll can land
        # mid-write: exclude an unparseable last line and retry it next poll.
        $lastOk = $false
        try { $null = ($lines[$safeCount - 1] | ConvertFrom-Json); $lastOk = $true } catch { $lastOk = $false }
        if (-not $lastOk) { $safeCount-- }
    }
    if ($safeCount -gt $script:LogCacheCount) {
        for ($i = $script:LogCacheCount; $i -lt $safeCount; $i++) {
            try { $script:LogCache.Add(($lines[$i] | ConvertFrom-Json)) } catch {}
        }
        $script:LogCacheCount = $safeCount
    }
    return $script:LogCache.ToArray()
}

function Wait-Log {
    # Poll the receiver JSONL for the first record matching $Predicate that is
    # newer than $AfterIndex. $AfterIndex is the index of the LAST record
    # already consumed; scanning starts at AfterIndex + 1. Callers must pass
    # the consumed record's index, never index + 1, or the very next record
    # can be skipped. With -Pump the polling loop also pumps the harness
    # (clipboard-owner) thread message queue via DoEvents.
    param(
        [Parameter(Mandatory = $true)][scriptblock]$Predicate,
        [int]$TimeoutMs = 5000,
        [int]$AfterIndex = -1,
        [switch]$Pump
    )
    $deadline = [DateTime]::UtcNow.AddMilliseconds([Math]::Max(1, $TimeoutMs))
    while ($true) {
        $recs = Read-LogLines
        for ($i = $AfterIndex + 1; $i -lt $recs.Count; $i++) {
            $hit = $false
            try { $hit = (& $Predicate $recs[$i]) } catch { $hit = $false }
            if ($hit) { return @{ found = $true; index = $i; record = $recs[$i] } }
        }
        if ([DateTime]::UtcNow -ge $deadline) {
            return @{ found = $false; index = -1; record = $null }
        }
        if ($Pump) {
            [System.Windows.Forms.Application]::DoEvents()
            Start-Sleep -Milliseconds 5
        } else {
            Start-Sleep -Milliseconds 10
        }
    }
}

function Get-LogWindow([int]$FromIndex) {
    $recs = Read-LogLines
    if ($FromIndex -lt 0) { $FromIndex = 0 }
    if ($FromIndex -ge $recs.Count) { return @() }
    return @($recs[$FromIndex..($recs.Count - 1)])
}

function Invoke-Receiver {
    param([Parameter(Mandatory = $true)][int]$Msg, [int]$WParam = 0)
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$script:AFormHwnd, [uint32]$Msg, [IntPtr]$WParam, [IntPtr]::Zero)
}

function Invoke-FocusA([int]$AfterIndex) {
    Invoke-Receiver -Msg 0x8003 -WParam 0
    return (Wait-Log -Predicate { param($x)
        (($x.ev -eq 'focus_a') -and ($x.fg_is_a -eq $true) -and ($x.focus_role -eq 'editor'))
    } -TimeoutMs 5000 -AfterIndex $AfterIndex)
}

function Invoke-ClearEditor([int]$AfterIndex) {
    Invoke-Receiver -Msg 0x8005 -WParam 0
    return (Wait-Log -Predicate { param($x) ($x.ev -eq 'cleared') } -TimeoutMs 3000 -AfterIndex $AfterIndex)
}

function Invoke-Snapshot([int]$AfterIndex) {
    Invoke-Receiver -Msg 0x8006 -WParam 0
    return (Wait-Log -Predicate { param($x) ($x.ev -eq 'snapshot') } -TimeoutMs 3000 -AfterIndex $AfterIndex)
}

function Invoke-HoldStart([int]$AfterIndex) {
    # Set/Reset return bool; suppress so they cannot pollute the return value.
    $null = $script:HoldEvent.Reset()
    Invoke-Receiver -Msg 0x8001 -WParam 0
    return (Wait-Log -Predicate { param($x) ($x.ev -eq 'armed') } -TimeoutMs 3000 -AfterIndex $AfterIndex)
}

function Invoke-HoldRelease([int]$AfterIndex) {
    $null = $script:HoldEvent.Set()
    return (Wait-Log -Predicate { param($x) ($x.ev -eq 'released') } -TimeoutMs 15000 -AfterIndex $AfterIndex)
}

function Invoke-SleepCmd([int]$Ms, [int]$AfterIndex) {
    Invoke-Receiver -Msg 0x8002 -WParam $Ms
    return (Wait-Log -Predicate { param($x) (($x.ev -eq 'sleep') -and ($x.ms -eq $Ms)) } -TimeoutMs 3000 -AfterIndex $AfterIndex)
}

# --- guards ------------------------------------------------------------------
# Production-style foreground guard, used verbatim for every real-key send.
$script:GuardA = { [WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $script:AFormHwnd }
# Foreground + UIA focus-in-receiver guard. Only used while the receiver UI
# thread is known to be pumping: a live UIA probe against a thread blocked in
# HOLD/Sleep can hang or fail, so the delayed-consumption cases use GuardA and
# rely on the receiver's own focus_a/steal_b evidence for focus.
$script:GuardAFocused = {
    if ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -ne $script:AFormHwnd) { return $false }
    try {
        $focused = [Windows.Automation.AutomationElement]::FocusedElement
        return ($focused.Current.ProcessId -eq $script:ReceiverPid)
    } catch { return $false }
}

# --- sequence checking -------------------------------------------------------
# Expectation key map only; the production map in win32-lib.ps1 is NOT touched.
# 'C' = 0x43 is included so CTRL+C expects real VK 0x43 events. The production
# Send-WeixinKeyChord currently has no 'C' entry and presses vk=0x00 instead -
# this fixture must report that as a failure, never paper over it.
$script:VkMap = @{ 'CTRL' = 0x11; 'ALT' = 0x12; 'F' = 0x46; 'V' = 0x56; 'A' = 0x41; 'C' = 0x43; 'DEL' = 0x2E; 'ESC' = 0x1B; 'ENTER' = 0x0D; 'DOWN' = 0x28 }
$script:CharMap = @{ 'A' = 0x01; 'C' = 0x03; 'V' = 0x16; 'F' = 0x06 }

function Get-ChordWant([string[]]$Keys) {
    if (($Keys.Count -eq 1) -and (-not $script:CharMap.ContainsKey($Keys[0]))) {
        $vk = $script:VkMap[$Keys[0]]
        return @(
            @{ kind = 'kd'; vk = $vk; ctrl = $false },
            @{ kind = 'ku'; vk = $vk; ctrl = $false }
        )
    }
    $mainKey = ''
    foreach ($k in $Keys) {
        if (($k -ne 'CTRL') -and ($k -ne 'ALT')) { $mainKey = $k; break }
    }
    $ctrlVk = if ($Keys -contains 'CTRL') { 0x11 } else { 0x12 }
    $want = @()
    $want += @{ kind = 'kd'; vk = $ctrlVk }
    $want += @{ kind = 'kd'; vk = $script:VkMap[$mainKey]; ctrl = $true }
    if ($script:CharMap.ContainsKey($mainKey)) {
        $want += @{ kind = 'char'; code = $script:CharMap[$mainKey] }
    }
    $want += @{ kind = 'ku'; vk = $script:VkMap[$mainKey] }
    $want += @{ kind = 'ku'; vk = $ctrlVk }
    return $want
}

function Get-WantLabel([hashtable]$Want) {
    if ($Want.kind -eq 'char') { return ('WM_CHAR 0x{0:x2}' -f [int]$Want.code) }
    $label = if ($Want.kind -eq 'kd') { 'KEYDOWN' } else { 'KEYUP' }
    $extra = ''
    if ($Want.Contains('ctrl')) {
        $extra = if ($Want.ctrl) { ' ctrl=true' } else { ' ctrl=false' }
    }
    return ('{0} vk=0x{1:x2}{2}' -f $label, [int]$Want.vk, $extra)
}

function Test-OrderedKeySequence {
    # Walk $Want through the window's key records for the given roles; every
    # entry must be matched in order.
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Window,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][hashtable[]]$Want,
        [string[]]$Roles = @('editor')
    )
    $cands = @($Window | Where-Object { $Roles -contains [string]$_.role })
    $wi = 0
    $matched = @()
    foreach ($w in $Want) {
        $found = $null
        while ($wi -lt $cands.Count) {
            $r = $cands[$wi]
            $wi++
            $ok = $false
            if (($w.kind -eq 'kd') -and ([int]$r.msg -eq 0x100) -and ([int]$r.vk -eq [int]$w.vk)) {
                $ok = $true
                if ($w.Contains('ctrl')) { $ok = (([bool]$r.ctrl) -eq ([bool]$w.ctrl)) }
            } elseif (($w.kind -eq 'ku') -and ([int]$r.msg -eq 0x101) -and ([int]$r.vk -eq [int]$w.vk)) {
                $ok = $true
                if ($w.Contains('ctrl')) { $ok = (([bool]$r.ctrl) -eq ([bool]$w.ctrl)) }
            } elseif (($w.kind -eq 'char') -and ([int]$r.msg -eq 0x102) -and ([int]$r.char_code -eq [int]$w.code)) {
                $ok = $true
            }
            if ($ok) { $found = $r; break }
        }
        if ($null -eq $found) {
            return @{ ok = $false; detail = ('missing ' + (Get-WantLabel $w)) }
        }
        $matched += $found
    }
    return @{ ok = $true; detail = ('complete ordered sequence on role {0}' -f ($Roles -join '/')); matched = @($matched) }
}

function Get-ChordObserved([object[]]$Window) {
    $parts = @()
    foreach ($r in @($Window | Where-Object { ($_.role -eq 'editor') -and ($null -ne $_.msg) })) {
        $m = [int]$r.msg
        $suffix = ''
        if (($m -eq 0x100) -or ($m -eq 0x101)) {
            $suffix = if ($r.ctrl -eq $true) { 'c' } else { '' }
        }
        switch ($m) {
            0x100 { $parts += ('kd{0:x2}{1}' -f [int]$r.vk, $suffix) }
            0x101 { $parts += ('ku{0:x2}{1}' -f [int]$r.vk, $suffix) }
            0x102 { $parts += ('char{0:x4}' -f [int]$r.char_code) }
            0x103 { $parts += 'deadchar' }
            0x104 { $parts += ('syskd{0:x2}' -f [int]$r.vk) }
            0x105 { $parts += ('sysku{0:x2}' -f [int]$r.vk) }
            0x106 { $parts += 'syschar' }
            0x302 { $parts += 'wm_paste' }
            default { }
        }
    }
    return ($parts -join ' ')
}

# --- chord sub-run (cases 1-3) ----------------------------------------------
function Invoke-ChordSubRun {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string[]]$Keys,
        [Parameter(Mandatory = $true)][ValidateSet('direct', 'hold', 'sleep')][string]$Mode,
        [int]$SleepMs = 0,
        [bool]$CheckFocus = $false
    )
    $out = [ordered]@{
        chord = $Label; mode = $Mode; sleep_ms = $SleepMs
        pass = $false; reason = ''; sync = ''; editor_text = ''; observed = ''
        records = @()
    }
    $guard = if ($CheckFocus) { $script:GuardAFocused } else { $script:GuardA }
    $startCount = (Read-LogLines).Count
    $focus = Invoke-FocusA ($startCount - 1)
    if (-not $focus.found) { $out.reason = 'focus_a timeout'; return [pscustomobject]$out }
    $clear = Invoke-ClearEditor $focus.index
    if (-not $clear.found) { $out.reason = 'cleared timeout'; return [pscustomobject]$out }
    try { Set-ClipboardTextRetry -Text $script:ClipMarker } catch {
        $out.reason = 'clipboard marker set failed'
        return [pscustomobject]$out
    }
    $startIdx = $clear.index + 1
    $mainKey = ''
    foreach ($k in $Keys) {
        if (($k -ne 'CTRL') -and ($k -ne 'ALT')) { $mainKey = $k; break }
    }
    $expectedText = ''
    if ($mainKey -eq 'V') { $expectedText = $script:ClipMarker }
    $want = Get-ChordWant $Keys
    # Evidence-based sync, per desktop-client-operation-reliability.md (never
    # continue on a fixed sleep): after sending, wait until the LAST record of
    # the expected sequence appears in the receiver log (KEYUP of the modifier
    # for chords, KEYUP of the bare key otherwise; CTRL+V additionally waits
    # for WM_PASTE), then anchor the snapshot AFTER that record. While the
    # receiver UI thread is blocked (HOLD/Sleep), keybd_event input only
    # reaches its queue when pumping resumes, but a PostMessage snapshot jumps
    # straight into the posted queue - the former fixed 300 ms sleep therefore
    # raced and read editor_text before the paste ran. Timeout is generous
    # (SleepMs + 5000 ms); a timeout fails the sub-run and names the record.
    $lastKuVk = if ($Keys -contains 'CTRL') { 0x11 }
        elseif ($Keys -contains 'ALT') { 0x12 }
        else { $script:VkMap[$mainKey] }
    $needPaste = ($mainKey -eq 'V')
    $syncLabels = @(('KEYUP vk=0x{0:x2}' -f $lastKuVk))
    if ($needPaste) { $syncLabels += 'WM_PASTE' }
    $syncIdx = -1
    $sendErr = $null
    try {
        if ($Mode -eq 'direct') {
            Send-WeixinKeyChord -Keys $Keys -ForegroundGuard $guard
        } elseif ($Mode -eq 'hold') {
            $arm = Invoke-HoldStart $clear.index
            if (-not $arm.found) { throw 'armed timeout' }
            Send-WeixinKeyChord -Keys $Keys -ForegroundGuard $guard
            $rel = Invoke-HoldRelease $arm.index
            if (-not $rel.found) { throw 'released timeout' }
            if ($rel.record.timed_out -eq $true) { throw 'receiver hold wait timed out' }
        } else {
            $sl = Invoke-SleepCmd -Ms $SleepMs -AfterIndex $clear.index
            if (-not $sl.found) { throw 'sleep record timeout' }
            Send-WeixinKeyChord -Keys $Keys -ForegroundGuard $guard
        }
    } catch { $sendErr = [string]$_.Exception.Message }
    $syncErr = $null
    if ($sendErr) {
        $syncIdx = (Read-LogLines).Count - 1
    } else {
        $syncDeadline = [DateTime]::UtcNow.AddMilliseconds(5000 + $SleepMs)
        while ($true) {
            $recs = Read-LogLines
            $kuIdx = -1
            $pasteIdx = -1
            for ($i = $startIdx; $i -lt $recs.Count; $i++) {
                $r = $recs[$i]
                if (($kuIdx -lt 0) -and ($r.role -eq 'editor') -and ([int]$r.msg -eq 0x101) -and ([int]$r.vk -eq $lastKuVk)) {
                    $kuIdx = $i
                }
                if (($pasteIdx -lt 0) -and ($r.role -eq 'editor') -and ([int]$r.msg -eq 0x302)) {
                    $pasteIdx = $i
                }
            }
            if (($kuIdx -ge 0) -and ((-not $needPaste) -or ($pasteIdx -ge 0))) {
                $syncIdx = [Math]::Max($kuIdx, $pasteIdx)
                break
            }
            if ([DateTime]::UtcNow -ge $syncDeadline) { break }
            Start-Sleep -Milliseconds 10
        }
        if ($syncIdx -lt 0) {
            $syncErr = ('sync timeout waiting for ' + ($syncLabels -join ' and '))
        }
    }
    if ($syncIdx -lt 0) { $syncIdx = (Read-LogLines).Count - 1 }
    $out.sync = if ($syncErr) { $syncErr } else { ('ok on ' + ($syncLabels -join ' and ')) }
    $snap = Invoke-Snapshot $syncIdx
    $window = Get-LogWindow $startIdx
    $text = ''
    if ($snap.found) { $text = [string]$snap.record.editor_text }
    $seq = Test-OrderedKeySequence -Window $window -Want $want
    $textOk = ($text -ceq $expectedText)
    $out.editor_text = $text
    $out.observed = ((Get-ChordObserved $window) + ' text="' + $text + '"')
    $out.records = @($window)
    $problems = @()
    if ($sendErr) { $problems += ('send=' + $sendErr) }
    if ($syncErr) { $problems += $syncErr }
    if (-not $seq.ok) { $problems += ('sequence: ' + $seq.detail + ' (got: ' + (Get-ChordObserved $window) + ')') }
    if (-not $textOk) { $problems += ('text expected "' + $expectedText + '" got "' + $text + '"') }
    if ($problems.Count -eq 0) { $out.pass = $true } else { $out.reason = ($problems -join '; ') }
    return [pscustomobject]$out
}

# --- case wrapper ------------------------------------------------------------
function Add-CaseResult {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [hashtable]$Params = @{},
        [string]$Expected = '',
        [hashtable]$BodyResult
    )
    $rec = [pscustomobject][ordered]@{
        case = $Name
        params = $Params
        expected = $Expected
        observed = [string]$BodyResult.observed
        pass = [bool]$BodyResult.pass
        reason = [string]$BodyResult.reason
        evidence = @($BodyResult.evidence)
    }
    $script:Cases.Add($rec)
}

function Merge-SubResults([object[]]$Subs) {
    $pass = $true
    $reasons = @()
    foreach ($s in $Subs) {
        if (-not $s.pass) { $pass = $false; $reasons += ('{0}: {1}' -f $s.chord, $s.reason) }
    }
    $observedParts = @()
    foreach ($s in $Subs) {
        $sleepTag = ''
        if ($s.sleep_ms -gt 0) { $sleepTag = ('-' + $s.sleep_ms) }
        $observedParts += ('{0}[{1}]{2} {3} text="{4}"' -f $s.chord, $s.mode, $sleepTag, $s.observed, $s.editor_text)
    }
    return @{ pass = $pass; reason = ($reasons -join '; '); observed = ($observedParts -join ' | '); evidence = @($Subs) }
}

# --- case bodies -------------------------------------------------------------
$chordExpected = ('Ctrl chord, in order: KEYDOWN 0x11, KEYDOWN main key with ctrl=true, WM_CHAR (0x01/0x03/0x16/0x06), KEYUP main key, KEYUP 0x11; editor text unchanged except CTRL+V inserts exactly the clipboard marker; bare ESC: KEYDOWN/KEYUP 0x1B with ctrl=false')

function Invoke-CaseBaseline {
    $chords = @(
        @('CTRL', 'A'),
        @('CTRL', 'C'),
        @('CTRL', 'V'),
        @('CTRL', 'F'),
        @('ESC')
    )
    $subs = @()
    foreach ($keys in $chords) {
        $subs += (Invoke-ChordSubRun -Label ($keys -join '+') -Keys $keys -Mode 'direct' -CheckFocus $true)
    }
    $merged = Merge-SubResults $subs
    $merged.expected = $chordExpected
    $merged.params = @{ mode = 'direct'; chords = @($chords | ForEach-Object { $_ -join '+' }) }
    return $merged
}

function Invoke-CaseHeld {
    # Sends each chord while the receiver UI thread is blocked in HOLD, then
    # releases: the complete real-key sequence must still arrive, with the
    # modifier context the queue preserved (queue-order key state).
    $chords = @(
        @('CTRL', 'A'),
        @('CTRL', 'C'),
        @('CTRL', 'V'),
        @('CTRL', 'F')
    )
    $subs = @()
    foreach ($keys in $chords) {
        $subs += (Invoke-ChordSubRun -Label ($keys -join '+') -Keys $keys -Mode 'hold' -CheckFocus $false)
    }
    $merged = Merge-SubResults $subs
    $merged.expected = $chordExpected
    $merged.params = @{ mode = 'hold'; chords = @($chords | ForEach-Object { $_ -join '+' }); hold_timeout_ms = 10000 }
    return $merged
}

function Invoke-CaseSleep([int]$SleepMs) {
    # Same as the HOLD case but the UI thread is blocked with Thread.Sleep.
    $chords = @(
        @('CTRL', 'A'),
        @('CTRL', 'C'),
        @('CTRL', 'V'),
        @('CTRL', 'F')
    )
    $subs = @()
    foreach ($keys in $chords) {
        $subs += (Invoke-ChordSubRun -Label ($keys -join '+') -Keys $keys -Mode 'sleep' -SleepMs $SleepMs -CheckFocus $false)
    }
    $merged = Merge-SubResults $subs
    $merged.expected = $chordExpected
    $merged.params = @{ mode = 'sleep'; sleep_ms = $SleepMs; chords = @($chords | ForEach-Object { $_ -join '+' }) }
    return $merged
}

function Invoke-CaseFocusStolen {
    $expected = 'Send-WeixinKeyChord throws a driver error with code FOREGROUND_LOST (WXDRIVE|FOREGROUND_LOST|...) from the guard BEFORE pressing any key; zero keyboard messages logged by either window afterwards'
    $startCount = (Read-LogLines).Count
    $focus = Invoke-FocusA ($startCount - 1)
    if (-not $focus.found) {
        return @{ pass = $false; reason = 'focus_a timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    Invoke-Receiver -Msg 0x8004 -WParam 0
    $steal = Wait-Log -Predicate { param($x)
        (($x.ev -eq 'steal_b') -and ($x.fg_is_b -eq $true))
    } -TimeoutMs 5000 -AfterIndex $focus.index
    if (-not $steal.found) {
        return @{ pass = $false; reason = 'steal_b timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    $startIdx = $steal.index + 1
    $sendErr = $null
    try {
        Send-WeixinKeyChord -Keys @('CTRL', 'A') -ForegroundGuard $script:GuardA
    } catch { $sendErr = [string]$_.Exception.Message }
    Start-Sleep -Milliseconds 300
    $snap = Invoke-Snapshot $steal.index
    $window = Get-LogWindow $startIdx
    $keyCount = @($window | Where-Object { $null -ne $_.msg }).Count
    $text = ''
    if ($snap.found) { $text = [string]$snap.record.editor_text }
    $pass = (($sendErr -match '^WXDRIVE\|FOREGROUND_LOST\|') -and ($keyCount -eq 0))
    $reason = ''
    if (-not $pass) {
        $reasons = @('expected FOREGROUND_LOST and 0 key records after the steal')
        if ($sendErr -notmatch '^WXDRIVE\|FOREGROUND_LOST\|') { $reasons += ('got send error=' + $sendErr) }
        if ($keyCount -ne 0) { $reasons += ('got key records after steal=' + $keyCount) }
        $reason = ($reasons -join '; ')
    }
    return @{
        pass = $pass
        reason = $reason
        expected = $expected
        observed = ('send_error=' + $sendErr + ' key_records_after_steal=' + $keyCount + ' editor_text="' + $text + '"')
        evidence = @($window)
    }
}

function Invoke-CaseUnicodeChar {
    # The production helper takes one UTF-16 code unit per call, so U+1F600 is
    # injected as its surrogate pair ([char]0xD83D + [char]0xDE00).
    $expected = ('editor text equals U+0041 + U+4E2D + U+1F600; each WM_CHAR preceded by KEYDOWN vk=0xE7 (VK_PACKET, WinUser.h #define VK_PACKET 0xE7; 0x5E was wrong and 0xE5 is VK_PROCESSKEY) and followed by KEYUP vk=0xE7, all in order; no UNICODE_INPUT_FAILED')
    $startCount = (Read-LogLines).Count
    $focus = Invoke-FocusA ($startCount - 1)
    if (-not $focus.found) {
        return @{ pass = $false; reason = 'focus_a timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    $clear = Invoke-ClearEditor $focus.index
    if (-not $clear.found) {
        return @{ pass = $false; reason = 'cleared timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    $startIdx = $clear.index + 1
    $chars = @([char]0x41, [char]0x4E2D, [char]0xD83D, [char]0xDE00)
    $errs = @()
    foreach ($c in $chars) {
        try {
            [void](Send-WeixinUnicodeChar -Char $c -ForegroundGuard $script:GuardAFocused)   # returns the SendInput count since Phase 2
        } catch { $errs += [string]$_.Exception.Message }
        Start-Sleep -Milliseconds 100
    }
    # The expected sequence is unreachable with the current production helper
    # (it injects vk=0 events), so this is a bounded 1500 ms settle that
    # snapshots after a timeout with an explicit note - not a fixed sleep.
    $kuE7 = Wait-Log -Predicate { param($x)
        (($x.role -eq 'editor') -and ($x.msg -eq 0x101) -and ([int]$x.vk -eq 0xE7))
    } -TimeoutMs 1500 -AfterIndex $clear.index
    $anchor = if ($kuE7.found) { $kuE7.index } else { (Read-LogLines).Count - 1 }
    $snap = Invoke-Snapshot $anchor
    $window = Get-LogWindow $startIdx
    $text = ''
    if ($snap.found) { $text = [string]$snap.record.editor_text }
    $expectedText = [string][char]0x41 + [string][char]0x4E2D + [char]::ConvertFromUtf32(0x1F600)
    # KEYEVENTF_UNICODE input is delivered to the focused window as VK_PACKET
    # key events wrapping the WM_CHARs. WinUser.h: #define VK_PACKET 0xE7
    # (0x5E was wrong in the first draft; 0xE5 is VK_PROCESSKEY).
    $want = @(
        @{ kind = 'kd'; vk = 0xE7 }, @{ kind = 'char'; code = 0x41 }, @{ kind = 'ku'; vk = 0xE7 },
        @{ kind = 'kd'; vk = 0xE7 }, @{ kind = 'char'; code = 0x4E2D }, @{ kind = 'ku'; vk = 0xE7 },
        @{ kind = 'kd'; vk = 0xE7 }, @{ kind = 'char'; code = 0xD83D }, @{ kind = 'ku'; vk = 0xE7 },
        @{ kind = 'kd'; vk = 0xE7 }, @{ kind = 'char'; code = 0xDE00 }, @{ kind = 'ku'; vk = 0xE7 }
    )
    $seq = Test-OrderedKeySequence -Window $window -Want $want
    $pass = (($text -ceq $expectedText) -and $seq.ok -and ($errs.Count -eq 0))
    $reasons = @()
    if ($errs.Count -gt 0) { $reasons += ('send errors: ' + ($errs -join ',')) }
    if (-not $kuE7.found) { $reasons += 'sync timeout waiting for KEYUP vk=0xe7 (expected sequence unreachable with the current production helper)' }
    if (-not $seq.ok) { $reasons += ('sequence: ' + $seq.detail + ' (got: ' + (Get-ChordObserved $window) + ')') }
    if ($text -ne $expectedText) {
        # Keep the reason ASCII (U+1F600 literal would mangle on the console);
        # the exact expected string is derivable from the case params.
        $reasons += ('text expected U+0041 + U+4E2D + U+1F600 got ' + $text.Length + ' UTF-16 units')
    }
    return @{
        pass = $pass
        reason = ($reasons -join '; ')
        expected = $expected
        observed = ((Get-ChordObserved $window) + ' text="' + $text + '"')
        evidence = @($window)
    }
}

function Invoke-CasePasteSettextImmediate {
    # Model of the paste contract production used before Phase 2 (SetText returns -> immediately Ctrl+V, no
    # readiness wait, no retry). Production no longer pastes into the WeChat search box; the case is kept as the
    # measurement behind that decision and as a timing model of the paste path.
    # Each iteration must land its own marker; paste_probe/paste_done from the
    # receiver explain any miss (clipboard open? Unicode available? seq?).
    $expected = ('every iteration lands its own marker in the editor right after SetText returns, with no wait or retry; per iteration record SetText-to-paste_done ms, harness clipboard seq after SetText, and receiver paste_probe (probe_open/unicode_available/clip_seq/holder_process); any miss fails the case')
    $startCount = (Read-LogLines).Count
    $focus = Invoke-FocusA ($startCount - 1)
    if (-not $focus.found) {
        return @{ pass = $false; reason = 'focus_a timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    $results = @()
    $prevIdx = $focus.index
    for ($n = 1; $n -le $script:PasteProbeN; $n++) {
        $marker = ('P1-I-{0}' -f $n)
        $clear = Invoke-ClearEditor $prevIdx
        if (-not $clear.found) {
            $results += [pscustomobject][ordered]@{
                iteration = $n; landed = $false; editor_text = ''; set_to_done_ms = $null
                seq_before_set = $null; seq_after_set = $null; probe_open = $null; unicode_available = $null
                probe_clip_seq = $null; probe_len = $null; probe_text = $null
                holder_process = $null; why = 'cleared timeout'
            }
            break
        }
        $iterStart = $clear.index + 1
        $seqBeforeSet = [int64][P1HarnessNative]::GetClipboardSequenceNumber()
        $setErr = $null
        try {
            Set-ClipboardTextRetry -Text $marker
        } catch {
            # The production helper gives up by design on a locked clipboard;
            # record that natural failure for this iteration and move on
            # instead of aborting the whole round.
            $setErr = ('clipboard marker set failed: ' + [string]$_.Exception.Message)
        }
        if ($setErr) {
            $results += [pscustomobject][ordered]@{
                iteration = $n; landed = $false; editor_text = ''; set_to_done_ms = $null
                seq_before_set = $seqBeforeSet; seq_after_set = $null
                probe_open = $null; unicode_available = $null
                probe_clip_seq = $null; probe_len = $null; probe_text = $null
                holder_process = $null; why = $setErr
            }
            $prevIdx = (Read-LogLines).Count - 1
            continue
        }
        $seqAfterSet = [int64][P1HarnessNative]::GetClipboardSequenceNumber()
        $iterSw = [System.Diagnostics.Stopwatch]::StartNew()
        $sendErr = $null
        try {
            Send-WeixinKeyChord -Keys @('CTRL', 'V') -ForegroundGuard $script:GuardAFocused
        } catch { $sendErr = [string]$_.Exception.Message }
        $doneIdx = -1
        $why = ''
        if ($sendErr) {
            $why = ('send=' + $sendErr)
        } else {
            # Sync on this iteration's own evidence: KEYUP 0x11 (chord fully
            # injected) and ev:paste_done (base WM_PASTE handling completed).
            # paste_done is logged when the Edit control finished the paste,
            # which is usually BEFORE the key-up records, so both are searched
            # independently from the clear record and the snapshot anchors on
            # whichever came last.
            $ku = Wait-Log -Predicate { param($x)
                (($x.role -eq 'editor') -and ($x.msg -eq 0x101) -and ([int]$x.vk -eq 0x11))
            } -TimeoutMs 5000 -AfterIndex $clear.index
            $done = Wait-Log -Predicate { param($x)
                (($x.ev -eq 'paste_done') -and ($x.role -eq 'editor'))
            } -TimeoutMs 5000 -AfterIndex $clear.index
            if ((-not $ku.found) -and (-not $done.found)) {
                $why = 'sync timeout waiting for KEYUP vk=0x11 and ev:paste_done'
            } elseif (-not $ku.found) {
                $why = 'sync timeout waiting for KEYUP vk=0x11'
                $doneIdx = $done.index
            } elseif (-not $done.found) {
                $why = 'sync timeout waiting for ev:paste_done'
                $doneIdx = $ku.index
            } else {
                $doneIdx = [Math]::Max($ku.index, $done.index)
                $why = ''
            }
        }
        if ($doneIdx -lt 0) { $doneIdx = (Read-LogLines).Count - 1 }
        $setToDone = $null
        if (-not $sendErr) { $setToDone = [int]$iterSw.ElapsedMilliseconds }
        $snap = Invoke-Snapshot $doneIdx
        $window = Get-LogWindow $iterStart
        $text = ''
        if ($snap.found) { $text = [string]$snap.record.editor_text }
        $probe = $null
        foreach ($r in $window) {
            if (($r.ev -eq 'paste_probe') -and ($r.role -eq 'editor')) { $probe = $r }
        }
        $landed = (($text -ceq $marker) -and (-not $why))
        if (-not $landed) {
            if (-not $why) { $why = ('text expected "' + $marker + '" got "' + $text + '"') }
        }
        $results += [pscustomobject][ordered]@{
            iteration = $n
            landed = $landed
            editor_text = $text
            set_to_done_ms = $setToDone
            seq_before_set = $seqBeforeSet
            seq_after_set = $seqAfterSet
            probe_open = $(if ($null -ne $probe) { [bool]$probe.probe_open } else { $null })
            unicode_available = $(if ($null -ne $probe) { [bool]$probe.unicode_available } else { $null })
            probe_clip_seq = $(if ($null -ne $probe) { [int64]$probe.clip_seq } else { $null })
            probe_len = $(if ($null -ne $probe) { [int]$probe.probe_len } else { $null })
            probe_text = $(if ($null -ne $probe) { [string]$probe.probe_text } else { $null })
            holder_process = $(if ($null -ne $probe) { [string]$probe.holder_process } else { $null })
            why = $why
        }
        $prevIdx = $doneIdx
    }
    $misses = @($results | Where-Object { -not $_.landed })
    $times = @($results | Where-Object { $null -ne $_.set_to_done_ms } | ForEach-Object { $_.set_to_done_ms })
    $minMax = ''
    if ($times.Count -gt 0) {
        $m = $times | Measure-Object -Minimum -Maximum
        $minMax = ('set_to_done_ms {0}-{1}' -f $m.Minimum, $m.Maximum)
    }
    $reason = ''
    if ($misses.Count -gt 0) {
        $detail = @()
        foreach ($miss in $misses) {
            $detail += ('iter {0}: text="{1}" probe_open={2} unicode_available={3} probe_clip_seq={4} probe_len={5} probe_text={6} holder_process={7} seq set {8}->{9} set_to_done_ms={10} why={11}' -f
                $miss.iteration, $miss.editor_text, $miss.probe_open, $miss.unicode_available, $miss.probe_clip_seq, $miss.probe_len, $miss.probe_text, $miss.holder_process, $miss.seq_before_set, $miss.seq_after_set, $miss.set_to_done_ms, $miss.why)
        }
        $reason = ('expected all {0} immediate pastes to land their own marker; {1} did not: {2}' -f $script:PasteProbeN, $misses.Count, ($detail -join '; '))
    }
    return @{
        pass = ($misses.Count -eq 0)
        reason = $reason
        expected = $expected
        observed = ('{0}/{1} landed {2}' -f @($results | Where-Object { $_.landed }).Count, $script:PasteProbeN, $minMax)
        evidence = @($results)
    }
}

function Invoke-CaseClipboardCrossProc {
    $expected = ('first READ_CLIP after each Set-ClipboardTextRetry must return exactly the marker (10 trials without harness pump, 10 with DoEvents pump); judgment uses the FIRST read only - on a mismatch one extra READ_CLIP runs 100 ms later purely as evidence; harness clipboard sequence numbers before/after SetText are recorded per trial')
    $results = @()
    $pollModes = @(
        @{ mode = 'sleep_poll'; pump = $false },
        @{ mode = 'pump_poll'; pump = $true }
    )
    foreach ($pollMode in $pollModes) {
        $prevIdx = (Read-LogLines).Count - 1
        for ($n = 1; $n -le 10; $n++) {
            $marker = ('P1-X-{0}' -f $n)
            $seqBeforeSet = [int64][P1HarnessNative]::GetClipboardSequenceNumber()
            $setErr = $null
            try {
                Set-ClipboardTextRetry -Text $marker
            } catch {
                # Same as above: one trial fails with the natural production
                # error, the loop continues with the next trial.
                $setErr = ('clipboard marker set failed: ' + [string]$_.Exception.Message)
            }
            if ($setErr) {
                $results += [pscustomobject][ordered]@{
                    trial = $n; mode = $pollMode.mode; match = $false
                    clip_len = -1; clip_text = ''; clip_seq = $null; read_ms = $null
                    why = $setErr; holder_process = ''
                    seq_before_set = $seqBeforeSet; seq_after_set = $null
                    retry_match = $null; retry_clip_len = $null; retry_clip_seq = $null
                    retry_read_ms = $null; retry_why = $null
                }
                $prevIdx = (Read-LogLines).Count - 1
                continue
            }
            $seqAfterSet = [int64][P1HarnessNative]::GetClipboardSequenceNumber()
            Invoke-Receiver -Msg 0x8007 -WParam 0
            $r = Wait-Log -Predicate { param($x) ($x.ev -eq 'clip') } -TimeoutMs 8000 -AfterIndex $prevIdx -Pump:$pollMode.pump
            if ($r.found) {
                $c = $r.record
                $row = [ordered]@{
                    trial = $n
                    mode = $pollMode.mode
                    match = ([string]$c.clip_text -ceq $marker)
                    clip_len = [int]$c.clip_len
                    clip_text = [string]$c.clip_text
                    clip_seq = [int64]$c.clip_seq
                    read_ms = [int]$c.read_ms
                    why = $c.why
                    holder_process = [string]$c.holder_process
                    seq_before_set = $seqBeforeSet
                    seq_after_set = $seqAfterSet
                    retry_match = $null
                    retry_clip_len = $null
                    retry_clip_seq = $null
                    retry_read_ms = $null
                    retry_why = $null
                }
                $prevIdx = $r.index
                if (-not $row.match) {
                    # Evidence-only second read: one more READ_CLIP 100 ms
                    # later. The verdict stays with the FIRST read.
                    Start-Sleep -Milliseconds 100
                    Invoke-Receiver -Msg 0x8007 -WParam 0
                    $r2 = Wait-Log -Predicate { param($x) ($x.ev -eq 'clip') } -TimeoutMs 4000 -AfterIndex $prevIdx -Pump:$pollMode.pump
                    if ($r2.found) {
                        $c2 = $r2.record
                        $row.retry_match = ([string]$c2.clip_text -ceq $marker)
                        $row.retry_clip_len = [int]$c2.clip_len
                        $row.retry_clip_seq = [int64]$c2.clip_seq
                        $row.retry_read_ms = [int]$c2.read_ms
                        $row.retry_why = $c2.why
                        $prevIdx = $r2.index
                    } else {
                        $row.retry_match = 'timeout'
                        $row.retry_why = 'second clip record timeout'
                    }
                }
                $results += [pscustomobject]$row
            } else {
                $results += [pscustomobject][ordered]@{
                    trial = $n
                    mode = $pollMode.mode
                    match = $false
                    clip_len = -1
                    clip_text = ''
                    clip_seq = $null
                    read_ms = $null
                    why = 'clip record timeout'
                    seq_before_set = $seqBeforeSet
                    seq_after_set = $seqAfterSet
                    retry_match = $null
                    retry_clip_len = $null
                    retry_clip_seq = $null
                    retry_read_ms = $null
                    retry_why = $null
                }
            }
        }
    }
    $misses = @($results | Where-Object { -not $_.match })
    $stats = @()
    foreach ($pollMode in $pollModes) {
        $rows = @($results | Where-Object { $_.mode -eq $pollMode.mode })
        $times = @($rows | Where-Object { $null -ne $_.read_ms } | ForEach-Object { $_.read_ms })
        $minMax = ''
        if ($times.Count -gt 0) {
            $m = $times | Measure-Object -Minimum -Maximum
            $minMax = ('read_ms {0}-{1}' -f $m.Minimum, $m.Maximum)
        }
        $stats += ('{0} {1}/10 exact on first read {2}' -f $pollMode.mode, @($rows | Where-Object { $_.match }).Count, $minMax)
    }
    $reason = ''
    if ($misses.Count -gt 0) {
        $detail = @()
        foreach ($miss in $misses) {
            $detail += ('{0} trial {1} got "{2}" (clip_seq={3}, set seq {4}->{5}, retry_match={6})' -f
                $miss.mode, $miss.trial, $miss.clip_text, $miss.clip_seq, $miss.seq_before_set, $miss.seq_after_set, $miss.retry_match)
        }
        $reason = ('expected every first READ_CLIP to equal its marker; {0} did not: {1}' -f $misses.Count, ($detail -join '; '))
    }
    return @{
        pass = ($misses.Count -eq 0)
        reason = $reason
        expected = $expected
        observed = ($stats -join '; ')
        evidence = @($results)
    }
}

function Invoke-CasePostMessageChar {
    $expected = ("WM_CHAR records for a b c U+4E2D arrive on the editor in order with no loss; editor text equals 'abc' + U+4E2D; same after HOLD release")
    $runResults = @()
    foreach ($mode in @('direct', 'hold')) {
        $startCount = (Read-LogLines).Count
        $focus = Invoke-FocusA ($startCount - 1)
        if (-not $focus.found) {
            $runResults += @{ mode = $mode; pass = $false; reason = 'focus_a timeout'; text = ''; chars = @(); error = 'focus_a timeout'; records = @() }
            continue
        }
        $clear = Invoke-ClearEditor $focus.index
        if (-not $clear.found) {
            $runResults += @{ mode = $mode; pass = $false; reason = 'cleared timeout'; text = ''; chars = @(); error = 'cleared timeout'; records = @() }
            continue
        }
        $startIdx = $clear.index + 1
        $err = $null
        try {
            $postIdx = $clear.index
            if ($mode -eq 'hold') {
                $arm = Invoke-HoldStart $clear.index
                if (-not $arm.found) { throw 'armed timeout' }
                $postIdx = $arm.index
            }
            Send-WeixinPostMessageText -Hwnd $script:AEditorHwnd -Text ('abc' + [string][char]0x4E2D)
            if ($mode -eq 'hold') {
                $rel = Invoke-HoldRelease $postIdx
                if (-not $rel.found) { throw 'released timeout' }
                if ($rel.record.timed_out -eq $true) { throw 'receiver hold wait timed out' }
            }
        } catch { $err = [string]$_.Exception.Message }
        $waitNote = ''
        $anchor = -1
        if (-not $err) {
            $lastChar = Wait-Log -Predicate { param($x)
                (($x.role -eq 'editor') -and ($x.msg -eq 0x102) -and ([int]$x.char_code -eq 0x4E2D))
            } -TimeoutMs 5000 -AfterIndex $clear.index
            if ($lastChar.found) { $anchor = $lastChar.index }
            else { $waitNote = 'sync timeout waiting for WM_CHAR 0x4E2D' }
        }
        if ($anchor -lt 0) { $anchor = (Read-LogLines).Count - 1 }
        $snap = Invoke-Snapshot $anchor
        $window = Get-LogWindow $startIdx
        $charRecs = @($window | Where-Object { ($_.role -eq 'editor') -and ($_.msg -eq 0x102) })
        $codes = @($charRecs | ForEach-Object { [int]$_.char_code })
        $codesOk = (($codes.Count -eq 4) -and ($codes[0] -eq 97) -and ($codes[1] -eq 98) -and
            ($codes[2] -eq 99) -and ($codes[3] -eq 0x4E2D))
        $text = ''
        if ($snap.found) { $text = [string]$snap.record.editor_text }
        $textOk = ($text -ceq ('abc' + [string][char]0x4E2D))
        $reasons = @()
        if ($err) { $reasons += ('error=' + $err) }
        if ($waitNote) { $reasons += $waitNote }
        if (-not $codesOk) { $reasons += ('chars expected [97,98,99,20013] got [' + (($codes | ForEach-Object { '{0}' -f $_ }) -join ',') + ']') }
        if (-not $textOk) { $reasons += ('text expected "abc' + [string][char]0x4E2D + '" got "' + $text + '"') }
        $runResults += @{
            mode = $mode
            pass = (($codesOk) -and ($textOk) -and (-not $err))
            reason = ($reasons -join '; ')
            text = $text
            chars = $codes
            error = $err
            records = @($window)
        }
    }
    $pass = $true
    $reasons = @()
    $observedParts = @()
    foreach ($r in $runResults) {
        if (-not $r.pass) { $pass = $false; $reasons += ('{0}: {1}' -f $r.mode, $r.reason) }
        $observedParts += ('{0} chars=[{1}] text="{2}" error={3}' -f $r.mode, (($r.chars | ForEach-Object { '{0}' -f $_ }) -join ','), $r.text, $r.error)
    }
    return @{
        pass = $pass
        reason = ($reasons -join '; ')
        expected = $expected
        observed = ($observedParts -join ' | ')
        evidence = @($runResults)
    }
}

function Invoke-CasePostMessageKey {
    $expected = 'Send-WeixinPostMessageKey produces WM_KEYDOWN 0x0D then WM_KEYUP 0x0D on the editor (arrival evidence only)'
    $startCount = (Read-LogLines).Count
    $focus = Invoke-FocusA ($startCount - 1)
    if (-not $focus.found) {
        return @{ pass = $false; reason = 'focus_a timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    $clear = Invoke-ClearEditor $focus.index
    if (-not $clear.found) {
        return @{ pass = $false; reason = 'cleared timeout'; expected = $expected; observed = ''; evidence = @() }
    }
    $startIdx = $clear.index + 1
    $err = $null
    try {
        Send-WeixinPostMessageKey -Hwnd $script:AEditorHwnd -Vk 0x0D -ScanCode 0x1C
    } catch { $err = [string]$_.Exception.Message }
    $waitNote = ''
    $anchor = -1
    if (-not $err) {
        $ku = Wait-Log -Predicate { param($x)
            (($x.role -eq 'editor') -and ($x.msg -eq 0x101) -and ([int]$x.vk -eq 0x0D))
        } -TimeoutMs 5000 -AfterIndex $clear.index
        if ($ku.found) { $anchor = $ku.index }
        else { $waitNote = 'sync timeout waiting for KEYUP vk=0x0d' }
    }
    if ($anchor -lt 0) { $anchor = (Read-LogLines).Count - 1 }
    $window = Get-LogWindow $startIdx
    $want = @(
        @{ kind = 'kd'; vk = 0x0D },
        @{ kind = 'ku'; vk = 0x0D }
    )
    $seq = Test-OrderedKeySequence -Window $window -Want $want
    $keyReasons = @()
    if (-not $seq.ok) { $keyReasons += ('sequence: ' + $seq.detail + ' (got: ' + (Get-ChordObserved $window) + ')') }
    if ($err) { $keyReasons += ('send=' + $err) }
    if ($waitNote) { $keyReasons += $waitNote }
    return @{
        pass = (($seq.ok) -and (-not $err))
        reason = ($keyReasons -join '; ')
        expected = $expected
        observed = ((Get-ChordObserved $window) + ' error=' + $err)
        evidence = @($window)
    }
}

# --- main --------------------------------------------------------------------
$exitCode = 1
$infraError = ''
$script:SavedClip = $null
$script:PrevFgHwnd = [int64]0
$script:ReceiverPid = 0
$script:AFormHwnd = [int64]0
$script:AEditorHwnd = [int64]0
$script:WindowDpi = 0
$rxProc = $null
$foregroundRestored = $false
$script:ClipboardRestored = $false
$script:ClipboardRestoreNote = 'skipped: no text before the run'
$script:ClipInitialState = ''
$script:ForegroundRestoreNote = 'not attempted'
# Case selection: empty -Only runs everything; a name runs that case; 'input' runs everything except the two
# clipboard stress cases; 'noclipboard' runs the four cases that never touch the clipboard. The clipboard is
# saved and restored whenever a selected case may write it (the chord cases set a marker per sub-run).
$script:StressCases = @('paste-settext-immediate', 'clipboard-crossproc')
$script:ClipboardFreeCases = @('focus-stolen', 'unicode-char', 'postmessage-char', 'postmessage-key')
$script:AllCaseNames = @('chord-baseline', 'chord-held-until-sent', 'chord-sleep-50', 'chord-sleep-200', 'chord-sleep-1000',
    'focus-stolen', 'unicode-char', 'paste-settext-immediate', 'clipboard-crossproc', 'postmessage-char', 'postmessage-key')
$script:Selected = @()
if (-not [string]::IsNullOrWhiteSpace($Only)) {
    $script:Selected = @($Only.Split(',') | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ })
}
function Test-CaseSelected([string]$Name) {
    if ($script:Selected.Count -eq 0) { return $true }
    if ($script:Selected -ccontains $Name.ToLowerInvariant()) { return $true }
    if (($script:Selected -ccontains 'input') -and ($script:StressCases -cnotcontains $Name)) { return $true }
    if (($script:Selected -ccontains 'noclipboard') -and ($script:ClipboardFreeCases -ccontains $Name)) { return $true }
    return $false
}
$script:UsesClipboard = $false
foreach ($caseName in $script:AllCaseNames) {
    if ((Test-CaseSelected $caseName) -and ($script:ClipboardFreeCases -cnotcontains $caseName)) { $script:UsesClipboard = $true }
}

try {
    if (-not $script:UsesClipboard) {
        $script:ClipInitialState = 'skipped'
        $script:ClipboardRestoreNote = 'skipped: only clipboard-free cases selected, the clipboard was neither read nor written'
    } else {
        # Save the current clipboard state with a retry budget: "no text" from a
        # locked clipboard must never be mistaken for "empty clipboard", or the
        # fixture markers would overwrite unsaved user text.
        $clipSave = Get-ClipboardTextWithRetry -TimeoutMs 5000
        if ($clipSave.state -eq 'unknown') {
            $script:ClipboardRestoreNote = ('aborted: clipboard state unreadable before the run (' + $clipSave.why + '), original clipboard untouched')
            throw ('CLIPBOARD_SAVE_UNKNOWN: clipboard not readable for 5000 ms before the run; run aborted so the original clipboard is not overwritten')
        }
        $script:ClipInitialState = $clipSave.state
        $script:SavedClip = $clipSave.text
    }
    $script:PrevFgHwnd = [WeixinProbeWin32]::GetForegroundWindow().ToInt64()

    $rx = Start-Receiver
    $rxProc = $rx.proc
    $script:ReceiverPid = [int]$rxProc.Id
    $script:AFormHwnd = [int64]$rx.ready.a_form
    $script:AEditorHwnd = [int64]$rx.ready.a_editor
    $script:WindowDpi = [int][WeixinProbeWin32]::GetDpiForWindow([IntPtr]$script:AFormHwnd)

    # Roundtrip sanity: the receiver must be processing posted commands.
    Invoke-Receiver -Msg 0x8006 -WParam 0
    $rt = Wait-Log -Predicate { param($x) ($x.ev -eq 'snapshot') } -TimeoutMs 3000 -AfterIndex -1
    if (-not $rt.found) { throw 'RECEIVER_NOT_RESPONDING: snapshot roundtrip failed' }

    if (Test-CaseSelected 'chord-baseline') {
        $baseline = Invoke-CaseBaseline
        Add-CaseResult -Name 'chord-baseline' -Params $baseline.params -Expected $baseline.expected -BodyResult $baseline
    }
    if (Test-CaseSelected 'chord-held-until-sent') {
        $held = Invoke-CaseHeld
        Add-CaseResult -Name 'chord-held-until-sent' -Params $held.params -Expected $held.expected -BodyResult $held
    }
    foreach ($ms in @(50, 200, 1000)) {
        if (Test-CaseSelected ('chord-sleep-{0}' -f $ms)) {
            $slept = Invoke-CaseSleep $ms
            Add-CaseResult -Name ('chord-sleep-{0}' -f $ms) -Params $slept.params -Expected $slept.expected -BodyResult $slept
        }
    }
    if (Test-CaseSelected 'focus-stolen') {
        $stolen = Invoke-CaseFocusStolen
        Add-CaseResult -Name 'focus-stolen' -Params @{ steal_to = 'P1-FOCUS-THIEF' } -Expected $stolen.expected -BodyResult $stolen
    }
    if (Test-CaseSelected 'unicode-char') {
        $uni = Invoke-CaseUnicodeChar
        Add-CaseResult -Name 'unicode-char' -Params @{ chars = @('U+0041', 'U+4E2D', 'U+1F600 (surrogate pair)') } -Expected $uni.expected -BodyResult $uni
    }
    if (Test-CaseSelected 'paste-settext-immediate') {
        $imm = Invoke-CasePasteSettextImmediate
        Add-CaseResult -Name 'paste-settext-immediate' -Params @{ iterations = $script:PasteProbeN; marker_prefix = 'P1-I-' } -Expected $imm.expected -BodyResult $imm
    }
    if (Test-CaseSelected 'clipboard-crossproc') {
        $cross = Invoke-CaseClipboardCrossProc
        Add-CaseResult -Name 'clipboard-crossproc' -Params @{ trials = 20; markers = 'P1-X-1..P1-X-10' } -Expected $cross.expected -BodyResult $cross
    }
    if (Test-CaseSelected 'postmessage-char') {
        $pmChar = Invoke-CasePostMessageChar
        Add-CaseResult -Name 'postmessage-char' -Params @{ text = ('abc' + [string][char]0x4E2D); modes = @('direct', 'hold') } -Expected $pmChar.expected -BodyResult $pmChar
    }
    if (Test-CaseSelected 'postmessage-key') {
        $pmKey = Invoke-CasePostMessageKey
        Add-CaseResult -Name 'postmessage-key' -Params @{ vk = 0x0D; scan = 0x1C } -Expected $pmKey.expected -BodyResult $pmKey
    }

    $passCount = @($script:Cases | Where-Object { $_.pass }).Count
    $failCount = $script:Cases.Count - $passCount
    $exitCode = if ($failCount -gt 0) { 1 } else { 0 }
} catch {
    $infraError = [string]$_.Exception.Message
    Write-Host ('INFRA_ERROR ' + $infraError)
} finally {
    try { $null = $script:HoldEvent.Set() } catch {}
    try {
        Invoke-Receiver -Msg 0x8008 -WParam 0
    } catch {}
    if ($null -ne $rxProc) {
        try {
            if (-not $rxProc.WaitForExit(5000)) {
                Stop-Process -Id $rxProc.Id -Force
                Write-Host 'RECEIVER_KILLED (did not exit within 5 s of QUIT)'
            }
        } catch {}
    }
    if ($script:ClipInitialState -eq 'text') {
        # Write, read back, rewrite on mismatch, up to 60 s. This machine's
        # clipboard is aggressively opened by other processes, so one
        # Set-ClipboardTextRetry without read-back verification is not proof
        # of a restored clipboard. Only a verified read-back counts.
        $restoreDeadline = [DateTime]::UtcNow.AddSeconds(60)
        $restoreOk = $false
        $restoreErr = ''
        while ([DateTime]::UtcNow -lt $restoreDeadline) {
            try {
                Set-ClipboardTextRetry -Text $script:SavedClip
            } catch {
                $restoreErr = ('set failed: ' + [string]$_.Exception.Message)
                Start-Sleep -Milliseconds 100
                continue
            }
            $back = Get-ClipboardTextWithRetry -TimeoutMs 2000
            if (($back.state -eq 'text') -and ($back.text -ceq $script:SavedClip)) {
                $restoreOk = $true
                break
            }
            if ($back.state -eq 'unknown') { $restoreErr = ('read-back failed: ' + $back.why) }
            elseif ($back.state -eq 'text') { $restoreErr = 'read-back mismatch' }
            else { $restoreErr = ('read-back state=' + $back.state) }
            Start-Sleep -Milliseconds 100
        }
        if ($restoreOk) {
            $script:ClipboardRestored = $true
            $script:ClipboardRestoreNote = 'restored (read back and verified)'
        } else {
            $script:ClipboardRestoreNote = ('failed: ' + $restoreErr)
            Write-Host 'CLIPBOARD_RESTORE_FAILED'
        }
    } elseif ($script:ClipInitialState -eq 'empty') {
        if (Clear-ClipboardRaw -TimeoutMs 5000) {
            $script:ClipboardRestoreNote = 'cleared: clipboard was empty before the run'
        } else {
            $script:ClipboardRestoreNote = 'failed to clear: clipboard was empty before the run'
            Write-Host 'CLIPBOARD_RESTORE_FAILED'
        }
    } elseif ($script:ClipInitialState -eq 'nontext') {
        $script:ClipboardRestoreNote = 'skipped: non-text clipboard content was replaced by fixture markers'
    }
    try {
        if ($script:PrevFgHwnd -gt 0 -and [WeixinProbeWin32]::IsWindow([IntPtr]$script:PrevFgHwnd)) {
            [void](Invoke-WeixinActivation -Hwnd $script:PrevFgHwnd -PreservePlacement)
            # The fixture windows closing can drop foreground to another window
            # right after a successful restore; re-check after a settle delay.
            Start-Sleep -Milliseconds 800
            $foregroundRestored = ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $script:PrevFgHwnd)
            $script:ForegroundRestoreNote = if ($foregroundRestored) { 'restored' } else { 'failed: foreground moved away after restore' }
        } else {
            $script:ForegroundRestoreNote = 'skipped: previous foreground window unavailable'
        }
    } catch {
        $script:ForegroundRestoreNote = ('failed: ' + [string]$_.Exception.Message)
    }

    if ($infraError) {
        Add-CaseResult -Name 'infra-error' -Params @{ stage = 'setup or run' } -Expected 'harness completes all cases' -BodyResult @{
            pass = $false
            reason = $infraError
            observed = ''
            evidence = @()
        }
    }

    $passCount = @($script:Cases | Where-Object { $_.pass }).Count
    $failCount = $script:Cases.Count - $passCount
    # ToArray (not @($list)): PS 5.1 throws ArgumentException when @() wraps a
    # List[object] used as a value inside a [pscustomobject][ordered] cast.
    $casesArr = $script:Cases.ToArray()
    $summary = [pscustomobject][ordered]@{
        started_at = $script:StartedAt.ToString('o')
        ended_at = [DateTime]::UtcNow.ToString('o')
        environment = [pscustomobject][ordered]@{
            ps_version = $PSVersionTable.PSVersion.ToString()
            dpi = $script:WindowDpi
            receiver_pid = $script:ReceiverPid
            receiver_log = $script:LogPath
            driver_dir = $DriverDir
            foreground_restored = $foregroundRestored
            foreground_restore = $script:ForegroundRestoreNote
            clipboard_restored = $script:ClipboardRestored
            clipboard_restore = $script:ClipboardRestoreNote
        }
        totals = [pscustomobject][ordered]@{ pass = $passCount; fail = $failCount }
        cases = $casesArr
    }
    try {
        $json = ConvertTo-Json -InputObject $summary -Depth 8
        [System.IO.File]::WriteAllText($summaryPath, ((ConvertTo-AsciiJson $json) + [Environment]::NewLine), $script:Utf8NoBom)
    } catch {
        Write-Host ('SUMMARY_WRITE_FAILED ' + $_.Exception.Message)
    }
    foreach ($c in $script:Cases) {
        if ($c.pass) {
            Write-Host ('PASS ' + $c.case)
        } else {
            Write-Host ('FAIL ' + $c.case + ' ' + $c.reason)
        }
    }
    Write-Host ('TOTAL pass={0} fail={1} summary={2}' -f $passCount, $failCount, $summaryPath)
    if ($failCount -gt 0) { $exitCode = 1 }
}

exit $exitCode
