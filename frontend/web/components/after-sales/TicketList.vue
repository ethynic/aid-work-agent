<template>
  <div class="page-container">
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <h2 class="m-0 text-lg">{{ $t('afterSales.page.ticketTitle') }}</h2>
        <p class="text-sm text-muted mt-0.5 hidden sm:block">{{ $t('afterSales.page.ticketDesc') }}</p>
      </div>
    </div>

    <!-- Stats Cards -->
    <div class="grid grid-cols-4 gap-4 mb-4">
      <div
        v-for="stat in statsCards"
        :key="stat.key"
        class="relative overflow-hidden rounded-xl border border-default bg-surface p-4 group hover:border-primary-300 transition-colors"
      >
        <div class="flex items-start justify-between">
          <div>
            <p class="text-xs font-medium text-muted uppercase tracking-wider">{{ stat.label }}</p>
            <p class="text-2xl font-bold mt-1 tabular-nums">{{ stat.value }}</p>
          </div>
          <div class="w-9 h-9 rounded-lg flex items-center justify-center" :class="stat.iconBg">
            <svg class="w-4.5 h-4.5" :class="stat.iconColor" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" :d="stat.iconPath" />
            </svg>
          </div>
        </div>
      </div>
    </div>

    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.status" size="sm" class="w-28">
        <option value="">{{ $t('afterSales.filter.allStatus') }}</option>
        <option v-for="key in statusKeys" :key="key" :value="key">{{ statusLabel(key) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.category" size="sm" class="w-28">
        <option value="">{{ $t('afterSales.filter.allCategory') }}</option>
        <option v-for="key in categoryKeys" :key="key" :value="key">{{ categoryLabel(key) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.priority" size="sm" class="w-28">
        <option value="">{{ $t('afterSales.filter.allPriority') }}</option>
        <option v-for="key in priorityKeys" :key="key" :value="key">{{ priorityLabel(key) }}</option>
      </BaseSelect>
      <BaseInput v-model="filters.keyword" :placeholder="$t('afterSales.filter.ticketSearchPlaceholder')" size="sm" class="w-56" @keyup.enter="handleSearch(filters.keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(filters.keyword)">{{ $t('afterSales.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('afterSales.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div class="table-scroll-wrapper">
      <BaseTable :columns="columns" :data="tickets" row-key="ticket_id">
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #ticket_id="{ row }">
          <span class="font-mono text-xs text-muted">{{ row.ticket_id }}</span>
        </template>
        <template #category="{ row }">
          <span>{{ categoryLabel(row.category) }}</span>
        </template>
        <template #priority="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="priorityBadgeClass(row.priority)">
            {{ priorityLabel(row.priority) }}
          </span>
        </template>
        <template #status="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="statusBadgeClass(row.status)">
            {{ statusLabel(row.status) }}
          </span>
        </template>
        <template #description="{ row }">
          <span class="block max-w-[200px] truncate text-muted">{{ row.description_short || row.description }}</span>
        </template>
        <template #message_count="{ row }">
          <span class="tabular-nums text-muted">{{ row.message_count || 0 }}</span>
        </template>
        <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
        <template #actions="{ row }">
          <div class="flex items-center justify-end gap-1">
            <BaseButton intent="ghost" size="sm" @click="openDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
          </div>
        </template>
        <template #empty>
          <div v-if="loading" class="flex items-center justify-center gap-2">
            <svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ $t('common.state.loading') }}
          </div>
          <span v-else>{{ $t('afterSales.empty.tickets') }}</span>
        </template>
      </BaseTable>
    </div>

    <BasePagination
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      @change="loadTickets"
    />

    <!-- Detail Modal -->
    <BaseModal v-model="showDetail" :title="$t('afterSales.ticketDetail.title')" size="lg" mode="view">
      <template v-if="detail">
        <!-- Basic Info -->
        <div>
          <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('afterSales.ticketDetail.basicInfo') }}</h3>
          <div class="grid grid-cols-2 gap-3 text-sm">
            <div><span class="text-muted">{{ $t('afterSales.ticketDetail.ticketId') }}</span><span class="font-mono text-xs text-default">{{ detail.ticket_id }}</span></div>
            <div><span class="text-muted">{{ $t('afterSales.ticketDetail.category') }}</span><span class="text-default">{{ categoryLabel(detail.category) }}</span></div>
            <div><span class="text-muted">{{ $t('afterSales.ticketDetail.status') }}</span>
              <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="statusBadgeClass(detail.status)">{{ statusLabel(detail.status) }}</span>
            </div>
            <div><span class="text-muted">{{ $t('afterSales.ticketDetail.priority') }}</span>
              <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="priorityBadgeClass(detail.priority)">{{ priorityLabel(detail.priority) }}</span>
            </div>
            <div v-if="detail.order_id"><span class="text-muted">{{ $t('afterSales.ticketDetail.orderId') }}</span><span class="text-default">{{ detail.order_id }}</span></div>
            <div><span class="text-muted">{{ $t('afterSales.ticketDetail.createdAt') }}</span><span class="text-default tabular-nums">{{ formatDate(detail.created_at) }}</span></div>
            <div v-if="detail.updated_at"><span class="text-muted">{{ $t('afterSales.ticketDetail.updatedAt') }}</span><span class="text-default tabular-nums">{{ formatDate(detail.updated_at) }}</span></div>
          </div>
        </div>

        <!-- Description -->
        <div class="mt-4">
          <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('afterSales.ticketDetail.description') }}</h3>
          <p class="text-sm text-muted bg-canvas rounded-lg p-3 border border-default">{{ detail.description }}</p>
        </div>

        <!-- Resolution -->
        <div v-if="detail.resolution" class="mt-4">
          <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('afterSales.ticketDetail.resolution') }}</h3>
          <p class="text-sm text-muted bg-success-50 rounded-lg p-3 border border-success-200">{{ detail.resolution }}</p>
        </div>

        <!-- Messages -->
        <div class="mt-4">
          <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('afterSales.ticketDetail.messages', { count: detail.messages?.length || 0 }) }}</h3>
          <div v-if="!detail.messages?.length" class="text-sm text-muted py-2">{{ $t('afterSales.ticketDetail.noMessages') }}</div>
          <div v-else class="space-y-3">
            <div
              v-for="msg in detail.messages"
              :key="msg.id"
              class="p-3 rounded-lg border border-default bg-canvas"
            >
              <div class="flex items-center justify-between mb-1">
                <span class="text-xs font-medium" :class="senderTypeClass(msg.sender_type)">{{ senderTypeLabel(msg.sender_type) }}</span>
                <span class="text-xs text-muted tabular-nums">{{ formatDate(msg.created_at) }}</span>
              </div>
              <p class="text-sm text-muted">{{ msg.content }}</p>
            </div>
          </div>
        </div>
      </template>
      <template #footer>
        <BaseButton intent="secondary" @click="showDetail = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { afterSalesAPI, type Ticket } from '@/api/afterSales'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { usePageContext } from '@/composables/usePageContext'
import { formatShortDateTime as formatDate } from '@/utils/date'

const { t } = useI18n()

// 状态/分类/优先级/发送方为后端存储值，经 i18n key 映射展示；未知值原样返回（业务数据不翻译）
const statusKeys = ['open', 'in_progress', 'resolved', 'closed']
const categoryKeys = ['order_issue', 'return', 'exchange', 'repair', 'usage', 'other']
const priorityKeys = ['low', 'normal', 'high', 'urgent']
const senderTypeKeys = ['customer', 'agent', 'system']

function statusLabel(value?: string): string {
  const key = String(value || '')
  return statusKeys.includes(key) ? t(`afterSales.status.${key}`) : key
}
function categoryLabel(value?: string): string {
  const key = String(value || '')
  return categoryKeys.includes(key) ? t(`afterSales.category.${key}`) : key
}
function priorityLabel(value?: string): string {
  const key = String(value || '')
  return priorityKeys.includes(key) ? t(`afterSales.priority.${key}`) : key
}
function senderTypeLabel(value?: string): string {
  const key = String(value || '')
  return senderTypeKeys.includes(key) ? t(`afterSales.senderType.${key}`) : key
}

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'ticket_id', label: t('afterSales.col.ticketId') },
  { key: 'category', label: t('afterSales.col.category') },
  { key: 'priority', label: t('afterSales.col.priority') },
  { key: 'status', label: t('afterSales.col.status') },
  { key: 'description', label: t('afterSales.col.description') },
  { key: 'message_count', label: t('afterSales.col.messageCount') },
  { key: 'created_at', label: t('afterSales.col.createdAt') },
  { key: 'actions', label: t('common.table.actions'), width: '80px' },
])

const tickets = ref<Ticket[]>([])
const total = ref(0)
const detail = ref<Ticket | null>(null)
const showDetail = ref(false)
const filters = ref({ status: '', category: '', priority: '', keyword: '' })

const { currentPage, pageSize, loading, seqNumber, handleSearch } =
  usePageContext(async () => { await loadTickets() })

const statsCards = computed(() => [
  { key: 'total', label: t('afterSales.stats.total'), value: total.value, iconBg: 'bg-surface-hover', iconColor: 'text-default', iconPath: 'M9 12h3.75M9 15h3.75M9 18h3.75m3 .75H18a2.25 2.25 0 002.25-2.25V6.108c0-1.135-.845-2.098-1.976-2.192a48.424 48.424 0 00-1.123-.08m-5.801 0c-.065.21-.1.433-.1.664 0 .414.336.75.75.75h4.5a.75.75 0 00.75-.75 2.25 2.25 0 00-.1-.664m-5.8 0A2.251 2.251 0 0113.5 2.25H15a2.25 2.25 0 012.15 1.586m-5.8 0c-.376.023-.75.05-1.124.08C9.095 4.01 8.25 4.973 8.25 6.108V8.25m0 0H4.875c-.621 0-1.125.504-1.125 1.125v11.25c0 .621.504 1.125 1.125 1.125h9.75c.621 0 1.125-.504 1.125-1.125V9.375c0-.621-.504-1.125-1.125-1.125H8.25zM6.75 12h.008v.008H6.75V12zm0 3h.008v.008H6.75V15zm0 3h.008v.008H6.75V18z' },
  { key: 'open', label: t('afterSales.stats.open'), value: tickets.value.filter(ticket => ticket.status === 'open').length, iconBg: 'bg-info-100', iconColor: 'text-info-600', iconPath: 'M12 6v6h4.5m4.5 0a9 9 0 11-18 0 9 9 0 0118 0z' },
  { key: 'in_progress', label: t('afterSales.stats.inProgress'), value: tickets.value.filter(ticket => ticket.status === 'in_progress').length, iconBg: 'bg-warning-100', iconColor: 'text-warning-600', iconPath: 'M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0l3.181 3.183a8.25 8.25 0 0013.803-3.7M4.031 9.865a8.25 8.25 0 0113.803-3.7l3.181 3.182' },
  { key: 'resolved', label: t('afterSales.stats.resolved'), value: tickets.value.filter(ticket => ticket.status === 'resolved' || ticket.status === 'closed').length, iconBg: 'bg-success-100', iconColor: 'text-success-600', iconPath: 'M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z' },
])

function statusBadgeClass(status: string) {
  const map: Record<string, string> = {
    open: 'bg-info-100 text-info-700',
    in_progress: 'bg-warning-100 text-warning-700',
    resolved: 'bg-success-100 text-success-700',
    closed: 'bg-surface-hover text-muted',
  }
  return map[status] || 'bg-surface-hover text-default'
}

function priorityBadgeClass(priority: string) {
  const map: Record<string, string> = {
    low: 'bg-surface-hover text-muted',
    normal: 'bg-surface-hover text-default',
    high: 'bg-warning-100 text-warning-700',
    urgent: 'bg-danger-100 text-danger-700',
  }
  return map[priority] || 'bg-surface-hover text-default'
}

function senderTypeClass(type: string) {
  const map: Record<string, string> = {
    customer: 'text-info-600', agent: 'text-success-600',
    system: 'text-muted',
  }
  return map[type] || 'text-muted'
}

async function loadTickets() {
  try {
    const params: Record<string, any> = {
      page: currentPage.value,
      page_size: pageSize.value,
    }
    if (filters.value.status) params.status = filters.value.status
    if (filters.value.category) params.category = filters.value.category
    if (filters.value.priority) params.priority = filters.value.priority
    if (filters.value.keyword) params.keyword = filters.value.keyword
    const data = await afterSalesAPI.listTickets(params)
    tickets.value = data.items
    total.value = data.total
  } catch (e: any) {
    console.error('加载工单列表失败:', e)
  }
}

function resetFilters() {
  filters.value = { status: '', category: '', priority: '', keyword: '' }
  handleSearch('')
}

async function openDetail(row: any) {
  try {
    detail.value = await afterSalesAPI.getTicket(row.ticket_id)
    showDetail.value = true
  } catch (e: any) {
    alert(e.message || t('afterSales.msg.loadDetailFailed'))
  }
}

onMounted(() => { loadTickets() })
</script>
