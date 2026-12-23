<template>
  <div class="page-container bg-canvas">
    <!-- Header Bar -->
    <AppHeader
      :title="$t('saasChannel.channelConfig.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
    </AppHeader>

    <!-- Main Content -->
    <div class="page-content p-6 overflow-y-auto">
      <div class="page-toolbar">
        <div></div>
        <div class="page-toolbar-right">
          <BaseButton @click="openAddChannel">{{ $t('saasChannel.channelConfig.list.addChannel') }}</BaseButton>
        </div>
      </div>

    <div v-if="loading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>

    <!-- 渠道列表：卡片样式 + 奇偶行斑马线交替底色 -->
    <div v-else-if="channels.length > 0" class="space-y-4">
      <div
        v-for="(ch, index) in channels"
        :key="ch.config_id"
        class="rounded-lg border border-default p-5"
        :class="index % 2 === 1 ? 'bg-canvas' : 'bg-surface'"
      >
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-3">
            <span class="text-sm text-muted">{{ index + 1 }}</span>
            <span v-if="ch.name" class="text-sm font-medium text-default">{{ ch.name }}</span>
            <span class="text-sm text-default">{{ channelTypeLabel(ch.channel_type) }}</span>
            <!-- 渠道 ID：对接排查（如 C 端 403 核对 config_id）需要，点击复制 -->
            <button
              type="button"
              class="font-mono text-xs text-muted hover:text-default whitespace-nowrap cursor-pointer"
              :title="$t('saasChannel.channelConfig.list.copyChannelId')"
              @click="copyText(ch.config_id, 'saasChannel.channelConfig.list.channelId')"
            >{{ ch.config_id }}</button>
            <BaseBadge :intent="ch.verified ? 'success' : 'warning'">
              {{ ch.verified ? $t('saasChannel.channelConfig.list.verified') : $t('saasChannel.channelConfig.list.unverified') }}
            </BaseBadge>
            <!-- 微信 RPA 绑定：状态机徽章（草稿→待连接→启用→停用） -->
            <BaseBadge v-if="ch.channel_type === 'wechat_rpa'" :intent="wrcStatusIntent(ch.status)">
              {{ wrcStatusLabel(ch.status) }}
            </BaseBadge>
            <BaseBadge v-if="ch.subagent_type" intent="info">
              🤖 {{ subagentTypeLabel(ch.subagent_type) }}
            </BaseBadge>
          </div>
          <div class="flex items-center gap-2">
            <!-- 微信客服：客服账号名称并入首行右侧（多个用「、」拼接）；
                 回调地址一律不在列表页展示，统一在编辑详情中提供 -->
            <span v-if="ch.channel_type === 'wecom_kf'" class="text-sm text-muted mr-2 whitespace-nowrap">
              {{ $t('saasChannel.channelConfig.list.kfAccountsLabel') }}<span class="text-default">{{ kfAccountNamesJoined(ch.config_id) || $t('saasChannel.channelConfig.list.notAdded') }}</span>
            </span>
            <BaseButton v-if="ch.channel_type !== 'wecom_app_notify' && ch.channel_type !== 'wechat_rpa'" intent="ghost" size="sm" :disabled="verifying" @click="handleVerify(ch.config_id)">{{ $t('saasChannel.channelConfig.actions.verifyConnection') }}</BaseButton>
            <!-- 微信 RPA 绑定：详情（心跳/出站/草稿）+ 状态流转 -->
            <template v-if="ch.channel_type === 'wechat_rpa'">
              <BaseButton intent="ghost" size="sm" @click="openWrcDetail(ch)">{{ $t('common.detail') }}</BaseButton>
              <BaseButton v-if="ch.status === 'draft'" intent="ghost" size="sm" :disabled="wrcStatusUpdating" @click="handleWrcTransition(ch, 'submit')">{{ $t('saasChannel.channelConfig.wechatRpa.status.submit') }}</BaseButton>
              <BaseButton v-else-if="ch.status === 'disabled'" intent="ghost" size="sm" :disabled="wrcStatusUpdating" @click="handleWrcTransition(ch, 'enable')">{{ $t('saasChannel.channelConfig.wechatRpa.status.enable') }}</BaseButton>
              <BaseButton v-else-if="ch.status !== 'deleted'" intent="ghost" size="sm" :disabled="wrcStatusUpdating" @click="handleWrcTransition(ch, 'disable')">{{ $t('saasChannel.channelConfig.wechatRpa.status.disable') }}</BaseButton>
            </template>
            <BaseButton intent="ghost" size="sm" @click="editChannel(ch)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton intent="ghost" size="sm" @click="openAbusePolicy(ch)">{{ $t('saasChannel.channelConfig.actions.abuse') }}</BaseButton>
            <BaseButton intent="danger-ghost" size="sm" :disabled="deletingChannel" @click="handleDelete(ch.config_id)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </div>
        <!-- 公众号内容：清单源绑定 + 回调三态展示（WP13 主通道） -->
        <div v-if="ch.channel_type === 'wechat_mp'" class="mt-2 grid grid-cols-2 lg:grid-cols-4 gap-2 text-xs">
          <div class="bg-canvas border border-default rounded-md px-3 py-2">
            <div class="text-muted mb-0.5">{{ $t('saasChannel.channelConfig.list.listSource') }}</div>
            <div v-if="ch.config?.list_session_token" :class="listStatusClass(ch.config?.list_sync_status)">
              {{ ch.config?.list_account_nickname || $t('saasChannel.channelConfig.list.bound') }}
              · {{ listStatusLabel(ch.config?.list_sync_status) }}
            </div>
            <div v-else class="text-warning-700">{{ $t('saasChannel.channelConfig.list.notBoundHint') }}</div>
          </div>
          <div class="bg-canvas border border-default rounded-md px-3 py-2">
            <div class="text-muted mb-0.5">{{ $t('saasChannel.channelConfig.list.urlVerification') }}</div>
            <div :class="ch.config?.config_verified_at ? 'text-success-700' : 'text-warning-700'">
              {{ ch.config?.config_verified_at ? $t('saasChannel.channelConfig.list.verifiedAt', { time: ch.config.config_verified_at }) : $t('saasChannel.channelConfig.list.notVerifiedHint') }}
            </div>
          </div>
          <div class="bg-canvas border border-default rounded-md px-3 py-2">
            <div class="text-muted mb-0.5">{{ $t('saasChannel.channelConfig.list.lastEvent') }}</div>
            <div class="text-default">{{ ch.config?.last_event_at || $t('saasChannel.channelConfig.list.noEventYet') }}</div>
          </div>
          <div class="bg-canvas border border-default rounded-md px-3 py-2">
            <div class="text-muted mb-0.5">{{ $t('saasChannel.channelConfig.list.lastError') }}</div>
            <div :class="ch.config?.last_error ? 'text-danger-600' : 'text-default'">{{ ch.config?.last_error || $t('saasChannel.channelConfig.list.none') }}</div>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="text-center py-16 bg-surface rounded-lg border border-default">
      <div class="text-4xl mb-4">🔗</div>
      <p class="text-lg font-medium text-default mb-2">{{ $t('saasChannel.channelConfig.list.emptyTitle') }}</p>
      <p class="text-sm text-muted mb-6">{{ $t('saasChannel.channelConfig.list.emptyDesc') }}</p>
      <BaseButton @click="openAddChannel">{{ $t('saasChannel.channelConfig.list.addFirst') }}</BaseButton>
    </div>
    </div>

    <!-- ==================== 添加/编辑弹窗 ==================== -->
    <BaseModal
      v-model="showForm"
      :title="editingId ? $t('saasChannel.channelConfig.modal.editTitle') : $t('saasChannel.channelConfig.modal.createTitle')"
      size="xl"
      :close-on-overlay="false"
      :mode="editingId ? 'edit' : 'create'"
    >
      <div>
        <!-- 操作按钮区（第一行） -->
        <div class="flex items-center gap-2 mb-3">
          <BaseButton :disabled="submitting" @click="handleSubmit">{{ $t('common.button.save') }}</BaseButton>
          <BaseButton intent="secondary" :disabled="submitting" @click="handleSaveAndClose">{{ $t('common.button.saveAndClose') }}</BaseButton>
          <BaseButton v-if="editingId && form.channel_type !== 'wecom_app_notify'" intent="ghost" :disabled="verifying" @click="handleVerify(editingId)">{{ $t('saasChannel.channelConfig.actions.verifyConnection') }}</BaseButton>
        </div>

        <p v-if="!editingId" class="text-sm text-muted mb-3">{{ $t('saasChannel.channelConfig.modal.selectPlatformHint') }}</p>

        <!-- 存量企微应用通知迁移提示：类型已合并进「企业微信」的通知用途（2026-11-15），
             存量行保留展示与编辑，仍有效 -->
        <div v-if="editingId && form.channel_type === 'wecom_app_notify'" class="bg-primary-50 border border-primary-200 rounded-lg p-3 mb-3 text-sm text-primary-800">
          {{ $t('saasChannel.channelConfig.modal.wecomAppNotifyNote') }}
        </div>

        <!-- 渠道类型选择 -->
        <div v-if="!editingId" class="grid grid-cols-8 gap-2 mb-3">
          <button
            v-for="ct in channelTypes" :key="ct.value"
            @click="selectChannelType(ct.value)"
            class="flex flex-col items-center gap-1.5 py-3 px-2 rounded-lg border-2 transition-all cursor-pointer"
            :class="form.channel_type === ct.value ? 'border-primary-400 bg-primary-50' : 'border-default hover:border-hover'"
          >
            <span class="text-lg">{{ ct.icon }}</span>
            <span class="text-xs font-medium" :class="form.channel_type === ct.value ? 'text-primary-700' : 'text-default'">{{ $t(ct.labelKey) }}</span>
          </button>
        </div>

        <!-- 渠道名称（用户自定义，用于区分同租户多个同类渠道） -->
        <div class="mb-3">
          <label class="text-sm text-muted mb-1 block">
            {{ $t('saasChannel.channelConfig.modal.channelName') }} <span class="text-danger-500">*</span>
          </label>
          <BaseInput
            v-model="form.name"
            :placeholder="$t('saasChannel.channelConfig.modal.channelNamePlaceholder')"
            maxlength="50"
          />
        </div>

        <!-- 配置指引摘要 -->
        <div class="bg-warning-50 border border-warning-200 rounded-lg p-3 mb-3 text-sm text-warning-800">
          <p class="font-medium mb-1.5">{{ currentGuide.title }}</p>
          <ol class="list-decimal list-inside space-y-0.5 text-warning-700">
            <li v-for="(step, i) in currentGuide.steps" :key="i">{{ step }}</li>
          </ol>
          <a v-if="currentGuide.docUrl" :href="currentGuide.docUrl" target="_blank"
            class="inline-block mt-1.5 text-primary-600 hover:underline text-xs">
            {{ $t('saasChannel.channelConfig.modal.gotoAdminConsole', { type: channelTypeLabel(form.channel_type) }) }}
          </a>
        </div>

        <!-- 应用「通知用途」单选（企微渠道合并 2026-11-15、飞书通知接入 2026-11-15）：
             notify_only 只填发消息凭据，无回调链路 -->
        <div v-if="supportsNotifyUsage" class="mb-3">
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.modal.notifyUsageLabel') }}</label>
          <div class="grid grid-cols-3 gap-2">
            <label
              v-for="u in NOTIFY_USAGES" :key="u.value"
              class="flex items-start gap-2 rounded-lg border p-2.5 cursor-pointer transition-colors"
              :class="notifyUsage === u.value ? 'border-primary-400 bg-primary-50' : 'border-default hover:border-hover'"
            >
              <input
                type="radio"
                name="notify-usage"
                :value="u.value"
                v-model="notifyUsage"
                class="mt-0.5 w-4 h-4 text-primary-600 focus:ring-primary-500"
              />
              <span class="min-w-0">
                <span class="block text-sm font-medium text-default">{{ $t(u.labelKey) }}</span>
                <span class="block text-xs text-muted mt-0.5">{{ $t(u.descKey) }}</span>
              </span>
            </label>
          </div>
        </div>

        <!-- 表单字段（一行4个） -->
        <div class="grid grid-cols-4 gap-3">
          <div v-for="field in channelFields" :key="field.key">
            <label class="text-sm text-muted mb-1 block">{{ field.label }}</label>
            <!-- file 类型：用 input[type=file] 上传，读为文本后存入 config -->
            <input
              v-if="field.type === 'file'"
              type="file"
              accept=".pem,.key,.txt"
              @change="(e: any) => handleFileUpload(field.key, e)"
              class="block w-full text-sm text-default file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100 cursor-pointer"
            />
            <BaseInput
              v-else
              v-model="form.config[field.key]"
              :type="field.type === 'password' ? 'password' : 'text'"
              :placeholder="field.placeholder"
            />
            <p v-if="field.hint" class="mt-1 text-xs text-muted">{{ field.hint }}</p>
            <p v-if="field.type === 'file' && form.config[field.key]" class="mt-1 text-xs text-success-700">{{ $t('saasChannel.channelConfig.modal.uploaded') }}</p>
          </div>

          <!-- 关联数字员工（wecom_kf 渠道由客服账号级"绑定数字员工"决定，wechat_mp 内容源
               不进收发消息链路，wecom_app_notify 为外发通知渠道无对话入口；企微应用
               「仅通知」用途同样无对话入口，均隐藏主表字段避免误导） -->
          <div v-if="form.channel_type !== 'wecom_kf' && form.channel_type !== 'wechat_mp' && form.channel_type !== 'wecom_app_notify' && !isNotifyOnly">
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.modal.linkAgent') }}</label>
            <BaseSelect v-model="form.subagent_type">
              <option value="">{{ $t('saasChannel.channelConfig.modal.dontBind') }}</option>
              <option v-for="sa in availableSubagents" :key="sa.agent_id" :value="sa.agent_id">{{ sa.name }} ({{ sa.agent_id }})</option>
            </BaseSelect>
            <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.modal.linkAgentHint') }}</p>
          </div>
        </div>

        <!-- 媒体识别开关（2026-11-19）：语音 ASR 默认开、图片识别默认关，识别消耗租户积分 -->
        <div v-if="supportsMediaSwitches" class="mt-3 pt-3 border-t border-default space-y-2">
          <div class="text-sm font-medium text-default">{{ $t('saasChannel.channelConfig.modal.mediaSection') }}</div>
          <div class="flex items-start gap-2">
            <input
              id="media-asr-enabled"
              type="checkbox"
              v-model="form.config.asr_enabled"
              class="mt-1 w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
            />
            <label for="media-asr-enabled" class="text-sm text-default cursor-pointer">{{ $t('saasChannel.channelConfig.modal.asrLabel') }}</label>
            <p class="text-xs text-muted">{{ $t('saasChannel.channelConfig.modal.asrHint') }}</p>
          </div>
          <div class="flex items-start gap-2">
            <input
              id="media-image-enabled"
              type="checkbox"
              v-model="form.config.image_recognition_enabled"
              class="mt-1 w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
            />
            <label for="media-image-enabled" class="text-sm text-default cursor-pointer">{{ $t('saasChannel.channelConfig.modal.imageLabel') }}</label>
            <p class="text-xs text-muted">{{ $t('saasChannel.channelConfig.modal.imageHint') }}</p>
          </div>
        </div>

        <!-- 官网客服专属：身份模式 / 签名密钥 / 集成代码（设计 §4.8） -->
        <div v-if="form.channel_type === 'web_c'" class="mt-3 pt-3 border-t border-default space-y-3">
          <div class="grid grid-cols-2 gap-3">
            <div>
              <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.webc.identityMode') }}</label>
              <div class="flex items-center gap-2">
                <BaseSelect v-model="form.config.identity_mode" class="flex-1">
                  <option value="anon">{{ $t('saasChannel.channelConfig.webc.identityAnon') }}</option>
                  <option value="uid">{{ $t('saasChannel.channelConfig.webc.identityUid') }}</option>
                  <option value="ext">{{ $t('saasChannel.channelConfig.webc.identityExt') }}</option>
                </BaseSelect>
                <BaseButton v-if="form.config.identity_mode !== 'ext'" size="md" @click="downloadWebCDemo">{{ $t('saasChannel.channelConfig.webc.downloadDemo') }}</BaseButton>
              </div>
              <p v-if="form.config.identity_mode !== 'ext'" class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.downloadDemoHint') }}</p>
              <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.identityModesHelp') }}</p>
            </div>
            <!-- 签名密钥仅签名链接模式需要（anon/uid 不签名，隐藏避免误导） -->
            <div v-if="editingId && form.config.identity_mode === 'ext'">
              <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.webc.signSecret') }}</label>
              <div class="flex items-center gap-2">
                <code class="text-xs bg-canvas rounded px-2 py-2 flex-1 truncate font-mono break-all whitespace-normal">{{ form.config.channel_secret || $t('saasChannel.channelConfig.webc.secretGeneratedAfterSave') }}</code>
                <BaseButton size="sm" intent="ghost" @click="copyWebCSecret">{{ $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
                <BaseButton size="sm" intent="secondary" :disabled="rotatingWebCSecret" @click="rotateWebCSecretKey">{{ $t('saasChannel.channelConfig.actions.reset') }}</BaseButton>
              </div>
              <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.secretResetHint') }}</p>
            </div>
          </div>

          <!-- 聊天页 Logo（2026-11-26）：data URL 直存 config、随聊天页 bootstrap 下发；
               空串 = 系统默认图标 -->
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.webc.logoLabel') }}</label>
            <div class="flex items-center gap-3">
              <img v-if="form.config.logo" :src="form.config.logo" :alt="$t('saasChannel.channelConfig.webc.logoPreviewAlt')" class="w-9 h-9 rounded-full object-cover shrink-0 border border-default" />
              <div v-else class="w-9 h-9 rounded-full bg-primary-50 text-primary-600 flex items-center justify-center shrink-0">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" class="w-5 h-5">
                  <path d="M21 12a8 8 0 0 1-8 8H5l-2 2V12a8 8 0 0 1 8-8h2a8 8 0 0 1 8 8z" stroke-linecap="round" stroke-linejoin="round"/>
                </svg>
              </div>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/svg+xml"
                @change="onWebCLogoChange"
                class="block text-sm text-default file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100 cursor-pointer"
              />
              <BaseButton v-if="form.config.logo" size="sm" intent="danger-ghost" @click="form.config.logo = ''">{{ $t('saasChannel.channelConfig.webc.restoreDefault') }}</BaseButton>
            </div>
            <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.logoHint') }}</p>
          </div>

          <!-- 留资归属员工（2026-11-20 方案 2）：留资线索 assigned_to + 留资通知
               「线索归属员工」接收人来源；官网客服无客服账号体系，按渠道配置 -->
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.webc.leadAssignee') }}</label>
            <BaseSelect v-model="form.config.lead_assignee_user_id">
              <option value="">{{ $t('saasChannel.channelConfig.webc.leadAssigneeUnset') }}</option>
              <option v-for="u in tenantUsers" :key="u.user_id" :value="u.user_id">{{ tenantUserName(u.user_id) }}</option>
            </BaseSelect>
            <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.leadAssigneeHint') }}</p>
          </div>

          <!-- 顾问二维码（2026-12-07）：客户索要顾问微信二维码时由 send_advisor_qr
               工具随回复下发；官网客服无客服账号体系，按渠道配置（对齐 wecom_kf
               客服账号顾问二维码语义） -->
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.webc.advisorQrLabel') }}</label>
            <div class="flex items-center gap-3">
              <img
                v-if="webcAdvisorQrPreview"
                :src="webcAdvisorQrPreview"
                class="w-12 h-12 rounded-lg border border-default object-cover"
              />
              <input
                type="file"
                accept=".png,.jpg,.jpeg"
                @change="handleWebCAdvisorQrUpload"
                class="text-sm text-default file:mr-2 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100 cursor-pointer"
              />
              <BaseButton v-if="webcAdvisorQrPreview" intent="ghost" size="sm" @click="clearWebCAdvisorQr">{{ $t('saasChannel.channelConfig.webc.advisorQrRemove') }}</BaseButton>
            </div>
            <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.advisorQrHint') }}</p>
          </div>

          <!-- 附件上传开关（默认关：纯文字聊天） -->
          <div class="flex items-start gap-2">
            <input
              id="webc-allow-attachment"
              type="checkbox"
              v-model="form.config.allow_attachment"
              class="mt-1 w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
            />
            <label for="webc-allow-attachment" class="text-sm text-default cursor-pointer">{{ $t('saasChannel.channelConfig.webc.allowAttachment') }}</label>
            <p class="text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.allowAttachmentHint') }}</p>
          </div>

          <!-- 历史会话入口开关（默认关；仅签名链接模式可开，anon/uid 服务端强制关闭，
               此处禁用置灰让管理员可见该约束） -->
          <div class="flex items-start gap-2">
            <input
              id="webc-show-history"
              type="checkbox"
              v-model="form.config.show_history"
              :disabled="form.config.identity_mode !== 'ext'"
              class="mt-1 w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500 disabled:opacity-50 disabled:cursor-not-allowed"
            />
            <label for="webc-show-history" class="text-sm text-default cursor-pointer" :class="form.config.identity_mode !== 'ext' ? 'text-muted' : ''">{{ $t('saasChannel.channelConfig.webc.showHistory') }}</label>
            <p class="text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.showHistoryHint') }}{{ form.config.identity_mode === 'uid' ? $t('saasChannel.channelConfig.webc.showHistoryUidNote') : (form.config.identity_mode === 'anon' ? $t('saasChannel.channelConfig.webc.showHistoryAnonNote') : '') }}</p>
          </div>

          <!-- 集成代码 -->
          <div class="bg-canvas rounded-lg p-3">
            <div class="text-sm font-medium text-default mb-2">{{ $t('saasChannel.channelConfig.webc.integrationCode') }}</div>
            <p v-if="form.config.identity_mode === 'uid'" class="text-xs text-warning-600 mb-2">{{ $t('saasChannel.channelConfig.webc.uidModeNote1') }} <code class="font-mono">{{ uidPlaceholderCode }}</code> {{ $t('saasChannel.channelConfig.webc.uidModeNote2') }}</p>
            <p v-else-if="form.config.identity_mode === 'ext'" class="text-xs text-warning-600 mb-2">{{ $t('saasChannel.channelConfig.webc.extModeNote') }}</p>
            <template v-if="editingId">
              <div class="space-y-2 text-xs">
                <div>
                  <div class="text-muted mb-1">{{ $t('saasChannel.channelConfig.webc.chatUrlLabel') }}</div>
                  <div class="flex items-center gap-2">
                    <code class="flex-1 bg-surface border border-default rounded px-2 py-1.5 font-mono break-all whitespace-normal text-default">{{ webCChatUrl }}</code>
                    <BaseButton size="sm" intent="ghost" @click="copyText(webCChatUrl, 'saasChannel.channelConfig.webc.chatUrlToastLabel')">{{ $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
                  </div>
                </div>
                <div>
                  <div class="text-muted mb-1">{{ $t('saasChannel.channelConfig.webc.iframeEmbed') }}</div>
                  <div class="flex items-center gap-2">
                    <code class="flex-1 bg-surface border border-default rounded px-2 py-1.5 font-mono break-all whitespace-normal text-default">{{ webCIframeCode }}</code>
                    <BaseButton size="sm" intent="ghost" @click="copyText(webCIframeCode, 'saasChannel.channelConfig.webc.iframeCodeLabel')">{{ $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
                  </div>
                </div>
              </div>
            </template>
            <p v-else class="text-xs text-muted">{{ $t('saasChannel.channelConfig.webc.integrationSaveFirst') }}</p>
          </div>

          <!-- userid 链接说明（uid 模式） -->
          <details v-if="form.config.identity_mode === 'uid'" class="bg-canvas rounded-lg p-3">
            <summary class="cursor-pointer text-sm font-medium text-default">{{ $t('saasChannel.channelConfig.webc.uidDocTitle') }}</summary>
            <div class="mt-2 text-xs text-muted space-y-2">
              <p>{{ $t('saasChannel.channelConfig.webc.uidDocP1') }} <code class="font-mono">{{ uidDocCode1 }}</code>{{ $t('saasChannel.channelConfig.webc.uidDocP2') }} <code class="font-mono">{{ uidDocCode2 }}</code> {{ $t('saasChannel.channelConfig.webc.uidDocP3') }}</p>
              <p class="text-default">{{ $t('saasChannel.channelConfig.webc.uidDocWarn1') }}<b class="text-default">{{ $t('saasChannel.channelConfig.webc.uidDocWarnBold') }}</b>{{ $t('saasChannel.channelConfig.webc.uidDocWarn2') }}</p>
            </div>
          </details>

          <!-- 签名算法说明（仅 ext 模式；anon/uid 不使用签名故隐藏） -->
          <details v-if="form.config.identity_mode === 'ext'" class="bg-canvas rounded-lg p-3">
            <summary class="flex items-center justify-between cursor-pointer text-sm font-medium text-default">
              <span>{{ $t('saasChannel.channelConfig.webc.extDocTitle') }}</span>
              <BaseButton size="sm" intent="ghost" @click.stop.prevent="copyWebCSignDoc">{{ $t('saasChannel.channelConfig.webc.copyMd') }}</BaseButton>
            </summary>
            <div class="mt-2 text-xs text-muted space-y-2">
              <p>{{ $t('saasChannel.channelConfig.webc.extDocP1') }}<b class="text-default">{{ $t('saasChannel.channelConfig.webc.extDocBold') }}</b>{{ $t('saasChannel.channelConfig.webc.extDocP2') }}</p>
              <p>{{ $t('saasChannel.channelConfig.webc.extDocLinkFormatLabel') }}<code class="font-mono">{{ extDocLinkCode }}</code>（<code class="font-mono">{BASE_URL}</code> = {{ $t('saasChannel.channelConfig.webc.chatPageSiteUrl') }} <code class="font-mono">{{ siteOrigin }}</code>）</p>
              <p>{{ $t('saasChannel.channelConfig.webc.extDocAlgoLabel') }}<code class="font-mono">sig = HMAC-SHA256(key=channel_secret, message="{userid}.{ts}.{name}")</code> {{ $t('saasChannel.channelConfig.webc.extDocAlgoNote') }}</p>
              <div class="bg-surface border border-default rounded p-2">
                <p class="font-medium text-default mb-1">{{ $t('saasChannel.channelConfig.webc.placeholderValues') }}</p>
                <ul class="list-disc list-inside space-y-0.5">
                  <li><code class="font-mono">{BASE_URL}</code> = {{ $t('saasChannel.channelConfig.webc.chatPageSiteUrl') }} <code class="font-mono text-default">{{ siteOrigin }}</code>{{ $t('saasChannel.channelConfig.webc.sameSiteAsConsole') }}</li>
                  <li><code class="font-mono">{tenant_id}</code> = {{ $t('saasChannel.channelConfig.webc.currentTenant') }} <code class="font-mono text-default">{{ tenantId }}</code></li>
                  <li><code class="font-mono">{config_id}</code> = {{ $t('saasChannel.channelConfig.webc.currentChannel') }} <code class="font-mono text-default">{{ editingId }}</code></li>
                  <li><code class="font-mono">channel_secret</code>{{ $t('saasChannel.channelConfig.webc.channelSecretFieldNote') }} = <code class="font-mono break-all whitespace-normal">{{ form.config.channel_secret || $t('saasChannel.channelConfig.webc.secretGeneratedAfterSave') }}</code></li>
                </ul>
              </div>
              <pre class="bg-surface border border-default rounded p-2 font-mono text-[11px] overflow-x-auto text-default whitespace-pre-wrap">{{ webCSignSamples }}</pre>
            </div>
          </details>
        </div>

        <!-- 微信客服特有：客服账号管理（编辑模式内嵌完整管理；新增模式仅提示） -->
        <div v-if="form.channel_type === 'wecom_kf'" class="mt-3 pt-3 border-t border-default">
          <template v-if="editingId">
            <div class="bg-canvas rounded-lg p-3">
              <div class="flex items-center justify-between mb-2">
                <span class="text-sm font-medium text-default">{{ $t('saasChannel.channelConfig.kf.sectionTitle') }}</span>
                <div class="flex items-center gap-1">
                  <BaseButton intent="ghost" size="sm" @click="goNotificationRules('channel')">{{ $t('saasChannel.channelConfig.actions.notificationRules') }}</BaseButton>
                  <BaseButton intent="ghost" size="sm" @click="openKfAccountCreate({ config_id: editingId })">{{ $t('saasChannel.channelConfig.kf.addAccount') }}</BaseButton>
                </div>
              </div>
              <div v-if="(kfAccountMap[editingId] || []).length === 0" class="text-xs text-muted text-center py-2">
                {{ $t('saasChannel.channelConfig.kf.emptyHint') }}
              </div>
              <div v-else class="space-y-2">
                <div
                  v-for="acc in kfAccountMap[editingId]"
                  :key="acc.open_kfid"
                  class="bg-surface border border-default rounded-md px-3 py-2 flex items-center justify-between gap-2"
                >
                  <div class="flex items-center gap-3 min-w-0 flex-wrap">
                    <span class="text-sm font-medium text-default">{{ acc.name }}</span>
                    <span class="text-xs text-muted font-mono">{{ acc.open_kfid }}</span>
                    <span class="text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.owner') }}{{ tenantUserName(acc.tenant_user_id) }}</span>
                    <span v-if="acc.expire_at" class="text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.expire', { time: acc.expire_at }) }}</span>
                    <span class="text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.credit') }} {{ acc.credit_used }}<template v-if="acc.credit_limit > 0">/{{ acc.credit_limit }}</template></span>
                    <span class="text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.referral', { count: acc.referral_count }) }}</span>
                  </div>
                  <div class="flex items-center gap-1 flex-shrink-0">
                    <BaseButton intent="ghost" size="sm" @click="goNotificationRules('kf_config', acc.open_kfid)">{{ $t('saasChannel.channelConfig.actions.notificationRules') }}</BaseButton>
                    <BaseButton intent="ghost" size="sm" @click="viewKfQr({ config_id: editingId }, acc)">{{ $t('saasChannel.channelConfig.actions.qrCode') }}</BaseButton>
                    <BaseButton intent="ghost" size="sm" @click="openKfAccountEdit({ config_id: editingId }, acc)">{{ $t('common.button.edit') }}</BaseButton>
                    <BaseButton intent="danger-ghost" size="sm" :disabled="deletingKfAccount" @click="handleDeleteKfAccount({ config_id: editingId }, acc)">{{ $t('common.button.delete') }}</BaseButton>
                  </div>
                </div>
              </div>
            </div>
          </template>
          <p v-else class="text-sm text-muted">
            {{ $t('saasChannel.channelConfig.kf.createModeHint') }}
          </p>
        </div>

        <!-- 公众号内容特有（WP13 主通道）：扫码绑定清单源（置顶主入口） -->
        <!-- 微信 RPA 绑定（wechat_rpa）专属区块：触发模式 / 监控对象 / token / 协议告知 -->
        <div v-if="form.channel_type === 'wechat_rpa'" class="mt-3 pt-3 border-t border-default space-y-3">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.wechatRpa.triggerMode.label') }}</label>
            <BaseSelect v-model="form.config.trigger_mode">
              <option value="mention_only">{{ $t('saasChannel.channelConfig.wechatRpa.triggerMode.mentionOnly') }}</option>
              <option value="mention_or_business">{{ $t('saasChannel.channelConfig.wechatRpa.triggerMode.mentionOrBusiness') }}</option>
              <option value="all">{{ $t('saasChannel.channelConfig.wechatRpa.triggerMode.all') }}</option>
            </BaseSelect>
            <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.triggerMode.hint') }}</p>
          </div>

          <!-- 监控对象列表（平台端维护；chat_id 从连接器心跳候选清单回填） -->
          <div>
            <div class="flex items-center justify-between mb-1">
              <label class="text-sm text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.targets.label') }}</label>
              <div class="flex items-center gap-2">
                <BaseButton intent="ghost" size="sm" :disabled="wrcRecentLoading" @click="loadWrcRecentChats(editingId || '')">{{ wrcRecentLoading ? $t('common.state.loading') : $t('saasChannel.channelConfig.wechatRpa.targets.refreshRecent') }}</BaseButton>
                <BaseButton intent="ghost" size="sm" @click="addWrcTargetManual">{{ $t('saasChannel.channelConfig.wechatRpa.targets.addManual') }}</BaseButton>
              </div>
            </div>
            <p class="text-xs text-muted mb-2">{{ $t('saasChannel.channelConfig.wechatRpa.targets.hint') }}</p>
            <!-- 近期会话候选（连接器连接后才有数据） -->
            <div v-if="wrcRecentChats.length > 0" class="mb-2 flex flex-wrap gap-1.5">
              <button
                v-for="chat in wrcRecentChats"
                :key="chat.chat_id"
                type="button"
                class="text-xs px-2 py-1 rounded border border-default bg-canvas hover:bg-surface-hover text-default cursor-pointer"
                :title="chat.chat_id"
                @click="addWrcTargetFromRecent(chat)"
              >+ {{ chat.chat_name || chat.chat_id }}</button>
            </div>
            <p v-else-if="wrcRecentStale" class="text-xs text-warning-700 mb-2">{{ $t('saasChannel.channelConfig.wechatRpa.targets.noRecent') }}</p>
            <div v-for="(target, ti) in wrcTargets" :key="ti" class="flex items-center gap-2 mb-2">
              <BaseSelect v-model="target.target_type" class="w-28 flex-shrink-0">
                <option value="group">{{ $t('saasChannel.channelConfig.wechatRpa.targets.typeGroup') }}</option>
                <option value="direct">{{ $t('saasChannel.channelConfig.wechatRpa.targets.typeDirect') }}</option>
              </BaseSelect>
              <BaseInput v-model="target.chat_name" :placeholder="$t('saasChannel.channelConfig.wechatRpa.targets.namePlaceholder')" class="flex-1" />
              <BaseInput v-model="target.chat_id" :placeholder="$t('saasChannel.channelConfig.wechatRpa.targets.idPlaceholder')" class="flex-1 font-mono" />
              <BaseButton intent="danger-ghost" size="sm" @click="removeWrcTarget(ti)">{{ $t('common.delete') }}</BaseButton>
            </div>
          </div>

          <!-- 连接器 token：创建后一次性显示；编辑态支持轮换 -->
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.wechatRpa.token.label') }}</label>
            <div v-if="wrcTokenPlaintext" class="bg-warning-50 border border-warning-200 rounded-lg p-3">
              <div class="flex items-center gap-2">
                <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-warning-800 font-mono select-all break-all">{{ wrcTokenPlaintext }}</code>
                <BaseButton intent="ghost" size="sm" @click="copyUrl(wrcTokenPlaintext, 'wrc-token')">{{ copied['wrc-token'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
              </div>
              <p class="mt-1.5 text-xs text-warning-700">{{ $t('saasChannel.channelConfig.wechatRpa.token.oneTimeHint') }}</p>
            </div>
            <div v-else class="flex items-center gap-2">
              <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-muted font-mono">••••••••</code>
              <BaseButton v-if="editingId" intent="secondary" size="sm" :disabled="wrcRotating" @click="handleRotateWrcToken">
                {{ wrcRotating ? $t('saasChannel.channelConfig.wechatRpa.token.rotating') : $t('saasChannel.channelConfig.wechatRpa.token.rotate') }}
              </BaseButton>
            </div>
            <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.wechatRpa.token.hint') }}</p>
          </div>

          <!-- 服务协议风险告知（创建必勾；业务决策项 1） -->
          <div v-if="!editingId" class="bg-danger-50 border border-danger-200 rounded-lg p-3 space-y-2">
            <p class="text-sm font-medium text-danger-700">{{ $t('saasChannel.channelConfig.wechatRpa.agreement.title') }}</p>
            <div class="text-xs text-danger-700 space-y-1 whitespace-pre-line">{{ $t('saasChannel.channelConfig.wechatRpa.agreement.body') }}</div>
            <label class="flex items-start gap-2 text-xs text-default cursor-pointer">
              <input v-model="wrcAgreed" type="checkbox" class="w-3.5 h-3.5 mt-0.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
              <span>{{ $t('saasChannel.channelConfig.wechatRpa.agreement.checkbox') }}</span>
            </label>
          </div>
        </div>

        <div v-if="form.channel_type === 'wechat_mp'" class="mt-3 pt-3 border-t border-default">
          <div class="bg-primary-50 border border-primary-200 rounded-lg p-4 space-y-3">
            <div class="flex items-center justify-between gap-2">
              <div>
                <p class="text-sm font-medium text-default">{{ $t('saasChannel.channelConfig.mp.scanBindTitle') }}</p>
                <p class="mt-0.5 text-xs text-muted">
                  {{ $t('saasChannel.channelConfig.mp.scanBindDesc') }}
                </p>
              </div>
            </div>

            <!-- 已绑定：昵称 + 四态徽标 + 同步信息 -->
            <template v-if="mpList.bound && !mpScan.active">
              <div class="bg-surface rounded-lg p-3 space-y-2">
                <div class="flex items-center gap-2 flex-wrap">
                  <span class="text-sm font-medium text-default">{{ mpList.nickname || $t('saasChannel.channelConfig.mp.officialAccount') }}</span>
                  <BaseBadge :intent="mpListStatusIntent">{{ mpListStatusLabel }}</BaseBadge>
                </div>
                <div class="grid grid-cols-2 gap-2 text-xs text-muted">
                  <div>{{ $t('saasChannel.channelConfig.mp.lastSync') }}{{ formatDateTime(mpList.last_sync_at) || $t('saasChannel.channelConfig.mp.notSyncedYet') }}</div>
                  <div>{{ $t('saasChannel.channelConfig.mp.syncInterval', { hours: mpList.sync_interval_hours || 1 }) }}</div>
                </div>
                <div class="flex items-center gap-2 flex-wrap text-xs text-muted">
                  <label :title="$t('saasChannel.channelConfig.mp.maxArticlesTitle')">{{ $t('saasChannel.channelConfig.mp.maxArticlesLabel') }}</label>
                  <BaseInput
                    v-model="mpMaxArticles"
                    type="number"
                    size="sm"
                    class="w-20"
                    :min="1"
                    :max="500"
                    :disabled="mpBusy"
                  />
                  <span>{{ mpList.backfill_done === false
                    ? $t('saasChannel.channelConfig.mp.backfillPending')
                    : $t('saasChannel.channelConfig.mp.backfillDone') }}</span>
                </div>
                <div class="flex items-center gap-2 flex-wrap pt-1">
                  <label class="text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.syncMode') }}</label>
                  <BaseSelect
                    :key="mpModeSelectKey"
                    :value="mpList.sync_mode || 'auto_all'"
                    size="sm"
                    class="w-36"
                    :disabled="mpModeSwitching"
                    @change="handleSwitchSyncMode(($event.target as HTMLSelectElement).value as ListSyncMode)"
                  >
                    <option value="auto_all">{{ $t('saasChannel.channelConfig.mp.modeAutoAll') }}</option>
                    <option value="manual">{{ $t('saasChannel.channelConfig.mp.modeManual') }}</option>
                  </BaseSelect>
                  <span v-if="mpModeSwitching" class="text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.switching') }}</span>
                  <span class="flex-1"></span>
                  <BaseButton intent="secondary" size="sm" :disabled="mpBusy" @click="openHistoryDialog">{{ $t('saasChannel.channelConfig.mp.viewHistory') }}</BaseButton>
                  <BaseButton intent="secondary" size="sm" :disabled="mpBusy" @click="handleStartScan">{{ $t('saasChannel.channelConfig.mp.rescan') }}</BaseButton>
                  <BaseButton intent="danger-ghost" size="sm" :disabled="mpBusy" @click="handleUnbind">{{ $t('saasChannel.channelConfig.mp.unbind') }}</BaseButton>
                </div>
                <p class="text-xs text-muted">
                  {{ $t('saasChannel.channelConfig.mp.manualModeNote') }}
                </p>
              </div>
            </template>

            <!-- 未绑定：扫码授权按钮 -->
            <div v-else-if="!mpScan.active">
              <BaseButton intent="primary" :disabled="mpBusy" @click="handleStartScan">
                {{ mpBusy ? $t('saasChannel.channelConfig.mp.starting') : $t('saasChannel.channelConfig.mp.scanAuthorize') }}
              </BaseButton>
              <p v-if="mpList.status === 'expired' || mpList.status === 'account_error'" class="mt-1 text-xs text-danger-600">
                {{ mpList.status === 'account_error'
                  ? $t('saasChannel.channelConfig.mp.accountErrorStatus')
                  : $t('saasChannel.channelConfig.mp.expiredStatus') }}
              </p>
            </div>

            <!-- 扫码中：二维码 + 轮询状态 -->
            <div v-if="mpScan.active" class="flex flex-col items-center gap-2 py-2">
              <img v-if="mpScan.qrDataUrl" :src="mpScan.qrDataUrl" :alt="$t('saasChannel.channelConfig.mp.qrAlt')"
                class="w-44 h-44 rounded-lg border border-default bg-white" />
              <p class="text-xs text-muted">
                {{ mpScan.hint || $t('saasChannel.channelConfig.mp.scanHintDefault') }}
              </p>
              <p v-if="mpScan.error" class="text-xs text-danger-600">{{ mpScan.error }}</p>
              <div class="flex gap-2">
                <BaseButton intent="secondary" size="sm" @click="handleRefreshQr">{{ $t('saasChannel.channelConfig.mp.refreshQr') }}</BaseButton>
                <BaseButton intent="ghost" size="sm" @click="handleCancelScan">{{ $t('common.button.cancel') }}</BaseButton>
              </div>
            </div>
          </div>
        </div>

        <!-- 公众号内容特有（WP11，保留）：回调高级配置（可选，折叠） -->
        <div v-if="form.channel_type === 'wechat_mp'" class="mt-3">
          <button
            type="button"
            class="flex items-center gap-1 text-sm text-muted hover:text-default"
            @click="mpAdvancedOpen = !mpAdvancedOpen"
          >
            <span>{{ mpAdvancedOpen ? '▾' : '▸' }}</span>
            {{ $t('saasChannel.channelConfig.mp.advancedTitle') }}
          </button>
          <p class="mt-1 text-xs text-muted">
            {{ $t('saasChannel.channelConfig.mp.advancedDesc') }}
          </p>
        </div>
        <div v-if="form.channel_type === 'wechat_mp' && mpAdvancedOpen" class="mt-3 pt-3 border-t border-default">
          <div class="bg-canvas rounded-lg p-3 space-y-3">
            <label class="flex items-center gap-2 text-sm text-default cursor-pointer">
              <input type="checkbox" v-model="form.config.enabled" class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
              <span class="font-medium">{{ $t('saasChannel.channelConfig.mp.enableCallback') }}</span>
              <span class="text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.enableCallbackHint') }}</span>
            </label>
            <div>
              <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.mp.customTokenLabel') }}</label>
              <BaseInput
                v-model="mpCustomToken"
                :placeholder="$t('saasChannel.channelConfig.mp.customTokenPlaceholder')"
                maxlength="32"
              />
              <p v-if="mpCustomTokenError" class="mt-1 text-xs text-danger-600">{{ mpCustomTokenError }}</p>
              <p v-else class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.customTokenHint') }}</p>
            </div>
            <div>
              <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.mp.callbackTokenLabel') }}</label>
              <div v-if="mpTokenPlaintext" class="bg-warning-50 border border-warning-200 rounded-lg p-3">
                <div class="flex items-center gap-2">
                  <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-warning-800 font-mono select-all break-all">{{ mpTokenPlaintext }}</code>
                  <BaseButton intent="ghost" size="sm" @click="copyMpToken">{{ $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
                </div>
                <p class="mt-1.5 text-xs text-warning-700">{{ mpTokenPlaintextHint }}</p>
              </div>
              <div v-else class="flex items-center gap-2">
                <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-muted font-mono">{{ mpTokenPlaceholder }}</code>
                <BaseButton v-if="editingId" intent="secondary" size="sm" :disabled="rotatingToken" @click="handleRotateMpToken">
                  {{ rotatingToken ? $t('saasChannel.channelConfig.mp.resetting') : $t('saasChannel.channelConfig.mp.resetToken') }}
                </BaseButton>
              </div>
              <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.tokenResetHint') }}</p>
            </div>
            <div class="bg-danger-50 border border-danger-200 rounded-lg p-3 text-xs text-danger-700 space-y-1">
              <p class="font-medium">{{ $t('saasChannel.channelConfig.mp.coexistTitle') }}</p>
              <p>{{ $t('saasChannel.channelConfig.mp.coexistDesc') }}</p>
            </div>
          </div>
        </div>

        <!-- 公众号保存成功后：公众平台服务器配置一站式面板（WP11）。
             三件套各带复制按钮 + 逐步指引，替代保存前占位期的零散提示。 -->
        <div v-if="form.channel_type === 'wechat_mp' && mpSetupVisible" class="mt-3 bg-success-50 border border-success-200 rounded-lg p-4 space-y-3">
          <p class="text-sm font-medium text-success-800">{{ $t('saasChannel.channelConfig.mp.setupTitle') }}</p>
          <ol class="list-decimal list-inside text-xs text-success-700 space-y-0.5">
            <li>{{ $t('saasChannel.channelConfig.mp.setupStep1') }}</li>
            <li>{{ $t('saasChannel.channelConfig.mp.setupStep2') }}</li>
            <li>{{ $t('saasChannel.channelConfig.mp.setupStep3') }}</li>
          </ol>
          <div class="space-y-2">
            <div class="flex items-center gap-2">
              <span class="text-xs text-muted w-28 flex-shrink-0">{{ $t('saasChannel.channelConfig.mp.serverUrl') }}</span>
              <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-default font-mono select-all break-all">{{ getCallbackUrl('wechat_mp', editingId || undefined) }}</code>
              <BaseButton intent="ghost" size="sm" @click="copyUrl(getCallbackUrl('wechat_mp', editingId || undefined), 'mp-setup-url')">{{ copied['mp-setup-url'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
            </div>
            <div class="flex items-center gap-2">
              <span class="text-xs text-muted w-28 flex-shrink-0">Token</span>
              <template v-if="mpTokenPlaintext">
                <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-warning-800 font-mono select-all break-all">{{ mpTokenPlaintext }}</code>
                <BaseButton intent="ghost" size="sm" @click="copyUrl(mpTokenPlaintext, 'mp-setup-token')">{{ copied['mp-setup-token'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
              </template>
              <code v-else class="flex-1 bg-surface px-3 py-2 rounded text-sm text-muted font-mono">{{ form.config.callback_token || '***' }}</code>
            </div>
            <p v-if="mpTokenPlaintext" class="text-xs text-warning-700">{{ mpTokenPlaintextHint }}</p>
            <p v-else class="text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.tokenHiddenHint') }}</p>
            <div class="flex items-center gap-2">
              <span class="text-xs text-muted w-28 flex-shrink-0">EncodingAESKey</span>
              <template v-if="mpAesKeyPlaintext">
                <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-default font-mono select-all break-all">{{ mpAesKeyPlaintext }}</code>
                <BaseButton intent="ghost" size="sm" @click="copyUrl(mpAesKeyPlaintext, 'mp-setup-aes')">{{ copied['mp-setup-aes'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
              </template>
              <span v-else class="text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.aesNotSet') }}</span>
            </div>
            <p v-if="mpAesKeyPlaintext" class="text-xs text-muted">{{ $t('saasChannel.channelConfig.mp.aesPasteHint') }}</p>
          </div>
        </div>

        <!-- 微信客服特有：处理等待提示（渠道级，所有客服账号统一生效）。
             2026-09-01 起 watchdog（超时秒数兜底）已删除：开关实际控制"智能中间反馈"
             （Excel 模板填充/技能/子智能体等长任务开始时的服务端策略提示语），
             旧 delay_seconds 不再写入；message 仅作策略文案违规时的降级兜底。 -->
        <div v-if="form.channel_type === 'wecom_kf'" class="mt-3 pt-3 border-t border-default">
          <div class="bg-canvas rounded-lg p-3 space-y-3">
            <label class="flex items-center gap-2 text-sm text-default cursor-pointer">
              <input type="checkbox" v-model="wi.enabled" class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
              <span class="font-medium">{{ $t('saasChannel.channelConfig.kf.waitingTitle') }}</span>
              <span class="text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.waitingDesc') }}</span>
            </label>
            <div v-if="wi.enabled" class="grid grid-cols-1 gap-3 pl-6">
              <div>
                <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.fallbackMessageLabel') }}</label>
                <BaseInput v-model="wi.message" :placeholder="$t('saasChannel.channelConfig.kf.defaultWaitingMessage')" />
                <p class="mt-1 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.fallbackMessageHint') }}</p>
              </div>
            </div>
          </div>
        </div>

        <!-- 回调地址提示（企业微信应用通知为纯外发通知渠道，无回调地址；
             企微/飞书应用「仅通知」用途纯服务端 API 发消息，同样无回调；
             web_c 为前端嵌入直连 API 渠道，后端无回调端点，签名参数在官网服务端生成后拼进聊天页链接，与回调无关） -->
        <div v-if="tenant && form.channel_type !== 'wecom_app_notify' && form.channel_type !== 'web_c' && !isNotifyOnly" class="mt-3 bg-primary-50 border border-primary-200 rounded-lg p-3">
          <p class="text-sm font-medium text-primary-800 mb-1">{{ $t('saasChannel.channelConfig.modal.callbackUrlTitle') }}</p>
          <p class="text-xs text-primary-600 mb-2">{{ $t('saasChannel.channelConfig.modal.callbackUrlHint', { type: channelTypeLabel(form.channel_type) }) }}</p>
          <div class="flex items-center gap-2">
            <code class="flex-1 bg-surface px-3 py-2 rounded text-sm text-primary-700 font-mono select-all break-all">{{ getCallbackUrl(form.channel_type, editingId || undefined) }}</code>
            <BaseButton intent="ghost" size="sm" @click="copyUrl(getCallbackUrl(form.channel_type, editingId || undefined), 'form')">{{ copied['form'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copy') }}</BaseButton>
          </div>
        </div>

        <div v-if="formError" class="mt-3 p-3 bg-danger-50 border border-danger-200 rounded-lg text-danger-600 text-sm">{{ formError }}</div>
      </div>
    </BaseModal>

    <!-- ==================== 客服账号弹窗（创建/编辑 + 二维码回显） ==================== -->
    <BaseModal
      v-model="showKfModal"
      :title="kfEditingOpenKfid ? $t('saasChannel.channelConfig.kf.editTitle') : $t('saasChannel.channelConfig.kf.createTitle')"
      size="lgx"
      :close-on-overlay="false"
    >
      <div class="space-y-4">
        <!-- 创建成功二维码回显 -->
        <div v-if="createdQrData" class="bg-success-50 border border-success-200 rounded-lg p-4 flex flex-col items-center">
          <p class="text-sm font-medium text-success-800 mb-2">{{ $t('saasChannel.channelConfig.kf.createdSuccess') }}</p>
          <p v-if="createdQrData.qr_title" class="text-sm font-medium text-default mb-2">{{ createdQrData.qr_title }}</p>
          <img :src="createdQrData.qr_data_url" :alt="$t('saasChannel.channelConfig.qr.title')" class="w-40 h-40 rounded-lg border border-default bg-white" />
          <p class="text-xs text-muted mt-2 break-all text-center">{{ createdQrData.contact_url }}</p>
          <div class="flex gap-2 mt-2">
            <BaseButton intent="secondary" size="sm" @click="copyUrl(createdQrData.contact_url, 'kfq')">{{ copied['kfq'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copyLink') }}</BaseButton>
            <BaseButton size="sm" @click="downloadQr(createdQrData)">{{ $t('saasChannel.channelConfig.actions.downloadQr') }}</BaseButton>
            <BaseButton intent="ghost" size="sm" @click="resetKfFormForCreate">{{ $t('saasChannel.channelConfig.kf.continueAdd') }}</BaseButton>
          </div>
        </div>

        <!-- 编辑模式：不可变字段只读展示 -->
        <div v-if="kfEditingOpenKfid" class="bg-canvas border border-default rounded-lg p-3 grid grid-cols-3 gap-3 text-xs">
          <div>
            <label class="text-muted block mb-0.5">{{ $t('saasChannel.channelConfig.kf.openKfidLabel') }}</label>
            <span class="text-default font-mono">{{ kfForm.open_kfid }}</span>
          </div>
          <div>
            <label class="text-muted block mb-0.5">{{ $t('saasChannel.channelConfig.kf.sceneLabel') }}</label>
            <span class="text-default font-mono">{{ kfForm.scene }}</span>
          </div>
          <div>
            <label class="text-muted block mb-0.5">{{ $t('saasChannel.channelConfig.kf.contactUrlLabel') }}</label>
            <span class="text-default break-all">{{ kfForm.contact_url }}</span>
          </div>
        </div>

        <div class="grid grid-cols-4 gap-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.nameLabel') }}<span class="text-danger-500">*</span></label>
            <BaseInput v-model="kfForm.name" maxlength="16" :placeholder="$t('saasChannel.channelConfig.kf.namePlaceholder')" />
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.nameHint') }}</p>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.avatarLabel') }}</label>
            <div class="flex items-center gap-2">
              <img v-if="kfForm.avatarPreview" :src="kfForm.avatarPreview" class="w-10 h-10 rounded-lg border border-default object-cover" />
              <input
                type="file"
                accept=".png,.jpg,.jpeg"
                @change="handleAvatarUpload"
                class="text-sm text-default file:mr-2 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100 cursor-pointer"
              />
            </div>
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.avatarHint') }}</p>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.ownerUserLabel') }} <span class="text-danger-500">*</span></label>
            <BaseSelect v-model="kfForm.tenant_user_id">
              <option value="">{{ $t('saasChannel.channelConfig.kf.selectUser') }}</option>
              <option v-for="u in tenantUsers" :key="u.user_id" :value="u.user_id">{{ tenantUserName(u.user_id) }}</option>
            </BaseSelect>
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.ownerUserHint') }}</p>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.bindAgentLabel') }} <span class="text-danger-500">*</span></label>
            <BaseSelect v-model="kfForm.subagent_type">
              <option value="">{{ $t('saasChannel.channelConfig.kf.selectAgent') }}</option>
              <option v-for="sa in availableSubagents" :key="sa.agent_id" :value="sa.agent_id">{{ sa.name }} ({{ sa.agent_id }})</option>
            </BaseSelect>
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.bindAgentHint') }}</p>
          </div>
          <div class="col-span-4">
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.welcomeLabel') }}</label>
            <textarea
              v-model="kfForm.welcome_message"
              rows="3"
              :placeholder="$t('saasChannel.channelConfig.kf.welcomePlaceholder')"
              class="w-full rounded-lg border border-default bg-white px-3 py-2 text-sm text-default placeholder:text-muted transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500/20 focus:border-primary-500 resize-y"
            ></textarea>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.servicerLabel') }}</label>
            <BaseInput v-model="kfForm.servicer_userid_list" placeholder="zhangsan, lisi" />
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.servicerHint') }}</p>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.expireLabel') }}</label>
            <input
              type="date"
              v-model="kfForm.expire_at"
              class="block w-full h-10 px-3 rounded-lg border border-default bg-surface text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500"
            />
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.expireHint') }}</p>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.creditLimitLabel') }}</label>
            <BaseInput v-model="kfForm.credit_limit" type="number" min="0" :placeholder="$t('saasChannel.channelConfig.kf.creditLimitPlaceholder')" />
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.creditLimitHint') }}</p>
          </div>
          <div class="col-span-4">
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.qrTitleLabel') }}</label>
            <BaseInput v-model="kfForm.qr_title" maxlength="50" :placeholder="$t('saasChannel.channelConfig.kf.qrTitlePlaceholder')" />
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.qrTitleHint') }}</p>
          </div>
          <div class="col-span-4">
            <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.channelConfig.kf.employeeQrLabel') }}</label>
            <div class="flex items-center gap-3">
              <img
                v-if="kfForm.employeeQrPreview"
                :src="kfForm.employeeQrPreview"
                class="w-12 h-12 rounded-lg border border-default object-cover"
              />
              <input
                type="file"
                accept=".png,.jpg,.jpeg"
                @change="handleEmployeeQrUpload"
                class="text-sm text-default file:mr-2 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100 cursor-pointer"
              />
              <BaseButton v-if="kfForm.employeeQrPreview" intent="ghost" size="sm" @click="kfForm.employeeQrPreview = ''; kfForm.employee_qr_base64 = ''">{{ $t('saasChannel.channelConfig.kf.remove') }}</BaseButton>
            </div>
            <p class="mt-0.5 text-xs text-muted">{{ $t('saasChannel.channelConfig.kf.employeeQrHint') }}</p>
          </div>
        </div>

        <p v-if="kfFormError" class="p-3 bg-danger-50 border border-danger-200 rounded-lg text-danger-600 text-sm">{{ kfFormError }}</p>
      </div>

      <template #footer>
        <BaseButton intent="secondary" @click="showKfModal = false">{{ $t('common.button.close') }}</BaseButton>
        <BaseButton :disabled="kfSubmitting" @click="handleKfSubmit">
          {{ kfSubmitting ? $t('common.state.saving') : $t('common.button.save') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- ==================== 查看二维码弹窗 ==================== -->
    <BaseModal v-model="showKfQrModal" :title="$t('saasChannel.channelConfig.qr.title')" size="sm">
      <div class="flex flex-col items-center gap-2">
        <p v-if="kfQrData.qr_title" class="text-sm font-medium text-default">{{ kfQrData.qr_title }}</p>
        <img v-if="kfQrData.qr_data_url" :src="kfQrData.qr_data_url" class="w-48 h-48 rounded-lg border border-default bg-white" />
        <p class="text-xs text-muted break-all text-center">{{ kfQrData.contact_url }}</p>
        <div class="flex gap-2">
          <BaseButton intent="secondary" size="sm" @click="copyUrl(kfQrData.contact_url, 'kfq2')">{{ copied['kfq2'] ? $t('saasChannel.channelConfig.actions.copied') : $t('saasChannel.channelConfig.actions.copyLink') }}</BaseButton>
          <BaseButton size="sm" @click="downloadQr(kfQrData)">{{ $t('saasChannel.channelConfig.actions.downloadQr') }}</BaseButton>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showKfQrModal = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- ==================== 历史文章清单弹窗（WP13-r1，实时只读不落库） ==================== -->
    <BaseModal v-model="mpHistory.open" :title="$t('saasChannel.channelConfig.history.title')" size="lg">
      <div class="space-y-3">
        <p class="text-xs text-muted">
          {{ $t('saasChannel.channelConfig.history.desc') }}
        </p>
        <div v-if="mpHistory.loading && mpHistory.items.length === 0" class="py-8 text-center text-sm text-muted">
          {{ $t('common.state.loading') }}
        </div>
        <div v-else-if="mpHistory.items.length === 0" class="py-8 text-center text-sm text-muted">
          {{ mpHistory.error ? $t('saasChannel.channelConfig.history.loadFailed') : $t('saasChannel.channelConfig.history.empty') }}
        </div>
        <div v-else class="border border-default rounded-lg overflow-x-auto">
          <table class="w-full text-sm">
            <thead>
              <tr class="bg-canvas text-left text-xs text-muted">
                <th class="px-3 py-2 font-medium">{{ $t('saasChannel.channelConfig.history.colTitle') }}</th>
                <th class="px-3 py-2 font-medium whitespace-nowrap">{{ $t('saasChannel.channelConfig.history.colPublishTime') }}</th>
                <th class="px-3 py-2 font-medium whitespace-nowrap">{{ $t('saasChannel.channelConfig.history.colStatus') }}</th>
                <th class="px-3 py-2 font-medium whitespace-nowrap">{{ $t('saasChannel.channelConfig.history.colLink') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="it in mpHistory.items" :key="it.external_id" class="border-t border-default">
                <td class="px-3 py-2 text-default max-w-xs truncate" :title="it.title || ''">{{ it.title || $t('saasChannel.channelConfig.history.noTitle') }}</td>
                <td class="px-3 py-2 text-muted whitespace-nowrap">{{ formatUnixTime(it.create_time || it.update_time) }}</td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <BaseBadge :intent="it.synced ? 'success' : 'neutral'">{{ it.synced ? $t('saasChannel.channelConfig.history.synced') : $t('saasChannel.channelConfig.history.notSynced') }}</BaseBadge>
                </td>
                <td class="px-3 py-2 whitespace-nowrap">
                  <BaseButton v-if="!it.synced" intent="secondary" size="sm" @click="copyHistoryLink(it)">{{ $t('saasChannel.channelConfig.actions.copyLink') }}</BaseButton>
                  <a v-else :href="it.link" target="_blank" rel="noopener" class="text-xs text-primary-600 hover:underline">{{ $t('saasChannel.channelConfig.history.view') }}</a>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="text-xs text-muted">{{ $t('saasChannel.channelConfig.history.loadedSummary', { loaded: mpHistory.items.length, total: mpHistory.totalCount }) }}</p>
        <p v-if="mpHistory.error && mpHistory.items.length > 0" class="text-xs text-danger-600">{{ mpHistory.error }}</p>
      </div>
      <template #footer>
        <div class="flex w-full items-center justify-between">
          <BaseButton
            intent="secondary"
            size="sm"
            :disabled="mpHistory.loading || !mpHistoryHasMore"
            @click="loadMoreHistory"
          >{{ mpHistory.loading ? $t('common.state.loading') : $t('saasChannel.channelConfig.history.loadMore') }}</BaseButton>
          <BaseButton intent="ghost" size="sm" @click="mpHistory.open = false">{{ $t('common.button.close') }}</BaseButton>
        </div>
      </template>
    </BaseModal>

    <!-- ==================== 防滥用策略弹窗（scope_type=channel） ==================== -->
    <BaseModal v-model="showAbusePolicy" :title="$t('saasChannel.channelConfig.abuse.title', { name: abuseChannel?.name || channelTypeLabel(abuseChannel?.channel_type || '') || '' })" size="lg">
      <AbusePolicyEditor
        v-if="showAbusePolicy && abuseChannel"
        scope-type="channel"
        :scope-id="abuseChannel.config_id"
        @saved="toast.success(t('saasChannel.channelConfig.abuse.saved'))"
      />
    </BaseModal>

    <!-- ==================== 微信 RPA 绑定详情弹窗（心跳/告警/出站/草稿） ==================== -->
    <WechatRpaBindingDetail
      v-model="showWrcDetail"
      :config-id="wrcDetailConfigId"
      @changed="loadChannels"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, inject, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import { useI18n } from 'vue-i18n'
import AppHeader from '@/components/AppHeader.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import { listChannels, createChannel, updateChannel, deleteChannel, verifyChannel, getAvailableSubagents, type SubagentOption, rotateWechatMpToken, rotateWebCSecret, listTenantUsers, listKfAccounts, createKfAccount, updateKfAccount, deleteKfAccount, getWechatRpaRecentChats, transitionWechatRpaStatus, rotateWechatRpaToken } from '@/api/saasTenant'
import AbusePolicyEditor from '@/components/saas/AbusePolicyEditor.vue'
import WechatRpaBindingDetail from '@/components/saas/WechatRpaBindingDetail.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t } = useI18n()
const tenantId = computed(() => route.params.tenant_id as string)

const { tenant, admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()

// 统一的登录状态检查
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)

// 统一的用户信息
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

// 从 PortalLayout 注入侧边栏状态
const sidebarCollapsed = inject<{ value: boolean }>('sidebarCollapsed')
const toggleSidebarFn = inject<() => void>('toggleSidebar')

// 侧边栏折叠状态
const localSidebarCollapsed = ref(false)
const isSidebarCollapsed = computed({
  get: () => sidebarCollapsed?.value ?? localSidebarCollapsed.value,
  set: (val: boolean) => {
    if (sidebarCollapsed) {
      sidebarCollapsed.value = val
    } else {
      localSidebarCollapsed.value = val
    }
  }
})

function handleToggleSidebar() {
  if (toggleSidebarFn) {
    toggleSidebarFn()
  } else {
    isSidebarCollapsed.value = !isSidebarCollapsed.value
  }
}

async function handleLogout() {
  await tenantLogout()
  router.push(`/t/${tenantId.value}/login`)
}
const loading = ref(true)
const channels = ref<any[]>([])
const availableSubagents = ref<SubagentOption[]>([])
const showForm = ref(false)
const submitting = ref(false)
const formError = ref('')
const editingId = ref<string | null>(null)
const copied = ref<Record<string, boolean>>({})

// ==================== 微信客服账号管理 ====================

// config_id → 账号列表（来自 GET /api/saas/wecom-kf/accounts）
const kfAccountMap = ref<Record<string, any[]>>({})
const tenantUsers = ref<any[]>([])
const tenantUserMap = ref<Record<string, any>>({})

const showKfModal = ref(false)
const kfSubmitting = ref(false)
const kfFormError = ref('')
// 当前弹窗所属渠道 config_id（创建/编辑后刷新列表用）
const kfOwnerConfigId = ref<string | null>(null)
// 编辑中的 open_kfid；null 表示新增
const kfEditingOpenKfid = ref<string | null>(null)
// 创建成功后回显的二维码数据（仅新增模式）
const createdQrData = ref<any>(null)
// 查看已保存账号的二维码弹窗
const showKfQrModal = ref(false)
const kfQrData = ref<any>({ qr_title: '', name: '', contact_url: '', qr_data_url: '' })

const kfForm = ref({
  name: '',
  tenant_user_id: '',
  subagent_type: '',
  welcome_message: '',
  servicer_userid_list: '',
  expire_at: '',
  credit_limit: '',
  qr_title: '',
  open_kfid: '',
  scene: '',
  contact_url: '',
  avatar_base64: '',
  avatarPreview: '',
  employee_qr_base64: '',
  employeeQrPreview: '',
})

function tenantUserName(userId: string | null | undefined): string {
  if (!userId) return '-'
  const u = tenantUserMap.value[userId]
  if (!u) return t('saasChannel.channelConfig.kf.deletedUser')
  return u.nickname || u.username || u.phone || userId
}

// 客户留资通知规则深链（新开页）：channel=渠道层（全部客服账号）；kf_config=指定客服账号（open_kfid）
function goNotificationRules(scope: 'channel' | 'kf_config', openKfid?: string) {
  const tenantId = route.params.tenant_id as string
  const query: Record<string, string> = { event_type: 'lead.captured' }
  if (scope === 'kf_config') query.kf_config = openKfid || ''
  else query.scope = 'channel'
  const { href } = router.resolve({ path: `/t/${tenantId}/notification-rules`, query })
  window.open(href, '_blank')
}

async function loadTenantUsers() {
  try {
    const res = await listTenantUsers(500)
    tenantUsers.value = res.users || []
    tenantUserMap.value = {}
    for (const u of tenantUsers.value) tenantUserMap.value[u.user_id] = u
  } catch (e) {
    console.error('加载用户列表失败:', e)
  }
}

async function loadKfAccounts() {
  try {
    const res = await listKfAccounts()
    const accounts = res.accounts || []
    // 后端 /accounts 已带 config_id，直接按归属渠道分组
    const map: Record<string, any[]> = {}
    for (const acc of accounts) {
      if (!acc.config_id) continue
      if (!map[acc.config_id]) map[acc.config_id] = []
      map[acc.config_id].push(acc)
    }
    kfAccountMap.value = map
  } catch (e) {
    console.error('加载客服账号失败:', e)
  }
}

// 账号视图（_to_account_view）转存储格式，剔除 config_id / qr_data_url / referral_count 等派生字段，
// 避免这些只读字段写回 config JSON 造成脏数据
// 渠道列表页展示用：该渠道下全部客服账号名称拼接（无账号返回空串，模板显示「未添加」）
function kfAccountNamesJoined(configId: string): string {
  const accounts = kfAccountMap.value[configId] || []
  return accounts.map((a: any) => a.name).filter(Boolean).join('、')
}

function kfViewToStorage(acc: any) {
  const out: any = {
    name: acc.name || '',
    open_kfid: acc.open_kfid,
    subagent_type: acc.subagent_type || '',
    tenant_user_id: acc.tenant_user_id || '',
    scene: acc.scene || '',
    contact_url: acc.contact_url || '',
    expire_at: acc.expire_at || null,
    credit_limit: acc.credit_limit ?? 0,
    qr_title: acc.qr_title || '',
  }
  if (acc.welcome_message) out.welcome_message = acc.welcome_message
  if (acc.servicer_userid_list?.length) out.servicer_userid_list = acc.servicer_userid_list
  if (acc.employee_qr_file_id) out.employee_qr_file_id = acc.employee_qr_file_id
  if (acc.avatar_file_id) out.avatar_file_id = acc.avatar_file_id
  return out
}

// 创建/编辑/删除客服账号后，同步当前编辑渠道表单的 kf_account，
// 保证保存渠道时 payload 携带最新账号（后端亦以数据库为准，双保险）
function syncKfAccountsToForm() {
  if (!editingId.value || !kfOwnerConfigId.value || kfOwnerConfigId.value !== editingId.value) return
  const accounts = (kfAccountMap.value[kfOwnerConfigId.value] || []).map(kfViewToStorage)
  form.value.config.kf_account = accounts
}

function resetKfForm() {
  kfForm.value = {
    name: '',
    tenant_user_id: '',
    subagent_type: '',
    welcome_message: '',
    servicer_userid_list: '',
    expire_at: '',
    credit_limit: '',
    qr_title: '',
    open_kfid: '',
    scene: '',
    contact_url: '',
    avatar_base64: '',
    avatarPreview: '',
    employee_qr_base64: '',
    employeeQrPreview: '',
  }
}

function openKfAccountCreate(ch: any) {
  kfEditingOpenKfid.value = null
  kfOwnerConfigId.value = ch.config_id
  resetKfForm()
  createdQrData.value = null
  kfFormError.value = ''
  showKfModal.value = true
}

function openKfAccountEdit(ch: any, acc: any) {
  kfEditingOpenKfid.value = acc.open_kfid
  kfOwnerConfigId.value = ch.config_id
  kfForm.value = {
    name: acc.name || '',
    tenant_user_id: acc.tenant_user_id || '',
    subagent_type: acc.subagent_type || '',
    welcome_message: acc.welcome_message || '',
    servicer_userid_list: Array.isArray(acc.servicer_userid_list) ? acc.servicer_userid_list.join(', ') : (acc.servicer_userid_list || ''),
    expire_at: acc.expire_at || '',
    credit_limit: acc.credit_limit !== undefined && acc.credit_limit !== null ? String(acc.credit_limit) : '',
    qr_title: acc.qr_title || '',
    open_kfid: acc.open_kfid || '',
    scene: acc.scene || '',
    contact_url: acc.contact_url || '',
    avatar_base64: '',
    avatarPreview: acc.avatar_download_url || '',
    employee_qr_base64: '',
    employeeQrPreview: acc.employee_qr_download_url || '',
  }
  createdQrData.value = null
  kfFormError.value = ''
  showKfModal.value = true
}

function resetKfFormForCreate() {
  kfEditingOpenKfid.value = null
  resetKfForm()
  createdQrData.value = null
  kfFormError.value = ''
}

const MAX_IMAGE_BYTES = 1024 * 1024  // 头像/顾问二维码上传上限 1MB

function handleAvatarUpload(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  if (file.size > MAX_IMAGE_BYTES) {
    kfFormError.value = t('saasChannel.channelConfig.kf.avatarTooLarge')
    target.value = ''
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    const dataUrl = String(reader.result || '')
    kfForm.value.avatarPreview = dataUrl
    // 去掉 data:image/...;base64, 前缀，只保留 base64 串
    const commaIdx = dataUrl.indexOf(',')
    kfForm.value.avatar_base64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl
  }
  reader.onerror = () => { kfFormError.value = t('saasChannel.channelConfig.kf.avatarReadFailed') }
  reader.readAsDataURL(file)
}

function handleEmployeeQrUpload(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  if (file.size > MAX_IMAGE_BYTES) {
    kfFormError.value = t('saasChannel.channelConfig.kf.employeeQrTooLarge')
    target.value = ''
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    const dataUrl = String(reader.result || '')
    kfForm.value.employeeQrPreview = dataUrl
    const commaIdx = dataUrl.indexOf(',')
    kfForm.value.employee_qr_base64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl
  }
  reader.onerror = () => { kfFormError.value = t('saasChannel.channelConfig.kf.employeeQrReadFailed') }
  reader.readAsDataURL(file)
}

// ==================== 官网客服（web_c）：顾问二维码（2026-12-07） ====================

// 本次会话内新上传的 data URL 预览（不进 config，后端只收 base64）
const webcAdvisorQrDataUrl = ref('')

// 预览优先级：新上传 data URL > 存量 file_id 内联预览（/api/files 免认证 inline 端点）
const webcAdvisorQrPreview = computed(() => {
  if (webcAdvisorQrDataUrl.value) return webcAdvisorQrDataUrl.value
  const fid = String(form.value.config.advisor_qr_file_id || '').trim()
  return fid ? `/api/files/${fid}` : ''
})

function handleWebCAdvisorQrUpload(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  if (file.size > MAX_IMAGE_BYTES) {
    alert(t('saasChannel.channelConfig.webc.advisorQrTooLarge'))
    target.value = ''
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    const dataUrl = String(reader.result || '')
    webcAdvisorQrDataUrl.value = dataUrl
    const commaIdx = dataUrl.indexOf(',')
    form.value.config.advisor_qr_base64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl
  }
  reader.onerror = () => { alert(t('saasChannel.channelConfig.webc.advisorQrReadFailed')) }
  reader.readAsDataURL(file)
}

function clearWebCAdvisorQr() {
  webcAdvisorQrDataUrl.value = ''
  form.value.config.advisor_qr_base64 = ''
  form.value.config.advisor_qr_file_id = ''
}

function downloadQr(data: any) {
  if (!data?.qr_data_url) return
  const a = document.createElement('a')
  a.href = data.qr_data_url
  a.download = `${data.qr_title || data.name || 'kf_qr'}.png`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

function viewKfQr(_ch: any, acc: any) {
  kfQrData.value = {
    qr_title: acc.qr_title || '',
    name: acc.name || '',
    contact_url: acc.contact_url || '',
    qr_data_url: acc.qr_data_url || '',
  }
  showKfQrModal.value = true
}

async function handleKfSubmit() {
  if (kfSubmitting.value) return
  const name = (kfForm.value.name || '').trim()
  if (!name) { kfFormError.value = t('saasChannel.channelConfig.kf.nameRequired'); return }
  if (!kfForm.value.tenant_user_id) { kfFormError.value = t('saasChannel.channelConfig.kf.userRequired'); return }

  const payload: Record<string, any> = {
    name,
    tenant_user_id: kfForm.value.tenant_user_id,
    subagent_type: kfForm.value.subagent_type || undefined,
    // 始终传字符串：空串表示清空欢迎语，undefined 会被 JSON 丢弃导致后端视为"未传"不修改
    welcome_message: kfForm.value.welcome_message ?? '',
    expire_at: kfForm.value.expire_at || null,
    credit_limit: kfForm.value.credit_limit === '' ? 0 : Number(kfForm.value.credit_limit) || 0,
    qr_title: kfForm.value.qr_title || undefined,
  }
  if (kfForm.value.avatar_base64) payload.avatar_base64 = kfForm.value.avatar_base64
  if (kfForm.value.employee_qr_base64) payload.employee_qr_base64 = kfForm.value.employee_qr_base64
  // 始终传完整列表（空数组表示清空接待人员），后端与企微接待人员做同步
  payload.servicer_userid_list = kfForm.value.servicer_userid_list
    ? kfForm.value.servicer_userid_list.split(/[,，]/).map((s: string) => s.trim()).filter(Boolean)
    : []

  kfSubmitting.value = true
  kfFormError.value = ''
  try {
    if (kfEditingOpenKfid.value) {
      // 换绑确认：历史 first-touch 归因不变，仅影响后续新扫码
      const ownerAccounts = kfAccountMap.value[kfOwnerConfigId.value || ''] || []
      const original = ownerAccounts.find((a: any) => a.open_kfid === kfEditingOpenKfid.value)
      if (original && original.tenant_user_id !== payload.tenant_user_id) {
        if (!confirm(t('saasChannel.channelConfig.kf.rebindConfirm'))) {
          kfSubmitting.value = false
          return
        }
      }
      await updateKfAccount(kfEditingOpenKfid.value, payload)
      toast.success(t('saasChannel.channelConfig.kf.updated'))
      showKfModal.value = false
    } else {
      // 传当前编辑渠道 config_id，确保账号写入该渠道（同租户多条 wecom_kf 配置时归属正确）
      const res = await createKfAccount({ ...payload, config_id: kfOwnerConfigId.value })
      createdQrData.value = {
        open_kfid: res.open_kfid,
        name: res.name || '',
        qr_title: res.qr_title || '',
        contact_url: res.contact_url,
        qr_data_url: res.qr_data_url,
      }
      // 切换为编辑模式：弹框保持打开时再次点"保存"应更新该账号，而不是又创建一个
      kfEditingOpenKfid.value = res.open_kfid
      kfForm.value.open_kfid = res.open_kfid
      kfForm.value.scene = res.scene || ''
      kfForm.value.contact_url = res.contact_url || ''
      toast.success(t('saasChannel.channelConfig.kf.created'))
    }
    await loadKfAccounts()
    syncKfAccountsToForm()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.actions.operationFailed'))
  } finally {
    kfSubmitting.value = false
  }
}

const deletingKfAccount = ref(false)
async function handleDeleteKfAccount(_ch: any, acc: any) {
  if (deletingKfAccount.value) return
  if (!confirm(t('saasChannel.channelConfig.kf.deleteConfirm', { name: acc.name }))) return
  deletingKfAccount.value = true
  try {
    await deleteKfAccount(acc.open_kfid)
    toast.success(t('saasChannel.channelConfig.actions.deleted'))
    await loadKfAccounts()
    syncKfAccountsToForm()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.actions.deleteFailed'))
  } finally {
    deletingKfAccount.value = false
  }
}

const form = ref<{ channel_type: string; name: string; config: Record<string, any>; subagent_type: string }>({
  channel_type: 'wecom',
  name: '',
  config: {},
  subagent_type: ''
})

// ==================== 微信客服处理等待提示（渠道级配置） ====================
// 2026-09-01 watchdog 删除后：enabled 即"智能中间反馈"开关；delay_seconds 已无
// 运行时含义（后端仅识别 <=0 为显式关闭），不再读取/写入；message 仅作降级兜底。
const wi = reactive({ enabled: false, message: '' })

function resetWaitingIndicator() {
  wi.enabled = false
  wi.message = ''
}

function loadWaitingIndicator(cfg: Record<string, any> | undefined) {
  const w = cfg || {}
  wi.enabled = w.enabled === true
  wi.message = String(w.message || '').trim() || ''
}

const formInitialSnapshot = ref<Record<string, any>>({})

function closeModal() {
  stopMpPolling()
  showForm.value = false
  formInitialSnapshot.value = {}
}

// ==================== 渠道类型定义 ====================

// 新增渠道可选类型。企微应用通知（wecom_app_notify）已合并进「企业微信」的
// 通知用途选择（2026-11-15），不再开放新增；存量行保留展示与编辑（编辑弹窗提示迁移）。
const channelTypes = [
  { value: 'wecom', labelKey: 'saasChannel.channelConfig.channelTypes.wecom', icon: '' },
  { value: 'wecom_kf', labelKey: 'saasChannel.channelConfig.channelTypes.wecomKf', icon: '' },
  { value: 'wechat_mp', labelKey: 'saasChannel.channelConfig.channelTypes.wechatMpShort', icon: '' },
  { value: 'dingtalk', labelKey: 'saasChannel.channelConfig.channelTypes.dingtalk', icon: '' },
  { value: 'feishu', labelKey: 'saasChannel.channelConfig.channelTypes.feishu', icon: '' },
  { value: 'web_c', labelKey: 'saasChannel.channelConfig.channelTypes.webC', icon: '' },
  { value: 'wechat_rpa', labelKey: 'saasChannel.channelConfig.channelTypes.wechatRpa', icon: '' },
]

// 渠道类型显示名：常量存 i18n key，渲染时经 t() 解析（保持对语言切换响应）
function channelTypeLabel(type: string) {
  const map: Record<string, string> = {
    wecom: 'saasChannel.channelConfig.channelTypes.wecom',
    wecom_kf: 'saasChannel.channelConfig.channelTypes.wecomKf',
    wechat_mp: 'saasChannel.channelConfig.channelTypes.wechatMpFull',
    wecom_app_notify: 'saasChannel.channelConfig.channelTypes.wecomAppNotify',
    dingtalk: 'saasChannel.channelConfig.channelTypes.dingtalk',
    feishu: 'saasChannel.channelConfig.channelTypes.feishu',
    web_c: 'saasChannel.channelConfig.channelTypes.webC',
    wechat_rpa: 'saasChannel.channelConfig.channelTypes.wechatRpa',
  }
  return map[type] ? t(map[type]) : type
}

// ==================== 字段定义（含获取位置说明） ====================

// 字段定义中的中文文案一律存 i18n key（labelKey/placeholderKey/hintKey/locationKey），
// 由 channelFields computed 在渲染期解析，保持对语言切换的响应；无中文的 label/placeholder
// （如 'App Key'、'ww...'）保留原样直接展示。
type ChannelFieldDef = { key: string; label?: string; labelKey?: string; placeholder?: string; placeholderKey?: string; hintKey?: string; location?: string; locationKey?: string; type?: 'text' | 'file' | 'password' }
type ResolvedChannelField = { key: string; label: string; placeholder: string; hint?: string; location: string; type?: 'text' | 'file' | 'password' }
const channelFieldMap: Record<string, ChannelFieldDef[]> = {
  wecom: [
    { key: 'corp_id', labelKey: 'saasChannel.channelConfig.fields.labels.corpId', placeholder: 'ww...', hintKey: 'saasChannel.channelConfig.fields.hints.corpIdPrefix', locationKey: 'saasChannel.channelConfig.fields.locations.myEnterprise' },
    { key: 'agent_id', labelKey: 'saasChannel.channelConfig.fields.labels.agentId', placeholder: '1000002', locationKey: 'saasChannel.channelConfig.fields.locations.appDetail' },
    { key: 'secret', labelKey: 'saasChannel.channelConfig.fields.labels.appSecret', placeholder: '', hintKey: 'saasChannel.channelConfig.fields.hints.secretView', locationKey: 'saasChannel.channelConfig.fields.locations.appDetail' },
    { key: 'token', labelKey: 'saasChannel.channelConfig.fields.labels.callbackToken', placeholder: '', hintKey: 'saasChannel.channelConfig.fields.hints.tokenSelfSet', locationKey: 'saasChannel.channelConfig.fields.locations.receiveMsgApi' },
    { key: 'encoding_aes_key', label: 'EncodingAESKey', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.chars43', hintKey: 'saasChannel.channelConfig.fields.hints.aesRandom', locationKey: 'saasChannel.channelConfig.fields.locations.receiveMsgApi' },
  ],
  wecom_kf: [
    { key: 'corp_id', labelKey: 'saasChannel.channelConfig.fields.labels.corpId', placeholder: 'ww...', hintKey: 'saasChannel.channelConfig.fields.hints.corpIdPrefix', locationKey: 'saasChannel.channelConfig.fields.locations.myEnterprise' },
    { key: 'secret', labelKey: 'saasChannel.channelConfig.fields.labels.appSecret', placeholder: '', hintKey: 'saasChannel.channelConfig.fields.hints.kfSecretNote', locationKey: 'saasChannel.channelConfig.fields.locations.kfAppDetail' },
    { key: 'token', labelKey: 'saasChannel.channelConfig.fields.labels.callbackToken', placeholder: '', hintKey: 'saasChannel.channelConfig.fields.hints.tokenSelfSet', locationKey: 'saasChannel.channelConfig.fields.locations.kfApiCallback' },
    { key: 'encoding_aes_key', label: 'EncodingAESKey', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.chars43', hintKey: 'saasChannel.channelConfig.fields.hints.aesRandom', locationKey: 'saasChannel.channelConfig.fields.locations.kfApiCallback' },
  ],
  dingtalk: [
    { key: 'app_key', label: 'App Key', placeholder: '', locationKey: 'saasChannel.channelConfig.fields.locations.dingtalkBaseInfo' },
    { key: 'app_secret', label: 'App Secret', placeholder: '', locationKey: 'saasChannel.channelConfig.fields.locations.dingtalkBaseInfo' },
    // 钉钉回调签名只用 AppSecret 做 HmacSHA256(timestamp, AppSecret)，无消息体加密，
    // 不需要 Token / EncodingAESKey（与企微/飞书不同）。后端 adapter 也忽略这两个字段。
  ],
  // 微信公众号内容入知识库（WP4）：回调 token 服务端生成不收表单项；
  // encoding_aes_key / secret 为敏感字段（加密入库 + 掩码回显）；
  // appid / original_id 可选（明文模式回调链路不需要，安全模式才需 appid）
  wechat_mp: [
    { key: 'appid', labelKey: 'saasChannel.channelConfig.fields.labels.mpAppId', placeholder: 'wx...', hintKey: 'saasChannel.channelConfig.fields.hints.mpAppIdNote', locationKey: 'saasChannel.channelConfig.fields.locations.mpAccountInfo' },
    { key: 'original_id', labelKey: 'saasChannel.channelConfig.fields.labels.mpOriginalId', placeholder: 'gh_...', hintKey: 'saasChannel.channelConfig.fields.hints.mpOriginalIdNote', locationKey: 'saasChannel.channelConfig.fields.locations.mpAccountInfo' },
    { key: 'encoding_aes_key', labelKey: 'saasChannel.channelConfig.fields.labels.mpAesKey', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.chars43', hintKey: 'saasChannel.channelConfig.fields.hints.mpAesKeyNote', locationKey: 'saasChannel.channelConfig.fields.locations.mpServerConfig' },
    { key: 'secret', labelKey: 'saasChannel.channelConfig.fields.labels.appSecretApiChannel', placeholder: '', hintKey: 'saasChannel.channelConfig.fields.hints.appSecretNote', locationKey: 'saasChannel.channelConfig.fields.locations.mpBasicConfig' },
    { key: 'sync_interval_hours', labelKey: 'saasChannel.channelConfig.fields.labels.syncIntervalHours', placeholder: '6', hintKey: 'saasChannel.channelConfig.fields.hints.syncIntervalNote', location: '' },
  ],
  feishu: [
    { key: 'app_id', label: 'App ID', placeholder: 'cli_...', locationKey: 'saasChannel.channelConfig.fields.locations.feishuCred' },
    { key: 'app_secret', label: 'App Secret', placeholder: '', locationKey: 'saasChannel.channelConfig.fields.locations.feishuCred' },
    { key: 'verification_token', label: 'Verification Token', placeholder: '', locationKey: 'saasChannel.channelConfig.fields.locations.feishuEvents' },
    { key: 'encrypt_key', label: 'Encrypt Key', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.chars32', locationKey: 'saasChannel.channelConfig.fields.locations.feishuEvents' },
  ],
  // 企业微信应用通知（长任务企微应用消息）：纯外发通知渠道，无回调地址；
  // secret 加密落库 + 掩码回显（编辑时留空/保持掩码即保留原值）
  wecom_app_notify: [
    { key: 'corp_id', labelKey: 'saasChannel.channelConfig.fields.labels.corpId', placeholder: 'ww...', hintKey: 'saasChannel.channelConfig.fields.hints.corpIdPrefix', locationKey: 'saasChannel.channelConfig.fields.locations.myEnterprise' },
    { key: 'agentid', labelKey: 'saasChannel.channelConfig.fields.labels.agentId', placeholder: '1000002', locationKey: 'saasChannel.channelConfig.fields.locations.notifyAppDetail' },
    { key: 'secret', labelKey: 'saasChannel.channelConfig.fields.labels.appSecret', type: 'password', placeholder: '', hintKey: 'saasChannel.channelConfig.fields.hints.secretEncryptedNote', locationKey: 'saasChannel.channelConfig.fields.locations.notifyAppDetail' },
  ],
  // 官网客服（web_c）：无第三方凭证；greeting 开场文案；身份模式/签名密钥/
  // 集成代码在下方 web_c 专属面板维护（channel_secret 由服务端自动生成）
  web_c: [
    { key: 'greeting', labelKey: 'saasChannel.channelConfig.fields.labels.greeting', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.webCGreeting', hintKey: 'saasChannel.channelConfig.fields.hints.greetingNote', location: '' },
    { key: 'title', labelKey: 'saasChannel.channelConfig.fields.labels.pageTitle', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.webCTitle', hintKey: 'saasChannel.channelConfig.fields.hints.webCTitleNote', location: '' },
    { key: 'subtitle', labelKey: 'saasChannel.channelConfig.fields.labels.subtitle', placeholderKey: 'saasChannel.channelConfig.fields.placeholders.webCSubtitle', hintKey: 'saasChannel.channelConfig.fields.hints.webCSubtitleNote', location: '' },
  ],
  // wechat_rpa（微信 RPA 绑定）：selkies 端点与账号昵称为可编辑字段；
  // trigger_mode 与 monitored_targets 走专属区块（见模板 wechatRpa 区块）
  wechat_rpa: [
    { key: 'selkies_endpoint', labelKey: 'saasChannel.channelConfig.wechatRpa.fields.selkiesEndpoint', placeholder: 'http://192.168.200.72:3101', hintKey: 'saasChannel.channelConfig.wechatRpa.fields.selkiesEndpointHint', location: '' },
    { key: 'account_name', labelKey: 'saasChannel.channelConfig.wechatRpa.fields.accountName', placeholder: '', hintKey: 'saasChannel.channelConfig.wechatRpa.fields.accountNameHint', location: '' },
  ],
}

// ==================== 应用「通知用途」（企微渠道合并 2026-11-15、飞书通知接入 2026-11-15） ====================
// agent_only 仅智能体接入（缺省，存量行为不变）；both 智能体接入+通知（通知
// 借用此应用凭据发送）；notify_only 仅通知（不接对话，纯服务端 API 无回调，
// 表单只填发消息凭据——企微 corp_id/agent_id/secret 三项、飞书 app_id/app_secret 两项）
const NOTIFY_USAGES = [
  { value: 'agent_only', labelKey: 'saasChannel.channelConfig.notifyUsages.agentOnly.label', descKey: 'saasChannel.channelConfig.notifyUsages.agentOnly.desc' },
  { value: 'both', labelKey: 'saasChannel.channelConfig.notifyUsages.both.label', descKey: 'saasChannel.channelConfig.notifyUsages.both.desc' },
  { value: 'notify_only', labelKey: 'saasChannel.channelConfig.notifyUsages.notifyOnly.label', descKey: 'saasChannel.channelConfig.notifyUsages.notifyOnly.desc' },
]

const supportsNotifyUsage = computed(() =>
  form.value.channel_type === 'wecom' || form.value.channel_type === 'feishu' || form.value.channel_type === 'dingtalk')

const notifyUsage = computed({
  get: () => form.value.config.notify_usage || 'agent_only',
  set: (v: string) => { form.value.config.notify_usage = v }
})

const isNotifyOnly = computed(() =>
  supportsNotifyUsage.value && notifyUsage.value === 'notify_only')

// ==================== 媒体识别开关（2026-11-19） ====================
// 语音 ASR（默认开）/ 图片识别（默认关）；识别消耗租户积分，租户可按渠道关闭。
// 与后端 channel_factory.MEDIA_SWITCH_CHANNEL_TYPES 口径一致
const MEDIA_SWITCH_CHANNEL_TYPES = ['wecom', 'wecom_kf', 'dingtalk', 'feishu']

const supportsMediaSwitches = computed(() =>
  MEDIA_SWITCH_CHANNEL_TYPES.includes(form.value.channel_type) && !isNotifyOnly.value)

// checkbox 绑定需显式初值：存量配置不含键时按缺省回填（须在快照捕获前调用，避免误报脏状态）
function applyMediaSwitchDefaults() {
  if (supportsMediaSwitches.value) {
    if (form.value.config.asr_enabled === undefined) form.value.config.asr_enabled = true
    if (form.value.config.image_recognition_enabled === undefined) form.value.config.image_recognition_enabled = false
  }
  // web_c 留资归属员工（2026-11-20）：存量配置不含键时补空串初值（空串=未配置）
  if (form.value.channel_type === 'web_c' && form.value.config.lead_assignee_user_id === undefined) {
    form.value.config.lead_assignee_user_id = ''
  }
  // web_c 页面标题（2026-11-25）：存量配置不含键时补空串初值（空串=系统默认标题）
  if (form.value.channel_type === 'web_c' && form.value.config.title === undefined) {
    form.value.config.title = ''
  }
  // web_c 副标题/Logo（2026-11-26）：存量配置不含键时补空串初值（空串=系统默认）
  if (form.value.channel_type === 'web_c' && form.value.config.subtitle === undefined) {
    form.value.config.subtitle = ''
  }
  if (form.value.channel_type === 'web_c' && form.value.config.logo === undefined) {
    form.value.config.logo = ''
  }
  // web_c 顾问二维码（2026-12-07）：存量配置不含键时补空串初值（空串=未配置）
  if (form.value.channel_type === 'web_c' && form.value.config.advisor_qr_file_id === undefined) {
    form.value.config.advisor_qr_file_id = ''
  }
  // 编辑已配置二维码的渠道时清掉上次会话的本地新上传预览（避免残留误导）
  webcAdvisorQrDataUrl.value = ''
}

// 钉钉「仅通知」用途补填字段：工作通知发送需应用 AgentId（2026-11-16 钉钉通知接入；
// agent_only/both 保持原两项表单不变——存量行为零变更）
const DINGTALK_NOTIFY_ONLY_AGENT_FIELD: ChannelFieldDef =
  { key: 'agent_id', labelKey: 'saasChannel.channelConfig.fields.labels.agentId', placeholder: '', locationKey: 'saasChannel.channelConfig.fields.locations.dingtalkAppInfo' }

// 渲染期解析 i18n key（label/placeholder/hint/location），无 key 的字段保留原值
function resolveChannelFields(fields: ChannelFieldDef[]): ResolvedChannelField[] {
  return fields.map((f: ChannelFieldDef) => ({
    key: f.key,
    label: f.labelKey ? t(f.labelKey) : (f.label || ''),
    placeholder: f.placeholderKey ? t(f.placeholderKey) : (f.placeholder || ''),
    hint: f.hintKey ? t(f.hintKey) : undefined,
    location: f.locationKey ? t(f.locationKey) : (f.location || ''),
    type: f.type,
  }))
}

const channelFields = computed(() => {
  const fields = channelFieldMap[form.value.channel_type] || []
  if (isNotifyOnly.value && form.value.channel_type === 'wecom') {
    // 企微仅通知用途：无回调链路，回调 Token / EncodingAESKey 免填（保存时不提交，
    // 库内旧值由后端保留）
    return resolveChannelFields(fields.filter(f => f.key !== 'token' && f.key !== 'encoding_aes_key'))
  }
  if (isNotifyOnly.value && form.value.channel_type === 'feishu') {
    // 飞书仅通知用途：纯服务端 API 发消息，Verification Token / Encrypt Key 免填
    //（encrypt_key 本就可选），保存时不提交，库内旧值由后端保留
    return resolveChannelFields(fields.filter(f => f.key !== 'verification_token' && f.key !== 'encrypt_key'))
  }
  if (isNotifyOnly.value && form.value.channel_type === 'dingtalk') {
    // 钉钉仅通知用途：app_key/app_secret 两项基础上补填 agent_id（工作通知必填，
    // 保存时随用途写入）；钉钉本无回调 Token / EncodingAESKey 表单项
    return resolveChannelFields([...fields, DINGTALK_NOTIFY_ONLY_AGENT_FIELD])
  }
  return resolveChannelFields(fields)
})

// 切换渠道类型：wechat_mp 的 enabled 默认 true（checkbox 绑定需要显式初值）
function selectChannelType(type: string) {
  form.value.channel_type = type
  if (type === 'wechat_mp' && form.value.config.enabled === undefined) {
    form.value.config.enabled = true
  }
  // web_c：身份模式缺省 anon（both 组合模式已下线）；channel_secret 由服务端生成不进表单
  if (type === 'web_c') {
    if (!form.value.config.identity_mode || form.value.config.identity_mode === 'both') form.value.config.identity_mode = 'anon'
    if (form.value.config.channel_secret === undefined) form.value.config.channel_secret = ''
    if (form.value.config.enabled === undefined) form.value.config.enabled = true
    // 附件上传开关：checkbox 绑定需显式初值（默认关，纯文字聊天）
    if (form.value.config.allow_attachment === undefined) form.value.config.allow_attachment = false
    // 历史会话入口开关：checkbox 绑定需显式初值（默认关）
    if (form.value.config.show_history === undefined) form.value.config.show_history = false
    // 页面标题：缺省空串（空串=系统默认标题）
    if (form.value.config.title === undefined) form.value.config.title = ''
    // 副标题：缺省空串（空串=默认「智能助手」）；Logo：空串=系统默认图标
    if (form.value.config.subtitle === undefined) form.value.config.subtitle = ''
    if (form.value.config.logo === undefined) form.value.config.logo = ''
  }
  // WP13：切到公众号类型时加载清单源绑定状态（v1 每租户仅一个扫码绑定，
  // 新建弹窗同样展示既有绑定）
  if (type === 'wechat_mp') {
    loadMpListSession()
  }
  // wechat_rpa：切入时重置协议勾选/token/监控对象（新建弹窗内来回切换防残留）
  if (type === 'wechat_rpa') {
    resetWrcState()
    if (!form.value.config.trigger_mode) form.value.config.trigger_mode = 'mention_or_business'
  }
}

// web_c 历史会话入口仅签名链接模式可用：anon/uid 模式强制 false（含装载存量
// anon+true 配置的场景；与服务端 bootstrap 强制 False 同口径）
watch(
  () => [form.value.channel_type, form.value.config.identity_mode, form.value.config.show_history] as const,
  ([type, mode, sh]) => {
    if (type === 'web_c' && mode !== 'ext' && sh) {
      form.value.config.show_history = false
    }
  }
)

// ==================== 配置指引（简短版，弹窗内） ====================

// notifyOnlySteps：「仅通知」用途不接对话、无回调链路，指引只保留取发消息凭据与发送前提，
// 不再引导配置回调地址（否则会让人误以为仅通知也要填回调）
// 指引文案存 i18n key（titleKey/stepKeys/notifyOnlyStepKeys），由 currentGuide computed 渲染期解析
const quickGuideMap: Record<string, { titleKey: string; stepKeys: string[]; notifyOnlyStepKeys?: string[]; docUrl: string }> = {
  wecom: {
    titleKey: 'saasChannel.channelConfig.guides.wecom.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.wecom.step1',
      'saasChannel.channelConfig.guides.wecom.step2',
      'saasChannel.channelConfig.guides.wecom.step3',
      'saasChannel.channelConfig.guides.wecom.step4',
      'saasChannel.channelConfig.guides.wecom.step5',
    ],
    notifyOnlyStepKeys: [
      'saasChannel.channelConfig.guides.wecom.step1',
      'saasChannel.channelConfig.guides.wecom.step2',
      'saasChannel.channelConfig.guides.wecom.notifyStep3',
    ],
    docUrl: 'https://work.weixin.qq.com/wework_admin/frame',
  },
  wecom_kf: {
    titleKey: 'saasChannel.channelConfig.guides.wecomKf.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.wecomKf.step1',
      'saasChannel.channelConfig.guides.wecomKf.step2',
      'saasChannel.channelConfig.guides.wecomKf.step3',
      'saasChannel.channelConfig.guides.wecomKf.step4',
      'saasChannel.channelConfig.guides.wecomKf.step5',
      'saasChannel.channelConfig.guides.wecomKf.step6',
    ],
    docUrl: 'https://work.weixin.qq.com/wework_admin/frame',
  },
  dingtalk: {
    titleKey: 'saasChannel.channelConfig.guides.dingtalk.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.dingtalk.step1',
      'saasChannel.channelConfig.guides.dingtalk.step2',
      'saasChannel.channelConfig.guides.dingtalk.step3',
      'saasChannel.channelConfig.guides.dingtalk.step4',
      'saasChannel.channelConfig.guides.dingtalk.step5',
      'saasChannel.channelConfig.guides.dingtalk.step6',
    ],
    notifyOnlyStepKeys: [
      'saasChannel.channelConfig.guides.dingtalk.step1',
      'saasChannel.channelConfig.guides.dingtalk.notifyStep2',
      'saasChannel.channelConfig.guides.dingtalk.notifyStep3',
      'saasChannel.channelConfig.guides.dingtalk.notifyStep4',
    ],
    docUrl: 'https://open.dingtalk.com/',
  },
  wechat_mp: {
    titleKey: 'saasChannel.channelConfig.guides.wechatMp.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.wechatMp.step1',
      'saasChannel.channelConfig.guides.wechatMp.step2',
      'saasChannel.channelConfig.guides.wechatMp.step3',
      'saasChannel.channelConfig.guides.wechatMp.step4',
      'saasChannel.channelConfig.guides.wechatMp.step5',
      'saasChannel.channelConfig.guides.wechatMp.step6',
    ],
    docUrl: 'https://mp.weixin.qq.com/',
  },
  feishu: {
    titleKey: 'saasChannel.channelConfig.guides.feishu.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.feishu.step1',
      'saasChannel.channelConfig.guides.feishu.step2',
      'saasChannel.channelConfig.guides.feishu.step3',
      'saasChannel.channelConfig.guides.feishu.step4',
      'saasChannel.channelConfig.guides.feishu.step5',
      'saasChannel.channelConfig.guides.feishu.step6',
    ],
    notifyOnlyStepKeys: [
      'saasChannel.channelConfig.guides.feishu.step1',
      'saasChannel.channelConfig.guides.feishu.notifyStep2',
      'saasChannel.channelConfig.guides.feishu.notifyStep3',
      'saasChannel.channelConfig.guides.feishu.notifyStep4',
    ],
    docUrl: 'https://open.feishu.cn/',
  },
  wecom_app_notify: {
    titleKey: 'saasChannel.channelConfig.guides.wecomAppNotify.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.wecomAppNotify.step1',
      'saasChannel.channelConfig.guides.wecomAppNotify.step2',
      'saasChannel.channelConfig.guides.wecomAppNotify.step3',
      'saasChannel.channelConfig.guides.wecomAppNotify.step4',
    ],
    docUrl: 'https://work.weixin.qq.com/wework_admin/frame',
  },
  web_c: {
    titleKey: 'saasChannel.channelConfig.guides.webC.title',
    stepKeys: [
      'saasChannel.channelConfig.guides.webC.step1',
      'saasChannel.channelConfig.guides.webC.step2',
      'saasChannel.channelConfig.guides.webC.step3',
      'saasChannel.channelConfig.guides.webC.step4',
    ],
    docUrl: '',
  },
}

// 「仅通知」用途换用不含回调配置步骤的指引（isNotifyOnly 仅对 wecom/feishu/dingtalk 成立，
// 三者均已定义 notifyOnlyStepKeys）
const currentGuide = computed(() => {
  const guide = quickGuideMap[form.value.channel_type]
  if (!guide) return { title: '', steps: [] as string[], docUrl: '' }
  const stepKeys = (isNotifyOnly.value && guide.notifyOnlyStepKeys ? guide.notifyOnlyStepKeys : guide.stepKeys) as string[]
  return { title: t(guide.titleKey), steps: stepKeys.map(k => t(k)), docUrl: guide.docUrl }
})

// ==================== 回调地址 ====================

function getCallbackUrl(channelType: string, configId?: string): string {
  const base = window.location.origin
  // 公众号内容回调走独立产品端点 /api/wechat-mp/callback/{config_id}（不在租户回调命名空间下）
  if (channelType === 'wechat_mp') {
    return configId
      ? `${base}/api/wechat-mp/callback/${configId}`
      : `${base}/api/wechat-mp/callback/{config_id}`
  }
  if (tenant.value) {
    if (configId) {
      return `${base}/t/${tenant.value.tenant_id}/${channelType}/callback/${configId}`
    }
    return `${base}/t/${tenant.value.tenant_id}/${channelType}/callback/{config_id}`
  }
  return `${base}/${channelType}/callback`
}

const subagentNameMap = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  for (const sa of availableSubagents.value) {
    map[sa.agent_id] = sa.name
  }
  return map
})

function subagentTypeLabel(type: string): string {
  // 优先用后端返回的中文名，未命中的兜底显示目录名
  return subagentNameMap.value[type] || type
}

function copyUrl(url: string, id?: string) {
  navigator.clipboard.writeText(url).then(() => {
    if (id) {
      copied.value[id] = true
      setTimeout(() => { copied.value[id] = false }, 2000)
    }
  })
}

// ==================== 公众号内容（wechat_mp）回调 Token ====================
// 创建/轮换后的一次性明文 token（仅本次展示，刷新后只能看到掩码）
const mpTokenPlaintext = ref('')
const rotatingToken = ref(false)

// WP11：自定义回调 Token（可选，留空=服务端自动生成）；前端先行校验口径与后端一致
const mpCustomToken = ref('')
const mpCustomTokenError = ref('')
const MP_TOKEN_PATTERN = /^[A-Za-z0-9]{3,32}$/

// 清单源服务端拥有字段（与后端 _WECHAT_MP_SERVER_OWNED_LIST_FIELDS 对齐）：
// 保存时从 payload 剔除，防弹窗打开时的旧快照把刚扫码绑定的会话状态覆盖回旧值
const MP_SERVER_OWNED_LIST_KEYS = [
  'list_sync_status',
  'list_session_at',
  'list_session_expire_at',
  'list_last_sync_at',
  'list_account_nickname',
  'list_sync_mode',
  'list_backfill_done'
]

// 保存成功后展示「公众平台服务器配置」一站式面板（三件套 + 逐步指引）
const mpSetupVisible = ref(false)
// 最近一次保存/轮换的 Token 是否来自用户自定义（面板提示文案区分）
const mpTokenFromCustom = ref(false)

// 未保存/掩码态的 Token 占位文案：已输入自定义 Token 时提示「将使用自定义 Token」
const mpTokenPlaceholder = computed(() => {
  if (mpCustomToken.value.trim()) return t('saasChannel.channelConfig.mp.willUseCustomToken')
  return editingId.value ? (form.value.config.callback_token || '***') : t('saasChannel.channelConfig.mp.autoGenerateAfterSave')
})

// 明文一次性提示：自定义时强调与输入值一致，可直接从自己填的值复制
const mpTokenPlaintextHint = computed(() => {
  return mpTokenFromCustom.value
    ? t('saasChannel.channelConfig.mp.tokenCustomHint')
    : t('saasChannel.channelConfig.mp.tokenMaskWarning')
})

// 面板用：用户刚输入且非掩码的 EncodingAESKey 明文（编辑态回显为 *** 时视为不可见）
const mpAesKeyPlaintext = computed(() => {
  const v = form.value.config.encoding_aes_key
  return typeof v === 'string' && v && !v.startsWith('***') ? v : ''
})

function resetMpTokenState() {
  mpTokenPlaintext.value = ''
  mpCustomToken.value = ''
  mpCustomTokenError.value = ''
  mpSetupVisible.value = false
  mpTokenFromCustom.value = false
}

async function handleRotateMpToken() {
  if (rotatingToken.value) return
  if (!editingId.value) return
  if (!confirm(t('saasChannel.channelConfig.mp.rotateConfirm'))) return
  rotatingToken.value = true
  try {
    const res = await rotateWechatMpToken(editingId.value)
    if (res.success && res.callback_token_plaintext) {
      mpTokenPlaintext.value = res.callback_token_plaintext
      mpTokenFromCustom.value = false
      mpSetupVisible.value = true
      toast.success(t('saasChannel.channelConfig.mp.tokenRotated'))
      await loadChannels()
    } else {
      toast.error(res.message || t('saasChannel.channelConfig.mp.tokenResetFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.mp.tokenResetFailed'))
  } finally {
    rotatingToken.value = false
  }
}

function copyMpToken() {
  if (!mpTokenPlaintext.value) return
  navigator.clipboard.writeText(mpTokenPlaintext.value).then(() => toast.success(t('saasChannel.channelConfig.mp.tokenCopied')))
}

// ==================== 公众号清单源：扫码绑定（WP13） ====================

import {
  getListSession,
  startListScan,
  getListScanStatus,
  unbindListSession,
  switchListSyncMode,
  getListHistory,
  type ListSessionStatus,
  type ListSyncMode,
  type ListScanStatusResponse,
  type ListHistoryItem
} from '@/api/wechatMp'

const mpList = ref<ListSessionStatus>({ success: true, bound: false })
const mpAdvancedOpen = ref(false)
const mpBusy = ref(false)
const mpModeSwitching = ref(false)
// 同步模式 select 回弹键：取消/切换失败时 bump，强制重建元素以复位用户改动的原生值
const mpModeSelectKey = ref(0)
const mpScan = ref({
  active: false,
  scanId: '',
  qrDataUrl: '',
  hint: '',
  error: ''
})
let mpPollTimer: ReturnType<typeof setTimeout> | null = null

// 清单源状态显示名：常量存 i18n key，渲染时经 t() 解析
const MP_LIST_STATUS_LABELS: Record<string, string> = {
  active: 'saasChannel.channelConfig.mp.status.active',
  expiring: 'saasChannel.channelConfig.mp.status.expiring',
  expired: 'saasChannel.channelConfig.mp.status.expired',
  account_error: 'saasChannel.channelConfig.mp.status.accountError'
}

const mpListStatusLabel = computed(() => {
  const key = MP_LIST_STATUS_LABELS[mpList.value.status || '']
  return key ? t(key) : t('saasChannel.channelConfig.mp.statusUnknown')
})

const mpListStatusIntent = computed<'success' | 'warning' | 'danger' | 'neutral'>(() => {
  switch (mpList.value.status) {
    case 'active': return 'success'
    case 'expiring': return 'warning'
    case 'expired':
    case 'account_error': return 'danger'
    default: return 'neutral'
  }
})

function formatDateTime(value: string | null | undefined): string {
  if (!value) return ''
  return value.replace('T', ' ').slice(0, 19)
}

/** unix 秒 → 本地时间文本（历史清单发布时间展示用）。 */
function formatUnixTime(ts: number | null | undefined): string {
  if (!ts) return '-'
  const d = new Date(ts * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

// ==================== 首次同步篇数（WP13-r1） ====================

const MP_MAX_ARTICLES_DEFAULT = 100

// 绑定后可改；BaseInput 值为 string，保存时经 clampMpMaxArticles 规整
const mpMaxArticles = ref<string>(String(MP_MAX_ARTICLES_DEFAULT))

function clampMpMaxArticles(v: unknown): number {
  const n = Math.floor(Number(v))
  if (!Number.isFinite(n)) return MP_MAX_ARTICLES_DEFAULT
  return Math.min(500, Math.max(1, n))
}

// 渠道列表卡片：清单源状态展示（masked config 明文字段）
function listStatusLabel(status: string | undefined): string {
  const key = MP_LIST_STATUS_LABELS[status || 'active']
  return key ? t(key) : t('saasChannel.channelConfig.mp.statusUnknown')
}

function listStatusClass(status: string | undefined): string {
  switch (status) {
    case 'expiring': return 'text-warning-700'
    case 'expired':
    case 'account_error': return 'text-danger-600'
    default: return 'text-success-700'
  }
}

/** 加载绑定状态（打开 wechat_mp 弹窗/切换渠道类型时）。 */
async function loadMpListSession() {
  try {
    const res = await getListSession()
    mpList.value = res
    // 首次同步篇数回显：优先本配置已保存值，其次状态接口回显，缺省 100
    const saved = (form.value.config as Record<string, any> | undefined)?.list_sync_max_articles
    mpMaxArticles.value = String(clampMpMaxArticles(saved ?? res.max_articles ?? MP_MAX_ARTICLES_DEFAULT))
  } catch (e: any) {
    // 状态加载失败不阻塞配置表单（未绑定态兜底）
    mpList.value = { success: false, bound: false }
  }
}

function stopMpPolling() {
  if (mpPollTimer) {
    clearTimeout(mpPollTimer)
    mpPollTimer = null
  }
  mpScan.value.active = false
}

async function handleStartScan() {
  if (mpBusy.value) return
  mpBusy.value = true
  mpScan.value.error = ''
  try {
    const res = await startListScan()
    mpScan.value.active = true
    mpScan.value.scanId = res.scan_id
    mpScan.value.qrDataUrl = res.qr_data_url
    mpScan.value.hint = t('saasChannel.channelConfig.mp.scanHintDefault')
    scheduleMpPoll(res.scan_id)
  } catch (e: any) {
    mpScan.value.error = e.message || t('saasChannel.channelConfig.mp.scanStartFailed')
  } finally {
    mpBusy.value = false
  }
}

function scheduleMpPoll(scanId: string) {
  stopMpPolling()
  mpScan.value.active = true
  mpPollTimer = setTimeout(async () => {
    try {
      const res: ListScanStatusResponse = await getListScanStatus(scanId)
      switch (res.status) {
        case 'confirmed':
          mpScan.value.active = false
          mpScan.value.hint = ''
          toast.success(t('saasChannel.channelConfig.mp.boundSuccess', { nickname: res.nickname || t('saasChannel.channelConfig.mp.unknownNickname') }))
          await loadMpListSession()
          await loadChannels()
          return
        case 'scanned':
          mpScan.value.hint = t('saasChannel.channelConfig.mp.scannedHint')
          break
        case 'qr_expired':
          mpScan.value.hint = t('saasChannel.channelConfig.mp.qrExpiredHint')
          mpScan.value.error = ''
          return // 停止轮询，等待用户刷新
        case 'expired':
          mpScan.value.hint = ''
          mpScan.value.error = t('saasChannel.channelConfig.mp.sessionExpired')
          mpScan.value.active = false
          return
        case 'failed':
          mpScan.value.active = false
          mpScan.value.error = res.reason || t('saasChannel.channelConfig.mp.bindIncomplete')
          toast.error(res.reason || t('saasChannel.channelConfig.mp.bindIncomplete'))
          await loadMpListSession()
          return
        default:
          break // waiting：继续轮询
      }
      scheduleMpPoll(scanId)
    } catch {
      // 单次轮询失败（网络抖动）：继续下一轮，连续失败由会话 TTL 兜底
      scheduleMpPoll(scanId)
    }
  }, 2500)
}

async function handleRefreshQr() {
  if (mpBusy.value) return
  await handleStartScan()
}

function handleCancelScan() {
  stopMpPolling()
  mpScan.value = { active: false, scanId: '', qrDataUrl: '', hint: '', error: '' }
}

async function handleUnbind() {
  if (mpBusy.value) return
  if (!confirm(t('saasChannel.channelConfig.mp.unbindConfirm'))) return
  mpBusy.value = true
  try {
    await unbindListSession()
    toast.success(t('saasChannel.channelConfig.mp.unbound'))
    await loadMpListSession()
    await loadChannels()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.mp.unbindFailed'))
  } finally {
    mpBusy.value = false
  }
}

async function handleSwitchSyncMode(mode: ListSyncMode) {
  // CR P1 修复：BaseSelect 自身 @change（update:modelValue）先于父级 fallthrough
  // @change 执行，若用 v-model 会在守卫前就把 sync_mode 改成新值，导致
  // `mode === sync_mode` 恒成立、后端调用被静默跳过。改用单向 :value +
  // 成功后再提交，取消/失败时 bump key 强制 select 回弹到当前生效模式。
  const prev = mpList.value.sync_mode || 'auto_all'
  if (!mode || mode === prev) return
  if (mode === 'auto_all' && !confirm(t('saasChannel.channelConfig.mp.switchAutoAllConfirm'))) {
    mpModeSelectKey.value++
    return
  }
  mpModeSwitching.value = true
  try {
    const res = await switchListSyncMode(mode)
    mpList.value.sync_mode = mode
    toast.success(res.enqueued > 0 ? t('saasChannel.channelConfig.mp.switchedEnqueued', { count: res.enqueued }) : t('saasChannel.channelConfig.mp.switched'))
  } catch (e: any) {
    mpModeSelectKey.value++
    toast.error(e.message || t('saasChannel.channelConfig.mp.switchFailed'))
  } finally {
    mpModeSwitching.value = false
  }
}

// ==================== 历史文章清单弹窗（WP13-r1，实时只读） ====================

const mpHistory = ref({
  open: false,
  loading: false,
  items: [] as ListHistoryItem[],
  totalCount: 0,
  // 下一页消息偏移（begin 按消息数推进，与子篇数无关）
  nextBegin: 0,
  count: 5,
  error: ''
})

// 「加载更多」可用性：消息偏移推进到总数即无更多（子篇数可能大于消息数，勿混用）
const mpHistoryHasMore = computed(() => mpHistory.value.nextBegin < mpHistory.value.totalCount)

function openHistoryDialog() {
  mpHistory.value = { open: true, loading: false, items: [], totalCount: 0, nextBegin: 0, count: 5, error: '' }
  loadHistoryPage()
}

async function loadHistoryPage() {
  const h = mpHistory.value
  h.loading = true
  h.error = ''
  try {
    const res = await getListHistory({ begin: h.nextBegin, count: h.count })
    h.items = h.items.concat(res.items)
    h.totalCount = res.total_count
    h.nextBegin = res.begin + res.count
  } catch (e: any) {
    h.error = e.message || t('saasChannel.channelConfig.history.loadFailedRetry')
  } finally {
    h.loading = false
  }
}

function loadMoreHistory() {
  if (mpHistory.value.loading || !mpHistoryHasMore.value) return
  loadHistoryPage()
}

function copyHistoryLink(it: ListHistoryItem) {
  navigator.clipboard.writeText(it.link).then(() => toast.success(t('saasChannel.channelConfig.history.linkCopied')))
}

// ==================== 操作 ====================

function openAddChannel() {
  editingId.value = null
  form.value = { channel_type: 'wecom', name: '', config: {}, subagent_type: '' }
  applyMediaSwitchDefaults()
  formError.value = ''
  formInitialSnapshot.value = JSON.parse(JSON.stringify(form.value))
  resetWaitingIndicator()
  resetMpTokenState()
  resetWrcState()
  showForm.value = true
}

function editChannel(ch: any) {
  editingId.value = ch.config_id
  form.value = { channel_type: ch.channel_type, name: ch.name || '', config: { ...ch.config }, subagent_type: ch.subagent_type || '' }
  applyMediaSwitchDefaults()
  formError.value = ''
  formInitialSnapshot.value = JSON.parse(JSON.stringify(form.value))
  loadWaitingIndicator(ch.config?.waiting_indicator)
  resetMpTokenState()
  resetWrcState()
  showForm.value = true
  // WP13：公众号弹窗加载清单源绑定状态（扫码区块置顶主入口）
  if (ch.channel_type === 'wechat_mp') {
    loadMpListSession()
  }
  // wechat_rpa：监控对象同步 + 加载近期会话候选（chat_id 回填数据源）
  if (ch.channel_type === 'wechat_rpa') {
    syncWrcTargetsFromConfig()
    loadWrcRecentChats(ch.config_id)
  }
}

// ==================== 微信 RPA 绑定（wechat_rpa，M5） ====================

const wrcAgreed = ref(false)                       // 服务协议风险告知勾选（创建必勾）
const wrcTokenPlaintext = ref('')                  // 连接器 token 明文（仅创建/轮换后一次性显示）
const wrcStatusUpdating = ref(false)
const wrcRotating = ref(false)
// 监控对象列表（平台端维护，chat_id 由连接器心跳候选清单回填）
const wrcTargets = ref<Array<{ target_type: string; chat_name: string; chat_id: string }>>([])
const wrcRecentChats = ref<Array<{ chat_id: string; chat_name?: string; chat_type?: string }>>([])
const wrcRecentLoading = ref(false)
const wrcRecentStale = ref(false)
const showWrcDetail = ref(false)
const wrcDetailConfigId = ref('')

function resetWrcState() {
  wrcAgreed.value = false
  wrcTokenPlaintext.value = ''
  wrcTargets.value = []
  wrcRecentChats.value = []
  wrcRecentStale.value = false
}

function syncWrcTargetsFromConfig() {
  const t = form.value.config.monitored_targets
  wrcTargets.value = Array.isArray(t) ? t.map((x: any) => ({
    target_type: x.target_type || (String(x.chat_id || '').endsWith('@chatroom') ? 'group' : 'direct'),
    chat_name: x.chat_name || '',
    chat_id: x.chat_id || '',
  })) : []
}

async function loadWrcRecentChats(configId: string) {
  wrcRecentLoading.value = true
  try {
    const res = await getWechatRpaRecentChats(configId)
    wrcRecentChats.value = res.chats || []
    wrcRecentStale.value = res.stale
  } catch (e) {
    console.error('加载近期会话失败:', e)
    wrcRecentStale.value = true
  } finally {
    wrcRecentLoading.value = false
  }
}

function addWrcTargetFromRecent(chat: { chat_id: string; chat_name?: string; chat_type?: string }) {
  if (wrcTargets.value.some(x => x.chat_id === chat.chat_id)) return
  wrcTargets.value.push({
    target_type: chat.chat_type || (chat.chat_id.endsWith('@chatroom') ? 'group' : 'direct'),
    chat_name: chat.chat_name || '',
    chat_id: chat.chat_id,
  })
}

function addWrcTargetManual() {
  wrcTargets.value.push({ target_type: 'group', chat_name: '', chat_id: '' })
}

function removeWrcTarget(index: number) {
  wrcTargets.value.splice(index, 1)
}

/** 绑定状态机流转（列表页按钮）：submit=启用待连接 / disable=停用 / enable=重新启用 */
async function handleWrcTransition(ch: any, action: 'submit' | 'disable' | 'enable') {
  if (wrcStatusUpdating.value) return
  wrcStatusUpdating.value = true
  try {
    await transitionWechatRpaStatus(ch.config_id, action)
    toast.success(t('saasChannel.channelConfig.wechatRpa.status.changed'))
    await loadChannels()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.wechatRpa.status.changeFailed'))
  } finally {
    wrcStatusUpdating.value = false
  }
}

async function handleRotateWrcToken() {
  if (wrcRotating.value || !editingId.value) return
  if (!confirm(t('saasChannel.channelConfig.wechatRpa.token.rotateConfirm'))) return
  wrcRotating.value = true
  try {
    const res = await rotateWechatRpaToken(editingId.value)
    if (res.connector_token_plaintext) {
      wrcTokenPlaintext.value = res.connector_token_plaintext
      toast.success(t('saasChannel.channelConfig.wechatRpa.token.rotated'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.wechatRpa.token.rotateFailed'))
  } finally {
    wrcRotating.value = false
  }
}

function openWrcDetail(ch: any) {
  wrcDetailConfigId.value = ch.config_id
  showWrcDetail.value = true
}

/** 绑定状态显示名与徽章色（草稿→待连接→启用→停用→删除） */
const WRC_STATUS_LABEL_KEYS: Record<string, string> = {
  draft: 'saasChannel.channelConfig.wechatRpa.status.draft',
  pending: 'saasChannel.channelConfig.wechatRpa.status.pending',
  active: 'saasChannel.channelConfig.wechatRpa.status.active',
  disabled: 'saasChannel.channelConfig.wechatRpa.status.disabled',
  deleted: 'saasChannel.channelConfig.wechatRpa.status.deleted',
}
function wrcStatusLabel(status: string) {
  return status && WRC_STATUS_LABEL_KEYS[status] ? t(WRC_STATUS_LABEL_KEYS[status]) : t(WRC_STATUS_LABEL_KEYS.active)
}
function wrcStatusIntent(status: string): 'success' | 'warning' | 'neutral' | 'info' {
  if (status === 'active' || status === 'enabled' || status === 'verified') return 'success'
  if (status === 'pending') return 'info'
  if (status === 'disabled') return 'warning'
  return 'neutral'
}

// ==================== 官网客服（web_c）：签名密钥与集成代码 ====================

// 聊天页站点地址（签名说明 MD 与页面展示共用；/c/ 聊天页与本管理后台同源部署）
const siteOrigin = window.location.origin

// 集成代码随身份模式变化：anon 为纯链接；uid 拼接 userid 参数；ext 拼接签名参数（占位符，
// 实际值由官网服务端按签名算法生成，见下方签名说明）
// 官网集成代码中的占位符文案经 t() 解析（中文为事实源，如 {官网userid}）
const uidPlaceholderCode = computed(() => `{${t('saasChannel.channelConfig.webc.placeholderOfficialUserid')}}`)
const uidDocCode1 = computed(() => `?u={${t('saasChannel.channelConfig.webc.placeholderOfficialUserid')}}`)
const uidDocCode2 = computed(() => `&name={urlencode(${t('saasChannel.channelConfig.webc.placeholderOptionalDisplayName')})}`)
const extDocLinkCode = computed(() =>
  `{BASE_URL}/c/{tenant_id}/{config_id}?u={userid}&name={urlencode(${t('saasChannel.channelConfig.webc.placeholderOptionalDisplayName')})}&ts={${t('saasChannel.channelConfig.webc.placeholderUnixSeconds')}}&sig={${t('saasChannel.channelConfig.webc.placeholderSignature')}}`

)

const webCChatUrl = computed(() => {
  if (!editingId.value) return ''
  const base = `${window.location.origin}/c/${tenantId.value}/${editingId.value}`
  const mode = form.value.config.identity_mode || 'anon'
  if (mode === 'uid') {
    return `${base}?u={${t('saasChannel.channelConfig.webc.placeholderOfficialUserid')}}&name={urlencode(${t('saasChannel.channelConfig.webc.placeholderOptionalDisplayName')})}`
  }
  if (mode === 'ext') {
    return `${base}?u={userid}&name={urlencode(${t('saasChannel.channelConfig.webc.placeholderOptionalDisplayName')})}&ts={${t('saasChannel.channelConfig.webc.placeholderUnixSeconds')}}&sig={${t('saasChannel.channelConfig.webc.placeholderSignature')}}`
  }
  return base
})

const webCIframeCode = computed(() => {
  if (!editingId.value) return ''
  const sep = webCChatUrl.value.includes('?') ? '&' : '?'
  return `<iframe src="${webCChatUrl.value}${sep}embed=1" style="width:min(420px,100%);height:min(640px,90vh);border:0" allow="clipboard-write"></iframe>`
})

// labelKey 为语言包 key，复制成功提示 "{label}已复制"
function copyText(text: string, labelKey: string) {
  navigator.clipboard.writeText(text).then(() => toast.success(t('saasChannel.channelConfig.webc.copiedWithLabel', { label: t(labelKey) })))
}

function copyWebCSecret() {
  const secret = form.value.config.channel_secret
  if (!secret) {
    toast.warning(t('saasChannel.channelConfig.webc.secretNotGenerated'))
    return
  }
  copyText(secret, 'saasChannel.channelConfig.webc.signSecret')
}

// ==================== web_c 聊天页自定义 Logo（2026-11-26） ====================
// 读为 data URL 直存 config（后端 _validate_web_c_logo 同口径校验：png/jpg/webp/svg、
// 100KB 以内）；空串 = 系统默认图标
const WEB_C_LOGO_MAX_BYTES = 100 * 1024
const WEB_C_LOGO_ACCEPT_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/svg+xml']

function onWebCLogoChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = '' // 允许重复选择同一文件：先清空 value 再校验
  if (!file) return
  if (!WEB_C_LOGO_ACCEPT_TYPES.includes(file.type)) {
    alert(t('saasChannel.channelConfig.webc.logoInvalidType'))
    return
  }
  if (file.size > WEB_C_LOGO_MAX_BYTES) {
    alert(t('saasChannel.channelConfig.webc.logoTooLarge'))
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    form.value.config.logo = String(reader.result || '')
  }
  reader.readAsDataURL(file)
}

// 官网客服 demo 页面下载（anon/uid 模式可用；ext 模式链接由官网服务端签名生成，不提供 demo）
// 模板位于 frontend/public/web_c_embed_demo.html（构建后随 dist 根目录发布），
// 占位符 __WEB_C_CHAT_URL__ / __WEB_C_IFRAME_SRC__ 替换为当前渠道实际链接后以 Blob 下载
async function downloadWebCDemo() {
  if (!editingId.value) {
    toast.warning(t('saasChannel.channelConfig.webc.demoSaveFirst'))
    return
  }
  const base = `${window.location.origin}/c/${tenantId.value}/${editingId.value}`
  const mode = form.value.config.identity_mode || 'anon'
  // uid 模式预填示例常量 u=0011 / name=张三，使 demo 页开箱即可聊天（见下载函数注释）；匿名模式为纯链接
  const chatUrl = mode === 'uid'
    ? `${base}?u=0011&name=${t('saasChannel.channelConfig.webc.demoSampleName')}`
    : base
  const iframeSrc = `${chatUrl}${chatUrl.includes('?') ? '&' : '?'}embed=1`
  try {
    const resp = await fetch('/web_c_embed_demo.html')
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const html = (await resp.text())
      .split('__WEB_C_IFRAME_SRC__').join(iframeSrc)
      .split('__WEB_C_CHAT_URL__').join(chatUrl)
    const blob = new Blob([html], { type: 'text/html;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = 'web_c_chat_demo.html'
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(a.href)
    toast.success(t('saasChannel.channelConfig.webc.demoDownloaded'))
  } catch (e) {
    toast.error(t('saasChannel.channelConfig.webc.demoDownloadFailed', { msg: e instanceof Error ? e.message : String(e) }))
  }
}

// web_c 签名说明：示例代码（页面展示与「复制MD」共用一份，占位符统一为 {userid} / channel_secret）
const webCSignSamples = computed(() => `Python:
import hmac, hashlib, time, urllib.parse
# base = BASE_URL${t('saasChannel.channelConfig.webc.signSamplesBaseComment')}
def sign_url(base, tenant_id, config_id, channel_secret, userid, name=""):
    ts = int(time.time())
    sig = hmac.new(channel_secret.encode(), f"{userid}.{ts}.{name}".encode(), hashlib.sha256).hexdigest()
    name_q = urllib.parse.quote(name)
    return f"{base}/c/{tenant_id}/{config_id}?u={userid}&name={name_q}&ts={ts}&sig={sig}"

Node.js:
const crypto = require('crypto');
const ts = Math.floor(Date.now() / 1000);
const sig = crypto.createHmac('sha256', channel_secret).update(\`\${userid}.\${ts}.\${name}\`).digest('hex');

PHP:
$ts = time();
$sig = hash_hmac('sha256', "{$userid}.{$ts}.{$name}", $channel_secret);`)

// 复制签名算法说明为 Markdown（含本渠道实际取值，租户管理员可粘贴到文本文件交给官网开发）
function copyWebCSignDoc() {
  const secret = form.value.config.channel_secret || t('saasChannel.channelConfig.webc.signDocSecretPending')
  const cfg = editingId.value || t('saasChannel.channelConfig.webc.signDocConfigPending')
  const md = [
    t('saasChannel.channelConfig.webc.signDocTitle'),
    '',
    t('saasChannel.channelConfig.webc.signDocServerSide'),
    '',
    t('saasChannel.channelConfig.webc.signDocLinkFormatTitle'),
    '',
    `\`{BASE_URL}/c/{tenant_id}/{config_id}?u={userid}&name={urlencode(${t('saasChannel.channelConfig.webc.placeholderOptionalDisplayName')})}&ts={${t('saasChannel.channelConfig.webc.placeholderUnixSeconds')}}&sig={${t('saasChannel.channelConfig.webc.placeholderSignature')}}\``,
    '',
    t('saasChannel.channelConfig.webc.signDocPlaceholderValuesTitle'),
    '',
    `- \`{BASE_URL}\` = ${t('saasChannel.channelConfig.webc.chatPageSiteUrl')} \`${window.location.origin}\`${t('saasChannel.channelConfig.webc.sameSiteAsConsole')}`,
    `- \`{tenant_id}\` = ${t('saasChannel.channelConfig.webc.currentTenant')} \`${tenantId.value}\``,
    `- \`{config_id}\` = ${t('saasChannel.channelConfig.webc.currentChannel')} \`${cfg}\``,
    `- \`channel_secret\`${t('saasChannel.channelConfig.webc.signSecretNote')}= \`${secret}\``,
    '',
    t('saasChannel.channelConfig.webc.signDocAlgoTitle'),
    '',
    `\`sig = HMAC-SHA256(key=channel_secret, message="{userid}.{ts}.{name}")\`${t('saasChannel.channelConfig.webc.signDocAlgoNote')}`,
    '',
    t('saasChannel.channelConfig.webc.signDocSamplesTitle'),
    '',
    '```',
    webCSignSamples.value,
    '```',
    '',
  ].join('\n')
  copyText(md, 'saasChannel.channelConfig.webc.signDocMdLabel')
}

const rotatingWebCSecret = ref(false)
async function rotateWebCSecretKey() {
  if (rotatingWebCSecret.value) return
  if (!editingId.value) return
  if (!confirm(t('saasChannel.channelConfig.webc.rotateConfirm'))) return
  rotatingWebCSecret.value = true
  try {
    const res = await rotateWebCSecret(editingId.value)
    if (res.channel_secret) form.value.config.channel_secret = res.channel_secret
    toast.success(res.message || t('saasChannel.channelConfig.webc.secretReset'))
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.webc.resetFailed'))
  } finally {
    rotatingWebCSecret.value = false
  }
}

// 防滥用策略弹窗（scope_type=channel）
const showAbusePolicy = ref(false)
const abuseChannel = ref<any>(null)

function openAbusePolicy(ch: any) {
  abuseChannel.value = ch
  showAbusePolicy.value = true
}

// 处理 RSA 私钥文件上传：读取 .pem 文件内容为文本存入 config
function handleFileUpload(fieldKey: string, event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    form.value.config[fieldKey] = String(reader.result || '')
  }
  reader.onerror = () => {
    formError.value = t('saasChannel.channelConfig.modal.fileReadFailed', { name: file.name })
  }
  reader.readAsText(file)
}

async function loadChannels() {
  loading.value = true
  try {
    const res = await listChannels()
    channels.value = res.channels || []
    await loadKfAccounts()
  } catch (e) {
    console.error('加载渠道列表失败:', e)
  } finally {
    loading.value = false
  }
}

async function loadAvailableSubagents() {
  try {
    const res = await getAvailableSubagents()
    availableSubagents.value = res.subagents || []
  } catch (e) {
    console.error('加载数字员工列表失败:', e)
  }
}

// 保存渠道（仅保存，不关闭弹窗）。返回是否保存成功
async function saveChannel(): Promise<boolean> {
  submitting.value = true
  formError.value = ''
  try {
    // 渠道名称必填校验
    const trimmedName = (form.value.name || '').trim()
    if (!trimmedName) {
      formError.value = t('saasChannel.channelConfig.modal.channelNameRequired')
      return false
    }
    const payload: Record<string, any> = {
      name: trimmedName,
      config: { ...form.value.config },
      subagent_type: form.value.subagent_type || undefined
    }
    // 企微/飞书/钉钉应用：写入通知用途（缺省 agent_only，存量行为不变）；
    // 仅通知用途无回调链路，隐藏的回调字段不随保存提交（库内旧值由后端保留，
    // 改回 agent_only/both 时免重填）
    if (form.value.channel_type === 'wecom' || form.value.channel_type === 'feishu' || form.value.channel_type === 'dingtalk') {
      payload.config.notify_usage = notifyUsage.value
      if (notifyUsage.value === 'notify_only') {
        if (form.value.channel_type === 'wecom') {
          delete payload.config.token
          delete payload.config.encoding_aes_key
        } else if (form.value.channel_type === 'feishu') {
          delete payload.config.verification_token
          delete payload.config.encrypt_key
        } else {
          // 钉钉：通知发送仅需 app_key/app_secret/agent_id（agent_id 由「仅通知」
          // 表单补填）；历史配置可能带 token/encoding_aes_key，一并剔除
          delete payload.config.token
          delete payload.config.encoding_aes_key
        }
      }
    }
    // wecom_kf：写入处理等待提示（渠道级配置）；不写 delay_seconds（watchdog 已删除）
    if (form.value.channel_type === 'wecom_kf') {
      payload.config.waiting_indicator = wi.enabled
        ? { enabled: true, message: wi.message || t('saasChannel.channelConfig.kf.defaultWaitingMessage') }
        : { enabled: false }
    }
    // wechat_mp：enabled 开关与同步周期规整；callback_token 可选自定义（留空=服务端生成）
    if (form.value.channel_type === 'wechat_mp') {
      payload.config.enabled = form.value.config.enabled !== false
      const hours = parseInt(String(form.value.config.sync_interval_hours ?? ''), 10)
      payload.config.sync_interval_hours = Number.isFinite(hours) && hours > 0 ? hours : 6
      // WP13-r1：首次同步篇数随 config 保存（后端钳制 1~500，缺失/掩码时保留旧值）
      payload.config.list_sync_max_articles = clampMpMaxArticles(mpMaxArticles.value)
      // 服务端拥有字段不随快照回传（后端 update 亦无条件丢弃，双保险）
      for (const k of MP_SERVER_OWNED_LIST_KEYS) {
        delete payload.config[k]
      }
      const customToken = mpCustomToken.value.trim()
      if (customToken) {
        // 前端先行校验（口径与后端一致：3~32 位字母数字）
        if (!MP_TOKEN_PATTERN.test(customToken)) {
          const msg = t('saasChannel.channelConfig.mp.customTokenInvalid')
          formError.value = msg
          mpCustomTokenError.value = msg
          return false
        }
        // 传入自定义 Token：创建=直接使用；编辑=视为改密（旧 Token 失效）
        payload.config.callback_token = customToken
      } else {
        // 留空：创建=服务端生成；编辑=保留旧值
        delete payload.config.callback_token
      }
    }
    // wechat_rpa：监控对象随 config 保存；创建时必须勾选服务协议风险告知
    if (form.value.channel_type === 'wechat_rpa') {
      if (!editingId.value && !wrcAgreed.value) {
        formError.value = t('saasChannel.channelConfig.wechatRpa.agreement.required')
        return false
      }
      // chat_id 未填的残留行剔除（手动添加未选择）
      const targets = wrcTargets.value.filter(x => x.chat_id.trim())
      for (const target of targets) {
        if (!target.chat_name.trim()) {
          formError.value = t('saasChannel.channelConfig.wechatRpa.targets.nameRequired')
          return false
        }
      }
      payload.config.monitored_targets = targets
      // 服务端拥有字段不随快照回传（token 哈希仅服务端维护）
      delete payload.config.connector_token_hash
      delete payload.config.connector_token
    }
    let saved: any = null
    if (editingId.value) {
      saved = await updateChannel(editingId.value, payload as any)
    } else {
      saved = await createChannel({ channel_type: form.value.channel_type, name: trimmedName, config: payload.config, subagent_type: payload.subagent_type } as any)
      // 新增保存后切换为编辑态，再次点「保存」变为更新而非重复创建
      const createdId = saved?.channel?.config_id
      if (createdId) editingId.value = createdId
    }
    // wechat_mp：callback_token 仅在设置/变更时随响应返回一次明文，立即展示供复制；
    // 同时展示「公众平台服务器配置」一站式面板（三件套 + 指引）
    if (form.value.channel_type === 'wechat_mp') {
      if (saved?.callback_token_plaintext) {
        mpTokenPlaintext.value = saved.callback_token_plaintext
      }
      // 先记录是否来自自定义再清空输入框（清空后占位文案不再显示"将使用自定义 Token"）
      mpTokenFromCustom.value = Boolean(mpCustomToken.value.trim())
      mpCustomToken.value = ''
      mpCustomTokenError.value = ''
      mpSetupVisible.value = true
    }
    // wechat_rpa：连接器 token 仅创建响应返回一次明文，立即展示供复制进连接器引导
    if (form.value.channel_type === 'wechat_rpa' && saved?.connector_token_plaintext) {
      wrcTokenPlaintext.value = saved.connector_token_plaintext
    }
    // 保存后重拍快照，标记无未保存修改
    formInitialSnapshot.value = JSON.parse(JSON.stringify(form.value))
    await loadChannels()
    return true
  } catch (e: any) {
    formError.value = e.message || t('saasChannel.channelConfig.actions.saveFailed')
    return false
  } finally {
    submitting.value = false
  }
}

// 保存按钮：仅保存，不关闭弹窗
async function handleSubmit() {
  if (submitting.value) return
  const isCreate = !editingId.value
  const ok = await saveChannel()
  if (ok) toast.success(isCreate ? t('saasChannel.channelConfig.actions.created') : t('saasChannel.channelConfig.actions.saved'))
}

// 保存并关闭按钮：保存后关闭弹窗
async function handleSaveAndClose() {
  if (submitting.value) return
  const ok = await saveChannel()
  if (ok) closeModal()
}

const verifying = ref(false)
async function handleVerify(configId: string) {
  if (verifying.value) return
  verifying.value = true
  try {
    const res = await verifyChannel(configId)
    const ch = channels.value.find((c: any) => c.config_id === configId)
    if (ch?.channel_type === 'wechat_mp') {
      // 公众号内容：验证按钮展示回调三态，不做服务端凭据实测（接口通道验证属后续版本）
      if (res.verified) {
        toast.success(t('saasChannel.channelConfig.mp.verifyCallbackOk', { time: res.config_verified_at || '' }))
      } else {
        toast.warning(res.message || t('saasChannel.channelConfig.mp.verifyCallbackPending'))
      }
      if (res.last_error) toast.warning(t('saasChannel.channelConfig.mp.verifyLastError', { error: res.last_error }))
    } else if (res.verified) {
      toast.success(t('saasChannel.channelConfig.actions.verifiedOk'))
    } else {
      toast.error(t('saasChannel.channelConfig.actions.verifyFailedWith', { msg: res.message || t('saasChannel.channelConfig.actions.checkCredentials') }))
    }
    await loadChannels()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.actions.verifyFailed'))
  } finally {
    verifying.value = false
  }
}

const deletingChannel = ref(false)
async function handleDelete(configId: string) {
  if (deletingChannel.value) return
  if (!confirm(t('saasChannel.channelConfig.actions.deleteChannelConfirm'))) return
  deletingChannel.value = true
  try {
    await deleteChannel(configId)
    toast.success(t('saasChannel.channelConfig.actions.deleted'))
    await loadChannels()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.channelConfig.actions.deleteFailed'))
  } finally {
    deletingChannel.value = false
  }
}

onMounted(() => {
  loadChannels()
  loadAvailableSubagents()
  loadTenantUsers()
})
</script>
