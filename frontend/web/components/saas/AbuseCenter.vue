<template>
  <div class="page-container bg-canvas" v-bind="$attrs">
    <AppHeader
      :title="$t('saasMisc.abuse.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <div class="page-content p-6 gap-4 overflow-y-auto">
      <!-- 租户默认策略 -->
      <BaseCard>
        <template #header>
          <div class="flex items-center justify-between">
            <h3 class="text-lg font-semibold text-default">{{ $t('saasMisc.abuse.defaultPolicy') }}</h3>
            <button
              type="button"
              class="text-xs text-primary-600 hover:text-primary-700 hover:underline whitespace-nowrap"
              @click="goNotificationChannels"
            >{{ $t('saasMisc.abuse.notificationChannels') }} &gt;</button>
          </div>
        </template>
        <p class="text-xs text-muted mb-3">
          {{ $t('saasMisc.abuse.policyIntro') }}
        </p>
        <AbusePolicyEditor scope-type="tenant" @saved="onPolicySaved" />
      </BaseCard>

      <!-- Tab 页签 -->
      <div class="border-b border-default">
        <div class="flex gap-6">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            type="button"
            :class="['pb-2 text-sm font-medium border-b-2 transition-colors', activeTab === tab.key ? 'text-primary-600 border-primary-600' : 'text-muted border-transparent hover:text-default hover:border-hover']"
            @click="switchTab(tab.key)"
          >{{ tab.label }}</button>
        </div>
      </div>

      <!-- 用量监控 -->
      <div v-show="activeTab === 'usage'" class="space-y-4">
        <div class="flex items-center gap-2">
          <BaseSelect v-model="usageWindow" size="sm" class="w-40" @change="loadUsageSummary">
            <option value="hour">{{ $t('saasMisc.abuse.window.hour') }}</option>
            <option value="day">{{ $t('saasMisc.abuse.window.day') }}</option>
          </BaseSelect>
          <span class="text-xs text-muted">{{ $t('saasMisc.abuse.usageSortHint') }}</span>
        </div>

        <div v-if="usageLoading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>
        <template v-else-if="usageItems.length > 0">
          <div class="table-scroll-wrapper">
            <BaseTable :columns="usageColumns" :data="usageItems" row-key="user_id">
              <template #index="{ index }">{{ index + 1 }}</template>
              <template #username="{ row }">
                {{ row.nickname || row.username || '-' }}
                <span v-if="row.channel_source" class="ml-1 inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-info-100 text-info-700">
                  {{ getUserSourceInfo(row.channel_source).label }}
                </span>
              </template>
              <template #total_credits="{ row }">{{ formatCredits(row.total_credits) }}</template>
              <template #user_status="{ row }">
                <BaseBadge :intent="row.user_status === 'suspended' ? 'danger' : 'success'">
                  {{ row.user_status === 'suspended' ? $t('saasMisc.abuse.status.suspended') : $t('saasMisc.abuse.status.active') }}
                </BaseBadge>
              </template>
              <template #actions="{ row }">
                <div class="flex gap-2">
                  <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openDetail(row)">{{ $t('saasMisc.abuse.userAction.viewDetail') }}</BaseButton>
                  <BaseButton
                    v-if="row.user_status !== 'suspended'"
                    intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="togglingStatus"
                    @click="handleToggleStatus(row, 'suspended')"
                  >{{ $t('saasMisc.abuse.userAction.suspend') }}</BaseButton>
                  <BaseButton
                    v-else intent="ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="togglingStatus"
                    @click="handleToggleStatus(row, 'active')"
                  >{{ $t('saasMisc.abuse.userAction.enable') }}</BaseButton>
                </div>
              </template>
            </BaseTable>
          </div>

        </template>
        <div v-else class="text-center py-12 text-muted">{{ $t('saasMisc.abuse.usageEmpty') }}</div>
      </div>

      <!-- 禁用记录 -->
      <div v-show="activeTab === 'suspended'" class="space-y-4">
        <div class="flex items-center gap-2">
          <BaseSelect v-model="suspendedSource" size="sm" class="w-40" @change="loadSuspendedUsers">
            <option value="all">{{ $t('saasMisc.abuse.sourceFilter.all') }}</option>
            <option value="channel">{{ $t('saasMisc.abuse.sourceFilter.channel') }}</option>
            <option value="internal">{{ $t('saasMisc.abuse.sourceFilter.internal') }}</option>
          </BaseSelect>
          <span class="text-xs text-muted">{{ $t('saasMisc.abuse.suspendedHint') }}</span>
        </div>

        <div v-if="suspendedLoading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>
        <template v-else-if="suspendedUsers.length > 0">
          <div class="table-scroll-wrapper">
            <BaseTable :columns="suspendedColumns" :data="pagedSuspended" row-key="user_id">
              <template #index="{ index }">{{ (suspendedPage - 1) * pageSize + index + 1 }}</template>
              <template #username="{ row }">{{ row.nickname || row.username || '-' }}</template>
              <template #phone="{ row }">{{ row.phone || '-' }}</template>
              <template #role="{ row }">{{ row.role === 'tenant_admin' ? $t('saasMisc.abuse.role.tenantAdmin') : $t('saasMisc.abuse.role.user') }}</template>
              <template #source="{ row }">
                <span v-if="row.source" class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-info-100 text-info-700">
                  {{ getUserSourceInfo(row.source).label }}
                </span>
                <span v-else class="text-xs text-muted">{{ $t('saasMisc.abuse.sourceInternal') }}</span>
              </template>
              <template #actions="{ row }">
                <div class="flex gap-2">
                  <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="goUsageDetail(row)">{{ $t('saasMisc.abuse.userAction.viewUsage') }}</BaseButton>
                  <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="togglingStatus" @click="handleToggleStatus(row, 'active')">{{ $t('saasMisc.abuse.userAction.enable') }}</BaseButton>
                </div>
              </template>
            </BaseTable>
          </div>
          <BasePagination
            :total="suspendedTotal"
            v-model:currentPage="suspendedPage"
            :page-size="pageSize"
            @change="loadSuspendedUsers"
          />
        </template>
        <div v-else class="text-center py-12 text-muted">{{ $t('saasMisc.abuse.suspendedEmpty') }}</div>
      </div>

      <!-- 触发记录 -->
      <div v-show="activeTab === 'events'" class="space-y-4">
        <div v-if="eventsLoading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>
        <template v-else-if="events.length > 0">
          <div class="table-scroll-wrapper">
            <BaseTable :columns="eventColumns" :data="events" row-key="id" table-fixed>
              <template #index="{ index }">{{ (eventsPage - 1) * pageSize + index + 1 }}</template>
              <template #rule_id="{ row }">{{ ruleNames[row.rule_id] || row.rule_id }}</template>
              <template #action="{ row }">
                <BaseBadge :intent="row.action === 'hard_blocked' ? 'danger' : row.action === 'warned' ? 'warning' : 'info'">
                  {{ actionLabel(row.action) }}
                </BaseBadge>
              </template>
              <template #scope_type="{ row }">{{ scopeLabel(row.scope_type, row) }}</template>
              <template #detail="{ row }">
                <span class="block truncate text-xs">{{ formatEventDetail(row.detail) }}</span>
              </template>
              <template #created_at="{ row }">{{ formatTime(row.created_at) }}</template>
            </BaseTable>
          </div>
          <BasePagination
            :total="eventsTotal"
            v-model:currentPage="eventsPage"
            :page-size="pageSize"
            @change="loadEvents"
          />
        </template>
        <div v-else class="text-center py-12 text-muted">{{ $t('saasMisc.abuse.eventsEmpty') }}</div>
      </div>

      <!-- 单用户明细弹框（放在 Tab 容器外，禁用记录 Tab 打开时保持当前页签不切换） -->
      <BaseModal
        v-model="showDetailModal"
        :title="detailUser ? t('saasMisc.abuse.detailTitle', { name: detailUser.nickname || detailUser.username || detailUser.user_id }) : t('saasMisc.abuse.detailTitleFallback')"
        size="lgx"
      >
        <div class="text-xs text-muted mb-2">{{ $t('saasMisc.abuse.detailTotal', { credits: formatCredits(detailTotalCredits) }) }}</div>
        <div v-if="detailLoading" class="text-center py-6 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <template v-else-if="detailItems.length > 0">
          <div class="table-scroll-wrapper">
            <BaseTable :columns="detailColumns" :data="detailItems" row-key="id" table-fixed>
              <template #created_at="{ row }">{{ formatTime(row.created_at) }}</template>
              <template #user_message="{ row }">
                <span class="block truncate">{{ row.user_message }}</span>
              </template>
              <template #credit_cost="{ row }">{{ formatCredits(row.credit_cost) }}</template>
            </BaseTable>
          </div>
        </template>
        <div v-else class="text-center py-6 text-muted text-sm">{{ $t('saasMisc.abuse.detailEmpty') }}</div>
        <template #footer>
          <BaseButton intent="secondary" @click="showDetailModal = false">{{ $t('common.button.close') }}</BaseButton>
        </template>
      </BaseModal>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useI18n } from 'vue-i18n'

defineOptions({ inheritAttrs: false })

import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import AbusePolicyEditor from '@/components/saas/AbusePolicyEditor.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { getDisplayLocale } from '@/i18n'
import { getUserSourceInfo } from '@/api/enums'
import {
  listAbuseEvents,
  getAbuseUsageSummary,
  getAbuseUsageDetail,
  listSuspendedUsers,
  updateUserStatus,
  type AbuseUsageSummary,
  type AbuseUsageDetail,
  type AbuseSuspendedUser,
  type AbuseEvent,
} from '@/api/abuse'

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
    if (sidebarCollapsed) sidebarCollapsed.value = val
    else localSidebarCollapsed.value = val
  }
})

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
  else isSidebarCollapsed.value = !isSidebarCollapsed.value
}

async function handleLogout() {
  await tenantLogout()
  router.push(`/t/${tenantId.value}/login`)
}

// ============== Tab 管理 ==============

type TabKey = 'usage' | 'suspended' | 'events'
const tabs = computed(() => [
  { key: 'usage' as TabKey, label: t('saasMisc.abuse.tab.usage') },
  { key: 'suspended' as TabKey, label: t('saasMisc.abuse.tab.suspended') },
  { key: 'events' as TabKey, label: t('saasMisc.abuse.tab.events') },
])
const activeTab = ref<TabKey>('usage')
const loadedTabs = ref<Set<TabKey>>(new Set(['usage']))

function switchTab(key: TabKey) {
  activeTab.value = key
  if (!loadedTabs.value.has(key)) {
    loadedTabs.value.add(key)
    if (key === 'usage') loadUsageSummary()
    else if (key === 'suspended') loadSuspendedUsers()
    else if (key === 'events') loadEvents()
  }
}

function onPolicySaved() {
  toast.success(t('saasMisc.abuse.toast.policySaved'))
}

function goNotificationChannels() {
  router.push(`/t/${tenantId.value}/notification-rules`)
}

// ============== 用量监控 ==============

const pageSize = 20
const usageWindow = ref<'hour' | 'day'>('day')
const usageLoading = ref(false)
const usageItems = ref<AbuseUsageSummary[]>([])
const detailUser = ref<AbuseUsageSummary | null>(null)
const showDetailModal = ref(false)
const detailLoading = ref(false)
const detailItems = ref<AbuseUsageDetail[]>([])
const detailTotalCredits = ref(0)

const usageColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'username', label: t('saasMisc.abuse.column.user') },
  { key: 'total_credits', label: t('saasMisc.abuse.column.credits'), width: '110px' },
  { key: 'request_count', label: t('saasMisc.abuse.column.requests'), width: '90px' },
  { key: 'last_request_at', label: t('saasMisc.abuse.column.lastRequest'), width: '170px' },
  { key: 'user_status', label: t('saasMisc.abuse.column.state'), width: '90px' },
  { key: 'actions', label: t('common.table.actions'), width: '160px', thAlign: 'center' as const },
])

const detailColumns = computed(() => [
  { key: 'created_at', label: t('saasMisc.abuse.column.time'), width: '170px' },
  { key: 'user_message', label: t('saasMisc.abuse.column.message') },
  { key: 'credit_cost', label: t('saasMisc.abuse.column.credit'), width: '90px' },
  { key: 'source_type', label: t('saasMisc.abuse.column.source'), width: '140px' },
])

async function loadUsageSummary() {
  usageLoading.value = true
  detailUser.value = null
  showDetailModal.value = false
  try {
    const res = await getAbuseUsageSummary(usageWindow.value)
    usageItems.value = res.items || []
  } catch (e: any) {
    toast.error(e.message || t('saasMisc.abuse.error.usageSummary'))
  } finally {
    usageLoading.value = false
  }
}

// 禁用记录「查看消耗」跳转时复用此函数打开明细弹框
async function openDetail(row: any) {
  detailUser.value = row
  showDetailModal.value = true
  detailLoading.value = true
  try {
    const res = await getAbuseUsageDetail(usageWindow.value, row.user_id)
    detailItems.value = res.items || []
    detailTotalCredits.value = res.total_credits || 0
  } catch (e: any) {
    toast.error(e.message || t('saasMisc.abuse.error.usageDetail'))
  } finally {
    detailLoading.value = false
  }
}

const togglingStatus = ref(false)
async function handleToggleStatus(row: any, status: 'active' | 'suspended') {
  if (togglingStatus.value) return
  const tip = status === 'suspended'
    ? t('saasMisc.abuse.confirmSuspend')
    : t('saasMisc.abuse.confirmEnable')
  if (!confirm(tip)) return
  togglingStatus.value = true
  try {
    await updateUserStatus(row.user_id, status)
    toast.success(status === 'suspended' ? t('saasMisc.abuse.suspendedDone') : t('saasMisc.abuse.enabledDone'))
    await loadUsageSummary()
    loadedTabs.value.delete('suspended')
    suspendedPage.value = 1
  } catch (e: any) {
    toast.error(e.message || t('saasMisc.abuse.error.updateStatus'))
  } finally {
    togglingStatus.value = false
  }
}

// ============== 禁用记录 ==============

const suspendedSource = ref<'all' | 'channel' | 'internal'>('all')
const suspendedLoading = ref(false)
const suspendedUsers = ref<AbuseSuspendedUser[]>([])
const suspendedTotal = ref(0)
const suspendedPage = ref(1)

const suspendedColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'username', label: t('saasMisc.abuse.column.user') },
  { key: 'phone', label: t('saasMisc.abuse.column.phone'), width: '130px' },
  { key: 'role', label: t('saasMisc.abuse.column.role'), width: '110px' },
  { key: 'source', label: t('saasMisc.abuse.column.source'), width: '120px' },
  { key: 'created_at', label: t('saasMisc.abuse.column.createdAt'), width: '170px' },
  { key: 'actions', label: t('common.table.actions'), width: '160px', thAlign: 'center' as const },
])

const pagedSuspended = computed(() => suspendedUsers.value)

async function loadSuspendedUsers() {
  suspendedLoading.value = true
  try {
    const res = await listSuspendedUsers({
      status: 'suspended',
      source: suspendedSource.value,
      page: suspendedPage.value,
      page_size: pageSize,
    })
    suspendedUsers.value = res.users || []
    suspendedTotal.value = res.total || 0
  } catch (e: any) {
    toast.error(e.message || t('saasMisc.abuse.error.suspendedList'))
  } finally {
    suspendedLoading.value = false
  }
}

function goUsageDetail(row: any) {
  const summary: AbuseUsageSummary = {
    user_id: row.user_id,
    username: row.username || '',
    nickname: row.nickname || '',
    channel_source: row.source,
    user_status: row.status,
    total_credits: 0,
    request_count: 0,
    last_request_at: '',
  }
  // 不切换 Tab：明细弹框已 Teleport 到 body，当前停留在禁用记录页签
  void openDetail(summary)
}

// ============== 触发记录 ==============

const eventsLoading = ref(false)
const events = ref<AbuseEvent[]>([])
const eventsTotal = ref(0)
const eventsPage = ref(1)

const eventColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'created_at', label: t('saasMisc.abuse.column.time'), width: '170px' },
  { key: 'rule_id', label: t('saasMisc.abuse.column.rule'), width: '130px' },
  { key: 'action', label: t('saasMisc.abuse.column.action'), width: '110px' },
  { key: 'scope_type', label: t('saasMisc.abuse.column.scope'), width: '130px' },
  { key: 'user_id', label: t('saasMisc.abuse.column.user'), width: '150px' },
  { key: 'detail', label: t('saasMisc.abuse.column.detail') },
])

const ruleNames = ref<Record<string, string>>({})

async function loadRuleNames() {
  try {
    const { getAbusePresets } = await import('@/api/abuse')
    const res = await getAbusePresets()
    const map: Record<string, string> = {}
    for (const r of res.rules || []) map[r.rule_id] = r.name
    ruleNames.value = map
  } catch {
    // 名称映射失败时回退显示 rule_id
  }
}

const actionLabelMap = computed<Record<string, string>>(() => ({
  warned: t('saasMisc.abuse.action.warned'),
  hard_blocked: t('saasMisc.abuse.action.hardBlocked'),
  soft_notified: t('saasMisc.abuse.action.softNotified'),
}))
function actionLabel(action: string): string {
  return actionLabelMap.value[action] || action
}

function scopeLabel(scopeType: string, row: any): string {
  if (scopeType === 'tenant') return t('saasMisc.abuse.scope.tenant')
  if (scopeType === 'user') return t('saasMisc.abuse.scope.user')
  if (scopeType === 'channel') {
    return row.channel_type
      ? t('saasMisc.abuse.scope.channelWithType', { type: row.channel_type })
      : t('saasMisc.abuse.scope.channelBare')
  }
  return scopeType
}

function formatEventDetail(detail: Record<string, any> | null): string {
  if (!detail) return '-'
  const parts: string[] = []
  if (detail.level) parts.push(String(detail.level))
  if (detail.period) {
    parts.push(`${t('saasMisc.abuse.detailField.window')}=${detail.period === 'day' ? t('saasMisc.abuse.detailField.periodDay') : t('saasMisc.abuse.detailField.periodHour')}`)
  }
  if (detail.actual_credits != null) parts.push(`${t('saasMisc.abuse.detailField.cost')}=${detail.actual_credits}`)
  if (detail.warn_threshold != null) parts.push(`${t('saasMisc.abuse.detailField.warn')}=${detail.warn_threshold}`)
  if (detail.hard_threshold != null) parts.push(`${t('saasMisc.abuse.detailField.hard')}=${detail.hard_threshold}`)
  return parts.join(', ') || JSON.stringify(detail)
}

async function loadEvents() {
  eventsLoading.value = true
  try {
    const res = await listAbuseEvents({ page: eventsPage.value, page_size: pageSize })
    events.value = res.items || []
    eventsTotal.value = res.total || 0
  } catch (e: any) {
    toast.error(e.message || t('saasMisc.abuse.error.events'))
  } finally {
    eventsLoading.value = false
  }
}

// ============== 工具 ==============

function formatCredits(v: number): string {
  const n = Number(v) || 0
  return Number.isInteger(n) ? String(n) : n.toFixed(2)
}

function formatTime(t: string): string {
  if (!t) return '-'
  return new Date(t).toLocaleString(getDisplayLocale(), { hour12: false })
}

onMounted(async () => {
  loadRuleNames()
  // 站内信深链：?focus_user=xxx&window=hour|day -> 加载后直接展开该用户明细弹框
  const focusUser = route.query.focus_user as string
  const focusWindow = route.query.window as string
  if (focusWindow === 'hour' || focusWindow === 'day') usageWindow.value = focusWindow
  await loadUsageSummary()
  if (focusUser) {
    const row = usageItems.value.find(i => i.user_id === focusUser)
    if (row) {
      await openDetail(row)
    } else {
      // 汇总列表中无此用户（如窗口刚切换），仍直接打开明细弹框
      await openDetail({
        user_id: focusUser,
        username: '',
        nickname: '',
        channel_source: null,
        user_status: 'active',
        total_credits: 0,
        request_count: 0,
        last_request_at: '',
      })
    }
  }
})
</script>
