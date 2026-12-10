<template>
  <section :class="shell ? 'runtime-log-page' : 'runtime-logs'" aria-labelledby="runtime-logs-title">
    <div v-if="shell" class="console-heading">
      <div><h1 id="runtime-logs-title">日志</h1><p>查看连接、任务、插件和更新诊断。导出包含所选时间内的全部脱敏事件。</p></div>
      <button type="button" class="console-button console-button-primary" :disabled="!logs || exporting" @click="exportLogs">{{ exporting ? '正在导出…' : '导出日志' }}</button>
    </div>
    <div v-else class="logs-heading">
      <div><h2 id="runtime-logs-title">客户端日志</h2><p>查看连接和运行记录，或导出后交给技术支持。敏感内容不会包含在导出文件中。</p></div>
      <button type="button" class="logs-button" :disabled="!logs || exporting" @click="exportLogs">{{ exporting ? '正在导出…' : '导出日志' }}</button>
    </div>
    <p v-if="!logs">当前客户端尚未提供日志功能，请使用包含该功能的版本。</p>
    <template v-else>
      <div class="logs-toolbar">
        <div class="logs-filter">
          <label for="runtime-log-range">时间范围</label>
          <select id="runtime-log-range" v-model.number="hours" :disabled="loading" @change="readLogs"><option :value="1">最近 1 小时</option><option :value="24">最近 24 小时</option><option :value="168">最近 7 天</option></select>
        </div>
        <div v-if="shell" class="logs-filter">
          <label for="runtime-log-kind">事件类型</label>
          <select id="runtime-log-kind" v-model="kind"><option value="all">全部事件</option><option v-for="(label, value) in kinds" :key="value" :value="value">{{ label }}</option></select>
        </div>
        <button type="button" :class="shell ? 'console-button console-button-quiet' : 'logs-button'" :disabled="loading" @click="readLogs">{{ loading ? '正在读取…' : '刷新日志' }}</button>
      </div>
      <p v-if="error" class="logs-error" role="alert">{{ error }}</p>
      <p v-if="exportMessage" role="status">{{ exportMessage }}</p>
      <template v-if="snapshot">
        <p v-if="!shell" class="logs-coverage">当前安装版本：客户端 {{ snapshot.versions.app || '未知' }} · Host {{ snapshot.versions.host || '未知' }} · Core {{ snapshot.versions.core || '未知' }}</p>
        <p v-if="!shell" class="logs-coverage">{{ snapshot.entries.length }} 条记录 · {{ snapshot.range.observedFrom ? `已有记录：${time(snapshot.range.observedFrom)} 至 ${time(snapshot.range.observedTo)}` : '所选时间内暂无记录' }}</p>
        <p v-if="partial" class="logs-warning" role="status">部分历史日志不可用或无法安全展示，以下为本机已有的可读记录。</p>
        <p v-if="snapshot.truncated" class="logs-warning">日志较多，仅展示本次读取范围内的记录，导出文件会注明截断情况。</p>
        <p v-if="snapshot.health?.fileWriteFailures" class="logs-warning">日志写入曾失败 {{ snapshot.health.fileWriteFailures }} 次，请检查磁盘空间和目录权限。</p>
        <section v-if="shell" aria-label="运行记录" class="console-card logs-results">
          <ol v-if="entries.length" class="logs-entries" aria-label="运行日志">
            <li v-for="(entry, index) in entries" :key="`${entry.at}-${index}`">
              <time class="console-mono console-muted" :datetime="entry.at">{{ time(entry.at) }}</time>
              <span class="console-pill" :data-tone="entry.level === 'error' ? 'bad' : undefined">{{ kinds[logKind(entry)] }}</span>
              <div><p :class="{ 'logs-error': entry.level === 'error' }">{{ entry.summary }}</p><small v-if="entry.tool || entry.durationMs !== undefined" class="logs-meta">{{ entry.tool }}{{ entry.durationMs !== undefined ? ` · ${entry.durationMs} ms` : '' }}</small></div>
            </li>
          </ol>
          <p v-else class="console-empty">当前筛选条件下暂无日志。</p>
        </section>
        <ol v-else-if="snapshot.entries.length" class="logs-entries" aria-label="运行日志">
          <li v-for="(entry, index) in entries" :key="`${entry.at}-${index}`">
            <time :datetime="entry.at">{{ time(entry.at) }}</time><span :class="{ 'logs-error': entry.level === 'error' }">{{ entry.summary }}</span>
            <span v-if="entry.tool || entry.durationMs !== undefined" class="logs-meta">{{ entry.tool }}{{ entry.durationMs !== undefined ? ` · ${entry.durationMs} ms` : '' }}</span>
          </li>
        </ol>
        <details class="logs-sources"><summary>采集详情</summary>
          <template v-if="shell">
            <p class="logs-coverage">当前安装版本：客户端 {{ snapshot.versions.app || '未知' }} · Host {{ snapshot.versions.host || '未知' }} · Core {{ snapshot.versions.core || '未知' }}</p>
            <p class="logs-coverage">{{ snapshot.entries.length }} 条记录 · {{ snapshot.range.observedFrom ? `已有记录：${time(snapshot.range.observedFrom)} 至 ${time(snapshot.range.observedTo)}` : '所选时间内暂无记录' }}</p>
          </template>
          <ul><li v-for="source in snapshot.sources" :key="source.name">{{ source.name }}：{{ sourceLabels[source.status] }}<template v-if="source.skippedLines">，{{ source.skippedLines }} 行未展示</template><template v-if="source.partialLines">，{{ source.partialLines }} 行尚未写完</template><template v-if="source.truncated">，读取范围已截断</template></li></ul>
        </details>
      </template>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { RuntimeLogEntry, RuntimeLogsPort, RuntimeLogSnapshot } from './logContracts'
const props = defineProps<{ logs?: RuntimeLogsPort; shell?: boolean }>()
const hours = ref<1 | 24 | 168>(24)
const snapshot = ref<RuntimeLogSnapshot | null>(null)
const loading = ref(false)
const exporting = ref(false)
const error = ref('')
const exportMessage = ref('')
let disposed = false
const kinds = { connection: '连接', task: '任务', plugin: '插件', update: '更新诊断', runtime: '本机执行', desktop: '客户端' }
const kind = ref<keyof typeof kinds | 'all'>('all')
const entries = computed(() => [...(snapshot.value?.entries ?? [])].reverse().filter(entry => !props.shell || kind.value === 'all' || logKind(entry) === kind.value))
function logKind(entry: RuntimeLogEntry): keyof typeof kinds {
  if (entry.event === 'plugin-startup-timing' || entry.event === 'provider-unavailable' || entry.event === 'provider-response-limit') return 'plugin'
  if (entry.event === 'runtime-update-intent-clear-failed' || entry.event === 'updater-disabled') return 'update'
  if ((entry.event === 'runtime-startup-timing' && entry.summary.startsWith('首次心跳成功')) || (entry.event === 'runtime-status' && /^(云端连接|设备授权)/.test(entry.summary))) return 'connection'
  if (entry.invocationId || (entry.event === 'runtime-status' && entry.summary === '收到取消请求')) return 'task'
  return entry.source === 'desktop' ? 'desktop' : 'runtime'
}
const partial = computed(() => snapshot.value?.sources.some(source => ['unreadable', 'linked'].includes(source.status) || source.skippedLines > 0 || source.partialLines > 0))
const sourceLabels = { read: '已读取', missing: '暂无记录', unreadable: '暂不可读取', linked: '来源不可读取' }
function time(value?: string | null) { return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—' }
async function readLogs() {
  if (!props.logs || loading.value) return
  loading.value = true; error.value = ''
  try { const result = await props.logs.read({ hours: hours.value }); if (!disposed) snapshot.value = result }
  catch { if (!disposed) error.value = '日志暂时无法读取，可以重试或直接导出。连接和任务执行不受影响。' }
  finally { if (!disposed) loading.value = false }
}
async function exportLogs() {
  if (!props.logs || exporting.value) return
  exporting.value = true; error.value = ''; exportMessage.value = ''
  try { const result = await props.logs.export({ hours: hours.value }); if (!disposed && !result.canceled) exportMessage.value = `已导出${result.fileName ? `：${result.fileName}` : '日志'}` }
  catch { if (!disposed) error.value = '导出未完成，请检查保存位置权限和磁盘空间后重试。' }
  finally { if (!disposed) exporting.value = false }
}
onMounted(() => { void readLogs() })
onUnmounted(() => { disposed = true })
</script>

<style scoped>
.runtime-logs { margin-top: 24px; padding: 24px; border: 1px solid var(--d-line); background: var(--d-surface); }
.logs-heading, .logs-toolbar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.logs-heading { justify-content: space-between; }
.logs-heading h2 { margin: 0; font: 500 20px var(--d-font-display); }
.logs-heading p, .logs-coverage, .logs-meta, .logs-sources { color: var(--d-text-muted); }
.logs-button, select { min-height: 36px; padding: 6px 12px; border: 1px solid var(--d-line-strong); border-radius: var(--d-radius); background: var(--d-surface-raised); color: var(--d-text); font: inherit; }
.logs-button { cursor: pointer; }
.logs-button:disabled { opacity: .5; cursor: default; }
.logs-toolbar { margin-top: 16px; }
.runtime-logs .logs-filter { display: contents; }
.runtime-log-page .logs-toolbar { align-items: end; margin: 0 0 16px; }
.runtime-log-page .logs-filter { display: grid; gap: 4px; color: var(--d-text-muted); font-size: 12px; }
.runtime-log-page select { background: var(--d-surface); }
.runtime-log-page .logs-results { margin-top: 16px; }
.runtime-log-page .logs-results p { margin: 0; }
.logs-entries { max-height: 420px; overflow: auto; list-style: none; margin: 16px 0; padding: 0; }
.logs-entries li { display: grid; grid-template-columns: 155px minmax(0, 1fr); gap: 4px 12px; padding: 10px 0; border-bottom: 1px solid var(--d-line); overflow-wrap: anywhere; }
.logs-entries time, .logs-meta { font-size: 12px; }
.logs-meta { grid-column: 2; }
.runtime-log-page .logs-entries { margin: 0; max-height: none; overflow: visible; }
.runtime-log-page .logs-entries li { grid-template-columns: minmax(115px, 145px) minmax(75px, 100px) minmax(0, 1fr); align-items: start; gap: 12px; padding: 12px 18px; }
.runtime-log-page .logs-entries li:last-child { border-bottom: 0; }
.runtime-log-page .logs-entries time { padding-top: 3px; }
.runtime-log-page .logs-sources { margin-top: 12px; }
.logs-error { color: var(--d-danger); }.logs-warning { color: var(--d-warning); }
.logs-sources summary { cursor: pointer; width: fit-content; }
select:focus-visible, summary:focus-visible { outline: 2px solid var(--d-focus); outline-offset: 2px; }
@media(max-width: 560px) { .runtime-logs { padding: 16px; }.logs-entries li { grid-template-columns: 1fr; }.logs-meta { grid-column: 1; } }
@media(max-width: 620px) { .runtime-log-page .logs-entries li { grid-template-columns: minmax(0, 1fr); gap: 7px; padding: 10px; } }
</style>
