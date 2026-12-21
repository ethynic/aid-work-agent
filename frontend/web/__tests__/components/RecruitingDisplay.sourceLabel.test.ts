/**
 * 简历来源标签单元测试（recruitingDisplay.sourceLabel / sourceIntent）
 *
 * 覆盖：boss / boss_inbound（牛人主动）/ manual 三种来源的 i18n 文案与徽标 intent
 * （boss_inbound 与 boss 可区分），未知值原样返回（业务数据不翻译）。
 */
import { describe, it, expect } from 'vitest'
import { sourceLabel, sourceIntent } from '@/components/recruiting/recruitingDisplay'

describe('recruitingDisplay.sourceLabel', () => {
  it('三种来源均有 i18n 文案（含牛人主动）', () => {
    expect(sourceLabel('boss')).toBe('CLI 入库')
    expect(sourceLabel('boss_inbound')).toBe('牛人主动')
    expect(sourceLabel('manual')).toBe('页面补录')
  })

  it('未知来源原样返回，空值回落占位符', () => {
    expect(sourceLabel('unknown_source')).toBe('unknown_source')
    expect(sourceLabel(undefined)).toBe('-')
  })
})

describe('recruitingDisplay.sourceIntent', () => {
  it('牛人主动与 CLI 入库徽标可区分，其余回落 neutral', () => {
    expect(sourceIntent('boss')).toBe('info')
    expect(sourceIntent('boss_inbound')).toBe('success')
    expect(sourceIntent('manual')).toBe('neutral')
    expect(sourceIntent(undefined)).toBe('neutral')
  })
})
