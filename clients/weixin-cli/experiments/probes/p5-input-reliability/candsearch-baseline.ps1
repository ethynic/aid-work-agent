# Candidate-search baseline: run the UNMODIFIED production chat-search logic (since Phase 2 the function
# Invoke-WeixinChatSearch in chat-search.ps1; the file entry only wraps it in Invoke-DriverMain) with a loopback
# vision stand-in. The arguments are provided by this harness and the result is printed in DRIVER_JSON form.
# Read-only for the business: it types the query into the WeChat search box, never opens a chat and never sends.
# -Fault replays one realistic disturbance at a time; every fault names its business source.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [Parameter(Mandatory)][string]$StubScript,
    [Parameter(Mandatory)][string]$WorkDir,
    [int]$Port = 18765,
    [ValidateSet('helper','group')][string]$Target = 'helper',
    [ValidateSet('none','partial_query','fallback_partial','stale_query','focus_steal_after_click','focus_steal_after_char_1','focus_steal_around_char_2')][string]$Fault = 'none',
    [int]$Runs = 1,
    [int]$MinIdleMs = 1500,   # the machine must have been quiet this long, or WeChat is not brought to the front
    [string]$ReceiverScript
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
if (-not (Test-Path -LiteralPath $WorkDir)) { New-Item -ItemType Directory -Path $WorkDir | Out-Null }   # the stand-in writes its log here
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
$SearchType = 'any'
if ($Target -eq 'group') { Set-P1TargetGroup; $SearchType = 'group' }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
# The composer reader lives in message-send.ps1: load the production functions from the commit-free copy.
. ([scriptblock]::Create((New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')).Functions))
# 'partial_query': the preferred write (ValuePattern.SetValue) puts one character less into the search box.
# 'fallback_partial': SetValue reports success and writes nothing, then the key fallback does not deliver the last character.
if ($Fault -eq 'partial_query') { Set-P1Fault setvalue_wrong -DropLast 1 }
elseif ($Fault -eq 'fallback_partial') { Set-P1Fault fallback_partial }
else { Set-P1Fault none }

$driverFile = Join-Path $DriverDir 'chat-search.ps1'
Write-Output ('driver sha256={0}' -f (Get-FileHash -Algorithm SHA256 -Path $driverFile).Hash.ToLower())
Write-Output ('production entry={0}' -f @(Select-String -Path $driverFile -Pattern 'Invoke-WeixinChatSearch -Query' | ForEach-Object { $_.Line.Trim() }))
# The production logic is the function Invoke-WeixinChatSearch in chat-search.ps1. The file cannot be dot-sourced
# (its last statement runs the driver entry), so its function definitions are loaded from the AST.
$tokens = $null; $parseErrors = $null
$chatAst = [Management.Automation.Language.Parser]::ParseFile($driverFile, [ref]$tokens, [ref]$parseErrors)
$loaded = @($chatAst.FindAll({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] }, $true))
foreach ($fn in $loaded) { . ([scriptblock]::Create($fn.Extent.Text)) }
Write-Output ('chat-search.ps1 functions loaded={0}' -f $loaded.Count)

$script:P1OrigClose = ${function:Close-WeixinSearchOverlay}
function script:Close-WeixinSearchOverlay([int64]$OverlayHwnd) {
    Write-P1Log ('  [t+{0}] before close: search_edit {1}' -f (Ts), (Get-P1SearchEditState $script:P1Main))
    if ($OverlayHwnd -and -not $script:P1DumpFull) { $script:P1DumpFull = $true; Write-P1OverlayTree @{Handle=$script:P1Main;ProcessId=$script:P1Pid} $OverlayHwnd }
    # Production's fallback is an unguarded global ESC: run it only while a WeChat window is still in front.
    if ($OverlayHwnd -and -not (Test-P1ForegroundIsWeixin)) { Write-P1Log '  [close skipped: WeChat is not in front; the panel is left to the cleanup step]'; return }
    & $script:P1OrigClose $OverlayHwnd
}
# Opens the panel with the production layout check and click point, then closes it the production way: that
# ESC also empties the search box. No other key is sent.
function Clear-P1SearchBox([int64]$MainHwnd) {
    Invoke-P1SearchBoxClick $MainHwnd
    Start-Sleep -Milliseconds 800
    $ov = Get-WeixinSearchOverlayHwnd
    if (-not $ov) { return ('SKIPPED: the panel did not open; {0}' -f (Get-P1SearchEditState $MainHwnd)) }
    if (-not (Test-P1ForegroundIsWeixin)) { return 'SKIPPED: WeChat is not in front, the panel stays open' }
    Close-WeixinSearchOverlay $ov
    Start-Sleep -Milliseconds 600
    if (Get-WeixinSearchOverlayHwnd) { return 'panel still open' }
    return ('closed: {0}' -f (Get-P1SearchEditState $MainHwnd))
}

$stubLog = Join-Path $WorkDir 'vision-stub.log'
if (Test-Path $stubLog) { Remove-Item $stubLog }
$quote = { param([string]$a) if ($a -match '\s') { '"' + $a + '"' } else { $a } }
$stubArgs = @($StubScript, '--port', [string]$Port, '--log', $stubLog, '--max-seconds', '300') | ForEach-Object { & $quote $_ }
$stub = $null
$listening = $false
$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$mainHwnd = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Main = $mainHwnd
$script:P1Pid = (Get-WindowIdentityByHwnd $mainHwnd).ProcessId
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
$tempBefore = @(Get-ChildItem -Path $env:TEMP -Filter 'weixin-driver-*' -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
$receiver = $null
if ($Fault -like 'focus_steal*') {
    if (-not $ReceiverScript) { Write-Output 'focus-steal faults need -ReceiverScript <fixtures\key-receiver.ps1>'; exit 1 }
    $rxDir = Join-Path $WorkDir 'receiver'
    if (-not (Test-Path -LiteralPath $rxDir)) { New-Item -ItemType Directory -Path $rxDir | Out-Null }
    $receiver = Start-P1Receiver $ReceiverScript $rxDir
    $script:P1ClickLabel = 'search box'
    $stealMoment = @{ focus_steal_after_click = 'after_main_click'; focus_steal_after_char_1 = 'after_char_1'; focus_steal_around_char_2 = 'around_char_2' }[$Fault]
    Set-P1FocusStealFault $receiver $stealMoment
    if ($stealMoment -in @('after_char_1','around_char_2')) { Set-P1Fault setvalue_silent }   # the per-character moments act on the key fallback
    Write-Output ('receiver fixture started: pid={0} thief_hwnd={1} steal_moment={2}' -f $receiver.Process.Id, $receiver.B, $stealMoment)
}
# Production does not write the clipboard in the candidate search: nothing is saved, nothing is put back.
$clip = [pscustomobject]@{ seq = [P1.Native]::GetClipboardSequenceNumber(); had_text = $false }
try {
    # Held for the whole run so a production send cannot interleave.
    $stub = Start-Process -FilePath 'node.exe' -ArgumentList ($stubArgs -join ' ') -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 40 -and -not $listening; $i++) {
        Start-Sleep -Milliseconds 250
        try { $client = New-Object Net.Sockets.TcpClient; $client.Connect('127.0.0.1', $Port); $client.Close(); $listening = $true } catch {}
    }
    if (-not $listening) { Write-Output 'vision stand-in did not start; abort without touching WeChat' }
    else {
        $env:AID_WEIXIN_SERVER_URL = 'http://127.0.0.1:{0}' -f $Port
        $env:AID_WEIXIN_ACCESS_TOKEN = 'p1-loopback-stub'
        # The vision stand-in is the only allowed endpoint: drop every direct-call credential and provider override,
        # otherwise the non-proxy vision calls of chat-search.ps1 could send real screenshots to an external API.
        foreach ($name in @('AID_WEIXIN_ZHIPU_API_KEY', 'AID_WEIXIN_KIMI_API_KEY', 'AID_WEIXIN_VISION_PROVIDER', 'AID_WEIXIN_PROXY_ERROR')) {
            Remove-Item ('Env:' + $name) -ErrorAction SilentlyContinue
        }
        Write-Output ('before: fg_is_main={0} search_edit {1} overlay={2} idle_ms={3}' -f ([P1.Native]::GetForegroundWindow().ToInt64() -eq $mainHwnd), (Get-P1SearchEditState $mainHwnd), (Get-WeixinSearchOverlayHwnd), (Get-P1IdleMs))
        $Query = $script:P1Target; $Type = $SearchType; $Limit = 10
        for ($run = 1; $run -le $Runs; $run++) {
            $script:P1FaultFired = $false
            $script:P1UnicodeSeen = 0
            $rxIndex = 0
            if ($receiver) { $rxIndex = (Get-P1ReceiverKeySummary $receiver 0).Lines }
            $precondition = '-'
            Write-Output ('=== run {0}: fault={1} ===' -f $run, $Fault)
            if ($Fault -eq 'stale_query') {
                # Business source: the search box still holds the text of an earlier search.
                $null = Invoke-WeixinActivation $mainHwnd
                Invoke-P1SearchBoxClick $mainHwnd
                Start-Sleep -Milliseconds 800
                Send-WeixinPostMessageText -Hwnd $mainHwnd -Text 'P1OLDQ'
                Start-Sleep -Milliseconds 1200
                $precondition = 'search_edit {0} overlay={1}' -f (Get-P1SearchEditState $mainHwnd), (Get-WeixinSearchOverlayHwnd)
            }
            Write-Output ('  precondition: {0}' -f $precondition)
            $t0 = Ts
            $code = 'no result'
            try { $r = Invoke-WeixinChatSearch -Query $Query -Type $Type -Limit $Limit; $code = 'OK items={0}' -f @($r.items).Count }
            catch { $code = Convert-P1ToDriverResult ([string]$_.Exception.Message) }
            Write-Output ('  result: {0} body_ms={1} fault_fired={2}' -f $code, ((Ts) - $t0), $script:P1FaultFired)
            Start-Sleep -Milliseconds 400
            $after = Get-P1SearchEditState $mainHwnd
            Write-Output ('after: search_edit {0} overlay={1}' -f $after, (Get-WeixinSearchOverlayHwnd))
            if ($receiver) {
                Stop-P1Receiver $receiver
                Write-Output ('  receiver window received: {0}' -f (Get-P1ReceiverKeySummary $receiver $rxIndex).Text)
                $null = Invoke-WeixinActivation $mainHwnd
                if ($run -lt $Runs) { $receiver = Start-P1Receiver $ReceiverScript $rxDir; Set-P1FocusStealFault $receiver $stealMoment }
            }
            # A query fragment leaked into the composer of the open chat is removed; any other draft is left alone.
            try {
                $cs = @{ Handle = $mainHwnd; ProcessId = $script:P1Pid; Title = $script:P1Target }
                $cs.Identity = Get-WeixinNativeSelectedSessionId $cs
                $cc = Get-WeixinSendComposer $cs
                if ($cc.Text.Length -eq 0) { Write-Output '  composer draft after the run: empty' }
                elseif ($cc.Text.Length -lt $Query.Length -and $Query.Contains($cc.Text)) {
                    Write-Output ('  composer draft after the run: leaked query fragment len={0} focused={1}' -f $cc.Text.Length, $cc.Focused)
                    Write-Output ('  fragment cleanup: {0}' -f (Clear-P1OwnDraft $cs $cc.Id $Query -QueryFragment))
                    Initialize-P1OwnInput   # that cleanup sends physical keys of its own
                    Write-Output ('  composer draft after cleanup: len={0}' -f (Get-WeixinSendComposer $cs).Text.Length)
                } else { Write-Output ('  composer draft after the run: len={0} (not query text; left alone)' -f $cc.Text.Length) }
            } catch { Write-Output ('  composer check after the run: {0}' -f $_.Exception.Message) }
            # The watchdog stopped the run because somebody is operating: no further run touches WeChat.
            if ($code -like 'ABORTED*' -or $code -like '*P1_USER_ACTIVE*') { Write-Output '  stopping: input from outside the probe keeps coming'; break }
            # Text in the search box or a panel still open (a disturbed run, or the stale-query precondition): removed the
            # production way under a focus guard.
            $len = -1
            if ($after -match 'len=(-?\d+)') { $len = [int]$Matches[1] }
            if ($len -gt 0 -or (Get-WeixinSearchOverlayHwnd) -ne 0) {
                if (-not (Test-P1ForegroundIsWeixin)) { $null = Invoke-WeixinActivation $mainHwnd }
                Write-Output ('  search box / panel cleanup: {0}' -f (Clear-P1SearchBox $mainHwnd))
            }
        }
    }
} finally {
    Stop-P1Receiver $script:P1LastReceiver   # whatever went wrong, no fixture window is left on the desktop
    if ($null -ne $stub) {
        try { if (-not $stub.HasExited) { $stub.Kill() } } catch {}
        Start-Sleep -Milliseconds 300
        if (Test-Path $stubLog) { Get-Content $stubLog | ForEach-Object { Write-Output ('  stub: ' + $_) } }
    }
    $created = @(Get-ChildItem -Path $env:TEMP -Filter 'weixin-driver-*' -ErrorAction SilentlyContinue | Where-Object { $tempBefore -notcontains $_.Name })
    foreach ($f in $created) { Remove-Item $f.FullName -ErrorAction SilentlyContinue }
    Write-Output ('driver temp artifacts removed={0}' -f $created.Count)
    Restore-P1ClipboardText
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
