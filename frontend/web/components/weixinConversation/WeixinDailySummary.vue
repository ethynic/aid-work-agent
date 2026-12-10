<template>
  <div class="h-screen flex flex-col bg-canvas">
    <AppHeader
      :title="$t('weixinConversation.app.title')"
      :is-logged-in="isLoggedIn"
      :user="admin"
      @toggle-sidebar="toggleSidebar?.()"
      @logout="logout"
    />
    <main class="flex-1 min-h-0 overflow-y-auto px-4 py-6 sm:px-6">
      <div class="max-w-4xl mx-auto space-y-4">
        <RouterLink class="text-sm text-primary-700 underline" :to="{ query: { tab: 'history' } }">{{ $t('weixinConversation.history.back') }}</RouterLink>
        <BaseCard>
          <section aria-labelledby="weixin-summary-title" class="space-y-4">
            <div class="space-y-1">
              <h1 id="weixin-summary-title" class="m-0 text-xl font-semibold text-default">{{ $t('weixinConversation.daily.title') }}</h1>
              <p class="m-0 text-sm leading-6 text-muted">{{ $t('weixinConversation.daily.hint') }}</p>
            </div>

            <div class="rounded-lg border border-default px-3 py-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <p class="m-0 min-w-0 break-words text-sm text-muted" role="status">{{ deviceStatus }}</p>
              <div class="flex flex-wrap items-center gap-3">
                <RouterLink class="text-sm text-primary-700 underline" :to="{ name: 'tenant-local-tools', params: { tenant_id: tenantId } }">{{ $t('weixinConversation.app.manageDevices') }}</RouterLink>
                <BaseButton type="button" size="sm" intent="ghost" :disabled="loadingDevices" @click="refreshDevices">{{ $t('weixinConversation.daily.refreshDevices') }}</BaseButton>
              </div>
            </div>

            <form class="space-y-4" @submit.prevent="generate">
              <div class="space-y-1.5">
                <label for="weixin-group-name" class="block text-sm font-medium text-default">{{ $t('weixinConversation.common.groupName') }}</label>
                <BaseInput id="weixin-group-name" v-model="targetName" maxlength="128" required :disabled="busy" />
              </div>
              <label class="flex items-start gap-2 text-sm leading-6 text-default">
                <input v-model="confirmed" type="checkbox" class="mt-1.5 shrink-0" :disabled="busy" />
                <span>{{ $t('weixinConversation.daily.consent') }}</span>
              </label>
              <BaseButton type="submit" :disabled="!canGenerate">{{ busy ? $t('weixinConversation.daily.generating') : $t('weixinConversation.daily.generate') }}</BaseButton>
            </form>

            <p v-if="submitError" class="m-0 text-sm text-danger-700" role="alert">{{ submitError }}</p>
          </section>
        </BaseCard>

        <BaseCard v-if="runId">
          <section aria-labelledby="weixin-summary-result" class="space-y-3">
            <h2 id="weixin-summary-result" class="m-0 text-base font-semibold text-default">{{ $t('weixinConversation.daily.resultTitle') }}</h2>
            <div v-if="run?.target_name" class="flex min-w-0 items-start gap-2 rounded-md bg-canvas px-3 py-2">
              <BaseBadge intent="info" size="sm" class="shrink-0">{{ $t('weixinConversation.common.wechatGroup') }}</BaseBadge>
              <span class="min-w-0 break-all text-sm font-medium text-default">{{ run.target_name }}</span>
            </div>
            <p v-if="run?.business_date" class="m-0 text-sm text-muted">{{ run.business_date }} · {{ $t('weixinConversation.common.beijingTime') }}</p>
            <div v-if="pollError" class="flex flex-wrap items-center gap-2">
              <p class="m-0 text-sm text-danger-700" role="alert">{{ pollError }}</p>
              <BaseButton type="button" size="sm" intent="secondary" @click="refreshRun">{{ $t('weixinConversation.common.retryView') }}</BaseButton>
            </div>
            <p v-else-if="!run || activeRun" class="m-0 text-sm text-muted" role="status">
              {{ run?.state === 'queued' ? $t('weixinConversation.daily.waitingDevice') : $t('weixinConversation.daily.reading') }}
            </p>
            <template v-else-if="run.state === 'succeeded'">
              <p v-if="run.partial" class="m-0 text-sm text-warning-700">{{ $t('weixinConversation.daily.partial') }}</p>
              <WeixinSummaryMarkdown v-if="run.summary" :source="run.summary" />
              <p v-else class="m-0 text-sm text-muted">{{ $t('weixinConversation.daily.noMessages') }}</p>
              <p v-if="run.summary && run.message_count !== undefined" class="m-0 text-sm text-muted">{{ $t('weixinConversation.daily.messagesUsed', { count: run.message_count }) }}</p>
            </template>
            <p v-else class="m-0 text-sm text-danger-700" role="alert">{{ runFailure }}</p>
          </section>
        </BaseCard>
      </div>
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onScopeDispose, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { createWeixinSummary, getWeixinSummary, listDevices, type LocalToolDevice, type WeixinSummaryRun } from '@/api/localTools'
import AppHeader from '@/components/AppHeader.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import WeixinSummaryMarkdown from './WeixinSummaryMarkdown.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const toggleSidebar = inject<() => void>('toggleSidebar')
const { admin, isLoggedIn, logout } = useTenantAuth()

const tenantId = computed(() => String(route.params.tenant_id ?? ''))
const runId = computed(() => typeof route.query.run === 'string' ? route.query.run : '')
const targetName = ref('')
const confirmed = ref(false)
const device = ref<LocalToolDevice>()
const loadingDevices = ref(false)
const deviceError = ref('')
const run = ref<WeixinSummaryRun>()
const submitting = ref(false)
const submitError = ref('')
const pollError = ref('')

const activeStates = new Set(['queued', 'claimed', 'running', 'cancel_requested'])
const activeRun = computed(() => Boolean(run.value && activeStates.has(run.value.state)))
const busy = computed(() => submitting.value || activeRun.value || Boolean(runId.value && !run.value && !pollError.value))
const canGenerate = computed(() => Boolean(
  targetName.value.trim() && confirmed.value && device.value && !loadingDevices.value && !busy.value
))
const deviceStatus = computed(() => {
  if (loadingDevices.value) return t('weixinConversation.device.checkingLocal')
  if (deviceError.value) return deviceError.value
  if (!device.value) return t('weixinConversation.device.promptDaily')
  return t('weixinConversation.device.statusWith', {
    name: device.value.name || t('weixinConversation.device.selectedLocal'),
    state: device.value.online ? t('weixinConversation.device.online') : t('weixinConversation.device.offlinePending'),
  })
})

const knownFailureCodes = new Set([
  'UI_CHANGED', 'TARGET_NOT_FOUND', 'TARGET_AMBIGUOUS', 'WEIXIN_NOT_FOUND', 'CONTENT_UNAVAILABLE',
  'SUMMARY_COVERAGE_UNAVAILABLE', 'NO_CREDIT', 'SUMMARY_FAILED', 'EXECUTION_UNKNOWN',
  'WEIXIN_HOST_SERVICES_UNAVAILABLE',
])
const runFailure = computed(() => {
  const code = run.value?.error_code
  return code && knownFailureCodes.has(code)
    ? t(`weixinConversation.daily.fail.${code}`)
    : t('weixinConversation.daily.fail.fallback')
})

let deviceRequest = 0
let submission: AbortController | undefined
let polling: AbortController | undefined
let pollTimer: ReturnType<typeof setTimeout> | undefined

async function refreshDevices() {
  const request = ++deviceRequest
  loadingDevices.value = true
  deviceError.value = ''
  try {
    const devices = await listDevices()
    if (request === deviceRequest) device.value = devices.find(item => item.selected && item.status === 'active')
  } catch (error) {
    if (request === deviceRequest) {
      device.value = undefined
      deviceError.value = (error as Error).message
    }
  } finally {
    if (request === deviceRequest) loadingDevices.value = false
  }
}

function stopPolling() {
  polling?.abort()
  clearTimeout(pollTimer)
}

async function refreshRun() {
  stopPolling()
  if (!runId.value) return
  const request = new AbortController()
  polling = request
  pollError.value = ''
  try {
    const current = await getWeixinSummary(runId.value, request.signal)
    if (request.signal.aborted) return
    run.value = current
    if (activeStates.has(current.state)) pollTimer = setTimeout(refreshRun, 1500)
  } catch (error) {
    if (!request.signal.aborted) pollError.value = (error as Error).message
  }
}

async function generate() {
  const selectedDevice = device.value
  if (!selectedDevice || !canGenerate.value) return
  const request = new AbortController()
  submission = request
  submitting.value = true
  submitError.value = ''
  try {
    const result = await createWeixinSummary(targetName.value, selectedDevice.device_id, request.signal)
    if (request.signal.aborted) return
    confirmed.value = false
    await router.replace({ query: { ...route.query, run: result.id } })
  } catch (error) {
    if (!request.signal.aborted) submitError.value = (error as Error).message
  } finally {
    if (!request.signal.aborted) submitting.value = false
  }
}

watch([targetName, () => device.value?.device_id], () => { confirmed.value = false })

watch(tenantId, () => {
  submission?.abort()
  submitting.value = false
  targetName.value = ''
  confirmed.value = false
  submitError.value = ''
  device.value = undefined
  void refreshDevices()
}, { immediate: true })

watch([tenantId, runId], () => {
  run.value = undefined
  pollError.value = ''
  void refreshRun()
}, { immediate: true })

onScopeDispose(() => {
  deviceRequest++
  submission?.abort()
  stopPolling()
})
</script>
