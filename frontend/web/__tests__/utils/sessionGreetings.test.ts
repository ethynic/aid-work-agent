import { describe, it, expect } from 'vitest'
import { greetingForSubagent, DEFAULT_GREETING } from '../../utils/sessionGreetings'

/** P0.5 多语言改造后：静态配置用 summaryKey/labelKey（展示侧 t()），message 保持原文 */
function greetingTextLength(g: { summary?: string; summaryKey?: string }): number {
  return (g.summaryKey ?? g.summary ?? '').trim().length
}

describe('greetingForSubagent', () => {
  it('recruiting-operator 返回专属摘要与 3 个快捷按钮（含牛人主动入口）', () => {
    const g = greetingForSubagent('recruiting-operator')
    expect(g).not.toBeNull()
    expect(greetingTextLength(g!)).toBeGreaterThan(0)
    expect(g!.summaryKey).toBeTruthy()
    expect(g!.prompts.length).toBe(3)
    const inbound = g!.prompts.find(p => p.labelKey === 'chat.greeting.recruiting.filterInbound')
    expect(inbound).toBeDefined()
    expect(inbound!.message).toBe('帮我筛选主动和我们打招呼的牛人简历')
    // 既有「筛选简历」入口保持并列在前
    expect(g!.prompts[0]!.labelKey).toBe('chat.greeting.recruiting.filterResume')
  })

  it('每个已配置智能体都有非空摘要 key 且至少 2 个快捷按钮', () => {
    const types = [
      'recruiting-operator', 'video-agent', 'travel-consultant',
      'after-sales', 'competitor-research', 'complaint-handling', 'contract-archive-review',
      'customer-followup', 'order-processing', 'pre-sales', 'social-media-operations',
    ]
    for (const type of types) {
      const g = greetingForSubagent(type)
      expect(g, `subagent ${type} 应有空态配置`).not.toBeNull()
      expect(greetingTextLength(g!)).toBeGreaterThan(0)
      expect(g!.prompts.length).toBeGreaterThanOrEqual(2)
      for (const p of g!.prompts) {
        // 静态配置走 labelKey；message（填入输入框的预设数据）保持非空
        expect((p.labelKey ?? p.label ?? '').trim().length).toBeGreaterThan(0)
        expect(p.message.trim().length).toBeGreaterThan(0)
      }
    }
  })

  it('未配置的 subagent 返回 null（由调用方兜底）', () => {
    expect(greetingForSubagent('unknown-agent')).toBeNull()
  })

  it('null/undefined 返回 null', () => {
    expect(greetingForSubagent(null)).toBeNull()
    expect(greetingForSubagent(undefined)).toBeNull()
  })

  it('DEFAULT_GREETING 提供通用摘要与通用快捷按钮（主智能体兜底）', () => {
    expect(greetingTextLength(DEFAULT_GREETING)).toBeGreaterThan(0)
    expect(DEFAULT_GREETING.summaryKey).toBeTruthy()
    expect(DEFAULT_GREETING.prompts.length).toBeGreaterThanOrEqual(1)
  })
})
