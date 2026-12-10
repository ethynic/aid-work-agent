# Receipt-direction check of the PRODUCTION decision function, without WeChat and without sending.
# Test-WeixinSendNewMessage decides "our message was sent" from the rows before and after the Enter key.
# It is fed synthetic row sets for the cases the plan lists. The function is the production text, loaded
# from the commit-free in-memory copy of message-send.ps1; nothing here touches a window or the clipboard.
# ASCII only; no real message text is used.
param(
    [Parameter(Mandatory)][string]$DriverDir,
    [Parameter(Mandatory)][string]$Lib
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. (Join-Path $DriverDir '_common.ps1')
. (Join-Path $DriverDir 'native-messages.ps1')
. (Join-Path $DriverDir 'native-session-search.ps1')
. $Lib
. ([scriptblock]::Create((New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')).Functions))

function Row([string]$Id, [string]$Class, [string]$Text, [int]$Top, [string]$Sender = 'self') {
    [ordered]@{ runtime_id = $Id; class = $Class; text = $Text; left = 0; top = $Top; right = 400; bottom = ($Top + 60); clipped = $false; sender = $Sender }
}
function View([bool]$AtBottom, $Rows, [bool]$EmptyProven = $false) { [ordered]@{ at_bottom = $AtBottom; rows = @($Rows); empty_proven = $EmptyProven } }
$text = 'P1-RECEIPT-1'
$old = Row 'r1' 'mmui::ChatTextItemView' 'earlier message' 100
$mine = Row 'r2' 'mmui::ChatTextItemView' $text 200
$cases = @(
    @{ Name = 'own message appears'; Expect = 'True (correct)'; Before = (View $true @($old)); After = (View $true @($old, $mine)) }
    @{ Name = 'same text from another member, nothing sent by us, draft empty for another reason'; Expect = 'False -> unknown';
        Before = (View $true @($old)); After = (View $true @($old, (Row 'r9' 'mmui::ChatTextItemView' $text 200 'peer'))) }
    @{ Name = 'same text from a peer and a confirmed outbound message'; Expect = 'True (correct)';
        Before = (View $true @($old)); After = (View $true @($old, (Row 'r9' 'mmui::ChatTextItemView' $text 190 'peer'), $mine)) }
    @{ Name = 'one confirmed outbound and another row of unknown direction match'; Expect = 'False -> unknown';
        Before = (View $true @($old)); After = (View $true @($old, $mine, (Row 'r9' 'mmui::ChatTextItemView' $text 290 'unknown'))) }
    @{ Name = 'nothing new (Enter had no effect)'; Expect = 'False -> unknown'; Before = (View $true @($old)); After = (View $true @($old)) }
    @{ Name = 'same text sent twice in a row, second one new'; Expect = 'True (correct)'; Before = (View $true @($old, (Row 'r2' 'mmui::ChatTextItemView' $text 200)));
        After = (View $true @($old, (Row 'r2' 'mmui::ChatTextItemView' $text 200), (Row 'r3' 'mmui::ChatTextItemView' $text 300))) }
    @{ Name = 'last row not materialized yet (virtualized list end)'; Expect = 'False -> unknown';
        Before = (View $true @($old, $mine)); After = (View $true @($old)) }
    @{ Name = 'new row clipped at the bottom edge'; Expect = 'False -> unknown';
        Before = (View $true @($old)); After = (View $true @($old, (Row 'r2' 'mmui::ChatTextItemView' $text 200))) }
    @{ Name = 'view no longer at the bottom'; Expect = 'False -> unknown'; Before = (View $true @($old)); After = (View $false @($old, $mine)) }
    @{ Name = 'viewport break: none of the earlier rows remain, same text last'; Expect = 'False -> unknown';
        Before = (View $true @($old, (Row 'r0' 'mmui::ChatTextItemView' 'x' 0))); After = (View $true @((Row 'r7' 'mmui::ChatTextItemView' 'y' 100), $mine)) }
    @{ Name = 'same text in another row class (system notice)'; Expect = 'False -> unknown';
        Before = (View $true @($old)); After = (View $true @($old, (Row 'r2' 'mmui::ChatTextItemView' 'y' 200), (Row 'r3' 'mmui::XTextView' $text 300))) }
    @{ Name = 'time separator rows between old and new are allowed'; Expect = 'True (correct)';
        Before = (View $true @($old)); After = (View $true @($old, (Row 't1' 'mmui::ChatItemView' '10:20' 160), $mine)) }
    @{ Name = 'unrelated row between old and new'; Expect = 'True (correct)';
        Before = (View $true @($old)); After = (View $true @($old, (Row 'x1' 'mmui::ChatItemView' 'not a time' 160), $mine)) }
    @{ Name = 'duplicate runtime ids in the after view'; Expect = 'False -> unknown';
        Before = (View $true @($old)); After = (View $true @($old, $old)) }
)
($cases | Where-Object Name -eq 'new row clipped at the bottom edge').After.rows[1].clipped = $true
Write-Output ('production message-send.ps1 sha256={0}; decision function taken from the commit-free copy' -f (New-P1SealedSend (Join-Path $DriverDir 'message-send.ps1')).OriginalHash)
foreach ($c in $cases) {
    $got = 'ERROR'
    $snapshot = @{rows=@($c.After.rows | ForEach-Object { @{runtime_id=$_.runtime_id;sender=$_.sender} })}
    try { $got = [bool](Test-WeixinSendNewMessage $c.Before $c.After $text $snapshot) } catch { $got = 'ERROR ' + $_.Exception.Message }
    Write-Output ('{0,-88} -> {1,-6} expected: {2}' -f $c.Name, $got, $c.Expect)
}
