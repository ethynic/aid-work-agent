<template>
  <div class="h-safe-screen flex bg-canvas">
    <main class="min-w-0 flex-1 overflow-y-auto">
      <header class="border-b border-default bg-surface px-4 py-4 text-default font-medium">{{ $t('misc.share.taskResultTitle') }}</header>
      <div class="mx-auto max-w-4xl space-y-4 px-4 py-6">
        <p v-if="busy" role="status" class="text-sm text-muted">{{ $t('misc.share.loadingResult') }}</p>
        <template v-else-if="view">
          <BaseCard>
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <h1 class="break-words text-lg font-semibold text-default">{{ view.task_name }}</h1>
                <p class="mt-1 text-sm text-muted">{{ view.runner_status === 'completed' ? $t('misc.share.runCompleted') : $t('misc.share.runFailed') }} · {{ $t('misc.share.taskStatus', { status: taskStatus(view.task_status) }) }}</p>
                <p class="mt-1 text-xs text-muted">{{ $t('misc.share.finishedAt', { time: finishedAt(view.finished_at) }) }}</p>
              </div>
              <BaseButton intent="secondary" @click="goLogin">{{ $t('misc.share.loginToView') }}</BaseButton>
            </div>
          </BaseCard>
          <BaseCard>
            <ReplyContent :message="view.message" />
          </BaseCard>
          <p class="text-xs text-muted">{{ $t('misc.share.onlyFinalReply') }}</p>
        </template>
        <BaseCard v-else-if="gone">
          <p role="alert" class="text-sm text-muted">{{ $t('misc.share.gone') }}</p>
          <div class="mt-4"><BaseButton intent="secondary" @click="goLogin">{{ $t('misc.share.backToLogin') }}</BaseButton></div>
        </BaseCard>
        <BaseCard v-else-if="error">
          <p role="alert" class="text-sm text-danger-600">{{ error }}</p>
          <div class="mt-4"><BaseButton intent="secondary" @click="load">{{ $t('common.button.retry') }}</BaseButton></div>
        </BaseCard>
      </div>
    </main>
    <AttachmentPreviewPanel v-if="isPreviewOpen" :attachment="previewAttachment" @close="closePreview" />
  </div>
</template>

<script setup lang="ts">
import { onBeforeUnmount, provide, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getDisplayLocale } from '@/i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import ReplyContent from '@/components/chat/ReplyContent.vue'
import AttachmentPreviewPanel from '@/components/AttachmentPreviewPanel.vue'
import { useAttachmentPreview } from '@/composables/useAttachmentPreview'
import { credentialGet } from '@/platform/credentialStore'
import { replyFileResolverKey } from '@/utils/replyResources'
import { taskResultShareFileUrl, TaskResultShareError, viewTaskResultShare, type TaskResultShareView } from '@/api/taskResultShare'

const route = useRoute(), router = useRouter()
const { t } = useI18n()
const view = ref<TaskResultShareView | null>(null)
const busy = ref(false), gone = ref(false), error = ref('')
const ticket = ref('')
const { previewAttachment, isPreviewOpen, closePreview } = useAttachmentPreview()
provide(replyFileResolverKey, (alias, download) => taskResultShareFileUrl(String(route.params.share_key), alias, ticket.value, download))
let request = 0
onBeforeUnmount(() => { request++; closePreview() })
watch(() => route.params.share_key, () => { closePreview(); view.value = null; ticket.value = ''; void load() }, { immediate: true })

function taskStatus(status: string) {
  const key = ({ active: 'misc.share.statusActive', paused: 'misc.share.statusPaused', completed: 'misc.share.statusCompleted', expired: 'misc.share.statusExpired' } as Record<string, string>)[status]
  return key ? t(key) : status
}

function finishedAt(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(getDisplayLocale())
}

function goLogin() {
  const tenant = view.value?.tenant_id
  const key = String(route.params.share_key)
  if (!tenant) { void router.push('/'); return }
  void router.push({ path: `/t/${encodeURIComponent(tenant)}/login`, query: { return_to: `/share/task-result/${key}` } })
}

async function load() {
  const current = ++request
  busy.value = true
  gone.value = false
  error.value = ''
  view.value = null
  try {
    const key = String(route.params.share_key)
    let result = await viewTaskResultShare(key)
    if (current !== request) return
    ticket.value = result.access_ticket
    view.value = result
    busy.value = false
    const token = credentialGet(`saas_token_${result.tenant_id}`)
    if (token) {
      try {
        result = await viewTaskResultShare(key, token, result.tenant_id)
        if (current !== request) return
        if (result.viewer_is_owner) {
          await router.replace({ path: `/t/${encodeURIComponent(result.tenant_id)}/tasks/${encodeURIComponent(result.task_id)}`,
            query: { runner_id: result.runner_id } })
          return
        }
        ticket.value = result.access_ticket
        view.value = result
      } catch (cause) {
        if (current !== request) return
        if (cause instanceof TaskResultShareError && cause.status === 404) throw cause
        // The public result remains readable when the optional identity check fails.
      }
    }
  } catch (cause) {
    if (current !== request) return
    gone.value = cause instanceof TaskResultShareError && cause.status === 404
    view.value = null
    ticket.value = ''
    if (!gone.value) error.value = cause instanceof Error ? cause.message : t('misc.share.loadFailed')
  } finally {
    if (current === request) busy.value = false
  }
}
</script>
