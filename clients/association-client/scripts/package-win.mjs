/**
 * Windows 打包脚本。
 *
 * 前置条件：
 *   1. CLI exe 已构建：python ../association-client-cli/package_win.py（一条命令
 *      完成 CLI + 安装包打包并带门禁；本脚本只负责安装包这一步）
 *   2. npm install 已执行
 *
 * 流程：
 *   1. 验证 CLI exe 存在
 *   2. electron-builder 打包（CLI exe 作为 extraResources）
 *   3. 输出安装包路径
 */
import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { execSync } from 'node:child_process'

const dirname = path.dirname(fileURLToPath(import.meta.url))
const projectRoot = path.resolve(dirname, '..')
const cliExe = path.resolve(projectRoot, '..', 'association-client-cli', 'dist', 'association-cli.exe')

console.log('=== 协会信息收集助手 Windows 打包 ===\n')

// 1. 验证 CLI exe
if (!existsSync(cliExe)) {
  console.error(`[错误] CLI exe 不存在: ${cliExe}`)
  console.error('请先用打包脚本构建: python ../association-client-cli/package_win.py')
  process.exit(1)
}
console.log(`[OK] CLI exe: ${cliExe}`)

// 2. electron-builder
//    - extraResources 在 electron-builder.yml 静态配置（cli.exe 打入，防漏）
//    - 国内镜像 env：electron/winCodeSign 从 github 下载常超时，固定走 npmmirror
console.log('\n[打包中] electron-builder（国内镜像）...')
execSync('npx electron-builder --win', {
  cwd: projectRoot,
  stdio: 'inherit',
  env: {
    ...process.env,
    ELECTRON_MIRROR: 'https://registry.npmmirror.com/-/binary/electron/',
    ELECTRON_BUILDER_BINARIES_MIRROR: 'https://registry.npmmirror.com/-/binary/electron-builder-binaries/',
  },
})

console.log('\n=== 打包完成 ===')
console.log(`安装包在: ${path.resolve(projectRoot, 'release')}`)
