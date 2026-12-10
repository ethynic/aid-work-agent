<template>
  <!-- 简历详情「邀约信息」tab：邀约卡片列表 + 新增/编辑弹框（第④期） -->
  <div class="space-y-3">
    <!-- 工具行：新增入口 -->
    <div class="flex justify-end">
      <BaseButton size="sm" @click="openCreateModal">{{ $t('recruiting.invite.add') }}</BaseButton>
    </div>

    <div v-if="loading" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>

    <template v-else>
      <!-- 邀约卡片列表（created_at DESC，最新在上） -->
      <div
        v-for="inv in invitations"
        :key="inv.id"
        class="rounded-lg border border-default bg-white p-4"
      >
        <div class="flex items-start justify-between gap-2 mb-2">
          <div class="flex items-center gap-2 flex-wrap">
            <BaseBadge :intent="invitationStatusIntent(inv.status)">
              {{ inviteStatusLabel(inv.status) }}
            </BaseBadge>
            <span class="text-xs text-muted">{{ $t('recruiting.invite.initiatedAt', { date: formatDate(inv.created_at) }) }}</span>
          </div>
          <div class="flex items-center gap-2 flex-shrink-0">
            <BaseButton intent="secondary" size="sm" class="whitespace-nowrap text-xs" @click="openEditModal(inv)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton
              intent="danger-ghost"
              size="sm"
              :disabled="deletingInvite"
              class="whitespace-nowrap text-xs"
              @click="handleDelete(inv)"
            >{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </div>
        <div class="space-y-1">
          <div class="flex text-sm">
            <span class="text-muted w-20 flex-shrink-0">{{ $t('recruiting.invite.field.interviewAt') }}</span>
            <span class="text-default">{{ formatDateTime(inv.interview_at) }}</span>
          </div>
          <div class="flex text-sm">
            <span class="text-muted w-20 flex-shrink-0">{{ $t('recruiting.invite.field.interviewer') }}</span>
            <span class="text-default">{{ inv.interviewer || '-' }}</span>
          </div>
          <div class="flex text-sm">
            <span class="text-muted w-20 flex-shrink-0">{{ $t('recruiting.invite.field.method') }}</span>
            <span class="text-default">{{ inv.method || '-' }}</span>
          </div>
          <div v-if="inv.notes" class="flex text-sm">
            <span class="text-muted w-20 flex-shrink-0">{{ $t('recruiting.common.remark') }}</span>
            <span class="text-default break-all whitespace-pre-wrap">{{ inv.notes }}</span>
          </div>
        </div>
        <!-- 状态即时流转：下拉直接 PATCH 保存 -->
        <div class="mt-2 pt-2 border-t border-default flex items-center gap-2">
          <span class="text-xs text-muted">{{ $t('recruiting.invite.flowStatus') }}</span>
          <BaseSelect
            :model-value="inv.status"
            size="sm"
            class="w-32"
            :disabled="statusSavingId === inv.id"
            @update:model-value="status => handleStatusChange(inv, String(status))"
          >
            <option v-for="value in INVITATION_STATUS_KEYS" :key="value" :value="value">{{ inviteStatusLabel(value) }}</option>
          </BaseSelect>
          <span v-if="statusSavingId === inv.id" class="text-xs text-muted">{{ $t('common.state.saving') }}</span>
        </div>
      </div>
      <div v-if="!invitations.length" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">
        {{ $t('recruiting.invite.empty') }}
      </div>
    </template>

    <!-- ============== 企微通知留痕（单候选人推送时关联本简历，created_at DESC） ============== -->
    <div class="pt-2">
      <div class="text-sm font-semibold text-default mb-2">{{ $t('recruiting.invite.notify.title') }}</div>
      <div v-if="notifyLoading" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>
      <template v-else>
        <div
          v-for="log in notifyLogs"
          :key="log.id"
          class="rounded-lg border border-default bg-white p-4 mb-2"
        >
          <div class="flex items-center gap-2 flex-wrap mb-1.5">
            <BaseBadge :intent="log.kind === 'pre' ? 'info' : 'success'">
              {{ log.kind === 'pre' ? $t('recruiting.invite.notify.pre') : $t('recruiting.invite.notify.post') }}
            </BaseBadge>
            <BaseBadge :intent="log.status === 'sent' ? 'neutral' : 'danger'">
              {{ log.status === 'sent' ? $t('recruiting.invite.notify.sent') : $t('recruiting.invite.notify.failed') }}
            </BaseBadge>
            <span class="text-xs text-muted">{{ formatDateTime(log.created_at) }}</span>
          </div>
          <p class="text-sm text-muted leading-relaxed whitespace-pre-wrap break-all">{{ notifySummary(log.content) }}</p>
        </div>
        <div v-if="!notifyLogs.length" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">
          {{ $t('recruiting.invite.notify.empty') }}
        </div>
      </template>
    </div>

    <!-- ============== 新增/编辑邀约弹框 ============== -->
    <BaseModal v-model="showModal" :title="form.id ? $t('recruiting.invite.editTitle') : $t('recruiting.invite.addTitle')">
      <div class="space-y-4">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="form-label">{{ $t('recruiting.invite.field.interviewAt') }}</label>
            <input
              v-model="form.interview_at"
              type="datetime-local"
              class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500"
            />
          </div>
          <div>
            <label class="form-label">{{ $t('recruiting.invite.field.status') }}</label>
            <BaseSelect v-model="form.status">
              <option v-for="value in INVITATION_STATUS_KEYS" :key="value" :value="value">{{ inviteStatusLabel(value) }}</option>
            </BaseSelect>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="form-label">{{ $t('recruiting.invite.field.interviewer') }}</label>
            <BaseInput v-model="form.interviewer" :placeholder="$t('recruiting.invite.placeholder.interviewer')" />
          </div>
          <div>
            <label class="form-label">{{ $t('recruiting.invite.field.method') }}</label>
            <BaseInput v-model="form.method" :placeholder="$t('recruiting.invite.placeholder.method')" />
          </div>
        </div>
        <div>
          <label class="form-label">{{ $t('recruiting.common.remark') }}</label>
          <textarea
            v-model="form.notes"
            rows="3"
            class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500"
            :placeholder="$t('recruiting.invite.placeholder.notes')"
          />
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" :disabled="submitting" @click="showModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="submitting" @click="handleSubmit">
          {{ submitting ? $t('recruiting.common.submitting') : $t('common.button.save') }}
        </BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
/**
 * 简历详情「邀约信息」tab 子组件（第④期；2026-09-01 加删除 + 企微通知留痕区）。
 *
 * - 父组件 ResumeDetail 传 resumeId，tab 首次激活（v-if 挂载）时拉取列表
 * - 状态徽标：pending 绿（待推进）/ confirmed info / done success / noshow danger / cancelled neutral
 *   （invitationStatusIntent 共享自 recruitingDisplay，与简历状态徽标区分）
 * - 卡片上状态下拉即时 PATCH 保存（失败 toast，回滚显示）；编辑复用新增弹框回填；删除二次确认
 * - 底部「企微通知留痕」：单候选人推送面试通知时关联本简历的留痕（pre 事前知会 / done 事后通报）
 */
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import {
  listInvitations,
  createInvitation,
  updateInvitation,
  deleteInvitation,
  listResumeNotifyLogs,
  type Invitation,
  type NotifyLog,
} from '@/api/recruitingOperator'
import { formatDate, formatDateTime, invitationStatusIntent } from './recruitingDisplay'

const props = defineProps<{
  resumeId: number
}>()

const toast = useToast()
const { t } = useI18n()

// 邀约状态键（顺序即下拉顺序）；文案经 inviteStatusLabel 走 i18n（recruiting.invite.status.*）
const INVITATION_STATUS_KEYS: readonly string[] = ['pending', 'confirmed', 'done', 'noshow', 'cancelled']

/** 邀约状态标签（未知值原样返回） */
function inviteStatusLabel(status?: string | null): string {
  const key = String(status || '')
  return (INVITATION_STATUS_KEYS as readonly string[]).includes(key) ? t(`recruiting.invite.status.${key}`) : key
}

// ============== 列表加载 ==============

const invitations = ref<Invitation[]>([])
const loading = ref(true)

async function loadInvitations() {
  loading.value = true
  try {
    const res = await listInvitations(props.resumeId)
    if (res.success && res.data) {
      invitations.value = res.data.items
    } else {
      toast.error(res.error || t('recruiting.invite.error.loadFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.invite.error.loadError'))
  } finally {
    loading.value = false
  }
}

// ============== 新增/编辑弹框 ==============

const showModal = ref(false)
const submitting = ref(false)
const deletingInvite = ref(false)

interface InviteFormState {
  id: number
  /** datetime-local 原始值（YYYY-MM-DDTHH:mm，空串=未约时间） */
  interview_at: string
  interviewer: string
  method: string
  status: string
  notes: string
}

function emptyForm(): InviteFormState {
  return { id: 0, interview_at: '', interviewer: '', method: '', status: 'pending', notes: '' }
}

const form = ref<InviteFormState>(emptyForm())

function openCreateModal() {
  form.value = emptyForm()
  showModal.value = true
}

function openEditModal(inv: Invitation) {
  form.value = {
    id: inv.id,
    // datetime-local 需要秒；后端返回 ISO 带时区，截到分钟即可回填
    interview_at: inv.interview_at ? inv.interview_at.slice(0, 16) : '',
    interviewer: inv.interviewer || '',
    method: inv.method || '',
    status: String(inv.status),
    notes: inv.notes || '',
  }
  showModal.value = true
}

/**
 * datetime-local 值（YYYY-MM-DDTHH:mm）补秒转 ISO 后传后端。
 * 注意：清空时间必须返回空串（而非 undefined）——JSON.stringify 会丢弃 undefined 键，
 * 后端将「键缺失」解释为不修改，清空操作会静默失效；空串在后端语义为置 NULL。
 */
function buildInterviewAt(): string {
  const v = form.value.interview_at.trim()
  if (!v) return ''
  return v.length === 16 ? `${v}:00` : v
}

async function handleSubmit() {
  if (submitting.value) return
  submitting.value = true
  try {
    const interview_at = buildInterviewAt()
    if (form.value.id) {
      // 编辑：恒传全部字段（与弹框所见一致；面试时间清空 = 置空）
      const res = await updateInvitation(form.value.id, {
        interview_at,
        interviewer: form.value.interviewer.trim(),
        method: form.value.method.trim(),
        status: form.value.status,
        notes: form.value.notes.trim(),
      })
      if (res.success) {
        toast.success(t('recruiting.invite.toast.updated'))
        showModal.value = false
        await loadInvitations()
      } else {
        toast.error(res.error || t('recruiting.common.saveFailed'))
      }
    } else {
      // 新增：默认 pending；后端校验非法状态/时间格式转 400
      const res = await createInvitation(props.resumeId, {
        interview_at,
        interviewer: form.value.interviewer.trim() || undefined,
        method: form.value.method.trim() || undefined,
        status: form.value.status,
        notes: form.value.notes.trim() || undefined,
      })
      if (res.success) {
        toast.success(t('recruiting.invite.toast.created'))
        showModal.value = false
        await loadInvitations()
      } else {
        toast.error(res.error || t('recruiting.common.saveFailed'))
      }
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.saveError'))
  } finally {
    submitting.value = false
  }
}

// ============== 状态即时流转 ==============

const statusSavingId = ref<number | null>(null)

async function handleStatusChange(inv: Invitation, nextStatus: string) {
  if (nextStatus === inv.status) return
  statusSavingId.value = inv.id
  try {
    const res = await updateInvitation(inv.id, { status: nextStatus })
    if (res.success && res.data) {
      // 用后端返回的记录原地替换，保持列表顺序
      const idx = invitations.value.findIndex(i => i.id === inv.id)
      if (idx !== -1) invitations.value[idx] = res.data
      toast.success(t('recruiting.resume.toast.statusUpdated'))
    } else {
      toast.error(res.error || t('recruiting.common.statusUpdateFailed'))
      await loadInvitations() // 失败回滚显示
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.statusUpdateError'))
    await loadInvitations()
  } finally {
    statusSavingId.value = null
  }
}

// ============== 删除（误录入的邀约） ==============

async function handleDelete(inv: Invitation) {
  if (deletingInvite.value) return
  if (!confirm(t('recruiting.invite.confirm.delete'))) return
  deletingInvite.value = true
  try {
    const res = await deleteInvitation(inv.id)
    if (res.success) {
      toast.success(t('recruiting.invite.toast.deleted'))
      await loadInvitations()
    } else {
      toast.error(res.error || t('recruiting.common.deleteFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.deleteError'))
  } finally {
    deletingInvite.value = false
  }
}

// ============== 企微通知留痕（与列表同批拉取，失败不阻塞邀约卡片展示） ==============

const notifyLogs = ref<NotifyLog[]>([])
const notifyLoading = ref(true)

async function loadNotifyLogs() {
  notifyLoading.value = true
  try {
    const res = await listResumeNotifyLogs(props.resumeId)
    if (res.success && res.data) {
      notifyLogs.value = res.data.items
    } else {
      toast.error(res.error || t('recruiting.invite.error.loadNotifyFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.invite.error.loadNotifyError'))
  } finally {
    notifyLoading.value = false
  }
}

// content 摘要：群通知 markdown 全文较长，列表里只展示前 80 字
function notifySummary(content: string): string {
  return content.length > 80 ? `${content.slice(0, 80)}…` : content
}

onMounted(() => {
  loadInvitations()
  loadNotifyLogs()
})
</script>
