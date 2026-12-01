<template>
  <fieldset v-if="count || form.mode" class="space-y-3 rounded-lg border border-default p-3">
    <legend class="px-1 text-sm font-medium">{{ tr('formulaReview') }}</legend>
    <label class="block max-w-lg space-y-1 text-sm">
      <span>{{ tr('formulaUse') }}</span>
      <BaseSelect :model-value="form.mode" @update:model-value="chooseMode">
        <option value="">{{ tr('chooseFormulaUse') }}</option>
        <option value="preserve">{{ tr('preserve') }}</option>
        <option value="verify_results">{{ tr('verify_results') }}</option>
      </BaseSelect>
    </label>
    <p class="text-sm text-muted">{{ tr(form.mode === 'preserve' ? 'preserveHint' : form.mode ? 'expectedHint' : 'formulaChoiceHint') }}</p>
    <details class="rounded border border-default p-2 text-sm" :open="candidates.length <= 8">
      <summary class="cursor-pointer">{{ t('saasMisc.excelTemplates.sourceFormulas', { count }) }}</summary>
      <ul class="mt-2 max-h-44 space-y-2 overflow-auto">
        <li v-for="item in candidates" :key="item.sheet + '!' + item.cell" class="flex flex-wrap items-center gap-2">
          <button type="button" class="font-mono text-primary-600 underline" @click="emit('locate', item)">{{ item.sheet }}!{{ item.cell }}</button>
          <span class="min-w-0 break-all font-mono">{{ item.formula || tr('formulaUnavailable') }}</span>
          <span class="text-xs text-muted">{{ tr(item.cache_status === 'available' ? 'sourceCacheAvailable' : 'sourceCacheUnknown') }}</span>
          <BaseButton v-if="form.mode === 'verify_results'" intent="secondary" size="sm"
            :disabled="form.targets.length >= 30 || isSelected(item)" @click="addTarget(item)">{{ tr('useFormulaTarget') }}</BaseButton>
        </li>
      </ul>
      <p v-if="count > candidates.length" class="mt-2 text-xs text-muted">{{ tr('formulaPreviewLimit') }}</p>
    </details>
    <template v-if="form.mode === 'verify_results'">
      <div v-for="(target, index) in form.targets" :key="index" class="grid items-end gap-2 sm:grid-cols-[1fr_1fr_auto]">
        <label class="space-y-1 text-sm"><span>{{ tr('formulaSheet') }}</span><BaseSelect v-model="target.sheet" size="sm">
          <option value="">—</option><option v-for="sheet in sheets" :key="sheet.name" :value="sheet.name">{{ sheet.name }}</option>
        </BaseSelect></label>
        <label class="space-y-1 text-sm"><span>{{ tr('formulaCell') }}</span><BaseInput v-model="target.cell" size="sm" placeholder="D3" /></label>
        <BaseButton intent="danger-ghost" size="sm" @click="form.targets.splice(index, 1)">{{ t('common.button.delete') }}</BaseButton>
      </div>
      <BaseButton intent="secondary" size="sm" :disabled="form.targets.length >= 30" @click="addTarget({ sheet: '', cell: '' })">{{ tr('addCheck') }}</BaseButton>
    </template>
  </fieldset>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { FormulaTarget, InspectionSheet } from '@/api/excelTemplates'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { coordinate, type FormulaReviewForm } from './excelTemplateForm'

const props = defineProps<{ sheets: InspectionSheet[] }>()
const form = defineModel<FormulaReviewForm>({ required: true })
const emit = defineEmits<{ locate: [target: FormulaTarget] }>()
const { t } = useI18n()
const tr = (key: string) => t('saasMisc.excelTemplates.' + key)
const count = computed(() => props.sheets.reduce((total, sheet) => total + (sheet.formula_count ?? sheet.formulas.length), 0))
const candidates = computed(() => props.sheets.flatMap(sheet => sheet.formulas.slice(0, 12)
  .map(({ address, ...formula }) => ({ sheet: sheet.name, cell: address, ...formula }))).slice(0, 100))

function chooseMode(value: string) {
  form.value.mode = value as FormulaReviewForm['mode']
  if (value !== 'verify_results') form.value.targets = []
}
function addTarget({ sheet, cell }: FormulaTarget) {
  form.value.targets.push({ sheet, cell })
}
function isSelected(target: FormulaTarget) {
  return form.value.targets.some(item => item.sheet === target.sheet && coordinate(item.cell)?.address === target.cell)
}
</script>
