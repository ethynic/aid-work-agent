/**
 * 数字员工名称/简介多语言取值 helper
 *
 * 后端已把租户覆盖 + 平台译名的 fallback 链收口为完整 per-locale 映射
 * （src/saas/services/agent_name_resolver.py compose_effective_i18n），
 * 前端只做按 locale 查表 + 原字段兜底，不重复实现链路。
 */
import type { I18nTextMap } from '@/api/subagent'
import { getDisplayLocale } from '@/i18n'

/** 新入口已迁到微信 Agent 工作台，旧会话仍使用历史的智能体身份。 */
export function isLegacyWeixinMarketingAgent(agent: { agent_id: string; subagent_type?: string }): boolean {
  return agent.agent_id === 'weixin-marketing' || agent.subagent_type === 'weixin-marketing'
}

/**
 * 按当前 UI locale 取多语言文本。
 * @param text 原字段（zh-CN 基准）
 * @param i18n 后端下发的多语言映射（可为空）
 * @param locale 显式指定 locale（默认取当前 UI locale）
 */
export function localizedText(
  text: string | null | undefined,
  i18n: I18nTextMap | null | undefined,
  locale?: string,
): string {
  const loc = locale || getDisplayLocale()
  return i18n?.[loc] || i18n?.['zh-CN'] || text || ''
}

/**
 * 智能体显示名（列表项）：display_name（租户覆盖，zh-CN 基准）优先兜底原 name，
 * 多语言映射由后端合并生成，直接按 locale 取值。
 */
export function agentDisplayName(
  item: { name?: string; display_name?: string; instance_name?: string; name_i18n?: I18nTextMap },
  locale?: string,
): string {
  const base = item.display_name || item.instance_name || item.name || ''
  return localizedText(base, item.name_i18n, locale)
}

/** 智能体显示名（无租户实例层，纯平台定义） */
export function agentBaseName(
  item: { name?: string; name_i18n?: I18nTextMap },
  locale?: string,
): string {
  return localizedText(item.name, item.name_i18n, locale)
}

/** 智能体简介 */
export function agentDescription(
  item: { description?: string; description_i18n?: I18nTextMap },
  locale?: string,
): string {
  return localizedText(item.description, item.description_i18n, locale)
}

/** 业务菜单名称：title_i18n 按 locale 取值，缺回落原始 title */
export function businessPageTitle(
  page: { title: string; title_i18n?: Record<string, string> },
  locale?: string,
): string {
  return localizedText(page.title, page.title_i18n, locale)
}
