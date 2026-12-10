<template>
  <div class="page-container bg-canvas" v-bind="$attrs">
    <AppHeader
      :title="$t('saasChannel.tenantUserManager.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    />

    <div class="page-content p-6">
      <div class="page-toolbar">
          <div class="page-toolbar-left">
            <BaseInput v-model="searchKeyword" :placeholder="$t('saasChannel.tenantUserManager.toolbar.searchPlaceholder')" size="sm" class="w-80" @keyup.enter="handleSearchWrapper(searchKeyword)" />
            <BaseButton size="sm" @click="handleSearchWrapper(searchKeyword)">{{ $t('common.button.search') }}</BaseButton>
          </div>
          <div class="page-toolbar-right">
            <BaseButton :disabled="batchDeletingUsers || selectedArr.length === 0" intent="danger" @click="handleBatchDelete">{{ $t('common.button.batchDelete') }} ({{ selectedArr.length }})</BaseButton>
            <BaseButton intent="secondary" @click="showImport = true">{{ $t('saasChannel.tenantUserManager.toolbar.csvImport') }}</BaseButton>
            <BaseButton @click="openAddUser">{{ $t('saasChannel.tenantUserManager.toolbar.addUser') }}</BaseButton>
          </div>
        </div>

        <div v-if="loading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>

        <template v-else-if="filteredUsers.length > 0">
          <div class="table-scroll-wrapper">
            <BaseTable :columns="columns" :data="pagedUsers" row-key="mapping_id">
              <!-- 表头全选框 -->
              <template #checkbox_header>
                <input
                  type="checkbox"
                  :checked="isAllSelected(pagedUsers)"
                  @change="(e: Event) => toggleAll(pagedUsers, (e.target as HTMLInputElement).checked)"
                />
              </template>
              <!-- 行选择框 -->
              <template #checkbox="{ row }">
                <input
                  type="checkbox"
                  :checked="isSelected(row)"
                  @change="() => toggleRow(row)"
                />
              </template>
              <template #index="{ index }">{{ seqNumber(index) }}</template>
              <template #username="{ row }">{{ row.username || '-' }}</template>
              <template #phone="{ row }">{{ row.phone || '-' }}</template>
              <template #department="{ row }">{{ row.department || '-' }}</template>
              <template #role="{ row }">
                <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium"
                  :class="row.role === 'platform_admin' || row.role === 'tenant_admin' ? 'bg-primary-100 text-primary-700' : 'bg-gray-100 text-gray-700'">
                  {{ row.role == 'platform_admin' ? $t('saasChannel.tenantUserManager.role.platformAdmin') : row.role == 'tenant_admin' ? $t('saasChannel.tenantUserManager.role.tenantAdmin') :  $t('saasChannel.tenantUserManager.role.user') }}
                </span>
                <span v-if="row.source" class="ml-1 inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-info-100 text-info-700">
                  {{ getUserSourceInfo(row.source).label }}
                </span>
              </template>
              <template #agent_auth="{ row }">
                <span v-if="row.role === 'platform_admin' || row.role === 'tenant_admin'"
                  class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-primary-100 text-primary-700">
                  {{ $t('saasChannel.tenantUserManager.agentAuth.allDefault') }}
                </span>
                <span v-else-if="row.agent_count > 0"
                  class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-success-100 text-success-700">
                  {{ $t('saasChannel.tenantUserManager.agentAuth.authorizedCount', { count: row.agent_count }) }}
                </span>
                <span v-else
                  class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-danger-100 text-danger-700">
                  {{ $t('saasChannel.tenantUserManager.agentAuth.notAuthorized') }}
                </span>
              </template>
              <template #actions="{ row }">
                <div class="flex gap-2">
                  <template v-if="!row.source">
                    <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openEditDialog(row)">{{ $t('common.button.edit') }}</BaseButton>
                    <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="resettingPassword" @click="handleResetPassword(row)">{{ $t('saasChannel.tenantUserManager.actions.resetPassword') }}</BaseButton>
                    <BaseButton intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs" :disabled="removingUser" @click="handleRemove(row.user_id)">{{ $t('common.button.delete') }}</BaseButton>
                  </template>
                  <BaseButton intent="ghost" size="sm" class="whitespace-nowrap text-xs" @click="openAbusePolicy(row)">{{ $t('saasChannel.tenantUserManager.actions.abuseSettings') }}</BaseButton>
                  <BaseButton
                    v-if="row.status !== 'suspended'"
                    intent="danger-ghost" size="sm" class="whitespace-nowrap text-xs"
                    :disabled="togglingUserStatus"
                    @click="handleToggleUserStatus(row, 'suspended')"
                  >{{ $t('saasChannel.tenantUserManager.actions.suspend') }}</BaseButton>
                  <BaseButton
                    v-else
                    intent="ghost" size="sm" class="whitespace-nowrap text-xs"
                    :disabled="togglingUserStatus"
                    @click="handleToggleUserStatus(row, 'active')"
                  >{{ $t('saasChannel.tenantUserManager.actions.enable') }}</BaseButton>
                </div>
              </template>
            </BaseTable>
          </div>

          <BasePagination
            :total="total"
            v-model:currentPage="currentPage"
            v-model:pageSize="pageSize"
            @change="loadUsers"
          />
        </template>

        <div v-else class="text-center py-12 text-muted">
          <p class="text-lg mb-2">{{ $t('saasChannel.tenantUserManager.empty.noUsers') }}</p>
          <p class="text-sm">{{ $t('saasChannel.tenantUserManager.empty.hint') }}</p>
        </div>
      </div>
    </div>

    <!-- 重置密码结果弹窗：临时密码仅显示一次 -->
    <BaseModal v-model="showResetResult" :title="$t('saasChannel.tenantUserManager.resetPassword.resultTitle')" size="md" :close-on-overlay="false">
      <div class="space-y-4">
        <p class="text-sm text-default">
          {{ $t('saasChannel.tenantUserManager.resetPassword.resultFor', { name: resetTargetName }) }}
        </p>
        <div class="flex items-center gap-2">
          <code class="flex-1 px-3 py-2 bg-gray-100 rounded-lg font-mono text-base text-default select-all">{{ resetTempPassword }}</code>
          <BaseButton intent="secondary" size="md" @click="copyTempPassword">{{ $t('saasChannel.tenantUserManager.resetPassword.copy') }}</BaseButton>
        </div>
        <p class="text-xs text-muted">{{ $t('saasChannel.tenantUserManager.resetPassword.resultHint') }}</p>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showResetResult = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 添加用户弹窗 -->
    <BaseModal v-model="showAdd" :title="$t('saasChannel.tenantUserManager.toolbar.addUser')" size="lg">
      <!-- Tab 页签 -->
      <div class="mb-4 border-b border-default">
        <div class="flex gap-6">
          <button
            type="button"
            :class="['pb-2 text-sm font-medium border-b-2 transition-colors', activeTab === 'basic' ? 'text-primary-600 border-primary-600' : 'text-muted border-transparent hover:text-default hover:border-hover']"
            @click="activeTab = 'basic'"
          >{{ $t('saasChannel.tenantUserManager.form.basicInfo') }}</button>
          <button
            type="button"
            :class="['pb-2 text-sm font-medium border-b-2 transition-colors', activeTab === 'agents' ? 'text-primary-600 border-primary-600' : 'text-muted border-transparent hover:text-default hover:border-hover']"
            @click="activeTab = 'agents'"
          >{{ $t('saasChannel.tenantUserManager.agentAuth.header') }} <span v-if="addForm.role !== 'tenant_admin' && addForm.role !== 'platform_admin' && selectedAgentIds.length > 0" class="ml-1 text-xs">({{ selectedAgentIds.length }})</span></button>
        </div>
      </div>

      <!-- 基本信息 Tab -->
      <div v-show="activeTab === 'basic'" class="space-y-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.username') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="addForm.username" :placeholder="$t('saasChannel.tenantUserManager.form.usernamePlaceholder')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.phone') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="addForm.phone" :placeholder="$t('saasChannel.tenantUserManager.form.phonePlaceholder')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.department') }}</label>
          <BaseInput v-model="addForm.department" :placeholder="$t('saasChannel.tenantUserManager.form.optional')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.role') }}</label>
          <BaseSelect v-model="addForm.role">
            <option value="user">{{ $t('saasChannel.tenantUserManager.role.user') }}</option>
            <option value="tenant_admin">{{ $t('saasChannel.tenantUserManager.role.tenantAdmin') }}</option>
          </BaseSelect>
        </div>
      </div>

      <!-- 数字员工授权 Tab -->
      <div v-show="activeTab === 'agents'">
        <div v-if="addForm.role === 'tenant_admin' || addForm.role === 'platform_admin'" class="text-sm text-muted">
          {{ $t('saasChannel.tenantUserManager.form.tenantAdminHint') }}
        </div>
        <div v-else-if="loadingAgents" class="text-center py-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <div v-else-if="availableAgents.length === 0" class="text-sm text-muted">
          {{ $t('saasChannel.tenantUserManager.form.noAgents') }}
        </div>
        <div v-else>
          <div class="flex items-center justify-between mb-2">
            <label class="flex items-center cursor-pointer text-sm text-default">
              <input
                type="checkbox"
                :checked="selectedAgentIds.length === availableAgents.length"
                @change="toggleAllAgents"
                class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
              />
              <span class="ml-2">{{ $t('saasChannel.tenantUserManager.form.selectAll') }}</span>
            </label>
            <span class="text-xs text-muted">{{ $t('saasChannel.tenantUserManager.form.selectedCount', { selected: selectedAgentIds.length, total: availableAgents.length }) }}</span>
          </div>
          <div class="space-y-1 py-1">
            <label v-for="agent in availableAgents" :key="agent.agent_id" class="flex items-center p-2 hover:bg-surface-hover rounded cursor-pointer">
              <input
                type="checkbox"
                :checked="selectedAgentIds.includes(agent.agent_id)"
                @change="toggleAgentSelection(agent.agent_id)"
                class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
              />
              <div class="ml-3 flex-1">
                <div class="text-sm font-medium text-default">{{ agent.name }}</div>
                <div v-if="agent.description" class="text-xs text-muted">{{ agent.description }}</div>
              </div>
              <span class="ml-2 text-xs px-1.5 py-0.5 rounded"
                :class="agent.type === 'builtin' ? 'bg-info-100 text-info-700' : 'bg-success-100 text-success-700'">
                {{ agent.type === 'builtin' ? $t('saasChannel.tenantUserManager.form.builtin') : $t('saasChannel.tenantUserManager.form.custom') }}
              </span>
            </label>
          </div>
        </div>
      </div>

      <div v-if="addError" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ addError }}</div>
      <template #footer>
        <BaseButton intent="secondary" @click="showAdd = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="adding" @click="handleAddUser">{{ adding ? $t('saasChannel.tenantUserManager.form.adding') : $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- CSV 导入弹窗 -->
    <BaseModal v-model="showImport" :title="$t('saasChannel.tenantUserManager.import.title')" size="md">
      <div class="mb-4">
        <p class="text-sm text-muted mb-2">{{ $t('saasChannel.tenantUserManager.import.formatHint') }}</p>
        <input type="file" accept=".csv" @change="onFileSelect" ref="fileInput"
          class="w-full text-sm text-muted file:mr-4 file:py-2 file:px-4 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary-50 file:text-primary-700 hover:file:bg-primary-100" />
      </div>
      <div v-if="importResult" class="mb-4 p-3 bg-canvas rounded-lg text-sm">
        <p class="text-success-600">{{ $t('saasChannel.tenantUserManager.import.importedCount', { imported: importResult.imported, total: importResult.total }) }}</p>
        <p v-if="importResult.errors?.length" class="text-danger-600 mt-1">
          <span v-for="(err, i) in importResult.errors" :key="i">{{ err }}<br /></span>
        </p>
      </div>
      <div v-if="importError" class="mb-4 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">{{ importError }}</div>
      <template #footer>
        <BaseButton intent="secondary" @click="showImport = false">{{ $t('common.button.close') }}</BaseButton>
        <BaseButton :disabled="!importFile || importing" @click="handleImport">{{ importing ? $t('saasChannel.tenantUserManager.import.importing') : $t('saasChannel.tenantUserManager.import.startImport') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 编辑用户弹窗 -->
    <BaseModal v-model="showEditDialog" :title="$t('saasChannel.tenantUserManager.form.editTitle')" size="lg">
      <!-- Tab 页签 -->
      <div class="mb-4 border-b border-default">
        <div class="flex gap-6">
          <button
            type="button"
            :class="['pb-2 text-sm font-medium border-b-2 transition-colors', activeTab === 'basic' ? 'text-primary-600 border-primary-600' : 'text-muted border-transparent hover:text-default hover:border-hover']"
            @click="activeTab = 'basic'"
          >{{ $t('saasChannel.tenantUserManager.form.basicInfo') }}</button>
          <button
            type="button"
            :class="['pb-2 text-sm font-medium border-b-2 transition-colors', activeTab === 'agents' ? 'text-primary-600 border-primary-600' : 'text-muted border-transparent hover:text-default hover:border-hover']"
            @click="activeTab = 'agents'"
          >{{ $t('saasChannel.tenantUserManager.agentAuth.header') }} <span v-if="editForm.role !== 'platform_admin' && editForm.role !== 'tenant_admin' && selectedAgentIds.length > 0" class="ml-1 text-xs">({{ selectedAgentIds.length }})</span></button>
        </div>
      </div>

      <!-- 基本信息 Tab -->
      <div v-show="activeTab === 'basic'" class="grid grid-cols-2 gap-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.username') }}</label>
          <BaseInput v-model="editForm.username" :placeholder="$t('saasChannel.tenantUserManager.form.usernamePlaceholder')" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.phone') }}</label>
          <BaseInput :model-value="editForm.phone" disabled class="bg-gray-50" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasChannel.tenantUserManager.form.role') }} <span class="text-danger-500">*</span></label>
          <BaseSelect v-model="editForm.role">
            <option value="user">{{ $t('saasChannel.tenantUserManager.role.user') }}</option>
            <option value="tenant_admin">{{ $t('saasChannel.tenantUserManager.role.tenantAdmin') }}</option>
          </BaseSelect>
        </div>
      </div>

      <!-- 数字员工授权 Tab -->
      <div v-show="activeTab === 'agents'">
        <div v-if="editForm.role === 'platform_admin' || editForm.role === 'tenant_admin'" class="text-sm text-muted">
          {{ $t('saasChannel.tenantUserManager.form.tenantAdminHint') }}
        </div>
        <div v-else-if="loadingAgents" class="text-center py-4 text-muted text-sm">{{ $t('common.state.loading') }}</div>
        <div v-else-if="availableAgents.length === 0" class="text-sm text-muted">
          {{ $t('saasChannel.tenantUserManager.form.noAgents') }}
        </div>
        <div v-else>
          <div class="flex items-center justify-between mb-2">
            <label class="flex items-center cursor-pointer text-sm text-default">
              <input
                type="checkbox"
                :checked="availableAgents.length > 0 && selectedAgentIds.length === availableAgents.length"
                @change="toggleAllAgents"
                class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
              />
              <span class="ml-2">{{ $t('saasChannel.tenantUserManager.form.selectAll') }}</span>
            </label>
            <span class="text-xs text-muted">{{ $t('saasChannel.tenantUserManager.form.selectedCount', { selected: selectedAgentIds.length, total: availableAgents.length }) }}</span>
          </div>
          <div class="space-y-1 py-1">
            <label v-for="agent in availableAgents" :key="agent.agent_id" class="flex items-center p-2 hover:bg-surface-hover rounded cursor-pointer">
              <input
                type="checkbox"
                :checked="selectedAgentIds.includes(agent.agent_id)"
                @change="toggleAgentSelection(agent.agent_id)"
                class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
              />
              <div class="ml-3 flex-1">
                <div class="text-sm font-medium text-default">{{ agent.name }}</div>
                <div v-if="agent.description" class="text-xs text-muted">{{ agent.description }}</div>
              </div>
              <span class="ml-2 text-xs px-1.5 py-0.5 rounded"
                :class="agent.type === 'builtin' ? 'bg-info-100 text-info-700' : 'bg-success-100 text-success-700'">
                {{ agent.type === 'builtin' ? $t('saasChannel.tenantUserManager.form.builtin') : $t('saasChannel.tenantUserManager.form.custom') }}
              </span>
            </label>
          </div>
        </div>
      </div>

      <div v-if="editError" class="mt-3 p-2 bg-danger-50 border border-danger-200 rounded text-danger-600 text-sm">
        {{ editError }}
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showEditDialog = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="savingEdit" @click="handleSaveEdit">{{ savingEdit ? $t('common.state.saving') : $t('common.button.save') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- 防滥用设置弹窗 -->
    <BaseModal v-model="showAbusePolicy" :title="$t('saasChannel.tenantUserManager.abuse.title', { name: abuseUser?.username || abuseUser?.nickname || abuseUser?.user_id || '' })" size="lg">
      <AbusePolicyEditor
        v-if="showAbusePolicy && abuseUser"
        scope-type="user"
        :scope-id="abuseUser.user_id"
        @saved="toast.success($t('saasChannel.tenantUserManager.abuse.savedToast'))"
      />
    </BaseModal>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, inject } from 'vue'

// 禁用属性继承，因为组件通过 RouterView 异步加载时会触发多根渲染警告
defineOptions({
  inheritAttrs: false,
})
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import { usePageContext } from '@/composables/usePageContext'
import { useTableSelection } from '@/composables/useTableSelection'
import { listTenantUsers, createTenantUser, batchImportUsers, removeTenantUser, updateTenantUser, resetTenantUserPassword } from '@/api/saasTenant'
import { updateUserStatus } from '@/api/abuse'
import AbusePolicyEditor from '@/components/saas/AbusePolicyEditor.vue'
import { getTenantAvailableUserAgents, getUserAgentPermissions, setUserAgentPermissions, type AgentItem } from '@/api/saasPermissions'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { getUserSourceInfo } from '@/api/enums'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { t } = useI18n()
const tenantId = computed(() => route.params.tenant_id as string)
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

// 列头文案走 i18n，computed 保证语言切换时表头即时刷新
const columns = computed(() => [
  { key: 'checkbox', label: '', width: '40px' },
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'username', label: t('saasChannel.tenantUserManager.form.username') },
  { key: 'phone', label: t('saasChannel.tenantUserManager.form.phone') },
  { key: 'department', label: t('saasChannel.tenantUserManager.form.department') },
  { key: 'role', label: t('saasChannel.tenantUserManager.form.role') },
  { key: 'agent_auth', label: t('saasChannel.tenantUserManager.agentAuth.header') },
  { key: 'actions', label: t('common.table.actions'), width: '300px', thAlign: 'center' as const },
])

const loading = ref(true)
const users = ref<any[]>([])
const showAdd = ref(false)
const adding = ref(false)
const addError = ref('')
const showImport = ref(false)
const importing = ref(false)
const importError = ref('')
const importFile = ref<File | null>(null)
const importResult = ref<{ imported: number; total: number; errors?: string[] } | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)

const addForm = ref({ phone: '', username: '', department: '', role: 'user' })

const activeTab = ref<'basic' | 'agents'>('basic')

const showEditDialog = ref(false)
const editForm = ref({ user_id: '', username: '', phone: '', role: 'user' })
const currentUser = ref<{ username: string; role: string } | null>(null)
const availableAgents = ref<AgentItem[]>([])
const selectedAgentIds = ref<string[]>([])
const loadingAgents = ref(false)
const savingEdit = ref(false)
const removingUser = ref(false)
const togglingUserStatus = ref(false)
const batchDeletingUsers = ref(false)
const editError = ref('')
// 重置密码
const resettingPassword = ref(false)
const showResetResult = ref(false)
const resetTempPassword = ref('')
const resetTargetName = ref('')

async function handleResetPassword(row: any) {
  if (resettingPassword.value) return
  const name = row.username || row.phone || row.user_id
  if (!confirm(t('saasChannel.tenantUserManager.resetPassword.confirm', { name }))) return
  resettingPassword.value = true
  try {
    const res = await resetTenantUserPassword(row.user_id)
    if (res.success && res.temp_password) {
      resetTempPassword.value = res.temp_password
      resetTargetName.value = name
      showResetResult.value = true
    } else {
      toast.error(res.message || t('saasChannel.tenantUserManager.resetPassword.failed'))
    }
  } catch (e: any) {
    toast.error(e?.message || t('saasChannel.tenantUserManager.resetPassword.failed'))
  } finally {
    resettingPassword.value = false
  }
}

async function copyTempPassword() {
  try {
    await navigator.clipboard.writeText(resetTempPassword.value)
    toast.success(t('saasChannel.tenantUserManager.resetPassword.copied'))
  } catch {
    toast.error(t('saasChannel.tenantUserManager.resetPassword.copyFailed'))
  }
}

const total = ref(0)
const { currentPage, pageSize, searchKeyword, seqNumber, handleSearch } =
  usePageContext(async () => {
    await loadUsers()
  })

// 批量选择
const { selectedArr, isAllSelected, toggleAll, toggleRow, clearSelection, isSelected } = useTableSelection<any>({
  getRowId: (row) => row.user_id
})

const filteredUsers = computed(() => {
  if (!searchKeyword.value) return users.value
  const kw = searchKeyword.value.toLowerCase()
  return users.value.filter((u: any) =>
    (u.username || '').toLowerCase().includes(kw) ||
    (u.phone || '').toLowerCase().includes(kw)
  )
})

const pagedUsers = computed(() => {
  total.value = filteredUsers.value.length
  const start = (currentPage.value - 1) * pageSize.value
  return filteredUsers.value.slice(start, start + pageSize.value)
})

function openAddUser() {
  addForm.value = { phone: '', username: '', department: '', role: 'user' }
  addError.value = ''
  activeTab.value = 'basic'
  selectedAgentIds.value = []
  availableAgents.value = []
  loadingAgents.value = true
  showAdd.value = true
  ;(async () => {
    try {
      const res = await getTenantAvailableUserAgents()
      if (res.success && res.data) {
        availableAgents.value = res.data
        selectedAgentIds.value = res.data.map(a => a.agent_id)
      }
    } catch (e) {
      console.error('加载数字员工列表失败:', e)
    } finally {
      loadingAgents.value = false
    }
  })()
}

function openEditDialog(user: any) {
  editForm.value = { user_id: user.user_id, username: user.username, phone: user.phone, role: user.role || 'user' }
  currentUser.value = { username: user.username, role: user.role || 'user' }
  selectedAgentIds.value = []
  loadingAgents.value = true
  editError.value = ''
  activeTab.value = 'basic'
  showEditDialog.value = true
  ;(async () => {
    try {
      const [availableRes, permissionsRes] = await Promise.all([
        getTenantAvailableUserAgents(),
        getUserAgentPermissions(user.user_id),
      ])
      if (availableRes.success && availableRes.data) {
        availableAgents.value = availableRes.data
      }
      if (permissionsRes.success && permissionsRes.data) {
        selectedAgentIds.value = permissionsRes.data.agent_ids || []
      }
    } catch (e) {
      console.error('加载数据失败:', e)
      editError.value = t('saasChannel.tenantUserManager.message.loadFailed')
    } finally {
      loadingAgents.value = false
    }
  })()
}

function toggleAgentSelection(agentId: string) {
  const index = selectedAgentIds.value.indexOf(agentId)
  if (index >= 0) {
    selectedAgentIds.value.splice(index, 1)
  } else {
    selectedAgentIds.value.push(agentId)
  }
}

function toggleAllAgents() {
  if (selectedAgentIds.value.length === availableAgents.value.length) {
    selectedAgentIds.value = []
  } else {
    selectedAgentIds.value = availableAgents.value.map(a => a.agent_id)
  }
}

async function handleSaveEdit() {
  if (savingEdit.value) return
  if (!editForm.value.user_id) return
  if (editForm.value.role !== 'platform_admin' && editForm.value.role !== 'tenant_admin' && selectedAgentIds.value.length === 0) {
    editError.value = t('saasChannel.tenantUserManager.message.agentRequired')
    activeTab.value = 'agents'
    return
  }
  savingEdit.value = true
  editError.value = ''
  try {
    // 保存基本信息
    const updates: { username?: string; role?: string } = {}
    if (editForm.value.username !== currentUser.value?.username) {
      updates.username = editForm.value.username
    }
    if (editForm.value.role !== currentUser.value?.role) {
      updates.role = editForm.value.role
    }
    if (Object.keys(updates).length > 0) {
      const res = await updateTenantUser(editForm.value.user_id, updates)
      if (!res.success) {
        editError.value = t('saasChannel.tenantUserManager.message.saveUserFailed')
        savingEdit.value = false
        return
      }
    }

    // 保存授权（仅对非管理员）
    if (editForm.value.role !== 'tenant_admin' && editForm.value.role !== 'platform_admin') {
      const currentUserId = editForm.value.user_id
      await setUserAgentPermissions(currentUserId, selectedAgentIds.value)
    }

    showEditDialog.value = false
    await loadUsers()
    toast.success(t('saasChannel.tenantUserManager.message.saveSuccess'))
  } catch (e: any) {
    editError.value = e.message || t('saasChannel.tenantUserManager.message.saveFailed')
  } finally {
    savingEdit.value = false
  }
}

function onFileSelect(e: Event) {
  const target = e.target as HTMLInputElement
  importFile.value = target.files?.[0] || null
  importResult.value = null
  importError.value = ''
}

async function loadUsers() {
  loading.value = true
  try {
    const res = await listTenantUsers()
    users.value = res.users || []
  } catch (e) {
    console.error('加载用户列表失败:', e)
  } finally {
    loading.value = false
  }
}

// 搜索时清空选择
async function handleSearchWrapper(keyword: string) {
  clearSelection()
  await handleSearch(keyword)
}

async function handleAddUser() {
  if (adding.value) return
  if (!addForm.value.phone) {
    addError.value = t('saasChannel.tenantUserManager.message.phoneRequired')
    return
  }
  if (!/^\d{11}$/.test(addForm.value.phone)) {
    addError.value = t('saasChannel.tenantUserManager.message.phoneInvalid')
    return
  }
  if (!addForm.value.username) {
    addError.value = t('saasChannel.tenantUserManager.message.usernameRequired')
    return
  }
  if (addForm.value.role !== 'tenant_admin' && addForm.value.role !== 'platform_admin' && selectedAgentIds.value.length === 0) {
    addError.value = t('saasChannel.tenantUserManager.message.agentRequired')
    activeTab.value = 'agents'
    return
  }
  adding.value = true
  addError.value = ''
  try {
    const res = await createTenantUser({ ...addForm.value, tenant_id: tenantId.value })
    const newUserId = res.user?.user_id
    if (res.success && newUserId && addForm.value.role !== 'tenant_admin' && addForm.value.role !== 'platform_admin') {
      await setUserAgentPermissions(newUserId, selectedAgentIds.value)
    }
    showAdd.value = false
    await loadUsers()
    toast.success(t('saasChannel.tenantUserManager.message.addSuccess'))
  } catch (e: any) {
    addError.value = e.message || t('saasChannel.tenantUserManager.message.addFailed')
  } finally {
    adding.value = false
  }
}

async function handleImport() {
  if (importing.value) return
  if (!importFile.value) return
  importing.value = true
  importError.value = ''
  importResult.value = null
  try {
    importResult.value = await batchImportUsers(importFile.value)
    await loadUsers()
    toast.success(t('saasChannel.tenantUserManager.message.importSuccess'))
  } catch (e: any) {
    importError.value = e.message || t('saasChannel.tenantUserManager.message.importFailed')
  } finally {
    importing.value = false
  }
}

async function handleRemove(userId: string) {
  if (removingUser.value) return
  if (!confirm(t('saasChannel.tenantUserManager.message.deleteConfirm'))) return
  removingUser.value = true
  try {
    await removeTenantUser(userId)
    await loadUsers()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.tenantUserManager.message.deleteFailed'))
  } finally {
    removingUser.value = false
  }
}

// 防滥用设置弹窗
const showAbusePolicy = ref(false)
const abuseUser = ref<any>(null)

function openAbusePolicy(user: any) {
  abuseUser.value = user
  showAbusePolicy.value = true
}

async function handleToggleUserStatus(user: any, status: 'active' | 'suspended') {
  if (togglingUserStatus.value) return
  const name = user.nickname || user.username || user.phone || user.user_id
  const tip = status === 'suspended'
    ? t('saasChannel.tenantUserManager.message.suspendConfirm', { name })
    : t('saasChannel.tenantUserManager.message.enableConfirm', { name })
  if (!confirm(tip)) return
  togglingUserStatus.value = true
  try {
    await updateUserStatus(user.user_id, status)
    toast.success(status === 'suspended' ? t('saasChannel.tenantUserManager.message.suspended') : t('saasChannel.tenantUserManager.message.enabled'))
    await loadUsers()
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.tenantUserManager.message.updateStatusFailed'))
  } finally {
    togglingUserStatus.value = false
  }
}

async function handleBatchDelete() {
  if (batchDeletingUsers.value) return
  if (selectedArr.value.length === 0) return
  // 批量删除时过滤掉外部用户（source 非空）
  const removable = users.value.filter(
    (u: any) => selectedArr.value.includes(u.user_id) && !u.source
  )
  const skipped = selectedArr.value.length - removable.length
  if (removable.length === 0) {
    toast.error(t('saasChannel.tenantUserManager.message.allExternal'))
    return
  }
  const tip = skipped > 0
    ? t('saasChannel.tenantUserManager.message.batchDeleteConfirmSkipped', { total: selectedArr.value.length, skipped, removable: removable.length })
    : t('saasChannel.tenantUserManager.message.batchDeleteConfirm', { count: removable.length })
  if (!confirm(tip)) return
  batchDeletingUsers.value = true
  try {
    for (const userId of removable.map((u: any) => u.user_id)) {
      await removeTenantUser(userId)
    }
    clearSelection()
    await loadUsers()
    toast.success(t('saasChannel.tenantUserManager.message.batchDeleteSuccess'))
  } catch (e: any) {
    toast.error(e.message || t('saasChannel.tenantUserManager.message.batchDeleteFailed'))
  } finally {
    batchDeletingUsers.value = false
  }
}

onMounted(() => { loadUsers() })
</script>
