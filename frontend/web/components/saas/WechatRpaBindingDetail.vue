<template>
  <BaseModal v-model="show" :title="$t('saasChannel.channelConfig.wechatRpa.detail.title', { name: detail?.binding?.name || configId })" size="lgx">
    <template #footer>
      <BaseButton intent="secondary" @click="show = false">{{ $t('common.button.close') }}</BaseButton>
      <BaseButton :disabled="refreshing" @click="loadAll">{{ refreshing ? $t('common.state.loading') : $t('common.button.refresh') }}</BaseButton>
    </template>

    <div v-if="!detail" class="text-center py-12 text-muted">{{ loading ? $t('common.state.loading') : error || $t('common.empty') }}</div>
    <div v-else class="space-y-4">
      <!-- 状态与告警 -->
      <div class="rounded-lg border border-default p-4 space-y-2">
        <div class="flex items-center gap-3 flex-wrap">
          <BaseBadge :intent="statusIntent(detail.binding.status)">{{ statusLabel(detail.binding.status) }}</BaseBadge>
          <BaseBadge :intent="detail.heartbeat.online ? 'success' : 'danger'">
            {{ detail.heartbeat.online ? $t('saasChannel.channelConfig.wechatRpa.detail.wechatOnline') : $t('saasChannel.channelConfig.wechatRpa.detail.wechatOffline') }}
          </BaseBadge>
          <span class="text-xs text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.detail.account') }}: {{ detail.binding.account_name || detail.binding.account_wxid || '-' }}</span>
          <span v-if="detail.heartbeat.connector_version" class="text-xs text-muted">v{{ detail.heartbeat.connector_version }}</span>
          <span v-if="hbAgeText" class="text-xs text-muted">{{ hbAgeText }}</span>
        </div>
        <div class="flex items-center gap-2 flex-wrap">
          <BaseBadge v-for="(info, key) in detail.alerts" :key="key" intent="danger">
            {{ alertLabel(String(key), info.reason) }}
          </BaseBadge>
          <span v-if="Object.keys(detail.alerts).length === 0" class="text-xs text-success-700">{{ $t('saasChannel.channelConfig.wechatRpa.detail.noAlerts') }}</span>
        </div>
        <div class="flex items-center gap-3 flex-wrap text-xs text-muted">
          <span>{{ $t('saasChannel.channelConfig.wechatRpa.detail.accountToday') }}: {{ detail.rate.account_today ?? 0 }}</span>
          <BaseBadge v-if="detail.rate.circuit_open" intent="warning">{{ $t('saasChannel.channelConfig.wechatRpa.detail.circuitOpen') }}</BaseBadge>
          <span v-if="detail.heartbeat.monitor && detail.heartbeat.monitor.last_error" class="text-danger-600">{{ detail.heartbeat.monitor.last_error }}</span>
        </div>
        <!-- 登录账号不符（漂移）恢复动作：RPA 退出错误账号 → 出示二维码 -->
        <div v-if="detail.alerts.config_drift" class="mt-2 rounded-lg border border-warning-200 bg-warning-50 p-3">
          <p class="text-sm font-medium text-default">{{ $t('saasChannel.channelConfig.wechatRpa.detail.driftTitle') }}</p>
          <p class="text-xs text-muted mt-1">{{ $t('saasChannel.channelConfig.wechatRpa.detail.driftHint') }}</p>
          <BaseButton intent="primary" size="sm" class="mt-2" :disabled="logoutReloginLoading"
            @click="handleLogoutRelogin">
            {{ logoutReloginLoading ? $t('common.state.loading') : $t('saasChannel.channelConfig.wechatRpa.detail.logoutReloginBtn') }}
          </BaseButton>
          <p v-if="logoutReloginSent" class="text-xs text-success-700 mt-1">{{ logoutReloginMessage }}</p>
        </div>
        <!-- 掉线期登录二维码（断联恢复）：账号掉线时连接器心跳持续上报重渲二维码 -->
        <div v-if="detail.alerts.account_offline" class="mt-2 rounded-lg border border-default bg-canvas p-3">
          <p class="text-sm font-medium text-default">{{ $t('saasChannel.channelConfig.wechatRpa.detail.loginQrTitle') }}</p>
          <p class="text-xs text-muted mt-1">{{ $t('saasChannel.channelConfig.wechatRpa.detail.loginQrHint') }}</p>
          <div class="mt-2 flex items-start gap-4">
            <img v-if="loginQrUrl" :src="loginQrUrl" class="w-40 h-40 rounded border border-default bg-white" :alt="$t('saasChannel.channelConfig.wechatRpa.detail.loginQrTitle')" @error="loginQrError = true" />
            <span v-else-if="loginQrError" class="text-xs text-danger-600">{{ $t('saasChannel.channelConfig.wechatRpa.detail.loginQrExpired') }}</span>
          </div>
          <BaseButton intent="ghost" size="sm" class="mt-2" :disabled="loginQrLoading" @click="loadLoginQr">
            {{ loginQrLoading ? $t('common.state.loading') : $t('saasChannel.channelConfig.wechatRpa.detail.loginQrRefresh') }}
          </BaseButton>
        </div>
      </div>

      <!-- 监控对象 -->
      <div class="rounded-lg border border-default p-4">
        <p class="text-sm font-medium text-default mb-2">{{ $t('saasChannel.channelConfig.wechatRpa.detail.targetsLabel') }}</p>
        <p v-if="detail.binding.monitored_targets.length === 0" class="text-xs text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.detail.noTargets') }}</p>
        <div v-else class="flex flex-wrap gap-1.5">
          <span v-for="t in detail.binding.monitored_targets" :key="t.chat_id" class="text-xs px-2 py-1 rounded bg-canvas border border-default text-default" :title="t.chat_id">
            {{ t.chat_name || t.chat_id }}
          </span>
        </div>
      </div>

      <!-- 出站记录 -->
      <div class="rounded-lg border border-default p-4">
        <p class="text-sm font-medium text-default mb-2">{{ $t('saasChannel.channelConfig.wechatRpa.detail.outboundLabel') }}</p>
        <p v-if="outbound.length === 0" class="text-xs text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.detail.noOutbound') }}</p>
        <div v-else class="space-y-1.5 max-h-72 overflow-y-auto">
          <div v-for="o in outbound" :key="o.outbound_id" class="flex items-start justify-between gap-2 text-xs border-b border-default pb-1.5">
            <div class="min-w-0">
              <p class="text-default break-all whitespace-normal">{{ o.text }}</p>
              <p class="text-muted mt-0.5">{{ o.target_id }} · {{ o.created_at || '' }}<span v-if="o.error" class="text-danger-600"> · {{ o.error }}</span></p>
            </div>
            <span class="flex-shrink-0" :class="outboundStatusClass(o.status)">{{ outboundStatusLabel(o) }}</span>
          </div>
        </div>
      </div>
    </div>
  </BaseModal>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import { getWechatRpaBindingDetail, getWechatRpaOutbound, getWechatRpaLoginQrTicket, logoutWechatRpaRelogin, type WechatRpaBindingDetail as Detail, type WechatRpaOutboundRecord } from '@/api/saasTenant'

const props = defineProps<{ modelValue: boolean; configId: string }>()
const emit = defineEmits<{ 'update:modelValue': [boolean]; changed: [] }>()

const { t } = useI18n()
const show = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const loading = ref(false)
const refreshing = ref(false)
const error = ref('')
const detail = ref<Detail | null>(null)
const outbound = ref<WechatRpaOutboundRecord[]>([])

const hbAgeText = computed(() => {
  const ts = detail.value?.heartbeat?.last_seen
  if (!ts) return t('saasChannel.channelConfig.wechatRpa.detail.noHeartbeat')
  const age = Math.max(0, Math.floor(Date.now() / 1000) - Number(ts))
  return t('saasChannel.channelConfig.wechatRpa.detail.heartbeatAge', { sec: age })
})

// 掉线期登录二维码：先换票据直链再内嵌展示（直链无法携带认证 header）
const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/saas`
const loginQrUrl = ref('')
const loginQrError = ref(false)
const loginQrLoading = ref(false)

async function loadLoginQr() {
  if (!props.configId || loginQrLoading.value) return
  loginQrLoading.value = true
  try {
    const res = await getWechatRpaLoginQrTicket(props.configId)
    if (res.success && res.ticket) {
      // 换新票据后加时间戳避免 <img> 复用失败缓存
      loginQrUrl.value = `${API_BASE}/channels/wechat-rpa/${props.configId}/login-qr?ticket=${res.ticket}&t=${Date.now()}`
      loginQrError.value = false
    } else {
      loginQrUrl.value = ''
      loginQrError.value = true
    }
  } catch {
    loginQrUrl.value = ''
    loginQrError.value = true
  } finally {
    loginQrLoading.value = false
  }
}

// 漂移恢复「退出并重新登录」：防重复提交守卫（in-flight 标志 + 入口检查 +
// finally 复位），指令在途后轮询详情，掉线告警出现即展示二维码
const logoutReloginLoading = ref(false)
const logoutReloginSent = ref(false)
const logoutReloginMessage = ref('')
let logoutPollTimer: number | null = null

async function handleLogoutRelogin() {
  if (!props.configId || logoutReloginLoading.value) return
  if (!window.confirm(t('saasChannel.channelConfig.wechatRpa.detail.logoutReloginConfirm'))) return
  logoutReloginLoading.value = true
  try {
    const res = await logoutWechatRpaRelogin(props.configId)
    logoutReloginSent.value = true
    logoutReloginMessage.value = res.message || t('saasChannel.channelConfig.wechatRpa.detail.logoutReloginSent')
    if (!logoutPollTimer) {
      // 指令在途：轮询详情，连接器执行后掉线告警出现 → 二维码卡自动展示
      logoutPollTimer = window.setInterval(() => {
        if (!props.modelValue) return
        loadAll()
        if (detail.value?.alerts?.account_offline) {
          loadLoginQr()
          if (logoutPollTimer) { window.clearInterval(logoutPollTimer); logoutPollTimer = null }
        }
      }, 15_000)
    }
  } catch (e: any) {
    logoutReloginMessage.value = e?.message || ''
  } finally {
    logoutReloginLoading.value = false
  }
}

watch(() => [props.modelValue, detail.value?.alerts?.account_offline], ([open, offline]) => {
  if (open && offline) loadLoginQr()
  if (!open) {
    loginQrUrl.value = ''
    loginQrError.value = false
    if (logoutPollTimer) { window.clearInterval(logoutPollTimer); logoutPollTimer = null }
    logoutReloginSent.value = false
    logoutReloginMessage.value = ''
  }
})

async function loadAll() {
  if (!props.configId) return
  if (detail.value) refreshing.value = true
  else loading.value = true
  error.value = ''
  try {
    const [d, ob] = await Promise.all([
      getWechatRpaBindingDetail(props.configId),
      getWechatRpaOutbound(props.configId, 50),
    ])
    detail.value = d
    outbound.value = ob.items || []
  } catch (e: any) {
    error.value = e.message || t('saasChannel.channelConfig.wechatRpa.detail.loadFailed')
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

watch(() => [props.modelValue, props.configId], ([open]) => {
  if (open && props.configId) loadAll()
})

const STATUS_LABEL_KEYS: Record<string, string> = {
  draft: 'saasChannel.channelConfig.wechatRpa.status.draft',
  pending: 'saasChannel.channelConfig.wechatRpa.status.pending',
  active: 'saasChannel.channelConfig.wechatRpa.status.active',
  disabled: 'saasChannel.channelConfig.wechatRpa.status.disabled',
  deleted: 'saasChannel.channelConfig.wechatRpa.status.deleted',
}
function statusLabel(status: string) {
  return status && STATUS_LABEL_KEYS[status] ? t(STATUS_LABEL_KEYS[status]) : t(STATUS_LABEL_KEYS.active)
}
function statusIntent(status: string): 'success' | 'warning' | 'neutral' | 'info' {
  if (status === 'active' || status === 'enabled' || status === 'verified') return 'success'
  if (status === 'pending') return 'info'
  if (status === 'disabled') return 'warning'
  return 'neutral'
}

function alertLabel(key: string, reason: string) {
  const base = t(`saasChannel.channelConfig.wechatRpa.alerts.${key}`)
  return reason ? `${base} (${reason})` : base
}

function outboundStatusLabel(o: WechatRpaOutboundRecord) {
  if (o.status === 'sent') return o.verified ? t('saasChannel.channelConfig.wechatRpa.detail.obSentVerified') : t('saasChannel.channelConfig.wechatRpa.detail.obSentUnverified')
  return t(`saasChannel.channelConfig.wechatRpa.detail.obStatus.${o.status}`)
}
function outboundStatusClass(status: string) {
  if (status === 'sent') return 'text-success-700'
  if (status === 'failed') return 'text-danger-600'
  if (status === 'pending') return 'text-info-700'
  return 'text-muted'
}
</script>
