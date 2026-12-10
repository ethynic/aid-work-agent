# p1-chat-search-group probe — Win32/UIA 底座
# 代码一次性复制自 clients/association-client-cli/scripts/wechat-souyisou*.ps1 中已验证实现，
# 在 weixin-cli 内独立维护（设计文档 §2.1）。禁止反向 import 协会客户端文件。

$script:WeixinExpectedPathSuffix = 'Weixin.exe'
$script:WeixinTitle = [string]([char]0x5FAE) + [char]0x4FE1  # "微信"

function Initialize-WeixinProbeWin32 {
    [void](Add-Type -AssemblyName System.Windows.Forms)
    [void](Add-Type -AssemblyName System.Drawing)
    [void](Add-Type -AssemblyName UIAutomationClient)
    [void](Add-Type -AssemblyName UIAutomationTypes)
    [void](Add-Type -AssemblyName WindowsBase)
    if ('WeixinProbeWin32' -as [type]) { return }
    [void](Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class WeixinProbeWin32 {
 public delegate bool EnumWindowsProc(IntPtr h, IntPtr p);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr p);
 [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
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
 [DllImport("user32.dll")] public static extern void keybd_event(byte k,byte s,uint f,IntPtr e);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h,out RECT r);
 [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
 [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
 [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h,uint flags);
 [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vk);
 [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
 [DllImport("user32.dll")] public static extern IntPtr GetClipboardOwner();
 [DllImport("user32.dll")] private static extern bool OpenClipboard(IntPtr owner);
 [DllImport("user32.dll")] private static extern bool CloseClipboard();
 [DllImport("user32.dll")] private static extern bool EmptyClipboard();
 [DllImport("user32.dll")] private static extern IntPtr SetClipboardData(uint format, IntPtr memory);
 [DllImport("user32.dll", CharSet=CharSet.Unicode)] private static extern uint RegisterClipboardFormat(string format);
 [DllImport("user32.dll", CharSet=CharSet.Unicode)]
 private static extern IntPtr CreateWindowEx(uint exStyle, string className, string windowName, uint style,
    int x, int y, int width, int height, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr parameter);
 [DllImport("user32.dll")] private static extern bool DestroyWindow(IntPtr hwnd);
 [DllImport("kernel32.dll")] private static extern IntPtr GlobalAlloc(uint flags, UIntPtr bytes);
 [DllImport("kernel32.dll")] private static extern IntPtr GlobalLock(IntPtr memory);
 [DllImport("kernel32.dll")] private static extern bool GlobalUnlock(IntPtr memory);
 [DllImport("kernel32.dll")] private static extern IntPtr GlobalFree(IntPtr memory);
 [DllImport("user32.dll")] public static extern void mouse_event(uint f,uint x,uint y,uint d,IntPtr e);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern bool PostMessage(IntPtr h,uint m,IntPtr w,IntPtr l);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern bool SetProp(IntPtr h,string name,IntPtr value);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr GetProp(IntPtr h,string name);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern IntPtr RemoveProp(IntPtr h,string name);
 [DllImport("user32.dll")] public static extern bool ScreenToClient(IntPtr h,ref POINT p);
 [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h,IntPtr dc,uint f);
 [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr c);
 [DllImport("user32.dll")] public static extern IntPtr GetThreadDpiAwarenessContext();
 [DllImport("user32.dll")] public static extern bool AreDpiAwarenessContextsEqual(IntPtr a,IntPtr b);
 [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
 [DllImport("user32.dll",SetLastError=true)] public static extern IntPtr SendMessageTimeout(IntPtr h,uint m,UIntPtr w,IntPtr l,uint f,uint t,out UIntPtr r);
 // SendInput：系统鼠标输入和不依赖 IME/键盘布局的 Unicode 按键输入
 [DllImport("user32.dll",SetLastError=true)] public static extern uint SendInput(uint n, INPUT[] p, int cb);
 public struct RECT { public int Left,Top,Right,Bottom; }
 public struct POINT { public int X, Y; }
 [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTUNION u; }
 [StructLayout(LayoutKind.Explicit)] public struct INPUTUNION { [FieldOffset(0)] public KEYBDINPUT ki; [FieldOffset(0)] public MOUSEINPUT mi; }
 [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
 [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
 public static uint SendLeftClick() {
    var events = new INPUT[2];
    events[0].u.mi.dwFlags = 0x0002; // MOUSEEVENTF_LEFTDOWN
    events[1].u.mi.dwFlags = 0x0004; // MOUSEEVENTF_LEFTUP
    int size = Marshal.SizeOf(typeof(INPUT));
    uint sent = SendInput(2, events, size);
    if (sent == 1) SendInput(1, new[] { events[1] }, size);
    return sent;
 }
 // KEYEVENTF_UNICODE 事件必须由 C# 构造：INPUT/INPUTUNION/KEYBDINPUT 都是 struct，
 // PowerShell 对嵌套字段（$ev.u.ki.*）的赋值只改副本，发出的是全零事件。
 public static INPUT UnicodeKey(ushort scan, bool keyUp) {
    var ev = new INPUT();
    ev.type = 1; // INPUT_KEYBOARD
    ev.u.ki.wVk = 0;
    ev.u.ki.wScan = scan;
    ev.u.ki.dwFlags = 0x0004 | (keyUp ? 0x0002u : 0u); // KEYEVENTF_UNICODE [| KEYEVENTF_KEYUP]
    ev.u.ki.time = 0;
    ev.u.ki.dwExtraInfo = IntPtr.Zero;
    return ev;
 }
 private static INPUT VirtualKey(ushort vk, bool keyUp) {
    var ev = new INPUT();
    ev.type = 1;
    ev.u.ki.wVk = vk;
    ev.u.ki.dwFlags = keyUp ? 0x0002u : 0u;
    return ev;
 }
 public static INPUT[] PasteKeys() {
    return new[] { VirtualKey(0xA2, false), VirtualKey(0x56, false), VirtualKey(0x56, true), VirtualKey(0xA2, true) };
 }
 public static uint SendCtrlPaste(IntPtr target) {
    var events = PasteKeys();
    int size = Marshal.SizeOf(typeof(INPUT));
    if (GetForegroundWindow() != target) return 0;
    uint sent = SendInput((uint)events.Length, events, size);
    // 部分投递时补发已经按下的键的释放事件。
    if (sent == 2) SendInput(2, new[] { events[2], events[3] }, size);
    if (sent == 1 || sent == 3) SendInput(1, new[] { events[3] }, size);
    return sent;
 }
 public sealed class ClipboardSource {
    public readonly uint Sequence;
    public readonly IntPtr Owner;
    public ClipboardSource(uint sequence, IntPtr owner) {
        Sequence = sequence;
        Owner = owner;
    }
 }
 private static IntPtr AllocateClipboardBytes(byte[] data) {
    const uint GMEM_MOVEABLE = 0x0002;
    IntPtr memory = GlobalAlloc(GMEM_MOVEABLE, (UIntPtr)data.Length);
    if (memory == IntPtr.Zero) return IntPtr.Zero;
    IntPtr pointer = GlobalLock(memory);
    if (pointer == IntPtr.Zero) {
        GlobalFree(memory);
        return IntPtr.Zero;
    }
    Marshal.Copy(data, 0, pointer, data.Length);
    GlobalUnlock(memory);
    return memory;
 }
 public static ClipboardSource WritePrivateClipboardText(string text) {
    const uint CF_UNICODETEXT = 13;
    var messageOnly = new IntPtr(-3); // HWND_MESSAGE
    uint privacyFormat = RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing");
    if (privacyFormat == 0) return null;
    IntPtr owner = CreateWindowEx(0, "STATIC", null, 0, 0, 0, 0, 0, messageOnly,
        IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
    if (owner == IntPtr.Zero) return null;

    IntPtr privacy = IntPtr.Zero;
    IntPtr unicode = IntPtr.Zero;
    bool keepOwner = false;
    try {
        privacy = AllocateClipboardBytes(new byte[] { 1 });
        unicode = AllocateClipboardBytes(System.Text.Encoding.Unicode.GetBytes(text + "\0"));
        if (privacy == IntPtr.Zero || unicode == IntPtr.Zero || !OpenClipboard(owner)) return null;
        try {
            if (!EmptyClipboard()) return null;
            // Publish the exclusion marker before the text while the clipboard is locked.
            if (SetClipboardData(privacyFormat, privacy) == IntPtr.Zero) return null;
            privacy = IntPtr.Zero;
            if (SetClipboardData(CF_UNICODETEXT, unicode) == IntPtr.Zero) {
                EmptyClipboard();
                return null;
            }
            unicode = IntPtr.Zero;
        } finally {
            CloseClipboard();
        }
        // Closing the clipboard can synthesize implicit formats and advance the sequence.
        // Keep the HWND created for this write even if another owner already displaced it.
        var source = new ClipboardSource(GetClipboardSequenceNumber(), owner);
        keepOwner = true;
        return source;
    } finally {
        if (privacy != IntPtr.Zero) GlobalFree(privacy);
        if (unicode != IntPtr.Zero) GlobalFree(unicode);
        if (!keepOwner) DestroyWindow(owner);
    }
 }
 // Return 1 if cleared, 0 if displaced and -1 if the caller should retry.
 public static int TryClearPrivateClipboard(ClipboardSource source) {
    if (!OpenClipboard(source.Owner)) return -1;
    try {
        if (GetClipboardOwner() != source.Owner || GetClipboardSequenceNumber() != source.Sequence) return 0;
        return EmptyClipboard() ? 1 : -1;
    } finally {
        CloseClipboard();
    }
 }
 public static void DestroyClipboardOwner(ClipboardSource source) {
    DestroyWindow(source.Owner);
 }
 public static uint SendUnicodeChar(ushort scan) {
    var events = new[] { UnicodeKey(scan, false), UnicodeKey(scan, true) };
    return SendInput(2, events, Marshal.SizeOf(typeof(INPUT)));
 }
}
"@)
}

function Set-WeixinProbeDpiContext {
    # UIA BoundingRectangle 与物理坐标一致性：Per-Monitor V2（-4）
    $perMonitorV2 = [IntPtr](-4)
    $previous = [WeixinProbeWin32]::SetThreadDpiAwarenessContext($perMonitorV2)
    if ($previous -eq [IntPtr]::Zero -or
        -not [WeixinProbeWin32]::AreDpiAwarenessContextsEqual(
            [WeixinProbeWin32]::GetThreadDpiAwarenessContext(), $perMonitorV2)) {
        throw 'DPI_AWARENESS_FAILED'
    }
}

function Test-WeixinExecutablePath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    return $Path.Replace('/', '\').Trim().EndsWith(
        "\$script:WeixinExpectedPathSuffix", [StringComparison]::OrdinalIgnoreCase)
}

function Get-VisibleWindowList {
    param([switch]$IncludeHidden, [uint32[]]$ProcessIds = @())
    $list = New-Object Collections.Generic.List[object]
    $processes = @{}
    [WeixinProbeWin32]::EnumWindows({
        param($h, $unused)
        $visible = [WeixinProbeWin32]::IsWindowVisible($h)
        if ($visible -or $IncludeHidden) {
            $windowProcessId = [uint32]0
            [void][WeixinProbeWin32]::GetWindowThreadProcessId($h, [ref]$windowProcessId)
            if ($ProcessIds.Count -gt 0 -and $ProcessIds -notcontains $windowProcessId) { return $true }
            try {
                if (-not $processes.ContainsKey($windowProcessId)) {
                    $processes[$windowProcessId] = Get-Process -Id $windowProcessId -ErrorAction Stop
                }
                $p = $processes[$windowProcessId]
                $list.Add([pscustomobject]@{
                    Hwnd = $h.ToInt64(); MainWindowHwnd = $p.MainWindowHandle.ToInt64()
                    Visible = $visible; ProcessPath = $p.Path
                })
            } catch {}
        }
        return $true
    }, [IntPtr]::Zero) | Out-Null
    $list.ToArray()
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

function Get-WindowIdentityByHwnd([int64]$Hwnd) {
    if (-not [WeixinProbeWin32]::IsWindow([IntPtr]$Hwnd)) { return $null }
    $currentPid = [uint32]0
    [void][WeixinProbeWin32]::GetWindowThreadProcessId([IntPtr]$Hwnd, [ref]$currentPid)
    try { $currentProcess = Get-Process -Id $currentPid -ErrorAction Stop } catch { return $null }
    $currentClass = New-Object Text.StringBuilder 256
    $currentTitle = New-Object Text.StringBuilder 256
    [void][WeixinProbeWin32]::GetClassName([IntPtr]$Hwnd, $currentClass, $currentClass.Capacity)
    [void][WeixinProbeWin32]::GetWindowText([IntPtr]$Hwnd, $currentTitle, $currentTitle.Capacity)
    [pscustomobject]@{
        Hwnd = $Hwnd; ProcessPath = $currentProcess.Path
        ProcessId = [uint32]$currentPid
        ClassName = $currentClass.ToString(); Title = $currentTitle.ToString()
    }
}

function Test-WeixinMainIdentity {
    param([AllowNull()][object]$Identity, [int64]$MainHwnd)
    return $null -ne $Identity -and
        [int64]$Identity.Hwnd -eq $MainHwnd -and
        (Test-WeixinExecutablePath ([string]$Identity.ProcessPath)) -and
        [string]$Identity.ClassName -eq 'Qt51514QWindowIcon' -and
        [string]$Identity.Title -eq $script:WeixinTitle
}

function Invoke-WeixinActivation {
    param([int64]$Hwnd, [switch]$PreservePlacement)
    if (-not $PreservePlacement -or [WeixinProbeWin32]::IsIconic([IntPtr]$Hwnd)) {
        [void][WeixinProbeWin32]::ShowWindow([IntPtr]$Hwnd, 9)
    }
    for ($attempt = 0; $attempt -lt 3; $attempt++) {
        $attached = @()
        $current = [uint32][WeixinProbeWin32]::GetCurrentThreadId()
        $targetPid = [uint32]0
        $target = [WeixinProbeWin32]::GetWindowThreadProcessId([IntPtr]$Hwnd, [ref]$targetPid)
        $foregroundHwnd = [WeixinProbeWin32]::GetForegroundWindow()
        $foregroundPid = [uint32]0
        $foreground = if ($foregroundHwnd -ne [IntPtr]::Zero) {
            [WeixinProbeWin32]::GetWindowThreadProcessId($foregroundHwnd, [ref]$foregroundPid)
        } else { 0 }
        try {
            foreach ($thread in @($foreground, $target)) {
                if ($thread -and $thread -ne $current -and $attached -notcontains $thread -and
                    [WeixinProbeWin32]::AttachThreadInput($current, $thread, $true)) { $attached += $thread }
            }
            [void][WeixinProbeWin32]::BringWindowToTop([IntPtr]$Hwnd)
            [void][WeixinProbeWin32]::SetActiveWindow([IntPtr]$Hwnd)
            [void][WeixinProbeWin32]::SetForegroundWindow([IntPtr]$Hwnd)
        } finally {
            [array]::Reverse($attached)
            foreach ($thread in $attached) { [void][WeixinProbeWin32]::AttachThreadInput($current, $thread, $false) }
        }
        Start-Sleep -Milliseconds 150
        if ([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $Hwnd) { return $true }
    }
    return $false
}

function Test-WeixinForeground([int64]$Handle) {
    # 前台守卫：当前系统前台窗口是否为目标窗口。流程内的前台判断统一走这里（便于打桩测试）。
    return [WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $Handle
}

# 组合键虚拟键表（共享助手）。键表曾缺 C，CTRL+C 实发 vk=0x00（2026-12-04 接收夹具证实）。
$script:WeixinKeyChordVks = @{ CTRL = 0x11; ALT = 0x12; F = 0x46; V = 0x56; A = 0x41; C = 0x43; DEL = 0x2E; ESC = 0x1B; ENTER = 0x0D; DOWN = 0x28 }

function Send-WeixinKeyChord {
    # 安全组合键：按下前查前台守卫，异常路径逐键 KeyUp
    param([Parameter(Mandatory)][string[]]$Keys, [Parameter(Mandatory)][scriptblock]$ForegroundGuard)
    $failure = $null
    $pressedKeys = @()
    try {
        if (-not (& $ForegroundGuard)) { Throw-DriverError 'FOREGROUND_LOST' '微信组合键发送前前台已不是目标窗口' }
        foreach ($key in $Keys) {
            $pressedKeys += $key
            [WeixinProbeWin32]::keybd_event($script:WeixinKeyChordVks[$key], 0, 0, [IntPtr]::Zero)
        }
        Start-Sleep -Milliseconds 40
    } catch { $failure = $_ } finally {
        for ($i = $pressedKeys.Count - 1; $i -ge 0; $i--) {
            [WeixinProbeWin32]::keybd_event($script:WeixinKeyChordVks[$pressedKeys[$i]], 0, 2, [IntPtr]::Zero)
        }
    }
    if ($failure) { throw $failure }
}

function Send-WeixinUnicodeChar {
    # 逐字输入单个 Unicode 字符（KEYEVENTF_UNICODE，不经过 IME），事件由 C# 构造，
    # 返回 SendInput 接收的事件数。搜索词输入的后备路径（首选 ValuePattern.SetValue，
    # 见 Set-WeixinNativeSearchText）。2026-12-04 真机实测（微信 4.2.1.10，本机常驻
    # 微信输入法）：14 个合成字符串里 5 个被环境改写（长度不变、内容不同，模式是
    # 「某个字符变成它前面的字符」，机制未确定）；纯 ASCII、纯汉字、emoji、20 字长文
    # 在另一次运行中逐字一致。全文回读把改写全部拦下，因此只能当后备。
    # 教训：旧版在本函数内对 INPUT 结构体嵌套字段赋值（$down.u.ki.*），PowerShell 对
    # struct 的这类赋值只改副本，实际发出全零事件，字符从未落地——由此得出过
    # 「微信 4.x 搜索框不接收 Unicode 按键」的错误结论。
    param([Parameter(Mandatory)][char]$Char, [Parameter(Mandatory)][scriptblock]$ForegroundGuard)
    if (-not (& $ForegroundGuard)) { Throw-DriverError 'FOREGROUND_LOST' '微信字符输入前前台已不是目标窗口' }
    $sent = [WeixinProbeWin32]::SendUnicodeChar([uint16][int]$Char)
    if ($sent -ne 2) { Throw-DriverError 'UI_CHANGED' ('微信 Unicode 字符投递不完整：SendInput 接收 ' + $sent + '/2 个事件') }
    return $sent
}

function Get-ClipboardTextSafe {
    # 仅保存/恢复文本类剪贴板内容；非文本（图片/文件）不碰
    try {
        if ([Windows.Forms.Clipboard]::ContainsText()) {
            return [Windows.Forms.Clipboard]::GetText()
        }
    } catch {}
    return $null
}

function Set-ClipboardTextRetry {
    param([Parameter(Mandatory)][string]$Text)
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        try {
            [Windows.Forms.Clipboard]::SetText($Text)
            return
        } catch {
            Start-Sleep -Milliseconds 80
        }
    }
    throw 'CLIPBOARD_SET_FAILED'
}

function Send-WeixinPostMessageClick {
    # 光标无关的点击：ScreenToClient 换算后直接 PostMessage 投递 WM_MOUSEMOVE/LBUTTONDOWN/UP。
    # 2026-08-26 真机实测结论：RDP 会话中客户端指针位置是权威值，脚本 SetCursorPos 移动
    # 会话光标后 ~50ms 内会被 RDP 拉回客户端停放位置，SetCursorPos+mouse_event 的 down/up
    # 会被拆到不同窗口（点击落空、误点其他窗口、前台被抢）。PostMessage 不经过系统光标，
    # 免疫该问题，且不要求目标窗口在前台。已在微信 4.x 会话列表点击进会话、输入框聚焦
    # 上验证有效。RDP/远程会话下优先用本函数，不要用 SetCursorPos+mouse_event。
    param(
        [Parameter(Mandatory)][int64]$Hwnd,
        [Parameter(Mandatory)][int]$ScreenX,   # 物理屏幕坐标（Per-Monitor V2 下与截图像素一致）
        [Parameter(Mandatory)][int]$ScreenY
    )
    $pt = New-Object WeixinProbeWin32+POINT
    $pt.X = $ScreenX; $pt.Y = $ScreenY
    if (-not [WeixinProbeWin32]::ScreenToClient([IntPtr]$Hwnd, [ref]$pt)) { throw 'SCREEN_TO_CLIENT_FAILED' }
    $lp = [IntPtr](($pt.Y -shl 16) -bor ($pt.X -band 0xFFFF))
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0200, [IntPtr]::Zero, $lp)  # WM_MOUSEMOVE
    Start-Sleep -Milliseconds 60
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0201, [IntPtr]1, $lp)       # WM_LBUTTONDOWN (MK_LBUTTON)
    Start-Sleep -Milliseconds 60
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0202, [IntPtr]::Zero, $lp)  # WM_LBUTTONUP
}

function Get-WeixinWindowSnapshot {
    # 窗口截图：优先 PrintWindow(PW_RENDERFULLCONTENT=2)，窗口被遮挡/不在前台也能
    # 从窗口绘制缓存出图（2026-08-26 实测微信 4.x 支持，遮挡 90% 仍完整清晰）；
    # 失败或产出全黑（部分 GPU 渲染窗口的已知问题）时回退 CopyFromScreen（要求可见）。
    # 图像与窗口 rect 同尺寸同原点，坐标换算与 CopyFromScreen 一致。
    # 返回 @(left, top, width, height, usedPrintWindow)。
    param(
        [Parameter(Mandatory)][int64]$Hwnd,
        [string]$Path,
        [Drawing.Rectangle]$Crop = [Drawing.Rectangle]::Empty
    )
    $rect = New-Object WeixinProbeWin32+RECT
    if (-not [WeixinProbeWin32]::GetWindowRect([IntPtr]$Hwnd, [ref]$rect)) { throw 'WINDOW_RECT_FAILED' }
    $w = $rect.Right - $rect.Left; $h = $rect.Bottom - $rect.Top
    $bmp = New-Object Drawing.Bitmap $w, $h
    $g = [Drawing.Graphics]::FromImage($bmp)
    $printed = $false
    try {
        try {
            $hdc = $g.GetHdc()
            try { $printed = [WeixinProbeWin32]::PrintWindow([IntPtr]$Hwnd, $hdc, 2) }
            finally { $g.ReleaseHdc($hdc) }
            if ($printed) {
                $black = 0; $total = 0
                foreach ($py in @([int]($h * 0.3), [int]($h * 0.5), [int]($h * 0.7))) {
                    foreach ($px in @([int]($w * 0.3), [int]($w * 0.5), [int]($w * 0.7))) {
                        $total++
                        $c = $bmp.GetPixel($px, $py)
                        if ($c.R -lt 10 -and $c.G -lt 10 -and $c.B -lt 10) { $black++ }
                    }
                }
                if ($black -eq $total) { $printed = $false }
            }
        } catch { $printed = $false }
        if ($Path) {
            if (-not $printed) {
                $g.CopyFromScreen($rect.Left, $rect.Top, 0, 0, (New-Object Drawing.Size $w, $h))
            }
            $bmp.Save($Path, [Drawing.Imaging.ImageFormat]::Png)
            return @($rect.Left, $rect.Top, $w, $h, $printed)
        }
        # In-memory capture never copies surrounding desktop pixels into a model request.
        if (-not $printed) { throw 'WINDOW_CAPTURE_FAILED' }
        $bounds = New-Object Drawing.Rectangle 0, 0, $w, $h
        if (-not $Crop.IsEmpty) { $bounds = [Drawing.Rectangle]::Intersect($bounds, $Crop) }
        if ($bounds.Width -le 0 -or $bounds.Height -le 0) { throw 'WINDOW_CAPTURE_EMPTY' }
        $image = $bmp.Clone($bounds, $bmp.PixelFormat)
        $stream = New-Object IO.MemoryStream
        try {
            $image.Save($stream, [Drawing.Imaging.ImageFormat]::Png)
            return [pscustomobject]@{
                Image = $stream.ToArray(); Bounds = $bounds; WindowRect = $rect
            }
        } finally {
            $stream.Dispose()
            $image.Dispose()
        }
    } finally {
        $g.Dispose()
        $bmp.Dispose()
    }
}

# 认可的搜索结果面板 UIA 类名。会话列表右键菜单等微信工具窗口的窗口类名同为
# Qt51514QWindowToolSaveBits，只看窗口类名会把菜单当成搜索面板（2026-12-04 真机复核：
# 搜索结果窗口的 UIA 类名是 mmui::SearchContentPopover）。候选搜索结果面板的 UIA 类名
# 尚未单独真机复核，确认后加入本表。
$script:WeixinSearchPanelClasses = @('mmui::SearchContentPopover')

function Test-WeixinSearchContentPopover([int64]$Hwnd) {
    # 该窗口的 UIA 类名是否属于搜索面板；取不到元素或异常时返回 $false。
    try {
        $element = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Hwnd)
        if ($null -eq $element) { return $false }
        return ([string]$element.Current.ClassName) -cin $script:WeixinSearchPanelClasses
    } catch { return $false }
}

function Get-WeixinSearchOverlayHwnd {
    # Ctrl+F 搜索结果面板是独立顶层窗口（Qt51514QWindowToolSaveBits），结果项在它上面，
    # PostMessage 点击必须投递给该窗口；投给主窗口会被当作"点击面板外"而关闭面板。
    # 还要求窗口的 UIA 类名属于搜索面板（排除右键菜单等同类名工具窗口）。
    # 返回 [int64] hwnd，未找到返回 0。
    foreach ($w in @(Get-VisibleWindowList)) {
        $id = Get-WindowIdentityByHwnd ([int64]$w.Hwnd)
        if ($null -ne $id -and [string]$id.ClassName -eq 'Qt51514QWindowToolSaveBits' -and
            (Test-WeixinExecutablePath ([string]$id.ProcessPath)) -and
            (Test-WeixinSearchContentPopover ([int64]$id.Hwnd))) {
            return [int64]$id.Hwnd
        }
    }
    return [int64]0
}

function Send-WeixinPostMessageText {
    # 光标/剪贴板/前台无关的文本输入：逐字符 PostMessage WM_CHAR。
    # 2026-08-26 实测：微信 4.x 输入框接受 WM_CHAR（含中文，需 PostMessageW 即
    # CharSet.Unicode，ANSI 版会按 GBK 转码成乱码）；窗口非前台时也能正常输入。
    # 注意：退格/回车等控制键不能用 WM_CHAR（无效），要用 Send-WeixinPostMessageKey。
    param([Parameter(Mandatory)][int64]$Hwnd, [Parameter(Mandatory)][string]$Text, [scriptblock]$ForegroundGuard)
    foreach ($ch in $Text.ToCharArray()) {
        if ($ForegroundGuard -and -not (& $ForegroundGuard)) {
            Throw-DriverError 'FOREGROUND_LOST' '微信正文恢复时输入焦点已变化'
        }
        if (-not [WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0102, [IntPtr][int][char]$ch, [IntPtr]1)) { # WM_CHAR
            Throw-DriverError 'UI_CHANGED' '无法投递微信正文字符，请核对输入框'
        }
        Start-Sleep -Milliseconds 30
    }
}

function Send-WeixinPostMessageKey {
    # 光标/前台无关的单键投递：WM_KEYDOWN + WM_KEYUP，lParam bit16-23 为扫描码。
    # 2026-08-26 实测可用：Enter（Vk=0x0D ScanCode=0x1C，微信输入框=发送）、
    # Backspace（Vk=0x08 ScanCode=0x0E）。Ctrl+A 之类的组合键不可行：Qt 从
    # GetKeyState 读修饰键状态，PostMessage 不改变物理键盘状态。
    param(
        [Parameter(Mandatory)][int64]$Hwnd,
        [Parameter(Mandatory)][int]$Vk,
        [Parameter(Mandatory)][int]$ScanCode
    )
    $lpDown = [IntPtr](1 -bor ($ScanCode -shl 16))
    $lpUp = [IntPtr]((1 -bor ($ScanCode -shl 16)) -bor 0xC0000000)
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0100, [IntPtr]$Vk, $lpDown)  # WM_KEYDOWN
    Start-Sleep -Milliseconds 40
    [void][WeixinProbeWin32]::PostMessage([IntPtr]$Hwnd, 0x0101, [IntPtr]$Vk, $lpUp)    # WM_KEYUP
}

function Get-WeixinUiaDump {
    # 导出指定窗口 UIA 子树摘要（P0 观察用）。full 输出写本地 %TEMP%（不进仓库）。
    param(
        [Parameter(Mandatory)][int64]$Hwnd,
        [ValidateRange(1, 12000)][int]$MaxNodes = 8000
    )
    $root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Hwnd)
    if ($null -eq $root) { throw 'UIA_ROOT_UNAVAILABLE' }
    $nodes = $root.FindAll(
        [Windows.Automation.TreeScope]::Descendants,
        [Windows.Automation.Condition]::TrueCondition)
    $items = New-Object Collections.Generic.List[object]
    $count = 0
    foreach ($node in $nodes) {
        if ($count -ge $MaxNodes) { break }
        $count++
        try {
            $cur = $node.Current
            $b = $cur.BoundingRectangle
            $hasInvoke = $node.TryGetCurrentPattern(
                [Windows.Automation.InvokePattern]::Pattern, [ref]$null)
            $hasValue = $node.TryGetCurrentPattern(
                [Windows.Automation.ValuePattern]::Pattern, [ref]$null)
            $items.Add([pscustomobject]@{
                control_type = [string]$cur.ControlType.ProgrammaticName.Replace('ControlType.', '')
                name = [string]$cur.Name
                automation_id = [string]$cur.AutomationId
                class_name = [string]$cur.ClassName
                left = [double]$b.Left; top = [double]$b.Top
                width = [double]$b.Width; height = [double]$b.Height
                is_offscreen = [bool]$cur.IsOffscreen
                has_invoke = $hasInvoke; has_value = $hasValue
            })
        } catch { continue }
    }
    $items.ToArray()
}
