<template>
  <div class="page-container bg-canvas">
    <AppHeader
      :title="$t('saasMisc.hongtao.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <div class="page-content p-6 space-y-6 overflow-y-auto">
      <!-- 数据源未开通空态（开通入口：portal 企业管理「数据源」页签） -->
      <div v-if="sourceNotFound" class="bg-warning-50 border border-warning-200 rounded-lg p-4 text-sm text-warning-800">
        <p class="font-medium mb-1">{{ $t('saasMisc.sync.sourceNotFoundTitle', { title: $t('saasMisc.hongtao.title') }) }}</p>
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

        <!-- ==================== 产品挑选 ==================== -->
        <div class="bg-surface rounded-lg border border-default p-5">
          <div class="flex items-center justify-between mb-3 flex-wrap gap-2">
            <div>
              <h2 class="text-base font-medium text-default">{{ $t('saasMisc.hongtao.selectionTitle') }}</h2>
              <p class="text-xs text-muted mt-0.5">
                {{ source?.selection_mode === 'ids'
                  ? $t('saasMisc.hongtao.idsSummary', { count: selectedCount })
                  : $t('saasMisc.hongtao.allSummary') }}
              </p>
            </div>
            <div class="flex items-center gap-2">
              <div class="flex items-center gap-2">
                <BaseButton
                  size="sm"
                  :intent="source?.selection_mode === 'ids' ? 'primary' : 'secondary'"
                  :disabled="savingSelection"
                  @click="handleSelectionMode('ids')"
                >
                  {{ $t('saasMisc.hongtao.btnIds') }}
                </BaseButton>
                <BaseButton
                  size="sm"
                  :intent="source?.selection_mode === 'all' ? 'primary' : 'secondary'"
                  :disabled="savingSelection"
                  @click="handleSelectionMode('all')"
                >
                  {{ $t('saasMisc.hongtao.btnAll') }}
                </BaseButton>
              </div>
            </div>
          </div>

          <!-- 部分同步下的选择工具行 -->
          <div v-if="source?.selection_mode === 'ids'" class="flex items-center gap-3 mb-3 flex-wrap">
            <div class="flex-1 min-w-52">
              <BaseInput
                v-model="productKeyword"
                size="sm"
                :placeholder="$t('saasMisc.hongtao.searchPlaceholder')"
                @keyup.enter="searchProducts"
              />
            </div>
            <BaseButton intent="secondary" size="sm" @click="searchProducts">{{ $t('common.button.search') }}</BaseButton>
            <span class="text-xs text-muted">{{ $t('saasMisc.hongtao.productCount', { total: productTotal, selected: pageSelectedCount }) }}</span>
            <BaseButton
              intent="primary"
              size="sm"
              :disabled="savingSelection || !selectionDirty"
              @click="handleSaveSelection"
            >
              {{ savingSelection ? $t('common.state.saving') : selectionDirty ? $t('saasMisc.hongtao.saveSelection') : $t('saasMisc.sync.savedLabel') }}
            </BaseButton>
          </div>

          <div v-if="productsLoading" class="text-center py-8 text-muted text-sm">{{ $t('common.state.loading') }}</div>
          <template v-else>
            <BaseTable :columns="productColumns" :data="products" row-key="native_id">
              <template #select="{ row }">
                <input
                  v-if="source?.selection_mode === 'ids'"
                  type="checkbox"
                  class="accent-primary-600 w-4 h-4"
                  :checked="draftSelected.has(row.native_id)"
                  @change="toggleProduct(row.native_id)"
                />
                <BaseBadge v-else size="sm" :intent="row.selected ? 'success' : 'neutral'">
                  {{ row.selected ? $t('saasMisc.hongtao.syncing') : $t('saasMisc.hongtao.notSyncing') }}
                </BaseBadge>
              </template>
              <template #name="{ row }">
                <span class="text-sm text-default">{{ row.name || $t('saasMisc.hongtao.productFallback', { id: row.native_id }) }}</span>
              </template>
              <template #model="{ row }">{{ row.model || '-' }}</template>
              <template #procode="{ row }">{{ row.procode || '-' }}</template>
              <template #status="{ row }">
                <BaseBadge size="sm" :intent="row.status === '1' ? 'success' : 'warning'">
                  {{ row.status === '1' ? $t('saasMisc.hongtao.listed') : $t('saasMisc.hongtao.unlisted') }}
                </BaseBadge>
              </template>
              <template #has_doc="{ row }">
                <BaseBadge
                  size="sm"
                  :intent="!row.has_doc ? 'neutral' : row.user_deleted ? 'danger' : 'info'"
                >
                  {{ !row.has_doc ? $t('saasMisc.hongtao.docNone') : row.user_deleted ? $t('saasMisc.hongtao.docDeleted') : $t('saasMisc.hongtao.docStored') }}
                </BaseBadge>
              </template>
            </BaseTable>
            <p v-if="products.length === 0" class="text-center text-sm text-muted py-6">{{ $t('saasMisc.hongtao.productsEmpty') }}</p>
            <div v-if="productTotal > productPageSize" class="mt-3 flex justify-end">
              <BasePagination
                v-model:current-page="productPage"
                :total="productTotal"
                :page-size="productPageSize"
                :show-size-changer="false"
                @change="onProductPageChange"
              />
            </div>
          </template>

          <p
            v-if="source?.selection_mode === 'ids' && selectionDirty"
            class="mt-2 text-xs text-warning-700"
          >
            {{ $t('saasMisc.hongtao.selectionHint') }}
          </p>
        </div>

        <!-- ==================== 运行记录 ==================== -->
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
              <template #vl="{ row }">
                <span class="text-xs text-muted">
                  {{ $t('saasMisc.sync.vlLine', { count: row.vl_billed_count ?? 0, tokens: row.embedding_tokens ?? 0, credits: row.credits_charged ?? 0 }) }}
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
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.productId') }}</th>
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.action') }}</th>
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.status') }}</th>
                        <th class="py-1.5 pr-3">{{ $t('saasMisc.sync.th.vl') }}</th>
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
                        <td class="py-1.5 pr-3 text-muted">{{ item.vl_billed ?? 0 }}</td>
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
import { computed, inject, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import {
  getSource,
  patchSource,
  triggerSource,
  getRuns,
  getRun,
  getProducts,
  type HongtaoRun,
  type HongtaoRunItem,
  type HongtaoProduct,
} from '@/api/hongtaoShop'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { getDisplayLocale } from '@/i18n'

const toast = useToast()
const { t } = useI18n()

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
  { value: '6', label: t('saasMisc.sync.intervalOptions.h6') },
  { value: '12', label: t('saasMisc.sync.intervalOptions.h12') },
  { value: '24', label: t('saasMisc.sync.intervalOptions.daily') },
  { value: '48', label: t('saasMisc.sync.intervalOptions.d2') },
  { value: '72', label: t('saasMisc.sync.intervalOptions.d3') },
  { value: '168', label: t('saasMisc.sync.intervalOptions.weekly') },
])

const sourceLoading = ref(false)
const sourceNotFound = ref(false)
const sourceError = ref('')
const sourceSavedTip = ref('')
const savingSource = ref(false)
const triggerLoading = ref(false)
const source = ref<Awaited<ReturnType<typeof getSource>>['source'] | null>(null)
const intervalChoice = ref('24')

async function loadSource() {
  sourceLoading.value = true
  sourceError.value = ''
  try {
    const resp = await getSource()
    source.value = resp.source
    intervalChoice.value = String(resp.source.sync_interval_hours)
    sourceNotFound.value = false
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

async function saveSourcePatch(patch: Parameters<typeof patchSource>[0], tip: string) {
  savingSource.value = true
  sourceError.value = ''
  sourceSavedTip.value = ''
  try {
    const resp = await patchSource(patch)
    source.value = resp.source
    intervalChoice.value = String(resp.source.sync_interval_hours)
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

async function handleTrigger() {
  if (triggerLoading.value) return
  triggerLoading.value = true
  try {
    const resp = await triggerSource()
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

// ==================== 产品挑选 ====================

const productsLoading = ref(false)
const products = ref<HongtaoProduct[]>([])
const productTotal = ref(0)
const productPage = ref(1)
const productPageSize = 20
const productKeyword = ref('')
const savingSelection = ref(false)
const draftSelected = ref<Set<string>>(new Set())
const selectionDirty = ref(false)

const selectedCount = computed(() => draftSelected.value.size)
const pageSelectedCount = computed(
  () => products.value.filter((p) => draftSelected.value.has(p.native_id)).length,
)

const productColumns = computed<TableColumn[]>(() => [
  { key: 'select', label: source.value?.selection_mode === 'ids' ? t('saasMisc.hongtao.colSelect') : t('saasMisc.sync.col.status') },
  { key: 'name', label: t('saasMisc.hongtao.col.name') },
  { key: 'model', label: t('saasMisc.hongtao.col.model') },
  { key: 'procode', label: t('saasMisc.hongtao.col.procode') },
  { key: 'status', label: t('saasMisc.hongtao.col.listing') },
  { key: 'has_doc', label: t('saasMisc.hongtao.col.kb') },
])

async function loadProducts() {
  productsLoading.value = true
  try {
    const resp = await getProducts({
      keyword: productKeyword.value,
      page: productPage.value,
      page_size: productPageSize,
    })
    products.value = resp.products
    productTotal.value = resp.total
  } catch (e) {
    toast.error((e as Error).message)
  } finally {
    productsLoading.value = false
  }
}

function searchProducts() {
  productPage.value = 1
  loadProducts()
}

function onProductPageChange(page: number) {
  productPage.value = page
  loadProducts()
}

function toggleProduct(nativeId: string) {
  const next = new Set(draftSelected.value)
  if (next.has(nativeId)) {
    next.delete(nativeId)
  } else {
    next.add(nativeId)
  }
  draftSelected.value = next
  selectionDirty.value = true
}

async function handleSelectionMode(mode: 'all' | 'ids') {
  if (!source.value || source.value.selection_mode === mode) return
  if (mode === 'all') {
    if (!confirm(t('saasMisc.hongtao.confirmAll'))) return
    await saveSourcePatch({ selection_mode: 'all' }, t('saasMisc.hongtao.switchedAll'))
    selectionDirty.value = false
  } else {
    // 危险操作对称确认：空选择集意味着下一轮同步会把已入库产品全部下架
    if (!confirm(t('saasMisc.hongtao.confirmIds'))) return
    await saveSourcePatch({ selection_mode: 'ids', selected_ids: [] }, t('saasMisc.hongtao.switchedIds'))
  }
  loadProducts()
}

async function handleSaveSelection() {
  if (savingSelection.value) return
  savingSelection.value = true
  try {
    const resp = await patchSource({
      selection_mode: 'ids',
      selected_ids: [...draftSelected.value],
    })
    source.value = resp.source
    selectionDirty.value = false
    toast.success(t('saasMisc.hongtao.savedIds', { count: draftSelected.value.size }))
    loadProducts()
  } catch (e) {
    toast.error((e as Error).message)
  } finally {
    savingSelection.value = false
  }
}

// ==================== 运行记录 ====================

const runsLoading = ref(false)
const runs = ref<HongtaoRun[]>([])
const expandedRunId = ref<number | null>(null)
const itemsLoading = ref(false)
const runItems = ref<HongtaoRunItem[]>([])

const runColumns = computed<TableColumn[]>(() => [
  { key: 'id', label: 'ID' },
  { key: 'status', label: t('saasMisc.sync.col.status') },
  { key: 'trigger_type', label: t('saasMisc.sync.col.trigger') },
  { key: 'counts', label: t('saasMisc.hongtao.countsLabel') },
  { key: 'vl', label: t('saasMisc.sync.col.usage') },
  { key: 'created_at', label: t('saasMisc.sync.col.time') },
  { key: 'expand', label: '' },
])

async function loadRuns() {
  runsLoading.value = true
  try {
    const resp = await getRuns(20)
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
  getRun(runId)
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
  if (!sourceNotFound.value) {
    // 部分同步模式下初始化草稿集（含未加载页的全部选中项）
    if (source.value?.selection_mode === 'ids') {
      draftSelected.value = new Set(source.value.selected_ids)
    }
    await Promise.all([loadProducts(), loadRuns()])
  }
})
</script>
