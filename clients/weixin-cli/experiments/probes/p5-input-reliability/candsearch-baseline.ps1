# Candidate-search baseline: execute the UNMODIFIED body of the production chat-search.ps1 with a loopback
# vision stand-in. Only the file header (param block + library include) is skipped because the library is
# already loaded and the arguments are provided by this harness. Read-only for the business: it types the
# query into the WeChat search box, never opens a chat and never sends.
# -Fault replays one realistic disturbance at a time; every fault names its business source.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [Parameter(Mandatory)][string]$StubScript,
    [Parameter(Mandatory)][string]$WorkDir,
    [int]$Port = 18765,
    [ValidateSet('helper','hani')][string]$Target = 'helper',
    [ValidateSet('none','partial_query','stale_query','focus_steal_after_click')][string]$Fault = 'none',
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
if ($Target -eq 'hani') { Set-P1TargetHani; $SearchType = 'group' }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
# The composer reader lives in message-send.ps1: load the production functions from the commit-free copy.
. ([scriptblock]::Create((New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')).Functions))
if ($Fault -eq 'partial_query') { Set-P1Fault partial_text -DropLast 1 } else { Set-P1Fault none }

$driverFile = Join-Path $DriverDir 'chat-search.ps1'
$raw = [IO.File]::ReadAllText($driverFile, [Text.Encoding]::UTF8).TrimStart([char]0xFEFF)
$marker = "Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WeixinCli.ChatSearch'"
$index = $raw.IndexOf($marker, [StringComparison]::Ordinal)
if ($index -lt 0) { Write-Output 'chat-search.ps1 layout changed: marker not found'; exit 1 }
$prefix = $raw.Substring(0, $index)
$body = $raw.Substring($index)
$prefixStatements = @($prefix -split "`r?`n" | Where-Object { $_.Trim() -and -not $_.Trim().StartsWith('#') })
Write-Output ('driver sha256={0}' -f (Get-FileHash -Algorithm SHA256 -Path $driverFile).Hash.ToLower())
Write-Output ('skipped header statements={0}: {1}' -f $prefixStatements.Count, (($prefixStatements | ForEach-Object { ($_.Trim() -split ' ')[0..1] -join ' ' }) -join ' | '))
if ($prefixStatements.Count -ne 9) { Write-Output 'chat-search.ps1 header has unexpected statements; refuse to run'; exit 1 }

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
if ($Fault -eq 'focus_steal_after_click') {
    if (-not $ReceiverScript) { Write-Output 'focus-steal faults need -ReceiverScript <fixtures\key-receiver.ps1>'; exit 1 }
    $rxDir = Join-Path $WorkDir 'receiver'
    if (-not (Test-Path -LiteralPath $rxDir)) { New-Item -ItemType Directory -Path $rxDir | Out-Null }
    $receiver = Start-P1Receiver $ReceiverScript $rxDir
    $script:P1ClickLabel = 'search box'
    Set-P1FocusStealFault $receiver 'after_main_click'
}
$clip = Save-P1ClipboardText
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
            $out = @(& ([scriptblock]::Create($body)))
            $driver = @($out | ForEach-Object { [string]$_ } | Where-Object { $_.StartsWith('DRIVER_JSON:') }) | Select-Object -Last 1
            $code = 'no DRIVER_JSON'
            if ($driver) { $j = $driver.Substring(12) | ConvertFrom-Json; $code = if ($j.ok) { 'OK items={0}' -f @($j.data.items).Count } else { '{0}|{1}' -f $j.code, $j.message } }
            Write-Output ('  result: {0} body_ms={1} fault_fired={2}' -f $code, ((Ts) - $t0), $script:P1FaultFired)
            foreach ($line in $out) { if ([string]$line -notlike 'DRIVER_JSON*') { $s = [string]$line; if ($s.Length -gt 300) { $s = $s.Substring(0, 300) + '...' }; Write-Output ('  out: ' + $s) } }
            Start-Sleep -Milliseconds 400
            $after = Get-P1SearchEditState $mainHwnd
            Write-Output ('after: search_edit {0} overlay={1}' -f $after, (Get-WeixinSearchOverlayHwnd))
            if ($receiver) {
                Stop-P1Receiver $receiver
                Write-Output ('  receiver window received: {0}' -f (Get-P1ReceiverKeySummary $receiver $rxIndex).Text)
                $null = Invoke-WeixinActivation $mainHwnd
                if ($run -lt $Runs) { $receiver = Start-P1Receiver $ReceiverScript $rxDir; Set-P1FocusStealFault $receiver 'after_main_click' }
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
                    Write-Output ('  composer draft after cleanup: len={0}' -f (Get-WeixinSendComposer $cs).Text.Length)
                } else { Write-Output ('  composer draft after the run: len={0} (not query text; left alone)' -f $cc.Text.Length) }
            } catch { Write-Output ('  composer check after the run: {0}' -f $_.Exception.Message) }
            # A partial residue in the search box only arises from a disturbed run: removed under a focus guard.
            $len = -1
            if ($after -match 'len=(-?\d+)') { $len = [int]$Matches[1] }
            if ($len -gt 0 -and $len -lt $Query.Length) { Write-Output ('  search box residue cleanup: {0}' -f (Clear-P1SearchBox $mainHwnd)) }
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
