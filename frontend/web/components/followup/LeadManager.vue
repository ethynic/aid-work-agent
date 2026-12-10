<template>
  <div class="page-container">
    <!-- Header -->
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <h2 class="m-0 text-lg">{{ $t('leadGen.leadManager.title') }}</h2>
        <p class="text-sm text-muted mt-0.5 hidden sm:block">{{ $t('leadGen.leadManager.subtitle') }}</p>
      </div>
      <div class="page-toolbar-right">
        <BaseButton intent="secondary" @click="showImportDialog = true">{{ $t('leadGen.leadManager.actions.import') }}</BaseButton>
        <BaseButton intent="secondary" @click="handleExport">{{ $t('leadGen.leadManager.actions.export') }}</BaseButton>
        <BaseButton @click="openAddModal">{{ $t('leadGen.leadManager.actions.addLead') }}</BaseButton>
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
        <div v-if="stat.subtext" class="text-xs text-muted mt-2">{{ stat.subtext }}</div>
      </div>
    </div>

    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.stage" size="sm" class="w-32">
        <option value="">{{ $t('leadGen.leadManager.filter.allStages') }}</option>
        <option v-for="(label, key) in stageLabels" :key="key" :value="key">{{ label }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.status" size="sm" class="w-28">
        <option value="">{{ $t('leadGen.leadManager.filter.allStatus') }}</option>
        <option value="active">{{ $t('leadGen.leadManager.filter.active') }}</option>
        <option value="converted">{{ $t('leadGen.leadManager.filter.converted') }}</option>
        <option value="lost">{{ $t('leadGen.leadManager.filter.lost') }}</option>
      </BaseSelect>
      <BaseInput v-model="filters.keyword" :placeholder="$t('leadGen.leadManager.filter.searchPlaceholder')" size="sm" class="w-64" @keyup.enter="handleSearch(filters.keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(filters.keyword)">{{ $t('leadGen.shared.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('leadGen.shared.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div class="table-scroll-wrapper">
      <BaseTable :columns="columns" :data="leads" row-key="lead_id">
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #company_name="{ row }">
          <div>
            <div class="font-medium text-default">{{ row.company_name || '-' }}</div>
            <div v-if="row.industry" class="text-xs text-muted mt-0.5">{{ row.industry }}</div>
          </div>
        </template>
        <template #contact_name="{ row }">{{ row.contact_name || '-' }}</template>
        <template #phone="{ row }">{{ row.phone || '-' }}</template>
        <template #stage="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="stageBadgeClass(row.stage)">
            {{ stageLabels[row.stage as keyof typeof stageLabels] || row.stage }}
          </span>
        </template>
        <template #score="{ row }">
          <div class="flex items-center gap-1.5">
            <div class="w-12 h-1.5 rounded-full bg-gray-200 overflow-hidden">
              <div class="h-full rounded-full transition-all" :class="scoreBarClass(row.score)" :style="{ width: `${Math.min(row.score, 100)}%` }" />
            </div>
            <span class="text-xs text-muted tabular-nums">{{ row.score }}</span>
          </div>
        </template>
        <template #next_followup_at="{ row }">
          <span v-if="isOverdue(row.next_followup_at)" class="text-danger-500 font-medium text-xs">{{ $t('leadGen.leadManager.table.overdue') }}</span>
          <span v-else class="text-xs text-muted">{{ formatDate(row.next_followup_at) }}</span>
        </template>
        <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
        <template #actions="{ row }">
          <div class="flex items-center justify-end gap-1">
            <BaseButton intent="ghost" size="sm" @click="openDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
            <BaseButton intent="danger" size="sm" :disabled="deletingLead" @click="confirmDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </template>
        <template #empty>
          <div v-if="loading" class="flex items-center justify-center gap-2">
            <svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ $t('common.state.loading') }}
          </div>
          <span v-else>{{ $t('leadGen.leadManager.empty.noData') }}</span>
        </template>
      </BaseTable>
    </div>

    <!-- Pagination -->
    <BasePagination
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      @change="loadLeads"
    />

    <!-- Add Lead Modal -->
    <BaseModal v-model="showAddModal" :title="$t('leadGen.leadManager.actions.addLead')" size="lg" mode="create">
      <div class="grid grid-cols-2 gap-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.shared.field.companyName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="newLead.company_name" :placeholder="$t('leadGen.leadManager.form.phCompanyName')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.shared.field.contactName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="newLead.contact_name" :placeholder="$t('leadGen.leadManager.form.phContactName')" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.leadManager.fields.phone') }}</label>
          <BaseInput v-model="newLead.phone" :placeholder="$t('leadGen.leadManager.form.phPhone')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.leadManager.fields.email') }}</label>
          <BaseInput v-model="newLead.email" :placeholder="$t('leadGen.leadManager.form.phEmail')" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.leadManager.fields.industry') }}</label>
          <BaseInput v-model="newLead.industry" :placeholder="$t('leadGen.leadManager.form.phIndustry')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.leadManager.fields.region') }}</label>
          <BaseInput v-model="newLead.region" :placeholder="$t('leadGen.leadManager.form.phRegion')" />
        </div>
      </div>
      <div class="mt-4">
        <label class="text-sm text-muted mb-1 block">{{ $t('leadGen.leadManager.fields.notes') }}</label>
        <textarea v-model="newLead.description" rows="2" class="w-full text-sm rounded-lg border border-default bg-surface text-default px-3 py-2 outline-none focus:ring-1 focus:ring-primary-600 resize-none" />
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showAddModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="submitting" @click="handleAddLead">{{ submitting ? $t('leadGen.leadManager.form.adding') : $t('leadGen.leadManager.form.confirmAdd') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- Detail Side Panel -->
    <Teleport to="body">
      <div v-if="selectedLead" class="fixed inset-0 z-50 flex justify-end">
        <div class="absolute inset-0 bg-black/30 backdrop-blur-sm" @click="selectedLead = null" />
        <div class="relative w-full max-w-lg bg-surface border-l border-default shadow-xl overflow-y-auto">
          <div class="sticky top-0 z-10 bg-surface border-b border-default px-6 py-4 flex items-center justify-between">
            <h2 class="text-lg font-semibold text-default">{{ $t('leadGen.leadManager.detail.title') }}</h2>
            <button @click="selectedLead = null" class="p-1.5 rounded-md text-muted hover:text-default hover:bg-surface-hover transition-colors">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="p-6 space-y-6">
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.leadManager.detail.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div><span class="text-muted">{{ $t('leadGen.leadManager.detail.company') }}</span><span class="text-default font-medium">{{ selectedLead.company_name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadManager.detail.contact') }}</span><span class="text-default">{{ selectedLead.contact_name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadManager.detail.phone') }}</span><span class="text-default">{{ selectedLead.phone || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadManager.detail.email') }}</span><span class="text-default">{{ selectedLead.email || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadManager.detail.industry') }}</span><span class="text-default">{{ selectedLead.industry || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadManager.detail.region') }}</span><span class="text-default">{{ selectedLead.region || '-' }}</span></div>
              </div>
            </div>

            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.leadManager.detail.currentStage') }}</h3>
              <div class="flex items-center gap-1">
                <template v-for="(_label, key) in stageLabels" :key="key">
                  <div class="flex-1 h-2 rounded-full transition-colors" :class="getStagePipelineClass(key, selectedLead.stage)" />
                </template>
              </div>
              <div class="flex items-center mt-2">
                <span class="inline-flex items-center px-2.5 py-1 rounded-md text-xs font-medium" :class="stageBadgeClass(selectedLead.stage)">
                  {{ stageLabels[selectedLead.stage as keyof typeof stageLabels] || selectedLead.stage }}
                </span>
                <span class="ml-2 text-xs text-muted">{{ $t('leadGen.leadManager.detail.scoreOf', { score: selectedLead.score }) }}</span>
              </div>
            </div>

            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.leadManager.detail.stageActions') }}</h3>
              <div class="flex flex-wrap gap-2">
                <BaseButton
                  v-for="(label, key) in stageLabels"
                  :key="key"
                  v-show="key !== selectedLead.stage"
                  intent="secondary"
                  size="sm"
                  :disabled="changingStage"
                  @click="changeStage(key)"
                >
                  {{ label }}
                </BaseButton>
              </div>
            </div>

            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.leadManager.detail.recordsTitle') }}</h3>
              <div v-if="!selectedLead.recent_records?.length" class="text-sm text-muted py-2">{{ $t('leadGen.shared.noFollowupRecords') }}</div>
              <div v-else class="space-y-3">
                <div v-for="rec in selectedLead.recent_records" :key="rec.record_id" class="p-3 rounded-lg border border-default bg-surface/50">
                  <div class="flex items-center justify-between mb-1">
                    <span class="text-xs font-medium text-muted">{{ followupTypeLabels[rec.followup_type as keyof typeof followupTypeLabels] || rec.followup_type }}</span>
                    <span class="text-xs text-muted tabular-nums">{{ formatDate(rec.followup_at) }}</span>
                  </div>
                  <p class="text-sm text-muted">{{ rec.content }}</p>
                  <div v-if="rec.outcome" class="mt-1">
                    <span class="text-xs" :class="outcomeClass(rec.outcome)">{{ outcomeLabels[rec.outcome as keyof typeof outcomeLabels] || rec.outcome }}</span>
                  </div>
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
import { followupAPI, type Lead, type DashboardData } from '@/api/followup'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { usePageContext } from '@/composables/usePageContext'
import { formatShortDateTime as formatDate } from '@/utils/date'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

// 标签映射改为 computed，语言切换时响应式更新
const stageLabels = computed<Record<string, string>>(() => ({
  new: t('leadGen.leadManager.stage.new'), contacting: t('leadGen.leadManager.stage.contacting'), qualified: t('leadGen.leadManager.stage.qualified'),
  proposal: t('leadGen.leadManager.stage.proposal'), negotiation: t('leadGen.leadManager.stage.negotiation'), won: t('leadGen.leadManager.stage.won'), lost: t('leadGen.leadManager.stage.lost'),
}))
const stageOrder = ['new', 'contacting', 'qualified', 'proposal', 'negotiation', 'won', 'lost']
const followupTypeLabels = computed<Record<string, string>>(() => ({
  phone: t('leadGen.shared.followupType.phone'), email: t('leadGen.shared.followupType.email'), visit: t('leadGen.shared.followupType.visit'), wechat: t('leadGen.shared.followupType.wechat'), ai_call: t('leadGen.shared.followupType.aiCall'), other: t('leadGen.shared.followupType.other'),
}))
const outcomeLabels = computed<Record<string, string>>(() => ({
  positive: t('leadGen.shared.outcome.positive'), neutral: t('leadGen.shared.outcome.neutral'), negative: t('leadGen.shared.outcome.negative'), no_response: t('leadGen.leadManager.outcome.noResponse'),
}))

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'company_name', label: t('leadGen.shared.field.companyName'), width: '180px' },
  { key: 'contact_name', label: t('leadGen.shared.field.contactName') },
  { key: 'phone', label: t('leadGen.leadManager.fields.phone') },
  { key: 'stage', label: t('leadGen.leadManager.table.stage') },
  { key: 'score', label: t('leadGen.leadManager.table.score') },
  { key: 'next_followup_at', label: t('leadGen.leadManager.table.nextFollowup') },
  { key: 'created_at', label: t('leadGen.leadManager.table.createdAt') },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

const leads = ref<Lead[]>([])
const total = ref(0)
const submitting = ref(false)
const changingStage = ref(false)
const deletingLead = ref(false)
const showAddModal = ref(false)
const showImportDialog = ref(false)
const selectedLead = ref<Lead | null>(null)
const dashboard = ref<DashboardData | null>(null)

const filters = ref({ stage: '', status: '', keyword: '' })
const newLead = ref<Record<string, string>>({ company_name: '', contact_name: '', phone: '', email: '', industry: '', region: '', description: '' })

const { currentPage, pageSize, loading, seqNumber, handleSearch } =
  usePageContext(async () => { await loadLeads() })

const statsCards = computed(() => {
  const byStage = dashboard.value?.by_stage || {}
  return [
    { key: 'new', label: t('leadGen.leadManager.stage.new'), value: byStage['new'] || 0, subtext: '', iconBg: 'bg-info-100', iconColor: 'text-info-600', iconPath: 'M12 4.5v15m0 0l6.75-6.75M12 19.5l-6.75-6.75' },
    { key: 'contacting', label: t('leadGen.leadManager.stage.contacting'), value: byStage['contacting'] || 0, subtext: '', iconBg: 'bg-warning-100', iconColor: 'text-warning-600', iconPath: 'M20.25 8.511c.884.284 1.5 1.128 1.5 2.097v4.286c0 1.136-.847 2.1-1.98 2.193-.34.027-.68.052-1.02.072v3.091l-3-3c-1.354 0-2.694-.055-4.02-.163a2.115 2.115 0 01-.825-.242m9.345-8.334a2.126 2.126 0 00-.476-.095 48.64 48.64 0 00-8.048 0c-1.131.094-1.976 1.057-1.976 2.192v4.286c0 .837.46 1.58 1.155 1.951m9.345-8.334V6.637c0-1.621-1.152-3.026-2.76-3.235A48.455 48.455 0 0011.25 3c-2.115 0-4.198.137-6.24.402-1.608.209-2.76 1.614-2.76 3.235v6.226c0 1.621 1.152 3.026 2.76 3.235.577.075 1.157.14 1.74.194V21l4.155-4.155' },
    { key: 'won', label: t('leadGen.leadManager.stats.won'), value: byStage['won'] || 0, subtext: '', iconBg: 'bg-success-100', iconColor: 'text-success-600', iconPath: 'M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z' },
    { key: 'total', label: t('leadGen.leadManager.stats.total'), value: dashboard.value?.total_active || 0, subtext: t('leadGen.leadManager.stats.overdueFollowups', { count: dashboard.value?.overdue_followups || 0 }), iconBg: 'bg-gray-100', iconColor: 'text-muted', iconPath: 'M3.75 3v11.25A2.25 2.25 0 006 16.5h2.25M3.75 3h-1.5m1.5 0h16.5m0 0h1.5m-1.5 0v11.25A2.25 2.25 0 0118 16.5h-2.25m-7.5 0h7.5m-7.5 0l-1 3m8.5-3l1 3m0 0l.5 1.5m-.5-1.5h-9.5m0 0l-.5 1.5m.75-9l3-3 2.148 2.148A12.061 12.061 0 0116.5 7.605' },
  ]
})

function stageBadgeClass(stage: string) {
  const map: Record<string, string> = {
    new: 'bg-info-100 text-info-700',
    contacting: 'bg-warning-100 text-warning-700',
    qualified: 'bg-success-100 text-success-700',
    proposal: 'bg-primary-100 text-primary-700',
    negotiation: 'bg-warning-100 text-warning-700',
    won: 'bg-success-100 text-success-700',
    lost: 'bg-danger-100 text-danger-700',
  }
  return map[stage] || 'bg-gray-100 text-muted'
}

function scoreBarClass(score: number) {
  if (score >= 70) return 'bg-success-500'
  if (score >= 40) return 'bg-warning-500'
  return 'bg-gray-300'
}

function getStagePipelineClass(stageKey: string, currentStage: string) {
  const ci = stageOrder.indexOf(currentStage)
  const ki = stageOrder.indexOf(stageKey)
  if (currentStage === 'lost') return ki <= ci ? 'bg-danger-400' : 'bg-gray-200'
  return ki <= ci ? 'bg-primary-600' : 'bg-gray-200'
}

function outcomeClass(outcome: string) {
  const map: Record<string, string> = {
    positive: 'text-success-600',
    neutral: 'text-muted',
    negative: 'text-danger-500',
    no_response: 'text-muted',
  }
  return map[outcome] || 'text-muted'
}

function isOverdue(dateStr?: string) {
  if (!dateStr) return false
  return new Date(dateStr) < new Date()
}

async function loadLeads() {
  try {
    const data = await followupAPI.listLeads({
      ...filters.value,
      page: currentPage.value,
      page_size: pageSize.value,
    })
    leads.value = data.items
    total.value = data.total
  } catch (e: any) {
    console.error('加载线索失败:', e)
  }
}

async function loadDashboard() {
  try {
    dashboard.value = await followupAPI.getDashboard()
  } catch { /* ignore */ }
}

function resetFilters() {
  filters.value = { stage: '', status: '', keyword: '' }
  handleSearch('')
}

function openAddModal() {
  newLead.value = { company_name: '', contact_name: '', phone: '', email: '', industry: '', region: '', description: '' }
  showAddModal.value = true
}

async function handleAddLead() {
  if (submitting.value) return
  if (!newLead.value.company_name && !newLead.value.contact_name) {
    alert(t('leadGen.leadManager.errors.fillRequired'))
    return
  }
  submitting.value = true
  try {
    const userId = localStorage.getItem('userId') || ''
    await followupAPI.createLead({ ...newLead.value, user_id: userId } as any)
    showAddModal.value = false
    loadLeads()
    loadDashboard()
  } catch (e: any) {
    alert(e.message || t('leadGen.leadManager.errors.addFailed'))
  } finally {
    submitting.value = false
  }
}

async function openDetail(lead: any) {
  try {
    selectedLead.value = await followupAPI.getLead(lead.lead_id)
  } catch (e: any) {
    alert(e.message || t('leadGen.leadManager.errors.loadDetailFailed'))
  }
}

async function changeStage(stage: string) {
  if (changingStage.value) return
  if (!selectedLead.value) return
  changingStage.value = true
  try {
    await followupAPI.updateStage(selectedLead.value.lead_id, stage)
    selectedLead.value.stage = stage
    loadLeads()
    loadDashboard()
  } catch (e: any) {
    alert(e.message || t('leadGen.leadManager.errors.changeStageFailed'))
  } finally {
    changingStage.value = false
  }
}

async function confirmDelete(lead: any) {
  if (deletingLead.value) return
  if (!confirm(t('leadGen.leadManager.confirmDeleteLead', { name: lead.company_name || lead.contact_name }))) return
  deletingLead.value = true
  try {
    await followupAPI.deleteLead(lead.lead_id)
    loadLeads()
    loadDashboard()
  } catch (e: any) {
    alert(e.message || t('leadGen.leadManager.errors.deleteFailed'))
  } finally {
    deletingLead.value = false
  }
}

function handleExport() {
  alert(t('leadGen.leadManager.errors.exportWip'))
}

onMounted(() => {
  loadLeads()
  loadDashboard()
  pageSize.value = 20
})
</script>
