<template>
  <div class="page-container p-5">
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <BaseInput v-model="searchKeyword" :placeholder="$t('travel.common.filterRegion')" size="sm" class="w-80" @keyup.enter="handleSearch(searchKeyword)" />
        <BaseButton size="sm" @click="handleSearch(searchKeyword)">{{ $t('common.button.search') }}</BaseButton>
      </div>
      <div class="page-toolbar-right">
        <BaseButton :disabled="batchDeleting || selectedArr.length === 0" intent="danger" @click="handleBatchDelete">{{ $t('travel.action.batchDelete', { count: selectedArr.length }) }}</BaseButton>
        <BaseButton @click="openCreate">{{ $t('travel.vehicle.addVehicle') }}</BaseButton>
        <BaseButton intent="secondary" :disabled="importing" @click="triggerFileInput(fileInput)">
          {{ importing ? $t('travel.action.importing') : $t('travel.action.importExcel') }}
        </BaseButton>
        <BaseButton intent="secondary" @click="handleExport">{{ $t('travel.action.exportExcel') }}</BaseButton>
        <input ref="fileInput" type="file" accept=".xlsx,.xls" style="display:none" @change="(e: any) => e.target.files[0] && handleImport(e.target.files[0])" />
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
      <template #vehicle_type="{ row }">{{ row.vehicle_type }}</template>
      <template #vehicle_type_label="{ row }">{{ row.vehicle_type_label || '-' }}</template>
      <template #region_name="{ row }">{{ row.region_name || $t('travel.common.regionGeneric') }}</template>
      <template #seats_max="{ row }">{{ $t('travel.vehicle.seatsSuffix', { seats: row.seats_max }) }}</template>
      <template #pricing_mode="{ row }">{{ $t(row.pricing_mode === 'per_km' ? 'travel.vehicle.pricing.per_km' : 'travel.vehicle.pricing.daily') }}</template>
      <template #per_km_rate="{ row }">{{ row.per_km_rate || '-' }}</template>
      <template #driver_meal_allowance="{ row }">{{ row.driver_meal_allowance || '-' }}</template>
      <template #driver_accommodation="{ row }">{{ row.driver_accommodation || '-' }}</template>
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

    <BaseModal
      v-model="showModal"
      :title="editingItem ? $t('travel.vehicle.editVehicle') : $t('travel.vehicle.addVehicle')"
      size="lg"
      :mode="editingItem ? 'edit' : 'create'"
      :is-dirty="isFormDirty"
    >
      <div class="grid grid-cols-2 gap-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.vehicleTypeCode') }} <span class="text-danger-500">*</span></label>
          <BaseSelect v-model="form.vehicle_type">
            <option value="business">{{ $t('travel.vehicle.type.business') }}</option>
            <option value="coaster">{{ $t('travel.vehicle.type.coaster') }}</option>
            <option value="minibus">{{ $t('travel.vehicle.type.minibus') }}</option>
            <option value="bus">{{ $t('travel.vehicle.type.bus') }}</option>
            <option value="large_bus">{{ $t('travel.vehicle.type.large_bus') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.vehicleDisplayName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="form.vehicle_type_label" :placeholder="$t('travel.vehicle.placeholder.displayName')" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.seats') }} <span class="text-danger-500">*</span></label>
          <input v-model.number="form.seats_max" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.common.region') }}</label>
          <BaseInput v-model="form.region_name" :placeholder="$t('travel.vehicle.placeholder.region')" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.pricingMode') }}</label>
          <BaseSelect v-model="form.pricing_mode">
            <option value="per_km">{{ $t('travel.vehicle.pricing.per_km') }}</option>
            <option value="daily">{{ $t('travel.vehicle.pricing.daily') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.perKmRate') }}</label>
          <input v-model.number="form.per_km_rate" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
      </div>
      <div class="grid grid-cols-2 gap-4 mt-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.driverMeal') }}</label>
          <input v-model.number="form.driver_meal_allowance" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('travel.vehicle.field.driverAccommodation') }}</label>
          <input v-model.number="form.driver_accommodation" type="number" class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500" />
        </div>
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
    <BaseModal v-model="showImportResult" :title="$t('travel.import.uuidResultTitle')" size="md" mode="view">
      <p>{{ $t('travel.import.uuidSummary', { imported: importResult?.imported || 0, updated: importResult?.updated || 0, skipped: importResult?.skipped || 0 }) }}</p>
      <div v-if="importResult?.errors?.length" class="text-danger-600 text-xs mt-2">
        <div v-for="err in importResult.errors" :key="err">{{ err }}</div>
      </div>
      <template #footer>
        <BaseButton @click="showImportResult = false">{{ $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { vehicles, exportVehicles, importVehicles } from '@/api/travelQuote'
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
  { key: 'vehicle_type', label: t('travel.vehicle.columns.vehicleType') },
  { key: 'vehicle_type_label', label: t('travel.common.displayName') },
  { key: 'region_name', label: t('travel.common.region') },
  { key: 'seats_max', label: t('travel.vehicle.columns.seats') },
  { key: 'pricing_mode', label: t('travel.vehicle.columns.pricingMode') },
  { key: 'per_km_rate', label: t('travel.vehicle.columns.perKmRate') },
  { key: 'driver_meal_allowance', label: t('travel.vehicle.columns.driverMeal') },
  { key: 'driver_accommodation', label: t('travel.vehicle.columns.driverAccommodation') },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

const allItems = ref<any[]>([])
const loading = ref(false)
const showModal = ref(false)
const editingItem = ref<any>(null)
const savingItem = ref(false)
const deletingItem = ref(false)
const batchDeleting = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const { importing, showImportResult, importResult, handleImport, triggerFileInput } = useUuidImport(importVehicles, loadData)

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

const defaultForm = {
  vehicle_type: 'business', vehicle_type_label: '', region_name: '',
  seats_max: 7,
  pricing_mode: 'per_km', per_km_rate: null as number | null,
  driver_meal_allowance: null as number | null, driver_accommodation: null as number | null,
  remark: ''
}
const form = ref({ ...defaultForm })
const formSnapshot = ref<string>('')
const isFormDirty = () => JSON.stringify(form.value) !== formSnapshot.value

async function loadData() {
  loading.value = true
  try {
    const params: any = {}
    if (searchKeyword.value) params.region_name = searchKeyword.value
    allItems.value = await vehicles.list(params)
    total.value = allItems.value.length
    // 搜索/刷新时清空选择
    clearSelection()
  } catch (e) {
    console.error('加载车辆数据失败', e)
  } finally {
    loading.value = false
  }
}

function openCreate() {
  editingItem.value = null
  form.value = { ...defaultForm }
  showModal.value = true
}

function openEdit(item: any) {
  editingItem.value = item
  form.value = {
    vehicle_type: item.vehicle_type, vehicle_type_label: item.vehicle_type_label || '',
    region_name: item.region_name || '', seats_max: item.seats_max,
    pricing_mode: item.pricing_mode || 'per_km', per_km_rate: item.per_km_rate,
    driver_meal_allowance: item.driver_meal_allowance, driver_accommodation: item.driver_accommodation,
    remark: item.remark || ''
  }
  formSnapshot.value = JSON.stringify(form.value)
  showModal.value = true
}

async function handleSave() {
  if (savingItem.value) return
  savingItem.value = true
  try {
    if (editingItem.value) {
      await vehicles.update(editingItem.value.id, form.value)
    } else {
      await vehicles.create(form.value)
    }
    showModal.value = false
    await loadData()
  } catch (e) {
    console.error('保存失败', e)
    alert(t('travel.confirm.saveFailedCheckData'))
  } finally {
    savingItem.value = false
  }
}

async function handleDelete(item: any) {
  if (deletingItem.value) return
  if (!confirm(t('travel.vehicle.confirmDelete', { name: item.vehicle_type_label || item.vehicle_type }))) return
  deletingItem.value = true
  try {
    await vehicles.delete(item.id)
    await loadData()
  } catch (e) {
    console.error('删除失败', e)
    alert(t('travel.confirm.deleteFailed'))
  } finally {
    deletingItem.value = false
  }
}

async function handleBatchDelete() {
  if (batchDeleting.value) return
  if (selectedArr.value.length === 0) return
  if (!confirm(t('travel.confirm.batchDelete', { count: selectedArr.value.length, name: t('travel.vehicle.entity') }))) return
  batchDeleting.value = true
  try {
    for (const id of selectedArr.value) {
      await vehicles.delete(id)
    }
    clearSelection()
    await loadData()
    alert(t('travel.confirm.batchDeleteSuccess'))
  } catch (e) {
    console.error('批量删除失败', e)
    alert(t('travel.confirm.batchDeleteFailed'))
  } finally {
    batchDeleting.value = false
  }
}

async function handleExport() {
  try {
    await exportVehicles()
  } catch (e) {
    console.error('导出失败', e)
    alert(t('travel.confirm.exportFailed'))
  }
}

onMounted(() => { loadData() })
</script>
