[CmdletBinding(DefaultParameterSetName = 'Publish')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Publish')]
    [ValidateNotNullOrEmpty()][string[]]$Artifacts,
    [Parameter(Mandatory, ParameterSetName = 'Renew')]
    [switch]$Renew,
    [Parameter(Mandatory, ParameterSetName = 'Withdraw')]
    [ValidateNotNullOrEmpty()][ValidatePattern('^[a-z0-9][a-z0-9_.-]{0,63}@\d+\.\d+\.\d+$')][string[]]$Withdraw,
    [ValidateNotNullOrEmpty()][string]$TenantId,
    [ValidateNotNullOrEmpty()][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$')][string[]]$DeviceIds,
    [string]$SigningKey,
    [string]$IdentityFile,
    [switch]$Plan
)

$ErrorActionPreference = 'Stop'
$remote = 'ubuntu@agent2.aidingyi.cn'
$remoteRoot = '/var/lib/aid-runtime-releases'
$distro = 'Ubuntu-22.04'
$image = 'aid-agent-api:latest'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../..')).Path
$localAppData = [Environment]::GetFolderPath('LocalApplicationData')
if (-not $SigningKey) {
    $SigningKey = Join-Path $localAppData 'AidWorkBuild/release-channels/agent2-acceptance/ed25519-private.pem'
}

if ($Plan) {
    [ordered]@{
        operation = $PSCmdlet.ParameterSetName; server = $remote; channel = 'acceptance'; expiryDays = 7
        artifactDirectories = @($Artifacts | Where-Object { $_ }); withdraw = @($Withdraw | Where-Object { $_ })
        tenant = if ($TenantId) { $TenantId } else { 'single existing signed scope' }
        devices = if ($DeviceIds) { $DeviceIds.Count } else { 'keep current signed list' }
        networkAccess = $false
    } | ConvertTo-Json -Depth 4
    return
}

function Convert-ToWslPath([string]$Path) {
    $windowsPath = (Resolve-Path -LiteralPath $Path).Path
    $result = & wsl.exe -d $distro --exec wslpath -a $windowsPath
    if ($LASTEXITCODE -ne 0 -or $result -notlike '/mnt/*') { throw "无法转换路径供 WSL 使用：$windowsPath" }
    return $result.Trim()
}

$deliveries = @(
    foreach ($item in $Artifacts) {
        if (-not (Test-Path -LiteralPath $item -PathType Container)) { throw "制品批次目录不存在：$item" }
        (Resolve-Path -LiteralPath $item).Path
    }
) | Select-Object -Unique
if (-not (Test-Path -LiteralPath $SigningKey -PathType Leaf)) { throw '找不到本机 agent2 发行私钥 PEM，请检查 -SigningKey 或默认签名配置。' }
$publisher = Join-Path $PSScriptRoot 'publish-runtime-release.py'
$serverHelper = Join-Path $repo 'deploy/agent2_publish_runtime_release.sh'
$trust = '/app/configs/runtime-plugin-trust/acceptance-roots.json'
$artifactDirectories = foreach ($delivery in $deliveries) {
    $delivery
    foreach ($component in 'runtime', 'boss', 'wecom', 'weixin', 'browser') {
        $child = Join-Path $delivery $component
        if (Test-Path -LiteralPath $child -PathType Container) { $child }
    }
}
foreach ($directory in $artifactDirectories) {
    if (Get-ChildItem -LiteralPath $directory -File -Filter '*.aidplugin.zip') {
        $nodeDeps = Join-Path $repo 'clients/runtime-plugin-packaging/node_modules'
        if (-not (Test-Path -LiteralPath (Join-Path $nodeDeps 'canonicalize/package.json')) -or
            -not (Test-Path -LiteralPath (Join-Path $nodeDeps 'yazl/package.json'))) {
            throw '插件验包依赖缺失。在仓库根目录运行 npm.cmd --prefix clients/runtime-plugin-packaging ci --ignore-scripts 后重试。'
        }
        break
    }
}

& wsl.exe -d $distro --exec docker image inspect --format '{{.Id}}' $image | Out-Null
if ($LASTEXITCODE -ne 0) { throw '找不到本地 WSL Docker 应用镜像 aid-agent-api:latest，请按开发环境手册准备镜像。' }
$sshOptions = @()
if ($IdentityFile) { $sshOptions += @('-i', (Resolve-Path -LiteralPath $IdentityFile).Path) }
$mountCommand = "docker inspect --format '{{range .Mounts}}{{.Type}} {{.Source}} {{.Destination}} {{.RW}}{{println}}{{end}}' aid-agent-api2"
$mounts = & ssh.exe @sshOptions $remote $mountCommand
if ($LASTEXITCODE -ne 0 -or $mounts -notcontains "bind $remoteRoot /app/runtime-releases false") {
    throw 'agent2 API 的 Runtime 制品只读挂载不可用。请先按 agent2 发布流程恢复挂载，再运行本命令。'
}

$tempRoot = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path.TrimEnd('\')
$work = Join-Path $tempRoot ('aid-agent2-publish-' + [Guid]::NewGuid().ToString('N'))
$snapshot = Join-Path $work 'snapshot/indexes'
$upload = Join-Path $work 'upload'
$remoteStage = $null
try {
    New-Item -ItemType Directory -Path $snapshot -Force | Out-Null
    & scp.exe @sshOptions -r "${remote}:$remoteRoot/indexes/acceptance" $snapshot
    if ($LASTEXITCODE -ne 0) { throw '无法读取 agent2 当前验收索引。' }

    $dockerArgs = @(
        'run', '--rm', '--pull=never', '--network', 'none', '--entrypoint', 'python', '-w', '/app',
        '--mount', "type=bind,source=$(Convert-ToWslPath $repo),target=/app,readonly",
        '--mount', "type=bind,source=$(Convert-ToWslPath $work),target=/work",
        '--mount', "type=bind,source=$(Convert-ToWslPath $SigningKey),target=/signing-key.pem,readonly"
    )
    $publishArgs = @(
        'clients/agent-desktop/scripts/publish-runtime-release.py', 'prepare-agent2',
        '--snapshot', '/work/snapshot', '--upload', '/work/upload',
        '--signing-key', '/signing-key.pem', '--plugin-trust', $trust
    )
    if ($TenantId) { $publishArgs += @('--tenant-id', $TenantId) }
    foreach ($id in $DeviceIds) { $publishArgs += @('--device-id', $id) }
    switch ($PSCmdlet.ParameterSetName) {
        'Renew' { $publishArgs += '--renew' }
        'Withdraw' { foreach ($entry in $Withdraw) { $publishArgs += @('--withdraw', $entry) } }
        'Publish' {
            $slot = 0
            foreach ($delivery in $deliveries) {
                $target = "/delivery-$slot"
                $dockerArgs += @('--mount', "type=bind,source=$(Convert-ToWslPath $delivery),target=$target,readonly")
                $publishArgs += @('--artifacts', $target)
                $slot++
            }
        }
    }
    & wsl.exe -d $distro --exec docker @dockerArgs $image @publishArgs
    if ($LASTEXITCODE -ne 0) { throw '本机验包或签名失败。agent2 现行索引未切换。' }

    $stageResult = & ssh.exe @sshOptions $remote 'mktemp -d /var/tmp/aid-agent2-release-XXXXXXXX'
    if ($LASTEXITCODE -ne 0 -or $stageResult -isnot [string] -or $stageResult.Trim() -notmatch '^/var/tmp/aid-agent2-release-[A-Za-z0-9]{8}$') {
        throw '无法创建 agent2 发布暂存目录。'
    }
    $remoteStage = $stageResult.Trim()
    & scp.exe @sshOptions -r $upload $publisher $serverHelper "${remote}:$remoteStage/"
    if ($LASTEXITCODE -ne 0) { throw '上传暂存制品失败。agent2 现行索引未切换。' }
    & ssh.exe @sshOptions $remote "bash $remoteStage/agent2_publish_runtime_release.sh $remoteStage"
    if ($LASTEXITCODE -ne 0) { throw 'agent2 未确认激活。请查看前面的原因，并核对当前索引后重试。' }
}
finally {
    if ($remoteStage) {
        & ssh.exe @sshOptions $remote "rm -rf -- $remoteStage" | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-Warning "agent2 暂存目录未清理：$remoteStage" }
    }
    if (Test-Path -LiteralPath $work) {
        $resolvedWork = (Resolve-Path -LiteralPath $work).Path
        if ((Split-Path -Parent $resolvedWork) -eq $tempRoot) {
            Remove-Item -LiteralPath $resolvedWork -Recurse -Force
        }
    }
}
