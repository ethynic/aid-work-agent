param([Parameter(Mandatory)][string]$DriverDir, [switch]$MentionOnly)
$ErrorActionPreference = 'Stop'
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public static class WeComWin32 {
    public static uint Sequence;
    public static bool Publishing;
    public static long Owner;
    public static int Reads;
    public static int PasteReads;
    public static int Copies;
    public static int Pastes;
    public static int MentionCopies;
    public static int MentionSelections;
    public static int MentionClearTransientSamples;
    public static int ForeignReads;
    public static bool SearchFocused;
    public static byte[] Rich;
    public static byte[] ComposerRich;
    public static bool PastePrepared;
    public static string Text;
    public static string Composer;
    public static string Mode;
    public static bool GeometryChanged;
    public static bool Selected;
    public static bool AtStart;
    public static List<string> Keys = new List<string>();
    public static List<string> Actions = new List<string>();
    public struct POINT { public int X, Y; }
    public static IntPtr WindowFromPoint(POINT point) {
        if (point.X != 762 || point.Y != 634) throw new InvalidOperationException("unexpected click point");
        return (IntPtr)(Mode == "pointer-foreign" || Mode == "click-recovery-covered" ? 404 : 101);
    }
    public static uint GetDpiForWindow(IntPtr hwnd) { return 96; }
    public static bool IsWindow(IntPtr hwnd) { return hwnd.ToInt64() == 101; }
    public static IntPtr GetForegroundWindow() { return WeComSearchFocusWin32.GetForegroundWindow(); }
    public static bool BringWindowToTop(IntPtr hwnd) { return true; }
    public static bool SetForegroundWindow(IntPtr hwnd) {
        WeComWin32.Actions.Add("activate");
        if (Mode != "foreground-rejected" && (Mode != "click-recovery-denied" || !Actions.Contains("title"))) {
            WeComSearchFocusWin32.Front = hwnd.ToInt64();
        }
        return true;
    }
    public static uint GetClipboardSequenceNumber() { return Sequence; }
    public static IntPtr GetClipboardOwner() { return (IntPtr)Owner; }
    public static uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid) {
        pid = hwnd.ToInt64() == 202 ? 7u : 49232u; return 1;
    }
    public static uint MapVirtualKeyW(uint vk, uint mapType) { return vk; }
    public static bool PostMessageW(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam) {
        if (hwnd.ToInt64() != 101) throw new InvalidOperationException("unexpected target");
        Keys.Add(wParam.ToInt64() + ":" + message);
        if (wParam.ToInt64() == 39 && message == 0x100) {
            if (Mode != "selected-after-right") Selected = false;
            if (Mode == "lost-after-right") WeComSearchFocusWin32.Front = 404;
        }
        return wParam.ToInt64() != 13 || (Mode != "enter-down-rejected" || message != 0x100) &&
            (Mode != "enter-up-rejected" || message != 0x101);
    }
}
public static class WeComAttach32 {
    public static uint GetCurrentThreadId() { return 9; }
    public static bool AttachThreadInput(uint source, uint target, bool attach) { return true; }
}
public static class WeComSearchFocusWin32 {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
        public uint cbSize, flags;
        public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
        public RECT rcCaret;
    }
    public static long Front;
    public static int X, Y;
    public static IntPtr GetForegroundWindow() { return (IntPtr)Front; }
    public static IntPtr GetAncestor(IntPtr hwnd, uint flags) { return hwnd; }
    public static bool GetCursorPos(out POINT point) { point = new POINT { X = X, Y = Y }; return true; }
    public static bool GetGUIThreadInfo(uint thread, ref GUITHREADINFO info) {
        if (thread != 0 || info.cbSize != Marshal.SizeOf(typeof(GUITHREADINFO))) throw new InvalidOperationException("unexpected foreground focus query");
        info.hwndActive = (IntPtr)Front;
        info.hwndFocus = (IntPtr)(WeComWin32.Mode == "foreign-caret" ? 404 : Front);
        info.hwndCaret = info.hwndFocus;
        info.rcCaret.Left = WeComWin32.Mode == "offset-title" ? 420 : WeComWin32.Mode == "left-pane-caret" ? 399 :
            !WeComWin32.AtStart && WeComWin32.Composer.Length > 0 ? 650 : 432;
        if (WeComWin32.MentionClearTransientSamples > 0) {
            WeComWin32.MentionClearTransientSamples--;
            info.rcCaret.Left = 670;
        }
        info.rcCaret.Top = WeComWin32.Mode == "search-caret" || WeComWin32.SearchFocused ? 27 : WeComWin32.Selected ? -32000 : 561;
        info.rcCaret.Bottom = info.rcCaret.Top + 1;
        return true;
    }
}
public static class WeComForegroundInput {
    public static uint LastInputTick() {
        if (WeComWin32.Mode == "state-failed") throw new InvalidOperationException("no state available");
        return 934;
    }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    public static bool SetCursorPos(int x, int y) { WeComSearchFocusWin32.X = x; WeComSearchFocusWin32.Y = y; return true; }
    public static bool ClientToScreen(IntPtr hwnd, ref POINT point) { return true; }
    public static bool LeftClick(IntPtr target, int expectedX, int expectedY) {
        if (target.ToInt64() != WeComSearchFocusWin32.Front) throw new InvalidOperationException("click outside foreground window");
        if (WeComSearchFocusWin32.X != expectedX || WeComSearchFocusWin32.Y != expectedY) throw new InvalidOperationException("click outside actual composer point");
        WeComWin32.Actions.Add("input-click");
        WeComWin32.Selected = false;
        return true;
    }
    public static bool TypePlainUnicode(IntPtr target, IntPtr expectedFocus, string text) {
        if (target.ToInt64() != 101 || expectedFocus.ToInt64() != 101 ||
            target.ToInt64() != WeComSearchFocusWin32.Front) throw new InvalidOperationException("unexpected Unicode target");
        WeComWin32.Actions.Add("unicode-text");
        if (WeComWin32.Mode == "retry-unicode-rejected") {
            WeComWin32.Composer = text.Substring(0, 1);
            return false;
        }
        if (WeComWin32.Mode == "retry-unicode-mismatch") text += "unexpected";
        if (WeComWin32.Selected) WeComWin32.ComposerRich = null;
        WeComWin32.Composer = WeComWin32.Selected ? text : WeComWin32.Composer + text;
        WeComWin32.Selected = false;
        return true;
    }
    public static bool KeyPress(IntPtr target, ushort vk, bool control) {
        if (target.ToInt64() != WeComSearchFocusWin32.Front || control != (vk != 0x2E && vk != 0x27)) throw new InvalidOperationException("unexpected global input");
        WeComWin32.Actions.Add(control ? "ctrl-" + vk.ToString("X") : vk == 0x2E ? "delete" : "right");
        bool mention = WeComWin32.Mode.StartsWith("mention-");
        bool empty = WeComWin32.Composer.Length == 0;
        WeComWin32.AtStart = vk == 0x24;
        if (vk == 0x41) {
            if (mention && ++WeComWin32.MentionSelections == 1) {
                if (WeComWin32.Mode == "mention-old-select-rejected") return false;
                if (WeComWin32.Mode == "mention-old-select-dropped") return true;
                if (WeComWin32.Mode == "mention-old-focus-changed") WeComWin32.SearchFocused = true;
            }
            if (WeComWin32.Mode == "retry-select-rejected" && WeComWin32.Copies == 1) return false;
            WeComWin32.Selected = !empty;
            if (WeComWin32.Mode == "retry-unicode-focus-lost" && WeComWin32.Copies == 1) WeComSearchFocusWin32.Front = 404;
        }
        if (vk == 0x2E) {
            if (WeComWin32.Mode == "mention-old-delete-rejected") return false;
            // Delete at the end of a draft cannot remove it if Ctrl+A was lost.
            if (!WeComWin32.Selected || WeComWin32.Mode == "draft-delete-dropped" || WeComWin32.Mode == "mention-old-delete-dropped") return true;
            WeComWin32.Composer = ""; WeComWin32.ComposerRich = null; WeComWin32.Selected = false;
            if (WeComWin32.Mode == "mention-old-clear-settles") WeComWin32.MentionClearTransientSamples = 1;
        }
        if (vk == 0x27) WeComWin32.Selected = false;
        if (vk == 0x56) {
            WeComWin32.Pastes++;
            WeComWin32.PastePrepared = false;
            if (WeComWin32.Mode == "paste-not-posted") return false;
            if (WeComWin32.Mode == "retry-both-pastes-missed" || WeComWin32.Mode.StartsWith("retry-unicode-") || WeComWin32.Mode == "retry-clipboard-changed" ||
                (WeComWin32.Mode == "retry-paste-missed" && WeComWin32.Pastes == 1)) return true;
            WeComWin32.Composer = WeComWin32.Selected ? WeComWin32.Text : WeComWin32.Composer + WeComWin32.Text;
            if (mention) WeComWin32.ComposerRich = WeComWin32.Mode == "mention-wrong-draft" ? new byte[] { 2 } : WeComWin32.Rich;
            WeComWin32.Selected = false;
            if (WeComWin32.Mode == "lost-before-copy") WeComSearchFocusWin32.Front = 404;
        }
        if (vk == 0x43) {
            if (!WeComWin32.Selected && !empty) throw new InvalidOperationException("copy without selection");
            WeComWin32.Copies++;
            if (empty) return true;
            if (WeComWin32.Copies == 1) {
                if (WeComWin32.Mode == "lost-during-copy") {
                    WeComSearchFocusWin32.Front = 404;
                    return true;
                }
                if (WeComWin32.Mode == "retry-copy" || WeComWin32.Mode == "retry-wrong-title" ||
                    WeComWin32.Mode == "retry-select-rejected" || WeComWin32.Mode == "retry-clipboard-changed" ||
                    WeComWin32.Mode.StartsWith("retry-unicode-", StringComparison.Ordinal)) return true;
            }
            if (WeComWin32.Mode == "stale-clipboard" ||
                ((WeComWin32.Mode == "retry-paste-missed" || WeComWin32.Mode == "retry-both-pastes-missed") &&
                string.IsNullOrEmpty(WeComWin32.Composer))) return true;
            if (WeComWin32.Mode == "copy-not-posted") return false;
            WeComWin32.Sequence++;
            WeComWin32.Owner = WeComWin32.Mode == "foreign-clipboard" ? 404 : 202;
            WeComWin32.Publishing = WeComWin32.Mode.StartsWith("publishing-");
            string text = WeComWin32.Composer.Replace("\r\n", "\n").Replace("\r", "\n");
            switch (WeComWin32.Mode) {
                case "empty-copy": text = ""; break;
                case "wrong-composer": text = "another-private-draft"; break;
                case "trimmed-composer": text = text.Trim(); break;
                case "different-case": text = text.Replace("Exact", "exact"); break;
                case "trailing-copy-difference": text += "\n "; break;
            }
            WeComWin32.Text = text;
            if (mention) {
                WeComWin32.Rich = WeComWin32.ComposerRich ?? new byte[] { 0 };
                if (WeComWin32.Pastes > 0) WeComWin32.MentionCopies++;
            }
        }
        return true;
    }
}
public class ComposerData {
    public byte[] Rich;
    public void SetData(string format, bool autoConvert, System.IO.MemoryStream value) { Rich = value.ToArray(); }
    public bool GetDataPresent(string format, bool autoConvert) { return Rich != null; }
    public byte[] GetData(string format, bool autoConvert) { return Rich; }
}
public static class ComposerClipboard {
    public static DateTime UtcNow = DateTime.UtcNow;
    public static void SetDataObject(ComposerData data, bool copy) {
        WeComWin32.Rich = data.Rich;
        WeComWin32.Text = "@Synthetic mention Exact body";
        WeComWin32.Owner = 404;
        WeComWin32.Sequence++;
        WeComWin32.PastePrepared = true;
    }
    public static ComposerData GetDataObject() {
        if (!WeComWin32.PastePrepared && WeComWin32.Owner != 202) {
            WeComWin32.ForeignReads++;
            throw new InvalidOperationException("scrub-me-private-text");
        }
        var snapshot = new ComposerData { Rich = WeComWin32.Rich };
        if (WeComWin32.Mode == "mention-rich-takeover" && WeComWin32.MentionCopies == 1) {
            WeComWin32.Owner = 404;
            WeComWin32.Sequence++;
        }
        return snapshot;
    }
    public static string GetText(object format) {
        if (WeComWin32.PastePrepared) {
            WeComWin32.PasteReads++;
            switch (WeComWin32.Mode) {
                case "paste-clipboard-once": if (WeComWin32.PasteReads == 1) WeComWin32.Owner = 202; break;
                case "paste-clipboard-empty": return "";
                case "paste-clipboard-delayed": if (WeComWin32.PasteReads == 1) return ""; break;
                case "paste-clipboard-transient-read-error":
                    if (WeComWin32.PasteReads == 1) throw new InvalidOperationException("scrub-me-private-text");
                    break;
                case "paste-clipboard-mismatch": return "scrub-me-private-text";
                case "paste-clipboard-owner-changed": WeComWin32.Owner = 202; break;
            }
            return WeComWin32.Text;
        }
        WeComWin32.Reads++;
        if (WeComWin32.Publishing || WeComWin32.Mode == "same-owner-during-read") WeComWin32.Sequence++;
        if (WeComWin32.Mode.StartsWith("mention-")) {
            if (WeComWin32.Owner != 202) {
                WeComWin32.ForeignReads++;
                throw new InvalidOperationException("scrub-me-private-text");
            }
            if ((WeComWin32.MentionCopies == 1 &&
                    (WeComWin32.Mode == "mention-takeover" || WeComWin32.Mode == "mention-twice" ||
                     WeComWin32.Mode == "mention-other-control" || WeComWin32.Mode == "mention-window-moved")) ||
                (WeComWin32.MentionCopies == 2 && WeComWin32.Mode == "mention-twice") ||
                (WeComWin32.MentionCopies == 0 && WeComWin32.Reads == 1 && WeComWin32.Mode == "mention-template-takeover")) {
                WeComWin32.Owner = 404;
                WeComWin32.Sequence++;
                WeComWin32.SearchFocused = WeComWin32.Mode == "mention-other-control";
                WeComWin32.GeometryChanged = WeComWin32.Mode == "mention-window-moved";
            }
        }
        if (WeComWin32.Mode == "read-failed" || WeComWin32.Mode == "mention-old-template-read-failed")
            throw new InvalidOperationException("scrub-me-private-text");
        if (WeComWin32.Mode == "during-read-change" || (WeComWin32.Mode == "first-read-change" && WeComWin32.Reads == 1)) { WeComWin32.Owner = 404; WeComWin32.Sequence++; }
        if (WeComWin32.Mode == "owner-only-change") WeComWin32.Owner = 404;
        if (WeComWin32.Mode == "window-moved") WeComWin32.GeometryChanged = true;
        if (WeComWin32.Mode == "lost-after-copy") WeComSearchFocusWin32.Front = 404;
        if (WeComWin32.Mode.StartsWith("first-copy-empty", StringComparison.Ordinal)) {
            if (WeComWin32.Reads == 1) return "";
            if (WeComWin32.Mode == "first-copy-empty-then-different") return "another-private-draft";
        }
        return WeComWin32.Text;
    }
}
'@

$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $DriverDir 'message-send.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
foreach ($fn in $ast.EndBlock.Statements) {
    if ($fn -isnot [Management.Automation.Language.FunctionDefinitionAst]) { continue }
    . ([scriptblock]::Create($fn.Extent.Text.Replace('[Windows.Forms.Clipboard]', '[ComposerClipboard]').
        Replace('[DateTime]::UtcNow', '[ComposerClipboard]::UtcNow')))
}
$mentionSource = [IO.File]::ReadAllText((Join-Path $DriverDir '_mention-composer.ps1'))
. ([scriptblock]::Create($mentionSource.Replace('[Windows.Forms.Clipboard]', '[ComposerClipboard]').
    Replace('[Windows.Forms.DataObject]', '[ComposerData]')))
$run = $ast.Find({ param($n) $n -is [Management.Automation.Language.CommandAst] -and $n.GetCommandName() -eq 'Invoke-DriverMain' }, $true)
$body = ($run.CommandElements | Where-Object { $_ -is [Management.Automation.Language.ScriptBlockExpressionAst] }).ScriptBlock.GetScriptBlock()

function Initialize-WeComWin32 {}
function Initialize-WeComAttachInput {}
function Resolve-WeComMainWindow { return 101 }
function Get-WeComCachedPoints {
    $titleX = if ([WeComWin32]::Mode -eq 'offset-title') { 475 } else { 438 }
    return @{ x = $titleX; y = 38; divider_x = 400; input_x = 762; input_y = 634; source = 'cache'; cache_path = (Join-Path $env:TEMP ([guid]::NewGuid().ToString())) }
}
function Get-WeComWindowInfo { return @{ Hwnd = 101; Pid = 7; Visible = $true; Class = 'WeWorkWindow'; X = [int][WeComWin32]::GeometryChanged; Y = 0; W = 1117; H = 768 } }
function Test-WeComMainWindow { return $true }
function Get-WeComTopLevelWindows([uint32[]]$ProcessIds) {
    $mode = [WeComWin32]::Mode
    $main = Get-WeComWindowInfo
    if ($mode -eq 'live-replaced-main') { $main.Hwnd = 303 }
    $main
    if ($ProcessIds -notcontains 7 -or $ProcessIds.Count -ne 1) { throw 'expected only the target process' }
    if ($mode -in @('live-helpers','live-mismatch')) {
        @{ Hwnd = 201; Visible = $true; Pid = 7; W = 195; H = 32; Class = 'SoPY_Status' }
        @{ Hwnd = 202; Visible = $true; Pid = 7; W = 316; H = 81; Class = 'DuiMenuWnd' }
        @{ Hwnd = 203; Visible = $true; Pid = 7; W = 400; H = 194; Class = 'SearchResultWindow2' }
        @{ Hwnd = 204; Visible = $true; Pid = 7; W = 400; H = 776; Class = 'SearchResultWindow2' }
        @{ Hwnd = 205; Visible = $true; Pid = 7; W = 320; H = 289; Class = 'UserInfoWindow' }
        @{ Hwnd = 206; Visible = $true; Pid = 7; W = 900; H = 650; Class = 'OtherWindow' }
        @{ Hwnd = 207; Visible = $false; Pid = 7; W = 900; H = 650; Class = 'WwStandaloneConversationWnd' }
    }
    if ($mode -eq 'live-second-main') {
        @{ Hwnd = 202; Visible = $true; Pid = 7; W = 900; H = 650; Class = 'WeWorkWindow' }
    }
    if ($mode -eq 'live-minimized') {
        @{ Hwnd = 202; Visible = $true; Pid = 7; X = -32000; Y = -32000; W = 0; H = 0; Class = 'WwStandaloneConversationWnd' }
    }
    if ($mode -eq 'live-standalone' -or ($mode -eq 'live-new-chat' -and $script:Actions.Contains('live'))) {
        @{ Hwnd = 202; Visible = $true; Pid = 7; W = 900; H = 650; Class = 'WwStandaloneConversationWnd' }
    }
}
function Invoke-WeComLiveSessionProbe {
    $repeat = $script:Actions.Contains('live')
    [void]$script:Actions.Add('live')
    if ($repeat -and $FallbackTitle) { return 'timeout' }
    if ([WeComWin32]::Mode -like '*live-unavailable') { return 'unknown' }
    if ([WeComWin32]::Mode -eq 'live-lost-focus') { [WeComSearchFocusWin32]::Front = 404 }
    if ([WeComWin32]::Mode -eq 'live-mismatch' -or [WeComWin32]::Copies -gt 0) { return 'mismatch:scan' }
    return 'match:cache'
}
function Open-WeComNamedChat { param($Hwnd, $Name)
    $script:SearchName = $Name
    [void]$script:Actions.Add('navigate')
}
function Get-WeComSearchPanels { param($Main)
    if ([WeComWin32]::Mode -eq 'current-panel') { return @{ Hwnd = 404 } }
}
function Get-WeComCopiedTitle { param($Hwnd, $Section, $Point, [switch]$RetryUnconfirmed, [switch]$SelfConversation, [switch]$RequireForeground, $CurrentChatState)
    [void]$script:Actions.Add('title')
    [void]$script:TitleModes.Add($SelfConversation.IsPresent)
    [void]$script:TitleForegroundModes.Add($RequireForeground.IsPresent)
    [void]$script:TitleRetryModes.Add($RetryUnconfirmed.IsPresent)
    if ($CurrentChatState) {
        Assert-True ($RequireForeground -and -not $RetryUnconfirmed) 'reuse needs one protected foreground title read'
        if ([WeComWin32]::Mode -eq 'current-mismatch') { return $TargetName.ToLowerInvariant() }
        if ([WeComWin32]::Mode -eq 'current-conflict') { return $null }
        if ([WeComWin32]::Mode -eq 'current-lost') { [WeComSearchFocusWin32]::Front = 404 }
    }
    if ($GroupTitle) {
        if ($RetryTitle -and $script:TitleModes.Count -gt 1) { return $RetryTitle }
        return $GroupTitle
    }
    if ($FallbackTitle -and ($CheckLive -or [WeComWin32]::Copies -gt 0)) { return $FallbackTitle }
    if ([WeComWin32]::Mode -eq 'retry-wrong-title' -and [WeComWin32]::Copies -gt 0) { return 'other-private-chat' }
    if ([WeComWin32]::Mode -like 'click-recovery-*') {
        if ($script:TitleModes.Count -eq 1) {
            [WeComSearchFocusWin32]::Front = 404
            if ([WeComWin32]::Mode -eq 'click-recovery-window-moved') { [WeComWin32]::GeometryChanged = $true }
        } else {
            if ([WeComWin32]::Mode -eq 'click-recovery-other-title') { return $TargetName.ToLowerInvariant() }
            if ([WeComWin32]::Mode -eq 'click-recovery-copy-unconfirmed') { throw 'scrub-me-private-text' }
            if ([WeComWin32]::Mode -eq 'click-recovery-lost-again') { [WeComSearchFocusWin32]::Front = 404 }
        }
    }
    return $TargetName
}
function Invoke-WeComMentionCodec($Python, $Request) {
    Assert-True ($Request.text -ceq $Text -and $Request.members.Count -eq 1 -and
        $Request.members[0].user_id -eq '9007199254740999') 'the full body and exact member ID must reach the codec'
    if ($Request.action -eq 'build') {
        Assert-True ($Request.seed -ceq [WeComWin32]::Composer -and $Request.archive -ceq 'AA==') 'only the exact newly entered plain template may reach the codec'
        return 'AQ=='
    }
    if ($Request.archive -cne 'AQ==') { return 'member_mismatch' }
    if ([WeComWin32]::Mode -eq 'mention-wrong-body') { return 'body_mismatch' }
    if ([WeComWin32]::Mode -eq 'mention-change-after-proof') {
        [WeComWin32]::Owner = 404
        [WeComWin32]::Sequence++
    }
    if ([WeComWin32]::Mode -eq 'mention-focus-after-proof') { [WeComSearchFocusWin32]::Front = 404 }
    return 'verified'
}
function Set-Clipboard { param($Value)
    [void]$script:Actions.Add('set-clipboard')
    [WeComWin32]::PastePrepared = $true
    [WeComWin32]::Text = $Value; [WeComWin32]::Owner = 404
    if ([WeComWin32]::Mode -ne 'paste-clipboard-same-generation') { [WeComWin32]::Sequence++ }
    if ([WeComWin32]::Mode -eq 'lost-before-paste') { [WeComSearchFocusWin32]::Front = 404 }
}
function Start-Sleep { param($Milliseconds)
    if ([WeComWin32]::Publishing) {
        # Each copy publishes more formats before its Unicode snapshot is stable.
        [WeComWin32]::Sequence += 9
        if ([WeComWin32]::Mode -eq 'publishing-continuously') {
            [ComposerClipboard]::UtcNow = [ComposerClipboard]::UtcNow.AddMilliseconds($Milliseconds)
            return
        }
        if ([WeComWin32]::Mode -eq 'publishing-takeover') { [WeComWin32]::Owner = 404 }
        if ([WeComWin32]::Mode -eq 'publishing-focus-lost') { [WeComSearchFocusWin32]::Front = 404 }
        [WeComWin32]::Publishing = $false
    }
    if ($Milliseconds -eq 75 -and [WeComWin32]::Reads -eq 1) {
        switch ([WeComWin32]::Mode) {
            'first-copy-empty-new-generation' { [WeComWin32]::Sequence++ }
            'first-copy-empty-new-owner' { [WeComWin32]::Owner = 404 }
            'first-copy-empty-lost-focus' { [WeComSearchFocusWin32]::Front = 404 }
        }
    }
    # Advance the copy deadline without sleeping through every intentionally lost copy.
    if ($Milliseconds -eq 75) { [ComposerClipboard]::UtcNow = [ComposerClipboard]::UtcNow.AddMilliseconds($Milliseconds) }
    if ($Milliseconds -gt 0 -and $Milliseconds -le 45) {
        Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds $Milliseconds
    }
}
function Get-WeComCopyFocusTrace($Copy) {
    if ([WeComWin32]::Mode -eq 'diagnostic-focus-failed') { throw 'scrub-me-private-text' }
    return 'focus_hwnd=101 caret_hwnd=101'
}
function Write-DriverLog { param($Msg)
    if ([WeComWin32]::Mode -eq 'live-before-click' -and $Msg -like 'text_send phase=composer_click_begin *') {
        [WeComSearchFocusWin32]::Front = 404
    }
    if ([WeComWin32]::Mode -eq 'diagnostic-log-failed') { throw 'scrub-me-private-text' }
    if (([WeComWin32]::Mode -eq 'paste-clipboard-generation-changed' -or
            ([WeComWin32]::Mode -eq 'retry-clipboard-changed' -and [WeComWin32]::Pastes -eq 1)) -and
        $Msg -like 'text_send phase=paste_begin*') {
        [WeComWin32]::Sequence++
    }
    [void]$script:Logs.Add($Msg)
}
function Assert-True($Value, [string]$Why) { if (-not $Value) { throw $Why } }
function Get-WeComWindowCrop { param($Hwnd, $Main, $Region)
    Assert-True ($Hwnd -eq 101 -and [WeComWin32]::Selected -and $Region.X -eq 650 -and $Region.Y -eq 582 -and
        $Region.Width -eq 225 -and $Region.Height -eq 105) 'the isolated capture must follow the actual click around the selected composer'
    $bitmap = [Drawing.Bitmap]::new($Region.Width, $Region.Height)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    try {
        $graphics.Clear([Drawing.Color]::White)
        $graphics.FillRectangle([Drawing.Brushes]::LightBlue, 0, 46, $Region.Width, 14)
    } finally { $graphics.Dispose() }
    return $bitmap
}

$TargetName = 'Synthetic group'
$Section = 'group'
$Text = "  Exact测试$([char]::ConvertFromUtf32(0x1F642))  `r`n Second`rThird `nEnd  "
$singleLineText = "  Exact$([char]0x6D4B)$([char]0x8BD5)$([char]::ConvertFromUtf32(0x1F642)) e$([char]0x0301)  "
function Run-Case([string]$Mode, [string]$ArtifactDir, [switch]$CaptureComposerFailure, [switch]$SelfConversation, [string]$Message,
        [string]$CurrentChatState, [switch]$CheckLive, [switch]$RequireSessionId, [string]$FallbackTitle, [switch]$AllowPlainWechatTitle,
        [switch]$StableGroup, [string]$GroupTitle, [string]$RetryTitle) {
    if ($GroupTitle) { $TargetName = '　合成售后 ⑤群 ' }
    $script:SearchName = ''
    if ($FallbackTitle) { $Section = 'contact'; $TargetName = 'Peer@微信' }
    if ($CheckLive -or $Mode -like '*live-*') {
        $SessionPython = 'synthetic'
        $SessionPid = 7
        $SessionScope = 'a' * 64
        $SessionDigest = 'b' * 64
    }
    if ($PSBoundParameters.ContainsKey('Message')) { $Text = $Message }
    [WeComWin32]::Sequence = 10; [WeComWin32]::Owner = 0; [WeComWin32]::Reads = 0; [WeComWin32]::PasteReads = 0; [WeComWin32]::Copies = 0
    [WeComWin32]::Publishing = $false
    if ($Mode -eq 'paste-clipboard-same-generation') { [WeComWin32]::Text = $Text; [WeComWin32]::Owner = 404 }
    [WeComWin32]::Mode = $Mode; [WeComWin32]::GeometryChanged = $false; [WeComWin32]::Keys.Clear()
    [WeComWin32]::Pastes = 0; [WeComWin32]::PastePrepared = $false
    [WeComWin32]::MentionCopies = 0; [WeComWin32]::MentionSelections = 0; [WeComWin32]::ForeignReads = 0; [WeComWin32]::SearchFocused = $false
    [WeComWin32]::MentionClearTransientSamples = 0
    [WeComWin32]::Rich = $null; [WeComWin32]::ComposerRich = $null
    [WeComWin32]::Composer = if ($Mode -in @('existing-draft','draft-delete-dropped','live-mismatch')) { 'private-existing' } else { '' }
    [WeComWin32]::Selected = $false
    if ($Mode -like 'mention-*') {
        [WeComWin32]::Composer = ''
        if ($Mode -like 'mention-old-select-*' -or $Mode -eq 'mention-old-focus-changed') { [WeComWin32]::Composer = 'private-existing' }
        switch ($Mode) {
            'mention-old-short' { [WeComWin32]::Composer = 'x' }
            'mention-old-lines' { [WeComWin32]::Composer = "first`r`nsecond" }
            'mention-old-spaces' { [WeComWin32]::Composer = '   ' }
            'mention-old-native' { [WeComWin32]::Composer = '@obsolete residue'; [WeComWin32]::ComposerRich = [byte[]]@(2) }
        }
        $MentionPython = 'synthetic'
        $MentionMembersBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(
            '[{"user_id":"9007199254740999","name":"Synthetic mention"}]'))
    }
    $script:original = [WeComWin32]::Composer
    [WeComSearchFocusWin32]::Front = 404
    if ($MediaDriver -or ($CurrentChatState -and $Mode -ne 'current-background')) { [WeComSearchFocusWin32]::Front = 101 }
    $script:Actions = [WeComWin32]::Actions; $script:Actions.Clear()
    $script:TitleModes = New-Object Collections.ArrayList
    $script:TitleForegroundModes = New-Object Collections.ArrayList
    $script:TitleRetryModes = New-Object Collections.ArrayList
    $script:Logs = New-Object Collections.ArrayList
    $script:DriverLogPath = if ($ArtifactDir) { Join-Path $ArtifactDir 'driver-log.txt' }
    $result = $null; $failure = ''
    try { $result = & $body } catch { $failure = $_.Exception.Message }
    $output = ($script:Logs -join ';') + ';' + $failure
    Assert-True ($output -notmatch 'Exact|another-private-draft|private-existing|scrub-me-private-text|other-private-chat') ('diagnostics exposed input or clipboard data in ' + $Mode)
    return @{ result = $result; failure = $failure; keys = ([WeComWin32]::Keys -join ',');
        actions = ($script:Actions -join ','); reads = [WeComWin32]::Reads; pasteReads = [WeComWin32]::PasteReads; logs = ($script:Logs -join ';');
        titleModes = ($script:TitleModes -join ','); titleForegroundModes = ($script:TitleForegroundModes -join ',');
        titleRetryModes = ($script:TitleRetryModes -join ',') }
}

function Test-WeComMentionReadback {
    $replaceActions = 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,unicode-text,ctrl-41,ctrl-43,delete,ctrl-56,ctrl-41,ctrl-43'
    foreach ($mode in @('mention-old-short', 'mention-old-lines', 'mention-old-spaces', 'mention-old-native')) {
        $r = Run-Case $mode
        Assert-True ($r.result.sent -and $r.actions -like '*delete,*unicode-text,*' -and
            [WeComWin32]::Composer -ceq '@Synthetic mention Exact body' -and
            [Convert]::ToBase64String([WeComWin32]::ComposerRich) -ceq 'AQ==' -and
            $r.keys -eq '39:256,39:257,13:256,13:257') ('only the new mention and body may replace an old draft: ' + $mode)
    }
    foreach ($mode in @('mention-empty', 'mention-old-clear-settles')) {
        $r = Run-Case $mode
        Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -ceq $replaceActions -and
            $r.keys -eq '39:256,39:257,13:256,13:257' -and $r.reads -eq 2 -and
            [WeComWin32]::Composer -ceq '@Synthetic mention Exact body' -and
            [Convert]::ToBase64String([WeComWin32]::ComposerRich) -ceq 'AQ==') (
            'the confirmed editor must submit only the exact new rich message: ' + $mode + ' ' + $r.failure)
    }
    foreach ($mode in @('mention-old-select-rejected', 'mention-old-select-dropped', 'mention-old-focus-changed',
            'mention-old-delete-rejected', 'mention-old-delete-dropped', 'mention-old-template-read-failed')) {
        $r = Run-Case $mode
        Assert-True ($null -eq $r.result -and $r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and
            -not $r.keys -and [WeComWin32]::Pastes -eq 0 -and
            $r.logs -notmatch 'mention_draft_verified|enter_posted') ('no rich paste or Enter after unsafe template replacement: ' + $mode)
        if ($mode -in @('mention-old-select-rejected', 'mention-old-focus-changed')) {
            Assert-True ($r.actions -notmatch 'unicode-text|delete' -and [WeComWin32]::Composer -ceq 'private-existing') (
                'must not edit text after the selection failed or changed the editor: ' + $mode)
        }
        if ($mode -eq 'mention-old-select-dropped') {
            Assert-True ([WeComWin32]::Composer -like 'private-existing*') 'an ambiguous draft failed exact confirmation and must not be deleted by cleanup'
        }
    }
    Write-Output 'PS_MENTION_REPLACEMENT_OK cases=12'

    $expectedActions = $replaceActions + ',ctrl-41,ctrl-43'
    foreach ($takeover in @('mention-takeover', 'mention-rich-takeover')) {
        $r = Run-Case $takeover
        Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.keys -eq '39:256,39:257,13:256,13:257' -and
            $r.actions -ceq $expectedActions -and [WeComWin32]::MentionCopies -eq 2 -and [WeComWin32]::ForeignReads -eq 0 -and
            $r.logs -match 'composer_clipboard_changed[^;]*copy_attempt=1.*composer_copy_begin[^;]*copy_attempt=2.*composer_copy_recovered.*mention_draft_verified.*enter_posted') (
            'a takeover during the first proof must trigger one fresh copy, no extra draft edits and one Enter: ' + $r.failure)
    }
    $r = Run-Case 'mention-template-takeover'
    Assert-True ($r.result.sent -and [WeComWin32]::Pastes -eq 1 -and $r.reads -eq 3 -and
        $r.actions -ceq $replaceActions.Replace('ctrl-43,delete','ctrl-43,ctrl-41,ctrl-43,delete') -and
        $r.keys -eq '39:256,39:257,13:256,13:257') 'retry the template read without writing a second seed'
    $r = Run-Case 'mention-change-after-proof'
    Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.keys -eq '39:256,39:257,13:256,13:257' -and
        [WeComWin32]::Pastes -eq 1 -and [WeComWin32]::MentionCopies -eq 1 -and [WeComWin32]::ForeignReads -eq 0) (
        'a complete stable proof remains valid if the clipboard changes while its captured archive is verified: ' + $r.failure)
    foreach ($mode in @('mention-twice', 'mention-other-control', 'mention-window-moved', 'mention-focus-after-proof',
            'mention-wrong-draft', 'mention-wrong-body')) {
        $r = Run-Case $mode
        Assert-True ($null -eq $r.result -and $r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and -not $r.keys -and
            [WeComWin32]::Pastes -eq 1 -and [WeComWin32]::ForeignReads -eq 0 -and
            $r.logs -notmatch 'mention_draft_verified|enter_posted') ('must stop safely before Enter: ' + $mode)
        if ($mode -in @('mention-other-control', 'mention-window-moved')) {
            Assert-True ([WeComWin32]::MentionCopies -eq 1) ('must not copy from a changed input: ' + $mode)
        }
        if ($mode -eq 'mention-twice') {
            Assert-True ($r.logs -match 'composer_clipboard_changed[^;]*copy_attempt=1.*composer_clipboard_changed[^;]*copy_attempt=2') (
                'a second lost snapshot must stop without a third verification attempt')
        }
        if ($mode -in @('mention-wrong-draft', 'mention-wrong-body')) {
            Assert-True ($null -ne [WeComWin32]::ComposerRich) 'cleanup must preserve a draft that failed exact rich verification'
        }
        if ($mode -eq 'mention-wrong-draft') {
            Assert-True ($r.logs -match 'phase=mention_member_mismatch ' -and $r.failure -match '成员 ID') 'report member mismatch without the member identity'
        }
        if ($mode -eq 'mention-wrong-body') {
            Assert-True ($r.logs -match 'phase=mention_body_mismatch ' -and $r.failure -match '正文') 'report body mismatch without draft text'
        }
        if ($mode -eq 'mention-focus-after-proof') {
            Assert-True ($r.logs -match 'phase=mention_focus_lost ' -and $r.failure -match '焦点') 'focus loss after a valid proof is not a content mismatch'
        }
    }
    Write-Output 'PS_MENTION_CLIPBOARD_OK cases=10'
}

if ($MentionOnly) {
    Test-WeComMentionReadback
    return
}

$expectedActions = 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard,ctrl-56,ctrl-41,ctrl-43'
$hint = '7.101.0.0.1117.768.96.934.10'
$plainTitle = '合成售后 ⑤群'
foreach ($mode in @('live-unavailable','mention-live-unavailable')) {
    $r = Run-Case $mode -StableGroup -GroupTitle $plainTitle
    Assert-True ($r.result.sent -and $script:SearchName -ceq $plainTitle -and $r.actions -like 'activate,navigate,live,title,input-click,*' -and
        $r.keys -eq '39:256,39:257,13:256,13:257') "unique stable group fallback after edge spaces disappear: $mode $($r.failure)"
}
$r = Run-Case 'live-unavailable' -StableGroup -GroupTitle $plainTitle -CurrentChatState $hint
Assert-True ($r.result.sent -and -not $r.result.navigated -and $r.actions -like 'live,title,input-click,*') 'reuse applies the same group title rules'
$r = Run-Case 'first-read-change' -StableGroup -GroupTitle $plainTitle -RetryTitle " $plainTitle　"
Assert-True ($r.result.sent -and $r.titleModes -eq 'False,False' -and $r.reads -eq 2) 'retry must recheck both normalized title and body'
$r = Run-Case 'first-read-change' -StableGroup -GroupTitle $plainTitle -RetryTitle '合成售后⑤群'
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and -not $r.keys) 'retry cannot lose an internal space'
$r = Run-Case 'live-unavailable' -GroupTitle $plainTitle
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -notmatch 'input-click') 'legacy names stay exact'
$r = Run-Case 'live-unavailable' -StableGroup -GroupTitle $plainTitle -RequireSessionId
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_AMBIGUOUS|*' -and $r.actions -notmatch 'title|input-click') 'a normalized namesake still requires ID'
$r = Run-Case 'live-mismatch' -StableGroup -GroupTitle $plainTitle
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -notmatch 'title|input-click') 'a fresh conflict overrides the normalized title'
foreach ($mode in @('live-match','mention-live-match')) {
    $r = Run-Case $mode
    Assert-True ($r.result.sent -and $r.actions -like 'activate,navigate,live,input-click,*' -and
        $r.actions -notmatch 'title' -and $r.keys -eq '39:256,39:257,13:256,13:257') (
        'fresh live session proof replaces only title copy, including native mentions')
}
$r = Run-Case 'mention-live-match' -RequireSessionId
Assert-True ($r.result.sent -and $r.actions -notmatch 'title') 'a matching live group ID is enough despite ambiguous titles'
$r = Run-Case 'live-unavailable' -RequireSessionId
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_AMBIGUOUS|*' -and $r.actions -notmatch 'title|input-click' -and
    -not $r.keys) 'an ambiguous title cannot replace an unavailable live group ID'
$r = Run-Case 'live-helpers' -RequireSessionId
Assert-True ($r.result.sent -and $r.actions -eq $expectedActions.Replace('title','live') -and
    $r.keys -eq '39:256,39:257,13:256,13:257') 'helper windows must not force ambiguous title fallback or skip readback'
foreach ($state in @('', $hint)) {
    $r = Run-Case 'live-mismatch' -CurrentChatState $state
    Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -notmatch 'title|input-click' -and
        -not $r.keys -and [WeComWin32]::Composer -ceq 'private-existing') 'a different session ID must protect the other draft even with a matching title or hint'
}
$r = Run-Case 'live-standalone'
Assert-True ($r.result.sent -and $r.actions -eq $expectedActions) 'another visible chat window makes the last opened session unreliable'
foreach ($mode in @('live-minimized','live-second-main','live-replaced-main')) {
    $r = Run-Case $mode -RequireSessionId
    Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_AMBIGUOUS|*' -and $r.logs -match 'session_check result=multiple_windows' -and
        $r.actions -eq 'activate,navigate' -and -not $r.keys) "only the original main window can own the session ID: $mode"
}
$r = Run-Case 'live-unavailable'
Assert-True ($r.result.sent -and $r.actions -eq $expectedActions.Replace('title','live,title')) 'an unreadable ID must still require a fresh copied title'
$r = Run-Case 'live-new-chat'
Assert-True ($r.result.sent -and $r.actions -eq $expectedActions.Replace('title','live,title')) 'a second window during the probe requires title proof'
$r = Run-Case 'first-read-change' -CheckLive
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -like '*ctrl-43,live' -and
    $r.actions -notmatch 'title' -and -not $r.keys) 're-check ID after an interrupted read and never send on a changed target'
$r = Run-Case 'live-lost-focus'
Assert-True (-not $r.result.sent -and $r.actions -notmatch 'input-click' -and -not $r.keys) 'a moved foreground invalidates the matching live ID'
function Test-MediaDraft([string]$MediaDriver) {
    # Execute the real driver up to the clipboard write, never touching a system clipboard.
    $source = [IO.File]::ReadAllText((Join-Path $DriverDir $MediaDriver))
    $start = $source.IndexOf('$sw = [Diagnostics.Stopwatch]')
    $body = [scriptblock]::Create($source.Substring($start, $source.IndexOf('$clipOk =') - $start) + "return 'ready'")
    function Send-WeComClick { throw 'unverified click' }
    function Clear-WeComFocusedInput { throw 'draft deletion' }
    $r = Run-Case 'existing-draft' -CheckLive
    Assert-True ($r.result -eq 'ready' -and $r.actions -like 'navigate,live,input-click,*delete,ctrl-24,ctrl-23,ctrl-41' -and
        [WeComWin32]::Composer -ceq '' -and -not $r.keys) ("remove the confirmed draft before media paste: $MediaDriver " + $r.failure)
    $r = Run-Case 'draft-delete-dropped'
    Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and [WeComWin32]::Composer -ceq 'private-existing' -and
        -not $r.keys) "a stale draft must prevent media paste: $MediaDriver"
    $r = Run-Case 'live-mismatch'
    Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -notmatch 'input-click|delete' -and
        [WeComWin32]::Composer -ceq 'private-existing') "a different session must keep its draft: $MediaDriver"
    $r = Run-Case 'exact'
    Assert-True ($r.result -eq 'ready' -and $r.actions -eq 'navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41') 'only a proven empty editor allows a media paste'
}
Test-MediaDraft 'send-image.ps1'
Test-MediaDraft 'send-file.ps1'
foreach ($mode in @('first-read-change','live-before-click')) {
    $r = Run-Case $mode -CheckLive -FallbackTitle 'Peer @微信'
    Assert-True ($r.result.sent -and $r.actions -like '*live,*live,title,input-click,*' -and $r.keys -eq '39:256,39:257,13:256,13:257') (
        "an ID timeout on retry must use the normal external-contact title rules: $mode " + $r.failure)
}
$r = Run-Case 'first-read-change' -CheckLive -FallbackTitle 'Peer' -AllowPlainWechatTitle
Assert-True ($r.result.sent -and $r.reads -eq 2) 'explicit permission for a plain contact title survives a probe timeout'
$r = Run-Case 'first-read-change' -CheckLive -FallbackTitle 'Peer'
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and -not $r.keys) 'do not relax a required WeChat suffix'
$r = Run-Case 'first-read-change' -FallbackTitle 'Peer @微信'
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and -not $r.keys) 'two actual copies must still agree exactly'
$alreadyFront = $expectedActions.Substring('activate,'.Length)
foreach ($bodyText in @($Text,$singleLineText)) {
    $r = Run-Case 'existing-draft' -Message $bodyText
    Assert-True ($r.result.sent -and [WeComWin32]::Composer -ceq $bodyText -and
        $r.keys -eq '39:256,39:257,13:256,13:257') 'only the requested text may be submitted after clearing the draft'
}
$r = Run-Case 'draft-delete-dropped'
Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and [WeComWin32]::Composer -ceq 'private-existing' -and
    $r.actions -notmatch 'ctrl-56|unicode-text' -and -not $r.keys) 'a dropped Delete must stop before writing or sending text'
$r = Run-Case 'current' -CurrentChatState '0'
Assert-True ($r.result.sent -and $r.result.navigated -and $r.result.current_chat_state -eq '7.101.0.0.1117.768.96.934.12') (
    'the first send must search and capture post-submit state only')
$r = Run-Case 'current' -CurrentChatState $hint
Assert-True ($r.result.sent -and -not $r.result.navigated -and $r.actions -eq $expectedActions.Substring('activate,navigate,'.Length) -and
    $r.keys -eq '39:256,39:257,13:256,13:257' -and $r.logs -match 'current_chat path=reused elapsed_ms=\d+') (
    "the exact same group still needs title proof, full readback and one Enter: $($r.failure)")
$r = Run-Case 'current-mismatch' -CurrentChatState $hint
Assert-True ($r.result.sent -and $r.result.navigated -and $r.actions -eq ('title,' + $alreadyFront) -and
    $r.logs -match 'current_chat path=mismatch') 'different case requires search and title proof before touching a draft'
foreach ($state in @($hint.Replace('7.101','7.102'), $hint.Replace('934','935'), $hint.Replace('934.10','934.11'), $hint.Replace('1117','1170'))) {
    $r = Run-Case 'current' -CurrentChatState $state
    Assert-True ($r.result.sent -and $r.result.navigated -and $r.actions -eq $alreadyFront) 'window, geometry, input or clipboard changes require normal navigation'
}
foreach ($mode in @('current-background','current-panel','state-failed')) {
    $r = Run-Case $mode -CurrentChatState $hint
    $expected = if ($mode -eq 'current-background') { $expectedActions } else { $alreadyFront }
    Assert-True ($r.result.sent -and $r.result.navigated -and $r.actions -eq $expected) 'no foreground continuity, active search or missing hints use navigation'
}
$r = Run-Case 'current-conflict' -CurrentChatState $hint
Assert-True ($r.result.sent -and $r.result.navigated -and $r.actions -eq ('title,' + $alreadyFront)) 'a lost clipboard sample requires full navigation'
foreach ($mode in @('current-lost')) {
    $r = Run-Case $mode -CurrentChatState $hint
    Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.actions -eq 'title' -and -not $r.keys) 'after losing control during title proof, neither navigate nor send'
}
$r = Run-Case 'search-caret' -CurrentChatState $hint
Assert-True ($r.actions -like 'navigate,title,*' -and -not $r.result.sent) 'a caret in the search box is not a composer'
$normal = Run-Case 'exact'
Assert-True ($normal.result.sent -and $normal.failure -eq '' -and $normal.reads -eq 1 -and
    $normal.actions -eq $expectedActions -and $normal.keys -eq '39:256,39:257,13:256,13:257' -and
    $normal.titleForegroundModes -eq 'False' -and $normal.titleRetryModes -eq 'True' -and
    $normal.logs -match 'composer_text_confirmed.*enter_posted' -and
    $normal.logs -match 'composer_copy_begin[^;]*seq_before=11 seq=11 first_change_observed_ms=none[^;]*focus_hwnd=101 caret_hwnd=101' -and
    $normal.logs -match 'composer_copy_end[^;]*seq_before=11 seq=12 first_change_observed_ms=\d+ owner_hwnd=202 owner_pid=7') 'fresh exact Unicode composer permits one Enter and records copy metadata without contents'

$r = Run-Case 'first-copy-empty'
Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.reads -eq 2 -and
    $r.actions -ceq $expectedActions -and $r.keys -eq '39:256,39:257,13:256,13:257' -and
    $r.logs -match 'composer_text_confirmed.*enter_posted') (
    'a trusted composer copy can become readable in the same generation after an empty first read, without another copy or paste')

foreach ($case in @(
    @('paste-clipboard-delayed', 2),
    @('paste-clipboard-transient-read-error', 2),
    @('paste-clipboard-same-generation', 1)
)) {
    $r = Run-Case $case[0]
    Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -ceq $expectedActions -and
        $r.pasteReads -eq $case[1] -and $r.reads -eq 1 -and $r.logs -match 'paste_clipboard_ready.*paste_begin') (
        'only stable exact Unicode permits one paste, with no rewrite or artificial generation change: ' + $case[0])
}
$r = Run-Case 'paste-clipboard-once'
Assert-True ($r.result.sent -and $r.pasteReads -eq 2 -and [WeComWin32]::Pastes -eq 1 -and
    $r.keys -eq '39:256,39:257,13:256,13:257' -and $r.logs -match 'paste_clipboard_retry.*paste_clipboard_recovered') (
    'prepare the clipboard again after a transient owner change but only paste and submit once')
Assert-True ($normal.pasteReads -eq 1) 'immediately available Unicode should need only one sample'
foreach ($case in @(
    @('paste-clipboard-empty', 'paste_clipboard_unready', 2),
    @('paste-clipboard-mismatch', 'paste_clipboard_mismatch', 1),
    @('paste-clipboard-owner-changed', 'paste_clipboard_changed', 1),
    @('paste-clipboard-generation-changed', 'paste_clipboard_changed', 1)
)) {
    $r = Run-Case $case[0]
    Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.logs -match ('phase=' + $case[1] + '\b') -and
        $r.actions -ceq 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard,ctrl-24,ctrl-23,ctrl-41,set-clipboard' -and
        $r.pasteReads -ge $case[2] -and $r.reads -eq 0 -and -not $r.keys -and $null -eq $r.result) (
        'clipboard readiness failure must not paste or enter: ' + $case[0])
}

$offset = Run-Case 'offset-title'
Assert-True ($offset.result.sent -and $offset.actions -eq $expectedActions -and $offset.keys -eq '39:256,39:257,13:256,13:257') 'a legitimate caret right of the divider must not depend on the title point'
$leftPane = Run-Case 'left-pane-caret'
Assert-True ($leftPane.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $leftPane.actions -eq 'activate,navigate,title,input-click' -and -not $leftPane.keys -and $leftPane.reads -eq 0) 'a same-window caret in the left pane must be rejected before draft clearing, paste, or Enter'

$recoveryActions = 'activate,navigate,title,activate,title'
$r = Run-Case 'click-recovery-same-title' -SelfConversation
Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.titleModes -eq 'True,True' -and
    $r.titleForegroundModes -eq 'False,True' -and $r.titleRetryModes -eq 'True,True' -and
    $r.actions -ceq $expectedActions.Replace('navigate,title','navigate,title,activate,title') -and
    $r.logs -match 'composer_click_foreground_lost.*composer_click_title_reconfirmed.*enter_posted') (
    'recover the original window once, and reconfirm the full title before clicking the composer')
foreach ($case in @(
    @('click-recovery-denied', 'UI_CHANGED', 'activate,navigate,title,activate', 'composer_click_foreground_rejected'),
    @('click-recovery-window-moved', 'UI_CHANGED', 'activate,navigate,title', 'composer_click_foreground_rejected'),
    @('click-recovery-other-title', 'TARGET_NOT_FOUND', $recoveryActions, 'composer_click_title_mismatch'),
    @('click-recovery-copy-unconfirmed', 'UI_CHANGED', $recoveryActions, 'composer_click_title_unconfirmed'),
    @('click-recovery-lost-again', 'UI_CHANGED', $recoveryActions, 'composer_click_rejected'),
    @('click-recovery-covered', 'UI_CHANGED', $recoveryActions, 'composer_click_rejected')
)) {
    $r = Run-Case $case[0]
    Assert-True ($r.failure -like ('WECOMDRIVE|' + $case[1] + '|*') -and $r.actions -ceq $case[2] -and
        $r.logs -match ('phase=' + $case[3]) -and -not $r.keys -and $r.reads -eq 0) (
        'recovery safety gate must leave the composer untouched: ' + $case[0])
}

$shortActions = 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,unicode-text,ctrl-41,ctrl-43'
$r = Run-Case 'publishing-text' -Message $singleLineText
Assert-True ($r.result.sent -and $r.actions -ceq $shortActions -and $r.reads -eq 1 -and
    $r.logs -match 'composer_text_confirmed[^;]*seq=20 ' -and $r.keys -eq '39:256,39:257,13:256,13:257') (
    'one copy publishing several formats should yield one stable full-text read and one Enter')
foreach ($mode in @('publishing-takeover','publishing-focus-lost','publishing-continuously')) {
    $r = Run-Case $mode -Message $singleLineText
    Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.reads -eq 0 -and -not $r.keys) (
        'only a stable clipboard from the original focused composer can supply evidence: ' + $mode)
}
$r = Run-Case 'same-owner-during-read' -Message $singleLineText
Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.reads -eq 2 -and -not $r.keys) (
    'after a read starts, even the same owner cannot replace its generation')
$r = Run-Case 'exact' -Message $singleLineText
Assert-True ($r.result.sent -and $r.actions -ceq $shortActions -and $r.pasteReads -eq 0 -and $r.reads -eq 1 -and
    [WeComWin32]::Composer -ceq $singleLineText -and $r.keys -eq '39:256,39:257,13:256,13:257') (
    'short printable Unicode needs an exact copy but no clipboard paste')
$r = Run-Case 'retry-copy' -Message $singleLineText
Assert-True ($r.result.sent -and $r.actions -ceq ($shortActions + ',title,input-click,ctrl-24,ctrl-23,ctrl-41,ctrl-43') -and
    $r.pasteReads -eq 0 -and $r.reads -eq 1 -and [WeComWin32]::Composer -ceq $singleLineText -and
    $r.keys -eq '39:256,39:257,13:256,13:257') 'after missing the proof, read the original text without replacing it'
$r = Run-Case 'retry-wrong-title' -Message $singleLineText
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -ceq ($shortActions + ',title') -and
    -not $r.keys) 'a title change must prevent fallback paste and Enter'
$r = Run-Case 'wrong-composer' -Message $singleLineText
Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.actions -ceq $shortActions -and
    $r.logs -match 'composer_text_mismatch' -and -not $r.keys) 'wrong text cannot trigger a replacement or Enter'
$r = Run-Case 'retry-unicode-rejected' -Message $singleLineText
Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.actions -like '*,ctrl-41,unicode-text' -and
    -not $r.keys -and $r.pasteReads -eq 0) 'a partial Unicode delivery is not eligible for fallback'

# Long single-line messages retain the existing paste then Unicode recovery path.
$singleLineText += ('x' * 128)

$retryCopyActions = $expectedActions + ',title,input-click,ctrl-24,ctrl-23,ctrl-41,ctrl-43'
$unicodeRetryStart = $expectedActions + ',title,input-click,ctrl-24,ctrl-23,ctrl-41'
$unicodeRetryActions = $unicodeRetryStart + ',unicode-text,ctrl-41,ctrl-43'
$r = Run-Case 'retry-both-pastes-missed' -Message $singleLineText
Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -ceq $unicodeRetryActions -and
    $r.pasteReads -eq 1 -and $r.reads -eq 1 -and [WeComWin32]::Composer -ceq $singleLineText -and
    $r.keys -eq '39:256,39:257,13:256,13:257' -and
    $r.logs -match 'composer_retry_unicode_posted.*composer_text_confirmed[^;]*copy_attempt=2.*enter_posted') (
    "single-line recovery must confirm full Unicode when even the second accepted Ctrl+V never reaches the editor (failure=$($r.failure), actions=$($r.actions), keys=$($r.keys))")
$r = Run-Case 'retry-copy' -Message $singleLineText
Assert-True ($r.result.sent -and $r.actions -ceq $retryCopyActions -and $r.pasteReads -eq 1 -and
    $r.reads -eq 1 -and [WeComWin32]::Composer -ceq $singleLineText) (
    'when the first copy is missed but the first paste landed, only re-read the existing text')

foreach ($case in @(
    @('retry-unicode-rejected', 'composer_retry_unicode_not_posted', ',unicode-text', 0),
    @('retry-unicode-focus-lost', 'composer_select_not_posted', '', 0),
    @('retry-unicode-mismatch', 'composer_text_mismatch', ',unicode-text,ctrl-41,ctrl-43', 1)
)) {
    $r = Run-Case $case[0] -Message $singleLineText
    Assert-True ($null -eq $r.result -and $r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and
        $r.logs -match ('phase=' + $case[1] + '\b') -and $r.actions -ceq ($unicodeRetryStart + $case[2]) -and
        $r.pasteReads -eq 1 -and $r.reads -eq $case[3] -and -not $r.keys) (
        'failed Unicode recovery must stop without a second clipboard paste or Enter: ' + $case[0])
}

$retryActions = $expectedActions + ',title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard,ctrl-56,ctrl-41,ctrl-43'
$r = Run-Case 'retry-paste-missed' -Message ($singleLineText + [char]0x2028 + 'More' + [char]0x2029 + 'Text')
Assert-True ($r.result.sent -and $r.actions -ceq $retryActions -and $r.pasteReads -eq 2 -and $r.reads -eq 1) (
    'Unicode line separators must remain on the verified clipboard path even without a CR/LF')
$r = Run-Case 'retry-paste-missed'
Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -ceq $retryActions -and
    $r.titleForegroundModes -eq 'False,True' -and $r.keys -eq '39:256,39:257,13:256,13:257' -and [WeComWin32]::Composer -ceq $Text) (
    "an acknowledged first paste that never reached the composer must be replaced once and fully verified (failure=$($r.failure), actions=$($r.actions))")
$r = Run-Case 'retry-copy'
Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.reads -eq 1 -and $r.actions -eq $retryCopyActions -and
    $r.titleModes -eq 'False,False' -and $r.titleForegroundModes -eq 'False,True' -and $r.titleRetryModes -eq 'True,True' -and
    [WeComWin32]::Composer -ceq $Text -and
    $r.keys -eq '39:256,39:257,13:256,13:257' -and
    $r.logs -match 'paste_posted[^;]*click_window_xy=762,634[^;]*focus_hwnd=101' -and
    $r.logs -match 'composer_select_posted[^;]*copy_attempt=1.*composer_copy_unconfirmed[^;]*copy_attempt=1.*composer_text_confirmed[^;]*copy_attempt=2') (
    'a missed copy must revalidate the title and re-read without replacing the text')
$r = Run-Case 'retry-copy' -SelfConversation
Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -eq $retryCopyActions -and
    $r.titleModes -eq 'True,True') 'both title checks of the same self conversation must use the self copy path'
$r = Run-Case 'retry-wrong-title'
Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*' -and $r.actions -eq ($expectedActions + ',title') -and
    -not $r.keys -and $r.reads -eq 0) 'a title change in the same main window must block the retry and omit private titles'
$r = Run-Case 'lost-during-copy'
Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.actions -eq $expectedActions -and -not $r.keys -and
    $r.reads -eq 0) 'loss of foreground during the first copy must stop before another click or title copy'

$artifacts = Join-Path ([IO.Path]::GetTempPath()) ('wecom-composer-copy-test-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($artifacts)
try {
    $r = Run-Case 'retry-copy' -ArtifactDir $artifacts
    Assert-True ($r.result.sent -and @(Get-ChildItem -LiteralPath $artifacts -Filter '*.png').Count -eq 0) (
        'normal invocations must not persist any screenshot of the composer')
    $r = Run-Case 'retry-copy' -ArtifactDir $artifacts -CaptureComposerFailure
    $images = @(Get-ChildItem -LiteralPath $artifacts -Filter 'composer-copy-failure-target-try-1-*.png')
    Assert-True ($r.result.sent -and $r.result.screenshot_paths.Count -eq 0 -and $images.Count -eq 1 -and
        $r.logs -match 'composer_copy_unconfirmed.*screenshot_saved[^;]*crop_window_xywh=650,582,225,105[^;]*click_window_xy=762,634 click_image_xy=130,88') (
        'only the explicit isolated case saves a marked crop before title recheck; never attach it to the tool result')
    $image = [Drawing.Bitmap]::new($images[0].FullName)
    try {
        Assert-True ($image.Width -eq 243 -and $image.Height -eq 141 -and
            $image.GetPixel(130, 88).ToArgb() -eq [Drawing.Color]::LightBlue.ToArgb() -and
            $image.GetPixel(112, 72).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb()) (
            'composer image must mark the click and retain the underlying synthetic selection')
    } finally { $image.Dispose() }
} finally {
    foreach ($file in Get-ChildItem -LiteralPath $artifacts -Filter '*.png') { Remove-Item -LiteralPath $file.FullName }
    [IO.Directory]::Delete($artifacts)
}

foreach ($mode in @('first-copy-empty-new-generation','first-copy-empty-new-owner','first-read-change')) {
    $r = Run-Case $mode
    Assert-True ($r.result.sent -and $r.reads -eq 2 -and $r.actions -ceq ($expectedActions + ',title,input-click,ctrl-41,ctrl-43') -and
        $r.keys -eq '39:256,39:257,13:256,13:257') ('retry readback without a second paste or submission: ' + $mode)
}
$failures = @(
    @('stale-clipboard', 'composer_copy_unconfirmed', 0),
    @('retry-select-rejected', 'composer_select_not_posted', 0),
    @('retry-clipboard-changed', 'paste_clipboard_changed', 0),
    @('foreign-clipboard', 'composer_clipboard_changed', 0),
    @('during-read-change', 'composer_clipboard_changed', 2),
    @('owner-only-change', 'composer_clipboard_changed', 2),
    @('read-failed', 'composer_clipboard_read_failed', 1),
    @('wrong-composer', 'composer_text_mismatch', 1),
    @('empty-copy', 'composer_copy_empty', 2),
    @('first-copy-empty-then-different', 'composer_text_mismatch', 2),
    @('first-copy-empty-lost-focus', 'composer_copy_focus_lost', 1),
    @('trimmed-composer', 'composer_text_mismatch', 1),
    @('different-case', 'composer_text_mismatch', 1),
    @('trailing-copy-difference', 'composer_text_mismatch', 1),
    @('window-moved', 'enter_window_changed_before_right', 1),
    @('lost-after-copy', 'enter_window_changed_before_right', 1),
    @('lost-after-right', 'enter_window_changed_after_right', 1),
    @('copy-not-posted', 'composer_copy_not_posted', 0),
    @('paste-not-posted', 'paste_not_posted', 0)
)
foreach ($case in $failures) {
    $r = Run-Case $case[0]
    $actions = if ($case[0] -eq 'paste-not-posted') { 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard,ctrl-56' }
        elseif ($case[0] -eq 'stale-clipboard') { $retryCopyActions }
        elseif ($case[0] -eq 'retry-select-rejected') { $expectedActions + ',title,input-click,ctrl-24,ctrl-23,ctrl-41' }
        elseif ($case[0] -eq 'retry-clipboard-changed') { $expectedActions + ',title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard,ctrl-24,ctrl-23,ctrl-41,set-clipboard' }
        elseif ($case[0] -in @('during-read-change','owner-only-change','foreign-clipboard','read-failed','empty-copy','copy-not-posted')) { $expectedActions + ',title,input-click,ctrl-41,ctrl-43' }
        else { $expectedActions }
    $readsMatch = if ($case[0] -in @('empty-copy','read-failed')) { $r.reads -ge $case[2] } else { $r.reads -eq $case[2] }
    $onlyExpectedKeys = if ($case[0] -eq 'lost-after-right') { $r.keys -eq '39:256,39:257' } else { -not $r.keys }
    Assert-True ($r.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $r.logs -match ('phase=' + $case[1]) -and
        $null -eq $r.result -and $onlyExpectedKeys -and $readsMatch -and $r.actions -eq $actions) ('pre-Enter failures never send; never duplicate a paste when recovering a missed read: ' + $case[0])
    if ($case[0] -eq 'stale-clipboard') {
        Assert-True ($r.logs -match 'composer_copy_unconfirmed[^;]*seq_before=11 seq=11 first_change_observed_ms=none') 'timeout must record the unchanged clipboard sequence'
    }
}
$foregroundFailures = @(
    @('foreground-rejected', 'activate', '*置前*'),
    @('pointer-foreign', 'activate,navigate,title', '*无法点击*'),
    @('foreign-caret', 'activate,navigate,title,input-click', '*焦点*'),
    @('search-caret', 'activate,navigate,title,input-click', '*焦点*'),
    @('lost-before-paste', 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard', '*焦点*'),
    @('lost-before-copy', 'activate,navigate,title,input-click,ctrl-24,ctrl-23,ctrl-41,set-clipboard,ctrl-56', '*焦点*')
)
foreach ($case in $foregroundFailures) {
    $r = Run-Case $case[0]
    Assert-True ($r.failure -like ('WECOMDRIVE|UI_CHANGED|' + $case[2]) -and $null -eq $r.result -and
        $r.actions -eq $case[1] -and -not $r.keys -and $r.reads -eq 0) ('failed foreground proof must stop before further input: ' + $case[0])
}
$selected = Run-Case 'selected-after-right'
Assert-True ($selected.result.sent -and $selected.actions -eq $expectedActions -and
    $selected.keys -eq '39:256,39:257,13:256,13:257' -and $selected.reads -eq 1) 'verified same editor with Qt hidden caret keeps targeted Enter after exact clipboard proof'
$down = Run-Case 'enter-down-rejected'
Assert-True ($down.failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $null -eq $down.result -and
    $down.keys -eq '39:256,39:257,13:256' -and $down.logs -match 'enter_down_not_posted') 'a rejected Enter keydown never emits keyup or claims an attempt'
$up = Run-Case 'enter-up-rejected'
Assert-True ($up.result.sent -and $up.failure -eq '' -and $up.keys -eq '39:256,39:257,13:256,13:257' -and
    $up.logs -match 'enter_up_not_posted') 'an accepted Enter keydown still reaches DB reconciliation when keyup fails'
foreach ($mode in @('diagnostic-focus-failed', 'diagnostic-log-failed')) {
    $r = Run-Case $mode
    Assert-True ($r.result.sent -and $r.failure -eq '' -and $r.actions -eq $expectedActions -and
        $r.reads -eq 1 -and $r.keys -eq '39:256,39:257,13:256,13:257') 'failed diagnostic reads/writes must not affect composer proof or send'
    if ($mode -eq 'diagnostic-focus-failed') {
        Assert-True ($r.logs -match 'composer_copy_end[^;]*seq=12[^;]*focus_sample=unavailable') 'clipboard observations survive a focus sampling failure'
    }
}
Write-Output 'PS_SEND_COMPOSER_OK cases=125'
Test-WeComMentionReadback
