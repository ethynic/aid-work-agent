<template>
  <div class="flex items-start gap-4">
    <!-- 预览区 -->
    <div
      class="w-20 h-20 rounded-lg border border-default bg-canvas flex items-center justify-center flex-shrink-0 overflow-hidden"
    >
      <img
        v-if="downloadUrl"
        :src="downloadUrl"
        alt="Logo"
        class="w-full h-full object-contain"
        @error="handleImageError"
      />
      <span v-else class="text-xs text-muted">Logo</span>
    </div>

    <!-- 操作区 -->
    <div class="flex flex-col gap-2 flex-1">
      <div class="flex gap-2">
        <BaseButton
          intent="secondary"
          size="sm"
          :disabled="uploading"
          @click="triggerFileInput"
        >
          {{ uploading ? $t('common.ui.uploading') : (modelValue ? $t('common.ui.replace') : $t('common.button.upload')) }}
        </BaseButton>
        <BaseButton
          v-if="modelValue"
          intent="danger-ghost"
          size="sm"
          :disabled="uploading"
          @click="handleDelete"
        >
          {{ $t('common.button.delete') }}
        </BaseButton>
      </div>
      <p class="text-xs text-muted">{{ $t('common.logo.hint') }}</p>
    </div>

    <!-- 隐藏的文件输入 -->
    <input
      ref="fileInputRef"
      type="file"
      accept=".jpg,.jpeg,.png,.webp,.svg,image/*"
      class="hidden"
      @change="handleFileChange"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import { uploadTenantLogo } from '@/api/saasTenant'

const props = defineProps<{
  /** Logo 文件 ID（无 Logo 时为 null） */
  modelValue: string | null | undefined
  /** 目标租户 ID：管理后台平台管理员代管时必传；租户前台从 URL 自动带 X-Tenant-Id，可省略 */
  tenantId?: string
}>()

const emit = defineEmits<{
  'update:modelValue': [fileId: string | null]
}>()

const { t } = useI18n()

const fileInputRef = ref<HTMLInputElement | null>(null)
const downloadUrl = ref<string | null>(null)
const uploading = ref(false)

// 允许的扩展名（与后端 _LOGO_ALLOWED_EXTS 一致）
const ALLOWED_EXTS = ['.jpg', '.jpeg', '.png', '.webp', '.svg']
const MAX_SIZE = 1 * 1024 * 1024  // 1MB

// 监听 modelValue 变化，更新预览 URL
watch(
  () => props.modelValue,
  (newVal) => {
    if (newVal) {
      downloadUrl.value = `/api/files/${newVal}/download`
    } else {
      downloadUrl.value = null
    }
  },
  { immediate: true }
)

function triggerFileInput() {
  fileInputRef.value?.click()
}

async function handleFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return

  // 重置 input value 允许重复选择同一文件
  input.value = ''

  // 校验扩展名
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!ALLOWED_EXTS.includes(ext)) {
    alert(t('common.logo.unsupportedFormat', { exts: ALLOWED_EXTS.join('/') }))
    return
  }

  // 校验大小
  if (file.size > MAX_SIZE) {
    alert(t('common.logo.fileTooLarge', { max: MAX_SIZE / 1024 / 1024 }))
    return
  }

  uploading.value = true
  try {
    const res = await uploadTenantLogo(file, props.tenantId)
    if (res.success && res.file_id) {
      emit('update:modelValue', res.file_id)
    } else {
      alert(res.error || t('common.ui.uploadFailed'))
    }
  } catch (err: any) {
    alert(err.message || t('common.ui.uploadFailed'))
  } finally {
    uploading.value = false
  }
}

function handleDelete() {
  emit('update:modelValue', null)
}

function handleImageError() {
  // 图片加载失败时清空预览，避免显示 broken icon
  downloadUrl.value = null
}
</script>
