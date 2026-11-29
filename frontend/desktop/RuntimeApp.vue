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
        >{{ page.label }}</button>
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
      <RuntimeManagementPage v-if="port" v-show="activePage !== 'logs'" :port="port" :section="managementPage" @navigate="showPage($event, true)" @open-catalog="checkCatalogOnOpen">
        <template #plugin-center>
          <RuntimePluginCenter :state="releaseState" :error="releaseError"
            @check="runReleaseAction(releases => releases.check())" @install="value => runReleaseAction(releases => releases.installPlugin(value))" />
        </template>
        <template #settings>
          <RuntimeReleaseSettings :state="releaseState" :error="releaseError"
            @check="runReleaseAction(releases => releases.check())" @download="runReleaseAction(releases => releases.downloadRuntime())"
            @open="value => runReleaseAction(releases => releases.openInstaller(value))"
            @preferences="value => runReleaseAction(releases => releases.savePreferences(value))" />
          <section class="runtime-settings-card" aria-labelledby="runtime-version-title">
            <h2 id="runtime-version-title">版本信息</h2>
            <p>{{ version || '暂不可读取' }} · {{ releaseChannel }}<template v-if="runtimeProduct"> · Windows x64</template></p>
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
      <section v-if="activePage === 'logs'" class="runtime-shell-page" aria-labelledby="runtime-log-page-title">
        <h1 id="runtime-log-page-title">日志</h1>
        <RuntimeLogsPanel :logs="logs" />
      </section>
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
type Page = typeof pages[number]['id']
const activePage = ref<Page>('connection')
const managementPage = computed(() => activePage.value === 'logs' ? 'connection' : activePage.value)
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
  if (focusWorkspace) workspace.value.focus({ preventScroll: true })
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
  --d-bg: #f3f6fb;
  --d-surface: #fff;
  --d-surface-raised: #f8faff;
  --d-line: #d8e3f1;
  --d-line-strong: #9eb3ce;
  --d-text: #111f33;
  --d-text-muted: #4d607b;
  --d-accent: #003a8c;
  --d-accent-ink: #fff;
  --d-warning: #8b5105;
  --d-danger: #a12828;
  --d-ready: #14664c;
  --d-focus: var(--d-accent);
  --d-radius: 8px;
  display: grid;
  grid-template-columns: clamp(138px, 23vw, 220px) minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  height: 100%;
  background: var(--d-bg);
  color: var(--d-text);
}
@media (prefers-color-scheme: dark) {
  .runtime-app {
    color-scheme: dark;
    --d-bg: #0b1320;
    --d-surface: #121e2f;
    --d-surface-raised: #1a2a40;
    --d-line: #273b55;
    --d-line-strong: #4a6486;
    --d-text: #e7effb;
    --d-text-muted: #a5b7d0;
    --d-accent: #8ab6ff;
    --d-accent-ink: #071a36;
    --d-warning: #f7c171;
    --d-danger: #ffa098;
    --d-ready: #77dab1;
    --d-focus: #c0d8ff;
  }
}
.runtime-sidebar {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  min-width: 0;
  gap: 20px;
  padding: 24px 12px 16px;
  overflow: auto;
  border-right: 1px solid var(--d-line);
  background: var(--d-surface);
}
.runtime-sidebar nav { display: grid; gap: 6px; }
.runtime-sidebar .nav-item { padding: 8px 14px; min-height: 44px; border-radius: var(--d-radius); cursor: pointer; }
.runtime-sidebar .nav-item:hover { background: var(--d-surface-raised); color: var(--d-text); }
.runtime-sidebar .nav-item[aria-current="page"] {
  border-left-color: var(--d-accent);
  background: color-mix(in srgb, var(--d-accent) 12%, var(--d-surface));
  color: var(--d-accent);
  font-weight: 700;
}
.runtime-product {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 14px 3px 0;
  border-top: 1px solid var(--d-line);
}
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
.runtime-profile { width: calc(100% - 64px); max-width: 976px; margin: 20px auto 0; }
.runtime-shell-page { width: 100%; max-width: 1040px; margin: 0 auto; padding: 28px 32px; }
.runtime-shell-page h1 { margin-bottom: 20px; font: 500 32px/1.05 var(--d-font-display); }
.runtime-settings-card { margin-top: 24px; padding: 24px; border: 1px solid var(--d-line); background: var(--d-surface); }
.runtime-settings-card h2 { margin-bottom: 8px; font: 500 20px var(--d-font-display); }
.runtime-settings-card p { margin-bottom: 0; color: var(--d-text-muted); }
.runtime-app :deep(.field label) { color: var(--d-text-muted); }
.runtime-app :deep(.field input) { background: var(--d-surface-raised); }
.runtime-app :deep(.inline-notice.error) { color: var(--d-danger); }
.runtime-app :deep(.primary-button:disabled) {
  border-color: var(--d-line);
  background: var(--d-surface-raised);
  color: var(--d-text-muted);
}
@media (max-width: 620px) {
  .runtime-app { grid-template-columns: 86px minmax(0, 1fr); }
  .runtime-sidebar { padding: 14px 8px 12px; }
  .runtime-sidebar .nav-item { padding-inline: 10px; }
  .runtime-product { align-items: flex-start; flex-direction: column; }
  .runtime-shell-page { padding: 20px; }
  .runtime-screen-notice:not(:empty) { padding: 10px 20px; }
  .runtime-profile { width: calc(100% - 40px); }
  .runtime-settings-card { padding: 16px; }
}
</style>
