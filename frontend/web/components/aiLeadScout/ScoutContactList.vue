<template>
  <div class="page-container">
    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4 flex-wrap">
      <BaseSelect v-model="filters.run_id" size="sm" class="w-48" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadScout.filter.allRuns') }}</option>
        <option v-for="opt in runOptions" :key="opt.id" :value="opt.id">{{ runOptionLabel(opt) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.channel" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadScout.filter.allChannels') }}</option>
        <option value="call">{{ $t('leadScout.enums.channel.call') }}</option>
        <option value="email">{{ $t('leadScout.enums.channel.email') }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.status" size="sm" class="w-32" @update:model-value="handleSearch()">
        <option value="">{{ $t('leadScout.filter.allStatus') }}</option>
        <option v-for="key in statusKeys" :key="key" :value="key">{{ enumLabel('status', key) }}</option>
      </BaseSelect>
      <BaseInput v-model="keyword" :placeholder="$t('leadScout.filter.keywordPlaceholder')" size="sm" class="w-56" @keyup.enter="handleSearch(keyword)" />
      <div class="flex-1" />
      <!-- 导出：按当前筛选条件全量导出 xlsx（流式生成不设上限），原生直链下载 -->
      <BaseButton size="sm" intent="secondary" :disabled="exporting" @click="exportLeads">
        <span
          v-if="exporting"
          class="inline-block w-3 h-3 mr-1 border-2 border-current border-t-transparent rounded-full animate-spin align-[-2px]"
        ></span>
        {{ exporting ? $t('leadScout.export.exporting') : $t('leadScout.export.button') }}
      </BaseButton>
      <BaseButton size="sm" @click="handleSearch(keyword)">{{ $t('leadScout.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('leadScout.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div ref="scrollContainer" class="flex-1 overflow-y-auto table-scroll-wrapper" @scroll.passive="handleScroll">
      <BaseTable :columns="columns" :data="items" row-key="id" table-fixed>
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #company_name="{ row }">
          <span class="font-medium text-default truncate block" :title="row.company_name">{{ row.company_name || '-' }}</span>
        </template>
        <template #contact_name="{ row }">
          <span class="truncate block" :title="row.contact_name">{{ row.contact_name || '-' }}</span>
        </template>
        <template #title="{ row }">
          <span class="truncate block" :title="row.title">{{ row.title || '-' }}</span>
        </template>
        <template #value="{ row }">
          <!-- 电话坐标：掩码显示，点击显码（每次显码落审计）；邮箱坐标直接展示 -->
          <button
            v-if="row.channel === 'call' && row.value"
            class="font-mono text-xs text-primary-600 hover:text-primary-700 hover:underline whitespace-nowrap"
            :title="revealed[row.id] ? $t('leadScout.phone.hide') : $t('leadScout.phone.show')"
            @click="togglePhone(row)"
          >{{ revealed[row.id] || row.value }}</button>
          <span v-else-if="row.value" class="text-xs break-all whitespace-normal" :title="row.value">{{ row.value }}</span>
          <span v-else>-</span>
        </template>
        <template #phone_type="{ row }">
          <span v-if="row.channel === 'call' && row.phone_type">{{ enumLabel('phoneType', row.phone_type) }}</span>
          <span v-else>-</span>
        </template>
        <template #status="{ row }">
          <span
            class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium"
            :class="scoutStatusColors[row.status] || 'bg-gray-100 text-gray-600'"
          >{{ enumLabel('status', row.status) }}</span>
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
          <span v-else>{{ $t('leadScout.empty.noContacts') }}</span>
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
            <h2 class="text-lg font-semibold text-default">{{ $t('leadScout.detail.title') }}</h2>
            <button @click="selected = null" class="p-1.5 rounded-md text-muted hover:text-default hover:bg-surface-hover transition-colors">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <div class="p-6 space-y-6">
            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadScout.detail.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div class="col-span-2"><span class="text-muted">{{ $t('leadScout.detail.company') }}</span><span class="text-default font-medium">{{ selected.company_name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.contact') }}</span><span class="text-default">{{ selected.contact_name || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.jobTitle') }}</span><span class="text-default">{{ selected.title || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.industry') }}</span><span class="text-default">{{ selected.industry || '-' }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.region') }}</span><span class="text-default">{{ regionText(selected) }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.channelLabel') }}</span><span class="text-default">{{ enumLabel('channel', selected.channel) }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.value') }}</span>
                  <button
                    v-if="selected.channel === 'call' && selected.value"
                    class="font-mono text-xs text-primary-600 hover:text-primary-700 hover:underline break-all"
                    :title="revealed[selected.id] ? $t('leadScout.phone.hide') : $t('leadScout.phone.show')"
                    @click="togglePhone(selected)"
                  >{{ revealed[selected.id] || selected.value }}</button>
                  <span v-else class="text-default break-all">{{ selected.value || '-' }}</span>
                </div>
                <div v-if="selected.channel === 'call' && selected.phone_type"><span class="text-muted">{{ $t('leadScout.detail.phoneType') }}</span><span class="text-default">{{ enumLabel('phoneType', selected.phone_type) }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.verifyStatus') }}</span><span class="text-default">{{ enumLabel('status', selected.status) }}</span></div>
              </div>
            </div>

            <div>
              <h3 class="text-sm font-medium text-muted mb-3 uppercase tracking-wider">{{ $t('leadScout.detail.evidenceSection') }}</h3>
              <div class="grid grid-cols-2 gap-3 text-sm">
                <div><span class="text-muted">{{ $t('leadScout.detail.source') }}</span><span class="text-default">{{ enumLabel('source', selected.source) }}</span></div>
                <div><span class="text-muted">{{ $t('leadScout.detail.confidence') }}</span><span class="text-default">{{ enumLabel('confidence', selected.confidence) }}</span></div>
                <div class="col-span-2" v-if="selected.source_url">
                  <span class="text-muted block mb-1">{{ $t('leadScout.detail.sourceUrl') }}</span>
                  <a :href="selected.source_url" target="_blank" rel="noopener" class="text-sm text-primary-600 hover:underline break-all">{{ selected.source_url }}</a>
                </div>
                <div class="col-span-2" v-if="selected.evidence">
                  <span class="text-muted block mb-1">{{ $t('leadScout.detail.excerpt') }}</span>
                  <div class="rounded-lg border border-default bg-surface/50 p-4">
                    <p class="text-sm text-default whitespace-pre-wrap break-words">{{ selected.evidence }}</p>
                  </div>
                </div>
                <div class="col-span-2" v-if="selected.status_note">
                  <span class="text-muted block mb-1">{{ $t('leadScout.detail.statusNote') }}</span>
                  <p class="text-sm text-default">{{ selected.status_note }}</p>
                </div>
                <div class="col-span-2" v-if="selected.notes">
                  <span class="text-muted block mb-1">{{ $t('leadScout.detail.notes') }}</span>
                  <p class="text-sm text-default whitespace-pre-wrap break-words">{{ selected.notes }}</p>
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
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { useRoute } from 'vue-router'
import { downloadViaTicket } from '@/utils/download'
import { leadScoutAPI, scoutStatusColors, type ScoutContact, type ScoutRun } from '@/api/leadScout'
import { useLeadGenList } from '@/components/aiLeadGen/useLeadGenList'
import { formatShortDateTime as formatDate } from '@/utils/date'

const { t, te } = useI18n()

// 枚举 label：优先走 i18n，未知值回退原值（与 aiLeadGen 组件同口径）
function enumLabel(prefix: string, value?: string | null): string {
  if (!value) return '-'
  const key = `leadScout.enums.${prefix}.${value}`
  return te(key) ? t(key) : value
}

const statusKeys = ['ready', 'needs_verification', 'suppressed', 'company_cap']

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'company_name', label: t('leadScout.column.company'), width: '180px' },
  { key: 'contact_name', label: t('leadScout.column.contact'), width: '100px' },
  { key: 'title', label: t('leadScout.column.jobTitle'), width: '120px' },
  { key: 'value', label: t('leadScout.column.value'), width: '150px' },
  { key: 'phone_type', label: t('leadScout.column.phoneType'), width: '80px' },
  { key: 'status', label: t('leadScout.column.status'), width: '96px' },
  { key: 'created_at', label: t('leadScout.column.importedAt'), width: '150px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

const filters = ref<{ run_id: string; channel: string; status: string }>({ run_id: '', channel: '', status: '' })
const keyword = ref('')
const selected = ref<ScoutContact | null>(null)
const runOptions = ref<ScoutRun[]>([])

function runOptionLabel(run: ScoutRun): string {
  const label = run.label || run.campaign
  const when = run.created_at ? `（${formatDate(run.created_at)}）` : ''
  return `${label}${when}`
}

function regionText(row: ScoutContact): string {
  return [row.country, row.city].filter(Boolean).join(' / ') || '-'
}

// 已显码的电话（contact_id -> 明文）。翻页/刷新后保留：同会话已审计过，避免重复写审计日志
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
    const res = await leadScoutAPI.revealContactPhone(row.id)
    if (res.phone) revealed.value[row.id] = res.phone
  } catch (e: any) {
    console.error('前端日志：显码失败', e)
  } finally {
    delete revealing.value[row.id]
  }
}

async function openDetail(row: any) {
  // 列表行不带 evidence/notes，详情接口补全（含证据摘录与来源链接）
  try {
    selected.value = await leadScoutAPI.getContactDetail(row.id)
  } catch (e: any) {
    console.error('前端日志：加载详情失败', e)
    selected.value = row
  }
}

const list = useLeadGenList<ScoutContact>(
  (page, pageSize) => leadScoutAPI.listContacts({
    ...filters.value,
    keyword: keyword.value,
    page,
    page_size: pageSize,
  }),
  (item) => item.id,
)
const { items, total, currentPage, pageSize, loading, isLoadingMore, isMobile, hasMore, scrollContainer, seqNumber, handleSearch, handleScroll, refresh, loadMore, handlePageChange } = list

function resetFilters() {
  filters.value = { run_id: '', channel: '', status: '' }
  keyword.value = ''
  handleSearch('')
}

// 导出（防重复提交守卫：票据换签 + 原生下载全链路期间禁点）
const exporting = ref(false)
async function exportLeads() {
  if (exporting.value) return
  exporting.value = true
  try {
    const params: Record<string, string> = {}
    if (filters.value.run_id) params.run_id = filters.value.run_id
    if (filters.value.channel) params.channel = filters.value.channel
    if (filters.value.status) params.status = filters.value.status
    if (keyword.value) params.keyword = keyword.value
    await downloadViaTicket('/api/lead-scout/contacts/export', t('leadScout.export.filename'), params)
  } catch (e: any) {
    console.error('前端日志：寻客记录导出失败', e)
    alert(e?.message || t('leadScout.export.failed'))
  } finally {
    exporting.value = false
  }
}

onMounted(async () => {
  // 对话回复中的跳转链接带 run_id（如 ?run_id=3）：预置批次过滤，直达最新一批导入结果
  const route = useRoute()
  const queryRunId = route.query.run_id
  if (queryRunId) filters.value.run_id = String(queryRunId)
  try {
    const res = await leadScoutAPI.listRuns({ page: 1, page_size: 50 })
    runOptions.value = res.items
  } catch (e: any) {
    console.error('前端日志：加载寻客批次失败', e)
  }
  refresh()
})

defineExpose({ handleSearch, refresh, loadMore, handlePageChange })
</script>
