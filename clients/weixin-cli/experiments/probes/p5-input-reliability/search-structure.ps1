# Read-only structure of the native search result list for one query: sections in order and, per row, the control
# type, class, shape of the AutomationId and whether its first line equals the query. No contact name and no message
# text is printed. The search word is written through the production function (ValuePattern.SetValue); the panel is
# closed the production way and nothing is clicked.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [ValidateSet('helper','private')][string]$Target = 'helper',
    [int]$MinIdleMs = 1500   # the machine must have been quiet this long, or WeChat is not brought to the front
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
# Targets: the file transfer assistant (a WeChat built-in feature, assembled from code points) and the private chat
# the user named for the Phase 3 send test (2026-12-04), read from targets.local.json.
if ($Target -eq 'helper') { $name = P1Str @(0x6587,0x4EF6,0x4F20,0x8F93,0x52A9,0x624B) } else { $name = Get-P1LocalTarget 'private' }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
# Section headers are product UI strings, assembled from code points so that this file stays ASCII.
$sections = @((P1Str @(0x6700,0x5E38,0x4F7F,0x7528)), (P1Str @(0x529F,0x80FD)), (P1Str @(0x8054,0x7CFB,0x4EBA)), (P1Str @(0x7FA4,0x804A)),
    (P1Str @(0x804A,0x5929,0x8BB0,0x5F55)), (P1Str @(0x641C,0x7D22,0x7F51,0x7EDC,0x7ED3,0x679C)))
# The row labels the production selector skips as 'more results' (same four as in Select-WeixinNativeSearchCandidate).
$morePrefixes = @((P1Str @(0x67E5,0x770B,0x66F4,0x591A)), (P1Str @(0x66F4,0x591A)), (P1Str @(0x67E5,0x770B,0x5168,0x90E8)), (P1Str @(0x5C55,0x5F00)))

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Main = $main
$script:P1Pid = (Get-WindowIdentityByHwnd $main).ProcessId
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
$overlay = [int64]0
try {
    Write-Output ('before: fg_is_main={0} overlay={1} idle_ms={2}' -f ([P1.Native]::GetForegroundWindow().ToInt64() -eq $main), (Get-WeixinSearchOverlayHwnd), (Get-P1IdleMs))
    $null = Invoke-WeixinActivation $main
    $session = @{ Handle = $main; ProcessId = $script:P1Pid; Title = $name }
    Reset-WeixinNativeSearchPanel $session
    Send-WeixinKeyChord @('CTRL','F') { Test-WeixinForeground $main }
    for ($i = 0; $i -lt 8 -and -not $overlay; $i++) { Start-Sleep -Milliseconds 150; $overlay = Get-WeixinSearchOverlayHwnd }
    if (-not $overlay -or $null -eq (Get-WeixinNativeSearchEdit $session)) { throw 'search panel or search box not available' }
    $t0 = Ts
    Set-WeixinNativeSearchText $session $name
    $loaded = $false
    $deadline = [DateTime]::UtcNow.AddMilliseconds(3000)
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 250
        if (Test-WeixinNativeSearchListComplete $session $overlay) { $loaded = $true; break }
    }
    Write-Output ('query written; list complete={0} after {1} ms; edit value equals query={2}' -f $loaded, ((Ts) - $t0), ([string]::Equals((Get-WeixinNativeSearchEditValue $session (Get-WeixinNativeSearchEditElement $session)), $name, [StringComparison]::Ordinal)))
    Start-Sleep -Milliseconds 400
    $list = Get-WeixinNativeList @{Handle=$overlay;ProcessId=$script:P1Pid} 'search_list' 'mmui::XTableView'
    $nodes = $list.FindAll([Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition)
    Write-Output ('list children={0}' -f $nodes.Count)
    $section = '(top)'
    $i = 0
    foreach ($node in $nodes) {
        $i++
        $row = $node.Current
        $label = ([string]$row.Name -split '\r\n|\r|\n', 2)[0]
        if ($row.ClassName -ceq 'mmui::XTableCell' -and $label -cin $sections) {
            $section = $label
            Write-Output ('row {0,2}: SECTION {1}' -f $i, $label)
            continue
        }
        $auto = [string]$row.AutomationId
        $autoShape = if ($auto -ceq ('search_item_' + $name)) { 'search_item_<query>' } elseif ($auto.Length -gt 0) { ('other(len={0},prefix={1})' -f $auto.Length, $(if ($auto.StartsWith('search_item_')) { 'search_item_' } else { 'none' })) } else { '(empty)' }
        $isTitle = [string]::Equals($label, $name, [StringComparison]::Ordinal)
        # 'more results' style rows the production selector skips; the prefixes are built from code points
        $moreLike = @($morePrefixes | Where-Object { $label.StartsWith($_, [StringComparison]::Ordinal) }).Count -gt 0
        $isFullTitle = [string]::Equals([string]$row.Name, $name, [StringComparison]::Ordinal)
        $lines = @(([string]$row.Name) -split '\r\n|\r|\n').Count
        $b = $row.BoundingRectangle
        Write-Output ('row {0,2}: section={1} control={2} class={3} autoid={4} first_line_is_query={5} whole_name_is_query={6} name_len={7} name_lines={8} offscreen={9} h={10} more_like={11}' -f `
            $i, $section, $row.ControlType.ProgrammaticName.Replace('ControlType.', ''), $row.ClassName, $autoShape, $isTitle, $isFullTitle, ([string]$row.Name).Length, $lines, $row.IsOffscreen, [int]$b.Height, $moreLike)
    }
} finally {
    try {
        $open = Get-WeixinSearchOverlayHwnd
        if ($open -ne 0 -and (Test-WeixinForeground $main)) { Close-WeixinSearchOverlay $open; Start-Sleep -Milliseconds 400 }
        $left = Get-WeixinNativeSearchEditValue @{ Handle = $main; ProcessId = $script:P1Pid } (Get-WeixinNativeSearchEditElement @{ Handle = $main; ProcessId = $script:P1Pid })
        Write-Output ('after: overlay={0} search_edit_len={1}' -f (Get-WeixinSearchOverlayHwnd), $left.Length)
    } catch { Write-Output ('cleanup check failed: ' + $_.Exception.Message) }
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
