import { describe, expect, it } from 'vitest'
import { localizedToolDisplayName, buildToolArgsLookup, type ToolEventLike } from '@/utils/toolNames'

describe('工具显示名本地化（toolNames.ts）', () => {
  it('use_skill 按工具名映射并携带技能名', () => {
    expect(localizedToolDisplayName({
      toolName: 'use_skill', displayName: '加载技能「web-search-pro」', toolArgs: { skill: 'web-search-pro' },
    })).toBe('加载技能「web-search-pro」')
  })

  it('skill_execute 无 toolArgs 时回查同 toolCallId 的 tool_start 参数', () => {
    const lookup = buildToolArgsLookup([
      { type: 'tool_start', toolName: 'skill_execute', toolCallId: 'c1', toolArgs: { skill: 'bid-doc' } },
      { type: 'tool_result', toolName: 'skill_execute', toolCallId: 'c1', success: false },
    ] as ToolEventLike[])
    expect(lookup.size).toBe(1)
    expect(localizedToolDisplayName(
      { toolName: 'skill_execute', toolCallId: 'c1' }, lookup,
    )).toBe('执行技能「bid-doc」')
  })

  it('参数缺失时退回基础标签，不带空占位', () => {
    expect(localizedToolDisplayName({ toolName: 'skill_execute' })).toBe('执行技能')
    expect(localizedToolDisplayName({ toolName: 'use_skill', toolArgs: {} })).toBe('加载技能')
  })

  it('未收录工具回退后端 displayName / toolName', () => {
    expect(localizedToolDisplayName({ toolName: 'web_search', displayName: '网络搜索' })).toBe('网络搜索')
    expect(localizedToolDisplayName({ toolName: 'unknown_tool' })).toBe('unknown_tool')
    expect(localizedToolDisplayName({})).toBe('')
  })

  it('delegate_to_subagent 映射子智能体名', () => {
    expect(localizedToolDisplayName({
      toolName: 'delegate_to_subagent', toolArgs: { subagent_name: 'trade-specialist' },
    })).toBe('调用trade-specialist子智能体')
  })
})
