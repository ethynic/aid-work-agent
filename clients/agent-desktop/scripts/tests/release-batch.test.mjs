import assert from 'node:assert/strict'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, utimesSync, writeFileSync } from 'node:fs'
import { execFileSync, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { tmpdir } from 'node:os'
import test from 'node:test'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../../..')
const script = resolve(root, 'clients/agent-desktop/scripts/release-batch.ps1')
const runPlan = (...args) => JSON.parse(execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-File', script, ...args, '-Plan'], { encoding: 'utf8', windowsHide: true }))
const registry = 'configs/runtime-plugin-trust/acceptance-roots.json'
const historicalRegistry = 'clients/runtime-plugin-packaging/trust/acceptance-roots.json'

test('release plan selects components independently and never edits versions or publisher history', () => {
  const trustRegistry = existsSync(resolve(root, registry)) ? registry : historicalRegistry
  const files = ['clients/agent-desktop/package.json', 'clients/agent-desktop/package-lock.json',
    'clients/boss-resume-assistant/package.json', 'clients/boss-resume-assistant/package-lock.json',
    trustRegistry]
  const before = files.map(file => readFileSync(resolve(root, file)))
  const boss = runPlan('-Component', 'Boss', '-Signer', 'C:/isolated-fixture/not-read.json', '-BossVersion', '1.2.3')
  assert.equal(boss.boss, true); assert.equal(boss.runtime, false)
  assert.equal(boss.versions.boss, '1.2.3'); assert.equal(boss.signing, 'external-stable')
  assert.ok(!boss.steps.includes('package-installer'), 'A plugin-only update must not require rebuilding the Runtime')
  const runtime = runPlan('-Component', 'Runtime', '-RuntimeVersion', '2.3.4')
  assert.equal(runtime.runtime, true); assert.equal(runtime.boss, false)
  assert.equal(runtime.versions.runtime, '2.3.4')
  assert.equal(runtime.batchOutputDirectory, resolve(runtime.outputDirectory, 'runtime', '2.3.4'))
  assert.equal(resolve(runtime.trustRoots), resolve(root, trustRegistry))
  assert.ok(!runtime.steps.includes('sign-plugin'), 'Runtime-only packaging must not replace the BOSS signer or package')
  const unsigned = runPlan('-Component', 'Runtime', '-Profile', 'production', '-TrustRoots', 'C:/isolated-fixture/public-roots.json', '-Unsigned')
  assert.equal(unsigned.runtimeSigning, 'unsigned', 'Windows signing may be omitted explicitly without changing the product profile')
  const both = runPlan('-Signer', 'C:/isolated-fixture/not-read.json', '-RuntimeVersion', '2.3.4', '-BossVersion', '1.2.3')
  assert.deepEqual(both.versions, { runtime: '2.3.4', boss: '1.2.3' }, 'Component versions do not have to move together')
  files.forEach((file, i) => assert.deepEqual(readFileSync(resolve(root, file)), before[i], 'Plan must return before package writes or trust registration'))
})

test('packaging an older source uses the registry from that archive', () => {
  const workspace = mkdtempSync(resolve(tmpdir(), 'aid-release-archived-roots-'))
  try {
    const archivedScript = resolve(workspace, 'clients/agent-desktop/scripts/release-batch.ps1')
    mkdirSync(dirname(archivedScript), { recursive: true })
    writeFileSync(archivedScript, readFileSync(script))
    for (const directory of ['agent-desktop', 'boss-resume-assistant', 'wecom-cli']) {
      const manifest = resolve(workspace, 'clients', directory, 'package.json')
      mkdirSync(dirname(manifest), { recursive: true })
      writeFileSync(manifest, '{"version":"1.2.3"}')
    }
    const historical = resolve(workspace, historicalRegistry)
    mkdirSync(dirname(historical), { recursive: true })
    writeFileSync(historical, '{}')
    const plan = JSON.parse(execFileSync('powershell.exe', [
      '-NoProfile', '-NonInteractive', '-File', archivedScript, '-Component', 'Runtime', '-WorkspacePrepared', '-Plan',
    ], { encoding: 'utf8', windowsHide: true }))
    assert.equal(resolve(plan.trustRoots), historical)
  } finally { rmSync(workspace, { recursive: true, force: true }) }
})

test('acceptance plugins share a fixed build-machine signer while production requires its own', () => {
  const local = mkdtempSync(resolve(tmpdir(), 'aid-release-localappdata-'))
  try {
    const run = (...args) => spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-File', script, ...args], {
      encoding: 'utf8', windowsHide: true, env: { ...process.env, LOCALAPPDATA: local },
    })
    const plan = run('-Component', 'Boss', '-Plan')
    assert.equal(plan.status, 0, plan.stderr)
    assert.equal(JSON.parse(plan.stdout).signing, 'external-stable', 'Planning must work before the signer is provisioned')
    const missing = run('-Component', 'Boss')
    assert.notEqual(missing.status, 0)
    assert.match(missing.stderr, /acceptance-cli-v1[\\/]signer\.json/)

    const signer = resolve(local, 'AidWorkBuild/signers/acceptance-cli-v1/signer.json')
    mkdirSync(dirname(signer), { recursive: true })
    writeFileSync(signer, '{}')
    const override = run('-Component', 'Boss', '-Signer', resolve(local, 'explicit-missing.json'))
    assert.notEqual(override.status, 0)
    assert.match(override.stderr, /explicit-missing\.json/, 'A bad explicit path must never fall back to the default signer')
    const wecom = run('-Component', 'Wecom', '-LocaldbPythonDirectory', resolve(local, 'missing-python'))
    assert.notEqual(wecom.status, 0)
    assert.match(wecom.stderr, /prepare-localdb\.py/, 'WeCom resolves the same signer and gives a recovery command for missing Python')
    const production = run('-Component', 'Boss', '-Profile', 'production', '-TrustRoots', 'C:/fixture/roots.json', '-Plan')
    assert.notEqual(production.status, 0)
    assert.match(production.stderr, /-Signer/, 'A configured acceptance signer cannot silently sign a production release')
  } finally { rmSync(local, { recursive: true, force: true }) }
})

test('production runtime verifies the selected profile even when it does not build a plugin', () => {
  const production = runPlan('-Component', 'Runtime', '-Profile', 'production', '-TrustRoots', 'C:/isolated-fixture/public-roots.json')
  assert.equal(production.profile, 'production')
  assert.doesNotMatch(readFileSync(script, 'utf8'), /@\('run',\s*'runtime:verify'\)/, 'A production-only batch must not run the verifier whose default directory is acceptance; packaging already verifies its exact output')
  const packager = readFileSync(resolve(root, 'clients/agent-desktop/scripts/package-runtime-win.mjs'), 'utf8')
  assert.match(packager, /\['scripts\/verify-runtime-package\.mjs', output\]/, 'The selected profile is checked by the existing package command')
})

test('WeCom delivery is independent of BOSS and can include its required Runtime', () => {
  const args = ['-Signer', 'C:/isolated-fixture/not-read.json', '-WecomVersion', '3.4.5']
  const plugin = runPlan('-Component', 'Wecom', ...args)
  assert.equal(plugin.wecom, true); assert.equal(plugin.runtime, false); assert.equal(plugin.boss, false)
  assert.equal(plugin.wecomVersion, '3.4.5'); assert.equal(plugin.releaseId, 'wecom-3.4.5')
  assert.equal(plugin.batchOutputDirectory, resolve(plugin.outputDirectory, 'wecom', '3.4.5'))
  assert.ok(!plugin.steps.includes('boss-build'))
  const pair = runPlan('-Component', 'RuntimeWecom', '-RuntimeVersion', '4.5.6', ...args)
  assert.equal(pair.runtime, true); assert.equal(pair.boss, false)
  assert.ok(pair.steps.includes('verify-target-runtime'))
  assert.equal(pair.isolated, true)
  assert.ok(!pair.outputDirectory.includes('clients/release'), 'Deliveries must not pollute the development workspace')
  const defaults = runPlan('-Component', 'RuntimeWecom', '-Signer', 'C:/isolated-fixture/not-read.json')
  assert.equal(defaults.versions.runtime, null)
  assert.equal(defaults.wecomVersion, null)
  assert.equal(defaults.releaseId, null, 'Plan must not mistake uncommitted workspace versions for isolated SourceRef input')
  assert.match(defaults.versionDefaults, /SourceRef/)
})

test('All plans an installer and four independently versioned plugins under combined', () => {
  const all = runPlan('-Component', 'All', '-RuntimeVersion', '1.2.3', '-BossVersion', '2.3.4', '-WecomVersion', '3.4.5',
    '-WeixinVersion', '4.5.6', '-BrowserVersion', '5.6.7')
  assert.equal(all.runtime && all.boss && all.wecom && all.weixin && all.browser, true)
  assert.deepEqual(all.releaseIds, { boss: 'boss-2.3.4', wecom: 'wecom-3.4.5', weixin: 'weixin-4.5.6', browser: 'browser-5.6.7' })
  assert.equal(all.steps.filter(step => step === 'package-installer').length, 1)
  assert.ok(all.steps.includes('verify-target-runtime'))
  assert.match(all.outputDirectory, /[\\/]AID-Work-Releases$/)
  assert.equal(all.batchOutputDirectory, resolve(all.outputDirectory, 'combined'))
  assert.ok(!all.outputDirectory.startsWith(process.env.LOCALAPPDATA + '\\AidWorkBuild'))
  const deferred = runPlan('-Component', 'All', '-SourceRef', 'another-commit')
  assert.equal(deferred.versions.boss, null, 'The checkout version must not masquerade as the selected SourceRef version')
  assert.deepEqual(deferred.releaseIds, { boss: null, wecom: null, weixin: null, browser: null })
  const production = runPlan('-Component', 'All', '-Profile', 'production', '-Signer', 'C:/fixture/production-signer.json',
    '-TrustRoots', 'C:/fixture/production-roots.json')
  assert.equal(production.runtime && production.boss && production.wecom, true)
  assert.equal(production.weixin || production.browser, false, 'The existing production All command still plans its three registered components')

  const output = resolve(tmpdir(), 'aid release output')
  const before = existsSync(output)
  const boss = runPlan('-Component', 'Boss', '-OutputDirectory', output, '-TargetRuntimeResources', resolve(tmpdir(), 'target'))
  assert.equal(boss.outputDirectory, output, 'Explicit delivery directories must survive planning with spaces')
  assert.equal(boss.batchOutputDirectory, resolve(output, 'boss'))
  assert.ok(boss.steps.includes('verify-target-runtime'), 'Single BOSS can check the customer Runtime without building another')
  for (const component of ['Weixin', 'Browser']) {
    const plan = runPlan('-Component', component, '-OutputDirectory', output)
    assert.equal(plan.batchOutputDirectory, resolve(output, component.toLowerCase()))
    assert.equal(plan.runtime || plan.boss || plan.wecom, false)
    assert.deepEqual(Object.keys(plan.releaseIds), [component.toLowerCase()])
  }
  assert.equal(existsSync(output), before, 'Plan never creates the delivery directory')
})

test('WeCom day preflight preserves Python timezone quotes through PowerShell -File', () => {
  const home = mkdtempSync(resolve(tmpdir(), 'aid-wecom-day-preflight-'))
  try {
    const batch = readFileSync(script, 'utf8')
    const line = batch.split(/\r?\n/).find(value => value.includes('$dayProbe = &'))
    assert.ok(line, 'The release entry must check the packaged Python timezone capability')
    // Use the build machine Python and replace only the timezone lookup: this checks
    // PowerShell argument transport without requiring the release OCR asset in CI.
    const command = line.replace('from zoneinfo import ZoneInfo', 'from builtins import str as ZoneInfo')
    assert.notEqual(command, line, 'The preflight must still call ZoneInfo')
    const fixture = resolve(home, 'preflight.ps1')
    writeFileSync(fixture, [
      '$LocaldbPythonDirectory = Split-Path -Parent (Get-Command python.exe).Source',
      command,
      "if ($LASTEXITCODE -ne 0 -or $dayProbe -notmatch 'TZDATA_OK') { exit 1 }",
    ].join('\r\n') + '\r\n')
    const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-File', fixture], { encoding: 'utf8', windowsHide: true })
    assert.equal(result.status, 0, result.stderr)
  } finally { rmSync(home, { recursive: true, force: true }) }
})

test('isolated source extraction preserves real git archive Chinese filenames and bytes', () => {
  const home = mkdtempSync(resolve(tmpdir(), 'aid-release-unicode-'))
  try {
    const source = resolve(home, 'source'), target = resolve(home, 'target'), archive = resolve(home, 'source.tar')
    mkdirSync(resolve(source, '文档'), { recursive: true }); mkdirSync(target)
    const content = Buffer.from('机器人 Markdown 通知与附件')
    writeFileSync(resolve(source, '文档/读取说明.md'), content)
    const git = args => execFileSync('git', ['-C', source, ...args], { windowsHide: true, stdio: 'pipe' })
    git(['init']); git(['add', '.']); git(['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'fixture'])
    git(['archive', '--format=tar', `--output=${archive}`, 'HEAD'])
    const extraction = readFileSync(script, 'utf8').match(/function Expand-SourceArchive \{[\s\S]*?\r?\n\}/)?.[0]
    assert.ok(extraction, 'Exercise the production extraction function, including its encoding choice')
    const literal = text => `'${text.replaceAll("'", "''")}'`
    execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', `${extraction}\nExpand-SourceArchive ${literal(archive)} ${literal(target)}`], { windowsHide: true, stdio: 'pipe' })
    assert.deepEqual(readFileSync(resolve(target, '文档/读取说明.md')), content)
    assert.match(readFileSync(script, 'utf8'), /\$isolatedRoot = Join-Path \$env:TEMP/, 'The production dependency build must use the tested Temp area; final deliveries use AidWorkBuild')
    const dependency = resolve(target, 'clients/shared/native-input'), link = resolve(target, 'clients/shared/node_modules/@aid/native-input')
    mkdirSync(dependency, { recursive: true }); mkdirSync(dirname(link), { recursive: true })
    writeFileSync(resolve(dependency, 'package.json'), '{}')
    symlinkSync(dependency, link, 'junction')
    assert.equal(existsSync(resolve(link, 'package.json')), true, 'A clean build must resolve npm workspace dependencies through real junctions')
  } finally { rmSync(home, { recursive: true, force: true }) }
})

test('agent2 is explicit and acceptance-only, and planning requires no keys or valid SourceRef', () => {
  const home = mkdtempSync(resolve(tmpdir(), 'aid-release-publish-plan-'))
  try {
    const output = resolve(home, 'would-be output')
    const defaultKey = resolve(home, 'AidWorkBuild/release-channels/agent2-acceptance/runtime-release-public-key.json')
    const run = (...args) => spawnSync('powershell.exe', [
      '-NoProfile', '-NonInteractive', '-File', script, '-SourceRef', 'invalid-for-this-fixture', '-OutputDirectory', output, ...args,
    ], { encoding: 'utf8', windowsHide: true, env: { ...process.env, LOCALAPPDATA: home } })
    const plan = (...args) => {
      const result = run(...args, '-Plan')
      assert.equal(result.status, 0, result.stderr)
      return JSON.parse(result.stdout)
    }
    const local = plan('-Component', 'Runtime')
    assert.equal(local.publishTo, null)
    assert.equal(local.onlineReleaseTrust, false)
    assert.ok(!local.steps.includes('publish-agent2'))
    const online = plan('-Component', 'Runtime', '-PublishTo', 'agent2', '-PublishIdentityFile', resolve(home, 'no SSH key'))
    assert.equal(online.publishTo, 'agent2')
    assert.equal(resolve(online.releasePublicKeyFile), defaultKey)
    assert.deepEqual(online.steps.slice(-2), ['delivery-zip', 'publish-agent2'])
    const explicitKey = resolve(home, 'explicit public key.json')
    assert.equal(plan('-Component', 'Runtime', '-PublishTo', 'agent2', '-ReleasePublicKeyFile', explicitKey).releasePublicKeyFile, explicitKey)
    assert.equal(plan('-Component', 'Wecom', '-PublishTo', 'agent2').onlineReleaseTrust, false)
    assert.equal(existsSync(output), false)
    for (const mode of [[], ['-Plan']]) {
      const rejected = run('-Component', 'Runtime', '-Profile', 'production', '-PublishTo', 'agent2', ...mode)
      assert.notEqual(rejected.status, 0)
      assert.match(rejected.stderr, /-PublishTo agent2.*acceptance/)
    }
    assert.notEqual(run('-Component', 'Runtime', '-PublishTo', 'production', '-Plan').status, 0)
    assert.notEqual(run('-Component', 'Runtime', '-PublishIdentityFile', 'unused', '-Plan').status, 0)
    const missing = run('-Component', 'Runtime', '-PublishTo', 'agent2')
    assert.notEqual(missing.status, 0)
    assert.match(missing.stderr, /runtime-release-public-key\.json/)
  } finally { rmSync(home, { recursive: true, force: true }) }
})

test('the Windows batch entry publishes only the verified current delivery through the current publisher', () => {
  const home = mkdtempSync(resolve(tmpdir(), 'aid-release-publish-'))
  try {
    const fixtureRepo = resolve(home, 'current worktree'), temp = resolve(home, 'isolated temp')
    mkdirSync(fixtureRepo); mkdirSync(temp)
    const put = (path, content) => {
      mkdirSync(dirname(path), { recursive: true })
      writeFileSync(path, content)
    }
    for (const directory of ['agent-desktop', 'boss-resume-assistant', 'wecom-cli']) {
      put(resolve(fixtureRepo, 'clients', directory, 'package.json'), '{"version":"1.2.3"}')
    }
    const releaseScript = resolve(fixtureRepo, 'clients/agent-desktop/scripts/release-batch.ps1')
    const publisher = resolve(fixtureRepo, 'clients/agent-desktop/scripts/publish-agent2-runtime-release.ps1')
    put(releaseScript, "throw 'historical batch script must be overlaid'")
    put(publisher, "throw 'historical publisher must not run'")
    const git = args => execFileSync('git', ['-C', fixtureRepo, ...args], { encoding: 'utf8', windowsHide: true, stdio: 'pipe' })
    git(['init']); git(['add', '.']); git(['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'older source'])
    const oldCommit = git(['rev-parse', 'HEAD']).trim()
    for (const directory of ['weixin-cli', 'browser-provider']) {
      put(resolve(fixtureRepo, 'clients', directory, 'package.json'), '{"version":"1.2.3"}')
    }
    git(['add', 'clients/weixin-cli', 'clients/browser-provider'])
    git(['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'new provider sources'])
    const withNewProviders = git(['rev-parse', 'HEAD']).trim()
    put(resolve(fixtureRepo, 'clients/agent-desktop/package.json'), '{"version":"9.9.9"}')

    const source = readFileSync(script, 'utf8')
    const overlay = source.match(/foreach \(\$relative in @\(([^)\r\n]+)\)\)/)?.[1]
    const writeUtf8 = source.match(/function Write-Utf8 \{[\s\S]*?\r?\n\}/)?.[0]
    assert.ok(overlay && writeUtf8)
    for (const [, file] of overlay.matchAll(/'([^']+)'/g)) {
      put(resolve(fixtureRepo, file), readFileSync(resolve(root, file)))
    }
    const startBuild = source.indexOf('Set-Location -LiteralPath $repo')
    const finalZip = source.indexOf("Write-Host '[stage 9]")
    const checkZip = source.indexOf('$zip = [IO.Compression.ZipFile]::OpenRead($zipPath)')
    assert.ok(startBuild > 0 && finalZip > startBuild && checkZip > finalZip)
    // Substitute only package production. Use real Git isolation, PowerShell child, ZIP
    // compression and validation, and the parent receipt/publisher call.
    const testInputs = [
      writeUtf8,
      "Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1')",
      "if ($env:AID_RELEASE_FIXTURE_CASE -eq 'artifact-failed') { throw 'fixture package verification failed' }",
      "if ($env:AID_RELEASE_FIXTURE_CASE -eq 'wrong-version') { $releaseRoot = Join-Path (Split-Path -Parent $releaseRoot) '9.9.9' }",
      '$sourceBaseCommit = $SourceCommit',
      "$deliveryRoot = Join-Path $releaseRoot 'current batch'",
      '$zipPath = "$deliveryRoot.zip"',
      'New-Item -ItemType Directory -Path $deliveryRoot | Out-Null',
      '$parts = @($providers)',
      "if ($includeRuntime) { $parts += 'runtime' }",
      'foreach ($part in $parts) {',
      '    $target = Join-Path $deliveryRoot $part',
      '    New-Item -ItemType Directory -Path $target | Out-Null',
      '    Write-Utf8 (Join-Path $target "fixture-artifact.txt") "current artifact bytes for $part"',
      "    if ($part -ne 'runtime') { Write-Utf8 (Join-Path $target 'signer-path.txt') $pluginSigners[$pluginDefinitions[$part].signer] }",
      '}',
      "Write-Utf8 (Join-Path $deliveryRoot 'configured-public-key.txt') $ReleasePublicKeyFile",
      '',
    ].join('\r\n')
    const corruptZip = "if ($env:AID_RELEASE_FIXTURE_CASE -eq 'zip-failed') { [IO.File]::WriteAllText($zipPath, 'bad ZIP bytes') }\r\n"
    put(releaseScript, source.slice(0, startBuild) + testInputs + source.slice(finalZip, checkZip) + corruptZip + source.slice(checkZip))
    put(publisher, [
      'param([string[]]$Artifacts, [string]$IdentityFile)',
      '$record = @{ artifacts = @($Artifacts); identityFile = $IdentityFile } | ConvertTo-Json -Compress',
      '[IO.File]::WriteAllText($env:AID_RELEASE_FIXTURE_PUBLISH_RECORD, $record)',
      "if ($env:AID_RELEASE_FIXTURE_CASE -eq 'publish-failed') { exit 23 }",
      "if ($env:AID_RELEASE_FIXTURE_CASE -eq 'cleanup-warning') { & powershell.exe -NoProfile -Command 'exit 7'; Write-Warning 'fixture cleanup failed' }",
      '',
    ].join('\r\n'))
    const key = resolve(home, 'AidWorkBuild/release-channels/agent2-acceptance/runtime-release-public-key.json')
    put(key, '{}')
    const fixtureSigners = {}
    for (const signer of ['cli', 'weixin', 'browser']) {
      fixtureSigners[signer] = resolve(home, 'AidWorkBuild/signers', 'acceptance-' + signer + '-v1', 'signer.json')
      put(fixtureSigners[signer], '{}')
    }
    const identityFile = resolve(home, 'optional SSH identity')
    const run = (scenario, { component = 'Runtime', version = '1.2.3', ref = oldCommit, args = [] } = {}) => {
      const output = resolve(home, scenario, 'output')
      const category = component === 'Both' ? 'combined' : component.toLowerCase()
      const deliveryRoot = category === 'combined' ? resolve(output, category) : resolve(output, category, version)
      const current = resolve(deliveryRoot, 'current batch')
      const foreign = resolve(deliveryRoot, 'newer unrelated batch')
      put(resolve(foreign, 'foreign.txt'), 'do not publish this unrelated delivery')
      put(foreign + '.zip', 'unrelated ZIP')
      put(foreign + '.zip.sha256', 'unrelated checksum')
      const future = new Date(Date.now() + 86400 * 1000)
      utimesSync(foreign, future, future)
      const recordPath = resolve(home, scenario, 'publish.json')
      const child = spawnSync('powershell.exe', [
        '-NoProfile', '-NonInteractive', '-File', releaseScript, '-Component', component, '-SourceRef', ref,
        '-OutputDirectory', output, ...args,
      ], {
        encoding: 'utf8', windowsHide: true, timeout: 45_000,
        env: { ...process.env, LOCALAPPDATA: home, TEMP: temp, TMP: temp, AID_RELEASE_FIXTURE_CASE: scenario,
          AID_RELEASE_FIXTURE_PUBLISH_RECORD: recordPath },
      })
      assert.ifError(child.error)
      const record = existsSync(recordPath) ? JSON.parse(readFileSync(recordPath, 'utf8')) : null
      return { ...child, record, current }
    }
    const verifyLocalDelivery = ({ current }, parts = ['runtime']) => {
      const checksums = readFileSync(resolve(current, 'SHA256SUMS.txt'), 'utf8')
      const zipEntries = JSON.parse(execFileSync('python.exe', ['-c',
        'import json, sys, zipfile; print(json.dumps(zipfile.ZipFile(sys.argv[1]).namelist()))', current + '.zip'], { encoding: 'utf8' }))
      for (const part of parts) {
        const name = part + '/fixture-artifact.txt'
        const digest = createHash('sha256').update(readFileSync(resolve(current, name))).digest('hex')
        assert.ok(checksums.includes(digest + '  ' + name))
        assert.ok(zipEntries.includes(name), 'The outer ZIP must preserve component-relative paths')
      }
      const expected = createHash('sha256').update(readFileSync(current + '.zip')).digest('hex')
      assert.equal(readFileSync(current + '.zip.sha256', 'utf8').split(' ')[0], expected)
    }

    const local = run('local')
    assert.equal(local.status, 0, local.stderr)
    assert.equal(local.record, null)
    assert.equal(readFileSync(resolve(local.current, 'configured-public-key.txt'), 'utf8'), '')
    verifyLocalDelivery(local)

    const success = run('success', { args: ['-PublishTo', 'agent2', '-PublishIdentityFile', identityFile] })
    assert.equal(success.status, 0, success.stderr)
    assert.deepEqual(success.record, { artifacts: [success.current], identityFile })
    assert.equal(resolve(readFileSync(resolve(success.current, 'configured-public-key.txt'), 'utf8')), key)
    verifyLocalDelivery(success)

    const explicit = run('explicit', { version: '2.3.4', args: ['-RuntimeVersion', '2.3.4', '-PublishTo', 'agent2'] })
    assert.equal(explicit.status, 0, explicit.stderr)
    assert.deepEqual(explicit.record.artifacts, [explicit.current])
    verifyLocalDelivery(explicit)

    const plugin = run('plugin', { component: 'Boss', args: ['-PublishTo', 'agent2'] })
    assert.equal(plugin.status, 0, plugin.stderr)
    assert.deepEqual(plugin.record.artifacts, [plugin.current])
    assert.equal(readFileSync(resolve(plugin.current, 'configured-public-key.txt'), 'utf8'), '')
    verifyLocalDelivery(plugin, ['boss'])
    assert.equal(readFileSync(resolve(plugin.current, 'boss/signer-path.txt'), 'utf8'), fixtureSigners.cli)

    const combined = run('combined', { component: 'Both' })
    assert.equal(combined.status, 0, combined.stderr)
    assert.equal(combined.record, null)
    verifyLocalDelivery(combined, ['runtime', 'boss'])

    for (const component of ['Weixin', 'Browser']) {
      const provider = component.toLowerCase()
      const unavailable = run('missing-' + provider, { component })
      assert.notEqual(unavailable.status, 0)
      assert.match(unavailable.stderr, new RegExp("SourceRef.*" + provider))
      const plugin = run(provider, { component, ref: withNewProviders })
      assert.equal(plugin.status, 0, plugin.stderr)
      assert.equal(plugin.record, null)
      verifyLocalDelivery(plugin, [provider])
      assert.equal(readFileSync(resolve(plugin.current, provider, 'signer-path.txt'), 'utf8'), fixtureSigners[provider])
    }

    for (const scenario of ['artifact-failed', 'zip-failed']) {
      const failed = run(scenario, { args: ['-PublishTo', 'agent2'] })
      assert.notEqual(failed.status, 0)
      assert.equal(failed.record, null)
      assert.equal(existsSync(failed.current + '.zip.sha256'), false)
    }

    const wrongVersion = run('wrong-version', { args: ['-PublishTo', 'agent2'] })
    assert.notEqual(wrongVersion.status, 0)
    assert.equal(wrongVersion.record, null)
    verifyLocalDelivery({ current: resolve(dirname(dirname(wrongVersion.current)), '9.9.9', 'current batch') })

    const failedPublish = run('publish-failed', { args: ['-PublishTo', 'agent2'] })
    assert.notEqual(failedPublish.status, 0)
    assert.deepEqual(failedPublish.record.artifacts, [failedPublish.current])
    assert.match(failedPublish.stderr, /publish-agent2-runtime-release\.ps1/)
    assert.match(failedPublish.stderr, /23/)
    verifyLocalDelivery(failedPublish)

    const cleanupWarning = run('cleanup-warning', { args: ['-PublishTo', 'agent2'] })
    assert.equal(cleanupWarning.status, 0, cleanupWarning.stderr)
    assert.deepEqual(cleanupWarning.record.artifacts, [cleanupWarning.current])
    assert.match(cleanupWarning.stdout, /fixture cleanup failed/)
  } finally { rmSync(home, { recursive: true, force: true }) }
})
