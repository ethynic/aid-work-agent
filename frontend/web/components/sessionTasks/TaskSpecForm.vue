<template>
  <fieldset :disabled="disabled" class="space-y-4">
    <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
      <label class="text-sm text-muted">{{ $t('tasks.session.form.goal') }}<textarea v-model="form.goal" :class="input()" rows="3" required maxlength="2000" /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.opening') }}<textarea v-model="form.opening" :class="input()" rows="3" maxlength="500" /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.completionMode') }}<BaseSelect v-model="form.mode"><option value="">{{ $t('tasks.session.form.modePlaceholder') }}</option><option value="rounds">{{ $t('tasks.session.form.modeRounds') }}</option><option value="peer_confirmed">{{ $t('tasks.session.form.modePeerConfirmed') }}</option><option value="judged">{{ $t('tasks.session.form.modeJudged') }}</option></BaseSelect></label>
      <label v-if="form.mode === 'rounds'" class="text-sm text-muted">{{ $t('tasks.session.form.roundsTarget') }}<BaseInput v-model="form.rounds" type="number" min="1" max="1000" required /></label>
      <label v-if="form.mode === 'judged'" class="text-sm text-muted">{{ $t('tasks.session.form.criteria') }}<textarea v-model="form.criteria" :class="input()" rows="3" required /></label>
    </div>
    <div v-if="form.mode === 'peer_confirmed'" class="space-y-3">
      <p class="text-sm text-muted">{{ $t('tasks.session.form.peerConfirmedHint') }}</p>
      <div v-for="(field, index) in form.fields" :key="index" class="grid grid-cols-1 md:grid-cols-4 gap-3 border border-default rounded p-3">
        <label class="text-sm text-muted">{{ $t('tasks.session.form.fieldKey') }}<BaseInput v-model="field.key" :placeholder="$t('tasks.session.form.fieldKeyPlaceholder')" required /></label>
        <label class="text-sm text-muted">{{ $t('tasks.session.form.fieldQuestion') }}<BaseInput v-model="field.question" required maxlength="500" /></label>
        <label class="text-sm text-muted">{{ $t('tasks.session.form.fieldAllowed') }}<BaseInput v-model="field.allowed" required /></label>
        <label class="text-sm text-muted">{{ $t('tasks.session.form.fieldAccepted') }}<BaseInput v-model="field.accepted" required /></label>
        <BaseButton type="button" intent="danger-ghost" :disabled="form.fields.length <= 1" @click="form.fields.splice(index, 1)">{{ $t('tasks.session.form.removeField') }}</BaseButton>
      </div>
      <BaseButton type="button" intent="secondary" :disabled="form.fields.length >= 10" @click="form.fields.push({ key: '', question: '', allowed: '', accepted: '' })">{{ $t('tasks.session.form.addField') }}</BaseButton>
    </div>
    <div class="grid grid-cols-1 md:grid-cols-3 gap-4">
      <label class="text-sm text-muted">{{ $t('tasks.session.form.replyStyle') }}<BaseInput v-model="form.style" required maxlength="200" /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.allowedFacts') }}<textarea v-model="form.facts" :class="input()" rows="3" /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.forbiddenCommitments') }}<textarea v-model="form.forbidden" :class="input()" rows="3" /></label>
      <label v-for="field in limitFields" :key="field.key" class="text-sm text-muted">{{ field.label }} *<BaseInput v-model="form[field.key]" type="number" min="1" :max="field.max" required /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.expires') }}<BaseInput v-model="form.expires" type="datetime-local" required /></label>
    </div>
    <label class="flex gap-2 text-sm"><input v-model="form.windowEnabled" type="checkbox" />{{ $t('tasks.session.form.windowEnabled') }}</label>
    <div v-if="form.windowEnabled" class="grid grid-cols-1 md:grid-cols-3 gap-4">
      <label class="text-sm text-muted">{{ $t('tasks.session.form.windowStart') }}<BaseInput v-model="form.start" type="number" min="0" max="23" /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.windowEnd') }}<BaseInput v-model="form.end" type="number" min="0" max="23" /></label>
      <label class="text-sm text-muted">{{ $t('tasks.session.form.windowDays') }}<BaseInput v-model="form.days" /></label>
    </div>
  </fieldset>
</template>
<script setup lang="ts">
import { reactive, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import { input } from '@/variants/input'
import type { TaskSpec, CompletionRule } from '@/api/sessionTasks'
defineProps<{ disabled?: boolean }>()
const { t } = useI18n()
// load 接受自然语言解析出的部分 spec：必要要素可为空，其余字段可选
type LoadableSpec = {
  goal?: string
  opening_text?: string | null
  completion_rule?: CompletionRule | null
  reply_policy?: Partial<TaskSpec['reply_policy']>
  limits?: Partial<Omit<TaskSpec['limits'], 'expires_at'>> & { expires_at?: string | null }
  work_window?: TaskSpec['work_window'] | null
}
const form = reactive({ goal: '', opening: '', mode: 'rounds', rounds: '3', criteria: '', fields: [{ key: 'confirmed', question: '', allowed: '是,否', accepted: '是' }], style: '专业、简洁，不作未经授权的承诺', facts: '', forbidden: '', replies: '5', decisions: '10', cost: '100', wait: '86400', expires: '', windowEnabled: false, start: '0', end: '23', days: '0,1,2,3,4,5,6' })
const limitFields = computed<{ key: 'replies' | 'decisions' | 'cost' | 'wait'; label: string; max: number }[]>(() => [
  { key: 'replies', label: t('tasks.session.form.limitReplies'), max: 1000 },
  { key: 'decisions', label: t('tasks.session.form.limitDecisions'), max: 1000 },
  { key: 'cost', label: t('tasks.session.form.limitCost'), max: 10000000 },
  { key: 'wait', label: t('tasks.session.form.limitWait'), max: 2592000 },
])
const lines = (value: string) => value.split('\n').map(x => x.trim()).filter(Boolean)
const values = (value: string) => value.split(/[,，]/).map(x => x.trim()).filter(Boolean)
function getSpec(): TaskSpec {
  if (!form.goal.trim() || !form.style.trim()) throw new Error(t('tasks.session.formError.goalAndStyleRequired'))
  if (!form.mode) throw new Error(t('tasks.session.formError.modeRequired'))
  const rule: CompletionRule = form.mode === 'rounds' ? { mode: 'rounds', rounds_target: Number(form.rounds) } : form.mode === 'judged' ? { mode: 'judged', criteria: lines(form.criteria) } : { mode: 'peer_confirmed', require_all: true, fields: form.fields.map(f => ({ key: f.key, question: f.question, allowed_values: values(f.allowed), accepted_values: values(f.accepted) })) }
  if (rule.mode === 'rounds' && rule.rounds_target + (form.opening ? 1 : 0) > Number(form.replies)) throw new Error(t('tasks.session.formError.roundsExceedLimit'))
  if (rule.mode === 'judged' && (!rule.criteria.length || rule.criteria.length > 10 || new Set(rule.criteria).size !== rule.criteria.length)) throw new Error(t('tasks.session.formError.criteriaInvalid'))
  if (rule.mode === 'peer_confirmed' && (new Set(rule.fields.map(f => f.key)).size !== rule.fields.length || rule.fields.some(f => !/^[a-z][a-z0-9_]{0,63}$/.test(f.key) || !f.question.trim() || !f.allowed_values.length || !f.accepted_values.length || f.accepted_values.some(v => !f.allowed_values.includes(v))))) throw new Error(t('tasks.session.formError.fieldsInvalid'))
  const expires = new Date(form.expires)
  if (!Number.isFinite(expires.getTime()) || expires.getTime() <= Date.now()) throw new Error(t('tasks.session.formError.expiresInvalid'))
  for (const field of limitFields.value) if (!Number.isFinite(Number(form[field.key])) || Number(form[field.key]) <= 0 || Number(form[field.key]) > field.max || (field.key !== 'cost' && !Number.isInteger(Number(form[field.key])))) throw new Error(t('tasks.session.formError.limitInvalid', { label: field.label }))
  const days = values(form.days).map(Number)
  if (form.windowEnabled && (!days.length || days.some(d => !Number.isInteger(d) || d < 0 || d > 6) || [Number(form.start), Number(form.end)].some(h => !Number.isInteger(h) || h < 0 || h > 23))) throw new Error(t('tasks.session.formError.windowInvalid'))
  return { goal: form.goal, opening_text: form.opening || null, completion_rule: rule, reply_policy: { style: form.style, allowed_facts: lines(form.facts), forbidden_commitments: lines(form.forbidden) }, limits: { max_replies: Number(form.replies), max_decisions: Number(form.decisions), max_cost_units: Number(form.cost), peer_wait_timeout_seconds: Number(form.wait), expires_at: expires.toISOString() }, work_window: form.windowEnabled ? { start_hour_utc: Number(form.start), end_hour_utc: Number(form.end), weekdays_utc: days } : null }
}
function load(spec: LoadableSpec) {
  const rule = spec.completion_rule
  const expires = spec.limits?.expires_at ? new Date(spec.limits.expires_at) : null
  Object.assign(form, { goal: spec.goal || '', opening: spec.opening_text || '', mode: rule?.mode || '', style: spec.reply_policy?.style || '', facts: (spec.reply_policy?.allowed_facts || []).join('\n'), forbidden: (spec.reply_policy?.forbidden_commitments || []).join('\n'), replies: String(spec.limits?.max_replies ?? 5), decisions: String(spec.limits?.max_decisions ?? 10), cost: String(spec.limits?.max_cost_units ?? 100), wait: String(spec.limits?.peer_wait_timeout_seconds ?? 86400), expires: expires && Number.isFinite(expires.getTime()) ? new Date(expires.getTime() - expires.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '', windowEnabled: !!spec.work_window })
  if (rule?.mode === 'rounds') form.rounds = String(rule.rounds_target)
  if (rule?.mode === 'judged') form.criteria = rule.criteria.join('\n')
  if (rule?.mode === 'peer_confirmed') form.fields = rule.fields.map(f => ({ key: f.key, question: f.question, allowed: f.allowed_values.join(','), accepted: f.accepted_values.join(',') }))
  if (spec.work_window) Object.assign(form, { start: String(spec.work_window.start_hour_utc), end: String(spec.work_window.end_hour_utc), days: spec.work_window.weekdays_utc.join(',') })
}
defineExpose({ getSpec, load, form })
</script>
