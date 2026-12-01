<template>
  <section class="min-w-0 space-y-2" aria-live="polite">
    <p v-if="!url" class="text-sm text-muted">{{ t('saasMisc.excelTemplates.chooseFile') }}</p>
    <p v-else-if="loading" class="text-sm text-muted">{{ t('common.state.loading') }}</p>
    <p v-else-if="error" class="text-sm text-muted">{{ t('saasMisc.excelTemplates.previewUnavailable') }}</p>
    <template v-else-if="workbook">
      <div class="flex flex-wrap items-center gap-2">
        <label class="text-sm text-muted" :for="sheetControlId">{{ t('saasMisc.excelTemplates.sheet') }}</label>
        <BaseSelect :id="sheetControlId" :model-value="activeSheet" size="sm" class="w-44 max-w-full" @update:model-value="changeSheet">
          <option v-for="sheet in workbook.SheetNames" :key="sheet" :value="sheet">{{ sheet }}</option>
        </BaseSelect>
        <span class="text-xs text-muted">{{ boundsText }}</span>
      </div>
      <div ref="grid" class="max-h-[27rem] min-w-0 overflow-auto rounded-lg border border-default bg-canvas">
        <table class="w-max min-w-full border-separate border-spacing-0 text-xs">
          <thead class="sticky top-0 z-10 bg-surface">
            <tr>
              <th scope="col" class="sticky left-0 bg-surface px-2">#</th>
              <th v-for="column in columns" :key="column.index" scope="col" class="border-b border-r border-default px-3 py-1 text-muted">{{ column.label }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.index">
              <th scope="row" class="sticky left-0 bg-surface px-2 text-muted">{{ row.index + 1 }}</th>
              <td v-for="cell in row.cells" :key="cell.address" class="border-b border-r border-default p-0">
                <button type="button"
                  class="block min-h-8 w-full min-w-20 max-w-40 truncate px-2 py-1 text-left text-default focus-visible:outline focus-visible:outline-2"
                  :class="cell.selected ? 'bg-primary-50 font-semibold' : 'hover:bg-surface-hover'"
                  :data-coordinate="cell.address"
                  :title="cell.formula || cell.text || cell.address"
                  :aria-label="`${cell.address} ${cell.formula || cell.text}`"
                  :aria-pressed="cell.selected"
                  :tabindex="cell.address === keyboardCell ? 0 : -1"
                  @focus="keyboardCell = cell.address"
                  @click="emit('choose', { sheet: activeSheet, cell: cell.anchor, merged: cell.anchor !== cell.address })"
                  @keydown="moveFocus($event, row.index, cell.column)"
                >{{ cell.formula ? '=' + cell.formula : cell.text }}</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="cropped" class="text-xs text-muted">{{ t('saasMisc.excelTemplates.previewLimit') }}</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { WorkBook } from 'xlsx-js-style'
import { getAuthHeader } from '@/api/auth'
import { EXCEL_MAX_PREVIEW_BYTES, EXCEL_MAX_RENDER_ROWS } from '@/utils/officePreview'
import BaseSelect from '@/components/ui/BaseSelect.vue'

const props = defineProps<{ url: string; modelValue: string; focus?: string; selected?: string; size?: number }>()
const emit = defineEmits<{
  'update:modelValue': [name: string]
  choose: [target: { sheet: string; cell: string; merged: boolean }]
  sheets: [names: string[]]
}>()
const { t } = useI18n()
const sheetControlId = `excel-preview-sheet-${getCurrentInstance()?.uid}`
const workbook = shallowRef<WorkBook | null>(null)
const library = shallowRef<typeof import('xlsx-js-style') | null>(null)
const loading = ref(false)
const error = ref(false)
const keyboardCell = ref('A1')
const grid = ref<HTMLElement | null>(null)
const activeSheet = computed(() => workbook.value?.SheetNames.includes(props.modelValue)
  ? props.modelValue : workbook.value?.SheetNames[0] || '')
const sheet = computed(() => workbook.value?.Sheets[activeSheet.value])
const focusCell = computed(() => {
  try {
    return library.value?.utils.decode_cell((props.focus || '').replace(/\$/g, '').toUpperCase()) || { r: 0, c: 0 }
  } catch {
    return { r: 0, c: 0 }
  }
})
const rendered = computed(() => {
  const xlsx = library.value
  if (!xlsx) return { top: 0, left: 0, bottom: 0, right: 0, cropped: false }
  const extent = xlsx.utils.decode_range(sheet.value?.['!ref'] || 'A1:J20')
  const target = focusCell.value
  const top = target.r >= 36 ? Math.min(target.r - 2, EXCEL_MAX_RENDER_ROWS - 36) : 0
  const left = target.c >= 14 ? Math.min(target.c - 2, 16384 - 14) : 0
  const bottom = Math.min(top + 35, EXCEL_MAX_RENDER_ROWS - 1, Math.max(extent.e.r, target.r, top + 15))
  const right = Math.min(left + 13, Math.max(extent.e.c, target.c, left + 7))
  return { top, left, bottom, right, cropped: top > 0 || left > 0 || extent.e.r > bottom || extent.e.c > right }
})
const cropped = computed(() => rendered.value.cropped || Boolean(sheet.value?.['!fullref']))
const columns = computed(() => {
  const { left, right } = rendered.value
  return Array.from({ length: right - left + 1 }, (_, index) => {
    const column = index + left
    return { index: column, label: library.value?.utils.encode_col(column) || '' }
  })
})
const boundsText = computed(() => {
  const { top, bottom, left, right } = rendered.value
  return library.value?.utils.encode_range({ s: { r: top, c: left }, e: { r: bottom, c: right } })
})
const rows = computed(() => {
  const xlsx = library.value
  if (!xlsx || !sheet.value) return []
  const { top, bottom } = rendered.value
  const selected = props.selected ? xlsx.utils.decode_range(props.selected) : null
  const mergedRanges = sheet.value['!merges'] || []
  return Array.from({ length: bottom - top + 1 }, (_, index) => {
    const row = top + index
    return { index: row, cells: columns.value.map(({ index: column }) => {
      const address = xlsx.utils.encode_cell({ r: row, c: column })
      const raw = sheet.value?.[address]
      const merge = mergedRanges.find(({ s, e }) => s.r <= row && e.r >= row && s.c <= column && e.c >= column)
      const anchor = merge ? xlsx.utils.encode_cell(merge.s) : address
      return { address, column, anchor, text: String(raw?.w ?? raw?.v ?? ''), formula: raw?.f,
        selected: Boolean(selected && selected.s.r <= row && selected.e.r >= row && selected.s.c <= column && selected.e.c >= column) }
    }) }
  })
})

function changeSheet(value: string | number) {
  emit('update:modelValue', String(value))
}

function moveFocus(event: KeyboardEvent, row: number, column: number) {
  const offsets: Record<string, [number, number]> = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }
  const offset = offsets[event.key]
  if (!offset || !library.value) return
  const target = { r: row + offset[0], c: column + offset[1] }
  const { top, left, bottom, right } = rendered.value
  if (target.r < top || target.r > bottom || target.c < left || target.c > right) return
  event.preventDefault()
  const address = library.value.utils.encode_cell(target)
  grid.value?.querySelector<HTMLButtonElement>(`[data-coordinate="${address}"]`)?.focus()
}

watch(() => props.url, async (url, _, onCleanup) => {
  workbook.value = null
  loading.value = false
  error.value = false
  if (!url) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  if (props.size && props.size > EXCEL_MAX_PREVIEW_BYTES) {
    error.value = true
    return
  }
  loading.value = true
  try {
    const [response, mod] = await Promise.all([
      fetch(url, { headers: getAuthHeader(), signal: controller.signal }), import('xlsx-js-style'),
    ])
    if (!response.ok) throw new Error()
    const bytes = await response.arrayBuffer()
    if (controller.signal.aborted) return
    if (bytes.byteLength > EXCEL_MAX_PREVIEW_BYTES) throw new Error()
    const xlsx = ((mod as { default?: typeof import('xlsx-js-style') }).default ?? mod) as typeof import('xlsx-js-style')
    library.value = xlsx
    workbook.value = xlsx.read(new Uint8Array(bytes), { type: 'array', sheetRows: EXCEL_MAX_RENDER_ROWS, sheetStubs: true })
    emit('sheets', workbook.value.SheetNames)
    if (!props.modelValue || !workbook.value.SheetNames.includes(props.modelValue)) emit('update:modelValue', activeSheet.value)
  } catch {
    if (!controller.signal.aborted) error.value = true
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

watch([activeSheet, rendered, () => props.focus], async () => {
  if (!library.value) return
  const { top, left, right, bottom } = rendered.value
  const focus = focusCell.value
  keyboardCell.value = library.value.utils.encode_cell({ r: Math.min(bottom, Math.max(top, focus.r || 0)),
    c: Math.min(right, Math.max(left, focus.c || 0)) })
  await nextTick()
  if (props.focus) grid.value?.querySelector(`[data-coordinate="${keyboardCell.value}"]`)?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
})
</script>
