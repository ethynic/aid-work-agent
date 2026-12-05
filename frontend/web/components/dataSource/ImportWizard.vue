<template>
  <BaseModal
    :model-value="visible"
    :title="$t('saasTenant.dataSource.wizard.title')"
    size="xl"
    mode="create"
    :show-fullscreen="false"
    @update:model-value="onVisibleChange"
  >
    <!-- 步骤条：② 名称随来源变化；已完成显示对勾、当前高亮（对照原型 .stepper）。
         sticky 置于滚动区顶部，长内容滚动时步骤条不消失 -->
    <div class="sticky top-0 z-10 -mx-6 -mt-4 px-6 pt-4 pb-3 bg-surface border-b border-default">
      <div class="flex items-center">
        <template v-for="(s, i) in steps" :key="s.key">
          <div
            class="flex items-center gap-2 text-[13px] whitespace-nowrap"
            :class="step > s.n ? 'text-default' : step === s.n ? 'text-primary-600 font-medium' : 'text-muted'"
          >
            <span
              class="inline-flex items-center justify-center w-[22px] h-[22px] rounded-full border text-xs font-semibold"
              :class="step > s.n
                ? 'border-success-600 bg-success-100 text-success-700'
                : step === s.n
                  ? 'border-primary-600 bg-primary-600 text-white'
                  : 'border-gray-300 bg-surface text-muted'"
            >{{ step > s.n ? '✓' : s.n }}</span>
            <span>{{ s.label }}</span>
          </div>
          <span v-if="i < steps.length - 1" class="flex-1 min-w-6 mx-3 border-t border-default" aria-hidden="true"></span>
        </template>
      </div>
    </div>

    <!-- ① 选择来源 -->
    <ImportSourceStep
      v-if="step === 1"
      :source="source"
      :files="files"
      :connectors="connectors"
      :connector-id="connectorId"
      @update:source="onPickSource"
      @update:connector-id="connectorId = $event"
      @add-files="addFiles"
      @remove-file="removeFile"
      @create-connector="emit('create-connector')"
    />

    <!-- ② 检查工作表（文件）：只显示需要确认的文件 -->
    <ImportCheckStep
      v-else-if="step === 2 && source === 'file'"
      :files="confirmFiles"
      :busy="confirming"
      @rechoose="rechooseFile"
    />

    <!-- ② 选择数据表（数据库） -->
    <ImportPickStep
      v-else-if="step === 2 && source === 'db'"
      :connectors="connectors"
      :connector-id="connectorId"
      :tables="remoteTables"
      :loading="loadingTables"
      :picked="picked"
      @update:connector-id="onSwitchConnector"
      @update:picked="picked = $event"
      @create-connector="emit('create-connector')"
    />

    <template #footer>
      <template v-if="step === 1">
        <BaseButton intent="secondary" :disabled="parsing" @click="close">
          {{ $t('common.button.cancel') }}
        </BaseButton>
        <BaseButton :disabled="nextDisabled" data-test="wizard-next" @click="goNext">
          {{ parsing ? $t('saasTenant.dataSource.wizard.parsing') : $t('saasTenant.dataSource.wizard.next') }}
        </BaseButton>
      </template>
      <template v-else>
        <BaseButton intent="secondary" :disabled="confirming" data-test="wizard-back" @click="step = 1">
          {{ $t('saasTenant.dataSource.wizard.prev') }}
        </BaseButton>
        <BaseButton :disabled="continueDisabled" data-test="wizard-continue" @click="parseAndContinue">
          {{ confirming ? $t('saasTenant.dataSource.wizard.parsingBusy') : $t('saasTenant.dataSource.wizard.parseAndContinue', { n: continueCount }) }}
        </BaseButton>
      </template>
    </template>
  </BaseModal>
</template>

<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import ImportSourceStep from './ImportSourceStep.vue'
import ImportCheckStep from './ImportCheckStep.vue'
import ImportPickStep from './ImportPickStep.vue'
import {
  uploadExcelStream,
  confirmUploadStream,
  listRemoteTables,
  importTables,
  type Connector,
  type RemoteTable,
  type SchemaInfo,
  type SheetValidation,
  type UploadStreamCallbacks,
} from '@/api/dataSource'
import { formatFileSize, type WizardFile } from './wizardTypes'

const props = withDefaults(defineProps<{
  visible: boolean
  connectors: Connector[]
  /** 来源与连接器由页面预置（空状态卡片、行内快捷入口、连接器保存后自动选中等） */
  source?: 'file' | 'db' | null
  connectorId?: string | null
}>(), {
  source: null,
  connectorId: null,
})

const emit = defineEmits<{
  'update:visible': [v: boolean]
  'update:source': [s: 'file' | 'db' | null]
  'update:connectorId': [id: string | null]
  /** 解析完成交接：页面调用现有 Schema 审核弹框（③④ 由下一任务实现） */
  complete: [schemas: SchemaInfo[]]
  'create-connector': []
}>()

const { t } = useI18n()
const toast = useToast()

// ===== 向导状态（每次打开重置） =====
const step = ref<1 | 2>(1)
const source = ref<'file' | 'db' | null>(null)
const connectorId = ref<string | null>(null)

const files = ref<WizardFile[]>([])
const collectedSchemas = ref<SchemaInfo[]>([])

const remoteTables = ref<RemoteTable[]>([])
const loadingTables = ref(false)
const picked = ref<string[]>([])

const parsing = ref(false)
const confirming = ref(false)

const steps = computed(() => [
  { key: 'source', n: 1, label: t('saasTenant.dataSource.wizard.stepSource') },
  { key: 'tables', n: 2, label: source.value === 'db'
    ? t('saasTenant.dataSource.wizard.stepPick')
    : t('saasTenant.dataSource.wizard.stepCheck') },
  { key: 'review', n: 3, label: t('saasTenant.dataSource.wizard.stepReview') },
  { key: 'done', n: 4, label: t('saasTenant.dataSource.wizard.stepDone') },
])

// 多文件按顺序逐个走现有流式接口；cancel 句柄随时可中止（关闭向导时）。
// 声明须在 immediate watch 之前，避免初始化顺序问题
let activeCancel: { cancel: () => void } | null = null

function cancelActiveUpload() {
  if (activeCancel) {
    activeCancel.cancel()
    activeCancel = null
  }
}

// 打开时从 props 初始化（含首挂即打开的场景）；关闭时中止进行中的上传
watch(() => props.visible, (v) => {
  if (v) {
    resetWizard()
  } else {
    cancelActiveUpload()
  }
}, { immediate: true })

// 页面侧在向导打开期间更新连接器（如就地新建连接器保存后自动选中）时同步本地选中
watch(() => props.connectorId, (id) => {
  if (id !== null && id !== connectorId.value) connectorId.value = id
})

function resetWizard() {
  step.value = 1
  source.value = props.source ?? null
  connectorId.value = props.connectorId ?? null
  files.value = []
  collectedSchemas.value = []
  remoteTables.value = []
  loadingTables.value = false
  picked.value = []
  parsing.value = false
  confirming.value = false
}

function onVisibleChange(v: boolean) {
  // create 模式点遮罩不关闭；这里只处理组件内部的关闭入口（右上角 X）
  emit('update:visible', v)
}

function close() {
  emit('update:visible', false)
}

onBeforeUnmount(cancelActiveUpload)

// ===== ① 选择来源 =====

function onPickSource(s: 'file' | 'db') {
  source.value = s
  // 进入数据库分支时默认选中第一个连接器（与原型一致）
  if (s === 'db' && !connectorId.value && props.connectors.length > 0) {
    connectorId.value = props.connectors[0].id
  }
}

function addFiles(list: File[]) {
  for (const file of list) {
    const key = `${file.name}:${file.size}:${file.lastModified}`
    if (files.value.some(f => f.key === key)) continue
    files.value.push({
      key,
      file,
      name: file.name,
      sizeText: formatFileSize(file.size),
      stage: 'idle',
      fileId: '',
      errorMsg: '',
      sheets: [],
      selected: {},
      open: {},
      headerRow: {},
    })
  }
  void runParseQueue()
}

function removeFile(key: string) {
  files.value = files.value.filter(f => f.key !== key)
}

// ② 的「重新选择文件」（原型 rechoose-file）：移除该文件；
// 没有其他待确认文件时回到第①步，否则留在第②步继续处理剩余文件
function rechooseFile(key: string) {
  removeFile(key)
  if (confirmFiles.value.length === 0) step.value = 1
}

async function runParseQueue() {
  if (parsing.value) return
  parsing.value = true
  try {
    // 循环直到没有 idle 文件（覆盖解析期间新加入的文件）；
    // 向导已关闭就不再开始下一张——每张都会触发服务端 AI 推断，避免白花费用
    while (props.visible) {
      const next = files.value.find(f => f.stage === 'idle')
      if (!next) break
      await parseOne(next)
    }
  } finally {
    parsing.value = false
    activeCancel = null
    maybeAutoHandoff()
  }
}

function applyValidation(f: WizardFile, sheets: SheetValidation[]) {
  f.sheets = sheets
  const selected: Record<string, boolean> = {}
  const open: Record<string, boolean> = {}
  const headerRow: Record<string, number> = {}
  for (const s of sheets) {
    selected[s.sheet_name] = s.verdict !== 'error'
    // 只展开需要决定的表：ok 折叠，fixable / error 展开
    open[s.sheet_name] = s.verdict !== 'ok'
    headerRow[s.sheet_name] = s.header_row || 1
  }
  f.selected = selected
  f.open = open
  f.headerRow = headerRow
}

function parseOne(f: WizardFile): Promise<void> {
  // 标记解析中：chip 的「解析中」文案与「解析中禁移」都依赖它
  f.stage = 'parsing'
  return new Promise((resolve) => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      activeCancel = null
      resolve()
    }
    const callbacks: UploadStreamCallbacks = {
      onValidation: (sheets) => applyValidation(f, sheets),
      onNeedsConfirmation: (fileId) => {
        f.fileId = fileId
        f.stage = 'needs-confirm'
        finish()
      },
      onComplete: (schemas) => {
        if (schemas.length > 0) {
          collectedSchemas.value.push(...schemas)
          f.stage = 'done'
        } else {
          f.stage = 'failed'
          f.errorMsg = t('saasTenant.dataSource.msg.noValidSchema')
          toast.error(f.errorMsg)
        }
        finish()
      },
      onError: (message, validation) => {
        if (validation?.sheets?.length) {
          // 结构校验整体拒绝（全部无法导入）：留在 ② 展示错误与改法
          applyValidation(f, validation.sheets)
          f.stage = 'needs-confirm'
        } else {
          f.stage = 'failed'
          f.errorMsg = message || t('saasTenant.dataSource.msg.uploadFailed')
          toast.error(f.errorMsg)
        }
        finish()
      },
    }
    activeCancel = uploadExcelStream(f.file, callbacks)
  })
}

// 全部可导入的文件不在 ② 停留：解析完成且没有需要确认的文件时直接交接审核
function maybeAutoHandoff() {
  if (!props.visible) return
  if (confirmFiles.value.length > 0) return
  if (collectedSchemas.value.length > 0) {
    emitComplete()
  }
}

const confirmFiles = computed(() => files.value.filter(f => f.stage === 'needs-confirm' && f.sheets.length > 0))

const nextDisabled = computed(() => {
  if (parsing.value) return true
  if (source.value === 'db') return !connectorId.value
  if (source.value === 'file') {
    // 已选至少一个文件可点；仅剩失败文件时无从继续
    return files.value.length === 0 || confirmFiles.value.length === 0
  }
  return true
})

function goNext() {
  if (nextDisabled.value) return
  if (source.value === 'db') {
    step.value = 2
    void loadRemoteTables()
  } else {
    step.value = 2
  }
}

// ===== ② 选择数据表（数据库） =====

async function loadRemoteTables() {
  if (!connectorId.value) return
  loadingTables.value = true
  remoteTables.value = []
  picked.value = []
  try {
    remoteTables.value = await listRemoteTables(connectorId.value)
  } catch (e: any) {
    toast.error(e?.message || t('saasTenant.dataSource.msg.remoteTablesFailed'))
  } finally {
    loadingTables.value = false
  }
}

function onSwitchConnector(id: string) {
  if (id === connectorId.value) return
  connectorId.value = id
  if (step.value === 2) void loadRemoteTables()
}

// ===== ② 解析并继续 =====

const continueCount = computed(() => {
  if (source.value === 'db') return picked.value.length
  return confirmFiles.value.reduce((sum, f) => {
    return sum + f.sheets.filter(s => s.verdict !== 'error' && f.selected[s.sheet_name]).length
  }, 0)
})

const continueDisabled = computed(() => continueCount.value === 0 || confirming.value)

function emitComplete(schemas: SchemaInfo[] = collectedSchemas.value) {
  emit('complete', schemas)
}

async function parseAndContinue() {
  if (continueDisabled.value) return
  confirming.value = true
  try {
    if (source.value === 'db') {
      // 一次请求导入所选表（逐表进度由下一任务实现）
      const result = await importTables(connectorId.value!, [...picked.value])
      // 等待期间向导被关闭：结果作废，不再交接审核
      if (!props.visible) return
      emitComplete(result.schemas || [])
    } else {
      // 逐个文件确认：沿用现有 confirmUploadStream 与回调结构
      for (const f of confirmFiles.value) {
        // 等待期间向导被关闭：不再确认下一张
        if (!props.visible) return
        const sheets = f.sheets
          .filter(s => s.verdict !== 'error')
          .map(s => ({
            sheet_name: s.sheet_name,
            header_row: f.headerRow[s.sheet_name] || s.header_row || 1,
            selected: !!f.selected[s.sheet_name],
          }))
        const unselected = f.sheets
          .filter(s => s.verdict !== 'error' && !f.selected[s.sheet_name])
          .map(s => ({
            sheet_name: s.sheet_name,
            header_row: f.headerRow[s.sheet_name] || s.header_row || 1,
            selected: false,
          }))
        if (!f.fileId) continue
        await confirmOne(f, { file_id: f.fileId, sheets: [...sheets, ...unselected], filename: f.name })
      }
      // 全部确认失败时停在 ②（错误已 toast），不交出空结果；向导已关闭同样不交接
      if (props.visible && collectedSchemas.value.length > 0) {
        emitComplete(collectedSchemas.value)
      }
    }
  } catch (e: any) {
    toast.error(e?.message || t('saasTenant.dataSource.msg.importFailed'))
  } finally {
    confirming.value = false
  }
}

function confirmOne(f: WizardFile, payload: {
  file_id: string
  sheets: { sheet_name: string; header_row: number; selected: boolean }[]
  filename?: string
}): Promise<void> {
  return new Promise((resolve) => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      activeCancel = null
      resolve()
    }
    const callbacks: UploadStreamCallbacks = {
      onNeedsConfirmation: () => finish(),
      onComplete: (schemas) => {
        collectedSchemas.value.push(...schemas)
        f.stage = 'done'
        finish()
      },
      onError: (message) => {
        f.stage = 'failed'
        f.errorMsg = message || t('saasTenant.dataSource.msg.uploadFailed')
        toast.error(f.errorMsg)
        finish()
      },
    }
    activeCancel = confirmUploadStream(payload, callbacks)
  })
}
</script>
