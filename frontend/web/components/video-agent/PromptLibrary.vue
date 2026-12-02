<template>
  <!-- 提示词库页面（Phase 6.4.1）
       按 category 分 Tab：留用 / 黑名单 / 模版
       留用 Tab 行有「升级为模版」按钮（仅租户管理员可见） -->
  <div class="h-screen flex flex-col bg-gray-50">
    <AppHeader
      :title="$t('videoAgent.title.prompt')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <main class="flex-1 overflow-hidden p-4">
      <div class="page-container h-full">
        <div class="page-content">
          <!-- Tab 页签 -->
          <div class="mb-4 border-b border-default">
            <div class="flex gap-6">
              <button
                v-for="tab in tabs"
                :key="tab.key"
                :class="[
                  'pb-2 text-sm font-medium border-b-2 transition-colors',
                  currentTab === tab.key
                    ? 'text-primary-600 border-primary-600'
                    : 'text-muted border-transparent hover:text-default hover:border-hover',
                ]"
                @click="switchTab(tab.key)"
              >
                {{ tab.label }}
              </button>
            </div>
          </div>

          <div class="table-scroll-wrapper flex-1">
            <BaseTable :columns="columns" :data="items" row-key="id">
              <template #seq="{ index }">
                {{ seqNumber(index) }}
              </template>
              <template #business_prompt="{ row }">
                <button
                  class="text-primary-600 hover:underline truncate max-w-xs"
                  :title="row.business_prompt"
                  @click="handleViewDetail(row)"
                >
                  {{ row.business_prompt }}
                </button>
              </template>
              <template #craft_prompt="{ row }">
                <span class="text-muted truncate max-w-xs" :title="row.craft_prompt">
                  {{ row.craft_prompt }}
                </span>
              </template>
              <template #scene_tag="{ row }">
                <BaseBadge v-if="row.scene_tag" intent="info">{{ row.scene_tag }}</BaseBadge>
                <span v-else class="text-muted">-</span>
              </template>
              <template #created_at="{ row }">
                {{ formatTime(row.created_at) }}
              </template>
              <template #actions="{ row }">
                <BaseButton size="sm" intent="ghost" @click="handleViewDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
                <BaseButton
                  v-if="currentTab === 'kept' && isTenantAdmin"
                  size="sm"
                  :disabled="promoting"
                  @click="handlePromote(row)"
                >
                  {{ $t('videoAgent.prompt.upgrade') }}
                </BaseButton>
                <BaseButton size="sm" intent="danger-ghost" :disabled="deletingPrompt" @click="handleDelete(row)">{{ $t('common.button.delete') }}</BaseButton>
              </template>
              <template #empty>{{ $t('videoAgent.prompt.empty') }}</template>
            </BaseTable>
          </div>

          <BasePagination
            v-if="total > pageSize"
            :total="total"
            v-model:current-page="currentPage"
            :page-size="pageSize"
          />
        </div>
      </div>
    </main>

    <!-- 提示词详情弹框 -->
    <BaseModal v-model="showDetailModal" :title="$t('videoAgent.prompt.detailTitle')" size="lg">
      <div v-if="currentDetail" class="space-y-3 text-sm">
        <div>
          <span class="text-muted">{{ $t('videoAgent.prompt.categoryLabel') }}</span>
          <BaseBadge :intent="promptBadgeIntent(currentDetail.category)">
            {{ promptCategoryLabel(currentDetail.category) }}
          </BaseBadge>
        </div>
        <div>
          <div class="text-muted mb-1">{{ $t('videoAgent.prompt.business') }}</div>
          <div class="p-2 rounded bg-gray-50 text-default">{{ currentDetail.business_prompt || '-' }}</div>
        </div>
        <div>
          <div class="text-muted mb-1">{{ $t('videoAgent.prompt.craft') }}</div>
          <div class="p-2 rounded bg-gray-50 text-default whitespace-pre-wrap">{{ currentDetail.craft_prompt || '-' }}</div>
        </div>
        <div v-if="currentDetail.model_params">
          <div class="text-muted mb-1">{{ $t('videoAgent.prompt.modelParams') }}</div>
          <div class="p-2 rounded bg-gray-50 text-default">
            <div v-for="(v, k) in currentDetail.model_params" :key="k" class="text-xs">
              <span class="text-muted">{{ k }}:</span> {{ v }}
            </div>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-3 text-xs">
          <div>
            <span class="text-muted">{{ $t('videoAgent.prompt.industryTag') }}</span>
            <span class="text-default">{{ currentDetail.industry_tag || '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('videoAgent.prompt.sceneTag') }}</span>
            <span class="text-default">{{ currentDetail.scene_tag || '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('videoAgent.prompt.createdAt') }}</span>
            <span class="text-default">{{ formatTime(currentDetail.created_at) }}</span>
          </div>
          <div v-if="currentDetail.promoted_at">
            <span class="text-muted">{{ $t('videoAgent.prompt.promotedAt') }}</span>
            <span class="text-default">{{ formatTime(currentDetail.promoted_at) }}</span>
          </div>
        </div>
      </div>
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
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { usePageContext } from '@/composables/usePageContext'
import {
  listPrompts,
  getPrompt,
  promotePrompt,
  deletePrompt,
  type PromptItem,
  type PromptCategory,
} from '@/api/videoAgent'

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

// 租户管理员才能升级模版（platform_admin 也允许）
const isTenantAdmin = computed(() => {
  const role = tenantAdmin.value?.role
  return role === 'tenant_admin' || role === 'platform_admin'
})

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}

async function handleLogout() {
  await tenantLogout()
  router.push(tenantId.value ? `/t/${tenantId.value}/login` : '/')
}

// Tab 切换
const tabs = computed(() => [
  { key: 'kept' as PromptCategory, label: t('videoAgent.category.kept') },
  { key: 'blacklist' as PromptCategory, label: t('videoAgent.category.blacklist') },
  { key: 'template' as PromptCategory, label: t('videoAgent.category.template') },
])
const currentTab = ref<PromptCategory>('kept')

// 列表数据
const items = ref<PromptItem[]>([])
const total = ref(0)

const { currentPage, pageSize, seqNumber, refresh } = usePageContext(async () => {
  const res = await listPrompts({
    page: currentPage.value,
    page_size: pageSize.value,
    category: currentTab.value,
  })
  if (res.success && res.data) {
    items.value = res.data.items
    total.value = res.data.total
  } else {
    toast.error(res.error || t('videoAgent.prompt.loadFailed'))
  }
})

function switchTab(tab: PromptCategory) {
  if (currentTab.value === tab) return
  currentTab.value = tab
  currentPage.value = 1
  refresh()
}

onMounted(() => {
  refresh()
})

const columns = computed(() => [
  { key: 'seq', label: t('common.table.seq'), width: '60px' },
  { key: 'business_prompt', label: t('videoAgent.prompt.business') },
  { key: 'craft_prompt', label: t('videoAgent.prompt.craft') },
  { key: 'scene_tag', label: t('videoAgent.prompt.colScene'), width: '100px' },
  { key: 'created_at', label: t('videoAgent.prompt.colCreatedAt'), width: '160px' },
  { key: 'actions', label: t('common.table.actions'), width: currentTab.value === 'kept' && isTenantAdmin.value ? '220px' : '160px' },
])

function formatTime(ts?: string): string {
  if (!ts) return '-'
  return new Date(ts).toLocaleString(locale.value, { hour12: false })
}

function promptCategoryLabel(c?: PromptCategory): string {
  if (!c) return '-'
  const key = `videoAgent.category.${c}`
  return te(key) ? t(key) : c
}

function promptBadgeIntent(c?: PromptCategory): 'success' | 'danger' | 'info' {
  if (c === 'kept') return 'success'
  if (c === 'blacklist') return 'danger'
  return 'info'
}

// 详情弹框
const showDetailModal = ref(false)
const currentDetail = ref<PromptItem | null>(null)

async function handleViewDetail(row: any) {
  showDetailModal.value = true
  currentDetail.value = null
  try {
    const res = await getPrompt(row.id)
    if (res.success && res.data) {
      currentDetail.value = res.data
    } else {
      toast.error(res.error || t('videoAgent.prompt.detailFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('videoAgent.prompt.detailFailed'))
  }
}

// 防重复提交：升级与删除均为变更类 API，进行中禁止重复触发
const promoting = ref(false)
const deletingPrompt = ref(false)

async function handlePromote(row: any) {
  if (promoting.value) return
  if (!confirm(t('videoAgent.prompt.promoteConfirm'))) return
  promoting.value = true
  try {
    const res = await promotePrompt(row.id)
    if (res.success) {
      toast.success(t('videoAgent.prompt.promoteSuccess'))
      refresh()
    } else {
      toast.error(res.error || t('videoAgent.prompt.promoteFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('videoAgent.prompt.promoteFailed'))
  } finally {
    promoting.value = false
  }
}

async function handleDelete(row: any) {
  if (deletingPrompt.value) return
  if (!confirm(t('videoAgent.prompt.deleteConfirm'))) return
  deletingPrompt.value = true
  try {
    const res = await deletePrompt(row.id)
    if (res.success) {
      toast.success(t('videoAgent.prompt.deleteSuccess'))
      refresh()
    } else {
      toast.error(res.error || t('videoAgent.prompt.deleteFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('videoAgent.prompt.deleteFailed'))
  } finally {
    deletingPrompt.value = false
  }
}
</script>
