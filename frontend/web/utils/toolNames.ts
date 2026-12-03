import i18n from '@/i18n'

/** 工具进度事件的最小字段形状（SSE 事件 / runner 快照 progressMessages 通用） */
export interface ToolEventLike {
  type?: string
  toolName?: string
  displayName?: string
  toolArgs?: object
  toolCallId?: string
}

/** toolCallId -> 该次调用的 toolArgs（tool_result 事件不带 toolArgs，从配对 tool_start 回查） */
export type ToolArgsLookup = Map<string, Record<string, any>>

/**
 * 已知控制类工具的本地化显示名。
 *
 * 背景：后端工具 display_name 为中文固定文案（i18n 前存量），随 SSE/快照
 * displayName 字段下发，英文界面出现固定中文（2026-12-03 反馈）。前端按稳定的
 * toolName（英文标识）映射 i18n 文案；未命中工具回退后端 displayName，后续
 * 存量工具逐步收敛进本映射。
 */
export function localizedToolDisplayName(event: ToolEventLike, argsLookup?: ToolArgsLookup): string {
  const toolName = event.toolName || ''
  if (!toolName) return event.displayName || ''
  const args = ((event.toolArgs || argsLookup?.get(event.toolCallId || '')) || {}) as Record<string, any>
  switch (toolName) {
    case 'use_skill': {
      const skill = String(args.skill || '')
      return skill ? i18n.global.t('chat.message.toolName.useSkill', { name: skill })
        : i18n.global.t('chat.message.toolName.useSkillBase')
    }
    case 'skill_execute': {
      const skill = String(args.skill || '')
      return skill ? i18n.global.t('chat.message.toolName.skillExecute', { name: skill })
        : i18n.global.t('chat.message.toolName.skillExecuteBase')
    }
    case 'delegate_to_subagent': {
      const agent = String(args.subagent_name || '')
      return agent ? i18n.global.t('chat.message.toolName.delegate', { name: agent })
        : i18n.global.t('chat.message.toolName.delegateBase')
    }
    default:
      return event.displayName || toolName
  }
}

/** 从事件序列建立 toolCallId -> toolArgs 映射（仅 tool_start 携带 toolArgs） */
export function buildToolArgsLookup(events: ToolEventLike[] | undefined): ToolArgsLookup {
  const map: ToolArgsLookup = new Map()
  for (const event of events || []) {
    if (event.type === 'tool_start' && event.toolCallId && event.toolArgs
        && typeof event.toolArgs === 'object') {
      map.set(event.toolCallId, event.toolArgs as Record<string, any>)
    }
  }
  return map
}
