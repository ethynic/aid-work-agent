<template>
  <div v-if="!binding?.draft" class="text-sm text-muted">{{ tr('noneDraft') }}</div>
  <div v-else class="space-y-4">
    <p class="text-sm text-muted">{{ tr('scenarioHint') }}</p>
    <ExcelTemplateFormulaReview v-model="formulaReview" :sheets="binding.draft.inspection.sheets" @locate="locateOriginal" />
    <ExcelTemplateGrid v-if="sourceTarget && !artifact" :url="resolveApiUrl(excelTemplateApi.source(agentId, binding.draft.file_id))"
      v-model="resultSheet" :focus="resultCell" :selected="resultCell" />
    <div class="flex flex-wrap items-end gap-2">
      <label class="min-w-0 space-y-1 text-sm">
        <span>{{ tr('scenario') }}</span>
        <BaseSelect :model-value="scenario" @update:model-value="selectScenario">
          <option v-for="(counts, name) in scenarios" :key="name" :value="name">{{ scenarioLabel(name) }}{{ Object.keys(counts).length ? ' · ' + Object.entries(counts).map(([key, count]) => key + ' ' + count).join(', ') : '' }}</option>
        </BaseSelect>
      </label>
      <BaseButton intent="secondary" :disabled="busy || loading || dirty" @click="makeSamples">{{ tr('aiData') }}</BaseButton>
    </div>
    <p v-if="invalid.length" class="text-sm text-muted">{{ tr('invalidSample') }} · {{ invalid.map(scenarioLabel).join(', ') }}</p>
    <ExcelTemplateDataEditor :contract="editableContract(binding.draft)" :labels="binding.draft.labels" :data="data" />
    <fieldset v-if="binding.draft.formula_review?.mode === 'verify_results' && savedTargets.length" class="space-y-2 rounded-lg border border-default p-3">
      <p class="text-sm text-muted">{{ tr('formulaHint') }}</p>
      <label v-for="target in savedTargets" :key="targetKey(target)" class="block max-w-lg space-y-1 text-sm">
        <span>{{ tr('expected') }} · {{ target.sheet }}!{{ target.cell }}</span>
        <BaseInput :model-value="expectedByScenario[scenario]?.[targetKey(target)]" size="sm" type="number" step="any"
          @update:model-value="value => writeExpected(target, value)" />
      </label>
    </fieldset>
    <BaseButton :disabled="busy || loading || dirty" @click="runTrial">{{ tr('runTrial') }}</BaseButton>
    <p v-if="error" role="alert" class="break-words rounded-lg border border-error-200 p-3 text-sm text-error-700">{{ error }}</p>
    <div v-if="trials.length" class="space-y-3 border-t border-default pt-4">
      <label class="block w-full max-w-xl space-y-1 text-sm"><span>{{ tr('priorTrials') }}</span>
        <BaseSelect :model-value="artifact?.id || ''" @update:model-value="id => showArtifact(trials.find(item => item.id === id) || null)">
          <option value="">{{ tr('chooseTrial') }}</option>
          <option v-for="item in trials" :key="item.id" :value="item.id">{{ item.file_name }} · {{ item.report.coverage?.map(scenarioLabel).join(', ') }} · {{ tr(item.confirmed_at ? 'confirmed' : 'waiting') }}</option>
        </BaseSelect>
      </label>
      <template v-if="artifact">
        <p v-if="formulaPending" role="status" class="rounded border border-default p-2 text-sm">{{ tr('formulaChoiceRequired') }}</p>
        <p v-if="artifact.report.formula_status === 'pending_recalculation'" class="text-sm text-muted">{{ tr('pendingFormula') }}</p>
        <p v-for="([key, rows]) in differentSlots" :key="key" class="text-sm text-muted">
          {{ binding.draft.labels['table:' + key] || key }} · {{ t('saasMisc.excelTemplates.outputSlots', { rows, slots: artifact.report.table_output_slots?.[key] ?? rows }) }}
        </p>
        <div class="flex flex-wrap gap-2">
          <BaseButton intent="secondary" size="sm" :aria-pressed="showSource" @click="showSource = !showSource">{{ tr(showSource ? 'viewResult' : 'viewSource') }}</BaseButton>
          <BaseButton intent="secondary" size="sm" @click="emit('download', artifact)">{{ tr('download') }}</BaseButton>
        </div>
        <ExcelTemplateGrid :url="resolveApiUrl(showSource ? excelTemplateApi.source(agentId, binding.draft.file_id) : artifact.download_url.replace(/\/download$/, '/preview'))"
          v-model="resultSheet" :focus="resultCell" :selected="resultCell" :size="showSource ? undefined : artifact.size_bytes" />
        <ul v-if="artifact.report.fields?.length" class="divide-y divide-default rounded border border-default px-3 text-sm">
          <li v-for="field in artifact.report.fields" :key="field.key" class="grid gap-2 py-2 sm:grid-cols-3">
            <span class="break-words">{{ binding.draft.labels['field:' + field.key] || field.key }} · {{ field.input ?? '—' }}</span>
            <button type="button" class="w-fit text-left font-mono text-primary-600 underline" @click="jump(field.sheet, field.cell)">{{ field.sheet }}!{{ field.cell }}</button>
            <div class="flex min-w-0 flex-wrap items-center justify-between gap-x-2">
              <span class="min-w-0 break-words">{{ field.value ?? '—' }}</span>
              <BaseButton size="sm" intent="ghost" @click="emit('fix', field.key)">{{ tr('fixMapping') }}</BaseButton>
            </div>
          </li>
        </ul>
        <details v-if="Object.keys(artifact.report.readback || {}).length" class="rounded border border-default p-3 text-sm">
          <summary class="cursor-pointer">{{ tr('programReadback') }}</summary>
          <ul class="mt-2 max-h-52 space-y-1 overflow-auto">
            <template v-for="(cells, sheetName) in artifact.report.readback" :key="sheetName">
              <li v-for="(cell, address) in cells" :key="address" class="flex min-w-0 flex-wrap items-center gap-2">
                <button type="button" class="font-mono text-primary-600 underline" @click="jump(sheetName, address)">{{ sheetName }}!{{ address }}</button>
                <span class="min-w-0 break-words">{{ cell.value ?? '—' }}</span>
              </li>
            </template>
          </ul>
        </details>
        <details v-if="artifact.report.formulas?.length" class="rounded border border-default p-3 text-sm">
          <summary class="cursor-pointer">{{ tr('formulaReferenceReview') }}</summary>
          <p class="mt-2 text-muted">{{ tr('referenceChecked') }}</p>
          <ul class="mt-2 max-h-52 space-y-1 overflow-auto">
            <li v-for="proof in artifact.report.formulas" :key="proof.sheet + '!' + proof.cell" class="flex flex-wrap gap-2">
              <button type="button" class="font-mono text-primary-600 underline" @click="jump(proof.sheet, proof.cell)">{{ proof.sheet }}!{{ proof.cell }}</button>
              <span class="min-w-0 break-all font-mono">{{ proof.formula || tr('formulaUnavailable') }}</span>
            </li>
          </ul>
        </details>
        <div class="space-y-3 rounded border border-default p-3">
          <div v-for="(check, index) in artifact.report.formula_checks || []" :key="index" class="grid gap-2 sm:grid-cols-2">
            <div class="min-w-0 space-y-1 text-sm">
              <button type="button" class="text-primary-600 underline" @click="jump(check.sheet, check.actual_cell)">{{ check.sheet }}!{{ check.actual_cell }}</button>
              <p v-if="check.cell !== check.actual_cell" class="text-xs text-muted">{{ tr('source') }} · {{ check.sheet }}!{{ check.cell }}</p>
              <p class="break-words font-mono text-muted">{{ check.formula }}</p>
              <p v-if="check.reference_check === 'matched'" class="text-xs text-muted">{{ tr('referenceChecked') }}</p>
              <p>{{ tr('expected') }} · {{ check.expected }}</p>
            </div>
            <label v-if="!artifact.confirmed_at" class="space-y-1 text-sm"><span>{{ tr('actual') }}</span><BaseInput v-model="measured[index]" size="sm" type="number" step="any" /></label>
            <p v-else class="text-sm">{{ tr('actual') }} · {{ artifact.report.confirmation?.measured[index] }}</p>
          </div>
          <label v-if="!artifact.confirmed_at && artifact.report.requires_desktop" class="flex items-start gap-2 text-sm">
            <input v-model="desktopConfirmed" class="mt-1" type="checkbox" />{{ tr('desktopChecked') }}
          </label>
          <BaseButton v-if="!artifact.confirmed_at" :disabled="busy || loading || dirty || formulaPending || (artifact.report.requires_desktop && !desktopConfirmed) || measured.some(value => value === '')" @click="accept">{{ tr('accept') }}</BaseButton>
          <p v-else class="text-sm font-medium">{{ tr('confirmed') }}</p>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { excelTemplateApi, ExcelTemplateApiError, type Artifact, type Binding, type FormulaTarget, type TemplateData } from '@/api/excelTemplates'
import { resolveApiUrl } from '@/platform/urlResolver'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import ExcelTemplateDataEditor from './ExcelTemplateDataEditor.vue'
import ExcelTemplateFormulaReview from './ExcelTemplateFormulaReview.vue'
import ExcelTemplateGrid from './ExcelTemplateGrid.vue'
import { editableContract, type FormulaReviewForm } from './excelTemplateForm'

const props = defineProps<{ agentId: string; binding: Binding | null; dirty: boolean }>()
const formulaReview = defineModel<FormulaReviewForm>('formulaReview', { required: true })
const emit = defineEmits<{ download: [item: Artifact]; fix: [fieldKey: string] }>()
const { t } = useI18n()
const tr = (key: string) => t('saasMisc.excelTemplates.' + key)
const busy = ref(false)
const loading = ref(false)
const error = ref('')
const data = ref<TemplateData>({ fields: {}, tables: {} })
const scenarios = ref<Record<string, Record<string, number>>>({ baseline: {} })
const samples = ref<Record<string, TemplateData>>({})
const invalid = ref<string[]>([])
const scenario = ref('baseline')
const expectedByScenario = ref<Record<string, Record<string, string>>>({})
const trials = ref<Artifact[]>([])
const artifact = ref<Artifact | null>(null)
const measured = ref<string[]>([])
const desktopConfirmed = ref(false)
const resultSheet = ref('')
const resultCell = ref('')
const showSource = ref(false)
const sourceTarget = ref<FormulaTarget | null>(null)
const savedTargets = computed(() => props.binding?.draft?.formula_review?.targets || [])
const formulaPending = computed(() => {
  const report = artifact.value?.report
  if (!report) return false
  return report.formula_review_status === 'choice_required' || report.formula_review_status === 'targets_required'
    || (!report.formula_review_status && report.formula_status === 'pending_recalculation')
})
const differentSlots = computed(() => Object.entries(artifact.value?.report.table_row_counts || {}).filter(([key, rows]) => {
  const slots = artifact.value?.report.table_output_slots?.[key]
  return slots != null && slots !== rows
}))

const targetKey = (target: FormulaTarget) => JSON.stringify([target.sheet, target.cell])
function writeExpected(target: FormulaTarget, value: string) {
  (expectedByScenario.value[scenario.value] ||= {})[targetKey(target)] = value
}

function scenarioLabel(key: string) {
  const [table, action] = key.split(':')
  return action ? (props.binding?.draft?.labels['table:' + table] || table) + ' · ' + tr(action) : tr(key)
}

function showArtifact(item: Artifact | null) {
  artifact.value = item
  measured.value = (item?.report.formula_checks || []).map(() => '')
  desktopConfirmed.value = false
  showSource.value = false
  sourceTarget.value = null
  const first = item?.report.formula_checks?.[0]
  resultSheet.value = first?.sheet || ''
  resultCell.value = first?.actual_cell || ''
}
function jump(sheetName: string, address: string) {
  showSource.value = false
  resultSheet.value = sheetName
  resultCell.value = address
}
function locateOriginal(target: FormulaTarget) {
  sourceTarget.value = target
  showSource.value = true
  resultSheet.value = target.sheet
  resultCell.value = target.cell
}

function selectScenario(name: string) {
  scenario.value = name
  const sample = samples.value[name]
  if (sample) {
    data.value = JSON.parse(JSON.stringify(sample)) as TemplateData
    return
  }
  const tables: TemplateData['tables'] = {}
  for (const [key, count] of Object.entries(scenarios.value[name] || {})) {
    const previous = data.value.tables[key] || []
    tables[key] = Array.from({ length: count }, (_, index) => previous[index] || {})
  }
  data.value = { fields: data.value.fields, tables }
}

async function operation(callback: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await callback()
  } catch (exception) {
    error.value = exception instanceof ExcelTemplateApiError && exception.fieldPath
      ? exception.fieldPath + ' · ' + exception.message : exception instanceof Error ? exception.message : String(exception)
  } finally {
    busy.value = false
  }
}
watch(() => [props.binding?.template_key, props.binding?.revision, Boolean(props.binding?.draft)] as const, async ([key, revision, draft], previous, onCleanup) => {
  if (!key || revision == null || !draft) return
  if (key === previous?.[0] && revision === previous[1] && draft === previous[2]) return
  let cancelled = false
  onCleanup(() => { cancelled = true })
  const changingPurpose = key !== previous?.[0]
  if (changingPurpose) {
    data.value = { fields: {}, tables: {} }
    expectedByScenario.value = {}
  }
  samples.value = {}
  invalid.value = []
  trials.value = []
  showArtifact(null)
  loading.value = true
  error.value = ''
  try {
    const [counts, list] = await Promise.all([
      excelTemplateApi.scenarioCounts(props.agentId, key, revision),
      excelTemplateApi.listTrials(props.agentId, key, revision),
    ])
    if (cancelled) return
    scenarios.value = counts
    if (changingPurpose || !Object.prototype.hasOwnProperty.call(counts, scenario.value)) {
      selectScenario('baseline')
    } else if (props.binding?.draft) {
      const enabled = editableContract(props.binding.draft)
      data.value.fields = Object.fromEntries(Object.entries(data.value.fields).filter(([key]) => Object.prototype.hasOwnProperty.call(enabled.fields, key)))
      data.value.tables = Object.fromEntries(Object.entries(enabled.tables).map(([table, spec]) => [table,
        (data.value.tables[table] || Array.from({ length: counts[scenario.value][table] || 0 }, () => ({})))
          .map(row => Object.fromEntries(Object.entries(row).filter(([col]) => Object.prototype.hasOwnProperty.call(spec.columns, col))))]))
    }
    trials.value = list
    showArtifact(list[0] || null)
  } catch (exception) {
    if (!cancelled) error.value = exception instanceof Error ? exception.message : String(exception)
  } finally {
    if (!cancelled) loading.value = false
  }
}, { immediate: true })

function makeSamples() {
  const binding = props.binding
  if (!binding) return
  void operation(async () => {
    const result = await excelTemplateApi.trialData(props.agentId, binding.template_key, binding.revision)
    if (!current(binding)) return
    // API records are plain objects. Keep them separate from the editable values.
    samples.value = result.data
    invalid.value = Object.keys(result.invalid)
    scenarios.value = result.scenarios
    selectScenario(scenario.value)
  })
}
function runTrial() {
  const binding = props.binding
  if (!binding) return
  void operation(async () => {
    const checks = savedTargets.value.map(target => {
      const expected = expectedByScenario.value[scenario.value]?.[targetKey(target)]
      if (!expected?.trim() || !Number.isFinite(Number(expected))) throw new Error(tr('formulaExpectedMissing'))
      return { ...target, expected: Number(expected) }
    })
    const item = await excelTemplateApi.trial(props.agentId, binding.template_key, binding.revision, data.value, checks)
    if (!current(binding)) return
    trials.value = [item, ...trials.value]
    showArtifact(item)
  })
}
function accept() {
  const binding = props.binding
  const current = artifact.value
  if (!binding || !current) return
  void operation(async () => {
    const item = await excelTemplateApi.confirm(props.agentId, binding.template_key, current.id, binding.revision,
      measured.value.map(Number), desktopConfirmed.value)
    if (props.binding?.template_key !== binding.template_key || props.binding.revision !== binding.revision) return
    trials.value = trials.value.map(trial => trial.id === item.id ? item : trial)
    showArtifact(item)
  })
}
function current(binding: Binding) {
  return props.binding?.template_key === binding.template_key && props.binding.revision === binding.revision
}
</script>
