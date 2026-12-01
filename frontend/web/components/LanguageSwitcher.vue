<template>
  <!-- 语言切换器（设计 docs/system/design-i18n-multilanguage-support.md §4.2）：
       三态——中文 / English / 跟随租户默认（清空个人偏好）。
       切换后写 localStorage + 调后端保存 users.locale（已登录时）+ 整页刷新 -->
  <div class="relative">
    <button
      @click="showMenu = !showMenu"
      class="p-2 min-w-[44px] min-h-[44px] flex items-center justify-center gap-1 text-gray-400 hover:text-gray-600 hover:bg-gray-100 rounded-lg transition-colors"
      :title="$t('common.language.label')"
    >
      <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
              d="M3 5h12M9 3v2m1.048 9.5A18.022 18.022 0 016.412 9m6.088 9h7M11 21l5-10 5 10M12.751 5C11.783 10.77 8.07 15.61 3 18.129" />
      </svg>
      <span class="text-xs hidden md:inline">{{ currentLabel }}</span>
    </button>

    <div
      v-if="showMenu"
      class="absolute right-0 top-full mt-2 w-44 bg-white border border-gray-200 rounded-lg shadow-lg py-1 z-50"
    >
      <button
        v-for="opt in options"
        :key="opt.value ?? 'follow'"
        @click="selectLocale(opt.value)"
        :class="[
          'w-full px-4 py-2.5 text-left text-sm transition-colors flex items-center justify-between',
          isCurrent(opt.value) ? 'bg-primary-50 text-primary-700 font-medium' : 'text-gray-700 hover:bg-primary-50 hover:text-primary-700'
        ]"
      >
        <span>{{ opt.label }}</span>
        <svg v-if="isCurrent(opt.value)" class="w-4 h-4 flex-shrink-0" fill="currentColor" viewBox="0 0 20 20">
          <path fill-rule="evenodd" clip-rule="evenodd"
                d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" />
        </svg>
      </button>
    </div>

    <div v-if="showMenu" class="fixed inset-0 z-40" @click="showMenu = false"></div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'

import { getExplicitLocale, setExplicitLocale, type SupportedLocale } from '@/i18n'
import { updateProfile } from '@/api/settings'
import { useTenantAuth } from '@/composables/useTenantAuth'

const { t } = useI18n()
const { isLoggedIn } = useTenantAuth()

const showMenu = ref(false)

interface LocaleOption {
  /** null = 跟随租户默认（清空显式偏好） */
  value: SupportedLocale | null
  label: string
}

const options = computed<LocaleOption[]>(() => [
  { value: 'zh-CN', label: '简体中文' },
  { value: 'en', label: 'English' },
  { value: null, label: t('common.language.followTenant') },
])

// 无显式选择 = 跟随租户默认态
const currentExplicit = computed(() => getExplicitLocale())

const currentLabel = computed(() => {
  if (currentExplicit.value === 'en') return 'EN'
  return '中文'
})

function isCurrent(value: SupportedLocale | null): boolean {
  return currentExplicit.value === value
}

async function selectLocale(value: SupportedLocale | null): Promise<void> {
  showMenu.value = false
  if (isCurrent(value)) return
  setExplicitLocale(value)
  // 已登录时同步服务端 users.locale（null=清除偏好跟随租户默认）；失败不阻塞切换
  if (isLoggedIn.value) {
    try {
      await updateProfile({ locale: value })
    } catch {
      // 服务端保存失败时仅本机生效（下次登录可能被服务端偏好覆盖）
    }
  }
  // 整页刷新：首期简单可靠，避免响应式刷新遗漏（设计 §4.2）
  window.location.reload()
}
</script>
