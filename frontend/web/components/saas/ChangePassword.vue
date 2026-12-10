<template>
  <div class="min-h-screen bg-gradient-to-br from-gray-900 via-gray-800 to-gray-900 flex items-center justify-center p-4">
    <div class="bg-white rounded-2xl shadow-2xl w-full max-w-md overflow-hidden relative">
      <!-- 关闭按钮（非强制改密时显示） -->
      <button
        v-if="!isForceMode"
        @click="goBack"
        class="absolute top-4 right-4 w-8 h-8 flex items-center justify-center rounded-full text-muted hover:text-default hover:bg-surface-hover transition-colors z-10"
        :aria-label="$t('common.button.close')"
      >
        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
        </svg>
      </button>
      <div class="px-8 pt-8 pb-6">
        <h1 class="text-2xl font-bold text-default text-center mb-1">{{ $t('saasTenant.changePassword.title') }}</h1>
        <p class="text-sm text-muted text-center mb-8">{{ $t('saasTenant.changePassword.subtitle') }}</p>

        <!-- 强制改密提示横幅 -->
        <div v-if="isForceMode" class="mb-6 px-4 py-3 rounded-lg bg-warning-50 border border-warning-200">
          <p class="text-sm text-warning-700">{{ $t('saasTenant.changePassword.forceNotice') }}</p>
        </div>

        <template v-if="!success">
          <!-- 旧密码 -->
          <div class="mb-4">
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.changePassword.oldPasswordLabel') }}</label>
            <div class="relative">
              <input
                v-model="oldPassword"
                :type="showPasswords ? 'text' : 'password'"
                :placeholder="$t('saasTenant.changePassword.oldPasswordPlaceholder')"
                autocomplete="current-password"
                class="w-full px-4 pr-11 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400 [&::-ms-reveal]:hidden [&::-ms-clear]:hidden"
                @keyup.enter="handleSubmit"
              />
              <button
                type="button"
                class="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted hover:text-default focus:outline-none focus-visible:text-primary-500 cursor-pointer"
                :aria-label="showPasswords ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                :aria-pressed="showPasswords"
                :title="showPasswords ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                @click="showPasswords = !showPasswords"
              >
                <svg v-if="showPasswords" class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M3.98 8.223A10.477 10.477 0 0 0 1.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.451 10.451 0 0 1 12 4.5c4.756 0 8.773 3.162 10.065 7.498a10.522 10.522 0 0 1-4.293 5.774M6.228 6.228 3 3m3.228 3.228 3.65 3.65m7.894 7.894L21 21m-3.228-3.228-3.65-3.65m0 0a3 3 0 1 0-4.243-4.243m4.242 4.242L9.88 9.88" />
                </svg>
                <svg v-else class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z" />
                  <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" />
                </svg>
              </button>
            </div>
          </div>

          <!-- 新密码 -->
          <div class="mb-4">
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.resetPassword.newPasswordLabel') }}</label>
            <div class="relative">
              <input
                v-model="newPassword"
                :type="showPasswords ? 'text' : 'password'"
                :placeholder="$t('saasTenant.resetPassword.newPasswordPlaceholder')"
                autocomplete="new-password"
                class="w-full px-4 pr-11 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400 [&::-ms-reveal]:hidden [&::-ms-clear]:hidden"
                @keyup.enter="handleSubmit"
              />
              <button
                type="button"
                class="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted hover:text-default focus:outline-none focus-visible:text-primary-500 cursor-pointer"
                :aria-label="showPasswords ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                :aria-pressed="showPasswords"
                :title="showPasswords ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                @click="showPasswords = !showPasswords"
              >
                <svg v-if="showPasswords" class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M3.98 8.223A10.477 10.477 0 0 0 1.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.451 10.451 0 0 1 12 4.5c4.756 0 8.773 3.162 10.065 7.498a10.522 10.522 0 0 1-4.293 5.774M6.228 6.228 3 3m3.228 3.228 3.65 3.65m7.894 7.894L21 21m-3.228-3.228-3.65-3.65m0 0a3 3 0 1 0-4.243-4.243m4.242 4.242L9.88 9.88" />
                </svg>
                <svg v-else class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z" />
                  <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" />
                </svg>
              </button>
            </div>
            <p class="text-xs text-muted mt-1">{{ passwordRuleMsg }}</p>
          </div>

          <!-- 确认新密码 -->
          <div class="mb-4">
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.resetPassword.confirmPasswordLabel') }}</label>
            <div class="relative">
              <input
                v-model="confirmPassword"
                :type="showPasswords ? 'text' : 'password'"
                :placeholder="$t('saasTenant.resetPassword.confirmPasswordPlaceholder')"
                autocomplete="new-password"
                class="w-full px-4 pr-11 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400 [&::-ms-reveal]:hidden [&::-ms-clear]:hidden"
                @keyup.enter="handleSubmit"
              />
              <button
                type="button"
                class="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted hover:text-default focus:outline-none focus-visible:text-primary-500 cursor-pointer"
                :aria-label="showPasswords ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                :aria-pressed="showPasswords"
                :title="showPasswords ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                @click="showPasswords = !showPasswords"
              >
                <svg v-if="showPasswords" class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M3.98 8.223A10.477 10.477 0 0 0 1.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.451 10.451 0 0 1 12 4.5c4.756 0 8.773 3.162 10.065 7.498a10.522 10.522 0 0 1-4.293 5.774M6.228 6.228 3 3m3.228 3.228 3.65 3.65m7.894 7.894L21 21m-3.228-3.228-3.65-3.65m0 0a3 3 0 1 0-4.243-4.243m4.242 4.242L9.88 9.88" />
                </svg>
                <svg v-else class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z" />
                  <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" />
                </svg>
              </button>
            </div>
          </div>

          <p v-if="errorMessage" class="text-sm text-danger-600 mb-4">{{ errorMessage }}</p>

          <button
            @click="handleSubmit"
            :disabled="changingPassword"
            class="w-full py-3 bg-primary-500 hover:bg-primary-700 disabled:bg-gray-300 text-white rounded-lg font-medium transition-colors"
          >
            {{ changingPassword ? $t('saasTenant.changePassword.submitting') : $t('saasTenant.changePassword.submit') }}
          </button>
        </template>

        <!-- 成功态 -->
        <div v-else class="text-center py-4">
          <div class="w-12 h-12 mx-auto mb-4 rounded-full bg-success-100 flex items-center justify-center">
            <svg class="w-6 h-6 text-success-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />
            </svg>
          </div>
          <h2 class="text-xl font-bold text-default mb-2">{{ $t('saasTenant.changePassword.successTitle') }}</h2>
          <p class="text-sm text-muted mb-6">{{ $t('saasTenant.changePassword.successRedirect') }}</p>
          <button
            @click="goBack"
            class="w-full py-3 bg-primary-500 hover:bg-primary-700 text-white rounded-lg font-medium transition-colors"
          >
            {{ $t('saasTenant.changePassword.backToChat') }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { changePassword } from '@/api/auth'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { useToast } from 'vue-toastification'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const toast = useToast()
const { admin, isLoggedIn } = useTenantAuth()

// 强制改密模式：登录后携带 force=1 进入，成功前不可返回
const isForceMode = computed(() => route.query.force === '1')

// 未登录直接回登录页
if (!isLoggedIn.value && !admin.value) {
  const tenantId = route.params.tenant_id as string
  router.replace(`/t/${tenantId}/login`)
}

const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const showPasswords = ref(false)
const errorMessage = ref('')
const changingPassword = ref(false)
const success = ref(false)

const passwordRuleMsg = computed(() => t('saasTenant.resetPassword.passwordRuleMsg'))

function goBack() {
  const tenantId = route.params.tenant_id as string
  router.push(`/t/${tenantId}`)
}

async function handleSubmit() {
  if (changingPassword.value) return
  errorMessage.value = ''

  if (!oldPassword.value) {
    errorMessage.value = t('saasTenant.changePassword.msg.oldPasswordRequired')
    return
  }
  const passwordRule = /^(?=.*[A-Za-z])(?=.*\d).{8,50}$/
  if (!passwordRule.test(newPassword.value)) {
    errorMessage.value = t('saasTenant.resetPassword.msg.passwordRuleViolated', { msg: passwordRuleMsg.value })
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    errorMessage.value = t('saasTenant.resetPassword.msg.passwordMismatch')
    return
  }
  if (newPassword.value === oldPassword.value) {
    errorMessage.value = t('saasTenant.changePassword.msg.sameAsOld')
    return
  }

  changingPassword.value = true
  try {
    const res = await changePassword(oldPassword.value, newPassword.value)
    if (res.success) {
      success.value = true
      toast.success(t('saasTenant.changePassword.successTitle'))
    } else {
      errorMessage.value = res.message || t('saasTenant.changePassword.msg.failed')
    }
  } catch (e: any) {
    errorMessage.value = e?.message || t('saasTenant.changePassword.msg.failed')
  } finally {
    changingPassword.value = false
  }
}
</script>
