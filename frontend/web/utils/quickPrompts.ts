/**
 * 子智能体聊天快捷按钮配置（ChatInput 顶部的常驻 chips）。
 *
 * 按 subagent_type 映射一组预设动作：点击将 message 填入输入框，
 * 由用户补充细节后手动发送，避免预设指令不完整直接执行。
 * labelKey 指向 i18n 文案（chat.ts greeting 节）；message 是
 * 填入输入框发给智能体的预设数据，保持中文不翻译。
 */
export interface QuickPrompt {
  /** 按钮文案（数据来源渲染；与 labelKey 二选一，labelKey 优先） */
  label?: string
  /** 按钮文案 i18n key（静态配置用） */
  labelKey?: string
  /** 点击后填入输入框的预设消息 */
  message: string
}

const BY_SUBAGENT: Record<string, QuickPrompt[]> = {
  'recruiting-operator': [
    { labelKey: 'chat.greeting.recruiting.filterResume', message: '帮我筛选简历' },
    { labelKey: 'chat.greeting.recruiting.filterInbound', message: '帮我筛选主动和我们打招呼的牛人简历' },
  ],
}

/** 当前子智能体的快捷按钮；无配置返回空数组（不渲染） */
export function quickPromptsForSubagent(subagentType: string | null | undefined): QuickPrompt[] {
  if (!subagentType) return []
  return BY_SUBAGENT[subagentType] ?? []
}
