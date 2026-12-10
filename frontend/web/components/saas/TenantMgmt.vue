<template>
  <div class="page-container">
    <AppHeader
      :title="$t('tenantMgmt.title')"
      :is-logged-in="isLoggedIn"
      :user="admin"
      @toggle-sidebar="handleToggleSidebar"
    />

    <div class="page-content">
      <!-- 搜索区 + 操作按钮区 -->
      <div class="page-toolbar">
        <div class="page-toolbar-left">
          <BaseInput
            v-model="searchInput"
            size="sm"
            :placeholder="$t('tenantMgmt.searchPlaceholder')"
            class="w-80"
            @keyup.enter="clientHandleSearch(searchInput)"
          />
          <BaseButton size="sm" @click="clientHandleSearch(searchInput)">{{ $t('common.button.search') }}</BaseButton>
        </div>
        <div class="page-toolbar-right">
          <BaseButton @click="openAddDialog">{{ $t('tenantMgmt.addTenant') }}</BaseButton>
        </div>
      </div>

      <!-- 待续费过滤提示条 -->
      <div
        v-if="renewalFilter"
        class="mb-2 flex items-center justify-between px-3 py-2 bg-warning-50 border border-warning-200 rounded-lg"
      >
        <span class="text-sm text-warning-700">{{ $t('tenantMgmt.renewalFilterTip') }}</span>
        <BaseButton intent="ghost" size="sm" @click="clearRenewalFilter">{{ $t('tenantMgmt.viewAllTenants') }}</BaseButton>
      </div>

      <!-- 表格 -->
      <div class="table-scroll-wrapper flex-1 min-h-0">
        <BaseTable :columns="columns" :data="displayTenants" row-key="tenant_id" table-fixed>
          <template #seq="{ index }">
            {{ seqNumber(index) }}
          </template>
          <template #tenant_id="{ row }">
            <span class="font-mono text-xs text-muted break-all whitespace-normal" :title="row.tenant_id">{{ row.tenant_id }}</span>
          </template>
          <template #tenant_code="{ row }">
            <a href="javascript:void(0)" @click="openEditDialog(row)" class="text-primary-600 hover:text-primary-700 hover:underline font-mono text-sm">
              {{ row.tenant_code || '-' }}
            </a>
          </template>
          <template #status="{ row }">
            <span
              :class="getStatusClass(row.status)"
              class="px-2 py-1 rounded-full text-xs font-medium"
            >
              {{ getStatusLabel(row.status) }}
            </span>
          </template>
          <template #tenant_type="{ row }">
            <span
              :class="getTenantTypeClass(row.tenant_type)"
              class="px-2 py-1 rounded-full text-xs font-medium"
            >
              {{ getTenantTypeLabel(row.tenant_type) }}
            </span>
          </template>
          <template #expire_at="{ row }">
            <span v-if="row.expire_at" :class="getExpireStatusClass(row.expire_at)" class="text-sm">
              {{ formatExpireDate(row.expire_at) }}
            </span>
            <span v-else class="text-sm text-muted">{{ $t('tenantMgmt.permanentValid') }}</span>
          </template>
          <template #agent_count="{ row }">
            <span v-if="row.agent_count > 0"
              class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-success-100 text-success-700">
              {{ $t('tenantMgmt.authorizedCount', { n: row.agent_count }) }}
            </span>
            <span v-else
              class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-danger-100 text-danger-700">
              {{ $t('tenantMgmt.unauthorized') }}
            </span>
          </template>
          <template #credit_balance="{ row }">
            <span
              :class="Number(row.credit_balance || 0) > 0 ? 'text-default' : 'text-muted'"
              class="text-sm tabular-nums"
              :title="$t('tenantMgmt.creditUnit', { n: formatCredit(row.credit_balance) })"
            >
              {{ formatCredit(row.credit_balance) }}
            </span>
          </template>
          <template #daily_avg_cost="{ row }">
            <span class="text-sm tabular-nums" :title="$t('tenantMgmt.creditPerDayUnit', { n: formatCredit(row.daily_avg_cost) })">
              {{ formatCredit(row.daily_avg_cost) }}
            </span>
          </template>
          <template #estimated_days_left="{ row }">
            <span :class="getDaysLeftClass(row.estimated_days_left)" class="text-sm tabular-nums">
              {{ formatEstimatedDays(row.estimated_days_left) }}
            </span>
          </template>
          <template #tenant_url="{ row }">
            <div class="flex items-center justify-center gap-2">
              <a :href="getTenantUrl(row.tenant_id)" target="_blank" :title="getTenantUrl(row.tenant_id)"
                class="text-primary-600 hover:text-primary-700 hover:underline text-sm whitespace-nowrap">
                {{ $t('tenantMgmt.link') }}
              </a>
              <button @click="copyTenantUrl(row.tenant_id)"
                class="p-1 text-muted hover:text-primary-600 hover:bg-primary-50 rounded transition-colors"
                :title="$t('tenantMgmt.copyUrl')">
                <svg xmlns="http://www.w3.org/2000/svg" class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" />
                </svg>
              </button>
            </div>
          </template>
          <template #actions="{ row }">
            <div class="flex justify-center gap-1">
              <BaseButton intent="ghost" size="sm" @click="openEditDialog(row)">{{ $t('common.button.edit') }}</BaseButton>
              <BaseButton
                :intent="row.status === TenantStatus.DEACTIVATED ? 'danger' : 'danger-ghost'"
                size="sm"
                :disabled="deletingTenant"
                @click="handleDelete(row)"
              >{{ row.status === TenantStatus.DEACTIVATED ? $t('tenantMgmt.purgeDelete') : $t('common.button.delete') }}</BaseButton>
            </div>
          </template>
          <template #empty>{{ $t('tenantMgmt.empty') }}</template>
        </BaseTable>
      </div>

      <!-- 分页器 -->
      <BasePagination
        v-model:current-page="currentPage"
        v-model:page-size="pageSize"
        :total="total"
        :show-size-changer="true"
        @change="onPageChange"
      />
    </div>

    <!-- 新增/编辑弹窗 -->
    <BaseModal
      v-model="showFormDialog"
      :title="isEdit ? $t('tenantMgmt.editTenant') : $t('tenantMgmt.addTenant')"
      size="xl"
      :mode="isEdit ? 'edit' : 'create'"
      :is-dirty="isFormDirty"
    >

      <!-- 标签页 -->
      <div class="mb-4 border-b border-default">
        <div class="flex gap-6">
          <button
            @click="activeTab = 'basic'"
            :class="[
              'pb-2 text-sm font-medium border-b-2 transition-colors',
              activeTab === 'basic'
                ? 'text-primary-600 border-primary-600'
                : 'text-muted border-transparent hover:text-default hover:border-hover'
            ]"
          >
            {{ $t('tenantMgmt.tabBasic') }}
          </button>
          <button
            @click="activeTab = 'agents'"
            :class="[
              'pb-2 text-sm font-medium border-b-2 transition-colors',
              activeTab === 'agents'
                ? 'text-primary-600 border-primary-600'
                : 'text-muted border-transparent hover:text-default hover:border-hover'
            ]"
          >
            {{ $t('tenantMgmt.tabAgents') }}
            <span v-if="selectedAgentIds.length > 0" class="ml-1 text-xs">({{ selectedAgentIds.length }})</span>
          </button>
          <button
            v-if="isEdit"
            @click="activeTab = 'activation'"
            :class="[
              'pb-2 text-sm font-medium border-b-2 transition-colors',
              activeTab === 'activation'
                ? 'text-primary-600 border-primary-600'
                : 'text-muted border-transparent hover:text-default hover:border-hover'
            ]"
          >
            {{ $t('tenantMgmt.tabActivation') }}
          </button>
          <button
            v-if="isEdit"
            @click="activeTab = 'sources'"
            :class="[
              'pb-2 text-sm font-medium border-b-2 transition-colors',
              activeTab === 'sources'
                ? 'text-primary-600 border-primary-600'
                : 'text-muted border-transparent hover:text-default hover:border-hover'
            ]"
          >
            {{ $t('tenantMgmt.tabSources') }}
          </button>
        </div>
      </div>

      <!-- 基本信息标签页 -->
      <div v-show="activeTab === 'basic'" class="grid grid-cols-2 gap-x-6 gap-y-4">
        <div class="col-span-2">
          <label class="text-sm text-muted mb-1 block">Logo</label>
          <LogoUpload v-model="formData.logo_file_id" :tenant-id="currentTenant?.tenant_id" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.companyName') }} <span class="text-danger-500">*</span></label>
          <input v-model="formData.company_name" type="text" :placeholder="$t('tenantMgmt.phCompanyName')" maxlength="100"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.tenantCode') }} <span class="text-danger-500">*</span></label>
          <input v-model="formData.tenant_code" type="text" :placeholder="$t('tenantMgmt.phTenantCode')" maxlength="8"
            @input="validateTenantCodeFormat"
            @blur="checkTenantCodeUnique"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
          <div class="text-xs text-danger-500 mt-1" v-if="tenantCodeError">{{ tenantCodeError }}</div>
          <p class="text-xs text-muted mt-1">{{ $t('tenantMgmt.tenantCodeHint') }}</p>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.contactName') }}</label>
          <input v-model="formData.contact_name" type="text" :placeholder="$t('tenantMgmt.phContactName')" maxlength="50"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.contactPhone') }}</label>
          <input v-model="formData.contact_phone" type="tel" :placeholder="$t('tenantMgmt.phContactPhone')" maxlength="20"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.adminName') }}</label>
          <input v-model="formData.initial_admin_name" type="text" :placeholder="$t('tenantMgmt.phAdminName')" maxlength="50"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.adminPhone') }}</label>
          <input v-model="formData.initial_admin_phone" type="tel" :placeholder="$t('tenantMgmt.phAdminPhone')" maxlength="11"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.plan') }}</label>
          <select v-model="formData.plan"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400">
            <option value="basic">{{ $t('tenantMgmt.planBasic') }}</option>
            <option value="standard">{{ $t('tenantMgmt.planStandard') }}</option>
            <option value="premium">{{ $t('tenantMgmt.planPremium') }}</option>
          </select>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.tenantType') }}</label>
          <select v-model="formData.tenant_type"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400">
            <option value="test">{{ $t('tenantMgmt.typeTest') }}</option>
            <option value="real">{{ $t('tenantMgmt.typeReal') }}</option>
          </select>
          <p class="text-xs text-muted mt-1">{{ $t('tenantMgmt.tenantTypeHint') }}</p>
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.defaultLocale') }}</label>
          <select v-model="formData.default_locale"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400">
            <option value="">{{ $t('tenantMgmt.defaultLocaleZh') }}</option>
            <option value="en">English</option>
          </select>
          <p class="text-xs text-muted mt-1">{{ $t('tenantMgmt.defaultLocaleHint') }}</p>
        </div>
        <div v-if="isEdit">
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.status') }}</label>
          <select v-model="formData.status"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400">
            <option value="active">{{ $t('tenantMgmt.statusActive') }}</option>
            <option value="suspended">{{ $t('tenantMgmt.statusSuspended') }}</option>
            <option value="deactivated">{{ $t('tenantMgmt.statusDeactivated') }}</option>
          </select>
        </div>
        <div v-if="isEdit">
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.expireAt') }}</label>
          <input v-model="formData.expire_at" type="date" :placeholder="$t('tenantMgmt.phExpire')"
            class="w-full px-3 py-2 bg-surface-hover border border-hover rounded-lg text-default focus:outline-none focus:border-primary-400" />
          <p class="text-xs text-muted mt-1">{{ $t('tenantMgmt.expireHint') }}</p>
        </div>
        <div v-if="isEdit">
          <label class="text-sm text-muted mb-1 block">{{ $t('tenantMgmt.creditBalance') }}</label>
          <input :value="formatCredit(currentTenant?.credit_balance)" type="text" disabled
            class="w-full px-3 py-2 bg-canvas border border-default rounded-lg text-muted cursor-not-allowed tabular-nums" />
          <p class="text-xs text-muted mt-1">{{ $t('tenantMgmt.creditHint') }}</p>
        </div>

        <!-- 知识库接入（租户级共享授权） -->
        <div v-if="isEdit" class="col-span-2 pt-4 border-t border-default">
          <div class="flex items-center justify-between mb-2">
            <div>
              <div class="text-sm font-medium text-default">{{ $t('tenantMgmt.kbAccess') }}</div>
              <div class="text-xs text-muted mt-0.5">{{ $t('tenantMgmt.kbAccessDesc') }}</div>
            </div>
            <BaseButton size="sm" intent="ghost" @click="openShareDialog">{{ $t('tenantMgmt.manage') }}</BaseButton>
          </div>
          <div v-if="sharedTenants.length > 0" class="flex flex-wrap gap-2">
            <span v-for="st in sharedTenants" :key="st.from_tenant_id"
              class="inline-flex items-center gap-1 px-2 py-1 text-xs rounded bg-primary-50 text-primary-700 border border-primary-200">
              {{ st.from_company_name }}
              <span class="text-muted">{{ $t('tenantMgmt.sourceTenant') }}</span>
            </span>
          </div>
          <div v-else class="text-xs text-muted">{{ $t('tenantMgmt.kbNotConnected') }}</div>
        </div>

        <!-- LLM 提供者定制权限（仅编辑模式） -->
        <div v-if="isEdit" class="col-span-2 pt-4 border-t border-default">
          <label class="flex items-center gap-3 cursor-pointer">
            <input v-model="allowLlmEdit" type="checkbox"
              class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
            <span class="text-sm font-medium text-default">{{ $t('tenantMgmt.allowLlmEdit') }}</span>
          </label>
          <p class="text-xs text-muted mt-1">{{ $t('tenantMgmt.allowLlmEditDesc') }}</p>
        </div>
      </div>

      <!-- 数字员工授权标签页（双栏布局，斑马线按行交替） -->
      <div v-show="activeTab === 'agents'" class="table-scroll-wrapper" style="max-height: calc(90vh - 220px);">
        <div v-if="loadingAgents" class="text-center py-6 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <div v-else-if="availableAgents.length > 0" class="min-w-[1280px]">
          <div
            v-for="(pair, rowIdx) in agentRows"
            :key="rowIdx"
            class="flex items-stretch gap-x-10 divide-x divide-default border-b border-default transition-colors"
            :class="rowIdx % 2 === 0 ? 'bg-white hover:bg-surface-hover' : 'bg-primary-50 hover:bg-primary-100'"
          >
            <div v-for="(agent, cellIdx) in pair" :key="agent.agent_id" class="flex items-center gap-2 px-3 py-1.5 flex-1 min-w-0">
              <span class="text-xs text-muted w-6 text-right shrink-0">{{ rowIdx * 2 + cellIdx + 1 }}</span>
              <input
                type="checkbox"
                :checked="isAgentAuthorized(agent.agent_id)"
                @change="toggleAgentSelection(agent.agent_id)"
                class="table-checkbox shrink-0"
              />
              <span class="text-sm font-medium text-default whitespace-nowrap" :title="`${agent.name} (${agent.agent_id})`">{{ agent.name }}</span>
              <span class="text-xs text-muted font-normal whitespace-nowrap">{{ agent.agent_id }}</span>
              <span class="text-xs px-1.5 py-0.5 rounded shrink-0 whitespace-nowrap"
                :class="agent.type === 'builtin' ? 'bg-info-100 text-info-700' : 'bg-success-100 text-success-700'">
                {{ agent.type === 'builtin' ? $t('tenantMgmt.agentTypeBuiltin') : $t('tenantMgmt.agentTypeCustom') }}
              </span>
              <div class="flex-1"></div>
              <div class="flex items-center gap-1 shrink-0 whitespace-nowrap">
                <button
                  :disabled="!isAgentAuthorized(agent.agent_id)"
                  @click="openEnvVarDialog(agent)"
                  class="text-xs px-2 py-1 rounded border border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-100 hover:border-primary-400 transition-colors disabled:border-default disabled:bg-surface disabled:text-muted disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-surface disabled:hover:border-default disabled:hover:text-muted"
                  :title="$t('tenantMgmt.envVarTitle')"
                >{{ $t('tenantMgmt.envVarBtn') }}</button>
                <button
                  :disabled="!isAgentAuthorized(agent.agent_id)"
                  @click="openKnowledgeDialog(agent)"
                  class="text-xs px-2 py-1 rounded border border-success-200 bg-success-50 text-success-700 hover:bg-success-100 hover:border-success-400 transition-colors disabled:border-default disabled:bg-surface disabled:text-muted disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-surface disabled:hover:border-default disabled:hover:text-muted"
                  :title="$t('tenantMgmt.knowledgeTitle')"
                >{{ $t('tenantMgmt.knowledgeBtn') }}</button>
                <button
                  :disabled="!isAgentAuthorized(agent.agent_id)"
                  @click="openConfigFileDialog(agent)"
                  class="text-xs px-2 py-1 rounded border border-info-200 bg-info-50 text-info-700 hover:bg-info-100 hover:border-info-400 transition-colors disabled:border-default disabled:bg-surface disabled:text-muted disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-surface disabled:hover:border-default disabled:hover:text-muted"
                  :title="$t('tenantMgmt.apiConfigTitle')"
                >{{ $t('tenantMgmt.apiConfigBtn') }}</button>
                <a
                  v-if="isEdit"
                  :href="isAgentAuthorized(agent.agent_id) ? getAgentChatUrl(currentTenant?.tenant_id, agent.agent_id) : undefined"
                  target="_blank"
                  :tabindex="isAgentAuthorized(agent.agent_id) ? 0 : -1"
                  :aria-disabled="!isAgentAuthorized(agent.agent_id)"
                  class="text-xs px-2 py-1 rounded border border-primary-200 bg-primary-50 text-primary-700 hover:bg-primary-100 hover:border-primary-400 transition-colors aria-disabled:border-default aria-disabled:bg-surface aria-disabled:text-muted aria-disabled:opacity-40 aria-disabled:cursor-not-allowed aria-disabled:hover:bg-surface aria-disabled:hover:border-default aria-disabled:hover:text-muted"
                  :title="isAgentAuthorized(agent.agent_id) ? getAgentChatUrl(currentTenant?.tenant_id, agent.agent_id) : $t('tenantMgmt.entryLinkDenied')"
                  @click="!isAgentAuthorized(agent.agent_id) && $event.preventDefault()"
                >{{ $t('tenantMgmt.entryLink') }}</a>
              </div>
            </div>
          </div>
        </div>
        <div v-else class="text-center py-6 text-muted text-sm">{{ $t('tenantMgmt.noAvailableAgents') }}</div>
      </div>

      <!-- 激活码标签页 -->
      <div v-show="activeTab === 'activation'" class="overflow-y-auto" style="max-height: calc(90vh - 220px);">
        <TenantActivationCodes v-if="currentTenant" :tenant-id="currentTenant.tenant_id" />
      </div>

      <!-- 数据源标签页（租户 × 数据源授权记录，portal 开通/停用） -->
      <div v-show="activeTab === 'sources'" class="overflow-y-auto" style="max-height: calc(90vh - 220px);">
        <TenantDataSources v-if="currentTenant" :tenant-id="currentTenant.tenant_id" />
      </div>

      <div v-if="formError" class="mt-4 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ formError }}</div>

      <template #footer>
        <BaseButton intent="secondary" @click="showFormDialog = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="submitting" @click="handleSubmit">
          {{ submitting ? $t('tenantMgmt.processing') : $t('common.button.confirm') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- 环境变量弹窗 -->
    <div v-if="showEnvVarDialog" class="fixed inset-0 z-[60] flex items-center justify-center">
      <div class="absolute inset-0 bg-black/50" @click="showEnvVarDialog = false"></div>
      <div class="relative bg-white rounded-xl shadow-2xl w-full max-w-5xl mx-4 p-6">
        <div class="flex items-center justify-between mb-4">
          <h3 class="text-lg font-bold text-default">{{ $t('tenantMgmt.envVarTitle') }}</h3>
          <span class="text-xs text-muted">{{ envVarAgentName }} · {{ currentTenant?.company_name }}</span>
        </div>

        <div class="text-xs text-muted mb-3">
          {{ $t('tenantMgmt.envVarDesc', { name: envVarAgentName }) }}
        </div>

        <div v-if="loadingEnvVars" class="text-center py-6 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <div v-else class="space-y-2 max-h-[60vh] overflow-y-auto">
          <div v-for="(item, idx) in envVarList" :key="idx" class="flex items-start gap-2">
            <input
              v-model="item.name"
              :placeholder="$t('tenantMgmt.phVarName')"
              class="flex-1 px-2 py-1.5 text-sm border border-default rounded focus:outline-none focus:border-primary-400 font-mono"
            />
            <input
              v-model="item.value"
              :placeholder="$t('tenantMgmt.phVarValue')"
              class="flex-[2] px-2 py-1.5 text-sm border border-default rounded focus:outline-none focus:border-primary-400"
            />
            <input
              v-model="item.description"
              :placeholder="$t('tenantMgmt.phVarDesc')"
              class="flex-1 px-2 py-1.5 text-sm border border-default rounded focus:outline-none focus:border-primary-400"
            />
            <button @click="envVarList.splice(idx, 1)" class="text-muted hover:text-danger-500 transition-colors px-1">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/></svg>
            </button>
          </div>
          <button
            @click="envVarList.push({ name: '', value: '', description: '' })"
            class="w-full py-1.5 text-sm text-primary-600 hover:text-primary-700 border border-dashed border-default rounded hover:border-primary-400 transition-colors"
          >{{ $t('tenantMgmt.addVar') }}</button>
        </div>

        <div v-if="envVarError" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ envVarError }}</div>

        <div class="flex gap-3 mt-6">
          <BaseButton intent="secondary" class="flex-1" @click="showEnvVarDialog = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton :disabled="savingEnvVars" class="flex-1" @click="handleSaveEnvVars">
            {{ savingEnvVars ? $t('common.state.saving') : $t('common.button.save') }}
          </BaseButton>
        </div>
      </div>
    </div>

    <!-- 知识库接入弹窗（租户级共享授权） -->
    <div v-if="showShareDialog" class="fixed inset-0 z-[60] flex items-center justify-center">
      <div class="absolute inset-0 bg-black/50" @click="closeShareDialog"></div>
      <div class="relative bg-white rounded-xl shadow-2xl w-full max-w-lg mx-4 p-6">
        <div class="flex items-center justify-between mb-4">
          <h3 class="text-lg font-bold text-default">{{ $t('tenantMgmt.kbAccess') }}</h3>
          <span class="text-xs text-muted">{{ currentTenant?.company_name }}</span>
        </div>

        <div class="text-xs text-muted mb-3">
          {{ $t('tenantMgmt.shareDesc') }}
        </div>

        <div v-if="loadingShares" class="text-center py-6 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <div v-else>
          <div class="text-sm font-medium text-default mb-2">{{ $t('tenantMgmt.selectShareTenants') }}</div>
          <div v-if="otherTenants.length === 0" class="text-xs text-muted mb-3">{{ $t('tenantMgmt.noOtherTenants') }}</div>
          <div v-else class="space-y-1 mb-3 max-h-[45vh] overflow-y-auto">
            <label v-for="t in otherTenants" :key="t.tenant_id"
              class="flex items-center gap-2 p-2 rounded-lg hover:bg-canvas cursor-pointer">
              <input
                type="checkbox"
                :value="t.tenant_id"
                v-model="selectedShareTenantIds"
                class="w-4 h-4 text-primary-600 border-hover rounded focus:ring-primary-500"
              />
              <span class="text-sm text-default">{{ t.company_name }}</span>
              <span class="text-xs text-muted">（{{ t.tenant_code }}）</span>
            </label>
          </div>
        </div>

        <div v-if="shareError" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ shareError }}</div>

        <div class="flex gap-3 mt-6">
          <BaseButton intent="secondary" class="flex-1" @click="closeShareDialog">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton :disabled="savingShares" class="flex-1" @click="handleSaveShares">
            {{ savingShares ? $t('common.state.saving') : $t('common.button.save') }}
          </BaseButton>
        </div>
      </div>
    </div>

    <!-- 知识库关联弹窗 -->
    <div v-if="showKnowledgeDialog" class="fixed inset-0 z-[60] flex items-center justify-center">
      <div class="absolute inset-0 bg-black/50" @click="showKnowledgeDialog = false"></div>
      <div class="relative bg-white rounded-xl shadow-2xl w-full max-w-3xl mx-4 p-6">
        <div class="flex items-center justify-between mb-4">
          <h3 class="text-lg font-bold text-default">{{ $t('tenantMgmt.knowledgeTitle') }}</h3>
          <span class="text-xs text-muted">{{ knowledgeAgentName }} · {{ currentTenant?.company_name }}</span>
        </div>

        <div class="text-xs text-muted mb-3">
          {{ $t('tenantMgmt.knowledgeDesc', { name: knowledgeAgentName }) }}
        </div>

        <div v-if="loadingKnowledge" class="text-center py-6 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <div v-else-if="knowledgeCategories.length === 0" class="text-center py-6 text-muted text-sm">
          {{ $t('tenantMgmt.noKnowledgeCats') }}
        </div>
        <div v-else class="space-y-4 max-h-[60vh] overflow-y-auto">
          <!-- 本租户分类 -->
          <div v-if="knowledgeGroups.self.length">
            <div class="text-xs font-medium text-muted mb-2">{{ $t('tenantMgmt.selfTenant') }}</div>
            <div class="space-y-1">
              <label v-for="cat in knowledgeGroups.self" :key="selectionKey(cat)"
                class="flex items-start gap-2.5 p-2 rounded-lg hover:bg-canvas cursor-pointer transition-colors">
                <input type="checkbox"
                  :checked="knowledgeOwnChecked.includes(selectionKey(cat))"
                  :indeterminate="!knowledgeOwnConfigured"
                  class="mt-0.5 w-4 h-4 rounded border-gray-300 text-primary-600 focus:ring-primary-500"
                  @change="handleOwnCellClick(selectionKey(cat), $event)" />
                <div class="flex-1 min-w-0">
                  <div class="text-sm font-medium text-default">{{ cat.display_name || cat.source_type }}</div>
                  <div class="text-xs text-muted">{{ cat.source_type }} · {{ $t('tenantMgmt.docCount', { n: cat.document_count }) }}</div>
                </div>
              </label>
            </div>
          </div>
          <!-- 其他租户共享分类 -->
          <div v-for="grp in knowledgeGroups.sharedGroups" :key="grp.key">
            <div class="text-xs font-medium text-muted mb-2">{{ grp.title }}{{ $t('tenantMgmt.sharedSuffix') }}</div>
            <div class="space-y-1">
              <label v-for="cat in grp.items" :key="selectionKey(cat)"
                class="flex items-start gap-2.5 p-2 rounded-lg hover:bg-canvas cursor-pointer transition-colors">
                <input type="checkbox"
                  :value="selectionKey(cat)"
                  v-model="knowledgeSharedChecked"
                  class="mt-0.5 w-4 h-4 rounded border-gray-300 text-primary-600 focus:ring-primary-500" />
                <div class="flex-1 min-w-0">
                  <div class="text-sm font-medium text-default">{{ cat.display_name || cat.source_type }}</div>
                  <div class="text-xs text-muted">{{ cat.source_type }} · {{ $t('tenantMgmt.docCount', { n: cat.document_count }) }}</div>
                </div>
              </label>
            </div>
          </div>
        </div>

        <div v-if="knowledgeError" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ knowledgeError }}</div>

        <div class="flex gap-3 mt-6">
          <BaseButton intent="secondary" class="flex-1" @click="showKnowledgeDialog = false">{{ $t('common.button.cancel') }}</BaseButton>
          <BaseButton :disabled="savingKnowledge" class="flex-1" @click="handleSaveKnowledge">
            {{ savingKnowledge ? $t('common.state.saving') : $t('common.button.save') }}
          </BaseButton>
        </div>
      </div>
    </div>

    <!-- API 配置文件弹窗 -->
    <div v-if="showConfigFileDialog" class="fixed inset-0 z-[60] flex items-center justify-center">
      <div class="absolute inset-0 bg-black/50" @click="showConfigFileDialog = false"></div>
      <div class="relative bg-white rounded-xl shadow-2xl w-full max-w-lg mx-4 p-6">
        <div class="flex items-center justify-between mb-4">
          <h3 class="text-lg font-bold text-default">{{ $t('tenantMgmt.apiConfigTitle') }}</h3>
          <span class="text-xs text-muted">{{ configFileAgentName }} · {{ currentTenant?.company_name }}</span>
        </div>

        <div class="text-xs text-muted mb-3">
          {{ $t('tenantMgmt.apiConfigDesc', { name: configFileAgentName }) }}
        </div>

        <!-- 已配置状态 -->
        <div v-if="configFileStatus?.configured" class="mb-4 p-3 bg-success-50 border border-success-200 rounded-lg">
          <div class="flex items-center justify-between">
            <div>
              <div class="text-sm text-success-700 font-medium">{{ $t('tenantMgmt.configured') }}</div>
              <div class="text-xs text-muted mt-0.5">
                {{ configFileStatus.filename }} · {{ ((configFileStatus.size ?? 0) / 1024).toFixed(1) }} KB
              </div>
            </div>
            <div class="flex gap-2">
              <button @click="handleDownloadConfigFile" class="text-xs px-3 py-1.5 bg-white border border-default rounded hover:border-primary-400 transition-colors">{{ $t('common.button.download') }}</button>
              <button @click="handleDeleteConfigFile" :disabled="deletingConfigFile" class="disabled:opacity-50 text-xs px-3 py-1.5 bg-white border border-danger-300 text-danger-600 rounded hover:bg-danger-50 transition-colors">{{ $t('common.button.delete') }}</button>
            </div>
          </div>
        </div>
        <div v-else class="mb-4 p-3 bg-canvas border border-default rounded-lg">
          <div class="text-sm text-muted">{{ $t('tenantMgmt.notConfigured') }}</div>
        </div>

        <!-- 上传区域 -->
        <div class="border-2 border-dashed border-default rounded-lg p-4 text-center hover:border-primary-400 transition-colors cursor-pointer relative"
          @click="triggerConfigFileInput" @dragover.prevent @drop.prevent="handleConfigFileDrop">
          <input ref="configFileInputRef" type="file" accept=".md" class="hidden" @change="handleConfigFileSelect" />
          <div class="text-sm text-muted">{{ $t('tenantMgmt.uploadMdHint') }}</div>
          <div class="text-xs text-muted mt-1">{{ configFileAgentName ? `${configFileAgentName}.md` : $t('tenantMgmt.configFileFallback') }}</div>
        </div>

        <div v-if="configFileUploading" class="mt-2 text-xs text-muted">{{ $t('tenantMgmt.uploading') }}</div>
        <div v-if="configFileError" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ configFileError }}</div>

        <div class="flex gap-3 mt-6">
          <BaseButton intent="secondary" class="flex-1" @click="showConfigFileDialog = false">{{ $t('common.button.close') }}</BaseButton>
        </div>
      </div>
    </div>

    <!-- 详情弹窗已移除，点击租户代码直接进入编辑页 -->
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import { useI18n } from 'vue-i18n'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { usePageContext } from '@/composables/usePageContext'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import LogoUpload from '@/components/ui/LogoUpload.vue'
import { listTenants, createTenant, updateTenant, deleteTenant, setTenantLlmProviderEdit, type TenantFormData } from '@/api/saasTenant'
import { getAllAvailableAgents, getTenantAgentPermissions, setTenantAgentPermissions, getSubagentEnvVars, setSubagentEnvVars, getConfigFileStatus, uploadConfigFile, downloadConfigFile, deleteConfigFile, type AgentItem, type EnvVarItem, getSubagentKnowledgeSources, setSubagentKnowledgeSources, type KnowledgeSourceItem, listTenantKnowledgeCategories, getTenantKnowledgeShares, setTenantKnowledgeShares, type KnowledgeShareItem } from '@/api/saasPermissions'
import TenantActivationCodes from '@/components/saas/TenantActivationCodes.vue'
import TenantDataSources from '@/components/saas/TenantDataSources.vue'
import { TenantStatus, TenantStatusMap, TenantType, TenantTypeMap } from '@/api/enums'
import { formatCredit } from '@/utils/formatCredit'

const toast = useToast()
const { t } = useI18n()
const { isLoggedIn, admin } = useTenantAuth()
const route = useRoute()
const router = useRouter()

const toggleSidebarFn = inject<() => void>('toggleSidebar')
function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}

// 表格列定义（computed：label 随 locale 变化）
const columns = computed<TableColumn[]>(() => [
  { key: 'seq', label: t('common.table.seq'), width: '60px', thAlign: 'center' },
  { key: 'tenant_id', label: t('tenantMgmt.colTenantId'), width: '170px' },
  { key: 'tenant_code', label: t('tenantMgmt.colTenantCode'), width: '140px' },
  { key: 'company_name', label: t('tenantMgmt.colCompanyName'), width: '180px' },
  { key: 'tenant_type', label: t('tenantMgmt.colType'), width: '90px' },
  { key: 'initial_admin_phone', label: t('tenantMgmt.colAdminPhone'), width: '150px' },
  { key: 'status', label: t('tenantMgmt.colStatus'), width: '90px' },
  { key: 'expire_at', label: t('tenantMgmt.colExpireAt'), width: '120px' },
  { key: 'agent_count', label: t('tenantMgmt.colAgentAuth'), width: '130px' },
  { key: 'credit_balance', label: t('tenantMgmt.colCreditBalance'), width: '120px' },
  { key: 'daily_avg_cost', label: t('tenantMgmt.colDailyAvgCost'), width: '110px' },
  { key: 'estimated_days_left', label: t('tenantMgmt.colDaysLeft'), width: '130px' },
  { key: 'tenant_url', label: t('tenantMgmt.colTenantUrl'), width: '100px', thAlign: 'center' },
  { key: 'actions', label: t('common.table.actions'), width: '140px', thAlign: 'center' },
])

const showFormDialog = ref(false)
const isEdit = ref(false)
// 「允许修改LLM提供者」开关（仅编辑模式；独立端点保存，不并入 updateTenant 整体替换 settings）
const allowLlmEdit = ref(false)
let allowLlmEditInitial = false
const submitting = ref(false)
const deletingTenant = ref(false)
const deletingConfigFile = ref(false)
const formError = ref('')
const tenantCodeError = ref('')
const currentTenant = ref<any>(null)

// 脏数据检测
const originalFormData = ref<any>(null)
const isFormDirty = computed(() => {
  if (!isEdit.value || !originalFormData.value) return false
  return JSON.stringify(formData.value) !== JSON.stringify(originalFormData.value)
})

// 数字员工授权标签页相关
const activeTab = ref<'basic' | 'agents' | 'activation' | 'sources'>('basic')
const availableAgents = ref<AgentItem[]>([])
const selectedAgentIds = ref<string[]>([])
const loadingAgents = ref(false)

// 双栏布局：按每行 2 个分对
const agentRows = computed<AgentItem[][]>(() => {
  const rows: AgentItem[][] = []
  for (let i = 0; i < availableAgents.value.length; i += 2) {
    rows.push(availableAgents.value.slice(i, i + 2))
  }
  return rows
})

// 环境变量弹窗
const showEnvVarDialog = ref(false)
const envVarAgentId = ref('')
const envVarAgentName = ref('')
const envVarList = ref<Array<{ name: string; value: string; description: string }>>([])
const loadingEnvVars = ref(false)
const savingEnvVars = ref(false)
const envVarError = ref('')

// 知识库关联弹窗
interface KnowledgeCategoryItem {
  source_type: string
  display_name: string | null
  document_count: number
  owner_tenant_id?: string | null
  owner_company_name?: string
}
const showKnowledgeDialog = ref(false)
const knowledgeAgentId = ref('')
const knowledgeAgentName = ref('')
const knowledgeCategories = ref<KnowledgeCategoryItem[]>([])
// 勾选键格式：`${owner_tenant_id || '__self__'}:${source_type}`，区分本租户与共享来源
// 本租户栏目三态：knowledgeOwnConfigured=false（未配置）时全部半选 = 默认允许全部栏目
const knowledgeOwnChecked = ref<string[]>([])
const knowledgeOwnConfigured = ref(false)
// 共享栏目无「默认全部」语义，保持二态勾选
const knowledgeSharedChecked = ref<string[]>([])
const loadingKnowledge = ref(false)
const savingKnowledge = ref(false)
const knowledgeError = ref('')

// 分组：本租户 + 各来源租户共享分类
const knowledgeGroups = computed(() => {
  const self = knowledgeCategories.value.filter(c => !c.owner_tenant_id)
  const shared = knowledgeCategories.value.filter(c => c.owner_tenant_id)
  const sharedGroups: { key: string; title: string; items: KnowledgeCategoryItem[] }[] = []
  const byOwner = new Map<string, KnowledgeCategoryItem[]>()
  for (const c of shared) {
    const owner = c.owner_tenant_id!
    if (!byOwner.has(owner)) byOwner.set(owner, [])
    byOwner.get(owner)!.push(c)
  }
  for (const [owner, items] of byOwner) {
    sharedGroups.push({ key: owner, title: items[0].owner_company_name || owner, items })
  }
  return { self, sharedGroups }
})

function selectionKey(cat: KnowledgeCategoryItem): string {
  return `${cat.owner_tenant_id || '__self__'}:${cat.source_type}`
}

function parseSelectionKey(key: string): { owner: string | null; source_type: string } {
  const idx = key.indexOf(':')
  const owner = idx < 0 ? '__self__' : key.slice(0, idx)
  const source_type = idx < 0 ? key : key.slice(idx + 1)
  return { owner: owner === '__self__' ? null : owner, source_type }
}

function handleOwnCellClick(key: string, ev?: Event) {
  if (!knowledgeOwnConfigured.value) {
    const cat = knowledgeCategories.value.find(c => selectionKey(c) === key)
    const catName = cat?.display_name || cat?.source_type || key
    if (!confirm(t('tenantMgmt.ownCellConfirm', { name: knowledgeAgentName.value, cat: catName }))) {
      // confirm 取消时无状态变化、无重渲染，需手动还原浏览器已翻转的 checkbox 视觉状态
      const el = ev?.target as HTMLInputElement | undefined
      if (el) {
        el.checked = false
        el.indeterminate = true
      }
      return
    }
    knowledgeOwnConfigured.value = true
    knowledgeOwnChecked.value = [key]
    return
  }
  knowledgeOwnChecked.value = knowledgeOwnChecked.value.includes(key)
    ? knowledgeOwnChecked.value.filter(k => k !== key)
    : [...knowledgeOwnChecked.value, key]
  // 全部取消勾选时恢复为未配置（默认全部允许）
  if (knowledgeOwnChecked.value.length === 0) knowledgeOwnConfigured.value = false
}

// 知识库接入弹窗（租户级共享授权）
const showShareDialog = ref(false)
const sharedTenants = ref<KnowledgeShareItem[]>([])
const otherTenants = ref<any[]>([])
const selectedShareTenantIds = ref<string[]>([])
const loadingShares = ref(false)
const savingShares = ref(false)
const shareError = ref('')

// API 配置文件弹窗
const showConfigFileDialog = ref(false)
const configFileAgentId = ref('')
const configFileAgentName = ref('')
const configFileStatus = ref<{ configured: boolean; filename?: string; size?: number } | null>(null)
const configFileUploading = ref(false)
const configFileError = ref('')
const configFileInputRef = ref<HTMLInputElement | null>(null)

const defaultFormData: TenantFormData = {
  company_name: '',
  tenant_code: '',
  contact_name: '',
  contact_phone: '',
  initial_admin_name: '',
  initial_admin_phone: '',
  plan: 'basic',
  tenant_type: 'test',
  expire_at: '',
  logo_file_id: null,
  default_locale: '',
}

const formData = ref<TenantFormData & { status: string }>({ ...defaultFormData, status: 'active' })

// 分页和搜索
const searchInput = ref('')
const allTenants = ref<any[]>([])
const displayTenants = ref<any[]>([])
const total = ref(0)
// 待续费过滤（仪表盘"续费提醒"卡片跳转 ?renewal=1 进入时启用）
const renewalFilter = ref(false)

const { currentPage, pageSize, seqNumber } =
  usePageContext(async () => {
    // 首次加载或刷新时从 API 获取
    if (allTenants.value.length === 0 || !allTenants.value.length) {
      await loadAllTenants()
    }
    applyFilterAndPagination()
  })
// 租户列表默认每页 20 条
pageSize.value = 20

async function loadAllTenants() {
  // 拉一大页避免分页：本页是客户端分页/搜索，后端 list_tenants 默认 page_size=20 会导致切片最多只有 20 条
  const res = await listTenants({ page: 1, page_size: 1000 })
  if (res.success) {
    allTenants.value = res.tenants || []
  }
}

function applyFilterAndPagination() {
  let filtered = allTenants.value
  const kw = searchInput.value.trim().toLowerCase()
  if (kw) {
    filtered = allTenants.value.filter(t =>
      (t.tenant_id && t.tenant_id.toLowerCase().includes(kw)) ||
      (t.company_name && t.company_name.toLowerCase().includes(kw)) ||
      (t.tenant_code && t.tenant_code.toLowerCase().includes(kw)) ||
      (t.initial_admin_phone && t.initial_admin_phone.includes(kw))
    )
  }
  // 待续费过滤：仅显示 renewal_pending=true 的租户，已删除租户不显示
  if (renewalFilter.value) {
    filtered = filtered.filter(t => t.renewal_pending && t.status !== TenantStatus.DEACTIVATED)
  }
  total.value = filtered.length
  const start = (currentPage.value - 1) * pageSize.value
  displayTenants.value = filtered.slice(start, start + pageSize.value)
}

// 客户端过滤和分页

async function clientHandleSearch(keyword?: string) {
  if (keyword !== undefined) {
    searchInput.value = keyword
  }
  currentPage.value = 1
  applyFilterAndPagination()
}

function onPageChange(page: number, size: number) {
  pageSize.value = size
  currentPage.value = page
  applyFilterAndPagination()
}

async function clientRefresh() {
  await loadAllTenants()
  applyFilterAndPagination()
}

function formatExpireDate(dateStr: string | undefined) {
  if (!dateStr) return t('tenantMgmt.permanentValid')
  const date = new Date(dateStr)
  return date.toLocaleDateString('zh-CN')
}

function getExpireStatusClass(dateStr: string | undefined): string {
  if (!dateStr) return 'text-default'

  const expireDate = new Date(dateStr)
  const now = new Date()
  const diffDays = Math.ceil((expireDate.getTime() - now.getTime()) / (1000 * 60 * 60 * 24))

  if (diffDays < 0) return 'text-danger-600 font-medium'
  if (diffDays < 15) return 'text-warning-600 font-medium'
  return 'text-default'
}

// 预估可用天数格式化：后端 -1 表示暂无数据（无日均消耗）；>365 天无意义封顶显示 365+
function formatEstimatedDays(days: number | null | undefined): string {
  if (days === null || days === undefined || days < 0) return t('tenantMgmt.noData')
  if (days > 365) return '365+'
  return `${days}`
}

// 预估可用天数着色：<7 红、7~30 黄、>30 黑；暂无数据灰字
function getDaysLeftClass(days: number | null | undefined): string {
  if (days === null || days === undefined || days < 0) return 'text-muted'
  if (days < 7) return 'text-danger-600 font-medium'
  if (days < 31) return 'text-warning-600 font-medium'
  return 'text-default'
}

// 关闭待续费过滤并回到全量列表（同时清理 URL 上的 ?renewal=1）
function clearRenewalFilter() {
  renewalFilter.value = false
  router.replace({ query: {} })
  currentPage.value = 1
  applyFilterAndPagination()
}

function openAddDialog() {
  isEdit.value = false
  formData.value = { ...defaultFormData, status: 'active' }
  originalFormData.value = null
  formError.value = ''
  activeTab.value = 'basic'
  selectedAgentIds.value = []
  loadingAgents.value = true
  getAllAvailableAgents().then(res => {
    if (res.success && res.data) {
      availableAgents.value = res.data
    }
  }).catch(e => {
    console.error('加载数字员工授权失败:', e)
  }).finally(() => {
    loadingAgents.value = false
  })
  showFormDialog.value = true
}

async function openEditDialog(tenant: any) {
  isEdit.value = true
  currentTenant.value = tenant
  formData.value = {
    company_name: tenant.company_name,
    tenant_code: tenant.tenant_code || '',
    contact_name: tenant.contact_name || '',
    contact_phone: tenant.contact_phone || '',
    initial_admin_name: tenant.initial_admin_name || '',
    initial_admin_phone: tenant.initial_admin_phone || '',
    plan: tenant.plan,
    tenant_type: tenant.tenant_type || 'test',
    status: String(tenant.status),
    expire_at: tenant.expire_at ? tenant.expire_at.split('T')[0].split(' ')[0] : '',
    logo_file_id: tenant.logo_file_id || null,
    default_locale: tenant.default_locale || '',
  }
  originalFormData.value = { ...formData.value }
  allowLlmEdit.value = tenant.settings?.allow_llm_provider_edit === true
  allowLlmEditInitial = allowLlmEdit.value
  activeTab.value = 'basic'
  selectedAgentIds.value = []
  loadingAgents.value = true
  try {
    const [agentsRes, permissionsRes, sharesRes] = await Promise.all([
      getAllAvailableAgents(),
      getTenantAgentPermissions(tenant.tenant_id),
      getTenantKnowledgeShares(tenant.tenant_id),
    ])
    if (agentsRes.success && agentsRes.data) {
      availableAgents.value = agentsRes.data
    }
    if (permissionsRes.success && permissionsRes.data) {
      // 只保留在 availableAgents 中存在的 agent_id，避免已删除/禁用的数字员工影响计数
      const allSelectedIds = permissionsRes.data.agent_ids || []
      const availableAgentIds = availableAgents.value.map(a => a.agent_id)
      selectedAgentIds.value = allSelectedIds.filter(id => availableAgentIds.includes(id))
    }
    if (sharesRes.success) sharedTenants.value = sharesRes.data || []
  } catch (e) {
    console.error('加载数字员工授权失败:', e)
  } finally {
    loadingAgents.value = false
  }
  formError.value = ''
  showFormDialog.value = true
}

function isAgentAuthorized(agentId: string) {
  return selectedAgentIds.value.includes(agentId)
}

function toggleAgentSelection(agentId: string) {
  const index = selectedAgentIds.value.indexOf(agentId)
  if (index >= 0) {
    selectedAgentIds.value.splice(index, 1)
  } else {
    selectedAgentIds.value.push(agentId)
  }
}

async function openEnvVarDialog(agent: AgentItem) {
  if (!currentTenant.value) return
  envVarAgentId.value = agent.agent_id
  envVarAgentName.value = agent.name
  envVarError.value = ''
  envVarList.value = []
  showEnvVarDialog.value = true
  loadingEnvVars.value = true
  try {
    const res = await getSubagentEnvVars(currentTenant.value.tenant_id, agent.agent_id)
    if (res.success && res.data) {
      envVarList.value = res.data.map((v: EnvVarItem) => ({
        name: v.var_name,
        value: v.var_value || '',
        description: v.description || '',
      }))
    }
    if (envVarList.value.length === 0) {
      envVarList.value = [{ name: '', value: '', description: '' }]
    }
  } catch (e) {
    console.error('加载环境变量失败:', e)
    envVarList.value = [{ name: '', value: '', description: '' }]
  } finally {
    loadingEnvVars.value = false
  }
}

async function handleSaveEnvVars() {
  if (savingEnvVars.value) return
  if (!currentTenant.value) return
  const vars = envVarList.value.filter(v => v.name.trim())
  const names = vars.map(v => v.name.trim())
  if (new Set(names).size !== names.length) {
    envVarError.value = t('tenantMgmt.envVarDupName')
    return
  }
  savingEnvVars.value = true
  envVarError.value = ''
  try {
    const res = await setSubagentEnvVars(
      currentTenant.value.tenant_id,
      envVarAgentId.value,
      vars.map(v => ({ name: v.name.trim(), value: v.value, description: v.description || undefined })),
    )
    if (res.success) {
      toast.success(t('tenantMgmt.envVarSaved'))
      showEnvVarDialog.value = false
    } else {
      envVarError.value = res.message || t('tenantMgmt.saveFailed')
    }
  } catch (e: any) {
    envVarError.value = e.message || t('tenantMgmt.saveFailed')
  } finally {
    savingEnvVars.value = false
  }
}

async function openShareDialog() {
  if (!currentTenant.value) return
  shareError.value = ''
  selectedShareTenantIds.value = []
  showShareDialog.value = true
  loadingShares.value = true
  try {
    const [sharesRes, tenantsRes] = await Promise.all([
      getTenantKnowledgeShares(currentTenant.value.tenant_id),
      listTenants({ page: 1, page_size: 200 }),
    ])
    if (sharesRes.success) sharedTenants.value = sharesRes.data || []
    selectedShareTenantIds.value = sharedTenants.value.map(st => st.from_tenant_id)
    const allTenants = (tenantsRes.success && tenantsRes.tenants) ? tenantsRes.tenants : []
    otherTenants.value = allTenants.filter(t => t.tenant_id !== currentTenant.value.tenant_id)
  } catch (e) {
    console.error('加载知识库接入失败:', e)
  } finally {
    loadingShares.value = false
  }
}

function closeShareDialog() {
  showShareDialog.value = false
  selectedShareTenantIds.value = []
}

async function handleSaveShares() {
  if (savingShares.value) return
  if (!currentTenant.value) return
  savingShares.value = true
  shareError.value = ''
  try {
    const res = await setTenantKnowledgeShares(
      currentTenant.value.tenant_id,
      selectedShareTenantIds.value,
    )
    if (res.success) {
      // 保存成功后同步主页面回显区（sharedTenants 是弹窗打开时加载的旧值）
      sharedTenants.value = selectedShareTenantIds.value.map(id => {
        const t = otherTenants.value.find(t => t.tenant_id === id)
        return { from_tenant_id: id, from_company_name: t?.company_name || id }
      })
      toast.success(t('tenantMgmt.shareSaved'))
      closeShareDialog()
    } else {
      shareError.value = res.error || t('tenantMgmt.saveFailed')
    }
  } catch (e: any) {
    shareError.value = e.message || t('tenantMgmt.saveFailed')
  } finally {
    savingShares.value = false
  }
}

async function openKnowledgeDialog(agent: AgentItem) {
  if (!currentTenant.value) return
  knowledgeAgentId.value = agent.agent_id
  knowledgeAgentName.value = agent.name
  knowledgeError.value = ''
  knowledgeOwnChecked.value = []
  knowledgeOwnConfigured.value = false
  knowledgeSharedChecked.value = []
  showKnowledgeDialog.value = true
  loadingKnowledge.value = true
  try {
    const [catRes, srcRes, shareRes] = await Promise.all([
      listTenantKnowledgeCategories(currentTenant.value.tenant_id),
      getSubagentKnowledgeSources(currentTenant.value.tenant_id, agent.agent_id),
      getTenantKnowledgeShares(currentTenant.value.tenant_id),
    ])
    // 本租户分类（owner 为空）——只展示顶级分类，保持一级勾选现状（子分类文档归属顶级分类，共享顶级即共享全部）
    knowledgeCategories.value = (catRes.items || []).filter(c => c.parent_id == null).map(c => ({ ...c, owner_tenant_id: null }))
    // 已接入来源租户的共享分类（平台管理员跨租户浏览，带 owner 归属）
    const shareList = shareRes.data || []
    const sharedCatGroups: KnowledgeCategoryItem[][] = await Promise.all(
      shareList.map(async (st) => {
        try {
          const r = await listTenantKnowledgeCategories(st.from_tenant_id)
          // 共享分类同样只展示顶级分类
          return (r.items || []).filter(c => c.parent_id == null).map(c => ({
            ...c,
            owner_tenant_id: st.from_tenant_id,
            owner_company_name: st.from_company_name,
          }))
        } catch (e) {
          console.error('加载共享知识库分类失败:', e)
          return []
        }
      })
    )
    knowledgeCategories.value = [...knowledgeCategories.value, ...sharedCatGroups.flat()]
    // 回显已关联（含共享来源）
    if (srcRes.success && srcRes.data) {
      const keys = srcRes.data.map((s: KnowledgeSourceItem) =>
        `${s.owner_tenant_id || '__self__'}:${s.source_type}`
      )
      knowledgeOwnChecked.value = keys.filter(k => k.startsWith('__self__:'))
      knowledgeOwnConfigured.value = knowledgeOwnChecked.value.length > 0
      knowledgeSharedChecked.value = keys.filter(k => !k.startsWith('__self__:'))
    }
  } catch (e) {
    console.error('加载知识库关联失败:', e)
  } finally {
    loadingKnowledge.value = false
  }
}

async function handleSaveKnowledge() {
  if (savingKnowledge.value) return
  if (!currentTenant.value) return
  savingKnowledge.value = true
  knowledgeError.value = ''
  try {
    // 未配置（无自有栏目勾选）= 空自有项 = 检索侧默认全部栏目；共享项按勾选回传
    const effectiveKeys = [...(knowledgeOwnConfigured.value ? knowledgeOwnChecked.value : []), ...knowledgeSharedChecked.value]
    const sources: KnowledgeSourceItem[] = effectiveKeys.map(key => {
      const { owner, source_type } = parseSelectionKey(key)
      const cat = knowledgeCategories.value.find(c =>
        c.source_type === source_type && (c.owner_tenant_id || null) === owner
      )
      return {
        source_type,
        display_name: cat?.display_name || source_type,
        owner_tenant_id: owner,
      }
    })
    const res = await setSubagentKnowledgeSources(
      currentTenant.value.tenant_id,
      knowledgeAgentId.value,
      sources,
    )
    if (res.success) {
      toast.success(t('tenantMgmt.knowledgeSaved'))
      showKnowledgeDialog.value = false
    } else {
      knowledgeError.value = res.error || t('tenantMgmt.saveFailed')
    }
  } catch (e: any) {
    knowledgeError.value = e.message || t('tenantMgmt.saveFailed')
  } finally {
    savingKnowledge.value = false
  }
}

async function openConfigFileDialog(agent: AgentItem) {
  if (!currentTenant.value) return
  configFileAgentId.value = agent.agent_id
  configFileAgentName.value = agent.name
  configFileError.value = ''
  configFileStatus.value = null
  showConfigFileDialog.value = true
  try {
    const status = await getConfigFileStatus(currentTenant.value.tenant_id, agent.agent_id)
    configFileStatus.value = status as any
  } catch (e) {
    console.error('获取配置文件状态失败:', e)
  }
}

function triggerConfigFileInput() {
  configFileInputRef.value?.click()
}

function handleConfigFileSelect(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) doUploadConfigFile(file)
  input.value = ''
}

function handleConfigFileDrop(event: DragEvent) {
  const file = event.dataTransfer?.files?.[0]
  if (file) doUploadConfigFile(file)
}

async function doUploadConfigFile(file: File) {
  if (!currentTenant.value) return
  if (!file.name.endsWith('.md')) {
    configFileError.value = t('tenantMgmt.onlyMd')
    return
  }
  configFileUploading.value = true
  configFileError.value = ''
  try {
    const res = await uploadConfigFile(currentTenant.value.tenant_id, configFileAgentId.value, file)
    if (res.success) {
      toast.success(t('tenantMgmt.configFileUploaded'))
      const status = await getConfigFileStatus(currentTenant.value.tenant_id, configFileAgentId.value)
      configFileStatus.value = status as any
    }
  } catch (e: any) {
    configFileError.value = e.message || t('tenantMgmt.uploadFailed')
  } finally {
    configFileUploading.value = false
  }
}

async function handleDownloadConfigFile() {
  if (!currentTenant.value) return
  try {
    await downloadConfigFile(currentTenant.value.tenant_id, configFileAgentId.value)
  } catch (e: any) {
    toast.error(e.message || t('tenantMgmt.downloadFailed'))
  }
}

async function handleDeleteConfigFile() {
  if (deletingConfigFile.value) return
  if (!currentTenant.value) return
  if (!confirm(t('tenantMgmt.deleteConfigConfirm'))) return
  deletingConfigFile.value = true
  try {
    const res = await deleteConfigFile(currentTenant.value.tenant_id, configFileAgentId.value)
    if (res.success) {
      toast.success(t('tenantMgmt.configFileDeleted'))
      configFileStatus.value = null
    }
  } catch (e: any) {
    toast.error(e.message || t('tenantMgmt.deleteFailed'))
  } finally {
    deletingConfigFile.value = false
  }
}

function validateTenantCodeFormat() {
  const code = formData.value.tenant_code || ''
  if (!code) {
    tenantCodeError.value = ''
    return true
  }
  if (!/^[A-Za-z0-9]{4,8}$/.test(code)) {
    tenantCodeError.value = t('tenantMgmt.tenantCodeFormatError')
    return false
  }
  tenantCodeError.value = ''
  return true
}

async function checkTenantCodeUnique() {
  if (!isEdit.value) {
    const code = (formData.value.tenant_code || '').toUpperCase()
    if (!code || !/^[A-Z0-9]{4,8}$/.test(code)) {
      return
    }
  }
}

async function handleSubmit() {
  if (submitting.value) return
  if (!formData.value.company_name?.trim()) {
    formError.value = t('tenantMgmt.companyNameRequired')
    return
  }
  if (!isEdit.value && !formData.value.tenant_code?.trim()) {
    formError.value = t('tenantMgmt.tenantCodeRequired')
    return
  }
  if (!isEdit.value && !validateTenantCodeFormat()) {
    formError.value = t('tenantMgmt.tenantCodeInvalid')
    return
  }
  submitting.value = true
  formError.value = ''
  try {
    let result
    let createdTenantId = null
    if (isEdit.value && currentTenant.value) {
      result = await updateTenant(currentTenant.value.tenant_id, formData.value)
    } else {
      result = await createTenant(formData.value)
      if (result.success && result.tenant?.tenant_id) {
        createdTenantId = result.tenant.tenant_id
      }
    }
    if (!result.success) {
      formError.value = result.message || result.error || t('tenantMgmt.operationFailed')
      submitting.value = false
      return
    }
    const targetTenantId = isEdit.value ? currentTenant.value?.tenant_id : createdTenantId
    if (targetTenantId) {
      await setTenantAgentPermissions(targetTenantId, selectedAgentIds.value)
    }
    // LLM 提供者开关与主保存分离：仅在编辑且值变化时调用；失败不阻塞主保存结果
    if (isEdit.value && currentTenant.value && allowLlmEdit.value !== allowLlmEditInitial) {
      try {
        await setTenantLlmProviderEdit(currentTenant.value.tenant_id, allowLlmEdit.value)
        allowLlmEditInitial = allowLlmEdit.value
      } catch (llmErr: any) {
        formError.value = llmErr?.message || t('tenantMgmt.llmEditSaveFailed')
        submitting.value = false
        return
      }
    }
    if (result.message) {
      toast.success(result.message)
    }
    showFormDialog.value = false
    await clientRefresh()
  } catch (e: any) {
    formError.value = e.message || t('tenantMgmt.operationFailed')
  } finally {
    submitting.value = false
  }
}

async function handleDelete(tenant: any) {
  if (deletingTenant.value) return
  const isPurge = tenant.status === TenantStatus.DEACTIVATED
  const tip = isPurge
    ? t('tenantMgmt.purgeConfirm', { name: tenant.company_name })
    : t('tenantMgmt.deleteConfirm', { name: tenant.company_name })
  if (!confirm(tip)) return
  deletingTenant.value = true
  try {
    await deleteTenant(tenant.tenant_id)
    await clientRefresh()
  } catch (e: any) {
    toast.error(e.message || t('tenantMgmt.deleteFailed'))
  } finally {
    deletingTenant.value = false
  }
}

function getStatusLabel(status: number | string | undefined): string {
  if (status === undefined || status === null) return t('tenantMgmt.unknown')
  const strStatus = String(status)
  const info = TenantStatusMap[strStatus as TenantStatus]
  return info ? t(info.labelKey) : t('tenantMgmt.unknown')
}

function getStatusClass(status: number | string | undefined): string {
  if (status === undefined || status === null) return 'bg-gray-100 text-gray-600'
  const strStatus = String(status)
  const info = TenantStatusMap[strStatus as TenantStatus]
  if (info?.color === 'green') return 'bg-success-100 text-success-700'
  if (info?.color === 'red') return 'bg-danger-100 text-danger-700'
  return 'bg-gray-100 text-gray-600'
}

function getTenantTypeLabel(tenantType: string | undefined | null): string {
  const info = (TenantTypeMap as Record<string, { labelKey: string }>)[String(tenantType ?? TenantType.TEST)]
  return info ? t(info.labelKey) : t('tenantMgmt.testTenant')
}

function getTenantTypeClass(tenantType: string | undefined | null): string {
  const info = (TenantTypeMap as Record<string, { color: string }>)[String(tenantType ?? TenantType.TEST)]
  return info?.color === 'green' ? 'bg-success-100 text-success-700' : 'bg-gray-100 text-gray-600'
}

function getTenantUrl(tenantId: string): string {
  return `${window.location.origin}/t/${tenantId}`
}

function getAgentChatUrl(tenantId: string, agentId: string): string {
  if (agentId === 'main') {
    return `${window.location.origin}/t/${tenantId}/chat`
  }
  return `${window.location.origin}/t/${tenantId}/chat/${agentId}`
}

async function copyTenantUrl(tenantId: string) {
  const url = getTenantUrl(tenantId)
  try {
    await navigator.clipboard.writeText(url)
    toast.success(t('tenantMgmt.copySuccess'))
  } catch (e) {
    const textarea = document.createElement('textarea')
    textarea.value = url
    document.body.appendChild(textarea)
    textarea.select()
    document.execCommand('copy')
    document.body.removeChild(textarea)
    toast.success(t('tenantMgmt.copySuccess'))
  }
}

onMounted(() => {
  // 仪表盘"续费提醒"卡片跳转 ?renewal=1 进入时启用待续费过滤
  renewalFilter.value = route.query.renewal === '1'
  loadAllTenants().then(() => applyFilterAndPagination())
})
</script>
