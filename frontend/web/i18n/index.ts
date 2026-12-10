/**
 * i18n 语言解析与 vue-i18n 实例（设计见 docs/system/design-i18n-multilanguage-support.md §4）
 *
 * - 语言代码统一 BCP 47：zh-CN（默认）、en；其他 navigator 变体归一化为主代码
 * - 解析链（作用域 A，UI 固定文案）：
 *   用户显式偏好(localStorage / users.locale) > 租户默认(tenants.default_locale)
 *   > navigator.language 归一化 > zh-CN
 * - localStorage 只存显式选择；切换入口在 AppHeader 用户菜单
 * - lazy load：createI18n 初始只装 zh-CN，切到 en 时动态 import 合并 messages
 * - 缺 key 行为：fallbackLocale zh-CN，en 缺 key 回落中文并 console.warn
 */
import { createI18n } from 'vue-i18n'

import zhCNAfterSales from './locales/zh-CN/afterSales'
import zhCNChat from './locales/zh-CN/chat'
import zhCNCommon from './locales/zh-CN/common'
import zhCNConnections from './locales/zh-CN/connections'
import zhCNErrors from './locales/zh-CN/errors'
import zhCNEnums from './locales/zh-CN/enums'
import zhCNKnowledge from './locales/zh-CN/knowledge'
import zhCNLeadGen from './locales/zh-CN/leadGen'
import zhCNLeadScout from './locales/zh-CN/leadScout'
import zhCNMenu from './locales/zh-CN/menu'
import zhCNMisc from './locales/zh-CN/misc'
import zhCNNotifications from './locales/zh-CN/notifications'
import zhCNRecruiting from './locales/zh-CN/recruiting'
import zhCNReports from './locales/zh-CN/reports'
import zhCNSaasChannel from './locales/zh-CN/saasChannel'
import zhCNSaasMonitor from './locales/zh-CN/saasMonitor'
import zhCNSocialMedia from './locales/zh-CN/socialMedia'
import zhCNSaasMisc from './locales/zh-CN/saasMisc'
import zhCNSaasTenant from './locales/zh-CN/saasTenant'
import zhCNTravel from './locales/zh-CN/travel'
import zhCNTasks from './locales/zh-CN/tasks'
import zhCNWecom from './locales/zh-CN/wecom'
import zhCNWebcChat from './locales/zh-CN/webcChat'
import zhCNWeixinMarketing from './locales/zh-CN/weixinMarketing'
import zhCNWeixinConversation from './locales/zh-CN/weixinConversation'
import zhCNVideoAgent from './locales/zh-CN/videoAgent'

export type SupportedLocale = 'zh-CN' | 'en'

export const SUPPORTED_LOCALES: readonly SupportedLocale[] = ['zh-CN', 'en']
export const DEFAULT_LOCALE: SupportedLocale = 'zh-CN'

// localStorage key：只存「显式选择」的中英代码；清空 = 跟随租户默认
export const LOCALE_STORAGE_KEY = 'user_locale'

// sessionStorage key：记录「由服务端偏好触发刷新后已生效的语言」（见 syncLanguageFromMe）。
// 服务端偏好（users.locale / tenants.default_locale）在 /me 之后才能拿到，若只靠 reload 生效，
// 下一次加载首屏又按 navigator 解析回旧语言，会陷入「加载 -> /me 检测差异 -> reload」死循环。
// 该标记让下次首屏直接按已生效语言渲染，/me 解析一致后不再 reload；会话结束自然失效
export const SERVER_LOCALE_SESSION_KEY = 'server_locale_applied'

/** 归一化语言标识到支持的主代码；不支持的值返回 null（如 ja） */
export function normalizeLocale(value: string | null | undefined): SupportedLocale | null {
  if (!value) return null
  const v = value.trim().replace('_', '-')
  if (!v) return null
  const lower = v.toLowerCase()
  if (lower.startsWith('zh')) return 'zh-CN'
  if (lower.startsWith('en')) return 'en'
  return null
}

/** 读取 localStorage 中的显式选择（未显式选择返回 null） */
export function getExplicitLocale(): SupportedLocale | null {
  try {
    return normalizeLocale(localStorage.getItem(LOCALE_STORAGE_KEY))
  } catch {
    return null
  }
}

/** 写入/清除显式选择（传 null = 跟随租户默认） */
export function setExplicitLocale(locale: SupportedLocale | null): void {
  try {
    if (locale === null) {
      localStorage.removeItem(LOCALE_STORAGE_KEY)
    } else {
      localStorage.setItem(LOCALE_STORAGE_KEY, locale)
    }
  } catch {
    // 无 localStorage（隐私模式等）时忽略，仅当前会话生效
  }
}

/** 读取服务端偏好已生效标记（未标记返回 null） */
export function getServerAppliedLocale(): SupportedLocale | null {
  try {
    return normalizeLocale(sessionStorage.getItem(SERVER_LOCALE_SESSION_KEY))
  } catch {
    return null
  }
}

/** 写入/清除服务端偏好已生效标记（传 null = 清除） */
export function setServerAppliedLocale(locale: SupportedLocale | null): void {
  try {
    if (locale === null) {
      sessionStorage.removeItem(SERVER_LOCALE_SESSION_KEY)
    } else {
      sessionStorage.setItem(SERVER_LOCALE_SESSION_KEY, locale)
    }
  } catch {
    // 无 sessionStorage 时忽略：退化为每次 /me 后最多一次 reload 的旧行为
  }
}

/** 浏览器语言归一化（无 navigator 环境（SSR/测试）返回 null） */
export function getNavigatorLocale(): SupportedLocale | null {
  try {
    return normalizeLocale(navigator.language)
  } catch {
    return null
  }
}

export interface ResolveLocaleOptions {
  /** localStorage 显式选择 */
  explicit?: SupportedLocale | null
  /** 服务端偏好已生效标记（sessionStorage，仅首屏解析传入；/me 后的权威解析不传） */
  serverApplied?: SupportedLocale | null
  /** users.locale（服务端用户显式偏好） */
  userLocale?: string | null
  /** tenants.default_locale（租户默认） */
  tenantDefault?: string | null
  /** 浏览器语言（缺省自动取 navigator.language） */
  navigatorLocale?: SupportedLocale | null
}

/**
 * 完整解析链：显式偏好 > 服务端偏好已生效标记 > 用户服务端偏好 > 租户默认 > navigator > zh-CN
 *
 * serverApplied 是上一轮 /me 权威解析（userLocale > tenantDefault）的落盘结果，
 * 位置介于 explicit 与 userLocale 之间：显式选择仍最高，服务端来源次之。
 */
export function resolveLocale(opts: ResolveLocaleOptions = {}): SupportedLocale {
  const explicit = opts.explicit !== undefined ? opts.explicit : getExplicitLocale()
  if (explicit) return explicit
  if (opts.serverApplied) return opts.serverApplied
  const userLocale = normalizeLocale(opts.userLocale ?? null)
  if (userLocale) return userLocale
  const tenantDefault = normalizeLocale(opts.tenantDefault ?? null)
  if (tenantDefault) return tenantDefault
  return opts.navigatorLocale ?? getNavigatorLocale() ?? DEFAULT_LOCALE
}

// saasMonitor 包按组件域拆顶层命名空间（tenantMgmt/health/...），展开注册，组件 key 无需 saasMonitor 前缀
// enums 模块同样注册为顶层命名空间（enums.*），消费方是 api/enums.ts 各映射表的 labelKey
const zhCNMessages = { afterSales: zhCNAfterSales, chat: zhCNChat, common: zhCNCommon, connections: zhCNConnections, enums: zhCNEnums, errors: zhCNErrors, knowledge: zhCNKnowledge, leadGen: zhCNLeadGen, leadScout: zhCNLeadScout, menu: zhCNMenu, misc: zhCNMisc, notifications: zhCNNotifications, recruiting: zhCNRecruiting, reports: zhCNReports, saasChannel: zhCNSaasChannel, saasMisc: zhCNSaasMisc, saasTenant: zhCNSaasTenant, socialMedia: zhCNSocialMedia, tasks: zhCNTasks, travel: zhCNTravel, wecom: zhCNWecom, webcChat: zhCNWebcChat, weixinMarketing: zhCNWeixinMarketing, weixinConversation: zhCNWeixinConversation, videoAgent: zhCNVideoAgent, ...zhCNSaasMonitor }
// en 资源与 zh-CN 同构（key 一一对应，CI 校验差集）；初始为空占位，loadLocaleMessages 动态合并。
// 类型上断言同构仅为满足 vue-i18n messages 推断，运行时空对象即触发 fallback zh-CN
const enMessages = {} as typeof zhCNMessages

/** vue-i18n 实例：legacy:false（Composition API 模式） */
const i18n = createI18n({
  legacy: false,
  locale: DEFAULT_LOCALE as SupportedLocale,
  fallbackLocale: DEFAULT_LOCALE,
  // en 缺 key 回落中文并 console.warn（不阻塞功能）
  missingWarn: true,
  fallbackWarn: true,
  messages: {
    'zh-CN': zhCNMessages,
    en: enMessages,
  },
})

/** 动态加载语言包并合并（lazy load，避免首屏打包全部语言） */
export async function loadLocaleMessages(locale: SupportedLocale): Promise<void> {
  if (locale === DEFAULT_LOCALE) return
  if (Object.keys(enMessages).length > 0) return
  // en 资源模块在此登记：新增模块（chat/knowledge/saas...）两处同步 import
  const [afterSales, chat, common, connections, enums, errors, knowledge, leadGen, leadScout, menu, misc, notifications, recruiting, reports, saasChannel, saasMonitor, saasMisc, saasTenant, socialMedia, tasks, travel, wecom, webcChat, weixinMarketing, weixinConversation, videoAgent] = await Promise.all([
    import('./locales/en/afterSales'),
    import('./locales/en/chat'),
    import('./locales/en/common'),
    import('./locales/en/connections'),
    import('./locales/en/enums'),
    import('./locales/en/errors'),
    import('./locales/en/knowledge'),
    import('./locales/en/leadGen'),
    import('./locales/en/leadScout'),
    import('./locales/en/menu'),
    import('./locales/en/misc'),
    import('./locales/en/notifications'),
    import('./locales/en/recruiting'),
    import('./locales/en/reports'),
    import('./locales/en/saasChannel'),
    import('./locales/en/saasMonitor'),
    import('./locales/en/saasMisc'),
    import('./locales/en/saasTenant'),
    import('./locales/en/socialMedia'),
    import('./locales/en/tasks'),
    import('./locales/en/travel'),
    import('./locales/en/wecom'),
    import('./locales/en/webcChat'),
    import('./locales/en/weixinMarketing'),
    import('./locales/en/weixinConversation'),
    import('./locales/en/videoAgent'),
  ])
  enMessages.afterSales = afterSales.default
  enMessages.chat = chat.default
  enMessages.common = common.default
  enMessages.connections = connections.default
  enMessages.enums = enums.default
  enMessages.errors = errors.default
  enMessages.knowledge = knowledge.default
  enMessages.leadGen = leadGen.default
  enMessages.leadScout = leadScout.default
  enMessages.menu = menu.default
  enMessages.misc = misc.default
  enMessages.notifications = notifications.default
  enMessages.recruiting = recruiting.default
  enMessages.reports = reports.default
  enMessages.saasChannel = saasChannel.default
  enMessages.saasMisc = saasMisc.default
  enMessages.saasTenant = saasTenant.default
  enMessages.socialMedia = socialMedia.default
  enMessages.tasks = tasks.default
  enMessages.travel = travel.default
  enMessages.wecom = wecom.default
  enMessages.webcChat = webcChat.default
  enMessages.weixinMarketing = weixinMarketing.default
  enMessages.weixinConversation = weixinConversation.default
  enMessages.videoAgent = videoAgent.default
  Object.assign(enMessages, saasMonitor.default)
  // 经 setLocaleMessage 注册：直接改 createI18n 传入的原始对象不保证触发
  // vue-i18n 内部 messages 更新（生产构建非响应式），必须走 composer API
  i18n.global.setLocaleMessage(locale, enMessages)
}

/** 应用语言（加载资源 + 设置 locale）；locale 与当前一致时不做事 */
export async function applyLocale(locale: SupportedLocale): Promise<void> {
  if (i18n.global.locale.value === locale) return
  await loadLocaleMessages(locale)
  i18n.global.locale.value = locale
}

/** 当前显示语言（getAuthHeader 用它带 X-Language） */
export function getDisplayLocale(): SupportedLocale {
  return i18n.global.locale.value as SupportedLocale
}

/**
 * 初始化语言：按 localStorage / 服务端已生效标记 / navigator 解析并【加载对应语言包】
 * （locale 不能只设值不装资源，否则非默认语言全部 key 走 fallback 回落中文——
 * 这正是「切英文无效」的根因）；/me 返回租户默认与用户服务端偏好后再调一次，
 * 解析结果变化由调用方 reload
 */
export async function initLocale(opts?: ResolveLocaleOptions): Promise<SupportedLocale> {
  const target = resolveLocale({
    ...opts,
    explicit: opts?.explicit !== undefined ? opts.explicit : getExplicitLocale(),
    serverApplied: opts?.serverApplied !== undefined ? opts.serverApplied : getServerAppliedLocale(),
  })
  await applyLocale(target)
  return target
}

export default i18n
