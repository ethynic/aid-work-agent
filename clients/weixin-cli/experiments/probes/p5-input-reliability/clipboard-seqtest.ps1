# Clipboard sequence micro-test: what does one WinForms SetText do to the sequence number?
# Saves the current text in memory and restores it. Content is never printed.
param([string]$Marker = 'p1-seq-test')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -Namespace P1S -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();
[DllImport("user32.dll")] public static extern IntPtr GetClipboardOwner();
'@
function Seq { [P1S.Native]::GetClipboardSequenceNumber() }
$saved = $null
try { if ([Windows.Forms.Clipboard]::ContainsText()) { $saved = [Windows.Forms.Clipboard]::GetText() } } catch {}
$hadText = $null -ne $saved
$before = Seq
Write-Output ('before: seq={0} had_text={1}' -f $before, $hadText)
[Windows.Forms.Clipboard]::SetText($Marker)
$s1 = Seq
Write-Output ('after SetText: seq={0} (delta {1}) owner_set={2}' -f $s1, ($s1 - $before), ([P1S.Native]::GetClipboardOwner() -ne [IntPtr]::Zero))
Start-Sleep -Milliseconds 1500
$s2 = Seq
$len = -1; try { $len = ([Windows.Forms.Clipboard]::GetText()).Length } catch {}
Write-Output ('after 1500ms: seq={0} (delta {1}) inproc_read_len={2}' -f $s2, ($s2 - $s1), $len)
Start-Sleep -Milliseconds 1500
$s3 = Seq
Write-Output ('after 3000ms: seq={0} (delta {1})' -f $s3, ($s3 - $s2))
if ($hadText) { [Windows.Forms.Clipboard]::SetText($saved); Write-Output ('restored: seq={0}' -f (Seq)) } else { Write-Output 'clipboard had no text before; marker left in place' }
