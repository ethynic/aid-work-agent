<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <AppHeader
      :title="$t('socialMedia.header.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <main class="flex-1 overflow-y-auto">
      <section class="border-b border-default bg-surface">
        <div class="px-6 py-5">
          <div class="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <p class="text-sm text-muted">{{ $t('socialMedia.hero.platform') }}</p>
              <h1 class="mt-1 text-2xl font-semibold text-default">{{ $t('socialMedia.hero.tagline') }}</h1>
            </div>
            <div class="flex flex-wrap gap-2">
              <BaseButton intent="secondary" @click="loadAll">{{ $t('common.button.refresh') }}</BaseButton>
              <BaseButton :disabled="seedingDemo" @click="seedDemoFlow">{{ $t('socialMedia.action.createDemo') }}</BaseButton>
            </div>
          </div>
        </div>
      </section>

      <section class="grid gap-4 px-6 py-5 md:grid-cols-3">
        <div class="rounded-lg border border-default bg-surface p-4">
          <p class="text-sm text-muted">{{ $t('socialMedia.stats.accounts') }}</p>
          <p class="mt-2 text-2xl font-semibold text-default">{{ accounts.length }}</p>
        </div>
        <div class="rounded-lg border border-default bg-surface p-4">
          <p class="text-sm text-muted">{{ $t('socialMedia.stats.plans') }}</p>
          <p class="mt-2 text-2xl font-semibold text-default">{{ plans.length }}</p>
        </div>
        <div class="rounded-lg border border-default bg-surface p-4">
          <p class="text-sm text-muted">{{ $t('socialMedia.stats.jobs') }}</p>
          <p class="mt-2 text-2xl font-semibold text-default">{{ publishJobs.length }}</p>
        </div>
      </section>

      <section class="grid gap-5 px-6 pb-6 xl:grid-cols-[360px_1fr]">
        <div class="space-y-5">
          <BaseCard :title="$t('socialMedia.card.bindAccount')">
            <div class="space-y-3">
              <label class="block text-sm text-default">
                {{ $t('socialMedia.form.platform') }}
                <BaseSelect v-model="accountForm.platform" class="mt-1">
                  <option value="wechat_official">{{ $t('socialMedia.platform.wechat_official') }}</option>
                  <option value="wechat_channels">{{ $t('socialMedia.platform.wechat_channels') }}</option>
                </BaseSelect>
              </label>
              <label class="block text-sm text-default">
                {{ $t('socialMedia.form.accountName') }}
                <BaseInput v-model="accountForm.display_name" class="mt-1" :placeholder="$t('socialMedia.form.accountNamePlaceholder')" />
              </label>
              <label class="block text-sm text-default">
                {{ $t('socialMedia.form.externalId') }}
                <BaseInput v-model="accountForm.external_account_id" class="mt-1" :placeholder="$t('socialMedia.form.externalIdPlaceholder')" />
              </label>
              <BaseButton full-width :disabled="savingAccount" @click="createAccount">
                {{ savingAccount ? $t('common.state.saving') : $t('socialMedia.action.saveAccount') }}
              </BaseButton>
            </div>
          </BaseCard>

          <BaseCard :title="$t('socialMedia.card.createPlan')">
            <div class="space-y-3">
              <label class="block text-sm text-default">
                {{ $t('socialMedia.form.planName') }}
                <BaseInput v-model="planForm.name" class="mt-1" :placeholder="$t('socialMedia.form.planNamePlaceholder')" />
              </label>
              <label class="block text-sm text-default">
                {{ $t('socialMedia.form.goal') }}
                <BaseInput v-model="planForm.goal" class="mt-1" :placeholder="$t('socialMedia.form.goalPlaceholder')" />
              </label>
              <BaseButton full-width intent="secondary" :disabled="savingPlan" @click="createPlan">
                {{ savingPlan ? $t('socialMedia.action.creating') : $t('socialMedia.action.createPlan') }}
              </BaseButton>
            </div>
          </BaseCard>
        </div>

        <div class="space-y-5">
          <BaseCard :title="$t('socialMedia.card.capabilities')">
            <div v-if="accounts.length === 0" class="py-8 text-center text-sm text-muted">{{ $t('socialMedia.empty.accounts') }}</div>
            <div v-else class="overflow-x-auto">
              <table class="w-full min-w-[720px] text-left text-sm">
                <thead class="border-b border-default text-muted">
                  <tr>
                    <th class="py-2 font-medium">{{ $t('socialMedia.table.account') }}</th>
                    <th class="py-2 font-medium">{{ $t('socialMedia.table.platform') }}</th>
                    <th class="py-2 font-medium">{{ $t('socialMedia.table.capability') }}</th>
                    <th class="py-2 font-medium">{{ $t('socialMedia.table.status') }}</th>
                    <th class="py-2 text-right font-medium">{{ $t('common.table.actions') }}</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-default">
                  <tr v-for="account in accounts" :key="account.account_id">
                    <td class="py-3 text-default">{{ account.display_name }}</td>
                    <td class="py-3 text-muted">{{ platformLabel(account.platform) }}</td>
                    <td class="py-3">
                      <div class="flex flex-wrap gap-1">
                        <BaseBadge
                          v-for="cap in supportedCapabilities(account)"
                          :key="cap"
                          :intent="capIntent(cap)"
                          size="sm"
                        >
                          {{ capabilityLabel(cap) }}
                        </BaseBadge>
                      </div>
                    </td>
                    <td class="py-3"><BaseBadge intent="success" size="sm">{{ account.status }}</BaseBadge></td>
                    <td class="py-3 text-right">
                      <BaseButton intent="ghost" size="sm" :disabled="verifyingAccount" @click="refreshAccount(account.account_id)">{{ $t('socialMedia.action.verify') }}</BaseButton>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </BaseCard>

          <BaseCard :title="$t('socialMedia.card.publishQueue')">
            <div v-if="publishJobs.length === 0" class="py-8 text-center text-sm text-muted">{{ $t('socialMedia.empty.jobs') }}</div>
            <div v-else class="grid gap-3">
              <article
                v-for="job in publishJobs"
                :key="job.job_id"
                class="rounded-lg border border-default bg-surface-hover p-4"
              >
                <div class="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                  <div>
                    <div class="flex items-center gap-2">
                      <p class="font-medium text-default">{{ job.account_name || job.account_id }}</p>
                      <BaseBadge :intent="statusIntent(job.status)" size="sm">{{ statusLabel(job.status) }}</BaseBadge>
                    </div>
                    <p class="mt-1 text-sm text-muted">
                      {{ platformLabel(job.platform || '') }} / {{ modeLabel(job.publish_mode) }}
                    </p>
                  </div>
                  <p class="text-sm text-muted">{{ job.created_at ? new Date(job.created_at).toLocaleString(getDisplayLocale()) : '' }}</p>
                </div>
              </article>
            </div>
          </BaseCard>

          <BaseCard :title="$t('socialMedia.card.analytics')">
            <div class="grid gap-3 md:grid-cols-2">
              <div class="rounded-lg bg-surface-hover p-4">
                <p class="text-sm text-muted">{{ $t('socialMedia.analytics.byPlatform') }}</p>
                <p class="mt-2 text-default">{{ overviewText(overview.accounts_by_platform) }}</p>
              </div>
              <div class="rounded-lg bg-surface-hover p-4">
                <p class="text-sm text-muted">{{ $t('socialMedia.analytics.byStatus') }}</p>
                <p class="mt-2 text-default">{{ overviewText(overview.publish_jobs_by_status) }}</p>
              </div>
            </div>
          </BaseCard>
        </div>
      </section>
    </main>

    <div
      v-if="message"
      class="fixed bottom-5 right-5 max-w-sm rounded-lg border px-4 py-3 text-sm shadow-lg"
      :class="messageType === 'success' ? 'border-success-200 bg-success-50 text-success-700' : 'border-danger-200 bg-danger-50 text-danger-700'"
    >
      {{ message }}
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, inject, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getDisplayLocale } from '@/i18n'
import AppHeader from '@/components/AppHeader.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseCard from '@/components/ui/BaseCard.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { socialMediaAPI, type ContentPlan, type PublishJob, type SocialAccount } from '@/api/socialMedia'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar')

const tenantId = computed(() => route.params.tenant_id as string | undefined)
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => tenantAdmin.value ? {
  user_id: tenantAdmin.value.user_id,
  username: tenantAdmin.value.username,
  phone: tenantAdmin.value.phone,
} : null)

const accounts = ref<SocialAccount[]>([])
const plans = ref<ContentPlan[]>([])
const publishJobs = ref<PublishJob[]>([])
const overview = ref({
  publish_jobs_by_status: {} as Record<string, number>,
  accounts_by_platform: {} as Record<string, number>,
})
const savingAccount = ref(false)
const savingPlan = ref(false)
const message = ref('')
const messageType = ref<'success' | 'error'>('success')

const accountForm = ref({
  platform: 'wechat_official',
  display_name: '',
  external_account_id: '',
})
const planForm = ref({
  name: '',
  goal: '',
})

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}

async function handleLogout() {
  await tenantLogout()
  router.push(tenantId.value ? `/t/${tenantId.value}/login` : '/')
}

function showMessage(text: string, type: 'success' | 'error' = 'success') {
  message.value = text
  messageType.value = type
  window.setTimeout(() => {
    if (message.value === text) message.value = ''
  }, 3500)
}

async function loadAll() {
  const [accountRes, planRes, jobRes, overviewRes] = await Promise.all([
    socialMediaAPI.listAccounts(),
    socialMediaAPI.listPlans(),
    socialMediaAPI.listPublishJobs(),
    socialMediaAPI.analyticsOverview(),
  ])
  accounts.value = accountRes.data?.items || []
  plans.value = planRes.data?.items || []
  publishJobs.value = jobRes.data?.items || []
  if (overviewRes.data) overview.value = overviewRes.data
}

async function createAccount() {
  if (!accountForm.value.display_name) {
    showMessage(t('socialMedia.msg.pleaseAccountName'), 'error')
    return
  }
  savingAccount.value = true
  try {
    const res = await socialMediaAPI.createAccount({
      ...accountForm.value,
      auth_type: accountForm.value.platform === 'wechat_official' ? 'credentials' : 'assisted',
      credentials: accountForm.value.platform === 'wechat_official'
        ? { app_id: accountForm.value.external_account_id, app_secret: '' }
        : {},
    })
    if (!res.success) throw new Error(res.error || t('socialMedia.msg.saveFailed'))
    showMessage(t('socialMedia.msg.accountSaved'))
    accountForm.value.display_name = ''
    accountForm.value.external_account_id = ''
    await loadAll()
  } catch (error: any) {
    showMessage(error.message || t('socialMedia.msg.saveAccountFailed'), 'error')
  } finally {
    savingAccount.value = false
  }
}

async function createPlan() {
  if (!planForm.value.name) {
    showMessage(t('socialMedia.msg.pleasePlanName'), 'error')
    return
  }
  savingPlan.value = true
  try {
    const res = await socialMediaAPI.createPlan(planForm.value)
    if (!res.success) throw new Error(res.error || t('socialMedia.msg.createFailed'))
    showMessage(t('socialMedia.msg.planCreated'))
    planForm.value.name = ''
    planForm.value.goal = ''
    await loadAll()
  } catch (error: any) {
    showMessage(error.message || t('socialMedia.msg.createPlanFailed'), 'error')
  } finally {
    savingPlan.value = false
  }
}

// 防重复提交：验证与示例创建均为变更类 API，进行中禁止重复触发
const verifyingAccount = ref(false)
const seedingDemo = ref(false)

async function refreshAccount(accountId: string) {
  if (verifyingAccount.value) return
  verifyingAccount.value = true
  try {
    const res = await socialMediaAPI.refreshCapabilities(accountId)
    if (!res.success) {
      showMessage(res.error || t('socialMedia.msg.verifyFailed'), 'error')
      return
    }
    showMessage(t('socialMedia.msg.capabilitiesRefreshed'))
    await loadAll()
  } finally {
    verifyingAccount.value = false
  }
}

async function seedDemoFlow() {
  if (seedingDemo.value) return
  if (accounts.value.length === 0) {
    showMessage(t('socialMedia.msg.needAccount'), 'error')
    return
  }
  const account = accounts.value[0]
  seedingDemo.value = true
  try {
    const master = await socialMediaAPI.createMaster({
      title: '本周品牌内容母版',
      brief: '围绕产品能力和客户案例生成社媒内容。',
      facts: [{ source: 'manual', text: '示例事实，需运营人员替换为真实来源。' }],
      source_refs: [{ type: 'manual', label: '运营输入' }],
    })
    if (!master.success || !master.data?.master_id) throw new Error(master.error || t('socialMedia.msg.masterCreateFailed'))
    const variant = await socialMediaAPI.createVariant(master.data.master_id, {
      account_id: account.account_id,
      content_type: account.platform === 'wechat_channels' ? 'video' : 'article',
      content: {
        title: '本周品牌内容草稿',
        digest: '聚焦客户价值与业务成果。',
        body: '这是一份待审核的示例内容，请运营人员补充真实素材和事实来源。',
        description: '这是一份待审核的视频号示例描述。',
      },
    })
    if (!variant.success || !variant.data?.variant_id) throw new Error(variant.error || t('socialMedia.msg.variantCreateFailed'))
    await socialMediaAPI.submitReview(variant.data.variant_id)
    await socialMediaAPI.approveVariant(variant.data.variant_id, '示例流程审核通过')
    // 按账号实际支持的能力选发布模式；都不支持（如 stub 连接器）则明确提示，不盲目 fallback
    const caps = supportedCapabilities(account)
    const publishMode = caps.includes('api_publish')
      ? 'immediate'
      : caps.includes('assisted_publish')
        ? 'assisted'
        : null
    if (!publishMode) {
      throw new Error(t('socialMedia.msg.publishUnsupported'))
    }
    await socialMediaAPI.createPublishJob({ variant_id: variant.data.variant_id, publish_mode: publishMode })
    showMessage(t('socialMedia.msg.demoQueued'))
    await loadAll()
  } catch (error: any) {
    showMessage(error.message || t('socialMedia.msg.demoFailed'), 'error')
  } finally {
    seedingDemo.value = false
  }
}

function supportedCapabilities(account: SocialAccount): string[] {
  const caps = account.capabilities_json?.supported || []
  return Array.isArray(caps) ? caps : []
}

function platformLabel(platform: string) {
  const map: Record<string, string> = {
    wechat_official: 'socialMedia.platform.wechat_official',
    wechat_channels: 'socialMedia.platform.wechat_channels',
  }
  const key = map[platform]
  return key ? t(key) : (platform || t('socialMedia.platform.unknown'))
}

function capabilityLabel(capability: string) {
  const map: Record<string, string> = {
    account_credentials: 'socialMedia.capability.account_credentials',
    remote_draft: 'socialMedia.capability.remote_draft',
    api_publish: 'socialMedia.capability.api_publish',
    assisted_publish: 'socialMedia.capability.assisted_publish',
    scheduled_publish: 'socialMedia.capability.scheduled_publish',
    publish_status: 'socialMedia.capability.publish_status',
    api_analytics: 'socialMedia.capability.api_analytics',
    data_import: 'socialMedia.capability.data_import',
  }
  const key = map[capability]
  return key ? t(key) : capability
}

function capIntent(capability: string) {
  if (capability === 'api_publish') return 'success'
  if (capability === 'assisted_publish') return 'warning'
  if (capability.includes('analytics') || capability.includes('import')) return 'info'
  return 'neutral'
}

function statusLabel(status: string) {
  const map: Record<string, string> = {
    scheduled: 'socialMedia.publishStatus.scheduled',
    queued: 'socialMedia.publishStatus.queued',
    submitted: 'socialMedia.publishStatus.submitted',
    published: 'socialMedia.publishStatus.published',
    ready_for_manual_publish: 'socialMedia.publishStatus.ready_for_manual_publish',
    manually_confirmed: 'socialMedia.publishStatus.manually_confirmed',
    status_unknown: 'socialMedia.publishStatus.status_unknown',
    failed: 'socialMedia.publishStatus.failed',
    cancelled: 'socialMedia.publishStatus.cancelled',
  }
  const key = map[status]
  return key ? t(key) : status
}

function statusIntent(status: string) {
  if (['published', 'manually_confirmed'].includes(status)) return 'success'
  if (['ready_for_manual_publish', 'submitted', 'status_unknown'].includes(status)) return 'warning'
  if (status === 'failed') return 'danger'
  return 'info'
}

function modeLabel(mode: string) {
  const map: Record<string, string> = {
    immediate: 'socialMedia.publishMode.immediate',
    scheduled: 'socialMedia.publishMode.scheduled',
    assisted: 'socialMedia.publishMode.assisted',
  }
  const key = map[mode]
  return key ? t(key) : mode
}

function overviewText(data: Record<string, number>) {
  const entries = Object.entries(data || {})
  if (entries.length === 0) return t('socialMedia.analytics.noData')
  return entries.map(([key, count]) => `${statusLabel(platformLabel(key))}: ${count}`).join(t('socialMedia.analytics.join'))
}

onMounted(loadAll)
</script>
