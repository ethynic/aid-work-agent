<template>
  <section class="pt-3 border-t border-default text-sm" data-test="boss-poll">
    <form v-if="poll" class="space-y-3" @submit.prevent="save">
      <div class="flex flex-wrap items-center gap-3">
        <span class="font-medium text-default">{{ t('recruiting.job.poll.title') }}</span>
        <BaseSwitch v-model="poll.enabled" :aria-label="t('recruiting.job.poll.title')" :disabled="saving || (!poll.available && !poll.enabled)" />
      </div>
      <p class="text-xs text-muted">{{ poll.available
        ? t('recruiting.job.poll.device', { name: poll.device_name || 'Runtime' })
        : t('recruiting.job.poll.unavailable') }}</p>
      <div v-if="poll.enabled" class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <label class="space-y-1 min-w-0">
          <span>{{ t('recruiting.job.poll.scope') }}</span>
          <BaseSelect v-model="poll.scope" :disabled="saving" @update:model-value="setScope">
            <option value="ranked20">{{ t(poll.bound ? 'recruiting.job.poll.locked' : 'recruiting.job.poll.ranked20') }}</option>
            <option value="window">{{ t('recruiting.job.poll.window') }}</option>
          </BaseSelect>
        </label>
        <label class="space-y-1 min-w-0">
          <span>{{ t('recruiting.job.poll.channel') }}</span>
          <BaseSelect v-model="poll.channel" :disabled="saving || poll.scope === 'ranked20'">
            <option v-for="key in ['wechat', 'phone', 'both']" :key="key" :value="key">{{ t('recruiting.job.poll.' + key) }}</option>
          </BaseSelect>
        </label>
        <label class="space-y-1">
          <span>{{ t('recruiting.job.poll.hours') }}</span>
          <BaseInput v-model="hours" type="number" min="1" max="24" required :disabled="saving" />
        </label>
        <label class="space-y-1">
          <span>{{ t('recruiting.job.poll.minutes') }}</span>
          <BaseInput v-model="minutes" name="interval" type="number" min="1" :max="Number(hours)*60-1" required :disabled="saving" />
        </label>
      </div>
      <BaseButton type="submit" size="sm" :disabled="saving || (poll.enabled && (!poll.available || !valid))">
        {{ t('recruiting.job.poll.save') }}
      </BaseButton>
      <p v-if="poll.enabled && !valid" class="text-xs text-warning-700">{{ t('recruiting.job.poll.invalid') }}</p>
    </form>
    <p v-else class="text-muted">{{ t(failed ? 'recruiting.job.poll.error' : 'common.state.loading') }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseSwitch from '@/components/ui/BaseSwitch.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import { getBossPoll, saveBossPoll, type BossPoll } from '@/api/recruitingOperator'

const props = defineProps<{ jobId: string }>()
const { t } = useI18n()
const toast = useToast()
const poll = ref<BossPoll>()
const hours = ref('')
const minutes = ref('')
const saving = ref(false)
const failed = ref(false)
const valid = computed(() => Number.isInteger(Number(hours.value)) && Number(hours.value) >= 1 && Number(hours.value) <= 24
  && Number.isInteger(Number(minutes.value)) && Number(minutes.value) >= 1 && Number(minutes.value) < Number(hours.value)*60)

function apply(data: BossPoll) {
  poll.value = data
  hours.value = String(data.window_hours)
  minutes.value = String(data.interval_minutes)
}

function setScope(value: string) {
  if (poll.value && value === 'ranked20') poll.value.channel = 'wechat'
}

onMounted(async () => {
  try {
    const res = await getBossPoll(props.jobId)
    if (res.success && res.data) apply(res.data)
    else failed.value = true
  } catch {
    failed.value = true
  }
})

async function save() {
  if (!poll.value || saving.value || (poll.value.enabled && (!valid.value || !poll.value.available))) return
  saving.value = true
  try {
    const { enabled, scope, channel, window_hours, interval_minutes } = poll.value
    const res = await saveBossPoll(props.jobId, { enabled, scope, channel,
      window_hours: enabled ? Number(hours.value) : window_hours,
      interval_minutes: enabled ? Number(minutes.value) : interval_minutes })
    if (res.success && res.data) {
      apply(res.data)
      toast.success(t('recruiting.job.poll.saved'))
    } else toast.error(t('recruiting.job.poll.error'))
  } catch {
    toast.error(t('recruiting.job.poll.error'))
  } finally {
    saving.value = false
  }
}
</script>
