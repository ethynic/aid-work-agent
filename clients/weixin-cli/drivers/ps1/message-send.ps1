param()
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $PSScriptRoot '_common.ps1')
. (Join-Path $PSScriptRoot 'native-messages.ps1')

. (Join-Path $PSScriptRoot 'native-session-search.ps1')
. (Join-Path $PSScriptRoot 'marketing-account.ps1')

function Get-WeixinSendComposer($Session) {
    if ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -ne $Session.Handle) {
        Throw-DriverError 'FOREGROUND_LOST' '微信发送需要保持当前会话在前台'
    }
    Assert-WeixinNativeSelectedSession $Session
    $title = Get-WeixinNativeTitleInfo $Session
    if (-not [string]::Equals($title.title, $Session.Title, [StringComparison]::Ordinal)) {
        Throw-DriverError 'TARGET_AMBIGUOUS' '微信当前会话已变化'
    }
    $composer = Get-WeixinNativeComposer $Session
    if ($null -eq $composer) {
        Throw-DriverError 'UI_CHANGED' '微信原生输入框不可核对'
    }
    return $composer
}

function Get-WeixinSameSendComposer($Session, $Expected, [switch]$RequireFocus, [switch]$PinBounds) {
    $current = Get-WeixinSendComposer $Session
    if ($current.Id -cne $Expected.Id -or ($PinBounds -and -not $current.Bounds.Equals($Expected.Bounds))) {
        Throw-DriverError 'UI_CHANGED' '微信原生输入框已变化'
    }
    if ($RequireFocus -and -not $current.Focused) {
        Throw-DriverError 'UI_CHANGED' '微信输入框焦点已变化，请人工核对草稿'
    }
    return $current
}

function Assert-WeixinSameSendComposer($Session, $Expected, [string]$Text, [switch]$RequireFocus, [switch]$PinBounds) {
    $current = Get-WeixinSameSendComposer $Session $Expected -RequireFocus:$RequireFocus -PinBounds:$PinBounds
    if (-not [string]::Equals($current.Text, $Text, [StringComparison]::Ordinal)) {
        Throw-DriverError 'UI_CHANGED' '微信输入框内容已变化，请人工核对草稿'
    }
}

function Clear-WeixinOwnSendDraft($Session, $Composer, [string]$MessageText) {
    # $Composer 是已经读到的本轮草稿。每次退格前须看到同一会话、原编辑器和上次确认的文字。
    # MessageText 与共享助手中的 $text 不同名，避免 PowerShell 动态作用域重新绑定比较对象。
    if (-not $MessageText.StartsWith([string]$Composer.Text, [StringComparison]::Ordinal)) { return $false }
    return (Clear-WeixinComposerByBackspace $Session $Composer {
        param($value)
        return $MessageText.StartsWith($value, [StringComparison]::Ordinal)
    } -BeforeErase {
        param($last)
        Assert-WeixinSameSendComposer $Session $Composer ([string]$last.Text) -RequireFocus
        return $true
    })
}

function Get-WeixinSendClipboardSource {
    return @{
        Sequence = [WeixinProbeWin32]::GetClipboardSequenceNumber()
        Owner = [WeixinProbeWin32]::GetClipboardOwner()
    }
}

function Test-WeixinSendClipboardSource($Source) {
    $current = Get-WeixinSendClipboardSource
    return $current.Sequence -eq $Source.Sequence -and $current.Owner -eq $Source.Owner
}

function Set-WeixinSendClipboardText([string]$Text) {
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        $source = [WeixinProbeWin32]::WritePrivateClipboardText($Text)
        if ($null -ne $source) { return $source }
        if ($attempt -lt 4) { Start-Sleep -Milliseconds 80 }
    }
    throw 'CLIPBOARD_SET_FAILED'
}

function Clear-WeixinSendClipboardSource($Source) {
    try {
        for ($attempt = 0; $attempt -le 25; $attempt++) {
            if ($attempt -gt 0) { Start-Sleep -Milliseconds 40 }
            # 序号、所有者与实际清理在同一个原生剪贴板锁内核对。
            if ([WeixinProbeWin32]::TryClearPrivateClipboard($Source) -ge 0) { return $true }
        }
        return $false
    } finally {
        [WeixinProbeWin32]::DestroyClipboardOwner($Source)
    }
}

function Release-WeixinSendClipboard($Source) {
    if (-not $Source) { return }
    try {
        if (Clear-WeixinSendClipboardSource $Source) { return }
    } catch {
        # Clipboard cleanup must not replace the send result or its original error.
    }
    try { [Console]::Error.WriteLine('WEIXIN_SEND_CLIPBOARD_CLEANUP_UNCONFIRMED') } catch {}
}

function Get-WeixinSendClipboardText {
    return [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText)
}

function Wait-WeixinSendClipboardText($Source, [string]$MessageText) {
    $otherText = $false
    for ($attempt = 0; $attempt -le 25; $attempt++) {
        if ($attempt -gt 0) { Start-Sleep -Milliseconds 40 }
        if (-not (Test-WeixinSendClipboardSource $Source)) {
            Throw-DriverError 'UI_CHANGED' '粘贴前微信剪贴板已被接管'
        }
        $actual = ''
        try { $actual = Get-WeixinSendClipboardText } catch {}
        if (-not (Test-WeixinSendClipboardSource $Source)) {
            Throw-DriverError 'UI_CHANGED' '读取待粘贴正文时微信剪贴板已被接管'
        }
        if ([string]::Equals($actual, $MessageText, [StringComparison]::Ordinal)) { return $true }
        if ($actual) { $otherText = $true }
    }
    if ($otherText) { Throw-DriverError 'UI_CHANGED' '待粘贴的微信正文与写入的内容不一致' }
    return $false
}

function Send-WeixinComposerPasteKey($Session) {
    return [WeixinProbeWin32]::SendCtrlPaste([IntPtr]$Session.Handle)
}

function Send-WeixinComposerPaste($Session, $Composer, [string]$MessageText, $Draft) {
    try { $Draft.Clipboard = Set-WeixinSendClipboardText $MessageText }
    catch {
        if ($_.Exception.Message -ne 'CLIPBOARD_SET_FAILED') { throw }
        return $false # 未投递粘贴，可以在编辑器仍为空时使用备用路径。
    }
    $source = $Draft.Clipboard
    if (-not (Wait-WeixinSendClipboardText $source $MessageText)) { return $false }

    Assert-WeixinSameSendComposer $Session $Composer '' -RequireFocus
    if (-not (Test-WeixinSendClipboardSource $source)) {
        Throw-DriverError 'UI_CHANGED' '投递粘贴前微信剪贴板已被接管'
    }
    $sent = Send-WeixinComposerPasteKey $Session
    if ($sent -eq 0) { return $false }
    $Draft.PasteDispatched = $sent -ge 2
    if ($sent -ne 4) {
        # V 按下可能已入队。同源且仍在原输入框时，只观察延迟落地的草稿，不补投。
        if ($Draft.PasteDispatched) {
            try { $null = Wait-WeixinSendComposerText $Session $Composer $MessageText $source }
            catch { $Draft.PasteDispatched = $false }
        }
        Throw-DriverError 'UI_CHANGED' '微信粘贴按键投递不完整，请核对输入框'
    }
    return $true
}

function Wait-WeixinSendComposerText($Session, $Composer, [string]$MessageText, $PasteSource) {
    for ($attempt = 0; $attempt -le 25; $attempt++) {
        if ($attempt -gt 0) { Start-Sleep -Milliseconds 40 }
        $current = Get-WeixinSameSendComposer $Session $Composer -RequireFocus
        if ($PasteSource -and -not (Test-WeixinSendClipboardSource $PasteSource)) {
            Throw-DriverError 'UI_CHANGED' '等待微信粘贴落地时剪贴板已被接管，请核对输入框'
        }
        if ([string]::Equals($current.Text, $MessageText, [StringComparison]::Ordinal)) { return $current }
        if (-not $MessageText.StartsWith([string]$current.Text, [StringComparison]::Ordinal)) {
            Throw-DriverError 'UI_CHANGED' '微信输入框出现无法确认归属的内容，请人工核对草稿'
        }
    }
    return $current
}

function Set-WeixinSendComposerText($Session, $Composer, [string]$MessageText, $Draft) {
    Assert-WeixinSameSendComposer $Session $Composer '' -RequireFocus
    if (Send-WeixinComposerPaste $Session $Composer $MessageText $Draft) {
        $current = Wait-WeixinSendComposerText $Session $Composer $MessageText $Draft.Clipboard
        $Draft.PasteDispatched = $false
        if ([string]::Equals($current.Text, $MessageText, [StringComparison]::Ordinal)) {
            $Draft.ConfirmedWrite = $true
            return
        }
        # 清理失败时交给人工核对，不重复清理同一份草稿。
        if ($current.Text.Length -gt 0 -and -not (Clear-WeixinOwnSendDraft $Session $current $MessageText)) {
            Throw-DriverError 'UI_CHANGED' '微信部分正文无法安全替换，请人工核对草稿'
        }
    }

    # 保留已在个人微信正文验证过的 WM_CHAR 路径，只在提交前恢复一次。
    Assert-WeixinSameSendComposer $Session $Composer '' -RequireFocus
    $Draft.ConfirmedWrite = $true
    Send-WeixinPostMessageText -Hwnd $Session.Handle -Text $MessageText -ForegroundGuard {
        (Test-WeixinForeground $Session.Handle) -and (Test-WeixinNativeFocused $Session $Composer.Id)
    }
    $current = Wait-WeixinSendComposerText $Session $Composer $MessageText
    if (-not [string]::Equals($current.Text, $MessageText, [StringComparison]::Ordinal)) {
        Throw-DriverError 'UI_CHANGED' '微信正文恢复后仍无法确认全文，请人工核对草稿'
    }
}

function Find-WeixinSendComposerPoint($Session, $Composer, $NativeView) {
    # Export only the UIA-bounded empty edit box, below the message viewport.
    $window = New-Object WeixinProbeWin32+RECT
    $b = $Composer.Bounds
    if (-not [WeixinProbeWin32]::GetWindowRect([IntPtr]$Session.Handle, [ref]$window) -or
        $b.Left -lt $window.Left -or $b.Top -lt $NativeView.viewport.bottom -or
        $b.Right -gt $window.Right -or $b.Bottom -gt $window.Bottom) {
        Throw-DriverError 'UI_CHANGED' '微信输入框与消息区域无法安全分离'
    }
    $x = [int]([Math]::Ceiling($b.Left)) - $window.Left
    $y = [int]([Math]::Ceiling($b.Top)) - $window.Top
    $crop = [Drawing.Rectangle]::new($x, $y, ([int]([Math]::Floor($b.Right)) - $window.Left - $x),
        ([int]([Math]::Floor($b.Bottom)) - $window.Top - $y))
    if ($crop.Width -le 0 -or $crop.Height -le 0) { Throw-DriverError 'UI_CHANGED' '微信输入框裁剪边界不可用' }
    Assert-WeixinSameSendComposer $Session $Composer '' -PinBounds
    try { $frame = Get-WeixinWindowSnapshot -Hwnd $Session.Handle -Crop $crop }
    catch { Throw-DriverError 'UI_CHANGED' '无法截取空微信输入框' }
    if (-not $frame.WindowRect.Equals($window) -or -not $frame.Bounds.Equals($crop)) {
        Throw-DriverError 'UI_CHANGED' '微信输入框截图边界已变化'
    }
    Assert-WeixinSameSendComposer $Session $Composer '' -PinBounds
    $point = Invoke-KimiVision -ImageBytes $frame.Image -ProxyOnly -ArtifactPrefix 'weixin-driver-send-composer' `
        -SystemPrompt 'Locate an editable control in this WeChat screenshot. Do not transcribe text. Return only JSON.' `
        -UserText 'Return { "x": integer, "y": integer } for a safe focus click inside the upper empty text edit area. Pixel offsets are relative to this image. Return null coordinates if uncertain.'
    if (($point.x -isnot [int] -and $point.x -isnot [long]) -or ($point.y -isnot [int] -and $point.y -isnot [long]) -or
        $point.x -lt 0 -or $point.x -ge $crop.Width -or $point.y -lt 0 -or $point.y -ge $crop.Height) {
        Throw-DriverError 'UI_CHANGED' '视觉未定位到微信输入框内部'
    }
    $screenX = $window.Left + $crop.Left + [int]$point.x
    $screenY = $window.Top + $crop.Top + [int]$point.y
    Assert-WeixinSameSendComposer $Session $Composer '' -PinBounds
    $hit = [Windows.Automation.AutomationElement]::FromPoint([Windows.Point]::new($screenX, $screenY))
    if ($null -eq $hit -or ($hit.GetRuntimeId() -join '.') -cne $Composer.Id) {
        Throw-DriverError 'UI_CHANGED' '视觉坐标与微信原生输入框不一致'
    }
    return @{ ScreenX=$screenX; ScreenY=$screenY }
}

function Get-WeixinSendBottom($Session, [switch]$WaitForReceipt) {
    Assert-WeixinNativeSelectedSession $Session
    $view = Get-WeixinNativeRows $Session -AllowUnavailable:$WaitForReceipt
    if ($null -eq $view) { return }
    # This RecyclerListView does not publish ScrollPattern. Move toward latest until
    # consecutive windows agree after downward scrolling, with the same selected chat.
    for ($attempt=0; $attempt -lt 6; $attempt++) {
        Send-WeixinNativeMessageWheel $Session $view.viewport -120 4
        $next = Get-WeixinNativeRows $Session -AllowUnavailable:$WaitForReceipt
        if ($null -eq $next) { return }
        if ((ConvertTo-Json -InputObject $view -Depth 5 -Compress) -ceq (ConvertTo-Json -InputObject $next -Depth 5 -Compress)) {
            $view.at_bottom = $true
            $view.empty_proven = $false
            if (-not $WaitForReceipt -and $view.rows.Count -eq 0) {
                $list = Get-WeixinNativeList $Session 'chat_message_list' 'mmui::RecyclerListView'
                $view.empty_proven = $list.FindAll(
                    [Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition).Count -eq 0
            }
            Assert-WeixinNativeSelectedSession $Session
            return $view
        }
        $view = $next
    }
    if ($WaitForReceipt) { return }
    Throw-DriverError 'CONTENT_UNAVAILABLE' '无法确认微信消息列表末尾'
}

function Test-WeixinSendNewMessage($Before, $After, [string]$Text, $Snapshot) {
    if (-not $Before.at_bottom -or -not $After.at_bottom -or $null -eq $Snapshot) { return $false }
    $earlier = @($Before.rows)
    $later = @($After.rows)
    if ($later.Count -eq 0) { return $false }
    $previousIds = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($row in $earlier) {
        if (-not $row.runtime_id -or -not $previousIds.Add($row.runtime_id)) { return $false }
    }
    $nextIds = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($row in $later) {
        if (-not $row.runtime_id -or -not $nextIds.Add($row.runtime_id)) { return $false }
    }

    # 末尾两次视口之间须有连续的旧消息，或发送前已证实是空会话。
    $overlap = [Math]::Min($earlier.Count, $later.Count)
    for (; $overlap -gt 0; $overlap--) {
        $index = 0
        for (; $index -lt $overlap; $index++) {
            $old = $earlier[$earlier.Count-$overlap+$index]
            $current = $later[$index]
            if ($old.runtime_id -cne $current.runtime_id -or $old.class -cne $current.class -or $old.text -cne $current.text) { break }
        }
        if ($index -eq $overlap) { break }
    }
    if ($overlap -eq 0 -and ($earlier.Count -ne 0 -or -not $Before.empty_proven)) { return $false }

    $directions = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
    foreach ($row in $Snapshot.rows) {
        if (-not $row.runtime_id -or $directions.ContainsKey($row.runtime_id)) { return $false }
        $directions.Add($row.runtime_id, $row.sender)
    }
    $confirmed = $false
    for ($index=$overlap; $index -lt $later.Count; $index++) {
        $row = $later[$index]
        if ($previousIds.Contains($row.runtime_id)) { return $false }
        if ($row.class -cne 'mmui::ChatTextItemView' -or
            -not [string]::Equals($row.text, $Text, [StringComparison]::Ordinal)) { continue }
        $sender = $null
        if ($row.clipped -or -not $directions.TryGetValue($row.runtime_id, [ref]$sender)) { return $false }
        if ($sender -ceq 'peer') { continue }
        if ($sender -cne 'self' -or $confirmed) { return $false }
        $confirmed = $true
    }
    return $confirmed
}

Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WeixinCli.MessageSend' -Body {
    try { $request = [Console]::In.ReadToEnd() | ConvertFrom-Json }
    catch { Throw-DriverError 'UI_CHANGED' '微信发送请求格式不可用' }
    $text = [string]$request.text
    if (-not $request.target_name -or -not $text -or $text.Length -gt 500 -or $text -match '[\r\n]') {
        Throw-DriverError 'UI_CHANGED' '微信发送请求格式不可用'
    }
    $expectedAccount = [string]$request.account_fingerprint
    if ($expectedAccount) {
        if ($expectedAccount -cnotmatch '^[a-f0-9]{64}$' -or
            [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -ge [long]$request.expires_at_ms) {
            Throw-DriverError 'BLOCKED' '微信定时推送的执行许可已失效'
        }
        $session = Open-WeixinNativeSearchTarget -TargetName ([string]$request.target_name) -TargetType 'group' -VerifyGroupCandidate
        if ((Get-WeixinMarketingAccountFingerprint $session) -cne $expectedAccount) {
            Throw-DriverError 'BLOCKED' '当前登录微信账号与群绑定不一致'
        }
    } else {
        $session = Open-WeixinNativeSearchTarget -TargetName ([string]$request.target_name) -TargetType ([string]$request.target_type)
    }
    $composer = Get-WeixinSendComposer $session
    if ($composer.Text.Length -ne 0) { Throw-DriverError 'UI_CHANGED' '微信输入框已有草稿，请人工核对' }
    $view = Get-WeixinNativeRows $session
    $point = Find-WeixinSendComposerPoint $session $composer $view
    Assert-WeixinSameSendComposer $session $composer '' -PinBounds
    Send-WeixinPostMessageClick -Hwnd $session.Handle @point
    Start-Sleep -Milliseconds 200
    Assert-WeixinSameSendComposer $session $composer '' -RequireFocus
    $draft = @{ Clipboard=$null; PasteDispatched=$false; ConfirmedWrite=$false }
    try {
        Set-WeixinSendComposerText $session $composer $text $draft
        $before = Get-WeixinSendBottom $session
        Assert-WeixinSameSendComposer $session $composer $text -RequireFocus
        if ($expectedAccount -and [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -ge [long]$request.expires_at_ms) {
            Throw-DriverError 'BLOCKED' '微信定时推送的执行许可已失效'
        }
    } catch {
        $failure = $_
        try {
            if ($draft.ConfirmedWrite -or $draft.PasteDispatched) {
                $current = Get-WeixinSameSendComposer $session $composer -RequireFocus
                if ($current.Text.Length -gt 0 -and ($draft.ConfirmedWrite -or (Test-WeixinSendClipboardSource $draft.Clipboard))) {
                    $null = Clear-WeixinOwnSendDraft $session $current $text
                }
            }
        } catch {
            # 目标或编辑器变化时保留草稿，维持原来的发送前失败原因。
        }
        Release-WeixinSendClipboard $draft.Clipboard
        throw $failure
    }
    try {
        Send-WeixinPostMessageKey -Hwnd $session.Handle -Vk 0x0D -ScanCode 0x1C
        for ($i=0; $i -lt 8; $i++) {
            Start-Sleep -Milliseconds 200
            $current = Get-WeixinSendComposer $session
            if ($current.Id -cne $composer.Id -or $current.Text.Length -ne 0) { continue }
            $after = Get-WeixinSendBottom $session -WaitForReceipt
            if ($null -eq $after) { continue }
            $snapshot = Get-WeixinNativeMessageSnapshot -Session $session -ExpectedView $after
            if ($null -eq $snapshot) { continue }
            Assert-WeixinSameSendComposer $session $composer ''
            if (Test-WeixinSendNewMessage $before $after $text $snapshot) {
                return @{ target=$session.Title; title=$session.Title; verified=$true }
            }
        }
    } catch {
        Throw-DriverError 'EXECUTION_UNKNOWN' '微信发送结果无法确认，请人工核对，勿重复发送'
    } finally {
        # Keep acknowledgement polling independent from clipboard contention.
        Release-WeixinSendClipboard $draft.Clipboard
    }
    Throw-DriverError 'EXECUTION_UNKNOWN' '微信发送结果无法确认，请人工核对，勿重复发送'
}
