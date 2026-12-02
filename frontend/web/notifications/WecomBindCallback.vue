<template>
  <div class="min-h-screen bg-canvas flex items-center justify-center p-4">
    <BaseCard :title="$t('notifications.callback.cardTitle')" class="w-full max-w-lg">
      <p v-if="loading" role="status" class="text-muted">{{ $t('notifications.callback.confirming') }}</p>
      <template v-else>
        <p :class="ok ? (warn ? 'text-amber-600' : 'text-success-700') : 'text-danger-600'" role="status">{{ message }}</p>
        <div v-if="!loading" class="mt-4 flex flex-wrap items-center gap-2">
          <BaseButton v-if="ok && returnPath" intent="primary" @click="router.push(returnPath)">{{ $t('notifications.callback.backToSettings') }}</BaseButton>
          <BaseButton v-else-if="!ok && !loggedIn" intent="primary" @click="router.push('/')">{{ $t('notifications.callback.goLogin') }}</BaseButton>
          <BaseButton intent="secondary" @click="router.push('/')">{{ $t('notifications.callback.backHome') }}</BaseButton>
        </div>
      </template>
    </BaseCard>
  </div>
</template>
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import { credentialGet } from '@/platform/credentialStore'
import { notificationsAPI } from '@/api/notifications'

// 企微 OAuth 回调落地页（wecom-app-task-notification-design §4.1/§4.5）：
// 企微授权后重定向到本页（?code&state），用发起页存于 localStorage 的登录态
// 调 /wecom/bind/callback 完成绑定（PC 流程授权页在新窗口打开并重定向回本页，
// sessionStorage 按标签页隔离读不到，故发起侧存 localStorage 同源共享）。
// 未登录场景不越过认证，提示先登录后重新发起。

// 与 WecomTaskNotifyCard 的发起侧约定一致（复审 2：上下文按 state 分键）
const bindContextKey = (state: string) => `wecom-bind-context:${state}`

// 回调处理错误码 → 用户提示 key（与设置卡片同口径；企微账号类文案复用 wecom.*）
const ERROR_KEYS: Record<string, string> = {
  NOTIFICATION_WECOM_APP_UNAVAILABLE: 'notifications.callback.appUnavailable',
  NOTIFICATION_BIND_STATE_INVALID: 'notifications.callback.stateInvalid',
  NOTIFICATION_BIND_FAILED: 'notifications.callback.bindAuthFailed',
  NOTIFICATION_BIND_NOT_IN_SCOPE: 'notifications.wecom.notInScope',
  NOTIFICATION_BIND_TAKEN: 'notifications.wecom.taken',
  NOTIFICATION_BIND_MISMATCH: 'notifications.wecom.mismatch',
}

const route = useRoute(), router = useRouter()
const { t } = useI18n()
const loading = ref(true), ok = ref(false), loggedIn = ref(true), warn = ref(false)
const message = ref('')
// 发起页设置页路径（/t/.../notifications 或 /portal/notifications），校验后用于返回
const returnPath = ref('')

function describe(error: unknown, fallback: string): string {
  const code = (error as { code?: string } | null)?.code
  if (code && ERROR_KEYS[code]) return t(ERROR_KEYS[code])
  const text = error instanceof Error ? error.message : ''
  return text && !text.startsWith('NOTIFICATION_') && !text.startsWith('HTTP_') ? text : fallback
}

async function resolve(): Promise<void> {
  const code = typeof route.query.code === 'string' ? route.query.code : ''
  const state = typeof route.query.state === 'string' ? route.query.state : ''
  // 复审 2：按回调 state 读取对应上下文并只删该键——其他标签页并发绑定
  // 各持不同 state，互不影响；找不到该 state 的上下文走未登录提示路径
  const contextKey = bindContextKey(state)
  let context: { token_key?: string; return_path?: string; tenant?: string; enable_after_bind?: boolean } | null = null
  try { context = JSON.parse(localStorage.getItem(contextKey) || 'null') } catch { context = null }
  // 一次性消费：避免残留旧 return_path / token key 指向
  localStorage.removeItem(contextKey)
  const path = typeof context?.return_path === 'string' ? context.return_path : ''
  if (/^\/(t|portal)\//.test(path)) returnPath.value = path
  if (!code || !state) {
    message.value = t('notifications.callback.invalidLink')
    loading.value = false
    return
  }
  // 落地页路径不在 /t/ /portal 下，token key 必须取发起页存入的（state 绑定发起用户）
  const token = typeof context?.token_key === 'string' ? credentialGet(context.token_key) : null
  if (!token) {
    loggedIn.value = false
    message.value = t('notifications.callback.notLoggedIn')
    loading.value = false
    return
  }
  try {
    // 复审 3：带发起租户 X-Tenant-Id——平台管理员的 subject 租户由该头决定，
    // 缺失会把绑定登记进 global scope（普通用户租户恒取登录态，不受影响）
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
    if (context?.tenant) headers['X-Tenant-Id'] = context.tenant
    const result = await notificationsAPI.wecomBindCallback(code, state, headers)
    ok.value = true
    // 绑定落库成功但 target 登记失败时显式警示，不乐观提示成功（评审回炉 P2-4）
    if (result.target_registered === false) {
      warn.value = true
      message.value = t('notifications.state.registerFailed')
    } else if (context?.enable_after_bind) {
      try {
        await notificationsAPI.wecomSetPreference(true, headers)
        message.value = t('notifications.callback.successEnable', { name: result.name || result.userid })
      } catch (e) {
        warn.value = true
        message.value = describe(e, t('notifications.callback.enableFailed'))
      }
    } else {
      message.value = t('notifications.callback.successPlain', { name: result.name || result.userid })
    }
  } catch (e) {
    if ((e as { status?: number } | null)?.status === 401) {
      loggedIn.value = false
      message.value = t('notifications.callback.sessionExpired')
    } else {
      message.value = describe(e, t('notifications.callback.bindFailed'))
    }
  } finally { loading.value = false }
}

onMounted(() => { void resolve() })
</script>
