# Remove the draft an input-only probe left in the composer of the chat that is open now (for example the
# draft left by the Runtime entry probe, whose sealed driver stops before Enter). Only a draft that is a
# prefix of the given probe text is deleted, by Backspace, and re-read. Nothing is typed and nothing is sent.
# ASCII only; Chinese literals are built from code points in p1-lib.ps1.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib,
    [ValidateSet('helper','hani','wayne')][string]$Target = 'hani',
    [Parameter(Mandatory)][string]$ProbeText
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. $Lib
if ($Target -eq 'hani') { Set-P1TargetHani }
if ($Target -eq 'wayne') { $script:P1Target = [string]::Join('', @('W','a','y','n','e','L','u')) }   # the private chat the user named for the Phase 3 tests (2026-12-04)
if ($ProbeText -notmatch '^P1-FILL-[0-9]+-[0-9]+$') { Write-Output 'refuse: probe text must look like P1-FILL-<run>-<time>'; exit 1 }
Initialize-WeixinProbeWin32
Set-WeixinProbeDpiContext
# The production send functions (composer reading included) are loaded from the commit-free in-memory copy.
$sealed = New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')
. ([scriptblock]::Create($sealed.Functions))

$mutex = New-Object Threading.Mutex($false, 'Local\AidWorkAgent.WeixinCli.MessageSend', [ref]$null)
if (-not $mutex.WaitOne(0)) { Write-Output 'BUSY: another weixin send driver is running; abort without touching WeChat'; exit 0 }
$script:P1Main = [int64](Resolve-WeixinMainWindowHwnd)
$script:P1Pid = (Get-WindowIdentityByHwnd $script:P1Main).ProcessId
$fgBefore = [P1.Native]::GetForegroundWindow().ToInt64()
Assert-P1UserQuiet   # when skipped, the draft stays in the composer: run this script again when the machine is idle
try {
    $null = Invoke-WeixinActivation $script:P1Main   # the composer reader requires WeChat in front
    Start-Sleep -Milliseconds 500
    $session = @{ Handle = $script:P1Main; ProcessId = $script:P1Pid; Title = $script:P1Target }
    # Get-WeixinSendComposer itself checks: WeChat in front, selected session identity, chat title is the target.
    $session.Identity = Get-WeixinNativeSelectedSessionId $session
    $composer = Get-WeixinSendComposer $session
    if ($composer.Text.Length -gt 0 -and -not $composer.Focused) {
        # Backspace must go to the composer: give it the keyboard focus and verify before anything is sent.
        $el = @(Get-WeixinNativeElements $script:P1Main ([Windows.Automation.AutomationElement]::AutomationIdProperty) 'chat_input_field' |
            Where-Object { $_.Current.ProcessId -eq $script:P1Pid -and $_.Current.ClassName -ceq 'mmui::ChatInputField' }) | Select-Object -First 1
        if ($el) { $el.SetFocus(); Start-Sleep -Milliseconds 500 }
        $composer = Get-WeixinSendComposer $session
        Write-Output ('composer focus requested: focused={0}' -f $composer.Focused)
    }
    $isPrefix = $ProbeText.StartsWith($composer.Text, [StringComparison]::Ordinal)
    Write-Output ('draft found in the target chat: len={0} focused={1} is_probe_prefix={2} is_exact={3}' -f $composer.Text.Length, $composer.Focused, $isPrefix, ($composer.Text -ceq $ProbeText))
    if ($composer.Text.Length -eq 0) { Write-Output 'nothing to clean' }
    elseif (-not $isPrefix) { Write-Output 'LEFT: the draft is not probe text; not touched' }
    else {
        $result = Clear-P1OwnDraft $session $composer.Id $ProbeText
        Write-Output ('cleanup: {0}' -f $result)
        $after = Get-WeixinSendComposer $session
        Write-Output ('composer after cleanup: len={0} focused={1}' -f $after.Text.Length, $after.Focused)
    }
} catch { Write-Output ('clear-probe-draft: {0}' -f $_.Exception.Message) }
finally {
    Write-Output ('foreground restored: {0}' -f (Restore-P1Foreground $fgBefore @('Weixin')))
    [void]$mutex.ReleaseMutex()
    $mutex.Dispose()
}
