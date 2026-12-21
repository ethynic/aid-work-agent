# 双点标定与企微标题复制；UTF-8 BOM
function Get-WeComPointCachePath {
    return (Join-Path (Join-Path $env:LOCALAPPDATA 'AidWorkAgent\wecom-cli') 'send-points.json')
}

function Write-WeComCalibrationTrace([string]$Phase, $Point) {
    try {
        $fields = foreach ($name in @('title_x', 'title_y', 'input_x', 'input_y', 'divider_x', 'w', 'h', 'dpi')) {
            $value = $Point.$name
            if ($value -is [int] -or $value -is [long]) { "$name=$value" }
            else { "$name=unavailable" }
        }
        Write-DriverLog ('calibration phase=' + $Phase + ' ' + ($fields -join ' '))
    } catch {}
}

function Test-WeComInputPoint($Main, $Point) {
    return ($Point.divider_x -is [int] -or $Point.divider_x -is [long]) -and
        ($Point.input_x -is [int] -or $Point.input_x -is [long]) -and
        ($Point.input_y -is [int] -or $Point.input_y -is [long]) -and
        $Point.divider_x -gt 0 -and $Point.input_x -gt $Point.divider_x -and
        $Point.input_x -lt $Main.W -and $Point.input_y -gt ($Main.H / 2) -and $Point.input_y -lt $Main.H
}

function Test-WeComCalibrationGeometry($Main, $Point, [int]$Dpi) {
    if ($Dpi -le 0 -or -not (Test-WeComInputPoint $Main $Point)) { return $false }
    # 左侧导航和会话列表的宽度跟随 DPI 和布局，不能以总窗口宽度的占比判断。
    $scale = $Dpi / 96.0
    return $Point.divider_x -ge (96 * $scale) -and $Point.divider_x -le (1000 * $scale) -and
        $Point.title_x -ge ($Point.divider_x + [int](8 * $scale)) -and
        $Point.title_x -le ($Point.divider_x + [int](100 * $scale)) -and $Point.title_x -lt $Main.W -and
        $Point.title_y -ge [int](12 * $scale) -and $Point.title_y -le [int](56 * $scale) -and $Point.title_y -lt $Main.H
}

function Get-WeComCachedPoints([int64]$Hwnd) {
    $main = Get-WeComWindowInfo ([IntPtr]$Hwnd)
    $dpi = [int][WeComWin32]::GetDpiForWindow([IntPtr]$Hwnd)
    $path = Get-WeComPointCachePath
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try { $point = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json }
    catch { return $null }
    # 外部联系人会自动展开右侧客户栏，只增加主窗宽度；左侧标题和输入区坐标不动。
    # schema 2 没有分隔线，按缓存失效处理，由常规标定重新核对并保存。
    if ($point.schema -ne 3 -or $point.w -gt $main.W -or $point.h -ne $main.H -or
            $point.dpi -ne $dpi -or $point.title_x -isnot [int] -or $point.title_y -isnot [int] -or
            -not (Test-WeComCalibrationGeometry $main $point $dpi)) { return $null }
    return @{ x = [int]$point.title_x; y = [int]$point.title_y; divider_x = [int]$point.divider_x;
        input_x = [int]$point.input_x; input_y = [int]$point.input_y;
        w = $main.W; h = $main.H; dpi = $dpi; cache_path = $path; source = 'cache' }
}

function Get-WeComTitlePoint([int64]$Hwnd, [string]$ImagePath) {
    $main = Get-WeComWindowInfo ([IntPtr]$Hwnd)
    $dpi = [int][WeComWin32]::GetDpiForWindow([IntPtr]$Hwnd)
    if ($dpi -le 0) { Throw-DriverError 'UI_CHANGED' '无法取得企业微信窗口 DPI，未发送消息' }
    $url = ([string]$env:AIDWORK_RUNTIME_SERVER).TrimEnd('/')
    $token = [string]$env:AIDWORK_RUNTIME_DEVICE_TOKEN
    if (-not $url -or -not $token) { Throw-DriverError 'CONFIG_MISSING' '缺少 Runtime 配对信息，无法标定坐标，未发送消息' }
    Add-Type -AssemblyName System.Drawing
    $source = [Drawing.Image]::FromFile($ImagePath)
    try {
        if ($source.Width -ne $main.W -or $source.Height -ne $main.H) {
            Throw-DriverError 'UI_CHANGED' '标定截图与当前窗口尺寸不一致，未发送消息'
        }
        $memory = [IO.MemoryStream]::new()
        try {
            $source.Save($memory, [Drawing.Imaging.ImageFormat]::Png)
            $bytes = $memory.ToArray()
        } finally { $memory.Dispose() }
    } finally { $source.Dispose() }
    $image = 'data:image/png;base64,' + [Convert]::ToBase64String($bytes)
    $request = @{ image = $image }
    try {
        $body = [Text.Encoding]::UTF8.GetBytes(($request | ConvertTo-Json -Depth 8 -Compress))
        $response = Invoke-RestMethod -Uri ($url + '/api/local-tools/runtime/wecom/calibrate') -Method Post -Headers @{ Authorization = ('Bearer ' + $token) } -ContentType 'application/json' -Body $body -TimeoutSec 60
    } catch {
        $status = 0
        if ($null -ne $_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
        if ($status -eq 401) { Throw-DriverError 'CONFIG_MISSING' 'Runtime 配对身份无效，无法标定坐标，未发送消息' }
        Throw-DriverError 'CONTENT_UNAVAILABLE' ('GLM 双点标定失败（HTTP ' + $status + '），未发送消息')
    }
    $raw = ([string]$response.content).Trim()
    if ($raw.StartsWith('```')) { $raw = ($raw -replace '^```(?:json)?\s*', '' -replace '\s*```$', '').Trim() }
    try { $point = $raw | ConvertFrom-Json -ErrorAction Stop }
    catch {
        Write-WeComCalibrationTrace 'candidate_unreadable'
        Throw-DriverError 'CONTENT_UNAVAILABLE' 'GLM 双点坐标不是 JSON，未发送消息'
    }
    Write-WeComCalibrationTrace 'candidate' @{
        title_x = $point.title_x; title_y = $point.title_y; input_x = $point.input_x; input_y = $point.input_y;
        divider_x = $point.divider_x; w = $main.W; h = $main.H; dpi = $dpi
    }
    foreach ($field in @('divider_x','title_x','title_y','input_x','input_y')) {
        if ($point.$field -isnot [int] -and $point.$field -isnot [long]) {
            Write-WeComCalibrationTrace 'candidate_rejected'
            Throw-DriverError 'CONTENT_UNAVAILABLE' ('GLM 双点坐标缺少整数 ' + $field + '，未发送消息')
        }
    }
    if ($point.error -or -not (Test-WeComCalibrationGeometry $main $point $dpi)) {
        Write-WeComCalibrationTrace 'candidate_rejected'
        Throw-DriverError 'CONTENT_UNAVAILABLE' 'GLM 双点不在标题或输入区域，未发送消息'
    }
    return @{ x = [int]$point.title_x; y = [int]$point.title_y; divider_x = [int]$point.divider_x;
        input_x = [int]$point.input_x; input_y = [int]$point.input_y;
        w = $main.W; h = $main.H; dpi = $dpi;
        cache_path = (Get-WeComPointCachePath); source = 'glm' }
}

function Save-WeComTitlePoint($Point) {
    $dir = Split-Path -Parent $Point.cache_path
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    @{ schema = 3; w = $Point.w; h = $Point.h; dpi = $Point.dpi;
        title_x = $Point.x; title_y = $Point.y; divider_x = $Point.divider_x;
        input_x = $Point.input_x; input_y = $Point.input_y } |
        ConvertTo-Json -Compress | Set-Content -LiteralPath $Point.cache_path -Encoding UTF8
}

function Clear-WeComCachedTitlePointOnCopyFailure($Point, [string]$Failure) {
    if ($Point.source -ne 'cache' -or $Failure -ne 'title_copy_unconfirmed') { return }
    if (Test-Path -LiteralPath $Point.cache_path) {
        Remove-Item -LiteralPath $Point.cache_path -Force -ErrorAction Stop
    }
}
function Send-WeComTitleDoubleClick([int64]$Hwnd, [int]$ScreenX, [int]$ScreenY) {
    # 两次 WM_LBUTTONDOWN 只是两个单击，标题选择需真正的 WM_LBUTTONDBLCLK。
    $point = New-Object WeComWin32+POINT
    $point.X = $ScreenX; $point.Y = $ScreenY
    [void][WeComWin32]::ScreenToClient([IntPtr]$Hwnd, [ref]$point)
    $lp = [IntPtr](($point.Y -shl 16) -bor ($point.X -band 0xFFFF))
    $ok = [WeComWin32]::PostMessageW([IntPtr]$Hwnd, 0x0201, [IntPtr]1, $lp)
    Start-Sleep -Milliseconds 60
    $ok = [WeComWin32]::PostMessageW([IntPtr]$Hwnd, 0x0202, [IntPtr]::Zero, $lp) -and $ok
    Start-Sleep -Milliseconds 80
    $ok = [WeComWin32]::PostMessageW([IntPtr]$Hwnd, 0x0203, [IntPtr]1, $lp) -and $ok
    Start-Sleep -Milliseconds 60
    $ok = [WeComWin32]::PostMessageW([IntPtr]$Hwnd, 0x0202, [IntPtr]::Zero, $lp) -and $ok
    if (-not $ok) { Throw-DriverError 'UI_CHANGED' '标题双击消息未成功投递，未输入或发送消息' }
}

function Get-WeComTitleEditWindow([int64]$Hwnd, [int]$ScreenX, [int]$ScreenY) {
    # 标题编辑框可能已因上一次点击存在；从目标主窗枚举，避免 WindowFromPoint
    # 在企微被其他窗口遮挡时误取到前台应用的 HWND。
    $main = Get-WeComWindowInfo ([IntPtr]$Hwnd)
    $dpi = [int][WeComWin32]::GetDpiForWindow([IntPtr]$Hwnd)
    $headerBottom = $main.Y + [int][Math]::Ceiling(64 * $dpi / 96)
    $edits = New-Object System.Collections.ArrayList
    $callback = [WeComWin32+EnumWindowsProc]{
        param($child, $unused)
        $info = Get-WeComWindowInfo $child
        if ($info.Class -eq 'EditWnd' -and $info.Visible -and $info.Pid -eq $main.Pid -and
                $info.X -le $ScreenX -and $ScreenX -lt ($info.X + $info.W) -and
                $info.Y -le $ScreenY -and $ScreenY -lt ($info.Y + $info.H) -and
                $info.Y -ge $main.Y -and ($info.Y + $info.H) -le $headerBottom) {
            [void]$edits.Add($info.Hwnd)
        }
        return $true
    }
    [void][WeComWin32]::EnumChildWindows([IntPtr]$Hwnd, $callback, [IntPtr]::Zero)
    if ($edits.Count -gt 1) { Throw-DriverError 'UI_CHANGED' '标题位置存在多个编辑框，未输入或发送消息' }
    if ($edits.Count -eq 0) { return [IntPtr]::Zero }
    return [IntPtr][int64]$edits[0]
}

function Wait-WeComTitleEditWindow([int64]$Hwnd, [int]$ScreenX, [int]$ScreenY, [switch]$Closed) {
    $timeoutMs = if ($Closed) { 1000 } else { 400 }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        $edit = Get-WeComTitleEditWindow -Hwnd $Hwnd -ScreenX $ScreenX -ScreenY $ScreenY
        if (($edit -eq [IntPtr]::Zero) -eq $Closed.IsPresent) { return $edit }
        Start-Sleep -Milliseconds 40
    } while ($clock.ElapsedMilliseconds -lt $timeoutMs)
    if ($Closed) { throw 'title_edit_not_reset' }
    return [IntPtr]::Zero
}

function Get-WeComGroupTitleEditWindow([int64]$Hwnd, [int]$ScreenX, [int]$ScreenY, [switch]$RequireForeground) {
    # 上一步已经点击输入区，等旧编辑框退出后再点击标题。
    [void](Wait-WeComTitleEditWindow -Hwnd $Hwnd -ScreenX $ScreenX -ScreenY $ScreenY -Closed)
    if ($RequireForeground -and [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd) { throw 'window_changed' }
    # 一次点击会从未选中态选中完整群名；重复点击可能取消全选。
    [void](Send-WeComClick -Hwnd $Hwnd -ScreenX $ScreenX -ScreenY $ScreenY)
    return (Wait-WeComTitleEditWindow -Hwnd $Hwnd -ScreenX $ScreenX -ScreenY $ScreenY)
}

function Get-WeComCopyFocusTrace($Copy) {
    Initialize-WeComSearchFocusWin32
    $targetPid = [uint32]0
    $thread = [WeComWin32]::GetWindowThreadProcessId($Copy.target_hwnd, [ref]$targetPid)
    $info = New-Object WeComSearchFocusWin32+GUITHREADINFO
    $info.cbSize = [Runtime.InteropServices.Marshal]::SizeOf([type][WeComSearchFocusWin32+GUITHREADINFO])
    $foreground = [WeComSearchFocusWin32]::GetForegroundWindow()
    $fields = 'target_pid=' + $targetPid + ' target_thread=' + $thread + ' foreground_hwnd=' + $foreground.ToInt64()
    if ($thread -ne 0 -and [WeComSearchFocusWin32]::GetGUIThreadInfo($thread, [ref]$info)) {
        $fields += ' active_hwnd=' + $info.hwndActive.ToInt64() + ' focus_hwnd=' + $info.hwndFocus.ToInt64() +
            ' focus_root_hwnd=' + [WeComSearchFocusWin32]::GetAncestor($info.hwndFocus, 2).ToInt64() +
            ' caret_hwnd=' + $info.hwndCaret.ToInt64() +
            ' caret_root_hwnd=' + [WeComSearchFocusWin32]::GetAncestor($info.hwndCaret, 2).ToInt64()
        if ($info.hwndCaret -ne [IntPtr]::Zero) {
            $fields += ' caret_client_rect=' + ($info.rcCaret.Left, $info.rcCaret.Top, $info.rcCaret.Right, $info.rcCaret.Bottom -join ',')
        }
    } else { $fields += ' thread_focus=unavailable' }
    $cursor = New-Object WeComSearchFocusWin32+POINT
    if ([WeComSearchFocusWin32]::GetCursorPos([ref]$cursor)) {
        $fields += ' cursor_screen=' + $cursor.X + ',' + $cursor.Y
    } else { $fields += ' cursor_screen=unavailable' }
    return $fields
}

function Write-WeComCopyTrace($Clock, [string]$Kind, [string]$Phase, $Copy, $Sequence, [switch]$WithFocus) {
    # 不读剪贴板正文。所有额外采样和日志写入只用于本机排障。
    try {
        if ($null -eq $Sequence) {
            try { $Sequence = [WeComWin32]::GetClipboardSequenceNumber() } catch {}
        }
        $observedMs = $Clock.ElapsedMilliseconds
        if ($Phase -in @('copy_chord_begin', 'composer_copy_begin')) { $Copy.before_seq = $Sequence }
        if ($null -ne $Copy.before_seq -and $null -ne $Sequence -and $Sequence -ne $Copy.before_seq -and
                $null -eq $Copy.first_change_observed_ms) {
            $Copy.first_change_observed_ms = $observedMs
        }
        $ownerFields = 'owner_hwnd=unavailable'
        try {
            $owner = [WeComWin32]::GetClipboardOwner()
            $ownerFields = 'owner_hwnd=' + $owner.ToInt64()
            $ownerPid = [uint32]0
            if ($owner -ne [IntPtr]::Zero -and [WeComWin32]::GetWindowThreadProcessId($owner, [ref]$ownerPid) -ne 0) {
                $ownerFields += ' owner_pid=' + $ownerPid + ' owner_is_wecom=' + ($ownerPid -eq $Copy.main_pid)
            }
        } catch {}
        $focusFields = ''
        if ($WithFocus) {
            try { $focusFields = ' ' + (Get-WeComCopyFocusTrace $Copy) }
            catch { $focusFields = ' focus_sample=unavailable' }
        }
        $baselineSeq = if ($null -eq $Copy.baseline_seq) { 'unavailable' } else { $Copy.baseline_seq }
        $beforeSeq = if ($null -eq $Copy.before_seq) { 'unavailable' } else { $Copy.before_seq }
        $currentSeq = if ($null -eq $Sequence) { 'unavailable' } else { $Sequence }
        $firstChange = if ($null -ne $Copy.first_change_observed_ms) { $Copy.first_change_observed_ms }
            elseif ($null -eq $Copy.before_seq -or $null -eq $Sequence) { 'unavailable' }
            else { 'none' }
        $attemptField = if ($Copy.attempt) { ' copy_attempt=' + $Copy.attempt } else { '' }
        Write-DriverLog ($Kind + ' phase=' + $Phase + ' elapsed_ms=' + $observedMs + ' scope=' + $Copy.scope +
            ' main_hwnd=' + $Copy.main_hwnd + ' target_hwnd=' + $Copy.target_hwnd.ToInt64() +
            ' baseline_seq=' + $baselineSeq + ' seq_before=' + $beforeSeq +
            ' seq=' + $currentSeq + ' first_change_observed_ms=' + $firstChange +
            ' ' + $ownerFields + $Copy.geometry + $attemptField + $focusFields)
    } catch {}
}

function Write-WeComTitleCopyTrace($Clock, [string]$Phase, $Copy, $Sequence, [switch]$WithFocus) {
    Write-WeComCopyTrace $Clock 'title_copy' $Phase $Copy $Sequence -WithFocus:$WithFocus
}

function Get-WeComWindowCrop([IntPtr]$Hwnd, $Main, [Drawing.Rectangle]$Region) {
    if (-not ('WeComWindowCapture' -as [type])) {
        Add-Type -ReferencedAssemblies 'System.dll', 'System.Core.dll', 'System.Drawing.dll' -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;
using System.Threading.Tasks;

public static class WeComWindowCapture {
    [DllImport("user32.dll")]
    private static extern bool PrintWindow(IntPtr hwnd, IntPtr dc, uint flags);

    public static Bitmap Crop(IntPtr hwnd, int width, int height, Rectangle region) {
        // PrintWindow can wait for the target. A late render must not delay or persist evidence.
        Task<Bitmap> capture = Task.Run(() => {
            using (var window = new Bitmap(width, height, PixelFormat.Format24bppRgb)) {
                using (var graphics = Graphics.FromImage(window)) {
                    IntPtr dc = graphics.GetHdc();
                    try {
                        if (!PrintWindow(hwnd, dc, 2)) return null;
                    } finally { graphics.ReleaseHdc(dc); }
                }
                // A fully black render provides no evidence of the target control.
                foreach (int row in new[] { region.Top + region.Height / 4, region.Top + region.Height / 2, region.Top + region.Height * 3 / 4 }) {
                    for (int x = region.Left; x < region.Right; x++) {
                        if ((window.GetPixel(x, row).ToArgb() & 0x00ffffff) != 0)
                            return window.Clone(region, PixelFormat.Format24bppRgb);
                    }
                }
                return null;
            }
        });
        if (capture.Wait(750)) return capture.Result;
        capture.ContinueWith(completed => {
            if (completed.Status == TaskStatus.RanToCompletion && completed.Result != null)
                completed.Result.Dispose();
        });
        return null;
    }
}
'@
    }
    return [WeComWindowCapture]::Crop($Hwnd, $Main.W, $Main.H, $Region)
}

function Test-WeComTitleWindowUnchanged([IntPtr]$Hwnd, $Main, [int]$Dpi) {
    if (-not [WeComWin32]::IsWindow($Hwnd) -or [WeComWin32]::GetDpiForWindow($Hwnd) -ne $Dpi) { return $false }
    $current = Get-WeComWindowInfo $Hwnd
    return ($current.Pid -eq $Main.Pid -and $current.X -eq $Main.X -and $current.Y -eq $Main.Y -and
        $current.W -eq $Main.W -and $current.H -eq $Main.H)
}

function Save-WeComCopyFailure([IntPtr]$Hwnd, $Main, $Point, [int]$Dpi, [int]$ScreenX, [int]$ScreenY, [string]$Scope, [switch]$Composer) {
    if (-not $script:DriverLogPath) { return }
    $logKind = if ($Composer) { 'text_send' } else { 'title_copy' }
    $fileKind = if ($Composer) { 'composer' } else { 'title' }
    try {
        if ($Dpi -le 0 -or -not (Test-WeComTitleWindowUnchanged $Hwnd $Main $Dpi)) { throw 'geometry_changed' }
        Add-Type -AssemblyName System.Drawing
        $scale = $Dpi / 96.0
        $left = [int]$Point.divider_x
        $height = [Math]::Min($Main.H, [int][Math]::Ceiling(64 * $scale))
        $region = [Drawing.Rectangle]::new($left, 0, $Main.W - $left, $height)
        $windowX = $ScreenX - $Main.X
        $windowY = $ScreenY - $Main.Y
        if ($Composer) {
            $radiusX = [int][Math]::Ceiling(112 * $scale)
            $radiusY = [int][Math]::Ceiling(52 * $scale)
            $left = [Math]::Max($left + 1, $windowX - $radiusX)
            $top = [Math]::Max([int]($Main.H / 2), $windowY - $radiusY)
            $right = [Math]::Min($Main.W, $windowX + $radiusX + 1)
            $bottom = [Math]::Min($Main.H, $windowY + $radiusY + 1)
            $region = [Drawing.Rectangle]::new($left, $top, $right - $left, $bottom - $top)
        }
        if (-not $region.Contains($windowX, $windowY)) { throw 'point_outside_crop' }
        # Render only the original HWND. A desktop fallback could include another app or a pop-up.
        $crop = Get-WeComWindowCrop $Hwnd $Main $region
        if ($null -eq $crop) { throw 'render_failed' }
        try {
            if (-not (Test-WeComTitleWindowUnchanged $Hwnd $Main $Dpi)) { throw 'geometry_changed' }
            $leftMargin = [int][Math]::Ceiling(18 * $scale)
            $topMargin = [int][Math]::Ceiling(36 * $scale)
            $markX = $windowX - $left + $leftMargin
            $markY = $windowY - $region.Y + $topMargin
            $file = $fileKind + '-copy-failure-' + $Scope + '-' + [Guid]::NewGuid().ToString('N') + '.png'
            $path = Join-Path (Split-Path -Parent $script:DriverLogPath) $file
            $image = [Drawing.Bitmap]::new($region.Width + $leftMargin, $region.Height + $topMargin)
            try {
                $graphics = [Drawing.Graphics]::FromImage($image)
                try {
                    $pen = [Drawing.Pen]::new([Drawing.Color]::Firebrick, [single][Math]::Ceiling(2 * $scale))
                    try {
                        $graphics.Clear([Drawing.Color]::White)
                        $graphics.DrawImageUnscaled($crop, $leftMargin, $topMargin)
                        $graphics.DrawString("Click in window ($windowX, $windowY)", [Drawing.SystemFonts]::MessageBoxFont,
                            [Drawing.Brushes]::Firebrick, [single]4, [single]3)
                        # The gutter guides and open center leave the clicked pixels visible.
                        $graphics.DrawLine($pen, $markX, $topMargin - [int][Math]::Ceiling(12 * $scale), $markX, $topMargin - 2)
                        $graphics.DrawLine($pen, 2, $markY, $leftMargin - 2, $markY)
                        $radius = [int][Math]::Ceiling(16 * $scale)
                        $arm = [int][Math]::Ceiling(5 * $scale)
                        foreach ($directionX in @(-1, 1)) {
                            foreach ($directionY in @(-1, 1)) {
                                $cornerX = $markX + $directionX * $radius
                                $cornerY = $markY + $directionY * $radius
                                $endX = $cornerX + $directionX * $arm
                                $endY = $cornerY + $directionY * $arm
                                if ($endX -lt $leftMargin -or $endX -ge $image.Width -or
                                        $endY -lt $topMargin -or $endY -ge $image.Height) { continue }
                                $graphics.DrawLine($pen, $cornerX, $cornerY, $endX, $cornerY)
                                $graphics.DrawLine($pen, $cornerX, $cornerY, $cornerX, $endY)
                            }
                        }
                    } finally { $pen.Dispose() }
                } finally { $graphics.Dispose() }
                $image.Save($path, [Drawing.Imaging.ImageFormat]::Png)
            } finally { $image.Dispose() }
        } finally { $crop.Dispose() }
        Write-DriverLog ($logKind + ' phase=screenshot_saved scope=' + $Scope + ' file=' + $file + ' dpi=' + $Dpi +
            ' crop_window_xywh=' + ($region.X, $region.Y, $region.Width, $region.Height -join ',') +
            ' click_screen_xy=' + ($ScreenX, $ScreenY -join ',') +
            ' click_window_xy=' + ($windowX, $windowY -join ',') + ' click_image_xy=' + ($markX, $markY -join ','))
    } catch {
        try {
            $reason = $_.Exception.Message
            if ($reason -notin @('geometry_changed', 'point_outside_crop', 'render_failed')) { $reason = 'capture_error' }
            Write-DriverLog ($logKind + ' phase=screenshot_unavailable scope=' + $Scope + ' reason=' + $reason)
        } catch {}
    }
}

function Get-WeComCopiedTitle([int64]$Hwnd, [string]$Section, $Point, [switch]$Calibration,
    [string]$CalibrationName, [switch]$RetryUnconfirmed, [switch]$SelfConversation, [switch]$RequireForeground, [string]$CurrentChatState) {
    # 只接受本次企微复制的新序号、企微所有者及非空标题；旧剪贴板内容不参与核对。
    Add-Type -AssemblyName System.Windows.Forms
    $main = Get-WeComWindowInfo ([IntPtr]$Hwnd)
    $screenX = [int]($main.X + $Point.x)
    $screenY = [int]($main.Y + $Point.y)
    $failure = ''
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $phase = 'title_ui'
    $copyTrace = @{ scope = $(if ($Calibration) { 'calibration' } else { 'target' });
        main_hwnd = $Hwnd; target_hwnd = [IntPtr]$Hwnd; main_pid = $main.Pid }
    try {
        $copyStartSeq = [WeComWin32]::GetClipboardSequenceNumber()
        if ($CurrentChatState -and -not $CurrentChatState.EndsWith(".$copyStartSeq")) { throw 'clipboard_changed' }
        $copyTrace.baseline_seq = $copyStartSeq
        if (-not [WeComWin32]::IsWindow([IntPtr]$Hwnd)) { throw 'window_changed' }
        if ($Section -notin @('group', 'contact', 'other')) { throw 'section_missing' }
        if (-not (Test-WeComInputPoint $main $Point)) { throw 'input_point_invalid' }
        if ($Calibration -and -not (Set-WeComWindowForeground $Hwnd)) { throw 'window_changed' }
        # 失败路径可能清缓存，先保留本次使用的双点供下次标定对照。
        try {
            $copyTrace.dpi = [int][WeComWin32]::GetDpiForWindow([IntPtr]$Hwnd)
            $source = if ($Point.source -cin @('cache', 'glm')) { $Point.source } else { 'unknown' }
            Write-DriverLog ('title_copy phase=points_used elapsed_ms=' + $clock.ElapsedMilliseconds +
                ' scope=' + $copyTrace.scope + ' main_hwnd=' + $Hwnd + ' source=' + $source +
                ' window_xywh=' + ($main.X, $main.Y, $main.W, $main.H -join ',') +
                ' title_x=' + ($screenX - $main.X) + ' title_y=' + ($screenY - $main.Y) +
                ' input_x=' + $Point.input_x + ' input_y=' + $Point.input_y)
        } catch {}
        $maxAttempts = if ($Calibration) { 3 } elseif ($RetryUnconfirmed) { 2 } else { 1 }
        $retainSelfTitle = $SelfConversation -and $RetryUnconfirmed -and $Section -eq 'contact' -and
            -not $RequireForeground -and -not $Calibration
        if ($retainSelfTitle -or $CurrentChatState) {
            $originalOwner = [WeComWin32]::GetClipboardOwner()
            function Assert-TitleCopySourceUnchanged {
                if ([WeComWin32]::GetClipboardSequenceNumber() -ne $copyStartSeq -or
                        [WeComWin32]::GetClipboardOwner() -ne $originalOwner) { throw 'clipboard_changed' }
            }
        }
        $resetSelfComposer = $false
        :copyAttempt for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
            if (($RequireForeground -or $attempt -gt 1) -and ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd -or
                    -not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi))) { throw 'window_changed' }
            if ($CalibrationName -and $attempt -eq 3) {
                Write-WeComTitleCopyTrace $clock 'reopen_self' $copyTrace
                Open-WeComNamedChat -Hwnd $Hwnd -Name $CalibrationName
                if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi)) { throw 'window_changed' }
            }
            $phase = 'title_ui'
            $copyTrace.attempt = $attempt
            $copyTrace.before_seq = $null
            $copyTrace.first_change_observed_ms = $null
            $copyTrace.target_hwnd = [IntPtr]$Hwnd
            # 只切换焦点，使上一次群标题留下的编辑框关闭；后续输入仍须先核对标题。
            if ($resetSelfComposer) {
                # 本人标题首次复制无新序号，第二轮先确认输入区真正取得光标，再按原方式选标题。
                Initialize-WeComSearchFocusWin32
                Initialize-WeComForegroundInput
                $info = New-Object WeComSearchFocusWin32+GUITHREADINFO
                $info.cbSize = [Runtime.InteropServices.Marshal]::SizeOf([type][WeComSearchFocusWin32+GUITHREADINFO])
                Assert-TitleCopySourceUnchanged
                if (-not [WeComSearchFocusWin32]::GetGUIThreadInfo(0, [ref]$info) -or
                        $info.hwndActive -ne [IntPtr]$Hwnd -or $info.hwndFocus -ne [IntPtr]$Hwnd -or
                        -not (Enter-WeComTextComposer $main $Point)) { throw 'window_changed' }
            } else {
                [void](Send-WeComClick -Hwnd $Hwnd -ScreenX ([int]($main.X + $Point.input_x)) -ScreenY ([int]($main.Y + $Point.input_y)))
            }
            Start-Sleep -Milliseconds 120
            Write-WeComTitleCopyTrace $clock 'title_ui_begin' $copyTrace
            if ($resetSelfComposer -or $CurrentChatState) {
                if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi) -or
                        -not (Test-WeComTextComposerFocus $main $Point @{})) { throw 'window_changed' }
                Assert-TitleCopySourceUnchanged
            }
            $copyHwnd = [IntPtr]::Zero
            if ($Section -eq 'group') {
                $copyHwnd = Get-WeComGroupTitleEditWindow -Hwnd $Hwnd -ScreenX $screenX -ScreenY $screenY -RequireForeground:$RequireForeground
            }
            if ($copyHwnd -eq [IntPtr]::Zero) {
                if ($RequireForeground -and [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd) { throw 'window_changed' }
                Send-WeComTitleDoubleClick -Hwnd $Hwnd -ScreenX $screenX -ScreenY $screenY
                $copyHwnd = [IntPtr]$Hwnd
            }
            $copyTrace.target_hwnd = $copyHwnd
            if ($copyHwnd -ne [IntPtr]$Hwnd) {
                $titleForeground = if ($RequireForeground) { [WeComWin32]::GetForegroundWindow() -eq [IntPtr]$Hwnd }
                    else { Set-WeComWindowForeground $Hwnd }
                if (-not $titleForeground -or -not (Send-WeComTitleEditChord -MainHwnd $Hwnd -EditHwnd $copyHwnd -Vk 0x41)) {
                    throw 'title_select_failed'
                }
            }
            Write-WeComTitleCopyTrace $clock 'title_ui_end' $copyTrace
            Start-Sleep -Milliseconds 120
            if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi) -or
                    ($attempt -gt 1 -and [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd)) { throw 'window_changed' }
            $phase = 'copy_chord'
            $beforeCopy = [WeComWin32]::GetClipboardSequenceNumber()
            Write-WeComTitleCopyTrace $clock 'copy_chord_begin' $copyTrace $beforeCopy -WithFocus
            if ($resetSelfComposer -or $CurrentChatState) { Assert-TitleCopySourceUnchanged }
            if ($RequireForeground -and [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd) { throw 'window_changed' }
            $copyPosted = if ($copyHwnd -ne [IntPtr]$Hwnd) { Send-WeComTitleEditChord -MainHwnd $Hwnd -EditHwnd $copyHwnd -Vk 0x43 }
                else { Send-WeComSelfTitleCopy -MainHwnd $Hwnd }
            if (-not $copyPosted) {
                Write-WeComTitleCopyTrace $clock 'title_copy_failed' $copyTrace -WithFocus
                if ($attempt -lt $maxAttempts) { continue }
                throw 'title_copy_failed'
            }
            Write-WeComTitleCopyTrace $clock 'copy_chord_end' $copyTrace -WithFocus
            $deadline = [DateTime]::UtcNow.AddMilliseconds(1500)
            $copySeq = $null
            $copyOwner = [IntPtr]::Zero
            $resampling = $false
            while ([DateTime]::UtcNow -lt $deadline) {
                if ($null -eq $copySeq) {
                    $seq = [WeComWin32]::GetClipboardSequenceNumber()
                    if ($seq -eq $beforeCopy) {
                        # 本人标题两次复制都未产生新序号时，保留选区，在第二次原等待内就地补一次。
                        if ($retainSelfTitle -and $attempt -eq 2 -and $beforeCopy -eq $copyStartSeq -and
                                [DateTime]::UtcNow -ge $deadline.AddMilliseconds(-750)) {
                            $retainSelfTitle = $false
                            if ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd -or
                                    -not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi)) { throw 'window_changed' }
                            if ([WeComWin32]::GetClipboardSequenceNumber() -ne $beforeCopy) { continue }
                            if ([WeComWin32]::GetClipboardOwner() -ne $originalOwner) { throw 'clipboard_changed' }
                            if (-not (Send-WeComSelfTitleCopy -MainHwnd $Hwnd)) { throw 'title_copy_failed' }
                            Write-WeComTitleCopyTrace $clock 'copy_chord_retained' $copyTrace -WithFocus
                            continue
                        }
                        Start-Sleep -Milliseconds 75
                        continue
                    }
                    $phase = 'copy_read'
                    $copyOwner = [WeComWin32]::GetClipboardOwner()
                    $ownerPid = [uint32]0
                    if ($copyOwner -eq [IntPtr]::Zero -or
                            [WeComWin32]::GetWindowThreadProcessId($copyOwner, [ref]$ownerPid) -eq 0 -or
                            $ownerPid -ne $main.Pid) {
                        Write-WeComTitleCopyTrace $clock 'copy_owner_changed' $copyTrace $seq
                        if ($attempt -lt $maxAttempts) { continue copyAttempt }
                        throw 'clipboard_changed'
                    }
                    $copySeq = $seq
                }
                if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi) -or
                        (($RequireForeground -or $resampling) -and [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd)) { throw 'window_changed' }
                Write-WeComTitleCopyTrace $clock 'copy_read_begin' $copyTrace $copySeq
                $observedSeq = [WeComWin32]::GetClipboardSequenceNumber()
                $sameOwner = $copyOwner -eq [WeComWin32]::GetClipboardOwner()
                if ($sameOwner -and $copySeq -eq $observedSeq) {
                    try { $title = [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText) }
                    catch {
                        Write-WeComTitleCopyTrace $clock 'copy_read_unavailable' $copyTrace $copySeq
                        Start-Sleep -Milliseconds 75
                        continue
                    }
                    Write-WeComTitleCopyTrace $clock 'copy_read_end' $copyTrace $copySeq
                    $observedSeq = [WeComWin32]::GetClipboardSequenceNumber()
                    $sameOwner = $copyOwner -eq [WeComWin32]::GetClipboardOwner()
                }
                if (-not $sameOwner -or $copySeq -ne $observedSeq) {
                    $reason = if ($sameOwner) { 'copy_read_generation_changed' } else { 'copy_owner_changed' }
                    Write-WeComTitleCopyTrace $clock $reason $copyTrace $observedSeq
                    # 本人标题可能分批发布格式。丢弃旧读数，仅在原所有者未变时重新采样一代。
                    if ($Calibration -and $CalibrationName -and $sameOwner -and -not $resampling) {
                        $copySeq = $observedSeq
                        $resampling = $true
                        continue
                    }
                    if ($attempt -lt $maxAttempts) { continue copyAttempt }
                    throw 'clipboard_changed'
                }
                if (-not [string]::IsNullOrWhiteSpace($title)) {
                    if ($resampling) {
                        if ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd -or
                            -not (Test-WeComTitleWindowUnchanged ([IntPtr]$Hwnd) $main $copyTrace.dpi)) { throw 'window_changed' }
                        if ([DateTime]::UtcNow -ge $deadline -or
                            -not [string]::Equals($title, $CalibrationName, [StringComparison]::Ordinal)) {
                            if ($attempt -lt $maxAttempts) { continue copyAttempt }
                            throw 'clipboard_changed'
                        }
                    }
                    if ($resampling -or $attempt -gt 1) { Write-WeComTitleCopyTrace $clock 'copy_recovered' $copyTrace $copySeq }
                    return $title
                }
                Write-WeComTitleCopyTrace $clock 'copy_empty' $copyTrace $copySeq
                Start-Sleep -Milliseconds 75
            }
            if ($null -ne $copySeq) {
                if ($attempt -lt $maxAttempts) { continue }
                throw 'title_copy_unconfirmed'
            }
            if ($CurrentChatState) {
                Assert-TitleCopySourceUnchanged
                return $null
            }
            if ($attempt -lt $maxAttempts) {
                $resetSelfComposer = $retainSelfTitle
                Write-WeComTitleCopyTrace $clock 'copy_chord_unconfirmed' $copyTrace -WithFocus
            }
        }
        throw 'title_copy_unconfirmed'
    } catch {
        $failure = $_.Exception.Message
        if ($CurrentChatState -and $failure -in @('clipboard_changed','title_copy_unconfirmed','title_copy_failed')) {
            Write-WeComTitleCopyTrace $clock 'fallback_search' $copyTrace
            return $null
        }
        if (($RetryUnconfirmed -or $Calibration) -and $failure -notin @('window_changed', 'section_missing', 'input_point_invalid',
                'title_edit_not_reset', 'title_select_failed', 'title_copy_failed', 'clipboard_changed', 'title_copy_unconfirmed')) {
            $failure = $phase + '_failed'
        }
        Write-WeComTitleCopyTrace $clock ($phase + '_failed') $copyTrace -WithFocus
        if ($phase -in @('copy_chord', 'copy_read')) {
            Save-WeComCopyFailure ([IntPtr]$Hwnd) $main $Point $copyTrace.dpi $screenX $screenY $copyTrace.scope
        }
    } finally {
        # 可编辑群名会持有子窗口焦点，妨碍下一会话的主窗 Ctrl+F。只退出本轮打开且仍在原位的编辑框。
        $edit = $copyTrace.target_hwnd
        if ($edit -ne [IntPtr]$Hwnd -and [WeComWin32]::GetForegroundWindow() -eq [IntPtr]$Hwnd) {
            try {
                if ((Get-WeComTitleEditWindow $Hwnd $screenX $screenY) -eq $edit -and
                        [WeComForegroundInput]::KeyPress([IntPtr]$Hwnd, 0x1B, $false, $edit)) {
                    [void](Wait-WeComTitleEditWindow $Hwnd $screenX $screenY -Closed)
                }
            } catch { Write-WeComTitleCopyTrace $clock 'title_edit_not_reset' $copyTrace -WithFocus }
        }
    }
    if ($failure -and -not $CurrentChatState) {
        try { Clear-WeComCachedTitlePointOnCopyFailure -Point $Point -Failure $failure }
        catch { $failure += ';title_cache_invalidate_failed' }
    }
    if ($failure) { Throw-DriverError 'UI_CHANGED' ('标题复制失败（' + $failure + '），未输入或发送消息') }
}


function Invoke-WeComLiveSessionProbe($SessionPython, $SessionPid, $SessionScope, $SessionDigest) {
    $program = Join-Path $PSScriptRoot '..\py\wecom_session_match.py'
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $SessionPython
    $start.Arguments = '-I -B "' + $program + '" ' + $SessionPid + ' ' + $SessionScope + ' ' + $SessionDigest
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $child = [Diagnostics.Process]::Start($start)
    try {
        if (-not $child.WaitForExit(4000)) { $child.Kill(); return 'timeout' }
        if ($child.ExitCode -eq 0) { return $child.StandardOutput.ReadToEnd().Trim() }
    } finally { $child.Dispose() }
}

function Test-WeComSingleSessionWindow($Main) {
    # 草稿查询只指向最近打开的会话。排除其他聊天窗口和未关闭的搜索面板。
    $windows = @(Get-WeComTopLevelWindows -ProcessIds @($Main.Pid) | Where-Object {
        $_.Visible -and $_.Class -notin @('TitleBarWindow','PerryShadowWnd') -and
            (($_.W -gt 1 -and $_.H -gt 1) -or [WeComWin32]::IsIconic([IntPtr]$_.Hwnd))
    })
    return $windows.Count -eq 1 -and $windows[0].Hwnd -eq $Main.Hwnd
}

function Test-WeComLiveSession($Main, [string]$SessionPython, [int]$SessionPid, [string]$SessionScope, [string]$SessionDigest) {
    if (-not $SessionPython) { return $false }
    if ($Main.Pid -ne $SessionPid) { Throw-DriverError 'UI_CHANGED' '企业微信主进程已变化，未发送' }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $result = 'unknown'
    try {
        if ([WeComWin32]::GetForegroundWindow() -eq [IntPtr]$Main.Hwnd -and (Test-WeComMainWindow $Main)) {
            if (-not (Test-WeComSingleSessionWindow $Main)) { $result = 'multiple_windows' }
            else {
                $reply = Invoke-WeComLiveSessionProbe $SessionPython $SessionPid $SessionScope $SessionDigest
                if ($reply -cmatch '^(?:(?:match|mismatch):(?:cache|scan)|timeout)$') { $result = $reply }
                if ($result -like 'match:*' -and -not (Test-WeComSingleSessionWindow $Main)) { $result = 'multiple_windows' }
            }
        }
    } catch { $result = 'unknown' }
    try { Write-DriverLog "session_check result=$result elapsed_ms=$($clock.ElapsedMilliseconds)" } catch {}
    if ($result -like 'mismatch:*') {
        Throw-DriverError 'TARGET_NOT_FOUND' '当前会话与目标不一致，未发送'
    }
    if ($result -notlike 'match:*') { return $false }
    if ([WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Main.Hwnd -or
            -not (Test-WeComSearchWindowUnchanged $Main (Get-WeComWindowInfo ([IntPtr]$Main.Hwnd)))) {
        Throw-DriverError 'UI_CHANGED' '会话核对期间主窗口变化，未发送'
    }
    return $true
}

function Test-WeComTitleMatch {
    param([string]$Title, [string]$Expected, [switch]$RequireWechat, [switch]$Group)
    if ($Group) { return [string]::Equals($Title, $Expected, [StringComparison]::Ordinal) }
    if ($RequireWechat) {
        $name = $Expected -replace ' ?@微信$', ''
        return [string]::Equals($Title, ($name + '@微信'), [StringComparison]::Ordinal) -or
            [string]::Equals($Title, ($name + ' @微信'), [StringComparison]::Ordinal)
    }
    return [string]::Equals($Title, $Expected, [StringComparison]::Ordinal)
}

function Test-WeComSendTitleMatch {
    param([string]$Title, [string]$Expected, [string]$Section, [string]$Subtitle = '', [switch]$AllowPlainWechatTitle)
    if ($Section -ne 'contact') { return Test-WeComTitleMatch -Title $Title -Expected $Expected }
    $name = $Expected -replace ' ?@微信$', ''
    if (-not $name) { return $false }
    $explicitWechat = $name -cne $Expected -or $Subtitle.Trim() -ceq '微信联系人'
    if ((!$explicitWechat -or $AllowPlainWechatTitle) -and
            [string]::Equals($Title, $name, [StringComparison]::Ordinal)) {
        return $true
    }
    return Test-WeComTitleMatch -Title $Title -Expected $Expected -RequireWechat
}

function Initialize-WeComSearchFocusWin32 {
    if (-not ('WeComSearchFocusWin32' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class WeComSearchFocusWin32 {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO {
        public uint cbSize, flags;
        public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
        public RECT rcCaret;
    }
    [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint thread, ref GUITHREADINFO info);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hwnd, ref POINT point);
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT point);
}
'@
    }
}

function Initialize-WeComForegroundInput {
    if ('WeComForegroundInput' -as [type]) { return }
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class WeComForegroundInput {
    [StructLayout(LayoutKind.Sequential)] private struct LASTINPUTINFO { public uint cbSize, dwTime; }
    [DllImport("user32.dll")] private static extern bool GetLastInputInfo(ref LASTINPUTINFO info);
    public static uint LastInputTick() {
        var info = new LASTINPUTINFO { cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO)) };
        if (!GetLastInputInfo(ref info)) throw new InvalidOperationException();
        return info.dwTime;
    }
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hwnd, ref POINT point);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool GetCursorPos(out POINT point);
    [DllImport("user32.dll")] private static extern IntPtr WindowFromPoint(POINT point);
    [DllImport("user32.dll")] private static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] private static extern bool GetGUIThreadInfo(uint thread, ref GUITHREADINFO info);
    [DllImport("user32.dll")] private static extern uint SendInput(uint count, INPUT[] inputs, int size);

    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] private struct GUITHREADINFO {
        public uint cbSize, flags;
        public IntPtr hwndActive, hwndFocus, hwndCapture, hwndMenuOwner, hwndMoveSize, hwndCaret;
        public int caretLeft, caretTop, caretRight, caretBottom;
    }
    [StructLayout(LayoutKind.Sequential)] private struct INPUT { public uint type; public INPUTVALUE value; }
    [StructLayout(LayoutKind.Explicit)] private struct INPUTVALUE {
        [FieldOffset(0)] public KEYBDINPUT key;
        [FieldOffset(0)] public MOUSEINPUT mouse;
    }
    [StructLayout(LayoutKind.Sequential)] private struct KEYBDINPUT {
        public ushort vk, scan;
        public uint flags, time;
        public IntPtr extraInfo;
    }
    [StructLayout(LayoutKind.Sequential)] private struct MOUSEINPUT {
        public int x, y;
        public uint data, flags, time;
        public IntPtr extraInfo;
    }

    private static INPUT Key(ushort vk, bool up) {
        return new INPUT { type = 1, value = new INPUTVALUE { key = new KEYBDINPUT { vk = vk, flags = up ? 2u : 0u } } };
    }
    public static bool KeyPress(IntPtr target, ushort vk, bool control) {
        return KeyPress(target, vk, control, IntPtr.Zero);
    }
    public static bool KeyPress(IntPtr target, ushort vk, bool control, IntPtr expectedFocus) {
        const ushort LeftControl = 0xA2;
        INPUT keyUp = Key(vk, true);
        INPUT ctrlUp = Key(LeftControl, true);
        var inputs = control ? new[] { Key(LeftControl, false), Key(vk, false), keyUp, ctrlUp } : new[] { Key(vk, false), keyUp };
        int size = Marshal.SizeOf(typeof(INPUT));
        if (expectedFocus != IntPtr.Zero) {
            var info = new GUITHREADINFO { cbSize = (uint)Marshal.SizeOf(typeof(GUITHREADINFO)) };
            if (!GetGUIThreadInfo(0, ref info) || info.hwndActive != target || info.hwndFocus != expectedFocus ||
                GetAncestor(expectedFocus, 2) != target) return false;
        }
        if (GetForegroundWindow() != target) return false;
        uint sent = SendInput((uint)inputs.Length, inputs, size);
        if (sent == inputs.Length) return true;
        // 部分入队时只释放已经按下的键，不重投快捷键。
        if (sent > 0) {
            var releases = control ? (sent == 2 ? new[] { keyUp, ctrlUp } : new[] { ctrlUp }) : new[] { keyUp };
            SendInput((uint)releases.Length, releases, size);
        }
        return false;
    }
    public static bool TypePlainUnicode(IntPtr target, IntPtr expectedFocus, string text) {
        if (expectedFocus == IntPtr.Zero || string.IsNullOrEmpty(text)) return false;
        const uint Unicode = 0x0004;
        const uint KeyUp = 0x0002;
        var inputs = new INPUT[text.Length * 2];
        for (int i = 0; i < text.Length; i++) {
            char unit = text[i];
            if (char.IsControl(unit) || unit == '\u2028' || unit == '\u2029') return false;
            inputs[i * 2] = new INPUT { type = 1, value = new INPUTVALUE { key = new KEYBDINPUT { scan = unit, flags = Unicode } } };
            inputs[i * 2 + 1] = new INPUT { type = 1, value = new INPUTVALUE { key = new KEYBDINPUT { scan = unit, flags = Unicode | KeyUp } } };
        }
        var info = new GUITHREADINFO { cbSize = (uint)Marshal.SizeOf(typeof(GUITHREADINFO)) };
        if (!GetGUIThreadInfo(0, ref info) || info.hwndActive != target || info.hwndFocus != expectedFocus ||
            GetAncestor(expectedFocus, 2) != target || GetForegroundWindow() != target) return false;
        int size = Marshal.SizeOf(typeof(INPUT));
        uint sent = SendInput((uint)inputs.Length, inputs, size);
        // 部分入队时只补最后一个按下事件的释放，不重新投递正文。
        if (sent % 2 == 1) SendInput(1, new[] { inputs[sent] }, size);
        return sent == inputs.Length;
    }
    public static bool LeftClick(IntPtr target, int expectedX, int expectedY) {
        var down = new INPUT { value = new INPUTVALUE { mouse = new MOUSEINPUT { flags = 0x0002 } } };
        var up = new INPUT { value = new INPUTVALUE { mouse = new MOUSEINPUT { flags = 0x0004 } } };
        var inputs = new[] { down, up };
        int size = Marshal.SizeOf(typeof(INPUT));
        POINT cursor;
        if (!GetCursorPos(out cursor) || cursor.X != expectedX || cursor.Y != expectedY ||
            GetAncestor(WindowFromPoint(cursor), 2) != target || GetForegroundWindow() != target) return false;
        uint sent = SendInput(2, inputs, size);
        if (sent == 1) SendInput(1, new[] { up }, size);
        return sent == 2;
    }
}
'@
}

function Send-WeComTitleEditChord([int64]$MainHwnd, [IntPtr]$EditHwnd, [int]$Vk) {
    # 编辑框内使用真正的 Ctrl 按下/抬起事件，避免异步投递的裸字母改写群名。
    if ($EditHwnd -eq [IntPtr]::Zero) { return $false }
    Initialize-WeComForegroundInput
    return [WeComForegroundInput]::KeyPress([IntPtr]$MainHwnd, [uint16]$Vk, $true, $EditHwnd)
}

function Send-WeComSelfTitleCopy([int64]$MainHwnd) {
    # Protect double-clicked titles using the original main-window focus and an ordered Ctrl+C.
    if ($MainHwnd -eq 0) { return $false }
    Initialize-WeComForegroundInput
    return [WeComForegroundInput]::KeyPress([IntPtr]$MainHwnd, 0x43, $true, [IntPtr]$MainHwnd)
}

function Set-WeComTextSendForeground([int64]$Hwnd) {
    if (-not (Set-WeComWindowForeground $Hwnd)) {
        Throw-DriverError 'UI_CHANGED' '未能将企业微信窗口置前，未输入或发送消息'
    }
}

function Enter-WeComTextComposer($Main, $Point) {
    $hwnd = [IntPtr]$Main.Hwnd
    if (-not (Test-WeComSearchWindowUnchanged $Main (Get-WeComWindowInfo $hwnd)) -or
            [WeComSearchFocusWin32]::GetForegroundWindow() -ne $hwnd) { return $false }
    $screen = New-Object WeComWin32+POINT
    $screen.X = $Main.X + $Point.input_x
    $screen.Y = $Main.Y + $Point.input_y
    $hit = [WeComWin32]::WindowFromPoint($screen)
    if ([WeComSearchFocusWin32]::GetAncestor($hit, 2) -ne $hwnd -or
            -not [WeComForegroundInput]::SetCursorPos($screen.X, $screen.Y)) { return $false }
    return [WeComForegroundInput]::LeftClick($hwnd, $screen.X, $screen.Y)
}

function Clear-WeComComposerDraft($Main, $Point, $Editor) {
    # 仅首次输入前允许清稿。发送中的重试仍只检查是否为空。
    if (Test-WeComComposerEmpty $Main $Point $Editor) { return $true }
    if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x41 -Control)) { return $false }
    Start-Sleep -Milliseconds 150
    if (-not (Send-WeComTextComposerKey $Main $Point $Editor 0x2E -AllowSelection)) { return $false }
    Start-Sleep -Milliseconds 150
    return (Test-WeComComposerEmpty $Main $Point $Editor)
}

function Test-WeComComposerEmpty($Main, $Point, $Editor) {
    # 用原来全选、删除的时间核对文首、文末与全选后的光标。无复制结果不能证明没有草稿。
    $start = $null
    foreach ($key in @(0x24, 0x23, 0x41)) {
        if (-not (Send-WeComTextComposerKey $Main $Point $Editor $key -Control)) {
            Throw-DriverError 'UI_CHANGED' '无法核对原输入区的草稿，未输入或发送消息'
        }
        Start-Sleep -Milliseconds 150
        if (-not (Test-WeComTextComposerFocus $Main $Point $Editor)) { return $false }
        if ($null -eq $start) { $start = $Editor.position }
        elseif ($start.X -ne $Editor.position.X -or $start.Y -ne $Editor.position.Y) { return $false }
    }
    return $true
}

function Test-WeComTextComposerFocus($Main, $Point, $Editor, [switch]$AllowSelection) {
    $hwnd = [IntPtr]$Main.Hwnd
    if ([WeComSearchFocusWin32]::GetForegroundWindow() -ne $hwnd -or
            -not (Test-WeComSearchWindowUnchanged $Main (Get-WeComWindowInfo $hwnd))) { return $false }
    $info = New-Object WeComSearchFocusWin32+GUITHREADINFO
    $info.cbSize = [Runtime.InteropServices.Marshal]::SizeOf([type][WeComSearchFocusWin32+GUITHREADINFO])
    if (-not [WeComSearchFocusWin32]::GetGUIThreadInfo(0, [ref]$info) -or $info.hwndActive -ne $hwnd -or
            $info.hwndFocus -eq [IntPtr]::Zero -or $info.hwndCaret -eq [IntPtr]::Zero -or
            [WeComSearchFocusWin32]::GetAncestor($info.hwndFocus, 2) -ne $hwnd -or
            [WeComSearchFocusWin32]::GetAncestor($info.hwndCaret, 2) -ne $hwnd -or
            $info.rcCaret.Bottom -le $info.rcCaret.Top) { return $false }
    if ($Editor.focus -and ($info.hwndFocus -ne $Editor.focus -or $info.hwndCaret -ne $Editor.caret)) {
        return $false
    }
    # Qt 全选可把同一个编辑光标移到屏幕外。仅本次已确认窗口和焦点的选区可以继续操作。
    if ($AllowSelection -and $Editor.focus -and $info.rcCaret.Top -eq -32000) {
        return ([WeComSearchFocusWin32]::GetForegroundWindow() -eq $hwnd)
    }
    $caret = New-Object WeComForegroundInput+POINT
    $caret.X = $info.rcCaret.Left; $caret.Y = $info.rcCaret.Top
    if (-not [WeComForegroundInput]::ClientToScreen($info.hwndCaret, [ref]$caret)) { return $false }
    # 会话分隔线是输入区左侧边界，标题的点击点并不能限制 Qt 编辑光标的位置。
    $left = $Main.X + $Point.divider_x
    if ($caret.X -le $left -or $caret.X -ge ($Main.X + $Main.W) -or
            $caret.Y -lt ($Main.Y + $Main.H / 2) -or $caret.Y -ge ($Main.Y + $Main.H) -or
            [WeComSearchFocusWin32]::GetForegroundWindow() -ne $hwnd) { return $false }
    $Editor.focus = $info.hwndFocus
    $Editor.caret = $info.hwndCaret
    $Editor.position = $caret
    return $true
}

function Send-WeComTextComposerKey($Main, $Point, $Editor, [int]$Vk, [switch]$Control, [switch]$AllowSelection) {
    if (-not (Test-WeComTextComposerFocus $Main $Point $Editor -AllowSelection:$AllowSelection)) {
        Throw-DriverError 'UI_CHANGED' '无法确认企业微信前台输入区仍有焦点，未按 Enter'
    }
    return [WeComForegroundInput]::KeyPress([IntPtr]$Main.Hwnd, [uint16]$Vk, $Control.IsPresent)
}

function Get-WeComSearchCaret($Main, [ref]$Diagnostics) {
    Initialize-WeComSearchFocusWin32
    $hwnd = [IntPtr]$Main.Hwnd
    $ownerPid = [uint32]0
    $thread = [WeComWin32]::GetWindowThreadProcessId($hwnd, [ref]$ownerPid)
    $info = New-Object WeComSearchFocusWin32+GUITHREADINFO
    $info.cbSize = [Runtime.InteropServices.Marshal]::SizeOf([type][WeComSearchFocusWin32+GUITHREADINFO])
    $available = $thread -ne 0 -and $ownerPid -eq $Main.Pid -and
        [WeComSearchFocusWin32]::GetGUIThreadInfo($thread, [ref]$info)
    $Diagnostics.Value = "main_hwnd=$hwnd thread=$thread active_hwnd=$($info.hwndActive) focus_hwnd=$($info.hwndFocus) caret_hwnd=$($info.hwndCaret)" +
        " caret_client=$($info.rcCaret.Left),$($info.rcCaret.Top),$($info.rcCaret.Right),$($info.rcCaret.Bottom)"
    # 后续按键直接投递主 HWND，只接受真实焦点和 caret 都位于这一个 HWND 的情况。
    if (-not $available -or $info.hwndActive -ne $hwnd -or
            $info.hwndFocus -ne $hwnd -or $info.hwndCaret -ne $hwnd -or
            $info.rcCaret.Bottom -le $info.rcCaret.Top -or
            -not (Test-WeComSearchWindowUnchanged $Main (Get-WeComWindowInfo $hwnd))) { return $null }
    $start = New-Object WeComSearchFocusWin32+POINT
    $end = New-Object WeComSearchFocusWin32+POINT
    $start.X = $info.rcCaret.Left; $start.Y = $info.rcCaret.Top
    $end.X = $info.rcCaret.Right; $end.Y = $info.rcCaret.Bottom
    if (-not [WeComSearchFocusWin32]::ClientToScreen($info.hwndCaret, [ref]$start) -or
            -not [WeComSearchFocusWin32]::ClientToScreen($info.hwndCaret, [ref]$end) -or
            $end.Y -le $start.Y -or $end.X -lt $start.X -or
            $start.X -lt $Main.X -or $end.X -ge ($Main.X + $Main.W) -or
            $start.Y -lt $Main.Y -or $end.Y -ge ($Main.Y + $Main.H)) { return $null }
    return @{ Left = $start.X; Top = $start.Y; Right = $end.X; Bottom = $end.Y }
}

function Get-WeComSearchPanels($Main) {
    Initialize-WeComSearchFocusWin32
    Get-WeComTopLevelWindows | Where-Object {
        $_.Visible -and $_.Pid -eq $Main.Pid -and $_.W -gt 0 -and $_.H -gt 0 -and
        $_.Class -in @('DuiMenuWnd', 'SearchResultWindow2') -and
        [WeComSearchFocusWin32]::GetAncestor([IntPtr]$_.Hwnd, 3) -eq [IntPtr]$Main.Hwnd
    }
}

function Wait-WeComSearchPanel($Main, [string]$Phase, [switch]$Empty, [ref]$FreshHint) {
    # Qt 的 UIA 不暴露搜索编辑器。搜索弹层实时锚在输入框下方，
    # 用同主窗的面板边界和当前 caret 高度判断相邻，不使用主窗固定坐标。
    for ($sample = 0; $sample -lt 5; $sample++) {
        if ($sample -gt 0) { Start-Sleep -Milliseconds 100 }
        $panels = @(Get-WeComSearchPanels $Main)
        $diagnostics = ''
        $caret = Get-WeComSearchCaret $Main ([ref]$diagnostics)
        $matches = @()
        if ($caret) {
            $matches = @($panels | Where-Object {
                (-not $Empty -or $_.Class -eq 'DuiMenuWnd') -and
                $_.X -le $caret.Left -and ($_.X + $_.W) -ge $caret.Right -and
                $_.Y -ge $caret.Bottom -and ($_.Y - $caret.Bottom) -le ($caret.Bottom - $caret.Top)
            })
            if ($matches.Count -eq 1) { break }
        }
    }
    try {
        $bounds = if ($caret) { "$($caret.Left),$($caret.Top),$($caret.Right),$($caret.Bottom)" } else { 'unavailable' }
        $panelsTrace = ($panels | ForEach-Object { "$($_.Class)@$($_.Hwnd):$($_.X),$($_.Y),$($_.W),$($_.H)" }) -join ';'
        Write-DriverLog "search_focus phase=$Phase $diagnostics caret_screen=$bounds matches=$($matches.Count) panels=[$panelsTrace]"
    } catch {}
    if ($matches.Count -eq 1) {
        # 仅首个样本中独立、相邻的搜索提示可用于两次复核。等待中变化的面板仍走原清理路径。
        if ($FreshHint -and $sample -eq 0 -and $panels.Count -eq 1 -and $matches[0].Class -eq 'DuiMenuWnd') {
            $FreshHint.Value = "$($matches[0].Hwnd):$($caret.Left),$($caret.Top)"
        }
        return $matches[0]
    }
    return $null
}

function Open-WeComNamedChat([int64]$Hwnd, [string]$Name, [switch]$AfterColdCalibration, [switch]$CachedTextSend) {
    if ($CachedTextSend) { $navigation = [Diagnostics.Stopwatch]::StartNew() }
    if (-not (Set-WeComWindowForeground $Hwnd)) {
        Throw-DriverError 'UI_CHANGED' '无法将企业微信窗口置前，未输入搜索词'
    }
    $before = Get-WeComWindowInfo ([IntPtr]$Hwnd)
    $beforePanels = @(Get-WeComSearchPanels $before)
    $oldMenus = @($beforePanels | Where-Object Class -eq 'DuiMenuWnd' | ForEach-Object Hwnd)
    [void](Focus-WeComSearchBox -MainHwnd $Hwnd)
    $hint = $null
    $panel = Wait-WeComSearchPanel $before 'before_clear' -FreshHint ([ref]$hint)
    if (-not $panel -and
            (Test-WeComSearchWindowUnchanged $before (Get-WeComWindowInfo ([IntPtr]$Hwnd)))) {
        # 只重发一次，仍须用新出现的相邻面板证明搜索焦点。
        $priorPanels = @($beforePanels | ForEach-Object Hwnd) + @(Get-WeComSearchPanels $before | ForEach-Object Hwnd)
        Initialize-WeComForegroundInput
        $posted = [WeComForegroundInput]::KeyPress([IntPtr]$Hwnd, 0x46, $true, [IntPtr]$Hwnd)
        try { Write-DriverLog "search_focus phase=before_clear_foreground_shortcut posted=$posted" } catch {}
        if ($posted) {
            $panel = Wait-WeComSearchPanel $before 'before_clear_foreground'
            if ($panel -and ($priorPanels -contains $panel.Hwnd -or
                    [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd)) { $panel = $null }
        }
    }
    if ($panel -and $panel.Class -eq 'DuiMenuWnd' -and $oldMenus -contains $panel.Hwnd) {
        # DuiMenuWnd 是通用菜单类。已经打开的候选不能当作 Ctrl+F 的结果。
        # 只向本窗口与 caret 相邻的候选弹层投递 Esc，再重新观察 Ctrl+F 打开的面板。
        $key = Send-WeComPostedKey -Hwnd $panel.Hwnd -Vk 0x1B -SkipUpIfDownRejected
        if ($key.down) {
            for ($sample = 0; $sample -lt 5 -and [WeComWin32]::IsWindowVisible([IntPtr]$panel.Hwnd); $sample++) {
                Start-Sleep -Milliseconds 100
            }
        }
        if (-not $key.down -or [WeComWin32]::IsWindowVisible([IntPtr]$panel.Hwnd)) {
            try { Write-DriverLog "search_focus phase=menu_not_dismissed menu_hwnd=$($panel.Hwnd)" } catch {}
            Throw-DriverError 'UI_CHANGED' '无法证明搜索框获得焦点，未清理草稿或输入搜索词'
        }
        $oldMenus = @(Get-WeComSearchPanels $before | Where-Object Class -eq 'DuiMenuWnd' | ForEach-Object Hwnd)
        [void](Focus-WeComSearchBox -MainHwnd $Hwnd)
        $panel = Wait-WeComSearchPanel $before 'before_clear_reopen'
    }
    if (-not $panel -or ($panel.Class -eq 'DuiMenuWnd' -and $oldMenus -contains $panel.Hwnd)) {
        Throw-DriverError 'UI_CHANGED' '无法证明搜索框获得焦点，未清理草稿或输入搜索词'
    }
    $skipClear = $CachedTextSend -and -not $AfterColdCalibration -and $beforePanels.Count -eq 0 -and $hint
    $cleared = if ($skipClear) { $true } else {
        # 原生 Ctrl+F 已建立前台搜索；清理也须投递成套按键，避免旧异步 Ctrl+A 只留下裸 A。
        $clearedWithForeground = [WeComForegroundInput]::KeyPress([IntPtr]$Hwnd, 0x41, $true, [IntPtr]$Hwnd) -and
            [WeComForegroundInput]::KeyPress([IntPtr]$Hwnd, 0x2E, $false, [IntPtr]$Hwnd)
        try { Write-DriverLog "search_focus phase=before_query_foreground_clear posted=$clearedWithForeground" } catch {}
        $clearedWithForeground
    }
    if (-not $cleared) {
        Throw-DriverError 'UI_CHANGED' '搜索框清理键未成功投递，未输入搜索词'
    }
    $confirmedHint = $null
    $emptyPanel = Wait-WeComSearchPanel $before 'before_query' -Empty -FreshHint ([ref]$confirmedHint)
    if ($skipClear -and ($confirmedHint -ne $hint -or [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd)) {
        Throw-DriverError 'UI_CHANGED' '搜索提示或焦点已变化，未输入搜索词'
    }
    if (-not $emptyPanel) {
        # 有的窗口清空查询后会合上结果面板但不自动打开搜索提示。
        [void](Focus-WeComSearchBox -MainHwnd $Hwnd)
        $emptyPanel = Wait-WeComSearchPanel $before 'before_query_reopen' -Empty
    }
    if (-not $emptyPanel -or $oldMenus -contains $emptyPanel.Hwnd -or
            [WeComWin32]::GetForegroundWindow() -ne [IntPtr]$Hwnd) {
        Throw-DriverError 'UI_CHANGED' '无法证明搜索框获得焦点，未清理草稿或输入搜索词'
    }
    $prior = @(Get-WeComTopLevelWindows | Where-Object {
        $_.Class -eq 'SearchResultWindow2' -and $_.Visible -and $_.Pid -eq $before.Pid
    })
    if ($prior.Count -ne 0) { Throw-DriverError 'UI_CHANGED' '清空搜索框后仍有结果面板，未输入搜索词' }
    Send-WeComText -Hwnd $Hwnd -Text $Name
    if ($CachedTextSend) {
        # 在等待搜索结果时预加载输入类型。后续实际使用前仍按原路径初始化。
        $queryStart = $navigation.ElapsedMilliseconds
        try { Initialize-WeComForegroundInput } catch {}
        $initMs = $navigation.ElapsedMilliseconds - $queryStart
        if ($initMs -lt 400) { Start-Sleep -Milliseconds (400 - $initMs) }
        $queryWaitMs = $navigation.ElapsedMilliseconds - $queryStart
    } else { Start-Sleep -Milliseconds 400 }
    $overlayHwnd = Wait-WeComWindow -ClassName 'SearchResultWindow2' -TimeoutMs 8000
    if ($overlayHwnd -eq 0) { Throw-DriverError 'UI_CHANGED' '本次搜索结果面板未出现，未按 Enter' }
    $overlay = Get-WeComWindowInfo ([IntPtr]$overlayHwnd)
    if ($overlay.Pid -ne $before.Pid -or -not $overlay.Visible -or
            [WeComSearchFocusWin32]::GetAncestor([IntPtr]$overlayHwnd, 3) -ne [IntPtr]$Hwnd -or
            -not (Test-WeComSearchWindowUnchanged $before (Get-WeComWindowInfo ([IntPtr]$Hwnd)))) {
        Throw-DriverError 'UI_CHANGED' '搜索结果面板或主窗口身份变化，未按 Enter'
    }
    Send-WeComEnter -Hwnd $Hwnd
    if (-not $CachedTextSend) { Start-Sleep -Milliseconds 700; return }

    # 搜索面板消失仅允许提前开始核对标题，不代表目标已匹配。
    $enterStart = $navigation.ElapsedMilliseconds
    Start-Sleep -Milliseconds 350
    $path = 'fallback'
    try {
        if (-not [WeComWin32]::IsWindowVisible([IntPtr]$overlayHwnd) -and
                @(Get-WeComSearchPanels $before).Count -eq 0 -and
                (Test-WeComSearchWindowUnchanged $before (Get-WeComWindowInfo ([IntPtr]$Hwnd))) -and
                [WeComWin32]::GetForegroundWindow() -eq [IntPtr]$Hwnd) { $path = 'closed' }
    } catch {}
    if ($path -eq 'fallback') {
        $remaining = 700 - ($navigation.ElapsedMilliseconds - $enterStart)
        if ($remaining -gt 0) { Start-Sleep -Milliseconds $remaining }
    }
    $elapsed = $navigation.ElapsedMilliseconds
    try {
        Write-DriverLog "search_navigation path=$path init_ms=$initMs query_wait_ms=$queryWaitMs enter_wait_ms=$($elapsed - $enterStart) elapsed_ms=$elapsed skip_clear=$skipClear"
    } catch {}
}

function Invoke-WeComCalibration([string]$SelfName, [string]$ArtifactDir, [switch]$ReuseCache,
        [string]$SessionPython, [int]$SessionPid, [string]$SessionScope, [string]$SessionDigest) {
    if ($ReuseCache) {
        $mainHwnd = Resolve-WeComMainWindow -NoRestore
        if ((Get-WeComWindowInfo ([IntPtr]$mainHwnd)).Pid -ne $SessionPid) {
            Throw-DriverError 'UI_CHANGED' '标定前企业微信主进程已变化'
        }
        $cached = Get-WeComCachedPoints -Hwnd $mainHwnd
        if ($cached) {
            Write-WeComCalibrationTrace 'cache_hit' @{
                title_x = $cached.x; title_y = $cached.y; input_x = $cached.input_x; input_y = $cached.input_y;
                divider_x = $cached.divider_x; w = $cached.w; h = $cached.h; dpi = $cached.dpi
            }
            return $cached
        }
    }
    try {
        $cachePath = Get-WeComPointCachePath
        if (Test-Path -LiteralPath $cachePath) {
            $previous = Get-Content -LiteralPath $cachePath -Raw -Encoding UTF8 | ConvertFrom-Json
            Write-WeComCalibrationTrace 'cache_before' $previous
        } else { Write-WeComCalibrationTrace 'cache_missing' }
    } catch { Write-WeComCalibrationTrace 'cache_unreadable' }
    $mainHwnd = Resolve-WeComMainWindow
    Open-WeComNamedChat -Hwnd $mainHwnd -Name $SelfName
    $mainHwnd = Resolve-WeComMainWindow
    $matched = $false
    if ($ReuseCache) {
        $main = Get-WeComWindowInfo ([IntPtr]$mainHwnd)
        if ($main.Pid -ne $SessionPid) { Throw-DriverError 'UI_CHANGED' '标定时企业微信主进程已变化' }
        $matched = Test-WeComLiveSession $main $SessionPython $SessionPid $SessionScope $SessionDigest
    }
    $path = Join-Path $ArtifactDir 'calibration.png'
    [void](Get-WeComWindowSnapshot -Hwnd $mainHwnd -Path $path)
    $point = Get-WeComTitlePoint -Hwnd $mainHwnd -ImagePath $path
    if ($matched) {
        # ID 只核实本人会话。新输入点须实际取得编辑光标，不能清稿或试输。
        Initialize-WeComSearchFocusWin32
        Initialize-WeComForegroundInput
        if (-not (Test-WeComTitleWindowUnchanged ([IntPtr]$mainHwnd) $main $point.dpi) -or
                -not (Enter-WeComTextComposer $main $point)) {
            Throw-DriverError 'UI_CHANGED' '标定窗口已变化或无法点击输入区，未缓存坐标'
        }
        $wait = [Diagnostics.Stopwatch]::StartNew()
        while (-not (Test-WeComTextComposerFocus $main $point @{})) {
            if ($wait.ElapsedMilliseconds -ge 500) { Throw-DriverError 'UI_CHANGED' '未确认标定输入区焦点，未缓存坐标' }
            Start-Sleep -Milliseconds 25
        }
        $matched = Test-WeComLiveSession $main $SessionPython $SessionPid $SessionScope $SessionDigest
    }
    if (-not $matched) {
        $title = Get-WeComCopiedTitle -Hwnd $mainHwnd -Section 'contact' -Point $point -Calibration -CalibrationName $SelfName
        if (-not [string]::Equals($title, $SelfName, [StringComparison]::Ordinal)) {
            Write-WeComCalibrationTrace 'self_title_mismatch'
            Throw-DriverError 'UI_CHANGED' '自会话标题与本人显示名不一致，未缓存坐标或发送消息'
        }
    }
    Save-WeComTitlePoint $point
    Write-WeComCalibrationTrace 'saved' @{
        title_x = $point.x; title_y = $point.y; input_x = $point.input_x; input_y = $point.input_y;
        divider_x = $point.divider_x; w = $point.w; h = $point.h; dpi = $point.dpi
    }
    return $point
}
