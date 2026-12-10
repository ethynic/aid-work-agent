import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

const driver = fileURLToPath(new URL('../../drivers/ps1/message-send.ps1', import.meta.url))
const search = fileURLToPath(new URL('../../drivers/ps1/native-session-search.ps1', import.meta.url))
const nativeMessages = fileURLToPath(new URL('../../drivers/ps1/native-messages.ps1', import.meta.url))

test('native search checks complete results without confusing history and known group matches', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
[void](Add-Type -AssemblyName UIAutomationTypes)
$ast = [Management.Automation.Language.Parser]::ParseFile(${JSON.stringify(search).replaceAll('\\\\', '\\')}, [ref]$null, [ref]$null)
$helper = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Select-WeixinNativeSearchCandidate' }, $true)
. ([ScriptBlock]::Create($helper.Extent.Text))
# 提取的函数引用脚本级分组表；单独提取时需自行提供（生产文件 dot-source 时自带）。
$script:WeixinSearchCompleteSections = @('聊天记录','搜索网络结果')
function Throw-DriverError($Code, $Message) { throw $Code }
function Item($label, $class = 'mmui::XTableCell', $id = '') {
    return @{Current=@{ClassName=$class; AutomationId=$id; ProcessId=42;
        ControlType=[Windows.Automation.ControlType]::ListItem; Name=$label; IsOffscreen=$false}}
}
function Pick($nodes, [string]$TargetType = 'friend', [switch]$VerifyGroupCandidate) {
    try {
        $node = Select-WeixinNativeSearchCandidate $nodes @{ProcessId=42;Title='contact'} $TargetType -VerifyGroupCandidate:$VerifyGroupCandidate
        return $node.Current.AutomationId
    } catch { return $_.Exception.Message }
}
$person = Item 'contact' 'mmui::SearchContentCellView' 'search_item_contact'
$recent = Item '最常使用'
$contacts = Item '联系人'
$groups = Item '群聊'
$more = Item '查看全部(32)'
$history = Item '聊天记录'
$web = Item '搜索网络结果'
$hidden = Item 'contact' 'mmui::SearchContentCellView' 'search_item_contact'
$hidden.Current.IsOffscreen = $true
$truncated = Item 'cont...' 'mmui::SearchContentCellView' 'search_item_contact'
$unknown = Item '未知栏目'
# 查询 A（other）：网络建议排在功能之前，row 2 是与目标同名的网络诱饵；功能行的
# AutomationId 是 search_item_+其他字符（2026-12-04 真机，文件传输助手）。
$funcRow = Item 'contact' 'mmui::XTableCell' 'search_item_transfer_assistant'
$funcRowB = Item 'contact' 'mmui::XTableCell' 'search_item_other'
$funcOffscreen = Item 'contact' 'mmui::XTableCell' 'search_item_off'
$funcOffscreen.Current.IsOffscreen = $true
$funcOtherName = Item 'contactX' 'mmui::XTableCell' 'search_item_transfer_other'
$funcBadId = Item 'contact' 'mmui::XTableCell' 'plain_id'
# 查询 B（friend）：联系人候选在群聊、聊天记录、同名网络诱饵之前。
$queryB = @(
    (Item '联系人'),
    (Item 'contact' 'mmui::SearchContentCellView' 'search_item_contact'),
    (Item '群聊'),
    (Item 'contact-group-a' 'mmui::SearchContentCellView' 'search_item_contact-group-a'),
    (Item 'contact-group-b' 'mmui::SearchContentCellView' 'search_item_contact-group-b'),
    (Item 'contact-group-c' 'mmui::SearchContentCellView' 'search_item_contact-group-c'),
    (Item '查看更多(42)'),
    (Item '聊天记录'),
    (Item 'contact 12:30' 'mmui::SearchMessageCellView'),
    (Item 'contact 11:00' 'mmui::SearchMessageCellView'),
    (Item '查看更多'),
    (Item '时间'),
    (Item '搜索网络结果'),
    (Item 'contact'),
    (Item '另一网页')
)
ConvertTo-Json @{
    unambiguous=Pick @($recent,$person,$groups,$more,$history,(Item 'contact' 'mmui::SearchMessageCellView' 'history-match'),$web,(Item 'contact'))
    duplicate=Pick @($recent,$person,$contacts,$person,$web)
    moreContacts=Pick @($recent,$person,$contacts,$more,$web)
    noCompletionBoundary=Pick @($recent,$person)
    sendKnownGroup=Pick @($recent,$person,$web) -TargetType 'group'
    summaryKnownGroup=Pick @($groups,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryUniqueRecent=Pick @($recent,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryRecentAndGroup=Pick @($recent,$person,$groups,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryTwoRecent=Pick @($recent,$person,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryClippedDuplicate=Pick @($recent,$truncated,$groups,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryOffscreenCandidate=Pick @($recent,$hidden,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryMoreRecent=Pick @($recent,$person,$more,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryUnknownSection=Pick @($recent,$person,$unknown,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryIncompleteRecent=Pick @($recent,$person) -TargetType 'group' -VerifyGroupCandidate
    summaryPerson=Pick @($contacts,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    summaryTwoGroups=Pick @($groups,$person,$person,$web) -TargetType 'group' -VerifyGroupCandidate
    otherFunctionRow=Pick @((Item '搜索网络结果'),(Item 'contact'),(Item '功能'),$funcRow) -TargetType 'other'
    webDecoyOnly=Pick @((Item '搜索网络结果'),(Item 'contact'),(Item '另一网页')) -TargetType 'other'
    queryBFriend=Pick $queryB -TargetType 'friend'
    twoFunctionRows=Pick @((Item '功能'),$funcRow,$funcRowB) -TargetType 'other'
    offscreenFunctionRow=Pick @((Item '功能'),$funcOffscreen) -TargetType 'other'
    functionRowWrongType=Pick @((Item '功能'),$funcRow) -TargetType 'friend'
    functionRowBadId=Pick @((Item '功能'),$funcBadId) -TargetType 'other'
    longerNameFunction=Pick @((Item '功能'),$funcOtherName) -TargetType 'other'
} -Compress
`
  const result = spawnSync('powershell.exe', ['-NoProfile', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')], { encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr)
  assert.deepEqual(JSON.parse(result.stdout.trim()), {
    unambiguous: 'search_item_contact',
    duplicate: 'TARGET_AMBIGUOUS',
    moreContacts: 'TARGET_AMBIGUOUS',
    noCompletionBoundary: 'search_item_contact',
    sendKnownGroup: 'search_item_contact',
    summaryKnownGroup: 'search_item_contact',
    summaryUniqueRecent: 'search_item_contact',
    summaryRecentAndGroup: 'TARGET_AMBIGUOUS',
    summaryTwoRecent: 'TARGET_AMBIGUOUS',
    summaryClippedDuplicate: 'TARGET_AMBIGUOUS',
    summaryOffscreenCandidate: 'TARGET_AMBIGUOUS',
    summaryMoreRecent: 'TARGET_AMBIGUOUS',
    summaryUnknownSection: 'TARGET_AMBIGUOUS',
    summaryIncompleteRecent: 'search_item_contact',
    summaryPerson: 'TARGET_NOT_FOUND',
    summaryTwoGroups: 'TARGET_AMBIGUOUS',
    otherFunctionRow: 'search_item_transfer_assistant',
    webDecoyOnly: 'TARGET_NOT_FOUND',
    queryBFriend: 'search_item_contact',
    twoFunctionRows: 'TARGET_AMBIGUOUS',
    offscreenFunctionRow: 'TARGET_AMBIGUOUS',
    functionRowWrongType: 'TARGET_AMBIGUOUS',
    functionRowBadId: 'TARGET_AMBIGUOUS',
    longerNameFunction: 'TARGET_NOT_FOUND',
  })
})

test('a local send acknowledgement requires one new outbound text and allows interleaved messages', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile(${JSON.stringify(driver).replaceAll('\\\\', '\\')}, [ref]$null, [ref]$null)
$helper = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-WeixinSendNewMessage' }, $true)
. ([ScriptBlock]::Create($helper.Extent.Text))
function Row($id, $text, $sender = 'self', $kind = 'mmui::ChatTextItemView') {
    return @{ runtime_id=$id; text=$text; class=$kind; clipped=$false; sender=$sender }
}
function Bottom($rows, $empty = $false) {
    return @{rows=@($rows);at_bottom=$true;empty_proven=$empty}
}
function Match($before, $after) {
    $snapshot = @{ rows=@($after.rows | ForEach-Object { @{ runtime_id=$_.runtime_id; sender=$_.sender } }) }
    return (Test-WeixinSendNewMessage $before $after 'exact' $snapshot)
}
$anchor = Row 'a' 'previous'
$baseline = Bottom @($anchor)
$sent = Row 'b' 'exact'
$time = Row 'c' '12:34' 'system' 'mmui::ChatItemView'
$peer = Row 'p' 'another' 'peer'
$sameFromPeer = Row 'q' 'exact' 'peer'
$unknown = Row 'u' 'exact' 'unknown'
$clipped = Row 'v' 'exact'
$clipped.clipped = $true
$cases = @{
    sent = Match $baseline (Bottom @($anchor,$time,$sent))
    firstMessage = Match (Bottom @() $true) (Bottom @($time,$sent))
    emptyViewportNotProof = Match (Bottom @()) (Bottom @($sent))
    scrolledOldDuplicate = Match @{ rows=@($anchor);at_bottom=$false } (Bottom @($anchor,$sent))
    sameTextAlreadyPresent = Match (Bottom @($anchor,$sent)) (Bottom @($anchor,$sent))
    viewportChanged = Match $baseline (Bottom @($sent))
    peerBefore = Match $baseline (Bottom @($anchor,$time,$peer,$sent))
    peerAfter = Match $baseline (Bottom @($anchor,$sent,$peer))
    peerSameText = Match $baseline (Bottom @($anchor,$sameFromPeer))
    peerSameTextPlusSelf = Match $baseline (Bottom @($anchor,$sameFromPeer,$sent))
    twoSelfSameText = Match $baseline (Bottom @($anchor,(Row 'z' 'exact'),$sent))
    unresolvedSameText = Match $baseline (Bottom @($anchor,$unknown,$sent))
    clippedMatch = Match $baseline (Bottom @($anchor,$clipped))
    reusedOldRow = Match (Bottom @($peer,$anchor)) (Bottom @($anchor,$peer,$sent))
    discardedOlderRows = Match (Bottom @($peer,$anchor)) (Bottom @($anchor,$sent))
    normalizationCannotApprove = Match $baseline (Bottom @($anchor,(Row 'b' 'Exact')))
}
ConvertTo-Json $cases -Compress
`
  const result = spawnSync('powershell.exe', ['-NoProfile', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')], { encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr)
  assert.deepEqual(JSON.parse(result.stdout.trim()), {
    sent: true,
    firstMessage: true,
    emptyViewportNotProof: false,
    scrolledOldDuplicate: false,
    sameTextAlreadyPresent: false,
    viewportChanged: false,
    peerBefore: true,
    peerAfter: true,
    peerSameText: false,
    peerSameTextPlusSelf: true,
    twoSelfSameText: false,
    unresolvedSameText: false,
    clippedMatch: false,
    reusedOldRow: false,
    discardedOlderRows: true,
    normalizationCannotApprove: false,
  })
})

function runSendEntryFixture() {
  const script = `
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile(${JSON.stringify(driver).replaceAll('\\\\', '\\')}, [ref]$null, [ref]$null)
foreach ($definition in $ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    . ([ScriptBlock]::Create($definition.Extent.Text))
}
$sharedPath = ${JSON.stringify(nativeMessages).replaceAll('\\\\', '\\')}
$shared = [Management.Automation.Language.Parser]::ParseFile($sharedPath, [ref]$null, [ref]$null)
$cleanup = $shared.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Clear-WeixinComposerByBackspace' }, $true)
. ([ScriptBlock]::Create($cleanup.Extent.Text))
$snapshot = $shared.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-WeixinNativeMessageSnapshot' }, $true)
. ([ScriptBlock]::Create($snapshot.Extent.Text))
$readNativeSnapshot = \${function:Get-WeixinNativeMessageSnapshot}
Add-Type -TypeDefinition @'
using System;
public static class WeixinProbeWin32 {
    public static int GetDpiForWindow(IntPtr hwnd) { return 96; }
}
'@
$entry = [ScriptBlock]::Create($ast.EndBlock.Statements[-1].Extent.Text)
function Throw-DriverError($Code, $Message) { throw $Code }
function Invoke-DriverMain($MutexName, $Body) { & $Body }
function Open-WeixinNativeSearchTarget($TargetName, $TargetType, [switch]$VerifyGroupCandidate) {
    if ($script:mode -like 'marketing*' -and ($TargetType -cne 'group' -or -not $VerifyGroupCandidate)) {
        throw 'marketing must resolve a unique native group'
    }
    return @{Handle=1; ProcessId=42; Title=$TargetName}
}
function Get-WeixinMarketingAccountFingerprint($Session) {
    $script:accountChecks++
    if ($Session.Title -cne 'fixture') { throw 'account check is not tied to selected session' }
    if ($script:mode -eq 'marketingWrongAccount') { return 'b' * 64 }
    return 'a' * 64
}
function Find-WeixinSendComposerPoint($Session, $Composer, $NativeView) { return @{ScreenX=5;ScreenY=5} }
function Send-WeixinPostMessageClick($Hwnd, $ScreenX, $ScreenY) {}
function Start-Sleep($Milliseconds) {}
function Get-WindowIdentityByHwnd($Hwnd) { return @{ProcessId=42} }
function Test-WeixinMainIdentity($Identity,$Hwnd) { return $Identity.ProcessId -eq 42 }
function Assert-WeixinNativeSelectedSession($Session) {}
function Get-WeixinNativeRows($Session) {
    if ($script:captureView) {
        $view = $script:captureView
        return [ordered]@{title=$view.title;is_group=$view.is_group;viewport=$view.viewport;rows=$view.rows}
    }
    return @{viewport=@{bottom=20}}
}
function Get-WeixinWindowSnapshot($Hwnd) {
    if ($script:mode -eq 'hardCaptureFailure') { throw 'WINDOW_RECT_FAILED' }
    throw 'WINDOW_CAPTURE_FAILED'
}
function Get-WeixinSendComposer($Session) {
    if ($script:pendingPaste -and --$script:pendingPaste -eq 0) { $script:typed='fi' }
    $identity = if ($script:mode -eq 'composerChanged' -and $script:typed) { 'second' } else { 'first' }
    $text = if ($script:mode -eq 'userDraft') { 'existing draft' } else { $script:typed }
    $focused = -not ($script:mode -eq 'partialLostFocus' -and $script:paste)
    return @{Id=$identity;Text=$text;Focused=$focused;Bounds='stable'}
}
function Get-WeixinNativeComposer($Session) { return (Get-WeixinSendComposer $Session) }
function Test-WeixinNativeFocused($Session, $Id) { return $true }
function Set-ClipboardTextRetry($Text) {
    if ($script:mode -eq 'clipboardBusy') { throw 'CLIPBOARD_SET_FAILED' }
    $script:clipboard=$Text
    $script:clipboardSeq++
}
function Set-WeixinSendClipboardText($Text) {
    Set-ClipboardTextRetry $Text
    $script:privateWrites++
    return (Get-WeixinSendClipboardSource)
}
function Clear-WeixinSendClipboardSource($Source) {
    $script:cleanups++
    $script:cleanupEnter=$script:enter
    $script:cleanupReads=$script:postReads
    if ($script:mode -eq 'clipboardReleaseThrows') { throw 'private fixture text in a cleanup error' }
    if ($script:mode -in @('clipboardReleaseBusy','clipboardUnknownReleaseBusy','clipboardPrecommitReleaseBusy') -or
        ($script:mode -eq 'clipboardTemporarilyBusy' -and -not $script:enter)) { return $false }
    if (-not (Test-WeixinSendClipboardSource $Source)) { return $true }
    $script:clipboard=''
    $script:clipboardSeq++
    return $true
}
function Get-WeixinSendClipboardSource {
    return @{ Sequence=$script:clipboardSeq; Owner=$script:clipboardOwner }
}
function Get-WeixinSendClipboardText {
    $script:clipboardReads++
    if ($script:mode -eq 'clipboardTaken') {
        $script:clipboardOwner++
        $script:clipboardSeq++
        $script:clipboard='new owner text'
    }
    if ($script:clipboardReads -eq 1) { return '' }
    return $script:clipboard
}
function Send-WeixinComposerPasteKey($Session) {
    if ($script:clipboardReads -lt 2) { throw 'pasted before clipboard ready' }
    $script:paste++
    switch ($script:mode) {
        'pasteIgnored' { return 4 }
        'recoveryNotConfirmed' { return 4 }
        'partialChord' { $script:typed=$script:clipboard; return 2 }
        'partialDelayedChord' { $script:pendingPaste=3; return 2 }
        'partialCtrlOnly' { return 1 }
        'partialLostFocus' { $script:typed='fi'; return 2 }
        'partialForeignChord' { $script:typed='other'; return 2 }
        'partialTakenChord' {
            $script:typed='fi'
            $script:clipboard='new owner text'
            $script:clipboardSeq++
            $script:clipboardOwner++
            return 2
        }
        'partialForeignDuringCleanup' { $script:typed='fix'; return 4 }
        'unrelatedDraft' { $script:typed='other'; return 4 }
        default { $script:typed=$script:clipboard; return 4 }
    }
}
function Send-WeixinPostMessageText($Hwnd, $Text, $ForegroundGuard) {
    $script:backup++
    if ($script:mode -eq 'recoveryNotConfirmed') { $script:typed='fi' }
    else { $script:typed=$Text }
}
function Send-WeixinPostMessageKey($Hwnd, $Vk, $ScanCode) {
    if ($Vk -eq 0x08) {
        $script:erases++
        if ($script:mode -eq 'partialForeignDuringCleanup') { $script:typed='xy'; return }
        $script:typed=$script:typed.Substring(0,$script:typed.Length-1)
        return
    }
    if ($Vk -ne 0x0D -or $script:typed -cne 'fixture text') { throw 'unexpected key or content' }
    $script:enter++
    if ($script:mode -eq 'clipboardTakenAfterEnter') {
        $script:clipboard='new owner text'
        $script:clipboardOwner++
        $script:clipboardSeq++
    }
    if ($script:mode -ne 'draftUnchanged') { $script:typed='' }
}
function Get-WeixinSendBottom($Session,[switch]$WaitForReceipt) {
    $rows=@(@{runtime_id='old';class='mmui::ChatTextItemView';text='anchor';clipped=$false})
    if ($script:enter -and $WaitForReceipt -and $script:mode -notin @('noNewRow','clipboardUnknownReleaseBusy')) {
        $rows+=@{runtime_id='new';class='mmui::ChatTextItemView';text='fixture text';clipped=$false}
    }
    if ($script:enter -and -not $WaitForReceipt) { throw 'post-submit baseline read' }
    if (-not $script:enter -and $script:mode -in @('unstableBaseline','clipboardPrecommitReleaseBusy')) { throw 'CONTENT_UNAVAILABLE' }
    if ($WaitForReceipt) {
        $script:postReads++
        if ($script:mode -eq 'receiptMissingList' -and $script:postReads -eq 1) { return }
    }
    return [ordered]@{title=$Session.Title;is_group=$false;viewport=@{bottom=20};rows=$rows;at_bottom=$true}
}
function Get-WeixinNativeMessageSnapshot($Session, $ExpectedView) {
    $script:captures++
    if ($script:mode -eq 'receiptDrift' -and $script:captures -eq 1) { return }
    if (($script:mode -eq 'transientCaptureFailure' -and $script:captures -eq 1) -or
        $script:mode -in @('exhaustedCaptureFailure','hardCaptureFailure')) {
        $script:captureView=$ExpectedView
        try { return (& $readNativeSnapshot -Session $Session -ExpectedView $ExpectedView) }
        finally { $script:captureView=$null }
    }
    $direction = if ($script:mode -eq 'inboundOnly') { 'peer' } else { 'self' }
    return @{rows=@($ExpectedView.rows | ForEach-Object { @{runtime_id=$_.runtime_id;sender=$direction} })}
}
$result=@{}
$cases=@(
    'sent','userDraft','composerChanged','draftUnchanged','noNewRow','receiptDrift','inboundOnly',
    'pasteIgnored','recoveryNotConfirmed','clipboardBusy','clipboardTaken','partialChord','unrelatedDraft',
    'unstableBaseline','receiptMissingList','partialForeignDuringCleanup',
    'partialDelayedChord','partialCtrlOnly','partialLostFocus','partialForeignChord','partialTakenChord','clipboardReleaseBusy',
    'transientCaptureFailure','exhaustedCaptureFailure','hardCaptureFailure',
    'clipboardUnknownReleaseBusy','clipboardPrecommitReleaseBusy','clipboardTemporarilyBusy',
    'clipboardTakenAfterEnter','clipboardReleaseThrows',
    'marketingSent','marketingWrongAccount','marketingExpired'
)
foreach ($case in $cases) {
    $script:mode=$case
    $script:typed=''
    $script:clipboard=''
    $script:clipboardSeq=0
    $script:clipboardOwner=1
    $script:clipboardReads=0
    $script:privateWrites=0
    $script:cleanups=0
    $script:cleanupEnter=0
    $script:cleanupReads=0
    $log=[IO.StringWriter]::new()
    [Console]::SetError($log)
    $script:pendingPaste=0
    $script:captureView=$null
    $script:enter=0
    $script:paste=0
    $script:backup=0
    $script:captures=0
    $script:erases=0
    $script:postReads=0
    $script:accountChecks = 0
    $request = @{ target_name = 'fixture'; target_type = 'friend'; text = 'fixture text' }
    if ($case -like 'marketing*') {
        $request.account_fingerprint = 'a' * 64
        $request.expires_at_ms = if ($case -eq 'marketingExpired') { 1 } else {
            [DateTimeOffset]::UtcNow.AddSeconds(30).ToUnixTimeMilliseconds()
        }
    }
    [Console]::SetIn([IO.StringReader]::new((ConvertTo-Json -InputObject $request -Compress)))
    $code='OK'
    try {
        $receipt = & $entry
        if (-not $receipt.verified -or $receipt.title -ne 'fixture') { $code='BAD_RECEIPT' }
    } catch { $code=$_.Exception.Message }
    $result[$case]=@{
        code=$code;enter=$script:enter;paste=$script:paste;backup=$script:backup;captures=$script:captures
        erases=$script:erases;draft=$script:typed;postReads=$script:postReads
        clipboardLeft=$script:clipboard;privateWrites=$script:privateWrites;cleanups=$script:cleanups
        cleanupEnter=$script:cleanupEnter;cleanupReads=$script:cleanupReads;stderr=$log.ToString().Trim()
        accountChecks=$script:accountChecks
    }
}
ConvertTo-Json $result -Compress
`
  const result = spawnSync('powershell.exe', ['-NoProfile', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')], { encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr)
  return JSON.parse(result.stdout.trim())
}

let sendEntryFixture: ReturnType<typeof runSendEntryFixture>
function sendCases() {
  return sendEntryFixture ??= runSendEntryFixture()
}

test('the send entry verifies paste and one safe recovery, then polls for a receipt without re-sending', { skip: process.platform !== 'win32' }, () => {
  const cases = sendCases()
  function resultOf(name: string) {
    const { code, enter, paste, backup, captures } = cases[name]
    return { code, enter, paste, backup, captures }
  }
  const checks = {
    sent: { code: 'OK', enter: 1, paste: 1, backup: 0, captures: 1 },
    userDraft: { code: 'UI_CHANGED', enter: 0, paste: 0, backup: 0, captures: 0 },
    composerChanged: { code: 'UI_CHANGED', enter: 0, paste: 1, backup: 0, captures: 0 },
    draftUnchanged: { code: 'EXECUTION_UNKNOWN', enter: 1, paste: 1, backup: 0, captures: 0 },
    noNewRow: { code: 'EXECUTION_UNKNOWN', enter: 1, paste: 1, backup: 0, captures: 8 },
    receiptDrift: { code: 'OK', enter: 1, paste: 1, backup: 0, captures: 2 },
    inboundOnly: { code: 'EXECUTION_UNKNOWN', enter: 1, paste: 1, backup: 0, captures: 8 },
    pasteIgnored: { code: 'OK', enter: 1, paste: 1, backup: 1, captures: 1 },
    recoveryNotConfirmed: { code: 'UI_CHANGED', enter: 0, paste: 1, backup: 1, captures: 0 },
    clipboardBusy: { code: 'OK', enter: 1, paste: 0, backup: 1, captures: 1 },
    clipboardTaken: { code: 'UI_CHANGED', enter: 0, paste: 0, backup: 0, captures: 0 },
    partialChord: { code: 'UI_CHANGED', enter: 0, paste: 1, backup: 0, captures: 0 },
    unrelatedDraft: { code: 'UI_CHANGED', enter: 0, paste: 1, backup: 0, captures: 0 },
    unstableBaseline: { code: 'CONTENT_UNAVAILABLE', enter: 0, paste: 1, backup: 0, captures: 0 },
    receiptMissingList: { code: 'OK', enter: 1, paste: 1, backup: 0, captures: 1 },
    partialForeignDuringCleanup: { code: 'UI_CHANGED', enter: 0, paste: 1, backup: 0, captures: 0 },
  }
  for (const [name, expected] of Object.entries(checks)) assert.deepEqual(resultOf(name), expected, name)
  assert.equal(cases.userDraft.erases, 0)
  assert.equal(cases.draftUnchanged.erases, 0)
  assert.equal(cases.unrelatedDraft.draft, 'other')
  assert.equal(cases.partialForeignDuringCleanup.erases, 1)
  assert.equal(cases.partialForeignDuringCleanup.draft, 'xy')
  assert.equal(cases.recoveryNotConfirmed.draft, '')
  assert.equal(cases.unstableBaseline.draft, '')
  assert.equal(cases.unstableBaseline.erases, 'fixture text'.length)
  assert.equal(cases.receiptMissingList.postReads, 2)
})


test('marketing send verifies the account in the selected group before writing any draft', { skip: process.platform !== 'win32' }, () => {
  const cases = sendCases()
  const sent = cases.marketingSent
  assert.deepEqual([sent.code, sent.enter, sent.accountChecks], ['OK', 1, 1])
  const mismatch = cases.marketingWrongAccount
  assert.deepEqual([mismatch.code, mismatch.enter, mismatch.accountChecks, mismatch.paste], ['BLOCKED', 0, 1, 0])
  const expired = cases.marketingExpired
  assert.deepEqual([expired.code, expired.enter, expired.accountChecks, expired.paste], ['BLOCKED', 0, 0, 0])
})

test('the send entry releases private clipboard text and preserves another clipboard owner', { skip: process.platform !== 'win32' }, () => {
  const cases = sendCases()
  assert.deepEqual([cases.sent.clipboardLeft, cases.sent.privateWrites], ['', 1])
  assert.equal(cases.unstableBaseline.clipboardLeft, '')
  assert.equal(cases.unrelatedDraft.clipboardLeft, '')
  assert.equal(cases.clipboardTaken.clipboardLeft, 'new owner text')
})

test('clipboard cleanup cannot gate an otherwise verified send or replace its outcome', { skip: process.platform !== 'win32' }, () => {
  const cases = sendCases()
  const log = 'WEIXIN_SEND_CLIPBOARD_CLEANUP_UNCONFIRMED'
  for (const name of ['clipboardReleaseBusy', 'clipboardReleaseThrows']) {
    const { code, enter, captures, cleanups, cleanupEnter, cleanupReads, clipboardLeft, privateWrites, stderr } = cases[name]
    assert.deepEqual({ code, enter, captures, cleanups, cleanupEnter, cleanupReads, clipboardLeft, privateWrites, stderr }, {
      code: 'OK', enter: 1, captures: 1, cleanups: 1, cleanupEnter: 1, cleanupReads: 1,
      clipboardLeft: 'fixture text', privateWrites: 1, stderr: log,
    }, name)
  }
  for (const [name, clipboard] of [
    ['sent', ''], ['clipboardTemporarilyBusy', ''], ['clipboardTakenAfterEnter', 'new owner text'],
  ]) {
    const { code, enter, cleanups, cleanupEnter, cleanupReads, clipboardLeft, stderr } = cases[name!]
    assert.deepEqual({ code, enter, cleanups, cleanupEnter, cleanupReads, clipboardLeft, stderr }, {
      code: 'OK', enter: 1, cleanups: 1, cleanupEnter: 1, cleanupReads: 1, clipboardLeft: clipboard, stderr: '',
    }, name)
  }
  const precommit = cases.clipboardPrecommitReleaseBusy
  assert.equal(precommit.code, 'CONTENT_UNAVAILABLE')
  assert.equal(precommit.enter, 0)
  assert.equal(precommit.draft, '')
  assert.equal(precommit.stderr, log)
  const unknown = cases.clipboardUnknownReleaseBusy
  assert.equal(unknown.code, 'EXECUTION_UNKNOWN')
  assert.equal(unknown.enter, 1)
  assert.equal(unknown.captures, 8)
  assert.equal(unknown.cleanupReads, 8)
  assert.equal(unknown.stderr, log)
})

test('partly dispatched paste clears only the proven editor draft without submitting', { skip: process.platform !== 'win32' }, () => {
  const cases = sendCases()
  assert.equal(cases.partialChord.draft, '')
  assert.equal(cases.partialChord.erases, 'fixture text'.length)
  assert.equal(cases.partialDelayedChord.draft, '')
  assert.equal(cases.partialDelayedChord.erases, 2)
  assert.equal(cases.partialCtrlOnly.draft, '')
  assert.equal(cases.partialCtrlOnly.erases, 0)
  assert.equal(cases.partialLostFocus.draft, 'fi')
  assert.equal(cases.partialLostFocus.erases, 0)
  assert.equal(cases.partialForeignChord.draft, 'other')
  assert.equal(cases.partialTakenChord.draft, 'fi')
  assert.equal(cases.partialTakenChord.clipboardLeft, 'new owner text')
  for (const name of ['partialChord', 'partialDelayedChord', 'partialCtrlOnly', 'partialLostFocus', 'partialForeignChord', 'partialTakenChord']) {
    const { code, enter, paste, backup } = cases[name]
    assert.deepEqual({ code, enter, paste, backup }, { code: 'UI_CHANGED', enter: 0, paste: 1, backup: 0 }, name)
  }
})

test('the send entry spends the remaining read-only receipt rounds after an unavailable capture', { skip: process.platform !== 'win32' }, () => {
  const cases = sendCases()
  for (const [name, expected] of Object.entries({
    transientCaptureFailure: { code: 'OK', captures: 2, enter: 1 },
    exhaustedCaptureFailure: { code: 'EXECUTION_UNKNOWN', captures: 8, enter: 1 },
    hardCaptureFailure: { code: 'EXECUTION_UNKNOWN', captures: 1, enter: 1 },
  })) {
    const { code, captures, enter, postReads } = cases[name]
    assert.deepEqual({ code, captures, enter }, expected, name)
    assert.equal(postReads, captures, name)
  }
})
