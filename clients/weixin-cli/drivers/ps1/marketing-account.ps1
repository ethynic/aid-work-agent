# Native current-account evidence for marketing binding and sending. Never returns the WeChat ID.

function Get-WeixinMarketingProfile($Session) {
    $profiles = @(
        foreach ($window in @(Get-VisibleWindowList -ProcessIds @([uint32]$Session.ProcessId))) {
            $id = Get-WindowIdentityByHwnd $window.Hwnd
            if ($null -eq $id -or $id.ProcessId -ne $Session.ProcessId -or
                $id.ClassName -cne 'Qt51514QWindowToolSaveBits') { continue }
            $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$window.Hwnd)
            $class = [Windows.Automation.PropertyCondition]::new(
                [Windows.Automation.AutomationElement]::ClassNameProperty, 'mmui::ProfileView')
            foreach ($profile in $root.FindAll([Windows.Automation.TreeScope]::Subtree, $class)) {
                if (-not $profile.Current.IsOffscreen -and $profile.Current.ProcessId -eq $Session.ProcessId) {
                    @{ Handle = $window.Hwnd; Element = $profile }
                }
            }
        }
    )
    if ($profiles.Count -gt 1) { Throw-DriverError 'UI_CHANGED' '微信本人资料卡不唯一' }
    if ($profiles.Count -eq 1) { return $profiles[0] }
}

function Read-WeixinMarketingProfileAccount($Profile) {
    $headerClass = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::ClassNameProperty, 'mmui::ProfileHeaderUi')
    $headers = @($Profile.Element.FindAll([Windows.Automation.TreeScope]::Descendants, $headerClass))
    if ($headers.Count -ne 1) { return }
    $rowClass = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::ClassNameProperty, 'mmui::XHBoxView')
    $accounts = @(
        foreach ($row in $headers[0].FindAll([Windows.Automation.TreeScope]::Descendants, $rowClass)) {
            $children = @($row.FindAll(
                [Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition))
            $labels = @($children | Where-Object {
                $_.Current.ClassName -ceq 'mmui::XTextView' -and
                ([string]$_.Current.Name).Trim() -cmatch '^(微信号|WeChat ID)\s*[:：]?$'
            })
            if ($labels.Count -eq 0) { continue }
            $fields = @($children | Where-Object { $_.Current.ClassName -ceq 'mmui::ProfileTextView' })
            if ($labels.Count -ne 1 -or $fields.Count -ne 1) {
                Throw-DriverError 'UI_CHANGED' '微信号字段不唯一'
            }
            $name = [string]$fields[0].Current.Name
            if ($name -cmatch '^[A-Za-z0-9_-]{3,64}$') { $name }
        }
    )
    if ($accounts.Count -gt 1) { Throw-DriverError 'UI_CHANGED' '微信号字段不唯一' }
    if ($accounts.Count -eq 1) { return $accounts[0] }
}

function Get-WeixinMarketingAccountKey {
    try {
        Add-Type -AssemblyName System.Security
        $directory = Join-Path $env:LOCALAPPDATA 'aid-weixin'
        $null = [IO.Directory]::CreateDirectory($directory)
        $path = Join-Path $directory 'marketing-account-key.dpapi'
        if (-not [IO.File]::Exists($path)) {
            $bytes = [byte[]]::new(32)
            $random = [Security.Cryptography.RandomNumberGenerator]::Create()
            try {
                $random.GetBytes($bytes)
                $encrypted = [Security.Cryptography.ProtectedData]::Protect(
                    $bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
                $temp = Join-Path $directory ('marketing-account-' + [Guid]::NewGuid() + '.tmp')
                try {
                    [IO.File]::WriteAllBytes($temp, $encrypted)
                    try { [IO.File]::Move($temp, $path) }
                    catch [IO.IOException] { if (-not [IO.File]::Exists($path)) { throw } }
                } finally {
                    if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
                }
            } finally {
                [Array]::Clear($bytes, 0, $bytes.Length)
                $random.Dispose()
            }
        }
        $key = [Security.Cryptography.ProtectedData]::Unprotect(
            [IO.File]::ReadAllBytes($path), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
        if ($key.Length -ne 32) { throw 'invalid key' }
        return ,$key
    } catch {
        Throw-DriverError 'CONFIG_MISSING' '无法读取本机微信账号核验密钥'
    }
}

function Get-WeixinMarketingAvatarPoint($Session) {
    Assert-WeixinNativeSelectedSession $Session
    $tabbars = @(Get-WeixinNativeElements $Session.Handle ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'MainView.main_tabbar' |
        Where-Object { $_.Current.ProcessId -eq $Session.ProcessId -and -not $_.Current.IsOffscreen })
    if ($tabbars.Count -ne 1) { Throw-DriverError 'UI_CHANGED' '微信主导航栏不可核对' }
    $avatarClass = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::ClassNameProperty, 'mmui::ContactHeadView')
    $avatars = @($tabbars[0].FindAll([Windows.Automation.TreeScope]::Descendants, $avatarClass) |
        Where-Object { $_.Current.ProcessId -eq $Session.ProcessId -and -not $_.Current.IsOffscreen })
    if ($avatars.Count -ne 1) { Throw-DriverError 'UI_CHANGED' '微信本人头像不可核对' }
    $avatar = $avatars[0]
    $bounds = $avatar.Current.BoundingRectangle
    if ($bounds.IsEmpty -or $bounds.Width -le 0 -or $bounds.Height -le 0) {
        Throw-DriverError 'UI_CHANGED' '微信本人头像不可见'
    }
    $x = [int]($bounds.Left + $bounds.Width / 2)
    $y = [int]($bounds.Top + $bounds.Height / 2)
    $runtimeId = $avatar.GetRuntimeId() -join '.'
    if (-not $runtimeId -or (Get-WeixinNativeElementIdAtPoint $x $y) -cne $runtimeId -or
        -not (Test-WeixinForeground $Session.Handle)) {
        Throw-DriverError 'UI_CHANGED' '微信本人头像点击位置不可核对'
    }

    return @{ ScreenX = $x; ScreenY = $y }
}

function Get-WeixinMarketingAccountFingerprint($Session) {
    Assert-WeixinNativeSelectedSession $Session
    if (-not (Test-WeixinForeground $Session.Handle)) {
        Throw-DriverError 'FOREGROUND_LOST' '微信主窗口已不在前台'
    }
    if ($null -ne (Get-WeixinMarketingProfile $Session)) {
        Throw-DriverError 'UI_CHANGED' '请先关闭已打开的微信资料卡'
    }

    $profile = $null
    $account = $null
    try {
        $deadline = [DateTime]::UtcNow.AddMilliseconds(2000)
        for ($attempt = 0; $attempt -lt 2 -and [DateTime]::UtcNow -lt $deadline; $attempt++) {
            # Only a click with no visible effect qualifies for one rechecked attempt.
            $profile = Get-WeixinMarketingProfile $Session
            $popupObserved = $null -ne $profile
            if (-not $popupObserved) {
                $point = Get-WeixinMarketingAvatarPoint $Session
                Send-WeixinPostMessageClick -Hwnd $Session.Handle @point
            }
            $waitUntil = $deadline
            if ($attempt -eq 0 -and -not $popupObserved) {
                $half = $deadline.AddMilliseconds(-1000)
                if ($half -gt [DateTime]::UtcNow) { $waitUntil = $half }
            }
            do {
                $profile = Get-WeixinMarketingProfile $Session
                $foreground = [WeixinProbeWin32]::GetForegroundWindow().ToInt64()
                if ($null -ne $profile) {
                    $popupObserved = $true
                    $waitUntil = $deadline
                }
                if ($null -ne $profile -and $foreground -eq $profile.Handle) {
                    $account = Read-WeixinMarketingProfileAccount $profile
                    if ($account) { break }
                } elseif ($foreground -ne $Session.Handle) {
                    $identity = Get-WindowIdentityByHwnd $foreground
                    if ($null -eq $identity -or $identity.ProcessId -ne $Session.ProcessId -or
                        $identity.ClassName -cne 'Qt51514QWindowToolSaveBits') {
                        Throw-DriverError 'FOREGROUND_LOST' '微信本人资料卡已不在预期窗口'
                    }
                    $popupObserved = $true
                    $waitUntil = $deadline
                }
                if ([DateTime]::UtcNow -lt $waitUntil) { Start-Sleep -Milliseconds 80 }
            } while ([DateTime]::UtcNow -lt $waitUntil)
            if ($account -or $popupObserved) { break }
        }
        if (-not $account) { Throw-DriverError 'UI_CHANGED' '无法核对当前登录微信号' }
    } finally {
        # 只关闭本次打开并仍在前台的资料卡。
        if ($null -ne $profile -and (Test-WeixinForeground $profile.Handle)) {
            $closingHandle = $profile.Handle
            Send-WeixinKeyChord @('ESC') { Test-WeixinForeground $closingHandle }
            $deadline = [DateTime]::UtcNow.AddMilliseconds(1800)
            while ($null -ne (Get-WeixinMarketingProfile $Session) -and [DateTime]::UtcNow -lt $deadline) {
                Start-Sleep -Milliseconds 80
            }
        }
    }
    if ($null -ne (Get-WeixinMarketingProfile $Session) -or -not (Test-WeixinForeground $Session.Handle)) {
        Throw-DriverError 'UI_CHANGED' '无法确认微信资料卡已关闭'
    }
    Assert-WeixinNativeSelectedSession $Session
    $key = Get-WeixinMarketingAccountKey
    $mac = [Security.Cryptography.HMACSHA256]::new($key)
    try {
        $value = $mac.ComputeHash([Text.Encoding]::UTF8.GetBytes('weixin.marketing.account.v1:' + $account))
        return ([BitConverter]::ToString($value)).Replace('-', '').ToLowerInvariant()
    } finally {
        [Array]::Clear($key, 0, $key.Length)
        $mac.Dispose()
    }
}
