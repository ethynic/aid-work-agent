# p5-input-reliability fixture: key-receiver.ps1
# Native receiver for the Weixin CLI input reliability probe.
#
# Owns exactly two top-level windows on one UI thread:
#   A "P1-KEY-RECEIVER"  (form + multiline TextBox = the editor)
#   B "P1-FOCUS-THIEF"   (form + TextBox, used to steal foreground/focus)
# Both forms and both text boxes are subclassed (NativeWindow) so every
# keyboard-related message PROCESSED by any of the four HWNDs is logged.
#
# Launch (own process, hidden console):
#   powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File key-receiver.ps1 `
#       -LogPath <log.jsonl> -ReadyFile <ready.json> -EventName <name>
#
# Log format: one JSON object per line (ASCII-escaped), appended + flushed at
# once. Key records carry msg/vk/scan/was_down/char_code/ctrl/shift/alt/
# fg_is_a/fg_is_b/focus_role; command/event records carry ev instead of msg.
# Modifier state is read with GetKeyState on the UI thread AT PROCESSING TIME,
# which is the whole point: it records what the consumer actually saw.
#
# Commands are posted (WM_APP+n) to window A's form HWND:
#   +1 HOLD      log ev:armed, block UI thread on EventName (10 s timeout),
#                log ev:released{timed_out} - queued keys are consumed late
#   +2 SLEEP     wParam = ms: ev:sleep, Thread.Sleep, ev:slept
#   +3 FOCUS_A   show + foreground window A, focus its editor, ev:focus_a
#   +4 STEAL_B   show + foreground window B, focus its editor, ev:steal_b
#   +5 CLEAR     clear both text boxes, ev:cleared
#   +6 SNAPSHOT  ev:snapshot{editor_text,thief_text} (only synthetic markers)
#   +7 READ_CLIP raw Win32 clipboard read (3 s OpenClipboard retry), ev:clip
#   +8 QUIT      ev:quit, then close
#
# The process exits on QUIT or after 120 s with no processed messages.

param(
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$ReadyFile,
    [Parameter(Mandatory = $true)][string]$EventName
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

if (-not ('P1ReceiverNative' -as [type])) {
    $rxCs = @'
using System;
using System.Runtime.InteropServices;
public static class P1ReceiverNative {
 [DllImport("user32.dll")] public static extern short GetKeyState(int vk);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern IntPtr GetFocus();
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
 [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
 [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
 [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
 [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool v);
 [DllImport("user32.dll", SetLastError = true)] public static extern bool OpenClipboard(IntPtr h);
 [DllImport("user32.dll", SetLastError = true)] public static extern bool CloseClipboard();
 [DllImport("user32.dll")] public static extern bool IsClipboardFormatAvailable(uint format);
 [DllImport("user32.dll")] public static extern IntPtr GetOpenClipboardWindow();
 [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr GetClipboardData(uint format);
 [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
 [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr c);
 [DllImport("user32.dll")] public static extern bool AreDpiAwarenessContextsEqual(IntPtr a, IntPtr b);
 [DllImport("user32.dll")] public static extern uint GetDpiForSystem();
 [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr GlobalLock(IntPtr h);
 [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GlobalUnlock(IntPtr h);
}
public class P1ReceiverSubclass : System.Windows.Forms.NativeWindow {
    public Action<uint, IntPtr, IntPtr> Handler;
    public Action<uint, IntPtr, IntPtr> PostHandler;
    protected override void WndProc(ref System.Windows.Forms.Message m) {
        if (Handler != null) { try { Handler((uint)m.Msg, m.WParam, m.LParam); } catch { } }
        base.WndProc(ref m);
        if (PostHandler != null) { try { PostHandler((uint)m.Msg, m.WParam, m.LParam); } catch { } }
    }
}
'@
    Add-Type -TypeDefinition $rxCs -ReferencedAssemblies System.Windows.Forms
}

$script:Clock = [System.Diagnostics.Stopwatch]::StartNew()
$script:Seq = 0
$script:LastActivityMs = 0.0
$script:Quitting = $false
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:EventName = $EventName
$script:KeyMsgs = @(0x100, 0x101, 0x102, 0x103, 0x104, 0x105, 0x106, 0x302)

function Write-RxLine([object]$Rec) {
    $Rec.seq = $script:Seq
    $script:Seq++
    $Rec.t_ms = [int64]$script:Clock.Elapsed.TotalMilliseconds
    $line = ConvertTo-Json -InputObject $Rec -Compress -Depth 4
    # Keep the log pure ASCII so consumers can read it with any encoding.
    $line = [regex]::Replace($line, '[^\x00-\x7F]', { param($m) ('\u{0:x4}' -f [int][char]$m.Value) })
    $script:LogWriter.WriteLine($line)
}

function Write-RxEv {
    # Param is $EvName, not $Ev: in an advanced function -EV is the common
    # parameter alias of -ErrorVariable and would collide.
    param([Parameter(Mandatory = $true)][string]$EvName, [hashtable]$Extra = @{})
    $rec = [pscustomobject][ordered]@{ seq = 0; t_ms = 0; ev = $EvName }
    foreach ($k in $Extra.Keys) {
        $rec | Add-Member -MemberType NoteProperty -Name $k -Value $Extra[$k]
    }
    Write-RxLine $rec
}

function Get-RxFocusRole {
    $f = [P1ReceiverNative]::GetFocus().ToInt64()
    if ($f -eq $script:HwndAEditor) { return 'editor' }
    if ($f -eq $script:HwndAForm) { return 'form' }
    if ($f -eq $script:HwndBEditor) { return 'thief_editor' }
    if ($f -eq $script:HwndBForm) { return 'thief_form' }
    return 'none'
}

function Get-RxProcessName([uint32]$ProcId) {
    # Process name only; never a window title or path with user data.
    try {
        $p = Get-Process -Id $ProcId -ErrorAction Stop
        return [string]$p.ProcessName
    } catch {
        return 'unknown'
    }
}

function Get-RxOpenClipboardHolder {
    # Returns both the process NAME (or 'unknown' when it cannot be resolved)
    # and the raw pid, so an unresolved name can still be looked up later.
    $h = [P1ReceiverNative]::GetOpenClipboardWindow()
    if ($h -eq [IntPtr]::Zero) { return @{ name = 'unknown'; pid = $null } }
    $openPid = [uint32]0
    [void][P1ReceiverNative]::GetWindowThreadProcessId($h, [ref]$openPid)
    if ($openPid -eq 0) { return @{ name = 'unknown'; pid = $null } }
    return @{ name = (Get-RxProcessName $openPid); pid = [int64]$openPid }
}

function Invoke-RxPasteProbe {
    # NOTE: this probe briefly holds the clipboard before the native paste,
    # which can amplify the empty-paste rate. Unperturbed single-shot data
    # comes from clipboard-busy-window.ps1, not from this instrumented path.
    #
    # Runs inside the editor WndProc BEFORE base handles WM_PASTE: answers,
    # at paste time, whether the clipboard was openable, whether Unicode text
    # was available, its sequence number AND its length (content only logged
    # for P1- fixture markers, so user text is never recorded). Together these
    # separate "clipboard content was wrong/empty at paste time" from "the
    # paste consumer failed although the content was correct".
    param([Parameter(Mandatory = $true)][string]$Role)
    $probeOpen = $false
    $unicodeAvailable = $false
    $clipSeq = [int64]0
    $holder = @{ name = ''; pid = $null }
    $probeLen = -1
    $probeText = ''
    $probeTextOmitted = $false
    if ($Role -eq 'editor') { $editorHwnd = [IntPtr]$script:HwndAEditor } else { $editorHwnd = [IntPtr]$script:HwndBEditor }
    if ([P1ReceiverNative]::OpenClipboard($editorHwnd)) {
        $probeOpen = $true
        $unicodeAvailable = [P1ReceiverNative]::IsClipboardFormatAvailable(13)
        $clipSeq = [int64][P1ReceiverNative]::GetClipboardSequenceNumber()
        if ($unicodeAvailable) {
            $h = [P1ReceiverNative]::GetClipboardData(13)
            if ($h -ne [IntPtr]::Zero) {
                $p = [P1ReceiverNative]::GlobalLock($h)
                if ($p -ne [IntPtr]::Zero) {
                    try {
                        $probeText = [System.Runtime.InteropServices.Marshal]::PtrToStringUni($p)
                        $probeLen = $probeText.Length
                        if (-not $probeText.StartsWith('P1-')) {
                            $probeText = ''
                            $probeTextOmitted = $true
                        }
                    } finally {
                        [void][P1ReceiverNative]::GlobalUnlock($h)
                    }
                }
            }
        }
        [void][P1ReceiverNative]::CloseClipboard()
    } else {
        $holder = Get-RxOpenClipboardHolder
    }
    Write-RxEv -EvName 'paste_probe' -Extra @{
        role = $Role
        probe_open = $probeOpen
        unicode_available = $unicodeAvailable
        clip_seq = $clipSeq
        probe_len = $probeLen
        probe_text = $probeText
        probe_text_omitted = $probeTextOmitted
        holder_process = $holder.name
        holder_pid = $holder.pid
    }
}

function Invoke-RxPostMessage {
    # Runs AFTER base.WndProc for the same message: records the post-paste
    # editor state so a paste that executed but inserted nothing is visible.
    param(
        [Parameter(Mandatory = $true)][string]$Role,
        [Parameter(Mandatory = $true)][uint32]$Msg,
        [Parameter(Mandatory = $true)][IntPtr]$WParam,
        [Parameter(Mandatory = $true)][IntPtr]$LParam
    )
    $script:LastActivityMs = $script:Clock.Elapsed.TotalMilliseconds
    if ((($Role -eq 'editor') -or ($Role -eq 'thief_editor')) -and ([int]$Msg -eq 0x302)) {
        $len = if ($Role -eq 'editor') { ([string]$script:EditorA.Text).Length } else { ([string]$script:EditorB.Text).Length }
        Write-RxEv -EvName 'paste_done' -Extra @{ role = $Role; editor_len = $len }
    }
}

function Invoke-RxPostWrapped {
    param(
        [Parameter(Mandatory = $true)][string]$Role,
        [Parameter(Mandatory = $true)][uint32]$Msg,
        [Parameter(Mandatory = $true)][IntPtr]$WParam,
        [Parameter(Mandatory = $true)][IntPtr]$LParam
    )
    try {
        Invoke-RxPostMessage -Role $Role -Msg $Msg -WParam $WParam -LParam $LParam
    } catch {
        try {
            Write-RxEv -EvName 'handler_error' -Extra @{
                role = $Role; msg = [int]$Msg; phase = 'post'; error = [string]$_.Exception.Message
            }
        } catch {}
    }
}

function Write-RxKeyRecord {
    param(
        [Parameter(Mandatory = $true)][string]$Role,
        [Parameter(Mandatory = $true)][int]$Msg,
        [Parameter(Mandatory = $true)][IntPtr]$WParam,
        [Parameter(Mandatory = $true)][IntPtr]$LParam
    )
    $vk = [int]$WParam.ToInt64()
    $lp = $LParam.ToInt64()
    $fg = [P1ReceiverNative]::GetForegroundWindow().ToInt64()
    $rec = [pscustomobject][ordered]@{
        seq = 0
        t_ms = 0
        role = $Role
        msg = $Msg
        vk = $vk
        scan = [int](($lp -shr 16) -band 0xFF)
        was_down = ((($lp -band 0x40000000) -ne 0))
        char_code = $null
        ctrl = (([P1ReceiverNative]::GetKeyState(0x11) -band 0x8000) -ne 0)
        shift = (([P1ReceiverNative]::GetKeyState(0x10) -band 0x8000) -ne 0)
        alt = (([P1ReceiverNative]::GetKeyState(0x12) -band 0x8000) -ne 0)
        fg_is_a = ($fg -eq $script:HwndAForm)
        fg_is_b = ($fg -eq $script:HwndBForm)
        focus_role = (Get-RxFocusRole)
    }
    if ($Msg -eq 0x102) { $rec.char_code = $vk }
    Write-RxLine $rec
}

function Invoke-RxActivate {
    # Same AttachThreadInput pattern as Invoke-WeixinActivation in win32-lib.ps1.
    param([Parameter(Mandatory = $true)][int64]$Hwnd)
    [void][P1ReceiverNative]::ShowWindow([IntPtr]$Hwnd, 9)  # SW_RESTORE
    for ($attempt = 0; $attempt -lt 3; $attempt++) {
        $attached = @()
        $current = [P1ReceiverNative]::GetCurrentThreadId()
        $targetPid = [uint32]0
        $target = [P1ReceiverNative]::GetWindowThreadProcessId([IntPtr]$Hwnd, [ref]$targetPid)
        $fgHwnd = [P1ReceiverNative]::GetForegroundWindow()
        $fgPid = [uint32]0
        $fgThread = if ($fgHwnd -ne [IntPtr]::Zero) {
            [P1ReceiverNative]::GetWindowThreadProcessId($fgHwnd, [ref]$fgPid)
        } else { 0 }
        try {
            foreach ($thread in @($fgThread, $target)) {
                if ($thread -and ($thread -ne $current) -and ($attached -notcontains $thread) -and
                    [P1ReceiverNative]::AttachThreadInput($current, $thread, $true)) {
                    $attached += $thread
                }
            }
            [void][P1ReceiverNative]::BringWindowToTop([IntPtr]$Hwnd)
            [void][P1ReceiverNative]::SetActiveWindow([IntPtr]$Hwnd)
            [void][P1ReceiverNative]::SetForegroundWindow([IntPtr]$Hwnd)
        } finally {
            [array]::Reverse($attached)
            foreach ($thread in $attached) {
                [void][P1ReceiverNative]::AttachThreadInput($current, $thread, $false)
            }
        }
        Start-Sleep -Milliseconds 150
        if ([P1ReceiverNative]::GetForegroundWindow().ToInt64() -eq $Hwnd) { return $true }
    }
    return $false
}

function Invoke-RxReadClipboard {
    # Raw Win32 clipboard read in THIS process; OpenClipboard retried up to 3 s.
    # Every failed open records who held the clipboard at that moment.
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $opened = $false
    $holderSeen = @{ name = ''; pid = $null }
    while ($sw.ElapsedMilliseconds -lt 3000) {
        if ([P1ReceiverNative]::OpenClipboard([IntPtr]::Zero)) { $opened = $true; break }
        $holderSeen = Get-RxOpenClipboardHolder
        Start-Sleep -Milliseconds 10
    }
    $seqNow = [int64][P1ReceiverNative]::GetClipboardSequenceNumber()
    if (-not $opened) {
        Write-RxEv -EvName 'clip' -Extra @{
            clip_len = -1; clip_text = ''; clip_seq = $seqNow
            read_ms = [int]$sw.ElapsedMilliseconds; why = 'open_failed'
            holder_process = $holderSeen.name
            holder_pid = $holderSeen.pid
        }
        return
    }
    try {
        $h = [P1ReceiverNative]::GetClipboardData(13)  # CF_UNICODETEXT
        if ($h -eq [IntPtr]::Zero) {
            Write-RxEv -EvName 'clip' -Extra @{
                clip_len = -1; clip_text = ''; clip_seq = $seqNow
                read_ms = [int]$sw.ElapsedMilliseconds; why = 'no_cf_unicode_text'
                holder_process = ''
                holder_pid = $null
            }
            return
        }
        $p = [P1ReceiverNative]::GlobalLock($h)
        if ($p -eq [IntPtr]::Zero) {
            Write-RxEv -EvName 'clip' -Extra @{
                clip_len = -1; clip_text = ''; clip_seq = $seqNow
                read_ms = [int]$sw.ElapsedMilliseconds; why = 'global_lock_failed'
                holder_process = ''
                holder_pid = $null
            }
            return
        }
        try {
            $text = [System.Runtime.InteropServices.Marshal]::PtrToStringUni($p)
        } finally {
            [void][P1ReceiverNative]::GlobalUnlock($h)
        }
        # Only fixture markers (P1- prefix) are logged verbatim; any other
        # clipboard content (e.g. the user's restored text) is length-only.
        $clipLogged = $text
        $clipOmitted = $false
        if (-not $text.StartsWith('P1-')) {
            $clipLogged = ''
            $clipOmitted = $true
        }
        Write-RxEv -EvName 'clip' -Extra @{
            clip_len = $text.Length
            clip_text = $clipLogged
            clip_text_omitted = $clipOmitted
            clip_seq = [int64][P1ReceiverNative]::GetClipboardSequenceNumber()
            read_ms = [int]$sw.ElapsedMilliseconds
            holder_process = ''
            holder_pid = $null
        }
    } finally {
        [void][P1ReceiverNative]::CloseClipboard()
    }
}

function Invoke-RxShutdown {
    if ($script:Quitting) { return }
    $script:Quitting = $true
    try { $script:IdleTimer.Stop() } catch {}
    foreach ($s in @($script:Subclasses)) { try { $s.ReleaseHandle() } catch {} }
    try { $script:FormB.Close() } catch {}
    try { $script:FormA.Close() } catch {}
    [void][System.Windows.Forms.Application]::Exit()
}

function Invoke-RxCommand {
    param(
        [Parameter(Mandatory = $true)][int]$Msg,
        [Parameter(Mandatory = $true)][IntPtr]$WParam
    )
    switch ($Msg) {
        0x8001 {
            # HOLD: block the UI thread so queued key events pile up and are
            # consumed only after release (the delayed-consumption scenario).
            Write-RxEv -EvName 'armed'
            $evt = $null
            try {
                $evt = [System.Threading.EventWaitHandle]::OpenExisting($script:EventName)
            } catch {
                $evt = New-Object System.Threading.EventWaitHandle(
                    $false, [System.Threading.EventResetMode]::ManualReset, $script:EventName)
            }
            $timedOut = (-not $evt.WaitOne(10000))
            $evt.Dispose()
            Write-RxEv -EvName 'released' -Extra @{ timed_out = $timedOut }
        }
        0x8002 {
            $ms = [int]$WParam.ToInt64()
            Write-RxEv -EvName 'sleep' -Extra @{ ms = $ms }
            Start-Sleep -Milliseconds $ms
            Write-RxEv -EvName 'slept' -Extra @{ ms = $ms }
        }
        0x8003 {
            [void](Invoke-RxActivate -Hwnd $script:HwndAForm)
            [void]$script:EditorA.Focus()
            Start-Sleep -Milliseconds 50
            Write-RxEv -EvName 'focus_a' -Extra @{
                fg_is_a = ([P1ReceiverNative]::GetForegroundWindow().ToInt64() -eq $script:HwndAForm)
                focus_role = (Get-RxFocusRole)
            }
        }
        0x8004 {
            [void](Invoke-RxActivate -Hwnd $script:HwndBForm)
            [void]$script:EditorB.Focus()
            Start-Sleep -Milliseconds 50
            Write-RxEv -EvName 'steal_b' -Extra @{
                fg_is_b = ([P1ReceiverNative]::GetForegroundWindow().ToInt64() -eq $script:HwndBForm)
                focus_role = (Get-RxFocusRole)
            }
        }
        0x8005 {
            $script:EditorA.Clear()
            $script:EditorB.Clear()
            Write-RxEv -EvName 'cleared'
        }
        0x8006 {
            Write-RxEv -EvName 'snapshot' -Extra @{
                editor_text = [string]$script:EditorA.Text
                thief_text = [string]$script:EditorB.Text
            }
        }
        0x8007 {
            Invoke-RxReadClipboard
        }
        0x8008 {
            Write-RxEv -EvName 'quit'
            # Defer shutdown so we are not releasing the subclasser from inside
            # its own WndProc.
            [void]$script:FormA.BeginInvoke([Action]{ Invoke-RxShutdown })
        }
    }
}

function Invoke-RxMessage {
    param(
        [Parameter(Mandatory = $true)][string]$Role,
        [Parameter(Mandatory = $true)][uint32]$Msg,
        [Parameter(Mandatory = $true)][IntPtr]$WParam,
        [Parameter(Mandatory = $true)][IntPtr]$LParam
    )
    $script:LastActivityMs = $script:Clock.Elapsed.TotalMilliseconds
    if (($Role -eq 'form') -and ($Msg -ge 0x8001) -and ($Msg -le 0x8008)) {
        Invoke-RxCommand -Msg ([int]$Msg) -WParam $WParam
        return
    }
    if ((($Role -eq 'editor') -or ($Role -eq 'thief_editor')) -and ([int]$Msg -eq 0x302)) {
        Invoke-RxPasteProbe -Role $Role
    }
    if ($script:KeyMsgs -contains [int]$Msg) {
        Write-RxKeyRecord -Role $Role -Msg ([int]$Msg) -WParam $WParam -LParam $LParam
    }
}

function Invoke-RxWrapped {
    param(
        [Parameter(Mandatory = $true)][string]$Role,
        [Parameter(Mandatory = $true)][uint32]$Msg,
        [Parameter(Mandatory = $true)][IntPtr]$WParam,
        [Parameter(Mandatory = $true)][IntPtr]$LParam
    )
    try {
        Invoke-RxMessage -Role $Role -Msg $Msg -WParam $WParam -LParam $LParam
    } catch {
        try {
            Write-RxEv -EvName 'handler_error' -Extra @{
                role = $Role; msg = [int]$Msg; error = [string]$_.Exception.Message
            }
        } catch {}
    }
}

# --- main -------------------------------------------------------------------
try {
    # FileShare.ReadWrite: the harness polls this file while we hold it open;
    # StreamWriter's default sharing makes concurrent readers fail.
    $logStream = New-Object System.IO.FileStream($LogPath,
        [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write,
        [System.IO.FileShare]::ReadWrite)
    $script:LogWriter = New-Object System.IO.StreamWriter($logStream, $script:Utf8NoBom)
    $script:LogWriter.AutoFlush = $true

    # Per-Monitor V2 before window creation so sizes/positions are physical px.
    $prevCtx = [P1ReceiverNative]::SetThreadDpiAwarenessContext([IntPtr](-4))
    $dpiOk = ($prevCtx -ne [IntPtr]::Zero)
    $scale = [Math]::Max(1.0, ([double][P1ReceiverNative]::GetDpiForSystem()) / 96.0)

    $w = [int](520 * $scale)
    $h = [int](240 * $scale)

    $script:FormA = New-Object System.Windows.Forms.Form
    $script:FormA.Text = 'P1-KEY-RECEIVER'
    $script:FormA.StartPosition = 'Manual'
    $script:FormA.FormBorderStyle = 'FixedSingle'
    $script:FormA.ShowInTaskbar = $false
    $script:FormA.Location = New-Object System.Drawing.Point([int](40 * $scale), [int](40 * $scale))
    $script:FormA.Size = New-Object System.Drawing.Size($w, $h)

    $script:EditorA = New-Object System.Windows.Forms.TextBox
    $script:EditorA.Multiline = $true
    $script:EditorA.Dock = 'Fill'
    $script:EditorA.ReadOnly = $false
    $script:EditorA.HideSelection = $false
    $script:EditorA.ScrollBars = 'Vertical'
    [void]$script:FormA.Controls.Add($script:EditorA)

    $script:FormB = New-Object System.Windows.Forms.Form
    $script:FormB.Text = 'P1-FOCUS-THIEF'
    $script:FormB.StartPosition = 'Manual'
    $script:FormB.FormBorderStyle = 'FixedSingle'
    $script:FormB.ShowInTaskbar = $false
    $script:FormB.Location = New-Object System.Drawing.Point([int](40 * $scale), [int]((40 + 240 + 24) * $scale))
    $script:FormB.Size = New-Object System.Drawing.Size($w, $h)

    $script:EditorB = New-Object System.Windows.Forms.TextBox
    $script:EditorB.Multiline = $true
    $script:EditorB.Dock = 'Fill'
    $script:EditorB.ReadOnly = $false
    $script:EditorB.HideSelection = $false
    $script:EditorB.ScrollBars = 'Vertical'
    [void]$script:FormB.Controls.Add($script:EditorB)

    # Force handle creation while both forms are still hidden; they are shown
    # only by FOCUS_A / STEAL_B so launching the fixture never disturbs the
    # desktop foreground.
    $script:HwndAForm = $script:FormA.Handle.ToInt64()
    $script:HwndAEditor = $script:EditorA.Handle.ToInt64()
    $script:HwndBForm = $script:FormB.Handle.ToInt64()
    $script:HwndBEditor = $script:EditorB.Handle.ToInt64()

    $script:Subclasses = @()
    $subAForm = New-Object P1ReceiverSubclass
    $subAForm.Handler = [Action[uint32, IntPtr, IntPtr]]{
        param($m, $wParam, $lParam)
        Invoke-RxWrapped -Role 'form' -Msg $m -WParam $wParam -LParam $lParam
    }
    $subAForm.AssignHandle($script:FormA.Handle)
    $script:Subclasses += $subAForm

    $subAEd = New-Object P1ReceiverSubclass
    $subAEd.Handler = [Action[uint32, IntPtr, IntPtr]]{
        param($m, $wParam, $lParam)
        Invoke-RxWrapped -Role 'editor' -Msg $m -WParam $wParam -LParam $lParam
    }
    $subAEd.PostHandler = [Action[uint32, IntPtr, IntPtr]]{
        param($m, $wParam, $lParam)
        Invoke-RxPostWrapped -Role 'editor' -Msg $m -WParam $wParam -LParam $lParam
    }
    $subAEd.AssignHandle($script:EditorA.Handle)
    $script:Subclasses += $subAEd

    $subBForm = New-Object P1ReceiverSubclass
    $subBForm.Handler = [Action[uint32, IntPtr, IntPtr]]{
        param($m, $wParam, $lParam)
        Invoke-RxWrapped -Role 'thief_form' -Msg $m -WParam $wParam -LParam $lParam
    }
    $subBForm.AssignHandle($script:FormB.Handle)
    $script:Subclasses += $subBForm

    $subBEd = New-Object P1ReceiverSubclass
    $subBEd.Handler = [Action[uint32, IntPtr, IntPtr]]{
        param($m, $wParam, $lParam)
        Invoke-RxWrapped -Role 'thief_editor' -Msg $m -WParam $wParam -LParam $lParam
    }
    $subBEd.PostHandler = [Action[uint32, IntPtr, IntPtr]]{
        param($m, $wParam, $lParam)
        Invoke-RxPostWrapped -Role 'thief_editor' -Msg $m -WParam $wParam -LParam $lParam
    }
    $subBEd.AssignHandle($script:EditorB.Handle)
    $script:Subclasses += $subBEd

    $ready = [pscustomobject][ordered]@{
        pid = $PID
        a_form = $script:HwndAForm
        a_editor = $script:HwndAEditor
        b_form = $script:HwndBForm
        b_editor = $script:HwndBEditor
    }
    $readyJson = ConvertTo-Json -InputObject $ready -Compress
    $readyJson = [regex]::Replace($readyJson, '[^\x00-\x7F]', { param($m) ('\u{0:x4}' -f [int][char]$m.Value) })
    [System.IO.File]::WriteAllText($ReadyFile, $readyJson, $script:Utf8NoBom)

    Write-RxEv -EvName 'started' -Extra @{
        pid = $PID; dpi_context_pm2 = $dpiOk; scale = $scale; event_name = $script:EventName
    }

    $script:IdleTimer = New-Object System.Windows.Forms.Timer
    $script:IdleTimer.Interval = 1000
    $script:IdleTimer.Add_Tick({
        $idleMs = ($script:Clock.Elapsed.TotalMilliseconds) - ($script:LastActivityMs)
        if ($idleMs -gt 120000) { Invoke-RxShutdown }
    })
    $script:IdleTimer.Start()

    [void][System.Windows.Forms.Application]::Run()
    try { $script:LogWriter.Flush() } catch {}
    try { $script:LogWriter.Dispose() } catch {}
    exit 0
} catch {
    try {
        [System.IO.File]::WriteAllText(
            ($ReadyFile + '.error'),
            ('receiver failed: {0}' -f $_.Exception.Message),
            $script:Utf8NoBom)
    } catch {}
    exit 1
}
