<template>
  <div class="runtime-app">
    <aside class="runtime-sidebar">
      <nav aria-label="Runtime 导航">
        <button
          v-for="page in pages"
          :key="page.id"
          type="button"
          class="nav-item"
          :aria-current="activePage === page.id ? 'page' : undefined"
          @click="showPage(page.id)"
        ><span class="console-icon" :class="`console-icon-${page.id}`" aria-hidden="true"></span>{{ page.label }}</button>
      </nav>
      <footer class="runtime-product">
        <img :src="runtimeIcon" alt="" width="30" height="30">
        <div>
          <span class="runtime-version">{{ version ? `v${version}` : '版本不可用' }}</span>
          <strong>AID Remote Runtime</strong>
        </div>
      </footer>
    </aside>
    <main ref="workspace" class="runtime-workspace" tabindex="-1">
      <div id="runtime-screen-notice" class="runtime-screen-notice"></div>
      <p v-if="acceptance" class="inline-notice warning runtime-profile" role="status">人工验收版 · 使用独立设备数据与测试插件。请安装正式版本后用于正式任务。</p>
      <RuntimeManagementPage v-if="port" v-show="activePage !== 'logs'" :port="port" :logs="logs" :release-state="releaseState" :section="activePage"
        @navigate="showPage($event, true)" @open-catalog="checkCatalogOnOpen" @install-release="value => runReleaseAction(releases => releases.installPlugin(value))">
        <template #connection-update>
          <div v-if="releaseState?.runtime" class="console-card console-card-content runtime-update-notice">
            <div>
              <strong>Runtime {{ releaseState.runtime.version }} {{ updateLabels[releaseState.runtime.status] }}</strong>
              <p v-if="releaseState.runtime.status === 'available'" class="console-muted">可在设置中下载更新。</p>
              <progress v-if="releaseState.runtime.status === 'downloading'" :value="releaseState.runtime.percent ?? 0" max="100" aria-label="Runtime 下载进度" />
            </div>
            <button type="button" class="console-button" @click="showPage('settings', true)">查看更新</button>
          </div>
        </template>
        <template #plugin-center="{ plugins }">
          <RuntimePluginCenter :state="releaseState" :error="releaseError" :local-plugins="plugins"
            @check="runReleaseAction(releases => releases.check())" @install="value => runReleaseAction(releases => releases.installPlugin(value))" />
        </template>
        <template #settings>
          <RuntimeReleaseSettings :state="releaseState" :error="releaseError"
            @check="runReleaseAction(releases => releases.check())" @download="runReleaseAction(releases => releases.downloadRuntime())"
            @open="value => runReleaseAction(releases => releases.openInstaller(value))"
            @preferences="value => runReleaseAction(releases => releases.savePreferences(value))" />
          <section class="console-card console-card-content runtime-settings-card" aria-labelledby="runtime-version-title">
            <div class="console-card-head"><h2 id="runtime-version-title">版本信息</h2></div>
            <dl>
              <div class="console-data-row"><dt>Runtime</dt><dd class="console-mono">{{ version || '暂不可读取' }}</dd></div>
              <div class="console-data-row"><dt>更新通道</dt><dd>{{ releaseChannel }}</dd></div>
              <div v-if="runtimeProduct" class="console-data-row"><dt>平台</dt><dd class="console-mono">Windows x64</dd></div>
            </dl>
          </section>
        </template>
      </RuntimeManagementPage>
      <section v-else-if="activePage !== 'logs'" class="runtime-shell-page" :aria-label="pageLabel">
        <h1>{{ pageLabel }}</h1>
        <p v-if="activePage !== 'settings'" class="inline-notice error" role="alert">本机 Runtime 管理入口不可用，请核对安装包。</p>
        <template v-else>
          <section class="runtime-settings-card" aria-labelledby="runtime-fallback-server-title">
            <h2 id="runtime-fallback-server-title">服务器设置</h2>
            <p>本机 Runtime 管理入口不可用，暂时无法读取服务器地址。</p>
          </section>
          <section class="runtime-settings-card" aria-labelledby="runtime-fallback-version-title">
            <h2 id="runtime-fallback-version-title">版本信息</h2>
            <p>{{ version || '暂不可读取' }} · {{ releaseChannel }}<template v-if="runtimeProduct"> · Windows x64</template></p>
          </section>
        </template>
      </section>
      <RuntimeLogsPanel v-if="activePage === 'logs'" class="runtime-shell-page" :logs="logs" shell />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { RuntimeManagementPage } from './features/runtime'
import RuntimeLogsPanel from './features/runtime/RuntimeLogsPanel.vue'
import RuntimePluginCenter from './features/runtime/RuntimePluginCenter.vue'
import RuntimeReleaseSettings from './features/runtime/RuntimeReleaseSettings.vue'
import type { RuntimeReleasePort, RuntimeReleaseView } from './features/runtime/releaseContracts'
import runtimeIcon from './assets/runtime.ico'
import './styles/runtime-console.css'

const bridge = window.agentDesktop
const port = bridge?.runtimeHost
const logs = bridge?.logs
const releases = bridge?.runtimeReleases
const acceptance = bridge?.runtime.productProfile === 'acceptance'
const runtimeProduct = bridge?.runtime.productKind === 'runtime'
const releaseChannel = acceptance ? '验收通道' : '正式通道'
const pages = [
  { id: 'connection', label: '连接' },
  { id: 'plugins', label: '插件' },
  { id: 'settings', label: '设置' },
  { id: 'logs', label: '日志' },
] as const
const updateLabels = { available: '可用', downloading: '正在下载', downloaded: '已下载并校验' }
type Page = typeof pages[number]['id']
const activePage = ref<Page>('connection')
const pageLabel = computed(() => pages.find(page => page.id === activePage.value)?.label)
const workspace = ref<HTMLElement | null>(null)
const version = ref('')
const releaseState = ref<RuntimeReleaseView>()
const releaseError = ref('')
let unlistenReleases: (() => void) | undefined

async function runReleaseAction(action: (port: RuntimeReleasePort) => Promise<void>) {
  if (!releases) return
  releaseError.value = ''
  try { await action(releases) }
  catch { releaseError.value = '本机更新操作未完成，请重试。' }
}

function checkCatalogOnOpen() {
  if (!releaseState.value?.available && !releaseState.value?.busy) void runReleaseAction(port => port.check())
}

async function showPage(page: Page, focusWorkspace = false) {
  if (activePage.value === page) return
  activePage.value = page
  await nextTick()
  if (!workspace.value) return
  workspace.value.scrollTop = 0
  if (focusWorkspace && !workspace.value.querySelector('dialog[open]')) workspace.value.focus({ preventScroll: true })
}

onMounted(() => {
  void bridge?.updates?.getState().then(state => { version.value = state.currentVersion || '' }).catch(() => {})
  if (!releases) return
  let observed = false
  unlistenReleases = releases.onState(state => { observed = true; releaseState.value = state })
  void releases.getState().then(state => { if (!observed) releaseState.value = state }).catch(() => {})
})
onUnmounted(() => unlistenReleases?.())
</script>

<style scoped>
.runtime-app {
  color-scheme: light;
  --d-bg: #f4f7fc;
  --d-surface: #fff;
  --d-surface-raised: #ebf1fa;
  --d-sidebar: #f8faff;
  --d-line: #dbe4f2;
  --d-line-strong: #a4b5cd;
  --d-text: #15253d;
  --d-text-muted: #486079;
  --d-accent: #003a8c;
  --d-accent-ink: #fff;
  --d-accent-soft: #e6f0ff;
  --d-warning: #7d4906;
  --d-warning-soft: #fcf1dc;
  --d-danger: #9f3328;
  --d-danger-soft: #fff0ed;
  --d-ready: #20633d;
  --d-ready-soft: #e5f1e7;
  --d-focus: #0066ff;
  --d-dialog-shadow: 0 12px 42px #00173829;
  --d-dialog-backdrop: #0017387a;
  --d-font-display: "Segoe UI Variable Display", "Microsoft YaHei UI", system-ui, sans-serif;
  --d-font-body: "Segoe UI Variable", "Microsoft YaHei UI", system-ui, sans-serif;
  --d-font-mono: "Cascadia Mono", Consolas, monospace;
  --d-radius: 12px;
  display: grid;
  grid-template-columns: 210px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  height: 100%;
  background: var(--d-bg);
  color: var(--d-text);
  font: 14px/1.55 var(--d-font-body);
}
@media (prefers-color-scheme: dark) {
  .runtime-app {
    color-scheme: dark;
    --d-bg: #101827;
    --d-surface: #162236;
    --d-surface-raised: #1c2d47;
    --d-sidebar: #131e30;
    --d-line: #2c405e;
    --d-line-strong: #546e91;
    --d-text: #edf4ff;
    --d-text-muted: #aec0da;
    --d-accent: #99c2ff;
    --d-accent-ink: #001738;
    --d-accent-soft: #203b63;
    --d-warning: #f5ce86;
    --d-warning-soft: #392d1c;
    --d-danger: #ffb1a8;
    --d-danger-soft: #3c2524;
    --d-ready: #a1e3b3;
    --d-ready-soft: #20382a;
    --d-focus: #99c2ff;
    --d-dialog-shadow: 0 12px 42px #0006;
  }
}
.runtime-sidebar {
  display: grid;
  grid-template-rows: minmax(0, 1fr) auto;
  min-height: 0;
  min-width: 0;
  border-right: 1px solid var(--d-line);
  background: var(--d-sidebar);
}
.runtime-sidebar nav { display: grid; align-content: start; gap: 7px; overflow: auto; padding: 32px 16px 20px; }
.runtime-sidebar .nav-item { position: relative; display: flex; align-items: center; gap: 12px; padding: 10px 13px; min-height: 45px; border: 1px solid transparent; border-radius: 8px; font: inherit; font-weight: 620; cursor: pointer; }
.runtime-sidebar .nav-item:hover { background: var(--d-surface-raised); color: var(--d-text); }
.runtime-sidebar .nav-item[aria-current="page"] {
  background: var(--d-accent-soft);
  color: var(--d-accent);
}
.runtime-sidebar .nav-item[aria-current="page"]::before { position: absolute; inset: 10px auto 10px -1px; width: 3px; border-radius: 5px; background: currentColor; content: ""; }
.runtime-product {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 12px;
  border-top: 1px solid var(--d-line);
  color: var(--d-accent);
}
.runtime-product img { flex: 0 0 auto; }
.runtime-product div { display: grid; min-width: 0; gap: 3px; }
.runtime-version { color: var(--d-text-muted); font: 10px/1.2 var(--d-font-mono); }
.runtime-product strong { font: 600 13px/1.25 var(--d-font-display); overflow-wrap: anywhere; }
.runtime-workspace { min-width: 0; min-height: 0; overflow: auto; }
.runtime-screen-notice:not(:empty) {
  position: sticky;
  z-index: 2;
  top: 0;
  padding: 14px 32px;
  background: var(--d-bg);
  border-bottom: 1px solid var(--d-line);
}
.runtime-workspace:focus { outline: none; }
.runtime-profile { width: calc(100% - 2 * clamp(22px, 4.2vw, 62px)); max-width: 1136px; margin: 16px auto 0; }
.runtime-shell-page { width: 100%; max-width: 1260px; margin: 0 auto; padding: 36px clamp(22px, 4.2vw, 62px) 48px; }
.runtime-shell-page > h1 { margin-bottom: 24px; font: 750 clamp(30px, 4vw, 43px)/1.15 var(--d-font-display); }
.runtime-settings-card dl { margin: 0; }
.runtime-settings-card dt { color: var(--d-text-muted); font-size: 12px; }
.runtime-settings-card dd { font-weight: 620; }
.runtime-update-notice { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 12px; }
.runtime-update-notice p { margin: 4px 0 0; }
.runtime-update-notice progress { width: 100%; accent-color: var(--d-accent); }
.runtime-shell-page > .runtime-settings-card { margin-top: 16px; }
.runtime-app :deep(.field label) { color: var(--d-text-muted); }
.runtime-app :deep(.field input) { background: var(--d-surface-raised); }
.runtime-app :deep(.inline-notice.error) { color: var(--d-danger); }
.runtime-app :deep(.primary-button:disabled) {
  border-color: var(--d-line);
  background: var(--d-surface-raised);
  color: var(--d-text-muted);
}
@media (max-width: 840px) {
  .runtime-app { grid-template-columns: 158px minmax(0, 1fr); }
  .runtime-sidebar nav { padding-inline: 10px; }
}
@media (max-width: 620px) {
  .runtime-app { grid-template-columns: 58px minmax(0, 1fr); }
  .runtime-sidebar nav { padding: 15px 4px 10px; }
  .runtime-sidebar .nav-item { justify-content: center; flex-direction: column; gap: 3px; padding: 6px 3px; font-size: 12px; }
  .runtime-product { flex-direction: column; gap: 5px; padding: 8px 3px; text-align: center; }
  .runtime-product img { width: 22px; height: 22px; }
  .runtime-product strong { font-size: 11px; }
  .runtime-shell-page { padding: 17px 10px 27px; }
  .runtime-screen-notice:not(:empty) { padding: 10px; }
  .runtime-profile { width: calc(100% - 20px); }
}
</style>
