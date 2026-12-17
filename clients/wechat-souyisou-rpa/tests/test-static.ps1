$ErrorActionPreference = 'Stop'
# 离线测试会走到模拟的失败分支（外部 Judge 失败、SendInput 部分投递）和 dry run，它们都写
# 诊断日志。把临时目录指到独立位置，避免模拟行混进真机排查用的 %TEMP%\wechat_diag.log；
# dry run 子进程继承该环境变量。
$testTempDir = Join-Path ([IO.Path]::GetTempPath()) ('wechat-rpa-test-static-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $testTempDir)
$env:TEMP = $testTempDir
$env:TMP = $testTempDir
$root = Split-Path -Parent $PSScriptRoot
$entry = Join-Path $root 'scripts\wechat-souyisou.ps1'
$lib = Join-Path $root 'scripts\wechat-souyisou-lib.ps1'
. $lib

function Assert($condition, $message) { if (-not $condition) { throw $message } }
foreach ($file in @($entry,$lib)) {
    $tokens=$null; $errors=$null
    [void][Management.Automation.Language.Parser]::ParseFile($file,[ref]$tokens,[ref]$errors)
    Assert ($errors.Count -eq 0) "AST failed: $file $($errors[0])"
}
$entryText = Get-Content -LiteralPath $entry -Encoding UTF8 -Raw
Assert ($entryText -notmatch '(?im)\$pid\s*=') 'must not overwrite PowerShell read-only $PID'
Assert ($entryText -notmatch '(?im)^\s*\$keys\s*=\s*@\{') 'virtual key map must not shadow Invoke-SafeKeyChord Keys parameter'
# list_judge OUT 诊断行的 reason 是大模型判定理由，会原样引用网页上的联系
# 电话；写入前必须把连续 5 位及以上数字串替换成固定占位。
$listJudgeOutIndex = $entryText.IndexOf('list_judge OUT:', [StringComparison]::Ordinal)
Assert ($listJudgeOutIndex -ge 0) 'list_judge OUT diagnostic line exists'
$listJudgeOutLineStart = $entryText.LastIndexOf('Add-Content', $listJudgeOutIndex, [StringComparison]::Ordinal)
$listJudgeOutLineEnd = $entryText.IndexOf("`r`n", $listJudgeOutIndex, [StringComparison]::Ordinal)
$listJudgeOutLine = $entryText.Substring($listJudgeOutLineStart, $listJudgeOutLineEnd - $listJudgeOutLineStart)
Assert (
    $listJudgeOutLineStart -ge 0 -and $listJudgeOutLineEnd -gt $listJudgeOutLineStart -and
    $listJudgeOutLine.Contains('reason=$listJudgeDiagReason') -and
    -not $listJudgeOutLine.Contains('$($listJudge.reason)')
) 'list_judge OUT diagnostic writes the digit-masked reason'
$maskCodeStart = $entryText.LastIndexOf('$listJudgeDiagReason = ', $listJudgeOutLineStart, [StringComparison]::Ordinal)
Assert (
    $maskCodeStart -ge 0 -and
    $entryText.Substring($maskCodeStart, $listJudgeOutLineStart - $maskCodeStart).Contains(
        "[regex]::Replace([string]`$listJudge.reason, '\d{5,}', '#####')")
) 'list_judge OUT diagnostic masks digit runs of 5 or more in the reason'
Assert ((Get-Content -LiteralPath $lib -Encoding UTF8 -Raw) -match `
    '\$Checked\s+-ge\s+\$Limit\s+-and\s+\$Failures\s+-eq\s+0') `
    'not_found requires every limited detail to succeed'
Assert ((Get-MobileCandidates '王承展 18511597486').Count -eq 1) 'mobile extraction'
$validJudgeResult = [pscustomobject]@{
    matched=$true;person_name='王承展';mobile='18511597486'
    evidence_quote='王承展 18511597486';confidence=1.0;reason='same line'
}
Assert (Test-JudgeResult $validJudgeResult '王承展 18511597486' '王承展') 'judge validation'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='13900000000';evidence_quote='王承展 13900000000';confidence=1.0;reason='same line'}) '王承展 18511597486' '王承展')) 'hallucination rejected'
# 删除 evidence_quote 逐字校验后，LLM 的归属判断不再被二次否决：
# 只要手机号在原文中出现且格式合法即接受，'其他人 13900000000' 不再导致拒绝。
Assert (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='13900000000';evidence_quote='王承展 13900000000';confidence=1.0;reason='same line'}) "王承展`n其他人 13900000000" '王承展') 'model binding accepted without verbatim quote check'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='18511597486';evidence_quote='王承展 18511597486';confidence='1';reason='same line'}) '王承展 18511597486' '王承展')) 'judge confidence type is strict'
$repeatedSemanticEvidence = @'
结果一 刘甲、陈戟 联系电话 13912345678
结果二 联系人陈乙、陈戟 电话 13912345678
结果三 刘丙 陈戟 联系电话：13912345678
'@
$repeatedSemanticResult = [pscustomobject]@{
    matched=$true;person_name='陈戟';mobile='13912345678'
    evidence_quote='结果三 刘丙 陈戟 联系电话：13912345678'
    confidence=0.91;reason='llm_repeated_independent_binding'
}
Assert (Test-JudgeResult $repeatedSemanticResult $repeatedSemanticEvidence '陈戟') 'semantic repeated evidence preserves exact quote contract'
$malformedExternal = Invoke-EvidenceJudge '王承展 18511597486' '协会' '王承展' {
    [pscustomobject]@{matched=$false}
}
Assert ($malformedExternal.inconclusive -eq $true) 'malformed external schema is inconclusive'
$failedJudge = Invoke-EvidenceJudge '王承展 18511597486' '协会' '王承展' { throw 'provider down' }
Assert ($failedJudge.inconclusive -eq $true) 'provider failure is inconclusive'
$pythonExecutable = (Get-Command python.exe -ErrorAction Stop).Source
$externalCode = "import sys,json;p=json.load(sys.stdin);assert sys.argv[1]=='value with spaces & `"quotes`"';print(json.dumps({'matched':True,'person_name':p['person_name'],'mobile':'18511597486','evidence_quote':p['person_name']+' 18511597486','confidence':1,'reason':'ok'},ensure_ascii=False))"
$externalJudge = New-ExternalJudge $pythonExecutable @(
    '-c', $externalCode, 'value with spaces & "quotes"'
) 5000
$externalResult = & $externalJudge ([pscustomobject]@{
    association_name='协会'; person_name='王承展'; text='王承展 18511597486'
})
Assert ($externalResult.person_name -eq '王承展') 'external judge UTF-8 stdin/stdout'
Assert (Test-JudgeResult $externalResult '王承展 18511597486' '王承展') 'external judge evidence validation'
$strictUtf8Helper = Join-Path $PSScriptRoot 'utf8-stdin-helper.py'
$strictUtf8Judge = New-ExternalJudge $pythonExecutable @($strictUtf8Helper) 5000
$previousConsoleInputEncoding = [Console]::InputEncoding
try {
    [Console]::InputEncoding = [Text.Encoding]::ASCII
    $strictUtf8Result = & $strictUtf8Judge ([pscustomobject]@{
        association_name='中国缝制机械协会'
        person_name='陈戟'
        text="第一行`n第二行　陈戟 13912345678"
    })
    Assert ([Console]::InputEncoding.CodePage -eq [Text.Encoding]::ASCII.CodePage) 'external judge restores caller console encoding'
} finally {
    [Console]::InputEncoding = $previousConsoleInputEncoding
}
Assert ($strictUtf8Result.reason -eq 'utf8_roundtrip') 'external judge reads strict UTF-8 Chinese JSON independent of console encoding'
Assert (Test-JudgeResult $strictUtf8Result "第一行`n第二行　陈戟 13912345678" '陈戟') 'UTF-8 roundtrip preserves newline full-width space and evidence'
$libText = Get-Content -LiteralPath $lib -Encoding UTF8 -Raw
Assert ($libText -match 'StandardInputEncoding') 'modern runtime stdin encoding is configured when supported'
Assert ($libText -match '\$stdin\.BaseStream\.Write\(\$stdinBytes') 'legacy Windows PowerShell writes explicit UTF-8 stdin bytes'
Assert ($libText -match '\[Console\]::InputEncoding\s*=\s*\$previousInputEncoding') 'legacy preamble compatibility restores console encoding'
$timeoutJudge = New-ExternalJudge $pythonExecutable @('-c','import time;time.sleep(2)') 50
$timeoutStopped = [Diagnostics.Stopwatch]::StartNew()
$timeoutCode = $null
try { & $timeoutJudge ([pscustomobject]@{association_name='协会';person_name='姓名';text='证据'}) }
catch { $timeoutCode = $_.Exception.Message }
$timeoutStopped.Stop()
Assert ($timeoutCode -eq 'JUDGE_TIMEOUT' -and $timeoutStopped.ElapsedMilliseconds -lt 1500) 'external judge timeout'
$exitJudge = New-ExternalJudge $pythonExecutable @('-c','import sys;sys.exit(7)') 5000
$exitCode = $null
try { & $exitJudge ([pscustomobject]@{association_name='协会';person_name='姓名';text='证据'}) }
catch { $exitCode = $_.Exception.Message }
Assert ($exitCode -eq 'JUDGE_PROCESS_FAILED') 'external judge nonzero exit has a stable content-free code'
$exitResult = Invoke-EvidenceJudge '王承展 18511597486' '协会' '王承展' $exitJudge
Assert ($exitResult.inconclusive -eq $true) 'external judge nonzero exit is inconclusive'
Assert ((Get-CfHtmlLinks '<a href="https://example.test/a">x</a>').Count -eq 1) 'html link'
[void](Add-Type -AssemblyName System.Drawing)
$openCalls=0
$opened = Invoke-LimitedTrustedOpen {
    $script:openCalls++
} {
    if ($script:openCalls -eq 2) { [pscustomobject]@{Hwnd=222} } else { $null }
} 2
Assert ($opened.Hwnd -eq 222 -and $openCalls -eq 2) 'untrusted first open safely retries only once'
$openFailed=$false; $failedOpenCalls=0
try {
    [void](Invoke-LimitedTrustedOpen {$script:failedOpenCalls++} {$null} 2)
} catch { $openFailed=$_.Exception.Message -eq 'SOUYISOU_WINDOW_UNTRUSTED' }
Assert ($openFailed -and $failedOpenCalls -eq 2) 'plugin open retry is finite'
$cleanOpenCalls=0; $cleanCloseCalls=0
$firstCleanIdentity = Invoke-LimitedTrustedOpen {
    $script:cleanOpenCalls++
} { [pscustomobject]@{Hwnd=222} } 1
if ($firstCleanIdentity) { $cleanCloseCalls++ }
$secondCleanIdentity = Invoke-LimitedTrustedOpen {
    $script:cleanOpenCalls++
} { [pscustomobject]@{Hwnd=333} } 1
Assert (
    $secondCleanIdentity.Hwnd -eq 333 -and
    $cleanOpenCalls -eq 2 -and
    $cleanCloseCalls -eq 1
) 'dirty-session cleanup and reopen consume exactly two total open attempts'
Assert (-not (Test-ListHasActionableCandidates '无目标人员' '张三' @('https://example.cn'))) 'irrelevant list has no actionable candidate'
Assert (Test-ListHasActionableCandidates '结果 张三' '张三' @()) 'person text remains actionable when CF_HTML has no links'
Assert (Test-ListHasActionableCandidates '结果 张三' '张三' @('https://example.cn')) 'person and detail link form actionable candidate'
$capturedListPayload=$null
$textOnlyListJudge=Invoke-EvidenceJudge '协会搜索列表仅有相关文字' '协会' '张三' {
    param($payload)
    $script:capturedListPayload=$payload
    [pscustomobject]@{
        matched=$false;person_name='';mobile='';evidence_quote='';confidence=0;reason='not_related'
    }
}
Assert (
    $textOnlyListJudge.matched -eq $false -and
    (($capturedListPayload.PSObject.Properties.Name | Sort-Object) -join ',') -eq
        'association_name,person_name,text' -and
    $capturedListPayload.text -eq '协会搜索列表仅有相关文字'
) 'external list judge receives text-only payload even when the list has no mobile'
$builtInListJudge = Invoke-EvidenceJudge `
    '主办单位：中国游艺机游乐园协会 联系人：许萍：13901159531' `
    '中国游艺机游乐园协会' '许萍' $null
Assert (
    $builtInListJudge.matched -and
    $builtInListJudge.reason -eq 'deterministic_same_clause'
) 'built-in list judge uses exact same-clause binding before card location'
$crossClauseJudge = Invoke-EvidenceJudge `
    '张三手机：13912345678；陈戟另无手机' '协会' '陈戟' $null
Assert (-not $crossClauseJudge.matched) 'built-in list judge rejects another person mobile on same physical line'
$sharedContactJudge = Invoke-EvidenceJudge `
    '联系人刘甲、陈戟；联系电话：13912345678' '协会' '陈戟' $null
Assert (-not $sharedContactJudge.matched) 'built-in list judge rejects ambiguous multi-person contact binding'

Assert (Test-DetailEvidence ('协会会议联系人王承展，正文内容。' * 10) '列表内容' '协会' '王承展') 'detail evidence'
Assert (-not (Test-DetailEvidence '列表内容' '列表内容' '协会' '王承展')) 'list is not detail'
Assert (Test-DetailNeedsOcr ('协会联系人图片附件。' * 12) '列表内容' '协会' '王承展') 'image detail needs ocr'
Assert (Test-DetailNeedsOcr ('协会会议联系人王承展正文。' * 12) '列表内容' '协会' '王承展') 'detail without target mobile uses ocr fallback'
Assert (Test-DetailNeedsOcr '' '列表结果正文' '协会' '王承展') 'pure image detail without copied marker uses ocr'
Assert (Test-DetailNeedsOcr "客服电话 13900000000`n协会联系人王承展 图片附件。" '列表内容' '协会' '王承展') 'unrelated mobile does not suppress target image ocr'
$listWithImageMarker = ('协会 图片 全部 文章 账号 相关搜索 搜索结果内容。' * 12)
Assert (-not (Test-DetailNeedsOcr $listWithImageMarker $listWithImageMarker '协会' '王承展')) 'result page image marker never triggers ocr'
$dynamicImageList = @'
协会 图片 搜索结果动态变化
全部
文章
账号
另一条完全变化的搜索结果
'@
Assert (-not (Test-DetailNeedsOcr $dynamicImageList '不相同的原始列表文本' '协会' '王承展')) 'dynamic result page navigation never triggers ocr'
Assert (Test-DetailNeedsOcr '协会 PDF 下载附件' '不同的结果列表文本' '协会' '王承展') 'short PDF detail triggers ocr'
Assert ((Get-ValidatedOcrText ([pscustomobject]@{
    ok=$true;text='王承展 18511597486';image_count=2
}) 2) -eq '王承展 18511597486') 'valid OCR schema'
foreach ($maliciousOcrResult in @(
    [pscustomobject]@{ok='true';text='王承展 18511597486';image_count=2},
    [pscustomobject]@{ok=$true;text=@('王承展 18511597486');image_count=2},
    [pscustomobject]@{ok=$true;text='王承展 18511597486';image_count=3},
    [pscustomobject]@{ok=$true;text='';image_count=2}
)) {
    $ocrRejected=$false
    try { [void](Get-ValidatedOcrText $maliciousOcrResult 2) } catch { $ocrRejected=$true }
    Assert $ocrRejected 'malicious OCR result rejected'
}
Assert (-not (Test-OcrEvidenceAttribution '' '协会' '王承展')) 'empty OCR cannot be attributed'
Assert (-not (Test-OcrEvidenceAttribution '协会 客服 13900000000' '协会' '王承展')) 'OCR without target person rejected'
# 去掉协会名检查后，OCR 只要含目标人名即通过（去空格匹配）。
Assert (Test-OcrEvidenceAttribution '王承展 18511597486' '协会' '王承展') 'OCR with target person passes without association name'
# 人名含空格时去空格后匹配（如"陈 戟"）。
Assert (Test-OcrEvidenceAttribution '联系人陈 戟 13910906310' '协会' '陈戟') 'OCR person name matches after whitespace removal'
Assert (-not (Test-OcrEvidenceAttribution '登录失败 广告电话 13900000000' '协会' '王承展')) 'unknown page OCR rejected'
Assert (Test-OcrEvidenceAttribution '协会 联系人王承展 18511597486' '协会' '王承展') 'target OCR attribution'
$uniqueHashes=@()
foreach($candidateHash in @('hash-1','hash-2')) {
    Assert (Test-NewOcrViewportHash $uniqueHashes $candidateHash) 'new OCR viewport accepted'
    $uniqueHashes += $candidateHash
}
Assert ($uniqueHashes.Count -eq 2) 'two distinct OCR viewports retained'
Assert (-not (Test-NewOcrViewportHash $uniqueHashes 'hash-2')) 'duplicate OCR viewport rejected'
Assert (-not (Test-NewOcrViewportHash $uniqueHashes '')) 'empty OCR viewport hash rejected'
$safeDiagnostics = ConvertTo-SafeDiagnosticRecords @(
    [pscustomobject]@{
        ordinal=1;stage='detail_judge';reason='checked'
        text='王承展 18511597486';ocr_text='协会 王承展 18511597486'
        text_length=18;detail_hash=('a'*64);ocr_hashes=@(('b'*64))
        ocr_region='right_detail'
    }
)
$safeDiagnosticJson = $safeDiagnostics | ConvertTo-Json -Depth 5 -Compress
Assert ($safeDiagnosticJson -notlike '*王承展*' -and $safeDiagnosticJson -notlike '*18511597486*') 'inconclusive diagnostics exclude PII body'
Assert ($safeDiagnostics[0].text_length -eq 18 -and $safeDiagnostics[0].detail_hash.Length -eq 64) 'diagnostics retain safe metadata'
$resultPageSample = @'
中国游艺设备游乐园协会 王承展 联系人
全部
文章
账号
相关搜索
关于召开中国游艺机游乐园协会理事会的通知
会议联系人和参会安排详细说明
中国游艺机游乐园协会CAAPA
'@
Assert (Test-ResultPageEvidence $resultPageSample $resultPageSample) 'result page restored'
Assert (Test-SearchResultReady $resultPageSample '协会 王承展 联系人') 'result page ready signal'
$whitespaceQuery = "中国游艺设备游乐园协会$([char]0x3000)王承展`r`n联系人"
Assert (
    Test-SearchResultReady $resultPageSample $whitespaceQuery
) 'query comparison tolerates Chinese display whitespace differences'
Assert (-not (Test-SearchResultReady '协会 王承展 联系人' '协会 王承展 联系人')) 'query alone is not ready'
$staleResultPageSample = $resultPageSample.Replace(
    '中国游艺设备游乐园协会 王承展 联系人',
    '中国轮胎循环利用协会 李四 联系人')
Assert (-not (Test-SearchResultReady $staleResultPageSample '协会 王承展 联系人')) 'stale result for another query is not ready'
$loadingPageSample = @'
全部
文章
正在加载
'@
Assert (-not (Test-SearchResultReady $loadingPageSample '协会 王承展 联系人')) 'loading page is not ready'
Assert (-not (Test-SearchResultReady $resultPageSample '协会 王承展 联系人' '协会' '王承展' $false)) 'unverified input can never produce ready state'

$failedRetryEvents = @(); $failedRetryRejected = $false
try {
    [void](Invoke-VerifiedWeixinUaSearchSubmission '协会 张三' {$true} $null {
        [pscustomobject]@{ element=$null; value='旧文本一'; readback_matched=$false }
    } { param($el) $true } { param($el) } { param($el) } {
        $script:failedRetryEvents += 'ENTER'
    } $null { param($el) @{} } $true @{})
} catch { $failedRetryRejected = $_.Exception.Message -eq 'SEARCH_INPUT_READBACK_MISMATCH' }
Assert (
    $failedRetryRejected -and
    $failedRetryEvents -notcontains 'ENTER'
) 'first readback mismatch fails without unsafe keyboard refocus or search submission'
$fullFlowDiag=@{}
$fullFlowResult = Invoke-VerifiedWeixinUaSearchSubmission '协会 张三' {$true} $null {
    [pscustomobject]@{ element=[pscustomobject]@{Id='box'}; value='协会 张三'; readback_matched=$true }
} { param($el) $true } { param($el) } { param($el) } {
    $script:fullFlowEnterCount = 1 + [int]$script:fullFlowEnterCount
} $null { param($el) @{ searchbox_focus=$false; button_present=$true } } $true $fullFlowDiag
Assert (
    $fullFlowResult.input_verified -and $fullFlowResult.submitted -and
    ([int]$script:fullFlowEnterCount -eq 1) -and
    $fullFlowDiag.readback_matched -and
    $fullFlowDiag.focus_method -eq 'already' -and
    $fullFlowDiag.submit_method -eq 'enter'
) 'a verified write submits once through the confirmed focus chain and records method diagnostics'

$dynamicResultPage = $resultPageSample.Replace(
    '会议联系人和参会安排详细说明',
    "会议联系人和参会安排详细说明`r`n刚刚更新")
Assert (Test-ResultPageEvidence $dynamicResultPage $resultPageSample) 'dynamic list content is tolerated'
$detailPageSample = @'
关于召开中国游艺机游乐园协会理事会的通知
会议联系人和参会安排详细说明
中国游艺机游乐园协会CAAPA
正文内容
'@
Assert (-not (Test-ResultPageEvidence $detailPageSample $resultPageSample)) 'detail is not accepted as restored list'
$forgedMarkerDetail = @'
本文介绍全部文章账号以及相关搜索功能
中国游艺设备游乐园协会 王承展 联系人
关于召开中国游艺机游乐园协会理事会的通知
会议联系人和参会安排详细说明
中国游艺机游乐园协会CAAPA
正文内容正文内容正文内容
'@
Assert (-not (Test-ResultPageEvidence $forgedMarkerDetail $resultPageSample)) 'navigation words inside detail sentence are rejected'
$twoMarkerPage = $dynamicResultPage.Replace("账号`r`n",'').Replace("账号`n",'').
    Replace("相关搜索`r`n",'').Replace("相关搜索`n",'')
Assert (-not (Test-ResultPageEvidence $twoMarkerPage $resultPageSample)) 'fewer than three navigation columns rejected'
$shortOriginal = @'
全部
文章
账号
相关搜索
唯一一条足够长度的初始搜索结果标题
'@
$shortDynamic = "$shortOriginal`r`n动态内容动态内容动态内容"
Assert (-not (Test-ResultPageEvidence $shortDynamic $shortOriginal)) 'fewer than three original long lines cannot prove recovery'
$dynamicWithTwoOverlaps = $dynamicResultPage.Replace(
    '关于召开中国游艺机游乐园协会理事会的通知',
    '完全不同的动态结果标题文本内容').Replace(
    '会议联系人和参会安排详细说明',
    '另一个完全不同的动态结果摘要文本')
Assert (-not (Test-ResultPageEvidence $dynamicWithTwoOverlaps $resultPageSample)) 'fewer than three long-line overlaps rejected'
Assert (-not (Test-WeixinExecutablePath 'C:\Program Files (x86)\Tencent\WeChat\WeChat.exe')) 'enterprise wechat rejected'
Assert (Test-WeixinExecutablePath 'C:\Program Files\Tencent\Weixin\Weixin.exe') 'ordinary weixin accepted'
$validPluginIdentity = [pscustomobject]@{
    Hwnd=222; ProcessPath=(Join-Path $script:WeixinPluginRoot '1\WeChatAppEx.exe')
    ClassName='Chrome_WidgetWin_0'; Title=([string]([char]0x5FAE) + [char]0x4FE1)
}
Assert (Test-WeixinForegroundIdentity $validPluginIdentity 111) 'trusted plugin identity'
$wrongPluginPath = $validPluginIdentity.PSObject.Copy()
$wrongPluginPath.ProcessPath='C:\Program Files (x86)\Tencent\WeChat\WeChatAppEx.exe'
Assert (-not (Test-WeixinForegroundIdentity $wrongPluginPath 111)) 'enterprise-like plugin path rejected'
$spoofedPluginPath = $validPluginIdentity.PSObject.Copy()
$spoofedPluginPath.ProcessPath='C:\untrusted\Tencent\xwechat\xplugin\plugins\RadiumWMPF\1\WeChatAppEx.exe'
Assert (-not (Test-WeixinForegroundIdentity $spoofedPluginPath 111)) 'plugin path outside trusted appdata root rejected'
$wrongPluginTitle = $validPluginIdentity.PSObject.Copy()
$wrongPluginTitle.Title='企业微信'
Assert (-not (Test-WeixinForegroundIdentity $wrongPluginTitle 111)) 'wrong plugin title rejected'
$freshPluginIdentity = $validPluginIdentity.PSObject.Copy()
$freshPluginIdentity.Hwnd = 333
Assert (Test-FreshWeixinPluginIdentity $freshPluginIdentity 222 111) 'fresh trusted plugin hwnd accepted'
Assert (-not (Test-FreshWeixinPluginIdentity $validPluginIdentity 222 111)) 'closed plugin hwnd cannot be reused'
Assert (-not (Test-FreshWeixinPluginIdentity $validPluginIdentity 333 222)) 'main hwnd cannot be accepted as fresh plugin'
Assert (-not (Test-FreshWeixinPluginIdentity $wrongPluginTitle 333 111)) 'fresh plugin still requires full trusted identity'

$firstListSession = New-WeixinWindowSession 111 @(222,444)
[void](Add-WeixinWindowSessionForeground `
    $firstListSession $validPluginIdentity 'list' -AllowPreexisting)
Assert (
    $firstListSession.ListHwnd -eq 222 -and
    $firstListSession.CurrentHwnd -eq 222 -and
    $firstListSession.OwnedPluginHwnds.Contains([int64]222)
) 'only the first list registration may adopt the foreground plugin opened by the shortcut'
$detailPreexistingRejected=$false
try {
    $unrelatedDetail = $validPluginIdentity.PSObject.Copy()
    $unrelatedDetail.Hwnd = 444
    [void](Add-WeixinWindowSessionForeground `
        $firstListSession $unrelatedDetail 'detail' -AllowPreexisting)
} catch { $detailPreexistingRejected=$_.Exception.Message -eq 'ALLOW_PREEXISTING_INVALID' }
Assert ($detailPreexistingRejected) 'detail role cannot bypass the preexisting-plugin boundary'
$secondListAdoptionRejected=$false
try {
    [void](Add-WeixinWindowSessionForeground `
        $firstListSession $validPluginIdentity 'list' -AllowPreexisting)
} catch { $secondListAdoptionRejected=$_.Exception.Message -eq 'ALLOW_PREEXISTING_INVALID' }
Assert ($secondListAdoptionRejected) 'preexisting adoption cannot be reused after initial list ownership'
$ordinaryPreexistingRejected=$false
$strictSession = New-WeixinWindowSession 111 @(222)
try {
    [void](Add-WeixinWindowSessionForeground $strictSession $validPluginIdentity 'detail')
} catch { $ordinaryPreexistingRejected=$_.Exception.Message -eq 'PREEXISTING_PLUGIN_REJECTED' }
Assert ($ordinaryPreexistingRejected) 'detail registration rejects an unowned preexisting plugin'

$qtRecoverySession = New-WeixinWindowSession 111 @()
[void](Add-WeixinWindowSessionForeground `
    $qtRecoverySession $validPluginIdentity 'list')
$qtDetailIdentity = $validPluginIdentity.PSObject.Copy()
$qtDetailIdentity.Hwnd = 333
[void](Add-WeixinWindowSessionForeground `
    $qtRecoverySession $qtDetailIdentity 'detail')
$qtForegroundReads=0; $qtCallbackFailureNormalized=$false
try {
    [void](Invoke-WeixinWindowSessionReturnToList `
        $qtRecoverySession {
            $script:qtForegroundReads++
            if ($script:qtForegroundReads -eq 1) {
                $qtDetailIdentity
            } else {
                [pscustomobject]@{
                    Hwnd=111; ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'
                    ClassName='Qt51514QWindowIcon'; Title='微信'
                }
            }
        } {} {} { throw 'window disappeared' } { $true } { $true })
} catch { $qtCallbackFailureNormalized=$_.Exception.Message -eq 'RECOVERY_FAILED' }
Assert ($qtCallbackFailureNormalized) 'Qt recovery callback races use stable recovery failure code'

$validMainIdentity = [pscustomobject]@{
    Hwnd=111; ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'
    ClassName='Qt51514QWindowIcon'; Title='微信'
}
$cleanupWindows = @{ 111=$true; 222=$true }
$cleanupVisible = @{ 111=$true; 222=$true }
$cleanupForeground = 222
$cleanupCloseTargets = @()
$cleanupActivations = @()
$cleanupResult = Close-WeixinPluginSession 222 111 {
    param($h)
    if ($h -eq 222) { $validPluginIdentity } elseif ($h -eq 111) { $validMainIdentity } else { $null }
} { param($h) [bool]$cleanupWindows[[int]$h] } {
    param($h) [bool]$cleanupVisible[[int]$h]
} { $cleanupForeground } {
    param($h)
    $script:cleanupActivations += [int]$h
    $script:cleanupForeground = [int]$h
    $true
} {
    param($h)
    $script:cleanupCloseTargets += [int]$h
    $script:cleanupWindows[[int]$h] = $false
    $script:cleanupVisible[[int]$h] = $false
    $true
} {} 2
Assert ($cleanupResult.session_closed -eq $true) 'strict cleanup reports closed session'
Assert (($cleanupActivations -join ',') -eq '111') 'cleanup activates main only after directed plugin close'
Assert (($cleanupCloseTargets -join ',') -eq '222') 'cleanup directs WM_CLOSE only to exact plugin hwnd'
Assert ($cleanupForeground -eq 111) 'cleanup restores main foreground'

$hiddenPluginWindows = @{ 111=$true; 222=$true }
$hiddenPluginVisible = @{ 111=$true; 222=$false }
$hiddenPluginActivations = @()
$hiddenPluginForeground = 222
$hiddenPluginResult = Close-WeixinPluginSession 222 111 {
    param($h)
    if ($h -eq 222) {
        [pscustomobject]@{
            Hwnd=222
            ProcessPath=(Join-Path $env:APPDATA 'Tencent\xwechat\xplugin\plugins\RadiumWMPF\1\WeChatAppEx.exe')
            ClassName='Chrome_WidgetWin_0'
            Title=([string]([char]0x5FAE) + [char]0x4FE1)
        }
    } else {
        [pscustomobject]@{
            Hwnd=111
            ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'
            ClassName='Qt51514QWindowIcon'
            Title='微信'
        }
    }
} { param($h) [bool]$hiddenPluginWindows[[int]$h] } {
    param($h) [bool]$hiddenPluginVisible[[int]$h]
} { $hiddenPluginForeground } {
    param($h)
    $script:hiddenPluginActivations += [int]$h
    $script:hiddenPluginForeground = [int]$h
    return $true
} {
    throw 'hidden plugin must not receive WM_CLOSE'
} {} 2
Assert ($hiddenPluginWindows[222] -eq $true) 'hidden plugin hwnd may remain alive after visual close'
Assert ($hiddenPluginResult.session_closed -eq $true) 'hidden plugin with restored main is a closed session'
Assert (($hiddenPluginActivations -join ',') -eq '111') 'cleanup never reactivates an already hidden plugin hwnd'

$terminalDetailMayBeOpen = $true
$terminalCompleted = $false
$terminalCloseCalls = 0
$terminalResult = Complete-WeixinPluginSession ([ref]$terminalCompleted) {
    $script:terminalCloseCalls++
    [pscustomobject]@{session_closed=$true}
}
Assert $terminalDetailMayBeOpen 'detail state remains diagnostic during top-level cleanup'
Assert ($terminalCloseCalls -eq 1) 'detail-open terminal state closes complete plugin exactly once'
Assert $terminalResult.session_closed 'detail-open terminal state accepts directed plugin close'
Assert ($libText -notmatch 'function Complete-WeixinLayeredSession') 'layered detail cleanup helper is removed'

$completed = $false
$cleanupCalls = 0
$onceResult = Complete-WeixinPluginSession ([ref]$completed) {
    $script:cleanupCalls++
    [pscustomobject]@{session_closed=$true}
}
$duplicateResult = Complete-WeixinPluginSession ([ref]$completed) {
    $script:cleanupCalls++
    [pscustomobject]@{session_closed=$true}
}
Assert ($onceResult.session_closed -and $duplicateResult.already_closed) 'duplicate cleanup is idempotent'
Assert ($cleanupCalls -eq 1) 'duplicate cleanup executes close exactly once'

$foregroundGuardCalls=0; $foregroundActivateCalls=0
$foregroundRestored = Test-OrRestoreTrustedForeground {
    $script:foregroundGuardCalls++
    $script:foregroundGuardCalls -ge 2
} {
    $script:foregroundActivateCalls++
    $true
} {}
Assert ($foregroundRestored -and $foregroundActivateCalls -eq 1) 'trusted foreground restores once then revalidates'
$foregroundFailed = Test-OrRestoreTrustedForeground {$false} {$false} {
    throw 'pause must not run after failed activation'
}
Assert (Test-WeixinMainIdentity $validMainIdentity 111) 'trusted main identity requires exact hwnd path class and title'
$wrongMainClass = $validMainIdentity.PSObject.Copy()
$wrongMainClass.ClassName = 'Chrome_WidgetWin_0'
Assert (-not (Test-WeixinMainIdentity $wrongMainClass 111)) 'main hwnd reused by another class is rejected'
$wrongMainTitle = $validMainIdentity.PSObject.Copy()
$wrongMainTitle.Title = '其他窗口'
Assert (-not (Test-WeixinMainIdentity $wrongMainTitle 111)) 'main hwnd with changed title is rejected'
Assert (-not $foregroundFailed) 'failed trusted activation remains fail closed'

foreach ($terminal in @('found','not_found','inconclusive','blocked','search_success','exception')) {
    $terminalCompleted = $false
    $terminalCleanupCalls = 0
    try {
        if ($terminal -eq 'exception') { throw 'injected operation failure' }
    } catch {
    } finally {
        [void](Complete-WeixinPluginSession ([ref]$terminalCompleted) {
            $script:terminalCleanupCalls++
            [pscustomobject]@{session_closed=$true}
        })
    }
    Assert ($terminalCleanupCalls -eq 1) "terminal cleanup exactly once: $terminal"
}

$badCleanupIdentity = $validPluginIdentity.PSObject.Copy()
$badCleanupIdentity.ProcessPath = 'C:\untrusted\WeChatAppEx.exe'
$wrongWindowRejected = $false
try {
    Close-WeixinPluginSession 222 111 {
        param($h)
        if ($h -eq 222) { $badCleanupIdentity } else { $validMainIdentity }
    } {$true} {$true} {222} {$true} { throw 'wrong identity must not close' } {} 1
} catch { $wrongWindowRejected = $_.Exception.Message -eq 'PLUGIN_IDENTITY_INVALID' }
Assert $wrongWindowRejected 'cleanup rejects wrong plugin identity'

$closeRejected=$false
try {
    Close-WeixinPluginSession 222 111 {
        param($h)
        if ($h -eq 222) { $validPluginIdentity } else { $validMainIdentity }
    } {$true} {$true} {222} {$true} {$false} {} 1
} catch { $closeRejected=$_.Exception.Message -eq 'PLUGIN_CLOSE_REJECTED' }
Assert $closeRejected 'directed plugin close refusal is fatal'

$mainCloseAttempted=$false; $mainCloseRejected=$false
try {
    Close-WeixinPluginSession 111 111 { $validMainIdentity } {$true} {$true} {111} {$true} {
        $script:mainCloseAttempted=$true
        $true
    } {} 1
} catch { $mainCloseRejected=$_.Exception.Message -eq 'PLUGIN_IDENTITY_INVALID' }
Assert ($mainCloseRejected -and -not $mainCloseAttempted) 'cleanup never directs close to main hwnd'

$closeTimeoutRejected = $false
try {
    Close-WeixinPluginSession 222 111 {
        param($h)
        if ($h -eq 222) { $validPluginIdentity } else { $validMainIdentity }
    } {$true} {$true} {222} {$true} {$true} {} 1
} catch { $closeTimeoutRejected = $_.Exception.Message -eq 'PLUGIN_CLOSE_TIMEOUT' }
Assert $closeTimeoutRejected 'cleanup close timeout is fatal'

$wrongForegroundRejected = $false
try {
    Close-WeixinPluginSession 222 111 {
        param($h)
        if ($h -eq 222) { $validPluginIdentity } else { $validMainIdentity }
    } {$true} {
        param($h)
        if ($h -eq 222) { $false } else { $true }
    } {333} {
        param($h)
        # Simulate an unrelated trusted-looking plugin retaining foreground.
        return $true
    } { throw 'hidden plugin must not close' } {} 1
} catch { $wrongForegroundRejected = $_.Exception.Message -eq 'MAIN_FOREGROUND_NOT_RESTORED' }
Assert $wrongForegroundRejected 'hidden plugin cleanup rejects wrong foreground hwnd'

$missingMainRejected = $false
$missingMainPluginExists = $true
try {
    Close-WeixinPluginSession 222 111 {
        param($h)
        if ($h -eq 222) { $validPluginIdentity } else { $validMainIdentity }
    } {
        param($h)
        if ($h -eq 222) { $script:missingMainPluginExists } else { $false }
    } {
        param($h)
        if ($h -eq 222) { $script:missingMainPluginExists } else { $false }
    } {222} {$true} {
        param($h)
        $script:missingMainPluginExists=$false
        $true
    } {} 1
} catch { $missingMainRejected = $_.Exception.Message -eq 'MAIN_WINDOW_MISSING' }
Assert $missingMainRejected 'cleanup fails when main window disappears'

$entryCleanupText = [IO.File]::ReadAllText(
    (Join-Path $PSScriptRoot '..\scripts\wechat-souyisou.ps1'))
$cleanupCatchIndex = $entryCleanupText.IndexOf(
    '} catch { $sessionCleanupFailure = $_ }',
    [StringComparison]::Ordinal)
$clipboardRestoreIndex = $entryCleanupText.IndexOf(
    'if ($clipboardCaptured)',
    $cleanupCatchIndex,
    [StringComparison]::Ordinal)
$mutexReleaseIndex = $entryCleanupText.IndexOf(
    'if ($mutex)',
    $clipboardRestoreIndex,
    [StringComparison]::Ordinal)
$cleanupRethrowIndex = $entryCleanupText.IndexOf(
    'if ($sessionCleanupFailure)',
    $mutexReleaseIndex,
    [StringComparison]::Ordinal)
Assert (
    $cleanupCatchIndex -ge 0 -and
    $clipboardRestoreIndex -gt $cleanupCatchIndex -and
    $mutexReleaseIndex -gt $clipboardRestoreIndex -and
    $cleanupRethrowIndex -gt $mutexReleaseIndex
) 'cleanup failure is rethrown only after clipboard and mutex cleanup'
$strictFinallyStart = $entryCleanupText.IndexOf(
    '# search/collect 的严格终态',
    [StringComparison]::Ordinal)
$pluginCloseIndex = $entryCleanupText.IndexOf(
    'Complete-WeixinPluginSession',
    $strictFinallyStart,
    [StringComparison]::Ordinal)
$strictFinallyText = $entryCleanupText.Substring(
    $strictFinallyStart,
    $cleanupCatchIndex - $strictFinallyStart)
Assert (
    $strictFinallyStart -ge 0 -and
    $pluginCloseIndex -gt $strictFinallyStart -and
    $strictFinallyText -notmatch "CTRL','W" -and
    $strictFinallyText -notmatch 'Test-ResultPageEvidence'
) 'terminal cleanup only closes the complete trusted plugin session'
$probeBranchIndex = $entryCleanupText.IndexOf(
    "if (`$Command -eq 'probe')",
    [StringComparison]::Ordinal)
$openBranchIndex = $entryCleanupText.IndexOf(
    "if (`$Command -eq 'open')",
    [StringComparison]::Ordinal)
$cleanupEnabledIndex = $entryCleanupText.IndexOf(
    '$requiresSessionCleanup = $true',
    [StringComparison]::Ordinal)
Assert (
    $probeBranchIndex -ge 0 -and
    $openBranchIndex -gt $probeBranchIndex -and
    $cleanupEnabledIndex -gt $openBranchIndex
) 'probe and open remain outside per-person cleanup ownership'

# ---- SendInput 适配层：组合键事件计划是纯函数，可离线验证 ----
$csMarker = 'Add-Type -TypeDefinition @"'
$csStart = $entryText.IndexOf($csMarker, [StringComparison]::Ordinal)
Assert ($csStart -ge 0) 'entry embeds the Win32 SendInput C# source'
$csBody = $entryText.Substring($csStart + $csMarker.Length)
$csEnd = $csBody.IndexOf('"@)', [StringComparison]::Ordinal)
Assert ($csEnd -gt 0) 'embedded Win32 C# source is closed'
if (-not ('WechatSouyisouWin32' -as [type])) {
    Add-Type -TypeDefinition ($csBody.Substring(0, $csEnd))
}
$twoKeyPlan = [WechatSouyisouWin32]::BuildChordPlan([uint16[]]@(0x11,0x46))
Assert (($twoKeyPlan -join ',') -eq '17,0,70,0,70,2,17,2') 'chord plan presses every key in order and releases them in reverse'
Assert (([WechatSouyisouWin32]::BuildChordPlan([uint16[]]@(0x0D)) -join ',') -eq '13,0,13,2') 'single key chord plan is one ordered down/up pair'
Assert (([WechatSouyisouWin32]::BuildReleasePlan($twoKeyPlan,4) -join ',') -eq '') 'a fully delivered chord needs no release repair'
Assert (([WechatSouyisouWin32]::BuildReleasePlan($twoKeyPlan,3) -join ',') -eq '17,2') 'a partially delivered chord releases only the still pressed key'
Assert (([WechatSouyisouWin32]::BuildReleasePlan($twoKeyPlan,2) -join ',') -eq '70,2,17,2') 'release repair walks the delivered presses in reverse order'
Assert (([WechatSouyisouWin32]::BuildReleasePlan($twoKeyPlan,1) -join ',') -eq '17,2') 'a single delivered press is repaired on its own'
Assert (([WechatSouyisouWin32]::BuildReleasePlan($twoKeyPlan,0) -join ',') -eq '') 'an undelivered chord is never replayed during repair'
$guiProbe = New-Object WechatSouyisouWin32+GUITHREADINFO
$guiProbe.cbSize = [uint32][Runtime.InteropServices.Marshal]::SizeOf(
    [type][WechatSouyisouWin32+GUITHREADINFO])
$guiProbe.hwndFocus = [IntPtr]111
Assert (
    [int64]$guiProbe.hwndFocus -eq 111 -and $guiProbe.cbSize -gt [uint32]0
) 'GUITHREADINFO exposes the keyboard focus hwnd for the main thread focus check'

# ---- Invoke-SafeKeyChord：整组有序投递契约 ----
$chordEvents=@(); $chordPauses=0
Invoke-SafeKeyChord @('CTRL','C') {param($keys) $script:chordEvents += ,@($keys); 0} { $script:chordPauses++ } {$true}
Assert (($chordEvents.Count -eq 1 -and ($chordEvents[0] -join ',') -eq 'CTRL,C' -and $chordPauses -eq 1)) 'key chord delivers the ordered chord once and pauses before returning'
$partialPauses=0; $partialCode=$null
try {
    Invoke-SafeKeyChord @('CTRL','C') {param($keys) 2} { $script:partialPauses++ } {$true}
} catch { $partialCode=$_.Exception.Message }
Assert (($partialCode -eq 'KEY_DELIVERY_INCOMPLETE' -and $partialPauses -eq 0)) 'a partially delivered chord fails loud with a stable code before any pause'
$guardedChords=0; $guardedCode=$null
try {
    Invoke-SafeKeyChord @('CTRL','C') {param($keys) $script:guardedChords++} {} {$false}
} catch { $guardedCode=$_.Exception.Message }
Assert (($guardedCode -eq 'FOREGROUND_LOST' -and $guardedChords -eq 0)) 'foreground guard blocks the whole chord delivery'

# ---- Invoke-SafeMouseClick：命中核对先于成对投递 ----
$clickEvents=@()
Invoke-SafeMouseClick { $script:clickEvents += 'complete'; 'complete' } { $true }
Invoke-SafeMouseClick { $script:clickEvents += 'released'; 'released' } { $true }
Assert (($clickEvents -join ',') -eq 'complete,released') 'paired click delivery accepts complete and released outcomes'
$hitBeforeClickOrder=@()
Invoke-SafeMouseClick { $script:hitBeforeClickOrder += 'click'; 'complete' } { $script:hitBeforeClickOrder += 'guard'; $true }
Assert (($hitBeforeClickOrder -join ',') -eq 'guard,click') 'hit guard runs before the paired click delivery'
$targetLostCode=$null; $lostClicks=0
try {
    Invoke-SafeMouseClick { $script:lostClicks++; 'complete' } { $false }
} catch { $targetLostCode=$_.Exception.Message }
Assert (($targetLostCode -eq 'CLICK_TARGET_LOST' -and $lostClicks -eq 0)) 'an unverified click target blocks the mouse delivery'
$incompleteCode=$null
try { Invoke-SafeMouseClick { 'incomplete' } { $true } } catch { $incompleteCode=$_.Exception.Message }
Assert ($incompleteCode -eq 'MOUSE_DELIVERY_INCOMPLETE') 'an incomplete paired click fails loud without a second delivery'

# ---- Invoke-WeixinVerifiedClipboardCopy：序号推进 + 所有者归属 + 受限前台恢复 ----
$copySeqState=[uint32]5
$copyDiag1=@{}
$firstCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) $script:copySeqState++ } `
    -ForegroundGuard { $true } `
    -ClearClipboard { } `
    -GetSequence { $script:copySeqState } `
    -GetOwnerProcessName { 'WeChatAppEx.exe' } `
    -ReadText { '王承展 13912345678' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics $copyDiag1
Assert (
    $firstCopy.ok -and $firstCopy.attempts -eq 1 -and
    $firstCopy.text -eq '王承展 13912345678' -and
    $copyDiag1.copy_attempt -eq 1
) 'verified clipboard copy returns the copied text with owner evidence on the first attempt'
$emptyReadCalls=0; $emptySeqCalls=0
$emptyReadyCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) } `
    -ForegroundGuard { $true } `
    -ClearClipboard { } `
    -GetSequence { $script:emptySeqCalls++; if ($script:emptySeqCalls -eq 1) { [uint32]5 } else { [uint32]6 } } `
    -GetOwnerProcessName { 'Weixin.exe' } `
    -ReadText { $script:emptyReadCalls++; if ($script:emptyReadCalls -ge 3) { '正文' } else { '' } } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics @{}
Assert ($emptyReadyCopy.ok -and $emptyReadCalls -eq 3) 'a momentarily empty clipboard is polled until the copied text appears'
$stallCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) } `
    -ForegroundGuard { $true } `
    -ClearClipboard { } `
    -GetSequence { [uint32]5 } `
    -GetOwnerProcessName { 'WeChatAppEx.exe' } `
    -ReadText { '正文' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics @{}
Assert (-not $stallCopy.ok -and $stallCopy.reason -eq 'copy_unconfirmed' -and $stallCopy.attempts -eq 2) 'an unchanged clipboard sequence exhausts the bounded attempts as copy_unconfirmed'
$genSeqQueue=[Collections.Generic.Queue[uint32]]::new()
@(5,6,7,7,8,8) | ForEach-Object { $genSeqQueue.Enqueue([uint32]$_) }
$genCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) } `
    -ForegroundGuard { $true } `
    -ClearClipboard { } `
    -GetSequence { $script:genSeqQueue.Dequeue() } `
    -GetOwnerProcessName { 'WeChatAppEx.exe' } `
    -ReadText { '正文' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics @{}
Assert ($genCopy.ok -and $genCopy.attempts -eq 2) 'a clipboard sequence advanced during reading voids that attempt and retries once'
$foreignSeqCalls=0
$foreignCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) } `
    -ForegroundGuard { $true } `
    -ClearClipboard { } `
    -GetSequence { $script:foreignSeqCalls++; if ($script:foreignSeqCalls -eq 1) { [uint32]5 } else { [uint32]6 } } `
    -GetOwnerProcessName { 'notepad.exe' } `
    -ReadText { '正文' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics @{}
Assert (-not $foreignCopy.ok -and $foreignCopy.reason -eq 'clipboard_owner_foreign' -and $foreignCopy.attempts -eq 1) 'a foreign clipboard owner is reported once without retry'
$noRestoreClears=0
$fgLostCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) } `
    -ForegroundGuard { $false } `
    -ClearClipboard { $script:noRestoreClears++ } `
    -GetSequence { [uint32]1 } `
    -GetOwnerProcessName { $null } `
    -ReadText { '' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics @{}
Assert (
    -not $fgLostCopy.ok -and $fgLostCopy.reason -eq 'FOREGROUND_LOST' -and $noRestoreClears -eq 0
) 'clipboard copy reports foreground loss without touching the clipboard'
$restoreCopyCalls=0; $restoreGuardCalls=0; $restoreSeq=[uint32]0; $restoreDiag=@{}
$restoredCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) $script:restoreSeq++ } `
    -ForegroundGuard { $script:restoreGuardCalls++; $script:restoreGuardCalls -gt 1 } `
    -RestoreForeground { $script:restoreCopyCalls++; $true } `
    -ClearClipboard { } `
    -GetSequence { $script:restoreSeq } `
    -GetOwnerProcessName { 'WeChatAppEx.exe' } `
    -ReadText { 'text' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics $restoreDiag
Assert (
    $restoredCopy.ok -and $restoreCopyCalls -eq 1 -and $restoreDiag.foreground_restored -eq 1
) 'clipboard copy restores the trusted foreground once and records the restore count'
$clearAdvanceSeq=[uint32]100
$clearAdvanceCopy = Invoke-WeixinVerifiedClipboardCopy `
    -SendChord { param($keys) } `
    -ForegroundGuard { $true } `
    -ClearClipboard { $script:clearAdvanceSeq++ } `
    -GetSequence { $script:clearAdvanceSeq } `
    -GetOwnerProcessName { 'WeChatAppEx.exe' } `
    -ReadText { '正文' } `
    -WaitMilliseconds 100 -PollMilliseconds 5 -Diagnostics @{}
Assert (-not $clearAdvanceCopy.ok -and $clearAdvanceCopy.reason -eq 'copy_unconfirmed') 'the clear-induced sequence advance is never mistaken for the copy itself'

# ---- Wait-WeixinDetailSettled：分段等待，每段前核对前台 ----
$settleSleeps=@(); $settleGuards=0
Wait-WeixinDetailSettled `
    { $script:settleGuards++; $true } `
    { param($milliseconds) $script:settleSleeps += $milliseconds }
Assert (
    (($settleSleeps | Measure-Object -Sum).Sum -eq 5000) -and
    (@($settleSleeps | Where-Object { $_ -gt 500 })).Count -eq 0 -and
    $settleGuards -eq $settleSleeps.Count + 1
) 'detail settle sleeps 5000 ms in segments of at most 500 ms with a guard before every segment'
$midLostSleeps=@(); $midLostGuards=0; $midLostCode=$null
try {
    Wait-WeixinDetailSettled `
        { $script:midLostGuards++; $script:midLostGuards -eq 1 } `
        { param($milliseconds) $script:midLostSleeps += $milliseconds }
} catch { $midLostCode=$_.Exception.Message }
Assert ($midLostCode -eq 'FOREGROUND_LOST' -and $midLostSleeps.Count -eq 1) 'a foreground loss mid-wait stops further settle sleeping'
$recoverSleeps=@(); $recoverGuards=0; $recoverRestores=0
Wait-WeixinDetailSettled `
    { $script:recoverGuards++; $script:recoverGuards -gt 1 } `
    { param($milliseconds) $script:recoverSleeps += $milliseconds } `
    { $script:recoverRestores++; $true }
Assert (
    (($recoverSleeps | Measure-Object -Sum).Sum -eq 5000) -and $recoverRestores -eq 1
) 'one successful foreground restore completes the segmented settle wait'
$restoreFailCode=$null
try {
    Wait-WeixinDetailSettled { $false } { param($milliseconds) } { $false }
} catch { $restoreFailCode=$_.Exception.Message }
Assert ($restoreFailCode -eq 'FOREGROUND_LOST') 'a failed foreground restore fails the settle wait loud'
$secondLossRestores=0; $secondLossGuards=0; $secondLossSleeps=@(); $secondLossCode=$null
try {
    Wait-WeixinDetailSettled `
        { $script:secondLossGuards++; $script:secondLossGuards -eq 2 } `
        { param($milliseconds) $script:secondLossSleeps += $milliseconds } `
        { $script:secondLossRestores++; $true }
} catch { $secondLossCode=$_.Exception.Message }
Assert (
    $secondLossCode -eq 'FOREGROUND_LOST' -and $secondLossRestores -eq 1
) 'a second foreground loss in the same settle wait stays fatal despite restore'

# ---- Restore-WeixinOriginalClipboard：有限重试的剪贴板恢复 ----
$transientSetCalls=0
$transientRestored = Restore-WeixinOriginalClipboard ([pscustomobject]@{data=1}) { } `
    { $script:transientSetCalls++; if ($script:transientSetCalls -lt 3) { throw 'clipboard busy' } } `
    -RetryDelayMilliseconds 0
Assert ($transientRestored -and $transientSetCalls -eq 3) 'clipboard restore retries a transiently busy clipboard'
$failingSetCalls=0
$failingRestore = Restore-WeixinOriginalClipboard ([pscustomobject]@{data=1}) { } `
    { $script:failingSetCalls++; throw 'clipboard busy' } `
    -MaxAttempts 5 -RetryDelayMilliseconds 0
Assert (-not $failingRestore -and $failingSetCalls -eq 5) 'clipboard restore gives up after the bounded attempts'
$emptyClearCalls=0
[void](Restore-WeixinOriginalClipboard $null { $script:emptyClearCalls++ } { })
Assert ($emptyClearCalls -eq 1) 'an empty original clipboard is restored by clearing'

# ---- Phase 2b：打开搜一搜状态机的「下一步」纯判定 ----
Assert ((Get-WeixinOverlayWaitDecision 1 200) -eq 'wait') 'overlay wait keeps polling inside the first timeout'
Assert ((Get-WeixinOverlayWaitDecision 1 1600) -eq 'resend') 'a missing overlay triggers exactly one Ctrl+F resend'
Assert ((Get-WeixinOverlayWaitDecision 2 200) -eq 'wait') 'the resent Ctrl+F keeps polling for a fresh timeout window'
Assert ((Get-WeixinOverlayWaitDecision 2 1600) -eq 'give_up') 'overlay wait gives up after the second Ctrl+F times out'
Assert ((Get-WeixinEntryPathAction 'auto' $true) -eq 'keys') 'auto uses the keys trigger: on the real machine the entry item Invoke only dismisses the panel'
Assert ((Get-WeixinEntryPathAction 'invoke' $true) -eq 'invoke') 'the forced invoke trigger stays on invoke when the entry item is readable'
Assert ((Get-WeixinEntryPathAction 'keys' $true) -eq 'keys') 'the forced keys trigger stays on keys when the entry item is readable'
Assert ((Get-WeixinEntryPathAction 'legacy' $true) -eq 'legacy') 'the forced legacy trigger stays on legacy'
Assert ((Get-WeixinEntryPathAction 'auto' $false) -eq 'legacy') 'a missing entry item falls back to the legacy timing'
Assert ((Get-WeixinEntryPathAction 'invoke' $false) -eq 'legacy') 'invoke without a readable entry item degrades to legacy'
Assert ((Get-WeixinEntryPathAction 'keys' $false) -eq 'legacy') 'keys without a readable entry item degrades to legacy'
Assert ((Get-WeixinOpenNextTrigger 'invoke') -eq 'keys') 'a failed invoke trigger falls back to the keys path'
Assert ($null -eq (Get-WeixinOpenNextTrigger 'keys')) 'the keys path has no further trigger fallback'
Assert ($null -eq (Get-WeixinOpenNextTrigger 'legacy')) 'the legacy timing has no trigger fallback'
Assert ((Get-WeixinOpenPathAfterPluginWait 'invoke' $false) -eq 'keys') 'an invoke wait that found no plugin window switches to the keys path'
Assert ((Get-WeixinOpenPathAfterPluginWait 'keys' $false) -eq $null) 'a failed keys wait ends the open instead of repeating the same keys path'
Assert ((Get-WeixinOpenPathAfterPluginWait 'legacy' $false) -eq $null) 'a failed legacy wait ends the open instead of repeating the blind timing'
Assert ((Get-WeixinOpenPathAfterPluginWait 'invoke' $true) -eq 'invoke') 'a found plugin window completes the invoke path'
Assert ((Get-WeixinOpenPathAfterPluginWait 'keys' $true) -eq 'keys') 'a found plugin window completes the keys path'
Assert ((Get-WeixinOpenPathAfterPluginWait 'legacy' $true) -eq 'legacy') 'a found plugin window completes the legacy path'
# P1-1：面板 HWND 失效后 FromHandle 持续抛异常也不得退化成无休眠死循环——
# 显然无效的 HWND 必须在超时窗口内有界返回 $null（纯 UIA 调用，不涉及微信）。
$overlayInvalidStopwatch = [Diagnostics.Stopwatch]::StartNew()
$overlayInvalidResult = Find-WeixinOverlayEntryItem ([IntPtr]987654321) 200 -PollMilliseconds 20
$overlayInvalidStopwatch.Stop()
Assert (
    ($null -eq $overlayInvalidResult) -and ($overlayInvalidStopwatch.ElapsedMilliseconds -lt 5000)
) 'an unreadable overlay hwnd returns null from the entry-item search within its bounded window'
Assert ((Get-WeixinEntryFocusDecision $true 0 50) -eq 'ready') 'an already focused entry item completes the keys path without sending any key'
Assert ((Get-WeixinEntryFocusDecision $true 1 50) -eq 'ready') 'a focused entry item completes the keys path'
Assert ((Get-WeixinEntryFocusDecision $false 0 50) -eq 'send_down') 'an unfocused entry item gets its first Down only after the focus check'
Assert ((Get-WeixinEntryFocusDecision $false 0 1300) -eq 'OPEN_ENTRY_NOT_FOCUSED') '1200 ms without focus fails the open even before any Down'
Assert ((Get-WeixinEntryFocusDecision $false 1 50) -eq 'wait') 'a freshly sent Down keeps polling for the full 600 ms window'
Assert ((Get-WeixinEntryFocusDecision $false 1 400) -eq 'wait') 'an early focus check never resends before the 600 ms window'
Assert ((Get-WeixinEntryFocusDecision $false 1 700) -eq 'resend_down') 'a still unfocused entry gets exactly one Down resend after 600 ms'
Assert ((Get-WeixinEntryFocusDecision $false 2 400) -eq 'wait') 'after the resend the entry focus keeps polling'
Assert ((Get-WeixinEntryFocusDecision $false 2 700) -eq 'wait') 'after the resend the entry focus polls until the 1200 ms deadline'
Assert ((Get-WeixinEntryFocusDecision $false 2 1300) -eq 'OPEN_ENTRY_NOT_FOCUSED') 'an entry item that never takes focus fails the open with a stable code'
Assert (
    (Test-WeixinMainProcessWindowIdentity (
        [pscustomobject]@{Hwnd=[int64]5;ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'}) 100)
) 'a second visible top-level window of the main process counts as an overlay candidate'
Assert (
    -not (Test-WeixinMainProcessWindowIdentity (
        [pscustomobject]@{Hwnd=[int64]7;ProcessPath='C:\Windows\notepad.exe'}) 100)
) 'a foreign process window is never an overlay candidate'
Assert (-not (Test-WeixinMainProcessWindowIdentity $null 100)) 'a missing identity is not an overlay candidate'
Assert (
    -not (Test-WeixinMainProcessWindowIdentity (
        [pscustomobject]@{Hwnd=[int64]9;ProcessPath=''}) 100)
) 'an identity without a process path is not an overlay candidate'
$overlayPreferred = Select-WeixinOverlayIdentity @(
    [pscustomobject]@{Hwnd=[int64]11;ClassName='Qt51514QWindowIcon';ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'},
    [pscustomobject]@{Hwnd=[int64]12;ClassName='Qt51514QWindowToolSaveBits';ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'}
)
Assert (($overlayPreferred.Hwnd -eq 12)) 'the search panel is preferred by its QWindowToolSaveBits class suffix'
Assert (
    (Select-WeixinOverlayIdentity @(
        [pscustomobject]@{Hwnd=[int64]14;ClassName='qt51514qwindowtoolsavebits';ProcessPath='C:\x\Weixin.exe'})).Hwnd -eq 14
) 'the panel class suffix match tolerates the Qt version prefix casing'
$overlayFallback = Select-WeixinOverlayIdentity @(
    [pscustomobject]@{Hwnd=[int64]13;ClassName='SomeOtherWindowClass';ProcessPath='C:\Program Files\Tencent\Weixin\Weixin.exe'}
)
Assert (($overlayFallback.Hwnd -eq 13)) 'any new main-process top-level window still works when no panel class matches'
Assert (($null -eq (Select-WeixinOverlayIdentity @()))) 'an empty overlay candidate list returns no identity'
Assert (
    (Test-WeixinSameProcessForeground 5001 77 { param($h) if ($h -eq 5001 -or $h -eq 5002) { [uint32]77 } else { $null } })
) 'a foreground window of the same process passes the panel phase guard'
Assert (
    -not (Test-WeixinSameProcessForeground 5003 77 { param($h) if ($h -eq 5001 -or $h -eq 5002) { [uint32]77 } else { $null } })
) 'a foreign foreground window fails the panel phase guard'
Assert (
    -not (Test-WeixinSameProcessForeground 5003 77 { param($h) $null })
) 'an unreadable foreground pid fails the panel phase guard'
Assert (Test-WeixinMainKeyboardFocusHeld 111 111 $false) 'focus on the main window itself holds the main keyboard focus'
Assert (Test-WeixinMainKeyboardFocusHeld 222 111 $true) 'focus on a child of the main window holds the main keyboard focus'
Assert (-not (Test-WeixinMainKeyboardFocusHeld 0 111 $false)) 'a zero focus handle means the main window thread lost keyboard focus'
Assert (-not (Test-WeixinMainKeyboardFocusHeld 0 111 $true)) 'a zero focus handle is never held even when the child flag is set'
Assert (-not (Test-WeixinMainKeyboardFocusHeld 333 111 $false)) 'focus on an unrelated top-level window means the main keyboard focus is lost'

# ---- Phase 2b：Invoke-LimitedTrustedOpen 的可重试打开错误 ----
$openRetryEvents=@(); $openRetryCode=$null
try {
    [void](Invoke-LimitedTrustedOpen {
        $script:openRetryEvents += 'open'
        throw 'OVERLAY_NOT_OPEN'
    } { $null } 2)
} catch { $openRetryCode=$_.Exception.Message }
Assert (($openRetryEvents.Count -eq 2 -and $openRetryCode -eq 'OVERLAY_NOT_OPEN')) 'a retryable open failure runs a second full attempt then rethrows its stable code'
$fatalOpenRuns=0; $fatalOpenCode=$null
try {
    [void](Invoke-LimitedTrustedOpen {
        $script:fatalOpenRuns++
        throw 'WX_ACTIVATION_FAILED'
    } { $null } 2)
} catch { $fatalOpenCode=$_.Exception.Message }
Assert (($fatalOpenCode -eq 'WX_ACTIVATION_FAILED' -and $fatalOpenRuns -eq 1)) 'a non-retryable open failure propagates immediately without a second attempt'

# ---- Phase 2b：提交前焦点确认链（脚本块参数化，离线 fake 元素） ----
$focusAlreadyDiag=@{}; $focusAlreadyCalls=@()
Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
    { $script:focusAlreadyCalls += 'guard'; $true } $null `
    { param($el) $script:focusAlreadyCalls += 'getfocus'; $true } `
    { param($el) $script:focusAlreadyCalls += 'setfocus' } `
    { param($el) $script:focusAlreadyCalls += 'click' } `
    -Diagnostics $focusAlreadyDiag -PollMilliseconds 5
Assert (
    (($focusAlreadyCalls -join ',') -eq 'guard,getfocus') -and
    $focusAlreadyDiag.focus_method -eq 'already'
) 'an already focused searchbox skips every recovery'
$setFocusDiag=@{}; $setFocusState=@{focused=$false}
Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
    { $true } $null `
    { param($el) $script:setFocusState.focused } `
    { param($el) $script:setFocusState.focused=$true } `
    { param($el) } `
    -Diagnostics $setFocusDiag -WaitMilliseconds 100 -PollMilliseconds 5
Assert (($setFocusDiag.focus_method -eq 'set_focus')) 'UIA SetFocus restores the searchbox keyboard focus'
$clickFocusDiag=@{}; $clickFocusState=@{focused=$false;clicked=$false}
Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
    { $true } $null `
    { param($el) $script:clickFocusState.focused } `
    { param($el) } `
    { param($el) $script:clickFocusState.clicked=$true; $script:clickFocusState.focused=$true } `
    -Diagnostics $clickFocusDiag -WaitMilliseconds 100 -PollMilliseconds 5
Assert (($clickFocusDiag.focus_method -eq 'click' -and $clickFocusState.clicked)) 'a verified center click is the last focus recovery'
$chainFailedCode=$null
try {
    [void](Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
        { $true } $null `
        { param($el) $false } `
        { param($el) } `
        { param($el) } `
        -Diagnostics @{} -WaitMilliseconds 100 -PollMilliseconds 5)
} catch { $chainFailedCode=$_.Exception.Message }
Assert (($chainFailedCode -eq 'SEARCH_INPUT_FOCUS_FAILED')) 'an unrestorable searchbox focus fails the chain with a stable code'
$chainLostCode=$null; $chainLostReads=0
try {
    [void](Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
        { $false } $null `
        { param($el) $script:chainLostReads++; $true } `
        { param($el) } `
        { param($el) } `
        -Diagnostics @{})
} catch { $chainLostCode=$_.Exception.Message }
Assert (($chainLostCode -eq 'FOREGROUND_LOST' -and $chainLostReads -eq 0)) 'a lost plugin foreground blocks the focus chain before reading the searchbox'
$chainRestoreState=@{guard=$false;restores=0}; $chainRestoredDiag=@{}
Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
    { $script:chainRestoreState.guard } `
    { $script:chainRestoreState.restores++; $script:chainRestoreState.guard=$true; $true } `
    { param($el) $script:chainRestoreState.guard } `
    { param($el) } `
    { param($el) } `
    -Diagnostics $chainRestoredDiag -PollMilliseconds 5
Assert (
    $chainRestoredDiag.focus_method -eq 'already' -and $chainRestoreState.restores -eq 1
) 'the focus chain restores the plugin foreground once before reading focus'
$chainClickLostCode=$null
try {
    [void](Invoke-WeixinSearchboxFocusChain ([pscustomobject]@{Id='box'}) `
        { $true } $null `
        { param($el) $false } `
        { param($el) } `
        { param($el) throw 'CLICK_TARGET_LOST' } `
        -Diagnostics @{} -WaitMilliseconds 100 -PollMilliseconds 5)
} catch { $chainClickLostCode=$_.Exception.Message }
Assert (($chainClickLostCode -eq 'SEARCH_INPUT_FOCUS_FAILED')) 'an unverified click target degrades the focus chain to a stable input failure'

# ---- Phase 2b：提交核实判据与兜底 ----
Assert (((Test-WeixinSearchSubmitted $true $true) -eq $false)) 'a focused searchbox with a present button is not yet submitted'
Assert ((Test-WeixinSearchSubmitted $false $true)) 'a searchbox that lost keyboard focus is submit evidence'
Assert ((Test-WeixinSearchSubmitted $true $false)) 'a disappeared search button is submit evidence'
Assert ((Test-WeixinSearchSubmitted $false $false)) 'a gone searchbox and button count as submitted'
$submitEnterDiag=@{}; $submitEnterEvents=@()
$submitEnterMethod = Invoke-WeixinSearchSubmitConfirmed `
    { $script:submitEnterEvents += 'enter' } `
    { param($el) $script:submitEnterEvents += 'state'; @{ searchbox_focus=$false; button_present=$true } } `
    { $script:submitEnterEvents += 'button' } `
    ([pscustomobject]@{Id='box'}) `
    -Diagnostics $submitEnterDiag -PollMilliseconds 5
Assert (
    ($submitEnterMethod -eq 'enter') -and (($submitEnterEvents -join ',') -eq 'enter,state')
) 'an immediately confirmed submit keeps only the atomic Enter path'
$submitFlow=@{entered=0;button=0;submitted=$false}; $submitFlowDiag=@{}
$submitFlowMethod = Invoke-WeixinSearchSubmitConfirmed `
    { $script:submitFlow.entered++ } `
    { param($el) @{ searchbox_focus=$true; button_present=(-not $script:submitFlow.submitted) } } `
    { $script:submitFlow.button++; $script:submitFlow.submitted=$true } `
    ([pscustomobject]@{Id='box'}) `
    -Diagnostics $submitFlowDiag -ConfirmWaitMilliseconds 100 -ButtonRetryWaitMilliseconds 100 -PollMilliseconds 5
Assert (
    ($submitFlowMethod -eq 'invoke_button') -and $submitFlow.entered -eq 1 -and $submitFlow.button -eq 1
) 'an unconfirmed Enter falls back to exactly one search button invoke'
$submitNoneDiag=@{}; $submitNoneCode=$null
try {
    [void](Invoke-WeixinSearchSubmitConfirmed `
        { } `
        { param($el) @{ searchbox_focus=$true; button_present=$true } } `
        $null `
        ([pscustomobject]@{Id='box'}) `
        -Diagnostics $submitNoneDiag -ConfirmWaitMilliseconds 100 -PollMilliseconds 5)
} catch { $submitNoneCode=$_.Exception.Message }
Assert (($submitNoneCode -eq 'SEARCH_SUBMIT_UNCONFIRMED')) 'a submit that never confirms without a button fallback fails with a stable code'
$submitRetryDiag=@{}; $submitRetryCode=$null
try {
    [void](Invoke-WeixinSearchSubmitConfirmed `
        { } `
        { param($el) @{ searchbox_focus=$true; button_present=$true } } `
        { } `
        ([pscustomobject]@{Id='box'}) `
        -Diagnostics $submitRetryDiag -ConfirmWaitMilliseconds 100 -ButtonRetryWaitMilliseconds 100 -PollMilliseconds 5)
} catch { $submitRetryCode=$_.Exception.Message }
Assert (($submitRetryCode -eq 'SEARCH_SUBMIT_UNCONFIRMED')) 'a submit that never confirms even after the button invoke fails with a stable code'

# ---- Phase 2b：压测单轮判定（stability-search.ps1 共用） ----
$stableQuery = New-SearchQuery '测试协会' '秘书长'
$stableText = ("测试协会 秘书长 联系人 13912345678`r`n全部`r`n文章`r`n账号`r`n更多搜索结果内容用于补足正文长度判定`r`n") * 3
Assert ((Test-SearchResultReady $stableText $stableQuery '测试协会' '秘书长' $true)) 'the stability sample text is a ready result page'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 (
        [pscustomobject]@{ok=$true;session_closed=$true;status='captured'}) `
        $stableText $stableQuery '测试协会' '秘书长' @()) -eq 'pass'
) 'a clean stability round passes'
Assert (
    (Get-WeixinStabilityRoundVerdict 1 (
        [pscustomobject]@{ok=$true;session_closed=$true;status='captured'}) `
        $stableText $stableQuery '测试协会' '秘书长' @()) -eq 'exit_code_nonzero'
) 'a nonzero exit code fails the stability round'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 $null `
        $stableText $stableQuery '测试协会' '秘书长' @()) -eq 'payload_missing'
) 'a missing stdout payload fails the stability round'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 (
        [pscustomobject]@{ok=$false;session_closed=$true;status='captured'}) `
        $stableText $stableQuery '测试协会' '秘书长' @()) -eq 'ok_false'
) 'a false ok field fails the stability round'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 (
        [pscustomobject]@{ok=$true;session_closed=$false;status='captured'}) `
        $stableText $stableQuery '测试协会' '秘书长' @()) -eq 'session_not_closed'
) 'an unclosed session fails the stability round'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 (
        [pscustomobject]@{ok=$true;session_closed=$true;status='inconclusive'}) `
        $stableText $stableQuery '测试协会' '秘书长' @()) -eq 'status_not_captured'
) 'a non-captured status fails the stability round'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 (
        [pscustomobject]@{ok=$true;session_closed=$true;status='captured'}) `
        '无正文' $stableQuery '测试协会' '秘书长' @()) -eq 'text_not_ready'
) 'decrypted text without the query fails the stability round'
Assert (
    (Get-WeixinStabilityRoundVerdict 0 (
        [pscustomobject]@{ok=$true;session_closed=$true;status='captured'}) `
        $stableText $stableQuery '测试协会' '秘书长' @($stableText)) -eq 'duplicate_text'
) 'text identical to an earlier round fails the stability round'
Assert ((Get-RedactedSummary '联系人王承展 18511597486') -notlike '*18511597486*') 'PII redacted from summaries'

$artifactDir = Join-Path ([IO.Path]::GetTempPath()) ('wechat-rpa-test-' + [guid]::NewGuid().ToString('N'))
try {
    $protectedArtifact = Protect-EvidenceArtifact $artifactDir @{ text='王承展 18511597486'; links=@('https://example.test') }
    $artifactBytes = [IO.File]::ReadAllText($protectedArtifact.artifact_ref)
    Assert ($artifactBytes -notlike '*18511597486*') 'artifact encrypted at rest'
    $roundtrip = Unprotect-EvidenceArtifact $protectedArtifact.artifact_ref
    Assert ($roundtrip.text -eq '王承展 18511597486') 'dpapi current-user roundtrip'
    $failureArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='failure'; error_code='DETAIL_TEXT_INVALID'
        message=Get-RedactedSummary '详情失败 18511597486'
    }
    $failureRoundtrip = Unprotect-EvidenceArtifact $failureArtifact.artifact_ref
    Assert ($failureRoundtrip.message -notlike '*18511597486*') 'failure evidence is redacted and encrypted'
    $cleanupFailureArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='failure';error_code='PLUGIN_CLOSE_TIMEOUT';stage='cleanup'
        result_artifact_id='safe-artifact-id';captured_at=[DateTimeOffset]::Now.ToString('o')
    }
    $cleanupFailureRoundtrip = Unprotect-EvidenceArtifact $cleanupFailureArtifact.artifact_ref
    Assert ($cleanupFailureRoundtrip.stage -eq 'cleanup' -and
        $cleanupFailureRoundtrip.error_code -eq 'PLUGIN_CLOSE_TIMEOUT') 'cleanup failure artifact stage and root code'
    Assert (($cleanupFailureRoundtrip | ConvertTo-Json -Compress) -notlike '*18511597486*') 'cleanup failure artifact has no PII'
    $inconclusiveArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='collect_result';status='inconclusive'
        records=@([pscustomobject]@{text='王承展 18511597486';ocr_text='协会 王承展 18511597486'})
    }
    $inconclusiveBytes = [IO.File]::ReadAllText($inconclusiveArtifact.artifact_ref)
    Assert ($inconclusiveBytes -notlike '*18511597486*') 'inconclusive evidence encrypted at rest'
    $inconclusiveRoundtrip = Unprotect-EvidenceArtifact $inconclusiveArtifact.artifact_ref
    Assert ($inconclusiveRoundtrip.records[0].text -eq '王承展 18511597486') 'inconclusive evidence retained for manual review'
    $semanticEvidence = "王承展`n手机 18511597486"
    $semanticArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='collect_result';status='found'
        records=@([pscustomobject]@{text=$semanticEvidence;ocr_text=$null})
        found_result=[pscustomobject]@{
            matched=$true;person_name='王承展';mobile='18511597486'
            evidence_quote=$semanticEvidence;confidence=1.0;reason='llm_semantic_binding'
            phone_type='mobile';normalized_phone='18511597486'
        }
    }
    $extractScript = Join-Path $PSScriptRoot '..\scripts\extract-mobile.ps1'
    $semanticOutput = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $extractScript `
        -ArtifactPath $semanticArtifact.artifact_ref -AssociationName '测试协会' -PersonName '王承展'
    Assert ($LASTEXITCODE -eq 0) 'encrypted LLM found result extraction exits zero'
    $semanticResult = $semanticOutput | ConvertFrom-Json
    Assert ($semanticResult.matched -eq $true -and
        $semanticResult.mobile -eq '18511597486' -and
        $semanticResult.phone_type -eq 'mobile') 'helper preserves validated LLM semantic binding'
    $landlineEvidence = '秘书处联系人王承展 电话（010）1234 5678'
    $landlineArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='collect_result';status='found'
        records=@([pscustomobject]@{text=$landlineEvidence;ocr_text=$null})
        found_result=[pscustomobject]@{
            matched=$true;person_name='王承展';mobile='（010）1234 5678'
            evidence_quote=$landlineEvidence;confidence=1.0;reason='llm_landline_binding'
            phone_type='landline';normalized_phone='010-12345678'
        }
    }
    $landlineOutput = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $extractScript `
        -ArtifactPath $landlineArtifact.artifact_ref -AssociationName '测试协会' -PersonName '王承展'
    Assert ($LASTEXITCODE -eq 0) 'encrypted landline found result extraction exits zero'
    $landlineResult = $landlineOutput | ConvertFrom-Json
    Assert ($landlineResult.matched -eq $true -and
        $landlineResult.mobile -eq '010-12345678' -and
        $landlineResult.phone_type -eq 'landline') 'helper outputs normalized landline with phone type'
    # 缺陷回归：最终汇总只持有列表座机时，工件必须带 source 指回列表正文，
    # 否则 records 无正文（uia_candidates_unavailable）、复核找不到证据而丢座机。
    $listPageEvidence = '秘书处联系人王承展 电话（010）1234 5678'
    $listPageArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='result_page_unbounded';association_name='测试协会';person_name='王承展'
        text=$listPageEvidence;links=@();captured_at=[DateTimeOffset]::Now.ToString('o')
    }
    $listLandlineArtifact = Protect-EvidenceArtifact $artifactDir @{
        kind='collect_result';status='found'
        source='result_page_unbounded';list_artifact_id=$listPageArtifact.artifact_id
        records=@(New-WeixinUiaCandidateExhaustionRecord 0)
        found_result=[pscustomobject]@{
            matched=$true;person_name='王承展';mobile='（010）1234 5678'
            evidence_quote=$listPageEvidence;confidence=1.0;reason='llm_landline_binding'
            phone_type='landline';normalized_phone='010-12345678'
        }
    }
    $listLandlineOutput = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $extractScript `
        -ArtifactPath $listLandlineArtifact.artifact_ref -AssociationName '测试协会' -PersonName '王承展'
    Assert ($LASTEXITCODE -eq 0) 'list landline without detail text reviews against the list artifact'
    $listLandlineExtraction = $listLandlineOutput | ConvertFrom-Json
    Assert ($listLandlineExtraction.matched -eq $true -and
        $listLandlineExtraction.mobile -eq '010-12345678' -and
        $listLandlineExtraction.phone_type -eq 'landline') 'list-sourced landline survives final artifact review'
} finally {
    if (Test-Path -LiteralPath $artifactDir) { Remove-Item -LiteralPath $artifactDir -Recurse -Force }
}

$opened=@(); $closed=0
$items=@(
    [pscustomobject]@{title='a';source='s';date='d';text='无号码';scroll_after=$false},
    [pscustomobject]@{title='a';source='s';date='d';text='重复';scroll_after=$false},
    [pscustomobject]@{title='b';source='s';date='d';text='王承展 18511597486';scroll_after=$false}
)
$result=Invoke-CollectFramework $items 10 '协会' '王承展' `
    {param($i) $script:opened += $i.title} {param($i) $i.text} {$script:closed++} {} $null
Assert ($result.status -eq 'found' -and $result.checked -eq 2) 'collect stop/dedupe'
Assert ($closed -eq 2) 'detail always closed'
Assert ($result.evidence_items.Count -eq 2 -and $result.evidence_items[0].text -eq '无号码') 'all checked detail evidence retained'
$many = 1..12 | ForEach-Object { [pscustomobject]@{title="t$_";source='s';date='d';text='无号码';scroll_after=$false} }
$limited = Invoke-CollectFramework $many 10 '协会' '姓名' {} {param($i) $i.text} {} {} $null
Assert ($limited.checked -eq 10) 'collect hard limit ten'
$elevenItems = 1..11 | ForEach-Object {
    [pscustomobject]@{
        title="limit-$_";source='s';date='d'
        text=if($_ -eq 11){'王承展 18511597486'}else{'无号码'}
        scroll_after=$false
    }
}
$elevenOpened=0
$elevenResult=Invoke-CollectFramework $elevenItems 10 '协会' '王承展' {
    $script:elevenOpened++
} {param($item)$item.text} {} {} $null
Assert ($elevenResult.status -eq 'not_found' -and $elevenResult.checked -eq 10) 'eleventh result can never be found'
Assert ($elevenOpened -eq 10) 'only first ten details are clicked'
$providerOpened=0; $providerClosed=0
$providerFailureResult = Invoke-CollectFramework @(
    [pscustomobject]@{title='first';source='s';date='d';text='王承展 18511597486';scroll_after=$false},
    [pscustomobject]@{title='must-not-open';source='s';date='d';text='无号码';scroll_after=$false}
) 10 '协会' '王承展' {$script:providerOpened++} {param($item) $item.text} {
    $script:providerClosed++
} {} {throw 'provider down'}
Assert ($providerFailureResult.status -eq 'inconclusive') 'provider failure never becomes not_found'
Assert ($providerOpened -eq 1 -and $providerClosed -eq 1) 'provider failure stops further clicks'

$dry = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $entry -Command search `
    -AssociationName '中国游艺设备游乐园协会' -PersonName '王承展'
Assert ($LASTEXITCODE -eq 0) 'dry exit'
$json = $dry | ConvertFrom-Json
Assert (-not $json.executed -and $json.query_present -and -not $json.query) 'dry no execution without plaintext query'

$stdinStart = New-Object Diagnostics.ProcessStartInfo
$stdinStart.FileName = (Get-Command powershell.exe -ErrorAction Stop).Source
$stdinStart.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$entry`" -ReadStdin"
$stdinStart.UseShellExecute = $false
$stdinStart.RedirectStandardInput = $true
$stdinStart.RedirectStandardOutput = $true
$stdinStart.CreateNoWindow = $true
$stdinProcess = New-Object Diagnostics.Process
$stdinProcess.StartInfo = $stdinStart
$previousInputEncoding = [Console]::InputEncoding
try {
    [Console]::InputEncoding = New-Object Text.UTF8Encoding($false)
    [void]$stdinProcess.Start()
    $stdinWriter = $stdinProcess.StandardInput
} finally { [Console]::InputEncoding = $previousInputEncoding }
$stdinWriter.WriteLine('{"command":"collect","association_name":"协会","person_name":"姓名","limit":99}')
$stdinWriter.Close()
$stdin = $stdinProcess.StandardOutput.ReadToEnd()
$stdinProcess.WaitForExit()
$stdinExitCode = $stdinProcess.ExitCode
$stdinProcess.Dispose()
$stdinJson = $stdin | ConvertFrom-Json
Assert ($stdinExitCode -eq 0 -and $stdinJson.limit -eq 10 -and -not $stdinJson.executed) 'stdin and limit'
Assert ($entryText -match 'stage=\$stage') 'failure artifact carries stage'
Assert ($entryText -match 'process_basename') 'failure artifact carries safe process identity'
Assert ($entryText -notmatch 'result_artifact_ref') 'failure artifact excludes full artifact path'
Assert ($entryText -notmatch 'foreground=.*title|title=\\$failureTitle') 'failure artifact excludes foreground title'
foreach ($requiredStage in @(
    'enum','activate','open','input_verify','search_wait','copy','list_judge','locate','click',
    'detail_settle','detail_copy','detail_judge','close','recover','scroll','cleanup'
)) {
    Assert ($entryText -match ([regex]::Escape("`$stage = '$requiredStage'"))) "stage present: $requiredStage"
}
Assert ($entryText -match 'Invoke-EvidenceJudge\s+\$text') 'project LLM judges list before details'
Assert (
    $entryText -match '(?s)if \(\$listJudge\.inconclusive\).*?status=''inconclusive''.*?Complete-WeixinPluginSession.*?session_closed=' -and
    $entryText -notmatch "\$stage\s*=\s*'visual_verify'"
) 'list text judge timeout or exception cleans up as inconclusive without visual_verify'
Assert ($entryText -notmatch 'if \(\$judge\) \{\s*\$listJudge = Invoke-EvidenceJudge') 'built-in list judge is never gated on external LLM availability'
Assert ($entryText -match "kind='result_page_unbounded'") 'unbounded list artifact is labeled'
Assert ($entryText -match "reason='screenshot_unchanged'") 'click failure metadata recorded'
Assert ($entryText -match "reason='detail_copy_unreadable'") 'unreadable detail copy metadata recorded'
Assert ($entryText -match 'text_length=if\(\$detail\)\{\$detail.Length\}else\{0\}') `
    'unreadable copy metadata keeps only its length'
Assert ($entryText -match 'list_judge_status=') 'list judge status retained in encrypted diagnostics'
Assert ($entryText -match 'list_judge_reason_code=') 'list judge safe reason code retained in encrypted diagnostics'
Assert ($libText -match 'if \(\$result\.token_usage\)') 'inconclusive judge preserves provider token usage'
Assert (
    $entryText -match "source='result_page_unbounded';list_artifact_id=\`$artifact\.artifact_id\s+list_judge_status=\`$listJudgeStatus\s+list_judge_reason_code=\`$listJudgeReasonCode"
) 'direct list hit artifact retains safe judge diagnostics'
Assert (
    $entryText -match "kind='collect_result';status=\`$status;checked=\`$checked;failures=\`$failures\s+source=Get-WeixinFoundResultSource\s+\`$foundJudge\s+\`$landlineJudge\s+\`$landlineFromList\s+list_artifact_id=\`$artifact\.artifact_id\s+records=\`$records"
) 'detail result links its unbounded list artifact and derives the source from list origin'
Assert ($entryText -match "source='result_page_unbounded'") 'found list result retains evidence source contract'
Assert ($entryText -match 'Test-NewOcrViewportHash \$ocrHashes \$candidateOcrHash') 'duplicate ocr viewport stops'
Assert (
    $entryText -notmatch 'visual_verify|wechat-ocr-list-verify|visualOcr|visualViewportHash|RESULT_PAGE_VISUAL_STATE_INVALID'
) 'formal result relevance never uses screenshot OCR or visual judge'
Assert ($entryText -match 'kind=''failure''[\s\S]*llm_usages=if \(\$llmUsages\)') 'failure artifact preserves available llm usage'
Assert ($entryText -match "'WINDOW_RECT_FAILED'") 'window rect distinct error'
Assert ($entryText -match 'Complete-WeixinPluginSession') 'search and collect use strict cleanup helper'
Assert ($entryText -match '\$sessionCleanupAttempted\s*=\s*\$true') 'cleanup attempt is recorded before execution'
Assert ($entryText -match '-not \$sessionCleanupAttempted') 'failed explicit cleanup is not retried in finally'
Assert ($entryText -match '\$detailCloseInProgress\s*=\s*\$true') 'detail close is marked before Ctrl+W'
Assert (([regex]::Matches(
    $entryText,
    [regex]::Escape('$returnResult = & $returnToResultPage')
)).Count -eq 5) 'each detail branch uses the shared session return transition'
$productionStart = $entryText.IndexOf(
    '$pluginIdentity = Invoke-LimitedTrustedOpen $openSouyisou $verifySouyisou 2',
    [StringComparison]::Ordinal)
Assert ($productionStart -gt 0) 'the formal open entry point keeps its single shared trusted-open call'
$productionText = $entryText.Substring($productionStart)
Assert (
    $libText -match '\$usedIndependentDetail = \[int64\]\$current\.Hwnd -ne \[int64\]\$Session\.ListHwnd' -and
    $libText -match "& \`$SendChord @\('CTRL','W'\)" -and
    $libText -notmatch "@\('ALT','LEFT'\)"
) 'shared return transition always uses ctrl+w to close detail'
Assert ($entryText -match '\$returnToResultPage') 'detail close recovery uses the shared state transition'
Assert (
    $entryText -notmatch '\$recoveryDeadline|Test-ResultPageEvidence \$returned \$text' -and
    $entryText -match 'hwnd=\$returnedHwnd;session_closed=\$false;evidence_verified=\$true'
) 'window recovery does not depend on copied result-page content'
Assert (
    ([regex]::Matches(
        $entryText,
        '\$recoveryEvidenceUnavailable=\$true'
    )).Count -eq 5 -and
    $entryText -match 'Get-WeixinCollectStatus' -and
    $libText -match "return 'inconclusive'"
) 'natural session close remains an inconclusive content outcome'
Assert (
    $libText -match '(?s)-not \$listExists.*?foreach \(\$ownedHwnd in \$Session\.OwnedPluginHwnds\).*?\$Session\.NaturallyClosed = \$true.*?return \[int64\]0' -and
    $entryText -match 'if \(\$windowSession\.NaturallyClosed\)'
) 'trusted main with every owned plugin gone is accepted as a naturally closed session'
Assert (
    $entryText -match '(?s)if \(-not \(Test-WeixinReadableDetailCopy \$detail \$text\)\).*?\$returnResult = & \$returnToResultPage.*?continue' -and
    $entryText.IndexOf('Test-WeixinReadableDetailCopy $detail $text', [StringComparison]::Ordinal) -lt
        $entryText.IndexOf('Test-DetailNeedsOcr $detail', [StringComparison]::Ordinal)
) 'unreadable copied detail skips OCR and judge then returns for the next candidate'
Assert (
    $entryText -match '(?s)if \(-not \(Test-WeixinDetailOpened \$beforeHash \$afterHash\)\).*?\$checked\+\+; \$failures\+\+\s+continue'
) 'an unchanged click is counted and skipped without ending the collection'
Assert (
    $entryText -match '(?s)\$detailOpenDeadline.*?Add-WeixinWindowSessionForeground.*?Get-TrustedForegroundIdentity -RequirePlugin.*?''detail''.*?\$after = & \$capture'
) 'production accepts a new independently opened detail hwnd only after a guarded click, a poll-until-change wait and full plugin identity validation'
$detailSettleIndex = $productionText.IndexOf("`$stage = 'detail_settle'", [StringComparison]::Ordinal)
$detailCopyIndex = $productionText.IndexOf("`$stage = 'detail_copy'", $detailSettleIndex, [StringComparison]::Ordinal)
$detailSettleText = $productionText.Substring($detailSettleIndex, $detailCopyIndex - $detailSettleIndex)
Assert (
    $detailSettleIndex -gt $productionText.IndexOf('Test-WeixinDetailOpened $beforeHash $afterHash', [StringComparison]::Ordinal) -and
    $detailSettleText -match 'Wait-WeixinDetailSettled \$pluginGuard' -and
    $detailSettleText -match '& \$assertWorkBudget 65000' -and
    ([regex]::Matches($productionText, 'Wait-WeixinDetailSettled \$pluginGuard')).Count -eq 1
) 'formal collect waits exactly once after detail confirmation and before content copy'
Assert (
    $productionText -match '(?s)& \$assertWorkBudget 95000.*?Invoke-SafeMouseClick.*?\$detailOpenDeadline.*?& \$assertWorkBudget 65000\s+Wait-WeixinDetailSettled'
) 'detail click and settle budgets retain the final cleanup minute'
Assert (
    $libText -match 'function Wait-WeixinDetailSettled' -and
    $libText -match '\[ValidateRange\(1,30000\)\]\[int\]\$DelayMilliseconds = 5000'
) 'detail settle delay has one testable 5000 ms default'
Assert (
    $entryText -match '\$preexistingPluginHwnds = \[Collections\.Generic\.HashSet\[int64\]\]::new\(\)' -and
    $entryText -match 'New-WeixinWindowSession \(\[int64\]\$main\.Hwnd\)' -and
    $libText -match '(?s)\$Session\.PreexistingPluginHwnds\.Contains\(\$hwnd\).*?throw ''PREEXISTING_PLUGIN_REJECTED'''
) 'production detail handoff rejects every trusted plugin hwnd that predated this session'
Assert (
    $libText -match '(?s)\$Session\.OwnedPluginHwnds\.Contains\(\[int64\]\$current\.Hwnd\).*?throw ''FOREGROUND_LOST''' -and
    $libText -match '(?s)\[int64\]\$returned\.Hwnd -ne \[int64\]\$Session\.ListHwnd.*?throw ''RECOVERY_FAILED'''
) 'detail recovery rejects external, untrusted, and unseen plugin hwnds before result-page input'
Assert (
    $libText -match '(?s)\$usedIndependentDetail -and\s+\(Test-WeixinMainIdentity \$returned.*?\$Session\.MainHwnd' -and
    $libText -match '(?s)\$listIdentity = & \$GetWindowIdentityByHwnd.*?\$Session\.OwnedPluginHwnds\.Contains.*?Test-WeixinForegroundIdentity.*?& \$ActivateWindow' -and
    $entryText -match '(?s)Invoke-WeixinWindowSessionReturnToList.*?Get-WindowIdentityByHwnd.*?IsWindow.*?\$activateWindow'
) 'independent detail may restore only its existing strictly trusted list from trusted main'
Assert (
    $entryText -match '(?s)\$pluginHwnd = \[IntPtr\]\$returnedHwnd.*?\$stage = ''cleanup''.*?Complete-WeixinPluginSession' -and
    $entryText -match 'Close-WeixinWindowSession \$windowSession'
) 'detail recovery rebinds terminal cleanup to the proven current session hwnd'
Assert (
    $libText -match '(?s)\$targets = @\(\$Session\.OwnedPluginHwnds \| Sort-Object.*?foreach \(\$target in \$targets\)'
) 'terminal cleanup closes the current detail hwnd and every previously seen session hwnd'
Assert ($entryText -notmatch 'Complete-WeixinLayeredSession') 'terminal cleanup never guesses an internal detail layer'
Assert ($entryText -match 'cleanup_error_code=if \(\$stage -eq ''cleanup''\)') 'failure artifact records concrete cleanup error code'
Assert ($entryText -match 'session_closed=') 'successful session result reports closure'
Assert ($entryText -match "'SESSION_CLEANUP_FAILED'") 'cleanup failure blocks next batch item'
Assert ($entryText -match '\[ValidateRange\(10000,60000\)\]\[int\]\$SearchReadyTimeoutMilliseconds\s*=\s*15000') 'slow network readiness timeout defaults above ten seconds'
Assert ($entryText -match '\$null\s+-ne\s+\$inputObject\.search_ready_timeout_milliseconds') 'stdin zero timeout reaches explicit range validation'
Assert ($entryText -match "catch\s*\{\s*throw 'INVALID_SEARCH_READY_TIMEOUT'\s*\}") 'stdin timeout conversion errors use stable code'
Assert ($entryText -match '\$stdinSearchReadyTimeout\s+-lt\s+10000') 'stdin timeout validates before assigning validated parameter'
Assert ($entryText -match 'Test-SearchResultReady\s+\$candidateText\s+\$query') 'search readiness uses copied result signal'
Assert (
    ([regex]::Matches($productionText,'& \$send @\(''CTRL'',''TAB''\) \$pluginGuard')).Count -eq 0
) 'formal search and collect do not use the unsupported native article switch chord'
$initialReadyIndex = $productionText.IndexOf(
    'if ($readySamples -lt 2)', [StringComparison]::Ordinal)
$listJudgeIndex = $productionText.IndexOf(
    "`$stage = 'list_judge'", [StringComparison]::Ordinal)
Assert (
    $initialReadyIndex -ge 0 -and $listJudgeIndex -gt $initialReadyIndex
) 'initial stable result text flows directly to the list judge'
Assert (
    $productionText.IndexOf('$initialViewport = & $newPluginViewport', [StringComparison]::Ordinal) -gt
        $initialReadyIndex -and
    $productionText.IndexOf('Get-WeixinUiaResultDescriptors', [StringComparison]::Ordinal) -gt
        $initialReadyIndex
) 'trusted viewport and UIA detail candidates are built after the stable result list is ready'
Assert (
    $productionText -notmatch 'Get-WeixinArticleTab|Find-DarkThemeCategoryTabBands|SetCursorPos\(\$article|articleX|articleY'
) 'removed article switching has no pixel UIA or fixed-coordinate category fallback'
Assert (
    $productionText -notmatch 'Find-DarkThemeCardBands|x_ratio|y_ratio|LocatorPath' -and
    $entryText -match 'Select-WeixinUiaResultTargets' -and
    $entryText -match 'TryGetClickablePoint'
) 'formal detail collection uses only UIA clickable points for element targeting'
Assert (
    $entryText -match 'SetThreadDpiAwarenessContext' -and
    $entryText -match 'AreDpiAwarenessContextsEqual' -and
    $entryText -match "(?s)ConvertTo-WeixinPhysicalClickPoint.*?'PerMonitorV2'"
) 'UIA physical clicks require a verified Per-Monitor V2 thread context'
Assert ($entryText -match '\$stage\s*=\s*''input_verify''') 'input focus failures use explicit input_verify stage'
Assert ($entryText -match 'Invoke-VerifiedWeixinUaSearchSubmission') 'entry point verifies UIA value-pattern input readback before submission'
$focusedInputIndex = $entryText.IndexOf(
    'Invoke-VerifiedWeixinUaSearchSubmission',
    $productionStart,
    [StringComparison]::Ordinal)
$freshOpenIndex = $entryText.LastIndexOf(
    'Invoke-LimitedTrustedOpen $openSouyisou $verifySouyisou 2',
    $focusedInputIndex,
    [StringComparison]::Ordinal)
$focusCriticalSection = $entryText.Substring(
    $freshOpenIndex, $focusedInputIndex - $freshOpenIndex)
# $restorePluginForeground 的定义只是惰性 scriptblock 字面量（search_wait 复制失败时才
# 会调用），定义本身不在回读路径上执行；剥离该定义后再核对「无激活调用」。
$restoreDefinition = $null
if ($focusCriticalSection -match '(?s)\$restorePluginForeground = \{.*?\r?\n        \}') {
    $restoreDefinition = $Matches[0]
}
$focusExecutableText = if ($restoreDefinition) {
    $focusCriticalSection.Replace($restoreDefinition, '')
} else { $focusCriticalSection }
Assert (
    $focusExecutableText -notmatch 'CopyFromScreen|SetCursorPos|SendLeftClick|SendWheel' -and
    $focusExecutableText -notmatch '&\s*\$activateWindow'
) 'single trusted open reaches paste/readback without screenshot mouse or activation'
Assert ($libText -notmatch '\$Refocus|for \(\$attempt = 1; \$attempt -le 2') 'post-paste mismatch never triggers Enter-based refocus'
Assert ($entryText -notmatch '(?m)\bquery=') 'logs and artifacts do not add plaintext query fields'
Assert ($entryText -match '\[switch\]\$VerifyInputOnly') 'explicit input-only probe switch exists'
$probeBranchStart = $entryText.IndexOf('if ($VerifyInputOnly)', [StringComparison]::Ordinal)
$probeCleanupIndex = $entryText.IndexOf('Complete-WeixinPluginSession', $probeBranchStart, [StringComparison]::Ordinal)
$probeClipboardRestoreIndex = $entryText.IndexOf('$clipboardCaptured = $false', $probeBranchStart, [StringComparison]::Ordinal)
$probeOutputIndex = $entryText.IndexOf('submitted=$false', $probeBranchStart, [StringComparison]::Ordinal)
$probeReadyIndex = $entryText.IndexOf("`$stage = 'search_wait'", $probeBranchStart, [StringComparison]::Ordinal)
Assert (
    $probeBranchStart -ge 0 -and $probeCleanupIndex -gt $probeBranchStart -and
    $probeClipboardRestoreIndex -gt $probeBranchStart -and
    $probeCleanupIndex -gt $probeClipboardRestoreIndex -and
    $probeOutputIndex -gt $probeCleanupIndex -and $probeReadyIndex -gt $probeOutputIndex
) 'input-only probe restores clipboard, closes plugin, then exits before ready processing'
Assert ($entryText -match "throw 'CLIPBOARD_RESTORE_FAILED'") 'input-only clipboard restore fails loud'
Assert ($entryText -match 'input_verified=\$true; submitted=\$false') 'input-only success output is query-free and explicitly unsubmitted'
Assert (
    $entryText -match 'readback_matched=\[bool\]\$inputDiagnostics\.readback_matched' -and
    $entryText -notmatch 'locator_found|post_click_structure|final_structure'
) 'failure artifact retains only the keyboard readback diagnostic'
Assert ($entryText -match '\$readySamples\s+-lt\s+2') 'search readiness requires stable repeated evidence'
Assert (
    $entryText -notmatch "throw 'SEARCH_RESULTS_TIMEOUT'" -and
    $entryText -match "reason='list_text_unavailable'" -and
    $entryText -match '(?s)if \(\$readySamples -lt 2\).*?status=''inconclusive''.*?Complete-WeixinPluginSession'
) 'unavailable list text is a cleaned inconclusive query outcome'
Assert ($entryText -match '\$uiaEnumerationRecoveryAttempts\s*-lt\s*1') 'UIA enumeration recovery is limited to one retry'
Assert (
    $productionText -notmatch 'CARD_LOCATE_FAILED|explicitItems' -and
    $productionText -match 'New-WeixinUiaCandidateExhaustionRecord \$checked' -and
    $productionText -match '(?s)if \(-not \$newCount\) \{\s+\$records \+= New-WeixinUiaCandidateExhaustionRecord \$checked'
) 'production UIA exhaustion is a normal bounded enumeration outcome'
Assert ($entryText -match '\$clickForegroundRecoveryUsed') 'pre-click foreground recovery is limited per card'
Assert ($libText -match 'function Test-OrRestoreTrustedForeground') 'foreground recovery revalidates trusted hwnd'
Assert (
    ([regex]::Matches(
        $productionText,
        'Invoke-LimitedTrustedOpen \$openSouyisou \$verifySouyisou 2'
    )).Count -eq 1
) 'formal search and collect share exactly one trusted open call with two full attempts'
# ---- Phase 2b：入口静态契约（打开状态机 / 提交核实 / 诊断输出） ----
Assert ($entryText -match 'ESC=0x1B') 'the escape key is mapped for overlay cleanup'
Assert (
    $productionText -notmatch "@\('CTRL','F'\) \$mainGuard; Start-Sleep -Milliseconds 400" -and
    $entryText -match '\$openSouyisou = \{'
) 'search and collect open through the overlay state machine instead of the blind key timing'
Assert (
    $entryText -match '\[ValidateSet\(''auto'',''invoke'',''keys'',''legacy''\)\]\[string\]\$OpenTrigger=''auto'''
) 'the open trigger mode is selectable for the real-machine A/B'
Assert (
    $entryText -match '\$verifySouyisou' -and
    $entryText -match '\$script:openedSouyisouIdentity'
) 'the open verify checks the enumerated identity instead of only the foreground'
Assert (
    $entryText -match '\$resetSouyisouSession' -and
    $entryText -match "'OVERLAY_NOT_OPEN'" -and
    $entryText -match "'OPEN_ENTRY_NOT_FOCUSED'" -and
    $entryText -match "'SEARCHBOX_NOT_FOUND'" -and
    $entryText -match "'SEARCH_INPUT_FOCUS_FAILED'" -and
    $entryText -match "'SEARCH_SUBMIT_UNCONFIRMED'"
) 'the input retry resets the session and accepts every reopenable open error'
$openDiagBlock = [regex]::Match($entryText, '(?s)\$openDiagnostics = @\{.*?\r?\n        \}').Value
$inputDiagBlock = [regex]::Match($entryText, '(?s)\$inputDiagnostics = @\{.*?\r?\n        \}').Value
Assert (
    $openDiagBlock -and $openDiagBlock -notmatch '\$query|\$PersonName|\$AssociationName|\$text\b' -and
    $inputDiagBlock -and $inputDiagBlock -notmatch '\$query|\$PersonName|\$AssociationName|\$text\b'
) 'open and input diagnostics carry only counters enums and milliseconds'
Assert (
    ([regex]::Matches($entryText, '\} \+ \$diagnosticsOutput')).Count -ge 7 -and
    $entryText -match 'open_diagnostics=\$openDiagnostics' -and
    $entryText -match 'input_diagnostics=\$inputDiagnostics' -and
    $entryText -match 'copy_summary=\$copySummary' -and
    $entryText -match '\$searchCopyDiagnostics' -and
    $entryText -match '\$detailCopyDiagnostics'
) 'success outputs and failure artifacts carry open input and copy diagnostics with split copy scopes'
Assert (
    $entryText -match '\$waitNewPluginWindow 1200' -and
    ([regex]::Matches($entryText, '\$waitNewPluginWindow 3000')).Count -eq 2
) 'the invoke path waits 1200 ms for the plugin window while keys and legacy keep 3000 ms'
Assert (
    ([regex]::Matches($entryText, '\$copyFailureCounts = @\{\}')).Count -eq 1
) 'search wait failure counting reuses the single table referenced by copy_summary'
$step7StartIndex = $entryText.IndexOf('# 步骤 7', [StringComparison]::Ordinal)
$step7EndIndex = $entryText.IndexOf(
    '$script:openedSouyisouIdentity = $newPluginIdentity',
    $step7StartIndex, [StringComparison]::Ordinal)
$step7Text = ''
if ($step7StartIndex -ge 0 -and $step7EndIndex -gt $step7StartIndex) {
    $step7Text = $entryText.Substring($step7StartIndex, $step7EndIndex - $step7StartIndex)
}
$step7NaturalIndex = $step7Text.IndexOf('natural_fg_ms', [StringComparison]::Ordinal)
$step7ActivateIndex = $step7Text.IndexOf('& $activateWindow', [StringComparison]::Ordinal)
Assert (
    $step7NaturalIndex -ge 0 -and $step7ActivateIndex -gt $step7NaturalIndex
) 'step 7 waits for the natural foreground of the new page window before any activation'
Assert (
    $step7Text -match 'naturalConfirmed' -and
    $step7Text -match '\$openDiagnostics\.hosting' -and
    $step7Text -match "'docked'" -and
    $step7Text -match "'toplevel'"
) 'step 7 confirms the page foreground twice and records the docked or toplevel hosting form'
Assert (
    $step7Text -match '(?s)\$requestCloseWindow.*?IsWindowVisible.*?throw ''SOUYISOU_WINDOW_UNTRUSTED'''
) 'an unconfirmed page foreground closes the freshly opened plugin window before failing the open'
Assert (
    $entryText -match 'Get-WeixinOpenPathAfterPluginWait \$path \(\$null -ne \$newPluginIdentity\)'
) 'the trigger loop consults the pure next-path decision after every plugin window wait'
Assert (
    $entryText -match '\$downSends = 0' -and
    $entryText -match "'send_down'" -and
    $entryText -notmatch "& \$send @\('DOWN'\) \$mainGuard\r?\n\s+\$downSends = "
) 'the keys path checks entry focus first and only sends Down when the entry is unfocused'
Assert (
    $entryText -match '(?s)elseif \(\$path -eq ''invoke''\) \{.*?try \{.*?TryGetCurrentPattern.*?\$entryInvokePattern\.Invoke\(\).*?\} catch \{\s*\$path = Get-WeixinOpenNextTrigger \$path; continue'
) 'the invoke path treats pattern and COM failures as a fallback to the keys path'
Assert (
    $entryText -match '\$overlayCandidates \+= \$overlayIdentity' -and
    $entryText -match 'Select-WeixinOverlayIdentity \$overlayCandidates'
) 'the overlay finder collects main-process candidates then applies the panel class preference'
$openMachineStart = $entryText.IndexOf('$openSouyisou = {', [StringComparison]::Ordinal)
$openMachineEnd = $entryText.IndexOf('$requestCloseWindow = {', $openMachineStart, [StringComparison]::Ordinal)
$openMachineText = $entryText.Substring($openMachineStart, $openMachineEnd - $openMachineStart)
Assert (
    $openMachineStart -ge 0 -and $openMachineEnd -gt $openMachineStart -and
    ([regex]::Matches($openMachineText, '& \$send @\([^\r\n]+\$mainGuard')).Count -eq 0 -and
    ([regex]::Matches($openMachineText, '& \$send @\([^\r\n]+\$mainProcessGuard')).Count -ge 8
) 'every panel phase key delivery uses the main-process foreground guard instead of the main window guard'
Assert (
    $openMachineText -match '\$openDiagnostics\.panel_foreground = \(' -and
    $entryText -match 'panel_foreground=\$false'
) 'the open diagnostics record whether the panel held the foreground at trigger time'
Assert (
    $entryText -match '\$script:weixinProcessInfoCache = @\{\}' -and
    $entryText -match 'Get-WeixinCachedProcessInfo' -and
    $entryText -match '\$processInfo\.Name -eq ''WeChatAppEx'''
) 'the window snapshot caches process info by pid and filters to the two WeChat processes'
# ---- F1/F2/F3：主窗口键盘焦点核实、停靠形态识别与面板可见性守卫（源码契约） ----
Assert (
    $entryText.IndexOf('$ensureMainKeyboardFocus = {', [StringComparison]::Ordinal) -gt 0 -and
    $entryText -match 'Test-WeixinMainKeyboardFocusHeld'
) 'the main keyboard focus ensure step is defined before the open machine'
$firstEnsureIndex = $openMachineText.IndexOf(
    '& $ensureMainKeyboardFocus', [StringComparison]::Ordinal)
$firstCtrlfIndex = $openMachineText.IndexOf(
    '& $send @(''CTRL'',''F'')', [StringComparison]::Ordinal)
Assert (
    $firstEnsureIndex -ge 0 -and $firstCtrlfIndex -gt $firstEnsureIndex
) 'the open machine verifies main keyboard focus before the first Ctrl+F'
$resendBranchIndex = $openMachineText.IndexOf(
    "`$overlayDecision -eq 'resend'", [StringComparison]::Ordinal)
$resendEnsureIndex = $openMachineText.IndexOf(
    '& $ensureMainKeyboardFocus', $resendBranchIndex, [StringComparison]::Ordinal)
$resendSendIndex = $openMachineText.IndexOf(
    '& $send @(''CTRL'',''F'')', $resendBranchIndex, [StringComparison]::Ordinal)
Assert (
    $resendBranchIndex -ge 0 -and
    $resendEnsureIndex -gt $resendBranchIndex -and
    $resendSendIndex -gt $resendEnsureIndex
) 'the Ctrl+F resend re-verifies main keyboard focus before resending'
Assert (
    ([regex]::Matches($openMachineText,
        [regex]::Escape("if (-not (& `$overlayVisibleGuard)) { throw 'OVERLAY_CLOSED' }"))).Count -eq 4
) 'every keys and legacy Down or Enter is preceded by an overlay visibility guard'
Assert (
    ([regex]::Matches($openMachineText,
        '(?s)if \(& \$overlayVisibleGuard\) \{\s*try \{ & \$send @\(''ESC''\) \$mainProcessGuard \} catch \{\}\s*\}')).Count -eq 2
) 'Esc cleanup is skipped when the overlay panel is no longer visible'
Assert (
    $entryText -match '\$enumVisibleWindowsAll = \{' -and
    $entryText -match 'EnumChildWindows'
) 'the All snapshot enumerates main window child windows on top of the top-level snapshot'
$overlayFinderStartIndex = $entryText.IndexOf(
    '$findNewOverlayIdentity = {', [StringComparison]::Ordinal)
$overlayFinderEndIndex = $entryText.IndexOf(
    '$findNewPluginIdentity = {', $overlayFinderStartIndex, [StringComparison]::Ordinal)
Assert (
    $overlayFinderStartIndex -ge 0 -and $overlayFinderEndIndex -gt $overlayFinderStartIndex -and
    -not $entryText.Substring($overlayFinderStartIndex,
        $overlayFinderEndIndex - $overlayFinderStartIndex).Contains('$enumVisibleWindowsAll') -and
    $entryText.Substring($overlayFinderEndIndex).Contains('& $enumVisibleWindowsAll')
) 'the panel finder stays on the top-level snapshot while the plugin finder uses the All snapshot'
Assert (
    $entryText -match '(?s)\$preexistingPluginHwnds = \[Collections\.Generic\.HashSet\[int64\]\]::new\(\)\s*foreach \(\$visibleWindow in \(& \$enumVisibleWindowsAll\)\)'
) 'the preexisting plugin baseline is collected from the child-aware All snapshot'
Assert (
    $entryText -match '\[double\]\$resultSizeDpi / 144\.0' -and
    $entryText -match 'GetDpiForWindow\(\$pluginHwnd\)' -and
    $entryText -match '\$pluginHwnd\.ToInt64\(\) \$rect \$resultSizeScale' -and
    (Select-WeixinUiaResultTargets @() '协会' '联系人' ([pscustomobject]@{Left=0;Top=0;Right=10;Bottom=10}) ([double]192 / 144)).Count -eq 0
) 'the result card size thresholds are scaled from the search window DPI before selection'
# ---- SendInput 适配层的入口静态契约 ----
Assert ($entryText -notmatch 'keybd_event|mouse_event') 'entry no longer declares or calls the legacy keybd_event and mouse_event APIs'
Assert (
    $entryText -match 'SendKeyChord' -and
    $entryText -match 'SendLeftClick' -and
    $entryText -match 'SendWheel' -and
    $entryText -match 'GetClipboardSequenceNumber' -and
    $entryText -match 'GetClipboardOwner' -and
    $entryText -match 'WindowFromPoint' -and
    $entryText -match 'GetAncestor' -and
    $entryText -match 'GetCursorPos'
) 'entry wires the atomic SendInput and clipboard provenance Win32 surface'
Assert (([regex]::Matches($productionText, 'Invoke-WeixinVerifiedClipboardCopy')).Count -eq 2) 'search wait and detail copy share exactly the verified clipboard copy path'
Assert ($entryText -notmatch 'Clipboard\]::Clear\(\)\s*\r?\n\s*& \$send @\(''CTRL'',''A''\)') 'the unverified clear-then-copy sequence is gone from the entry'
Assert (
    $entryText.IndexOf('$restorePluginForeground = {', [StringComparison]::Ordinal) -lt
    $entryText.IndexOf("`$stage = 'search_wait'", [StringComparison]::Ordinal)
) 'search wait copy can restore the trusted plugin foreground'
Assert (
    $entryText -match '\$detailOpenDeadline' -and
    $entryText -match '\$clickTargetGuard' -and
    $entryText -match '\$scrollTargetGuard' -and
    $entryText -match 'scroll_target_unverified' -and
    $entryText -match 'copy_failure='
) 'entry carries the polling wait and hit-target guards'
$sessionRegistrationIndex = $productionText.IndexOf(
    'New-WeixinWindowSession', [StringComparison]::Ordinal)
$singleOpenSection = $productionText.Substring(0, $sessionRegistrationIndex)
Assert (
    $sessionRegistrationIndex -gt 0 -and
    $singleOpenSection -notmatch 'Close-WeixinPluginSession|Test-FreshWeixinPluginIdentity|closedPluginHwnd'
) 'formal search registers the first trusted plugin without pre-close and reopen'
Assert (
    $entryText -match '\$workDeadline = if \(\$Command -in @\(''search'',''collect''\)\)' -and
    $entryText -match '\[DateTimeOffset\]::UtcNow\.AddMinutes\(9\)'
) 'formal search and collect reserve the final minute for cleanup'
Assert ($libText -match 'function Assert-WeixinWorkBudget') `
    'work deadline uses a testable stable budget guard'
$budgetNow = [DateTimeOffset]::Parse('2026-08-05T00:00:00Z')
Assert (
    (Assert-WeixinWorkBudget $budgetNow.AddMilliseconds(120000) 120000 { $budgetNow }) -eq 120000
) 'long call may start exactly when its timeout plus cleanup reserve remain'
$longBudgetRejected=$false
try {
    [void](Assert-WeixinWorkBudget `
        $budgetNow.AddMilliseconds(119999) 120000 { $budgetNow })
} catch { $longBudgetRejected=$_.Exception.Message -eq 'WECHAT_WORK_TIMEOUT' }
Assert ($longBudgetRejected) 'long call is rejected when it would consume the cleanup reserve'
Assert (
    ([regex]::Matches($entryText,'& \$assertWorkBudget 120000')).Count -eq 3 -and
    ([regex]::Matches($entryText,'& \$assertWorkBudget 90000')).Count -eq 1 -and
    ([regex]::Matches($entryText,'& \$assertWorkBudget 60000')).Count -ge 4 -and
    $entryText -match "'FOREGROUND_LOST','WECHAT_WORK_TIMEOUT'"
) 'blocking open judge and OCR calls reserve their timeout plus cleanup minute'
# ---- 座机降级（手机优先，无手机用座机）：共享工具、判定与主流程契约 ----
Assert ((Get-LandlineCandidates '办公室 010-12345678，传真 010-87654321').Count -eq 2) 'landline extraction finds both numbers'
Assert ((Get-LandlineCandidates '热线 400-1234567').Count -eq 0) 'hotline numbers never match the landline pattern'
Assert ((Get-LandlineCandidates '成立于2026-12-04').Count -eq 0) 'date strings never match the landline pattern'
Assert ((ConvertTo-NormalizedLandline '（010）1234 5678') -eq '010-12345678') 'fullwidth parenthesized area normalizes'
Assert ((ConvertTo-NormalizedLandline '(021) 12345678') -eq '021-12345678') 'ascii parenthesized area normalizes'
Assert ((ConvertTo-NormalizedLandline '010 12345678') -eq '010-12345678') 'space after area code normalizes'
Assert ((ConvertTo-NormalizedLandline '0571-1234567') -eq '0571-1234567') 'seven digit host keeps its area normalization'
Assert ((ConvertTo-NormalizedLandline '0571-88888888 转 801') -eq '0571-88888888转801') 'chinese extension normalizes'
Assert ((ConvertTo-NormalizedLandline '0571-88888888-801') -eq '0571-88888888转801') 'hyphen extension normalizes'
Assert ((ConvertTo-NormalizedLandline '0571-88888888 ext.801') -eq '0571-88888888转801') 'ext extension normalizes'
Assert ((ConvertTo-NormalizedLandline '0571-88888888分机801') -eq '0571-88888888转801') 'fenji extension normalizes'
Assert ($null -eq (ConvertTo-NormalizedLandline '021-6666666')) 'two digit area requires eight digit host'
Assert ($null -eq (ConvertTo-NormalizedLandline '010-1234567')) '010 requires eight digit host'
Assert ($null -eq (ConvertTo-NormalizedLandline '12345678')) 'bare seven digit number has no area code'
Assert ($null -eq (ConvertTo-NormalizedLandline '13812345678')) 'mobile numbers are never landlines'
Assert ($null -eq (ConvertTo-NormalizedLandline '800-1234567')) '800 hotline is not a landline'
Assert ((Get-ContactPhoneType '138 1234-5678') -eq 'mobile') 'separator spaced mobile is classified as mobile'
Assert ((Get-ContactPhoneType '（010）1234 5678') -eq 'landline') 'landline is classified as landline'
Assert ($null -eq (Get-ContactPhoneType '400-1234567')) 'hotline has no contact phone type'
Assert ((ConvertTo-NormalizedContactPhone '185 1159-7486') -eq '18511597486') 'contact phone normalizes mobile to digits'
Assert ((ConvertTo-NormalizedContactPhone '0571-88888888 转 801') -eq '0571-88888888转801') 'contact phone normalizes landline with extension'
Assert ($null -eq (ConvertTo-NormalizedContactPhone 'not-a-phone')) 'contact phone rejects junk'
$landlineHitJudge = [pscustomobject]@{
    matched=$true;person_name='王承展';mobile='010-12345678'
    evidence_quote='秘书处电话 010-12345678，联系人王承展';confidence=1.0;reason='llm_landline'
}
Assert (Test-JudgeResult $landlineHitJudge '秘书处电话 010-12345678，联系人王承展' '王承展') 'verbatim landline hit passes judge validation'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='010-87654321';evidence_quote='秘书处电话 010-87654321';confidence=1.0;reason='llm'}) '秘书处电话 010-12345678' '王承展')) 'landline absent from evidence is rejected'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='010-12345678';evidence_quote='传真：010-12345678 王承展';confidence=1.0;reason='llm'}) '传真：010-12345678 王承展' '王承展')) 'fax-labeled landline evidence is rejected'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='010-12345678';evidence_quote='Fax: 010-12345678 王承展';confidence=1.0;reason='llm'}) 'Fax: 010-12345678 王承展' '王承展')) 'fax keyword case-insensitively rejects landline evidence'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='010-12345678';evidence_quote='FAX: 010-12345678 王承展';confidence=1.0;reason='llm'}) 'FAX: 010-12345678 王承展' '王承展')) 'uppercase FAX evidence quote rejects landline hit'
$normalizedLandlineJudge = [pscustomobject]@{
    matched=$true;person_name='王承展';mobile='010-12345678'
    evidence_quote='秘书处联系人王承展 电话（010）1234 5678';confidence=1.0;reason='llm_landline_normalized'
}
Assert (Test-JudgeResult $normalizedLandlineJudge '秘书处联系人王承展 电话（010）1234 5678' '王承展') 'landline accepted when normalized value matches evidence layout variants'
Assert (-not (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='021-88888888';evidence_quote='王承展 电话（010）1234 5678';confidence=1.0;reason='llm'}) '秘书处联系人王承展 电话（010）1234 5678' '王承展')) 'landline that normalizes outside evidence is rejected'
$faxUpperClauseJudge = Invoke-DeterministicJudge '王承展 FAX 010-12345678' '王承展'
Assert (-not $faxUpperClauseJudge.matched) 'uppercase fax clause never binds deterministically'
Assert (Test-JudgeResult ([pscustomobject]@{matched=$true;person_name='王承展';mobile='18511597486';evidence_quote='手机18511597486 王承展';confidence=1.0;reason='llm'}) '手机18511597486 王承展' '王承展') 'mobile judge validation is unchanged'
$bothPhonesJudge = Invoke-DeterministicJudge '王承展 手机 13912345678；电话 010-12345678' '王承展'
Assert ($bothPhonesJudge.matched -and
    $bothPhonesJudge.reason -eq 'deterministic_same_clause' -and
    $bothPhonesJudge.phone_type -eq 'mobile') 'deterministic judge prefers mobile when both phones are present'
$landlineClauseJudge = Invoke-DeterministicJudge '秘书处联系人王承展 电话 010-12345678' '王承展'
Assert ($landlineClauseJudge.matched -and
    $landlineClauseJudge.reason -eq 'deterministic_same_clause_landline' -and
    $landlineClauseJudge.phone_type -eq 'landline' -and
    $landlineClauseJudge.normalized_phone -eq '010-12345678') 'same clause landline binds deterministically with normalization'
Assert (-not (Invoke-DeterministicJudge '王承展 传真 010-12345678' '王承展').matched) 'fax clause never binds deterministically'
Assert (-not (Invoke-DeterministicJudge '王承展 总机 010-12345678' '王承展').matched) 'switchboard clause never binds deterministically'
$landlineOnlyJudge = Invoke-EvidenceJudge '秘书处联系人王承展 电话 010-12345678' '协会' '王承展' $null
Assert ($landlineOnlyJudge.matched -and
    $landlineOnlyJudge.reason -eq 'deterministic_same_clause_landline' -and
    $landlineOnlyJudge.phone_type -eq 'landline') 'evidence judge no longer short-circuits on landline-only evidence'
$annotatedMobileJudge = Invoke-EvidenceJudge '王承展 18511597486' '协会' '王承展' $null
Assert ($annotatedMobileJudge.matched -and
    $annotatedMobileJudge.phone_type -eq 'mobile' -and
    $annotatedMobileJudge.normalized_phone -eq '18511597486') 'evidence judge annotates mobile hits with phone type'
# ---- 最终汇总 source：仅当生效判定是「来自列表的座机备选」时才标列表来源 ----
$listLandlineJudge = Invoke-DeterministicJudge '秘书处联系人王承展 电话 010-12345678' '王承展'
$detailMobileJudge = Invoke-DeterministicJudge '王承展 18511597486' '王承展'
Assert ($listLandlineJudge.phone_type -eq 'landline') 'fixture list judge is a landline hit'
Assert ($detailMobileJudge.phone_type -eq 'mobile') 'fixture detail judge is a mobile hit'
Assert ((Get-WeixinFoundResultSource $null $listLandlineJudge $true) -eq 'result_page_unbounded') 'effective list landline labels the final result with the list source'
Assert ($null -eq (Get-WeixinFoundResultSource $null $listLandlineJudge $false)) 'landline held only from details keeps records-based review without a list source'
Assert ($null -eq (Get-WeixinFoundResultSource $detailMobileJudge $listLandlineJudge $true)) 'a detail mobile hit overrides the list landline and drops the list source'
Assert ($null -eq (Get-WeixinFoundResultSource $null $null $false)) 'no effective hit carries no source label'
$extractScriptText = Get-Content -LiteralPath (Join-Path $root 'scripts\extract-mobile.ps1') -Encoding UTF8 -Raw
Assert ($extractScriptText -match 'normalized_phone' -and
    $extractScriptText -match 'phone_type=') 'extract-mobile outputs normalized phone and phone type'
Assert (-not (($extractScriptText -split '\r?\n') | Where-Object { $_ -match 'matched=\$true' -and $_ -match '\bmobile=\[string\]\$judge\.mobile\b' })) 'extract-mobile never echoes raw evidence spelling as the result'
Assert ($entryText -match '\$landlineJudge = \$null') 'collect tracks a held landline fallback judge'
Assert ($entryText -match '(?s)if \(\[string\]\$listJudge\.phone_type -eq ''landline''\).*?\$landlineJudge = \$listJudge') 'list landline hit is held as fallback instead of exiting'
Assert ($entryText -match '\$effectiveJudge = if \(\$foundJudge\) \{ \$foundJudge \} else \{ \$landlineJudge \}' -and
    $entryText -match 'Get-WeixinCollectStatus\s+`\s*\$effectiveJudge' -and
    $entryText -match 'found_result=if\(\$effectiveJudge\)\{\$effectiveJudge\}else\{\$null\}'
) 'final collect result prefers the mobile hit and falls back to the held landline'
Assert ($entryText -match '\$landlineJudge = \$listJudge\s+\$landlineFromList = \$true') 'the list landline fallback records its list origin for the final source label'
Assert ($entryText -match 'source=Get-WeixinFoundResultSource\s+\$foundJudge\s+\$landlineJudge\s+\$landlineFromList\s+list_artifact_id=') 'final summary labels the source through the lib list-origin decision'
Assert ($entryText -match 'phone_type=\$\(if\(\$effectiveJudge\)') 'collect done diag reports phone type'
foreach ($diagLine in @($entryText -split '\r?\n' | Where-Object { $_ -match 'wechat_diag\.log' })) {
    Assert ($diagLine -notmatch '\$point\.name|point_name') 'plaintext diag log never carries the locating point name'
}
# ---- Phase 2b：压测脚本（开发工具）离线契约 ----
$stabilityPath = Join-Path $PSScriptRoot 'stability-search.ps1'
Assert (Test-Path -LiteralPath $stabilityPath) 'the stability harness ships with the offline tests'
$stabilityTokens=$null; $stabilityErrors=$null
[void][Management.Automation.Language.Parser]::ParseFile(
    $stabilityPath,[ref]$stabilityTokens,[ref]$stabilityErrors)
Assert (($stabilityErrors.Count -eq 0)) "stability harness parses: $($stabilityErrors[0])"
$stabilityText = Get-Content -LiteralPath $stabilityPath -Encoding UTF8 -Raw
Assert (
    -not ($stabilityText -match 'AidWorkAgent\.WechatSouyisouRpa') -and
    $stabilityText.Contains("'-Command','search','-Execute'") -and
    $stabilityText.Contains('association-client-cli\scripts\wechat-souyisou.ps1') -and
    $stabilityText -match 'Get-WeixinStabilityRoundVerdict' -and
    $stabilityText -match 'Unprotect-EvidenceArtifact'
) 'the stability harness drives the formal entry without holding the RPA mutex'
Assert (
    $stabilityText -match 'ContinueOnFailure' -and
    $stabilityText -match 'duration_p50_ms' -and
    $stabilityText -match 'stability-report\.json'
) 'the stability harness reports per-round verdicts and duration percentiles'
Assert (
    $stabilityText -match 'hosting=\{6\} focus=\{7\}' -and
    $stabilityText -match 'open_diagnostics\.hosting' -and
    $stabilityText -match 'open_diagnostics\.focus_restored'
) 'the stability harness reports the hosting form and focus restore count per round'
Assert (
    $stabilityText.Contains('open_diagnostics = $openDiagnosticsPayload') -and
    $stabilityText.Contains('input_diagnostics = $inputDiagnosticsPayload') -and
    $stabilityText.Contains('copy_summary = $copySummaryPayload') -and
    $stabilityText.Contains("Join-Path `$roundDirectory 'result.json'")
) 'every stability round records the full diagnostics objects and archives the raw stdout json'
# ---- D/B：残留插件窗口清理、查询词分区标题排除与失败工件诊断（源码契约） ----
Assert ($libText -match 'function Close-WeixinStalePluginWindows') `
    'stale window cleanup lives in the shared library as an injected-scriptblock helper'
$staleCloseIndex = $entryText.IndexOf(
    'Close-WeixinStalePluginWindows', [StringComparison]::Ordinal)
$trustedOpenIndex = $entryText.IndexOf(
    '$pluginIdentity = Invoke-LimitedTrustedOpen $openSouyisou $verifySouyisou 2',
    [StringComparison]::Ordinal)
$firstBaselineIndex = $entryText.IndexOf(
    '$preexistingPluginHwnds = [Collections.Generic.HashSet[int64]]::new()',
    [StringComparison]::Ordinal)
$secondBaselineIndex = $entryText.IndexOf(
    '$preexistingPluginHwnds = [Collections.Generic.HashSet[int64]]::new()',
    $firstBaselineIndex + 1, [StringComparison]::Ordinal)
Assert (
    $staleCloseIndex -gt $firstBaselineIndex -and
    $secondBaselineIndex -gt $staleCloseIndex -and
    $trustedOpenIndex -gt $secondBaselineIndex
) 'stale plugin windows are closed before the trusted open and the baseline is recomputed in between'
Assert ($entryText -match 'stale_plugin_closed=' -and $entryText -match 'stale_plugin_remaining=') `
    'open diagnostics record the stale close and remaining counts'
Assert ($entryText -match '\$pluginHwnd\.ToInt64\(\) \$rect \$resultSizeScale \$query') `
    'the search query reaches the UIA descriptor pass-through for section-title exclusion'
Assert ($libText -match '\$name\.StartsWith\(\$normalizedSearchQuery, \[StringComparison\]::Ordinal\)') `
    'the lib excludes query-prefixed section titles by whitespace-stripped prefix'
Assert (
    $entryText -match 'ConvertTo-SafeDiagnosticRecords \$records' -and
    $entryText -match 'window_session=@\{\s*list_hwnd=' -and
    $entryText -match 'list_is_window='
) 'the failure artifact carries sanitized records and window session handles'
$staleHelperText = [regex]::Match(
    $libText,
    '(?s)function Close-WeixinStalePluginWindows.*?\r\n\}').Value
Assert ($staleHelperText -match '\} catch \{\}' -and
    $staleHelperText -match 'still_visible = @\(\$stillVisible\)') `
    'stale window cleanup never raises and reports three handle lists'

$cliScriptsDir = Join-Path (Split-Path -Parent $root) 'association-client-cli\scripts'
foreach ($scriptName in @('wechat-souyisou.ps1','wechat-souyisou-lib.ps1','extract-mobile.ps1')) {
    $rpaHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $root ('scripts\' + $scriptName))).Hash
    $cliHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $cliScriptsDir $scriptName)).Hash
    Assert ($rpaHash -eq $cliHash) "dev and packaged script copies stay byte identical: $scriptName"
}
$isolatedDiag = Join-Path $testTempDir 'wechat_diag.log'
Assert ((Test-Path -LiteralPath $isolatedDiag) -and ((Get-Content -LiteralPath $isolatedDiag -Raw) -match 'SendInput partial delivery')) `
    'offline tests keep simulated diagnostic lines out of the real wechat_diag.log'
Remove-Item -LiteralPath $testTempDir -Recurse -Force -ErrorAction SilentlyContinue
$assertionCount = ([regex]::Matches(
    (Get-Content -Raw -LiteralPath $PSCommandPath), '(?m)^Assert\s')).Count
Write-Output (@{ok=$true;tests=$assertionCount} | ConvertTo-Json -Compress)
