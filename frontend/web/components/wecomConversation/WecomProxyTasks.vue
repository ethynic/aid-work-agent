<template>
  <div :class="embedded ? 'h-full' : 'h-screen'" class="flex flex-col bg-canvas">
    <AppHeader :title="detailId ? '' : $t('wecom.proxy.title')" :is-logged-in="effectiveIsLoggedIn" :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar" @logout="tenantLogout">
      <template #menu-items="{ closeMenu }">
        <button class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="goCenter(); closeMenu()">{{ $t('wecom.common.conversations') }}</button>
        <button class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="reload(); closeMenu()">{{ $t('wecom.common.refresh') }}</button>
      </template>
    </AppHeader>

    <main class="flex-1 overflow-y-auto p-4 md:p-6">
      <div class="max-w-6xl mx-auto space-y-4">
        <div v-if="!detailId">
          <p class="text-xs text-muted mb-1">{{ $t('wecom.proxy.breadcrumb') }}</p>
          <h1 class="text-xl font-semibold text-default m-0">{{ $t('wecom.proxy.title') }}</h1>
        </div>

        <!-- ==================== 列表视图 ==================== -->
        <div v-if="!detailId" class="bg-surface border border-default rounded-xl overflow-hidden">
          <div class="px-4 py-3 border-b border-default flex items-center gap-3 flex-wrap">
            <label class="text-xs text-muted flex items-center gap-2 cursor-pointer">
              <input type="checkbox" :checked="includeDeleted" data-testid="include-deleted" @change="toggleIncludeDeleted" />
              {{ $t('wecom.proxy.showDeleted') }}
            </label>
            <div class="flex-1" />
            <BaseButton intent="primary" data-testid="create-proxy" @click="openCreate">＋ {{ $t('wecom.proxy.create') }}</BaseButton>
          </div>

          <p v-if="listError" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ listError }}</p>
          <p v-if="actionError" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ actionError }}</p>

          <div class="table-scroll-wrapper">
            <BaseTable :columns="taskColumns" :data="tasks" row-key="id" table-fixed>
              <template #status="{ row }">
                <template v-if="showsRecoverySummary(row as WecomProxyTask)">
                  <BaseBadge intent="warning">{{ $t('wecom.proxy.recovery.taskWaiting') }}</BaseBadge>
                  <span class="mt-1 block text-xs text-muted [overflow-wrap:anywhere]" data-testid="task-recovery-reason">
                    {{ recoveryReason(row.monitor_retry) }}
                  </span>
                </template>
                <BaseBadge v-else :intent="statusBadge(row as WecomProxyTask).intent">{{ statusBadge(row as WecomProxyTask).label }}</BaseBadge>
              </template>
              <template #title="{ row }">
                <span class="block truncate text-sm font-medium text-default">{{ row.title }}</span>
                <span v-if="row.stop_requested && row.status === 'running'" class="block text-xs text-warning-700">{{ $t('wecom.proxy.stoppingHint') }}</span>
              </template>
              <template #agent_name="{ row }">
                <span class="block truncate">{{ agentName(row.agent_id) }}</span>
              </template>
              <template #owner_name="{ row }">
                <span class="block truncate" :title="ownerText(row as WecomProxyTask, admin, t)">{{ ownerText(row as WecomProxyTask, admin, t) }}</span>
              </template>
              <template #last_checked_at="{ row }">
                <span v-if="row.last_checked_at" class="whitespace-nowrap">{{ formatTime(row.last_checked_at) }}</span>
                <span v-else class="text-xs text-muted">—</span>
              </template>
              <template #credit_cost="{ row }">{{ formatCredit(row.credit_cost) }}</template>
              <template #actions="{ row }">
                <div class="flex items-center justify-center gap-1 whitespace-nowrap">
                  <BaseButton size="sm" intent="ghost" :data-testid="`detail-${row.id}`" @click="openDetail(row.id)">{{ $t('wecom.proxy.detail') }}</BaseButton>
                  <BaseButton v-if="canOperate(row as WecomProxyTask) && row.status === 'stopped'" size="sm" intent="ghost"
                    :disabled="actionPending(row.id)" @click="startTask(row as WecomProxyTask)">
                    {{ actionPending(row.id) && startingId === row.id ? $t('wecom.proxy.starting') : $t('wecom.proxy.start') }}</BaseButton>
                  <BaseButton v-if="canOperate(row as WecomProxyTask) && row.status === 'running'" size="sm" intent="ghost" :disabled="actionPending(row.id)" @click="askStop(row as WecomProxyTask)">{{ $t('wecom.proxy.stop') }}</BaseButton>
                  <BaseButton v-if="canOperate(row as WecomProxyTask) && row.status !== 'deleted'" size="sm" intent="ghost" :disabled="row.status === 'running' || actionPending(row.id)"
                    :title="row.status === 'running' ? $t('wecom.proxy.runningNoEdit') : ''"
                    @click="openEdit(row as WecomProxyTask)">{{ $t('common.button.edit') }}</BaseButton>
                  <BaseButton v-if="canOperate(row as WecomProxyTask) && row.status === 'stopped'" size="sm" intent="danger-ghost"
                    :disabled="actionPending(row.id)" @click="askDelete(row as WecomProxyTask)">{{ $t('common.button.delete') }}</BaseButton>
                </div>
              </template>
              <template #empty>
                <span v-if="loading">{{ $t('wecom.proxy.loadingTasks') }}</span>
                <span v-else-if="listError">{{ $t('wecom.proxy.loadFailed') }}</span>
                <span v-else>{{ $t('wecom.proxy.emptyTasks') }}</span>
              </template>
            </BaseTable>
          </div>
          <div v-if="hasMoreTasks" class="px-4 py-3 border-t border-default text-center">
            <BaseButton intent="secondary" size="sm" :disabled="loading" data-testid="load-more-tasks" @click="loadMoreTasks">
              {{ loading ? $t('common.state.loading') : $t('wecom.proxy.loadMoreTasks') }}
            </BaseButton>
          </div>
        </div>

        <!-- ==================== 详情视图 ==================== -->
        <div v-else class="bg-surface border border-default rounded-xl overflow-hidden">
          <div class="px-4 py-3 border-b border-default flex items-center gap-2 [&_button]:px-2 sm:[&_button]:px-3">
            <BaseButton class="shrink-0" intent="ghost" :aria-label="$t('wecom.proxy.backList')" :title="$t('wecom.proxy.backList')" data-testid="back-list" @click="closeDetail">
              <svg class="h-4 w-4" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 19-7-7 7-7M5 12h14" /></svg>
            </BaseButton>
            <div v-if="detailTask" class="flex-1 min-w-0">
              <div class="flex items-center gap-2">
                <h1 class="text-base font-semibold text-default m-0 truncate" :title="detailTask.title" data-testid="detail-title">{{ detailTask.title }}</h1>
                <BaseBadge class="shrink-0 whitespace-nowrap" :intent="statusBadge(detailTask).intent">{{ statusBadge(detailTask).label }}</BaseBadge>
              </div>
              <p v-if="detailTask.stop_requested && detailTask.status === 'running'" class="text-xs text-warning-700 m-0">{{ $t('wecom.proxy.stoppingHint') }}</p>
            </div>
            <div v-else class="flex-1" />
            <div class="flex shrink-0 items-center gap-1 ml-auto">
              <BaseButton intent="ghost" :aria-label="$t('wecom.common.refresh')" :title="$t('wecom.common.refresh')" :disabled="detailLoading" @click="loadDetail">
                <svg class="h-4 w-4" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 7v5h-5M4 17v-5h5m-4.2-3a8 8 0 0 1 13.1-3L20 8M4 16l2.1 2A8 8 0 0 0 19.2 15" /></svg>
              </BaseButton>
              <template v-if="detailTask">
                <span v-if="canOperate(detailTask) && detailTask.status === 'stopped'" class="inline-flex"
                  :title="!hasStartableTarget ? $t('wecom.proxy.noStartableTargets') : $t('wecom.proxy.start')">
                  <BaseButton intent="ghost" :aria-label="$t('wecom.proxy.start')" :disabled="actionPending(detailTask.id) || !hasStartableTarget" @click="startTask(detailTask)">
                    <svg class="h-4 w-4" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="m8 5 12 7-12 7Z" /></svg>
                  </BaseButton>
                </span>
                <BaseButton v-if="canOperate(detailTask) && detailTask.status === 'running'" intent="ghost" :aria-label="$t('wecom.proxy.stop')" :title="$t('wecom.proxy.stop')"
                  :disabled="actionPending(detailTask.id)" @click="askStop(detailTask)">
                  <svg class="h-4 w-4" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
                </BaseButton>
                <span v-if="canOperate(detailTask) && detailTask.status !== 'deleted'" class="inline-flex"
                  :title="detailTask.status === 'running' ? $t('wecom.proxy.runningNoEdit') : $t('common.button.edit')">
                  <BaseButton intent="ghost" :aria-label="$t('common.button.edit')" :disabled="detailTask.status === 'running' || actionPending(detailTask.id)" @click="openEdit(detailTask)">
                    <svg class="h-4 w-4" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m16 4 4 4M4 20l4.5-1 12-12a2.8 2.8 0 0 0-4-4l-12 12L4 20Z" /></svg>
                  </BaseButton>
                </span>
                <BaseButton v-if="canOperate(detailTask) && detailTask.status === 'stopped'" intent="danger-ghost" :aria-label="$t('common.button.delete')" :title="$t('common.button.delete')"
                  :disabled="actionPending(detailTask.id)" @click="askDelete(detailTask)">
                  <svg class="h-4 w-4" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M6 7l1 13h10l1-13M9 7V4h6v3m-5 4v5m4-5v5" /></svg>
                </BaseButton>
              </template>
            </div>
          </div>

          <p v-if="detailError" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ detailError }}</p>
          <p v-if="detailLoading && !detailTask" class="mx-4 mt-3 text-sm text-muted">{{ $t('wecom.proxy.loadingDetail') }}</p>
          <p v-if="actionError" role="alert" class="mx-4 mt-3 text-sm text-danger-700">{{ actionError }}</p>

          <template v-if="detailTask">
            <section class="px-4 py-4 border-b border-default" :aria-label="$t('wecom.proxy.taskInfo')">
              <h3 class="text-sm font-semibold text-default m-0 mb-3">{{ $t('wecom.proxy.taskInfo') }}</h3>
              <dl class="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-2 text-sm m-0">
                <div class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.id') }}</dt><dd class="m-0 text-default break-all">#{{ detailTask.id }}</dd></div>
                <div class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.agent') }}</dt><dd class="m-0 text-default [overflow-wrap:anywhere]">{{ agentName(detailTask.agent_id) }}</dd></div>
                <div class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.device') }}</dt><dd class="m-0 text-default [overflow-wrap:anywhere]">{{ detailTask.device_name || $t('wecom.proxy.noName') }}</dd></div>
                <div class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.account') }}</dt><dd class="m-0 text-default [overflow-wrap:anywhere]">{{ detailTask.wecom_account_name || $t('wecom.proxy.noName') }}</dd></div>
                <div class="md:col-span-2 flex items-start gap-2 flex-wrap">
                  <dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.accountAlert') }}</dt>
                  <dd class="m-0 text-default flex-1 min-w-0">
                    <span v-if="accountAlertRuleName" class="[overflow-wrap:anywhere]" data-testid="account-alert-info">
                      {{ accountAlertRuleName }}<template v-if="accountAlertChannels"> · {{ accountAlertChannels }}</template>
                    </span>
                    <span v-else class="text-muted" data-testid="account-alert-info">{{ $t('wecom.proxy.accountAlert.notConfigured') }}</span>
                    <span v-if="accountAlertLastText" class="block text-xs text-muted" data-testid="account-alert-last">{{ accountAlertLastText }}</span>
                    <span v-if="accountAlertError" class="block text-xs text-danger-700" data-testid="account-alert-error">{{ accountAlertError }}</span>
                  </dd>
                  <BaseButton v-if="canOperate(detailTask) && detailTask.status !== 'deleted'" size="sm" intent="secondary" class="shrink-0"
                    data-testid="configure-account-alert" @click="alertModalOpen = true">{{ $t('wecom.proxy.accountAlert.configure') }}</BaseButton>
                </div>
                <div v-if="adminSeesAll" class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.owner') }}</dt><dd class="m-0 text-default [overflow-wrap:anywhere]" data-testid="detail-owner">{{ ownerText(detailTask, admin, t) }}</dd></div>
                <div class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.createdAt') }}</dt><dd class="m-0 text-default">{{ formatTime(detailTask.created_at) }}</dd></div>
                <div class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.updatedAt') }}</dt><dd class="m-0 text-default">{{ formatTime(detailTask.updated_at) }}</dd></div>
                <div v-if="detailTask.deleted_at" class="flex gap-2"><dt class="text-muted shrink-0 w-24 m-0">{{ $t('wecom.proxy.fields.deletedAt') }}</dt><dd class="m-0 text-default">{{ formatTime(detailTask.deleted_at) }}</dd></div>
              </dl>
              <div class="mt-3">
                <p class="text-xs text-muted m-0 mb-1">{{ $t('wecom.proxy.instructionNote') }}</p>
                <p class="text-sm text-default m-0 whitespace-pre-wrap break-words rounded-lg border border-default bg-gray-50 px-3 py-2">{{ detailTask.instruction }}</p>
              </div>
              <p class="text-xs text-muted m-0 mt-3">{{ $t('wecom.proxy.fixedNote') }}</p>
            </section>

            <section class="px-4 py-4 border-b border-default" :aria-label="$t('wecom.proxy.targetsLabel')">
              <h3 class="text-sm font-semibold text-default m-0 mb-3">{{ $t('wecom.proxy.targetsTitle', { count: activeTargets.length }) }}</h3>
              <div class="table-scroll-wrapper">
                <BaseTable :columns="targetColumns" :data="detailTask.targets || []" row-key="id" table-fixed
                  class="[&_th]:px-2 [&_td]:px-2"
                  :class="hasRecoveryDetails ? '[&_th:first-child]:w-[27%] [&_th:last-child]:w-[18%] [&_td]:align-top [&_td]:py-2' : ''">
                  <template #conversation_name="{ row }">
                    <span class="text-sm text-default [overflow-wrap:anywhere]">{{ targetName(row as WecomProxyTarget) }}</span>
                  </template>
                  <template #status="{ row }">
                    <div v-if="row.monitor_retry" class="space-y-1 text-left [overflow-wrap:anywhere]">
                      <BaseBadge intent="warning">
                        {{ detailTask.status === 'running' && !detailTask.stop_requested
                          ? $t('wecom.proxy.recovery.targetWaiting') : $t('wecom.proxy.targetStatus.halted') }}
                      </BaseBadge>
                      <p class="m-0 text-sm font-medium text-default">{{ recoveryReason(row.monitor_retry) }}</p>
                      <p class="m-0 text-xs text-muted">{{ recoveryGuide(row.monitor_retry) }}</p>
                      <p v-if="detailTask.status !== 'deleted'" class="m-0 text-xs text-muted" data-testid="target-next-probe">
                        {{ recoverySchedule(detailTask, row.monitor_retry) }}
                      </p>
                      <div class="flex flex-wrap gap-1">
                        <BaseButton v-if="canOperate(detailTask) && canRecover(detailTask, row as WecomProxyTarget, 'probe')" size="sm" intent="secondary"
                          class="!h-auto min-h-8 max-w-full !whitespace-normal py-1 [overflow-wrap:anywhere]"
                          :disabled="actionPending(detailTask.id)" :data-testid="`probe-target-${row.id}`"
                          @click="recoverTarget(detailTask, row as WecomProxyTarget, 'probe')">{{ $t('wecom.proxy.recovery.probe') }}</BaseButton>
                        <BaseButton v-if="canOperate(detailTask) && canRecover(detailTask, row as WecomProxyTarget, 'rebaseline')" size="sm" intent="secondary"
                          class="!h-auto min-h-8 max-w-full !whitespace-normal py-1 [overflow-wrap:anywhere]"
                          :disabled="actionPending(detailTask.id)" :data-testid="`rebaseline-target-${row.id}`"
                          @click="recoverTarget(detailTask, row as WecomProxyTarget, 'rebaseline')">{{ $t('wecom.proxy.recovery.rebaseline') }}</BaseButton>
                      </div>
                    </div>
                    <BaseBadge v-else :intent="targetBadge(row.status).intent">{{ targetBadge(row.status).label }}</BaseBadge>
                    <div v-if="row.opening_send_status" class="mt-1 text-xs text-muted [overflow-wrap:anywhere]">
                      {{ $t('wecom.proxy.openingSend', { label: openingStatusLabel(row.opening_send_status, detailTask.status === 'running') }) }}
                      <span v-if="row.opening_send_error"> · {{ row.opening_send_error }}</span>
                      <span v-if="row.opening_send_error && row.opening_send_invocation_id" class="block">{{ $t('wecom.proxy.invocationId', { id: row.opening_send_invocation_id }) }}</span>
                    </div>
                    <span v-if="!row.monitor_retry && row.halted_reason" class="block text-xs text-warning-700 mt-1 whitespace-pre-wrap [overflow-wrap:anywhere]">{{ row.halted_reason }}</span>
                  </template>
                  <template #idle_read_count="{ row }">{{ row.idle_read_count ?? 0 }}</template>
                  <template #empty>{{ $t('wecom.proxy.emptyTargets') }}</template>
                </BaseTable>
              </div>
            </section>

            <section class="px-4 py-4" :aria-label="$t('wecom.proxy.batchesLabel')">
              <h3 class="text-sm font-semibold text-default m-0 mb-3">{{ $t('wecom.proxy.batchesTitle', { count: detailTask.batches?.length || 0 }) }}</h3>
              <p v-if="!detailTask.batches?.length" class="text-sm text-muted py-3">
                {{ $t('wecom.proxy.emptyBatches') }}
              </p>
              <article v-for="batch in detailTask.batches" :key="batch.id" class="rounded-xl border border-default mb-3 overflow-hidden" :data-testid="`batch-${batch.id}`">
                <header class="px-4 py-3 bg-gray-50 border-b border-default flex items-start justify-between gap-x-3 gap-y-2 flex-wrap">
                  <div class="min-w-0">
                    <h4 class="text-sm text-default font-medium m-0 [overflow-wrap:anywhere]">{{ targetName(batch) }} <span class="text-xs text-muted font-normal">{{ $t('wecom.proxy.batchNo', { id: batch.id }) }}</span></h4>
                    <p class="text-xs text-muted m-0 mt-1">
                      <template v-if="batch.finished_at">{{ $t('wecom.proxy.finishedAt', { time: formatTime(batch.finished_at) }) }}</template>
                      <template v-else>{{ $t('wecom.proxy.createdAt', { time: formatTime(batch.created_at) }) }}</template>
                      {{ $t('wecom.proxy.creditLine', { credit: formatCredit(batch.credit_cost) }) }}
                    </p>
                  </div>
                  <div class="flex items-center gap-2 flex-wrap">
                    <BaseBadge v-if="batch.retry_count > 0" intent="warning">{{ $t('wecom.proxy.retried', { count: batch.retry_count }) }}</BaseBadge>
                    <BaseBadge :intent="batchBadge(batch.status, detailTask.status === 'running').intent">{{ batchBadge(batch.status, detailTask.status === 'running').label }}</BaseBadge>
                  </div>
                </header>
                <div class="px-4 py-3">
                  <div v-if="batch.cli_error && batch.status !== 'reconcile_hold'" class="rounded-lg border border-warning-200 bg-warning-50 px-3 py-2 text-sm text-warning-700 mb-3 break-all">
                    <p class="m-0">{{ $t('wecom.proxy.cliError', { error: batch.cli_error }) }}</p>
                  </div>
                  <template v-if="batch.end_json">
                    <p v-if="batchNeedsReply(batch.end_json) === false && !batch.end_json.replies?.length && !sendResults(batch).length" class="text-sm text-default m-0">
                      {{ $t('wecom.proxy.noReplyNeeded') }}
                    </p>
                    <div v-for="({ reply, invocationId }, index) in batchReplies(batch)" :key="invocationId || index"
                      class="mb-3 rounded-lg border border-default overflow-hidden" data-testid="batch-reply">
                      <div class="bg-gray-50 px-3 py-2 border-b border-default">
                        <p class="text-xs text-muted m-0 mb-1">{{ $t('wecom.proxy.originalMessage') }}</p>
                        <ul v-if="reply.inbound_msg_ids?.length" class="space-y-2 m-0 p-0 list-none">
                          <li v-for="source in replySources(batch, reply)" :key="source.msg_id" class="text-sm text-default">
                            <p class="text-xs text-muted m-0 [overflow-wrap:anywhere]">{{ source.sender_name || $t('wecom.proxy.senderUnknown') }} {{ $t('wecom.proxy.msgNo', { id: source.msg_id }) }}</p>
                            <p class="m-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{{ source.text || $t('wecom.proxy.sourceTextMissing') }}</p>
                          </li>
                        </ul>
                        <p v-else class="text-sm text-muted m-0">{{ $t('wecom.proxy.noSourceMessage') }}</p>
                      </div>
                      <div class="px-3 py-2">
                        <div class="flex items-center justify-between gap-2 mb-1">
                          <p class="text-xs text-muted m-0">{{ $t('wecom.proxy.replyText') }}</p>
                          <BaseBadge v-if="invocationId" intent="success">{{ $t('wecom.proxy.openingStatus.succeeded') }}</BaseBadge>
                          <BaseButton v-if="typeof reply.text === 'string' && reply.text" size="sm" intent="ghost"
                            @click="copyBatchValue(reply.text, $t('wecom.proxy.copyFullTextLabel'))">{{ $t('wecom.proxy.copyFullText') }}</BaseButton>
                        </div>
                        <p class="text-sm text-default m-0 line-clamp-6 whitespace-pre-wrap [overflow-wrap:anywhere]">{{ reply.text || '—' }}</p>
                      </div>
                    </div>
                    <div v-if="batchUnanswered(batch).length" class="rounded-lg border border-warning-200 bg-warning-50 px-3 py-2 text-sm text-warning-700">
                      <p class="m-0 mb-1 font-medium">{{ $t('wecom.proxy.unansweredTitle', { count: batchUnanswered(batch).length }) }}</p>
                      <p v-for="(item, index) in batchUnanswered(batch)" :key="index" class="m-0 break-all">
                        {{ $t('wecom.proxy.unansweredLine', { id: item.msg_id ?? '—', reason: unansweredReason(item) }) }}<template v-if="item.cli_error?.code"> · {{ $t('wecom.proxy.errorCode', { code: item.cli_error.code }) }}</template><template v-if="item.cli_error?.invocation_id"> · {{ $t('wecom.proxy.invocation', { id: item.cli_error.invocation_id }) }}</template>
                      </p>
                    </div>
                  </template>
                  <div v-for="result in additionalSendResults(batch)" :key="result.invocation_id"
                    class="mb-3 rounded-lg border border-default px-3 py-2">
                    <BaseBadge :intent="result.status === 'sent' ? 'success' : 'warning'">
                      {{ $t(result.status === 'sent' ? 'wecom.proxy.openingStatus.succeeded' : 'wecom.proxy.openingStatus.failed') }}
                    </BaseBadge>
                    <span v-if="result.status === 'not_sent' && result.evidence" class="text-xs text-muted ml-2 [overflow-wrap:anywhere]">
                      {{ $t('wecom.proxy.errorCode', { code: result.evidence }) }}
                    </span>
                    <p v-if="result.text" class="mt-1 mb-0 text-sm text-default whitespace-pre-wrap [overflow-wrap:anywhere]">{{ result.text }}</p>
                  </div>
                  <p v-if="!batch.end_json && !batch.cli_error && !sendResults(batch).length" class="text-xs text-muted m-0">{{ $t('wecom.proxy.noEndRecord') }}</p>
                  <div v-if="batch.runner_id || batch.end_json" class="flex gap-1 flex-wrap mt-2">
                    <BaseButton v-if="batch.runner_id" intent="ghost" @click="copyBatchValue(batch.runner_id, 'Runner ID')">{{ $t('wecom.proxy.copyRunnerId') }}</BaseButton>
                    <BaseButton v-if="batch.end_json" intent="ghost" @click="copyBatchValue(JSON.stringify(batch.end_json, null, 2), 'End JSON')">{{ $t('wecom.proxy.copyEndJson') }}</BaseButton>
                  </div>
                </div>
              </article>
              <div v-if="batchesHasMore" class="text-center pt-1">
                <BaseButton intent="secondary" size="sm" :disabled="detailLoading" data-testid="load-more-batches" @click="loadMoreBatches">
                  {{ detailLoading ? $t('common.state.loading') : $t('wecom.proxy.loadMoreBatches') }}
                </BaseButton>
              </div>
            </section>
          </template>
        </div>
      </div>
    </main>

    <!-- ==================== 创建 / 编辑弹框 ==================== -->
    <BaseModal v-model="formOpen" :title="editingTask ? $t('wecom.proxy.form.editTitle') : $t('wecom.proxy.form.createTitle')" size="lg" accessible :show-fullscreen="false">
      <div class="space-y-4">
        <p v-if="!editingTask" class="text-xs text-muted m-0">
          {{ $t('wecom.proxy.form.createHint') }}
        </p>
        <p v-else class="text-xs text-muted m-0">
          {{ $t('wecom.proxy.form.editHint') }}
        </p>
        <div>
          <label class="block text-xs font-medium text-muted mb-1" for="proxy-task-title">{{ $t('wecom.proxy.form.titleLabel') }}</label>
          <BaseInput id="proxy-task-title" v-model="formTitle" maxlength="100" :placeholder="$t('wecom.proxy.form.titlePlaceholder')" :aria-label="$t('wecom.proxy.form.titleLabel')" />
        </div>
        <div>
          <div class="flex items-center justify-between mb-1">
            <label class="text-xs font-medium text-muted">{{ $t('wecom.proxy.form.sessionsLabel') }}</label>
            <BaseButton intent="secondary" size="sm" @click="openPicker">{{ $t('wecom.proxy.form.pickFromDirectory') }}</BaseButton>
          </div>
          <div v-if="formSessions.size" class="flex flex-wrap gap-2">
            <span v-for="session in [...formSessions]" :key="session" class="inline-flex items-center gap-1 rounded-lg border border-default px-2 py-1 text-xs text-default">
              {{ formSessionName(session) }}
            </span>
          </div>
          <p v-else class="text-xs text-muted m-0">{{ $t('wecom.proxy.form.noSessions') }}</p>
        </div>
        <div>
          <label class="block text-xs font-medium text-muted mb-1" for="proxy-task-agent">{{ $t('wecom.proxy.form.agentLabel') }}</label>
          <BaseSelect id="proxy-task-agent" v-model="formAgent" :disabled="!!editingTask" :aria-label="$t('wecom.proxy.form.agentSelectLabel')">
            <option value="">{{ $t('wecom.proxy.form.chooseAgent') }}</option>
            <option v-for="item in agents" :key="item.agent_id" :value="item.agent_id">{{ agentLabel(item) }}</option>
          </BaseSelect>
          <p v-if="editingTask" class="text-xs text-muted m-0 mt-1">{{ $t('wecom.proxy.form.agentFixedNote') }}</p>
          <p v-if="agentsError" role="alert" class="text-xs text-danger-700 m-0 mt-1">{{ agentsError }}</p>
        </div>
        <div>
          <label class="block text-xs font-medium text-muted mb-1" for="proxy-task-instruction">{{ $t('wecom.proxy.form.instructionLabel') }}</label>
          <textarea id="proxy-task-instruction" v-model="formInstruction" rows="4" maxlength="5000"
            class="w-full text-sm rounded-lg border border-default bg-surface text-default px-3 py-2 outline-none focus:ring-1 focus:ring-primary-600"
            :aria-label="$t('wecom.proxy.form.instructionShort')" />
        </div>
        <div v-if="!editingTask?.has_started">
          <label class="flex items-center gap-2 text-sm text-default">
            <input v-model="formOpeningEnabled" type="checkbox" />
            {{ $t('wecom.proxy.form.openingEnable') }}
          </label>
          <div v-if="formOpeningEnabled" class="mt-2">
            <label class="block text-xs font-medium text-muted mb-1" for="proxy-task-opening-message">{{ $t('wecom.proxy.form.openingLabel') }}</label>
            <textarea id="proxy-task-opening-message" v-model="formOpeningMessage" rows="3" maxlength="2000"
              class="w-full text-sm rounded-lg border border-default bg-surface text-default px-3 py-2 outline-none focus:ring-1 focus:ring-primary-600" />
            <p class="text-xs text-muted m-0 mt-1">{{ $t('wecom.proxy.form.openingNote') }}</p>
          </div>
        </div>
        <p v-if="formError" role="alert" class="text-sm text-danger-700 m-0" data-testid="form-error">{{ formError }}</p>
      </div>
      <template #footer>
        <div class="flex items-center justify-between gap-2 w-full">
          <span class="text-xs text-muted">{{ submitting ? (editingTask ? $t('wecom.proxy.form.savingEdit') : $t('wecom.proxy.form.savingCreate')) : '' }}</span>
          <div class="flex gap-2">
            <BaseButton intent="secondary" :disabled="submitting" @click="formOpen = false">{{ $t('common.button.cancel') }}</BaseButton>
            <BaseButton :disabled="submitting" data-testid="submit-form" @click="submitForm">{{ submitting ? $t('wecom.proxy.form.submitting') : editingTask ? $t('wecom.proxy.form.saveEdit') : $t('wecom.proxy.form.create') }}</BaseButton>
          </div>
        </div>
      </template>
    </BaseModal>

    <!-- ==================== 会话目录弹框（复用每日总结目录来源） ==================== -->
    <BaseModal v-model="pickerOpen" :title="$t('wecom.proxy.picker.title')" size="lg" accessible :show-fullscreen="false">
      <div class="space-y-3">
        <p class="text-xs text-muted m-0">{{ (directoryIdentity || $t('wecom.common.connectingDevice')) + $t('wecom.proxy.picker.registeredNote') }}</p>
        <div class="flex gap-2"><BaseInput v-model="directoryQuery" :placeholder="$t('wecom.common.searchSessionName')" maxlength="100" :aria-label="$t('wecom.common.searchSessionName')" @keyup.enter="searchDirectory" />
          <BaseButton intent="secondary" @click="searchDirectory">{{ $t('wecom.common.search') }}</BaseButton></div>
        <p v-if="directoryError" role="alert" class="text-sm text-danger-700">{{ directoryError }}</p>
        <p v-if="loadingDirectory" class="text-sm text-muted">{{ $t('wecom.common.readingDirectory') }}</p>
        <div class="max-h-72 overflow-y-auto rounded-lg border border-default divide-y divide-default">
          <div v-for="item in directoryItems" :key="item.session" class="px-3 py-2 text-sm flex items-start gap-2">
            <input type="checkbox" class="mt-1" :checked="formSessions.has(item.session)" :disabled="!item.added"
              :aria-label="$t('wecom.common.selectSession', { name: item.name || shortSession(item.session) })" @change="toggleDirectory(item.session)" />
            <div class="flex-1 min-w-0"><div class="flex items-center gap-2"><span class="truncate text-default">{{ item.name || $t('wecom.common.unnamedSession') }}</span>
              <span class="text-xs text-muted">{{ item.added ? $t('wecom.common.registered') : $t('wecom.common.unregistered') }} · {{ kindLabel(item.kind) }}</span></div>
              <span class="text-xs text-muted">{{ shortSession(item.session) }}<template v-if="item.kind !== 'group'"> · {{ item.peer_platform }}</template></span>
            </div>
          </div>
          <p v-if="!loadingDirectory && !directoryItems.length" class="text-sm text-muted px-3 py-5 m-0">{{ $t('wecom.common.noMatchingSessions') }}</p>
        </div>
        <BaseButton v-if="directoryCursor" intent="secondary" :disabled="loadingDirectory" @click="loadDirectory(true)">{{ $t('wecom.common.loadMore') }}</BaseButton>
      </div>
      <template #footer>
        <div class="flex items-center justify-between gap-2 w-full"><span class="text-xs text-muted">{{ $t('wecom.common.selectedCount', { count: formSessions.size }) }}</span>
          <BaseButton intent="secondary" @click="pickerOpen = false">{{ $t('wecom.form.picker.done') }}</BaseButton></div>
      </template>
    </BaseModal>

    <!-- ==================== 操作确认 ==================== -->
    <BaseModal :model-value="!!confirmState" :title="confirmState?.title || $t('wecom.proxy.confirm.defaultTitle')" size="sm" accessible :show-fullscreen="false"
      @update:model-value="v => { if (!v) confirmState = null }">
      <p class="text-sm text-default m-0" data-testid="confirm-message">{{ confirmState?.message }}</p>
      <template #footer>
        <BaseButton intent="secondary" @click="confirmState = null">{{ $t('common.button.cancel') }}</BaseButton>
        <BaseButton :intent="confirmState?.intent || 'primary'" :disabled="actionPending(confirmState?.taskId || 0)" @click="runConfirmed">{{ $t('common.button.confirm') }}</BaseButton>
      </template>
    </BaseModal>

    <!-- ==================== 企微账号掉线推送配置弹框 ==================== -->
    <WecomAccountAlertConfig v-if="detailTask" v-model="alertModalOpen" :task-id="detailTask.id"
      :device-name="detailTask.device_name || $t('wecom.proxy.noName')"
      :account-text="detailTask.wecom_account_name || detailTask.wecom_account_id || $t('wecom.proxy.noName')"
      :current-alert="accountAlert" @saved="onAccountAlertSaved" />
  </div>
</template>

<script setup lang="ts">
// 企业微信Agent 工作区内嵌模式（WecomAgentHub Tab）：根容器 h-full
defineProps<{ embedded?: boolean }>()

import { computed, inject, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { useToast } from 'vue-toastification'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseInput from '@/components/ui/BaseInput.vue'
import BaseSelect from '@/components/ui/BaseSelect.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import BaseTable, { type TableColumn } from '@/components/ui/BaseTable.vue'
import WecomAccountAlertConfig from '@/components/wecomConversation/WecomAccountAlertConfig.vue'
import { canSeeAllTenant, isOwnRow, ownerText } from '@/components/wecomConversation/ownerLabel'
import { useTenantAuth } from '@/composables/useTenantAuth'
import {
  createProxyTask, deleteProxyTask, editProxyTask, getProxyAccountAlert, getProxyTask, listProxyTasks,
  proxyErrorText, recoverProxyTarget, startProxyTask, stopProxyTask,
  type ProxyAccountAlert, type ProxyMonitorRetry, type ProxyRecoveryMode,
  type ProxyBatchEndJson, type ProxyBatchReply, type ProxyBatchUnanswered,
  type WecomProxyBatch, type WecomProxyTask, type WecomProxyTarget,
} from '@/api/wecomProxy'
import { listDirectory, type DirectoryConversation } from '@/api/wecomConversation'
import { listSubagents, type SubagentListItem } from '@/api/subagent'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const { admin, isLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar')
const effectiveIsLoggedIn = computed(() => isLoggedIn.value)
const effectiveUser = computed(() => admin.value ? { user_id: admin.value.user_id, username: admin.value.username, phone: admin.value.phone } : null)
function handleToggleSidebar() { toggleSidebarFn?.() }
function goCenter() { router.push({ name: 'tenant-wecom-conversations' }) }

const { t, locale } = useI18n()

// ==================== 智能体选项（租户有权限的智能体） ====================

const agents = ref<SubagentListItem[]>([])
const agentsError = ref('')
async function loadAgents() {
  agentsError.value = ''
  try {
    const res = await listSubagents()
    agents.value = Array.isArray(res.data) ? res.data : []
  } catch (error) { agentsError.value = t('wecom.proxy.form.agentReadFailed', { error: errorText(error) }) }
}
function agentLabel(item: SubagentListItem): string {
  return item.display_name || item.instance_name || item.name || item.agent_id
}
function agentName(agentId: string): string {
  const item = agents.value.find(candidate => candidate.agent_id === agentId)
  const name = item && agentLabel(item)
  return name && name !== agentId ? name : '—'
}

// ==================== 任务列表 ====================

const tasks = ref<WecomProxyTask[]>([])
const loading = ref(false)
const listError = ref('')
const actionError = ref('')
const includeDeleted = ref(false)
// 列表分页（offset 递增；has_more 按返回条数==limit 判定，与 include_deleted 叠加）
const LIST_PAGE_SIZE = 50
const hasMoreTasks = ref(false)
let listSeq = 0
let listSnapshot = 0
const actionIds = ref(new Set<number>())
const startingId = ref<number | null>(null)
function actionPending(id: number): boolean { return actionIds.value.has(id) }
function markAction(id: number, on: boolean) {
  const next = new Set(actionIds.value)
  if (on) next.add(id); else next.delete(id)
  actionIds.value = next
}

// 管理员全租户只读视图：行标注属主；写操作（含恢复/推送配置）仍限本人
const adminSeesAll = computed(() => canSeeAllTenant(admin.value))
function canOperate(task: WecomProxyTask): boolean {
  return !adminSeesAll.value || isOwnRow(task, admin.value)
}

const taskColumns = computed<TableColumn[]>(() => [
  { key: 'status', label: t('wecom.proxy.cols.status'), width: tasks.value.some(showsRecoverySummary) ? '180px' : '92px' },
  { key: 'title', label: t('wecom.proxy.cols.title') },
  { key: 'agent_name', label: t('wecom.proxy.cols.agent'), width: '172px', tooltip: row => agentName(row.agent_id) },
  ...(adminSeesAll.value ? [{ key: 'owner_name', label: t('wecom.proxy.cols.owner'), width: '128px' }] : []),
  { key: 'last_checked_at', label: t('wecom.proxy.cols.lastChecked'), width: '176px' },
  { key: 'credit_cost', label: t('wecom.proxy.cols.credit'), width: '88px', tdAlign: 'center' },
  { key: 'actions', label: t('common.table.actions'), width: '220px', tdAlign: 'center' },
])

async function loadList() {
  const seq = ++listSeq
  loading.value = true
  listError.value = ''
  try {
    const value = await listProxyTasks({ includeDeleted: includeDeleted.value,
      limit: LIST_PAGE_SIZE, offset: 0 })
    if (seq !== listSeq) return
    listSnapshot++
    tasks.value = value.tasks || []
    hasMoreTasks.value = tasks.value.length === LIST_PAGE_SIZE
  } catch (error) {
    if (seq === listSeq) listError.value = proxyErrorText(error)
  } finally {
    if (seq === listSeq) loading.value = false
  }
}

/** 加载更多任务（offset 递增追加；include_deleted 沿用当前开关）。 */
async function loadMoreTasks() {
  if (loading.value || !hasMoreTasks.value) return
  const seq = ++listSeq
  loading.value = true
  listError.value = ''
  try {
    const value = await listProxyTasks({ includeDeleted: includeDeleted.value,
      limit: LIST_PAGE_SIZE, offset: tasks.value.length })
    if (seq !== listSeq) return
    tasks.value = [...tasks.value, ...(value.tasks || [])]
    hasMoreTasks.value = (value.tasks || []).length === LIST_PAGE_SIZE
  } catch (error) {
    if (seq === listSeq) listError.value = proxyErrorText(error)
  } finally {
    if (seq === listSeq) loading.value = false
  }
}

function toggleIncludeDeleted() {
  includeDeleted.value = !includeDeleted.value
  void loadList()
}
function reload() {
  void loadList()
  if (detailId.value) void loadDetail()
}

function showsRecoverySummary(task: WecomProxyTask): boolean {
  return task.status === 'running' && !task.stop_requested && !!task.monitor_retry
}

function statusBadge(task: WecomProxyTask): { label: string; intent: 'success' | 'warning' | 'neutral' } {
  if (task.status === 'running') return { label: t('wecom.proxy.status.running'), intent: 'success' }
  if (task.status === 'deleted') return { label: t('wecom.proxy.status.deleted'), intent: 'neutral' }
  return { label: t('wecom.proxy.status.stopped'), intent: 'neutral' }
}

// ==================== 操作（启动 / 停止 / 删除） ====================

async function startTask(task: WecomProxyTask) {
  if (actionPending(task.id)) return
  markAction(task.id, true)
  startingId.value = task.id
  actionError.value = ''
  try {
    await startProxyTask(task.id)
    await reloadAfterAction(task.id)
  } catch (error) { actionError.value = proxyErrorText(error) }
  finally { markAction(task.id, false); startingId.value = null }
}

const confirmState = ref<{
  title: string
  message: string
  intent: 'primary' | 'danger'
  taskId: number
  viewVersion?: number
  action: () => Promise<void>
} | null>(null)

function askStop(task: WecomProxyTask) {
  confirmState.value = {
    title: t('wecom.proxy.confirm.stopTitle'),
    message: t('wecom.proxy.confirm.stopMessage', { name: task.title }),
    intent: 'primary',
    taskId: task.id,
    action: async () => {
      await stopProxyTask(task.id)
      await reloadAfterAction(task.id)
    },
  }
}

function askDelete(task: WecomProxyTask) {
  confirmState.value = {
    title: t('wecom.proxy.confirm.deleteTitle'),
    message: t('wecom.proxy.confirm.deleteMessage', { name: task.title }),
    intent: 'danger',
    taskId: task.id,
    action: async () => {
      await deleteProxyTask(task.id)
      await reloadAfterAction(task.id)
    },
  }
}

async function runConfirmed() {
  const current = confirmState.value
  confirmState.value = null
  if (current) await runTaskAction(current.taskId, current.action, current.viewVersion)
}

async function runTaskAction(taskId: number, action: () => Promise<void>, viewVersion?: number) {
  if (actionPending(taskId) || (viewVersion !== undefined && viewVersion !== detailViewVersion)) return
  markAction(taskId, true)
  actionError.value = ''
  try {
    await action()
  } catch (error) {
    if (viewVersion === undefined || viewVersion === detailViewVersion) {
      actionError.value = proxyErrorText(error, viewVersion !== undefined)
    }
  } finally {
    markAction(taskId, false)
  }
}

/** 操作成功后刷新：列表必刷；操作对象在详情视图时同步重查详情。 */
async function reloadAfterAction(taskId: number) {
  void loadList()
  if (String(taskId) === detailId.value) await loadDetail()
}

// ==================== 详情（路由 query.task 同步） ====================

const detailId = computed(() => (typeof route.query.task === 'string' && /^\d+$/.test(route.query.task) ? route.query.task : ''))
const detailTask = ref<WecomProxyTask | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const detailPageActive = ref(true)
const DETAIL_POLL_INTERVAL_MS = 10_000
// 批次分页（新批次在前；"加载更多批次"按 offset 追加渲染）
const BATCH_PAGE_SIZE = 50
const batchesHasMore = ref(false)
let detailSeq = 0
let detailViewVersion = 0
let detailListSnapshot = 0

function openDetail(id: number) {
  router.push({ query: { ...route.query, task: String(id) } })
}
function closeDetail() {
  const query = { ...route.query }
  delete query.task
  router.push({ query })
}
async function loadDetail() {
  const id = detailId.value
  if (!id) return
  const seq = ++detailSeq
  const snapshotAtRequest = listSnapshot
  detailLoading.value = true
  // 掉线推送配置与详情一并读取（刷新、轮询、重查详情都会更新「最近推送」）
  void loadAccountAlert()
  try {
    const value = await getProxyTask(Number(id), { batchLimit: BATCH_PAGE_SIZE })
    if (seq !== detailSeq || detailId.value !== id) return
    const task = value.task
    const latest = task.batches || []
    const previous = detailTask.value?.batches || []
    const oldest = latest[latest.length - 1]
    const hasMore = task.batches_has_more === true
    // 只有两页相交才保留旧尾页，避免 offset 跳过尚未取得的中间批次。
    const older = hasMore && oldest && previous.some(batch => batch.id === oldest.id)
      ? previous.filter(batch => batch.id < oldest.id)
      : []
    detailListSnapshot = snapshotAtRequest
    detailTask.value = { ...task, batches: [...latest, ...older] }
    if (!older.length) batchesHasMore.value = hasMore
    detailError.value = ''
  } catch (error) {
    if (seq === detailSeq && detailId.value === id) detailError.value = proxyErrorText(error)
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

/** 加载更多批次：按当前已取条数递增 offset，追加渲染。 */
async function loadMoreBatches() {
  const id = detailId.value
  if (!id || detailLoading.value || !batchesHasMore.value) return
  const seq = ++detailSeq
  detailLoading.value = true
  detailError.value = ''
  try {
    const offset = detailTask.value?.batches?.length || 0
    const value = await getProxyTask(Number(id), { batchLimit: BATCH_PAGE_SIZE, batchOffset: offset })
    if (seq !== detailSeq || detailId.value !== id) return
    const current = detailTask.value
    if (current) {
      const batches = current.batches || []
      const oldest = batches[batches.length - 1]
      const older = (value.task.batches || []).filter(batch => !oldest || batch.id < oldest.id)
      current.batches = [...batches, ...older]
    }
    batchesHasMore.value = value.task.batches_has_more === true
  } catch (error) {
    if (seq === detailSeq) detailError.value = proxyErrorText(error)
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}
watch(detailId, id => {
  // An older detail request must not replace a successfully refreshed list row.
  const previous = detailTask.value
  if (previous && previous.monitor_retry !== undefined && detailListSnapshot === listSnapshot) {
    const listed = tasks.value.find(task => task.id === previous.id)
    if (listed) {
      listed.status = previous.status
      listed.stop_requested = previous.stop_requested
      listed.monitor_retry = previous.monitor_retry
    }
  }
  detailViewVersion++
  actionError.value = ''
  if (confirmState.value?.viewVersion !== undefined) confirmState.value = null
  detailSeq++
  detailTask.value = null
  detailLoading.value = false
  detailError.value = ''
  batchesHasMore.value = false
  accountAlert.value = null
  accountAlertError.value = ''
  accountAlertSeq++
  if (id && detailPageActive.value) void loadDetail()
})

const canPollDetail = computed(() => detailPageActive.value && !!detailId.value
  && detailTask.value?.status === 'running' && !detailLoading.value && !actionPending(Number(detailId.value)))
watch(canPollDetail, (enabled, _, onCleanup) => {
  if (!enabled) return
  const timer = setTimeout(() => {
    if (canPollDetail.value) void loadDetail()
  }, DETAIL_POLL_INTERVAL_MS)
  onCleanup(() => clearTimeout(timer))
})

// ==================== 企微账号掉线推送（账号维度配置，随详情一并读取；失败不阻塞详情） ====================

const accountAlert = ref<ProxyAccountAlert | null>(null)
const accountAlertError = ref('')
const alertModalOpen = ref(false)
// 独立请求序号（参照 detailSeq/listSeq）：弹框保存成功后作废在途读取，
// 避免旧响应覆盖刚保存的配置；不动 detailViewVersion，它还用于确认框
let accountAlertSeq = 0

async function loadAccountAlert() {
  const id = detailId.value
  if (!id) return
  const seq = ++accountAlertSeq
  try {
    const value = await getProxyAccountAlert(Number(id))
    if (seq !== accountAlertSeq) return
    accountAlert.value = value.account_alert ?? null
    accountAlertError.value = ''
  } catch (error) {
    if (seq !== accountAlertSeq) return
    accountAlertError.value = t('wecom.proxy.accountAlert.loadFailed', { error: proxyErrorText(error) })
  }
}

/** 弹框保存成功后就地刷新行展示并作废在途读取，不重查详情。 */
function onAccountAlertSaved(alert: ProxyAccountAlert) {
  accountAlertSeq++
  accountAlert.value = alert
  accountAlertError.value = ''
}

const PROVIDER_LABEL_KEYS: Record<string, string> = {
  feishu_bot: 'saasTenant.notificationRules.provider.feishuBot',
  dingtalk_bot: 'saasTenant.notificationRules.provider.dingtalkBot',
  wecom_bot: 'saasTenant.notificationRules.provider.wecomBot',
  smtp: 'saasTenant.notificationRules.provider.smtp',
}

const accountAlertRuleName = computed(() => accountAlert.value?.rule?.name || '')
const accountAlertChannels = computed(() => {
  const targets = accountAlert.value?.rule?.targets || []
  return [...new Set(targets.map(item => {
    const key = PROVIDER_LABEL_KEYS[item.provider]
    return key ? t(key) : item.provider
  }))].join('、')
})
const accountAlertLastText = computed(() => {
  const alert = accountAlert.value
  if (!alert?.alerted_at) return ''
  return t('wecom.proxy.accountAlert.lastAlert', {
    time: formatTime(alert.alerted_at),
    reason: alert.alerted_reason ? alertedReasonText(alert.alerted_reason) : '',
  })
})

const activeTargets = computed(() => (detailTask.value?.targets || []).filter(item => item.status === 'active'))
const hasStartableTarget = computed(() => (detailTask.value?.targets || []).some(item => item.startable ?? item.status === 'active'))

const hasRecoveryDetails = computed(() => !!detailTask.value?.targets?.some(item => item.monitor_retry))
const targetColumns = computed<TableColumn[]>(() => [
  { key: 'conversation_name', label: t('wecom.proxy.targetCols.conversation') },
  { key: 'status', label: t('wecom.proxy.targetCols.status'), width: hasRecoveryDetails.value ? undefined : '106px' },
  { key: 'idle_read_count', label: t('wecom.proxy.targetCols.idleReads'),
    width: hasRecoveryDetails.value ? undefined : '100px', tdAlign: 'center' },
])

const RECOVERY_CAUSES: Record<string, string> = {
  WECOM_NOT_FOUND: 'wecomNotRunning',
  NOT_LOGGED_IN: 'notLoggedIn',
  IDENTITY_UNCONFIRMED: 'accountChanged',
  PROXY_ACCOUNT_MISMATCH: 'accountChanged',
  VERSION_UNSUPPORTED: 'versionUnsupported',
  KEY_SCAN_FAILED: 'keyScan',
  LOCALDB_UNAVAILABLE: 'localDb',
  SNAPSHOT_UNSTABLE: 'temporaryRead',
  VERSION_PROBE_TIMEOUT: 'temporaryRead',
  EXECUTION_UNKNOWN: 'temporaryRead',
  TIMEOUT: 'temporaryRead',
  TARGET_NOT_FOUND: 'targetMissing',
  DEVICE_UNAVAILABLE: 'deviceUnavailable',
  DEVICE_OFFLINE: 'deviceOffline',
  LOCAL_DEVICE_OFFLINE: 'deviceOffline',
  LOCAL_DEVICE_NOT_READY: 'deviceUnavailable',
  PROXY_CAPABILITY_MISSING: 'capability',
  LOCAL_DEVICE_UNSUPPORTED: 'capability',
  PROXY_READ_INVALID: 'invalidRead',
  PROXY_CURSOR_MISSING: 'invalidRead',
  PROXY_READ_FAILED: 'invalidRead',
  'submit_rejected:CREDIT_BLOCKED': 'credit',
  'submit_rejected:AGENT_NOT_ALLOWED': 'agentPermission',
  'submit_rejected:PROFILE_FORBIDDEN': 'agentPermission',
  'submit_rejected:TENANT_FORBIDDEN': 'tenantPermission',
  'submit_rejected:TENANT_UNAVAILABLE': 'tenantPermission',
  'submit_rejected:TENANT_EXPIRED': 'tenantExpired',
  'submit_rejected:USER_UNAUTHORIZED': 'userPermission',
  CURSOR_STALE: 'cursor',
  CURSOR_UNSUPPORTED: 'cursor',
  PROXY_BACKLOG_TOO_LARGE: 'backlog',
  CONTENT_UNAVAILABLE: 'content',
}

function recoveryCauseKey(reason: string): string {
  if (Object.prototype.hasOwnProperty.call(RECOVERY_CAUSES, reason)) return RECOVERY_CAUSES[reason]!
  return reason.startsWith('submit_rejected:') ? 'unknownSubmit' : 'unknownClient'
}

function recoveryCause(retry: ProxyMonitorRetry) {
  return recoveryCauseKey(retry.reason)
}

function recoveryReason(retry: ProxyMonitorRetry) {
  return t('wecom.proxy.recovery.causes.' + recoveryCause(retry) + '.label')
}

/** 掉线推送原因文案与页面「异常等待自动恢复」同一套说辞（RECOVERY_CAUSES）。 */
function alertedReasonText(reason: string): string {
  return t('wecom.proxy.recovery.causes.' + recoveryCauseKey(reason) + '.label')
}

function recoveryGuide(retry: ProxyMonitorRetry) {
  return t('wecom.proxy.recovery.causes.' + recoveryCause(retry) + '.guide', { code: retry.reason })
}

function recoverySchedule(task: WecomProxyTask, retry: ProxyMonitorRetry) {
  if (task.status === 'stopped') return t('wecom.proxy.recovery.startToResume')
  if (task.stop_requested) return t('wecom.proxy.recovery.stopping')
  if (retry.next_retry_at && !Number.isNaN(Date.parse(retry.next_retry_at))) {
    return t('wecom.proxy.recovery.nextRetryAt', { time: formatTime(retry.next_retry_at) })
  }
  return t('wecom.proxy.recovery.nextRound')
}

function canRecover(task: WecomProxyTask, target: WecomProxyTarget, mode: ProxyRecoveryMode) {
  return target.status === 'halted' && task.status !== 'deleted'
    && !(task.status === 'running' && task.stop_requested)
    && (mode !== 'probe' || task.status === 'running') && !!target.recovery_actions?.includes(mode)
}

function recoverTarget(task: WecomProxyTask, target: WecomProxyTarget, mode: ProxyRecoveryMode) {
  if (actionPending(task.id) || !canRecover(task, target, mode)) return
  const viewVersion = detailViewVersion
  const action = async () => {
    const currentTask = detailTask.value
    const currentTarget = currentTask?.targets?.find(item => item.id === target.id)
    if (!currentTask || !currentTarget || !canRecover(currentTask, currentTarget, mode)) return
    await recoverProxyTarget(task.id, target.id, mode)
    if (viewVersion === detailViewVersion) {
      toast.success(t(mode === 'probe' ? 'wecom.proxy.recovery.probeScheduled' : 'wecom.proxy.recovery.rebaselineDone'))
    }
    await reloadAfterAction(task.id)
  }

  if (mode === 'probe') {
    void runTaskAction(task.id, action, viewVersion)
    return
  }
  confirmState.value = {
    title: t('wecom.proxy.recovery.rebaseline'),
    message: t('wecom.proxy.recovery.rebaselineConfirm', { name: targetName(target) }),
    intent: 'danger',
    taskId: task.id,
    viewVersion,
    action,
  }
}

function targetBadge(status: string): { label: string; intent: 'success' | 'warning' | 'neutral' } {
  const keys: Record<string, string> = { active: 'wecom.proxy.targetStatus.active', halted: 'wecom.proxy.targetStatus.halted' }
  const key = keys[status]
  if (status === 'active') return { label: t(key), intent: 'success' }
  if (status === 'halted') return { label: t(key), intent: 'warning' }
  return { label: t('wecom.proxy.targetStatus.removed'), intent: 'neutral' }
}
function batchBadge(status: string, monitoring: boolean): { label: string; intent: 'success' | 'warning' | 'primary' | 'neutral' } {
  const keys: Record<string, { key: string; intent: 'success' | 'warning' | 'primary' | 'neutral' }> = {
    pending: { key: 'wecom.proxy.targetBadge.pending', intent: 'neutral' },
    running: { key: 'wecom.proxy.targetBadge.running', intent: 'primary' },
    waiting: { key: 'wecom.proxy.targetBadge.waiting', intent: 'warning' },
    reconcile_hold: { key: monitoring ? 'wecom.proxy.openingStatus.sending' : 'wecom.proxy.openingStatus.failed', intent: 'neutral' },
    succeeded: { key: 'wecom.proxy.targetBadge.succeeded', intent: 'success' },
    failed: { key: 'wecom.proxy.targetBadge.failed', intent: 'warning' },
    ended_by_removal: { key: 'wecom.proxy.targetBadge.ended_by_removal', intent: 'neutral' },
    ended_by_delete: { key: 'wecom.proxy.targetBadge.ended_by_delete', intent: 'neutral' },
    ended_by_rebind: { key: 'wecom.proxy.targetBadge.ended_by_rebind', intent: 'neutral' },
  }
  const item = keys[status]
  return item ? { label: t(item.key), intent: item.intent } : { label: status, intent: 'neutral' }
}
function batchNeedsReply(endJson: ProxyBatchEndJson): boolean | undefined {
  return typeof endJson.needs_reply === 'boolean' ? endJson.needs_reply : undefined
}
function batchReplies(batch: WecomProxyBatch): Array<{ reply: ProxyBatchReply; invocationId?: string }> {
  if (batch.status !== 'succeeded') return []
  const replies = (batch.end_json?.replies || [])
    .filter(reply => reply && typeof reply === 'object' && !Array.isArray(reply))
    .map(reply => ({
      ...reply,
      inbound_msg_ids: Array.isArray(reply.inbound_msg_ids)
        ? reply.inbound_msg_ids.filter(Number.isInteger)
        : [],
    }))
  const results = sendResults(batch)
  if (!results.length) return replies.map(reply => ({ reply }))
  const sent = results.filter(result => result.status === 'sent')
  const explicit = replies.map(reply => sent.filter(result =>
    reply.invocation_id ? reply.invocation_id === result.invocation_id
      : reply.receipt_id && reply.receipt_id === result.receipt_id))
  const assignments = new Map<ProxyBatchReply, typeof sent[number]>()
  const assigned = new Set<string>()
  const explicitlyLinked = new Set(explicit.flat().map(result => result.invocation_id))
  explicit.forEach((matches, index) => {
    if (matches.length !== 1) return
    const id = matches[0]!.invocation_id
    if (explicit.filter(items => items.some(item => item.invocation_id === id)).length !== 1) return
    assignments.set(replies[index]!, matches[0]!)
    assigned.add(id)
  })
  const unassigned = replies.filter(reply => !assignments.has(reply) && !reply.invocation_id && !reply.receipt_id)
  for (const reply of unassigned) {
    if (!reply.text || unassigned.filter(item => item.text === reply.text).length !== 1) continue
    const matches = sent.filter(result => !assigned.has(result.invocation_id)
      && !explicitlyLinked.has(result.invocation_id) && result.text === reply.text)
    if (matches.length === 1) {
      assignments.set(reply, matches[0]!)
      assigned.add(matches[0]!.invocation_id)
    }
  }
  return replies.flatMap(reply => {
    const result = assignments.get(reply)
    return result ? [{ reply: { ...reply, text: result.text ?? reply.text }, invocationId: result.invocation_id }] : []
  })
}
function batchUnanswered(batch: WecomProxyBatch): ProxyBatchUnanswered[] {
  const sent = new Set(sendResults(batch).filter(item => item.status === 'sent').map(item => item.invocation_id))
  return (batch.end_json?.unanswered || [])
    .filter(item => item && typeof item === 'object' && !Array.isArray(item))
    .filter(item => !item.cli_error?.invocation_id || !sent.has(item.cli_error.invocation_id))
}
function sendResults(batch: WecomProxyBatch) {
  return Array.isArray(batch.send_results) ? batch.send_results.filter(result =>
    result && typeof result.invocation_id === 'string' && (result.status === 'sent' || result.status === 'not_sent')) : []
}
function additionalSendResults(batch: WecomProxyBatch) {
  const displayed = new Set(batchReplies(batch).map(reply => reply.invocationId))
  return sendResults(batch).filter(result => !displayed.has(result.invocation_id))
}
function replySources(batch: WecomProxyBatch, reply: ProxyBatchReply) {
  return [...new Set(reply.inbound_msg_ids || [])].map(msgId =>
    batch.inbound_messages?.find(source => source.msg_id === msgId)
    || { msg_id: msgId, sender_name: null, text: null })
}
async function copyBatchValue(value: string, label: string) {
  try {
    await navigator.clipboard.writeText(value)
    toast.success(t('wecom.proxy.copied', { label }))
  } catch {
    toast.error(t('wecom.proxy.copyFailed', { label }))
  }
}
function unansweredReason(item: ProxyBatchUnanswered): string {
  const reason = typeof item.reason === 'string' ? item.reason : ''
  const key = ['send_failed', 'send_unknown'].includes(reason) ? 'wecom.proxy.openingStatus.failed' : ''
  return (key ? t(key) : reason) || t('wecom.proxy.unansweredReasons.fallback')
}

// ==================== 创建 / 编辑表单 ====================

const formOpen = ref(false)
const formTitle = ref('')
const formInstruction = ref('')
const formOpeningEnabled = ref(false)
const formOpeningMessage = ref('')
const formAgent = ref('')
const formSessions = ref(new Set<string>())
const editingTask = ref<WecomProxyTask | null>(null)
const submitting = ref(false)
const formError = ref('')

function openCreate() {
  editingTask.value = null
  formTitle.value = ''
  formInstruction.value = ''
  formOpeningEnabled.value = false
  formOpeningMessage.value = ''
  formAgent.value = ''
  formSessions.value = new Set()
  formError.value = ''
  if (!agents.value.length) void loadAgents()
  formOpen.value = true
}

/** 停止后编辑：预填标题/指令/会话；智能体固定不可换。列表投影不含 targets，先查详情。 */
async function openEdit(task: WecomProxyTask) {
  if (task.status !== 'stopped') return
  actionError.value = ''
  let source = task
  if (!source.targets) {
    try {
      source = (await getProxyTask(task.id)).task
    } catch (error) {
      actionError.value = t('wecom.proxy.form.readDetailFailed', { error: proxyErrorText(error) })
      return
    }
  }
  editingTask.value = source
  formTitle.value = source.title
  formInstruction.value = source.instruction
  formOpeningMessage.value = source.opening_message ?? ''
  formOpeningEnabled.value = !!source.opening_message && !source.has_started
  formAgent.value = source.agent_id
  formSessions.value = new Set((source.targets || [])
    .filter(item => item.status === 'active' || item.status === 'halted')
    .map(item => item.session))
  formError.value = ''
  if (!agents.value.length) void loadAgents()
  formOpen.value = true
}

function validateForm(): string {
  if (!formTitle.value.trim()) return t('wecom.proxy.validation.titleRequired')
  if (formTitle.value.trim().length > 100) return t('wecom.proxy.validation.titleTooLong')
  if (!formSessions.value.size) return t('wecom.proxy.validation.sessionsRequired')
  if (formSessions.value.size > 50) return t('wecom.proxy.validation.sessionsTooMany')
  if (!editingTask.value && !formAgent.value) return t('wecom.proxy.validation.agentRequired')
  if (!formInstruction.value.trim()) return t('wecom.proxy.validation.instructionRequired')
  if (formInstruction.value.trim().length > 5000) return t('wecom.proxy.validation.instructionTooLong')
  if (formOpeningEnabled.value && (!formOpeningMessage.value.trim() || formOpeningMessage.value.length > 2000)) {
    return t('wecom.proxy.validation.openingRequired')
  }
  return ''
}

async function submitForm() {
  if (submitting.value) return
  const invalid = validateForm()
  if (invalid) { formError.value = invalid; return }
  submitting.value = true
  formError.value = ''
  try {
    const openingMessage = formOpeningEnabled.value ? formOpeningMessage.value : null
    if (editingTask.value) {
      const existing = (editingTask.value.targets || [])
        .filter(item => item.status === 'active' || item.status === 'halted')
        .map(item => item.session)
      const add = [...formSessions.value].filter(item => !existing.includes(item))
      const remove = existing.filter(item => !formSessions.value.has(item))
      await editProxyTask(editingTask.value.id, {
        title: formTitle.value.trim(),
        instruction: formInstruction.value.trim(),
        ...(add.length ? { add_sessions: add } : {}),
        ...(remove.length ? { remove_sessions: remove } : {}),
        ...(!editingTask.value.has_started && openingMessage !== (editingTask.value.opening_message ?? null)
          ? { opening_message: openingMessage } : {}),
      })
    } else {
      const agent = agents.value.find(item => item.agent_id === formAgent.value)
      await createProxyTask({
        title: formTitle.value.trim(),
        instruction: formInstruction.value.trim(),
        agent_id: formAgent.value,
        sessions: [...formSessions.value],
        ...(agent?.instance_id ? { instance_id: agent.instance_id } : {}),
        ...(openingMessage !== null ? { opening_message: openingMessage } : {}),
      })
    }
    formOpen.value = false
    await reloadAfterAction(editingTask.value?.id || 0)
  } catch (error) {
    formError.value = proxyErrorText(error)
  } finally {
    submitting.value = false
  }
}

function openingStatusLabel(status: NonNullable<WecomProxyTarget['opening_send_status']>, monitoring: boolean) {
  if (status === 'unknown') status = monitoring ? 'sending' : 'failed'
  if (status === 'unconfirmed' || status === 'cancelled') status = 'failed'
  return t(`wecom.proxy.openingStatus.${status}`)
}

// ==================== 会话目录（复用每日总结目录来源） ====================

const pickerOpen = ref(false)
const directoryQuery = ref('')
const appliedDirectoryQuery = ref('')
const directoryItems = ref<DirectoryConversation[]>([])
const directoryCursor = ref<string | null>(null)
const directoryIdentity = ref('')
const directorySource = ref('')
const directoryError = ref('')
const loadingDirectory = ref(false)
const directoryNames = ref<Record<string, string>>({})
let directorySeq = 0

function directoryName(session: string): string {
  return directoryNames.value[session] || ''
}
function targetName(item: Pick<WecomProxyTarget, 'session' | 'conversation_name'>): string {
  return item.conversation_name || directoryName(item.session) || t('wecom.common.unnamedSession')
}
/** 表单已选会话标签：编辑时先用任务详情保存的会话名，其次目录名，都没有才显示稳定标识。 */
function formSessionName(session: string): string {
  const saved = editingTask.value?.targets?.find(item => item.session === session)?.conversation_name
  return saved || directoryName(session) || shortSession(session)
}
function openPicker() {
  pickerOpen.value = true
  directoryQuery.value = ''
  appliedDirectoryQuery.value = ''
  directoryItems.value = []
  directoryCursor.value = null
  directoryIdentity.value = ''
  directorySource.value = ''
  directoryError.value = ''
  void loadDirectory(false)
}
function searchDirectory() { void loadDirectory(false) }
async function loadDirectory(more: boolean) {
  if (more && !directoryCursor.value) return
  const seq = ++directorySeq
  const cursor = more ? directoryCursor.value || undefined : undefined
  if (!more) {
    appliedDirectoryQuery.value = directoryQuery.value.trim()
    directoryItems.value = []
    directoryCursor.value = null
  }
  loadingDirectory.value = true
  directoryError.value = ''
  try {
    const page = await listDirectory({ query: appliedDirectoryQuery.value, cursor, limit: 30 })
    if (seq !== directorySeq || !pickerOpen.value) return
    const source = `${page.device_id}|${page.self_user_id}|${page.source_generation}`
    if (more && directorySource.value !== source) {
      directoryItems.value = []
      directoryCursor.value = null
      throw new Error(t('wecom.common.deviceAccountChanged'))
    }
    directorySource.value = source
    directoryIdentity.value = t('wecom.common.currentDeviceAccount', { device: shortSession(page.device_id), account: page.self_user_id })
    const names = { ...directoryNames.value }
    for (const item of page.conversations) if (item.name) names[item.session] = item.name
    directoryNames.value = names
    directoryItems.value = more ? [...directoryItems.value, ...page.conversations] : page.conversations
    directoryCursor.value = page.next_cursor
  } catch (error) { if (seq === directorySeq) directoryError.value = errorText(error) }
  finally { if (seq === directorySeq) loadingDirectory.value = false }
}
function toggleDirectory(session: string) {
  const next = new Set(formSessions.value)
  if (next.has(session)) next.delete(session); else next.add(session)
  formSessions.value = next
}

// ==================== 通用工具 ====================

function shortSession(session: string): string { return session.length > 16 ? `${session.slice(0, 8)}…${session.slice(-6)}` : session }
function kindLabel(kind: string) { return kind === 'group' ? t('wecom.common.group') : kind === 'single' ? t('wecom.common.single') : kind }
function formatTime(value?: string | null): string { return value ? new Date(value).toLocaleString(locale.value) : '—' }
/** 回答积分（批次/列表投影数值，两位小数；缺省展示 —）。 */
function formatCredit(value?: number | null): string {
  return value == null ? '—' : Number(value).toFixed(2)
}
function errorText(error: unknown): string { return error instanceof Error ? error.message : String(error) }

onMounted(() => {
  void loadList()
  void loadAgents()
  // 深链进入详情（?task=id）时首查详情（含掉线推送配置）
  if (detailId.value) void loadDetail()
})
onActivated(() => {
  if (detailPageActive.value) return
  detailPageActive.value = true
  if (detailId.value) void loadDetail()
})
onDeactivated(() => {
  detailPageActive.value = false
  detailViewVersion++
  if (confirmState.value?.viewVersion !== undefined) confirmState.value = null
  detailSeq++
  detailLoading.value = false
})
onUnmounted(() => {
  listSeq++; detailSeq++; directorySeq++; detailViewVersion++
})
</script>
