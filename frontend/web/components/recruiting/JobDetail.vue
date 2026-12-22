<template>
  <!-- 职位详情页：基本信息 / 沟通话术 / 关联简历 三个 tab（从 JobLibrary 同页详情拆出，路由化） -->
  <div class="page-container p-5">
    <!-- ============== 顶部工具栏 ============== -->
    <div class="page-toolbar">
      <div class="page-toolbar-left flex-wrap">
        <BaseButton size="sm" intent="secondary" @click="goBack">{{ $t('recruiting.common.backList') }}</BaseButton>
        <template v-if="job">
          <span class="text-sm font-medium text-default" :title="job.job_name">{{ job.job_name }}</span>
          <BaseBadge :intent="job.status === 'active' ? 'success' : 'neutral'">
            {{ $t(job.status === 'active' ? 'recruiting.job.status.active' : 'recruiting.job.status.paused') }}
          </BaseBadge>
          <BaseButton
            size="sm"
            :intent="job.status === 'active' ? 'secondary' : 'primary'"
            :disabled="togglingStatus"
            @click="handleToggleStatus"
          >
            {{ togglingStatus ? $t('recruiting.job.action.toggling') : (job.status === 'active' ? $t('recruiting.job.action.pause') : $t('recruiting.job.action.resume')) }}
          </BaseButton>
          <BaseButton size="sm" @click="showEditModal = true">{{ $t('common.button.edit') }}</BaseButton>
          <BaseButton size="sm" intent="danger-ghost" :disabled="deletingJob" @click="handleDeleteJob">{{ $t('common.button.delete') }}</BaseButton>
        </template>
      </div>
    </div>

    <div v-if="loading" class="page-content p-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>

    <template v-else-if="job">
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
      <div class="flex-1 min-h-0 overflow-y-auto pr-1 pt-4 space-y-4">
        <!-- ── 基本信息 ── -->
        <template v-if="activeTab === 'basic-info'">
          <div class="rounded-lg border border-default bg-white p-4 space-y-3">
            <div class="flex items-center gap-3 text-sm">
              <span class="text-muted w-20 flex-shrink-0">{{ $t('recruiting.job.detail.threshold') }}</span>
              <span class="text-default">{{ $t('recruiting.job.detail.thresholdValue', { score: job.match_threshold }) }}</span>
              <span class="text-xs text-muted">{{ $t('recruiting.job.detail.thresholdHint') }}</span>
            </div>
            <div class="flex items-start gap-2 text-sm">
              <span class="text-muted w-20 flex-shrink-0">{{ $t('recruiting.job.greeting.label') }}</span>
              <span class="text-default">{{ $t('recruiting.job.greeting.' + (job.greeting_mode || 'unset')) }}</span>
            </div>
            <BossPollSettings :key="job.id" :job-id="job.id" />
            <div class="pt-3 border-t border-default">
              <div class="text-sm font-medium text-default mb-2">{{ $t('recruiting.job.detail.requirements') }}</div>
              <div v-if="requirementsGroups.length" class="space-y-4">
                <section v-for="group in requirementsGroups" :key="group.key" class="space-y-1.5">
                  <h5 class="text-sm font-medium text-default">{{ group.title }}</h5>
                  <p v-if="group.key === 'vip'" class="text-xs text-warning-700">{{ $t('recruiting.job.detail.vipHint') }}</p>
                  <div v-for="[label, value] in group.entries" :key="label" class="flex flex-col sm:flex-row gap-1 text-sm">
                    <span class="text-muted sm:w-28 flex-shrink-0">{{ label }}</span>
                    <span class="text-default break-words min-w-0">{{ value }}</span>
                  </div>
                </section>
              </div>
              <div v-else class="text-muted text-sm">{{ $t('recruiting.common.notConfigured') }}</div>
            </div>
            <div class="pt-3 border-t border-default">
              <div class="text-sm font-medium text-default mb-1">{{ $t('recruiting.job.detail.notes') }}</div>
              <div v-if="job.notes" class="text-sm text-default whitespace-pre-wrap">{{ job.notes }}</div>
              <div v-else class="text-muted text-sm">{{ $t('recruiting.common.notFilled') }}</div>
            </div>
          </div>
        </template>

        <!-- ── 沟通话术（按分类分组卡片） ── -->
        <template v-else-if="activeTab === 'scripts'">
          <div class="flex justify-end">
            <BaseButton size="sm" @click="openCreateScript">{{ $t('recruiting.job.action.newScript') }}</BaseButton>
          </div>
          <div
            v-for="group in job.script_groups"
            :key="group.category"
            class="rounded-lg border border-default bg-white p-4"
          >
            <div class="flex items-center gap-2 mb-3">
              <BaseBadge :intent="categoryIntent(group.category)">{{ scriptCategoryLabel(group.category) }}</BaseBadge>
              <span class="text-xs text-muted">{{ $t('recruiting.common.countItems', { count: group.scripts.length }) }}</span>
            </div>
            <p
              v-if="group.category === '主动应答'"
              data-test="auto-reply-hint"
              class="text-xs text-muted mb-3"
            >{{ $t('recruiting.job.script.autoReplyHint') }}</p>
            <div class="space-y-3">
              <div
                v-for="script in group.scripts"
                :key="script.id"
                class="rounded-md border border-default bg-gray-50 p-3"
              >
                <div class="flex items-start justify-between gap-2 mb-1.5">
                  <span class="text-sm font-medium text-default">{{ script.title }}</span>
                  <div class="flex gap-1 flex-shrink-0">
                    <BaseButton intent="secondary" size="sm" class="whitespace-nowrap text-xs" @click="copyScript(script)">{{ $t('recruiting.common.copy') }}</BaseButton>
                    <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openEditScript(script)">{{ $t('common.button.edit') }}</BaseButton>
                    <BaseButton intent="danger-ghost" size="sm" :disabled="deletingScript" class="whitespace-nowrap text-xs" @click="handleDeleteScript(script)">{{ $t('common.button.delete') }}</BaseButton>
                  </div>
                </div>
                <p class="text-sm text-default leading-relaxed whitespace-pre-wrap">{{ script.content }}</p>
              </div>
            </div>
          </div>
          <div v-if="!job.script_count" class="rounded-lg border border-default bg-white p-4 text-muted text-sm">
            {{ $t('recruiting.job.script.empty') }}
          </div>
        </template>

        <!-- ── 关联简历（job_id 硬关联，服务端筛选 + 分页） ── -->
        <template v-else-if="activeTab === 'linked-resumes'">
          <div class="table-scroll-wrapper">
            <BaseTable :columns="resumeColumns" :data="linkedResumes" row-key="id">
              <template #candidate_name="{ row }">{{ row.candidate_name || '-' }}</template>
              <template #match="{ row }">
                <BaseBadge :intent="matchIntent(row.match_status)">{{ matchText(row) }}</BaseBadge>
              </template>
              <template #status="{ row }">
                <BaseBadge :intent="statusIntent(row.status)">{{ statusLabel(row.status) }}</BaseBadge>
              </template>
              <template #fetched_at="{ row }">{{ formatDate(row.fetched_at) }}</template>
              <template #actions="{ row }">
                <BaseButton
                  intent="ghost"
                  size="sm"
                  class="whitespace-nowrap text-xs"
                  @click="goResumeDetail(row.id)"
                >{{ $t('recruiting.job.action.view') }}</BaseButton>
              </template>
              <template v-if="loadingResumes" #empty>{{ $t('common.state.loading') }}</template>
              <template v-else #empty>{{ $t('recruiting.job.detail.noLinkedResumes') }}</template>
            </BaseTable>
          </div>
          <BasePagination
            v-model:current-page="resumePage"
            v-model:page-size="resumePageSize"
            :total="resumeTotal"
            :show-size-changer="false"
            @change="loadLinkedResumes"
          />
        </template>
      </div>
    </template>

    <div v-else class="page-content p-4 text-muted text-sm">{{ $t('recruiting.job.detail.notFound') }}</div>

    <!-- ============== 职位编辑弹框 ============== -->
    <JobFormModal v-model="showEditModal" :job="job" @saved="onJobSaved" />

    <!-- ============== 话术新增/编辑弹框 ============== -->
    <BaseModal v-model="showScriptModal" :title="scriptForm.id ? $t('recruiting.job.script.editTitle') : $t('recruiting.job.script.addTitle')">
      <div class="space-y-4">
        <div>
          <label class="form-label">{{ $t('recruiting.job.script.field.category') }} <span class="form-required">*</span></label>
          <BaseSelect v-model="scriptForm.category">
            <option v-for="cat in JOB_SCRIPT_CATEGORIES" :key="cat" :value="cat">{{ scriptCategoryLabel(cat) }}</option>
          </BaseSelect>
        </div>
        <div>
          <label class="form-label">{{ $t('recruiting.job.script.field.title') }} <span class="form-required">*</span></label>
          <BaseInput v-model="scriptForm.title" :placeholder="$t('recruiting.job.script.placeholder.title')" />
        </div>
        <div>
          <label class="form-label">{{ $t('recruiting.job.script.field.content') }} <span class="form-required">*</span></label>
          <textarea
            v-model="scriptForm.content"
            rows="6"
            class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500"
            :placeholder="$t('recruiting.job.script.placeholder.content')"
          />
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" :disabled="submitting" @click="showScriptModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="!canSubmitScript || submitting" @click="handleSubmitScript">
          {{ submitting ? $t('recruiting.common.submitting') : $t('common.button.save') }}
        </BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BossPollSettings from './BossPollSettings.vue'
import { requirementGroups } from './jobRequirementsForm'
import JobFormModal from './JobFormModal.vue'
import {
  getJob,
  updateJob,
  deleteJob,
  createJobScript,
  updateJobScript,
  deleteJobScript,
  listResumes,
  JOB_SCRIPT_CATEGORIES,
  type JobDetail,
  type JobScript,
  type ResumeListItem,
} from '@/api/recruitingOperator'
import {
  statusLabel,
  statusIntent,
  matchIntent,
  matchText,
  formatDate,
  jobListPath,
  resumeDetailPath,
} from './recruitingDisplay'

const toast = useToast()
const { t } = useI18n()
const route = useRoute()
const router = useRouter()

// 路由参数 jobId（demo 与租户前台同形）
const jobId = computed(() => String(route.params.jobId || ''))

// 分类徽标色（与简历状态徽标同风格）
function categoryIntent(category: string): 'info' | 'success' | 'warning' | 'neutral' {
  const map: Record<string, 'info' | 'success' | 'warning' | 'neutral'> = {
    初次开场: 'info',
    了解摸底: 'neutral',
    追问细节: 'warning',
    邀约推进: 'success',
    主动应答: 'success',
  }
  return map[category] || 'neutral'
}

// 分类展示映射（B13）：存储值为后端匹配语义常量（中文），展示走 locale key，未知值原样返回
const SCRIPT_CATEGORY_KEYS: Record<string, string> = {
  初次开场: 'recruiting.job.script.category.initial',
  了解摸底: 'recruiting.job.script.category.explore',
  追问细节: 'recruiting.job.script.category.followup',
  邀约推进: 'recruiting.job.script.category.invite',
  主动应答: 'recruiting.job.script.category.autoReply',
}

function scriptCategoryLabel(category: string): string {
  const key = SCRIPT_CATEGORY_KEYS[category]
  return key ? t(key) : category
}

// ============== 职位详情加载 ==============

const job = ref<JobDetail | null>(null)
const loading = ref(true)

async function loadJob() {
  loading.value = true
  try {
    const res = await getJob(jobId.value)
    if (res.success && res.data) {
      job.value = res.data
    } else {
      job.value = null
      toast.error(res.error || t('recruiting.job.error.loadFailed'))
    }
  } catch (e: any) {
    // 网络异常兜底：置空详情并明确报错，由 onMounted 据此跳过关联简历加载
    job.value = null
    toast.error(e.message || t('recruiting.job.error.loadError'))
  } finally {
    loading.value = false
  }
}

// 编辑弹框保存成功：用返回的最新详情刷新视图
function onJobSaved(saved: JobDetail) {
  job.value = saved
}

function goBack() {
  // 优先浏览器后退（回到列表时保住上一页的 URL query 筛选条件）；
  // 无历史（新标签直接打开详情）时回列表默认页
  if ((window.history.state as { back?: string } | null)?.back) {
    router.back()
  } else {
    router.push(jobListPath(route))
  }
}

// ============== Tab 切换 ==============

type TabKey = 'basic-info' | 'scripts' | 'linked-resumes'

const activeTab = ref<TabKey>('basic-info')

// tab 标签带计数（话术数来自职位详情，关联简历数来自分页查询 total）
const tabs = computed<Array<{ key: TabKey; label: string }>>(() => [
  { key: 'basic-info', label: t('recruiting.job.tab.basic') },
  { key: 'scripts', label: t('recruiting.job.tab.scripts', { count: job.value?.script_count ?? 0 }) },
  { key: 'linked-resumes', label: t('recruiting.job.tab.linkedResumes', { count: resumeTotal.value }) },
])

// ============== 基本信息 tab ==============

// 要求明细行（未配置的维度不出现；全部未配置显示「未配置」）
const requirementsGroups = computed(() => requirementGroups(job.value?.job_requirements || {}))

// ============== 状态切换 / 删除 ==============

const togglingStatus = ref(false)
const deletingJob = ref(false)
const deletingScript = ref(false)

// 状态互切：active ↔ paused，confirm 后 updateJob
async function handleToggleStatus() {
  const current = job.value
  if (!current || togglingStatus.value) return
  const target = current.status === 'active' ? 'paused' : 'active'
  const confirmed = target === 'paused'
    ? confirm(t('recruiting.job.confirm.pause', { name: current.job_name }))
    : confirm(t('recruiting.job.confirm.resume', { name: current.job_name }))
  if (!confirmed) return
  togglingStatus.value = true
  try {
    const res = await updateJob(current.id, { status: target })
    if (res.success && res.data) {
      toast.success(target === 'paused' ? t('recruiting.job.toast.paused') : t('recruiting.job.toast.resumed'))
      job.value = res.data
    } else {
      toast.error(res.error || t('recruiting.common.statusUpdateFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.statusUpdateError'))
  } finally {
    togglingStatus.value = false
  }
}

async function handleDeleteJob() {
  if (deletingJob.value) return
  const current = job.value
  if (!current) return
  if (!confirm(t('recruiting.job.confirm.delete', { name: current.job_name, count: current.script_count }))) return
  deletingJob.value = true
  try {
    const res = await deleteJob(current.id)
    if (res.success) {
      toast.success(t('recruiting.job.toast.deleted'))
      router.push(jobListPath(route))
    } else {
      toast.error(res.error || t('recruiting.common.deleteFailed'))
    }
  } finally {
    deletingJob.value = false
  }
}

const showEditModal = ref(false)

// ============== 关联简历 tab ==============

const linkedResumes = ref<ResumeListItem[]>([])
const resumeTotal = ref(0)
const resumePage = ref(1)
const resumePageSize = ref(20)
const loadingResumes = ref(false)

async function loadLinkedResumes() {
  if (!jobId.value) return
  loadingResumes.value = true
  try {
    const res = await listResumes({
      page: resumePage.value,
      page_size: resumePageSize.value,
      job_id: jobId.value,
    })
    if (res.success && res.data) {
      linkedResumes.value = res.data.items
      resumeTotal.value = res.data.total
    } else {
      toast.error(res.error || t('recruiting.job.error.loadResumesFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.job.error.loadResumesError'))
  } finally {
    loadingResumes.value = false
  }
}

const resumeColumns = computed(() => [
  { key: 'candidate_name', label: t('recruiting.job.col.candidate'), width: '160px' },
  { key: 'match', label: t('recruiting.job.col.match'), width: '90px' },
  { key: 'status', label: t('recruiting.job.col.status'), width: '100px' },
  { key: 'fetched_at', label: t('recruiting.job.col.fetchedAt'), width: '120px' },
  { key: 'actions', label: t('common.table.actions'), width: '90px' },
])

function goResumeDetail(id: number) {
  router.push(resumeDetailPath(route, id))
}

// ============== 话术新增/编辑/删除/复制 ==============

const showScriptModal = ref(false)
const submitting = ref(false)
const scriptForm = ref<{ id: string; category: string; title: string; content: string }>({
  id: '', category: JOB_SCRIPT_CATEGORIES[0], title: '', content: '',
})

const canSubmitScript = computed(
  () => scriptForm.value.title.trim().length > 0 && scriptForm.value.content.trim().length > 0
)

function openCreateScript() {
  scriptForm.value = { id: '', category: JOB_SCRIPT_CATEGORIES[0], title: '', content: '' }
  showScriptModal.value = true
}

function openEditScript(script: JobScript) {
  scriptForm.value = {
    id: script.id,
    category: script.category,
    title: script.title,
    content: script.content,
  }
  showScriptModal.value = true
}

async function handleSubmitScript() {
  if (submitting.value) return
  if (!canSubmitScript.value || !job.value) return
  submitting.value = true
  try {
    const payload = {
      category: scriptForm.value.category,
      title: scriptForm.value.title.trim(),
      content: scriptForm.value.content.trim(),
    }
    const res = scriptForm.value.id
      ? await updateJobScript(scriptForm.value.id, payload)
      : await createJobScript(job.value.id, payload)
    if (res.success) {
      toast.success(scriptForm.value.id ? t('recruiting.job.toast.scriptUpdated') : t('recruiting.job.toast.scriptCreated'))
      showScriptModal.value = false
      await loadJob()
    } else {
      toast.error(res.error || t('recruiting.common.saveFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('recruiting.common.saveError'))
  } finally {
    submitting.value = false
  }
}

async function handleDeleteScript(script: JobScript) {
  if (deletingScript.value) return
  if (!confirm(t('recruiting.job.confirm.deleteScript', { title: script.title }))) return
  deletingScript.value = true
  try {
    const res = await deleteJobScript(script.id)
    if (res.success) {
      toast.success(t('recruiting.job.toast.scriptDeleted'))
      await loadJob()
    } else {
      toast.error(res.error || t('recruiting.common.deleteFailed'))
    }
  } finally {
    deletingScript.value = false
  }
}

// 一键复制正文（话术里的 {{占位符}} 复制后手动替换）
async function copyScript(script: JobScript) {
  try {
    await navigator.clipboard.writeText(script.content)
    toast.success(t('recruiting.job.toast.scriptCopied'))
  } catch {
    toast.error(t('recruiting.common.copyFailed'))
  }
}

onMounted(async () => {
  await loadJob()
  // 职位加载失败（不存在/网络异常）时不再发起关联简历查询：job_id 必无效，避免双 toast
  if (job.value) {
    loadLinkedResumes()
  }
})
</script>
