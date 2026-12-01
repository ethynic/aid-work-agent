<template>
  <div class="page-container">
    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.campaign_id" size="sm" class="w-44" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.shared.filter.allCampaigns') }}</option>
        <option v-for="opt in campaignOptions" :key="opt.id" :value="opt.id">{{ opt.campaign_name }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.confidence" size="sm" class="w-28" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.contactList.filter.allConfidence') }}</option>
        <option v-for="key in Object.keys(confidenceMap)" :key="key" :value="key">{{ enumLabel('confidence', key) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.email_source" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadGen.contactList.filter.allSources') }}</option>
        <option v-for="key in Object.keys(emailSourceMap)" :key="key" :value="key">{{ enumLabel('emailSource', key) }}</option>
      </BaseSelect>
      <BaseInput v-model="keyword" :placeholder="$t('leadGen.contactList.filter.keywordPlaceholder')" size="sm" class="w-56" @keyup.enter="handleSearch(keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(keyword)">{{ $t('leadGen.shared.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('leadGen.shared.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div ref="scrollContainer" class="flex-1 overflow-y-auto table-scroll-wrapper" @scroll.passive="handleScroll">
      <BaseTable :columns="columns" :data="items" row-key="id" table-fixed>
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #name="{ row }">
          <span class="font-medium text-default truncate block" :title="row.name">{{ row.name || '-' }}</span>
        </template>
        <template #title="{ row }">
          <span class="truncate block" :title="row.title">{{ row.title || '-' }}</span>
        </template>
        <template #phone="{ row }">
          <button
            v-if="row.phone"
            class="font-mono text-xs text-primary-600 hover:text-primary-700 hover:underline whitespace-nowrap"
            :title="revealed[row.id] ? $t('leadGen.contactList.phone.hide') : $t('leadGen.contactList.phone.show')"
            @click="togglePhone(row)"
          >{{ revealed[row.id] || row.phone }}</button>
          <span v-else>-</span>
        </template>
        <template #email="{ row }">
          <span class="text-xs break-all whitespace-normal" :title="row.email">{{ row.email || '-' }}</span>
        </template>
        <template #channels="{ row }">
          <div v-if="(row.channels || []).length" class="flex flex-wrap gap-1" :title="channelSummaryText(row.channels)">
            <span
              v-for="ch in row.channels"
              :key="ch.channel + ch.value"
              class="inline-flex items-center px-1.5 py-0.5 rounded-md text-xs font-medium bg-info-100 text-info-700 max-w-[130px]"
              :title="`${enumLabel('channel', ch.channel) || ch.channel}: ${ch.value}`"
            >{{ enumLabel('channel', ch.channel) || ch.channel }}</span>
          </div>
          <span v-else>-</span>
        </template>
        <template #email_function="{ row }">{{ row.email_function || '-' }}</template>
        <template #email_source="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="emailSourceBadge(row.email_source).class">
            {{ enumLabel('emailSource', row.email_source) }}
          </span>
        </template>
        <template #confidence="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="confidenceBadge(row.confidence).class">
            {{ enumLabel('confidence', row.confidence) }}
          </span>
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
          <span v-else>{{ $t('leadGen.contactList.empty.noContacts') }}</span>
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
            <h2 class="text-lg font-semibold text-default">{{ $t('leadGen.contactList.detail.title') }}</h2>
            <button @click="selected = null" class="p-1.5 rounded-md text-muted hover:text-default hover:bg-surface-hover transition-colors">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="p-6 space-y-6">
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.shared.section.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.name') }}</span><span class="text-default font-medium">{{ selected.name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.jobTitle') }}</span><span class="text-default">{{ selected.title || '-' }}</span></div>
                <div class="col-span-2"><span class="text-muted">{{ $t('leadGen.contactList.detail.email') }}</span><span class="text-default break-all">{{ selected.email || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.function') }}</span><span class="text-default">{{ selected.email_function || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.language') }}</span><span class="text-default">{{ selected.language || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.phone') }}</span>
                  <button
                    v-if="selected.phone"
                    class="font-mono text-xs text-primary-600 hover:text-primary-700 hover:underline break-all"
                    :title="revealed[selected.id] ? $t('leadGen.contactList.phone.hide') : $t('leadGen.contactList.phone.show')"
                    @click="togglePhone(selected)"
                  >{{ revealed[selected.id] || selected.phone }}</button>
                  <span v-else class="text-default">-</span>
                </div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.company') }}</span><span class="text-default">{{ selected.company_name || '-' }}</span></div>
              </div>
            </div>

            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.contactList.detail.emailQuality') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <span class="text-muted">{{ $t('leadGen.shared.label.source') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="emailSourceBadge(selected.email_source).class">{{ enumLabel('emailSource', selected.email_source) }}</span>
                </div>
                <div>
                  <span class="text-muted">{{ $t('leadGen.contactList.detail.confidence') }}</span>
                  <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="confidenceBadge(selected.confidence).class">{{ enumLabel('confidence', selected.confidence) }}</span>
                </div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.type') }}</span><span class="text-default">{{ enumLabel('emailType', selected.email_type) }}</span></div>
                <div><span class="text-muted">{{ $t('leadGen.contactList.detail.relevance') }}</span><span class="text-default">{{ enumLabel('relevance', selected.email_relevance) }}</span></div>
              </div>
            </div>

            <div v-if="selected.linkedin">
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadGen.shared.section.links') }}</h3>
              <a :href="selected.linkedin" target="_blank" rel="noopener" class="text-sm text-primary-600 hover:underline break-all">{{ selected.linkedin }}</a>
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
import {
  aiLeadGenAPI, confidenceMap, emailSourceMap,
  emailSourceBadge, confidenceBadge,
  type Contact, type CampaignOption,
} from '@/api/aiLeadGen'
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

// 渠道摘要（tooltip），与 api 层 channelSummary 输出同构，label 走 i18n
function channelSummaryText(channels: Array<{ channel: string; value: string }> | null | undefined): string {
  if (!channels || channels.length === 0) return ''
  return channels.map(ch => `${enumLabel('channel', ch.channel) || ch.channel}: ${ch.value}`).join('\n')
}

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'name', label: t('leadGen.contactList.column.name'), width: '100px' },
  { key: 'title', label: t('leadGen.contactList.column.jobTitle'), width: '140px' },
  { key: 'phone', label: t('leadGen.contactList.column.phone'), width: '130px' },
  { key: 'email', label: t('leadGen.contactList.column.email'), width: '200px' },
  { key: 'channels', label: t('leadGen.contactList.column.channels'), width: '170px' },
  { key: 'email_function', label: t('leadGen.contactList.column.emailFunction'), width: '120px' },
  { key: 'email_source', label: t('leadGen.shared.column.source'), width: '110px' },
  { key: 'confidence', label: t('leadGen.contactList.column.confidence'), width: '80px' },
  { key: 'created_at', label: t('leadGen.shared.column.createdAt'), width: '150px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

const filters = ref<{ campaign_id: string; confidence: string; email_source: string }>({ campaign_id: '', confidence: '', email_source: '' })
const keyword = ref('')
const selected = ref<Contact | null>(null)
const campaignOptions = ref<CampaignOption[]>([])

// 已显码的手机号（contact_id -> 明文）。翻页/刷新后保留：同会话已审计过，避免重复写审计日志
const revealed = ref<Record<number, string>>({})
const revealing = ref<Record<number, boolean>>({})

async function togglePhone(row: any) {
  if (revealed.value[row.id]) {
    delete revealed.value[row.id]
    return
  }
  if (revealing.value[row.id]) return
  revealing.value[row.id] = true
  try {
    const res = await aiLeadGenAPI.revealContactPhone(row.id)
    if (res.phone) revealed.value[row.id] = res.phone
  } catch (e: any) {
    console.error('显码失败:', e)
  } finally {
    delete revealing.value[row.id]
  }
}

const list = useLeadGenList<Contact>(
  (page, pageSize) => aiLeadGenAPI.listContacts({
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
  filters.value = { campaign_id: '', confidence: '', email_source: '' }
  keyword.value = ''
  handleSearch('')
}

function openDetail(row: any) {
  selected.value = row as Contact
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
