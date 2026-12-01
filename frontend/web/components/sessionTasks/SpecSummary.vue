<template>
  <dl class="space-y-3 text-sm break-words">
    <div><dt class="text-muted">{{ $t('tasks.session.summary.goal') }}</dt><dd class="whitespace-pre-wrap">{{ spec.goal }}</dd></div>
    <div><dt class="text-muted">{{ $t('tasks.session.summary.completion') }}</dt><dd v-if="spec.completion_rule.mode === 'rounds'">{{ $t('tasks.session.summary.roundsReached', { n: spec.completion_rule.rounds_target }) }}</dd><dd v-else-if="spec.completion_rule.mode === 'judged'"><ul class="list-disc pl-5"><li v-for="criterion in spec.completion_rule.criteria" :key="criterion">{{ criterion }}</li></ul></dd><dd v-else><ul class="list-disc pl-5"><li v-for="field in spec.completion_rule.fields" :key="field.key">{{ field.question }}（{{ field.key }}）：{{ $t('tasks.session.summary.fieldAllowedShort') }} {{ field.allowed_values.join('、') }}；{{ $t('tasks.session.summary.fieldAcceptedShort') }} {{ field.accepted_values.join('、') }}</li></ul>{{ $t('tasks.session.summary.mustAllConfirmed') }}</dd></div>
    <div><dt class="text-muted">{{ $t('tasks.session.summary.opening') }}</dt><dd class="whitespace-pre-wrap">{{ spec.opening_text || $t('tasks.session.summary.noOpening') }}</dd></div>
    <div><dt class="text-muted">{{ $t('tasks.session.summary.limits') }}</dt><dd>{{ $t('tasks.session.summary.limitsDetail', { replies: spec.limits.max_replies, decisions: spec.limits.max_decisions, credits: spec.limits.max_cost_units }) }}<br />{{ $t('tasks.session.summary.limitsDetail2', { expires: dateLabel(spec.limits.expires_at), wait: spec.limits.peer_wait_timeout_seconds }) }}</dd></div>
    <div><dt class="text-muted">{{ $t('tasks.session.summary.replyPolicy') }}</dt><dd>{{ spec.reply_policy.style }}<br />{{ $t('tasks.session.summary.allowedFacts', { list: spec.reply_policy.allowed_facts.join('；') || $t('tasks.session.summary.noFacts') }) }}<br />{{ $t('tasks.session.summary.forbiddenCommitments', { list: spec.reply_policy.forbidden_commitments.join('；') || $t('tasks.session.summary.noCommitments') }) }}</dd></div>
    <div><dt class="text-muted">{{ $t('tasks.session.summary.workWindow') }}</dt><dd>{{ spec.work_window ? $t('tasks.session.summary.workWindowDetail', { start: spec.work_window.start_hour_utc, end: spec.work_window.end_hour_utc, days: spec.work_window.weekdays_utc.map(d => weekdayLabels[d]).join('、') }) : $t('tasks.session.summary.noWorkWindow') }}</dd></div>
  </dl>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { TaskSpec } from '@/api/sessionTasks'
import { dateLabel } from './presentation'
defineProps<{ spec: TaskSpec }>()
const { t } = useI18n()
const weekdayLabels = computed<string[]>(() => [
  t('tasks.weekday.mon'), t('tasks.weekday.tue'), t('tasks.weekday.wed'),
  t('tasks.weekday.thu'), t('tasks.weekday.fri'), t('tasks.weekday.sat'), t('tasks.weekday.sun'),
])
</script>
