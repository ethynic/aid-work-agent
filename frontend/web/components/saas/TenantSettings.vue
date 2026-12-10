<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <!-- Header Bar -->
    <AppHeader
      :title="$t('saasTenant.settings.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
    </AppHeader>

    <!-- Main Content -->
    <div class="flex-1 overflow-y-auto p-6">
      <h1 class="text-2xl font-bold text-default mb-6">{{ $t('saasTenant.settings.title') }}</h1>

      <div v-if="loading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>

      <div v-else class="max-w-lg space-y-6">
        <div class="bg-white rounded-xl shadow-sm border border-default p-6">
          <div class="space-y-4">
            <div>
              <label class="block text-sm text-default mb-1">Logo</label>
              <LogoUpload v-model="form.logo_file_id" :tenant-id="tenantId" />
            </div>
            <div>
              <label class="block text-sm text-default mb-1">{{ $t('saasTenant.settings.companyName') }}</label>
              <input v-model="form.company_name" type="text"
                class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
            </div>
            <div>
              <label class="block text-sm text-default mb-1">{{ $t('saasTenant.settings.contactName') }}</label>
              <input v-model="form.contact_name" type="text"
                class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
            </div>
            <div>
              <label class="block text-sm text-default mb-1">{{ $t('saasTenant.settings.contactPhone') }}</label>
              <input v-model="form.contact_phone" type="tel"
                class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
            </div>
            <div>
              <label class="block text-sm text-default mb-1">{{ $t('saasMisc.tenantSettings.defaultLanguage') }}</label>
              <BaseSelect v-model="form.default_locale" :disabled="saving">
                <option value="">{{ $t('saasMisc.tenantSettings.defaultLanguageZh') }}</option>
                <option value="en">English</option>
              </BaseSelect>
              <p class="mt-1 text-xs text-muted">{{ $t('saasMisc.tenantSettings.defaultLanguageHint') }}</p>
            </div>
          </div>

          <div v-if="message" class="mt-4 p-3 rounded-lg text-sm"
            :class="messageType === 'success' ? 'bg-success-50 border border-success-200 text-success-600' : 'bg-danger-50 border border-danger-200 text-danger-600'">
            {{ message }}
          </div>

          <button
            @click="handleSave"
            :disabled="saving"
            class="mt-6 w-full py-2.5 bg-primary-500 hover:bg-primary-600 disabled:bg-surface-hover text-white rounded-lg font-medium transition-colors"
          >
            {{ saving ? $t('common.state.saving') : $t('saasTenant.settings.saveSettings') }}
          </button>
        </div>

        <!-- 计划任务设置（§15：本租户每人活跃任务上限；全局最短间隔只读） -->
        <div id="tenant-scheduler" class="scroll-mt-4">
          <div class="bg-white rounded-xl shadow-sm border border-default p-6 space-y-4">
            <div>
              <h2 class="text-base font-semibold text-default">{{ $t('saasTenant.settings.scheduler.title') }}</h2>
              <p class="mt-1 text-sm text-muted">{{ $t('saasTenant.settings.scheduler.desc') }}</p>
            </div>
            <div v-if="schedulerLoading" class="text-sm text-muted">{{ $t('saasTenant.settings.scheduler.loading') }}</div>
            <template v-else-if="scheduler">
              <div>
                <label class="block text-sm text-default mb-1">{{ $t('saasTenant.settings.scheduler.minIntervalLabel') }}</label>
                <input type="text" :value="$t('saasTenant.settings.scheduler.minIntervalValue', { hours: scheduler.min_interval_hours })" disabled
                  class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-muted" />
                <p class="mt-1 text-xs text-muted">{{ $t('saasTenant.settings.scheduler.minIntervalHint') }}</p>
              </div>
              <div>
                <label for="tenant-scheduler-max-tasks" class="block text-sm text-default mb-1">{{ $t('saasTenant.settings.scheduler.maxTasksLabel') }}</label>
                <div class="flex items-center gap-2">
                  <input id="tenant-scheduler-max-tasks" v-model="schedulerMaxTasks" type="number" min="1" step="1"
                    class="w-32 px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400"
                    :disabled="schedulerSaving" />
                  <button @click="handleSaveScheduler" :disabled="schedulerSaving"
                    class="px-4 py-2 bg-primary-500 hover:bg-primary-600 disabled:bg-surface-hover text-white rounded-lg text-sm font-medium transition-colors">
                    {{ schedulerSaving ? $t('saasTenant.settings.scheduler.saving') : $t('common.button.save') }}
                  </button>
                  <button v-if="scheduler.max_tasks_per_user !== null" @click="handleResetScheduler" :disabled="schedulerSaving"
                    class="px-4 py-2 border border-hover hover:bg-surface-hover text-default rounded-lg text-sm transition-colors">
                    {{ $t('saasTenant.settings.scheduler.resetDefault') }}
                  </button>
                </div>
                <p class="mt-1 text-xs text-muted">
                  {{ $t('saasTenant.settings.scheduler.effectiveNow', { count: scheduler.effective_max_tasks_per_user }) }}
                  {{ scheduler.max_tasks_per_user === null ? $t('saasTenant.settings.scheduler.usingGlobal') : $t('saasTenant.settings.scheduler.tenantOverride') }}
                  {{ $t('saasTenant.settings.scheduler.effectiveHint') }}
                </p>
              </div>
            </template>
            <div v-else class="text-sm text-danger-600">{{ $t('saasTenant.settings.scheduler.loadFailed') }}</div>
            <div v-if="schedulerMessage" class="p-3 rounded-lg text-sm"
              :class="schedulerMessageType === 'success' ? 'bg-success-50 border border-success-200 text-success-600' : 'bg-danger-50 border border-danger-200 text-danger-600'">
              {{ schedulerMessage }}
            </div>
          </div>
        </div>

        <!-- 显示偏好（会话图片“AI生成”角标开关） -->
        <div class="bg-white rounded-xl shadow-sm border border-default p-6 space-y-4">
          <div>
            <h2 class="text-base font-semibold text-default">{{ $t('saasTenant.settings.prefs.title') }}</h2>
            <p class="mt-1 text-sm text-muted">{{ $t('saasTenant.settings.prefs.desc') }}</p>
          </div>
          <div>
            <label class="flex items-center gap-3 cursor-pointer">
              <input v-model="showAiBadge" type="checkbox" :disabled="prefSaving"
                class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
              <span class="text-sm text-default">{{ $t('saasTenant.settings.prefs.aiBadgeLabel') }}</span>
            </label>
            <p class="mt-1 text-xs text-muted">
              {{ $t('saasTenant.settings.prefs.aiBadgeHint') }}
            </p>
          </div>
          <button @click="handleSavePreferences" :disabled="prefSaving"
            class="px-4 py-2 bg-primary-500 hover:bg-primary-600 disabled:bg-surface-hover text-white rounded-lg text-sm font-medium transition-colors">
            {{ prefSaving ? $t('saasTenant.settings.prefs.saving') : $t('common.button.save') }}
          </button>
          <div v-if="prefMessage" class="p-3 rounded-lg text-sm"
            :class="prefMessageType === 'success' ? 'bg-success-50 border border-success-200 text-success-600' : 'bg-danger-50 border border-danger-200 text-danger-600'">
            {{ prefMessage }}
          </div>
        </div>

      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import AppHeader from '@/components/AppHeader.vue'
import LogoUpload from '@/components/ui/LogoUpload.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { getTenantInfo, updateTenantInfo, getTenantScheduler, updateTenantScheduler, updateTenantPreferences, type TenantSchedulerSettings } from '@/api/saasTenant'
import { useTenantAuth } from '@/composables/useTenantAuth'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const tenantId = computed(() => route.params.tenant_id as string)
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()

// 统一的登录状态检查
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)

// 统一的用户信息
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

// 从 PortalLayout 注入侧边栏状态
const sidebarCollapsed = inject<{ value: boolean }>('sidebarCollapsed')
const toggleSidebarFn = inject<() => void>('toggleSidebar')

// 侧边栏折叠状态
const localSidebarCollapsed = ref(false)
const isSidebarCollapsed = computed({
  get: () => sidebarCollapsed?.value ?? localSidebarCollapsed.value,
  set: (val: boolean) => {
    if (sidebarCollapsed) {
      sidebarCollapsed.value = val
    } else {
      localSidebarCollapsed.value = val
    }
  }
})

function handleToggleSidebar() {
  if (toggleSidebarFn) {
    toggleSidebarFn()
  } else {
    isSidebarCollapsed.value = !isSidebarCollapsed.value
  }
}

async function handleLogout() {
  await tenantLogout()
  router.push(`/t/${tenantId.value}/login`)
}

const loading = ref(true)
const saving = ref(false)
const message = ref('')
const messageType = ref<'success' | 'error'>('success')

const form = ref({
  company_name: '',
  contact_name: '',
  contact_phone: '',
  logo_file_id: null as string | null,
  default_locale: ''
})

async function loadSettings() {
  loading.value = true
  try {
    const res = await getTenantInfo()
    if (res.tenant) {
      form.value = {
        company_name: res.tenant.company_name || '',
        contact_name: res.tenant.contact_name || '',
        contact_phone: res.tenant.contact_phone || '',
        logo_file_id: res.tenant.logo_file_id || null,
        default_locale: res.tenant.default_locale || ''
      }
    }
  } catch (e) {
    console.error('加载企业设置失败:', e)
  } finally {
    loading.value = false
  }
}

async function handleSave() {
  if (saving.value) return
  saving.value = true
  message.value = ''
  try {
    // default_locale 空值传 null 清除（后端恢复 zh-CN 默认）
    await updateTenantInfo({ ...form.value, default_locale: form.value.default_locale || null })
    message.value = t('saasTenant.settings.msg.saveSuccess')
    messageType.value = 'success'
  } catch (e: any) {
    message.value = e.message || t('saasTenant.settings.msg.saveFailed')
    messageType.value = 'error'
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  await loadSettings()
  void loadSchedulerSettings()
  // 旧 hash 深链重定向（如防滥用中心「通知渠道」入口）：通知配置已迁至独立页面
  if (route.hash === '#notification-channels') {
    router.replace({ path: `/t/${tenantId.value}/notification-rules` })
  }
})

// ==================== 计划任务设置（§15：每人活跃任务上限） ====================

const scheduler = ref<TenantSchedulerSettings | null>(null)
const schedulerLoading = ref(true)
const schedulerSaving = ref(false)
const schedulerMaxTasks = ref('')
const schedulerMessage = ref('')
const schedulerMessageType = ref<'success' | 'error'>('success')

async function loadSchedulerSettings() {
  schedulerLoading.value = true
  try {
    const value = await getTenantScheduler()
    scheduler.value = value
    schedulerMaxTasks.value = String(value.max_tasks_per_user ?? value.effective_max_tasks_per_user)
  } catch {
    scheduler.value = null
  } finally {
    schedulerLoading.value = false
  }
}

async function handleSaveScheduler() {
  if (schedulerSaving.value) return
  const value = Number(schedulerMaxTasks.value.trim())
  if (!Number.isInteger(value) || value < 1) {
    schedulerMessage.value = t('saasTenant.settings.scheduler.msg.maxTasksInvalid')
    schedulerMessageType.value = 'error'
    return
  }
  await saveSchedulerOverride(value)
}

async function handleResetScheduler() {
  if (schedulerSaving.value) return
  await saveSchedulerOverride(null)
}

async function saveSchedulerOverride(value: number | null) {
  schedulerSaving.value = true
  schedulerMessage.value = ''
  try {
    await updateTenantScheduler(value)
    const fresh = await getTenantScheduler()
    scheduler.value = fresh
    schedulerMaxTasks.value = String(fresh.max_tasks_per_user ?? fresh.effective_max_tasks_per_user)
    schedulerMessage.value = value === null ? t('saasTenant.settings.scheduler.msg.resetDone') : t('saasTenant.settings.scheduler.msg.saved')
    schedulerMessageType.value = 'success'
  } catch (e: any) {
    schedulerMessage.value = e?.message || t('saasTenant.settings.msg.saveFailed')
    schedulerMessageType.value = 'error'
  } finally {
    schedulerSaving.value = false
  }
}

// ==================== 显示偏好（“AI生成”角标开关） ====================

const { tenant: tenantInfo } = useTenantAuth()
const showAiBadge = ref(true)
const prefSaving = ref(false)
const prefMessage = ref('')
const prefMessageType = ref<'success' | 'error'>('success')

showAiBadge.value = tenantInfo.value?.show_ai_badge !== false

async function handleSavePreferences() {
  if (prefSaving.value) return
  prefSaving.value = true
  prefMessage.value = ''
  try {
    const res = await updateTenantPreferences(showAiBadge.value)
    // 同步本地登录态里的租户信息，角标开关立即生效（无需刷新/重新登录）
    if (tenantInfo.value) {
      tenantInfo.value.show_ai_badge = res.show_ai_badge
    }
    prefMessage.value = t('saasTenant.settings.prefs.msg.saved')
    prefMessageType.value = 'success'
  } catch (e: any) {
    prefMessage.value = e?.message || t('saasTenant.settings.msg.saveFailed')
    prefMessageType.value = 'error'
  } finally {
    prefSaving.value = false
  }
}
</script>
