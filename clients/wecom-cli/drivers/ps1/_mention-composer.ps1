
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

function Wait-WeComMentionCaret($Main, $Point, $Editor, $EmptyCaret, [string]$Expected,
                                [int]$TimeoutMs, [string]$Phase) {
    $deadline = [DateTime]::UtcNow.AddMilliseconds($TimeoutMs)
    do {
        $caret = Get-WeComMentionCaret $Main $Point $Editor
        if ($caret.State -eq 'changed') {
            Throw-DriverError 'UI_CHANGED' ($Phase + '企微原输入区已变化，未发送')
        }
        if ($Expected -eq 'copyable' -and $caret.State -in @('ready', 'selected')) { return $caret }
        if ($caret.State -eq 'ready') {
            $atEmpty = $caret.Left -eq $EmptyCaret.Left -and $caret.Top -eq $EmptyCaret.Top
            if (($Expected -eq 'empty' -and $atEmpty) -or ($Expected -eq 'filled' -and -not $atEmpty)) {
                return $caret
            }
        }
        Start-Sleep -Milliseconds 75
    } while ([DateTime]::UtcNow -lt $deadline)
    return $null
}

function Set-WeComMentionComposer($Main, $Point, $Editor, [string]$Text, [string]$Python,
                                [string]$MembersBase64, $Clock, $Trace) {
    $members = @((ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString(
        [Convert]::FromBase64String($MembersBase64)))))
    $copyArgs = @{ Hwnd = $Main.Hwnd; Main = $Main; Point = $Point; Editor = $Editor;
        Clock = $Clock; Trace = $Trace; Attempt = 1; ReadDraft = $true }

    # Validate the initial caret after both copies. Selecting a nonempty Qt draft
    # moves its caret outside the composer, even if Ctrl+C is delayed or lost.
    if (-not (Test-WeComTextComposerFocus $Main $Point $Editor)) {
        Throw-DriverError 'UI_CHANGED' '成员提及输入前无法确认原编辑器，未发送'
    }
    $emptyCaret = Get-WeComMentionCaret $Main $Point $Editor
    if ($emptyCaret.State -ne 'ready') { Throw-DriverError 'UI_CHANGED' '无法读取企微原输入区光标，未发送成员提及' }
    $draft = Confirm-WeComComposerText @copyArgs
    if ($null -eq $draft -and (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) {
        $copyArgs.Attempt = 2
        $draft = Confirm-WeComComposerText @copyArgs
    }
    if ($null -ne $draft) {
        [void](Send-WeComTextComposerKey $Main $Point $Editor 0x27 -AllowSelection)
        Throw-DriverError 'UI_CHANGED' '原群输入框已有草稿，保留草稿且未发送成员提及'
    }
    $caret = Get-WeComMentionCaret $Main $Point $Editor
    if ($caret.State -ne 'ready' -or $caret.Left -ne $emptyCaret.Left -or $caret.Top -ne $emptyCaret.Top) {
        Throw-DriverError 'UI_CHANGED' '无法确认原群输入框为空，未发送成员提及'
    }

    $seed = 'wecomdraft' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
    $request = @{ members = $members; text = $Text }
    $generated = $null
    try {
        if (-not [WeComForegroundInput]::TypePlainUnicode([IntPtr]$Main.Hwnd, [IntPtr]$Editor.focus, $seed)) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿输入未确认，未发送'
        }
        if (-not (Wait-WeComMentionCaret $Main $Point $Editor $emptyCaret 'filled' 1000 '输入模板后')) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿未落地，未发送'
        }
        $copyArgs.Attempt = 1
        $copyArgs.RequireRich = $true
        $template = Confirm-WeComComposerText @copyArgs
        if ($null -eq $template -or $template.Text -cne $seed) {
            Throw-DriverError 'UI_CHANGED' '无法确认企微模板仅包含本次草稿，未发送'
        }

        $request.action = 'build'
        $request.archive = [Convert]::ToBase64String($template.Rich)
        $request.seed = $seed
        $generated = Invoke-WeComMentionCodec $Python $request
        if (-not (Test-WeComClipboardSource $template.Sequence $template.Owner) -or
            -not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿来源或原输入区已变化，未发送'
        }
        if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x2E -AllowSelection)) {
            Throw-DriverError 'UI_CHANGED' '企微模板草稿未能清除，未发送'
        }
        if (-not (Wait-WeComMentionCaret $Main $Point $Editor $emptyCaret 'empty' 1000 '清除模板后')) {
            Throw-DriverError 'UI_CHANGED' '企微模板清除后未恢复到空草稿，未发送'
        }

        $richObject = [Windows.Forms.DataObject]::new()
        $richObject.SetData('WeWork Message', $false, [IO.MemoryStream]::new([Convert]::FromBase64String($generated)))
        [Windows.Forms.Clipboard]::SetDataObject($richObject, $true)
        $sequence = [WeComWin32]::GetClipboardSequenceNumber()
        $owner = [WeComWin32]::GetClipboardOwner()
        $deadline = [DateTime]::UtcNow.AddMilliseconds(1300)
        $matches = $false
        do {
            if (-not (Test-WeComClipboardSource $sequence $owner)) { break }
            $bytes = Get-WeComMentionClipboardBytes ([Windows.Forms.Clipboard]::GetDataObject())
            if ($null -ne $bytes -and [Convert]::ToBase64String($bytes) -ceq $generated) {
                $matches = $true
                break
            }
            Start-Sleep -Milliseconds 75
        } while ([DateTime]::UtcNow -lt $deadline)
        if (-not $matches) {
            Throw-DriverError 'UI_CHANGED' '成员提及剪贴板未确认，未发送'
        }
        $proof = $null
        for ($attempt = 1; $attempt -le 2; $attempt++) {
            $caret = Get-WeComMentionCaret $Main $Point $Editor
            if ($caret.State -ne 'ready' -or $caret.Left -ne $emptyCaret.Left -or $caret.Top -ne $emptyCaret.Top -or
                -not (Test-WeComClipboardSource $sequence $owner) -or
                -not (Send-WeComTextComposerKey $Main $Point $Editor 0x56 -Control)) {
                Throw-DriverError 'UI_CHANGED' '原输入区或成员提及剪贴板已变化，未发送'
            }
            $arrived = Wait-WeComMentionCaret $Main $Point $Editor $emptyCaret 'filled' 1200 '粘贴成员提及后'
            if ($null -eq $arrived) {
                # A retry is safe only if the original empty caret and the same
                # clipboard still agree. An uncertain caret never gets another key.
                continue
            }
            $copyArgs.Attempt = 1
            # 替换的是一次失效的剪贴板采样，已贴入的富文本留在原编辑器内。
            $proof = Confirm-WeComComposerText @copyArgs -AllowClipboardChangeRetry
            if ($null -eq $proof -and
                (Wait-WeComMentionCaret $Main $Point $Editor $emptyCaret 'copyable' 450 '回读成员提及草稿时')) {
                $copyArgs.Attempt = 2
                $proof = Confirm-WeComComposerText @copyArgs
            }
            break
        }
        if ($null -eq $proof) { Throw-DriverError 'UI_CHANGED' '无法回读成员提及草稿，未发送' }
        $request.action = 'verify'
        # 核对已经完整获取的快照，剪贴板此后换手不影响快照内容。
        $request.archive = [Convert]::ToBase64String($proof.Rich)
        if ((Invoke-WeComMentionCodec $Python $request) -cne 'verified' -or
            -not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection)) {
            Throw-DriverError 'UI_CHANGED' '原输入区提及成员或正文不一致，未发送'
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
