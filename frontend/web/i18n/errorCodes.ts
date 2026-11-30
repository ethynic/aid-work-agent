/**
 * API 错误响应 error_code 本地化（设计见 docs/system/design-i18n-multilanguage-support.md §5.2）
 *
 * - 后端 API 错误响应统一增加 error_code 字段（机器可读枚举，与 src/saas/models/enums.py
 *   的 ErrorCode 同步维护），现有 error（中文原文）保留作 fallback
 * - 展示错误时优先按 code 取本地化文案；无映射时展示后端 error 原文
 */

/** 后端 ErrorCode 枚举值清单（唯一事实源在 api/enums.ts，与 src/saas/models/enums.py ErrorCode 同步） */
import { API_ERROR_CODES } from '@/api/enums'

export const ERROR_CODES = API_ERROR_CODES

export type ErrorCode = (typeof API_ERROR_CODES)[number]

/**
 * 按 error_code 取本地化文案
 *
 * @param code 后端返回的 error_code（可空/未知）
 * @param fallback 后端 error 中文原文（无映射时原样展示）
 * @param t vue-i18n 翻译函数（t(key) 形态）
 */
export function localizeApiError(
  code: string | null | undefined,
  fallback: string | null | undefined,
  t: (key: string) => string
): string {
  if (code && (ERROR_CODES as readonly string[]).includes(code)) {
    const key = `errors.${code}`
    const text = t(key)
    // vue-i18n 缺 key 时返回 key 本身（fallbackWarn 已告警），此时用后端原文
    if (text !== key) return text
  }
  return fallback || ''
}
