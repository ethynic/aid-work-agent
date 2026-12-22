/**
 * JobDetail 组件挂载冒烟测试
 *
 * 职位管理拆分为「列表页 + 路由化详情页」后，验证详情页：
 * - 按路由 jobId 加载职位详情并渲染职位名
 * - 三个 tab（基本信息/沟通话术/关联简历）按计数渲染，默认落在基本信息
 * - 关联简历 tab 用 listResumes({ job_id }) 服务端筛选（job_id 强关联契约）
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

// 路由桩：demo 段职位详情路径
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useRoute: () => ({ path: '/recruiting-operator/jobs/job-1', params: { jobId: 'job-1' } }),
}))

vi.mock('vue-toastification', () => ({ useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }) }))

const savePoll = vi.fn()
const initial = { enabled: false, channel: 'wechat', interval_minutes: 15 }
const getJobMock = vi.fn()
const listResumesMock = vi.fn()

vi.mock('@/api/recruitingOperator', () => ({
  JOB_SCRIPT_CATEGORIES: ['初次开场', '了解摸底', '追问细节', '邀约推进', '主动应答'],
  getBossPoll: async () => ({ success: true, data: { ...initial, available: true, device_name: '测试机' } }),
  saveBossPoll: (...args: unknown[]) => savePoll(...args),
  getJob: (...args: unknown[]) => getJobMock(...args),
  listResumes: (...args: unknown[]) => listResumesMock(...args),
  // CRUD 桩（冒烟测试不触发）
  updateJob: vi.fn(),
  deleteJob: vi.fn(),
  createJobScript: vi.fn(),
  updateJobScript: vi.fn(),
  deleteJobScript: vi.fn(),
  getRequirementOptions: vi.fn().mockResolvedValue({ success: false }),
}))

import JobDetail from '@/components/recruiting/JobDetail.vue'

const JOB_FIXTURE = {
  id: 'job-1',
  job_name: 'Python 后端工程师',
  notes: '技术栈：FastAPI',
  status: 'active',
  match_threshold: 70,
  job_requirements: { experience: '3-5年', educations: ['本科'] },
  script_count: 1,
  scripts: [{ id: 's1', job_id: 'job-1', category: '初次开场', title: '开场', content: '您好', sort_order: 0 }],
  script_groups: [
    { category: '初次开场', scripts: [{ id: 's1', job_id: 'job-1', category: '初次开场', title: '开场', content: '您好', sort_order: 0 }] },
  ],
}

describe('JobDetail 挂载冒烟', () => {
  beforeEach(() => {
    getJobMock.mockReset().mockResolvedValue({ success: true, data: { ...JOB_FIXTURE } })
    listResumesMock.mockReset().mockResolvedValue({
      success: true,
      data: {
        items: [{ id: 7, candidate_name: '张三', status: 'new', source: 'boss', images: [] }],
        total: 1, page: 1, page_size: 20,
      },
    })
  })

  it('默认关闭，仅设置申请渠道和检查间隔，开启后每人固定跟进 24 小时，保存防重复提交', async () => {
    const wrapper = mount(JobDetail)
    await flushPromises()
    const panel = wrapper.get('[data-test="boss-poll"]')
    expect(panel.get('[role=switch]').attributes('aria-checked')).toBe('false')
    await panel.get('[role=switch]').trigger('click')
    expect(panel.text()).toContain('开启后')
    expect(panel.text()).toContain('24 小时')
    expect(panel.findAll('select')).toHaveLength(1)
    expect(panel.findAll('input[type=number]')).toHaveLength(1)
    await panel.get('select').setValue('both')
    await panel.get('input[name="interval"]').setValue('1440')
    await panel.get('form').trigger('submit')
    expect(savePoll).not.toHaveBeenCalled()
    await panel.get('input[name="interval"]').setValue('5')
    savePoll.mockResolvedValue({ success: true, data: { ...initial, enabled: true, available: true } })
    await Promise.all([panel.get('form').trigger('submit'), panel.get('form').trigger('submit')])
    expect(savePoll).toHaveBeenCalledTimes(1)
    expect(savePoll).toHaveBeenCalledWith('job-1', { enabled: true, channel: 'both', interval_minutes: 5 })
  })

  it('加载职位详情并渲染基本信息 tab', async () => {
    const wrapper = mount(JobDetail)
    await flushPromises()

    expect(getJobMock).toHaveBeenCalledWith('job-1')
    expect(wrapper.text()).toContain('Python 后端工程师')
    // tab 带计数
    expect(wrapper.text()).toContain('沟通话术(1)')
    expect(wrapper.text()).toContain('关联简历(1)')
    // 默认基本信息 tab：及格线与要求明细
    expect(wrapper.text()).toContain('匹配及格线')
    expect(wrapper.text()).toContain('3-5年')
  })

  it('关联简历 tab 用 job_id 筛选并渲染候选人行', async () => {
    const wrapper = mount(JobDetail)
    await flushPromises()

    // 挂载即按 job_id 服务端筛选
    expect(listResumesMock).toHaveBeenCalledWith(expect.objectContaining({ job_id: 'job-1' }))
    // 切到关联简历 tab 后渲染候选人行
    await wrapper.findAll('button').filter(b => b.text() === '关联简历(1)')[0].trigger('click')
    expect(wrapper.text()).toContain('张三')
    expect(wrapper.text()).not.toContain('该职位暂无关联简历')
  })

  it('沟通话术 tab 渲染「主动应答」分类徽标（牛人自动应答取材分类）', async () => {
    const wrapper = mount(JobDetail)
    await flushPromises()
    await wrapper.findAll('button').filter(b => b.text() === '沟通话术(1)')[0].trigger('click')
    expect(wrapper.text()).toContain('初次开场')
    expect(wrapper.text()).not.toContain('主动应答')
    wrapper.unmount()

    const withAutoReply = {
      ...JOB_FIXTURE,
      script_count: 2,
      scripts: [
        { id: 's1', job_id: 'job-1', category: '初次开场', title: '开场', content: '您好', sort_order: 0 },
        { id: 's2', job_id: 'job-1', category: '主动应答', title: '主动回复', content: '看了您的经历很匹配', sort_order: 0 },
      ],
      script_groups: [
        { category: '初次开场', scripts: [{ id: 's1', job_id: 'job-1', category: '初次开场', title: '开场', content: '您好', sort_order: 0 }] },
        { category: '主动应答', scripts: [{ id: 's2', job_id: 'job-1', category: '主动应答', title: '主动回复', content: '看了您的经历很匹配', sort_order: 0 }] },
      ],
    }
    getJobMock.mockResolvedValue({ success: true, data: withAutoReply })
    const auto = mount(JobDetail)
    await flushPromises()
    expect(auto.text()).toContain('沟通话术(2)')
    await auto.findAll('button').filter(b => b.text() === '沟通话术(2)')[0].trigger('click')
    expect(auto.text()).toContain('主动应答')
    expect(auto.text()).toContain('看了您的经历很匹配')
    // 「主动应答」分组标题下有行为说明（自动发送本分类排序第一条；不支持 {{ }} 占位符），
    // 说明只在「主动应答」分组渲染（结构化定位，不随其他分组出现）
    const hints = auto.findAll('[data-test="auto-reply-hint"]')
    expect(hints.length).toBe(1)
    expect(hints[0]!.text()).toContain('牛人主动打招呼且评分达标时')
    expect(hints[0]!.text()).toContain('自动原样发送本分类排序第一条')
    expect(hints[0]!.text()).toContain('{{ }}')
    expect(hints[0]!.text()).toContain('不支持')
    auto.unmount()
  })

  it('基本信息显示普通、VIP 与评分三组完整条件', async () => {
    getJobMock.mockResolvedValue({ success: true, data: { ...JOB_FIXTURE, job_requirements: {
      experiences: ['26年毕业', '1年以内'], educations: ['本科'], job_statuses: ['离职-随时到岗'], salary_range: { min: 15, max: 25 },
      vip_filters: { age: { min: 25, max: null }, activity: '今日活跃', gender: '男', not_viewed: '近14天没有', not_exchanged: '近一个月没有', schools: ['985', 'QS 100'], first_degree_only: true, job_hopping: '5年少于3份', boss_keywords: ['HTML'] },
      keywords: ['Vue'], notes: '评分说明',
    } } })
    const wrapper = mount(JobDetail)
    await flushPromises()
    for (const text of ['普通筛选', 'VIP 专享筛选', '评分补充', '26年毕业、1年以内', '15–25K', '25–不限岁', '今日活跃', '近14天没有', '近一个月没有', '985、QS 100', '只看第一学历', '5年少于3份', 'HTML', '评分说明']) expect(wrapper.text()).toContain(text)
    wrapper.unmount()
  })
})
