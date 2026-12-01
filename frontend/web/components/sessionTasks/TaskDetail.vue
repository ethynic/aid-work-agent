<template>
  <div class="page-container p-4 overflow-y-auto">
    <div class="page-toolbar flex-wrap gap-2">
      <div class="flex flex-wrap gap-2"><BaseButton intent="secondary" @click="router.push({ name: 'tenant-weixin-session-tasks' })">{{ $t('tasks.session.backToList') }}</BaseButton><BaseBadge intent="warning">{{ $t('tasks.session.badgeDevelopingShort') }}</BaseBadge><BaseBadge v-if="task" :intent="task.status === 'completed' ? 'success' : 'neutral'">{{ phaseLabel(task) }}</BaseBadge></div>
      <BaseButton intent="ghost" :disabled="busy || editing || loading" @click="load">{{ $t('tasks.session.refresh') }}</BaseButton>
    </div>
    <p v-if="error" role="alert" class="text-danger-600 p-3">{{ error }}</p>
    <p v-if="notice" role="status" class="text-success-600 p-3">{{ notice }}</p>
    <p v-if="loading && !task" class="p-6 text-muted">{{ $t('common.state.loading') }}</p>
    <template v-if="task">
      <p v-if="!capabilities.publish_enabled" class="p-3 mb-4 bg-warning-50 text-warning-800 rounded">{{ capabilities.reason || $t('tasks.session.detail.gateNotEnabled') }}</p>
      <div class="flex flex-wrap gap-2 mb-4">
        <BaseButton v-if="canEdit" :disabled="busy" intent="secondary" @click="startEdit">{{ $t('tasks.session.detail.editDraft') }}</BaseButton>
        <BaseButton v-if="canEdit" :disabled="busy || editing || !capabilities.publish_enabled || !task.draft_spec" @click="reviewing = true">{{ $t('tasks.session.detail.viewPublishConfirm') }}</BaseButton>
        <BaseButton v-if="task.status === 'active'" :disabled="busy || !capabilities.publish_enabled" intent="secondary" @click="controlAction = 'pause'">{{ $t('tasks.session.detail.pause') }}</BaseButton>
        <BaseButton v-if="['paused', 'human_required', 'blocked'].includes(task.status)" :disabled="busy || editing || !capabilities.publish_enabled" intent="secondary" @click="openResume">{{ $t('tasks.session.detail.resume') }}</BaseButton>
        <BaseButton v-if="['active', 'paused'].includes(task.status)" :disabled="busy || !capabilities.publish_enabled" intent="secondary" @click="controlAction = 'handoff'">{{ $t('tasks.session.detail.handoff') }}</BaseButton>
        <BaseButton v-if="['active', 'paused', 'human_required', 'blocked'].includes(task.status)" :disabled="busy || !capabilities.publish_enabled" intent="danger-ghost" @click="controlAction = 'stop'">{{ $t('tasks.session.detail.stop') }}</BaseButton>
      </div>
      <BaseCard :title="$t('tasks.session.detail.statusCard')" class="mb-4">
        <dl class="grid grid-cols-1 md:grid-cols-3 gap-3 text-sm break-words">
          <div><dt class="text-muted">{{ $t('tasks.session.detail.conversation') }}</dt><dd>{{ task.binding_label || task.conversation_binding_id }}</dd></div>
          <div><dt class="text-muted">{{ $t('tasks.session.detail.device') }}</dt><dd>{{ task.device_id }} · {{ task.device_online ? $t('tasks.session.list.online') : $t('tasks.session.list.offline') }}</dd></div>
          <div><dt class="text-muted">{{ $t('tasks.session.detail.accountBinding') }}</dt><dd>{{ task.account_binding_id }}</dd></div>
          <div><dt class="text-muted">{{ $t('tasks.session.detail.lastObserved') }}</dt><dd>{{ dateLabel(task.last_observed_at) }}</dd></div>
          <div><dt class="text-muted">{{ $t('tasks.session.detail.progress') }}</dt><dd>{{ $t('tasks.session.detail.progressDetail', { replies: task.replies_count ?? 0, max: task.spec?.limits.max_replies ?? '—', rounds: task.rounds_count ?? 0, decisions: task.decisions_count ?? 0, maxDecisions: task.spec?.limits.max_decisions ?? '—' }) }}</dd></div>
          <div><dt class="text-muted">{{ $t('tasks.session.detail.credits') }}</dt><dd>{{ $t('tasks.session.detail.creditsDetail', { settled: task.cost?.settled ?? 0, reserved: task.cost?.reserved ?? 0 }) }}</dd></div>
          <div><dt class="text-muted">{{ $t('tasks.session.detail.versionWatermark') }}</dt><dd>{{ task.version }} / {{ task.input_version ?? $t('tasks.session.detail.versionUnknown') }}</dd></div>
          <div v-if="task.blocked_reason || task.completion_reason"><dt class="text-muted">{{ $t('tasks.session.detail.statusReason') }}</dt><dd>{{ task.blocked_reason || task.completion_reason }}</dd></div>
        </dl>
      </BaseCard>
      <BaseCard v-if="displaySpec" :title="task.draft_spec ? $t('tasks.session.detail.draftSpecCard') : $t('tasks.session.detail.publishedSpecCard')" class="mb-4">
        <SpecSummary :spec="displaySpec" />
      </BaseCard>
      <BaseCard v-if="editing" :title="$t('tasks.session.detail.editDraftCard')" class="mb-4">
        <form @submit.prevent="save"><div class="flex gap-2 mb-4"><BaseButton type="submit" :disabled="busy">{{ $t('tasks.session.create.saveDraft') }}</BaseButton><BaseButton type="button" intent="secondary" :disabled="busy" @click="cancelEdit">{{ $t('tasks.session.detail.discardEdit') }}</BaseButton></div><TaskSpecForm ref="editor" :disabled="busy" /></form>
      </BaseCard>
      <BaseCard :title="$t('tasks.session.detail.timelineCard')">
        <div class="flex gap-2 mb-3"><BaseButton intent="secondary" :disabled="loading || busy || historyPage === 0" @click="changeHistory(-1)">{{ $t('tasks.session.detail.prevPage') }}</BaseButton><span class="text-sm self-center">{{ $t('tasks.session.detail.pageInfo', { page: historyPage + 1 }) }}</span><BaseButton intent="secondary" :disabled="loading || busy || !hasMoreHistory" @click="changeHistory(1)">{{ $t('tasks.session.detail.nextPage') }}</BaseButton></div>
        <p class="text-sm text-muted mb-3">{{ $t('tasks.session.detail.timelineHint') }}</p>
        <div v-for="section in timelineSections" :key="section.key" class="mb-5 overflow-x-auto">
          <h3 class="font-medium text-sm mb-2">{{ section.label }}</h3>
          <BaseTable :columns="section.columns" :data="timeline[section.key] || []" row-key="id">
            <template #delivery_state="{ row }">{{ row.delivery_phase === 'submitted' ? $t('tasks.session.detail.submittedState') : row.delivery_state }}</template>
            <template #created_at="{ row }">{{ dateLabel(row.created_at) }}</template>
            <template #evidence="{ row }"><pre class="whitespace-pre-wrap break-all text-xs max-w-lg">{{ evidenceText(row) }}</pre></template>
            <template #run_id="{ row }"><RouterLink v-if="row.run_id" class="text-primary-600 underline" :to="{ name: 'tenant-weixin-marketing-run-detail', params: { runId: row.run_id } }">{{ row.run_id }}</RouterLink><span v-else>—</span></template>
          </BaseTable>
          <p v-if="!timeline[section.key]?.length" class="text-sm text-muted p-3">{{ $t('tasks.session.detail.empty') }}</p>
        </div>
      </BaseCard>
    </template>
    <BaseModal accessible :model-value="reviewing" :title="$t('tasks.session.detail.publishModalTitle')" size="lg" :close-on-overlay="false" @update:model-value="value => { if (!busy) reviewing = value }">
      <template v-if="task?.draft_spec"><p class="mb-3 text-sm">{{ $t('tasks.session.detail.publishInfoObject', { object: task.binding_label || task.conversation_binding_id }) }}<br />{{ $t('tasks.session.detail.publishInfoDevice', { device: task.device_id }) }}<br />{{ $t('tasks.session.detail.publishInfoAccount', { account: task.account_binding_id }) }}<br />{{ $t('tasks.session.detail.publishInfoVersion', { version: task.version }) }}</p><SpecSummary :spec="task.draft_spec" /><p class="text-sm text-muted mt-4">{{ $t('tasks.session.detail.publishModalHint') }}</p></template>
      <template #footer><BaseButton intent="secondary" :disabled="busy" @click="reviewing = false">{{ $t('common.button.cancel') }}</BaseButton><BaseButton :disabled="busy || !capabilities.publish_enabled" @click="publish">{{ busy ? $t('tasks.session.detail.publishing') : $t('tasks.session.detail.confirmPublish') }}</BaseButton></template>
    </BaseModal>
    <BaseModal accessible :model-value="!!controlAction" :title="controlAction ? actionLabels[controlAction] : $t('tasks.session.detail.controlTitle')" size="md" :close-on-overlay="false" @update:model-value="value => { if (!value && !busy) controlAction = '' }">
      <p class="text-sm">{{ controlAction === 'stop' ? $t('tasks.session.detail.stopHint') : controlAction === 'handoff' ? $t('tasks.session.detail.handoffHint') : controlAction === 'pause' ? $t('tasks.session.detail.pauseHint') : $t('tasks.session.detail.resumeHint') }}</p>
      <label v-if="controlAction === 'resume'" class="block mt-4 text-sm text-muted">{{ $t('tasks.session.detail.resumeWatermark') }}<BaseSelect v-model="resumeMode"><option value="">{{ $t('tasks.session.detail.resumePlaceholder') }}</option><option value="fresh_baseline">{{ $t('tasks.session.detail.resumeFreshBaseline', { version: task?.input_version ?? $t('tasks.session.detail.versionUnknown') }) }}</option></BaseSelect></label>
      <template #footer><BaseButton intent="secondary" :disabled="busy" @click="controlAction = ''">{{ $t('common.button.cancel') }}</BaseButton><BaseButton :disabled="busy || (controlAction === 'resume' && (!resumeMode || task?.input_version === undefined))" @click="control">{{ $t('tasks.session.detail.confirmAction', { action: actionLabels[controlAction] || '' }) }}</BaseButton></template>
    </BaseModal>
  </div>
</template>
<script setup lang="ts">
import { ref, computed, watch, nextTick, onBeforeUnmount } from 'vue'
import { useRoute, useRouter, onBeforeRouteLeave } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import { generateUuid } from '@/utils/uuid'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import TaskSpecForm from './TaskSpecForm.vue'
import SpecSummary from './SpecSummary.vue'
import { sessionTasksApi, SessionTaskApiError, type SessionTask, type Timeline } from '@/api/sessionTasks'
import { phaseLabel, dateLabel, errorMessage } from './presentation'
const route = useRoute(), router = useRouter(), task = ref<SessionTask>(), timeline = ref<Timeline>({ batches: [], decisions: [], executions: [] })
const { t } = useI18n()
const capabilities = ref({ publish_enabled: false, reason: '' }), loading = ref(false), busy = ref(false), error = ref(''), notice = ref(''), editing = ref(false), reviewing = ref(false), controlAction = ref(''), resumeMode = ref(''), editor = ref<InstanceType<typeof TaskSpecForm>>()
const historyPage = ref(0), hasMoreHistory = computed(() => Object.values(timeline.value).some(value => Array.isArray(value) && value.length >= 100))
const canEdit = computed(() => !!task.value && ['draft', 'paused'].includes(task.value.status)), displaySpec = computed(() => task.value?.draft_spec || task.value?.spec)
const actionLabels = computed<Record<string, string>>(() => ({
  pause: t('tasks.session.detail.pause'),
  resume: t('tasks.session.detail.resume'),
  stop: t('tasks.session.detail.stop'),
  handoff: t('tasks.session.detail.handoff'),
}))
let alive = true, generation = 0, controller: AbortController | undefined, mutationController: AbortController | undefined, timer: ReturnType<typeof setTimeout> | undefined
let publishAttempt: { id: string; version: number; confirmation: string; key: string } | undefined
const timelineSections = computed<{ key: keyof Timeline; label: string; columns: { key: string; label: string }[] }[]>(() => [
  { key: 'batches', label: t('tasks.session.timeline.batches'), columns: [{ key: 'batch_id', label: t('tasks.session.timeline.batch') }, { key: 'input_version', label: t('tasks.session.timeline.watermark') }, { key: 'status', label: t('tasks.session.timeline.status') }, { key: 'created_at', label: t('tasks.session.timeline.time') }] },
  { key: 'messages', label: t('tasks.session.timeline.messages'), columns: [{ key: 'message_id', label: t('tasks.session.timeline.message') }, { key: 'sender', label: t('tasks.session.timeline.sender') }, { key: 'text', label: t('tasks.session.timeline.text') }, { key: 'evidence', label: t('tasks.session.timeline.evidence') }] },
  { key: 'decisions', label: t('tasks.session.timeline.decisions'), columns: [{ key: 'decision_kind', label: t('tasks.session.timeline.kind') }, { key: 'status', label: t('tasks.session.timeline.status') }, { key: 'text', label: t('tasks.session.timeline.decisionText') }, { key: 'evidence', label: t('tasks.session.timeline.evidence') }, { key: 'created_at', label: t('tasks.session.timeline.time') }] },
  { key: 'executions', label: t('tasks.session.timeline.executions'), columns: [{ key: 'decision_id', label: t('tasks.session.timeline.decision') }, { key: 'delivery_state', label: t('tasks.session.timeline.deliveryState') }, { key: 'invocation_state', label: t('tasks.session.timeline.invocationState') }, { key: 'run_id', label: t('tasks.session.timeline.runDetail') }] },
])
function evidenceText(row: Record<string, any>) { return JSON.stringify(row.completion_evidence || row.evidence_ref || row.evidence || null, null, 2) || '—' }
function schedule() { clearTimeout(timer); if (alive && task.value && !['draft', 'completed', 'stopped'].includes(task.value.status) && !editing.value && !busy.value && !reviewing.value && !controlAction.value) timer = setTimeout(() => { void load() }, 10000) }
async function load() {
  clearTimeout(timer); controller?.abort(); controller = new AbortController(); const gen = ++generation, id = String(route.params.taskId); loading.value = true
  try { const [detail, history, caps] = await Promise.all([sessionTasksApi.get(id, controller.signal), sessionTasksApi.timeline(id, controller.signal, historyPage.value * 100), sessionTasksApi.capabilities(controller.signal)]); if (!alive || gen !== generation) return; task.value = detail; timeline.value = history; capabilities.value = { publish_enabled: caps.publish_enabled, reason: caps.reason || '' } }
  catch(e) { if (alive && gen === generation && (e as Error).name !== 'AbortError') error.value = errorMessage(e) }
  finally { if (alive && gen === generation) { loading.value = false; schedule() } }
}
async function startEdit() { clearTimeout(timer); controller?.abort(); generation++; loading.value = false; editing.value = true; await nextTick(); if (displaySpec.value) editor.value?.load(displaySpec.value) }
function cancelEdit() { if (!window.confirm(t('tasks.session.detail.discardConfirm'))) return; editing.value = false; schedule() }
function changeHistory(delta: number) { if (editing.value || reviewing.value || controlAction.value) return; historyPage.value = Math.max(0, historyPage.value + delta); void load() }
async function mutate(action: (signal: AbortSignal) => Promise<void>) {
  if (busy.value || !task.value) return; clearTimeout(timer); controller?.abort(); const gen = ++generation; const actionController = new AbortController(); mutationController = actionController; busy.value = true; error.value = ''; notice.value = ''
  try { await action(mutationController.signal); if (!alive || gen !== generation) return; notice.value = t('tasks.session.detail.done'); reviewing.value = false; controlAction.value = ''; editing.value = false; publishAttempt = undefined; await load() }
  catch(e) { if (alive && gen === generation && (e as Error).name !== 'AbortError') { error.value = errorMessage(e); if (e instanceof SessionTaskApiError && ['CONFLICT', 'CONFIRMATION_INVALID', 'IDEMPOTENCY_CONFLICT'].includes(e.code)) { publishAttempt = undefined; error.value += t('tasks.session.detail.conflictSuffix'); reviewing.value = false } } }
  finally { if (alive && mutationController === actionController) { busy.value = false; schedule() } }
}
function save() { if (!task.value || !editor.value) return; let spec; try { spec = editor.value.getSpec() } catch(e) { error.value = errorMessage(e); return } const id = task.value.id, version = task.value.version; void mutate(async signal => { await sessionTasksApi.save(id, version, spec, signal) }) }
function publish() { if (!task.value || !capabilities.value.publish_enabled || !reviewing.value) return; const id = task.value.id, version = task.value.version; void mutate(async signal => { if (!publishAttempt || publishAttempt.id !== id || publishAttempt.version !== version) { const result = await sessionTasksApi.confirm(id, version, signal); if (signal.aborted) return; publishAttempt = { id, version, confirmation: result.confirmation_id, key: generateUuid() } } await sessionTasksApi.publish(id, version, publishAttempt.confirmation, publishAttempt.key, signal) }) }
function openResume() { resumeMode.value = ''; controlAction.value = 'resume' }
function control() { if (!task.value || !capabilities.value.publish_enabled || !controlAction.value || (controlAction.value === 'resume' && (!resumeMode.value || task.value.input_version === undefined))) return; const { id, version, input_version } = task.value, action = controlAction.value; void mutate(async signal => { await sessionTasksApi.control(id, version, action, input_version, signal) }) }
watch([reviewing, controlAction], () => { if (reviewing.value || controlAction.value) { clearTimeout(timer); controller?.abort(); generation++; loading.value = false } else schedule() })
watch(() => route.fullPath, () => { generation++; controller?.abort(); mutationController?.abort(); mutationController = undefined; task.value = undefined; historyPage.value = 0; timeline.value = { batches: [], decisions: [], executions: [] }; editing.value = false; reviewing.value = false; controlAction.value = ''; busy.value = false; publishAttempt = undefined; void load() }, { immediate: true })
onBeforeRouteLeave(() => !editing.value || window.confirm(t('tasks.session.detail.leaveConfirm')))
onBeforeUnmount(() => { alive = false; generation++; clearTimeout(timer); controller?.abort(); mutationController?.abort() })
</script>
