<template>
  <WeixinAgentFrame active="push">
    <RouterView class="h-full" />
  </WeixinAgentFrame>
</template>

<script setup lang="ts">
import { RouterView } from 'vue-router'
import WeixinAgentFrame from './WeixinAgentFrame.vue'
</script>
