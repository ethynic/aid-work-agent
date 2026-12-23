<template>
  <BaseModal v-model="show" :title="$t('saasChannel.channelConfig.wechatRpa.detail.title', { name: detail?.binding?.name || configId })" size="lgx">
    <template #footer>
      <BaseButton intent="secondary" @click="show = false">{{ $t('common.close') }}</BaseButton>
      <BaseButton :disabled="refreshing" @click="loadAll">{{ refreshing ? $t('common.state.loading') : $t('common.refresh') }}</BaseButton>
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

      <!-- 低置信草稿（人工确认发送 / 丢弃） -->
      <div class="rounded-lg border border-default p-4">
        <p class="text-sm font-medium text-default mb-2">{{ $t('saasChannel.channelConfig.wechatRpa.detail.draftsLabel') }}</p>
        <p v-if="drafts.length === 0" class="text-xs text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.detail.noDrafts') }}</p>
        <div v-else class="space-y-2">
          <div v-for="d in drafts" :key="d.outbound_id" class="rounded-md bg-canvas border border-default p-2.5">
            <div class="flex items-center justify-between gap-2 mb-1">
              <span class="text-xs text-muted">{{ d.target_id }} · {{ d.created_at || '' }}</span>
              <span class="text-xs text-warning-700">{{ draftReasonLabel(d.draft_reason) }}</span>
            </div>
            <p class="text-sm text-default whitespace-pre-line break-all">{{ d.text }}</p>
            <div class="flex items-center justify-end gap-2 mt-2">
              <BaseButton intent="secondary" size="sm" :disabled="draftUpdating" @click="handleDiscard(d)">{{ $t('saasChannel.channelConfig.wechatRpa.detail.discardDraft') }}</BaseButton>
              <BaseButton size="sm" :disabled="draftUpdating" @click="handleConfirm(d)">{{ $t('saasChannel.channelConfig.wechatRpa.detail.confirmSend') }}</BaseButton>
            </div>
          </div>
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
import { getWechatRpaBindingDetail, getWechatRpaDrafts, getWechatRpaOutbound, confirmWechatRpaDraft, discardWechatRpaDraft, type WechatRpaBindingDetail as Detail, type WechatRpaOutboundRecord } from '@/api/saasTenant'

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
const drafts = ref<WechatRpaOutboundRecord[]>([])
const outbound = ref<WechatRpaOutboundRecord[]>([])
const draftUpdating = ref(false)

const hbAgeText = computed(() => {
  const ts = detail.value?.heartbeat?.last_seen
  if (!ts) return t('saasChannel.channelConfig.wechatRpa.detail.noHeartbeat')
  const age = Math.max(0, Math.floor(Date.now() / 1000) - Number(ts))
  return t('saasChannel.channelConfig.wechatRpa.detail.heartbeatAge', { sec: age })
})

async function loadAll() {
  if (!props.configId) return
  if (detail.value) refreshing.value = true
  else loading.value = true
  error.value = ''
  try {
    const [d, dr, ob] = await Promise.all([
      getWechatRpaBindingDetail(props.configId),
      getWechatRpaDrafts(props.configId),
      getWechatRpaOutbound(props.configId, 50),
    ])
    detail.value = d
    drafts.value = dr.items || []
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

async function handleConfirm(d: WechatRpaOutboundRecord) {
  if (draftUpdating.value) return
  draftUpdating.value = true
  try {
    await confirmWechatRpaDraft(props.configId, d.outbound_id)
    await loadAll()
  } catch (e: any) {
    error.value = e.message || ''
  } finally {
    draftUpdating.value = false
  }
}

async function handleDiscard(d: WechatRpaOutboundRecord) {
  if (draftUpdating.value) return
  if (!confirm(t('saasChannel.channelConfig.wechatRpa.detail.discardConfirm'))) return
  draftUpdating.value = true
  try {
    await discardWechatRpaDraft(props.configId, d.outbound_id)
    await loadAll()
  } catch (e: any) {
    error.value = e.message || ''
  } finally {
    draftUpdating.value = false
  }
}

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

function draftReasonLabel(reason: string) {
  if (!reason) return ''
  return t(`saasChannel.channelConfig.wechatRpa.detail.draftReason.${reason}`)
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
