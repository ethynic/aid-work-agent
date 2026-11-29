<template>
  <section class="release-panel" aria-labelledby="runtime-release-title">
    <h2 id="runtime-release-title">自动升级</h2>
    <template v-if="state">
      <label>
        <input type="checkbox" :checked="state.preferences.runtime" @change="setPreference('runtime', $event)">
        自动检查并下载 Runtime 更新
      </label>
      <label>
        <input type="checkbox" :checked="state.preferences.plugins" @change="setPreference('plugins', $event)">
        自动升级已安装的插件
      </label>
      <p v-if="state.runtime?.status === 'available'">发现 Runtime {{ state.runtime.version }}</p>
      <p v-else-if="state.runtime?.status === 'downloading'" role="status">正在下载 Runtime {{ state.runtime.version }} · {{ state.runtime.percent ?? 0 }}%</p>
      <p v-else-if="state.runtime?.status === 'downloaded'" role="status">Runtime {{ state.runtime.version }} 已下载并校验。打开安装包后请按 Windows 提示完成安装。</p>
      <p v-if="state.install?.status === 'awaiting'" role="status">Runtime {{ state.install.version }} 安装待确认，当前版本 {{ state.currentVersion }}。安装中断时可重新打开安装包。</p>
      <p v-else-if="state.install?.status === 'completed'" role="status">Runtime 已更新到 {{ state.currentVersion }}。</p>
      <p v-if="error || state.message" role="status">{{ error || state.message }}</p>
      <p v-else-if="state.available && !state.runtime && !state.install">Runtime 已是当前可用版本。</p>
      <div class="release-actions">
        <button type="button" :disabled="state.busy" @click="$emit('check')">{{ state.busy ? '处理中…' : '检查更新' }}</button>
        <button v-if="state.runtime?.status === 'available'" type="button" :disabled="state.busy" @click="$emit('download')">下载更新</button>
        <button v-if="state.runtime?.status === 'downloaded'" type="button" :disabled="state.busy" @click="$emit('open', state.runtime.version)">打开安装包</button>
      </div>
    </template>
    <p v-else>当前安装包未提供在线更新。</p>
  </section>
</template>

<script setup lang="ts">
import type { RuntimeReleasePreferences, RuntimeReleaseView } from './releaseContracts'

const props = defineProps<{ state?: RuntimeReleaseView; error?: string }>()
const emit = defineEmits<{ check: []; download: []; open: [version: string]; preferences: [value: RuntimeReleasePreferences] }>()

function setPreference(key: keyof RuntimeReleasePreferences, event: Event) {
  if (props.state && event.target instanceof HTMLInputElement) {
    emit('preferences', { ...props.state.preferences, [key]: event.target.checked })
  }
}
</script>

<style scoped>
.release-panel { margin-top: 24px; padding: 20px; border: 1px solid var(--d-line); border-radius: var(--d-radius); background: var(--d-surface); }
.release-panel h2 { margin: 0 0 10px; font: 500 20px var(--d-font-display); }
.release-panel label { display: flex; align-items: center; gap: 10px; margin: 8px 0; }
.release-panel input { margin: 0; accent-color: var(--d-accent); }
.release-panel p { margin: 10px 0 0; color: var(--d-text-muted); }
.release-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.release-actions button { color: var(--d-accent); background: transparent; border: 1px solid var(--d-line-strong); border-radius: var(--d-radius); padding: 6px 12px; cursor: pointer; }
.release-actions button:disabled { color: var(--d-text-muted); cursor: default; }
</style>
