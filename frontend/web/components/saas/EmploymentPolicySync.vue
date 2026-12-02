<template>
  <div class="page-container bg-canvas">
    <AppHeader
      :title="displayTitle"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <div class="page-content p-6 space-y-6 overflow-y-auto">
      <!-- 数据源未开通空态（开通入口：portal 企业管理「数据源」页签） -->
      <div v-if="sourceNotFound" class="bg-warning-50 border border-warning-200 rounded-lg p-4 text-sm text-warning-800">
        <p class="font-medium mb-1">{{ $t('saasMisc.sync.sourceNotFoundTitle', { title: displayTitle }) }}</p>
        <p class="text-warning-700">{{ $t('saasMisc.sync.sourceNotFoundBody') }}</p>
      </div>

      <template v-else>
        <!-- ==================== 源设置 ==================== -->
        <div class="bg-surface rounded-lg border border-default p-5">
          <div class="flex items-center justify-between mb-3">
            <h2 class="text-base font-medium text-default">{{ $t('saasMisc.sync.settingsTitle') }}</h2>
            <div class="flex items-center gap-2">
              <BaseButton intent="ghost" size="sm" :disabled="sourceLoading" @click="loadSource">{{ $t('common.button.refresh') }}</BaseButton>
              <BaseButton
                size="sm"
                :disabled="sourceLoading || triggerLoading"
                @click="handleTrigger"
              >
                {{ triggerLoading ? $t('saasMisc.sync.submitting') : $t('saasMisc.sync.syncNow') }}
              </BaseButton>
            </div>
          </div>

          <div v-if="sourceLoading" class="text-center py-6 text-muted text-sm">{{ $t('common.state.loading') }}</div>
          <template v-else-if="source">
            <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label class="block text-xs font-medium text-muted mb-1">{{ $t('saasMisc.sync.syncMode') }}</label>
                <BaseSelect
                  :model-value="source.enabled ? 'auto' : 'manual'"
                  size="sm"
                  :disabled="savingSource"
                  class="max-w-44"
                  @update:model-value="onSyncModeChange"
                >
                  <option value="auto">{{ $t('saasMisc.sync.autoMode') }}</option>
                  <option value="manual">{{ $t('saasMisc.sync.manualMode') }}</option>
                </BaseSelect>
              </div>
              <div>
                <label class="block text-xs font-medium text-muted mb-1">{{ $t('saasMisc.sync.interval') }}</label>
                <BaseSelect
                  :model-value="intervalChoice"
                  size="sm"
                  :disabled="savingSource || !source.enabled"
                  class="max-w-40"
                  @update:model-value="onIntervalChange"
                >
                  <option v-if="!INTERVAL_OPTIONS.some((o) => o.value === intervalChoice)" :value="intervalChoice">
                    {{ $t('saasMisc.sync.everyNHours', { n: intervalChoice }) }}
                  </option>
                  <option v-for="opt in INTERVAL_OPTIONS" :key="opt.value" :value="opt.value">
                    {{ opt.label }}
                  </option>
                </BaseSelect>
                <p v-if="!source.enabled" class="text-xs text-muted mt-1">{{ $t('saasMisc.sync.manualNoSchedule') }}</p>
              </div>
              <div>
                <label class="block text-xs font-medium text-muted mb-1">{{ $t('saasMisc.sync.lastSync') }}</label>
                <p class="text-sm text-default">{{ formatTime(source.last_sync_at) || $t('saasMisc.sync.neverSynced') }}</p>
              </div>
            </div>

            <!-- 入库范围（六分类开关；sccy 单表全量无范围开关） -->
            <div v-if="hasScope" class="mt-4">
              <label class="block text-xs font-medium text-muted mb-2">{{ $t('saasMisc.employment.scopeLabel') }}</label>
              <div class="flex items-center gap-4 flex-wrap">
                <label
                  v-for="opt in SYNC_TABLE_OPTIONS"
                  :key="opt.id"
                  class="flex items-center gap-1.5 text-sm text-default"
                >
                  <input
                    type="checkbox"
                    class="accent-primary-600 w-4 h-4"
                    :checked="draftScope.has(opt.id)"
                    @change="toggleScope(opt.id)"
                  />
                  {{ opt.label }}
                </label>
                <BaseButton
                  size="sm"
                  intent="primary"
                  :disabled="savingSource || !scopeDirty"
                  @click="handleSaveScope"
                >
                  {{ savingSource ? $t('common.state.saving') : scopeDirty ? $t('saasMisc.employment.saveScope') : $t('saasMisc.sync.savedLabel') }}
                </BaseButton>
              </div>
              <p class="text-xs text-muted mt-1">{{ $t('saasMisc.employment.scopeHint') }}</p>
            </div>
            <div v-else class="mt-4 text-xs text-muted">{{ $t('saasMisc.employment.scopeAll') }}</div>

            <div
              v-if="source.last_error"
              class="mt-3 rounded-lg bg-danger-50 border border-danger-200 p-3 text-xs text-danger-800"
            >
              {{ $t('saasMisc.sync.lastError', { error: source.last_error }) }}
            </div>
            <p v-if="sourceSavedTip" class="mt-2 text-xs text-success-700">{{ sourceSavedTip }}</p>
            <p v-if="sourceError" class="mt-2 text-xs text-danger-600">{{ sourceError }}</p>
          </template>
        </div>

        <!-- ==================== 运行账本 ==================== -->
        <div class="bg-surface rounded-lg border border-default p-5">
          <div class="flex items-center justify-between mb-3">
            <h2 class="text-base font-medium text-default">{{ $t('saasMisc.sync.runsTitle') }}</h2>
            <BaseButton intent="ghost" size="sm" @click="loadRuns">{{ $t('common.button.refresh') }}</BaseButton>
          </div>
          <div v-if="runsLoading" class="text-center py-8 text-muted text-sm">{{ $t('common.state.loading') }}</div>
          <template v-else>
            <BaseTable :columns="runColumns" :data="runs" row-key="id" :on-row-click="toggleRunDetail">
              <template #status="{ row }">
                <BaseBadge :intent="runStatusIntent(row.status)">{{ runStatusLabel(row.status) }}</BaseBadge>
              </template>
              <template #trigger_type="{ row }">{{ triggerLabel(row.trigger_type) }}</template>
              <template #counts="{ row }">
                <span class="text-xs text-muted">
                  {{ $t('saasMisc.sync.countsLine', { added: row.new_count ?? 0, updated: row.updated_count ?? 0, skipped: row.skipped_count ?? 0, removed: row.deleted_count ?? 0, restored: row.restored_count ?? 0, failed: row.failed_count ?? 0 }) }}
                </span>
              </template>
              <template #usage="{ row }">
                <span class="text-xs text-muted">
                  {{ $t('saasMisc.sync.embedLine', { tokens: row.embedding_tokens ?? 0, credits: row.credits_charged ?? 0 }) }}
                </span>
              </template>
              <template #created_at="{ row }">{{ formatTime(row.created_at) }}</template>
              <template #expand="{ row }">
                <span class="text-primary-600 text-xs">{{ expandedRunId === row.id ? $t('saasMisc.sync.collapse') : $t('saasMisc.sync.expand') }}</span>
              </template>
            </BaseTable>
            <p v-if="runs.length === 0" class="text-center text-sm text-muted py-6">{{ $t('saasMisc.sync.runsEmpty') }}</p>

            <div v-if="expandedRunId" class="mt-3 rounded-lg border border-default bg-canvas p-3">
              <div v-if="itemsLoading" class="text-center py-4 text-muted text-sm">{{ $t('saasMisc.sync.loadingItems') }}</div>
              <template v-else>
                <p v-if="runItems.length === 0" class="text-center text-xs text-muted py-4">{{ $t('saasMisc.sync.itemsEmpty') }}</p>
                <div v-else class="max-h-72 overflow-y-auto">
                  <table class="w-full text-xs">
                    <thead>
                      <tr class="text-left text-muted border-b border-default">
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.item') }}</th>
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.action') }}</th>
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.status') }}</th>
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.tokens') }}</th>
                        <th class="py-1.5">{{ $t('saasMisc.sync.th.error') }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="item in runItems" :key="item.native_id" class="border-b border-default/60">
                        <td class="py-1.5 pr-3 text-default">{{ item.native_id }}</td>
                        <td class="py-1.5 pr-3">{{ actionLabel(item.action) }}</td>
                        <td class="py-1.5 pr-3">
                          <BaseBadge size="sm" :intent="itemStatusIntent(item.status)">{{ item.status || '-' }}</BaseBadge>
                        </td>
                        <td class="py-1.5 pr-3 text-muted">{{ item.embedding_tokens ?? 0 }}</td>
                        <td class="py-1.5 text-danger-700">{{ item.error_code || item.error_message || '-' }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </template>
            </div>
          </template>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import {
  getSource,
  patchSource,
  triggerSource,
  getRuns,
  getRun,
  SYNC_TABLE_OPTIONS,
  type SyncRun,
  type SyncRunItem,
  type SyncSource,
} from '@/api/employmentSync'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { getDisplayLocale } from '@/i18n'

const props = defineProps<{
  /** 后端模块路径（lyjy-employment / sccy-policy） */
  modulePath: string
  /** 页面标题（旧路由配置直传展示文本；B12-2 起路由层传 titleKey，渲染时随 locale 取词） */
  title?: string
  /** 页面标题 locale key（router/agentRoutes.ts 传入） */
  titleKey?: string
  /** 是否展示入库范围开关（lyjy 六分类 true；sccy 单表全量 false） */
  hasScope?: boolean
}>()

const toast = useToast()
const { t } = useI18n()

const displayTitle = computed(() => (props.titleKey ? t(props.titleKey) : props.title || ''))

const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() =>
  tenantAdmin.value
    ? {
        user_id: tenantAdmin.value.user_id,
        username: tenantAdmin.value.username,
        phone: tenantAdmin.value.phone,
      }
    : null,
)
const toggleSidebarFn = inject<() => void>('toggleSidebar')
function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}
async function handleLogout() {
  if (tenantLogout) await tenantLogout()
}

// ==================== 源设置 ====================

const INTERVAL_OPTIONS = computed(() => [
  { value: '1', label: t('saasMisc.sync.intervalOptions.hourly') },
  { value: '6', label: t('saasMisc.sync.intervalOptions.h6') },
  { value: '12', label: t('saasMisc.sync.intervalOptions.h12') },
  { value: '24', label: t('saasMisc.sync.intervalOptions.daily') },
  { value: '48', label: t('saasMisc.sync.intervalOptions.d2') },
  { value: '168', label: t('saasMisc.sync.intervalOptions.weekly') },
])

const sourceLoading = ref(false)
const sourceNotFound = ref(false)
const sourceError = ref('')
const sourceSavedTip = ref('')
const savingSource = ref(false)
const triggerLoading = ref(false)
const source = ref<SyncSource | null>(null)
const intervalChoice = ref('24')
// 入库范围草稿（勾选的源表集合；与 source.selected_ids/全选态对比判 dirty）
const draftScope = ref<Set<string>>(new Set(SYNC_TABLE_OPTIONS.map((o) => o.id)))

const ALL_SCOPE_IDS = SYNC_TABLE_OPTIONS.map((o) => o.id)
const scopeDirty = computed(() => {
  if (!source.value) return false
  const saved =
    source.value.selection_mode === 'all' ? new Set(ALL_SCOPE_IDS) : new Set(source.value.selected_ids)
  if (saved.size !== draftScope.value.size) return true
  return [...draftScope.value].some((id) => !saved.has(id))
})

function syncDraftFromSource() {
  if (!source.value) return
  draftScope.value = new Set(
    source.value.selection_mode === 'all'
      ? ALL_SCOPE_IDS
      : source.value.selected_ids,
  )
}

async function loadSource() {
  sourceLoading.value = true
  sourceError.value = ''
  try {
    const resp = await getSource(props.modulePath)
    source.value = resp.source
    intervalChoice.value = String(resp.source.sync_interval_hours)
    sourceNotFound.value = false
    syncDraftFromSource()
  } catch (e) {
    if ((e as Error & { status?: number }).status === 404) {
      sourceNotFound.value = true
    } else {
      sourceError.value = (e as Error).message
    }
  } finally {
    sourceLoading.value = false
  }
}

async function saveSourcePatch(patch: Parameters<typeof patchSource>[1], tip: string) {
  savingSource.value = true
  sourceError.value = ''
  sourceSavedTip.value = ''
  try {
    const resp = await patchSource(props.modulePath, patch)
    source.value = resp.source
    intervalChoice.value = String(resp.source.sync_interval_hours)
    syncDraftFromSource()
    sourceSavedTip.value = tip
    toast.success(tip)
  } catch (e) {
    sourceError.value = (e as Error).message
    toast.error((e as Error).message)
  } finally {
    savingSource.value = false
  }
}

// 同步方式切换：自动同步=按频率定时；仅手动同步=关闭调度，仅「立即同步」触发
async function onSyncModeChange(mode: string | number) {
  if (!source.value) return
  const wantAuto = String(mode) === 'auto'
  if (wantAuto === source.value.enabled) return
  await saveSourcePatch(
    { enabled: wantAuto },
    wantAuto ? t('saasMisc.sync.switchedAuto') : t('saasMisc.sync.switchedManual'),
  )
}

// 频率下拉变更即保存（保存失败时回显旧值）
async function onIntervalChange(value: string) {
  if (!source.value) return
  const previous = String(source.value.sync_interval_hours)
  const hours = parseInt(value, 10)
  if (!hours || hours === source.value.sync_interval_hours) return
  intervalChoice.value = value
  await saveSourcePatch({ sync_interval_hours: hours }, t('saasMisc.sync.intervalChanged', { n: hours }))
  if (sourceError.value) intervalChoice.value = previous
}

function toggleScope(tableId: string) {
  const next = new Set(draftScope.value)
  if (next.has(tableId)) {
    next.delete(tableId)
  } else {
    next.add(tableId)
  }
  draftScope.value = next
}

async function handleSaveScope() {
  if (savingSource.value) return
  if (!draftScope.value.size) {
    toast.error(t('saasMisc.employment.minOneCategory'))
    return
  }
  if (draftScope.value.size === ALL_SCOPE_IDS.length) {
    await saveSourcePatch({ selection_mode: 'all' }, t('saasMisc.employment.restoredAll'))
  } else {
    await saveSourcePatch(
      { selected_ids: [...draftScope.value] },
      t('saasMisc.employment.scopeSaved', { count: draftScope.value.size }),
    )
  }
}

async function handleTrigger() {
  if (triggerLoading.value) return
  triggerLoading.value = true
  try {
    const resp = await triggerSource(props.modulePath)
    if (resp.run.deduped) {
      toast.info(t('saasMisc.sync.queueDuplicated'))
    } else {
      toast.success(t('saasMisc.sync.queued'))
    }
    loadRuns()
  } catch (e) {
    toast.error((e as Error).message)
  } finally {
    triggerLoading.value = false
  }
}

// ==================== 运行账本 ====================

const runsLoading = ref(false)
const runs = ref<SyncRun[]>([])
const expandedRunId = ref<number | null>(null)
const itemsLoading = ref(false)
const runItems = ref<SyncRunItem[]>([])

const runColumns = computed<TableColumn[]>(() => [
  { key: 'id', label: 'ID' },
  { key: 'status', label: t('saasMisc.sync.col.status') },
  { key: 'trigger_type', label: t('saasMisc.sync.col.trigger') },
  { key: 'counts', label: t('saasMisc.employment.countsLabel') },
  { key: 'usage', label: t('saasMisc.sync.col.usage') },
  { key: 'created_at', label: t('saasMisc.sync.col.time') },
  { key: 'expand', label: '' },
])

async function loadRuns() {
  runsLoading.value = true
  try {
    const resp = await getRuns(props.modulePath, 20)
    runs.value = resp.runs
  } catch (e) {
    toast.error((e as Error).message)
  } finally {
    runsLoading.value = false
  }
}

function toggleRunDetail(row: Record<string, any>) {
  const runId = row.id as number
  if (expandedRunId.value === runId) {
    expandedRunId.value = null
    return
  }
  expandedRunId.value = runId
  itemsLoading.value = true
  getRun(props.modulePath, runId)
    .then((resp) => {
      runItems.value = resp.items
    })
    .catch((e: Error) => toast.error(e.message))
    .finally(() => {
      itemsLoading.value = false
    })
}

// ==================== 展示辅助 ====================

function runStatusLabel(status: string): string {
  const map: Record<string, string> = {
    queued: t('saasMisc.sync.runStatus.queued'),
    running: t('saasMisc.sync.runStatus.running'),
    success: t('saasMisc.sync.runStatus.success'),
    partial_failed: t('saasMisc.sync.runStatus.partialFailed'),
    failed: t('saasMisc.sync.runStatus.failed'),
    skipped_no_credit: t('saasMisc.sync.runStatus.noCredit'),
    interrupted: t('saasMisc.sync.runStatus.interrupted'),
  }
  return map[status] || status
}

function runStatusIntent(status: string): 'success' | 'danger' | 'warning' | 'info' | 'neutral' {
  if (status === 'success') return 'success'
  if (status === 'running' || status === 'queued') return 'info'
  if (status === 'partial_failed' || status === 'interrupted') return 'warning'
  return 'danger'
}

function itemStatusIntent(status: string | null): 'success' | 'danger' | 'warning' | 'info' | 'neutral' {
  if (status === 'success' || status === 'skipped') return 'success'
  if (status === 'running' || status === 'pending') return 'info'
  if (status === 'interrupted') return 'warning'
  return 'danger'
}

function triggerLabel(trigger: string): string {
  const map: Record<string, string> = {
    manual: t('saasMisc.sync.trigger.manual'),
    scheduled: t('saasMisc.sync.trigger.scheduled'),
    reconcile: t('saasMisc.sync.trigger.reconcile'),
    retry: t('saasMisc.sync.trigger.retry'),
  }
  return map[trigger] || trigger
}

function actionLabel(action: string | null): string {
  const map: Record<string, string> = {
    new: t('saasMisc.sync.action.new'),
    update: t('saasMisc.sync.action.update'),
    skip: t('saasMisc.sync.action.skip'),
    delete: t('saasMisc.sync.action.delete'),
    restore: t('saasMisc.sync.action.restore'),
  }
  return action ? map[action] || action : '-'
}

function formatTime(value: string | null): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString(getDisplayLocale(), { hour12: false })
}

// ==================== 初始化 ====================

onMounted(async () => {
  await loadSource()
  if (!sourceNotFound.value) await loadRuns()
})
watch(() => props.modulePath, async () => {
  expandedRunId.value = null
  await loadSource()
  if (!sourceNotFound.value) await loadRuns()
})
</script>
