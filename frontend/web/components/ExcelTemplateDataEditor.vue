<template>
  <div class="space-y-4">
    <div v-if="Object.keys(contract.fields).length" class="grid gap-3 sm:grid-cols-2">
      <label v-for="(spec, key) in contract.fields" :key="key" class="min-w-0 space-y-1 text-sm">
        <span>{{ labels['field:' + key] || key }}{{ spec.required ? ' *' : '' }}</span>
        <BaseSelect v-if="spec.type === 'boolean'" :model-value="display(data.fields[key])" @update:model-value="value => data.fields[key] = parse(value, spec.type)">
          <option value="">—</option><option value="true">{{ tr('yes') }}</option><option value="false">{{ tr('no') }}</option>
        </BaseSelect>
        <BaseInput v-else :model-value="display(data.fields[key])" :type="inputType(spec.type)" :step="spec.type === 'number' ? 'any' : undefined" @update:model-value="value => data.fields[key] = parse(value, spec.type)" />
      </label>
    </div>
    <fieldset v-for="(table, key) in contract.tables" :key="key" class="space-y-2 rounded-lg border border-default p-3">
      <legend class="px-1 text-sm font-medium">{{ labels['table:' + key] || key }}</legend>
      <div v-for="(row, index) in data.tables[key] || []" :key="index" class="grid gap-2 rounded border border-default p-2 sm:grid-cols-2">
        <div class="flex items-center justify-between text-xs text-muted sm:col-span-2">
          <span>{{ tr('rowNumber', { number: index + 1 }) }}</span>
          <BaseButton intent="danger-ghost" size="sm" @click="data.tables[key].splice(index, 1)">{{ t('common.button.delete') }}</BaseButton>
        </div>
        <label v-for="(spec, col) in table.columns" :key="col" class="min-w-0 space-y-1 text-sm">
          <span>{{ labels['table:' + key + ':' + col] || col }}{{ spec.required ? ' *' : '' }}</span>
          <BaseSelect v-if="spec.type === 'boolean'" :model-value="display(row[col])" @update:model-value="value => row[col] = parse(value, spec.type)">
            <option value="">—</option><option value="true">{{ tr('yes') }}</option><option value="false">{{ tr('no') }}</option>
          </BaseSelect>
          <BaseInput v-else :model-value="display(row[col])" :type="inputType(spec.type)" :step="spec.type === 'number' ? 'any' : undefined" @update:model-value="value => row[col] = parse(value, spec.type)" />
        </label>
      </div>
      <BaseButton intent="secondary" size="sm" :disabled="table.max_rows != null && (data.tables[key]?.length || 0) >= table.max_rows" @click="(data.tables[key] ||= []).push({})">{{ tr('addRow') }}</BaseButton>
    </fieldset>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import type { CellValue, FieldContract, TemplateData, ValueKind } from '@/api/excelTemplates'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'

defineProps<{ data: TemplateData; contract: FieldContract; labels: Record<string, string> }>()
const { t } = useI18n()
const tr = (key: string, params: Record<string, string | number> = {}) => t('saasMisc.excelTemplates.' + key, params)
const display = (value?: CellValue) => value == null ? '' : String(value)
function inputType(kind: ValueKind) {
  if (kind === 'number' || kind === 'integer') return 'number'
  if (kind === 'datetime') return 'datetime-local'
  return kind === 'date' ? kind : 'text'
}
function parse(value: string, kind: ValueKind): CellValue {
  if (value === '') return null
  if (kind === 'boolean') return value === 'true'
  return kind === 'number' || kind === 'integer' ? Number(value) : value
}
</script>
