/**
 * AppHeader 会话感知智能体名显示单测
 *
 * 验证场景（2026-12-09 历史会话冒名显示修复）：
 * - 租户取消某数字员工授权后打开其历史会话（currentSubagentId == null 且
 *   可用列表无 main），传入 sessionAgentLabel 时头部显示原智能体名，
 *   不再冒名显示"第一个可用智能体"
 * - 未传 sessionAgentLabel 时保持旧的兜底行为（第一个可用智能体名）
 * - currentSubagentId 命中可用列表时按命中项显示，不受 sessionAgentLabel 影响
 */
import { describe, it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'

// 轻量化：屏蔽子组件与路由依赖（本测试只断言头部名称渲染）
vi.mock('@/components/LanguageSwitcher.vue', () => ({ default: { template: '<span />' } }))
vi.mock('@/components/notifications/NotificationBell.vue', () => ({ default: { template: '<span />' } }))
vi.mock('vue-router', () => ({ useRoute: () => ({ path: '/t/tenant_x/chat' }) }))

import AppHeader from '@/components/AppHeader.vue'
import type { AgentItem } from '@/api/saasPermissions'

const agents: AgentItem[] = [
  { agent_id: 'ai-lead-scout', name: 'AI寻客助手' } as AgentItem,
  { agent_id: 'data-analysis', name: '数据分析专家' } as AgentItem,
]

function mountHeader(props: Record<string, unknown>) {
  return mount(AppHeader, {
    props: {
      title: '新会话',
      availableSubagents: agents,
      currentSubagentId: null,
      ...props,
    } as any,
  })
}

describe('AppHeader sessionAgentLabel', () => {
  it('已迁移的微信营销会话保留原标题，且切换菜单不再提供旧入口', async () => {
    const wrapper = mountHeader({
      currentSubagentId: 'old-marketing-instance',
      availableSubagents: [
        ...agents,
        { agent_id: 'weixin-marketing', name: '旧微信营销入口' },
        { agent_id: 'weixin-copy', subagent_type: 'weixin-marketing', instance_id: 'old-marketing-instance', name: '历史微信运营' },
      ],
    })
    await wrapper.get('button[title="历史微信运营"]').trigger('click')
    expect(wrapper.text()).toContain('数据分析专家')
    expect(wrapper.find('span[title="历史微信运营"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('旧微信营销入口')
  })

  it('传入 sessionAgentLabel 时显示原智能体名，不冒名显示第一个可用智能体', () => {
    const wrapper = mountHeader({ sessionAgentLabel: 'AI获客' })
    expect(wrapper.text()).toContain('AI获客')
    expect(wrapper.text()).not.toContain('AI寻客助手')
  })

  it('未传 sessionAgentLabel 时保持旧兜底（显示第一个可用智能体名）', () => {
    const wrapper = mountHeader({})
    expect(wrapper.text()).toContain('AI寻客助手')
  })

  it('currentSubagentId 命中可用列表时按命中项显示，忽略 sessionAgentLabel', () => {
    const wrapper = mountHeader({ currentSubagentId: 'data-analysis', sessionAgentLabel: 'AI获客' })
    expect(wrapper.text()).toContain('数据分析专家')
    expect(wrapper.text()).not.toContain('AI获客')
  })
})
