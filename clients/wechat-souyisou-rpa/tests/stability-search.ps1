[CmdletBinding()]
param(
    [ValidateRange(1,200)][int]$Count = 50,
    # 每行「协会名[|人名]」；# 开头为注释。缺省用内置 50 个全国性行业协会名。
    [string]$QueryFile,
    [ValidateSet('auto','invoke','keys','legacy')][string]$OpenTrigger = 'auto',
    [string]$PersonName = '秘书长',
    # 缺省遇失败即停；显式传入后继续跑完并汇总。
    [switch]$ContinueOnFailure,
    [string]$ReportDirectory,
    [ValidateRange(0,10000)][int]$IntervalMilliseconds = 400
)

# 微信搜一搜稳定性压测（开发工具，不打包、不进正式入口）。
# 每轮启动独立 powershell 进程走正式入口 -Command search -Execute，
# 单轮判定走权威 lib 的 Get-WeixinStabilityRoundVerdict（退出码/ok/session_closed/
# 解密正文 Test-SearchResultReady/与既往轮正文互不相同）。
# 入口脚本自身持有 RPA 互斥量；本脚本不持有它，因此不可与其它搜一搜调用并发。
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$entryScript = Join-Path $repoRoot 'clients\association-client-cli\scripts\wechat-souyisou.ps1'
$libScript = Join-Path $repoRoot 'clients\association-client-cli\scripts\wechat-souyisou-lib.ps1'
if (-not (Test-Path -LiteralPath $entryScript)) { throw 'STABILITY_ENTRY_SCRIPT_MISSING' }
. $libScript

$defaultQueries = @(
    '中国钢铁工业协会','中国煤炭工业协会','中国机械工业联合会','中国石油和化学工业联合会',
    '中国轻工业联合会','中国纺织工业联合会','中国建筑材料联合会','中国有色金属工业协会',
    '中国电力企业联合会','中国汽车工业协会','中国船舶工业行业协会','中国包装联合会',
    '中国家用电器协会','中国软件行业协会','中国互联网协会','中国通信企业协会',
    '中国银行业协会','中国保险行业协会','中国证券业协会','中国证券投资基金业协会',
    '中国注册会计师协会','中华全国律师协会','中国医药企业管理协会','中国医疗器械行业协会',
    '中国中药协会','中国化学制药工业协会','中国建筑业协会','中国房地产业协会',
    '中国物业管理协会','中国旅游协会','中国饭店协会','中国烹饪协会',
    '中国连锁经营协会','中国百货商业协会','中国物流与采购联合会','中国快递协会',
    '中国航空运输协会','中国道路运输协会','中国港口协会','中国畜牧业协会',
    '中国渔业协会','中国食品工业协会','中国酒业协会','中国乳制品工业协会',
    '中国乐器协会','中国家具协会','中国陶瓷工业协会','中国造纸协会',
    '中国印刷技术协会','中国皮革协会'
)

$queryRounds = @()
if ($QueryFile) {
    if (-not (Test-Path -LiteralPath $QueryFile)) { throw 'STABILITY_QUERY_FILE_MISSING' }
    $queryLines = @(Get-Content -LiteralPath $QueryFile -Encoding UTF8 |
        ForEach-Object { $_.Trim() } |
        Where-Object { $_ -and -not $_.StartsWith('#') })
    if ($queryLines.Count -eq 0) { throw 'STABILITY_QUERY_FILE_EMPTY' }
    foreach ($line in $queryLines) {
        $parts = $line -split '\|'
        $roundPerson = $PersonName
        if ($parts.Length -gt 1 -and $parts[1].Trim()) { $roundPerson = $parts[1].Trim() }
        $queryRounds += [pscustomobject]@{
            Association = $parts[0].Trim(); Person = $roundPerson
        }
    }
} else {
    foreach ($name in $defaultQueries) {
        $queryRounds += [pscustomobject]@{ Association = $name; Person = $PersonName }
    }
}
$roundsToRun = @($queryRounds | Select-Object -First $Count)
if ($roundsToRun.Count -lt $Count) {
    Write-Warning ("query rounds (" + $roundsToRun.Count + ") fewer than -Count " + $Count + "; running all available")
}

if (-not $ReportDirectory) {
    $ReportDirectory = Join-Path ([IO.Path]::GetTempPath()) (
        'wechat-stability-' + [DateTimeOffset]::Now.ToString('yyyyMMdd-HHmmss'))
}
New-Item -ItemType Directory -Path $ReportDirectory -Force | Out-Null
$roundsRoot = Join-Path $ReportDirectory 'rounds'
New-Item -ItemType Directory -Path $roundsRoot -Force | Out-Null

Write-Output ("stability-search: total=" + $roundsToRun.Count + " trigger=" + $OpenTrigger + " report=" + $ReportDirectory)
$roundResults = @()
$previousTexts = @()
$stoppedOnFailure = $false
for ($i = 0; $i -lt $roundsToRun.Count; $i++) {
    if ($i -gt 0 -and $IntervalMilliseconds -gt 0) {
        Start-Sleep -Milliseconds $IntervalMilliseconds
    }
    $round = $roundsToRun[$i]
    $roundDirectory = Join-Path $roundsRoot ('round-' + ($i + 1).ToString('00'))
    New-Item -ItemType Directory -Path $roundDirectory -Force | Out-Null
    $arguments = @(
        '-NoProfile','-ExecutionPolicy','Bypass','-File',$entryScript,
        '-Command','search','-Execute',
        '-AssociationName',$round.Association,'-PersonName',$round.Person,
        '-ArtifactDirectory',$roundDirectory,
        '-OpenTrigger',$OpenTrigger
    )
    $clock = [Diagnostics.Stopwatch]::StartNew()
    # PS 5.1 下 2>&1 合并子进程 stderr 会受 Stop 偏好影响，临时放宽。
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & powershell.exe @arguments 2>&1
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    $clock.Stop()
    $payload = $null
    $outputLines = @($output | ForEach-Object { [string]$_ } | Where-Object { $_.Trim() })
    if ($outputLines.Count -gt 0) {
        try { $payload = $outputLines[-1] | ConvertFrom-Json } catch { $payload = $null }
    }
    # 解密本轮列表正文：判据要求正文经 Test-SearchResultReady（含完整查询词）。
    $plainText = ''
    if ($payload -and $payload.artifact_ref) {
        $artifactRef = [string]$payload.artifact_ref
        if ($artifactRef -and (Test-Path -LiteralPath $artifactRef)) {
            try { $plainText = [string]((Unprotect-EvidenceArtifact $artifactRef).text) } catch { $plainText = '' }
        }
    }
    $query = New-SearchQuery $round.Association $round.Person
    $verdict = Get-WeixinStabilityRoundVerdict `
        $exitCode $payload $plainText $query $round.Association $round.Person `
        $previousTexts
    if ($verdict -eq 'pass') { $previousTexts += $plainText }
    $openPath = $null; $ctrlfSends = $null; $submitMethod = $null
    $hostingMode = $null; $focusRestoredCount = $null
    if ($payload -and $payload.open_diagnostics) {
        $openPath = [string]$payload.open_diagnostics.path
        $ctrlfSends = $payload.open_diagnostics.ctrlf_sends
        $hostingMode = $payload.open_diagnostics.hosting
        $focusRestoredCount = $payload.open_diagnostics.focus_restored
    }
    if ($payload -and $payload.input_diagnostics) {
        $submitMethod = [string]$payload.input_diagnostics.submit_method
    }
    $errorCode = $null; $failureStage = $null
    $openDiagnosticsPayload = $null; $inputDiagnosticsPayload = $null; $copySummaryPayload = $null
    if ($payload) {
        if ($payload.error_code) { $errorCode = [string]$payload.error_code }
        if ($payload.stage) { $failureStage = [string]$payload.stage }
        # 诊断对象只含计数/布尔/枚举/毫秒，整包进 rounds 条目便于定位根因。
        if ($payload.open_diagnostics) { $openDiagnosticsPayload = $payload.open_diagnostics }
        if ($payload.input_diagnostics) { $inputDiagnosticsPayload = $payload.input_diagnostics }
        if ($payload.copy_summary) { $copySummaryPayload = $payload.copy_summary }
    }
    # 该轮 stdout 末行 JSON 原样存档（不含正文），供对照正式输出协议与复盘。
    if ($outputLines.Count -gt 0) {
        $outputLines[-1] |
            Set-Content -LiteralPath (Join-Path $roundDirectory 'result.json') -Encoding UTF8
    }
    $roundResults += [pscustomobject]@{
        index = ($i + 1)
        association = $round.Association
        verdict = $verdict
        exit_code = $exitCode
        duration_ms = [int]$clock.ElapsedMilliseconds
        open_path = $openPath
        ctrlf_sends = $ctrlfSends
        submit_method = $submitMethod
        error_code = $errorCode
        stage = $failureStage
        open_diagnostics = $openDiagnosticsPayload
        input_diagnostics = $inputDiagnosticsPayload
        copy_summary = $copySummaryPayload
        artifact_directory = $roundDirectory
    }
    Write-Output ("round {0,3} {1,-22} {2,6}ms path={3} ctrlf={4} submit={5} hosting={6} focus={7}" -f `
        ($i + 1), $verdict, [int]$clock.ElapsedMilliseconds, $openPath, $ctrlfSends, $submitMethod,
        $hostingMode, $focusRestoredCount)
    if ($verdict -ne 'pass') {
        Write-Output ("  failure: error_code={0} stage={1} assoc={2} artifacts={3}" -f `
            $errorCode, $failureStage, $round.Association, $roundDirectory)
        if (-not $ContinueOnFailure) { $stoppedOnFailure = $true; break }
    }
}

$passCount = @($roundResults | Where-Object { $_.verdict -eq 'pass' }).Count
$failCount = $roundResults.Count - $passCount
$durations = @($roundResults | ForEach-Object { [int]$_.duration_ms } | Sort-Object)
$durationP50 = 0; $durationMax = 0
if ($durations.Count -gt 0) {
    $durationP50 = [int]$durations[[int][math]::Floor(($durations.Count - 1) / 2)]
    $durationMax = [int]$durations[$durations.Count - 1]
}
$failureReasons = @{}
foreach ($result in $roundResults) {
    if ($result.verdict -ne 'pass') {
        $reasonKey = [string]$result.verdict
        $failureReasons[$reasonKey] = 1 + [int]$failureReasons[$reasonKey]
    }
}
$summary = [pscustomobject]@{
    total = $roundResults.Count
    pass = $passCount
    fail = $failCount
    stopped_on_failure = $stoppedOnFailure
    open_trigger = $OpenTrigger
    duration_p50_ms = $durationP50
    duration_max_ms = $durationMax
    failure_reasons = $failureReasons
    rounds = $roundResults
    generated_at = [DateTimeOffset]::Now.ToString('o')
}
$reportPath = Join-Path $ReportDirectory 'stability-report.json'
$summary | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportPath -Encoding UTF8

Write-Output ""
Write-Output ("RESULT total={0} pass={1} fail={2} p50={3}ms max={4}ms" -f `
    $roundResults.Count, $passCount, $failCount, $durationP50, $durationMax)
Write-Output ("report: " + $reportPath)
if ($failCount -gt 0) { exit 1 }
exit 0
