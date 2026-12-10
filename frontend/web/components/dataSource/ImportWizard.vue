<template>
  <BaseModal
    :model-value="visible"
    :title="$t('saasTenant.dataSource.wizard.title')"
    size="xl"
    mode="create"
    :show-fullscreen="false"
    @update:model-value="onVisibleChange"
  >
    <!-- 步骤条固定在标题下方、不随内容滚动（对照原型 .stepper + .wizard-body）；内容区自己滚动。
         -mt-4 抵消弹窗内容区上内边距，让步骤条贴住标题栏分隔线（原型如此） -->
    <div class="flex flex-col h-full">
      <div class="shrink-0 -mx-6 -mt-4 px-6 pt-1 pb-4 bg-surface border-b border-default">
        <!-- 步骤条：② 名称随来源变化；已完成显示对勾、当前高亮（对照原型 .stepper） -->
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

      <div class="flex-1 min-h-0 overflow-y-auto pt-4">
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

        <!-- ③ 审核并入库：逐表解析边审核，入库后切 ④ -->
        <ImportReviewStep
          v-else-if="step === 3"
          v-model:items="reviewItems"
          :allowed-agent-ids="allowedAgentIds"
          :agent-name="agentName"
          :can-edit-agents="canEditAgents"
          :parse-busy="parseBusy"
          :on-queue-idle="onReviewQueueIdle"
          @stop-parsing="stopParsing"
          @resume-parsing="onResumeParsing"
          @reparse="onReparse"
          @back="onReviewBack"
          @edit-agents="emit('edit-agents')"
          @finished="step = 4"
        />

        <!-- ④ 完成：结果汇总与下一步引导 -->
        <ImportDoneStep
          v-else
          v-model:items="reviewItems"
          :allowed-agent-ids="allowedAgentIds"
          :agent-name="agentName"
          :can-edit-agents="canEditAgents"
          @edit-agents="emit('edit-table-agents', $event)"
          @infer-relations="emitInferRelations"
          @close="onDoneClose"
        />
      </div>
    </div>

    <template v-if="step <= 2" #footer>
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
          {{ confirming ? $t('saasTenant.dataSource.wizard.parsingBusy') : $t('saasTenant.dataSource.wizard.parseAndContinue', { n: continueCount }, continueCount) }}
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
import ImportReviewStep from './ImportReviewStep.vue'
import ImportDoneStep from './ImportDoneStep.vue'
import { diffNewColumns } from './reviewHelpers'
import type { ExistingTableInfo, ReviewItem } from './reviewTypes'
import {
  uploadExcelStream,
  confirmUploadStream,
  listRemoteTables,
  listSchemas,
  getSchemaNameIndex,
  importTables,
  type Connector,
  type RemoteTable,
  type SchemaDocument,
  type SchemaInfo,
  type SchemaNameIndexItem,
  type SheetValidation,
  type UploadStreamCallbacks,
} from '@/api/dataSource'
import { formatDateTime } from '@/utils/date'
import { formatFileSize, type WizardFile } from './wizardTypes'

/**
 * 对外接口（页面接入按此对接，保持稳定）：
 * props：visible / connectors / source / connectorId（原有）；
 *   allowedAgentIds：本批新表可用智能体名单（空数组=全部智能体，页面在用户「更改」后回传）；
 *   agentName：智能体 ID → 显示名（③④ 展示用，原样透传）；
 *   repair：列表页「源已失效 → 重新上传」入口，table_name 相同的解析结果默认选「更新字段」；
 *   canEditAgents：是否允许编辑可用智能体名单（默认 true，false 时 ③④ 隐藏「更改」/「设置」）。
 * emits：update:visible / update:source / update:connectorId / create-connector（原有）；
 *   edit-agents：③ 顶部点「更改」（整批新表的可用智能体）；
 *   edit-table-agents：④ 点「设置」，payload 为本批新入库（saved）的表，带 docId；
 *   infer-relations：④ 点「推断」，payload 为本批已入库（saved/updated）的表名数组；
 *   finished：向导关闭且本批有表写入时发出（先 update:visible=false 再发出，含 X 关闭与保存中途关闭），
 *     页面据此刷新列表、连接器与关联数。
 */
const props = withDefaults(defineProps<{
  visible: boolean
  connectors: Connector[]
  /** 来源与连接器由页面预置（空状态卡片、行内快捷入口、连接器保存后自动选中等） */
  source?: 'file' | 'db' | null
  connectorId?: string | null
  /** 本批新表可用智能体（空数组=全部智能体） */
  allowedAgentIds?: string[]
  /** 智能体 ID → 显示名（③④ 展示用） */
  agentName?: (id: string) => string | undefined
  /** 「源已失效 → 重新上传」：本批解析结果中 table_name 相同的表默认选「更新字段」 */
  repair?: { docId: number; tableName: string } | null
  /** 是否允许编辑可用智能体名单（false 时 ③④ 不显示「更改」/「设置」按钮）；页面传角色判断 */
  canEditAgents?: boolean
}>(), {
  source: null,
  connectorId: null,
  allowedAgentIds: () => [],
  agentName: undefined,
  repair: null,
  canEditAgents: true,
})

const emit = defineEmits<{
  'update:visible': [v: boolean]
  'update:source': [s: 'file' | 'db' | null]
  'update:connectorId': [id: string | null]
  'create-connector': []
  'edit-agents': []
  'edit-table-agents': [item: ReviewItem]
  'infer-relations': [tableNames: string[]]
  finished: []
}>()

const { t } = useI18n()
const toast = useToast()

// ===== 向导状态（每次打开重置） =====
const step = ref<1 | 2 | 3 | 4>(1)
const source = ref<'file' | 'db' | null>(null)
const connectorId = ref<string | null>(null)

const files = ref<WizardFile[]>([])

const remoteTables = ref<RemoteTable[]>([])
const loadingTables = ref(false)
const picked = ref<string[]>([])

/** ① 文件 chip 的解析队列进行中；confirming：② 确认上传进行中 */
const parsing = ref(false)
const confirming = ref(false)

// ===== ③④ 审核批 =====
const reviewItems = ref<ReviewItem[]>([])
/** 解析循环进行中：同一时刻只跑一个循环，继续/重新解析按钮禁用 */
const parseBusy = ref(false)
/** 用户要求停止解析：循环不再开始下一张；数据库正在解析的那张等它返回后照常填好 */
const parseStopped = ref(false)
/** 数据库逐表解析正在等待返回的那一项 */
const inFlightKey = ref<string | null>(null)
/** 审核项 key → 文件 key（文件来源的停止/继续/重新解析按文件分组重新上传） */
const itemFileKeys = new Map<string, string>()
/** 已收到校验结果的文件 key（「全部文件已出校验结果」判断用） */
const validatedFileKeys = new Set<string>()

// ===== 文件重复表预检（进入③的文件批次取一次） =====
const nameIndex = ref<SchemaNameIndexItem[] | null>(null)
/** 已存在表的展示信息（导入时间、现有字段数等）按 docId 记录已取到的，晚到的已存在项仍会补取 */
const existingInfoDocIds = new Set<number>()

const steps = computed(() => [
  { key: 'source', n: 1, label: t('saasTenant.dataSource.wizard.stepSource') },
  { key: 'tables', n: 2, label: source.value === 'db'
    ? t('saasTenant.dataSource.wizard.stepPick')
    : t('saasTenant.dataSource.wizard.stepCheck') },
  { key: 'review', n: 3, label: t('saasTenant.dataSource.wizard.stepReview') },
  { key: 'done', n: 4, label: t('saasTenant.dataSource.wizard.stepDone') },
])

// 多文件按顺序逐个走现有流式接口；cancel 句柄随时可中止（关闭向导/停止解析时）。
// 声明须在 immediate watch 之前，避免初始化顺序问题
let activeCancel: { cancel: () => void } | null = null
/** 中止流时同步放行等待中的 parseOne/confirmOne，避免停止解析后循环挂起 */
let activeSettle: (() => void) | null = null

function cancelActiveUpload() {
  if (activeCancel) {
    activeCancel.cancel()
    activeCancel = null
  }
  if (activeSettle) {
    const settle = activeSettle
    activeSettle = null
    settle()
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
  remoteTables.value = []
  loadingTables.value = false
  picked.value = []
  parsing.value = false
  confirming.value = false
  reviewItems.value = []
  parseBusy.value = false
  parseStopped.value = false
  inFlightKey.value = null
  itemFileKeys.clear()
  validatedFileKeys.clear()
  nameIndex.value = null
  existingInfoDocIds.clear()
  // 快捷入口（连接器行内「导入」）：直接进入第②步并加载表列表，不停在①
  if (props.visible && source.value === 'db' && connectorId.value) {
    step.value = 2
    void loadRemoteTables()
  }
}

/** 本批是否有表已写入（含保存中的那张）：关闭向导时据此决定是否发 finished 让页面刷新列表 */
function batchWritten() {
  return reviewItems.value.some(it => ['saved', 'updated', 'saving'].includes(it.status))
}

function onVisibleChange(v: boolean) {
  // create 模式点遮罩不关闭；这里只处理组件内部的关闭入口（右上角 X）
  emit('update:visible', v)
  if (v === false && batchWritten()) emit('finished')
}

function close() {
  emit('update:visible', false)
  if (batchWritten()) emit('finished')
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
  parseStopped.value = false
  if (list.length > 0) {
    // 拖拽上传不经过卡片点击（不会 emit update:source），这里直接选中文件来源
    source.value = 'file'
  }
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
      parsedSchemas: {},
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
    // 向导已关闭或用户已停止解析就不再开始下一张——每张都会触发服务端 AI 推断，避免白花费用
    while (props.visible && !parseStopped.value) {
      const next = files.value.find(f => f.stage === 'idle')
      if (!next) break
      await parseOne(next)
    }
  } finally {
    parsing.value = false
    activeCancel = null
    maybeAutoAdvance()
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

/**
 * 校验结果到达：只有全部工作表都是 ok 才建审核项（边解析边审核）；存在非 ok 工作表
 * （fixable，或 confirm_on_error 协商下的 error）不建项，等 needs_confirmation 把文件
 * 置为 needs-confirm 后由 maybeAutoAdvance 自动进入②，用户能看到无法导入工作表的原因。
 * maybeAutoAdvance 的完整判定顺序：还有文件未出校验结果 → 等；有需确认文件 → 自动进②；
 * 否则有审核项 → 自动进③。
 */
function onFileValidated(f: WizardFile, sheets: SheetValidation[]) {
  validatedFileKeys.add(f.key)
  if (sheets.some(s => s.verdict !== 'ok')) return
  createItemsForSheets(f, sheets)
  maybeAutoAdvance()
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
      activeSettle = null
      resolve()
    }
    activeSettle = finish
    const callbacks: UploadStreamCallbacks = {
      onValidation: (sheets) => {
        applyValidation(f, sheets)
        onFileValidated(f, sheets)
      },
      onSheetDone: (_current, _total, sheetName, tableName, schema) => fillFileSheet(f, sheetName, tableName, schema),
      onNeedsConfirmation: (fileId) => {
        f.fileId = fileId
        f.stage = 'needs-confirm'
        finish()
      },
      onComplete: (schemas) => {
        // sheet_done 已逐张填充（新后端）；complete 兜底补齐仍解析中的项（老后端）
        fillFromComplete(schemas, f)
        if (schemas.length > 0) {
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
          f.stage = 'needs-confirm'
          applyValidation(f, validation.sheets)
          onFileValidated(f, validation.sheets)
        } else {
          f.stage = 'failed'
          f.errorMsg = message || t('saasTenant.dataSource.msg.uploadFailed')
          toast.error(f.errorMsg)
          // 该文件已建出的解析项不会再有结果，停止并写原因
          markFileParsingStopped(f, f.errorMsg)
        }
        finish()
      },
    }
    activeCancel = uploadExcelStream(f.file, callbacks)
  })
}

// 校验结果收口后的自动前进：还有文件未出校验结果 → 等；有需确认文件 → 自动进②
// （对照原型 useFile，①的文件标签没有需确认提示）；否则有审核项 → 自动进③
function maybeAutoAdvance() {
  if (!props.visible || step.value !== 1) return
  // 还有文件未出校验结果就先等
  if (files.value.some(f => f.stage === 'idle' || (f.stage === 'parsing' && !validatedFileKeys.has(f.key)))) return
  if (confirmFiles.value.length > 0) {
    step.value = 2
    return
  }
  if (reviewItems.value.length === 0) return
  enterReview()
}

const confirmFiles = computed(() => files.value.filter(f => f.stage === 'needs-confirm' && f.sheets.length > 0))

const nextDisabled = computed(() => {
  if (parsing.value) return true
  if (source.value === 'db') return !connectorId.value
  if (source.value === 'file') {
    // 已选至少一个文件可点：有待确认文件进②；没有待确认文件时，有已解析完成的文件（缓存重建）
    // 或待解析的文件（被上一步中断后重置为 idle）也可点；仅剩失败文件时无从继续
    if (files.value.length === 0) return true
    if (confirmFiles.value.length > 0) return false
    return !files.value.some(f => f.stage === 'done' || f.stage === 'idle')
  }
  return true
})

function goNext() {
  if (nextDisabled.value) return
  if (source.value === 'db') {
    step.value = 2
    void loadRemoteTables()
  } else if (confirmFiles.value.length > 0) {
    step.value = 2
  } else {
    // 没有待确认文件：重建缓存项（done 文件走缓存）直接进③；
    // 有被上一步中断的 idle 文件则重新发起解析（整份重传，可接受的代价）
    enterReview()
    if (files.value.some(f => f.stage === 'idle')) {
      parseStopped.value = false
      void runParseQueue()
    }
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

// ===== ② 解析并继续：建审核项进入③，逐表解析边审核 =====

const continueCount = computed(() => {
  if (source.value === 'db') return picked.value.length
  return confirmFiles.value.reduce((sum, f) => {
    return sum + f.sheets.filter(s => s.verdict !== 'error' && f.selected[s.sheet_name]).length
  }, 0)
})

const continueDisabled = computed(() => continueCount.value === 0 || confirming.value)

/**
 * 用解析缓存重建已解析完成文件的审核项（上一步回退后再前进，对照原型 buildBatch）：
 * 只处理文件来源、stage='done' 且没有 fileId 的直传文件（确认过的文件回②走确认路径）；
 * 只建用户勾选的工作表；key 已存在的项跳过，有缓存的直接置待审核并做已存在预检。
 */
function rebuildDoneFileItems() {
  if (source.value !== 'file') return
  for (const f of files.value) {
    if (f.stage !== 'done' || f.fileId || confirmFiles.value.some(c => c.key === f.key)) continue
    const chosen = f.sheets.filter(s => s.verdict !== 'error' && f.selected[s.sheet_name])
    createItemsForSheets(f, chosen)
    for (const s of chosen) {
      const cached = f.parsedSchemas[s.sheet_name]
      if (cached) applySchemaToItem(fileItemKey(f, s.sheet_name), cached)
    }
  }
}

/** 进入③；文件来源先重建缓存项，再取一次判重索引（重复表入库前标出） */
function enterReview() {
  step.value = 3
  if (source.value === 'file') {
    rebuildDoneFileItems()
    void loadNameIndex()
  }
}

async function parseAndContinue() {
  if (continueDisabled.value) return
  parseStopped.value = false
  if (source.value === 'db') {
    // 按所选顺序建「解析中」项并进入③，随后逐表调用现有导入接口
    createItemsForDbTables([...picked.value])
    enterReview()
    void runDbParseLoop()
    return
  }
  confirming.value = true
  try {
    // 为全部待确认文件的所选工作表建项，进入③后再逐文件确认（确认流继续逐张填充）
    for (const f of confirmFiles.value) {
      createItemsForSheets(f, f.sheets.filter(s => s.verdict !== 'error' && f.selected[s.sheet_name]))
    }
    enterReview()
    for (const f of confirmFiles.value) {
      // 等待期间向导被关闭、已回上一步（step 离开③，审核项已清空）或用户已停止解析：不再确认下一张
      if (!props.visible || step.value !== 3 || parseStopped.value) return
      const chosenNames = f.sheets
        .filter(s => s.verdict !== 'error' && f.selected[s.sheet_name])
        .map(s => s.sheet_name)
      // 上一步回退后再次前进：命中缓存的工作表直接置待审核，不重复调用 AI；
      // 只解析没有缓存的（改过表头行或首次确认），全部命中则不发请求
      const toParse = chosenNames.filter(name => !f.parsedSchemas[name])
      for (const name of chosenNames) {
        const cached = f.parsedSchemas[name]
        if (cached) applySchemaToItem(fileItemKey(f, name), cached)
      }
      if (toParse.length === 0) {
        // 全部所选工作表都命中缓存：文件置回已解析；全部无法导入（没有所选工作表）的
        // 文件保持 needs-confirm，仍属于②待确认（用户去改文件或重新选择）
        if (chosenNames.length > 0) f.stage = 'done'
        continue
      }
      const sheets = f.sheets
        .filter(s => s.verdict !== 'error' && f.selected[s.sheet_name])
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
      await confirmOne(f, { file_id: f.fileId, sheets: [...sheets, ...unselected], parse_sheets: toParse, filename: f.name })
    }
  } finally {
    confirming.value = false
  }
}

// ===== ③ 审核批：建项 / 填充 / 判重预检 =====

function fileItemKey(f: WizardFile, sheetName: string): string {
  return `file:${f.key}:${sheetName}`
}

function makeReviewItem(partial: Pick<ReviewItem, 'key' | 'sourceType' | 'sourceLabel' | 'listLabel' | 'schema'>): ReviewItem {
  return {
    status: 'parsing',
    removedColumns: [],
    existing: null,
    error: '',
    editedColumns: [],
    ...partial,
  }
}

/** 文件来源：为工作表建「解析中」项（key 已存在的不重建，重新上传时不产生重复项） */
function createItemsForSheets(f: WizardFile, sheets: SheetValidation[]) {
  const additions: ReviewItem[] = []
  for (const s of sheets) {
    if (s.verdict === 'error') continue
    const key = fileItemKey(f, s.sheet_name)
    if (reviewItems.value.some(it => it.key === key)) continue
    itemFileKeys.set(key, f.key)
    additions.push(makeReviewItem({
      key,
      sourceType: 'file',
      sourceLabel: `${f.name} · ${s.sheet_name}`,
      listLabel: s.sheet_name,
      // 占位结构：table_name 先按工作表名，source_info 为文件名（与后端判重键一致），解析完成整条覆盖
      schema: { table_name: s.sheet_name, description: '', source_info: f.name, columns: [] },
    }))
  }
  if (additions.length > 0) reviewItems.value = [...reviewItems.value, ...additions]
}

/** 数据库来源：按所选顺序建「解析中」项（schema 先放占位，逐表解析后覆盖） */
function createItemsForDbTables(tableNames: string[]) {
  const connName = props.connectors.find(c => c.id === connectorId.value)?.name ?? ''
  const additions = tableNames.map(name => {
    const key = `db:${connectorId.value}:${name}`
    itemFileKeys.delete(key)
    return makeReviewItem({
      key,
      sourceType: 'database',
      sourceLabel: `${connName} · ${name}`,
      listLabel: connName,
      schema: { table_name: name, description: '', source_info: '', columns: [] },
    })
  })
  reviewItems.value = [...reviewItems.value, ...additions]
}

function patchReviewItem(key: string, mutate: (draft: ReviewItem) => void) {
  reviewItems.value = reviewItems.value.map((it) => {
    if (it.key !== key) return it
    const draft: ReviewItem = {
      ...it,
      schema: { ...it.schema, columns: [...it.schema.columns] },
      removedColumns: [...it.removedColumns],
      editedColumns: [...it.editedColumns],
      existing: it.existing ? { ...it.existing } : null,
    }
    mutate(draft)
    return draft
  })
}

/**
 * 判重预检（仅文件来源）：先匹配「源已失效 → 重新上传」入口（默认选更新），
 * 再按服务端判重键（同 table_name 且同 source_info）在索引里找命中项（默认跳过）。
 */
function matchExisting(item: Pick<ReviewItem, 'sourceType' | 'schema'>): ExistingTableInfo | null {
  if (item.sourceType !== 'file') return null
  if (props.repair && item.schema.table_name === props.repair.tableName) {
    return { docId: props.repair.docId, choice: 'update', sourceMissing: true }
  }
  const index = nameIndex.value
  if (!index) return null
  const hit = index.find(t => t.table_name === item.schema.table_name && t.source_info === item.schema.source_info)
  return hit ? { docId: hit.doc_id, choice: 'skip' } : null
}

/** 解析结果到达：整条覆盖占位结构，做判重预检并置待审核 */
function applySchemaToItem(key: string, schema: SchemaInfo) {
  patchReviewItem(key, (draft) => {
    draft.schema = schema
    if (!draft.existing) {
      const hit = matchExisting(draft)
      if (hit) draft.existing = hit
    }
    draft.status = 'ready'
  })
  void loadExistingInfo()
}

async function loadNameIndex() {
  try {
    const result = await getSchemaNameIndex()
    if (!props.visible) return
    nameIndex.value = result.tables || []
    // 索引晚于解析结果到达时，给已出结果但未标记的项补一次预检
    for (const it of reviewItems.value) {
      if (it.sourceType !== 'file' || it.existing || it.status === 'parsing') continue
      const hit = matchExisting(it)
      if (hit) patchReviewItem(it.key, (draft) => { if (!draft.existing) draft.existing = hit })
    }
    void loadExistingInfo()
  } catch {
    // 预检失败不阻塞导入：入库时服务端仍会判重（saveSchema existing 命中有专门处理）
  }
}

/** 已存在项的展示信息（导入时间、现有字段数、字段名列表、来源状态）：每个 docId 查到才记录，查不到下次再试 */
async function loadExistingInfo() {
  const targets = new Map<number, string>()
  for (const it of reviewItems.value) {
    if (it.existing && it.existing.importedAt === undefined
      && !existingInfoDocIds.has(it.existing.docId) && !targets.has(it.existing.docId)) {
      targets.set(it.existing.docId, it.schema.table_name)
    }
  }
  if (targets.size === 0) return
  try {
    for (const [docId, tableName] of targets) {
      const row = await findSchemaDocument(docId, tableName)
      // 只有向导已关闭才整体退出；单个文档查不到时跳过，其余已存在项照常补取
      if (!props.visible) return
      if (!row) continue
      // 至少更新了一个审核项才记「已取到」：快速上一步清空审核项后在途的返回匹配不到任何项，
      // 不记才能让下次进入补取（否则该 docId 永远缺失导入时间与字段数）
      if (applyExistingInfo(docId, row)) existingInfoDocIds.add(docId)
    }
  } catch {
    // 展示信息取不到时按缺省显示（只显示已存在标题与选项），入库不受影响
  }
}

/** keyword 按标题（[数据表] + 表名）模糊匹配：先按表名缩小范围，再按 doc id 精确取 */
async function findSchemaDocument(docId: number, tableName: string): Promise<SchemaDocument | null> {
  for (let page = 1; ; page++) {
    const result = await listSchemas({ page, pageSize: 100, keyword: tableName })
    const row = result.schemas.find(s => s.id === docId)
    if (row) return row
    if (page * 100 >= result.total) return null
  }
}

/** 把已存在信息写回匹配的审核项；返回是否至少更新了一项（没匹配到就不记「已取到」，留给下次补取） */
function applyExistingInfo(docId: number, row: SchemaDocument): boolean {
  let updated = false
  const metaColumns = Array.isArray(row.metadata?.columns) ? row.metadata!.columns : null
  reviewItems.value = reviewItems.value.map((it) => {
    if (!it.existing || it.existing.docId !== docId) return it
    updated = true
    const existing: ExistingTableInfo = { ...it.existing }
    if (row.created_at) existing.importedAt = formatDateTime(row.created_at)
    if (metaColumns) {
      existing.registeredCols = metaColumns.length
      existing.registeredColumnNames = metaColumns.map(c => c.name)
      existing.newColumns = diffNewColumns({ ...it, existing })
    }
    existing.sourceMissing = row.source_status === 'missing'
    return { ...it, existing }
  })
  return updated
}

// ===== ③ 解析控制：停止 / 继续 / 单张重新解析 =====

/** 停止解析：之后不再开始下一张，尚未开始的项立即置 stopped（数据库正在解析的那张等它返回后照常填好） */
function stopParsing() {
  parseStopped.value = true
  cancelActiveUpload()
  const inFlight = inFlightKey.value
  reviewItems.value = reviewItems.value.map((it) => {
    if (it.status !== 'parsing') return it
    // 文件流被中止后不会再有结果，全部停止；数据库只停未开始的，进行中的照常等待
    if (source.value === 'file' || it.key !== inFlight) {
      return { ...it, status: 'stopped' as const }
    }
    return it
  })
}

function onResumeParsing() {
  if (parseBusy.value) return
  if (source.value === 'db') {
    // 对全部未解析项重新按顺序解析
    reviewItems.value = reviewItems.value.map(it =>
      it.sourceType === 'database' && it.status === 'stopped' ? { ...it, status: 'parsing' as const, error: '' } : it)
    void runDbParseLoop()
  } else {
    void resumeFileParsing()
  }
}

function onReparse(key: string) {
  if (parseBusy.value) return
  const item = reviewItems.value.find(it => it.key === key)
  if (!item || item.status !== 'stopped') return
  if (item.sourceType === 'database') {
    // 只重解析这一张
    patchReviewItem(key, (draft) => { draft.status = 'parsing'; draft.error = '' })
    void runDbParseLoop()
  } else {
    // 文件来源：重新上传包含该表的文件，填充该文件停止的项
    const fileKey = itemFileKeys.get(key)
    if (fileKey) void resumeFileParsing([fileKey])
  }
}

/** 数据库逐表解析循环：同一时刻只跑一个 */
async function runDbParseLoop() {
  if (parseBusy.value) return
  parseBusy.value = true
  parseStopped.value = false
  try {
    while (props.visible && !parseStopped.value) {
      const next = reviewItems.value.find(it => it.sourceType === 'database' && it.status === 'parsing')
      if (!next) break
      await parseDbTable(next.key, next.schema.table_name)
    }
  } finally {
    parseBusy.value = false
  }
}

async function parseDbTable(key: string, tableName: string) {
  inFlightKey.value = key
  try {
    try {
      const result = await importTables(connectorId.value!, [tableName])
      // 解析途中关闭向导：请求返回后不再改动任何界面状态
      if (!props.visible) return
      const schema = result.schemas?.[0]
      if (schema) {
        applySchemaToItem(key, schema)
      } else {
        patchReviewItem(key, (draft) => { draft.status = 'stopped'; draft.error = '' })
      }
    } catch (e: any) {
      if (!props.visible) return
      patchReviewItem(key, (draft) => {
        draft.status = 'stopped'
        draft.error = e?.message || t('saasTenant.dataSource.msg.importFailed')
      })
    }
  } finally {
    if (inFlightKey.value === key) inFlightKey.value = null
  }
}

/**
 * 文件来源的继续/重新解析：重新上传包含这些工作表的文件（已确认过的走 confirm 流，
 * 只把停止的工作表标为选中；未出过结果的整文件走上传流），只填充 stopped 项，
 * 已 ready 的项忽略重复到达的结果。
 */
async function resumeFileParsing(onlyFileKeys?: string[]) {
  if (parseBusy.value) return
  parseBusy.value = true
  parseStopped.value = false
  try {
    const groups = new Map<string, ReviewItem[]>()
    for (const it of reviewItems.value) {
      if (it.status !== 'stopped') continue
      const fileKey = itemFileKeys.get(it.key)
      if (!fileKey || (onlyFileKeys && !onlyFileKeys.includes(fileKey))) continue
      const list = groups.get(fileKey) ?? []
      list.push(it)
      groups.set(fileKey, list)
    }
    for (const [fileKey, group] of groups) {
      if (!props.visible || parseStopped.value) break
      const f = files.value.find(x => x.key === fileKey)
      if (!f) continue
      reviewItems.value = reviewItems.value.map(it =>
        group.some(g => g.key === it.key) ? { ...it, status: 'parsing' as const, error: '' } : it)
      if (f.fileId) {
        // 已确认过的文件：sheets 与首次确认一致（非 error 且用户勾选的都选中，规范化派生文件
        // 保持完整、已入库的表之后取数不受影响）；parse_sheets 只让后端解析本组停止的工作表，
        // 已就绪的项不会再收到事件（本就忽略重复结果）
        const sheets = f.sheets
          .filter(s => s.verdict !== 'error')
          .map(s => ({
            sheet_name: s.sheet_name,
            header_row: f.headerRow[s.sheet_name] || s.header_row || 1,
            selected: !!f.selected[s.sheet_name],
          }))
        const parseSheets = group
          .map(it => it.key.slice(fileItemKey(f, '').length))
          .filter(Boolean)
        await confirmOne(f, { file_id: f.fileId, sheets, parse_sheets: parseSheets, filename: f.name })
      } else {
        await parseOne(f)
      }
    }
  } finally {
    parseBusy.value = false
  }
}

/** 文件流中途失败：该文件还没出结果的解析项停止并写原因 */
function markFileParsingStopped(f: WizardFile, error: string) {
  reviewItems.value = reviewItems.value.map((it) => {
    if (it.status !== 'parsing' || itemFileKeys.get(it.key) !== f.key) return it
    return { ...it, status: 'stopped' as const, error }
  })
}

/** sheet_done 到达：按「文件 + 工作表名」找到解析中的项填充；已 ready 的项忽略重复到达的结果 */
function fillFileSheet(f: WizardFile, sheetName: string, tableName: string | undefined, schema: SchemaInfo | undefined) {
  const key = fileItemKey(f, sheetName)
  const item = reviewItems.value.find(it => it.key === key)
  if (!item || item.status !== 'parsing') return
  if (schema) {
    // 缓存解析结果：上一步回退后重建审核项复用，不重新触发解析
    f.parsedSchemas[sheetName] = schema
    applySchemaToItem(key, schema)
    return
  }
  // 老后端不带 schema：先记录返回的表名，供 complete 兜底按表名匹配
  if (tableName) patchReviewItem(key, (draft) => { draft.schema.table_name = tableName })
}

/** complete 兜底（兼容 sheet_done 不带 schema 的老后端）：只补该文件仍解析中的项，仍缺的置 stopped */
function fillFromComplete(schemas: SchemaInfo[], f: WizardFile) {
  const fileItemKeySet = new Set(reviewItems.value.filter(it => itemFileKeys.get(it.key) === f.key).map(it => it.key))
  for (const it of reviewItems.value) {
    if (it.status !== 'parsing' || !fileItemKeySet.has(it.key)) continue
    const schema = schemas.find(s => s.table_name === it.schema.table_name)
    if (schema) {
      // 能对上工作表才缓存（schema.source.sheet_name 由后端回传），对不上留「解析中」
      const sheetName = schema.source?.sheet_name
      if (typeof sheetName === 'string' && sheetName) f.parsedSchemas[sheetName] = schema
      applySchemaToItem(it.key, schema)
    } else {
      patchReviewItem(it.key, (draft) => { draft.status = 'stopped'; draft.error = '' })
    }
  }
}

// ===== ③ 动作条：上一步 =====

/** 回到上一步：丢弃本批审核项并停止后续解析；文件来源回到②（没有待确认文件时回①） */
function onReviewBack() {
  stopParsing()
  reviewItems.value = []
  itemFileKeys.clear()
  nameIndex.value = null
  existingInfoDocIds.clear()
  // parseStopped 保持 true：确认/解析流看到 step 已离开③就不再提交下一张，
  // 后续各流程入口（addFiles / parseAndContinue / runDbParseLoop / resumeFileParsing）各自会重置
  if (source.value === 'file') {
    for (const f of files.value) {
      // 被中止的解析（stage 还是 parsing，流已取消不会再有结果）：重置为 idle 并清校验标记，
      // 回①后可重新解析或删除；确认过的文件（有 fileId）解析完成后 stage='done'：恢复为
      // needs-confirm，让用户回②改表头行/勾选/重新选择；没有任何待确认文件才回①
      if (f.stage === 'parsing') {
        f.stage = 'idle'
        validatedFileKeys.delete(f.key)
      }
      if (f.fileId && f.stage === 'done') f.stage = 'needs-confirm'
    }
    step.value = confirmFiles.value.length > 0 ? 2 : 1
  } else {
    step.value = 2
  }
}

// ===== ④ 完成：事件转发 =====

function emitInferRelations() {
  emit('infer-relations', reviewItems.value
    .filter(it => it.status === 'saved' || it.status === 'updated')
    .map(it => it.schema.table_name))
}

function onDoneClose() {
  // 只走 close：本批有表写入（batchWritten）才会发 finished，页面据此刷新列表、连接器与关联数
  close()
}

/** 关闭向导后在途保存的那张这时才落库：ImportReviewStep 已卸载、emit 会被丢弃，用回调补一次刷新通知 */
function onReviewQueueIdle() {
  if (!props.visible && batchWritten()) emit('finished')
}

function confirmOne(f: WizardFile, payload: {
  file_id: string
  sheets: { sheet_name: string; header_row: number; selected: boolean }[]
  filename?: string
  /** 本次要解析的工作表名（继续解析/重新解析）：派生文件保持完整，只解析列出的表 */
  parse_sheets?: string[]
}): Promise<void> {
  return new Promise((resolve) => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      activeCancel = null
      activeSettle = null
      resolve()
    }
    activeSettle = finish
    const callbacks: UploadStreamCallbacks = {
      onSheetDone: (_current, _total, sheetName, tableName, schema) => fillFileSheet(f, sheetName, tableName, schema),
      onNeedsConfirmation: () => finish(),
      onComplete: (schemas) => {
        fillFromComplete(schemas, f)
        f.stage = 'done'
        finish()
      },
      onError: (message) => {
        f.stage = 'failed'
        f.errorMsg = message || t('saasTenant.dataSource.msg.uploadFailed')
        toast.error(f.errorMsg)
        markFileParsingStopped(f, f.errorMsg)
        finish()
      },
    }
    activeCancel = confirmUploadStream(payload, callbacks)
  })
}
</script>
