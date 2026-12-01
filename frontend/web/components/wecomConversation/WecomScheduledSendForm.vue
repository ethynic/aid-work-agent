<template>
  <BaseModal :model-value="true" :title="plan ? $t('wecom.form.editTitle') : $t('wecom.form.createTitle')" size="lg" :accessible="!pickerOpen"
    :show-fullscreen="false" :close-on-overlay="false" @update:model-value="close">
    <form id="scheduled-send-form" class="space-y-4" @submit.prevent="save">
      <p v-if="plan" class="m-0 text-sm text-muted break-words">
        {{ $t('wecom.form.fixedBinding', { device: plan.device_name || shortDevice(plan.device_id), account: plan.account }) }}
      </p>
      <p v-else class="m-0 text-sm text-muted">{{ $t('wecom.form.createBinding') }}</p>

      <div>
        <label class="form-label" for="scheduled-name">{{ $t('wecom.form.nameLabel') }}</label>
        <BaseInput id="scheduled-name" v-model="name" required maxlength="100" />
      </div>
      <div class="space-y-2">
        <div class="flex flex-wrap justify-between items-center gap-2">
          <span class="form-label m-0">{{ $t('wecom.form.targetSessions', { count: sessions.length }) }}</span>
          <BaseButton type="button" size="sm" intent="secondary" :disabled="saving" @click="openPicker">{{ $t('wecom.form.pickFromDirectory') }}</BaseButton>
        </div>
        <ul v-if="sessions.length" class="m-0 p-0 list-none flex flex-wrap gap-2">
          <li v-for="session in sessions" :key="session" class="max-w-full flex items-center gap-1 border border-default rounded-lg pl-2 text-sm">
            <span class="truncate" :title="sessionName(session)">{{ sessionName(session) }}</span>
            <BaseButton type="button" size="sm" intent="ghost" :disabled="saving" :aria-label="$t('wecom.form.remove', { name: sessionName(session) })"
              @click="toggleSession(session)">×</BaseButton>
          </li>
        </ul>
        <p v-else class="text-sm text-muted m-0">{{ $t('wecom.form.mixedHint') }}</p>
      </div>
      <div>
        <label class="form-label" for="scheduled-text">{{ $t('wecom.form.textLabel') }}</label>
        <textarea id="scheduled-text" v-model="text" required maxlength="2000" rows="4"
          class="w-full rounded-lg border border-default bg-surface text-default px-3 py-2 text-sm focus:ring-1 focus:ring-primary-600"
          :placeholder="$t('wecom.form.textPlaceholder')" />
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="form-label" for="scheduled-rule">{{ $t('wecom.form.ruleLabel') }}</label>
          <BaseSelect id="scheduled-rule" v-model="rule">
            <option value="once">{{ $t('wecom.form.rules.once') }}</option>
            <option value="daily">{{ $t('wecom.form.rules.daily') }}</option>
            <option value="weekly">{{ $t('wecom.form.rules.weekly') }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="form-label" for="scheduled-time">{{ $t('wecom.form.timeLabel') }}</label>
          <BaseInput v-if="rule === 'once'" id="scheduled-time" v-model="onceAt" type="datetime-local" :step="1" required />
          <BaseInput v-else id="scheduled-time" v-model="repeatAt" type="time" required />
        </div>
      </div>
      <fieldset v-if="rule === 'weekly'" class="space-y-2">
        <legend class="form-label">{{ $t('wecom.form.weekdays') }}</legend>
        <div class="flex flex-wrap gap-x-4 gap-y-2">
          <label v-for="day in DAYS" :key="day.value" class="flex gap-1.5 items-center text-sm text-default">
            <input v-model="weekdays" type="checkbox" :value="day.value" />{{ day.label }}
          </label>
        </div>
      </fieldset>
      <p v-if="error" role="alert" class="m-0 text-sm text-danger-700">{{ error }}</p>
    </form>
    <template #footer>
      <BaseButton type="button" intent="secondary" :disabled="saving" @click="close(false)">{{ $t('common.button.cancel') }}</BaseButton>
      <BaseButton type="submit" form="scheduled-send-form" :disabled="saving">
        {{ saving ? $t('wecom.form.saving') : plan ? $t('wecom.form.saveEdit') : $t('wecom.form.saveNew') }}
      </BaseButton>
    </template>
  </BaseModal>

  <BaseModal v-model="pickerOpen" :title="$t('wecom.form.picker.title')" size="lg" accessible :show-fullscreen="false">
    <div class="space-y-3">
      <p v-if="source" class="m-0 text-sm text-muted break-words">
        {{ $t('wecom.form.picker.deviceAccount', { device: shortDevice(source.device_id), account: source.self_user_id }) }}
      </p>
      <form class="flex gap-2" @submit.prevent="loadDirectory(false)">
        <BaseInput v-model="query" size="sm" :placeholder="$t('wecom.form.picker.searchPlaceholder')" :aria-label="$t('wecom.form.picker.searchPlaceholder')" maxlength="100" />
        <BaseButton type="submit" size="sm" intent="secondary" :disabled="directoryLoading">{{ $t('wecom.common.search') }}</BaseButton>
      </form>
      <p v-if="directoryError" role="alert" class="m-0 text-sm text-danger-700">{{ directoryError }}</p>
      <p v-if="directoryLoading" role="status" class="m-0 text-sm text-muted">{{ $t('wecom.form.picker.readingDirectory') }}</p>
      <div v-if="directory.length" class="max-h-72 overflow-y-auto rounded-lg border border-default divide-y divide-default">
        <label v-for="item in directory" :key="item.session" class="flex items-start gap-2 px-3 py-2 text-sm">
          <input type="checkbox" class="mt-0.5" :checked="sessions.includes(item.session)"
            :disabled="!sessions.includes(item.session) && sessions.length >= 50"
            @change="toggleSession(item.session)" />
          <span class="min-w-0 flex-1 break-words">{{ item.name || $t('wecom.common.unnamedSession') }}
            <span class="ml-2 text-xs text-muted">{{ item.kind === 'group' ? $t('wecom.common.group') : $t('wecom.common.single') }}</span>
            <span v-if="item.same_name" class="ml-2 text-xs text-muted">{{ item.session.slice(-8) }}</span>
          </span>
        </label>
      </div>
      <p v-else-if="!directoryLoading && !directoryError" class="m-0 text-sm text-muted">{{ $t('wecom.form.picker.noMatch') }}</p>
      <BaseButton v-if="nextCursor" type="button" size="sm" intent="secondary" :disabled="directoryLoading" @click="loadDirectory(true)">{{ $t('wecom.common.loadMore') }}</BaseButton>
    </div>
    <template #footer>
      <span class="mr-auto text-sm text-muted">{{ $t('wecom.form.picker.selected', { count: sessions.length }) }}</span>
      <BaseButton type="button" intent="secondary" @click="pickerOpen = false">{{ $t('wecom.form.picker.done') }}</BaseButton>
    </template>
  </BaseModal>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { listDirectory, saveScheduledSend, type DirectoryConversation, type DirectoryPage,
  type ScheduledSendPlan, type ScheduledSendWrite } from '@/api/wecomConversation'

const props = defineProps<{ plan: ScheduledSendPlan | null }>()
const emit = defineEmits<{ close: []; saved: [plan: ScheduledSendPlan] }>()

const { t } = useI18n()

// 星期复选框 label 为响应式文案：改为 i18n key 映射，模板经 dayLabel 取当前语言
const DAY_KEYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const
const DAYS = computed(() => DAY_KEYS.map(value => ({ value, label: t(`wecom.form.weekday.${value}`) })))
const name = ref(props.plan?.name ?? '')
const text = ref(props.plan?.text ?? '')
const rule = ref(props.plan?.schedule_type ?? 'once')
const onceAt = ref(props.plan?.time_config.run_at?.replace(' ', 'T').slice(0, 19) ?? '')
const twoDigits = (value: number) => String(value).padStart(2, '0')
const repeatAt = ref(`${twoDigits(props.plan?.time_config.hour ?? 9)}:${twoDigits(props.plan?.time_config.minute ?? 0)}`)
const weekdays = ref([...(props.plan?.time_config.weekdays ?? [])])
const originalSessions = props.plan?.sessions ?? []
const sessions = ref([...originalSessions])
const sessionNames = ref({ ...props.plan?.session_names })
const saving = ref(false)
const error = ref('')

type DirectorySource = Pick<DirectoryPage, 'device_id' | 'self_user_id' | 'source_generation'>
const source = ref<DirectorySource | null>(null)
const pickerOpen = ref(false)
const query = ref('')
const appliedQuery = ref('')
const directory = ref<DirectoryConversation[]>([])
const nextCursor = ref<string | null>(null)
const directoryError = ref('')
const directoryLoading = ref(false)
let searchRequest = 0

function shortDevice(id: string) { return id.length > 8 ? id.slice(0, 8) : id }
function sessionName(session: string) { return sessionNames.value[session] || t('wecom.form.unnamedWithId', { id: session.slice(-6) }) }
function message(e: unknown) { return e instanceof Error ? e.message : String(e) }

function toggleSession(session: string) {
  if (sessions.value.includes(session)) sessions.value = sessions.value.filter(value => value !== session)
  else if (sessions.value.length < 50) sessions.value.push(session)
}

function openPicker() {
  pickerOpen.value = true
  query.value = ''
  void loadDirectory(false)
}

async function loadDirectory(more: boolean) {
  const request = ++searchRequest
  const cursor = more ? nextCursor.value || undefined : undefined
  if (!more) {
    appliedQuery.value = query.value.trim()
    directory.value = []
    nextCursor.value = null
  }
  directoryError.value = ''
  directoryLoading.value = true
  try {
    const page = await listDirectory({ query: appliedQuery.value, cursor })
    if (request !== searchRequest || !pickerOpen.value) return
    const previous = source.value
    const changed = previous && (previous.device_id !== page.device_id || previous.self_user_id !== page.self_user_id
      || previous.source_generation !== page.source_generation)
    if (changed || (props.plan && (page.device_id !== props.plan.device_id || page.self_user_id !== props.plan.account))) {
      sessions.value = sessions.value.filter(value => originalSessions.includes(value))
      directory.value = []
      nextCursor.value = null
      source.value = null
      if (props.plan && (page.device_id !== props.plan.device_id || page.self_user_id !== props.plan.account)) {
        throw new Error(t('wecom.form.picker.bindingChanged'))
      }
      directoryError.value = t('wecom.form.picker.sourceChanged')
      if (more) return
    }
    source.value = { device_id: page.device_id, self_user_id: page.self_user_id, source_generation: page.source_generation }
    directory.value = more ? [...directory.value, ...page.conversations] : page.conversations
    for (const item of page.conversations) sessionNames.value[item.session] = item.name
    nextCursor.value = page.next_cursor
  } catch (e) {
    if (request === searchRequest) directoryError.value = message(e)
  } finally {
    if (request === searchRequest) directoryLoading.value = false
  }
}

function close(open: boolean) {
  if (!open && !saving.value) emit('close')
}

async function save() {
  if (saving.value) return
  error.value = ''
  if (!name.value.trim() || !text.value.trim() || !sessions.value.length) {
    error.value = t('wecom.form.validation.required')
    return
  }
  if (rule.value === 'weekly' && !weekdays.value.length) {
    error.value = t('wecom.form.validation.weekdayRequired')
    return
  }
  const requiresDirectory = !props.plan || sessions.value.some(value => !originalSessions.includes(value))
  if (requiresDirectory && !source.value) {
    error.value = t('wecom.form.validation.repickRequired')
    return
  }
  const [hour, minute] = repeatAt.value.split(':').map(Number)
  const wallTime = onceAt.value.replace('T', ' ')
  const time_config = rule.value === 'once'
    ? { run_at: wallTime.length === 16 ? `${wallTime}:00` : wallTime }
    : { hour, minute, ...(rule.value === 'weekly' ? { weekdays: weekdays.value } : {}) }
  const body: ScheduledSendWrite = { name: name.value, text: text.value, sessions: sessions.value,
    schedule_type: rule.value, time_config,
    ...(requiresDirectory && source.value ? { expected_device_id: source.value.device_id,
      expected_source_generation: source.value.source_generation } : {}) }
  saving.value = true
  try {
    emit('saved', (await saveScheduledSend(body, props.plan?.task_id)).plan)
  } catch (e) {
    error.value = message(e)
  } finally {
    saving.value = false
  }
}
</script>
