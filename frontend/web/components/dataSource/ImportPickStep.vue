<template>
  <div>
    <!-- 连接器信息：下拉可切换 + 新建连接器 -->
    <div class="flex items-center gap-2 flex-wrap mb-3.5">
      <svg class="w-5 h-5 text-muted shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
        <path stroke-linecap="round" stroke-linejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 5.625c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125"/>
      </svg>
      <BaseSelect
        :model-value="connectorId ?? ''"
        size="sm"
        class="w-56"
        data-test="pick-connector-select"
        :aria-label="$t('saasTenant.dataSource.wizard.dbCardTitle')"
        @update:model-value="onConnectorChange"
      >
        <option v-for="c in connectors" :key="c.id" :value="c.id">{{ c.name }}</option>
      </BaseSelect>
      <BaseBadge v-if="currentConnector" intent="info" class="shrink-0">{{ dbTypeLabel(currentConnector.db_type) }}</BaseBadge>
      <span v-if="currentConnector" class="text-xs text-muted truncate">
        {{ currentConnector.host }}:{{ currentConnector.port }} / {{ currentConnector.database_name }}
      </span>
      <span class="flex-1"></span>
      <BaseButton intent="secondary" size="sm" data-test="pick-create-connector" @click="emit('create-connector')">
        {{ $t('saasTenant.dataSource.wizard.newConnectorBtn') }}
      </BaseButton>
    </div>

    <!-- 选表工具栏：搜索（表名/注释） + 全选未导入 + 已选计数 -->
    <div class="flex items-center gap-2 mb-3">
      <BaseInput
        v-model="query"
        size="sm"
        class="w-64"
        :placeholder="$t('saasTenant.dataSource.wizard.searchTablesPlaceholder')"
        :aria-label="$t('saasTenant.dataSource.wizard.searchTablesPlaceholder')"
        data-test="pick-search"
      />
      <span class="flex-1"></span>
      <label class="flex items-center gap-1.5 text-[13px] text-default cursor-pointer shrink-0">
        <input
          type="checkbox"
          class="table-checkbox"
          :checked="allFreshSelected"
          data-test="select-all-unimported"
          :aria-label="$t('saasTenant.dataSource.wizard.selectAllUnimported')"
          @change="toggleAllUnimported"
        >
        {{ $t('saasTenant.dataSource.wizard.selectAllUnimported') }}
      </label>
      <span class="text-[13px] text-muted shrink-0" data-test="picked-count">
        {{ $t('saasTenant.dataSource.wizard.pickedCount', { n: picked.length }) }}
      </span>
    </div>

    <div class="table-scroll-wrapper">
      <BaseTable :columns="pickColumns" :data="visibleTables" row-key="table_name" table-fixed data-test="pick-table">
        <template #select_header>
          <input
            type="checkbox"
            class="table-checkbox"
            :checked="allFreshSelected"
            :aria-label="$t('saasTenant.dataSource.wizard.selectAllUnimported')"
            @change="toggleAllUnimported"
          >
        </template>
        <template #select="{ row }">
          <input
            type="checkbox"
            class="table-checkbox"
            :checked="picked.includes(row.table_name)"
            :disabled="row.is_imported"
            :aria-label="row.is_imported
              ? $t('saasTenant.dataSource.wizard.importedAria', { name: row.table_name })
              : $t('saasTenant.dataSource.wizard.pickTableAria', { name: row.table_name })"
            :data-test="'pick-checkbox'"
            @change="toggleTable(row.table_name)"
          >
        </template>
        <template #table_name="{ row }">
          <div class="flex items-baseline gap-2 min-w-0">
            <span class="font-mono text-[13px] shrink-0" :class="row.is_imported ? 'text-gray-400' : 'font-medium text-default'">{{ row.table_name }}</span>
            <span
              v-if="row.comment"
              class="min-w-0 truncate text-[13px]"
              :class="row.is_imported ? 'text-gray-400' : 'text-muted'"
            >{{ row.comment }}</span>
          </div>
        </template>
        <template #row_count="{ row }">
          <span :class="row.is_imported ? 'text-gray-400' : ''">{{ formatRowCount(row.row_count) }}</span>
        </template>
        <template #columns_count="{ row }">
          <span :class="row.is_imported ? 'text-gray-400' : ''">{{ row.columns?.length || 0 }}</span>
        </template>
        <template #status="{ row }">
          <template v-if="row.is_imported">
            <BaseBadge intent="neutral">{{ $t('saasTenant.dataSource.wizard.importedBadge') }}</BaseBadge>
            <span class="text-xs text-gray-400 ml-1">{{ formatDate(row.imported_at) }}</span>
          </template>
        </template>
        <template #empty>
          <span v-if="loading">{{ $t('common.state.loading') }}</span>
          <span v-else>{{ $t('saasTenant.dataSource.wizard.noMatchingTables') }}</span>
        </template>
      </BaseTable>
    </div>
    <div class="text-xs text-muted mt-2">{{ $t('saasTenant.dataSource.wizard.importedTablesHint') }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import { formatDateTime as formatDate } from '@/utils/date'
import type { Connector, RemoteTable } from '@/api/dataSource'
import { dbTypeLabel, formatRowCount } from './wizardTypes'

const { t } = useI18n()

const props = defineProps<{
  connectors: Connector[]
  connectorId: string | null
  tables: RemoteTable[]
  loading: boolean
  picked: string[]
}>()

const emit = defineEmits<{
  'update:connectorId': [id: string]
  'update:picked': [names: string[]]
  'create-connector': []
}>()

const query = ref('')

const currentConnector = computed(() => props.connectors.find(c => c.id === props.connectorId) || null)

// 表名和表注释都可以搜（对照原型 visibleTables）
const visibleTables = computed(() => {
  const kw = query.value.trim().toLowerCase()
  if (!kw) return props.tables
  return props.tables.filter(
    tb => tb.table_name.toLowerCase().includes(kw) || (tb.comment || '').toLowerCase().includes(kw)
  )
})

const allFreshSelected = computed(() => {
  const fresh = visibleTables.value.filter(tb => !tb.is_imported)
  return fresh.length > 0 && fresh.every(tb => props.picked.includes(tb.table_name))
})

function onConnectorChange(id: string) {
  if (id && id !== props.connectorId) emit('update:connectorId', id)
}

function toggleTable(name: string) {
  // 已导入的表复选框禁用；入口判断兜底（键盘等路径）
  if (props.tables.find(tb => tb.table_name === name)?.is_imported) return
  const next = props.picked.includes(name)
    ? props.picked.filter(n => n !== name)
    : [...props.picked, name]
  emit('update:picked', next)
}

// 全选/取消全选只作用于当前筛选下可见且未导入的表
function toggleAllUnimported() {
  const fresh = visibleTables.value.filter(tb => !tb.is_imported)
  if (fresh.length === 0) return
  const freshNames = fresh.map(tb => tb.table_name)
  if (allFreshSelected.value) {
    emit('update:picked', props.picked.filter(n => !freshNames.includes(n)))
  } else {
    emit('update:picked', [...new Set([...props.picked, ...freshNames])])
  }
}

const pickColumns = computed<TableColumn[]>(() => [
  { key: 'select', label: '', width: '40px' },
  { key: 'table_name', label: t('saasTenant.dataSource.wizard.colTableName'), tooltip: (row: Record<string, any>) => row.comment || undefined },
  { key: 'row_count', label: t('saasTenant.dataSource.wizard.colRowCount'), width: '110px', thAlign: 'right', tdAlign: 'right' },
  { key: 'columns_count', label: t('saasTenant.dataSource.wizard.colFieldCount'), width: '84px', thAlign: 'right', tdAlign: 'right' },
  { key: 'status', label: t('saasTenant.dataSource.col.status'), width: '206px' },
])
</script>
