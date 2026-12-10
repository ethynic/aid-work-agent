<template>
  <div :class="slots.wrapper()">
    <table :class="[slots.table(), tableFixed ? 'table-fixed' : '']" :style="tableStyle">
      <thead :class="slots.thead()">
        <tr>
          <th
            v-for="col in columns"
            :key="col.key"
            :class="slots.th()"
            :style="[
              col.width ? { width: col.width } : undefined,
              col.minWidth ? { minWidth: col.minWidth } : (!col.width ? { minWidth: DEFAULT_MIN_COL_WIDTH } : undefined),
              col.thAlign ? { textAlign: col.thAlign } : undefined
            ]"
          >
            <slot :name="col.key + '_header'" :row="null" :index="-1">
              {{ col.label }}
            </slot>
          </th>
        </tr>
      </thead>
      <tbody :class="slots.tbody()">
        <tr v-if="data.length === 0">
          <td :colspan="columns.length" :class="slots.empty()">
            <slot name="empty">{{ $t('common.state.empty') }}</slot>
          </td>
        </tr>
        <tr
          v-for="(row, index) in data"
          :key="rowKey ? row[rowKey] : index"
          :class="[slots.tr({ stripe: getStripeClass(index) }), onRowClick ? 'cursor-pointer' : '']"
          @click="onRowClick?.(row)"
        >
          <td
            v-for="col in columns"
            :key="col.key"
            :class="slots.td()"
            :style="[
              col.tdAlign ? { textAlign: col.tdAlign } : undefined
            ]"
            :title="getCellTitle(row, col)"
          >
            <slot :name="col.key" :row="row" :index="index">
              {{ row[col.key] }}
            </slot>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { table } from '@/variants/table'

export interface TableColumn {
  key: string
  label: string
  width?: string
  minWidth?: string
  thAlign?: 'left' | 'center' | 'right'
  tdAlign?: 'left' | 'center' | 'right'
  /** 自定义悬停提示内容，不填则取 row[col.key] */
  tooltip?: string | ((row: Record<string, any>) => string | undefined)
}

const props = defineProps<{
  columns: TableColumn[]
  data: Record<string, any>[]
  rowKey?: string
  /** 行点击回调，传入当前行数据 */
  onRowClick?: (row: Record<string, any>) => void
  /** 固定表格布局（table-layout: fixed），列宽完全由 columns 定义决定，不受单元格内容撑开。
   *  用于含 line-clamp / 长文本的表格，避免 Chrome 自动布局下列宽被内容挤爆 */
  tableFixed?: boolean
}>()

const slots = computed(() => table())

/** 列默认最小宽度（约 2 个汉字 + 内边距），防止表头/单元格被挤成 1 个汉字宽 */
const DEFAULT_MIN_COL_WIDTH = '60px'

// table-fixed 下单元格 min-width 会被忽略，改为用整表 min-width 兜底：
// 已设宽度列之和 + 未设宽度列数 × 60px，保证未设宽度列每列至少分到 60px
const tableStyle = computed(() => {
  if (!props.tableFixed) return undefined
  let minTotal = 0
  let unspecified = 0
  for (const col of props.columns) {
    if (col.width) minTotal += parseFloat(col.width) || 0
    else unspecified += 1
  }
  minTotal += unspecified * (parseFloat(DEFAULT_MIN_COL_WIDTH) || 0)
  return minTotal > 0 ? { minWidth: `${minTotal}px` } : undefined
})

// 获取单元格 title（悬停显示完整内容）
function getCellTitle(row: Record<string, any>, col: TableColumn): string | undefined {
  if (col.tooltip) {
    if (typeof col.tooltip === 'function') {
      return col.tooltip(row)
    }
    return col.tooltip
  }
  const value = row[col.key]
  if (value == null) return undefined
  return String(value)
}

// 斑马线：奇数行白色背景，偶数行主题色浅色背景
function getStripeClass(index: number): 'odd' | 'even' {
  return index % 2 === 0 ? 'odd' : 'even'
}
</script>
