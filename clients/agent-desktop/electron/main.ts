import { existsSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { app, BrowserWindow, desktopCapturer, dialog, ipcMain, Menu, nativeTheme, net, powerMonitor, protocol, safeStorage, screen, session, shell, Tray } from 'electron'
import type { IpcMainInvokeEvent } from 'electron'
import electronUpdater from 'electron-updater'
import { EncryptedCredentialStore, isAllowedCredentialKey, isAllowedCredentialValue } from './credentials.js'
import { resolveApiConfiguration } from './apiConfiguration.js'
import { DesktopUpdater, type UpdateAdapter } from './desktopUpdater.js'
import { resolveUpdateConfiguration } from './updateConfiguration.js'
import { resolveProductConfiguration } from './productConfiguration.js'
import { RuntimeSupervisor, type RuntimeScreenHostFrame } from './runtimeSupervisor.js'
import { ScreenCaptureSession } from './screenCaptureSession.js'
import { RuntimeDesktopOccupancy } from './runtimeDesktopOccupancy.js'
import { RuntimeLogs } from './runtimeLogs.js'
import { RuntimeConnectionRecovery } from './runtimeConnectionRecovery.js'
import { RuntimeCleanConnection, RuntimeServerPreference, readRuntimeConnectionInfo } from './runtimeCleanConnection.js'
import { cleanupRuntimePreviousHome, prepareRuntimeInstallation, rotateRuntimeConnection, selectRuntimeConnection } from './runtimeInstallation.js'
import { RuntimeSelections } from './runtimeSelection.js'
import { RuntimeReleases } from './runtimeReleases.js'
import { RuntimeReleaseError, type RuntimeReleaseEntry } from './runtimeReleaseIndex.js'
import { installApprovedPlugin, readRuntimeReleaseBinding, readRuntimeReleaseInventory, scheduleRuntimeInstaller } from './runtimeReleaseIntegration.js'
import { RuntimeStartup, runtimeLoginLaunch, resumeRuntimeAtLogin } from './runtimeStartup.js'
import { RuntimeUpdateIntent, runtimeUpdateExit, RUNTIME_UPDATE_EXIT_ARGUMENT, shouldResumeRuntime, type RuntimeExitMode } from './runtimeUpdate.js'
import { applicationMenuTemplate, resolvePlatformWindowOptions, shouldQuitWhenAllWindowsClosed } from './platform.js'
import { normalizeDownloadUrl, normalizeExternalUrl, readDownloadBody, safeSuggestedName } from './systemCapabilities.js'
import {
  createContentSecurityPolicy,
  createSecureWebPreferences,
  DESKTOP_ORIGIN,
  DESKTOP_SCHEME,
  isAllowedMainFrameNavigation,
  isScreenCapturePermissionAllowed,
  isScreenCapturePermissionSender,
  isTrustedIpcSender,
  mapSchemeRequest,
  parseAgentDeepLink,
  resolveInsideRoot,
} from './security.js'
import {
  focusExistingWindow,
  getZoomCommand,
  loadWindowState,
  nextZoomFactor,
  saveWindowState,
} from './windowState.js'

const { autoUpdater } = electronUpdater

protocol.registerSchemesAsPrivileged([
  {
    scheme: DESKTOP_SCHEME,
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
    },
  },
])

const dirname = path.dirname(fileURLToPath(import.meta.url))
const rendererRoot = path.resolve(dirname, '../renderer')
const preloadPath = path.resolve(dirname, 'preload.cjs')
const screenPreloadPath = path.resolve(dirname, 'screen-preload.cjs')
const runtimeResources = app.isPackaged ? process.resourcesPath : path.resolve(dirname, '../../build/runtime-resources')
const smokeMode = process.env.AID_AGENT_DESKTOP_SMOKE === '1'
// Electron appData ignores APPDATA overrides on Windows. Explicit smoke mode
// must isolate Runtime identity and Host facts as well as renderer userData.
const productAppData = smokeMode && process.env.AID_AGENT_DESKTOP_SMOKE_USER_DATA
  ? path.resolve(process.env.AID_AGENT_DESKTOP_SMOKE_USER_DATA) : app.getPath('appData')
const product = resolveProductConfiguration({ resourcesPath: runtimeResources, isPackaged: app.isPackaged, appDataPath: productAppData })
const legacyUserDataPath = app.getPath('userData')
app.setName(product.productName)
app.setPath('userData', product.userDataPath ?? legacyUserDataPath)
if (process.platform === 'win32') app.setAppUserModelId(product.appId)
const loginLaunch = runtimeLoginLaunch({ kind: product.kind, packaged: app.isPackaged, platform: process.platform, smoke: smokeMode, argv: process.argv })
const runtimeStartupAbort = new AbortController()
const maintenanceLaunch = runtimeUpdateExit({ kind: product.kind, packaged: app.isPackaged, platform: process.platform, smoke: smokeMode, argv: process.argv })
let updateRequested = false
let maintenanceRequested = false
let updateIntent: RuntimeUpdateIntent | null = null
if (product.kind === 'runtime' && product.runtimeHome && product.hostEntry && !smokeMode) {
  // Reuse Runtime's CurrentUser DPAPI adapter. This record must survive app exit
  // without depending on Electron's asynchronously persisted Local State key.
  const protectionModule = () => import(pathToFileURL(path.join(path.dirname(product.hostEntry!), 'dpapi.js')).href)
  updateIntent = new RuntimeUpdateIntent(app.getPath('userData'), product.appId, product.runtimeHome, {
    protect: async value => (await protectionModule()).dpapiProtect(value),
    unprotect: async value => (await protectionModule()).dpapiUnprotect(value),
  })
}
if (smokeMode && product.kind === 'desktop' && process.env.AID_AGENT_DESKTOP_SMOKE_USER_DATA) {
  app.setPath('userData', path.resolve(process.env.AID_AGENT_DESKTOP_SMOKE_USER_DATA))
}
let apiBaseUrl = ''
let contentSecurityPolicy = ''
let mainWindow: BrowserWindow | null = null
let credentialStore: EncryptedCredentialStore | null = null
let desktopUpdater: DesktopUpdater | null = null
let pendingDeepLink: string | null = null
let runtimeSupervisor: RuntimeSupervisor | null = null
let runtimeConnectionRecovery: RuntimeConnectionRecovery | RuntimeCleanConnection | null = null
let runtimeSelections: RuntimeSelections | null = null
let runtimeReleases: RuntimeReleases | null = null
const runtimeReleaseDirectory = path.join(app.getPath('userData'), 'online-releases-v1')
let pendingReleaseInstaller: { entry: RuntimeReleaseEntry; file: string; expiresAt: number } | null = null
let runtimeTray: Tray | null = null
let trayStartup: RuntimeStartup | null = null
/** 画面会话期间托盘提示「正在被远程查看」（设计 6.1）；状态由 Main 保存 */
let screenViewerActive = false
let quitting = false
let exitAllowed = false
let exitPending = false
const runtimeLogs = product.runtimeEnabled ? new RuntimeLogs({
  appVersion: app.getVersion(),
  hostEntry: product.hostEntry, desktopDirectory: path.join(app.getPath('userData'), 'logs'),
  home: () => runtimeSupervisor ? product.runtimeHome : null, appDataPath: productAppData,
  profile: { profile: product.profile, userDataDir: path.basename(app.getPath('userData')), legacyHomeDir: path.basename(product.runtimeHome!) },
  chooseSave: async defaultPath => {
    const selection = await dialog.showSaveDialog({ title: '导出客户端诊断', defaultPath, filters: [{ name: '诊断包', extensions: ['zip'] }] })
    return selection.canceled ? null : selection.filePath ?? null
  },
}) : null

function assertRuntimeManagementAvailable(method: string): void {
  if (runtimeConnectionRecovery?.busy && !['describe', 'getState', 'execution.summary', 'plugins.list', 'operations.get'].includes(method)) {
    throw new Error('连接恢复正在进行，请等待处理完成')
  }
}

function attachRuntimeSupervisor(home: string): void {
  runtimeDesktopOccupancy?.setOccupied(false)
  product.runtimeHome = home
  runtimeSelections = new RuntimeSelections(home)
  const supervisor = new RuntimeSupervisor({
    nodeExecutable: product.nodeExecutable!, hostEntry: product.hostEntry!, home,
    supervisor: product.kind === 'runtime' ? 'runtime_app' : 'desktop',
    runtimeProductVersion: product.kind === 'runtime' && app.isPackaged && process.platform === 'win32'
      ? app.getVersion() : undefined,
    // 契约 2.25：Runtime 产品形态带隐藏采集窗口；spawn 参数据此声明 --screen-capture=1
    screenCapture: product.kind === 'runtime',
    beforeManagementRequest: assertRuntimeManagementAvailable,
    takeSelectedPackage: input => {
      if (!mainWindow || mainWindow.isDestroyed() || !runtimeSelections) throw new Error('选包窗口已失效')
      return runtimeSelections.take(input, mainWindow.webContents.id)
    },
    onEvent: event => {
      if (runtimeSupervisor === supervisor && mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:runtime:event', event)
    },
    onScreenFrame: frame => { if (runtimeSupervisor === supervisor) handleScreenFrame(frame) },
    ...(runtimeDesktopOccupancy ? { onDesktopOccupancy: (occupied: boolean) => {
      if (runtimeSupervisor === supervisor) runtimeDesktopOccupancy?.setOccupied(occupied)
    } } : {}),
    onDisconnect: () => {
      if (runtimeSupervisor !== supervisor) return
      runtimeDesktopOccupancy?.setOccupied(false)
      // Host 进程已结束，画面会话随之结束：采集窗口不再有续期来源，直接销毁（设计 4.4）
      screenCapture.destroy()
      void runtimeSelections?.invalidate()
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:runtime:disconnected')
    },
  })
  runtimeSupervisor = supervisor
  runtimeReleases?.bindingChanged()
  if (product.kind === 'runtime' && !smokeMode) {
    const protectionModule = () => import(pathToFileURL(path.join(path.dirname(product.hostEntry!), 'dpapi.js')).href)
    updateIntent = new RuntimeUpdateIntent(app.getPath('userData'), product.appId, home, {
      protect: async value => (await protectionModule()).dpapiProtect(value),
      unprotect: async value => (await protectionModule()).dpapiUnprotect(value),
    })
  }
}

function initializeRuntimeReleases(): void {
  if (product.kind !== 'runtime' || process.platform !== 'win32' || !product.hostEntry || !app.isPackaged || smokeMode) return
  const hostEntry = product.hostEntry
  runtimeReleases = new RuntimeReleases({
    channel: product.profile, currentVersion: app.getVersion(), publicKey: product.releasePublicKey,
    directory: runtimeReleaseDirectory,
    binding: async () => {
      const home = product.runtimeHome
      const changing = () => runtimeConnectionRecovery?.busy || maintenanceRequested || exitPending
      if (changing()) return null
      const binding = await readRuntimeReleaseBinding(home, async value => {
        const { dpapiUnprotect } = await import(pathToFileURL(path.join(path.dirname(hostEntry), 'dpapi.js')).href)
        return dpapiUnprotect(value)
      })
      return changing() || product.runtimeHome !== home ? null : binding
    },
    inventory: async () => {
      if (!runtimeSupervisor) throw new RuntimeReleaseError('本机 Runtime 尚未就绪。')
      return readRuntimeReleaseInventory(runtimeSupervisor)
    },
    installPlugin: async (entry, file, operationFile, requireInstalled) => {
      const host = runtimeSupervisor, selections = runtimeSelections, window = mainWindow
      if (!host || !selections || !window || window.isDestroyed()) throw new RuntimeReleaseError('本机 Runtime 尚未就绪。')
      const owner = window.webContents.id
      return installApprovedPlugin({
        host, selections, owner, entry, file, operationFile, requireInstalled,
        current: () => runtimeSupervisor === host && runtimeSelections === selections && mainWindow === window && !window.isDestroyed()
          && !runtimeConnectionRecovery?.busy && !exitPending && !maintenanceRequested,
      })
    },
    openInstaller: async (entry, file, markPending, expiresAt) => {
      const host = runtimeSupervisor
      const unavailable = () => !host || host !== runtimeSupervisor || !updateIntent || runtimeConnectionRecovery?.busy || maintenanceRequested || exitPending
      if (unavailable() || !host) throw new RuntimeReleaseError('连接或退出操作正在进行，请稍后打开安装包。')
      const state = await host.request({ request_id: randomUUID(), method: 'getState', params: {} })
      const result = state.result as { state?: string; instance_id?: string } | null
      if (state.code !== 0 || result?.instance_id !== host.instanceId || !['running', 'stopped'].includes(result?.state ?? '')) {
        throw new RuntimeReleaseError('请等待 Runtime 稳定后再打开安装包。')
      }
      if (result?.state === 'running') {
        const summary = await host.request({ request_id: randomUUID(), method: 'execution.summary', params: {} })
        const execution = summary.result as { active?: unknown[]; instance_id?: string } | null
        if (summary.code !== 0 || execution?.instance_id !== host.instanceId || !Array.isArray(execution?.active) || execution.active.length) {
          throw new RuntimeReleaseError('请等待当前任务完成后再打开安装包。')
        }
      }
      if (unavailable()) throw new RuntimeReleaseError('连接或退出操作正在进行，请稍后打开安装包。')
      markPending()
      pendingReleaseInstaller = { entry, file, expiresAt }
      maintenanceRequested = true
      updateRequested = true
      app.quit()
    },
    onChange: state => {
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:runtime:releases:changed', state)
    },
  })
}

let runtimeDesktopOccupancy: RuntimeDesktopOccupancy | undefined
function initializeRuntimeDesktopOccupancy(): void {
  if (product.kind !== 'runtime' || process.platform !== 'win32') return
  const occupancy = new RuntimeDesktopOccupancy({
    displays: () => ({ all: screen.getAllDisplays(), primaryId: screen.getPrimaryDisplay().id }),
    createWindow: bounds => {
      const window = new BrowserWindow({ ...bounds, show: false, frame: false, transparent: true,
        focusable: false, skipTaskbar: true, movable: false, resizable: false,
        minimizable: false, maximizable: false, fullscreenable: false, hasShadow: false,
        webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false, javascript: false } })
      try {
        // The initial Windows placement can still use the taskbar's work area.
        window.setBounds(bounds)
        window.setAlwaysOnTop(true, 'screen-saver')
        window.setIgnoreMouseEvents(true)
        // Older Windows renders a protected window as black instead of excluding it.
        if (Number(process.getSystemVersion().split('.')[2]) >= 19041) window.setContentProtection(true)
        window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
        window.webContents.on('will-navigate', event => event.preventDefault())
        window.webContents.on('render-process-gone', () => {
          if (!window.isDestroyed()) window.destroy()
          logLifecycle('runtime-desktop-occupancy-window-failed')
        })
      } catch (error) {
        window.destroy()
        throw error
      }
      return window
    },
    reportFailure: () => logLifecycle('runtime-desktop-occupancy-window-failed'),
  })
  runtimeDesktopOccupancy = occupancy
  occupancy.setLocked(powerMonitor.getSystemIdleState(1) === 'locked')
  screen.on('display-added', () => occupancy.syncDisplays())
  screen.on('display-removed', () => occupancy.syncDisplays())
  screen.on('display-metrics-changed', () => occupancy.syncDisplays())
  powerMonitor.on('lock-screen', () => occupancy.setLocked(true))
  powerMonitor.on('unlock-screen', () => occupancy.setLocked(false))
  powerMonitor.on('suspend', () => occupancy.setSuspended(true))
  powerMonitor.on('resume', () => {
    occupancy.setLocked(powerMonitor.getSystemIdleState(1) === 'locked')
    occupancy.setSuspended(false)
  })
}

function revealWindow(window: BrowserWindow): void {
  window.show()
  focusExistingWindow(window)
}

/** 托盘菜单唯一重建点（设计 6.1）：画面会话期间菜单顶部显示「正在被远程查看」 */
function refreshTrayMenu(): void {
  if (!runtimeTray) return
  runtimeTray.setContextMenu(Menu.buildFromTemplate([
    ...(screenViewerActive ? [{ label: '正在被远程查看', enabled: false as const }] : []),
    { label: '打开执行节点', click: () => { if (mainWindow) revealWindow(mainWindow) } },
    ...(trayStartup ? [{ label: '登录 Windows 后自动启动', type: 'checkbox' as const, checked: trayStartup.enabled(), click: (item: Electron.MenuItem) => {
      try { trayStartup!.setEnabled(item.checked) } catch { logLifecycle('runtime-login-registration-failed'); if (mainWindow) revealWindow(mainWindow) }
      refreshTrayMenu()
    } }] : []),
    { type: 'separator' }, { label: '退出', click: () => app.quit() },
  ]))
}

// ---- 隐藏采集窗口（契约 2.25、设计 6.1）----

const SCREEN_CAPTURE_PARTITION = 'aid-screen-capture'
// 采集页启动失败且桥不可用时的 console 标记（frontend/desktop/features/screen-capture/index.ts）：
// 页面无法经桥上报时只剩 console 输出可用，Main 按它立即结算，不等 30 秒建连超时
const SCREEN_CAPTURE_START_FAILED_MARK = 'screen-capture-start-failed'

/** Host→Main 的 runtime_screen 帧：open 建窗、send 转发采集页、close 关窗 */
function handleScreenFrame(frame: RuntimeScreenHostFrame): void {
  if (frame.action === 'open') {
    try {
      screenCapture.open(frame.session_id, frame.stun_urls)
    } catch (error) {
      // 窗口没建成（core 的 beginConnect 对 shell.open 失败的约定：立即结束，不等 30 秒建连超时）
      logLifecycle('screen-capture-open-failed', error instanceof Error ? error.name : 'unknown')
      runtimeSupervisor?.sendScreenFrame({ event: 'runtime_screen', version: 1, session_id: frame.session_id, kind: 'window-crashed' })
    }
    return
  }
  if (frame.action === 'send') screenCapture.send(frame.session_id, frame.message)
  else screenCapture.close(frame.session_id)
}

/** 托盘提示与菜单标题随画面会话变化：会话期间「正在被远程查看」，结束后恢复产品名 */
function updateScreenTrayState(active: boolean): void {
  if (screenViewerActive === active) return
  screenViewerActive = active
  if (!runtimeTray) return
  runtimeTray.setToolTip(active ? '正在被远程查看' : product.productName)
  refreshTrayMenu()
}

/** 渲染进程异常退出或采集页加载失败：发 window-crashed 帧（Host 按阶段结算）并销毁窗口。
 *  旧窗口销毁后的迟到事件（loadURL 拒绝、崩溃上报）不作用于新会话 */
function onScreenCaptureWindowGone(window: BrowserWindow): void {
  if (screenCapture.current() !== window) return
  const frame = screenCapture.windowCrashed()
  if (frame) runtimeSupervisor?.sendScreenFrame(frame)
}

/** 采集分区权限的发送方判定：采集分区里只有采集窗口本身（主窗口不在里面），
 *  isCurrentWindow 用 screenCapture.current() 的引用比较，加载中的 URL 判定交给 security.ts */
function isScreenCaptureSender(webContents: Electron.WebContents): boolean {
  const window = screenCapture.current()
  if (!window || window.isDestroyed() || window.webContents !== webContents) return false
  return isScreenCapturePermissionSender({ isCurrentWindow: true, url: webContents.getURL() })
}

function createScreenCaptureWindow(sessionId: string, stunUrls: string[]): BrowserWindow {
  if (!existsSync(screenPreloadPath)) throw new Error(`screen preload output missing: ${screenPreloadPath}`)
  const window = new BrowserWindow({
    show: false,
    webPreferences: {
      ...createSecureWebPreferences(screenPreloadPath),
      // 独立内存会话分区：权限只对这个分区放开，主窗口默认 session 的一律拒绝不变（设计 6.1）
      partition: SCREEN_CAPTURE_PARTITION,
      // 页面里的定时逻辑（统计采样、降画质）不能被后台节流拉长
      backgroundThrottling: false,
      // 会话编号与 stun_urls 走 additionalArguments（现有 main.ts 的参数风格）：scheme URL 禁止
      // query/fragment（mapSchemeRequest），经 preload 读 argv 再经桥交给页面，URL 保持干净
      additionalArguments: [
        `--aid-screen-session-id=${sessionId}`,
        `--aid-screen-stun-urls=${stunUrls.join(',')}`,
      ],
    },
  })
  installScreenCapturePermissions(window.webContents.session)
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', (event) => event.preventDefault())
  window.webContents.on('will-attach-webview', (event) => event.preventDefault())
  window.webContents.on('render-process-gone', (_event, details) => {
    logLifecycle('screen-capture-gone', `${details.reason}-${details.exitCode}`)
    onScreenCaptureWindowGone(window)
  })
  window.webContents.on('did-fail-load', (_event, errorCode, errorDescription, _validatedUrl, isMainFrame) => {
    if (!isMainFrame) return
    logLifecycle('screen-capture-load-failed', `${errorCode}-${errorDescription}`)
    onScreenCaptureWindowGone(window)
  })
  // 页面脚本抛出的异常不触发 did-fail-load / render-process-gone：桥不可用时采集页只能经
  // console 留下固定标记，按它立即结算（index.ts 的 startScreenCapture）
  window.webContents.on('console-message', (details) => {
    if (details.message.includes(SCREEN_CAPTURE_START_FAILED_MARK)) onScreenCaptureWindowGone(window)
  })
  void window.loadURL(`${DESKTOP_ORIGIN}/screen.html`).catch(() => onScreenCaptureWindowGone(window))
  return window
}

/** 只对采集分区放行屏幕采集；主窗口默认 session 的「一律拒绝」不变（设计 6.1） */
function installScreenCapturePermissions(captureSession: Electron.Session): void {
  captureSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
    // mediaTypes 只有摄像头/麦克风申请（MediaAccessPermissionRequest）才带；屏幕采集的 media 申请为空
    const mediaTypes = 'mediaTypes' in details ? details.mediaTypes : undefined
    callback(isScreenCapturePermissionAllowed({ permission, mediaTypes, isCapturePage: isScreenCaptureSender(webContents) }))
  })
  captureSession.setPermissionCheckHandler((webContents, permission, _origin, details) => {
    if (!webContents) return false
    // 权限查询（permissions API）与实际申请不同：mediaType 单数只是查询方向，真正的门在申请与 display handler
    return isScreenCapturePermissionAllowed({ permission, isCapturePage: isScreenCaptureSender(webContents) })
  })
  // 必须注册并直接指定主显示器，否则 getDisplayMedia 立即报不支持；不弹系统选择框（Electron 43）
  captureSession.setDisplayMediaRequestHandler(async (_request, callback) => {
    try {
      const primary = screen.getPrimaryDisplay()
      const sources = await desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } })
      const source = sources.find((item) => String(item.display_id) === String(primary.id)) ?? sources[0]
      callback(source ? { video: source } : {})
    } catch {
      callback({})
    }
  })
}

const screenCapture = new ScreenCaptureSession<BrowserWindow>({
  create: (sessionId, stunUrls) => createScreenCaptureWindow(sessionId, stunUrls),
  destroy: window => {
    if (!window.isDestroyed()) window.destroy()
  },
  forward: (window, message) => {
    if (!window.isDestroyed()) window.webContents.send('desktop:screen:host-message', message)
  },
  onActiveChange: active => updateScreenTrayState(active),
})

function navigateDeepLink(argumentsList: readonly string[]): void {
  if (product.kind !== 'desktop') return
  const deepLink = parseAgentDeepLink(argumentsList)
  if (!deepLink) return
  if (!mainWindow) {
    pendingDeepLink = deepLink
    return
  }
  const targetWindow = mainWindow
  void targetWindow.loadURL(deepLink).then(() => focusExistingWindow(targetWindow)).catch(() => logLifecycle('deep-link-rejected'))
}

async function fetchDownload(url: string, headers: Record<string, string>): Promise<Response> {
  const apiOrigin = new URL(apiBaseUrl).origin
  let currentUrl = normalizeDownloadUrl(url, apiOrigin)
  for (let redirects = 0; redirects <= 5; redirects += 1) {
    const response = await net.fetch(currentUrl, { headers, redirect: 'manual' })
    if (![301, 302, 303, 307, 308].includes(response.status)) return response
    const location = response.headers.get('location')
    if (!location || redirects === 5) throw new Error('download redirect rejected')
    await response.body?.cancel().catch(() => undefined)
    currentUrl = normalizeDownloadUrl(new URL(location, currentUrl).toString(), apiOrigin)
  }
  throw new Error('download redirect rejected')
}

function logLifecycle(event: string, detail?: string): void {
  runtimeLogs?.record(event)
  const suffix = detail ? `:${detail.replace(/[^a-zA-Z0-9_.-]/g, '_').slice(0, 80)}` : ''
  console.error(`AGENT_DESKTOP:${event}${suffix}`)
}

function registerRendererProtocol(rendererProtocol: Electron.Protocol, captureOnly = false): void {
  rendererProtocol.handle(DESKTOP_SCHEME, async (request) => {
    const target = mapSchemeRequest(request.url)
    if (target.kind === 'reject' || (captureOnly && target.kind === 'history-fallback')) {
      return new Response('Not Found', { status: 404 })
    }
    const filePath = resolveInsideRoot(rendererRoot, target.relativePath)
    try {
      if (!statSync(filePath).isFile()) return new Response('Not Found', { status: 404 })
    } catch {
      return new Response('Not Found', { status: 404 })
    }
    const fileResponse = await net.fetch(pathToFileURL(filePath).toString())
    const headers = new Headers(fileResponse.headers)
    headers.set('Content-Security-Policy', contentSecurityPolicy)
    return new Response(fileResponse.body, {
      status: fileResponse.status,
      statusText: fileResponse.statusText,
      headers,
    })
  })
}

function registerDesktopIpc(): void {
  credentialStore = new EncryptedCredentialStore(path.join(app.getPath('userData'), 'credentials.json'), safeStorage)
  const assertTrustedSender = (event: IpcMainInvokeEvent) => {
    const frame = event.senderFrame
    if (!frame || !isTrustedIpcSender(frame.url, frame === event.sender.mainFrame, event.sender === mainWindow?.webContents)) {
      throw new Error('desktop IPC sender rejected')
    }
  }
  ipcMain.handle('desktop:logs:read', (event, input: unknown) => {
    assertTrustedSender(event)
    if (!runtimeLogs) throw new Error('当前产品没有本机日志功能')
    return runtimeLogs.read(input)
  })
  ipcMain.handle('desktop:logs:export', (event, input: unknown) => {
    assertTrustedSender(event)
    if (!runtimeLogs) throw new Error('当前产品没有本机日志功能')
    return runtimeLogs.export(input)
  })
  const releases = runtimeReleases
  if (releases) {
    ipcMain.handle('desktop:runtime:releases:state', event => { assertTrustedSender(event); return releases.snapshot() })
    ipcMain.handle('desktop:runtime:releases:check', event => { assertTrustedSender(event); return releases.check() })
    ipcMain.handle('desktop:runtime:releases:preferences', (event, value: unknown) => { assertTrustedSender(event); releases.setPreferences(value) })
    ipcMain.handle('desktop:runtime:releases:download', event => { assertTrustedSender(event); return releases.downloadRuntime() })
    ipcMain.handle('desktop:runtime:releases:open-installer', (event, value: unknown) => { assertTrustedSender(event); return releases.openRuntimeInstaller(value) })
    ipcMain.handle('desktop:runtime:releases:install-plugin', (event, value: unknown) => { assertTrustedSender(event); return releases.installPlugin(value) })
  }
  ipcMain.handle('desktop:runtime:request', async (event, request: unknown) => {
    assertTrustedSender(event)
    if (!runtimeSupervisor) throw new Error('当前产品没有本机Runtime管理能力')
    const method = (request as { method?: string })?.method ?? ''
    if (method === 'stop') runtimeStartupAbort.abort()
    assertRuntimeManagementAvailable(method)
    if (product.kind === 'runtime' && method === 'pair') throw new Error('请使用一次配对连接入口')
    if (['start', 'pair'].includes(method) && await runtimeConnectionRecovery?.registrationBlocksExecution()) throw new Error('正在自动完成设备连接，请等待网络恢复；可停止执行或退出')
    const reply = await runtimeSupervisor.request(request)
    if (!maintenanceRequested && !runtimeConnectionRecovery?.busy && reply.code === 0 && ['start', 'stop'].includes(method)) {
      // A new explicit user intent supersedes a cancelled upgrade's resume intent.
      try { await updateIntent?.clear() } catch { logLifecycle('runtime-update-intent-clear-failed') }
    }
    return reply
  })
  ipcMain.handle('desktop:runtime:connection-info', event => {
    assertTrustedSender(event)
    if (product.kind !== 'runtime') throw new Error('当前产品没有Runtime连接信息')
    return readRuntimeConnectionInfo(product.runtimeHome)
  })
  if (product.kind === 'runtime') {
    const preference = new RuntimeServerPreference(app.getPath('userData'))
    ipcMain.handle('desktop:runtime:get-server-preference', event => {
      assertTrustedSender(event)
      return preference.read()
    })
    ipcMain.handle('desktop:runtime:save-server-preference', (event, value: unknown) => {
      assertTrustedSender(event)
      if (runtimeConnectionRecovery?.busy || readRuntimeConnectionInfo(product.runtimeHome).server) {
        throw new Error('原设备连接已配置，请通过配对切换服务器')
      }
      return preference.save(value)
    })
  }
  ipcMain.handle('desktop:runtime:diagnose-connection', async event => {
    assertTrustedSender(event)
    if (product.kind !== 'runtime' || !runtimeConnectionRecovery || maintenanceRequested || exitPending) throw new Error('当前状态不能检查连接，请等待退出或更新完成')
    return runtimeConnectionRecovery.diagnose()
  })
  ipcMain.handle('desktop:runtime:registration-status', async event => {
    assertTrustedSender(event)
    if (product.kind !== 'runtime' || !runtimeConnectionRecovery || maintenanceRequested || exitPending) throw new Error('当前状态不能读取注册进度')
    return runtimeConnectionRecovery.registrationStatus()
  })
  ipcMain.handle('desktop:runtime:reconfigure-connection', async (event, input: unknown) => {
    assertTrustedSender(event)
    if (product.kind !== 'runtime' || !runtimeConnectionRecovery || maintenanceRequested || exitPending) throw new Error('当前状态不能恢复连接，请等待退出或更新完成')
    const result = await runtimeConnectionRecovery.reconfigure(input)
    if (result.status === 'complete') runtimeReleases?.bindingChanged()
    return result
  })
  ipcMain.handle('desktop:runtime:choose-package', async (event, input: unknown) => {
    assertTrustedSender(event)
    if (runtimeConnectionRecovery?.busy || maintenanceRequested || exitPending) throw new Error('连接恢复或退出正在进行，请等待处理完成')
    if (!runtimeSelections || !runtimeSupervisor?.instanceId || !input || typeof input !== 'object' || Array.isArray(input)) throw new Error('选包请求无效')
    const request = input as Record<string, unknown>
    if (Object.keys(request).sort().join(',') !== 'instance_id,request_key' || request.instance_id !== runtimeSupervisor.instanceId || typeof request.request_key !== 'string' || !request.request_key || request.request_key.length > 200) throw new Error('选包实例或请求键无效')
    const window = mainWindow!
    const instance = runtimeSupervisor.instanceId
    const selection = await dialog.showOpenDialog(window, { title: '选择第一方离线插件包', properties: ['openFile'], filters: [{ name: '第一方离线插件包', extensions: ['zip'] }] })
    if (selection.canceled || !selection.filePaths[0]) return null
    assertTrustedSender(event)
    if (runtimeConnectionRecovery?.busy || runtimeSupervisor.instanceId !== instance || window.isDestroyed()) throw new Error('Runtime连接已变更，请重新选择')
    return runtimeSelections.choose(selection.filePaths[0], event.sender.id, instance, request.request_key)
  })
  ipcMain.handle('desktop:startup:get-state', (event) => {
    assertTrustedSender(event)
    return { secureStorageAvailable: safeStorage.isEncryptionAvailable(), online: net.isOnline() }
  })
  ipcMain.handle('desktop:credentials:hydrate', (event) => {
    assertTrustedSender(event)
    return credentialStore!.load()
  })
  ipcMain.handle('desktop:credentials:set', (event, key: unknown, value: unknown) => {
    assertTrustedSender(event)
    if (typeof key !== 'string' || !isAllowedCredentialKey(key) || !isAllowedCredentialValue(value)) throw new Error('credential request rejected')
    credentialStore!.set(key, value)
  })
  ipcMain.handle('desktop:credentials:delete', (event, key: unknown) => {
    assertTrustedSender(event)
    if (typeof key !== 'string' || !isAllowedCredentialKey(key)) throw new Error('credential request rejected')
    credentialStore!.delete(key)
  })
  ipcMain.handle('desktop:open-external', (event, value: unknown) => {
    assertTrustedSender(event)
    return shell.openExternal(normalizeExternalUrl(value))
  })
  ipcMain.handle('desktop:save-download', async (event, input: unknown) => {
    assertTrustedSender(event)
    if (!input || typeof input !== 'object') throw new Error('download request rejected')
    const request = input as { url?: unknown; suggestedName?: unknown; authorization?: unknown; tenantId?: unknown }
    const url = normalizeDownloadUrl(request.url, new URL(apiBaseUrl).origin)
    const headers: Record<string, string> = {}
    if (typeof request.authorization === 'string' && /^Bearer [^\r\n]{1,8192}$/.test(request.authorization)) {
      headers.Authorization = request.authorization
    } else if (request.authorization !== undefined) {
      throw new Error('download authorization rejected')
    }
    if (typeof request.tenantId === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(request.tenantId)) {
      headers['X-Tenant-Id'] = request.tenantId
    } else if (request.tenantId !== undefined) {
      throw new Error('download tenant rejected')
    }
    const selection = await dialog.showSaveDialog({ defaultPath: safeSuggestedName(request.suggestedName) })
    if (selection.canceled || !selection.filePath) return { saved: false }
    const response = await fetchDownload(url, headers)
    if (!response.ok) throw new Error(`download failed with status ${response.status}`)
    const bytes = await readDownloadBody(response)
    const temporaryPath = `${selection.filePath}.aidagent-${process.pid}-${randomUUID()}.tmp`
    try {
      writeFileSync(temporaryPath, bytes, { flag: 'wx', mode: 0o600 })
      renameSync(temporaryPath, selection.filePath)
      return { saved: true }
    } finally {
      rmSync(temporaryPath, { force: true })
    }
  })
  ipcMain.handle('desktop:update:get-state', (event) => {
    assertTrustedSender(event)
    return desktopUpdater!.getState()
  })
  ipcMain.handle('desktop:update:check', async (event) => {
    assertTrustedSender(event)
    await desktopUpdater!.check()
  })
  ipcMain.handle('desktop:update:download', async (event) => {
    assertTrustedSender(event)
    await desktopUpdater!.download()
  })
  ipcMain.handle('desktop:update:restart-and-install', async (event) => {
    assertTrustedSender(event)
    if (desktopUpdater!.getState().status !== 'downloaded') throw new Error('尚无已下载的更新包')
    await runtimeSupervisor?.stopAndExit()
    desktopUpdater!.restartAndInstall()
  })
  // 采集页→Main→Host 的画面帧（契约 2.25）：发送方限定为采集窗口本身，不走主窗口的
  // assertTrustedSender（设计 6.1）。帧形状统一经 sendScreenFrame 校验，非法帧丢弃
  ipcMain.on('desktop:screen:page-message', (event, input: unknown) => {
    const window = screenCapture.current()
    if (!window || window.isDestroyed() || event.sender !== window.webContents) return
    if (!input || typeof input !== 'object' || Array.isArray(input)) return
    const frame = screenCapture.pageFrame(input as Record<string, unknown>)
    if (frame) runtimeSupervisor?.sendScreenFrame(frame)
  })
}

function initializeDesktopUpdater(): void {
  if (product.kind === 'runtime' || product.profile === 'acceptance') {
    desktopUpdater = new DesktopUpdater(null, app.getVersion(), () => {}, 'Runtime更新源尚未验收')
    return
  }
  const configuration = resolveUpdateConfiguration({
    isPackaged: app.isPackaged,
    smokeMode,
    resourcesPath: process.resourcesPath,
  })
  const emit = (state: Readonly<import('./desktopUpdater.js').DesktopUpdateState>) => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:update:state', state)
  }
  desktopUpdater = configuration.enabled
    ? new DesktopUpdater(autoUpdater as unknown as UpdateAdapter, app.getVersion(), emit)
    : new DesktopUpdater(null, app.getVersion(), emit, configuration.reason)
  if (configuration.enabled) {
    desktopUpdater.configure(configuration.updateBaseUrl)
    desktopUpdater.start()
  } else {
    logLifecycle('updater-disabled', configuration.reason)
  }
}

function installSecurityHandlers(window: BrowserWindow): void {
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', (event, url) => {
    if (!isAllowedMainFrameNavigation(url)) event.preventDefault()
  })
  window.webContents.session.setPermissionCheckHandler(() => false)
  window.webContents.session.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false))
  window.webContents.on('will-attach-webview', (event) => event.preventDefault())
}

function installZoomShortcuts(window: BrowserWindow): void {
  window.webContents.on('before-input-event', (event, input) => {
    const command = getZoomCommand(input)
    if (!command) return
    event.preventDefault()
    window.webContents.setZoomFactor(nextZoomFactor(window.webContents.getZoomFactor(), command))
  })
}

function installFailLoudHandlers(window: BrowserWindow): void {
  window.webContents.on('render-process-gone', (_event, details) => {
    logLifecycle('renderer-gone', `${details.reason}-${details.exitCode}`)
    if (smokeMode) app.exit(1)
  })
  window.webContents.on('did-fail-load', (_event, errorCode, errorDescription, _validatedUrl, isMainFrame) => {
    if (!isMainFrame) return
    logLifecycle('load-failed', `${errorCode}-${errorDescription}`)
    if (smokeMode) app.exit(1)
  })
}

async function createWindow(): Promise<BrowserWindow> {
  if (!existsSync(preloadPath)) throw new Error(`preload output missing: ${preloadPath}`)
  if (!existsSync(path.join(rendererRoot, 'index.html'))) throw new Error(`renderer output missing: ${rendererRoot}`)

  const displays = screen.getAllDisplays().map((display) => display.workArea)
  const statePath = path.join(app.getPath('userData'), 'window-state.json')
  const state = loadWindowState(statePath, displays)
  const window = new BrowserWindow({
    ...state.bounds,
    minWidth: 720,
    minHeight: 500,
    show: !smokeMode && !loginLaunch,
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#111827' : '#ffffff',
    ...(product.kind === 'runtime' ? { icon: path.join(rendererRoot, 'favicon.ico') } : {}),
    ...resolvePlatformWindowOptions(process.platform),
    webPreferences: {
      ...createSecureWebPreferences(preloadPath),
      additionalArguments: [
        '--aidagent-bridge-version=3',
        `--aidagent-api-base-url=${apiBaseUrl}`,
        `--aidagent-smoke-mode=${smokeMode ? '1' : '0'}`,
        `--aidagent-product-kind=${product.kind}`,
        `--aidagent-product-profile=${product.profile}`,
        `--aidagent-runtime-enabled=${product.runtimeEnabled ? '1' : '0'}`,
      ],
    },
  })
  mainWindow = window
  const runtimeOwner = window.webContents.id
  if (state.maximized && !loginLaunch) window.maximize()

  installSecurityHandlers(window)
  installZoomShortcuts(window)
  installFailLoudHandlers(window)
  window.on('close', (event) => {
    if (product.kind === 'runtime' && !quitting && !smokeMode) { event.preventDefault(); window.hide(); return }
    if (runtimeSupervisor && !exitAllowed && !smokeMode) {
      event.preventDefault()
      if (!quitting) app.quit()
      return
    }
    try {
      saveWindowState(statePath, { bounds: window.getNormalBounds(), maximized: window.isMaximized() })
    } catch (error) {
      logLifecycle('window-state-save-failed', error instanceof Error ? error.name : 'unknown')
    }
  })
  window.on('closed', () => {
    void runtimeSelections?.invalidate(runtimeOwner)
    if (mainWindow === window) mainWindow = null
  })

  if (smokeMode) {
    const timeout = setTimeout(() => {
      logLifecycle('smoke-timeout')
      app.exit(2)
    }, 25_000)
    window.on('page-title-updated', (_event, title) => {
      if (title === 'AGENT_DESKTOP_SMOKE_PASS') {
        console.log(title)
        clearTimeout(timeout)
        app.exit(0)
      } else if (title.startsWith('AGENT_DESKTOP_SMOKE_FAIL')) {
        logLifecycle('smoke-failed', title)
        clearTimeout(timeout)
        app.exit(1)
      }
    })
  }

  try {
    await window.loadURL(`${DESKTOP_ORIGIN}${smokeMode ? '/t/smoke/chat' : '/'}`)
    return window
  } catch (error) {
    if (mainWindow === window) mainWindow = null
    if (!window.isDestroyed()) window.destroy()
    throw error
  }
}

const hasSingleInstanceLock = app.requestSingleInstanceLock()
if (!hasSingleInstanceLock) {
  app.quit()
} else {
  if (!smokeMode && product.kind === 'desktop') app.setAsDefaultProtocolClient(DESKTOP_SCHEME)
  app.on('second-instance', (_event, argv) => {
    if (runtimeUpdateExit({ kind: product.kind, packaged: app.isPackaged, platform: process.platform, smoke: smokeMode, argv })) {
      if (runtimeConnectionRecovery?.busy) { if (mainWindow) revealWindow(mainWindow); return }
      maintenanceRequested = true
      if (mainWindow) revealWindow(mainWindow)
      updateRequested = argv.includes(RUNTIME_UPDATE_EXIT_ARGUMENT)
      app.quit(); return
    }
    if (parseAgentDeepLink(argv)) navigateDeepLink(argv)
    else if (mainWindow) revealWindow(mainWindow)
  })

  app.whenReady().then(async () => {
    // Installer rendezvous with no existing instance must not start a new Host.
    if (maintenanceLaunch) { exitAllowed = true; app.quit(); return }
    let configuration
    try {
      configuration = product.kind === 'runtime' ? { apiBaseUrl: 'https://runtime.invalid', source: 'runtime-local' } : resolveApiConfiguration({
        environmentValue: process.env.AID_AGENT_API_BASE_URL,
        userDataPath: app.getPath('userData'),
        resourcesPath: process.resourcesPath,
      })
    } catch (error) {
      logLifecycle('startup-configuration-failed', error instanceof Error ? error.message : 'unknown')
      throw error
    }
    apiBaseUrl = configuration.apiBaseUrl
    contentSecurityPolicy = createContentSecurityPolicy(apiBaseUrl)
    registerRendererProtocol(protocol)
    // Electron stores handlers per session. Register the in-memory capture
    // session before the Host can open a hidden window.
    if (product.kind === 'runtime') registerRendererProtocol(session.fromPartition(SCREEN_CAPTURE_PARTITION).protocol, true)
    logLifecycle('api-configuration-loaded', configuration.source)
    nativeTheme.themeSource = 'system'
    const menuTemplate = applicationMenuTemplate(process.platform, product.kind)
    Menu.setApplicationMenu(menuTemplate.length ? Menu.buildFromTemplate(menuTemplate) : null)
    initializeDesktopUpdater()
    initializeRuntimeDesktopOccupancy()
    let cleanInstallation: Awaited<ReturnType<typeof prepareRuntimeInstallation>> | undefined
    try {
      if (product.runtimeEnabled && product.nodeExecutable && product.hostEntry && product.runtimeHome) {
        const legacyHome = product.runtimeHome
        if (product.kind === 'runtime') {
          const installationOptions = { legacyHome, userDataPath: app.getPath('userData'), appId: product.appId,
            node: product.nodeExecutable, hostEntry: product.hostEntry, executable: process.execPath,
            ...(smokeMode ? { stopLegacy: async () => {} } : {}) }
          cleanInstallation = await prepareRuntimeInstallation(installationOptions)
          attachRuntimeSupervisor(cleanInstallation.home)
          const pendingCleanup = new Set<string>(cleanInstallation.priorHome ? [cleanInstallation.priorHome] : [])
          runtimeConnectionRecovery = new RuntimeCleanConnection({ metadataHome: cleanInstallation.metadataHome,
            hostEntry: product.hostEntry, legacyHome, previousHome: cleanInstallation.priorHome,
            home: () => product.runtimeHome!, supervisor: () => runtimeSupervisor!,
            beforeChange: async () => { runtimeReleases?.bindingChanged(); await runtimeSelections?.invalidate(); await updateIntent?.clear() },
            afterChange: async () => {
              runtimeReleases?.bindingChanged()
              for (const home of pendingCleanup) await cleanupRuntimePreviousHome(installationOptions, home).catch(() => 'cleanup_failed')
              pendingCleanup.clear()
            },
            replaceHome: async (target, prepare) => {
              const previous = product.runtimeHome!
              const oldSupervisor = runtimeSupervisor!
              let retired = false
              const prepareAndClose = async (home: string) => {
                await prepare(home)
                if (oldSupervisor.instanceId) await oldSupervisor.closeForConnectionRecovery()
                else await oldSupervisor.exitForReplacement()
                retired = true
              }
              let home: string
              try {
                home = target
                  ? await selectRuntimeConnection(installationOptions, target, prepareAndClose)
                  : await rotateRuntimeConnection(installationOptions, previous, prepareAndClose)
              } catch (error) {
                if (retired) attachRuntimeSupervisor(previous)
                else oldSupervisor.suspend(false)
                throw error
              }
              if (previous !== home) pendingCleanup.add(previous)
              attachRuntimeSupervisor(home)
              return home
            } })
          await runtimeConnectionRecovery.resume()
        } else attachRuntimeSupervisor(legacyHome)
      }
    } catch {
      // Existing local logs remain available even when Host initialization fails.
      logLifecycle('runtime-host-initialization-failed')
    }
    initializeRuntimeReleases()
    registerDesktopIpc()
    await createWindow()
    runtimeReleases?.start()
    if (product.kind === 'runtime' && !smokeMode) {
      const startup = app.isPackaged && process.platform === 'win32'
        ? new RuntimeStartup(app, app.getPath('userData'), process.execPath, product.appId) : null
      try { startup?.initialize() } catch { logLifecycle('runtime-login-registration-failed') }
      runtimeTray = new Tray(await app.getFileIcon(process.execPath))
      runtimeTray.setToolTip(product.productName)
      trayStartup = startup
      refreshTrayMenu()
      runtimeTray.on('double-click', () => { if (mainWindow) revealWindow(mainWindow) })
      if (runtimeSupervisor) {
        const signal = runtimeStartupAbort.signal
        void (async () => {
          // Old installation resume records are not new-generation startup prerequisites.
          const intent = await updateIntent?.read().catch(() => undefined)
          if (signal.aborted || maintenanceRequested || runtimeConnectionRecovery?.busy || await runtimeConnectionRecovery?.registrationBlocksExecution()) return
          const reply = await runtimeSupervisor!.request({ request_id: randomUUID(), method: 'getState', params: {} }, signal)
          if (signal.aborted) return
          if (reply.code !== 0) throw new Error('RuntimeStartupStateRejected')
          const recovered = runtimeSupervisor!.recoveredAfterInterruption
          const startupState = reply.result as { state?: string } | null
          const reconciling = startupState?.state === 'reconciling'
          if (!maintenanceRequested && !runtimeConnectionRecovery?.busy && (cleanInstallation?.fresh && cleanInstallation.migrated || shouldResumeRuntime({ intent, recovered, login: loginLaunch, reconciling }))) await resumeRuntimeAtLogin(value => {
            if (maintenanceRequested || runtimeConnectionRecovery?.busy) throw new Error('RuntimeMaintenanceInProgress')
            return runtimeSupervisor!.request(value, signal)
          }, undefined, signal)
          if (intent !== undefined && !signal.aborted && !maintenanceRequested && !runtimeConnectionRecovery?.busy) await updateIntent?.clear()
        })().catch(() => {
          if (signal.aborted) return
          logLifecycle('runtime-login-resume-failed')
          if (mainWindow) revealWindow(mainWindow)
        })
      }
    }
    if (pendingDeepLink) {
      const deepLink = pendingDeepLink
      pendingDeepLink = null
      navigateDeepLink([deepLink])
    } else {
      if (product.kind === 'desktop') navigateDeepLink(process.argv)
    }
  }).catch((error) => {
    logLifecycle('startup-failed', error instanceof Error ? error.name : 'unknown')
    if (product.kind === 'runtime') dialog.showErrorBox('Runtime 启动失败', '新版运行目录或安装资源无法初始化。请检查当前用户的目录权限、Windows凭据保护和安装文件完整性。旧版本历史记录不会作为启动条件。')
    app.exit(1)
  })

  app.on('activate', () => {
    if (!mainWindow) {
      createWindow().catch((error) => logLifecycle('activate-failed', error instanceof Error ? error.name : 'unknown'))
    }
  })

  app.on('window-all-closed', () => {
    if (product.kind === 'desktop' && shouldQuitWhenAllWindowsClosed(process.platform)) app.quit()
  })

  app.on('before-quit', (event) => {
    runtimeStartupAbort.abort()
    desktopUpdater?.stop()
    // 退出清理（设计 6.1）：先销毁采集窗口，不等网络（画面随窗口消失）
    screenCapture.destroy()
    if (!runtimeSupervisor || exitAllowed) {
      if (runtimeConnectionRecovery instanceof RuntimeCleanConnection) runtimeConnectionRecovery.dispose()
      runtimeReleases?.dispose()
      runtimeDesktopOccupancy?.setOccupied(false)
      runtimeTray?.destroy()
      return
    }
    if (runtimeConnectionRecovery?.busy) { event.preventDefault(); if (mainWindow) revealWindow(mainWindow); return }
    event.preventDefault(); quitting = true
    if (exitPending) return
    exitPending = true
    void (async () => {
      const intent = updateIntent
      const exitMode = (): RuntimeExitMode => pendingReleaseInstaller || updateRequested ? 'update' : maintenanceRequested ? 'uninstall' : 'quit'
      let previousState: unknown
      let recordedMode: RuntimeExitMode | undefined
      await runtimeSupervisor!.stopAndExit(undefined, intent ? async ({ state }) => {
        previousState = state
        const mode = exitMode()
        if (mode !== 'quit') { await intent.recordExit(mode, state); recordedMode = mode }
      } : undefined)
      await runtimeSelections?.invalidate()
      // Ordinary quit saves only after safe shutdown. Also honor an installer that arrived during the drain.
      let mode = exitMode()
      while (intent && mode !== recordedMode) {
        try { await intent.recordExit(mode, previousState) } catch { logLifecycle('runtime-exit-intent-save-failed') }
        recordedMode = mode
        mode = exitMode()
      }
      if (pendingReleaseInstaller) {
        const { file, entry, expiresAt } = pendingReleaseInstaller
        try {
          await scheduleRuntimeInstaller(file, entry, { nodeExecutable: product.nodeExecutable!, stateDirectory: runtimeReleaseDirectory,
            systemRoot: process.env.SystemRoot ?? 'C:\\Windows', pid: process.pid, executable: process.execPath, expiresAt })
        } catch {
          attachRuntimeSupervisor(product.runtimeHome!)
          throw new RuntimeReleaseError('无法打开 Windows 安装包，请重试。')
        }
      }
      exitAllowed = true; app.quit()
    })().catch(async (error: unknown) => {
      quitting = false
      const action = maintenanceRequested ? (updateRequested ? '升级' : '卸载') : '退出'
      maintenanceRequested = false; updateRequested = false
      pendingReleaseInstaller = null
      if (mainWindow) revealWindow(mainWindow)
      if (error instanceof RuntimeReleaseError) {
        await dialog.showMessageBox({ type: 'warning', title: '未能打开安装包', message: error.message })
        return
      }
      await dialog.showMessageBox({ type: 'warning', title: '执行仍需收尾', message: `当前任务仍在收尾，${action}暂未完成。程序和任务记录保留。请在“连接检查与恢复”中检查并恢复网络；停止仍失败时点击“登记重启恢复”，登记成功后正常重启Windows，再继续恢复或安装。历史记录待核对不会阻止退出客户端。` })
    }).finally(() => { exitPending = false })
  })
}
