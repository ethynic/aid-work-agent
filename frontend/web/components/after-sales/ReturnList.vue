<template>
  <div class="page-container">
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <h2 class="m-0 text-lg">{{ $t('afterSales.page.returnTitle') }}</h2>
        <p class="text-sm text-muted mt-0.5 hidden sm:block">{{ $t('afterSales.page.returnDesc') }}</p>
      </div>
    </div>

    <!-- Filters -->
    <div class="flex items-center gap-3 p-3 rounded-xl bg-surface border border-default mb-4">
      <BaseSelect v-model="filters.status" size="sm" class="w-28">
        <option value="">{{ $t('afterSales.filter.allStatus') }}</option>
        <option v-for="key in returnStatusKeys" :key="key" :value="key">{{ returnStatusLabel(key) }}</option>
      </BaseSelect>
      <BaseSelect v-model="filters.return_type" size="sm" class="w-28">
        <option value="">{{ $t('afterSales.filter.allType') }}</option>
        <option value="return">{{ $t('afterSales.type.return') }}</option>
        <option value="exchange">{{ $t('afterSales.type.exchange') }}</option>
      </BaseSelect>
      <BaseInput v-model="filters.keyword" :placeholder="$t('afterSales.filter.returnSearchPlaceholder')" size="sm" class="w-56" @keyup.enter="handleSearch(filters.keyword)" />
      <div class="flex-1" />
      <BaseButton size="sm" @click="handleSearch(filters.keyword)">{{ $t('afterSales.filter.query') }}</BaseButton>
      <BaseButton size="sm" intent="secondary" @click="resetFilters">{{ $t('afterSales.filter.reset') }}</BaseButton>
    </div>

    <!-- Table -->
    <div class="table-scroll-wrapper">
      <BaseTable :columns="columns" :data="records" row-key="return_id">
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #return_id="{ row }">
          <span class="font-mono text-xs text-muted">{{ row.return_id }}</span>
        </template>
        <template #order_id="{ row }">
          <span class="font-mono text-xs">{{ row.order_id }}</span>
        </template>
        <template #type="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="typeBadgeClass(row.type)">
            {{ row.type === 'return' ? $t('afterSales.type.return') : $t('afterSales.type.exchange') }}
          </span>
        </template>
        <template #reason="{ row }">
          <span class="block max-w-[200px] truncate text-muted">{{ row.reason }}</span>
        </template>
        <template #status="{ row }">
          <span class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium" :class="statusBadgeClass(row.status)">
            {{ returnStatusLabel(row.status) }}
          </span>
        </template>
        <template #refund_amount="{ row }">
          <span v-if="row.refund_amount" class="tabular-nums">¥{{ Number(row.refund_amount).toFixed(2) }}</span>
          <span v-else class="text-muted">-</span>
        </template>
        <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
        <template #empty>
          <div v-if="loading" class="flex items-center justify-center gap-2">
            <svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
            {{ $t('common.state.loading') }}
          </div>
          <span v-else>{{ $t('afterSales.empty.returns') }}</span>
        </template>
      </BaseTable>
    </div>

    <BasePagination
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      @change="loadReturns"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { afterSalesAPI, type ReturnRecord } from '@/api/afterSales'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { usePageContext } from '@/composables/usePageContext'
import { formatShortDateTime as formatDate } from '@/utils/date'

const { t } = useI18n()

// 退换状态为后端存储值，经 i18n key 映射展示；未知值原样返回（业务数据不翻译）
const returnStatusKeys = ['pending', 'approved', 'processing', 'completed', 'rejected']

function returnStatusLabel(value?: string): string {
  const key = String(value || '')
  return returnStatusKeys.includes(key) ? t(`afterSales.returnStatus.${key}`) : key
}

const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'return_id', label: t('afterSales.col.recordId') },
  { key: 'order_id', label: t('afterSales.col.orderId') },
  { key: 'type', label: t('afterSales.col.type') },
  { key: 'reason', label: t('afterSales.col.reason') },
  { key: 'status', label: t('afterSales.col.status') },
  { key: 'refund_amount', label: t('afterSales.col.refundAmount') },
  { key: 'created_at', label: t('afterSales.col.createdAt') },
])

const records = ref<ReturnRecord[]>([])
const total = ref(0)
const filters = ref({ status: '', return_type: '', keyword: '' })

const { currentPage, pageSize, loading, seqNumber, handleSearch } =
  usePageContext(async () => { await loadReturns() })

function typeBadgeClass(type: string) {
  return type === 'return'
    ? 'bg-warning-100 text-warning-700'
    : 'bg-info-100 text-info-700'
}

function statusBadgeClass(status: string) {
  const map: Record<string, string> = {
    pending: 'bg-info-100 text-info-700',
    approved: 'bg-success-100 text-success-700',
    processing: 'bg-warning-100 text-warning-700',
    completed: 'bg-success-100 text-success-700',
    rejected: 'bg-danger-100 text-danger-700',
  }
  return map[status] || 'bg-surface-hover text-default'
}

async function loadReturns() {
  try {
    const params: Record<string, any> = {
      page: currentPage.value,
      page_size: pageSize.value,
    }
    if (filters.value.status) params.status = filters.value.status
    if (filters.value.return_type) params.return_type = filters.value.return_type
    if (filters.value.keyword) params.keyword = filters.value.keyword
    const data = await afterSalesAPI.listReturns(params)
    records.value = data.items
    total.value = data.total
  } catch (e: any) {
    console.error('加载退换货记录失败:', e)
  }
}

function resetFilters() {
  filters.value = { status: '', return_type: '', keyword: '' }
  handleSearch('')
}

onMounted(() => { loadReturns() })
</script>
