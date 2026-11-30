import { describe, expect, it } from 'vitest'

import enCommon from '@/i18n/locales/en/common'
import enErrors from '@/i18n/locales/en/errors'
import zhCNCommon from '@/i18n/locales/zh-CN/common'
import zhCNErrors from '@/i18n/locales/zh-CN/errors'
import { checkLocaleParity } from '@/i18n/check'
import { ERROR_CODES } from '@/i18n/errorCodes'

/**
 * locale 资源一致性校验（CI 阻断项，设计 docs/system/design-i18n-multilanguage-support.md §8.2）
 */

describe('locale key parity', () => {
  it('common: en 与 zh-CN key 完全对齐', () => {
    const r = checkLocaleParity(zhCNCommon, enCommon)
    // en 缺 key 会回落中文（warning 级），但资源入库必须补齐——此处从紧阻断
    expect(r.missingInEn).toEqual([])
    expect(r.orphanInEn).toEqual([])
    expect(r.placeholderMismatch).toEqual([])
  })

  it('errors: en 与 zh-CN key 完全对齐', () => {
    const r = checkLocaleParity(zhCNErrors, enErrors)
    expect(r.missingInEn).toEqual([])
    expect(r.orphanInEn).toEqual([])
    expect(r.placeholderMismatch).toEqual([])
  })

  it('errors 资源覆盖全部后端 ErrorCode 枚举值', () => {
    const covered = new Set(Object.keys(zhCNErrors))
    for (const code of ERROR_CODES) {
      expect(covered.has(code), `缺错误码文案: ${code}`).toBe(true)
    }
    // 反向：资源里不应有清单外的孤儿码（清单是前后端同步的唯一事实源）
    for (const key of covered) {
      expect((ERROR_CODES as readonly string[]).includes(key), `errors 资源含清单外错误码: ${key}`).toBe(true)
    }
  })
})

describe('resolveLocale', () => {
  it('显式偏好 > 用户偏好 > 租户默认 > navigator > 默认', async () => {
    const { resolveLocale } = await import('@/i18n')
    expect(resolveLocale({ explicit: 'en', userLocale: 'zh-CN' })).toBe('en')
    expect(resolveLocale({ userLocale: 'en', tenantDefault: 'zh-CN' })).toBe('en')
    expect(resolveLocale({ tenantDefault: 'en', navigatorLocale: 'zh-CN' })).toBe('en')
    // navigator 变体经 userLocale 入参归一化（navigatorLocale 参数类型已是归一化代码）
    expect(resolveLocale({ userLocale: 'en-US' })).toBe('en')
    // navigatorLocale 传 null 时回落 jsdom navigator.language（默认 'en-US' 归一化为 en）
    expect(resolveLocale({ navigatorLocale: null })).toBe('en')
    // 未支持语言（ja）逐级回落：用户/租户偏好失效时落到 navigator（jsdom 默认 en-US），再往下才是 zh-CN
    expect(resolveLocale({ userLocale: 'ja', tenantDefault: 'en' })).toBe('en')
    expect(resolveLocale({ userLocale: 'ja', tenantDefault: 'ja', navigatorLocale: 'zh-CN' })).toBe('zh-CN')
  })
})
