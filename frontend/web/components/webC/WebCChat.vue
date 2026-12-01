<template>
  <div ref="rootEl" class="h-screen chat-root relative flex flex-col bg-canvas touch-manipulation" :class="{ 'embed-mode': isEmbed }">
    <!-- 页头（iframe embed 模式隐藏，设计 §4.5） -->
    <header v-if="!isEmbed" class="flex items-center gap-3 px-4 py-3 bg-surface border-b border-default">
      <img v-if="logoUrl" :src="logoUrl" alt="Logo" class="w-9 h-9 rounded-full object-cover shrink-0 border border-default" />
      <div v-else class="w-9 h-9 rounded-full bg-primary-50 text-primary-600 flex items-center justify-center shrink-0">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" class="w-5 h-5">
          <path d="M21 12a8 8 0 0 1-8 8H5l-2 2V12a8 8 0 0 1 8-8h2a8 8 0 0 1 8 8z" stroke-linecap="round" stroke-linejoin="round"/>
        </svg>
      </div>
      <div class="min-w-0 flex-1">
        <div class="text-sm font-semibold text-default truncate">{{ headerTitle || $t('webcChat.serviceTitle') }}</div>
        <div class="text-xs text-muted">{{ subtitle || $t('webcChat.assistantSubtitle') }}</div>
      </div>
      <button
        v-if="isUidMode"
        class="text-xs text-muted hover:text-default border border-default rounded-md px-2 py-1"
        @click="startNewSession"
      >
        {{ $t('webcChat.newChat') }}
      </button>
      <button
        v-else-if="showHistoryEnabled && identityMode === 'anon'"
        class="text-xs text-muted hover:text-default border border-default rounded-md px-2 py-1"
        @click="toggleHistory"
      >
        {{ $t('webcChat.history') }}
      </button>
    </header>

    <div class="flex-1 flex min-h-0 relative">
      <!-- 历史会话侧栏（仅 anon 模式本浏览器历史；uid 模式服务端强制无历史，ext 按userid跨设备续聊无本地历史侧栏） -->
      <aside v-if="showHistoryEnabled && showHistory && identityMode === 'anon'" class="w-64 border-r border-default bg-surface flex flex-col max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-10">
        <div class="px-3 py-2 border-b border-default flex items-center justify-between gap-2">
          <span class="text-xs text-muted">{{ $t('webcChat.localHistory') }}</span>
          <button
            class="text-xs text-primary-600 hover:text-primary-700 border border-primary-200 rounded-md px-2 py-1 shrink-0"
            @click="startNewSession"
          >+ {{ $t('webcChat.newChat') }}</button>
        </div>
        <div class="flex-1 overflow-y-auto">
          <button
            v-for="s in sessions"
            :key="s.session_id"
            class="w-full text-left px-3 py-2 border-b border-default hover:bg-surface-hover"
            :class="{ 'bg-primary-50 text-primary-700': s.session_id === currentSessionId }"
            @click="switchSession(s.session_id)"
          >
            <div class="text-xs text-default truncate">{{ sessionTitle(s) }}</div>
            <div class="text-[11px] text-muted mt-0.5">{{ formatTime(s.updated_at || s.last_message_at) }}</div>
          </button>
          <div v-if="!sessions.length" class="px-3 py-6 text-xs text-muted text-center">{{ $t('webcChat.noHistory') }}</div>
        </div>
      </aside>

      <!-- 消息流 -->
      <div class="flex-1 flex flex-col min-w-0">
        <div ref="scrollContainer" class="flex-1 overflow-y-auto px-4 py-4 space-y-4" @scroll.passive="onScroll">
          <!-- 开场卡 -->
          <div v-if="!messages.length && !streamingText && !isLoading" class="max-w-2xl mx-auto">
            <div class="bg-surface border border-default rounded-xl p-4 text-sm text-default leading-relaxed">
              {{ greeting }}
            </div>
          </div>
          <div v-if="isLoading" class="text-center text-xs text-muted py-8">{{ $t('common.state.loading') }}</div>

          <template v-for="(msg, index) in messages" :key="msg.message_id || index">
            <!-- 用户消息 -->
            <div v-if="msg.role === 'user'" class="flex justify-end">
              <div class="max-w-[78%] space-y-2">
                <div v-if="msg.attachments && msg.attachments.length" class="flex flex-wrap gap-2 justify-end">
                  <span
                    v-for="(att, i) in msg.attachments"
                    :key="i"
                    class="bg-surface border border-default rounded-lg px-2 py-1 text-xs text-default max-w-[200px] truncate"
                  >{{ String((att as Record<string, unknown>).name || $t('webcChat.attachmentFallback')) }}</span>
                </div>
                <div v-if="msg.content" class="bg-primary-500 text-white rounded-2xl rounded-br-sm px-4 py-2 text-sm whitespace-pre-wrap break-words">{{ msg.content }}</div>
                <div v-if="msg.created_at" class="text-xs text-muted mt-1 mr-2 text-right tabular-nums">{{ formatMsgTime(msg.created_at) }}</div>
              </div>
            </div>
            <!-- 被其他端新消息取代提示：居中轻提示，不用对话气泡 -->
            <div v-else-if="msg.kind === 'superseded'" class="flex justify-center py-1">
              <div class="text-xs text-muted bg-surface-hover border border-default rounded-lg px-3 py-1.5 text-center max-w-[85%]">
                {{ msg.content }}
              </div>
            </div>
            <!-- AI 消息 -->
            <div v-else class="flex justify-start">
              <div class="max-w-[85%] has-[table]:max-w-full space-y-2">
                <div v-if="msg.images && msg.images.length" class="max-w-md">
                  <ImageGallery :images="msg.images" />
                </div>
                <!-- ask_user 澄清文本是渠道纯文本（\n 分行），按 pre-wrap 渲染；
                     走 markdown 会把单个换行折叠成同一段落导致题目挤成一坨 -->
                <div
                  v-if="msg.content && msg.kind === 'clarification'"
                  class="bg-surface border border-default rounded-2xl rounded-bl-sm px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap break-words"
                >{{ msg.content }}</div>
                <div
                  v-else-if="msg.content"
                  class="bg-surface border border-default rounded-2xl rounded-bl-sm px-4 py-2.5 text-sm leading-relaxed markdown-body"
                  v-html="renderMarkdown(msg.content)"
                ></div>
                <div v-if="msg.files && msg.files.length" class="space-y-2">
                  <!-- download-only：本页未挂载 AttachmentPreviewPanel，可预览类型点击会静默无响应 -->
                  <DownloadFileCard v-for="(f, i) in msg.files" :key="i" :file="f" download-only />
                </div>
                <div v-if="msg.created_at" class="ml-2 mt-1 text-xs text-muted tabular-nums">{{ formatMsgTime(msg.created_at) }}</div>
              </div>
            </div>
          </template>

          <!-- 流式 AI 回复 -->
          <div v-if="streamingText || waitingText || statusLine || streamFailed" class="flex justify-start">
            <div class="max-w-[85%] has-[table]:max-w-full space-y-2">
              <div
                v-if="streamingText"
                class="bg-surface border border-default rounded-2xl rounded-bl-sm px-4 py-2.5 text-sm leading-relaxed markdown-body"
                v-html="renderMarkdown(streamingText)"
              ></div>
              <div v-else-if="waitingText" class="bg-surface border border-default rounded-2xl rounded-bl-sm px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap">
                {{ waitingText }}
                <div class="mt-2 text-xs text-muted">{{ $t('webcChat.continueWithText') }}</div>
              </div>
              <div v-else-if="streamFailed" class="text-xs text-muted">{{ $t('webcChat.roundFailed') }}</div>
              <!-- 过程状态位：正文未出现前的单行状态，替代式更新不留痕迹。
                   无工具进度时兜底显示「正在思考…」（PM 要求 2026-11-26：结果出来前
                   恒有一句工作状态 + 转圈，避免用户分不清在工作还是出错） -->
              <div v-else-if="statusLine" class="flex items-center gap-1.5 px-1 text-xs text-muted">
                <svg class="w-3 h-3 animate-spin text-primary-500 shrink-0" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" class="opacity-20" />
                  <path d="M12 2a10 10 0 0 1 9.54 7" stroke="currentColor" stroke-width="4" stroke-linecap="round" />
                </svg>
                <span class="truncate">{{ statusLine }}</span>
              </div>
              <div v-if="streamingText && !isTerminal" class="flex items-center gap-1 text-primary-500">
                <svg class="w-3 h-3 animate-spin shrink-0" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" class="opacity-20" />
                  <path d="M12 2a10 10 0 0 1 9.54 7" stroke="currentColor" stroke-width="4" stroke-linecap="round" />
                </svg>
                <span class="text-xs text-muted">{{ $t('webcChat.typing') }}</span>
              </div>
            </div>
          </div>
        </div>

        <!-- 待发送附件 -->
        <div v-if="pendingAttachments.length" class="px-4 pb-1 flex flex-wrap gap-2">
          <div v-for="(att, i) in pendingAttachments" :key="i" class="flex items-center gap-1.5 bg-surface border border-default rounded-lg px-2 py-1 text-xs text-default">
            <span class="max-w-[160px] truncate">{{ att.name }}</span>
            <button class="text-muted hover:text-danger-500" @click="removePending(i)">×</button>
          </div>
        </div>

        <!-- 输入区 -->
        <div class="border-t border-default bg-surface px-4 py-3">
          <div class="max-w-3xl mx-auto flex items-end gap-2">
            <label v-if="allowAttachment" class="shrink-0 cursor-pointer text-muted hover:text-primary-600 p-2" :title="$t('webcChat.sendFileTitle')">
              <input type="file" class="hidden" multiple @change="onFileChosen" />
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" class="w-5 h-5">
                <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" stroke-linecap="round" stroke-linejoin="round"/>
              </svg>
            </label>
            <!-- 全屏编辑入口（微信 ⤢ 同位置）：有文字时出现，长文本可进入全屏层编辑 -->
            <button
              v-if="inputText.trim()"
              class="shrink-0 text-muted hover:text-primary-600 p-2"
              :title="$t('webcChat.fullscreenTitle')"
              @click="expandInput"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" class="w-5 h-5">
                <path d="M14 3h7v7M21 3l-8 8M10 21H3v-7M3 21l8-8" stroke-linecap="round" stroke-linejoin="round"/>
              </svg>
            </button>
            <textarea
              ref="inputEl"
              v-model="inputText"
              class="flex-1 resize-none overflow-y-auto border border-default rounded-xl px-3 py-2 text-sm text-default focus:outline-none focus:ring-1 focus:ring-primary-400 bg-canvas"
              :rows="1"
              :disabled="submitting"
              :placeholder="$t('webcChat.inputPlaceholder')"
              @paste="onPaste"
              @keydown.enter.exact.prevent="submit"
            ></textarea>
            <BaseButton v-if="!submitting && !streamingActive" :disabled="!canSubmit" @click="submit">{{ $t('webcChat.send') }}</BaseButton>
            <BaseButton v-else intent="secondary" @click="cancel">{{ $t('webcChat.stop') }}</BaseButton>
          </div>
        </div>
      </div>
    </div>

    <!-- 全屏编辑模式（微信同款）：覆盖整页，与普通输入框共用 inputText；
         键盘适配依赖根容器 visualViewport 高度钉定（触屏设备），编辑区始终位于键盘上方；
         Enter 在全屏层改为换行（微信语义），发送走按钮 -->
    <div v-if="isExpanded" class="absolute inset-0 z-40 bg-canvas flex flex-col">
      <div class="flex items-center gap-2 px-4 py-3 bg-surface border-b border-default">
        <button class="text-muted hover:text-default p-1" :title="$t('webcChat.collapse')" @click="collapseInput">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" class="w-5 h-5">
            <path d="M6 9l6 6 6-6" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </button>
        <span class="text-sm text-muted">{{ $t('webcChat.fullscreenTitle') }}</span>
      </div>
      <textarea
        ref="expandedEl"
        v-model="inputText"
        class="flex-1 w-full resize-none px-4 py-4 bg-transparent text-default focus:outline-none placeholder-gray-400"
        :disabled="submitting"
        :placeholder="$t('webcChat.inputPlaceholder')"
        @paste="onPaste"
      ></textarea>
      <div class="border-t border-default bg-surface px-4 py-3 flex justify-end gap-2">
        <BaseButton intent="secondary" @click="collapseInput">{{ $t('webcChat.collapse') }}</BaseButton>
        <BaseButton v-if="!submitting && !streamingActive" :disabled="!canSubmit" @click="submitFromExpanded">{{ $t('webcChat.send') }}</BaseButton>
        <BaseButton v-else intent="secondary" @click="cancel">{{ $t('webcChat.stop') }}</BaseButton>
      </div>
    </div>

    <!-- 全局错误提示 -->
    <div v-if="errorMessage" class="fixed bottom-20 left-1/2 -translate-x-1/2 bg-danger-50 text-danger-700 text-xs px-3 py-2 rounded-lg shadow z-20">
      {{ errorMessage }}
    </div>

    <!-- 真机诊断启用进度提示（3 秒内连点 10 次启用，见 onPageTap） -->
    <div v-if="tapHint" class="fixed bottom-2 left-2 bg-surface border border-default rounded px-2 py-1 text-xs text-muted z-50">
      {{ tapHint }}
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, nextTick, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { applyLocale, normalizeLocale } from '@/i18n'
import {
  buildIdentityQuery, getBootstrap, postChat, uploadFile, cancelRunner,
  getRunner, getActiveRunner, getSessionMessages, listSessions, webCFileUrl, runnerEventsUrl,
  readStoredSessionId, writeStoredSessionId, clearStoredSessionId, resolveClientId,
  type IdentityQuery, type UploadRef, type RunnerSnapshot, type SessionSummary,
  type ChannelMessage
} from '@/api/webC'
import { renderMarkdown } from '@/utils/markdown'
import { restrainedProgress } from '@/utils/webCProgress'
import { resolveWebCStatusLine } from '@/utils/webCStatusLine'
import { generateUuid } from '@/utils/uuid'
import ImageGallery from '@/components/ui/ImageGallery.vue'
import DownloadFileCard from '@/components/DownloadFileCard.vue'
import BaseButton from '@/components/ui/BaseButton.vue'

interface ChatMessage {
  message_id?: string
  role: 'user' | 'assistant'
  content: string
  created_at?: string
  attachments: Record<string, unknown>[]
  images: import('@/types').ImageRef[]
  files: import('@/types').DownloadableFile[]
  /** 消息种类：clarification = ask_user 澄清反问（渠道纯文本，按 pre-wrap 渲染） */
  kind?: string
}

const route = useRoute()
const { t } = useI18n()
const tenantId = computed(() => String(route.params.tenant_id || ''))
const configId = computed(() => String(route.params.config_id || ''))
const isEmbed = computed(() => route.query.embed === '1')

const identity = ref<IdentityQuery>({ uid: '' })
const identityMode = ref('')
const identityName = ref('')
const greeting = ref('')
const headerTitle = ref('')
// 副标题（渠道 config，空串兜底「智能助手」）与自定义 Logo（data URL，空串=系统默认图标）
const subtitle = ref('')
const logoUrl = ref('')
const subagentName = ref('')
const allowAttachment = ref(false)
const showHistoryEnabled = ref(false)
const sessions = ref<SessionSummary[]>([])
const currentSessionId = ref('')
const messages = ref<ChatMessage[]>([])
const isLoading = ref(true)
const showHistory = ref(false)
const errorMessage = ref('')

const inputText = ref('')
const pendingAttachments = ref<UploadRef[]>([])
const submitting = ref(false)
const streamingText = ref('')
const waitingText = ref('')
/** 当前等待反问的 wait_id（与 waitingText 同步维护，供回复提交后识别陈旧等待） */
const waitingWaitId = ref('')
/** 刚提交回复所对应的 wait_id：control 消费是异步的，受理后短时间内快照
 * 仍可能读到旧 waiting 状态（agent2 2026-11-25 追问回复无响应事故根因）。
 * 观察期间快照里出现同 wait_id 的等待属陈旧快照，忽略并继续观察。 */
const repliedWaitId = ref('')
const progressText = ref('')
const runnerStatus = ref('')
/** 标签页级 client_id（跨端并发观测用） */
const clientId = resolveClientId()
/** 跨端切回节流时间戳（ms） */
let lastVisibilitySyncAt = 0
/** 上次已打印的 snapshot.progress 原文（值变化才打印日志，长期保留勿删） */
let lastSnapshotProgressLog: string | undefined
const streamFailed = ref(false)
const isTerminal = ref(true)
const streamingActive = ref(false)
const scrollContainer = ref<HTMLElement | null>(null)
const inputEl = ref<HTMLTextAreaElement | null>(null)
const rootEl = ref<HTMLElement | null>(null)
const tapHint = ref('')

// ============== 真机诊断开关（2026-11-24 iOS 微信右侧裁切排查） ==============
// 3 秒内连点页面 10 次启用 vConsole 布局诊断（真机-only 问题无法在桌面复现，
// 靠测试同学点「复制诊断」回传视口/缩放数据）。启用后 sessionStorage 记忆，
// 本次会话内刷新/跳转不丢；会话结束自动失效，不影响普通用户。
const DIAG_TAPS = 10
const DIAG_WINDOW_MS = 3000
const DIAG_STORAGE_KEY = 'webc_vconsole'
let tapCount = 0
let tapFirstAt = 0
let tapHintTimer: ReturnType<typeof setTimeout> | null = null
let diagnosticsOn = false

/** 真机诊断 refs：补滚循环记录「键盘补滚」快照时复用同一份 */
const diagRefs = {
  getTextarea: () => inputEl.value,
  getScrollContainer: () => scrollContainer.value,
  getRoot: () => rootEl.value,
}
let diagModule: typeof import('@/utils/webCDiagnostics') | null = null

function enableDiagnostics() {
  if (diagnosticsOn) return
  diagnosticsOn = true
  tapHint.value = ''
  if (tapHintTimer) { clearTimeout(tapHintTimer); tapHintTimer = null }
  try { sessionStorage.setItem(DIAG_STORAGE_KEY, '1') } catch { /* 隐私模式等场景忽略 */ }
  void import('@/utils/webCDiagnostics')
    .then(m => {
      diagModule = m
      return m.setupWebCDiagnostics(diagRefs)
    })
    .catch((e) => {
      // 加载失败必须用户可见（真机上没有 console 可看）
      tapHint.value = t('webcChat.diagFailed')
      setTimeout(() => { tapHint.value = '' }, 3000)
      console.warn('[webC诊断] 启用失败', e)
    })
}

function onPageTap() {
  if (diagnosticsOn) return
  const now = Date.now()
  if (now - tapFirstAt > DIAG_WINDOW_MS) tapCount = 0
  if (tapCount === 0) tapFirstAt = now
  tapCount++
  if (tapCount >= DIAG_TAPS) {
    enableDiagnostics()
    return
  }
  if (tapCount >= 4) {
    tapHint.value = t('webcChat.diagMoreTaps', { n: DIAG_TAPS - tapCount })
    if (tapHintTimer) clearTimeout(tapHintTimer)
    tapHintTimer = setTimeout(() => { tapHint.value = '' }, 1500)
  }
}

/** 回焦输入框：流式期间 textarea 被 disabled 导致焦点丢失，每轮结束后自动归还 */
async function focusInput() {
  await nextTick()
  if (isExpanded.value) expandedEl.value?.focus()
  else inputEl.value?.focus()
}

// ============== 输入框自动增高 + 全屏编辑（2026-11-30 反馈，微信同款） ==============
// 自动增高：输入时按 scrollHeight 撑高，1 行起、上限约 9 行（超出内部滚动）；
// 清空（发送/切换会话）后由 inputText watcher 收回 1 行。
// 全屏编辑：⤢ 按钮进入覆盖整页的编辑层，Enter 改为换行（发送靠按钮），与微信语义一致。

/** 输入框最大高度（px）：移动端 16px 字号 20px 行高 × 9 行 + 上下内边距/边框 */
const INPUT_MAX_HEIGHT = 200
/** 全屏编辑模式开关（全屏层与普通输入框共用 inputText） */
const isExpanded = ref(false)
const expandedEl = ref<HTMLTextAreaElement | null>(null)

function autoResizeTextarea() {
  const el = inputEl.value
  if (!el) return
  el.style.height = 'auto'
  const cs = window.getComputedStyle(el)
  const borderVertical = parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth)
  el.style.height = Math.min(el.scrollHeight + borderVertical, INPUT_MAX_HEIGHT) + 'px'
}

watch(inputText, () => { void nextTick(autoResizeTextarea) })

async function expandInput() {
  isExpanded.value = true
  await nextTick()
  const el = expandedEl.value
  if (!el) return
  el.focus()
  // 光标移到末尾，续写体验
  el.selectionStart = el.selectionEnd = el.value.length
}

async function collapseInput() {
  isExpanded.value = false
  await nextTick()
  autoResizeTextarea()
  if (!submitting.value) inputEl.value?.focus()
}

/** 全屏层发送：先收起再走统一 submit（清空 inputText 会联动收回普通输入框高度） */
function submitFromExpanded() {
  isExpanded.value = false
  void submit()
}

// ============== 移动端软键盘适配（2026-11-30 反馈） ==============
// 现象：智能体流式回答时点输入框，软键盘弹出遮挡回复内容。
// 根因：iOS WKWebView/微信与 Android Chrome（默认 resizes-visual）键盘弹出
// 均不收缩布局视口，100dvh 根容器保持全屏高，输入区与消息流底部被键盘盖住。
// 修复：触屏设备上把根容器高度钉到 visualViewport.height，键盘弹出即收缩，
// 输入区自然位于键盘上方；收缩前若在消息底部，收缩后回底，流式回复保持可见。
// Android Chrome 108+ 另配合 viewport meta 的 interactive-widget=resizes-content
// （frontend/index.html），键盘弹出直接收缩布局视口，与本逻辑叠加结果一致。
const KEYBOARD_SHRINK_THRESHOLD = 10

/** 键盘收起态的 vv 高度基线：键盘开启判定不与 innerHeight 比较——华为 XWEB
 * （Chrome 150）遵守 interactive-widget=resizes-content，弹键盘时 innerHeight
 * 与 vv.height 一起收缩，两者恒相等，按 innerHeight 判「键盘已收起」会把
 * 补滚全部拦掉（2026-12-01 真机复现）。改与最近一次「键盘收起态」的 vv.height
 * 比较，基线在挂载、聚焦、键盘收起时刷新。 */
let keyboardClosedVVH = 0
let keyboardWasOpen = false
function isKeyboardOpen(): boolean {
  const vv = window.visualViewport
  if (!vv || !keyboardClosedVVH) return false
  return vv.height < keyboardClosedVVH - KEYBOARD_SHRINK_THRESHOLD
}

/** 键盘开启期间的回底稳定循环：不依赖 resize 事件。真机诊断显示首次弹键盘
 * 可能不派发 vv resize（或派发早于布局收缩完成），事件驱动的回底全部落空；
 * 且首次弹键盘 IME 冷启动，布局收缩完成可晚于 500ms（第二次 IME 已热所以正常）。
 * 改为聚焦驱动：textarea focusin 后按固定节拍在最长 1.8s 内反复「钉根容器
 * 高度 + 回底」，键盘收起即停止干预（用户可能已上翻看历史）。 */
let keyboardRescrollTimers: ReturnType<typeof setTimeout>[] = []
function clearKeyboardRescrollTimers() {
  for (const t of keyboardRescrollTimers) clearTimeout(t)
  keyboardRescrollTimers = []
}
function startKeyboardOpenRescroll() {
  clearKeyboardRescrollTimers()
  for (const delay of [0, 150, 350, 700, 1200, 1800]) {
    keyboardRescrollTimers.push(setTimeout(() => {
      const vv = window.visualViewport
      const root = rootEl.value
      if (!vv || !root) return
      if (!window.matchMedia('(pointer: coarse)').matches) return
      if (vv.scale > 1.01) return
      // 键盘已收起：不钉高度不回底
      if (!isKeyboardOpen()) return
      root.style.height = `${vv.height}px`
      scrollToBottom()
      diagModule?.noteKeyboardRescroll(diagRefs)
    }, delay))
  }
}

/** 输入框聚焦：刷新收起态基线（此刻键盘尚未弹出，vv 即收起态高度）并启动
 * 补滚循环——覆盖内核不派发 vv resize 的首次弹键盘场景 */
function onComposerFocusIn(e: FocusEvent) {
  const target = e.target as HTMLElement | null
  if (!target || (target !== inputEl.value && target !== expandedEl.value)) return
  keyboardClosedVVH = window.visualViewport?.height ?? window.innerHeight
  startKeyboardOpenRescroll()
}

function onVisualViewportChange() {
  const vv = window.visualViewport
  const root = rootEl.value
  if (!vv || !root) return
  const coarse = window.matchMedia('(pointer: coarse)').matches
  // 仅触屏设备处理（桌面窗口缩放触发的 vv 变化不干预）
  if (!coarse) return
  // 双指缩放态（scale > 1）时 vv.height 变小不代表键盘弹出，不调整
  if (vv.scale > 1.01) return
  // iOS 弹键盘瞬间会滚动整页以露出聚焦框；页面只有一屏，滚回顶部防 header 出屏
  if (window.scrollY > 0) window.scrollTo(0, 0)
  root.style.height = `${vv.height}px`
  const open = isKeyboardOpen()
  if (open && !keyboardWasOpen) {
    // 键盘弹出导致容器收缩（2026-11-30 华为真机定版）：无条件回底。
    // 此前仅 nearBottom 时回底，看历史时弹键盘后最新消息落到可视区外，
    // 被感知为「键盘遮挡最下面的消息」。键盘弹出是明确的交互意图，
    // 回底让最新消息与流式回复始终可见。
    void scrollToBottomAfterRender()
    startKeyboardOpenRescroll()
  }
  if (!open && keyboardWasOpen) {
    // 键盘收起：恢复收起态基线，不回跳（保留用户当前位置）
    keyboardClosedVVH = vv.height
  }
  keyboardWasOpen = open
}

// ============== 过程状态克制呈现（2026-11-25，小屏单行状态位） ==============
// 数据来源：Runner 快照 snapshot.progress（durable_control 只保留最新一条 progress
// 事件文本）。呈现原则：单行替代式更新、正文出现即让位、失败不外显（保持中性）。

// 克制化过滤实现见 utils/webCProgress.ts 的 restrainedProgress（可单测）

/** 用户是否处于消息底部附近（80px 容差）：流式期间仅在此为 true 时跟随滚动，
 * 避免访客上翻查看历史/过程时被每一帧快照刷新强行拉回底部 */
function isNearBottom(): boolean {
  const el = scrollContainer.value
  if (!el) return true
  return el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

let observeAbort = new AbortController()
/** 终态为「被新消息取代」的挂起标记：终态收尾 reload 后插入提示气泡
 * （reload 会整体替换 messages，提示必须在 reload 之后 push） */
const supersededNoticePending = ref(false)
const activeRunnerId = ref('')

/** 跨端/切回页面状态同步：标签页重新可见或聚焦时刷新历史并接管同会话在途/排队执行（节流 2s） */
async function syncOnPageVisible() {
  if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
  if (!currentSessionId.value || submitting.value || streamingActive.value) return
  const now = Date.now()
  if (now - lastVisibilitySyncAt < 2000) return
  lastVisibilitySyncAt = now
  await reloadMessages()
  await adoptActiveRunner(currentSessionId.value)
}

function onVisibilityOrFocus() {
  void syncOnPageVisible()
}

onBeforeUnmount(() => {
  // 组件卸载：中止进行中的 SSE/轮询连接与刷新循环（防泄漏）
  observeAbort.abort()
  submitting.value = false
  streamingActive.value = false
  rootEl.value?.removeEventListener('pointerdown', onPageTap)
  document.removeEventListener('visibilitychange', onVisibilityOrFocus)
  document.removeEventListener('focusin', onComposerFocusIn)
  window.removeEventListener('focus', onVisibilityOrFocus)
  clearKeyboardRescrollTimers()
  window.visualViewport?.removeEventListener('resize', onVisualViewportChange)
  window.visualViewport?.removeEventListener('scroll', onVisualViewportChange)
})

const canSubmit = computed(() => (inputText.value.trim().length > 0 || pendingAttachments.value.length > 0))
// 状态行兜底判定实现见 utils/webCStatusLine.ts 的 resolveWebCStatusLine（可单测）；
// 覆盖排队中以及工具空窗两个场景。
const statusLine = computed(() => resolveWebCStatusLine({
  streamingActive: streamingActive.value,
  isTerminal: isTerminal.value,
  streamingText: streamingText.value,
  waitingText: waitingText.value,
  streamFailed: streamFailed.value,
  progressText: progressText.value,
  runnerStatus: runnerStatus.value,
}))
// uid 模式（仅 userid 链接）：会话 id 由 sessionStorage 持有，无历史入口（设计 §3.5）
const isUidMode = computed(() => identityMode.value === 'uid')

onMounted(async () => {
  // 真机诊断：会话内已启用过（sessionStorage 记忆）则直接恢复；否则监听连点手势
  try {
    if (sessionStorage.getItem(DIAG_STORAGE_KEY) === '1') enableDiagnostics()
  } catch { /* sessionStorage 不可用忽略 */ }
  // 用 pointerdown 计数：iOS WKWebView 上快速连点会被 double-tap-to-zoom 手势
  // 判定吞掉合成 click（10 下物理点击只有部分到达），pointerdown 按下即触发不受影响
  rootEl.value?.addEventListener('pointerdown', onPageTap)
  document.addEventListener('visibilitychange', onVisibilityOrFocus)
  document.addEventListener('focusin', onComposerFocusIn)
  window.addEventListener('focus', onVisibilityOrFocus)
  keyboardClosedVVH = window.visualViewport?.height ?? window.innerHeight
  window.visualViewport?.addEventListener('resize', onVisualViewportChange)
  window.visualViewport?.addEventListener('scroll', onVisualViewportChange)
  identity.value = buildIdentityQuery(configId.value, route.query as Record<string, unknown>)
  // web_c 语言链（设计 §3.2 作用域 B）：?lang= 显式参数最优先（不读 localStorage）；
  // bootstrap 回显服务端解析结果（?lang > agent 默认 > 租户默认），无 ?lang 时按其同步
  const explicitLang = normalizeLocale(typeof route.query.lang === 'string' ? route.query.lang : '')
  if (explicitLang) await applyLocale(explicitLang)
  try {
    const data = await getBootstrap(tenantId.value, configId.value, identity.value)
    greeting.value = data.greeting
    identityMode.value = data.identity?.mode || ''
    identityName.value = data.identity?.display_name || ''
    subagentName.value = data.subagent?.name || ''
    allowAttachment.value = data.allow_attachment === true
    showHistoryEnabled.value = data.show_history === true
    headerTitle.value = subagentName.value || t('webcChat.serviceTitle')
    // 渠道配置的副标题与 Logo：空值兜底系统默认
    subtitle.value = (data.subtitle || '').trim() || t('webcChat.assistantSubtitle')
    logoUrl.value = data.logo || ''
    // 渠道配置的页面标题：覆盖 document.title（小程序 web-view 等容器导航栏读取它）
    if (data.title) document.title = data.title
    sessions.value = data.sessions || []
    if (!explicitLang) {
      const serverLocale = normalizeLocale(data.locale)
      if (serverLocale) await applyLocale(serverLocale)
    }
    if (isUidMode.value) {
      await restoreStoredSession()
    } else if (sessions.value.length) {
      await openSession(sessions.value[0].session_id)
    } else {
      isLoading.value = false
    }
  } catch (e) {
    isLoading.value = false
    errorMessage.value = e instanceof Error ? e.message : t('webcChat.channelUnavailable')
    // ext-only 渠道用匿名打开会被 403：给出可理解的提示
    if (!identity.value.u && !identity.value.uid) errorMessage.value = t('webcChat.enterFromSite')
  }
})

/** uid 模式进入页面：恢复 sessionStorage 持有的当前会话；会话已被清理/无权访问
 * 时清存储进入空白聊天（不读 bootstrap sessions——uid 模式服务端恒空） */
async function restoreStoredSession() {
  const stored = readStoredSessionId(configId.value)
  if (!stored) {
    isLoading.value = false
    return
  }
  currentSessionId.value = stored
  try {
    const data = await getSessionMessages(tenantId.value, configId.value, identity.value, stored, 1, 200)
    messages.value = (data.messages || []).slice().reverse().map(toChatMessage)
      .sort((a, b) => msgTimeValue(a) - msgTimeValue(b))
    await nextTick()
    scrollToBottom()
  } catch {
    // 会话不存在/归属校验失败：清存储重新开始，不阻断输入
    clearStoredSessionId(configId.value)
    currentSessionId.value = ''
    messages.value = []
    isLoading.value = false
    return
  }
  isLoading.value = false
  await adoptActiveRunner(stored)
}

function sessionTitle(s: SessionSummary): string {
  const prefix = subagentName.value ? `[${subagentName.value}] ` : ''
  return `${prefix}${t('webcChat.sessionLabel', { time: formatTime(s.updated_at || s.created_at || '') })}`
}

function formatTime(value?: string): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return `${date.getMonth() + 1}/${date.getDate()} ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
}

/** 消息时间戳：MM-DD HH:mm:ss（与主聊天页 MessageItem 一致） */
function formatMsgTime(value?: string): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

// ============== 消息加载与渲染 ==============

function newClientId(): string {
  // 经工具函数兜底：旧内核（Chromium <92）无 crypto.randomUUID
  return `wc_${generateUuid()}`
}

/** 本地乐观渲染消息的时间戳（服务端权威校准以 reload 为准） */
function nowIso(): string {
  return new Date().toISOString()
}

async function openSession(sessionId: string) {
  currentSessionId.value = sessionId
  await reloadMessages()
  await adoptActiveRunner(sessionId)
}

/** 刷新/重进后接管在途执行：查询会话活跃 runner（running/finalizing/queued）并恢复
 * 观察态（输入框禁用、停止按钮可见）。背景：页面刷新/微信切后台回收重进后 submitting
 * 复位，前端丢失执行中感知，用户误以为卡住再发新消息会触发渠道侧取消在途执行
 * （supersede，2026-11-26 聊易 trace tr_runner_2f41da/356b58 事故）。waiting 不接管：
 * 反问已落历史消息，回复走新消息通道。查询失败静默跳过（输入可用，由下次提交兜底）。 */
async function adoptActiveRunner(sessionId: string): Promise<void> {
  if (submitting.value || streamingActive.value) return
  try {
    const data = await getActiveRunner(tenantId.value, configId.value, identity.value, sessionId)
    // await 期间用户可能已提交新消息或切换/新建会话，复检防止并发双观察者或跨会话串流
    if (!data.runner_id || submitting.value || streamingActive.value || currentSessionId.value !== sessionId) return
    // 重建 AbortController：先前 ask_user 停车可能已中止旧 observeAbort，不重建会导致接管秒退
    observeAbort.abort()
    observeAbort = new AbortController()
    activeRunnerId.value = data.runner_id
    runnerStatus.value = data.status || ''
    submitting.value = true
    streamingActive.value = true
    isTerminal.value = false
    streamFailed.value = false
    void observeRunner(data.runner_id)
  } catch {
    /* 查询失败保持现状：输入可用，提交后走既有受理/取消链路 */
  }
}

async function switchSession(sessionId: string) {
  if (sessionId === currentSessionId.value) return
  showHistory.value = false
  resetStreamState()
  await openSession(sessionId)
}

/** 新会话：本地进入空白聊天，首条消息发送时才调后端惰性创建（避免空会话垃圾数据）；
 * uid 模式同步清掉 sessionStorage 持有的当前会话 */
function startNewSession() {
  showHistory.value = false
  resetStreamState()
  if (isUidMode.value) clearStoredSessionId(configId.value)
  currentSessionId.value = ''
  messages.value = []
  isLoading.value = false
  errorMessage.value = ''
}

/** 打开侧栏时刷新会话列表（新会话/其他标签页产生的会话在此同步） */
function toggleHistory() {
  showHistory.value = !showHistory.value
  if (showHistory.value) void refreshSessions()
}

async function refreshSessions() {
  try {
    const data = await listSessions(tenantId.value, configId.value, identity.value, 20)
    sessions.value = (data.sessions || []).slice().sort((a, b) =>
      (Date.parse(b.updated_at || b.created_at || '') || 0) - (Date.parse(a.updated_at || a.created_at || '') || 0))
  } catch {
    /* 列表刷新失败保持现状 */
  }
}

function resetStreamState() {
  observeAbort.abort()
  observeAbort = new AbortController()
  supersededNoticePending.value = false
  streamingText.value = ''
  waitingText.value = ''
  waitingWaitId.value = ''
  progressText.value = ''
  runnerStatus.value = ''
  streamFailed.value = false
  isTerminal.value = true
  streamingActive.value = false
  submitting.value = false
}

async function reloadMessages() {
  if (!currentSessionId.value) return
  try {
    const data = await getSessionMessages(tenantId.value, configId.value, identity.value, currentSessionId.value, 1, 200)
    // 后端按 id 倒序返回，先逆序为 id 升序再按时间稳定排序，同时间戳时保持 user 在 assistant 之前
    messages.value = (data.messages || []).slice().reverse().map(toChatMessage)
      .sort((a, b) => msgTimeValue(a) - msgTimeValue(b))
  } catch {
    /* 历史加载失败不阻断输入 */
  }
  isLoading.value = false
  await nextTick()
  scrollToBottom()
}

function msgTimeValue(m: ChatMessage): number {
  const t = Date.parse(m.created_at || '')
  return Number.isNaN(t) ? 0 : t
}

function toChatMessage(m: ChannelMessage): ChatMessage {
  const attachments = Array.isArray(m.attachments) ? m.attachments : []
  const images = attachments.filter(a => (a as Record<string, unknown>).type === 'image') as unknown as import('@/types').ImageRef[]
  const files = attachments
    .filter(a => (a as Record<string, unknown>).type !== 'image')
    .map(a => toDownloadable(a as Record<string, unknown>))
  return {
    message_id: m.message_id,
    role: m.role === 'user' ? 'user' : 'assistant',
    content: m.content || '',
    created_at: m.created_at,
    kind: String((m.metadata as Record<string, unknown> | null | undefined)?.kind || ''),
    attachments: attachments.filter(a => (a as Record<string, unknown>).type !== 'image'),
    images,
    files
  }
}

function toDownloadable(att: Record<string, unknown>): import('@/types').DownloadableFile {
  const fileId = String(att.file_id || '')
  return {
    file_id: fileId,
    file_name: String(att.name || att.file_name || fileId),
    file_size: Number(att.size || att.file_size || 0),
    download_url: String(att.download_url || webCFileUrl(tenantId.value, configId.value, identity.value, fileId)),
    mime_type: att.mime_type ? String(att.mime_type) : undefined
  }
}

function scrollToBottom() {
  const el = scrollContainer.value
  if (el) el.scrollTop = el.scrollHeight
}

/** 等本轮 Vue 渲染完成后再滚到底部：push 消息后同步调用会在 DOM 更新前滚动，
 * 滚到的还是旧底部，新消息（用户问题/状态行）留在视口下方不可见
 * （2026-11-26 测试反馈：发送后看不到自己刚发的问题，只有停止按钮可感知）。
 * 此后 applySnapshot 的 isNearBottom 跟随守卫基于真实底部，流式帧可正常跟随。 */
async function scrollToBottomAfterRender() {
  await nextTick()
  scrollToBottom()
}

function onScroll() {
  /* 消息量按需分页：当前一次拉取 200 条，预留滚动加载扩展点 */
}

// ============== 附件 ==============

async function onFileChosen(event: Event) {
  if (!allowAttachment.value) return
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  for (const file of files) {
    if (pendingAttachments.value.length >= 10) {
      errorMessage.value = t('webcChat.attachLimit')
      break
    }
    try {
      const ref = await uploadFile(tenantId.value, configId.value, identity.value, file)
      pendingAttachments.value.push(ref)
    } catch (e) {
      errorMessage.value = e instanceof Error ? e.message : t('webcChat.uploadFailed')
    }
  }
}

function onPaste(event: ClipboardEvent) {
  if (!allowAttachment.value) return
  const files = Array.from(event.clipboardData?.files || [])
  if (files.length) {
    event.preventDefault()
    void onFileChosen({ target: { files } } as unknown as Event)
  }
}

function removePending(index: number) {
  pendingAttachments.value.splice(index, 1)
}

// ============== 发送与流式渲染 ==============

async function submit() {
  if (!canSubmit.value || submitting.value) return
  const text = inputText.value.trim()
  const attachments = pendingAttachments.value.slice()
  inputText.value = ''
  pendingAttachments.value = []
  errorMessage.value = ''
  // 回复追问时先记下所应答的 wait_id，供观察期间识别 control 消费前的陈旧 waiting 快照
  repliedWaitId.value = waitingWaitId.value
  resetStreamState()

  // 本地先渲染用户消息（服务端落库后由 reload 校准）
  messages.value.push({
    role: 'user',
    content: text,
    created_at: nowIso(),
    attachments: attachments.map(a => ({ type: a.type, file_id: a.file_id, name: a.name, mime_type: a.mime_type, size: a.size })),
    images: [],
    files: []
  })
  await scrollToBottomAfterRender()
  submitting.value = true
  streamingActive.value = true
  isTerminal.value = false

  try {
    const isNewSession = !currentSessionId.value
    const reply = await postChat(tenantId.value, configId.value, identity.value, {
      text,
      client_request_id: newClientId(),
      attachments,
      session_id: currentSessionId.value || undefined,
      new_session: isNewSession || undefined,
      client_id: clientId
    })
    currentSessionId.value = reply.session_id
    if (isUidMode.value) writeStoredSessionId(configId.value, reply.session_id)
    if (isNewSession) void refreshSessions()
    // 长期保留（勿删）：提交受理结果（身份模式/会话/runner 直答与反问），真机排查渠道链路用
    console.log(`${new Date().toLocaleTimeString()} [webC submit]`, {
      mode: identityMode.value, session_id: reply.session_id, runner_id: reply.runner_id,
      direct_reply: !!reply.direct_reply, waiting_text: reply.waiting_text || '',
      queued: !!reply.queued,
    })
    if (reply.direct_reply) {
      messages.value.push({ role: 'assistant', content: reply.direct_reply, created_at: nowIso(), attachments: [], images: [], files: [] })
      void scrollToBottomAfterRender()
      submitting.value = false
      streamingActive.value = false
      isTerminal.value = true
      void focusInput()
      return
    }
    if (reply.runner_id) {
      activeRunnerId.value = reply.runner_id
      runnerStatus.value = reply.queued || reply.status === 'queued' ? 'queued' : (reply.status || '')
      waitingText.value = reply.waiting_text || ''
      await observeRunner(reply.runner_id)
    } else {
      submitting.value = false
      streamingActive.value = false
      isTerminal.value = true
      void focusInput()
    }
  } catch (e) {
    submitting.value = false
    streamingActive.value = false
    isTerminal.value = true
    streamFailed.value = !waitingText.value
    errorMessage.value = e instanceof Error ? e.message : t('webcChat.sendFailed')
    void focusInput()
  }
}

async function cancel() {
  // 停止按钮：服务端 cancel 终止当前执行，本地复位输入状态
  const runnerId = activeRunnerId.value
  resetStreamState()
  void focusInput()
  if (runnerId) {
    try {
      await cancelRunner(tenantId.value, configId.value, identity.value, runnerId)
    } catch {
      /* 取消失败由终态刷新/下次会话拉取兜底 */
    }
  }
}

// ============== SSE 事件与快照过程日志（长期保留，勿删） ==============
// 作用：webC 渠道的工具/技能调用起止、执行结果成功/失败、过程状态在此输出到
// console，供真机 vConsole 长期排查（如签名链接无过程状态类问题）。
// 写法参照 /chat 页 useAgent.ts addProgress 的 console 风格：时间戳 + [webC xxx]
// 标签；与 /chat 页 [Agent tool_*] 日志同属「豁免清理：保留观察」范畴，不属于
// frontend_dev.md 中「临时调试日志（bug 修复后删除）」，后续清理 console 时勿删本节。
/** 流式正文分块/复位帧：逐帧打印会刷屏，静默跳过 */
const SSE_MUTED_KINDS = new Set(['response', 'reset'])

/** SSE 事件分级打印：错误 warn；工具/技能/过程 info（与 /chat 页 [Agent tool_*] 同口径）；其余 log */
function logWebCEvent(kind: string, data: unknown): void {
  if (SSE_MUTED_KINDS.has(kind)) return
  const ts = new Date().toLocaleTimeString()
  if (kind === 'error' || kind === 'iteration_limit') {
    console.warn(`${ts} [webC ${kind}]`, data)
  } else if (kind === 'tool_start' || kind === 'tool_result' || kind === 'progress'
    || kind === 'tool_messages' || kind === 'llm_call') {
    // 豁免清理：工具/技能调用起止与结果输出，长期保留观察（同 /chat 页 [Agent tool_*]）
    console.info(`${ts} [webC ${kind}]`, data)
  } else {
    console.log(`${ts} [webC ${kind}]`, data)
  }
}

function applySnapshot(runner: RunnerSnapshot) {
  runnerStatus.value = runner.status || ''
  const snapshotWaitId = String((runner.snapshot?.waiting as { wait_id?: unknown } | undefined)?.wait_id ?? '')
  if (runner.waiting_text) {
    // 追问回复受理后 control 消费是异步的，短窗口内快照仍是旧 waiting（同 wait_id）。
    // 视为陈旧快照：忽略并继续观察，等恢复后的新一轮反问（新 wait_id）或终态。
    if (snapshotWaitId && repliedWaitId.value && snapshotWaitId === repliedWaitId.value) return
    // ask_user 停车等用户回复：主动结束本轮观察。SSE 事件流对 waiting（非终态）
    // 不关闭，不主动断开将令 submitting 恒为 true、输入框永久禁用（测试反馈 2026-11-19）。
    // 反问经 finally 落入消息流，用户回复走新一轮 /chat，由后端应答等待中的澄清
    waitingText.value = runner.waiting_text
    waitingWaitId.value = snapshotWaitId
    streamingText.value = ''
    progressText.value = ''
    isTerminal.value = true
    streamFailed.value = false
    observeAbort.abort()
    return
  }
  waitingText.value = ''
  // 过程状态单行呈现：正文未出现前显示，正文出现后由 streamingText 气泡让位（克制原则）
  progressText.value = restrainedProgress(runner.snapshot?.progress)
  // 长期保留（勿删）：快照 progress 原文与克制化结果对比，值变化时才打印（防刷屏）。
  // 用于排查「有 progress 事件但页面不显示」——raw 有值而 display 为空即被克制化过滤
  if (runner.snapshot?.progress !== lastSnapshotProgressLog) {
    lastSnapshotProgressLog = runner.snapshot?.progress
    console.info(`${new Date().toLocaleTimeString()} [webC snapshot.progress]`, {
      raw: runner.snapshot?.progress, display: progressText.value, status: runner.status,
    })
  }
  const output = runner.result?.output || runner.snapshot?.output || ''
  streamingText.value = output
  // 仅当用户本就在底部才跟随滚动，避免每帧快照刷新强拉回底部打断回看
  if (isNearBottom()) scrollToBottom()
}

async function refreshOnce(runnerId: string, signal?: AbortSignal): Promise<'running' | 'terminal'> {
  const { runner } = await getRunner(tenantId.value, configId.value, identity.value, runnerId)
  applySnapshot(runner)
  if (['completed', 'failed', 'cancelled'].includes(runner.status)) {
    isTerminal.value = true
    const isSuperseded = runner.status === 'cancelled'
      && (runner.cancel_reason === 'superseded_by_new_message'
          || runner.cancel_reason === 'superseded_by_other_client')
    if (runner.status !== 'completed' && !isSuperseded) streamFailed.value = true
    // 被新消息或其他端取代（public_view 白名单透出 cancel_reason）：仅本次观察未被
    // 中止时记挂起标记，不设置 streamFailed（避免同时显示「本轮对话未完成，请重试」）。
    if (isSuperseded && signal && !signal.aborted) {
      supersededNoticePending.value = true
    }
    return 'terminal'
  }
  return 'running'
}

/** SSE 事件流消费：事件无载荷，每帧触发快照刷新；流结束 = 执行已终态结算。
 * cursor 在 observeRunner 作用域持有（cursorRef），重连续传不重放。 */
async function consumeEvents(runnerId: string, signal: AbortSignal, cursorRef: { seq: number }): Promise<void> {
  for (;;) {
    const response = await fetch(runnerEventsUrl(tenantId.value, configId.value, identity.value, runnerId, cursorRef.seq), { signal })
    if (!response.ok || !response.body) throw new Error('SSE unavailable')
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let terminalHit = false
    let refreshTimer: ReturnType<typeof setTimeout> | null = null
    const scheduleRefresh = () => {
      if (refreshTimer || terminalHit) return
      refreshTimer = setTimeout(() => {
        refreshTimer = null
        void refreshOnce(runnerId, signal)
          .then(state => { if (state === 'terminal') terminalHit = true })
          .catch(() => { /* 单次刷新失败容忍，等下一帧 */ })
      }, 120)
    }
    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done || terminalHit || signal.aborted) break
        buffer += decoder.decode(value, { stream: true })
        let idx: number
        while ((idx = buffer.indexOf('\n\n')) >= 0 && !terminalHit) {
          const frame = buffer.slice(0, idx)
          buffer = buffer.slice(idx + 2)
          const seqMatch = frame.match(/^id:\s*(\d+)/m)
          if (seqMatch) cursorRef.seq = Math.max(cursorRef.seq, parseInt(seqMatch[1], 10))
          // 长期保留：解析帧内事件类型与载荷打印（data 为单行 JSON；正文分块类已在 logWebCEvent 内静默）
          const kindMatch = frame.match(/^event:\s*(\S+)/m)
          if (kindMatch) {
            const dataMatch = frame.match(/^data:\s*(.*)$/m)
            let payload: unknown = undefined
            if (dataMatch) {
              try { payload = JSON.parse(dataMatch[1]) } catch { payload = dataMatch[1] }
            }
            logWebCEvent(kindMatch[1], payload)
          }
          if (frame.includes('event:')) scheduleRefresh()
        }
        if (terminalHit) break
      }
    } finally {
      if (refreshTimer) clearTimeout(refreshTimer)
      void reader.cancel().catch(() => {})
    }
    if (terminalHit || signal.aborted) return
    // 流干净关闭但未见终态：上游观察连接有 120s 硬寿命上限（event_stream
    // LIFETIME_SECONDS），长任务会在非终态时被服务端断流，必须凭 cursor 续传
    // 重连；把干净关闭一律当已结算会让观察在 120s 处被静默截断，终态无人接收
    // （agent2 2026-11-25 tr_runner_bc18 事故：回复落库后页面不显示）。
    let state: 'running' | 'terminal' = 'running'
    try {
      if (await refreshOnce(runnerId, signal) === 'terminal') state = 'terminal'
    } catch { /* 刷新失败按 running 继续重连 */ }
    if (state === 'terminal' || signal.aborted) return
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
}

/** SSE 连续失败时的轮询兜底 */
async function pollUntilTerminal(runnerId: string, signal: AbortSignal) {
  for (let i = 0; i < 600; i++) {
    if (signal.aborted) return
    try {
      if (await refreshOnce(runnerId, signal) === 'terminal') return
    } catch {
      /* 网络抖动容忍 */
    }
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
}

async function observeRunner(runnerId: string) {
  const signal = observeAbort.signal
  const cursorRef = { seq: 0 }
  let failures = 0
  try {
    while (!signal.aborted) {
      try {
        await consumeEvents(runnerId, signal, cursorRef)
        break // consumeEvents 仅在终态结算或中止后返回（非终态断流已内部续传）
      } catch {
        if (signal.aborted) return
        failures++
        if (failures >= 3) {
          await pollUntilTerminal(runnerId, signal)
          break
        }
        await new Promise(resolve => setTimeout(resolve, 1000 * failures))
      }
    }
  } finally {
    if (!signal.aborted) {
      try {
        await refreshOnce(runnerId, signal)
      } catch {
        /* 终态刷新失败时由 reload 校准 */
      }
    }
    if (streamFailed.value === false && streamingText.value) {
      messages.value.push({ role: 'assistant', content: streamingText.value, created_at: nowIso(), attachments: [], images: [], files: [] })
    } else if (waitingText.value) {
      // ask_user 反问作为 assistant 消息入列（服务端按 wait_id 幂等落库，reload 权威校准去重）
      messages.value.push({ role: 'assistant', content: waitingText.value, created_at: nowIso(), kind: 'clarification', attachments: [], images: [], files: [] })
    }
    const hadWaiting = Boolean(waitingText.value)
    streamingText.value = ''
    waitingText.value = ''
    progressText.value = ''
    runnerStatus.value = ''
    streamingActive.value = false
    submitting.value = false
    // 服务端权威校准（同时触发终态补写）
    await reloadMessages()
    // 被其他端新消息取代：reload 会整体替换 messages，提示必须在 reload 后插入
    if (supersededNoticePending.value) {
      supersededNoticePending.value = false
      messages.value.push({
        role: 'assistant',
        content: t('webcChat.replacedNotice'),
        created_at: nowIso(),
        kind: 'superseded',
        attachments: [],
        images: [],
        files: []
      })
      void scrollToBottomAfterRender()
    } else if (!signal.aborted && !hadWaiting && currentSessionId.value) {
      // 同会话仍有其他端排队/在途任务时自动续接观察，保持双端视图同步
      await adoptActiveRunner(currentSessionId.value)
    }
    void focusInput()
  }
}
</script>

<style scoped>
.embed-mode {
  background: transparent;
}
/* iOS 微信真机适配（2026-11-24 反馈）：
   1. 100vh 在微信内置浏览器常大于可视高度（标题栏/键盘），dvh 修正「上滑不到顶部」；
      不支持 dvh 的旧内核回落 100vh（h-screen）。
   2. overflow-x: clip 把横向溢出就地裁切，防止 iOS WebKit 按溢出内容平移/展开
      整页布局视口——表现为右侧内容被裁、justify-end 的用户气泡整个出屏看不到。 */
.chat-root {
  height: 100vh;
  height: 100dvh;
  max-width: 100%;
  overflow-x: clip;
}
.markdown-body {
  overflow-wrap: anywhere;
}
/* iOS 聚焦自动放大防御（2026-11-24 二次反馈）：WKWebView 对 font-size < 16px 的
   输入控件聚焦时会 zoom 页面（scale ≈ 16/字号），微信内核键盘收起后不还原，
   表现为页面宽于视口可横向平移、右侧锚定内容（用户气泡/时间戳/停止按钮）出屏。
   移动端输入框字号提到 16px 使 Safari 跳过聚焦缩放；桌面端保持 text-sm。 */
.chat-root textarea {
  font-size: 16px;
}
@media (min-width: 768px) {
  .chat-root textarea {
    font-size: 14px;
  }
}
.markdown-body :deep(a) {
  color: var(--color-primary-600);
  text-decoration: underline;
  word-break: break-all;
}
.markdown-body :deep(a:hover) {
  color: var(--color-primary-700);
}
.markdown-body :deep(p) {
  margin: 0.25rem 0;
}
.markdown-body :deep(pre) {
  background: var(--bg-canvas, #f5f6f8);
  border-radius: 8px;
  padding: 8px;
  overflow-x: auto;
  font-size: 12px;
}
.markdown-body :deep(img) {
  max-width: 100%;
  border-radius: 8px;
}
/* 窄气泡内 Markdown 表格防挤压（2026-11-25）：外盒变 block 后表格总宽由内容
   决定，超出气泡宽度出横向滚动条，列不再被压成 2~3 字竖条 */
.markdown-body :deep(table) {
  display: block;
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
  margin: 0.5rem 0;
  font-size: 13px;
  -webkit-overflow-scrolling: touch;
}
.markdown-body :deep(th),
.markdown-body :deep(td) {
  border: 1px solid var(--border-default);
  padding: 6px 10px;
  text-align: left;
  overflow-wrap: normal; /* 覆盖 .markdown-body 继承的 anywhere，价格等短内容不被逐字切断 */
  min-width: 4em; /* 每列至少 4 字宽，杜绝竖条挤压 */
}
.markdown-body :deep(thead th) {
  background: var(--bg-canvas, #f5f6f8);
  font-weight: 600;
  white-space: nowrap; /* 表头不折行 */
}
</style>
