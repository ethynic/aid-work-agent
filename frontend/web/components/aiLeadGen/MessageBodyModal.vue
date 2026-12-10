<template>
  <BaseModal v-model="visible" :title="title" size="lg">
    <div v-if="loading" class="flex items-center justify-center py-12 text-sm text-muted">
      <svg class="w-5 h-5 animate-spin mr-2" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/></svg>
      {{ $t('common.state.loading') }}
    </div>
    <div v-else-if="error" class="py-12 text-center text-sm text-muted">{{ error }}</div>
    <div v-else-if="record" class="space-y-4">
      <div class="grid grid-cols-2 gap-3 text-sm">
        <div v-for="field in metaFields" :key="field.label" :class="field.full ? 'col-span-2' : ''">
          <span class="text-muted">{{ field.label }}</span>
          <span class="text-default break-all whitespace-normal">{{ field.value || '-' }}</span>
        </div>
      </div>
      <div v-if="badges.length" class="flex flex-wrap items-center gap-2">
        <span
          v-for="badge in badges"
          :key="badge.label"
          class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium"
          :class="badge.class"
        >{{ badge.label }}</span>
      </div>
      <div>
        <h3 class="text-sm font-medium text-muted mb-2">{{ $t('leadGen.messageBodyModal.bodyTitle') }}</h3>
        <div class="max-h-[60vh] overflow-y-auto rounded-lg border border-default bg-surface/50 p-4">
          <p class="text-sm text-default whitespace-pre-wrap break-words">{{ record.body || $t('leadGen.messageBodyModal.emptyBody') }}</p>
        </div>
      </div>
    </div>
    <template #footer>
      <BaseButton intent="secondary" @click="visible = false">{{ $t('common.button.close') }}</BaseButton>
    </template>
  </BaseModal>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import { aiLeadGenAPI, type EmailRecord, type ReplyRecord, emailStatusBadge, intentBadge } from '@/api/aiLeadGen'

const props = defineProps<{
  modelValue: boolean
  kind: 'email' | 'reply'
  recordId: number | null
}>()

const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const { t, te } = useI18n()

// 枚举 label：优先走 i18n，未知值回退原值（与 api 层 badgeOf 的 map[value] || value 口径一致）
function enumLabel(prefix: string, value?: string | null): string {
  if (!value) return '-'
  const key = `leadGen.shared.enums.${prefix}.${value}`
  return te(key) ? t(key) : value
}

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit('update:modelValue', v),
})

const record = ref<EmailRecord | ReplyRecord | null>(null)
const loading = ref(false)
const error = ref('')

const title = computed(() => (props.kind === 'email'
  ? t('leadGen.messageBodyModal.title.email')
  : t('leadGen.messageBodyModal.title.reply')))

const metaFields = computed(() => {
  if (!record.value) return []
  if (props.kind === 'email') {
    const r = record.value as EmailRecord
    return [
      { label: t('leadGen.messageBodyModal.field.campaign'), value: r.campaign_name },
      { label: t('leadGen.messageBodyModal.field.recipient'), value: r.contact_name ? `${r.contact_name} (${r.contact_email || '-'})` : r.contact_email },
      { label: t('leadGen.messageBodyModal.field.subjectA'), value: r.subject_a },
      { label: t('leadGen.messageBodyModal.field.subjectB'), value: r.subject_b },
      { label: t('leadGen.messageBodyModal.field.abGroup'), value: r.ab_group },
      { label: t('leadGen.messageBodyModal.field.sentAt'), value: r.sent_at },
      { label: t('leadGen.messageBodyModal.field.errorInfo'), value: r.error, full: true },
      { label: t('leadGen.messageBodyModal.field.messageId'), value: r.message_id, full: true },
    ]
  }
  const r = record.value as ReplyRecord
  return [
    { label: t('leadGen.messageBodyModal.field.campaign'), value: r.campaign_name },
    { label: t('leadGen.messageBodyModal.field.contact'), value: r.contact_name ? `${r.contact_name} (${r.contact_email || '-'})` : r.contact_email },
    { label: t('leadGen.messageBodyModal.field.fromAddr'), value: r.from_addr },
    { label: t('leadGen.messageBodyModal.field.subject'), value: r.subject },
    { label: t('leadGen.messageBodyModal.field.receivedAt'), value: r.received_at },
    { label: t('leadGen.messageBodyModal.field.intentSummary'), value: r.intent_summary, full: true },
    { label: t('leadGen.messageBodyModal.field.messageId'), value: r.message_id, full: true },
  ]
})

const badges = computed(() => {
  if (!record.value) return []
  if (props.kind === 'email') {
    const status = (record.value as EmailRecord).status
    return status ? [{ label: enumLabel('emailStatus', status), class: emailStatusBadge(status).class }] : []
  }
  const intent = (record.value as ReplyRecord).intent
  return intent ? [{ label: enumLabel('intent', intent), class: intentBadge(intent).class }] : []
})

watch(() => [props.modelValue, props.recordId], async ([open, id]) => {
  if (!open || typeof id !== 'number') return
  loading.value = true
  error.value = ''
  record.value = null
  try {
    record.value = props.kind === 'email'
      ? await aiLeadGenAPI.getEmailDetail(id)
      : await aiLeadGenAPI.getReplyDetail(id)
  } catch (e: any) {
    error.value = e.message || t('leadGen.messageBodyModal.loadFailed')
  } finally {
    loading.value = false
  }
}, { immediate: true })
</script>
