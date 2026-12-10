# 第一方 Runtime 离线包格式与打包入口

**Runtime 和 BOSS、企业微信、微信、浏览器的独立打包及交付入口见[统一打包手册](../../docs/guides/deployment/runtime-boss-release-guide.md)。** 手册包含验收签名配置默认路径及企微便携 Python 准备步骤。

此目录仅在构建机运行。客户机接收 `.aidplugin.zip`，验证签名与清单后解包，不运行 npm、pip、Git 或安装 hook。支持 BOSS、微信、企业微信、浏览器和小红书。工具集合由本次插件 `version --json` 和 `runtime-manifest.json` 产生，Host 按 Runtime 的受信策略执行。

## 包格式

外层仅 `envelope.json`、`payload.zip`。内层包含 `runtime-manifest.json`、`dist/src`、生产 `node_modules`、批准的驱动及适用的内部原生依赖。签名及 manifest 摘要使用 RFC8785；包摘要和大小绑定内层 ZIP 字节。`distribution.required_files` 覆盖内层普通文件，仅排除 manifest 自身，避免自引用。

## 低层打包器及公钥文件

`package.mjs` 由发布脚本内部调用，也供隔离测试使用。它接收已构建的 Provider 源码，正式交付入口会显式传入单个 Provider。验收公钥登记表由服务端和打包器共用，已交付的公开根快照在 `trust/history/`。登记工具只追加公钥，Provider 范围按实际用途设定。 [验收公钥登记表](../../configs/runtime-plugin-trust/acceptance-roots.json)

浏览器插件携带锁定版本的 Windows x64 `agent-browser` 执行器及上游许可，运行时使用本机 Chrome。用 `--provider browser --test --test-key-id aid-isolated-<唯一值>` 并传入 `--node` 和独立的 `--output` 构建隔离测试包。生成的测试根只授权 `ai.aidwork.browser`。运行该包需要支持按信任根登记 Provider 和插件工具自声明的 Runtime Host。 [浏览器插件设计](../../docs/tools/browser/browser_tool_rebuild_design.md)

小红书隔离验收包单独选择 `--provider xiaohongshu`。先在 `clients/xiaohongshu-cli` 运行 `npm ci` 与 `npm run build`，再使用固定 Windows x64 Node 22.23.3 运行 `package.mjs --provider xiaohongshu --node <node.exe> --output <新目录> --test --test-key-id aid-isolated-<唯一标识>`。验收 Runtime 必须包含小红书能力并加载该批次的测试公开根。设备运行时使用本机已安装的 Chrome，扫码和会话见 [连接器设计](../../docs/design/xiaohongshu-local-connector-design.md)。

## 微信驱动与企微本地库 Python 资产

微信 Provider 打包 PowerShell 驱动。企微 Provider 使用独立的 `prepare-localdb.py`、`localdb-assets.lock.json` 和 `localdb-python`，包含锁定来源和 SHA256 的 CPython 3.12.10、pycryptodome、tzdata 与 app-local CRT。

两种资产均在构建机下载并核对来源摘要，MSVC 包还核对 Microsoft Authenticode，仅解包 CAB。企微资产构建、签包及离线验包分别验证包内 AES-CBC、SQLite 和 Asia/Shanghai IANA 日期能力。发行包内 Python 以 `-I -B` 运行，签名 payload 不含 `__pycache__`。`python_bootstrap.py` 保留便携解释器在 Runtime 深路径的兼容处理；开发 checkout 可用仓库 venv，已安装插件依赖包内解释器。

复制 drivers 时排除开发机的 `__pycache__`、`.pyc` 和 `.pyo`。企微打包只复制当前源码对应的 `dist/src` 模块，避免 TypeScript 删除模块后旧编译文件混入签名包。

## 隔离验收包与信任根

`--test` 输出根文件 `ISOLATED-TEST-TRUST-ROOT.json`，只用于 H3 `acceptance` profile：

```json
{
  "schemaVersion": 1,
  "profile": "acceptance",
  "roots": [{ "key_id": "aid-isolated-schema-example", "public_key": "<SPKI PEM>", "providers": ["ai.aidwork.boss-recruiting", "ai.aidwork.weixin", "ai.aidwork.wecom"], "test_only": true }]
}
```

该根单独交付，包内不含可自行建立信任的公钥。生产配置必须拒绝测试根。正式生产信任根、签名边界、CPython 3.12.10 的发行安全评审和 Microsoft CRT 再分发许可资格仍需正式发行流程核验；本轮开发包不代表这些门已通过。

## 验证与最终交付

`verify-offline.py --directory <插件目录> --node <固定Node路径> --trust-roots <公开根.json>` 在构建机核对签名、清单及搬迁后的只读 version/doctor。隔离包可省略 `--trust-roots`，使用目录内的 `ISOLATED-TEST-TRUST-ROOT.json`。本目录的源码定向测试入口为 `npm test`。
