<template>
  <!-- 换绑提示条：有配置绑定在非当前选定设备时出现（设计 §9.7），不影响四个页签 -->
  <div
    v-if="bindings.length"
    data-testid="wecom-rebind-banner"
    class="flex-shrink-0 bg-surface border-b border-default px-3 sm:px-4 py-2 text-sm flex flex-wrap items-center gap-2"
  >
    <span class="text-default">
      {{ $t('wecom.rebind.banner', { count: totalCount, device: deviceNames, state: stateText }) }}
    </span>
    <span v-if="!currentDevice" class="text-xs text-warning-700">{{ $t('wecom.rebind.noDevice') }}</span>
    <BaseButton
      class="ml-auto"
      intent="primary"
      size="sm"
      data-testid="wecom-rebind-open"
      :disabled="!currentDevice"
      @click="openModal"
    >{{ $t('wecom.rebind.action') }}</BaseButton>
  </div>
  <BaseModal
    :model-value="open"
    :title="result ? $t('wecom.rebind.resultTitle') : $t('wecom.rebind.title')"
    size="lg"
    accessible
    :show-fullscreen="false"
    @update:model-value="open = $event"
  >
    <!-- 勾选视图：针对第一组有可换项的 binding（多台旧设备逐台处理，换完刷新提示条） -->
    <div v-if="group && !result" class="space-y-4">
      <div class="space-y-1 text-sm text-default">
        <p class="m-0">
          <span class="text-muted">{{ $t('wecom.rebind.source') }}：</span>{{ group.name || group.device_id }}
          <span class="text-xs text-muted">（{{ $t(stateKey(group)) }}）</span>
        </p>
        <p class="m-0">
          <span class="text-muted">{{ $t('wecom.rebind.target') }}：</span>{{ currentDeviceName }}
        </p>
      </div>
      <fieldset class="space-y-2 m-0 p-0 border-0">
        <!-- 会话登记必选：每日总结与选群依赖 -->
        <label class="flex items-center gap-2 text-sm text-default">
          <input type="checkbox" checked disabled data-testid="wecom-rebind-conversations" />
          {{ $t('wecom.rebind.conversations', { count: group.conversation_count }) }}
        </label>
        <label v-if="group.daily_plan" class="flex items-center gap-2 text-sm text-default">
          <input v-model="includeDailyPlan" type="checkbox" data-testid="wecom-rebind-daily-plan" />
          {{ $t('wecom.rebind.dailyPlan') }}
        </label>
        <label
          v-for="task in group.proxy_tasks"
          :key="task.id"
          class="flex items-center gap-2 text-sm text-default"
        >
          <input v-model="selectedTaskIds" type="checkbox" :value="task.id" :data-testid="`wecom-rebind-task-${task.id}`" />
          {{ task.title }}
          <span class="text-xs text-muted">{{ $t(`wecom.rebind.taskState.${task.status}`) }}</span>
        </label>
        <label
          v-for="plan in group.scheduled_plans"
          :key="plan.task_id"
          class="flex items-center gap-2 text-sm text-default"
        >
          <input
            v-model="selectedPlanIds"
            type="checkbox"
            :value="plan.task_id"
            :data-testid="`wecom-rebind-plan-${plan.task_id}`"
          />
          {{ plan.name }}
          <span class="text-xs text-muted">{{ $t(`wecom.scheduled.planStatus.${plan.status}`) }}</span>
        </label>
      </fieldset>
      <ul class="text-xs text-muted space-y-1 list-disc pl-4 m-0">
        <li>{{ $t('wecom.rebind.noteAccount') }}</li>
        <li>{{ $t('wecom.rebind.noteTasks') }}</li>
        <li>{{ $t('wecom.rebind.noteHistory') }}</li>
      </ul>
      <p
        v-if="error"
        role="alert"
        data-testid="wecom-rebind-error"
        class="text-xs text-danger-700 m-0"
      >{{ error }}</p>
      <div class="flex justify-end gap-2">
        <BaseButton intent="secondary" @click="open = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton
          intent="primary"
          data-testid="wecom-rebind-confirm"
          :disabled="submitting"
          @click="submit"
        >{{ submitting ? $t('common.state.loading') : $t('wecom.rebind.confirm') }}</BaseButton>
      </div>
    </div>
    <!-- 结果视图：已换绑与跳过项 -->
    <div v-else-if="result" class="space-y-2">
      <p class="text-sm text-default m-0">
        {{ $t('wecom.rebind.result.conversations', { count: result.conversations }) }}
      </p>
      <p v-if="result.daily_plan" class="text-sm text-default m-0">{{ $t('wecom.rebind.result.dailyPlan') }}</p>
      <p class="text-sm text-default m-0">
        {{ $t('wecom.rebind.result.proxyTasks', { count: result.proxy_tasks.length }) }}
      </p>
      <p class="text-sm text-default m-0">
        {{ $t('wecom.rebind.result.scheduledPlans', { count: result.scheduled_plans.length }) }}
      </p>
      <div v-if="result.skipped_tasks.length" class="space-y-1">
        <p class="text-sm text-default m-0">{{ $t('wecom.rebind.result.skipped') }}</p>
        <ul class="text-xs text-muted space-y-1 list-disc pl-4 m-0">
          <li v-for="item in result.skipped_tasks" :key="item.id">
            #{{ item.id }} {{ item.title }} — {{ $t(`wecom.rebind.skipReason.${item.reason}`) }}
          </li>
        </ul>
      </div>
      <div class="flex justify-end pt-2">
        <BaseButton intent="primary" data-testid="wecom-rebind-done" @click="finish">
          {{ $t('wecom.rebind.done') }}
        </BaseButton>
      </div>
    </div>
  </BaseModal>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import {
  listDeviceBindings,
  rebindDevice,
  type DeviceBindingGroup,
  type DeviceBindings,
  type DeviceRebindResult,
} from '@/api/wecomConversation'

const emit = defineEmits<{ (e: 'done'): void }>()

const { t } = useI18n()
const bindings = ref<DeviceBindingGroup[]>([])
const currentDevice = ref<DeviceBindings['current_device']>(null)
const open = ref(false)
const includeDailyPlan = ref(true)
const selectedTaskIds = ref<number[]>([])
const selectedPlanIds = ref<string[]>([])
const submitting = ref(false)
const error = ref('')
const result = ref<DeviceRebindResult | null>(null)

onMounted(load)

async function load() {
  // 请求失败静默：换绑提示是增强入口，不阻塞四个页签，也不刷屏 console
  try {
    const data = await listDeviceBindings()
    bindings.value = data.bindings
    currentDevice.value = data.current_device
  } catch {
    bindings.value = []
    currentDevice.value = null
  }
}

const group = computed(() =>
  bindings.value.find(item => item.conversation_count > 0 || item.daily_plan
    || item.proxy_tasks.length > 0 || item.scheduled_plans.length > 0) ?? null)

const currentDeviceName = computed(() => {
  if (!currentDevice.value) return ''
  return currentDevice.value.name || currentDevice.value.device_id
})

const totalCount = computed(() => bindings.value.reduce(
  (sum, item) => sum + item.conversation_count + (item.daily_plan ? 1 : 0)
    + item.proxy_tasks.length + item.scheduled_plans.length, 0))

const deviceNames = computed(() =>
  bindings.value.map(item => item.name || item.device_id).join('、'))

function stateKey(item: DeviceBindingGroup): string {
  if (item.online) return 'wecom.rebind.state.online'
  return item.status === 'revoked' ? 'wecom.rebind.state.revoked' : 'wecom.rebind.state.offline'
}

const stateText = computed(() => bindings.value.map(item => t(stateKey(item))).join('、'))

function openModal() {
  const active = group.value
  if (!active || !currentDevice.value) return
  includeDailyPlan.value = true
  selectedTaskIds.value = active.proxy_tasks.map(item => item.id)
  selectedPlanIds.value = active.scheduled_plans.map(item => item.task_id)
  error.value = ''
  result.value = null
  open.value = true
}

async function submit() {
  const active = group.value
  if (!active || !currentDevice.value || submitting.value) return
  submitting.value = true
  error.value = ''
  try {
    result.value = await rebindDevice({
      from_device_id: active.device_id,
      expected_device_id: currentDevice.value.device_id,
      task_ids: selectedTaskIds.value,
      scheduled_task_ids: selectedPlanIds.value,
      include_daily_plan: includeDailyPlan.value,
    })
    // 成功后立即刷新提示条数据：换完一台提示条切到下一台（或消失），避免重复换绑 404
    await load()
  } catch (submitError) {
    error.value = submitError instanceof Error ? submitError.message : String(submitError)
  } finally {
    submitting.value = false
  }
}

function finish() {
  open.value = false
  result.value = null
  emit('done')
}
</script>
