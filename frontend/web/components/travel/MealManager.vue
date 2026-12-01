<template>
  <div class="page-container p-5">
    <div class="page-content flex-1 flex flex-col min-h-0">
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <BaseInput v-model="searchKeyword" :placeholder="$t('travel.common.filterRegion')" size="sm" class="w-80" @keyup.enter="handleSearch(searchKeyword)" />
        <BaseButton size="sm" @click="handleSearch(searchKeyword)">{{ $t('common.button.search') }}</BaseButton>
        <BaseSelect v-model="filterTier" size="sm" class="ml-2" @change="handleSearch(searchKeyword)">
          <option value="">{{ $t('travel.meal.filterAllTiers') }}</option>
          <option value="economy">{{ $t('travel.meal.tier.economy') }}</option>
          <option value="standard">{{ $t('travel.meal.tier.standard') }}</option>
          <option value="quality">{{ $t('travel.meal.tier.quality') }}</option>
          <option value="premium">{{ $t('travel.meal.tier.premium') }}</option>
          <option value="luxury">{{ $t('travel.meal.tier.luxury') }}</option>
        </BaseSelect>
      </div>
      <div class="page-toolbar-right">
        <BaseButton :disabled="batchDeleting || selectedArr.length === 0" intent="danger" @click="handleBatchDelete">{{ $t('travel.action.batchDelete', { count: selectedArr.length }) }}</BaseButton>
        <BaseButton @click="openCreate">{{ $t('travel.meal.addMeal') }}</BaseButton>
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
      <template #meal_tier="{ row }">{{ row.meal_tier_label || row.meal_tier }}</template>
      <template #meal_type="{ row }">{{ row.meal_type_label || row.meal_type }}</template>
      <template #dishes_standard="{ row }">{{ row.dishes_standard || '-' }}</template>
      <template #remark="{ row }">{{ row.remark || '-' }}</template>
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

    <BaseModal v-model="showModal" :title="editingItem ? $t('travel.meal.editMeal') : $t('travel.meal.addMeal')" size="lg" :mode="editingItem ? 'edit' : 'create'" :is-dirty="isFormDirty">
      <div class="grid grid-cols-2 gap-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.mealTier') }} <span class="text-danger-500">*</span></label>
          <BaseSelect v-model="form.meal_tier">
            <option value="economy">{{ $t('travel.meal.tier.economy') }}</option>
            <option value="standard">{{ $t('travel.meal.tier.standard') }}</option>
            <option value="quality">{{ $t('travel.meal.tier.quality') }}</option>
            <option value="premium">{{ $t('travel.meal.tier.premium') }}</option>
            <option value="luxury">{{ $t('travel.meal.tier.luxury') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.tierDisplayName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="form.meal_tier_label" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.mealType') }} <span class="text-danger-500">*</span></label>
          <BaseSelect v-model="form.meal_type">
            <option value="breakfast">{{ $t('travel.meal.type.breakfast') }}</option>
            <option value="lunch">{{ $t('travel.meal.type.lunch') }}</option>
            <option value="dinner">{{ $t('travel.meal.type.dinner') }}</option>
            <option value="pack_lunch">{{ $t('travel.meal.type.pack_lunch') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.typeDisplayName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="form.meal_type_label" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.pricePerPerson') }} <span class="text-danger-500">*</span></label>
          <input v-model.number="form.price_per_person" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.region') }}</label>
          <BaseInput v-model="form.region_name" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.paxPerTable') }}</label>
          <input v-model.number="form.pax_per_table" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.seasonType') }}</label>
          <BaseSelect v-model="form.season_type">
            <option value="default">{{ $t('travel.common.seasonOptions.default') }}</option>
            <option value="peak">{{ $t('travel.common.seasonOptions.peak') }}</option>
            <option value="shoulder">{{ $t('travel.common.seasonOptions.shoulder') }}</option>
            <option value="off">{{ $t('travel.common.seasonOptions.off') }}</option>
          </BaseSelect>
        </div>
      </div>
      <div class="mt-4">
        <label class="text-sm text-muted mb-1 block">{{ $t('travel.meal.field.dishesStandard') }}</label>
        <BaseInput v-model="form.dishes_standard" :placeholder="$t('travel.meal.placeholder.dishesStandard')" />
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
import { meals, exportMeals, importMeals } from '@/api/travelQuote'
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
  { key: 'meal_tier', label: t('travel.meal.columns.mealTier') },
  { key: 'meal_type', label: t('travel.meal.columns.mealType') },
  { key: 'price_per_person', label: t('travel.meal.columns.pricePerPerson') },
  { key: 'pax_per_table', label: t('travel.meal.columns.paxPerTable') },
  { key: 'dishes_standard', label: t('travel.meal.columns.dishesStandard') },
  { key: 'season_type', label: t('travel.common.season') },
  { key: 'remark', label: t('travel.common.remark') },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

const allItems = ref<any[]>([])
const loading = ref(false)
const showModal = ref(false)
const editingItem = ref<any>(null)
const filterTier = ref('')
const savingItem = ref(false)
const deletingItem = ref(false)
const batchDeleting = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const uuidFileInput = ref<HTMLInputElement | null>(null)
const { importing, showImportResult, importResult, handleImport, handleDownloadTemplate, triggerFileInput } = useImport(loadData)
const { importing: uuidImporting, showImportResult: showUuidImportResult, importResult: uuidImportResult, handleImport: handleUuidImport, triggerFileInput: triggerUuidFileInput } = useUuidImport(importMeals, loadData)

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
  meal_tier: 'standard', meal_tier_label: '', meal_type: 'lunch', meal_type_label: '',
  price_per_person: 0, region_name: '', pax_per_table: 10,
  dishes_standard: '', season_type: 'default', remark: ''
})
const formSnapshot = ref<string>('')
const isFormDirty = () => JSON.stringify(form.value) !== formSnapshot.value

async function loadData() {
  loading.value = true
  try {
    const params: any = {}
    if (searchKeyword.value) params.region_name = searchKeyword.value
    if (filterTier.value) params.meal_tier = filterTier.value
    allItems.value = await meals.list(params)
    total.value = allItems.value.length
    // 搜索/刷新时清空选择
    clearSelection()
  } catch (e) { console.error('加载餐标数据失败', e) }
  finally { loading.value = false }
}

function openCreate() {
  editingItem.value = null
  form.value = { meal_tier: 'standard', meal_tier_label: '', meal_type: 'lunch', meal_type_label: '', price_per_person: 0, region_name: '', pax_per_table: 10, dishes_standard: '', season_type: 'default', remark: '' }
  showModal.value = true
}

function openEdit(item: any) {
  editingItem.value = item
  form.value = { meal_tier: item.meal_tier, meal_tier_label: item.meal_tier_label || '', meal_type: item.meal_type, meal_type_label: item.meal_type_label || '', price_per_person: item.price_per_person, region_name: item.region_name || '', pax_per_table: item.pax_per_table || 10, dishes_standard: item.dishes_standard || '', season_type: item.season_type || 'default', remark: item.remark || '' }
  formSnapshot.value = JSON.stringify(form.value)
  showModal.value = true
}

async function handleSave() {
  if (savingItem.value) return
  savingItem.value = true
  try {
    if (editingItem.value) await meals.update(editingItem.value.id, form.value)
    else await meals.create(form.value)
    showModal.value = false; await loadData()
  } catch (e) { console.error('保存失败', e); alert(t('travel.confirm.saveFailed')) }
  finally { savingItem.value = false }
}

async function handleDelete(item: any) {
  if (deletingItem.value) return
  if (!confirm(t('travel.meal.confirmDelete'))) return
  deletingItem.value = true
  try { await meals.delete(item.id); await loadData() }
  catch (e) { console.error('删除失败', e); alert(t('travel.confirm.deleteFailed')) }
  finally { deletingItem.value = false }
}

async function handleBatchDelete() {
  if (batchDeleting.value) return
  if (selectedArr.value.length === 0) return
  if (!confirm(t('travel.confirm.batchDelete', { count: selectedArr.value.length, name: t('travel.meal.entity') }))) return
  batchDeleting.value = true
  try {
    for (const id of selectedArr.value) {
      await meals.delete(id)
    }
    clearSelection()
    await loadData()
    alert(t('travel.confirm.batchDeleteSuccess'))
  } catch (e) { console.error('批量删除失败', e); alert(t('travel.confirm.batchDeleteFailed')) }
  finally { batchDeleting.value = false }
}

async function handleExport() {
  try {
    await exportMeals()
  } catch (e) {
    console.error('导出失败', e)
    alert(t('travel.confirm.exportFailed'))
  }
}

onMounted(() => { loadData() })
</script>
