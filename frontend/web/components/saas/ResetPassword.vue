<template>
  <div class="min-h-screen bg-gradient-to-br from-gray-900 via-gray-800 to-gray-900 flex items-center justify-center p-4">
    <div class="bg-white rounded-2xl shadow-2xl w-full max-w-md overflow-hidden relative">
      <!-- 关闭按钮 -->
      <button
        @click="handleClose"
        class="absolute top-4 right-4 w-8 h-8 flex items-center justify-center rounded-full text-muted hover:text-default hover:bg-surface-hover transition-colors z-10"
        :aria-label="$t('common.button.close')"
      >
        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
        </svg>
      </button>
      <div class="px-8 pt-8 pb-6">
        <h1 class="text-2xl font-bold text-default text-center mb-1">{{ isLoggedInMode ? $t('saasTenant.resetPassword.titleLoggedIn') : $t('saasTenant.resetPassword.titleReset') }}</h1>
        <p class="text-sm text-muted text-center mb-8">{{ isLoggedInMode ? $t('saasTenant.resetPassword.subtitleLoggedIn') : $t('saasTenant.resetPassword.subtitleReset') }}</p>

        <!-- 步骤1：验证手机号和图形验证码 -->
        <div v-if="step === 1" class="space-y-4">
          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.auth.phoneLabel') }}</label>
            <input
              v-model="phone"
              type="tel"
              :placeholder="$t('saasTenant.auth.phonePlaceholder')"
              maxlength="11"
              :disabled="isLoggedInMode"
              class="w-full px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400 disabled:bg-gray-200 disabled:text-muted"
            />
          </div>

          <!-- 图形验证码 -->
          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.auth.captchaLabel') }}</label>
            <div class="flex gap-2">
              <input
                v-model="captchaCode"
                type="text"
                :placeholder="$t('saasTenant.auth.captchaPlaceholder')"
                maxlength="4"
                class="flex-1 px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400"
                @keyup.enter="handleSendCode"
              />
              <div
                class="w-24 h-12 bg-gray-200 rounded-lg cursor-pointer flex items-center justify-center select-none overflow-hidden"
                @click="refreshCaptcha"
                :title="$t('saasTenant.auth.clickRefresh')"
              >
                <img v-if="captchaSvg" :src="'data:image/svg+xml;base64,' + captchaSvg" :alt="$t('saasTenant.auth.captchaAlt')" class="w-full h-full" />
                <span v-else class="text-muted text-sm">{{ $t('saasTenant.auth.loading') }}</span>
              </div>
            </div>
          </div>

          <button
            @click="handleSendCode"
            :disabled="isSendingCode"
            class="w-full py-3 bg-primary-500 hover:bg-primary-700 disabled:bg-gray-300 text-white rounded-lg font-medium transition-colors"
          >
            {{ isSendingCode ? $t('saasTenant.resetPassword.sending') : $t('saasTenant.resetPassword.sendSmsCode') }}
          </button>

          <div v-if="!isLoggedInMode" class="text-center">
            <router-link :to="loginUrl" class="text-sm text-primary-500 hover:text-primary-600">
              {{ $t('saasTenant.resetPassword.backToLogin') }}
            </router-link>
          </div>
        </div>

        <!-- 步骤2：输入短信验证码和新密码 -->
        <div v-else class="space-y-4">
          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.resetPassword.smsCodeLabel') }}</label>
            <div class="flex gap-2">
              <input
                v-model="smsCode"
                type="text"
                inputmode="numeric"
                pattern="[0-9]*"
                :placeholder="$t('saasTenant.resetPassword.smsCodePlaceholder')"
                maxlength="6"
                autocomplete="one-time-code"
                class="flex-1 px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400"
                @keyup.enter="handleResetPassword"
              />
              <button
                @click="resendSmsCode"
                :disabled="cooldown > 0"
                class="px-4 py-3 bg-surface-hover border border-hover rounded-lg text-primary-500 hover:bg-gray-200 disabled:text-muted transition-colors whitespace-nowrap"
              >
                {{ cooldown > 0 ? `${cooldown}s` : $t('saasTenant.resetPassword.resend') }}
              </button>
            </div>
          </div>

          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.resetPassword.newPasswordLabel') }}</label>
            <input
              v-model="newPassword"
              type="password"
              :placeholder="$t('saasTenant.resetPassword.newPasswordPlaceholder')"
              autocomplete="new-password"
              class="w-full px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400"
              @keyup.enter="handleResetPassword"
            />
          </div>

          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.resetPassword.confirmPasswordLabel') }}</label>
            <input
              v-model="confirmPassword"
              type="password"
              :placeholder="$t('saasTenant.resetPassword.confirmPasswordPlaceholder')"
              autocomplete="new-password"
              class="w-full px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400"
              @keyup.enter="handleResetPassword"
            />
          </div>

          <!-- 密码规则提示 -->
          <div class="p-3 bg-amber-50 border border-amber-200 rounded-lg">
            <p class="text-sm text-amber-700">{{ passwordMsg }}</p>
          </div>

          <button
            @click="handleResetPassword"
            :disabled="isLoading"
            class="w-full py-3 bg-primary-500 hover:bg-primary-700 disabled:bg-gray-300 text-white rounded-lg font-medium transition-colors"
          >
            {{ isLoading ? $t('saasTenant.resetPassword.processing') : $t('saasTenant.resetPassword.confirmReset') }}
          </button>

          <div class="text-center">
            <a href="#" @click.prevent="step = 1" class="text-sm text-primary-500 hover:text-primary-600">
              {{ $t('saasTenant.resetPassword.prevStep') }}
            </a>
          </div>
        </div>

        <!-- 成功提示 -->
        <div v-if="step === 'success'" class="text-center py-8">
          <div class="w-16 h-16 bg-success-100 rounded-full flex items-center justify-center mx-auto mb-4">
            <svg class="w-8 h-8 text-success-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
            </svg>
          </div>
          <h2 class="text-xl font-bold text-default mb-2">{{ $t('saasTenant.resetPassword.successTitle') }}</h2>
          <p class="text-sm text-muted mb-6">{{ $t('saasTenant.resetPassword.successRedirect') }}</p>
          <!-- Toast 提示 -->
          <div class="fixed top-8 left-1/2 -translate-x-1/2 px-6 py-3 bg-success-500 text-white rounded-lg shadow-lg z-50">
            {{ $t('saasTenant.resetPassword.successRedirect') }}
          </div>
        </div>

        <div v-if="errorMessage" class="mt-4 p-3 bg-danger-50 border border-danger-200 rounded-lg text-danger-600 text-sm">
          {{ errorMessage }}
        </div>
      </div>

      <div class="px-8 pb-6">
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { getCaptcha, sendResetPasswordCode, resetPassword } from '@/api/auth'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { admin, logout } = useTenantAuth()

// 判断是否为已登录用户修改密码模式（从租户前台侧边栏进入）
const isLoggedInMode = computed(() => !!admin.value?.phone)
const tenantId = computed(() =>
  (route.params.tenant_id as string) || (route.query.tenant_id as string) || ''
)
const loginUrl = computed(() =>
  tenantId.value ? `/t/${tenantId.value}/login` : '/portal/login'
)

// 默认密码规则提示
const DEFAULT_PASSWORD_MSG_KEY = 'saasTenant.resetPassword.passwordRuleMsg'

const step = ref<1 | 2 | 'success'>(1)
const phone = ref('')
const captchaCode = ref('')
const captchaId = ref('')
const captchaSvg = ref('')
const smsCode = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const passwordMsg = ref(t(DEFAULT_PASSWORD_MSG_KEY))

const isSendingCode = ref(false)
const isLoading = ref(false)
const errorMessage = ref('')
const cooldown = ref(0)

let cooldownTimer: number | null = null

// 获取图形验证码
async function refreshCaptcha() {
  try {
    const res = await getCaptcha()
    if (res.success) {
      captchaId.value = res.captcha_id || ''
      captchaSvg.value = res.svg_base64 || ''
    }
  } catch (e) {
    console.error('获取图形验证码失败:', e)
  }
}

// 发送短信验证码
async function handleSendCode() {
  if (isSendingCode.value) return
  if (!phone.value || phone.value.length !== 11) {
    errorMessage.value = t('saasTenant.resetPassword.msg.phoneInvalid')
    return
  }
  if (!captchaCode.value) {
    errorMessage.value = t('saasTenant.resetPassword.msg.captchaRequired')
    return
  }

  isSendingCode.value = true
  errorMessage.value = ''

  try {
    const res = await sendResetPasswordCode({
      phone: phone.value,
      captcha_code: captchaCode.value,
      captcha_id: captchaId.value,
      tenant_id: tenantId.value || undefined
    })
    if (res.success) {
      step.value = 2
      startCooldown()
    } else {
      errorMessage.value = res.message || t('saasTenant.resetPassword.msg.sendFailed')
      refreshCaptcha()
      captchaCode.value = ''
    }
  } catch (e: any) {
    errorMessage.value = e.message || t('saasTenant.resetPassword.msg.sendFailed')
    refreshCaptcha()
    captchaCode.value = ''
  } finally {
    isSendingCode.value = false
  }
}

// 重新发送短信验证码
async function resendSmsCode() {
  if (cooldown.value > 0) return
  captchaCode.value = ''
  await refreshCaptcha()
  step.value = 1
}

// 开始倒计时
function startCooldown() {
  cooldown.value = 60
  cooldownTimer = window.setInterval(() => {
    cooldown.value--
    if (cooldown.value <= 0 && cooldownTimer) {
      clearInterval(cooldownTimer)
    }
  }, 1000)
}

// 重置密码
async function handleResetPassword() {
  if (isLoading.value) return
  if (!smsCode.value) {
    errorMessage.value = t('saasTenant.resetPassword.msg.smsCodeRequired')
    return
  }
  if (!newPassword.value) {
    errorMessage.value = t('saasTenant.resetPassword.msg.newPasswordRequired')
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    errorMessage.value = t('saasTenant.resetPassword.msg.passwordMismatch')
    return
  }
  // 前端密码规则校验
  const passwordRule = /^(?=.*[A-Za-z])(?=.*\d).{8,50}$/
  if (!passwordRule.test(newPassword.value)) {
    errorMessage.value = t('saasTenant.resetPassword.msg.passwordRuleViolated', { msg: passwordMsg.value })
    return
  }

  isLoading.value = true
  errorMessage.value = ''

  try {
    const res = await resetPassword({
      phone: phone.value,
      sms_code: smsCode.value,
      new_password: newPassword.value,
      tenant_id: tenantId.value || undefined
    })
    if (res.success) {
      step.value = 'success'
      // 已登录用户修改密码后清除登录态
      if (isLoggedInMode.value) {
        await logout()
      }
      // 3秒后自动跳转到登录页
      setTimeout(() => {
        window.location.href = loginUrl.value
      }, 3000)
    } else {
      errorMessage.value = res.message || t('saasTenant.resetPassword.msg.resetFailed')
    }
  } catch (e: any) {
    errorMessage.value = e.message || t('saasTenant.resetPassword.msg.resetFailed')
  } finally {
    isLoading.value = false
  }
}

onMounted(() => {
  refreshCaptcha()
  // 已登录模式下预填充手机号
  if (isLoggedInMode.value && admin.value?.phone) {
    phone.value = admin.value.phone
  }
})

// 关闭页面
function handleClose() {
  if (isLoggedInMode.value) {
    router.push(tenantId.value ? `/t/${tenantId.value}` : '/portal')
  } else {
    router.push(loginUrl.value)
  }
}

onUnmounted(() => {
  if (cooldownTimer) clearInterval(cooldownTimer)
})
</script>