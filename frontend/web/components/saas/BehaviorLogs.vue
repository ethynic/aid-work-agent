<template>
  <div class="page-container">
    <!-- 工具栏 -->
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <h2 class="m-0 text-lg">{{ $t('behaviorLogs.title') }}</h2>
        <p class="text-sm text-muted mt-0.5 hidden sm:block">
          {{ isPlatform ? $t('behaviorLogs.descPlatform') : $t('behaviorLogs.descTenant') }}
        </p>
      </div>
      <div class="page-toolbar-right">
        <!-- 平台视角：租户 ID 筛选 -->
        <BaseInput
          v-if="isPlatform"
          v-model="filterTenantId"
          size="sm"
          :placeholder="$t('behaviorLogs.phTenantId')"
          class="w-40"
          @keyup.enter="handleSearch('')"
        />
        <!-- 行为类型 -->
        <BaseSelect v-model="filterAction" size="sm" class="w-32" @update:model-value="handleSearch('')">
          <option value="">{{ $t('behaviorLogs.allActions') }}</option>
          <option v-for="(info, value) in BehaviorActionMap" :key="value" :value="value">
            {{ $t(info.labelKey) }}
          </option>
        </BaseSelect>
        <!-- 资源类型 -->
        <BaseSelect v-model="filterResourceType" size="sm" class="w-32" @update:model-value="handleSearch('')">
          <option value="">{{ $t('behaviorLogs.allResources') }}</option>
          <option v-for="(info, value) in BehaviorResourceTypeMap" :key="value" :value="value">
            {{ $t(info.labelKey) }}
          </option>
        </BaseSelect>
        <!-- 结果 -->
        <BaseSelect v-model="filterSuccess" size="sm" class="w-24" @update:model-value="handleSearch('')">
          <option value="">{{ $t('behaviorLogs.allResults') }}</option>
          <option value="true">{{ $t('behaviorLogs.resultSuccess') }}</option>
          <option value="false">{{ $t('behaviorLogs.resultFailed') }}</option>
        </BaseSelect>
        <!-- 时间范围 -->
        <BaseSelect v-model="filterTimeRange" size="sm" class="w-28" @update:model-value="handleSearch('')">
          <option value="">{{ $t('behaviorLogs.allTimes') }}</option>
          <option value="today">{{ $t('behaviorLogs.timeToday') }}</option>
          <option value="7d">{{ $t('behaviorLogs.time7d') }}</option>
          <option value="30d">{{ $t('behaviorLogs.time30d') }}</option>
        </BaseSelect>
        <!-- 关键字 -->
        <BaseInput
          v-model="filterKeyword"
          size="sm"
          :placeholder="$t('behaviorLogs.phKeyword')"
          class="w-56"
          @keyup.enter="handleSearch('')"
        />
        <BaseButton size="sm" @click="handleSearch('')">{{ $t('common.button.search') }}</BaseButton>
        <BaseButton size="sm" intent="secondary" @click="refresh">{{ $t('common.button.refresh') }}</BaseButton>
      </div>
    </div>

    <!-- 表格 -->
    <div class="table-scroll-wrapper">
      <BaseTable :columns="columns" :data="logs" row-key="id">
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <template #created_at="{ row }">{{ formatDateTime(row.created_at) }}</template>
        <template #user_id="{ row }">
          <div class="flex items-center gap-1.5">
            <div class="min-w-0 leading-tight" :title="row.user_id || ''">
              <div class="text-sm text-default truncate">{{ userDisplayName(row) }}</div>
              <div v-if="userSubInfo(row)" class="text-xs text-muted truncate">{{ userSubInfo(row) }}</div>
            </div>
            <BaseBadge
              v-if="row.user_role"
              size="sm"
              class="whitespace-nowrap"
              :intent="roleToIntent(row.user_role)"
            >{{ roleLabel(row.user_role) }}</BaseBadge>
          </div>
        </template>
        <template #action="{ row }">
          <BaseBadge
            size="sm"
            :intent="colorToBadgeIntent(actionInfo(row.action).color)"
          >{{ actionInfo(row.action).label }}</BaseBadge>
        </template>
        <template #resource="{ row }">
          <span class="text-muted">{{ resourceTypeInfo(row.resource_type) }}</span>
          <span v-if="row.resource_name" class="ml-1">{{ row.resource_name }}</span>
          <span v-else-if="row.resource_id" class="ml-1 font-mono text-xs text-muted">{{ row.resource_id }}</span>
        </template>
        <template #entry="{ row }">
          <BaseBadge
            v-if="row.entry"
            size="sm"
            :intent="colorToBadgeIntent(entryInfo(row.entry).color)"
          >{{ entryInfo(row.entry).label }}</BaseBadge>
          <span v-else>-</span>
        </template>
        <template #success="{ row }">
          <BaseBadge size="sm" :intent="row.success ? 'success' : 'danger'">
            {{ row.success ? $t('behaviorLogs.resultSuccess') : $t('behaviorLogs.resultFailed') }}
          </BaseBadge>
        </template>
        <template #actions="{ row }">
          <div class="flex items-center justify-center gap-1">
            <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="showDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
          </div>
        </template>
        <template #empty>
          <div v-if="loading" class="flex items-center justify-center gap-2">
            <svg class="w-5 h-5 animate-spin" fill="none" viewBox="0 0 24 24">
              <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
              <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
            </svg>
            {{ $t('common.state.loading') }}
          </div>
          <span v-else>{{ $t('behaviorLogs.noLogs') }}</span>
        </template>
      </BaseTable>
    </div>

    <!-- 分页器（必须监听 @change，否则翻页不拉数据） -->
    <BasePagination
      :total="total"
      v-model:current-page="currentPage"
      v-model:page-size="pageSize"
      @change="loadData"
    />

    <!-- 详情 Modal -->
    <BaseModal v-model="showModal" :title="$t('behaviorLogs.detailTitle', { n: selectedLog?.id ?? '' })" size="lg" mode="view">
      <template v-if="selectedLog">
        <!-- 渠道回调来源提示（设计文档 §5.6：渠道事件无用户侧 IP/UA，避免误读） -->
        <div
          v-if="selectedLog.entry === 'channel'"
          class="mb-3 p-2 rounded bg-warning-50 border border-warning-200 text-xs text-warning-700"
        >
          {{ $t('behaviorLogs.channelNote') }}
        </div>

        <div class="grid grid-cols-2 gap-3 text-sm">
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.time') }}</span>
            <span class="text-default tabular-nums">{{ formatDateTime(selectedLog.created_at) }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.result') }}</span>
            <BaseBadge size="sm" :intent="selectedLog.success ? 'success' : 'danger'">
              {{ selectedLog.success ? $t('behaviorLogs.resultSuccess') : $t('behaviorLogs.resultFailed') }}
            </BaseBadge>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.user') }}</span>
            <span class="text-default">
              {{ selectedLog ? userDisplayName(selectedLog) : '-' }}
              <span v-if="selectedLog && userSubInfo(selectedLog)" class="text-muted text-xs">
                （{{ userSubInfo(selectedLog) }}）
              </span>
            </span>
          </div>
          <div v-if="selectedLog?.user_id">
            <span class="text-muted">{{ $t('behaviorLogs.detail.userId') }}</span>
            <span class="text-default font-mono text-xs">{{ selectedLog.user_id }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.role') }}</span>
            <span class="text-default">{{ roleLabel(selectedLog.user_role) }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.action') }}</span>
            <span class="text-default">{{ actionInfo(selectedLog.action).label }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.entry') }}</span>
            <span class="text-default">{{ selectedLog.entry ? entryInfo(selectedLog.entry).label : '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.tenant') }}</span>
            <span class="text-default">{{ selectedLog.tenant_id || '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.resourceType') }}</span>
            <span class="text-default">{{ resourceTypeInfo(selectedLog.resource_type) }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.resourceId') }}</span>
            <span class="text-default font-mono text-xs">{{ selectedLog.resource_id || '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.resourceName') }}</span>
            <span class="text-default">{{ selectedLog.resource_name || '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.clientIp') }}</span>
            <span class="text-default font-mono text-xs">{{ selectedLog.client_ip || '-' }}</span>
          </div>
          <div>
            <span class="text-muted">{{ $t('behaviorLogs.detail.device') }}</span>
            <span class="text-default">
              {{ deviceTypeLabel(selectedLog.device_type) }}
              <span v-if="selectedLog.device_info" class="text-muted text-xs">（{{ selectedLog.device_info }}）</span>
            </span>
          </div>
          <div v-if="selectedLog.login_method">
            <span class="text-muted">{{ $t('behaviorLogs.detail.loginMethod') }}</span>
            <span class="text-default">{{ selectedLog.login_method }}</span>
          </div>
          <div v-if="selectedLog.http_method || selectedLog.path">
            <span class="text-muted">{{ $t('behaviorLogs.detail.request') }}</span>
            <span class="text-default font-mono text-xs">
              {{ selectedLog.http_method || '-' }} {{ selectedLog.path || '-' }}
            </span>
          </div>
          <div v-if="selectedLog.token_id">
            <span class="text-muted">{{ $t('behaviorLogs.detail.tokenFp') }}</span>
            <span class="text-default font-mono text-xs">{{ selectedLog.token_id }}</span>
          </div>
          <div v-if="selectedLog.request_id">
            <span class="text-muted">{{ $t('behaviorLogs.detail.traceId') }}</span>
            <span class="text-default font-mono text-xs">{{ selectedLog.request_id }}</span>
          </div>
          <div v-if="selectedLog.channel">
            <span class="text-muted">{{ $t('behaviorLogs.detail.channel') }}</span>
            <span class="text-default">{{ selectedLog.channel }}</span>
          </div>
          <div v-if="selectedLog.channel_user_id">
            <span class="text-muted">{{ $t('behaviorLogs.detail.channelUser') }}</span>
            <span class="text-default font-mono text-xs">{{ selectedLog.channel_user_id }}</span>
          </div>
        </div>

        <div v-if="selectedLog.error_msg" class="mt-4">
          <h3 class="text-sm font-medium text-muted mb-2 uppercase tracking-wider">{{ $t('behaviorLogs.detail.failReason') }}</h3>
          <div class="p-3 bg-danger-50 border border-danger-200 rounded-lg text-sm text-danger-700 whitespace-pre-wrap">
            {{ selectedLog.error_msg }}
          </div>
        </div>

        <div v-if="detailText" class="mt-4">
          <h3 class="text-sm font-medium text-muted mb-2 uppercase tracking-wider">{{ $t('behaviorLogs.detail.changeSummary') }}</h3>
          <div class="p-3 bg-gray-900 border border-gray-700 rounded-lg text-xs text-success-400 overflow-auto max-h-64 whitespace-pre font-mono">
            {{ detailText }}
          </div>
        </div>

        <div v-if="selectedLog.user_agent" class="mt-4">
          <h3 class="text-sm font-medium text-muted mb-2 uppercase tracking-wider">User-Agent</h3>
          <div class="p-3 bg-surface-hover rounded-lg text-xs text-muted break-all">
            {{ selectedLog.user_agent }}
          </div>
        </div>
      </template>
      <template #footer>
        <BaseButton size="sm" intent="secondary" @click="showModal = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useToast } from 'vue-toastification'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { usePageContext } from '@/composables/usePageContext'
import {
  listBehaviorLogs,
  listBehaviorLogsPlatform,
  type BehaviorLogItem
} from '@/api/behavior-logs'
import {
  BehaviorActionMap,
  BehaviorResourceTypeMap,
  BehaviorEntryMap,
  colorToBadgeIntent
} from '@/api/enums'

/**
 * 双视角组件：
 * - scope=platform：调 /api/saas/behavior-logs（全局 + 租户 ID 筛选），平台后台 /portal 使用
 * - scope=tenant：调 /api/admin/behavior-logs（本租户），租户前台 /t/:tenant_id 使用
 */
const props = withDefaults(defineProps<{
  scope?: 'platform' | 'tenant'
}>(), {
  scope: 'tenant'
})

const isPlatform = computed(() => props.scope === 'platform')

const toast = useToast()
const { t } = useI18n()

// ------- Columns -------
const columns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'created_at', label: t('behaviorLogs.colTime'), width: '170px' },
  { key: 'user_id', label: t('behaviorLogs.colUser'), width: '260px' },
  { key: 'action', label: t('behaviorLogs.colAction'), width: '100px', thAlign: 'center' as const },
  {
    key: 'resource',
    label: t('behaviorLogs.colResource'),
    minWidth: '220px',
    tooltip: (row: Record<string, any>) => {
      const type = resourceTypeInfo(row.resource_type)
      const name = row.resource_name || row.resource_id || ''
      return name ? t('behaviorLogs.resourceTooltip', { type, name }) : type
    }
  },
  { key: 'entry', label: t('behaviorLogs.colEntry'), width: '90px', thAlign: 'center' as const },
  { key: 'success', label: t('behaviorLogs.colResult'), width: '80px', thAlign: 'center' as const },
  { key: 'actions', label: t('common.table.actions'), width: '80px', thAlign: 'center' as const },
])

// ------- State -------
const filterTenantId = ref('')
const filterAction = ref('')
const filterResourceType = ref('')
const filterSuccess = ref('')
const filterTimeRange = ref('')
const filterKeyword = ref('')
const logs = ref<BehaviorLogItem[]>([])
const total = ref(0)
const showModal = ref(false)
const selectedLog = ref<BehaviorLogItem | null>(null)

// ------- Page Context -------
async function loadData() {
  try {
    const params = {
      action: filterAction.value || undefined,
      resource_type: filterResourceType.value || undefined,
      success: filterSuccess.value || undefined,
      keyword: filterKeyword.value || undefined,
      time_range: filterTimeRange.value || undefined,
      tenant_id: isPlatform.value ? (filterTenantId.value || undefined) : undefined,
      page: currentPage.value,
      page_size: pageSize.value,
    }
    const response = isPlatform.value
      ? await listBehaviorLogsPlatform(params)
      : await listBehaviorLogs(params)
    if (response.success) {
      logs.value = response.data
      total.value = response.total
    } else {
      toast.error(response.message || t('behaviorLogs.loadFailed'))
      logs.value = []
      total.value = 0
    }
  } catch (error: any) {
    // 前端日志：加载行为日志失败
    console.error('前端日志：加载行为日志失败:', error)
    toast.error(error.message || t('behaviorLogs.loadFailed'))
    logs.value = []
    total.value = 0
  }
}

const { currentPage, pageSize, loading, seqNumber, handleSearch, refresh } =
  usePageContext(async () => { await loadData() })
pageSize.value = 20

// ------- Detail -------
function showDetail(row: Record<string, any>) {
  // BaseTable slot 的 row 为 Record<string, any>，此处行结构即 BehaviorLogItem
  selectedLog.value = row as unknown as BehaviorLogItem
  showModal.value = true
}

const detailText = computed(() => {
  const detail = selectedLog.value?.detail
  if (!detail || (typeof detail === 'object' && Object.keys(detail).length === 0)) return ''
  try {
    return typeof detail === 'string' ? detail : JSON.stringify(detail, null, 2)
  } catch {
    return String(detail)
  }
})

// ------- Label helpers -------
function actionInfo(action: string): { label: string; color: string } {
  const info = (BehaviorActionMap as Record<string, { labelKey: string; color: string }>)[action]
  return info ? { label: t(info.labelKey), color: info.color } : { label: action, color: 'gray' }
}

function resourceTypeInfo(type: string | null): string {
  if (!type) return '-'
  const info = (BehaviorResourceTypeMap as Record<string, { labelKey: string }>)[type]
  return info ? t(info.labelKey) : type
}

function entryInfo(entry: string): { label: string; color: string } {
  const info = (BehaviorEntryMap as Record<string, { labelKey: string; color: string }>)[entry]
  return info ? { label: t(info.labelKey), color: info.color } : { label: entry, color: 'gray' }
}

function roleLabel(role: string | null): string {
  switch (role) {
    case 'platform_admin': return t('behaviorLogs.rolePlatformAdmin')
    case 'tenant_admin': return t('behaviorLogs.roleTenantAdmin')
    case 'user': return t('behaviorLogs.roleUser')
    default: return role || '-'
  }
}

function roleToIntent(role: string | null): 'danger' | 'primary' | 'neutral' {
  switch (role) {
    case 'platform_admin': return 'danger'
    case 'tenant_admin': return 'primary'
    default: return 'neutral'
  }
}

/** 用户列主文本：用户名 / 昵称，均无时回退 user_id */
function userDisplayName(row: Record<string, any>): string {
  return row.user_username || row.user_nickname || row.user_id || '-'
}

/** 用户列副文本：昵称 + 脱敏手机号（主文本已含的字段不重复显示） */
function userSubInfo(row: Record<string, any>): string {
  const parts: string[] = []
  if (row.user_nickname && row.user_username) parts.push(row.user_nickname)
  if (row.user_phone) parts.push(row.user_phone)
  return parts.join(' · ')
}

function deviceTypeLabel(type: string | null): string {
  switch (type) {
    case 'pc': return 'PC'
    case 'mobile': return t('behaviorLogs.deviceMobile')
    case 'tablet': return t('behaviorLogs.deviceTablet')
    case 'unknown': return t('behaviorLogs.deviceUnknown')
    default: return type || '-'
  }
}

// ------- Formatting -------
function formatDateTime(dateStr: string | null | undefined): string {
  if (!dateStr) return '-'
  try {
    // 后端返回本地时间字符串（无时区后缀），直接解析，禁止拼 Z
    const date = new Date(dateStr)
    return date.toLocaleString('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit'
    })
  } catch {
    return dateStr
  }
}

// ------- Init -------
onMounted(() => { refresh() })
</script>
