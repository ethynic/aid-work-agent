$script:WeixinExpectedPathSuffix = 'Weixin.exe'
$script:WeixinPluginPathSegment = '\Tencent\xwechat\xplugin\plugins\RadiumWMPF\'
$script:WeixinPluginRoot = if ($env:APPDATA) {
    (Join-Path $env:APPDATA 'Tencent\xwechat\xplugin\plugins\RadiumWMPF').Replace('/', '\').TrimEnd('\') + '\'
} else { $null }
$script:WeixinTitle = [string]([char]0x5FAE) + [char]0x4FE1
$script:MobilePattern = '(?<!\d)1[3-9]\d{9}(?!\d)'
# 带中国大陆区号的固定电话（可带分机）；Python 侧
# association_profile_extractor._LANDLINE_RE 必须与这里是同一条正则字符串。
$script:LandlinePattern = '(?<!\d)\(?(0(?:10|2[0-57-9]|[3-9]\d{2}))\)?[\s\-]?(\d{7,8}|\d{3,4}[\s\-]\d{4})(?:\s*(?:转|ext\.?|分机|-)\s*(\d{1,6}))?(?!\d)'

function Test-WeixinExecutablePath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    return $Path.Replace('/', '\').Trim().EndsWith(
        "\$script:WeixinExpectedPathSuffix", [StringComparison]::OrdinalIgnoreCase)
}

function Select-WeixinMainWindow {
    param([Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Candidates)
    $matches = @($Candidates | Where-Object {
        $_.Visible -eq $true -and [int64]$_.Hwnd -ne 0 -and
        [int64]$_.MainWindowHwnd -eq [int64]$_.Hwnd -and
        (Test-WeixinExecutablePath ([string]$_.ProcessPath))
    })
    if ($matches.Count -eq 0) { throw 'WX_WINDOW_NOT_FOUND' }
    if ($matches.Count -ne 1) { throw 'WX_WINDOW_AMBIGUOUS' }
    $matches[0]
}

function Test-WeixinForegroundIdentity {
    param([Parameter(Mandatory)][object]$Identity, [Parameter(Mandatory)][int64]$MainHwnd)
    if ([int64]$Identity.Hwnd -eq $MainHwnd) { return $true }
    $path = ([string]$Identity.ProcessPath).Replace('/', '\').Trim()
    if ([string]::IsNullOrWhiteSpace($path)) { return $false }
    return -not [string]::IsNullOrWhiteSpace($script:WeixinPluginRoot) -and
        $path.StartsWith($script:WeixinPluginRoot, [StringComparison]::OrdinalIgnoreCase) -and
        $path.IndexOf($script:WeixinPluginPathSegment, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
        [IO.Path]::GetFileName($path).Equals('WeChatAppEx.exe', [StringComparison]::OrdinalIgnoreCase) -and
        [string]$Identity.ClassName -eq 'Chrome_WidgetWin_0' -and
        [string]$Identity.Title -eq $script:WeixinTitle
}

function Test-WeixinMainIdentity {
    param(
        [AllowNull()][object]$Identity,
        [int64]$MainHwnd
    )
    return $null -ne $Identity -and
        [int64]$Identity.Hwnd -eq $MainHwnd -and
        (Test-WeixinExecutablePath ([string]$Identity.ProcessPath)) -and
        [string]$Identity.ClassName -eq 'Qt51514QWindowIcon' -and
        [string]$Identity.Title -eq $script:WeixinTitle
}

function Test-FreshWeixinPluginIdentity {
    param(
        [AllowNull()][object]$Identity,
        [int64]$ClosedPluginHwnd,
        [int64]$MainHwnd
    )
    if (-not $Identity) { return $false }
    $candidateHwnd = [int64]$Identity.Hwnd
    return $candidateHwnd -ne $ClosedPluginHwnd -and
        $candidateHwnd -ne $MainHwnd -and
        (Test-WeixinForegroundIdentity $Identity $MainHwnd)
}

function New-WeixinWindowSession {
    param(
        [Parameter(Mandatory)][int64]$MainHwnd,
        [AllowEmptyCollection()][int64[]]$PreexistingPluginHwnds = @()
    )
    $preexisting = [Collections.Generic.HashSet[int64]]::new()
    foreach ($hwnd in $PreexistingPluginHwnds) { [void]$preexisting.Add([int64]$hwnd) }
    [pscustomobject]@{
        MainHwnd = $MainHwnd
        PreexistingPluginHwnds = $preexisting
        OwnedPluginHwnds = [Collections.Generic.HashSet[int64]]::new()
        ListHwnd = [int64]0
        CurrentHwnd = [int64]0
        LastReturnUsedIndependentDetail = $false
        NaturallyClosed = $false
    }
}

function Add-WeixinWindowSessionForeground {
    param(
        [Parameter(Mandatory)][object]$Session,
        [AllowNull()][object]$Identity,
        [ValidateSet('list','detail')][string]$Role,
        [switch]$AllowPreexisting
    )
    if (
        $AllowPreexisting -and (
            $Role -ne 'list' -or
            [int64]$Session.ListHwnd -ne 0 -or
            [int64]$Session.CurrentHwnd -ne 0 -or
            $Session.OwnedPluginHwnds.Count -ne 0
        )
    ) { throw 'ALLOW_PREEXISTING_INVALID' }
    if (
        $null -eq $Identity -or
        [int64]$Identity.Hwnd -eq [int64]$Session.MainHwnd -or
        -not (Test-WeixinForegroundIdentity $Identity ([int64]$Session.MainHwnd))
    ) { throw 'INPUT_FOCUS_LOST' }
    $hwnd = [int64]$Identity.Hwnd
    if (
        -not $AllowPreexisting -and
        $Session.PreexistingPluginHwnds.Contains($hwnd) -and
        -not $Session.OwnedPluginHwnds.Contains($hwnd)
    ) { throw 'PREEXISTING_PLUGIN_REJECTED' }
    [void]$Session.OwnedPluginHwnds.Add($hwnd)
    if ($Role -eq 'list') { $Session.ListHwnd = $hwnd }
    $Session.CurrentHwnd = $hwnd
    return $Identity
}

function Invoke-WeixinWindowSessionReturnToList {
    param(
        [Parameter(Mandatory)][object]$Session,
        [Parameter(Mandatory)][scriptblock]$GetForegroundIdentity,
        [Parameter(Mandatory)][scriptblock]$SendChord,
        [Parameter(Mandatory)][scriptblock]$SleepMilliseconds,
        [AllowNull()][scriptblock]$GetWindowIdentityByHwnd,
        [AllowNull()][scriptblock]$IsWindow,
        [AllowNull()][scriptblock]$ActivateWindow
    )
    if ([int64]$Session.ListHwnd -eq 0) { throw 'SESSION_LIST_WINDOW_MISSING' }
    $current = & $GetForegroundIdentity
    if (
        $null -eq $current -or
        -not $Session.OwnedPluginHwnds.Contains([int64]$current.Hwnd) -or
        -not (Test-WeixinForegroundIdentity $current ([int64]$Session.MainHwnd))
    ) { throw 'FOREGROUND_LOST' }
    $usedIndependentDetail = [int64]$current.Hwnd -ne [int64]$Session.ListHwnd
    # 微信搜一搜的详情页无论同窗口还是独立窗口，关闭都用 Ctrl+W。
    # Alt+Left 只是浏览器式后退，在微信搜一搜中不会关闭详情页。
    & $SendChord @('CTRL','W')
    & $SleepMilliseconds
    $returned = & $GetForegroundIdentity
    if (
        $usedIndependentDetail -and
        (Test-WeixinMainIdentity $returned ([int64]$Session.MainHwnd)
    )) {
        try {
            if (
                $null -eq $GetWindowIdentityByHwnd -or
                $null -eq $IsWindow -or
                $null -eq $ActivateWindow
            ) { throw 'RECOVERY_FAILED' }
            $listExists = [bool](& $IsWindow ([int64]$Session.ListHwnd))
            if (-not $listExists) {
                foreach ($ownedHwnd in $Session.OwnedPluginHwnds) {
                    if ([bool](& $IsWindow ([int64]$ownedHwnd))) {
                        throw 'RECOVERY_FAILED'
                    }
                }
                $Session.CurrentHwnd = [int64]0
                $Session.ListHwnd = [int64]0
                $Session.LastReturnUsedIndependentDetail = $true
                $Session.NaturallyClosed = $true
                return [int64]0
            }
            $listIdentity = & $GetWindowIdentityByHwnd ([int64]$Session.ListHwnd)
            if (
                $null -eq $listIdentity -or
                [int64]$listIdentity.Hwnd -ne [int64]$Session.ListHwnd -or
                -not $Session.OwnedPluginHwnds.Contains([int64]$listIdentity.Hwnd) -or
                -not (Test-WeixinForegroundIdentity `
                    $listIdentity ([int64]$Session.MainHwnd)) -or
                -not [bool](& $ActivateWindow ([int64]$Session.ListHwnd))
            ) { throw 'RECOVERY_FAILED' }
        } catch { throw 'RECOVERY_FAILED' }
        & $SleepMilliseconds
        $returned = & $GetForegroundIdentity
    }
    if (
        $null -eq $returned -or
        [int64]$returned.Hwnd -ne [int64]$Session.ListHwnd -or
        -not (Test-WeixinForegroundIdentity $returned ([int64]$Session.MainHwnd))
    ) { throw 'RECOVERY_FAILED' }
    $Session.CurrentHwnd = [int64]$Session.ListHwnd
    $Session.LastReturnUsedIndependentDetail = $usedIndependentDetail
    return [int64]$Session.ListHwnd
}

function Test-WeixinReadableDetailCopy {
    param([AllowEmptyString()][string]$DetailText, [AllowEmptyString()][string]$ResultText)
    if ([string]::IsNullOrWhiteSpace($DetailText)) { return $false }
    if (
        -not [string]::IsNullOrWhiteSpace($ResultText) -and
        [string]::Equals(
            $DetailText.Trim(), $ResultText.Trim(), [StringComparison]::Ordinal)
    ) { return $false }
    if (Test-ResultPageEvidence $DetailText $ResultText) { return $false }
    return $true
}

function Test-WeixinDetailOpened {
    param([string]$BeforeHash, [string]$AfterHash)
    return -not [string]::IsNullOrWhiteSpace($BeforeHash) -and
        -not [string]::IsNullOrWhiteSpace($AfterHash) -and
        -not [string]::Equals($BeforeHash, $AfterHash, [StringComparison]::Ordinal)
}

function Get-WeixinCollectStatus {
    param(
        [AllowNull()][object]$FoundJudge,
        [bool]$RecoveryUnavailable,
        [int]$Checked,
        [int]$Limit,
        [int]$Failures
    )
    if ($FoundJudge) { return 'found' }
    if (-not $RecoveryUnavailable -and $Checked -ge $Limit -and $Failures -eq 0) {
        return 'not_found'
    }
    return 'inconclusive'
}

# 最终汇总工件的来源标记：仅当生效判定是「来自列表的座机备选」时，
# 标记 result_page_unbounded，extract-mobile 据此复核列表工件正文；
# 详情阶段判出的座机/手机仍靠 records 正文复核，不标列表来源。
function Get-WeixinFoundResultSource {
    param(
        [AllowNull()][object]$FoundJudge,
        [AllowNull()][object]$LandlineJudge,
        [bool]$LandlineFromList
    )
    if (-not $LandlineFromList) { return $null }
    if ($FoundJudge) { return $null }
    if (-not $LandlineJudge) { return $null }
    return 'result_page_unbounded'
}

function Wait-WeixinDetailSettled {
    param(
        [Parameter(Mandatory)][scriptblock]$ForegroundGuard,
        [Parameter(Mandatory)][scriptblock]$SleepMilliseconds,
        # 失焦时的一次受限前台恢复，返回是否恢复成功；整段等待内最多使用一次。
        [AllowNull()][scriptblock]$RestoreForeground,
        [ValidateRange(1,30000)][int]$DelayMilliseconds = 5000,
        [ValidateRange(50,5000)][int]$SegmentMilliseconds = 500
    )
    # 盲睡改为分段：每段之前核对前台，失焦时最多做一次受限恢复；
    # 恢复失败、第二次失焦或没有恢复手段时立即按致命错误处理。
    $remaining = $DelayMilliseconds
    $restoreUsed = $false
    while ($remaining -gt 0) {
        if (-not (& $ForegroundGuard)) {
            if (
                $null -eq $RestoreForeground -or
                $restoreUsed -or
                -not [bool](& $RestoreForeground) -or
                -not (& $ForegroundGuard)
            ) { throw 'FOREGROUND_LOST' }
            $restoreUsed = $true
        }
        $segment = [Math]::Min($remaining, $SegmentMilliseconds)
        & $SleepMilliseconds $segment
        $remaining -= $segment
    }
    if (-not (& $ForegroundGuard)) { throw 'FOREGROUND_LOST' }
}

function Close-WeixinWindowSession {
    param(
        [Parameter(Mandatory)][object]$Session,
        [Parameter(Mandatory)][scriptblock]$CloseWindow
    )
    $failures = New-Object Collections.Generic.List[string]
    $targets = @($Session.OwnedPluginHwnds | Sort-Object {
        if ([int64]$_ -eq [int64]$Session.ListHwnd) { 1 } else { 0 }
    })
    foreach ($target in $targets) {
        try {
            $result = & $CloseWindow ([int64]$target)
            if (-not $result -or $result.session_closed -ne $true) {
                $failures.Add('SESSION_CLEANUP_FAILED')
            }
        } catch {
            $code = if ($_.Exception.Message -match '^[A-Z][A-Z0-9_]+$') {
                $_.Exception.Message
            } else { 'SESSION_CLEANUP_FAILED' }
            $failures.Add($code)
        }
    }
    [pscustomobject]@{
        session_closed = $failures.Count -eq 0
        error_codes = @($failures)
        closed_targets = @($targets)
    }
}

function Get-WeixinRecoveryEvidenceOutcome {
    param(
        [Parameter(Mandatory)][object]$Session,
        [Parameter(Mandatory)][bool]$EvidenceVerified
    )
    if ($EvidenceVerified) { return 'continue' }
    if ($Session.LastReturnUsedIndependentDetail) { return 'cleanup' }
    throw 'RECOVERY_FAILED'
}

function Close-WeixinPluginSession {
    param(
        [Parameter(Mandatory)][int64]$PluginHwnd,
        [Parameter(Mandatory)][int64]$MainHwnd,
        [Parameter(Mandatory)][scriptblock]$GetWindowIdentity,
        [Parameter(Mandatory)][scriptblock]$IsWindow,
        [Parameter(Mandatory)][scriptblock]$IsWindowVisible,
        [Parameter(Mandatory)][scriptblock]$GetForegroundHwnd,
        [Parameter(Mandatory)][scriptblock]$ActivateWindow,
        [Parameter(Mandatory)][scriptblock]$RequestCloseWindow,
        [Parameter(Mandatory)][scriptblock]$SleepMilliseconds,
        [int]$PollAttempts = 50
    )
    try {
        $pluginExists = [bool](& $IsWindow $PluginHwnd)
        if ($pluginExists) {
            $pluginIdentity = & $GetWindowIdentity $PluginHwnd
            if (
                -not $pluginIdentity -or
                [int64]$pluginIdentity.Hwnd -ne $PluginHwnd -or
                -not (Test-WeixinForegroundIdentity $pluginIdentity $MainHwnd) -or
                $PluginHwnd -eq $MainHwnd
            ) {
                throw 'PLUGIN_IDENTITY_INVALID'
            }
            $pluginClosed = $false
            $pluginHidden = -not [bool](& $IsWindowVisible $PluginHwnd)
            if (-not $pluginHidden) {
                if (-not [bool](& $RequestCloseWindow $PluginHwnd)) {
                    throw 'PLUGIN_CLOSE_REJECTED'
                }
                for ($attempt = 0; $attempt -lt $PollAttempts; $attempt++) {
                    if (-not [bool](& $IsWindow $PluginHwnd)) {
                        $pluginClosed = $true
                        break
                    }
                    if (-not [bool](& $IsWindowVisible $PluginHwnd)) {
                        $pluginHidden = $true
                        break
                    }
                    & $SleepMilliseconds 100
                }
            }
            if (-not $pluginClosed -and -not $pluginHidden) {
                throw 'PLUGIN_CLOSE_TIMEOUT'
            }
        }

        if (-not [bool](& $IsWindow $MainHwnd) -or -not [bool](& $IsWindowVisible $MainHwnd)) {
            throw 'MAIN_WINDOW_MISSING'
        }
        $mainIdentity = & $GetWindowIdentity $MainHwnd
        if (-not (Test-WeixinMainIdentity $mainIdentity $MainHwnd)) {
            throw 'MAIN_WINDOW_UNTRUSTED'
        }
        if (-not (& $ActivateWindow $MainHwnd)) { throw 'MAIN_ACTIVATION_FAILED' }
        if ([int64](& $GetForegroundHwnd) -ne $MainHwnd) {
            throw 'MAIN_FOREGROUND_NOT_RESTORED'
        }
        return [pscustomobject]@{ session_closed=$true; main_hwnd=$MainHwnd }
    } catch {
        # 保留无敏感信息的稳定底层错误码，调用方才能判断是插件关闭、主窗口
        # 激活还是前台恢复失败；不要把所有故障压平为同一个清理错误。
        if ($_.Exception.Message -match '^[A-Z][A-Z0-9_]+$') { throw }
        throw 'SESSION_CLEANUP_FAILED'
    }
}

function Complete-WeixinPluginSession {
    param(
        [Parameter(Mandatory)][ref]$Completed,
        [Parameter(Mandatory)][scriptblock]$Cleanup
    )
    if ([bool]$Completed.Value) {
        return [pscustomobject]@{ session_closed=$true; already_closed=$true }
    }
    $result = & $Cleanup
    if (-not $result -or $result.session_closed -ne $true) {
        throw 'SESSION_CLEANUP_FAILED'
    }
    $Completed.Value = $true
    return $result
}

function Close-WeixinStalePluginWindows {
    param(
        [AllowEmptyCollection()][int64[]]$Hwnds = @(),
        [Parameter(Mandatory)][scriptblock]$RequestCloseWindow,
        [Parameter(Mandatory)][scriptblock]$IsWindowVisible,
        [AllowNull()][scriptblock]$SleepMilliseconds =
            { param($ms) Start-Sleep -Milliseconds $ms },
        [ValidateRange(100,10000)][int]$TimeoutMilliseconds = 1500,
        [ValidateRange(10,1000)][int]$PollMilliseconds = 50
    )
    # 会话开始前的残留插件窗口清理：上层停止/超时会直接结束本进程，finally 的
    # 窗口清理不执行，搜一搜窗口残留；微信复用残留窗口不新开，下一次会话必因
    # 「找不到新插件窗口」失败。对每个 hwnd 发一次 WM_CLOSE，≤TimeoutMilliseconds
    # 每 PollMilliseconds 轮询等它们全部不可见或已销毁。请求被拒绝的窗口不轮询。
    # 任何异常都不外抛：关闭失败而残留的窗口由调用方重新计入基线，走既有
    # UNTRUSTED 失败路径。返回三个句柄列表：已请求关闭、请求被拒绝、超时仍可见。
    $closeRequested = [Collections.Generic.List[int64]]::new()
    $closeRejected = [Collections.Generic.List[int64]]::new()
    $stillVisible = [Collections.Generic.List[int64]]::new()
    try {
        $pending = [Collections.Generic.List[int64]]::new()
        foreach ($hwnd in $Hwnds) {
            $staleHwnd = [int64]$hwnd
            if ([bool](& $RequestCloseWindow $staleHwnd)) {
                $closeRequested.Add($staleHwnd)
                $pending.Add($staleHwnd)
            } else {
                $closeRejected.Add($staleHwnd)
            }
        }
        if ($pending.Count -gt 0) {
            $closeClock = [Diagnostics.Stopwatch]::StartNew()
            while ($true) {
                $remaining = [Collections.Generic.List[int64]]::new()
                foreach ($hwnd in $pending) {
                    if ([bool](& $IsWindowVisible $hwnd)) { $remaining.Add($hwnd) }
                }
                if ($remaining.Count -eq 0) { break }
                if ($closeClock.ElapsedMilliseconds -ge $TimeoutMilliseconds) {
                    foreach ($hwnd in $remaining) { $stillVisible.Add($hwnd) }
                    break
                }
                if ($SleepMilliseconds) { & $SleepMilliseconds $PollMilliseconds }
            }
        }
    } catch {}
    [pscustomobject]@{
        close_requested = @($closeRequested)
        close_rejected = @($closeRejected)
        still_visible = @($stillVisible)
    }
}

function Test-OrRestoreTrustedForeground {
    param(
        [Parameter(Mandatory)][scriptblock]$Guard,
        [Parameter(Mandatory)][scriptblock]$Activate,
        [Parameter(Mandatory)][scriptblock]$Pause
    )
    if (& $Guard) { return $true }
    if (-not (& $Activate)) { return $false }
    & $Pause
    return [bool](& $Guard)
}

function Invoke-LimitedTrustedOpen {
    param(
        [Parameter(Mandatory)][scriptblock]$OpenAttempt,
        [Parameter(Mandatory)][scriptblock]$Verify,
        [int]$MaxAttempts = 2,
        # OpenAttempt 抛出的可整体重开错误：记录后重试一次；其余错误直接向上传播。
        [AllowEmptyCollection()][string[]]$RetryableOpenErrors = @(
            'OVERLAY_NOT_OPEN','OPEN_ENTRY_NOT_FOCUSED','SOUYISOU_WINDOW_UNTRUSTED'
        )
    )
    if ($MaxAttempts -lt 1 -or $MaxAttempts -gt 2) { throw 'OPEN_ATTEMPTS_INVALID' }
    $lastOpenError = $null
    for ($attempt = 0; $attempt -lt $MaxAttempts; $attempt++) {
        try {
            & $OpenAttempt
        } catch {
            if ($_.Exception.Message -notin $RetryableOpenErrors) { throw }
            $lastOpenError = $_.Exception.Message
            continue
        }
        $identity = & $Verify
        if ($identity) { return $identity }
    }
    if ($lastOpenError) { throw $lastOpenError }
    throw 'SOUYISOU_WINDOW_UNTRUSTED'
}

function Invoke-SafeKeyChord {
    param(
        [object[]]$Keys,
        # 把整组有序组合键（按下 + 逆序抬起）作为一次系统输入投递，返回未投递的事件数（0=完整）。
        [Parameter(Mandatory)][scriptblock]$ChordEvent,
        [AllowNull()][scriptblock]$Pause,
        [AllowNull()][scriptblock]$ForegroundGuard
    )
    if ($ForegroundGuard -and -not (& $ForegroundGuard)) { throw 'FOREGROUND_LOST' }
    $unsent = [int](& $ChordEvent ([string[]]$Keys))
    if ($unsent -gt 0) {
        # 数量进 diag 日志；对外只暴露稳定错误码（顶层 catch 依赖 ^[A-Z][A-Z0-9_]+$）。
        Add-Content -Path (Join-Path ([IO.Path]::GetTempPath()) 'wechat_diag.log') `
            -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] SendInput partial delivery: unsent=$unsent keys=$($Keys.Count)"
        throw 'KEY_DELIVERY_INCOMPLETE'
    }
    if ($Pause) { & $Pause }
}

function Invoke-SafeMouseClick {
    param(
        # 成对投递左键按下+抬起，返回 "complete"/"released"/"incomplete"。
        [Parameter(Mandatory)][scriptblock]$ClickEvent,
        # 投递前核对：前台仍是目标窗口、光标位置与预期一致、落点最上层窗口归属于目标窗口。
        [Parameter(Mandatory)][scriptblock]$HitGuard
    )
    if (-not [bool](& $HitGuard)) { throw 'CLICK_TARGET_LOST' }
    $delivery = [string](& $ClickEvent)
    if ($delivery -eq 'incomplete') { throw 'MOUSE_DELIVERY_INCOMPLETE' }
}

function Invoke-WeixinVerifiedClipboardCopy {
    param(
        # 有序组合键投递：param($keys)
        [Parameter(Mandatory)][scriptblock]$SendChord,
        # 当前前台仍是目标插件窗口则返回 $true
        [Parameter(Mandatory)][scriptblock]$ForegroundGuard,
        # 失焦时的一次受限前台恢复，返回是否恢复成功；不传则不恢复
        [AllowNull()][scriptblock]$RestoreForeground,
        # 复制前清空剪贴板（序号基线在清空之后记录）
        [Parameter(Mandatory)][scriptblock]$ClearClipboard,
        # 剪贴板序号
        [Parameter(Mandatory)][scriptblock]$GetSequence,
        # 剪贴板所有者进程名（含 .exe）；无所有者返回 $null
        [Parameter(Mandatory)][scriptblock]$GetOwnerProcessName,
        # 读取 Unicode 文本；暂时读不到返回空字符串
        [Parameter(Mandatory)][scriptblock]$ReadText,
        [string[]]$TrustedOwnerProcesses = @('WeChatAppEx.exe','Weixin.exe'),
        [ValidateRange(100,10000)][int]$WaitMilliseconds = 1200,
        [ValidateRange(5,500)][int]$PollMilliseconds = 40,
        [ValidateRange(1,3)][int]$MaxAttempts = 2,
        [hashtable]$Diagnostics = @{}
    )
    # 返回 @{ ok=$true; text=…; sequence=…; attempts=… } 或 @{ ok=$false; reason=…; attempts=…; text='' }
    $lastAttempt = 0
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        $lastAttempt = $attempt
        if (-not [bool](& $ForegroundGuard)) {
            if ($null -eq $RestoreForeground -or -not [bool](& $RestoreForeground) -or -not [bool](& $ForegroundGuard)) {
                return [pscustomobject]@{ ok=$false; reason='FOREGROUND_LOST'; attempts=$attempt; text=''; sequence=$null }
            }
            # 计数器而非布尔：copy_summary 要报告本次会话累计恢复次数。
            $Diagnostics.foreground_restored = 1 + [int]$Diagnostics.foreground_restored
        }
        $reason = $null
        try { & $ClearClipboard } catch { $reason = 'CLIPBOARD_CLEAR_FAILED' }
        if (-not $reason) {
            $baseline = [uint32](& $GetSequence)
            & $SendChord @('CTRL','A')
            & $SendChord @('CTRL','C')
            $clock = [Diagnostics.Stopwatch]::StartNew()
            $seenSequence = $null
            $owner = $null
            while ($clock.ElapsedMilliseconds -lt $WaitMilliseconds) {
                $sequence = [uint32](& $GetSequence)
                if ($null -eq $seenSequence) {
                    if ($sequence -eq $baseline) { Start-Sleep -Milliseconds $PollMilliseconds; continue }
                    $seenSequence = $sequence
                    $owner = & $GetOwnerProcessName
                    # 其他进程接管剪贴板：来源不明，直接退出，不重试。
                    if ($owner -and @($TrustedOwnerProcesses) -notcontains [string]$owner) { $reason = 'clipboard_owner_foreign'; break }
                } elseif ($sequence -ne $seenSequence) {
                    # 读取期间序号被推进，本次证据作废；同一目标仍可核对时由外层重选重复制一次。
                    $reason = 'clipboard_generation_changed'; break
                }
                $text = [string](& $ReadText)
                if ([uint32](& $GetSequence) -ne $seenSequence) { $reason = 'clipboard_generation_changed'; break }
                if (-not [string]::IsNullOrEmpty($text)) {
                    $Diagnostics.copy_attempt = $attempt
                    $Diagnostics.clipboard_owner = $owner
                    return [pscustomobject]@{ ok=$true; reason=''; attempts=$attempt; text=$text; sequence=$seenSequence }
                }
                Start-Sleep -Milliseconds $PollMilliseconds
            }
            if (-not $reason) { $reason = 'copy_unconfirmed' }
        }
        $Diagnostics.last_copy_failure = $reason
        if ($reason -eq 'clipboard_owner_foreign') { break }
    }
    [pscustomobject]@{ ok=$false; reason=$reason; attempts=$lastAttempt; text=''; sequence=$null }
}

function Restore-WeixinOriginalClipboard {
    param(
        [AllowNull()][object]$Original,
        # $Original 为 $null 时清空剪贴板
        [Parameter(Mandatory)][scriptblock]$Clear,
        # param($data) 写回原剪贴板数据对象
        [Parameter(Mandatory)][scriptblock]$Set,
        [ValidateRange(1,10)][int]$MaxAttempts = 5,
        [ValidateRange(0,1000)][int]$RetryDelayMilliseconds = 80
    )
    # 剪贴板可能被其他程序短暂占用，有限重试；返回是否恢复成功。
    for ($attempt = 1; $attempt -le $MaxAttempts; $attempt++) {
        try {
            if ($null -eq $Original) { & $Clear } else { & $Set $Original }
            return $true
        } catch {
            if ($attempt -lt $MaxAttempts) { Start-Sleep -Milliseconds $RetryDelayMilliseconds }
        }
    }
    return $false
}

# ---- 打开搜一搜状态机的「下一步」纯判定（真机探测结论驱动，离线可测） ----

function Get-WeixinOverlayWaitDecision {
    param(
        # 本次等待窗口内已发送的 Ctrl+F 次数（1..2）。
        [ValidateRange(1,2)][int]$CtrlFSendsThisWait,
        [int]$ElapsedMilliseconds,
        [ValidateRange(100,10000)][int]$TimeoutMilliseconds = 1500
    )
    # 面板 37–181ms 出现，16 次首按 1 次未弹出：首个超时窗口后重发一次，再等一个窗口。
    if ($ElapsedMilliseconds -lt $TimeoutMilliseconds) { return 'wait' }
    if ($CtrlFSendsThisWait -ge 2) { return 'give_up' }
    return 'resend'
}

function Get-WeixinEntryPathAction {
    param(
        [ValidateSet('auto','invoke','keys','legacy')][string]$OpenTrigger,
        [bool]$EntryItemAvailable
    )
    # UIA 读不到入口项时只剩 legacy 时序（此时无法确认键盘焦点，keys 判据也不成立）。真机 4.2.1.10 实测入口项 Invoke 只收起面板、不开页面，auto 直接走 keys，invoke 仅作显式实验选项。
    if (-not $EntryItemAvailable) { return 'legacy' }
    if ($OpenTrigger -eq 'auto') { return 'keys' }
    return $OpenTrigger
}

function Get-WeixinOpenNextTrigger {
    param([ValidateSet('invoke','keys','legacy')][string]$CurrentTrigger)
    # Qt 的 Invoke 可能只是选中：Invoke 未打开搜一搜时转入 keys；keys/legacy 无回退。
    if ($CurrentTrigger -eq 'invoke') { return 'keys' }
    return $null
}

function Get-WeixinOpenPathAfterPluginWait {
    param(
        [ValidateSet('invoke','keys','legacy')][string]$CurrentPath,
        [bool]$PluginWindowFound
    )
    # 等待新插件窗口后的下一步：keys/legacy 未找到必须返回 $null 结束（面板仍在、
    # 入口项仍聚焦时若重跑同一路径会无限 Down→Enter→等 3s 挂死）；只有 invoke
    # 未找到才转 keys 再试一次；找到则保持当前路径完成。
    if ($PluginWindowFound) { return $CurrentPath }
    if ($CurrentPath -eq 'invoke') { return 'keys' }
    return $null
}

function Get-WeixinEntryFocusDecision {
    param(
        [bool]$HasKeyboardFocus,
        [ValidateRange(0,2)][int]$DownSends,
        [int]$ElapsedMilliseconds,
        [ValidateRange(50,10000)][int]$ResendAfterMilliseconds = 600,
        [ValidateRange(100,30000)][int]$TimeoutMilliseconds = 1200
    )
    # 先看焦点再决定发键：UIA Invoke 或面板本身可能已把键盘焦点放到入口项，
    # 此时再发 Down 会把焦点移到下一行（真机探测：面板出现后约 40ms 内发的
    # Down 会被丢弃，但也可能被延迟处理——首拍后等满 600ms 再决定是否重发，
    # 避免「首拍延迟处理 + 重发也被处理」把焦点推到第二行）。
    # 600ms 未聚焦重发一次，1200ms 仍无焦点判失败。
    if ($HasKeyboardFocus) { return 'ready' }
    if ($ElapsedMilliseconds -ge $TimeoutMilliseconds) { return 'OPEN_ENTRY_NOT_FOCUSED' }
    if ($DownSends -lt 1) { return 'send_down' }
    if ($ElapsedMilliseconds -ge $ResendAfterMilliseconds -and $DownSends -lt 2) {
        return 'resend_down'
    }
    return 'wait'
}

function Test-WeixinSameProcessForeground {
    param(
        [Parameter(Mandatory)][int64]$ForegroundHwnd,
        [Parameter(Mandatory)][uint32]$TargetProcessId,
        # param($hwnd) → 前台窗口的进程 id（取不到返回 $null）
        [Parameter(Mandatory)][scriptblock]$GetWindowProcessId
    )
    # 面板阶段守卫：前台窗口属于微信主进程即为真。面板弹出后前台可能切到
    # 面板窗口（真机压测第 1 轮即因前台=面板被「前台==主窗口」守卫误判），
    # 因此面板阶段的 Ctrl+F/Down/Enter/Esc 都按进程判定而非按主窗口句柄。
    $foregroundPid = & $GetWindowProcessId $ForegroundHwnd
    return (
        $null -ne $foregroundPid -and [uint32]$foregroundPid -eq $TargetProcessId
    )
}

function Test-WeixinMainKeyboardFocusHeld {
    param(
        # GetGUIThreadInfo 读到的主窗口线程键盘焦点句柄。
        [int64]$FocusHwnd,
        [Parameter(Mandatory)][int64]$MainHwnd,
        # 焦点句柄是否为主窗口的子窗口（IsChild 结果；焦点为 0 时该标记被忽略）。
        [bool]$FocusIsChildOfMain
    )
    # 真机实测：执行过搜索的搜一搜页关闭后 hwndFocus 变 0（UIA FocusedElement 落到
    # 桌面），前台虽仍是主窗口但 Ctrl+F 不被处理。焦点等于主窗口自身、或非 0 且是
    # 主窗口子窗口，均判为主窗口线程持有键盘焦点。
    return [int64]$FocusHwnd -eq [int64]$MainHwnd -or
        ([int64]$FocusHwnd -ne [int64]0 -and [bool]$FocusIsChildOfMain)
}

function Test-WeixinMainProcessWindowIdentity {
    param([AllowNull()][object]$Identity, [Parameter(Mandatory)][int64]$MainHwnd)
    # 主进程可见顶层窗口（含主窗口自身与 Qt 搜索面板），路径以 Weixin.exe 结尾即可；
    # 不按窗口类名收窄，避免微信版本升级面板类名变化时误判。
    if ($null -eq $Identity) { return $false }
    if ([int64]$Identity.Hwnd -eq $MainHwnd) { return $true }
    return (Test-WeixinExecutablePath ([string]$Identity.ProcessPath))
}

function Select-WeixinOverlayIdentity {
    param([AllowEmptyCollection()][object[]]$CandidateIdentities)
    # 面板优先：类名以 QWindowToolSaveBits 结尾（真机 Qt51514QWindowToolSaveBits，
    # 前缀含 Qt 版本号，不写死前缀）。没有命中再退回任意主进程新窗口，避免微信
    # 改面板类名时读不到入口项就误走 legacy 向主窗口发键。
    foreach ($identity in $CandidateIdentities) {
        if (
            $null -ne $identity -and
            ([string]$identity.ClassName).EndsWith(
                'QWindowToolSaveBits', [StringComparison]::OrdinalIgnoreCase)
        ) { return $identity }
    }
    foreach ($identity in $CandidateIdentities) {
        if ($null -ne $identity) { return $identity }
    }
    return $null
}

function Test-WeixinSearchSubmitted {
    # 已提交判据（纯函数）：搜索框失去键盘焦点，或落地页「搜索」按钮消失。
    param([bool]$SearchBoxHasFocus, [bool]$SubmitButtonPresent)
    return (-not $SearchBoxHasFocus) -or (-not $SubmitButtonPresent)
}

function Invoke-WeixinSearchboxFocusChain {
    param(
        [AllowNull()][object]$SearchboxElement,
        # 前台是目标插件窗口则返回 $true
        [Parameter(Mandatory)][scriptblock]$ForegroundGuard,
        # 失焦时的一次受限前台恢复；不传或恢复失败按 FOREGROUND_LOST 处理
        [AllowNull()][scriptblock]$RestoreForeground,
        # param($element) → 搜索框当前是否持有键盘焦点（控件不可用返回 $false）
        [Parameter(Mandatory)][scriptblock]$GetElementHasFocus,
        # param($element) 一次 UIA SetFocus()
        [Parameter(Mandatory)][scriptblock]$SetElementFocus,
        # param($element) 带命中核对的中心点击；CLICK_TARGET_LOST 等按焦点链失败处理
        [Parameter(Mandatory)][scriptblock]$ClickElementCenter,
        [hashtable]$Diagnostics = @{},
        [ValidateRange(100,10000)][int]$WaitMilliseconds = 800,
        [ValidateRange(5,500)][int]$PollMilliseconds = 100
    )
    # 提交前焦点确认链：前台 → 已聚焦 → UIA SetFocus → 命中核对点击；全不成立即失败。
    if (-not [bool](& $ForegroundGuard)) {
        if (
            $null -eq $RestoreForeground -or
            -not [bool](& $RestoreForeground) -or
            -not [bool](& $ForegroundGuard)
        ) { throw 'FOREGROUND_LOST' }
    }
    if ([bool](& $GetElementHasFocus $SearchboxElement)) {
        $Diagnostics.focus_method = 'already'
        return
    }
    & $SetElementFocus $SearchboxElement
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.ElapsedMilliseconds -lt $WaitMilliseconds) {
        if ([bool](& $GetElementHasFocus $SearchboxElement)) {
            $Diagnostics.focus_method = 'set_focus'
            return
        }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
    try { & $ClickElementCenter $SearchboxElement } catch {
        if ($_.Exception.Message -in @('CLICK_TARGET_LOST','MOUSE_DELIVERY_INCOMPLETE')) {
            throw 'SEARCH_INPUT_FOCUS_FAILED'
        }
        throw
    }
    $clock.Restart()
    while ($clock.ElapsedMilliseconds -lt $WaitMilliseconds) {
        if ([bool](& $GetElementHasFocus $SearchboxElement)) {
            $Diagnostics.focus_method = 'click'
            return
        }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
    throw 'SEARCH_INPUT_FOCUS_FAILED'
}

function Invoke-WeixinSearchSubmitConfirmed {
    param(
        # 原子 Enter（前台插件 guard 由调用方封入）
        [Parameter(Mandatory)][scriptblock]$SubmitChord,
        # param($element) → @{ searchbox_focus=[bool]; button_present=[bool] }
        [Parameter(Mandatory)][scriptblock]$GetSubmitState,
        # Invoke 落地页「搜索」按钮；$null 时超时直接判失败
        [AllowNull()][scriptblock]$SubmitButtonInvoke,
        [AllowNull()][object]$SearchboxElement,
        [hashtable]$Diagnostics = @{},
        [ValidateRange(100,10000)][int]$ConfirmWaitMilliseconds = 1500,
        [ValidateRange(100,10000)][int]$ButtonRetryWaitMilliseconds = 3000,
        [ValidateRange(5,500)][int]$PollMilliseconds = 100
    )
    # 提交核实：Enter 后 ≤ConfirmWaitMilliseconds 轮询已提交判据；未提交且按钮仍在时
    # 用「搜索」按钮 Invoke 再试一次并 ≤ButtonRetryWaitMilliseconds 复核。
    & $SubmitChord
    $Diagnostics.submit_method = 'enter'
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.ElapsedMilliseconds -lt $ConfirmWaitMilliseconds) {
        $state = & $GetSubmitState $SearchboxElement
        $hasBoxFocus = [bool]$state.searchbox_focus
        $hasButton = [bool]$state.button_present
        if (Test-WeixinSearchSubmitted $hasBoxFocus $hasButton) {
            $Diagnostics.submit_confirm_ms = [int]$clock.ElapsedMilliseconds
            return 'enter'
        }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
    if (-not $SubmitButtonInvoke) { throw 'SEARCH_SUBMIT_UNCONFIRMED' }
    & $SubmitButtonInvoke
    $Diagnostics.submit_method = 'invoke_button'
    $clock.Restart()
    while ($clock.ElapsedMilliseconds -lt $ButtonRetryWaitMilliseconds) {
        $state = & $GetSubmitState $SearchboxElement
        $hasBoxFocus = [bool]$state.searchbox_focus
        $hasButton = [bool]$state.button_present
        if (Test-WeixinSearchSubmitted $hasBoxFocus $hasButton) {
            $Diagnostics.submit_confirm_ms = [int]$clock.ElapsedMilliseconds
            return 'invoke_button'
        }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
    throw 'SEARCH_SUBMIT_UNCONFIRMED'
}

function Get-WeixinStabilityRoundVerdict {
    param(
        [int]$ExitCode,
        [AllowNull()][object]$Payload,
        [AllowNull()][string]$PlainText,
        [string]$Query,
        [AllowNull()][string]$AssociationName,
        [AllowNull()][string]$PersonName,
        [AllowNull()][AllowEmptyCollection()][object[]]$PreviousTexts
    )
    # stability-search.ps1 的单轮判定：退出码、ok、session_closed、status=captured、
    # 解密正文经 Test-SearchResultReady（含完整查询词）、与既往轮正文互不相同。
    if ($ExitCode -ne 0) { return 'exit_code_nonzero' }
    if (-not $Payload) { return 'payload_missing' }
    if ($Payload.ok -ne $true) { return 'ok_false' }
    if ($Payload.session_closed -ne $true) { return 'session_not_closed' }
    if ([string]$Payload.status -ne 'captured') { return 'status_not_captured' }
    $plainResultText = [string]$PlainText
    if (-not (Test-SearchResultReady `
        $plainResultText $Query $AssociationName $PersonName $true)) {
        return 'text_not_ready'
    }
    foreach ($previous in @($PreviousTexts)) {
        if ([string]::Equals([string]$previous, [string]$PlainText, [StringComparison]::Ordinal)) {
            return 'duplicate_text'
        }
    }
    return 'pass'
}

function Invoke-WeixinActivation {
    param(
        [int64]$Hwnd, [scriptblock]$GetCurrentThreadId, [scriptblock]$GetWindowThreadId,
        [scriptblock]$GetForegroundHwnd, [scriptblock]$AttachThreadInput,
        [scriptblock]$ShowWindow, [scriptblock]$BringWindowToTop,
        [scriptblock]$SetActiveWindow, [scriptblock]$SetForegroundWindow,
        [scriptblock]$SleepMilliseconds
    )
    [void](& $ShowWindow $Hwnd)
    for ($attempt = 0; $attempt -lt 3; $attempt++) {
        $attached = @()
        $current = [uint32](& $GetCurrentThreadId)
        $target = [uint32](& $GetWindowThreadId $Hwnd)
        $foregroundHwnd = [int64](& $GetForegroundHwnd)
        $foreground = if ($foregroundHwnd) { [uint32](& $GetWindowThreadId $foregroundHwnd) } else { 0 }
        try {
            foreach ($thread in @($foreground, $target)) {
                if ($thread -and $thread -ne $current -and $attached -notcontains $thread -and
                    (& $AttachThreadInput $current $thread $true)) { $attached += $thread }
            }
            [void](& $BringWindowToTop $Hwnd)
            [void](& $SetActiveWindow $Hwnd)
            [void](& $SetForegroundWindow $Hwnd)
        } finally {
            [array]::Reverse($attached)
            foreach ($thread in $attached) { [void](& $AttachThreadInput $current $thread $false) }
        }
        & $SleepMilliseconds 150
        if ([int64](& $GetForegroundHwnd) -eq $Hwnd) { return $true }
    }
    return $false
}

function New-SearchQuery {
    param([string]$AssociationName, [string]$PersonName, [switch]$ContactSuffix)
    $association = $AssociationName.Trim()
    $person = $PersonName.Trim()
    if (-not $association -or -not $person) { throw 'INVALID_INPUT' }
    if ($ContactSuffix) {
        return "$association $person 联系人"
    }
    return "$association $person"
}

function Get-MobileCandidates {
    param([AllowEmptyString()][string]$Text)
    @([regex]::Matches($Text, $script:MobilePattern) | ForEach-Object Value | Select-Object -Unique)
}

function Get-LandlineCandidates {
    param([AllowEmptyString()][string]$Text)
    @([regex]::Matches($Text, $script:LandlinePattern) | ForEach-Object Value | Select-Object -Unique)
}

function ConvertTo-NormalizedLandline {
    param([AllowEmptyString()][string]$Value)
    # 全角括号/连字符/全角空格转半角后整体匹配座机正则；010/02x 区号要求
    # 8 位主机号，0[3-9]xx 区号允许 7 或 8 位主机号。不合法返回 $null。
    $text = $Value.Trim()
    $text = $text.Replace([string][char]0xFF08, '(').Replace([string][char]0xFF09, ')')
    $text = $text.Replace([string][char]0xFF0D, '-').Replace([string][char]0x3000, ' ')
    $match = [regex]::Match($text, ('^(?:' + $script:LandlinePattern + ')$'))
    if (-not $match.Success) { return $null }
    $area = $match.Groups[1].Value
    $hostDigits = [regex]::Replace($match.Groups[2].Value, '\D', '')
    $extension = $match.Groups[3].Value
    if ($area -match '^(?:0(?:10|2[0-57-9]))$') {
        if ($hostDigits.Length -ne 8) { return $null }
    } elseif ($hostDigits.Length -notin @(7, 8)) { return $null }
    $normalized = "$area-$hostDigits"
    if ($extension) { $normalized += "转$extension" }
    return $normalized
}

function Get-ContactPhoneType {
    param([AllowEmptyString()][string]$Value)
    # 手机判定先去空白/连字符（与 Python is_valid_mobile 同口径），再试座机。
    $trimmed = $Value.Trim()
    $stripped = [regex]::Replace($trimmed, '[\s\-－]', '')
    if ($stripped -match ('^(?:' + $script:MobilePattern + ')$')) { return 'mobile' }
    if ($null -ne (ConvertTo-NormalizedLandline $trimmed)) { return 'landline' }
    return $null
}

function ConvertTo-NormalizedContactPhone {
    param([AllowEmptyString()][string]$Value)
    $trimmed = $Value.Trim()
    $stripped = [regex]::Replace($trimmed, '[\s\-－]', '')
    if ($stripped -match ('^(?:' + $script:MobilePattern + ')$')) { return $stripped }
    return ConvertTo-NormalizedLandline $trimmed
}

function Add-ContactPhoneKind([object]$Result) {
    # 给已通过证据校验的命中结果补 phone_type/normalized_phone；mobile 属性
    # 保持证据原文写法不变（extract-mobile.ps1 还要拿它与证据逐字比对）。
    $phoneType = Get-ContactPhoneType ([string]$Result.mobile)
    $Result | Add-Member -NotePropertyName phone_type -NotePropertyValue $phoneType -Force
    $Result | Add-Member -NotePropertyName normalized_phone -NotePropertyValue (
        ConvertTo-NormalizedContactPhone ([string]$Result.mobile)) -Force
    return $Result
}

function Test-JudgeResponseSchema {
    param([object]$Result)
    if (-not $Result -or -not ($Result.matched -is [bool])) { return $false }
    foreach ($name in @('person_name','mobile','evidence_quote','reason')) {
        if (-not ($Result.$name -is [string])) { return $false }
    }
    $confidence = $Result.confidence
    $numericConfidence = $confidence -is [byte] -or $confidence -is [sbyte] -or
        $confidence -is [int16] -or $confidence -is [uint16] -or
        $confidence -is [int32] -or $confidence -is [uint32] -or
        $confidence -is [int64] -or $confidence -is [uint64] -or
        $confidence -is [single] -or $confidence -is [double] -or $confidence -is [decimal]
    return $numericConfidence -and -not [double]::IsNaN([double]$confidence) -and
        -not [double]::IsInfinity([double]$confidence) -and
        [double]$confidence -ge 0 -and [double]$confidence -le 1
}

function Test-JudgeResult {
    param([object]$Result, [string]$Evidence, [string]$PersonName)
    if (-not (Test-JudgeResponseSchema $Result) -or $Result.matched -ne $true) { return $false }
    if ([string]$Result.person_name -ne $PersonName) { return $false }
    $mobile = [string]$Result.mobile
    if (-not $mobile) { return $false }
    if ((Get-MobileCandidates $Evidence) -contains $mobile) { return $true }
    $normalized = ConvertTo-NormalizedLandline $mobile
    if ($null -eq $normalized) { return $false }
    # 座机：LLM 可能改写括号/空格/连字符等排版，按标准化值与证据中的座机候选比对；
    # 仍必须出现在证据里，不允许编造。证据先做与 ConvertTo-NormalizedLandline
    # 一致的全角→半角归一，否则（010）这类全角排版圈不到候选。
    $comparableEvidence = $Evidence.Replace([string][char]0xFF08, '(').Replace([string][char]0xFF09, ')').Replace([string][char]0xFF0D, '-').Replace([string][char]0x3000, ' ')
    $evidenceNumbers = @(Get-LandlineCandidates $comparableEvidence |
        ForEach-Object { ConvertTo-NormalizedLandline $_ })
    if ($normalized -notin $evidenceNumbers) { return $false }
    if (([string]$Result.evidence_quote) -match '传真|(?i:fax)') { return $false }
    return $true
}

function Invoke-DeterministicJudge {
    param([string]$Evidence, [string]$PersonName)
    # 手机优先：无任何手机/座机候选、或证据不含目标姓名时短路。
    if (
        (
            -not @(Get-MobileCandidates $Evidence).Count -and
            -not @(Get-LandlineCandidates $Evidence).Count
        ) -or
        $Evidence.IndexOf($PersonName, [StringComparison]::Ordinal) -lt 0
    ) {
        return [pscustomobject]@{ matched = $false; reason = 'name_or_mobile_absent' }
    }
    foreach ($line in ($Evidence -split '\r?\n')) {
        foreach ($clause in ($line -split '[;；]')) {
            $nameIndex = $clause.IndexOf($PersonName, [StringComparison]::Ordinal)
            if ($nameIndex -lt 0 -or $clause.Length -gt 160) { continue }
            $prefix = $clause.Substring(0, $nameIndex)
            # “刘甲、目标姓名”属于多人共享联系方式，不能确定手机号独属于目标。
            if ($prefix -match '[\p{IsCJKUnifiedIdeographs}]{2,4}[、,，]\s*$') { continue }
            $afterName = $clause.Substring($nameIndex + $PersonName.Length)
            $binding = [regex]::Match(
                $afterName,
                '^(?:\s|[:：,，()（）-]|联系电话|联系手机|手机号码|手机号|手机|电话){0,16}(?<mobile>1[3-9]\d{9})(?:\D|$)'
            )
            if ($binding.Success) {
                return [pscustomobject]@{
                    matched = $true; person_name = $PersonName
                    mobile = $binding.Groups['mobile'].Value
                    evidence_quote = $clause; confidence = 1.0
                    reason = 'deterministic_same_clause'; phone_type = 'mobile'
                }
            }
        }
    }
    # 第二遍：座机绑定（手机优先未命中时才尝试）。传真/总机/热线子句跳过。
    $landlineBinding = [regex]::New(
        '^(?:\s|[:：,，()（）-]|联系电话|联系手机|手机号码|手机号|手机|电话|座机|办公室|秘书处){0,16}(?<landline>' +
        $script:LandlinePattern + ')(?:\D|$)'
    )
    foreach ($line in ($Evidence -split '\r?\n')) {
        foreach ($clause in ($line -split '[;；]')) {
            if ($clause -match '传真|(?i:fax)|总机|热线') { continue }
            $nameIndex = $clause.IndexOf($PersonName, [StringComparison]::Ordinal)
            if ($nameIndex -lt 0 -or $clause.Length -gt 160) { continue }
            $prefix = $clause.Substring(0, $nameIndex)
            if ($prefix -match '[\p{IsCJKUnifiedIdeographs}]{2,4}[、,，]\s*$') { continue }
            $afterName = $clause.Substring($nameIndex + $PersonName.Length)
            $binding = $landlineBinding.Match($afterName)
            if ($binding.Success) {
                $raw = $binding.Groups['landline'].Value
                $normalized = ConvertTo-NormalizedLandline $raw
                if ($null -ne $normalized) {
                    return [pscustomobject]@{
                        matched = $true; person_name = $PersonName
                        mobile = $raw
                        evidence_quote = $clause; confidence = 1.0
                        reason = 'deterministic_same_clause_landline'
                        phone_type = 'landline'; normalized_phone = $normalized
                    }
                }
            }
        }
    }
    [pscustomobject]@{ matched = $false; reason = 'ambiguous_binding' }
}

function Invoke-EvidenceJudge {
    param(
        [string]$Evidence, [string]$AssociationName, [string]$PersonName,
        [AllowNull()][scriptblock]$Judge
    )
    # 无外部 judge 且证据既无手机也无座机候选时短路（reason 保留旧码以兼容审计）。
    if (
        -not $Judge -and
        -not @(Get-MobileCandidates $Evidence).Count -and
        -not @(Get-LandlineCandidates $Evidence).Count
    ) {
        return [pscustomobject]@{ matched = $false; reason = 'no_mobile_candidate' }
    }
    try {
        $result = if ($Judge) { & $Judge ([pscustomobject]@{
            association_name = $AssociationName; person_name = $PersonName; text = $Evidence
        }) } else { Invoke-DeterministicJudge $Evidence $PersonName }
    } catch {
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] Invoke-EvidenceJudge EXCEPTION: $($_.Exception.Message) person=$PersonName"
        return [pscustomobject]@{ matched = $false; inconclusive = $true; reason = 'judge_failed' }
    }
    if ($result.inconclusive -eq $true) {
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] Invoke-EvidenceJudge INCONCLUSIVE: matched=$($result.matched) reason=$($result.reason) person=$PersonName"
        $safe = [pscustomobject]@{ matched = $false; inconclusive = $true; reason = 'judge_failed' }
        if ($result.token_usage) {
            $safe | Add-Member -NotePropertyName token_usage -NotePropertyValue $result.token_usage
        }
        return $safe
    }
    if ($Judge -and -not (Test-JudgeResponseSchema $result)) {
        return [pscustomobject]@{ matched = $false; inconclusive = $true; reason = 'judge_schema_rejected' }
    }
    if ($Judge -and $result.matched -eq $false) { return $result }
    if (Test-JudgeResult $result $Evidence $PersonName) {
        return (Add-ContactPhoneKind $result)
    }
    if ($Judge -and $result.matched -eq $true) {
        return [pscustomobject]@{ matched = $false; inconclusive = $true; reason = 'judge_evidence_rejected' }
    }
    [pscustomobject]@{ matched = $false; reason = 'judge_evidence_rejected' }
}

function ConvertTo-WindowsCommandLineArgument {
    param([AllowEmptyString()][string]$Value)
    $builder = New-Object Text.StringBuilder
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') {
            $backslashes++
            continue
        }
        if ($character -eq '"') {
            [void]$builder.Append(('\' * (($backslashes * 2) + 1)))
            [void]$builder.Append('"')
        } else {
            if ($backslashes) { [void]$builder.Append(('\' * $backslashes)) }
            [void]$builder.Append($character)
        }
        $backslashes = 0
    }
    if ($backslashes) { [void]$builder.Append(('\' * ($backslashes * 2))) }
    [void]$builder.Append('"')
    $builder.ToString()
}

function New-ExternalJudge {
    param(
        [string]$Executable, [string[]]$Arguments = @(),
        [ValidateRange(1,60000)][int]$TimeoutMilliseconds = 60000
    )
    if ([string]::IsNullOrWhiteSpace($Executable)) { return $null }
    $quoteArgument = ${function:ConvertTo-WindowsCommandLineArgument}
    {
        param($payload)
        $start = New-Object Diagnostics.ProcessStartInfo
        $start.FileName = $Executable
        $start.UseShellExecute = $false
        $start.RedirectStandardInput = $true
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $start.CreateNoWindow = $true
        $utf8NoBom = New-Object Text.UTF8Encoding($false)
        if ($start.PSObject.Properties.Name -contains 'StandardInputEncoding') {
            $start.StandardInputEncoding = $utf8NoBom
        }
        $start.StandardOutputEncoding = $utf8NoBom
        $start.StandardErrorEncoding = $utf8NoBom
        $start.Arguments = [string]::Join(
            ' ', @($Arguments | ForEach-Object { & $quoteArgument ([string]$_) }))
        $process = New-Object Diagnostics.Process
        $process.StartInfo = $start
        $previousInputEncoding = [Console]::InputEncoding
        try {
            # On legacy .NET this controls only construction of the
            # redirected StreamWriter (not payload encoding); prevent its
            # default BOM before writing explicit UTF-8 bytes below.
            [Console]::InputEncoding = $utf8NoBom
            if (-not $process.Start()) { throw 'JUDGE_START_FAILED' }
        } finally {
            [Console]::InputEncoding = $previousInputEncoding
        }
        $stdin = $process.StandardInput
        try {
            $stdoutTask = $process.StandardOutput.ReadToEndAsync()
            $stderrTask = $process.StandardError.ReadToEndAsync()
            # Windows PowerShell/.NET Framework may not expose
            # ProcessStartInfo.StandardInputEncoding. Write explicit UTF-8
            # bytes to the redirected stream instead of relying on the
            # StreamWriter or console code page.
            $stdinJson = ($payload | ConvertTo-Json -Depth 6 -Compress) + "`n"
            $stdinBytes = $utf8NoBom.GetBytes($stdinJson)
            $stdin.BaseStream.Write($stdinBytes, 0, $stdinBytes.Length)
            $stdin.BaseStream.Flush()
            $stdin.Close()
            if (-not $process.WaitForExit($TimeoutMilliseconds)) {
                try { $process.Kill() } catch {}
                throw 'JUDGE_TIMEOUT'
            }
            $line = $stdoutTask.Result.Trim()
            [void]$stderrTask.Result
            if ($process.ExitCode -ne 0) { throw 'JUDGE_PROCESS_FAILED' }
            if ([string]::IsNullOrWhiteSpace($line)) { throw 'JUDGE_OUTPUT_EMPTY' }
            $line | ConvertFrom-Json
        } finally { $process.Dispose() }
    }.GetNewClosure()
}

function Get-CfHtmlLinks {
    param([AllowEmptyString()][string]$Html)
    if (-not $Html) { return @() }
    @([regex]::Matches($Html, '(?i)href\s*=\s*["''](?<url>https?://[^"'']+)') |
        ForEach-Object { $_.Groups['url'].Value } | Select-Object -Unique)
}

function Protect-EvidenceArtifact {
    param([string]$Directory, [object]$Payload)
    [void](Add-Type -AssemblyName System.Security)
    if (-not (Test-Path -LiteralPath $Directory)) {
        [void](New-Item -ItemType Directory -Path $Directory -Force)
    }
    $json = $Payload | ConvertTo-Json -Depth 12 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    try {
        $protected = [Security.Cryptography.ProtectedData]::Protect(
            $bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
    } catch { throw "ARTIFACT_PROTECTION_FAILED: $($_.Exception.Message)" }
    $id = [guid]::NewGuid().ToString('N')
    $path = Join-Path $Directory "$id.dpapi"
    [IO.File]::WriteAllBytes($path, $protected)
    [pscustomobject]@{ artifact_ref = $path; artifact_id = $id }
}

function Unprotect-EvidenceArtifact {
    param([Parameter(Mandatory)][string]$Path)
    [void](Add-Type -AssemblyName System.Security)
    $protected = [IO.File]::ReadAllBytes($Path)
    $bytes = [Security.Cryptography.ProtectedData]::Unprotect(
        $protected, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
    [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
}

function Get-RedactedSummary {
    param([AllowEmptyString()][string]$Text)
    $redacted = [regex]::Replace($Text, $script:MobilePattern, '1**********')
    # 座机保留区号，主机号打码（含分机整体替换）。
    $redacted = [regex]::Replace($redacted, $script:LandlinePattern, '$1-********')
    if ($redacted.Length -gt 160) { $redacted = $redacted.Substring(0, 160) }
    $redacted
}

function Get-BitmapSha256 {
    param([Parameter(Mandatory)][System.Drawing.Bitmap]$Bitmap)
    $stream = New-Object IO.MemoryStream
    try {
        $Bitmap.Save($stream, [Drawing.Imaging.ImageFormat]::Png)
        $stream.Position = 0
        $sha = [Security.Cryptography.SHA256]::Create()
        try { ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToLowerInvariant() }
        finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
}

function ConvertTo-WeixinPhysicalClickPoint {
    param(
        [Parameter(Mandatory)][double]$X,
        [Parameter(Mandatory)][double]$Y,
        [ValidateRange(96,480)][int]$WindowDpi,
        [Parameter(Mandatory)][string]$DpiAwareness
    )
    if ($DpiAwareness -ne 'PerMonitorV2') { throw 'DPI_AWARENESS_INVALID' }
    if (
        [double]::IsNaN($X) -or [double]::IsInfinity($X) -or
        [double]::IsNaN($Y) -or [double]::IsInfinity($Y)
    ) { throw 'UIA_CLICK_POINT_INVALID' }

    # UIA BoundingRectangle/ClickablePoint 与 Per-Monitor V2 下的 SetCursorPos
    # 都使用物理屏幕坐标。150% 缩放时不能再除以 1.5，也不能叠加窗口原点；
    # 负数坐标是位于主屏左侧/上方的显示器，不应当被拒绝。
    [pscustomobject]@{
        x = [int][math]::Round($X, [MidpointRounding]::AwayFromZero)
        y = [int][math]::Round($Y, [MidpointRounding]::AwayFromZero)
        coordinate_space = 'physical_screen'
        window_dpi = $WindowDpi
    }
}

function Select-WeixinUiaResultTargets {
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$Descriptors,
        [Parameter(Mandatory)][string]$AssociationName,
        [Parameter(Mandatory)][string]$PersonName,
        [Parameter(Mandatory)][object]$WindowRect,
        # 尺寸阈值的缩放系数：阈值按 150% 缩放（144 DPI）的物理像素标定，
        # 调用方按搜一搜窗口 DPI ÷ 144 传入；不传即沿用原阈值。
        [ValidateRange(0.25,4)][double]$SizeScale = 1.0,
        # 搜索查询词（原样，可含空白）：候选的去空白名字以「去空白查询词」开头时，
        # 它是搜一搜用查询词生成的分区标题/分类入口（真机 4.2.1.10 实测形如
        # 「<查询词> - 账号」），点击会在同一标签页跳分类并替换列表页，不是结果卡；
        # 不传时行为完全不变。
        [AllowEmptyString()][string]$SearchQuery
    )
    $association = [regex]::Replace($AssociationName.Trim(), '\s+', '')
    $person = [regex]::Replace($PersonName.Trim(), '\s+', '')
    if ([string]::IsNullOrWhiteSpace($association) -or
        [string]::IsNullOrWhiteSpace($person)) {
        throw 'UIA_TARGET_TERMS_INVALID'
    }
    $windowLeft = [double]$WindowRect.Left
    $windowTop = [double]$WindowRect.Top
    $windowRight = [double]$WindowRect.Right
    $windowBottom = [double]$WindowRect.Bottom
    $windowWidth = $windowRight - $windowLeft
    $windowHeight = $windowBottom - $windowTop
    if ($windowWidth -le 0 -or $windowHeight -le 0) { throw 'WINDOW_RECT_FAILED' }
    $normalizedSearchQuery = if ([string]::IsNullOrWhiteSpace($SearchQuery)) {
        $null
    } else {
        [regex]::Replace($SearchQuery.Trim(), '\s+', '')
    }

    $eligible = New-Object Collections.Generic.List[object]
    foreach ($descriptor in $Descriptors) {
        try {
            $name = [regex]::Replace(([string]$descriptor.Name).Trim(), '\s+', '')
            # 查询词前缀排除：分区标题/分类入口的名字就是「去空白查询词」本身
            # （可带「- 账号」等后缀），双词筛选与几何筛选都拦不住它。
            if (
                $normalizedSearchQuery -and
                $name.StartsWith($normalizedSearchQuery, [StringComparison]::Ordinal)
            ) { continue }
            $controlType = [string]$descriptor.ControlType
            $left = [double]$descriptor.Left
            $top = [double]$descriptor.Top
            $width = [double]$descriptor.Width
            $height = [double]$descriptor.Height
            $right = $left + $width
            $bottom = $top + $height
            $clickX = [double]$descriptor.ClickableX
            $clickY = [double]$descriptor.ClickableY
            if (
                $descriptor.IsOffscreen -eq $true -or
                $descriptor.SupportsInvoke -ne $true -or
                $descriptor.HasClickablePoint -ne $true -or
                $name.IndexOf($association, [StringComparison]::Ordinal) -lt 0 -or
                $name.IndexOf($person, [StringComparison]::Ordinal) -lt 0 -or
                $name -match '(百科|小程序)' -or
                $controlType -notin @('Button','ListItem')
            ) { continue }
            # 阈值随窗口 DPI 等比换算：真机 200% 缩放下结果卡约 624×303、标题
            # ListItem 约 540×142，按 150% 的原阈值会因高度上限被整体排除。
            $validSize = if ($controlType -eq 'Button') {
                $width -ge (400 * $SizeScale) -and
                $height -ge (80 * $SizeScale) -and $height -le (300 * $SizeScale)
            } else {
                $width -ge (300 * $SizeScale) -and
                $height -ge (25 * $SizeScale) -and $height -le (130 * $SizeScale)
            }
            if (-not $validSize) { continue }
            # 只接纳结果主列：排除顶部分类、右侧栏以及窗口外的虚拟化节点。
            $centerX = $left + ($width / 2)
            $centerY = $top + ($height / 2)
            if (
                $left -lt $windowLeft -or $top -lt $windowTop -or
                $right -gt $windowRight -or $bottom -gt $windowBottom -or
                $centerX -lt ($windowLeft + $windowWidth * 0.04) -or
                $centerX -gt ($windowLeft + $windowWidth * 0.76) -or
                $centerY -lt ($windowTop + $windowHeight * 0.12) -or
                $centerY -gt ($windowTop + $windowHeight * 0.95) -or
                $clickX -lt $left -or $clickX -gt $right -or
                $clickY -lt $top -or $clickY -gt $bottom
            ) { continue }
            $sha = [Security.Cryptography.SHA256]::Create()
            try {
                $fingerprintBytes = [Text.Encoding]::UTF8.GetBytes(
                    "$controlType|$name")
                $fingerprint = ([BitConverter]::ToString(
                    $sha.ComputeHash($fingerprintBytes))).Replace('-', '').ToLowerInvariant()
            } finally { $sha.Dispose() }
            $eligible.Add([pscustomobject]@{
                control_type=$controlType;left=$left;top=$top;width=$width;height=$height
                x=$clickX;y=$clickY;coordinate_space='physical_screen'
                fingerprint=$fingerprint;name=$name
            })
        } catch {
            # 单个 UIA 节点可能在枚举过程中失效；候选层跳过该节点，不能放宽筛选。
            continue
        }
    }

    $selected = New-Object Collections.Generic.List[object]
    foreach ($candidate in @($eligible | Sort-Object `
        @{Expression={if ($_.control_type -eq 'Button') { 0 } else { 1 }}}, `
        @{Expression={[double]$_.top}}, @{Expression={[double]$_.left}})) {
        $duplicate = $false
        foreach ($accepted in $selected) {
            $intersectionWidth = [math]::Max(0, [math]::Min(
                $candidate.left + $candidate.width,
                $accepted.left + $accepted.width) - [math]::Max($candidate.left,$accepted.left))
            $intersectionHeight = [math]::Max(0, [math]::Min(
                $candidate.top + $candidate.height,
                $accepted.top + $accepted.height) - [math]::Max($candidate.top,$accepted.top))
            $intersection = $intersectionWidth * $intersectionHeight
            $smallerArea = [math]::Min(
                $candidate.width * $candidate.height,
                $accepted.width * $accepted.height)
            if ($smallerArea -gt 0 -and ($intersection / $smallerArea) -ge 0.70) {
                $duplicate = $true
                break
            }
        }
        if (-not $duplicate) { $selected.Add($candidate) }
    }
    $selected.ToArray()
}

function New-WeixinUiaCandidateExhaustionRecord {
    param([ValidateRange(0,10)][int]$Checked)
    [pscustomobject]@{
        stage = 'points'
        reason = if ($Checked -eq 0) {
            'uia_candidates_unavailable'
        } else {
            'no_new_uia_candidate'
        }
        text_length = 0
    }
}

function Assert-WeixinWorkBudget {
    param(
        [Parameter(Mandatory)][DateTimeOffset]$Deadline,
        [ValidateRange(0,120000)][int]$MinimumRemainingMilliseconds = 0,
        [scriptblock]$GetNow = { [DateTimeOffset]::UtcNow }
    )
    $remaining = [int64][math]::Floor(
        ($Deadline - [DateTimeOffset](& $GetNow)).TotalMilliseconds)
    if ($remaining -lt $MinimumRemainingMilliseconds) {
        throw 'WECHAT_WORK_TIMEOUT'
    }
    return $remaining
}

function Normalize-WeixinSearchInputText {
    param([AllowNull()][string]$Text)
    if ($null -eq $Text) { return '' }
    return [regex]::Replace($Text.Trim(), '[\s\u3000]+', ' ')
}

function Find-WeixinSearchboxElement {
    param(
        [Parameter(Mandatory)][IntPtr]$PluginHwnd,
        [ValidateRange(100,10000)][int]$WaitMilliseconds = 3000,
        [ValidateRange(5,500)][int]$PollMilliseconds = 100
    )
    # ≤WaitMilliseconds 轮询等搜索框渲染：优先 autoId weixin-search-input（真机探测），
    # 找不到再按「合法矩形 Edit」规则兜底（落地页唯一）。UIA 树可能晚于窗口出现。
    # Windows PowerShell 5.1（.NET Framework 4.x）没有 [double]::IsFinite，用
    # Width/Height>0 + 左上顶<+∞ 判合法矩形（NaN 与任何值比较均为 false，自动排除）。
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        $root = $null
        try { $root = [Windows.Automation.AutomationElement]::FromHandle($PluginHwnd) } catch {}
        if ($null -ne $root) {
            $nodes = $root.FindAll(
                [Windows.Automation.TreeScope]::Descendants,
                [Windows.Automation.Condition]::TrueCondition)
            $fallback = $null
            foreach ($node in $nodes) {
                try {
                    $current = $node.Current
                    if ([string]$current.ControlType.ProgrammaticName.Replace('ControlType.','') -ne 'Edit') { continue }
                    if ([string]$current.AutomationId -eq 'weixin-search-input') { return $node }
                    $b = $current.BoundingRectangle
                    if (
                        $null -eq $fallback -and
                        [double]$b.Width -gt 0 -and [double]$b.Height -gt 0 -and
                        [double]$b.Left -lt [double]::PositiveInfinity -and
                        [double]$b.Top -lt [double]::PositiveInfinity
                    ) { $fallback = $node }
                } catch { continue }
            }
            if ($null -ne $fallback) { return $fallback }
        }
        if ($clock.ElapsedMilliseconds -ge $WaitMilliseconds) { return $null }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
}

function Invoke-WeixinSouyisouSetValueAndReadback {
    param(
        [Parameter(Mandatory)][IntPtr]$PluginHwnd,
        [Parameter(Mandatory)][string]$Query,
        [ValidateRange(100,10000)][int]$FindWaitMilliseconds = 3000,
        [ValidateRange(100,10000)][int]$ReadbackWaitMilliseconds = 1500,
        [ValidateRange(5,500)][int]$PollMilliseconds = 100
    )
    # UIA 原生写搜一搜搜索框：轮询等控件渲染（autoId 优先，合法矩形 Edit 兜底），
    # ValuePattern.SetValue 写入查询后 ≤ReadbackWaitMilliseconds 轮询读回一致；
    # 不再固定睡 200ms。返回元素与读回结果，供提交前焦点链复用同一「活」元素。
    # SetValue 不依赖窗口前台/键盘焦点（实测：TAB 移走焦点后仍写入成功）。
    $target = Find-WeixinSearchboxElement $PluginHwnd $FindWaitMilliseconds $PollMilliseconds
    if ($null -eq $target) { throw 'SEARCHBOX_NOT_FOUND' }
    $vp = $null
    if (-not $target.TryGetCurrentPattern(
        [Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
        throw 'SEARCHBOX_VALUE_PATTERN_UNAVAILABLE'
    }
    $vp.SetValue($Query)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $value = [string]$vp.Current.Value
    while ($clock.ElapsedMilliseconds -lt $ReadbackWaitMilliseconds) {
        if ([string]::Equals(
            (Normalize-WeixinSearchInputText $value),
            (Normalize-WeixinSearchInputText $Query),
            [StringComparison]::Ordinal)) {
            return [pscustomobject]@{ element=$target; value=$value; readback_matched=$true }
        }
        Start-Sleep -Milliseconds $PollMilliseconds
        $value = [string]$vp.Current.Value
    }
    return [pscustomobject]@{ element=$target; value=$value; readback_matched=$false }
}

function Find-WeixinOverlayEntryItem {
    param(
        [Parameter(Mandatory)][IntPtr]$OverlayHwnd,
        [ValidateRange(100,10000)][int]$WaitMilliseconds = 1500,
        [ValidateRange(5,500)][int]$PollMilliseconds = 20
    )
    # 面板 UIA：找 name「搜索网络结果」的 ListItem（真机探测：mmui::XTableCell，
    # 支持 Invoke+SelectionItem）。面板树晚于窗口出现，≤WaitMilliseconds 轮询；
    # 读不到返回 $null，由打开状态机退回 legacy 时序。
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        try {
            $root = [Windows.Automation.AutomationElement]::FromHandle($OverlayHwnd)
            if ($null -ne $root) {
                $nodes = $root.FindAll(
                    [Windows.Automation.TreeScope]::Descendants,
                    [Windows.Automation.Condition]::TrueCondition)
                foreach ($node in $nodes) {
                    try {
                        $current = $node.Current
                        if ([string]$current.Name -ne '搜索网络结果') { continue }
                        if ([string]$current.ControlType.ProgrammaticName.Replace('ControlType.','') -ne 'ListItem') { continue }
                        return $node
                    } catch { continue }
                }
            }
        } catch {}
        # 每轮都必须执行超时判断与休眠：面板失焦即收起后 HWND 失效会让
        # FromHandle 持续抛异常，catch 里 continue 会退化成无休眠死循环。
        if ($clock.ElapsedMilliseconds -ge $WaitMilliseconds) { return $null }
        Start-Sleep -Milliseconds $PollMilliseconds
    }
}

function Find-WeixinSubmitButton {
    param([Parameter(Mandatory)][IntPtr]$PluginHwnd)
    # 落地页「搜索」按钮（name=搜索、带 InvokePattern；真机探测）。读不到返回 $null。
    try {
        $root = [Windows.Automation.AutomationElement]::FromHandle($PluginHwnd)
        if ($null -eq $root) { return $null }
        $nodes = $root.FindAll(
            [Windows.Automation.TreeScope]::Descendants,
            [Windows.Automation.Condition]::TrueCondition)
        foreach ($node in $nodes) {
            try {
                $current = $node.Current
                if ([string]$current.Name -ne '搜索') { continue }
                if ([string]$current.ControlType.ProgrammaticName.Replace('ControlType.','') -ne 'Button') { continue }
                $pattern = $null
                if (-not $node.TryGetCurrentPattern(
                    [Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { continue }
                return $node
            } catch { continue }
        }
    } catch {}
    return $null
}

function Invoke-WeixinSubmitButton {
    param([Parameter(Mandatory)][IntPtr]$PluginHwnd)
    # Invoke「搜索」按钮；按钮不存在或不可 Invoke 返回 $false。
    $button = Find-WeixinSubmitButton $PluginHwnd
    if ($null -eq $button) { return $false }
    $pattern = $null
    if (-not $button.TryGetCurrentPattern(
        [Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { return $false }
    $pattern.Invoke()
    return $true
}

function Invoke-WeixinSearchboxElementClick {
    param(
        [Parameter(Mandatory)][object]$SearchboxElement,
        [Parameter(Mandatory)][IntPtr]$PluginHwnd,
        [Parameter(Mandatory)][scriptblock]$PluginGuard
    )
    # 搜索框中心带命中核对的一次成对点击；点击后的焦点核对由调用方轮询完成。
    # UIA BoundingRectangle 是物理坐标（线程已固定 Per-Monitor V2）。
    $b = $SearchboxElement.Current.BoundingRectangle
    if ([double]$b.Width -le 0 -or [double]$b.Height -le 0) { throw 'SEARCHBOX_RECT_INVALID' }
    $x = [int]([double]$b.Left + [double]$b.Width / 2)
    $y = [int]([double]$b.Top + [double]$b.Height / 2)
    if (-not [WechatSouyisouWin32]::SetCursorPos($x,$y)) { throw 'MOUSE_POSITION_FAILED' }
    Start-Sleep -Milliseconds 100
    $hitGuard = {
        $cursor = New-Object WechatSouyisouWin32+POINT
        if (
            -not [WechatSouyisouWin32]::GetCursorPos([ref]$cursor) -or
            $cursor.X -ne $x -or $cursor.Y -ne $y
        ) { return $false }
        $hitRoot = [WechatSouyisouWin32]::GetAncestor(
            [WechatSouyisouWin32]::WindowFromPoint($cursor),2)
        return ($hitRoot -eq $PluginHwnd) -and [bool](& $PluginGuard)
    }
    Invoke-SafeMouseClick { [WechatSouyisouWin32]::SendLeftClick() } $hitGuard
}

function Invoke-VerifiedWeixinUaSearchSubmission {
    param(
        [Parameter(Mandatory)][string]$Query,
        [Parameter(Mandatory)][scriptblock]$ForegroundGuard,
        [AllowNull()][scriptblock]$RestoreForeground,
        # 写入并返回 @{ element=…; value=…; readback_matched=… }；找不到搜索框抛 SEARCHBOX_NOT_FOUND。
        [Parameter(Mandatory)][scriptblock]$WriteAndReadback,
        # param($element) → 搜索框是否持有键盘焦点（控件不可用返回 $false）
        [Parameter(Mandatory)][scriptblock]$GetElementHasFocus,
        # param($element) 一次 UIA SetFocus()
        [Parameter(Mandatory)][scriptblock]$SetElementFocus,
        # param($element) 带命中核对的中心点击
        [Parameter(Mandatory)][scriptblock]$ClickElementCenter,
        # 原子 Enter（前台插件 guard 由调用方封入）
        [AllowNull()][scriptblock]$SubmitChord,
        # Invoke 落地页「搜索」按钮；$null 时提交核实失败不再兜底
        [AllowNull()][scriptblock]$SubmitButtonInvoke,
        # param($element) → @{ searchbox_focus=[bool]; button_present=[bool] }
        [Parameter(Mandatory)][scriptblock]$GetSubmitState,
        [bool]$Submit = $true,
        [hashtable]$Diagnostics = @{ readback_matched=$false }
    )
    # 一次输入尝试：SetValue+逐字读回 → 提交前焦点确认链 → 原子 Enter → 提交核实
    # （未确认且按钮仍在时 Invoke「搜索」按钮兜底一次）。
    try {
        $Diagnostics.readback_matched = $false
        $writeClock = [Diagnostics.Stopwatch]::StartNew()
        $written = & $WriteAndReadback
        $Diagnostics.readback_matched = [bool]$written.readback_matched
        if (-not $Diagnostics.readback_matched) {
            throw 'SEARCH_INPUT_READBACK_MISMATCH'
        }
        $Diagnostics.set_value_ms = [int]$writeClock.ElapsedMilliseconds
        if ($Submit -and $SubmitChord) {
            # 提交前焦点确认链（前台恢复 → SetFocus → 命中核对点击）。
            Invoke-WeixinSearchboxFocusChain $written.element `
                $ForegroundGuard $RestoreForeground `
                $GetElementHasFocus $SetElementFocus $ClickElementCenter `
                -Diagnostics $Diagnostics
            $Diagnostics.submit_method = Invoke-WeixinSearchSubmitConfirmed `
                $SubmitChord $GetSubmitState $SubmitButtonInvoke $written.element `
                -Diagnostics $Diagnostics
        }
        return [pscustomobject]@{
            input_verified=$true; submitted=[bool]($Submit -and $SubmitChord)
            input_method='uia_value_pattern'
        }
    } catch {
        if ($_.Exception.Message -in @(
            'SEARCH_INPUT_READBACK_MISMATCH','SEARCHBOX_NOT_FOUND',
            'SEARCHBOX_VALUE_PATTERN_UNAVAILABLE','SEARCH_INPUT_FOCUS_FAILED',
            'SEARCH_SUBMIT_UNCONFIRMED','FOREGROUND_LOST','CLICK_TARGET_LOST',
            'MOUSE_DELIVERY_INCOMPLETE','UIA_ROOT_UNAVAILABLE','SEARCHBOX_RECT_INVALID'
        )) { throw }
        throw 'SEARCH_INPUT_FOCUS_FAILED'
    }
}

function Test-ListHasActionableCandidates {
    param([string]$Text, [string]$PersonName, [AllowEmptyCollection()][object[]]$Links)
    if ([string]::IsNullOrWhiteSpace($Text) -or [string]::IsNullOrWhiteSpace($PersonName)) {
        return $false
    }
    # CF_HTML 在部分微信版本/页面主题下不提供 href；UIA 语义候选不依赖
    # 链接，因此不能仅因 Links 为空就跳过真实候选。
    return $Text.IndexOf($PersonName, [StringComparison]::Ordinal) -ge 0
}

function Test-WindowRectDimensions {
    param([int]$Width, [int]$Height)
    return $Width -ge 400 -and $Height -ge 300 -and
        $Width -le 10000 -and $Height -le 10000 -and
        ([int64]$Width * [int64]$Height) -le 40000000
}

function Test-DetailEvidence {
    param([string]$DetailText, [string]$ResultText, [string]$AssociationName, [string]$PersonName)
    if ([string]::IsNullOrWhiteSpace($DetailText) -or $DetailText.Length -lt 80) { return $false }
    if ([string]::Equals($DetailText.Trim(), $ResultText.Trim(), [StringComparison]::Ordinal)) { return $false }
    $hasTarget = $DetailText.IndexOf($PersonName, [StringComparison]::Ordinal) -ge 0 -or
        $DetailText.IndexOf($AssociationName, [StringComparison]::Ordinal) -ge 0
    $hasDocumentMarker = $DetailText -match '公众号|联系人|联系电话|会议|协会|来源|发布时间|阅读'
    return $hasTarget -and $hasDocumentMarker
}

function Test-DetailNeedsOcr {
    param([string]$DetailText, [string]$ResultText, [string]$AssociationName, [string]$PersonName)
    if (Test-ResultPageEvidence $DetailText $ResultText) { return $false }
    if ([string]::IsNullOrWhiteSpace($DetailText)) { return $true }
    $detailLines = @($DetailText -split '\r?\n' | ForEach-Object { $_.Trim() })
    foreach ($line in $detailLines) {
        if ($line.IndexOf($PersonName, [StringComparison]::Ordinal) -ge 0 -and
            @(Get-MobileCandidates $line).Count) {
            return $false
        }
    }
    $listMarkerCount = @(@('全部','文章','账号','相关搜索') | Where-Object {
        $detailLines -contains $_
    }).Count
    if ($listMarkerCount -ge 3) { return $false }
    # 已确认离开列表但没有可验证的“姓名+手机”文本时，允许 OCR。纯图片/PDF
    # 可能复制不到目标主体、PDF 字样或任何正文。
    return $true
}

function Get-ValidatedOcrText {
    param([object]$Result, [int]$ExpectedImageCount)
    if (-not $Result -or -not ($Result.ok -is [bool]) -or $Result.ok -ne $true -or
        -not ($Result.text -is [string]) -or
        -not ($Result.image_count -is [int]) -or
        [int]$Result.image_count -ne $ExpectedImageCount -or
        [string]::IsNullOrWhiteSpace([string]$Result.text) -or
        ([string]$Result.text).Length -gt 2000000) {
        throw 'OCR_FAILED'
    }
    [string]$Result.text
}

function Test-OcrEvidenceAttribution {
    param([string]$OcrText, [string]$AssociationName, [string]$PersonName)
    if ([string]::IsNullOrWhiteSpace($OcrText)) { return $false }
    $compactOcr = [regex]::Replace($OcrText, '\s+', '')
    $compactPerson = [regex]::Replace($PersonName, '\s+', '')
    return $compactOcr.IndexOf($compactPerson, [StringComparison]::Ordinal) -ge 0
}

function Test-NewOcrViewportHash {
    param([AllowEmptyCollection()][string[]]$ExistingHashes, [string]$CandidateHash)
    return -not [string]::IsNullOrWhiteSpace($CandidateHash) -and
        $ExistingHashes -notcontains $CandidateHash
}

function ConvertTo-MouseWheelData {
    param([int]$Delta)
    [BitConverter]::ToUInt32([BitConverter]::GetBytes([int32]$Delta), 0)
}

function ConvertTo-SafeDiagnosticRecords {
    param([AllowEmptyCollection()][object[]]$Records)
    @($Records | ForEach-Object {
        [pscustomobject]@{
            ordinal = if ($null -ne $_.ordinal) { [int]$_.ordinal } else { $null }
            stage = if ($_.stage) { [string]$_.stage } else { 'detail_judge' }
            reason = if ($_.reason) { [string]$_.reason } else { 'checked_before_failure' }
            text_length = if ($null -ne $_.text_length) {
                [int]$_.text_length
            } elseif ($_.text -is [string]) {
                ([string]$_.text).Length
            } else { 0 }
            detail_hash = if ($_.detail_hash) { [string]$_.detail_hash } else { $null }
            ocr_hashes = @($_.ocr_hashes | ForEach-Object { [string]$_ })
            ocr_region = if ($_.ocr_region) { [string]$_.ocr_region } else { $null }
        }
    })
}

function Test-ResultPageEvidence {
    param([string]$Text, [string]$OriginalResultText)
    if ([string]::IsNullOrWhiteSpace($Text) -or $Text.Length -lt 80) { return $false }
    if ([string]::IsNullOrWhiteSpace($OriginalResultText)) { return $false }
    if ([string]::Equals(
        $Text.Trim(), $OriginalResultText.Trim(), [StringComparison]::Ordinal)) {
        return $true
    }

    # 搜一搜会动态更新“最近读过”、时间和图片加载状态，不能要求全文逐字一致。
    # 同时验证列表固定栏目和多条原始长文本，避免把单篇详情误判为结果页。
    $navigationMarkers = @('全部', '文章', '账号', '相关搜索')
    $textLines = @($Text -split '\r?\n' | ForEach-Object { $_.Trim() })
    $markerMatches = @($navigationMarkers | Where-Object { $textLines -contains $_ }).Count
    if ($markerMatches -lt 3) { return $false }

    $originalLines = @($OriginalResultText -split '\r?\n' | ForEach-Object {
        $_.Trim()
    } | Where-Object {
        $_.Length -ge 12 -and $navigationMarkers -notcontains $_
    } | Select-Object -Unique)
    if ($originalLines.Count -lt 3) { return $false }
    $overlap = @($originalLines | Where-Object {
        $Text.IndexOf($_, [StringComparison]::Ordinal) -ge 0
    }).Count
    return $overlap -ge 3
}

function Test-SearchResultReady {
    param(
        [string]$Text,
        [string]$Query,
        [AllowNull()][string]$AssociationName,
        [AllowNull()][string]$PersonName,
        [bool]$InputVerified = $true
    )
    if (-not $InputVerified) { return $false }
    if ([string]::IsNullOrWhiteSpace($Text) -or $Text.Length -lt 80) {
        return $false
    }
    if (
        -not [string]::IsNullOrWhiteSpace($Query) -and
        [string]::Equals(
            $Text.Trim(), $Query.Trim(), [StringComparison]::Ordinal
        )
    ) {
        return $false
    }
    if (-not [string]::IsNullOrWhiteSpace($Query)) {
        # 微信可能把中文查询中的普通空格、全角空格或换行去掉；仅忽略排版
        # 空白，仍要求全部查询字符按原顺序出现在当前复制文本中。
        $normalizedText = [regex]::Replace($Text.Trim(), '\s+', '')
        $normalizedQuery = [regex]::Replace($Query.Trim(), '\s+', '')
        if (
            $normalizedText.IndexOf(
                $normalizedQuery, [StringComparison]::Ordinal
            ) -lt 0
        ) {
            return $false
        }
    }
    $normalizedReadyText = [regex]::Replace($Text.Trim(), '\s+', '')
    foreach ($requiredName in @($AssociationName, $PersonName)) {
        if (
            -not [string]::IsNullOrWhiteSpace($requiredName) -and
            $normalizedReadyText.IndexOf(
                ([regex]::Replace($requiredName.Trim(), '\s+', '')),
                [StringComparison]::Ordinal
            ) -lt 0
        ) { return $false }
    }
    # 搜一搜结果页的稳定栏目是比固定 sleep 更可靠的就绪信号；要求三个栏目，
    # 避免把搜索输入框、加载提示或单篇详情误判为结果列表。
    $navigationMarkers = @('全部', '文章', '账号', '相关搜索')
    $textLines = @($Text -split '\r?\n' | ForEach-Object { $_.Trim() })
    $markerMatches = @(
        $navigationMarkers | Where-Object { $textLines -contains $_ }
    ).Count
    return $markerMatches -ge 3
}

function Invoke-CollectFramework {
    param(
        [object[]]$Items, [int]$Limit, [string]$AssociationName, [string]$PersonName,
        [scriptblock]$OpenItem, [scriptblock]$ReadDetail, [scriptblock]$CloseDetail,
        [scriptblock]$Scroll, [AllowNull()][scriptblock]$Judge
    )
    $seen = @{}
    $checked = 0
    $evidenceItems = @()
    foreach ($item in $Items) {
        if ($checked -ge [math]::Min(10, $Limit)) { break }
        $key = "$($item.title)|$($item.source)|$($item.date)"
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        & $OpenItem $item
        try {
            $detail = [string](& $ReadDetail $item)
            $checked++
            $evidenceItems += [pscustomobject]@{
                title = [string]$item.title; source = [string]$item.source
                date = [string]$item.date; text = $detail
            }
            $result = Invoke-EvidenceJudge $detail $AssociationName $PersonName $Judge
            if ($result.inconclusive) {
                return [pscustomobject]@{
                    status = 'inconclusive'; checked = $checked
                    evidence_items = $evidenceItems; judge = $result
                }
            }
            if ($result.matched) {
                return [pscustomobject]@{
                    status = 'found'; checked = $checked; evidence_items = $evidenceItems; judge = $result
                }
            }
        } finally { & $CloseDetail }
        if ($item.scroll_after) { & $Scroll }
    }
    [pscustomobject]@{
        status = 'not_found'; checked = $checked; evidence_items = $evidenceItems; judge = $null
    }
}
