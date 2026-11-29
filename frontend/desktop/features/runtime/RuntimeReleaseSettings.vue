<template>
  <section class="console-card console-card-content" aria-labelledby="runtime-release-title">
    <div class="console-card-head">
      <h2 id="runtime-release-title">自动升级</h2>
      <button v-if="state" type="button" class="console-button" :disabled="state.busy" @click="$emit('check')">{{ state.busy ? '处理中…' : '检查更新' }}</button>
    </div>
    <template v-if="state">
      <label class="release-setting">
        <span><strong id="runtime-auto-download-label">自动检查并下载 Runtime 更新</strong><small id="runtime-auto-download-help">下载并校验完成后，由你打开安装包。</small></span>
        <input type="checkbox" role="switch" class="console-toggle" aria-labelledby="runtime-auto-download-label" aria-describedby="runtime-auto-download-help" :checked="state.preferences.runtime" @change="setPreference('runtime', $event)">
      </label>
      <label class="release-setting">
        <span><strong id="runtime-auto-plugin-label">自动升级已安装的插件</strong><small id="runtime-auto-plugin-help">保留各插件已有的启用状态。</small></span>
        <input type="checkbox" role="switch" class="console-toggle" aria-labelledby="runtime-auto-plugin-label" aria-describedby="runtime-auto-plugin-help" :checked="state.preferences.plugins" @change="setPreference('plugins', $event)">
      </label>
      <div v-if="state.runtime || state.install || error || state.message || state.available" class="release-feedback">
        <div>
          <p v-if="state.runtime?.status === 'available'">发现 Runtime {{ state.runtime.version }}</p>
          <template v-else-if="state.runtime?.status === 'downloading'"><p role="status">正在下载 Runtime {{ state.runtime.version }} · {{ state.runtime.percent ?? 0 }}%</p><progress :value="state.runtime.percent ?? 0" max="100" aria-label="下载进度" /></template>
          <p v-else-if="state.runtime?.status === 'downloaded'" role="status">Runtime {{ state.runtime.version }} 已下载并校验。打开安装包后请按 Windows 提示完成安装。</p>
          <p v-if="state.install?.status === 'awaiting'" role="status">Runtime {{ state.install.version }} 安装待确认，当前版本 {{ state.currentVersion }}。安装中断时可重新打开安装包。</p>
          <p v-else-if="state.install?.status === 'completed'" role="status">Runtime 已更新到 {{ state.currentVersion }}。</p>
          <p v-if="error || state.message" role="status">{{ error || state.message }}</p>
          <p v-else-if="state.available && !state.runtime && !state.install">Runtime 已是当前可用版本。</p>
        </div>
        <button v-if="state.runtime?.status === 'available'" type="button" class="console-button console-button-primary" :disabled="state.busy" @click="$emit('download')">下载更新</button>
        <button v-if="state.runtime?.status === 'downloaded'" type="button" class="console-button console-button-primary" :disabled="state.busy" @click="$emit('open', state.runtime.version)">打开安装包</button>
      </div>
    </template>
    <p v-else class="console-muted">当前安装包未提供在线更新。</p>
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
.release-setting { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 13px 0; border-top: 1px solid var(--d-line); cursor: pointer; }
.release-setting:last-child { padding-bottom: 0; }
.release-setting small { display: block; margin-top: 3px; color: var(--d-text-muted); }
.console-toggle { appearance: none; display: grid; align-items: center; flex: 0 0 auto; width: 42px; height: 24px; margin: 0; padding: 0; border: 1px solid var(--d-line-strong); border-radius: 25px; background: var(--d-surface-raised); cursor: pointer; }
.console-toggle::before { content: ""; width: 16px; height: 16px; margin-left: 3px; border-radius: 50%; background: var(--d-text-muted); transition: transform 150ms; }
.console-toggle:checked { border-color: var(--d-accent); background: var(--d-accent); }
.console-toggle:checked::before { transform: translateX(17px); background: var(--d-accent-ink); }
.release-feedback { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; padding: 12px 15px; border: 1px solid var(--d-line); border-radius: 9px; background: var(--d-surface-raised); overflow-wrap: anywhere; }
.release-feedback p { margin: 0; }
.release-feedback p + p { margin-top: 4px; }
.release-feedback progress { width: 100%; accent-color: var(--d-accent); }
@media (prefers-reduced-motion: reduce) { .console-toggle::before { transition: none; } }
</style>
