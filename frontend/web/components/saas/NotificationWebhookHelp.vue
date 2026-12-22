<template>
  <!-- 「如何获取 Webhook」帮助弹框：规则页与企微掉线推送配置共用，文案与行为同 NotificationRules 原实现 -->
  <BaseModal :model-value="modelValue" :title="$t('saasTenant.notificationRules.helpModal.title')" size="md"
    @update:model-value="v => emit('update:modelValue', v)">
    <div class="space-y-3 text-sm text-default leading-relaxed">
      <template v-if="provider === 'feishu_bot'">
        <p>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Mid') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step1Bold2') }}</b></p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.feishu.step2Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step2Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step2Post') }}</p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.feishu.step3Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step3Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.feishu.step3Post') }}</p>
      </template>
      <template v-else-if="provider === 'dingtalk_bot'">
        <p>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Mid') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step1Bold2') }}</b></p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Mid') }}<b>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step2Bold2') }}</b></p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.dingtalk.step3') }}</p>
      </template>
      <template v-else-if="provider === 'wecom_bot'">
        <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.introPre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.introBold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.introPost') }}</p>
        <p class="mt-2"><b>{{ $t('saasTenant.notificationRules.helpModal.wecom.step1TitleBold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.step1TitlePost') }}</p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s11Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s11Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s11Post') }}</p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s12Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s12Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s12Post') }}</p>
        <p class="mt-2"><b>{{ $t('saasTenant.notificationRules.helpModal.wecom.step2TitleBold') }}</b></p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Bold1') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Mid1') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Bold2') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Mid2') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s21Bold3') }}</b></p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s22Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s22Bold') }}</b></p>
        <p>{{ $t('saasTenant.notificationRules.helpModal.wecom.s23Pre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s23Bold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.wecom.s23Post') }}</p>
      </template>
      <template v-else-if="provider === 'smtp'">
        <p>{{ $t('saasTenant.notificationRules.helpModal.smtp.introPre') }}<b>{{ $t('saasTenant.notificationRules.helpModal.smtp.introBold') }}</b>{{ $t('saasTenant.notificationRules.helpModal.smtp.introPost') }}</p>
        <p class="text-xs text-muted">{{ $t('saasTenant.notificationRules.helpModal.smtp.hint') }}</p>
      </template>
      <template v-else>
        <p>{{ $t('saasTenant.notificationRules.helpModal.selectFirst') }}</p>
      </template>
    </div>
    <template #footer>
      <BaseButton intent="secondary" @click="emit('update:modelValue', false)">{{ $t('saasTenant.notificationRules.helpModal.ok') }}</BaseButton>
    </template>
  </BaseModal>
</template>

<script setup lang="ts">
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseModal from '@/components/ui/BaseModal.vue'

defineProps<{ modelValue: boolean; provider: string }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
</script>
