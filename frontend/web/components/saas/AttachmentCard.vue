<template>
  <a
    :href="downloadUrl"
    target="_blank"
    class="inline-flex items-center gap-3 p-3 rounded-lg border border-gray-200 bg-gray-50
           hover:bg-gray-100 transition-colors cursor-pointer group
           w-full md:w-auto md:min-w-[200px] md:max-w-[280px]"
  >
    <div
      class="w-9 h-9 rounded flex items-center justify-center flex-shrink-0"
      :class="iconBgClass"
    >
      <span class="text-lg">{{ iconEmoji }}</span>
    </div>

    <div class="flex-1 min-w-0">
      <div class="text-sm font-medium text-gray-800 truncate group-hover:text-gray-900">
        {{ attachment.file_name }}
      </div>
      <div class="text-xs text-gray-400 mt-0.5">
        {{ formatSize(attachment.file_size) }}
        <span v-if="fileTypeLabel"> · {{ fileTypeLabel }}</span>
      </div>
    </div>

    <div class="flex-shrink-0 text-gray-400 group-hover:text-gray-600 transition-colors">
      <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2"
              d="M12 10v6m0 0l-3-3m3 3l3-3m2 8H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586
                 a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
      </svg>
    </div>
  </a>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

interface Attachment {
  type: string
  media_id: string
  file_name: string
  mime_type: string
  file_size: number
  local_path: string
  saved_at: string
}

const props = defineProps<{
  attachment: Attachment
  downloadUrl: string
}>()

const mime = computed(() => props.attachment.mime_type || '')

const iconEmoji = computed(() => {
  const name = props.attachment.file_name.toLowerCase()
  if (mime.value.startsWith('image/')) return '🖼️'
  if (name.endsWith('.pdf')) return '📕'
  if (name.endsWith('.doc') || name.endsWith('.docx')) return '📘'
  if (name.endsWith('.xls') || name.endsWith('.xlsx')) return '📊'
  if (name.endsWith('.ppt') || name.endsWith('.pptx')) return '📙'
  if (name.endsWith('.zip')) return '🗜️'
  if (name.endsWith('.txt') || name.endsWith('.csv')) return '📄'
  if (name.endsWith('.mp3') || name.endsWith('.wav') || name.endsWith('.amr')) return '🎵'
  if (name.endsWith('.mp4')) return '🎬'
  return '📄'
})

const iconBgClass = computed(() => {
  const name = props.attachment.file_name.toLowerCase()
  if (name.endsWith('.pdf')) return 'bg-danger-100'
  if (name.endsWith('.doc') || name.endsWith('.docx')) return 'bg-info-100'
  if (name.endsWith('.xls') || name.endsWith('.xlsx')) return 'bg-success-100'
  if (name.endsWith('.ppt') || name.endsWith('.pptx')) return 'bg-orange-100'
  return 'bg-gray-100'
})

const fileTypeLabel = computed(() => {
  const name = props.attachment.file_name.toLowerCase()
  if (name.endsWith('.pdf')) return t('common.fileType.pdf')
  if (name.endsWith('.doc') || name.endsWith('.docx')) return t('common.fileType.word')
  if (name.endsWith('.xls') || name.endsWith('.xlsx')) return t('common.fileType.excel')
  if (name.endsWith('.ppt') || name.endsWith('.pptx')) return t('common.fileType.ppt')
  if (name.endsWith('.zip')) return t('common.fileType.zip')
  if (name.endsWith('.txt')) return t('common.fileType.txt')
  if (name.endsWith('.csv')) return t('common.fileType.csv')
  if (mime.value.startsWith('image/')) return t('common.fileType.image')
  return ''
})

function formatSize(bytes: number): string {
  if (bytes === 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(1024))
  const size = (bytes / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 1)
  return `${size} ${units[i]}`
}
</script>
