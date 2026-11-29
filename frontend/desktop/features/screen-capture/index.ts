/**
 * 隐藏采集窗口的页面入口（设计 6.1）。无界面：加载后立即建连，等 Host 的同机判定，
 * 确认非本机才采集。窗口随会话结束被壳销毁，页面不监听任何 UI 事件。
 */
import { getScreenCaptureBridge } from './bridge'
import { ScreenCaptureClient } from './screenCaptureClient'

/** 启动失败且桥不可用时的固定标记：Main 的 console-message 监听按它结算窗口（main.ts） */
export const START_FAILED_MARK = 'screen-capture-start-failed'

/**
 * 页面启动。启动失败要立即结算，不让窗口静默挂着等 Host 的 30 秒建连超时（设计 6.1）：
 * globalThis.screenCapture 存在（含缺会话编号）时经 sendPageMessage 上报 closed；
 * 桥完全不存在时无法上报，只留下带固定标记的 console 输出给 Main 收场。
 */
export function startScreenCapture(globalObject: Record<string, unknown>): void {
  try {
    const bridge = getScreenCaptureBridge()
    if (!bridge.params.sessionId) throw new Error('screen capture session id missing')
    new ScreenCaptureClient(bridge).start()
    return
  } catch (error) {
    const candidate = globalObject['screenCapture']
    const send = candidate !== null && typeof candidate === 'object'
      ? (candidate as Record<string, unknown>)['sendPageMessage']
      : null
    if (typeof send === 'function') {
      ;(send as (message: unknown) => void)({ kind: 'closed', reason: 'connect_failed' })
      return
    }
    console.error(START_FAILED_MARK, error)
  }
}

startScreenCapture(globalThis as unknown as Record<string, unknown>)
