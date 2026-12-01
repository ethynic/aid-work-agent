<template>
  <div class="h-full flex flex-col bg-canvas">
    <AppHeader
      :title="$t('clientLogs.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
    </AppHeader>

    <div class="flex-1 min-h-0 flex flex-col p-6">
      <!-- 筛选区 -->
      <div class="page-toolbar flex-wrap">
        <div class="flex items-center gap-2 flex-wrap">
          <div class="flex flex-col">
            <label class="form-label">{{ $t('clientLogs.filterTenantId') }}</label>
            <BaseInput v-model="filters.tenant_id" :placeholder="$t('clientLogs.filterTenantId')" size="sm" class="w-48" @keyup.enter="onSearch" />
          </div>
          <div class="flex flex-col">
            <label class="form-label">{{ $t('clientLogs.filterStatus') }}</label>
            <BaseSelect v-model="filters.status" size="sm" class="w-32">
              <option value="">{{ $t('clientLogs.all') }}</option>
              <option value="error">{{ $t('clientLogs.stError') }}</option>
              <option value="warning">{{ $t('clientLogs.stWarning') }}</option>
              <option value="failed">{{ $t('clientLogs.stFailed') }}</option>
              <option value="not_found">{{ $t('clientLogs.stNotFound') }}</option>
              <option value="inconclusive">{{ $t('clientLogs.stInconclusive') }}</option>
              <option value="success">{{ $t('clientLogs.stSuccess') }}</option>
            </BaseSelect>
          </div>
          <div class="flex flex-col">
            <label class="form-label">{{ $t('clientLogs.filterStage') }}</label>
            <BaseInput v-model="filters.stage" :placeholder="$t('clientLogs.phStage')" size="sm" class="w-44" @keyup.enter="onSearch" />
          </div>
          <div class="flex flex-col">
            <label class="form-label">{{ $t('clientLogs.filterDateFrom') }}</label>
            <BaseInput v-model="filters.date_from" type="date" size="sm" class="w-40" />
          </div>
          <div class="flex flex-col">
            <label class="form-label">{{ $t('clientLogs.filterDateTo') }}</label>
            <BaseInput v-model="filters.date_to" type="date" size="sm" class="w-40" />
          </div>
          <div class="flex items-end gap-2">
            <BaseButton size="sm" @click="onSearch">{{ $t('common.button.search') }}</BaseButton>
            <BaseButton size="sm" intent="secondary" @click="onReset">{{ $t('clientLogs.reset') }}</BaseButton>
            <BaseButton size="sm" intent="danger-ghost" @click="onRecentErrors">{{ $t('clientLogs.recentErrors') }}</BaseButton>
          </div>
        </div>
        <BaseButton size="sm" intent="secondary" @click="loadData(currentPage)">{{ $t('common.button.refresh') }}</BaseButton>
      </div>

      <div v-if="recentErrorsMode" class="text-xs text-warning-700 bg-warning-50 border border-warning-200 rounded px-3 py-2 mb-2">
        {{ $t('clientLogs.recentErrorsBanner') }}<button class="underline" @click="exitRecentErrors">{{ $t('clientLogs.backToList') }}</button>
      </div>

      <div v-if="loading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>

      <template v-else>
        <div class="table-scroll-wrapper flex-1 min-h-0">
          <BaseTable :columns="columns" :data="items" row-key="id" table-fixed>
            <template #seq="{ index }">{{ seqNumber(index) }}</template>
            <template #created_at="{ row }">
              <span class="text-sm text-muted whitespace-nowrap">{{ formatDateTime(row.created_at) }}</span>
            </template>
            <template #tenant_name="{ row }">
              <span class="text-sm text-default" :title="row.tenant_name || row.tenant_id">{{ row.tenant_name || row.tenant_id }}</span>
            </template>
            <template #association_name="{ row }">
              <span class="text-sm text-default">{{ row.association_name || '-' }}</span>
            </template>
            <template #stage="{ row }">
              <span class="text-xs text-muted" :title="row.stage">{{ row.stage || '-' }}</span>
            </template>
            <template #command="{ row }">
              <span class="text-xs text-default" :title="detailCommand(row)">{{ truncate(detailCommand(row), 24) }}</span>
            </template>
            <template #status="{ row }">
              <BaseBadge :intent="statusIntent(row.status)">{{ statusLabel(row.status) }}</BaseBadge>
            </template>
            <template #message="{ row }">
              <span class="text-sm text-default" :title="extractMessage(row)">{{ truncate(extractMessage(row), 60) }}</span>
            </template>
            <template #credit_cost="{ row }">
              <span class="text-sm" :class="row.credit_cost > 0 ? 'text-primary-600 font-medium' : 'text-muted'">
                {{ Number(row.credit_cost || 0) > 0 ? Number(row.credit_cost).toFixed(2) : '-' }}
              </span>
            </template>
            <template #actions="{ row }">
              <BaseButton size="sm" intent="ghost" @click="openDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
            </template>
            <template #empty>{{ $t('clientLogs.noLogs') }}</template>
          </BaseTable>
        </div>

        <BasePagination
          v-if="!recentErrorsMode"
          v-model:current-page="currentPage"
          v-model:page-size="pageSize"
          :total="total"
          :show-size-changer="true"
          @change="onPageChange"
        />
      </template>
    </div>

    <!-- 详情弹窗 -->
    <BaseModal v-model="detailModal" :title="$t('clientLogs.detailTitle')" size="lg">
      <div v-if="detailItem" class="space-y-3 text-sm">
        <div class="grid grid-cols-2 gap-3">
          <div><span class="text-muted">{{ $t('clientLogs.detail.time') }}</span>{{ formatDateTime(detailItem.created_at) }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.status') }}</span><BaseBadge :intent="statusIntent(detailItem.status)">{{ statusLabel(detailItem.status) }}</BaseBadge></div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.tenant') }}</span>{{ detailItem.tenant_name || detailItem.tenant_id }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.association') }}</span>{{ detailItem.association_name || '-' }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.stage') }}</span>{{ detailItem.stage || '-' }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.credit') }}</span>{{ Number(detailItem.credit_cost || 0) > 0 ? Number(detailItem.credit_cost).toFixed(2) : '-' }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.errorCode') }}</span>{{ detailItem.error_code || '-' }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.session') }}</span>{{ detailItem.session_id || '-' }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.model') }}</span>{{ detailItem.model || '-' }}</div>
          <div><span class="text-muted">{{ $t('clientLogs.detail.binding') }}</span>{{ detailItem.binding_id }}</div>
        </div>
        <div>
          <div class="text-muted mb-1">{{ $t('clientLogs.detail.message') }}</div>
          <div class="bg-gray-50 border border-default rounded p-2 break-all">{{ extractMessage(detailItem) }}</div>
        </div>
        <div v-if="detailCommand(detailItem) !== '-'">
          <div class="text-muted mb-1">{{ $t('clientLogs.detail.commandArgs') }}</div>
          <div class="bg-gray-50 border border-default rounded p-2 break-all text-xs">
            <div class="text-default">{{ detailCommand(detailItem) }}</div>
            <pre v-if="detailArguments(detailItem)" class="whitespace-pre-wrap mt-1 text-muted">{{ detailArguments(detailItem) }}</pre>
          </div>
        </div>
        <div>
          <div class="text-muted mb-1">detail</div>
          <pre class="bg-gray-50 border border-default rounded p-2 text-xs overflow-auto max-h-60">{{ formatDetail(detailItem.detail) }}</pre>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="detailModal = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import { useI18n } from 'vue-i18n'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { listClientUsageLogs, getRecentClientErrors, type ClientUsageLogItem } from '@/api/clientUsageLogs'

const router = useRouter()
const toast = useToast()
const { t } = useI18n()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()

const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

const toggleSidebarFn = inject<() => void>('toggleSidebar')
function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}
async function handleLogout() {
  await tenantLogout()
  router.push('/portal/login')
}

// 筛选条件（v-model 需可变，故用 reactive 字段对象）
const filters = ref({
  tenant_id: '',
  status: '',
  stage: '',
  date_from: '',
  date_to: '',
})

const items = ref<ClientUsageLogItem[]>([])
const total = ref(0)
const currentPage = ref(1)
const pageSize = ref(20)
const loading = ref(true)
const recentErrorsMode = ref(false)

const detailModal = ref(false)
const detailItem = ref<ClientUsageLogItem | null>(null)

const columns = computed(() => [
  { key: 'seq', label: t('common.table.seq'), width: '60px' },
  { key: 'created_at', label: t('clientLogs.colTime'), width: '150px' },
  { key: 'tenant_name', label: t('clientLogs.colTenant'), width: '130px' },
  { key: 'association_name', label: t('clientLogs.colAssociation'), width: '150px' },
  { key: 'stage', label: t('clientLogs.colStage'), width: '130px' },
  { key: 'command', label: t('clientLogs.colCommand'), width: '170px' },
  { key: 'status', label: t('clientLogs.colStatus'), width: '90px' },
  { key: 'message', label: t('clientLogs.colMessage'), width: '' },
  { key: 'credit_cost', label: t('clientLogs.colCredit'), width: '90px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

function seqNumber(index: number): number {
  return (currentPage.value - 1) * pageSize.value + index + 1
}

function onPageChange(page: number, size: number) {
  currentPage.value = page
  pageSize.value = size
  loadData(page)
}

function onSearch() {
  currentPage.value = 1
  recentErrorsMode.value = false
  loadData(1)
}

function onReset() {
  filters.value = { tenant_id: '', status: '', stage: '', date_from: '', date_to: '' }
  currentPage.value = 1
  recentErrorsMode.value = false
  loadData(1)
}

async function onRecentErrors() {
  loading.value = true
  recentErrorsMode.value = true
  try {
    const res = await getRecentClientErrors({ hours: 24, limit: 100, tenant_id: filters.value.tenant_id || undefined })
    if (res.success) {
      items.value = (res.items || []) as ClientUsageLogItem[]
      total.value = items.value.length
    } else {
      toast.error(res.message || t('clientLogs.loadRecentFailed'))
      items.value = []
    }
  } catch (e: any) {
    toast.error(e.message || t('clientLogs.loadRecentFailed'))
    items.value = []
  } finally {
    loading.value = false
  }
}

function exitRecentErrors() {
  recentErrorsMode.value = false
  loadData(currentPage.value)
}

async function loadData(page: number = 1) {
  loading.value = true
  recentErrorsMode.value = false
  try {
    const res = await listClientUsageLogs({
      tenant_id: filters.value.tenant_id || undefined,
      status: filters.value.status || undefined,
      stage: filters.value.stage || undefined,
      date_from: filters.value.date_from || undefined,
      date_to: filters.value.date_to || undefined,
      page,
      page_size: pageSize.value,
    })
    if (res.success) {
      items.value = (res.items || []) as ClientUsageLogItem[]
      total.value = res.total || 0
    } else {
      toast.error(res.message || t('clientLogs.loadFailed'))
      items.value = []
      total.value = 0
    }
  } catch (e: any) {
    toast.error(e.message || t('clientLogs.loadFailed'))
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function openDetail(row: any) {
  detailItem.value = row as ClientUsageLogItem
  detailModal.value = true
}

// ============== 工具函数 ==============

function extractMessage(row: any): string {
  const d = row.detail
  if (d && typeof d === 'object' && d.message) return String(d.message)
  if (row.error_code) return row.error_code
  return '-'
}

// 命令名（boss 工具计费行 detail.command；与 model 列同值，语义化展示）
function detailCommand(row: any): string {
  const d = row?.detail
  if (d && typeof d === 'object' && d.command) return String(d.command)
  return '-'
}

// 参数摘要（boss 工具计费行 detail.arguments：JSON 或 {_truncated: 文本}）
function detailArguments(row: any): string {
  const d = row?.detail
  if (!d || typeof d !== 'object' || d.arguments == null) return ''
  try {
    return JSON.stringify(d.arguments, null, 2)
  } catch {
    return String(d.arguments)
  }
}

function formatDetail(d: any): string {
  if (d == null) return '-'
  if (typeof d === 'string') return d
  try {
    return JSON.stringify(d, null, 2)
  } catch {
    return String(d)
  }
}

function truncate(s: string, n: number): string {
  if (!s) return '-'
  return s.length > n ? s.slice(0, n) + '…' : s
}

function formatDateTime(datetime: string): string {
  if (!datetime) return ''
  const date = new Date(datetime)
  if (isNaN(date.getTime())) return datetime
  return date.toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function statusLabel(s?: string | null): string {
  const map: Record<string, string> = {
    error: t('clientLogs.stError'), warning: t('clientLogs.stWarning'), failed: t('clientLogs.stFailed'),
    not_found: t('clientLogs.stNotFound'), inconclusive: t('clientLogs.stInconclusive'), aborted: t('clientLogs.stAborted'), success: t('clientLogs.stSuccess'),
  }
  if (!s) return '-'
  return map[s] || s
}

function statusIntent(s?: string | null): 'danger' | 'warning' | 'success' | 'neutral' {
  if (s === 'error' || s === 'failed') return 'danger'
  if (s === 'warning') return 'warning'
  if (s === 'success') return 'success'
  if (s === 'not_found' || s === 'inconclusive' || s === 'aborted') return 'neutral'
  return 'neutral'
}

onMounted(() => loadData(1))
</script>
