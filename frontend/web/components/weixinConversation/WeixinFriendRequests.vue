<template>
  <div class="min-w-0 space-y-4">
    <nav :aria-label="$t('weixinConversation.friends.navAria')" class="flex flex-wrap gap-2">
      <BaseButton type="button" :aria-pressed="view === 'import'" :intent="view === 'import' ? 'primary' : 'secondary'"
        @click="view = 'import'">{{ $t('weixinConversation.friends.tabImport') }}</BaseButton>
      <BaseButton type="button" :aria-pressed="view === 'history'" :intent="view === 'history' ? 'primary' : 'secondary'"
        @click="showHistory">{{ $t('weixinConversation.friends.tabHistory') }}</BaseButton>
    </nav>

    <div v-show="view === 'import'" class="space-y-3">
      <BaseCard>
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="min-w-0">
            <h2 class="m-0 text-base font-semibold text-default">{{ $t('weixinConversation.friends.listTitle') }}</h2>
            <p v-if="draft" class="mt-1 break-all text-sm text-muted">{{ draft.filename }} · {{ $t('weixinConversation.friends.entriesCount', { count: draft.contacts.length }) }}</p>
          </div>
          <input ref="fileInput" type="file" accept=".xlsx,.csv" hidden @change="uploadFile">
          <BaseButton type="button" intent="secondary" :disabled="uploading || submitting" @click="fileInput?.click()">
            {{ uploading ? $t('weixinConversation.friends.reading') : $t('weixinConversation.friends.upload') }}
          </BaseButton>
        </div>
        <p class="mb-0 mt-2 text-xs text-muted">{{ $t('weixinConversation.friends.uploadHint') }}</p>
        <p v-if="exclusions.length" class="mb-0 mt-3 rounded-lg bg-warning-50 px-3 py-2 text-sm text-warning-800" role="status">
          {{ $t('weixinConversation.friends.excluded', { count: excludedCount, reasons: exclusions.join('、') }) }}
        </p>
        <p v-if="uploadError" class="mb-0 mt-2 text-sm text-danger-700" role="alert">{{ uploadError }}</p>
      </BaseCard>

      <BaseCard v-if="draft && eligible.length">
        <h2 class="m-0 text-base font-semibold text-default">{{ $t('weixinConversation.friends.pendingTitle') }}</h2>
        <p class="mb-3 mt-1 text-sm text-muted" aria-live="polite">
          {{ submitted ? $t('weixinConversation.friends.processed') : $t('weixinConversation.friends.selectionSummary', { selected: selectedCount, total: eligible.length }) }}
        </p>
        <BaseTable :columns="previewColumns" :data="eligible">
          <template #selected="{ row }">
            <input v-model="row.selected" type="checkbox" :disabled="submitting || submitted"
              :aria-label="$t('weixinConversation.friends.submitAria', { name: row.name || row.identifier })">
          </template>
          <template #name="{ row }"><span class="break-all">{{ row.name || '—' }}</span></template>
          <template #identifier="{ row }"><span class="break-all">{{ row.identifier }}</span></template>
        </BaseTable>
        <form class="mt-4 flex flex-wrap items-end justify-between gap-3" @submit.prevent="submit">
          <label for="weixin-friend-verification" class="block max-w-md space-y-1 text-sm">
            <span>{{ $t('weixinConversation.friends.verifyLabel') }} <span class="text-muted">{{ $t('weixinConversation.friends.optional') }}</span></span>
            <BaseInput id="weixin-friend-verification" v-model="verifyMessage" maxlength="60"
              :disabled="submitting || submitted" :placeholder="$t('weixinConversation.friends.verifyPlaceholder')" />
            <span class="block text-xs text-muted">{{ $t('weixinConversation.friends.verifyHint') }}</span>
          </label>
          <BaseButton type="submit" :disabled="!canSubmit">
            {{ submitting ? $t('weixinConversation.common.submitting') : submitted ? $t('weixinConversation.friends.processedShort') : $t('weixinConversation.friends.submit', { count: selectedCount }) }}
          </BaseButton>
        </form>
        <p v-if="!device?.online && !loadingDevice" class="mb-0 mt-2 text-sm text-muted">{{ $t('weixinConversation.friends.devicePrompt') }}</p>
        <p v-if="submitError" class="mb-0 mt-2 text-sm text-danger-700" role="alert">{{ submitError }}</p>
      </BaseCard>
      <BaseCard v-else-if="draft">
        <p class="m-0 text-sm text-muted">{{ $t('weixinConversation.friends.noEligible') }}</p>
      </BaseCard>
    </div>

    <BaseCard v-if="view === 'history' && !detailId">
      <h2 ref="historyHeading" tabindex="-1" class="m-0 text-base font-semibold text-default">{{ $t('weixinConversation.friends.tabHistory') }}</h2>
      <p v-if="historyLoading && !history.length" class="text-sm text-muted" role="status">{{ $t('weixinConversation.friends.historyLoading') }}</p>
      <p v-else-if="!historyError && !history.length" class="text-sm text-muted">{{ $t('weixinConversation.friends.historyEmpty') }}</p>
      <ul v-if="history.length" class="m-0 mt-3 list-none divide-y divide-default p-0">
        <li v-for="item in history" :key="item.id" class="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
          <div class="min-w-0">
            <h3 class="m-0 break-all text-sm font-semibold text-default">{{ item.filename }}</h3>
            <p class="m-0 mt-1 text-muted">{{ formatBeijing(item.created_at) }} · {{ $t('weixinConversation.friends.entriesCount', { count: item.total }) }} · {{ countLine(item) }}</p>
          </div>
          <BaseButton type="button" intent="secondary" :aria-label="$t('weixinConversation.friends.viewAria', { name: item.filename })"
            @click="openBatch(item.id)">{{ $t('weixinConversation.friends.viewDetail') }}</BaseButton>
        </li>
      </ul>
      <p v-if="historyError" class="text-sm text-danger-700" role="alert">{{ historyError }}</p>
      <BaseButton v-if="historyError" type="button" intent="secondary" :disabled="historyLoading" @click="loadHistory()">{{ $t('weixinConversation.friends.reload') }}</BaseButton>
      <BaseButton v-else-if="hasMore" type="button" intent="secondary" :disabled="historyLoading" @click="loadHistory(true)">{{ $t('weixinConversation.common.loadMore') }}</BaseButton>
    </BaseCard>

    <BaseCard v-if="view === 'history' && detailId" class="min-w-0">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="min-w-0">
          <h2 ref="detailHeading" tabindex="-1" class="m-0 break-all text-base font-semibold text-default">{{ detail?.filename || $t('weixinConversation.friends.detailTitle') }}</h2>
          <p v-if="detail" class="m-0 mt-1 text-sm text-muted">{{ formatBeijing(detail.created_at) }} · {{ $t('weixinConversation.friends.entriesCount', { count: detail.total }) }} · {{ detail.state === 'running' ? $t('weixinConversation.friends.stateRunning') : $t('weixinConversation.friends.stateDone') }} · {{ $t('weixinConversation.common.beijingTime') }}</p>
        </div>
        <BaseButton type="button" intent="secondary" @click="backToHistory">{{ $t('weixinConversation.friends.back') }}</BaseButton>
      </div>
      <p v-if="detailLoading && !detail" class="text-sm text-muted" role="status">{{ $t('weixinConversation.friends.detailLoading') }}</p>
      <div v-if="detailError" class="flex flex-wrap items-center gap-2">
        <p class="text-sm text-danger-700" role="alert">{{ detailError }}</p>
        <BaseButton type="button" intent="secondary" @click="refreshDetail">{{ $t('weixinConversation.friends.reload') }}</BaseButton>
      </div>
      <template v-if="detail">
        <div class="my-3 flex flex-wrap items-center justify-between gap-2">
          <p class="m-0 text-sm text-muted" aria-live="polite">{{ countLine(detail) }}</p>
          <label class="flex items-center gap-2 text-sm text-muted">{{ $t('weixinConversation.friends.statusFilterLabel') }}
            <BaseSelect v-model="filter" class="w-36" size="sm">
              <option value="">{{ $t('weixinConversation.friends.allStatuses') }}</option>
              <option v-for="(label, status) in statusLabels" :key="status" :value="status">{{ label }}</option>
            </BaseSelect>
          </label>
        </div>
        <BaseTable :columns="resultColumns" :data="filteredResults">
          <template #name="{ row }"><span class="break-all">{{ row.name || '—' }}</span></template>
          <template #identifier="{ row }"><span class="break-all">{{ row.identifier || '—' }}</span></template>
          <template #status="{ row }">
            <BaseBadge size="sm" :intent="badgeIntent(row.status)">{{ statusLabels[row.status as FriendStatus] }}</BaseBadge>
            <p v-if="row.reason" class="m-0 mt-1 text-xs text-muted">{{ reasonText(row.status, row.reason) }}</p>
          </template>
          <template #submitted_at="{ row }">{{ row.submitted_at ? formatBeijing(row.submitted_at, true) : '—' }}</template>
          <template #empty>{{ $t('weixinConversation.friends.emptyForStatus') }}</template>
        </BaseTable>
      </template>
    </BaseCard>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  getFriendBatch, listFriendBatches, previewFriends, startFriendBatch, type FriendBatch, type FriendBatchSummary,
  type FriendPreview, type FriendStatus,
} from '@/api/weixinAgent'
import type { LocalToolDevice } from '@/api/localTools'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import { generateUuid } from '@/utils/uuid'
import { formatBeijing } from './beijingTime'

const { t } = useI18n()
const props = defineProps<{ device?: LocalToolDevice; loadingDevice: boolean }>()
const statusLabels = computed<Record<FriendStatus, string>>(() => ({
  request_sent: t('weixinConversation.friends.status.request_sent'),
  unknown: t('weixinConversation.friends.status.unknown'),
  failed: t('weixinConversation.friends.status.failed'),
  friend_added: t('weixinConversation.friends.status.friend_added'),
  already_requested: t('weixinConversation.friends.status.already_requested'),
  already_friend: t('weixinConversation.friends.status.already_friend'),
  skipped: t('weixinConversation.friends.status.skipped'),
  queued: t('weixinConversation.friends.status.queued'),
  running: t('weixinConversation.friends.status.running'),
}))
const knownReasonCodes = new Set([
  'DUPLICATE', 'MISSING_IDENTIFIER', 'INVALID_IDENTIFIER', 'INVALID_VERIFICATION', 'PREVIOUS_REQUEST',
  'PREVIOUS_FRIEND', 'PREVIOUS_UNKNOWN', 'REQUEST_IN_PROGRESS', 'NOT_SELECTED', 'TARGET_NOT_FOUND',
  'NOT_LOGGED_IN', 'WEIXIN_NOT_FOUND', 'DESKTOP_NOT_INTERACTIVE', 'RESULT_TIMEOUT', 'CONFIG_MISSING',
  'LOCAL_DEVICE_PLUGIN_CHANGED', 'WEIXIN_HOST_SERVICES_UNAVAILABLE',
])
function reasonLabel(code: string) {
  return knownReasonCodes.has(code) ? t(`weixinConversation.friends.reason.${code}`) : t('weixinConversation.friends.notEligible')
}
function reasonText(status: FriendStatus, code: string) {
  return status === 'unknown'
    ? t('weixinConversation.friends.reasonUnknownDetail')
    : knownReasonCodes.has(code) ? t(`weixinConversation.friends.reason.${code}`) : t('weixinConversation.friends.reasonFallback')
}
function badgeIntent(status: FriendStatus) {
  if (status === 'request_sent' || status === 'friend_added') return 'success'
  if (status === 'unknown') return 'warning'
  if (status === 'failed') return 'danger'
  if (status === 'queued' || status === 'running') return 'info'
  return 'neutral'
}
function countLine(item: FriendBatchSummary) {
  return t('weixinConversation.friends.countLine', {
    sent: item.counts.request_sent || 0,
    unknown: item.counts.unknown || 0,
    failed: item.counts.failed || 0,
  })
}
const previewColumns = computed(() => [
  { key: 'selected', label: t('weixinConversation.friends.col.submitted'), width: '64px' },
  { key: 'name', label: t('weixinConversation.friends.col.contact') },
  { key: 'identifier', label: t('weixinConversation.friends.col.identifier') },
])
const resultColumns = computed(() => [
  { key: 'name', label: t('weixinConversation.friends.col.contact') },
  { key: 'identifier', label: t('weixinConversation.friends.col.identifier') },
  { key: 'status', label: t('weixinConversation.friends.col.result') },
  { key: 'submitted_at', label: t('weixinConversation.friends.col.time') },
])

const view = ref<'import' | 'history'>('import')
const fileInput = ref<HTMLInputElement>()
const draft = ref<FriendPreview>()
const verifyMessage = ref('')
const uploading = ref(false)
const uploadError = ref('')
const submitting = ref(false)
const submitted = ref(false)
const submitError = ref('')
let lastRequest: { key: string; id: string } | undefined
const eligible = computed(() => draft.value?.contacts.filter(row => !row.exclusion) || [])
const excludedCount = computed(() => (draft.value?.contacts.length || 0) - eligible.value.length)
const selectedCount = computed(() => eligible.value.filter(row => row.selected).length)
const exclusions = computed(() => {
  const counts = new Map<string, number>()
  for (const row of draft.value?.contacts || []) {
    if (row.exclusion) counts.set(row.exclusion, (counts.get(row.exclusion) || 0) + 1)
  }
  return [...counts].map(([reason, count]) =>
    t('weixinConversation.friends.exclusionEntry', { label: reasonLabel(reason), count }))
})
const canSubmit = computed(() => Boolean(props.device?.online && !props.loadingDevice &&
  !uploading.value && !submitting.value && !submitted.value && selectedCount.value))

async function uploadFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || uploading.value || submitting.value) return
  uploading.value = true
  uploadError.value = submitError.value = ''
  draft.value = undefined
  verifyMessage.value = ''
  submitted.value = false
  lastRequest = undefined
  try {
    const preview = await previewFriends(file)
    draft.value = { ...preview, contacts: preview.contacts.map(row => ({ ...row, selected: !row.exclusion })) }
  } catch (error) { uploadError.value = (error as Error).message }
  finally { uploading.value = false }
}
async function submit() {
  if (!canSubmit.value || !props.device || !draft.value) return
  submitting.value = true
  submitError.value = ''
  try {
    const payload = {
      device_id: props.device.device_id, filename: draft.value.filename, verify_message: verifyMessage.value.trim(),
      contacts: draft.value.contacts.map(({ name, identifier, verify_message, selected }) =>
        ({ name, identifier, verify_message, selected })),
    }
    const key = JSON.stringify(payload)
    if (lastRequest?.key !== key) lastRequest = { key, id: generateUuid() }
    const result = await startFriendBatch({ request_id: lastRequest.id, ...payload })
    submitted.value = true
    await openBatch(result.id, result)
  } catch (error) { submitError.value = (error as Error).message }
  finally { submitting.value = false }
}

const history = ref<FriendBatchSummary[]>([])
const historyLoading = ref(false)
const historyError = ref('')
const hasMore = ref(false)
const detailId = ref('')
const detail = ref<FriendBatch>()
const detailError = ref('')
const detailLoading = ref(false)
const detailHeading = ref<HTMLElement>()
const historyHeading = ref<HTMLElement>()
const filter = ref('')
const filteredResults = computed(() => (detail.value?.contacts || []).filter(row => !filter.value || row.status === filter.value))
let poll: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
function stopPolling() { poll?.abort(); clearTimeout(timer); detailLoading.value = false }
async function refreshDetail() {
  stopPolling()
  if (!detailId.value) return
  const current = new AbortController()
  poll = current
  detailError.value = ''
  detailLoading.value = true
  try {
    const result = await getFriendBatch(detailId.value, current.signal)
    if (current.signal.aborted) return
    detail.value = result
    if (result.state === 'running') timer = setTimeout(refreshDetail, 1500)
  } catch (error) {
    if (!current.signal.aborted) detailError.value = (error as Error).message
  } finally { if (!current.signal.aborted) detailLoading.value = false }
}
async function loadHistory(append = false) {
  if (historyLoading.value) return
  historyLoading.value = true
  historyError.value = ''
  try {
    const result = await listFriendBatches(append ? history.value.length : 0)
    history.value = append ? [...history.value, ...result.batches] : result.batches
    hasMore.value = result.has_more
  } catch (error) { historyError.value = (error as Error).message }
  finally { historyLoading.value = false }
}
function showHistory() {
  view.value = 'history'
  if (!detailId.value) void loadHistory()
}
async function openBatch(id: string, initial?: FriendBatch) {
  stopPolling()
  view.value = 'history'
  detailId.value = id
  detail.value = initial
  detailError.value = filter.value = ''
  if (!initial || initial.state === 'running') void refreshDetail()
  await nextTick()
  detailHeading.value?.focus()
}
async function backToHistory() {
  stopPolling()
  detailId.value = ''
  void loadHistory()
  await nextTick()
  historyHeading.value?.focus()
}
onScopeDispose(stopPolling)
</script>
