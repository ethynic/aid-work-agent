<template>
  <section class="console-card" aria-labelledby="plugin-center-title">
    <div class="console-card-content console-catalog-head">
      <h2 id="plugin-center-title">插件中心</h2>
      <button v-if="state" type="button" class="console-button" :disabled="state.busy" @click="$emit('check')">
        {{ state.busy ? '处理中…' : '刷新插件中心' }}
      </button>
    </div>
    <p v-if="error || state?.message" class="console-empty" role="status">{{ error || state?.message }}</p>
    <p v-else-if="!state" class="console-empty">当前安装包未提供在线插件中心。</p>
    <p v-else-if="!state.available && !state.busy" class="console-empty">刷新后可查看当前设备可用的插件。</p>
    <p v-else-if="state.available && !state.catalog.length && !state.busy" class="console-empty">当前没有可用的在线插件。</p>
    <ul v-if="state?.catalog.length" class="console-plugin-rows">
      <li v-for="{ item, local, presentation } in catalogRows" :key="item.id" class="console-plugin-row">
        <div class="console-plugin-info"><span class="console-plugin-icon" aria-hidden="true">{{ presentation.icon }}</span><div>
          <h3>{{ presentation.name }}</h3>
          <p v-if="presentation.description" class="console-muted">{{ presentation.description }}</p>
          <p v-if="state.plugin?.id === item.id && state.plugin.version === item.version" class="console-muted" role="status">{{ pluginStatus[state.plugin.status] }}<template v-if="state.plugin.status === 'downloading'"> {{ state.plugin.percent ?? 0 }}%</template></p>
        </div></div>
        <div class="console-plugin-state"><span class="console-pill" :data-tone="installedTone(local)">{{ installedLabel(item, local) }}</span><small class="console-mono console-muted">可用 {{ item.version }}<template v-if="item.installedVersion"> · 本机 {{ item.installedVersion }}</template></small></div>
        <div class="console-cluster console-plugin-actions"><button v-if="item.action !== 'installed'" type="button" class="console-button console-button-primary" :disabled="state.busy" @click="candidate = item">{{ item.action === 'install' ? '安装' : '升级' }}</button><span v-else class="console-muted">已安装</span></div>
      </li>
    </ul>
    <RuntimeDialog v-if="candidate" :title="`${candidate.action === 'install' ? '安装' : '升级'} ${resolvePluginPresentation(candidate.id, localPlugin(candidate.id)?.display_name).name}`" title-id="runtime-catalog-confirm-title" @dismiss="candidate = null">
      <p class="console-muted">{{ candidate.installedVersion ? `本机 ${candidate.installedVersion} → 目标 ${candidate.version}。升级会保留当前启用状态。` : `版本 ${candidate.version}。就绪情况以本机检查结果为准。` }}</p>
      <div class="console-dialog-actions"><button type="button" class="console-button" autofocus @click="candidate = null">取消</button><button type="button" class="console-button console-button-primary" :disabled="state?.busy" @click="confirm">确认{{ candidate.action === 'install' ? '安装' : '升级' }}</button></div>
    </RuntimeDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import RuntimeDialog from './RuntimeDialog.vue'
import { resolvePluginPresentation } from './pluginPresentation'
import type { RuntimeCatalogEntry, RuntimeReleaseView } from './releaseContracts'
import type { PluginSummary } from './contracts'

const props = defineProps<{ state?: RuntimeReleaseView; error?: string; localPlugins?: PluginSummary[] }>()
const emit = defineEmits<{ check: []; install: [value: { id: string; version: string }] }>()
const candidate = ref<RuntimeCatalogEntry | null>(null)
const pluginStatus = { downloading: '正在下载并校验', waiting: '等待任务结束或安装结果', installing: '正在安装', installed: '安装完成' }

function localPlugin(id: string) { return props.localPlugins?.find(plugin => plugin.plugin_id === id) }
const catalogRows = computed(() => (props.state?.catalog ?? []).map(item => {
  const local = localPlugin(item.id)
  return { item, local, presentation: resolvePluginPresentation(item.id, local?.display_name) }
}))
function installedLabel(item: RuntimeCatalogEntry, local?: PluginSummary) {
  if (local) return !local.enabled ? '已停用' : local.ready ? '已就绪' : '未就绪'
  return item.action === 'install' ? '未安装' : item.installedVersion ? '已安装' : '版本待核对'
}
function installedTone(local?: PluginSummary) {
  return local?.enabled ? (local.ready ? 'good' : 'warn') : undefined
}

function confirm() {
  const selected = candidate.value
  candidate.value = null
  if (selected) emit('install', { id: selected.id, version: selected.version })
}
</script>

<style scoped>
.console-catalog-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; border-bottom: 1px solid var(--d-line); }
.console-empty { margin: 0; overflow-wrap: anywhere; }
</style>
