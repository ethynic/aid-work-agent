# wecom_message_send：双点缓存、标题复制、本地库终态核验由 TS 承担。UTF-8 BOM。
param(
    [Parameter(Mandatory)][string]$TargetName,
    [string]$Subtitle = '',
    [string]$Section = '',
    [switch]$AllowPlainWechatTitle,
    [string]$SessionPython,
    [int]$SessionPid,
    [string]$SessionScope,
    [string]$SessionDigest,
    [switch]$RequireSessionId,
    [switch]$StableGroup,
    [Parameter(Mandatory)][string]$Text,
    [Parameter(Mandatory)][string]$SelfName,
    [Parameter(Mandatory)][string]$ArtifactDir,
    [switch]$SelfConversation,
    [string]$CurrentChatState,
    [string]$MentionPython,
    [string]$MentionMembersBase64,
    # 仅供隔离环境中的模拟会话使用。常规 CLI 调用不传此开关。
    [switch]$CaptureComposerFailure
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$driverDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $driverDir '_common.ps1')
. (Join-Path $driverDir '_send-points.ps1')
if ($MentionMembersBase64) { . (Join-Path $driverDir '_mention-composer.ps1') }
if (-not (Test-Path -LiteralPath $ArtifactDir)) { New-Item -ItemType Directory -Path $ArtifactDir -Force | Out-Null }
$script:DriverLogPath = Join-Path $ArtifactDir 'driver-log.txt'
function Write-DriverLog([string]$Msg) {
    Add-Content -LiteralPath $script:DriverLogPath -Encoding UTF8 -Value ('[' + [DateTime]::UtcNow.ToString('o') + '] ' + $Msg)
}

function Write-WeComTextSendTrace($Clock, [string]$Phase, $Copy, $Sequence, [switch]$WithFocus) {
    if ($null -ne $Copy) {
        Write-WeComCopyTrace $Clock 'text_send' $Phase $Copy $Sequence -WithFocus:$WithFocus
        return
    }
    try { Write-DriverLog ('text_send phase=' + $Phase + ' elapsed_ms=' + $Clock.ElapsedMilliseconds) } catch {}
}

function Test-WeComMessageTextEqual([string]$Expected, [string]$Actual) {
    # 只归一化 Windows / Qt 换行表示，保留其他字符、大小写和空白。
    return [string]::Equals($Expected.Replace("`r`n", "`n").Replace("`r", "`n"),
        $Actual.Replace("`r`n", "`n").Replace("`r", "`n"), [StringComparison]::Ordinal)
}

function Test-WeComClipboardSource([uint32]$Sequence, [IntPtr]$Owner) {
    $changed = if ([WeComWin32]::GetClipboardOwner() -ne $Owner) { 'clipboard_owner_changed' }
        elseif ([WeComWin32]::GetClipboardSequenceNumber() -ne $Sequence) { 'clipboard_sequence_changed' }
    if ($changed) { try { Write-DriverLog "text_send phase=$changed seq_before=$Sequence" } catch {} }
    return -not $changed
}

function Wait-WeComPasteClipboardText([string]$Expected, [uint32]$Sequence, [IntPtr]$Owner, $Clock) {
    # Set-Clipboard 返回后，同一代剪贴板的 Unicode 文本仍可能暂未可读。
    $wait = [Diagnostics.Stopwatch]::StartNew()
    $timeoutMs = 850
    Write-WeComTextSendTrace $Clock 'paste_clipboard_wait'
    do {
        if (-not (Test-WeComClipboardSource $Sequence $Owner)) { $failure = 'paste_clipboard_changed'; break }
        $failure = 'paste_clipboard_unready'
        $actual = $null
        try { $actual = [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText) }
        catch { $failure = 'paste_clipboard_read_failed' }
        if (-not (Test-WeComClipboardSource $Sequence $Owner)) { $failure = 'paste_clipboard_changed'; break }
        if (-not [string]::IsNullOrEmpty($actual)) {
            if (-not (Test-WeComMessageTextEqual $Expected $actual)) { $failure = 'paste_clipboard_mismatch'; break }
            if ($wait.ElapsedMilliseconds -lt $timeoutMs) {
                Write-WeComTextSendTrace $Clock 'paste_clipboard_ready'
                return
            }
        }
        $remaining = $timeoutMs - $wait.ElapsedMilliseconds
        if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(45, $remaining)) }
    } while ($wait.ElapsedMilliseconds -lt $timeoutMs)
    return $failure
}

function Send-WeComComposerText($Main, $Point, $Editor, [string]$Text, $Clock, $Trace, [switch]$Retry) {
    if (-not (Test-WeComTextComposerFocus $Main $Point $Editor)) {
        Write-WeComTextSendTrace $Clock 'paste_focus_lost'
        Throw-DriverError 'UI_CHANGED' '无法确认企业微信前台输入区仍有焦点，未粘贴或发送消息'
    }
    $singleLine = $Text -notmatch '[\p{Cc}\u2028\u2029]'
    $unicodeFirst = $singleLine -and $Text.Length -le 128 -and $Text -notmatch '\p{Cf}'
    if ($singleLine -and ($unicodeFirst -ne $Retry.IsPresent)) {
        $phase = if ($Retry) { 'composer_retry_unicode' } else { 'composer_unicode' }
        Write-WeComTextSendTrace $Clock ($phase + '_begin') $Trace -WithFocus
        if (-not (Test-WeComTextComposerFocus $Main $Point $Editor)) {
            Write-WeComTextSendTrace $Clock ($phase + '_focus_lost') $Trace -WithFocus
            Throw-DriverError 'UI_CHANGED' '无法确认企业微信原输入区仍有焦点，未按 Enter'
        }
        if (-not [WeComForegroundInput]::TypePlainUnicode([IntPtr]$Main.Hwnd, [IntPtr]$Editor.focus, $Text)) {
            Write-WeComTextSendTrace $Clock ($phase + '_not_posted') $Trace -WithFocus
            Throw-DriverError 'UI_CHANGED' '正文的 Unicode 按键未完整投递，未按 Enter'
        }
        Start-Sleep -Milliseconds 500
        Write-WeComTextSendTrace $Clock ($phase + '_posted') $Trace -WithFocus
        return
    }
    # 不立即恢复剪贴板，以免企微异步 paste handler 读到旧内容。
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        try {
            Set-Clipboard -Value $Text
            $pasteSequence = [WeComWin32]::GetClipboardSequenceNumber()
            $pasteOwner = [WeComWin32]::GetClipboardOwner()
            $failure = Wait-WeComPasteClipboardText $Text $pasteSequence $pasteOwner $Clock
        } catch { $failure = 'paste_clipboard_write_failed' }
        if (-not $failure) {
            Write-WeComTextSendTrace $Clock 'paste_begin' $Trace -WithFocus
            if (Test-WeComClipboardSource $pasteSequence $pasteOwner) { break }
            $failure = 'paste_clipboard_changed'
        }
        Write-WeComTextSendTrace $Clock $failure
        if ($attempt -eq 2 -or -not (Test-WeComComposerEmpty $Main $Point $Editor)) {
            Throw-DriverError 'UI_CHANGED' ('无法确认粘贴前的剪贴板正文（' + $failure + '），未粘贴或按 Enter')
        }
        Write-WeComTextSendTrace $Clock 'paste_clipboard_retry'
    }
    if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x56 -Control)) {
        Write-WeComTextSendTrace $Clock 'paste_not_posted' $Trace -WithFocus
        Throw-DriverError 'UI_CHANGED' 'Ctrl+V 未成功投递，未按 Enter'
    }
    Start-Sleep -Milliseconds 500
    if ($attempt -gt 1) { Write-WeComTextSendTrace $Clock 'paste_clipboard_recovered' }
    Write-WeComTextSendTrace $Clock 'paste_posted' $Trace -WithFocus
}

function Confirm-WeComComposerText([int64]$Hwnd, $Main, $Point, $Editor, [string]$Expected, $Clock, $Trace, [int]$Attempt, [switch]$CaptureFailure,
                                   [switch]$ReadDraft, [switch]$RequireRich, [switch]$AllowClipboardChangeRetry) {
    $phase = 'composer_window_changed'
    $copyTrace = $Trace.Clone()
    $copyTrace.attempt = $Attempt
    try {
        if (-not (Test-WeComSearchWindowUnchanged $Main (Get-WeComWindowInfo ([IntPtr]$Hwnd)))) { throw 'window changed' }
        $phase = 'composer_select_not_posted'
        if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x41 -Control -AllowSelection:$ReadDraft)) { throw 'Ctrl+A not posted' }
        Write-WeComTextSendTrace $Clock 'composer_select_posted' $copyTrace -WithFocus
        # 粘贴完成后再取基线。最初写入剪贴板的正文不能充当回读证据。
        $phase = 'composer_clipboard_state_failed'
        $beforeCopy = [WeComWin32]::GetClipboardSequenceNumber()
        $copyTrace.baseline_seq = $beforeCopy
        $phase = 'composer_copy_not_posted'
        Write-WeComTextSendTrace $Clock 'composer_copy_begin' $copyTrace $beforeCopy -WithFocus
        if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x43 -Control -AllowSelection)) { throw 'Ctrl+C not posted' }
        $phase = 'composer_copy_unconfirmed'
        $deadline = [DateTime]::UtcNow.AddMilliseconds(1500)
        Write-WeComTextSendTrace $Clock 'composer_copy_end' $copyTrace -WithFocus
        $seq = $null
        $owner = [IntPtr]::Zero
        while ([DateTime]::UtcNow -lt $deadline) {
            $readingAgain = $null -ne $seq
            if ($readingAgain) {
                $phase = 'composer_copy_focus_lost'
                if (-not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) { throw 'composer focus lost' }
            } else {
                $nextSeq = [WeComWin32]::GetClipboardSequenceNumber()
                if ($nextSeq -eq $beforeCopy) { Start-Sleep -Milliseconds 75; continue }
                if ($null -eq $copyTrace.first_change_observed_ms) {
                    Write-WeComTextSendTrace $Clock 'composer_copy_observed' $copyTrace $nextSeq
                }
                $phase = 'composer_clipboard_changed'
                $owner = [WeComWin32]::GetClipboardOwner()
                $ownerPid = [uint32]0
                if ($owner -eq [IntPtr]::Zero -or
                    [WeComWin32]::GetWindowThreadProcessId($owner, [ref]$ownerPid) -eq 0 -or $ownerPid -ne $Main.Pid) {
                    Write-WeComTextSendTrace $Clock 'clipboard_owner_changed' $copyTrace $nextSeq
                    throw 'clipboard changed'
                }
                $seq = $nextSeq
                if (-not $ReadDraft) {
                    # 同一次正文复制可能分批发布格式。首次读前等原所有者的序号稳定，读后不得跨代。
                    do {
                        Start-Sleep -Milliseconds 40
                        if ([DateTime]::UtcNow -ge $deadline -or [WeComWin32]::GetClipboardOwner() -ne $owner) {
                            throw 'clipboard changed'
                        }
                        $nextSeq = [WeComWin32]::GetClipboardSequenceNumber()
                        if ($nextSeq -eq $seq) { break }
                        $seq = $nextSeq
                    } while ($true)
                    $phase = 'composer_copy_focus_lost'
                    if (-not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) { throw 'composer focus lost' }
                }
            }
            Write-WeComTextSendTrace $Clock 'composer_clipboard_read_begin' $copyTrace $seq
            $phase = 'composer_clipboard_changed'
            if (-not (Test-WeComClipboardSource $seq $owner)) { throw 'clipboard changed' }
            $phase = 'composer_clipboard_read_failed'
            try { $actual = [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText) }
            catch {
                Write-WeComTextSendTrace $Clock $phase $copyTrace
                Start-Sleep -Milliseconds 75
                continue
            }
            $phase = 'composer_clipboard_changed'
            if (-not (Test-WeComClipboardSource $seq $owner)) { throw 'clipboard changed' }
            if ([string]::IsNullOrEmpty($actual)) {
                # Re-read only the generation published by this copy; a first empty Unicode read can be transient.
                Start-Sleep -Milliseconds 75
                continue
            }
            if ($ReadDraft) {
                $rich = $null
                if ($RequireRich) {
                    $phase = 'composer_clipboard_read_failed'
                    $rich = Get-WeComMentionClipboardBytes ([Windows.Forms.Clipboard]::GetDataObject())
                    $phase = 'composer_clipboard_changed'
                    if (-not (Test-WeComClipboardSource $seq $owner)) { throw 'clipboard changed' }
                    if ($null -eq $rich) { Start-Sleep -Milliseconds 75; continue }
                }
                if ($Attempt -gt 1) { Write-WeComTextSendTrace $Clock 'composer_copy_recovered' $copyTrace $seq }
                return @{ Text = $actual; Sequence = $seq; Owner = $owner; Rich = $rich }
            }
            $phase = 'composer_text_mismatch'
            if (-not (Test-WeComMessageTextEqual $Expected $actual) -or
                ($readingAgain -and [DateTime]::UtcNow -ge $deadline)) { throw 'composer mismatch' }
            Write-WeComTextSendTrace $Clock 'composer_text_confirmed' $copyTrace $seq
            return $true
        }
        if ($null -ne $seq) {
            if ($phase -ne 'composer_clipboard_read_failed') { $phase = 'composer_copy_empty' }
            throw 'composer unreadable'
        }
        Write-WeComTextSendTrace $Clock $phase $copyTrace -WithFocus
        if ($CaptureFailure) {
            try {
                if (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection) {
                    Save-WeComCopyFailure ([IntPtr]$Hwnd) $Main $Point $Trace.dpi ($Main.X + $Point.input_x) ($Main.Y + $Point.input_y) ('target-try-' + $Attempt) -Composer
                }
            } catch {}
        }
        if ($ReadDraft) { return $null }
        return $false
    } catch {
        Write-WeComTextSendTrace $Clock $phase $copyTrace -WithFocus
        if ($_.Exception.Message -like 'WECOMDRIVE|*') { throw }
        if ($AllowClipboardChangeRetry -and $phase -in @('composer_clipboard_changed','composer_clipboard_read_failed','composer_copy_empty','composer_copy_not_posted')) { return $null }
        Throw-DriverError 'UI_CHANGED' ('无法确认企业微信输入框已收到完整正文（' + $phase + '），未按 Enter')
    }
}

function Get-WeComCurrentChatState($Main) {
    if ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Main.Hwnd) { return }
    return ($Main.Pid, $Main.Hwnd, $Main.X, $Main.Y, $Main.W, $Main.H,
        [WeComWin32]::GetDpiForWindow([IntPtr]$Main.Hwnd), [WeComForegroundInput]::LastInputTick(),
        [WeComWin32]::GetClipboardSequenceNumber() -join '.')
}

function Test-WeComTextSessionId($Main) {
    if (Test-WeComLiveSession $Main $SessionPython $SessionPid $SessionScope $SessionDigest) { return $true }
    if ($RequireSessionId) {
        Throw-DriverError 'TARGET_AMBIGUOUS' '窗口会话 ID 不可用且标题不能唯一确定目标，未发送'
    }
    return $false
}

function Get-WeComTextTitleKey([string]$Title) {
    # Keep the same edge-space rules as the cross-type uniqueness check in prepare_send.
    if ($StableGroup -and $Section -eq 'group') { return $Title.Trim([char[]]@(0x20, 0x3000)) }
    return $Title
}

function Confirm-WeComTextSession($Main, $Point, $PreviousTitle, $Clock, $Trace, $Phase) {
    if (Test-WeComTextSessionId $Main) { return $PreviousTitle }
    try {
        $actual = Get-WeComCopiedTitle -Hwnd $Main.Hwnd -Section $Section -Point $Point `
            -SelfConversation:$SelfConversation -RequireForeground -RetryUnconfirmed
    } catch {
        Write-WeComTextSendTrace $Clock ($Phase + '_title_unconfirmed') $Trace -WithFocus
        Throw-DriverError 'UI_CHANGED' '无法复核原会话标题，未按 Enter'
    }
    # 稳定群每次都按唯一标题核对，其他目标的后续复制还须与首次复制一致。
    $actual = Get-WeComTextTitleKey $actual
    $same = if ($PreviousTitle -and -not $StableGroup) { $actual -ceq $PreviousTitle } else {
        Test-WeComSendTitleMatch -Title $actual -Expected $TargetName -Section $Section -Subtitle $Subtitle -AllowPlainWechatTitle:$AllowPlainWechatTitle
    }
    if (-not $same) {
        Write-WeComTextSendTrace $Clock ($Phase + '_title_mismatch') $Trace -WithFocus
        Throw-DriverError 'TARGET_NOT_FOUND' '会话标题与原目标不一致，未按 Enter'
    }
    return $actual
}

Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WecomCli.MessageSend' -Body {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $TargetName = Get-WeComTextTitleKey $TargetName
    $navigation = 'search'
    if ($CurrentChatState) { $originalFront = [WeComWin32]::GetForegroundWindow() }
    $mainHwnd = Resolve-WeComMainWindow
    if ($CurrentChatState -and $CurrentChatState -ne '0' -and $originalFront -eq [IntPtr]$mainHwnd) {
        $ready = $false
        try {
            $main = Get-WeComWindowInfo ([IntPtr]$mainHwnd)
            $currentPoint = Get-WeComCachedPoints -Hwnd $mainHwnd
            if ($currentPoint -and @(Get-WeComSearchPanels $main).Count -eq 0) {
                Initialize-WeComForegroundInput
                $ready = (Test-WeComTextComposerFocus $main $currentPoint @{}) -and
                    (Get-WeComCurrentChatState $main) -ceq $CurrentChatState
            }
        } catch {}
        if ($ready) {
            $sessionMatched = Test-WeComTextSessionId $main
            $title = if ($sessionMatched) { $TargetName } else {
                Get-WeComCopiedTitle -Hwnd $mainHwnd -Section $Section -Point $currentPoint `
                    -SelfConversation:$SelfConversation -RequireForeground -CurrentChatState $CurrentChatState
            }
            if ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$mainHwnd -or
                    -not (Test-WeComSearchWindowUnchanged $main (Get-WeComWindowInfo ([IntPtr]$mainHwnd)))) {
                Throw-DriverError 'UI_CHANGED' '当前会话标题核对期间窗口变化，未输入或发送消息'
            }
            $title = Get-WeComTextTitleKey $title
            $navigation = if ([string]::Equals($title, $TargetName, [StringComparison]::Ordinal)) { 'reused' } else { 'mismatch' }
        }
    }
    if ($navigation -ne 'reused') {
        Set-WeComTextSendForeground -Hwnd $mainHwnd
        $point = Get-WeComCachedPoints -Hwnd $mainHwnd
        $afterColdCalibration = $null -eq $point
        if ($afterColdCalibration) {
            $point = Invoke-WeComCalibration -SelfName $SelfName -ArtifactDir $ArtifactDir
        }
        $mainHwnd = Resolve-WeComMainWindow
        # 搜索默认结果直接 Enter；本地库已在任何 UI 写入前唯一解析目标。
        $query = if ($Section -eq 'contact') { $TargetName -replace ' ?@微信$', '' } else { $TargetName }
        Open-WeComNamedChat -Hwnd $mainHwnd -Name $query -AfterColdCalibration:$afterColdCalibration -CachedTextSend:(-not $afterColdCalibration)
        $mainHwnd = Resolve-WeComMainWindow
        $main = Get-WeComWindowInfo ([IntPtr]$mainHwnd)
        $currentPoint = Get-WeComCachedPoints -Hwnd $mainHwnd
        if ($null -eq $currentPoint) {
            Throw-DriverError 'UI_CHANGED' '进入目标后窗口尺寸或 DPI 变化，未输入或发送消息'
        }
        $sessionMatched = Test-WeComTextSessionId $main
        $title = if ($sessionMatched) { $TargetName } else {
            Get-WeComCopiedTitle -Hwnd $mainHwnd -Section $Section -Point $currentPoint -SelfConversation:$SelfConversation -RetryUnconfirmed
        }
        $title = Get-WeComTextTitleKey $title
    }
    if ($CurrentChatState) {
        try { Write-DriverLog "current_chat path=$navigation elapsed_ms=$($sw.ElapsedMilliseconds)" } catch {}
    }
    if (-not $sessionMatched -and -not (Test-WeComSendTitleMatch -Title $title -Expected $TargetName -Section $Section -Subtitle $Subtitle -AllowPlainWechatTitle:$AllowPlainWechatTitle)) {
        Write-WeComTextSendTrace $sw 'title_mismatch'
        if ($Section -eq 'contact' -and $title -ceq $query) {
            Throw-DriverError 'TARGET_AMBIGUOUS' '纯姓名标题无法确认对应的微信会话，未输入或发送消息'
        }
        # 无法区分默认搜索结果偏离与缓存标题点偏离；本次拒发，下次重新标定。
        if ($currentPoint.source -eq 'cache' -and (Test-Path -LiteralPath $currentPoint.cache_path)) {
            Remove-Item -LiteralPath $currentPoint.cache_path -Force
        }
        Throw-DriverError 'TARGET_NOT_FOUND' '搜索默认会话标题与目标不一致，未输入或发送消息'
    }
    $copiedTitle = if (-not $sessionMatched) { $title }
    Add-Type -AssemblyName System.Windows.Forms
    Initialize-WeComForegroundInput
    $dpi = [WeComWin32]::GetDpiForWindow([IntPtr]$mainHwnd)
    $focusTrace = @{ scope = 'target'; main_hwnd = $mainHwnd; target_hwnd = [IntPtr]$mainHwnd; main_pid = $main.Pid;
        dpi = $dpi; geometry = (' window_xywh=' + ($main.X, $main.Y, $main.W, $main.H -join ',') + ' dpi=' + $dpi +
            ' click_window_xy=' + ($currentPoint.input_x, $currentPoint.input_y -join ',') +
            ' click_screen_xy=' + (($main.X + $currentPoint.input_x), ($main.Y + $currentPoint.input_y) -join ',')) }
    # 常规调用的正文诊断只记点击、焦点和剪贴板状态。
    Write-WeComTextSendTrace $sw 'composer_click_begin' $focusTrace -WithFocus
    if ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$mainHwnd) {
        Write-WeComTextSendTrace $sw 'composer_click_foreground_lost' $focusTrace -WithFocus
        if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$mainHwnd) $main $dpi) -or
                -not (Set-WeComWindowForeground $mainHwnd) -or
                -not (Test-WeComTitleWindowUnchanged ([IntPtr]$mainHwnd) $main $dpi)) {
            Write-WeComTextSendTrace $sw 'composer_click_foreground_rejected' $focusTrace -WithFocus
            Throw-DriverError 'UI_CHANGED' '首次点击输入区前无法恢复原企业微信窗口，未输入或发送消息'
        }
        $copiedTitle = Confirm-WeComTextSession $main $currentPoint $copiedTitle $sw $focusTrace 'composer_click'
        if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$mainHwnd) $main $dpi)) {
            Write-WeComTextSendTrace $sw 'composer_click_foreground_rejected' $focusTrace -WithFocus
            Throw-DriverError 'UI_CHANGED' '复核标题后原企业微信窗口已变化，未输入或发送消息'
        }
        Write-WeComTextSendTrace $sw 'composer_click_title_reconfirmed' $focusTrace -WithFocus
    }
    if (-not (Enter-WeComTextComposer $main $currentPoint)) {
        Write-WeComTextSendTrace $sw 'composer_click_rejected' $focusTrace -WithFocus
        Throw-DriverError 'UI_CHANGED' '无法点击企业微信前台输入区，未输入或发送消息'
    }
    Start-Sleep -Milliseconds 300
    $editor = @{}
    if ($MentionMembersBase64 -and ($Section -ne 'group' -or -not $MentionPython)) {
        Throw-DriverError 'UI_CHANGED' '成员提及仅支持已确认企微群，未发送'
    }
    if (-not (Clear-WeComComposerDraft $main $currentPoint $editor)) {
        Write-WeComTextSendTrace $sw 'composer_not_empty'
        Throw-DriverError 'UI_CHANGED' '无法确认输入区已清空，未发送消息'
    }
    if ($MentionMembersBase64) {
        Set-WeComMentionComposer $main $currentPoint $editor $Text $MentionPython $MentionMembersBase64 $sw $focusTrace
    } else {
        Send-WeComComposerText $main $currentPoint $editor $Text $sw $focusTrace
        $composerProof = @{ Hwnd = $mainHwnd; Main = $main; Point = $currentPoint; Editor = $editor;
            Expected = $Text; Clock = $sw; Trace = $focusTrace; CaptureFailure = $CaptureComposerFailure }
        $confirmed = Confirm-WeComComposerText @composerProof -Attempt 1 -AllowClipboardChangeRetry
        if (-not $confirmed) {
            # 仅复制无结果时复核原会话。复核会切换焦点，再用原点击点与原编辑器身份确认输入区。
            if ([WeComWin32]::GetDpiForWindow([IntPtr]$mainHwnd) -ne $dpi -or
                    -not (Test-WeComTextComposerFocus $main $currentPoint $editor -AllowSelection)) {
                Write-WeComTextSendTrace $sw 'composer_retry_focus_lost' $focusTrace -WithFocus
                Throw-DriverError 'UI_CHANGED' '正文复制无结果且输入区焦点已变化，未按 Enter'
            }
            $copiedTitle = Confirm-WeComTextSession $main $currentPoint $copiedTitle $sw $focusTrace 'composer_retry'
            if ([WeComWin32]::GetDpiForWindow([IntPtr]$mainHwnd) -ne $dpi -or
                    -not (Enter-WeComTextComposer $main $currentPoint)) {
                Write-WeComTextSendTrace $sw 'composer_retry_click_rejected' $focusTrace -WithFocus
                Throw-DriverError 'UI_CHANGED' '重试时无法点击原输入区，未按 Enter'
            }
            Start-Sleep -Milliseconds 300
            # 复制失效或已有内容时仅重新回读。只有首次无新序号且编辑器确为空才补输入。
            if ($null -ne $confirmed -and (Test-WeComComposerEmpty $main $currentPoint $editor)) {
                Send-WeComComposerText $main $currentPoint $editor $Text $sw $focusTrace -Retry
            }
            if (-not (Confirm-WeComComposerText @composerProof -Attempt 2)) {
                Throw-DriverError 'UI_CHANGED' '无法确认企业微信输入框已收到完整正文（composer_copy_unconfirmed），未按 Enter'
            }
        }
    }
    # 复制会保留选区，方向键收起选区但不改正文。
    if (-not (Test-WeComTextComposerFocus $main $currentPoint $editor -AllowSelection)) {
        Write-WeComTextSendTrace $sw 'enter_window_changed_before_right' $focusTrace -WithFocus
        Throw-DriverError 'UI_CHANGED' '正文核对后窗口或输入区焦点已变化，未按 Enter'
    }
    [void](Send-WeComPostedKey -Hwnd $mainHwnd -Vk 0x27)
    # Qt 即使已经收到方向键，光标仍可能处于同一编辑器的离屏位置。
    if (-not (Test-WeComTextComposerFocus $main $currentPoint $editor -AllowSelection)) {
        Write-WeComTextSendTrace $sw 'enter_window_changed_after_right' $focusTrace -WithFocus
        Throw-DriverError 'UI_CHANGED' '正文核对后窗口或输入区焦点已变化，未按 Enter'
    }
    # 只要 Enter 按下已入队，后续仅允许 TS 用本地库对账。
    $entered = Send-WeComEnter -Hwnd $mainHwnd -PassThru
    if (-not $entered.down) {
        Write-WeComTextSendTrace $sw 'enter_down_not_posted'
        Throw-DriverError 'UI_CHANGED' 'Enter 未成功投递，未发送消息'
    }
    Write-WeComTextSendTrace $sw $(if ($entered.up) { 'enter_posted' } else { 'enter_up_not_posted' })
    $nextState = $null
    if ($CurrentChatState) {
        try { $nextState = Get-WeComCurrentChatState $main } catch {}
    }
    $sw.Stop()
    return @{
        navigate_required = $false
        navigated = $navigation -ne 'reused'
        current_chat_state = $nextState
        title = $title
        sent = $true
        verified = $false
        sent_verification = @{ method = 'skipped'; result = 'unverified' }
        input_point = @{ x = $currentPoint.input_x; y = $currentPoint.input_y; source = $currentPoint.source }
        timing_ms = @{ total = [int]$sw.ElapsedMilliseconds }
        screenshot_paths = @()
    }
}
