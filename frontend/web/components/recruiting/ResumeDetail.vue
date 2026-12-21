<template>
  <!-- 简历详情页：简历详情 / 匹配评估 / 沟通记录 / 邀约信息 四个 tab（第④期扩为四 tab） -->
  <div class="page-container p-5">
    <!-- ============== 顶部工具栏 ============== -->
    <div class="page-toolbar">
      <div class="page-toolbar-left">
        <BaseButton size="sm" intent="secondary" @click="goBack">{{ $t('recruiting.common.backList') }}</BaseButton>
        <span v-if="detail" class="text-sm font-medium text-default">
          {{ detail.candidate_name || $t('recruiting.resume.detail.unnamedCandidate') }}
          <template v-if="detail.job_name">
            <span class="text-muted font-normal">· {{ detail.job_name }}</span>
            <a
              v-if="detail.job_id"
              class="ml-1 text-xs text-primary-600 hover:underline cursor-pointer"
              @click="goJobDetail"
            >{{ $t('recruiting.resume.detail.viewJob') }}</a>
            <span v-else class="text-xs text-muted">{{ $t('recruiting.resume.detail.notLinked') }}</span>
          </template>
        </span>
      </div>
    </div>

    <div v-if="loading" class="page-content p-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>

    <template v-else-if="detail">
      <!-- ============== Tab 切换（按钮式 tab bar，与 ConnectionCenter 同模式） ============== -->
      <div class="flex-shrink-0 border-b border-default">
        <div class="flex gap-6">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            :class="[
              'py-2.5 text-sm font-medium border-b-2 transition-colors',
              activeTab === tab.key
                ? 'text-primary-600 border-primary-600'
                : 'text-muted border-transparent hover:text-default hover:border-hover'
            ]"
            @click="activeTab = tab.key"
          >
            {{ tab.label }}
          </button>
        </div>
      </div>

      <!-- ============== Tab 内容 ============== -->
      <div class="flex-1 min-h-0 pt-4">
        <!-- ── 简历详情：左图右文布局 ── -->
        <div v-if="activeTab === 'resume-detail'" class="flex gap-4 h-full min-h-0">
          <!-- 左侧：简历图片画廊 -->
          <div class="w-1/2 flex flex-col gap-3 min-h-0">
            <div class="flex-1 min-h-0 flex items-center justify-center rounded-lg border border-default bg-gray-50 overflow-hidden">
              <!-- 简历图片按账号可见：带鉴权头取 blob 后用对象 URL 展示（/api/files 直链是匿名请求，会被 404） -->
              <img
                v-if="currentImageUrl"
                :src="currentImageUrl"
                class="max-w-full max-h-full object-contain cursor-zoom-in"
                @click="openOriginal(currentImage)"
              />
              <span v-else-if="currentImage" class="text-muted text-sm px-4 text-center">
                {{ $t('recruiting.resume.detail.imageUnavailable') }}
              </span>
              <span v-else class="text-muted text-sm">{{ $t('recruiting.resume.detail.noImage') }}</span>
            </div>
            <!-- 缩略图列表 + 新窗口看原图（加载失败的图片不再展示缩略图） -->
            <div v-if="detailImages.length" class="flex gap-2 overflow-x-auto pb-1">
              <template v-for="(img, i) in detailImages" :key="img.file_id">
                <img
                  v-if="imageUrlMap[img.file_id]"
                  :src="imageUrlMap[img.file_id]"
                  class="h-16 w-14 flex-shrink-0 rounded-md border-2 object-cover cursor-pointer"
                  :class="currentImageIndex === i ? 'border-primary-500' : 'border-default'"
                  :title="img.name || $t('recruiting.resume.detail.imageN', { index: i + 1 })"
                  @click="currentImageIndex = i"
                />
              </template>
              <BaseButton
                v-if="currentImage"
                intent="secondary"
                size="sm"
                class="whitespace-nowrap"
                @click="openOriginal(currentImage)"
              >
                {{ $t('recruiting.resume.detail.openOriginal') }}
              </BaseButton>
            </div>
          </div>

          <!-- 右侧：基本信息 / 状态 / 备注 / OCR 文本 -->
          <div class="w-1/2 flex flex-col gap-3 min-h-0 overflow-y-auto pr-1">
            <!-- 基本信息卡 -->
            <div class="rounded-lg border border-default bg-white p-4">
              <div class="text-sm font-semibold text-default mb-2">{{ $t('recruiting.resume.detail.basicInfo') }}</div>
              <div v-if="infoEntries.length" class="space-y-1">
                <div v-for="[key, value] in infoEntries" :key="key" class="flex text-sm">
                  <span class="text-muted w-24 flex-shrink-0">{{ key }}</span>
                  <span class="text-default break-all">{{ value }}</span>
                </div>
              </div>
              <div v-else class="text-muted text-sm">{{ $t('recruiting.resume.detail.noBasicInfo') }}</div>
              <div class="mt-2 pt-2 border-t border-default text-xs text-muted">
                {{ $t('recruiting.resume.detail.metaLine', { source: sourceLabel(detail.source), date: formatDate(detail.fetched_at) }) }}
              </div>
            </div>

            <div v-if="detail.boss_followup" class="rounded-lg border border-default bg-white p-4 text-sm space-y-1">
              <div>{{ $t('recruiting.resume.detail.followup.greeted', { date: formatDate(detail.boss_followup.greeted_at) }) }}</div>
              <div>{{ detail.boss_followup.replied_at
                ? $t('recruiting.resume.detail.followup.replied', { date: formatDate(detail.boss_followup.replied_at) })
                : $t('recruiting.resume.detail.followup.pending') }}</div>
              <div class="flex flex-wrap gap-3 text-muted">
                <span v-for="channel in (['phone', 'wechat'] as const)" :key="channel">
                  {{ $t(`recruiting.resume.detail.followup.${channel}`, {
                    status: $t(`recruiting.resume.detail.followup.${detail.boss_followup[channel] || 'not_sent'}`),
                  }) }}
                </span>
              </div>
            </div>

            <!-- 状态切换（即时保存） -->
            <div class="rounded-lg border border-default bg-white p-4 flex items-center gap-3">
              <span class="text-sm font-semibold text-default">{{ $t('recruiting.resume.detail.status') }}</span>
              <BaseSelect v-model="detail.status" size="sm" class="w-36" @change="saveStatus">
                <option v-for="value in STATUS_KEYS" :key="value" :value="value">{{ statusLabel(value) }}</option>
              </BaseSelect>
              <span v-if="savingStatus" class="text-xs text-muted">{{ $t('common.state.saving') }}</span>
            </div>

            <!-- 备注（可编辑保存） -->
            <div class="rounded-lg border border-default bg-white p-4">
              <div class="text-sm font-semibold text-default mb-2">{{ $t('recruiting.resume.detail.remark') }}</div>
              <textarea
                v-model="remarkDraft"
                rows="3"
                class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500"
                :placeholder="$t('recruiting.resume.detail.placeholderRemark')"
              />
              <div class="mt-2 flex justify-end">
                <BaseButton size="sm" :disabled="savingRemark" @click="saveRemark">
                  {{ savingRemark ? $t('common.state.saving') : $t('recruiting.resume.detail.saveRemark') }}
                </BaseButton>
              </div>
            </div>

            <!-- OCR 文本（等宽滚动 + 复制） -->
            <div class="rounded-lg border border-default bg-white p-4 flex flex-col flex-1 min-h-40">
              <div class="flex items-center justify-between mb-2">
                <div class="text-sm font-semibold text-default">{{ $t('recruiting.resume.detail.ocr') }}</div>
                <BaseButton
                  v-if="detail.ocr_text"
                  intent="secondary"
                  size="sm"
                  class="whitespace-nowrap"
                  @click="copyOcr"
                >
                  {{ $t('recruiting.common.copy') }}
                </BaseButton>
              </div>
              <pre
                v-if="detail.ocr_text"
                class="flex-1 overflow-auto rounded-md bg-gray-50 p-3 font-mono text-xs leading-relaxed text-default whitespace-pre-wrap"
              >{{ detail.ocr_text }}</pre>
              <div v-else class="text-muted text-sm">{{ $t('recruiting.resume.detail.noOcr') }}</div>
            </div>
          </div>
        </div>

        <!-- ── 匹配评估：匹配卡 + 关键信息 + 重新评分 ── -->
        <div v-else-if="activeTab === 'match-evaluation'" class="max-w-3xl space-y-3">
          <div class="rounded-lg border border-default bg-white p-4">
            <div class="flex items-center justify-between mb-2">
              <div class="text-sm font-semibold text-default">{{ $t('recruiting.resume.tab.matchEvaluation') }}</div>
              <BaseButton
                intent="secondary"
                size="sm"
                class="whitespace-nowrap"
                :disabled="reEvaluating"
                @click="handleReEvaluate"
              >
                {{ reEvaluating ? $t('recruiting.resume.match.evaluating') : $t('recruiting.resume.match.reEvaluate') }}
              </BaseButton>
            </div>
            <div class="flex items-center gap-2">
              <BaseBadge :intent="matchIntent(detail.match_status)">{{ matchText(detail) }}</BaseBadge>
              <span v-if="!detail.match_status" class="text-xs text-muted">{{ $t('recruiting.resume.match.notScoredHint') }}</span>
            </div>
            <p v-if="detail.match_summary" class="mt-2 text-sm text-default leading-relaxed">{{ detail.match_summary }}</p>
            <!-- AI 人物总结（v2 去 OCR 化：VL 评估产出；无则不显示，兼容历史记录） -->
            <div v-if="detail.resume_summary" class="mt-3 rounded-md bg-gray-50 p-3">
              <div class="text-xs font-semibold text-muted mb-1">{{ $t('recruiting.resume.match.aiSummary') }}</div>
              <p class="text-sm text-default leading-relaxed">{{ detail.resume_summary }}</p>
            </div>
            <div v-if="keyInfoEntries.length" class="mt-2 space-y-1 border-t border-default pt-2">
              <div v-for="[label, value] in keyInfoEntries" :key="label" class="flex text-sm">
                <span class="text-muted w-24 flex-shrink-0">{{ label }}</span>
                <span class="text-default break-all">{{ value }}</span>
              </div>
            </div>
            <div v-else-if="!detail.match_status" class="mt-2 text-xs text-muted">
              {{ $t('recruiting.resume.match.keyInfoHint') }}
            </div>
          </div>
        </div>

        <!-- ── 沟通记录：时间线 + 补录（第④期，v-if 懒挂载：tab 首次激活才拉数据） ── -->
        <div v-else-if="activeTab === 'comm-logs'" class="max-w-3xl">
          <ResumeCommTab :resume-id="detail.id" />
        </div>

        <!-- ── 邀约信息：邀约卡片 + 状态流转（第④期，v-if 懒挂载） ── -->
        <div v-else-if="activeTab === 'invitations'" class="max-w-3xl">
          <ResumeInviteTab :resume-id="detail.id" />
        </div>
      </div>
    </template>

    <div v-else class="page-content p-4 text-muted text-sm">{{ $t('recruiting.resume.detail.notFound') }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import ResumeCommTab from './ResumeCommTab.vue'
import ResumeInviteTab from './ResumeInviteTab.vue'
import { getAuthHeader } from '@/api/auth'
import { downloadViaBlob } from '@/utils/download'
import {
  getResume,
  updateResume,
  reEvaluateResume,
  type ResumeDetail as ResumeDetailData,
} from '@/api/recruitingOperator'
import {
  STATUS_KEYS,
  statusLabel,
  sourceLabel,
  matchIntent,
  matchText,
  formatDate,
  resumeListPath,
  jobDetailPath,
} from './recruitingDisplay'

const toast = useToast()
const { t } = useI18n()
const route = useRoute()
const router = useRouter()

const resumeId = computed(() => Number(route.params.resumeId))

// ============== Tab 切换 ==============

type TabKey = 'resume-detail' | 'match-evaluation' | 'comm-logs' | 'invitations'

const tabs = computed<Array<{ key: TabKey; label: string }>>(() => [
  { key: 'resume-detail', label: t('recruiting.resume.tab.detail') },
  { key: 'match-evaluation', label: t('recruiting.resume.tab.matchEvaluation') },
  { key: 'comm-logs', label: t('recruiting.resume.tab.commLogs') },
  { key: 'invitations', label: t('recruiting.resume.tab.invitations') },
])

const activeTab = ref<TabKey>('resume-detail')

// ============== 详情加载 ==============

const detail = ref<ResumeDetailData | null>(null)
const loading = ref(true)
const currentImageIndex = ref(0)
const remarkDraft = ref('')

async function loadDetail() {
  loading.value = true
  releaseImageUrls()
  try {
    const res = await getResume(resumeId.value)
    if (res.success && res.data) {
      detail.value = res.data
      remarkDraft.value = res.data.remark || ''
      // 带鉴权头并发加载全部简历图片（缩略图与主图共用同一对象 URL，卸载时统一释放）
      for (const img of res.data.images || []) {
        void loadImage(img)
      }
    } else {
      detail.value = null
      toast.error(res.error || t('recruiting.resume.error.loadFailed'))
    }
  } catch (e: any) {
    // 网络异常兜底：不再让 Promise 拒绝悬空，明确报错
    detail.value = null
    toast.error(e.message || t('recruiting.resume.error.loadError'))
  } finally {
    loading.value = false
  }
}

const detailImages = computed(() => detail.value?.images || [])
const currentImage = computed(() => detailImages.value[currentImageIndex.value] || null)
const infoEntries = computed(() => Object.entries(detail.value?.candidate_info || {}))

// ============== 简历图片带鉴权加载（评审修复 2026-12-20） ==============
// 简历图片按账号可见后，/api/files/{file_id} 对被简历引用的文件拒绝匿名访问；
// 前端无 Cookie（鉴权走 Authorization 请求头），<img src> 直链必然匿名 404，
// 因此预览改为带鉴权头取 blob 后用对象 URL 展示，下载改为带鉴权头 fetch blob 保存。
const imageUrlMap = ref<Record<string, string>>({})
const failedFileIds = ref<Set<string>>(new Set())
let loadedObjectUrls: string[] = []
let disposed = false

const currentImageUrl = computed(() =>
  currentImage.value ? imageUrlMap.value[currentImage.value.file_id] || '' : ''
)

function releaseImageUrls() {
  for (const url of loadedObjectUrls) URL.revokeObjectURL(url)
  loadedObjectUrls = []
  imageUrlMap.value = {}
  failedFileIds.value = new Set()
}

async function loadImage(img: { file_id: string }) {
  if (imageUrlMap.value[img.file_id] || failedFileIds.value.has(img.file_id)) return
  try {
    const resp = await fetch(`/api/files/${img.file_id}`, { headers: { ...getAuthHeader() } })
    if (!resp.ok) throw new Error(`图片加载失败: ${resp.status}`)
    const blob = await resp.blob()
    // 卸载/重载后才返回：不再创建对象 URL（避免 revoke 之后泄漏）
    if (disposed) return
    const url = URL.createObjectURL(blob)
    loadedObjectUrls.push(url)
    imageUrlMap.value[img.file_id] = url
  } catch {
    // 404（无权查看）等加载失败：主图区与缩略图降级提示，不白屏不静默
    failedFileIds.value.add(img.file_id)
  }
}

onUnmounted(() => {
  disposed = true
  releaseImageUrls()
})

function goBack() {
  // 优先浏览器后退（回到列表时保住上一页的 URL query 筛选条件）；
  // 无历史（新标签直接打开详情）时回列表默认页
  if ((window.history.state as { back?: string } | null)?.back) {
    router.back()
  } else {
    router.push(resumeListPath(route))
  }
}

// 跳关联职位详情（job_id 为空时工具栏已隐藏入口）
function goJobDetail() {
  if (!detail.value?.job_id) return
  router.push(jobDetailPath(route, detail.value.job_id))
}

async function openOriginal(img: { file_id: string; name?: string } | null) {
  if (!img) return
  // 新窗口直链无法携带鉴权头：带鉴权 fetch blob 后复用既有保存方式
  try {
    await downloadViaBlob(`/api/files/${img.file_id}/download`, img.name, { ...getAuthHeader() })
  } catch {
    toast.error(t('recruiting.resume.detail.imageUnavailable'))
  }
}

// ============== 状态 / 备注（即时保存） ==============

const savingStatus = ref(false)
const savingRemark = ref(false)

async function saveStatus() {
  if (!detail.value) return
  savingStatus.value = true
  try {
    const res = await updateResume(detail.value.id, { status: detail.value.status })
    if (res.success && res.data) {
      detail.value = res.data
      toast.success(t('recruiting.resume.toast.statusUpdated'))
    } else {
      toast.error(res.error || t('recruiting.common.statusUpdateFailed'))
    }
  } catch (e: any) {
    // 网络异常兜底：不再让 Promise 拒绝悬空
    toast.error(e.message || t('recruiting.common.statusUpdateError'))
  } finally {
    savingStatus.value = false
  }
}

async function saveRemark() {
  if (savingRemark.value) return
  if (!detail.value) return
  savingRemark.value = true
  try {
    const res = await updateResume(detail.value.id, { remark: remarkDraft.value })
    if (res.success && res.data) {
      detail.value = res.data
      toast.success(t('recruiting.resume.toast.remarkSaved'))
    } else {
      toast.error(res.error || t('recruiting.resume.error.remarkSaveFailed'))
    }
  } catch (e: any) {
    // 网络异常兜底：不再让 Promise 拒绝悬空
    toast.error(e.message || t('recruiting.resume.error.remarkSaveError'))
  } finally {
    savingRemark.value = false
  }
}

async function copyOcr() {
  if (!detail.value?.ocr_text) return
  try {
    await navigator.clipboard.writeText(detail.value.ocr_text)
    toast.success(t('recruiting.resume.toast.ocrCopied'))
  } catch {
    toast.error(t('recruiting.common.copyFailed'))
  }
}

// ============== 匹配评估 tab（简历-职位匹配 Phase 5） ==============

// key_info 固定 8 字段（设计 §2 schema；null/空数组跳过该行，宁缺勿编）；标签走 i18n
const KEY_INFO_KEYS: readonly string[] = [
  'years_of_experience',
  'education',
  'current_company',
  'core_skills',
  'highlights',
  'ai_tool_usage',
  'salary_expectation',
  'concerns',
]

// 匹配评估卡的关键信息行（标签 + 数组顿号连接；空值跳过）
const keyInfoEntries = computed<[string, string][]>(() => {
  const info = detail.value?.key_info
  if (!info) return []
  const entries: [string, string][] = []
  for (const key of KEY_INFO_KEYS) {
    const value = (info as Record<string, any>)[key]
    if (value === null || value === undefined || value === '') continue
    if (Array.isArray(value) && !value.length) continue
    entries.push([t(`recruiting.resume.keyInfo.${key}`), Array.isArray(value) ? value.join('、') : String(value)])
  }
  return entries
})

const reEvaluating = ref(false)

// 重新评分：评分失败后端不报错（data.note 说明原因），前端据 note 提示并刷新详情（原值保留）
async function handleReEvaluate() {
  if (!detail.value || reEvaluating.value) return
  reEvaluating.value = true
  try {
    const res = await reEvaluateResume(detail.value.id)
    if (res.success) {
      if (res.data?.note) {
        toast.info(t('recruiting.resume.toast.reEvalIncomplete', { note: res.data.note }))
      } else {
        toast.success(t('recruiting.resume.toast.reEvaluated'))
      }
      // 只刷新详情数据，不重置正在查看的图片索引与备注草稿
      const detailRes = await getResume(detail.value.id)
      if (detailRes.success && detailRes.data) {
        detail.value = detailRes.data
      }
    } else {
      toast.error(res.error || t('recruiting.resume.error.reEvalFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.resume.error.reEvalError'))
  } finally {
    reEvaluating.value = false
  }
}

onMounted(() => {
  loadDetail()
})
</script>
