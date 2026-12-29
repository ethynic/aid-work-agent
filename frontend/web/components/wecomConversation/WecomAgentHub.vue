<template>
  <div class="h-screen flex flex-col bg-canvas">
    <!-- 企业微信Agent 工作区切换条（连接中心三入口合并后的唯一顶部导航） -->
    <div class="flex-shrink-0 min-h-10 py-1 bg-surface border-b border-default flex flex-wrap items-center px-3 sm:px-4 gap-1">
      <span class="text-sm font-medium text-default mr-3">{{ $t('wecom.hub.title') }}</span>
      <button
        v-for="tab in tabs"
        :key="tab.key"
        class="px-3 h-7 rounded-md text-sm transition-colors"
        :class="activeTab === tab.key
          ? 'bg-primary-50 text-primary-700 font-medium'
          : 'text-muted hover:bg-surface-hover'"
        :data-testid="`wecom-agent-tab-${tab.key}`"
        :aria-current="activeTab === tab.key ? 'page' : undefined"
        @click="switchTab(tab.key)"
      >{{ tab.label }}</button>
    </div>
    <!-- 配置换绑提示条（设计 §9.7）：换绑完成后重新挂载四个页签以刷新数据 -->
    <WecomDeviceRebind @done="reloadPages" />
    <!-- 工作区页面内嵌（embedded：根容器 h-full，页面各自 AppHeader 保留） -->
    <div class="flex-1 min-h-0 overflow-hidden">
      <KeepAlive>
        <component :is="currentComponent" :key="pageKey" embedded />
      </KeepAlive>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import WecomConversationCenter from './WecomConversationCenter.vue'
import WecomConversationDaily from './WecomConversationDaily.vue'
import WecomDeviceRebind from './WecomDeviceRebind.vue'
import WecomProxyTasks from './WecomProxyTasks.vue'
import WecomScheduledSends from './WecomScheduledSends.vue'

type AgentTab = 'conversations' | 'daily' | 'proxy' | 'scheduled'

const { t } = useI18n()

const tabs = computed<{ key: AgentTab; label: string }[]>(() => [
  { key: 'conversations', label: t('wecom.hub.tabs.conversations') },
  { key: 'daily', label: t('wecom.hub.tabs.daily') },
  { key: 'proxy', label: t('wecom.hub.tabs.proxy') },
  { key: 'scheduled', label: t('wecom.hub.tabs.scheduled') },
])

const components: Record<AgentTab, typeof WecomConversationCenter> = {
  conversations: WecomConversationCenter,
  daily: WecomConversationDaily,
  proxy: WecomProxyTasks,
  scheduled: WecomScheduledSends,
}

const route = useRoute()
const router = useRouter()

const activeTab = computed<AgentTab>(() => {
  const value = route.params.tab as AgentTab | undefined
  return value === 'daily' || value === 'proxy' || value === 'scheduled' ? value : 'conversations'
})

const currentComponent = computed(() => components[activeTab.value])

// pageKey 变化强制四个页签重新挂载（KeepAlive 下 key 变化即重建实例）
const pageKey = ref(0)
function reloadPages() {
  pageKey.value += 1
}

function switchTab(tab: AgentTab) {
  const tenantId = route.params.tenant_id
  if (tab === activeTab.value) return
  router.push({ name: 'tenant-wecom-agent', params: { ...(tenantId ? { tenant_id: tenantId } : {}), tab } })
}
</script>
