<template>
  <div class="page-container">
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <h2 class="m-0 text-lg">{{ t('misc.complaint.listTitle') }}</h2>
        <p class="text-sm text-muted mt-0.5 hidden sm:block">{{ t('misc.complaint.listSubtitle') }}</p>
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
        <option value="">{{ t('misc.complaint.allStatus') }}</option>
        <option v-for="key in statusKeys" :key="key" :value="key">{{ t(`misc.complaint.status.${key}`) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.category" size="sm" class="w-28">
        <option value="">{{ t('misc.complaint.allCategory') }}</option>
        <option v-for="item in categoryOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.urgency" size="sm" class="w-32">
        <option value="">{{ t('misc.complaint.allUrgency') }}</option>
        <option v-for="key in urgencyKeys" :key="key" :value="key">{{ t(`misc.complaint.urgency.${key}`) }}</option>
      </BaseSelect>
      <BaseInput v-model="filters.keyword" :placeholder="t('misc.complaint.searchPlaceholder')" size="sm" class="w-56" @keyup.enter="handleSearch(filters.keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(filters.keyword)">{{ t('misc.complaint.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ t('misc.complaint.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div class="table-scroll-wrapper">
      <BaseTable :columns="columns" :data="complaints" row-key="complaint_id">
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #complaint_id="{ row }">
          <span class="font-mono text-xs text-muted">{{ row.complaint_id }}</span>
        </template>
        <template #category="{ row }">
          <div>
            <div class="font-medium text-default">{{ categoryLabel(row.category) }}</div>
            <div v-if="row.sub_category" class="text-xs text-muted mt-0.5">{{ row.sub_category }}</div>
          </div>
        </template>
        <template #urgency="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="urgencyBadgeClass(row.urgency)">
            {{ urgencyLabel(row.urgency) }}
          </span>
        </template>
        <template #status="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="statusBadgeClass(row.status)">
            {{ statusLabel(row.status) }}
          </span>
        </template>
        <template #customer_emotion="{ row }">
          <span v-if="row.customer_emotion" class="text-xs" :class="emotionClass(row.customer_emotion)">
            {{ emotionLabel(row.customer_emotion) }}
          </span>
          <span v-else class="text-muted">-</span>
        </template>
        <template #description="{ row }">
          <span class="block max-w-[200px] truncate text-muted">{{ row.description_short || row.description }}</span>
        </template>
        <template #interaction_count="{ row }">
          <span class="tabular-nums text-muted">{{ row.interaction_count || 0 }}</span>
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
          <span v-else>{{ t('misc.complaint.noComplaints') }}</span>
        </template>
      </BaseTable>
    </div>

    <BasePagination
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      @change="loadComplaints"
    />

    <!-- Detail Side Panel -->
    <Teleport to="body">
      <div v-if="detail" class="fixed inset-0 z-50 flex justify-end">
        <div class="absolute inset-0 bg-black/30 backdrop-blur-sm" @click="detail = null" />
        <div class="relative w-full max-w-lg bg-surface border-l border-default shadow-xl overflow-y-auto">
          <div class="sticky top-0 z-10 bg-surface border-b border-default px-6 py-4 flex items-center justify-between">
            <h2 class="text-lg font-semibold">{{ t('misc.complaint.detailTitle') }}</h2>
            <button @click="detail = null" class="p-1.5 rounded-md text-muted hover:text-default hover:bg-surface-hover transition-colors">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="p-6 space-y-6">
            <!-- Basic Info -->
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ t('misc.complaint.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div><span class="text-muted">{{ t('misc.complaint.complaintId') }}</span><span class="font-mono text-xs text-default">{{ detail.complaint_id }}</span></div>
                <div><span class="text-muted">{{ t('misc.complaint.categoryLabel') }}</span><span class="text-default">{{ categoryLabel(detail.category) }}</span></div>
                <div v-if="detail.sub_category"><span class="text-muted">{{ t('misc.complaint.subCategory') }}</span><span class="text-default">{{ detail.sub_category }}</span></div>
                <div><span class="text-muted">{{ t('misc.complaint.statusLabel') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="statusBadgeClass(detail.status)">{{ statusLabel(detail.status) }}</span>
                </div>
                <div><span class="text-muted">{{ t('misc.complaint.urgencyLabel') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="urgencyBadgeClass(detail.urgency)">{{ urgencyLabel(detail.urgency) }}</span>
                </div>
                <div v-if="detail.customer_emotion"><span class="text-muted">{{ t('misc.complaint.emotionLabel') }}</span><span :class="emotionClass(detail.customer_emotion)">{{ emotionLabel(detail.customer_emotion) }}</span></div>
                <div v-if="detail.order_id"><span class="text-muted">{{ t('misc.complaint.orderId') }}</span><span class="text-default">{{ detail.order_id }}</span></div>
                <div v-if="detail.escalated_to"><span class="text-muted">{{ t('misc.complaint.escalatedTo') }}</span><span class="text-default">{{ detail.escalated_to }}</span></div>
                <div><span class="text-muted">{{ t('misc.complaint.createdAt') }}</span><span class="text-default tabular-nums">{{ formatDate(detail.created_at) }}</span></div>
                <div v-if="detail.resolved_at"><span class="text-muted">{{ t('misc.complaint.resolvedAt') }}</span><span class="text-default tabular-nums">{{ formatDate(detail.resolved_at) }}</span></div>
              </div>
            </div>

            <!-- Description -->
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ t('misc.complaint.contentSection') }}</h3>
              <p class="text-sm text-muted bg-canvas rounded-lg p-3 border border-default">{{ detail.description }}</p>
            </div>

            <!-- Resolution -->
            <div v-if="detail.resolution">
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ t('misc.complaint.resolutionSection') }}</h3>
              <p class="text-sm text-muted bg-success-50 rounded-lg p-3 border border-success-200">{{ detail.resolution }}</p>
            </div>

            <!-- Interactions -->
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ t('misc.complaint.interactions', { n: detail.interactions?.length || 0 }) }}</h3>
              <div v-if="!detail.interactions?.length" class="text-sm text-muted py-2">{{ t('misc.complaint.noInteractions') }}</div>
              <div v-else class="space-y-3">
                <div
                  v-for="interaction in detail.interactions"
                  :key="interaction.id"
                  class="p-3 rounded-lg border border-default bg-canvas"
                >
                  <div class="flex items-center justify-between mb-1">
                    <span class="text-xs font-medium" :class="senderTypeClass(interaction.sender_type)">{{ senderTypeLabel(interaction.sender_type) }}</span>
                    <span class="text-xs text-muted tabular-nums">{{ formatDate(interaction.created_at) }}</span>
                  </div>
                  <p class="text-sm text-muted">{{ interaction.content }}</p>
                </div>
              </div>
            </div>

            <!-- Followups -->
            <div v-if="detail.followups?.length">
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ t('misc.complaint.followupsSection') }}</h3>
              <div class="space-y-2">
                <div
                  v-for="followup in detail.followups"
                  :key="followup.id"
                  class="p-3 rounded-lg border border-default bg-canvas"
                >
                  <div class="flex items-center justify-between mb-1">
                    <span class="text-sm text-default">{{ followup.action }}</span>
                    <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="followupStatusClass(followup.status)">{{ followupStatusLabel(followup.status) }}</span>
                  </div>
                  <div v-if="followup.assigned_to" class="text-xs text-muted">{{ t('misc.complaint.assignee', { name: followup.assigned_to }) }}</div>
                  <div v-if="followup.due_date" class="text-xs text-muted">{{ t('misc.complaint.due', { date: formatDate(followup.due_date) }) }}</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { complaintAPI, type Complaint } from '@/api/complaint'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { usePageContext } from '@/composables/usePageContext'
import { formatShortDateTime as formatDate } from '@/utils/date'

const { t } = useI18n()

const statusKeys = ['open', 'classifying', 'in_progress', 'resolved', 'closed', 'escalated']
const urgencyKeys = ['normal', 'high', 'urgent', 'critical']
const emotionKeys = ['neutral', 'dissatisfied', 'angry', 'furious']
const senderTypeKeys = ['customer', 'agent', 'system', 'supervisor']
// 分类数据库存值为中文原文，经 slug 映射到 i18n key
const categorySlug: Record<string, string> = {
  '产品质量': 'productQuality', '服务态度': 'serviceAttitude', '物流配送': 'logistics',
  '虚假宣传': 'falseAdvertising', '售后服务': 'afterSales', '价格争议': 'priceDispute',
  '隐私安全': 'privacy', '其他': 'other',
}
const categoryOptions = Object.keys(categorySlug).map(value => ({
  value,
  label: t(`misc.complaint.category.${categorySlug[value]}`),
}))

function categoryLabel(value?: string): string {
  const v = String(value || '')
  return categorySlug[v] ? t(`misc.complaint.category.${categorySlug[v]}`) : v
}
function statusLabel(value?: string): string {
  const key = String(value || '')
  return statusKeys.includes(key) ? t(`misc.complaint.status.${key}`) : key
}
function urgencyLabel(value?: string): string {
  const key = String(value || '')
  return urgencyKeys.includes(key) ? t(`misc.complaint.urgency.${key}`) : key
}
function emotionLabel(value?: string): string {
  const key = String(value || '')
  return emotionKeys.includes(key) ? t(`misc.complaint.emotion.${key}`) : key
}
function senderTypeLabel(value?: string): string {
  const key = String(value || '')
  return senderTypeKeys.includes(key) ? t(`misc.complaint.senderType.${key}`) : key
}

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'complaint_id', label: t('misc.complaint.col.complaintId') },
  { key: 'category', label: t('misc.complaint.col.category') },
  { key: 'urgency', label: t('misc.complaint.col.urgency') },
  { key: 'status', label: t('misc.complaint.col.status') },
  { key: 'customer_emotion', label: t('misc.complaint.col.emotion') },
  { key: 'description', label: t('misc.complaint.col.description') },
  { key: 'interaction_count', label: t('misc.complaint.col.interactions') },
  { key: 'created_at', label: t('misc.complaint.col.createdAt') },
  { key: 'actions', label: t('common.table.actions'), width: '80px' },
])

const complaints = ref<Complaint[]>([])
const total = ref(0)
const detail = ref<Complaint | null>(null)
const filters = ref({ status: '', category: '', urgency: '', keyword: '' })

const { currentPage, pageSize, loading, seqNumber, handleSearch } =
  usePageContext(async () => { await loadComplaints() })

const statsCards = computed(() => [
  { key: 'total', label: t('misc.complaint.statTotal'), value: total.value, iconBg: 'bg-surface-hover', iconColor: 'text-default', iconPath: 'M3.75 12h16.5m-16.5 3.75h16.5M3.75 19.5h16.5M5.625 4.5h12.75a1.875 1.875 0 010 3.75H5.625a1.875 1.875 0 010-3.75z' },
  { key: 'open', label: t('misc.complaint.statPending'), value: complaints.value.filter(c => c.status === 'open').length, iconBg: 'bg-info-100', iconColor: 'text-info-600', iconPath: 'M12 6v6h4.5m4.5 0a9 9 0 11-18 0 9 9 0 0118 0z' },
  { key: 'escalated', label: t('misc.complaint.statEscalated'), value: complaints.value.filter(c => c.status === 'escalated').length, iconBg: 'bg-danger-100', iconColor: 'text-danger-600', iconPath: 'M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z' },
  { key: 'resolved', label: t('misc.complaint.statResolved'), value: complaints.value.filter(c => c.status === 'resolved' || c.status === 'closed').length, iconBg: 'bg-success-100', iconColor: 'text-success-600', iconPath: 'M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z' },
])

function statusBadgeClass(status: string) {
  const map: Record<string, string> = {
    open: 'bg-info-100 text-info-700',
    classifying: 'bg-surface-hover text-default',
    in_progress: 'bg-warning-100 text-warning-700',
    resolved: 'bg-success-100 text-success-700',
    closed: 'bg-surface-hover text-muted',
    escalated: 'bg-danger-100 text-danger-700',
  }
  return map[status] || 'bg-surface-hover text-default'
}

function urgencyBadgeClass(urgency: string) {
  const map: Record<string, string> = {
    normal: 'bg-surface-hover text-default',
    high: 'bg-warning-100 text-warning-700',
    urgent: 'bg-warning-100 text-warning-700',
    critical: 'bg-danger-100 text-danger-700',
  }
  return map[urgency] || 'bg-surface-hover text-default'
}

function emotionClass(emotion: string) {
  const map: Record<string, string> = {
    neutral: 'text-muted', dissatisfied: 'text-warning-600',
    angry: 'text-danger-600', furious: 'text-danger-700 font-medium',
  }
  return map[emotion] || 'text-muted'
}

function senderTypeClass(type: string) {
  const map: Record<string, string> = {
    customer: 'text-info-600', agent: 'text-success-600',
    system: 'text-muted', supervisor: 'text-primary-600',
  }
  return map[type] || 'text-muted'
}

function followupStatusClass(status: string) {
  const map: Record<string, string> = {
    pending: 'bg-warning-100 text-warning-700',
    in_progress: 'bg-info-100 text-info-700',
    done: 'bg-success-100 text-success-700',
    skipped: 'bg-surface-hover text-muted',
  }
  return map[status] || 'bg-surface-hover text-muted'
}

function followupStatusLabel(status: string) {
  const keys = ['pending', 'in_progress', 'done', 'skipped']
  return keys.includes(status) ? t(`misc.complaint.followupStatus.${status}`) : status
}

async function loadComplaints() {
  try {
    const params: Record<string, any> = {
      page: currentPage.value,
      page_size: pageSize.value,
    }
    if (filters.value.status) params.status = filters.value.status
    if (filters.value.category) params.category = filters.value.category
    if (filters.value.urgency) params.urgency = filters.value.urgency
    if (filters.value.keyword) params.keyword = filters.value.keyword
    const data = await complaintAPI.listComplaints(params)
    complaints.value = data.items
    total.value = data.total
  } catch (e: any) {
    console.error('加载投诉列表失败:', e)
  }
}

function resetFilters() {
  filters.value = { status: '', category: '', urgency: '', keyword: '' }
  handleSearch('')
}

async function openDetail(row: any) {
  try {
    detail.value = await complaintAPI.getComplaint(row.complaint_id)
  } catch (e: any) {
    alert(e.message || t('misc.complaint.detailLoadFailed'))
  }
}

onMounted(() => { loadComplaints() })
</script>
