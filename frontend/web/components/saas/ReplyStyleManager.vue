<template>
  <div class="page-container bg-canvas">
    <AppHeader
      :title="$t('saasTenant.replyStyle.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <div class="page-content p-6">
      <!-- 操作栏 -->
      <div class="page-toolbar">
        <div class="page-toolbar-left">
          <BaseInput
            v-model="searchQuery"
            :placeholder="$t('saasTenant.replyStyle.searchPlaceholder')"
            size="sm"
            class="w-80"
            @keyup.enter="handleClientSearch"
          />
          <BaseButton size="sm" @click="handleClientSearch">{{ $t('common.button.search') }}</BaseButton>
        </div>
        <div class="page-toolbar-right">
          <BaseButton @click="openCreate">{{ $t('saasTenant.replyStyle.addStyle') }}</BaseButton>
        </div>
      </div>

      <!-- 帮助文案与《智能体后台操作指引》8.5 同步：回复风格能力变化时须同步更新（i18n 抽词，中英 locale 同步改） -->
      <p class="text-xs text-muted mb-3">
        {{ $t('saasTenant.replyStyle.helpText') }}
      </p>

      <!-- 风格列表 -->
      <div class="table-scroll-wrapper">
        <BaseTable :columns="columns" :data="pagedStyles" row-key="style_id">
        <template #index="{ index }">
          <span class="text-muted text-xs">{{ seqNumber(index) }}</span>
        </template>
        <template #name="{ row }">
          <div>
            <span class="text-default font-medium cursor-pointer hover:text-primary-600" @click="row.is_system ? openView(row) : openEdit(row)">{{ row.name }}</span>
            <BaseBadge v-if="row.is_system" intent="info" class="ml-2">{{ $t('saasTenant.replyStyle.systemBadge') }}</BaseBadge>
          </div>
        </template>
        <template #description="{ row }">
          <span class="text-muted text-sm">{{ row.description || '-' }}</span>
        </template>
        <template #version="{ row }">
          <span class="text-muted text-sm">v{{ row.version }}　</span>
          <button type="button" class="ml-1 text-xs text-primary-600 hover:text-primary-700 cursor-pointer" @click.stop="openVersions(row)">{{ $t('saasTenant.replyStyle.versionHistory') }}</button>
        </template>
        <template #actions="{ row }">
          <div class="flex items-center justify-center gap-1 whitespace-nowrap">
            <BaseButton intent="ghost" size="sm" class="text-xs" @click="openEdit(row)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton v-if="!row.is_system" intent="danger-ghost" size="sm" class="text-xs" @click.stop="handleDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </template>
        <template #empty>
          <div class="text-center py-8 text-muted">{{ $t('saasTenant.replyStyle.empty') }}</div>
        </template>
      </BaseTable>
      </div>

      <!-- 分页 -->
      <div class="mt-4 flex justify-center">
        <BasePagination
          :total="total"
          v-model:current-page="currentPage"
          v-model:page-size="pageSize"
        />
      </div>
    </div>

    <!-- 新增/编辑弹窗 -->
    <BaseModal v-model="showEditor" :title="editorTitle" size="lg" :mode="editorMode">
      <div class="space-y-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.replyStyle.editor.styleId') }} <span class="text-danger-500">*</span></label>
          <BaseInput
            v-model="editorForm.style_id"
            :disabled="editorMode !== 'create'"
            :placeholder="$t('saasTenant.replyStyle.editor.styleIdPlaceholder')"
          />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.replyStyle.editor.styleName') }} <span class="text-danger-500">*</span></label>
          <BaseInput
            v-model="editorForm.name"
            :disabled="editorMode === 'view'"
            :placeholder="$t('saasTenant.replyStyle.editor.styleNamePlaceholder')"
          />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.replyStyle.editor.styleDesc') }}</label>
          <BaseInput
            v-model="editorForm.description"
            :disabled="editorMode === 'view'"
            :placeholder="$t('saasTenant.replyStyle.editor.styleDescPlaceholder')"
          />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.replyStyle.editor.styleContent') }} <span class="text-danger-500">*</span></label>
          <MyTextarea
            v-model="editorForm.content"
            :rows="14"
            monospace
            show-char-count
            enable-preview
            :min-height="'400px'"
            :disabled="editorMode === 'view'"
            :placeholder="$t('saasTenant.replyStyle.editor.styleContentPlaceholder')"
          />
        </div>
      </div>
      <template v-if="editorMode !== 'view'" #footer>
        <BaseButton intent="secondary" @click="showEditor = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton @click="handleSave" :disabled="saving">{{ saving ? $t('common.state.saving') : $t('common.button.save') }}</BaseButton>
      </template>
      <template v-else #footer>
        <BaseButton intent="secondary" @click="showEditor = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 版本历史弹窗 -->
    <BaseModal v-model="showVersions" :title="$t('saasTenant.replyStyle.versions.title', { name: versionsStyleName })" size="lg" mode="view">
      <div class="space-y-2">
        <div
          v-for="v in versions"
          :key="v.version"
          class="flex items-center justify-between p-3 bg-surface-hover rounded-lg"
        >
          <div class="flex items-center gap-3">
            <span class="font-mono text-sm text-default">{{ formatTimeSec(v.created_at) }}</span>
            <BaseBadge v-if="v.is_active" intent="success">{{ $t('saasTenant.replyStyle.versions.current') }}</BaseBadge>
          </div>
          <div class="flex items-center gap-2">
            <BaseButton intent="ghost" size="sm" @click="openViewVersion(v)">{{ $t('saasTenant.replyStyle.versions.view') }}</BaseButton>
            <BaseButton
              v-if="!v.is_active && !versionsIsSystem"
              intent="ghost"
              size="sm"
              @click="handleActivate(v.version)"
            >{{ $t('saasTenant.replyStyle.versions.activate') }}</BaseButton>
          </div>
        </div>
        <div v-if="versions.length === 0" class="text-center py-4 text-muted">{{ $t('saasTenant.replyStyle.versions.empty') }}</div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showVersions = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import { usePageContext } from '@/composables/usePageContext'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import AppHeader from '@/components/AppHeader.vue'
import MyTextarea from '@/components/ui/MyTextarea.vue'
import {
  listStyles, getStyle, createStyle, updateStyle, deleteStyle,
  listVersions, activateVersion,
  type ReplyStyleVersion,
} from '@/api/replyStyle'

const toast = useToast()
const { t } = useI18n()

// 侧边栏控制
const toggleSidebarFn = inject<() => void>('toggleSidebar')
const effectiveIsLoggedIn = inject('effectiveIsLoggedIn', ref(true))
const effectiveUser = inject('effectiveUser', ref<{ username: string; user_id?: string | number } | null>(null))

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}
function handleLogout() {}

// 数据
const styles = ref<any[]>([])
const searchQuery = ref('')

const { currentPage, pageSize, seqNumber } = usePageContext(async () => {
  // 客户端分页，无需额外加载
})

const filteredStyles = computed(() => {
  if (!searchQuery.value) return styles.value
  const q = searchQuery.value.toLowerCase()
  return styles.value.filter((s: any) =>
    s.name?.toLowerCase().includes(q) || s.style_id?.toLowerCase().includes(q),
  )
})

const total = computed(() => filteredStyles.value.length)

const pagedStyles = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  const end = start + pageSize.value
  return filteredStyles.value.slice(start, end)
})

function handleClientSearch() {
  currentPage.value = 1
}

const columns = computed<{ key: string; label: string; width?: string; thAlign?: 'left' | 'center' | 'right' }[]>(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'name', label: t('saasTenant.replyStyle.column.name') },
  { key: 'description', label: t('saasTenant.replyStyle.column.description') },
  { key: 'version', label: t('saasTenant.replyStyle.column.version'), width: '160px' },
  { key: 'actions', label: t('common.table.actions'), width: '140px', thAlign: 'center' },
])

// 编辑器
const showEditor = ref(false)
const editorMode = ref<'create' | 'edit' | 'view'>('create')
const editorTitle = computed(() =>
  editorMode.value === 'create'
    ? t('saasTenant.replyStyle.editor.titleCreate')
    : editorMode.value === 'edit'
      ? t('saasTenant.replyStyle.editor.titleEdit')
      : t('saasTenant.replyStyle.editor.titleView'))
const editorForm = ref({ style_id: '', name: '', description: '', content: '' })
const saving = ref(false)
const editingStyleId = ref('')

// 版本历史
const showVersions = ref(false)
const versions = ref<ReplyStyleVersion[]>([])
const versionsStyleId = ref('')
const versionsStyleName = ref('')
const versionsIsSystem = ref(false)

async function loadStyles() {
  try {
    const res = await listStyles()
    styles.value = res.styles || []
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.loadFailed'))
  }
}

function openCreate() {
  editorMode.value = 'create'
  editorForm.value = { style_id: '', name: '', description: '', content: '' }
  editingStyleId.value = ''
  showEditor.value = true
}

async function openEdit(row: any) {
  try {
    const res = await getStyle(row.style_id)
    const s = res.style
    editorMode.value = 'edit'
    editorForm.value = {
      style_id: s.style_id,
      name: s.name,
      description: s.description || '',
      content: s.content,
    }
    editingStyleId.value = s.style_id
    showEditor.value = true
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.detailFailed'))
  }
}

async function openView(row: any) {
  try {
    const res = await getStyle(row.style_id)
    const s = res.style
    editorMode.value = 'view'
    editorForm.value = {
      style_id: s.style_id,
      name: s.name,
      description: s.description || '',
      content: s.content,
    }
    editingStyleId.value = s.style_id
    showEditor.value = true
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.detailFailed'))
  }
}

function openViewVersion(v: ReplyStyleVersion) {
  editorMode.value = 'view'
  editorForm.value = {
    style_id: versionsStyleId.value,
    name: v.name,
    description: '',
    content: v.content,
  }
  showVersions.value = false
  showEditor.value = true
}

async function handleSave() {
  if (saving.value) return
  const form = editorForm.value
  if (!form.style_id || !form.name || !form.content) {
    toast.error(t('saasTenant.replyStyle.toast.requiredMissing'))
    return
  }
  saving.value = true
  try {
    if (editorMode.value === 'create') {
      await createStyle({
        style_id: form.style_id,
        name: form.name,
        description: form.description || undefined,
        content: form.content,
      })
      toast.success(t('saasTenant.replyStyle.toast.created'))
    } else {
      await updateStyle(editingStyleId.value, {
        name: form.name,
        description: form.description || undefined,
        content: form.content,
      })
      toast.success(t('saasTenant.replyStyle.toast.updated'))
    }
    showEditor.value = false
    await loadStyles()
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.saveFailed'))
  } finally {
    saving.value = false
  }
}

async function handleDelete(row: any) {
  if (!confirm(t('saasTenant.replyStyle.confirm.deleteStyle', { name: row.name }))) return
  try {
    await deleteStyle(row.style_id)
    toast.success(t('saasTenant.replyStyle.toast.deleted'))
    await loadStyles()
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.deleteFailed'))
  }
}

async function openVersions(row: any) {
  versionsStyleId.value = row.style_id
  versionsStyleName.value = row.name
  versionsIsSystem.value = row.is_system
  try {
    const res = await listVersions(row.style_id)
    versions.value = res.versions || []
    showVersions.value = true
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.versionsFailed'))
  }
}

const activating = ref(false)
async function handleActivate(version: number) {
  if (activating.value) return
  if (!confirm(t('saasTenant.replyStyle.confirm.activateVersion', { version }))) return
  activating.value = true
  try {
    await activateVersion(versionsStyleId.value, version)
    toast.success(t('saasTenant.replyStyle.toast.activated'))
    // 刷新版本列表
    const res = await listVersions(versionsStyleId.value)
    versions.value = res.versions || []
    await loadStyles()
  } catch (e: any) {
    toast.error(e.message || t('saasTenant.replyStyle.toast.activateFailed'))
  } finally {
    activating.value = false
  }
}

function formatTimeSec(t: string | null): string {
  if (!t) return '-'
  const d = new Date(t)
  if (isNaN(d.getTime())) return t
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
}

onMounted(() => loadStyles())
</script>
