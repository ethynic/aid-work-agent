# READ-ONLY baseline on the live WeChat client: UIA reads only. No activation, clicks, keys or clipboard.
param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
$ft = [string]::Join('', @([char]0x6587,[char]0x4EF6,[char]0x4F20,[char]0x8F93,[char]0x52A9,[char]0x624B))  # self-chat helper name

Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
$clock = [Diagnostics.Stopwatch]::StartNew()
$stamp = { [int]$clock.ElapsedMilliseconds }

Write-Output ('[t+{0}] main window resolve' -f (& $stamp))
try { $handle = Resolve-WeixinMainWindowHwnd } catch { Write-Output ('RESOLVE_FAILED {0}' -f $_.Exception.Message); exit 0 }
$id = Get-WindowIdentityByHwnd $handle
$rect = New-Object WeixinProbeWin32+RECT
[void][WeixinProbeWin32]::GetWindowRect([IntPtr]$handle, [ref]$rect)
Write-Output ('hwnd={0} pid={1} class={2} title_ok={3} identity_ok={4}' -f $handle, $id.ProcessId, $id.ClassName, ($id.Title -ceq $script:WeixinTitle), (Test-WeixinMainIdentity $id $handle))
Write-Output ('rect=({0},{1})-({2},{3}) dpi={4} iconic={5} foreground={6}' -f $rect.Left,$rect.Top,$rect.Right,$rect.Bottom,[WeixinProbeWin32]::GetDpiForWindow([IntPtr]$handle),[WeixinProbeWin32]::IsIconic([IntPtr]$handle),([WeixinProbeWin32]::GetForegroundWindow().ToInt64() -eq $handle))
Write-Output ('search_overlay_hwnd={0}' -f (Get-WeixinSearchOverlayHwnd))

$session = @{Handle=$handle;ProcessId=$id.ProcessId;Title=$ft}
try {
    $title = Get-WeixinNativeTitleInfo $session
    if ($null -eq $title) { Write-Output 'title_info=NONE (no visible current_chat_name_label)' }
    else { Write-Output ('title_info: len={0} is_helper={1} is_group={2}' -f $title.title.Length, ($title.title -ceq $ft), $title.is_group) }
} catch { Write-Output ('title_info=ERROR {0}' -f $_.Exception.Message) }
Write-Output ('[t+{0}] title info done' -f (& $stamp))

try {
    $sel = Get-WeixinNativeSelectedSessionId $session
    Write-Output ('selected_session_id_present={0}' -f [bool]$sel)
} catch { Write-Output ('selected_session=ERROR {0}' -f $_.Exception.Message) }

$composer = @(Get-WeixinNativeElements $handle ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
    Where-Object { $_.Current.ProcessId -eq $id.ProcessId -and $_.Current.ClassName -ceq 'mmui::ChatInputField' })
Write-Output ('composer: count={0}' -f $composer.Count)
foreach ($c in $composer) {
    $cur = $c.Current; $v = $null; $hasValue = $c.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$v)
    $len = -1; if ($hasValue) { $len = ([string]$v.Current.Value).Length }
    Write-Output ('  offscreen={0} focused={1} value_pattern={2} value_len={3} bounds={4}' -f $cur.IsOffscreen, $cur.HasKeyboardFocus, $hasValue, $len, $cur.BoundingRectangle)
}
foreach ($pair in @(@('session_list','mmui::XTableView'), @('chat_message_list','mmui::RecyclerListView'))) {
    try { $null = Get-WeixinNativeList $session $pair[0] $pair[1]; Write-Output ('list {0}: OK' -f $pair[0]) } catch { Write-Output ('list {0}: ERROR {1}' -f $pair[0], $_.Exception.Message) }
}
Write-Output ('[t+{0}] composer/lists done' -f (& $stamp))

$focus = [Windows.Automation.AutomationElement]::FocusedElement
if ($null -eq $focus) { Write-Output 'focused_element=NONE' } else {
    $fc = $focus.Current
    Write-Output ('focused_element: in_weixin={0} control_type={1} class={2}' -f ($fc.ProcessId -eq $id.ProcessId), $fc.ControlType.ProgrammaticName, $fc.ClassName)
}

$t0 = $clock.ElapsedMilliseconds
try { $dump = @(Get-WeixinUiaDump -Hwnd $handle) } catch { Write-Output ('uia_dump=ERROR {0}' -f $_.Exception.Message); $dump = @() }
Write-Output ('uia_dump: nodes={0} ms={1}' -f $dump.Count, ($clock.ElapsedMilliseconds - $t0))
$dump | Group-Object class_name | Sort-Object Count -Descending | Select-Object -First 40 | ForEach-Object { Write-Output ('  class {0,-42} x{1}' -f $_.Name, $_.Count) }
Write-Output '--- automation ids containing input/search/chat_name (count only) ---'
$dump | Where-Object { $_.automation_id -match 'input|search|chat_name|search_item' } | Group-Object automation_id | Sort-Object Count -Descending | Select-Object -First 15 | ForEach-Object { Write-Output ('  automation_id {0} x{1}' -f ($_.Name -replace 'search_item_.*','search_item_*'), $_.Count) }
Write-Output ('[t+{0}] done' -f (& $stamp))
Add-Type -AssemblyName System.Windows.Forms
foreach ($s in [Windows.Forms.Screen]::AllScreens) { Write-Output ('screen physical: bounds={0} primary={1}' -f $s.Bounds, $s.Primary) }
Write-Output '--- control types ---'
$dump | Group-Object control_type | Sort-Object Count -Descending | Select-Object -First 12 | ForEach-Object { Write-Output ('  {0,-22} x{1}' -f $_.Name, $_.Count) }
Write-Output ('offscreen nodes={0}' -f @($dump | Where-Object { $_.is_offscreen }).Count)
Write-Output ('session cells (mmui::ChatSessionCell)={0}' -f @($dump | Where-Object { $_.class_name -ceq 'mmui::ChatSessionCell' }).Count)
$root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]$handle)
$child = [Windows.Automation.TreeWalker]::RawViewWalker.GetFirstChild($root); $n = 0
while ($null -ne $child -and $n -lt 40) { $c = $child.Current; Write-Output ('  raw child: type={0} class={1} offscreen={2}' -f $c.ControlType.ProgrammaticName, $c.ClassName, $c.IsOffscreen); $child = [Windows.Automation.TreeWalker]::RawViewWalker.GetNextSibling($child); $n++ }
Write-Output ('window visible={0} cloaked_or_layered_check skipped' -f [WeixinProbeWin32]::IsWindowVisible([IntPtr]$handle))
