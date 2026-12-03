<template>
  <div :class="wideMode ? '' : 'md:max-w-4xl min-[1920px]:max-w-6xl'" class="max-w-none mx-auto">
    <div class="relative">
      <!-- 子智能体快捷按钮（点击将预设消息填入输入框，用户补充后手动发送，避免预设指令不完整直接执行） -->
      <div v-if="quickPrompts && quickPrompts.length > 0" class="mb-2 flex flex-wrap gap-2">
        <button
          v-for="p in quickPrompts"
          :key="p.label"
          type="button"
          :disabled="disabled"
          class="px-3 py-1.5 bg-white border border-gray-200 rounded-full text-sm text-gray-600 hover:border-primary-300 hover:text-primary-600 transition-all disabled:opacity-50"
          @click="fillQuickPrompt(p.message)"
        >
          {{ p.labelKey ? $t(p.labelKey) : p.label }}
        </button>
      </div>
      <!-- 附件预览区（紧凑样式：小内边距/小图标/28px 移除触区，一行可排更多附件） -->
      <div v-if="files.length > 0" class="mb-3 flex flex-wrap gap-1.5">
        <div
          v-for="(file, index) in files"
          :key="file.file_id || `uploading-${index}-${file.name}`"
          class="flex items-stretch bg-gray-100 rounded-lg border border-gray-200 overflow-hidden"
        >
          <button
            v-if="file.file_id"
            type="button"
            @click="openPreview(file)"
            class="flex items-center gap-1.5 pl-2.5 pr-1 py-1 text-left hover:bg-primary-50 transition-colors min-w-0"
            :title="$t('chat.input.previewFile', { name: file.name })"
          >
            <FileTypeIcon :kind="detectFileIconKind(file.mime_type, file.name)" class="w-3.5 h-3.5 flex-shrink-0" />
            <span class="text-xs text-gray-600 max-w-32 truncate">{{ file.name }}</span>
          </button>
          <span
            v-else
            class="flex items-center gap-1.5 pl-2.5 pr-1 py-1 min-w-0"
            :title="$t('chat.input.uploadingFile', { name: file.name })"
          >
            <svg class="w-3.5 h-3.5 text-primary-500 animate-spin flex-shrink-0" fill="none" viewBox="0 0 24 24">
              <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
              <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
            </svg>
            <span class="text-xs text-gray-400 max-w-32 truncate">{{ file.name }}</span>
            <span class="text-xs text-gray-400 flex-shrink-0">{{ $t('chat.input.uploading') }}</span>
          </span>
          <button
            type="button"
            @click.stop="emit('remove', file)"
            class="flex w-7 h-7 self-center mr-1 items-center justify-center rounded text-gray-400 hover:text-danger-500 hover:bg-danger-50 transition-colors"
            :title="file.file_id ? $t('chat.input.removeAttachment') : $t('chat.input.cancelUpload')"
          >
            <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
      </div>

      <!-- 大圆角输入框（Kimi 风格）：textarea + 底部工具行（左➕附件 / 右圆形发送） -->
      <div
        class="rounded-3xl border bg-white transition-colors"
        :class="disabled ? 'border-gray-200 opacity-70' : 'border-gray-300 focus-within:border-primary-500 focus-within:ring-1 focus-within:ring-primary-500'"
      >
        <textarea
          ref="inputRef"
          v-model="inputText"
          @keydown.enter.exact="handleEnter"
          @keydown.shift.enter="newLine"
          @paste="handlePaste"
          @input="autoResize"
          :disabled="disabled"
          :placeholder="isMobile ? $t('chat.input.placeholderMobile') : $t('chat.input.placeholder')"
          rows="2"
          inputmode="text"
          class="box-border w-full min-h-[68px] max-h-[160px] px-4 pt-3 pb-1 bg-transparent border-0 text-gray-800 placeholder-gray-400 resize-none outline-none disabled:opacity-50 overflow-y-auto"
        ></textarea>

        <!-- 底部工具行 -->
        <div class="flex items-center justify-between px-3 pb-2.5">
          <div class="flex items-center gap-1">
            <!-- 附件上传按钮（加号按钮硬编码，所有智能体共有） -->
            <button
              @click="triggerFileInput"
              :disabled="disabled || isProcessing"
              class="w-8 h-8 rounded-full border border-gray-300 text-gray-500 hover:text-primary-600 hover:border-primary-400 transition-colors disabled:opacity-50 flex items-center justify-center"
              :title="$t('chat.input.addAttachment')"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
              </svg>
            </button>

            <!-- 宽屏模式开关：消息列填满内容区 vs 居中定宽（偏好存 localStorage） -->
            <button
              @click="toggleWideMode"
              class="w-8 h-8 rounded-full border transition-colors flex items-center justify-center"
              :class="wideMode
                ? 'border-primary-400 text-primary-600 bg-primary-50'
                : 'border-gray-300 text-gray-500 hover:text-primary-600 hover:border-primary-400'"
              :title="wideMode ? $t('chat.input.wideModeOn') : $t('chat.input.wideModeOff')"
              :aria-pressed="wideMode"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 15l-4-3 4-3M17 9l4 3-4 3M3 12h18" />
              </svg>
            </button>

            <!-- 隐藏的文件输入（accept 由当前会话 subagent.upload_accept 决定，支持多选） -->
            <input
              ref="fileInputRef"
              type="file"
              multiple
              class="hidden"
              :accept="currentUploadAccept"
              @change="handleFileChange"
            />

            <!-- 子智能体工具栏额外按钮（Phase 5.1.3）
                 按钮组由 currentToolbarButtons 决定，主智能体无额外按钮 -->
            <ChatToolbar :button-ids="currentToolbarButtons" />
          </div>

          <div class="flex items-center gap-2">
            <label class="inline-flex items-center gap-1.5 text-xs text-muted cursor-pointer" :title="$t('chat.input.continuousTooltip')">
              <input v-model="continuousSelected" type="checkbox" :disabled="disabled || isProcessing"
                class="accent-primary-600 disabled:cursor-not-allowed" />
              <span>{{ $t('chat.input.continuous') }}</span>
            </label>
            <!-- Processing indicator -->
            <span v-if="isProcessing" class="flex items-center gap-1.5 text-primary-500 text-xs">
              <svg class="w-3.5 h-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
              </svg>
              {{ $t('chat.input.processing') }}
            </span>

            <!-- Stop Button（处理中替换发送按钮） -->
            <button
              v-if="canStop ?? isProcessing"
              @click="handleStopClick"
              :disabled="stopping"
              class="w-9 h-9 rounded-full bg-danger-50 text-danger-600 border border-danger-200 hover:bg-danger-100 transition-colors flex items-center justify-center disabled:opacity-50"
              :title="$t('chat.input.stopTitle')"
            >
              <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 24 24">
                <rect x="6" y="6" width="12" height="12" rx="2" />
              </svg>
            </button>
            <!-- Resume Button（原任务暂停/中断待恢复时替换停止按钮，点击接续原任务） -->
            <button
              v-if="canResume && !isProcessing"
              @click="emit('resume')"
              class="w-9 h-9 rounded-full bg-primary-50 text-primary-600 border border-primary-200 hover:bg-primary-100 transition-colors flex items-center justify-center"
              :title="$t('chat.input.resumeTitle')"
            >
              <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 24 24">
                <path d="M8 5v14l11-7z" />
              </svg>
            </button>
            <!-- Send Button：圆形向上箭头 -->
            <button
              v-if="!isProcessing"
              @click="handleSend"
              :disabled="(!inputText.trim() && files.length === 0) || disabled || hasUploading"
              :class="[
                'w-9 h-9 rounded-full transition-all flex items-center justify-center',
                (inputText.trim() || files.length > 0) && !disabled && !hasUploading
                  ? 'bg-primary-600 text-white hover:bg-primary-500 shadow-md shadow-primary-500/25'
                  : 'bg-gray-200 text-gray-400 cursor-not-allowed'
              ]"
              :title="$t('chat.input.sendTitle')"
            >
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 19V5M5 12l7-7 7 7" />
              </svg>
            </button>
          </div>
        </div>
        <p v-if="continuousSelected" class="px-4 pb-2 text-xs text-muted">{{ $t('chat.input.continuousCostHint') }}</p>
      </div>
    </div>
    <BaseModal v-model="showContinuousPrompt" :title="$t('chat.input.continuousModalTitle')" size="sm" mode="view" accessible :show-fullscreen="false">
      <p class="text-sm text-default">{{ $t('chat.input.continuousModalBody') }}</p>
      <template #footer>
        <div class="flex flex-wrap justify-end gap-2">
          <BaseButton intent="secondary" @click="submitMessage(false)">{{ $t('chat.input.sendAsNormal') }}</BaseButton>
          <BaseButton @click="submitMessage(true)">{{ $t('chat.input.continuous') }}</BaseButton>
        </div>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick } from 'vue'
import { useMobile } from '@/composables/useMobile'
import { useAttachmentPreview } from '@/composables/useAttachmentPreview'
import type { UploadedFile } from '@/api/agent'
import type { QuickPrompt } from '@/utils/quickPrompts'
import { detectFileIconKind } from '@/utils/file'
import ChatToolbar from './chat/ChatToolbar.vue'
import FileTypeIcon from './FileTypeIcon.vue'
import BaseButton from './ui/BaseButton.vue'
import BaseModal from './ui/BaseModal.vue'
import { suggestsContinuousMode } from '@/utils/continuousIntent'
import { useI18n } from 'vue-i18n'
import { useChatWideMode } from '@/composables/useChatWideMode'

interface Props {
  disabled: boolean
  isProcessing: boolean
  canStop?: boolean
  /** 存在可恢复的暂停/中断任务时显示播放按钮 */
  canResume?: boolean
  files: UploadedFile[]
  /** 当前会话 subagent 的上传文件类型限定（如 "image/*"），未声明时 fallback 到默认白名单 */
  uploadAccept?: string | null
  /** 当前会话 subagent 的工具栏额外按钮 id 列表（如 ['video_gen']） */
  toolbarButtons?: string[] | null
  /** 子智能体快捷按钮（utils/quickPrompts.ts 按 subagent_type 映射）；空/缺省不渲染 */
  quickPrompts?: QuickPrompt[] | null
  sessionId?: string | null
}

const props = defineProps<Props>()
const emit = defineEmits<{
  (e: 'send', content: string, executionMode?: 'continuous'): void
  (e: 'upload', file: File): void
  (e: 'remove', file: UploadedFile): void
  (e: 'stop'): void
  (e: 'resume'): void
}>()

const { isMobile } = useMobile()
const { openPreview } = useAttachmentPreview()
const { t } = useI18n()
const { wideMode, toggleWideMode } = useChatWideMode()
const inputText = ref('')
const continuousSelected = ref(false)
const showContinuousPrompt = ref(false)
const inputRef = ref<HTMLTextAreaElement | null>(null)
const fileInputRef = ref<HTMLInputElement | null>(null)

// 默认上传白名单（与原 ChatInput 硬编码 accept 一致，对应 chat.default_upload_accept）
const DEFAULT_UPLOAD_ACCEPT = '.pdf,.doc,.docx,.xls,.xlsx,.txt,.png,.jpg,.jpeg,.gif,.ppt,.pptx'

/** 当前生效的上传 accept（subagent 声明覆盖时用声明值，否则用默认白名单） */
const currentUploadAccept = computed(() => props.uploadAccept || DEFAULT_UPLOAD_ACCEPT)

/** 当前生效的工具栏按钮 id 列表 */
const currentToolbarButtons = computed(() => props.toolbarButtons || [])

const canSend = computed(() => {
  return !props.disabled
})

/** 是否有附件还在上传中（无 file_id 的占位） */
const hasUploading = computed(() => props.files.some(f => !f.file_id))

// 前端日志：输入框从禁用恢复时自动聚焦，提升用户体验
watch(() => props.disabled, (newVal, oldVal) => {
  if (oldVal === true && newVal === false) {
    nextTick(() => {
      inputRef.value?.focus()
    })
  }
})
watch(() => props.sessionId, () => {
  showContinuousPrompt.value = false
  continuousSelected.value = false
})

function handleEnter(e: KeyboardEvent) {
  if (isMobile.value) {
    // 移动端：Enter 换行，不阻止默认行为，仅触发自动调整高度
    setTimeout(autoResize, 0)
    return
  }
  // 处理中不允许 Enter 发送
  if (props.isProcessing) {
    e.preventDefault()
    return
  }
  // 桌面端：Enter 发送
  e.preventDefault()
  handleSend()
}

const stopping = ref(false)
function handleStopClick() {
  // 防误点确认：取消会导致本轮回复中断并标记为已取消
  if (stopping.value) return
  if (confirm(t('chat.input.confirmStop'))) {
    stopping.value = true
    emit('stop')
    // 短暂锁定，防止连续点击触发第二次确认弹窗双发 cancel
    setTimeout(() => {
      stopping.value = false
    }, 1500)
  }
}

function handleSend() {
  if (!canSend.value || hasUploading.value) return

  // 有文字内容或有附件时都可以发送
  if (!inputText.value.trim() && props.files.length === 0) return

  if (!continuousSelected.value && suggestsContinuousMode(inputText.value)) {
    showContinuousPrompt.value = true
    return
  }

  submitMessage(continuousSelected.value)
}

function submitMessage(continuous: boolean) {
  if (!canSend.value || hasUploading.value || (!inputText.value.trim() && props.files.length === 0)) return
  showContinuousPrompt.value = false
  emit('send', inputText.value.trim(), continuous ? 'continuous' : undefined)
  inputText.value = ''
  continuousSelected.value = false

  // Reset textarea height
  if (inputRef.value) {
    inputRef.value.style.height = 'auto'
  }
}

function restoreDraft(message: string, continuous = false) {
  if (inputText.value.trim()) return
  continuousSelected.value = continuous
  fillQuickPrompt(message, true)
}

/** 快捷按钮点击：把预设消息填入输入框并聚焦，用户补充细节后手动发送 */
function fillQuickPrompt(message: string, onlyIfEmpty = false) {
  if (onlyIfEmpty && inputText.value.trim()) return
  inputText.value = message
  nextTick(() => {
    autoResize()
    inputRef.value?.focus()
  })
}

defineExpose({ fillQuickPrompt, restoreDraft })

function newLine() {
  // Allow default behavior for Shift+Enter
  // Auto-resize textarea is handled by CSS
  setTimeout(autoResize, 0)
}

function autoResize() {
  const textarea = inputRef.value
  if (textarea) {
    textarea.style.height = 'auto'
    // scrollHeight 包含 padding 但不包含 border；
    // 由于 textarea 使用 box-sizing: border-box，设置的 height 是 box 总高度，
    // 需要把上下 border 厚度补回去，否则 box 高度比内容所需小几个像素，
    // 会导致右侧出现纵向滚动条。
    const cs = window.getComputedStyle(textarea)
    const borderVertical =
      parseFloat(cs.borderTopWidth || '0') + parseFloat(cs.borderBottomWidth || '0')
    const target = Math.min(textarea.scrollHeight + borderVertical, 160)
    textarea.style.height = target + 'px'
  }
}

function triggerFileInput() {
  fileInputRef.value?.click()
}

function handleFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  if (input.files && input.files.length > 0) {
    // 支持多选：逐个 emit，与粘贴多文件行为保持一致
    for (let i = 0; i < input.files.length; i++) {
      const file = input.files[i]
      if (file && isAcceptedFile(file)) {
        emit('upload', file)
      }
    }
    // 清空input以允许重复选择同一文件
    input.value = ''
  }
}

// 支持的附件后缀（与 <input type="file" accept> 保持一致）
const ACCEPTED_EXTENSIONS = [
  '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.txt',
  '.png', '.jpg', '.jpeg', '.gif', '.ppt', '.pptx',
]

/** 判断文件是否符合当前 currentUploadAccept（Phase 5.1.3）
 *  - MIME 前缀（如 "image/*"）：按 MIME 类型匹配
 *  - 扩展名列表（如 ".pdf,.docx"）：按扩展名匹配
 *  - 空值：使用默认白名单
 */
function isAcceptedFile(file: File): boolean {
  const accept = currentUploadAccept.value
  if (accept && accept.includes('/*')) {
    // MIME 前缀模式，如 "image/*" / "video/*" / "audio/*"
    const prefixes = accept.split(',').map((s) => s.trim()).filter(Boolean)
    return prefixes.some((prefix) => {
      if (prefix.endsWith('/*')) {
        const typePrefix = prefix.slice(0, -1) // "image/"
        return file.type.startsWith(typePrefix)
      }
      // 也可能混入扩展名
      return file.name.toLowerCase().endsWith(prefix)
    })
  }
  // 默认白名单模式
  const lowerName = file.name.toLowerCase()
  if (ACCEPTED_EXTENSIONS.some((ext) => lowerName.endsWith(ext))) {
    return true
  }
  // 兜底：按 MIME 类型判断（部分剪贴板截图没有扩展名）
  return /^image\//.test(file.type)
    || /^application\/(pdf|msword|vnd\.openxmlformats|vnd\.ms-excel|ms-powerpoint|vnd\.ms-powerpoint)/.test(file.type)
    || file.type === 'text/plain'
}

function handlePaste(event: ClipboardEvent) {
  if (props.disabled || props.isProcessing) return
  const items = event.clipboardData?.items
  if (!items || items.length === 0) return

  const files: File[] = []
  for (let i = 0; i < items.length; i++) {
    const item = items[i]
    if (item.kind === 'file') {
      const file = item.getAsFile()
      if (file && isAcceptedFile(file)) {
        files.push(file)
      }
    }
  }

  if (files.length === 0) return

  // 有可识别的附件：阻止默认粘贴（避免截图等被转成 base64 文字污染输入框）
  event.preventDefault()
  files.forEach((file) => emit('upload', file))
}
</script>
