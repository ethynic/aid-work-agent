<template>
  <div>
    <div v-for="f in files" :key="f.key" class="mb-5 last:mb-0">
      <!-- 每个文件一组：文件名 + 校验汇总 + 重新选择（对照原型 stepCheck 的 wiz-section-head） -->
      <div class="flex items-center gap-2 flex-wrap mb-3.5">
        <svg class="w-5 h-5 text-muted shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 12h6m-6 3.75h3.75M6.75 21h10.5a2.25 2.25 0 0 0 2.25-2.25V9.75a2.25 2.25 0 0 0-2.25-2.25h-4.5A1.125 1.125 0 0 1 11.625 6.4v-.6a2.25 2.25 0 0 0-2.25-2.25H6.75A2.25 2.25 0 0 0 4.5 6v12.75A2.25 2.25 0 0 0 6.75 21z"/>
        </svg>
        <span class="font-medium text-default">{{ f.name }}</span>
        <span class="text-xs text-muted">{{ checkSummary(f) }}</span>
        <span class="flex-1"></span>
        <BaseButton intent="secondary" size="sm" :disabled="busy" data-test="rechoose-file" @click="emit('rechoose', f.key)">
          {{ $t('saasTenant.dataSource.wizard.rechooseFile') }}
        </BaseButton>
      </div>

      <div class="flex flex-col gap-3">
        <div
          v-for="s in f.sheets"
          :key="s.sheet_name"
          class="rounded-[10px] border overflow-hidden"
          :class="[
            s.verdict === 'ok' ? 'border-default bg-surface' : '',
            s.verdict === 'fixable' ? 'border-warning-300 bg-warning-50' : '',
            s.verdict === 'error' ? 'border-danger-200 bg-danger-50' : '',
            f.selected[s.sheet_name] ? '' : 'opacity-75',
          ]"
          :data-test="'sheet-card'"
          :data-sheet="s.sheet_name"
        >
          <div class="flex items-center gap-2.5 px-3.5 py-2.5">
            <input
              type="checkbox"
              class="table-checkbox shrink-0"
              :checked="!!f.selected[s.sheet_name]"
              :disabled="s.verdict === 'error'"
              :aria-label="$t('saasTenant.dataSource.wizard.importSheetAria', { name: s.sheet_name })"
              :data-test="'sheet-checkbox'"
              @change="toggleSheet(f, s.sheet_name)"
            >
            <span class="font-medium text-default">{{ s.sheet_name }}</span>
            <BaseBadge :intent="verdictIntent(s.verdict)" class="shrink-0" data-test="sheet-verdict">
              {{ verdictLabel(s.verdict) }}
            </BaseBadge>
            <span v-if="sheetCols(s) !== null" class="text-xs text-muted" data-test="sheet-meta">
              {{ $t('saasTenant.dataSource.wizard.sheetCols', { n: sheetCols(s) }) }}
            </span>
            <BaseButton intent="ghost" size="sm" class="ml-auto" :data-test="'sheet-toggle'" @click="toggleOpen(f, s.sheet_name)">
              {{ f.open[s.sheet_name] ? $t('saasTenant.dataSource.wizard.collapse') : $t('saasTenant.dataSource.wizard.expand') }}
            </BaseButton>
          </div>

          <div v-if="f.open[s.sheet_name]" class="px-3.5 pb-3 pl-[38px] flex flex-col gap-2.5 text-[13px]" data-test="sheet-body">
            <!-- 可导入：仅列自动换算提示 -->
            <template v-if="s.verdict === 'ok'">
              <ul class="flex flex-col gap-1 m-0 p-0 list-none">
                <li v-for="(w, i) in s.column_warnings" :key="i" class="text-muted">· {{ w }}{{ $t('saasTenant.dataSource.columnWarningSuffix') }}</li>
                <li v-if="!s.column_warnings?.length" class="text-muted">· {{ $t('saasTenant.dataSource.wizard.sheetOkEmpty') }}</li>
              </ul>
            </template>

            <!-- 无法导入：写明位置、后果和改法；默认不勾选且不可选 -->
            <template v-else-if="s.verdict === 'error'">
              <ul class="flex flex-col gap-1 m-0 p-0 list-none">
                <li v-for="(x, i) in s.issues" :key="i">· {{ x }}</li>
              </ul>
            </template>

            <!-- 需确认：问题说明 + 表头行可改 + 修复后预览 -->
            <template v-else>
              <ul class="flex flex-col gap-1 m-0 p-0 list-none">
                <li v-for="(x, i) in fixIssues(f, s)" :key="i">· {{ x }}</li>
              </ul>
              <div v-if="rawRows(s).length > 0" class="flex items-center gap-2.5 flex-wrap" data-test="header-row-picker">
                <span class="text-muted">{{ $t('saasTenant.dataSource.wizard.headerRowLabel') }}</span>
                <span class="inline-flex rounded-md border border-gray-300 overflow-hidden bg-surface" role="group" :aria-label="$t('saasTenant.dataSource.wizard.headerRowPickerAria')">
                  <button
                    v-for="(_, i) in rawRows(s).slice(0, MAX_HEADER_ROW)"
                    :key="i"
                    type="button"
                    class="inline-flex items-center h-7 px-2.5 text-xs border-r border-default last:border-r-0 cursor-pointer"
                    :class="headRow(f, s) === i + 1
                      ? 'bg-primary-600 text-white font-medium'
                      : (i + 1 < headRow(f, s) ? 'text-muted line-through hover:bg-surface-hover' : 'text-muted hover:bg-surface-hover')"
                    :data-test="'header-row-option'"
                    :data-row="i + 1"
                    @click="setHeaderRow(f, s, i + 1)"
                  >{{ $t('saasTenant.dataSource.wizard.headerRowOption', { n: i + 1 }) }}</button>
                </span>
              </div>
              <div>
                <div class="text-xs text-muted mb-1">{{ $t('saasTenant.dataSource.wizard.previewTitle') }}</div>
                <div class="table-scroll-wrapper">
                  <BaseTable :columns="previewColumns(s, headRow(f, s))" :data="previewRows(s, headRow(f, s))" row-key="__idx" table-fixed data-test="sheet-preview" />
                </div>
              </div>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import type { SheetValidation } from '@/api/dataSource'
import type { WizardFile } from './wizardTypes'

const { t } = useI18n()

defineProps<{
  /** 只显示需要确认（含全部无法导入）的文件；全部可导入的文件不在本步停留 */
  files: WizardFile[]
  /** 确认解析进行中：禁用重新选择等入口，防止中途改草稿 */
  busy: boolean
}>()

const emit = defineEmits<{
  /** 重新选择文件：带该文件 key，由向导移除并决定回①还是留在② */
  rechoose: [key: string]
}>()

// 表头行可选范围上限，与后端 UploadConfirmItem.header_row 上限一致（src/api/data_analysis.py，超过直接 422）
const MAX_HEADER_ROW = 10

function toggleSheet(f: WizardFile, name: string) {
  // 无法导入的表不可选（复选框已禁用，这里兜底键盘等路径）
  if (f.sheets.find(s => s.sheet_name === name)?.verdict === 'error') return
  f.selected[name] = !f.selected[name]
}

function toggleOpen(f: WizardFile, name: string) {
  f.open[name] = !f.open[name]
}

function headRow(f: WizardFile, s: SheetValidation): number {
  return f.headerRow[s.sheet_name] || s.header_row || 1
}

function setHeaderRow(f: WizardFile, s: SheetValidation, row: number) {
  f.headerRow[s.sheet_name] = row
  // 表头行变了，之前的解析结果失效：删缓存，让该工作表重新解析
  delete f.parsedSchemas[s.sheet_name]
}

/** 原始行数据；后端未返回 raw_rows 时回退用服务端 preview 拼（此时无表头行切换） */
function rawRows(s: SheetValidation): string[][] {
  if (s.raw_rows?.length) return s.raw_rows
  if (s.preview?.columns?.length) {
    return [s.preview.columns.map(c => c ?? ''), ...s.preview.rows.map(r => r.map(v => v ?? ''))]
  }
  return []
}

// 用户改了表头行时，说明文案随之变化（对照原型：新说明 + 合并单元格提示）
function fixIssues(f: WizardFile, s: SheetValidation): string[] {
  const head = headRow(f, s)
  if (!s.raw_rows?.length || head === (s.header_row || 1)) return s.issues
  return [
    t('saasTenant.dataSource.wizard.headerRowChangedIssue', { row: head, prev: head - 1 }),
    s.issues[1],
  ].filter(Boolean) as string[]
}

function sheetCols(s: SheetValidation): number | null {
  if (s.preview?.columns?.length) return s.preview.columns.length
  const header = rawRows(s)[(s.header_row || 1) - 1]
  return header?.length ? header.length : null
}

function verdictLabel(v: SheetValidation['verdict']): string {
  if (v === 'ok') return t('saasTenant.dataSource.wizard.verdictOk')
  if (v === 'fixable') return t('saasTenant.dataSource.wizard.verdictFixable')
  return t('saasTenant.dataSource.wizard.verdictError')
}

function verdictIntent(v: SheetValidation['verdict']): 'success' | 'warning' | 'danger' {
  if (v === 'ok') return 'success'
  if (v === 'fixable') return 'warning'
  return 'danger'
}

function checkSummary(f: WizardFile): string {
  const count = (v: SheetValidation['verdict']) => f.sheets.filter(s => s.verdict === v).length
  const parts = [
    count('ok') ? t('saasTenant.dataSource.wizard.summaryOk', { n: count('ok') }) : '',
    count('fixable') ? t('saasTenant.dataSource.wizard.summaryFixable', { n: count('fixable') }, count('fixable')) : '',
    count('error') ? t('saasTenant.dataSource.wizard.summaryError', { n: count('error') }) : '',
  ].filter(Boolean)
  return `${t('saasTenant.dataSource.wizard.sheetCount', { n: f.sheets.length }, f.sheets.length)} · ${parts.join('，')}`
}

// 预览：所选表头行作为表头，其后最多 3 行作为数据（对照原型）
function previewColumns(s: SheetValidation, head: number) {
  const header = rawRows(s)[head - 1] || []
  return header.map((c, i) => ({ key: 'c' + i, label: c || t('saasTenant.dataSource.colNameN', { n: i + 1 }) }))
}

function previewRows(s: SheetValidation, head: number) {
  return rawRows(s).slice(head, head + 3).map((row, idx) => {
    const obj: Record<string, any> = { __idx: idx }
    row.forEach((v, i) => { obj['c' + i] = v ?? '' })
    return obj
  })
}
</script>
