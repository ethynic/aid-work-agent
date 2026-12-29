<template>
  <div :class="embedded ? 'h-full' : 'h-screen'" class="flex flex-col min-w-0 bg-canvas">
    <AppHeader :title="$t('wecom.scheduled.title')" :is-logged-in="isLoggedIn" :user="user" @toggle-sidebar="toggleSidebar?.()" @logout="logout" />
    <main class="flex-1 min-h-0 overflow-y-auto p-3 sm:p-6">
      <div class="max-w-6xl mx-auto space-y-4">
        <section class="min-w-0 bg-surface border border-default rounded-xl overflow-hidden">
          <div class="flex flex-wrap justify-between items-center gap-3 border-b border-default p-3 sm:px-4">
            <nav class="flex flex-wrap gap-1" :aria-label="$t('wecom.scheduled.title')">
              <BaseButton :intent="view === 'plans' ? 'secondary' : 'ghost'" :aria-current="view === 'plans' ? 'page' : undefined"
                @click="selectView('plans')">{{ $t('wecom.scheduled.plansView') }}</BaseButton>
              <BaseButton :intent="view === 'history' ? 'secondary' : 'ghost'" :aria-current="view === 'history' ? 'page' : undefined"
                @click="selectView('history')">{{ $t('wecom.scheduled.historyView') }}</BaseButton>
            </nav>
            <div class="flex flex-wrap items-center gap-2">
              <BaseButton intent="ghost" :disabled="loading" @click="load">{{ $t('wecom.common.refresh') }}</BaseButton>
              <BaseButton v-if="view === 'plans'" @click="openForm(null)">{{ $t('wecom.scheduled.createConfig') }}</BaseButton>
            </div>
          </div>
          <p v-if="error" role="alert" class="mx-4 my-3 text-sm text-danger-700">{{ error }}</p>
          <div v-if="view === 'history' && historyPlan" class="flex flex-wrap items-center gap-2 px-4 py-2 border-b border-default">
            <span class="text-sm text-muted break-all">{{ $t('wecom.scheduled.currentConfig', { name: historyPlan.name }) }}</span>
            <BaseButton intent="ghost" @click="selectView('history')">{{ $t('wecom.scheduled.showAllRecords') }}</BaseButton>
          </div>

          <div v-if="view === 'plans'" class="table-scroll-wrapper overflow-x-auto" tabindex="0" :aria-label="$t('wecom.scheduled.plansView')">
            <BaseTable :columns="planColumns" :data="plans" row-key="task_id">
              <template #empty>{{ loading ? $t('wecom.scheduled.loadingPlans') : $t('wecom.scheduled.emptyPlans') }}</template>
              <template #name="{ row }">
                <span class="block max-w-64 truncate font-medium text-default" :title="row.name">{{ row.name }}</span>
                <span class="block max-w-64 truncate text-xs text-muted" :title="targetSummary(row as ScheduledSendPlan)">{{ targetSummary(row as ScheduledSendPlan) }}</span>
              </template>
              <template #binding="{ row }">
                <span class="block max-w-44 truncate" :title="row.device_name || row.device_id">{{ row.device_name || row.device_id.slice(0, 8) }}</span>
                <span class="block max-w-44 truncate text-xs text-muted" :title="row.account">{{ row.account }}</span>
              </template>
              <template #rule="{ row }"><span class="whitespace-nowrap">{{ scheduleLabel(row as ScheduledSendPlan) }}</span></template>
              <template #owner="{ row }"><span class="block max-w-32 truncate" :title="ownerLabel(row as ScheduledSendPlan)">{{ ownerLabel(row as ScheduledSendPlan) }}</span></template>
              <template #next_due_at="{ row }"><span class="whitespace-nowrap">{{ formatTime(row.next_due_at) }}</span></template>
              <template #status="{ row }">
                <BaseBadge :intent="planStates[row.status].intent">{{ $t(`wecom.scheduled.planStatus.${row.status}`) }}</BaseBadge>
              </template>
              <template #actions="{ row }">
                <div class="flex flex-wrap items-center gap-1 min-w-40">
                  <BaseButton v-if="ownPlan(row as ScheduledSendPlan) && row.status === 'paused'" intent="ghost" :disabled="!!updating" @click="changeState(row as ScheduledSendPlan, 'enable')">{{ $t('wecom.scheduled.enable') }}</BaseButton>
                  <BaseButton v-if="ownPlan(row as ScheduledSendPlan) && row.status !== 'paused'" intent="ghost" :disabled="!!updating" @click="changeState(row as ScheduledSendPlan, 'pause')">{{ $t('wecom.scheduled.pause') }}</BaseButton>
                  <BaseButton v-if="ownPlan(row as ScheduledSendPlan)" intent="ghost" :disabled="row.status !== 'paused' || !!updating"
                    :title="row.status !== 'paused' ? $t('wecom.scheduled.pauseFirst') : undefined" @click="openForm(row as ScheduledSendPlan)">{{ $t('common.button.edit') }}</BaseButton>
                  <BaseButton intent="ghost" @click="selectView('history', row as ScheduledSendPlan)">{{ $t('wecom.scheduled.records') }}</BaseButton>
                  <BaseButton v-if="ownPlan(row as ScheduledSendPlan)" intent="danger-ghost" :disabled="!!updating" @click="askDelete(row as ScheduledSendPlan)">{{ $t('common.button.delete') }}</BaseButton>
                </div>
              </template>
            </BaseTable>
          </div>
          <div v-else class="table-scroll-wrapper overflow-x-auto" tabindex="0" :aria-label="$t('wecom.scheduled.historyView')">
            <BaseTable :columns="historyColumns" :data="executions" row-key="id">
              <template #empty>{{ loading ? $t('wecom.scheduled.loadingHistory') : $t('wecom.scheduled.emptyHistory') }}</template>
              <template #plan_name="{ row }"><span class="block max-w-48 truncate">{{ row.plan_name }}</span></template>
              <template #session_name="{ row }"><span class="block max-w-48 truncate">{{ row.session_name || $t('wecom.common.unnamedSession') }}</span></template>
              <template #owner="{ row }"><span class="block max-w-32 truncate" :title="ownerLabel(row as ScheduledSendExecution)">{{ ownerLabel(row as ScheduledSendExecution) }}</span></template>
              <template #due_at="{ row }"><span class="whitespace-nowrap">{{ formatTime(row.due_at) }}</span></template>
              <template #started_at="{ row }"><span class="whitespace-nowrap">{{ formatTime(row.started_at) }}</span></template>
              <template #status="{ row }">
                <div class="space-y-1">
                  <BaseBadge :intent="executionStates[row.status].intent">{{ $t(`wecom.scheduled.execStatus.${row.status}`) }}</BaseBadge>
                  <p v-if="row.reason" class="m-0 text-xs text-muted">{{ row.reason }}</p>
                </div>
              </template>
              <template #diagnostic_id="{ row }">
                <div v-if="row.diagnostic_id" class="space-y-1">
                  <code class="block text-xs text-muted break-all">{{ row.diagnostic_id }}</code>
                  <BaseButton intent="ghost" @click="copyDiagnostic(row.diagnostic_id)">{{ $t('wecom.scheduled.copyDiag') }}</BaseButton>
                </div>
                <span v-else class="text-muted">—</span>
              </template>
            </BaseTable>
          </div>
          <div class="flex flex-wrap justify-between items-center gap-2 border-t border-default p-3 sm:px-4">
            <span class="text-xs text-muted">{{ $t('wecom.scheduled.timeNote') }}</span>
            <div v-if="offset || hasMore" class="flex items-center gap-2">
              <BaseButton intent="secondary" :disabled="!offset || loading" @click="move(-20)">{{ $t('wecom.scheduled.prevPage') }}</BaseButton>
              <BaseButton intent="secondary" :disabled="!hasMore || loading" @click="move(20)">{{ $t('wecom.scheduled.nextPage') }}</BaseButton>
            </div>
          </div>
        </section>
      </div>
    </main>

    <WecomScheduledSendForm v-if="formOpen" :plan="editing" @close="formOpen = false" @saved="onSaved" />
    <BaseModal :model-value="!!deleting" :title="$t('wecom.scheduled.deleteTitle')" size="sm" accessible :show-fullscreen="false"
      @update:model-value="open => { if (!open && !updating) deleting = null }">
      <p class="m-0 text-sm break-words">{{ $t('wecom.scheduled.deleteMessage', { name: deleting?.name }) }}</p>
      <p v-if="deleteError" role="alert" class="text-sm text-danger-700">{{ deleteError }}</p>
      <template #footer>
        <BaseButton intent="secondary" :disabled="!!updating" @click="deleting = null">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton intent="danger" :disabled="!!updating" @click="confirmDelete">{{ $t('wecom.scheduled.confirmDelete') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import WecomScheduledSendForm from './WecomScheduledSendForm.vue'
import { canSeeAllTenant, isOwnRow, ownerText } from '@/components/wecomConversation/ownerLabel'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { deleteScheduledSend, listScheduledSendExecutions, listScheduledSends, setScheduledSendState,
  type ScheduledSendExecution, type ScheduledSendPlan } from '@/api/wecomConversation'

defineProps<{ embedded?: boolean }>()
const { admin, isLoggedIn, logout } = useTenantAuth()
const user = computed(() => admin.value ? { user_id: admin.value.user_id, username: admin.value.username, phone: admin.value.phone } : null)
const toggleSidebar = inject<() => void>('toggleSidebar')
const route = useRoute()
const toast = useToast()

type View = 'plans' | 'history'
type Badge = { label: string; intent: 'success' | 'neutral' | 'warning' | 'danger' | 'info' }
const { t } = useI18n()
// 状态徽章：label 按当前语言经 i18n 取值（intent 保持静态）
const planStates = computed<Record<string, Badge>>(() => ({
  paused: { label: t('wecom.scheduled.planStatus.paused'), intent: 'neutral' },
  active: { label: t('wecom.scheduled.planStatus.active'), intent: 'success' },
  completed: { label: t('wecom.scheduled.planStatus.completed'), intent: 'neutral' },
  expired: { label: t('wecom.scheduled.planStatus.expired'), intent: 'warning' },
}))
const executionStates = computed<Record<string, Badge>>(() => ({
  queued: { label: t('wecom.scheduled.execStatus.queued'), intent: 'neutral' },
  dispatched: { label: t('wecom.scheduled.execStatus.dispatched'), intent: 'info' },
  running: { label: t('wecom.scheduled.execStatus.running'), intent: 'info' },
  succeeded: { label: t('wecom.scheduled.execStatus.succeeded'), intent: 'success' },
  failed: { label: t('wecom.scheduled.execStatus.failed'), intent: 'danger' },
  expired: { label: t('wecom.scheduled.execStatus.expired'), intent: 'warning' },
  cancelled: { label: t('wecom.scheduled.execStatus.cancelled'), intent: 'neutral' },
  unknown: { label: t('wecom.scheduled.execStatus.unknown'), intent: 'warning' },
}))
// 管理员全租户只读视图：计划/执行记录标注属主；写操作（启用/暂停/编辑/删除）仍限本人
const adminSeesAll = computed(() => canSeeAllTenant(admin.value))
function ownPlan(plan: ScheduledSendPlan): boolean {
  return !adminSeesAll.value || isOwnRow(plan, admin.value)
}
function ownerLabel(row: { user_id?: string | null; owner_name?: string | null }): string {
  return ownerText(row, admin.value, t)
}
const planColumns = computed(() => [
  { key: 'name', label: t('wecom.scheduled.planCols.name') },
  { key: 'binding', label: t('wecom.scheduled.planCols.binding') },
  { key: 'rule', label: t('wecom.scheduled.planCols.rule') },
  ...(adminSeesAll.value ? [{ key: 'owner', label: t('wecom.scheduled.planCols.owner'), minWidth: '6rem' }] : []),
  { key: 'next_due_at', label: t('wecom.scheduled.planCols.nextDue') },
  { key: 'status', label: t('wecom.scheduled.planCols.status') },
  { key: 'actions', label: t('common.table.actions') },
])
const historyColumns = computed(() => [
  { key: 'plan_name', label: t('wecom.scheduled.historyCols.name') },
  { key: 'session_name', label: t('wecom.scheduled.historyCols.session') },
  ...(adminSeesAll.value ? [{ key: 'owner', label: t('wecom.scheduled.historyCols.owner'), minWidth: '6rem' }] : []),
  { key: 'due_at', label: t('wecom.scheduled.historyCols.dueAt') },
  { key: 'started_at', label: t('wecom.scheduled.historyCols.startedAt') },
  { key: 'status', label: t('wecom.scheduled.historyCols.result'), minWidth: '8rem' },
  { key: 'diagnostic_id', label: t('wecom.scheduled.historyCols.diagnostic'), minWidth: '10rem' },
])

const view = ref<View>('plans')
const plans = ref<ScheduledSendPlan[]>([])
const executions = ref<ScheduledSendExecution[]>([])
const historyPlan = ref<ScheduledSendPlan | null>(null)
const offset = ref(0)
const hasMore = ref(false)
const loading = ref(false)
const error = ref('')
const editing = ref<ScheduledSendPlan | null>(null)
const formOpen = ref(false)
const deleting = ref<ScheduledSendPlan | null>(null)
const deleteError = ref('')
const updating = ref('')
let loadRequest = 0

function message(e: unknown) { return e instanceof Error ? e.message : String(e) }
const formatter = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
function formatTime(value?: string | null) {
  if (!value) return '—'
  const iso = value.replace(' ', 'T')
  const date = new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(iso) ? iso : `${iso}+08:00`)
  return Number.isNaN(date.valueOf()) ? '—' : formatter.format(date)
}
function scheduleLabel(plan: ScheduledSendPlan) {
  if (plan.schedule_type === 'once') return t('wecom.scheduled.once', { time: formatTime(plan.time_config.run_at) })
  const { hour, minute, weekdays } = plan.time_config
  const clock = [hour, minute].map(value => String(value ?? 0).padStart(2, '0')).join(':')
  if (plan.schedule_type === 'daily') return t('wecom.scheduled.daily', { time: clock })
  const days = (weekdays || []).map(day => t(`wecom.scheduled.weekdayShort.${day}`)).join(',')
  return t('wecom.scheduled.weekly', { days, time: clock })
}
function targetSummary(plan: ScheduledSendPlan) {
  const names = plan.sessions.slice(0, 2).map(session => plan.session_names?.[session] || t('wecom.common.unnamedSession'))
  return `${names.join(',')}${plan.sessions.length > 2 ? t('wecom.scheduled.andMore', { count: plan.sessions.length }) : ''}`
}

async function load() {
  const request = ++loadRequest
  error.value = ''
  loading.value = true
  try {
    if (view.value === 'history') {
      const data = await listScheduledSendExecutions(offset.value, historyPlan.value?.task_id)
      if (request !== loadRequest) return
      executions.value = data.executions
      hasMore.value = data.has_more
    } else {
      const data = await listScheduledSends(offset.value)
      if (request !== loadRequest) return
      plans.value = data.plans
      hasMore.value = data.has_more
    }
  } catch (e) {
    if (request === loadRequest) error.value = message(e)
  } finally {
    if (request === loadRequest) loading.value = false
  }
}

function selectView(value: View, plan: ScheduledSendPlan | null = null) {
  view.value = value
  historyPlan.value = plan
  offset.value = 0
  hasMore.value = false
  executions.value = []
  void load()
}
function move(delta: number) {
  offset.value += delta
  void load()
}
function openForm(plan: ScheduledSendPlan | null) {
  editing.value = plan
  formOpen.value = true
}
function onSaved() {
  toast.success(editing.value ? t('wecom.scheduled.saved') : t('wecom.scheduled.savedNew'))
  formOpen.value = false
  offset.value = 0
  void load()
}

function askDelete(plan: ScheduledSendPlan) {
  deleteError.value = ''
  deleting.value = plan
}

async function changeState(plan: ScheduledSendPlan, action: 'enable' | 'pause') {
  if (updating.value) return
  updating.value = plan.task_id
  error.value = ''
  try {
    const data = await setScheduledSendState(plan.task_id, action)
    plans.value = plans.value.map(item => item.task_id === plan.task_id ? data.plan : item)
    toast.success(action === 'enable' ? t('wecom.scheduled.enabled') : t('wecom.scheduled.pausedToast'))
  } catch (e) {
    error.value = message(e)
  } finally {
    updating.value = ''
  }
}

async function confirmDelete() {
  if (updating.value || !deleting.value) return
  updating.value = deleting.value.task_id
  deleteError.value = ''
  try {
    await deleteScheduledSend(updating.value)
    deleting.value = null
    toast.success(t('wecom.scheduled.deleted'))
    if (plans.value.length === 1) offset.value = Math.max(0, offset.value - 20)
    await load()
  } catch (e) {
    deleteError.value = message(e)
  } finally {
    updating.value = ''
  }
}

async function copyDiagnostic(value: string) {
  try {
    await navigator.clipboard.writeText(value)
    toast.success(t('wecom.scheduled.diagCopied'))
  } catch {
    toast.error(t('wecom.scheduled.diagCopyFailed'))
  }
}

onMounted(load)
watch(() => route.params.tenant_id, () => {
  formOpen.value = false
  deleting.value = null
  plans.value = []
  selectView('plans')
})
</script>
