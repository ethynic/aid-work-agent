<template>
  <div class="page-container">
    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.campaign_id" size="sm" class="w-44" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.shared.filter.allCampaigns') }}</option>
        <option v-for="opt in campaignOptions" :key="opt.id" :value="opt.id">{{ opt.campaign_name }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.intent" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.replyList.filter.allIntents') }}</option>
        <option v-for="key in Object.keys(intentMap)" :key="key" :value="key">{{ enumLabel('intent', key) }}</option>
      </BaseSelect>
      <BaseInput v-model="keyword" :placeholder="$t('leadGen.replyList.filter.keywordPlaceholder')" size="sm" class="w-56" @keyup.enter="handleSearch(keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(keyword)">{{ $t('leadGen.shared.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('leadGen.shared.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div ref="scrollContainer" class="flex-1 overflow-y-auto table-scroll-wrapper" @scroll.passive="handleScroll">
      <BaseTable :columns="columns" :data="items" row-key="id" table-fixed>
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #from_addr="{ row }">
          <span class="text-xs break-all whitespace-normal" :title="row.from_addr">{{ row.from_addr || '-' }}</span>
        </template>
        <template #subject="{ row }">
          <span class="truncate block" :title="row.subject">{{ row.subject || '-' }}</span>
        </template>
        <template #intent="{ row }">
          <span v-if="row.intent" class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="intentBadge(row.intent).class">
            {{ enumLabel('intent', row.intent) }}
          </span>
          <span v-else class="text-muted">-</span>
        </template>
        <template #intent_summary="{ row }">
          <span class="truncate block" :title="row.intent_summary">{{ row.intent_summary || '-' }}</span>
        </template>
        <template #notified="{ row }">{{ row.notified ? $t('leadGen.replyList.notified.yes') : $t('leadGen.replyList.notified.no') }}</template>
        <template #received_at="{ row }">{{ row.received_at ? formatDate(row.received_at) : '-' }}</template>
        <template #actions="{ row }">
          <div class="flex items-center justify-end gap-1">
            <BaseButton intent="ghost" size="sm" @click="openBody(row)">{{ $t('leadGen.replyList.action.body') }}</BaseButton>
          </div>
        </template>
        <template #empty>
          <div v-if="loading" class="flex items-center justify-center gap-2">
            <svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ $t('common.state.loading') }}
          </div>
          <span v-else>{{ $t('leadGen.replyList.empty.noReplies') }}</span>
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

    <MessageBodyModal v-model="showBodyModal" kind="reply" :record-id="bodyRecordId" />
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
import MessageBodyModal from './MessageBodyModal.vue'
import { aiLeadGenAPI, intentMap, intentBadge, type ReplyRecord, type CampaignOption } from '@/api/aiLeadGen'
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
  { key: 'from_addr', label: t('leadGen.replyList.column.fromAddr'), width: '200px' },
  { key: 'subject', label: t('leadGen.shared.column.subject') },
  { key: 'intent', label: t('leadGen.replyList.column.intent'), width: '100px' },
  { key: 'intent_summary', label: t('leadGen.replyList.column.intentSummary'), width: '220px' },
  { key: 'notified', label: t('leadGen.replyList.column.notified'), width: '80px' },
  { key: 'received_at', label: t('leadGen.replyList.column.receivedAt'), width: '150px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

const filters = ref<{ campaign_id: string; intent: string }>({ campaign_id: '', intent: '' })
const keyword = ref('')
const campaignOptions = ref<CampaignOption[]>([])
const showBodyModal = ref(false)
const bodyRecordId = ref<number | null>(null)

const list = useLeadGenList<ReplyRecord>(
  (page, pageSize) => aiLeadGenAPI.listReplies({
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
  filters.value = { campaign_id: '', intent: '' }
  keyword.value = ''
  handleSearch('')
}

function openBody(row: any) {
  bodyRecordId.value = (row as ReplyRecord).id
  showBodyModal.value = true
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
