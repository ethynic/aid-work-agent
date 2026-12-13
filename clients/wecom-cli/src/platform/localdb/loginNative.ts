import { parentPort, workerData } from 'node:worker_threads'
import type { NativeApi } from '@aid/win32-native-input'

type WindowProbe = Pick<NativeApi, 'snapshotProcesses' | 'enumWindows' | 'getWindowThreadProcessId' |
  'getClassName' | 'getWindowText' | 'isWindowVisible' | 'isIconic' | 'getWindowRect'>

/** Only the unambiguous visible case. Login, restore and multi-window selection stay in PowerShell. */
export function visibleLogin(api: WindowProbe, version: (pid: number, exe: string) => string | undefined) {
  const pids = new Set(api.snapshotProcesses().filter(p => p.exeName.toLowerCase() === 'wxwork.exe').map(p => p.pid))
  const windows: number[] = []
  if (!pids.size || !api.enumWindows(hwnd => { windows.push(hwnd); return true })) return
  let selected: number | undefined
  for (const hwnd of windows) {
    const { pid } = api.getWindowThreadProcessId(hwnd)
    if (!pids.has(pid) || !api.isWindowVisible(hwnd) || api.isIconic(hwnd) ||
        api.getClassName(hwnd) !== 'WeWorkWindow' || api.getWindowText(hwnd) !== '企业微信') continue
    const rect = api.getWindowRect(hwnd)
    if (!rect) return
    if (rect.right - rect.left < 600 || rect.bottom - rect.top < 400) continue
    if (selected) return
    selected = pid
  }
  if (!selected) return
  const fileVersion = version(selected, 'WXWork.exe')
  if (fileVersion) return { login_state: 'online', window_pid: selected, window_version: fileVersion }
}

if (parentPort && workerData === 'wecom-login') {
  const { createKoffiApi, DpiPhysicalScope, readProcessFileVersion } = await import('@aid/win32-native-input')
  const api = createKoffiApi()
  parentPort.on('message', () => {
    const scope = DpiPhysicalScope.enter(api)
    let result
    try { result = visibleLogin(api, readProcessFileVersion) } finally { scope.dispose() }
    parentPort!.postMessage(result)
  })
}
