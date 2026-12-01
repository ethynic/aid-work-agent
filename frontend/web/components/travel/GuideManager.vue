<template>
  <div class="page-container p-5">
    <div class="page-content flex-1 flex flex-col min-h-0">
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <BaseInput v-model="searchKeyword" :placeholder="$t('travel.common.filterRegion')" size="sm" class="w-80" @keyup.enter="handleSearch(searchKeyword)" />
        <BaseButton size="sm" @click="handleSearch(searchKeyword)">{{ $t('common.button.search') }}</BaseButton>
        <BaseSelect v-model="filterType" size="sm" class="ml-2" @change="handleSearch(searchKeyword)">
          <option value="">{{ $t('travel.guide.filterAllTypes') }}</option>
          <option value="local">{{ $t('travel.guide.type.local') }}</option>
          <option value="national">{{ $t('travel.guide.type.national') }}</option>
          <option value="research">{{ $t('travel.guide.type.research') }}</option>
          <option value="driver_guide">{{ $t('travel.guide.type.driver_guide') }}</option>
        </BaseSelect>
      </div>
      <div class="page-toolbar-right">
        <BaseButton :disabled="batchDeleting || selectedArr.length === 0" intent="danger" @click="handleBatchDelete">{{ $t('travel.action.batchDelete', { count: selectedArr.length }) }}</BaseButton>
        <BaseButton @click="openCreate">{{ $t('travel.guide.addGuide') }}</BaseButton>
        <BaseButton intent="secondary" @click="handleDownloadTemplate">{{ $t('travel.action.downloadTemplate') }}</BaseButton>
        <BaseButton intent="secondary" :disabled="importing" @click="triggerFileInput(fileInput)">
          {{ importing ? $t('travel.action.importing') : $t('travel.action.importExcel') }}
        </BaseButton>
        <BaseButton intent="secondary" @click="handleExport">{{ $t('travel.action.exportExcel') }}</BaseButton>
        <BaseButton intent="secondary" :disabled="uuidImporting" @click="triggerUuidFileInput(uuidFileInput)">
          {{ uuidImporting ? $t('travel.action.uuidImporting') : $t('travel.action.uuidImport') }}
        </BaseButton>
        <input ref="fileInput" type="file" accept=".xlsx" style="display:none" @change="(e: any) => e.target.files[0] && handleImport(e.target.files[0])" />
        <input ref="uuidFileInput" type="file" accept=".xlsx" style="display:none" @change="(e: any) => e.target.files[0] && handleUuidImport(e.target.files[0])" />
      </div>
    </div>

    <div class="table-scroll-wrapper flex-1">
    <BaseTable :columns="columns" :data="pagedItems" row-key="id">
      <!-- 表头全选框 -->
      <template #checkbox_header>
        <input
          type="checkbox"
          :checked="isAllSelected(pagedItems)"
          @change="(e: Event) => toggleAll(pagedItems, (e.target as HTMLInputElement).checked)"
        />
      </template>
      <!-- 行选择框 -->
      <template #checkbox="{ row }">
        <input
          type="checkbox"
          :checked="isSelected(row)"
          @change="() => toggleRow(row)"
        />
      </template>
      <template #index="{ index }">{{ seqNumber(index) }}</template>
      <template #region_name="{ row }">{{ row.region_name || $t('travel.common.regionGeneric') }}</template>
      <template #guide_type="{ row }">{{ row.guide_type_label || row.guide_type }}</template>
      <template #guide_level="{ row }">{{ row.guide_level_label || row.guide_level }}</template>
      <template #billing_method="{ row }">{{ $t(row.billing_method === 'daily' ? 'travel.common.billingDaily' : 'travel.common.billingPerTrip') }}</template>
      <template #daily_rate="{ row }">{{ row.daily_rate || '-' }}</template>
      <template #trip_rate="{ row }">{{ row.trip_rate || '-' }}</template>
      <template #language_premium="{ row }">{{ row.language_premium || '-' }}</template>
      <template #peak_season_multiplier="{ row }">{{ row.peak_season_multiplier || '-' }}</template>
      <template #actions="{ row }">
        <div class="flex gap-2">
          <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openEdit(row)">{{ $t('common.button.edit') }}</BaseButton>
          <BaseButton intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="deletingItem" @click="handleDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
        </div>
      </template>
      <template v-if="loading" #empty>{{ $t('common.state.loading') }}</template>
    </BaseTable>
    </div>

    <BasePagination
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      :show-size-changer="true"
      @change="loadData"
    />

    <BaseModal v-model="showModal" :title="editingItem ? $t('travel.guide.editGuide') : $t('travel.guide.addGuide')" size="lg" :mode="editingItem ? 'edit' : 'create'" :is-dirty="isFormDirty">
      <div class="grid grid-cols-2 gap-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.guideType') }} <span class="text-danger-500">*</span></label>
          <BaseSelect v-model="form.guide_type">
            <option value="local">{{ $t('travel.guide.type.local') }}</option>
            <option value="national">{{ $t('travel.guide.type.national') }}</option>
            <option value="research">{{ $t('travel.guide.type.research') }}</option>
            <option value="driver_guide">{{ $t('travel.guide.type.driver_guide') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.typeDisplayName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="form.guide_type_label" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.guideLevel') }}</label>
          <BaseSelect v-model="form.guide_level">
            <option value="junior">{{ $t('travel.guide.level.junior') }}</option>
            <option value="standard">{{ $t('travel.guide.level.standard') }}</option>
            <option value="senior">{{ $t('travel.guide.level.senior') }}</option>
            <option value="premium">{{ $t('travel.guide.level.premium') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.levelDisplayName') }}</label>
          <BaseInput v-model="form.guide_level_label" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.billingMethod') }}</label>
          <BaseSelect v-model="form.billing_method">
            <option value="daily">{{ $t('travel.common.billingDaily') }}</option>
            <option value="per_trip">{{ $t('travel.common.billingPerTrip') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.region') }}</label>
          <BaseInput v-model="form.region_name" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.dailyRate') }}</label>
          <input v-model.number="form.daily_rate" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.tripRate') }}</label>
          <input v-model.number="form.trip_rate" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.languagePremium') }}</label>
          <input v-model.number="form.language_premium" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.guide.field.peakMultiplier') }}</label>
          <input v-model.number="form.peak_season_multiplier" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
      </div>
      <div class="mt-4">
        <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.seasonType') }}</label>
        <BaseSelect v-model="form.season_type">
          <option value="default">{{ $t('travel.common.seasonOptions.default') }}</option>
          <option value="peak">{{ $t('travel.common.seasonOptions.peak') }}</option>
          <option value="shoulder">{{ $t('travel.common.seasonOptions.shoulder') }}</option>
          <option value="off">{{ $t('travel.common.seasonOptions.off') }}</option>
        </BaseSelect>
      </div>
      <div class="mt-4">
        <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.remark') }}</label>
        <BaseInput v-model="form.remark" />
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="savingItem" @click="handleSave">{{ $t('common.button.save') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 导入结果弹窗 -->
    <BaseModal v-model="showImportResult" :title="$t('travel.import.resultTitle')" size="md" mode="view">
      <p>{{ $t('travel.import.summary', { imported: importResult?.total_imported || 0, skipped: importResult?.total_skipped || 0 }) }}</p>
      <div v-for="r in importResult?.results" :key="r.sheet" class="mb-2 text-[13px]">
        {{ $t('travel.import.sheetLine', { sheet: r.sheet, imported: r.imported, skipped: r.skipped }) }}
        <div v-if="r.errors.length" class="text-danger-600 text-xs mt-0.5">
          <div v-for="err in r.errors" :key="err">{{ err }}</div>
        </div>
      </div>
      <template #footer>
        <BaseButton @click="showImportResult = false">{{ $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- UUID 导入结果弹窗 -->
    <BaseModal v-model="showUuidImportResult" :title="$t('travel.import.uuidResultTitle')" size="md" mode="view">
      <p>{{ $t('travel.import.uuidSummary', { imported: uuidImportResult?.imported || 0, updated: uuidImportResult?.updated || 0, skipped: uuidImportResult?.skipped || 0 }) }}</p>
      <div v-if="uuidImportResult?.errors?.length" class="text-danger-600 text-xs mt-2">
        <div v-for="err in uuidImportResult.errors" :key="err">{{ err }}</div>
      </div>
      <template #footer>
        <BaseButton @click="showUuidImportResult = false">{{ $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { guides, exportGuides, importGuides } from '@/api/travelQuote'
import { useImport } from '@/composables/useImport'
import { useUuidImport } from '@/composables/useImport'
import { usePageContext } from '@/composables/usePageContext'
import { useTableSelection } from '@/composables/useTableSelection'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BasePagination from '@/components/ui/BasePagination.vue'

const { t } = useI18n()

const columns = computed(() => [
  { key: 'checkbox', label: '', width: '40px' },
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'region_name', label: t('travel.common.region') },
  { key: 'guide_type', label: t('travel.guide.columns.guideType') },
  { key: 'guide_level', label: t('travel.guide.columns.guideLevel') },
  { key: 'billing_method', label: t('travel.common.billingMethod') },
  { key: 'daily_rate', label: t('travel.guide.columns.dailyRate') },
  { key: 'trip_rate', label: t('travel.guide.columns.tripRate') },
  { key: 'language_premium', label: t('travel.guide.columns.languagePremium') },
  { key: 'peak_season_multiplier', label: t('travel.guide.columns.peakMultiplier') },
  { key: 'season_type', label: t('travel.common.season') },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

const allItems = ref<any[]>([])
const loading = ref(false)
const showModal = ref(false)
const editingItem = ref<any>(null)
const filterType = ref('')
const savingItem = ref(false)
const deletingItem = ref(false)
const batchDeleting = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const uuidFileInput = ref<HTMLInputElement | null>(null)
const { importing, showImportResult, importResult, handleImport, handleDownloadTemplate, triggerFileInput } = useImport(loadData)
const { importing: uuidImporting, showImportResult: showUuidImportResult, importResult: uuidImportResult, handleImport: handleUuidImport, triggerFileInput: triggerUuidFileInput } = useUuidImport(importGuides, loadData)

const total = ref(0)
const { currentPage, pageSize, searchKeyword, seqNumber, handleSearch } =
  usePageContext(async () => {
    await loadData()
  })

// 批量选择
const { selectedArr, isAllSelected, toggleAll, toggleRow, clearSelection, isSelected } = useTableSelection<any>({
  getRowId: (row) => row.id
})

const pagedItems = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return allItems.value.slice(start, start + pageSize.value)
})

const form = ref({
  guide_type: 'local', guide_type_label: '', guide_level: 'standard', guide_level_label: '',
  billing_method: 'daily', region_name: '', daily_rate: null as number | null,
  trip_rate: null as number | null, language_premium: 0, peak_season_multiplier: 1,
  season_type: 'default', remark: ''
})
const formSnapshot = ref<string>('')
const isFormDirty = () => JSON.stringify(form.value) !== formSnapshot.value

async function loadData() {
  loading.value = true
  try {
    const params: any = {}
    if (searchKeyword.value) params.region_name = searchKeyword.value
    if (filterType.value) params.guide_type = filterType.value
    allItems.value = await guides.list(params)
    total.value = allItems.value.length
    // 搜索/刷新时清空选择
    clearSelection()
  } catch (e) { console.error('加载导游数据失败', e) }
  finally { loading.value = false }
}

function openCreate() {
  editingItem.value = null
  form.value = { guide_type: 'local', guide_type_label: '', guide_level: 'standard', guide_level_label: '', billing_method: 'daily', region_name: '', daily_rate: null, trip_rate: null, language_premium: 0, peak_season_multiplier: 1, season_type: 'default', remark: '' }
  showModal.value = true
}

function openEdit(item: any) {
  editingItem.value = item
  form.value = { guide_type: item.guide_type, guide_type_label: item.guide_type_label || '', guide_level: item.guide_level || 'standard', guide_level_label: item.guide_level_label || '', billing_method: item.billing_method || 'daily', region_name: item.region_name || '', daily_rate: item.daily_rate, trip_rate: item.trip_rate, language_premium: item.language_premium || 0, peak_season_multiplier: item.peak_season_multiplier || 1, season_type: item.season_type || 'default', remark: item.remark || '' }
  formSnapshot.value = JSON.stringify(form.value)
  showModal.value = true
}

async function handleSave() {
  if (savingItem.value) return
  savingItem.value = true
  try {
    if (editingItem.value) await guides.update(editingItem.value.id, form.value)
    else await guides.create(form.value)
    showModal.value = false; await loadData()
  } catch (e) { console.error('保存失败', e); alert(t('travel.confirm.saveFailed')) }
  finally { savingItem.value = false }
}

async function handleDelete(item: any) {
  if (deletingItem.value) return
  if (!confirm(t('travel.guide.confirmDelete'))) return
  deletingItem.value = true
  try { await guides.delete(item.id); await loadData() }
  catch (e) { console.error('删除失败', e); alert(t('travel.confirm.deleteFailed')) }
  finally { deletingItem.value = false }
}

async function handleBatchDelete() {
  if (batchDeleting.value) return
  if (selectedArr.value.length === 0) return
  if (!confirm(t('travel.confirm.batchDelete', { count: selectedArr.value.length, name: t('travel.guide.entity') }))) return
  batchDeleting.value = true
  try {
    for (const id of selectedArr.value) {
      await guides.delete(id)
    }
    clearSelection()
    await loadData()
    alert(t('travel.confirm.batchDeleteSuccess'))
  } catch (e) { console.error('批量删除失败', e); alert(t('travel.confirm.batchDeleteFailed')) }
  finally { batchDeleting.value = false }
}

async function handleExport() {
  try {
    await exportGuides()
  } catch (e) {
    console.error('导出失败', e)
    alert(t('travel.confirm.exportFailed'))
  }
}

onMounted(() => { loadData() })
</script>
