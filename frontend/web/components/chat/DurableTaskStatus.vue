<template>
  <!-- 纯 clarification 等待时整块隐藏：问题卡片已含提问与提交入口，输入框可直接回复，
       停止走输入框右侧按钮；取消/暂停等控制过渡仍需面板反馈，不隐藏。 -->
  <section v-if="!hidden" class="mb-3 rounded-lg border border-default bg-surface p-3 text-sm text-default" :aria-label="$t('chat.task.aria')">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <p class="font-medium" :role="automatic ? 'status' : undefined">{{ title }}</p>
      <span v-if="row.execution_mode === 'continuous'" class="text-xs text-muted">{{ $t('chat.task.continuousTask') }}</span>
    </div>
    <p v-if="timer && row.status === 'waiting' && !row.pause_requested && !row.sleep_blocked" class="mt-1 text-muted">
      {{ $t('chat.task.nextWake') }}<time :datetime="timer.wake_at">{{ deadline }}</time>
    </p>
    <p v-if="timer?.reason" class="mt-1 break-words text-muted">{{ timer.reason }}</p>
    <p v-if="row.sleep_blocked" class="mt-1 text-muted">{{ $t('chat.task.sleepBlocked') }}</p>
    <p v-if="wait?.kind === 'continuous_guard'" class="mt-1 text-muted">{{ $t('chat.task.guardLimit') }}</p>
    <p v-if="row.usage" class="mt-1 text-muted">
      {{ $t('chat.task.usage', { task: credits(row.usage.task_credits), session: credits(row.usage.session_credits) }) }}
      <span v-if="row.usage.pending">{{ $t('chat.task.usagePending') }}</span>
    </p>
    <p v-if="row.usage?.updated_at" class="mt-1 text-xs text-muted">{{ $t('chat.task.usageUpdatedAt', { time: dateTime(row.usage.updated_at) }) }}</p>
    <div v-if="!terminal && !(automatic && row.status === 'finalizing')" class="mt-2 flex flex-wrap gap-2">
      <BaseButton v-if="canResume" size="sm" :disabled="disabled" @click="$emit('control', 'resume')">{{ row.status === 'paused' || row.status === 'interrupted' ? $t('chat.task.resumePaused') : $t('chat.task.resumeNow') }}</BaseButton>
      <BaseButton v-if="!automatic && (row.status === 'running' || row.status === 'waiting')" size="sm" intent="secondary" :disabled="disabled || row.pause_requested" @click="$emit('control', 'pause')">{{ $t('chat.task.pause') }}</BaseButton>
      <BaseButton size="sm" intent="danger" :disabled="disabled" @click="$emit('control', 'cancel')">{{ $t('chat.task.stop') }}</BaseButton>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import BaseButton from '../ui/BaseButton.vue'
import { runnerResumable, runnerTerminal, runnerWaitLeaf, type RunnerView } from '@/api/runner'
import { useI18n } from 'vue-i18n'

const props = defineProps<{ row: RunnerView; busy: boolean; resumePending?: boolean }>()
defineEmits<{ control: [action: 'pause' | 'resume' | 'cancel'] }>()
const { t } = useI18n()
const terminal = computed(() => runnerTerminal(props.row.status))
const automatic = computed(() => props.row.local_recovery_mode === 'automatic' && !terminal.value)
const wait = computed(() => runnerWaitLeaf(props.row.snapshot.waiting))
const timer = computed(() => wait.value?.kind === 'timer' ? wait.value : undefined)
const hidden = computed(() => props.row.status === 'waiting' && wait.value?.kind === 'clarification'
  && !props.row.cancel_requested && !props.row.pause_requested)
// 与 sendMessage/播放按钮同一恢复判定（含发版中断的 verification 等待）
const canResume = computed(() => !props.resumePending && runnerResumable(props.row))
const disabled = computed(() => props.busy || props.resumePending || props.row.cancel_requested || !!props.row.resume_requested)
const title = computed(() => automatic.value ? (props.row.status === 'finalizing' ? t('chat.task.titleFinalizing') : t('chat.task.titleAutoRecovering'))
  : props.row.cancel_requested && !terminal.value ? t('chat.task.titleStopping')
  : props.row.pause_requested && props.row.status !== 'paused' ? t('chat.task.titlePausing')
  : props.resumePending || props.row.resume_requested ? t('chat.task.titleResuming')
  : props.row.sleep_blocked ? t('chat.task.titleSleepBlocked')
  : wait.value?.kind === 'continuous_guard' ? t('chat.task.titleGuardPaused')
  : ({ paused: t('chat.task.titlePaused'), interrupted: t('chat.task.titleInterrupted'), completed: t('chat.task.titleCompleted'),
      failed: t('chat.task.titleFailed'), cancelled: t('chat.task.titleCancelled'), finalizing: t('chat.task.titleFinalizing'), queued: t('chat.task.titleQueued') } as Record<string,string>)[props.row.status]
    || (timer.value && props.row.status === 'waiting' ? t('chat.task.titleSleeping') : t('chat.task.titleRunning')))
function dateTime(value: string) {
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? date.toLocaleString('zh-CN', { hour12:false }) : t('chat.task.timeUnknown')
}
const deadline = computed(() => timer.value?.wake_at ? dateTime(timer.value.wake_at) : t('chat.task.waitingServer'))
function credits(value: number) {
  return Number.isFinite(value) ? value.toLocaleString('zh-CN', { maximumFractionDigits:4 }) : t('chat.task.creditUnknown')
}
</script>
