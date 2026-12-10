<template>
  <div class="space-y-4">
    <!-- 运行告警列表 -->
    <div>
      <div class="flex flex-wrap items-center justify-between gap-3 mb-2">
        <h2 class="text-sm font-semibold text-default">{{ $t('runnerAlerts.alertsTitle') }}</h2>
        <div class="flex flex-wrap items-center gap-2">
          <span v-if="runnerFilter" class="text-sm text-muted break-all">{{ $t('runnerAlerts.runnerFilterLabel', { id: runnerFilter }) }}</span>
          <BaseButton v-if="runnerFilter" intent="ghost" @click="clearRunnerFilter">{{ $t('runnerAlerts.clearFilter') }}</BaseButton>
          <BaseButton :intent="state === 'current' ? 'primary' : 'secondary'" @click="selectState('current')">{{ $t('runnerAlerts.stateCurrent') }}</BaseButton>
          <BaseButton :intent="state === 'history' ? 'primary' : 'secondary'" @click="selectState('history')">{{ $t('runnerAlerts.stateHistory') }}</BaseButton>
          <BaseButton intent="secondary" :disabled="loading" @click="loadAlerts">{{ $t('common.button.refresh') }}</BaseButton>
        </div>
      </div>

      <p v-if="listError" role="alert" class="text-sm text-danger-700 mb-3">{{ listError }}</p>
      <div v-if="loading && alerts.length === 0" class="text-sm text-muted py-4 text-center bg-white rounded-lg border border-default">
        {{ $t('common.state.loading') }}
      </div>
      <div v-else-if="alerts.length === 0" class="text-sm text-muted py-4 text-center bg-white rounded-lg border border-default">
        {{ state === 'current' ? $t('runnerAlerts.noCurrentAlerts') : $t('runnerAlerts.noHistoryAlerts') }}
      </div>
      <template v-else>
        <div class="table-scroll-wrapper">
          <BaseTable :columns="alertColumns" :data="alerts" row-key="alert_id" table-fixed>
            <template #runner_id="{ row }"><span class="font-mono text-xs break-all">{{ row.runner_id }}</span></template>
            <template #tenant_id="{ row }"><span class="break-all">{{ row.tenant_id || $t('runnerAlerts.unassignedTenant') }}</span></template>
            <template #profile_id="{ row }">{{ row.profile_id || 'main' }}</template>
            <template #elapsed_seconds="{ row }">{{ formatDuration(row.elapsed_seconds) }}</template>
            <template #alerted_at="{ row }">{{ formatTime(row.alerted_at) }}</template>
            <template #ended_at="{ row }">
              <BaseBadge :intent="row.ended_at ? 'neutral' : 'warning'">{{ row.ended_at ? $t('runnerAlerts.ended') : $t('runnerAlerts.running') }}</BaseBadge>
            </template>
            <template #actions="{ row }">
              <BaseButton intent="ghost" @click="openDetail(row.alert_id)">{{ $t('common.button.detail') }}</BaseButton>
            </template>
          </BaseTable>
        </div>
        <div class="mt-3 flex justify-center">
          <BasePagination v-model:current-page="page" v-model:page-size="pageSize" :total="total" @change="loadAlerts" />
        </div>
      </template>
    </div>

    <!-- 告警配置（平台管理员运维入口，默认折叠） -->
    <div v-if="showConfig" class="grid grid-cols-1 xl:grid-cols-2 gap-4">
      <BaseCard :title="$t('runnerAlerts.thresholdCardTitle')">
        <p class="text-sm text-muted mb-4">{{ $t('runnerAlerts.thresholdDesc', { n: defaultMinutes }) }}</p>
        <p v-if="thresholdError" role="alert" class="text-sm text-danger-700 mb-3">{{ thresholdError }}</p>
        <form class="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end mb-4" @submit.prevent="saveThreshold">
          <label class="form-field sm:col-span-2">
            <span class="form-label">{{ $t('runnerAlerts.tenantId') }}</span>
            <BaseInput v-model="thresholdTenant" required :placeholder="$t('runnerAlerts.phTenantId')" />
          </label>
          <label class="form-field">
            <span class="form-label">{{ $t('runnerAlerts.profileIdOptional') }}</span>
            <BaseInput v-model="thresholdProfile" :placeholder="$t('runnerAlerts.phProfileId')" />
          </label>
          <label class="form-field">
            <span class="form-label">{{ $t('runnerAlerts.minutes') }}</span>
            <BaseInput v-model="thresholdMinutes" type="number" min="1" step="1" required />
          </label>
          <BaseButton class="sm:col-span-4 justify-self-start" :disabled="savingThreshold">
            {{ savingThreshold ? $t('common.state.saving') : $t('runnerAlerts.saveThreshold') }}
          </BaseButton>
        </form>
        <div class="table-scroll-wrapper">
          <BaseTable :columns="thresholdColumns" :data="thresholdRows" row-key="key" table-fixed>
            <template #tenant_id="{ row }"><span class="break-all">{{ row.tenant_id }}</span></template>
            <template #profile_id="{ row }"><span class="break-all">{{ displayThresholdProfile(row.profile_id) }}</span></template>
            <template #actions="{ row }"><BaseButton intent="danger-ghost" :disabled="savingThreshold" @click="removeThreshold(row as RunnerAlertThreshold)">{{ $t('runnerAlerts.resetToDefault') }}</BaseButton></template>
            <template #empty>{{ loadingSettings ? $t('common.state.loading') : $t('runnerAlerts.noThresholds') }}</template>
          </BaseTable>
        </div>
      </BaseCard>

      <BaseCard :title="$t('runnerAlerts.targetCardTitle')">
        <p class="text-sm text-muted mb-4">{{ $t('runnerAlerts.targetDesc') }}</p>
        <p v-if="targetError" role="alert" class="text-sm text-danger-700 mb-3">{{ targetError }}</p>
        <div class="flex flex-wrap items-center gap-2 mb-4">
          <BaseBadge :intent="target ? 'success' : 'neutral'">{{ target ? $t('runnerAlerts.configured') : $t('runnerAlerts.notConfigured') }}</BaseBadge>
          <span v-if="target" class="text-sm text-muted break-all">{{ target.configuration_display || $t('runnerAlerts.configuredWebhook') }}</span>
          <BaseButton v-if="target" intent="danger-ghost" :disabled="savingTarget" @click="showRevokeConfirm = true">{{ $t('runnerAlerts.revoke') }}</BaseButton>
        </div>
        <label class="form-field block mb-3">
          <span class="form-label">{{ target ? $t('runnerAlerts.replaceWebhookLabel') : $t('runnerAlerts.webhookLabel') }}</span>
          <BaseInput v-model="webhookUrl" type="url" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/…" />
        </label>
        <BaseButton :disabled="savingTarget || !webhookUrl.trim()" @click="saveTarget">
          {{ savingTarget ? $t('common.state.saving') : target ? $t('runnerAlerts.replaceTarget') : $t('runnerAlerts.configTarget') }}
        </BaseButton>
      </BaseCard>
    </div>
    <div v-else class="flex justify-end">
      <BaseButton size="sm" intent="ghost" @click="openConfig">{{ $t('runnerAlerts.openConfig') }}</BaseButton>
    </div>

    <BaseModal v-model="showDetail" :title="$t('runnerAlerts.detailTitle')" size="xl" scrollable accessible mode="view" :show-fullscreen="false">
      <p v-if="detailError" role="alert" class="text-sm text-danger-700">{{ detailError }}</p>
      <p v-else-if="detailLoading" class="text-sm text-muted">{{ $t('common.state.loading') }}</p>
      <div v-else-if="detail" class="space-y-5 text-sm">
        <div class="flex flex-wrap items-center gap-2">
          <BaseButton size="sm" intent="secondary" @click="copyAlertDetail">{{ $t('runnerAlerts.copyDetail') }}</BaseButton>
          <BaseButton v-if="detail.runner.session_id" size="sm" intent="secondary" @click="goToTrace">{{ $t('runnerAlerts.goToTrace') }}</BaseButton>
          <BaseButton v-if="!detail.alert.ended_at" size="sm" intent="danger-ghost" :disabled="stopping" @click="stopRunner">{{ $t('runnerAlerts.stopRunner') }}</BaseButton>
        </div>
        <dl class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div><dt class="text-muted">Runner ID</dt><dd class="font-mono break-all">{{ detail.alert.runner_id }}</dd></div>
          <div><dt class="text-muted">{{ $t('runnerAlerts.detail.tenantAgent') }}</dt><dd class="break-all">{{ detail.alert.tenant_id || $t('runnerAlerts.unassignedTenant') }} / {{ detail.alert.profile_id || 'main' }}</dd></div>
          <div><dt class="text-muted">{{ $t('runnerAlerts.detail.leaseStarted') }}</dt><dd>{{ formatTime(detail.alert.started_at) }}</dd></div>
          <div><dt class="text-muted">{{ $t('runnerAlerts.detail.alertedAt') }}</dt><dd>{{ formatTime(detail.alert.alerted_at) }}</dd></div>
          <div><dt class="text-muted">{{ $t('runnerAlerts.detail.alertEnded') }}</dt><dd>{{ formatTime(detail.alert.ended_at) }}</dd></div>
          <div><dt class="text-muted">{{ $t('runnerAlerts.detail.modelSavedAt') }}</dt><dd>{{ formatTime(detail.runner.model_saved_at) }}</dd></div>
        </dl>
        <section><h3 class="font-medium text-default mb-2">{{ $t('runnerAlerts.detail.originalQuestion') }}</h3><p class="whitespace-pre-wrap break-words">{{ detail.runner.request_text || $t('runnerAlerts.detail.noSavedContent') }}</p></section>
        <p v-if="detail.runner.model_unavailable_reason === 'CURRENT_ATTEMPT_CHANGED'" class="text-warning-700">{{ $t('runnerAlerts.detail.snapshotStale') }}</p>
        <p v-if="detail.runner.context_redacted" class="text-xs text-muted">{{ $t('runnerAlerts.detail.redactedNote') }}</p>
        <section><h3 class="font-medium text-default mb-2">{{ $t('runnerAlerts.detail.latestModelResponse') }}</h3><pre class="whitespace-pre-wrap break-words bg-surface-hover p-3 rounded">{{ detail.runner.latest_model_response || $t('runnerAlerts.detail.noSavedContent') }}</pre></section>
        <p class="text-xs text-muted">{{ $t('runnerAlerts.detail.factsNote') }}</p>
      </div>
    </BaseModal>

    <BaseModal v-model="showRevokeConfirm" :title="$t('runnerAlerts.revokeTitle')" size="sm" accessible :show-fullscreen="false">
      <p class="text-sm text-default">{{ $t('runnerAlerts.revokeBody') }}</p>
      <template #footer>
        <BaseButton intent="secondary" @click="showRevokeConfirm = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton intent="danger" :disabled="savingTarget" @click="revokeTarget">{{ $t('runnerAlerts.confirmRevoke') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
/**
 * 系统健康页内嵌的 Runner 运行告警区段（2026-11-23 自独立 Runner 告警页合并）。
 * 职责：告警列表（当前/历史）+ 详情弹窗 + 运维配置（阈值覆盖 / 平台飞书目标，默认折叠）。
 * /portal/runner-alerts 旧路由保留为重定向（飞书告警详情链接依赖该路径），
 * 携带 runner_id query 进入时自动打开对应告警详情。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import { useI18n } from 'vue-i18n'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import { formatDateTimeWithSeconds } from '@/utils/date'
import { runnerAlertsAPI, type RunnerAlert, type RunnerAlertDetail, type RunnerAlertTarget, type RunnerAlertThreshold } from '@/api/runnerAlerts'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t } = useI18n()

const state = ref<'current' | 'history'>('current')
const page = ref(1)
const pageSize = ref(20)
const alerts = ref<RunnerAlert[]>([])
const total = ref(0)
const loading = ref(false)
const listError = ref('')
const runnerFilter = computed(() => typeof route.query.runner_id === 'string' ? route.query.runner_id : '')

const alertColumns = computed<TableColumn[]>(() => [
  { key: 'runner_id', label: 'Runner ID', width: '235px' },
  { key: 'tenant_id', label: t('runnerAlerts.colTenant'), width: '150px' },
  { key: 'profile_id', label: t('runnerAlerts.colAgent'), width: '145px' },
  { key: 'elapsed_seconds', label: t('runnerAlerts.colDuration'), width: '100px' },
  { key: 'alerted_at', label: t('runnerAlerts.colAlertedAt'), width: '170px' },
  { key: 'ended_at', label: t('runnerAlerts.colStatus'), width: '100px' },
  { key: 'actions', label: t('common.table.actions'), width: '85px' },
])
const thresholdColumns = computed<TableColumn[]>(() => [
  { key: 'tenant_id', label: t('runnerAlerts.tenantId'), width: '165px' },
  { key: 'profile_id', label: t('runnerAlerts.colProfileId'), width: '165px' },
  { key: 'minutes', label: t('runnerAlerts.colMinutes'), width: '75px' },
  { key: 'actions', label: t('common.table.actions'), width: '95px' },
])

function formatTime(value: string | null | undefined) { return value ? formatDateTimeWithSeconds(value) : t('runnerAlerts.noRecord') }
function formatDuration(seconds: number) { return t('runnerAlerts.durMinSec', { m: Math.floor(seconds / 60), s: seconds % 60 }) }
function displayContext(value: unknown) { return value == null ? t('runnerAlerts.detail.noSavedContent') : typeof value === 'string' ? value : JSON.stringify(value, null, 2) }
function errorMessage(error: unknown) { return error instanceof Error ? error.message : t('runnerAlerts.requestFailed') }
// 哨兵值 '*' 表示租户级覆盖（对该租户全部数字员工生效）
function displayThresholdProfile(profileId: string) { return profileId === '*' ? t('runnerAlerts.tenantLevelAll') : profileId }

async function loadAlerts() {
  loading.value = true
  listError.value = ''
  try {
    const result = await runnerAlertsAPI.list({ state: runnerFilter.value ? 'all' : state.value, page: page.value, page_size: pageSize.value, runner_id: runnerFilter.value || undefined })
    alerts.value = result.items
    total.value = result.total
    if (runnerFilter.value && page.value === 1 && result.items.length) await openDetail(result.items[0].alert_id)
  } catch (error) {
    listError.value = errorMessage(error)
    alerts.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function selectState(next: 'current' | 'history') { state.value = next; page.value = 1; void loadAlerts() }
function clearRunnerFilter() { void router.replace({ query: { ...route.query, runner_id: undefined } }) }
watch(runnerFilter, () => { page.value = 1; void loadAlerts() })

const showDetail = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const detail = ref<RunnerAlertDetail | null>(null)
async function openDetail(alertId: string) {
  showDetail.value = true
  detailLoading.value = true
  detailError.value = ''
  detail.value = null
  try { detail.value = await runnerAlertsAPI.detail(alertId) }
  catch (error) { detailError.value = errorMessage(error) }
  finally { detailLoading.value = false }
}

// ==================== 详情操作：复制 / 追踪 / 停止 ====================

// 参照错误日志「复制全部信息」模式；复制内容含未展示的完整模型上下文摘录，便于粘贴排查
function copyAlertDetail() {
  if (!detail.value) return
  const a = detail.value.alert
  const r = detail.value.runner
  const parts = [
    t('runnerAlerts.copyHeader'),
    `Runner ID: ${a.runner_id}`,
    `${t('runnerAlerts.detail.tenantAgent')}: ${a.tenant_id || t('runnerAlerts.unassignedTenant')} / ${a.profile_id || 'main'}`,
    `${t('runnerAlerts.detail.leaseStarted')}: ${formatTime(a.started_at)}`,
    `${t('runnerAlerts.detail.alertedAt')}: ${formatTime(a.alerted_at)}`,
    `${t('runnerAlerts.detail.alertEnded')}: ${formatTime(a.ended_at)}`,
    `${t('runnerAlerts.colDuration')}: ${formatDuration(a.elapsed_seconds)}`,
    `${t('runnerAlerts.detail.modelSavedAt')}: ${formatTime(r.model_saved_at)}`,
    '',
    `${t('runnerAlerts.detail.originalQuestion')}:\n${r.request_text || t('runnerAlerts.detail.noSavedContent')}`,
    '',
    `${t('runnerAlerts.detail.latestModelResponse')}:\n${r.latest_model_response || t('runnerAlerts.detail.noSavedContent')}`,
    '',
    `${t('runnerAlerts.copyModelContext')}:\n${displayContext(r.latest_model_context)}`,
  ]
  navigator.clipboard.writeText(parts.join('\n')).then(() => {
    toast.success(t('runnerAlerts.copied'))
  }).catch(() => {
    toast.error(t('runnerAlerts.copyFailed'))
  })
}

function goToTrace() {
  const sessionId = detail.value?.runner.session_id
  if (sessionId) void router.push(`/portal/monitoring/${encodeURIComponent(sessionId)}`)
}

const stopping = ref(false)
async function stopRunner() {
  if (stopping.value) return
  const current = detail.value
  if (!current || current.alert.ended_at) return
  const confirmed = confirm(t('runnerAlerts.stopConfirm', { id: current.alert.runner_id }))
  if (!confirmed) return
  stopping.value = true
  try {
    await runnerAlertsAPI.cancelRunner(current.alert.runner_id)
    toast.success(t('runnerAlerts.stopSubmitted'))
    await openDetail(current.alert.alert_id)
    void loadAlerts()
  } catch (error) {
    toast.error(errorMessage(error))
  } finally {
    stopping.value = false
  }
}

// ==================== 告警配置（默认折叠） ====================

const showConfig = ref(false)
const loadingSettings = ref(false)
const defaultMinutes = ref(30)
const thresholds = ref<RunnerAlertThreshold[]>([])
const thresholdRows = computed(() => thresholds.value.map(item => ({ ...item, key: `${item.tenant_id}:${item.profile_id}` })))
const thresholdError = ref('')
const thresholdTenant = ref('')
const thresholdProfile = ref('')
const thresholdMinutes = ref('30')
const savingThreshold = ref(false)

function openConfig() {
  showConfig.value = true
  if (!thresholds.value.length) void loadThresholds()
  if (target.value === null && !targetError.value) void loadTarget()
}

async function loadThresholds() {
  loadingSettings.value = true
  thresholdError.value = ''
  try {
    const result = await runnerAlertsAPI.thresholds()
    defaultMinutes.value = result.default_minutes
    thresholds.value = result.overrides
  } catch (error) { thresholdError.value = errorMessage(error) }
  finally { loadingSettings.value = false }
}
async function saveThreshold() {
  const minutes = Number(thresholdMinutes.value)
  const profileId = thresholdProfile.value.trim()
  if (!thresholdTenant.value.trim() || !Number.isInteger(minutes) || minutes < 1) {
    thresholdError.value = t('runnerAlerts.thresholdInvalid')
    return
  }
  savingThreshold.value = true
  thresholdError.value = ''
  try {
    await runnerAlertsAPI.saveThreshold({ tenant_id: thresholdTenant.value.trim(), profile_id: profileId, minutes })
    toast.success(t('runnerAlerts.thresholdSaved'))
    await loadThresholds()
  } catch (error) { thresholdError.value = errorMessage(error) }
  finally { savingThreshold.value = false }
}
async function removeThreshold(item: RunnerAlertThreshold) {
  if (savingThreshold.value) return
  savingThreshold.value = true
  thresholdError.value = ''
  try {
    await runnerAlertsAPI.deleteThreshold(item.tenant_id, item.profile_id)
    toast.success(t('runnerAlerts.defaultRestored'))
    await loadThresholds()
  } catch (error) { thresholdError.value = errorMessage(error) }
  finally { savingThreshold.value = false }
}

const target = ref<RunnerAlertTarget | null>(null)
const targetError = ref('')
const webhookUrl = ref('')
const savingTarget = ref(false)
const showRevokeConfirm = ref(false)
async function loadTarget() {
  targetError.value = ''
  try { target.value = (await runnerAlertsAPI.target()).target }
  catch (error) { targetError.value = errorMessage(error) }
}
async function saveTarget() {
  if (savingTarget.value) return
  if (!webhookUrl.value.trim()) return
  savingTarget.value = true
  targetError.value = ''
  try {
    target.value = (await runnerAlertsAPI.saveTarget(webhookUrl.value.trim(), target.value?.binding_version)).target
    webhookUrl.value = ''
    toast.success(t('runnerAlerts.targetSaved'))
  } catch (error) { targetError.value = errorMessage(error) }
  finally { savingTarget.value = false }
}
async function revokeTarget() {
  if (savingTarget.value) return
  if (!target.value) return
  savingTarget.value = true
  targetError.value = ''
  try {
    await runnerAlertsAPI.deleteTarget(target.value.binding_version)
    target.value = null
    showRevokeConfirm.value = false
    toast.success(t('runnerAlerts.targetRevoked'))
  } catch (error) { targetError.value = errorMessage(error); showRevokeConfirm.value = false }
  finally { savingTarget.value = false }
}

onMounted(() => { void loadAlerts() })
</script>
