<template>
  <div :class="$attrs.class">
    <div class="flex items-center gap-2 flex-wrap rounded-lg px-4 py-3 text-[13px] bg-info-50 border border-info-100">
      <span class="font-semibold text-default shrink-0">{{ $t('saasTenant.dataSource.wizard.fmtTitle') }}</span>
      <span class="text-default min-w-0">{{ $t('saasTenant.dataSource.wizard.fmtContract') }}</span>
      <button
        type="button"
        class="text-primary-600 hover:underline text-sm cursor-pointer shrink-0"
        data-test="toggle-example"
        @click="open = !open"
      >{{ open ? $t('saasTenant.dataSource.wizard.hideExample') : $t('saasTenant.dataSource.wizard.viewExample') }}</button>
      <button
        type="button"
        class="text-primary-600 hover:underline text-sm cursor-pointer shrink-0"
        data-test="download-template"
        @click="downloadTemplate"
      >{{ $t('saasTenant.dataSource.wizard.downloadTemplate') }}</button>
    </div>

    <!-- 正确示例展开区：左列可导入示例，右列需确认 / 无法导入说明（对照原型 fmt-example） -->
    <div v-if="open" class="grid md:grid-cols-2 gap-4 p-4 mt-3 rounded-lg border border-default bg-surface" data-test="fmt-example">
      <div class="flex flex-col gap-2 min-w-0">
        <div class="font-medium text-success-700">{{ $t('saasTenant.dataSource.wizard.exampleOkTitle') }}</div>
        <div class="table-scroll-wrapper">
          <BaseTable :columns="exampleColumns" :data="exampleRows" row-key="__idx" table-fixed />
        </div>
        <div class="text-xs text-muted">{{ $t('saasTenant.dataSource.wizard.exampleOkDesc') }}</div>
      </div>
      <div class="flex flex-col gap-2 min-w-0">
        <div class="font-medium text-warning-700">{{ $t('saasTenant.dataSource.wizard.exampleFixableTitle') }}</div>
        <div class="text-xs text-muted">{{ $t('saasTenant.dataSource.wizard.exampleFixableDesc') }}</div>
        <div class="font-medium text-danger-700 mt-2">{{ $t('saasTenant.dataSource.wizard.exampleErrorTitle') }}</div>
        <div class="text-xs text-muted">{{ $t('saasTenant.dataSource.wizard.exampleErrorDesc') }}</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseTable from '@/components/ui/BaseTable.vue'

const { t } = useI18n()

const open = ref(false)

// 示例表：与模板 CSV 内容一致（模板按当前语言生成，含 UTF-8 BOM）
const exampleColumns = computed(() => [
  { key: 'c0', label: t('saasTenant.dataSource.wizard.exampleCol1') },
  { key: 'c1', label: t('saasTenant.dataSource.wizard.exampleCol2') },
  { key: 'c2', label: t('saasTenant.dataSource.wizard.exampleCol3') },
])

const exampleRows = computed(() => [
  { __idx: 0, c0: t('saasTenant.dataSource.wizard.exampleRow1'), c1: '120', c2: '5,860.00' },
  { __idx: 1, c0: t('saasTenant.dataSource.wizard.exampleRow2'), c1: '48', c2: '6,120.00' },
])

function downloadTemplate() {
  const csv = [
    [
      t('saasTenant.dataSource.wizard.exampleCol1'),
      t('saasTenant.dataSource.wizard.exampleCol2'),
      t('saasTenant.dataSource.wizard.exampleCol3'),
    ].join(','),
    `${t('saasTenant.dataSource.wizard.exampleRow1')},120,"5,860.00"`,
    `${t('saasTenant.dataSource.wizard.exampleRow2')},48,"6,120.00"`,
  ].join('\r\n')
  // UTF-8 BOM：保证 Excel 直接打开不乱码
  const blob = new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = t('saasTenant.dataSource.wizard.templateFileName')
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
</script>
