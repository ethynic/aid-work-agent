# Build an ISOLATED COPY of the installed Weixin plugin whose send driver cannot submit.
# The copy is a plain file copy of the plugin payload (dist, drivers, node_modules, manifests); only
# drivers/ps1/message-send.ps1 differs: its commit step (Enter) is removed in memory and the result is
# written back with a UTF-8 BOM. A manifest with SHA-256 of production and sealed drivers is written next
# to the copy. The installed plugin itself is never modified.
param(
    [Parameter(Mandatory)][string]$SourceDir,
    [Parameter(Mandatory)][string]$DestDir,
    [Parameter(Mandatory)][string]$Lib
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. $Lib
if (Test-Path -LiteralPath $DestDir) { throw ('destination already exists: ' + $DestDir) }
foreach ($required in @('dist', 'drivers', 'node_modules')) {
    if (-not (Test-Path -LiteralPath (Join-Path $SourceDir $required))) { throw ('source is missing ' + $required) }
}
$production = Join-Path $SourceDir 'drivers\ps1\message-send.ps1'
$sealed = New-P1SealedSend $production
$header = 'param()' + "`r`n" +
    '$ErrorActionPreference = ''Stop''' + "`r`n" +
    '[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)' + "`r`n" +
    '[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)' + "`r`n" +
    '. (Join-Path $PSScriptRoot ''_common.ps1'')' + "`r`n" +
    '. (Join-Path $PSScriptRoot ''native-messages.ps1'')' + "`r`n" +
    '. (Join-Path $PSScriptRoot ''native-session-search.ps1'')' + "`r`n"
$sealedText = $header + $sealed.Functions + $sealed.Main
foreach ($forbidden in @('Send-WeixinPostMessageKey', '0x0D', 'EXECUTION_UNKNOWN')) {
    if ($sealedText.Contains($forbidden)) { throw ('sealed driver still contains: ' + $forbidden) }
}
$parseErrors = $null
$null = [System.Management.Automation.Language.Parser]::ParseInput($sealedText, [ref]$null, [ref]$parseErrors)
if (@($parseErrors).Count -gt 0) { throw ('sealed driver does not parse: ' + $parseErrors[0].Message) }

New-Item -ItemType Directory -Path $DestDir | Out-Null
foreach ($dir in @('dist', 'drivers', 'node_modules')) {
    Copy-Item -LiteralPath (Join-Path $SourceDir $dir) -Destination (Join-Path $DestDir $dir) -Recurse
}
foreach ($file in @('package.json', 'provider-manifest.json', 'runtime-manifest.json')) {
    $path = Join-Path $SourceDir $file
    if (Test-Path -LiteralPath $path) { Copy-Item -LiteralPath $path -Destination (Join-Path $DestDir $file) }
}
$sealedPath = Join-Path $DestDir 'drivers\ps1\message-send.ps1'
[IO.File]::WriteAllText($sealedPath, $sealedText, [Text.UTF8Encoding]::new($true))

$files = foreach ($f in @(Get-ChildItem -LiteralPath $DestDir -Recurse -File | Where-Object { $_.FullName -notlike '*\node_modules\*' })) {
    [ordered]@{ path = $f.FullName.Substring($DestDir.Length + 1).Replace('\', '/'); size = $f.Length; sha256 = (Get-FileHash -Algorithm SHA256 -Path $f.FullName).Hash.ToLower() }
}
$manifest = [ordered]@{
    source = $SourceDir
    created_at = (Get-Date).ToString('o')
    production_send_sha256 = $sealed.OriginalHash
    sealed_send_sha256 = (Get-FileHash -Algorithm SHA256 -Path $sealedPath).Hash.ToLower()
    files = @($files)
    node_modules_file_count = @(Get-ChildItem -LiteralPath (Join-Path $DestDir 'node_modules') -Recurse -File).Count
}
$manifestPath = $DestDir.TrimEnd('\') + '.manifest.json'
[IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
Write-Output ('isolated plugin copy: {0}' -f $DestDir)
Write-Output ('production message-send.ps1 sha256={0}' -f $manifest.production_send_sha256)
Write-Output ('sealed     message-send.ps1 sha256={0}' -f $manifest.sealed_send_sha256)
Write-Output ('files hashed={0} node_modules files={1}' -f @($files).Count, $manifest.node_modules_file_count)
Write-Output ('manifest: {0}' -f $manifestPath)
