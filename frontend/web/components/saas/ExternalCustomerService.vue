<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <AppHeader
      :title="$t('saasChannel.externalCustomerService.header.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <!-- 顶部 Tab 切换 -->
    <div class="border-b border-default bg-surface px-6">
      <div class="flex items-center justify-between">
        <div class="flex gap-6">
          <button
            v-for="tab in tabs"
            :key="tab.key"
            :class="[
              'py-3 text-sm font-medium border-b-2 transition-colors',
              activeTab === tab.key
                ? 'text-primary-600 border-primary-600'
                : 'text-muted border-transparent hover:text-default hover:border-hover'
            ]"
            @click="switchTab(tab.key)"
          >
            {{ tab.label }}
          </button>
        </div>
        <div v-if="externalSystems.length > 0" class="flex items-center gap-2">
          <BaseButton
            v-for="sys in externalSystems"
            :key="sys.system_id"
            intent="primary"
            size="sm"
            :disabled="openingSystemId === sys.system_id"
            @click="handleOpenExternalSystem(sys)"
          >
            {{ openingSystemId === sys.system_id ? $t('saasChannel.externalCustomerService.externalSystem.opening') : sys.name }}
          </BaseButton>
        </div>
      </div>
    </div>

    <!-- Tab1：客户对话记录 -->
    <div v-show="activeTab === 'chat'" class="flex-1 overflow-hidden flex relative">
      <!-- 左侧：客户列表 -->
      <div class="w-96 border-r border-default bg-surface flex flex-col">
        <!-- 引流员工筛选条件 -->
        <div v-if="referrerFilterName" class="flex items-center gap-2 px-4 py-2 bg-primary-50 border-b border-primary-200 text-sm text-primary-700">
          <span class="flex-1">{{ $t('saasChannel.externalCustomerService.chat.referrerFilterSummary', { name: referrerFilterName, range: referrerFilterRangeText }) }}</span>
          <BaseButton intent="ghost" size="sm" @click="clearReferrerFilter">{{ $t('saasChannel.externalCustomerService.chat.clearFilter') }}</BaseButton>
        </div>
        <!-- 搜索栏 -->
        <div class="p-4 border-b border-default">
          <div class="flex gap-2">
            <BaseInput
              v-model="searchUsername"
              :placeholder="$t('saasChannel.externalCustomerService.chat.searchUsernamePlaceholder')"
              size="sm"
              clearable
              class="w-32"
              @keyup.enter="handleSearch"
            />
            <BaseSelect v-model="selectedKfId" size="sm" class="w-40">
              <option value="">{{ $t('saasChannel.externalCustomerService.chat.allKfAccounts') }}</option>
              <option v-for="kf in kfAccounts" :key="kf.open_kfid" :value="kf.open_kfid">{{ kf.name }}</option>
            </BaseSelect>
            <BaseButton size="sm" @click="handleSearch">{{ $t('common.button.search') }}</BaseButton>
          </div>
        </div>

        <!-- 客户列表 -->
        <div class="flex-1 overflow-y-auto">
          <div v-if="loadingUsers" class="flex items-center justify-center h-32">
            <span class="text-muted">{{ $t('common.state.loading') }}</span>
          </div>
          <div v-else-if="userList.length === 0" class="flex items-center justify-center h-32">
            <span class="text-muted">{{ $t('common.state.empty') }}</span>
          </div>
          <div v-else>
            <div
              v-for="user in userList"
              :key="`${user.user_id}__${user.channel_type || ''}__${user.channel_chat_id || ''}`"
              class="p-4 border-b border-default cursor-pointer transition-all"
              :class="isSelectedCombo(user) ? 'bg-primary-50 border-l-4 border-l-primary-500' : 'hover:bg-surface-hover'"
              @click="selectUser(user)"
            >
              <div class="flex items-center gap-3">
                <img
                  :src="user.avatar_url || defaultAvatar"
                  class="w-12 h-12 rounded-full object-cover bg-gray-100 ring-2 ring-gray-200"
                  :alt="$t('saasChannel.externalCustomerService.chat.avatarAlt')"
                />
                <div class="flex-1 min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="font-medium text-default truncate">{{ user.nickname || user.username || $t('saasChannel.externalCustomerService.chat.unknownUser') }}</span>
                    <span v-if="user.channel_type === 'wecom_kf' && user.kf_name" class="text-xs px-2 py-0.5 rounded-full bg-primary-50 text-primary-600 shrink-0 ml-auto">{{ $t('saasChannel.externalCustomerService.chat.kfAccountLabel', { name: user.kf_name }) }}</span>
                  </div>
                  <div class="text-xs text-muted mt-1">
                    {{ formatSessionDateRange(user) }}
                  </div>
                  <!-- 引流信息，产品反馈说不重要，先隐藏 -->
                  <!--div v-if="user.referrer_name" class="text-xs text-primary-600 mt-0.5">
                    <div class="relative group inline-flex items-center gap-1">
                      <span class="cursor-default">由 {{ user.referrer_name }} 引流</span>
                      <svg class="w-3.5 h-3.5 text-primary-500 cursor-help shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <circle cx="12" cy="12" r="10" />
                        <path d="M12 16v-4M12 8h.01" />
                      </svg>
                      <div v-if="user.referral_time" class="hidden group-hover:block absolute left-0 bottom-full mb-1.5 z-10 w-max max-w-64 px-2 py-1.5 bg-gray-800 text-white text-xs rounded shadow-lg whitespace-normal">
                        {{ formatDate(user.referral_time) }} 首次访问 {{ user.referrer_name }} 的客服账号
                      </div>
                    </div>
                  </div-->
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 客户分页 -->
        <div class="p-3 border-t border-default">
          <BasePagination
            :total="userTotal"
            v-model:current-page="userPage"
            :page-size="userPageSize"
            :show-size-changer="false"
          />
        </div>
      </div>

      <!-- 右侧：聊天记录 -->
      <div class="flex-1 flex flex-col overflow-hidden">
        <!-- 聊天记录头部 -->
        <div v-if="selectedUser" class="p-4 border-b border-default bg-surface">
          <div class="flex items-center gap-3">
            <img
              :src="selectedUser.avatar_url || defaultAvatar"
              class="w-10 h-10 rounded-full object-cover bg-gray-100"
              :alt="$t('saasChannel.externalCustomerService.chat.avatarAlt')"
            />
            <div>
              <div class="flex items-center gap-2">
                <span class="font-medium text-default">{{ selectedUser.nickname || selectedUser.username || $t('saasChannel.externalCustomerService.chat.unknownUser') }}</span>
                <span v-if="selectedUser.channel_type === 'wecom_kf' && selectedUser.kf_name" class="text-xs px-2 py-0.5 rounded-full bg-primary-50 text-primary-600">{{ $t('saasChannel.externalCustomerService.chat.kfAccountLabel', { name: selectedUser.kf_name }) }}</span>
              </div>
              <div class="text-xs text-muted">{{ $t('saasChannel.externalCustomerService.chat.createdAt', { time: formatDate(selectedUser.created_at) }) }}</div>
            </div>
          </div>
        </div>

        <!-- 消息区域 -->
        <div class="flex-1 overflow-y-auto p-4" ref="messageContainerRef">
          <div v-if="!selectedUserId" class="flex items-center justify-center h-full">
            <div class="text-center">
              <svg class="w-16 h-16 mx-auto text-gray-300 mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
              </svg>
              <p class="text-muted">{{ $t('saasChannel.externalCustomerService.chat.selectCustomerHint') }}</p>
            </div>
          </div>
          <div v-else-if="loadingMessages" class="flex items-center justify-center h-full">
            <span class="text-muted">{{ $t('common.state.loading') }}</span>
          </div>
          <div v-else-if="messageList.length === 0" class="flex items-center justify-center h-full">
            <div class="text-center">
              <svg class="w-16 h-16 mx-auto text-gray-300 mb-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
              </svg>
              <p class="text-muted">{{ $t('saasChannel.externalCustomerService.chat.noMessages') }}</p>
            </div>
          </div>
          <div v-else class="space-y-4">
            <div
              v-for="msg in visibleMessages"
              :key="msg.message_id"
              class="flex flex-col"
              :class="msg.role === 'system' ? 'items-center' : (isUserSide(msg) ? 'items-end' : 'items-start')"
            >
              <!-- 系统提示条：居中灰色小字（如转人工标记） -->
              <div v-if="msg.role === 'system'" class="text-xs text-muted bg-gray-100 rounded-full px-3 py-1">
                {{ systemHintText(msg) }}
              </div>
              <template v-else>
              <!-- 撤回徽章：整条撤回 / 部分撤回 -->
              <div v-if="isRecalled(msg) || isPartiallyRecalled(msg)" class="mb-1 px-1">
                <BaseBadge :intent="isRecalled(msg) ? 'danger' : 'warning'">
                  {{ isRecalled(msg) ? $t('saasChannel.externalCustomerService.message.recalled') : $t('saasChannel.externalCustomerService.message.partiallyRecalled') }}
                </BaseBadge>
              </div>
              <div class="max-w-[70%] rounded-2xl px-4 py-2 text-sm"
                :class="[
                  isUserSide(msg)
                    ? 'bg-primary-500 text-white rounded-br-sm'
                    : 'bg-white border border-default text-default rounded-bl-sm shadow-sm',
                  isRecalled(msg) ? 'opacity-60 line-through' : '',
                ]"
              >
                <!-- 用户消息：文本（人工客服消息显示发送者姓名并去掉 [人工客服] 前缀） -->
                <template v-if="msg.role === 'user' && msg.content && !hasUserAttachment(msg)">
                  <div
                    v-if="msg.metadata?.source === 'servicer' && servicerSenderName(msg)"
                    class="text-xs opacity-70 mb-1"
                  >
                    {{ $t('saasChannel.externalCustomerService.message.servicerSender', { name: servicerSenderName(msg) }) }}
                  </div>
                  <div class="whitespace-pre-wrap">
                    {{ msg.metadata?.source === 'servicer' ? servicerMessageText(msg) : msg.content }}
                  </div>
                </template>
                <!-- 用户消息：附件 -->
                <template v-if="msg.role === 'user' && hasUserAttachment(msg)">
                  <!-- 合并后的文本内容：只显示一次（避免每个语音附件都重复渲染） -->
                  <div
                    v-if="msg.content && msg.content !== '[语音消息]' && hasUserVoice(msg)"
                    class="text-xs opacity-80 mb-2 whitespace-pre-wrap"
                  >
                    {{ msg.content }}
                  </div>
                  <!-- 语音：自定义播放按钮（AMR 需前端解码，浏览器原生 <audio> 不支持），横向排列 -->
                  <div v-if="hasUserVoice(msg)" class="flex flex-wrap gap-2">
                    <button
                      v-for="att in getUserVoiceAttachments(msg)"
                      :key="att.media_id"
                      type="button"
                      :disabled="amrPlayer.isLoading(att.media_id)"
                      class="inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-sm transition-colors disabled:opacity-60"
                      :class="amrPlayer.isPlaying(att.media_id)
                        ? 'bg-primary-500 text-white hover:bg-primary-600'
                        : 'bg-gray-100 text-default hover:bg-gray-200'"
                      @click="onPlayVoice(att)"
                    >
                      <span v-if="amrPlayer.isLoading(att.media_id)">{{ $t('saasChannel.externalCustomerService.message.voiceLoading') }}</span>
                      <template v-else>
                        <span class="text-base leading-none">{{ amrPlayer.isPlaying(att.media_id) ? '⏸' : '▶' }}</span>
                        <span>{{ amrPlayer.isPlaying(att.media_id) ? $t('saasChannel.externalCustomerService.message.playing') : $t('saasChannel.externalCustomerService.message.tapToPlay') }}</span>
                        <span v-if="att.duration" class="text-xs opacity-80">{{ att.duration }}"</span>
                      </template>
                    </button>
                  </div>
                  <!-- 图片：预览 -->
                  <template v-for="att in getUserAttachments(msg)" :key="'img-' + att.media_id">
                    <div v-if="att.type === 'image'" class="space-y-1">
                      <img :src="getAttachmentDownloadUrl(att)" class="max-w-[240px] max-h-[240px] rounded-lg cursor-pointer" @click="previewImage(getAttachmentDownloadUrl(att))" :alt="$t('saasChannel.externalCustomerService.message.userImageAlt')" />
                      <div class="text-xs opacity-80">{{ att.file_name }} · {{ formatFileSize(att.file_size) }}</div>
                    </div>
                  </template>
                  <!-- 视频：播放器 -->
                  <template v-for="att in getUserAttachments(msg)" :key="'vid-' + att.media_id">
                    <div v-if="att.type === 'video'" class="space-y-1">
                      <video controls :src="getAttachmentDownloadUrl(att)" class="max-w-[320px] max-h-[240px] rounded-lg" preload="metadata"></video>
                      <div class="text-xs opacity-80">{{ att.file_name }} · {{ formatFileSize(att.file_size) }}</div>
                    </div>
                  </template>
                  <!-- 文件：下载卡片 -->
                  <template v-for="att in getUserAttachments(msg)" :key="'file-' + att.media_id">
                    <div v-if="att.type === 'file'" class="mt-3">
                      <AttachmentCard :attachment="att" :download-url="getAttachmentDownloadUrl(att)" />
                    </div>
                  </template>
                </template>
                <!-- 用户消息：无内容也无附件 -->
                <template v-if="msg.role === 'user' && !msg.content && !hasUserAttachment(msg)">
                  <div class="text-xs opacity-80 italic">{{ $t('saasChannel.externalCustomerService.message.nonTextMessage') }}</div>
                </template>
                <!-- AI 消息：文本 -->
                <template v-if="msg.role === 'assistant' && msg.content">
                  <div class="whitespace-pre-wrap">{{ msg.content }}</div>
                </template>
                <!-- AI 消息：图片（ImageRef，如顾问二维码），点击放大 -->
                <div v-if="msg.role === 'assistant' && getAssistantImages(msg).length > 0" class="mt-2 flex flex-wrap gap-2">
                  <img
                    v-for="img in getAssistantImages(msg)"
                    :key="img.file_id"
                    :src="inlineFileUrl(img.file_id)"
                    :alt="img.display_name || $t('saasChannel.externalCustomerService.message.imageAlt')"
                    loading="lazy"
                    class="max-w-[240px] max-h-[240px] rounded-lg cursor-pointer border border-default"
                    @click="previewImage(inlineFileUrl(img.file_id))"
                  />
                </div>
                <!-- AI 消息：可下载文件 -->
                <div v-if="msg.role === 'assistant' && getDownloadableFiles(msg).length > 0" class="mt-3 flex flex-wrap gap-2">
                  <DownloadFileCard
                    v-for="file in getDownloadableFiles(msg)"
                    :key="file.file_id"
                    :file="file"
                  />
                </div>
              </div>
              <div class="text-xs text-muted mt-1 px-1">
                {{ formatTime(msg.created_at) }}
              </div>
              </template>
            </div>
          </div>
        </div>

        <!-- 消息分页 -->
        <div v-if="selectedUserId" class="p-3 border-t border-default bg-surface">
          <BasePagination
            :total="messageTotal"
            v-model:current-page="messagePage"
            :page-size="messagePageSize"
            :show-size-changer="false"
          />
        </div>
      </div>

      <!-- 附件预览面板：点击 DownloadFileCard 中的 PDF/HTML/图片/Markdown 会触发 -->
      <Transition name="slide">
        <div
          v-if="isPreviewOpen"
          class="absolute inset-y-0 right-0 z-50 w-full md:static md:w-auto md:z-auto md:flex-shrink-0"
        >
          <AttachmentPreviewPanel
            :attachment="previewAttachment"
            @close="closePreview"
          />
        </div>
      </Transition>
    </div>

    <!-- Tab2：引流统计 -->
    <div v-show="activeTab === 'stats'" class="flex-1 overflow-y-auto p-6 bg-canvas">
      <div v-if="statsLoading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>
      <template v-else>
        <!-- 日期段选择 -->
        <div class="flex flex-wrap items-center gap-4 mb-6 bg-surface border border-default rounded-lg p-4">
          <div class="flex gap-2">
            <BaseButton
              v-for="p in rangePresets"
              :key="p.key"
              :intent="activeRange === p.key ? 'primary' : 'ghost'"
              size="sm"
              @click="selectRange(p.key)"
            >
              {{ p.label }}
            </BaseButton>
          </div>
          <div v-if="activeRange === 'custom'" class="flex items-center gap-2">
            <input
              type="date"
              v-model="customStartDate"
              class="block h-8 px-2 rounded-lg border border-default bg-surface text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500"
            />
            <span class="text-muted text-sm">{{ $t('saasChannel.externalCustomerService.dateRange.separator') }}</span>
            <input
              type="date"
              v-model="customEndDate"
              class="block h-8 px-2 rounded-lg border border-default bg-surface text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500"
            />
            <BaseButton size="sm" @click="applyCustomRange">{{ $t('saasChannel.externalCustomerService.dateRange.query') }}</BaseButton>
          </div>
          <span class="ml-auto text-xs text-muted">{{ $t('saasChannel.externalCustomerService.stats.filterBasis') }}</span>
        </div>

        <!-- 统计卡片 -->
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-6">
          <div class="bg-surface border border-default rounded-lg p-5">
            <div class="text-muted text-sm">{{ $t('saasChannel.externalCustomerService.stats.totalReferrals') }}</div>
            <div class="text-3xl font-bold text-default mt-1">{{ stats.total_referrals ?? 0 }}</div>
          </div>
          <div class="bg-surface border border-default rounded-lg p-5">
            <div class="text-muted text-sm">{{ $t('saasChannel.externalCustomerService.stats.totalMessages') }}</div>
            <div class="text-3xl font-bold text-default mt-1">{{ stats.total_messages ?? 0 }}</div>
          </div>
        </div>

        <!-- 员工维度表格 -->
        <div class="bg-surface border border-default rounded-lg">
          <div class="px-5 py-3 border-b border-default font-medium text-default">{{ $t('saasChannel.externalCustomerService.stats.staffStatsTitle') }}</div>
          <div class="table-scroll-wrapper">
            <BaseTable :columns="referrerColumns" :data="stats.referrers || []" row-key="referrer_user_id">
              <template #referrer_name="{ row }">
                <span>{{ row.referrer_name || $t('saasChannel.externalCustomerService.stats.deletedStaff') }}</span>
              </template>
              <template #referral_count="{ row }">
                <BaseButton intent="ghost" size="sm" @click="drillIntoReferrer(row)">{{ row.referral_count }}</BaseButton>
              </template>
              <template #ratio="{ row }">{{ formatRatio(row.ratio) }}</template>
              <template #empty>{{ $t('common.state.empty') }}</template>
            </BaseTable>
          </div>
        </div>
      </template>
    </div>

    <!-- Tab3：留资线索 -->
    <div v-show="activeTab === 'leads'" class="flex-1 overflow-y-auto p-6 bg-canvas">
      <div v-if="leadsLoading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>
      <template v-else>
        <!-- 日期段选择 -->
        <div class="flex flex-wrap items-center gap-4 mb-6 bg-surface border border-default rounded-lg p-4">
          <div class="flex gap-2">
            <BaseButton
              v-for="p in rangePresets"
              :key="p.key"
              :intent="leadActiveRange === p.key ? 'primary' : 'ghost'"
              size="sm"
              @click="selectLeadRange(p.key)"
            >
              {{ p.label }}
            </BaseButton>
          </div>
          <div v-if="leadActiveRange === 'custom'" class="flex items-center gap-2">
            <input
              type="date"
              v-model="leadCustomStartDate"
              class="block h-8 px-2 rounded-lg border border-default bg-surface text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500"
            />
            <span class="text-muted text-sm">{{ $t('saasChannel.externalCustomerService.dateRange.separator') }}</span>
            <input
              type="date"
              v-model="leadCustomEndDate"
              class="block h-8 px-2 rounded-lg border border-default bg-surface text-sm text-default focus:outline-none focus:ring-2 focus:ring-primary-500"
            />
            <BaseButton size="sm" @click="applyLeadCustomRange">{{ $t('saasChannel.externalCustomerService.dateRange.query') }}</BaseButton>
          </div>
          <span class="ml-auto text-xs text-muted">{{ $t('saasChannel.externalCustomerService.leads.filterBasis') }}</span>
        </div>

        <!-- 统计卡片 -->
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-6">
          <div class="bg-surface border border-default rounded-lg p-5">
            <div class="text-muted text-sm">{{ $t('saasChannel.externalCustomerService.leads.totalLeads') }}</div>
            <div class="text-3xl font-bold text-default mt-1">{{ leadStats.total_leads ?? 0 }}</div>
          </div>
          <div
            v-for="m in leadStats.by_contact_method || []"
            :key="m.contact_method"
            class="bg-surface border border-default rounded-lg p-5"
          >
            <div class="text-muted text-sm">{{ getMethodLabel(m.contact_method) }}</div>
            <div class="text-3xl font-bold text-default mt-1">{{ m.count }}</div>
            <div class="text-xs text-muted mt-1">{{ $t('saasChannel.externalCustomerService.leads.ratioLabel', { value: formatRatio(m.ratio) }) }}</div>
          </div>
        </div>

        <!-- 按客服账号统计 -->
        <div class="bg-surface border border-default rounded-lg mb-6">
          <div class="px-5 py-3 border-b border-default font-medium text-default">{{ $t('saasChannel.externalCustomerService.leads.byKfAccountTitle') }}</div>
          <div class="table-scroll-wrapper">
            <BaseTable :columns="leadKfColumns" :data="leadStats.by_kf_account || []" row-key="channel_chat_id">
              <template #kf_account_name="{ row }">
                <span>{{ row.kf_account_name || row.channel_chat_id || '-' }}</span>
              </template>
              <template #ratio="{ row }">{{ formatRatio(row.ratio) }}</template>
              <template #empty>{{ $t('common.state.empty') }}</template>
            </BaseTable>
          </div>
        </div>

        <!-- 线索列表 -->
        <div class="bg-surface border border-default rounded-lg">
          <div class="px-5 py-3 border-b border-default flex flex-wrap items-center gap-3">
            <span class="font-medium text-default">{{ $t('saasChannel.externalCustomerService.tabs.leads') }}</span>
            <div class="ml-auto flex items-center gap-2">
              <BaseSelect v-model="leadKfFilter" size="sm" class="w-40">
                <option value="">{{ $t('saasChannel.externalCustomerService.chat.allKfAccounts') }}</option>
                <option v-for="kf in kfAccounts" :key="kf.open_kfid" :value="kf.open_kfid">{{ kf.name }}</option>
              </BaseSelect>
              <BaseSelect v-model="leadStageFilter" size="sm" class="w-32">
                <option value="">{{ $t('saasChannel.externalCustomerService.leads.allStages') }}</option>
                <option v-for="(s, key) in leadStageOptions" :key="key" :value="key">{{ s.label }}</option>
              </BaseSelect>
            </div>
          </div>
          <div class="table-scroll-wrapper">
            <BaseTable :columns="leadColumns" :data="leadList" row-key="lead_id">
              <template #seq="{ index }">{{ seqNumber(index) }}</template>
              <template #contact_method="{ row }">
                <BaseBadge :intent="row.contact_method === 'qr' ? 'info' : 'neutral'">{{ getMethodLabel(row.contact_method) }}</BaseBadge>
              </template>
              <template #phone="{ row }">
                <span class="block truncate" :class="formatLeadContact(row) === '—' ? 'text-muted' : ''">{{ formatLeadContact(row) }}</span>
              </template>
              <template #intent_level="{ row }">
                <BaseBadge :intent="getIntentInfo(row.intent_level).intent">{{ getIntentInfo(row.intent_level).label }}</BaseBadge>
              </template>
              <template #stage="{ row }">
                <BaseBadge :intent="getStageInfo(row.stage).intent">{{ getStageInfo(row.stage).label }}</BaseBadge>
              </template>
              <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
              <template #actions="{ row }">
                <BaseButton intent="ghost" size="sm" @click="openLeadDetail(row)">{{ $t('common.button.detail') }}</BaseButton>
              </template>
              <template #empty>{{ $t('saasChannel.externalCustomerService.leads.emptyLeads') }}</template>
            </BaseTable>
          </div>
          <div class="p-3 border-t border-default">
            <BasePagination
              :total="leadTotal"
              v-model:current-page="leadPage"
              :page-size="leadPageSize"
              :show-size-changer="false"
            />
          </div>
        </div>
      </template>
    </div>

    <!-- 留资线索详情弹框 -->
    <BaseModal v-model="leadDetailOpen" :title="$t('saasChannel.externalCustomerService.leadDetail.title')" size="md">
      <div v-if="leadDetail" class="space-y-3 text-sm">
        <div class="grid grid-cols-2 gap-4">
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.contactName') }}</div>
            <div class="text-default">{{ leadDetail.contact_name || '-' }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.contactInfo') }}</div>
            <div class="text-default break-all whitespace-normal">{{ formatLeadContact(leadDetail) }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.contactMethod') }}</div>
            <div class="text-default">{{ getMethodLabel(leadDetail.contact_method) }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.stage') }}</div>
            <div class="text-default">{{ getStageInfo(leadDetail.stage).label }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.kfAccount') }}</div>
            <div class="text-default">{{ leadDetail.kf_account_name || '-' }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.assignee') }}</div>
            <div class="text-default">{{ leadDetail.assignee_name || '-' }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.leadDetail.intentLevel') }}</div>
            <div class="flex items-center gap-2">
              <BaseBadge :intent="getIntentInfo(leadDetail.intent_level).intent">{{ getIntentInfo(leadDetail.intent_level).label }}</BaseBadge>
            </div>
            <div v-if="leadDetail.intent_reason" class="text-muted text-xs mt-1">{{ leadDetail.intent_reason }}</div>
          </div>
          <div>
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.leadDetail.humanOwner') }}</div>
            <div class="text-default">{{ formatServicer(leadDetail) }}</div>
            <div v-if="leadDetail.last_human_transfer_at" class="text-muted text-xs mt-1">{{ $t('saasChannel.externalCustomerService.leadDetail.transferTime', { time: formatDate(leadDetail.last_human_transfer_at) }) }}</div>
          </div>
          <div class="col-span-2">
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.fields.leadTime') }}</div>
            <div class="text-default">{{ formatDate(leadDetail.created_at) }}</div>
          </div>
          <div class="col-span-2">
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.leadDetail.demandSummary') }}</div>
            <div class="text-default whitespace-pre-wrap">{{ leadDetail.demand_summary || '-' }}</div>
          </div>
          <div class="col-span-2">
            <div class="text-muted text-xs mb-1">{{ $t('saasChannel.externalCustomerService.leadDetail.customerDemand') }}</div>
            <div v-if="formatDemandPoints(leadDetail.demand_points).length" class="space-y-1">
              <div v-for="(p, i) in formatDemandPoints(leadDetail.demand_points)" :key="i" class="text-default flex gap-2">
                <span class="text-muted">{{ i + 1 }}.</span>
                <span>{{ p }}</span>
              </div>
            </div>
            <div v-else class="text-muted">{{ $t('saasChannel.externalCustomerService.leadDetail.demandEmpty') }}</div>
          </div>
          <div class="col-span-2 flex items-center gap-2 pt-3 border-t border-default">
            <span class="text-muted text-xs">{{ $t('saasChannel.externalCustomerService.leadDetail.updateStage') }}</span>
            <BaseSelect v-model="leadDetailStage" size="sm" class="w-32">
              <option v-for="(s, key) in leadStageOptions" :key="key" :value="key">{{ s.label }}</option>
            </BaseSelect>
            <BaseButton size="sm" :disabled="savingLeadStage" @click="saveLeadStage">{{ $t('common.button.save') }}</BaseButton>
          </div>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="leadDetailOpen = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch, nextTick, inject } from 'vue'
import AppHeader from '@/components/AppHeader.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import DownloadFileCard from '@/components/DownloadFileCard.vue'
import AttachmentPreviewPanel from '@/components/AttachmentPreviewPanel.vue'
import { listExternalUsers, getUserSessions, getSessionMessages, getReferralStats, listKfAccounts, getLeadStats, listLeads, getLeadDetail, updateLeadStage } from '@/api/externalCustomers'
import { listExternalSystems, openExternalSystem } from '@/api/externalSystems'
import type { ExternalSystem } from '@/api/externalSystems'
import AttachmentCard from './AttachmentCard.vue'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { useAmrPlayer } from '@/composables/useAmrPlayer'
// import { getUserSourceInfo } from '@/api/enums'
import { formatFileSize, inlineFileUrl } from '@/utils/file'
import type { DownloadableFile } from '@/types'
import { useToast } from 'vue-toastification'
import { useAttachmentPreview } from '@/composables/useAttachmentPreview'
import { useI18n } from 'vue-i18n'

const toast = useToast()
const { t } = useI18n()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, init, isInitialized, logout: tenantLogout } = useTenantAuth()
const amrPlayer = useAmrPlayer()
const { previewAttachment, isPreviewOpen, closePreview } = useAttachmentPreview()
const toggleSidebarFn = inject<() => void>('toggleSidebar')
const messageContainerRef = ref<HTMLElement | null>(null)

// 外部系统入口（右上角打开按钮，租户文档 sso 配置驱动，无声明的租户不显示）
const externalSystems = ref<ExternalSystem[]>([])
const openingSystemId = ref('')

async function handleOpenExternalSystem(sys: ExternalSystem) {
  openingSystemId.value = sys.system_id
  try {
    const result = await openExternalSystem(sys)
    if (!result.ok && result.message) {
      toast.warning(result.message)
    }
  } catch (e) {
    toast.error((e as Error).message || t('saasChannel.externalCustomerService.errors.openSystemFailed'))
  } finally {
    openingSystemId.value = ''
  }
}

onMounted(async () => {
  try {
    externalSystems.value = await listExternalSystems()
  } catch {
    // 列表获取失败不影响页面主功能，静默降级（不显示按钮）
  }
})

// 响应式状态
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => {
  return tenantAdmin.value ? {
    user_id: tenantAdmin.value.user_id,
    username: tenantAdmin.value.username,
    phone: tenantAdmin.value.phone
  } : null
})

// 顶部 Tab 切换
// 有外部系统入口（CRM 按钮来自 API 文档 sso 配置）时，留资线索 tab 与其功能重复，隐藏
const tabs = computed(() => {
  const allTabs = [
    { key: 'chat', label: t('saasChannel.externalCustomerService.tabs.chat') },
    { key: 'stats', label: t('saasChannel.externalCustomerService.tabs.stats') },
    { key: 'leads', label: t('saasChannel.externalCustomerService.tabs.leads') },
  ]
  return externalSystems.value.length > 0 ? allTabs.filter(tab => tab.key !== 'leads') : allTabs
})
const activeTab = ref<'chat' | 'stats' | 'leads'>('chat')

// 外部系统按钮晚于用户点击加载完成时，若停在留资线索 tab 则回到对话记录
watch(externalSystems, (list) => {
  if (list.length > 0 && activeTab.value === 'leads') {
    switchTab('chat')
  }
})

// 引流统计（Tab2）
const stats = ref<{ total_referrals: number; total_messages: number; referrers: any[] }>({ total_referrals: 0, total_messages: 0, referrers: [] })
const statsLoading = ref(false)
const activeRange = ref<'today' | 'yesterday' | '7d' | '30d' | 'custom'>('30d')
const customStartDate = ref('')
const customEndDate = ref('')
const rangePresets = computed(() => [
  { key: 'today', label: t('saasChannel.externalCustomerService.dateRange.today') },
  { key: 'yesterday', label: t('saasChannel.externalCustomerService.dateRange.yesterday') },
  { key: '7d', label: t('saasChannel.externalCustomerService.dateRange.last7Days') },
  { key: '30d', label: t('saasChannel.externalCustomerService.dateRange.last30Days') },
  { key: 'custom', label: t('saasChannel.externalCustomerService.dateRange.custom') },
])
const referrerColumns = computed(() => [
  { key: 'referrer_name', label: t('saasChannel.externalCustomerService.columns.staff'), tooltip: (row: any) => row.referrer_name || t('saasChannel.externalCustomerService.stats.deletedStaff') },
  { key: 'referral_count', label: t('saasChannel.externalCustomerService.columns.referralCount') },
  { key: 'ratio', label: t('saasChannel.externalCustomerService.columns.ratio') },
])

// 引流员工筛选（Tab1 客户列表按员工过滤，来自引流统计下钻）
const referrerFilterUserId = ref('')
const referrerFilterName = ref('')
// 下钻时快照引流统计 Tab 当前选中的日期段（引流日期过滤，与统计口径一致）
const referrerFilterStartDate = ref('')
const referrerFilterEndDate = ref('')
const referrerFilterRangeText = computed(() => {
  if (!referrerFilterStartDate.value) return t('saasChannel.externalCustomerService.chat.allTime')
  if (referrerFilterStartDate.value === referrerFilterEndDate.value) return referrerFilterStartDate.value
  return `${referrerFilterStartDate.value} ~ ${referrerFilterEndDate.value}`
})

// 搜索条件
const searchUsername = ref('')

// 客服账号筛选（下拉框）：管理员可见全部，普通用户由后端只返回自己负责的账号
const kfAccounts = ref<Array<{ open_kfid: string; name: string }>>([])
const selectedKfId = ref('')

// 客户列表
const userList = ref<any[]>([])
const userTotal = ref(0)
const userPage = ref(1)
const userPageSize = ref(20)
const loadingUsers = ref(false)

// 消息列表
const messageList = ref<any[]>([])
const messageTotal = ref(0)
const messagePage = ref(1)
const messagePageSize = ref(50)
const loadingMessages = ref(false)

// 过滤掉智能体中间消息（tool 角色、内容为空且仅含 tool_calls 的 assistant），只展示对用户可见的对话
const visibleMessages = computed(() =>
  messageList.value.filter(msg => {
    if (msg.role === 'tool') return false
    if (msg.role === 'assistant' && !msg.content) return false
    return true
  }),
)

// 系统提示条文案：转人工标记显示简洁提示，其余去掉内容开头的 [xxx] 标记前缀
function systemHintText(msg: any): string {
  if (msg.metadata?.kind === 'transfer_to_human_marker') {
    return t('saasChannel.externalCustomerService.message.transferredToHuman')
  }
  return String(msg.content || '').replace(/^\[[^\]]*\]\s*/, '')
}

// 人工客服发送者姓名：优先企微通讯录姓名，历史消息无姓名时降级显示 userid
function servicerSenderName(msg: any): string {
  return msg.metadata?.servicer_name || msg.metadata?.servicer_userid || ''
}

// 人工客服消息内容：去掉落库时的 [人工客服] 前缀（发送者由独立标签展示）
function servicerMessageText(msg: any): string {
  return String(msg.content || '').replace(/^\[[^\]]*\]\s*/, '')
}

// 人工客服发的消息落库时 role 为 user（metadata.source === 'servicer'），但人工客服与 AI 客服同属客服侧，应显示在左侧
function isUserSide(msg: any): boolean {
  return msg.role === 'user' && msg.metadata?.source !== 'servicer'
}

// 撤回状态判断
// - 整条撤回：is_recalled === true
// - 部分撤回：metadata.recalled_part_msgids 非空（合并消息部分段被撤回，content 已重建）
const isRecalled = (msg: any) => msg.is_recalled === true
const isPartiallyRecalled = (msg: any) => {
  const recalled = msg.metadata?.recalled_part_msgids
  return Array.isArray(recalled) && recalled.length > 0
}

// 会话列表
const sessionList = ref<any[]>([])
const selectedSessionId = ref('')

// 选中状态（组合粒度：客户 × 渠道类型 × 客服账号）
const selectedUserId = ref('')
const selectedChannelChatId = ref('')
const selectedChannelType = ref('')
const selectedUser = ref<any>(null)

// 默认头像
const defaultAvatar = 'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSIxMjAiIGhlaWdodD0iMTIwIiB2aWV3Qm94PSIwIDAgMTIwIDEyMCI+PGNpcmNsZSBjeD0iNjAiIGN5PSI2MCIgcj0iNjAiIGZpbGw9IiMwN0MxNjAiLz48Y2lyY2xlIGN4PSI2MCIgY3k9IjQ0IiByPSIxNiIgZmlsbD0iI2ZmZiIvPjxlbGxpcHNlIGN4PSI2MCIgY3k9Ijg2IiByeD0iMjgiIHJ5PSIyMiIgZmlsbD0iI2ZmZiIvPjwvc3ZnPg=='

// 方法
function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}

async function handleLogout() {
  await tenantLogout()
  const tenantRoot = window.location.pathname.match(/^\/t\/[^/]+/)?.[0]
  window.location.href = tenantRoot ? `${tenantRoot}/login` : '/portal/login'
}

async function handleSearch() {
  userPage.value = 1
  await loadUsers()
}

async function loadUsers() {
  loadingUsers.value = true
  try {
    const res = await listExternalUsers({
      username: searchUsername.value || undefined,
      referrer_user_id: referrerFilterUserId.value || undefined,
      referral_start_date: referrerFilterStartDate.value || undefined,
      referral_end_date: referrerFilterEndDate.value || undefined,
      channel_chat_id: selectedKfId.value || undefined,
      page: userPage.value,
      page_size: userPageSize.value,
    })
    if (res.success) {
      userList.value = res.users || []
      userTotal.value = res.total || 0

      // 默认选中第一个客户
      if (userList.value.length > 0 && !selectedUserId.value) {
        await selectUser(userList.value[0])
      }
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadCustomersFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadCustomersFailed'))
  } finally {
    loadingUsers.value = false
  }
}

async function loadKfAccounts() {
  try {
    const res = await listKfAccounts()
    if (res.success) {
      kfAccounts.value = res.kf_accounts || []
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadKfAccountsFailed'))
  }
}

// 判断列表行是否为当前选中的组合（客户 × 渠道 × 客服账号 三元匹配）
function isSelectedCombo(user: any): boolean {
  return (
    selectedUserId.value === user.user_id &&
    selectedChannelChatId.value === (user.channel_chat_id || '') &&
    selectedChannelType.value === (user.channel_type || '')
  )
}

async function selectUser(user: any) {
  selectedUserId.value = user.user_id
  selectedChannelChatId.value = user.channel_chat_id || ''
  selectedChannelType.value = user.channel_type || ''
  selectedUser.value = user
  messageList.value = []
  messageTotal.value = 0
  messagePage.value = 1
  sessionList.value = []
  selectedSessionId.value = ''
  amrPlayer.stopAll()
  await loadUserSessions()
}

async function loadUserSessions() {
  if (!selectedUserId.value) return
  try {
    // 组合粒度：仅 wecom_kf 按客服账号（channel_chat_id）拆分过滤；
    // 其它渠道组合为「客户 × 渠道」折叠行，channel_chat_id 不传，避免 NULL-or-empty
    // 过滤漏掉非空 channel_chat_id 的会话。
    const isKfCombo = selectedChannelType.value === 'wecom_kf'
    const res = await getUserSessions({
      user_id: selectedUserId.value,
      channel_type: selectedChannelType.value || undefined,
      channel_chat_id: isKfCombo ? selectedChannelChatId.value : undefined,
      page: 1,
      page_size: 100,
    })
    if (res.success) {
      sessionList.value = res.sessions || []
      // 默认选中第一个会话
      if (sessionList.value.length > 0) {
        selectedSessionId.value = sessionList.value[0].session_id
        await loadSessionMessages()
      }
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadSessionsFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadSessionsFailed'))
  }
}

async function loadSessionMessages() {
  if (!selectedSessionId.value) return
  loadingMessages.value = true
  try {
    const res = await getSessionMessages({
      session_id: selectedSessionId.value,
      page: messagePage.value,
      page_size: messagePageSize.value,
    })
    if (res.success) {
      messageList.value = res.messages || []
      messageTotal.value = res.total || 0
      // 滚动到顶部
      nextTick(() => {
        if (messageContainerRef.value) {
          messageContainerRef.value.scrollTop = 0
        }
      })
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadMessagesFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadMessagesFailed'))
  } finally {
    loadingMessages.value = false
  }
}

// ==================== 引流统计（Tab2） ====================

function switchTab(key: string) {
  activeTab.value = key as 'chat' | 'stats' | 'leads'
  if (key === 'stats') {
    loadReferralStats()
  } else if (key === 'leads') {
    loadLeadStats()
    loadLeads()
  }
}

function dateStr(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function computeRangeDates(key: 'today' | 'yesterday' | '7d' | '30d') {
  const today = new Date()
  const start = new Date(today)
  if (key === 'today') return { start_date: dateStr(today), end_date: dateStr(today) }
  if (key === 'yesterday') {
    start.setDate(today.getDate() - 1)
    return { start_date: dateStr(start), end_date: dateStr(start) }
  }
  if (key === '7d') start.setDate(today.getDate() - 6)
  else start.setDate(today.getDate() - 29)
  return { start_date: dateStr(start), end_date: dateStr(today) }
}

function selectRange(key: string) {
  activeRange.value = key as 'today' | 'yesterday' | '7d' | '30d' | 'custom'
  if (key === 'custom') return
  loadReferralStats()
}

function applyCustomRange() {
  if (!customStartDate.value || !customEndDate.value) {
    toast.error(t('saasChannel.externalCustomerService.errors.selectDates'))
    return
  }
  if (customStartDate.value > customEndDate.value) {
    toast.error(t('saasChannel.externalCustomerService.errors.startDateAfterEnd'))
    return
  }
  loadReferralStats()
}

async function loadReferralStats() {
  statsLoading.value = true
  try {
    let params: { start_date?: string; end_date?: string } = {}
    if (activeRange.value === 'custom') {
      params = { start_date: customStartDate.value || undefined, end_date: customEndDate.value || undefined }
    } else {
      params = computeRangeDates(activeRange.value)
    }
    const res = await getReferralStats(params)
    if (res.success) {
      stats.value = {
        total_referrals: res.total_referrals || 0,
        total_messages: res.total_messages || 0,
        referrers: res.referrers || [],
      }
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadReferralStatsFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadReferralStatsFailed'))
  } finally {
    statsLoading.value = false
  }
}

function formatRatio(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined) return '-'
  return `${ratio}%`
}

// 下钻：点击员工行 → 切回客户对话记录 Tab，客户列表按该员工 + 当前日期段过滤
function drillIntoReferrer(row: any) {
  referrerFilterUserId.value = row.referrer_user_id || ''
  referrerFilterName.value = row.referrer_name || t('saasChannel.externalCustomerService.stats.unnamedStaff')
  // 快照引流统计 Tab 当前选中的日期段，保证下钻数字与列表条数一致
  if (activeRange.value === 'custom') {
    referrerFilterStartDate.value = customStartDate.value || ''
    referrerFilterEndDate.value = customEndDate.value || ''
  } else {
    const range = computeRangeDates(activeRange.value)
    referrerFilterStartDate.value = range.start_date
    referrerFilterEndDate.value = range.end_date
  }
  userPage.value = 1
  selectedUserId.value = ''
  selectedChannelChatId.value = ''
  selectedChannelType.value = ''
  selectedUser.value = null
  sessionList.value = []
  selectedSessionId.value = ''
  messageList.value = []
  messageTotal.value = 0
  messagePage.value = 1
  activeTab.value = 'chat'
  loadUsers()
}

function clearReferrerFilter() {
  referrerFilterUserId.value = ''
  referrerFilterName.value = ''
  referrerFilterStartDate.value = ''
  referrerFilterEndDate.value = ''
  userPage.value = 1
  loadUsers()
}

// ==================== 留资线索（Tab3） ====================

// 留资方式与阶段展示映射（与后端 LEAD_STAGES 保持一致）
const leadStageOptions = computed<Record<string, { label: string; intent: any }>>(() => ({
  new: { label: t('saasChannel.externalCustomerService.stage.new'), intent: 'info' },
  contacting: { label: t('saasChannel.externalCustomerService.stage.contacting'), intent: 'warning' },
  converted: { label: t('saasChannel.externalCustomerService.stage.converted'), intent: 'success' },
  abandoned: { label: t('saasChannel.externalCustomerService.stage.abandoned'), intent: 'neutral' },
}))
function getStageInfo(stage: string | null | undefined): { label: string; intent: any } {
  return leadStageOptions.value[stage || ''] || { label: stage || t('saasChannel.externalCustomerService.stage.unknown'), intent: 'neutral' }
}
function getMethodLabel(method: string | null | undefined): string {
  if (method === 'phone') return t('saasChannel.externalCustomerService.method.phone')
  if (method === 'landline') return t('saasChannel.externalCustomerService.method.landline')
  if (method === 'email') return t('saasChannel.externalCustomerService.method.email')
  if (method === 'qr') return t('saasChannel.externalCustomerService.method.qr')
  return method || '-'
}

// 其他联系方式（other_contact：[{type, value}]，后端已解密）
function otherContactTypeLabel(type: string | null | undefined): string {
  if (type === 'landline') return t('saasChannel.externalCustomerService.method.landline')
  if (type === 'email') return t('saasChannel.externalCustomerService.method.email')
  return type || ''
}
function formatOtherContacts(list: any): string {
  if (!Array.isArray(list) || list.length === 0) return ''
  return list
    .filter((c: any) => c?.value)
    .map((c: any) => t('saasChannel.externalCustomerService.format.contactItem', { label: otherContactTypeLabel(c?.type) || c?.type || '', value: c.value }))
    .join(t('saasChannel.externalCustomerService.format.contactJoin'))
}
function formatLeadContact(row: any): string {
  const parts: string[] = []
  if (row?.phone) parts.push(row.phone)
  const others = formatOtherContacts(row?.other_contact)
  if (others) parts.push(others)
  return parts.join(t('saasChannel.externalCustomerService.format.contactJoin')) || '—'
}

// 客户意向度展示映射（与后端 LeadIntentLevel 枚举保持一致，lead_refresh 分析回写）
const leadIntentOptions = computed<Record<string, { label: string; intent: any }>>(() => ({
  high: { label: t('saasChannel.externalCustomerService.intent.high'), intent: 'danger' },
  medium: { label: t('saasChannel.externalCustomerService.intent.medium'), intent: 'warning' },
  low: { label: t('saasChannel.externalCustomerService.intent.low'), intent: 'neutral' },
}))
function getIntentInfo(level: string | null | undefined): { label: string; intent: any } {
  return leadIntentOptions.value[level || ''] || { label: t('saasChannel.externalCustomerService.intent.notAnalyzed'), intent: 'neutral' }
}
function formatDemandPoints(points: any): string[] {
  if (!Array.isArray(points)) return []
  return points.filter((p) => typeof p === 'string' && p.trim())
}
function formatServicer(row: any): string {
  const name = row.servicer_name || ''
  const userid = row.transferred_to || ''
  if (name && userid) return t('saasChannel.externalCustomerService.format.servicerWithName', { name, userid })
  return name || userid || '-'
}

const leadsLoading = ref(false)
const leadStats = ref<{ total_leads: number; by_contact_method: any[]; by_kf_account: any[] }>({
  total_leads: 0,
  by_contact_method: [],
  by_kf_account: [],
})
const leadActiveRange = ref<'today' | 'yesterday' | '7d' | '30d' | 'custom'>('30d')
const leadCustomStartDate = ref('')
const leadCustomEndDate = ref('')
const leadKfFilter = ref('')
const leadStageFilter = ref('')

const leadList = ref<any[]>([])
const leadTotal = ref(0)
const leadPage = ref(1)
const leadPageSize = ref(20)

const leadDetail = ref<any>(null)
const leadDetailOpen = ref(false)
const leadDetailStage = ref('')

function leadRangeParams(): { start_date?: string; end_date?: string } {
  if (leadActiveRange.value === 'custom') {
    return { start_date: leadCustomStartDate.value || undefined, end_date: leadCustomEndDate.value || undefined }
  }
  return computeRangeDates(leadActiveRange.value)
}

function selectLeadRange(key: string) {
  leadActiveRange.value = key as 'today' | 'yesterday' | '7d' | '30d' | 'custom'
  if (key === 'custom') return
  leadPage.value = 1
  loadLeadStats()
  loadLeads()
}

function applyLeadCustomRange() {
  if (!leadCustomStartDate.value || !leadCustomEndDate.value) {
    toast.error(t('saasChannel.externalCustomerService.errors.selectDates'))
    return
  }
  if (leadCustomStartDate.value > leadCustomEndDate.value) {
    toast.error(t('saasChannel.externalCustomerService.errors.startDateAfterEnd'))
    return
  }
  leadPage.value = 1
  loadLeadStats()
  loadLeads()
}

async function loadLeadStats() {
  try {
    const res = await getLeadStats(leadRangeParams())
    if (res.success) {
      leadStats.value = {
        total_leads: res.total_leads || 0,
        by_contact_method: res.by_contact_method || [],
        by_kf_account: res.by_kf_account || [],
      }
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadLeadStatsFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadLeadStatsFailed'))
  }
}

async function loadLeads() {
  leadsLoading.value = true
  try {
    const res = await listLeads({
      ...leadRangeParams(),
      channel_chat_id: leadKfFilter.value || undefined,
      stage: leadStageFilter.value || undefined,
      page: leadPage.value,
      page_size: leadPageSize.value,
    })
    if (res.success) {
      leadList.value = res.leads || []
      leadTotal.value = res.total || 0
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadLeadsFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadLeadsFailed'))
  } finally {
    leadsLoading.value = false
  }
}

function seqNumber(index: number): number {
  return (leadPage.value - 1) * leadPageSize.value + index + 1
}

async function openLeadDetail(row: any) {
  try {
    const res = await getLeadDetail(row.lead_id)
    if (res.success) {
      leadDetail.value = res.lead
      leadDetailStage.value = res.lead?.stage || ''
      leadDetailOpen.value = true
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.loadLeadDetailFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.loadLeadDetailFailed'))
  }
}

const savingLeadStage = ref(false)
async function saveLeadStage() {
  if (savingLeadStage.value) return
  if (!leadDetail.value) return
  if (leadDetailStage.value === leadDetail.value.stage) return
  savingLeadStage.value = true
  try {
    const res = await updateLeadStage(leadDetail.value.lead_id, leadDetailStage.value)
    if (res.success) {
      toast.success(t('saasChannel.externalCustomerService.errors.stageUpdated'))
      leadDetailOpen.value = false
      loadLeads()
      loadLeadStats()
    } else {
      toast.error(res.message || t('saasChannel.externalCustomerService.errors.updateStageFailed'))
    }
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.externalCustomerService.errors.updateStageFailed'))
  } finally {
    savingLeadStage.value = false
  }
}

const leadColumns = computed(() => [
  { key: 'seq', label: t('common.table.seq'), width: '60px' },
  { key: 'contact_name', label: t('saasChannel.externalCustomerService.fields.contactName') },
  { key: 'phone', label: t('saasChannel.externalCustomerService.fields.contactInfo') },
  { key: 'contact_method', label: t('saasChannel.externalCustomerService.fields.contactMethod') },
  { key: 'kf_account_name', label: t('saasChannel.externalCustomerService.fields.kfAccount'), tooltip: (row: any) => row.kf_account_name || row.channel_chat_id || '-' },
  { key: 'assignee_name', label: t('saasChannel.externalCustomerService.fields.assignee'), tooltip: (row: any) => row.assignee_name || '-' },
  { key: 'intent_level', label: t('saasChannel.externalCustomerService.columns.intentLevel'), tooltip: (row: any) => row.intent_reason || '-' },
  { key: 'stage', label: t('saasChannel.externalCustomerService.fields.stage') },
  { key: 'created_at', label: t('saasChannel.externalCustomerService.fields.leadTime') },
  { key: 'actions', label: t('common.table.actions') },
])
const leadKfColumns = computed(() => [
  { key: 'kf_account_name', label: t('saasChannel.externalCustomerService.fields.kfAccount'), tooltip: (row: any) => row.kf_account_name || row.channel_chat_id || '-' },
  { key: 'count', label: t('saasChannel.externalCustomerService.columns.leadCount') },
  { key: 'ratio', label: t('saasChannel.externalCustomerService.columns.ratio') },
])

// 筛选变更 → 重置到第一页重新加载
watch([leadKfFilter, leadStageFilter], () => {
  leadPage.value = 1
  loadLeads()
})
watch(leadPage, () => loadLeads())

function formatDate(dateStr: string | null): string {
  if (!dateStr) return ''
  const date = new Date(dateStr)
  const datePart = date.toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  })
  const timePart = date.toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
  })
  return `${datePart} ${timePart}`
}

/**
 * 格式化会话日期区间
 *
 * 规则：
 *  - 同时有首次会话时间（first_session_at）与最近会话时间（last_session_at）：
 *      "[创建日期] ~ [更新日期]"
 *  - 只有最近会话时间：仅显示更新时间
 *  - 都没有：返回空字符串
 *
 * 后端 UserDB.list_external_users 在 channel_sessions 上做了 MIN(created_at) /
 * MAX(updated_at) 聚合，因此 first_session_at / last_session_at 字段含义即
 * "该用户最早一次渠道会话的创建时间"和"该用户最近一次渠道会话的更新时间"。
 */
function formatSessionDateRange(user: any): string {
  const first = user?.first_session_at
  const last = user?.last_session_at

  if (first && last) {
    return `${formatDate(first)} ~ ${formatDate(last)}`
  }
  if (last) {
    return formatDate(last)
  }
  if (first) {
    return formatDate(first)
  }
  return ''
}

function formatTime(timeStr: string | null): string {
  if (!timeStr) return ''
  const date = new Date(timeStr)
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

function getDownloadableFiles(msg: any): DownloadableFile[] {
  return msg?.metadata?.downloadableFiles || []
}

/**
 * 获取 AI 消息中的图片列表（ImageRef，如顾问二维码）
 */
function getAssistantImages(msg: any): any[] {
  return msg?.metadata?.images || []
}

/**
 * 获取用户消息的附件列表
 */
function getUserAttachments(msg: any): any[] {
  return msg?.attachments || []
}

/**
 * 判断用户消息是否有附件
 */
function hasUserAttachment(msg: any): boolean {
  return getUserAttachments(msg).length > 0
}

/**
 * 获取用户消息中的语音附件列表
 */
function getUserVoiceAttachments(msg: any): any[] {
  return getUserAttachments(msg).filter(att => att.type === 'voice')
}

/**
 * 判断用户消息是否包含语音附件
 */
function hasUserVoice(msg: any): boolean {
  return getUserVoiceAttachments(msg).length > 0
}

/**
 * 构建附件下载 URL
 */
function getAttachmentDownloadUrl(att: any): string {
  if (!att.local_path || !selectedSessionId.value) return ''
  // local_path 格式: data/attachments/{session_id}/{filename}
  const parts = att.local_path.split('/')
  const filename = parts[parts.length - 1]
  const params = new URLSearchParams({
    session_id: selectedSessionId.value,
    filename,
  })
  return `/api/saas/external-customers/attachments/download?${params.toString()}`
}

/**
 * 播放/暂停语音（前端解码 AMR）
 */
async function onPlayVoice(att: any) {
  const url = getAttachmentDownloadUrl(att)
  if (!url) return
  try {
    await amrPlayer.toggle(att.media_id, url)
  } catch (e: any) {
    toast.error(t('saasChannel.externalCustomerService.errors.voicePlayFailed', { message: e?.message || e }))
  }
}

/**
 * 图片预览（新窗口打开）
 */
function previewImage(url: string) {
  window.open(url, '_blank')
}

// 监听分页
watch(userPage, () => loadUsers())
watch(messagePage, () => {
  if (selectedSessionId.value) {
    loadSessionMessages()
  }
})

// 客服账号下拉框切换 → 重新加载客户列表
watch(selectedKfId, () => handleSearch())

// 初始化
onMounted(async () => {
  if (!isInitialized.value) {
    await init()
  }
  await loadKfAccounts()
  await loadUsers()
})
</script>

<style scoped>
.slide-enter-active,
.slide-leave-active {
  transition: all 0.3s ease;
}
.slide-enter-from,
.slide-leave-to {
  transform: translateX(100%);
  opacity: 0;
}
</style>
