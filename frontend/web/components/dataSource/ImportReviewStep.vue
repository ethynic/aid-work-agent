<template>
  <div class="flex flex-col gap-3.5 h-full min-h-0" data-test="review-step">
    <!-- 可用智能体：入库前设置一次，对整批新表生效；默认全部智能体，零操作 -->
    <div class="flex items-center gap-2 px-3 py-2 rounded-lg bg-surface-hover text-[13px] shrink-0">
      <span class="text-muted">{{ $t('saasTenant.dataSource.batchScopePrefix') }}</span>
      <span class="font-medium text-default" data-test="review-scope-label">{{ scopeLabel }}</span>
      <BaseButton v-if="canEditAgents" intent="ghost" size="sm" data-test="review-edit-agents" @click="emit('edit-agents')">
        {{ $t('saasTenant.dataSource.change') }}
      </BaseButton>
    </div>

    <div class="grid lg:grid-cols-[256px_1fr] gap-4 flex-1 min-h-0">
      <!-- 左列表：本批全部表与各自状态，入库时实时更新 -->
      <div class="flex flex-col gap-1.5 min-h-0 overflow-y-auto pr-0.5" data-test="review-list">
        <div class="flex items-center gap-1.5 flex-wrap px-1 pb-1.5 text-xs text-muted shrink-0" data-test="review-progress">
          <span>{{ progressText }}</span>
          <span v-if="existingCount > 0">{{ $t('saasTenant.dataSource.review.existingInBatch', { n: existingCount }) }}</span>
          <!-- 解析控制（对照原型 stop-parsing / reparse-all）：解析中可停止；停止后可继续 -->
          <span v-if="parsingCount > 0" class="ml-auto">
            <button type="button" class="text-primary-600 hover:underline cursor-pointer" data-test="review-stop-parsing" @click="emit('stop-parsing')">
              {{ $t('saasTenant.dataSource.review.stopParsing') }}
            </button>
          </span>
          <span v-else-if="stoppedCount > 0" class="ml-auto">
            <button type="button" class="text-primary-600 hover:underline cursor-pointer disabled:text-muted disabled:cursor-not-allowed" :disabled="parseBusy" data-test="review-resume-parsing" @click="emit('resume-parsing')">
              {{ $t('saasTenant.dataSource.review.resumeParsing') }}
            </button>
          </span>
        </div>
        <button
          v-for="it in items"
          :key="it.key"
          type="button"
          class="grid grid-cols-[14px_minmax(0,1fr)_auto] gap-x-2.5 gap-y-0.5 p-2.5 text-left border rounded-[10px] bg-surface cursor-pointer hover:bg-surface-hover"
          :class="[
            activeKey === it.key ? 'border-primary-500 bg-primary-50' : 'border-default',
            it.status === 'ready' && it.existing && it.existing.choice === 'skip' ? 'opacity-60' : '',
          ]"
          :data-test="'review-item'"
          :data-key="it.key"
          :data-status="it.status"
          @click="activeKey = it.key"
        >
          <span class="w-3.5 h-3.5 mt-[3px] rounded-full border-2 shrink-0" :class="dotClass(it.status)" aria-hidden="true"></span>
          <span class="font-medium text-default truncate min-w-0">{{ it.schema.table_name || $t('saasTenant.dataSource.review.unnamed') }}</span>
          <span class="shrink-0 whitespace-nowrap">
            <BaseBadge :intent="badgeFor(it).intent" data-test="review-item-badge">{{ badgeLabel(badgeFor(it).labelKey) }}</BaseBadge>
            <span v-if="badgeFor(it).extraKey" class="text-xs text-muted ml-1">{{ badgeLabel(badgeFor(it).extraKey!) }}</span>
          </span>
          <span class="col-span-2 text-xs text-muted truncate min-w-0" data-test="review-item-meta">{{ itemMeta(it) }}</span>
        </button>
      </div>

      <!-- 右详情：选中表的字段 -->
      <div class="flex flex-col gap-3.5 min-h-0 overflow-y-auto p-4 rounded-xl border border-default bg-surface" data-test="review-detail">
        <template v-if="active">
          <div class="flex items-center gap-2 shrink-0">
            <span class="text-sm font-semibold text-default">{{ $t('saasTenant.dataSource.review.detailTitle') }}</span>
            <span class="ml-auto text-xs text-muted truncate" data-test="review-detail-source">{{ $t('saasTenant.dataSource.review.detailSource', { label: active.sourceLabel }) }}</span>
          </div>

          <!-- 解析中：骨架屏 -->
          <div v-if="active.status === 'parsing'" class="flex flex-col gap-2.5 py-7 shrink-0">
            <div class="h-3 rounded bg-gray-100 w-[38%] animate-pulse"></div>
            <div class="h-3 rounded bg-gray-100 w-[92%] animate-pulse"></div>
            <div class="h-3 rounded bg-gray-100 w-[70%] animate-pulse"></div>
            <div class="h-3 rounded bg-gray-100 w-[84%] animate-pulse"></div>
            <div class="text-xs text-muted mt-1">{{ $t('saasTenant.dataSource.review.parsingHint') }}</div>
          </div>

          <div v-else-if="active.status === 'stopped'" class="flex items-center gap-3 py-7 text-sm text-muted shrink-0">
            <span>{{ $t('saasTenant.dataSource.review.stoppedHint') }}</span>
            <span v-if="active.error" class="text-danger-700" data-test="review-stopped-error">{{ active.error }}</span>
            <BaseButton intent="secondary" size="sm" :disabled="parseBusy" data-test="review-reparse" @click="emit('reparse', active.key)">
              {{ $t('saasTenant.dataSource.review.reparseItem') }}
            </BaseButton>
          </div>

          <div v-else-if="active.status === 'skipped'" class="flex items-center gap-3 py-7 text-sm text-muted shrink-0">
            {{ $t('saasTenant.dataSource.review.skippedHint') }}
            <BaseButton intent="secondary" size="sm" data-test="review-restore" @click="toggleSkip(active)">
              {{ $t('saasTenant.dataSource.review.restoreItem') }}
            </BaseButton>
          </div>

          <!-- 失败：原因 + 重试 -->
          <div v-else-if="active.status === 'failed'" class="flex flex-col items-start gap-2 px-4 py-3.5 rounded-lg bg-danger-50 border border-danger-200 shrink-0" data-test="review-error-box">
            <span class="font-medium text-default">{{ $t('saasTenant.dataSource.review.failedTitle') }}</span>
            <div class="text-sm text-danger-700" data-test="review-error-text">{{ active.error }}</div>
            <BaseButton intent="secondary" size="sm" :disabled="retryingKey !== null" data-test="review-retry" @click="retryItem(active.key)">
              {{ $t('saasTenant.dataSource.review.retry') }}
            </BaseButton>
          </div>

          <div v-else-if="active.status !== 'ready'" class="flex flex-col gap-1.5 py-7 text-sm text-muted shrink-0" data-test="review-result-note">
            <span>{{ active.status === 'saving'
              ? $t('saasTenant.dataSource.review.savingHint')
              : active.status === 'updated'
                ? $t('saasTenant.dataSource.review.updatedHint')
                : $t('saasTenant.dataSource.review.savedHint') }}</span>
            <span class="text-xs">{{ itemMeta(active) }}</span>
          </div>

          <!-- 待审核：已存在选择 + 表名/描述 + 字段表 -->
          <template v-else>
            <div v-if="active.existing" class="flex flex-col gap-2 p-3 rounded-lg bg-warning-50 border border-warning-100 text-[13px] shrink-0" data-test="existing-box">
              <!-- 标题带导入时间与现有字段数（展示信息取到才显示，对照原型 existingBoxHtml） -->
              <div class="font-medium text-default">
                {{ active.existing.importedAt != null && active.existing.registeredCols != null
                  ? $t('saasTenant.dataSource.review.existingTitleFull', { time: active.existing.importedAt, n: active.existing.registeredCols }, active.existing.registeredCols ?? 0)
                  : $t('saasTenant.dataSource.review.existingTitle') }}
              </div>
              <div v-if="active.existing.sourceMissing" class="text-xs text-warning-700" data-test="existing-source-missing">
                {{ $t('saasTenant.dataSource.review.existingSourceMissing') }}
              </div>
              <div class="flex items-center gap-5 flex-wrap">
                <label class="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="radio"
                    name="existing-choice"
                    class="accent-primary-600"
                    :checked="active.existing.choice === 'skip'"
                    data-test="existing-choice-skip"
                    @change="setExistingChoice(active.key, 'skip')"
                  >
                  {{ $t('saasTenant.dataSource.review.existingChoiceSkip') }}
                </label>
                <label class="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="radio"
                    name="existing-choice"
                    class="accent-primary-600"
                    :checked="active.existing.choice === 'update'"
                    data-test="existing-choice-update"
                    @change="setExistingChoice(active.key, 'update')"
                  >
                  {{ $t('saasTenant.dataSource.review.existingChoiceUpdate') }}
                </label>
              </div>
              <template v-if="active.existing.choice === 'update'">
                <div class="text-xs text-muted" data-test="existing-update-hint">
                  {{ $t('saasTenant.dataSource.review.existingUpdateHint') }}
                </div>
                <!-- 差异表：字段｜变化，本次上传新增的字段标出（对照原型 diff-table） -->
                <div class="rounded-md border border-warning-100 bg-surface" data-test="existing-diff-table">
                  <table class="w-full text-[13px]">
                    <thead>
                      <tr class="text-left text-muted border-b border-default">
                        <th class="px-3 py-1.5 font-normal">{{ $t('saasTenant.dataSource.review.diffColField') }}</th>
                        <th class="px-3 py-1.5 font-normal w-[120px]">{{ $t('saasTenant.dataSource.review.diffColChange') }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="c in keptColumns(active)" :key="c.name" class="border-b border-default last:border-b-0">
                        <td class="px-3 py-1.5 font-mono text-gray-700">{{ c.name }}</td>
                        <td class="px-3 py-1.5">
                          <span
                            v-if="active.existing!.newColumns?.includes(c.name)"
                            class="inline-flex items-center px-1.5 py-0.5 rounded bg-success-50 text-success-700 text-xs"
                            data-test="diff-new-column"
                          >{{ $t('saasTenant.dataSource.review.diffNewColumn') }}</span>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </template>
            </div>

            <div class="grid md:grid-cols-2 gap-3.5 shrink-0">
              <div class="flex flex-col gap-1">
                <label class="text-sm text-muted">{{ $t('saasTenant.dataSource.labelTableName') }} <span class="text-danger-500 ml-0.5">*</span></label>
                <BaseInput
                  :model-value="active.schema.table_name"
                  :state="tableNameErrorKey === active.key ? 'error' : 'default'"
                  :readonly="existingSkip"
                  :aria-label="$t('saasTenant.dataSource.review.tableNameAria')"
                  data-test="review-table-name"
                  @update:model-value="setTableName(active.key, $event as string)"
                />
              </div>
              <div class="flex flex-col gap-1">
                <label class="text-sm text-muted">{{ $t('saasTenant.dataSource.labelDescription') }}</label>
                <BaseInput
                  :model-value="active.schema.description"
                  :readonly="existingSkip"
                  :aria-label="$t('saasTenant.dataSource.review.tableDescAria')"
                  data-test="review-desc"
                  @update:model-value="setDescription(active.key, $event as string)"
                />
              </div>
            </div>

            <!-- 选「跳过」的已存在表不改任何内容 -->
            <template v-if="!existingSkip">
              <div class="flex items-center gap-2 shrink-0">
                <span class="text-sm font-semibold text-default" data-test="fields-title">{{ $t('saasTenant.dataSource.review.fieldsTitle', { n: detailRows.length }) }}</span>
                <span class="text-xs text-muted">{{ helpText }}</span>
              </div>

              <!-- 已删除字段：列在字段表上方，可逐个撤销或全部恢复 -->
              <div v-if="active.removedColumns.length > 0" class="px-2.5 py-2 rounded-md bg-warning-50 border border-warning-100 text-xs text-warning-800 shrink-0" data-test="excluded-note">
                <div class="flex items-center gap-3">
                  <span>{{ $t('saasTenant.dataSource.review.excludedNote', { n: active.removedColumns.length }) }}</span>
                  <BaseButton
                    v-if="active.removedColumns.length > 1"
                    intent="ghost"
                    size="sm"
                    data-test="col-restore-all"
                    @click="restoreAllColumns(active.key)"
                  >{{ $t('saasTenant.dataSource.review.restoreAll') }}</BaseButton>
                </div>
                <div class="flex flex-wrap gap-2 mt-2">
                  <span
                    v-for="c in active.removedColumns"
                    :key="c.name"
                    class="inline-flex items-center gap-1 py-0.5 pl-2.5 pr-1 rounded-md bg-danger-50 border border-danger-200 font-mono text-xs text-gray-700"
                  >
                    <s>{{ c.name }}</s>
                    <button
                      type="button"
                      class="px-2 py-0.5 rounded bg-surface border border-default text-xs text-gray-700 hover:border-primary-500 hover:text-primary-600 cursor-pointer"
                      :aria-label="$t('saasTenant.dataSource.review.restoreColAria', { name: c.name })"
                      :data-test="'col-restore'"
                      :data-col="c.name"
                      @click="restoreColumn(active.key, c.name)"
                    >{{ $t('saasTenant.dataSource.review.undo') }}</button>
                  </span>
                </div>
              </div>

              <div class="table-scroll-wrapper shrink-0">
                <BaseTable :columns="detailColumns" :data="detailRows" row-key="name" table-fixed data-test="review-columns">
                  <template #del_header><span></span></template>
                  <!-- 字段表最前面：普通字段是删除图标，主键/外键是锁（悬浮写明原因） -->
                  <template #del="{ row }">
                    <button
                      v-if="!row.isKey"
                      type="button"
                      class="w-6 h-6 inline-flex items-center justify-center rounded text-gray-400 hover:text-danger-600 hover:bg-danger-50 cursor-pointer"
                      :aria-label="$t('saasTenant.dataSource.review.deleteColAria', { name: row.name })"
                      :title="$t('saasTenant.dataSource.review.deleteColTitle')"
                      :data-test="'col-delete'"
                      :data-col="row.name"
                      @click="removeColumn(row as DetailColumnRow)"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"/>
                      </svg>
                    </button>
                    <span
                      v-else
                      role="img"
                      class="w-6 h-6 inline-flex items-center justify-center text-gray-300"
                      :title="row.keyLockTitle"
                      :aria-label="row.keyLockAria"
                      :data-test="'col-lock'"
                    >
                      <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 1 0-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 0 0 2.25-2.25v-6.75a2.25 2.25 0 0 0-2.25-2.25H6.75a2.25 2.25 0 0 0-2.25 2.25v6.75a2.25 2.25 0 0 0 2.25 2.25Z"/>
                      </svg>
                    </span>
                  </template>
                  <template #name="{ row }">
                    <div class="flex items-center gap-1.5 min-w-0">
                      <span class="font-medium text-default truncate" :title="row.name">{{ row.name }}</span>
                      <BaseBadge v-if="row.isPrimaryKey" intent="info" size="sm">{{ $t('saasTenant.dataSource.review.pkTag') }}</BaseBadge>
                      <BaseBadge v-else-if="row.isForeignKey" intent="info" size="sm">{{ $t('saasTenant.dataSource.review.fkTag') }}</BaseBadge>
                    </div>
                  </template>
                  <template #semantic_name="{ row }">
                    <div>
                      <BaseInput
                        :model-value="row.semantic_name"
                        size="sm"
                        :aria-label="$t('saasTenant.dataSource.review.semanticNameAria', { name: row.name })"
                        :data-test="'semantic-input'"
                        @update:model-value="onSemanticInput(row as DetailColumnRow, $event as string)"
                      />
                      <!-- 依据提示：只有按样例值推断与保留原始列名两种；用户改过后消失（不入库） -->
                      <div
                        v-if="row.semSource === 'sample'"
                        class="mt-0.5 text-xs leading-4 text-warning-700 [overflow-wrap:anywhere]"
                        :title="$t('saasTenant.dataSource.review.semSampleTitle')"
                        data-test="sem-hint"
                      >{{ $t('saasTenant.dataSource.review.semSample') }}</div>
                      <div
                        v-else-if="row.semSource === 'none'"
                        class="mt-0.5 text-xs leading-4 text-gray-400 [overflow-wrap:anywhere]"
                        :title="$t('saasTenant.dataSource.review.semNoneTitle')"
                        data-test="sem-hint"
                      >{{ $t('saasTenant.dataSource.review.semNone') }}</div>
                    </div>
                  </template>
                  <template #data_type="{ row }">
                    <BaseSelect
                      :model-value="row.data_type"
                      size="sm"
                      :aria-label="$t('saasTenant.dataSource.review.dataTypeAria', { name: row.name })"
                      :data-test="'type-select'"
                      @update:model-value="onTypeChange(row as DetailColumnRow, $event as string)"
                    >
                      <option v-for="dt in dataTypes" :key="dt.value" :value="dt.value">{{ dt.label }}</option>
                    </BaseSelect>
                  </template>
                  <template #description="{ row }">
                    <BaseInput
                      :model-value="row.description"
                      size="sm"
                      :aria-label="$t('saasTenant.dataSource.review.descriptionAria', { name: row.name })"
                      :data-test="'description-input'"
                      @update:model-value="onColumnDescription(row as DetailColumnRow, $event as string)"
                    />
                  </template>
                  <!-- 枚举值：单元格只占一行；没有值是「+ 添加」，有值显示第一个和「等 N 个」，悬浮列出全部 -->
                  <template #enum_values="{ row }">
                    <div class="flex items-center h-8">
                      <button
                        type="button"
                        class="inline-flex items-center gap-1.5 min-w-0 max-w-full h-7 px-1.5 rounded-md text-left cursor-pointer"
                        :class="row.enum_values.length > 0
                          ? 'border border-transparent hover:border-primary-300 hover:bg-primary-50'
                          : 'border border-dashed border-gray-300 text-gray-400 text-xs hover:border-primary-300 hover:bg-transparent hover:text-primary-600'"
                        :title="row.enumTitle || undefined"
                        :aria-label="row.enum_values.length > 0
                          ? $t('saasTenant.dataSource.review.enum.editAria', { name: row.name, n: row.enum_values.length })
                          : $t('saasTenant.dataSource.review.enum.addAria', { name: row.name })"
                        :data-test="'enum-cell'"
                        :data-col="row.name"
                        @click="openEnum(row as DetailColumnRow)"
                      >
                        <template v-if="row.enum_values.length > 0">
                          <span class="inline-flex items-center gap-0.5 max-w-[90px] h-5 px-1 rounded bg-gray-50 border border-gray-200 text-xs whitespace-nowrap">
                            <b class="font-semibold text-gray-800">{{ row.firstValue.value }}</b>
                            <span v-if="row.firstValue.label" class="truncate text-gray-700">{{ row.firstValue.label }}</span>
                          </span>
                          <span v-if="row.enum_values.length > 1" class="shrink-0 text-xs text-muted whitespace-nowrap">
                            {{ $t('saasTenant.dataSource.review.enumMore', { n: row.enum_values.length }) }}
                          </span>
                        </template>
                        <template v-else>+ {{ $t('saasTenant.dataSource.review.enum.add') }}</template>
                      </button>
                    </div>
                  </template>
                  <template #sample_values="{ row }">
                    <div class="flex flex-col gap-0.5 text-xs text-muted" data-test="sample-cell">
                      <span
                        v-for="(v, i) in row.sample_values.slice(0, 2)"
                        :key="i"
                        class="max-w-[180px] truncate"
                        :title="v"
                      >{{ v }}</span>
                      <span v-if="row.sample_values.length === 0">-</span>
                    </div>
                  </template>
                </BaseTable>
              </div>
            </template>
          </template>
        </template>
        <div v-else class="text-sm text-muted py-7">{{ $t('saasTenant.dataSource.review.noReviewable') }}</div>
      </div>
    </div>

    <!-- 底部动作条：上一步在左（入库进行中禁用）；逐张可跳过；入库时显示停止（正在保存的那张等它结束） -->
    <div class="flex items-center gap-3 shrink-0">
      <BaseButton
        intent="secondary"
        :disabled="saving"
        data-test="review-back"
        @click="emit('back')"
      >{{ $t('saasTenant.dataSource.wizard.prev') }}</BaseButton>
      <span class="flex-1"></span>
      <BaseButton
        v-if="saving"
        intent="secondary"
        data-test="review-stop"
        @click="stopRequested = true"
      >{{ $t('saasTenant.dataSource.review.stopSave') }}</BaseButton>
      <BaseButton
        v-else
        intent="secondary"
        :disabled="!active || (active.status !== 'ready' && active.status !== 'skipped')"
        data-test="review-skip"
        @click="active && toggleSkip(active)"
      >{{ active?.status === 'skipped'
        ? $t('saasTenant.dataSource.review.restoreItem')
        : $t('saasTenant.dataSource.review.skipItem') }}</BaseButton>
      <BaseButton
        :disabled="saving || savableCount === 0"
        data-test="review-save-all"
        @click="runSaveQueue"
      >{{ saving
        ? $t('saasTenant.dataSource.review.savingBusy')
        : $t('saasTenant.dataSource.review.confirmSave', { n: savableCount }, savableCount) }}</BaseButton>
    </div>

    <EnumValueModal
      v-model="enumOpen"
      :values="enumValues"
      :column-name="enumColumnName"
      @save="onEnumSave"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import type { ReviewItem } from './reviewTypes'
import {
  badgeFor,
  columnKeyFlags,
  enumDisplayText,
  findEmptyTableName,
  isSettled,
  keptColumns,
  mergeRestoredColumns,
  parseEnumEntry,
  persistReviewItem,
  savableItems,
  semanticNameSource,
  agentScopeSummary,
  type EnumEntry,
} from './reviewHelpers'
import EnumValueModal from './EnumValueModal.vue'

const props = withDefaults(defineProps<{
  /** v-model:items：组件内任何修改都 emit 新数组 */
  items: ReviewItem[]
  /** 空数组=全部智能体；入库前对整批新表设置一次，随每张新表保存提交 */
  allowedAgentIds?: string[]
  /** 智能体 ID → 显示名（左上摘要展示用；解析不到回落 ID） */
  agentName?: (id: string) => string | undefined
  /** 解析循环进行中（向导传入）：继续解析 / 重新解析按钮禁用，保证同一时刻只有一个循环 */
  parseBusy?: boolean
  /** 是否允许编辑可用智能体名单（false 时不显示「更改」，摘要仍展示）；页面传角色判断 */
  canEditAgents?: boolean
  /** 保存队列空闲（队尾或在途那张落定）时回调；向导已关闭时父组件据此补发刷新 */
  onQueueIdle?: () => void
}>(), {
  allowedAgentIds: () => [],
  agentName: undefined,
  parseBusy: false,
  canEditAgents: true,
})

const emit = defineEmits<{
  'update:items': [items: ReviewItem[]]
  /** 保存流程结束且全部表已到终态：payload 为最终 items，父组件据此切到 ④ */
  finished: [items: ReviewItem[]]
  /** 用户点「更改」可用智能体：父组件打开现有范围弹框后再更新 allowedAgentIds */
  'edit-agents': []
  /** 列表头「停止解析」：父组件停止解析循环（正在解析的那张等它返回） */
  'stop-parsing': []
  /** 列表头「继续解析」：父组件对全部未解析项重新按顺序解析 */
  'resume-parsing': []
  /** 未解析项的「重新解析」：只重解析这一张 */
  reparse: [key: string]
  /** 动作条「上一步」：父组件丢弃本批并回到上一步 */
  back: []
}>()

const { t, locale } = useI18n()
const toast = useToast()

// ===== 选中与编辑 =====

// 默认选中第一张可操作的表
const activeKey = ref<string | null>(props.items.find(it => it.status === 'ready')?.key ?? props.items[0]?.key ?? null)
const tableNameErrorKey = ref<string | null>(null)

const active = computed(() => props.items.find(it => it.key === activeKey.value) || null)
const existingSkip = computed(() => !!active.value?.existing && active.value.existing.choice === 'skip')

const scopeLabel = computed(() => agentScopeSummary(props.allowedAgentIds, props.agentName, t('saasTenant.dataSource.allAgents')))
const savableCount = computed(() => savableItems(props.items).length)

const parsingCount = computed(() => props.items.filter(it => it.status === 'parsing').length)
const stoppedCount = computed(() => props.items.filter(it => it.status === 'stopped').length)
const existingCount = computed(() => props.items.filter(it => !!it.existing && it.status === 'ready').length)

const progressText = computed(() => {
  const n = props.items.length
  if (parsingCount.value > 0) return t('saasTenant.dataSource.review.progressParsing', { n, m: parsingCount.value }, n)
  if (stoppedCount.value > 0) return t('saasTenant.dataSource.review.progressStopped', { n, m: stoppedCount.value }, n)
  return t('saasTenant.dataSource.review.progressDone', { n }, n)
})

const helpText = computed(() => active.value?.sourceType === 'database'
  ? t('saasTenant.dataSource.review.helpDb')
  : t('saasTenant.dataSource.review.helpFile'))

const dataTypes = computed(() => [
  { value: 'text', label: t('saasTenant.dataSource.dataType.text') },
  { value: 'integer', label: t('saasTenant.dataSource.dataType.integer') },
  { value: 'decimal', label: t('saasTenant.dataSource.dataType.decimal') },
  { value: 'date', label: t('saasTenant.dataSource.dataType.date') },
  { value: 'boolean', label: t('saasTenant.dataSource.dataType.boolean') },
])

function dotClass(status: ReviewItem['status']): string {
  if (status === 'saved' || status === 'updated') return 'border-success-600 bg-success-600'
  if (status === 'failed') return 'border-danger-600 bg-danger-600'
  if (status === 'parsing') return 'border-primary-300 border-t-primary-600 animate-spin'
  return 'border-gray-300'
}

function badgeLabel(labelKey: string): string {
  return t(`saasTenant.dataSource.review.${labelKey}`)
}

/** 左列表副标题：短来源名 · N 字段（删 M）；没有 listLabel 时回落到完整 sourceLabel */
function itemMeta(it: ReviewItem): string {
  const kept = keptColumns(it).length
  let meta = `${it.listLabel ?? it.sourceLabel} · ${t('saasTenant.dataSource.review.fieldsCount', { n: kept }, kept)}`
  if (it.removedColumns.length > 0) meta += t('saasTenant.dataSource.review.fieldsRemoved', { n: it.removedColumns.length })
  return meta
}

/** 任何修改都 emit 新数组（浅拷贝路径上的每一层） */
function patchItem(key: string, mutate: (draft: ReviewItem) => void) {
  emit('update:items', props.items.map((it) => {
    if (it.key !== key) return it
    const draft: ReviewItem = {
      ...it,
      schema: { ...it.schema, columns: [...it.schema.columns] },
      removedColumns: [...it.removedColumns],
      editedColumns: [...it.editedColumns],
    }
    mutate(draft)
    return draft
  }))
}

function patchColumn(key: string, colName: string, mutate: (draft: ReviewItem, col: ReviewItem['schema']['columns'][number]) => void) {
  patchItem(key, (draft) => {
    const col = draft.schema.columns.find(c => c.name === colName)
    if (col) mutate(draft, col)
  })
}

function setTableName(key: string, value: string) {
  patchItem(key, (draft) => { draft.schema.table_name = value })
  if (tableNameErrorKey.value === key && value.trim()) tableNameErrorKey.value = null
}

function setDescription(key: string, value: string) {
  patchItem(key, (draft) => { draft.schema.description = value })
}

function setSemanticName(key: string, colName: string, value: string) {
  patchColumn(key, colName, (draft, col) => {
    col.semantic_name = value
    // 用户改过的语义名称不再标推断依据（editedColumns 仅审核展示，不入库）
    if (!draft.editedColumns.includes(colName)) draft.editedColumns.push(colName)
  })
}

function setDataType(key: string, colName: string, value: string) {
  patchColumn(key, colName, (_draft, col) => { col.data_type = value })
}

function setColumnDescription(key: string, colName: string, value: string) {
  patchColumn(key, colName, (_draft, col) => { col.description = value })
}

// 字段表行内编辑入口：以当前选中的表为目标
function onSemanticInput(row: DetailColumnRow, value: string) {
  if (!active.value) return
  setSemanticName(active.value.key, row.name, value)
}

function onTypeChange(row: DetailColumnRow, value: string) {
  if (!active.value) return
  setDataType(active.value.key, row.name, value)
}

function onColumnDescription(row: DetailColumnRow, value: string) {
  if (!active.value) return
  setColumnDescription(active.value.key, row.name, value)
}

function setEnumValues(key: string, colName: string, values: string[]) {
  patchColumn(key, colName, (_draft, col) => { col.enum_values = values })
}

function setExistingChoice(key: string, choice: 'skip' | 'update') {
  patchItem(key, (draft) => {
    if (draft.existing) draft.existing.choice = choice
  })
}

/** 逐张跳过 / 恢复 */
function toggleSkip(item: ReviewItem) {
  if (item.status !== 'ready' && item.status !== 'skipped') return
  patchItem(item.key, (draft) => { draft.status = draft.status === 'skipped' ? 'ready' : 'skipped' })
}

// ===== 字段表 =====

interface DetailColumnRow {
  name: string
  semantic_name: string
  data_type: string
  description: string
  enum_values: string[]
  sample_values: string[]
  isPrimaryKey: boolean
  isForeignKey: boolean
  isKey: boolean
  keyLockTitle: string
  keyLockAria: string
  semSource: 'comment' | 'header' | 'sample' | 'none' | null
  enumTitle: string
  firstValue: EnumEntry
}

const detailRows = computed<DetailColumnRow[]>(() => {
  const it = active.value
  if (!it) return []
  return keptColumns(it).map((c) => {
    const flags = columnKeyFlags(it, c.name)
    const enumValues = c.enum_values ?? []
    return {
      name: c.name,
      semantic_name: c.semantic_name,
      data_type: c.data_type,
      description: c.description,
      enum_values: enumValues,
      sample_values: c.sample_values ?? [],
      isPrimaryKey: flags.isPrimaryKey,
      isForeignKey: flags.isForeignKey,
      isKey: flags.isPrimaryKey || flags.isForeignKey,
      keyLockTitle: flags.isPrimaryKey
        ? t('saasTenant.dataSource.review.lockedPkTitle')
        : t('saasTenant.dataSource.review.lockedFkTitle'),
      keyLockAria: t('saasTenant.dataSource.review.lockedAria', {
        tag: flags.isPrimaryKey ? t('saasTenant.dataSource.review.pkTag') : t('saasTenant.dataSource.review.fkTag'),
      }),
      semSource: semanticNameSource(it, c.name),
      enumTitle: enumValues.map(enumDisplayText).join('\n'),
      firstValue: parseEnumEntry(enumValues[0] ?? ''),
    }
  })
})

// 英文租户下语义名称与枚举含义更长，这两列放宽（对照原型 is-en）
const isEn = computed(() => locale.value === 'en')
const detailColumns = computed<TableColumn[]>(() => {
  const cols: TableColumn[] = []
  // 删除图标只对数据库表显示（主键、外键在对应行显示为锁）
  if (active.value?.sourceType === 'database') cols.push({ key: 'del', label: '', width: '36px', tooltip: () => undefined })
  cols.push(
    { key: 'name', label: t('saasTenant.dataSource.col.originalName'), width: '150px', tooltip: (row: Record<string, any>) => row.name },
    { key: 'semantic_name', label: t('saasTenant.dataSource.col.semanticName'), width: isEn.value ? '150px' : '120px', tooltip: () => undefined },
    { key: 'data_type', label: t('saasTenant.dataSource.review.colType'), width: isEn.value ? '132px' : '104px', tooltip: () => undefined },
    // 英文语义名称/类型更长，说明列给固定宽度；中文保持自适应（空间不足由外层横向滚动）
    { key: 'description', label: t('saasTenant.dataSource.review.colDesc'), width: isEn.value ? '240px' : undefined, tooltip: () => undefined },
    { key: 'enum_values', label: t('saasTenant.dataSource.col.enumValues'), width: isEn.value ? '150px' : '140px', tooltip: () => undefined },
    { key: 'sample_values', label: t('saasTenant.dataSource.review.colSample'), width: '96px', tooltip: () => undefined },
  )
  return cols
})

/** 删除字段（仅数据库来源，主键/外键不可删）：该行立即消失，可撤销；保存时只提交保留的字段 */
function removeColumn(row: DetailColumnRow) {
  if (!active.value) return
  patchItem(active.value.key, (draft) => {
    const col = draft.schema.columns.find(c => c.name === row.name)
    if (!col) return
    draft.schema.columns = draft.schema.columns.filter(c => c.name !== row.name)
    draft.removedColumns.push({ ...col })
  })
}

function restoreColumn(key: string, colName: string) {
  patchItem(key, (draft) => {
    const idx = draft.removedColumns.findIndex(c => c.name === colName)
    if (idx < 0) return
    const [col] = draft.removedColumns.splice(idx, 1)
    // 放回原始位置：按 source_meta.columns 的原始顺序，插在原始顺序在其后的第一个保留字段之前
    const originalOrder = draft.schema.source_meta?.columns.map(c => c.name) ?? []
    const colIdx = originalOrder.indexOf(colName)
    let at = draft.schema.columns.length
    if (colIdx >= 0) {
      const nextIdx = draft.schema.columns.findIndex(c => originalOrder.indexOf(c.name) > colIdx)
      if (nextIdx >= 0) at = nextIdx
    }
    draft.schema.columns.splice(at, 0, col)
  })
}

function restoreAllColumns(key: string) {
  patchItem(key, (draft) => {
    draft.schema.columns = mergeRestoredColumns(draft)
    draft.removedColumns = []
  })
}

// ===== 枚举值小弹窗 =====

const enumTarget = ref<{ itemKey: string; colName: string } | null>(null)

const enumOpen = computed({
  get: () => enumTarget.value !== null,
  set: (v: boolean) => { if (!v) enumTarget.value = null },
})

const enumValues = computed(() => {
  const target = enumTarget.value
  if (!target) return []
  return props.items.find(i => i.key === target.itemKey)
    ?.schema.columns.find(c => c.name === target.colName)?.enum_values ?? []
})

const enumColumnName = computed(() => {
  const target = enumTarget.value
  if (!target) return ''
  const col = props.items.find(i => i.key === target.itemKey)
    ?.schema.columns.find(c => c.name === target.colName)
  return col ? `${col.semantic_name || col.name}（${col.name}）` : target.colName
})

function openEnum(row: DetailColumnRow) {
  if (!active.value) return
  enumTarget.value = { itemKey: active.value.key, colName: row.name }
}

function onEnumSave(values: string[]) {
  const target = enumTarget.value
  if (!target) return
  setEnumValues(target.itemKey, target.colName, values)
  enumTarget.value = null
}

// ===== 确认入库：按顺序逐表保存，可跳过、可停止、失败可重试 =====

const saving = ref(false)
const stopRequested = ref(false)
const retryingKey = ref<string | null>(null)
const saveQueueRan = ref(false)
const finishedEmitted = ref(false)

// 向导关闭会把本组件卸载：不再保存下一张，正在保存的那张等它结束；
// 卸载后 emit 会被 Vue 丢弃，在途那张落库只能经 onQueueIdle 回调通知父组件补发刷新
onBeforeUnmount(() => { stopRequested.value = true })

/** 确认入库入口：先拦表名为空的待入库表，停在当前表并标红 */
async function runSaveQueue() {
  if (saving.value || savableCount.value === 0) return
  const bad = findEmptyTableName(props.items)
  if (bad) {
    activeKey.value = bad.key
    tableNameErrorKey.value = bad.key
    toast.error(t('saasTenant.dataSource.review.tableNameRequired'))
    return
  }
  saving.value = true
  stopRequested.value = false
  saveQueueRan.value = true
  try {
    for (const item of savableItems(props.items)) {
      if (stopRequested.value) break
      activeKey.value = item.key
      await saveOne(item.key)
    }
  } finally {
    saving.value = false
    maybeEmitFinished()
    props.onQueueIdle?.()
  }
}

/**
 * 单张表入库（③ 的批量与重试、④ 的失败重试共用 persistReviewItem）：
 * 进行中的显示「入库中」，完成的显示「已入库」/「已更新」，失败记录原因。
 * 服务端判重命中（existing === true）没有写入：标为已存在并回到待审核，
 * 让用户选择跳过或更新字段，不计入成功。
 */
async function saveOne(key: string): Promise<boolean> {
  const item = props.items.find(i => i.key === key)
  if (!item) return false
  patchItem(key, (draft) => { draft.status = 'saving'; draft.error = '' })
  try {
    const outcome = await persistReviewItem(item, props.allowedAgentIds)
    patchItem(key, (draft) => {
      draft.error = ''
      if (outcome.result === 'existing') {
        draft.existing = { docId: outcome.docId ?? 0, choice: 'skip' }
        draft.status = 'ready'
      } else {
        draft.status = outcome.result
        draft.docId = outcome.docId
      }
    })
    if (outcome.result === 'existing') {
      toast.warning(t('saasTenant.dataSource.review.existingDuplicateToast'))
    }
    return outcome.result !== 'existing'
  } catch (e: any) {
    patchItem(key, (draft) => { draft.status = 'failed'; draft.error = e?.message || t('saasTenant.dataSource.msg.saveFailed') })
    return false
  }
}

async function retryItem(key: string) {
  if (retryingKey.value !== null) return
  retryingKey.value = key
  try {
    await saveOne(key)
    if (props.items.find(i => i.key === key)?.status !== 'failed') {
      toast.success(t('saasTenant.dataSource.review.retrySuccess'))
    }
  } finally {
    retryingKey.value = null
    maybeEmitFinished()
    props.onQueueIdle?.()
  }
}

/** 全部落定后通知父组件切到 ④（解析中的表等父组件更新 items 后由 watch 补发） */
function maybeEmitFinished() {
  if (finishedEmitted.value || !saveQueueRan.value) return
  if (!props.items.every(isSettled)) return
  finishedEmitted.value = true
  emit('finished', props.items)
}

watch(() => props.items, (items) => {
  // 空 items 挂载后审核项才到达（上一步→下一步重新进入③，idle 文件等重新上传后才建项）时补选：
  // activeKey 为 null 或已不在列表里时按默认规则重选（第一张 ready 的表，否则第一张）；
  // 用户已选中且仍存在的项不动
  if (activeKey.value === null || !items.some(it => it.key === activeKey.value)) {
    activeKey.value = items.find(it => it.status === 'ready')?.key ?? items[0]?.key ?? null
  }
  maybeEmitFinished()
})
</script>
