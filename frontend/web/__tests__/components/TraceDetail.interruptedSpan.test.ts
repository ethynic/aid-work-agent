import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import TraceDetail from '@/components/saas/TraceDetail.vue'
import { getTraceDetail } from '@/api/monitor'

// mockRouteParams 可按用例改写：分段横幅逻辑依赖 trace_id 中的段号（:N）
const { mockRouteParams } = vi.hoisted(() => ({ mockRouteParams: { trace_id: 'fixture' } }))

vi.mock('vue-router', () => ({ useRoute: () => ({ params: mockRouteParams }), useRouter: () => ({ back: vi.fn(), push: vi.fn() }) }))
vi.mock('@/api/monitor', () => ({ getTraceDetail: vi.fn() }))

describe('Trace timeline status rendering', () => {
  it.each([
    ['interrupted', '已中断'], ['waiting', '等待用户回复'], ['paused', '已暂停'], ['cancelled', '已取消'],
  ])('never shows an unfinished %s tool as a green successful span', async (status, label) => {
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'fixture', status, tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [{ span_id: 'fixture-tool', name: 'boss_resume_next', span_type: 'tool', status, duration_ms: 1 } as any],
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    const dot = wrapper.get('.rounded-full.inline-block')
    expect(dot.attributes('title')).toBe(label)
    expect(dot.classes()).toContain('bg-warning-500')
    expect(wrapper.findAll('.bg-success-500')).toHaveLength(0)
    expect(wrapper.text()).toContain(label)
    wrapper.unmount()
  })

  it('shows continuation banner for a historical waiting segment while runner is still running', async () => {
    mockRouteParams.trace_id = 'tr_runner_x:1'
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'tr_runner_x:1', status: 'waiting', tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [{ span_id: 'sp-ask', name: 'tool:ask_user', span_type: 'tool', status: 'waiting', duration_ms: 997 } as any],
      runner_segments: [
        { trace_id: 'tr_runner_x:1', status: 'waiting', created_at: null, duration_ms: 1 },
      ],
      runner_status: 'running',
      runner_attempt: 2,
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('仍在后台运行')
    expect(wrapper.text()).toContain('等待用户回复')
    wrapper.unmount()
  })

  it('shows continuation banner with jump button when a newer trace segment exists', async () => {
    mockRouteParams.trace_id = 'tr_runner_x:1'
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'tr_runner_x:1', status: 'waiting', tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [],
      runner_segments: [
        { trace_id: 'tr_runner_x:1', status: 'waiting', created_at: null, duration_ms: 1 },
        { trace_id: 'tr_runner_x:2', status: 'completed', created_at: null, duration_ms: 1 },
      ],
      runner_status: 'completed',
      runner_attempt: 2,
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('已在后续轮继续')
    const btn = wrapper.findAll('button').find(b => b.text().includes('追踪段'))
    expect(btn).toBeTruthy()
    expect(btn!.text()).toContain('2')
    wrapper.unmount()
  })

  it('does not show continuation banner when no newer segment and runner not running', async () => {
    mockRouteParams.trace_id = 'tr_runner_x:1'
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'tr_runner_x:1', status: 'waiting', tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [],
      runner_segments: [
        { trace_id: 'tr_runner_x:1', status: 'waiting', created_at: null, duration_ms: 1 },
      ],
      runner_status: 'waiting',
      runner_attempt: 1,
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('仍在后台运行')
    expect(wrapper.text()).not.toContain('已在新的追踪段继续')
    wrapper.unmount()
  })

  it('shows continuation banner for a non-segmented waiting trace while the resumed round is running', async () => {
    // 非分段形态（durable_sleep 未启用）：恢复轮与等待快照共用 trace_id，
    // 恢复轮运行中 runner_status=running / attempt=2，快照行仍是 waiting
    mockRouteParams.trace_id = 'tr_runner_9c48c8fcaa5845c790ded02cdd0a31af'
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'tr_runner_9c48c8fcaa5845c790ded02cdd0a31af', status: 'waiting', tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [{ span_id: 'sp-ask', name: 'tool:ask_user', span_type: 'tool', status: 'waiting', duration_ms: 997 } as any],
      runner_segments: [],
      runner_status: 'running',
      runner_attempt: 2,
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('仍在后台运行')
    expect(wrapper.text()).toContain('第 2 轮')
    wrapper.unmount()
  })

  it('shows continuation banner for a non-segmented waiting trace whose runner already advanced', async () => {
    // 终态落库缺口兜底：恢复轮已完成（attempt=2）但快照行仍停留在 waiting
    mockRouteParams.trace_id = 'tr_runner_9c48c8fcaa5845c790ded02cdd0a31af'
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'tr_runner_9c48c8fcaa5845c790ded02cdd0a31af', status: 'waiting', tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [],
      runner_segments: [],
      runner_status: 'completed',
      runner_attempt: 2,
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('已在后续轮继续')
    wrapper.unmount()
  })

  it('does not show continuation banner for a non-segmented waiting trace on its first round', async () => {
    // 首轮等待（attempt=1，用户未回复）：不得误报「已继续」横幅
    mockRouteParams.trace_id = 'tr_runner_9c48c8fcaa5845c790ded02cdd0a31af'
    vi.mocked(getTraceDetail).mockResolvedValue({ success: true,
      trace: { trace_id: 'tr_runner_9c48c8fcaa5845c790ded02cdd0a31af', status: 'waiting', tags: [], total_tokens: 0, duration_ms: 1 } as any,
      spans: [],
      runner_segments: [],
      runner_status: 'waiting',
      runner_attempt: 1,
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('仍在后台运行')
    expect(wrapper.text()).not.toContain('已在后续轮继续')
    wrapper.unmount()
  })

  it('distinguishes superseded_by_other_client from generic superseded', async () => {
    vi.mocked(getTraceDetail).mockResolvedValue({
      success: true,
      trace: {
        trace_id: 'fixture',
        status: 'superseded',
        termination_reason: 'superseded_by_other_client',
        tags: ['superseded'],
        total_tokens: 0,
        duration_ms: 1,
      } as any,
      spans: [],
    })
    const wrapper = mount(TraceDetail, { global: { stubs: { FullscreenJsonViewer: true } } })
    await flushPromises()
    expect(wrapper.text()).toContain('被其他端新消息中断')
    wrapper.unmount()
  })
})
