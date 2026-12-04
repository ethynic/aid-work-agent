# Does the real WeChat search box accept system Unicode key input (KEYEVENTF_UNICODE)?
# The production helper Send-WeixinUnicodeChar (win32-lib.ps1) sets the nested value-type fields of INPUT from
# PowerShell, where that cannot take effect: every event leaves with wVk=0 and no scan code. The note above that
# helper ("the WeChat 4.x Qt search box drops characters injected this way") therefore never came from a working
# injector. This probe types the target name into the search box only, two ways per run:
#   1. the unmodified production helper (nothing is expected to land), then
#   2. the same events built in C#, where every field is really set,
# reads the box back after each character and closes the panel the production way. It never opens a chat and
# never sends. ASCII only; the query is built from code points in p1-lib.ps1.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [ValidateSet('hani','helper')][string]$Target = 'hani',
    [int]$Runs = 1
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
if ($Target -eq 'hani') { Set-P1TargetHani }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
# Same field layout as the production WeixinProbeWin32 type; the assignments happen in C#, where writing to the
# fields of an array element is a real write.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace P1U {
    [StructLayout(LayoutKind.Sequential)]
    public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Explicit)]
    public struct INPUTUNION { [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public MOUSEINPUT mi; }
    [StructLayout(LayoutKind.Sequential)]
    public struct INPUT { public uint type; public INPUTUNION u; }
    public static class Native {
        [DllImport("user32.dll", SetLastError = true)]
        public static extern uint SendInput(uint n, INPUT[] p, int cb);
        private static INPUT Event(ushort scan, bool keyUp) {
            INPUT[] e = new INPUT[1];
            e[0].type = 1;
            e[0].u.ki.wVk = 0;
            e[0].u.ki.wScan = scan;
            e[0].u.ki.dwFlags = 0x0004u | (keyUp ? 0x0002u : 0u);
            e[0].u.ki.time = 0;
            e[0].u.ki.dwExtraInfo = IntPtr.Zero;
            return e[0];
        }
        public static uint SendUnicode(ushort scan, bool keyUp) {
            INPUT[] e = new INPUT[1];
            e[0] = Event(scan, keyUp);
            return SendInput(1, e, Marshal.SizeOf(typeof(INPUT)));
        }
        public static string HexUnicode(ushort scan, bool keyUp) {
            INPUT v = Event(scan, keyUp);
            int size = Marshal.SizeOf(typeof(INPUT));
            IntPtr p = Marshal.AllocHGlobal(size);
            try {
                Marshal.StructureToPtr(v, p, false);
                byte[] b = new byte[size];
                Marshal.Copy(p, b, 0, size);
                return BitConverter.ToString(b);
            } finally { Marshal.FreeHGlobal(p); }
        }
    }
}
'@

# The search box of the open panel: count, text length, focus and the text itself (callers print counts only).
function Get-P1SearchEditBox([int64]$MainHwnd) {
    $edits = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::ClassNameProperty) 'mmui::XValidatorTextEdit')
    if ($edits.Count -ne 1) { return @{ Count = $edits.Count; Len = -1; Focused = $false; Text = $null } }
    $v = $null; $text = $null
    if ($edits[0].TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { $text = [string]$v.Current.Value }
    return @{ Count = 1; Len = $text.Length; Focused = $edits[0].Current.HasKeyboardFocus; Text = $text }
}
# True while the keyboard focus of the whole desktop is a WeChat search box: injected keys can only land there.
function Test-P1SearchEditFocused([int]$ProcessId) {
    try {
        $c = [Windows.Automation.AutomationElement]::FocusedElement.Current
        return ($c.ProcessId -eq $ProcessId -and $c.ClassName -ceq 'mmui::XValidatorTextEdit')
    } catch { return $false }
}
function Wait-P1SearchEditLen([int64]$MainHwnd, [int]$MinLen, [int]$TimeoutMs) {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $box = Get-P1SearchEditBox $MainHwnd
    while ($box.Len -lt $MinLen -and $sw.ElapsedMilliseconds -lt $TimeoutMs) { Start-Sleep -Milliseconds 40; $box = Get-P1SearchEditBox $MainHwnd }
    return @{ Box = $box; Ms = $sw.ElapsedMilliseconds }
}
# Value lengths of the chat composer(s) under the main window: shows whether anything leaked into the open chat.
function Get-P1ComposerLengths([int64]$MainHwnd) {
    $items = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
        Where-Object { $_.Current.ProcessId -eq $script:P1Pid -and $_.Current.ClassName -ceq 'mmui::ChatInputField' })
    $lens = foreach ($e in $items) { $v = $null; if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { ([string]$v.Current.Value).Length } else { -1 } }
    return ('count={0} lens={1}' -f $items.Count, (@($lens) -join ','))
}
# Byte image of what the production helper hands to SendInput: the same statements as its body, then the struct
# is marshalled. It shows which of its assignments take effect. Nothing is sent.
function Get-P1ProductionEventImage([char]$Char, [bool]$KeyUp) {
    $scan = [uint16][int]$Char
    $down = New-Object WeixinProbeWin32+INPUT
    $down.type = 1
    $down.u.ki.wVk = 0
    $down.u.ki.wScan = $scan
    $down.u.ki.dwFlags = 0x0004
    if ($KeyUp) { $down.u.ki.dwFlags = 0x0004 -bor 0x0002 }
    $down.u.ki.time = 0
    $down.u.ki.dwExtraInfo = [IntPtr]::Zero
    $size = [Runtime.InteropServices.Marshal]::SizeOf([type][WeixinProbeWin32+INPUT])
    $p = [Runtime.InteropServices.Marshal]::AllocHGlobal($size)
    try {
        [Runtime.InteropServices.Marshal]::StructureToPtr($down, $p, $false)
        $bytes = New-Object byte[] $size
        [Runtime.InteropServices.Marshal]::Copy($p, $bytes, 0, $size)
    } finally { [Runtime.InteropServices.Marshal]::FreeHGlobal($p) }
    return [BitConverter]::ToString($bytes)
}

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$query = $script:P1Target
Write-Output ('production win32-lib.ps1 sha256={0}' -f (Get-FileHash -Algorithm SHA256 -Path (Join-Path $DriverDir 'win32-lib.ps1')).Hash.ToLower().Substring(0, 16))
Write-Output ('query chars={0} code_points={1}' -f $query.Length, (($query.ToCharArray() | ForEach-Object { 'U+{0:X4}' -f [int]$_ }) -join ','))
Write-Output ('sizeof INPUT={0}' -f [Runtime.InteropServices.Marshal]::SizeOf([type][P1U.Input]))
Write-Output ('production helper event image, down: {0}' -f (Get-P1ProductionEventImage $query[0] $false))
Write-Output ('production helper event image, up:   {0}' -f (Get-P1ProductionEventImage $query[0] $true))
Write-Output ('C#-built event image, down:           {0}' -f [P1U.Native]::HexUnicode([uint16][int]$query[0], $false))
Write-Output ('C#-built event image, up:             {0}' -f [P1U.Native]::HexUnicode([uint16][int]$query[0], $true))
try {
    for ($i = 1; $i -le $Runs; $i++) {
        $t0 = Ts
        $idle = Get-P1IdleMs
        $composerBefore = Get-P1ComposerLengths $script:P1Main
        Write-Output ('=== run {0}: fg_is_main={1} overlay={2} idle_ms={3} composer {4} ===' -f $i, ([P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main), (Get-WeixinSearchOverlayHwnd), $idle, $composerBefore)
        if ((Get-WeixinSearchOverlayHwnd) -ne 0) { Write-Output '  SKIPPED: a search panel is already open; left untouched'; continue }
        if ($idle -lt 1500) { Write-Output ('  SKIPPED: input {0} ms ago (somebody may be operating); WeChat not touched' -f $idle); continue }
        $null = Invoke-WeixinActivation $script:P1Main
        Send-WeixinKeyChord -Keys @('CTRL','F') -ForegroundGuard { [P1.Native]::GetForegroundWindow().ToInt64() -eq $script:P1Main }
        $ov = 0
        for ($p = 0; $p -lt 20 -and -not $ov; $p++) { Start-Sleep -Milliseconds 150; $ov = Get-WeixinSearchOverlayHwnd }
        if (-not $ov) { Write-Output '  ABORT: the search panel did not open'; continue }
        $box = Get-P1SearchEditBox $script:P1Main
        Write-Output ('  panel open t+{0} ms: box count={1} len={2} focused={3} ui_focus_is_search_box={4}' -f ((Ts) - $t0), $box.Count, $box.Len, $box.Focused, (Test-P1SearchEditFocused $script:P1Pid))
        $guard = { (Test-P1ForegroundIsWeixin) -and (Test-P1SearchEditFocused $script:P1Pid) }
        if ($box.Count -ne 1 -or $box.Len -ne 0 -or -not $box.Focused -or -not (Test-P1SearchEditFocused $script:P1Pid)) {
            Write-Output '  ABORT: the search box is not the single empty focused box; nothing typed'
        } else {
            # 1. The unmodified production helper, as the old experiment would have used it.
            foreach ($ch in $query.ToCharArray()) { Send-WeixinUnicodeChar -Char $ch -ForegroundGuard $guard }
            $w1 = Wait-P1SearchEditLen $script:P1Main 1 1500
            $prodLanded = $w1.Box.Len
            Write-Output ('  1 production helper: chars={0} -> box len={1} after waiting {2} ms' -f $query.Length, $w1.Box.Len, $w1.Ms)
            $mid = Get-P1SearchEditBox $script:P1Main
            if ((Get-WeixinSearchOverlayHwnd) -eq 0) { Write-Output '  ABORT: the panel closed by itself; nothing else typed' }
            elseif ($mid.Len -lt 0) { Write-Output '  ABORT: the search box is not readable; nothing else typed' }
            elseif ($mid.Len -ne 0) { Write-Output ('  STOP: the production helper landed {0} chars; the C# part is skipped' -f $mid.Len) }
            elseif (-not (Test-P1SearchEditFocused $script:P1Pid)) { Write-Output '  ABORT: the search box lost the keyboard focus; nothing else typed' }
            else {
                # 2. The same events, built in C#. Every character is read back before the next one is sent.
                $perChar = @()
                $allMatch = $true
                for ($k = 0; $k -lt $query.Length; $k++) {
                    if (-not (& $guard)) { $allMatch = $false; $perChar += ('char{0}: guard failed, not sent' -f ($k + 1)); break }
                    $scan = [uint16][int]$query[$k]
                    $d = [P1U.Native]::SendUnicode($scan, $false)
                    $u = [P1U.Native]::SendUnicode($scan, $true)
                    $w = Wait-P1SearchEditLen $script:P1Main ($k + 1) 1500
                    $ok = ($w.Box.Text.Length -eq ($k + 1) -and $w.Box.Text -ceq $query.Substring(0, $k + 1))
                    if (-not $ok -or $d -ne 1 -or $u -ne 1) { $allMatch = $false }
                    $perChar += ('char{0}: sent={1}/{2} box len={3} after {4} ms prefix_match={5}' -f ($k + 1), $d, $u, $w.Box.Len, $w.Ms, $ok)
                }
                $perChar | ForEach-Object { Write-Output ('  2 ' + $_) }
                $final = Get-P1SearchEditBox $script:P1Main
                $match = ($final.Text -ceq $query)
                Write-Output ('  2 C#-built Unicode keys: box len={0} exact_match={1} t+{2} ms' -f $final.Len, $match, ((Ts) - $t0))
                if ($prodLanded -eq 0 -and $match) { Write-Output '  RESULT: the WeChat search box ACCEPTS system Unicode keys; the production helper landed nothing' }
                elseif ($prodLanded -eq 0) { Write-Output '  RESULT: working Unicode keys did NOT reproduce the query in the WeChat search box within 1500 ms per character' }
                else { Write-Output '  RESULT: unexpected, see the lines above' }
            }
        }
        # Close the panel the production way. Its fallback is an unguarded global ESC: only while WeChat is in front.
        $ov = Get-WeixinSearchOverlayHwnd
        if ($ov -and (Test-P1ForegroundIsWeixin)) { Close-WeixinSearchOverlay $ov }
        elseif ($ov) { Write-Output '  panel left open: WeChat is not in front' }
        for ($p = 0; $p -lt 10 -and (Get-WeixinSearchOverlayHwnd); $p++) { Start-Sleep -Milliseconds 300 }
        $after = Get-P1SearchEditBox $script:P1Main
        $overlayAfter = Get-WeixinSearchOverlayHwnd
        Write-Output ('  panel closed={0} search box after: count={1} len={2}' -f ($overlayAfter -eq 0), $after.Count, $after.Len)
        if ($after.Len -gt 0) {
            # Residue is removed only while the search box itself holds the keyboard focus and holds the probe query.
            if ($overlayAfter -eq 0 -and (Test-P1ForegroundIsWeixin) -and (Test-P1SearchEditFocused $script:P1Pid) -and $after.Text -ceq $query) {
                Send-WeixinKeyChord -Keys @('CTRL','A') -ForegroundGuard $guard
                Send-WeixinKeyChord -Keys @('DEL') -ForegroundGuard $guard
                Write-Output ('  residue removed under guard: search box len={0}' -f (Get-P1SearchEditBox $script:P1Main).Len)
            } else { Write-Output '  residue left in place: the search box is not focused or does not hold the probe query' }
        }
        $composerAfter = Get-P1ComposerLengths $script:P1Main
        Write-Output ('  composer after: {0} unchanged={1} total_ms={2}' -f $composerAfter, ($composerAfter -ceq $composerBefore), ((Ts) - $t0))
    }
} finally {
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
