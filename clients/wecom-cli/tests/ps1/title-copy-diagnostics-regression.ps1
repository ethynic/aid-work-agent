param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class WeComWin32 {
 public static uint Sequence = 10; public static long Owner = 404; public static string Text = "old-rich-data";
 public static uint Dpi = 96;
 public static long Foreground = 101;
 public static bool FailOwnerSample;
 public static bool AdvanceSequenceOnNextSample;
 public static uint GetClipboardSequenceNumber() {
  if (AdvanceSequenceOnNextSample) {
   AdvanceSequenceOnNextSample = false;
   Sequence++;
   if (TitleClipboard.Mode == "foreign-before-read") Owner = 404;
   if (TitleClipboard.Mode == "focus-before-read") Foreground = 404;
  }
  return Sequence;
 }
 public static IntPtr GetClipboardOwner() {
  if (FailOwnerSample) { FailOwnerSample = false; throw new InvalidOperationException("private-diagnostic-error"); }
  return (IntPtr)Owner;
 }
 public static uint GetWindowThreadProcessId(System.IntPtr hwnd, out uint pid) {
  pid = hwnd.ToInt64() == 202 ? 7u : 49232u; return 1;
 }
 public static bool IsWindow(System.IntPtr hwnd) { return true; }
 public static uint GetDpiForWindow(IntPtr hwnd) { return Dpi; }
 public static IntPtr GetForegroundWindow() { return (IntPtr)Foreground; }
}
public static class WeComSearchFocusWin32 {
 [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
 [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X,Y; }
 [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
  public uint cbSize, flags;
  public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
  public RECT rcCaret;
 }
 public static bool FailFocus;
 public static bool GetGUIThreadInfo(uint thread, ref GUITHREADINFO info) {
  if (thread == 0) {
   info.hwndActive = (IntPtr)101;
   info.hwndFocus = TitleClipboard.Mode == "retained-focus-before" ? (IntPtr)404 : (IntPtr)WeComForegroundInput.Focus;
   return true;
  }
  if (thread != 1 || info.cbSize != Marshal.SizeOf(typeof(GUITHREADINFO))) throw new ArgumentException();
  info.hwndActive=(IntPtr)101; info.hwndFocus=(IntPtr)303; info.hwndCaret=(IntPtr)303;
  info.rcCaret.Left=15; info.rcCaret.Top=3; info.rcCaret.Right=16; info.rcCaret.Bottom=24;
  return true;
 }
 public static IntPtr GetForegroundWindow() {
  if (FailFocus) throw new InvalidOperationException("private-diagnostic-error");
  return (IntPtr)404;
 }
 public static IntPtr GetAncestor(IntPtr hwnd, uint flags) {
  if (hwnd.ToInt64() != 303 || flags != 2) throw new ArgumentException();
  return (IntPtr)101;
 }
 public static bool GetCursorPos(out POINT point) { point=new POINT { X=22, Y=35 }; return true; }
}
public static class WeComForegroundInput {
 public static int Focus, Closed, Searches;
 public static bool KeyPress(IntPtr target, ushort vk, bool ctrl, IntPtr expected) {
  if (target.ToInt64() != 101 || WeComWin32.Foreground != 101 || Focus != expected.ToInt64()) return false;
  if (Focus == 303 && vk == 0x1B && !ctrl) { Closed++; Focus = 101; return true; }
  if (Focus == 101 && vk == 0x46 && ctrl) { Searches++; return true; }
  throw new InvalidOperationException("unexpected key or target");
 }
}
public static class TitleClipboard {
 public static int Reads = 0;
 public static int PerCopyReads;
 public static string Mode;
 public static int Elapsed;
 public static DateTime UtcNow {
  get { return Mode != null && (Mode.StartsWith("retained-") || Mode == "phased-expired") ? DateTime.MinValue.AddMilliseconds(Elapsed) : DateTime.UtcNow; }
 }
 public static string GetText(object format) {
  if (format == null || format.ToString() != "UnicodeText") throw new ArgumentException();
  Reads++;
  if (Mode.StartsWith("phased-")) {
   PerCopyReads++;
   if (Mode == "phased-before") return WeComWin32.Text;
   if (PerCopyReads == 1 || Mode == "phased-continuous") {
    WeComWin32.Sequence += 2;
    if (Mode == "phased-foreign") WeComWin32.Owner = 404;
    if (Mode == "phased-focus") WeComWin32.Foreground = 404;
    return "invalidated-title";
   }
   if (Mode == "phased-busy" && PerCopyReads == 2) throw new InvalidOperationException();
   if (Mode == "phased-empty" && PerCopyReads == 2) return "";
   if (Mode == "phased-focus-late") WeComWin32.Foreground = 404;
   if (Mode == "phased-dpi-late") WeComWin32.Dpi = 192;
   if (Mode == "phased-expired") Elapsed += 1501;
   return Mode == "phased-wrong" ? "peer" : WeComWin32.Text;
  }
  if (Reads == 1 &&
      (Mode == "generation-after-read" || Mode == "foreign-after-read" || Mode == "focus-after-read")) {
   WeComWin32.Sequence += 2;
   if (Mode == "foreign-after-read") WeComWin32.Owner = 404;
   if (Mode == "focus-after-read") WeComWin32.Foreground = 404;
   return "invalidated-title";
  }
  if (!String.IsNullOrEmpty(Mode) && !Mode.StartsWith("retained-") && !Mode.EndsWith("-before-read", StringComparison.Ordinal) &&
      (Reads == 1 || Mode == "empty")) return "";
  return WeComWin32.Text;
 }
}
'@
$tokens = $null; $errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $DriverDir '_send-points.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
$fn = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and
    $n.Name -eq 'Get-WeComCopiedTitle' }, $true)
$definition = $fn.Extent.Text.Replace('function Get-WeComCopiedTitle', 'function global:Get-WeComCopiedTitle').Replace('[Windows.Forms.Clipboard]', '[TitleClipboard]')
. ([scriptblock]::Create($definition.Replace('[DateTime]::UtcNow', '[TitleClipboard]::UtcNow')))
$script:WindowX = 0; $script:WindowY = 0; $script:MoveDuringCapture = $false
function Get-WeComWindowInfo { param($Hwnd) return @{ Hwnd = 101; X = $script:WindowX; Y = $script:WindowY; W = 1000; H = 800; Pid = 7 } }
function Initialize-WeComSearchFocusWin32 {}
function Initialize-WeComForegroundInput { $script:InputInitialized = $true }
function Enter-WeComTextComposer { param($Main, $Point)
    Assert-True ($script:InputInitialized -and $Main.Hwnd -eq 101 -and $Point.input_x -eq 620 -and
        $Point.input_y -eq $script:InputY -and $script:Chords -eq 1 -and $script:IsSelfConversation -and
        -not $script:IsCalibration -and -not $script:RequireForeground) 'foreground recovery requires the original self composer'
    [void]$script:ClickOrder.Add('composer-input')
    if ([TitleClipboard]::Mode -eq 'retained-clipboard-on-click') { [WeComWin32]::Sequence++ }
    return [TitleClipboard]::Mode -ne 'retained-rejected'
}
function Test-WeComTextComposerFocus { param($Main, $Point, $Editor, [switch]$AllowSelection)
    if ($CurrentChatState) { return $script:ClickOrder[-1] -eq 'input' }
    Assert-True ($script:ClickOrder[-1] -eq 'composer-input' -and -not $AllowSelection) 'the original composer must have a caret'
    [void]$script:ClickOrder.Add('caret')
    return [TitleClipboard]::Mode -ne 'retained-caret-lost'
}
function Get-WeComWindowCrop { param($Hwnd, $Main, $Region)
    if ($script:CaptureFails) { throw 'private-capture-error' }
    Assert-True ($Hwnd -eq 101 -and $Region.X -eq 400 -and $Region.Y -eq 0 -and
        $Region.Width -eq 600 -and $Region.Height -eq (64 * [WeComWin32]::Dpi / 96)) (
        'capture must select only the DPI-adjusted title strip of the original main window')
    if ($CachePath) { Assert-True (Test-Path -LiteralPath $CachePath) 'capture must precede invalidating the clicked point' }
    $bitmap = [Drawing.Bitmap]::new($Region.Width, $Region.Height)
    $graphics = [Drawing.Graphics]::FromImage($bitmap)
    try { $graphics.Clear([Drawing.Color]::LightBlue) } finally { $graphics.Dispose() }
    if ($script:MoveDuringCapture) { $script:WindowX++ }
    return $bitmap
}
function Get-WeComPointCachePath { return $CachePath }
function Get-WeComPlainClipboard { throw 'old clipboard must not be read' }
function Send-WeComClick { param($Hwnd, $ScreenX, $ScreenY)
    if ($Hwnd -ne 101) { throw 'focus reset and title selection must use the original window' }
    if ($ScreenX -eq 620 -and $ScreenY -eq $script:InputY) {
        [void]$script:ClickOrder.Add('input')
    } elseif ($ScreenX -eq 440 -and $ScreenY -eq 38) {
        if ($script:ResetObservations -lt 3 -or $script:KeepEdit) { throw 'title must not be clicked while the old editor is visible' }
        [void]$script:ClickOrder.Add('group-title')
        $script:TitleClicks++
        if ($script:LoseForegroundOnTitleClick) { [WeComWin32]::Foreground = 404 }
    } else { throw 'unexpected click location' }
}
function Get-WeComTitleEditWindow { param($Hwnd, $ScreenX, $ScreenY)
    if ([TitleClipboard]::Mode -eq 'phased-editor-replaced' -and [TitleClipboard]::Reads -ge 2) { return [IntPtr]505 }
    if ([TitleClipboard]::Mode -eq 'phased-editor-closed' -and [TitleClipboard]::Reads -gt 0) { return [IntPtr]::Zero }
    if ($script:ClickOrder[-1] -eq 'input' -and $script:TitleClicks -gt 0) { return [IntPtr]::Zero }
    if ($script:TitleClicks -eq 0) {
        if ($script:ClickOrder.Count -ne 1) { throw 'must click the input before waiting for the old editor to close' }
        $script:ResetObservations++
        if ($script:KeepEdit -or $script:ResetObservations -lt 3) { return [IntPtr]302 }
    } else {
        $script:OpenObservations++
        if ([WeComForegroundInput]::Closed) { return [IntPtr]::Zero }
        if (-not $script:NoEditor -and $script:OpenObservations -ge 3) {
            [WeComForegroundInput]::Focus = if ([TitleClipboard]::Mode -eq 'unrelated-child' -or
                ([TitleClipboard]::Mode -eq 'phased-editor-focus' -and [TitleClipboard]::Reads -ge 2)) { 999 } else { 303 }
            return [IntPtr]303
        }
    }
    return [IntPtr]::Zero
}
function Send-WeComTitleDoubleClick { param($Hwnd, $ScreenX, $ScreenY)
    if ($Hwnd -ne 101 -or $ScreenX -ne 440 -or $ScreenY -ne 38) { throw 'double-click must use the original window and title point' }
    if ($script:IsGroup) {
        if (-not $script:NoEditor -or $script:OpenObservations -eq 0) { throw 'group double-click is only for a title without an editor' }
        [void]$script:ClickOrder.Add('group-title-double-click')
    } else {
        [void]$script:ClickOrder.Add('contact-title')
        if ([TitleClipboard]::Mode -eq 'retained-changed-title' -and $script:Chords -eq 1) { [WeComWin32]::Owner = 505 }
    }
    $script:TitleClicks++
}
function Open-WeComNamedChat($Hwnd,$Name) {
    Assert-True ($script:IsCalibration -and $script:Chords -eq 2 -and $Name -ceq 'Peer' -and $Hwnd -eq 101) (
        'only reopen the verified self name on the final calibration attempt')
    [void]$script:ClickOrder.Add('reopen')
}
function Add-TestTitleChord { param($Vk)
    $script:Chords++
    if ($script:IsGroup) { [void]$script:ClickOrder.Add(('chord-{0:X}' -f [int]$Vk)) }
    if ($Vk -eq 0x43 -and -not $script:NoCopy) {
        if ([TitleClipboard]::Mode -like 'retained-*' -and $script:Chords -le 2) { return $true }
        if ($script:RetryCopy -and $script:TitleClicks -eq 1) { return $true }
        [WeComWin32]::Text = 'Peer'
        [WeComWin32]::Owner = if ($script:RemoteTakeover -or
            ([TitleClipboard]::Mode -eq 'reopen' -and $script:Chords -lt 3)) { 404 } else { 202 }
        [TitleClipboard]::PerCopyReads = 0
        if ([TitleClipboard]::Mode -like 'phased-*') { [WeComWin32]::Sequence += 10 }
        else { [WeComWin32]::Sequence++ }
    }
    return $true
}
function Send-WeComAttachChordKey { param($Hwnd, $Vk)
    if ($Hwnd -ne 101 -or $Vk -ne 0x43 -or
            $script:IsSelfConversation -or $script:IsCalibration -or
            ($script:IsGroup -and (-not $script:NoEditor -or $script:ClickOrder[-1] -ne 'group-title-double-click'))) {
        throw 'only the main-window copy after a double-click may use an attached chord'
    }
    if ($script:DropAttachedCopy) { return $true }
    return (Add-TestTitleChord $Vk)
}
function Set-WeComWindowForeground { param($Hwnd)
    Assert-True (-not $script:RequireForeground -and $Hwnd -eq 101 -and
        (($script:IsCalibration -and $script:ClickOrder.Count -eq 0) -or
         ($script:IsGroup -and -not $script:NoEditor -and
          $script:OpenObservations -ge 3 -and $script:ClickOrder[-1] -eq 'group-title'))) (
        'activate before calibration title handling, or before selecting a newly identified title editor')
    return (-not $script:ForegroundDenied)
}
function Send-WeComTitleEditChord { param($MainHwnd, $EditHwnd, $Vk)
    Assert-True ($MainHwnd -eq 101 -and $EditHwnd -eq 303 -and $script:OpenObservations -ge 3) (
        'foreground chords must target the newly identified editor of the original main window')
    if ($Vk -eq 0x43 -and $script:FocusLostBeforeCopy) { return $false }
    return (Add-TestTitleChord $Vk)
}
function Send-WeComSelfTitleCopy { param($MainHwnd)
    Assert-True ($MainHwnd -eq 101 -and ([WeComWin32]::Foreground -eq $MainHwnd) -and
        $script:ClickOrder[-1] -in @('contact-title', 'group-title-double-click')) (
        'the foreground title chord must target the original window after a double-click')
    if ($script:Chords -eq 2 -and [TitleClipboard]::Mode -eq 'retained-focus') { return $false }
    if ($script:FocusLostBeforeCopy) { return $false }
    return (Add-TestTitleChord 0x43)
}
function Start-Sleep { param($Milliseconds)
    if ([TitleClipboard]::Mode -like 'retained-*') {
        if ($Milliseconds -eq 75) {
            [TitleClipboard]::Elapsed += $Milliseconds
            if ($script:Chords -eq 2) {
                switch ([TitleClipboard]::Mode) {
                    'retained-owner' { [WeComWin32]::Owner = 505 }
                    'retained-foreground' { [WeComWin32]::Foreground = 404 }
                    'retained-moved' { $script:WindowX = 100 }
                }
            }
        }
        return
    }
    if ($Milliseconds -eq 75 -and [TitleClipboard]::Mode) {
        if ([TitleClipboard]::Reads -eq 1) {
            switch ([TitleClipboard]::Mode) {
                'new-generation' { [WeComWin32]::Sequence++ }
                'new-owner' { [WeComWin32]::Owner = 404 }
                'window-moved' { $script:WindowX++ }
            }
        }
        Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds $Milliseconds
    }
}
function Throw-DriverError { param($Code, $Message) throw ('WECOMDRIVE|' + $Code + '|' + $Message) }
function Write-DriverLog { param($Message)
    if ($Message -match '^title_copy phase=copy_chord_unconfirmed ') {
        switch ([TitleClipboard]::Mode) {
            'retained-between' { [WeComWin32]::Sequence++ }
            'retained-owner-before' { [WeComWin32]::Owner = 505 }
            'retained-foreground-before' { [WeComWin32]::Foreground = 404 }
            'retained-moved-before' { $script:WindowX = 100 }
        }
    }
    if ($script:LogsFail) { throw 'private-diagnostic-error' }
    if ($script:LoseForegroundBeforeCopy -and $Message -match '^title_copy phase=copy_chord_begin ') {
        [WeComWin32]::Foreground = 404
    }
    if ([TitleClipboard]::Mode -eq 'phased-before' -and $Message -match '^title_copy phase=copy_read_begin ' -and
        [WeComWin32]::Sequence -eq 10 + 12 * $script:TitleClicks - 2) {
        [WeComWin32]::Sequence += 2
    }
    if ([TitleClipboard]::Mode -like '*-before-read' -and $Message -match '^title_copy phase=copy_read_begin .* copy_attempt=1\b') {
        [WeComWin32]::AdvanceSequenceOnNextSample = $true
    }
    [void]$script:Logs.Add($Message)
}
function Assert-True($Value, [string]$Why) { if (-not $Value) { throw $Why } }
function Run-Case([bool]$RemoteTakeover, [bool]$NoCopy, [string]$Section = 'contact', [bool]$KeepEdit = $false,
    [bool]$NoEditor = $false, [switch]$DiagnosticFails, [switch]$LogFails, [string]$CachePath, [int]$InputY = 710,
    [string]$ArtifactDir, [switch]$CaptureFails, [switch]$RetryCopy, [switch]$ForegroundDenied, [switch]$FocusLostBeforeCopy,
    [switch]$SelfConversation, [switch]$Calibration, [switch]$RequireForeground,
    [switch]$LoseForegroundOnTitleClick, [switch]$LoseForegroundBeforeCopy, [string]$ClipboardMode,
    [switch]$DropAttachedCopy, [switch]$AllowRetry, [string]$CurrentChatState, [switch]$ForSend) {
    [WeComWin32]::Sequence = 10; [WeComWin32]::Owner = 404; [WeComWin32]::Text = 'old-rich-data'
    [WeComWin32]::Foreground = 101
    [WeComForegroundInput]::Focus = 101
    [WeComForegroundInput]::Closed = 0
    [WeComForegroundInput]::Searches = 0
    [TitleClipboard]::Reads = 0
    [TitleClipboard]::Elapsed = 0
    [TitleClipboard]::Mode = $ClipboardMode
    [WeComWin32]::FailOwnerSample = $DiagnosticFails.IsPresent
    [WeComWin32]::AdvanceSequenceOnNextSample = $false
    [WeComSearchFocusWin32]::FailFocus = $DiagnosticFails.IsPresent
    $script:LogsFail = $LogFails.IsPresent
    $script:CaptureFails = $CaptureFails.IsPresent
    $script:DriverLogPath = if ($ArtifactDir) { Join-Path $ArtifactDir 'driver-log.txt' }
    $script:RemoteTakeover = $RemoteTakeover; $script:NoCopy = $NoCopy
    $script:RetryCopy = $RetryCopy.IsPresent
    $script:Logs = New-Object Collections.ArrayList; $script:TitleClicks = 0; $script:Chords = 0
    $script:ClickOrder = New-Object Collections.ArrayList
    $script:InputInitialized = $false
    $script:InputY = $InputY
    $script:IsGroup = ($Section -eq 'group'); $script:KeepEdit = $KeepEdit; $script:NoEditor = $NoEditor
    $script:ForegroundDenied = $ForegroundDenied.IsPresent; $script:FocusLostBeforeCopy = $FocusLostBeforeCopy.IsPresent
    $script:IsSelfConversation = $SelfConversation.IsPresent; $script:IsCalibration = $Calibration.IsPresent
    $script:RequireForeground = $RequireForeground.IsPresent
    $script:DropAttachedCopy = $DropAttachedCopy.IsPresent
    $script:LoseForegroundOnTitleClick = $LoseForegroundOnTitleClick.IsPresent
    $script:LoseForegroundBeforeCopy = $LoseForegroundBeforeCopy.IsPresent
    $script:ResetObservations = 0; $script:OpenObservations = 0
    $title = $null; $failure = ''
    $point = if ($CachePath) { Get-WeComCachedPoints -Hwnd 101 }
        else { @{ x = 440; y = 38; divider_x = 400; input_x = 620; input_y = $InputY; source = 'glm' } }
    try { $title = Get-WeComCopiedTitle -Hwnd 101 -Section $Section -Point $point -RetryUnconfirmed:($RetryCopy -or $AllowRetry) `
            -SelfConversation:$SelfConversation -Calibration:$Calibration -CalibrationName $(if ($Calibration) { 'Peer' }) -RequireForeground:$RequireForeground -CurrentChatState $CurrentChatState -ForSend:$ForSend }
    catch { $failure = $_.Exception.Message }
    return @{ title = $title; failure = $failure; logs = @($script:Logs);
        text = [WeComWin32]::Text; reads = [TitleClipboard]::Reads;
        titleClicks = $script:TitleClicks; chords = $script:Chords; order = ($script:ClickOrder -join ',') }
}
$formsLoaded = @([AppDomain]::CurrentDomain.GetAssemblies() | Where-Object {
    $_.GetName().Name -eq 'System.Windows.Forms' }).Count -gt 0
Assert-True (-not $formsLoaded) 'fresh PowerShell must not preload Windows Forms'
$r = Run-Case $false $false
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.titleClicks -eq 1 -and
    $r.chords -eq 1 -and $r.text -ceq 'Peer' -and $r.reads -gt 0 -and
    $r.order -ceq 'input,contact-title') 'fresh title copy must first focus the cached input point'
Assert-True (@([AppDomain]::CurrentDomain.GetAssemblies() | Where-Object {
    $_.GetName().Name -eq 'System.Windows.Forms' }).Count -gt 0) 'fresh path must load Windows Forms before reading copied text'
Assert-True (($r.logs -join ';') -match 'title_ui_begin.*copy_read_end' -and
    ($r.logs -join ';') -notmatch 'old-rich-data|Peer|original_read|nonce|restore') 'trace must describe only this copy and contain no title or old clipboard text'
Assert-True (($r.logs -join ';') -match 'copy_chord_begin[^;]*seq_before=10 seq=10 first_change_observed_ms=none' -and
    ($r.logs -join ';') -match 'copy_chord_end[^;]*seq_before=10 seq=11 first_change_observed_ms=\d+ owner_hwnd=202 owner_pid=7' -and
    ($r.logs -join ';') -match 'copy_chord_begin[^;]*main_hwnd=101 target_hwnd=101[^;]*foreground_hwnd=404[^;]*focus_hwnd=303 focus_root_hwnd=101 caret_hwnd=303 caret_root_hwnd=101 caret_client_rect=15,3,16,24 cursor_screen=22,35') 'trace must join copy observations with target-thread focus and separate foreground identity'
foreach ($interrupted in @($true, $false)) {
    $r = Run-Case $interrupted $false 'group' -AllowRetry
    $ok = if ($interrupted) { $r.failure -like '*clipboard_changed*' } else { $r.title -ceq 'Peer' }
    Assert-True ($ok -and (Focus-WeComSearchBox -MainHwnd 101) -eq 'shortcut' -and
        [WeComForegroundInput]::Closed -eq 1 -and [WeComForegroundInput]::Searches -eq 1) (
        'leaving a group title must free the next search even after all copies fail')
}
$r = Run-Case $false $false 'group' -ClipboardMode unrelated-child
$rejected = $false
try { [void](Focus-WeComSearchBox -MainHwnd 101) } catch { $rejected = $_.Exception.Message -like 'WECOMDRIVE|UI_CHANGED|*' }
Assert-True ($rejected -and [WeComForegroundInput]::Closed -eq 0 -and [WeComForegroundInput]::Searches -eq 0) (
    'never close or search through an unrelated focused child')
foreach ($mode in @('phased-before','phased-during','phased-busy')) {
    $r = Run-Case $false $false -Calibration -ClipboardMode $mode
    $expectedReads = switch ($mode) { 'phased-before' { 1 } 'phased-during' { 2 } 'phased-busy' { 3 } }
    Assert-True ($r.title -ceq 'Peer' -and $r.chords -eq 1 -and $r.reads -eq $expectedReads -and
        ($r.logs -join ';') -match 'copy_read_begin[^;]*seq=20 .*copy_read_generation_changed[^;]*seq=22 .*copy_read_end[^;]*seq=22 .*copy_recovered' -and
        ($r.logs -join ';') -notmatch 'invalidated-title|Peer') (
        "calibration must discard the first sample and read the exact self name on a stable generation ($mode)")
}
foreach ($mode in @('phased-wrong','phased-continuous','phased-foreign','phased-expired')) {
    $r = Run-Case $false $false -Calibration -ClipboardMode $mode
    $expectedReads = if ($mode -eq 'phased-foreign') { 3 } else { 6 }
    Assert-True ($r.failure -like '*clipboard_changed*' -and $null -eq $r.title -and $r.chords -eq 3 -and
        $r.reads -eq $expectedReads) "an untrusted title cannot be used or retried indefinitely ($mode)"
}
foreach ($mode in @('phased-focus','phased-focus-late','phased-dpi-late')) {
    $r = Run-Case $false $false -Calibration -ClipboardMode $mode
    [WeComWin32]::Dpi = 96
    $expectedReads = if ($mode -eq 'phased-focus') { 1 } else { 2 }
    Assert-True ($r.failure -like '*window_changed*' -and $null -eq $r.title -and $r.chords -eq 1 -and
        $r.reads -eq $expectedReads) "a change in the foreground or DPI must stop calibration recovery ($mode)"
}
$r = Run-Case $false $false -Calibration -ClipboardMode generation-after-read
Assert-True ($r.title -ceq 'Peer' -and $r.titleClicks -eq 1 -and $r.chords -eq 1 -and $r.reads -eq 2 -and
    ($r.logs -join ';') -match 'copy_read_generation_changed.*copy_recovered[^;]*copy_attempt=1') (
    'standalone calibration must discard an invalidated sample before taking another, independent of sequence delta')
$r = Run-Case $false $false -Calibration -ClipboardMode reopen
Assert-True ($r.title -ceq 'Peer' -and $r.chords -eq 3 -and $r.order -ceq 'input,contact-title,input,contact-title,reopen,input,contact-title') (
    'a final self chat reopen must precede the last fresh selection')
$r = Run-Case $true $false -Calibration
Assert-True ($r.failure -like '*clipboard_changed*' -and $r.reads -eq 0 -and $r.chords -eq 3 -and
    ($r.logs -join ';') -match 'copy_owner_changed.*copy_read_failed[^;]*copy_attempt=3') (
    'three untrusted copies must stop calibration without reading another application')
$r = Run-Case $true $false
Assert-True ($r.failure -like '*clipboard_changed*' -and $r.titleClicks -eq 1 -and
    $r.reads -eq 0) 'another clipboard owner must not be mistaken for WeCom'
$r = Run-Case $false $false -RetryCopy
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and
    $r.order -ceq 'input,contact-title,input,contact-title' -and
    ($r.logs -join ';') -match 'copy_chord_unconfirmed[^;]*copy_attempt=1.*copy_read_end[^;]*copy_attempt=2') (
    'one missed title copy must reselect the title without navigating and only accept a fresh copy')
$r = Run-Case $true $false -RetryCopy
Assert-True ($r.failure -like '*clipboard_changed*' -and $r.titleClicks -eq 2 -and $r.reads -eq 0) (
    'a foreign owner on the second attempt must stop without reading private clipboard data')
$cache = [IO.Path]::GetTempFileName()
$artifacts = Join-Path ([IO.Path]::GetTempPath()) ('wecom-title-copy-test-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($artifacts)
try {
    Set-Content -LiteralPath $cache -Encoding UTF8 -Value '{"schema":3,"title_x":440,"title_y":38,"divider_x":400,"input_x":620,"input_y":710,"w":1000,"h":800,"dpi":96}'
    $r = Run-Case $true $false -CachePath $cache -RequireForeground -CurrentChatState '7.101.0.0.1000.800.96.934.10'
    Assert-True (-not $r.failure -and -not $r.title -and $r.chords -eq 1 -and (Test-Path -LiteralPath $cache)) (
        'a rejected current-chat proof must preserve the calibration and stop on a foreign clipboard owner')
    $r = Run-Case $false $false -CachePath $cache -RequireForeground -CurrentChatState '7.101.0.0.1000.800.96.934.9'
    Assert-True (-not $r.failure -and -not $r.title -and $r.chords -eq 0 -and $r.titleClicks -eq 0) (
        'a clipboard conflict after eligibility was checked must stop before selecting a title')
    $r = Run-Case $false $true -CachePath $cache -RequireForeground -CurrentChatState '7.101.0.0.1000.800.96.934.10'
    Assert-True (-not $r.failure -and -not $r.title -and $r.chords -eq 1 -and (Test-Path -LiteralPath $cache)) (
        'no fresh copy in the same window may fall back to search without invalidating the cache')
    $r = Run-Case $false $true -CachePath $cache -ArtifactDir $artifacts
    Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.titleClicks -eq 1 -and
        $r.chords -eq 1 -and $r.reads -eq 0 -and ($r.logs -join ';') -match
        'copy_chord_failed[^;]*seq_before=10 seq=10 first_change_observed_ms=none') 'timeout must show the unchanged sequence without accepting the title'
    Assert-True (-not (Test-Path -LiteralPath $cache) -and ($r.logs -join ';') -match
        'points_used[^;]*scope=target[^;]*source=cache window_xywh=0,0,1000,800 title_x=440 title_y=38 input_x=620 input_y=710.*copy_chord_failed') 'the failed call must retain its window and actual old points after clearing the cache'
    $images = @(Get-ChildItem -LiteralPath $artifacts -Filter '*.png')
    Assert-True ($images.Count -eq 1) 'a failed Ctrl+C must leave one title crop in the current attempt directory'
    Assert-True (($r.logs -join ';') -match ('screenshot_saved[^;]*file=' + [Regex]::Escape($images[0].Name) +
        '[^;]*crop_window_xywh=400,0,600,64[^;]*click_window_xy=440,38[^;]*click_image_xy=58,74')) (
        'the trace must identify the saved file and accurately map the click into it')
    $image = [Drawing.Bitmap]::new($images[0].FullName)
    try {
        Assert-True ($image.Width -eq 618 -and $image.Height -eq 100 -and
            $image.GetPixel(58, 74).ToArgb() -eq [Drawing.Color]::LightBlue.ToArgb() -and
            $image.GetPixel(58, 62).ToArgb() -eq [Drawing.Color]::LightBlue.ToArgb() -and
            $image.GetPixel(58, 30).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb() -and
            $image.GetPixel(10, 74).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb() -and
            $image.GetPixel(40, 58).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb() -and
            $image.GetPixel(76, 58).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb() -and
            $image.GetPixel(40, 90).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb() -and
            $image.GetPixel(76, 90).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb()) (
            'the guides and four corners must identify the click while leaving the clicked pixel and surrounding title untouched')
    } finally { $image.Dispose() }

    $r = Run-Case $false $true -ArtifactDir $artifacts -CaptureFails
    Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.chords -eq 1 -and
        ($r.logs -join ';') -match 'screenshot_unavailable' -and ($r.logs -join ';') -notmatch 'private-capture-error' -and
        @(Get-ChildItem -LiteralPath $artifacts -Filter '*.png').Count -eq 1) 'capture failure must not replace the original title-copy failure or create another image'
    $r = Run-Case $false $false -ArtifactDir $artifacts
    Assert-True ($r.title -eq 'Peer' -and @(Get-ChildItem -LiteralPath $artifacts -Filter '*.png').Count -eq 1) (
        'ordinary successful copies must not create diagnostic images')

    $r = Run-Case $false $true -ArtifactDir $artifacts -RetryCopy
    Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.chords -eq 2 -and $r.reads -eq 0 -and
        ($r.logs -join ';') -match 'points_used.*copy_chord_failed[^;]*copy_attempt=2' -and
        @(Get-ChildItem -LiteralPath $artifacts -Filter '*.png').Count -eq 2) (
        'text-send exhaustion retains observed click and copy phases and saves exactly one title-only screenshot')

    [WeComWin32]::Dpi = 192
    $script:WindowX = -800; $script:WindowY = -125
    $main = Get-WeComWindowInfo 101
    Save-WeComCopyFailure 101 $main @{ divider_x = 400 } 192 -330 -48 'calibration'
    $highDpiFile = Get-ChildItem -LiteralPath $artifacts -Filter 'title-copy-failure-calibration-*.png'
    $image = [Drawing.Bitmap]::new($highDpiFile.FullName)
    try {
        Assert-True ($image.Width -eq 636 -and $image.Height -eq 200 -and
            $image.GetPixel(106, 149).ToArgb() -eq [Drawing.Color]::LightBlue.ToArgb() -and
            $image.GetPixel(72, 117).ToArgb() -eq [Drawing.Color]::Firebrick.ToArgb() -and
            ($script:Logs -join ';') -match 'dpi=192 crop_window_xywh=400,0,600,128 click_screen_xy=-330,-48 click_window_xy=470,77 click_image_xy=106,149') (
            'DPI scaling and negative monitor coordinates must map to the correct pixel and marker')
    } finally { $image.Dispose() }

    $script:MoveDuringCapture = $true
    Save-WeComCopyFailure 101 $main @{ divider_x = 400 } 192 -330 -48 'calibration'
    Assert-True (@(Get-ChildItem -LiteralPath $artifacts -Filter 'title-copy-failure-calibration-*.png').Count -eq 1 -and
        ($script:Logs -join ';') -match 'screenshot_unavailable scope=calibration reason=geometry_changed') (
        'moving the main window during capture must not produce a misleading click marker')
} finally {
    [WeComWin32]::Dpi = 96
    $script:WindowX = 0; $script:WindowY = 0; $script:MoveDuringCapture = $false
    if (Test-Path -LiteralPath $cache) { Remove-Item -LiteralPath $cache -Force }
    foreach ($imageFile in Get-ChildItem -LiteralPath $artifacts -Filter '*.png') { Remove-Item -LiteralPath $imageFile.FullName }
    [IO.Directory]::Delete($artifacts)
}
$r = Run-Case $false $false 'group'
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.order -ceq 'input,group-title,chord-41,chord-43' -and
    $r.titleClicks -eq 1 -and $r.chords -eq 2 -and ($r.logs -join ';') -match
    'copy_chord_begin[^;]*main_hwnd=101 target_hwnd=303') 'wait for both delayed editor transitions and log the actual edit control targeted by copy'
$r = Run-Case $false $false 'group' $true
Assert-True ($r.failure -like '*title_edit_not_reset*' -and $r.order -ceq 'input' -and
    $r.chords -eq 0) 'persistent edit mode must fail without selecting or typing into a stale editor'
$r = Run-Case $false $false 'group' -ForegroundDenied
Assert-True ($r.failure -like '*title_select_failed*' -and $r.order -ceq 'input,group-title' -and
    $r.chords -eq 0 -and $r.reads -eq 0) 'an editor that cannot be brought to the foreground must receive no shortcut'
$r = Run-Case $false $false 'group' -FocusLostBeforeCopy
Assert-True ($r.failure -like '*title_copy_failed*' -and $r.order -ceq 'input,group-title,chord-41' -and
    $r.chords -eq 1 -and $r.reads -eq 0) 'losing editor focus after selection must not fall back to a background copy shortcut'
$r = Run-Case $false $false 'group' -RequireForeground -LoseForegroundOnTitleClick
Assert-True ($r.failure -like '*title_select_failed*' -and $r.order -ceq 'input,group-title' -and
    $r.chords -eq 0 -and $r.reads -eq 0) 'a foreground-required group recheck must stop without another activation or title shortcut'
$r = Run-Case $false $false 'group' -NoEditor $true -RequireForeground -LoseForegroundOnTitleClick
Assert-True ($r.failure -like '*window_changed*' -and $r.order -ceq 'input,group-title' -and
    $r.chords -eq 0 -and $r.reads -eq 0) 'a foreground-required group recheck must not fall back to a background double-click'
$r = Run-Case $false $false -RequireForeground -DropAttachedCopy
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 1 -and $r.reads -eq 1) (
    "a guarded title recheck must publish through the foreground chord even when the attached chord cannot copy (failure=$($r.failure))")
$r = Run-Case $false $false 'group' -NoEditor $true -RequireForeground -DropAttachedCopy
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.reads -eq 1 -and
    $r.order -ceq 'input,group-title,group-title-double-click,chord-43') (
    'a guarded read-only group recheck must also copy from the foreground main window after the fallback double-click')
$r = Run-Case $false $false -RequireForeground -FocusLostBeforeCopy
Assert-True ($r.failure -like '*title_copy_failed*' -and $r.order -ceq 'input,contact-title' -and
    $r.chords -eq 0 -and $r.reads -eq 0) 'a guarded recheck with the wrong focused control must emit no key or use any attached chord'
$r = Run-Case $false $false -RequireForeground -AllowRetry -ClipboardMode generation-before-read
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 1 -and
    $r.order -ceq 'input,contact-title,input,contact-title' -and
    ($r.logs -join ';') -match 'copy_read_begin[^;]*seq=11[^;]*copy_attempt=1.*copy_read_generation_changed[^;]*seq=12[^;]*copy_attempt=1.*copy_chord_begin[^;]*seq_before=12[^;]*copy_attempt=2.*copy_read_end[^;]*seq=13[^;]*copy_attempt=2' -and
    ($r.logs -join ';') -notmatch 'copy_read_end[^;]*copy_attempt=1') (
    "a same-owner replacement before GetText must be skipped and a fresh Ctrl+C required (failure=$($r.failure))")
$r = Run-Case $false $false -RequireForeground -AllowRetry -ClipboardMode foreign-before-read
Assert-True (-not $r.failure -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 1) (
    'discard the invalid sample, then verify only the newly copied title')
$r = Run-Case $false $false -RequireForeground -ClipboardMode generation-before-read
Assert-True ($r.failure -like '*clipboard_changed*' -and $null -eq $r.title -and $r.chords -eq 1 -and $r.reads -eq 0) (
    'a title confirmation without a retry budget must stop when the sequence changes before reading')
$r = Run-Case $false $false -RequireForeground -AllowRetry -ClipboardMode focus-before-read
Assert-True ($r.failure -like '*window_changed*' -and $null -eq $r.title -and $r.chords -eq 1 -and $r.reads -eq 0 -and
    $r.order -ceq 'input,contact-title') 'a sequence change before reading cannot trigger a second selection after foreground loss'

$r = Run-Case $false $false -RequireForeground -AllowRetry -ClipboardMode generation-after-read
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 2 -and
    $r.order -ceq 'input,contact-title,input,contact-title' -and
    ($r.logs -join ';') -match 'copy_read_end[^;]*seq=11[^;]*copy_attempt=1.*copy_read_generation_changed[^;]*seq=13[^;]*copy_attempt=1.*copy_chord_begin[^;]*seq_before=13[^;]*copy_attempt=2.*copy_read_end[^;]*seq=14[^;]*copy_attempt=2' -and
    ($r.logs -join ';') -notmatch 'invalidated-title') (
    "a guarded main-window retry must discard the invalidated title and require a fresh copy (failure=$($r.failure))")
$r = Run-Case $false $false -RequireForeground -ClipboardMode generation-after-read
Assert-True ($r.failure -like '*clipboard_changed*' -and $null -eq $r.title -and $r.chords -eq 1 -and $r.reads -eq 1) (
    'a foreground-only title check without a retry budget must stop if the generation changes after reading')
$r = Run-Case $false $false -AllowRetry -ClipboardMode generation-after-read
Assert-True (-not $r.failure -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 2) (
    'discard the invalid sample, then verify only the newly copied title')
$r = Run-Case $false $false -RequireForeground -AllowRetry -ClipboardMode foreign-after-read
Assert-True (-not $r.failure -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 2) (
    'discard the invalid sample, then verify only the newly copied title')
$r = Run-Case $false $false 'group' -RequireForeground -AllowRetry -ClipboardMode generation-after-read
Assert-True (-not $r.failure -and $r.title -ceq 'Peer' -and $r.chords -eq 4 -and
    $r.titleClicks -eq 2 -and $r.reads -eq 2) 'reopen, select and copy the group editor again after generation changes'
$r = Run-Case $false $false -RequireForeground -AllowRetry -ClipboardMode focus-after-read
Assert-True ($r.failure -like '*window_changed*' -and $null -eq $r.title -and $r.chords -eq 1 -and
    $r.order -ceq 'input,contact-title') 'a same-owner generation change gives no permission to reclaim lost foreground'
$r = Run-Case $false $false -RequireForeground -LoseForegroundBeforeCopy
Assert-True ($r.failure -like '*window_changed*' -and $r.order -ceq 'input,contact-title' -and
    $r.chords -eq 0 -and $r.reads -eq 0) 'a foreground-required recheck must not post even a legacy copy after losing foreground'
$r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode generation-before-read
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 1 -and
    $r.order -ceq 'input,contact-title,input,contact-title') 'initial self title must be copied afresh when its owner republishes before GetText'
$r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode generation-after-read
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 2) (
    'initial self title must discard a generation invalidated during GetText')
$r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode foreign-before-read
Assert-True (-not $r.failure -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and $r.reads -eq 1) (
    'discard the invalid sample, then verify only the newly copied title')
$r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode focus-before-read
Assert-True ($r.failure -like '*window_changed*' -and $null -eq $r.title -and $r.chords -eq 1 -and
    $r.order -ceq 'input,contact-title') 'initial self title cannot repeat a click after losing foreground'
$r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode retained-success
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.reads -eq 1 -and $r.chords -eq 3 -and
    $r.order -ceq 'input,contact-title,composer-input,caret,contact-title' -and [TitleClipboard]::Elapsed -ge 2100 -and
    [TitleClipboard]::Elapsed -lt 3000) 'a retained self title can be recopied once, inside the original wait, without another click'
$r = Run-Case $false $true -SelfConversation -AllowRetry -ClipboardMode retained-missed
Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.chords -eq 3 -and $r.reads -eq 0 -and
    [TitleClipboard]::Elapsed -eq 3000) 'a third missed copy must not extend the existing timeout'
$r = Run-Case $true $false -SelfConversation -AllowRetry -ClipboardMode retained-foreign
Assert-True ($r.failure -like '*clipboard_changed*' -and $r.chords -eq 3 -and $r.reads -eq 0) 'a foreign owner after the retained copy cannot supply any title'
foreach ($mode in @('retained-owner','retained-foreground','retained-focus','retained-moved')) {
    $r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode $mode
    $script:WindowX = 0
    Assert-True ($r.failure -and $r.reads -eq 0 -and $r.chords -eq 2) ('never copy a changed selection: ' + $mode)
}
foreach ($mode in @('retained-between','retained-owner-before','retained-foreground-before','retained-focus-before','retained-moved-before')) {
    $r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode $mode
    $script:WindowX = 0
    Assert-True ($r.failure -and $r.chords -eq 1 -and $r.order -ceq 'input,contact-title') (
        'do not click after the original clipboard or window changed: ' + $mode)
}
foreach ($mode in @('retained-rejected','retained-caret-lost','retained-clipboard-on-click')) {
    $r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode $mode
    Assert-True ($r.failure -and $r.chords -eq 1 -and $r.titleClicks -eq 1 -and $r.order -like '*composer-input*') (
        'the second title selection requires a verified composer and unchanged clipboard: ' + $mode)
}
$r = Run-Case $false $false -SelfConversation -AllowRetry -ClipboardMode retained-changed-title
Assert-True ($r.failure -like '*clipboard_changed*' -and $r.titleClicks -eq 2 -and $r.chords -eq 1) (
    'no second copy when the clipboard changes during title selection')
foreach ($switches in @(@{SelfConversation=$true; RequireForeground=$true}, @{})) {
    $r = Run-Case $false $false -AllowRetry -ClipboardMode retained-success @switches
    Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.chords -eq 2 -and $r.reads -eq 0) (
        'rechecks and ordinary conversations keep their original copy budget')
}
$r = Run-Case $false $false -SelfConversation -RetryCopy
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 2 -and
    $r.order -ceq 'input,contact-title,composer-input,caret,contact-title') 'the second self copy must confirm the foreground input before selecting the title'
$r = Run-Case $false $false -Calibration
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.chords -eq 1 -and
    ($r.logs -join ';') -match 'scope=calibration') 'calibration uses the same protected self title copy'
$r = Run-Case $false $false -Calibration -ForegroundDenied
Assert-True ($r.failure -like '*window_changed*' -and $r.order -eq '' -and $r.chords -eq 0 -and $r.reads -eq 0) (
    'calibration unable to activate the main window must stop before clicking or copying')
$r = Run-Case $false $false -SelfConversation -FocusLostBeforeCopy
Assert-True ($r.failure -like '*title_copy_failed*' -and $r.order -ceq 'input,contact-title' -and
    $r.chords -eq 0 -and $r.reads -eq 0) 'loss of main-window focus must not copy or fall back to the asynchronous shortcut'
$cache = [IO.Path]::GetTempFileName()
try {
    Set-Content -LiteralPath $cache -Encoding UTF8 -Value '{"schema":3,"title_x":440,"title_y":38,"divider_x":400,"input_x":620,"input_y":710,"w":1000,"h":800,"dpi":96}'
    $cacheBefore = [Convert]::ToBase64String([IO.File]::ReadAllBytes($cache))
    $r = Run-Case $false $false -Section 'group' -NoEditor $true -CachePath $cache
    $cacheExists = Test-Path -LiteralPath $cache
    Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.reads -gt 0 -and
        $r.order -ceq 'input,group-title,group-title-double-click,chord-43' -and $r.chords -eq 1 -and $cacheExists -and
        [Convert]::ToBase64String([IO.File]::ReadAllBytes($cache)) -ceq $cacheBefore -and
        ($r.logs -join ';') -match 'copy_chord_begin[^;]*main_hwnd=101 target_hwnd=101') (
        "read-only group must copy from the main window after a double-click and keep calibration (failure=$($r.failure), cache_exists=$cacheExists)")
    $r = Run-Case $false $true -Section 'group' -NoEditor $true -CachePath $cache
    Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.title -eq $null -and $r.reads -eq 0 -and
        $r.order -ceq 'input,group-title,group-title-double-click,chord-43' -and $r.chords -eq 1 -and
        -not (Test-Path -LiteralPath $cache)) 'a read-only group without a fresh clipboard result must still fail and invalidate the cache'
} finally {
    if (Test-Path -LiteralPath $cache) { Remove-Item -LiteralPath $cache -Force }
}
$cache = [IO.Path]::GetTempFileName()
try {
    foreach ($case in @(
        @('delayed', '', $true, 2),
        @('empty', 'title_copy_unconfirmed', $false, 2),
        @('new-generation', 'clipboard_changed', $true, 1),
        @('new-owner', 'clipboard_changed', $true, 1),
        @('window-moved', 'window_changed', $true, 1)
    )) {
        Set-Content -LiteralPath $cache -Encoding UTF8 -Value '{"schema":3,"title_x":440,"title_y":38,"divider_x":400,"input_x":620,"input_y":710,"w":1000,"h":800,"dpi":96}'
        $cacheBefore = [Convert]::ToBase64String([IO.File]::ReadAllBytes($cache))
        $r = Run-Case $false $false -CachePath $cache -ClipboardMode $case[0]
        $cacheExists = Test-Path -LiteralPath $cache
        $cacheIntact = $cacheExists -and [Convert]::ToBase64String([IO.File]::ReadAllBytes($cache)) -ceq $cacheBefore
        $correctTitle = if ($case[0] -eq 'delayed') { $r.title -ceq 'Peer' } else { $null -eq $r.title }
        $correctFailure = if ($case[1]) { $r.failure -like ('*' + $case[1] + '*') } else { -not $r.failure }
        $correctReads = if ($case[0] -eq 'empty') { $r.reads -ge $case[3] } else { $r.reads -eq $case[3] }
        Assert-True ($correctTitle -and $correctFailure -and $correctReads -and $r.chords -eq 1 -and
            $cacheExists -eq $case[2] -and $cacheIntact -eq $case[2]) "same-generation title proof and cache lifecycle: $($case[0])"
    }
} finally {
    $script:WindowX = 0
    if (Test-Path -LiteralPath $cache) { Remove-Item -LiteralPath $cache -Force }
}
$r = Run-Case $false $false -Calibration -ClipboardMode delayed
Assert-True ($r.title -ceq 'Peer' -and -not $r.failure -and $r.reads -eq 2 -and $r.chords -eq 1 -and
    ($r.logs -join ';') -match 'scope=calibration') 'cold-start calibration must wait for Unicode in its own published generation too'
$r = Run-Case $false $false -DiagnosticFails
Assert-True ($r.title -ceq 'Peer' -and $r.failure -eq '' -and $r.chords -eq 1 -and ($r.logs -join ';') -match
    'owner_hwnd=unavailable.*focus_sample=unavailable' -and ($r.logs -join ';') -notmatch 'private-diagnostic-error') 'diagnostic native read failures must preserve title copy and omit raw exception text'
$r = Run-Case $false $true -LogFails
Assert-True ($r.failure -like '*title_copy_unconfirmed*' -and $r.reads -eq 0 -and $r.chords -eq 1) 'log failure must preserve the original copy timeout and actions'
$r = Run-Case $false $false 'group' -InputY 560
Assert-True ($r.failure -eq '' -and $r.title -ceq 'Peer' -and $r.order -ceq 'input,group-title,chord-41,chord-43') 'title proof must work with a raised composer below the midpoint'
$r = Run-Case $false $false 'group' -InputY 400
Assert-True ($r.failure -like '*input_point_invalid*' -and $r.order -eq '' -and $r.chords -eq 0) 'a point at the midpoint of the window must not be clicked'
# A send has a known target and must validate the recovered title at its original call site.
foreach ($section in 'contact','group') {
    foreach ($path in 'search','reuse','single') {
        foreach ($mode in 'phased-before','phased-during','phased-empty','phased-busy') {
            $r = Run-Case $false $false $section -ForSend -ClipboardMode $mode -AllowRetry:($path -eq 'search') `
                -RequireForeground:($path -eq 'reuse') -CurrentChatState $(if ($path -eq 'reuse') { '7.101.0.0.1000.800.96.934.10' })
            $expectedChords = if ($section -eq 'group') { 2 } else { 1 }
            Assert-True (-not $r.failure -and $r.title -ceq 'Peer' -and $r.titleClicks -eq 1 -and
                $r.chords -eq $expectedChords -and ($r.logs -join ';') -match 'copy_read_generation_changed.*copy_recovered[^;]*copy_attempt=1') (
                "only the new stable generation may confirm the send without another copy ($section, $path, $mode): $($r.failure)")
        }
    }
}
foreach ($mode in 'phased-continuous','phased-foreign','phased-expired','phased-focus','phased-focus-late',
        'phased-dpi-late','phased-editor-closed','phased-editor-replaced','phased-editor-focus') {
    $r = Run-Case $false $false 'group' -ForSend -ClipboardMode $mode
    [WeComWin32]::Dpi = 96
    $code = if ($mode -in 'phased-continuous','phased-foreign','phased-expired') { 'clipboard_changed' } else { 'window_changed' }
    Assert-True ($null -eq $r.title -and $r.failure -like "*$code*" -and $r.chords -eq 2 -and $r.reads -le 2) (
        "a lost editor, owner, window, deadline or second changed generation must invalidate the sample ($mode): $($r.failure)")
}
foreach ($section in 'contact','group') {
    $r = Run-Case $false $false $section -ForSend -ClipboardMode phased-wrong
    Assert-True ($r.title -ceq 'peer' -and $r.reads -eq 2 -and
        -not (Test-WeComSendTitleMatch -Title $r.title -Expected 'Peer' -Section $section)) (
        'a stable new sample must still expose the actual wrong title to the send guard')
}
Write-Output 'PS_TITLE_COPY_DIAGNOSTICS_OK cases=123'
