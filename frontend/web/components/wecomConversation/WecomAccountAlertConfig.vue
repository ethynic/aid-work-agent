<template>
  <!-- 企微账号掉线推送配置弹框（账号维度配置，账号下所有客服任务共用） -->
  <BaseModal :model-value="modelValue" :title="$t('wecom.proxy.accountAlert.title')" size="md" accessible :show-fullscreen="false"
    @update:model-value="v => emit('update:modelValue', v)">
    <div class="space-y-4">
      <p class="text-xs text-muted m-0">{{ $t('wecom.proxy.accountAlert.description', { device: deviceName, account: accountText }) }}</p>

      <fieldset class="space-y-2 m-0 p-0 border-0">
        <label class="flex items-center gap-2 text-sm text-default">
          <input v-model="mode" type="radio" value="none" data-testid="alert-mode-none" />
          {{ $t('wecom.proxy.accountAlert.modeNone') }}
        </label>
        <label class="flex items-center gap-2 text-sm text-default">
          <input v-model="mode" type="radio" value="rule" data-testid="alert-mode-rule" />
          {{ $t('wecom.proxy.accountAlert.modeRule') }}
        </label>
      </fieldset>

        <div v-if="mode === 'rule'" class="space-y-2">
          <label class="block text-xs font-medium text-muted mb-1" for="wecom-alert-rule-select">{{ $t('wecom.proxy.accountAlert.ruleLabel') }}</label>
          <BaseSelect id="wecom-alert-rule-select" v-model="ruleId" :disabled="rulesLoading" data-testid="alert-rule-select"
            :aria-label="$t('wecom.proxy.accountAlert.ruleLabel')">
            <option value="">{{ rulesLoading ? $t('common.state.loading') : $t('wecom.proxy.accountAlert.rulePlaceholder') }}</option>
            <option v-for="rule in rules" :key="rule.rule_id" :value="rule.rule_id">{{ ruleOptionLabel(rule) }}</option>
          </BaseSelect>
          <p v-if="rulesError" role="alert" class="text-xs text-danger-700 m-0" data-testid="alert-rules-error">{{ rulesError }}</p>

          <!-- 清单为空时的提示；新建入口对管理员始终可用（不限定清单为空） -->
          <p v-if="!rulesLoading && !rules.length" class="text-sm text-muted m-0" data-testid="alert-no-rules">
            {{ isAdmin ? $t('wecom.proxy.accountAlert.noRulesAdmin') : $t('wecom.proxy.accountAlert.noRulesUser') }}
            <RouterLink v-if="!isAdmin" class="text-primary-700 underline" :to="{ name: 'tenant-notification-rules', params: { tenant_id: tenantId } }">
              {{ $t('saasTenant.notificationRules.title') }}
            </RouterLink>
          </p>

          <BaseButton v-if="isAdmin && !rulesLoading" intent="secondary" size="sm" data-testid="alert-open-create" @click="openCreateForm">
            {{ $t('wecom.proxy.accountAlert.create.entry') }}
          </BaseButton>

        <!-- 管理员就地新建群消息配置：先建规则再登记目标，成功后自动选中 -->
        <div v-if="isAdmin && createFormOpen" class="space-y-3 rounded-lg border border-default bg-gray-50 p-3" data-testid="alert-create-form">
          <div>
            <label class="block text-xs font-medium text-muted mb-1" for="wecom-alert-rule-name">{{ $t('wecom.proxy.accountAlert.create.nameLabel') }} <span class="text-danger-500">*</span></label>
            <BaseInput id="wecom-alert-rule-name" v-model="newName" maxlength="64" :placeholder="$t('saasTenant.notificationRules.modal.namePlaceholder')" />
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div>
              <label class="block text-xs font-medium text-muted mb-1" for="wecom-alert-provider">{{ $t('wecom.proxy.accountAlert.create.typeLabel') }}</label>
              <BaseSelect id="wecom-alert-provider" v-model="newProvider">
                <option v-for="opt in PROVIDER_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </BaseSelect>
            </div>
            <div>
              <label class="block text-xs font-medium text-muted mb-1" for="wecom-alert-config-value">
                {{ newProvider === 'smtp' ? $t('saasTenant.notificationRules.targets.emailAddr') : $t('saasTenant.notificationRules.targets.webhookAddr') }}
              </label>
              <BaseInput id="wecom-alert-config-value" v-model="configValue"
                :placeholder="newProvider === 'smtp' ? 'name@example.com' : 'https://...'" />
            </div>
          </div>
          <button type="button" class="text-xs text-primary-600 hover:text-primary-700 underline" data-testid="alert-help-webhook"
            @click="helpOpen = true">{{ $t('saasTenant.notificationRules.targets.howToWebhook') }}</button>
          <p v-if="createError" role="alert" class="text-xs text-danger-700 m-0" data-testid="alert-create-error">{{ createError }}</p>
          <div class="flex justify-end gap-2">
            <BaseButton intent="secondary" size="sm" :disabled="creating" @click="createFormOpen = false">{{ $t('common.button.cancel') }}</BaseButton>
            <BaseButton size="sm" :disabled="creating" data-testid="alert-create-submit" @click="createConfig">
              {{ creating ? $t('common.state.saving') : $t('wecom.proxy.accountAlert.create.submit') }}
            </BaseButton>
          </div>
        </div>

        <!-- 发送测试消息（仅管理员）：测试接口按租户+用户每分钟限一次，发送所选配置的第一个目标 -->
        <div v-if="isAdmin && selectedRule?.targets.length" class="flex items-center gap-2">
          <BaseButton intent="secondary" size="sm" :disabled="testing" data-testid="alert-send-test" @click="sendTest">
            {{ testing ? $t('wecom.proxy.accountAlert.test.testing') : $t('wecom.proxy.accountAlert.test.send') }}
          </BaseButton>
          <span v-if="testResult" class="text-xs text-muted" :class="{ 'text-danger-700': testFailed }" data-testid="alert-test-result">{{ testResult }}</span>
        </div>
      </div>

      <p v-if="saveError" role="alert" class="text-sm text-danger-700 m-0" data-testid="alert-save-error">{{ saveError }}</p>
    </div>
    <template #footer>
      <div class="flex justify-end gap-2 w-full">
        <BaseButton intent="secondary" :disabled="saving" @click="emit('update:modelValue', false)">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="saving || saveBlocked" data-testid="alert-save" @click="save">
          {{ saving ? $t('common.state.saving') : $t('common.button.save') }}
        </BaseButton>
      </div>
    </template>
  </BaseModal>

  <NotificationWebhookHelp v-model="helpOpen" :provider="newProvider" />
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import NotificationWebhookHelp from '@/components/saas/NotificationWebhookHelp.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { setProxyAccountAlert, type ProxyAccountAlert } from '@/api/wecomProxy'
import { notificationsAPI, type TaskNotifyRule } from '@/api/notifications'

const props = defineProps<{
  modelValue: boolean
  taskId: number
  /** 设备显示名（详情投影 device_name，缺失时由父组件给展示兜底） */
  deviceName: string
  /** 企微账号显示文案（账号名，缺失时账号 ID） */
  accountText: string
  currentAlert: ProxyAccountAlert | null
}>()
const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  /** 保存成功后向父组件回传更新后的配置，父组件就地刷新行展示 */
  saved: [alert: ProxyAccountAlert]
}>()

const { t } = useI18n()
const route = useRoute()
const { admin } = useTenantAuth()
const tenantId = computed(() => String(route.params.tenant_id ?? ''))
// 租户管理员判定同 MenuSidebar/MyDigitalEmployees：tenant_admin 或 platform_admin
const isAdmin = computed(() => admin.value?.role === 'tenant_admin' || admin.value?.role === 'platform_admin')

// 群类型与规则页 PROVIDER_OPTIONS 同源同序
const PROVIDER_OPTIONS = computed(() => [
  { value: 'feishu_bot', label: t('saasTenant.notificationRules.provider.feishuBot') },
  { value: 'dingtalk_bot', label: t('saasTenant.notificationRules.provider.dingtalkBot') },
  { value: 'wecom_bot', label: t('saasTenant.notificationRules.provider.wecomBot') },
  { value: 'smtp', label: t('saasTenant.notificationRules.provider.smtp') },
])

const PROVIDER_CHANNELS: Record<string, { channel: string; configKey: string }> = {
  feishu_bot: { channel: 'im_webhook', configKey: 'webhook_url' },
  dingtalk_bot: { channel: 'im_webhook', configKey: 'webhook_url' },
  wecom_bot: { channel: 'im_webhook', configKey: 'webhook_url' },
  smtp: { channel: 'email', configKey: 'email_address' },
}

const PROVIDER_LABEL_KEYS: Record<string, string> = {
  feishu_bot: 'saasTenant.notificationRules.provider.feishuBot',
  dingtalk_bot: 'saasTenant.notificationRules.provider.dingtalkBot',
  wecom_bot: 'saasTenant.notificationRules.provider.wecomBot',
  smtp: 'saasTenant.notificationRules.provider.smtp',
}

function providerLabel(provider: string): string {
  const key = PROVIDER_LABEL_KEYS[provider]
  return key ? t(key) : provider
}
function ruleOptionLabel(rule: TaskNotifyRule): string {
  const channels = [...new Set(rule.targets.map(target => providerLabel(target.provider)))].join('、')
  return channels ? `${rule.name} · ${channels}` : rule.name
}

// ==================== 弹框状态 ====================

const mode = ref<'none' | 'rule'>('none')
const ruleId = ref('')
const rules = ref<TaskNotifyRule[]>([])
const rulesLoading = ref(false)
const rulesError = ref('')
const saving = ref(false)
const saveError = ref('')

const selectedRule = computed(() => rules.value.find(rule => rule.rule_id === ruleId.value) || null)
const saveBlocked = computed(() => mode.value === 'rule' && !ruleId.value)

async function loadRules() {
  rulesLoading.value = true
  rulesError.value = ''
  try {
    const value = await notificationsAPI.taskRules('wecom.account_alert')
    rules.value = value.rules || []
    // 已存配置指向的规则不在可用清单（已删除/停用/无生效目标）时按未配置处理，与详情行展示同口径
    if (ruleId.value && !rules.value.some(rule => rule.rule_id === ruleId.value)) {
      ruleId.value = ''
      mode.value = 'none'
    }
  } catch (error) {
    rulesError.value = error instanceof Error ? error.message : String(error)
  } finally {
    rulesLoading.value = false
  }
}

async function save() {
  if (saving.value || saveBlocked.value) return
  saving.value = true
  saveError.value = ''
  try {
    const value = await setProxyAccountAlert(props.taskId, mode.value === 'rule' ? ruleId.value : null)
    emit('saved', value.account_alert)
    emit('update:modelValue', false)
  } catch (error) {
    saveError.value = error instanceof Error ? error.message : String(error)
  } finally {
    saving.value = false
  }
}

// ==================== 管理员就地新建 ====================

const createFormOpen = ref(false)
const newName = ref('')
const newProvider = ref('feishu_bot')
const configValue = ref('')
const creating = ref(false)
const createError = ref('')
const helpOpen = ref(false)

function resetCreateForm() {
  newName.value = ''
  newProvider.value = 'feishu_bot'
  configValue.value = ''
  createError.value = ''
}
function openCreateForm() {
  resetCreateForm()
  createFormOpen.value = true
}

async function createConfig() {
  if (creating.value) return
  const channel = PROVIDER_CHANNELS[newProvider.value]
  if (!newName.value.trim() || !configValue.value.trim() || !channel) {
    createError.value = t('wecom.proxy.accountAlert.create.required')
    return
  }
  creating.value = true
  createError.value = ''
  try {
    const created = await notificationsAPI.createRule({
      event_type: 'wecom.account_alert',
      name: newName.value.trim(),
      conditions: {},
      recipient_mode: 'task_owner',
      enabled: true,
    })
    try {
      await notificationsAPI.registerTenantTarget({
        channel: channel.channel,
        provider: newProvider.value,
        configuration: { [channel.configKey]: configValue.value.trim() },
        rule_id: created.rule.rule_id,
      })
    } catch (error) {
      // 登记目标失败（如 Webhook 地址不合法被拒）删除刚建的规则，
      // 避免用户修正地址重试时累积同名孤儿规则；删除失败不覆盖原错误
      await notificationsAPI.deleteRule(created.rule.rule_id).catch(() => {})
      throw error
    }
    await loadRules()
    // 新配置出现在可选清单后自动选中，用户点「保存」落库
    if (rules.value.some(rule => rule.rule_id === created.rule.rule_id)) {
      mode.value = 'rule'
      ruleId.value = created.rule.rule_id
    }
    createFormOpen.value = false
  } catch (error) {
    createError.value = error instanceof Error ? error.message : String(error)
  } finally {
    creating.value = false
  }
}

// ==================== 发送测试消息 ====================

const testing = ref(false)
const testResult = ref('')
const testFailed = ref(false)

async function sendTest() {
  const target = selectedRule.value?.targets[0]
  if (testing.value || !target) return
  testing.value = true
  testFailed.value = false
  try {
    await notificationsAPI.tenantTest({ target_id: target.target_id, binding_version: target.binding_version })
    testResult.value = t('wecom.proxy.accountAlert.test.sent')
  } catch (error) {
    testFailed.value = true
    testResult.value = error instanceof Error ? error.message : String(error)
  } finally {
    testing.value = false
  }
}

// ==================== 打开弹框时初始化 ====================
// 放在脚本末尾：immediate 首次执行不能早于上方各状态声明（script setup 顺序初始化）

watch(() => props.modelValue, open => {
  if (!open) return
  ruleId.value = props.currentAlert?.notification_rule_id || ''
  mode.value = ruleId.value ? 'rule' : 'none'
  saveError.value = ''
  createFormOpen.value = false
  resetCreateForm()
  testResult.value = ''
  void loadRules()
}, { immediate: true })
</script>
