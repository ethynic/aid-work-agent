<template>
  <section class="release-panel" aria-labelledby="plugin-center-title">
    <div class="release-heading">
      <h2 id="plugin-center-title">插件中心</h2>
      <button v-if="state" type="button" class="release-button" :disabled="state.busy" @click="$emit('check')">
        {{ state.busy ? '处理中…' : '刷新插件中心' }}
      </button>
    </div>
    <p v-if="error || state?.message" role="status">{{ error || state?.message }}</p>
    <p v-else-if="!state">当前安装包未提供在线插件中心。</p>
    <p v-else-if="!state.available && !state.busy">刷新后可查看当前设备可用的插件。</p>
    <p v-else-if="state.available && !state.catalog.length && !state.busy">当前没有可用的在线插件。</p>
    <ul v-if="state?.catalog.length" class="release-list">
      <li v-for="item in state.catalog" :key="item.id">
        <div>
          <h3>{{ name(item.id) }}</h3>
          <p>发行版本 {{ item.version }}<template v-if="item.installedVersion"> · 本机 {{ item.installedVersion }}</template></p>
          <p v-if="state.plugin?.id === item.id && state.plugin.version === item.version" role="status">
            {{ pluginStatus[state.plugin.status] }}<template v-if="state.plugin.status === 'downloading'"> {{ state.plugin.percent ?? 0 }}%</template>
          </p>
          <p v-if="item.action === 'installed' && !item.installedVersion">已安装 · 版本待核对</p>
        </div>
        <button v-if="item.action !== 'installed'" type="button" class="release-button" :disabled="state.busy" @click="candidate = item">
          {{ item.action === 'install' ? '安装' : '升级' }}
        </button>
      </li>
    </ul>
    <div v-if="candidate" class="release-confirm" role="status">
      <p>确认{{ candidate.action === 'install' ? '安装' : '升级' }} {{ name(candidate.id) }} {{ candidate.version }}？</p>
      <button type="button" class="release-button" :disabled="state?.busy" @click="confirm">确认{{ candidate.action === 'install' ? '安装' : '升级' }}</button>
      <button type="button" class="release-button" @click="candidate = null">取消</button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import type { RuntimeCatalogEntry, RuntimeReleaseView } from './releaseContracts'

defineProps<{ state?: RuntimeReleaseView; error?: string }>()
const emit = defineEmits<{ check: []; install: [value: { id: string; version: string }] }>()
const candidate = ref<RuntimeCatalogEntry | null>(null)
const pluginNames = new Map([
  ['ai.aidwork.boss-recruiting', 'BOSS 直聘'],
  ['ai.aidwork.wecom', '企业微信'],
  ['ai.aidwork.weixin', '微信'],
])
const pluginStatus = { downloading: '正在下载并校验', waiting: '等待任务结束或安装结果', installing: '正在安装', installed: '安装完成' }
const name = (id: string) => pluginNames.get(id) ?? id

function confirm() {
  const selected = candidate.value
  candidate.value = null
  if (selected) emit('install', { id: selected.id, version: selected.version })
}
</script>

<style scoped>
.release-panel { padding: 20px; border: 1px solid var(--d-line); border-radius: var(--d-radius); background: var(--d-surface); }
.release-heading, .release-list li { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.release-heading h2 { margin: 0; font: 500 20px var(--d-font-display); }
.release-panel p { margin: 8px 0 0; color: var(--d-text-muted); overflow-wrap: anywhere; }
.release-list { display: grid; gap: 12px; margin: 16px 0 0; padding: 0; list-style: none; }
.release-list li { padding-top: 12px; border-top: 1px solid var(--d-line); }
.release-list h3 { margin: 0; font-size: 15px; overflow-wrap: anywhere; }
.release-button { color: var(--d-accent); background: transparent; border: 1px solid var(--d-line-strong); border-radius: var(--d-radius); padding: 6px 12px; cursor: pointer; }
.release-button:disabled { color: var(--d-text-muted); cursor: default; }
.release-confirm { margin-top: 16px; padding: 12px; background: var(--d-surface-raised); }
.release-confirm p { margin: 0 0 8px; }
.release-confirm button { margin-right: 8px; }
</style>
