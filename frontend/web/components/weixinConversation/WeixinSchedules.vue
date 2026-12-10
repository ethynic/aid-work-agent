<template>
  <BaseCard>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 class="m-0 text-lg font-semibold text-default">{{ $t('weixinConversation.tabs.schedule') }}</h2>
      <BaseButton type="button" :disabled="!device || !groups.length" @click="openEditor()">{{ $t('weixinConversation.schedules.add') }}</BaseButton>
    </div>
    <p v-if="loadError" class="mt-3 text-sm text-danger-700" role="alert">{{ loadError }}</p>
    <p v-else-if="loading" class="mt-3 text-sm text-muted" role="status">{{ $t('weixinConversation.schedules.loading') }}</p>
    <p v-else-if="!schedules.length" class="mt-3 text-sm text-muted">{{ $t('weixinConversation.schedules.empty') }}</p>
    <p v-if="!device || !groups.length" class="mt-3 text-sm text-muted">{{ $t('weixinConversation.schedules.prompt') }}</p>
    <ul v-if="schedules.length" class="m-0 mt-2 list-none divide-y divide-default p-0">
      <li v-for="item in schedules" :key="item.id" class="flex flex-wrap justify-between gap-2 py-3">
        <div class="min-w-0 space-y-1">
          <h3 class="m-0 break-words text-sm font-semibold text-default">{{ item.title }}</h3>
          <p class="m-0 text-sm text-muted">
            {{ item.frequency === 'daily' ? $t('weixinConversation.schedules.daily') : $t('weixinConversation.schedules.weeklyWithDay', { day: weekdays[item.weekday ?? 0] }) }}
            {{ timeValue(item.hour, item.minute) }} · {{ presetLabel(item.preset) }} · {{ $t('weixinConversation.common.groupCount', { count: included(item).length }) }}
          </p>
          <p class="m-0 text-sm text-muted">
            {{ item.next_due_at ? $t('weixinConversation.schedules.nextDue', { time: formatBeijing(item.next_due_at) }) : $t('weixinConversation.schedules.paused') }}
            · {{ item.notify ? (item.notification_rule_id ? $t('weixinConversation.schedules.notifyRobot') : $t('weixinConversation.schedules.notifyDefault')) : $t('weixinConversation.schedules.notifyOff') }}
            <template v-if="item.notification_include_summary"> · {{ $t('weixinConversation.schedules.notifyWithSummary') }}</template>
          </p>
        </div>
        <div class="flex flex-wrap items-start gap-1">
          <BaseButton type="button" intent="ghost" :aria-label="$t('weixinConversation.schedules.editAria', { title: item.title })" @click="openEditor(item)">{{ $t('common.button.edit') }}</BaseButton>
          <BaseButton type="button" intent="secondary" :aria-label="item.paused ? $t('weixinConversation.schedules.resumeAria', { title: item.title }) : $t('weixinConversation.schedules.pauseAria', { title: item.title })"
            :disabled="busySchedule === item.id" @click="togglePause(item)">{{ item.paused ? $t('weixinConversation.schedules.resume') : $t('weixinConversation.schedules.pause') }}</BaseButton>
        </div>
      </li>
    </ul>

    <BaseModal v-model="editor" :title="editing ? $t('weixinConversation.schedules.editModalTitle') : $t('weixinConversation.schedules.newModalTitle')" accessible :show-fullscreen="false">
      <form class="space-y-4" @submit.prevent="submit">
        <label for="weixin-schedule-title" class="block space-y-1 text-sm text-default">
          <span>{{ $t('weixinConversation.schedules.nameLabel') }}</span>
          <BaseInput id="weixin-schedule-title" v-model="draft.title" maxlength="80" required />
        </label>
        <fieldset class="space-y-2">
          <legend class="text-sm font-medium text-default">{{ $t('weixinConversation.groups.title') }}</legend>
          <div class="grid max-h-36 gap-2 overflow-y-auto sm:grid-cols-2">
            <label v-for="group in groups" :key="group.id" class="flex items-start gap-2 break-all text-sm text-default">
              <input v-model="draft.group_ids" class="mt-1" type="checkbox" :value="group.id">{{ group.name }}
            </label>
          </div>
        </fieldset>
        <div class="grid gap-3 sm:grid-cols-2">
          <label for="weixin-schedule-preset" class="space-y-1 text-sm text-default">
            <span>{{ $t('weixinConversation.generate.rangeLegend') }}</span>
            <BaseSelect id="weixin-schedule-preset" v-model="draft.preset">
              <option v-for="item in presets" :key="item" :value="item">{{ $t(`weixinConversation.preset.${item}`) }}</option>
            </BaseSelect>
          </label>
          <label for="weixin-schedule-frequency" class="space-y-1 text-sm text-default">
            <span>{{ $t('weixinConversation.schedules.frequency') }}</span>
            <BaseSelect id="weixin-schedule-frequency" v-model="draft.frequency">
              <option value="daily">{{ $t('weixinConversation.schedules.daily') }}</option><option value="weekly">{{ $t('weixinConversation.schedules.weekly') }}</option>
            </BaseSelect>
          </label>
          <label v-if="draft.frequency === 'weekly'" for="weixin-schedule-day" class="space-y-1 text-sm text-default">
            <span>{{ $t('weixinConversation.schedules.weekdayLabel') }}</span>
            <BaseSelect id="weixin-schedule-day" v-model="weekday">
              <option v-for="(label, index) in weekdays" :key="index" :value="index.toString()">{{ $t('weixinConversation.schedules.weekdayOption', { day: label }) }}</option>
            </BaseSelect>
          </label>
          <label for="weixin-schedule-time" class="space-y-1 text-sm text-default">
            <span>{{ $t('weixinConversation.schedules.timeLabel') }}</span>
            <BaseInput id="weixin-schedule-time" v-model="time" type="time" required />
          </label>
        </div>
        <p v-if="preview" class="m-0 text-sm text-muted">{{ $t('weixinConversation.schedules.nextPreview', { time: formatBeijing(preview) }) }}</p>
        <div class="space-y-2 border-t border-default pt-3">
          <label class="flex items-center gap-2 text-sm text-default">
            <input v-model="draft.notify" type="checkbox">{{ $t('weixinConversation.schedules.notifyCheckbox') }}
          </label>
          <template v-if="draft.notify">
            <label class="flex items-center gap-2 text-sm text-default"><input v-model="notifyMode" type="radio" value="default">{{ $t('weixinConversation.schedules.notifyDefaultOption') }}</label>
            <label class="flex items-center gap-2 text-sm text-default"><input v-model="notifyMode" type="radio" value="robot">{{ $t('weixinConversation.schedules.notifyRobotOption') }}</label>
            <label v-if="notifyMode === 'robot'" for="weixin-notification-rule" class="block space-y-1 text-sm text-default">
              <span>{{ $t('weixinConversation.schedules.ruleLabel') }}</span>
              <BaseSelect id="weixin-notification-rule" v-model="ruleId" :disabled="rulesLoading || !rules.length">
                <option value="">{{ $t('weixinConversation.schedules.rulePlaceholder') }}</option>
                <option v-for="rule in rules" :key="rule.rule_id" :value="rule.rule_id">
                  {{ rule.name }} · {{ rule.channels.map(channel => channelNames[channel] || channel).join('、') }}
                </option>
              </BaseSelect>
            </label>
            <label v-if="notifyMode === 'robot' && ruleId" :key="ruleId" class="flex items-start gap-2 text-sm text-default">
              <input id="weixin-notification-summary" v-model="draft.notification_include_summary"
                class="mt-1" type="checkbox" aria-describedby="weixin-notification-summary-note">
              <span>{{ $t('weixinConversation.schedules.notifyShareSummary') }}</span>
            </label>
            <p v-if="notifyMode === 'robot' && ruleId"
              id="weixin-notification-summary-note" class="m-0 text-sm text-muted">
              {{ $t('weixinConversation.schedules.notifyShareSummaryNote') }}
            </p>
            <p v-if="notifyMode === 'robot' && !rulesLoading && !rules.length" class="m-0 text-sm text-muted">
              {{ rulesError || $t('weixinConversation.schedules.noRules') }}
              <RouterLink class="text-primary-700 underline" :to="{ name: 'tenant-notification-rules', params: { tenant_id: tenantId } }">{{ $t('weixinConversation.schedules.ruleLabel') }}</RouterLink>
            </p>
            <p class="m-0 text-sm text-muted">{{ $t('weixinConversation.schedules.notifyNote') }}</p>
          </template>
        </div>
        <p v-if="saveError" class="m-0 text-sm text-danger-700" role="alert">{{ saveError }}</p>
        <div class="flex justify-end gap-2">
          <BaseButton type="button" intent="secondary" @click="editor = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton type="submit" :disabled="saving || !valid">{{ $t('weixinConversation.schedules.save') }}</BaseButton>
        </div>
      </form>
    </BaseModal>
  </BaseCard>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import type { LocalToolDevice } from '@/api/localTools'
import { listRobotRules, listSchedules, presets, saveSchedule, setSchedulePaused, type Group, type RobotRule, type Schedule, type ScheduleDefinition } from '@/api/weixinAgent'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { formatBeijing } from './beijingTime'

const { t } = useI18n()
const props = defineProps<{ groups: Group[]; device?: LocalToolDevice }>()
const route = useRoute()
const tenantId = computed(() => String(route.params.tenant_id ?? ''))
const weekdays = computed(() => [
  t('weixinConversation.schedules.weekday.mon'), t('weixinConversation.schedules.weekday.tue'),
  t('weixinConversation.schedules.weekday.wed'), t('weixinConversation.schedules.weekday.thu'),
  t('weixinConversation.schedules.weekday.fri'), t('weixinConversation.schedules.weekday.sat'),
  t('weixinConversation.schedules.weekday.sun'),
])
const timeValue = (hour: number, minute: number) => [hour, minute].map(part => String(part).padStart(2, '0')).join(':')
// preset 中文 label 走 locale 展示层映射（api presets 仅提供 id）
const presetLabel = (value: string) => {
  const preset = presets.find(item => item === value)
  return preset ? t(`weixinConversation.preset.${preset}`) : undefined
}
const included = (item: Schedule) => props.groups.filter(group => item.group_ids.includes(group.id))
const channelNames = computed<Record<string, string>>(() => ({
  wecom_bot: t('weixinConversation.schedules.channel.wecom_bot'),
  dingtalk_bot: t('weixinConversation.schedules.channel.dingtalk_bot'),
  feishu_bot: t('weixinConversation.schedules.channel.feishu_bot'),
}))
const schedules = ref<Schedule[]>([])
const loading = ref(false)
const loadError = ref('')
const busySchedule = ref('')
async function load() {
  loading.value = true
  loadError.value = ''
  try { schedules.value = await listSchedules() }
  catch (error) { loadError.value = (error as Error).message }
  finally { loading.value = false }
}
function update(item: Schedule) {
  const index = schedules.value.findIndex(existing => item.id === existing.id)
  if (index < 0) schedules.value.unshift(item)
  else schedules.value.splice(index, 1, item)
}
async function togglePause(item: Schedule) {
  if (busySchedule.value) return
  busySchedule.value = item.id
  loadError.value = ''
  try { update(await setSchedulePaused(item.id, !item.paused)) }
  catch (error) { loadError.value = (error as Error).message }
  finally { busySchedule.value = '' }
}

const editor = ref(false)
const editing = ref<Schedule>()
const saving = ref(false)
const saveError = ref('')
const newDraft = (): ScheduleDefinition => ({
  title: '', device_id: props.device?.device_id ?? '', group_ids: [], preset: 'today', frequency: 'daily',
  weekday: null, hour: 18, minute: 0, notify: false, notification_rule_id: null, notification_include_summary: false,
})
const draft = ref<ScheduleDefinition>(newDraft())
const weekday = ref('0')
const time = ref('18:00')
const notifyMode = ref<'default' | 'robot'>('default')
const ruleId = computed({
  get: () => draft.value.notification_rule_id ?? '',
  set(value: string) {
    if (value !== ruleId.value) draft.value.notification_include_summary = false
    draft.value.notification_rule_id = value || null
  },
})
const rulesLoading = ref(false)
const rulesError = ref('')
const rules = ref<RobotRule[]>([])
async function loadRules() {
  rulesLoading.value = true
  rulesError.value = ''
  try { rules.value = await listRobotRules() }
  catch (error) { rules.value = []; rulesError.value = (error as Error).message }
  finally { rulesLoading.value = false }
}
watch(notifyMode, value => { if (value === 'robot' && !rulesLoading.value) void loadRules() })
function openEditor(item?: Schedule) {
  editing.value = item
  if (item) {
    const { device_id, title, preset, frequency, notify, notification_rule_id } = item
    draft.value = { device_id, title, preset, frequency, notify, notification_rule_id,
      notification_include_summary: Boolean(item.notification_include_summary), group_ids: included(item).map(group => group.id),
      weekday: item.weekday, hour: item.hour, minute: item.minute }
  } else draft.value = newDraft()
  weekday.value = String(draft.value.weekday ?? 0)
  time.value = timeValue(draft.value.hour, draft.value.minute)
  const mode = ruleId.value ? 'robot' : 'default'
  if (mode === notifyMode.value && mode === 'robot' && !rulesLoading.value) void loadRules()
  notifyMode.value = mode
  saveError.value = ''
  editor.value = true
}

const valid = computed(() => !!draft.value.title.trim() && !!draft.value.group_ids.length && !!draft.value.device_id
  && /^([01]\d|2[0-3]):[0-5]\d$/.test(time.value)
  && (!draft.value.notify || notifyMode.value !== 'robot' || !!rules.value.find(rule => rule.rule_id === ruleId.value)))
const preview = computed(() => {
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(time.value)) return null
  const [hour, minute] = time.value.split(':').map(Number)
  const offset = 8 * 3_600_000
  const now = Date.now() + offset
  const local = new Date(now)
  const today = (local.getUTCDay() + 6) % 7
  const span = draft.value.frequency === 'weekly' ? (7 + Number(weekday.value) - today) % 7 : 0
  local.setUTCDate(local.getUTCDate() + span)
  local.setUTCHours(hour, minute, 0, 0)
  if (local.getTime() <= now) local.setUTCDate(local.getUTCDate() + (draft.value.frequency === 'weekly' ? 7 : 1))
  return local.getTime() - offset
})
async function submit() {
  if (!valid.value || saving.value) return
  saving.value = true
  saveError.value = ''
  const [hour, minute] = time.value.split(':').map(Number)
  try {
    const { notification_include_summary, ...definition } = draft.value
    const selectedRule = definition.notify && notifyMode.value === 'robot' ? ruleId.value : null
    const result = await saveSchedule({
      ...definition, title: definition.title.trim(), hour, minute,
      weekday: definition.frequency === 'weekly' ? Number(weekday.value) : null,
      notification_rule_id: selectedRule,
      ...(selectedRule && notification_include_summary ? { notification_include_summary: true } : {}),
    }, editing.value?.id)
    update(result)
    editor.value = false
  } catch (error) { saveError.value = (error as Error).message }
  finally { saving.value = false }
}
void load()
</script>
