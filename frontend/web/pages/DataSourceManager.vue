<template>
  <div class="p-6 max-w-[1400px] mx-auto h-full overflow-y-auto w-full">
    <!-- 页面门禁：数据源管理仅管理员可用，普通用户隐藏（含直连 URL 场景） -->
    <div v-if="authState === 'checking'" class="flex items-center justify-center py-12 text-sm text-muted">
      {{ $t('common.state.loading') }}
    </div>
    <div v-else-if="authState === 'denied'" class="flex items-center justify-center py-12 text-sm text-muted">
      {{ $t('saasTenant.dataSource.adminOnly') }}
    </div>
    <template v-else>
    <!-- Tab switcher -->
    <div class="flex gap-1 mb-5 border-b border-default">
      <button
        :class="[
          'px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors cursor-pointer',
          activeTab === 'schemas'
            ? 'border-primary-500 text-primary-600'
            : 'border-transparent text-muted hover:text-default'
        ]"
        @click="activeTab = 'schemas'"
      >
        {{ $t('saasTenant.dataSource.tabSchemas') }}
      </button>
      <button
        :class="[
          'px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors cursor-pointer',
          activeTab === 'connectors'
            ? 'border-primary-500 text-primary-600'
            : 'border-transparent text-muted hover:text-default'
        ]"
        @click="activeTab = 'connectors'"
      >
        {{ $t('saasTenant.dataSource.tabConnectors') }}
      </button>
    </div>

    <!-- Tab: Schemas -->
    <div v-if="activeTab === 'schemas'">
      <div class="flex justify-between items-center mb-4">
        <div class="flex gap-2 items-center">
          <BaseInput v-model="searchQuery" :placeholder="$t('saasTenant.dataSource.searchTablePlaceholder')" @keyup.enter="searchSchemas" />
          <BaseButton :disabled="searching" @click="searchSchemas">
            {{ searching ? $t('saasTenant.dataSource.searching') : $t('common.button.search') }}
          </BaseButton>
          <BaseButton v-if="searched" intent="secondary" @click="clearSearch">{{ $t('saasTenant.dataSource.showAll') }}</BaseButton>
        </div>
        <!-- 工具栏：管理关联关系（次要）在前，导入数据（主按钮）在最右（对照原型 list 场景） -->
        <div class="flex gap-2">
          <BaseButton intent="secondary" @click="openRelationsDialog()">{{ $t('saasTenant.dataSource.manageRelations') }}</BaseButton>
          <BaseButton @click="openWizard()">{{ $t('saasTenant.dataSource.wizard.title') }}</BaseButton>
        </div>
      </div>

      <!-- 空状态：两张入口卡片直接进入向导对应分支（对照原型 empty-hero） -->
      <div v-if="showEmptyHero" class="flex flex-col items-center gap-4 py-10 text-center" data-test="empty-hero">
        <svg class="w-12 h-12 text-gray-300" fill="none" stroke="currentColor" stroke-width="1.2" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" d="M3.375 19.5h17.25m-17.25 0a1.125 1.125 0 0 1-1.125-1.125M3.375 19.5h7.5a1.125 1.125 0 0 0 1.125-1.125M3.375 19.5V5.625m16.5 13.125V5.625m0 13.125a1.125 1.125 0 0 1-1.125 1.125m0-14.25H3.375m16.5 0c.621 0 1.125.504 1.125 1.125M20.625 4.5H12M3.375 4.5c-.621 0-1.125.504-1.125 1.125M3.375 4.5h7.5M12 4.5v15m0 0h7.125M12 19.5V4.5m0 0H8.25"/>
        </svg>
        <h3 class="text-base font-semibold text-default m-0">{{ $t('saasTenant.dataSource.empty.heroTitle') }}</h3>
        <p class="text-muted m-0">{{ $t('saasTenant.dataSource.empty.heroDesc') }}</p>
        <div class="grid sm:grid-cols-2 gap-4 w-full max-w-[700px]">
          <button
            type="button"
            class="flex items-center gap-3 p-4 text-left rounded-xl border border-default bg-surface hover:border-primary-300 hover:shadow-sm cursor-pointer"
            data-test="empty-entry-file"
            @click="openWizard('file')"
          >
            <span class="flex-none flex items-center justify-center w-10 h-10 rounded-[10px] bg-primary-50 text-primary-600">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="M19.5 14.25v-2.625a3.375 3.375 0 0 0-3.375-3.375h-1.5A1.125 1.125 0 0 1 13.5 7.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H8.25m2.25 12h6m-6 3.75h3.75M6.75 21h10.5a2.25 2.25 0 0 0 2.25-2.25V9.75a2.25 2.25 0 0 0-2.25-2.25h-4.5A1.125 1.125 0 0 1 11.625 6.4v-.6a2.25 2.25 0 0 0-2.25-2.25H6.75A2.25 2.25 0 0 0 4.5 6v12.75A2.25 2.25 0 0 0 6.75 21z"/>
              </svg>
            </span>
            <span class="min-w-0">
              <span class="block font-medium text-default">{{ $t('saasTenant.dataSource.empty.entryFileTitle') }}</span>
              <span class="block mt-0.5 text-xs text-muted">{{ $t('saasTenant.dataSource.empty.entryFileDesc') }}</span>
            </span>
          </button>
          <button
            type="button"
            class="flex items-center gap-3 p-4 text-left rounded-xl border border-default bg-surface hover:border-primary-300 hover:shadow-sm cursor-pointer"
            data-test="empty-entry-db"
            @click="openWizard('db')"
          >
            <span class="flex-none flex items-center justify-center w-10 h-10 rounded-[10px] bg-primary-50 text-primary-600">
              <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 5.625c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125"/>
              </svg>
            </span>
            <span class="min-w-0">
              <span class="block font-medium text-default">{{ $t('saasTenant.dataSource.empty.entryDbTitle') }}</span>
              <span class="block mt-0.5 text-xs text-muted">{{ $t('saasTenant.dataSource.empty.entryDbDesc') }}</span>
            </span>
          </button>
        </div>
        <!-- 格式契约 + 示例 + 模板（与向导①共用） -->
        <ImportFormatGuide class="w-full max-w-[696px] text-left" />
      </div>

      <template v-else>
        <!-- 批量设置可用智能体：仅选中后出现，未选不常驻；全选限当前页 -->
        <div v-if="isScopeAdmin && selectedSchemaIds.length > 0" class="flex items-center gap-3 mb-3">
          <span class="text-sm text-muted">{{ $t('saasTenant.dataSource.selectedTables', { count: selectedSchemaIds.length }) }}</span>
          <BaseButton size="sm" @click="openBatchScopeDialog">{{ $t('saasTenant.dataSource.setAgentScope') }}</BaseButton>
        </div>

        <!-- table-fixed：列宽完全由 columns 定义决定，长表名/长来源串不把「操作」列挤出可视区
             （自动布局会把单行内容的最大宽度计为列最小宽度，1440 下实测溢出；做法同 ImportPickStep） -->
        <BaseTable :columns="schemaColumns" :data="(schemas as any[])" row-key="id" table-fixed>
        <template #index="{ index }">{{ seqNumber(index) }}</template>
        <!-- 「序号」「字段数」「关联数」表头单行不换行（窄定宽列被挤时不再折成两行） -->
        <template #index_header><span class="whitespace-nowrap">{{ $t('common.table.seq') }}</span></template>
        <template #columns_count_header><span class="whitespace-nowrap">{{ $t('saasTenant.dataSource.col.fields') }}</span></template>
        <template #relations_header><span class="whitespace-nowrap">{{ $t('saasTenant.dataSource.col.relations') }}</span></template>
        <template #select_header>
          <input
            type="checkbox"
            :checked="isAllPageSelected"
            :aria-label="$t('saasTenant.dataSource.selectAllPageAria')"
            @change="toggleSelectAllPage"
          />
        </template>
        <template #select="{ row }">
          <input
            type="checkbox"
            :checked="selectedSchemaIds.includes(row.id)"
            :aria-label="$t('saasTenant.dataSource.selectRowAria', { name: row.title })"
            @change="toggleRowSelected(row.id)"
          />
        </template>
        <template #title="{ row }"><span class="font-medium">{{ row.title }}</span></template>
        <template #source="{ row }">
          <!-- 超长来源串块级截断（max-w 200px），悬浮显示全文；不把「操作」列挤出可视区。
               文件来源仍是可点击下载的链接 -->
          <a
            v-if="isSchemaDownloadable(row)"
            class="block max-w-[200px] truncate text-primary-600 hover:text-primary-700 hover:underline cursor-pointer"
            :title="schemaSourceInfo(row) || $t('saasTenant.dataSource.downloadSourceTip')"
            @click="handleSchemaDownload(row)"
          >{{ schemaSourceDisplay(row) }}</a>
          <span v-else class="block max-w-[200px] truncate" :title="row.metadata?.source_info || ''">{{ row.metadata?.source_info || '-' }}</span>
        </template>
        <template #source_status="{ row }">
          <!-- 状态、可用智能体、字段数、关联数、创建时间单行不换行（对照原型 list 场景，行高不被挤成两倍） -->
          <span class="whitespace-nowrap">
            <BaseBadge :intent="sourceStatusIntent(row.source_status)">
              {{ sourceStatusLabel(row.source_status) }}
            </BaseBadge>
          </span>
        </template>
        <template #agent_scope="{ row }">
          <!-- 管理员：范围文本+编辑图标的链接式按钮，原生 button 保证 Tab/Enter/Space 与可见焦点；
               普通用户：只读文本 -->
          <button
            v-if="isScopeAdmin"
            type="button"
            class="inline-flex items-center gap-1 px-1 -mx-1 rounded whitespace-nowrap text-primary-600 hover:text-primary-700 hover:underline cursor-pointer focus:outline-none focus:ring-2 focus:ring-primary-500"
            @click="openSingleScopeDialog(row)"
          >
            <span>{{ agentScopeDisplay(row) }}</span>
            <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 1 1 2.652 2.652L10.582 16.07a4.5 4.5 0 0 1-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 0 1 1.13-1.897l8.932-8.931zm0 0L19.5 7.125" />
            </svg>
          </button>
          <span v-else class="whitespace-nowrap text-muted">{{ agentScopeDisplay(row) }}</span>
        </template>
        <template #columns_count="{ row }"><span class="whitespace-nowrap">{{ row.metadata?.columns?.length || 0 }}</span></template>
        <template #relations="{ row }"><span class="whitespace-nowrap">{{ countRelations(row) }}</span></template>
        <template #created_at="{ row }"><span class="whitespace-nowrap">{{ formatDate(row.created_at) }}</span></template>
        <template #actions="{ row }">
          <!-- flex-wrap：普通行「编辑」「删除」一行（成组不换行，溢入本格 padding，不裁剪）；
               源已失效行「重新上传」占满整行、独占第二行，只有这类行高一些 -->
          <div class="flex flex-wrap gap-2">
            <div class="flex gap-2">
              <BaseButton intent="ghost" size="sm" @click="editSchema(row)">{{ $t('common.button.edit') }}</BaseButton>
              <BaseButton intent="danger" size="sm" @click="handleDeleteSchema(row)">{{ $t('common.button.delete') }}</BaseButton>
            </div>
            <!-- 源已失效：行内重新上传修复（对照原型 list 场景） -->
            <BaseButton
              v-if="row.source_status === 'missing'"
              intent="ghost"
              size="sm"
              full-width
              data-test="reupload-btn"
              @click="reuploadSource(row)"
            >{{ $t('saasTenant.dataSource.reupload') }}</BaseButton>
          </div>
        </template>
        <template v-if="loadingSchemas" #empty>{{ $t('common.state.loading') }}</template>
        <template v-else #empty>{{ $t('saasTenant.dataSource.emptySchemas') }}</template>
      </BaseTable>

      <BasePagination
        class="mt-4"
        :total="total"
        :current-page="currentPage"
        :page-size="pageSize"
        @change="handlePageChangeAndClearSelection"
      />
      </template>
    </div>

    <!-- Tab: Connectors -->
    <div v-if="activeTab === 'connectors'">
      <div class="flex justify-between items-center mb-4">
        <h3 class="text-lg font-medium text-default m-0">{{ $t('saasTenant.dataSource.connectorsHeading') }}</h3>
        <BaseButton @click="openConnectorDialog()">{{ $t('saasTenant.dataSource.newConnector') }}</BaseButton>
      </div>

      <BaseTable :columns="connectorColumns" :data="(connectors as any[])" row-key="id">
        <template #index="{ index }">{{ index + 1 }}</template>
        <template #name="{ row }"><span class="font-medium">{{ row.name }}</span></template>
        <template #db_type="{ row }"><BaseBadge intent="info">{{ row.db_type }}</BaseBadge></template>
        <template #host="{ row }">{{ row.host }}:{{ row.port }}</template>
        <template #status="{ row }">
          <BaseBadge :intent="connectorStatusIntent(row)">{{ connectorStatusLabel(row) }}</BaseBadge>
        </template>
        <template #tables_count="{ row }">{{ row.imported_tables?.length || 0 }}</template>
        <template #actions="{ row }">
          <div class="flex gap-2">
            <BaseButton intent="ghost" size="sm" :disabled="testingConnectorId === row.id" @click="testConnector(row)">
              {{ testingConnectorId === row.id ? $t('saasTenant.dataSource.testing') : $t('saasTenant.dataSource.testBtn') }}
            </BaseButton>
            <BaseButton intent="ghost" size="sm" @click="openConnectorDialog(row)">{{ $t('common.button.edit') }}</BaseButton>
            <!-- 快捷入口：打开向导并预选该连接器 -->
            <BaseButton intent="ghost" size="sm" @click="openWizard('db', row.id)">{{ $t('saasTenant.dataSource.importBtn') }}</BaseButton>
            <BaseButton intent="danger" size="sm" @click="handleDeleteConnector(row)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </template>
        <template v-if="loadingConnectors" #empty>{{ $t('common.state.loading') }}</template>
        <template v-else #empty>{{ $t('saasTenant.dataSource.emptyConnectors') }}</template>
      </BaseTable>
    </div>

    <!-- Modal: 编辑已有数据表（原「Schema 审核」弹框收敛为编辑专用；导入审核入库走 ImportWizard ③④） -->
    <BaseModal v-model="showSchemaReview" :title="$t('saasTenant.dataSource.schemaReviewTitle', { name: currentSchema?.table_name || '' })" size="xl" mode="edit">
      <div v-if="currentSchema" class="space-y-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelTableName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="currentSchema.table_name" />
        </div>
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelDescription') }}</label>
          <BaseInput v-model="currentSchema.description" />
        </div>
        <BaseTable :columns="columnReviewColumns" :data="currentSchema.columns || []" row-key="name">
          <template #name="{ row }"><span class="text-sm">{{ row.name }}</span></template>
          <template #semantic_name="{ row }">
            <BaseInput v-model="row.semantic_name" size="sm" />
          </template>
          <template #data_type="{ row }">
            <select
              :value="row.data_type"
              class="px-2 py-1 border border-default rounded text-sm bg-surface"
              @change="row.data_type = ($event.target as HTMLSelectElement).value"
            >
              <option v-for="dt in dataTypes" :key="dt.value" :value="dt.value">{{ dt.label }}</option>
            </select>
          </template>
          <template #description="{ row }">
            <BaseInput v-model="row.description" size="sm" />
          </template>
          <template #enum_values="{ row }">
            <span class="text-sm text-muted">{{ row.enum_values?.join(', ') || '-' }}</span>
          </template>
        </BaseTable>
      </div>
      <template #footer>
        <BaseButton :disabled="schemaSaving" @click="confirmSchema">
          {{ schemaSaving ? $t('saasTenant.dataSource.confirmingImport') : $t('saasTenant.dataSource.confirmImportBtn') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: 导入数据向导（①来源 ②选表/检查 ③审核入库 ④完成 自洽；页面提供本批可用
         智能体名单与「源已失效」修复目标，完成/推断等事件回到页面刷新列表）。
         放在范围弹框与连接器弹框之前：弹框都传送到 body 且同层级，模板顺序决定层级——
         ③「更改」/④「设置」打开的范围弹框与连接器弹框都必须排在向导之后，才能盖在向导之上 -->
    <ImportWizard
      v-model:visible="showWizard"
      v-model:source="wizardSource"
      v-model:connector-id="wizardConnectorId"
      :connectors="(connectors as any[])"
      :allowed-agent-ids="wizardAllowedAgentIds"
      :agent-name="agentIdLabel"
      :repair="wizardRepair"
      :can-edit-agents="isScopeAdmin"
      @create-connector="openConnectorDialog()"
      @edit-agents="openImportScopeDialog"
      @edit-table-agents="openWizardTableScopeDialog"
      @infer-relations="openRelationsDialog"
      @finished="onWizardFinished"
    />

    <!-- Modal: 可用智能体选择（单表 / 批量 / 导入批次共用同一弹框与选择规则）；排在向导之后才能盖在向导上 -->
    <BaseModal
      :model-value="showScopeModal"
      :title="scopeModalTitle"
      accessible
      size="md"
      mode="create"
      @update:model-value="onScopeModalVisibleChange"
    >
      <div class="space-y-4">
        <div class="space-y-2">
          <label class="flex items-center gap-2 cursor-pointer">
            <input
              type="radio"
              name="agent-scope-choice"
              :disabled="scopeSaving"
              :checked="scopeChoice === 'all'"
              @change="chooseAllAgents"
            />
            <span class="text-sm text-default">{{ $t('saasTenant.dataSource.allAgentsDefault') }}</span>
          </label>
          <label class="flex items-center gap-2 cursor-pointer">
            <input
              type="radio"
              name="agent-scope-choice"
              :disabled="scopeSaving"
              :checked="scopeChoice === 'specified'"
              @change="chooseSpecifiedMode"
            />
            <span class="text-sm text-default">{{ $t('saasTenant.dataSource.specifiedOnly') }}</span>
          </label>
        </div>

        <!-- 名称列表常驻展示：点击名字即进入指定模式并选中，无需先切换模式 -->
        <div class="space-y-2">
          <BaseInput
            v-if="agentOptions.length > 8"
            v-model="scopeSearch"
            :disabled="scopeSaving"
            :placeholder="$t('saasTenant.dataSource.scopeSearchPlaceholder')"
            size="sm"
          />
          <div v-if="agentOptionsLoading" class="text-sm text-muted py-2">{{ $t('saasTenant.dataSource.agentOptionsLoading') }}</div>
          <div v-else-if="agentOptionsError" class="flex items-center gap-3 py-2">
            <span class="text-sm text-danger-600">{{ $t('saasTenant.dataSource.agentOptionsError') }}</span>
            <BaseButton intent="secondary" size="sm" @click="retryAgentOptions">{{ $t('common.button.retry') }}</BaseButton>
          </div>
          <div v-else class="max-h-64 overflow-y-auto border border-default rounded divide-y divide-default">
            <label
              v-for="opt in filteredAgentOptions"
              :key="opt.id"
              class="flex items-center gap-2 px-3 py-2 cursor-pointer hover:bg-surface-hover"
            >
              <input
                type="checkbox"
                :checked="scopeDraftIds.includes(opt.id)"
                :disabled="scopeSaving"
                :aria-label="opt.name"
                @change="toggleDraftAgent(opt.id)"
              />
              <span class="text-sm text-default">{{ opt.name }}</span>
            </label>
            <div v-if="filteredAgentOptions.length === 0" class="px-3 py-2 text-sm text-muted">
              {{ $t('saasTenant.dataSource.noMatchingAgents') }}
            </div>
          </div>

          <!-- 失效 ID：当前名单里不在可用目录中的智能体，显示保留标识并允许主动移除 -->
          <div v-if="invalidDraftIds.length > 0" class="border border-default rounded px-3 py-2 space-y-1">
            <div class="text-xs text-muted">{{ $t('saasTenant.dataSource.invalidAgentsHint') }}</div>
            <label v-for="id in invalidDraftIds" :key="id" class="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" :disabled="scopeSaving" :checked="true" :aria-label="agentIdLabel(id)" @change="removeDraftAgent(id)" />
              <span class="text-sm text-muted">{{ agentIdLabel(id) }}</span>
            </label>
          </div>

          <!-- 取消最后一位时保持仅指定模式并提示，不隐式恢复共享 -->
          <div v-if="scopeChoice === 'specified' && scopeDraftIds.length === 0" class="text-sm text-warning-600">
            {{ $t('saasTenant.dataSource.chooseAtLeastOne') }}
          </div>
        </div>

        <div class="text-xs text-muted space-y-1">
          <p>{{ $t('saasTenant.dataSource.scopeHintAll') }}</p>
          <p v-if="scopeChoice === 'specified' && hasOutboundShare">
            {{ $t('saasTenant.dataSource.scopeHintShare') }}
          </p>
          <p v-if="scopeTargetKind === 'batch'">
            {{ $t('saasTenant.dataSource.scopeHintBatch', { count: scopeTargetDocs.length }) }}
          </p>
        </div>

        <div v-if="batchProgress" class="text-sm text-muted">
          {{ $t('saasTenant.dataSource.batchProgressLine', { done: batchProgress.done, total: batchProgress.total, success: batchProgress.success, fail: batchProgress.fail }) }}
        </div>
        <div v-if="scopeError" class="text-sm text-danger-600">{{ scopeError }}</div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" :disabled="scopeSaving" @click="closeScopeModal">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="!scopeCanSave || scopeSaving" @click="saveScopeModal">
          {{ scopeSaving ? $t('common.state.saving') : $t('common.button.save') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: Connector Create/Edit -->
    <BaseModal v-model="showConnectorModal" :title="editingConnector ? $t('saasTenant.dataSource.editConnector') : $t('saasTenant.dataSource.newConnector')" size="md" :mode="editingConnector ? 'edit' : 'create'">
      <div class="space-y-4">
        <div>
          <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelName') }} <span class="text-danger-500">*</span></label>
          <BaseInput v-model="connectorForm.name" />
        </div>
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelDbType') }} <span class="text-danger-500">*</span></label>
            <select
              v-model="connectorForm.db_type"
              :disabled="!!editingConnector"
              class="w-full px-3 py-2 border border-default rounded bg-surface text-sm"
            >
              <option value="mysql">MySQL</option>
              <option value="postgresql">PostgreSQL</option>
            </select>
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelDbName') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="connectorForm.database_name" />
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelHost') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="connectorForm.host" />
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelPort') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="connectorForm.port" type="number" />
          </div>
        </div>
        <div class="grid grid-cols-2 gap-4">
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelUsername') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="connectorForm.username" />
          </div>
          <div>
            <label class="text-sm text-muted mb-1 block">{{ $t('saasTenant.dataSource.labelPassword') }} <span class="text-danger-500">*</span></label>
            <BaseInput v-model="connectorForm.password" type="password" :placeholder="editingConnector ? $t('saasTenant.dataSource.keepPasswordPlaceholder') : ''" />
          </div>
        </div>
        <div class="flex gap-2 items-center">
          <BaseButton intent="secondary" :disabled="testingForm" @click="testConnectionForm">
            {{ testingForm ? $t('saasTenant.dataSource.testing') : $t('saasTenant.dataSource.testConnectionBtn') }}
          </BaseButton>
          <span
            v-if="testResult"
            :class="testResult.success ? 'text-success-600' : 'text-danger-600'"
            class="text-sm"
          >
            {{ testResult.success ? $t('saasTenant.dataSource.connSuccess', { version: testResult.version || '' }) : $t('saasTenant.dataSource.connFail', { error: testResult.error }) }}
          </span>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showConnectorModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="savingConnector" @click="saveConnector">
          {{ savingConnector ? $t('common.state.saving') : $t('common.button.save') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: 关联关系管理（列表页 / 向导完成页共用组件）。
         放在向导与连接器弹框之后：均传送到 body 且同为 z-50，模板顺序（DOM 顺序）决定
         关联弹框叠在向导之上，做法与连接器弹框压在向导上一致（ImportSourceStep → create-connector） -->
    <RelationsModal
      v-model:visible="showRelationsModal"
      :scope-table-names="relationsScope"
      @changed="loadSavedRelations"
    />
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useToast } from 'vue-toastification'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
import ImportWizard from '@/components/dataSource/ImportWizard.vue'
import ImportFormatGuide from '@/components/dataSource/ImportFormatGuide.vue'
import RelationsModal from '@/components/dataSource/RelationsModal.vue'
import { usePageContext } from '@/composables/usePageContext'
import { useTenantAuth } from '@/composables/useTenantAuth'
import { listSubagents } from '@/api/subagent'
import {
  listConnectors,
  createConnector,
  updateConnector,
  deleteConnector,
  testConnection,
  testSavedConnector,
  listSchemas,
  updateSchema,
  updateAgentScope,
  deleteSchema,
  listRelations,
  type Connector,
  type SchemaDocument,
  type SchemaInfo,
  type RelationItem,
} from '@/api/dataSource'
import { formatDateTime as formatDate } from '@/utils/date'
import { downloadDocument } from '@/api/knowledge'

const { t } = useI18n()
const toast = useToast()

// ===== Tab state =====
const activeTab = ref<'schemas' | 'connectors'>('schemas')

// ===== Schemas tab =====
const loadingSchemas = ref(false)
const schemas = ref<SchemaDocument[]>([])
const total = ref(0)
const searchQuery = ref('')
const searched = ref(false)
const searching = ref(false)
// 租户级出向知识共享（from_tenant_id=当前租户），仅用于指定模式的条件文案
const hasOutboundShare = ref(false)

const {
  currentPage,
  pageSize,
  seqNumber,
  handleSearch: ctxSearch,
  handlePageChange,
  refresh,
} = usePageContext(async () => {
  loadingSchemas.value = true
  try {
    const res = await listSchemas({
      page: currentPage.value,
      pageSize: pageSize.value,
      keyword: searched.value ? searchQuery.value.trim() : '',
    })
    schemas.value = res.schemas
    total.value = res.total
    // 租户级出向共享布尔值：仅在「仅指定」模式下控制一句条件文案
    hasOutboundShare.value = res.has_outbound_knowledge_share === true
  } catch (e) {
    console.error('加载数据表失败', e)
    schemas.value = []
    total.value = 0
  } finally {
    loadingSchemas.value = false
  }
})

// 角色与设计 §18.5 一致：tenant_admin 或代管中的 platform_admin；
// 复用 useTenantAuth（/api/saas/auth/me），init 幂等（TenantLayout 已调用则直接返回）
const { admin: tenantAdmin, init: initTenantAuth } = useTenantAuth()
const isScopeAdmin = computed(() => {
  const role = tenantAdmin.value?.role
  return role === 'tenant_admin' || role === 'platform_admin'
})

// 页面门禁状态：认证就绪前不渲染内容，非管理员不发起任何数据加载
const authState = ref<'checking' | 'allowed' | 'denied'>('checking')

// 表格当前页选中集合（仅管理员可见选择列），换页/搜索/租户变化时清空
const selectedSchemaIds = ref<number[]>([])

const isAllPageSelected = computed(() =>
  schemas.value.length > 0 && schemas.value.every(row => selectedSchemaIds.value.includes(row.id))
)

function toggleRowSelected(id: number) {
  const index = selectedSchemaIds.value.indexOf(id)
  if (index >= 0) {
    selectedSchemaIds.value.splice(index, 1)
  } else {
    selectedSchemaIds.value.push(id)
  }
}

function toggleSelectAllPage() {
  selectedSchemaIds.value = isAllPageSelected.value ? [] : schemas.value.map(row => row.id)
}

async function handlePageChangeAndClearSelection(page: number) {
  selectedSchemaIds.value = []
  await handlePageChange(page)
}

// schemaColumns 依赖管理员角色：选择列仅管理员可见。
// 配合 table-fixed（1440 实测边界校准）：固定列合计 896px，表名列吃剩余空间（约 206px）、
// 长表名可折行；来源列定宽 160px 并在单元格内截断（见 #source 模板）。
// 1440 视口（主内容区表格约 1102px）下无横向滚动条；1280 维持横向滚动即可
const schemaColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  ...(isScopeAdmin.value ? [{ key: 'select', label: '', width: '40px' }] : []),
  { key: 'title', label: t('saasTenant.dataSource.labelTableName') },
  { key: 'source', label: t('saasTenant.dataSource.col.source'), width: '160px' },
  { key: 'source_status', label: t('saasTenant.dataSource.col.status'), width: '96px' },
  { key: 'agent_scope', label: t('saasTenant.dataSource.col.agentScope'), width: '116px' },
  { key: 'columns_count', label: t('saasTenant.dataSource.col.fields'), width: '72px' },
  { key: 'relations', label: t('saasTenant.dataSource.col.relations'), width: '72px' },
  { key: 'created_at', label: t('saasTenant.dataSource.col.createdAt'), width: '140px' },
  { key: 'actions', label: t('common.table.actions'), width: '140px' },
])

async function loadSchemas() {
  await refresh()
}

function searchSchemas() {
  if (!searchQuery.value.trim()) return
  searched.value = true
  selectedSchemaIds.value = [] // 搜索条件变化清空选择，不引入跨页选择集
  ctxSearch(searchQuery.value)
}

async function clearSearch() {
  searchQuery.value = ''
  searched.value = false
  selectedSchemaIds.value = []
  await ctxSearch('')
}

// 行数据对应的业务表名（与编辑入口的取法一致）
function rowTableName(row: any): string {
  return row.metadata?.table_name || (row.title || '').replace(/^\[数据表\] /, '')
}

// 空状态入口卡片：仅在非搜索、非加载且确实没有数据表时展示
const showEmptyHero = computed(() => !loadingSchemas.value && schemas.value.length === 0 && !searched.value)

function sourceStatusIntent(s?: string): 'success' | 'danger' | 'neutral' {
  if (s === 'available') return 'success'
  if (s === 'missing') return 'danger'
  return 'neutral'
}

function sourceStatusLabel(s?: string): string {
  if (s === 'available') return t('saasTenant.dataSource.status.available')
  if (s === 'missing') return t('saasTenant.dataSource.status.missing')
  return t('saasTenant.dataSource.status.unknown')
}

// ===== 来源列下载 =====

function schemaSourceInfo(row: any): string {
  const info = row.metadata?.source_info
  return typeof info === 'string' ? info : ''
}

function isSchemaDownloadable(row: any): boolean {
  if (row.metadata?.source?.file_path) return true
  return schemaSourceInfo(row).startsWith('file:')
}

function schemaSourceDisplay(row: any): string {
  const info = schemaSourceInfo(row)
  if (info.startsWith('file:')) return info.slice(5).split('/').pop() || info
  return info || '-'
}

async function handleSchemaDownload(row: any) {
  const name = schemaSourceDisplay(row)
  try {
    await downloadDocument(row.id, name === '-' ? row.title : name)
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.sourceDownloadFailed'))
  }
}

// ===== 编辑已有数据表弹框（原「Schema 审核」弹框收敛：只服务编辑，导入走向导 ③④） =====
const showSchemaReview = ref(false)
const currentSchema = ref<SchemaInfo | null>(null)
const editingSchemaDoc = ref<SchemaDocument | null>(null)

const columnReviewColumns = computed(() => [
  { key: 'name', label: t('saasTenant.dataSource.col.originalName'), width: '120px' },
  { key: 'semantic_name', label: t('saasTenant.dataSource.col.semanticName') },
  { key: 'data_type', label: t('saasTenant.dataSource.col.dataType'), width: '120px' },
  { key: 'description', label: t('saasTenant.dataSource.labelDescription') },
  { key: 'enum_values', label: t('saasTenant.dataSource.col.enumValues'), width: '150px' },
])

const dataTypes = computed(() => [
  { label: t('saasTenant.dataSource.dataType.text'), value: 'text' },
  { label: t('saasTenant.dataSource.dataType.integer'), value: 'integer' },
  { label: t('saasTenant.dataSource.dataType.decimal'), value: 'decimal' },
  { label: t('saasTenant.dataSource.dataType.date'), value: 'date' },
  { label: t('saasTenant.dataSource.dataType.boolean'), value: 'boolean' },
])

// 防重复提交：保存请求进行中时禁止再次点击
const schemaSaving = ref(false)

async function confirmSchema() {
  const schema = currentSchema.value
  const doc = editingSchemaDoc.value
  if (!schema || !doc || schemaSaving.value) return
  // source_meta 只用于编辑页展示（主外键保护、推断依据标记），不入库（4.5 约定）；
  // 编辑不提交可用智能体名单（原设置保持不变，改名单走行内「可用智能体」）
  const { source_meta: _sourceMeta, ...schemaPayload } = schema
  schemaSaving.value = true
  try {
    await updateSchema(doc.id, schemaPayload)
    showSchemaReview.value = false
    await loadSchemas()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.saveFailed'))
  } finally {
    schemaSaving.value = false
  }
}

// ===== 可用智能体范围（单表 / 批量 / 导入批次共用一个选择弹框） =====

// 智能体选项目录：复用既有 /api/subagents（agent_id + 显示名，含 main）。
// 按需加载且不阻塞默认导入；失败保留已加载目录并可重试，不用空列表覆盖
interface AgentOption {
  id: string
  name: string
}

const agentOptions = ref<AgentOption[]>([])
const agentOptionsLoading = ref(false)
const agentOptionsError = ref(false)

const agentNameById = computed(() => {
  const map = new Map<string, string>()
  for (const opt of agentOptions.value) map.set(opt.id, opt.name)
  return map
})

async function loadAgentOptions() {
  if (agentOptionsLoading.value) return
  agentOptionsLoading.value = true
  agentOptionsError.value = false
  try {
    const res = await listSubagents()
    if (res.success && Array.isArray(res.data)) {
      agentOptions.value = res.data
        .filter(item => !!item && typeof item.agent_id === 'string')
        .map(item => ({
          id: item.agent_id,
          // 租户实例优先 display_name/instance_name，其余用基础名；不展示技术 ID
          name: item.display_name || item.instance_name || item.name || item.agent_id,
        }))
    } else {
      agentOptionsError.value = true
    }
  } catch {
    // 目录失败仅标记可重试，已加载/已有范围保持不变
    agentOptionsError.value = true
  } finally {
    agentOptionsLoading.value = false
  }
}

// 已成功加载则不再重复请求；失败后允许重试
function ensureAgentOptions() {
  if (agentOptions.value.length > 0 && !agentOptionsError.value) return
  void loadAgentOptions()
}

function retryAgentOptions() {
  void loadAgentOptions()
}

function agentIdLabel(id: string): string {
  const name = agentNameById.value.get(id)
  // 名称无法解析时保留原始 ID 作可识别标识，绝不把限定表显示成共享
  return name || `${id}${t('saasTenant.dataSource.unavailableSuffix')}`
}

// 列表展示：全部智能体 / 名称 / 名称 +N
function agentScopeDisplay(row: any): string {
  const ids = row?.allowed_agent_ids
  if (!Array.isArray(ids) || ids.length === 0) return t('saasTenant.dataSource.allAgents')
  const first = agentIdLabel(ids[0])
  return ids.length === 1 ? first : `${first} +${ids.length - 1}`
}

type ScopeTargetKind = 'single' | 'batch' | 'import'

const showScopeModal = ref(false)
const scopeTargetKind = ref<ScopeTargetKind>('single')
const scopeTargetDocs = ref<SchemaDocument[]>([])
// 全部智能体与指定名单互斥；null=批量混合范围尚未选定目标
const scopeChoice = ref<'all' | 'specified' | null>(null)
const scopeDraftIds = ref<string[]>([])
const scopeSearch = ref('')
const scopeSaving = ref(false)
const scopeError = ref('')
const batchProgress = ref<{ done: number; total: number; success: number; fail: number } | null>(null)

const scopeModalTitle = computed(() => {
  if (scopeTargetKind.value === 'import') return t('saasTenant.dataSource.scopeTitle.import')
  if (scopeTargetKind.value === 'batch') return t('saasTenant.dataSource.scopeTitle.batch', { count: scopeTargetDocs.value.length })
  const doc = scopeTargetDocs.value[0]
  return doc ? t('saasTenant.dataSource.scopeTitle.single', { name: doc.title }) : t('saasTenant.dataSource.setAgentScope')
})

const scopeCanSave = computed(
  () => scopeChoice.value === 'all' || (scopeChoice.value === 'specified' && scopeDraftIds.value.length > 0)
)

const filteredAgentOptions = computed(() => {
  const kw = scopeSearch.value.trim().toLowerCase()
  if (!kw) return agentOptions.value
  return agentOptions.value.filter(opt => opt.name.toLowerCase().includes(kw))
})

// 当前草稿里不在可用目录中的失效 ID；搜索过滤不影响其展示
const invalidDraftIds = computed(() => scopeDraftIds.value.filter(id => !agentNameById.value.has(id)))

function resetScopeDialogUi() {
  scopeSearch.value = ''
  scopeError.value = ''
  batchProgress.value = null
  scopeSaving.value = false
}

function initScopeDraft(ids: string[] | null | undefined) {
  if (Array.isArray(ids) && ids.length > 0) {
    scopeChoice.value = 'specified'
    scopeDraftIds.value = [...ids]
  } else {
    scopeChoice.value = 'all'
    scopeDraftIds.value = []
  }
}

function openSingleScopeDialog(row: any) {
  scopeTargetKind.value = 'single'
  scopeTargetDocs.value = [row]
  initScopeDraft(row.allowed_agent_ids)
  resetScopeDialogUi()
  showScopeModal.value = true
  ensureAgentOptions()
}

function openBatchScopeDialog() {
  const rows = schemas.value.filter(row => selectedSchemaIds.value.includes(row.id))
  if (rows.length === 0) return
  scopeTargetKind.value = 'batch'
  scopeTargetDocs.value = rows
  // 范围一致时回显当前值；混合范围不预选「全部智能体」，必须明确选定目标，避免误恢复共享
  const scopeLists = rows.map(row => (Array.isArray(row.allowed_agent_ids) ? row.allowed_agent_ids : []))
  const firstKey = JSON.stringify(scopeLists[0])
  if (scopeLists.every(ids => JSON.stringify(ids) === firstKey)) {
    initScopeDraft(scopeLists[0])
  } else {
    scopeChoice.value = null
    scopeDraftIds.value = []
  }
  resetScopeDialogUi()
  showScopeModal.value = true
  ensureAgentOptions()
}

function openImportScopeDialog() {
  scopeTargetKind.value = 'import'
  scopeTargetDocs.value = []
  initScopeDraft(importBatchScope.value)
  resetScopeDialogUi()
  showScopeModal.value = true
  ensureAgentOptions()
}

function closeScopeModal() {
  if (scopeSaving.value) return
  // 草稿模式：关闭/取消不修改任何数据，导入批次草稿同样丢弃
  showScopeModal.value = false
}

// 统一拦截弹框可见性变化（含右上角 X / Escape 等组件内部关闭入口）：
// 保存进行中不允许关闭，保持弹框与选择稳定（§18.8.2）；其余关闭视为取消丢弃草稿
function onScopeModalVisibleChange(visible: boolean) {
  if (!visible && scopeSaving.value) return
  showScopeModal.value = visible
}

function chooseAllAgents() {
  // 全部与指定互斥：选全部清空指定草稿。全部是动态共享状态，
  // 不等于勾选当前所有名字，新增加的智能体也能使用共享表
  scopeChoice.value = 'all'
  scopeDraftIds.value = []
}

function chooseSpecifiedMode() {
  scopeChoice.value = 'specified'
}

function toggleDraftAgent(id: string) {
  const index = scopeDraftIds.value.indexOf(id)
  if (index >= 0) {
    scopeDraftIds.value.splice(index, 1)
    return
  }
  // 点击名字即进入指定模式并选中；取消最后一位保持指定模式并提示
  scopeDraftIds.value.push(id)
  scopeChoice.value = 'specified'
}

function removeDraftAgent(id: string) {
  const index = scopeDraftIds.value.indexOf(id)
  if (index >= 0) scopeDraftIds.value.splice(index, 1)
}

async function saveScopeModal() {
  if (!scopeCanSave.value || scopeSaving.value) return
  scopeError.value = ''
  const ids = scopeChoice.value === 'all' ? null : [...scopeDraftIds.value]

  // 导入批次：点保存只更新前端本批草稿，不调用 agent-scope 写库；
  // 未保存的勾选不入库，关闭/取消丢弃
  if (scopeTargetKind.value === 'import') {
    importBatchScope.value = ids
    showScopeModal.value = false
    return
  }

  scopeSaving.value = true
  try {
    if (scopeTargetKind.value === 'single') {
      const doc = scopeTargetDocs.value[0]
      const res = await updateAgentScope(doc.id, ids)
      applyScopeToRow(doc.id, res.allowed_agent_ids)
      showScopeModal.value = false
    } else {
      await saveBatchScope(scopeTargetDocs.value, ids)
    }
  } catch (e: any) {
    // 失败保留弹框与草稿并提示原因，旧配置未变化
    scopeError.value = e?.message || t('saasTenant.dataSource.msg.scopeSaveFailedRetry')
  } finally {
    scopeSaving.value = false
  }
}

function applyScopeToRow(docId: number, ids: string[]) {
  const row = schemas.value.find(item => item.id === docId)
  if (row) row.allowed_agent_ids = ids
}

// 批量保存复用逐表 agent-scope 接口，最多 5 并发；单次至多当前页 100 张（分页上限）
const BATCH_SCOPE_CONCURRENCY = 5

async function saveBatchScope(docs: SchemaDocument[], ids: string[] | null) {
  const progress = { done: 0, total: docs.length, success: 0, fail: 0 }
  batchProgress.value = { ...progress }
  const failedDocs: SchemaDocument[] = []
  let cursor = 0
  const workers = Array.from({ length: Math.min(BATCH_SCOPE_CONCURRENCY, docs.length) }, async () => {
    while (cursor < docs.length) {
      const doc = docs[cursor++]
      try {
        const res = await updateAgentScope(doc.id, ids)
        applyScopeToRow(doc.id, res.allowed_agent_ids)
        progress.success++
      } catch {
        // 单表失败不中断其余表；失败表保留选中，之后仅重试失败表
        progress.fail++
        failedDocs.push(doc)
      } finally {
        progress.done++
        batchProgress.value = { ...progress }
      }
    }
  })
  await Promise.all(workers)

  if (progress.fail === 0) {
    selectedSchemaIds.value = []
    showScopeModal.value = false
    alert(t('saasTenant.dataSource.msg.batchUpdated', { count: progress.success }))
  } else {
    // 成功表已更新显示；失败表保留选中供重试，不整批标记成功也不回滚成功项
    selectedSchemaIds.value = failedDocs.map(doc => doc.id)
    scopeTargetDocs.value = failedDocs
    scopeError.value = t('saasTenant.dataSource.msg.batchPartial', { success: progress.success, fail: progress.fail })
  }
}

// 编辑已有表：打开编辑弹框（确认走 updateSchema，不会误发 POST 重复建表）；
// 列做浅拷贝，弹框内编辑不直接改动行数据（§18.8.4：编辑不改原可用智能体名单）
function editSchema(row: any) {
  currentSchema.value = {
    table_name: rowTableName(row),
    description: row.summary || '',
    source_info: row.metadata?.source_info || '',
    ...(row.metadata?.source && typeof row.metadata.source === 'object' ? { source: row.metadata.source } : {}),
    ...(row.metadata && 'connector_id' in row.metadata ? { connector_id: row.metadata.connector_id } : {}),
    columns: (row.metadata?.columns || []).map((c: any) => ({ ...c })),
  }
  editingSchemaDoc.value = row
  showSchemaReview.value = true
}

async function handleDeleteSchema(row: any) {
  if (!confirm(t('saasTenant.dataSource.msg.confirmDeleteSchema', { name: row.title }))) return
  try {
    await deleteSchema(row.id)
    await loadSchemas()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.deleteFailed'))
  }
}

// ===== 导入数据向导 =====
// ①②③④ 在向导内自洽；页面提供本批可用智能体名单（③ 顶部「更改」编辑）与
// 「源已失效」修复目标（repair），完成/推断等事件回到页面刷新列表
const showWizard = ref(false)
const wizardSource = ref<'file' | 'db' | null>(null)
const wizardConnectorId = ref<string | null>(null)
// 「源已失效」行内修复：重新上传的目标文档与表名；其他入口打开向导时清空
const wizardRepair = ref<{ docId: number; tableName: string } | null>(null)
// 本批新表的可用智能体草稿（null=共享）。仅是本次导入表单的临时值：
// 弹框点保存才更新，取消丢弃；新批次重置，不记忆上次名单
const importBatchScope = ref<string[] | null>(null)

// ③④ 的可用智能体名单：空数组=全部智能体
const wizardAllowedAgentIds = computed(() => importBatchScope.value ?? [])

function openWizard(source: 'file' | 'db' | null = null, connectorId: string | null = null) {
  wizardSource.value = source
  wizardConnectorId.value = connectorId
  wizardRepair.value = null
  importBatchScope.value = null
  showWizard.value = true
}

// 「重新上传」：源失效行内修复，带目标文档进入向导文件分支
function reuploadSource(row: any) {
  openWizard('file')
  wizardRepair.value = { docId: row.id, tableName: rowTableName(row) }
}

// ④「设置」：打开单表范围弹框，目标文档取本批新入库（saved）记录的文档 id item.docId，
// 当前名单回显本批草稿（空=全部）
function openWizardTableScopeDialog(item: { docId?: number; schema: { table_name?: string } }) {
  openSingleScopeDialog({
    id: item.docId,
    title: `[数据表] ${item.schema.table_name || ''}`,
    allowed_agent_ids: wizardAllowedAgentIds.value,
  })
}

// ④「完成」：向导关闭后刷新数据表、连接器与关联数三个列表
function onWizardFinished() {
  loadSchemas()
  loadConnectors()
  loadSavedRelations()
}

// ===== Connectors tab =====
const loadingConnectors = ref(false)
const connectors = ref<Connector[]>([])
const testingConnectorId = ref<string | null>(null)

const connectorColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'name', label: t('saasTenant.dataSource.col.name') },
  { key: 'db_type', label: t('saasTenant.dataSource.col.type'), width: '100px' },
  { key: 'host', label: t('saasTenant.dataSource.col.address') },
  { key: 'status', label: t('saasTenant.dataSource.col.status'), width: '96px' },
  { key: 'tables_count', label: t('saasTenant.dataSource.col.importedTables'), width: '100px' },
  { key: 'actions', label: t('common.table.actions'), width: '240px' },
])

async function loadConnectors() {
  loadingConnectors.value = true
  try {
    connectors.value = await listConnectors()
  } catch (e) {
    console.error('加载连接器失败', e)
    connectors.value = []
  } finally {
    loadingConnectors.value = false
  }
}

// 连接器状态仅本会话内：后端列表接口不返回 is_active，未测试显示「未检测」，点「测试」后按结果显示
const connectorTestStatus = ref<Record<string, 'untested' | 'ok' | 'fail'>>({})

function connectorStatusIntent(row: any): 'success' | 'danger' | 'neutral' {
  const s = connectorTestStatus.value[row.id] || 'untested'
  if (s === 'ok') return 'success'
  if (s === 'fail') return 'danger'
  return 'neutral'
}

function connectorStatusLabel(row: any): string {
  const s = connectorTestStatus.value[row.id] || 'untested'
  if (s === 'ok') return t('saasTenant.dataSource.statusActive')
  if (s === 'fail') return t('saasTenant.dataSource.statusInactive')
  return t('saasTenant.dataSource.statusUntested')
}

async function testConnector(row: any) {
  if (testingConnectorId.value) return
  testingConnectorId.value = row.id
  try {
    const result = await testSavedConnector(row.id)
    connectorTestStatus.value = { ...connectorTestStatus.value, [row.id]: result.success ? 'ok' : 'fail' }
    if (result.success) {
      toast.success(t('saasTenant.dataSource.connSuccess', { version: result.version || '' }))
    } else {
      toast.error(t('saasTenant.dataSource.connFail', { error: result.error || t('saasTenant.dataSource.msg.unknownError') }))
    }
  } catch (e: any) {
    connectorTestStatus.value = { ...connectorTestStatus.value, [row.id]: 'fail' }
    toast.error(e.message || t('saasTenant.dataSource.msg.testConnFailed'))
  } finally {
    testingConnectorId.value = null
  }
}

async function handleDeleteConnector(row: any) {
  if (!confirm(t('saasTenant.dataSource.msg.confirmDeleteConnector', { name: row.name }))) return
  try {
    await deleteConnector(row.id)
    await Promise.all([loadConnectors(), loadSchemas()])
    selectedSchemaIds.value = selectedSchemaIds.value.filter(id => schemas.value.some(schema => schema.id === id))
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.deleteFailed'))
  }
}

// ===== Connector form modal =====
const showConnectorModal = ref(false)
const editingConnector = ref<Connector | null>(null)
const testingForm = ref(false)
const testResult = ref<{ success: boolean; version?: string; error?: string } | null>(null)

const connectorForm = ref({
  name: '',
  db_type: 'mysql',
  host: '',
  port: '3306',
  database_name: '',
  username: '',
  password: '',
})

// 各数据库类型的默认端口：新建时切换类型自动带出（编辑时类型不可改，不联动）
const DEFAULT_PORT: Record<string, string> = { mysql: '3306', postgresql: '5432' }

watch(() => connectorForm.value.db_type, (dbType) => {
  if (editingConnector.value) return
  const port = DEFAULT_PORT[dbType]
  if (port) connectorForm.value.port = port
})

function openConnectorDialog(connector?: any) {
  editingConnector.value = connector || null
  testResult.value = null
  if (connector) {
    connectorForm.value = {
      name: connector.name,
      db_type: connector.db_type,
      host: connector.host,
      port: String(connector.port),
      database_name: connector.database_name,
      username: connector.username,
      password: '',
    }
  } else {
    connectorForm.value = {
      name: '',
      db_type: 'mysql',
      host: '',
      port: '3306',
      database_name: '',
      username: '',
      password: '',
    }
  }
  showConnectorModal.value = true
}

async function testConnectionForm() {
  testingForm.value = true
  testResult.value = null
  try {
    testResult.value = await testConnection({
      db_type: connectorForm.value.db_type,
      host: connectorForm.value.host,
      port: Number(connectorForm.value.port),
      database_name: connectorForm.value.database_name,
      username: connectorForm.value.username,
      password: connectorForm.value.password,
    })
  } catch (e: any) {
    testResult.value = { success: false, error: e.message }
  } finally {
    testingForm.value = false
  }
}

// 防重复提交：保存请求进行中时禁止再次点击（并发保存会创建重复连接器）
const savingConnector = ref(false)

async function saveConnector() {
  if (savingConnector.value) return
  const form = connectorForm.value
  if (!form.name || !form.host || !form.database_name || !form.username) {
    alert(t('saasTenant.dataSource.msg.fillRequired'))
    return
  }

  savingConnector.value = true
  try {
    if (editingConnector.value) {
      const updateData: Record<string, any> = {
        name: form.name,
        host: form.host,
        port: Number(form.port),
        database_name: form.database_name,
        username: form.username,
      }
      if (form.password) {
        updateData.password = form.password
      }
      await updateConnector(editingConnector.value.id, updateData)
    } else {
      if (!form.password) {
        alert(t('saasTenant.dataSource.msg.fillPassword'))
        return
      }
      const created = await createConnector({
        name: form.name,
        db_type: form.db_type,
        host: form.host,
        port: Number(form.port),
        database_name: form.database_name,
        username: form.username,
        password: form.password,
      })
      // 从向导里就地新建连接器：保存后自动选中，继续选表流程
      if (showWizard.value && created?.id) {
        wizardConnectorId.value = created.id
      }
    }
    showConnectorModal.value = false
    await loadConnectors()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.saveFailed'))
  } finally {
    savingConnector.value = false
  }
}

// ===== Relations =====
// 关联关系管理抽成独立组件 RelationsModal（列表页与向导完成页共用）：
// 增删保存成功后组件 emit changed，页面刷新「关联数」
const showRelationsModal = ref(false)
// 从向导完成页进入时传本批新入库的表名（只推断这些表）；列表页工具栏进入时不传（推断全部）
const relationsScope = ref<string[]>([])
// 已保存的关联关系：列表页「关联数」按它统计（页面加载取一次，关联弹框增删后经 changed 刷新）
const savedRelations = ref<RelationItem[]>([])

// 「关联数」= 已保存关联里 from_table 或 to_table 等于该行表名的条数
// （metadata.columns[].foreign_key 无写入方恒为 0，不再使用）
function countRelations(row: any): number {
  const name = rowTableName(row)
  return savedRelations.value.filter(r => r.from_table === name || r.to_table === name).length
}

async function loadSavedRelations() {
  try {
    savedRelations.value = await listRelations()
  } catch (e) {
    console.error('加载关联关系失败', e)
    savedRelations.value = []
  }
}

// scope 不传 = 推断全部已注册的表；后续向导完成页传本批表名调用
function openRelationsDialog(scope?: string[]) {
  relationsScope.value = Array.isArray(scope) ? scope : []
  showRelationsModal.value = true
}

// ===== Init =====
onMounted(async () => {
  await initTenantAuth()
  if (!isScopeAdmin.value) {
    authState.value = 'denied'
    return
  }
  authState.value = 'allowed'
  loadSchemas()
  loadConnectors()
  loadSavedRelations()
  // 名称列展示需要目录解析；后台加载不阻塞列表渲染与默认导入
  ensureAgentOptions()
})
</script>
