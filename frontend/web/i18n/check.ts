/**
 * locale key 差集与占位符校验（设计见 docs/system/design-i18n-multilanguage-support.md §8.2）
 *
 * - zh-CN 与 en 的 key 差集：en 缺 key 会回落中文（报 warning，不阻断）
 * - {placeholder} 一致性：结构性错误，测试断言阻断
 *
 * 由 frontend/web/__tests__/i18n/locales.test.ts 调用（vitest，CI 覆盖）；
 * 本文件保持纯函数，不依赖 vitest。
 */

type Messages = Record<string, unknown>

/** 展开嵌套对象为点分 key 全集 */
export function flattenKeys(obj: Messages, prefix = ''): string[] {
  const keys: string[] = []
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object') {
      keys.push(...flattenKeys(v as Messages, path))
    } else {
      keys.push(path)
    }
  }
  return keys.sort()
}

/** 提取文案中的 {placeholder} 名 */
export function extractPlaceholders(text: string): string[] {
  return [...text.matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort()
}

export interface LocaleParityResult {
  /** 仅 zh-CN 有的 key（en 会回落中文，warning 级） */
  missingInEn: string[]
  /** 仅 en 有的 key（孤儿 key，删除或补 zh-CN） */
  orphanInEn: string[]
  /** 占位符不一致的 key（结构性错误，阻断） */
  placeholderMismatch: Array<{ key: string; zhCN: string[]; en: string[] }>
}

/** 递归收集叶子文案文本 */
function collectLeafTexts(obj: Messages, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object') {
      Object.assign(out, collectLeafTexts(v as Messages, path))
    } else {
      out[path] = String(v)
    }
  }
  return out
}

export function checkLocaleParity(zhCN: Messages, en: Messages): LocaleParityResult {
  const zhKeys = flattenKeys(zhCN)
  const enKeys = flattenKeys(en)
  const zhSet = new Set(zhKeys)
  const enSet = new Set(enKeys)

  const missingInEn = zhKeys.filter(k => !enSet.has(k))
  const orphanInEn = enKeys.filter(k => !zhSet.has(k))

  const zhTexts = collectLeafTexts(zhCN)
  const enTexts = collectLeafTexts(en)
  const placeholderMismatch: LocaleParityResult['placeholderMismatch'] = []
  for (const key of zhKeys) {
    if (!enSet.has(key)) continue
    const zhP = extractPlaceholders(zhTexts[key])
    const enP = extractPlaceholders(enTexts[key])
    if (zhP.join(',') !== enP.join(',')) {
      placeholderMismatch.push({ key, zhCN: zhP, en: enP })
    }
  }

  return { missingInEn, orphanInEn, placeholderMismatch }
}
