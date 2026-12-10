/**
 * EnumValueModal 枚举值小弹窗测试（设计 docs/system/design-data-source-import-optimization-design.md 4.2 ③）
 *
 * 覆盖：按「值=含义」带出草稿、空字段给一个空行、新增一行落到「值」、回车跳转（值→含义、含义→新行）、
 * 删除行（删光保留一个空行）、保存写回（trim、空行忽略、只填值不补含义）、
 * 填了含义没填值标红拦住、改后红框消失、取消与 Esc 不保存。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'

import EnumValueModal from '@/components/dataSource/EnumValueModal.vue'

beforeEach(() => {
  vi.clearAllMocks()
})

async function mountModal(values: string[] = [], props: Record<string, any> = {}) {
  const wrapper = mount(EnumValueModal, {
    props: { modelValue: true, values, columnName: '客户名称（khmc）', ...props },
    attachTo: document.body,
    global: { stubs: { teleport: true } },
  })
  await nextTick()
  return wrapper
}

function valueInputs(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-test="enum-value-input"]')
}
function labelInputs(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[data-test="enum-label-input"]')
}

async function setValue(wrapper: ReturnType<typeof mount>, idx: number, text: string) {
  await valueInputs(wrapper)[idx].setValue(text)
}
async function setLabel(wrapper: ReturnType<typeof mount>, idx: number, text: string) {
  await labelInputs(wrapper)[idx].setValue(text)
}

describe('草稿带出与行编辑', () => {
  it('按「值=含义」拆分带出；空字段给一个空行', async () => {
    const wrapper = await mountModal(['0=正常', '1', '仅退款=Refund only'])
    expect(valueInputs(wrapper).length).toBe(3)
    expect((valueInputs(wrapper)[0].element as HTMLInputElement).value).toBe('0')
    expect((labelInputs(wrapper)[0].element as HTMLInputElement).value).toBe('正常')
    expect((valueInputs(wrapper)[1].element as HTMLInputElement).value).toBe('1')
    expect((labelInputs(wrapper)[1].element as HTMLInputElement).value).toBe('')

    const empty = await mountModal([])
    expect(valueInputs(empty).length).toBe(1)
    expect((valueInputs(empty)[0].element as HTMLInputElement).value).toBe('')
  })

  it('「+ 新增一行」多一行并落到新行「值」；删除行后仍留一个空行', async () => {
    const wrapper = await mountModal(['a'])
    await wrapper.find('[data-test="enum-add-row"]').trigger('click')
    expect(valueInputs(wrapper).length).toBe(2)

    // 删除第一行，剩一行（原第二行）
    await wrapper.findAll('[data-test="enum-row-delete"]')[0].trigger('click')
    expect(valueInputs(wrapper).length).toBe(1)
    expect((valueInputs(wrapper)[0].element as HTMLInputElement).value).toBe('')

    // 删光后保留一个空行
    await wrapper.findAll('[data-test="enum-row-delete"]')[0].trigger('click')
    expect(valueInputs(wrapper).length).toBe(1)
  })

  it('在「值」里回车跳到同一行「含义」，在「含义」里回车新增下一行并落到它的「值」', async () => {
    const wrapper = await mountModal([])
    await setValue(wrapper, 0, '0')

    // 值回车 → 同一行含义聚焦
    await valueInputs(wrapper)[0].trigger('keydown.enter')
    expect(document.activeElement).toBe(labelInputs(wrapper)[0].element)

    // 含义回车 → 新增第二行，落到它的值
    await labelInputs(wrapper)[0].trigger('keydown.enter')
    expect(valueInputs(wrapper).length).toBe(2)
    expect(document.activeElement).toBe(valueInputs(wrapper)[1].element)
  })
})

describe('保存与校验', () => {
  it('点保存才写回：trim 前后空格，两格都空的行忽略，只填值的原样保存不补含义', async () => {
    const wrapper = await mountModal([])
    await setValue(wrapper, 0, ' 0 ')
    await setLabel(wrapper, 0, ' 正常 ')
    await wrapper.find('[data-test="enum-add-row"]').trigger('click')
    await wrapper.find('[data-test="enum-add-row"]').trigger('click')
    await setValue(wrapper, 2, '仅退款')

    await wrapper.find('[data-test="enum-save"]').trigger('click')
    expect(wrapper.emitted('save')).toBeTruthy()
    expect(wrapper.emitted('save')![0]).toEqual([['0=正常', '仅退款']])
    expect(wrapper.emitted('update:modelValue')![wrapper.emitted('update:modelValue')!.length - 1]).toEqual([false])
  })

  it('填了含义没填值的行标红并拦住保存；补上值后红框消失并可保存', async () => {
    const wrapper = await mountModal([])
    await setLabel(wrapper, 0, '只有含义')

    await wrapper.find('[data-test="enum-save"]').trigger('click')
    expect(wrapper.emitted('save')).toBeFalsy()
    expect(wrapper.find('[data-test="enum-error"]').text()).toContain('第 1 个枚举值填了含义，但没有填值')
    expect(valueInputs(wrapper)[0].classes().join(' ')).toContain('border-danger-500')

    // 改出错行后红框与提示消失
    await setValue(wrapper, 0, '0')
    expect(wrapper.find('[data-test="enum-error"]').exists()).toBe(false)
    expect(valueInputs(wrapper)[0].classes().join(' ')).not.toContain('border-danger-500')

    await wrapper.find('[data-test="enum-save"]').trigger('click')
    expect(wrapper.emitted('save')![0]).toEqual([['0=只有含义']])
  })

  it('取消不保存；Esc 不保存；点保存后弹窗关闭', async () => {
    const wrapper = await mountModal(['0=正常'])
    await wrapper.find('[data-test="enum-cancel"]').trigger('click')
    expect(wrapper.emitted('save')).toBeFalsy()
    expect(wrapper.emitted('update:modelValue')![wrapper.emitted('update:modelValue')!.length - 1]).toEqual([false])

    const wrapper2 = await mountModal(['0=正常'])
    await wrapper2.find('[data-test="enum-modal"]').trigger('keydown.esc')
    expect(wrapper2.emitted('save')).toBeFalsy()
    expect(wrapper2.emitted('update:modelValue')![wrapper2.emitted('update:modelValue')!.length - 1]).toEqual([false])
  })
})
