[CmdletBinding()]
param(
    [ValidateSet('probe','open','search','collect')][string]$Command = 'probe',
    [string]$AssociationName,
    [string]$PersonName,
    [string]$InputJson,
    [switch]$ReadStdin,
    [switch]$Execute,
    [ValidateRange(1,10)][int]$Limit = 3,
    [string]$JudgeCommand,
    [switch]$UseProjectLlm,
    [string]$CliExe,
    [string]$OcrCommand,
    [switch]$DisableOcr,
    # 打开搜一搜的触发路径：auto=keys；invoke/keys/legacy 强制指定（invoke 仅作显式实验选项，真机 4.2.1.10 实测只收起面板、不开页面）。
    [ValidateSet('auto','invoke','keys','legacy')][string]$OpenTrigger='auto',
    [switch]$VerifyInputOnly,
    [string]$ArtifactDirectory = (Join-Path $env:LOCALAPPDATA 'AidWorkAgent\wechat-souyisou-rpa\artifacts'),
    [ValidateRange(500,30000)][int]$WaitMilliseconds = 2500,
    [ValidateRange(10000,60000)][int]$SearchReadyTimeoutMilliseconds = 15000
)

$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object Text.UTF8Encoding($false)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot 'wechat-souyisou-lib.ps1')

function Write-Result([hashtable]$Value) {
    Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] Write-Result: ok=$($Value.ok) status=$($Value.status) error_code=$($Value.error_code) stage=$($Value.stage) checked=$($Value.checked) person=$PersonName assoc=$AssociationName"
    [Console]::Out.WriteLine(($Value | ConvertTo-Json -Depth 12 -Compress))
}
function Fail(
    [string]$Code,
    [string]$Message,
    [AllowNull()][string]$ArtifactRef,
    [AllowNull()][string]$Stage,
    [AllowNull()][string]$ResultStatus
) {
    $result = @{
        ok=$false; executed=[bool]$Execute; error_code=$Code
        message=(Get-RedactedSummary $Message)
        session_closed=[bool]$script:sessionCleanupCompleted
    }
    if ($ArtifactRef) { $result.artifact_ref = $ArtifactRef }
    if ($Stage) { $result.stage = $Stage }
    if ($ResultStatus) { $result.result_status = $ResultStatus }
    Write-Result $result
    exit 1
}

try {
    $stage = 'enum'
    $llmUsages = @()
    $raw = $InputJson
    if ($ReadStdin) { $raw = [Console]::In.ReadToEnd() }
    if ($raw) {
        $inputObject = $raw | ConvertFrom-Json
        if ($inputObject.command) { $Command = [string]$inputObject.command }
        if ($inputObject.association_name) { $AssociationName = [string]$inputObject.association_name }
        if ($inputObject.person_name) { $PersonName = [string]$inputObject.person_name }
        if ($inputObject.verify_input_only -eq $true) { $VerifyInputOnly = $true }
        if ($inputObject.limit) { $Limit = [math]::Min(10, [int]$inputObject.limit) }
        if ($null -ne $inputObject.search_ready_timeout_milliseconds) {
            try {
                $stdinSearchReadyTimeout = [int]$inputObject.search_ready_timeout_milliseconds
            } catch {
                throw 'INVALID_SEARCH_READY_TIMEOUT'
            }
            if (
                $stdinSearchReadyTimeout -lt 10000 -or
                $stdinSearchReadyTimeout -gt 60000
            ) { throw 'INVALID_SEARCH_READY_TIMEOUT' }
            $SearchReadyTimeoutMilliseconds = $stdinSearchReadyTimeout
        }
    }
    if ($Command -notin @('probe','open','search','collect')) { throw 'INVALID_COMMAND' }
    if ($VerifyInputOnly -and (
        -not $Execute -or $Command -notin @('search','collect')
    )) { throw 'INVALID_INPUT_PROBE_MODE' }
    if ($Limit -lt 1 -or $Limit -gt 10) { throw 'INVALID_LIMIT' }
    if (
        $SearchReadyTimeoutMilliseconds -lt 10000 -or
        $SearchReadyTimeoutMilliseconds -gt 60000
    ) { throw 'INVALID_SEARCH_READY_TIMEOUT' }
    if ($Command -eq 'collect') {
        $query = New-SearchQuery $AssociationName $PersonName -ContactSuffix
    } elseif ($Command -eq 'search') {
        $query = New-SearchQuery $AssociationName $PersonName
    }
    if (-not $Execute) {
        Write-Result @{
            ok=$true; executed=$false; mode='dry_run'; command=$Command
            query_present=[bool]$query; limit=$Limit
        }
        exit 0
    }

    # Provider 的正式外层预算为 10 分钟。本进程最多使用 9 分钟执行业务，
    # 余下 1 分钟留给 finally 中既有的完整窗口清理和结果回传。
    $workDeadline = if ($Command -in @('search','collect')) {
        [DateTimeOffset]::UtcNow.AddMinutes(9)
    } else { $null }
    $assertWorkBudget = {
        param([int]$minimumRemainingMilliseconds = 0)
        if ($null -ne $workDeadline) {
            [void](Assert-WeixinWorkBudget `
                $workDeadline $minimumRemainingMilliseconds)
        }
    }

    $createdNew = $false
    $mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WechatSouyisouRpa', [ref]$createdNew)
    if (-not $mutex.WaitOne(0)) { throw 'RPA_BUSY' }
    try {
        [void](Add-Type -AssemblyName System.Windows.Forms)
        [void](Add-Type -AssemblyName System.Drawing)
        [void](Add-Type -AssemblyName UIAutomationClient)
        [void](Add-Type -AssemblyName UIAutomationTypes)
        [void](Add-Type -AssemblyName WindowsBase)
        [void](Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class WechatSouyisouWin32 {
 public delegate bool EnumWindowsProc(IntPtr h, IntPtr p);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr p);
 [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr h,System.Text.StringBuilder b,int n);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h,System.Text.StringBuilder b,int n);
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int c);
 [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
 [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
 [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
 [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a,uint b,bool v);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h,out RECT r);
 [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr c);
 [DllImport("user32.dll")] public static extern IntPtr GetThreadDpiAwarenessContext();
 [DllImport("user32.dll")] public static extern bool AreDpiAwarenessContextsEqual(IntPtr a,IntPtr b);
 [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
 [DllImport("user32.dll",SetLastError=true)] public static extern IntPtr SendMessageTimeout(IntPtr h,uint m,UIntPtr w,IntPtr l,uint f,uint t,out UIntPtr r);
 [DllImport("user32.dll",SetLastError=true)] public static extern uint SendInput(uint n,INPUT[] p,int cb);
 [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
 [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
 [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h,uint f);
 [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
 [DllImport("user32.dll")] public static extern IntPtr GetClipboardOwner();
 public struct RECT { public int Left,Top,Right,Bottom; }
 public struct POINT { public int X,Y; }
 [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTUNION u; }
 [StructLayout(LayoutKind.Explicit)] public struct INPUTUNION { [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public MOUSEINPUT mi; }
 [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk,wScan; public uint dwFlags,time; public IntPtr dwExtraInfo; }
 [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx,dy; public uint mouseData,dwFlags,time; public IntPtr dwExtraInfo; }
 // 有序组合键事件计划：扁平数组 [vk,标志,vk,标志…]（标志 0=按下 2=抬起），
 // 前半段按 keys 顺序按下，后半段逆序抬起。纯计算。
 public static int[] BuildChordPlan(ushort[] keys) {
     int n = keys.Length;
     int[] plan = new int[n * 4];
     for (int i = 0; i < n; i++) { plan[i * 2] = keys[i]; plan[i * 2 + 1] = 0; }
     for (int i = 0; i < n; i++) { plan[(n + i) * 2] = keys[n - 1 - i]; plan[(n + i) * 2 + 1] = 2; }
     return plan;
 }
 // SendInput 只接收了 sent 个事件时，还需补发的抬起事件。
 // 只释放「已按下且尚未抬起」的键，不重投快捷键。
 public static int[] BuildReleasePlan(int[] plan, int sent) {
     int n = plan.Length / 4;
     if (sent < 0) sent = 0;
     if (sent > n * 2) sent = n * 2;
     int deliveredDowns = sent < n ? sent : n;
     int upper = deliveredDowns < (2 * n - sent) ? deliveredDowns : (2 * n - sent);
     int[] release = new int[upper * 2];
     for (int i = 0; i < upper; i++) { release[i * 2] = plan[(upper - 1 - i) * 2]; release[i * 2 + 1] = 2; }
     return release;
 }
 private static INPUT Key(ushort vk, uint flags) {
     return new INPUT { type = 1, u = new INPUTUNION { ki = new KEYBDINPUT { wVk = vk, dwFlags = flags } } };
 }
 private static INPUT Mouse(uint flags, uint data) {
     return new INPUT { type = 0, u = new INPUTUNION { mi = new MOUSEINPUT { dwFlags = flags, mouseData = data } } };
 }
 private static uint SendPlan(int[] plan) {
     int count = plan.Length / 2;
     if (count == 0) return 0;
     INPUT[] inputs = new INPUT[count];
     for (int i = 0; i < count; i++) inputs[i] = Key((ushort)plan[i * 2], (uint)plan[i * 2 + 1]);
     return SendInput((uint)count, inputs, Marshal.SizeOf(typeof(INPUT)));
 }
 // 整组有序投递组合键，返回未投递的事件数（0=完整）；部分投递时先补发释放再返回剩余数。
 public static int SendKeyChord(ushort[] keys) {
     if (keys == null || keys.Length == 0) return 0;
     int[] plan = BuildChordPlan(keys);
     int total = plan.Length / 2;
     uint sent = SendPlan(plan);
     if (sent == total) return 0;
     int[] release = BuildReleasePlan(plan, (int)sent);
     if (release.Length > 0) SendPlan(release);
     return total - (int)sent;
 }
 // 左键按下+抬起成对投递。返回 "complete"（一次成对入队）/ "released"（只入队按下，已补发抬起）/ "incomplete"（未产生完整点击）。
 public static string SendLeftClick() {
     int size = Marshal.SizeOf(typeof(INPUT));
     INPUT[] inputs = new INPUT[] { Mouse(0x0002, 0), Mouse(0x0004, 0) };
     uint sent = SendInput(2, inputs, size);
     if (sent == 2) return "complete";
     if (sent == 1) return SendInput(1, new INPUT[] { inputs[1] }, size) == 1 ? "released" : "incomplete";
     return "incomplete";
 }
 // 垂直滚轮一格事件；mouseData 为 wheel delta 的 uint 位模式。返回是否入队。
 public static bool SendWheel(uint mouseData) {
     return SendInput(1, new INPUT[] { Mouse(0x0800, mouseData) }, Marshal.SizeOf(typeof(INPUT))) == 1;
 }
 // 主窗口线程键盘焦点读取与子窗口判定；停靠形态识别需枚举主窗口子窗口。
 [DllImport("user32.dll")] public static extern bool IsChild(IntPtr parent, IntPtr child);
 [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumWindowsProc cb, IntPtr p);
 [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint idThread, ref GUITHREADINFO info);
 [StructLayout(LayoutKind.Sequential)] public struct GUITHREADINFO { public uint cbSize; public uint flags; public IntPtr hwndActive; public IntPtr hwndFocus; public IntPtr hwndCapture; public IntPtr hwndMenuOwner; public IntPtr hwndMoveSize; public IntPtr hwndCaret; public RECT rcCaret; }
}
"@)
        # UIA 的 BoundingRectangle/ClickablePoint 是物理屏幕坐标。在线程进入任何
        # GetWindowRect、截图或鼠标路径前固定 Per-Monitor V2，避免 150% DPI 下
        # Win32 坐标被虚拟化；双屏负坐标也原样传给 SetCursorPos。
        $perMonitorV2 = [IntPtr](-4)
        $previousDpiContext = [WechatSouyisouWin32]::SetThreadDpiAwarenessContext(
            $perMonitorV2)
        if (
            $previousDpiContext -eq [IntPtr]::Zero -or
            -not [WechatSouyisouWin32]::AreDpiAwarenessContextsEqual(
                [WechatSouyisouWin32]::GetThreadDpiAwarenessContext(),
                $perMonitorV2)
        ) { throw 'DPI_AWARENESS_FAILED' }
        $windows = @()
        [WechatSouyisouWin32]::EnumWindows({
            param($h,$unused)
            if ([WechatSouyisouWin32]::IsWindowVisible($h)) {
                $windowProcessId = [uint32]0
                [void][WechatSouyisouWin32]::GetWindowThreadProcessId($h,[ref]$windowProcessId)
                try {
                    $p = Get-Process -Id $windowProcessId -ErrorAction Stop
                    $script:windows += [pscustomobject]@{ Hwnd=$h.ToInt64(); MainWindowHwnd=$p.MainWindowHandle.ToInt64(); Visible=$true; ProcessPath=$p.Path }
                } catch {}
            }; return $true
        },[IntPtr]::Zero) | Out-Null
        $stage = 'enum'
        try {
            $main = Select-WeixinMainWindow $windows
        } catch {
            # 诊断：枚举到却没匹配上，把疑似微信的进程路径记进 diag，便于排查版本/路径/UAC
            $suspects = @($windows | Where-Object { [string]$_.ProcessPath -match '(?i)weixin|wechat|tencent' } | ForEach-Object { [string]$_.ProcessPath } | Sort-Object -Unique)
            Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] WX_WINDOW_NOT_FOUND diag: visible_windows=$($windows.Count) wechat_like_suspects=$($suspects -join '|')"
            throw $_
        }
        if ($Command -eq 'probe') {
            Write-Result @{ ok=$true; executed=$true; command='probe'; window_found=$true; hwnd=[int64]$main.Hwnd }
            exit 0
        }
        $getThread = {
            param($h)
            $windowProcessId = [uint32]0
            [WechatSouyisouWin32]::GetWindowThreadProcessId(
                [IntPtr]$h, [ref]$windowProcessId
            )
        }
        $activateWindow = {
            param($targetHwnd)
            Invoke-WeixinActivation ([int64]$targetHwnd) `
                { [WechatSouyisouWin32]::GetCurrentThreadId() } $getThread `
                { [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() } `
                { param($a,$b,$v) [WechatSouyisouWin32]::AttachThreadInput($a,$b,$v) } `
                { param($h) [WechatSouyisouWin32]::ShowWindow([IntPtr]$h,9) } `
                { param($h) [WechatSouyisouWin32]::BringWindowToTop([IntPtr]$h) } `
                { param($h) [WechatSouyisouWin32]::SetActiveWindow([IntPtr]$h) } `
                { param($h) [WechatSouyisouWin32]::SetForegroundWindow([IntPtr]$h) } `
                { param($ms) Start-Sleep -Milliseconds $ms }
        }
        $stage = 'activate'
        $activated = & $activateWindow ([int64]$main.Hwnd)
        if (-not $activated) { throw 'WX_ACTIVATION_FAILED' }
        # 进程信息按 pid 缓存：真机 58 个可见窗口逐个 Get-Process -Id 约 640ms（约
        # 11ms/窗口），[Diagnostics.Process]::GetProcessById + 缓存后热态整轮「枚举+识别」
        # ≤100ms。取不到的 pid（已退出/无权限）缓存为不可用，避免每轮重复探测。
        $script:weixinProcessInfoCache = @{}
        function Get-WeixinCachedProcessInfo([uint32]$ProcessId) {
            if ($script:weixinProcessInfoCache.ContainsKey($ProcessId)) {
                return $script:weixinProcessInfoCache[$ProcessId]
            }
            $cachedInfo = $null
            try {
                $cachedProcess = [Diagnostics.Process]::GetProcessById([int]$ProcessId)
                $cachedPath = $null
                try { $cachedPath = $cachedProcess.MainModule.FileName } catch {}
                if ($cachedPath) {
                    $cachedInfo = [pscustomobject]@{
                        Name=[string]$cachedProcess.ProcessName; Path=[string]$cachedPath
                    }
                }
            } catch {}
            if ($null -eq $cachedInfo) {
                $cachedInfo = [pscustomobject]@{ Name=$null; Path=$null }
            }
            $script:weixinProcessInfoCache[$ProcessId] = $cachedInfo
            return $cachedInfo
        }
        function Get-WindowIdentityByHwnd([int64]$Hwnd) {
            if (-not [WechatSouyisouWin32]::IsWindow([IntPtr]$Hwnd)) { return $null }
            $currentPid = [uint32]0
            [void][WechatSouyisouWin32]::GetWindowThreadProcessId([IntPtr]$Hwnd,[ref]$currentPid)
            # ProcessId/ProcessPath 走同一份 pid 缓存；返回结构与语义不变。
            $currentProcessInfo = Get-WeixinCachedProcessInfo $currentPid
            $currentProcessPath = if ($currentProcessInfo) { $currentProcessInfo.Path } else { $null }
            $currentClass = New-Object Text.StringBuilder 256
            $currentTitle = New-Object Text.StringBuilder 256
            [void][WechatSouyisouWin32]::GetClassName([IntPtr]$Hwnd,$currentClass,$currentClass.Capacity)
            [void][WechatSouyisouWin32]::GetWindowText([IntPtr]$Hwnd,$currentTitle,$currentTitle.Capacity)
            [pscustomobject]@{
                Hwnd=$Hwnd; ProcessPath=$currentProcessPath
                ProcessId=[uint32]$currentPid
                ClassName=$currentClass.ToString(); Title=$currentTitle.ToString()
            }
        }
        function Get-TrustedForegroundIdentity([switch]$RequirePlugin) {
            $currentHwnd = [WechatSouyisouWin32]::GetForegroundWindow()
            if ($currentHwnd -eq [IntPtr]::Zero) { return $null }
            $identity = Get-WindowIdentityByHwnd $currentHwnd.ToInt64()
            if (-not $identity) { return $null }
            if (-not (Test-WeixinForegroundIdentity $identity ([int64]$main.Hwnd))) { return $null }
            if ($RequirePlugin -and [int64]$identity.Hwnd -eq [int64]$main.Hwnd) { return $null }
            $identity
        }
        function Get-CurrentForegroundIdentity {
            $currentHwnd = [WechatSouyisouWin32]::GetForegroundWindow()
            if ($currentHwnd -eq [IntPtr]::Zero) { return $null }
            Get-WindowIdentityByHwnd $currentHwnd.ToInt64()
        }
        # 诊断用：安全获取前台窗口身份摘要，不抛异常，只记录关键字段。
        function Get-CurrentForegroundIdentitySafe {
            try {
                $id = Get-CurrentForegroundIdentity
                if ($null -eq $id) { return @{ hwnd=0; note='null_identity' } }
                return @{
                    hwnd=[int64]$id.Hwnd
                    process=[IO.Path]::GetFileName([string]$id.ProcessPath)
                    class_name=[string]$id.ClassName
                    title=[string]$id.Title
                }
            } catch {
                return @{ hwnd=0; note=$_.Exception.Message }
            }
        }
        function Get-WeixinUiaResultDescriptors(
            [int64]$Hwnd,
            [object]$WindowRect,
            [double]$SizeScale = 1.0,
            # 搜索查询词：透传给 Select-WeixinUiaResultTargets 排除用查询词
            # 生成的分区标题/分类入口（见 lib 内注释）。
            [string]$SearchQuery
        ) {
            if (-not (& $pluginGuard)) { throw 'FOREGROUND_LOST' }
            $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Hwnd)
            if ($null -eq $root) { throw 'UIA_ROOT_UNAVAILABLE' }
            $nodes = $root.FindAll(
                [Windows.Automation.TreeScope]::Descendants,
                [Windows.Automation.Condition]::TrueCondition)
            $descriptors = New-Object Collections.Generic.List[object]
            foreach ($node in $nodes) {
                try {
                    $current = $node.Current
                    $controlType = $current.ControlType.ProgrammaticName.Replace(
                        'ControlType.','')
                    if ($controlType -notin @('Button','ListItem')) { continue }
                    $pattern = $null
                    $supportsInvoke = $node.TryGetCurrentPattern(
                        [Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)
                    if (-not $supportsInvoke) { continue }
                    $clickablePoint = New-Object Windows.Point
                    $hasClickablePoint = $node.TryGetClickablePoint([ref]$clickablePoint)
                    if (-not $hasClickablePoint) { continue }
                    $bounds = $current.BoundingRectangle
                    $descriptors.Add([pscustomobject]@{
                        Name=[string]$current.Name;ControlType=$controlType
                        IsOffscreen=[bool]$current.IsOffscreen
                        SupportsInvoke=$true;HasClickablePoint=$true
                        Left=[double]$bounds.Left;Top=[double]$bounds.Top
                        Width=[double]$bounds.Width;Height=[double]$bounds.Height
                        ClickableX=[double]$clickablePoint.X
                        ClickableY=[double]$clickablePoint.Y
                        Element=$node
                    })
                } catch {
                    # Chromium UIA 节点可能在 FindAll 后失效；忽略单节点，不输出 Name。
                    continue
                }
            }
            if (-not (& $pluginGuard)) { throw 'FOREGROUND_LOST' }
            @(Select-WeixinUiaResultTargets $descriptors `
                $AssociationName $PersonName $WindowRect $SizeScale $SearchQuery)
        }
        # 按名字+控件类型重新定位结果卡片的「活」UIA 元素（Chromium 元素会失效，需现取），
        # 供 InvokePattern.Invoke() 触发点击——绕开鼠标投递的前台抢占。
        # name 用去空白精确匹配（Select-WeixinUiaResultTargets 存的已是去空白名）。
        function Find-WeixinCardElement([IntPtr]$Hwnd, [string]$Name, [string]$ControlType) {
            if ([string]::IsNullOrWhiteSpace($Name)) { return $null }
            $root = [Windows.Automation.AutomationElement]::FromHandle($Hwnd)
            if ($null -eq $root) { return $null }
            $nodes = $root.FindAll(
                [Windows.Automation.TreeScope]::Descendants,
                [Windows.Automation.Condition]::TrueCondition)
            $want = [regex]::Replace($Name.Trim(), '\s+', '')
            foreach ($node in $nodes) {
                try {
                    $cur = $node.Current
                    if ([string]$cur.ControlType.ProgrammaticName.Replace('ControlType.','') -ne $ControlType) { continue }
                    $ip = $null
                    if (-not $node.TryGetCurrentPattern(
                        [Windows.Automation.InvokePattern]::Pattern, [ref]$ip)) { continue }
                    if ([regex]::Replace(([string]$cur.Name).Trim(), '\s+', '') -eq $want) { return $node }
                } catch { continue }
            }
            $null
        }
        if ($Command -eq 'open') {
            $stage = 'open'
            $virtualKeyMap = @{CTRL=0x11;F=0x46;DOWN=0x28;ENTER=0x0D;A=0x41;C=0x43;V=0x56;W=0x57}
            $mainGuard = { [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$main.Hwnd }
            $send = { param($ks) Invoke-SafeKeyChord $ks { param($chordKeys) [WechatSouyisouWin32]::SendKeyChord([uint16[]]@($chordKeys | ForEach-Object { $virtualKeyMap[$_] })) } {Start-Sleep -Milliseconds 40} $mainGuard }
            & $send @('CTRL','F'); Start-Sleep -Milliseconds 400
            & $send @('DOWN'); Start-Sleep -Milliseconds 250
            & $send @('ENTER'); Start-Sleep -Milliseconds $WaitMilliseconds
            if (-not (Get-TrustedForegroundIdentity -RequirePlugin)) { throw 'SOUYISOU_WINDOW_UNTRUSTED' }
            Write-Result @{ ok=$true; executed=$true; command='open' }
            exit 0
        }
        # search/collect 从主窗口重新打开搜一搜，避免依赖未知页面状态。
        $virtualKeyMap = @{CTRL=0x11;ALT=0x12;TAB=0x09;ESC=0x1B;F=0x46;DOWN=0x28;LEFT=0x25;ENTER=0x0D;A=0x41;C=0x43;V=0x56;W=0x57}
        $mainGuard = { [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$main.Hwnd }
        $send = { param($ks,$guard) Invoke-SafeKeyChord $ks { param($chordKeys) [WechatSouyisouWin32]::SendKeyChord([uint16[]]@($chordKeys | ForEach-Object { $virtualKeyMap[$_] })) } {Start-Sleep -Milliseconds 40} $guard }
        # 面板阶段守卫：前台属于微信主进程即为真（面板弹出后前台可能切到面板窗口，
        # 真机压测第 1 轮即因前台=面板被「前台==主窗口」守卫误判 FOREGROUND_LOST）。
        # 面板阶段的 Ctrl+F/Down/Enter/Esc 全部用它；主窗口激活判断仍用 $mainGuard。
        $getWindowPid = {
            param($hwnd)
            $guardPid = [uint32]0
            if ([WechatSouyisouWin32]::GetWindowThreadProcessId([IntPtr]$hwnd,[ref]$guardPid)) {
                return $guardPid
            }
            return $null
        }
        $mainProcessId = & $getWindowPid ([int64]$main.Hwnd)
        $mainProcessGuard = {
            Test-WeixinSameProcessForeground `
                ([WechatSouyisouWin32]::GetForegroundWindow().ToInt64()) `
                $mainProcessId $getWindowPid
        }
        $enumVisibleWindows = {
            # 当前微信相关可见顶层窗口快照（EnumWindows 一次遍历；进程信息按 pid 缓存，
            # 只保留 Weixin/WeChatAppEx 的窗口，显著缩短打开状态机的每轮识别耗时）。
            $script:visibleWindowSnapshot = @()
            [WechatSouyisouWin32]::EnumWindows({
                param($h,$unused)
                if ([WechatSouyisouWin32]::IsWindowVisible($h)) {
                    $windowProcessId = [uint32]0
                    [void][WechatSouyisouWin32]::GetWindowThreadProcessId($h,[ref]$windowProcessId)
                    $processInfo = Get-WeixinCachedProcessInfo $windowProcessId
                    if (
                        $null -ne $processInfo -and (
                            [string]$processInfo.Name -eq 'Weixin' -or
                            [string]$processInfo.Name -eq 'WeChatAppEx'
                        )
                    ) {
                        $script:visibleWindowSnapshot += [pscustomobject]@{
                            Hwnd=$h.ToInt64(); ProcessPath=$processInfo.Path
                        }
                    }
                }; return $true
            },[IntPtr]::Zero) | Out-Null
            return $script:visibleWindowSnapshot
        }
        $enumVisibleWindowsAll = {
            # F2：顶层快照 ∪ EnumChildWindows(主窗口) 中可见且属于 WeChatAppEx 的窗口
            # （复用 Get-WeixinCachedProcessInfo 同一份 pid 缓存）。停靠（WS_CHILD）形态
            # 的搜一搜页 EnumWindows 看不到，只能在这里看到；面板识别仍只用顶层快照。
            $script:allWindowSnapshot = @(& $enumVisibleWindows)
            [WechatSouyisouWin32]::EnumChildWindows(
                [IntPtr][int64]$main.Hwnd, {
                    param($h,$unused)
                    if ([WechatSouyisouWin32]::IsWindowVisible($h)) {
                        $childProcessId = [uint32]0
                        [void][WechatSouyisouWin32]::GetWindowThreadProcessId($h,[ref]$childProcessId)
                        $childInfo = Get-WeixinCachedProcessInfo $childProcessId
                        if (
                            $null -ne $childInfo -and
                            [string]$childInfo.Name -eq 'WeChatAppEx'
                        ) {
                            $script:allWindowSnapshot +=
                                [pscustomobject]@{ Hwnd=$h.ToInt64(); ProcessPath=$childInfo.Path }
                        }
                    }; return $true
                },[IntPtr]::Zero) | Out-Null
            return $script:allWindowSnapshot
        }
        $findNewOverlayIdentity = {
            param($knownHwnds)
            $overlayCandidates = @()
            foreach ($visible in (& $enumVisibleWindows)) {
                $overlayIdentity = Get-WindowIdentityByHwnd ([int64]$visible.Hwnd)
                if (
                    $null -ne $overlayIdentity -and
                    -not $knownHwnds.Contains([int64]$overlayIdentity.Hwnd) -and
                    (Test-WeixinMainProcessWindowIdentity $overlayIdentity ([int64]$main.Hwnd))
                ) { $overlayCandidates += $overlayIdentity }
            }
            # 先优先类名以 QWindowToolSaveBits 结尾的面板（真机搜索面板），
            # 没有命中再退回任意主进程新可见顶层窗口。
            Select-WeixinOverlayIdentity $overlayCandidates
        }
        $findNewPluginIdentity = {
            # 新可信插件窗口按窗口枚举识别（不依赖前台；前台竞态由后续显式激活兜住）。
            # F2：改用 All 快照（顶层 ∪ 主窗口子窗口），停靠形态的搜一搜页也能识别。
            foreach ($visible in (& $enumVisibleWindowsAll)) {
                $candidateIdentity = Get-WindowIdentityByHwnd ([int64]$visible.Hwnd)
                if (
                    $null -ne $candidateIdentity -and
                    -not $preexistingPluginHwnds.Contains([int64]$candidateIdentity.Hwnd) -and
                    [int64]$candidateIdentity.Hwnd -ne [int64]$main.Hwnd -and
                    (Test-WeixinForegroundIdentity $candidateIdentity ([int64]$main.Hwnd))
                ) { return $candidateIdentity }
            }
            return $null
        }
        $waitNewPluginWindow = {
            param([ValidateRange(100,10000)][int]$TimeoutMilliseconds)
            $pluginWaitClock = [Diagnostics.Stopwatch]::StartNew()
            while ($pluginWaitClock.ElapsedMilliseconds -lt $TimeoutMilliseconds) {
                $foundPlugin = & $findNewPluginIdentity
                if ($foundPlugin) { return $foundPlugin }
                Start-Sleep -Milliseconds 20
            }
            return $null
        }
        # F2：预存在插件窗口基线改用 All 快照，停靠（主窗口子窗口）形态的搜一搜页
        # 残留也会被记入基线，不会被误当成「新」插件窗口。
        $preexistingPluginHwnds = [Collections.Generic.HashSet[int64]]::new()
        foreach ($visibleWindow in (& $enumVisibleWindowsAll)) {
            $visibleIdentity = Get-WindowIdentityByHwnd ([int64]$visibleWindow.Hwnd)
            if (
                $null -ne $visibleIdentity -and
                [int64]$visibleIdentity.Hwnd -ne [int64]$main.Hwnd -and
                (Test-WeixinForegroundIdentity $visibleIdentity ([int64]$main.Hwnd))
            ) {
                [void]$preexistingPluginHwnds.Add([int64]$visibleIdentity.Hwnd)
            }
        }
        # 打开搜一搜状态机：Ctrl+F → 面板按窗口枚举识别（不依赖前台）→ UIA 入口项触发
        # （默认 keys；invoke 仅显式实验选项，真机 4.2.1.10 实测只收起面板；legacy 是 UIA 读不到入口项时的最后手段）→ 新可信插件
        # 窗口按枚举识别 → 等前台自然到达，未到再显式激活并确认。轮询重发与回退由 lib 纯判定函数驱动。
        $script:openedOverlayHwnd = [int64]0
        $script:openedSouyisouIdentity = $null
        $openDiagnostics = @{
            trigger_mode=[string]$OpenTrigger; path=$null; ctrlf_sends=0
            overlay_ms=$null; entry_ms=$null; plugin_ms=$null; activate_ok=$false
            panel_foreground=$false
            focus_restored=0; focus_ms=$null; natural_fg_ms=$null; hosting=$null
            stale_plugin_closed=$null; stale_plugin_remaining=$null
        }
        # F1：主窗口线程键盘焦点读取与判定。真机实测：执行过搜索的搜一搜页关闭后
        # hwndFocus 变 0，前台虽是主窗口但 Ctrl+F 不被处理；UIA SetFocus 可恢复。
        $readMainFocusHeld = {
            $mainThreadId = & $getThread ([int64]$main.Hwnd)
            $focusInfo = New-Object WechatSouyisouWin32+GUITHREADINFO
            $focusInfo.cbSize = [uint32][Runtime.InteropServices.Marshal]::SizeOf(
                [type][WechatSouyisouWin32+GUITHREADINFO])
            if (
                -not $mainThreadId -or
                -not [WechatSouyisouWin32]::GetGUIThreadInfo(
                    [uint32]$mainThreadId, [ref]$focusInfo)
            ) { return $false }
            $focusHwnd = [int64]$focusInfo.hwndFocus
            $focusIsChild = [bool][WechatSouyisouWin32]::IsChild(
                [IntPtr][int64]$main.Hwnd, [IntPtr]$focusHwnd)
            return [bool](Test-WeixinMainKeyboardFocusHeld `
                $focusHwnd ([int64]$main.Hwnd) $focusIsChild)
        }
        $waitMainFocusHeld = {
            # ≤400ms 轮询（20ms 步进）等待主窗口线程键盘焦点恢复。
            $focusPollClock = [Diagnostics.Stopwatch]::StartNew()
            while ($focusPollClock.ElapsedMilliseconds -lt 400) {
                if (& $readMainFocusHeld) { return $true }
                Start-Sleep -Milliseconds 20
            }
            return $false
        }
        $ensureMainKeyboardFocus = {
            # 已持有直接返回；未持有按「主窗口根元素 → 会话列表元素（mmui::XTableView
            # + List）」两级 UIA SetFocus 恢复；仍未恢复不得发 Ctrl+F。
            if (& $readMainFocusHeld) { return }
            $restoreClock = [Diagnostics.Stopwatch]::StartNew()
            try {
                $mainRoot = [Windows.Automation.AutomationElement]::FromHandle(
                    [IntPtr][int64]$main.Hwnd)
                if ($null -ne $mainRoot) { $mainRoot.SetFocus() }
            } catch {}
            if (-not (& $waitMainFocusHeld)) {
                try {
                    $mainRoot = [Windows.Automation.AutomationElement]::FromHandle(
                        [IntPtr][int64]$main.Hwnd)
                    if ($null -ne $mainRoot) {
                        $sessionList = $mainRoot.FindFirst(
                            [Windows.Automation.TreeScope]::Descendants,
                            (New-Object Windows.Automation.AndCondition(
                                (New-Object Windows.Automation.PropertyCondition(
                                    [Windows.Automation.AutomationElement]::ClassNameProperty,
                                    'mmui::XTableView')),
                                (New-Object Windows.Automation.PropertyCondition(
                                    [Windows.Automation.AutomationElement]::ControlTypeProperty,
                                    [Windows.Automation.ControlType]::List)))))
                        if ($null -ne $sessionList) { $sessionList.SetFocus() }
                    }
                } catch {}
                if (-not (& $waitMainFocusHeld)) {
                    throw 'WX_MAIN_FOCUS_UNRESTORED'
                }
            }
            $openDiagnostics.focus_restored = 1 + [int]$openDiagnostics.focus_restored
            $openDiagnostics.focus_ms = [int]$restoreClock.ElapsedMilliseconds
        }
        # F3：面板阶段发键前的面板可见性守卫（面板失焦收起后不再发任何按键）。
        $overlayVisibleGuard = {
            [bool]([WechatSouyisouWin32]::IsWindowVisible(
                [IntPtr][int64]$script:openedOverlayHwnd))
        }
        $openSouyisou = {
            # 步骤 0：主窗口前台守卫；恢复一次失败即放弃（主窗口不在时无法打开搜一搜）。
            if (-not (& $mainGuard) -and -not (& $activateWindow ([int64]$main.Hwnd))) {
                throw 'WX_ACTIVATION_FAILED'
            }
            # 步骤 0 之后（F1）：核实主窗口线程仍持有键盘焦点，未持有先恢复再发键。
            & $ensureMainKeyboardFocus
            # 步骤 1：主进程当前可见顶层窗口集合（before 基线，面板与新插件都必须是新窗口）。
            $beforeHwnds = [Collections.Generic.HashSet[int64]]::new()
            [void]$beforeHwnds.Add([int64]$main.Hwnd)
            foreach ($visible in (& $enumVisibleWindows)) {
                [void]$beforeHwnds.Add([int64]$visible.Hwnd)
            }
            # 步骤 2-3：原子 Ctrl+F → ≤1500ms 轮询面板；未出现重发一次再等 1500ms。
            & $send @('CTRL','F') $mainProcessGuard
            $openDiagnostics.ctrlf_sends++
            $waitSends = 1
            $overlayIdentity = $null
            $overlayClock = [Diagnostics.Stopwatch]::StartNew()
            while ($true) {
                $overlayIdentity = & $findNewOverlayIdentity $beforeHwnds
                if ($overlayIdentity) { break }
                $overlayDecision = Get-WeixinOverlayWaitDecision `
                    $waitSends $overlayClock.ElapsedMilliseconds
                if ($overlayDecision -eq 'give_up') { throw 'OVERLAY_NOT_OPEN' }
                if ($overlayDecision -eq 'resend') {
                    # 重发前同样核实主窗口键盘焦点（焦点丢失的复现正是首轮超时主因）。
                    & $ensureMainKeyboardFocus
                    & $send @('CTRL','F') $mainProcessGuard
                    $openDiagnostics.ctrlf_sends++; $waitSends++
                    $overlayClock.Restart()
                    continue
                }
                Start-Sleep -Milliseconds 20
            }
            $openDiagnostics.overlay_ms = [int]$overlayClock.ElapsedMilliseconds
            $script:openedOverlayHwnd = [int64]$overlayIdentity.Hwnd
            # 步骤 4：≤1500ms 等 UIA 入口项「搜索网络结果」就绪；读不到走 legacy 时序。
            $entryClock = [Diagnostics.Stopwatch]::StartNew()
            $entryItem = Find-WeixinOverlayEntryItem ([IntPtr]$overlayIdentity.Hwnd) 1500
            $openDiagnostics.entry_ms = [int]$entryClock.ElapsedMilliseconds
            $path = Get-WeixinEntryPathAction $OpenTrigger ($null -ne $entryItem)
            $pluginClock = [Diagnostics.Stopwatch]::StartNew()
            $newPluginIdentity = $null
            while ($true) {
                if ($path -eq 'legacy') {
                    # 最后手段：沿用已验证的 Down→250ms→Enter 时序，仍以新插件窗口为完成条件。
                    $openDiagnostics.panel_foreground = (
                        [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$overlayIdentity.Hwnd)
                    if (-not (& $overlayVisibleGuard)) { throw 'OVERLAY_CLOSED' }
                    & $send @('DOWN') $mainProcessGuard; Start-Sleep -Milliseconds 250
                    if (-not (& $overlayVisibleGuard)) { throw 'OVERLAY_CLOSED' }
                    & $send @('ENTER') $mainProcessGuard
                    $openDiagnostics.path = 'legacy'
                    $newPluginIdentity = & $waitNewPluginWindow 3000
                } elseif ($path -eq 'invoke') {
                    # Qt 的 Invoke 可能只是选中，且面板在步骤 4 与 5 之间失焦收起时
                    # 元素会失效抛 COM 异常：任何异常都视为 invoke 路径未生效，转 keys。
                    $openDiagnostics.panel_foreground = (
                        [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$overlayIdentity.Hwnd)
                    try {
                        $entryInvokePattern = $null
                        if (-not $entryItem.TryGetCurrentPattern(
                            [Windows.Automation.InvokePattern]::Pattern, [ref]$entryInvokePattern)) {
                            $path = Get-WeixinOpenNextTrigger $path; continue
                        }
                        # 步骤 5a：Invoke 后仍以「新可信插件窗口出现」为完成条件。真机 55–200ms
                        # 出现，≤1200ms 未出现视为未打开并转 keys，避免 Invoke 打不开时每次白等 3s。
                        $entryInvokePattern.Invoke()
                    } catch {
                        $path = Get-WeixinOpenNextTrigger $path; continue
                    }
                    $openDiagnostics.path = 'invoke'
                    $newPluginIdentity = & $waitNewPluginWindow 1200
                } else {
                    # 步骤 5b keys：先确认入口项是否已持有键盘焦点（Invoke/面板本身可能
                    # 已把焦点放到入口项，此时发 Down 会把焦点移到下一行），未聚焦才发
                    # Down，600ms 未聚焦重发一次；聚焦后才发原子 Enter。
                    $openDiagnostics.panel_foreground = (
                        [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$overlayIdentity.Hwnd)
                    $downSends = 0
                    $focusClock = [Diagnostics.Stopwatch]::StartNew()
                    while ($true) {
                        $entryHasFocus = $false
                        try { $entryHasFocus = [bool]$entryItem.Current.HasKeyboardFocus } catch {}
                        $focusDecision = Get-WeixinEntryFocusDecision `
                            $entryHasFocus $downSends $focusClock.ElapsedMilliseconds
                        if ($focusDecision -eq 'ready') { break }
                        if ($focusDecision -eq 'OPEN_ENTRY_NOT_FOCUSED') {
                            # 面板已不可见时跳过 Esc（无面板可收，发键只会落到主窗口）。
                            if (& $overlayVisibleGuard) {
                                try { & $send @('ESC') $mainProcessGuard } catch {}
                            }
                            throw 'OPEN_ENTRY_NOT_FOCUSED'
                        }
                        if ($focusDecision -eq 'send_down' -or $focusDecision -eq 'resend_down') {
                            if (-not (& $overlayVisibleGuard)) { throw 'OVERLAY_CLOSED' }
                            & $send @('DOWN') $mainProcessGuard
                            $downSends++
                            continue
                        }
                        Start-Sleep -Milliseconds 20
                    }
                    $openDiagnostics.entry_ms =
                        [int]$openDiagnostics.entry_ms + [int]$focusClock.ElapsedMilliseconds
                    if (-not (& $overlayVisibleGuard)) { throw 'OVERLAY_CLOSED' }
                    & $send @('ENTER') $mainProcessGuard
                    $openDiagnostics.path = 'keys'
                    $newPluginIdentity = & $waitNewPluginWindow 3000
                }
                # keys/legacy 等待失败不得重跑同一路径（面板仍在、入口项仍聚焦时会无限
                # Down→Enter→等 3s 挂死）；只有 invoke 未打开才转 keys 再试一次。
                $path = Get-WeixinOpenPathAfterPluginWait $path ($null -ne $newPluginIdentity)
                if ($null -eq $path) { break }
                if ($path -ne $openDiagnostics.path) { continue }
                break
            }
            $openDiagnostics.plugin_ms = [int]$pluginClock.ElapsedMilliseconds
            if (-not $newPluginIdentity) {
                # 步骤 6 失败：面板仍可见才 Esc 收起，避免残留面板影响下一次尝试；
                # 面板已收起时不再发键。
                if (& $overlayVisibleGuard) {
                    try { & $send @('ESC') $mainProcessGuard } catch {}
                }
                throw 'SOUYISOU_WINDOW_UNTRUSTED'
            }
            # 步骤 7（F2）：先不激活，等前台自然等于新页面窗口；真机实测页面打开后
            # 前台可能短暂回落到主窗口再回到页面（28ms–1s），需间隔 ≥100ms 的第二次
            # 复查仍相等才算自然确认。未确认才显式激活一次再 ≤1000ms 确认（前台漂移
            # 由激活兜住）；对页面调用激活无必要时不打扰前台。
            $naturalClock = [Diagnostics.Stopwatch]::StartNew()
            $naturalConfirmed = $false
            while ($naturalClock.ElapsedMilliseconds -lt 1000) {
                if ([WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$newPluginIdentity.Hwnd) {
                    Start-Sleep -Milliseconds 100
                    if ([WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$newPluginIdentity.Hwnd) {
                        $naturalConfirmed = $true
                        $openDiagnostics.natural_fg_ms = [int]$naturalClock.ElapsedMilliseconds
                        break
                    }
                } else {
                    Start-Sleep -Milliseconds 20
                }
            }
            if (-not $naturalConfirmed) {
                [void](& $activateWindow ([int64]$newPluginIdentity.Hwnd))
                $activateClock = [Diagnostics.Stopwatch]::StartNew()
                while ($activateClock.ElapsedMilliseconds -lt 1000) {
                    if ([WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -eq [int64]$newPluginIdentity.Hwnd) { break }
                    Start-Sleep -Milliseconds 20
                }
                if ([WechatSouyisouWin32]::GetForegroundWindow().ToInt64() -ne [int64]$newPluginIdentity.Hwnd) {
                    # 激活失败：先关闭刚打开的插件窗口，避免残留窗口被下一次尝试的
                    # 新窗口枚举先看到（≤1500ms 等不可见，等不到也照常抛错）。
                    [void](& $requestCloseWindow ([int64]$newPluginIdentity.Hwnd))
                    $closeClock = [Diagnostics.Stopwatch]::StartNew()
                    while ($closeClock.ElapsedMilliseconds -lt 1500) {
                        if (-not ([bool]([WechatSouyisouWin32]::IsWindowVisible(
                            [IntPtr][int64]$newPluginIdentity.Hwnd)))) { break }
                        Start-Sleep -Milliseconds 50
                    }
                    throw 'SOUYISOU_WINDOW_UNTRUSTED'
                }
            }
            $openDiagnostics.activate_ok = $true
            # 停靠（主窗口子窗口）形态诊断：EnumWindows 看不到的 WS_CHILD 搜一搜页。
            $openDiagnostics.hosting = if (
                [bool][WechatSouyisouWin32]::IsChild(
                    [IntPtr][int64]$main.Hwnd, [IntPtr][int64]$newPluginIdentity.Hwnd)
            ) { 'docked' } else { 'toplevel' }
            $script:openedSouyisouIdentity = $newPluginIdentity
        }
        $requestCloseWindow = {
            param($targetHwnd)
            $closeResult = [UIntPtr]::Zero
            $sent = [WechatSouyisouWin32]::SendMessageTimeout(
                [IntPtr]$targetHwnd,0x0010,[UIntPtr]::Zero,[IntPtr]::Zero,
                0x0002,2000,[ref]$closeResult)
            $sent -ne [IntPtr]::Zero
        }
        $verifySouyisou = {
            # 打开状态机按窗口枚举识别新插件窗口并已确认过前台；Verify 优先核对状态机
            # 记录的 identity（IsWindow + 完整插件身份），不依赖当前前台。
            $opened = $script:openedSouyisouIdentity
            if (
                $null -ne $opened -and
                [bool]([WechatSouyisouWin32]::IsWindow([IntPtr][int64]$opened.Hwnd)) -and
                (Test-WeixinForegroundIdentity $opened ([int64]$main.Hwnd))
            ) { return $opened }
            Get-TrustedForegroundIdentity -RequirePlugin
        }
                & $assertWorkBudget 90000
        # 会话开始先清理残留的搜一搜窗口：批量采集「停止」或超时时上层直接结束本
        # 进程，finally 的窗口清理不执行，搜一搜窗口残留；微信复用残留窗口不新开，
        # 下面的打开状态机必因「找不到新插件窗口」失败（SOUYISOU_WINDOW_UNTRUSTED）。
        # 关闭后的主窗口键盘焦点恢复由 $ensureMainKeyboardFocus（F1）处理。
        if ($preexistingPluginHwnds.Count -gt 0) {
            $staleCloseResult = Close-WeixinStalePluginWindows `
                @($preexistingPluginHwnds) $requestCloseWindow `
                { param($staleHwnd) [bool]([WechatSouyisouWin32]::IsWindowVisible([IntPtr]$staleHwnd)) } `
                { param($ms) Start-Sleep -Milliseconds $ms }
            $openDiagnostics.stale_plugin_closed = @($staleCloseResult.close_requested).Count
            $openDiagnostics.stale_plugin_remaining = @($staleCloseResult.still_visible).Count
            # 关闭失败而残留的窗口重新计入基线（关闭只尽力一次，不另加处理），
            # 打开状态机仍只认不在基线里的新插件窗口，UNTRUSTED 失败路径不变。
            $preexistingPluginHwnds = [Collections.Generic.HashSet[int64]]::new()
            foreach ($visibleWindow in (& $enumVisibleWindowsAll)) {
                $visibleIdentity = Get-WindowIdentityByHwnd ([int64]$visibleWindow.Hwnd)
                if (
                    $null -ne $visibleIdentity -and
                    [int64]$visibleIdentity.Hwnd -ne [int64]$main.Hwnd -and
                    (Test-WeixinForegroundIdentity $visibleIdentity ([int64]$main.Hwnd))
                ) {
                    [void]$preexistingPluginHwnds.Add([int64]$visibleIdentity.Hwnd)
                }
            }
        }
        # 打开阶段（状态机 + LimitedTrustedOpen）的失败要报 stage=open，不再沿用 activate。
        $stage = 'open'
        $pluginIdentity = Invoke-LimitedTrustedOpen $openSouyisou $verifySouyisou 2
        $pluginHwnd = [IntPtr]$pluginIdentity.Hwnd
        $windowSession = New-WeixinWindowSession ([int64]$main.Hwnd) `
            @($preexistingPluginHwnds)
        [void](Add-WeixinWindowSessionForeground `
            $windowSession $pluginIdentity 'list' -AllowPreexisting)
        $requiresSessionCleanup = $true
        $sessionCleanupCompleted = $false
        $sessionCleanupAttempted = $false
        $pluginGuard = {
            $identity = Get-TrustedForegroundIdentity -RequirePlugin
            $null -ne $identity -and [int64]$identity.Hwnd -eq $pluginHwnd.ToInt64()
        }
        $restorePluginForeground = {
            Test-OrRestoreTrustedForeground $pluginGuard `
                { & $activateWindow $pluginHwnd.ToInt64() } `
                { Start-Sleep -Milliseconds 250 }
        }
        $cleanupSession = {
            $cleanupResult = Close-WeixinWindowSession $windowSession {
                param($cleanupHwnd)
                Close-WeixinPluginSession `
                    ([int64]$cleanupHwnd) ([int64]$main.Hwnd) `
                    { param($h) Get-WindowIdentityByHwnd $h } `
                    { param($h) [WechatSouyisouWin32]::IsWindow([IntPtr]$h) } `
                    { param($h) [WechatSouyisouWin32]::IsWindowVisible([IntPtr]$h) } `
                    { [WechatSouyisouWin32]::GetForegroundWindow().ToInt64() } `
                    $activateWindow `
                    $requestCloseWindow `
                    { param($ms) Start-Sleep -Milliseconds $ms }
            }
            if (-not $cleanupResult.session_closed) {
                throw ([string]$cleanupResult.error_codes[0])
            }
            $cleanupResult
        }
        $originalClipboard = $null
        $clipboardCaptured = $false
        try {
            $originalClipboard = [Windows.Forms.Clipboard]::GetDataObject()
            $clipboardCaptured = $true
        } catch { throw 'CLIPBOARD_CAPTURE_FAILED' }
        $stage = 'input_verify'
        $inputVerified = $false
        $inputDiagnostics = @{
            readback_matched=$false
            focus_method=$null; set_value_ms=$null
            submit_method=$null; submit_confirm_ms=$null
        }
        # copy_summary 只统计 search_wait 的复制证据链（探针模式不复制，恒为空/0）。
        $copyFailureCounts = @{}
        $copySummary = @{ foreground_restored=0; copy_failures=$copyFailureCounts }
        $diagnosticsOutput = @{
            open_diagnostics=$openDiagnostics
            input_diagnostics=$inputDiagnostics
            copy_summary=$copySummary
        }
        & $assertWorkBudget 60000
        # 重试前的整体收尾：关闭已登记的插件窗口（无则跳过），面板仍可见则 Esc 收起。
        $resetSouyisouSession = {
            if ($windowSession.OwnedPluginHwnds.Count -gt 0) {
                [void](& $cleanupSession)
            }
            if (
                [int64]$script:openedOverlayHwnd -ne 0 -and
                [bool]([WechatSouyisouWin32]::IsWindow([IntPtr]$script:openedOverlayHwnd)) -and
                [bool]([WechatSouyisouWin32]::IsWindowVisible([IntPtr]$script:openedOverlayHwnd))
            ) {
                & $send @('ESC') $mainProcessGuard
            }
            $script:openedSouyisouIdentity = $null
            $script:openedOverlayHwnd = [int64]0
        }
        # UIA ValuePattern.SetValue 直接写搜索框并轮询读回（不依赖前台/焦点/剪贴板）；
        # 返回的「活」元素同时供提交前焦点链与提交核实复用。
        $setAndReadback = {
            Invoke-WeixinSouyisouSetValueAndReadback ([IntPtr]$pluginHwnd) $query
        }
        $getSearchboxHasFocus = {
            param($element)
            try { [bool]$element.Current.HasKeyboardFocus } catch { $false }
        }
        $setSearchboxFocus = {
            param($element)
            $element.SetFocus()
        }
        $clickSearchboxCenter = {
            param($element)
            Invoke-WeixinSearchboxElementClick $element ([IntPtr]$pluginHwnd) $pluginGuard
        }
        $getSubmitState = {
            param($element)
            $hasBoxFocus = $false
            try { $hasBoxFocus = [bool]$element.Current.HasKeyboardFocus } catch {}
            @{
                searchbox_focus=$hasBoxFocus
                button_present=$null -ne (Find-WeixinSubmitButton ([IntPtr]$pluginHwnd))
            }
        }
        $invokeSubmitButton = {
            Invoke-WeixinSubmitButton ([IntPtr]$pluginHwnd)
        }
        # 输入提交封进 scriptblock：SetValue+读回 → 焦点链 → 原子 Enter → 提交核实
        # （VerifyInputOnly 只做写入与读回验证，绝不提交）。
        $submitInput = {
            Invoke-VerifiedWeixinUaSearchSubmission $query `
                $pluginGuard `
                $restorePluginForeground `
                $setAndReadback `
                $getSearchboxHasFocus `
                $setSearchboxFocus `
                $clickSearchboxCenter `
                { & $send @('ENTER') $pluginGuard } `
                $invokeSubmitButton `
                $getSubmitState `
                (-not $VerifyInputOnly) $inputDiagnostics
        }
        $reopenableInputErrors = @(
            'SEARCH_INPUT_READBACK_MISMATCH','INPUT_FOCUS_LOST',
            'OVERLAY_NOT_OPEN','OPEN_ENTRY_NOT_FOCUSED','SEARCHBOX_NOT_FOUND',
            'SEARCH_INPUT_FOCUS_FAILED','SEARCH_SUBMIT_UNCONFIRMED'
        )
        $inputResult = $null
        $inputAttempt = 0
        while ($inputAttempt -lt 2 -and -not $inputResult) {
            $inputAttempt++
            try {
                $inputResult = & $submitInput
            } catch {
                if ($inputAttempt -ge 2 -or
                    $_.Exception.Message -notin $reopenableInputErrors) {
                    throw
                }
                # 整体重开一次：关闭已打开的插件窗口并 Esc 收面板（无窗口可关时跳过
                # 关闭），再走完整打开状态机重新打开搜一搜后重试输入与提交。
                & $assertWorkBudget 60000
                & $resetSouyisouSession
                & $openSouyisou
                $reopenIdentity = & $verifySouyisou
                if (-not $reopenIdentity) { throw 'SOUYISOU_WINDOW_UNTRUSTED' }
                $pluginHwnd = [IntPtr]$reopenIdentity.Hwnd
                [void](Add-WeixinWindowSessionForeground `
                    $windowSession $reopenIdentity 'list')
                $inputDiagnostics.readback_matched = $false
            }
        }
        $inputVerified = [bool]$inputResult.input_verified
        if ($VerifyInputOnly) {
            if (-not [bool](Restore-WeixinOriginalClipboard $originalClipboard `
                { [Windows.Forms.Clipboard]::Clear() } `
                { param($data) [Windows.Forms.Clipboard]::SetDataObject($data,$true) })) {
                throw 'CLIPBOARD_RESTORE_FAILED'
            }
            $clipboardCaptured = $false
            $stage = 'cleanup'
            $sessionCleanupAttempted = $true
            $cleanupResult = Complete-WeixinPluginSession `
                ([ref]$sessionCleanupCompleted) $cleanupSession
            Write-Result (@{
                ok=$true; executed=$true; input_verified=$true; submitted=$false
                session_closed=[bool]$cleanupResult.session_closed
            } + $diagnosticsOutput)
            exit 0
        }
        $stage = 'search_wait'
        $readyDeadline = [DateTimeOffset]::UtcNow.AddMilliseconds(
            $SearchReadyTimeoutMilliseconds
        )
        $readySamples = 0
        $text = ''
        $html = ''
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] collect START: command=$Command person=$PersonName assoc=$AssociationName"
        # 复制证据链：清空后等新的剪贴板序号并校验所有者归属（微信插件进程），
        # 不再把「可能来自任何窗口」的剪贴板文本当作搜索结果证据。
        # search_wait 与 detail_copy 各持一份诊断，避免互相覆盖；
        # $copyFailureCounts 沿用 input_verify 处建好的同一张表（copy_summary 引用它）。
        $searchCopyDiagnostics = @{}
        $detailCopyDiagnostics = @{}
        $sendCopyChord = { param($keys) & $send $keys $pluginGuard }
        $clearClipboard = { try { [Windows.Forms.Clipboard]::Clear() } catch { throw 'CLIPBOARD_CLEAR_FAILED' } }
        $getClipboardSequence = { [WechatSouyisouWin32]::GetClipboardSequenceNumber() }
        $getClipboardOwnerProcessName = {
            $ownerHwnd = [WechatSouyisouWin32]::GetClipboardOwner()
            if ($ownerHwnd -eq [IntPtr]::Zero) { return $null }
            $ownerPid = [uint32]0
            [void][WechatSouyisouWin32]::GetWindowThreadProcessId($ownerHwnd,[ref]$ownerPid)
            try { [IO.Path]::GetFileName((Get-Process -Id $ownerPid -ErrorAction Stop).Path) } catch { return $null }
        }
        $readClipboardText = {
            try { [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText) } catch { '' }
        }
        do {
            & $assertWorkBudget 60000
            Start-Sleep -Milliseconds 500
            $candidateText = ''
            $copyResult = Invoke-WeixinVerifiedClipboardCopy `
                -SendChord $sendCopyChord -ForegroundGuard $pluginGuard `
                -RestoreForeground $restorePluginForeground `
                -ClearClipboard $clearClipboard -GetSequence $getClipboardSequence `
                -GetOwnerProcessName $getClipboardOwnerProcessName `
                -ReadText $readClipboardText -WaitMilliseconds 600 `
                -Diagnostics $searchCopyDiagnostics
            if ($copyResult.reason -eq 'FOREGROUND_LOST') { throw 'FOREGROUND_LOST' }
            if ($copyResult.ok) {
                $candidateText = $copyResult.text
                # 序号仍一致才读 HTML；序号已被推进时本次 HTML 不可信。
                if ([WechatSouyisouWin32]::GetClipboardSequenceNumber() -eq $copyResult.sequence) {
                    try { $html = [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::Html) } catch { $html = '' }
                } else { $html = '' }
            } else {
                $copyFailureCounts[[string]$copyResult.reason] =
                    1 + [int]$copyFailureCounts[[string]$copyResult.reason]
                $readySamples = 0
            }
            if (Test-SearchResultReady $candidateText $query `
                $AssociationName $PersonName $inputVerified) {
                $readySamples++
                $text = $candidateText
            } else {
                $readySamples = 0
            }
        } while (
            $readySamples -lt 2 -and
            [DateTimeOffset]::UtcNow -lt $readyDeadline
        )
        # copy_summary 汇总 search_wait 证据链：失败计数 + 前台恢复次数（均无正文）。
        $copySummary.foreground_restored = [int]$searchCopyDiagnostics.foreground_restored
        if ($readySamples -lt 2) {
            # 区分两种“列表不就绪”：结果页已正常加载（栏目标记齐全）但人名不在
            # 列表里 → 确定搜过了没有，返回 not_found（上层不重试，避免同一个人
            # 白搜第二遍）；只有页面真没加载出来（无栏目标记）才返回 inconclusive
            # 交由上层重试兜住偶发焦点/加载问题。
            $candidateLines = @($candidateText -split '\r?\n' |
                ForEach-Object { $_.Trim() })
            $navigationMarkers = @('全部','文章','账号','相关搜索')
            $markerMatches = @($navigationMarkers |
                Where-Object { $candidateLines -contains $_ }).Count
            $pageLoaded = $markerMatches -ge 3
            $waitOutcome = if ($pageLoaded) { 'not_found' } else { 'inconclusive' }
            $copyFailSummary = (@($copyFailureCounts.GetEnumerator() |
                ForEach-Object { '{0}:{1}' -f $_.Key, $_.Value }) -join ',')
            Add-Content -Path "$env:TEMP\wechat_diag.log" -Value ("[{0}] collect search_wait {1}: readySamples={2} last_candidate_len={3} person_in_candidate={4} page_loaded={5} person={6} assoc={7} copy_fail={8}" -f `
                [DateTimeOffset]::Now.ToString('HH:mm:ss'), $waitOutcome, $readySamples,
                $candidateText.Length, [bool]$candidateText.Contains($PersonName),
                $pageLoaded, $PersonName, $AssociationName, $copyFailSummary)
            $artifact=Protect-EvidenceArtifact $ArtifactDirectory @{
                kind='result_page_unbounded';association_name=$AssociationName
                person_name=$PersonName;text='';links=@();input_verified=[bool]$inputVerified
                captured_at=[DateTimeOffset]::Now.ToString('o')
            }
            $detailArtifact=Protect-EvidenceArtifact $ArtifactDirectory @{
                kind='collect_result';status=$waitOutcome;checked=0;failures=1
                list_artifact_id=$artifact.artifact_id;records=@([pscustomobject]@{
                    stage='list_judge';reason='list_text_unavailable';text_length=0
                });page_loaded=$pageLoaded;found_result=$null;captured_at=[DateTimeOffset]::Now.ToString('o')
            }
            $stage='cleanup';$sessionCleanupAttempted=$true
            $cleanupResult=Complete-WeixinPluginSession `
                ([ref]$sessionCleanupCompleted) $cleanupSession
            Write-Result (@{
                ok=$true;executed=$true;status=$waitOutcome;checked=0;failures=1
                artifact_ref=$detailArtifact.artifact_ref
                session_closed=[bool]$cleanupResult.session_closed
            } + $diagnosticsOutput)
            exit 0
        }
        $stage = 'copy'
        $links = @(Get-CfHtmlLinks $html)
        $judge = $null
        # 列表/详情先采到的座机命中先记为备选，不早停；全部搜完仍无手机号时，
        # 才以座机作为 found_result（手机优先，无手机用座机）。
        $landlineJudge = $null
        # 座机备选是否来自列表判定：最终汇总据此决定 source 标记。
        $landlineFromList = $false
        if ($UseProjectLlm) {
            if ($CliExe) {
                # 打包：cli exe 内含 python + ProxyLLMGateway，不依赖客户机 python
                $judge = New-ExternalJudge $CliExe @('llm-judge')
            } else {
                # dev：python + llm_judge.py
                $judge = New-ExternalJudge (Get-Command python.exe -ErrorAction Stop).Source `
                    @((Join-Path $PSScriptRoot 'llm_judge.py'))
            }
        } elseif ($JudgeCommand) {
            $judge = New-ExternalJudge $JudgeCommand
        }
        $newPluginViewport = {
            param([int64]$Hwnd)
            $boundRect = New-Object WechatSouyisouWin32+RECT
            if (-not [WechatSouyisouWin32]::GetWindowRect(
                [IntPtr]$Hwnd,[ref]$boundRect)) { throw 'WINDOW_RECT_FAILED' }
            $boundWidth = $boundRect.Right - $boundRect.Left
            $boundHeight = $boundRect.Bottom - $boundRect.Top
            if (-not (Test-WindowRectDimensions $boundWidth $boundHeight)) {
                throw 'WINDOW_RECT_FAILED'
            }
            $boundCapture = {
                $bitmap = New-Object Drawing.Bitmap $boundWidth, $boundHeight
                $graphics = [Drawing.Graphics]::FromImage($bitmap)
                try {
                    $graphics.CopyFromScreen(
                        $boundRect.Left,$boundRect.Top,0,0,$bitmap.Size)
                } finally { $graphics.Dispose() }
                $bitmap
            }.GetNewClosure()
            [pscustomobject]@{
                rect=$boundRect;width=$boundWidth;height=$boundHeight;capture=$boundCapture
            }
        }
        $initialViewport = & $newPluginViewport $pluginHwnd.ToInt64()
        $rect=$initialViewport.rect;$width=$initialViewport.width
        $height=$initialViewport.height;$capture=$initialViewport.capture
        # 保留阶段名用于兼容诊断协议；本阶段仅封存无边界列表，不做命中判断。
        $stage = 'list_judge'
        $artifact = Protect-EvidenceArtifact $ArtifactDirectory @{
            kind='result_page_unbounded'; association_name=$AssociationName; person_name=$PersonName
            text=$text; links=$links; input_verified=[bool]$inputVerified
            input_method=if($inputResult){[string]$inputResult.input_method}else{$null}
            captured_at=[DateTimeOffset]::Now.ToString('o')
        }
        if ($Command -eq 'search') {
            $stage = 'cleanup'
            $sessionCleanupAttempted = $true
            $cleanupResult = Complete-WeixinPluginSession `
                ([ref]$sessionCleanupCompleted) $cleanupSession
            Write-Result (@{
                ok=$true; executed=$true; status='captured'
                source='result_page_unbounded'; artifact_ref=$artifact.artifact_ref
                link_count=$links.Count; session_closed=[bool]$cleanupResult.session_closed
            } + $diagnosticsOutput)
            exit 0
        }
        # 业务主路径：始终先判断整页列表；有外部 judge 时使用外部严格证据，
        # 否则使用内置同一行姓名-手机号绑定。命中后直接结束；未命中或
        # 不确定才进入最多 10 条详情。列表 artifact 明确标记为 unbounded，
        # 供审计区分“整页列表证据”和“前 10 条详情证据”。
        if ($judge) { & $assertWorkBudget 120000 } else { & $assertWorkBudget }
        $mobileCandidates = @(Get-MobileCandidates $text)
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] list_judge IN: person=$PersonName text_len=$($text.Length) mobile_candidates=$($mobileCandidates.Count) has_judge=$([bool]$judge) assoc=$AssociationName"
        $listJudge = Invoke-EvidenceJudge $text $AssociationName $PersonName $judge
        # 判定理由会原样引用网页上的联系电话，写入诊断日志前把连续 5 位及
        # 以上数字串替换成固定占位（其余文字保留）。
        $listJudgeDiagReason = [regex]::Replace([string]$listJudge.reason, '\d{5,}', '#####')
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] list_judge OUT: matched=$($listJudge.matched) inconclusive=$($listJudge.inconclusive) reason=$listJudgeDiagReason person=$PersonName"
            if ($listJudge.token_usage) { $llmUsages += $listJudge.token_usage }
            $listJudgeStatus = if ($listJudge.matched) {
                'matched'
            } elseif ($listJudge.inconclusive) {
                'inconclusive'
            } else {
                'not_matched'
            }
            $listJudgeReasonCode = if (
                [string]$listJudge.reason -in @(
                    'no_mobile_candidate',
                    'judge_failed',
                    'judge_schema_rejected',
                    'judge_evidence_rejected',
                    'deterministic_same_clause'
                )
            ) {
                [string]$listJudge.reason
            } else {
                "llm_$listJudgeStatus"
            }
            if ($listJudge.matched) {
                if ([string]$listJudge.phone_type -eq 'landline') {
                    # 座机只记为备选，不早停：继续进详情找手机号。
                    $landlineJudge = $listJudge
                    $landlineFromList = $true
                } else {
                    $detailArtifact = Protect-EvidenceArtifact $ArtifactDirectory @{
                        kind='collect_result';status='found';checked=0;failures=0
                        source='result_page_unbounded';list_artifact_id=$artifact.artifact_id
                        list_judge_status=$listJudgeStatus
                        list_judge_reason_code=$listJudgeReasonCode
                        llm_usages=$llmUsages
                        records=@();found_result=$listJudge
                        captured_at=[DateTimeOffset]::Now.ToString('o')
                    }
                    $stage = 'cleanup'
                    $sessionCleanupAttempted = $true
                    $cleanupResult = Complete-WeixinPluginSession `
                        ([ref]$sessionCleanupCompleted) $cleanupSession
                    Write-Result (@{
                        ok=$true;executed=$true;status='found';checked=0;failures=0
                        source='result_page_unbounded'
                        artifact_ref=$detailArtifact.artifact_ref
                        session_closed=[bool]$cleanupResult.session_closed
                    } + $diagnosticsOutput)
                    exit 0
                }
            }
            # list_judge inconclusive（列表有、LLM 没判出手机号）不在此 exit：
            # 落到下面 Test-ListHasActionableCandidates → 进详情页找手机号，与
            # L545 注释「未匹配或不确定才进入详情」一致。原逻辑在此 exit，导致
            # 「列表有结果却没进详情、还因 inconclusive 被上层当空结果重搜一遍」。
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] collect list: person=$PersonName text_len=$($text.Length) person_in_text=$([bool]$text.Contains($PersonName)) links=$($links.Count) list_judge=$listJudgeStatus assoc=$AssociationName"
        if (-not (Test-ListHasActionableCandidates $text $PersonName $links)) {
            if ($landlineJudge) {
                # 列表无更多可操作候选，但已持有座机命中 → 以该座机收尾为 found。
                $detailArtifact = Protect-EvidenceArtifact $ArtifactDirectory @{
                    kind='collect_result';status='found';checked=0;failures=0
                    source='result_page_unbounded';list_artifact_id=$artifact.artifact_id
                    list_judge_status=$listJudgeStatus
                    list_judge_reason_code=$listJudgeReasonCode
                    llm_usages=$llmUsages
                    records=@();found_result=$landlineJudge
                    captured_at=[DateTimeOffset]::Now.ToString('o')
                }
                $stage='cleanup';$sessionCleanupAttempted=$true
                $cleanupResult=Complete-WeixinPluginSession `
                    ([ref]$sessionCleanupCompleted) $cleanupSession
                Write-Result (@{
                    ok=$true;executed=$true;status='found';checked=0;failures=0
                    source='result_page_unbounded'
                    artifact_ref=$detailArtifact.artifact_ref
                    session_closed=[bool]$cleanupResult.session_closed
                } + $diagnosticsOutput)
                exit 0
            }
            $detailArtifact = Protect-EvidenceArtifact $ArtifactDirectory @{
                kind='collect_result';status='inconclusive';checked=0;failures=0
                list_artifact_id=$artifact.artifact_id
                list_judge_status=if($listJudgeStatus){$listJudgeStatus}else{$null}
                list_judge_reason_code='no_actionable_list_candidate'
                llm_usages=$llmUsages
                records=@([pscustomobject]@{
                    stage='list_judge';reason='no_actionable_list_candidate';text_length=0
                })
                found_result=$null;captured_at=[DateTimeOffset]::Now.ToString('o')
            }
            $stage='cleanup';$sessionCleanupAttempted=$true
            $cleanupResult=Complete-WeixinPluginSession `
                ([ref]$sessionCleanupCompleted) $cleanupSession
            Write-Result (@{
                ok=$true;executed=$true;status='inconclusive';checked=0;failures=0
                artifact_ref=$detailArtifact.artifact_ref
                session_closed=[bool]$cleanupResult.session_closed
            } + $diagnosticsOutput)
            exit 0
        }
        $ocr = $null
        if (-not $DisableOcr) {
            if ($OcrCommand) {
                $ocr = New-ExternalJudge $OcrCommand
            } else {
                $ocr = New-ExternalJudge (Get-Command python.exe -ErrorAction Stop).Source `
                    @((Join-Path $PSScriptRoot 'ocr_adapter.py'))
            }
        }
        $stage = 'locate'
        $stage = 'points'
        $checked=0; $failures=0; $consecutiveFailures=0; $scrolls=0
        $uiaEnumerationRecoveryAttempts=0
        $recoveryEvidenceUnavailable=$false
        $sessionNaturallyClosed=$false
        $seen=@{}; $seenDetailText=@{}; $records=@(); $foundJudge=$null
        $detailMayBeOpen=$false
        $detailCloseInProgress=$false
        $returnToResultPage = {
            $returnedHwnd = Invoke-WeixinWindowSessionReturnToList `
                $windowSession `
                { Get-CurrentForegroundIdentity } `
                { param($keys) & $send $keys { $true } } `
                { Start-Sleep -Milliseconds $WaitMilliseconds } `
                { param($h) Get-WindowIdentityByHwnd $h } `
                { param($h) [WechatSouyisouWin32]::IsWindow([IntPtr]$h) } `
                $activateWindow
            if ($windowSession.NaturallyClosed) {
                return [pscustomobject]@{
                    hwnd=[int64]0;session_closed=$true;evidence_verified=$false
                }
            }
            $pluginHwnd = [IntPtr]$returnedHwnd
            return [pscustomobject]@{
                hwnd=$returnedHwnd;session_closed=$false;evidence_verified=$true
            }
        }
        # 结果卡尺寸阈值按 150% 缩放（144 DPI）标定，按搜一搜窗口 DPI 等比换算。
        $resultSizeDpi = [int][WechatSouyisouWin32]::GetDpiForWindow($pluginHwnd)
        if ($resultSizeDpi -lt 96 -or $resultSizeDpi -gt 480) { throw 'WINDOW_DPI_INVALID' }
        $resultSizeScale = [double]$resultSizeDpi / 144.0
        while ($checked -lt $Limit -and $scrolls -le 6 -and $consecutiveFailures -lt 2) {
            & $assertWorkBudget 60000
            if (-not (& $pluginGuard)) { throw 'FOREGROUND_LOST' }
            $viewport = & $capture
            try {
                $viewportHash = Get-BitmapSha256 $viewport
                $points = @(Get-WeixinUiaResultDescriptors `
                    $pluginHwnd.ToInt64() $rect $resultSizeScale $query)
                Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] collect detail: points=$($points.Count) checked=$checked scrolls=$scrolls uiaRecovery=$uiaEnumerationRecoveryAttempts person=$PersonName assoc=$AssociationName"
            } finally { $viewport.Dispose() }
            if (-not $points.Count) {
                $stage = 'points'
                if ($uiaEnumerationRecoveryAttempts -lt 1) {
                    $uiaEnumerationRecoveryAttempts++
                    if (-not (& $restorePluginForeground)) { throw 'FOREGROUND_LOST' }
                    Start-Sleep -Milliseconds 500
                    continue
                }
                # UIA 无候选只是有界枚举结束，不是窗口安全故障。
                # 正文和节点 Name 均不写记录。
                $records += New-WeixinUiaCandidateExhaustionRecord $checked
                $consecutiveFailures=2
                break
            }
            $newCount = 0
            foreach ($point in $points) {
                & $assertWorkBudget 60000
                if ($checked -ge $Limit -or $consecutiveFailures -ge 2) { break }
                $pointKey = [string]$point.fingerprint
                if ($seen.ContainsKey($pointKey)) { continue }
                $seen[$pointKey]=$true; $newCount++
                $stage = 'click'
                $clickForegroundRecoveryUsed=$false
                # 诊断埋点：记录点击全过程的窗口变化，用于排查详情打开后前台异常。
                $clickDiagnostics = [Collections.Generic.List[object]]::new()
                $clickDiagnostics.Add([pscustomobject]@{
                    checkpoint='candidate_selected'
                    point_control_type=[string]$point.control_type
                    point_fingerprint=[string]$point.fingerprint
                    point_name=[string]$point.name
                    point_x=[double]$point.x; point_y=[double]$point.y
                    plugin_hwnd=$pluginHwnd.ToInt64()
                    foreground=(Get-CurrentForegroundIdentitySafe)
                })
                $windowDpi = [int][WechatSouyisouWin32]::GetDpiForWindow(
                    $pluginHwnd)
                if ($windowDpi -lt 96 -or $windowDpi -gt 480) {
                    throw 'WINDOW_DPI_INVALID'
                }
                $physicalPoint = ConvertTo-WeixinPhysicalClickPoint `
                    ([double]$point.x) ([double]$point.y) `
                    $windowDpi 'PerMonitorV2'
                $x=[int]$physicalPoint.x; $y=[int]$physicalPoint.y
                # 详情打开前的截图（结果列表状态），点击后比对判断详情是否打开。
                $before = & $capture
                try { $beforeHash=Get-BitmapSha256 $before } finally { $before.Dispose() }
                & $assertWorkBudget 95000
                # 优先 UIA InvokePattern 触发点击——不依赖窗口前台/鼠标，绕开前台抢占
                # （前台漂走时 FOREGROUND_LOST）。找不到卡片元素/不支持 Invoke/
                # 抛异常则回退鼠标点击。两种方式后续都走同一套"等待→新详情 HWND→截图比对"。
                $invokeClicked = $false
                try {
                    $invokeEl = Find-WeixinCardElement $pluginHwnd `
                        ([string]$point.name) ([string]$point.control_type)
                    if ($invokeEl) {
                        $invokePat = $null
                        if ($invokeEl.TryGetCurrentPattern(
                            [Windows.Automation.InvokePattern]::Pattern, [ref]$invokePat)) {
                            $invokePat.Invoke()
                            $invokeClicked = $true
                            $clickDiagnostics.Add([pscustomobject]@{
                                checkpoint='invoke_pattern'
                                point_name=[string]$point.name
                                foreground=(Get-CurrentForegroundIdentitySafe)
                            })
                        }
                    }
                } catch {
                    $clickDiagnostics.Add([pscustomobject]@{
                        checkpoint='invoke_failed'
                        error=$_.Exception.Message
                    })
                }
                if (-not $invokeClicked) {
                    # 回退：鼠标点击（前台恢复 + SetCursorPos + 成对 SendInput 点击）
                    if (-not (& $pluginGuard)) {
                        $clickForegroundRecoveryUsed=$true
                        if (-not (& $restorePluginForeground)) { throw 'FOREGROUND_LOST' }
                    }
                    if (-not [WechatSouyisouWin32]::SetCursorPos($x,$y)) {
                        throw 'MOUSE_POSITION_FAILED'
                    }
                    Start-Sleep -Milliseconds 100
                    # 命中核对：光标确实在目标点、该点最上层窗口属于当前插件窗口、插件仍在前台。
                    $clickTargetGuard = {
                        $cursor = New-Object WechatSouyisouWin32+POINT
                        if (
                            -not [WechatSouyisouWin32]::GetCursorPos([ref]$cursor) -or
                            $cursor.X -ne $x -or $cursor.Y -ne $y
                        ) { return $false }
                        $hitRoot = [WechatSouyisouWin32]::GetAncestor([WechatSouyisouWin32]::WindowFromPoint($cursor),2)
                        return ($hitRoot -eq $pluginHwnd) -and [bool](& $pluginGuard)
                    }
                    if (-not [bool](& $clickTargetGuard)) {
                        if ($clickForegroundRecoveryUsed -or -not [bool](& $restorePluginForeground)) { throw 'FOREGROUND_LOST' }
                        $clickForegroundRecoveryUsed=$true
                    }
                    $clickDiagnostics.Add([pscustomobject]@{
                        checkpoint='before_click'
                        cursor_x=$x; cursor_y=$y
                        foreground=(Get-CurrentForegroundIdentitySafe)
                    })
                    try {
                        Invoke-SafeMouseClick { [WechatSouyisouWin32]::SendLeftClick() } $clickTargetGuard
                    } catch {
                        if ($_.Exception.Message -notin @('CLICK_TARGET_LOST','MOUSE_DELIVERY_INCOMPLETE')) { throw }
                        # 目标不可信或点击未完整投递：没有产生点击，跳过该候选。
                        $records += [pscustomobject]@{stage='click';reason=$_.Exception.Message;text_length=0}
                        $checked++; $failures++
                        continue
                    }
                }
                # 点击后轮询等待详情出现：截图哈希相对点击前发生变化，或前台切到新的可信插件窗口；
                # 最长等 max($WaitMilliseconds,4000)ms，不再盲等固定时长。
                $detailOpenDeadline = [DateTimeOffset]::UtcNow.AddMilliseconds([Math]::Max($WaitMilliseconds,4000))
                do {
                    Start-Sleep -Milliseconds 300
                    if (-not (& $pluginGuard)) { break }
                    $after = & $capture
                    try { $afterHash=Get-BitmapSha256 $after } finally { $after.Dispose() }
                } while ($afterHash -eq $beforeHash -and [DateTimeOffset]::UtcNow -lt $detailOpenDeadline)
                $clickDiagnostics.Add([pscustomobject]@{
                    checkpoint='after_wait'
                    foreground=(Get-CurrentForegroundIdentitySafe)
                })
                if (-not (& $pluginGuard)) {
                    # 点击是生产路径唯一允许引入新插件 HWND 的阶段。当前前台仍须
                    # 通过完整 WeChatAppEx/Chrome_WidgetWin_0 身份校验；后续返回
                    # 结果页只允许落到本会话已经见过的 HWND。
                    $detailIdentity = Add-WeixinWindowSessionForeground `
                        $windowSession `
                        (Get-TrustedForegroundIdentity -RequirePlugin) 'detail'
                    $pluginHwnd = [IntPtr][int64]$detailIdentity.Hwnd
                    $detailViewport = & $newPluginViewport $pluginHwnd.ToInt64()
                    $rect=$detailViewport.rect; $width=$detailViewport.width
                    $height=$detailViewport.height; $capture=$detailViewport.capture
                }
                $after = & $capture
                try { $afterHash=Get-BitmapSha256 $after } finally { $after.Dispose() }
                if (-not (Test-WeixinDetailOpened $beforeHash $afterHash)) {
                    $records += [pscustomobject]@{
                        stage='click';reason='screenshot_unchanged';text_length=0
                        before_hash=$beforeHash;after_hash=$afterHash
                    }
                    $checked++; $failures++
                    continue
                }
                $detailMayBeOpen=$true
                $stage = 'detail_settle'
                & $assertWorkBudget 65000
                Wait-WeixinDetailSettled $pluginGuard `
                    { param($milliseconds) Start-Sleep -Milliseconds $milliseconds } `
                    $restorePluginForeground 5000
                $stage = 'detail_copy'
                $detailCopy = Invoke-WeixinVerifiedClipboardCopy `
                    -SendChord $sendCopyChord -ForegroundGuard $pluginGuard `
                    -RestoreForeground $restorePluginForeground `
                    -ClearClipboard $clearClipboard -GetSequence $getClipboardSequence `
                    -GetOwnerProcessName $getClipboardOwnerProcessName `
                    -ReadText $readClipboardText -WaitMilliseconds 1500 `
                    -Diagnostics $detailCopyDiagnostics
                if ($detailCopy.reason -eq 'FOREGROUND_LOST') { throw 'FOREGROUND_LOST' }
                $detail = if ($detailCopy.ok) { $detailCopy.text } else { '' }
                $checked++
                if (-not (Test-WeixinReadableDetailCopy $detail $text)) {
                    $records += [pscustomobject]@{
                        ordinal=$checked;stage='detail_copy';reason='detail_copy_unreadable'
                        text_length=if($detail){$detail.Length}else{0};detail_hash=$afterHash
                        copy_failure=[string]$detailCopy.reason
                    }
                    $failures++
                    $stage='recover'; $detailCloseInProgress=$true
                    $returnResult = & $returnToResultPage
                    $detailCloseInProgress=$false; $detailMayBeOpen=$false
                    if ($returnResult.session_closed) {
                        $recoveryEvidenceUnavailable=$true
                        $sessionNaturallyClosed=$true
                        break
                    }
                    $returnedHwnd=[int64]$returnResult.hwnd
                    $pluginHwnd=[IntPtr]$returnedHwnd
                    $returnedViewport=& $newPluginViewport $returnedHwnd
                    $rect=$returnedViewport.rect; $width=$returnedViewport.width
                    $height=$returnedViewport.height; $capture=$returnedViewport.capture
                    continue
                }
                $ocrHashes=@()
                $ocrText=$null
                $contentUsable=$true
                # OCR 暂屏蔽（PaddleOCR 云 API 未配置；后续配好把 $ocrEnabled 改 $true 恢复）
                $ocrEnabled = $false
                $needsOcr = $ocrEnabled -and (Test-DetailNeedsOcr $detail $text $AssociationName $PersonName)
                if ($needsOcr) {
                    if (-not $ocr) {
                        $records += [pscustomobject]@{
                            ordinal=$checked;stage='detail_copy';reason='ocr_unavailable'
                            text=$detail;text_length=$detail.Length;detail_hash=$afterHash
                        }
                        $failures++; $contentUsable=$false
                    } else {
                        $temporaryImages=@()
                        try {
                            for ($ocrIndex=0; $ocrIndex -lt 2; $ocrIndex++) {
                                if (-not (& $pluginGuard)) { throw 'FOREGROUND_LOST' }
                                $ocrBitmap=& $capture
                                $ocrEvidenceBitmap=$null
                                try {
                                    # 当前微信详情为整页打开，只截取中央正文/PDF区域。
                                    # 结果列表已由 Test-ResultPageEvidence 在进入 OCR 前排除。
                                    $ocrRegion=New-Object Drawing.Rectangle(
                                        [int]($width*0.26),[int]($height*0.08),
                                        [int]($width*0.48),[int]($height*0.87))
                                    $ocrEvidenceBitmap=$ocrBitmap.Clone(
                                        $ocrRegion,$ocrBitmap.PixelFormat)
                                    $candidateOcrHash=Get-BitmapSha256 $ocrEvidenceBitmap
                                    if (-not (Test-NewOcrViewportHash $ocrHashes $candidateOcrHash)) { break }
                                    $ocrHashes += $candidateOcrHash
                                    $temporaryPath=Join-Path ([IO.Path]::GetTempPath()) (
                                        'wechat-ocr-' + [guid]::NewGuid().ToString('N') + '.png')
                                    $temporaryImages += $temporaryPath
                                    $ocrEvidenceBitmap.Save(
                                        $temporaryPath,[Drawing.Imaging.ImageFormat]::Png)
                                } finally {
                                    if ($ocrEvidenceBitmap) { $ocrEvidenceBitmap.Dispose() }
                                    $ocrBitmap.Dispose()
                                }
                                if ($ocrIndex -lt 1) {
                                    if (-not (& $pluginGuard)) { throw 'FOREGROUND_LOST' }
                                    [void][WechatSouyisouWin32]::SetCursorPos(
                                        $rect.Left+[int]($width*0.50),$rect.Top+[int]($height*0.72))
                                    if (-not (& $pluginGuard)) { throw 'FOREGROUND_LOST' }
                                    [void][WechatSouyisouWin32]::SendWheel((ConvertTo-MouseWheelData -480))
                                    Start-Sleep -Milliseconds 500
                                }
                            }
                            & $assertWorkBudget 120000
                            $ocrResult=& $ocr ([pscustomobject]@{image_paths=$temporaryImages})
                            $ocrText=Get-ValidatedOcrText $ocrResult $temporaryImages.Count
                            if (-not (Test-OcrEvidenceAttribution `
                                $ocrText $AssociationName $PersonName)) {
                                throw 'OCR_ATTRIBUTION_FAILED'
                            }
                            $detail=($detail + "`n`n" + $ocrText).Trim()
                        } catch {
                            if ($_.Exception.Message -in @(
                                'FOREGROUND_LOST','WECHAT_WORK_TIMEOUT'
                            )) { throw }
                            $records += [pscustomobject]@{
                                ordinal=$checked;stage='detail_copy';reason='ocr_failed'
                                text=$detail;ocr_text=$ocrText
                                text_length=$detail.Length;detail_hash=$afterHash
                                ocr_hashes=$ocrHashes
                                ocr_region='center_detail_0.26_0.08_0.74_0.95'
                            }
                            $failures++; $contentUsable=$false
                        } finally {
                            $temporaryCleanupFailed=$false
                            foreach($temporaryImage in $temporaryImages) {
                                try { Remove-Item -LiteralPath $temporaryImage -Force -ErrorAction Stop }
                                catch { $temporaryCleanupFailed=$true }
                            }
                            if ($temporaryCleanupFailed) { throw 'TEMP_CLEANUP_FAILED' }
                        }
                    }
                }
                if (-not $contentUsable) {
                    $stage='close'
                    $detailCloseInProgress=$true
                    $stage='recover'
                    $returnResult = & $returnToResultPage
                    if (-not $returnResult) { throw 'RECOVERY_FAILED' }
                    $returnedHwnd = [int64]$returnResult.hwnd
                    if ($returnResult.session_closed) {
                        $recoveryEvidenceUnavailable=$true
                        $sessionNaturallyClosed=$true
                        $detailCloseInProgress=$false
                        $detailMayBeOpen=$false
                        break
                    }
                    $pluginHwnd = [IntPtr]$returnedHwnd
                    $returnedViewport = & $newPluginViewport $returnedHwnd
                    $rect=$returnedViewport.rect; $width=$returnedViewport.width
                    $height=$returnedViewport.height; $capture=$returnedViewport.capture
                    $detailCloseInProgress=$false
                    $detailMayBeOpen=$false
                    continue
                }
                if ($seenDetailText.ContainsKey($detail)) {
                    $records += [pscustomobject]@{
                        ordinal=$checked;stage='detail_copy';reason='duplicate_detail'
                        text=$detail;ocr_text=$ocrText
                        text_length=$detail.Length;detail_hash=$afterHash;ocr_hashes=$ocrHashes
                    }
                    $stage = 'close'
                    $detailCloseInProgress=$true
                    $stage = 'recover'
                    $returnResult = & $returnToResultPage
                    if (-not $returnResult) { throw 'RECOVERY_FAILED' }
                    $returnedHwnd = [int64]$returnResult.hwnd
                    if ($returnResult.session_closed) {
                        $recoveryEvidenceUnavailable=$true
                        $sessionNaturallyClosed=$true
                        $detailCloseInProgress=$false
                        $detailMayBeOpen=$false
                        break
                    }
                    $pluginHwnd = [IntPtr]$returnedHwnd
                    $returnedViewport = & $newPluginViewport $returnedHwnd
                    $rect=$returnedViewport.rect; $width=$returnedViewport.width
                    $height=$returnedViewport.height; $capture=$returnedViewport.capture
                    $detailCloseInProgress=$false
                    $detailMayBeOpen=$false
                    continue
                }
                $seenDetailText[$detail]=$true
                $consecutiveFailures=0
                # 详情既无手机也无座机 pattern 就不走大模型；无手机但有座机且已
                # 持有列表座机命中时，再判也只能得到重复座机，直接跳过省一次 LLM。
                # 其余情况（无手机但有座机、尚未持有座机命中）进入 LLM 判定。
                $detailMobileCount = @(Get-MobileCandidates $detail).Count
                $detailLandlineCount = @(Get-LandlineCandidates $detail).Count
                $skipReason = $null
                if ($detailMobileCount -eq 0) {
                    if ($detailLandlineCount -eq 0) {
                        $skipReason = 'no_mobile_pattern'
                    } elseif ($landlineJudge) {
                        $skipReason = 'no_mobile_pattern_landline_held'
                    }
                }
                if ($skipReason) {
                    $records += [pscustomobject]@{
                        ordinal=$checked; stage='detail_judge'; reason=$skipReason
                        text_length=$detail.Length; detail_hash=$afterHash
                        text=$detail
                    }
                    $stage='close'; $detailCloseInProgress=$true; $stage='recover'
                    $returnResult = & $returnToResultPage
                    if (-not $returnResult) { throw 'RECOVERY_FAILED' }
                    $returnedHwnd = [int64]$returnResult.hwnd
                    if ($returnResult.session_closed) {
                        $recoveryEvidenceUnavailable=$true; $sessionNaturallyClosed=$true
                        $detailCloseInProgress=$false; $detailMayBeOpen=$false
                        break
                    }
                    $pluginHwnd = [IntPtr]$returnedHwnd
                    $returnedViewport = & $newPluginViewport $returnedHwnd
                    $rect=$returnedViewport.rect; $width=$returnedViewport.width
                    $height=$returnedViewport.height; $capture=$returnedViewport.capture
                    $detailCloseInProgress=$false; $detailMayBeOpen=$false
                    continue
                }
                $stage = 'detail_judge'
                if ($judge) { & $assertWorkBudget 120000 } else { & $assertWorkBudget }
                $judgeResult=Invoke-EvidenceJudge $detail $AssociationName $PersonName $judge
                if ($judgeResult.token_usage) { $llmUsages += $judgeResult.token_usage }
                $records += [pscustomobject]@{
                    ordinal=$checked;stage='detail_judge';reason='checked'
                    text_length=$detail.Length;detail_hash=$afterHash
                    text=$detail;matched=[bool]$judgeResult.matched
                    ocr_text=$ocrText;ocr_hashes=$ocrHashes
                    ocr_region=if($ocrHashes.Count){'center_detail_0.26_0.08_0.74_0.95'}else{$null}
                }
                $stage = 'close'
                $detailCloseInProgress=$true
                $stage = 'recover'
                $returnResult = & $returnToResultPage
                if (-not $returnResult) { throw 'RECOVERY_FAILED' }
                $returnedHwnd = [int64]$returnResult.hwnd
                if ($returnResult.session_closed) {
                    $recoveryEvidenceUnavailable=$true
                    $sessionNaturallyClosed=$true
                    $detailCloseInProgress=$false
                    $detailMayBeOpen=$false
                    break
                }
                $pluginHwnd = [IntPtr]$returnedHwnd
                $returnedViewport = & $newPluginViewport $returnedHwnd
                $rect=$returnedViewport.rect; $width=$returnedViewport.width
                $height=$returnedViewport.height; $capture=$returnedViewport.capture
                $detailCloseInProgress=$false
                $detailMayBeOpen=$false
                if ($judgeResult.inconclusive) { $failures++; continue }
                if ($judgeResult.matched) {
                    if ([string]$judgeResult.phone_type -eq 'landline') {
                        # 命中座机只记为备选（保留首个），继续看下一条详情找手机。
                        if (-not $landlineJudge) { $landlineJudge = $judgeResult }
                    } else {
                        $foundJudge=$judgeResult; break
                    }
                }
            }
            if (
                $foundJudge -or $sessionNaturallyClosed -or
                $checked -ge $Limit -or $consecutiveFailures -ge 2
            ) { break }
            if (-not $newCount) {
                $records += New-WeixinUiaCandidateExhaustionRecord $checked
                break
            }
            $stage = 'scroll'
            if (-not (& $pluginGuard) -and -not [bool](& $restorePluginForeground)) { throw 'FOREGROUND_LOST' }
            $scrollX=$rect.Left+[int]($width*0.38); $scrollY=$rect.Top+[int]($height*0.72)
            [void][WechatSouyisouWin32]::SetCursorPos($scrollX,$scrollY)
            # 滚轮前核对：光标在预期位置、该位置最上层窗口属于当前插件窗口、插件仍在前台。
            $scrollTargetGuard = {
                $cursor = New-Object WechatSouyisouWin32+POINT
                if (
                    -not [WechatSouyisouWin32]::GetCursorPos([ref]$cursor) -or
                    $cursor.X -ne $scrollX -or $cursor.Y -ne $scrollY
                ) { return $false }
                $hitRoot = [WechatSouyisouWin32]::GetAncestor([WechatSouyisouWin32]::WindowFromPoint($cursor),2)
                return ($hitRoot -eq $pluginHwnd) -and [bool](& $pluginGuard)
            }
            if (-not [bool](& $scrollTargetGuard)) {
                # 落点被其他窗口遮挡等：不能安全滚动，按有界枚举结束处理。
                $records += [pscustomobject]@{stage='scroll';reason='scroll_target_unverified';text_length=0}
                break
            }
            if (-not [WechatSouyisouWin32]::SendWheel((ConvertTo-MouseWheelData -360))) { throw 'SCROLL_DELIVERY_INCOMPLETE' }
            Start-Sleep -Milliseconds 700
            $scrolls++
        }
        # 最终汇总：手机命中优先；全程只有座机命中时以座机作为结果。
        $effectiveJudge = if ($foundJudge) { $foundJudge } else { $landlineJudge }
        $status=Get-WeixinCollectStatus `
            $effectiveJudge $recoveryEvidenceUnavailable $checked $Limit $failures
        $detailArtifact=Protect-EvidenceArtifact $ArtifactDirectory @{
            kind='collect_result';status=$status;checked=$checked;failures=$failures
            source=Get-WeixinFoundResultSource $foundJudge $landlineJudge $landlineFromList
            list_artifact_id=$artifact.artifact_id
            records=$records
            list_judge_status=if ($listJudgeStatus){$listJudgeStatus}else{$null}
            list_judge_reason_code=if ($listJudgeReasonCode){$listJudgeReasonCode}else{$null}
            llm_usages=$llmUsages
            found_result=if($effectiveJudge){$effectiveJudge}else{$null}
            captured_at=[DateTimeOffset]::Now.ToString('o')
        }
        $stage = 'cleanup'
        $sessionCleanupAttempted = $true
        $cleanupResult = Complete-WeixinPluginSession `
            ([ref]$sessionCleanupCompleted) $cleanupSession
        Add-Content -Path "$env:TEMP\wechat_diag.log" -Value "[$([DateTimeOffset]::Now.ToString('HH:mm:ss'))] collect done: status=$status checked=$checked failures=$failures list_judge=$listJudgeStatus list_reason=$listJudgeReasonCode phone_type=$(if($effectiveJudge){[string]$effectiveJudge.phone_type}else{'none'}) person=$PersonName assoc=$AssociationName"
        Write-Result (@{
            ok=$true;executed=$true;status=$status;checked=$checked;failures=$failures
            artifact_ref=$detailArtifact.artifact_ref
            session_closed=[bool]$cleanupResult.session_closed
        } + $diagnosticsOutput)
    } finally {
        # search/collect 的严格终态只关闭完整插件 HWND。详情状态仅供诊断，
        # 不能用快捷键猜测插件内部层级，否则可能误关后台网页标签。
        $sessionCleanupFailure = $null
        try {
            if (
                $requiresSessionCleanup -and
                -not $sessionCleanupCompleted -and
                -not $sessionCleanupAttempted
            ) {
                $stageBeforeCleanup = $stage
                $stage = 'cleanup'
                $sessionCleanupAttempted = $true
                if (-not $cleanupSession) { throw 'SESSION_CLEANUP_FAILED' }
                [void](Complete-WeixinPluginSession `
                    ([ref]$sessionCleanupCompleted) $cleanupSession)
                # 清理成功时保留原业务失败阶段；只有清理自身失败才对外报告 cleanup。
                $stage = $stageBeforeCleanup
            }
        } catch { $sessionCleanupFailure = $_ }
        if ($clipboardCaptured) {
            # 尽力恢复，失败不影响已得出的业务结果。
            [void](Restore-WeixinOriginalClipboard $originalClipboard `
                { [Windows.Forms.Clipboard]::Clear() } `
                { param($data) [Windows.Forms.Clipboard]::SetDataObject($data,$true) })
        }
        if ($mutex) { try { $mutex.ReleaseMutex() } catch {}; $mutex.Dispose() }
        if ($sessionCleanupFailure) {
            $stage = 'cleanup'
            if ($sessionCleanupFailure.Exception.Message -match '^[A-Z][A-Z0-9_]+$') {
                throw $sessionCleanupFailure
            }
            throw 'SESSION_CLEANUP_FAILED'
        }
    }
} catch {
    $code = if ($_.Exception.Message -match '^[A-Z][A-Z0-9_]+$') { $_.Exception.Message } else { 'RPA_FAILED' }
    $failureArtifactRef = $null
    if ($Execute) {
        try {
            $foregroundContext = $null
            if ('WechatSouyisouWin32' -as [type]) {
                $failureHwnd = [WechatSouyisouWin32]::GetForegroundWindow()
                if ($failureHwnd -ne [IntPtr]::Zero) {
                    $failurePid = [uint32]0
                    [void][WechatSouyisouWin32]::GetWindowThreadProcessId($failureHwnd,[ref]$failurePid)
                    $failureClass = New-Object Text.StringBuilder 256
                    [void][WechatSouyisouWin32]::GetClassName($failureHwnd,$failureClass,$failureClass.Capacity)
                    $failureProcessName = $null
                    try {
                        $failureProcessName = [IO.Path]::GetFileName(
                            (Get-Process -Id $failurePid -ErrorAction Stop).Path)
                    } catch {}
                    $foregroundContext = [pscustomobject]@{
                        hwnd=$failureHwnd.ToInt64(); process_basename=$failureProcessName
                        class_name=$failureClass.ToString()
                    }
                }
            }
            $failureArtifact = Protect-EvidenceArtifact $ArtifactDirectory @{
                kind='failure'; error_code=$code; stage=$stage
                cleanup_error_code=if ($stage -eq 'cleanup') {$code}else{$null}
                detail_may_be_open=[bool]$detailMayBeOpen
                input_verified=[bool]$inputVerified
                readback_matched=[bool]$inputDiagnostics.readback_matched
                foreground=$foregroundContext
                result_artifact_id=if ($detailArtifact) {
                    $detailArtifact.artifact_id
                } elseif ($artifact) {
                    $artifact.artifact_id
                } else { $null }
                list_judge_status=if ($listJudgeStatus){$listJudgeStatus}else{$null}
                list_judge_reason_code=if ($listJudgeReasonCode){$listJudgeReasonCode}else{$null}
                llm_usages=if ($llmUsages){$llmUsages}else{@()}
                viewport_hash=if ($viewportHash){[string]$viewportHash}else{$null}
                window_geometry=if ($width -and $height){
                    [pscustomobject]@{width=[int]$width;height=[int]$height}
                }else{$null}
                content_region=if ($contentRegion){$contentRegion}else{$null}
                open_diagnostics=$openDiagnostics
                input_diagnostics=$inputDiagnostics
                copy_summary=$copySummary
                click_diagnostics=if ($clickDiagnostics -and $clickDiagnostics.Count){
                    @($clickDiagnostics)
                }else{$null}
                # 失败进度只保留脱敏摘要（阶段/原因/长度/哈希），不带正文；
                # $records 未定义（早期失败）按空集合处理。窗口会话只记句柄与
                # 计数，定位「列表/详情在哪个 hwnd、关没关掉」。
                records=if ($records) {
                    @(ConvertTo-SafeDiagnosticRecords $records)
                } else { @() }
                window_session=@{
                    list_hwnd=if ($windowSession) {[int64]$windowSession.ListHwnd}else{[int64]0}
                    current_hwnd=if ($windowSession) {[int64]$windowSession.CurrentHwnd}else{[int64]0}
                    owned_plugin_hwnds=if ($windowSession) {
                        @($windowSession.OwnedPluginHwnds | ForEach-Object {[int64]$_})
                    } else { @() }
                    list_is_window=if ($windowSession -and [int64]$windowSession.ListHwnd -ne 0) {
                        [bool]([WechatSouyisouWin32]::IsWindow([IntPtr][int64]$windowSession.ListHwnd))
                    } else { $false }
                }
                captured_at=[DateTimeOffset]::Now.ToString('o')
            }
            $failureArtifactRef = $failureArtifact.artifact_ref
        } catch {}
    }
    $resultStatus = if ($detailArtifact -and $detailArtifact.status) {
        [string]$detailArtifact.status
    } else { $null }
    Fail $code $_.Exception.Message $failureArtifactRef $stage $resultStatus
}
