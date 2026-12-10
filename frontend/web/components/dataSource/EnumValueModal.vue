<template>
  <!-- 枚举值小弹窗：叠在 xl 向导之上（向导 overlay 为 z-50） -->
  <BaseModal
    :model-value="modelValue"
    size="sm"
    mode="create"
    :show-fullscreen="false"
    class="z-[60]"
    @update:model-value="onVisibleChange"
  >
    <template #title>
      <span>{{ $t('saasTenant.dataSource.review.enum.title') }}</span>
      <span class="ml-2 text-[13px] font-normal text-muted">{{ columnName }}</span>
    </template>

    <div class="flex flex-col gap-4" data-test="enum-modal" @keydown.esc="onEsc">
      <div class="text-xs text-muted">{{ $t('saasTenant.dataSource.review.enum.help') }}</div>

      <!-- 一行一个枚举值，「值」「含义」两列分开填；每行最前面是删除图标 -->
      <div class="grid grid-cols-[28px_minmax(0,2fr)_minmax(0,3fr)] gap-x-2 gap-y-2 items-center">
        <span class="text-xs text-muted"></span>
        <span class="text-xs text-muted">{{ $t('saasTenant.dataSource.review.enum.colValue') }}</span>
        <span class="text-xs text-muted">{{ $t('saasTenant.dataSource.review.enum.colLabel') }}</span>
        <template v-for="(row, idx) in rows" :key="idx">
          <div class="flex justify-center">
            <button
              type="button"
              class="w-6 h-6 inline-flex items-center justify-center rounded text-gray-400 hover:text-danger-600 hover:bg-danger-50 cursor-pointer"
              :aria-label="$t('saasTenant.dataSource.review.enum.rowDeleteAria', { n: idx + 1 })"
              :data-test="'enum-row-delete'"
              @click="deleteRow(idx)"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"/>
              </svg>
            </button>
          </div>
          <BaseInput
            :ref="el => setValueRef(el, idx)"
            :model-value="row.value"
            size="sm"
            :state="idx === errorRow ? 'error' : 'default'"
            :aria-label="$t('saasTenant.dataSource.review.enum.rowValueAria', { n: idx + 1 })"
            :data-test="'enum-value-input'"
            @update:model-value="setField(idx, 'value', $event as string)"
            @keydown.enter="onEnter(idx, 'value', $event)"
          />
          <BaseInput
            :ref="el => setLabelRef(el, idx)"
            :model-value="row.label"
            size="sm"
            :aria-label="$t('saasTenant.dataSource.review.enum.rowLabelAria', { n: idx + 1 })"
            :data-test="'enum-label-input'"
            @update:model-value="setField(idx, 'label', $event as string)"
            @keydown.enter="onEnter(idx, 'label', $event)"
          />
        </template>
      </div>

      <div>
        <BaseButton intent="ghost" size="sm" data-test="enum-add-row" @click="addRow">
          {{ $t('saasTenant.dataSource.review.enum.addRow') }}
        </BaseButton>
      </div>
    </div>

    <template #footer>
      <span v-if="error" class="text-xs text-danger-600 mr-auto" data-test="enum-error">{{ error }}</span>
      <BaseButton intent="secondary" data-test="enum-cancel" @click="cancel">
        {{ $t('common.button.cancel') }}
      </BaseButton>
      <BaseButton data-test="enum-save" @click="save">
        {{ $t('common.button.save') }}
      </BaseButton>
    </template>
  </BaseModal>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { formatEnumEntry, parseEnumEntry, type EnumEntry } from './reviewHelpers'

const props = defineProps<{
  /** 显示 */
  modelValue: boolean
  /** 字段当前的枚举值（「值=含义」字符串数组） */
  values: string[]
  /** 字段名，展示在标题旁 */
  columnName: string
}>()

const emit = defineEmits<{
  'update:modelValue': [v: boolean]
  /** 点「保存」写回字段：仍为字符串数组，有含义的写成「值=含义」 */
  save: [values: string[]]
}>()

const { t } = useI18n()

const rows = ref<EnumEntry[]>([])
const error = ref('')
const errorRow = ref(-1)

// 输入法组字时的回车不算（中文输入法用回车选词），由处理器内判断 isComposing

const valueRefs: unknown[] = []
const labelRefs: unknown[] = []

function setValueRef(el: unknown, idx: number) {
  valueRefs[idx] = el
}
function setLabelRef(el: unknown, idx: number) {
  labelRefs[idx] = el
}

function focusEntry(idx: number, field: 'value' | 'label') {
  void nextTick(() => {
    const comp = (field === 'value' ? valueRefs : labelRefs)[idx] as { $el?: HTMLInputElement } | undefined
    const el = comp?.$el ?? (comp as HTMLInputElement | undefined)
    el?.focus()
  })
}

// 每次打开按当前枚举值重建草稿；空字段给一个空行（immediate：首挂即打开的场景）
watch(() => props.modelValue, (v) => {
  if (!v) return
  rows.value = props.values.map(parseEnumEntry)
  if (rows.value.length === 0) rows.value = [{ value: '', label: '' }]
  error.value = ''
  errorRow.value = -1
  focusEntry(0, 'value')
}, { immediate: true })

function onVisibleChange(v: boolean) {
  emit('update:modelValue', v)
}

function close() {
  emit('update:modelValue', false)
}

/** 取消 / Esc / 右上角 X 都不保存；草稿在下次打开时重建 */
function cancel() {
  close()
}

function onEsc(e: KeyboardEvent) {
  if (e.isComposing) return
  e.preventDefault()
  cancel()
}

function setField(idx: number, field: keyof EnumEntry, value: string) {
  rows.value[idx][field] = value
  // 改过出错的行就去掉红框和提示
  if (errorRow.value === idx) {
    errorRow.value = -1
    error.value = ''
  }
}

function addRow() {
  rows.value.push({ value: '', label: '' })
  focusEntry(rows.value.length - 1, 'value')
}

function deleteRow(idx: number) {
  rows.value.splice(idx, 1)
  // 删光了也留一个空行
  if (rows.value.length === 0) {
    rows.value.push({ value: '', label: '' })
    focusEntry(0, 'value')
  } else if (errorRow.value === idx) {
    errorRow.value = -1
    error.value = ''
  }
}

/** 在「值」里回车跳到同一行「含义」，在「含义」里回车新增下一行并落到它的「值」 */
function onEnter(idx: number, field: 'value' | 'label', e: KeyboardEvent) {
  if (e.isComposing) return
  e.preventDefault()
  if (field === 'value') {
    focusEntry(idx, 'label')
    return
  }
  rows.value.push({ value: '', label: '' })
  focusEntry(rows.value.length - 1, 'value')
}

/** 点「保存」才写回字段：填了含义没填值的行标红拦住，两格都空的行忽略，只填值的原样保存 */
function save() {
  rows.value.forEach((r) => {
    r.value = r.value.trim()
    r.label = r.label.trim()
  })
  const bad = rows.value.findIndex(r => !r.value && r.label)
  if (bad >= 0) {
    error.value = t('saasTenant.dataSource.review.enum.errorLabelOnly', { n: bad + 1 })
    errorRow.value = bad
    focusEntry(bad, 'value')
    return
  }
  emit('save', rows.value.filter(r => r.value).map(formatEnumEntry))
  close()
}
</script>
