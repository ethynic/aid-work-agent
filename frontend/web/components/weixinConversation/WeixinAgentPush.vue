<template>
  <div class="h-screen flex flex-col bg-canvas">
    <AppHeader :title="$t('weixinConversation.app.title')" :is-logged-in="isLoggedIn" :user="admin"
      @toggle-sidebar="toggleSidebar?.()" @logout="logout" />
    <nav :aria-label="$t('weixinConversation.app.navAria')" class="flex flex-wrap items-center gap-3 border-b border-default px-4 py-2 sm:px-6">
      <RouterLink :to="{ name: 'tenant-weixin-agent' }" class="px-2 py-1 text-sm text-primary-700 hover:underline">
        {{ $t('weixinConversation.app.workspaceGroups') }}
      </RouterLink>
      <RouterLink :to="{ name: 'tenant-weixin-agent-push' }" class="px-2 py-1 text-sm font-semibold text-primary-700 hover:underline">
        {{ $t('weixinMarketing.list.workspaceTitle') }}
      </RouterLink>
    </nav>
    <main class="flex-1 min-h-0 overflow-auto">
      <RouterView class="h-full" />
    </main>
  </div>
</template>

<script setup lang="ts">
import { inject } from 'vue'
import { RouterLink, RouterView } from 'vue-router'
import AppHeader from '@/components/AppHeader.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'

const toggleSidebar = inject<() => void>('toggleSidebar')
const { admin, isLoggedIn, logout } = useTenantAuth()
</script>
