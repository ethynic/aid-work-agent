<template>
  <div class="h-screen flex flex-col bg-canvas">
    <AppHeader
      :title="$t('misc.builtinAgents.title')"
      @toggle-sidebar="handleToggleSidebar"
    />

    <div class="flex-1 flex overflow-hidden">
      <!-- 左侧列表 -->
      <div class="w-64 border-r border-default bg-surface flex flex-col flex-shrink-0">
        <div class="p-4 border-b border-default">
          <h2 class="text-sm font-medium text-muted">{{ $t('misc.builtinAgents.title') }}</h2>
          <p class="text-xs text-muted mt-1">{{ $t('misc.builtinAgents.count', { n: builtinList.length }) }}</p>
        </div>
        <div class="flex-1 overflow-y-auto">
          <div
            v-for="agent in builtinList"
            :key="agent.agent_id"
            :class="[
              'p-3 cursor-pointer border-l-2 transition-colors',
              selectedAgent?.agent_id === agent.agent_id
                ? 'border-primary-600 bg-primary-50'
                : 'border-transparent hover:bg-surface-hover'
            ]"
            @click="selectAgent(agent)"
          >
            <div class="text-sm text-default font-medium truncate">
              {{ agent.name }} <span class="text-xs text-muted font-normal ml-1">{{ agent.agent_id }}</span>
            </div>
            <div class="text-xs text-muted mt-1 line-clamp-2">{{ agent.description || $t('misc.builtinAgents.noDescription') }}</div>
          </div>
          <div v-if="builtinList.length === 0" class="text-xs text-muted text-center py-4">{{ $t('misc.builtinAgents.empty') }}</div>
        </div>
      </div>

      <!-- 右侧详情 -->
      <div class="flex-1 overflow-y-auto bg-surface">
        <template v-if="selectedAgent && detail">
          <div class="p-6">
            <div class="mb-6">
              <div class="flex items-center gap-3">
                <h1 class="text-lg font-semibold text-default">{{ detail.name }}</h1>
                <BaseButton size="sm" @click="customizeAgent(detail)">{{ $t('misc.builtinAgents.customize') }}</BaseButton>
              </div>
              <p class="text-sm text-muted mt-1">{{ detail.description || $t('misc.builtinAgents.noDescription') }}</p>
              <span class="inline-block mt-2 px-2 py-0.5 text-xs rounded-full bg-info-100 text-info-700">{{ $t('misc.builtinAgents.builtinBadge') }}</span>
            </div>

            <!-- 基本信息 -->
            <div class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.basicInfo') }}</h3>
              <div class="grid grid-cols-2 gap-4">
                <div>
                  <div class="text-sm text-muted mb-1">{{ $t('misc.builtinAgents.agentId') }}</div>
                  <div class="text-sm text-default font-mono">{{ detail.agent_id }}</div>
                </div>
                <div v-if="detail.version">
                  <div class="text-sm text-muted mb-1">{{ $t('misc.builtinAgents.version') }}</div>
                  <div class="text-sm text-default">{{ detail.version }}</div>
                </div>
              </div>
            </div>

            <!-- 工具配置 -->
            <div v-if="detail.tools" class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.toolsTitle') }}</h3>
              <div v-if="detail.tools.inherit" class="text-sm text-default">{{ $t('misc.builtinAgents.inheritAllTools') }}</div>
              <div v-else-if="detail.tools.list?.length" class="flex flex-wrap gap-2">
                <BaseBadge v-for="tool in detail.tools.list" :key="tool" intent="warning">{{ tool }}</BaseBadge>
              </div>
              <span v-else class="text-sm text-muted">{{ $t('misc.builtinAgents.emptyList') }}</span>
            </div>

            <!-- 可用技能 -->
            <div v-if="detail.skills" class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.skillsTitle') }}</h3>
              <div v-if="detail.skills.allowed?.length" class="flex flex-wrap gap-2">
                <BaseBadge v-for="skill in detail.skills.allowed" :key="skill" intent="primary">{{ skill }}</BaseBadge>
              </div>
              <span v-else class="text-sm text-muted">{{ $t('misc.builtinAgents.emptyList') }}</span>
            </div>

            <!-- 回复风格 -->
            <div class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.replyStyleTitle') }}</h3>
              <span class="text-sm text-default">{{ detail.reply_style || $t('misc.builtinAgents.replyStyleDefault') }}</span>
            </div>

            <!-- LLM 配置 -->
            <div v-if="detail.llm_provider || detail.llm_model_codes || detail.enable_thinking === false" class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.llmTitle') }}</h3>
              <div class="grid grid-cols-2 gap-4">
                <div>
                  <div class="text-sm text-muted mb-1">Provider</div>
                  <div class="text-sm text-default">{{ detail.llm_provider || $t('misc.builtinAgents.globalDefault') }}</div>
                </div>
                <div v-if="detail.enable_thinking !== undefined && detail.enable_thinking !== null">
                  <div class="text-sm text-muted mb-1">{{ $t('misc.builtinAgents.thinkingMode') }}</div>
                  <div class="text-sm text-default">{{ detail.enable_thinking ? $t('misc.builtinAgents.thinkingOn') : $t('misc.builtinAgents.thinkingOff') }}</div>
                </div>
                <div v-for="(code, provider) in detail.llm_model_codes || {}" :key="provider">
                  <div class="text-sm text-muted mb-1">{{ provider }} model</div>
                  <div class="text-sm text-default font-mono">{{ code }}</div>
                </div>
              </div>
            </div>

            <!-- Recap 轮后任务 -->
            <div class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.recapTitle') }}</h3>
              <div v-if="detail.recap?.tasks?.length" class="space-y-1">
                <div v-for="(task, i) in detail.recap.tasks" :key="i" class="text-sm text-default">
                  {{ $t('misc.builtinAgents.recapTaskWhen', { name: task.name, when: task.when }) }}
                  <span v-if="task.enabled === false" class="text-muted">{{ $t('misc.builtinAgents.recapDisabled') }}</span>
                </div>
              </div>
              <span v-else class="text-sm text-muted">{{ $t('misc.builtinAgents.noneList') }}</span>
            </div>

            <!-- 业务页面 -->
            <div class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.businessPagesTitle') }}</h3>
              <div v-if="detail.business_pages?.length" class="space-y-1">
                <div v-for="page in detail.business_pages" :key="page.id" class="text-sm text-default">
                  {{ page.title }}
                  <span class="text-muted font-mono text-xs">{{ page.route }}</span>
                </div>
              </div>
              <span v-else class="text-sm text-muted">{{ $t('misc.builtinAgents.noneList') }}</span>
            </div>

            <!-- 聊天工具栏按钮 -->
            <div class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.chatToolbarTitle') }}</h3>
              <div v-if="detail.chat_toolbar?.length" class="flex flex-wrap gap-2">
                <BaseBadge v-for="btn in detail.chat_toolbar" :key="btn" intent="warning">{{ btn }}</BaseBadge>
              </div>
              <span v-else class="text-sm text-muted">{{ $t('misc.builtinAgents.noneList') }}</span>
            </div>

            <!-- 上传文件类型限定 -->
            <div class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.uploadAcceptTitle') }}</h3>
              <span v-if="detail.upload_accept" class="text-sm text-default font-mono">{{ detail.upload_accept }}</span>
              <span v-else class="text-sm text-muted">{{ $t('misc.builtinAgents.globalDefault') }}</span>
            </div>

            <!-- 系统提示词 -->
            <div v-if="detail.system_prompt" class="mb-6">
              <h3 class="text-sm font-medium text-default mb-3">{{ $t('misc.builtinAgents.systemPromptTitle') }}</h3>
              <pre class="bg-gray-50 rounded-lg p-4 text-xs text-default whitespace-pre-wrap overflow-auto max-h-96" v-html="renderedMarkdown"></pre>
            </div>
          </div>
        </template>

        <div v-else class="flex items-center justify-center h-full">
          <div class="text-center">
            <div class="text-4xl mb-4">🤖</div>
            <div class="text-sm text-muted">{{ $t('misc.builtinAgents.selectHint') }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { marked } from 'marked'
import AppHeader from './AppHeader.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import {
  listSubagents,
  getSubagentDetail,
  type SubagentListItem,
  type SubagentDetail,
} from '../api/adminSubagent'

const builtinList = computed(() =>
  allList.value
    .filter(i => i.type === 'builtin')
    .sort((a, b) => (a.name || '').localeCompare(b.name || ''))
)

const renderedMarkdown = computed(() => {
  if (!detail.value?.system_prompt) return ''
  return marked(detail.value.system_prompt, { breaks: true })
})

const allList = ref<SubagentListItem[]>([])
const selectedAgent = ref<SubagentListItem | null>(null)
const detail = ref<SubagentDetail | null>(null)
const loading = ref(false)

const router = useRouter()

// 复制为自定义数字员工：详情存 sessionStorage，跳转到自定义数字员工页消费
function customizeAgent(item: SubagentDetail) {
  const suggestedId = `${item.agent_id}_custom`
  sessionStorage.setItem(
    `builtin_prefill_${suggestedId}`,
    JSON.stringify({ ...item, suggested_agent_id: suggestedId })
  )
  router.push({ path: '/portal/agent-definitions', query: { from_builtin: suggestedId } })
}

const handleToggleSidebar = () => {
  // PortalLayout 提供，可选
}

async function loadList() {
  try {
    const res = await listSubagents()
    if (res.success) {
      allList.value = res.data || []
    }
  } catch (e: any) {
    console.error('加载列表失败', e)
  }
}

async function selectAgent(item: SubagentListItem) {
  selectedAgent.value = item
  loading.value = true
  try {
    const res = await getSubagentDetail(item.agent_id)
    if (res.success && res.data) {
      detail.value = res.data
    }
  } catch (e: any) {
    console.error('加载详情失败', e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadList()
})
</script>
