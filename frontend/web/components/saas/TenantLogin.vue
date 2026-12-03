<template>
  <div class="min-h-screen bg-gradient-to-br from-gray-900 via-gray-800 to-gray-900 flex items-center justify-center p-4">
    <div class="bg-white rounded-2xl shadow-2xl w-full max-w-md overflow-hidden">
      <div class="px-4 md:px-8 pt-6 pb-6">
        <div class="flex items-center justify-center gap-3 mt-4 mb-1">
          <img
            v-if="logoUrl"
            :src="logoUrl"
            alt="Logo"
            class="w-12 h-12 rounded object-contain"
          />
          <h1 class="text-xl font-bold text-default">{{ pageTitle.title }}</h1>
        </div>

        <!-- 租户状态提示 -->
        <div v-if="tenantStatusMessage" class="text-danger-500 text-sm text-center font-medium mb-6 py-2 px-3 bg-danger-50 rounded border border-danger-200">
          {{ tenantStatusMessage }}
        </div>
        <!-- 租户过期提示 -->
        <div v-if="tenantExpiredMessage" class="text-danger-500 text-sm text-center font-medium mb-6 py-2 px-3 bg-danger-50 rounded border border-danger-200">
          {{ tenantExpiredMessage }}
        </div>
        <!-- 租户即将过期提示 -->
        <div v-else-if="tenantExpiringMessage" class="text-warning-600 text-sm text-center font-medium mb-6 py-2 px-3 bg-warning-50 rounded border border-warning-200">
          {{ tenantExpiringMessage }}
        </div>

        <div class="space-y-3">
          <!-- 手机号或用户名输入 -->
          <div>
            <label class="block text-base text-default mb-1">{{ $t('saasTenant.tenantLogin.identifierLabel') }}</label>
            <input
              v-model="identifier"
              type="text"
              :placeholder="$t('saasTenant.tenantLogin.identifierPlaceholder')"
              autocomplete="username"
              class="w-full px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400"
            />
          </div>

          <!-- 密码输入 -->
          <div>
            <label class="block text-base text-default mb-1">{{ $t('saasTenant.tenantLogin.passwordLabel') }} <span v-if="!isPortalRoute" class="text-sm text-muted mt-1">{{ $t('saasTenant.tenantLogin.firstLoginHint') }}</span> </label>
            <div class="relative">
              <input
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                :placeholder="$t('saasTenant.tenantLogin.passwordPlaceholder')"
                autocomplete="current-password"
                class="w-full pl-4 pr-11 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400 [&::-ms-reveal]:hidden [&::-ms-clear]:hidden"
                @keyup.enter="handleLogin"
              />
              <button
                type="button"
                class="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted hover:text-default focus:outline-none focus-visible:text-primary-500 cursor-pointer"
                :aria-label="showPassword ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                :aria-pressed="showPassword"
                :title="showPassword ? $t('saasTenant.tenantLogin.hidePassword') : $t('saasTenant.tenantLogin.showPassword')"
                @click="showPassword = !showPassword"
              >
                <svg v-if="showPassword" class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M3.98 8.223A10.477 10.477 0 0 0 1.934 12C3.226 16.338 7.244 19.5 12 19.5c.993 0 1.953-.138 2.863-.395M6.228 6.228A10.451 10.451 0 0 1 12 4.5c4.756 0 8.773 3.162 10.065 7.498a10.522 10.522 0 0 1-4.293 5.774M6.228 6.228 3 3m3.228 3.228 3.65 3.65m7.894 7.894L21 21m-3.228-3.228-3.65-3.65m0 0a3 3 0 1 0-4.243-4.243m4.242 4.242L9.88 9.88" />
                </svg>
                <svg v-else class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z" />
                  <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" />
                </svg>
              </button>
            </div>
          </div>

          <!-- 图形验证码 -->
          <div>
            <label class="block text-base text-default mb-1">{{ $t('saasTenant.auth.captchaLabel') }}</label>
            <div class="flex gap-2">
              <input
                v-model="captchaCode"
                type="text"
                :placeholder="$t('saasTenant.auth.captchaPlaceholder')"
                maxlength="4"
                autocomplete="off"
                class="flex-1 px-4 py-3 bg-surface-hover border border-hover rounded-lg text-default placeholder:text-muted focus:outline-none focus:border-primary-400"
                @keyup.enter="handleLogin"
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
            @click="handleLogin"
            :disabled="isLoading"
            class="w-full py-3 bg-primary-500 hover:bg-primary-700 disabled:bg-gray-300 text-white rounded-lg font-medium transition-colors"
          >
            {{ isLoading ? $t('saasTenant.tenantLogin.loggingIn') : $t('saasTenant.tenantLogin.loginBtn') }}
          </button>

          <!-- 忘记密码链接 - 仅租户前台显示 -->
          <div v-if="!isPortalRoute" class="text-center">
            <router-link :to="resetPasswordUrl" class="text-sm text-primary-500 hover:text-primary-600">
              {{ $t('saasTenant.tenantLogin.forgotPassword') }}
            </router-link>
          </div>
        </div>

        <div v-if="errorMessage" class="mt-4 p-3 bg-danger-50 border border-danger-200 rounded-lg text-danger-600 text-sm">
          {{ errorMessage }}
        </div>
      </div>

    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { notificationReturnUrl } from '@/notifications/returnUrl'
import { useToast } from 'vue-toastification'
import { localizeApiError } from '@/i18n/errorCodes'
import { getCaptcha } from '@/api/auth'
import { adminPasswordLogin, getTenantPublicInfo } from '@/api/saasTenant'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { useAgent } from '@/composables/useAgent'
import { useSession } from '@/composables/useSession'
import { useSubagentList } from '@/composables/useSubagentList'

const router = useRouter()
const route = useRoute()
const { setLogin } = useTenantAuth()
const toast = useToast()
const { t } = useI18n()

// 从路由参数获取 tenant_id
const tenantId = computed(() => route.params.tenant_id as string)
const isPortalRoute = computed(() => route.path.includes('/portal'))
const resetPasswordUrl = computed(() =>
  tenantId.value ? `/portal/reset-password?tenant_id=${tenantId.value}` : '/portal/reset-password'
)

const tenantName = ref('')
const logoUrl = ref<string | null>(null)

// 登录页标题动态显示
const pageTitle = computed(() => {
  if (isPortalRoute.value) {
    return { title: t('saasTenant.tenantLogin.portalTitle'), subtitle: '' }
  }
  return { title: tenantName.value || t('saasTenant.tenantLogin.defaultTitle'), subtitle: '' }
})

const identifier = ref('')
const password = ref('')
const showPassword = ref(false)
const captchaCode = ref('')
const captchaId = ref('')
const captchaSvg = ref('')
const isLoading = ref(false)
const errorMessage = ref('')
const tenantExpiredMessage = ref('')
const tenantExpiringMessage = ref('')
const tenantStatusMessage = ref('')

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

async function handleLogin() {
  if (isLoading.value) return
  if (!identifier.value) {
    errorMessage.value = t('saasTenant.tenantLogin.msg.identifierRequired')
    return
  }
  if (!password.value) {
    errorMessage.value = t('saasTenant.tenantLogin.msg.passwordRequired')
    return
  }
  if (!captchaCode.value) {
    errorMessage.value = t('saasTenant.tenantLogin.msg.captchaRequired')
    return
  }

  isLoading.value = true
  errorMessage.value = ''

  try {
    const res = await adminPasswordLogin({
      identifier: identifier.value,
      password: password.value,
      captcha_code: captchaCode.value,
      captcha_id: captchaId.value,
      tenant_id: tenantId.value,
      // 平台管理后台登录：要求必须是平台管理员
      ...(isPortalRoute.value ? { required_role: 'platform_admin' } : {})
    })
    if (res.success && res.token && res.user) {
      // 登录成功后先清空所有缓存（避免同账号多设备时显示旧数据）
      const { clearSessionCache: clearAgentSessionCache, clearSession: clearAgentSession, clearAttachments } = useAgent()
      const { clearSessionCache: clearSessionListCache } = useSession()
      const { clearCache: clearSubagentListCache } = useSubagentList()
      clearAgentSessionCache()
      clearAgentSession()
      clearAttachments()
      clearSessionListCache()
      clearSubagentListCache()

      // 平台管理员的 tenant 可能为 null
      const tenantInfo = res.tenant ? { ...res.tenant, status: res.tenant.status } : null
      if (tenantInfo) {
        await setLogin(res.token, res.user, tenantInfo)
      } else {
        await setLogin(res.token, res.user, { tenant_id: '', company_name: '', plan: 'free', status: 'active' })
      }
      // 显示到期警告
      if (res.expire_warning) {
        toast.warning(res.expire_warning, {
          timeout: 10000,
          closeOnClick: true,
          pauseOnHover: true,
        })
      }
      // 根据当前路由决定跳转
      const notificationReturn = notificationReturnUrl(route.query.return_to)
      // 强制改密：管理员重置密码后首登必须先改密（租户前台，非平台后台）
      if (res.user?.must_change_password && !isPortalRoute.value) {
        router.push(`/t/${tenantId.value}/change-password?force=1`)
        return
      }
      if (notificationReturn) {
        window.location.assign(notificationReturn)
      } else if (isPortalRoute.value) {
        router.push('/portal')
      } else {
        router.push(`/t/${tenantId.value}`)
      }
    } else {
      // 优先按 error_code 本地化（设计 §5.2），无映射回退后端原文
      errorMessage.value = localizeApiError(res.error_code, res.message, t) || t('saasTenant.tenantLogin.msg.loginFailed')
      // 登录失败后刷新验证码
      refreshCaptcha()
      captchaCode.value = ''
    }
  } catch (e: any) {
    errorMessage.value = e.message || t('saasTenant.tenantLogin.msg.loginFailed')
    refreshCaptcha()
    captchaCode.value = ''
  } finally {
    isLoading.value = false
  }
}

onMounted(() => {
  // /t/:tenant_id/login 路径下必须有 tenant_id
  if (!isPortalRoute.value && !tenantId.value) {
    errorMessage.value = t('saasTenant.tenantLogin.msg.missingTenantId')
    return
  }
  refreshCaptcha()

  // 获取租户名称用于标题显示，并检查租户过期状态
  if (tenantId.value) {
    getTenantPublicInfo(tenantId.value).then(res => {
      if (res.success && res.tenant) {
        tenantName.value = res.tenant.company_name
        logoUrl.value = res.tenant.logo_url || null
      }
      // 显示租户状态提示（status_display 为后端动态文案优先；映射仅兜底存储值）
      if (res.tenant?.status && res.tenant.status !== 'active') {
        const statusMap: Record<string, string> = {
          'suspended': t('saasTenant.tenantLogin.status.suspended'),
          'deactivated': t('saasTenant.tenantLogin.status.deactivated')
        }
        const statusDisplay = res.tenant.status_display || statusMap[res.tenant.status] || t('saasTenant.tenantLogin.status.suspended')
        tenantStatusMessage.value = t('saasTenant.tenantLogin.tenantDisabledMsg', { status: statusDisplay })
      }
      // 显示租户过期提示（不影响用户输入账号密码，登录时后端仍会验证）
      if (res.expire_info?.is_expired && res.expire_info.expire_date) {
        tenantExpiredMessage.value = t('saasTenant.tenantLogin.tenantExpiredMsg', { date: res.expire_info.expire_date })
      } else if (res.expire_info?.show_warning && res.expire_info.expire_date) {
        tenantExpiringMessage.value = t('saasTenant.tenantLogin.tenantExpiringMsg', { date: res.expire_info.expire_date })
      }
    }).catch(() => {
      // 获取失败不影响登录，标题保持默认
    })
  }
})
</script>
