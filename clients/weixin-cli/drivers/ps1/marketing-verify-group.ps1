param()
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $PSScriptRoot '_common.ps1')
. (Join-Path $PSScriptRoot 'native-messages.ps1')
. (Join-Path $PSScriptRoot 'native-session-search.ps1')
. (Join-Path $PSScriptRoot 'marketing-account.ps1')

Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WeixinCli.MarketingVerifyGroup' -Body {
    try { $request = [Console]::In.ReadToEnd() | ConvertFrom-Json }
    catch { Throw-DriverError 'UI_CHANGED' '微信群聊核验请求格式不可用' }
    $targetName = [string]$request.target_name
    if ([string]::IsNullOrWhiteSpace($targetName) -or $targetName.Length -gt 128 -or $targetName -match '[\x00-\x1f\x7f]') {
        Throw-DriverError 'UI_CHANGED' '微信群聊核验请求格式不可用'
    }
    $session = Open-WeixinNativeSearchTarget -TargetName $targetName -TargetType 'group' -VerifyGroupCandidate
    $account = Get-WeixinMarketingAccountFingerprint $session
    return @{ target_name = $session.Title; target_type = 'group'; account_fingerprint = $account }
}
