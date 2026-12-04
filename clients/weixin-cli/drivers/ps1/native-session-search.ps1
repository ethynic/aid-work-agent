# Dot-source after _common.ps1 and native-messages.ps1.

function Get-WeixinNativeSearchEdit($Session) {
    $focus = [Windows.Automation.AutomationElement]::FocusedElement
    if ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -ne $Session.Handle -or $null -eq $focus) { return }
    $item = $focus.Current
    if ($item.ProcessId -eq $Session.ProcessId -and $item.HasKeyboardFocus -and
        $item.ClassName -ceq 'mmui::XValidatorTextEdit' -and $item.ControlType -eq [Windows.Automation.ControlType]::Edit) {
        return $focus
    }
}

function Get-WeixinNativeSearchEditElement($Session) {
    # 搜索框元素（主窗口 UIA 子树里唯一、可见、进程匹配的 mmui::XValidatorTextEdit，
    # 2026-12-04 只读核对：Ctrl+F 面板打开/关闭时都是唯一一个）。数量不为 1 时不可核对。
    $edits = @(Get-WeixinNativeElements $Session.Handle ([Windows.Automation.AutomationElement]::ClassNameProperty) 'mmui::XValidatorTextEdit' |
        Where-Object { $_.Current.ProcessId -eq $Session.ProcessId -and -not $_.Current.IsOffscreen -and
            $_.Current.ControlType -eq [Windows.Automation.ControlType]::Edit })
    if ($edits.Count -ne 1) { Throw-DriverError 'UI_CHANGED' '微信搜索框不可核对' }
    return $edits[0]
}

function Get-WeixinNativeSearchEditValue($Session, $Edit) {
    # 搜索框全文回读（ValuePattern 可读全文）；拿不到 ValuePattern 时不可核对。
    $value = $null
    if ($null -eq $Edit -or -not $Edit.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$value)) {
        Throw-DriverError 'UI_CHANGED' '微信搜索框全文不可读'
    }
    return [string]$value.Current.Value
}

function Send-WeixinNativeSearchText($Session, [string]$Text, [scriptblock]$Guard) {
    # 搜索词逐字输入：系统 Unicode 按键（KEYEVENTF_UNICODE，不写剪贴板——剪贴板在
    # 普通用户机上会被远程桌面客户端、输入法等在内容变化后几十毫秒内打开，粘贴不可靠）。
    # 按 UTF-16 代码单元逐字发送，每个代码单元之前执行守卫（前台 + 搜索框焦点）；
    # 全部发出后以搜索框全文回读逐字相等为完成条件（不是投递返回）。
    $units = $Text.ToCharArray()
    for ($i = 0; $i -lt $units.Count; $i++) {
        if (-not (& $Guard)) {
            Throw-DriverError 'FOREGROUND_LOST' ('微信搜索词输入中断：已输入 ' + $i + '/' + $units.Count + ' 个字')
        }
        [void](Send-WeixinUnicodeChar -Char $units[$i] -ForegroundGuard $Guard)
        Start-Sleep -Milliseconds 20
    }
    $deadline = [DateTime]::UtcNow.AddMilliseconds(1500)
    $current = ''
    while ($true) {
        Start-Sleep -Milliseconds 40
        $current = Get-WeixinNativeSearchEditValue $Session (Get-WeixinNativeSearchEditElement $Session)
        if ([string]::Equals($current, $Text, [StringComparison]::Ordinal)) { return }
        if ([DateTime]::UtcNow -gt $deadline) { break }
    }
    Throw-DriverError 'UI_CHANGED' ('微信搜索词未完整落地：期望 ' + $Text.Length + ' 字，实际 ' + $current.Length + ' 字')
}

function Send-WeixinNativeSearchQuery($Session, [string]$Query) {
    # 候选搜索的查询输入：前置条件（面板已打开、搜索框有焦点）由调用方核对。
    # 逐字 WM_CHAR（Send-WeixinPostMessageText），每个字符之前核对前台与搜索框焦点；
    # 全部投递后回读搜索框全文，逐字相等才算输入完成。
    Send-WeixinPostMessageText -Hwnd $Session.Handle -Text $Query -BeforeEachChar {
        param([int]$TypedCount)
        if (-not ((Test-WeixinForeground $Session.Handle) -and $null -ne (Get-WeixinNativeSearchEdit $Session))) {
            Throw-DriverError 'FOREGROUND_LOST' ('微信查询输入中断：已输入 ' + $TypedCount + '/' + $Query.Length + ' 个字')
        }
    }
    $deadline = [DateTime]::UtcNow.AddMilliseconds(1500)
    $current = ''
    while ($true) {
        Start-Sleep -Milliseconds 40
        $current = Get-WeixinNativeSearchEditValue $Session (Get-WeixinNativeSearchEditElement $Session)
        if ([string]::Equals($current, $Query, [StringComparison]::Ordinal)) { return }
        if ([DateTime]::UtcNow -gt $deadline) { break }
    }
    Throw-DriverError 'UI_CHANGED' ('微信查询未完整落地：期望 ' + $Query.Length + ' 字，实际 ' + $current.Length + ' 字')
}

function Clear-WeixinNativeQueryLeak($Session, [string]$Query, $ComposerBefore) {
    # 查询输入失败后的漏字处置（故障第 9 行：失焦时查询字符会漏进当前聊天输入框成为草稿）。
    # 只有当 $ComposerBefore 存在、其 Text 为空、输入框运行时 ID 相同、且当前文本是本轮
    # 查询的真片段（长度小于查询且被查询包含）时才认定为本轮漏入，逐字退格清除并回读；
    # 其余情形不动（kept）。返回 none（输入框为空或不存在）| cleared | kept。
    $composer = Get-WeixinNativeComposer $Session
    if ($null -eq $composer -or [string]::IsNullOrEmpty($composer.Text)) { return 'none' }
    $text = [string]$composer.Text
    if ($null -eq $ComposerBefore -or -not [string]::IsNullOrEmpty([string]$ComposerBefore.Text) -or
        -not [string]::Equals($composer.Id, [string]$ComposerBefore.Id, [StringComparison]::Ordinal) -or
        $text.Length -ge $Query.Length -or -not $Query.Contains($text)) {
        return 'kept'
    }
    if (Clear-WeixinComposerByBackspace $Session $composer {
            param($value)
            $value.Length -lt $Query.Length -and $Query.Contains($value)
        }) {
        return 'cleared'
    }
    return 'kept'
}

function Reset-WeixinNativeSearchPanel($Session) {
    # 入口残留处置：已有真实搜索面板时走生产关闭路径并确认关闭。轮询上限与现有
    # 面板等待一致（8 次）。调用前提：主窗口已在前台。
    $overlay = Get-WeixinSearchOverlayHwnd
    if ($overlay -eq 0) { return }
    Close-WeixinSearchOverlay $overlay
    for ($i = 0; $i -lt 8; $i++) {
        Start-Sleep -Milliseconds 150
        if ((Get-WeixinSearchOverlayHwnd) -eq 0) { return }
    }
    Throw-DriverError 'UI_CHANGED' '微信已有的搜索面板无法关闭，请手动关闭后重试'
}

function Get-WeixinNativeElementIdAtPoint([int]$X, [int]$Y) {
    # 点击点命中核对：返回该物理坐标处 UIA 元素的运行时 ID 字符串，取不到返回 $null。
    try {
        $hit = [Windows.Automation.AutomationElement]::FromPoint([Windows.Point]::new($X, $Y))
        if ($null -eq $hit) { return }
        return ($hit.GetRuntimeId() -join '.')
    } catch { return }
}

function Select-WeixinNativeSearchCandidate($Nodes, $Session, [string]$TargetType, [switch]$VerifyGroupCandidate) {
    $section = ''
    $complete = $false
    $candidates = @()
    foreach ($node in $Nodes) {
        $row = $node.Current
        if ($row.ProcessId -ne $Session.ProcessId -or $row.ControlType -ne [Windows.Automation.ControlType]::ListItem) {
            Throw-DriverError 'UI_CHANGED' '微信搜索结果结构无法核对'
        }
        $label = [string]$row.Name
        if ($row.ClassName -ceq 'mmui::XTableCell' -and $label -cin @('最常使用','功能','联系人','群聊','聊天记录','搜索网络结果')) {
            $section = $label
            if ($section -cin @('聊天记录','搜索网络结果')) { $complete=$true; break }
            continue
        }
        # Recent results can include both groups and contacts. For a group, they
        # compete with results in 群聊; the opened conversation must still prove its type.
        $eligible = ($section -ceq '最常使用' -and $TargetType -cne 'other') -or
            ($TargetType -ceq 'friend' -and $section -ceq '联系人') -or
            ($TargetType -ceq 'group' -and $section -ceq '群聊') -or
            ($TargetType -ceq 'other' -and $section -ceq '功能')
        if ($row.ClassName -ceq 'mmui::SearchContentCellView' -and $section -and $row.AutomationId) {
            $exactName = [string]::Equals(($label -split '\r\n|\r|\n',2)[0], $Session.Title, [StringComparison]::Ordinal)
            $exactId = [string]::Equals($row.AutomationId, ('search_item_' + $Session.Title), [StringComparison]::Ordinal)
            if ($eligible -and ($exactName -or ($VerifyGroupCandidate -and $exactId))) {
                if ($row.IsOffscreen -or -not [string]::Equals($label, $Session.Title, [StringComparison]::Ordinal) -or -not $exactId) {
                    Throw-DriverError 'TARGET_AMBIGUOUS' '微信搜索同名结果无法核对'
                }
                $candidates += $node
            }
            continue
        }
        if (-not $eligible -and $section -and $row.ClassName -ceq 'mmui::XTableCell' -and
            $label -cmatch '^(查看更多|更多|查看全部|展开)') { continue }
        Throw-DriverError 'TARGET_AMBIGUOUS' '微信搜索结果有尚未核对的分组或候选'
    }
    if (-not $complete) { Throw-DriverError 'UI_CHANGED' '无法确认微信搜索结果已完整加载' }
    if ($candidates.Count -eq 0) { Throw-DriverError 'TARGET_NOT_FOUND' '微信搜索没有原生精确目标' }
    if ($candidates.Count -ne 1) { Throw-DriverError 'TARGET_AMBIGUOUS' '微信搜索存在多个同名目标' }
    return $candidates[0]
}

function Get-WeixinNativeSearchResult($Session, [int64]$Overlay, [string]$TargetType, [switch]$VerifyGroupCandidate) {
    $edit = Get-WeixinNativeSearchEdit $Session
    $value = $null
    if ($null -eq $edit -or -not $edit.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$value) -or
        -not [string]::Equals($value.Current.Value, $Session.Title, [StringComparison]::Ordinal) -or
        (Get-WeixinSearchOverlayHwnd) -ne $Overlay) {
        Throw-DriverError 'UI_CHANGED' '微信搜索关键词或面板已变化'
    }
    $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Overlay)
    if ($null -eq $root -or $root.Current.ProcessId -ne $Session.ProcessId -or $root.Current.ClassName -cne 'mmui::SearchContentPopover') {
        Throw-DriverError 'UI_CHANGED' '微信原生搜索面板无法核对'
    }
    $list = Get-WeixinNativeList @{Handle=$Overlay;ProcessId=$Session.ProcessId} 'search_list' 'mmui::XTableView'
    $nodes = $list.FindAll([Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition)
    $match = Select-WeixinNativeSearchCandidate $nodes $Session $TargetType -VerifyGroupCandidate:$VerifyGroupCandidate
    $bounds = $match.Current.BoundingRectangle
    $visible = [Windows.Rect]::Intersect($bounds,$list.Current.BoundingRectangle)
    $runtimeId = $match.GetRuntimeId() -join '.'
    if (-not $runtimeId -or $visible.IsEmpty -or $visible.Width -le 0 -or $visible.Height -le 0) {
        Throw-DriverError 'UI_CHANGED' '微信搜索目标在当前视口中不可核对'
    }
    return @{ Id=$runtimeId; Bounds=$visible }
}

function Open-WeixinNativeSearchTarget([string]$TargetName, [string]$TargetType, [switch]$VerifyGroupCandidate) {
    if ($TargetType -cnotin @('friend','group','other')) { Throw-DriverError 'TARGET_AMBIGUOUS' '微信目标类型无法核对' }
    $handle = Resolve-WeixinMainWindowHwnd
    $identity = Get-WindowIdentityByHwnd $handle
    if (-not (Test-WeixinMainIdentity $identity $handle)) { Throw-DriverError 'UI_CHANGED' '微信主窗口无法核对' }
    $session = @{Handle=$handle;ProcessId=$identity.ProcessId;Title=$TargetName}
    # 先激活再处置残留面板：残留面板只说明上次运行或用户留下，不该让入口永远失败。
    if (-not (Invoke-WeixinActivation $handle)) {
        Throw-DriverError 'FOREGROUND_LOST' '无法将微信主窗口激活到前台'
    }
    Reset-WeixinNativeSearchPanel $session
    $overlay = 0
    try {
        Send-WeixinKeyChord @('CTRL','F') { Test-WeixinForeground $handle }
        for ($i=0; $i -lt 8 -and -not $overlay; $i++) {
            Start-Sleep -Milliseconds 150
            $overlay = Get-WeixinSearchOverlayHwnd
        }
        if (-not $overlay -or (Get-WindowIdentityByHwnd $overlay).ProcessId -ne $session.ProcessId -or
            $null -eq (Get-WeixinNativeSearchEdit $session)) {
            Throw-DriverError 'UI_CHANGED' '微信原生搜索输入框不可用'
        }
        # 搜索词逐字输入，完成条件是搜索框全文回读相等。逐字守卫里不调用
        # Get-WeixinSearchOverlayHwnd（每次枚举全窗口 0.38–1.65 秒）。
        Send-WeixinNativeSearchText $session $TargetName {
            (Test-WeixinForeground $handle) -and $null -ne (Get-WeixinNativeSearchEdit $session)
        }
        Start-Sleep -Milliseconds 850
        $initial = Get-WeixinNativeSearchResult $session $overlay $TargetType -VerifyGroupCandidate:$VerifyGroupCandidate
        Start-Sleep -Milliseconds 150
        $candidate = Get-WeixinNativeSearchResult $session $overlay $TargetType -VerifyGroupCandidate:$VerifyGroupCandidate
        if ($candidate.Id -cne $initial.Id -or -not $candidate.Bounds.Equals($initial.Bounds)) {
            Throw-DriverError 'UI_CHANGED' '微信搜索结果仍在更新'
        }
        $x = [int]($candidate.Bounds.Left + $candidate.Bounds.Width/2)
        $y = [int]($candidate.Bounds.Top + $candidate.Bounds.Height/2)
        $hit = Get-WeixinNativeElementIdAtPoint $x $y
        if ($null -eq $hit -or $hit -cne $candidate.Id) {
            Throw-DriverError 'UI_CHANGED' '微信搜索目标的点击位置已变化'
        }
        Send-WeixinPostMessageClick -Hwnd $overlay -ScreenX $x -ScreenY $y
        for ($i=0; $i -lt 8; $i++) {
            # 选择搜索结果可能切换会话/关闭面板；前台被抢说明会话可能已切走，不能当成功。
            if (-not (Test-WeixinForeground $handle)) {
                Throw-DriverError 'FOREGROUND_LOST' '选择搜索结果后微信主窗口已不在前台，会话可能已切换'
            }
            Start-Sleep -Milliseconds 160
            if ((Get-WeixinSearchOverlayHwnd) -ne 0) { continue }
            $title = Get-WeixinNativeTitleInfo $session
            if (-not [string]::Equals($title.title,$TargetName,[StringComparison]::Ordinal)) { continue }
            if (($TargetType -ceq 'group') -ne $title.is_group) {
                Throw-DriverError 'TARGET_AMBIGUOUS' '打开后的微信会话类型与目标不一致'
            }
            $session.Identity = Get-WeixinNativeSelectedSessionId $session
            if ($session.Identity) { return $session }
        }
        Throw-DriverError 'UI_CHANGED' '选择后的微信会话没有原生身份凭据'
    } finally {
        if ($overlay -and (Get-WeixinSearchOverlayHwnd) -eq $overlay -and $null -ne (Get-WeixinNativeSearchEdit $session)) {
            try { Send-WeixinKeyChord @('ESC') { $null -ne (Get-WeixinNativeSearchEdit $session) } } catch {}
        }
    }
}
