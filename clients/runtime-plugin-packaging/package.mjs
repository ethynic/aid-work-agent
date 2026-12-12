import { createHash, createPrivateKey, createPublicKey, generateKeyPairSync, sign } from 'node:crypto'
import { cpSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { basename, dirname, join, relative, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import { fileURLToPath } from 'node:url'
import canonicalize from 'canonicalize'
import yazl from 'yazl'
import { assertUnusedAcceptanceTestKeyId } from '../agent-desktop/scripts/prepare-runtime.mjs'

const root = dirname(fileURLToPath(import.meta.url))
const clients = resolve(root, '..')
export const definitions = {
  boss: { directory: 'boss-resume-assistant', display_name: 'BOSS 招聘', assets: ['scripts'], ocr: false },
  weixin: { directory: 'weixin-cli', display_name: '微信', assets: ['drivers/ps1'] },
  wecom: { directory: 'wecom-cli', display_name: '企业微信', assets: ['drivers'], localdbPython: true },
  browser: { directory: 'browser-provider', display_name: '浏览器', assets: ['licenses'] },
  zhaopin: { directory: 'zhaopin-cli', display_name: '智联招聘', dist: 'dist', assets: [] },
}
const defaultProviders = ['boss', 'weixin', 'wecom']
export const sha256 = bytes => createHash('sha256').update(bytes).digest('hex')

export function filesUnder(directory, prefix = '') {
  const files = []
  for (const name of readdirSync(directory).sort()) {
    const path = join(directory, name)
    const stat = lstatSync(path)
    if (stat.isSymbolicLink() || (!stat.isDirectory() && !stat.isFile())) throw new Error('Distribution contains links or special files')
    const relative = prefix + name
    if (stat.isDirectory()) files.push(...filesUnder(path, relative + '/'))
    else files.push({ path: relative, size: stat.size, sha256: sha256(readFileSync(path)) })
  }
  return files
}

export function zipBytes(entries) {
  return new Promise((accept, reject) => {
    const zip = new yazl.ZipFile()
    const chunks = []
    zip.outputStream.on('data', data => chunks.push(data))
    zip.outputStream.on('error', reject)
    zip.outputStream.on('end', () => accept(Buffer.concat(chunks)))
    for (const [name, bytes] of entries) zip.addBuffer(bytes, name, { mtime: new Date('2026-01-01T00:00:00Z'), mode: 0o100644 })
    zip.end()
  })
}

export async function createOfflinePackage(payload, manifest, metadata, privateKey) {
  const key = createPrivateKey(privateKey)
  if (key.asymmetricKeyType !== 'ed25519') throw new Error('Release signer must use Ed25519')
  const unsigned = {
    envelope_version: 1,
    provider_release_id: metadata.release_id,
    provider_id: manifest.provider_id,
    provider_version: manifest.provider_version,
    platform: 'win32', arch: 'x64', package_format: 'zip', package_size: payload.length,
    package_digest: 'sha256:' + sha256(payload),
    manifest_digest: 'sha256:' + sha256(Buffer.from(canonicalize(manifest))),
    min_runtime_version: '0.2.14', max_runtime_version: null,
    publisher_key_id: metadata.key_id, signature_algorithm: 'Ed25519', created_at: metadata.created_at,
  }
  const envelope = { ...unsigned, signature: 'base64:' + sign(null, Buffer.from(canonicalize(unsigned)), key).toString('base64') }
  const archive = await zipBytes([['envelope.json', Buffer.from(JSON.stringify(envelope))], ['payload.zip', payload]])
  return { envelope, archive }
}

/** Copy approved script assets and require the BOSS native dependencies before staging any files. */
export function copyProviderScriptAssets(name, source, target) {
  const dependencies = name === 'boss' ? ['BossPhysicalInput.cs', 'BossWindowExperiment.cs'] : []
  for (const file of dependencies) if (!existsSync(join(source, file))) throw new Error(`BOSS input dependency missing: ${file}`)
  mkdirSync(target)
  for (const file of readdirSync(source).filter(file => file.endsWith('.ps1') || dependencies.includes(file))) cpSync(join(source, file), join(target, file))
}

/** Local Python test runs must not change the signed driver payload. */
export function copyProviderDriverAssets(source, target) {
  cpSync(source, target, { recursive: true,
    filter: file => basename(file) !== '__pycache__' && !/\.(?:pyc|pyo)$/i.test(file) })
}

/** TypeScript leaves removed modules in dist; stage only files backed by current source. */
export function copyCurrentProviderDist(source, target, dist = 'dist/src') {
  const compiled = join(source, dist)
  cpSync(compiled, target, { recursive: true, filter: file => {
    if (lstatSync(file).isDirectory()) return true
    const path = relative(compiled, file).replace(/\\/g, '/')
    if (path.endsWith('.js')) return existsSync(join(source, 'src', path.replace(/\.js$/, '.ts')))
    return existsSync(join(source, 'src', path))
  } })
}

/**
 * 处理 Provider 对第一方原生输入共享包的依赖（`file:../shared/win32-native-input`）。
 * 临时 stage 不在仓库目录，相对路径无法解析；npm 对 file: 目录依赖创建的链接
 * （绝对路径）也无法随包分发。改为：npm pack 出 tgz 放进 stage，把 package.json
 * 的 spec 重写为 `file:./<tgz>`（不再生成链接，node_modules 是真实拷贝）。
 * 返回 null（未声明依赖）；否则返回 tgz 相对名（安装完成后需删除，不入 payload）。
 * 需要先构建共享包（dist/），因为 --ignore-scripts 不会执行 prepack。
 */
export function stageNativeInputDependency(source, stage, options = {}) {
  return stageSharedDependency(source, stage, options, 'win32-native-input')
}

function stageSharedDependency(source, stage, options, directory) {
  const pkgPath = join(stage, 'package.json')
  const pkg = JSON.parse(readFileSync(pkgPath, 'utf8'))
  const name = '@aid/' + directory
  const spec = pkg.dependencies?.[name]
  if (!spec) return null
  if (spec !== 'file:../shared/' + directory) throw new Error(`Unsupported ${name} dependency spec: ${spec}`)
  const origin = resolve(source, '../shared', directory)
  if (!existsSync(join(origin, 'dist/index.js'))) throw new Error(`Run npm --prefix clients/shared/${directory} build before packaging (dist/index.js missing)`)
  const metadata = JSON.parse(readFileSync(join(origin, 'package.json'), 'utf8'))
  const tarball = `aid-${directory}-${metadata.version}.tgz`
  // 每次从当前构建产物重新 pack 到临时目录（评审 P2）：同版本源码更新后，源码树残留的
  // 旧 tgz 不得混入发布——签名与摘要只能证明内容完整，证明不了内容是最新的。
  const npm = options.npm_cli && existsSync(options.npm_cli) ? options.npm_cli : 'npm'
  const node = options.node && existsSync(options.node) ? options.node : process.execPath
  const packDir = mkdtempSync(join(tmpdir(), 'aid-shared-pack-'))
  try {
    let cwd = origin
    if (pkg.dependencies['@aid/local-tool-host-core']) {
      cwd = join(packDir, directory)
      copyCurrentProviderDist(origin, join(cwd, 'dist'), 'dist')
      if (directory === 'local-tool-host-core') {
        // Core 在仓库内指向兄弟目录。分发时复用顶层刚打好的同版本原生包。
        const native = JSON.parse(readFileSync(join(origin, '../win32-native-input/package.json'), 'utf8'))
        if (metadata.dependencies[native.name] !== 'file:../win32-native-input' || !pkg.dependencies[native.name]) {
          throw new Error('Missing shared native dependency for Host Core')
        }
        metadata.dependencies[native.name] = native.version
      }
      writeFileSync(join(cwd, 'package.json'), JSON.stringify(metadata))
    }
    execFileSync(node, [npm, 'pack', '--ignore-scripts', '--no-audit', '--no-fund', `--pack-destination=${packDir}`], { cwd, timeout: 60000, stdio: 'pipe' })
    const produced = join(packDir, tarball)
    if (!existsSync(produced)) throw new Error(`npm pack did not produce ${tarball}`)
    cpSync(produced, join(stage, tarball))
  } finally { rmSync(packDir, { recursive: true, force: true }) }
  pkg.dependencies[name] = `file:./${tarball}`
  writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + '\n')
  return tarball
}

async function buildProvider(name, options, signer) {
  const definition = definitions[name]
  if (!definition) throw new Error('Unknown first-party Provider')
  const source = join(clients, definition.directory)
  const dist = definition.dist ?? 'dist/src'
  const entry = dist + '/cli/index.js'
  if (!existsSync(join(source, entry))) throw new Error('Build Provider before packaging')
  const stage = mkdtempSync(join(tmpdir(), 'aid-provider-package-'))
  try {
    if (['wecom','weixin','zhaopin'].includes(name)) copyCurrentProviderDist(source, join(stage, dist), dist)
    else cpSync(join(source, dist), join(stage, dist), { recursive: true })
    for (const assets of definition.assets) {
      // BOSS needs approved PowerShell drivers, not developer live probes.
      if (assets === 'scripts') {
        copyProviderScriptAssets(name, join(source, assets), join(stage, assets))
      } else copyProviderDriverAssets(join(source, assets), join(stage, assets))
    }
    if (definition.localdbPython) {
      const localdb = resolve(options.localdb_python ?? join(root, 'assets/localdb-python-final'))
      if (!existsSync(join(localdb, 'python.exe')) || existsSync(join(localdb, 'pyvenv.cfg')) || !existsSync(join(localdb, 'asset-provenance.json')) || !existsSync(join(localdb, 'msvcp140.dll')) || !existsSync(join(localdb, 'msvcp140_1.dll'))) throw new Error('Verified embedded local database Python with app-local CRT required')
      const provenance = JSON.parse(readFileSync(join(localdb, 'asset-provenance.json'), 'utf8'))
      const approved = JSON.parse(readFileSync(join(root, 'localdb-assets.lock.json'), 'utf8'))
      if (JSON.stringify(provenance) !== JSON.stringify(approved)) throw new Error('Local database Python provenance mismatch')
      const paths = filesUnder(localdb).map(file => file.path)
      if (paths.some(path => /(?:^|\/)(?:rapidocr|onnxruntime|PIL|pillow|opencv|cv2)(?:[\/._-]|$)/i.test(path))) throw new Error('Local database Python contains OCR dependencies')
      copyProviderDriverAssets(localdb, join(stage, 'localdb-python'))
      const env = { ...process.env }; delete env.PYTHONHOME; delete env.PYTHONPATH
      execFileSync(join(stage, 'localdb-python/python.exe'), ['-I', '-B', '-c',
        'from Crypto.Cipher import AES; import sqlite3; from zoneinfo import ZoneInfo; from datetime import datetime, timedelta; '
        + 'encrypted=AES.new(bytes(16),AES.MODE_CBC,bytes(16)).encrypt(bytes(16)); '
        + 'assert encrypted.hex()=="66e94bd4ef8a2c3b884cfa59ca342b2e"; '
        + 'assert AES.new(bytes(16),AES.MODE_CBC,bytes(16)).decrypt(encrypted)==bytes(16); '
        + 'tz=ZoneInfo("Asia/Shanghai"); start=datetime(2026,11,4,tzinfo=tz); '
        + 'end=(datetime(2026,11,4)+timedelta(days=1)).replace(tzinfo=tz); '
        + 'assert int(end.timestamp())-int(start.timestamp())==86400; print("WECOM_LOCALDB_BUNDLE_OK")'],
      { cwd: stage, env, timeout: 30000 })
    }
    cpSync(join(source, 'package.json'), join(stage, 'package.json'))
    cpSync(join(source, 'package-lock.json'), join(stage, 'package-lock.json'))
    const npm = options.npm_cli
    if (!npm || !existsSync(npm)) throw new Error('Pass --npm-cli with the build machine npm CLI path')
    // 首发原生输入共享包依赖：file: 相对路径在临时 stage 无法解析，重写为
    // 仓内 tgz（见 stageNativeInputDependency）；此时锁文件需要 npm 重新生成，
    // 用 install 而不是 ci（其余依赖仍按既有锁定版本解析）
    const tarballs = [stageNativeInputDependency(source, stage, options),
      stageSharedDependency(source, stage, options, 'local-tool-host-core')].filter(Boolean)
    execFileSync(options.node, [npm, tarballs.length ? 'install' : 'ci', '--omit=dev', '--ignore-scripts', '--no-audit', '--no-fund'], { cwd: stage, timeout: 120000, stdio: 'pipe' })
    for (const file of tarballs) rmSync(join(stage, file))
    // npm creates executable wrapper links; these are unnecessary in a node-entry distribution.
    rmSync(join(stage, 'node_modules/.bin'), { recursive: true, force: true })
    const pkg = JSON.parse(readFileSync(join(stage, 'package.json'), 'utf8'))
    delete pkg.scripts; delete pkg.devDependencies; delete pkg.bin
    pkg.engines = { node: '22.23.3' }
    writeFileSync(join(stage, 'package.json'), JSON.stringify(pkg, null, 2) + '\n')
    if (existsSync(join(source, 'provider-manifest.json'))) {
      const identity = JSON.parse(readFileSync(join(source, 'provider-manifest.json'), 'utf8'))
      identity.entrypoint = [entry, 'mcp', '--stdio']
      writeFileSync(join(stage, 'provider-manifest.json'), JSON.stringify(identity, null, 2) + '\n')
    }
    const reported = JSON.parse(execFileSync(options.node, [join(stage, entry), 'version', '--json'], { cwd: stage, timeout: 30000, encoding: 'utf8' }))
    const manifest = {
      ...reported, manifest_version: 1, display_name: definition.display_name, description: pkg.description,
      distribution: { platform: 'win32', arch: 'x64', node: { version: '22.23.3', modules_abi: '127' }, required_files: filesUnder(stage) },
    }
    writeFileSync(join(stage, 'runtime-manifest.json'), canonicalize(manifest) + '\n')
    const payload = await zipBytes(filesUnder(stage).map(file => [file.path, readFileSync(join(stage, file.path))]))
    const { envelope, archive } = await createOfflinePackage(payload, manifest, {
      release_id: options.release_id ? options.release_id + '-' + name : `dev-${name}-${pkg.version}-${sha256(payload).slice(0, 16)}`,
      key_id: signer.key_id, created_at: options.created_at ?? new Date().toISOString(),
    }, signer.private_key)
    const output = resolve(options.output ?? join(root, 'release'))
    mkdirSync(output, { recursive: true })
    const filename = join(output, `${name}-${pkg.version}${options.test ? '-dev' : ''}.aidplugin.zip`)
    if (existsSync(filename)) throw new Error('Release output already exists; do not overwrite immutable packages')
    writeFileSync(filename, archive, { flag: 'wx' })
    writeFileSync(filename + '.manifest.json', JSON.stringify(manifest, null, 2) + '\n', { flag: 'wx' })
    console.log(JSON.stringify({ provider: name, path: filename, size: archive.length, sha256: sha256(archive), tools: reported.tools.length, envelope }))
  } finally {
    if (dirname(stage) === resolve(tmpdir()) && stage.startsWith(join(resolve(tmpdir()), 'aid-provider-package-'))) rmSync(stage, { recursive: true, force: true })
  }
}

export async function main(argv) {
  const options = {}
  for (let index = 0; index < argv.length; index++) {
    const key = argv[index]
    if (key === '--test') { options.test = true; continue }
    const allowed = { '--provider': 'provider', '--node': 'node', '--npm-cli': 'npm_cli', '--localdb-python': 'localdb_python', '--output': 'output', '--signer': 'signer', '--release-id': 'release_id', '--created-at': 'created_at', '--test-key-id': 'test_key_id' }
    if (!Object.hasOwn(allowed, key) || !argv[index + 1]) throw new Error('Invalid packaging arguments')
    options[allowed[key]] = argv[++index]
  }
  let testKeyId
  if (options.test && !options.signer) {
    if (options.test_key_id && !/^aid-isolated-[a-z0-9-]{1,80}$/.test(options.test_key_id)) throw new Error('Invalid isolated test key id')
    testKeyId = assertUnusedAcceptanceTestKeyId(options.test_key_id ?? 'aid-isolated-dev-only')
  }
  if (!options.node || !existsSync(options.node)) throw new Error('Pass the approved fixed Node executable with --node')
  const nodeFacts = JSON.parse(execFileSync(options.node, ['-p', 'JSON.stringify({version:process.versions.node,abi:process.versions.modules,platform:process.platform,arch:process.arch})'], { encoding: 'utf8' }))
  if (nodeFacts.version !== '22.23.3' || nodeFacts.abi !== '127' || nodeFacts.platform !== 'win32' || nodeFacts.arch !== 'x64') throw new Error('Packaging requires approved Node 22.23.3 win32-x64 ABI127')
  let signer
  if (options.test && !options.signer) {
    const pair = generateKeyPairSync('ed25519')
    signer = { key_id: testKeyId, private_key: pair.privateKey.export({ format: 'pem', type: 'pkcs8' }) }
    const output = resolve(options.output ?? join(root, 'release'))
    mkdirSync(output, { recursive: true })
    const providers = options.provider === 'browser'
      ? ['ai.aidwork.browser']
      : options.provider === 'zhaopin' ? ['ai.aidwork.zhaopin-recruiting']
      : ['ai.aidwork.boss-recruiting', 'ai.aidwork.weixin', 'ai.aidwork.wecom']
    writeFileSync(join(output, 'ISOLATED-TEST-TRUST-ROOT.json'), JSON.stringify({ schemaVersion: 1, profile: 'acceptance', roots: [{ test_only: true, key_id: signer.key_id, public_key: pair.publicKey.export({ format: 'pem', type: 'spki' }), providers }] }, null, 2) + '\n', { flag: 'wx' })
    writeFileSync(join(output, 'DEVELOPMENT-ONLY.txt'), 'Isolated development packages. Production trust and release acceptance are not provided. CPython 3.12.10 needs release security review.\n', { flag: 'wx' })
  } else {
    if (options.test || !options.signer || !options.release_id) throw new Error('Production signing requires external signer metadata and immutable release-id')
    const metadata = JSON.parse(readFileSync(options.signer, 'utf8'))
    if (!metadata.key_id || !metadata.private_key_path || metadata.key_id.startsWith('aid-isolated-')) throw new Error('Invalid external signer metadata')
    signer = { key_id: metadata.key_id, private_key: readFileSync(resolve(dirname(options.signer), metadata.private_key_path)) }
    createPublicKey(createPrivateKey(signer.private_key)) // validate without writing/logging the private key
  }
  for (const name of options.provider ? [options.provider] : defaultProviders) await buildProvider(name, options, signer)
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main(process.argv.slice(2)).catch(error => { console.error('Package build failed:', error.message); process.exitCode = 1 })
