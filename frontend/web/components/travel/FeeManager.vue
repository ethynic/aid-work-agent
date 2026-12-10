<template>
  <div class="page-container p-5">
    <div class="page-content flex-1 flex flex-col min-h-0">
    <!-- Tab 切换 -->
    <div class="flex mb-5 border-b-2 border-gray-200">
      <BaseButton
        intent="ghost"
        :class="['rounded-none border-b-2 -mb-0.5', activeTab === 'fees' ? '!text-primary-600 !border-b-primary-600 font-semibold' : '!border-transparent text-muted']"
        @click="activeTab = 'fees'"
      >{{ $t('travel.fee.tabFees') }}</BaseButton>
      <BaseButton
        intent="ghost"
        :class="['rounded-none border-b-2 -mb-0.5', activeTab === 'seasons' ? '!text-primary-600 !border-b-primary-600 font-semibold' : '!border-transparent text-muted']"
        @click="activeTab = 'seasons'"
      >{{ $t('travel.fee.tabSeasons') }}</BaseButton>
    </div>

    <!-- 其他费用 Tab -->
    <div v-if="activeTab === 'fees'">
      <div class="page-toolbar">
        <div class="page-toolbar-left">
          <BaseSelect v-model="filterCategory" size="sm" class="w-40" @change="handleFeeSearch(filterCategory)">
            <option value="">{{ $t('travel.fee.filterAllCategories') }}</option>
            <option value="insurance">{{ $t('travel.fee.category.insurance') }}</option>
            <option value="service">{{ $t('travel.fee.category.service') }}</option>
            <option value="transport">{{ $t('travel.fee.category.transport') }}</option>
            <option value="other">{{ $t('travel.fee.category.other') }}</option>
          </BaseSelect>
        </div>
        <div class="page-toolbar-right">
          <BaseButton :disabled="batchDeletingFees || selectedArr.length === 0" intent="danger" @click="handleBatchDelete">{{ $t('travel.action.batchDelete', { count: selectedArr.length }) }}</BaseButton>
          <BaseButton @click="openFeeCreate">{{ $t('travel.fee.addFee') }}</BaseButton>
          <BaseButton intent="secondary" @click="handleDownloadTemplate">{{ $t('travel.action.downloadTemplate') }}</BaseButton>
          <BaseButton intent="secondary" :disabled="importing" @click="triggerFileInput(fileInput)">
            {{ importing ? $t('travel.action.importing') : $t('travel.action.importExcel') }}
          </BaseButton>
          <BaseButton intent="secondary" @click="handleFeesExport">{{ $t('travel.action.exportExcel') }}</BaseButton>
          <BaseButton intent="secondary" :disabled="uuidImporting" @click="triggerUuidFileInput(uuidFileInput)">
            {{ uuidImporting ? $t('travel.action.uuidImporting') : $t('travel.action.uuidImport') }}
          </BaseButton>
          <input ref="fileInput" type="file" accept=".xlsx" style="display:none" @change="(e: any) => e.target.files[0] && handleImport(e.target.files[0])" />
          <input ref="uuidFileInput" type="file" accept=".xlsx" style="display:none" @change="(e: any) => e.target.files[0] && handleUuidImport(e.target.files[0])" />
        </div>
      </div>

      <div class="table-scroll-wrapper flex-1">
      <BaseTable :columns="feeColumns" :data="pagedFeeItems" row-key="id">
        <!-- 表头全选框 -->
        <template #checkbox_header>
          <input
            type="checkbox"
            :checked="isAllSelected(pagedFeeItems)"
            @change="(e: Event) => toggleAll(pagedFeeItems, (e.target as HTMLInputElement).checked)"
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
        <template #index="{ index }">{{ feeSeqNumber(index) }}</template>
        <template #billing_method="{ row }">{{ billingLabel(row.billing_method) }}</template>
        <template #is_mandatory="{ row }">{{ $t(row.is_mandatory ? 'travel.fee.yes' : 'travel.fee.no') }}</template>
        <template #remark="{ row }">{{ row.remark || '-' }}</template>
        <template #actions="{ row }">
          <div class="flex gap-2">
            <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openFeeEdit(row)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="deletingFee" @click="handleFeeDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </template>
        <template v-if="feeLoading" #empty>{{ $t('common.state.loading') }}</template>
      </BaseTable>
      </div>

      <BasePagination
        :total="feeTotal"
        v-model:current-page="feeCurrentPage"
        v-model:page-size="feePageSize"
        :show-size-changer="true"
        @change="loadFees"
      />

      <!-- 费用弹窗 -->
      <BaseModal v-model="showFeeModal" :title="editingFee ? $t('travel.fee.editFee') : $t('travel.fee.addFee')" size="lg" :mode="editingFee ? 'edit' : 'create'" :is-dirty="isFeeFormDirty">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.fee.field.feeName') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="feeForm.fee_name" />
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.fee.field.category') }} <span class="text-danger-500">*</span></label>
            <BaseSelect v-model="feeForm.fee_category">
              <option value="insurance">{{ $t('travel.fee.category.insurance') }}</option>
              <option value="service">{{ $t('travel.fee.category.service') }}</option>
              <option value="transport">{{ $t('travel.fee.category.transport') }}</option>
              <option value="other">{{ $t('travel.fee.category.other') }}</option>
            </BaseSelect>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4 mt-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.fee.field.billingMethod') }} <span class="text-danger-500">*</span></label>
            <BaseSelect v-model="feeForm.billing_method">
              <option value="per_person">{{ $t('travel.fee.billing.per_person') }}</option>
              <option value="per_person_per_day">{{ $t('travel.fee.billing.per_person_per_day') }}</option>
              <option value="per_trip">{{ $t('travel.fee.billing.per_trip') }}</option>
              <option value="per_vehicle_per_day">{{ $t('travel.fee.billing.per_vehicle_per_day') }}</option>
            </BaseSelect>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.fee.field.unitPrice') }} <span class="text-danger-500">*</span></label>
            <input v-model.number="feeForm.unit_price" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4 mt-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.fee.field.isMandatory') }}</label>
            <select v-model="feeForm.is_mandatory" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500">
              <option :value="false">{{ $t('travel.fee.no') }}</option>
              <option :value="true">{{ $t('travel.fee.yes') }}</option>
            </select>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.fee.field.sortOrder') }}</label>
            <input v-model.number="feeForm.sort_order" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
          </div>
        </div>
        <div class="mt-4">
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.remark') }}</label>
          <BaseInput v-model="feeForm.remark" />
        </div>
        <template #footer>
          <BaseButton intent="secondary" @click="showFeeModal = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton :disabled="savingFee" @click="handleFeeSave">{{ $t('common.button.save') }}</BaseButton>
        </template>
      </BaseModal>
    </div>

    <!-- 淡旺季配置 Tab -->
    <div v-if="activeTab === 'seasons'">
      <div class="page-toolbar">
        <div class="page-toolbar-left"></div>
        <div class="page-toolbar-right">
          <BaseButton @click="openSeasonCreate">{{ $t('travel.season.addSeason') }}</BaseButton>
          <BaseButton intent="secondary" @click="handleSeasonsExport">{{ $t('travel.action.exportExcel') }}</BaseButton>
          <BaseButton intent="secondary" :disabled="seasonUuidImporting" @click="triggerSeasonUuidFileInput(seasonUuidFileInput)">
            {{ seasonUuidImporting ? $t('travel.action.uuidImporting') : $t('travel.action.uuidImport') }}
          </BaseButton>
          <input ref="seasonUuidFileInput" type="file" accept=".xlsx" style="display:none" @change="(e: any) => e.target.files[0] && handleSeasonUuidImport(e.target.files[0])" />
        </div>
      </div>

      <div class="table-scroll-wrapper flex-1">
      <BaseTable :columns="seasonColumns" :data="pagedSeasonItems" row-key="id">
        <template #index="{ index }">{{ seasonSeqNumber(index) }}</template>
        <template #remark="{ row }">{{ row.remark || '-' }}</template>
        <template #actions="{ row }">
          <div class="flex gap-2">
            <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openSeasonEdit(row)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="deletingSeason" @click="handleSeasonDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </template>
        <template v-if="seasonLoading" #empty>{{ $t('common.state.loading') }}</template>
      </BaseTable>
      </div>

      <BasePagination
        :total="seasonTotal"
        v-model:current-page="seasonCurrentPage"
        v-model:page-size="seasonPageSize"
        :show-size-changer="true"
        @change="loadSeasons"
      />

      <!-- 季节弹窗 -->
      <BaseModal v-model="showSeasonModal" :title="editingSeason ? $t('travel.season.editSeason') : $t('travel.season.addSeason')" size="lg" :mode="editingSeason ? 'edit' : 'create'" :is-dirty="isSeasonFormDirty">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.season.field.seasonTypeCode') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="seasonForm.season_type" :placeholder="$t('travel.season.placeholder.code')" />
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.season.field.seasonDisplayName') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="seasonForm.season_type_label" :placeholder="$t('travel.season.placeholder.label')" />
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4 mt-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.season.field.startDate') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="seasonForm.start_date" type="date" />
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('travel.season.field.endDate') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="seasonForm.end_date" type="date" />
          </div>
        </div>
        <div class="mt-4">
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.season.field.priceMultiplier') }}</label>
          <input v-model.number="seasonForm.price_multiplier" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div class="mt-4">
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.remark') }}</label>
          <BaseInput v-model="seasonForm.remark" />
        </div>
        <template #footer>
          <BaseButton intent="secondary" @click="showSeasonModal = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton :disabled="savingSeason" @click="handleSeasonSave">{{ $t('common.button.save') }}</BaseButton>
        </template>
      </BaseModal>
    </div>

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

    <!-- UUID 导入结果弹窗（费用） -->
    <BaseModal v-model="showUuidImportResult" :title="$t('travel.import.uuidResultTitle')" size="md" mode="view">
      <p>{{ $t('travel.import.uuidSummary', { imported: uuidImportResult?.imported || 0, updated: uuidImportResult?.updated || 0, skipped: uuidImportResult?.skipped || 0 }) }}</p>
      <div v-if="uuidImportResult?.errors?.length" class="text-danger-600 text-xs mt-2">
        <div v-for="err in uuidImportResult.errors" :key="err">{{ err }}</div>
      </div>
      <template #footer>
        <BaseButton @click="showUuidImportResult = false">{{ $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- UUID 导入结果弹窗（淡旺季） -->
    <BaseModal v-model="showSeasonUuidImportResult" :title="$t('travel.import.uuidResultTitle')" size="md" mode="view">
      <p>{{ $t('travel.import.uuidSummary', { imported: seasonUuidImportResult?.imported || 0, updated: seasonUuidImportResult?.updated || 0, skipped: seasonUuidImportResult?.skipped || 0 }) }}</p>
      <div v-if="seasonUuidImportResult?.errors?.length" class="text-danger-600 text-xs mt-2">
        <div v-for="err in seasonUuidImportResult.errors" :key="err">{{ err }}</div>
      </div>
      <template #footer>
        <BaseButton @click="showSeasonUuidImportResult = false">{{ $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { fees, seasons, exportFees, exportSeasons, importFees, importSeasons } from '@/api/travelQuote'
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

const activeTab = ref('fees')
const { t } = useI18n()
const fileInput = ref<HTMLInputElement | null>(null)
const uuidFileInput = ref<HTMLInputElement | null>(null)
const seasonUuidFileInput = ref<HTMLInputElement | null>(null)
const { importing, showImportResult, importResult, handleImport, handleDownloadTemplate, triggerFileInput } = useImport(loadFees)
const { importing: uuidImporting, showImportResult: showUuidImportResult, importResult: uuidImportResult, handleImport: handleUuidImport, triggerFileInput: triggerUuidFileInput } = useUuidImport(importFees, loadFees)
const { importing: seasonUuidImporting, showImportResult: showSeasonUuidImportResult, importResult: seasonUuidImportResult, handleImport: handleSeasonUuidImport, triggerFileInput: triggerSeasonUuidFileInput } = useUuidImport(importSeasons, loadSeasons)

// --- 费用 ---
const feeColumns = computed(() => [
  { key: 'checkbox', label: '', width: '40px' },
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'fee_name', label: t('travel.fee.columns.feeName') },
  { key: 'fee_category', label: t('travel.fee.columns.category') },
  { key: 'billing_method', label: t('travel.fee.columns.billingMethod') },
  { key: 'unit_price', label: t('travel.fee.columns.unitPrice') },
  { key: 'is_mandatory', label: t('travel.fee.columns.isMandatory') },
  { key: 'sort_order', label: t('travel.fee.columns.sortOrder') },
  { key: 'remark', label: t('travel.common.remark') },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

const seasonColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'season_type', label: t('travel.season.columns.seasonType') },
  { key: 'season_type_label', label: t('travel.common.displayName') },
  { key: 'start_date', label: t('travel.season.columns.startDate') },
  { key: 'end_date', label: t('travel.season.columns.endDate') },
  { key: 'price_multiplier', label: t('travel.season.columns.priceMultiplier') },
  { key: 'remark', label: t('travel.common.remark') },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

const feeItems = ref<any[]>([])
const feeLoading = ref(false)
const showFeeModal = ref(false)
const editingFee = ref<any>(null)
const filterCategory = ref('')
const savingFee = ref(false)
const deletingFee = ref(false)
const batchDeletingFees = ref(false)

const feeTotal = ref(0)
const { currentPage: feeCurrentPage, pageSize: feePageSize, seqNumber: feeSeqNumber, handleSearch: handleFeeSearch } =
  usePageContext(async () => {
    await loadFees()
  })

// 批量选择（费用Tab）
const { selectedArr, isAllSelected, toggleAll, toggleRow, clearSelection, isSelected } = useTableSelection<any>({
  getRowId: (row) => row.id
})

const pagedFeeItems = computed(() => {
  const start = (feeCurrentPage.value - 1) * feePageSize.value
  return feeItems.value.slice(start, start + feePageSize.value)
})

const feeForm = ref({
  fee_name: '', fee_category: 'insurance', billing_method: 'per_person',
  unit_price: 0, is_mandatory: false, sort_order: 0, remark: ''
})
const feeFormSnapshot = ref<string>('')
const isFeeFormDirty = () => JSON.stringify(feeForm.value) !== feeFormSnapshot.value

function billingLabel(m: string) {
  // i18n key 映射：未命中枚举值时原样返回
  const map: Record<string, string> = {
    per_person: 'travel.fee.billing.per_person',
    per_person_per_day: 'travel.fee.billing.per_person_per_day',
    per_trip: 'travel.fee.billing.per_trip',
    per_vehicle_per_day: 'travel.fee.billing.per_vehicle_per_day',
  }
  const key = map[m]
  return key ? t(key) : m
}

async function loadFees() {
  feeLoading.value = true
  try {
    const params: any = {}
    if (filterCategory.value) params.fee_category = filterCategory.value
    feeItems.value = await fees.list(params)
    feeTotal.value = feeItems.value.length
    // 搜索/刷新时清空选择
    clearSelection()
  } catch (e) { console.error('加载费用失败', e) }
  finally { feeLoading.value = false }
}

function openFeeCreate() {
  editingFee.value = null
  feeForm.value = { fee_name: '', fee_category: 'insurance', billing_method: 'per_person', unit_price: 0, is_mandatory: false, sort_order: 0, remark: '' }
  showFeeModal.value = true
}

function openFeeEdit(item: any) {
  editingFee.value = item
  feeForm.value = { fee_name: item.fee_name, fee_category: item.fee_category, billing_method: item.billing_method, unit_price: item.unit_price, is_mandatory: item.is_mandatory, sort_order: item.sort_order || 0, remark: item.remark || '' }
  feeFormSnapshot.value = JSON.stringify(feeForm.value)
  showFeeModal.value = true
}

async function handleFeeSave() {
  if (savingFee.value) return
  savingFee.value = true
  try {
    if (editingFee.value) await fees.update(editingFee.value.id, feeForm.value)
    else await fees.create(feeForm.value)
    showFeeModal.value = false; await loadFees()
  } catch (e) { console.error('保存失败', e); alert(t('travel.confirm.saveFailed')) }
  finally { savingFee.value = false }
}

async function handleFeeDelete(item: any) {
  if (deletingFee.value) return
  if (!confirm(t('travel.fee.confirmDelete', { name: item.fee_name }))) return
  deletingFee.value = true
  try { await fees.delete(item.id); await loadFees() }
  catch (e) { console.error('删除失败', e); alert(t('travel.confirm.deleteFailed')) }
  finally { deletingFee.value = false }
}

async function handleBatchDelete() {
  if (batchDeletingFees.value) return
  if (selectedArr.value.length === 0) return
  if (!confirm(t('travel.confirm.batchDelete', { count: selectedArr.value.length, name: t('travel.fee.entity') }))) return
  batchDeletingFees.value = true
  try {
    for (const id of selectedArr.value) {
      await fees.delete(id)
    }
    clearSelection()
    await loadFees()
    alert(t('travel.confirm.batchDeleteSuccess'))
  } catch (e) { console.error('批量删除失败', e); alert(t('travel.confirm.batchDeleteFailed')) }
  finally { batchDeletingFees.value = false }
}

// --- 淡旺季 ---
const seasonItems = ref<any[]>([])
const seasonLoading = ref(false)
const showSeasonModal = ref(false)
const editingSeason = ref<any>(null)
const savingSeason = ref(false)
const deletingSeason = ref(false)

const seasonTotal = ref(0)
const { currentPage: seasonCurrentPage, pageSize: seasonPageSize, seqNumber: seasonSeqNumber } =
  usePageContext(async () => {
    await loadSeasons()
  })

const pagedSeasonItems = computed(() => {
  const start = (seasonCurrentPage.value - 1) * seasonPageSize.value
  return seasonItems.value.slice(start, start + seasonPageSize.value)
})

const seasonForm = ref({
  season_type: '', season_type_label: '', start_date: '', end_date: '',
  price_multiplier: 1, remark: ''
})
const seasonFormSnapshot = ref<string>('')
const isSeasonFormDirty = () => JSON.stringify(seasonForm.value) !== seasonFormSnapshot.value

async function loadSeasons() {
  seasonLoading.value = true
  try {
    seasonItems.value = await seasons.list()
    seasonTotal.value = seasonItems.value.length
  }
  catch (e) { console.error('加载淡旺季失败', e) }
  finally { seasonLoading.value = false }
}

function openSeasonCreate() {
  editingSeason.value = null
  seasonForm.value = { season_type: '', season_type_label: '', start_date: '', end_date: '', price_multiplier: 1, remark: '' }
  showSeasonModal.value = true
}

function openSeasonEdit(item: any) {
  editingSeason.value = item
  seasonForm.value = { season_type: item.season_type, season_type_label: item.season_type_label || '', start_date: item.start_date || '', end_date: item.end_date || '', price_multiplier: item.price_multiplier || 1, remark: item.remark || '' }
  seasonFormSnapshot.value = JSON.stringify(seasonForm.value)
  showSeasonModal.value = true
}

async function handleSeasonSave() {
  if (savingSeason.value) return
  savingSeason.value = true
  try {
    if (editingSeason.value) await seasons.update(editingSeason.value.id, seasonForm.value)
    else await seasons.create(seasonForm.value)
    showSeasonModal.value = false; await loadSeasons()
  } catch (e) { console.error('保存失败', e); alert(t('travel.confirm.saveFailed')) }
  finally { savingSeason.value = false }
}

async function handleSeasonDelete(item: any) {
  if (deletingSeason.value) return
  if (!confirm(t('travel.season.confirmDelete', { name: item.season_type_label }))) return
  deletingSeason.value = true
  try { await seasons.delete(item.id); await loadSeasons() }
  catch (e) { console.error('删除失败', e); alert(t('travel.confirm.deleteFailed')) }
  finally { deletingSeason.value = false }
}

watch(activeTab, (tab) => {
  if (tab === 'fees' && feeItems.value.length === 0) loadFees()
  if (tab === 'seasons' && seasonItems.value.length === 0) loadSeasons()
})

onMounted(() => { loadFees() })

async function handleFeesExport() {
  try {
    await exportFees()
  } catch (e) {
    console.error('导出失败', e)
    alert(t('travel.confirm.exportFailed'))
  }
}

async function handleSeasonsExport() {
  try {
    await exportSeasons()
  } catch (e) {
    console.error('导出失败', e)
    alert(t('travel.confirm.exportFailed'))
  }
}
</script>
