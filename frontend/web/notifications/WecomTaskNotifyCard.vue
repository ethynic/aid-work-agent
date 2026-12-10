<template>
  <!-- 嵌入「通知渠道」卡片，开启通知时才识别企微账号。 -->
  <div>
    <div class="flex items-center gap-3 py-3.5">
      <div class="w-9 h-9 rounded-[10px] bg-success-50 text-success-700 flex items-center justify-center flex-none">
        <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M8 10h8M8 14h5M21 12a9 9 0 11-18 0 9 9 0 0118 0zM7 17l-4 3 1-4" /></svg>
      </div>
      <div class="flex-1 min-w-0">
        <div class="text-sm font-semibold text-default">{{ $t('notifications.wecom.title') }} <BaseBadge v-if="!loading && status?.app_available" :intent="notifyOn ? 'success' : 'neutral'">{{ notifyOn ? $t('notifications.state.on') : bound ? $t('notifications.state.bound') : $t('notifications.state.unbound') }}</BaseBadge></div>
        <div class="text-xs text-gray-500 mt-0.5">{{ wecomRowDesc }}</div>
      </div>
      <template v-if="!loading && status?.app_available">
        <button v-if="bound" class="text-sm text-primary-600 hover:underline cursor-pointer flex-none" :disabled="busy" @click="unbind">{{ $t('notifications.state.unbind') }}</button>
        <BaseSwitch :model-value="notifyOn" :disabled="busy || (bound && !targetActive)" :aria-label="$t('notifications.wecom.switchLabel')" @update:model-value="toggleWecom" />
      </template>
    </div>
    <p v-if="!loading && status && !status.app_available" class="text-xs text-gray-500 -mt-1 pb-1">{{ $t('notifications.wecom.notConfigured') }}</p>
    <p v-else-if="!loading && bound && !targetActive" class="text-xs text-warning-700 -mt-1 pb-1">{{ $t('notifications.wecom.targetNotReady') }}</p>
    <p v-if="error" role="alert" class="text-sm text-danger-600 pb-1">{{ error }}</p>
    <p v-if="notice" role="status" class="text-sm text-success-700 pb-1">{{ notice }}</p>
  </div>
  <BaseModal :model-value="bindOpen" :title="$t('notifications.wecom.bindTitle')" @update:model-value="onBindVisibility" size="sm" :show-fullscreen="false">
    <div class="space-y-3 text-sm">
      <p v-if="bindInfo && !inWeCom" class="text-muted">{{ $t('notifications.wecom.oauthNewWindow') }}</p>
      <p v-else-if="bindInfo" class="text-muted">{{ $t('notifications.wecom.oauthRedirect') }}</p>
      <p v-if="bindError" role="alert" class="text-danger-600">{{ bindError }}</p>
    </div>
    <template #footer>
      <div class="flex items-center gap-3">
        <BaseButton v-if="inWeCom && bindInfo" intent="primary" @click="openOauth">{{ $t('notifications.wecom.authInWecom') }}</BaseButton>
        <BaseButton v-else-if="bindInfo" intent="primary" @click="openQrAuth">{{ $t('notifications.wecom.openAuthPage') }}</BaseButton>
        <BaseButton intent="secondary" :disabled="busy" @click="refreshStatus">{{ $t('notifications.wecom.refreshStatus') }}</BaseButton>
        <BaseButton intent="ghost" :disabled="busy" @click="closeBind">{{ $t('common.button.close') }}</BaseButton>
      </div>
    </template>
  </BaseModal>
</template>
<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSwitch from '@/components/ui/BaseSwitch.vue'
import { getTenantScopedKey } from '@/api/tenantStorage'
import { notificationsAPI, type WecomBindStatus, type WecomBindUrl } from '@/api/notifications'

// 企微任务通知卡片（wecom-app-task-notification-design §4.5）：复用浏览器通知
// 卡片骨架——未绑定走绑定流程（PC 新窗口打开企微扫码授权页 / 手机号预填确认，
// 企微内嵌环境直接跳授权链接），已绑定提供开关与解绑。
// 开关只控制 wecom_app 偏好行；target 由服务端绑定落库时登记（设计 §4.3）。

// OAuth 回调落地页(/notification/wecom-bind)与发起页路径不同，token key 需在发起时
// 存入 localStorage 供落地页取用（仅存 key 名，不存凭证本身）；PC 流程授权页在
// 新窗口打开并重定向回落地页，sessionStorage 按标签页隔离，新窗口读不到。
// 复审 2：上下文按 state 分键——两个标签页各拿不同 state 互不覆盖，回调页只
// 消费自己 state 的键
const bindContextKey = (state: string) => `wecom-bind-context:${state}`
// 企业微信内置浏览器 UA 标识：内嵌环境直接跳授权链接，不展示二维码
const WECOM_UA_PATTERN = /wxwork|wecom/i
const POLL_INTERVAL_MS = 3000
const POLL_MAX_TICKS = 100 // ≈state TTL 5 分钟，超时后停止轮询由用户手动刷新
// 绑定落库成功但通知 target 登记失败（评审回炉 P2-4）：显式警示，不再乐观提示成功
// （文案走 notifications.state.registerFailed，经 t() 取当前语言）

// 绑定/偏好操作错误码 → 用户提示 key（其余错误展示通用文案，不暴露原始错误码）
const ERROR_KEYS: Record<string, string> = {
  NOTIFICATION_WECOM_APP_UNAVAILABLE: 'notifications.wecom.notConfigured',
  NOTIFICATION_PROVIDER_UNAVAILABLE: 'notifications.wecom.notConfigured',
  NOTIFICATION_WECOM_BINDING_REQUIRED: 'notifications.wecom.bindingRequired',
  NOTIFICATION_BIND_STATE_INVALID: 'notifications.wecom.stateInvalid',
  NOTIFICATION_BIND_FAILED: 'notifications.wecom.bindFailed',
  NOTIFICATION_BIND_NOT_IN_SCOPE: 'notifications.wecom.notInScope',
  NOTIFICATION_BIND_TAKEN: 'notifications.wecom.taken',
  NOTIFICATION_BIND_MISMATCH: 'notifications.wecom.mismatch',
  NOTIFICATION_BIND_PHONE_REQUIRED: 'notifications.wecom.phoneRequired',
}

function describe(error: unknown, fallback: string): string {
  const code = (error as { code?: string } | null)?.code
  if (code && ERROR_KEYS[code]) return t(ERROR_KEYS[code])
  const message = error instanceof Error ? error.message : ''
  // request() 失败时 message 即错误码（如 NOTIFICATION_*），不直接暴露给用户
  return message && !message.startsWith('NOTIFICATION_') && !message.startsWith('HTTP_') ? message : fallback
}

const route = useRoute()
const { t } = useI18n()
const loading = ref(true), busy = ref(false), error = ref(''), notice = ref('')
const status = ref<WecomBindStatus | null>(null)
const bindOpen = ref(false), bindError = ref('')
const bindInfo = ref<WecomBindUrl | null>(null)
const enableAfterBind = ref(false)

const bound = computed(() => !!status.value?.bound)
const targetActive = computed(() => status.value?.target_state === 'active')
const notifyOn = computed(() => bound.value && targetActive.value && preferenceEnabled.value)
const preferenceEnabled = ref(false)
const inWeCom = computed(() => WECOM_UA_PATTERN.test(navigator.userAgent))
// 行说明（方案 B）：绑定状态融入说明文字；未配置租户时由行下方提示条说明
const wecomRowDesc = computed(() => {
  const description = t('notifications.wecom.desc')
  if (bound.value) return `${description} · ${t('notifications.state.boundWith', { name: status.value?.name || '' })}`
  return description
})
const emit = defineEmits<{ availability: [available: boolean] }>()

async function refresh() {
  loading.value = true; error.value = ''
  try {
    status.value = await notificationsAPI.wecomBindStatus()
    emit('availability', status.value.app_available === true)
    const prefs = await notificationsAPI.preferences()
    preferenceEnabled.value = prefs.preferences.some(p => p.category === 'task' && p.channel === 'wecom_app' && p.enabled)
  } catch (e) { error.value = describe(e, t('notifications.wecom.readFailed')) }
  finally { loading.value = false }
}

function rememberBindContext(state: string) {
  // OAuth 回调落地页用发起页的 token 调 confirm（state 绑定发起用户+租户）；
  // tenant 取发起页路由的租户段（/t/:tenant_id/...；portal 全局发起为空），
  // 回调页据此带 X-Tenant-Id（复审 3：平台管理员 subject 租户由该头决定）
  localStorage.setItem(bindContextKey(state), JSON.stringify({
    token_key: getTenantScopedKey('saas_token'),
    return_path: route.fullPath,
    enable_after_bind: enableAfterBind.value,
    tenant: typeof route.params.tenant_id === 'string' ? route.params.tenant_id : '',
  }))
}

async function openBindDialog() {
  if (bindOpen.value) closeBind()
  const info = await notificationsAPI.wecomBindUrl()
  enableAfterBind.value = true
  bindInfo.value = info
  rememberBindContext(info.state)
  bindOpen.value = true
  startPolling()
}

function openOauth() {
  if (!bindInfo.value) return
  rememberBindContext(bindInfo.value.state)
  window.location.href = bindInfo.value.oauth_url
}

function openQrAuth() {
  // PC 扫码绑定（评审回炉 P1-3）：新窗口打开企微扫码授权页，用户手机扫码
  // 确认后该窗口带 code+state 重定向回落地页（同源 localStorage 有登录态）
  // 完成绑定；本页轮询 status 收起弹窗
  if (!bindInfo.value) return
  rememberBindContext(bindInfo.value.state)
  window.open(bindInfo.value.qr_url, '_blank', 'noopener')
}

// ---------- 扫码等待：轮询绑定状态，授权完成自动收起弹窗 ----------
let pollTimer: ReturnType<typeof setInterval> | null = null
let pollTicks = 0

function startPolling() {
  stopPolling()
  pollTicks = 0
  pollTimer = setInterval(async () => {
    pollTicks += 1
    if (pollTicks > POLL_MAX_TICKS) { stopPolling(); return }
    try {
      const current = await notificationsAPI.wecomBindStatus()
      if (current.bound && bindOpen.value) await refreshStatus()
    } catch { /* 轮询失败静默，等待下一轮或手动刷新 */ }
  }, POLL_INTERVAL_MS)
}

function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

async function refreshStatus() {
  if (loading.value) return
  await refresh()
  if (!bindOpen.value || !bound.value || (enableAfterBind.value && targetActive.value && !notifyOn.value)) return
  bindOpen.value = false
  stopPolling()
  if (!targetActive.value) error.value = t('notifications.state.registerFailed')
  else notice.value = notifyOn.value ? t('notifications.wecom.enabledNotice') : t('notifications.wecom.boundNotice')
}

function closeBind() {
  bindOpen.value = false
  stopPolling()
  if (enableAfterBind.value && bindInfo.value) {
    enableAfterBind.value = false
    // 授权页仍可完成绑定，关闭通知设置中的开启流程后仅绑定账号。
    if (localStorage.getItem(bindContextKey(bindInfo.value.state))) {
      rememberBindContext(bindInfo.value.state)
    }
  }
}

function onBindVisibility(open: boolean) {
  if (!open) closeBind()
}


// 开关切换单一入口：开=启用偏好；关=停用偏好
function toggleWecom(on: boolean) {
  if (busy.value || on === notifyOn.value) return
  return on ? enable() : disable()
}

async function enable() {
  busy.value = true; error.value = ''; bindError.value = ''; notice.value = ''
  try {
    // The OAuth dialog has its own completion/cancellation path.
    if (bindOpen.value) return
    if (!bound.value) {
      const suggested = await notificationsAPI.wecomBindSuggest().catch(() => null)
      if (!suggested?.matched || !suggested.userid) {
        await openBindDialog()
        return
      }
      const result = await notificationsAPI.wecomBindConfirm(suggested.userid)
      await refresh()
      if (result.target_registered === false || !targetActive.value) {
        error.value = t('notifications.state.registerFailed')
        return
      }
    }
    await notificationsAPI.wecomSetPreference(true)
    preferenceEnabled.value = true
    notice.value = t('notifications.wecom.enabledNotice')
  } catch (e) { error.value = describe(e, t('notifications.errors.enableFailed')) }
  finally { busy.value = false }
}

async function disable() {
  busy.value = true; error.value = ''
  try {
    await notificationsAPI.wecomSetPreference(false)
    preferenceEnabled.value = false
    notice.value = t('notifications.wecom.disabledNotice')
  } catch (e) { error.value = describe(e, t('notifications.errors.disableFailed')) }
  finally { busy.value = false }
}

async function unbind() {
  if (busy.value) return
  busy.value = true; error.value = ''
  try {
    await notificationsAPI.wecomBindUnbind()
    notice.value = t('notifications.wecom.unboundNotice')
    await refresh()
  } catch (e) { error.value = describe(e, t('notifications.errors.unbindFailed')) }
  finally { busy.value = false }
}

onMounted(() => { void refresh() })
onUnmounted(() => { stopPolling() })
</script>
