/**
 * 微信营销工作台共享展示工具（状态标签 / 徽标语义 / 时间与触发摘要）
 *
 * 枚举值来源见 api/weixinMarketing.ts 契约快照说明；本文件只做展示映射。
 * 标签文案经 i18n（weixinMarketing.status.* / triggerType / summary / block.*），
 * 未知枚举值原样返回（业务数据不翻译）。
 */
import type { BaseBadgeIntent } from './badgeIntents'
import i18n from '@/i18n'
import type {
  AutomationStatus,
  ContentBlockSpec,
  DeliveryState,
  GroupBindingState,
  RunState,
  TriggerConfig,
} from '@/api/weixinMarketing'
import { BLOCK_TEXT_FORBIDDEN_CHARS } from '@/api/weixinMarketing'

const t = i18n.global.t

// ==================== 状态标签 ====================

export const AUTOMATION_STATUS_KEYS: readonly AutomationStatus[] = ['draft', 'active', 'paused', 'archived']

/** 自动化状态标签（未知值原样返回） */
export function automationStatusLabel(status: AutomationStatus | string): string {
  return (AUTOMATION_STATUS_KEYS as readonly string[]).includes(String(status))
    ? t(`weixinMarketing.status.automation.${status}`)
    : String(status)
}

export const AUTOMATION_STATUS_BADGE: Record<AutomationStatus, BaseBadgeIntent> = {
  draft: 'neutral',
  active: 'success',
  paused: 'warning',
  archived: 'neutral',
}

export const RUN_STATE_KEYS: readonly RunState[] = [
  'pending', 'running', 'waiting_device', 'succeeded', 'failed', 'cancelled', 'partial', 'unknown', 'expired',
]

/** run 状态标签（未知值原样返回） */
export function runStateLabel(state: RunState | string): string {
  return (RUN_STATE_KEYS as readonly string[]).includes(String(state))
    ? t(`weixinMarketing.status.run.${state}`)
    : String(state)
}

export const RUN_STATE_BADGE: Record<RunState, BaseBadgeIntent> = {
  pending: 'neutral',
  running: 'info',
  waiting_device: 'warning',
  succeeded: 'success',
  failed: 'danger',
  cancelled: 'neutral',
  partial: 'warning',
  unknown: 'danger',
  expired: 'neutral',
}

export const DELIVERY_STATE_KEYS: readonly DeliveryState[] = [
  'pending', 'dispatched', 'succeeded', 'failed', 'unknown', 'expired', 'skipped',
]

/** delivery 状态标签（未知值原样返回） */
export function deliveryStateLabel(state: DeliveryState | string): string {
  return (DELIVERY_STATE_KEYS as readonly string[]).includes(String(state))
    ? t(`weixinMarketing.status.delivery.${state}`)
    : String(state)
}

export const DELIVERY_STATE_BADGE: Record<DeliveryState, BaseBadgeIntent> = {
  pending: 'neutral',
  dispatched: 'info',
  succeeded: 'success',
  failed: 'danger',
  unknown: 'danger',
  expired: 'neutral',
  skipped: 'neutral',
}

export const GROUP_BINDING_STATE_KEYS: readonly GroupBindingState[] = ['pending', 'complete', 'rejected', 'disabled']

/** 群绑定状态标签（未知值原样返回） */
export function groupBindingStateLabel(state: GroupBindingState | string): string {
  return (GROUP_BINDING_STATE_KEYS as readonly string[]).includes(String(state))
    ? t(`weixinMarketing.status.binding.${state}`)
    : String(state)
}

export const GROUP_BINDING_STATE_BADGE: Record<GroupBindingState, BaseBadgeIntent> = {
  pending: 'warning',
  complete: 'success',
  rejected: 'danger',
  disabled: 'neutral',
}

export const TRIGGER_TYPE_KEYS = ['once', 'interval', 'calendar', 'event'] as const

/** 触发类型标签（未知值原样返回） */
export function triggerTypeLabel(type: TriggerConfig['type'] | string): string {
  return (TRIGGER_TYPE_KEYS as readonly string[]).includes(String(type))
    ? t(`weixinMarketing.triggerType.${type}`)
    : String(type)
}

// ==================== 摘要 ====================

/** 触发配置一行摘要（列表/差异展示用） */
export function triggerSummary(trigger: TriggerConfig | null | undefined): string {
  if (!trigger) return t('weixinMarketing.summary.notConfigured')
  switch (trigger.type) {
    case 'once':
      return t('weixinMarketing.summary.once', { time: formatDateTime(trigger.run_at) })
    case 'interval': {
      const duration = formatDurationSeconds(trigger.interval_seconds)
      return trigger.max_count
        ? t('weixinMarketing.summary.intervalMax', { duration, count: trigger.max_count })
        : t('weixinMarketing.summary.interval', { duration })
    }
    case 'calendar': {
      const cron = trigger.cron_expr || t('weixinMarketing.summary.calendarFieldStyle')
      return t('weixinMarketing.summary.calendar', { cron })
    }
    case 'event':
      return trigger.event_type !== '*'
        ? t('weixinMarketing.summary.eventWithType', { ref: trigger.source_ref, type: trigger.event_type })
        : t('weixinMarketing.summary.event', { ref: trigger.source_ref })
  }
}

/** 内容块摘要（截断，供表格/试发确认展示） */
export function blockSummary(block: ContentBlockSpec, maxLen = 40): string {
  const raw =
    block.type === 'text'
      ? block.text_content
      : block.type === 'link'
        ? block.url
        : t('weixinMarketing.summary.imageRef', { id: block.asset_id })
  const line = raw.length > maxLen ? `${raw.slice(0, maxLen)}…` : raw
  return `[${t(`weixinMarketing.block.type.${block.type}`)}] ${line}`
}

export function formatDurationSeconds(seconds: number): string {
  if (seconds % 86400 === 0 && seconds >= 86400) return t('weixinMarketing.summary.durationDay', { count: seconds / 86400 })
  if (seconds % 3600 === 0 && seconds >= 3600) return t('weixinMarketing.summary.durationHour', { count: seconds / 3600 })
  if (seconds % 60 === 0 && seconds >= 60) return t('weixinMarketing.summary.durationMinute', { count: seconds / 60 })
  return t('weixinMarketing.summary.durationSecond', { count: seconds })
}

// ==================== 时间 ====================
// 注意：本域后端时间为 tz-aware ISO（models._ensure_utc），与项目「naive 本地时间」
// 规范（frontend_dev.md）不同，直接 new Date(iso) 解析即可，禁止再拼 Z。

export function formatDateTime(iso?: string | null): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '-'
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

/** ISO（tz-aware）→ datetime-local 输入框值（浏览器本地时区，分钟精度） */
export function isoToLocalInput(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** datetime-local 值 → tz-aware ISO（按浏览器本地时区解释，输出 UTC Z 形态） */
export function localInputToIso(value: string): string {
  if (!value) return ''
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '' : d.toISOString()
}

// ==================== 内容块前端校验（与后端 Text/Link 规则同口径） ====================

/** 单块校验：返回错误文案；空串 = 通过（与后端 Text/Link/Image 规则同口径） */
export function validateBlock(block: ContentBlockSpec): string {
  if (block.type === 'text') {
    if (!block.text_content.trim()) return t('weixinMarketing.block.error.textEmpty')
    if (BLOCK_TEXT_FORBIDDEN_CHARS.some(ch => block.text_content.includes(ch))) return t('weixinMarketing.block.error.textForbiddenChars')
  } else if (block.type === 'link') {
    if (!block.url.trim()) return t('weixinMarketing.block.error.urlEmpty')
    if (!/^https?:\/\//.test(block.url.trim())) return t('weixinMarketing.block.error.urlFormat')
  } else if (block.type === 'image') {
    if (!block.asset_id) return t('weixinMarketing.block.error.noAsset')
  }
  return ''
}

/** 保存前整体校验：非空且逐块通过 */
export function blocksValid(blocks: ContentBlockSpec[]): boolean {
  return blocks.length > 0 && blocks.every(b => !validateBlock(b))
}
