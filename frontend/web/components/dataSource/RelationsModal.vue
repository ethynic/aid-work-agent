<template>
  <BaseModal
    :model-value="visible"
    :title="$t('saasTenant.dataSource.relations.title')"
    size="xl"
    mode="view"
    :show-fullscreen="false"
    @update:model-value="emit('update:visible', $event)"
  >
    <!-- 1) 待确认的推断结果：点「自动推断关联」后进入这里，勾选后才保存（默认不勾选，
         错误的关联会让分析算出错误的数字）；推断结果不直接写入已保存列表 -->
    <div class="flex items-center gap-2 mb-2">
      <span class="text-sm font-semibold text-default">{{ $t('saasTenant.dataSource.relations.pendingTitle', { n: candidates.length }) }}</span>
      <span class="text-xs text-muted">{{ pendingHint }}</span>
    </div>
    <template v-if="candidates.length > 0">
      <BaseTable :columns="candidateColumns" :data="(candidates as any[])" row-key="key">
        <template #select_header>
          <input
            type="checkbox"
            class="table-checkbox"
            data-test="rel-candidate-check-all"
            :aria-label="$t('saasTenant.dataSource.relations.selectAllAria')"
            :checked="allCandidatesChecked"
            @change="toggleAllCandidates"
          />
        </template>
        <template #select="{ row }">
          <input
            type="checkbox"
            class="table-checkbox"
            :data-test="'rel-candidate-checkbox'"
            :aria-label="$t('saasTenant.dataSource.relations.selectAria')"
            :checked="row.checked"
            @change="row.checked = !row.checked"
          />
        </template>
        <template #relation="{ row }">
          <span class="font-mono text-sm">{{ row.relation.from_table }}.{{ row.relation.from_column }} <span class="text-muted">→</span> {{ row.relation.to_table }}.{{ row.relation.to_column }}</span>
        </template>
        <template #type="{ row }">{{ relationTypeLabel(row.relation.relation_type) }}</template>
        <template #reason="{ row }">
          <span class="text-xs text-muted">{{ row.relation.description || '-' }}</span>
        </template>
      </BaseTable>
      <div class="flex justify-end mt-2">
        <BaseButton
          size="sm"
          :disabled="checkedCount === 0 || savingCandidates"
          data-test="rel-save-candidates"
          @click="saveCandidates"
        >{{ $t('saasTenant.dataSource.relations.saveSelected', { n: checkedCount }) }}</BaseButton>
      </div>
    </template>
    <div v-else class="px-4 py-6 text-sm text-muted border border-dashed border-default rounded" data-test="rel-pending-empty">
      {{ $t('saasTenant.dataSource.relations.pendingEmpty') }}
    </div>

    <!-- 2) 已保存的关联：表头右侧是推断入口；删除直接生效（与设计稿一致，不加确认框） -->
    <div class="flex items-center gap-2 mt-5 mb-2">
      <span class="text-sm font-semibold text-default">{{ $t('saasTenant.dataSource.relations.savedTitle', { n: savedRelations.length }) }}</span>
      <span class="flex-1"></span>
      <span v-if="inferPool.length < 2" class="text-xs text-muted" data-test="rel-infer-min">{{ $t('saasTenant.dataSource.relations.inferMinTables') }}</span>
      <BaseButton
        intent="secondary"
        size="sm"
        :disabled="inferring || inferPool.length < 2"
        data-test="rel-infer"
        @click="inferRelations"
      >{{ inferring ? $t('saasTenant.dataSource.relations.inferring') : $t('saasTenant.dataSource.relations.autoInfer') }}</BaseButton>
    </div>
    <BaseTable :columns="savedColumns" :data="(savedRelations as any[])">
      <template #relation="{ row }">
        <span class="font-mono text-sm">{{ row.from_table }}.{{ row.from_column }} <span class="text-muted">→</span> {{ row.to_table }}.{{ row.to_column }}</span>
      </template>
      <template #type="{ row }">{{ relationTypeLabel(row.relation_type) }}</template>
      <template #origin="{ row }">
        <span class="text-xs text-muted">{{ originLabel(row) }}</span>
      </template>
      <template #actions="{ row }">
        <BaseButton
          intent="danger"
          size="sm"
          :disabled="deletingKey !== null"
          data-test="rel-delete"
          @click="removeRelation(row)"
        >{{ $t('common.button.delete') }}</BaseButton>
      </template>
      <template #empty>{{ $t('saasTenant.dataSource.relations.savedEmpty') }}</template>
    </BaseTable>

    <!-- 3) 手动添加：源/目标表与字段都从已注册的表下拉选择（不再手输表名列名） -->
    <div class="text-sm font-semibold text-default mt-5 mb-2">{{ $t('saasTenant.dataSource.relations.manualTitle') }}</div>
    <div class="flex items-center gap-2 flex-wrap p-3 rounded-lg border border-default bg-canvas">
      <BaseSelect v-model="manual.fromTable" size="sm" class="min-w-[140px] max-w-[230px]" data-test="rel-from-table" :aria-label="$t('saasTenant.dataSource.relations.fromTableAria')">
        <option v-for="t in registeredTables" :key="tableNameOf(t)" :value="tableNameOf(t)">{{ tableNameOf(t) }}</option>
      </BaseSelect>
      <BaseSelect v-model="manual.fromColumn" size="sm" class="min-w-[120px] max-w-[230px]" data-test="rel-from-column" :aria-label="$t('saasTenant.dataSource.relations.fromColAria')">
        <option v-for="c in fromColumnOptions" :key="c" :value="c">{{ c }}</option>
      </BaseSelect>
      <span class="text-muted">→</span>
      <BaseSelect v-model="manual.toTable" size="sm" class="min-w-[140px] max-w-[230px]" data-test="rel-to-table" :aria-label="$t('saasTenant.dataSource.relations.toTableAria')">
        <option v-for="t in registeredTables" :key="tableNameOf(t)" :value="tableNameOf(t)">{{ tableNameOf(t) }}</option>
      </BaseSelect>
      <BaseSelect v-model="manual.toColumn" size="sm" class="min-w-[120px] max-w-[230px]" data-test="rel-to-column" :aria-label="$t('saasTenant.dataSource.relations.toColAria')">
        <option v-for="c in toColumnOptions" :key="c" :value="c">{{ c }}</option>
      </BaseSelect>
      <BaseSelect v-model="manual.relationType" size="sm" class="min-w-[110px]" data-test="rel-type" :aria-label="$t('saasTenant.dataSource.relations.typeAria')">
        <option v-for="opt in relationTypeOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
      </BaseSelect>
      <BaseInput v-model="manual.description" size="sm" class="w-52" :placeholder="$t('saasTenant.dataSource.relations.descPlaceholder')" />
      <BaseButton
        intent="secondary"
        size="sm"
        :disabled="registeredTables.length < 2 || addingRelation"
        data-test="rel-add"
        @click="addManual"
      >{{ $t('saasTenant.dataSource.relations.add') }}</BaseButton>
    </div>

    <template #footer>
      <BaseButton intent="secondary" data-test="rel-close" @click="emit('update:visible', false)">{{ $t('common.button.close') }}</BaseButton>
    </template>
  </BaseModal>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import {
  listRelations,
  listSchemas,
  inferRelations as inferRelationsApi,
  batchSaveRelations,
  addRelation as addRelationApi,
  deleteRelation as deleteRelationApi,
  type RelationItem,
  type InferRelationSchema,
  type SchemaDocument,
} from '@/api/dataSource'

const props = withDefaults(defineProps<{
  visible: boolean
  /** 从向导完成页进入时传本批新入库的表名：只推断这些表；不传或空数组=推断全部已注册的表 */
  scopeTableNames?: string[]
}>(), {
  scopeTableNames: undefined,
})

const emit = defineEmits<{
  'update:visible': [v: boolean]
  /** 保存、添加、删除成功后发出，页面据此刷新列表的「关联数」 */
  changed: []
}>()

const { t } = useI18n()
const toast = useToast()

// ===== 已保存关联 =====
const savedRelations = ref<RelationItem[]>([])

// ===== 已注册的表（打开时按页拉全量，用于手动添加下拉与推断输入） =====
const registeredTables = ref<SchemaDocument[]>([])
const TABLES_PAGE_SIZE = 100

// 行数据对应的业务表名（与列表页编辑入口的取法一致）
function tableNameOf(row: any): string {
  return row?.metadata?.table_name || (row?.title || '').replace(/^\[数据表\] /, '')
}

async function loadSaved() {
  try {
    savedRelations.value = await listRelations()
  } catch (e) {
    console.error('加载关联关系失败', e)
    savedRelations.value = []
  }
}

async function loadTables() {
  const all: SchemaDocument[] = []
  let page = 1
  let total = Infinity
  try {
    while (all.length < total) {
      const res = await listSchemas({ page, pageSize: TABLES_PAGE_SIZE })
      all.push(...res.schemas)
      total = res.total
      if (res.schemas.length === 0) break
      page += 1
    }
  } catch (e) {
    console.error('加载已注册数据表失败', e)
  }
  registeredTables.value = all
}

// ===== 打开时加载 =====
async function openModal() {
  candidates.value = []
  savedRelations.value = []
  registeredTables.value = []
  await Promise.all([loadSaved(), loadTables()])
  initManualForm()
}

// ===== 待确认的推断结果 =====
interface Candidate {
  key: string
  relation: RelationItem
  checked: boolean
}

const candidates = ref<Candidate[]>([])
const inferring = ref(false)
const savingCandidates = ref(false)

// 传入 scopeTableNames（非空）= 从向导完成页进入：只推断本批新入库的表（找不到的表名忽略）
const fromBatch = computed(() => Array.isArray(props.scopeTableNames) && props.scopeTableNames.length > 0)

const inferPool = computed(() => {
  if (!fromBatch.value) return registeredTables.value
  const names = props.scopeTableNames as string[]
  return registeredTables.value.filter(t => names.includes(tableNameOf(t)))
})

const pendingHint = computed(() => {
  if (candidates.value.length === 0) {
    return fromBatch.value
      ? t('saasTenant.dataSource.relations.pendingHintBatchEmpty')
      : t('saasTenant.dataSource.relations.pendingHintEmpty')
  }
  return fromBatch.value
    ? t('saasTenant.dataSource.relations.pendingHintBatch')
    : t('saasTenant.dataSource.relations.pendingHintAll')
})

const checkedCount = computed(() => candidates.value.filter(c => c.checked).length)
const allCandidatesChecked = computed(() =>
  candidates.value.length > 0 && candidates.value.every(c => c.checked)
)

function toggleAllCandidates() {
  const next = !allCandidatesChecked.value
  candidates.value.forEach(c => { c.checked = next })
}

const candidateColumns = computed<TableColumn[]>(() => [
  { key: 'select', label: '', width: '40px' },
  { key: 'relation', label: t('saasTenant.dataSource.relations.colRelation'), thAlign: 'left', tdAlign: 'left' },
  { key: 'type', label: t('saasTenant.dataSource.relations.colType'), width: '90px' },
  { key: 'reason', label: t('saasTenant.dataSource.relations.colReason'), width: '40%', thAlign: 'left', tdAlign: 'left' },
])

// 推断输入按接口约定发送完整表结构（body.schemas）；发送表 ID 数组后端会因读不到 schemas 返回 400
function toInferSchema(row: any): InferRelationSchema {
  return {
    table_name: tableNameOf(row),
    description: row.summary || '',
    columns: (Array.isArray(row.metadata?.columns) ? row.metadata.columns : []).map((c: any) => ({
      name: c.name,
      semantic_name: c.semantic_name || '',
      data_type: c.data_type || 'text',
      description: c.description || '',
    })),
  }
}

async function inferRelations() {
  if (inferring.value) return
  const payload = inferPool.value.map(toInferSchema)
  if (payload.length < 2) return
  inferring.value = true
  try {
    const inferred = await inferRelationsApi(payload)
    // 已保存的关联不再进入待确认区（对照原型：不与已保存的关联重复）；
    // 以推断那一刻的 savedRelations 为准
    const savedKeys = new Set(savedRelations.value.map(relationKey))
    candidates.value = inferred
      .filter(r => !savedKeys.has(relationKey(r)))
      .map((r, i) => ({
        key: `${r.from_table}.${r.from_column}|${r.to_table}.${r.to_column}#${i}`,
        relation: r,
        checked: false,
      }))
    toast.success(t('saasTenant.dataSource.relations.toastInferred', { n: candidates.value.length }, candidates.value.length))
  } catch (e: any) {
    toast.error(e?.message || t('saasTenant.dataSource.relations.errorInfer'))
  } finally {
    inferring.value = false
  }
}

async function saveCandidates() {
  if (savingCandidates.value || checkedCount.value === 0) return
  const chosen = candidates.value.filter(c => c.checked)
  savingCandidates.value = true
  try {
    await batchSaveRelations(chosen.map(c => c.relation))
    // 只清掉已保存的候选，未勾选的留在待确认区可继续勾选保存
    candidates.value = candidates.value.filter(c => !c.checked)
    toast.success(t('saasTenant.dataSource.relations.toastSavedCandidates', { n: chosen.length }, chosen.length))
    await loadSaved()
    emit('changed')
  } catch (e: any) {
    toast.error(e?.message || t('saasTenant.dataSource.relations.errorSave'))
  } finally {
    savingCandidates.value = false
  }
}

// ===== 类型与来源展示 =====

const relationTypeOptions = computed(() => [
  { value: 'many_to_one', label: t('saasTenant.dataSource.relations.typeManyToOne') },
  { value: 'one_to_many', label: t('saasTenant.dataSource.relations.typeOneToMany') },
  { value: 'one_to_one', label: t('saasTenant.dataSource.relations.typeOneToOne') },
  { value: 'many_to_many', label: t('saasTenant.dataSource.relations.typeManyToMany') },
])

const TYPE_LABEL_MAP: Record<string, string> = {
  one_to_one: 'typeOneToOne',
  one_to_many: 'typeOneToMany',
  many_to_one: 'typeManyToOne',
  many_to_many: 'typeManyToMany',
}

function relationTypeLabel(relationType: string): string {
  // 历史数据 relation_type='manual'（旧手动添加只发 manual），显示「手动」
  if (relationType === 'manual') return t('saasTenant.dataSource.relations.typeManual')
  const labelKey = TYPE_LABEL_MAP[relationType]
  return labelKey ? t(`saasTenant.dataSource.relations.${labelKey}`) : relationType
}

function originLabel(row: any): string {
  // 存量数据没有 origin：按旧 relation_type 兜底（后端列表接口同规则）
  const origin = row.origin ?? (row.relation_type === 'manual' ? 'manual' : 'inferred')
  return origin === 'manual'
    ? t('saasTenant.dataSource.relations.originManual')
    : t('saasTenant.dataSource.relations.originInferred')
}

// ===== 已保存的关联表格 =====

const savedColumns = computed<TableColumn[]>(() => [
  { key: 'relation', label: t('saasTenant.dataSource.relations.colRelation'), thAlign: 'left', tdAlign: 'left' },
  { key: 'type', label: t('saasTenant.dataSource.relations.colType'), width: '110px' },
  { key: 'origin', label: t('saasTenant.dataSource.relations.colOrigin'), width: '220px' },
  { key: 'actions', label: t('saasTenant.dataSource.relations.colAction'), width: '90px' },
])

// 删除防重复提交：同一时刻只允许一个删除请求在途
const deletingKey = ref<string | null>(null)

function relationKey(row: any): string {
  return `${row.from_table}.${row.from_column}|${row.to_table}.${row.to_column}`
}

async function removeRelation(row: any) {
  const key = relationKey(row)
  if (deletingKey.value !== null) return
  deletingKey.value = key
  try {
    await deleteRelationApi({
      from_table: row.from_table,
      from_column: row.from_column,
      to_table: row.to_table,
      to_column: row.to_column,
    })
    await loadSaved()
    emit('changed')
  } catch (e: any) {
    toast.error(e?.message || t('saasTenant.dataSource.relations.errorDelete'))
  } finally {
    deletingKey.value = null
  }
}

// ===== 手动添加 =====

const manual = ref({
  fromTable: '',
  fromColumn: '',
  toTable: '',
  toColumn: '',
  relationType: 'many_to_one',
  description: '',
})

function columnsOf(tableName: string): string[] {
  const table = registeredTables.value.find(t => tableNameOf(t) === tableName)
  const columns = table?.metadata?.columns
  return (Array.isArray(columns) ? columns : []).map((c: any) => c.name).filter((n: any) => typeof n === 'string')
}

const fromColumnOptions = computed(() => columnsOf(manual.value.fromTable))
const toColumnOptions = computed(() => columnsOf(manual.value.toTable))

// 切换表时字段选项随之变化：重置为该表第一个字段
watch(() => manual.value.fromTable, () => {
  manual.value.fromColumn = fromColumnOptions.value[0] || ''
})
watch(() => manual.value.toTable, () => {
  manual.value.toColumn = toColumnOptions.value[0] || ''
})

function initManualForm() {
  const first = tableNameOf(registeredTables.value[0] || null)
  const second = tableNameOf(registeredTables.value[1] || registeredTables.value[0] || null)
  manual.value = {
    fromTable: first,
    fromColumn: columnsOf(first)[0] || '',
    toTable: second,
    toColumn: columnsOf(second)[0] || '',
    relationType: 'many_to_one',
    description: '',
  }
}

const addingRelation = ref(false)

async function addManual() {
  if (addingRelation.value) return
  const m = manual.value
  if (!m.fromTable || !m.fromColumn || !m.toTable || !m.toColumn) return
  addingRelation.value = true
  try {
    // 手动添加发送所选基数，origin 由后端补 manual
    await addRelationApi({
      from_table: m.fromTable,
      from_column: m.fromColumn,
      to_table: m.toTable,
      to_column: m.toColumn,
      relation_type: m.relationType,
      description: m.description || undefined,
    })
    manual.value.description = ''
    toast.success(t('saasTenant.dataSource.relations.toastAdded'))
    await loadSaved()
    emit('changed')
  } catch (e: any) {
    toast.error(e?.message || t('saasTenant.dataSource.relations.errorAdd'))
  } finally {
    addingRelation.value = false
  }
}

// ===== 打开时加载（注册须在全部 ref 声明之后：immediate 回调同步执行） =====
// immediate：支持「首挂即打开」的挂载方式（向导完成页/测试直接以 visible=true 挂载）
watch(() => props.visible, (v) => {
  if (!v) return
  void openModal()
}, { immediate: true })
</script>
