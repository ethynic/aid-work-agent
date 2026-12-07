<template>
  <div>
    <div class="flex items-center gap-2 flex-wrap mb-3.5">
      <span class="text-sm font-semibold text-default">{{ $t('saasTenant.dataSource.wizard.chooseSourceTitle') }}</span>
    </div>

    <div class="grid lg:grid-cols-[1.15fr_1fr] gap-4">
      <!-- 上传文件卡片 -->
      <div
        class="flex flex-col gap-3 p-4 rounded-xl border bg-surface cursor-pointer transition-shadow"
        :class="source === 'file' ? 'border-primary-500 ring-2 ring-primary-100' : 'border-default'"
        data-test="source-card-file"
        @click="pickSource('file')"
      >
        <div class="flex items-center gap-2.5 font-semibold text-default">
          <!-- 图标路径取自原型 ICON.file -->
          <svg class="w-5 h-5 text-primary-600 shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 12h6m-6 3.75h3.75M6.75 21h10.5a2.25 2.25 0 0 0 2.25-2.25V9.75a2.25 2.25 0 0 0-2.25-2.25h-4.5A1.125 1.125 0 0 1 11.625 6.4v-.6a2.25 2.25 0 0 0-2.25-2.25H6.75A2.25 2.25 0 0 0 4.5 6v12.75A2.25 2.25 0 0 0 6.75 21z"/>
          </svg>
          <span>{{ $t('saasTenant.dataSource.wizard.uploadCardTitle') }}</span>
          <span class="ml-auto text-xs text-muted font-normal">{{ $t('saasTenant.dataSource.wizard.uploadCardTag') }}</span>
        </div>

        <input
          ref="fileInput"
          type="file"
          class="hidden"
          accept=".xlsx,.xls,.csv"
          multiple
          data-test="file-input"
          @change="onFileInputChange"
        >

        <!-- 未选文件：拖拽 / 点选；已选文件：逐个列出、可移除 -->
        <button
          v-if="files.length === 0"
          type="button"
          class="w-full flex flex-col items-center gap-1.5 py-7 px-4 border-[1.5px] border-dashed rounded-[10px] bg-gray-50 text-muted text-center cursor-pointer"
          :class="dragging ? 'border-primary-500 bg-primary-50 text-primary-600' : 'border-gray-300 hover:border-primary-500 hover:bg-primary-50 hover:text-primary-600'"
          data-test="dropzone"
          @click.stop="openFilePicker"
          @dragover.prevent="dragging = true"
          @dragleave="dragging = false"
          @drop.prevent="onDrop"
        >
          <svg class="w-7 h-7" fill="none" stroke="currentColor" stroke-width="1.6" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75z"/>
          </svg>
          <span class="font-medium text-default" :class="dragging ? 'text-primary-600' : ''">{{ $t('saasTenant.dataSource.wizard.dropzoneTitle') }}</span>
          <span class="text-xs">{{ $t('saasTenant.dataSource.wizard.dropzoneHint') }}</span>
        </button>
        <div v-else class="flex flex-col gap-2" @click.stop>
          <div
            v-for="f in files"
            :key="f.key"
            class="inline-flex items-center gap-2 max-w-full px-3 py-1.5 rounded-lg bg-gray-100 text-[13px]"
            data-test="file-chip"
          >
            <svg class="w-4 h-4 text-muted shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 12h6m-6 3.75h3.75M6.75 21h10.5a2.25 2.25 0 0 0 2.25-2.25V9.75a2.25 2.25 0 0 0-2.25-2.25h-4.5A1.125 1.125 0 0 1 11.625 6.4v-.6a2.25 2.25 0 0 0-2.25-2.25H6.75A2.25 2.25 0 0 0 4.5 6v12.75A2.25 2.25 0 0 0 6.75 21z"/>
            </svg>
            <span class="truncate">{{ f.name }}</span>
            <span class="text-xs text-muted shrink-0">{{ f.sizeText }}</span>
            <span v-if="f.stage === 'parsing'" class="text-xs text-muted shrink-0">{{ $t('saasTenant.dataSource.wizard.parsing') }}</span>
            <span
              v-else-if="f.stage === 'failed'"
              class="text-xs text-danger-600 truncate shrink-0 max-w-[180px]"
              :title="f.errorMsg"
            >{{ f.errorMsg }}</span>
            <button
              type="button"
              class="shrink-0 w-5 h-5 flex items-center justify-center rounded text-muted hover:text-danger-600 hover:bg-danger-50 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
              :disabled="f.stage === 'parsing'"
              :aria-label="$t('saasTenant.dataSource.wizard.removeFileAria', { name: f.name })"
              data-test="remove-file"
              @click="emit('remove-file', f.key)"
            >
              <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
          <button
            type="button"
            class="self-start text-primary-600 hover:underline text-sm cursor-pointer"
            data-test="add-more-files"
            @click="openFilePicker"
          >{{ $t('saasTenant.dataSource.wizard.addMoreFiles') }}</button>
        </div>

        <div class="text-xs text-muted">{{ $t('saasTenant.dataSource.wizard.fileNote') }}</div>
      </div>

      <!-- 从数据库导入卡片 -->
      <div
        class="flex flex-col gap-3 p-4 rounded-xl border bg-surface cursor-pointer"
        :class="source === 'db' ? 'border-primary-500 ring-2 ring-primary-100' : 'border-default'"
        data-test="source-card-db"
        @click="pickSource('db')"
      >
        <div class="flex items-center gap-2.5 font-semibold text-default">
          <!-- 图标路径取自原型 ICON.db -->
          <svg class="w-5 h-5 text-primary-600 shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
            <path stroke-linecap="round" stroke-linejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 5.625c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125"/>
          </svg>
          <span>{{ $t('saasTenant.dataSource.wizard.dbCardTitle') }}</span>
          <span class="ml-auto text-xs text-muted font-normal">{{ $t('saasTenant.dataSource.wizard.dbCardTag') }}</span>
        </div>

        <div class="flex flex-col gap-2" @click.stop>
          <label
            v-for="c in connectors"
            :key="c.id"
            class="flex items-center gap-2.5 px-3 py-2.5 rounded-[10px] border cursor-pointer hover:bg-surface-hover"
            :class="connectorId === c.id ? 'border-primary-500 bg-primary-50' : 'border-default'"
            data-test="connector-option"
          >
            <input
              type="radio"
              name="wizard-connector"
              class="table-checkbox shrink-0"
              :checked="connectorId === c.id"
              :aria-label="c.name"
              @change="pickConnector(c.id)"
            >
            <span class="font-medium text-default truncate">{{ c.name }}</span>
            <BaseBadge intent="info" class="shrink-0">{{ dbTypeLabel(c.db_type) }}</BaseBadge>
            <span class="ml-auto text-xs text-muted whitespace-nowrap truncate">{{ c.host }}:{{ c.port }} / {{ c.database_name }}</span>
          </label>
          <div v-if="connectors.length === 0" class="text-xs text-muted">
            {{ $t('saasTenant.dataSource.wizard.noConnectors') }}
          </div>
          <div>
            <BaseButton intent="secondary" size="sm" data-test="create-connector" @click="pickSource('db'); emit('create-connector')">
              {{ $t('saasTenant.dataSource.wizard.newConnectorBtn') }}
            </BaseButton>
          </div>
        </div>
      </div>
    </div>

    <!-- 格式契约 + 示例 + 模板（与列表页空状态共用） -->
    <ImportFormatGuide class="mt-3.5" />
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import ImportFormatGuide from './ImportFormatGuide.vue'
import { dbTypeLabel, type WizardFile } from './wizardTypes'

defineProps<{
  source: 'file' | 'db' | null
  files: WizardFile[]
  connectors: { id: string; name: string; db_type: string; host: string; port: number; database_name: string }[]
  connectorId: string | null
}>()

const emit = defineEmits<{
  'update:source': [s: 'file' | 'db']
  'update:connectorId': [id: string]
  'add-files': [files: File[]]
  'remove-file': [key: string]
  'create-connector': []
}>()

const fileInput = ref<HTMLInputElement | null>(null)
const dragging = ref(false)

function pickSource(s: 'file' | 'db') {
  emit('update:source', s)
}

function pickConnector(id: string) {
  emit('update:source', 'db')
  emit('update:connectorId', id)
}

function openFilePicker() {
  fileInput.value?.click()
}

const ACCEPTED_EXTS = ['.xlsx', '.xls', '.csv']

function filterAcceptable(list: File[]): File[] {
  return list.filter((f) => {
    const lower = f.name.toLowerCase()
    return ACCEPTED_EXTS.some((ext) => lower.endsWith(ext))
  })
}

function onFileInputChange(e: Event) {
  const input = e.target as HTMLInputElement
  const files = filterAcceptable(Array.from(input.files || []))
  if (files.length > 0) emit('add-files', files)
  input.value = ''
}

function onDrop(e: DragEvent) {
  dragging.value = false
  const files = filterAcceptable(Array.from(e.dataTransfer?.files || []))
  if (files.length > 0) emit('add-files', files)
}
</script>
