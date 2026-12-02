/**
 * 品牌展示文案 locale 映射（B5 i18n 清扫）
 *
 * mailboxBrands.ts 保持纯数据模块（中文原文作兜底与测试基准，品牌名等专名直接展示原文）。
 * 描述性文案的翻译放在 locales/{zh-CN,en}/connections.ts 的 brand.* 下：
 * 当前语言存在对应键则用翻译，键缺失（如 locale 中立的 name@company.com 占位、未登记字段）回落原值。
 */
type TFn = (key: string) => string
type TeFn = (key: string) => boolean

export function brandText(
  t: TFn,
  te: TeFn,
  brandKey: string,
  field: string,
  fallback: string | undefined,
): string {
  if (!fallback) return ''
  const key = `connections.brand.${brandKey}.${field}`
  return te(key) ? t(key) : fallback
}
