<template>
  <!-- 简历详情「沟通记录」tab：时间线列表 + 补录弹框（第④期） -->
  <div class="space-y-3">
    <!-- 工具行：补录入口 -->
    <div class="flex justify-end">
      <BaseButton size="sm" @click="openCreateModal">{{ $t('recruiting.comm.add') }}</BaseButton>
    </div>

    <div v-if="loading" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>

    <template v-else>
      <!-- 时间线列表（created_at DESC，最新在上） -->
      <div
        v-for="log in logs"
        :key="log.id"
        class="rounded-lg border border-default bg-white p-4"
      >
        <div class="flex items-start justify-between gap-2 mb-1.5">
          <div class="flex items-center gap-2 flex-wrap">
            <BaseBadge :intent="log.direction === 'out' ? 'info' : 'success'">
              {{ commDirectionLabel(log.direction) }}
            </BaseBadge>
            <BaseBadge intent="neutral">{{ commChannelLabel(log.channel) }}</BaseBadge>
            <span class="text-xs text-muted">{{ formatDate(log.created_at) }}</span>
            <span v-if="log.user_id" class="text-xs text-muted">{{ $t('recruiting.comm.operator', { user: log.user_id }) }}</span>
          </div>
          <BaseButton
            intent="danger-ghost"
            size="sm"
            :disabled="deletingLog"
            class="whitespace-nowrap text-xs flex-shrink-0"
            @click="handleDelete(log)"
          >{{ $t('common.button.delete') }}</BaseButton>
        </div>
        <p class="text-sm text-default leading-relaxed whitespace-pre-wrap break-all">{{ log.content }}</p>
      </div>
      <div v-if="!logs.length" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">
        {{ $t('recruiting.comm.empty') }}
      </div>
    </template>

    <!-- ============== 补录沟通弹框 ============== -->
    <BaseModal v-model="showModal" :title="$t('recruiting.comm.add')">
      <div class="space-y-4">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="form-label">{{ $t('recruiting.comm.field.direction') }} <span class="form-required">*</span></label>
            <BaseSelect v-model="form.direction">
              <option v-for="value in COMM_DIRECTION_KEYS" :key="value" :value="value">{{ commDirectionLabel(value) }}</option>
            </BaseSelect>
          </div>
          <div>
            <label class="form-label">{{ $t('recruiting.comm.field.channel') }}</label>
            <BaseSelect v-model="form.channel">
              <option v-for="value in COMM_CHANNEL_KEYS" :key="value" :value="value">{{ commChannelLabel(value) }}</option>
            </BaseSelect>
          </div>
        </div>
        <div>
          <label class="form-label">{{ $t('recruiting.comm.field.content') }} <span class="form-required">*</span></label>
          <textarea
            v-model="form.content"
            rows="6"
            class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500"
            :placeholder="$t('recruiting.comm.placeholder.content')"
          />
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" :disabled="submitting" @click="showModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="!canSubmit || submitting" @click="handleSubmit">
          {{ submitting ? $t('recruiting.common.submitting') : $t('common.button.save') }}
        </BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
/**
 * 简历详情「沟通记录」tab 子组件（第④期）。
 *
 * - 父组件 ResumeDetail 传 resumeId，tab 首次激活（v-if 挂载）时拉取列表
 * - 方向徽标：out 发出=info 蓝 / in 收到=success 绿；渠道徽标统一 neutral
 */
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import {
  listCommLogs,
  createCommLog,
  deleteCommLog,
  type CommLog,
} from '@/api/recruitingOperator'
import { formatDate } from './recruitingDisplay'

const props = defineProps<{
  resumeId: number
}>()

const toast = useToast()
const { t } = useI18n()

// 沟通方向/渠道键（顺序即下拉顺序）；文案走 i18n（recruiting.comm.direction.* / channel.*）
const COMM_DIRECTION_KEYS: readonly string[] = ['out', 'in']
const COMM_CHANNEL_KEYS: readonly string[] = ['boss', 'wecom', 'phone', 'other']

/** 方向/渠道标签（未知值原样返回） */
function commDirectionLabel(direction?: string | null): string {
  const key = String(direction || '')
  return (COMM_DIRECTION_KEYS as readonly string[]).includes(key) ? t(`recruiting.comm.direction.${key}`) : key
}
function commChannelLabel(channel?: string | null): string {
  const key = String(channel || '')
  return (COMM_CHANNEL_KEYS as readonly string[]).includes(key) ? t(`recruiting.comm.channel.${key}`) : key
}

// ============== 列表加载 ==============

const logs = ref<CommLog[]>([])
const loading = ref(true)

async function loadLogs() {
  loading.value = true
  try {
    const res = await listCommLogs(props.resumeId)
    if (res.success && res.data) {
      logs.value = res.data.items
    } else {
      toast.error(res.error || t('recruiting.comm.error.loadFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.comm.error.loadError'))
  } finally {
    loading.value = false
  }
}

// ============== 补录弹框 ==============

const showModal = ref(false)
const submitting = ref(false)
const deletingLog = ref(false)
const form = ref<{ direction: string; channel: string; content: string }>({
  direction: 'out',
  channel: 'boss',
  content: '',
})

const canSubmit = computed(() => form.value.content.trim().length > 0)

function openCreateModal() {
  form.value = { direction: 'out', channel: 'boss', content: '' }
  showModal.value = true
}

async function handleSubmit() {
  if (submitting.value) return
  if (!canSubmit.value) return
  submitting.value = true
  try {
    const res = await createCommLog(props.resumeId, {
      direction: form.value.direction,
      channel: form.value.channel,
      content: form.value.content.trim(),
    })
    if (res.success) {
      toast.success(t('recruiting.comm.toast.saved'))
      showModal.value = false
      await loadLogs()
    } else {
      toast.error(res.error || t('recruiting.common.saveFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.saveError'))
  } finally {
    submitting.value = false
  }
}

// ============== 删除 ==============

async function handleDelete(log: CommLog) {
  if (deletingLog.value) return
  if (!confirm(t('recruiting.comm.confirm.delete'))) return
  deletingLog.value = true
  try {
    const res = await deleteCommLog(log.id)
    if (res.success) {
      toast.success(t('recruiting.comm.toast.deleted'))
      await loadLogs()
    } else {
      toast.error(res.error || t('recruiting.common.deleteFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.deleteError'))
  } finally {
    deletingLog.value = false
  }
}

onMounted(() => {
  loadLogs()
})
</script>
