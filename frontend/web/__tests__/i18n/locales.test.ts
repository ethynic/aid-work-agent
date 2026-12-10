import { afterEach, describe, expect, it } from 'vitest'

import enChat from '@/i18n/locales/en/chat'
import enCommon from '@/i18n/locales/en/common'
import enErrors from '@/i18n/locales/en/errors'
import enMenu from '@/i18n/locales/en/menu'
import zhCNChat from '@/i18n/locales/zh-CN/chat'
import zhCNCommon from '@/i18n/locales/zh-CN/common'
import zhCNErrors from '@/i18n/locales/zh-CN/errors'
import zhCNMenu from '@/i18n/locales/zh-CN/menu'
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

  it('chat: en 与 zh-CN key 完全对齐', () => {
    const r = checkLocaleParity(zhCNChat, enChat)
    expect(r.missingInEn).toEqual([])
    expect(r.orphanInEn).toEqual([])
    expect(r.placeholderMismatch).toEqual([])
  })

  it('menu: en 与 zh-CN key 完全对齐', () => {
    const r = checkLocaleParity(zhCNMenu, enMenu)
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

  it('服务端已生效标记位于显式偏好之后、用户服务端偏好之前', async () => {
    const { resolveLocale } = await import('@/i18n')
    expect(resolveLocale({ explicit: 'zh-CN', serverApplied: 'en', navigatorLocale: 'zh-CN' })).toBe('zh-CN')
    expect(resolveLocale({ serverApplied: 'en', navigatorLocale: 'zh-CN' })).toBe('en')
    // /me 权威解析不传 serverApplied 时不读存储（服务端来源为事实源）
    expect(resolveLocale({ userLocale: 'zh-CN', navigatorLocale: 'zh-CN' })).toBe('zh-CN')
  })
})

describe('initLocale 语言包加载（切英文无效回归）', () => {
  afterEach(() => {
    localStorage.clear()
    sessionStorage.clear()
  })

  it('initLocale 显式 en 时必须加载 en 语言包，t() 输出英文而非回落中文', async () => {
    const mod = await import('@/i18n')
    await mod.initLocale({ explicit: 'en', navigatorLocale: 'zh-CN' })
    expect(mod.getDisplayLocale()).toBe('en')
    // 修复前：locale=en 但语言包未加载，全部 key 走 fallbackLocale 回落中文（bug 表征）
    expect(mod.default.global.t('common.button.confirm')).toBe('Confirm')
    // 还原为 zh-CN，避免污染同文件其他用例
    await mod.initLocale({ explicit: 'zh-CN' })
  })

  it('initLocale 服务端已生效标记参与首屏解析', async () => {
    sessionStorage.setItem('server_locale_applied', 'en')
    const mod = await import('@/i18n')
    const target = await mod.initLocale({ navigatorLocale: 'zh-CN' })
    expect(target).toBe('en')
    expect(mod.getDisplayLocale()).toBe('en')
    await mod.initLocale({ explicit: 'zh-CN' })
  })
})
