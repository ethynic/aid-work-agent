import { pageKind, TargetError, withPage } from './cdp.js'
import { result, stopCode } from './result.js'

const hints: Record<string, string> = {
  INVALID_CONFIGURATION: '请检查本机 Chrome 调试端口配置',
  CHROME_UNAVAILABLE: '无法连接本机 Chrome，请检查调试端口和浏览器是否已启动',
  TARGET_NOT_FOUND: '请在调试 Chrome 中打开智联企业端',
  TARGET_AMBIGUOUS: '存在多个智联企业端或登录标签，请仅保留目标标签',
  TARGET_CHANGED: '原标签已变化，请核对目标后重新查询',
  LOGIN_REQUIRED: '请本人在智联企业端完成登录',
  INPUT_UNAVAILABLE: '请检查 Windows x64 原生输入依赖和桌面解锁状态',
  CANCELLED: '已取消检查',
  TIMEOUT: '检查超时，请检查 Chrome 是否响应',
}

export function localPort() {
  const value = process.env.ZHAOPIN_CDP_PORT ?? '9222'
  return /^\d{1,5}$/.test(value) ? Number(value) : NaN
}

export async function inspect(port: number, signal: AbortSignal, doctor = false) {
  const data: Record<string, unknown> = {
    channel: 'cdp', page: null, logged_in: null, observed_at: new Date().toISOString(),
    capabilities: ['status'],
  }
  if (doctor) {
    data.chrome_connected = null
    data.unique_target = null
    data.native_input = false
    data.interactive = null
    try {
      if (process.platform === 'win32' && process.arch === 'x64') {
        const native = await import('@aid/win32-native-input')
        const api = native.createKoffiApi()
        data.native_input = true
        data.interactive = native.probeInputDesktop(api).interactive
      }
    } catch { /* 保留独立检查项，继续诊断 CDP */ }
  }
  let code = 'OK'
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    code = 'INVALID_CONFIGURATION'
  } else {
    try {
      data.page = await withPage(port, signal, pageKind, async (_, kind) => kind)
      if (doctor) {
        data.chrome_connected = true
        data.unique_target = true
      }
      if (data.page === 'login') {
        data.logged_in = false
        code = 'LOGIN_REQUIRED'
      } else if (doctor && !data.interactive) code = 'INPUT_UNAVAILABLE'
    } catch (error) {
      code = signal.aborted ? stopCode(signal) : error instanceof TargetError ? error.message : 'CHROME_UNAVAILABLE'
      if (doctor && !signal.aborted) {
        data.chrome_connected = error instanceof TargetError
        if (error instanceof TargetError) data.unique_target = false
      }
    }
  }
  return result(code, hints[code] ?? '已定位智联企业域标签，登录与职位状态待核实', data)
}
