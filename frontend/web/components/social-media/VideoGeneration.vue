<template>
  <div class="h-full overflow-y-auto">
    <div class="max-w-6xl mx-auto p-6 space-y-6">
      <!-- ① 向导区 -->
      <BaseCard :title="t('misc.videoGen.newVideo')">
        <div class="space-y-4">
          <!-- 场景选择 -->
          <div>
            <label class="block text-sm font-medium text-default mb-1.5">{{ t('misc.videoGen.selectScene') }}</label>
            <BaseSelect v-model="form.sceneId">
              <option value="" disabled>{{ t('misc.videoGen.selectScenePlaceholder') }}</option>
              <option v-for="s in scenes" :key="s.scene_id" :value="s.scene_id">{{ s.name }} — {{ s.description }}</option>
            </BaseSelect>
          </div>

          <!-- 产品图上传（必填，锁定产品外观防变形） -->
          <div>
            <label class="block text-sm font-medium text-default mb-1.5">
              {{ t('misc.videoGen.productImage') }} <span class="text-red-500">*</span>
              <span class="text-xs font-normal text-muted ml-1">{{ t('misc.videoGen.productImageHint') }}</span>
            </label>
            <div v-if="!form.productImageFid" class="flex items-center justify-center w-full">
              <label class="flex flex-col items-center justify-center w-full h-32 border-2 border-dashed border-default rounded-lg cursor-pointer hover:border-primary-400 hover:bg-primary-50/50 transition-colors">
                <div class="flex flex-col items-center justify-center pt-5 pb-6">
                  <svg class="w-8 h-8 mb-2 text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" /></svg>
                  <p class="text-sm text-muted"><span class="font-semibold text-primary-600">{{ t('misc.videoGen.clickUpload') }}</span> {{ t('misc.videoGen.productImage') }}</p>
                </div>
                <input type="file" accept="image/*" class="hidden" @change="(e) => onUpload(e, 'product')" />
              </label>
            </div>
            <div v-else class="flex items-center gap-3 p-3 bg-gray-50 rounded-lg">
              <img :src="previewUrl('product')" class="w-16 h-16 object-cover rounded" />
              <div class="flex-1 min-w-0">
                <p class="text-sm text-default truncate">{{ form.productImageName || t('misc.videoGen.uploadedProductFallback') }}</p>
                <p class="text-xs text-muted">{{ t('misc.videoGen.uploaded') }}</p>
              </div>
              <BaseButton intent="ghost" size="sm" @click="clearImage('product')">{{ t('misc.videoGen.replace') }}</BaseButton>
            </div>
            <p v-if="uploading === 'product'" class="text-xs text-primary-600 mt-1">{{ t('misc.videoGen.uploading') }}</p>
          </div>

          <!-- 模特图上传（可选，作视频起始帧） -->
          <div>
            <label class="block text-sm font-medium text-default mb-1.5">
              {{ t('misc.videoGen.modelImage') }} <span class="text-xs font-normal text-muted ml-1">{{ t('misc.videoGen.modelImageHint') }}</span>
            </label>
            <div v-if="!form.modelImageFid" class="flex items-center justify-center w-full">
              <label class="flex flex-col items-center justify-center w-full h-24 border-2 border-dashed border-default rounded-lg cursor-pointer hover:border-primary-400 hover:bg-primary-50/50 transition-colors">
                <div class="flex flex-col items-center justify-center py-3">
                  <svg class="w-6 h-6 mb-1 text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="1.5"><path stroke-linecap="round" stroke-linejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" /></svg>
                  <p class="text-xs text-muted"><span class="font-semibold text-primary-600">{{ t('misc.videoGen.clickUpload') }}</span> {{ t('misc.videoGen.modelImageSkippable') }}</p>
                </div>
                <input type="file" accept="image/*" class="hidden" @change="(e) => onUpload(e, 'model')" />
              </label>
            </div>
            <div v-else class="flex items-center gap-3 p-3 bg-gray-50 rounded-lg">
              <img :src="previewUrl('model')" class="w-16 h-16 object-cover rounded" />
              <div class="flex-1 min-w-0">
                <p class="text-sm text-default truncate">{{ form.modelImageName || t('misc.videoGen.uploadedModelFallback') }}</p>
                <p class="text-xs text-muted">{{ t('misc.videoGen.startFrame') }}</p>
              </div>
              <BaseButton intent="ghost" size="sm" @click="clearImage('model')">{{ t('misc.videoGen.remove') }}</BaseButton>
            </div>
            <p v-if="uploading === 'model'" class="text-xs text-primary-600 mt-1">{{ t('misc.videoGen.uploading') }}</p>
          </div>

          <!-- 文案（视频提示词主体） -->
          <div>
            <label class="block text-sm font-medium text-default mb-1.5">
              {{ t('misc.videoGen.copywriting') }} <span class="text-red-500">*</span>
            </label>
            <p class="text-xs text-muted mb-1.5">{{ t('misc.videoGen.copywritingHint') }}</p>
            <MyTextarea v-model="form.copywriting" :rows="4" :enable-preview="false" :placeholder="t('misc.videoGen.copywritingPlaceholder')" />
          </div>

          <!-- 抽卡参数：生成条数 / 视频时长 / AI 内容角标 -->
          <div class="flex items-center gap-6 flex-wrap">
            <!-- 生成条数 -->
            <div class="flex items-center gap-3">
              <label class="text-sm font-medium text-default">{{ t('misc.videoGen.cardCount') }}</label>
              <div class="flex gap-2">
                <button v-for="n in [1,2,3]" :key="n" @click="form.cardCount = n"
                  :class="['px-4 py-1.5 rounded-md text-sm border transition-colors',
                    form.cardCount===n ? 'bg-primary-600 text-white border-primary-600' : 'bg-white text-default border-default hover:border-primary-400']">
                  {{ t('misc.videoGen.nCards', { n }) }}
                </button>
              </div>
            </div>

            <!-- 视频时长（动态从 options 拉取，万相/MiniMax 均为 5/10/15） -->
            <div class="flex items-center gap-3">
              <label class="text-sm font-medium text-default">{{ t('misc.videoGen.duration') }}</label>
              <div class="flex gap-2">
                <button v-for="d in options?.durations ?? []" :key="d.value"
                  @click="form.durationSec = Number(d.value)"
                  :class="['px-4 py-1.5 rounded-md text-sm border transition-colors',
                    form.durationSec===Number(d.value) ? 'bg-primary-600 text-white border-primary-600' : 'bg-white text-default border-default hover:border-primary-400']">
                  {{ d.label }}
                </button>
              </div>
            </div>

            <!-- 分辨率（动态从 options 拉取；万相 720P/1080P，MiniMax 768P/2K） -->
            <div class="flex items-center gap-3">
              <label class="text-sm font-medium text-default">{{ t('misc.videoGen.resolution') }}</label>
              <div class="flex gap-2">
                <button v-for="r in options?.resolutions ?? []" :key="r.value"
                  @click="form.resolution = r.value"
                  :class="['px-4 py-1.5 rounded-md text-sm border transition-colors',
                    form.resolution===r.value ? 'bg-primary-600 text-white border-primary-600' : 'bg-white text-default border-default hover:border-primary-400']">
                  {{ r.label }}
                </button>
              </div>
            </div>

            <!-- 视频比例（动态从 options 拉取；auto = 智能识别按产品图自动选） -->
            <div class="flex items-center gap-3">
              <label class="text-sm font-medium text-default">{{ t('misc.videoGen.ratio') }}</label>
              <div class="flex gap-2">
                <button v-for="opt in ratioOptions" :key="opt.value" @click="form.ratio = opt.value"
                  :class="['px-4 py-1.5 rounded-md text-sm border transition-colors',
                    form.ratio===opt.value ? 'bg-primary-600 text-white border-primary-600' : 'bg-white text-default border-default hover:border-primary-400']">
                  {{ opt.label }}
                </button>
              </div>
            </div>

            <!-- AI 内容角标（默认勾选；取消时弹风险提示） -->
            <div class="flex items-center gap-2">
              <input
                type="checkbox"
                :checked="form.enableAiLabel"
                @change="onToggleAiLabel"
                class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
              />
              <label class="text-sm text-default">{{ t('misc.videoGen.aiLabel') }}</label>
            </div>
          </div>

          <!-- 提示词预览（可微调） -->
          <div>
            <label class="block text-sm font-medium text-default mb-1.5">{{ t('misc.videoGen.promptPreview') }}</label>
            <MyTextarea v-model="form.expandedPrompt" :rows="3" :enable-preview="false" :placeholder="t('misc.videoGen.promptPlaceholder')" />
          </div>

          <!-- 错误提示 -->
          <p v-if="createError" class="text-sm text-red-600">{{ createError }}</p>

          <div class="flex justify-end">
            <BaseButton intent="primary" :disabled="!canCreate || creating" @click="onCreate">
              {{ creating ? t('misc.videoGen.creating') : t('misc.videoGen.startCreate') }}
            </BaseButton>
          </div>
        </div>
      </BaseCard>

      <!-- ② 抽卡结果区 -->
      <BaseCard v-if="currentSession">
        <template #header>
          <div class="flex items-center justify-between w-full">
            <h3 class="text-base font-semibold text-default">{{ t('misc.videoGen.resultTitle', { scene: currentSession.scene_name || currentSession.scene_id }) }}</h3>
            <span :class="['text-xs px-2 py-0.5 rounded-full', sessionStatusIntent]">{{ sessionStatusLabel }}</span>
          </div>
        </template>
        <div v-if="currentSession.cards && currentSession.cards.length" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          <div v-for="card in currentSession.cards" :key="card.card_id"
            class="border border-default rounded-lg overflow-hidden bg-white">
            <!-- 视频预览 / 状态占位 -->
            <div class="aspect-[9/16] bg-gray-100 flex items-center justify-center relative">
              <video v-if="card.provider_status === 'SUCCEEDED' && card.output_fid"
                :src="fileUrl(card.output_fid)" controls class="w-full h-full object-cover" />
              <div v-else-if="['PENDING','RUNNING'].includes(card.provider_status)" class="text-center text-muted">
                <svg class="animate-spin w-8 h-8 mx-auto mb-2 text-primary-500" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" /><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" /></svg>
                <p class="text-xs">{{ t('misc.videoGen.generatingCard') }}</p>
              </div>
              <div v-else-if="card.provider_status === 'FAILED'" class="text-center px-4">
                <p class="text-xs text-red-500 mb-2">{{ t('misc.videoGen.generateFailed') }}</p>
                <p class="text-xs text-muted">{{ card.error_msg || t('misc.videoGen.retryHint') }}</p>
              </div>
            </div>
            <!-- 卡片操作 -->
            <div class="p-3 space-y-2">
              <p class="text-xs text-muted">Seed: {{ card.seed }} · {{ card.provider_status }}</p>
              <button v-if="card.provider_status === 'SUCCEEDED'" @click="onDownload(card)"
                class="w-full text-xs py-1.5 rounded border bg-white text-default border-default hover:border-primary-400">{{ $t('common.button.download') }}</button>
            </div>
          </div>
        </div>
        <p v-else class="text-sm text-muted">{{ t('misc.videoGen.noCards') }}</p>
      </BaseCard>

      <!-- ③ 历史会话区 -->
      <BaseCard :title="t('misc.videoGen.history')">
        <div v-if="history.length" class="divide-y divide-default">
          <button v-for="s in history" :key="s.session_id" @click="loadSession(s.session_id)"
            class="w-full flex items-center justify-between py-3 text-left hover:bg-gray-50 px-2 rounded transition-colors">
            <div class="min-w-0">
              <p class="text-sm text-default truncate">{{ s.copywriting }}</p>
              <p class="text-xs text-muted">{{ s.scene_name || s.scene_id }} · {{ t('misc.videoGen.nCards', { n: s.card_count }) }}</p>
            </div>
            <span :class="['text-xs px-2 py-0.5 rounded-full flex-shrink-0 ml-3', statusIntent(s.status)]">{{ statusLabel(s.status) }}</span>
          </button>
        </div>
        <p v-else class="text-sm text-muted">{{ t('misc.videoGen.noHistory') }}</p>
      </BaseCard>

      <!-- Toast -->
      <div v-if="message" class="fixed bottom-6 right-6 px-4 py-2 rounded-lg shadow-lg text-sm text-white"
        :class="messageType === 'success' ? 'bg-green-600' : 'bg-red-600'">{{ message }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import MyTextarea from '@/components/ui/MyTextarea.vue'
import { videoGenAPI, fileUrl, type SceneItem, type GenSession, type GenCard, type ProviderOptions } from '@/api/videoGen'

const { t } = useI18n()

const scenes = ref<SceneItem[]>([])
const history = ref<GenSession[]>([])
const currentSession = ref<GenSession | null>(null)
const options = ref<ProviderOptions | null>(null)

// 视频比例选项：从 provider options 拉 + auto（智能识别按产品图自动选）
// auto 始终追加，provider 自身的 adaptive（MiniMax）也会出现在列表里
const ratioOptions = computed(() => {
  const base = options.value?.ratios ?? []
  // 若 provider 已含 adaptive，则只追加 auto；否则保留旧默认（无 provider options 时的兜底）
  const hasAdaptive = base.some(o => o.value === 'adaptive')
  const auto = { value: 'auto', label: t('misc.videoGen.ratioAuto') }
  return hasAdaptive ? base : [...base, auto]
})

// provider options 未拉到时的兜底默认（与后端 WanxProvider.get_options 对齐）
const FALLBACK = {
  resolutions: [
    { value: '720P', label: '720P' },
    { value: '1080P', label: '1080P' },
  ],
  durations: [
    { value: '5', label: '5s' },
    { value: '10', label: '10s' },
    { value: '15', label: '15s' },
  ],
  default_resolution: '720P',
  default_ratio: '9:16',
  default_duration: 5,
}

const form = ref({
  sceneId: '',
  productImageFid: '',
  productImageName: '',
  modelImageFid: '',
  modelImageName: '',
  copywriting: '',
  cardCount: 2,
  expandedPrompt: '',
  enableAiLabel: true,
  durationSec: 5,
  resolution: '720P',
  ratio: '9:16',
})
const uploading = ref<string | null>(null)   // null | 'product' | 'model'
const creating = ref(false)
const createError = ref('')
const message = ref('')
const messageType = ref<'success' | 'error'>('success')
let pollTimer: ReturnType<typeof setInterval> | null = null

const previewUrl = computed(() => (type: 'product' | 'model') => {
  const fid = type === 'product' ? form.value.productImageFid : form.value.modelImageFid
  return fid ? fileUrl(fid) : ''
})
const canCreate = computed(() => form.value.sceneId && form.value.productImageFid && form.value.copywriting.trim())

const sessionStatusLabel = computed(() => {
  const st = currentSession.value?.status
  if (st === 'generating') return t('misc.videoGen.status.generating')
  if (st === 'done') return t('misc.videoGen.status.done')
  if (st === 'failed') return t('misc.videoGen.status.failed')
  return st || ''
})
const sessionStatusIntent = computed(() => {
  const st = currentSession.value?.status
  if (st === 'done') return 'bg-green-100 text-green-700'
  if (st === 'failed') return 'bg-red-100 text-red-700'
  return 'bg-amber-100 text-amber-700'
})

function statusLabel(st: string): string {
  const keys = ['generating', 'done', 'failed']
  return keys.includes(st) ? t(`misc.videoGen.status.${st}`) : st
}
function statusIntent(st: string): string {
  if (st === 'done') return 'bg-green-100 text-green-700'
  if (st === 'failed') return 'bg-red-100 text-red-700'
  return 'bg-amber-100 text-amber-700'
}

function toast(msg: string, type: 'success' | 'error' = 'success') {
  message.value = msg
  messageType.value = type
  setTimeout(() => { message.value = '' }, 3000)
}

async function loadScenes() {
  const res = await videoGenAPI.listScenes()
  if (res.success && res.data) scenes.value = res.data.items
}

async function loadOptions() {
  const res = await videoGenAPI.getOptions()
  if (res.success && res.data) {
    options.value = res.data
    // 用 provider 默认值初始化表单（避免前端硬编码 720P/9:16/5 与 provider 错位）
    form.value.resolution = res.data.default_resolution || FALLBACK.default_resolution
    form.value.ratio = res.data.default_ratio || FALLBACK.default_ratio
    form.value.durationSec = res.data.default_duration || FALLBACK.default_duration
  } else {
    // 拉取失败时用兜底默认
    form.value.resolution = FALLBACK.default_resolution
    form.value.ratio = FALLBACK.default_ratio
    form.value.durationSec = FALLBACK.default_duration
  }
}

async function loadHistory() {
  const res = await videoGenAPI.listSessions()
  if (res.success && res.data) history.value = res.data.items
}

async function onUpload(e: Event, type: 'product' | 'model') {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  uploading.value = type
  createError.value = ''
  try {
    const res = await videoGenAPI.uploadImage(file)
    if (res.success && res.file_id) {
      if (type === 'product') {
        form.value.productImageFid = res.file_id
        form.value.productImageName = res.name || file.name
      } else {
        form.value.modelImageFid = res.file_id
        form.value.modelImageName = res.name || file.name
      }
    } else {
      toast(t('misc.videoGen.uploadFailed'), 'error')
    }
  } catch {
    toast(t('misc.videoGen.uploadFailed'), 'error')
  } finally {
    uploading.value = null
    input.value = ''
  }
}

function clearImage(type: 'product' | 'model') {
  if (type === 'product') {
    form.value.productImageFid = ''
    form.value.productImageName = ''
  } else {
    form.value.modelImageFid = ''
    form.value.modelImageName = ''
  }
}

function onToggleAiLabel(e: Event) {
  const checked = (e.target as HTMLInputElement).checked
  if (checked) {
    form.value.enableAiLabel = true
    return
  }
  // 取消勾选时弹风险提示（2025.9.1《人工智能生成合成内容标识办法》）
  const ok = confirm(t('misc.videoGen.aiLabelRiskConfirm'))
  if (ok) {
    form.value.enableAiLabel = false
  } else {
    // 用户取消，恢复勾选状态
    form.value.enableAiLabel = true
    ;(e.target as HTMLInputElement).checked = true
  }
}

async function onCreate() {
  creating.value = true
  createError.value = ''
  try {
    const res = await videoGenAPI.createSession({
      scene_id: form.value.sceneId,
      product_image_fid: form.value.productImageFid,
      copywriting: form.value.copywriting.trim(),
      model_image_fid: form.value.modelImageFid || undefined,
      card_count: form.value.cardCount,
      expanded_prompt: form.value.expandedPrompt.trim() || undefined,
      enable_ai_label: form.value.enableAiLabel,
      duration_sec: form.value.durationSec,
      resolution: form.value.resolution,
      ratio: form.value.ratio,
    })
    if (res.success && res.data) {
      currentSession.value = res.data
      startPolling()
      toast(t('misc.videoGen.createStarted'))
      await loadHistory()
    } else {
      createError.value = res.error || t('misc.videoGen.createFailed')
    }
  } catch (e) {
    createError.value = t('misc.videoGen.createFailed')
  } finally {
    creating.value = false
  }
}

async function loadSession(sessionId: string) {
  const res = await videoGenAPI.getSession(sessionId)
  if (res.success && res.data) {
    currentSession.value = res.data
    // 回填表单：基于历史会话参数，用户可基于此再次抽卡
    const s = res.data
    form.value.sceneId = s.scene_id
    form.value.productImageFid = s.product_image_fid
    form.value.modelImageFid = s.model_image_fid || ''
    form.value.copywriting = s.copywriting
    form.value.cardCount = s.card_count
    form.value.expandedPrompt = s.expanded_prompt || ''
    form.value.enableAiLabel = s.enable_ai_label ?? true
    form.value.durationSec = s.duration_sec ?? 5
    form.value.resolution = s.resolution || '720P'
    form.value.ratio = s.ratio || '9:16'
    // 后端不存原文件名，留空 -> 模板用 fallback 文案显示
    form.value.productImageName = ''
    form.value.modelImageName = ''

    if (res.data.status === 'generating') startPolling()
    else stopPolling()
  }
}

// provider 终态：进入这三种状态后不再变化，无需继续轮询
const PROVIDER_TERMINAL_STATUSES = ['SUCCEEDED', 'FAILED', 'CANCELED']

function startPolling() {
  stopPolling()
  pollTimer = setInterval(async () => {
    if (!currentSession.value) return
    const res = await videoGenAPI.getSession(currentSession.value.session_id)
    if (res.success && res.data) {
      currentSession.value = res.data
      // 终止条件 1：session.status 已变 done/failed（后端兜底，目前后端不会主动更新）
      // 终止条件 2：所有 cards 已到终态（含全部失败、全部成功、部分成功部分失败）
      // 后端 _mark_failed 只更新 card 状态、不更新 session.status，故条件 2 是实际生效的关键终止条件
      const cards = res.data.cards || []
      const allCardsTerminal = cards.length > 0 && cards.every(c => PROVIDER_TERMINAL_STATUSES.includes(c.provider_status))
      if (res.data.status !== 'generating' || allCardsTerminal) {
        stopPolling()
        await loadHistory()
      }
    }
  }, 5000)
}

function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

async function onDownload(card: GenCard) {
  const res = await videoGenAPI.getDownloadUrl(card.card_id)
  if (res.success && res.data) {
    window.open(res.data.download_url, '_blank')
  } else {
    toast(res.error || t('misc.videoGen.downloadUrlFailed'), 'error')
  }
}

onMounted(async () => {
  await Promise.all([loadScenes(), loadHistory(), loadOptions()])
})
onUnmounted(stopPolling)
</script>
