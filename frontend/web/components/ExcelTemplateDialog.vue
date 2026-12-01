<template>
  <BaseModal :model-value="true" :title="tr('title')" size="xl" mode="edit" :is-dirty="dirty" accessible @update:model-value="open => { if (!open) emit('close') }">
    <div class="min-w-0 space-y-4">
      <label class="block w-full max-w-sm space-y-1 text-sm">
        <span>{{ tr('purpose') }}</span>
        <BaseSelect :model-value="binding?.template_key || ''" :disabled="busy" @update:model-value="switchPurpose">
          <option value="">{{ tr('newBinding') }}</option>
          <option v-for="item in bindings" :key="item.template_key" :value="item.template_key">{{ item.title }}</option>
        </BaseSelect>
      </label>
      <p v-if="binding" class="break-words text-xs text-muted">
        {{ binding.template_key }} · {{ tr('active') }} {{ binding.active?.version ?? tr('none') }}
        <template v-if="binding.draft"> · {{ tr('draftRevision', { revision: binding.revision }) }}</template>
      </p>
      <p v-if="notice" role="status" class="text-sm text-success-700">{{ notice }}</p>
<p v-if="error" role="alert" class="break-words rounded-lg border border-error-200 p-3 text-sm text-error-700">{{ error }}</p>
      <nav :aria-label="tr('title')" class="flex flex-wrap gap-2">
        <BaseButton v-for="item in tabs" :key="item" size="sm" :intent="tab === item ? 'primary' : 'secondary'" :aria-pressed="tab === item" @click="tab = item">{{ tr(item) }}</BaseButton>
      </nav>
      <ExcelTemplateMappingEditor v-show="tab === 'configureTab'" :key="binding?.template_key || 'new'" v-model="form"
        :agent-id="agentId" :files="xlsxFiles" :busy="busy" :can-suggest="Boolean(binding?.draft && !dirty)" :suggestion="suggestion"
        :diagnostics="dirty ? [] : binding?.draft?.diagnostics" :fix-field="fixField"
        @suggest="suggest" @download-source="downloadSource" />
      <ExcelTemplateTrialPanel v-show="tab === 'trialTab'" v-model:formula-review="form.formulaReview"
        :agent-id="agentId" :binding="binding" :dirty="dirty" @download="downloadArtifact" @fix="fixMapping" />
      <section v-show="tab === 'liveTab'" class="space-y-4">
        <dl class="grid gap-3 rounded-lg border border-default p-3 sm:grid-cols-2">
          <div><dt class="text-sm text-muted">{{ tr('active') }}</dt><dd class="text-sm font-semibold">{{ binding?.active?.version ?? tr('none') }}</dd></div>
          <div><dt class="text-sm text-muted">{{ tr('previous') }}</dt><dd class="text-sm font-semibold">{{ binding?.previous?.version ?? tr('none') }}</dd></div>
        </dl>
        <div class="flex flex-wrap gap-2">
          <BaseButton :disabled="busy || dirty || !binding?.draft" @click="confirmPublish = true">{{ tr('publish') }}</BaseButton>
          <BaseButton v-if="binding?.previous?.version" intent="secondary" :disabled="busy || dirty" @click="confirmRollback = true">{{ tr('rollback', { version: binding.previous.version }) }}</BaseButton>
        </div>
        <template v-if="binding?.active">
          <section class="space-y-3 border-t border-default pt-4">
            <ExcelTemplateDataEditor :key="binding.active.version" :contract="editableContract(binding.active)" :labels="binding.active.labels" :data="officialData" />
            <label class="block max-w-sm space-y-1 text-sm"><span>{{ tr('outputName') }}</span><BaseInput v-model="outputName" maxlength="120" /></label>
            <BaseButton :disabled="busy" @click="generate">{{ tr('generate') }}</BaseButton>
            <p v-if="officialArtifact" class="break-words text-sm text-muted">{{ officialArtifact.file_name }} · {{ tr('privateUntil', { time: localTime(officialArtifact.expires_at) }) }}</p>
            <p v-if="officialArtifact?.report.formula_status === 'pending_recalculation'" class="text-sm text-muted">{{ tr('pendingFormula') }}</p>
            <BaseButton v-if="officialArtifact" intent="secondary" size="sm" :disabled="busy" @click="downloadArtifact(officialArtifact)">{{ tr('download') }}</BaseButton>
          </section>
        </template>
        <p v-else class="text-sm text-muted">{{ tr('noneActive') }}</p>
      </section>
    </div>
    <template #footer>
      <div class="flex w-full flex-wrap items-center justify-end gap-2">
        <span v-if="dirty && tab !== 'configureTab'" class="mr-auto text-sm text-muted">{{ tr('saveFirst') }}</span>
        <BaseButton :disabled="busy || (!dirty && Boolean(binding))" @click="save">{{ tr('save') }}</BaseButton>
      </div>
    </template>
  </BaseModal>
  <BaseModal v-model="confirmPublish" :title="tr('confirmPublish')" size="md" accessible>
    <div class="space-y-3 text-sm">
      <p>{{ tr('publishNotice', { title: binding?.title || '', version: binding?.active?.version ?? tr('none') }) }}</p>
      <ul v-if="mappingChanges.length" class="max-h-44 space-y-1 overflow-auto rounded border border-default p-2">
        <li v-for="change in mappingChanges" :key="change.key" class="break-words">{{ change.key }} · {{ change.before }} → {{ change.after }}</li>
      </ul>
    </div>
    <template #footer>
      <BaseButton intent="secondary" :disabled="busy" @click="confirmPublish = false">{{ t('common.button.cancel') }}</BaseButton>
      <BaseButton :disabled="busy" @click="publish">{{ tr('confirmPublish') }}</BaseButton>
    </template>
  </BaseModal>
  <BaseModal v-model="confirmRollback" :title="tr('rollback', { version: binding?.previous?.version || '' })" size="sm" accessible>
    <p class="text-sm text-default">{{ tr('rollbackNotice', { version: binding?.previous?.version || '' }) }}</p>
    <template #footer>
      <BaseButton intent="secondary" :disabled="busy" @click="confirmRollback = false">{{ t('common.button.cancel') }}</BaseButton>
      <BaseButton :disabled="busy" @click="rollback">{{ t('common.button.confirm') }}</BaseButton>
    </template>
  </BaseModal>
  <WechatDownloadGuide v-model="showWechatGuide" :download-url="wechatGuideUrl" />
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { excelTemplateApi, ExcelTemplateApiError, type Artifact, type Binding, type Suggestion, type TemplateData } from '@/api/excelTemplates'
import type { TemplateFile } from '@/api/subagentTemplates'
import { getAuthHeader } from '@/api/auth'
import { resolveApiUrl, saveDownloadUrl } from '@/platform/urlResolver'
import { downloadViaBlob, downloadViaTicket, getDownloadTicketUrl, resolveDownloadStrategy } from '@/utils/download'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import ExcelTemplateDataEditor from './ExcelTemplateDataEditor.vue'
import ExcelTemplateMappingEditor from './ExcelTemplateMappingEditor.vue'
import ExcelTemplateTrialPanel from './ExcelTemplateTrialPanel.vue'
import WechatDownloadGuide from './WechatDownloadGuide.vue'
import { editableContract, invalidKeys, makeDraft, toForm } from './excelTemplateForm'

const props = defineProps<{ agentId: string; files: TemplateFile[]; initialFile: TemplateFile }>()
const emit = defineEmits<{ close: []; downloadSource: [file: TemplateFile] }>()
const { t, locale } = useI18n()
const tr = (key: string, params: Record<string, string | number> = {}) => t('saasMisc.excelTemplates.' + key, params)
const tabs = ['configureTab', 'trialTab', 'liveTab'] as const
const tab = ref<typeof tabs[number]>('configureTab')
const xlsxFiles = computed(() => props.files.filter(file => /\.xlsx$/i.test(file.original_name || file.name)))
const bindings = ref<Binding[]>([])
const binding = ref<Binding | null>(null)
const form = ref(toForm(props.initialFile.name, props.initialFile.file_id))
const baseline = ref('')
const suggestion = ref<Suggestion | null>(null)
const busy = ref(false)
const notice = ref('')
const error = ref('')
const confirmRollback = ref(false)
const confirmPublish = ref(false)
const showWechatGuide = ref(false)
const wechatGuideUrl = ref('')
const officialData = ref<TemplateData>({ fields: {}, tables: {} })
const officialArtifact = ref<Artifact | null>(null)
const outputName = ref('')
const fixField = ref('')
const modified = () => JSON.stringify(form.value)
const dirty = computed(() => Boolean(baseline.value && baseline.value !== modified()))
const localTime = (date: string) => new Date(date).toLocaleString(locale.value)
const mappingChanges = computed(() => {
  const draft = binding.value?.draft
  if (!draft) return []
  const active = binding.value?.active?.mapping
  const changes = []
  for (const part of ['fields', 'tables'] as const) {
    const before = active?.[part] || {}
    const after = draft.mapping[part]
    const target = (item?: { sheet: string; cell?: string; area?: string }) => item ? item.sheet + '!' + (item.cell || item.area) : '—'
    for (const key of new Set([...Object.keys(before), ...Object.keys(after)])) {
      if (JSON.stringify(before[key]) !== JSON.stringify(after[key])) {
        changes.push({ key, before: target(before[key]), after: target(after[key]) })
      }
    }
  }
  return changes
})

function select(item: Binding | null) {
  if (item?.template_key !== binding.value?.template_key) {
    officialArtifact.value = null
    outputName.value = ''
  }
  binding.value = item
  const initial = item?.draft || item?.active
  form.value = toForm(item?.title || props.initialFile.name, props.initialFile.file_id, initial)
  baseline.value = modified()
  suggestion.value = null
  error.value = notice.value = ''
}

function refresh(item: Binding) {
  const index = bindings.value.findIndex(existing => existing.template_key === item.template_key)
  if (index === -1) bindings.value.push(item)
  else bindings.value.splice(index, 1, item)
  select(item)
}

async function operation(callback: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  notice.value = error.value = ''
  try {
    await callback()
  } catch (exception) {
    if (exception instanceof ExcelTemplateApiError) {
      error.value = [exception.fieldPath, exception.message, exception.missing?.length ? tr('missing') + ' · ' + exception.missing.join(', ') : ''].filter(Boolean).join(' · ')
    } else {
      error.value = exception instanceof Error ? exception.message : String(exception)
    }
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  // A new upload can be inspected before it has any bindings.
  baseline.value = ''
  void operation(async () => {
    bindings.value = await excelTemplateApi.list(props.agentId)
    const matching = bindings.value.find(item => [item.draft, item.active, item.previous].some(
      snapshot => snapshot?.file_id === props.initialFile.file_id,
    ))
    select(matching || null)
  })
})

function switchPurpose(key: string) {
  if (dirty.value && !window.confirm(tr('discard'))) return
  select(bindings.value.find(item => item.template_key === key) || null)
  tab.value = 'configureTab'
}

function save() {
  void operation(async () => {
    if (invalidKeys(form.value)) throw new Error(tr('invalidKeys'))
    if (!form.value.title.trim()) throw new Error(tr('titleRequired'))
    const body = makeDraft(form.value, binding.value?.revision ?? 0)
    const item = await excelTemplateApi.save(props.agentId, binding.value?.template_key ?? null, body)
    refresh(item)
    notice.value = tr('saved', { revision: item.revision })
  })
}

function suggest(hint: string) {
  const item = binding.value
  if (!item?.draft) return
  void operation(async () => {
    suggestion.value = await excelTemplateApi.suggest(props.agentId, item.template_key, item.revision, hint)
  })
}

function publish() {
  const item = binding.value
  if (!item?.draft) return
  confirmPublish.value = false
  void operation(async () => {
    const updated = await excelTemplateApi.publish(props.agentId, item.template_key, item.revision)
    refresh(updated)
    notice.value = tr('publishSuccess', { version: updated.active?.version ?? '' })
  })
}

function rollback() {
  const item = binding.value
  if (!item?.active?.version || !item.previous?.version) return
  const { template_key: key, revision, active, previous } = item
  void operation(async () => {
    const updated = await excelTemplateApi.rollback(props.agentId, key, revision, active.version!, previous.version!)
    refresh(updated)
    notice.value = tr('rollbackSuccess', { version: updated.active?.version ?? '' })
    confirmRollback.value = false
  })
}

watch(() => [binding.value?.template_key, binding.value?.active?.version] as const, ([, version]) => {
  if (!version) return
  officialData.value = { fields: {}, tables: Object.fromEntries(Object.keys(binding.value?.active?.field_contract.tables || {}).map(key => [key, []])) }
})

function generate() {
  const item = binding.value
  if (!item?.active) return
  void operation(async () => {
    officialArtifact.value = await excelTemplateApi.generate(props.agentId, item.template_key, officialData.value, outputName.value)
  })
}

function downloadSource(id: string) {
  const file = props.files.find(item => item.file_id === id)
  if (file) emit('downloadSource', file)
}
async function fixMapping(key: string) {
  tab.value = 'configureTab'
  fixField.value = ''
  await nextTick()
  fixField.value = key
}
function downloadArtifact(item: Artifact) {
  void operation(async () => {
    const strategy = resolveDownloadStrategy(item.size_bytes)
    const path = item.download_url.slice(4)
    const url = resolveApiUrl(item.download_url)
    if (strategy === 'wechat_guide') {
      wechatGuideUrl.value = new URL(await getDownloadTicketUrl(path), window.location.origin).href
      showWechatGuide.value = true
    } else if (strategy === 'blob') {
      await downloadViaBlob(url, item.file_name, getAuthHeader())
    } else if (window.agentDesktop) {
      await saveDownloadUrl(url, item.file_name, getAuthHeader())
    } else {
      await downloadViaTicket(path, item.file_name)
    }
  })
}
</script>
