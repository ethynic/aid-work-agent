import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'

const driver = fileURLToPath(new URL('../../drivers/ps1/message-send.ps1', import.meta.url))
const search = fileURLToPath(new URL('../../drivers/ps1/native-session-search.ps1', import.meta.url))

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

test('a local send acknowledgement requires exact new UIA text anchored at the bottom', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile(${JSON.stringify(driver).replaceAll('\\\\', '\\')}, [ref]$null, [ref]$null)
$helper = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-WeixinSendNewMessage' }, $true)
. ([ScriptBlock]::Create($helper.Extent.Text))
function Row($id, $text, $kind = 'mmui::ChatTextItemView') {
    return @{ runtime_id=$id; text=$text; class=$kind; clipped=$false }
}
function Bottom($rows, $empty = $false) {
    return @{rows=@($rows);at_bottom=$true;empty_proven=$empty}
}
$anchor = Row 'a' 'previous'
$baseline = Bottom @($anchor)
$sent = Row 'b' 'exact'
$time = Row 'c' '12:34' 'mmui::ChatItemView'
$cases = @{
    sent = Test-WeixinSendNewMessage $baseline (Bottom @($anchor,$time,$sent)) 'exact'
    firstMessage = Test-WeixinSendNewMessage (Bottom @() $true) (Bottom @($time,$sent)) 'exact'
    emptyViewportNotProof = Test-WeixinSendNewMessage (Bottom @()) (Bottom @($sent)) 'exact'
    scrolledOldDuplicate = Test-WeixinSendNewMessage @{ rows=@($anchor);at_bottom=$false } (Bottom @($anchor,$sent)) 'exact'
    sameTextAlreadyPresent = Test-WeixinSendNewMessage (Bottom @($anchor,$sent)) (Bottom @($anchor,$sent)) 'exact'
    viewportChanged = Test-WeixinSendNewMessage $baseline (Bottom @($sent)) 'exact'
    moreThanOneNewMessage = Test-WeixinSendNewMessage $baseline (Bottom @($anchor,(Row 'd' 'another'),$sent)) 'exact'
    normalizationCannotApprove = Test-WeixinSendNewMessage $baseline (Bottom @($anchor,(Row 'b' 'Exact'))) 'exact'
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
    moreThanOneNewMessage: false,
    normalizationCannotApprove: false,
  })
})

test('a draft or composer change prevents Enter and a missing native acknowledgement is never retried', { skip: process.platform !== 'win32' }, () => {
  const script = `
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile(${JSON.stringify(driver).replaceAll('\\\\', '\\')}, [ref]$null, [ref]$null)
foreach ($definition in $ast.FindAll({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    . ([ScriptBlock]::Create($definition.Extent.Text))
}
$entry = [ScriptBlock]::Create($ast.EndBlock.Statements[-1].Extent.Text)
function Throw-DriverError($Code, $Message) { throw $Code }
function Invoke-DriverMain($MutexName, $Body) { & $Body }
function Open-WeixinNativeSearchTarget($TargetName, $TargetType) { return @{Handle=1; Title=$TargetName} }
function Find-WeixinSendComposerPoint($Session, $Composer, $NativeView) { return @{ScreenX=5;ScreenY=5} }
function Send-WeixinPostMessageClick($Hwnd, $ScreenX, $ScreenY) {}
function Start-Sleep($Milliseconds) {}
function Get-WeixinNativeRows($Session) { return @{viewport=@{bottom=20}} }
function Get-WeixinSendComposer($Session) {
    $identity = if ($script:mode -eq 'composerChanged' -and $script:typed) { 'second' } else { 'first' }
    $text = if ($script:mode -eq 'userDraft') { 'existing draft' } else { $script:typed }
    return @{Id=$identity;Text=$text;Focused=$true;Bounds='stable'}
}
function Send-WeixinPostMessageText($Hwnd, $Text) { $script:typed=$Text }
function Send-WeixinPostMessageKey($Hwnd, $Vk, $ScanCode) {
    if ($Vk -ne 0x0D) { throw 'unexpected key' }
    $script:enter++
    if ($script:mode -ne 'draftUnchanged') { $script:typed='' }
}
function Get-WeixinSendBottom($Session) {
    $rows=@(@{runtime_id='old';class='mmui::ChatTextItemView';text='anchor';clipped=$false})
    if ($script:enter -and $script:mode -eq 'sent') {
        $rows+=@{runtime_id='new';class='mmui::ChatTextItemView';text='fixture text';clipped=$false}
    }
    return @{rows=$rows;at_bottom=$true}
}
$result=@{}
foreach ($case in @('sent','userDraft','composerChanged','draftUnchanged','noNewRow')) {
    $script:mode=$case
    $script:typed=''
    $script:enter=0
    [Console]::SetIn([IO.StringReader]::new('{"target_name":"fixture","target_type":"friend","text":"fixture text"}'))
    $code='OK'
    try {
        $receipt = & $entry
        if (-not $receipt.verified -or $receipt.title -ne 'fixture') { $code='BAD_RECEIPT' }
    } catch { $code=$_.Exception.Message }
    $result[$case]=@{code=$code;enter=$script:enter}
}
ConvertTo-Json $result -Compress
`
  const result = spawnSync('powershell.exe', ['-NoProfile', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64')], { encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr)
  assert.deepEqual(JSON.parse(result.stdout.trim()), {
    sent: { code: 'OK', enter: 1 },
    userDraft: { code: 'UI_CHANGED', enter: 0 },
    composerChanged: { code: 'UI_CHANGED', enter: 0 },
    draftUnchanged: { code: 'EXECUTION_UNKNOWN', enter: 1 },
    noNewRow: { code: 'EXECUTION_UNKNOWN', enter: 1 },
  })
})
