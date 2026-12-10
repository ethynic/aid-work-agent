<template>
  <!-- PortalLayout 模式下父级 router-view 已提供确定高度，用 h-full 填满；
       独立模式用 h-safe-screen 占满视口，保证头部/输入框固定、仅消息区滚动 -->
  <div :class="[isInPortalLayout ? 'h-full' : 'h-safe-screen', 'flex flex-col bg-gray-50']">
    <!-- Main Content -->
    <main class="flex-1 flex overflow-hidden">
      <!-- Session Sidebar - 仅在非 PortalLayout 模式下显示（避免重复） -->
      <MenuSidebar
        v-if="!isInPortalLayout"
        :is-collapsed="isSidebarCollapsed"
        :is-mobile="isMobile"
        :current-subagent-id="currentSubagentId"
        :available-subagents="availableSubagents"
        @collapse="isSidebarCollapsed = true"
      />

      <!-- Right Content Area -->
      <div class="flex-1 flex min-w-0 relative">
        <!-- Chat Area -->
        <div class="flex-1 flex flex-col min-w-0">
          <!-- Header Bar -->
          <AppHeader
            :title="pageTitle"
            :is-logged-in="effectiveIsLoggedIn"
            :user="effectiveUser"
            :available-subagents="availableSubagents"
            :current-subagent-id="currentSubagentId"
            :session-agent-label="sessionAgentLabel"
            @toggle-sidebar="handleToggleSidebar"
            @logout="handleLogout"
            @change-subagent="handleSubagentChange"
          >
            <!-- 宽屏模式开关：控制消息列/输入框显示宽度，属显示偏好故放头部（偏好存 localStorage） -->
            <template #header-actions>
              <button
                @click="toggleWideMode"
                class="w-9 h-9 rounded-lg flex items-center justify-center transition-colors"
                :class="wideMode
                  ? 'text-primary-600 bg-primary-50'
                  : 'text-gray-400 hover:text-primary-600 hover:bg-gray-100'"
                :title="wideMode ? $t('chat.header.wideModeOn') : $t('chat.header.wideModeOff')"
                :aria-pressed="wideMode"
              >
                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 15l-4-3 4-3M17 9l4 3-4 3M3 12h18" />
                </svg>
              </button>
            </template>
          </AppHeader>

          <p v-if="existingSessionLoading" role="status" class="px-4 py-3 text-muted">{{ $t('chat.session.loadingExisting') }}</p>
          <p v-if="existingSessionError" role="alert" class="px-4 py-3 text-danger-600">{{ existingSessionError }}</p>
          <!-- 会话原属数字员工已停止授权：显示原智能体名提示，历史保留、后续对话由主智能体接管 -->
          <div v-if="sessionAgentUnavailable" role="status"
            class="mx-4 mt-2 rounded-lg border border-warning-200 bg-warning-50 px-3 py-2 text-sm text-gray-700">
            {{ $t('chat.session.revokedAgentNotice', { name: sessionAgentUnavailable.name }) }}
          </div>

          <!-- Messages Area -->
          <div class="flex-1 overflow-hidden">
            <MessageList
              :messages="messages"
              :history="durableHistory"
              :follow-latest="!durableHistory?.older"
              @history="loadDurableHistory"
              :is-processing="isProcessing"
              :input-hint-state="inputHintState"
              :subagent-name="currentSubagentName"
              :greeting="emptyStateGreeting"
              @quick-prompt="handleQuickPrompt"
            />
          </div>

          <!-- Input Area -->
          <div class="flex-shrink-0 border-t border-gray-200 bg-white p-2 md:p-4 pb-[max(0.5rem,env(safe-area-inset-bottom))] shadow-sticky z-10">
            <DurableTaskStatus v-if="durableTask" :row="durableTask" :busy="durableTaskBusy"
              :resume-pending="resumePending === durableTask.runner_id" @control="controlDurableTask" />
            <div v-if="localRecovery" role="status" class="mb-3 rounded-lg border border-warning-200 bg-warning-50 p-3 text-sm text-gray-700">
              <p v-if="localRecovery.local_recovery_kind === 'dispatch_unconfirmed'">{{ $t('chat.recovery.dispatchUnconfirmed') }}</p>
              <p v-else-if="!localRecovery.local_verification?.resource_stopped">{{ $t('chat.recovery.needVerify') }}</p>
              <p v-if="localRecovery.local_recovery_kind !== 'dispatch_unconfirmed' && !localRecovery.local_verification?.resource_stopped" class="mt-1">{{ $t('chat.recovery.stopWarning') }}</p>
              <p v-if="localVerificationMessage" class="mt-1">{{ localVerificationMessage }}</p>
              <p v-if="localRecovery.cancel_requested && localRecovery.local_recovery" class="mt-1">{{ $t('chat.recovery.cancelRequested') }}</p>
              <div class="mt-2 flex flex-wrap gap-2">
                <BaseButton v-if="localRecoveryActions.includes('stop_and_continue')" size="sm" :disabled="localRecoveryBusy || ['queued','claimed','running'].includes(localRecovery.local_verification?.state || '')" @click="resolveLocalRecovery('stop_and_continue')">{{ $t('chat.recovery.stopAndContinue') }}</BaseButton>
                <BaseButton v-if="!localRecovery.local_verification?.resource_stopped && localRecoveryActions.includes('verify')" size="sm" :disabled="localRecoveryBusy || ['queued','claimed','running'].includes(localRecovery.local_verification?.state || '')" @click="resolveLocalRecovery('verify')">{{ $t('chat.recovery.verifyPage') }}</BaseButton>
                <BaseButton v-if="!localRecovery.local_verification?.resource_stopped && localRecoveryActions.includes('stop')" size="sm" intent="secondary" :disabled="localRecoveryBusy || ['queued','claimed','running'].includes(localRecovery.local_verification?.state || '')" @click="resolveLocalRecovery('stop')">{{ $t('chat.recovery.stopOld') }}</BaseButton>
                <BaseButton v-if="localRecovery.local_recovery && localRecoveryActions.includes('resume')" size="sm" :disabled="localRecoveryBusy || localRecovery.cancel_requested" @click="resolveLocalRecovery('resume')">{{ $t('chat.recovery.verifyAndContinue') }}</BaseButton>
                <BaseButton v-if="localRecovery.local_recovery && localRecoveryActions.includes('end')" size="sm" intent="secondary" :disabled="localRecoveryBusy" @click="resolveLocalRecovery('end')">{{ $t('chat.recovery.endWait') }}</BaseButton>
              </div>
            </div>
            <ChatInput
              ref="chatInputRef"
              @send="handleSend"
              @upload="handleUpload"
              @remove="handleRemoveFile"
              @stop="abortStreaming"
              @resume="resumeResumableTask"
              :disabled="isProcessing || existingSessionLoading || !!existingSessionError"
              :is-processing="isProcessing"
              :files="currentFiles"
              :can-stop="canStop"
              :can-resume="!!resumableTask"
              :upload-accept="currentUploadAccept"
              :toolbar-buttons="currentToolbarButtons"
              :quick-prompts="currentQuickPrompts"
              :session-id="currentSessionId"
            />
          </div>
        </div>

        <!-- Attachment Preview Panel -->
        <Transition name="slide">
          <div
            v-if="isPreviewOpen"
            class="absolute inset-y-0 right-0 z-50 w-full md:static md:w-auto md:z-auto"
          >
            <AttachmentPreviewPanel
              :attachment="previewAttachment"
              @close="closePreview"
            />
          </div>
        </Transition>
      </div>
    </main>

  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch, computed, inject } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import MessageList from './MessageList.vue'
import ChatInput from './ChatInput.vue'
import AppHeader from './AppHeader.vue'
import MenuSidebar from './MenuSidebar.vue'
import AttachmentPreviewPanel from './AttachmentPreviewPanel.vue'
import BaseButton from './ui/BaseButton.vue'
import DurableTaskStatus from './chat/DurableTaskStatus.vue'

import { useAgent } from '@/composables/useAgent'
import { getSession } from '@/api/session'
import { scheduledTaskSessionMark } from '@/api/scheduledTask'
import { getAuthHeader } from '@/api/auth'
import { sessionNavigationIntent } from '@/utils/chatSessionNavigation'
import { quickPromptsForSubagent } from '@/utils/quickPrompts'
import { agentBaseName, isLegacyWeixinMarketingAgent, localizedText } from '@/utils/agentName'
import { greetingForSubagent, DEFAULT_GREETING, type SubagentGreeting } from '@/utils/sessionGreetings'
import { getSubagentGreeting } from '@/api/subagent'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { useSession } from '@/composables/useSession'
import { useAttachmentPreview } from '@/composables/useAttachmentPreview'
import { useChatWideMode } from '@/composables/useChatWideMode'
import { useSubagentList } from '@/composables/useSubagentList'
import { useMobile } from '@/composables/useMobile'
import { useToast } from 'vue-toastification'
import { useI18n } from 'vue-i18n'
import type { AgentItem } from '@/api/saasPermissions'
import type { UploadedFile } from '@/api/agent'
const router = useRouter()
const toast = useToast()
const { isMobile } = useMobile()
const { t } = useI18n()

// 从 PortalLayout 注入侧边栏状态（租户前台模式），非租户路由下使用默认值
const sidebarCollapsed = inject<{ value: boolean }>('sidebarCollapsed', { value: typeof window !== 'undefined' && window.innerWidth < 768 })
const toggleSidebarFn = inject<() => void>('toggleSidebar', () => {})

const {
  messages,
  isProcessing,
  canStop,
  resumableTask,
  currentFiles,
  sendMessage,
  clearSession,
  switchSession,
  clearSessionCache,
  precacheNewSession,
  uploadAttachment,
  removeAttachment,
  cancelUpload,
  clearAttachments,
  abortStreaming,
  sessionId: agentSessionId,
  inputHintState,
  runnerFeedback,
  durableTask,
  durableTaskBusy,
  resumePending,
  durableHistory,
  loadDurableHistory,
  controlDurableTask,
  resumeResumableTask,
  localRecovery,
  localRecoveryBusy,
  localRecoveryActions,
  localVerificationMessage,
  resolveLocalRecovery
} = useAgent()

// Runner errors are already reduced to safe product messages by the owner.
// This is the single toast consumer; legacy SSE feedback keeps its old path.
watch(runnerFeedback, feedback => {
  if (feedback?.canPresent()) toast.error(feedback.message)
})

const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, init: initAuth, logout: doLogout } = useTenantAuth()
const { currentSessionId, sessions, createNewSession, loadSessions, loadLatestSession, selectSession, renameSession, clearSessionCache: clearSessionListCache } = useSession()
const { previewAttachment, isPreviewOpen, closePreview } = useAttachmentPreview()
const { wideMode, toggleWideMode } = useChatWideMode()

const route = useRoute()
const subagentName = computed<string | null>(() => {
  // 租户模式 /t/tenantId/chat/subagent
  if (route.name === 'tenant-chat-subagent') {
    return route.params.subagent as string
  }
  return null
})

// 从路由 query 参数中获取实例 ID
// 优先级：1. 路由参数 2. 当前会话的 instance_id 字段 3. 匹配可用的子智能体实例
const instanceId = computed<string | null>(() => {
  // 1. 优先从路由参数获取
  if (route.query.instance_id) {
    return route.query.instance_id as string
  }

  // 2. 从当前会话的 instance_id 字段获取
  if (currentSessionId.value) {
    const session = sessions.value.find(s => s.session_id === currentSessionId.value)
    if (session?.instance_id) {
      return session.instance_id
    }
  }

  // 3. 租户模式下，如果有 subagent，从可用实例中匹配
  if (isTenantMode.value && subagentName.value && availableSubagents.value.length > 0) {
    // 先尝试匹配 agent_id
    const matchedByAgent = availableSubagents.value.find(a => a.agent_id === subagentName.value)
    if (matchedByAgent?.instance_id) {
      return matchedByAgent.instance_id
    }
    // 再尝试匹配 subagent_type
    const matchedByType = availableSubagents.value.find(a => a.subagent_type === subagentName.value)
    if (matchedByType?.instance_id) {
      return matchedByType.instance_id
    }
  }

  return null
})

// 从路由 query 参数中获取预生成的会话 ID（从 Lobby 跳转时传入）
const pregeneratedSessionId = computed<string | null>(() => {
  return route.query._load_session ? null : (route.query._sid as string) || null
})

// Explicit existing-session navigation; _sid remains reserved for new-session sends.
const existingSessionLoading = ref(false)
const existingSessionError = ref('')
let existingSessionGeneration = 0
let existingSessionDisposed = false
function invalidateExistingSession(): void {
  existingSessionGeneration += 1
  existingSessionLoading.value = false
  existingSessionError.value = ''
}
async function loadExistingSession(): Promise<boolean> {
  const requested = route.query._load_session
  if (existingSessionDisposed) return true
  if (requested == null) { invalidateExistingSession(); return false }
  const generation = ++existingSessionGeneration
  const path = route.fullPath
  const userId = tenantAdmin.value?.user_id
  const scope = tenantId.value
  const auth = JSON.stringify(getAuthHeader())
  const isCurrent = () => !existingSessionDisposed && generation === existingSessionGeneration &&
    route.fullPath === path && tenantAdmin.value?.user_id === userId && tenantId.value === scope &&
    JSON.stringify(getAuthHeader()) === auth
  existingSessionLoading.value = true
  existingSessionError.value = ''
  try {
    if (typeof requested !== 'string' || !/^[a-zA-Z0-9_-]{1,160}$/.test(requested)) throw new Error(t('chat.session.errInvalidLink'))
    const session = await getSession(requested)
    if (!isCurrent()) return true
    // 旧聊天链接打开任务专属会话 → 路由任务视图，不出现聊天形态（设计 §6）。
    // 详情端点透出 metadata.scheduled_task（= task_id，Phase 5 二轮评审第 8 项）：
    // 一次请求、权威判定，不再调任务列表按 session_id 匹配。
    if (session?.scheduled_task) { redirectTaskView(session.scheduled_task); return true }
    if (!session || session.session_id !== requested || (session.tenant_id && session.tenant_id !== tenantId.value) ||
      (route.query.instance_id && session.instance_id !== route.query.instance_id)) throw new Error(t('chat.session.errTenantMismatch'))
    const sessionAgent = session.subagent_id || session.context_data?.subagent || 'main'
    if (sessionAgent !== (subagentName.value || 'main')) throw new Error(t('chat.session.errAgentMismatch'))
    const index = sessions.value.findIndex(item => item.session_id === requested)
    if (index === -1) sessions.value.unshift(session)
    else sessions.value[index] = session
    skipNextSwitch.value = currentSessionId.value !== requested
    selectSession(requested)
    await switchSession(requested)
  } catch (e) {
    if (isCurrent()) existingSessionError.value = e instanceof Error ? e.message : t('chat.session.errLoadFailed')
  } finally {
    if (isCurrent()) existingSessionLoading.value = false
  }
  return true
}

// 可用的数字员工列表（带缓存，避免重复请求）
const { availableSubagents, loadAvailableSubagents } = useSubagentList()

// 任务专属会话 → 任务视图重定向（旧聊天链接 / 会话切换入口兜底，设计 §6）
function redirectTaskView(taskId: string) {
  if (!tenantId.value) return
  invalidateExistingSession()
  router.replace(`/t/${tenantId.value}/tasks/${taskId}`)
}

// 获取租户ID（租户模式下从路径中提取）
const tenantId = computed(() => {
  if (isTenantMode.value) {
    const match = route.path.match(/^\/t\/([^\/]+)/)
    return match ? match[1] : null
  }
  return null
})

// 获取上次选择的数字员工ID
function getLastSelectedAgentId(): string | null {
  const storageKey = `last_selected_agent_${tenantId.value}`
  return localStorage.getItem(storageKey)
}

// 保存上次选择的数字员工ID
function saveLastSelectedAgentId(agentId: string) {
  const storageKey = `last_selected_agent_${tenantId.value}`
  localStorage.setItem(storageKey, agentId)
}

// 获取默认数字员工ID（上次选择的或第一个可用的）
function getDefaultAgentId(): string | null {
  const selectableAgents = availableSubagents.value.filter(agent => !isLegacyWeixinMarketingAgent(agent))
  // 1. 尝试获取上次选择的
  const lastSelected = getLastSelectedAgentId()
  if (lastSelected) {
    // 验证上次选择是否仍在可用列表中
    const isAvailable = selectableAgents.some(agent =>
      agent.agent_id === lastSelected || agent.instance_id === lastSelected
    )
    if (isAvailable) {
      return lastSelected
    }
  }

  // 2. 选择第一个可用的数字员工
  if (selectableAgents.length > 0) {
    const firstAgent = selectableAgents[0]
    return firstAgent.instance_id || firstAgent.agent_id
  }

  // 3. 没有可用数字员工，返回null（主智能体）
  return null
}

// 当前选中的数字员工ID（null 表示主智能体；实例ID 或子智能体类型）
const currentSubagentId = computed(() => {
  // 优先使用 instance_id 查询参数（租户模式下实例选择）
  if (isTenantMode.value && instanceId.value) {
    return instanceId.value
  }

  if (!subagentName.value) return undefined

  // 租户模式下，尝试查找匹配的实例
  if (isTenantMode.value && availableSubagents.value.length > 0) {
    // 首先尝试作为实例ID匹配
    const instance = availableSubagents.value.find(a => a.instance_id === subagentName.value)
    if (instance) {
      return instance.instance_id || instance.agent_id
    }
    // 然后尝试作为agent_id匹配（用于主智能体main）
    const agent = availableSubagents.value.find(a => a.agent_id === subagentName.value)
    if (agent) {
      return agent.instance_id || agent.agent_id
    }
  }

  return subagentName.value
})

// 当前 subagent 对象（用于读取 chat_toolbar/upload_accept 等声明式 UI 字段）
const currentSubagent = computed(() => {
  if (!subagentName.value) return null
  return availableSubagents.value.find(
    (a) => a.agent_id === subagentName.value || a.subagent_type === subagentName.value,
  ) || null
})

// 当前会话 subagent 的上传文件类型限定（Phase 5.1.3）
const currentUploadAccept = computed(() => currentSubagent.value?.upload_accept || null)

// 当前会话 subagent 的工具栏额外按钮 id 列表（Phase 5.1.3）
const currentToolbarButtons = computed(() => currentSubagent.value?.chat_toolbar || [])

// 当前会话 subagent 的类型（优先从实例解析，路由参数兜底）——快捷按钮映射键
const currentSubagentType = computed<string | null>(() => {
  if (currentSubagent.value?.subagent_type) return currentSubagent.value.subagent_type
  // 实例列表未加载/未命中时按路由参数兜底（租户路由 /t/:tid/chat/:sub）
  if (route.name === 'tenant-chat-subagent') {
    return subagentName.value
  }
  return null
})

// 子智能体快捷按钮（utils/quickPrompts.ts；无配置不渲染）
const currentQuickPrompts = computed(() => quickPromptsForSubagent(currentSubagentType.value))

// 当前数字员工显示名称（空态标题用；多语言映射按 locale 取值，缺回落原文）
const currentSubagentName = computed(() =>
  currentSubagent.value ? agentBaseName(currentSubagent.value) : null
)

// 会话感知：当前加载会话原属的数字员工已不在可用列表（被取消授权/下架）时，
// 头部显示原智能体名（后端从注册表透出 subagent_name，不依赖授权列表）并提示已停止授权。
// 替代旧的"第一个可用智能体"兜底——取消授权的历史会话曾被冒名显示为其他智能体。
// 可用列表未加载完成时不判定，避免首帧误报。
const sessionAgentUnavailable = computed(() => {
  if (!currentSessionId.value || availableSubagents.value.length === 0) return null
  const session = sessions.value.find(s => s.session_id === currentSessionId.value)
  const agentId = (session?.subagent_id ||
    (session?.context_data as Record<string, any>)?.subagent || '') as string
  if (!agentId || agentId === 'main') return null
  const available = availableSubagents.value.some(
    (a) => a.agent_id === agentId || a.subagent_type === agentId || a.instance_id === agentId,
  )
  if (available) return null
  const name = localizedText(
    (session as Record<string, any>)?.subagent_name,
    (session as Record<string, any>)?.subagent_name_i18n,
  ) || agentId
  return { id: agentId, name }
})
const sessionAgentLabel = computed(() => sessionAgentUnavailable.value?.name ?? null)

// 后端 LLM 生成的空态摘要（仅静态配置未命中时异步拉取，Redis 缓存 7 天）
const llmGreeting = ref<SubagentGreeting | null>(null)

// 租户实例的 greeting 覆盖（列表接口随条目下发，保存定制后 handleAgentChanged 会刷新列表）
const instanceGreeting = computed<SubagentGreeting | null>(() => {
  const cur = currentSubagent.value as any
  if (!cur) return null
  const summary = (cur.greeting_summary || '').trim()
  const prompts = Array.isArray(cur.greeting_prompts) ? cur.greeting_prompts : []
  if (!summary && prompts.length === 0) return null
  return {
    // DB 实例覆盖为租户配置的原文（不翻译）；summary 缺省回落默认摘要的 i18n key
    summary: summary || undefined,
    summaryKey: summary ? undefined : DEFAULT_GREETING.summaryKey,
    prompts: prompts.length > 0 ? prompts : DEFAULT_GREETING.prompts,
  }
})

// 会话空态摘要 + 快捷按钮：
// 1. 租户实例覆盖（定制页保存的简介/快捷按钮）最高优先
// 2. 静态配置（12 个内置智能体人工配置）次之，不发请求
// 3. 未配置的智能体先用 description + 通用按钮兜底渲染，同时异步请求后端 LLM 生成，成功后替换
const emptyStateGreeting = computed<SubagentGreeting>(() => {
  const instance = instanceGreeting.value
  if (instance) return instance
  const config = greetingForSubagent(currentSubagentType.value)
  if (config) return config
  if (llmGreeting.value) return llmGreeting.value
  // 兜底：智能体 description 为 DB 数据原文；无 description 时用默认摘要 i18n key
  const desc = currentSubagent.value?.description
  if (desc) return { summary: desc, prompts: DEFAULT_GREETING.prompts }
  return { summaryKey: DEFAULT_GREETING.summaryKey, prompts: DEFAULT_GREETING.prompts }
})

// 监听智能体类型：无实例覆盖且静态配置未命中时向后端请求空态摘要（用递增序号防止旧请求覆盖新智能体）
let greetingFetchSeq = 0
watch(currentSubagentType, async (type) => {
  const seq = ++greetingFetchSeq
  llmGreeting.value = null
  if (!type) return
  if (instanceGreeting.value) return  // 租户实例覆盖已随列表下发，不发请求
  if (greetingForSubagent(type)) return  // 静态配置命中不发请求
  try {
    const res = await getSubagentGreeting(type)
    if (seq !== greetingFetchSeq) return  // 已切换到其他智能体，丢弃过期响应
    if (res.success && res.data) {
      llmGreeting.value = { summary: res.data.summary, prompts: res.data.prompts }
    }
  } catch (e) {
    console.error('前端日志：获取数字员工空态摘要失败', e)
  }
}, { immediate: true })

// 判断是否为租户模式
const isTenantMode = computed(() => route.path.startsWith('/t/'))

// 判断是否在 PortalLayout 内（此时 MenuSidebar 由 PortalLayout 渲染）
const isInPortalLayout = computed(() => route.path.startsWith('/t/') || route.path.startsWith('/portal/'))

// 登录状态检查（租户模式）
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)

// 用户信息（租户模式）
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

// 侧边栏折叠状态（优先使用注入的状态，否则使用本地状态）
const localSidebarCollapsed = ref(typeof window !== 'undefined' && window.innerWidth < 768)
const isSidebarCollapsed = computed({
  get: () => sidebarCollapsed?.value ?? localSidebarCollapsed.value,
  set: (val: boolean) => {
    if (sidebarCollapsed) {
      sidebarCollapsed.value = val
    } else {
      localSidebarCollapsed.value = val
    }
  }
})
// 标志位：避免 selectSession + 手动 switchSession 与 watcher 重复执行
const skipNextSwitch = ref(false)

// 计算页面标题（标题中不显示数字员工名称，避免与右侧选择器重复）
const pageTitle = computed(() => {
  if (!currentSessionId.value) {
    return t('chat.session.defaultTitle')
  }
  const session = sessions.value.find(s => s.session_id === currentSessionId.value)
  // 只有当会话有自定义标题（非默认的"新会话"）时才显示"历史会话："前缀
  // （'新会话' 是 DB 默认标题数据值，比较不翻译；显示侧经 defaultTitle 映射）
  if (session?.title && session.title !== '新会话') {
    return t('chat.session.withTitle', { title: session.title })
  }
  return t('chat.session.defaultTitle')
})


// 检查并处理主智能体不可用的情况（ChatContainer 特有逻辑）
async function checkAndRedirectIfMainAgentUnavailable() {
  // 关键修复：如果 currentSessionId 已有值（用户点击了历史会话），不执行重定向
  // 优先加载用户选择的历史会话，而不是强制跳转到子智能体
  if (currentSessionId.value) {
    return
  }

  // 租户模式下，如果当前路由没有指定数字员工，确保有默认选择
  if (isTenantMode.value && !subagentName.value && availableSubagents.value.length > 0) {
    // 获取默认数字员工ID（上次选择的或第一个可用的）
    const defaultAgentId = getDefaultAgentId()

    // 如果默认数字员工存在且不是主智能体，重定向到该数字员工
    if (defaultAgentId && defaultAgentId !== 'main') {
      // 构建重定向路径
      const tenantMatch = route.path.match(/^\/t\/([^\/]+)/)
      if (tenantMatch) {
        const tenantId = tenantMatch[1]
        // 在 availableSubagents 中查找匹配的项
        const matchedAgent = availableSubagents.value.find((agent: AgentItem) =>
          agent.agent_id === defaultAgentId || agent.instance_id === defaultAgentId
        )
        if (matchedAgent) {
          const targetPath = `/t/${tenantId}/chat/${matchedAgent.agent_id}`
          // 使用 router.replace 避免添加历史记录
          await router.replace(targetPath)
        }
      }
    }
  }
}

// 处理数字员工选择变化
async function handleSubagentChange(agentId: string) {
  // 多会话后台流式：切换数字员工不再中断正在进行的会话，旧会话在后台继续生成
  // 在 availableSubagents 中查找匹配的项
  const matchedAgent = availableSubagents.value.find((agent: AgentItem) =>
    agent.instance_id === agentId || agent.agent_id === agentId
  )

  // 构建目标路由路径和查询参数
  let targetPath: string
  const query: Record<string, string> = {}
  const tenantMatch = route.path.match(/^\/t\/([^\/]+)/)

  if (tenantMatch) {
    // 租户模式
    const tenantId = tenantMatch[1]

    if (agentId === 'main') {
      targetPath = `/t/${tenantId}/chat`
    } else {
      // 如果有匹配的实例，使用其 agent_id 作为路由参数，instance_id 作为查询参数
      if (matchedAgent && matchedAgent.instance_id) {
        targetPath = `/t/${tenantId}/chat/${matchedAgent.agent_id}`
        query.instance_id = matchedAgent.instance_id
      } else {
        // 没有实例（可能是子智能体类型），直接使用 agentId 作为路由参数
        targetPath = `/t/${tenantId}/chat/${agentId}`
      }
    }
  } else {
    // 非租户路由不导航（组件仅在 /t/* 下挂载）
    return
  }

  // 导航到对应路由
  // 现有代码已经监听 subagentName 变化，会自动清空会话并创建新会话
  await router.push({ path: targetPath, query: Object.keys(query).length > 0 ? query : undefined })

  // 保存用户选择的数字员工ID
  saveLastSelectedAgentId(agentId)
}

// 模拟在线状态检测
onMounted(async () => {
  const navigation = sessionNavigationIntent.value
  // 初始化租户认证状态
  await initAuth()

  // 加载可用数字员工列表（带缓存，避免重复请求）
  await loadAvailableSubagents(isTenantMode.value)
  if (existingSessionDisposed || navigation !== sessionNavigationIntent.value) return

  // Notification links load an authorized existing session before default-agent redirects.
  if (await loadExistingSession()) return

  // 检查并处理主智能体不可用的情况
  await checkAndRedirectIfMainAgentUnavailable()

  // 加载会话列表
  await loadSessions()

    // 子智能体模式下不加载主智能体最近会话
    // 如果 currentSessionId 已经是 null 且 sessions 已经加载（说明用户已经在导航前点击了"新会话"），不要再覆盖它
    // 只有当 currentSessionId 为 null 时（直接打开页面/刷新页面），才需要加载最近会话
    // 如果 currentSessionId 已有值（从历史列表点击跳转过来），保留用户选中的会话
    if (!subagentName.value && currentSessionId.value === null) {
      const hasSession = await loadLatestSession()
      if (hasSession && currentSessionId.value) {
        agentSessionId.value = currentSessionId.value
      }
    } else if (currentSessionId.value) {
      // 从历史列表跳转过来（此时组件新挂载，watch(currentSessionId) 不会触发）
      // 同步 id 并显式加载该会话消息，避免挂载后无消息显示为空白"新会话"
      // 子智能体路由仅加载属于当前数字员工的会话，不属于则维持新会话行为
      const session = sessions.value.find(s => s.session_id === currentSessionId.value)
      const sessionSubagent = (session?.subagent_id ||
        (session?.context_data?.subagent as string | undefined)) || 'main'
      if (!subagentName.value || sessionSubagent === subagentName.value) {
        agentSessionId.value = currentSessionId.value
        await switchSession(currentSessionId.value)
      } else {
        selectSession(null)
        clearSession()
        clearAttachments()
      }
    }
})


onUnmounted(() => {
  existingSessionDisposed = true
  invalidateExistingSession()
  // 卸载时关闭附件预览框，避免模块级单例状态残留到重新挂载的对话界面
  closePreview()
})

/** 空态快捷按钮点击：把提示词填入输入框，用户补充细节后手动发送 */
const chatInputRef = ref<InstanceType<typeof ChatInput> | null>(null)
function handleQuickPrompt(message: string) {
  chatInputRef.value?.fillQuickPrompt(message)
}

const sending = ref(false)
async function handleSend(content: string, executionMode?: 'continuous') {
  if (sending.value) return
  if (existingSessionLoading.value || existingSessionError.value) return

  sending.value = true
  try {
    // 如果有预生成的会话ID，直接使用它
    let sid: string | null | undefined
    if (pregeneratedSessionId.value) {
      sid = pregeneratedSessionId.value
      // 确保 agent 使用这个 sessionId
      agentSessionId.value = sid
      precacheNewSession(sid)
    } else if (!currentSessionId.value) {
      // 如果没有当前会话，自动创建一个（默认标题"新会话"，发送消息后更新标题）
      const newSession = await createNewSession(undefined, subagentName.value)
      if (newSession) {
        // 新建会话本来就是空的，预先缓存空数组，避免切换时请求后端
        precacheNewSession(newSession.session_id)
        skipNextSwitch.value = true
        selectSession(newSession.session_id)
        agentSessionId.value = newSession.session_id
        // 手动等待 switchSession 完成，避免 watcher 异步覆盖后续 sendMessage 的消息
        await switchSession(newSession.session_id)
        sid = newSession.session_id
      }
    } else {
      sid = currentSessionId.value
    }

    if (!sid) {
      chatInputRef.value?.restoreDraft(content, executionMode === 'continuous')
      return
    }

    // 如果是当前会话的首条用户消息（标题还是默认的"新会话"），自动用前10个字更新标题
    // 注意：预生成的会话ID还没有对应的 DB 记录，所以跳过这一步
    if (!pregeneratedSessionId.value) {
      const session = sessions.value.find(s => s.session_id === sid)
      if (session && (!session.title || session.title === '新会话')) {
        const title = content.slice(0, 10).trim() || '新会话'
        await renameSession(sid, title)
      }
    }

    const disposition = await sendMessage(content, subagentName.value, sid, instanceId.value,
      undefined, undefined, executionMode)
    if (disposition?.restoreInput && disposition.canRestore() && currentSessionId.value === sid) {
      chatInputRef.value?.restoreDraft(content, executionMode === 'continuous')
    }
  } finally {
    sending.value = false
  }
}

async function handleUpload(file: File) {
  // 前端大小拦截，避免大文件全量上传后被后端拒绝（2026-11-13 通用上传上限 50MB -> 20MB）
  const MAX_UPLOAD_SIZE = 20 * 1024 * 1024
  if (file.size > MAX_UPLOAD_SIZE) {
    toast.error(t('chat.upload.fileTooLarge'))
    return
  }
  try {
    await uploadAttachment(file)
  } catch (error: any) {
    if (error?.name === 'AbortError') return
    console.error('前端日志：文件上传失败', error)
    const errorMsg = error?.message || error?.toString?.() || t('chat.upload.uploadFailed')
    console.error('前端日志：错误消息', errorMsg)
    toast.error(errorMsg)
  }
}

function handleRemoveFile(file: UploadedFile) {
  // 有 file_id 为已完成附件，按 id 移除；无 file_id 为上传中占位，走取消上传（中止请求）
  if (file.file_id) {
    removeAttachment(file.file_id)
  } else {
    cancelUpload(file)
  }
}

// 处理侧边栏切换
function handleToggleSidebar() {
  if (toggleSidebarFn) {
    toggleSidebarFn()
  } else {
    isSidebarCollapsed.value = !isSidebarCollapsed.value
  }
}

async function handleLogout() {
  await doLogout()
  // 登出时收起侧边栏，避免重新登录后菜单仍展开
  isSidebarCollapsed.value = true
  // 登出时清空所有缓存：会话列表、消息、附件等
  clearSessionCache()
  clearSession()
  clearAttachments()
  clearSessionListCache()
  messages.value = []
}

// 监听登录状态变化
watch(effectiveIsLoggedIn, async (loggedIn) => {
  if (loggedIn) {
    await loadSessions()
  }
})

watch(sessionNavigationIntent, invalidateExistingSession, { flush: 'sync' })
watch(() => [tenantAdmin.value, tenantId.value, tenantIsLoggedIn.value], invalidateExistingSession, { flush: 'sync' })
watch(() => route.fullPath, () => { void loadExistingSession() }, { flush: 'sync' })

// 监听当前会话变化，通过 switchSession 保存/恢复消息
watch(currentSessionId, async (newSessionId) => {
  // 会话切换/新建时关闭附件预览框（预览框内容属于旧会话，避免残留到新会话）
  closePreview()
  if (skipNextSwitch.value) {
    skipNextSwitch.value = false
    return
  }
  // 会话切换入口兜底：任务专属会话（metadata.scheduled_task）不进入聊天形态（设计 §6）
  const taskMark = newSessionId
    ? scheduledTaskSessionMark(sessions.value.find(item => item.session_id === newSessionId))
    : null
  if (taskMark) { redirectTaskView(taskMark); return }
  if (newSessionId) {
    await switchSession(newSessionId)
  } else {
    // 多会话后台流式：不能再 messages.value = []（那会通过 computed setter
    // 清空「上一个会话」的状态并毒化其 dbLoaded，切回时空白且不再从 DB 加载）。
    // 切到一个全新的空会话状态即可获得空白视图，旧会话状态在池中保持完好。
    clearSession()
  }
})

// 切换子智能体时，检查当前会话是否属于新的子智能体
// 不属于则清空（开始新会话）；属于或无新子智能体则保留（兼容从历史列表跳转）
watch(subagentName, () => {
  const newSubagent = subagentName.value || undefined
  const currentSession = currentSessionId.value
    ? sessions.value.find(s => s.session_id === currentSessionId.value)
    : null
  const sessionSubagent = (currentSession?.subagent_id ||
    (currentSession?.context_data?.subagent as string | undefined)) || undefined

  if (sessionSubagent !== newSubagent) {
    selectSession(null)
    clearSession()
    clearAttachments()
  }
})
</script>

<style scoped>
.slide-enter-active,
.slide-leave-active {
  transition: all 0.3s ease;
}
.slide-enter-from,
.slide-leave-to {
  transform: translateX(100%);
  opacity: 0;
}
</style>
