# drivers/ps1/chat-search.ps1 — weixin_chat_search 驱动（只读）
# 激活微信主窗口 → 关闭残留搜索面板并确认搜索框为空 → PostMessage 点击搜索框 →
# 等搜索框实际获得键盘焦点 → 逐字 WM_CHAR 输入 query（每字前核对前台与搜索框焦点）→
# 回读搜索框全文与 query 逐字核对 → 找搜索结果 overlay 并 PrintWindow 截图到 %TEMP% →
# Kimi 视觉返回结果列表 → 关闭面板 → DRIVER_JSON 输出 items[{label, section, kind}]。
# 全文核对不通过时不截图、不调视觉；无结果 → TARGET_NOT_FOUND；
# 找不到 overlay / 单栏布局 → UI_CHANGED。
# 注意：本文件含中文，必须以 UTF-8 with BOM 保存。
param(
    [Parameter(Mandatory)][string]$Query,
    [ValidateSet('friend', 'group', 'any')][string]$Type = 'any',
    [ValidateRange(1, 20)][int]$Limit = 10
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$driverDir = Split-Path -Parent $MyInvocation.MyCommand.Path
. (Join-Path $driverDir '_common.ps1')
. (Join-Path $driverDir 'native-messages.ps1')
. (Join-Path $driverDir 'native-session-search.ps1')

function Invoke-WeixinChatSearch([string]$Query, [string]$Type, [int]$Limit) {
    $mainHwnd = Resolve-WeixinMainWindowHwnd
    # 搜索面板必须前台才会打开/保持；Kimi 抽取期间用户切走焦点面板会关闭 → UI_CHANGED 安全中止
    if (-not (Invoke-WeixinActivation $mainHwnd)) { Throw-DriverError 'FOREGROUND_LOST' '无法将微信主窗口激活到前台（搜索面板必须前台才会打开）' }
    Start-Sleep -Milliseconds 300
    Assert-WeixinTwoColumnLayout $mainHwnd
    $identity = Get-WindowIdentityByHwnd $mainHwnd
    if (-not (Test-WeixinMainIdentity $identity $mainHwnd)) { Throw-DriverError 'UI_CHANGED' '微信主窗口无法核对' }
    $session = @{Handle=$mainHwnd;ProcessId=$identity.ProcessId}

    # 残留处置：先关闭已有面板，再确认搜索框为空（点击不会自动清空残留查询）。
    Reset-WeixinNativeSearchPanel $session
    $leftover = Get-WeixinNativeSearchEditValue $session (Get-WeixinNativeSearchEditElement $session)
    if ($leftover.Length -ne 0) { Throw-DriverError 'UI_CHANGED' '微信搜索框有残留内容，请清空后重试' }
    $composerBefore = Get-WeixinNativeComposer $session

    $rect = New-Object WeixinProbeWin32+RECT
    [void][WeixinProbeWin32]::GetWindowRect([IntPtr]$mainHwnd, [ref]$rect)
    # 搜索框固定相对位置（两栏布局下）。点击不会自动清空残留文本，残留已在上面核对排除；
    # 不用退格清空搜索框（清空瞬间面板自动关闭且再输入不重开）。
    Send-WeixinPostMessageClick -Hwnd $mainHwnd -ScreenX ($rect.Left + 335) -ScreenY ($rect.Top + 110)

    # 以 50 毫秒间隔等待「前台是主窗口且搜索框拥有键盘焦点」，最长 1500 毫秒。
    # 超时不投递任何字符（失焦时投递会把查询字符漏进当前聊天的输入框成为草稿）。
    $focusReady = $false
    $deadline = [DateTime]::UtcNow.AddMilliseconds(1500)
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 50
        if ((Test-WeixinForeground $mainHwnd) -and $null -ne (Get-WeixinNativeSearchEdit $session)) { $focusReady = $true; break }
    }
    if (-not $focusReady) {
        if (-not (Test-WeixinForeground $mainHwnd)) {
            Throw-DriverError 'FOREGROUND_LOST' '点击搜索框后微信主窗口已不在前台，搜索框未获得输入焦点'
        }
        Throw-DriverError 'UI_CHANGED' '点击后微信搜索框未获得输入焦点'
    }
    $leftover = Get-WeixinNativeSearchEditValue $session (Get-WeixinNativeSearchEditElement $session)
    if ($leftover.Length -ne 0) { Throw-DriverError 'UI_CHANGED' '微信搜索框在获得焦点后仍有残留内容，请清空后重试' }

    try {
        Send-WeixinNativeSearchQuery $session $Query
    } catch {
        $raw = [string]$_.Exception.Message
        if ($raw -match '^WXDRIVE\|([A-Z_]+)\|([\s\S]*)$') {
            $code = $Matches[1]
            $message = $Matches[2]
            $leak = Clear-WeixinNativeQueryLeak $session $Query $composerBefore
            if ($leak -eq 'cleared') {
                Throw-DriverError $code ($message + '；已清除漏入微信输入框的查询字符')
            }
            if ($leak -eq 'kept') {
                $composerNow = Get-WeixinNativeComposer $session
                $left = if ($null -ne $composerNow) { [string]$composerNow.Text.Length } else { '0' }
                Throw-DriverError $code ($message + '；微信输入框留有 ' + $left + ' 个字符，请人工核对')
            }
            throw
        }
        throw
    }

    Start-Sleep -Milliseconds 1500

    $overlayHwnd = Get-WeixinSearchOverlayHwnd
    if ($overlayHwnd -eq 0) { Throw-DriverError 'UI_CHANGED' '未找到搜索结果面板（前台被切走会关闭面板，或布局已变化）' }
    $shotPath = Join-Path $env:TEMP 'weixin-driver-chat-search-overlay.png'
    Get-WeixinWindowSnapshot $overlayHwnd $shotPath | Out-Null

    # 注意：「最常使用」分组同时可能含好友和群（2026-08-27 实测哈尼群在该分组），
    # 类型不能按分组名过滤，要靠头像形态（拼图头像=群，单头像=好友）逐项判断。
    $listSys = @"
You are a result-list extractor for WeChat desktop search.
Input image: a capture of the WeChat SEARCH RESULT PANEL window (the dropdown list that appears after typing in the search box). Margins may be black (transparent areas).
Task: list all OPENABLE CHAT TARGETS in the panel, in top-to-bottom order. Include items under sections such as 最常使用/功能/联系人/群聊. EXCLUDE everything under 聊天记录 (history matches) and 搜索网络结果 (web-search suggestions).
For each item return:
- label: the item display text
- section: the section header it belongs to (最常使用/功能/联系人/群聊/other)
- kind: "group" if the avatar is a grid of multiple small avatars (a group chat), "friend" if it is a single-person avatar, "other" otherwise (e.g. a function icon like 文件传输助手)
Return ONLY a single JSON object, no markdown, no explanation:
{"items": [{"label": "<item text>", "section": "<section>", "kind": "group|friend|other"}]}
If the panel has no such items, return {"items": []}.
"@
    $r = Invoke-KimiVision -ImagePath $shotPath -SystemPrompt $listSys -UserText ("Query word: $Query. Extract the full result list as JSON.") -ArtifactPrefix 'weixin-driver-chat-search'

    # 关闭面板（best-effort，不影响结果正确性）
    Close-WeixinSearchOverlay $overlayHwnd

    $items = @($r.items)
    if ($Type -eq 'friend') { $items = @($items | Where-Object { [string]$_.kind -eq 'friend' }) }
    elseif ($Type -eq 'group') { $items = @($items | Where-Object { [string]$_.kind -eq 'group' }) }
    if ($items.Count -eq 0) { Throw-DriverError 'TARGET_NOT_FOUND' ("搜索「" + $Query + "」没有匹配结果") }
    if ($items.Count -gt $Limit) { $items = @($items[0..($Limit - 1)]) }
    $out = @($items | ForEach-Object { @{ label = [string]$_.label; section = [string]$_.section; kind = [string]$_.kind } })
    return @{ query = $Query; type = $Type; items = $out }
}

Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WeixinCli.ChatSearch' -Body {
    Invoke-WeixinChatSearch -Query $Query -Type $Type -Limit $Limit
}
