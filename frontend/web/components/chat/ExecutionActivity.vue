<template>
  <div v-if="headline" class="text-sm text-gray-700"
    :class="{ 'mb-3 pb-2 border-b border-default': message.content || message.draftOutput }">
    <component :is="rows.length ? 'button' : 'div'" class="flex w-full items-center gap-2 rounded-lg py-1 text-left"
      :class="{ 'hover:bg-surface-hover focus-visible:ring-2 focus-visible:ring-primary-400': rows.length }"
      :aria-expanded="rows.length ? expanded : undefined" :data-test="rows.length ? 'activity-toggle' : undefined"
      @click="rows.length && (expanded = !expanded)">
      <span v-if="busy" class="h-4 w-4 shrink-0 rounded-full border-2 border-primary-100 border-t-primary-500 border-r-primary-500 motion-safe:animate-spin"></span>
      <svg v-else class="h-4 w-4 shrink-0" :class="stage === 'completed' ? 'text-success-700' : 'text-muted'"
        viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
        <path :d="stage === 'completed' ? 'M3 10l5 5L17 5' : 'M3 5h14M3 10h14M3 15h9'" />
      </svg>
      <span class="min-w-0 break-words font-medium" aria-live="polite">{{ headline }}</span>
      <span v-if="elapsed" class="shrink-0 text-xs text-muted tabular-nums">{{ elapsed }}</span>
      <span v-if="rows.length" class="ml-auto flex shrink-0 items-center gap-1 text-xs text-muted">
        <span v-if="headline !== t('chat.activity.recent')" class="hidden sm:inline">
          {{ t(expanded ? 'chat.activity.collapse' : 'chat.activity.expand') }}
        </span>
        <svg :class="['h-4 w-4', expanded && 'rotate-90']" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <path d="M7 4l6 6-6 6" />
        </svg>
      </span>
    </component>
    <p v-if="lastActivity" class="ml-6 mt-1 text-xs text-muted">{{ lastActivity }}</p>
    <ol v-if="expanded" class="ml-2 mt-1 border-l border-default text-xs text-gray-600">
      <li v-for="(row, index) in rows" :key="index" class="relative flex items-start gap-2 py-2 pl-4">
        <span class="absolute -left-2 flex h-4 w-4 items-center justify-center rounded-full bg-surface"
          :class="row.success ? 'text-success-700' : 'text-muted'" aria-hidden="true">{{ row.success ? '✓' : '·' }}</span>
        <details v-if="row.names.length > 1" class="min-w-0 flex-1 break-words">
          <summary class="cursor-pointer" data-test="activity-group">{{ t('chat.activity.grouped', { name: row.group, count: row.names.length }) }}</summary>
          <ul class="mt-1 space-y-1 pl-3"><li v-for="(name,i) in row.names" :key="i">{{ name }}</li></ul>
        </details>
        <span v-else class="min-w-0 flex-1 break-words">{{ row.names[0] }}</span>
        <span class="shrink-0 text-muted">{{ row.label }}</span>
      </li>
    </ol>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ChatMessage, ProgressMessage } from '@/types'
import { buildToolArgsLookup, localizedToolDisplayName } from '@/utils/toolNames'

const props = defineProps<{ message: ChatMessage }>()
const { t } = useI18n()
const expanded = ref(false)
const stage = computed(() => props.message.runnerStage || (props.message.runnerActive ? 'running' : undefined))
const busy = computed(() => !props.message.runnerDisconnected && (stage.value === 'sending'
  || stage.value === 'running' || stage.value === 'finalizing' || stage.value === 'resuming'
  || stage.value === 'stopping' || stage.value === 'pausing' || stage.value === 'recovering'))
watch(stage, value => {
  if (value === 'waiting' || value === 'paused' || value === 'interrupted') expanded.value = false
})

const events = computed(() => (props.message.progressMessages || []).filter(event =>
  event.type === 'tool_start' || event.type === 'tool_result' || event.type === 'progress'))
const args = computed(() => buildToolArgsLookup(events.value))
const last = computed(() => events.value[events.value.length - 1])
function nameOf(event: ProgressMessage) {
  if (event.type === 'progress') return event.content.replace(/^[\p{Extended_Pictographic}\uFE0F\s]+/u, '').trim().slice(0, 60)
  return localizedToolDisplayName(event, args.value)
}

const rows = computed(() => {
  // 快照是累计值。仅折叠身份确定的调用，保留孤立结果，不复用旧快照计数。
  const resultIds = new Set(events.value.filter(e => e.type === 'tool_result' && e.toolCallId)
    .map(e => JSON.stringify([e.toolName, e.toolCallId])))
  const items: { tool?: string; group: string; names: string[]; success: boolean; label: string }[] = []
  for (const event of events.value) {
    if (event.type === 'tool_start' && event.toolCallId && resultIds.has(JSON.stringify([event.toolName, event.toolCallId]))) continue
    if (event === last.value && stage.value === 'running' && event.type !== 'tool_result'
      && !props.message.draftOutput && !props.message.content && !props.message.runnerDisconnected) continue
    const name = nameOf(event)
    if (!name) continue
    const success = event.type === 'tool_result' && event.success === true
    const group = name.split('「')[0] || name
    const previous = items[items.length - 1]
    if (success && previous?.success && event.toolName && previous.tool === event.toolName && previous.group === group) {
      previous.names.push(name)
    } else {
      const label = event.type === 'tool_start' ? t('chat.activity.attempted')
        : event.type !== 'tool_result' ? '' : t(success ? 'chat.activity.completed' : 'chat.activity.incomplete')
      items.push({ tool: event.toolName, group, names: [name], success, label })
    }
  }
  return items
})

const headline = computed(() => {
  const m = props.message
  if (m.runnerDisconnected) return t('chat.activity.reconnecting')
  switch (stage.value) {
    case 'sending': return t('chat.activity.sending')
    case 'queued': return t('chat.task.titleQueued')
    case 'finalizing': return t('chat.task.titleFinalizing')
    case 'resuming': return t('chat.task.titleResuming')
    case 'stopping': return t('chat.task.titleStopping')
    case 'pausing': return t('chat.task.titlePausing')
    case 'recovering': return t('chat.task.titleAutoRecovering')
    case 'completed': return rows.value.length ? t('chat.activity.completed') : ''
    case 'failed': return rows.value.length ? t('chat.runner.notFinished') : ''
    case 'running': {
      if (m.draftOutput || m.content) return t('chat.activity.writing')
      const event = last.value
      const name = event && nameOf(event)
      if (name && event.type === 'tool_start') return t('chat.activity.doing', { name })
      if (name && event.type === 'tool_result') return t(event.success ? 'chat.activity.continuing' : 'chat.message.toolIncomplete', { name })
      return name || m.verboseMessages?.[m.verboseMessages.length - 1]?.data || t('chat.activity.working')
    }
    default: return rows.value.length ? t('chat.activity.recent') : ''
  }
})

const now = ref(Date.now())
watch(() => (busy.value || stage.value === 'queued') && props.message.runnerAcceptedAt, (start, _, cleanup) => {
  if (!start) return
  now.value = Date.now()
  const timer = setInterval(() => { now.value = Date.now() }, 1000)
  cleanup(() => clearInterval(timer))
}, { immediate: true })

function duration(ms: number) {
  const n = Math.floor(ms / 1000)
  if (n < 60) return t('chat.activity.seconds', { n })
  if (n < 3600) return t('chat.activity.minutes', { n: Math.floor(n / 60), s: n % 60 })
  return t('chat.activity.hours', { n: Math.floor(n / 3600), m: Math.floor(n / 60) % 60 })
}
const elapsed = computed(() => {
  const start = props.message.runnerAcceptedAt
  const end = busy.value || stage.value === 'queued' ? now.value : props.message.runnerFinishedAt
  if (!start || !end || end - start < 1000) return ''
  return t(stage.value === 'queued' ? 'chat.activity.waited' : 'chat.activity.elapsed', { time: duration(end - start) })
})
const lastActivity = computed(() => {
  const timestamp = last.value?.timestamp
  if (!timestamp || timestamp === props.message.runnerAcceptedAt || stage.value !== 'running'
      || !busy.value || props.message.draftOutput || props.message.content) return ''
  return now.value - timestamp >= 60000 ? t('chat.activity.last', { time: duration(now.value - timestamp) }) : ''
})
</script>
