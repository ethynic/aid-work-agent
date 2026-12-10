<template>
  <BaseModal v-model="visible" :title="$t('saasMisc.customize.title', { name: displayName })" size="xl">
    <div class="space-y-5">
      <!-- 基础信息 -->
      <section>
        <h4 class="text-sm font-semibold text-default mb-2">{{ $t('saasMisc.customize.basic') }}</h4>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label class="text-xs text-muted mb-1 block">{{ $t('saasMisc.customize.displayName') }}</label>
            <BaseInput v-model="form.display_name" size="sm" class="w-full" :placeholder="$t('saasMisc.customize.displayNamePlaceholder')" :disabled="saving" />
          </div>
          <div>
            <label class="text-xs text-muted mb-1 block">{{ $t('saasMisc.customize.displayNameEn') }}</label>
            <BaseInput v-model="form.display_name_en" size="sm" class="w-full" :placeholder="$t('saasMisc.customize.displayNameEnPlaceholder')" :disabled="saving" />
            <p class="text-[11px] text-muted mt-1">{{ $t('saasMisc.customize.nameI18nHint') }}</p>
          </div>
          <div>
            <label class="text-xs text-muted mb-1 block">{{ $t('saasMisc.customize.description') }}</label>
            <BaseInput v-model="form.description" size="sm" class="w-full" :placeholder="$t('saasMisc.customize.descriptionPlaceholder')" :disabled="saving" />
          </div>
          <div>
            <label class="text-xs text-muted mb-1 block">{{ $t('saasMisc.customize.descriptionEn') }}</label>
            <BaseInput v-model="form.description_en" size="sm" class="w-full" :placeholder="$t('saasMisc.customize.descriptionEnPlaceholder')" :disabled="saving" />
          </div>
        </div>
        <div class="mt-4">
          <label class="text-xs text-muted mb-1 block">{{ $t('saasMisc.customize.defaultLanguage') }}</label>
          <BaseSelect v-model="form.default_locale" size="sm" class="w-1/4 min-w-56" :disabled="saving">
            <option value="">{{ $t('saasMisc.customize.defaultLanguageInherit') }}</option>
            <option value="zh-CN">中文</option>
            <option value="en">English</option>
          </BaseSelect>
          <p class="text-[11px] text-muted mt-1">{{ $t('saasMisc.customize.defaultLanguageHint') }}</p>
        </div>
      </section>

      <!-- LLM 配置覆盖（仅平台开通「允许修改LLM提供者」的租户可见） -->
      <section v-if="llmEditAllowed">
        <h4 class="text-sm font-semibold text-default mb-2">{{ $t('saasMisc.customize.llmSection') }}</h4>
        <p class="text-xs text-muted mb-2 leading-relaxed">
          {{ $t('saasMisc.customize.llmIntro') }}
        </p>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-2">
          <div>
            <label class="text-xs text-muted mb-1 block">{{ $t('saasMisc.customize.llmProvider') }}</label>
            <BaseSelect v-model="form.llm_provider" size="sm" class="w-1/4 min-w-56" :disabled="saving">
              <option value="">{{ $t('saasMisc.customize.providerInherit') }}</option>
              <option value="deepseek">deepseek</option>
              <option value="qwen">qwen</option>
              <option value="zhipu">zhipu</option>
            </BaseSelect>
          </div>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasMisc.customize.modelOverrides') }}</label>
          <div class="bg-canvas rounded-lg p-2 space-y-1.5">
            <div v-for="p in LLM_PROVIDERS" :key="p" class="grid grid-cols-[80px_280px] items-center gap-2">
              <span class="text-xs text-muted">{{ p }}</span>
              <input
                v-model="form.llm_model_codes[p]"
                type="text"
                :placeholder="$t('saasMisc.customize.modelPlaceholder')"
                :disabled="saving"
                :class="modelCodeErrors[p] ? 'border-danger-500 focus:border-danger-500' : ''"
                @input="sanitizeModelCode(p, $event)"
                class="w-full px-2 py-1 text-xs bg-surface border border-default rounded focus:outline-none focus:border-primary-400"
              />
            </div>
            <p v-if="modelCodeErrorText" class="text-[11px] text-danger-500">{{ modelCodeErrorText }}</p>
            <p class="text-[11px] text-muted">{{ $t('saasMisc.customize.modelHint') }}</p>
          </div>
        </div>
      </section>

      <!-- 扩展提示词 -->
      <section>
        <div class="flex items-center justify-between gap-3 mb-2">
          <h4 class="text-sm font-semibold text-default">{{ $t('saasMisc.customize.extraPrompt') }}</h4>
          <BaseButton
            v-if="hasPreviousExtra"
            intent="secondary"
            size="sm"
            class="flex-shrink-0"
            :disabled="saving || rollbackLoading"
            @click="handleRollback"
          >
            {{ rollbackLoading ? $t('saasMisc.customize.rollingBack') : $t('saasMisc.customize.rollback') }}
          </BaseButton>
        </div>
        <!-- 帮助文案与《智能体后台操作指引》4.2 同步：定制能力变化时须同步更新 -->
        <p class="text-xs text-muted mb-2 leading-relaxed">
          {{ $t('saasMisc.customize.extraIntro') }}
        </p>
        <HelpExpand class="mb-2">
          <p class="mb-2">{{ $t('saasMisc.customize.guideIntro') }}</p>
          <table class="w-full text-xs border-collapse">
            <thead>
              <tr class="border-b border-default text-left">
                <th class="py-1.5 pr-3 font-medium text-default whitespace-nowrap align-top">{{ $t('saasMisc.customize.guideDim') }}</th>
                <th class="py-1.5 font-medium text-default align-top">{{ $t('saasMisc.customize.guideExample') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in promptGuide" :key="d.dim" class="border-b border-default last:border-b-0">
                <td class="py-1.5 pr-3 text-default whitespace-nowrap align-top">{{ d.dim }}</td>
                <td class="py-1.5">{{ d.example }}</td>
              </tr>
            </tbody>
          </table>
        </HelpExpand>
        <MyTextarea
          v-model="form.extra_prompt"
          :rows="6"
          :min-height="'140px'"
          :auto-resize="false"
          monospace
          show-char-count
          enable-preview
          :disabled="saving"
          :placeholder="$t('saasMisc.customize.extraPlaceholder')"
        />
      </section>

      <!-- 模板文件 -->
      <section>
        <div class="flex items-start justify-between gap-3 mb-2">
          <div class="min-w-0">
            <h4 class="text-sm font-semibold text-default">{{ $t('saasMisc.customize.templates') }}</h4>
            <p class="text-xs text-muted mt-1 leading-relaxed">
              {{ $t('saasMisc.customize.templatesIntro') }}
            </p>
          </div>
          <BaseButton
            intent="secondary"
            size="sm"
            class="flex-shrink-0"
            :disabled="templateUploading"
            @click="showAddTemplate = !showAddTemplate"
          >
            {{ showAddTemplate ? $t('common.button.cancel') : $t('saasMisc.customize.addTemplate') }}
          </BaseButton>
        </div>

        <!-- 添加模板表单 -->
        <div v-if="showAddTemplate" class="mb-3 p-3 bg-canvas rounded-lg border border-default space-y-3">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasMisc.customize.templateName') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="newTemplateName" :placeholder="$t('saasMisc.customize.templateNamePlaceholder')" :disabled="templateUploading" />
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasMisc.customize.templateFile') }} <span class="text-danger-500">*</span></label>
            <div class="flex gap-2">
              <button
                type="button"
                class="flex-1 h-10 px-3 rounded-lg border border-dashed border-default text-sm text-muted hover:border-primary-300 hover:text-primary-600 transition-colors flex items-center justify-center gap-2 min-w-0 disabled:opacity-50"
                :disabled="templateUploading"
                @click="templateFileInput?.click()"
              >
                <svg class="w-4 h-4 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="1.8">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2M12 4v12m0-12l-4 4m4-4l4 4" />
                </svg>
                <span class="truncate">{{ selectedFile ? selectedFile.name : $t('saasMisc.customize.chooseFile') }}</span>
              </button>
              <BaseButton
                :disabled="templateUploading || !newTemplateName.trim() || !selectedFile"
                @click="handleUploadTemplate"
              >
                {{ templateUploading ? $t('saasMisc.customize.uploading') : $t('common.button.upload') }}
              </BaseButton>
            </div>
            <p class="text-xs text-muted mt-1">{{ $t('saasMisc.customize.uploadRules') }}</p>
            <input
              ref="templateFileInput"
              type="file"
              accept=".docx,.xlsx,.pptx,.pdf,.md,.txt,.csv"
              class="hidden"
              @change="handleFileSelect"
            />
          </div>
        </div>

        <!-- 模板列表 -->
        <div v-if="templatesLoading" class="py-3 text-center text-xs text-muted">{{ $t('common.state.loading') }}</div>
        <div v-else-if="templates.length === 0" class="py-3 text-center text-xs text-muted">{{ $t('saasMisc.customize.templatesEmpty') }}</div>
        <div v-else class="space-y-2">
          <div
            v-for="t in templates"
            :key="t.file_id"
            class="flex items-center gap-3 p-2.5 rounded-lg border border-default bg-canvas"
          >
            <svg class="w-5 h-5 flex-shrink-0 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="1.6">
              <path stroke-linecap="round" stroke-linejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
            </svg>
            <div class="flex-1 min-w-0">
              <button
                type="button"
                class="block max-w-full text-sm text-primary-600 hover:text-primary-700 hover:underline truncate text-left disabled:opacity-50 disabled:no-underline"
                :title="$t('saasMisc.customize.downloadTip', { name: t.original_name || t.name })"
                :disabled="!!downloadingId"
                @click="handleDownloadTemplate(t)"
              >
                {{ downloadingId === t.file_id ? $t('saasMisc.customize.downloading') : t.name }}
              </button>
              <p class="text-xs text-muted truncate">
                {{ t.original_name || '-' }} · {{ formatSize(t.size_bytes) }} · {{ t.file_id }}
              </p>
            </div>
            <BaseButton
              intent="danger-ghost"
              size="sm"
              class="flex-shrink-0"
              :disabled="templateDeleting"
              @click="handleDeleteTemplate(t.file_id)"
            >
              {{ $t('common.button.delete') }}
            </BaseButton>
          </div>
        </div>
      </section>

      <!-- 知识库栏目 -->
      <section>
        <h4 class="text-sm font-semibold text-default mb-2">{{ $t('saasMisc.customize.kbSection') }}</h4>
        <p class="text-xs text-muted mb-2 leading-relaxed">
          {{ $t('saasMisc.customize.kbIntro') }}
        </p>
        <BaseButton intent="secondary" size="sm" @click="openKnowledgePage">
          {{ $t('saasMisc.customize.gotoKb') }}
        </BaseButton>
      </section>

      <!-- 空态简介与快捷按钮 -->
      <section>
        <h4 class="text-sm font-semibold text-default mb-2">{{ $t('saasMisc.customize.greetingSection') }}</h4>
        <p class="text-xs text-muted mb-2 leading-relaxed">
          {{ $t('saasMisc.customize.greetingIntro') }}
        </p>
        <div class="mb-3">
          <label class="text-sm text-muted mb-1 block">{{ $t('saasMisc.customize.summaryLabel') }}</label>
          <textarea
            v-model="form.greeting_summary"
            rows="2"
            maxlength="500"
            class="w-full px-3 py-2 rounded-lg border border-default bg-surface text-sm text-default focus:border-primary-400 focus:ring-1 focus:ring-primary-400 outline-none resize-y"
            :disabled="saving"
          />
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div v-for="(p, i) in greetingPrompts" :key="i" class="space-y-2">
            <label class="text-sm text-muted mb-0 block">{{ $t('saasMisc.customize.quickPromptLabel', { n: i + 1 }) }}</label>
            <BaseInput v-model="p.label" :placeholder="$t('saasMisc.customize.quickPromptLabelPh')" maxlength="20" :disabled="saving" />
            <BaseInput v-model="p.message" :placeholder="$t('saasMisc.customize.quickPromptMsgPh')" maxlength="200" :disabled="saving" />
          </div>
        </div>
      </section>

      <!-- 复制为副本：按钮在页面底部 footer，此处仅放说明（帮助文案与《智能体后台操作指引》4.3 同步） -->
      <section>
        <h4 class="text-sm font-semibold text-default mb-2">{{ $t('saasMisc.customize.copySection') }}</h4>
        <p class="text-xs text-muted mb-2 leading-relaxed">
          {{ $t('saasMisc.customize.copyIntro') }}
        </p>
        <HelpExpand :label="$t('saasMisc.customize.copyScenesLabel')">
          <ul class="list-disc pl-4 space-y-1">
            <li><span class="text-default font-medium">{{ $t('saasMisc.customize.scenes.s1Lead') }}</span>{{ $t('saasMisc.customize.scenes.s1Body') }}</li>
            <li><span class="text-default font-medium">{{ $t('saasMisc.customize.scenes.s2Lead') }}</span>{{ $t('saasMisc.customize.scenes.s2Body') }}</li>
            <li><span class="text-default font-medium">{{ $t('saasMisc.customize.scenes.s3Lead') }}</span>{{ $t('saasMisc.customize.scenes.s3Body') }}</li>
            <li><span class="text-default font-medium">{{ $t('saasMisc.customize.scenes.s4Lead') }}</span>{{ $t('saasMisc.customize.scenes.s4Body') }}</li>
          </ul>
        </HelpExpand>
      </section>

      <!-- 错误提示 -->
      <div v-if="errorMsg" class="bg-danger-50 border border-danger-200 rounded-lg p-3 text-sm text-danger-700">
        {{ errorMsg }}
      </div>
    </div>

    <template #footer>
      <div class="w-full flex items-center gap-2">
        <!-- 副本实例操作：复制来源可为基础员工或本租户实例（克隆其覆盖项） -->
        <BaseButton intent="secondary" size="sm" :disabled="copying" @click="handleCopy">
          {{ copying ? $t('saasMisc.customize.copying') : $t('saasMisc.customize.copyAsCopy') }}
        </BaseButton>
        <BaseInput v-model="copyName" :placeholder="$t('saasMisc.customize.copyNamePlaceholder')" size="sm" class="w-40" :disabled="copying" />
        <BaseButton
          v-if="isCopy"
          intent="danger-ghost"
          size="sm"
          :disabled="deleting"
          @click="handleDelete"
        >
          {{ deleting ? $t('common.state.deleting') : $t('saasMisc.customize.deleteCopy') }}
        </BaseButton>
        <div class="flex-1" />
        <BaseButton intent="secondary" @click="handleClose">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="saving" @click="handleSave">
          {{ saving ? $t('common.state.saving') : $t('common.button.save') }}
        </BaseButton>
      </div>
    </template>
  </BaseModal>

  <!-- 回退上一版确认：展示上一版全文预览（上一版为空 = 回退后使用默认配置） -->
  <BaseModal v-model="showRollbackConfirm" :title="$t('saasMisc.customize.rollbackTitle')" size="lg" :show-fullscreen="false">
    <div class="space-y-3">
      <template v-if="previousExtra?.content">
        <p class="text-sm text-muted">
          {{ $t('saasMisc.customize.rollbackPreview', { version: previousExtra?.version }) }}
        </p>
        <pre class="max-h-[50vh] overflow-auto bg-canvas rounded-lg p-3 text-xs text-default whitespace-pre-wrap font-mono">{{ previousExtra?.content }}</pre>
      </template>
      <p v-else class="text-sm text-muted">
        {{ $t('saasMisc.customize.rollbackEmptyPrev', { version: previousExtra?.version }) }}
      </p>
    </div>
    <template #footer>
      <div class="w-full flex items-center justify-end gap-2">
        <BaseButton intent="secondary" :disabled="rollbackLoading" @click="showRollbackConfirm = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="rollbackLoading" @click="confirmRollback">
          {{ rollbackLoading ? $t('saasMisc.customize.rollingBack') : $t('saasMisc.customize.confirmRollback') }}
        </BaseButton>
      </div>
    </template>
  </BaseModal>

  <!-- 轻提示：弹框关闭后仍可见（保存/回退成功反馈，组件内无 toast 系统的最小实现） -->
  <div
    v-if="notice"
    class="fixed top-[20%] left-1/2 -translate-x-1/2 z-[60] px-4 py-2 rounded-lg shadow-lg text-sm bg-success-500 text-white"
  >
    {{ notice }}
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import MyTextarea from '@/components/ui/MyTextarea.vue'
import HelpExpand from '@/components/ui/HelpExpand.vue'
import {
  getTenantAgentInstanceOrDefault,
  updateTenantAgentInstance,
  createTenantAgentInstance,
  deleteTenantAgentInstance,
  type TenantAgentInstance,
  type GreetingPrompt,
} from '@/api/tenantAgentInstances'
import { getTenantInfo } from '@/api/saasTenant'
import {
  listTemplates,
  uploadTemplate,
  deleteTemplate,
  getTemplateDownloadUrl,
  type TemplateFile,
} from '@/api/subagentTemplates'
import { resolveApiUrl, saveDownloadUrl } from '@/platform/urlResolver'
import { getAuthHeader } from '@/api/auth'
import { getPreviousExtra, rollbackExtra } from '@/api/subagentExtra'
import { triggerNativeDownload } from '@/utils/download'

const props = defineProps<{
  modelValue: boolean
  tenantId: string
  /** 目标 agent_id：基础员工 id 或副本实例 id */
  agentId: string
  /** 卡片展示名（无覆盖时即父定义名） */
  agentName: string
  /** 列表接口判定的副本实例标记，实例行未落库时作为兜底 */
  isCopyInstance?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  /** 保存/复制/删除成功后通知父页面刷新列表 */
  changed: []
}>()

const { t } = useI18n()

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const displayName = computed(() => form.value.display_name || props.agentName)
const isCopy = ref(false)
const saving = ref(false)
const copying = ref(false)
const deleting = ref(false)
const errorMsg = ref('')

// 回退上一版状态：打开弹框时预查是否有上一版（content=null 时隐藏回退入口）
const hasPreviousExtra = ref(false)
const previousExtra = ref<{ content: string; version: number } | null>(null)
const showRollbackConfirm = ref(false)
const rollbackLoading = ref(false)

// 组件内轻提示（无 toast 系统的最小实现）
const notice = ref('')
let noticeTimer: ReturnType<typeof setTimeout> | undefined

function showNotice(message: string) {
  if (noticeTimer) clearTimeout(noticeTimer)
  notice.value = message
  noticeTimer = setTimeout(() => { notice.value = '' }, 2500)
}

onUnmounted(() => {
  if (noticeTimer) clearTimeout(noticeTimer)
})

const form = ref({
  display_name: '',
  display_name_en: '',
  description: '',
  description_en: '',
  extra_prompt: '',
  greeting_summary: '',
  llm_provider: '',
  llm_model_codes: { deepseek: '', qwen: '', zhipu: '' } as Record<string, string>,
  default_locale: '',
})

// ============== LLM 配置覆盖 ==============
const LLM_PROVIDERS = ['deepseek', 'qwen', 'zhipu']
// 平台开关「允许修改LLM提供者」；读取失败按 false 隐藏（fail-closed，后端 403 兜底）
const llmEditAllowed = ref(false)

// Model 覆盖输入校验：只允许 ASCII 可见字符（\x21-\x7E），过滤全角/Unicode 特殊符号
// 背景：曾发生把 U+2011（非断行连字符）当成普通连字符填入模型名导致调用失败
const ASCII_VISIBLE_RE = /[^\x21-\x7E]/g
const modelCodeErrors = ref<Record<string, string>>({})

const modelCodeErrorText = computed(() => {
  const parts = Object.entries(modelCodeErrors.value)
    .filter(([, msg]) => msg)
    .map(([k, msg]) => `${k}: ${msg}`)
  return parts.length > 0 ? parts.join('；') : ''
})

function sanitizeModelCode(provider: string, e: Event) {
  const input = e.target as HTMLInputElement
  const raw = input.value
  const cleaned = raw.replace(ASCII_VISIBLE_RE, '')
  if (cleaned !== raw) {
    const removed = [...new Set(raw.replace(/[\x21-\x7E]/g, ''))]
    modelCodeErrors.value[provider] = t('saasMisc.customize.illegalChars', { chars: removed.join(' ') })
  } else {
    delete modelCodeErrors.value[provider]
  }
  // 触发 modelCodeErrors 响应式更新（delete 不触发）
  modelCodeErrors.value = { ...modelCodeErrors.value }
  if (cleaned !== raw) {
    input.value = cleaned
    form.value.llm_model_codes[provider] = cleaned
  }
}

async function loadLlmEditAllowed() {
  try {
    const res = await getTenantInfo()
    llmEditAllowed.value = res?.tenant?.settings?.allow_llm_provider_edit === true
  } catch {
    llmEditAllowed.value = false
  }
}
const greetingPrompts = ref<GreetingPrompt[]>([
  { label: '', message: '' },
  { label: '', message: '' },
])
const copyName = ref('')

// 扩展提示词填写指引维度（与《智能体后台操作指引》4.2 同步）
const promptGuide = computed(() => ([
  'workflow',
  'infoCollection',
  'serviceScope',
  'replyStyle',
  'templateRules',
  'outputFormat',
  'promiseBoundary',
  'forbidden',
] as const).map((k) => ({
  dim: t(`saasMisc.customize.guide.${k}.dim`),
  example: t(`saasMisc.customize.guide.${k}.example`),
})))

// ============== 模板文件状态 ==============
const templates = ref<TemplateFile[]>([])
const templatesLoading = ref(false)
const templateUploading = ref(false)
const showAddTemplate = ref(false)
const newTemplateName = ref('')
const selectedFile = ref<File | null>(null)
const templateFileInput = ref<HTMLInputElement | null>(null)
const downloadingId = ref('')

const ALLOWED_TEMPLATE_EXTS = ['.docx', '.xlsx', '.pptx', '.pdf', '.md', '.txt', '.csv']

const router = useRouter()

function openKnowledgePage() {
  const { href } = router.resolve(`/t/${props.tenantId}/knowledge`)
  window.open(href, '_blank')
}

async function loadInstance() {
  errorMsg.value = ''
  isCopy.value = !!props.isCopyInstance
  const inst: TenantAgentInstance | null = await getTenantAgentInstanceOrDefault(
    props.tenantId, props.agentId,
  )
  isCopy.value = inst ? inst.is_copy : !!props.isCopyInstance
  form.value = {
    display_name: inst?.display_name || '',
    display_name_en: inst?.display_name_i18n?.en || '',
    description: inst?.description || '',
    description_en: inst?.description_i18n?.en || '',
    extra_prompt: inst?.extra_prompt || '',
    greeting_summary: inst?.greeting_summary || '',
    llm_provider: inst?.llm_provider || '',
    llm_model_codes: {
      deepseek: inst?.llm_model_codes?.deepseek || '',
      qwen: inst?.llm_model_codes?.qwen || '',
      zhipu: inst?.llm_model_codes?.zhipu || '',
    },
    default_locale: inst?.default_locale || '',
  }
  const gp = inst?.greeting_prompts
  greetingPrompts.value = [0, 1].map(i => ({
    label: gp?.[i]?.label || '',
    message: gp?.[i]?.message || '',
  }))
}

// ============== 模板文件 加载/上传/删除/下载 ==============
function formatSize(bytes?: number): string {
  if (!bytes) return '-'
  if (bytes < 1024) return bytes + 'B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + 'KB'
  return (bytes / 1024 / 1024).toFixed(1) + 'MB'
}

async function loadTemplates() {
  templatesLoading.value = true
  try {
    const res = await listTemplates(props.agentId)
    templates.value = res.data || []
  } catch {
    // 静默失败，不阻塞定制表单
    templates.value = []
  } finally {
    templatesLoading.value = false
  }
}

function handleFileSelect(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  // 重置 input value 允许重复选择同一文件
  input.value = ''
  if (!file) return
  const dotIdx = file.name.lastIndexOf('.')
  const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : ''
  if (!ALLOWED_TEMPLATE_EXTS.includes(ext)) {
    errorMsg.value = t('saasMisc.customize.unsupportedFormat', { exts: ALLOWED_TEMPLATE_EXTS.join(' / ') })
    return
  }
  selectedFile.value = file
}

async function handleUploadTemplate() {
  const name = newTemplateName.value.trim()
  if (!name || !selectedFile.value || templateUploading.value) return
  templateUploading.value = true
  errorMsg.value = ''
  try {
    const res = await uploadTemplate(props.agentId, name, selectedFile.value)
    if (res.success) {
      templates.value = res.data || []
      newTemplateName.value = ''
      selectedFile.value = null
      showAddTemplate.value = false
    } else {
      errorMsg.value = res.error || t('saasMisc.customize.uploadFailed')
    }
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.uploadFailed')
  } finally {
    templateUploading.value = false
  }
}

// 防重复提交：模板删除为变更类 API，进行中禁止重复触发
const templateDeleting = ref(false)

async function handleDeleteTemplate(fileId: string) {
  if (templateDeleting.value) return
  if (!confirm(t('saasMisc.customize.confirmDeleteTemplate'))) return
  templateDeleting.value = true
  errorMsg.value = ''
  try {
    const res = await deleteTemplate(props.agentId, fileId)
    if (res.success) {
      templates.value = res.data || []
    } else {
      errorMsg.value = res.error || t('saasMisc.customize.deleteFailed')
    }
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.deleteFailed')
  } finally {
    templateDeleting.value = false
  }
}

// 点击模板名称下载：桌面端走受控保存，Web 端直链原生下载（参数名避开 i18n 的 t）
async function handleDownloadTemplate(tpl: TemplateFile) {
  if (downloadingId.value) return
  downloadingId.value = tpl.file_id
  try {
    const url = resolveApiUrl(getTemplateDownloadUrl(tpl.file_id))
    const fileName = tpl.original_name || tpl.name
    if (window.agentDesktop) {
      await saveDownloadUrl(url, fileName, getAuthHeader())
      return
    }
    triggerNativeDownload(url, fileName)
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.downloadFailed')
  } finally {
    downloadingId.value = ''
  }
}

async function handleSave() {
  if (saving.value) return
  if (!confirm(t('saasMisc.customize.confirmSave'))) return
  saving.value = true
  errorMsg.value = ''
  try {
    const prompts: GreetingPrompt[] = greetingPrompts.value
      .map(p => ({ label: p.label.trim(), message: p.message.trim() }))
      .filter(p => p.label && p.message)

    // LLM 字段为「提交即整体更新」契约：开关开启时总是携带（null=清除恢复继承）；关闭时不携带
    let llmFields: { llm_provider?: string | null; llm_model_codes?: Record<string, string> | null } = {}
    if (llmEditAllowed.value) {
      const codes: Record<string, string> = {}
      for (const p of LLM_PROVIDERS) {
        const v = (form.value.llm_model_codes[p] || '').trim()
        if (v) codes[p] = v
      }
      llmFields = {
        llm_provider: form.value.llm_provider || null,
        llm_model_codes: Object.keys(codes).length > 0 ? codes : null,
      }
    }

    await updateTenantAgentInstance(props.agentId, {
      // 空串=清除覆盖恢复继承；null=不改（后端契约）
      display_name: form.value.display_name.trim(),
      // 名称/简介译名：有值写 {en}；空 = 清除覆盖回落平台译名（null=不改不可达，始终携带）
      display_name_i18n: form.value.display_name_en.trim()
        ? { en: form.value.display_name_en.trim() }
        : null,
      description: form.value.description.trim(),
      description_i18n: form.value.description_en.trim()
        ? { en: form.value.description_en.trim() }
        : null,
      extra_prompt: form.value.extra_prompt,
      greeting_summary: form.value.greeting_summary.trim(),
      greeting_prompts: prompts,
      default_locale: form.value.default_locale || null,
      ...llmFields,
    })
    emit('changed')
    // 保存成功后停留在详情页，不关闭弹框（用户可能继续调整其他配置）
    showNotice(t('saasMisc.customize.effective'))
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.saveFailed')
  } finally {
    saving.value = false
  }
}

// ============== 扩展提示词回退上一版 ==============
// hasPreviousExtra 以 version 是否存在为准（content 可为空串=上一版为空，回退后用默认配置）
async function loadPreviousExtra() {
  hasPreviousExtra.value = false
  previousExtra.value = null
  try {
    const res = await getPreviousExtra(props.agentId)
    if (res.success && res.version != null) {
      hasPreviousExtra.value = true
      previousExtra.value = { content: res.content ?? '', version: res.version }
    }
  } catch {
    // 预查失败按无可回退处理，不影响定制表单
    hasPreviousExtra.value = false
  }
}

async function handleRollback() {
  if (rollbackLoading.value) return
  errorMsg.value = ''
  rollbackLoading.value = true
  try {
    // 点击时重新拉取上一版，确保预览内容是当前最新状态的上一版
    const res = await getPreviousExtra(props.agentId)
    if (res.success && res.version != null) {
      previousExtra.value = { content: res.content ?? '', version: res.version }
      showRollbackConfirm.value = true
    } else {
      hasPreviousExtra.value = false
      errorMsg.value = t('saasMisc.customize.noRollbackVersion')
    }
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.readPrevFailed')
  } finally {
    rollbackLoading.value = false
  }
}

async function confirmRollback() {
  if (rollbackLoading.value) return
  rollbackLoading.value = true
  errorMsg.value = ''
  try {
    const res = await rollbackExtra(props.agentId)
    showRollbackConfirm.value = false
    await loadInstance()
    await loadPreviousExtra()
    showNotice(res.content ? t('saasMisc.customize.rolledBack') : t('saasMisc.customize.rolledBackDefault'))
    emit('changed')
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.rollbackFailed')
  } finally {
    rollbackLoading.value = false
  }
}

async function handleCopy() {
  if (copying.value) return
  const name = copyName.value.trim()
  if (!name) {
    errorMsg.value = t('saasMisc.customize.copyNameRequired')
    return
  }
  copying.value = true
  errorMsg.value = ''
  try {
    await createTenantAgentInstance(props.agentId, name)
    emit('changed')
    visible.value = false
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.copyFailed')
  } finally {
    copying.value = false
  }
}

async function handleDelete() {
  if (deleting.value) return
  if (!confirm(t('saasMisc.customize.confirmDeleteCopy'))) return
  deleting.value = true
  errorMsg.value = ''
  try {
    await deleteTenantAgentInstance(props.agentId)
    emit('changed')
    visible.value = false
  } catch (e: any) {
    errorMsg.value = e.message || t('saasMisc.customize.deleteFailed')
  } finally {
    deleting.value = false
  }
}

function handleClose() {
  visible.value = false
}

/** 清空表单：关闭弹框时调用，避免下次打开先闪一下上一个员工的覆盖项 */
function resetForm() {
  form.value = {
    display_name: '',
    display_name_en: '',
    description: '',
    description_en: '',
    extra_prompt: '',
    greeting_summary: '',
    llm_provider: '',
    llm_model_codes: { deepseek: '', qwen: '', zhipu: '' },
    default_locale: '',
  }
  greetingPrompts.value = [
    { label: '', message: '' },
    { label: '', message: '' },
  ]
  modelCodeErrors.value = {}
  hasPreviousExtra.value = false
  previousExtra.value = null
}

watch(visible, (v) => {
  if (v) {
    copyName.value = ''
    errorMsg.value = ''
    showAddTemplate.value = false
    newTemplateName.value = ''
    selectedFile.value = null
    templates.value = []
    showRollbackConfirm.value = false
    loadLlmEditAllowed()
    loadInstance()
    loadPreviousExtra()
    loadTemplates()
  } else {
    resetForm()
  }
})
</script>
