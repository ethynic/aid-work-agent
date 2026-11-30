# agent2 Runtime 和插件在线发布教程

本文以 ``https://agent2.aidingyi.cn`` 的 ``acceptance`` 验收通道为例。从 Windows 构建机打包，在构建机生成签名发布索引，再通过 SSH/SCP 把制品交到 agent2。

流程是 **选定 Git 提交 → 打包和验包 → 生成完整的发布清单 → 签名并上传 → 校验字节后切换索引 → 在 Runtime 验收**。只发一个组件时也沿用同一流程，可以保留其他仍需提供的版本。

## 1. 先检查 agent2 的发布入口

2026-11-30 核对到 agent2 宿主机仍保存序号 ``1`` 的验收索引，范围为一个设备，包含 Runtime ``2.0.1`` 和企业微信插件 ``1.3.1``。索引有效期至北京时间 2026-12-07 10:38:47。最近一次代码部署重建了 API，当前 API 容器只加载了 test 和 runner 两个 Compose 文件，制品目录挂载已丢失。Nginx 的内部下载位置和宿主机文件仍在。下次正式操作前，先用下面的命令重查。

在 agent2 的 Bash 中执行。

```bash
cd /var/www/agent2

docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' aid-agent-api2
docker inspect --format '{{range .Mounts}}{{if eq .Destination "/app/runtime-releases"}}{{.Source}} -> {{.Destination}} RW={{.RW}}{{end}}{{end}}' aid-agent-api2
docker exec aid-agent-api2 python -c 'import os; from pathlib import Path; print("验收公钥已配置", bool(os.getenv("RUNTIME_RELEASES_ACCEPTANCE_PUBLIC_KEY"))); print("制品目录可读", Path("/app/runtime-releases/indexes/acceptance").is_dir())'
sudo nginx -t
curl -fsS https://agent2.aidingyi.cn/health
```

挂载应显示 ``/var/lib/aid-runtime-releases -> /app/runtime-releases RW=false``。验收公钥应来自 agent2 的 ``.env`` 中的 ``RUNTIME_RELEASES_ACCEPTANCE_PUBLIC_KEY``。值取 Windows 构建机发行公钥描述文件的 ``publicKey`` 字段。可通过文件核对或检查配置是否存在，无需把密钥配置打印到终端。

如已确认公钥和宿主目录存在，且只缺挂载，在获准重建 agent2 API 后执行。

```bash
cd /var/www/agent2

test -d /var/lib/aid-runtime-releases/indexes/acceptance
docker compose \
  -f docker-compose.test.yml \
  -f docker-compose.agent-runner.yml \
  -f docker-compose.runtime-releases.yml \
  up -d --no-deps --no-build --pull never --force-recreate --wait aid-agent-api
```

重跑第一组检查。包含 Phase 5C 修复的 ``deploy/agent2_update.sh`` 会为已启用的 agent2 自动带上这份 Compose 配置，并在部署收尾核对新 API 容器的只读挂载。目录或 Compose 文件缺失时，脚本会在重建前指出原因。使用早于修复的发布脚本时，仍需按本节确认挂载。仅更换已配置好的签名索引或制品时，API 会按请求读取文件，直接发布即可。

新环境首次启用时，需要同时配置三个位置。

| 位置 | 设置 |
| --- | --- |
| agent2 宿主机 | 创建 ``/var/lib/aid-runtime-releases`` 及下文的布局。文件由发布人员写入，API 与 Nginx 只读。 |
| agent2 API | 在 ``.env`` 配置验收通道公钥。以 ``docker-compose.runtime-releases.yml`` 将宿主制品目录只读挂载到 ``/app/runtime-releases``。 |
| agent2 Nginx | 参考仓库 agent2 站点配置中的 ``/_aid_runtime_releases/`` 段。用 ``internal`` 限制此位置，由 API 鉴权后通过 ``X-Accel-Redirect`` 转发。修改当前站点时保留其余配置，检查语法后再 reload。 |

若从一台空服务器配置这套验收发布目录，可先建立这些目录。现有 agent2 已有它们。

```bash
sudo install -d -m 0755 /var/lib/aid-runtime-releases \
  /var/lib/aid-runtime-releases/artifacts \
  /var/lib/aid-runtime-releases/indexes/acceptance \
  /var/lib/aid-runtime-releases/versions/acceptance
```

相关入口见 [Compose overlay](../../../docker-compose.runtime-releases.yml) 和 [agent2 Nginx 站点示例](../../../deploy/agent2.aidingyi.cn.conf)。

## 2. 在 Windows 构建机打包

现有统一脚本是 ``clients/agent-desktop/scripts/release-batch.ps1``。``RuntimeWecom`` 同时出 Runtime 和企业微信，``Runtime``、``Wecom``、``Boss`` 可单独出，``All`` 同时出 Runtime、BOSS 和企业微信。

准备以下文件。

| 文件 | 用途 |
| --- | --- |
| ``runtime-release-public-key.json`` | agent2 验收发行公钥描述文件。随 Runtime 安装器嵌入，验证插件中心和 Runtime 更新索引。agent2 API 使用同一个公钥。 |
| 发行签名私钥 PEM | ``publish-runtime-release.py`` 在构建机用它签名索引。复用现有 agent2 验收发行密钥，私钥留在构建机。换构建机时由管理员恢复同一签名配置。 |
| ``signer.json`` | 企业微信、BOSS 插件的已登记发布者配置，用于签名 ``.aidplugin.zip``。验收发布者和索引签名是两套信任。 |
| 便携 Python 目录 | WeCom 构建需要。将现有目录显式传给脚本，或按打包手册首次准备。 |

Windows 安装器的系统代码签名另由 Authenticode 负责。当前 agent2 使用验收通道，Runtime 安装器为未做 Windows 代码签名的验收包，插件和发布索引分别做签名校验。

以下以准备下一批 Runtime ``2.0.2``、企微 ``1.3.2`` 为例。使用实际获准的版本和包含对应修复的提交。仅更新其中一个组件时，使用相应 ``-Component`` 并只递增该组件的版本。Runtime 2.0 修复线只递增第三位。

```powershell
# 在 Windows 的仓库根目录执行。先把路径填成构建机上的现有文件。
$release = 'clients/agent-desktop/scripts/release-batch.ps1'
$channelRoot = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'AidWorkBuild\release-channels\agent2-acceptance'
$publicKeyFile = Join-Path $channelRoot 'runtime-release-public-key.json'
$signer = 'C:\path\to\signer.json'
$portablePython = 'C:\path\to\localdb-python-final'

git fetch origin master
if ($LASTEXITCODE -ne 0) { throw '取远端提交失败' }
$source = (git rev-parse --verify 'origin/master^{commit}').Trim()
if ($LASTEXITCODE -ne 0) { throw '无法解析出包提交' }

$buildParams = @{
    Component = 'RuntimeWecom'
    Profile = 'acceptance'
    SourceRef = $source
    RuntimeVersion = '2.0.2'
    WecomVersion = '1.3.2'
    ReleasePublicKeyFile = $publicKeyFile
    Signer = $signer
    LocaldbPythonDirectory = $portablePython
}
& $release @buildParams -Plan
# 核对计划、提交和版本后执行实际打包
& $release @buildParams
```

单出企微时，删除 ``ReleasePublicKeyFile`` 和 ``RuntimeVersion``，改用 ``-Component Wecom``。可用 ``-TargetRuntimeResources`` 明确核对目标机器的 Runtime 资源。打包手册列出了 Windows 构建依赖、特定签名路径及包验证结果。 [统一打包手册](runtime-boss-release-guide.md)

默认产物在 Windows「下载」→ ``AID-Work-Releases``。保存脚本输出的**批次目录**。

| 产物 | 在线发布如何使用 |
| --- | --- |
| ``AID-Work-Runtime-<版本>-win-x64-acceptance-unsigned.exe`` | Runtime 安装器。 |
| ``wecom-<版本>.aidplugin.zip`` 或 ``boss-<版本>.aidplugin.zip`` | 单个可安装插件。原样提交，保持签名有效。 |
| ``runtime-release-manifest.json`` | 与 EXE 放在同一交付目录，供本地发布器校验。 |
| ``build-info.json``、验包报告及 ``SHA256SUMS.txt`` | 归档验包证据和实际 Git 提交。 |
| 外层 ``AID-Work-...zip`` | 给人下载和离线交付。线上索引逐项指定前两类独立制品。 |

已经发布的同通道、同组件、同版本绑定固定的内容摘要。后续发布保留旧批次目录及其原始文件。如果只换企微，可以继续引用原 Runtime 的 EXE 和对应清单。

## 3. 编制完整 catalog 并在构建机签名

实际 catalog 是按通道和租户保存的一份**完整签名索引**。现有维护入口是``批准 JSON → 发布器 → 签名索引``。每次发布都重新列出仍要分发的全部条目。

确认 Windows 的 SSH/SCP 已能使用获准身份连接 agent2。若要指定 SSH 私钥，给这些命令加 `-i <本机密钥路径>`。先在 Windows 创建本次发布目录，再从 agent2 复制当前 ``indexes`` 和 ``versions``。这样发布器能检查上一版的序号和历史版本摘要。保留每次发布的批准 JSON、原始交付目录和当前索引文件摘要，后续用于追溯或撤回。

```powershell
$remoteHost = 'ubuntu@agent2.aidingyi.cn'
$remoteRoot = '/var/lib/aid-runtime-releases'
$work = Join-Path $env:LOCALAPPDATA ('AidWorkBuild\agent2-publish-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$releaseRoot = Join-Path $work 'published'
New-Item -ItemType Directory -Path $releaseRoot | Out-Null

scp -r "$($remoteHost):$remoteRoot/indexes" $releaseRoot
if ($LASTEXITCODE -ne 0) { throw '读取当前索引失败' }
scp -r "$($remoteHost):$remoteRoot/versions" $releaseRoot
if ($LASTEXITCODE -ne 0) { throw '读取历史版本登记失败' }
```

填入本次批准范围及实际批次目录。租户、设备取已确认的试点范围。agent2 接续发布可沿用上一份索引中的 ``tenant_id`` 和 ``device_ids``。如需核对该范围，用构建机读当前已验签的索引，或从已配对 Runtime 的设备信息中核对编号。本机设备配置只有设备 ID，租户 ID 以服务端归属或已有批准记录为准。下面的例子保留一个试点设备。

如不知道上一批的租户和设备编号，可在 agent2 查看当前已签名范围。以下为只读操作，结果包含租户和设备编号，供有权限的发布人员在本机核对。

```bash
for file in /var/lib/aid-runtime-releases/indexes/acceptance/*.json; do
  [ -f "$file" ] || continue
  docker exec -i aid-agent-api2 python -c '
import base64, json, os, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from src.local_tools.runtime_releases import parse_signed_index
key = Ed25519PublicKey.from_public_bytes(base64.b64decode(os.environ["RUNTIME_RELEASES_ACCEPTANCE_PUBLIC_KEY"], validate=True))
_, index = parse_signed_index(sys.stdin.buffer.read(), key)
print(json.dumps({
    "tenant_id": index.tenant_id,
    "device_ids": index.device_ids,
    "sequence": index.sequence,
    "entries": [{"id": entry.id, "version": entry.version} for entry in index.entries],
}, ensure_ascii=False))
' < "$file"
done
```

```powershell
$tenantId = '填入已核对的租户 ID'
$deviceId = '填入已配对的试点设备 ID'
$runtimeDir = 'C:\path\to\Runtime-交付目录'
$wecomDir = 'C:\path\to\WeCom-交付目录'
$wecomVersion = '1.3.2'
$signingKeyFile = Join-Path $channelRoot 'ed25519-private.pem'
$pluginTrustFile = 'configs/runtime-plugin-trust/acceptance-roots.json'

# agent2 现有租户目录的索引文件名为 SHA-256(UTF-8 租户 ID).json
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $scope = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($tenantId))).Replace('-', '').ToLowerInvariant()
} finally { $sha.Dispose() }
$indexName = "$scope.json"
$indexFile = Join-Path $releaseRoot "indexes\acceptance\$indexName"
$previousHash = 'none'
$sequence = 1
if (Test-Path -LiteralPath $indexFile -PathType Leaf) {
    $previousHash = (Get-FileHash -LiteralPath $indexFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $envelope = Get-Content -LiteralPath $indexFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $previous = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($envelope.payload)) | ConvertFrom-Json
    $sequence = [long]$previous.sequence + 1
}

function New-ReleaseEntry($kind, $id, $version, $file, $installMode) {
    $item = Get-Item -LiteralPath $file
    $hash = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    [ordered]@{
        kind=$kind; id=$id; version=$version; artifact_id=$hash; filename=$item.Name
        platform='win-x64'; bytes=$item.Length; sha256=$hash; install_mode=$installMode
    }
}
$manifest = Get-Content -LiteralPath (Join-Path $runtimeDir 'runtime-release-manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$runtimeEntry = New-ReleaseEntry runtime runtime $manifest.version (Join-Path $runtimeDir $manifest.fileName) manual
$wecomEntry = New-ReleaseEntry plugin ai.aidwork.wecom $wecomVersion (Join-Path $wecomDir "wecom-$wecomVersion.aidplugin.zip") plugin

$approval = [ordered]@{
    schema_version=1; product='aid-runtime'; channel='acceptance'
    tenant_id=$tenantId; device_ids=@($deviceId); sequence=$sequence
    expires_at=[DateTimeOffset]::UtcNow.AddDays(7).ToUnixTimeMilliseconds()
    entries=@($runtimeEntry, $wecomEntry)
}
$approvalFile = Join-Path $work 'approval.json'
[IO.File]::WriteAllText($approvalFile, ($approval | ConvertTo-Json -Depth 8), [Text.UTF8Encoding]::new($false))
```

上段从旧索引读取序号，真正的旧索引验签由下面的发布器执行。接续 agent2 当前序号 ``1`` 的索引时，新序号应为 ``2``。有其他插件要继续提供时，在 ``entries`` 加上它们，发布器参数也要包含它们的原始批次目录。设备列表应来自当次批准范围，空列表会开放给该租户内所有已认证设备。``expires_at`` 用 UTC Unix 毫秒，示例使用七天。

在仓库根目录使用带 ``cryptography``、``pydantic`` 2 的项目 Python，Node 需在 PATH 上。插件签名校验还使用 ``clients/runtime-plugin-packaging`` 的 Node 依赖，构建机首次准备可运行 ``npm.cmd --prefix clients/runtime-plugin-packaging ci --ignore-scripts``。在本机 Windows Python 缺依赖时，也可从开发环境手册指定的已有 WSL2 Docker 镜像执行这个 Python 入口，可用下文的 WSL2 命令，在没有网络的容器里完成签名和验包。 [本地开发环境手册](../development/local-dev-environments.md)

```powershell
# $runtimeDir 和 $wecomDir 若是同一组合批次，只需要传一次 --artifacts。
$publishArgs = @(
    'clients/agent-desktop/scripts/publish-runtime-release.py',
    '--root', $releaseRoot,
    '--approval', $approvalFile,
    '--signing-key', $signingKeyFile,
    '--plugin-trust', $pluginTrustFile
)
foreach ($directory in (@($runtimeDir, $wecomDir) | Select-Object -Unique)) {
    $publishArgs += @('--artifacts', $directory)
}
python.exe @publishArgs
if ($LASTEXITCODE -ne 0) { throw '签名发布失败，停止上传' }
```

如果 Windows Python 已具备依赖，上一组命令即可。也可以改用本机已有的 WSL2 Docker 开发镜像。这里的 `Ubuntu-22.04` 和 `aid-agent-api:latest` 是本机已验证的发行版和镜像。已用 Windows 入口成功后，无需再用 Docker 重签同一份索引。

```powershell
function Convert-ReleasePath([string]$file) {
    $windowsPath = (Resolve-Path -LiteralPath $file).Path
    $linuxPath = (wsl.exe -d Ubuntu-22.04 --exec wslpath -a $windowsPath).Trim()
    if ($LASTEXITCODE -ne 0 -or $linuxPath -notlike '/mnt/*') { throw '无法转换 WSL 路径' }
    return $linuxPath
}
$dockerArgs = @(
    'run', '--rm', '--network', 'none', '--entrypoint', 'python', '-w', '/app',
    '--mount', "type=bind,source=$(Convert-ReleasePath '.'),target=/app,readonly",
    '--mount', "type=bind,source=$(Convert-ReleasePath $releaseRoot),target=/publication",
    '--mount', "type=bind,source=$(Convert-ReleasePath $approvalFile),target=/approval.json,readonly",
    '--mount', "type=bind,source=$(Convert-ReleasePath $signingKeyFile),target=/signing-key.pem,readonly"
)
$deliveryArgs = @()
$slot = 0
foreach ($directory in (@($runtimeDir, $wecomDir) | Select-Object -Unique)) {
    $destination = "/delivery-$slot"
    $dockerArgs += @('--mount', "type=bind,source=$(Convert-ReleasePath $directory),target=$destination,readonly")
    $deliveryArgs += @('--artifacts', $destination)
    $slot++
}
$dockerArgs += @(
    'aid-agent-api:latest', 'clients/agent-desktop/scripts/publish-runtime-release.py',
    '--root', '/publication', '--approval', '/approval.json', '--signing-key', '/signing-key.pem',
    '--plugin-trust', '/app/configs/runtime-plugin-trust/acceptance-roots.json'
)
$dockerArgs += $deliveryArgs
wsl.exe -d Ubuntu-22.04 --exec docker @dockerArgs
if ($LASTEXITCODE -ne 0) { throw '签名发布失败，停止上传' }
```

发布器核对 EXE 与打包清单、插件发布者签名、条目的大小和 SHA-256，再生成对应目录。

```text
published/
  artifacts/<制品 SHA-256>
  indexes/acceptance/<租户 ID 的 SHA-256>.json
  versions/acceptance/<版本身份摘要>.json
```

``indexes`` 是设备当前看到的内容。``versions`` 是历史绑定记录，确保每个通道中的同版本始终指向同一份字节。正式通道分别使用 ``indexes/production``、``versions/production`` 和正式公钥。两种通道的签名信任独立。 [分发契约](../../system/runner-desktop-runtime-integration-contract.md#85-runtime-制品分发与更新索引-v1)

## 4. 上传暂存，先校验制品再切换索引

在 Windows 继续使用上一节的变量。上传目标为发布人员的私有暂存目录。

```powershell
$remoteStage = (ssh $remoteHost 'mktemp -d /var/tmp/aid-agent2-release-XXXXXXXX').Trim()
if ($LASTEXITCODE -ne 0 -or $remoteStage -notmatch '^/var/tmp/aid-agent2-release-[A-Za-z0-9]{8}$') {
    throw '无法创建 agent2 暂存目录'
}
scp -r (Join-Path $releaseRoot 'artifacts') (Join-Path $releaseRoot 'versions') "$($remoteHost):$remoteStage/"
if ($LASTEXITCODE -ne 0) { throw '上传制品或版本记录失败' }
scp $indexFile "$($remoteHost):$remoteStage/index.json"
if ($LASTEXITCODE -ne 0) { throw '上传签名索引失败' }
[pscustomobject]@{ Stage=$remoteStage; PreviousIndexSHA256=$previousHash; NewSequence=$sequence }
```

SSH 到 agent2，从 Bash 执行下列步骤。使用刚才打印的真实暂存目录和旧索引摘要。先确认第一节的 API 挂载和公钥检查通过。日常发布时 ``previous`` 是 64 位摘要。该租户首次发布时用 ``none``。

```bash
set -euo pipefail
stage='/var/tmp/aid-agent2-release-填写实际目录'
previous='填写 PreviousIndexSHA256'
root=/var/lib/aid-runtime-releases
[[ "$stage" =~ ^/var/tmp/aid-agent2-release-[A-Za-z0-9]{8}$ ]]
[[ "$previous" == none || "$previous" =~ ^[a-f0-9]{64}$ ]]
test -f "$stage/index.json"

# 使用 agent2 API 当前的验收公钥验签，通过后输出索引文件名与批准的制品摘要。
docker exec -i aid-agent-api2 python -c '
import base64, os, sys, time
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from src.local_tools.runtime_releases import index_path, parse_signed_index
root = Path(os.environ["RUNTIME_RELEASES_ROOT"])
assert (root / "indexes" / "acceptance").is_dir()
key = Ed25519PublicKey.from_public_bytes(base64.b64decode(os.environ["RUNTIME_RELEASES_ACCEPTANCE_PUBLIC_KEY"], validate=True))
_, index = parse_signed_index(sys.stdin.buffer.read(), key)
assert index.channel == "acceptance" and index.expires_at > time.time_ns() // 1_000_000
current = index_path(root, index.channel, index.tenant_id)
if current.exists():
    _, old = parse_signed_index(current.read_bytes(), key)
    assert old.channel == index.channel and old.tenant_id == index.tenant_id and old.sequence < index.sequence
print(current.name)
for entry in index.entries:
    print(entry.sha256)
' <"$stage/index.json" >"$stage/approved.txt"

read -r index_name <"$stage/approved.txt"
[[ "$index_name" =~ ^[a-f0-9]{64}\.json$ ]]
target="$root/indexes/acceptance/$index_name"

# 同一通道的发布串行切换，版本登记在该通道内共用。当前索引已变时重新同步并签名。
lock="$root/.acceptance-publish.lock"
sudo mkdir "$lock"
trap 'sudo rmdir "$lock"' EXIT
actual=none
if sudo test -f "$target"; then
  actual="$(sudo sha256sum "$target" | cut -d' ' -f1)"
fi
[[ "$actual" == "$previous" ]]

while read -r digest; do
  [[ "$digest" =~ ^[a-f0-9]{64}$ ]]
  from="$stage/artifacts/$digest"
  to="$root/artifacts/$digest"
  printf '%s  %s\n' "$digest" "$from" | sha256sum --check --status
  if ! sudo test -e "$to"; then
    sudo install -m 0644 "$from" "$to"
  fi
  printf '%s  %s\n' "$digest" "$to" | sudo sha256sum --check --status
done < <(tail -n +2 "$stage/approved.txt")

for binding in "$stage"/versions/acceptance/*.json; do
  [[ -f "$binding" ]] || continue
  name="$(basename "$binding")"
  [[ "$name" =~ ^[a-f0-9]{64}\.json$ ]]
  to="$root/versions/acceptance/$name"
  if sudo test -e "$to"; then
    sudo cmp -s "$binding" "$to"
  else
    sudo install -m 0644 "$binding" "$to"
  fi
done

# 索引是最后一步，在同一目录内原子切换。
candidate="$(sudo mktemp "$root/indexes/acceptance/.publish-XXXXXXXX")"
sudo install -m 0644 "$stage/index.json" "$candidate"
sudo mv -T "$candidate" "$target"
sudo cmp -s "$stage/index.json" "$target"
echo 'agent2 验收索引已激活'
```

这组命令为已部署的 agent2 追加发布。服务端验证的是原始签名字节。审批变化和 index 内容变更都通过构建机重新签名，避免在服务器直接编辑现行索引。多租户分发时逐份审批、签名并发布各自的索引。

## 5. 平时如何维护插件中心和 Runtime 更新

| 操作 | 修改批准 JSON 的方式 |
| --- | --- |
| 上架新插件 | 添加插件条目，使用清单里的 Provider ID，比如 ``ai.aidwork.wecom``。Runtime 识别为可安装，由用户确认首装。 |
| 发布插件补丁 | 用新版本条目替换原条目，保留仍需提供的其他组件。客户端按兼容性选每个插件的最高版本。用户打开插件自动升级后，已安装的旧版本才会升级。 |
| 发布 Runtime 补丁 | 把 Runtime 条目改成新的 ``2.0.x``，``id=runtime``、``install_mode=manual``。设置里的自动选项负责检查和下载，安装时由用户打开已校验的安装包。 |
| 续期、减少试点设备 | 更改 ``expires_at`` 或 ``device_ids``，用更高序号重新签名。未变的版本沿用原制品字节。 |
| 撤回某个版本 | 从新索引移除该条目，按更高序号发布。API 不再允许从这份索引下载它。已安装的客户端或插件会保留，需要修复时再发布更高的补丁版本。 |
| 暂停整个 catalog | 用更高序号发布空的 ``entries``。保留版本登记，恢复时继续递增序号。 |

兼容范围字段 ``min_runtime_version``、``max_runtime_version``、``min_host_version`` 按需要设置。Runtime 产品版本和 Host 返回的版本是两套编号。此次真机验收中，在界面显示 Runtime ``2.0.1`` 的同一安装包，Host 管理协议返回的版本为 ``0.2.25``，不要把产品版本或另一个 npm 包版本填入 ``min_host_version``。

只有带 agent2 验收公钥的 Runtime 才能验证该通道。此前普通验收包 2.0.0 缺少该公钥，需要先手动覆盖到带公钥的安装包。本次 2.0.1 的覆盖升级和企微 1.3.0 → 1.3.1 自动升级已做过配对保留及测试群发信验收。自动检查常规周期为 15 分钟，首次开启自动升级会触发检查。界面显示等待时，先看在途任务和安装状态，待操作结束后刷新插件中心。 [真机验收记录](../../plans/plan-runtime-console-updates.md#phase-5b-agent2-在线制品验收)

## 6. 发布后的检查

- agent2 的 ``/health`` 正常，API 仍有制品目录只读挂载。带已配对设备身份的 Runtime 能读取索引并验签。直接用未登录浏览器打开 ``/api/local-tools/runtime/releases/acceptance/index`` 预期得到 ``401``。直接访问 Nginx 的 ``/_aid_runtime_releases/<sha256>`` 预期得到 ``404``。
- 插件中心核对插件名、已安装及可升级版本。开关启用后观察下载安装，核对原启用状态。设置页另核对 Runtime 版本。公开发布前优先用一台试点设备验证。
- 遇到索引不可用，依次核对 API 挂载、发行公钥、通道、租户和设备范围、有效期及序号。只有某项下载失败时，核对文件名是否为其 SHA-256、Nginx 规则和 Host 的读权限。
- agent2 当前制品位置首 1 MiB 后按每连接 128 KiB/s 限速。约 128 MB 的 Runtime 下载可能需要十几分钟。日常维护保留批准文件、原始交付包和版本登记，便于复验、续期和撤回。
