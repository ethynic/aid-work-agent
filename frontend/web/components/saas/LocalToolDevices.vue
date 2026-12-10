<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <!-- Header Bar -->
    <AppHeader
      :title="$t('localTools.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
    </AppHeader>

    <!-- Main Content -->
    <div class="flex-1 overflow-y-auto p-6">
      <!-- 放宽到 max-w-6xl 容纳第四个操作按钮（设计 D12），窄屏沿用表格横向滚动 -->
      <div class="max-w-6xl space-y-6">

        <!-- 使用引导卡 -->
        <BaseCard :title="$t('localTools.guideTitle')">
          <ol class="list-decimal list-inside space-y-2 text-sm text-default">
            <li>{{ $t('localTools.guideStep1') }}</li>
            <li>{{ $t('localTools.guideStep2') }}</li>
            <li>{{ $t('localTools.guideStep3') }}</li>
          </ol>
          <div v-if="!replacementTarget" class="mt-4 space-y-2">
            <div class="flex items-center gap-2">
              <code class="flex-1 px-3 py-2 bg-gray-100 rounded-lg text-xs font-mono text-default truncate">agent-tool-runtime pair --code {{ pairCommandCode }}</code>
              <BaseButton intent="secondary" size="sm" @click="copyText(`agent-tool-runtime pair --code ${pairCommandCode}`)">{{ $t('localTools.copy') }}</BaseButton>
            </div>
            <div class="flex items-center gap-2">
              <code class="flex-1 px-3 py-2 bg-gray-100 rounded-lg text-xs font-mono text-default truncate">agent-tool-runtime start</code>
              <BaseButton intent="secondary" size="sm" @click="copyText('agent-tool-runtime start')">{{ $t('localTools.copy') }}</BaseButton>
            </div>
          </div>
        </BaseCard>

        <!-- 配对码区 -->
        <BaseCard :title="$t('localTools.pairingTitle')">
          <div v-if="replacementTarget" class="mb-4 text-sm space-y-2">
            <p class="font-semibold text-default">{{ $t('localTools.replaceTitle', { name: replacementTarget.name || $t('localTools.unnamedDevice') }) }}</p>
            <p class="text-muted break-all">{{ $t('localTools.oldDeviceId', { id: replacementTarget.device_id }) }}</p>
            <p class="text-muted">{{ $t('localTools.replaceNote') }}</p>
            <BaseButton intent="ghost" size="sm" :disabled="generatingTicket" @click="resetReplacement">{{ $t('localTools.addNormalDevice') }}</BaseButton>
          </div>
          <div v-if="!ticket" class="flex items-center gap-4">
            <BaseButton :disabled="generatingTicket" @click="handleGenerateTicket">
              {{ generatingTicket ? $t('localTools.generating') : $t('localTools.generateCode') }}
            </BaseButton>
            <span class="text-sm text-muted">{{ $t('localTools.codeValidity') }}</span>
          </div>
          <div v-else>
            <div class="flex items-center gap-4 flex-wrap">
              <span
                class="text-3xl font-mono font-semibold tracking-widest"
                :class="ticketExpired ? 'text-muted line-through' : 'text-primary-600'"
              >{{ ticket.code }}</span>
              <BaseButton intent="secondary" size="sm" :disabled="ticketExpired" @click="copyText(ticket!.code)">{{ $t('localTools.copy') }}</BaseButton>
              <BaseButton intent="ghost" size="sm" :disabled="generatingTicket" @click="handleGenerateTicket">{{ $t('localTools.regenerate') }}</BaseButton>
            </div>
            <div class="mt-3 text-sm">
              <span v-if="ticketExpired" class="text-danger-600">{{ $t('localTools.codeExpired') }}</span>
              <span v-else class="text-muted">{{ $t('localTools.remainTime') }}<span class="font-mono text-default">{{ countdownText }}</span></span>
            </div>
            <p class="mt-2 text-xs text-muted">{{ $t('localTools.codeOnceNote') }}</p>
          </div>
        </BaseCard>

        <!-- 设备列表 -->
        <BaseCard>
          <template #header>
            <div class="flex items-center justify-between">
              <h3 class="text-base font-semibold text-default">{{ $t('localTools.myDevices') }}</h3>
              <BaseButton intent="ghost" size="sm" :disabled="loading" @click="loadDevices">{{ $t('common.button.refresh') }}</BaseButton>
            </div>
          </template>

          <div v-if="loading && devices.length === 0" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>

          <div v-else-if="devices.length === 0" class="text-center py-12 text-muted">
            <p class="text-lg mb-2">{{ $t('localTools.noDevices') }}</p>
            <p class="text-sm">{{ $t('localTools.noDevicesHint') }}</p>
          </div>

          <div v-else class="table-scroll-wrapper">
            <BaseTable :columns="columns" :data="devices" row-key="device_id">
              <template #index="{ index }">{{ index + 1 }}</template>
              <template #name="{ row }">{{ row.name || '-' }}</template>
              <template #platform="{ row }">{{ row.platform || '-' }}</template>
              <template #online="{ row }">
                <BaseBadge :intent="row.status === 'revoked' ? 'danger' : row.online ? 'success' : 'neutral'" size="sm">
                  {{ row.status === 'revoked' ? $t('localTools.stRevoked') : row.online ? $t('localTools.stOnline') : $t('localTools.stOffline') }}
                </BaseBadge>
              </template>
              <template #selected="{ row }">
                <BaseBadge v-if="row.selected" intent="primary" size="sm">{{ $t('localTools.inUse') }}</BaseBadge>
                <span v-else class="text-muted">-</span>
              </template>
              <template #last_seen_at="{ row }">{{ formatTime(row.last_seen_at) }}</template>
              <template #runtime_product_version="{ row }">{{ row.runtime_product_version || '—' }}</template>
              <template #actions="{ row }">
                <div class="flex gap-2 justify-center">
                  <BaseButton
                    intent="ghost" size="sm" class="whitespace-nowrap text-xs"
                    :disabled="row.selected || !row.online || row.status !== 'active'"
                    @click="handleSelect(row)"
                  >{{ $t('localTools.selectDevice') }}</BaseButton>
                  <BaseButton intent="secondary" size="sm" class="whitespace-nowrap text-xs"
                    :disabled="generatingTicket" @click="handleReplace(row)">{{ $t('localTools.replaceDevice') }}</BaseButton>
                  <BaseButton
                    intent="secondary" size="sm" class="whitespace-nowrap text-xs"
                    :disabled="screenViewDisabled(row)"
                    :title="screenViewDisabledReason(row)"
                    @click="handleViewScreen(row)"
                  >{{ $t('localTools.viewScreen') }}</BaseButton>
                  <BaseButton
                    intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs"
                    :disabled="revokingDevice"
                    @click="handleRevoke(row)"
                  >{{ $t('localTools.revoke') }}</BaseButton>
                </div>
              </template>
            </BaseTable>
          </div>
        </BaseCard>

      </div>
    </div>

    <!-- 实时画面观看弹框：打开即建会话，关闭（X / Esc / 结束查看）立即补发 end -->
    <ScreenViewerModal v-model="viewerOpen" :device="viewingDevice" />
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, inject } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import AppHeader from '@/components/AppHeader.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import type { TableColumn } from '@/components/ui/BaseTable.vue'
import ScreenViewerModal from '@/components/saas/ScreenViewerModal.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import {
  listDevices,
  createPairingTicket,
  createReplacementPairingTicket,
  selectDevice,
  revokeDevice,
  type LocalToolDevice,
  type PairingTicket,
} from '@/api/localTools'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const tenantId = computed(() => route.params.tenant_id as string)
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()

// 统一的登录状态检查
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)

// 统一的用户信息
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

// 从 PortalLayout 注入侧边栏控制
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

// ==================== 设备列表 ====================

const devices = ref<LocalToolDevice[]>([])
const loading = ref(false)

const columns = computed<TableColumn[]>(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'name', label: t('localTools.colName') },
  { key: 'platform', label: t('localTools.colPlatform'), width: '120px' },
  { key: 'online', label: t('localTools.colOnline'), width: '90px' },
  { key: 'selected', label: t('localTools.colSelected'), width: '90px' },
  { key: 'last_seen_at', label: t('localTools.colLastSeen'), width: '170px', tooltip: (row) => formatTime(row.last_seen_at) },
  { key: 'runtime_product_version', label: t('localTools.colVersion'), width: '100px' },
  { key: 'actions', label: t('common.table.actions'), width: '320px', thAlign: 'center', tooltip: () => undefined },
])

async function loadDevices() {
  loading.value = true
  try {
    devices.value = await listDevices()
  } catch (e: any) {
    alert(e?.message || t('localTools.loadFailed'))
  } finally {
    loading.value = false
  }
}

// BaseTable slot 行类型为 Record<string, any>，此处按 LocalToolDevice 处理
async function handleSelect(row: Record<string, any>) {
  const device = row as LocalToolDevice
  try {
    await selectDevice(device.device_id)
    await loadDevices()
  } catch (e: any) {
    alert(e?.message || t('localTools.selectFailed'))
  }
}

const revokingDevice = ref(false)
async function handleRevoke(row: Record<string, any>) {
  if (revokingDevice.value) return
  const device = row as LocalToolDevice
  if (!confirm(t('localTools.revokeConfirm', { name: device.name || device.device_id }))) return
  revokingDevice.value = true
  try {
    await revokeDevice(device.device_id)
    await loadDevices()
  } catch (e: any) {
    alert(e?.message || t('localTools.revokeFailed'))
  } finally {
    revokingDevice.value = false
  }
}

// ==================== 实时画面 ====================

// 禁用条件：已撤销 / 离线 / Runtime 不支持（screen_stream 缺省 false，旧服务端视为不支持）
function screenViewDisabled(row: Record<string, any>): boolean {
  const device = row as LocalToolDevice
  return device.status !== 'active' || !device.online || !device.screen_stream
}

function screenViewDisabledReason(row: Record<string, any>): string {
  const device = row as LocalToolDevice
  if (device.status !== 'active') return t('localTools.screenDisabledRevoked')
  if (!device.online) return t('localTools.screenDisabledOffline')
  if (!device.screen_stream) return t('localTools.screenUnsupported')
  return t('localTools.viewScreen')
}

const viewingDevice = ref<LocalToolDevice | null>(null)
const viewerOpen = computed({
  get: () => viewingDevice.value !== null,
  set: (open: boolean) => { if (!open) viewingDevice.value = null },
})

function handleViewScreen(row: Record<string, any>) {
  const device = row as LocalToolDevice
  if (screenViewDisabled(row)) return
  viewingDevice.value = device
}

// 后端返回本地时间字符串（无 Z 后缀），直接按本地时间解析，禁止拼接 Z
function formatTime(value: string | null): string {
  if (!value) return '-'
  const d = new Date(value)
  if (isNaN(d.getTime())) return '-'
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

// ==================== 配对码 ====================

const ticket = ref<PairingTicket | null>(null)
const replacementTarget = ref<LocalToolDevice | null>(null)
const generatingTicket = ref(false)
const nowTs = ref(Date.now())
let countdownTimer: ReturnType<typeof setInterval> | null = null

// 引导命令中的配对码占位：已生成则带真实码，否则用占位符
const pairCommandCode = computed(() => ticket.value && !ticketExpired.value ? ticket.value.code : t('localTools.phPairCode'))

const ticketExpireTs = computed(() => {
  if (!ticket.value?.expires_at) return 0
  const ts = new Date(ticket.value.expires_at).getTime()
  return isNaN(ts) ? 0 : ts
})

const ticketExpired = computed(() => ticketExpireTs.value > 0 && nowTs.value >= ticketExpireTs.value)

const countdownText = computed(() => {
  const remain = Math.max(0, Math.floor((ticketExpireTs.value - nowTs.value) / 1000))
  const m = Math.floor(remain / 60)
  const s = remain % 60
  return `${m}:${String(s).padStart(2, '0')}`
})

async function handleGenerateTicket() {
  if (generatingTicket.value) return
  generatingTicket.value = true
  ticket.value = null
  try {
    ticket.value = replacementTarget.value
      ? await createReplacementPairingTicket(replacementTarget.value.device_id)
      : await createPairingTicket()
    nowTs.value = Date.now()
  } catch (e: any) {
    alert(e?.message || t('localTools.generateFailed'))
  } finally {
    generatingTicket.value = false
  }
}

async function handleReplace(row: Record<string, any>) {
  if (generatingTicket.value) return
  const device = row as LocalToolDevice
  if (!confirm(t('localTools.replaceConfirm', { name: device.name || t('localTools.unnamedDevice'), id: device.device_id }))) return
  replacementTarget.value = { ...device }
  await handleGenerateTicket()
}

function resetReplacement() {
  if (generatingTicket.value) return
  replacementTarget.value = null
  ticket.value = null
}

// ==================== 复制 ====================

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    alert(t('localTools.copyFailed'))
  }
}

// ==================== 生命周期 ====================

onMounted(() => {
  loadDevices()
  countdownTimer = setInterval(() => {
    nowTs.value = Date.now()
  }, 1000)
})

onUnmounted(() => {
  ticket.value = null
  replacementTarget.value = null
  if (countdownTimer) {
    clearInterval(countdownTimer)
    countdownTimer = null
  }
})
</script>
