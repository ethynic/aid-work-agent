# 本地库轻量登录探测。与操作驱动使用同一主窗口选择规则，纯读取。
# 不加入交互桌面门禁、互斥、二维码截图或窗口恢复。
param([switch]$ProbeLoop)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot '_common.ps1')

try {
    Initialize-WeComWin32
    # 轻量探测保持 DPI best-effort，不因无法设置调用进程 DPI 而中断。
    try { Set-WeComDpiContext } catch { }

    $probe = {
        $all = @(Get-WeComTopLevelWindows)
        $candidates = @(Get-WeComMainWindows $all)
        if ($candidates.Count -eq 0) {
            if ($null -ne (Find-WeComLoginWindow $all)) {
                return @{ login_state = 'need_login' }
            }
            $candidates = @(Get-WeComMainWindows $all -NeedsRestore)
            if ($candidates.Count -eq 0) {
                return @{ login_state = 'offline' }
            }
        }

        $data = @{ login_state = 'online'; window_pid = $null }
        if (Test-WeComMainWindowAmbiguous $candidates) { $data.window_error = 'WINDOW_AMBIGUOUS' }
        else {
            $data.window_pid = $candidates[0].Pid
            # Reuse only the selected process's executable. An unavailable path
            # or version leaves login intact for the existing PID-specific probe.
            try {
                $process = Get-Process -Id $data.window_pid -ErrorAction Stop
                $path = $process.Path
                if ($process.Id -eq $data.window_pid -and [IO.Path]::GetFileName($path) -ieq 'WXWork.exe') {
                    $version = (Get-Item -LiteralPath $path -ErrorAction Stop).VersionInfo.FileVersion
                    if ($version) { $data.window_version = $version.Trim() }
                }
            } catch {}
        }
        if (-not $candidates[0].Visible) { $data.window_hidden = $true }
        return $data
    }
    $probeId = 0
    do {
        if ($ProbeLoop) {
            $request = [Console]::In.ReadLine()
            $probeId++
            if ($request -cne "probe $probeId") { break }
        }
        $data = & $probe
        if ($ProbeLoop) { $data.probe_id = $probeId }
        Write-DriverJson @{ ok = $true; data = $data }
    } while ($ProbeLoop)
    exit 0
} catch {
    $raw = [string]$_.Exception.Message
    if ($raw.Length -gt 300) { $raw = $raw.Substring(0, 300) }
    Write-DriverJson @{ ok = $false; code = 'INTERNAL_ERROR'; message = ('本地库登录探测内部错误：' + $raw) }
    exit 0
}
