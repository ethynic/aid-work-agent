<template>
  <div class="h-screen flex flex-col bg-canvas">
    <AppHeader :title="$t('weixinConversation.app.title')" :is-logged-in="isLoggedIn" :user="admin" @toggle-sidebar="toggleSidebar?.()" @logout="logout" />
    <main class="flex-1 min-h-0 overflow-y-auto px-4 py-6 sm:px-6">
      <div class="mx-auto max-w-6xl space-y-4">
        <div class="flex flex-wrap items-center justify-between gap-3 border-b border-default">
          <nav :aria-label="$t('weixinConversation.app.navAria')" class="flex flex-wrap gap-3">
            <BaseButton v-for="item in workspaces" :key="item.id" type="button" intent="ghost"
              class="-mb-px rounded-none border-b-2"
              :class="workspace === item.id ? 'border-primary-700 text-primary-700 font-semibold' : 'border-transparent'"
              :aria-pressed="workspace === item.id" :aria-controls="`weixin-workspace-${item.id}`"
              @click="showWorkspace(item.id)">{{ item.label }}</BaseButton>
            <RouterLink class="inline-flex items-center px-3 py-2 text-sm font-medium text-primary-700 hover:underline"
              :to="{ name: 'tenant-weixin-agent-push', params: { tenant_id: tenantId } }">{{ $t('weixinMarketing.list.workspaceTitle') }}</RouterLink>
          </nav>
          <div class="flex flex-wrap items-center gap-3 text-sm">
            <span class="text-muted" role="status">{{ deviceStatus }}</span>
            <RouterLink class="text-primary-700 underline" :to="{ name: 'tenant-local-tools', params: { tenant_id: tenantId } }">{{ $t('weixinConversation.app.manageDevices') }}</RouterLink>
            <BaseButton type="button" intent="ghost" :disabled="loadingDevice" @click="refreshDevice">{{ $t('common.button.refresh') }}</BaseButton>
          </div>
        </div>

        <div v-show="workspace === 'groups'" id="weixin-workspace-groups" class="grid items-start gap-4 md:grid-cols-[minmax(14rem,17rem)_minmax(0,1fr)]">
          <BaseCard>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="m-0 text-base font-semibold text-default">{{ $t('weixinConversation.groups.title') }}</h2>
              <BaseButton type="button" intent="secondary" @click="editGroup()">{{ $t('weixinConversation.groups.add') }}</BaseButton>
            </div>
            <p v-if="groupsError" class="mt-3 text-sm text-danger-700" role="alert">{{ groupsError }}</p>
            <p v-else-if="!groupsReady" class="mt-3 text-sm text-muted">{{ $t('weixinConversation.groups.loading') }}</p>
            <p v-else-if="!activeGroups.length" class="mt-3 text-sm text-muted">{{ $t('weixinConversation.groups.emptyHint') }}</p>
            <template v-else>
              <label class="mt-4 flex items-center gap-2 text-sm text-muted">
                <input type="checkbox" :checked="allSelected" :indeterminate="selected.length > 0 && !allSelected" @change="toggleAll">
                {{ $t('weixinConversation.groups.selectAll', { count: selected.length }) }}
              </label>
              <ul class="m-0 mt-2 list-none divide-y divide-default p-0">
                <li v-for="group in activeGroups" :key="group.id" class="flex flex-wrap items-center gap-x-2 py-2">
                  <label class="flex min-w-0 flex-1 items-start gap-2 text-sm text-default">
                    <input v-model="selected" class="mt-1 shrink-0" type="checkbox" :value="group.id">
                    <span class="break-all">{{ group.name }}</span>
                  </label>
                  <BaseButton type="button" intent="ghost" :aria-label="$t('weixinConversation.groups.editAria', { name: group.name })" @click="editGroup(group)">{{ $t('common.button.edit') }}</BaseButton>
                  <BaseButton type="button" intent="danger-ghost" :aria-label="$t('weixinConversation.groups.removeAria', { name: group.name })" @click="confirmRemove(group)">{{ $t('weixinConversation.groups.remove') }}</BaseButton>
                </li>
              </ul>
            </template>
          </BaseCard>

          <div class="min-w-0 space-y-4">
            <nav :aria-label="$t('weixinConversation.app.actionsAria')" class="flex flex-wrap gap-2">
              <BaseButton v-for="item in tabs" :key="item.id" type="button" :intent="tab === item.id ? 'primary' : 'secondary'"
                :aria-pressed="tab === item.id" @click="changeTab(item.id)">{{ item.label }}</BaseButton>
            </nav>

            <BaseCard v-if="tab === 'generate'">
              <form class="space-y-4" @submit.prevent="generate">
                <h2 class="m-0 text-lg font-semibold text-default">{{ $t('weixinConversation.generate.title') }}</h2>
                <fieldset class="space-y-2">
                  <legend class="text-sm font-medium text-default">{{ $t('weixinConversation.generate.rangeLegend') }}</legend>
                  <div class="flex flex-wrap gap-2">
                    <BaseButton v-for="item in rangeOptions" :key="item.id" type="button" :intent="preset === item.id ? 'primary' : 'secondary'"
                      :aria-pressed="preset === item.id" @click="choosePreset(item.id)">{{ item.label }}</BaseButton>
                  </div>
                </fieldset>
                <div v-if="preset === 'custom'" class="grid gap-3 sm:grid-cols-2">
                  <label for="weixin-start" class="space-y-1 text-sm text-default">
                    <span>{{ $t('weixinConversation.generate.start') }}</span>
                    <BaseInput id="weixin-start" v-model="customStart" type="datetime-local" required />
                  </label>
                  <label for="weixin-end" class="space-y-1 text-sm text-default">
                    <span>{{ $t('weixinConversation.generate.end') }}</span>
                    <BaseInput id="weixin-end" v-model="customEnd" type="datetime-local" required />
                  </label>
                </div>
                <div class="space-y-1 rounded-lg border border-default px-3 py-2 text-sm text-muted">
                  <p class="m-0">{{ $t('weixinConversation.generate.status', { range: rangeLabel }) }}</p>
                  <p class="m-0">{{ $t('weixinConversation.generate.deviceLine', { device: device?.name || (device ? $t('weixinConversation.device.selectedDevice') : $t('weixinConversation.device.noDevice')), count: selected.length }) }}</p>
                </div>
                <p class="m-0 text-sm text-muted">{{ $t('weixinConversation.generate.hint') }}</p>
                <div class="flex flex-wrap items-center gap-3">
                  <BaseButton size="md" type="submit" :disabled="!canGenerate">{{ submitting ? $t('weixinConversation.common.submitting') : $t('weixinConversation.generate.submit') }}</BaseButton>
                  <RouterLink v-if="showDailyLink" class="text-sm text-primary-700 underline" :to="{ query: { mode: 'daily' } }">{{ $t('weixinConversation.generate.dailyLink') }}</RouterLink>
                </div>
                <p v-if="submitError" class="m-0 text-sm text-danger-700" role="alert">{{ submitError }}</p>
              </form>
            </BaseCard>

            <WeixinSchedules v-else-if="tab === 'schedule'" :groups="activeGroups" :device="device" />
            <BaseCard v-else-if="!batchId">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <h2 id="weixin-history-title" tabindex="-1" class="m-0 text-lg font-semibold text-default">{{ $t('weixinConversation.history.title') }}</h2>
                <label class="flex items-center gap-2 text-sm text-muted">
                  {{ $t('weixinConversation.history.filterLabel') }}
                  <BaseSelect v-model="historyGroup" class="max-w-56" :aria-label="$t('weixinConversation.history.filterLabel')">
                    <option value="">{{ $t('weixinConversation.history.allGroups') }}</option>
                    <option v-for="group in groups" :key="group.id" :value="group.id">{{ group.name }}{{ group.deleted_at ? $t('weixinConversation.history.removedSuffix') : '' }}</option>
                  </BaseSelect>
                </label>
              </div>
              <p v-if="historyError" class="my-3 text-sm text-danger-700" role="alert">{{ historyError }}</p>
              <p v-else-if="historyLoading && !history.length" class="my-3 text-sm text-muted">{{ $t('weixinConversation.history.loading') }}</p>
              <p v-else-if="!history.length" class="my-3 text-sm text-muted">{{ $t('weixinConversation.history.empty') }}</p>
              <ul v-if="history.length" class="m-0 mt-2 list-none divide-y divide-default p-0">
                <li v-for="item in history" :key="item.id">
                  <button type="button" class="flex w-full flex-wrap items-center justify-between gap-2 rounded-lg px-2 py-3 text-left text-sm text-default hover:bg-surface-hover"
                    :id="`weixin-history-${item.id}`" :aria-current="item.id === historySelection ? 'true' : undefined" @click="openHistory(item)">
                    <span class="min-w-0">
                      <strong class="block break-words">{{ item.title || (item.retry_batch_id ? $t('weixinConversation.history.singleGroupRetry') : $t('weixinConversation.history.manual')) }}</strong>
                      <span class="text-muted">{{ formatBeijing(item.created_at, true) }} · {{ item.source === 'schedule' ? $t('weixinConversation.history.sourceSchedule') : $t('weixinConversation.history.sourceManual') }}</span>
                    </span>
                    <span class="text-muted">{{ $t('weixinConversation.common.groupCount', { count: item.groups.length }) }} · {{ batchLabel(item.state) }}</span>
                  </button>
                </li>
              </ul>
              <BaseButton v-if="hasMore" type="button" intent="secondary" :disabled="historyLoading" @click="refreshHistory(true)">{{ $t('weixinConversation.common.loadMore') }}</BaseButton>
            </BaseCard>

            <BaseCard v-if="batchId" aria-labelledby="weixin-batch-title">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <h2 ref="batchHeading" id="weixin-batch-title" tabindex="-1" class="m-0 break-words text-lg font-semibold text-default">{{ batch?.title || $t('weixinConversation.batch.currentExecution') }}</h2>
                <BaseButton v-if="tab === 'history'" type="button" intent="secondary" @click="backToHistory">{{ $t('weixinConversation.history.back') }}</BaseButton>
              </div>
              <div v-if="batchError" class="mt-3 flex flex-wrap items-center gap-2">
                <p class="m-0 text-sm text-danger-700" role="alert">{{ batchError }}</p>
                <BaseButton type="button" intent="secondary" @click="refreshBatch">{{ $t('weixinConversation.common.retryView') }}</BaseButton>
              </div>
              <p v-else-if="!batch" class="mt-3 text-sm text-muted" role="status">{{ $t('weixinConversation.batch.loading') }}</p>
              <template v-if="batch">
                <p class="mt-1 text-sm text-muted">{{ $t('weixinConversation.batch.timeRange', { start: formatBeijing(batch.start_at), end: formatBeijing(batch.end_at) }) }}</p>
                <p class="text-sm text-muted" role="status">
                  {{ batchLabel(batch.state) }} · {{ $t('weixinConversation.common.groupCount', { count: batch.groups.length }) }}
                  <span v-if="batch.notification_status"> · {{ notificationLabels[batch.notification_status] }}</span>
                </p>
                <ul class="m-0 list-none space-y-3 p-0">
                  <li v-for="group in batch.groups" :key="group.group_id" class="min-w-0 rounded-lg border border-default">
                    <header class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-t-lg bg-canvas px-3 py-2.5">
                      <div class="flex min-w-0 items-start gap-2">
                        <BaseBadge intent="info" size="sm" class="shrink-0">{{ $t('weixinConversation.common.wechatGroup') }}</BaseBadge>
                        <h3 class="m-0 min-w-0 break-all text-sm font-medium text-default">{{ group.name }}</h3>
                      </div>
                      <span class="text-xs text-muted">{{ groupLabel(group) }}</span>
                    </header>
                    <div v-if="group.summary || group.message_count !== undefined || canRetry(group)" class="min-w-0 space-y-2 border-t border-default p-3">
                      <WeixinSummaryMarkdown v-if="group.summary" :source="group.summary" />
                      <p v-if="group.message_count !== undefined" class="m-0 text-sm text-muted">
                        {{ group.message_count ? $t('weixinConversation.batch.messagesUsed', { count: group.message_count }) : $t('weixinConversation.batch.noMessages') }}
                        {{ group.partial ? $t('weixinConversation.batch.partialSuffix') : '' }}
                      </p>
                      <div v-if="canRetry(group)" class="flex flex-wrap items-center gap-2">
                        <div class="min-w-0 space-y-1">
                          <p class="m-0 text-sm text-danger-700">{{ reason(group.error_code) }}</p>
                          <p class="m-0 text-sm text-muted">{{ $t('weixinConversation.batch.retryHint') }}</p>
                        </div>
                        <BaseButton type="button" intent="secondary" :disabled="Boolean(retrying)" @click="retry(group)">
                          {{ retrying === group.group_id ? $t('weixinConversation.batch.retrySubmitting') : $t('weixinConversation.batch.retryThisGroup') }}
                        </BaseButton>
                      </div>
                    </div>
                  </li>
                </ul>
                <p v-if="retryError" class="mt-3 text-sm text-danger-700" role="alert">{{ retryError }}</p>
                <RouterLink v-if="batch.retry_batch_id" class="mt-3 inline-block text-sm text-primary-700 underline"
                  :to="{ query: { tab: 'history', batch: batch.retry_batch_id } }">{{ $t('weixinConversation.batch.viewOriginal') }}</RouterLink>
              </template>
            </BaseCard>
          </div>
        </div>
        <WeixinFriendRequests v-if="friendsVisited" v-show="workspace === 'friends'" id="weixin-workspace-friends"
          :device="device" :loading-device="loadingDevice" />
      </div>
    </main>

    <BaseModal v-model="groupDialog" :title="removing ? $t('weixinConversation.modal.removeTitle') : editing ? $t('weixinConversation.modal.editTitle') : $t('weixinConversation.modal.addTitle')" size="sm" accessible :show-fullscreen="false">
      <form class="space-y-3" @submit.prevent="saveGroupDialog">
        <p v-if="removing" class="break-words text-sm text-default">{{ $t('weixinConversation.modal.removeBody', { name: removing.name }) }}</p>
        <label v-else for="weixin-group-config" class="block space-y-1 text-sm text-default">
          <span>{{ $t('weixinConversation.common.groupName') }}</span>
          <BaseInput id="weixin-group-config" v-model="draftName" required maxlength="128" :placeholder="$t('weixinConversation.modal.namePlaceholder')" />
        </label>
        <p v-if="groupDialogError" class="text-sm text-danger-700" role="alert">{{ groupDialogError }}</p>
        <div class="flex justify-end gap-2">
          <BaseButton type="button" intent="secondary" @click="groupDialog = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton type="submit" :intent="removing ? 'danger' : 'primary'" :disabled="savingGroup || (!removing && !draftName.trim())">
            {{ removing ? $t('weixinConversation.modal.confirmRemove') : $t('common.button.save') }}
          </BaseButton>
        </div>
      </form>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, nextTick, onScopeDispose, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { listDevices, type LocalToolDevice } from '@/api/localTools'
import {
  getBatch, listBatches, listGroups, presets, removeGroup, retryGroup, saveGroup, startBatch, WeixinAgentError,
  type Batch, type Group, type GroupResult, type HistoryBatch, type Preset,
} from '@/api/weixinAgent'
import AppHeader from '@/components/AppHeader.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import WeixinFriendRequests from './WeixinFriendRequests.vue'
import WeixinSchedules from './WeixinSchedules.vue'
import WeixinSummaryMarkdown from './WeixinSummaryMarkdown.vue'
import { formatBeijing } from './beijingTime'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const tenantId = computed(() => String(route.params.tenant_id ?? ''))
const toggleSidebar = inject<() => void>('toggleSidebar')
const { admin, isLoggedIn, logout } = useTenantAuth()
const workspaces = computed(() => [
  { id: 'groups', label: t('weixinConversation.app.workspaceGroups') },
  { id: 'friends', label: t('weixinConversation.app.workspaceFriends') },
] as const)
type Workspace = typeof workspaces.value[number]['id']
const workspace = ref<Workspace>('groups')
const friendsVisited = ref(false)
function showWorkspace(id: Workspace) {
  if (id === 'friends') friendsVisited.value = true
  workspace.value = id
}
const tabs = computed(() => [
  { id: 'generate', label: t('weixinConversation.tabs.generate') },
  { id: 'schedule', label: t('weixinConversation.tabs.schedule') },
  { id: 'history', label: t('weixinConversation.tabs.history') },
] as const)
type Tab = typeof tabs.value[number]['id']
const tab = computed<Tab>(() => route.query.tab === 'schedule' ? 'schedule' : route.query.tab === 'history' ? 'history' : 'generate')
const batchId = computed(() => typeof route.query.batch === 'string' ? route.query.batch : '')
watch([tab, batchId], () => { workspace.value = 'groups' })
function changeTab(id: Tab) {
  if (id !== tab.value) void router.push({ query: { tab: id, ...(id === 'history' && batchId.value ? { batch: batchId.value } : {}) } })
}
function openBatch(id: string, selectedTab: Tab) {
  return router.push({ query: { tab: selectedTab, batch: id } })
}
const groups = ref<Group[]>([])
const activeGroups = computed(() => groups.value.filter(group => !group.deleted_at))
const groupsError = ref('')
const groupsReady = ref(false)
const selected = ref<string[]>([])
const allSelected = computed(() => !!activeGroups.value.length && selected.value.length === activeGroups.value.length)
const toggleAll = () => { selected.value = allSelected.value ? [] : activeGroups.value.map(group => group.id) }
const groupDialog = ref(false)
const groupDialogError = ref('')
const editing = ref<Group>()
const removing = ref<Group>()
const draftName = ref('')
const savingGroup = ref(false)
function editGroup(group?: Group) {
  removing.value = undefined
  editing.value = group
  draftName.value = group?.name ?? ''
  groupDialogError.value = ''
  groupDialog.value = true
}
function confirmRemove(group: Group) {
  editGroup()
  removing.value = group
}
async function loadGroups() {
  groupsError.value = ''
  try {
    groups.value = await listGroups()
    const current = new Set(activeGroups.value.map(group => group.id))
    selected.value = selected.value.filter(id => current.has(id))
  } catch (error) { groupsError.value = (error as Error).message }
  finally { groupsReady.value = true }
}
async function saveGroupDialog() {
  if (savingGroup.value) return
  savingGroup.value = true
  groupDialogError.value = ''
  try {
    if (removing.value) await removeGroup(removing.value.id)
    else {
      const group = await saveGroup(draftName.value, editing.value?.id)
      if (!editing.value) selected.value = [...selected.value, group.id]
    }
    groupDialog.value = false
    await loadGroups()
  } catch (error) { groupDialogError.value = (error as Error).message }
  finally { savingGroup.value = false }
}

const device = ref<LocalToolDevice>()
const deviceError = ref('')
const loadingDevice = ref(false)
let deviceRequest = 0
async function refreshDevice() {
  const request = ++deviceRequest
  loadingDevice.value = true
  deviceError.value = ''
  try {
    const items = await listDevices()
    if (request === deviceRequest) device.value = items.find(item => item.selected && item.status === 'active')
  } catch (error) {
    if (request === deviceRequest) {
      device.value = undefined
      deviceError.value = (error as Error).message
    }
  } finally { if (request === deviceRequest) loadingDevice.value = false }
}
const deviceStatus = computed(() => loadingDevice.value ? t('weixinConversation.device.checking') : deviceError.value ||
  (device.value ? t('weixinConversation.device.statusWith', {
    name: device.value.name || t('weixinConversation.device.selectedDevice'),
    state: device.value.online ? t('weixinConversation.device.online') : t('weixinConversation.device.offlinePending'),
  }) : t('weixinConversation.device.prompt')))

// 时间范围选项 label 走 locale 展示层映射（api presets 仅提供 id）
const rangeOptions = computed<ReadonlyArray<{ id: Preset | 'custom'; label: string }>>(() => [
  ...presets.map(id => ({ id, label: t(`weixinConversation.preset.${id}`) })),
  { id: 'custom', label: t('weixinConversation.generate.custom') },
])
const preset = ref<Preset | 'custom'>('today')
const customStart = ref('')
const customEnd = ref('')
const now = ref(Date.now())
const interval = setInterval(() => { now.value = Date.now() }, 15_000)
function choosePreset(value: Preset | 'custom') {
  now.value = Date.now()
  preset.value = value
}
const day = 86_400_000
const offset = 8 * 3_600_000
const bounds = computed(() => {
  if (preset.value === 'custom') return [Date.parse(customStart.value + '+08:00'), Date.parse(customEnd.value + '+08:00')]
  const start = preset.value === 'today' ? Math.floor((now.value + offset) / day) * day - offset
    : now.value - ({ '24h': 1, '3d': 3, '7d': 7 }[preset.value]) * day
  return [start, now.value]
})
const boundsValid = computed(() => bounds.value[0] < bounds.value[1] &&
  (preset.value !== 'custom' || (bounds.value[0] >= now.value - 7 * day && bounds.value[1] <= now.value)))
const rangeLabel = computed(() => boundsValid.value
  ? t('weixinConversation.generate.rangeLabel', { start: formatBeijing(bounds.value[0]), end: formatBeijing(bounds.value[1]) })
  : t('weixinConversation.generate.rangeInvalid'))
const submitting = ref(false)
const submitError = ref('')
const showDailyLink = ref(false)
const canGenerate = computed(() => !!device.value && !loadingDevice.value && !!selected.value.length && boundsValid.value && !submitting.value)
async function generate() {
  if (!canGenerate.value || !device.value) return
  submitting.value = true
  submitError.value = ''
  showDailyLink.value = false
  try {
    const result = await startBatch({
      device_id: device.value.device_id, group_ids: [...selected.value], preset: preset.value,
      ...(preset.value === 'custom' ? { start_at: new Date(bounds.value[0]).toISOString(), end_at: new Date(bounds.value[1]).toISOString() } : {}),
    })
    await openBatch(result.id, 'generate')
  } catch (error) {
    showDailyLink.value = error instanceof WeixinAgentError && error.code === 'WEIXIN_RANGE_PLUGIN_UNAVAILABLE'
    submitError.value = (error as Error).message
  } finally { submitting.value = false }
}

const batch = ref<Batch>()
const batchError = ref('')
let poll: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
const activeStates = new Set(['queued', 'claimed', 'running', 'cancel_requested'])
function stopPolling() { poll?.abort(); clearTimeout(timer) }
async function refreshBatch() {
  stopPolling()
  if (!batchId.value) return
  const current = new AbortController()
  poll = current
  batchError.value = ''
  try {
    const result = await getBatch(batchId.value, current.signal)
    if (current.signal.aborted) return
    batch.value = result
    if (activeStates.has(result.state) || result.notification_status === 'queued') {
      timer = setTimeout(refreshBatch, activeStates.has(result.state) ? 1500 : 5000)
    } else if (tab.value === 'history' && history.value.some(item => item.id === result.id && item.state !== result.state)) {
      void refreshHistory()
    }
  } catch (error) {
    if (!current.signal.aborted) batchError.value = (error as Error).message
  }
}
const retrying = ref('')
const retryError = ref('')
const canRetry = (group: GroupResult) => !activeStates.has(group.state) && group.state !== 'succeeded'
async function retry(group: GroupResult) {
  if (retrying.value || !canRetry(group) || !batch.value) return
  retrying.value = group.group_id
  retryError.value = ''
  try {
    const result = await retryGroup(batch.value.id, group.group_id)
    await openBatch(result.id, tab.value)
    if (tab.value === 'history') void refreshHistory()
  } catch (error) { retryError.value = (error as Error).message }
  finally { retrying.value = '' }
}
function batchLabel(state: Batch['state']) {
  return t(`weixinConversation.batch.state.${state}`)
}
function groupLabel(group: GroupResult) {
  if (group.state === 'queued') return t('weixinConversation.batch.group.queued')
  if (activeStates.has(group.state)) return t('weixinConversation.batch.group.reading')
  if (group.state !== 'succeeded') return t('weixinConversation.batch.group.failed')
  return group.partial ? t('weixinConversation.batch.group.partialRead') : group.message_count ? t('weixinConversation.batch.group.saved') : t('weixinConversation.batch.group.noText')
}
const notificationLabels = computed<Record<NonNullable<Batch['notification_status']>, string>>(() => ({
  queued: t('weixinConversation.batch.notifyQueued'),
  sent: t('weixinConversation.batch.notifySent'),
  failed: t('weixinConversation.batch.notifyFailed'),
  skipped: t('weixinConversation.batch.notifySkipped'),
}))
const knownReasonCodes = new Set([
  'UI_CHANGED', 'TARGET_NOT_FOUND', 'TARGET_AMBIGUOUS', 'WEIXIN_NOT_FOUND', 'CONTENT_UNAVAILABLE',
  'SUMMARY_COVERAGE_UNAVAILABLE', 'SUMMARY_FAILED', 'DEVICE_NOT_SELECTED', 'DEVICE_OFFLINE',
  'WEIXIN_RANGE_PLUGIN_UNAVAILABLE', 'NO_CREDIT', 'RESULT_TIMEOUT', 'LOCAL_DEVICE_NOT_READY',
  'WEIXIN_HOST_SERVICES_UNAVAILABLE',
])
function reason(code?: string) {
  return code && knownReasonCodes.has(code)
    ? t(`weixinConversation.batch.reason.${code}`)
    : t('weixinConversation.batch.reason.fallback')
}

const history = ref<HistoryBatch[]>([])
const historySelection = ref('')
const batchHeading = ref<HTMLElement>()
function openHistory(item: HistoryBatch) {
  historySelection.value = item.id
  return 'legacy' in item ? router.push({ query: { run: item.id } }) : openBatch(item.id, 'history')
}
async function backToHistory() {
  if (!historySelection.value) historySelection.value = batchId.value
  await router.push({ query: { tab: 'history' } })
  await nextTick()
  const previous = document.getElementById(`weixin-history-${historySelection.value}`)
  const target = previous || document.getElementById('weixin-history-title')
  target?.focus()
}
const historyGroup = ref('')
const historyLoading = ref(false)
const historyError = ref('')
const hasMore = ref(false)
let historySeq = 0
async function refreshHistory(append = false) {
  const seq = ++historySeq
  historyLoading.value = true
  historyError.value = ''
  const offset = append ? history.value.length : 0
  try {
    const response = await listBatches(historyGroup.value, offset)
    if (seq !== historySeq) return
    history.value = append ? [...history.value, ...response.batches] : response.batches
    hasMore.value = response.has_more
  } catch (error) { if (seq === historySeq) historyError.value = (error as Error).message }
  finally { if (seq === historySeq) historyLoading.value = false }
}
watch([tab, historyGroup], () => {
  if (tab.value === 'history') {
    history.value = []
    void refreshHistory()
  }
}, { immediate: true })
watch(batchId, async (id) => {
  batch.value = undefined
  retryError.value = ''
  void refreshBatch()
  if (id && tab.value === 'history') {
    await nextTick()
    batchHeading.value?.focus()
  }
}, { immediate: true })
void loadGroups()
void refreshDevice()
onScopeDispose(() => { stopPolling(); clearInterval(interval); ++deviceRequest; ++historySeq })
</script>
