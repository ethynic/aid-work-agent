<template>
  <dialog ref="dialog" class="console-dialog" :aria-labelledby="titleId" @cancel.prevent="$emit('dismiss')">
    <h2 :id="titleId">{{ title }}</h2>
    <slot />
  </dialog>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

defineProps<{ title: string; titleId: string }>()
defineEmits<{ dismiss: [] }>()
const dialog = ref<HTMLDialogElement | null>(null)
let previousFocus: HTMLElement | null = null

onMounted(() => {
  const element = dialog.value
  if (!element) return
  if (document.activeElement instanceof HTMLElement) previousFocus = document.activeElement
  if (typeof element.showModal === 'function') element.showModal()
  else element.setAttribute('open', '')
  element.querySelector<HTMLElement>('[autofocus]')?.focus({ preventScroll: true })
})

onBeforeUnmount(() => {
  if (dialog.value?.open) dialog.value.close?.()
  if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true })
})
</script>
