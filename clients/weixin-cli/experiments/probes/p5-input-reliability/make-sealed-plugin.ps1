# Build an ISOLATED COPY of the installed Weixin plugin.
# Default: the copy's send driver cannot submit. Only drivers/ps1/message-send.ps1 differs from a plain copy: its
# commit step (Enter) is removed in memory and the result is written back with a UTF-8 BOM.
# -Commit: the copy keeps the production send driver unchanged (Phase 3 real-send batches, user-authorized targets
# and counts only). The manifest then says commit_capable=true and records the driver's SHA-256.
# A manifest with SHA-256 of the drivers is written next to the copy. The installed plugin itself is never modified.
param(
    [Parameter(Mandatory)][string]$SourceDir,
    [Parameter(Mandatory)][string]$DestDir,
    [Parameter(Mandatory)][string]$Lib,
    [switch]$Commit
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
. $Lib
if (Test-Path -LiteralPath $DestDir) { throw ('destination already exists: ' + $DestDir) }
foreach ($required in @('dist', 'drivers', 'node_modules')) {
    if (-not (Test-Path -LiteralPath (Join-Path $SourceDir $required))) { throw ('source is missing ' + $required) }
}
$production = Join-Path $SourceDir 'drivers\ps1\message-send.ps1'
$productionHash = (Get-FileHash -Algorithm SHA256 -Path $production).Hash.ToLower()
$sealedText = $null
if (-not $Commit) {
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
} else {
    # The commit step must really be there, or a "real send" batch would silently test nothing.
    $productionText = [IO.File]::ReadAllText($production)
    if ($productionText -notmatch '-Vk\s+0x0D' -or -not $productionText.Contains('Send-WeixinPostMessageKey')) {
        throw 'production message-send.ps1 has no commit step; -Commit needs the unmodified driver'
    }
}

New-Item -ItemType Directory -Path $DestDir | Out-Null
foreach ($dir in @('dist', 'drivers', 'node_modules')) {
    Copy-Item -LiteralPath (Join-Path $SourceDir $dir) -Destination (Join-Path $DestDir $dir) -Recurse
}
foreach ($file in @('package.json', 'provider-manifest.json', 'runtime-manifest.json')) {
    $path = Join-Path $SourceDir $file
    if (Test-Path -LiteralPath $path) { Copy-Item -LiteralPath $path -Destination (Join-Path $DestDir $file) }
}
$sendPath = Join-Path $DestDir 'drivers\ps1\message-send.ps1'
if ($sealedText) { [IO.File]::WriteAllText($sendPath, $sealedText, [Text.UTF8Encoding]::new($true)) }
$sendHash = (Get-FileHash -Algorithm SHA256 -Path $sendPath).Hash.ToLower()

$files = foreach ($f in @(Get-ChildItem -LiteralPath $DestDir -Recurse -File | Where-Object { $_.FullName -notlike '*\node_modules\*' })) {
    [ordered]@{ path = $f.FullName.Substring($DestDir.Length + 1).Replace('\', '/'); size = $f.Length; sha256 = (Get-FileHash -Algorithm SHA256 -Path $f.FullName).Hash.ToLower() }
}
$manifest = [ordered]@{
    source = $SourceDir
    created_at = (Get-Date).ToString('o')
    commit_capable = [bool]$Commit
    production_send_sha256 = $productionHash
    send_sha256 = $sendHash
    files = @($files)
    node_modules_file_count = @(Get-ChildItem -LiteralPath (Join-Path $DestDir 'node_modules') -Recurse -File).Count
}
$manifestPath = $DestDir.TrimEnd('\') + '.manifest.json'
[IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
Write-Output ('isolated plugin copy: {0} commit_capable={1}' -f $DestDir, [bool]$Commit)
Write-Output ('production message-send.ps1 sha256={0}' -f $manifest.production_send_sha256)
Write-Output ('copy     message-send.ps1 sha256={0}' -f $manifest.send_sha256)
Write-Output ('files hashed={0} node_modules files={1}' -f @($files).Count, $manifest.node_modules_file_count)
Write-Output ('manifest: {0}' -f $manifestPath)
