<template>
  <div class="page-container p-4">
    <div class="page-toolbar flex-wrap gap-2">
      <div class="flex flex-wrap gap-2"><BaseButton intent="secondary" @click="router.push({ name: 'tenant-weixin-marketing-automations' })">{{ $t('tasks.session.backToAutomations') }}</BaseButton><BaseBadge intent="warning">{{ $t('tasks.session.badgeDeveloping') }}</BaseBadge></div>
      <div class="flex gap-2"><BaseSelect v-model="status" :aria-label="$t('tasks.session.list.filterAria')" @update:model-value="load(1)"><option value="">{{ $t('tasks.session.list.allStatuses') }}</option><option v-for="(label, value) in statusOptions" :key="value" :value="value">{{ label }}</option></BaseSelect><BaseButton :disabled="loading" intent="ghost" @click="load(1)">{{ $t('common.button.refresh') }}</BaseButton><BaseButton @click="openCreate">{{ $t('tasks.session.list.newDraft') }}</BaseButton></div>
    </div>
    <p v-if="error" role="alert" class="text-sm text-danger-600 p-3">{{ error }}</p>
    <details v-if="notifications.length" class="mb-3 text-sm border border-default rounded p-3"><summary class="cursor-pointer">{{ $t('tasks.session.list.notificationsTitle') }}</summary><ul class="mt-2 space-y-2"><li v-for="item in notifications" :key="item.id"><BaseButton intent="ghost" size="sm" @click="goDetail(item.task_id)">{{ statusOptions[item.status] || item.status }} · {{ item.reason || $t('tasks.session.list.viewTask') }} · {{ dateLabel(item.created_at) }}</BaseButton></li></ul></details>
    <div class="table-scroll-wrapper flex-1" @scroll.passive="onScroll">
      <BaseTable class="min-w-[1100px]" :columns="columns" :data="items" row-key="id" :loading="loading && !items.length">
        <template #sequence="{ index }">{{ isMobile ? index + 1 : (page - 1) * 20 + index + 1 }}</template>
        <template #goal_summary="{ row }"><span :class="row.projection_degraded ? 'text-warning-700' : ''">{{ row.projection_degraded ? $t('tasks.session.list.projectionDegraded') : (row.goal_summary || $t('tasks.session.list.noGoalSummary')) }}</span></template>
        <template #status="{ row }">{{ phaseLabel(row as SessionTask) }}</template>
        <template #device_online="{ row }">{{ row.device_online ? $t('tasks.session.list.online') : $t('tasks.session.list.offline') }}</template>
        <template #last_observed_at="{ row }">{{ dateLabel(row.last_observed_at) }}</template>
        <template #progress="{ row }">{{ $t('tasks.session.list.progress', { replies: row.replies_count ?? 0, max: row.max_replies ?? '—', rounds: row.rounds_count ?? 0, decisions: row.decisions_count ?? 0 }) }}</template>
        <template #budget="{ row }">{{ $t('tasks.session.list.budget', { settled: row.cost?.settled ?? '—', max: row.max_cost_units ?? '—' }) }}</template>
        <template #expires_at="{ row }">{{ dateLabel(row.expires_at) }}</template>
        <template #actions="{ row }"><BaseButton intent="ghost" size="sm" @click="goDetail(row.id)">{{ $t('tasks.session.list.detail') }}</BaseButton></template>
      </BaseTable>
      <p v-if="!loading && !items.length" class="p-8 text-center text-muted">{{ $t('tasks.session.list.empty') }}</p>
      <p v-if="isMobile && items.length" class="p-3 text-center text-muted">{{ loadingMore ? $t('tasks.session.list.loadingMore') : items.length >= total ? $t('common.state.noMore') : $t('tasks.session.list.loadMoreHint') }}</p>
    </div>
    <BasePagination v-if="!isMobile" :current-page="page" :page-size="20" :total="total" :show-size-changer="false" @update:current-page="load" />
    <BaseModal accessible :model-value="creating" :title="$t('tasks.session.create.title')" size="xl" :close-on-overlay="false" @update:model-value="value => { if (!value) closeCreate() }">
      <form @submit.prevent="save">
        <div class="flex gap-2 mb-4"><BaseButton type="submit" :disabled="saving || !requiredReady">{{ saving ? $t('tasks.session.create.saving') : $t('tasks.session.create.saveDraft') }}</BaseButton><BaseButton type="button" intent="secondary" :disabled="saving" @click="closeCreate">{{ $t('common.button.cancel') }}</BaseButton></div>
        <p v-if="createError" role="alert" class="text-danger-600 mb-3">{{ createError }}</p>
        <BaseCard :title="$t('tasks.session.create.step1Title')" class="mb-4">
          <label class="block text-sm text-muted mb-2">{{ $t('tasks.session.create.step1Label') }}
            <textarea v-model="nlText" :class="input()" rows="3" maxlength="4000" :disabled="parsing" :placeholder="$t('tasks.session.create.step1Placeholder')" />
          </label>
          <div class="flex items-center gap-2 flex-wrap">
            <BaseButton type="button" intent="secondary" :disabled="parsing || !nlText.trim()" @click="parse">{{ parsing ? $t('tasks.session.create.parsing') : $t('tasks.session.create.parse') }}</BaseButton>
            <span v-if="parseStatus" role="status" class="text-sm" :class="parseOk ? 'text-success-600' : 'text-warning-700'">{{ parseStatus }}</span>
          </div>
          <p class="text-xs text-muted mt-2">{{ $t('tasks.session.create.step1Hint') }}</p>
        </BaseCard>
        <BaseCard :title="$t('tasks.session.create.step2Title')" class="mb-4">
          <ul class="space-y-1 text-sm">
            <li v-for="item in requiredItems" :key="item.key">
              <span>{{ item.ok ? '✅' : '⬜' }} {{ item.label }}</span>
              <span v-if="!item.ok" class="text-warning-700"> —— {{ item.hint }}</span>
            </li>
          </ul>
        </BaseCard>
        <label class="block text-sm text-muted mb-4">{{ $t('tasks.session.create.bindingSelect') }}<BaseSelect v-model="selected"><option value="">{{ $t('tasks.session.create.bindingPlaceholder') }}</option><option v-for="binding in bindings" :key="binding.id" :value="binding.id">{{ binding.conversation_label || binding.id }} · {{ binding.conversation_type }} · {{ binding.verification_status }} · {{ $t('tasks.session.create.bindingDeviceSuffix', { deviceId: binding.device_id }) }}</option></BaseSelect></label>
        <p v-if="!bindings.length" class="text-sm text-muted mb-3">{{ $t('tasks.session.create.noBindings') }}</p>
        <p class="text-sm text-muted mb-2">{{ $t('tasks.session.create.specTitle') }}</p>
        <TaskSpecForm ref="editor" :disabled="saving" />
      </form>
    </BaseModal>
  </div>
</template>
<script setup lang="ts">
import { ref, computed, nextTick, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useMobile } from '@/composables/useMobile'
import { generateUuid } from '@/utils/uuid'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import TaskSpecForm from './TaskSpecForm.vue'
import { input } from '@/variants/input'
import { sessionTasksApi, type SessionTask, type Binding } from '@/api/sessionTasks'
import { statusLabels, phaseLabel, dateLabel, errorMessage } from './presentation'
const router = useRouter(), route = useRoute(), { isMobile } = useMobile()
const { t } = useI18n()
// 状态筛选项（statusLabels 已 i18n 函数化，经 computed 保持 locale 响应）
const statusOptions = computed(() => statusLabels())
const items = ref<SessionTask[]>([]), total = ref(0), page = ref(1), status = ref(''), loading = ref(false), loadingMore = ref(false), error = ref('')
const creating = ref(false), saving = ref(false), createError = ref(''), bindings = ref<Binding[]>([]), selected = ref(''), editor = ref<InstanceType<typeof TaskSpecForm>>()
const nlText = ref(''), parsing = ref(false), parseStatus = ref(''), parseOk = ref(false)
const notifications = ref<{ id: string; task_id: string; status: string; reason?: string; created_at: string }[]>([])
let generation = 0, alive = true, controller: AbortController | undefined, draftController: AbortController | undefined, draftGeneration = 0
let saveAttempt: { body: string; key: string } | undefined
const columns = computed(() => [
  { key: 'sequence', label: t('tasks.session.list.col.seq'), width: '60px' },
  { key: 'goal_summary', label: t('tasks.session.list.col.goal') },
  { key: 'status', label: t('tasks.session.list.col.status') },
  { key: 'device_online', label: t('tasks.session.list.col.device') },
  { key: 'last_observed_at', label: t('tasks.session.list.col.lastObserved') },
  { key: 'progress', label: t('tasks.session.list.col.progress') },
  { key: 'budget', label: t('tasks.session.list.col.budget') },
  { key: 'expires_at', label: t('tasks.session.list.col.expiresAt') },
  { key: 'actions', label: t('common.table.actions'), width: '80px' },
])
async function load(next = 1, append = false) {
  controller?.abort(); controller = new AbortController(); const gen = ++generation
  if (append) loadingMore.value = true; else loading.value = true
  error.value = ''
  try { const [result, inbox] = await Promise.all([sessionTasksApi.list(status.value, (next - 1) * 20, controller.signal), sessionTasksApi.notifications(controller.signal)]); if (!alive || gen !== generation) return; notifications.value = inbox.items; items.value = append ? [...items.value, ...result.items.filter(item => !items.value.some(old => old.id === item.id))] : result.items; total.value = result.total; page.value = next }
  catch (e) { if (alive && gen === generation && (e as Error).name !== 'AbortError') error.value = errorMessage(e) }
  finally { if (alive && gen === generation) { loading.value = false; loadingMore.value = false } }
}
function onScroll(event: Event) { const el = event.target as HTMLElement; if (isMobile.value && !loading.value && !loadingMore.value && items.value.length < total.value && el.scrollHeight - el.scrollTop - el.clientHeight < 80) void load(page.value + 1, true) }
function goDetail(id: string) { void router.push({ name: 'tenant-weixin-session-task-detail', params: { taskId: id } }) }
// 必要要素清单：目标用户 / 任务目标 / 完成方式 / 截止时间（解析与表单状态实时汇总）
const missingFieldKeys: Record<string, string> = { binding: 'tasks.session.missingField.binding', goal: 'tasks.session.missingField.goal', completion_rule: 'tasks.session.missingField.completionRule', expires_at: 'tasks.session.missingField.expiresAt' }
const editorForm = computed(() => editor.value?.form)
const requiredItems = computed(() => [
  { key: 'binding', label: t('tasks.session.required.binding'), ok: !!selected.value, hint: t('tasks.session.required.bindingHint') },
  { key: 'goal', label: t('tasks.session.required.goal'), ok: !!editorForm.value?.goal?.trim(), hint: t('tasks.session.required.goalHint') },
  { key: 'completion_rule', label: t('tasks.session.required.completion'), ok: !!editorForm.value?.mode, hint: t('tasks.session.required.completionHint') },
  { key: 'expires_at', label: t('tasks.session.required.deadline'), ok: !!editorForm.value?.expires, hint: t('tasks.session.required.deadlineHint') },
])
const requiredReady = computed(() => requiredItems.value.every(item => item.ok))
async function parse() {
  if (parsing.value || !nlText.value.trim()) return
  parsing.value = true; parseStatus.value = ''; parseOk.value = false; createError.value = ''
  try {
    const result = await sessionTasksApi.parseSpec(nlText.value.trim(), draftController?.signal)
    if (result.bindings?.length) bindings.value = result.bindings
    if (result.binding_candidates[0]?.id) selected.value = result.binding_candidates[0].id
    await nextTick()
    editor.value?.load(result.spec)
    const missing = result.missing.map(item => (missingFieldKeys[item.field] ? t(missingFieldKeys[item.field]) : item.field)).filter(Boolean)
    parseOk.value = !result.parse_error
    parseStatus.value = result.parse_error || (missing.length ? t('tasks.session.create.parseDoneMissing', { items: missing.join('、') }) : t('tasks.session.create.parseDone'))
  } catch (e) {
    if ((e as Error).name !== 'AbortError') parseStatus.value = t('tasks.session.create.parseFallback', { error: errorMessage(e) })
  } finally { parsing.value = false }
}
function closeCreate() { if (saving.value) return; if (!window.confirm(t('tasks.session.create.closeConfirm'))) return; creating.value = false }
async function openCreate() { creating.value = true; selected.value = ''; createError.value = ''; saveAttempt = undefined; nlText.value = ''; parseStatus.value = ''; parseOk.value = false; draftController?.abort(); draftController = new AbortController(); const gen = ++draftGeneration; try { const data = await sessionTasksApi.bindings(draftController.signal); if (alive && gen === draftGeneration && creating.value) bindings.value = data } catch(e) { if (alive && gen === draftGeneration && (e as Error).name !== 'AbortError') createError.value = errorMessage(e) } }
async function save() {
  if (saving.value) return
  if (!requiredReady.value) { createError.value = t('tasks.session.create.requiredNotReady'); return }
  const binding = bindings.value.find(b => b.id === selected.value); if (!binding || !editor.value) return
  const gen = draftGeneration; saving.value = true; createError.value = ''
  try { const body = { scenario_key: 'weixin.conversation.v1', device_id: binding.device_id, account_binding_id: binding.account_binding_id, conversation_binding_id: binding.id, spec: editor.value.getSpec() }; const serialized = JSON.stringify(body); if (saveAttempt?.body !== serialized) saveAttempt = { body: serialized, key: generateUuid() }; const result = await sessionTasksApi.create(body, saveAttempt.key, draftController?.signal); if (alive && gen === draftGeneration && creating.value) { creating.value = false; goDetail(result.task_id) } }
  catch(e) { if (alive && gen === draftGeneration && (e as Error).name !== 'AbortError') createError.value = errorMessage(e) }
  finally { if (alive && gen === draftGeneration) saving.value = false }
}
watch(creating, value => { if (!value) { draftController?.abort(); draftGeneration++; saving.value = false } })
watch(() => route.params.tenant_id, () => { items.value = []; notifications.value = []; creating.value = false; void load(1) })
watch(isMobile, () => { void load(1) })
onMounted(() => { void load() })
onBeforeUnmount(() => { alive = false; generation++; draftGeneration++; controller?.abort(); draftController?.abort() })
</script>
