<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <main class="flex-1 flex overflow-hidden">
      <div class="flex-1 flex flex-col min-w-0">
        <AppHeader
          :title="$t('knowledge.lxkb.title')"
          :is-logged-in="effectiveIsLoggedIn"
          :user="effectiveUser"
          @toggle-sidebar="handleToggleSidebar"
          @logout="handleLogout"
        >
          <template #menu-items="{ closeMenu }">
            <button class="block w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="goKnowledge(); closeMenu()">{{ $t('knowledge.lxkb.backToKnowledge') }}</button>
          </template>
        </AppHeader>

        <div class="flex-1 overflow-y-auto p-6">
          <!-- 凭据卡片 -->
          <div class="bg-white rounded-xl border border-default p-5 mb-4 flex items-center justify-between">
            <div class="min-w-0">
              <div class="flex items-center gap-2">
                <span class="text-sm font-medium text-default">{{ $t('knowledge.lxkb.account') }}</span>
                <BaseBadge v-if="authStatus?.bound" :intent="authStatus.status === 'active' ? 'success' : 'warning'">
                  {{ authStatus.status === 'active' ? $t('knowledge.lxkb.boundActive') : $t('knowledge.lxkb.boundExpired') }}
                </BaseBadge>
                <BaseBadge v-else intent="neutral">{{ $t('knowledge.lxkb.unbound') }}</BaseBadge>
              </div>
              <p v-if="authStatus?.bound" class="text-xs text-muted mt-1 truncate">
                {{ $t('knowledge.lxkb.credentialsLine', { appKey: authStatus.app_key_masked }) }}
              </p>
              <p v-else class="text-xs text-muted mt-1">{{ $t('knowledge.lxkb.authHint') }}</p>
              <p v-if="!isTenantAdmin" class="text-xs text-muted mt-0.5">{{ $t('knowledge.lxkb.adminOnlyHint') }}</p>
            </div>
            <div class="flex gap-2 flex-shrink-0">
              <BaseButton v-if="authStatus?.bound && isTenantAdmin" size="sm" intent="secondary" @click="openBindModal">{{ $t('knowledge.lxkb.updateCredentials') }}</BaseButton>
              <BaseButton v-if="authStatus?.bound && isTenantAdmin" size="sm" intent="danger-ghost" :disabled="unbinding" @click="handleUnbind">{{ $t('knowledge.lxkb.unbind') }}</BaseButton>
              <BaseButton v-else-if="isTenantAdmin" size="sm" intent="secondary" @click="openBindModal">{{ $t('knowledge.lxkb.manualBind') }}</BaseButton>
            </div>
          </div>

          <!-- 操作行 -->
          <div class="page-toolbar mb-3">
            <div class="page-toolbar-left">
              <BaseButton :disabled="!authStatus?.bound" @click="openBrowseModal">{{ $t('knowledge.lxkb.importFromLxkb') }}</BaseButton>
            </div>
          </div>

          <!-- 批次列表 -->
          <div class="bg-white rounded-xl border border-default p-4">
            <div v-if="isLoadingBatches" class="flex items-center justify-center py-12">
              <span class="text-sm text-muted">{{ $t('common.state.loading') }}</span>
            </div>
            <div v-else-if="batches.length === 0" class="empty-state py-12">
              <p class="text-sm text-muted">{{ $t('knowledge.lxkb.noBatches') }}</p>
            </div>
            <template v-else>
              <div class="table-scroll-wrapper">
                <BaseTable :columns="batchColumns" :data="batches" row-key="batch_id" table-fixed>
                  <template #status="{ row }">
                    <BaseBadge :intent="batchStatusIntent(row.status)">{{ batchStatusLabel(row.status) }}</BaseBadge>
                  </template>
                  <template #progress="{ row }">
                    <span class="text-sm text-default">
                      {{ $t('knowledge.lxkb.progressLine', { success: row.success_count, fail: row.fail_count, skip: row.skip_count, total: row.total_count }) }}
                    </span>
                  </template>
                  <template #created_at="{ row }">
                    <span class="text-sm text-default">{{ formatTime(row.created_at) }}</span>
                  </template>
                  <template #actions="{ row }">
                    <div class="flex justify-center gap-1">
                      <BaseButton size="sm" intent="ghost" class="text-xs whitespace-nowrap" @click="openBatchDetail(row as LxkbImportBatch)">{{ $t('common.button.detail') }}</BaseButton>
                      <BaseButton
                        v-if="row.fail_count > 0 && row.status !== 'running'"
                        size="sm" intent="ghost" class="text-xs whitespace-nowrap"
                        :disabled="retryingBatch"
                        @click="handleRetry(row as LxkbImportBatch)"
                      >{{ $t('knowledge.lxkb.retry') }}</BaseButton>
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

    <!-- 绑定凭据弹框（租户管理员） -->
    <BaseModal v-model="showBindModal" :title="$t('knowledge.lxkb.bindModalTitle')" size="md" :close-on-overlay="false" @update:modelValue="handleBindOverlayClose">
      <div class="modal-form">
        <div class="form-field">
          <label class="form-label">AppKey <span class="form-required">*</span></label>
          <BaseInput v-model="bindForm.app_key" :placeholder="$t('knowledge.lxkb.appKeyPlaceholder')" :state="bindErrors.app_key ? 'error' : 'default'" />
        </div>
        <div class="form-field">
          <label class="form-label">AppSecret <span class="form-required">*</span></label>
          <BaseInput v-model="bindForm.app_secret" type="password" :placeholder="$t('knowledge.lxkb.appSecretPlaceholder')" :state="bindErrors.app_secret ? 'error' : 'default'" />
        </div>
        <p class="text-xs text-muted">{{ $t('knowledge.lxkb.credentialsEncrypted') }}</p>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showBindModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="isSavingAuth" @click="handleSaveAuth">{{ isSavingAuth ? $t('common.state.saving') : $t('common.button.save') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 知识选择弹框（团队 -> 知识库 -> 节点树） -->
    <BaseModal v-model="showBrowseModal" :title="$t('knowledge.lxkb.importFromLxkb')" size="lg" :close-on-overlay="false">
      <div class="flex flex-col gap-3 min-h-[400px]">
        <!-- 三级面包屑（团队 / 知识库 / 目录层级合并展示） -->
        <div class="flex items-center gap-1 text-sm flex-wrap">
          <button class="text-primary-600 hover:underline" @click="backToTeams">{{ $t('knowledge.lxkb.allTeams') }}</button>
          <template v-if="browseMode !== 'teams'">
            <span class="text-muted">/</span>
            <button
              :class="browseMode === 'spaces' ? 'text-default font-medium' : 'text-primary-600 hover:underline'"
              @click="backToSpaces"
            >{{ currentTeam?.name || $t('knowledge.lxkb.allSpaces') }}</button>
          </template>
          <template v-if="browseMode === 'entries'">
            <span class="text-muted">/</span>
            <button
              v-for="(crumb, i) in folderCrumbs"
              :key="crumb.entry_id"
              :class="i === folderCrumbs.length - 1 ? 'text-default font-medium' : 'text-primary-600 hover:underline'"
              @click="navigateFolder(i)"
            >{{ crumb.title }}</button>
            <span v-if="folderCrumbs.length === 0" class="text-default font-medium">{{ currentSpace?.name }}</span>
          </template>
        </div>

        <!-- 团队列表 -->
        <div v-if="browseMode === 'teams'">
          <p class="text-xs text-muted mb-2">{{ $t('knowledge.lxkb.pickTeamTitle') }}</p>
          <div v-if="isLoadingBrowse" class="flex items-center justify-center py-16">
            <span class="text-sm text-muted">{{ $t('common.state.loading') }}</span>
          </div>
          <p v-else-if="browseError" class="text-sm text-danger-500 py-8 text-center">{{ browseError }}</p>
          <div v-else-if="teams.length === 0" class="empty-state py-16">
            <p class="text-sm text-muted">{{ $t('knowledge.lxkb.noTeams') }}</p>
          </div>
          <div v-else class="border border-default rounded-lg overflow-y-auto max-h-[45vh]">
            <div
              v-for="tm in teams"
              :key="tm.team_id"
              class="flex items-center gap-3 px-3 py-2 border-b border-default last:border-b-0 hover:bg-surface-hover cursor-pointer"
              @click="pickTeam(tm)"
            >
              <span class="flex-1 min-w-0 truncate text-sm text-default">{{ tm.name }}</span>
              <span class="text-xs text-muted flex-shrink-0">{{ tm.code }}</span>
            </div>
          </div>
          <div v-if="teamsNext" class="mt-2 text-right">
            <button class="text-xs text-primary-600 hover:underline" :disabled="isLoadingBrowse" @click="loadMoreTeams">{{ $t('knowledge.lxkb.loadMore') }}</button>
          </div>
        </div>

        <!-- 知识库列表 -->
        <div v-else-if="browseMode === 'spaces'">
          <div v-if="isLoadingBrowse" class="flex items-center justify-center py-16">
            <span class="text-sm text-muted">{{ $t('common.state.loading') }}</span>
          </div>
          <p v-else-if="browseError" class="text-sm text-danger-500 py-8 text-center">{{ browseError }}</p>
          <div v-else-if="spaces.length === 0" class="empty-state py-16">
            <p class="text-sm text-muted">{{ $t('knowledge.lxkb.noSpaces') }}</p>
          </div>
          <div v-else class="border border-default rounded-lg overflow-y-auto max-h-[45vh]">
            <div
              v-for="sp in spaces"
              :key="sp.space_id"
              class="flex items-center gap-3 px-3 py-2 border-b border-default last:border-b-0 hover:bg-surface-hover cursor-pointer"
              @click="pickSpace(sp)"
            >
              <span class="flex-1 min-w-0 truncate text-sm text-default">{{ sp.name }}</span>
            </div>
          </div>
          <div v-if="spacesNext" class="mt-2 text-right">
            <button class="text-xs text-primary-600 hover:underline" :disabled="isLoadingBrowse" @click="loadMoreSpaces">{{ $t('knowledge.lxkb.loadMore') }}</button>
          </div>
        </div>

        <!-- 知识节点列表（可勾选导入） -->
        <div v-else>
          <div v-if="isLoadingBrowse" class="flex items-center justify-center py-16">
            <span class="text-sm text-muted">{{ $t('common.state.loading') }}</span>
          </div>
          <p v-else-if="browseError" class="text-sm text-danger-500 py-8 text-center">{{ browseError }}</p>
          <div v-else-if="entries.length === 0" class="empty-state py-16">
            <p class="text-sm text-muted">{{ $t('knowledge.lxkb.noEntries') }}</p>
          </div>
          <div v-else class="border border-default rounded-lg overflow-y-auto max-h-[45vh]">
            <div
              v-for="en in entries"
              :key="en.entry_id"
              class="flex items-center gap-3 px-3 py-2 border-b border-default last:border-b-0 hover:bg-surface-hover"
            >
              <input
                type="checkbox"
                class="table-checkbox flex-shrink-0"
                :disabled="!isSelectable(en)"
                :checked="selectedEntryIds.has(en.entry_id)"
                @change="toggleEntrySelect(en)"
              />
              <span
                v-if="en.entry_type === 'folder' && en.has_children"
                class="flex-1 min-w-0 truncate text-sm text-primary-600 cursor-pointer hover:underline"
                :title="$t('knowledge.lxkb.enterFolderTitle', { name: en.title || $t('knowledge.lxkb.unnamed') })"
                @click="enterFolder(en)"
              >{{ en.title || $t('knowledge.lxkb.unnamed') }}</span>
              <span v-else class="flex-1 min-w-0 truncate text-sm text-default" :title="en.title">{{ en.title || $t('knowledge.lxkb.unnamed') }}</span>
              <BaseBadge v-if="en.entry_type === 'folder'" intent="neutral">{{ $t('knowledge.lxkb.folder') }}</BaseBadge>
              <BaseBadge v-else-if="!isSelectable(en)" intent="neutral">{{ $t('knowledge.lxkb.notSupported') }}</BaseBadge>
              <BaseBadge v-else-if="en.unchanged" intent="info">{{ $t('knowledge.lxkb.unchangedSkip') }}</BaseBadge>
              <BaseBadge v-else-if="en.imported" intent="warning">{{ $t('knowledge.lxkb.importedOverwrite') }}</BaseBadge>
              <span class="text-xs text-muted w-20 text-right flex-shrink-0">{{ entryTypeLabel(en.entry_type) }}</span>
            </div>
          </div>
          <div v-if="entriesNext" class="mt-2 text-right">
            <button class="text-xs text-primary-600 hover:underline" :disabled="isLoadingBrowse" @click="loadMoreEntries">{{ $t('knowledge.lxkb.loadMore') }}</button>
          </div>
        </div>

        <div class="flex items-center justify-between text-xs text-muted">
          <span>{{ $t('knowledge.lxkb.selectedCount', { n: selectedCount, m: skippedCount }) }}</span>
          <span />
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showBrowseModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="selectedCount === 0 || isCreating" @click="handleCreateImport">
          {{ isCreating ? $t('knowledge.lxkb.creating') : $t('knowledge.lxkb.createTask', { n: selectedCount }) }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- 批次详情弹框 -->
    <BaseModal v-model="showDetailModal" :title="$t('knowledge.lxkb.detailTitle', { id: detailBatch?.batch_id || '' })" size="lg">
      <template v-if="detailBatch">
        <div class="flex items-center gap-3 mb-4">
          <BaseBadge :intent="batchStatusIntent(detailBatch.status)">{{ batchStatusLabel(detailBatch.status) }}</BaseBadge>
          <span class="text-sm text-muted">
            {{ $t('knowledge.lxkb.progressLine', { success: detailBatch.success_count, fail: detailBatch.fail_count, skip: detailBatch.skip_count, total: detailBatch.total_count }) }}
          </span>
        </div>
        <p v-if="detailBatch.error_message" class="text-sm text-danger-500 mb-4">{{ detailBatch.error_message }}</p>
        <div v-if="isLoadingDetail" class="text-center py-8 text-sm text-muted">{{ $t('common.state.loading') }}</div>
        <div v-else class="table-scroll-wrapper">
          <BaseTable :columns="itemColumns" :data="detailItems" row-key="id" table-fixed>
            <template #entry_type="{ row }">
              <span class="text-xs text-muted">{{ entryTypeLabel(row.entry_type) }}</span>
            </template>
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
import type {
  LxkbAuthStatus,
  LxkbEntryItem,
  LxkbImportBatch,
  LxkbImportItem,
  LxkbSpace,
  LxkbTeam
} from '@/api/lxkb'
import {
  createLxkbImport,
  deleteLxkbAuth,
  getLxkbAuthStatus,
  getLxkbImport,
  listLxkbEntries,
  listLxkbImports,
  listLxkbSpaces,
  listLxkbTeams,
  retryLxkbImport,
  saveLxkbAuth
} from '@/api/lxkb'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t, locale } = useI18n()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar', () => {})

const isTenantAdmin = computed(() => !!tenantAdmin.value)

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

// ========== 凭据状态 ==========
const authStatus = ref<LxkbAuthStatus | null>(null)
const showBindModal = ref(false)
const isSavingAuth = ref(false)
const bindForm = ref({ app_key: '', app_secret: '' })
const bindErrors = ref({ app_key: false, app_secret: false })

async function loadAuthStatus() {
  try {
    authStatus.value = await getLxkbAuthStatus()
  } catch (e: any) {
    console.error('前端日志：获取乐享知识库凭据状态失败', e)
  }
}

function openBindModal() {
  bindForm.value = { app_key: '', app_secret: '' }
  bindErrors.value = { app_key: false, app_secret: false }
  showBindModal.value = true
}

/** 绑定弹框脏数据关闭确认（表单已填时提示） */
function handleBindOverlayClose(next: boolean) {
  if (!next && (bindForm.value.app_key || bindForm.value.app_secret) && !isSavingAuth.value) {
    if (!confirm(t('knowledge.lxkb.toast.credentialsIncomplete'))) {
      showBindModal.value = true
    }
  }
}

async function handleSaveAuth() {
  if (isSavingAuth.value) return
  const form = bindForm.value
  bindErrors.value = {
    app_key: !form.app_key.trim(),
    app_secret: !form.app_secret.trim()
  }
  if (bindErrors.value.app_key || bindErrors.value.app_secret) {
    alert(t('knowledge.lxkb.toast.credentialsIncomplete'))
    return
  }
  isSavingAuth.value = true
  try {
    const result = await saveLxkbAuth(form.app_key.trim(), form.app_secret.trim())
    if (result.success) {
      authStatus.value = result
      showBindModal.value = false
      if (result.verified === false && result.verify_error) {
        toast.warning(t('knowledge.lxkb.bindVerifyFailed', { reason: result.verify_error }))
      } else {
        toast.success(t('knowledge.lxkb.toast.credentialsSaved'))
      }
    } else {
      toast.error(result.error || result.detail || t('knowledge.lxkb.toast.credentialsSaveFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.lxkb.toast.credentialsSaveFailed'))
  } finally {
    isSavingAuth.value = false
  }
}

const unbinding = ref(false)
async function handleUnbind() {
  if (unbinding.value) return
  if (!confirm(t('knowledge.lxkb.toast.unbindConfirm'))) return
  unbinding.value = true
  try {
    const result = await deleteLxkbAuth()
    if (result.success) {
      await loadAuthStatus()
      toast.success(t('knowledge.lxkb.toast.unbound'))
    } else {
      toast.error(t('knowledge.lxkb.toast.unbindFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.lxkb.toast.unbindFailed'))
  } finally {
    unbinding.value = false
  }
}

// ========== 知识选择（团队 -> 知识库 -> 节点树） ==========
const showBrowseModal = ref(false)
const browseMode = ref<'teams' | 'spaces' | 'entries'>('teams')
const isLoadingBrowse = ref(false)
const browseError = ref('')

const teams = ref<LxkbTeam[]>([])
const teamsNext = ref('')
const currentTeam = ref<LxkbTeam | null>(null)

const spaces = ref<LxkbSpace[]>([])
const spacesNext = ref('')
const currentSpace = ref<LxkbSpace | null>(null)

const entries = ref<LxkbEntryItem[]>([])
const entriesNext = ref('')
const currentParentId = ref('')
const folderCrumbs = ref<LxkbEntryItem[]>([])

const selectedEntryIds = ref<Set<string>>(new Set())
const isCreating = ref(false)

/** Phase 1 可导入类型：page（HTML 转 Markdown）+ file（下载原件） */
const SELECTABLE_TYPES = new Set(['page', 'file'])

function isSelectable(e: LxkbEntryItem): boolean {
  return SELECTABLE_TYPES.has(e.entry_type)
}

// 节点类型 i18n key 映射（knowledge.lxkb.entryType.*）
const ENTRY_TYPE_KEYS: Record<string, string> = {
  page: 'page',
  file: 'file',
  folder: 'folder',
  video: 'video',
  audio: 'audio',
  smartsheet: 'smartsheet'
}

function entryTypeLabel(v: string): string {
  const key = ENTRY_TYPE_KEYS[v]
  return key ? t(`knowledge.lxkb.entryType.${key}`) : (v || '-')
}

function openBrowseModal() {
  browseMode.value = 'teams'
  teams.value = []
  teamsNext.value = ''
  spaces.value = []
  spacesNext.value = ''
  entries.value = []
  entriesNext.value = ''
  folderCrumbs.value = []
  currentTeam.value = null
  currentSpace.value = null
  selectedEntryIds.value = new Set()
  browseError.value = ''
  showBrowseModal.value = true
  loadTeams('')
}

async function loadTeams(pageToken: string, append = false) {
  isLoadingBrowse.value = true
  browseError.value = ''
  try {
    const result = await listLxkbTeams(pageToken)
    if (result.success) {
      teams.value = append ? [...teams.value, ...result.items] : result.items
      teamsNext.value = result.next_page_token || ''
    } else {
      browseError.value = result.error || result.detail || t('knowledge.lxkb.toast.browseLoadFailed')
    }
  } catch (e: any) {
    browseError.value = e.message || t('knowledge.lxkb.toast.browseLoadFailed')
  } finally {
    isLoadingBrowse.value = false
  }
}

function loadMoreTeams() {
  if (teamsNext.value) loadTeams(teamsNext.value, true)
}

function pickTeam(tm: LxkbTeam) {
  currentTeam.value = tm
  browseMode.value = 'spaces'
  spaces.value = []
  spacesNext.value = ''
  loadSpaces(tm.team_id, '')
}

async function loadSpaces(teamId: string, pageToken: string, append = false) {
  isLoadingBrowse.value = true
  browseError.value = ''
  try {
    const result = await listLxkbSpaces(teamId, pageToken)
    if (result.success) {
      spaces.value = append ? [...spaces.value, ...result.items] : result.items
      spacesNext.value = result.next_page_token || ''
    } else {
      browseError.value = result.error || result.detail || t('knowledge.lxkb.toast.browseLoadFailed')
    }
  } catch (e: any) {
    browseError.value = e.message || t('knowledge.lxkb.toast.browseLoadFailed')
  } finally {
    isLoadingBrowse.value = false
  }
}

function loadMoreSpaces() {
  if (currentTeam.value && spacesNext.value) loadSpaces(currentTeam.value.team_id, spacesNext.value, true)
}

function pickSpace(sp: LxkbSpace) {
  currentSpace.value = sp
  browseMode.value = 'entries'
  entries.value = []
  entriesNext.value = ''
  folderCrumbs.value = []
  selectedEntryIds.value = new Set()
  loadEntries(sp.space_id, '', '')
}

function backToTeams() {
  browseMode.value = 'teams'
  currentTeam.value = null
  currentSpace.value = null
  selectedEntryIds.value = new Set()
}

function backToSpaces() {
  browseMode.value = 'spaces'
  currentSpace.value = null
  selectedEntryIds.value = new Set()
}

async function loadEntries(spaceId: string, parentId: string, pageToken: string, append = false) {
  isLoadingBrowse.value = true
  browseError.value = ''
  try {
    const result = await listLxkbEntries(spaceId, parentId, pageToken)
    if (result.success) {
      entries.value = append ? [...entries.value, ...result.items] : result.items
      entriesNext.value = result.next_page_token || ''
      currentParentId.value = parentId
    } else {
      browseError.value = result.error || result.detail || t('knowledge.lxkb.toast.browseLoadFailed')
    }
  } catch (e: any) {
    browseError.value = e.message || t('knowledge.lxkb.toast.browseLoadFailed')
  } finally {
    isLoadingBrowse.value = false
  }
}

function navigateFolder(index: number) {
  const crumb = folderCrumbs.value[index]
  if (!crumb || !currentSpace.value) return
  folderCrumbs.value = folderCrumbs.value.slice(0, index + 1)
  selectedEntryIds.value = new Set()
  loadEntries(currentSpace.value.space_id, crumb.entry_id, '')
}

function enterFolder(e: LxkbEntryItem) {
  if (!currentSpace.value) return
  folderCrumbs.value = [...folderCrumbs.value, e]
  selectedEntryIds.value = new Set()
  loadEntries(currentSpace.value.space_id, e.entry_id, '')
}

function loadMoreEntries() {
  if (currentSpace.value && entriesNext.value) {
    loadEntries(currentSpace.value.space_id, currentParentId.value, entriesNext.value, true)
  }
}

function toggleEntrySelect(e: LxkbEntryItem) {
  const next = new Set(selectedEntryIds.value)
  if (next.has(e.entry_id)) {
    next.delete(e.entry_id)
  } else {
    next.add(e.entry_id)
  }
  selectedEntryIds.value = next
}

const selectedEntries = computed(() => {
  return entries.value.filter(e => selectedEntryIds.value.has(e.entry_id) && isSelectable(e))
})

const selectedCount = computed(() => selectedEntries.value.length)

const skippedCount = computed(() => {
  return selectedEntries.value.filter(e => e.unchanged).length
})

async function handleCreateImport() {
  if (isCreating.value) return
  const selected = selectedEntries.value
  if (selected.length === 0) return
  isCreating.value = true
  try {
    const result = await createLxkbImport(selected.map(e => ({
      entry_id: e.entry_id,
      title: e.title,
      entry_type: e.entry_type,
      updated_at: e.updated_at
    })))
    if (result.success) {
      toast.success(result.skipped
        ? t('knowledge.lxkb.toast.importCreatedSkipped', { n: result.queued || 0, skipped: result.skipped })
        : t('knowledge.lxkb.toast.importCreated', { n: result.queued || 0 }))
      showBrowseModal.value = false
      currentPage.value = 1
      await loadBatches()
    } else {
      toast.error(result.error || result.detail || t('knowledge.lxkb.toast.createImportFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.lxkb.toast.createImportFailed'))
  } finally {
    isCreating.value = false
  }
}

// ========== 批次列表 ==========
const batches = ref<LxkbImportBatch[]>([])
const isLoadingBatches = ref(false)
const currentPage = ref(1)
const pageSize = ref(20)
const total = ref(0)

const batchColumns = computed(() => [
  { key: 'batch_id', label: t('knowledge.lxkb.batchColumn.batchId'), width: '200px' },
  { key: 'status', label: t('knowledge.lxkb.batchColumn.status'), width: '110px' },
  { key: 'progress', label: t('knowledge.lxkb.batchColumn.progress'), width: '280px' },
  { key: 'created_at', label: t('knowledge.lxkb.batchColumn.createdAt'), width: '170px' },
  { key: 'actions', label: t('common.table.actions'), width: '120px', thAlign: 'center' as const }
])

function formatTime(s: string | null | undefined): string {
  if (!s) return '-'
  // 时间本地化展示按当前 UI 语言（Intl 走前端 locale，不动后端）
  return new Date(s).toLocaleString(locale.value, { hour12: false })
}

const BATCH_STATUS_KEYS: Record<string, string> = {
  queued: 'queued', running: 'running', succeeded: 'succeeded', partial: 'partial', failed: 'failed'
}

function batchStatusLabel(s: string): string {
  return BATCH_STATUS_KEYS[s] ? t(`knowledge.lxkb.batchStatus.${s}`) : s
}

function batchStatusIntent(s: string): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  const map: Record<string, any> = {
    queued: 'info', running: 'info', succeeded: 'success', partial: 'warning', failed: 'danger'
  }
  return map[s] || 'neutral'
}

const ITEM_STATUS_KEYS: Record<string, string> = {
  pending: 'pending', running: 'running', succeeded: 'succeeded', failed: 'failed', skipped: 'skipped'
}

function itemStatusLabel(s: string): string {
  return ITEM_STATUS_KEYS[s] ? t(`knowledge.lxkb.itemStatus.${s}`) : s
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
    const result = await listLxkbImports(currentPage.value, pageSize.value)
    if (result.success) {
      batches.value = result.items
      total.value = result.total
    }
  } catch (e: any) {
    console.error('前端日志：加载乐享导入批次失败', e)
  } finally {
    isLoadingBatches.value = false
  }
}

// ========== 批次详情 ==========
const showDetailModal = ref(false)
const detailBatch = ref<LxkbImportBatch | null>(null)
const detailItems = ref<LxkbImportItem[]>([])
const isLoadingDetail = ref(false)

const itemColumns = computed(() => [
  { key: 'title', label: t('knowledge.lxkb.itemColumn.title'), width: '240px' },
  { key: 'entry_type', label: t('knowledge.lxkb.itemColumn.type'), width: '100px' },
  { key: 'status', label: t('knowledge.lxkb.itemColumn.status'), width: '90px' },
  { key: 'retry_count', label: t('knowledge.lxkb.itemColumn.retryCount'), width: '80px' },
  { key: 'error_message', label: t('knowledge.lxkb.itemColumn.errorMessage') }
])

async function openBatchDetail(row: LxkbImportBatch) {
  detailBatch.value = row
  detailItems.value = []
  showDetailModal.value = true
  await refreshBatchDetail(row.batch_id)
}

async function refreshBatchDetail(batchId: string) {
  isLoadingDetail.value = true
  try {
    const result = await getLxkbImport(batchId)
    if (result.success) {
      detailBatch.value = result.batch
      detailItems.value = result.items
    }
  } catch (e: any) {
    console.error('前端日志：加载乐享批次详情失败', e)
  } finally {
    isLoadingDetail.value = false
  }
}

const retryingBatch = ref(false)
async function handleRetry(row: LxkbImportBatch) {
  if (retryingBatch.value) return
  retryingBatch.value = true
  try {
    const result = await retryLxkbImport(row.batch_id)
    if (result.success) {
      toast.success(t('knowledge.lxkb.toast.retryReset', { n: result.reset_count || 0 }))
      await loadBatches()
    } else {
      toast.error(result.error || t('knowledge.lxkb.toast.retryFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('knowledge.lxkb.toast.retryFailed'))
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
        const result = await listLxkbImports(currentPage.value, pageSize.value)
        if (result.success) {
          batches.value = result.items
          total.value = result.total
          if (!result.items.some(b => b.status === 'queued' || b.status === 'running')) {
            stopPolling()
          }
          if (showDetailModal.value && detailBatch.value) {
            const current = result.items.find(b => b.batch_id === detailBatch.value!.batch_id)
            if (current) {
              detailBatch.value = current
              const detail = await getLxkbImport(current.batch_id)
              if (detail.success) detailItems.value = detail.items
            }
          }
        }
      } catch (e) {
        console.error('前端日志：轮询乐享导入进度失败', e)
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
  await Promise.all([loadAuthStatus(), loadBatches()])
})

onBeforeUnmount(() => stopPolling())
</script>
