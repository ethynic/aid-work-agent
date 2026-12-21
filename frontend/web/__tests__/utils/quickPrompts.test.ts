import { describe, it, expect } from 'vitest'
import { quickPromptsForSubagent } from '../../utils/quickPrompts'

describe('quickPromptsForSubagent', () => {
  it('recruiting-operator 返回「筛选简历」快捷按钮（一键演示闭环入口）', () => {
    const prompts = quickPromptsForSubagent('recruiting-operator')
    expect(prompts.length).toBeGreaterThanOrEqual(1)
    // P0.5 i18n 抽取后按钮文案走 labelKey（chat.greeting.recruiting.filterResume），由渲染层解析
    expect(prompts[0]!.labelKey).toBe('chat.greeting.recruiting.filterResume')
    expect(prompts[0]!.message).toBe('帮我筛选简历')
  })

  it('recruiting-operator 含「筛选主动打招呼的牛人」按钮，与「筛选简历」并列', () => {
    const prompts = quickPromptsForSubagent('recruiting-operator')
    const inbound = prompts.find(p => p.labelKey === 'chat.greeting.recruiting.filterInbound')
    expect(inbound).toBeDefined()
    expect(inbound!.message).toBe('帮我筛选主动和我们打招呼的牛人简历')
    // 既有「筛选简历」入口保持并列且在前
    expect(prompts[0]!.labelKey).toBe('chat.greeting.recruiting.filterResume')
    expect(prompts.indexOf(inbound!)).toBeGreaterThan(0)
  })

  it('未配置的 subagent 返回空数组（不渲染）', () => {
    expect(quickPromptsForSubagent('travel-consultant')).toEqual([])
  })

  it('null/undefined 返回空数组', () => {
    expect(quickPromptsForSubagent(null)).toEqual([])
    expect(quickPromptsForSubagent(undefined)).toEqual([])
  })
})
