<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <main class="flex-1 flex overflow-hidden">
      <div class="flex-1 flex flex-col min-w-0">
        <AppHeader
          :title="$t('knowledge.tdoc.title')"
          :is-logged-in="effectiveIsLoggedIn"
          :user="effectiveUser"
          @toggle-sidebar="handleToggleSidebar"
          @logout="handleLogout"
        >
          <template #menu-items="{ closeMenu }">
            <button class="block w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="goKnowledge(); closeMenu()">{{ $t('knowledge.tdoc.backToKnowledge') }}</button>
          </template>
        </AppHeader>

        <div class="flex-1 overflow-y-auto p-6">
          <!-- 授权卡片 -->
          <div class="bg-white rounded-xl border border-default p-5 mb-4 flex items-center justify-between">
            <div class="min-w-0">
              <div class="flex items-center gap-2">
                <span class="text-sm font-medium text-default">{{ $t('knowledge.tdoc.account') }}</span>
                <BaseBadge v-if="authStatus?.bound" :intent="authStatus.status === 'active' ? 'success' : 'warning'">
                  {{ authStatus.status === 'active' ? $t('knowledge.tdoc.boundActive') : $t('knowledge.tdoc.boundExpired') }}
                </BaseBadge>
                <BaseBadge v-else intent="neutral">{{ $t('knowledge.tdoc.unbound') }}</BaseBadge>
                <BaseBadge v-if="authStatus?.bound && authStatus?.auth_type === 'oauth'" intent="info">{{ $t('knowledge.tdoc.oauthBadge') }}</BaseBadge>
              </div>
              <p v-if="authStatus?.bound" class="text-xs text-muted mt-1 truncate">
                <template v-if="authStatus?.nick">{{ authStatus.nick }}　</template>
                {{ $t('knowledge.tdoc.credentialsLine', { clientId: authStatus.client_id_masked, openId: authStatus.open_id_masked }) }}
              </p>
              <p v-else class="text-xs text-muted mt-1">{{ $t('knowledge.tdoc.authHint') }}</p>
            </div>
            <div class="flex gap-2 flex-shrink-0">
              <BaseButton v-if="authStatus?.oauth_enabled" :disabled="isStartingOAuth" size="sm" @click="handleStartOAuth">
                {{ isStartingOAuth ? $t('knowledge.tdoc.redirecting') : $t('knowledge.tdoc.authorize') }}
              </BaseButton>
              <BaseButton v-if="authStatus?.bound" size="sm" intent="secondary" @click="openBindModal">{{ $t('knowledge.tdoc.updateCredentials') }}</BaseButton>
              <BaseButton v-if="authStatus?.bound" size="sm" intent="danger-ghost" :disabled="unbinding" @click="handleUnbind">{{ $t('knowledge.tdoc.unbind') }}</BaseButton>
              <BaseButton v-else size="sm" intent="secondary" @click="openBindModal">{{ $t('knowledge.tdoc.manualBind') }}</BaseButton>
            </div>
          </div>

          <!-- 操作行 -->
          <div class="page-toolbar mb-3">
            <div class="page-toolbar-left">
              <BaseButton :disabled="!authStatus?.bound" @click="openFileModal">{{ $t('knowledge.tdoc.importFromTdoc') }}</BaseButton>
            </div>
          </div>

          <!-- 批次列表 -->
          <div class="bg-white rounded-xl border border-default p-4">
            <div v-if="isLoadingBatches" class="flex items-center justify-center py-12">
              <span class="text-sm text-muted">{{ $t('common.state.loading') }}</span>
            </div>
            <div v-else-if="batches.length === 0" class="empty-state py-12">
              <p class="text-sm text-muted">{{ $t('knowledge.tdoc.noBatches') }}</p>
            </div>
            <template v-else>
              <div class="table-scroll-wrapper">
                <BaseTable :columns="batchColumns" :data="batches" row-key="batch_id" table-fixed>
                  <template #status="{ row }">
                    <BaseBadge :intent="batchStatusIntent(row.status)">{{ batchStatusLabel(row.status) }}</BaseBadge>
                  </template>
                  <template #progress="{ row }">
                    <span class="text-sm text-default">
                      {{ $t('knowledge.tdoc.progressLine', { success: row.success_count, fail: row.fail_count, skip: row.skip_count, total: row.total_count }) }}
                    </span>
                  </template>
                  <template #created_at="{ row }">
                    <span class="text-sm text-default">{{ formatTime(row.created_at) }}</span>
                  </template>
                  <template #actions="{ row }">
                    <div class="flex justify-center gap-1">
                      <BaseButton size="sm" intent="ghost" class="text-xs whitespace-nowrap" @click="openBatchDetail(row as TdocImportBatch)">{{ $t('common.button.detail') }}</BaseButton>
                      <BaseButton
                        v-if="row.fail_count > 0 && row.status !== 'running'"
                        size="sm" intent="ghost" class="text-xs whitespace-nowrap"
                        :disabled="retryingBatch"
                        @click="handleRetry(row as TdocImportBatch)"
                      >{{ $t('knowledge.tdoc.retry') }}</BaseButton>
                    </div>
                  </template>
                </BaseTable>
              </div>
              <div class="mt-3 flex justify-center">
                <BasePagination
                  v-model:currentPage="currentPage"
                  :total="total"
                  :page-size="pageSize"
                  @change="loadBatches"
                />
              </div>
            </template>
          </div>
        </div>
      </div>
    </main>

    <!-- 绑定凭据弹框 -->
    <BaseModal v-model="showBindModal" :title="$t('knowledge.tdoc.bindModalTitle')" size="md">
      <div class="modal-form">
        <div class="form-field">
          <label class="form-label">Client ID <span class="form-required">*</span></label>
          <BaseInput v-model="bindForm.client_id" :placeholder="$t('knowledge.tdoc.clientIdPlaceholder')" :state="bindErrors.client_id ? 'error' : 'default'" />
        </div>
        <div class="form-field">
          <label class="form-label">Access Token <span class="form-required">*</span></label>
          <BaseInput v-model="bindForm.access_token" type="password" :placeholder="$t('knowledge.tdoc.tokenPlaceholder')" :state="bindErrors.access_token ? 'error' : 'default'" />
        </div>
        <div class="form-field">
          <label class="form-label">Open ID <span class="form-required">*</span></label>
          <BaseInput v-model="bindForm.open_id" :placeholder="$t('knowledge.tdoc.openIdPlaceholder')" :state="bindErrors.open_id ? 'error' : 'default'" />
        </div>
        <p class="text-xs text-muted">{{ $t('knowledge.tdoc.credentialsEncrypted') }}</p>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showBindModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="isSavingAuth" @click="handleSaveAuth">{{ isSavingAuth ? $t('common.state.saving') : $t('common.button.save') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 文件选择弹框 -->
    <BaseModal v-model="showFileModal" :title="$t('knowledge.tdoc.importFromTdoc')" size="lgx" :close-on-overlay="false">
      <div class="flex flex-col gap-3 min-h-[400px]">
        <!-- 面包屑 -->
        <div class="flex items-center gap-1 text-sm flex-wrap">
          <button class="text-primary-600 hover:underline" @click="navigateFolder(null)">{{ $t('knowledge.tdoc.rootFolder') }}</button>
          <template v-for="(crumb, i) in folderCrumbs" :key="crumb.file_id">
            <span class="text-muted">/</span>
            <button
              :class="i === folderCrumbs.length - 1 ? 'text-default font-medium' : 'text-primary-600 hover:underline'"
              @click="navigateFolder(i)"
            >{{ crumb.title }}</button>
          </template>
        </div>

        <div v-if="isLoadingFiles" class="flex items-center justify-center py-16">
          <span class="text-sm text-muted">{{ $t('common.state.loading') }}</span>
        </div>
        <p v-else-if="fileError" class="text-sm text-danger-500 py-8 text-center">{{ fileError }}</p>
        <div v-else-if="files.length === 0" class="empty-state py-16">
          <p class="text-sm text-muted">{{ $t('knowledge.tdoc.noFiles') }}</p>
        </div>
        <div v-else>
          <!-- 列头：文件名 / 类型 / 修改时间 -->
          <div class="flex items-center gap-3 px-3 pb-1 text-xs text-muted">
            <span class="flex-1 min-w-0">{{ $t('knowledge.tdoc.columnTitle') }}</span>
            <span class="w-16 text-right flex-shrink-0">{{ $t('knowledge.tdoc.columnType') }}</span>
            <span class="w-44 text-right flex-shrink-0">{{ $t('knowledge.tdoc.columnModified') }}</span>
          </div>
          <div class="border border-default rounded-lg overflow-y-auto max-h-[55vh]">
            <div
              v-for="f in files"
              :key="f.file_id"
              class="flex items-center gap-3 px-3 py-2 border-b border-default last:border-b-0 hover:bg-surface-hover"
            >
              <input
                type="checkbox"
                class="table-checkbox flex-shrink-0"
                :disabled="!isImportable(f)"
                :checked="selectedFileIds.has(f.file_id)"
                @change="toggleFileSelect(f)"
              />
              <span
                v-if="f.type === 'folder'"
                class="flex-1 min-w-0 truncate text-sm text-primary-600 cursor-pointer hover:underline"
                :title="$t('knowledge.tdoc.enterFolderTitle', { name: f.title || $t('knowledge.tdoc.unnamed') })"
                @click="enterFolder(f)"
              >{{ f.title || $t('knowledge.tdoc.unnamed') }}</span>
              <span v-else class="flex-1 min-w-0 truncate text-sm text-default" :title="f.title">{{ f.title || $t('knowledge.tdoc.unnamed') }}</span>
              <BaseBadge v-if="f.type === 'folder'" intent="neutral">{{ $t('knowledge.tdoc.folder') }}</BaseBadge>
              <BaseBadge v-else-if="!isImportable(f)" intent="neutral">{{ $t('knowledge.tdoc.notSupported') }}</BaseBadge>
              <BaseBadge v-else-if="f.unchanged" intent="info">{{ $t('knowledge.tdoc.unchangedSkip') }}</BaseBadge>
              <BaseBadge v-else-if="f.imported" intent="warning">{{ $t('knowledge.tdoc.importedOverwrite') }}</BaseBadge>
              <span class="text-xs text-muted w-16 text-right flex-shrink-0">{{ docTypeLabel(f.type) }}</span>
              <span class="text-xs text-muted w-44 text-right flex-shrink-0">{{ formatModifyTime(f.last_modify_time) }}</span>
            </div>
          </div>
        </div>

        <label class="flex items-start gap-2 mt-3 cursor-pointer">
          <input type="checkbox" class="table-checkbox mt-0.5" v-model="keepOriginal" />
          <span class="text-sm text-default">{{ $t('knowledge.tdoc.keepOriginalLabel') }}
            <span class="block text-xs text-muted">{{ $t('knowledge.tdoc.keepOriginalHint') }}</span>
          </span>
        </label>

        <div class="flex items-center justify-between text-xs text-muted mt-2">
          <span>{{ $t('knowledge.tdoc.selectedCount', { n: selectableSelectedCount, m: skippedSelectedCount }) }}</span>
          <button v-if="filesNext !== null" class="text-primary-600 hover:underline" :disabled="isLoadingFiles" @click="loadMoreFiles">{{ $t('knowledge.tdoc.loadMore') }}</button>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showFileModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="selectableSelectedCount === 0 || isCreating" @click="handleCreateImport">
          {{ isCreating ? $t('knowledge.tdoc.creating') : $t('knowledge.tdoc.createTask', { n: selectableSelectedCount }) }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- 批次详情弹框 -->
    <BaseModal v-model="showDetailModal" :title="$t('knowledge.tdoc.detailTitle', { id: detailBatch?.batch_id || '' })" size="lg">
      <template v-if="detailBatch">
        <div class="flex items-center gap-3 mb-4">
          <BaseBadge :intent="batchStatusIntent(detailBatch.status)">{{ batchStatusLabel(detailBatch.status) }}</BaseBadge>
          <span class="text-sm text-muted">
            {{ $t('knowledge.tdoc.progressLine', { success: detailBatch.success_count, fail: detailBatch.fail_count, skip: detailBatch.skip_count, total: detailBatch.total_count }) }}
          </span>
        </div>
        <p v-if="detailBatch.error_message" class="text-sm text-danger-500 mb-4">{{ detailBatch.error_message }}</p>
        <div v-if="isLoadingDetail" class="text-center py-8 text-sm text-muted">{{ $t('common.state.loading') }}</div>
        <div v-else class="table-scroll-wrapper">
          <BaseTable :columns="itemColumns" :data="detailItems" row-key="id" table-fixed>
            <template #status="{ row }">
              <BaseBadge :intent="itemStatusIntent(row.status)">{{ itemStatusLabel(row.status) }}</BaseBadge>
            </template>
            <template #error_message="{ row }">
              <span class="text-xs text-danger-500 break-all whitespace-normal">{{ row.error_message || '-' }}</span>
            </template>
          </BaseTable>
        </div>
      </template>
      <template #footer>
        <BaseButton intent="secondary" @click="showDetailModal = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import type { TdocAuthStatus, TdocFileItem, TdocImportBatch, TdocImportItem } from '@/api/tdoc'
import {
  createTdocImport,
  deleteTdocAuth,
  getTdocAuthStatus,
  getTdocImport,
  listTdocFiles,
  listTdocImports,
  retryTdocImport,
  saveTdocAuth,
  startTdocOAuth
} from '@/api/tdoc'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t, locale } = useI18n()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar', () => {})

const effectiveIsLoggedIn = tenantIsLoggedIn
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

function handleToggleSidebar() {
  toggleSidebarFn()
}

function goKnowledge() {
  const tid = route.params.tenant_id
  router.push(`/t/${tid}/knowledge`)
}

async function handleLogout() {
  await tenantLogout()
  router.push('/')
}

// ========== 授权状态 ==========
const authStatus = ref<TdocAuthStatus | null>(null)
const showBindModal = ref(false)
const isSavingAuth = ref(false)
const bindForm = ref({ client_id: '', access_token: '', open_id: '' })
const bindErrors = ref({ client_id: false, access_token: false, open_id: false })

async function loadAuthStatus() {
  try {
    authStatus.value = await getTdocAuthStatus()
  } catch (e: any) {
    console.error('前端日志：获取腾讯文档绑定状态失败', e)
  }
}

// ========== OAuth 授权流 ==========
const isStartingOAuth = ref(false)

async function handleStartOAuth() {
  if (isStartingOAuth.value) return
  isStartingOAuth.value = true
  try {
    const result = await startTdocOAuth()
    if (result.success && result.authorize_url) {
      // 整页跳转腾讯文档授权页（回调 302 返回本页带 tdoc_auth 参数）
      window.location.href = result.authorize_url
      return
    }
    toast.error(result.detail || t('knowledge.tdoc.toast.oauthStartFailed'))
  } catch (e: any) {
    toast.error(e.message || t('knowledge.tdoc.toast.oauthStartFailed'))
  } finally {
    isStartingOAuth.value = false
  }
}

/** 回调 302 带回 ?tdoc_auth=success|failed&reason=...，展示结果并清理 URL */
function consumeOAuthCallbackParam() {
  const result = route.query.tdoc_auth as string | undefined
  if (!result) return
  const reason = (route.query.reason as string | undefined) || ''
  if (result === 'success') {
    toast.success(t('knowledge.tdoc.toast.oauthSuccess'))
  } else {
    toast.error(reason ? t('knowledge.tdoc.toast.oauthFailedWithReason', { reason }) : t('knowledge.tdoc.toast.oauthFailed'))
  }
  router.replace({ query: { ...route.query, tdoc_auth: undefined, reason: undefined } })
}

function openBindModal() {
  bindForm.value = { client_id: '', access_token: '', open_id: '' }
  bindErrors.value = { client_id: false, access_token: false, open_id: false }
  showBindModal.value = true
}

async function handleSaveAuth() {
  if (isSavingAuth.value) return
  const form = bindForm.value
  bindErrors.value = {
    client_id: !form.client_id.trim(),
    access_token: !form.access_token.trim(),
    open_id: !form.open_id.trim()
  }
  if (bindErrors.value.client_id || bindErrors.value.access_token || bindErrors.value.open_id) {
    alert(t('knowledge.tdoc.toast.credentialsIncomplete'))
    return
  }
  isSavingAuth.value = true
  try {
    const result = await saveTdocAuth({
      client_id: form.client_id.trim(),
      access_token: form.access_token.trim(),
      open_id: form.open_id.trim()
    })
    if (result.success) {
      authStatus.value = result
      showBindModal.value = false
      toast.success(t('knowledge.tdoc.toast.credentialsSaved'))
    } else {
      toast.error(result.error || t('knowledge.tdoc.toast.credentialsSaveFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.tdoc.toast.credentialsSaveFailed'))
  } finally {
    isSavingAuth.value = false
  }
}

const unbinding = ref(false)
async function handleUnbind() {
  if (unbinding.value) return
  if (!confirm(t('knowledge.tdoc.toast.unbindConfirm'))) return
  unbinding.value = true
  try {
    const result = await deleteTdocAuth()
    if (result.success) {
      await loadAuthStatus()
      toast.success(t('knowledge.tdoc.toast.unbound'))
    } else {
      toast.error(t('knowledge.tdoc.toast.unbindFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.tdoc.toast.unbindFailed'))
  } finally {
    unbinding.value = false
  }
}

// ========== 文件选择 ==========
const showFileModal = ref(false)
const isLoadingFiles = ref(false)
const fileError = ref('')
const files = ref<TdocFileItem[]>([])
const filesNext = ref<number | null>(null)
const currentFolderId = ref('')
const folderCrumbs = ref<TdocFileItem[]>([])
const selectedFileIds = ref<Set<string>>(new Set())
const isCreating = ref(false)
// 批次级「同时保留 Word 原件」：在线文档额外导出 DOCX 作附件（每篇多耗 1 次导出配额）
const keepOriginal = ref(false)

// 可导入的文档类型（后端 SUPPORTED_DOC_TYPES 同步：doc 在线文档 / sheet 表格 / pdf）
const IMPORTABLE_TYPES = new Set(['doc', 'sheet', 'pdf'])

function isImportable(f: TdocFileItem): boolean {
  return IMPORTABLE_TYPES.has(f.type)
}

// 文档类型 i18n key 映射（knowledge.tdoc.docType.*）
const DOC_TYPE_KEYS: Record<string, string> = {
  doc: 'doc',
  sheet: 'sheet',
  slide: 'slide',
  file: 'file',
  pdf: 'pdf'
}

function docTypeLabel(v: string): string {
  const key = DOC_TYPE_KEYS[v]
  return key ? t(`knowledge.tdoc.docType.${key}`) : (v || '-')
}

function openFileModal() {
  folderCrumbs.value = []
  currentFolderId.value = ''
  files.value = []
  filesNext.value = null
  selectedFileIds.value = new Set()
  fileError.value = ''
  showFileModal.value = true
  loadFiles('')
}

async function loadFiles(folderId: string, start = 0, append = false) {
  isLoadingFiles.value = true
  fileError.value = ''
  try {
    const result = await listTdocFiles(folderId, start)
    if (result.success) {
      files.value = append ? [...files.value, ...result.items] : result.items
      filesNext.value = result.next
      currentFolderId.value = folderId
    } else {
      fileError.value = result.error || result.detail || t('knowledge.tdoc.toast.dirLoadFailed')
    }
  } catch (e: any) {
    fileError.value = e.message || t('knowledge.tdoc.toast.dirLoadFailed')
  } finally {
    isLoadingFiles.value = false
  }
}

function navigateFolder(index: number | null) {
  if (index === null) {
    folderCrumbs.value = []
    selectedFileIds.value = new Set()
    loadFiles('')
    return
  }
  const crumb = folderCrumbs.value[index]
  if (!crumb) return
  folderCrumbs.value = folderCrumbs.value.slice(0, index + 1)
  selectedFileIds.value = new Set()
  loadFiles(crumb.file_id)
}

function enterFolder(f: TdocFileItem) {
  const targetId = f.content_id || f.file_id
  folderCrumbs.value = [...folderCrumbs.value, { ...f, file_id: targetId }]
  selectedFileIds.value = new Set()
  loadFiles(targetId)
}

function loadMoreFiles() {
  if (filesNext.value === null) return
  loadFiles(currentFolderId.value, filesNext.value, true)
}

function toggleFileSelect(f: TdocFileItem) {
  const next = new Set(selectedFileIds.value)
  if (next.has(f.file_id)) {
    next.delete(f.file_id)
  } else {
    next.add(f.file_id)
  }
  selectedFileIds.value = next
}

const selectableSelectedCount = computed(() => {
  return files.value.filter(f => selectedFileIds.value.has(f.file_id) && isImportable(f)).length
})

const skippedSelectedCount = computed(() => {
  return files.value.filter(f => selectedFileIds.value.has(f.file_id) && isImportable(f) && f.unchanged).length
})

async function handleCreateImport() {
  if (isCreating.value) return
  const selected = files.value.filter(f => selectedFileIds.value.has(f.file_id) && isImportable(f))
  if (selected.length === 0) return
  isCreating.value = true
  try {
    const result = await createTdocImport(selected.map(f => ({
      file_id: f.content_id || f.file_id,
      title: f.title,
      doc_type: f.type,
      last_modify_time: f.last_modify_time
    })), keepOriginal.value)
    if (result.success) {
      toast.success(result.skipped
        ? t('knowledge.tdoc.toast.importCreatedSkipped', { n: result.queued || 0, skipped: result.skipped })
        : t('knowledge.tdoc.toast.importCreated', { n: result.queued || 0 }))
      showFileModal.value = false
      currentPage.value = 1
      await loadBatches()
    } else {
      toast.error(result.error || result.detail || t('knowledge.tdoc.toast.createImportFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.tdoc.toast.createImportFailed'))
  } finally {
    isCreating.value = false
  }
}

// ========== 批次列表 ==========
const batches = ref<TdocImportBatch[]>([])
const isLoadingBatches = ref(false)
const currentPage = ref(1)
const pageSize = ref(20)
const total = ref(0)

const batchColumns = computed(() => [
  { key: 'batch_id', label: t('knowledge.tdoc.batchColumn.batchId'), width: '200px' },
  { key: 'status', label: t('knowledge.tdoc.batchColumn.status'), width: '110px' },
  { key: 'progress', label: t('knowledge.tdoc.batchColumn.progress'), width: '280px' },
  { key: 'created_at', label: t('knowledge.tdoc.batchColumn.createdAt'), width: '170px' },
  { key: 'actions', label: t('common.table.actions'), width: '120px', thAlign: 'center' as const }
])

function formatTime(s: string | null | undefined): string {
  if (!s) return '-'
  // 时间本地化展示按当前 UI 语言（§9：Intl 走前端 locale，不动后端）
  return new Date(s).toLocaleString(locale.value, { hour12: false })
}

function formatModifyTime(t: number | null | undefined): string {
  if (!t || t <= 0) return '-'
  // 腾讯文档 API 的 lastModifyTime 未明确秒/毫秒口径，按量级自适应（>1e12 视为毫秒）
  const ms = t > 1e12 ? t : t * 1000
  return new Date(ms).toLocaleString(locale.value, { hour12: false })
}

// 批次状态 i18n key 映射（knowledge.tdoc.batchStatus.*）
const BATCH_STATUS_KEYS: Record<string, string> = {
  queued: 'queued', running: 'running', succeeded: 'succeeded', partial: 'partial', failed: 'failed'
}

function batchStatusLabel(s: string): string {
  return BATCH_STATUS_KEYS[s] ? t(`knowledge.tdoc.batchStatus.${s}`) : s
}

function batchStatusIntent(s: string): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  const map: Record<string, any> = {
    queued: 'info', running: 'info', succeeded: 'success', partial: 'warning', failed: 'danger'
  }
  return map[s] || 'neutral'
}

// 条目状态 i18n key 映射（knowledge.tdoc.itemStatus.*）
const ITEM_STATUS_KEYS: Record<string, string> = {
  pending: 'pending', running: 'running', succeeded: 'succeeded', failed: 'failed', skipped: 'skipped'
}

function itemStatusLabel(s: string): string {
  return ITEM_STATUS_KEYS[s] ? t(`knowledge.tdoc.itemStatus.${s}`) : s
}

function itemStatusIntent(s: string): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  const map: Record<string, any> = {
    pending: 'neutral', running: 'info', succeeded: 'success', failed: 'danger', skipped: 'warning'
  }
  return map[s] || 'neutral'
}

async function loadBatches() {
  isLoadingBatches.value = true
  try {
    const result = await listTdocImports(currentPage.value, pageSize.value)
    if (result.success) {
      batches.value = result.items
      total.value = result.total
    }
  } catch (e: any) {
    console.error('前端日志：加载导入批次失败', e)
  } finally {
    isLoadingBatches.value = false
  }
}

// ========== 批次详情 ==========
const showDetailModal = ref(false)
const detailBatch = ref<TdocImportBatch | null>(null)
const detailItems = ref<TdocImportItem[]>([])
const isLoadingDetail = ref(false)

const itemColumns = computed(() => [
  { key: 'title', label: t('knowledge.tdoc.itemColumn.title'), width: '240px' },
  { key: 'status', label: t('knowledge.tdoc.itemColumn.status'), width: '90px' },
  { key: 'retry_count', label: t('knowledge.tdoc.itemColumn.retryCount'), width: '80px' },
  { key: 'error_message', label: t('knowledge.tdoc.itemColumn.errorMessage') }
])

async function openBatchDetail(row: TdocImportBatch) {
  detailBatch.value = row
  detailItems.value = []
  showDetailModal.value = true
  await refreshBatchDetail(row.batch_id)
}

async function refreshBatchDetail(batchId: string) {
  isLoadingDetail.value = true
  try {
    const result = await getTdocImport(batchId)
    if (result.success) {
      detailBatch.value = result.batch
      detailItems.value = result.items
    }
  } catch (e: any) {
    console.error('前端日志：加载批次详情失败', e)
  } finally {
    isLoadingDetail.value = false
  }
}

const retryingBatch = ref(false)
async function handleRetry(row: TdocImportBatch) {
  if (retryingBatch.value) return
  retryingBatch.value = true
  try {
    const result = await retryTdocImport(row.batch_id)
    if (result.success) {
      toast.success(t('knowledge.tdoc.toast.retryReset', { n: result.reset_count || 0 }))
      await loadBatches()
    } else {
      toast.error(result.error || t('knowledge.tdoc.toast.retryFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.tdoc.toast.retryFailed'))
  } finally {
    retryingBatch.value = false
  }
}

// ========== 进行中批次轮询（2s） ==========
let pollTimer: ReturnType<typeof setInterval> | null = null

function startPollingIfNeeded() {
  const hasActive = batches.value.some(b => b.status === 'queued' || b.status === 'running')
  if (hasActive && pollTimer === null) {
    pollTimer = setInterval(async () => {
      try {
        const result = await listTdocImports(currentPage.value, pageSize.value)
        if (result.success) {
          batches.value = result.items
          total.value = result.total
          if (!result.items.some(b => b.status === 'queued' || b.status === 'running')) {
            stopPolling()
            loadAuthStatus()
          }
          if (showDetailModal.value && detailBatch.value) {
            const current = result.items.find(b => b.batch_id === detailBatch.value!.batch_id)
            if (current) {
              detailBatch.value = current
              const detail = await getTdocImport(current.batch_id)
              if (detail.success) detailItems.value = detail.items
            }
          }
        }
      } catch (e) {
        console.error('前端日志：轮询导入进度失败', e)
      }
    }, 2000)
  }
}

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

watch(batches, () => startPollingIfNeeded())

onMounted(async () => {
  consumeOAuthCallbackParam()
  await Promise.all([loadAuthStatus(), loadBatches()])
})

onBeforeUnmount(() => stopPolling())
</script>
