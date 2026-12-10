import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { applyLocale } from '@/i18n'
import { beforeEach, expect, it, vi } from 'vitest'
import XiaohongshuConnector from '@/components/connections/XiaohongshuConnector.vue'
import {
  advanceXiaohongshuBatch, createXiaohongshuBatch, getXiaohongshuAction, getXiaohongshuBatch,
  getXiaohongshuDevice, listXiaohongshuBatches, startXiaohongshuAction,
} from '@/api/localTools'

vi.mock('@/api/localTools', () => ({
  getXiaohongshuAction: vi.fn(),
  listXiaohongshuBatches: vi.fn(),
  getXiaohongshuBatch: vi.fn(),
  advanceXiaohongshuBatch: vi.fn(),
  createXiaohongshuBatch: vi.fn(),
  getXiaohongshuDevice: vi.fn(),
  startXiaohongshuAction: vi.fn(),
}))
vi.mock('@/composables/useTenantAuth', () => ({
  useTenantAuth: () => ({
    admin: ref({ user_id: 'user-a' }), isInitialized: ref(true), isLoggedIn: ref(true), logout: vi.fn(),
  }),
}))
vi.mock('vue-router', () => ({
  RouterLink: { template: '<a><slot /></a>' },
  useRoute: () => ({ params: { tenant_id: 'tenant-a' } }),
}))

function mountConnector() {
  return mount(XiaohongshuConnector, {
    global: { stubs: { AppHeader: true }, provide: { toggleSidebar: () => undefined } },
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(listXiaohongshuBatches).mockResolvedValue({ batches: [], has_more: false })
})

it('扫码提示不声称登录成功，打开操作仍使用界面显示的设备', async () => {
  vi.mocked(getXiaohongshuDevice).mockResolvedValue({
    status: 'ready', device: { device_id: 'device-a', name: '办公电脑' },
  })
  vi.mocked(startXiaohongshuAction).mockResolvedValueOnce('login-id').mockResolvedValueOnce('open-id')
  vi.mocked(getXiaohongshuAction).mockResolvedValueOnce({ status: 'qr_ready' })
    .mockResolvedValueOnce({ status: 'failed', code: 'XHS_LOGIN_REQUIRED' })
  const wrapper = mountConnector()
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('办公电脑')
    const click = (label: string) => wrapper.findAll('button').find(button => button.text() === label)!.trigger('click')
    await click('扫码登录')
    await flushPromises()
    expect(wrapper.text()).toContain('二维码已显示在所选设备')
    expect(wrapper.text()).not.toContain('已用登录会话打开')
    await click('打开小红书')
    await flushPromises()
    expect(wrapper.text()).toContain('请先扫码登录')
    expect(vi.mocked(startXiaohongshuAction).mock.calls.map(args => args.slice(0, 2)))
      .toEqual([['login', 'device-a'], ['open', 'device-a']])
  } finally {
    wrapper.unmount()
  }
})

it('用户用当前设备发起扫描，完成后能看到带证据的交接记录', async () => {
  const profile = 'https://www.xiaohongshu.com/user/profile/' + 'a'.repeat(24)
  const candidate = 'https://www.xiaohongshu.com/user/profile/' + 'b'.repeat(24)
  vi.mocked(getXiaohongshuDevice).mockResolvedValue({
    status: 'ready', radar_status: 'ready', device: { device_id: 'device-a', name: '办公电脑' },
  })
  const queued = {
    id: 'run-a', device_id: 'device-a', state: 'queued' as const, pause_code: null,
    created_at: '2026-12-10T00:00:00Z', updated_at: '2026-12-10T00:00:00Z',
    source_count: 1, notes_read: 0, comments_read: 0, candidate_count: 0,
    sources: [], candidates: [], note_limit: 3, comment_limit: 20, keywords: ['客服'],
  }
  const done = {
    ...queued, state: 'partial' as const, notes_read: 1, comments_read: 7, candidate_count: 1,
    candidates: [{ profile_url: candidate, nickname: '示例候选', level: 'qualified' as const, evidence: [{
      source_profile_url: profile, note_id: 'note-a', note_title: '某篇笔记', comment_id: 'comment-1',
      quote: '我们公司想接客服系统', reasons: [{ kind: 'intent' as const, value: '想接' }],
    }] }],
  }
  vi.mocked(createXiaohongshuBatch).mockResolvedValue(queued)
  vi.mocked(advanceXiaohongshuBatch).mockResolvedValue(done)
  vi.mocked(getXiaohongshuBatch).mockResolvedValue(done)
  const wrapper = mountConnector()
  try {
    await flushPromises()
    await wrapper.find('textarea').setValue(profile)
    await wrapper.find('#xhs-lead-keywords').setValue('客服')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(vi.mocked(createXiaohongshuBatch).mock.calls[0][0]).toMatchObject({
      device_id: 'device-a', profile_urls: [profile], keywords: ['客服'],
    })
    expect(advanceXiaohongshuBatch).toHaveBeenCalledWith('run-a', expect.any(AbortSignal))
    expect(wrapper.text()).toContain('部分读取')
    expect(wrapper.text()).toContain('我们公司想接客服系统')
    await wrapper.find('button[aria-label*="交接记录"]').trigger('click')
    await flushPromises()
    expect(getXiaohongshuBatch).toHaveBeenCalledWith('run-a', expect.any(AbortSignal))
    expect(advanceXiaohongshuBatch).toHaveBeenCalledTimes(1)
    await applyLocale('en')
    await flushPromises()
    expect(wrapper.text()).toContain('Handoff records')
    expect(wrapper.text()).toContain('Intent to deploy or inquire: 想接')
    expect(wrapper.text()).toContain('我们公司想接客服系统')
  } finally {
    wrapper.unmount()
    await applyLocale('zh-CN')
  }
})
