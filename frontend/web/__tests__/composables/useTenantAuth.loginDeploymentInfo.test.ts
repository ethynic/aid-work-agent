import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'

vi.mock('@/composables/useCreditCheck', () => ({ useCreditCheck: () => ({ checkCreditBeforeAction: vi.fn(async () => true) }) }))

beforeEach(() => {
  vi.resetModules(); localStorage.clear()
  Object.defineProperty(window, 'agentDesktop', { configurable: true, value: undefined })
  Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false })
  Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined })
  // 模拟登录页路由：无 /t/ 前缀（UniversalLogin 在路由 / 完成登录后跳转 /t/{tenant_id}）
  window.history.replaceState({}, '', '/')
})
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('setLogin 后立即拉取部署形态信息（hidden_menus/private_cloud）', () => {
  it('按目标租户携带认证头请求 /me，并填充 hiddenMenus 与 privateCloud', async () => {
    const fetchMock = vi.fn(async (_url: any, _init?: RequestInit) => new Response(JSON.stringify({
      user: { user_id: 'alice', username: 'Alice' },
      tenant: { tenant_id: 'tenant-one', status: 'active' },
      private_cloud: true,
      hidden_menus: ['api_config', 'weixin_agent', 'connect_email'],
    }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    const { useTenantAuth } = await import('@/composables/useTenantAuth')
    const auth = useTenantAuth()
    await auth.setLogin(
      'fixture-token',
      { user_id: 'alice', username: 'Alice', phone: '', role: 'user' },
      { tenant_id: 'tenant-one', company_name: 'Fixture', plan: '', status: 'active' } as any,
    )
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    const headers = (init?.headers ?? {}) as Record<string, string>
    expect(String(url)).toContain('/saas/auth/me')
    expect(headers['Authorization']).toBe('Bearer fixture-token')
    expect(headers['X-Tenant-Id']).toBe('tenant-one')

    // 首屏（刷新前）菜单隐藏与私有云标志即可生效，无需等用户手动刷新
    expect(auth.hiddenMenus.value.has('weixin_agent')).toBe(true)
    expect(auth.hiddenMenus.value.has('connect_email')).toBe(true)
    expect(auth.hiddenMenus.value.has('api_config')).toBe(true)
    expect(auth.privateCloud.value).toBe(true)
  })

  it('/me 响应异常字段（无 user）时不覆盖现有状态', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    const { useTenantAuth } = await import('@/composables/useTenantAuth')
    const auth = useTenantAuth()
    await auth.setLogin(
      'fixture-token',
      { user_id: 'alice', username: 'Alice', phone: '', role: 'user' },
      { tenant_id: 'tenant-one', company_name: 'Fixture', plan: '', status: 'active' } as any,
    )
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(auth.hiddenMenus.value.size).toBe(0)
    expect(auth.privateCloud.value).toBe(false)
  })

  it('/me 拉取失败不阻断登录主流程（fire-and-forget）', async () => {
    const fetchMock = vi.fn(async () => new Response('', { status: 500 }))
    vi.stubGlobal('fetch', fetchMock)
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})

    const { useTenantAuth } = await import('@/composables/useTenantAuth')
    const auth = useTenantAuth()
    await auth.setLogin(
      'fixture-token',
      { user_id: 'alice', username: 'Alice', phone: '', role: 'user' },
      { tenant_id: 'tenant-one', company_name: 'Fixture', plan: '', status: 'active' } as any,
    )

    // 登录态已建立，不受 /me 失败影响；刷新后由 init() 兜底
    expect(auth.isLoggedIn.value).toBe(true)
    expect(auth.hiddenMenus.value.size).toBe(0)
    await flushPromises()
    expect(warnSpy).not.toHaveBeenCalled()  // 500 走 response.ok 分支静默返回
    warnSpy.mockRestore()
  })
})
