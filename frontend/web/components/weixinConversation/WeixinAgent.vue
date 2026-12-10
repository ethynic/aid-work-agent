<template>
  <WeixinAgentFrame :active="workspace">
    <WeixinDailySummary v-if="daily" />
    <WeixinGroupTracking v-else :key="String(route.params.tenant_id ?? '')" :workspace="workspace" />
  </WeixinAgentFrame>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import WeixinAgentFrame from './WeixinAgentFrame.vue'
import WeixinDailySummary from './WeixinDailySummary.vue'
import WeixinGroupTracking from './WeixinGroupTracking.vue'

const route = useRoute()
const daily = computed(() => typeof route.query.run === 'string' || route.query.mode === 'daily')
const workspace = computed(() => !daily.value && route.query.workspace === 'friends' ? 'friends' : 'groups')
</script>
