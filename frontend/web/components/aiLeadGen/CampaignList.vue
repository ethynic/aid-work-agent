<template>
  <div class="page-container">
    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.status" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.shared.filter.allStatus') }}</option>
        <option v-for="key in Object.keys(campaignStatusMap)" :key="key" :value="key">{{ enumLabel('campaignStatus', key) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.send_mode" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.campaignList.filter.allModes') }}</option>
        <option v-for="key in Object.keys(sendModeMap)" :key="key" :value="key">{{ enumLabel('sendMode', key) }}</option>
      </BaseSelect>
      <BaseInput v-model="keyword" :placeholder="$t('leadGen.campaignList.filter.keywordPlaceholder')" size="sm" class="w-64" @keyup.enter="handleSearch(keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(keyword)">{{ $t('leadGen.shared.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('leadGen.shared.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div ref="scrollContainer" class="flex-1 overflow-y-auto table-scroll-wrapper" @scroll.passive="handleScroll">
      <BaseTable :columns="columns" :data="items" row-key="id" table-fixed>
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #campaign_name="{ row }">
          <span class="font-medium text-default truncate block" :title="row.campaign_name">{{ row.campaign_name || '-' }}</span>
        </template>
        <template #target_region="{ row }">{{ row.target_region || '-' }}</template>
        <template #send_mode="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="sendModeBadge(row.send_mode).class">
            {{ enumLabel('sendMode', row.send_mode) }}
          </span>
        </template>
        <template #status="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="campaignStatusBadge(row.status).class">
            {{ enumLabel('campaignStatus', row.status) }}
          </span>
        </template>
        <template #daily_limit="{ row }">
          <span class="tabular-nums">{{ row.daily_limit ?? '-' }}</span>
        </template>
        <template #reply_mailbox="{ row }">
          <span class="text-xs break-all whitespace-normal" :title="row.reply_mailbox">{{ row.reply_mailbox || '-' }}</span>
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
          <span v-else>{{ $t('leadGen.campaignList.empty.noCampaigns') }}</span>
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

    <!-- Detail Side Panel -->
    <Teleport to="body">
      <div v-if="selected" class="fixed inset-0 z-50 flex justify-end">
        <div class="absolute inset-0 bg-black/30 backdrop-blur-sm" @click="selected = null" />
        <div class="relative w-full max-w-lg bg-surface border-l border-default shadow-xl overflow-y-auto">
          <div class="sticky top-0 z-10 bg-surface border-b border-default px-6 py-4 flex items-center justify-between">
            <h2 class="text-lg font-semibold text-default">{{ $t('leadGen.campaignList.detail.title') }}</h2>
            <button @click="selected = null" class="p-1.5 rounded-md text-muted hover:text-default hover:bg-surface-hover transition-colors">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="p-6 space-y-6">
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.shared.section.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div class="col-span-2"><span class="text-muted">{{ $t('leadGen.campaignList.detail.name') }}</span><span class="text-default font-medium">{{ selected.campaign_name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.campaignList.detail.targetRegion') }}</span><span class="text-default">{{ selected.target_region || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.campaignList.detail.dailyLimit') }}</span><span class="text-default tabular-nums">{{ selected.daily_limit ?? '-' }}</span></div>
                <div>
                  <span class="text-muted">{{ $t('leadGen.campaignList.detail.sendMode') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="sendModeBadge(selected.send_mode).class">{{ enumLabel('sendMode', selected.send_mode) }}</span>
                </div>
                <div>
                  <span class="text-muted">{{ $t('leadGen.shared.label.status') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="campaignStatusBadge(selected.status).class">{{ enumLabel('campaignStatus', selected.status) }}</span>
                </div>
                <div class="col-span-2"><span class="text-muted">{{ $t('leadGen.campaignList.detail.replyMailbox') }}</span><span class="text-default break-all">{{ selected.reply_mailbox || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.campaignList.detail.mailboxLevel') }}</span><span class="text-default">{{ selected.send_mailbox_level === 'tenant' ? $t('leadGen.campaignList.mailboxLevel.tenant') : selected.send_mailbox_level === 'user' ? $t('leadGen.campaignList.mailboxLevel.user') : (selected.send_mailbox_level || '-') }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.campaignList.detail.createdAt') }}</span><span class="text-default">{{ formatDateTime(selected.created_at) }}</span></div>
                <div v-if="selected.scheduler_task_id" class="col-span-2"><span class="text-muted">{{ $t('leadGen.campaignList.detail.schedulerTask') }}</span><span class="text-default break-all text-xs">{{ selected.scheduler_task_id }}</span></div>
              </div>
            </div>

            <div v-if="selected.brief">
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.campaignList.section.brief') }}</h3>
              <div class="rounded-lg border border-default bg-surface/50 p-4">
                <p class="text-sm text-default whitespace-pre-wrap break-words">{{ selected.brief }}</p>
              </div>
            </div>

            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.campaignList.section.related') }}</h3>
              <div class="flex flex-wrap gap-2">
                <BaseButton intent="secondary" size="sm" @click="goRelated('leads')">{{ $t('leadGen.campaignList.related.viewLeads') }}</BaseButton>
                <BaseButton intent="secondary" size="sm" @click="goRelated('contacts')">{{ $t('leadGen.campaignList.related.viewContacts') }}</BaseButton>
                <BaseButton intent="secondary" size="sm" @click="goRelated('emails')">{{ $t('leadGen.campaignList.related.viewEmails') }}</BaseButton>
                <BaseButton intent="secondary" size="sm" @click="goRelated('replies')">{{ $t('leadGen.campaignList.related.viewReplies') }}</BaseButton>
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
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { aiLeadGenAPI, campaignStatusMap, sendModeMap, campaignStatusBadge, sendModeBadge, type Campaign } from '@/api/aiLeadGen'
import { useLeadGenList } from './useLeadGenList'
import { formatShortDateTime as formatDate, formatDateTime } from '@/utils/date'

const route = useRoute()
const router = useRouter()
const { t, te } = useI18n()

// 枚举 label：优先走 i18n，未知值回退原值（与 api 层 badgeOf 的 map[value] || value 口径一致）
function enumLabel(prefix: string, value?: string | null): string {
  if (!value) return '-'
  const key = `leadGen.shared.enums.${prefix}.${value}`
  return te(key) ? t(key) : value
}

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'campaign_name', label: t('leadGen.campaignList.column.name') },
  { key: 'target_region', label: t('leadGen.campaignList.column.targetRegion'), width: '120px' },
  { key: 'send_mode', label: t('leadGen.campaignList.column.sendMode'), width: '90px' },
  { key: 'status', label: t('leadGen.shared.column.status'), width: '110px' },
  { key: 'daily_limit', label: t('leadGen.campaignList.column.dailyLimit'), width: '70px' },
  { key: 'reply_mailbox', label: t('leadGen.campaignList.column.replyMailbox'), width: '180px' },
  { key: 'created_at', label: t('leadGen.shared.column.createdAt'), width: '150px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

const filters = ref({ status: '', send_mode: '' })
const keyword = ref('')
const selected = ref<Campaign | null>(null)

const list = useLeadGenList<Campaign>(
  (page, pageSize) => aiLeadGenAPI.listCampaigns({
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

function resetFilters() {
  filters.value = { status: '', send_mode: '' }
  keyword.value = ''
  handleSearch('')
}

function openDetail(row: any) {
  selected.value = row as Campaign
}

function goRelated(path: string) {
  if (!selected.value) return
  const tenantId = route.params.tenant_id
  router.push(`/t/${tenantId}/ai-lead-gen/${path}?campaign_id=${selected.value.id}`)
  selected.value = null
}

onMounted(() => {
  refresh()
})
</script>
