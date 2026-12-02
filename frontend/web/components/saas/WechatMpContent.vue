<template>
  <div class="page-container bg-canvas">
    <AppHeader
      :title="$t('saasTenant.wechatMp.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
    </AppHeader>

    <div class="page-content p-6 space-y-6 overflow-y-auto">
      <!-- 未配置公众号回调时的空态引导（复用渠道配置页完成的配置能力，此处不重复实现表单） -->
      <div v-if="!hasWechatMpChannel" class="bg-info-50 border border-info-200 rounded-lg p-4 text-sm text-info-800">
        <p class="font-medium mb-1">{{ $t('saasTenant.wechatMp.emptyGuide.title') }}</p>
        <p class="text-info-700">
          {{ $t('saasTenant.wechatMp.emptyGuide.body') }}
        </p>
        <BaseButton size="sm" intent="secondary" class="mt-2" @click="goChannelConfig">
          {{ $t('saasTenant.wechatMp.goChannelConfig') }}
        </BaseButton>
      </div>

      <!-- ==================== 清单源授权状态横幅（WP13） ==================== -->
      <div
        v-if="listBanner.visible"
        class="rounded-lg p-4 text-sm"
        :class="listBanner.danger
          ? 'bg-danger-50 border border-danger-200 text-danger-800'
          : 'bg-warning-50 border border-warning-200 text-warning-800'"
      >
        <div class="flex items-center justify-between gap-2 flex-wrap">
          <p class="font-medium">{{ listBanner.text }}</p>
          <BaseButton size="sm" intent="secondary" @click="goChannelConfig">{{ $t('saasTenant.wechatMp.rescan') }}</BaseButton>
        </div>
      </div>

      <!-- ==================== 粘贴导入 ==================== -->
      <div class="bg-surface rounded-lg border border-default p-5">
        <h2 class="text-base font-medium text-default mb-1">{{ $t('saasTenant.wechatMp.import.heading') }}</h2>
        <p class="text-xs text-muted mb-3">
          {{ $t('saasTenant.wechatMp.import.hint') }}
        </p>
        <textarea
          v-model="importText"
          rows="4"
          class="w-full rounded-lg border border-default bg-canvas px-3 py-2 text-sm text-default focus:outline-none focus:border-primary-400"
          :placeholder="'https://mp.weixin.qq.com/s/xxxx\nhttps://mp.weixin.qq.com/s?__biz=...'"
        ></textarea>
        <div class="flex items-center justify-between mt-2">
          <span class="text-xs text-muted">
            {{ $t('saasTenant.wechatMp.import.recognized', { valid: parsedValidUrls.length }) }}<template v-if="parsedInvalidCount > 0">
              {{ $t('saasTenant.wechatMp.import.invalidPart', { count: parsedInvalidCount }) }}</template>
          </span>
          <div class="flex items-center gap-2">
            <BaseButton intent="ghost" size="sm" @click="clearImport">{{ $t('saasTenant.wechatMp.import.clear') }}</BaseButton>
            <BaseButton :disabled="parsedValidUrls.length === 0 || importing" @click="handleImport">
              {{ importing ? $t('saasTenant.wechatMp.import.submitting') : $t('saasTenant.wechatMp.import.importBtn') }}
            </BaseButton>
          </div>
        </div>

        <!-- 导入结果 -->
        <div v-if="importResult" class="mt-3 rounded-lg p-3 text-sm" :class="importResult.accepted > 0 ? 'bg-success-50 border border-success-200 text-success-800' : 'bg-warning-50 border border-warning-200 text-warning-800'">
          <p class="font-medium">{{ importResult.message }}</p>
          <ul v-if="importResult.rejected.length" class="mt-2 space-y-1 text-xs">
            <li v-for="(r, i) in importResult.rejected" :key="'rj' + i" class="text-danger-700">
              {{ truncate(r.url) }} — {{ r.reason }}
            </li>
          </ul>
          <ul v-if="importResult.duplicates.length" class="mt-1 space-y-1 text-xs">
            <li v-for="(d, i) in importResult.duplicates" :key="'dp' + i" class="text-warning-700">
              {{ truncate(d.url) }} — {{ d.reason }}
            </li>
          </ul>
        </div>
        <p v-if="importError" class="mt-3 text-sm text-danger-600">{{ importError }}</p>
      </div>

      <!-- ==================== 运行记录 ==================== -->
      <div class="bg-surface rounded-lg border border-default p-5">
        <div class="flex items-center justify-between mb-3">
          <h2 class="text-base font-medium text-default">{{ $t('saasTenant.wechatMp.runs.heading') }}</h2>
          <BaseButton intent="ghost" size="sm" @click="loadRuns()">{{ $t('common.button.refresh') }}</BaseButton>
        </div>
        <div v-if="runsLoading" class="text-center py-8 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <BaseTable
          v-else
          :columns="runColumns"
          :data="runs"
          row-key="id"
          :on-row-click="toggleRunDetail"
        >
          <template #status="{ row }">
            <BaseBadge :intent="runStatusIntent(row.status)">{{ runStatusLabel(row.status) }}</BaseBadge>
          </template>
          <template #trigger_type="{ row }">{{ triggerLabel(row.trigger_type) }}</template>
          <template #counts="{ row }">
            <span class="text-xs text-muted">
              {{ $t('saasTenant.wechatMp.runs.counts', {
                total: row.total_count ?? '-',
                added: row.new_count ?? 0,
                updated: row.updated_count ?? 0,
                skipped: row.skipped_count ?? 0,
                failed: row.failed_count ?? 0,
              }) }}
            </span>
          </template>
          <template #created_at="{ row }">{{ formatTime(row.created_at) }}</template>
          <template #completed_at="{ row }">{{ formatTime(row.completed_at) }}</template>
          <template #expand="{ row }">
            <span class="text-primary-600 text-xs">{{ expandedRunId === row.id ? $t('saasTenant.wechatMp.runs.collapse') : $t('saasTenant.wechatMp.runs.expand') }}</span>
          </template>
        </BaseTable>
        <p v-if="!runsLoading && runs.length === 0" class="text-center text-sm text-muted py-6">
          {{ $t('saasTenant.wechatMp.runs.empty') }}
        </p>
        <BasePagination
          v-if="!runsLoading && runsTotal > runsPageSize"
          class="mt-3"
          :total="runsTotal"
          v-model:current-page="runsPage"
          :page-size="runsPageSize"
          @update:current-page="loadRuns"
        />

        <!-- 展开的 items 明细 -->
        <div v-if="expandedRunId" class="mt-3 rounded-lg border border-default bg-canvas p-3">
          <div v-if="itemsLoading" class="text-center py-4 text-muted text-sm">{{ $t('saasTenant.wechatMp.runs.detailLoading') }}</div>
          <template v-else>
            <p v-if="runItems.length === 0" class="text-center text-xs text-muted py-4">{{ $t('saasTenant.wechatMp.runs.noDetail') }}</p>
            <table v-else class="w-full text-xs">
              <thead>
                <tr class="text-muted text-left">
                  <th class="py-1.5 pr-3 font-normal">{{ $t('saasTenant.wechatMp.runs.itemHeader.articleRow') }}</th>
                  <th class="py-1.5 pr-3 font-normal">{{ $t('saasTenant.wechatMp.runs.itemHeader.action') }}</th>
                  <th class="py-1.5 pr-3 font-normal">{{ $t('saasTenant.wechatMp.runs.itemHeader.status') }}</th>
                  <th class="py-1.5 pr-3 font-normal">{{ $t('saasTenant.wechatMp.runs.itemHeader.billing') }}</th>
                  <th class="py-1.5 font-normal">{{ $t('saasTenant.wechatMp.runs.itemHeader.failReason') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in runItems" :key="item.id" class="border-t border-default">
                  <td class="py-1.5 pr-3 text-default">#{{ item.article_row_id }}</td>
                  <td class="py-1.5 pr-3 text-default">{{ actionLabel(item.action) }}</td>
                  <td class="py-1.5 pr-3">
                    <BaseBadge size="sm" :intent="itemStatusIntent(item.status)">{{ itemStatusLabel(item.status) }}</BaseBadge>
                  </td>
                  <td class="py-1.5 pr-3 text-muted">{{ item.billing_status || '-' }}</td>
                  <td class="py-1.5 text-danger-600">{{ item.error_message || '-' }}</td>
                </tr>
              </tbody>
            </table>
          </template>
        </div>
      </div>

      <!-- ==================== 文章列表 ==================== -->
      <div class="bg-surface rounded-lg border border-default p-5">
        <div class="page-toolbar flex-wrap mb-3">
          <div class="flex items-center gap-2 flex-wrap">
            <h2 class="text-base font-medium text-default">{{ $t('saasTenant.wechatMp.articles.heading') }}</h2>
            <BaseSelect v-model="articleStatusFilter" size="sm" class="w-32" @change="onArticleFilterChange()">
              <option value="">{{ $t('saasTenant.wechatMp.articles.allStatus') }}</option>
              <option value="active">active</option>
              <option value="deleted">deleted</option>
              <option value="alias">alias</option>
              <option value="unconfirmed">unconfirmed</option>
            </BaseSelect>
            <BaseSelect v-model="articleProcessingFilter" size="sm" class="w-36" @change="onFilterChange()">
              <option value="">{{ $t('saasTenant.wechatMp.articles.allProcessing') }}</option>
              <option value="pending">pending</option>
              <option value="pending_manual">{{ $t('saasTenant.wechatMp.articles.pendingManualLabel') }}</option>
              <option value="success">success</option>
              <option value="sync_failed">sync_failed</option>
              <option value="deferred">deferred</option>
            </BaseSelect>
            <BaseButton
              v-if="selectedIds.length > 0"
              size="sm"
              :disabled="enqueuing"
              @click="handleEnqueueSelected"
            >
              {{ enqueuing ? $t('saasTenant.wechatMp.articles.syncing') : $t('saasTenant.wechatMp.articles.syncToKb', { count: selectedIds.length }) }}
            </BaseButton>
          </div>
          <BaseButton intent="ghost" size="sm" @click="loadArticles()">{{ $t('common.button.refresh') }}</BaseButton>
        </div>
        <div v-if="articlesLoading" class="text-center py-8 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <BaseTable
          v-else
          :columns="articleColumns"
          :data="articles"
          row-key="id"
        >
          <template #select="{ row }">
            <input
              v-if="row.processing_status === 'pending_manual'"
              type="checkbox"
              class="w-4 h-4 rounded border-primary-200 text-primary-600"
              :checked="selectedIds.includes(row.id)"
              @click.stop="toggleSelect(row as WechatMpArticle)"
            />
          </template>
          <template #title="{ row }">
            <span class="text-default">{{ row.title || truncate(row.original_url || row.external_id, 40) }}</span>
          </template>
          <template #source_channel="{ row }">
            <BaseBadge size="sm" intent="neutral">{{ sourceLabel(row.source_channel) }}</BaseBadge>
          </template>
          <template #status="{ row }">
            <BaseBadge size="sm" :intent="articleStatusIntent(row.status)">{{ row.status }}</BaseBadge>
          </template>
          <template #processing_status="{ row }">
            <BaseBadge size="sm" :intent="processingIntent(row.processing_status)">{{ row.processing_status || '-' }}</BaseBadge>
          </template>
          <template #last_synced_at="{ row }">{{ formatTime(row.last_synced_at) }}</template>
          <template #error_message="{ row }">
            <span class="text-xs text-danger-600">{{ row.error_message || '-' }}</span>
          </template>
          <template #ops="{ row }">
            <div class="flex items-center gap-1">
              <BaseButton
                v-if="row.processing_status === 'pending_manual'"
                intent="secondary"
                size="sm"
                @click.stop="handleEnqueueSingle(row as WechatMpArticle)"
              >{{ $t('saasTenant.wechatMp.articles.ops.sync') }}</BaseButton>
              <BaseButton
                v-if="row.processing_status === 'failed' || row.processing_status === 'sync_failed'"
                intent="ghost"
                size="sm"
                @click.stop="handleRetry(row as WechatMpArticle)"
              >{{ $t('common.button.retry') }}</BaseButton>
              <BaseButton
                v-if="row.status === 'active'"
                intent="ghost"
                size="sm"
                @click.stop="handleRecheck(row as WechatMpArticle)"
              >{{ $t('saasTenant.wechatMp.articles.ops.recheck') }}</BaseButton>
            </div>
          </template>
        </BaseTable>
        <p v-if="!articlesLoading && articles.length === 0" class="text-center text-sm text-muted py-6">
          {{ $t('saasTenant.wechatMp.articles.empty') }}
        </p>
        <BasePagination
          v-if="!articlesLoading && articlesTotal > articlesPageSize"
          class="mt-3"
          :total="articlesTotal"
          v-model:current-page="articlesPage"
          :page-size="articlesPageSize"
          @update:current-page="onArticlesPageChange"
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { listChannels } from '@/api/saasTenant'
import {
  importUrls,
  getRuns,
  getRun,
  getArticles,
  retryArticle,
  recheckArticle,
  getListSession,
  enqueueManualArticles,
  type ImportUrlsResponse,
  type WechatMpRun,
  type WechatMpRunItem,
  type WechatMpArticle,
  type EnqueueResponse,
  type ListSessionStatus
} from '@/api/wechatMp'
import { useTenantAuth } from '@/composables/useTenantAuth'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t } = useI18n()
const tenantId = computed(() => route.params.tenant_id as string)

const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()

const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

const sidebarCollapsed = inject<{ value: boolean }>('sidebarCollapsed')
const toggleSidebarFn = inject<() => void>('toggleSidebar')
const localSidebarCollapsed = ref(false)
const isSidebarCollapsed = computed({
  get: () => sidebarCollapsed?.value ?? localSidebarCollapsed.value,
  set: (val: boolean) => {
    if (sidebarCollapsed) {
      sidebarCollapsed.value = val
    } else {
      localSidebarCollapsed.value = val
    }
  }
})

function handleToggleSidebar() {
  if (toggleSidebarFn) {
    toggleSidebarFn()
  } else {
    isSidebarCollapsed.value = !isSidebarCollapsed.value
  }
}

async function handleLogout() {
  await tenantLogout()
  router.push(`/t/${tenantId.value}/login`)
}

function goChannelConfig() {
  router.push(`/t/${tenantId.value}/channels`)
}

// ==================== 清单源授权状态（WP13 横幅） ====================

const listSession = ref<ListSessionStatus | null>(null)

const listBanner = computed(() => {
  const status = listSession.value?.bound ? listSession.value.status : null
  if (status === 'expiring') {
    return {
      visible: true,
      danger: false,
      text: t('saasTenant.wechatMp.banner.expiring')
    }
  }
  if (status === 'expired') {
    return {
      visible: true,
      danger: true,
      text: t('saasTenant.wechatMp.banner.expired')
    }
  }
  if (status === 'account_error') {
    return {
      visible: true,
      danger: true,
      text: t('saasTenant.wechatMp.banner.accountError')
    }
  }
  return { visible: false, danger: false, text: '' }
})

async function loadListSession() {
  try {
    listSession.value = await getListSession()
  } catch {
    listSession.value = null // 状态查询失败不打扰主流程
  }
}

// ==================== 手动挑选同步（WP13） ====================

const selectedIds = ref<number[]>([])
const enqueuing = ref(false)

function toggleSelect(row: WechatMpArticle) {
  const idx = selectedIds.value.indexOf(row.id)
  if (idx >= 0) {
    selectedIds.value.splice(idx, 1)
  } else {
    selectedIds.value.push(row.id)
  }
}

function onFilterChange() {
  selectedIds.value = []
  loadArticles(1)
}

function onArticleFilterChange() {
  loadArticles(1)
}

async function handleEnqueueSelected() {
  if (enqueuing.value) return
  if (selectedIds.value.length === 0) return
  enqueuing.value = true
  try {
    const res = await enqueueManualArticles(selectedIds.value)
    toast.success(res.message || t('saasTenant.wechatMp.toast.queued'))
    selectedIds.value = []
    await Promise.all([loadRuns(), loadArticles()])
  } catch (e) {
    toast.error(e instanceof Error ? e.message : t('saasTenant.wechatMp.toast.syncFailed'))
  } finally {
    enqueuing.value = false
  }
}

async function handleEnqueueSingle(row: WechatMpArticle) {
  enqueuing.value = true
  try {
    const res = await enqueueManualArticles([row.id])
    toast.success(res.message || t('saasTenant.wechatMp.toast.queued'))
    await Promise.all([loadRuns(), loadArticles()])
  } catch (e) {
    toast.error(e instanceof Error ? e.message : t('saasTenant.wechatMp.toast.syncFailed'))
  } finally {
    enqueuing.value = false
  }
}

// 来源标签：code -> locale key，未知 code 原样返回（业务数据不翻译）
const SOURCE_KEYS: Record<string, string> = {
  manual: 'saasTenant.wechatMp.source.manual',
  callback: 'saasTenant.wechatMp.source.callback',
  freepublish: 'saasTenant.wechatMp.source.api',
  list: 'saasTenant.wechatMp.source.list',
}

function sourceLabel(channel: string): string {
  const key = SOURCE_KEYS[channel]
  if (key) return t(key)
  return channel || '-'
}

// ==================== 公众号配置存在性（空态引导） ====================

const hasWechatMpChannel = ref(true)

async function checkChannelConfig() {
  try {
    const res = await listChannels()
    hasWechatMpChannel.value = (res.channels || []).some(ch => ch.channel_type === 'wechat_mp')
  } catch {
    // 查询失败不阻塞页面，保持默认（不显示引导）
    hasWechatMpChannel.value = true
  }
}

// ==================== 粘贴导入 ====================

const PAGE_LIMIT = 50

const importText = ref('')
const importing = ref(false)
const importResult = ref<ImportUrlsResponse | null>(null)
const importError = ref('')

const MP_HOST = 'mp.weixin.qq.com'

function normalizeForCheck(raw: string): string {
  const trimmed = raw.trim()
  if (/^https?:\/\//i.test(trimmed)) return trimmed
  return `https://${trimmed}`
}

/** 前端预校验：与后端 normalize_url 口径一致——/s/{token} 短链与 /s?__biz=..&mid=..&idx=..&sn=.. 长链。 */
function isValidMpArticleUrl(raw: string): boolean {
  try {
    const u = new URL(normalizeForCheck(raw))
    if (u.hostname !== MP_HOST) return false
    if (u.pathname.startsWith('/s/')) return true
    if (u.pathname === '/s') {
      const params = new URLSearchParams(u.search)
      return ['__biz', 'mid', 'idx', 'sn'].every(k => !!params.get(k))
    }
    return false
  } catch {
    return false
  }
}

const parsedValidUrls = computed<string[]>(() => {
  const tokens = importText.value.split(/[\s,;，；]+/).map(t => t.trim()).filter(Boolean)
  const seen = new Set<string>()
  const result: string[] = []
  for (const t of tokens) {
    if (!isValidMpArticleUrl(t)) continue
    const key = normalizeForCheck(t).toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    result.push(t)
    if (result.length >= PAGE_LIMIT) break
  }
  return result
})

const parsedInvalidCount = computed(() => {
  const tokens = importText.value.split(/[\s,;，；]+/).map(t => t.trim()).filter(Boolean)
  return tokens.filter(t => !isValidMpArticleUrl(t)).length
})

function clearImport() {
  importText.value = ''
  importResult.value = null
  importError.value = ''
}

async function handleImport() {
  if (importing.value) return
  if (parsedValidUrls.value.length === 0) return
  importing.value = true
  importError.value = ''
  importResult.value = null
  try {
    const res = await importUrls(parsedValidUrls.value)
    importResult.value = res
    importText.value = ''
    toast.success(t('saasTenant.wechatMp.import.acceptedToast', { count: res.accepted }))
    await Promise.all([loadRuns(), loadArticles()])
  } catch (e) {
    importError.value = e instanceof Error ? e.message : t('saasTenant.wechatMp.import.failed')
  } finally {
    importing.value = false
  }
}

// ==================== 运行记录 ====================

const runsLoading = ref(false)
const runs = ref<WechatMpRun[]>([])
const runsTotal = ref(0)
const runsPage = ref(1)
const runsPageSize = 20

const expandedRunId = ref<number | null>(null)
const itemsLoading = ref(false)
const runItems = ref<WechatMpRunItem[]>([])

const runColumns = computed<TableColumn[]>(() => [
  { key: 'id', label: 'Run ID', width: '90px' },
  { key: 'trigger_type', label: t('saasTenant.wechatMp.runs.column.trigger'), width: '100px' },
  { key: 'status', label: t('saasTenant.wechatMp.runs.column.status'), width: '110px' },
  { key: 'counts', label: t('saasTenant.wechatMp.runs.column.counts') },
  { key: 'created_at', label: t('saasTenant.wechatMp.runs.column.createdAt'), width: '160px' },
  { key: 'completed_at', label: t('saasTenant.wechatMp.runs.column.completedAt'), width: '160px' },
  { key: 'expand', label: '', width: '110px' }
])

async function loadRuns(page = runsPage.value) {
  runsLoading.value = true
  try {
    const res = await getRuns({ limit: runsPageSize, offset: (page - 1) * runsPageSize })
    runsPage.value = page
    runs.value = res.runs || []
    runsTotal.value = res.total
    if (expandedRunId.value && !runs.value.some(r => r.id === expandedRunId.value)) {
      expandedRunId.value = null
      runItems.value = []
    }
  } catch (e) {
    toast.warning(e instanceof Error ? e.message : t('saasTenant.wechatMp.runs.loadFailed'))
  } finally {
    runsLoading.value = false
  }
}

async function toggleRunDetail(row: Record<string, any>) {
  const run = row as WechatMpRun
  if (expandedRunId.value === run.id) {
    expandedRunId.value = null
    runItems.value = []
    return
  }
  expandedRunId.value = run.id
  itemsLoading.value = true
  runItems.value = []
  try {
    const res = await getRun(run.id)
    runItems.value = res.items || []
  } catch (e) {
    toast.warning(e instanceof Error ? e.message : t('saasTenant.wechatMp.runs.detailLoadFailed'))
    expandedRunId.value = null
  } finally {
    itemsLoading.value = false
  }
}

// ==================== 文章列表 ====================

const articlesLoading = ref(false)
const articles = ref<WechatMpArticle[]>([])
const articlesTotal = ref(0)
const articlesPage = ref(1)
const articlesPageSize = 20
const articleStatusFilter = ref('')
const articleProcessingFilter = ref('')

const articleColumns = computed<TableColumn[]>(() => [
  { key: 'select', label: '', width: '44px' },
  { key: 'title', label: t('saasTenant.wechatMp.articles.column.title') },
  { key: 'source_channel', label: t('saasTenant.wechatMp.articles.column.source'), width: '90px' },
  { key: 'status', label: t('saasTenant.wechatMp.articles.column.status'), width: '90px' },
  { key: 'processing_status', label: t('saasTenant.wechatMp.articles.column.processingStatus'), width: '120px' },
  { key: 'last_synced_at', label: t('saasTenant.wechatMp.articles.column.lastSynced'), width: '160px' },
  { key: 'error_message', label: t('saasTenant.wechatMp.articles.column.failReason') },
  { key: 'ops', label: t('common.table.actions'), width: '170px' }
])

async function loadArticles(page = articlesPage.value) {
  articlesLoading.value = true
  try {
    const res = await getArticles({
      status: articleStatusFilter.value || undefined,
      processing_status: articleProcessingFilter.value || undefined,
      limit: articlesPageSize,
      offset: (page - 1) * articlesPageSize
    })
    articlesPage.value = page
    articles.value = res.articles || []
    articlesTotal.value = res.total
  } catch (e) {
    toast.warning(e instanceof Error ? e.message : t('saasTenant.wechatMp.articles.loadFailed'))
  } finally {
    articlesLoading.value = false
  }
}

function onArticlesPageChange(page: number) {
  selectedIds.value = []
  loadArticles(page)
}

async function handleRetry(row: WechatMpArticle) {
  try {
    const res: EnqueueResponse = await retryArticle(row.id)
    toast.success(res.message || t('saasTenant.wechatMp.toast.requeued'))
    await Promise.all([loadRuns(), loadArticles()])
  } catch (e) {
    toast.error(e instanceof Error ? e.message : t('saasTenant.wechatMp.toast.retryFailed'))
  }
}

async function handleRecheck(row: WechatMpArticle) {
  try {
    const res: EnqueueResponse = await recheckArticle(row.id)
    toast.success(res.message || t('saasTenant.wechatMp.toast.recheckQueued'))
    await loadRuns()
  } catch (e) {
    toast.error(e instanceof Error ? e.message : t('saasTenant.wechatMp.toast.recheckFailed'))
  }
}

// ==================== 展示辅助 ====================

function truncate(text: string, max = 60): string {
  if (!text) return ''
  return text.length > max ? text.slice(0, max) + '...' : text
}

function formatTime(value: string | null): string {
  if (!value) return '-'
  return value.replace('T', ' ').slice(0, 19)
}

// 状态标签：code -> locale key，未知 code 原样返回（业务数据不翻译）
const RUN_STATUS_KEYS: Record<string, string> = {
  queued: 'saasTenant.wechatMp.runStatus.queued',
  running: 'saasTenant.wechatMp.runStatus.running',
  success: 'saasTenant.wechatMp.runStatus.success',
  partial_failed: 'saasTenant.wechatMp.runStatus.partialFailed',
  failed: 'saasTenant.wechatMp.runStatus.failed',
  skipped_no_credit: 'saasTenant.wechatMp.runStatus.skippedNoCredit',
  interrupted: 'saasTenant.wechatMp.runStatus.interrupted'
}

function runStatusLabel(status: string): string {
  const key = RUN_STATUS_KEYS[status]
  return key ? t(key) : status
}

function runStatusIntent(status: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  switch (status) {
    case 'success': return 'success'
    case 'running': return 'primary'
    case 'queued': return 'info'
    case 'partial_failed':
    case 'skipped_no_credit': return 'warning'
    case 'failed':
    case 'interrupted': return 'danger'
    default: return 'neutral'
  }
}

const TRIGGER_KEYS: Record<string, string> = {
  manual: 'saasTenant.wechatMp.trigger.manual',
  callback: 'saasTenant.wechatMp.trigger.callback',
  retry: 'saasTenant.wechatMp.trigger.retry',
  recheck: 'saasTenant.wechatMp.trigger.recheck',
  scheduled: 'saasTenant.wechatMp.trigger.scheduled',
  list_sync: 'saasTenant.wechatMp.trigger.listSync',
  agent: 'saasTenant.wechatMp.trigger.agent'
}

function triggerLabel(trigger: string): string {
  const key = TRIGGER_KEYS[trigger]
  return key ? t(key) : trigger
}

const ITEM_STATUS_KEYS: Record<string, string> = {
  pending: 'saasTenant.wechatMp.itemStatus.pending',
  running: 'saasTenant.wechatMp.itemStatus.running',
  success: 'saasTenant.wechatMp.itemStatus.success',
  failed: 'saasTenant.wechatMp.itemStatus.failed',
  skipped: 'saasTenant.wechatMp.itemStatus.skipped',
  deferred: 'saasTenant.wechatMp.itemStatus.deferred',
  interrupted: 'saasTenant.wechatMp.itemStatus.interrupted'
}

function itemStatusLabel(status: string | null): string {
  const key = ITEM_STATUS_KEYS[status || '']
  if (key) return t(key)
  return status || '-'
}

function itemStatusIntent(status: string | null): 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  switch (status) {
    case 'success': return 'success'
    case 'running': return 'primary'
    case 'pending': return 'info'
    case 'skipped':
    case 'deferred': return 'warning'
    case 'failed':
    case 'interrupted': return 'danger'
    default: return 'neutral'
  }
}

const ACTION_KEYS: Record<string, string> = {
  new: 'saasTenant.wechatMp.action.new',
  update: 'saasTenant.wechatMp.action.update',
  delete: 'saasTenant.wechatMp.action.delete',
  restore: 'saasTenant.wechatMp.action.restore',
  check: 'saasTenant.wechatMp.action.check'
}

function actionLabel(action: string | null): string {
  const key = ACTION_KEYS[action || '']
  if (key) return t(key)
  return action || t('saasTenant.wechatMp.action.default')
}

function articleStatusIntent(status: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  switch (status) {
    case 'active': return 'success'
    case 'deleted': return 'danger'
    case 'unconfirmed':
    case 'missing': return 'warning'
    default: return 'neutral'
  }
}

function processingIntent(status: string): 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  switch (status) {
    case 'success': return 'success'
    case 'pending': return 'info'
    case 'pending_manual': return 'warning'
    case 'deferred': return 'warning'
    case 'sync_failed': return 'danger'
    default: return 'neutral'
  }
}

onMounted(async () => {
  await Promise.all([checkChannelConfig(), loadRuns(), loadArticles(), loadListSession()])
})
</script>
