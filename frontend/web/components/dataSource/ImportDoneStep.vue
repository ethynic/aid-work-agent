<template>
  <div class="flex flex-col gap-4" data-test="done-step">
    <!-- 结果汇总：新入库、更新、跳过、失败 -->
    <div class="flex items-start gap-3.5 px-4 py-4 rounded-xl bg-success-50 border border-success-100" data-test="done-hero">
      <div class="flex items-center justify-center w-10 h-10 rounded-full bg-success-100 text-success-700 text-xl shrink-0" aria-hidden="true">✓</div>
      <div class="min-w-0">
        <div class="font-medium text-default" data-test="done-title">{{ failed > 0 ? $t('saasTenant.dataSource.done.titleWithFailed') : $t('saasTenant.dataSource.done.title') }}</div>
        <div class="flex flex-wrap gap-x-5 gap-y-1 mt-1 text-[13px] text-muted" data-test="done-stats">
          <span><b class="text-default text-base font-semibold mr-1">{{ summary.saved }}</b>{{ $t('saasTenant.dataSource.done.statSaved') }}</span>
          <span><b class="text-default text-base font-semibold mr-1">{{ summary.updated }}</b>{{ $t('saasTenant.dataSource.done.statUpdated') }}</span>
          <span><b class="text-default text-base font-semibold mr-1">{{ summary.skipped }}</b>{{ $t('saasTenant.dataSource.done.statSkipped') }}</span>
          <span><b class="text-default text-base font-semibold mr-1" data-test="done-failed-count">{{ summary.failed }}</b>{{ $t('saasTenant.dataSource.done.statFailed') }}</span>
        </div>
      </div>
    </div>

    <!-- 逐表结果；失败项可只重试该项 -->
    <div class="table-scroll-wrapper">
      <BaseTable :columns="resultColumns" :data="items" row-key="key" data-test="done-table">
        <template #table_name="{ row }">
          <span class="font-medium text-default" data-test="done-table-name">{{ row.schema.table_name || $t('saasTenant.dataSource.review.unnamed') }}</span>
        </template>
        <template #source="{ row }">
          <span class="text-muted text-[13px]">{{ row.sourceLabel }}</span>
        </template>
        <template #result="{ row }">
          <div class="flex items-center gap-2 flex-wrap">
            <BaseBadge :intent="badgeFor(row as ReviewItem).intent" data-test="done-result-badge">{{ badgeLabel(badgeFor(row as ReviewItem).labelKey) }}</BaseBadge>
            <template v-if="row.status === 'failed'">
              <span class="text-xs text-danger-700 truncate max-w-[220px]" :title="row.error">{{ row.error }}</span>
              <BaseButton
                intent="ghost"
                size="sm"
                :disabled="retryingKey !== null"
                :data-test="'done-retry'"
                :data-key="row.key"
                @click="retryItem(row as ReviewItem)"
              >{{ $t('saasTenant.dataSource.review.retry') }}</BaseButton>
            </template>
          </div>
        </template>
      </BaseTable>
    </div>

    <div v-if="hasSaved || needRelations" class="text-sm font-semibold text-default">{{ $t('saasTenant.dataSource.done.nextTitle') }}</div>
    <div class="flex flex-col gap-2.5">
      <!-- 下一步：可用智能体（打开现有范围弹框）；只引导本批新入库的表，没有就不显示 -->
      <div v-if="hasSaved" class="flex items-center gap-3 px-3.5 py-3 rounded-[10px] border border-default bg-surface" data-test="done-next-agents">
        <span class="flex items-center justify-center w-10 h-10 rounded-[10px] bg-primary-50 text-primary-600 shrink-0" aria-hidden="true">
          <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M15 19.128a9.38 9.38 0 0 0 2.625.372 9.337 9.337 0 0 0 4.121-.952 4.125 4.125 0 0 0-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 0 1 8.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0 1 11.964-3.07M12 6.375a3.375 3.375 0 1 1-6.75 0 3.375 3.375 0 0 1 6.75 0Zm8.25 2.25a2.625 2.625 0 1 1-5.25 0 2.625 2.625 0 0 1 5.25 0Z"/>
          </svg>
        </span>
        <div class="flex-1 min-w-0">
          <div class="font-medium text-default">{{ $t('saasTenant.dataSource.done.nextAgentsTitle') }}</div>
          <div class="text-xs text-muted mt-0.5">{{ nextAgentsDesc }}</div>
        </div>
        <BaseButton v-if="canEditAgents" intent="secondary" size="sm" :disabled="!scopeTarget" data-test="done-edit-agents" @click="scopeTarget && emit('edit-agents', scopeTarget)">
          {{ $t('saasTenant.dataSource.done.nextAgentsBtn') }}
        </BaseButton>
      </div>

      <!-- 下一步：关联关系（本批两张以上新入库的表时显示；父组件只推断本批） -->
      <div v-if="needRelations" class="flex items-center gap-3 px-3.5 py-3 rounded-[10px] border border-default bg-surface" data-test="done-next-relations">
        <span class="flex items-center justify-center w-10 h-10 rounded-[10px] bg-primary-50 text-primary-600 shrink-0" aria-hidden="true">
          <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 5.625c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125"/>
          </svg>
        </span>
        <div class="flex-1 min-w-0">
          <div class="font-medium text-default">{{ $t('saasTenant.dataSource.done.nextRelationsTitle') }}</div>
          <div class="text-xs text-muted mt-0.5">{{ $t('saasTenant.dataSource.done.nextRelationsDesc') }}</div>
        </div>
        <BaseButton intent="secondary" size="sm" data-test="done-infer-relations" @click="emit('infer-relations')">
          {{ $t('saasTenant.dataSource.done.nextRelationsBtn') }}
        </BaseButton>
      </div>
    </div>

    <div class="flex justify-end">
      <BaseButton data-test="done-close" @click="emit('close')">{{ $t('saasTenant.dataSource.done.finish') }}</BaseButton>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import type { ReviewItem } from './reviewTypes'
import {
  badgeFor,
  hasEnoughForRelations,
  persistReviewItem,
  summarizeReview,
} from './reviewHelpers'

const props = withDefaults(defineProps<{
  /** v-model:items：重试成功后 emit 新数组 */
  items: ReviewItem[]
  /** 本批新表可用智能体（空数组=全部智能体），用于下一步描述文案 */
  allowedAgentIds?: string[]
  /** 智能体 ID → 显示名（解析不到回落 ID） */
  agentName?: (id: string) => string | undefined
  /** 是否允许编辑可用智能体名单（false 时不显示「设置」，行本身仍展示）；页面传角色判断 */
  canEditAgents?: boolean
}>(), {
  allowedAgentIds: () => [],
  agentName: undefined,
  canEditAgents: true,
})

const emit = defineEmits<{
  'update:items': [items: ReviewItem[]]
  /** 打开现有可用智能体范围弹框；payload 为本批新入库的代表性表 */
  'edit-agents': [item: ReviewItem]
  /** 父组件打开关联关系弹框并只推断本批 */
  'infer-relations': []
  close: []
}>()

const { t } = useI18n()
const toast = useToast()

const summary = computed(() => summarizeReview(props.items))
const failed = computed(() => summary.value.failed)
const needRelations = computed(() => hasEnoughForRelations(props.items))
/** ④ 只引导本批新入库（saved）的表：只有已更新/已跳过表时整行不显示，避免覆盖已登记名单或发出无 id 请求 */
const hasSaved = computed(() => props.items.some(it => it.status === 'saved'))

// 「设置」的打开目标：本批第一张带文档 id 的新入库表（入库记录在 item.docId）
const scopeTarget = computed(() =>
  props.items.find(it => it.status === 'saved' && it.docId != null)
  ?? null)

const nextAgentsDesc = computed(() => {
  const n = summary.value.saved
  return props.allowedAgentIds.length > 0
    ? t('saasTenant.dataSource.done.nextAgentsSpecified', { n }, n)
    : t('saasTenant.dataSource.done.nextAgentsAll', { n }, n)
})

const resultColumns = computed<TableColumn[]>(() => [
  { key: 'table_name', label: t('saasTenant.dataSource.done.colTable'), width: '200px', tooltip: (row: Record<string, any>) => row.schema.table_name || undefined },
  { key: 'source', label: t('saasTenant.dataSource.done.colSource'), tooltip: () => undefined },
  { key: 'result', label: t('saasTenant.dataSource.done.colResult'), width: '300px', tooltip: () => undefined },
])

function badgeLabel(labelKey: string): string {
  return t(`saasTenant.dataSource.review.${labelKey}`)
}

/** 重试失败项：只重试这一张，成功后汇总随之更新 */
const retryingKey = ref<string | null>(null)

async function retryItem(item: ReviewItem) {
  if (retryingKey.value !== null) return
  retryingKey.value = item.key
  emit('update:items', props.items.map(it => it.key === item.key ? { ...it, status: 'saving' as const, error: '' } : it))
  try {
    const outcome = await persistReviewItem(item, props.allowedAgentIds)
    emit('update:items', props.items.map(it => {
      if (it.key !== item.key) return it
      if (outcome.result === 'existing') {
        // 服务端判重命中、没有写入：④ 没有字段编辑界面，按跳过落定并记录已存在信息
        return { ...it, status: 'skipped' as const, error: '', existing: { docId: outcome.docId ?? 0, choice: 'skip' as const } }
      }
      return { ...it, status: outcome.result, error: '', docId: outcome.docId }
    }))
    if (outcome.result === 'existing') {
      toast.warning(t('saasTenant.dataSource.review.existingDuplicateToast'))
    } else {
      toast.success(t('saasTenant.dataSource.review.retrySuccess'))
    }
  } catch (e: any) {
    emit('update:items', props.items.map(it => it.key === item.key ? { ...it, status: 'failed' as const, error: e?.message || t('saasTenant.dataSource.msg.saveFailed') } : it))
  } finally {
    retryingKey.value = null
  }
}
</script>
