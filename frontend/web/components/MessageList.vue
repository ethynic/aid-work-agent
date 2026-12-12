<template>
  <div class="h-full overflow-y-auto p-2 md:p-4 bg-gray-50" ref="containerRef">
    <div :class="wideMode ? 'max-w-none' : 'max-w-4xl 2xl:max-w-6xl'" class="mx-auto space-y-4 md:space-y-6 px-2 md:px-4">
      <div v-if="history" class="flex flex-wrap items-center gap-2 text-sm text-muted" :aria-label="$t('chat.list.historyLoading')">
        <p role="status" class="min-w-0 flex-1">{{ history.loading ? $t('chat.list.historyLoading') : history.older ? $t('chat.list.viewingOlder') : $t('chat.list.showingRecent') }}</p>
        <BaseButton v-if="history.hasMore" intent="secondary" size="sm" :disabled="history.loading" @click="$emit('history', 'older')">{{ $t('chat.list.older') }}</BaseButton>
        <BaseButton v-if="history.older || history.error" intent="secondary" size="sm" :disabled="history.loading" @click="$emit('history', 'latest')">{{ $t('chat.list.latest') }}</BaseButton>
        <p v-if="history.error" role="alert" class="w-full text-danger-600">{{ history.error }}</p>
      </div>

      <!-- Empty State -->
      <div v-if="messages.length === 0" class="flex flex-col items-center justify-center h-full text-center px-2 md:px-4">
        <div class="w-20 h-20 rounded-2xl bg-gradient-to-br from-primary-100 to-primary-200 flex items-center justify-center mb-6 shadow-message">
          <svg class="w-10 h-10 text-primary-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
          </svg>
        </div>
        <h3 class="text-lg font-semibold text-gray-800 mb-2">{{ subagentName ? $t('chat.list.startWithAgent', { name: subagentName }) : $t('chat.list.startNew') }}</h3>
        <p class="text-gray-500 max-w-md mb-6 text-sm md:text-base leading-relaxed">
          {{ displayGreeting?.summary }}
        </p>
        <div v-if="displayGreeting?.prompts.length" class="flex flex-wrap justify-center gap-3">
          <button
            v-for="p in displayGreeting.prompts"
            :key="p.labelKey || p.label || p.message"
            @click="$emit('quick-prompt', p.message)"
            class="px-4 py-2 bg-white border border-gray-200 rounded-xl text-sm text-gray-600 hover:border-primary-300 hover:text-primary-600 hover:shadow-message transition-all"
          >
            {{ p.labelKey ? $t(p.labelKey) : p.label }}
          </button>
        </div>
      </div>

      <!-- Messages -->
      <template v-else>
        <MessageItem
          v-for="(message, index) in messages"
          :key="message.messageId || index"
          :message="message"
          :is-processing="isProcessing && index === messages.length - 1 && message.role === 'assistant'"
          :input-hint-state="isProcessing && index === messages.length - 1 && message.role === 'assistant' ? inputHintState : 'idle'"
        />
        
        <!-- Typing Indicator -->
        <div v-if="isProcessing && messages[messages.length - 1]?.role === 'user'" class="typing-indicator">
          <div class="flex gap-1.5 py-2">
            <span class="w-2 h-2 bg-primary-400 rounded-full animate-bounce" style="animation-delay: 0ms"></span>
            <span class="w-2 h-2 bg-primary-400 rounded-full animate-bounce" style="animation-delay: 150ms"></span>
            <span class="w-2 h-2 bg-primary-400 rounded-full animate-bounce" style="animation-delay: 300ms"></span>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick } from 'vue'
import type { ChatMessage, InputHintState } from '@/types'
import { DEFAULT_GREETING, type SubagentGreeting } from '@/utils/sessionGreetings'
import MessageItem from './MessageItem.vue'
import BaseButton from './ui/BaseButton.vue'
import { useI18n } from 'vue-i18n'
import { useChatWideMode } from '@/composables/useChatWideMode'

interface Props {
  messages: ChatMessage[]
  isProcessing: boolean
  inputHintState: InputHintState
  followLatest?: boolean
  history?: { older: boolean; hasMore: boolean; loading: boolean; error?: string }
  /** 当前数字员工显示名称（空态标题展示；无则主智能体） */
  subagentName?: string | null
  /** 当前数字员工的空态摘要与快捷按钮；无则渲染默认兜底 */
  greeting?: SubagentGreeting | null
}

const props = withDefaults(defineProps<Props>(), {
  subagentName: null,
  followLatest: true,
  greeting: () => DEFAULT_GREETING,
})
defineEmits<{
  (e: 'quick-prompt', prompt: string): void
  (e: 'history', action: 'older' | 'latest'): void
}>()
const containerRef = ref<HTMLElement | null>(null)
const { t } = useI18n()
const { wideMode } = useChatWideMode()

// 空态展示翻译：summaryKey/labelKey 静态配置经 t() 渲染；
// DB 实例覆盖与后端 LLM 生成的 summary/label（已按请求语言本地化）走原文
const displayGreeting = computed(() => {
  const g = props.greeting
  if (!g) return null
  return {
    summary: g.summaryKey ? t(g.summaryKey) : (g.summary ?? ''),
    prompts: g.prompts.map(p => ({ ...p, label: p.labelKey ? t(p.labelKey) : (p.label ?? '') })),
  }
})

// 自动滚动到底部
watch(() => {
  const last = props.messages[props.messages.length - 1]
  return last?.draftOutput ?? last?.content
}, async () => {
  // 在 Vue 更新正文之前判断阅读位置，翻看前文时不抢滚动。
  const el = containerRef.value
  if (!el || !props.followLatest || el.scrollHeight - el.scrollTop - el.clientHeight > 32) return
  await nextTick()
  scrollToBottom()
})

watch(() => props.messages.length, async () => {
  await nextTick()
  scrollToBottom()
})

watch(() => props.isProcessing, async (processing) => {
  if (processing) {
    await nextTick()
    scrollToBottom()
  }
})

watch(() => props.followLatest, async follow => {
  if (follow) { await nextTick(); scrollToBottom() }
})

function scrollToBottom() {
  if (props.followLatest && containerRef.value) {
    containerRef.value.scrollTop = containerRef.value.scrollHeight
  }
}
</script>

<style scoped>
.typing-indicator {
  background-color: white;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 4px 16px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
}
</style>
