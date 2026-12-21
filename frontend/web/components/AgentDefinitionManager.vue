<template>
  <div class="h-screen flex flex-col bg-gray-50">
    <!-- Toast -->
    <div class="fixed top-[20%] left-1/2 -translate-x-1/2 z-50 space-y-2">
      <TransitionGroup name="toast">
        <div v-for="toast in toasts" :key="toast.id"
          :class="['px-4 py-2 rounded-lg shadow-lg text-sm flex items-center gap-2',
            toast.type === 'success' ? 'bg-success-500 text-white' : '',
            toast.type === 'error' ? 'bg-danger-500 text-white' : '',
            toast.type === 'info' ? 'bg-info-500 text-white' : ''
          ]">
          <span>{{ toast.message }}</span>
        </div>
      </TransitionGroup>
    </div>

    <main class="flex-1 flex overflow-hidden">
      <div class="flex-1 flex flex-col min-w-0">
        <AppHeader
          :title="$t('saasMisc.agentDef.title')"
          :is-online="true"
          :is-logged-in="effectiveIsLoggedIn"
          :user="displayUser"
        >
        </AppHeader>

        <div class="flex-1 flex overflow-hidden">
          <!-- Left: List -->
          <div class="w-72 flex-shrink-0 border-r border-gray-200 bg-white overflow-y-auto">
            <div class="p-3 space-y-2">
              <div class="flex gap-2">
                <button @click="openCreateDialog"
                  class="flex-1 px-3 py-2 text-sm bg-primary-600 text-white rounded-lg hover:bg-primary-700 flex items-center justify-center gap-1">
                  <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4" />
                  </svg>
                  {{ $t('saasMisc.agentDef.newAgent') }}
                </button>
                <button @click="triggerImportFile" :disabled="importing"
                  class="px-3 py-2 text-sm text-gray-700 border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-50">
                  {{ importing ? $t('saasMisc.agentDef.importing') : $t('saasMisc.agentDef.import') }}
                </button>
                <input ref="importFileInput" type="file" accept=".json,application/json" class="hidden"
                  @change="onImportFileChange" />
              </div>
              <input v-model="searchQuery" type="text" :placeholder="$t('saasMisc.agentDef.searchPlaceholder')"
                class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
            </div>
            <div v-if="filteredList.length === 0" class="p-4 text-sm text-gray-400 text-center">
              {{ $t('saasMisc.agentDef.listEmpty') }}
            </div>
            <div v-for="item in filteredList" :key="item.agent_id"
              @click="selectAgent(item)"
              :class="['p-3 mx-2 mb-1 rounded-lg cursor-pointer transition-colors border',
                selectedAgentId === item.agent_id
                  ? 'bg-primary-50 border-primary-200'
                  : 'border-transparent hover:bg-gray-50']">
              <div class="flex items-center justify-between">
                <span class="text-sm font-medium text-gray-800 truncate">{{ item.name }}</span>
                <span :class="['px-1.5 py-0.5 text-xs rounded',
                  item.status === 'active' ? 'bg-success-100 text-success-700' : 'bg-gray-100 text-gray-500']">
                  {{ item.status === 'active' ? $t('saasMisc.agentDef.statusActive') : $t('saasMisc.agentDef.statusDisabled') }}
                </span>
              </div>
              <div class="text-xs text-gray-400 mt-0.5 truncate">{{ item.agent_id }}</div>
              <div v-if="item.latest_version" class="text-xs text-gray-400 mt-0.5">
                Prompt V{{ item.latest_version }}
              </div>
            </div>
          </div>

          <!-- Right: Detail/Edit -->
          <div class="flex-1 flex flex-col min-w-0 overflow-hidden">
            <div v-if="!selectedAgent && !pendingCreate" class="flex-1 flex items-center justify-center text-gray-400">
              <div class="text-center">
                <svg class="w-12 h-12 mx-auto mb-3 text-gray-300" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z" />
                </svg>
                <p class="text-sm">{{ $t('saasMisc.agentDef.emptyDetail') }}</p>
              </div>
            </div>

            <div v-else class="flex-1 flex overflow-hidden">
              <!-- Definition Area (left half) -->
              <div class="w-[45%] flex flex-col border-r border-gray-200 overflow-y-auto p-4">
                <div class="flex items-center justify-between mb-4">
                  <h3 class="text-sm font-semibold text-gray-700">{{ $t('saasMisc.agentDef.defConfig') }}</h3>
                  <div class="flex gap-2">
                    <button @click="saveDefinition"
                      class="px-3 py-1.5 text-xs bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50"
                      :disabled="saving || !canSaveDefinition">
                      {{ saving ? $t('common.state.saving') : (pendingCreate ? $t('saasMisc.agentDef.saveAsNew') : $t('saasMisc.agentDef.saveDef')) }}
                    </button>
                    <button v-if="!pendingCreate" @click="handleExport" :disabled="exporting"
                      class="px-3 py-1.5 text-xs text-gray-700 border border-gray-200 rounded-lg hover:bg-gray-50 disabled:opacity-50">
                      {{ exporting ? $t('saasMisc.agentDef.exporting') : $t('saasMisc.agentDef.exportConfig') }}
                    </button>
                    <button v-if="!pendingCreate" @click="confirmDelete"
                      class="px-3 py-1.5 text-xs text-danger-600 border border-danger-200 rounded-lg hover:bg-danger-50 disabled:opacity-50"
                      :disabled="deletingAgent">
                      {{ deletingAgent ? $t('common.state.deleting') : $t('common.button.delete') }}
                    </button>
                  </div>
                </div>

                <!-- 从内置数字员工复制创建的提示条 -->
                <div v-if="pendingCreate" class="mb-3 flex items-center justify-between bg-primary-50 border border-primary-200 rounded-lg px-3 py-2">
                  <span class="text-xs text-primary-700">{{ $t('saasMisc.agentDef.copyingSource', { name: pendingCreate.source_name }) }}</span>
                  <button @click="cancelPendingCreate"
                    class="text-xs text-gray-500 hover:text-gray-700 whitespace-nowrap ml-2">{{ $t('common.button.cancel') }}</button>
                </div>

                <div class="space-y-3">
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.agentId') }} <span class="text-danger-500">*</span></label>
                    <input v-model="form.agent_id" type="text" :disabled="!pendingCreate"
                      :class="pendingCreate
                        ? 'w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400'
                        : 'w-full px-3 py-1.5 text-sm bg-gray-100 border border-gray-200 rounded-lg'" />
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.name') }} <span class="text-danger-500">*</span></label>
                    <input v-model="form.name" type="text"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.nameEn') }}</label>
                    <input v-model="form.name_en" type="text"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.description') }}</label>
                    <textarea v-model="form.description" rows="2"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400"></textarea>
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.descriptionEn') }}</label>
                    <textarea v-model="form.description_en" rows="2"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400"></textarea>
                  </div>

                  <!-- Skills Picker -->
                  <div>
                    <div class="flex items-center justify-between mb-1">
                      <label class="text-xs text-gray-500">{{ $t('saasMisc.agentDef.field.skills') }}</label>
                      <FullscreenPicker :title="$t('saasMisc.agentDef.field.skills')" :selected-count="form.skills?.allowed?.length || 0">
                        <template #content>
                          <div class="space-y-1.5">
                            <label v-for="skill in availableSkills" :key="skill.id"
                              class="flex items-center gap-3 px-3 py-2 text-sm bg-white rounded-lg border border-gray-200 hover:border-gray-300 cursor-pointer">
                              <input type="checkbox"
                                class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
                                :checked="form.skills?.allowed?.includes(skill.id)" @change="toggleSkill(skill.id)" />
                              <span class="font-medium text-gray-700">{{ skill.name }}</span>
                              <span class="text-gray-400 truncate flex-1" :title="skill.description">{{ skill.description }}</span>
                            </label>
                            <div v-if="availableSkills.length === 0" class="text-sm text-gray-400 py-2">{{ $t('common.state.loading') }}</div>
                          </div>
                        </template>
                      </FullscreenPicker>
                    </div>
                    <div class="bg-gray-50 rounded-lg p-2 max-h-40 overflow-y-auto space-y-1">
                      <label v-for="skill in availableSkills" :key="skill.id"
                        class="flex items-center gap-2 px-2 py-1 text-xs bg-white rounded border border-gray-100 hover:border-gray-200 cursor-pointer">
                        <input type="checkbox" :checked="form.skills?.allowed?.includes(skill.id)"
                          @change="toggleSkill(skill.id)" />
                        <span class="font-medium text-gray-700">{{ skill.name }}</span>
                        <span class="text-gray-400 truncate flex-1" :title="skill.description">{{ skill.description }}</span>
                      </label>
                      <div v-if="availableSkills.length === 0" class="text-xs text-gray-400 py-1">{{ $t('common.state.loading') }}</div>
                    </div>
                  </div>

                  <!-- Tools Picker -->
                  <div>
                    <div class="flex items-center justify-between mb-1">
                      <label class="text-xs text-gray-500">{{ $t('saasMisc.agentDef.field.tools') }}</label>
                      <FullscreenPicker :title="$t('saasMisc.agentDef.field.tools')" :selected-count="additionalTools.length">
                        <template #content>
                          <div class="space-y-1.5">
                            <label class="flex items-center gap-2 text-sm text-gray-600">
                              <input type="checkbox" v-model="toolsInherit"
                                class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
                              {{ $t('saasMisc.agentDef.inheritTools') }}
                            </label>
                            <label class="flex items-center gap-2 text-sm text-gray-600">
                              <input type="checkbox" v-model="allowLocalRuntimeTools"
                                class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500" />
                              {{ $t('saasMisc.agentDef.allowRuntimeTools') }}
                            </label>
                            <div v-if="!toolsInherit" class="space-y-1.5">
                              <label v-for="tool in selectableTools" :key="tool.id"
                                class="flex items-center gap-3 px-3 py-2 text-sm bg-white rounded-lg border border-gray-200 hover:border-gray-300 cursor-pointer"
                                :class="toolSources(tool.id) ? 'opacity-75' : ''">
                                <input type="checkbox"
                                  class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
                                  :checked="additionalTools.includes(tool.id) || !!toolSources(tool.id)"
                                  :disabled="!!toolSources(tool.id)" @change="toggleTool(tool.id)" />
                                <span class="font-medium text-gray-700">{{ tool.name }}</span>
                                <BaseBadge v-if="toolSources(tool.id)" intent="info" size="sm"
                                  :title="$t('saasMisc.agentDef.skillDepTip', { skills: toolSources(tool.id)!.join('、') })">{{ $t('saasMisc.agentDef.skillDep') }}</BaseBadge>
                                <span class="text-[11px] text-gray-400 font-mono" :title="tool.id">{{ tool.id }}</span>
                                <span class="text-gray-400 truncate flex-1" :title="tool.description">{{ tool.description }}</span>
                              </label>
                              <div v-if="selectableTools.length === 0" class="text-sm text-gray-400 py-2">{{ $t('common.state.loading') }}</div>
                            </div>
                          </div>
                        </template>
                      </FullscreenPicker>
                    </div>
                    <div class="bg-gray-50 rounded-lg p-2">
                      <label class="flex items-center gap-2 text-xs text-gray-600 mb-2">
                        <input type="checkbox" v-model="toolsInherit" />
                        {{ $t('saasMisc.agentDef.inheritTools') }}
                      </label>
                      <label class="flex items-center gap-2 text-xs text-gray-600 mb-2">
                        <input type="checkbox" v-model="allowLocalRuntimeTools" />
                        {{ $t('saasMisc.agentDef.allowRuntimeTools') }}
                      </label>
                      <div v-if="!toolsInherit" class="max-h-40 overflow-y-auto space-y-1">
                        <label v-for="tool in selectableTools" :key="tool.id"
                          class="flex items-center gap-2 px-2 py-1 text-xs bg-white rounded border border-gray-100 hover:border-gray-200 cursor-pointer"
                          :class="toolSources(tool.id) ? 'opacity-75' : ''">
                          <input type="checkbox" :checked="additionalTools.includes(tool.id) || !!toolSources(tool.id)"
                            :disabled="!!toolSources(tool.id)" @change="toggleTool(tool.id)" />
                          <span class="font-medium text-gray-700">{{ tool.name }}</span>
                          <BaseBadge v-if="toolSources(tool.id)" intent="info" size="sm"
                            :title="$t('saasMisc.agentDef.skillDepTip', { skills: toolSources(tool.id)!.join('、') })">{{ $t('saasMisc.agentDef.skillDep') }}</BaseBadge>
                          <span class="text-[11px] text-gray-400 font-mono" :title="tool.id">{{ tool.id }}</span>
                          <span class="text-gray-400 truncate flex-1" :title="tool.description">{{ tool.description }}</span>
                        </label>
                        <div v-if="selectableTools.length === 0" class="text-xs text-gray-400 py-1">{{ $t('common.state.loading') }}</div>
                      </div>
                    </div>
                  </div>

                  <!-- Reply Style Selector -->
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.replyStyle') }}</label>
                    <select v-model="form.reply_style"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400">
                      <option :value="null">{{ $t('saasMisc.agentDef.defaultOption') }}</option>
                      <option v-for="style in replyStyles" :key="style.id" :value="style.id">
                        {{ style.name }}<template v-if="style.description"> — {{ style.description }}</template>
                      </option>
                    </select>
                  </div>

                  <!-- LLM 配置覆盖 -->
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.identityMode') }}</label>
                    <select v-model="form.identity_mode"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400">
                      <option :value="null">{{ $t('saasMisc.agentDef.identityModeAuto') }}</option>
                      <option :value="AgentIdentityMode.ASSIGNEE_PROXY">{{ $t('saasMisc.agentDef.identityModeAssigneeProxy') }}</option>
                      <option :value="AgentIdentityMode.VISITOR_SELF">{{ $t('saasMisc.agentDef.identityModeVisitorSelf') }}</option>
                    </select>
                    <p class="text-[11px] text-gray-400 mt-1">{{ $t('saasMisc.agentDef.identityModeHint') }}</p>
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.llmProvider') }}</label>
                    <select v-model="form.llm_provider"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400">
                      <option :value="null">{{ $t('saasMisc.agentDef.providerInheritGlobal') }}</option>
                      <option value="deepseek">deepseek</option>
                      <option value="qwen">qwen</option>
                      <option value="zhipu">zhipu</option>
                    </select>
                    <p class="text-[11px] text-gray-400 mt-1">{{ $t('saasMisc.agentDef.providerHint') }}</p>
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.thinking') }}</label>
                    <select v-model="form.enable_thinking"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400">
                      <option :value="null">{{ $t('saasMisc.agentDef.thinkingDefault') }}</option>
                      <option :value="true">{{ $t('saasMisc.agentDef.thinkingOn') }}</option>
                      <option :value="false">{{ $t('saasMisc.agentDef.thinkingOff') }}</option>
                    </select>
                    <p class="text-[11px] text-gray-400 mt-1">{{ $t('saasMisc.agentDef.thinkingHint') }}</p>
                  </div>
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.modelOverrides') }}</label>
                    <div class="bg-gray-50 rounded-lg p-2 space-y-1.5">
                      <div class="grid grid-cols-[80px_1fr] items-center gap-2">
                        <span class="text-xs text-gray-600">deepseek</span>
                        <input v-model="form.llm_model_codes.deepseek" type="text" :placeholder="$t('saasMisc.customize.modelPlaceholder')"
                          :class="modelCodeErrors.deepseek ? 'border-danger-500 focus:border-danger-500' : ''"
                          @input="sanitizeModelCode('deepseek', $event)"
                          class="w-full px-2 py-1 text-xs bg-white border border-gray-200 rounded focus:outline-none focus:border-primary-400" />
                      </div>
                      <div class="grid grid-cols-[80px_1fr] items-center gap-2">
                        <span class="text-xs text-gray-600">qwen</span>
                        <input v-model="form.llm_model_codes.qwen" type="text" :placeholder="$t('saasMisc.customize.modelPlaceholder')"
                          :class="modelCodeErrors.qwen ? 'border-danger-500 focus:border-danger-500' : ''"
                          @input="sanitizeModelCode('qwen', $event)"
                          class="w-full px-2 py-1 text-xs bg-white border border-gray-200 rounded focus:outline-none focus:border-primary-400" />
                      </div>
                      <div class="grid grid-cols-[80px_1fr] items-center gap-2">
                        <span class="text-xs text-gray-600">zhipu</span>
                        <input v-model="form.llm_model_codes.zhipu" type="text" :placeholder="$t('saasMisc.customize.modelPlaceholder')"
                          :class="modelCodeErrors.zhipu ? 'border-danger-500 focus:border-danger-500' : ''"
                          @input="sanitizeModelCode('zhipu', $event)"
                          class="w-full px-2 py-1 text-xs bg-white border border-gray-200 rounded focus:outline-none focus:border-primary-400" />
                      </div>
                      <p v-if="modelCodeErrorText" class="text-[11px] text-danger-500">{{ modelCodeErrorText }}</p>
                    </div>
                    <p class="text-[11px] text-gray-400 mt-1">{{ $t('saasMisc.agentDef.asciiOnly') }}</p>
                  </div>

                  <!-- Recap 轮后任务编辑器 -->
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.recap') }}</label>
                    <div class="bg-gray-50 rounded-lg p-2 space-y-1.5">
                      <div v-for="(task, i) in recapTasks" :key="i"
                        class="flex items-center gap-1.5 bg-white rounded-lg p-1.5 border border-gray-100">
                        <select v-model="task.name" :disabled="!!recapSources(task.name)"
                          class="px-1.5 py-1 text-xs border border-gray-200 rounded focus:outline-none focus:border-primary-400 flex-1 min-w-0 disabled:bg-gray-100 disabled:text-gray-400">
                          <option v-for="opt in recapTaskOptions" :key="opt.name" :value="opt.name" :title="opt.description">
                            {{ opt.name }}
                          </option>
                        </select>
                        <BaseBadge v-if="recapSources(task.name)" intent="info" size="sm"
                          :title="$t('saasMisc.agentDef.recapBroughtTip', { skills: recapSources(task.name)!.join('、') })">{{ $t('saasMisc.agentDef.recapBrought') }}</BaseBadge>
                        <select v-model="task.when" :disabled="!!recapSources(task.name)"
                          class="px-1.5 py-1 text-xs border border-gray-200 rounded focus:outline-none focus:border-primary-400 disabled:bg-gray-100 disabled:text-gray-400">
                          <option v-for="w in recapWhenOptions" :key="w" :value="w">{{ w }}</option>
                        </select>
                        <label class="flex items-center gap-1 text-xs text-gray-600 whitespace-nowrap cursor-pointer">
                          <input type="checkbox" v-model="task.enabled" />{{ $t('saasMisc.agentDef.statusActive') }}
                        </label>
                        <button v-if="!recapSources(task.name)" @click="recapTasks.splice(i, 1)"
                          class="text-danger-400 hover:text-danger-600 text-sm px-1">&times;</button>
                      </div>
                      <button @click="addRecapTask"
                        class="w-full px-2 py-1 text-xs text-primary-600 bg-primary-50 hover:bg-primary-100 rounded-lg">
                        {{ $t('saasMisc.agentDef.addTask') }}
                      </button>
                    </div>
                    <p class="text-[11px] text-gray-400 mt-1">{{ $t('saasMisc.agentDef.recapHint') }}</p>
                  </div>

                  <!-- Business Pages Editor -->
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.businessPages') }}</label>
                    <div class="bg-gray-50 rounded-lg p-2 space-y-1.5">
                      <div v-for="(page, i) in businessPages" :key="i"
                        class="bg-white rounded-lg p-1.5 border border-gray-100">
                        <div class="flex items-center gap-1">
                          <MenuIcon :icon="page.icon" />
                          <span class="text-xs text-default flex-1 truncate">{{ page.title }}</span>
                          <span class="text-xs text-gray-400 truncate">{{ page.route }}</span>
                          <button @click="businessPages.splice(i, 1)"
                            class="text-danger-400 hover:text-danger-600 text-sm px-1">&times;</button>
                        </div>
                        <!-- 业务菜单英文名（title_i18n.en；展示层按 locale 取值缺回落 title） -->
                        <div class="flex items-center gap-1 mt-1">
                          <span class="text-[10px] text-gray-400 flex-shrink-0">EN</span>
                          <input v-model="page.title_i18n.en" type="text"
                            :placeholder="$t('saasMisc.agentDef.field.pageTitleEnPlaceholder')"
                            class="flex-1 min-w-0 px-2 py-0.5 text-xs border border-gray-200 rounded focus:outline-none focus:border-primary-400" />
                        </div>
                      </div>
                      <button @click="showPageSelector = true"
                        class="w-full px-2 py-1 text-xs text-primary-600 bg-primary-50 hover:bg-primary-100 rounded-lg">
                        {{ $t('saasMisc.agentDef.pickFromLibrary') }}
                      </button>
                    </div>
                  </div>

                  <!-- Chat Toolbar Buttons -->
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.toolbarButtons') }}</label>
                    <div class="bg-gray-50 rounded-lg p-2 space-y-1.5">
                      <label v-for="btn in toolbarButtonOptions" :key="btn.id"
                        class="flex items-center gap-2 text-xs text-gray-600 cursor-pointer">
                        <input type="checkbox"
                          class="w-4 h-4 rounded border-primary-200 text-primary-600 focus:ring-primary-500"
                          :checked="chatToolbar.includes(btn.id)" @change="toggleToolbarButton(btn.id)" />
                        <span class="text-gray-700">{{ $t(btn.labelKey) }}</span>
                        <span class="text-gray-400 font-mono">{{ btn.id }}</span>
                      </label>
                      <div v-if="toolbarButtonOptions.length === 0" class="text-xs text-gray-400 py-1">{{ $t('saasMisc.agentDef.noToolbarButtons') }}</div>
                    </div>
                  </div>

                  <!-- Upload Accept -->
                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.uploadAccept') }}</label>
                    <input v-model="uploadAccept" type="text" :placeholder="$t('saasMisc.agentDef.uploadAcceptPlaceholder')"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
                    <p class="text-[11px] text-gray-400 mt-1">{{ $t('saasMisc.agentDef.uploadAcceptHint') }}</p>
                  </div>

                  <div>
                    <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.status') }}</label>
                    <select v-model="form.status"
                      class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400">
                      <option value="active">{{ $t('saasMisc.agentDef.statusActive') }}</option>
                      <option value="disabled">{{ $t('saasMisc.agentDef.statusDisabled') }}</option>
                    </select>
                  </div>
                </div>
              </div>

              <!-- Prompt Area (right half) — Template + Sections -->
              <div class="w-[55%] flex flex-col overflow-hidden">
                <div class="p-4 pb-2 flex-shrink-0">
                  <div class="flex items-center justify-between mb-2">
                    <h3 class="text-sm font-semibold text-gray-700">System Prompt</h3>
                    <div class="flex gap-2">
                      <button @click="showVersionHistoryDialog = true"
                        class="px-3 py-1.5 text-xs border border-gray-300 text-gray-600 rounded-lg hover:bg-gray-50">
                        {{ $t('saasMisc.agentDef.history') }}
                      </button>
                      <button @click="openRollbackDialog"
                        class="px-3 py-1.5 text-xs border border-gray-300 text-gray-600 rounded-lg hover:bg-gray-50 disabled:opacity-50"
                        :disabled="!previousVersion || promptSaving">
                        {{ $t('saasMisc.customize.rollback') }}
                      </button>
                      <button @click="commitPromptVersion"
                        class="px-3 py-1.5 text-xs bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50"
                        :disabled="promptSaving">
                        {{ promptSaving ? $t('common.state.saving') : $t('common.button.save') }}
                      </button>
                    </div>
                  </div>
                  <div v-if="selectedAgent?.latest_version" class="text-xs text-gray-400">
                    {{ $t('saasMisc.agentDef.currentVersion', { version: selectedAgent.latest_version }) }}
                    <span class="text-info-600 ml-1">{{ $t('saasMisc.agentDef.templateVars', { n: sectionKeys.length }) }}</span>
                  </div>
                </div>

                <div class="flex-1 overflow-y-auto px-4 pb-4">
                  <!-- Template + Sections Editor (full width) -->
                  <div class="flex flex-col min-w-0">
                  <!-- Template textarea -->
                  <div class="text-xs text-gray-400 mb-1">{{ $t('saasMisc.agentDef.templateHint', { ph: phToken }) }}</div>
                  <MyTextarea
                    v-model="promptContent"
                    :rows="6"
                    monospace
                    show-char-count
                    :min-height="'200px'"
                    :placeholder="$t('saasMisc.agentDef.templatePlaceholder', { ph: phToken })"
                    @input="onPromptInput"
                  />

                    <!-- Section Variables Editor (dynamic, from template parsing) -->
                    <div v-if="sectionKeys.length > 0" class="mt-3 space-y-2">
                      <div class="flex items-center justify-between">
                        <div class="text-xs font-medium text-gray-500">{{ $t('saasMisc.agentDef.sectionVars') }}</div>
                        <button @click="saveAllSections"
                          class="px-2 py-1 text-[10px] bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50"
                          :disabled="promptSaving">
                          {{ promptSaving ? $t('common.state.saving') : $t('saasMisc.agentDef.saveAll') }}
                        </button>
                      </div>
                      <div v-for="key in sectionKeys" :key="key" class="border border-gray-100 rounded-lg p-2">
                        <MyTextarea
                          v-model="sections[key]"
                          :ref="el => bindSectionRef(key, el)"
                          :rows="3"
                          monospace
                          show-char-count
                          enable-preview
                          :busy="optimizingKey === key"
                          :busy-text="$t('saasMisc.agentDef.optimizingWithKey', { key })"
                          :min-height="'72px'"
                          :label="key"
                          :placeholder="$t('saasMisc.agentDef.sectionPlaceholder', { key })"
                          @optimize="optimizeSection(key)"
                        >
                          <template #extra>
                            <button @click="optimizeSection(key)"
                              class="px-2 py-0.5 text-[10px] text-info-600 bg-info-50 hover:bg-info-100 rounded disabled:opacity-50"
                              :disabled="optimizingKey === key || !sections[key]?.trim()">
                              {{ optimizingKey === key ? $t('saasMisc.agentDef.optimizing') : $t('saasMisc.agentDef.aiOptimize') }}
                            </button>
                          </template>
                        </MyTextarea>
                      </div>
                    </div>
                    <div v-else class="mt-3 text-xs text-gray-400 py-2">
                      <span>{{ $t('saasMisc.agentDef.noPlaceholder', { ph: phToken, ex: exToken }) }}</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </main>

    <!-- Create Dialog -->
    <div v-if="createDialogVisible" class="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div class="bg-white rounded-xl shadow-xl w-full max-w-lg p-6">
        <h3 class="text-base font-semibold mb-4">{{ $t('saasMisc.agentDef.newAgent') }}</h3>
        <div class="space-y-3">
          <div>
            <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.agentId') }} <span class="text-danger-500">*</span></label>
            <input v-model="createForm.agent_id" type="text" :placeholder="$t('saasMisc.agentDef.createDialog.idPlaceholder')"
              class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
          </div>
          <div>
            <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.name') }} <span class="text-danger-500">*</span></label>
            <input v-model="createForm.name" type="text" :placeholder="$t('saasMisc.agentDef.createDialog.namePlaceholder')"
              class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
          </div>
          <div>
            <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.field.description') }}</label>
            <input v-model="createForm.description" type="text" :placeholder="$t('saasMisc.agentDef.createDialog.descPlaceholder')"
              class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
          </div>
          <div>
            <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.createDialog.promptLabel') }} <span class="text-danger-500">*</span></label>
            <MyTextarea
              v-model="createForm.system_prompt"
              :rows="6"
              monospace
              :min-height="'120px'"
              :placeholder="$t('saasMisc.agentDef.createDialog.promptPlaceholder', { ph: phToken })"
            />
          </div>
        </div>
        <div class="flex justify-end gap-2 mt-4">
          <button @click="createDialogVisible = false"
            class="px-4 py-2 text-sm border border-gray-300 text-gray-600 rounded-lg hover:bg-gray-50">{{ $t('common.button.cancel') }}</button>
          <button @click="doCreate" :disabled="creating"
            class="px-4 py-2 text-sm bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50">
            {{ creating ? $t('saasMisc.agentDef.createDialog.creating') : $t('saasMisc.agentDef.createDialog.create') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Version History Dialog（只读） -->
    <div v-if="showVersionHistoryDialog" class="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div class="bg-white rounded-xl shadow-xl w-full max-w-lg max-h-[80vh] flex flex-col p-6">
        <div class="flex items-center justify-between mb-4 flex-shrink-0">
          <h3 class="text-base font-semibold">{{ $t('saasMisc.agentDef.history') }}</h3>
          <button @click="showVersionHistoryDialog = false" class="p-1 text-gray-400 hover:text-gray-600">&times;</button>
        </div>
        <div v-if="versionsLoading" class="text-sm text-gray-400 py-4 text-center">{{ $t('common.state.loading') }}</div>
        <div v-else-if="versions.length === 0" class="text-sm text-gray-400 py-4 text-center">{{ $t('saasMisc.agentDef.versionDialog.empty') }}</div>
        <div v-else class="flex-1 overflow-y-auto space-y-1.5">
          <div v-for="v in versions" :key="v.version"
            :class="['p-3 rounded-lg border',
              v.version === currentVersionNum ? 'border-primary-200 bg-primary-50' : 'border-gray-100']">
            <div class="flex items-center gap-2">
              <span class="text-sm font-medium"
                :class="v.version === currentVersionNum ? 'text-primary-700' : 'text-gray-700'">
                V{{ v.version }}
              </span>
              <span v-if="v.version === currentVersionNum"
                class="px-1.5 py-0.5 text-xs bg-primary-100 text-primary-700 rounded">{{ $t('saasMisc.agentDef.versionDialog.current') }}</span>
            </div>
            <div class="text-xs text-gray-400 mt-1">
              {{ formatTime(v.created_at) }}
              <span v-if="v.created_by" class="ml-2">by {{ v.created_by }}</span>
            </div>
            <div v-if="v.commit_message" class="text-xs text-gray-500 mt-1">
              {{ v.commit_message }}
            </div>
          </div>
        </div>
        <div v-if="versions.length >= 2" class="mt-3 pt-3 border-t border-gray-100">
          <button @click="showVersionHistoryDialog = false; showDiffDialog = true"
            class="w-full px-3 py-2 text-sm text-info-600 bg-info-50 hover:bg-info-100 rounded-lg">
            {{ $t('saasMisc.agentDef.versionDialog.diff') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Rollback Confirm Dialog -->
    <div v-if="showRollbackDialog" class="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div class="bg-white rounded-xl shadow-xl w-full max-w-lg max-h-[80vh] flex flex-col p-6">
        <div class="flex items-center justify-between mb-4 flex-shrink-0">
          <h3 class="text-base font-semibold">{{ $t('saasMisc.customize.rollbackTitle') }}</h3>
          <button @click="showRollbackDialog = false" class="p-1 text-gray-400 hover:text-gray-600">&times;</button>
        </div>
        <p class="text-sm text-gray-600 mb-2 flex-shrink-0">
          {{ $t('saasMisc.agentDef.rollbackPreview', { version: previousVersion?.version, time: formatTime(previousVersion?.created_at || '') }) }}
        </p>
        <pre class="flex-1 min-h-0 bg-gray-50 rounded-lg p-3 text-xs text-gray-700 overflow-auto whitespace-pre-wrap font-mono">{{ previousVersion?.content }}</pre>
        <div class="flex justify-end gap-2 mt-4 flex-shrink-0">
          <button @click="showRollbackDialog = false"
            class="px-4 py-2 text-sm border border-gray-300 text-gray-600 rounded-lg hover:bg-gray-50">{{ $t('common.button.cancel') }}</button>
          <button @click="confirmRollback" :disabled="rollbackLoading"
            class="px-4 py-2 text-sm bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50">
            {{ rollbackLoading ? $t('saasMisc.customize.rollingBack') : $t('saasMisc.customize.confirmRollback') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Diff Dialog -->
    <div v-if="showDiffDialog" class="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div class="bg-white rounded-xl shadow-xl w-full max-w-4xl max-h-[80vh] flex flex-col p-6">
        <div class="flex items-center justify-between mb-4 flex-shrink-0">
          <h3 class="text-base font-semibold">{{ $t('saasMisc.agentDef.versionDialog.diff') }}</h3>
          <button @click="showDiffDialog = false" class="p-1 text-gray-400 hover:text-gray-600">&times;</button>
        </div>
        <div class="flex gap-3 mb-4 flex-shrink-0">
          <div class="flex items-center gap-2">
            <label class="text-sm text-gray-500">{{ $t('saasMisc.agentDef.diffFrom') }}</label>
            <select v-model="diffFrom" class="px-2 py-1 text-sm border border-gray-300 rounded-lg">
              <option v-for="v in versions" :key="v.version" :value="v.version">V{{ v.version }}</option>
            </select>
          </div>
          <div class="flex items-center gap-2">
            <label class="text-sm text-gray-500">{{ $t('saasMisc.agentDef.diffTo') }}</label>
            <select v-model="diffTo" class="px-2 py-1 text-sm border border-gray-300 rounded-lg">
              <option v-for="v in versions" :key="v.version" :value="v.version">V{{ v.version }}</option>
            </select>
          </div>
          <button @click="loadDiff" :disabled="diffLoading"
            class="px-3 py-1 text-sm text-white bg-primary-600 hover:bg-primary-700 rounded-lg disabled:opacity-50">
            {{ diffLoading ? $t('saasMisc.agentDef.comparing') : $t('saasMisc.agentDef.compare') }}
          </button>
        </div>
        <div v-if="diffData" class="flex-1 flex gap-4 overflow-hidden min-h-0">
          <div class="flex-1 flex flex-col min-w-0">
            <div class="text-sm font-medium text-gray-500 mb-1">V{{ diffData.from.version }}</div>
            <pre class="flex-1 bg-gray-50 rounded-lg p-3 text-xs text-gray-700 overflow-auto whitespace-pre-wrap font-mono">{{ diffData.from.content }}</pre>
          </div>
          <div class="flex-1 flex flex-col min-w-0">
            <div class="text-sm font-medium text-gray-500 mb-1">V{{ diffData.to.version }}</div>
            <pre class="flex-1 bg-primary-50 rounded-lg p-3 text-xs text-gray-700 overflow-auto whitespace-pre-wrap font-mono">{{ diffData.to.content }}</pre>
          </div>
        </div>
      </div>
    </div>

    <!-- Page Meta Selector -->
    <PageMetaSelector
      v-model="showPageSelector"
      :selected-page-ids="selectedPageIds"
      :agent-description="form.description || ''"
      @select="onPagesSelected"
    />

    <!-- 导入冲突弹框 -->
    <BaseModal v-model="conflictDialog" :title="$t('saasMisc.agentDef.conflict.title')" size="md">
      <div class="space-y-3">
        <p class="text-sm text-default">
          {{ $t('saasMisc.agentDef.conflict.existsBefore', { name: conflictInfo?.name }) }}<span class="font-mono text-xs">{{ conflictInfo?.agent_id }}</span>{{ $t('saasMisc.agentDef.conflict.existsAfter') }}
        </p>
        <p v-if="conflictInfo?.type === 'builtin'" class="text-xs text-warning-600 bg-warning-50 rounded px-3 py-2">
          {{ $t('saasMisc.agentDef.conflict.builtin') }}
        </p>
        <div class="space-y-2">
          <label v-if="conflictInfo?.type !== 'builtin'" class="flex items-center gap-2 text-sm">
            <input type="radio" value="overwrite" v-model="conflictMode" class="w-4 h-4 text-primary-600" />
            {{ $t('saasMisc.agentDef.conflict.overwrite') }}
          </label>
          <label class="flex items-center gap-2 text-sm">
            <input type="radio" value="rename" v-model="conflictMode" class="w-4 h-4 text-primary-600" />
            {{ $t('saasMisc.agentDef.conflict.rename') }}
          </label>
        </div>
        <div v-if="conflictMode === 'rename'" class="space-y-2 pl-6">
          <div>
            <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.conflict.newAgentId') }} <span class="text-danger-500">*</span></label>
            <input v-model="renameId" type="text"
              class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
          </div>
          <div>
            <label class="text-xs text-gray-500 mb-1 block">{{ $t('saasMisc.agentDef.conflict.newName') }}</label>
            <input v-model="renameName" type="text"
              class="w-full px-3 py-1.5 text-sm border border-gray-200 rounded-lg focus:outline-none focus:border-primary-400" />
          </div>
        </div>
        <p class="text-xs text-gray-400">{{ $t('saasMisc.agentDef.conflict.hint') }}</p>
      </div>
      <template #footer>
        <button @click="conflictDialog = false"
          class="px-4 py-2 text-sm text-gray-700 border border-gray-200 rounded-lg hover:bg-gray-50">{{ $t('common.button.cancel') }}</button>
        <button @click="confirmConflictImport" :disabled="importing"
          class="px-4 py-2 text-sm bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50">
          {{ importing ? $t('saasMisc.agentDef.importing') : $t('saasMisc.agentDef.conflict.confirm') }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import AppHeader from './AppHeader.vue'
import PageMetaSelector from './PageMetaSelector.vue'
import MyTextarea from './ui/MyTextarea.vue'
import MenuIcon from './ui/MenuIcon.vue'
import FullscreenPicker from './ui/FullscreenPicker.vue'
import BaseBadge from './ui/BaseBadge.vue'
import BaseModal from './ui/BaseModal.vue'
import {
  listDefinitions, getDefinition, createDefinition,
  updateDefinition, deleteDefinition, updateSystemPrompt,
  listVersions, getVersion, diffVersions, rollbackSystemPrompt,
  listToolsMeta, listSkillsMeta, listReplyStylesMeta, listRecapTasksMeta,
  getSections, saveSection, optimizeSection as apiOptimizeSection,
  exportDefinition, importDefinition,
  type AgentDefinition, type PromptVersion, type DiffResult,
  type ToolMeta, type SkillMeta, type ReplyStyleMeta, type RecapTaskMeta,
  type ImportPayload, type ImportConflict, type AgentExportEnvelope,
} from '@/api/agentDefinitions'
import { AgentIdentityMode } from '@/api/enums'
import { listToolbarButtonMeta } from '@/components/chat/toolbar-buttons/registry'
import { useTenantAuth } from '@/composables/useTenantAuth'

// ============== Auth (portal mode) ==============
const { admin: portalAdmin, isLoggedIn: tenantIsLoggedIn } = useTenantAuth()
const { t } = useI18n()
// 模板占位符 token：文本插值里内嵌 '{{...}}' 会被 mustache 提前闭合，须经 script 常量传入；
// token 示例名走 i18n（computed 随语言切换更新），花括号在代码侧拼接，
// 避免整串 {{...}} 进 locale 消息被 vue-i18n 当插值编译
const phToken = computed(() => `{{${t('saasMisc.agentDef.phTokenName')}}}`)
const exToken = '{{role_description}}'
const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
// AppHeader 展示用户（登录态缺失时回退到"管理员"占位）
const displayUser = computed(() =>
  portalAdmin.value ? { username: portalAdmin.value.username } : { username: t('saasMisc.agentDef.adminFallback') }
)

// ============== State ==============
const agents = ref<AgentDefinition[]>([])
const selectedAgentId = ref<string | null>(null)
const selectedAgent = ref<AgentDefinition | null>(null)
const loadingDefinition = ref(false)
let definitionRequest = 0
const searchQuery = ref('')
const toasts = ref<{ id: number; message: string; type: string }[]>([])
let toastId = 0

// Form state
const form = ref<Record<string, any>>({})
const toolsInherit = ref(true)
const allowLocalRuntimeTools = ref(false)
const toolListKey = ref<'allowed' | 'additional'>('additional')
const additionalTools = ref<string[]>([])
const saving = ref(false)

// Metadata for pickers
const availableTools = ref<ToolMeta[]>([])
const selectableTools = computed(() => {
  const known = new Set(availableTools.value.map(tool => tool.id))
  const saved: string[] = form.value.tools?.[toolListKey.value] || []
  return [...availableTools.value, ...saved.filter(id => !known.has(id))
    .map(id => ({ id, name: id, description: '' }))]
})
const availableSkills = ref<SkillMeta[]>([])
const replyStyles = ref<ReplyStyleMeta[]>([])

// Business pages（title_i18n 为业务菜单名称多语言映射，随 business_pages JSONB 整体落库）
const businessPages = ref<{ id: string; title: string; icon: string; route: string; title_i18n: Record<string, string> }[]>([])
const showPageSelector = ref(false)
const selectedPageIds = computed(() => businessPages.value.map(p => p.id))

// Recap 轮后任务（通用任务编辑器，任务名/触发时机选项来自 /meta/recap-tasks）
const recapTasks = ref<{ name: string; when: string; enabled: boolean }[]>([])
const recapTaskOptions = ref<RecapTaskMeta[]>([])
const recapWhenOptions = ref<string[]>([])

// 技能带入的 recap 任务与工具：由当前勾选技能的 requires_recap/requires_tools 实时推导，
// 不持久化来源字段；条目名 -> 带入它的技能显示名列表（用于锁定态与来源徽章）
const skillDerivedRecap = computed<Map<string, string[]>>(() => {
  const map = new Map<string, string[]>()
  for (const skillId of form.value.skills?.allowed || []) {
    const skill = availableSkills.value.find(s => s.id === skillId)
    if (!skill) continue
    for (const req of skill.requires_recap || []) {
      const names = map.get(req.name) || []
      names.push(skill.name)
      map.set(req.name, names)
    }
  }
  return map
})

const skillDerivedTools = computed<Map<string, string[]>>(() => {
  const map = new Map<string, string[]>()
  for (const skillId of form.value.skills?.allowed || []) {
    const skill = availableSkills.value.find(s => s.id === skillId)
    if (!skill) continue
    for (const toolId of skill.requires_tools || []) {
      const names = map.get(toolId) || []
      names.push(skill.name)
      map.set(toolId, names)
    }
  }
  return map
})

function recapSources(name: string): string[] | undefined {
  return skillDerivedRecap.value.get(name)
}

function toolSources(toolId: string): string[] | undefined {
  return skillDerivedTools.value.get(toolId)
}

// 聊天工具栏额外按钮 + 上传类型限定（选项来自前端 toolbar-buttons 注册表）
const toolbarButtonOptions = listToolbarButtonMeta()
const chatToolbar = ref<string[]>([])
const uploadAccept = ref('')

// Model 覆盖输入校验：只允许 ASCII 可见字符（\x21-\x7E），过滤全角/Unicode 特殊符号
// 背景：曾发生把 U+2011（非断行连字符）当成普通连字符填入模型名导致调用失败
const ASCII_VISIBLE_RE = /[^\x21-\x7E]/g
const ASCII_VISIBLE_TEST_RE = /[^\x21-\x7E]/
const modelCodeErrors = ref<Record<string, string>>({})

const modelCodeErrorText = computed(() => {
  const parts = Object.entries(modelCodeErrors.value)
    .filter(([, msg]) => msg)
    .map(([k, msg]) => `${k}: ${msg}`)
  return parts.length > 0 ? parts.join('；') : ''
})

function sanitizeModelCode(provider: string, e: Event) {
  const input = e.target as HTMLInputElement
  const raw = input.value
  const cleaned = raw.replace(ASCII_VISIBLE_RE, '')
  if (cleaned !== raw) {
    const removed = [...new Set(raw.replace(/[\x21-\x7E]/g, ''))]
    modelCodeErrors.value[provider] = t('saasMisc.agentDef.illegalChars', { chars: removed.join(' ') })
  } else {
    delete modelCodeErrors.value[provider]
  }
  // 触发 modelCodeErrors 响应式更新（delete 不触发）
  modelCodeErrors.value = { ...modelCodeErrors.value }
  if (cleaned !== raw) {
    input.value = cleaned
    form.value.llm_model_codes[provider] = cleaned
  }
}

function validateModelCodes(): boolean {
  const rawCodes = form.value.llm_model_codes || {}
  for (const [k, v] of Object.entries(rawCodes)) {
    if (typeof v === 'string' && v && ASCII_VISIBLE_TEST_RE.test(v)) {
      showToast(t('saasMisc.agentDef.toast.modelNonAscii', { provider: k }), 'error')
      return false
    }
  }
  return true
}

// 从内置数字员工复制创建模式（入口：内置数字员工页「自定义」按钮）
const pendingCreate = ref<{ source_agent_id: string; source_name: string } | null>(null)
const canSaveDefinition = computed(() => !loadingDefinition.value && (
  !!pendingCreate.value || (!!selectedAgentId.value && form.value.agent_id === selectedAgentId.value)
))

function applyBuiltinPrefill(payload: Record<string, any>) {
  pendingCreate.value = {
    source_agent_id: payload.agent_id,
    source_name: payload.name || payload.agent_id,
  }
  populateForm({
    ...payload,
    agent_id: payload.suggested_agent_id || `${payload.agent_id}_custom`,
    status: 'active',
  } as AgentDefinition)
  promptContent.value = payload.system_prompt || ''
  // reply_style 容错：内置风格的 style_id 可能不在 DB 风格列表中，兜底补一个选项避免下拉框显示空白
  const styleId = payload.reply_style
  if (styleId && !replyStyles.value.some(s => s.id === styleId)) {
    replyStyles.value.push({ id: styleId, name: styleId, description: t('saasMisc.agentDef.builtinStyle') })
  }
}

function cancelPendingCreate() {
  pendingCreate.value = null
  form.value = {}
  selectedAgentId.value = null
  selectedAgent.value = null
}

// Sections state — dynamic from template parsing
const sectionKeys = ref<string[]>([])
const sections = ref<Record<string, string>>({})
// 记录分段变量从后端加载时的初始值，用于检测未保存修改
const sectionsInitial = ref<Record<string, string>>({})
const optimizingKey = ref<string | null>(null)

// 是否存在未保存的分段内容
const hasUnsavedSections = computed(() => {
  for (const key of sectionKeys.value) {
    const cur = sections.value[key] ?? ''
    const init = sectionsInitial.value[key] ?? ''
    if (cur !== init) return true
  }
  return false
})

// Prompt version state
const promptContent = ref('')
const promptSaving = ref(false)
const versions = ref<PromptVersion[]>([])
const versionsLoading = ref(false)

// 回退上一版：弹框预览 versions[1] 全文，确认后调 rollback 接口
const showRollbackDialog = ref(false)
const rollbackLoading = ref(false)
const previousVersion = computed(() => versions.value.length >= 2 ? versions.value[1] : null)
const currentVersionNum = computed(() => selectedAgent.value?.latest_version || versions.value[0]?.version || null)

// Create dialog
const createDialogVisible = ref(false)
const creating = ref(false)
const createForm = ref({ agent_id: '', name: '', description: '', system_prompt: '' })

// Diff dialog
const showDiffDialog = ref(false)
const showVersionHistoryDialog = ref(false)
const diffFrom = ref(1)
const diffTo = ref(2)
const diffData = ref<DiffResult | null>(null)
const diffLoading = ref(false)

// ============== Computed ==============
const filteredList = computed(() => {
  if (!searchQuery.value) return agents.value
  const q = searchQuery.value.toLowerCase()
  return agents.value.filter(a =>
    a.name.toLowerCase().includes(q) ||
    a.agent_id.toLowerCase().includes(q)
  )
})

// ============== Toast ==============
function showToast(message: string, type = 'success') {
  const id = ++toastId
  toasts.value.push({ id, message, type })
  setTimeout(() => { toasts.value = toasts.value.filter(t => t.id !== id) }, 2500)
}

// ============== Metadata Loading ==============
async function loadMetadata() {
  try {
    const [tRes, sRes, rRes, recapRes] = await Promise.all([
      listToolsMeta(),
      listSkillsMeta(),
      listReplyStylesMeta(),
      listRecapTasksMeta(),
    ])
    if (tRes.success) availableTools.value = tRes.data
    if (sRes.success) availableSkills.value = sRes.data
    if (rRes.success) replyStyles.value = rRes.data
    if (recapRes.success) {
      recapTaskOptions.value = recapRes.data.tasks
      recapWhenOptions.value = recapRes.data.when_options
    }
  } catch (e) { console.error('加载元数据失败', e) }
}

// ============== Parse section keys from template ==============
// Phase 4.0 起：DB 分段变量使用 {{var}} 双花括号，与系统模板的 {var} 分离
function parseSectionKeys(template: string): string[] {
  const regex = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}/g
  const keys: string[] = []
  let match: RegExpExecArray | null
  while ((match = regex.exec(template)) !== null) {
    if (!keys.includes(match[1])) {
      keys.push(match[1])
    }
  }
  return keys
}

// Watch prompt content changes to update section keys
watch(promptContent, (val) => {
  sectionKeys.value = parseSectionKeys(val)
  // Ensure sections has entries for all keys
  for (const key of sectionKeys.value) {
    if (!(key in sections.value)) {
      sections.value[key] = ''
    }
  }
})

// ============== Data Loading ==============
async function loadList() {
  try {
    const res = await listDefinitions({ page: 1, page_size: 100 })
    if (res.success) agents.value = res.data.items
  } catch (e) { console.error('加载列表失败', e) }
}

async function selectAgent(item: AgentDefinition) {
  const agentId = item.agent_id
  const request = ++definitionRequest
  selectedAgentId.value = agentId
  loadingDefinition.value = true
  try {
    const res = await getDefinition(agentId)
    if (request !== definitionRequest || selectedAgentId.value !== agentId) return
    if (res.success && res.data.agent_id === agentId) {
      selectedAgent.value = res.data
      populateForm(res.data)
      await loadVersions()
      await loadLatestPromptContent()
      await loadSections()
    }
  } catch (e) { console.error('加载详情失败', e) }
  finally {
    if (request === definitionRequest) loadingDefinition.value = false
  }
}

function populateForm(data: AgentDefinition) {
  form.value = {
    agent_id: data.agent_id,
    name: data.name,
    name_en: data.name_i18n?.en || '',
    description: data.description || '',
    description_en: data.description_i18n?.en || '',
    tools: { ...data.tools },
    skills: { ...data.skills },
    reply_style: data.reply_style || null,
    status: data.status || 'active',
    identity_mode: data.identity_mode || null,
    llm_provider: data.llm_provider || null,
    enable_thinking: data.enable_thinking ?? null,
    llm_model_codes: {
      deepseek: data.llm_model_codes?.deepseek || '',
      qwen: data.llm_model_codes?.qwen || '',
      zhipu: data.llm_model_codes?.zhipu || '',
    },
  }
  toolsInherit.value = Boolean(data.tools?.inherit)
  allowLocalRuntimeTools.value = data.tools?.allow_local_runtime_tools === true
  toolListKey.value = data.tools?.allowed?.length ? 'allowed' : 'additional'
  additionalTools.value = [...(data.tools?.[toolListKey.value] || [])]
  // title_i18n 统一补空对象，保证模板 v-model 双向绑定可写
  businessPages.value = (data.business_pages || []).map((p: any) => ({ ...p, title_i18n: p.title_i18n || {} }))
  recapTasks.value = (data.recap?.tasks || []).map(t => ({
    name: t.name || '',
    when: t.when || 'every_round',
    enabled: t.enabled !== false,
  }))
  chatToolbar.value = [...(data.chat_toolbar || [])]
  uploadAccept.value = data.upload_accept || ''
}

function addRecapTask() {
  const defaultName = recapTaskOptions.value[0]?.name || ''
  const defaultWhen = recapWhenOptions.value[0] || 'every_round'
  recapTasks.value.push({ name: defaultName, when: defaultWhen, enabled: true })
}

function toggleToolbarButton(id: string) {
  const arr = chatToolbar.value
  const i = arr.indexOf(id)
  if (i >= 0) arr.splice(i, 1)
  else arr.push(id)
}

async function loadSections() {
  if (!selectedAgentId.value) return
  try {
    const res = await getSections(selectedAgentId.value)
    if (res.success) {
      // 重置初始值快照
      const initial: Record<string, string> = {}
      // Populate sections from API data
      for (const s of res.data) {
        const content = s.content || ''
        sections.value[s.section_key] = content
        initial[s.section_key] = content
      }
      sectionsInitial.value = initial
    }
  } catch (e) { console.error('加载分段失败', e) }
}

async function loadVersions() {
  if (!selectedAgentId.value) return
  versionsLoading.value = true
  try {
    const vRes = await listVersions(selectedAgentId.value, 1, 50)
    if (vRes.success) versions.value = vRes.data.items
    if (versions.value.length >= 2) {
      diffFrom.value = versions.value[1].version
      diffTo.value = versions.value[0].version
    }
  } catch (e) { console.error('加载版本失败', e) }
  finally { versionsLoading.value = false }
}

async function loadLatestPromptContent() {
  const latest = selectedAgent.value?.latest_version
  if (!latest) {
    if (versions.value.length > 0) {
      await loadVersionContent(versions.value[0])
    } else {
      promptContent.value = ''
    }
    return
  }
  try {
    const res = await getVersion(selectedAgentId.value!, latest)
    if (res.success) promptContent.value = res.data.content
  } catch (e) { console.error('加载 prompt 内容失败', e) }
}

async function loadVersionContent(v: PromptVersion) {
  promptContent.value = v.content
}

function formatTime(ts: string): string {
  if (!ts) return ''
  const d = new Date(ts)
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

// ============== Auto-resize Textarea ==============
// MyTextarea 内部已自动撑高；这里只保留对外部调用 resize() 的入口，
// 旧 watch 链路改为遍历保存的 ref map 触发各 MyTextarea 的 resize。
const sectionRefs = ref<Record<string, InstanceType<typeof MyTextarea> | null>>({})

function bindSectionRef(key: string, el: any) {
  if (el) {
    sectionRefs.value[key] = el as InstanceType<typeof MyTextarea>
  } else {
    delete sectionRefs.value[key]
  }
}

function autoResizeAll() {
  nextTick(() => {
    Object.values(sectionRefs.value).forEach((comp) => {
      comp?.resize?.()
    })
  })
}

watch(sections, () => autoResizeAll(), { deep: true })
watch(sectionKeys, () => autoResizeAll())

// ============== Tool/Skill Toggles ==============
function toggleTool(toolId: string) {
  if (toolSources(toolId)) return
  const idx = additionalTools.value.indexOf(toolId)
  if (idx >= 0) {
    additionalTools.value.splice(idx, 1)
  } else {
    additionalTools.value.push(toolId)
  }
}

function toggleSkill(skillId: string) {
  if (!form.value.skills) form.value.skills = { allowed: [] }
  if (!form.value.skills.allowed) form.value.skills.allowed = []
  const arr: string[] = form.value.skills.allowed
  const idx = arr.indexOf(skillId)
  if (idx >= 0) {
    arr.splice(idx, 1)
    removeSkillRecapRequirements(skillId)
  } else {
    arr.push(skillId)
    applySkillRequirements(skillId)
  }
}

// 勾选技能时，按技能声明的依赖（requires_tools / requires_recap）自动补全工具与 recap 任务。
// 取消勾选时：recap 任务自动回删（removeSkillRecapRequirements），工具不回删，避免误删共享配置。
function applySkillRequirements(skillId: string) {
  const skill = availableSkills.value.find(s => s.id === skillId)
  if (!skill) return
  for (const toolId of skill.requires_tools || []) {
    if (!additionalTools.value.includes(toolId)) {
      additionalTools.value.push(toolId)
    }
  }
  for (const req of skill.requires_recap || []) {
    if (!recapTasks.value.some(t => t.name === req.name)) {
      recapTasks.value.push({ name: req.name, when: req.when || 'every_round', enabled: true })
    }
  }
}

// 取消勾选技能时，回删该技能带入且不再被其他已勾选技能覆盖的 recap 任务，并 toast 告知
function removeSkillRecapRequirements(skillId: string) {
  const skill = availableSkills.value.find(s => s.id === skillId)
  if (!skill) return
  const stillRequired = new Set<string>()
  for (const id of form.value.skills?.allowed || []) {
    const s = availableSkills.value.find(x => x.id === id)
    for (const req of s?.requires_recap || []) stillRequired.add(req.name)
  }
  const removed: string[] = []
  for (const req of skill.requires_recap || []) {
    if (stillRequired.has(req.name)) continue
    const idx = recapTasks.value.findIndex(t => t.name === req.name)
    if (idx >= 0) {
      recapTasks.value.splice(idx, 1)
      removed.push(req.name)
    }
  }
  if (removed.length > 0) {
    showToast(t('saasMisc.agentDef.toast.recapAutoRemoved', { skill: skill.name, items: removed.join('、') }))
  }
}

// ============== Business Pages ==============
function onPagesSelected(pages: Array<{ id: string; title: string; icon: string; route: string }>) {
  // 新选页面补空 title_i18n（page_metadata 目录暂无译名，管理员按需填写英文）
  businessPages.value = pages.map(p => ({ ...p, title_i18n: {} as Record<string, string> }))
}

// ============== Definition CRUD ==============
function openCreateDialog() {
  createForm.value = { agent_id: '', name: '', description: '', system_prompt: '' }
  createDialogVisible.value = true
}

async function doCreate() {
  if (creating.value) return
  const f = createForm.value
  if (!f.agent_id || !f.name || !f.system_prompt) {
    showToast(t('saasMisc.agentDef.toast.fillRequired'), 'error')
    return
  }
  creating.value = true
  try {
    const res = await createDefinition(f)
    if (res.success) {
      showToast(t('saasMisc.agentDef.toast.createSuccess'))
      createDialogVisible.value = false
      await loadList()
      const created = agents.value.find(a => a.agent_id === f.agent_id)
      if (created) await selectAgent(created)
    } else {
      showToast(t('saasMisc.agentDef.toast.createFailed'), 'error')
    }
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.createFailed'), 'error')
  } finally { creating.value = false }
}

async function saveDefinition() {
  if (saving.value) return
  if (!canSaveDefinition.value || !validateModelCodes()) return
  saving.value = true
  try {
    // 组装 llm_model_codes：过滤空值，若全空则传 null
    const rawCodes = form.value.llm_model_codes || {}
    const model_codes: Record<string, string> = {}
    for (const [k, v] of Object.entries(rawCodes)) {
      if (typeof v === 'string' && v.trim()) model_codes[k] = v.trim()
    }
    const tools = { ...form.value.tools, allow_local_runtime_tools: allowLocalRuntimeTools.value }
    if (toolsInherit.value !== Boolean(tools.inherit)) tools.inherit = toolsInherit.value
    const originalList = tools[toolListKey.value] || []
    if (originalList.length !== additionalTools.value.length ||
        additionalTools.value.some((tool, index) => tool !== originalList[index])) {
      tools[toolListKey.value] = [...additionalTools.value]
      // 清空起效的 allowed 时，避免回退到原先未生效的 additional。
      if (toolListKey.value === 'allowed' && !additionalTools.value.length && tools.additional?.length) {
        tools.additional = []
      }
    }
    const data: Record<string, any> = {
      name: form.value.name,
      description: form.value.description || null,
      tools,
      skills: form.value.skills,
      reply_style: form.value.reply_style || null,
      // 身份模式：null = 清除（恢复按技能声明自动推导）
      identity_mode: form.value.identity_mode ?? null,
      // 名称/简介译名：有英文值写 {en}，空 = 清除（后端 exclude_unset 语义，null 可清空）
      name_i18n: (form.value.name_en || '').trim() ? { en: form.value.name_en.trim() } : null,
      description_i18n: (form.value.description_en || '').trim() ? { en: form.value.description_en.trim() } : null,
      business_pages: businessPages.value.length > 0 ? businessPages.value : null,
      // 全部删除时传 {tasks: []} 而非 null：后端 update 过滤 None 值，传 null 无法清空配置
      recap: recapTasks.value.length > 0 ? { tasks: recapTasks.value } : { tasks: [] },
      chat_toolbar: [...chatToolbar.value],
      upload_accept: uploadAccept.value.trim(),
      llm_provider: form.value.llm_provider || null,
      enable_thinking: form.value.enable_thinking ?? null,
      llm_model_codes: Object.keys(model_codes).length > 0 ? model_codes : null,
      status: form.value.status,
    }

    // 从内置数字员工复制创建：走 createDefinition 全量落库（status 为 DB 默认 active，create 接口无此字段）
    if (pendingCreate.value) {
      const agentId = (form.value.agent_id || '').trim()
      if (!agentId || !form.value.name || !promptContent.value.trim()) {
        showToast(t('saasMisc.agentDef.toast.fillPromptRequired'), 'error')
        return
      }
      const { status: _ignoredStatus, ...createData } = data
      const res = await createDefinition({
        agent_id: agentId,
        name: form.value.name,
        description: form.value.description || undefined,
        system_prompt: promptContent.value,
        ...createData,
      })
      if (res.success) {
        showToast(t('saasMisc.agentDef.toast.copyCreated'))
        const autoDone = (res as any).auto_completed as string[] | undefined
        if (autoDone && autoDone.length > 0) {
          showToast(t('saasMisc.agentDef.toast.autoCompleted', { items: autoDone.join('、') }), 'info')
        }
        pendingCreate.value = null
        await loadList()
        const created = agents.value.find(a => a.agent_id === agentId)
        if (created) await selectAgent(created)
      } else {
        showToast(res.error || t('saasMisc.agentDef.toast.createFailed'), 'error')
      }
      return
    }

    if (!selectedAgentId.value) return
    const editingForm = form.value
    const res = await updateDefinition(selectedAgentId.value, data)
    if (res.success) {
      if (form.value === editingForm) editingForm.tools = tools
      showToast(t('saasMisc.agentDef.toast.defSaved'))
      const autoDone = (res as any).auto_completed as string[] | undefined
      if (autoDone && autoDone.length > 0) {
        showToast(t('saasMisc.agentDef.toast.autoCompleted', { items: autoDone.join('、') }), 'info')
      }
      await loadList()
    } else {
      showToast(t('saasMisc.agentDef.toast.saveFailed'), 'error')
    }
  } catch (e: any) {
    showToast(e.message || (pendingCreate.value ? t('saasMisc.agentDef.toast.createFailed') : t('saasMisc.agentDef.toast.saveFailed')), 'error')
  } finally { saving.value = false }
}

// 防重复提交：删除为不可恢复的变更操作，进行中禁止重复触发
const deletingAgent = ref(false)

function confirmDelete() {
  if (deletingAgent.value) return
  if (!selectedAgentId.value) return
  if (!confirm(t('saasMisc.agentDef.toast.deleteConfirm', { name: form.value.name }))) return
  doDelete()
}

async function doDelete() {
  if (!selectedAgentId.value || deletingAgent.value) return
  deletingAgent.value = true
  try {
    const res = await deleteDefinition(selectedAgentId.value)
    if (res.success) {
      showToast(t('saasMisc.agentDef.toast.deleted'))
      selectedAgent.value = null
      selectedAgentId.value = null
      await loadList()
    } else {
      showToast(t('saasMisc.agentDef.toast.deleteFailed'), 'error')
    }
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.deleteFailed'), 'error')
  } finally {
    deletingAgent.value = false
  }
}

// ============== Prompt Management ==============
function onPromptInput() {
  // Template content changed — section keys auto-update via watch
}

async function commitPromptVersion() {
  if (!selectedAgentId.value) return
  if (promptSaving.value) return
  // 确认与变更说明都放在第一个写请求之前：任一弹窗取消时不产生任何保存
  //（分段若先落库，取消也会影响运行时提示词装配）
  if (!confirm(t('saasMisc.customize.confirmSave'))) return
  const msg = prompt(t('saasMisc.agentDef.toast.commitMessagePrompt'))
  if (msg === null) return
  // 用户已确认保存，此时再保存分段变量，避免未保存的内容被覆盖
  if (hasUnsavedSections.value) {
    const ok = await flushUnsavedSections()
    if (!ok) return
  }
  promptSaving.value = true
  try {
    const res = await updateSystemPrompt(selectedAgentId.value, {
      content: promptContent.value,
      commit_message: msg || undefined,
    })
    if (res.success) {
      showToast(t('saasMisc.agentDef.toast.promptEffective'))
      await loadList()
      await selectAgent(agents.value.find(a => a.agent_id === selectedAgentId.value)!)
    } else {
      showToast(t('saasMisc.agentDef.toast.saveFailed'), 'error')
    }
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.saveFailed'), 'error')
  } finally { promptSaving.value = false }
}

// ============== 回退上一版 ==============
function openRollbackDialog() {
  if (!previousVersion.value) return
  showRollbackDialog.value = true
}

async function confirmRollback() {
  if (!selectedAgentId.value || !previousVersion.value || rollbackLoading.value) return
  rollbackLoading.value = true
  try {
    const res = await rollbackSystemPrompt(selectedAgentId.value)
    if (res.success) {
      showToast(t('saasMisc.agentDef.toast.rollbackDone'))
      showRollbackDialog.value = false
      await loadList()
      await selectAgent(agents.value.find(a => a.agent_id === selectedAgentId.value)!)
    } else {
      showToast(t('saasMisc.agentDef.toast.rollbackFailed'), 'error')
    }
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.rollbackFailed'), 'error')
  } finally { rollbackLoading.value = false }
}

// ============== Sections Management ==============
async function saveAllSections() {
  if (!selectedAgentId.value || promptSaving.value) return
  promptSaving.value = true
  try {
    for (const key of sectionKeys.value) {
      const content = sections.value[key] ?? ''
      await saveSection(selectedAgentId.value, key, content)
      // 保存后更新初始快照，避免下次误判为未保存
      sectionsInitial.value[key] = content
    }
    showToast(t('saasMisc.agentDef.toast.sectionsSaved'))
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.saveFailed'), 'error')
  } finally { promptSaving.value = false }
}

async function flushUnsavedSections(): Promise<boolean> {
  if (!selectedAgentId.value) return true
  const dirtyKeys: string[] = []
  for (const key of sectionKeys.value) {
    const cur = sections.value[key] ?? ''
    const init = sectionsInitial.value[key] ?? ''
    if (cur !== init) dirtyKeys.push(key)
  }
  if (dirtyKeys.length === 0) return true
  promptSaving.value = true
  try {
    for (const key of dirtyKeys) {
      const content = sections.value[key] ?? ''
      await saveSection(selectedAgentId.value, key, content)
      sectionsInitial.value[key] = content
    }
    showToast(t('saasMisc.agentDef.toast.sectionsAutoSaved', { n: dirtyKeys.length }))
    return true
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.sectionsSaveFailed'), 'error')
    return false
  } finally {
    promptSaving.value = false
  }
}

async function optimizeSection(key: string) {
  if (!selectedAgentId.value || optimizingKey.value) return
  const content = sections.value[key]?.trim()
  if (!content) {
    showToast(t('saasMisc.agentDef.toast.sectionEmpty'), 'error')
    return
  }
  optimizingKey.value = key
  try {
    const res = await apiOptimizeSection(selectedAgentId.value, key, {
      content,
      agent_name: selectedAgent.value?.name,
      agent_description: selectedAgent.value?.description || undefined,
    })
    if (res.success) {
      sections.value[key] = res.data.content
      showToast(t('saasMisc.agentDef.toast.aiOptimizeDone'), 'info')
    }
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.aiOptimizeFailed'), 'error')
  } finally { optimizingKey.value = null }
}

// ============== Version History ==============
async function loadDiff() {
  if (!selectedAgentId.value) return
  diffLoading.value = true
  diffData.value = null
  try {
    const res = await diffVersions(selectedAgentId.value, diffFrom.value, diffTo.value)
    if (res.success) diffData.value = res.data
  } catch (e) { console.error('对比失败', e) }
  finally { diffLoading.value = false }
}

// ============== 配置导出/导入 ==============
const exporting = ref(false)
const importing = ref(false)
const importFileInput = ref<HTMLInputElement | null>(null)
const conflictDialog = ref(false)
const conflictInfo = ref<ImportConflict | null>(null)
const conflictMode = ref<'overwrite' | 'rename'>('overwrite')
const renameId = ref('')
const renameName = ref('')
let pendingImportPayload: ImportPayload | null = null

async function handleExport() {
  if (!selectedAgentId.value) return
  exporting.value = true
  try {
    const res = await exportDefinition(selectedAgentId.value)
    if (!res.success || !res.data) {
      showToast(t('saasMisc.agentDef.toast.exportFailed'), 'error')
      return
    }
    const envelope: AgentExportEnvelope = res.data
    const blob = new Blob([JSON.stringify(envelope, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `agent_${selectedAgentId.value}_config.json`
    a.click()
    URL.revokeObjectURL(url)
    showToast(t('saasMisc.agentDef.toast.exportDone'), 'info')
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.exportFailed'), 'error')
  } finally { exporting.value = false }
}

function triggerImportFile() {
  importFileInput.value?.click()
}

async function onImportFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  let envelope: AgentExportEnvelope
  try {
    envelope = JSON.parse(await file.text())
  } catch {
    showToast(t('saasMisc.agentDef.toast.invalidJson'), 'error')
    return
  }
  if (envelope.format !== 'agent_definition_export' || !envelope.definition) {
    showToast(t('saasMisc.agentDef.toast.invalidFormat'), 'error')
    return
  }
  if (envelope.env_var_placeholders?.length) {
    const names = envelope.env_var_placeholders.map(v => v.name).join('、')
    showToast(t('saasMisc.agentDef.toast.envPlaceholders', { n: envelope.env_var_placeholders.length, names }), 'info')
  }
  pendingImportPayload = {
    format: envelope.format,
    version: envelope.version,
    definition: envelope.definition,
  }
  await doImport(pendingImportPayload)
}

async function doImport(payload: ImportPayload) {
  if (importing.value) return
  importing.value = true
  try {
    const res = await importDefinition(payload)
    if (res.status === 409 && res.body.conflict) {
      conflictInfo.value = res.body.conflict
      conflictMode.value = res.body.conflict.type === 'builtin' ? 'rename' : 'overwrite'
      renameId.value = `${res.body.conflict.agent_id}_import`
      renameName.value = payload.definition.name || res.body.conflict.agent_id
      conflictDialog.value = true
      return
    }
    if (!res.ok || !res.body.success) {
      showToast(res.body.error || t('saasMisc.agentDef.toast.importFailed'), 'error')
      return
    }
    for (const w of res.body.warnings || []) showToast(w, 'info')
    if (res.body.auto_completed?.length) {
      showToast(t('saasMisc.agentDef.toast.autoCompleted', { items: res.body.auto_completed.join('、') }), 'info')
    }
    showToast(res.body.data?.mode === 'overwrite' ? t('saasMisc.agentDef.toast.overwritten') : t('saasMisc.agentDef.toast.importSuccess'))
    conflictDialog.value = false
    pendingImportPayload = null
    await loadList()
    const created = agents.value.find(a => a.agent_id === res.body.data?.agent_id)
    if (created) await selectAgent(created)
  } catch (e: any) {
    showToast(e.message || t('saasMisc.agentDef.toast.importFailed'), 'error')
  } finally { importing.value = false }
}

async function confirmConflictImport() {
  if (!pendingImportPayload) return
  if (conflictMode.value === 'rename') {
    if (!renameId.value.trim()) {
      showToast(t('saasMisc.agentDef.toast.fillNewAgentId'), 'error')
      return
    }
    await doImport({
      ...pendingImportPayload,
      conflict_strategy: 'rename',
      new_agent_id: renameId.value.trim(),
      new_name: renameName.value.trim() || undefined,
    })
  } else {
    await doImport({ ...pendingImportPayload, conflict_strategy: 'overwrite' })
  }
}

// ============== Init ==============
const route = useRoute()
const router = useRouter()

onMounted(async () => {
  loadList()
  await loadMetadata()
  // 内置数字员工页「自定义」跳转过来：消费 sessionStorage 预填数据
  const fromBuiltin = route.query.from_builtin as string | undefined
  if (fromBuiltin) {
    const key = `builtin_prefill_${fromBuiltin}`
    const raw = sessionStorage.getItem(key)
    sessionStorage.removeItem(key)
    router.replace({ path: '/portal/agent-definitions' })
    if (raw) {
      try {
        applyBuiltinPrefill(JSON.parse(raw))
      } catch (e) {
        console.error('解析内置数字员工预填数据失败', e)
        showToast(t('saasMisc.agentDef.toast.prefillFailed'), 'error')
      }
    }
  }
})
</script>
