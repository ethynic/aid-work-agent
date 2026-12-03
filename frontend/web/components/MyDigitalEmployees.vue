<template>
  <div class="h-screen flex flex-col bg-canvas">
    <!-- 顶部标题栏：复用 AppHeader 组件（页面布局规范要求） -->
    <AppHeader
      :title="$t('menu.myAgents')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <!-- 内容区 -->
    <div class="flex-1 overflow-y-auto p-6">
      <!-- 管理员工具栏：API配置 入口（仅管理员可见，加载/空状态下也可用） -->
      <div v-if="isTenantAdmin" class="flex justify-end mb-4">
        <button
          class="h-9 px-4 rounded-lg text-sm font-medium border border-default text-muted hover:border-primary-300 hover:text-primary-600 transition-colors"
          @click="handleGoConnections"
        >
          {{ $t('misc.myAgents.apiConfig') }}
        </button>
      </div>

      <!-- 加载态 -->
      <div v-if="loading" class="flex justify-center py-20">
        <div class="animate-spin rounded-full h-8 w-8 border-2 border-primary-600 border-t-transparent"></div>
      </div>

      <!-- 空状态 -->
      <div
        v-else-if="agents.length === 0"
        class="flex flex-col items-center justify-center py-20 text-muted"
      >
        <svg
          class="w-16 h-16 mb-4 text-gray-300"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
          stroke-width="1.6"
          stroke-linecap="round"
          stroke-linejoin="round"
        >
          <path d="M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z" />
        </svg>
        <p class="text-base">{{ loadError || $t('misc.myAgents.empty') }}</p>
        <p class="text-sm mt-1">{{ loadError ? $t('misc.myAgents.retryHint') : $t('misc.myAgents.contactAdmin') }}</p>
      </div>

      <!-- 卡片网格 -->
      <div v-else>
        <div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
        <div
          v-for="agent in agents"
          :key="agent.agent_id"
          class="group bg-surface rounded-xl border border-default p-5 cursor-pointer hover:border-primary-300 hover:shadow-md transition-all flex flex-col"
          @click="handleUseAgent(agent)"
        >
          <!-- 图标 + 名称 -->
          <div class="flex items-center gap-3 mb-3">
            <div class="w-10 h-10 rounded-lg bg-gray-50 flex items-center justify-center text-gray-600 group-hover:bg-primary-50 group-hover:text-primary-600 transition-colors">
              <AgentIcon :agent-id="agent.agent_id" class="w-6 h-6" />
            </div>
            <div class="flex-1 min-w-0">
              <div class="flex items-center gap-1.5 min-w-0">
                <h3 class="text-base font-semibold text-default truncate">
                  {{ getDisplayName(agent) }}
                </h3>
                <span
                  v-if="agent.type === 'tenant_instance'"
                  class="flex-shrink-0 px-1.5 py-0.5 rounded text-[10px] font-medium bg-primary-50 text-primary-600"
                  :title="$t('misc.myAgents.copyBadgeTip')"
                >{{ $t('misc.myAgents.copyBadge') }}</span>
              </div>
              <div class="text-xs text-muted truncate">{{ agent.agent_id }}</div>
            </div>
          </div>

          <!-- 描述（JS 截断 30 字 + CSS line-clamp-2 双保险；定制弹框已去掉简介描述，优先用能力摘要覆盖） -->
          <p class="text-sm text-muted line-clamp-2 break-words flex-1 mb-4">
            {{ truncateDescription(getDisplayDescription(agent)) }}
          </p>

          <!-- 操作按钮：管理员显示「立即使用 + 定制」双按钮，普通用户仅「立即使用」 -->
          <div class="flex gap-2">
            <button
              class="flex-1 h-9 rounded-lg bg-primary-600 text-white text-sm font-medium hover:bg-primary-700 transition-colors"
              @click.stop="handleUseAgent(agent)"
            >
              {{ $t('misc.myAgents.useNow') }}
            </button>
            <button
              v-if="isTenantAdmin"
              class="flex-1 h-9 rounded-lg border border-default text-sm font-medium text-muted hover:border-primary-300 hover:text-primary-600 transition-colors"
              :title="$t('misc.myAgents.customizeTip')"
              @click.stop="handleCustomize(agent)"
            >
              {{ $t('misc.myAgents.customize') }}
            </button>
            <button
              v-if="isTenantAdmin && agent.type === 'tenant_instance'"
              class="h-9 px-3 flex-shrink-0 rounded-lg border border-danger-200 text-sm font-medium text-danger-600 hover:bg-danger-50 transition-colors disabled:opacity-50"
              :title="$t('misc.myAgents.deleteCopyTip')"
              :disabled="deletingCopy"
              @click.stop="handleDeleteCopy(agent)"
            >
              {{ $t('common.button.delete') }}
            </button>
          </div>
        </div>
        </div>
      </div>
    </div>

    <!-- 定制弹框（重命名/扩展提示词/模板文件/知识栏目/简介快捷按钮/复制副本） -->
    <TenantAgentCustomizeDialog
      v-model="showCustomize"
      :tenant-id="String(route.params.tenant_id || '')"
      :agent-id="customizeAgent?.agent_id || ''"
      :agent-name="customizeAgent ? getDisplayName(customizeAgent) : ''"
      :is-copy-instance="customizeAgent?.type === 'tenant_instance'"
      @changed="handleAgentChanged"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import AppHeader from '@/components/AppHeader.vue'
import AgentIcon from '@/components/ui/AgentIcon.vue'
import TenantAgentCustomizeDialog from '@/components/TenantAgentCustomizeDialog.vue'
import { listSubagents, type SubagentListItem } from '@/api/subagent'
import { agentDisplayName, localizedText } from '@/utils/agentName'
import { deleteTenantAgentInstance } from '@/api/tenantAgentInstances'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { useSubagentList } from '@/composables/useSubagentList'

const router = useRouter()
const route = useRoute()
const { t } = useI18n()

const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
// 新会话页/菜单栏共用的模块级列表缓存，定制变更后必须强制刷新
const { loadAvailableSubagents } = useSubagentList()

// 管理员（租户管理员 / 平台管理员）可见定制提示词与 API配置 入口
const isTenantAdmin = computed(() =>
  tenantAdmin.value?.role === 'tenant_admin' || tenantAdmin.value?.role === 'platform_admin'
)

// 是否为租户模式（路径以 /t/ 开头）
const isTenantMode = computed(() => route.path.startsWith('/t/'))

// 统一的登录状态检查（租户认证）
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)

// 统一的用户信息
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

const agents = ref<SubagentListItem[]>([])
const loading = ref(true)

// 从 PortalLayout 注入侧边栏控制函数（与 TenantSettings.vue / AllSessions.vue 一致）
// 注：默认值 () => {} 用于未提供注入时避免 undefined 调用
const toggleSidebarFn = inject<() => void>('toggleSidebar', () => {})

function handleToggleSidebar() {
  toggleSidebarFn()
}

async function handleLogout() {
  await tenantLogout()
  const tid = route.params.tenant_id
  router.push(`/t/${tid}/login`)
}

// 截断描述为 30 字 + "..."
function truncateDescription(desc: string | undefined): string {
  if (!desc) return t('misc.myAgents.noDescription')
  return desc.length > 30 ? desc.slice(0, 30) + '...' : desc
}

// 显示名：多语言映射（后端已收口 fallback 链）按 locale 取值，
// 兜底 display_name / instance_name / name（zh-CN 原文）
function getDisplayName(agent: SubagentListItem): string {
  return agentDisplayName(agent)
}

// 描述：租户空态摘要（单语言内容）优先原样展示；否则走简介多语言映射
// （后端已合并平台译名；不得把 greeting_summary 喂给映射，会被平台译名遮蔽）
function getDisplayDescription(agent: SubagentListItem): string {
  if (agent.greeting_summary) return agent.greeting_summary
  return localizedText(agent.description, agent.description_i18n)
}

// 排序：直用实例在前（保持接口原有顺序），副本实例按创建时间升序
function sortAgents(list: SubagentListItem[]): SubagentListItem[] {
  const direct = list.filter(a => a.type !== 'tenant_instance')
  const copies = list
    .filter(a => a.type === 'tenant_instance')
    .sort((a, b) => {
      const ta = a.created_at ? new Date(a.created_at).getTime() : 0
      const tb = b.created_at ? new Date(b.created_at).getTime() : 0
      return ta - tb
    })
  return [...direct, ...copies]
}

// 加载数字员工列表，过滤 main CEO 智能体
const loadError = ref('')

async function loadAgents() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await listSubagents()
    const list = res.data || []
    // 过滤掉 main（CEO 智能体不展示给用户）
    agents.value = sortAgents(list.filter(a => a.agent_id !== 'main'))
    // 接口拒绝（如租户身份确认失败）时展示错误而非静默空列表
    if (!res.success) {
      loadError.value = res.error || t('misc.myAgents.loadFailed')
    }
  } catch (e: any) {
    console.error('加载数字员工列表失败:', e)
    loadError.value = e?.message || t('misc.myAgents.loadFailed')
    agents.value = []
  } finally {
    loading.value = false
  }
}

// 定制保存/复制/删除成功后：强制刷新共享列表，再刷新本页列表
async function handleAgentChanged() {
  await loadAvailableSubagents(true, true)
  await loadAgents()
}

// 跳转到与该数字员工对话
function handleUseAgent(agent: SubagentListItem) {
  const tid = route.params.tenant_id
  if (isTenantMode.value && tid) {
    router.push(`/t/${tid}/chat/${agent.agent_id}`)
  } else {
    router.push(`/chat/${agent.agent_id}`)
  }
}

// 打开定制弹框
const showCustomize = ref(false)
const customizeAgent = ref<SubagentListItem | null>(null)

function handleCustomize(agent: SubagentListItem) {
  customizeAgent.value = agent
  showCustomize.value = true
}

// 删除副本实例：被渠道配置占用时后端拒绝，前端提示需先解除渠道绑定
// 防重复提交：进行中禁止重复触发
const deletingCopy = ref(false)

async function handleDeleteCopy(agent: SubagentListItem) {
  if (deletingCopy.value) return
  if (!confirm(t('misc.myAgents.deleteCopyConfirm'))) return
  deletingCopy.value = true
  try {
    await deleteTenantAgentInstance(agent.agent_id)
    await handleAgentChanged()
  } catch (e: any) {
    console.error('删除副本失败:', e)
    alert(e?.message || t('misc.myAgents.deleteFailed'))
  } finally {
    deletingCopy.value = false
  }
}

// 跳转到 API配置（连接中心）
function handleGoConnections() {
  const tid = route.params.tenant_id
  if (tid) {
    router.push(`/t/${tid}/connections`)
  }
}

onMounted(() => loadAgents())
</script>
