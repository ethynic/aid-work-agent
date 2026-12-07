# Phase-1 investigation helpers: evidence wrappers + structural dumps. ASCII only (Chinese built from code points).
$script:P1Clock = [Diagnostics.Stopwatch]::StartNew()
function Ts { [int]$script:P1Clock.ElapsedMilliseconds }
function P1Str([int[]]$CodePoints) { [string]::Join('', @($CodePoints | ForEach-Object { [char]$_ })) }
$script:P1Target = P1Str @(0x6587,0x4EF6,0x4F20,0x8F93,0x52A9,0x624B)            # default: self-chat helper
# The names of the user's test conversations stay on this machine: targets.local.json next to this file is not in
# the repository (the repository is mirrored publicly). It maps "group" and "private" to the conversation
# titles; targets.example.json is the template.
$script:P1LibDir = Split-Path -Parent $MyInvocation.MyCommand.Path
function Get-P1LocalTarget([string]$Key) {
    $file = Join-Path $script:P1LibDir 'targets.local.json'
    if (-not (Test-Path -LiteralPath $file)) { throw ('test conversation names are not configured on this machine: ' + $file) }
    $names = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
    $name = [string]$names.$Key
    if (-not $name) { throw ('targets.local.json has no name for "' + $Key + '"') }
    if ($name.TrimStart().StartsWith('<')) { throw ('targets.local.json still has the template placeholder for "' + $Key + '"') }
    return $name
}
function Set-P1TargetGroup { $script:P1Target = Get-P1LocalTarget 'group' }       # the user-designated test group (2026-12-04)
function Set-P1TargetPrivate { $script:P1Target = Get-P1LocalTarget 'private' }   # the private chat the user named for the Phase 3 tests (2026-12-04)
$script:P1Known = @(
    (P1Str @(0x6700,0x5E38,0x4F7F,0x7528)), (P1Str @(0x529F,0x80FD)), (P1Str @(0x8054,0x7CFB,0x4EBA)),
    (P1Str @(0x7FA4,0x804A)), (P1Str @(0x804A,0x5929,0x8BB0,0x5F55)), (P1Str @(0x641C,0x7D22,0x7F51,0x7EDC,0x7ED3,0x679C)))
Add-Type -Namespace P1 -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
[DllImport("user32.dll", SetLastError=true)] public static extern bool OpenClipboard(IntPtr h);
[DllImport("user32.dll", SetLastError=true)] public static extern bool CloseClipboard();
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
[StructLayout(LayoutKind.Sequential)] public struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
[DllImport("user32.dll")] public static extern bool GetLastInputInfo(ref LASTINPUTINFO p);
'@
# Tick of the last input event in the session, user or injected. A jump between two log lines that no probe
# injection explains means somebody else was operating the machine during the run.
function P1Li { $i = New-Object P1.Native+LASTINPUTINFO; $i.cbSize = 8; [void][P1.Native]::GetLastInputInfo([ref]$i); [int64]$i.dwTime }
function Get-P1IdleMs { (([int64][Environment]::TickCount -band 0xFFFFFFFFL) - (P1Li)) }
# A probe that activates WeChat and sends real keys must not compete with the user for the keyboard. Two guards:
# the run does not start while input is this recent, and once running every wrapped action first makes sure that
# no input arrived from anywhere but this probe since its last injection. On 2026-12-04 the first probes brought
# WeChat to the front while the user was typing.
function Assert-P1UserQuiet([int]$MinIdleMs = 1500) {
    $idle = Get-P1IdleMs
    if ($idle -lt $MinIdleMs) { Write-P1Log ('SKIPPED: keyboard or mouse input {0} ms ago (somebody may be operating); WeChat not touched' -f $idle); exit 0 }
    Initialize-P1OwnInput
}
$script:P1OwnLi = $null
# The tick of the last input event, taken right after this probe's own injection: a later tick that differs
# belongs to somebody else (the user, another automation, or WeChat itself: about two seconds after the search
# panel closes or a chat is opened an input event shows up that nobody at the keyboard produced, seen repeatedly
# on 2026-12-04 with the machine idle for minutes before the runs). So one outside event is not enough: the
# probe waits until the machine has been quiet for $MinIdleMs after that event. A second outside event during
# the wait means somebody is operating and the run stops.
function Initialize-P1OwnInput { $script:P1OwnLi = P1Li }
function Assert-P1NoForeignInput([int]$MinIdleMs = 1500) {
    if ($null -eq $script:P1OwnLi) { Initialize-P1OwnInput; return }
    $outside = P1Li
    if ($outside -eq $script:P1OwnLi) { return }
    $now = [int64][Environment]::TickCount -band 0xFFFFFFFFL
    if (($now - $outside) -ge $MinIdleMs) {
        Write-P1Log ('  [t+{0}] NOTE: one input event from outside the probe, quiet for more than {1} ms; continuing' -f (Ts), $MinIdleMs)
        Initialize-P1OwnInput
        return
    }
    Write-P1Log ('  [t+{0}] NOTE: one input event from outside the probe; waiting for {1} ms of quiet' -f (Ts), $MinIdleMs)
    while ((([int64][Environment]::TickCount -band 0xFFFFFFFFL) - $outside) -lt $MinIdleMs) {
        Start-Sleep -Milliseconds 100
        if ((P1Li) -ne $outside) {
            Write-P1Log ('  [t+{0}] ABORT: input from outside the probe keeps coming (somebody may be operating); WeChat is left alone from here' -f (Ts))
            throw 'P1_USER_ACTIVE'
        }
    }
    Initialize-P1OwnInput
}
Add-Type -AssemblyName System.Windows.Forms

function Write-P1Log([string]$Line) { Write-Host $Line }

# Evidence-only wrappers around production helpers: same code path, they only add timestamps and structural
# dumps. The P1Fault* hooks are probe-only fault injection points (Set-P1Fault and the harness scripts set
# them); unset, they do nothing. Hook return values never enter the wrappers' output stream.
$script:P1FaultChordBefore = $null; $script:P1FaultChordAfter = $null
$script:P1FaultTextBefore = $null; $script:P1FaultTextAfter = $null; $script:P1FaultClickAfter = $null
$script:P1FaultUnicodeBefore = $null; $script:P1FaultCharAfter = $null; $script:P1FaultCharAround = $null
function Install-P1Wrappers {
    $script:P1OrigChord = ${function:Send-WeixinKeyChord}
    $script:P1OrigUnicode = ${function:Send-WeixinUnicodeChar}
    $script:P1OrigClick = ${function:Send-WeixinPostMessageClick}
    $script:P1OrigText  = ${function:Send-WeixinPostMessageText}
    $script:P1OrigSetValue = ${function:Set-WeixinNativeSearchEditValue}
    $script:P1OrigKey   = ${function:Send-WeixinPostMessageKey}
    $script:P1OrigSel   = ${function:Select-WeixinNativeSearchCandidate}
    $script:P1OrigActivate = ${function:Invoke-WeixinActivation}
    $script:P1LibOrigClose = ${function:Close-WeixinSearchOverlay}   # own name: candsearch-baseline.ps1 keeps the wrapper in $script:P1OrigClose
    $script:P1DumpFull = $false
    # Each wrapped action stops first when input from outside this probe has shown up since its last injection.
    function script:Invoke-WeixinActivation { Assert-P1NoForeignInput; & $script:P1OrigActivate @args }
    function script:Close-WeixinSearchOverlay {
        # The production fallback is a global ESC injected straight through keybd_event: it is this probe's own input.
        Assert-P1NoForeignInput
        & $script:P1LibOrigClose @args
        Initialize-P1OwnInput }
    function script:Send-WeixinKeyChord { param([Parameter(Mandatory)][string[]]$Keys,[Parameter(Mandatory)][scriptblock]$ForegroundGuard)
        Assert-P1NoForeignInput
        if ($script:P1FaultChordBefore) { $null = & $script:P1FaultChordBefore $Keys }
        Write-P1Log ('  [t+{0}] chord {1} li={2}' -f (Ts), ($Keys -join '+'), (P1Li))
        # The After hook also runs when production's guard throws: a fault that opened the clipboard must release it.
        try { & $script:P1OrigChord -Keys $Keys -ForegroundGuard $ForegroundGuard }
        finally { if ($script:P1FaultChordAfter) { $null = & $script:P1FaultChordAfter $Keys } }
        Initialize-P1OwnInput }   # from here on the last input event is this probe's own injection
    function script:Send-WeixinUnicodeChar { param([Parameter(Mandatory)][char]$Char,[Parameter(Mandatory)][scriptblock]$ForegroundGuard)
        Assert-P1NoForeignInput
        $script:P1UnicodeSeen++
        # 'around_char_2': production's guard has accepted this character and it is not posted yet (the race a
        # per-character guard cannot close).
        if ($script:P1FaultCharAround -and $script:P1UnicodeSeen -eq 2) { $null = & $script:P1FaultCharAround 1 }
        # A fault may withhold one character: production is told it was sent (2 events), like a delivery that went missing.
        if ($script:P1FaultUnicodeBefore -and -not (& $script:P1FaultUnicodeBefore $Char)) { return 2 }
        $t0 = Ts
        $r = & $script:P1OrigUnicode -Char $Char -ForegroundGuard $ForegroundGuard
        Write-P1Log ('  [t+{0}] unicode char sent={1} ms={2} li={3}' -f (Ts), $r, ((Ts) - $t0), (P1Li))
        Initialize-P1OwnInput   # the injected key is this probe's own last input event
        # 'after_char_1': this character was posted, production's guard of the next one has not run yet.
        if ($script:P1FaultCharAfter) { $null = & $script:P1FaultCharAfter ($script:P1UnicodeSeen - 1) }
        return $r }
    function script:Send-WeixinPostMessageClick { param([Parameter(Mandatory)][int64]$Hwnd,[Parameter(Mandatory)][int]$ScreenX,[Parameter(Mandatory)][int]$ScreenY)
        Assert-P1NoForeignInput
        Write-P1Log ('  [t+{0}] click hwnd={1} ({2},{3})' -f (Ts), $Hwnd, $ScreenX, $ScreenY)
        & $script:P1OrigClick -Hwnd $Hwnd -ScreenX $ScreenX -ScreenY $ScreenY
        if ($script:P1FaultClickAfter) { $null = & $script:P1FaultClickAfter $Hwnd } }
    function script:Set-WeixinNativeSearchEditValue { param($Edit,[string]$Text)
        Assert-P1NoForeignInput
        $script:P1SetValueCalls++
        $script:P1UnicodeSeen = 0   # a key fallback that may follow counts its characters from zero, once per write
        $r = if ($script:P1FaultSetValue) { & $script:P1FaultSetValue $Edit $Text } else { & $script:P1OrigSetValue $Edit $Text }
        Write-P1Log ('  [t+{0}] setvalue len={1} result={2} fault={3} li={4}' -f (Ts), $Text.Length, $r, [bool]$script:P1FaultSetValue, (P1Li))
        return $r }
    function script:Send-WeixinPostMessageText { param([Parameter(Mandatory)][int64]$Hwnd,[Parameter(Mandatory)][string]$Text,[scriptblock]$ForegroundGuard)
        Assert-P1NoForeignInput
        if ($script:P1FaultTextBefore) { $Text = [string](& $script:P1FaultTextBefore $Text) }
        Write-P1Log ('  [t+{0}] wm_char text len={1} hwnd_is_main={2} li={3}' -f (Ts), $Text.Length, ($Hwnd -eq $script:P1Main), (P1Li))
        & $script:P1OrigText -Hwnd $Hwnd -Text $Text -ForegroundGuard $ForegroundGuard
        if ($script:P1FaultTextAfter) { $null = & $script:P1FaultTextAfter $Text } }
    function script:Send-WeixinPostMessageKey { param([Parameter(Mandatory)][int64]$Hwnd,[Parameter(Mandatory)][int]$Vk,[Parameter(Mandatory)][int]$ScanCode)
        Assert-P1NoForeignInput
        Write-P1Log ('  [t+{0}] post key vk=0x{1:X2} {2}' -f (Ts), $Vk, $(if ($Vk -eq 0x0D) { 'ENTER-COMMIT' } else { '' })); & $script:P1OrigKey -Hwnd $Hwnd -Vk $Vk -ScanCode $ScanCode }
    function script:Select-WeixinNativeSearchCandidate { param($Nodes,$Session,[string]$TargetType,[switch]$VerifyGroupCandidate)
        Assert-P1NoForeignInput
        $overlay = Get-WeixinSearchOverlayHwnd
        $rows = @($Nodes | ForEach-Object { $_.Current })
        $sections = @($rows | Where-Object { $_.ClassName -ceq 'mmui::XTableCell' -and (([string]$_.Name -split '\r\n|\r|\n', 2)[0]) -cin $script:P1Known } |
            ForEach-Object { ([string]$_.Name -split '\r\n|\r|\n', 2)[0] }) -join '>'
        $targetRows = @($rows | Where-Object { [string]$_.AutomationId -ceq ('search_item_' + $script:P1Target) }).Count
        Write-P1Log ('  [t+{0}] result list children={1} sections={2} target_rows={3} overlay={4}' -f (Ts), $rows.Count, $sections, $targetRows, $overlay)
        # The full tree is printed once per run; later samples print the one-line summary above.
        if ($overlay -and -not $script:P1DumpFull) { $script:P1DumpFull = $true; Write-P1OverlayTree $Session $overlay }
        & $script:P1OrigSel -Nodes $Nodes -Session $Session -TargetType $TargetType -VerifyGroupCandidate:$VerifyGroupCandidate }
}

# Structural dump of the search popover subtree. Section-header labels (product UI strings) are printed;
# for every other node only class, size and name length are printed. Names are never printed.
function Write-P1OverlayTree($Session, [int64]$Overlay, [int]$MaxNodes = 320, [int]$MaxDepth = 9) {
    $script:P1DumpCount = 0
    $script:P1SkipCount = 0
    $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Overlay)
    if ($null -eq $root) { Write-P1Log '    overlay root unavailable'; return }
    $walker = [Windows.Automation.TreeWalker]::RawViewWalker
    $visit = {
        param($node, [int]$depth)
        if ($script:P1DumpCount -ge $MaxNodes -or $depth -gt $MaxDepth) { return }
        $c = $node.Current
        $class = [string]$c.ClassName
        if ($class -cin @('mmui::XIcon','mmui::XImage','mmui::XBadge')) { $script:P1SkipCount++; return }
        $script:P1DumpCount++
        $name = [string]$c.Name
        $first = ($name -split '\r\n|\r|\n', 2)[0]
        $b = $c.BoundingRectangle
        $aid = [string]$c.AutomationId
        $aidKind = if ($aid -ceq ('search_item_' + $script:P1Target)) { 'aid=search_item_<TARGET>' }
            elseif ($aid -like 'search_item_*') { 'aid=search_item_<other:{0}ch>' -f ($aid.Length - 12) }
            elseif ($aid) { 'aid=<{0}ch:{1}>' -f $aid.Length, ($aid -replace '[^.]', 'x') } else { 'aid=-' }
        $nameInfo = if ($class -ceq 'mmui::XTableCell' -and $depth -le 2) {
            if ($first -cin $script:P1Known) { 'label=' + $first } else { 'label=<other:{0}ch>' -f $first.Length }
        } elseif ($class -ceq 'mmui::XTableCell') {
            # Result row: per-line lengths only, plus whether line 1 is a known section label or the target.
            $lines = @($name -split '\r\n|\r|\n')
            $kind = if ($first -cin $script:P1Known) { 'KNOWN:' + $first } elseif ($first -ceq $script:P1Target) { 'TARGET' } else { 'other' }
            'row lines=[{0}] line1={1} top={2}' -f (($lines | ForEach-Object { $_.Length }) -join ','), $kind, [int]$b.Top
        } else { 'name={0}ch target={1}' -f $first.Length, ($first -ceq $script:P1Target) }
        $patterns = ''
        $p = $null
        if ($node.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $patterns += 'I' }
        if ($node.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$p)) { $patterns += 'V' }
        if ($node.TryGetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $patterns += 'S' }
        if ($node.TryGetCurrentPattern([Windows.Automation.ScrollItemPattern]::Pattern, [ref]$p)) { $patterns += 'R' }
        Write-P1Log ('    {0}{1} {2} {3} {4} size={5}x{6} off={7} pat={8}' -f (' ' * ($depth * 2)), $depth, ($c.ControlType.ProgrammaticName -replace 'ControlType.', ''), $class, $nameInfo, [int]$b.Width, [int]$b.Height, $c.IsOffscreen, $patterns)
        Write-P1Log ('      {0}' -f $aidKind)
        $child = $walker.GetFirstChild($node)
        while ($null -ne $child) {
            if ($script:P1DumpCount -ge $MaxNodes) { break }
            & $visit $child ($depth + 1)
            $child = $walker.GetNextSibling($child)
        }
    }
    & $visit $root 0
    Write-P1Log ('    dump: nodes={0} skipped_icons={1}' -f $script:P1DumpCount, $script:P1SkipCount)
}

function Save-P1ClipboardText {
    # ContainsText reports "no text" while another window has the clipboard open (several listeners open it for
    # seconds on this machine): retry before believing it, otherwise the user's text is not saved and not restored.
    $script:P1Clip = $null
    for ($i = 0; $i -lt 50 -and $null -eq $script:P1Clip; $i++) {
        $has = $false
        try { $has = [Windows.Forms.Clipboard]::ContainsText() } catch {}
        if ($has) { try { $script:P1Clip = [Windows.Forms.Clipboard]::GetText() } catch {} }
        if ($null -eq $script:P1Clip) { Start-Sleep -Milliseconds 100 }
    }
    return [pscustomobject]@{ seq = [P1.Native]::GetClipboardSequenceNumber(); had_text = ($null -ne $script:P1Clip) }
}
function Restore-P1ClipboardText($ExpectedSource) {
    if ($script:P1ClipHeld) { [void][P1.Native]::CloseClipboard(); $script:P1ClipHeld = $false; Write-P1Log '  clipboard: released by the probe (a fault left it open)' }
    if ($null -eq $script:P1Clip) { Write-P1Log '  clipboard: had no text before the run; nothing restored (this run did not save it, or there was no text before the run)'; return }
    # The clipboard stays busy for seconds at times, and a read right after a write can miss: write, confirm by
    # read-back, and try again for up to 60 s. Give up only with a clear message.
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.ElapsedMilliseconds -lt 60000) {
        try {
            if ($ExpectedSource -and -not (Test-WeixinSendClipboardSource $ExpectedSource)) { return }
            [Windows.Forms.Clipboard]::SetText($script:P1Clip)
            for ($r = 0; $r -lt 20; $r++) {
                $back = $null
                try { $back = [Windows.Forms.Clipboard]::GetText() } catch {}
                if ($back -ceq $script:P1Clip) { Write-P1Log ('  clipboard restored (text, in-memory copy, read back after {0} ms) seq={1}' -f $clock.ElapsedMilliseconds, [P1.Native]::GetClipboardSequenceNumber()); return }
                Start-Sleep -Milliseconds 100
            }
        } catch {}
        Start-Sleep -Milliseconds 250
    }
    Write-P1Log '  clipboard restore FAILED after 60 s: the text that was on the clipboard before the run could not be put back'
}

# Timing/foreground evidence for the native-search opening phase.
function Install-P1SearchWrappers {
    $script:P1OrigOverlay = ${function:Get-WeixinSearchOverlayHwnd}
    $script:P1OrigEdit = ${function:Get-WeixinNativeSearchEdit}
    $script:P1OrigActivation = ${function:Invoke-WeixinActivation}
    function script:Invoke-WeixinActivation {
        $t0 = Ts
        $r = & $script:P1OrigActivation @args
        Write-P1Log ('  [t+{0}] activation result={1} ms={2} fg={3}' -f (Ts), $r, ((Ts) - $t0), [P1.Native]::GetForegroundWindow().ToInt64())
        return $r
    }
    function script:Get-WeixinSearchOverlayHwnd {
        $t0 = Ts
        $r = & $script:P1OrigOverlay
        $fgNow = [P1.Native]::GetForegroundWindow().ToInt64()
        Write-P1Log ('  [t+{0}] overlay poll result={1} ms={2} fg={3} fg_is_main={4}' -f (Ts), $r, ((Ts) - $t0), $fgNow, ($fgNow -eq $script:P1Main))
        return $r
    }
    function script:Get-WeixinNativeSearchEdit($Session) {
        $t0 = Ts
        $r = & $script:P1OrigEdit $Session
        $fg = [P1.Native]::GetForegroundWindow().ToInt64()
        $focusInfo = 'none'
        try { $f = [Windows.Automation.AutomationElement]::FocusedElement; if ($f) { $focusInfo = ('{0}/{1}/pid={2}/kf={3}' -f $f.Current.ClassName, $f.Current.ControlType.ProgrammaticName, $f.Current.ProcessId, $f.Current.HasKeyboardFocus) } } catch { $focusInfo = 'error:' + $_.Exception.Message }
        Write-P1Log ('  [t+{0}] search edit found={1} ms={2} fg_is_main={3} focused={4}' -f (Ts), ($null -ne $r), ((Ts) - $t0), ($fg -eq $Session.Handle), $focusInfo)
        return $r
    }
}

# Timing evidence around the production send helpers (called by the sealed send body).
function Install-P1SendWrappers {
    $script:P1OrigComposer = ${function:Get-WeixinSendComposer}
    $script:P1OrigPoint = ${function:Find-WeixinSendComposerPoint}
    $script:P1OrigBottom = ${function:Get-WeixinSendBottom}
    $script:P1OrigPaste = ${function:Send-WeixinComposerPaste}
    $script:P1OrigPasteKey = ${function:Send-WeixinComposerPasteKey}
    $script:P1OrigWaitClipboard = ${function:Wait-WeixinSendClipboardText}
    $script:P1OrigWaitComposer = ${function:Wait-WeixinSendComposerText}
    $script:P1OrigClearClipboard = ${function:Clear-WeixinSendClipboardSource}
    $script:P1OwnedClipboardSource = $null
    function script:Send-WeixinComposerPaste($Session, $Composer, [string]$MessageText, $Draft) {
        Assert-P1NoForeignInput
        # Reproduce loss on the WM_CHAR recovery path when partial_text is selected.
        if ($script:P1FaultTextBefore) { return $false }
        return (& $script:P1OrigPaste $Session $Composer $MessageText $Draft)
    }
    function script:Clear-WeixinSendClipboardSource($Source) {
        # The standalone input probe saved a previous clipboard. Restore it while the probe's generation
        # is still identifiable, before production releases it. Do not adopt a newer owner's clipboard.
        try {
            if ($null -ne $script:P1Clip) { Restore-P1ClipboardText $Source }
        } finally {
            $released = & $script:P1OrigClearClipboard $Source
        }
        return $released
    }
    function script:Send-WeixinComposerPasteKey($Session) {
        Assert-P1NoForeignInput
        $sent = & $script:P1OrigPasteKey $Session
        Initialize-P1OwnInput
        return $sent
    }
    function script:Wait-WeixinSendClipboardText($Source, [string]$MessageText) {
        $script:P1OwnedClipboardSource = $Source
        try {
            if ($script:P1FaultChordBefore) {
                $null = & $script:P1FaultChordBefore @('CTRL','V')
                $script:P1OwnedClipboardSource = Get-WeixinSendClipboardSource
            }
            return (& $script:P1OrigWaitClipboard $Source $MessageText)
        } finally {
            if ($script:P1FaultChordAfter) { $null = & $script:P1FaultChordAfter @('CTRL','V') }
        }
    }
    function script:Wait-WeixinSendComposerText($Session, $Composer, [string]$MessageText, $PasteSource) {
        $r = & $script:P1OrigWaitComposer $Session $Composer $MessageText $PasteSource
        if ($PasteSource -and $script:P1FaultTextAfter) { $null = & $script:P1FaultTextAfter $MessageText }
        return $r
    }
    function script:Get-WeixinSendComposer($Session) {
        $r = & $script:P1OrigComposer $Session
        Write-P1Log ('  [t+{0}] read composer id={1} focused={2} text_len={3}' -f (Ts), $r.Id, $r.Focused, $r.Text.Length)
        return $r
    }
    function script:Find-WeixinSendComposerPoint($Session, $Composer, $NativeView) {
        $t0 = Ts
        $r = & $script:P1OrigPoint $Session $Composer $NativeView
        Write-P1Log ('  [t+{0}] vision click point ({1},{2}) ms={3}' -f (Ts), $r.ScreenX, $r.ScreenY, ((Ts) - $t0))
        return $r
    }
    function script:Get-WeixinSendBottom($Session, [switch]$WaitForReceipt) {
        $t0 = Ts
        $r = & $script:P1OrigBottom $Session -WaitForReceipt:$WaitForReceipt
        Write-P1Log ('  [t+{0}] send bottom at_bottom={1} rows={2} ms={3}' -f (Ts), $r.at_bottom, @($r.rows).Count, ((Ts) - $t0))
        return $r
    }
}

# Build the input-only copy of the production send driver IN MEMORY. The commit step (Enter) is removed;
# everything else is the production text. Returns @{ Functions=<text>; Main=<text>; OriginalHash=<sha256> }.
function New-P1SealedSend([Parameter(Mandatory)][string]$DriverFile) {
    $raw = [IO.File]::ReadAllText($DriverFile, [Text.Encoding]::UTF8).TrimStart([char]0xFEFF)
    $nl = if ($raw.Contains("`r`n")) { "`r`n" } else { "`n" }
    $mainMarker = "Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WeixinCli.MessageSend' -Body {"
    $i = $raw.IndexOf($mainMarker, [StringComparison]::Ordinal)
    if ($i -lt 0) { throw 'message-send.ps1 layout changed: main marker not found' }
    $head = $raw.Substring(0, $i)
    $j = $head.LastIndexOf('. (Join-Path $PSScriptRoot', [StringComparison]::Ordinal)
    if ($j -lt 0) { throw 'message-send.ps1 layout changed: include line not found' }
    $k = $head.IndexOf("`n", $j)
    $funcs = $head.Substring($k + 1)
    $main = $raw.Substring($i)
    $commit = 'Send-WeixinPostMessageKey -Hwnd $session.Handle -Vk 0x0D -ScanCode 0x1C'
    $c = $main.IndexOf($commit, [StringComparison]::Ordinal)
    if ($c -lt 0) { throw 'message-send.ps1 layout changed: commit call not found' }
    $t = $main.LastIndexOf('    try {', $c, [StringComparison]::Ordinal)
    if ($t -lt 0) { throw 'message-send.ps1 layout changed: commit try block not found' }
    $e = $main.LastIndexOf("Throw-DriverError 'EXECUTION_UNKNOWN'", [StringComparison]::Ordinal)
    if ($e -lt 0 -or $e -lt $c) { throw 'message-send.ps1 layout changed: final unknown guard not found' }
    $lineEnd = $main.IndexOf("`n", $e)
    if ($lineEnd -lt 0) { $lineEnd = $main.Length - 1 }
    # The marker file (%TEMP%) proves from the outside that the stop was actually reached, also when the
    # sealed driver runs as a real provider child process (Runtime entry probe).
    $stop = '    # INPUT-ONLY PROBE: the commit step is removed here. Nothing is ever submitted.' + $nl +
        '    Release-WeixinSendClipboard $draft.Clipboard' + $nl +
        '    $script:P1Session = $session' + $nl +
        '    $script:P1Composer = $composer' + $nl +
        '    [IO.File]::WriteAllText((Join-Path $env:TEMP ''aid-weixin-p1-hardstop.txt''), (''before_enter text_len={0}'' -f $text.Length))' + $nl +
        '    return @{ hard_stop = ''before_enter''; target = $session.Title; text_len = $text.Length }' + $nl
    $sealedMain = $main.Substring(0, $t) + $stop + $main.Substring($lineEnd)
    foreach ($part in @(@{ Name = 'functions'; Text = $funcs }, @{ Name = 'main'; Text = $sealedMain })) {
        foreach ($forbidden in @('Send-WeixinPostMessageKey', 'EXECUTION_UNKNOWN')) {
            if ($part.Text.Contains($forbidden)) { throw ('sealed send body ({0}) still contains: {1}' -f $part.Name, $forbidden) }
        }
        if ($part.Text -match '(?i)-Vk\s+(0x0?D|13)\b') { throw ('sealed send body ({0}) still contains an Enter key call' -f $part.Name) }
    }
    if ($funcs.Contains('Invoke-DriverMain')) { throw 'sealed send functions part contains the driver entry' }
    if ($sealedMain.Contains('0x0D')) { throw 'sealed send body still contains: 0x0D' }
    return @{ Functions = $funcs; Main = $sealedMain; OriginalHash = (Get-FileHash -Algorithm SHA256 -Path $DriverFile).Hash.ToLower() }
}
# Returns and deletes the marker the sealed stop wrote, or $null when the stop was not reached.
function Read-P1HardStopMarker {
    $path = Join-Path $env:TEMP 'aid-weixin-p1-hardstop.txt'
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try { return [IO.File]::ReadAllText($path).Trim() } finally { Remove-Item -LiteralPath $path -ErrorAction SilentlyContinue }
}

# Remove only the draft this probe wrote: same composer, text must be a prefix of the probe text.
# The probe text must be printable ASCII, so one Backspace removes exactly one character. The draft is
# re-read every 8 deletions; anything unexpected (user typing, composer change) stops the clearing.
# -QueryFragment: the draft is accepted when it is a proper fragment of the text instead (a search query
# character that the candidate-search flow leaked into the composer); the query must be BMP characters.
function Clear-P1OwnDraft($Session, [string]$ComposerId, [string]$ProbeText, [switch]$QueryFragment) {
    if ($QueryFragment) { $owned = { param([string]$t) $t.Length -lt $ProbeText.Length -and $ProbeText.Contains($t) } }
    else {
        if ($ProbeText -notmatch '^[\x20-\x7E]+$') { return 'STOP probe text is not printable ASCII' }
        $owned = { param([string]$t) $ProbeText.StartsWith($t, [StringComparison]::Ordinal) }
    }
    $guard = { [WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $Session.Handle }
    for ($attempt = 0; $attempt -lt 3; $attempt++) {
        $cur = Get-WeixinSendComposer $Session
        if ($cur.Id -cne $ComposerId) { return 'STOP composer changed' }
        if ($cur.Text.Length -eq 0) { return 'CLEARED' }
        if (-not (& $owned $cur.Text)) { return ('STOP unexpected draft len=' + $cur.Text.Length) }
        if (-not $cur.Focused) { return 'STOP composer not focused' }
        if (-not (& $guard)) { return 'STOP foreground lost while clearing' }
        # Caret to the end first, so backspaces remove exactly the characters in front of it.
        [WeixinProbeWin32]::keybd_event(0x23, 0, 0, [IntPtr]::Zero)
        Start-Sleep -Milliseconds 12
        [WeixinProbeWin32]::keybd_event(0x23, 0, 2, [IntPtr]::Zero)
        Start-Sleep -Milliseconds 40
        $remaining = $cur.Text.Length
        while ($remaining -gt 0) {
            $batch = [Math]::Min(8, $remaining)
            for ($n = 0; $n -lt $batch; $n++) {
                if (-not (& $guard)) { return 'STOP foreground lost while clearing' }
                [WeixinProbeWin32]::keybd_event(0x08, 0, 0, [IntPtr]::Zero)
                Start-Sleep -Milliseconds 12
                [WeixinProbeWin32]::keybd_event(0x08, 0, 2, [IntPtr]::Zero)
                Start-Sleep -Milliseconds 18
            }
            $check = Get-WeixinSendComposer $Session
            if ($check.Id -cne $ComposerId) { return 'STOP composer changed while clearing' }
            # Same composer and still the focused one: a click into another text box of the same window must stop this.
            if ($check.Id -cne $ComposerId -or -not $check.Focused -or $check.Text.Length -ne ($remaining - $batch) -or
                -not (& $owned $check.Text)) {
                return ('STOP draft changed while clearing len={0} focused={1}' -f $check.Text.Length, $check.Focused)
            }
            $remaining = $check.Text.Length
        }
        Start-Sleep -Milliseconds 150
    }
    return 'STOP draft not empty after 3 attempts'
}

# Bring back the window that was in front before a run (same AttachThreadInput approach as the driver's
# activation). Returns $true when that window is the foreground window again.
# -OwnedProcessNames: when given, restore only while the foreground still belongs to one of these processes
# (the application a run activated). If the user has moved on to another application, the foreground is theirs.
function Restore-P1Foreground([int64]$Hwnd, [string[]]$OwnedProcessNames = @()) {
    if ($Hwnd -le 0 -or -not [WeixinProbeWin32]::IsWindow([IntPtr]$Hwnd)) { return $false }
    $now = [WeixinProbeWin32]::GetForegroundWindow()
    if ($OwnedProcessNames.Count -gt 0 -and $now.ToInt64() -ne $Hwnd) {
        $nowProcessId = [uint32]0
        [void][WeixinProbeWin32]::GetWindowThreadProcessId($now, [ref]$nowProcessId)
        $nowName = ''
        try { $nowName = (Get-Process -Id $nowProcessId -ErrorAction Stop).ProcessName } catch {}
        if ($OwnedProcessNames -cnotcontains $nowName) { return 'LEFT (foreground moved on to another application)' }
    }
    if ([WeixinProbeWin32]::IsIconic([IntPtr]$Hwnd)) { [void][WeixinProbeWin32]::ShowWindow([IntPtr]$Hwnd, 9) }
    $settled = $false
    for ($attempt = 0; $attempt -lt 4 -and -not $settled; $attempt++) {
        $attached = @()
        $current = [uint32][WeixinProbeWin32]::GetCurrentThreadId()
        $targetPid = [uint32]0
        $target = [WeixinProbeWin32]::GetWindowThreadProcessId([IntPtr]$Hwnd, [ref]$targetPid)
        $foregroundPid = [uint32]0
        $foreground = [WeixinProbeWin32]::GetWindowThreadProcessId([WeixinProbeWin32]::GetForegroundWindow(), [ref]$foregroundPid)
        try {
            foreach ($thread in @($foreground, $target)) {
                if ($thread -and $thread -ne $current -and $attached -notcontains $thread -and
                    [WeixinProbeWin32]::AttachThreadInput($current, $thread, $true)) { $attached += $thread }
            }
            [void][WeixinProbeWin32]::BringWindowToTop([IntPtr]$Hwnd)
            [void][WeixinProbeWin32]::SetActiveWindow([IntPtr]$Hwnd)
            [void][WeixinProbeWin32]::SetForegroundWindow([IntPtr]$Hwnd)
        } finally {
            [array]::Reverse($attached)
            foreach ($thread in $attached) { [void][WeixinProbeWin32]::AttachThreadInput($current, $thread, $false) }
        }
        # WeChat re-activates its own window shortly after its last interaction (a closing panel, a key it was
        # still processing), so an immediate check can pass and still be undone. Count only a settled result.
        Start-Sleep -Milliseconds 800
        $settled = ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $Hwnd)
    }
    return $settled
}

# ---- fault injection and the receiver fixture (probe only) ----
# 'partial_text' hands production a text shorter by $DropLast characters (some WM_CHAR posts are missing).
# 'partial_unicode' withholds the last character of the target name (a Unicode key event that goes missing). It only
#   reaches production on the key fallback of the search word.
# 'setvalue_silent', 'setvalue_wrong' and 'setvalue_throws' act on ValuePattern.SetValue, the preferred way to write the
#   search word: it reports success but writes nothing (production must fall back to keys), it writes $DropLast
#   characters less (production must report the mismatch and send no key), or it throws (production must fall back).
# 'fallback_partial' is 'setvalue_silent' plus 'partial_unicode': the key fallback gets a missing last character.
# 'clipboard_held_input' keeps the clipboard open for 1500 ms around the SetValue call (the search word does not use
#   the clipboard).
# The clipboard ownership and busy faults also run before validating the composer clipboard.
function Set-P1Fault([ValidateSet('none','partial_text','partial_unicode','setvalue_silent','setvalue_wrong','setvalue_throws','fallback_partial','clipboard_hijack','clipboard_held','clipboard_held_input')][string]$Name = 'none', [int]$DropLast = 1) {
    $script:P1FaultTextBefore = $null; $script:P1FaultChordBefore = $null; $script:P1FaultChordAfter = $null
    $script:P1FaultUnicodeBefore = $null; $script:P1FaultSetValue = $null; $script:P1DropLast = $DropLast; $script:P1ClipHeld = $false
    $silent = { param($Edit,[string]$Text)
        Write-P1Log ('  [t+{0}] FAULT setvalue_silent: SetValue reports success and writes nothing' -f (Ts)); return $true }
    $unicode = { param([char]$c) $script:P1UnicodeDropSeen++
        if ($script:P1UnicodeDropSeen -eq $script:P1Target.Length) {
            Write-P1Log ('  [t+{0}] FAULT partial_unicode: character {1} of {2} is not delivered' -f (Ts), $script:P1UnicodeDropSeen, $script:P1Target.Length); return $false }
        return $true }
    switch ($Name) {
        'partial_text' { $script:P1FaultTextBefore = { param([string]$Text) $cut = $Text.Substring(0, $Text.Length - $script:P1DropLast)
            Write-P1Log ('  [t+{0}] FAULT partial_text: production receives {1} of {2} characters' -f (Ts), $cut.Length, $Text.Length); $cut } }
        'partial_unicode' { $script:P1UnicodeDropSeen = 0; $script:P1FaultUnicodeBefore = $unicode }
        'fallback_partial' { $script:P1UnicodeDropSeen = 0; $script:P1FaultUnicodeBefore = $unicode; $script:P1FaultSetValue = $silent }
        'setvalue_silent' { $script:P1FaultSetValue = $silent }
        'setvalue_wrong' { $script:P1FaultSetValue = { param($Edit,[string]$Text) $cut = $Text.Substring(0, $Text.Length - $script:P1DropLast)
            $r = & $script:P1OrigSetValue $Edit $cut
            Write-P1Log ('  [t+{0}] FAULT setvalue_wrong: {1} of {2} characters are written' -f (Ts), $cut.Length, $Text.Length); return $r } }
        'setvalue_throws' { $script:P1FaultSetValue = { param($Edit,[string]$Text)
            Write-P1Log ('  [t+{0}] FAULT setvalue_throws: SetValue throws' -f (Ts)); throw 'probe fault: SetValue failed' } }
        'clipboard_held_input' {
            # A real window handle is needed for a hold that blocks other processes (OpenClipboard(NULL) blocks nobody).
            if (-not $script:P1HoldForm) { $script:P1HoldForm = New-Object System.Windows.Forms.Form; $null = $script:P1HoldForm.Handle }
            $script:P1FaultSetValue = { param($Edit,[string]$Text)
                # Business source: a remote desktop client, input method or clipboard manager holds the clipboard open
                # while the search word is being entered.
                $script:P1ClipHeld = [P1.Native]::OpenClipboard($script:P1HoldForm.Handle)
                Write-P1Log ('  [t+{0}] FAULT clipboard_held_input: clipboard open by the probe with a window handle={1}' -f (Ts), $script:P1ClipHeld)
                try { $r = & $script:P1OrigSetValue $Edit $Text; Start-Sleep -Milliseconds 1500; return $r }
                finally { [void][P1.Native]::CloseClipboard(); $script:P1ClipHeld = $false
                    Write-P1Log ('  [t+{0}] FAULT clipboard_held_input: clipboard released 1500 ms after SetValue' -f (Ts)) } } }
        'clipboard_hijack' { $script:P1FaultChordBefore = { param($Keys) if (($Keys -join '+') -ceq 'CTRL+V') {
            # Business source: another application (clipboard manager, sync tool, the user) puts its own text
            # on the clipboard between our SetText and the Ctrl+V.
            [Windows.Forms.Clipboard]::SetText('P1-HIJACK'); Write-P1Log ('  [t+{0}] FAULT clipboard_hijack: clipboard replaced before Ctrl+V' -f (Ts)) } } }
        'clipboard_held' {
            # OpenClipboard(NULL) blocks nobody: a reader process opened the clipboard and read the text 49/49
            # while such a hold was active (clipboard-hold-matrix.ps1). The hold needs a real window handle, so it
            # uses a never shown window of this process.
            if (-not $script:P1HoldForm) { $script:P1HoldForm = New-Object System.Windows.Forms.Form; $null = $script:P1HoldForm.Handle }
            $script:P1FaultChordBefore = { param($Keys) if (($Keys -join '+') -ceq 'CTRL+V') {
                # Business source: another application holds the clipboard open across our paste.
                $script:P1ClipHeld = [P1.Native]::OpenClipboard($script:P1HoldForm.Handle)
                Write-P1Log ('  [t+{0}] FAULT clipboard_held: clipboard open by the probe with a window handle={1}' -f (Ts), $script:P1ClipHeld) } }
            $script:P1FaultChordAfter = { param($Keys) if (($Keys -join '+') -ceq 'CTRL+V' -and $script:P1ClipHeld) {
                Start-Sleep -Milliseconds 1500; [void][P1.Native]::CloseClipboard(); $script:P1ClipHeld = $false
                Write-P1Log ('  [t+{0}] FAULT clipboard_held: clipboard released 1500 ms after Ctrl+V' -f (Ts)) } } }
    }
}

# Focus-steal faults: the receiver fixture's thief window takes the foreground at one production step.
# 'after_char_1' steals right after the first Unicode key character was posted (before production's guard of the next one);
# 'around_char_2' steals after production's guard accepted the second character and before it is posted (the race
# a per-character guard cannot close). Both act on the key path: since the second Phase 2 round the search word
# is written through ValuePattern.SetValue, so a probe pairs them with the fault 'setvalue_silent'.
function Set-P1FocusStealFault($Receiver, [ValidateSet('before_chord_ctrl_f','after_overlay_click','after_main_click','after_text','after_char_1','around_char_2')][string]$Moment) {
    $script:P1Receiver = $Receiver; $script:P1FaultFired = $false
    $script:P1FaultCharAfter = $null; $script:P1FaultCharAround = $null
    $script:P1Steal = { param([string]$Label)
        if ($script:P1FaultFired) { return }
        $script:P1FaultFired = $true; Invoke-P1FocusSteal $script:P1Receiver $Label }
    $hooks = @{
        before_chord_ctrl_f = @{ ChordBefore = { param($Keys) if ((($Keys -join '+') -ceq 'CTRL+F') -and -not $script:P1FaultFired) { & $script:P1Steal 'before Ctrl+F' } } }
        after_overlay_click = @{ ClickAfter = { param([int64]$Hwnd) if (($Hwnd -ne $script:P1Main) -and -not $script:P1FaultFired) { & $script:P1Steal 'after the candidate click' } } }
        after_main_click = @{ ClickAfter = { param([int64]$Hwnd) if (($Hwnd -eq $script:P1Main) -and -not $script:P1FaultFired) { & $script:P1Steal ('after the click on the main window (' + $script:P1ClickLabel + ')') } } }
        after_text = @{ TextAfter = { param([string]$Text) if (-not $script:P1FaultFired) { & $script:P1Steal 'after the text, before the check that follows' } } }
        after_char_1 = @{ CharAfter = { param([int]$Index) if (($Index -eq 0) -and -not $script:P1FaultFired) { & $script:P1Steal 'after character 1 was posted' } } }
        around_char_2 = @{ CharAround = { param([int]$Index) if (($Index -eq 1) -and -not $script:P1FaultFired) { & $script:P1Steal 'after the guard of character 2, before it is posted' } } }
    }
    $hook = $hooks[$Moment]
    if ($hook.ContainsKey('ChordBefore')) { $script:P1FaultChordBefore = $hook.ChordBefore }
    if ($hook.ContainsKey('ClickAfter')) { $script:P1FaultClickAfter = $hook.ClickAfter }
    if ($hook.ContainsKey('TextAfter')) { $script:P1FaultTextAfter = $hook.TextAfter }
    if ($hook.ContainsKey('CharAfter')) { $script:P1FaultCharAfter = $hook.CharAfter }
    if ($hook.ContainsKey('CharAround')) { $script:P1FaultCharAround = $hook.CharAround }
}
# The error Invoke-DriverMain would emit for a message thrown inside the driver body (same mapping as _common.ps1).
function Convert-P1ToDriverResult([string]$Message) {
    if ($Message -eq 'P1_USER_ACTIVE') { return 'ABORTED|input from outside the probe (the user may be operating)' }
    if ($Message -match '^WXDRIVE\|([A-Z_]+)\|([\s\S]*)$') { return ('{0}|{1}' -f $Matches[1], $Matches[2]) }
    if ($Message -match 'DPI_AWARENESS_FAILED') { return 'INTERNAL_ERROR|DPI_AWARENESS_FAILED' }
    return ('INTERNAL_ERROR|{0}{1}' -f (P1Str @(0x9A71,0x52A8,0x5185,0x90E8,0x9519,0x8BEF,0xFF1A)), $Message)
}
# Search box state in the main window: count and, per box, text length, focus and bounds (no content).
function Get-P1SearchEditState([int64]$MainHwnd) {
    $edits = @(Get-WeixinNativeElements $MainHwnd ([Windows.Automation.AutomationElement]::ClassNameProperty) 'mmui::XValidatorTextEdit')
    if ($edits.Count -eq 0) { return 'count=0' }
    $parts = foreach ($e in $edits) {
        $c = $e.Current; $v = $null; $len = -1
        if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)) { $len = ([string]$v.Current.Value).Length }
        'len={0} focus={1} off={2} bounds=({3},{4})-({5},{6})' -f $len, $c.HasKeyboardFocus, $c.IsOffscreen, [int]$c.BoundingRectangle.Left, [int]$c.BoundingRectangle.Top, [int]$c.BoundingRectangle.Right, [int]$c.BoundingRectangle.Bottom
    }
    'count=' + $edits.Count + ' ' + ($parts -join '; ')
}
function Invoke-P1FocusSteal($Receiver, [string]$Label) {
    Send-P1ReceiverCommand $Receiver.A 0x8004   # STEAL_B
    for ($i = 0; $i -lt 40 -and [P1.Native]::GetForegroundWindow().ToInt64() -ne $Receiver.B; $i++) { Start-Sleep -Milliseconds 100 }
    Write-P1Log ('  [t+{0}] FAULT focus steal ({1}): thief window is foreground={2}' -f (Ts), $Label, ([P1.Native]::GetForegroundWindow().ToInt64() -eq $Receiver.B))
}

function Read-P1SharedText([string]$Path) {
    $fs = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try { $sr = New-Object IO.StreamReader($fs); try { return $sr.ReadToEnd() } finally { $sr.Dispose() } } finally { $fs.Dispose() }
}
# The receiver fixture (fixtures/key-receiver.ps1) as an independent third-party window: it takes the
# foreground on command and logs every keyboard message it processes.
function Start-P1Receiver([string]$Script, [string]$WorkDir) {
    $log = Join-Path $WorkDir 'receiver.jsonl'; $ready = Join-Path $WorkDir 'receiver.ready.json'
    foreach ($f in @($log, $ready)) { if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f } }
    $line = '-NoProfile -STA -ExecutionPolicy Bypass -File "{0}" -LogPath "{1}" -ReadyFile "{2}" -EventName Local\AidWeixinP1.Receiver.{3}' -f $Script, $log, $ready, [Guid]::NewGuid().ToString('N')
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $line -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 80 -and -not (Test-Path -LiteralPath $ready); $i++) { Start-Sleep -Milliseconds 250 }
    if (-not (Test-Path -LiteralPath $ready)) { try { $proc.Kill() } catch {}; throw 'receiver fixture did not start' }
    try { $info = [IO.File]::ReadAllText($ready) | ConvertFrom-Json }
    catch { try { $proc.Kill() } catch {}; throw 'receiver fixture ready file is unreadable' }
    # Remembered so a harness can stop it from its finally block, whatever went wrong in between.
    $script:P1LastReceiver = @{ Process = $proc; Log = $log; A = [int64]$info.a_form; B = [int64]$info.b_form }
    return $script:P1LastReceiver
}
function Send-P1ReceiverCommand([int64]$HwndA, [int]$Msg) { [void][P1.Native]::PostMessage([IntPtr]$HwndA, [uint32]$Msg, [IntPtr]::Zero, [IntPtr]::Zero) }
function Stop-P1Receiver($Receiver) {
    if ($null -eq $Receiver) { return }
    Send-P1ReceiverCommand $Receiver.A 0x8008   # QUIT
    if (-not $Receiver.Process.WaitForExit(5000)) { try { $Receiver.Process.Kill() } catch {} }
}
# Keyboard messages the receiver processed since log line $After, counted per window role.
function Get-P1ReceiverKeySummary($Receiver, [int]$After = 0) {
    $records = @((Read-P1SharedText $Receiver.Log) -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -Skip $After |
        ForEach-Object { try { $_ | ConvertFrom-Json } catch {} })
    $keys = @($records | Where-Object { $_ -and $_.PSObject.Properties['msg'] })
    $roles = ($keys | Group-Object role | ForEach-Object { '{0}=msg:{1}' -f $_.Name, (($_.Group | ForEach-Object { '0x{0:X}' -f [int]$_.msg } | Sort-Object -Unique) -join ',') }) -join ' '
    return @{ Lines = $After + $records.Count; Text = ('key_messages={0} {1}' -f $keys.Count, $roles) }
}

function Get-P1WeixinWindowClasses([int]$ProcessId) {
    $classes = foreach ($w in @(Get-VisibleWindowList)) {
        $id = Get-WindowIdentityByHwnd ([int64]$w.Hwnd)
        if ($null -ne $id -and $id.ProcessId -eq $ProcessId) { [string]$id.ClassName }
    }
    return @($classes | Sort-Object -Unique)
}
# True while a WeChat window (any of its top-level windows) is the foreground window.
function Test-P1ForegroundIsWeixin {
    $id = Get-WindowIdentityByHwnd ([P1.Native]::GetForegroundWindow().ToInt64())
    return ($null -ne $id -and $id.ProcessId -eq $script:P1Pid)
}
# The production click point on the search box, with the production two-column layout check in front of it:
# on another layout or DPI the fixed point could fall into the session list.
function Invoke-P1SearchBoxClick([int64]$MainHwnd) {
    Assert-WeixinTwoColumnLayout $MainHwnd
    $rect = New-Object WeixinProbeWin32+RECT
    [void][WeixinProbeWin32]::GetWindowRect([IntPtr]$MainHwnd, [ref]$rect)
    Send-WeixinPostMessageClick -Hwnd $MainHwnd -ScreenX ($rect.Left + 335) -ScreenY ($rect.Top + 110)
}
function Send-P1PostMessageRightClick([int64]$Hwnd, [int]$ScreenX, [int]$ScreenY) {
    # Same cursor-independent delivery as the production click helper, with the right button.
    $pt = New-Object WeixinProbeWin32+POINT
    $pt.X = $ScreenX; $pt.Y = $ScreenY
    if (-not [WeixinProbeWin32]::ScreenToClient([IntPtr]$Hwnd, [ref]$pt)) { throw 'SCREEN_TO_CLIENT_FAILED' }
    $lp = [IntPtr](($pt.Y -shl 16) -bor ($pt.X -band 0xFFFF))
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0200, [IntPtr]::Zero, $lp)  # WM_MOUSEMOVE
    Start-Sleep -Milliseconds 60
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0204, [IntPtr]2, $lp)       # WM_RBUTTONDOWN
    Start-Sleep -Milliseconds 60
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0205, [IntPtr]::Zero, $lp)  # WM_RBUTTONUP
}
