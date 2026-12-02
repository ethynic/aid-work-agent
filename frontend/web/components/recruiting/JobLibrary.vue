<template>
  <!-- 职位管理列表页：职位浏览/客户端过滤 + 新增入口；编辑/删除/话术在详情页（JobDetail） -->
  <div class="page-container p-5">
    <div class="page-content flex-1 flex flex-col min-h-0">
      <div class="page-toolbar">
        <div class="page-toolbar-left flex-wrap">
          <span class="text-sm font-semibold text-default">{{ $t('recruiting.job.list.title') }}</span>
          <span class="text-muted text-xs">{{ $t('recruiting.job.list.count', { count: filteredJobs.length }) }}</span>
          <!-- 职位量小，列表接口无搜索参数，关键字/状态在前端过滤 -->
          <BaseInput
            v-model="keyword"
            :placeholder="$t('recruiting.job.list.searchPlaceholder')"
            size="sm"
            class="w-44"
          />
          <BaseSelect v-model="statusFilter" size="sm" class="w-32">
            <option value="">{{ $t('recruiting.job.list.allStatuses') }}</option>
            <option value="active">{{ $t('recruiting.job.status.active') }}</option>
            <option value="paused">{{ $t('recruiting.job.status.paused') }}</option>
          </BaseSelect>
        </div>
        <div class="page-toolbar-right">
          <BaseButton size="sm" @click="openCreateJob">{{ $t('recruiting.job.list.add') }}</BaseButton>
        </div>
      </div>

      <div class="table-scroll-wrapper flex-1">
        <BaseTable :columns="columns" :data="filteredJobs" row-key="id" :on-row-click="goDetail">
          <template #job_name="{ row }">
            <span class="text-sm font-medium text-default" :title="row.job_name">{{ row.job_name }}</span>
          </template>
          <template #status="{ row }">
            <BaseBadge :intent="row.status === 'active' ? 'success' : 'neutral'">
              {{ $t(row.status === 'active' ? 'recruiting.job.status.active' : 'recruiting.job.status.paused') }}
            </BaseBadge>
          </template>
          <template #requirements="{ row }">{{ requirementsSummary(row as JobListItem) }}</template>
          <!-- 简历数 · 匹配数（与 boss_jobs_list options.description 统计口径一致） -->
          <template #resumes="{ row }">{{ row.resume_count }} · {{ row.matched_count }}</template>
          <template #script_count="{ row }">{{ $t('recruiting.common.countItems', { count: row.script_count }) }}</template>
          <template #updated_at="{ row }">{{ formatDate(row.updated_at) }}</template>
          <template v-if="loadingJobs" #empty>{{ $t('common.state.loading') }}</template>
          <template v-else-if="!jobs.length" #empty>
            {{ $t('recruiting.job.list.empty') }}
          </template>
          <template v-else #empty>{{ $t('recruiting.job.list.noMatch') }}</template>
        </BaseTable>
      </div>
    </div>

    <!-- 职位新增弹框（编辑在详情页） -->
    <JobFormModal v-model="showCreateModal" :job="null" @saved="loadJobs" />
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
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import { requirementGroups } from './jobRequirementsForm'
import JobFormModal from './JobFormModal.vue'
import { listJobs, type JobListItem } from '@/api/recruitingOperator'
import { jobDetailPath, formatDate } from './recruitingDisplay'

const toast = useToast()
const { t } = useI18n()
const route = useRoute()
const router = useRouter()

// ============== 职位列表 ==============

const jobs = ref<JobListItem[]>([])
const loadingJobs = ref(false)

async function loadJobs() {
  loadingJobs.value = true
  try {
    const res = await listJobs()
    if (res.success && res.data) {
      jobs.value = res.data.items
    } else {
      toast.error(res.error || t('recruiting.job.error.loadListFailed'))
    }
  } finally {
    loadingJobs.value = false
  }
}

// 客户端过滤：关键字（名称包含）+ 状态
const keyword = ref('')
const statusFilter = ref<'' | 'active' | 'paused'>('')

const filteredJobs = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return jobs.value.filter((job) => {
    if (kw && !job.job_name.toLowerCase().includes(kw)) return false
    if (statusFilter.value && job.status !== statusFilter.value) return false
    return true
  })
})

// 普通与 VIP 筛选摘要；评分字段留在详情中。
function requirementsSummary(job: JobListItem): string {
  const groups = requirementGroups(job.job_requirements || {}).filter(group => group.key !== 'scoring')
  return groups.length ? groups.map(group => `${group.title}：${group.entries.map(([label, value]) => `${label} ${value}`).join('、')}`).join(' / ') : t('recruiting.common.notConfigured')
}

const columns = computed(() => [
  { key: 'job_name', label: t('recruiting.job.col.name'), width: '220px' },
  { key: 'status', label: t('recruiting.job.col.status'), width: '80px' },
  { key: 'requirements', label: t('recruiting.job.col.requirements') },
  { key: 'resumes', label: t('recruiting.job.col.resumeMatch'), width: '100px' },
  { key: 'script_count', label: t('recruiting.job.col.scriptCount'), width: '90px' },
  { key: 'updated_at', label: t('recruiting.job.col.updatedAt'), width: '110px' },
])

// 行点击进详情（path 拼接，兼容 demo 与租户前台路由）
function goDetail(row: Record<string, any>) {
  router.push(jobDetailPath(route, row.id as string))
}

function openCreateJob() {
  showCreateModal.value = true
}

const showCreateModal = ref(false)

onMounted(() => {
  loadJobs()
})
</script>
