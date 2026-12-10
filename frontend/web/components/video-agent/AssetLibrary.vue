<template>
  <!-- 素材库页面（Phase 6.2.1）
       列表页：分页 + 按 scene/source 筛选 + 手动上传 -->
  <div class="h-screen flex flex-col bg-gray-50">
    <AppHeader
      :title="$t('videoAgent.title.asset')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <main class="flex-1 overflow-hidden p-4">
      <div class="page-container h-full">
        <div class="page-content">
          <!-- 搜索区 + 操作按钮 -->
          <div class="page-toolbar">
            <div class="page-toolbar-left">
              <BaseSelect
                v-model="filterScene"
                size="sm"
                class="w-40"
                @change="handleSearch"
              >
                <option value="">{{ $t('videoAgent.asset.sceneAll') }}</option>
                <option value="product">{{ $t('videoAgent.asset.scene.product') }}</option>
                <option value="model">{{ $t('videoAgent.asset.scene.model') }}</option>
                <option value="bgm">{{ $t('videoAgent.asset.scene.bgm') }}</option>
              </BaseSelect>
              <BaseSelect
                v-model="filterSource"
                size="sm"
                class="w-40"
                @change="handleSearch"
              >
                <option value="">{{ $t('videoAgent.asset.sourceAll') }}</option>
                <option value="video_chat">{{ $t('videoAgent.asset.source.video_chat') }}</option>
                <option value="user_upload">{{ $t('videoAgent.asset.source.user_upload') }}</option>
                <option value="other_agent_manual">{{ $t('videoAgent.asset.source.other_agent_manual') }}</option>
              </BaseSelect>
            </div>
            <div class="page-toolbar-right">
              <BaseButton size="sm" @click="showUploadModal = true">{{ $t('videoAgent.asset.uploadBtn') }}</BaseButton>
            </div>
          </div>

          <!-- 表格 -->
          <div class="table-scroll-wrapper flex-1">
            <BaseTable :columns="columns" :data="items" row-key="id">
              <template #seq="{ index }">
                {{ seqNumber(index) }}
              </template>
              <template #size_bytes="{ row }">
                {{ formatFileSize(row.size_bytes) }}
              </template>
              <template #scene="{ row }">
                <BaseBadge v-if="row.scene" intent="info">{{ sceneLabel(row.scene) }}</BaseBadge>
                <span v-else class="text-muted">-</span>
              </template>
              <template #source="{ row }">
                <BaseBadge :intent="sourceBadgeIntent(row.source)">{{ sourceLabel(row.source) }}</BaseBadge>
              </template>
              <template #created_at="{ row }">
                {{ formatTime(row.created_at) }}
              </template>
              <template #actions="{ row }">
                <BaseButton size="sm" intent="ghost" @click="handleDownload(row)">{{ $t('common.button.download') }}</BaseButton>
                <BaseButton size="sm" intent="danger-ghost" :disabled="deletingAsset" @click="handleDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
              </template>
              <template #empty>{{ $t('videoAgent.asset.empty') }}</template>
            </BaseTable>
          </div>

          <!-- 分页 -->
          <BasePagination
            v-if="total > pageSize"
            :total="total"
            v-model:current-page="currentPage"
            :page-size="pageSize"
          />
        </div>
      </div>
    </main>

    <!-- 上传素材弹框 -->
    <BaseModal v-model="showUploadModal" :title="$t('videoAgent.asset.uploadTitle')" size="md">
      <div class="space-y-3">
        <div>
          <label class="form-label">{{ $t('videoAgent.asset.fileLabel') }} <span class="form-required">*</span></label>
          <input
            ref="uploadInputRef"
            type="file"
            class="block w-full text-sm text-muted"
            accept="image/*,video/*"
            @change="handleFilePick"
          />
          <p class="text-xs text-muted mt-1">{{ $t('videoAgent.asset.fileHint') }}</p>
        </div>
        <div>
          <label class="form-label">{{ $t('videoAgent.asset.displayNameLabel') }} <span class="form-required">*</span></label>
          <BaseInput v-model="uploadForm.display_name" size="md" />
        </div>
        <div>
          <label class="form-label">{{ $t('videoAgent.asset.sceneLabel') }}</label>
          <BaseSelect v-model="uploadForm.scene" size="md">
            <option value="">{{ $t('videoAgent.asset.sceneNone') }}</option>
            <option value="product">{{ $t('videoAgent.asset.scene.product') }}</option>
            <option value="model">{{ $t('videoAgent.asset.scene.model') }}</option>
            <option value="bgm">{{ $t('videoAgent.asset.scene.bgm') }}</option>
          </BaseSelect>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showUploadModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="!canSubmitUpload || uploadSubmitting" @click="handleSubmitUpload">
          {{ uploadSubmitting ? $t('videoAgent.asset.uploading') : $t('common.button.upload') }}
        </BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { usePageContext } from '@/composables/usePageContext'
import { listAssets, deleteAsset, manualUploadAsset, type AssetItem, type ManualUploadAssetRequest } from '@/api/videoAgent'
import { uploadFile } from '@/api/agent'
import { getAuthHeader } from '@/api/auth'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t, te, locale } = useI18n()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar')

const tenantId = computed(() => route.params.tenant_id as string | undefined)
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => tenantAdmin.value ? {
  user_id: tenantAdmin.value.user_id,
  username: tenantAdmin.value.username,
  phone: tenantAdmin.value.phone,
} : null)

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}

async function handleLogout() {
  await tenantLogout()
  router.push(tenantId.value ? `/t/${tenantId.value}/login` : '/')
}

// 列表数据
const items = ref<AssetItem[]>([])
const total = ref(0)
const filterScene = ref('')
const filterSource = ref('')

const { currentPage, pageSize, seqNumber, handleSearch, refresh } = usePageContext(async () => {
  const res = await listAssets({
    page: currentPage.value,
    page_size: pageSize.value,
    scene: filterScene.value || undefined,
    source: filterSource.value || undefined,
  })
  if (res.success && res.data) {
    items.value = res.data.items
    total.value = res.data.total
  } else {
    toast.error(res.error || t('videoAgent.asset.loadFailed'))
  }
})

onMounted(() => {
  refresh()
})

// 表格列定义
const columns = computed(() => [
  { key: 'seq', label: t('common.table.seq'), width: '60px' },
  { key: 'display_name', label: t('videoAgent.asset.colName') },
  { key: 'mime_type', label: t('videoAgent.asset.colType'), width: '140px' },
  { key: 'size_bytes', label: t('videoAgent.asset.colSize'), width: '100px' },
  { key: 'scene', label: t('videoAgent.asset.colScene'), width: '100px' },
  { key: 'source', label: t('videoAgent.asset.colSource'), width: '120px' },
  { key: 'created_at', label: t('videoAgent.asset.colCreatedAt'), width: '160px' },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

function formatFileSize(bytes: number): string {
  if (!bytes) return '-'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

function formatTime(ts?: string): string {
  if (!ts) return '-'
  return new Date(ts).toLocaleString(locale.value, { hour12: false })
}

function sceneLabel(scene?: string): string {
  if (!scene) return '-'
  const key = `videoAgent.asset.sceneBadge.${scene}`
  return te(key) ? t(key) : scene
}

function sourceLabel(source?: string): string {
  if (!source) return '-'
  const key = `videoAgent.asset.source.${source}`
  return te(key) ? t(key) : source
}

function sourceBadgeIntent(source?: string): 'info' | 'success' | 'neutral' {
  if (source === 'video_chat') return 'info'
  if (source === 'user_upload') return 'success'
  return 'neutral'
}

function handleDownload(row: any) {
  if (row.file_id) {
    window.open(`/api/files/${row.file_id}/download`, '_blank')
  }
}

// 防重复提交：删除与上传均为变更类 API，进行中禁止重复触发
const deletingAsset = ref(false)
const uploadSubmitting = ref(false)

async function handleDelete(row: any) {
  if (deletingAsset.value) return
  if (!confirm(t('videoAgent.asset.confirmDelete', { name: row.display_name }))) return
  deletingAsset.value = true
  try {
    const res = await deleteAsset(row.id)
    if (res.success) {
      toast.success(t('videoAgent.asset.deleteSuccess'))
      refresh()
    } else {
      toast.error(res.error || t('videoAgent.asset.deleteFailed'))
    }
  } finally {
    deletingAsset.value = false
  }
}

// 上传素材
const showUploadModal = ref(false)
const uploadInputRef = ref<HTMLInputElement | null>(null)
const uploadForm = ref<{ display_name: string; scene: string; file: File | null }>({
  display_name: '',
  scene: '',
  file: null,
})

const canSubmitUpload = computed(() => uploadForm.value.file && uploadForm.value.display_name.trim())

function handleFilePick(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files && input.files.length > 0) {
    const file = input.files[0]
    uploadForm.value.file = file
    if (!uploadForm.value.display_name) {
      uploadForm.value.display_name = file.name
    }
  }
}

async function handleSubmitUpload() {
  if (!uploadForm.value.file || uploadSubmitting.value) return
  uploadSubmitting.value = true
  try {
    // 1. 先调 /api/upload 上传文件拿 file_id
    const uploadRes = await uploadFile(uploadForm.value.file, getAuthHeader())
    if (!uploadRes.file_id) {
      toast.error(t('videoAgent.asset.fileUploadFailed'))
      return
    }
    // 2. 调 manual_upload_asset 登记到 asset_library
    const req: ManualUploadAssetRequest = {
      file_id: uploadRes.file_id,
      display_name: uploadForm.value.display_name.trim(),
      mime_type: uploadForm.value.file.type || 'application/octet-stream',
      size_bytes: uploadForm.value.file.size,
      scene: uploadForm.value.scene || undefined,
    }
    const res = await manualUploadAsset(req)
    if (res.success) {
      toast.success(t('videoAgent.asset.uploadSuccess'))
      showUploadModal.value = false
      uploadForm.value = { display_name: '', scene: '', file: null }
      refresh()
    } else {
      toast.error(res.error || t('videoAgent.asset.uploadFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('videoAgent.asset.uploadError'))
  } finally {
    uploadSubmitting.value = false
  }
}
</script>
