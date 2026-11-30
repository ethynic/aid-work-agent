/**
 * 采集页启动失败上报（设计 6.1）：缺会话编号或不完整桥立即经 sendPageMessage 上报 closed，
 * 桥完全存在时不抛未捕获异常，只留固定标记的 console 输出给 Main 的 console-message 收场。
 * index.ts 顶层会自动启动：先按住 console.error 再动态导入，避免导入期的失败输出混进结果。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ScreenCaptureBridge } from '../bridge'

let startScreenCapture: (globalObject: Record<string, unknown>) => void
let startFailedMark: string

function fakeBridge(overrides: Partial<Record<'params' | 'onHostMessage' | 'sendPageMessage', unknown>> = {}) {
  return {
    params: { sessionId: '', stunUrls: ['stun:a:3478'] },
    onHostMessage: vi.fn(() => () => {}),
    sendPageMessage: vi.fn(),
    ...overrides,
  } as unknown as ScreenCaptureBridge
}

beforeEach(async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const module = await import('../index')
  startScreenCapture = module.startScreenCapture
  startFailedMark = module.START_FAILED_MARK
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('采集页启动失败上报', () => {
  it('缺会话编号：立即经桥上报 closed connect_failed，不订阅 Host 消息', () => {
    const bridge = fakeBridge()
    vi.stubGlobal('screenCapture', bridge)
    startScreenCapture(globalThis as unknown as Record<string, unknown>)
    expect(bridge.sendPageMessage).toHaveBeenCalledWith({ kind: 'closed', reason: 'connect_failed' })
    expect(bridge.onHostMessage).not.toHaveBeenCalled()
  })

  it('桥形状不完整但 sendPageMessage 可用：同样上报 closed，不抛出', () => {
    const bridge = fakeBridge({ onHostMessage: undefined })
    vi.stubGlobal('screenCapture', bridge)
    expect(() => startScreenCapture(globalThis as unknown as Record<string, unknown>)).not.toThrow()
    expect(bridge.sendPageMessage).toHaveBeenCalledWith({ kind: 'closed', reason: 'connect_failed' })
  })

  it('桥完全不存在：不抛未捕获异常，console.error 带固定标记给 Main 收场', () => {
    expect(() => startScreenCapture(globalThis as unknown as Record<string, unknown>)).not.toThrow()
    expect(console.error).toHaveBeenCalledWith(startFailedMark, expect.anything())
    expect(startFailedMark).toBe('screen-capture-start-failed')
  })
})
