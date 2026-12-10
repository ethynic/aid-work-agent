<template>
  <div class="flex h-screen flex-col bg-canvas">
    <AppHeader :title="$t('weixinConversation.app.title')" :is-logged-in="isLoggedIn" :user="admin"
      @toggle-sidebar="toggleSidebar?.()" @logout="logout" />
    <nav :aria-label="$t('weixinConversation.app.navAria')" class="shrink-0 border-b border-default">
      <div class="mx-auto grid max-w-6xl grid-cols-3 gap-1 px-4 sm:flex sm:gap-3 sm:px-6">
        <RouterLink v-for="item in workspaces" :key="item.id" v-slot="{ href, navigate }" :to="item.to" custom>
          <a :href="href" :aria-current="active === item.id ? 'page' : undefined"
            :class="button({ intent: 'ghost', size: 'md', class: [
              '-mb-px h-auto min-h-10 min-w-0 whitespace-normal break-words rounded-none border-b-2 px-2 py-2 text-center leading-tight focus-visible:ring-primary-500 sm:px-4',
              active === item.id ? 'border-primary-700 font-semibold text-primary-700 hover:text-primary-700' : 'border-transparent',
            ] })" @click="navigate">{{ $t(item.label) }}</a>
        </RouterLink>
      </div>
    </nav>
    <main class="min-h-0 flex-1 overflow-auto">
      <slot />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, inject } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import AppHeader from '@/components/AppHeader.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { button } from '@/variants/button'

const props = defineProps<{ active: 'groups' | 'friends' | 'push' }>()
const route = useRoute()
const toggleSidebar = inject<() => void>('toggleSidebar')
const { admin, isLoggedIn, logout } = useTenantAuth()

const workspaces = computed(() => {
  const summaryQuery = props.active === 'push' ? {} : { tab: route.query.tab, batch: route.query.batch }
  return [
    { id: 'groups', label: 'weixinConversation.app.workspaceGroups', to: { name: 'tenant-weixin-agent', query: summaryQuery } },
    {
      id: 'friends',
      label: 'weixinConversation.app.workspaceFriends',
      to: { name: 'tenant-weixin-agent', query: { ...summaryQuery, workspace: 'friends' } },
    },
    { id: 'push', label: 'weixinMarketing.list.workspaceTitle', to: { name: 'tenant-weixin-agent-push' } },
  ]
})
</script>
