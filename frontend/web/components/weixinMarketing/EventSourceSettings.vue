<template>
  <!-- 事件源设置（P4-B）：列表（凭据掩码）+ 创建（internal/webhook）+ 轮换（确认 + 一次性明文） -->
  <div class="page-container p-5">
    <div class="page-content flex-1 flex flex-col min-h-0">
      <div class="page-toolbar">
        <div class="page-toolbar-left flex-wrap">
          <BaseSelect :model-value="typeFilter" size="sm" class="w-36" @update:model-value="onTypeFilter">
            <option value="">{{ $t('weixinMarketing.eventSource.allTypes') }}</option>
            <option value="webhook">webhook</option>
            <option value="internal">internal</option>
          </BaseSelect>
          <BaseButton size="sm" intent="secondary" :disabled="loading" @click="load">{{ $t('common.button.refresh') }}</BaseButton>
        </div>
        <div class="page-toolbar-right">
          <BaseButton size="sm" @click="openCreate">{{ $t('weixinMarketing.eventSource.add') }}</BaseButton>
        </div>
      </div>

      <div v-if="error && !items.length" class="page-content p-4">
        <p class="text-sm text-danger-600 mb-2">{{ error }}</p>
        <BaseButton size="sm" intent="secondary" @click="load">{{ $t('weixinMarketing.common.retry') }}</BaseButton>
      </div>

      <div v-else class="table-scroll-wrapper flex-1">
        <BaseTable :columns="columns" :data="items" row-key="id">
          <template #source_ref="{ row }">
            <span class="text-sm font-medium text-default" :title="row.source_ref">{{ row.source_ref }}</span>
          </template>
          <template #source_type="{ row }">
            <BaseBadge :intent="row.source_type === 'webhook' ? 'info' : 'neutral'">{{ row.source_type }}</BaseBadge>
          </template>
          <template #status="{ row }">
            <BaseBadge :intent="row.status === 'active' ? 'success' : 'warning'">
              {{ row.status === 'active' ? $t('weixinMarketing.eventSource.statusActive') : row.status }}
            </BaseBadge>
          </template>
          <template #allowed_event_types="{ row }">
            <span class="text-xs text-muted" :title="(row.allowed_event_types || []).join(', ')">
              {{ row.allowed_event_types && row.allowed_event_types.length ? row.allowed_event_types.join('、') : $t('weixinMarketing.eventSource.whitelistUnlimited') }}
            </span>
          </template>
          <template #keys="{ row }">
            <div class="flex items-center gap-1 flex-wrap justify-center">
              <BaseBadge
                v-for="key in row.keys"
                :key="key.key_id"
                :intent="key.status === 'active' ? 'success' : key.status === 'retiring' ? 'warning' : 'neutral'"
                :title="keyStatusHint(key.status)"
              >
                {{ key.key_id }} v{{ key.key_version }}
              </BaseBadge>
              <span v-if="!row.keys.length" class="text-xs text-muted">—</span>
            </div>
          </template>
          <template #created_at="{ row }">{{ formatDateTime(row.created_at) }}</template>
          <template #actions="{ row }">
            <div class="flex items-center justify-center gap-1 whitespace-nowrap">
              <BaseButton
                v-if="row.source_type === 'webhook'"
                size="sm"
                intent="ghost"
                :title="$t('weixinMarketing.eventSource.copyPathTitle')"
                @click="copyWebhookUrl(row as EventSourceItem)"
              >{{ $t('weixinMarketing.eventSource.pathBtn') }}</BaseButton>
              <BaseButton
                v-if="row.source_type === 'webhook'"
                size="sm"
                intent="ghost"
                :disabled="rotating === row.id"
                @click="askRotate(row as EventSourceItem)"
              >{{ rotating === row.id ? '...' : $t('weixinMarketing.eventSource.rotateBtn') }}</BaseButton>
            </div>
          </template>
          <template v-if="loading && !items.length" #empty>{{ $t('common.state.loading') }}</template>
          <template v-else-if="!items.length" #empty>
            {{ error ? $t('weixinMarketing.common.loadFailed') : $t('weixinMarketing.eventSource.emptyHint') }}
          </template>
        </BaseTable>
      </div>
    </div>

    <!-- 创建弹窗 -->
    <BaseModal :model-value="showCreate" :title="$t('weixinMarketing.eventSource.create.title')" size="sm" @update:model-value="v => (showCreate = v)">
      <form class="space-y-3" @submit.prevent="submitCreate">
        <label class="block">
          <span class="text-sm text-default">{{ $t('weixinMarketing.eventSource.create.type') }}</span>
          <BaseSelect v-model="createForm.source_type" size="sm" class="mt-1 w-full">
            <option value="webhook">{{ $t('weixinMarketing.eventSource.create.typeWebhook') }}</option>
            <option value="internal">{{ $t('weixinMarketing.eventSource.create.typeInternal') }}</option>
          </BaseSelect>
        </label>
        <label class="block">
          <span class="text-sm text-default">{{ $t('weixinMarketing.eventSource.create.sourceRef') }}</span>
          <BaseInput
            v-model="createForm.source_ref"
            size="sm"
            class="mt-1"
            :placeholder="$t('weixinMarketing.eventSource.create.sourceRefPlaceholder')"
            maxlength="128"
            required
          />
        </label>
        <label class="block">
          <span class="text-sm text-default">{{ $t('weixinMarketing.eventSource.create.allowedTypes') }}</span>
          <BaseInput
            v-model="createForm.allowedTypes"
            size="sm"
            class="mt-1"
            placeholder="order.completed, order.refunded"
          />
        </label>
        <p class="text-xs text-muted">
          {{ $t('weixinMarketing.eventSource.create.secretHint') }}
        </p>
        <div class="flex justify-end gap-2">
          <BaseButton size="sm" intent="secondary" type="button" :disabled="creating" @click="showCreate = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton size="sm" type="submit" :disabled="creating || !createForm.source_ref.trim()">
            {{ creating ? $t('weixinMarketing.eventSource.create.creating') : $t('weixinMarketing.eventSource.create.btn') }}
          </BaseButton>
        </div>
      </form>
    </BaseModal>

    <!-- 一次性密钥展示（创建/轮换） -->
    <BaseModal
      :model-value="!!secretReveal"
      :title="$t('weixinMarketing.eventSource.secret.title')"
      size="sm"
      @update:model-value="v => !v && (secretReveal = null)"
    >
      <div v-if="secretReveal" class="space-y-3" data-testid="secret-reveal">
        <p class="text-sm text-warning-700">
          {{ $t('weixinMarketing.eventSource.secret.warning') }}
        </p>
        <div class="rounded border border-default bg-canvas p-2 font-mono text-xs break-all">
          {{ secretReveal.secret }}
        </div>
        <div class="text-xs text-muted">{{ $t('weixinMarketing.eventSource.secret.keyIdLabel') }}{{ secretReveal.keyId }}</div>
        <div v-if="secretReveal.url" class="text-xs text-muted break-all">
          {{ $t('weixinMarketing.eventSource.secret.webhookPath', { url: secretReveal.url }) }}
        </div>
        <div class="flex justify-end gap-2">
          <BaseButton size="sm" intent="secondary" @click="copySecret">{{ $t('weixinMarketing.eventSource.secret.copyBtn') }}</BaseButton>
          <BaseButton size="sm" @click="secretReveal = null">{{ $t('weixinMarketing.eventSource.secret.savedClose') }}</BaseButton>
        </div>
      </div>
    </BaseModal>

    <!-- 轮换确认 -->
    <BaseModal :model-value="!!rotateTarget" :title="$t('weixinMarketing.eventSource.rotate.title')" size="sm" @update:model-value="v => !v && (rotateTarget = null)">
      <div v-if="rotateTarget" class="space-y-3">
        <p class="text-sm text-default">
          {{ $t('weixinMarketing.eventSource.rotate.desc', { ref: rotateTarget.source_ref }) }}
        </p>
        <p class="text-xs text-muted">{{ $t('weixinMarketing.eventSource.rotate.permissionHint') }}</p>
        <div class="flex justify-end gap-2">
          <BaseButton size="sm" intent="secondary" @click="rotateTarget = null">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton size="sm" intent="danger" :disabled="rotating === rotateTarget.id" @click="confirmRotate">
            {{ rotating === rotateTarget.id ? $t('weixinMarketing.eventSource.rotate.rotating') : $t('weixinMarketing.eventSource.rotate.confirm') }}
          </BaseButton>
        </div>
      </div>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import {
  createEventSource,
  listEventSources,
  rotateEventSourceKey,
  type EventSourceItem,
  type EventSourceType,
} from '@/api/weixinMarketing'
import { formatDateTime } from './weixinDisplay'

const toast = useToast()
const { t } = useI18n()

const loading = ref(false)
const error = ref('')
const items = ref<EventSourceItem[]>([])
const typeFilter = ref<'' | EventSourceType>('')

const showCreate = ref(false)
const creating = ref(false)
const createForm = ref({ source_type: 'webhook' as EventSourceType, source_ref: '', allowedTypes: '' })

const secretReveal = ref<{ secret: string; keyId: string; url?: string } | null>(null)
const rotateTarget = ref<EventSourceItem | null>(null)
const rotating = ref('')

const columns = computed(() => [
  { key: 'source_ref', label: t('weixinMarketing.eventSource.colSourceRef'), width: '18%' },
  { key: 'source_type', label: t('weixinMarketing.eventSource.colType'), width: '10%' },
  { key: 'status', label: t('weixinMarketing.common.state'), width: '10%' },
  { key: 'allowed_event_types', label: t('weixinMarketing.eventSource.colAllowedTypes'), width: '22%' },
  { key: 'keys', label: t('weixinMarketing.eventSource.colKeys'), width: '20%' },
  { key: 'created_at', label: t('weixinMarketing.common.createdAt'), width: '12%' },
  { key: 'actions', label: t('common.table.actions'), width: '8%' },
])

async function load() {
  loading.value = true
  error.value = ''
  try {
    const result = await listEventSources({ source_type: typeFilter.value })
    items.value = result.items
  } catch (e) {
    error.value = e instanceof Error ? e.message : t('weixinMarketing.eventSource.error.loadFailed')
  } finally {
    loading.value = false
  }
}

function onTypeFilter(value: string | number) {
  typeFilter.value = (value as '' | EventSourceType) || ''
  load()
}

function openCreate() {
  createForm.value = { source_type: 'webhook', source_ref: '', allowedTypes: '' }
  showCreate.value = true
}

async function submitCreate() {
  if (creating.value) return
  creating.value = true
  try {
    const allowed = createForm.value.allowedTypes
      .split(',')
      .map(s => s.trim())
      .filter(Boolean)
    const result = await createEventSource({
      source_ref: createForm.value.source_ref.trim(),
      source_type: createForm.value.source_type,
      allowed_event_types: allowed.length ? allowed : undefined,
    })
    showCreate.value = false
    if (result.secret) {
      secretReveal.value = {
        secret: result.secret,
        keyId: result.key_id || '',
        url: result.source.webhook_url,
      }
    } else {
      toast.success(t('weixinMarketing.eventSource.toastInternalCreated'))
    }
    await load()
  } catch (e) {
    toast.error(e instanceof Error ? e.message : t('weixinMarketing.eventSource.error.createFailed'))
  } finally {
    creating.value = false
  }
}

function askRotate(row: EventSourceItem) {
  rotateTarget.value = row
}

async function confirmRotate() {
  if (!rotateTarget.value || rotating.value) return
  rotating.value = rotateTarget.value.id
  try {
    const result = await rotateEventSourceKey(rotateTarget.value.id)
    rotateTarget.value = null
    secretReveal.value = {
      secret: result.secret,
      keyId: result.key_id,
      url: `/api/weixin-marketing/webhooks/${result.source_id}`,
    }
    await load()
  } catch (e) {
    toast.error(e instanceof Error ? e.message : t('weixinMarketing.eventSource.error.rotateFailed'))
  } finally {
    rotating.value = ''
  }
}

function copySecret() {
  if (!secretReveal.value) return
  navigator.clipboard?.writeText(secretReveal.value.secret).then(
    () => toast.success(t('weixinMarketing.common.copied')),
    () => toast.warning(t('weixinMarketing.common.copyFailed')),
  )
}

function keyStatusHint(status: string): string {
  if (status === 'active') return t('weixinMarketing.eventSource.keyHintActive')
  if (status === 'retiring') return t('weixinMarketing.eventSource.keyHintRetiring')
  return t('weixinMarketing.eventSource.keyHintRetired')
}

function copyWebhookUrl(row: EventSourceItem) {
  const url = row.webhook_url || `/api/weixin-marketing/webhooks/${row.id}`
  navigator.clipboard?.writeText(url).then(
    () => toast.success(t('weixinMarketing.common.copiedWith', { text: url })),
    () => toast.warning(t('weixinMarketing.common.copyFailed')),
  )
}

onMounted(load)
</script>
