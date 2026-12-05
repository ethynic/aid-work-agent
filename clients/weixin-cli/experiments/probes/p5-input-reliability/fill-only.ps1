# INPUT-ONLY body-fill baseline in live WeChat through the production send flow.
# The production message-send.ps1 text is loaded with its commit step (Enter) removed in memory; every other
# step (native search, composer detection, empty-draft guard, vision click point, click, focus check, WM_CHAR
# text, bottom scroll, exact-text check) is the production code. The draft written by the probe is then
# removed and verified empty, also when the flow fails after typing. Nothing is ever submitted to any chat.
# -Fault replays one realistic disturbance at a time; every fault names its business source.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [Parameter(Mandatory)][string]$StubScript,
    [Parameter(Mandatory)][string]$WorkDir,
    [int]$Port = 18766,
    [ValidateSet('helper','group')][string]$Target = 'group',
    [int]$Runs = 1,
    [int]$MinIdleMs = 1500,   # the machine must have been quiet this long, or WeChat is not brought to the front
    [ValidateSet('none','partial_body','partial_unicode','setvalue_wrong','clipboard_hijack','own_draft','focus_steal_after_open','focus_steal_before_text','focus_steal_after_text')]
    [string]$Fault = 'none',
    [string]$ReceiverScript
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
if (-not (Test-Path -LiteralPath $WorkDir)) { New-Item -ItemType Directory -Path $WorkDir | Out-Null }   # the stand-in writes its log here
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
$TargetType = 'other'
if ($Target -eq 'group') { Set-P1TargetGroup; $TargetType = 'group' }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
Install-P1Wrappers
Install-P1SearchWrappers
switch ($Fault) {
    'partial_body' { Set-P1Fault partial_text -DropLast 2 }
    'partial_unicode' { Set-P1Fault fallback_partial }   # the native search stage does not receive the last character of the target name (SetValue disabled, keys fallback)
    'setvalue_wrong' { Set-P1Fault setvalue_wrong }     # the native search stage reads back one character less than the target name
    'clipboard_hijack' { Set-P1Fault clipboard_hijack }   # a Ctrl+V fault: production has no paste any more, the run is expected to pass
    'own_draft' { Set-P1Fault none; $Runs = 2 }
    default { Set-P1Fault none }
}

$sealed = New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')
. ([scriptblock]::Create($sealed.Functions))
Install-P1SendWrappers   # after the production definitions are loaded, so the wrappers stay in effect
Write-Output ('production message-send.ps1 sha256={0} (loaded in memory with the commit step removed)' -f $sealed.OriginalHash)

# The vision stand-in is the only allowed endpoint: drop every direct-call credential and provider override.
foreach ($name in @('AID_WEIXIN_ZHIPU_API_KEY', 'AID_WEIXIN_KIMI_API_KEY', 'AID_WEIXIN_VISION_PROVIDER', 'AID_WEIXIN_PROXY_ERROR')) {
    Remove-Item ('Env:' + $name) -ErrorAction SilentlyContinue
}
$stubLog = Join-Path $WorkDir 'vision-stub.log'
if (Test-Path $stubLog) { Remove-Item $stubLog }
$quote = { param([string]$a) if ($a -match '\s') { '"' + $a + '"' } else { $a } }
$stubArgs = @($StubScript, '--port', [string]$Port, '--log', $stubLog, '--max-seconds', '300') | ForEach-Object { & $quote $_ }
$stub = $null
$listening = $false
# Held for the whole run, including the draft cleanup, so a production send cannot interleave.
$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Assert-P1UserQuiet -MinIdleMs $MinIdleMs
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$stealMoment = @{ focus_steal_after_open = 'after_overlay_click'; focus_steal_before_text = 'after_main_click'; focus_steal_after_text = 'after_text' }[$Fault]
$rxDir = Join-Path $WorkDir 'receiver'
$receiver = $null
function Start-RunReceiver {
    if (-not (Test-Path -LiteralPath $rxDir)) { New-Item -ItemType Directory -Path $rxDir | Out-Null }
    $script:RunReceiver = Start-P1Receiver $ReceiverScript $rxDir
    $script:P1ClickLabel = 'composer'
    Set-P1FocusStealFault $script:RunReceiver $stealMoment
}
if ($stealMoment) {
    if (-not $ReceiverScript) { Write-Output 'focus-steal faults need -ReceiverScript <fixtures\key-receiver.ps1>'; exit 1 }
    Start-RunReceiver
    $receiver = $script:RunReceiver
}
# Production no longer writes the clipboard in the search flow: it is saved and restored only for the Ctrl+V faults,
# so an ordinary run does not put the user's clipboard text into the clipboard history a second time.
$clip = if ($Fault -eq 'clipboard_hijack') { Save-P1ClipboardText } else { [pscustomobject]@{ seq = [P1.Native]::GetClipboardSequenceNumber(); had_text = $false } }
Write-Output ('before: foreground={0} main={1} clipboard_seq={2} had_text={3} idle_ms={4}' -f $fgBefore, $script:P1Main, $clip.seq, $clip.had_text, (Get-P1IdleMs))
try {
    $stub = Start-Process -FilePath 'node.exe' -ArgumentList ($stubArgs -join ' ') -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 40 -and -not $listening; $i++) {
        Start-Sleep -Milliseconds 250
        try { $client = New-Object Net.Sockets.TcpClient; $client.Connect('127.0.0.1', $Port); $client.Close(); $listening = $true } catch {}
    }
    if (-not $listening) { Write-Output 'vision stand-in did not start; abort without touching WeChat' }
    else {
        $env:AID_WEIXIN_SERVER_URL = 'http://127.0.0.1:{0}' -f $Port
        $env:AID_WEIXIN_ACCESS_TOKEN = 'p1-loopback-stub'
        $keptText = ''
        for ($run = 1; $run -le $Runs; $run++) {
            $testText = 'P1-FILL-{0}-{1}' -f $run, (Get-Date -Format 'HHmmss')
            $json = @{ target_name = $script:P1Target; target_type = $TargetType; text = $testText } | ConvertTo-Json -Compress
            [Console]::SetIn((New-Object IO.StringReader($json)))
            $script:P1Session = $null; $script:P1Composer = $null; $script:P1FaultFired = $false
            $null = Read-P1HardStopMarker   # a marker from an earlier run must not count for this one
            $rxIndex = 0
            if ($receiver) { $rxIndex = (Get-P1ReceiverKeySummary $receiver 0).Lines }
            Write-Output ('=== run {0}: fault={1} text={2} target_type={3} ===' -f $run, $Fault, $testText, $TargetType)
            $t0 = Ts
            $out = @(& ([scriptblock]::Create($sealed.Main)))
            $bodyMs = ((Ts) - $t0)
            $driver = @($out | ForEach-Object { [string]$_ } | Where-Object { $_.StartsWith('DRIVER_JSON:') }) | Select-Object -Last 1
            $code = 'no DRIVER_JSON'
            if ($driver) { $j = $driver.Substring(12) | ConvertFrom-Json; $code = if ($j.ok) { 'OK hard_stop={0}' -f $j.data.hard_stop } else { '{0}|{1}' -f $j.code, $j.message } }
            Write-Output ('  result: {0} body_ms={1} fault_fired={2}' -f $code, $bodyMs, $script:P1FaultFired)
            $marker = Read-P1HardStopMarker
            Write-Output ('  hard_stop_marker={0}' -f $(if ($marker) { $marker } else { 'none' }))

            if ($receiver) {
                Stop-P1Receiver $receiver
                Write-Output ('  receiver window received: {0}' -f (Get-P1ReceiverKeySummary $receiver $rxIndex).Text)
                $null = Invoke-WeixinActivation $script:P1Main
            }
            # own_draft: the first run's draft is deliberately left in place for the second run; one cleanup at the end.
            $keepDraft = ($Fault -eq 'own_draft' -and $run -lt $Runs)
            $session = $script:P1Session
            $composerId = $null
            if ($null -ne $script:P1Composer) { $composerId = $script:P1Composer.Id }
            else {
                # The flow failed, possibly after typing: locate the target's composer independently.
                try {
                    $fallback = @{ Handle = $script:P1Main; ProcessId = $script:P1Pid; Title = $script:P1Target }
                    $fallback.Identity = Get-WeixinNativeSelectedSessionId $fallback
                    $found = Get-WeixinSendComposer $fallback
                    if ($found.Text.Length -gt 0) {
                        $session = $fallback; $composerId = $found.Id
                        Write-Output ('  flow failed with text in the composer: len={0} is_probe_prefix={1}' -f $found.Text.Length, $testText.StartsWith($found.Text, [StringComparison]::Ordinal))
                    }
                } catch { Write-Output ('  no composer to clean after the failed flow: {0}' -f $_.Exception.Message) }
            }
            if ($keepDraft) {
                $keptText = $testText
                $pre = Get-WeixinSendComposer $session
                Write-Output ('  draft kept for the next run: same_composer={0} text_is_exact={1} len={2}' -f ($pre.Id -ceq $composerId), ($pre.Text -ceq $testText), $pre.Text.Length)
            } else {
                # own_draft: what is in the composer at the end is the first run's draft, not this run's text.
                $cleanupText = if ($Fault -eq 'own_draft' -and $keptText) { $keptText } else { $testText }
                $cleanup = 'SKIPPED (no probe draft identified)'
                if ($null -ne $composerId) {
                    $pre = Get-WeixinSendComposer $session
                    Write-Output ('  draft before cleanup: same_composer={0} focused={1} text_is_exact={2} len={3}' -f ($pre.Id -ceq $composerId), $pre.Focused, ($pre.Text -ceq $cleanupText), $pre.Text.Length)
                    $cleanup = Clear-P1OwnDraft $session $composerId $cleanupText
                    Initialize-P1OwnInput   # that cleanup sends physical keys of its own
                }
                Write-Output ('  cleanup: {0}' -f $cleanup)
                if ($null -ne $session) {
                    try { $post = Get-WeixinSendComposer $session; Write-Output ('  composer after cleanup: len={0} focused={1}' -f $post.Text.Length, $post.Focused) } catch { Write-Output ('  composer after cleanup: not readable ({0})' -f $_.Exception.Message) }
                }
            }
            Write-Output ('  overlay={0}' -f (Get-WeixinSearchOverlayHwnd))
            if ($receiver -and $run -lt $Runs) { Start-RunReceiver; $receiver = $script:RunReceiver }
        }
    }
} finally {
    Stop-P1Receiver $script:P1LastReceiver   # whatever went wrong, no fixture window is left on the desktop
    Restore-P1ClipboardText
    if ($null -ne $stub) {
        try { if (-not $stub.HasExited) { $stub.Kill() } } catch {}
        Start-Sleep -Milliseconds 300
        if (Test-Path $stubLog) { Get-Content $stubLog | ForEach-Object { Write-Output ('  stub: ' + $_) } }
    }
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
