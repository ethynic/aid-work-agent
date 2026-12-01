<template>
  <div class="space-y-4">
    <div class="grid gap-3 sm:grid-cols-2">
      <label class="space-y-1 text-sm"><span>{{ tr('name') }}</span><BaseInput v-model="form.title" maxlength="100" /></label>
      <label class="min-w-0 space-y-1 text-sm">
        <span>{{ tr('source') }}</span>
        <BaseSelect v-model="form.fileId"><option v-for="file in files" :key="file.file_id" :value="file.file_id">{{ file.name }}</option></BaseSelect>
      </label>
    </div>
    <p class="text-sm text-muted">{{ tr('guidance') }}</p>
    <div class="flex flex-wrap gap-2 xl:hidden">
      <BaseButton size="sm" :intent="mobilePane === 'bindings' ? 'primary' : 'secondary'" :aria-pressed="mobilePane === 'bindings'" @click="mobilePane = 'bindings'">{{ tr('bindings') }}</BaseButton>
      <BaseButton size="sm" :intent="mobilePane === 'preview' ? 'primary' : 'secondary'" :aria-pressed="mobilePane === 'preview'" @click="mobilePane = 'preview'">{{ tr('workbookPreview') }}</BaseButton>
    </div>
    <div class="grid min-w-0 gap-4 xl:grid-cols-2">
      <section ref="preview" class="min-w-0 space-y-3 xl:sticky xl:top-0 xl:col-start-2 xl:row-start-1 xl:self-start"
        :class="mobilePane === 'preview' ? 'block' : 'hidden xl:block'">
        <p v-if="pick" class="rounded border border-default bg-canvas p-2 text-sm" role="status">{{ tr(pick.mode === 'field' ? 'pickingCell' : (corner ? 'pickingEnd' : 'pickingStart')) }}</p>
        <p v-if="mergedAnchor" class="text-xs text-muted" role="status">{{ t('saasMisc.excelTemplates.mergedAnchor', { cell: mergedAnchor }) }}</p>
        <ExcelTemplateGrid :url="resolveApiUrl(excelTemplateApi.source(agentId, form.fileId))" v-model="sheet"
          :focus="focus" :selected="selection" :size="files.find(file => file.file_id === form.fileId)?.size_bytes"
          @choose="selectCoordinate" />
        <BaseButton intent="secondary" size="sm" :disabled="busy" @click="emit('downloadSource', form.fileId)">{{ tr('downloadSource') }}</BaseButton>
      </section>
      <section class="min-w-0 space-y-3 xl:col-start-1 xl:row-start-1" :class="mobilePane === 'bindings' ? 'block' : 'hidden xl:block'">
        <button v-for="(issue, index) in diagnostics" :key="index" type="button" class="block w-full break-words rounded border border-default p-2 text-left text-sm"
          @click="focusIssue(issue)">{{ issue.key }} · {{ issue.message }}</button>
        <fieldset v-for="(field, index) in form.fields" :key="index" class="space-y-2 rounded-lg border border-default p-3">
          <p class="text-xs text-muted">{{ tr(field.sheet && field.cell ? 'bound' : 'unbound') }}</p>
          <div class="grid gap-2 sm:grid-cols-2">
            <label class="space-y-1 text-sm"><span>{{ tr('fieldKey') }}</span><BaseInput v-model="field.key" size="sm" maxlength="60" placeholder="customer_id" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('fieldLabel') }}</span><BaseInput v-model="field.label" size="sm" /></label>
            <label class="space-y-1 text-sm">
              <span>{{ tr('valueType') }}</span>
              <BaseSelect :model-value="field.type" size="sm" @update:model-value="value => field.type = value as ValueKind"><option v-for="kind in kinds" :key="kind" :value="kind">{{ tr('kinds.' + kind) }}</option></BaseSelect>
            </label>
            <label class="flex items-center gap-2 text-sm"><input v-model="field.required" type="checkbox" />{{ tr('required') }}</label>
            <label class="space-y-1 text-sm"><span>{{ tr('sheet') }}</span><BaseInput v-model="field.sheet" size="sm" @focus="locate(field.sheet, field.cell)" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('cell') }}</span><BaseInput v-model="field.cell" size="sm" placeholder="A1" @blur="locate(field.sheet, field.cell)" /></label>
          </div>
          <div class="flex flex-wrap gap-2">
            <BaseButton size="sm" intent="secondary" @click="startPick('field', index, field.sheet, field.cell)">{{ tr('pickCell') }}</BaseButton>
            <BaseButton size="sm" intent="danger-ghost" @click="removeField(index)">{{ t('common.button.delete') }}</BaseButton>
          </div>
        </fieldset>
        <BaseButton intent="secondary" size="sm" @click="form.fields.push({ ...valueRow(), sheet: '', cell: '' })">{{ tr('addField') }}</BaseButton>
        <fieldset v-for="(table, index) in form.tables" :key="index" class="space-y-3 rounded-lg border border-default p-3">
          <p class="text-xs text-muted">{{ tr(table.sheet && table.area ? 'bound' : 'unbound') }}</p>
          <div class="grid gap-2 sm:grid-cols-2">
            <label class="space-y-1 text-sm"><span>{{ tr('fieldKey') }}</span><BaseInput v-model="table.key" size="sm" maxlength="60" placeholder="items" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('fieldLabel') }}</span><BaseInput v-model="table.label" size="sm" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('sheet') }}</span><BaseInput v-model="table.sheet" size="sm" @focus="locate(table.sheet, table.area)" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('area') }}</span><BaseInput v-model="table.area" size="sm" placeholder="A6:D7" @blur="locate(table.sheet, table.area)" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('minRows') }}</span><BaseInput v-model="table.min" size="sm" type="number" min="0" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('maxRows') }}</span><BaseInput v-model="table.max" size="sm" type="number" min="0" :placeholder="tr('unlimited')" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('resize') }}</span>
              <BaseSelect :model-value="table.resize" size="sm" @update:model-value="value => table.resize = value as TableBinding['resize']">
                <option value="fixed">{{ tr('fixed') }}</option><option value="whole_rows">{{ tr('whole_rows') }}</option>
              </BaseSelect>
            </label>
            <label v-if="table.resize === 'whole_rows' && Number(table.min) === 0" class="space-y-1 text-sm"><span>{{ tr('emptyRows') }}</span>
              <BaseSelect :model-value="table.empty || ''" size="sm" @update:model-value="value => table.empty = (value || null) as TableBinding['empty_rows']">
                <option value="">{{ tr('emptyUnselected') }}</option><option value="remove">{{ tr('remove') }}</option><option value="keep_blank">{{ tr('keep_blank') }}</option>
              </BaseSelect>
            </label>
          </div>
          <div class="flex flex-wrap gap-2">
            <BaseButton size="sm" intent="secondary" @click="startPick('table', index, table.sheet, table.area)">{{ tr('pickArea') }}</BaseButton>
            <BaseButton size="sm" intent="danger-ghost" @click="removeTable(index)">{{ t('common.button.delete') }}</BaseButton>
          </div>
          <fieldset v-for="(column, colIndex) in table.columns" :key="colIndex" class="grid gap-2 rounded border border-default p-2 sm:grid-cols-2">
            <label class="space-y-1 text-sm"><span>{{ tr('fieldKey') }}</span><BaseInput v-model="column.key" size="sm" maxlength="60" placeholder="quantity" /></label>
            <label class="space-y-1 text-sm"><span>{{ tr('fieldLabel') }}</span><BaseInput v-model="column.label" size="sm" /></label>
            <label class="space-y-1 text-sm">
              <span>{{ tr('valueType') }}</span>
              <BaseSelect :model-value="column.type" size="sm" @update:model-value="value => column.type = value as ValueKind"><option v-for="kind in kinds" :key="kind" :value="kind">{{ tr('kinds.' + kind) }}</option></BaseSelect>
            </label>
            <label class="space-y-1 text-sm"><span>{{ tr('column') }}</span><BaseInput v-model="column.column" size="sm" placeholder="B" /></label>
            <label class="flex items-center gap-2 text-sm"><input v-model="column.required" type="checkbox" />{{ tr('required') }}</label>
            <BaseButton size="sm" intent="danger-ghost" @click="table.columns.splice(colIndex, 1)">{{ t('common.button.delete') }}</BaseButton>
          </fieldset>
          <BaseButton size="sm" intent="secondary" @click="table.columns.push({ ...valueRow(), column: '' })">{{ tr('addColumn') }}</BaseButton>
          <div v-if="unmappedColumns(table).length" class="space-y-2">
            <p class="text-sm text-muted">{{ tr('unmapped') }}</p>
            <label v-for="column in unmappedColumns(table)" :key="column" class="flex items-center gap-2 text-sm">
              <span class="w-10 font-mono">{{ column }}</span>
              <BaseSelect :model-value="table.actions[column] || ''" size="sm" @update:model-value="value => setAction(table, column, value)">
                <option value="">—</option><option v-for="action in actions" :key="action" :value="action">{{ tr(action) }}</option>
              </BaseSelect>
            </label>
          </div>
        </fieldset>
        <BaseButton intent="secondary" size="sm" @click="form.tables.push(tableRow())">{{ tr('addTable') }}</BaseButton>
      </section>
    </div>
    <fieldset class="space-y-2 rounded-lg border border-default p-3">
      <label class="block space-y-1 text-sm"><span>{{ tr('aiHint') }}</span><BaseInput v-model="hint" maxlength="1000" /></label>
      <BaseButton intent="secondary" size="sm" :disabled="busy || !canSuggest" @click="emit('suggest', hint)">{{ tr('suggest') }}</BaseButton>
      <div v-if="suggestion" class="space-y-2">
        <h3 class="text-sm font-medium">{{ tr('proposed') }}</h3>
        <ul class="space-y-2">
          <li v-for="(target, key) in suggestion.fields" :key="key" class="flex flex-wrap items-center gap-2 text-sm">
            <button type="button" class="text-primary-600 underline" @click="locate(target.sheet, target.cell)">{{ key }} · {{ target.sheet }}!{{ target.cell }}</button>
            <span class="min-w-0 break-words text-muted">{{ suggestion.evidence['fields.' + key] }}</span>
            <BaseButton intent="secondary" size="sm" @click="applyField(key, target)">{{ tr('apply') }}</BaseButton>
          </li>
          <li v-for="(target, key) in suggestion.tables" :key="key" class="flex flex-wrap items-center gap-2 text-sm">
            <button type="button" class="text-primary-600 underline" @click="locate(target.sheet, target.area)">{{ key }} · {{ target.sheet }}!{{ target.area }}</button>
            <span class="min-w-0 break-words text-muted">{{ suggestion.evidence['tables.' + key] }}</span>
            <BaseButton intent="secondary" size="sm" @click="applyTable(key, target)">{{ tr('apply') }}</BaseButton>
          </li>
        </ul>
        <ul v-if="suggestion.alternatives" class="space-y-2">
          <template v-for="(options, key) in suggestion.alternatives.fields" :key="key">
            <li v-for="{ binding, evidence } in options" :key="binding.sheet + binding.cell" class="flex flex-wrap items-center gap-2 text-sm">
              <button type="button" class="text-primary-600 underline" @click="focusIssue({ sheet: binding.sheet, target: binding.cell })">{{ key }} · {{ binding.sheet }}!{{ binding.cell }}</button>
              <span class="min-w-0 break-words text-muted">{{ evidence }}</span>
              <BaseButton intent="secondary" size="sm" @click="applyField(key, binding)">{{ tr('apply') }}</BaseButton>
            </li>
          </template>
          <template v-for="(options, key) in suggestion.alternatives.tables" :key="key">
            <li v-for="{ binding, evidence } in options" :key="binding.sheet + binding.area" class="flex flex-wrap items-center gap-2 text-sm">
              <button type="button" class="text-primary-600 underline" @click="focusIssue({ sheet: binding.sheet, target: binding.area })">{{ key }} · {{ binding.sheet }}!{{ binding.area }}</button>
              <span class="min-w-0 break-words text-muted">{{ evidence }}</span>
              <BaseButton intent="secondary" size="sm" @click="applyTable(key, binding)">{{ tr('apply') }}</BaseButton>
            </li>
          </template>
        </ul>
        <p v-for="warning in suggestion.warnings" :key="warning" class="break-words text-xs text-muted">{{ warning }}</p>
      </div>
    </fieldset>
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { excelTemplateApi, type ColumnAction, type FieldBinding, type Snapshot, type Suggestion, type TableBinding, type ValueKind } from '@/api/excelTemplates'
import type { TemplateFile } from '@/api/subagentTemplates'
import { resolveApiUrl } from '@/platform/urlResolver'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import ExcelTemplateGrid from './ExcelTemplateGrid.vue'
import { valueRow, tableRow, coordinate, range, columnLabel, type EditorForm, type TableRow } from './excelTemplateForm'

const props = defineProps<{ agentId: string; files: TemplateFile[]; busy: boolean; canSuggest: boolean; suggestion: Suggestion | null; diagnostics?: Snapshot['diagnostics']; fixField?: string }>()
const form = defineModel<EditorForm>({ required: true })
const emit = defineEmits<{ suggest: [hint: string]; downloadSource: [fileId: string] }>()
const { t } = useI18n()
const tr = (key: string) => t('saasMisc.excelTemplates.' + key)
const kinds: ValueKind[] = ['auto', 'text', 'number', 'integer', 'boolean', 'date', 'datetime']
const actions: ColumnAction[] = ['clear', 'keep_fixed', 'keep_formula']
const hint = ref('')
const sheet = ref('')
const preview = ref<HTMLElement | null>(null)
const mobilePane = ref<'bindings' | 'preview'>('bindings')
const focus = ref('')
const selection = ref('')
const pick = ref<{ mode: 'field' | 'table'; index: number } | null>(null)
const corner = ref<{ sheet: string; cell: string } | null>(null)
const mergedAnchor = ref('')

watch(() => form.value.fileId, () => {
  pick.value = null
  mergedAnchor.value = ''
  sheet.value = focus.value = selection.value = ''
})
watch(() => props.fixField, (key) => {
  const index = form.value.fields.findIndex(field => field.key === key)
  if (index >= 0) {
    const field = form.value.fields[index]
    startPick('field', index, field.sheet, field.cell)
  }
})

function locate(sheetName: string, target: string) {
  if (sheetName) sheet.value = sheetName
  const bounds = range(target)
  focus.value = bounds?.start.address || ''
  selection.value = bounds ? bounds.start.address + ':' + bounds.end.address : ''
}
function startPick(mode: 'field' | 'table', index: number, targetSheet: string, target: string) {
  locate(targetSheet, target)
  pick.value = { mode, index }
  corner.value = null
  showPreview()
}
function showPreview() {
  mobilePane.value = 'preview'
  void nextTick(() => preview.value?.scrollIntoView({ block: 'nearest' }))
}
function focusIssue(issue: { sheet?: string; target?: string }) {
  if (issue.sheet && issue.target) {
    locate(issue.sheet, issue.target)
    showPreview()
  }
}
function selectCoordinate(target: { sheet: string; cell: string; merged: boolean }) {
  mergedAnchor.value = target.merged ? target.cell : ''
  if (!pick.value) {
    locate(target.sheet, target.cell)
    return
  }
  if (pick.value.mode === 'field') {
    const field = form.value.fields[pick.value.index]
    Object.assign(field, { sheet: target.sheet, cell: target.cell })
    pick.value = null
    locate(target.sheet, target.cell)
    return
  }
  if (!corner.value || corner.value.sheet !== target.sheet) {
    corner.value = target
    locate(target.sheet, target.cell)
    return
  }
  const bounds = range(corner.value.cell + ':' + target.cell)
  if (!bounds) {
    corner.value = target
    return
  }
  const area = bounds.start.address + ':' + bounds.end.address
  Object.assign(form.value.tables[pick.value.index], { sheet: target.sheet, area })
  pick.value = corner.value = null
  locate(target.sheet, area)
}
function updatePick(mode: 'field' | 'table', removed: number) {
  if (pick.value?.mode !== mode) return
  if (pick.value.index === removed) pick.value = null
  else if (pick.value.index > removed) pick.value.index--
}
function removeField(index: number) {
  form.value.fields.splice(index, 1)
  updatePick('field', index)
}
function removeTable(index: number) {
  form.value.tables.splice(index, 1)
  updatePick('table', index)
}
function unmappedColumns(table: TableRow) {
  const bounds = range(table.area)
  if (!bounds) return []
  const used = new Set(table.columns.map(column => coordinate(column.column.trim().toUpperCase() + '1')?.column))
  return Array.from({ length: bounds.end.column - bounds.start.column + 1 }, (_, index) => bounds.start.column + index)
    .filter(column => !used.has(column)).map(columnLabel)
}
function setAction(table: TableRow, column: string, value: string) {
  if (value) table.actions[column] = value as ColumnAction
  else delete table.actions[column]
}
function applyField(key: string, target: FieldBinding) {
  const field = form.value.fields.find(item => item.key === key)
  if (field) Object.assign(field, { sheet: target.sheet, cell: target.cell })
  focusIssue({ sheet: target.sheet, target: target.cell })
}
function applyTable(key: string, target: TableBinding) {
  const table = form.value.tables.find(item => item.key === key)
  if (!table) return
  Object.assign(table, { sheet: target.sheet, area: target.area, resize: target.resize, empty: target.empty_rows,
    actions: { ...target.column_actions } })
  for (const column of table.columns) {
    if (target.columns[column.key]) column.column = target.columns[column.key]
  }
  focusIssue({ sheet: target.sheet, target: target.area })
}
</script>
