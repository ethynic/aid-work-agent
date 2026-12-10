<template>
  <div class="h-screen flex flex-col bg-canvas">
    <AppHeader
      :title="text('title')"
      :is-logged-in="isLoggedIn"
      :user="user"
      @toggle-sidebar="toggleSidebar?.()"
      @logout="logout"
    />
    <main class="flex-1 overflow-y-auto space-y-4 p-4 sm:p-6">
      <section class="rounded-lg border border-default bg-surface p-4 sm:p-5 space-y-4">
        <div class="flex flex-wrap justify-between items-center gap-2">
          <div class="min-w-0">
            <h2 class="text-sm font-medium text-default">{{ text('selectedDevice') }}</h2>
            <p class="text-sm text-default mt-1 break-words">{{ device?.name || text(device ? 'unnamedDevice' : 'noDevice') }}</p>
          </div>
          <BaseButton intent="secondary" :disabled="loading || busy !== null" @click="refresh">{{ text('refreshDevice') }}</BaseButton>
        </div>
        <p v-if="loading" class="text-sm text-muted" role="status">{{ text('loadingDevice') }}</p>
        <p v-else-if="status !== 'ready' && !deviceError" class="text-sm text-muted" role="status">{{ text('deviceState.' + status) }}</p>
        <p v-if="deviceError" class="text-sm text-danger-600" role="alert">{{ deviceError }}</p>
        <RouterLink
          v-if="status !== 'ready' && !loading"
          :to="{ name: 'tenant-local-tools', params: { tenant_id: route.params.tenant_id } }"
          class="inline-block text-sm font-medium text-primary-600 hover:underline"
        >{{ text('manageDevices') }}</RouterLink>
        <template v-if="status === 'ready'">
          <p class="text-sm text-muted">{{ text('loginHelp') }}</p>
          <div class="flex flex-wrap gap-2">
            <BaseButton :disabled="loading || busy !== null" @click="run('login')">{{ text(busy === 'login' ? 'openingLogin' : 'scanLogin') }}</BaseButton>
            <BaseButton intent="secondary" :disabled="loading || busy !== null" @click="run('open')">{{ text(busy === 'open' ? 'openingSite' : 'openSite') }}</BaseButton>
          </div>
        </template>
        <p v-if="actionError" class="text-sm text-danger-600" role="alert">{{ actionError }}</p>
        <p v-else-if="result" class="text-sm text-primary-700" role="status">{{ result }}</p>
      </section>
      <XiaohongshuRadar v-if="isInitialized && isLoggedIn" :key="String(route.params.tenant_id)"
        :device-id="device?.device_id ?? null" :readiness="radarStatus" :date-filter-ready="radarDateFilter" :device-busy="loading || busy !== null"
        :default-first-message-template="defaultFirstMessageTemplate" />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import XiaohongshuRadar from './XiaohongshuRadar.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { getXiaohongshuAction, getXiaohongshuDevice, startXiaohongshuAction } from '@/api/localTools'
import type { XiaohongshuAction, XiaohongshuDevice } from '@/api/localTools'

const { t, te } = useI18n()
const text = (key: string) => t('connections.xiaohongshu.' + key)
const route = useRoute()
const { admin, init, isInitialized, isLoggedIn, logout } = useTenantAuth()
const user = computed(() => admin.value ? {
  user_id: admin.value.user_id, username: admin.value.username, phone: admin.value.phone,
} : null)
const toggleSidebar = inject<() => void>('toggleSidebar')

const loading = ref(false)
const device = ref<XiaohongshuDevice['device']>(null)
const status = ref<XiaohongshuDevice['status']>('no_device')
const radarStatus = ref<XiaohongshuDevice['status']>('no_device')
const radarDateFilter = ref(false)
const defaultFirstMessageTemplate = ref('')
const busy = ref<XiaohongshuAction | null>(null)
const result = ref('')
const deviceError = ref('')
const actionError = ref('')
let scope = new AbortController()

async function refresh() {
  const signal = scope.signal
  loading.value = true
  deviceError.value = ''
  result.value = ''
  actionError.value = ''
  try {
    if (!isInitialized.value) await init()
    if (signal.aborted) return
    const view = await getXiaohongshuDevice(signal)
    if (!signal.aborted) {
      device.value = view.device
      status.value = view.status
      radarStatus.value = view.radar_status ?? (view.status === 'ready' ? 'missing_plugin' : view.status)
      radarDateFilter.value = view.radar_date_filter === true
      defaultFirstMessageTemplate.value = view.default_first_message_template ?? ''
    }
  } catch (error) {
    if (!signal.aborted) {
      device.value = null
      status.value = 'no_device'
      radarStatus.value = 'no_device'
      radarDateFilter.value = false
      deviceError.value = error instanceof Error ? error.message : text('deviceQueryFailed')
    }
  } finally {
    if (!signal.aborted) loading.value = false
  }
}

async function run(action: XiaohongshuAction) {
  if (busy.value || loading.value || status.value !== 'ready' || !device.value) return
  const pageSignal = scope.signal
  const request = new AbortController()
  const abort = () => request.abort()
  pageSignal.addEventListener('abort', abort, { once: true })
  const timeout = setTimeout(abort, 95_000)
  busy.value = action
  result.value = ''
  actionError.value = ''
  try {
    const id = await startXiaohongshuAction(action, device.value.device_id, request.signal)
    while (!request.signal.aborted) {
      const view = await getXiaohongshuAction(id, request.signal)
      if (request.signal.aborted) break
      if (view.status === 'failed') {
        actionError.value = te('connections.xiaohongshu.actionErrors.' + view.code)
          ? text('actionErrors.' + view.code) : text('actionNotCompleted')
        return
      }
      if (view.status === 'qr_ready' || view.status === 'opened') {
        result.value = text(view.status === 'qr_ready' ? 'qrReady' : 'siteOpened')
        return
      }
      await new Promise(resolve => setTimeout(resolve, 1000))
    }
    if (!pageSignal.aborted) actionError.value = text('actionUnconfirmed')
  } catch (error) {
    if (!pageSignal.aborted) actionError.value = request.signal.aborted
      ? text('actionUnconfirmed')
      : error instanceof Error ? error.message : text('actionFailed')
  } finally {
    clearTimeout(timeout)
    pageSignal.removeEventListener('abort', abort)
    if (!pageSignal.aborted) busy.value = null
  }
}

watch(() => route.params.tenant_id, () => {
  scope.abort()
  scope = new AbortController()
  busy.value = null
  device.value = null
  status.value = 'no_device'
  radarStatus.value = 'no_device'
  radarDateFilter.value = false
  defaultFirstMessageTemplate.value = ''
  void refresh()
}, { immediate: true })
onBeforeUnmount(() => scope.abort())
</script>
