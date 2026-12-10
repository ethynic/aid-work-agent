<template>
  <!-- 钉钉通知渠道行（钉钉任务通知接入，2026-11-16）：无卡片外壳，嵌入父级
       「通知渠道」卡片；绑定仅手机号识别命中自动完成（本期无 OAuth 弹窗），
       未命中行下方提示 -->
  <div>
    <div class="flex items-center gap-3 py-3.5 border-t border-gray-100">
      <div class="w-9 h-9 rounded-[10px] bg-primary-50 text-primary-600 flex items-center justify-center flex-none">
        <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M13 10V3L4 14h7v7l9-11h-7z" /></svg>
      </div>
      <div class="flex-1 min-w-0">
        <div class="text-sm font-semibold text-default">{{ $t('notifications.dingtalk.title') }} <BaseBadge v-if="!loading && status?.app_available" :intent="notifyOn ? 'success' : 'neutral'">{{ notifyOn ? $t('notifications.state.on') : bound ? $t('notifications.state.bound') : $t('notifications.state.unbound') }}</BaseBadge></div>
        <div class="text-xs text-gray-500 mt-0.5">{{ dingtalkRowDesc }}</div>
      </div>
      <template v-if="!loading && status?.app_available">
        <button v-if="bound" class="text-sm text-primary-600 hover:underline cursor-pointer flex-none" :disabled="busy" @click="unbind">{{ $t('notifications.state.unbind') }}</button>
        <BaseSwitch :model-value="notifyOn" :disabled="busy || !bound || !targetActive" :aria-label="$t('notifications.dingtalk.switchLabel')" @update:model-value="toggleDingtalk" />
      </template>
    </div>
    <p v-if="!loading && status && !status.app_available" class="text-xs text-gray-500 -mt-1 pb-1">{{ $t('notifications.dingtalk.notConfigured') }}</p>
    <p v-else-if="!loading && suggestMissed" class="text-xs text-gray-500 -mt-1 pb-1">{{ $t('notifications.dingtalk.suggestMissed') }}</p>
    <p v-else-if="!loading && bound && !targetActive" class="text-xs text-warning-700 -mt-1 pb-1">{{ $t('notifications.dingtalk.targetNotReady') }}</p>
    <p v-if="error" role="alert" class="text-sm text-danger-600 pb-1">{{ error }}</p>
    <p v-if="notice" role="status" class="text-sm text-success-700 pb-1">{{ notice }}</p>
  </div>
</template>
<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseSwitch from '@/components/ui/BaseSwitch.vue'
import { notificationsAPI, type DingtalkBindStatus, type DingtalkBindSuggest } from '@/api/notifications'

// 钉钉任务通知行（2026-11-16，对齐飞书 FeishuTaskNotifyCard 行结构）：
// 本期无 OAuth——未绑定时手机号识别（suggest 只读）命中即自动 confirm 绑定；
// 未命中行下方提示（刷新页面重试）。开关只控制 dingtalk_app 偏好行；target 由
// 服务端绑定落库时登记。

// 绑定落库成功但通知 target 登记失败（对齐企微/飞书评审回炉 P2-4）：显式警示
// （文案走 notifications.state.registerFailed，经 t() 取当前语言）

// 绑定/偏好操作错误码 → 用户提示 key（其余错误展示通用文案，不暴露原始错误码）
const ERROR_KEYS: Record<string, string> = {
  NOTIFICATION_DINGTALK_APP_UNAVAILABLE: 'notifications.dingtalk.notConfigured',
  NOTIFICATION_PROVIDER_UNAVAILABLE: 'notifications.dingtalk.notConfigured',
  NOTIFICATION_DINGTALK_BIND_TAKEN: 'notifications.dingtalk.taken',
  NOTIFICATION_DINGTALK_BIND_MISMATCH: 'notifications.dingtalk.mismatch',
  NOTIFICATION_BIND_PHONE_REQUIRED: 'notifications.dingtalk.phoneRequired',
}

function describe(error: unknown, fallback: string): string {
  const code = (error as { code?: string } | null)?.code
  if (code && ERROR_KEYS[code]) return t(ERROR_KEYS[code])
  const message = error instanceof Error ? error.message : ''
  // request() 失败时 message 即错误码（如 NOTIFICATION_*），不直接暴露给用户
  return message && !message.startsWith('NOTIFICATION_') && !message.startsWith('HTTP_') ? message : fallback
}

const loading = ref(true), busy = ref(false), error = ref(''), notice = ref('')
const { t } = useI18n()
const status = ref<DingtalkBindStatus | null>(null)
const suggest = ref<DingtalkBindSuggest | null>(null)
const suggestDone = ref(false)

const bound = computed(() => !!status.value?.bound)
const targetActive = computed(() => status.value?.target_state === 'active')
const notifyOn = computed(() => bound.value && targetActive.value && preferenceEnabled.value)
const preferenceEnabled = ref(false)
// 手机号识别明确未命中（matched:false）→ 行下方提示；suggest 接口失败不提示
const suggestMissed = computed(() => !bound.value && suggest.value?.matched === false)
// 行说明（对齐飞书行口径）：绑定状态融入说明文字；未配置租户时由行下方提示条说明
const dingtalkRowDesc = computed(() => {
  if (!status.value?.app_available) return t('notifications.dingtalk.desc')
  if (bound.value) return `${t('notifications.dingtalk.desc')}${status.value?.name ? ' · ' + t('notifications.state.boundWith', { name: status.value.name }) : ''}`
  return suggest.value?.matched ? t('notifications.dingtalk.recognizing') : t('notifications.dingtalk.descRecognizing')
})
const emit = defineEmits<{ availability: [available: boolean] }>()

async function refresh() {
  loading.value = true; error.value = ''
  try {
    status.value = await notificationsAPI.dingtalkBindStatus()
    emit('availability', status.value.app_available === true)
    const prefs = await notificationsAPI.preferences()
    preferenceEnabled.value = prefs.preferences.some(p => p.category === 'task' && p.channel === 'dingtalk_app' && p.enabled)
    // 未绑定时手机号识别（只读）；失败静默，不阻塞行展示。
    // 命中即自动完成绑定（服务端二次核实仍在 confirm 内）；未命中行下方提示。
    if (!bound.value && !suggestDone.value) {
      suggestDone.value = true
      try {
        suggest.value = await notificationsAPI.dingtalkBindSuggest()
        if (suggest.value?.matched && suggest.value?.userid) {
          try {
            const result = await notificationsAPI.dingtalkBindConfirm(suggest.value.userid)
            await refresh()
            if (result.target_registered === false) error.value = t('notifications.state.registerFailed')
            else notice.value = t('notifications.dingtalk.autoBoundNotice')
            return
          } catch (e) { error.value = describe(e, t('notifications.errors.autoBindFailed')) }
        }
      } catch (e) {
        // suggest 失败：已映射错误码（如未登记手机号）给出提示；503（租户未
        // 配置渠道）静默——行下方提示条已说明，不重复通用失败文案
        // （对齐飞书行交互，用户反馈 2026-11-16）
        suggest.value = null
        if ((e as { status?: number } | null)?.status !== 503) {
          error.value = describe(e, t('notifications.errors.autoBindFailed'))
        }
      }
    }
  } catch (e) { error.value = describe(e, t('notifications.dingtalk.readFailed')) }
  finally { loading.value = false }
}

// 开关切换单一入口：开=启用偏好；关=停用偏好
function toggleDingtalk(on: boolean) {
  if (on === notifyOn.value) return
  return on ? enable() : disable()
}

async function enable() {
  busy.value = true; error.value = ''
  try {
    await notificationsAPI.dingtalkSetPreference(true)
    preferenceEnabled.value = true
    notice.value = t('notifications.dingtalk.enabledNotice')
  } catch (e) { error.value = describe(e, t('notifications.errors.enableFailed')) }
  finally { busy.value = false }
}

async function disable() {
  busy.value = true; error.value = ''
  try {
    await notificationsAPI.dingtalkSetPreference(false)
    preferenceEnabled.value = false
    notice.value = t('notifications.dingtalk.disabledNotice')
  } catch (e) { error.value = describe(e, t('notifications.errors.disableFailed')) }
  finally { busy.value = false }
}

async function unbind() {
  busy.value = true; error.value = ''
  try {
    await notificationsAPI.dingtalkBindUnbind()
    // 解绑后不再自动重识别（重识别命中会立刻自动重绑，用户无法保持解绑态）；
    // 页面刷新重新挂载后可重新识别绑定
    suggestDone.value = true
    notice.value = t('notifications.dingtalk.unboundNotice')
    await refresh()
  } catch (e) { error.value = describe(e, t('notifications.errors.unbindFailed')) }
  finally { busy.value = false }
}

onMounted(() => { void refresh() })
</script>
