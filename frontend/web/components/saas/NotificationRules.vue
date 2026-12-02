<template>
  <div class="h-full flex flex-col bg-gray-50">
    <AppHeader
      :title="$t('saasTenant.notificationRules.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
      <template #menu-items="{ closeMenu }">
        <button @click="goToChat(); closeMenu()">{{ $t('saasTenant.notificationRules.backToChat') }}</button>
      </template>
    </AppHeader>

    <div class="flex-1 overflow-y-auto p-6">
      <div>
        <!-- 通知规则 -->
        <div class="bg-white rounded-xl shadow-sm border border-default p-6">
          <div class="flex items-start justify-between mb-4 gap-4">
            <div>
              <h2 class="text-base font-semibold text-default">{{ $t('saasTenant.notificationRules.heading') }}</h2>
              <!-- 帮助文案与《智能体后台操作指引》8.8 同步：预置事件变化时须同步更新（i18n 抽词，中英 locale 同步改） -->
              <p class="text-xs text-muted mt-1 leading-relaxed">
                {{ $t('saasTenant.notificationRules.helpIntro') }}
              </p>
              <HelpExpand :label="$t('saasTenant.notificationRules.helpQuestion')" class="mt-1.5">
                <ul class="list-disc pl-4 space-y-1">
                  <li><span class="text-default font-medium">{{ $t('saasTenant.notificationRules.help.creditLowLabel') }}</span>：{{ $t('saasTenant.notificationRules.help.creditLowDesc') }}</li>
                  <li><span class="text-default font-medium">{{ $t('saasTenant.notificationRules.help.tenantExpiryLabel') }}</span>：{{ $t('saasTenant.notificationRules.help.tenantExpiryDesc') }}</li>
                  <li><span class="text-default font-medium">{{ $t('saasTenant.notificationRules.help.abuseLabel') }}</span>：{{ $t('saasTenant.notificationRules.help.abuseDesc') }}</li>
                  <li><span class="text-default font-medium">{{ $t('saasTenant.notificationRules.help.leadLabel') }}</span>：{{ $t('saasTenant.notificationRules.help.leadDesc') }}</li>
                  <li><span class="text-default font-medium">{{ $t('saasTenant.notificationRules.help.scheduledLabel') }}</span>：{{ $t('saasTenant.notificationRules.help.scheduledDesc') }}</li>
                </ul>
                <p class="mt-2">{{ $t('saasTenant.notificationRules.help.outbound') }}</p>
              </HelpExpand>
            </div>
            <div class="flex items-center gap-2 flex-shrink-0">
              <button
                v-if="queryFiltered"
                @click="clearQueryFilter"
                class="text-xs text-primary-600 hover:text-primary-700 underline"
              >{{ $t('saasTenant.notificationRules.clearFilter') }}</button>
              <BaseButton size="md" @click="openCreate">{{ $t('saasTenant.notificationRules.createRule') }}</BaseButton>
            </div>
          </div>

          <div v-if="loading" class="text-center py-8 text-muted text-sm">{{ $t('common.state.loading') }}</div>

          <template v-else>
            <BaseTable :columns="columns" :data="pagedRules" row-key="rule_id">
              <template #seq="{ index }">{{ seqNumber(index) }}</template>
              <template #event_type="{ row }">{{ eventLabel(row.event_type) }}</template>
              <template #conditions="{ row }">{{ conditionLabel(row as NotificationRule) }}</template>
              <template #recipient_mode="{ row }">{{ recipientLabel(row.recipient_mode) }}</template>
              <template #active_targets="{ row }">
                <span v-if="row.active_targets > 0">{{ $t('saasTenant.notificationRules.activeTargets', { count: row.active_targets }) }}</span>
                <span v-else class="text-muted">{{ $t('saasTenant.notificationRules.inSiteOnly') }}</span>
              </template>
              <template #enabled="{ row }">
                <BaseBadge :intent="row.enabled ? 'success' : 'neutral'">
                  {{ row.enabled ? $t('saasTenant.notificationRules.stateEnabled') : $t('saasTenant.notificationRules.stateDisabled') }}
                </BaseBadge>
              </template>
              <template #actions="{ row }">
                <div class="flex gap-1 justify-center">
                  <BaseButton size="sm" intent="ghost" class="whitespace-nowrap text-xs" @click="openEdit(row as NotificationRule)">{{ $t('common.button.edit') }}</BaseButton>
                  <BaseButton
                    v-if="!row.is_system"
                    size="sm" intent="danger-ghost" class="whitespace-nowrap text-xs"
                    :disabled="deletingRule"
                    @click="handleDelete(row as NotificationRule)"
                  >{{ $t('common.button.delete') }}</BaseButton>
                </div>
              </template>
            </BaseTable>

            <BasePagination
              v-model:currentPage="currentPage"
              v-model:pageSize="pageSize"
              :total="filteredRules.length"
              class="mt-4"
            />
          </template>
        </div>
      </div>
    </div>

    <!-- 规则编辑弹框 -->
    <BaseModal v-model="showModal" :title="modalTitle" size="lg">
      <div class="space-y-4">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.modal.ruleName') }} <span class="text-danger-500">*</span></label>
            <BaseInput
              v-model="form.name"
              :state="form.name && form.name.trim().length <= 64 ? 'default' : 'error'"
              :disabled="editing?.is_system"
              :placeholder="$t('saasTenant.notificationRules.modal.namePlaceholder')"
            />
            <p v-if="editing?.is_system" class="text-xs text-muted mt-1">{{ $t('saasTenant.notificationRules.modal.systemNameFixed') }}</p>
          </div>
          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.modal.eventType') }} <span class="text-danger-500">*</span></label>
            <BaseSelect v-model="form.event_type" :disabled="!!editing">
              <option v-for="opt in EVENT_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </BaseSelect>
            <p v-if="editing" class="text-xs text-muted mt-1">{{ $t('saasTenant.notificationRules.modal.eventLocked') }}</p>
          </div>
        </div>

        <!-- 匹配条件（仅留资事件支持渠道/客服账号两层） -->
        <div v-if="form.event_type === 'lead.captured'">
          <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.modal.matchScope') }}</label>
          <div class="grid grid-cols-2 gap-2">
            <button
              type="button"
              @click="form.scope = 'channel'; form.kf_config_id = ''"
              :class="[
                'px-3 py-2 rounded-lg border text-sm transition-colors text-left',
                form.scope === 'channel'
                  ? 'border-primary-500 bg-primary-50 text-primary-700 font-medium'
                  : 'border-gray-200 text-gray-600 hover:border-gray-300'
              ]"
            >
              {{ $t('saasTenant.notificationRules.modal.scopeChannel') }}
              <span class="block text-xs font-normal mt-0.5">{{ $t('saasTenant.notificationRules.modal.scopeChannelDesc') }}</span>
            </button>
            <button
              type="button"
              @click="form.scope = 'kf_config'"
              :class="[
                'px-3 py-2 rounded-lg border text-sm transition-colors text-left',
                form.scope === 'kf_config'
                  ? 'border-primary-500 bg-primary-50 text-primary-700 font-medium'
                  : 'border-gray-200 text-gray-600 hover:border-gray-300'
              ]"
            >
              {{ $t('saasTenant.notificationRules.modal.scopeKf') }}
              <span class="block text-xs font-normal mt-0.5">{{ $t('saasTenant.notificationRules.modal.scopeKfDesc') }}</span>
            </button>
          </div>
          <div v-if="form.scope === 'kf_config'" class="mt-3">
            <label class="block text-sm text-default mb-1">
              {{ $t('saasTenant.notificationRules.modal.kfAccountLabel') }}<span class="text-danger-500">*</span>
            </label>
            <div v-if="kfConfigOptions.length === 0" class="text-xs text-muted py-2">
              {{ $t('saasTenant.notificationRules.modal.noKfConfig') }}
            </div>
            <BaseSelect v-else v-model="form.kf_config_id">
              <option value="">{{ $t('saasTenant.notificationRules.modal.selectKf') }}</option>
              <option v-for="opt in kfSelectOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </BaseSelect>
          </div>
        </div>
        <!-- 定时任务通知：4 类任务事件复选（缺省全选），仅被任务选用后生效 -->
        <div v-else-if="form.event_type === 'scheduled.task'">
          <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.modal.taskEventsLabel') }}</label>
          <div class="flex flex-wrap gap-3">
            <label
              v-for="opt in TASK_EVENT_OPTIONS"
              :key="opt.value"
              class="flex items-center gap-1.5 text-sm text-default cursor-pointer"
            >
              <input
                type="checkbox"
                :checked="form.taskEvents.includes(opt.value)"
                @change="toggleTaskEvent(opt.value)"
                class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
              />
              {{ opt.label }}
            </label>
          </div>
          <p class="text-xs text-muted mt-2">
            {{ $t('saasTenant.notificationRules.modal.taskEventsHint') }}
          </p>
        </div>
        <div v-else-if="form.event_type" class="text-xs text-muted">
          {{ $t('saasTenant.notificationRules.modal.tenantLevelHint', { event: eventLabel(form.event_type) }) }}
        </div>

        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.column.recipient') }}</label>
            <!-- scheduled.task 站内信恒发任务属主（占位只读，规则只决定外发渠道） -->
            <BaseSelect v-if="form.event_type !== 'scheduled.task'" v-model="form.recipient_mode">
              <option v-for="opt in RECIPIENT_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </BaseSelect>
            <div v-else class="px-3 py-2 rounded-lg border border-default bg-gray-50 text-sm text-default">
              {{ $t('saasTenant.notificationRules.modal.taskOwnerFixed') }}
              <span class="block text-xs text-muted mt-0.5">{{ $t('saasTenant.notificationRules.modal.taskOwnerHint') }}</span>
            </div>
          </div>
        </div>

        <div>
          <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.modal.enabledLabel') }}</label>
          <label class="flex items-center gap-2 text-sm text-default cursor-pointer">
            <input
              type="checkbox"
              v-model="form.enabled"
              class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
            />
            {{ $t('saasTenant.notificationRules.modal.enableRule') }}
          </label>
        </div>

        <!-- 外发目标（新增模式入本地队列，保存规则后逐个登记） -->
        <div class="border-t border-default pt-4">
          <div class="flex items-center justify-between mb-2">
            <label class="block text-sm text-default">{{ $t('saasTenant.notificationRules.targets.title') }}</label>
            <BaseButton v-if="!addingTarget" size="sm" intent="secondary" @click="startAddingTarget">{{ $t('saasTenant.notificationRules.targets.addTarget') }}</BaseButton>
          </div>
          <p class="text-xs text-muted mb-3">
            {{ $t('saasTenant.notificationRules.targets.hint') }}
          </p>

          <!-- 编辑模式：已保存目标 -->
          <template v-if="editing">
            <div v-if="ruleTargets.length === 0 && !addingTarget" class="text-xs text-muted py-2">
              {{ $t('saasTenant.notificationRules.targets.empty') }}
            </div>
            <div v-for="t in ruleTargets" :key="t.target_id"
              class="flex items-center justify-between py-2 border-b border-default last:border-b-0 gap-2">
              <div class="min-w-0 text-sm text-default">
                <span class="font-medium">{{ providerLabel(t.provider) }}</span>
                <span v-if="t.configuration_display" class="text-xs text-muted ml-2 break-all">{{ t.configuration_display }}</span>
              </div>
              <div class="flex gap-2 flex-shrink-0">
                <BaseButton size="sm" intent="ghost" :disabled="testingId === t.target_id" @click="handleTargetTest(t)">
                  {{ testingId === t.target_id ? $t('saasTenant.notificationRules.targets.testing') : $t('saasTenant.notificationRules.targets.test') }}
                </BaseButton>
                <BaseButton size="sm" intent="danger-ghost" :disabled="revokingTarget" @click="handleTargetRevoke(t)">{{ $t('saasTenant.notificationRules.targets.revoke') }}</BaseButton>
              </div>
            </div>
          </template>
          <!-- 新增模式：待登记队列 -->
          <template v-else>
            <div v-if="pendingTargets.length === 0 && !addingTarget" class="text-xs text-muted py-2">
              {{ $t('saasTenant.notificationRules.targets.empty') }}
            </div>
            <div v-for="(t, i) in pendingTargets" :key="i"
              class="flex items-center justify-between py-2 border-b border-default last:border-b-0 gap-2">
              <div class="min-w-0 text-sm text-default">
                <span class="font-medium">{{ providerLabel(t.provider) }}</span>
                <span class="text-xs text-muted ml-2 break-all">{{ t.configValue }}</span>
              </div>
              <BaseButton size="sm" intent="danger-ghost" class="flex-shrink-0" @click="removePendingTarget(i)">{{ $t('saasTenant.notificationRules.targets.remove') }}</BaseButton>
            </div>
            <p v-if="pendingTargets.length > 0" class="text-xs text-muted mt-1">{{ $t('saasTenant.notificationRules.targets.registerAfterSave') }}</p>
          </template>

          <div v-if="addingTarget" class="mt-3 space-y-3 bg-gray-50 rounded-lg p-3">
            <div class="grid grid-cols-2 gap-2">
              <div>
                <label class="block text-sm text-default mb-1">{{ $t('saasTenant.notificationRules.targets.providerLabel') }}</label>
                <BaseSelect v-model="newTarget.provider">
                  <option v-for="opt in PROVIDER_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                </BaseSelect>
              </div>
              <div>
                <label class="block text-sm text-default mb-1">
                  {{ newTarget.provider === 'smtp' ? $t('saasTenant.notificationRules.targets.emailAddr') : $t('saasTenant.notificationRules.targets.webhookAddr') }}
                </label>
                <BaseInput v-model="newTarget.configValue"
                  :placeholder="newTarget.provider === 'smtp' ? 'name@example.com' : 'https://...'" />
              </div>
            </div>
            <button
              type="button"
              @click="helpOpen = true"
              class="text-xs text-primary-600 hover:text-primary-700 underline"
            >{{ $t('saasTenant.notificationRules.targets.howToWebhook') }}</button>
            <p v-if="targetMessage" class="text-xs"
              :class="targetMessageType === 'success' ? 'text-success-600' : 'text-danger-600'">{{ targetMessage }}</p>
            <div class="flex justify-end gap-2">
              <BaseButton size="sm" intent="secondary" @click="cancelAddingTarget">{{ $t('common.button.cancel') }}</BaseButton>
              <BaseButton size="sm" :disabled="savingTarget" @click="handleTargetSave">
                {{ savingTarget ? $t('common.state.saving') : editing ? $t('saasTenant.notificationRules.targets.saveTarget') : $t('saasTenant.notificationRules.targets.add') }}
              </BaseButton>
            </div>
          </div>
        </div>

        <div v-if="message" class="p-3 rounded-lg text-sm"
          :class="messageType === 'success' ? 'bg-success-50 border border-success-200 text-success-600' : 'bg-danger-50 border border-danger-200 text-danger-600'">
          {{ message }}
        </div>
      </div>

      <template #footer>
        <BaseButton intent="secondary" @click="showModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="saving" @click="handleSave">{{ saving ? $t('common.state.saving') : $t('common.button.save') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 帮助弹框 -->
    <BaseModal v-model="helpOpen" :title="$t('saasTenant.notificationRules.helpModal.title')" size="md">
      <div class="space-y-3 text-sm text-default leading-relaxed">
        <template v-if="newTarget.provider === 'feishu_bot'">
          <p>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Mid') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Bold2') }}</b></p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.feishu.step2Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step2Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step2Post') }}</p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.feishu.step3Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step3Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step3Post') }}</p>
        </template>
        <template v-else-if="newTarget.provider === 'dingtalk_bot'">
          <p>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Mid') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Bold2') }}</b></p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Mid') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Bold2') }}</b></p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step3') }}</p>
        </template>
        <template v-else-if="newTarget.provider === 'wecom_bot'">
          <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.introPre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.introBold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.introPost') }}</p>
          <p class="mt-2"><b>{{ $t('saasTenant.notificationRules.helpModal.wecom.step1TitleBold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.step1TitlePost') }}</p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s11Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s11Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s11Post') }}</p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s12Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s12Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s12Post') }}</p>
          <p class="mt-2"><b>{{ $t('saasTenant.notificationRules.helpModal.wecom.step2TitleBold') }}</b></p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Mid1') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Bold2') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Mid2') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Bold3') }}</b></p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s22Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s22Bold') }}</b></p>
          <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s23Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s23Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s23Post') }}</p>
        </template>
        <template v-else-if="newTarget.provider === 'smtp'">
          <p>{{ $t('saasTenant.notificationRules.helpModal.smtp.introPre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.smtp.introBold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.smtp.introPost') }}</p>
          <p class="text-xs text-muted">{{ $t('saasTenant.notificationRules.helpModal.smtp.hint') }}</p>
        </template>
        <template v-else>
          <p>{{ $t('saasTenant.notificationRules.helpModal.selectFirst') }}</p>
        </template>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="helpOpen = false">{{ $t('saasTenant.notificationRules.helpModal.ok') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { inject } from 'vue'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import HelpExpand from '@/components/ui/HelpExpand.vue'
import {
  notificationsAPI,
  type NotificationRule,
  type TenantTarget,
} from '@/api/notifications'
import { listChannels, listKfAccounts } from '@/api/saasTenant'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { useToast } from 'vue-toastification'

const { t } = useI18n()

const EVENT_OPTIONS = computed(() => [
  { value: 'lead.captured', label: t('saasTenant.notificationRules.event.lead') },
  { value: 'scheduled.task', label: t('saasTenant.notificationRules.event.scheduled') },
  { value: 'billing.credit_low', label: t('saasTenant.notificationRules.event.creditLow') },
  { value: 'billing.tenant_expiry', label: t('saasTenant.notificationRules.event.tenantExpiry') },
  { value: 'abuse.rule_triggered', label: t('saasTenant.notificationRules.event.abuse') },
])

/** scheduled.task 聚合规则的 conditions.events 值域（缺省=全部勾选） */
const TASK_EVENT_OPTIONS = computed(() => [
  { value: 'task.completed', label: t('saasTenant.notificationRules.taskEvent.completed') },
  { value: 'task.failed', label: t('saasTenant.notificationRules.taskEvent.failed') },
  { value: 'task.paused', label: t('saasTenant.notificationRules.taskEvent.paused') },
  { value: 'task.needs_action', label: t('saasTenant.notificationRules.taskEvent.needsAction') },
])
const ALL_TASK_EVENT_VALUES = ['task.completed', 'task.failed', 'task.paused', 'task.needs_action']

const RECIPIENT_OPTIONS = computed(() => [
  { value: 'kf_assignee', label: t('saasTenant.notificationRules.recipient.kfAssignee') },
  { value: 'tenant_admins', label: t('saasTenant.notificationRules.recipient.tenantAdmins') },
  { value: 'task_owner', label: t('saasTenant.notificationRules.recipient.taskOwner') },
])

const PROVIDER_OPTIONS = computed(() => [
  { value: 'feishu_bot', label: t('saasTenant.notificationRules.provider.feishuBot') },
  { value: 'dingtalk_bot', label: t('saasTenant.notificationRules.provider.dingtalkBot') },
  { value: 'wecom_bot', label: t('saasTenant.notificationRules.provider.wecomBot') },
  { value: 'smtp', label: t('saasTenant.notificationRules.provider.smtp') },
])

const columns = computed<TableColumn[]>(() => [
  { key: 'seq', label: t('common.table.seq'), width: '60px' },
  { key: 'name', label: t('saasTenant.notificationRules.column.name') },
  { key: 'event_type', label: t('saasTenant.notificationRules.column.event'), width: '110px' },
  { key: 'conditions', label: t('saasTenant.notificationRules.column.scope') },
  { key: 'recipient_mode', label: t('saasTenant.notificationRules.column.recipient'), width: '120px' },
  { key: 'active_targets', label: t('saasTenant.notificationRules.column.outbound'), width: '120px' },
  { key: 'enabled', label: t('saasTenant.notificationRules.column.status'), width: '90px' },
  { key: 'actions', label: t('common.table.actions'), width: '120px', thAlign: 'center' },
])

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()

const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

const sidebarCollapsed = inject<{ value: boolean }>('sidebarCollapsed')
const toggleSidebarFn = inject<() => void>('toggleSidebar')
const localSidebarCollapsed = ref(false)
const isSidebarCollapsed = computed({
  get: () => sidebarCollapsed?.value ?? localSidebarCollapsed.value,
  set: (val: boolean) => {
    if (sidebarCollapsed) sidebarCollapsed.value = val
    else localSidebarCollapsed.value = val
  }
})

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
  else isSidebarCollapsed.value = !isSidebarCollapsed.value
}

function handleLogout() {
  if (tenantLogout) tenantLogout()
}

function goToChat() {
  router.push(`/t/${route.params.tenant_id}`)
}

const loading = ref(true)
const saving = ref(false)
const deletingRule = ref(false)
const revokingTarget = ref(false)
const rules = ref<NotificationRule[]>([])
const allTargets = ref<TenantTarget[]>([])
const kfConfigOptions = ref<{ value: string; label: string }[]>([])
const channelNameMap = ref<Record<string, string>>({})

// 编辑存量规则回显：条件 ID 不在当前账号选项（已删除账号/存量渠道层 config_id）
// 时注入临时选项，避免下拉框视觉空白
const kfSelectOptions = computed(() => {
  const opts = [...kfConfigOptions.value]
  const current = form.kf_config_id
  if (current && !opts.some((o) => o.value === current)) {
    const ch = channelNameMap.value[current]
    opts.unshift({
      value: current,
      label: ch
        ? t('saasTenant.notificationRules.condition.staleChannel', { name: ch })
        : t('saasTenant.notificationRules.condition.stale', { id: current }),
    })
  }
  return opts
})

const showModal = ref(false)
const editing = ref<NotificationRule | null>(null)
const message = ref('')
const messageType = ref<'success' | 'error'>('success')
const testingId = ref('')
const addingTarget = ref(false)
const savingTarget = ref(false)
const targetMessage = ref('')
const targetMessageType = ref<'success' | 'error'>('success')
const helpOpen = ref(false)
const pendingTargets = ref<{ provider: string; configValue: string }[]>([])

const form = reactive({
  name: '',
  event_type: 'lead.captured',
  scope: 'channel' as 'channel' | 'kf_config',
  kf_config_id: '',
  // scheduled.task 规则勾选的任务事件（缺省全选，与后端缺省=全部一致）
  taskEvents: [...ALL_TASK_EVENT_VALUES] as string[],
  recipient_mode: 'kf_assignee' as 'kf_assignee' | 'tenant_admins' | 'task_owner',
  enabled: true,
})
const newTarget = reactive({ provider: 'feishu_bot', configValue: '' })

const queryFiltered = computed(() =>
  !!(route.query.event_type || route.query.scope || route.query.kf_config))

const filteredRules = computed(() => {
  let list = rules.value
  const et = route.query.event_type as string | undefined
  const scope = route.query.scope as string | undefined
  const kf = route.query.kf_config as string | undefined
  if (et) list = list.filter((r) => r.event_type === et)
  if (scope) list = list.filter((r) => r.conditions?.scope === scope)
  if (kf) list = list.filter((r) => (r.conditions?.kf_config_ids || []).includes(kf))
  return list
})

// 前端切片分页：规则接口一次性返回全量，无需服务端分页
const currentPage = ref(1)
const pageSize = ref(20)
const pagedRules = computed(() => {
  const totalPages = Math.max(1, Math.ceil(filteredRules.value.length / pageSize.value))
  const page = Math.min(currentPage.value, totalPages)
  const start = (page - 1) * pageSize.value
  return filteredRules.value.slice(start, start + pageSize.value)
})

function seqNumber(index: number): number {
  return (currentPage.value - 1) * pageSize.value + index + 1
}

watch(() => route.query, () => {
  currentPage.value = 1
})

// 事件类型切换时联动接收人模式（scheduled.task 固定 task_owner，接收人下拉已隐藏）；
// 编辑态事件类型锁定不动，跳过以免覆盖存量规则值
watch(() => form.event_type, (et) => {
  if (editing.value) return
  if (et === 'lead.captured') form.recipient_mode = 'kf_assignee'
  else if (et === 'scheduled.task') form.recipient_mode = 'task_owner'
  else form.recipient_mode = 'tenant_admins'
})

const ruleTargets = computed(() => {
  if (!editing.value) return []
  return allTargets.value.filter(
    (t) => t.rule_id === editing.value!.rule_id && t.state === 'active')
})

const modalTitle = computed(() =>
  editing.value
    ? t('saasTenant.notificationRules.modal.editTitle', { name: editing.value.name })
    : t('saasTenant.notificationRules.createRule'))

function eventLabel(eventType: string): string {
  return EVENT_OPTIONS.value.find((e) => e.value === eventType)?.label || eventType
}

function toggleTaskEvent(value: string) {
  const index = form.taskEvents.indexOf(value)
  if (index >= 0) form.taskEvents.splice(index, 1)
  else form.taskEvents.push(value)
}

function recipientLabel(mode: string): string {
  return RECIPIENT_OPTIONS.value.find((r) => r.value === mode)?.label || mode
}

function providerLabel(provider: string): string {
  return PROVIDER_OPTIONS.value.find((p) => p.value === provider)?.label || provider
}

function conditionLabel(rule: NotificationRule): string {
  const c = rule.conditions || {}
  if (rule.event_type === 'scheduled.task') {
    const events = c.events || []
    if (!events.length) return t('saasTenant.notificationRules.condition.allTaskEvents')
    return events.map((e) => TASK_EVENT_OPTIONS.value.find((o) => o.value === e)?.label || e).join('、')
  }
  if (rule.event_type !== 'lead.captured') return t('saasTenant.notificationRules.condition.allTenantLevel')
  if (c.scope === 'kf_config' && (c.kf_config_ids || []).length > 0) {
    const names = c.kf_config_ids!.map((id) => {
      const acc = kfConfigOptions.value.find((o) => o.value === id)
      if (acc) return acc.label
      // 存量渠道层条件（config_id）：显示渠道名
      const ch = channelNameMap.value[id]
      return ch ? t('saasTenant.notificationRules.condition.kfChannel', { name: ch }) : id
    })
    return t('saasTenant.notificationRules.condition.kfNames', { names: names.join('、') })
  }
  return t('saasTenant.notificationRules.condition.allKf')
}

// 错误码 -> locale key（业务码稳定，文案按语言渲染）
const ERROR_KEYS: Record<string, string> = {
  NOTIFICATION_RULE_EXISTS: 'saasTenant.notificationRules.error.ruleExists',
  NOTIFICATION_RULE_SYSTEM: 'saasTenant.notificationRules.error.ruleSystem',
  NOTIFICATION_RULE_EVENT_UNSUPPORTED: 'saasTenant.notificationRules.error.eventUnsupported',
  NOTIFICATION_RULE_CONDITIONS_INVALID: 'saasTenant.notificationRules.error.conditionsInvalid',
  NOTIFICATION_KF_CONFIG_INVALID: 'saasTenant.notificationRules.error.kfConfigInvalid',
  NOTIFICATION_RULE_NAME_INVALID: 'saasTenant.notificationRules.error.nameInvalid',
  NOTIFICATION_RULE_NOT_FOUND: 'saasTenant.notificationRules.error.ruleNotFound',
  NOTIFICATION_RULE_NOTHING_TO_UPDATE: 'saasTenant.notificationRules.error.nothingToUpdate',
  NOTIFICATION_RULE_RECIPIENT_INVALID: 'saasTenant.notificationRules.error.recipientInvalid',
  NOTIFICATION_TARGET_OWNED: 'saasTenant.notificationRules.error.targetOwned',
  NOTIFICATION_PROVIDER_UNAVAILABLE: 'saasTenant.notificationRules.error.providerUnavailable',
  NOTIFICATION_BINDING_CHANGED: 'saasTenant.notificationRules.error.bindingChanged',
  NOTIFICATION_TEST_RATE_LIMITED: 'saasTenant.notificationRules.error.testRateLimited',
  NOTIFICATION_ENDPOINT_FORBIDDEN: 'saasTenant.notificationRules.error.endpointForbidden',
  NOTIFICATION_INVALID_EMAIL: 'saasTenant.notificationRules.error.invalidEmail',
  NOTIFICATION_TENANT_DISABLED: 'saasTenant.notificationRules.error.tenantDisabled',
  NOTIFICATION_DISABLED: 'saasTenant.notificationRules.error.disabled',
}

function showError(e: any, fallbackKey = 'saasTenant.notificationRules.error.opFailed') {
  const code = e?.code || e?.message
  const knownKey = ERROR_KEYS[code]
  const text = knownKey
    ? t(knownKey)
    : t('saasTenant.notificationRules.error.withDetail', {
        msg: t(fallbackKey),
        detail: code || e?.message || t('saasTenant.notificationRules.error.unknown'),
      })
  if (addingTarget.value) {
    targetMessage.value = text
    targetMessageType.value = 'error'
  } else {
    message.value = text
    messageType.value = 'error'
  }
}

async function loadData() {
  loading.value = true
  try {
    const [rulesRes, targetsRes] = await Promise.all([
      notificationsAPI.listRules().catch(() => null),
      notificationsAPI.listTenantTargets().catch(() => null),
    ])
    if (rulesRes) rules.value = rulesRes.rules
    if (targetsRes) allTargets.value = targetsRes.targets
  } finally {
    loading.value = false
  }
}

async function loadKfConfigs() {
  try {
    const [accountsRes, channelsRes] = await Promise.all([
      listKfAccounts().catch(() => null),
      listChannels().catch(() => null),
    ])
    const channels = channelsRes?.channels || []
    channelNameMap.value = {}
    for (const c of channels) channelNameMap.value[c.config_id] = c.name || c.config_id
    // 账号层选项 = wecom_kf 客服账号（open_kfid）+ web_c 官网渠道（config_id，
    // 无账号维度，渠道配置行即语义终点，2026-11-20 起支持）
    kfConfigOptions.value = (accountsRes?.accounts || []).map((acc: any) => ({
      value: acc.open_kfid,
      label: t('saasTenant.notificationRules.kfOption.withChannel', {
        name: acc.name || acc.open_kfid,
        channel: channelNameMap.value[acc.config_id] || acc.config_id,
      }),
    }))
    for (const c of channels) {
      if (c.channel_type === 'web_c') {
        kfConfigOptions.value.push({
          value: c.config_id,
          label: t('saasTenant.notificationRules.kfOption.webc', { name: c.name || c.config_id }),
        })
      }
    }
  } catch {
    // 账号列表加载失败不阻断页面，客服账号层选项显示为空并提示
  }
}

function resetForm() {
  form.name = ''
  form.event_type = 'lead.captured'
  form.scope = 'channel'
  form.kf_config_id = ''
  form.taskEvents = [...ALL_TASK_EVENT_VALUES]
  form.recipient_mode = 'kf_assignee'
  form.enabled = true
}

function openCreate() {
  editing.value = null
  resetForm()
  pendingTargets.value = []
  addingTarget.value = false
  newTarget.provider = 'feishu_bot'
  newTarget.configValue = ''
  targetMessage.value = ''
  // 深链预填：?event_type=lead.captured&scope=channel 或 &kf_config=<config_id>
  const et = route.query.event_type as string | undefined
  if (et && EVENT_OPTIONS.value.some((e) => e.value === et)) form.event_type = et
  const kf = route.query.kf_config as string | undefined
  if (kf) {
    form.event_type = form.event_type || 'lead.captured'
    form.scope = 'kf_config'
    form.kf_config_id = kf
  } else if ((route.query.scope as string) === 'channel') {
    form.scope = 'channel'
  }
  if (form.event_type === 'lead.captured') form.recipient_mode = 'kf_assignee'
  else if (form.event_type === 'scheduled.task') form.recipient_mode = 'task_owner'
  else form.recipient_mode = 'tenant_admins'
  message.value = ''
  showModal.value = true
}

function openEdit(rule: NotificationRule) {
  editing.value = rule
  form.name = rule.name
  form.event_type = rule.event_type
  const c = rule.conditions || {}
  form.scope = c.scope === 'kf_config' ? 'kf_config' : 'channel'
  // 存量多账号条件编辑保存后收敛为第一个（编辑弹框为单选下拉）
  form.kf_config_id = (c.kf_config_ids || [])[0] || ''
  // scheduled.task：无 events（缺省全部）按全选回显，否则按存量子集
  const storedEvents = (c.events || []).filter((e) => ALL_TASK_EVENT_VALUES.includes(e))
  form.taskEvents = storedEvents.length ? [...storedEvents] : [...ALL_TASK_EVENT_VALUES]
  form.recipient_mode = rule.recipient_mode
  form.enabled = rule.enabled
  message.value = ''
  addingTarget.value = false
  pendingTargets.value = []
  newTarget.provider = 'feishu_bot'
  newTarget.configValue = ''
  showModal.value = true
}

function buildConditions(): NotificationRule['conditions'] {
  if (form.event_type === 'scheduled.task') {
    // 全选=缺省全部（规范化 {}，与后端口径一致）；否则仅存勾选子集
    if (form.taskEvents.length >= ALL_TASK_EVENT_VALUES.length) return {}
    return { events: ALL_TASK_EVENT_VALUES.filter((e) => form.taskEvents.includes(e)) }
  }
  if (form.event_type !== 'lead.captured') return {}
  if (form.scope === 'kf_config') {
    return { scope: 'kf_config', kf_config_ids: form.kf_config_id ? [form.kf_config_id] : [] }
  }
  return { scope: 'channel' }
}

async function handleSave() {
  if (saving.value) return
  message.value = ''
  if (!form.name.trim()) {
    message.value = t('saasTenant.notificationRules.msg.nameRequired')
    messageType.value = 'error'
    return
  }
  if (form.event_type === 'lead.captured' && form.scope === 'kf_config' && !form.kf_config_id) {
    message.value = t('saasTenant.notificationRules.msg.kfRequired')
    messageType.value = 'error'
    return
  }
  if (form.event_type === 'scheduled.task' && form.taskEvents.length === 0) {
    message.value = t('saasTenant.notificationRules.msg.taskEventRequired')
    messageType.value = 'error'
    return
  }
  saving.value = true
  try {
    if (editing.value) {
      const body: Record<string, unknown> = {
        enabled: form.enabled,
        conditions: buildConditions(),
        recipient_mode: form.recipient_mode,
      }
      if (!editing.value.is_system) body.name = form.name.trim()
      await notificationsAPI.updateRule(editing.value.rule_id, body)
      // 添加目标子表单开着且有内容时随保存一并登记，避免静默丢弃；
      // 登记失败保留弹框（规则本身已保存），可点「保存目标」重试
      if (addingTarget.value && newTarget.configValue.trim()) {
        try {
          await registerTargetForRule(editing.value.rule_id, newTarget.provider, newTarget.configValue.trim())
          cancelAddingTarget()
        } catch (e) {
          await loadData()
          showError(e, 'saasTenant.notificationRules.error.registerTargetFailed')
          return
        }
      }
    } else {
      if (addingTarget.value && newTarget.configValue.trim()) {
        pendingTargets.value.push({ provider: newTarget.provider, configValue: newTarget.configValue.trim() })
        cancelAddingTarget()
      }
      const created = await notificationsAPI.createRule({
        event_type: form.event_type,
        name: form.name.trim(),
        conditions: buildConditions(),
        recipient_mode: form.recipient_mode,
        enabled: form.enabled,
      })
      // 逐个登记外发目标；失败保留弹框切到编辑态，可继续补登记
      for (let i = 0; i < pendingTargets.value.length; i++) {
        const pt = pendingTargets.value[i]
        try {
          await registerTargetForRule(created.rule.rule_id, pt.provider, pt.configValue)
        } catch (e) {
          editing.value = created.rule
          pendingTargets.value = pendingTargets.value.slice(i)
          await loadData()
          showError(e, 'saasTenant.notificationRules.error.registerTargetFailed')
          return
        }
      }
      pendingTargets.value = []
    }
    showModal.value = false
    await loadData()
  } catch (e) {
    showError(e, 'saasTenant.notificationRules.error.saveFailed')
  } finally {
    saving.value = false
  }
}

async function handleDelete(rule: NotificationRule) {
  if (deletingRule.value) return
  if (!confirm(t('saasTenant.notificationRules.confirm.deleteRule', { name: rule.name }))) return
  deletingRule.value = true
  try {
    await notificationsAPI.deleteRule(rule.rule_id)
    await loadData()
  } catch (e) {
    showError(e, 'saasTenant.notificationRules.error.deleteFailed')
  } finally {
    deletingRule.value = false
  }
}

function cancelAddingTarget() {
  addingTarget.value = false
  newTarget.provider = 'feishu_bot'
  newTarget.configValue = ''
  targetMessage.value = ''
}

function startAddingTarget() {
  addingTarget.value = true
  newTarget.provider = 'feishu_bot'
  newTarget.configValue = ''
  targetMessage.value = ''
}

function removePendingTarget(index: number) {
  pendingTargets.value.splice(index, 1)
}

const PROVIDER_CHANNELS: Record<string, { channel: string; configKey: string }> = {
  feishu_bot: { channel: 'im_webhook', configKey: 'webhook_url' },
  dingtalk_bot: { channel: 'im_webhook', configKey: 'webhook_url' },
  wecom_bot: { channel: 'im_webhook', configKey: 'webhook_url' },
  smtp: { channel: 'email', configKey: 'email_address' },
}

function registerTargetForRule(ruleId: string, provider: string, configValue: string) {
  const p = PROVIDER_CHANNELS[provider]
  if (!p) return Promise.reject(new Error('UNKNOWN_PROVIDER'))
  return notificationsAPI.registerTenantTarget({
    channel: p.channel,
    provider,
    configuration: { [p.configKey]: configValue },
    rule_id: ruleId,
  })
}

async function handleTargetSave() {
  if (savingTarget.value) return
  if (!newTarget.configValue.trim()) return
  const p = PROVIDER_CHANNELS[newTarget.provider]
  if (!p) return
  if (!editing.value) {
    if (pendingTargets.value.some(
        (pt) => pt.provider === newTarget.provider && pt.configValue === newTarget.configValue.trim())) {
      targetMessage.value = t('saasTenant.notificationRules.msg.duplicateTarget')
      targetMessageType.value = 'error'
      return
    }
    pendingTargets.value.push({ provider: newTarget.provider, configValue: newTarget.configValue.trim() })
    cancelAddingTarget()
    return
  }
  savingTarget.value = true
  targetMessage.value = ''
  try {
    await registerTargetForRule(editing.value.rule_id, newTarget.provider, newTarget.configValue.trim())
    cancelAddingTarget()
    const targetsRes = await notificationsAPI.listTenantTargets()
    allTargets.value = targetsRes.targets
    targetMessage.value = t('saasTenant.notificationRules.msg.targetAdded')
    targetMessageType.value = 'success'
  } catch (e) {
    showError(e, 'saasTenant.notificationRules.error.saveTargetFailed')
  } finally {
    savingTarget.value = false
  }
}

async function handleTargetRevoke(target: TenantTarget) {
  if (revokingTarget.value) return
  if (!confirm(t('saasTenant.notificationRules.confirm.revokeTarget'))) return
  revokingTarget.value = true
  try {
    await notificationsAPI.revokeTenantTarget(target.target_id, target.binding_version)
    const targetsRes = await notificationsAPI.listTenantTargets()
    allTargets.value = targetsRes.targets
  } catch (e) {
    showError(e, 'saasTenant.notificationRules.error.revokeFailed')
  } finally {
    revokingTarget.value = false
  }
}

async function handleTargetTest(target: TenantTarget) {
  if (testingId.value) return
  testingId.value = target.target_id
  targetMessage.value = ''
  try {
    await notificationsAPI.tenantTest({
      target_id: target.target_id,
      binding_version: target.binding_version,
    })
    targetMessage.value = t('saasTenant.notificationRules.msg.testSent')
    targetMessageType.value = 'success'
    toast.success(t('saasTenant.notificationRules.msg.toastTestSent'))
  } catch (e) {
    showError(e, 'saasTenant.notificationRules.error.testSendFailed')
  } finally {
    testingId.value = ''
  }
}

function clearQueryFilter() {
  router.replace({ query: {} })
}

onMounted(async () => {
  await Promise.all([loadData(), loadKfConfigs()])
})
</script>
