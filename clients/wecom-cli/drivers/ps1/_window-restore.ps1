# 已识别的企微主窗口恢复。只在需要窗口的操作入口执行。
function Assert-WeComRestoreIdentity($Expected) {
    $all = @(Get-WeComTopLevelWindows)
    if ($null -ne (Find-WeComLoginWindow $all)) {
        Throw-DriverError 'NOT_LOGGED_IN' '检测到企业微信登录窗口，请登录后重试'
    }
    $main = $all | Where-Object { $_.Hwnd -eq $Expected.Hwnd -and $_.Pid -eq $Expected.Pid }
    if (-not $main -or -not (Test-WeComMainWindow $main)) {
        Throw-DriverError 'UI_CHANGED' '企业微信原主窗口已变化，请手动打开后重试'
    }
    return $main
}

function Wait-WeComRestoredWindow($Expected) {
    for ($sample = 0; $sample -lt 8; $sample++) {
        if ($sample -gt 0) { Start-Sleep -Milliseconds 100 }
        $window = Assert-WeComRestoreIdentity $Expected
        if ($window.Visible -and -not $window.Minimized) { return $window }
    }
    return $null
}

function Get-WeComTrayButtons([switch]$Expander) {
    # 沿微信 CLI 的通知区入口，只枚举当前桌面的 Windows Explorer 通知区。
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $session = (Get-Process -Id $PID).SessionId
    $explorer = Join-Path $env:WINDIR 'explorer.exe'
    $shellIds = @(Get-Process -Name explorer -ErrorAction SilentlyContinue | Where-Object {
        $_.SessionId -eq $session -and $_.Path -eq $explorer
    } | ForEach-Object Id)

    $condition = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::Button)
    foreach ($shell in @(Get-WeComTopLevelWindows -ProcessIds $shellIds)) {
        if (-not $shell.Visible -or $shell.Class -cnotin @('Shell_TrayWnd', 'Shell_SecondaryTrayWnd',
                'TopLevelWindowForOverflowXamlIsland', 'NotifyIconOverflowWindow')) { continue }
        $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$shell.Hwnd)
        if ($null -eq $root) { continue }
        foreach ($node in $root.FindAll([Windows.Automation.TreeScope]::Descendants, $condition)) {
            $item = $node.Current
            if (-not (Test-WeComTrayButton $item $shell.Pid -Expander:$Expander)) { continue }
            $invoke = $null
            if ($node.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$invoke)) {
                @{ Node = $node; Pattern = $invoke; Pid = $shell.Pid }
            }
        }
    }
}

function Test-WeComTrayButton($Item, [int64]$ShellPid, [switch]$Expander) {
    if ($Item.IsOffscreen -or $Item.ProcessId -ne $ShellPid -or $Item.ClassName -cne 'SystemTray.NormalButton') { return $false }
    if ($Expander) {
        return $Item.AutomationId -ceq 'SystemTrayIcon' -and $Item.Name -cin @('显示隐藏的图标', 'Show hidden icons')
    }
    return $Item.AutomationId -ceq 'NotifyItemIcon' -and $Item.Name -cin @('企业微信', 'WeCom', 'WeChat Work')
}

function Invoke-WeComTrayRestore($Expected) {
    try {
        $icons = @(Get-WeComTrayButtons)
        if ($icons.Count -eq 0) {
            $expanders = @(Get-WeComTrayButtons -Expander)
            if ($expanders.Count -ne 1) {
                Throw-DriverError 'UI_CHANGED' '无法唯一确认通知区展开按钮，请手动打开企业微信'
            }
            if ((Assert-WeComRestoreIdentity $Expected).Visible) { return }
            if (-not (Test-WeComTrayButton $expanders[0].Node.Current $expanders[0].Pid -Expander)) {
                Throw-DriverError 'UI_CHANGED' '通知区展开按钮已变化，请手动打开企业微信'
            }
            $expanders[0].Pattern.Invoke()
            Start-Sleep -Milliseconds 400
            $icons = @(Get-WeComTrayButtons)
        }
        if ($icons.Count -ne 1) {
            Throw-DriverError 'UI_CHANGED' '无法唯一确认企业微信通知区图标，请手动打开企业微信'
        }
        if ((Assert-WeComRestoreIdentity $Expected).Visible) { return }
        if (-not (Test-WeComTrayButton $icons[0].Node.Current $icons[0].Pid)) {
            Throw-DriverError 'UI_CHANGED' '企业微信通知区图标已变化，请手动打开企业微信'
        }
        $icons[0].Pattern.Invoke()
    } catch {
        if ($_.Exception.Message -like 'WECOMDRIVE|*') { throw }
        Throw-DriverError 'UI_CHANGED' '无法访问企业微信通知区图标，请手动打开企业微信'
    }
}

function Invoke-WeComWindowRestore($Expected) {
    $window = Assert-WeComRestoreIdentity $Expected
    if ($window.Minimized -or -not $window.Visible) {
        [void][WeComWin32]::ShowWindowAsync([IntPtr]$window.Hwnd, 9) # SW_RESTORE
        $window = Wait-WeComRestoredWindow $Expected
        if (-not $window -and -not (Assert-WeComRestoreIdentity $Expected).Visible) {
            Invoke-WeComTrayRestore $Expected
            $window = Wait-WeComRestoredWindow $Expected
        }
    }
    if (-not $window) {
        Throw-DriverError 'UI_CHANGED' '企业微信原主窗口未能恢复，请手动打开后重试'
    }
    for ($attempt = 0; $attempt -lt 3; $attempt++) {
        if ($attempt -gt 0) { Start-Sleep -Milliseconds 100 }
        $current = Assert-WeComRestoreIdentity $Expected
        if (-not $current.Visible -or $current.Minimized) { break }
        if (Set-WeComWindowForeground $Expected.Hwnd) {
            $current = Assert-WeComRestoreIdentity $Expected
            if ($current.Visible -and -not $current.Minimized -and
                    [WeComWin32]::GetForegroundWindow() -eq [IntPtr]$Expected.Hwnd) { return }
        }
    }
    Throw-DriverError 'UI_CHANGED' '未能将恢复的企业微信原主窗口置前，请手动打开后重试'
}
