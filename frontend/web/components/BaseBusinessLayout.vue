<template>
  <div class="h-full bg-gray-50 flex flex-col">
    <!-- Header -->
    <AppHeader v-if="isSessionTaskPage" :title="route.name === 'tenant-weixin-session-tasks' ? $t('misc.businessLayout.sessionTasks') : $t('misc.businessLayout.sessionTaskDetail')" @toggle-sidebar="toggleSidebar"><template #menu-items="{ closeMenu }"><button @click="goBack(); closeMenu()">{{ $t('misc.businessLayout.backToChat') }}</button></template></AppHeader>
    <header v-else class="bg-white border-b border-gray-200 shadow-sm flex-shrink-0">
      <div class="w-full px-4 sm:px-6 lg:px-8">
        <div class="flex justify-between items-center py-4">
          <div class="flex items-center gap-3 min-w-0">
            <!-- 汉堡按钮（仅租户模式下显示，用于展开/收起左侧菜单栏） -->
            <button
              v-if="isTenantMode"
              @click="toggleSidebar"
              class="p-2 min-w-[44px] min-h-[44px] flex items-center justify-center text-gray-400 hover:text-gray-600 hover:bg-gray-100 rounded-lg transition-colors flex-shrink-0"
              :title="$t('menu.toggleSidebar')"
            >
              <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h7" />
              </svg>
            </button>
            <div class="min-w-0">
              <h1 class="text-lg font-semibold text-gray-900 truncate">
                {{ pageTitle }}
              </h1>
              <p v-if="currentSubagentName" class="text-sm text-gray-500 mt-1 truncate">
                {{ currentSubagentName }}
              </p>
            </div>
          </div>
          <div class="flex items-center gap-3 flex-shrink-0">
            <button
              @click="goBack"
              class="px-3 py-1.5 text-sm text-gray-600 hover:text-gray-900 hover:bg-gray-100 rounded-md transition-colors"
            >
              {{ $t('misc.businessLayout.backToChat') }}
            </button>
          </div>
        </div>
      </div>
    </header>

    <!-- Content -->
    <main class="flex-1 w-full px-4 sm:px-6 lg:px-8 py-6 overflow-hidden">
      <router-view class="h-full" />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { type SubagentListItem } from '@/api/subagent'
import { useSubagentList } from '@/composables/useSubagentList'
import AppHeader from '@/components/AppHeader.vue'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const isSessionTaskPage = computed(() => String(route.name || '').startsWith('tenant-weixin-session-task'))

// 从 PortalLayout 注入侧边栏切换方法（仅租户模式下可用）
const toggleSidebar = inject<() => void>('toggleSidebar', () => {})

// 判断是否为租户模式（路由以 /t/ 开头）
const isTenantMode = computed(() => route.path.startsWith('/t/'))

// 租户 ID 从路径提取
const tenantId = computed(() => {
  const match = route.path.match(/^\/t\/([^\/]+)/)
  return match ? match[1] : null
})

// 从路径第一段解析 subagent_id
const subagentId = computed(() => {
  const pathSegments = route.path.split('/').filter(p => p)
  // 租户模式下 pathSegments[0] = 't', pathSegments[1] = tenantId, pathSegments[2] = subagentId
  if (isTenantMode.value && pathSegments.length >= 3) {
    return pathSegments[2]
  }
  // 非租户模式下 pathSegments[0] = subagentId
  return pathSegments.length > 0 ? pathSegments[0] : null
})

// 复用全局缓存的数字员工列表，避免与 PortalLayout 重复请求
const { availableSubagents, loadAvailableSubagents } = useSubagentList()

// 当前子智能体名称
const currentSubagentName = computed(() => {
  if (!subagentId.value) return ''
  const subagent = availableSubagents.value.find((s: SubagentListItem) => s.agent_id === subagentId.value)
  return subagent?.name || ''
})

// 页面标题
const pageTitle = computed(() => {
  const matched = route.matched[route.matched.length - 1]
  return matched?.name?.toString() || t('misc.businessLayout.fallbackTitle')
})

// 返回对话页面
function goBack() {
  const queryParams: Record<string, string> = {}

  // 租户模式下，匹配对应的 instance_id
  if (isTenantMode.value && tenantId.value && subagentId.value) {
    const matchedInstance = availableSubagents.value.find(
      (s: any) => s.agent_id === subagentId.value || s.subagent_type === subagentId.value
    )
    if (matchedInstance?.instance_id) {
      queryParams.instance_id = matchedInstance.instance_id
    }
  }

  let path: string
  if (isTenantMode.value && tenantId.value) {
    path = subagentId.value
      ? `/t/${tenantId.value}/chat/${subagentId.value}`
      : `/t/${tenantId.value}/chat`
  } else {
    path = subagentId.value
      ? `/chat/${subagentId.value}`
      : '/'
  }

  router.push({ path, query: Object.keys(queryParams).length > 0 ? queryParams : undefined })
}

onMounted(() => {
  // 复用缓存：若 PortalLayout 已加载或正在加载，这里会直接跳过请求
  loadAvailableSubagents(isTenantMode.value)
})
</script>
