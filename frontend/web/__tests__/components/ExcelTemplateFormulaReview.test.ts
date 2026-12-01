import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it } from 'vitest'
import { reactive } from 'vue'
import ExcelTemplateFormulaReview from '@/components/ExcelTemplateFormulaReview.vue'
import type { FormulaReviewForm } from '@/components/excelTemplateForm'
import { applyLocale } from '@/i18n'

describe('Excel formula review', () => {
  afterEach(() => applyLocale('zh-CN'))

  it('uses the exact original coordinate for a key result with no cached value', async () => {
    await applyLocale('en')
    const model = reactive<FormulaReviewForm>({ mode: '', targets: [] })
    const wrapper = mount(ExcelTemplateFormulaReview, {
      props: { modelValue: model, sheets: [{
        name: 'Summary', formula_count: 1, formulas: [{ address: 'D3', formula: '=Input!B1*2', cache_status: 'unknown' }],
        merged_ranges: [], field_anchors: [], detail_candidates: [],
      }] },
    })

    expect(wrapper.text()).toContain('Source has no usable cached value')
    expect(wrapper.text()).toContain('=Input!B1*2')
    await wrapper.get('button').trigger('click')
    expect(wrapper.emitted('locate')?.[0]?.[0]).toMatchObject({ sheet: 'Summary', cell: 'D3' })

    const method = wrapper.get('select')
    await method.setValue('verify_results')
    const mark = wrapper.findAll('button').find(button => button.text() === 'Mark as key result')
    expect(mark).toBeDefined()
    await mark!.trigger('click')
    expect(model).toEqual({ mode: 'verify_results', targets: [{ sheet: 'Summary', cell: 'D3' }] })

    await method.setValue('preserve')
    expect(model).toEqual({ mode: 'preserve', targets: [] })
    expect(wrapper.text()).toContain('The system checks the formulas and references in the output')
  })
})
