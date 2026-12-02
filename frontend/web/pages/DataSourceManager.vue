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
        <div class="flex gap-2">
          <BaseButton @click="openUploadDialog">{{ $t('saasTenant.dataSource.uploadExcelCsv') }}</BaseButton>
          <BaseButton intent="secondary" @click="openRelationsDialog">{{ $t('saasTenant.dataSource.manageRelations') }}</BaseButton>
        </div>
      </div>

      <!-- 批量设置可用智能体：仅选中后出现，未选不常驻；全选限当前页 -->
      <div v-if="isScopeAdmin && selectedSchemaIds.length > 0" class="flex items-center gap-3 mb-3">
        <span class="text-sm text-muted">{{ $t('saasTenant.dataSource.selectedTables', { count: selectedSchemaIds.length }) }}</span>
        <BaseButton size="sm" @click="openBatchScopeDialog">{{ $t('saasTenant.dataSource.setAgentScope') }}</BaseButton>
      </div>

      <BaseTable :columns="schemaColumns" :data="(schemas as any[])" row-key="id">
        <template #index="{ index }">{{ seqNumber(index) }}</template>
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
          <a
            v-if="isSchemaDownloadable(row)"
            class="text-primary-600 hover:text-primary-700 hover:underline cursor-pointer"
            :title="$t('saasTenant.dataSource.downloadSourceTip')"
            @click="handleSchemaDownload(row)"
          >{{ schemaSourceDisplay(row) }}</a>
          <span v-else>{{ row.metadata?.source_info || '-' }}</span>
        </template>
        <template #source_status="{ row }">
          <BaseBadge :intent="sourceStatusIntent(row.source_status)">
            {{ sourceStatusLabel(row.source_status) }}
          </BaseBadge>
        </template>
        <template #agent_scope="{ row }">
          <!-- 管理员：范围文本+编辑图标的链接式按钮，原生 button 保证 Tab/Enter/Space 与可见焦点；
               普通用户：只读文本 -->
          <button
            v-if="isScopeAdmin"
            type="button"
            class="inline-flex items-center gap-1 px-1 -mx-1 rounded text-primary-600 hover:text-primary-700 hover:underline cursor-pointer focus:outline-none focus:ring-2 focus:ring-primary-500"
            @click="openSingleScopeDialog(row)"
          >
            <span>{{ agentScopeDisplay(row) }}</span>
            <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 1 1 2.652 2.652L10.582 16.07a4.5 4.5 0 0 1-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 0 1 1.13-1.897l8.932-8.931zm0 0L19.5 7.125" />
            </svg>
          </button>
          <span v-else class="text-muted">{{ agentScopeDisplay(row) }}</span>
        </template>
        <template #columns_count="{ row }">{{ row.metadata?.columns?.length || 0 }}</template>
        <template #relations="{ row }">{{ countRelations(row) }}</template>
        <template #created_at="{ row }">{{ formatDate(row.created_at) }}</template>
        <template #actions="{ row }">
          <div class="flex gap-2">
            <BaseButton intent="ghost" size="sm" @click="editSchema(row)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton intent="danger" size="sm" @click="handleDeleteSchema(row)">{{ $t('common.button.delete') }}</BaseButton>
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
          <BaseBadge :intent="row.is_active ? 'success' : 'danger'">
            {{ row.is_active ? $t('saasTenant.dataSource.statusActive') : $t('saasTenant.dataSource.statusInactive') }}
          </BaseBadge>
        </template>
        <template #tables_count="{ row }">{{ row.imported_tables?.length || 0 }}</template>
        <template #actions="{ row }">
          <div class="flex gap-2">
            <BaseButton intent="ghost" size="sm" :disabled="testingConnectorId === row.id" @click="testConnector(row)">
              {{ testingConnectorId === row.id ? $t('saasTenant.dataSource.testing') : $t('saasTenant.dataSource.testBtn') }}
            </BaseButton>
            <BaseButton intent="ghost" size="sm" @click="openConnectorDialog(row)">{{ $t('common.button.edit') }}</BaseButton>
            <BaseButton intent="ghost" size="sm" @click="openImportDialog(row)">{{ $t('saasTenant.dataSource.importBtn') }}</BaseButton>
            <BaseButton intent="danger" size="sm" @click="handleDeleteConnector(row)">{{ $t('common.button.delete') }}</BaseButton>
          </div>
        </template>
        <template v-if="loadingConnectors" #empty>{{ $t('common.state.loading') }}</template>
        <template v-else #empty>{{ $t('saasTenant.dataSource.emptyConnectors') }}</template>
      </BaseTable>
    </div>

    <!-- Modal: Schema Review -->
    <BaseModal v-model="showSchemaReview" :title="$t('saasTenant.dataSource.schemaReviewTitle', { name: currentSchema?.table_name || '' })" size="xl" mode="edit">
      <div v-if="reviewSchemas.length > 0 && currentSchema" class="space-y-4">
        <div class="flex justify-between items-center">
          <span class="text-muted text-sm">{{ currentReviewIndex + 1 }} / {{ reviewSchemas.length }}</span>
        </div>
        <!-- 本批新表可用智能体：紧凑摘要，默认不展开名单；更改复用选择弹框，
             弹框点保存才更新本批草稿（仅前端状态）。首张新表成功入库后锁定为只读。 -->
        <div v-if="!editingSchemaDoc" class="flex items-center gap-2 bg-surface-hover rounded px-3 py-2 text-sm">
          <span class="text-muted shrink-0">{{ $t('saasTenant.dataSource.batchScopePrefix') }}</span>
          <span class="text-default font-medium truncate">{{ importBatchScopeLabel }}</span>
          <!-- 名单编辑仅管理员可用（Q1：普通用户可见但只读）；角色未就绪同样只读，
               不影响按默认共享的导入 -->
          <BaseButton
            v-if="!importBatchLocked && isScopeAdmin"
            intent="ghost"
            size="sm"
            class="shrink-0"
            @click="openImportScopeDialog"
          >{{ $t('saasTenant.dataSource.change') }}</BaseButton>
          <span v-else class="text-xs text-muted shrink-0">{{ $t('saasTenant.dataSource.batchLocked') }}</span>
        </div>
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
        <BaseButton intent="secondary" :disabled="schemaSaving" @click="skipSchema">{{ $t('saasTenant.dataSource.skip') }}</BaseButton>
        <BaseButton :disabled="schemaSaving" @click="confirmSchema">
          {{ schemaSaving ? $t('saasTenant.dataSource.confirmingImport') : $t('saasTenant.dataSource.confirmImportBtn') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: 可用智能体选择（单表 / 批量 / 导入批次共用同一弹框与选择规则） -->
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
        <BaseButton @click="saveConnector">{{ $t('common.button.save') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: Import tables from connector -->
    <BaseModal v-model="showImportModal" :title="$t('saasTenant.dataSource.importDbTitle')" size="lg">
      <div v-if="remoteTables.length > 0">
        <div
          v-for="table in remoteTables"
          :key="table.table_name"
          class="flex items-center gap-3 py-2 border-b border-default"
        >
          <input type="checkbox" v-model="selectedTables" :value="table.table_name" />
          <span class="text-default">{{ table.table_name }}</span>
          <span class="text-muted text-sm">{{ $t('saasTenant.dataSource.rowsCols', { rows: table.row_count, cols: table.columns?.length || 0 }) }}</span>
        </div>
      </div>
      <div v-else class="text-muted text-center py-8">{{ $t('common.state.loading') }}</div>
      <template #footer>
        <BaseButton intent="secondary" @click="showImportModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :disabled="selectedTables.length === 0 || importing" @click="doImport">
          {{ importing ? $t('saasTenant.dataSource.importing') : $t('saasTenant.dataSource.importSelected') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: Relations management -->
    <BaseModal v-model="showRelationsModal" :title="$t('saasTenant.dataSource.relationsTitle')" size="xl" mode="view">
      <div class="flex justify-between items-center mb-4">
        <BaseButton intent="secondary" :disabled="inferring" @click="inferRelations">
          {{ inferring ? $t('saasTenant.dataSource.inferring') : $t('saasTenant.dataSource.autoInfer') }}
        </BaseButton>
      </div>
      <BaseTable :columns="relationColumns" :data="(relations as any[])" row-key="id">
        <template #index="{ index }">{{ index + 1 }}</template>
        <template #from="{ row }">{{ row.from_table }}.{{ row.from_column }}</template>
        <template #to="{ row }">{{ row.to_table }}.{{ row.to_column }}</template>
        <template #type="{ row }">{{ row.relation_type }}</template>
        <template #description="{ row }">{{ row.description || '-' }}</template>
        <template #actions="{ row }">
          <BaseButton intent="danger" size="sm" @click="handleDeleteRelation(row)">{{ $t('common.button.delete') }}</BaseButton>
        </template>
        <template #empty>{{ $t('saasTenant.dataSource.emptyRelations') }}</template>
      </BaseTable>
      <div class="mt-4 pt-4 border-t border-default">
        <h4 class="text-sm font-medium text-muted mb-3">{{ $t('saasTenant.dataSource.manualAddTitle') }}</h4>
        <div class="grid grid-cols-2 gap-3">
          <BaseInput v-model="newRelation.from_table" :placeholder="$t('saasTenant.dataSource.phFromTable')" />
          <BaseInput v-model="newRelation.from_column" :placeholder="$t('saasTenant.dataSource.phFromColumn')" />
          <BaseInput v-model="newRelation.to_table" :placeholder="$t('saasTenant.dataSource.phToTable')" />
          <BaseInput v-model="newRelation.to_column" :placeholder="$t('saasTenant.dataSource.phToColumn')" />
        </div>
        <div class="mt-2">
          <BaseInput v-model="newRelation.description" :placeholder="$t('saasTenant.dataSource.phRelationDesc')" />
        </div>
        <BaseButton class="mt-2" @click="handleAddRelation">{{ $t('saasTenant.dataSource.addBtn') }}</BaseButton>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showRelationsModal = false">{{ $t('common.button.close') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: Upload Progress -->
    <BaseModal v-model="uploading" :title="$t('saasTenant.dataSource.analyzingTitle')" size="md">
      <div class="py-4">
        <div class="flex items-start gap-3 mb-4">
          <div class="w-2.5 h-2.5 rounded-full bg-primary-500 animate-pulse mt-1.5 shrink-0"></div>
          <div class="flex-1 min-w-0">
            <div class="text-sm text-default font-medium">{{ uploadStage || $t('saasTenant.dataSource.preparing') }}</div>
            <div v-if="uploadFilename" class="text-xs text-muted mt-1 truncate">{{ uploadFilename }}</div>
          </div>
        </div>

        <div v-if="uploadSheetInfo" class="bg-surface-hover rounded-lg px-4 py-3">
          <div class="flex items-center justify-between mb-2">
            <span class="text-xs text-muted">{{ $t('saasTenant.dataSource.analyzingSheets') }}</span>
            <span class="text-xs text-muted">{{ uploadSheetInfo.current }} / {{ uploadSheetInfo.total }}</span>
          </div>
          <div class="text-sm text-default">{{ uploadSheetInfo.sheetName }}</div>
          <div class="mt-2 h-1.5 bg-gray-200 rounded-full overflow-hidden">
            <div
              class="h-full bg-primary-500 transition-all duration-300"
              :style="{ width: (uploadSheetInfo.total > 0 ? (uploadSheetInfo.current / uploadSheetInfo.total) * 100 : 0) + '%' }"
            ></div>
          </div>
        </div>

        <div v-if="uploadCompletedSheets.length > 0" class="mt-3 space-y-1">
          <div
            v-for="s in uploadCompletedSheets"
            :key="s.current"
            class="flex items-center gap-2 text-xs text-muted"
          >
            <svg class="w-3.5 h-3.5 text-success-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7" />
            </svg>
            <span class="truncate">{{ s.sheetName }} → {{ s.tableName || $t('saasTenant.dataSource.unnamed') }}</span>
          </div>
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" :disabled="uploadCancelling" @click="cancelUpload">
          {{ uploadCancelling ? $t('saasTenant.dataSource.cancelling') : $t('saasTenant.dataSource.cancelUploadBtn') }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Modal: 上传校验结果（修复确认 / 错误引导） -->
    <BaseModal v-model="showValidationModal" :title="$t('saasTenant.dataSource.validationTitle')" size="lg">
      <div class="py-2 space-y-3">
        <div class="text-xs text-muted bg-info-50 border border-info-200 rounded-lg px-3 py-2">
          {{ $t('saasTenant.dataSource.specIntroPre') }}<span class="text-default">{{ $t('saasTenant.dataSource.specIntroBold') }}</span>{{ $t('saasTenant.dataSource.specIntroEnd') }}
        </div>

        <div
          v-for="s in validationSheets"
          :key="s.sheet_name"
          class="border rounded-lg px-3 py-3"
          :class="{
            'border-danger-300 bg-danger-50': s.verdict === 'error',
            'border-warning-300 bg-warning-50': s.verdict === 'fixable',
            'border-default bg-surface': s.verdict === 'ok',
          }"
        >
          <div class="flex items-center gap-2">
            <input
              v-if="s.verdict !== 'error'"
              type="checkbox"
              v-model="validationSelection[s.sheet_name]"
              class="w-3.5 h-3.5 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
            />
            <BaseBadge :intent="s.verdict === 'ok' ? 'success' : s.verdict === 'fixable' ? 'warning' : 'danger'">
              {{ s.verdict === 'ok' ? $t('saasTenant.dataSource.verdictOk') : s.verdict === 'fixable' ? $t('saasTenant.dataSource.verdictFixable') : $t('saasTenant.dataSource.verdictError') }}
            </BaseBadge>
            <span class="text-sm font-medium text-default">{{ s.sheet_name }}</span>
          </div>

          <ul v-if="s.issues.length" class="mt-2 space-y-1">
            <li v-for="(issue, i) in s.issues" :key="i" class="text-xs text-default">· {{ issue }}</li>
          </ul>

          <ul v-if="s.column_warnings.length" class="mt-2 space-y-1">
            <li v-for="(w, i) in s.column_warnings" :key="'w' + i" class="text-xs text-muted">· {{ w }}{{ $t('saasTenant.dataSource.columnWarningSuffix') }}</li>
          </ul>

          <!-- fixable 预览：规范化后 AI 看到的样子 -->
          <div v-if="s.verdict === 'fixable' && s.preview" class="mt-3">
            <div class="text-xs text-muted mb-1">{{ $t('saasTenant.dataSource.fixablePreviewTitle') }}</div>
            <div class="table-scroll-wrapper">
              <BaseTable
                :columns="previewColumns(s)"
                :data="previewRows(s)"
                row-key="__idx"
              />
            </div>
          </div>
        </div>

        <div v-if="allSheetsError" class="text-xs text-danger-600">
          {{ $t('saasTenant.dataSource.allSheetsErrorText') }}
        </div>
      </div>
      <template #footer>
        <BaseButton intent="secondary" @click="showValidationModal = false">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton v-if="!allSheetsError" @click="confirmImport">
          {{ $t('saasTenant.dataSource.confirmImportCount', { count: selectedSheetCount }) }}
        </BaseButton>
      </template>
    </BaseModal>

    <!-- Hidden file input -->
    <input ref="fileInput" type="file" accept=".xlsx,.xls,.csv" style="display:none" @change="handleFileSelect" />
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseTable from '@/components/ui/BaseTable.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BasePagination from '@/components/ui/BasePagination.vue'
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
  listRemoteTables,
  importTables,
  uploadExcelStream,
  confirmUploadStream,
  type SheetValidation,
  type UploadStreamCallbacks,
  listSchemas,
  saveSchema,
  updateSchema,
  updateAgentScope,
  deleteSchema,
  inferRelations as inferRelationsApi,
  listRelations,
  addRelation as addRelationApi,
  deleteRelation as deleteRelationApi,
  type Connector,
  type SchemaDocument,
  type SchemaInfo,
  type RelationItem,
} from '@/api/dataSource'
import { formatDateTime as formatDate } from '@/utils/date'
import { downloadDocument } from '@/api/knowledge'

const { t } = useI18n()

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

// schemaColumns 依赖管理员角色：选择列仅管理员可见
const schemaColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  ...(isScopeAdmin.value ? [{ key: 'select', label: '', width: '40px' }] : []),
  { key: 'title', label: t('saasTenant.dataSource.labelTableName') },
  { key: 'source', label: t('saasTenant.dataSource.col.source') },
  { key: 'source_status', label: t('saasTenant.dataSource.col.status'), width: '100px' },
  { key: 'agent_scope', label: t('saasTenant.dataSource.col.agentScope'), width: '150px' },
  { key: 'columns_count', label: t('saasTenant.dataSource.col.fields'), width: '80px' },
  { key: 'relations', label: t('saasTenant.dataSource.col.relations'), width: '80px' },
  { key: 'created_at', label: t('saasTenant.dataSource.col.createdAt'), width: '160px' },
  { key: 'actions', label: t('common.table.actions'), width: '120px' },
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

function countRelations(row: any): number {
  const cols = row.metadata?.columns
  if (!Array.isArray(cols)) return 0
  return cols.filter((c: any) => c.foreign_key).length
}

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

// ===== Schema review modal =====
const showSchemaReview = ref(false)
const reviewSchemas = ref<SchemaInfo[]>([])
const currentReviewIndex = ref(0)
const editingSchemaDoc = ref<SchemaDocument | null>(null)
// 本批新表的可用智能体草稿（null=共享）。仅是本次导入表单的临时值：
// 弹框点保存才更新，取消丢弃；新批次或切换租户重置，不记忆上次名单
const importBatchScope = ref<string[] | null>(null)
// 首张新表成功入库后锁定摘要（只读回显）；跳过/保存失败不锁定。
// 锁定只表示摘要不可再改，已绑定名单继续随后续每张新表提交
const importBatchLocked = ref(false)
// 重复命中已有表（后端保留原名单），批次结束用一条结果提示统一列出
const batchExistingTitles = ref<string[]>([])

const currentSchema = computed(() => reviewSchemas.value[currentReviewIndex.value] || null)

// 摘要显示格式与列表一致：全部智能体 / 名称 / 名称 +N
const importBatchScopeLabel = computed(() => {
  const ids = importBatchScope.value
  if (!ids || ids.length === 0) return t('saasTenant.dataSource.allAgents')
  const first = agentIdLabel(ids[0])
  return ids.length === 1 ? first : `${first} +${ids.length - 1}`
})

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

function openSchemaReview(schemasData: SchemaInfo[]) {
  reviewSchemas.value = schemasData.map(s => ({
    ...s,
    columns: s.columns.map(c => ({ ...c })),
  }))
  currentReviewIndex.value = 0
  editingSchemaDoc.value = null
  // 新批次重置为本批草稿：默认共享，不沿用上一次导入的专用名单
  importBatchScope.value = null
  importBatchLocked.value = false
  batchExistingTitles.value = []
  showSchemaReview.value = true
}

// 防重复提交：入库请求进行中时禁止再次点击（并发提交会在后端事务锁上互相阻塞）
const schemaSaving = ref(false)

async function confirmSchema() {
  if (!currentSchema.value || schemaSaving.value) return
  const schema = currentSchema.value
  let saveResult: Awaited<ReturnType<typeof saveSchema>> | null = null
  schemaSaving.value = true
  try {
    try {
      if (editingSchemaDoc.value) {
        await updateSchema(editingSchemaDoc.value.id, schema)
      } else {
        const batchIds = importBatchScope.value
        // 已绑定批次名单随每张新表确认入库提交；从未保存过更改则按共享创建（不传字段）
        saveResult = await saveSchema({
          ...schema,
          ...(batchIds && batchIds.length > 0 ? { allowed_agent_ids: batchIds } : {}),
        })
      }
    } catch (e: any) {
      alert(e.message || t('saasTenant.dataSource.msg.saveFailed'))
      return // 保存失败不锁定本批摘要
    }

    if (!editingSchemaDoc.value) {
      // 首张新表成功入库即锁定摘要，避免中途改名单使前面已保存表保持旧值
      importBatchLocked.value = true
      if (saveResult?.existing) {
        // 重复命中已有表：后端保留原范围，本批值不覆盖
        batchExistingTitles.value.push(schema.table_name)
      }
    }

    if (currentReviewIndex.value < reviewSchemas.value.length - 1) {
      currentReviewIndex.value++
    } else {
      showSchemaReview.value = false
      if (!editingSchemaDoc.value && batchExistingTitles.value.length > 0) {
        alert(t('saasTenant.dataSource.msg.batchExistingResult', { names: batchExistingTitles.value.join('、') }))
      }
      await loadSchemas()
    }
  } finally {
    schemaSaving.value = false
  }
}

function skipSchema() {
  if (currentReviewIndex.value < reviewSchemas.value.length - 1) {
    currentReviewIndex.value++
  } else {
    showSchemaReview.value = false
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
  if (importBatchLocked.value) return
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

async function editSchema(row: any) {
  const schema: SchemaInfo = {
    table_name: row.metadata?.table_name || (row.title || '').replace(/^\[数据表\] /, ''),
    description: row.summary || '',
    source_info: row.metadata?.source_info || '',
    ...(row.metadata?.source && typeof row.metadata.source === 'object' ? { source: row.metadata.source } : {}),
    ...(row.metadata && 'connector_id' in row.metadata ? { connector_id: row.metadata.connector_id } : {}),
    columns: row.metadata?.columns || [],
  }
  openSchemaReview([schema])
  // openSchemaReview 会重置为新建批次；编辑已有表必须在其后绑定目标文档，
  // 确认入库才走 updateSchema（否则会误发 POST 重复建表），
  // 且编辑视图不显示本批摘要、不修改原名单（§18.8.4）
  editingSchemaDoc.value = row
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

// ===== Upload =====
const fileInput = ref<HTMLInputElement | null>(null)

// 上传进度状态
const uploading = ref(false)
const uploadFilename = ref('')
const uploadStage = ref('')
const uploadSheetInfo = ref<{ current: number; total: number; sheetName: string } | null>(null)
const uploadCompletedSheets = ref<{ current: number; sheetName: string; tableName: string }[]>([])
const uploadCancelling = ref(false)
let uploadAbortHandle: { cancel: () => void } | null = null

function openUploadDialog() {
  fileInput.value?.click()
}

function resetUploadState() {
  uploadStage.value = ''
  uploadSheetInfo.value = null
  uploadCompletedSheets.value = []
  uploadFilename.value = ''
  uploadCancelling.value = false
  uploadAbortHandle = null
  showValidationModal.value = false
  validationSheets.value = []
  validationSelection.value = {}
  pendingConfirmFileId.value = ''
  pendingConfirmFilename.value = ''
}

function cancelUpload() {
  if (!uploadAbortHandle) return
  uploadCancelling.value = true
  uploadAbortHandle.cancel()
  uploading.value = false
  resetUploadState()
}

// ===== 校验结果弹框（修复确认 / 错误引导） =====
const showValidationModal = ref(false)
const validationSheets = ref<SheetValidation[]>([])
const validationSelection = ref<Record<string, boolean>>({})
const pendingConfirmFileId = ref('')
const pendingConfirmFilename = ref('')  // 用户原始文件名（确认导入时回传后端，避免来源列显示 uuid 文件名）

const allSheetsError = computed(() =>
  validationSheets.value.length > 0 && validationSheets.value.every(s => s.verdict === 'error')
)
const selectedSheetCount = computed(() =>
  validationSheets.value.filter(s => s.verdict !== 'error' && validationSelection.value[s.sheet_name]).length
)

function openValidationModal(sheets: SheetValidation[], fileId: string, filename: string = '') {
  validationSheets.value = sheets
  pendingConfirmFileId.value = fileId
  pendingConfirmFilename.value = filename
  const selection: Record<string, boolean> = {}
  for (const s of sheets) {
    selection[s.sheet_name] = s.verdict !== 'error'
  }
  validationSelection.value = selection
  showValidationModal.value = true
}

function previewColumns(s: SheetValidation) {
  return (s.preview?.columns || []).map((c, i) => ({ key: 'c' + i, label: c || t('saasTenant.dataSource.colNameN', { n: i + 1 }) }))
}

function previewRows(s: SheetValidation) {
  return (s.preview?.rows || []).map((row, idx) => {
    const obj: Record<string, any> = { __idx: idx }
    row.forEach((v, i) => { obj['c' + i] = v || '' })
    return obj
  })
}

async function confirmImport() {
  const sheets = validationSheets.value
    .filter(s => s.verdict !== 'error' && validationSelection.value[s.sheet_name])
    .map(s => ({
      sheet_name: s.sheet_name,
      header_row: s.header_row || 1,
      selected: true,
    }))
  const unselected = validationSheets.value
    .filter(s => s.verdict !== 'error' && !validationSelection.value[s.sheet_name])
    .map(s => ({ sheet_name: s.sheet_name, header_row: s.header_row || 1, selected: false }))
  if (sheets.length === 0) {
    alert(t('saasTenant.dataSource.msg.selectSheet'))
    return
  }

  showValidationModal.value = false
  // 复用上传进度弹框继续展示规范化 + schema 推断进度
  uploading.value = true
  uploadStage.value = t('saasTenant.dataSource.stage.confirmSort')
  uploadCompletedSheets.value = []

  const payload = {
    file_id: pendingConfirmFileId.value,
    sheets: [...sheets, ...unselected],
    filename: pendingConfirmFilename.value || undefined,
  }
  uploadAbortHandle = confirmUploadStream(payload, uploadStreamCallbacks())
}

/** 上传/确认共用的 SSE 回调集合 */
function uploadStreamCallbacks(): UploadStreamCallbacks {
  return {
    onConnected: (filename: string) => {
      uploadFilename.value = filename
      uploadStage.value = t('saasTenant.dataSource.stage.received')
    },
    onProgress: (_stage: string, message: string) => {
      uploadStage.value = message
    },
    onValidation: (sheets: SheetValidation[]) => {
      validationSheets.value = sheets
    },
    onSheetProgress: (current: number, total: number, sheetName: string) => {
      uploadSheetInfo.value = { current, total, sheetName }
    },
    onSheetDone: (current: number, total: number, sheetName: string, tableName: string) => {
      uploadSheetInfo.value = { current, total, sheetName }
      uploadCompletedSheets.value.push({ current, sheetName, tableName })
    },
    onNeedsConfirmation: (fileId: string, filename: string) => {
      uploading.value = false
      uploadAbortHandle = null
      uploadFilename.value = ''
      openValidationModal(validationSheets.value, fileId, filename)
    },
    onComplete: (schemas) => {
      uploading.value = false
      uploadAbortHandle = null
      if (schemas && schemas.length > 0) {
        openSchemaReview(schemas)
      } else {
        alert(t('saasTenant.dataSource.msg.noValidSchema'))
      }
      resetUploadState()
    },
    onError: (message: string, validation?: { sheets: SheetValidation[] }) => {
      uploading.value = false
      uploadAbortHandle = null
      if (validation?.sheets?.length) {
        // 结构校验整体拒绝：仅关进度弹框，打开校验弹框展示引导（不清 validation 状态）
        uploadFilename.value = ''
        openValidationModal(validation.sheets, '')
        return
      }
      alert(message || t('saasTenant.dataSource.msg.uploadFailed'))
      resetUploadState()
    },
  }
}

async function handleFileSelect(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  input.value = ''

  // 立即打开进度弹框
  resetUploadState()
  uploading.value = true
  uploadFilename.value = file.name
  uploadStage.value = t('saasTenant.dataSource.stage.uploading')

  uploadAbortHandle = uploadExcelStream(file, uploadStreamCallbacks())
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
  { key: 'status', label: t('saasTenant.dataSource.col.status'), width: '80px' },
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

async function testConnector(row: any) {
  testingConnectorId.value = row.id
  try {
    const result = await testSavedConnector(row.id)
    if (result.success) {
      alert(t('saasTenant.dataSource.connSuccess', { version: result.version || '' }))
    } else {
      alert(t('saasTenant.dataSource.connFail', { error: result.error || t('saasTenant.dataSource.msg.unknownError') }))
    }
    await loadConnectors()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.testConnFailed'))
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

async function saveConnector() {
  const form = connectorForm.value
  if (!form.name || !form.host || !form.database_name || !form.username) {
    alert(t('saasTenant.dataSource.msg.fillRequired'))
    return
  }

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
      await createConnector({
        name: form.name,
        db_type: form.db_type,
        host: form.host,
        port: Number(form.port),
        database_name: form.database_name,
        username: form.username,
        password: form.password,
      })
    }
    showConnectorModal.value = false
    await loadConnectors()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.saveFailed'))
  }
}

// ===== Import modal =====
const showImportModal = ref(false)
const remoteTables = ref<{ table_name: string; row_count: number; columns: { name: string; type: string }[] }[]>([])
const selectedTables = ref<string[]>([])
const importing = ref(false)
const importingConnectorId = ref<string | null>(null)

async function openImportDialog(connector: any) {
  importingConnectorId.value = connector.id
  selectedTables.value = []
  remoteTables.value = []
  showImportModal.value = true

  try {
    remoteTables.value = await listRemoteTables(connector.id)
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.remoteTablesFailed'))
    showImportModal.value = false
  }
}

async function doImport() {
  if (selectedTables.value.length === 0 || !importingConnectorId.value) return
  importing.value = true
  try {
    const result = await importTables(importingConnectorId.value, selectedTables.value)
    showImportModal.value = false
    if (result.schemas && result.schemas.length > 0) {
      openSchemaReview(result.schemas)
    } else {
      alert(t('saasTenant.dataSource.msg.importDone'))
      await loadSchemas()
    }
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.importFailed'))
  } finally {
    importing.value = false
  }
}

// ===== Relations modal =====
const showRelationsModal = ref(false)
const relations = ref<(RelationItem & { id?: number })[]>([])
const inferring = ref(false)
const newRelation = ref({
  from_table: '',
  from_column: '',
  to_table: '',
  to_column: '',
  description: '',
})

const relationColumns = computed(() => [
  { key: 'index', label: t('common.table.seq'), width: '60px' },
  { key: 'from', label: t('saasTenant.dataSource.col.from') },
  { key: 'to', label: t('saasTenant.dataSource.col.to') },
  { key: 'type', label: t('saasTenant.dataSource.col.type'), width: '100px' },
  { key: 'description', label: t('saasTenant.dataSource.labelDescription') },
  { key: 'actions', label: t('common.table.actions'), width: '80px' },
])

async function openRelationsDialog() {
  showRelationsModal.value = true
  try {
    relations.value = await listRelations()
  } catch (e) {
    console.error('加载关联关系失败', e)
    relations.value = []
  }
}

async function inferRelationsFn() {
  inferring.value = true
  try {
    const schemaDocIds = schemas.value.map(s => s.id)
    if (schemaDocIds.length === 0) {
      alert(t('saasTenant.dataSource.msg.noTablesForInfer'))
      return
    }
    const inferred = await inferRelationsApi(schemaDocIds)
    relations.value = inferred
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.inferFailed'))
  } finally {
    inferring.value = false
  }
}

// Alias for template
const inferRelations = inferRelationsFn

async function handleAddRelation() {
  const r = newRelation.value
  if (!r.from_table || !r.from_column || !r.to_table || !r.to_column) {
    alert(t('saasTenant.dataSource.msg.fillRelation'))
    return
  }
  try {
    await addRelationApi({
      from_table: r.from_table,
      from_column: r.from_column,
      to_table: r.to_table,
      to_column: r.to_column,
      relation_type: 'manual',
      description: r.description || undefined,
    })
    newRelation.value = { from_table: '', from_column: '', to_table: '', to_column: '', description: '' }
    relations.value = await listRelations()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.addRelationFailed'))
  }
}

async function handleDeleteRelation(row: any) {
  const from = `${row.from_table}.${row.from_column}`
  const to = `${row.to_table}.${row.to_column}`
  if (!confirm(t('saasTenant.dataSource.msg.confirmDeleteRelation', { from, to }))) return
  try {
    await deleteRelationApi({
      from_table: row.from_table,
      from_column: row.from_column,
      to_table: row.to_table,
      to_column: row.to_column,
    })
    relations.value = await listRelations()
  } catch (e: any) {
    alert(e.message || t('saasTenant.dataSource.msg.deleteRelationFailed'))
  }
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
  // 名称列展示需要目录解析；后台加载不阻塞列表渲染与默认导入
  ensureAgentOptions()
})
</script>
