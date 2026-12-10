<template>
  <div class="grid items-start gap-4 lg:grid-cols-2">
    <BaseCard :title="text('scanTitle')">
      <form class="space-y-4" @submit.prevent="submit">
        <div>
          <label for="xhs-profile-list" class="mb-1 block text-sm font-medium text-default">{{ text('sourceProfile') }}</label>
          <textarea
            id="xhs-profile-list"
            v-model="profileText"
            :class="[input(), 'min-h-32 resize-y']"
            rows="5"
            maxlength="50000"
            aria-describedby="xhs-scan-scope"
            :placeholder="text('profilePlaceholder')"
          />
          <p id="xhs-scan-scope" class="mt-1 text-xs text-muted">
            {{ text('rangeHelp') }}
          </p>
        </div>
        <div>
          <label for="xhs-lead-keywords" class="mb-1 block text-sm font-medium text-default">{{ text('keywordLabel') }}</label>
          <BaseInput id="xhs-lead-keywords" v-model="keywordsText" class="w-full" maxlength="740"
            aria-describedby="xhs-lead-rule" :placeholder="text('keywordPlaceholder')" />
          <p id="xhs-lead-rule" class="mt-1 text-xs text-muted">
            {{ text('filterHelp') }}
          </p>
        </div>
        <div>
          <label for="xhs-note-age-window" class="mb-1 block text-sm font-medium text-default">
            {{ text('noteAgeLabel') }}
          </label>
          <BaseSelect id="xhs-note-age-window" v-model="noteAgeWindow" aria-describedby="xhs-date-rule">
            <option v-for="window in noteAgeWindows" :key="window" :value="window">{{ text('noteWindow.' + window) }}</option>
          </BaseSelect>
          <p id="xhs-date-rule" class="mt-1 text-xs text-muted">{{ text('noteAgeHelp') }}</p>
        </div>
        <div>
          <label for="xhs-first-message-template" class="mb-1 block text-sm font-medium text-default">
            {{ text('firstMessageLabel') }}
          </label>
          <textarea
            id="xhs-first-message-template"
            v-model="firstMessageTemplate"
            :class="[input(), 'min-h-24 resize-y']"
            rows="4"
            maxlength="2000"
            :disabled="busy"
            aria-describedby="xhs-first-message-help"
          />
          <p id="xhs-first-message-help" class="mt-1 text-xs text-muted">{{ text('firstMessageHelp') }}</p>
        </div>
        <p v-if="!scanReady" class="text-sm text-muted" role="status">{{ readinessText }}</p>
        <BaseButton type="submit" :disabled="!scanReady || busy || !!batchBusy || !profileText.trim()">
          {{ text(busy ? 'scanSubmitting' : 'scanStart') }}
        </BaseButton>
        <p v-if="formError" class="text-sm text-danger-600" role="alert">{{ formError }}</p>
      </form>
    </BaseCard>

    <BaseCard :title="text('historyTitle')">
      <div class="space-y-3">
        <div class="flex justify-end">
          <BaseButton size="sm" intent="secondary" :disabled="historyLoading" @click="refreshHistory(0)">{{ text('refreshHistory') }}</BaseButton>
        </div>
        <p v-if="historyError" class="text-sm text-danger-600" role="alert">{{ historyError }}</p>
        <p v-else-if="historyLoading" class="text-sm text-muted" role="status">{{ text('loadingHistory') }}</p>
        <p v-else-if="!history.length" class="text-sm text-muted">{{ text('emptyHistory') }}</p>
        <ul v-else class="divide-y divide-default">
          <li v-for="item in history" :key="item.id" class="flex flex-wrap items-center justify-between gap-2 py-2">
            <div class="min-w-0">
              <p class="text-sm text-default">{{ text('historySourceCount', { time: formatTime(item.created_at), count: item.source_count }) }}</p>
              <p class="text-xs text-muted">{{ text('historyCounts', { comments: item.comments_read, candidates: item.candidate_count }) }}</p>
            </div>
            <div class="flex items-center gap-2">
              <BaseBadge :intent="batchStyle[item.state]">{{ text('batchState.' + item.state) }}</BaseBadge>
              <BaseButton size="sm" intent="ghost" :aria-label="text('openHandoff', { time: formatTime(item.created_at) })"
                :disabled="detailLoading" @click="openBatch(item.id)">{{ text('view') }}</BaseButton>
            </div>
          </li>
        </ul>
        <div v-if="historyOffset || historyMore" class="flex gap-2">
          <BaseButton v-if="historyOffset" size="sm" intent="secondary" :disabled="historyLoading"
            @click="refreshHistory(historyOffset - 20)">{{ text('prevPage') }}</BaseButton>
          <BaseButton v-if="historyMore" size="sm" intent="secondary" :disabled="historyLoading"
            @click="refreshHistory(historyOffset + 20)">{{ text('nextPage') }}</BaseButton>
        </div>
      </div>
    </BaseCard>

    <BaseCard v-if="batch || detailError || detailLoading" class="lg:col-span-2" :title="text('detailsTitle')">
      <div class="space-y-4">
        <p v-if="detailError" class="text-sm text-danger-600" role="alert">{{ detailError }}</p>
        <p v-else-if="detailLoading" class="text-sm text-muted" role="status">{{ text('loadingDetail') }}</p>
        <template v-if="batch">
          <div class="flex flex-wrap items-center gap-3 text-sm">
            <BaseBadge :intent="batchStyle[batch.state]">{{ text('batchState.' + batch.state) }}</BaseBadge>
            <span class="text-muted">{{ text('detailCounts', { notes: batch.notes_read, comments: batch.comments_read, candidates: batch.candidate_count }) }}</span>
            <span v-if="batchBusy" class="text-muted" role="status">{{ text('reading') }}</span>
            <BaseButton v-if="isActive(batch) && !batchBusy" size="sm" intent="secondary" :disabled="!canResume"
              @click="runBatch(batch)">{{ text('resume') }}</BaseButton>
          </div>
          <p v-if="batch.published_since && batch.published_through" class="text-sm text-muted">
            {{ text('noteDateRun', { start: batch.published_since, end: batch.published_through }) }}
          </p>
          <p v-if="batch.pause_code" class="text-sm text-warning-700" role="status">{{ issueText(batch.pause_code) }}</p>
          <p v-if="isActive(batch) && !batchBusy && !canResume && !batch.pause_code" class="text-sm text-muted">
            {{ text('resumeHelp') }}
          </p>
          <div v-if="batch.first_message_template">
            <h3 class="mb-2 text-sm font-medium text-default">{{ text('savedFirstMessage') }}</h3>
            <p class="select-text whitespace-pre-wrap break-words rounded border border-default px-3 py-2 text-sm text-default">
              {{ batch.first_message_template }}
            </p>
          </div>
          <div>
            <h3 class="mb-2 text-sm font-medium text-default">{{ text('readRange') }}</h3>
            <ul class="space-y-2 text-sm">
              <li v-for="source in batch.sources" :key="source.profile_url"
                class="space-y-1 rounded border border-default px-3 py-2">
                <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <a class="break-all text-primary-700 hover:underline" :href="source.profile_url" target="_blank" rel="noopener noreferrer">
                    {{ source.profile_url }}
                  </a>
                  <span class="text-muted">{{ readLabel(source.state, source.notes_complete) }} · {{ text('noteCount', { count: source.notes.length }) }}</span>
                </div>
                <p v-if="source.unverified_date_count" class="text-muted">
                  {{ text('dateUnverified', { count: source.unverified_date_count }) }}
                </p>
                <p v-if="source.error_code" class="text-danger-600">{{ issueText(source.error_code) }}</p>
                <ul v-if="source.notes.length" class="space-y-1">
                  <li v-for="note in source.notes" :key="note.note_id" class="flex flex-wrap gap-x-2">
                    <span class="text-default">{{ note.title || text('untitledNote') }}</span>
                    <span v-if="note.published_on" class="text-muted">{{ note.published_on }}</span>
                    <span class="text-muted">{{ readLabel(note.state, note.complete) }} · {{ text('commentCount', { count: note.comment_count }) }}</span>
                    <span v-if="note.error_code" class="text-danger-600">{{ issueText(note.error_code) }}</span>
                  </li>
                </ul>
              </li>
            </ul>
          </div>
          <div>
            <h3 class="mb-2 text-sm font-medium text-default">{{ text('candidates') }}</h3>
            <p v-if="!batch.candidates.length" class="text-sm text-muted">
              {{ text(isActive(batch) ? 'emptyActive' : batch.state === 'succeeded' ? 'emptySucceeded' : 'emptyPartial') }}
            </p>
            <ul v-else class="space-y-2">
              <li v-for="candidate in batch.candidates" :key="candidate.profile_url"
                class="space-y-2 rounded border border-default px-3 py-2">
                <div class="flex flex-wrap items-center gap-2 text-sm">
                  <a class="break-all text-primary-700 hover:underline" :href="candidate.profile_url" target="_blank" rel="noopener noreferrer">
                    {{ candidate.nickname || text('candidateProfile') }}
                  </a>
                  <BaseBadge size="sm" :intent="candidate.level === 'qualified' ? 'success' : 'warning'">
                    {{ text(candidate.level) }}
                  </BaseBadge>
                </div>
                <ul class="space-y-2">
                  <li v-for="item in candidate.evidence" :key="item.note_id + '/' + item.comment_id" class="text-sm">
                    <p class="break-words text-default">「{{ item.quote }}」</p>
                    <p class="text-muted">{{ item.reasons.map(reason => text('reason.' + reason.kind, { value: reason.value })).join(' · ') }}</p>
                    <p class="text-xs text-muted">
                      <a class="text-primary-700 hover:underline" :href="item.source_profile_url" target="_blank" rel="noopener noreferrer">{{ text('sourceProfile') }}</a>
                      · {{ text('noteLabel', { title: item.note_title || text('untitledNote'), id: item.note_id }) }}
                    </p>
                  </li>
                </ul>
              </li>
            </ul>
          </div>
        </template>
      </div>
    </BaseCard>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { input } from '@/variants/input'
import { generateUuid } from '@/utils/uuid'
import {
  advanceXiaohongshuBatch, createXiaohongshuBatch, getXiaohongshuBatch, listXiaohongshuBatches,
  type XiaohongshuBatch, type XiaohongshuBatchRequest, type XiaohongshuBatchSummary,
  type XiaohongshuDevice, type XiaohongshuNoteAgeWindow,
} from '@/api/localTools'

const props = defineProps<{
  deviceId: string | null
  readiness: XiaohongshuDevice['status']
  deviceBusy: boolean
  dateFilterReady: boolean
  defaultFirstMessageTemplate: string
}>()
const { t, te, locale } = useI18n()
const text = (key: string, values: Record<string, string | number> = {}) => t('connections.xiaohongshu.' + key, values)
const deviceReady = computed(() => props.readiness === 'ready' && !!props.deviceId && !props.deviceBusy)
const scanReady = computed(() => deviceReady.value && props.dateFilterReady)
const readinessText = computed(() => {
  if (props.deviceBusy) return text('waitDevice')
  if (props.readiness === 'offline') return text('deviceState.offline')
  if (props.readiness === 'missing_plugin') return text('readPluginMissing')
  if (props.readiness === 'ready') return text('datePluginMissing')
  return text('deviceState.no_device')
})
const profileText = ref('')
const noteAgeWindows = ['7d', '14d', '1m', '2m', '3m'] as const satisfies readonly XiaohongshuNoteAgeWindow[]
const noteAgeWindow = ref<XiaohongshuNoteAgeWindow>('1m')
const firstMessageDraft = ref<string | null>(null)
const firstMessageTemplate = computed({
  get: () => firstMessageDraft.value ?? props.defaultFirstMessageTemplate,
  set: value => { firstMessageDraft.value = value },
})
const keywordsText = ref('AI员工、智能体、企微、企业微信、客服、知识库、报表、流程、私有化、采购比价')
const busy = ref(false)
const formError = ref('')
const history = ref<XiaohongshuBatchSummary[]>([])
const historyOffset = ref(0)
const historyMore = ref(false)
const historyLoading = ref(false)
const historyError = ref('')
const batch = ref<XiaohongshuBatch | null>(null)
const batchBusy = ref(false)
const detailError = ref('')
const detailLoading = ref(false)
const page = new AbortController()
let detail = new AbortController()
let lastSubmission: { shape: string; request: XiaohongshuBatchRequest } | undefined

const batchStyle = {
  queued: 'neutral', running: 'info', succeeded: 'success', partial: 'warning', failed: 'danger',
} as const
const issueText = (code: string) => {
  const key = 'issues.' + code
  return text(te('connections.xiaohongshu.' + key) ? key : 'issueFallback')
}
const formatTime = (value: string) => new Date(value).toLocaleString(locale.value, { timeZone: 'Asia/Shanghai', hour12: false })
const isActive = (item: XiaohongshuBatchSummary) => item.state === 'queued' || item.state === 'running'
const canResume = computed(() => deviceReady.value && batch.value?.device_id === props.deviceId &&
  (!batch.value?.published_since || props.dateFilterReady))
const readLabel = (state: string, complete: boolean | null) => {
  if (state === 'succeeded') return text(complete ? 'readComplete' : 'batchState.partial')
  return text(state === 'failed' ? 'batchState.failed' : state === 'skipped' ? 'readSkipped' : 'batchState.queued')
}
const errorText = (error: unknown, fallback: string) => error instanceof Error ? error.message : fallback

async function refreshHistory(offset: number) {
  if (historyLoading.value) return
  historyLoading.value = true
  historyError.value = ''
  try {
    const response = await listXiaohongshuBatches(offset, page.signal)
    if (page.signal.aborted) return
    history.value = response.batches
    historyMore.value = response.has_more
    historyOffset.value = offset
  } catch (error) {
    if (!page.signal.aborted) historyError.value = errorText(error, text('historyFailed'))
  } finally {
    historyLoading.value = false
  }
}

function updateHistory(item: XiaohongshuBatch) {
  const i = history.value.findIndex(row => row.id === item.id)
  if (i >= 0) history.value[i] = item
  else if (!historyOffset.value) history.value = [item, ...history.value].slice(0, 20)
}

function restartDetail() {
  detail.abort()
  detail = new AbortController()
  detailError.value = ''
  batchBusy.value = false
  return detail.signal
}

async function openBatch(id: string) {
  const signal = restartDetail()
  batch.value = null
  detailLoading.value = true
  try {
    const item = await getXiaohongshuBatch(id, signal)
    if (!signal.aborted) batch.value = item
  } catch (error) {
    if (!signal.aborted) detailError.value = errorText(error, text('detailsFailed'))
  } finally {
    if (!signal.aborted) detailLoading.value = false
  }
}

async function runBatch(initial: XiaohongshuBatch) {
  const signal = restartDetail()
  detailLoading.value = false
  let item = initial
  batch.value = item
  batchBusy.value = true
  try {
    while (!signal.aborted && isActive(item) && canResume.value) {
      item = await advanceXiaohongshuBatch(initial.id, signal)
      if (signal.aborted) return
      batch.value = item
      updateHistory(item)
      if (item.pause_code || !isActive(item)) break
      await new Promise<void>(resolve => setTimeout(resolve, 1200))
    }
  } catch (error) {
    if (!signal.aborted) detailError.value = errorText(error, text('scanInterrupted'))
  } finally {
    if (!signal.aborted) batchBusy.value = false
  }
}

async function submit() {
  const deviceId = props.deviceId
  if (!scanReady.value || !deviceId || busy.value || batchBusy.value) return
  formError.value = ''
  const profileUrls = profileText.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
  const keywords = keywordsText.value.split(/[、，,\n]/).map(part => part.trim()).filter(Boolean)
  if (!profileUrls.length || profileUrls.length > 20 || !keywords.length || keywords.length > 20) {
    formError.value = text('scanInvalid')
    return
  }
  const fields: Omit<XiaohongshuBatchRequest, 'request_id'> = {
    device_id: deviceId, profile_urls: profileUrls, keywords, note_age_window: noteAgeWindow.value,
    first_message_template: firstMessageDraft.value ?? undefined,
  }
  const shape = JSON.stringify(fields)
  if (lastSubmission?.shape !== shape) lastSubmission = { shape, request: { ...fields, request_id: generateUuid() } }
  busy.value = true
  try {
    const item = await createXiaohongshuBatch(lastSubmission.request, page.signal)
    if (page.signal.aborted) return
    lastSubmission = undefined
    firstMessageDraft.value = null
    updateHistory(item)
    void runBatch(item)
  } catch (error) {
    if (!page.signal.aborted) formError.value = errorText(error, text('createFailed'))
  } finally {
    busy.value = false
  }
}

onMounted(() => void refreshHistory(0))
onBeforeUnmount(() => {
  page.abort()
  detail.abort()
})
</script>
