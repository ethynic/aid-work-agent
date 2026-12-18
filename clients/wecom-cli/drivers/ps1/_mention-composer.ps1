
# Native mention input uses the same composer focus and copy confirmation as text send.

function Invoke-WeComMentionCodec([string]$Python, [hashtable]$Request) {
    $program = Join-Path (Split-Path -Parent $driverDir) 'py\wecom_mention.py'
    $inputBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(
        (ConvertTo-Json -InputObject $Request -Depth 5 -Compress)))
    $result = $inputBase64 | & $Python -I -B $program 2>$null
    if ($LASTEXITCODE -ne 0 -or @($result).Count -ne 1) {
        Throw-DriverError 'UI_CHANGED' '无法处理企业微信成员提及富文本，未发送'
    }
    return [string]$result
}

function Get-WeComMentionClipboardBytes($Data) {
    if ($null -eq $Data -or -not $Data.GetDataPresent('WeWork Message', $false)) { return $null }
    $value = $Data.GetData('WeWork Message', $false)
    if ($value -is [IO.MemoryStream]) { return ,($value.ToArray()) }
    if ($value -is [byte[]]) { return ,$value }
    return $null
}


function Get-WeComMentionCaret($Main, $Point, $Editor) {
    $hwnd = [IntPtr]$Main.Hwnd
    if ([WeComSearchFocusWin32]::GetForegroundWindow() -ne $hwnd -or
        -not (Test-WeComSearchWindowUnchanged $Main (Get-WeComWindowInfo $hwnd))) {
        return @{ State = 'changed' }
    }
    $info = New-Object WeComSearchFocusWin32+GUITHREADINFO
    $info.cbSize = [Runtime.InteropServices.Marshal]::SizeOf([type][WeComSearchFocusWin32+GUITHREADINFO])
    if (-not [WeComSearchFocusWin32]::GetGUIThreadInfo(0, [ref]$info)) { return @{ State = 'pending' } }
    # Reject a known different owner before considering missing Qt handles transient.
    if (($info.hwndActive -ne [IntPtr]::Zero -and $info.hwndActive -ne $hwnd) -or
        ($info.hwndFocus -ne [IntPtr]::Zero -and $info.hwndFocus -ne $Editor.focus) -or
        ($info.hwndCaret -ne [IntPtr]::Zero -and $info.hwndCaret -ne $Editor.caret)) {
        return @{ State = 'changed' }
    }
    if ($info.hwndActive -eq [IntPtr]::Zero -or $info.hwndFocus -eq [IntPtr]::Zero -or
        $info.hwndCaret -eq [IntPtr]::Zero -or $info.rcCaret.Bottom -le $info.rcCaret.Top) {
        return @{ State = 'pending' }
    }
    if ($info.rcCaret.Top -eq -32000) { return @{ State = 'selected' } }
    $position = New-Object WeComForegroundInput+POINT
    $position.X = $info.rcCaret.Left
    $position.Y = $info.rcCaret.Top
    if (-not [WeComForegroundInput]::ClientToScreen($info.hwndCaret, [ref]$position)) {
        return @{ State = 'pending' }
    }
    if ([WeComSearchFocusWin32]::GetForegroundWindow() -ne $hwnd) { return @{ State = 'changed' } }
    if ($position.X -lt $Main.X -or $position.X -ge ($Main.X + $Main.W) -or
        $position.Y -lt $Main.Y -or $position.Y -ge ($Main.Y + $Main.H)) { return @{ State = 'pending' } }
    # Qt can reuse the very same HWND for its search field. A valid point in
    # another area of the same window is also a change of editable control.
    if ($position.X -le ($Main.X + $Point.divider_x) -or
        $position.Y -lt ($Main.Y + $Main.H / 2)) { return @{ State = 'changed' } }
    return @{ State = 'ready'; Left = $position.X; Top = $position.Y }
}

function Wait-WeComMentionCaret($Main, $Point, $Editor, $ReferenceCaret, [string]$Expected,
                                [int]$TimeoutMs, [string]$Phase) {
    $deadline = [DateTime]::UtcNow.AddMilliseconds($TimeoutMs)
    $previous = $null
    do {
        $caret = Get-WeComMentionCaret $Main $Point $Editor
        if ($caret.State -eq 'changed') {
            Throw-DriverError 'UI_CHANGED' ($Phase + '企微原输入区已变化，未发送')
        }
        if ($Expected -eq 'copyable' -and $caret.State -in @('ready', 'selected')) { return $caret }
        if ($caret.State -eq 'ready') {
            $atReference = $null -ne $ReferenceCaret -and $ReferenceCaret.State -ne 'selected' -and
                $caret.Left -eq $ReferenceCaret.Left -and $caret.Top -eq $ReferenceCaret.Top
            if ((($Expected -eq 'ready' -or $Expected -eq 'filled') -and -not $atReference) -or
                ($Expected -eq 'empty' -and $atReference)) {
                return $caret
            }
            if ($Expected -eq 'settled' -and -not $atReference) {
                if ($null -ne $previous -and $previous.Left -eq $caret.Left -and $previous.Top -eq $caret.Top) {
                    return $caret
                }
                $previous = $caret
            } else { $previous = $null }
        } else {
            $previous = $null
        }
        Start-Sleep -Milliseconds 75
    } while ([DateTime]::UtcNow -lt $deadline)
    return $null
}

function Read-WeComMentionDraft($CopyArgs, $EmptyCaret) {
    $CopyArgs.Attempt = 1
    $proof = Confirm-WeComComposerText @CopyArgs -AllowClipboardChangeRetry
    if ($null -eq $proof -and (Wait-WeComMentionCaret $CopyArgs.Main $CopyArgs.Point $CopyArgs.Editor $EmptyCaret 'copyable' 450 '回读成员提及时')) {
        $CopyArgs.Attempt = 2
        $proof = Confirm-WeComComposerText @CopyArgs
    }
    return $proof
}

function Set-WeComMentionComposer($Main, $Point, $Editor, [string]$Text, [string]$Python,
                                [string]$MembersBase64, $Clock, $Trace) {
    $members = @((ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString(
        [Convert]::FromBase64String($MembersBase64)))))
    $copyArgs = @{ Hwnd = $Main.Hwnd; Main = $Main; Point = $Point; Editor = $Editor;
        Clock = $Clock; Trace = $Trace; Attempt = 1; ReadDraft = $true }

    $seed = 'wecomdraft' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
    $request = @{ members = $members; text = $Text }
    $generated = $null
    $emptyCaret = $null
    try {
        # 输入前已核对空草稿，仍须回读本次模板。
        if (-not (Test-WeComTextComposerFocus $Main $Point $Editor) -or
            -not [WeComForegroundInput]::TypePlainUnicode([IntPtr]$Main.Hwnd, [IntPtr]$Editor.focus, $seed)) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿替换未确认，未发送'
        }
        if (-not (Wait-WeComMentionCaret $Main $Point $Editor $null 'ready' 1000 '替换模板后')) {
            Throw-DriverError 'UI_CHANGED' '无法回读企微模板草稿，未发送'
        }
        $copyArgs.RequireRich = $true
        $template = Read-WeComMentionDraft $copyArgs $null
        if ($null -eq $template -or $template.Text -cne $seed) {
            Throw-DriverError 'UI_CHANGED' '无法确认企微模板仅包含本次草稿，未发送'
        }

        $request.action = 'build'
        $request.archive = [Convert]::ToBase64String($template.Rich)
        $request.seed = $seed
        $generated = Invoke-WeComMentionCodec $Python $request
        Write-WeComTextSendTrace $Clock 'mention_template_verified' $Trace -WithFocus
        if (-not (Test-WeComClipboardSource $template.Sequence $template.Owner)) {
            $template = Confirm-WeComComposerText @copyArgs
            if ($null -eq $template -or $template.Text -cne $seed -or
                [Convert]::ToBase64String($template.Rich) -cne $request.archive) {
                Throw-DriverError 'UI_CHANGED' '无法重新确认本次模板，已保留输入区，未发送'
            }
        }
        if (-not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿来源或原输入区已变化，未发送'
        }
        $templateCaret = Get-WeComMentionCaret $Main $Point $Editor
        if ($templateCaret.State -notin @('ready', 'selected') -or
            -not (Send-WeComTextComposerKey $Main $Point $Editor 0x2E -AllowSelection)) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿未能清除，未发送'
        }
        # Qt 删除期间可能先返回另一个短暂的可见光标，等同一落点稳定再基于它安排粘贴。
        $emptyCaret = Wait-WeComMentionCaret $Main $Point $Editor $templateCaret 'settled' 1000 '清除模板后'
        if ($null -eq $emptyCaret) {
            Throw-DriverError 'UI_CHANGED' '企微模板清除后未恢复原输入光标，未发送'
        }

        $richObject = [Windows.Forms.DataObject]::new()
        $richObject.SetData('WeWork Message', $false, [IO.MemoryStream]::new([Convert]::FromBase64String($generated)))
        $proof = $null
        for ($attempt = 1; $attempt -le 2; $attempt++) {
            $matches = $false
            try {
                [Windows.Forms.Clipboard]::SetDataObject($richObject, $true)
                $sequence = [WeComWin32]::GetClipboardSequenceNumber()
                $owner = [WeComWin32]::GetClipboardOwner()
                $deadline = [DateTime]::UtcNow.AddMilliseconds(1300)
                do {
                    if (-not (Test-WeComClipboardSource $sequence $owner)) { break }
                    $bytes = Get-WeComMentionClipboardBytes ([Windows.Forms.Clipboard]::GetDataObject())
                    if ($null -ne $bytes -and [Convert]::ToBase64String($bytes) -ceq $generated) {
                        $matches = $true
                        break
                    }
                    Start-Sleep -Milliseconds 75
                } while ([DateTime]::UtcNow -lt $deadline)
            } catch { Write-WeComTextSendTrace $Clock 'mention_clipboard_unavailable' }
            $caret = Get-WeComMentionCaret $Main $Point $Editor
            if ($caret.State -ne 'ready' -or $caret.Left -ne $emptyCaret.Left -or $caret.Top -ne $emptyCaret.Top) {
                Throw-DriverError 'UI_CHANGED' '原输入区已变化，未发送'
            }
            if (-not $matches -or -not (Test-WeComClipboardSource $sequence $owner)) {
                Write-WeComTextSendTrace $Clock ('mention_clipboard_unconfirmed_' + $attempt)
                continue
            }
            if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x56 -Control)) {
                Throw-DriverError 'UI_CHANGED' '成员提及粘贴失败，未发送'
            }
            $arrived = Wait-WeComMentionCaret $Main $Point $Editor $emptyCaret 'filled' 1200 '粘贴成员提及后'
            if ($null -eq $arrived -and $attempt -eq 1 -and
                (Test-WeComComposerEmpty $Main $Point $Editor)) { continue }
            $proof = Read-WeComMentionDraft $copyArgs $emptyCaret
            break
        }
        if ($null -eq $proof) { Throw-DriverError 'UI_CHANGED' '无法回读成员提及草稿，未发送' }
        $request.action = 'verify'
        # 核对已经完整获取的快照，剪贴板此后换手不影响快照内容。
        $request.archive = [Convert]::ToBase64String($proof.Rich)
        $verification = Invoke-WeComMentionCodec $Python $request
        if ($verification -ceq 'body_mismatch') {
            Write-WeComTextSendTrace $Clock 'mention_body_mismatch'
            Throw-DriverError 'UI_CHANGED' '原输入区提及消息正文不一致，未发送'
        }
        if ($verification -cne 'verified') {
            Write-WeComTextSendTrace $Clock 'mention_member_mismatch'
            Throw-DriverError 'UI_CHANGED' '原输入区提及成员 ID、数量或顺序不一致，未发送'
        }
        if (-not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) {
            Write-WeComTextSendTrace $Clock 'mention_focus_lost' $Trace -WithFocus
            Throw-DriverError 'UI_CHANGED' '提及核对后原输入区焦点已变化，未发送'
        }
        Write-WeComTextSendTrace $Clock 'mention_draft_verified' $Trace -WithFocus
    } catch {
        # Only remove a freshly re-read template or an exact structured draft.
        # An unrelated or uncertain draft remains untouched.
        try {
            if (Wait-WeComMentionCaret $Main $Point $Editor $emptyCaret 'copyable' 450 '核对遗留草稿时') {
                $copyArgs.RequireRich = $false
                $owned = Confirm-WeComComposerText @copyArgs
                $sameDraft = $null -ne $owned -and $owned.Text -ceq $seed
                if (-not $sameDraft -and $null -ne $owned -and $generated -and
                    (Test-WeComClipboardSource $owned.Sequence $owned.Owner)) {
                    $bytes = Get-WeComMentionClipboardBytes ([Windows.Forms.Clipboard]::GetDataObject())
                    if ($null -ne $bytes) {
                        $request.action = 'verify'
                        $request.archive = [Convert]::ToBase64String($bytes)
                        $sameDraft = (Invoke-WeComMentionCodec $Python $request) -ceq 'verified'
                    }
                }
                if ($sameDraft -and (Test-WeComClipboardSource $owned.Sequence $owned.Owner)) {
                    [void](Send-WeComTextComposerKey $Main $Point $Editor 0x2E -AllowSelection)
                }
            }
        } catch {}
        if ($_.Exception.Message -like 'WECOMDRIVE|*') { throw }
        Throw-DriverError 'UI_CHANGED' '成员提及草稿未能确认，未发送'
    }
}
