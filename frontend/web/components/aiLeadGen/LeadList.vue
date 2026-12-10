<template>
  <div class="page-container">
    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.campaign_id" size="sm" class="w-44" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.shared.filter.allCampaigns') }}</option>
        <option v-for="opt in campaignOptions" :key="opt.id" :value="opt.id">{{ opt.campaign_name }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.status" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.shared.filter.allStatus') }}</option>
        <option v-for="key in Object.keys(leadStatusMap)" :key="key" :value="key">{{ enumLabel('leadStatus', key) }}</option>
      </BaseSelect>
      <BaseInput v-model="keyword" :placeholder="$t('leadGen.leadList.filter.keywordPlaceholder')" size="sm" class="w-64" @keyup.enter="handleSearch(keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(keyword)">{{ $t('leadGen.shared.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('leadGen.shared.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div ref="scrollContainer" class="flex-1 overflow-y-auto table-scroll-wrapper" @scroll.passive="handleScroll">
      <BaseTable :columns="columns" :data="items" row-key="id" table-fixed>
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #company_name="{ row }">
          <div class="min-w-0">
            <div class="font-medium text-default truncate" :title="row.company_name">{{ row.company_name || '-' }}</div>
            <div v-if="row.website" class="text-xs text-muted truncate" :title="row.website">{{ row.website }}</div>
          </div>
        </template>
        <template #country_city="{ row }">
          <span :title="`${row.country || ''}${row.city ? ' / ' + row.city : ''}`">
            {{ [row.country, row.city].filter(Boolean).join(' / ') || '-' }}
          </span>
        </template>
        <template #industry="{ row }">{{ row.industry || '-' }}</template>
        <template #source="{ row }">
          <span class="text-xs truncate block" :title="row.source">{{ row.source || '-' }}</span>
        </template>
        <template #score="{ row }">
          <span class="tabular-nums" :class="scoreClass(row.score)">{{ row.score ?? '-' }}</span>
        </template>
        <template #summary="{ row }">
          <span class="text-xs truncate block" :title="row.summary">{{ row.summary || '-' }}</span>
        </template>
        <template #status="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="leadStatusBadge(row.status).class">
            {{ enumLabel('leadStatus', row.status) }}
          </span>
          <div v-if="row.status === 'rejected' && row.reject_reason" class="text-xs text-muted truncate mt-0.5" :title="row.reject_reason">{{ row.reject_reason }}</div>
        </template>
        <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
        <template #actions="{ row }">
          <div class="flex items-center justify-end gap-1">
            <BaseButton intent="ghost" size="sm" @click="openProfile(row as Lead)">{{ $t('leadGen.leadList.action.profile') }}</BaseButton>
            <BaseButton intent="ghost" size="sm" @click="openDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
          </div>
        </template>
        <template #empty>
          <div v-if="loading" class="flex items-center justify-center gap-2">
            <svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ $t('common.state.loading') }}
          </div>
          <span v-else>{{ $t('leadGen.leadList.empty.noLeads') }}</span>
        </template>
      </BaseTable>
    </div>

    <!-- 底部加载提示（仅手机端） -->
    <div v-if="isMobile" class="py-3 text-center text-xs text-gray-400">
      <span v-if="isLoadingMore">{{ $t('common.state.loading') }}</span>
      <span v-else-if="!hasMore && items.length > 0">{{ $t('common.state.noMore') }}</span>
    </div>

    <!-- Pagination -->
    <BasePagination
      v-if="!isMobile"
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      @change="refresh"
    />

    <!-- Profile Modal -->
    <BaseModal v-model="profileVisible" :title="profileTitle" size="lg">
      <div v-if="profileLoading" class="flex items-center justify-center py-12 text-sm text-muted">
        <svg class="w-5 h-5 animate-spin mr-2" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
        {{ $t('common.state.loading') }}
      </div>
      <p v-else-if="profileMd" class="text-sm text-default whitespace-pre-wrap break-words leading-relaxed">{{ profileMd }}</p>
      <div v-else class="empty-state">{{ $t('leadGen.leadList.profile.empty') }}</div>
      <template #footer>
        <BaseButton intent="secondary" @click="profileVisible = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- Detail Side Panel -->
    <Teleport to="body">
      <div v-if="selected" class="fixed inset-0 z-50 flex justify-end">
        <div class="absolute inset-0 bg-black/30 backdrop-blur-sm" @click="selected = null" />
        <div class="relative w-full max-w-lg bg-surface border-l border-default shadow-xl overflow-y-auto">
          <div class="sticky top-0 z-10 bg-surface border-b border-default px-6 py-4 flex items-center justify-between">
            <h2 class="text-lg font-semibold text-default">{{ $t('leadGen.leadList.detail.title') }}</h2>
            <button @click="selected = null" class="p-1.5 rounded-md text-muted hover:text-default hover:bg-surface-hover transition-colors">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="p-6 space-y-6">
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.shared.section.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div class="col-span-2"><span class="text-muted">{{ $t('leadGen.leadList.detail.companyName') }}</span><span class="text-default font-medium">{{ selected.company_name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadList.detail.countryCity') }}</span><span class="text-default">{{ [selected.country, selected.city].filter(Boolean).join(' / ') || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadList.detail.industry') }}</span><span class="text-default">{{ selected.industry || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadList.detail.employees') }}</span><span class="text-default">{{ selected.employees || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadList.detail.founded') }}</span><span class="text-default">{{ selected.founded || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.leadList.detail.score') }}</span><span class="text-default tabular-nums">{{ selected.score ?? '-' }}</span></div>
                <div>
                  <span class="text-muted">{{ $t('leadGen.shared.label.status') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="leadStatusBadge(selected.status).class">{{ enumLabel('leadStatus', selected.status) }}</span>
                </div>
                <div v-if="selected.reject_reason" class="col-span-2"><span class="text-muted">{{ $t('leadGen.leadList.detail.rejectReason') }}</span><span class="text-default">{{ selected.reject_reason }}</span></div>
                <div class="col-span-2"><span class="text-muted">{{ $t('leadGen.leadList.detail.campaign') }}</span><span class="text-default">{{ selected.campaign_name || '-' }}</span></div>
              </div>
            </div>

            <div v-if="selected.website || selected.source_url">
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.shared.section.links') }}</h3>
              <div class="space-y-2 text-sm">
                <div v-if="selected.website" class="break-all">
                  <span class="text-muted">{{ $t('leadGen.leadList.detail.website') }}</span>
                  <a :href="selected.website" target="_blank" rel="noopener" class="text-primary-600 hover:underline break-all">{{ selected.website }}</a>
                </div>
                <div v-if="selected.source_url" class="break-all">
                  <span class="text-muted">{{ $t('leadGen.shared.label.source') }}</span>
                  <a :href="selected.source_url" target="_blank" rel="noopener" class="text-primary-600 hover:underline break-all">{{ selected.source_url }}</a>
                </div>
              </div>
            </div>

            <div v-if="selected.notes">
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.shared.section.notes') }}</h3>
              <div class="rounded-lg border border-default bg-surface/50 p-4">
                <p class="text-sm text-default whitespace-pre-wrap break-words">{{ selected.notes }}</p>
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
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { aiLeadGenAPI, leadStatusMap, leadStatusBadge, type Lead, type CampaignOption } from '@/api/aiLeadGen'
import { useLeadGenList } from './useLeadGenList'
import { formatShortDateTime as formatDate } from '@/utils/date'

const route = useRoute()
const { t, te } = useI18n()

// 枚举 label：优先走 i18n，未知值回退原值（与 api 层 badgeOf 的 map[value] || value 口径一致）
function enumLabel(prefix: string, value?: string | null): string {
  if (!value) return '-'
  const key = `leadGen.shared.enums.${prefix}.${value}`
  return te(key) ? t(key) : value
}

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'company_name', label: t('leadGen.leadList.column.companyName') },
  { key: 'country_city', label: t('leadGen.leadList.column.countryCity'), width: '150px' },
  { key: 'industry', label: t('leadGen.leadList.column.industry'), width: '110px' },
  { key: 'source', label: t('leadGen.shared.column.source'), width: '110px' },
  { key: 'score', label: t('leadGen.leadList.column.score'), width: '70px' },
  { key: 'summary', label: t('leadGen.leadList.column.summary') },
  { key: 'status', label: t('leadGen.shared.column.status'), width: '100px' },
  { key: 'created_at', label: t('leadGen.shared.column.createdAt'), width: '150px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

const filters = ref<{ campaign_id: string; status: string }>({ campaign_id: '', status: '' })
const keyword = ref('')
const selected = ref<Lead | null>(null)
const campaignOptions = ref<CampaignOption[]>([])

const list = useLeadGenList<Lead>(
  (page, pageSize) => aiLeadGenAPI.listLeads({
    ...filters.value,
    keyword: keyword.value,
    page,
    page_size: pageSize,
  }),
  item => item.id,
)
const {
  isMobile, items, total, currentPage, pageSize, loading, isLoadingMore, hasMore,
  scrollContainer, seqNumber, handleSearch, refresh, handleScroll,
} = list

function scoreClass(score?: number) {
  if (score === null || score === undefined) return 'text-muted'
  if (score >= 70) return 'text-success-600 font-medium'
  if (score >= 40) return 'text-warning-600 font-medium'
  return 'text-muted'
}

function resetFilters() {
  filters.value = { campaign_id: '', status: '' }
  keyword.value = ''
  handleSearch('')
}

function openDetail(row: any) {
  selected.value = row as Lead
}

const profileVisible = ref(false)
const profileLoading = ref(false)
const profileLead = ref<Lead | null>(null)
const profileMd = ref('')

const profileTitle = computed(() => (profileLead.value?.company_name
  ? t('leadGen.leadList.profile.title', { name: profileLead.value.company_name })
  : t('leadGen.leadList.profile.titleFallback')))

async function openProfile(row: Lead) {
  profileLead.value = row
  profileVisible.value = true
  profileLoading.value = true
  profileMd.value = ''
  try {
    const detail = await aiLeadGenAPI.getLeadDetail(row.id)
    profileMd.value = detail.profile_md || ''
    if (detail.summary && profileLead.value) {
      profileLead.value = { ...profileLead.value, summary: detail.summary }
    }
  } catch (e: any) {
    console.error('加载业务综述失败:', e)
    profileMd.value = ''
  } finally {
    profileLoading.value = false
  }
}

onMounted(async () => {
  const cid = route.query.campaign_id
  if (cid) filters.value.campaign_id = String(cid)
  try {
    const res = await aiLeadGenAPI.getCampaignOptions()
    campaignOptions.value = res.items
  } catch (e: any) {
    console.error('加载活动选项失败:', e)
  }
  refresh()
})
</script>
