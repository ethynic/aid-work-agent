<template>
  <div class="flex h-full">
    <!-- 左侧：数字员工列表 -->
    <aside class="w-64 flex-shrink-0 border-r border-default bg-surface overflow-y-auto">
      <div class="p-3 border-b border-default">
        <div class="text-sm font-medium text-default">{{ $t('connections.api.agentsTitle') }}</div>
        <div class="text-xs text-muted mt-0.5">{{ $t('connections.api.agentsSubtitle') }}</div>
      </div>
      <ul v-if="!loadingAgents && supportedAgents.length > 0" class="py-1">
        <li
          v-for="agent in supportedAgents"
          :key="agent.agent_id"
          @click="selectAgent(agent)"
          :class="[
            'px-4 py-2.5 cursor-pointer text-sm transition-colors border-l-2',
            selectedAgentId === agent.agent_id
              ? 'bg-primary-50 text-primary-700 border-primary-500 font-medium'
              : 'text-gray-700 hover:bg-surface-hover border-transparent'
          ]"
        >
          {{ agent.name }}
        </li>
      </ul>
      <div v-else-if="loadingAgents" class="p-4 text-center text-xs text-muted">{{ $t('common.state.loading') }}</div>
      <div v-else class="p-4 text-center text-xs text-muted">{{ $t('connections.api.emptyAgents') }}</div>
    </aside>

    <!-- 右侧：配置文件管理 -->
    <section class="flex-1 overflow-y-auto p-6">
      <div v-if="!selectedAgentId" class="h-full flex items-center justify-center text-muted text-sm">
        {{ $t('connections.api.selectPrompt') }}
      </div>
      <div v-else class="max-w-2xl">
        <div class="flex items-center justify-between mb-2">
          <h3 class="text-lg font-semibold text-default">{{ $t('connections.api.apiConfigTitle') }}</h3>
          <span class="text-xs text-muted">{{ selectedAgentName }}</span>
        </div>
        <p class="text-xs text-muted mb-4">
          {{ $t('connections.api.uploadDesc', { name: selectedAgentName }) }}
        </p>

        <!-- 已配置状态 -->
        <div v-if="configFileStatus?.configured" class="mb-4 p-3 bg-success-50 border border-success-200 rounded-lg">
          <div class="flex items-center justify-between">
            <div>
              <div class="text-sm text-success-700 font-medium">{{ $t('connections.api.configured') }}</div>
              <div class="text-xs text-muted mt-0.5">
                {{ configFileStatus.filename }} · {{ ((configFileStatus.size ?? 0) / 1024).toFixed(1) }} KB
              </div>
            </div>
            <div class="flex gap-2">
              <button
                @click="handleDownload"
                class="text-xs px-3 py-1.5 bg-white border border-default rounded hover:border-primary-400 transition-colors"
              >{{ $t('common.button.download') }}</button>
              <button
                @click="handleDelete"
                :disabled="deletingConfig"
                class="text-xs px-3 py-1.5 bg-white border border-danger-300 text-danger-600 rounded hover:bg-danger-50 transition-colors disabled:opacity-50"
              >{{ $t('common.button.delete') }}</button>
            </div>
          </div>
        </div>
        <div v-else class="mb-4 p-3 bg-canvas border border-default rounded-lg">
          <div class="text-sm text-muted">{{ $t('connections.api.notConfigured') }}</div>
        </div>

        <!-- 上传区域 -->
        <div
          class="border-2 border-dashed border-default rounded-lg p-4 text-center hover:border-primary-400 transition-colors cursor-pointer relative"
          @click="triggerFileInput"
          @dragover.prevent
          @drop.prevent="handleFileDrop"
        >
          <input ref="fileInputRef" type="file" accept=".md" class="hidden" @change="handleFileSelect" />
          <div class="text-sm text-muted">{{ $t('connections.api.dropHint') }}</div>
          <div class="text-xs text-muted mt-1">{{ selectedAgentName ? `${selectedAgentName}.md` : $t('connections.api.configFileFallback') }}</div>
        </div>

        <div v-if="uploading" class="mt-2 text-xs text-muted">{{ $t('connections.api.uploading') }}</div>
        <div v-if="error" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ error }}</div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import {
  getMyAllowedAgents,
  getConfigFileStatus,
  uploadConfigFile,
  downloadConfigFile,
  deleteConfigFile,
  type AgentItem,
  type ConfigFileStatus,
} from '@/api/saasPermissions'

const route = useRoute()
const toast = useToast()
const { t } = useI18n()

const tenantId = computed(() => route.params.tenant_id as string)

const loadingAgents = ref(false)
const availableAgents = ref<AgentItem[]>([])
// API 配置面向所有数字员工开放（上传由管理员操作，无需按数字员工过滤）
const supportedAgents = computed(() => availableAgents.value)

const selectedAgentId = ref<string>('')
const selectedAgentName = ref<string>('')
const configFileStatus = ref<ConfigFileStatus | null>(null)
const uploading = ref(false)
const error = ref('')
const fileInputRef = ref<HTMLInputElement | null>(null)

onMounted(async () => {
  loadingAgents.value = true
  try {
    const res = await getMyAllowedAgents()
    if (res.success && res.data) {
      availableAgents.value = res.data
      if (supportedAgents.value.length > 0) {
        selectAgent(supportedAgents.value[0])
      }
    }
  } catch (e) {
    console.error('加载可用数字员工失败:', e)
  } finally {
    loadingAgents.value = false
  }
})

async function selectAgent(agent: AgentItem) {
  selectedAgentId.value = agent.agent_id
  selectedAgentName.value = agent.name
  error.value = ''
  configFileStatus.value = null
  try {
    configFileStatus.value = await getConfigFileStatus(tenantId.value, agent.agent_id)
  } catch (e) {
    console.error('获取配置文件状态失败:', e)
  }
}

function triggerFileInput() {
  fileInputRef.value?.click()
}

function handleFileSelect(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) doUpload(file)
  input.value = ''
}

function handleFileDrop(event: DragEvent) {
  const file = event.dataTransfer?.files?.[0]
  if (file) doUpload(file)
}

async function doUpload(file: File) {
  if (!file.name.endsWith('.md')) {
    error.value = t('connections.api.onlyMd') as string
    return
  }
  uploading.value = true
  error.value = ''
  try {
    const res = await uploadConfigFile(tenantId.value, selectedAgentId.value, file)
    if (res.success) {
      toast.success(t('connections.api.uploadSuccess') as string)
      configFileStatus.value = await getConfigFileStatus(tenantId.value, selectedAgentId.value)
    }
  } catch (e: any) {
    error.value = e.message || t('connections.api.uploadFailed') as string
  } finally {
    uploading.value = false
  }
}

async function handleDownload() {
  try {
    await downloadConfigFile(tenantId.value, selectedAgentId.value)
  } catch (e: any) {
    toast.error(e.message || t('connections.api.downloadFailed') as string)
  }
}

const deletingConfig = ref(false)
async function handleDelete() {
  if (deletingConfig.value) return
  if (!confirm(t('connections.api.deleteConfirm') as string)) return
  deletingConfig.value = true
  try {
    const res = await deleteConfigFile(tenantId.value, selectedAgentId.value)
    if (res.success) {
      toast.success(t('connections.api.deleteSuccess') as string)
      configFileStatus.value = null
    }
  } catch (e: any) {
    toast.error(e.message || t('connections.api.deleteFailed') as string)
  } finally {
    deletingConfig.value = false
  }
}
</script>
