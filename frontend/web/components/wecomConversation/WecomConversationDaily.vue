<template>
  <div :class="embedded ? 'h-full' : 'h-screen'" class="flex flex-col bg-canvas">
    <AppHeader :title="$t('wecom.daily.title')" :is-logged-in="effectiveIsLoggedIn" :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar" @logout="tenantLogout">
      <template #menu-items="{ closeMenu }">
        <button class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="goCenter(); closeMenu()">{{ $t('wecom.common.conversations') }}</button>
        <button class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="reload(); closeMenu()">{{ $t('wecom.common.refresh') }}</button>
      </template>
    </AppHeader>

    <main class="flex-1 overflow-y-auto p-4 md:p-6">
      <div class="max-w-6xl mx-auto space-y-4">
        <div>
          <p class="text-xs text-muted mb-1">{{ $t('wecom.daily.breadcrumb') }}</p>
          <h1 class="text-xl font-semibold text-default m-0">{{ $t('wecom.daily.title') }}</h1>
        </div>
        <div class="bg-surface border border-default rounded-xl overflow-hidden">
          <div class="px-4 py-3 border-b border-default flex items-center gap-2 flex-wrap">
            <span class="text-xs font-medium text-muted mr-2">{{ $t('wecom.daily.summaryDate') }}</span>
            <BaseButton :intent="dateMode === 'today' ? 'primary' : 'secondary'" @click="chooseDate(today)">{{ $t('wecom.daily.today') }}</BaseButton>
            <BaseButton :intent="dateMode === 'yesterday' ? 'primary' : 'secondary'" @click="chooseDate(yesterday)">{{ $t('wecom.daily.yesterday') }}</BaseButton>
            <label class="text-xs text-muted flex items-center gap-2">
              {{ $t('wecom.daily.pickDate') }}
              <BaseInput v-model="dateInput" type="date" :max="today" class="w-40" :aria-label="$t('wecom.daily.pickDateLabel')" @change="chooseDate(dateInput)" />
            </label>
          </div>

          <div class="px-4 py-4 border-b border-default flex items-center gap-3 flex-wrap">
            <div class="flex-1 min-w-48">
              <h2 class="text-base font-semibold text-default m-0">{{ dateTitle }}</h2>
              <p class="text-xs text-muted m-0 mt-1">{{ latestExecution ? $t('wecom.daily.executionLine', { prefix: linkedTaskId ? $t('wecom.daily.linkedLastExecution') : $t('wecom.daily.lastExecution'), status: executionStatus(latestExecution.status), time: formatTime(latestExecution.accepted_at) }) : $t('wecom.daily.noExecution') }}</p>
            </div>
            <BaseButton v-if="isToday" intent="secondary" :disabled="!planLoaded || !conversationsLoaded" @click="openSchedule">{{ $t('wecom.daily.scheduleConfig') }}</BaseButton>
            <BaseButton v-if="isToday" data-testid="generate-daily" :disabled="!canGenerate" @click="generate">
              {{ generating ? $t('wecom.daily.generating') : $t('wecom.daily.updateSummary') }}
            </BaseButton>
          </div>

          <p v-if="pageError" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ pageError }}</p>
          <p v-if="scheduleError && !scheduleOpen" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ $t('wecom.daily.scheduleReadFailed', { error: scheduleError }) }}</p>
          <p v-if="planFeedback" role="status" class="mx-4 mt-3 text-sm text-muted">{{ planFeedback }}</p>
          <p v-if="!conversationsLoaded || loadingReports" class="mx-4 mt-3 text-sm text-muted">{{ $t('wecom.daily.loadingSessionsReports') }}</p>
          <p v-if="isToday && conversationsLoaded && conversations.length && !selectedIds.size" class="mx-4 mt-3 text-xs text-warning-700">{{ $t('wecom.daily.selectAtLeastOne') }}</p>
          <p v-if="generateError" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ generateError }}</p>

          <section class="px-4 py-5 border-b border-default" :aria-label="$t('wecom.daily.thisSummarySessions')">
            <div class="flex items-center justify-between gap-3 mb-3">
              <h3 class="text-base font-semibold text-default m-0">{{ $t('wecom.daily.thisSummarySessions') }}</h3>
              <BaseButton v-if="isToday" intent="secondary" @click="openAdd">＋ {{ $t('wecom.daily.addSession') }}</BaseButton>
            </div>
            <div v-if="conversationsLoaded && !conversations.length" class="text-sm text-muted py-3">
              {{ $t('wecom.daily.emptySessions') }}
            </div>
            <div v-else class="flex flex-wrap gap-2">
              <label v-if="isToday && conversationsLoaded" class="inline-flex items-center gap-2 rounded-lg border border-default px-3 py-2 text-xs text-default cursor-pointer">
                <input type="checkbox" :checked="allSelected" @change="toggleAll" />{{ $t('wecom.daily.allSessions', { count: selectableConversations.length }) }}
              </label>
              <label v-for="conversation in conversations" :key="conversation.id"
                class="inline-flex items-center gap-2 rounded-lg border border-default px-3 py-2 text-xs text-default"
                :class="isToday ? 'cursor-pointer' : ''">
                <input v-if="isToday && selectable(conversation)" type="checkbox" :checked="selectedIds.has(conversation.id)" @change="toggleConversation(conversation.id)" />
                {{ conversationName(conversation.id, conversation.name) }}
                <span v-if="adminSeesAll && !selectable(conversation)" class="text-muted" data-testid="conversation-owner">{{ ownerText(conversation, admin, t) }}</span>
              </label>
            </div>
          </section>

          <section class="px-4 py-5" :aria-label="$t('wecom.daily.summaryContent')">
            <div class="flex items-center justify-between gap-3 mb-3">
              <h3 class="text-lg font-semibold text-default m-0">{{ $t('wecom.daily.summaryContent') }}</h3>
              <BaseButton intent="ghost" @click="toggleExecutions">{{ showExecutions ? $t('wecom.daily.collapseExecutions') : $t('wecom.daily.viewExecutions') }}</BaseButton>
            </div>
            <div v-if="conversationsLoaded && !conversations.length" class="text-sm text-muted py-6 text-center">{{ $t('wecom.daily.emptyContent') }}</div>
            <div v-else class="space-y-3">
              <article v-for="entry in reports" :key="entry.conversation_id" class="rounded-xl border border-default overflow-hidden bg-surface">
                <header class="px-5 py-4 bg-gray-50 border-b border-default flex items-start justify-between gap-3">
                  <div class="min-w-0">
                    <div class="flex items-center gap-2 flex-wrap">
                      <h4 class="text-xl font-semibold text-default m-0 break-words">{{ conversationName(entry.conversation_id, entry.name) }}</h4>
                      <span v-if="adminSeesAll && !selectable(entry)" class="text-xs text-muted" data-testid="report-owner">{{ ownerText(entry, admin, t) }}</span>
                    </div>
                    <p class="text-xs text-muted m-0 mt-1">{{ coverageText(entry) }}</p>
                  </div>
                  <BaseBadge class="shrink-0 whitespace-nowrap" :intent="badgeIntent(targetFor(entry.conversation_id)?.status, !!entry.summary)">{{ targetLabel(targetFor(entry.conversation_id)?.status, !!entry.summary) }}</BaseBadge>
                </header>
                <div v-if="isUnsuccessfulTarget(targetFor(entry.conversation_id)?.status)"
                  class="mx-5 mt-4 rounded-lg border border-warning-200 bg-warning-50 px-4 py-3 text-sm text-warning-700">
                  <p class="m-0">{{ $t('wecom.daily.unsuccessfulPrefix') }}{{ targetReason(targetFor(entry.conversation_id), displayExecution).label }}
                    <span v-if="targetReason(targetFor(entry.conversation_id), displayExecution).code"> · {{ $t('wecom.daily.errorCode', { code: targetReason(targetFor(entry.conversation_id), displayExecution).code }) }}</span>
                    <span v-if="entry.summary && entry.source_runner_id !== displayExecution?.runner_id">{{ $t('wecom.daily.prevSavedReport') }}</span>
                  </p>
                  <details class="mt-1 text-xs text-muted"><summary class="cursor-pointer">{{ $t('wecom.daily.diagSummary') }}</summary>
                    <p class="m-0 mt-1 break-all">{{ $t('wecom.daily.diagLine', { phase: targetFor(entry.conversation_id)?.phase, time: formatTime(targetFor(entry.conversation_id)?.finished_at || targetFor(entry.conversation_id)?.started_at), runner: displayExecution?.runner_id }) }}</p>
                  </details>
                </div>
                <p v-if="!entry.summary" class="text-sm text-muted m-0 px-5 py-6">{{ $t('wecom.daily.noSavedReport') }}</p>
                <div v-else class="px-5 py-5 md:px-7 text-default">
                  <section class="md:grid md:grid-cols-[7rem_minmax(0,1fr)] gap-5 pb-5">
                    <h5 class="text-sm font-semibold text-default m-0 mb-2 md:mb-0">{{ $t('wecom.daily.overview') }}</h5>
                    <ol v-if="Array.isArray(entry.summary.overview)" class="m-0 pl-6 list-decimal space-y-2 text-[15px] leading-7">
                      <li v-for="(item, index) in entry.summary.overview" :key="index">{{ item }}</li>
                    </ol>
                    <p v-else class="text-[15px] leading-7 whitespace-pre-wrap m-0">{{ entry.summary.overview || '—' }}</p>
                  </section>
                  <section v-for="section in summarySections(entry.summary)" :key="section.key"
                    class="md:grid md:grid-cols-[7rem_minmax(0,1fr)] gap-5 border-t border-default py-5 last:pb-0">
                    <h5 class="text-sm font-semibold text-default m-0 mb-2 md:mb-0">{{ section.title }}</h5>
                    <component :is="section.key === 'pending_human' ? 'ol' : 'ul'" class="m-0 space-y-2"
                      :class="section.key === 'pending_human' ? 'pl-6 list-decimal' : 'pl-5'">
                      <li v-for="(item, index) in section.items" :key="index" class="text-[15px] leading-7"
                        :class="section.key === 'anomalies' ? 'list-none -ml-5 pl-3 border-l-[3px] border-warning-500' : ''">
                        <template v-if="item.topic">{{ item.topic }}<template v-if="item.count"> ×{{ item.count }}</template>：</template>{{ item.detail }}
                        <span v-if="item.evidence?.length" class="text-xs text-muted ml-2">{{ $t('wecom.daily.evidence') }}
                          <button v-for="msgId in evidenceIds(item)" :key="msgId" class="underline hover:text-primary-700 mr-1"
                            :title="$t('wecom.daily.locateMessage', { id: msgId })" @click="jumpToMessage(entry.conversation_id, msgId)">{{ msgId }}</button>
                        </span>
                      </li>
                    </component>
                  </section>
                  <p v-if="entry.summary.notes" class="text-xs text-muted m-0 pt-5">{{ $t('wecom.daily.notes', { notes: entry.summary.notes }) }}</p>
                  <details v-if="entry.source_runner_id" class="text-xs text-muted mt-4"><summary class="cursor-pointer">{{ $t('wecom.daily.reportInfo') }}</summary>
                    <p class="m-0 mt-1 break-all">{{ $t('wecom.daily.reportInfoLine', { runner: entry.source_runner_id, time: formatTime(entry.generated_at) }) }}</p>
                  </details>
                </div>
              </article>
            </div>
          </section>
        </div>

        <section v-if="showExecutions" class="bg-surface border border-default rounded-xl p-4" :aria-label="$t('wecom.daily.executionsTitle')">
          <h3 class="text-sm font-semibold text-default mt-0">{{ $t('wecom.daily.executionsTitle') }}</h3>
          <p v-if="executionError" role="alert" class="text-sm text-danger-700">{{ executionError }}</p>
          <p v-if="loadingExecutions" class="text-sm text-muted">{{ $t('wecom.daily.loadingExecutions') }}</p>
          <p v-if="!loadingExecutions && !executions.length" class="text-sm text-muted">{{ $t('wecom.daily.noExecutions') }}</p>
          <div v-for="execution in executions" :key="execution.runner_id" class="border-t border-default py-3 text-sm">
            <div class="flex items-center justify-between gap-2 flex-wrap">
              <div><strong>{{ executionStatus(execution.status) }}</strong> · {{ formatTime(execution.accepted_at) }} · {{ $t('wecom.daily.sessionCount', { count: execution.target_count }) }}
                <span class="text-xs text-muted">{{ execution.trigger === 'manual' ? $t('wecom.daily.manual') : $t('wecom.daily.scheduled') }}</span></div>
              <BaseButton intent="ghost" @click="openExecution(execution.runner_id)">{{ $t('wecom.daily.viewDetail') }}</BaseButton>
            </div>
            <div v-if="expandedRunnerId === execution.runner_id" class="mt-2 text-xs text-muted space-y-2">
              <p v-if="detailError" role="alert" class="text-danger-700">{{ detailError }}</p>
              <p v-else-if="!executionDetail">{{ $t('wecom.daily.loadingDetail') }}</p>
              <div v-for="target in executionDetail?.targets || []" :key="target.conversation_id" class="flex items-start justify-between gap-2 border-t border-default pt-2">
                <span>{{ conversationName(target.conversation_id, target.name) }} · {{ targetLabel(target.status, false) }} · {{ targetReason(target, executionDetail).label }}
                  <template v-if="targetReason(target, executionDetail).code"> · {{ $t('wecom.daily.errorCode', { code: targetReason(target, executionDetail).code }) }}</template>
                  {{ $t('wecom.daily.phasePrefix') }} {{ target.phase }}</span>
                <BaseButton intent="ghost" @click="copyDiagnostic(target.diagnostic)">{{ $t('wecom.daily.copyDiagnostic') }}</BaseButton>
              </div>
            </div>
          </div>
          <BaseButton v-if="executionCursor" intent="secondary" :disabled="loadingExecutions" @click="loadExecutions(true)">{{ $t('wecom.common.loadMore') }}</BaseButton>
        </section>
      </div>
    </main>

    <BaseModal v-model="addOpen" :title="$t('wecom.daily.addModal.title')" size="lg" accessible :show-fullscreen="false">
      <div class="space-y-3">
        <p class="text-xs text-muted m-0">{{ directoryIdentity || $t('wecom.common.connectingDevice') }}</p>
        <div class="flex gap-2"><BaseInput v-model="directoryQuery" :placeholder="$t('wecom.common.searchSessionName')" maxlength="100" :aria-label="$t('wecom.common.searchSessionName')" @keyup.enter="searchDirectory" />
          <BaseButton intent="secondary" @click="searchDirectory">{{ $t('wecom.common.search') }}</BaseButton></div>
        <p v-if="directoryError" role="alert" class="text-sm text-danger-700">{{ directoryError }}</p>
        <p v-if="loadingDirectory" class="text-sm text-muted">{{ $t('wecom.common.readingDirectory') }}</p>
        <div class="max-h-72 overflow-y-auto rounded-lg border border-default divide-y divide-default">
          <div v-for="item in directoryItems" :key="item.session" class="px-3 py-2 text-sm flex items-start gap-2">
            <input type="checkbox" class="mt-1" :checked="directorySelected.has(item.session)" :disabled="item.added"
              :aria-label="$t('wecom.common.selectSession', { name: item.name || shortSession(item.session) })" @change="toggleDirectory(item.session)" />
            <div class="flex-1 min-w-0"><div class="flex items-center gap-2"><span class="truncate text-default">{{ item.name || $t('wecom.common.unnamedSession') }}</span>
              <span class="text-xs text-muted">{{ item.added ? $t('wecom.common.added') : kindLabel(item.kind) }}</span></div>
              <span class="text-xs text-muted">{{ shortSession(item.session) }}<template v-if="item.kind !== 'group'"> · {{ item.peer_platform }}</template></span>
              <BaseButton v-if="item.same_name && !item.added" intent="ghost" @click="preview(item.session)">{{ $t('wecom.daily.addModal.viewRecent') }}</BaseButton>
              <p v-if="previews[item.session]" class="text-xs text-muted m-0 whitespace-pre-wrap">{{ previews[item.session] }}</p>
            </div>
          </div>
          <p v-if="!loadingDirectory && !directoryItems.length" class="text-sm text-muted px-3 py-5 m-0">{{ $t('wecom.daily.addModal.emptyDir') }}</p>
        </div>
        <BaseButton v-if="directoryCursor" intent="secondary" :disabled="loadingDirectory" @click="loadDirectory(true)">{{ $t('wecom.common.loadMore') }}</BaseButton>
      </div>
      <template #footer>
        <div class="flex items-center justify-between gap-2 w-full"><span class="text-xs text-muted">{{ $t('wecom.common.selectedCount', { count: directorySelected.size }) }}</span>
          <div class="flex gap-2"><BaseButton intent="secondary" @click="addOpen = false">{{ $t('common.button.cancel') }}</BaseButton>
            <BaseButton :disabled="!directorySelected.size || adding" @click="confirmAdd">{{ adding ? $t('wecom.daily.addModal.adding') : $t('wecom.daily.addSession') }}</BaseButton></div></div>
      </template>
    </BaseModal>

    <BaseModal v-model="scheduleOpen" :title="$t('wecom.daily.scheduleConfig')" accessible :show-fullscreen="false" :close-on-overlay="true"
      class="!items-stretch !justify-end" content-class="!max-w-md !max-h-screen !h-full !rounded-none">
          <div class="space-y-5 text-sm">
            <p class="text-xs text-muted m-0">{{ $t('wecom.daily.schedule.configHint') }}</p>
            <p v-if="scheduleError" role="alert" class="text-danger-700">{{ scheduleError }}</p>
            <p v-if="planLoading || !conversationsLoaded" class="text-muted">{{ $t('wecom.daily.schedule.reading') }}</p>
            <template v-else>
              <div v-if="plan" class="flex items-center justify-between"><span>{{ $t('wecom.daily.schedule.autoSummary', { status: plan.status === 'active' ? $t('wecom.daily.schedule.on') : $t('wecom.daily.schedule.off') }) }}</span>
                <BaseButton intent="secondary" :disabled="planBusy" @click="togglePlan">{{ plan.status === 'active' ? $t('wecom.daily.schedule.pause') : $t('wecom.daily.schedule.resume') }}</BaseButton></div>
              <div><label class="block text-xs font-medium text-muted mb-1">{{ $t('wecom.daily.schedule.targetDay') }}</label>
                <BaseSelect v-model="planDay"><option value="yesterday">{{ $t('wecom.daily.schedule.day.yesterday') }}</option><option value="today">{{ $t('wecom.daily.schedule.day.today') }}</option></BaseSelect></div>
              <div v-if="planDay === 'yesterday'"><label class="block text-xs font-medium text-muted mb-1">{{ $t('wecom.daily.schedule.execTime') }}</label>
                <BaseInput v-model="planTime" type="time" :aria-label="$t('wecom.daily.schedule.execTime')" /></div>
              <div v-else><label class="block text-xs font-medium text-muted mb-1">{{ $t('wecom.daily.schedule.intervalHours') }}</label>
                <BaseSelect v-model="planInterval"><option v-for="hour in 24" :key="hour" :value="String(hour)">{{ $t('wecom.daily.schedule.hoursUnit', { n: hour }) }}</option></BaseSelect></div>
              <div class="border-t border-default pt-4"><p class="font-medium text-default mt-0 mb-2">{{ $t('wecom.daily.schedule.scopeTitle') }}</p>
                <label class="flex gap-2 mb-2"><input v-model="planScope" type="radio" value="all" />{{ $t('wecom.daily.schedule.scopeAll') }}</label>
                <label class="flex gap-2 mb-2"><input v-model="planScope" type="radio" value="selected" />{{ $t('wecom.daily.schedule.scopeSelected') }}</label>
                <div v-if="planScope === 'selected'" class="max-h-52 overflow-y-auto border border-default rounded-lg p-2 space-y-2">
                  <label v-for="item in selectableConversations" :key="item.id" class="flex gap-2 text-xs"><input type="checkbox" :checked="planSelected.has(item.id)" @change="togglePlanConversation(item.id)" />{{ conversationName(item.id, item.name) }}</label>
                  <p v-if="!selectableConversations.length" class="text-xs text-muted m-0">{{ $t('wecom.daily.schedule.addFirst') }}</p>
                </div>
              </div>
              <p class="text-xs text-muted">{{ $t('wecom.daily.schedule.nextDue', { text: plan?.status === 'paused' ? $t('wecom.daily.schedule.nextDueRecalc') : plan?.next_due_at ? formatDue(plan.next_due_at) : $t('wecom.daily.schedule.nextDueAfterSave') }) }}</p>
            </template>
          </div>
      <template #footer><BaseButton intent="secondary" @click="scheduleOpen = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="planBusy || planLoading || !conversationsLoaded" @click="savePlan">{{ planBusy ? $t('wecom.daily.schedule.saving') : $t('wecom.daily.schedule.save') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
// 企业微信Agent 工作区内嵌模式（WecomAgentHub Tab）：根容器 h-full
defineProps<{ embedded?: boolean }>()

import { computed, inject, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { canSeeAllTenant, isOwnRow, ownerText } from '@/components/wecomConversation/ownerLabel'
import { useTenantAuth } from '@/composables/useTenantAuth'
import {
  addConversations, dailyReports, generateDailyReport, getDailyExecution, getDailyPlan,
  listDailyExecutions, listDirectory, pauseDailyPlan, previewDirectory,
  resumeDailyPlan, saveDailyPlan, type DailyExecution, type DailyExecutionTarget,
  type DailyPlan, type DailyReportEntry, type DirectoryConversation, type SummaryItem,
} from '@/api/wecomConversation'

const route = useRoute()
const router = useRouter()
const { admin, isLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar')
const effectiveIsLoggedIn = computed(() => isLoggedIn.value)
const effectiveUser = computed(() => admin.value ? { user_id: admin.value.user_id, username: admin.value.username, phone: admin.value.phone } : null)
function handleToggleSidebar() { toggleSidebarFn?.() }
function goCenter() { router.push({ name: 'tenant-wecom-conversations' }) }

const { t, locale } = useI18n()

// 管理员全租户只读视图：会话标签/报告标注属主；勾选与定时配置仍限本人会话
const adminSeesAll = computed(() => canSeeAllTenant(admin.value))
function selectable(item: { user_id?: string | null }): boolean {
  return !adminSeesAll.value || isOwnRow(item, admin.value)
}
const selectableConversations = computed(() => conversations.value.filter(item => selectable(item)))

function shanghaiDate(offset = 0): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' })
    .format(new Date(Date.now() + offset * 86400000))
}
const today = ref(shanghaiDate())
const yesterday = ref(shanghaiDate(-1))
const initialDate = typeof route.query.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.date)
  && route.query.date <= today.value ? route.query.date : today.value
const businessDate = ref(initialDate)
const dateInput = ref(initialDate)
const linkedTaskId = ref(typeof route.query.task_id === 'string' ? route.query.task_id : '')
const dateMode = computed(() => businessDate.value === today.value ? 'today' : businessDate.value === yesterday.value ? 'yesterday' : 'other')
const isToday = computed(() => dateMode.value === 'today')
const dateTitle = computed(() => t('wecom.daily.dateTitle', { date: businessDate.value, day: isToday.value ? t('wecom.daily.todayTitle') : dateMode.value === 'yesterday' ? t('wecom.daily.yesterdayTitle') : t('wecom.daily.pickedTitle') }))

const conversations = ref<{ id: number; name: string | null; user_id?: string; owner_name?: string | null; daily_plan_task_id: string | null }[]>([])
const conversationsLoaded = ref(false)
const directoryNames = ref(new Map<number, string>())
let directoryNamesSeq = 0
let directoryNamesRequest = Promise.resolve()
let directoryNamesActive = true
let refreshNamesPending = false

function conversationName(id: number, savedName: string | null) {
  return directoryNames.value.get(id) || savedName || t('wecom.common.sessionHash', { id })
}

function refreshDirectoryNames() {
  const seq = ++directoryNamesSeq
  const tenant = route.params.tenant_id
  const remaining = new Set(conversations.value.map(item => item.id))
  const isCurrent = () => seq === directoryNamesSeq && tenant === route.params.tenant_id
  directoryNames.value = new Map()
  if (!remaining.size) return

  // Wait for an older request to finish before dispatching another request to the device.
  directoryNamesRequest = directoryNamesRequest.then(async () => {
    const seenCursors = new Set<string>()
    let source: string | undefined
    let cursor: string | undefined
    try {
      while (isCurrent() && remaining.size) {
        const page = await listDirectory({ cursor, limit: 30 })
        if (!isCurrent()) return
        const pageSource = JSON.stringify([page.device_id, page.self_user_id, page.source_generation])
        if (source !== undefined && source !== pageSource) {
          directoryNames.value = new Map()
          return
        }
        source = pageSource
        for (const item of page.conversations) {
          if (item.conversation_id !== undefined && remaining.delete(item.conversation_id) && item.name?.trim()) {
            directoryNames.value.set(item.conversation_id, item.name)
          }
        }
        cursor = page.next_cursor || undefined
        if (!cursor || seenCursors.has(cursor)) return
        seenCursors.add(cursor)
      }
    } catch (error) {
      if (isCurrent() && error instanceof Error && 'code' in error
          && (error.code === 'CURSOR_UNSUPPORTED' || error.code === 'IDENTITY_UNCONFIRMED')) {
        directoryNames.value = new Map()
      }
      // The live directory is optional; retain any names already matched and use saved names for the rest.
    }
  })
}

const selectedIds = ref(new Set<number>())
const reports = ref<DailyReportEntry[]>([])
const loadingReports = ref(false)
const reportError = ref('')
const pageError = computed(() => reportError.value)
const generateError = ref('')
const generating = ref(false)
const latestExecution = ref<DailyExecution | null>(null)
const activeExecution = ref<DailyExecution | null>(null)
const activeRunnerId = ref<string | null>(null)
const displayExecution = computed(() => activeExecution.value || latestExecution.value)
// 全选只覆盖本人会话（管理员视图下他人会话不可选）
const allSelected = computed(() => selectableConversations.value.length > 0
  && selectableConversations.value.every(item => selectedIds.value.has(item.id)))
const canGenerate = computed(() => isToday.value && conversationsLoaded.value && !loadingReports.value
  && !pageError.value && selectedIds.value.size > 0 && !generating.value)
let reportSeq = 0
let pollTimer: ReturnType<typeof setInterval> | null = null
let dateTimer: ReturnType<typeof setInterval> | null = null
let dateSelectionSeq = 0

function chooseDate(date: string, taskId = '') {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date > today.value) return
  dateSelectionSeq++
  businessDate.value = date
  dateInput.value = date
  linkedTaskId.value = taskId
  reports.value = []
  latestExecution.value = null
  activeRunnerId.value = null
  activeExecution.value = null
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = null
  void reloadReports(true)
  if (showExecutions.value) loadExecutions(false)
}
watch(() => [route.query.date, route.query.task_id], ([date, taskId]) => {
  if (typeof date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(date) || date > today.value) {
    if (businessDate.value !== today.value || linkedTaskId.value) chooseDate(today.value)
    return
  }
  const linked = typeof taskId === 'string' ? taskId : ''
  if (date !== businessDate.value || linked !== linkedTaskId.value) chooseDate(date, linked)
})
function toggleConversation(id: number) {
  const next = new Set(selectedIds.value)
  if (next.has(id)) next.delete(id); else next.add(id)
  selectedIds.value = next
}
function toggleAll() { selectedIds.value = allSelected.value ? new Set() : new Set(selectableConversations.value.map(item => item.id)) }

async function reloadReports(refreshNames = false) {
  if (refreshNames && directoryNamesActive) {
    directoryNamesSeq++
    refreshNamesPending = true
  }
  const seq = ++reportSeq
  const date = businessDate.value
  loadingReports.value = true
  reportError.value = ''
  try {
    const rows: DailyReportEntry[] = []
    let cursor: number | undefined
    let generation: DailyExecution | null = null
    while (true) {
      const page = await dailyReports(date, { cursor, limit: 200, taskId: linkedTaskId.value || undefined })
      if (seq !== reportSeq || businessDate.value !== date) return
      rows.push(...page.reports)
      if (cursor === undefined) generation = page.last_generation
      if (!page.has_more) break
      if (page.next_cursor == null || page.next_cursor === cursor) throw new Error(t('wecom.daily.cursorInvalid'))
      cursor = page.next_cursor
    }
    const oldIds = new Set(conversations.value.map(item => item.id))
    const previouslyLoaded = conversationsLoaded.value
    conversations.value = rows.map(item => ({ id: item.conversation_id, name: item.name,
      user_id: item.user_id, owner_name: item.owner_name, daily_plan_task_id: item.daily_plan_task_id }))
    selectedIds.value = new Set(rows.filter(item => (!previouslyLoaded || !oldIds.has(item.conversation_id)
      || selectedIds.value.has(item.conversation_id)) && selectable(item)).map(item => item.conversation_id))
    conversationsLoaded.value = true
    reports.value = rows
    latestExecution.value = generation
    if (refreshNamesPending) {
      refreshNamesPending = false
      refreshDirectoryNames()
    }
    if (isToday.value && generation && !['completed', 'failed', 'cancelled'].includes(generation.status) && !activeRunnerId.value) {
      activeRunnerId.value = generation.runner_id
      activeExecution.value = generation
      startActivePolling(generation.runner_id)
    }
  } catch (error) {
    if (seq === reportSeq && businessDate.value === date) reportError.value = errorText(error)
  } finally {
    if (seq === reportSeq) loadingReports.value = false
  }
}
function reload() { void reloadReports(true); void loadPlan() }
watch(() => route.params.tenant_id, tenant => {
  directoryNamesSeq++
  directoryNames.value = new Map()
  if (tenant && directoryNamesActive) reload()
})

function startActivePolling(runnerId: string) {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = setInterval(() => { void refreshActiveRunner(runnerId) }, 5000)
}

async function generate() {
  if (!canGenerate.value) return
  const submittedDate = businessDate.value
  const selectionSeq = dateSelectionSeq
  generating.value = true
  generateError.value = ''
  try {
    const submitted = await generateDailyReport({ conversation_ids: [...selectedIds.value],
      client_request_id: `wecom-daily-${Date.now()}-${Math.random().toString(36).slice(2)}` })
    if (selectionSeq !== dateSelectionSeq || businessDate.value !== submittedDate || !isToday.value) return
    if (!submitted.runner_id) throw new Error(t('wecom.daily.noRunnerId'))
    activeRunnerId.value = submitted.runner_id
    activeExecution.value = null
    if (await refreshActiveRunner(submitted.runner_id)) return
    if (selectionSeq !== dateSelectionSeq || businessDate.value !== submittedDate || !isToday.value) return
    startActivePolling(submitted.runner_id)
  } catch (error) { if (selectionSeq === dateSelectionSeq && businessDate.value === submittedDate && isToday.value) generateError.value = errorText(error) }
  finally { generating.value = false }
}
async function refreshActiveRunner(runnerId: string): Promise<boolean> {
  try {
    const value = await getDailyExecution(runnerId)
    if (activeRunnerId.value !== runnerId || !isToday.value) return false
    activeExecution.value = value.execution
    if (['completed', 'failed', 'cancelled'].includes(value.execution.status)) {
      if (pollTimer) clearInterval(pollTimer)
      pollTimer = null
      await reloadReports()
      if (showExecutions.value) await loadExecutions(false)
      if (activeRunnerId.value !== runnerId || !isToday.value) return true
      activeRunnerId.value = null
      activeExecution.value = null
      const next = latestExecution.value
      if (isToday.value && next && next.runner_id !== runnerId && !['completed', 'failed', 'cancelled'].includes(next.status)) {
        activeRunnerId.value = next.runner_id
        activeExecution.value = next
        startActivePolling(next.runner_id)
      }
      return true
    } else {
      await reloadReports()
      return false
    }
  } catch (error) { if (activeRunnerId.value === runnerId) generateError.value = errorText(error); return false }
}

function targetFor(id: number): DailyExecutionTarget | undefined { return displayExecution.value?.targets?.find(item => item.conversation_id === id) }
function targetReason(target?: DailyExecutionTarget, execution?: DailyExecution | null): { label: string; code: string | null } {
  const inheritGlobal = target?.status === 'not_executed'
    || (target?.status === 'interrupted' && execution?.status === 'failed' && !target.error_code)
  const rawCode = target?.error_code || (inheritGlobal ? execution?.error_code : null)
  const code = rawCode && /^[A-Za-z][A-Za-z0-9_]{0,127}$/.test(rawCode) ? rawCode : null
  if (target?.reason_label) return { label: target.reason_label, code }
  if (target?.status === 'completed' || target?.status === 'completed_reconciled') return { label: t('wecom.daily.reason.completed'), code }
  if (target?.status === 'running') return { label: t('wecom.daily.reason.running'), code }
  if (target?.status === 'not_started') return { label: t('wecom.daily.reason.not_started'), code }
  if (target?.status === 'interrupted' && execution?.status === 'cancelled')
    return { label: t('wecom.daily.reason.cancelledInterrupted'), code }
  if (target?.status === 'not_executed' && execution?.status === 'cancelled')
    return { label: t('wecom.daily.reason.cancelledNotExecuted'), code }
  if (target?.status === 'superseded') return { label: t('wecom.daily.reason.superseded'), code }
  if (target?.status === 'result_unverified') return { label: t('wecom.daily.reason.resultUnverified'), code }
  const known: Record<string, string> = {
    WECOM_DAY_MODE_UNAVAILABLE: t('wecom.daily.errorCodes.WECOM_DAY_MODE_UNAVAILABLE'),
    WECOM_DAY_READ_INCOMPLETE: t('wecom.daily.errorCodes.WECOM_DAY_READ_INCOMPLETE'),
    WECOM_DAY_SNAPSHOT_MISSING: t('wecom.daily.errorCodes.WECOM_DAY_SNAPSHOT_MISSING'),
    WECOM_DAY_READ_FAILED: t('wecom.daily.errorCodes.WECOM_DAY_READ_FAILED'),
    WECOM_SUMMARY_INVALID: t('wecom.daily.errorCodes.WECOM_SUMMARY_INVALID'),
    WECOM_SUMMARY_TRUNCATED: t('wecom.daily.errorCodes.WECOM_SUMMARY_TRUNCATED'),
    WECOM_SUMMARY_INPUT_OVERSIZE: t('wecom.daily.errorCodes.WECOM_SUMMARY_INPUT_OVERSIZE'),
    DEVICE_UNAVAILABLE: t('wecom.daily.errorCodes.DEVICE_UNAVAILABLE'),
    DEVICE_MISMATCH: t('wecom.daily.errorCodes.DEVICE_MISMATCH'),
    WECOM_TASK_DEVICE_CHANGED: t('wecom.daily.errorCodes.WECOM_TASK_DEVICE_CHANGED'),
    LOCAL_DEVICE_OFFLINE: t('wecom.daily.errorCodes.LOCAL_DEVICE_OFFLINE'),
    LOCAL_DEVICE_UNSUPPORTED: t('wecom.daily.errorCodes.LOCAL_DEVICE_UNSUPPORTED'),
    WECOM_SOURCE_MISMATCH: t('wecom.daily.errorCodes.WECOM_SOURCE_MISMATCH'),
    PLAN_SOURCE_MISMATCH: t('wecom.daily.errorCodes.PLAN_SOURCE_MISMATCH'),
    IDENTITY_UNCONFIRMED: t('wecom.daily.errorCodes.IDENTITY_UNCONFIRMED'),
    NOT_LOGGED_IN: t('wecom.daily.errorCodes.NOT_LOGGED_IN'),
    WECOM_NOT_FOUND: t('wecom.daily.errorCodes.WECOM_NOT_FOUND'),
    CURSOR_UNSUPPORTED: t('wecom.daily.errorCodes.CURSOR_UNSUPPORTED'),
    SNAPSHOT_UNSTABLE: t('wecom.daily.errorCodes.SNAPSHOT_UNSTABLE'),
  }
  if (target?.status === 'interrupted') {
    const sourceCodes = ['WECOM_SOURCE_MISMATCH', 'PLAN_SOURCE_MISMATCH', 'IDENTITY_UNCONFIRMED',
      'DEVICE_UNAVAILABLE', 'DEVICE_MISMATCH', 'WECOM_TASK_DEVICE_CHANGED', 'LOCAL_DEVICE_OFFLINE',
      'LOCAL_DEVICE_UNSUPPORTED', 'NOT_LOGGED_IN', 'WECOM_NOT_FOUND', 'CURSOR_UNSUPPORTED',
      'SNAPSHOT_UNSTABLE']
    if (execution?.status === 'failed' && code && sourceCodes.includes(code))
      return { label: known[code], code }
    return { label: t('wecom.daily.reason.interruptedGeneric'), code }
  }
  if (code && known[code]) return { label: known[code], code }
  if (code?.startsWith('WECOM_DAY_')) return { label: t('wecom.daily.reason.dayReadIncomplete'), code }
  if (code?.startsWith('WECOM_SUMMARY_')) return { label: t('wecom.daily.reason.summaryFailed'), code }
  if (target?.status === 'not_executed') return { label: t('wecom.daily.reason.notExecutedEarlyEnd'), code }
  if (target?.status !== 'failed') return { label: t('wecom.daily.reason.notFinished'), code }
  const phases: Record<string, string> = {
    reading: t('wecom.daily.phases.reading'),
    dispatching: t('wecom.daily.phases.dispatching'),
    analyzing: t('wecom.daily.phases.analyzing'),
    saving: t('wecom.daily.phases.saving'),
  }
  return { label: phases[target?.phase || ''] || t('wecom.daily.reason.phaseFallback'), code }
}
function isUnsuccessfulTarget(status?: string): boolean {
  return ['failed', 'superseded', 'result_unverified', 'interrupted', 'not_executed'].includes(status || '')
}
function targetLabel(status?: string, hasReport = false): string {
  const keys: Record<string, string> = { not_started: 'wecom.daily.target.not_started', running: 'wecom.daily.target.running',
    completed: 'wecom.daily.target.completed', completed_reconciled: 'wecom.daily.target.completed_reconciled',
    failed: 'wecom.daily.target.failed', superseded: 'wecom.daily.target.superseded',
    result_unverified: 'wecom.daily.target.result_unverified', interrupted: 'wecom.daily.target.interrupted',
    not_executed: 'wecom.daily.target.not_executed' }
  if (status) { const key = keys[status]; return key ? t(key) : status }
  return hasReport ? t('wecom.daily.target.hasReport') : t('wecom.daily.target.noReport')
}
function badgeIntent(status?: string, hasReport = false): 'success' | 'warning' | 'neutral' {
  if (status === 'completed' || status === 'completed_reconciled' || (!status && hasReport)) return 'success'
  if (status === 'failed' || status === 'result_unverified' || status === 'interrupted') return 'warning'
  return 'neutral'
}
function executionStatus(status: string): string {
  const key = `wecom.daily.status.${status}`
  return t(key) !== key ? t(key) : status
}
function formatTime(value?: string | null): string { return value ? new Date(value).toLocaleString(locale.value) : '—' }
function formatClock(value?: string | null): string { return value ? new Date(value).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit', hour12: false }) : '—' }
function formatReportTime(value: string): string {
  const time = new Date(value)
  const localDate = `${time.getFullYear()}-${String(time.getMonth() + 1).padStart(2, '0')}-${String(time.getDate()).padStart(2, '0')}`
  return localDate === businessDate.value ? formatClock(value) : formatTime(value)
}
function formatDue(value: string): string { return `${value.replace('T', ' ').slice(0, 16)}${t('wecom.daily.schedule.nextDueSuffix')}` }
function coverageText(entry: DailyReportEntry): string {
  const coverage = (entry.coverage || {}) as { day_count?: number }
  const parts: string[] = []
  if (typeof coverage.day_count === 'number') parts.push(t('wecom.daily.dayMsgCount', { count: coverage.day_count }))
  if (entry.generated_at) parts.push(t('wecom.daily.generatedAt', { time: formatReportTime(entry.generated_at) }))
  if (entry.snapshot_at) parts.push(t('wecom.daily.readUntil', { time: formatReportTime(entry.snapshot_at) }))
  return parts.join(' · ')
}
function evidenceIds(item: SummaryItem) { return (item.evidence || []).slice(0, 8) }
function summarySections(summary: DailyReportEntry['summary']) {
  if (Array.isArray(summary?.anomalies)) return [
    { key: 'pending_human', title: t('wecom.daily.sections.pending_human'), items: summary?.pending_human || [] },
    { key: 'anomalies', title: t('wecom.daily.sections.anomalies'), items: summary.anomalies },
  ].filter(section => section.items.length)
  // 历史报告保留原字段，避免只读日期的既有内容在新版页面消失。
  return [
    { key: 'categories', title: t('wecom.daily.sections.categories'), items: summary?.categories || [] },
    { key: 'handled', title: t('wecom.daily.sections.handled'), items: summary?.handled || [] },
    { key: 'pending_human', title: t('wecom.daily.sections.pending_human_full'), items: summary?.pending_human || [] },
    { key: 'noteworthy', title: t('wecom.daily.sections.noteworthy'), items: summary?.noteworthy || [] },
  ].filter(section => section.items.length)
}
// 会话记录页按 conversation/msg 去重；带递增序号，用户手动切到别的会话后再点同一证据也能重新定位
let locateSeq = 0
function jumpToMessage(conversationId: number, msgId: number) {
  router.push({ name: 'tenant-wecom-conversations', query: { conversation: String(conversationId), msg: String(msgId), at: String(++locateSeq) } })
}
function errorText(error: unknown): string { return error instanceof Error ? error.message : String(error) }

const addOpen = ref(false)
const directoryQuery = ref('')
const appliedDirectoryQuery = ref('')
const directoryItems = ref<DirectoryConversation[]>([])
const directorySelected = ref(new Set<string>())
const directoryCursor = ref<string | null>(null)
const directoryIdentity = ref('')
const directorySource = ref('')
const directoryError = ref('')
const loadingDirectory = ref(false)
const adding = ref(false)
const previews = ref<Record<string, string>>({})
let directorySeq = 0
function openAdd() {
  addOpen.value = true
  directoryQuery.value = ''
  appliedDirectoryQuery.value = ''
  directorySelected.value = new Set()
  directoryItems.value = []
  directoryCursor.value = null
  directoryIdentity.value = ''
  directorySource.value = ''
  previews.value = {}
  void loadDirectory(false)
}
function searchDirectory() { void loadDirectory(false) }
async function loadDirectory(more: boolean) {
  if (more && !directoryCursor.value) return
  const seq = ++directorySeq
  const cursor = more ? directoryCursor.value || undefined : undefined
  if (!more) {
    appliedDirectoryQuery.value = directoryQuery.value.trim()
    directoryItems.value = []
    directoryCursor.value = null
    directorySelected.value = new Set()
  }
  loadingDirectory.value = true
  directoryError.value = ''
  try {
    const page = await listDirectory({ query: appliedDirectoryQuery.value, cursor, limit: 30 })
    if (seq !== directorySeq || !addOpen.value) return
    const source = `${page.device_id}|${page.self_user_id}|${page.source_generation}`
    if (more && directorySource.value !== source) {
      directorySelected.value = new Set()
      directoryItems.value = []
      directoryCursor.value = null
      throw new Error(t('wecom.common.deviceAccountChanged'))
    }
    directorySource.value = source
    directoryIdentity.value = t('wecom.common.currentDeviceAccount', { device: shortSession(page.device_id), account: page.self_user_id })
    directoryItems.value = more ? [...directoryItems.value, ...page.conversations] : page.conversations
    directoryCursor.value = page.next_cursor
  } catch (error) { if (seq === directorySeq) directoryError.value = errorText(error) }
  finally { if (seq === directorySeq) loadingDirectory.value = false }
}
function toggleDirectory(session: string) { const next = new Set(directorySelected.value); if (next.has(session)) next.delete(session); else next.add(session); directorySelected.value = next }
function shortSession(session: string): string { return session.length > 16 ? `${session.slice(0, 8)}…${session.slice(-6)}` : session }
function kindLabel(kind: string) { return kind === 'group' ? t('wecom.common.group') : kind === 'single' ? t('wecom.common.single') : kind }
async function preview(session: string) {
  try {
    const value = await previewDirectory(session)
    if (`${value.device_id}|${value.self_user_id}|${value.source_generation}` !== directorySource.value) {
      throw new Error(t('wecom.common.deviceAccountChanged'))
    }
    previews.value = { ...previews.value, [session]: value.messages.length
      ? value.messages.map(item => t('wecom.daily.previewLine', { sender: item.sender_name || t('wecom.daily.senderMember'), text: item.text || t('wecom.daily.nonTextMessage') })).join('\n') : t('wecom.daily.noMessagesPreview') }
  } catch (error) { directoryError.value = errorText(error) }
}
async function confirmAdd() {
  if (!directorySelected.value.size || adding.value) return
  adding.value = true
  directoryError.value = ''
  try {
    await addConversations([...directorySelected.value], { expected_device_id: directorySource.value.split('|')[0],
      expected_source_generation: directorySource.value.split('|')[2] })
    addOpen.value = false
    await reloadReports(true)
  } catch (error) { directoryError.value = errorText(error) }
  finally { adding.value = false }
}

const plan = ref<DailyPlan | null>(null)
const planLoading = ref(false)
const planLoaded = ref(false)
const planBusy = ref(false)
const planFeedback = ref('')
const scheduleOpen = ref(false)
const scheduleError = ref('')
const planDay = ref<'today' | 'yesterday'>('yesterday')
const planScope = ref<'all' | 'selected'>('all')
const planTime = ref('02:00')
const planInterval = ref('1')
const planSelected = ref(new Set<number>())
async function loadPlan(): Promise<boolean> {
  planLoading.value = true
  planLoaded.value = false
  scheduleError.value = ''
  try { plan.value = (await getDailyPlan()).plan; planLoaded.value = true; return true }
  catch (error) { scheduleError.value = errorText(error); return false }
  finally { planLoading.value = false }
}
function openSchedule(event: MouseEvent) {
  if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
  scheduleOpen.value = true
  scheduleError.value = ''
  const current = plan.value
  planDay.value = current?.config.target_day || 'yesterday'
  planScope.value = current?.config.scope_mode || 'all'
  const parts = current?.cron_expression?.split(' ') || []
  planTime.value = parts.length >= 2 ? `${String(parts[1]).padStart(2, '0')}:${String(parts[0]).padStart(2, '0')}` : '02:00'
  planInterval.value = String(current?.interval_seconds ? current.interval_seconds / 3600 : 1)
  planSelected.value = new Set(conversations.value
    .filter(item => item.daily_plan_task_id === current?.task_id && selectable(item)).map(item => item.id))
}
function togglePlanConversation(id: number) { const next = new Set(planSelected.value); if (next.has(id)) next.delete(id); else next.add(id); planSelected.value = next }
async function savePlan() {
  if (planBusy.value || !conversationsLoaded.value) return
  if (planScope.value === 'selected' && !planSelected.value.size) { scheduleError.value = t('wecom.daily.schedule.selectScope'); return }
  if (planDay.value === 'yesterday' && !/^([01]\d|2[0-3]):[0-5]\d$/.test(planTime.value)) {
    scheduleError.value = t('wecom.daily.schedule.invalidTime'); return
  }
  if (planDay.value === 'today' && (!Number.isInteger(Number(planInterval.value)) ||
      Number(planInterval.value) < 1 || Number(planInterval.value) > 24)) {
    scheduleError.value = t('wecom.daily.schedule.invalidInterval'); return
  }
  planBusy.value = true
  scheduleError.value = ''
  try {
    const [hour, minute] = planTime.value.split(':').map(Number)
    const body = { target_day: planDay.value, scope_mode: planScope.value,
      conversation_ids: planScope.value === 'selected' ? [...planSelected.value] : [],
      ...(planDay.value === 'yesterday' ? { hour, minute } : { interval_hours: Number(planInterval.value) }) }
    plan.value = (await saveDailyPlan(body, !!plan.value)).plan
    planFeedback.value = plan.value.status === 'paused'
      ? t('wecom.daily.schedule.savedPaused') : t('wecom.daily.schedule.saved')
    scheduleOpen.value = false
    await reloadReports()
  } catch (error) { scheduleError.value = errorText(error) }
  finally { planBusy.value = false }
}
async function togglePlan() {
  if (!plan.value || planBusy.value) return
  planBusy.value = true
  scheduleError.value = ''
  try {
    const pausing = plan.value.status === 'active'
    if (pausing) {
      await pauseDailyPlan()
      plan.value = { ...plan.value, status: 'paused', next_due_at: null }
    } else {
      plan.value = (await resumeDailyPlan()).plan
    }
    const verified = await loadPlan()
    planFeedback.value = verified ? (pausing ? t('wecom.daily.schedule.pausedFeedback') : t('wecom.daily.schedule.resumedFeedback'))
      : t('wecom.daily.schedule.verifyFailed')
  } catch (error) { scheduleError.value = errorText(error) }
  finally { planBusy.value = false }
}

const showExecutions = ref(false)
const executions = ref<DailyExecution[]>([])
const executionCursor = ref<string | null>(null)
const loadingExecutions = ref(false)
const executionError = ref('')
const expandedRunnerId = ref<string | null>(null)
const executionDetail = ref<DailyExecution | null>(null)
const detailError = ref('')
let executionSeq = 0
let detailSeq = 0
function toggleExecutions() { showExecutions.value = !showExecutions.value; if (showExecutions.value) void loadExecutions(false) }
async function loadExecutions(more: boolean) {
  const seq = ++executionSeq
  const date = businessDate.value
  loadingExecutions.value = true
  executionError.value = ''
  if (!more) { executions.value = []; executionCursor.value = null; expandedRunnerId.value = null }
  try {
    const page = await listDailyExecutions(date, more ? executionCursor.value || undefined : undefined)
    if (seq !== executionSeq || date !== businessDate.value) return
    executions.value = more ? [...executions.value, ...page.executions] : page.executions
    executionCursor.value = page.next_cursor
  } catch (error) { if (seq === executionSeq) executionError.value = errorText(error) }
  finally { if (seq === executionSeq) loadingExecutions.value = false }
}
async function openExecution(runnerId: string) {
  if (expandedRunnerId.value === runnerId) { expandedRunnerId.value = null; return }
  const seq = ++detailSeq
  expandedRunnerId.value = runnerId
  executionDetail.value = null
  detailError.value = ''
  try { const value = await getDailyExecution(runnerId); if (seq === detailSeq && expandedRunnerId.value === runnerId) executionDetail.value = value.execution }
  catch (error) { if (seq === detailSeq) detailError.value = errorText(error) }
}
async function copyDiagnostic(value: string) {
  try { await navigator.clipboard.writeText(value) }
  catch { detailError.value = t('wecom.daily.copyFailed') }
}

onMounted(() => {
  reload()
  dateTimer = setInterval(() => { today.value = shanghaiDate(); yesterday.value = shanghaiDate(-1) }, 60000)
})
onActivated(() => {
  directoryNamesActive = true
  if (conversationsLoaded.value && !loadingReports.value) refreshDirectoryNames()
  else refreshNamesPending = true
})
onDeactivated(() => {
  directoryNamesActive = false
  refreshNamesPending = false
  directoryNamesSeq++
})
onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
  if (dateTimer) clearInterval(dateTimer)
  reportSeq++; directorySeq++; directoryNamesSeq++; executionSeq++; detailSeq++
})
</script>
