param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference = 'Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $DriverDir 'message-send.ps1'),[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
$main=$ast.FindAll({param($a) $a -is [Management.Automation.Language.CommandAst] -and $a.GetCommandName() -eq 'Invoke-DriverMain'},$true)[0]
$body=($main.CommandElements | Where-Object {$_ -is [Management.Automation.Language.ScriptBlockExpressionAst]} | Select-Object -First 1).ScriptBlock.GetScriptBlock()
. (Join-Path $DriverDir '_send-points.ps1')
foreach ($name in @('Test-WeComTextSessionId', 'Get-WeComTextTitleKey')) {
    $fn = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name }, $true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$paste = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Send-WeComComposerText' }, $true)
class SyntheticUnicodeInput {
    static [bool] TypePlainUnicode([IntPtr]$Target,[IntPtr]$Focus,[string]$Value) {
        [void]$script:actions.Add('unicode:'+$Value)
        return $true
    }
}
. ([scriptblock]::Create($paste.Extent.Text.Replace('[WeComForegroundInput]', '[SyntheticUnicodeInput]')))
Add-Type @'
public static class WeComWin32 {
    public static uint GetDpiForWindow(System.IntPtr hwnd) { return 96; }
    public static System.IntPtr GetForegroundWindow() { return (System.IntPtr)101; }
    public static uint GetClipboardSequenceNumber() { return 10; }
    public static System.IntPtr GetClipboardOwner() { return (System.IntPtr)202; }
}
'@
function Assert-True($Value,[string]$Why) { if (-not $Value) { throw $Why } }
function Resolve-WeComMainWindow { return 101 }
function Get-WeComWindowInfo { param($Hwnd) return @{Hwnd=101;X=100;Y=200;W=1000;H=800} }
function Get-WeComCachedPoints { param($Hwnd)
    if ($script:cache) { return @{x=440;y=38;input_x=550;input_y=710;cache_path=$script:cachePath;source='cache'} }
    return $null
}
function Invoke-WeComCalibration { param($SelfName,$ArtifactDir)
    [void]$script:actions.Add('calibrate:'+$SelfName)
    if ($CalibrationFails) { Throw-DriverError 'UI_CHANGED' 'synthetic calibration failure' }
    $script:cache=$true
    return @{x=440;y=38;input_x=550;input_y=710;cache_path=$script:cachePath;source='glm'}
}
function Open-WeComNamedChat { param($Hwnd,$Name,[switch]$AfterColdCalibration,[switch]$CachedTextSend)
    [void]$script:actions.Add('search:'+$Name)
    $script:coldSearchRecovery = $AfterColdCalibration.IsPresent
    $script:cachedTextNavigation = $CachedTextSend.IsPresent
}
function Get-WeComCopiedTitle { param($Hwnd,$Section,$Point)
    [void]$script:actions.Add('copy-title');return $script:title }
function Set-WeComTextSendForeground { param($Hwnd) [void]$script:actions.Add('activate') }
function Enter-WeComTextComposer { param($Main,$Point)
    # A new driver process must load the real input type before the first click.
    [void][WeComForegroundInput]
    [void]$script:actions.Add('click-input')
    return $true
}
function Test-WeComTextComposerFocus { param($Main,$Point,$Editor,[switch]$AllowSelection) $Editor.focus=101; return $true }
function Test-WeComComposerEmpty { [void]$script:actions.Add('confirm-empty'); return $true }
function Set-Clipboard { param($Value) [void]$script:actions.Add('clipboard:'+$Value) }
function Test-WeComClipboardSource { param($Sequence,$Owner) return ($Sequence -eq 10 -and $Owner -eq [IntPtr]202) }
function Wait-WeComPasteClipboardText { param($Expected,$Sequence,$Owner,$Clock)
    Assert-True ($Expected -ceq $Text -and (Test-WeComClipboardSource $Sequence $Owner)) 'paste proof must use this text and clipboard source'
}
function Send-WeComTextComposerKey { param($Main,$Point,$Editor,$Vk,[switch]$Control,[switch]$AllowSelection)
    if ($Vk -eq 0x2E) { [void]$script:actions.Add('clear') }
    if ($Vk -eq 0x56) { [void]$script:actions.Add('paste') }
    return $true
}
function Confirm-WeComComposerText { param($Hwnd,$Main,$Point,$Editor,$Expected,$Clock,$Trace,[int]$Attempt,[switch]$CaptureFailure)
    [void]$script:actions.Add('verify-composer')
    return $true
}
function Send-WeComPostedKey { param($Hwnd,$Vk) [void]$script:actions.Add('close-selection') }
function Test-WeComSearchWindowUnchanged { param($Before,$After) return $true }
function Write-WeComTextSendTrace { param($Clock,$Phase) }
function Send-WeComEnter { param($Hwnd,[switch]$PassThru) [void]$script:actions.Add('enter'); if ($PassThru) { return @{down=$true;up=$true} } }
function Start-Sleep { param($Milliseconds) }
function Throw-DriverError { param($Code,$Message) throw ('WECOMDRIVE|'+$Code+'|'+$Message) }
function Write-DriverLog { param($Message) }
function Run-Scenario([bool]$Cached,[string]$Title,[string]$Text='hello',[string]$Name='Peer',[bool]$AllowPlain=$false,[switch]$CalibrationFails) {
    $script:actions=New-Object Collections.ArrayList
    $script:cache=$Cached;$script:title=$Title
    $script:coldSearchRecovery = $false
    $script:cachedTextNavigation = $false
    $TargetName=$Name;$Subtitle='';$Section='contact';$SelfName='Self';$ArtifactDir=$env:TEMP
    $AllowPlainWechatTitle=$AllowPlain
    $SkipVerify=$true
    $result=$null;$failure=''
    try { $result=& $body } catch { $failure=$_.Exception.Message }
    return @{result=$result;failure=$failure;actions=@($script:actions.ToArray());coldSearchRecovery=$script:coldSearchRecovery}
}
$script:cachePath=Join-Path $env:TEMP ('wecom-send-test-'+[guid]::NewGuid().ToString('N')+'.json')
try {
    Set-Content -LiteralPath $script:cachePath -Value '{}' -Encoding UTF8
    $r=Run-Scenario $true 'Peer'
    Assert-True ($r.failure -eq '') "cached send should complete: $($r.failure)"
    Assert-True (@($r.actions | Where-Object {$_ -like 'calibrate:*'}).Count -eq 0) 'valid cache must skip model calibration'
    Assert-True ($script:cachedTextNavigation -and -not $r.coldSearchRecovery) 'only a cached text send may shorten navigation'
    Assert-True (($r.actions -join ',') -eq 'activate,search:Peer,copy-title,click-input,confirm-empty,unicode:hello,verify-composer,close-selection,enter') 'foreground and title must be confirmed before input, and the composer before Enter'
    $r=Run-Scenario $false 'Peer' ('line1'+[Environment]::NewLine+'line2')
    Assert-True ($r.failure -eq '') 'missing cache should calibrate and then send'
    Assert-True ($r.actions[0] -eq 'activate' -and $r.actions[1] -eq 'calibrate:Self') 'calibration must use verified self display name after activation'
    Assert-True ($r.coldSearchRecovery -and -not $script:cachedTextNavigation -and $r.actions[2] -eq 'search:Peer') 'cold recovery retains the original waits'
    Assert-True (@($r.actions | Where-Object {$_ -eq 'paste'}).Count -eq 1) 'multiline also pastes once'
    $r=Run-Scenario $false 'Peer' -CalibrationFails
    Assert-True ($r.failure -ceq 'WECOMDRIVE|UI_CHANGED|synthetic calibration failure' -and
        ($r.actions -join ',') -ceq 'activate,calibrate:Self' -and -not $r.coldSearchRecovery) (
        'failed calibration must preserve its original error without navigating to the target')
    $r=Run-Scenario $true 'Peer' 'hello' 'Peer@微信' $true
    Assert-True ($r.failure -eq '' -and $r.actions -contains 'enter') 'a proven unique WeChat target may send when double-click copied only the name'
    Assert-True (Test-Path -LiteralPath $script:cachePath) 'a valid plain title must preserve calibration'
    $r=Run-Scenario $true 'Peer' 'hello' 'Peer@微信'
    Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_AMBIGUOUS|*') 'an unproven plain title must reject before input'
    Assert-True ($r.actions -notcontains 'click-input' -and $r.actions -notcontains 'enter') 'same-name plain title must not affect another conversation'
    Assert-True (Test-Path -LiteralPath $script:cachePath) 'ambiguity does not invalidate the proven coordinates'
    $r=Run-Scenario $true 'Peer @微信' 'hello' 'Peer@微信'
    Assert-True ($r.failure -eq '' -and $r.actions -contains 'enter') 'an explicitly marked title remains valid without a plain-name grant'
    $r=Run-Scenario $true 'Wrong'
    Assert-True ($script:cachedTextNavigation -and ($r.actions -join ',') -eq 'activate,search:Peer,copy-title') 'early navigation still requires the complete title before touching the composer'
    Assert-True ($r.failure -like 'WECOMDRIVE|TARGET_NOT_FOUND|*') 'wrong title must reject before input'
    Assert-True ($r.failure -cnotmatch 'Wrong') 'wrong title must not disclose the other conversation in the error'
    Assert-True (@($r.actions | Where-Object {$_ -eq 'clear' -or $_ -eq 'enter'}).Count -eq 0) 'wrong title must not clear or send'
    Assert-True (-not (Test-Path -LiteralPath $script:cachePath)) 'unmatched title invalidates cached coordinates for next calibration'
} finally {
    if (Test-Path -LiteralPath $script:cachePath) { Remove-Item -LiteralPath $script:cachePath -Force }
}
Write-Output 'PS_INPUT_LOCATOR_OK'
