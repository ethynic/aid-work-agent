param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
. (Join-Path $DriverDir '_common.ps1')

Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Collections.Generic;
public static class WeComWin32 {
    public struct RECT { public int Left, Top, Right, Bottom; }
    public struct WINDOWPLACEMENT { public uint Length; public RECT NormalPosition; }
    public class Window {
        public int Pid = 77, Width = 1100, Height = 750;
        public bool Visible = true, Iconic;
        public string Class = "WeWorkWindow", Title = "\u4f01\u4e1a\u5fae\u4fe1";
    }
    public static Dictionary<long, Window> Windows = new Dictionary<long, Window>();
    public static int Restores, Activations;
    public static long Front;
    public static bool NativeRestores, ActivationAllowed, ChangePid;
    static Window Read(IntPtr h) { return Windows[h.ToInt64()]; }
    public static bool IsWindowVisible(IntPtr h) { return Read(h).Visible; }
    public static bool IsIconic(IntPtr h) { return Read(h).Iconic; }
    public static uint GetWindowThreadProcessId(IntPtr h, out uint pid) {
        pid = (uint)(Windows.ContainsKey(h.ToInt64()) ? Read(h).Pid : 78); return 4;
    }
    public static int GetWindowTextW(IntPtr h, StringBuilder s, int max) { s.Append(Read(h).Title); return s.Length; }
    public static int GetClassNameW(IntPtr h, StringBuilder s, int max) { s.Append(Read(h).Class); return s.Length; }
    public static bool GetWindowRect(IntPtr h, out RECT r) {
        Window w = Read(h);
        r = new RECT { Left = 10, Top = 40, Right = 10 + (w.Iconic ? 160 : w.Width),
                       Bottom = 40 + (w.Iconic ? 28 : w.Height) };
        return true;
    }
    public static bool GetWindowPlacement(IntPtr h, ref WINDOWPLACEMENT p) {
        if (p.Length == 0 || !Read(h).Iconic) throw new InvalidOperationException("unexpected placement query");
        p.NormalPosition = new RECT { Right = Read(h).Width, Bottom = Read(h).Height }; return true;
    }
    public static bool ShowWindowAsync(IntPtr h, int n) {
        if (h.ToInt64() != 42 || n != 9) throw new InvalidOperationException("restore must target original main HWND");
        Restores++;
        if (NativeRestores) { Read(h).Visible = true; Read(h).Iconic = false; }
        if (ChangePid) Read(h).Pid++;
        return true;
    }
    public static IntPtr GetForegroundWindow() { return (IntPtr)Front; }
    public static bool BringWindowToTop(IntPtr h) { return true; }
    public static bool SetForegroundWindow(IntPtr h) {
        if (h.ToInt64() != 42) throw new InvalidOperationException("foreground must target original main HWND");
        Activations++;
        if (ActivationAllowed) Front = h.ToInt64();
        return ActivationAllowed;
    }
}
public static class WeComAttach32 {
    public static uint GetCurrentThreadId() { return 5; }
    public static bool AttachThreadInput(uint source, uint target, bool attach) { return true; }
}
'@

function Assert-True($Value, [string]$Why) {
    if (-not $Value) { throw $Why }
    $script:cases++
}
function Assert-Code([scriptblock]$Action, [string]$Code, [string]$Why) {
    $caught = ''
    try { $null = & $Action } catch { $caught = $_.Exception.Message }
    Assert-True ($caught -like "WECOMDRIVE|$Code|*") "$Why ($caught)"
}
function Read-Ast([string]$Name) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $DriverDir $Name), [ref]$tokens, [ref]$errors)
    if ($errors.Count) { throw "parse errors in $Name" }
    return $ast
}

$probe = Read-Ast 'probe.ps1'
$command = $probe.Find({ param($n) $n -is [System.Management.Automation.Language.CommandAst] -and $n.GetCommandName() -eq 'Invoke-DriverMain' }, $true)
$runProbe = @($command.CommandElements | Where-Object { $_ -is [System.Management.Automation.Language.ScriptBlockExpressionAst] })[0].ScriptBlock.GetScriptBlock()
$local = Read-Ast 'localdb-login.ps1'
$entry = $local.Find({param($n) $n -is [System.Management.Automation.Language.TryStatementAst]}, $true).Extent.Text
$runLogin = [scriptblock]::Create(($entry -replace 'exit 0', 'return'))

function Initialize-WeComWin32 {}
function Initialize-WeComAttachInput {}
function Set-WeComDpiContext {}
function Start-Sleep { param($Milliseconds) }
function Get-WeComLoginWindowBmp { return $null }
function Get-WeComContentChildWindow { return @() }
function Write-DriverJson($Value) { return $Value }
function Get-Process { param($Id)
    if ($Id -ne 77) { throw 'wrong main PID' }
    return @{Id = $Id; Path = $script:ExePath}
}
function Get-Item { param($LiteralPath)
    if ($LiteralPath -ne 'C:\fixture\WXWork.exe' -or $script:VersionDenied) { throw 'no file version' }
    return @{VersionInfo = @{FileVersion = ' 5.0.11.6029 '}}
}
function Get-WeComTopLevelWindows {
    foreach ($h in [WeComWin32]::Windows.Keys) { Get-WeComWindowInfo ([IntPtr]$h) }
}
function Get-WeComTrayButtons([switch]$Expander) {
    if ($Expander) {
        if ($script:HiddenIcon -and -not $script:Expanded) { New-FakeTrayButton -Expander }
        return
    }
    if ($script:HiddenIcon -and -not $script:Expanded) { return }
    for ($i = 0; $i -lt $script:IconCount; $i++) { New-FakeTrayButton }
}
function New-FakeTrayButton([switch]$Expander) {
    $current = @{ ProcessId = 90; IsOffscreen = $false; ClassName = 'SystemTray.NormalButton';
        Name = if ($Expander) { 'Show hidden icons' } elseif ($script:StaleIcon) { 'Other app' } else { 'WeCom' }
        AutomationId = if ($Expander) { 'SystemTrayIcon' } else { 'NotifyItemIcon' }
    }
    $pattern = [pscustomobject]@{ Expander = $Expander.IsPresent }
    $pattern | Add-Member -MemberType ScriptMethod -Name Invoke -Value {
        if ($this.Expander) {
            $script:Expanded = $true
        } else {
            $script:TrayInvokes++
            [WeComWin32]::Windows[42L].Visible = $true
            [WeComWin32]::Windows[42L].Iconic = $false
        }
    }
    return @{ Node = @{ Current = $current }; Pattern = $pattern; Pid = 90 }
}
function Reset-Scenario {
    [WeComWin32]::Windows.Clear()
    [WeComWin32]::Windows[42L] = [WeComWin32+Window]::new()
    [WeComWin32]::Restores = 0; [WeComWin32]::Activations = 0; [WeComWin32]::Front = 99
    [WeComWin32]::ActivationAllowed = $true; [WeComWin32]::NativeRestores = $true; [WeComWin32]::ChangePid = $false
    $script:Expanded = $false; $script:HiddenIcon = $false; $script:IconCount = 0
    $script:TrayInvokes = 0; $script:StaleIcon = $false
}

$script:cases = 0
$script:ExePath = 'C:\fixture\WXWork.exe'
Reset-Scenario
$main = Resolve-WeComMainWindow
Assert-True ($main -eq 42 -and [WeComWin32]::Restores -eq 0 -and [WeComWin32]::Activations -eq 0) 'normal window keeps its placement and foreground'

Reset-Scenario
[WeComWin32]::Windows[42L].Iconic = $true
$info = Get-WeComWindowInfo ([IntPtr]42)
Assert-True ($info.W -eq 160 -and $info.H -eq 28 -and $info.MainW -eq 1100 -and $info.MainH -eq 750) 'use placement for identity without changing the actual geometry'
$view = & $runProbe
$state = & $runLogin
Assert-True ($view.login_state -eq 'online' -and $view.main_window.w -eq 160 -and $state.data.window_pid -eq 77) 'iconic window is online in both probes, not mistaken for login'
Assert-True ($state.data.window_version -ceq '5.0.11.6029') 'login must reuse the exact file version of the original window process'
$script:VersionDenied = $true
$state = & $runLogin
Assert-True ($state.data.window_pid -eq 77 -and -not $state.data.window_version) 'denied file version retains the login for a separate process probe'
$script:VersionDenied = $false
Assert-True ([WeComWin32]::Restores -eq 0 -and [WeComWin32]::Activations -eq 0) 'reading the iconic window must not restore it'
$main = Resolve-WeComMainWindow
Assert-True ($main -eq 42 -and [WeComWin32]::Restores -eq 1 -and [WeComWin32]::Front -eq 42 -and $script:TrayInvokes -eq 0) 'restore and foreground the original minimized window without invoking a tray icon'

Reset-Scenario
[WeComWin32]::Windows[42L].Visible = $false
$view = & $runProbe
$state = & $runLogin
Assert-True ($view.login_state -eq 'online' -and $view.window_hidden -and $state.data.window_pid -eq 77 -and $state.data.window_hidden) 'hidden session is online on both read-only paths'
Assert-True ([WeComWin32]::Restores -eq 0 -and [WeComWin32]::Activations -eq 0) 'read-only diagnostics never foreground the hidden session'
$main = Resolve-WeComMainWindow
Assert-True ($main -eq 42 -and [WeComWin32]::Front -eq 42 -and $script:TrayInvokes -eq 0) 'hidden main retains the existing direct restore path if Windows restores it'

Reset-Scenario
[WeComWin32]::Windows[42L].Visible = $false
[WeComWin32]::Windows[42L].Iconic = $true
[WeComWin32]::NativeRestores = $false
$script:IconCount = 1
$script:HiddenIcon = $true
$main = Resolve-WeComMainWindow
Assert-True ($main -eq 42 -and [WeComWin32]::Restores -eq 1 -and [WeComWin32]::Front -eq 42 -and $script:Expanded -and $script:TrayInvokes -eq 1) 'hidden iconic window without native restore needs one verified icon invocation'

Reset-Scenario
[WeComWin32]::Windows[42L].Visible = $false
[WeComWin32]::NativeRestores = $false
$script:IconCount = 2
Assert-Code { Resolve-WeComMainWindow } 'UI_CHANGED' 'duplicate tray icons must not be invoked'
Assert-True ($script:TrayInvokes -eq 0 -and [WeComWin32]::Activations -eq 0) 'ambiguous icon must not activate anything'
$script:IconCount = 1
$script:StaleIcon = $true
Assert-Code { Resolve-WeComMainWindow } 'UI_CHANGED' 'the icon must still identify WeCom immediately before Invoke'
Assert-True ($script:TrayInvokes -eq 0) 'the stale icon is never invoked'

Reset-Scenario
[WeComWin32]::Windows[42L].Iconic = $true
[WeComWin32]::Windows[43L] = [WeComWin32+Window]::new()
[WeComWin32]::Windows[43L].Class = 'WeChatLogin'
[WeComWin32]::Windows[43L].Width = 320; [WeComWin32]::Windows[43L].Height = 480
$view = & $runProbe
$state = & $runLogin
Assert-True ($view.login_state -eq 'need_login' -and $state.data.login_state -eq 'need_login') 'genuine login window wins over an iconic main on both probes'
Assert-Code { Resolve-WeComMainWindow } 'NOT_LOGGED_IN' 'operations do not restore an old main window past the logout screen'
Assert-True ([WeComWin32]::Restores -eq 0 -and $script:TrayInvokes -eq 0) 'logout triggers no restore or tray interaction'

Reset-Scenario
[WeComWin32]::Windows[42L].Visible = $false
[WeComWin32]::Windows[43L] = [WeComWin32+Window]::new()
[WeComWin32]::Windows[43L].Visible = $false
$state = & $runLogin
Assert-True ($state.data.login_state -eq 'online' -and $null -eq $state.data.window_pid -and -not $state.data.window_version -and $state.data.window_error -eq 'WINDOW_AMBIGUOUS') 'ambiguous hidden sessions never furnish an account PID or file version'
Assert-Code { Resolve-WeComMainWindow } 'WINDOW_AMBIGUOUS' 'ambiguous hidden windows are not activated'
Assert-True ([WeComWin32]::Restores -eq 0) 'no restore before a unique main selection'

Reset-Scenario
[WeComWin32]::Windows[42L].Visible = $false
[WeComWin32]::ChangePid = $true
Assert-Code { Resolve-WeComMainWindow } 'UI_CHANGED' 'repurposed HWND after restore cannot be used'
Assert-True ([WeComWin32]::Activations -eq 0 -and $script:TrayInvokes -eq 0) 'restore neither foregrounds a replacement nor invokes the tray'

Reset-Scenario
[WeComWin32]::Windows[42L].Iconic = $true
[WeComWin32]::ActivationAllowed = $false
Assert-Code { Resolve-WeComMainWindow } 'UI_CHANGED' 'visibility alone cannot prove restoration to foreground'

Reset-Scenario
[WeComWin32]::Windows[42L].Class = 'WXWorkNotification'
$view = & $runProbe
$state = & $runLogin
Assert-True ($view.login_state -eq 'offline' -and $state.data.login_state -eq 'offline') 'process and auxiliary window cannot establish login'
Assert-Code { Resolve-WeComMainWindow } 'WECOM_NOT_FOUND' 'auxiliary window cannot trigger restoration'
Assert-True ([WeComWin32]::Restores -eq 0 -and $script:TrayInvokes -eq 0) 'no trusted main window means no tray side effect'

Write-Output "PS_TRAY_ESCAPE_OK cases=$script:cases"
