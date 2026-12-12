import i18n from '@/i18n'
import type { ChatMessage, ProgressMessage, DownloadableFile, ImageRef } from '@/types'
import type { ChatMessageRecord, FailedMessageUI } from '@/api/session'
import type { RunnerSupplementalInput, RunnerView, RunnerPresentation } from '@/api/runner'
import { localizedToolDisplayName, buildToolArgsLookup, type ToolEventLike } from '@/utils/toolNames'

const time = (value: unknown, fallback: number) => {
  const parsed = typeof value === 'number' ? value : typeof value === 'string' ? Date.parse(value) : NaN
  return Number.isFinite(parsed) ? parsed : fallback
}

/** One mapper for cumulative public facts and persisted legacy display events. */
export function progressMessages(values: Record<string, unknown>[] | undefined, timestamp: number): ProgressMessage[] {
  // tool_result 事件不带 toolArgs，从同序列的 tool_start 按 toolCallId 回查
  const argsByCallId = buildToolArgsLookup(values as ToolEventLike[])
  return (values || []).flatMap(value => {
    const type = value.type as ProgressMessage['type']
    if (!['progress', 'complete', 'error', 'thinking', 'tool_start', 'tool_result'].includes(type)) return []
    const name = localizedToolDisplayName(value as ToolEventLike, argsByCallId)
    let content = String(value.content || value.data || '')
    const t = (key: string, params?: Record<string, unknown>) =>
      params ? i18n.global.t(key, params) : i18n.global.t(key)
    if (type === 'tool_start' && !content) content = t('chat.runner.toolStart', { name })
    if (type === 'tool_result' && !content) content = value.success ? t('chat.runner.toolDone', { name }) : t('chat.runner.toolFailed', { name })
    // 冗余进度和失败预览只留后端日志：界面由中性工具结果承接，避免大段错误细节
    if (type === 'progress' && /^(🔧\s*正在执行|✅\s*.+执行完成$|❌)/.test(content.trim())) return []
    return [{ type, content, timestamp: time(value.timestamp, timestamp),
      toolName: value.toolName as string | undefined, displayName: value.displayName as string | undefined,
      toolCallId: value.toolCallId as string | undefined, toolArgs: value.toolArgs as object | undefined,
      result: value.result, success: value.success as boolean | undefined }]
  })
}

function presentation(value: RunnerPresentation, timestamp: number): Partial<ChatMessage> {
  const progress = progressMessages(value.progressMessages, timestamp)
  const files = new Map<string, DownloadableFile>((value.downloadableFiles || []).map(file => [file.file_id, file]))
  for (const event of progress) {
    if (event.type !== 'tool_result' || !event.success) continue
    const result = event.result
    const batchFiles: Array<Record<string, any>> = Array.isArray(result?.files) ? result.files : []
    const singleFiles = (!batchFiles.length && result?.file_id && result.visible !== false) ? [result] : []
    for (const f of [...batchFiles, ...singleFiles]) {
      if (!f?.file_id || f.visible === false || files.has(f.file_id)) continue
      files.set(f.file_id, {
        file_id: f.file_id, file_name: f.download_file_name || f.file_name || '未命名文件',
        file_size: f.file_size || 0, download_url: f.download_url || `/api/files/${f.file_id}/download`,
        mime_type: f.mime_type || '',
      })
    }
  }
  return { progressMessages: progress, downloadableFiles: Array.from(files.values()),
    verboseMessages: value.verboseMessages || [] }
}

export function historyMessages(records: ChatMessageRecord[]): ChatMessage[] {
  return records.filter(row => ['user', 'assistant'].includes(row.role) && !(row.role === 'assistant' && row.metadata?.tool_calls))
    .map(row => {
      const meta = row.metadata || {}
      const timestamp = time(row.role === 'user' ? meta.accepted_at || meta.sent_at || row.created_at : row.created_at, Date.now())
      return { role: row.role as ChatMessage['role'], content: row.content, timestamp, messageId: row.message_id,
        runnerHistory: true,
        runnerId: meta.runner_id, queueOrder: meta.runner_queue_order,
        ...presentation(meta, timestamp), attachments: meta.attachments, images: meta.images,
        cancelled: meta.cancelled === true }
    })
}

export function runnerMessages(row: RunnerView): ChatMessage[] {
  const accepted = time(row.accepted_at, Date.now())
  const snapshot = row.snapshot
  const automatic = row.local_recovery_mode === 'automatic'
  const terminal = ['completed', 'failed', 'cancelled'].includes(row.status)
  const display = { ...(row.result?.assistant_metadata || {}), ...snapshot }
  // Control acceptance/rejection updates the runner, not the old assistant reply.
  // Legacy snapshots without event times retain the accepted time while parked.
  const parked = ['waiting', 'paused', 'interrupted'].includes(row.status)
  const lastProgress = Math.max(accepted, ...(display.progressMessages || []).map(item => time(item.timestamp, accepted)))
  const finished = time(row.finished_at, parked ? lastProgress : time(row.updated_at, accepted))
  const images: ImageRef[] = (row.result?.images || snapshot.images || []).map(image => ({ ...image,
    placement: image.placement || snapshot.imagesPlacement || 'after_text' }))
  const common = { runnerId: row.runner_id, clientRequestId: row.client_request_id, queueOrder: row.queue_order }
  const details = presentation(display, accepted)
  let wait = snapshot.waiting
  let depth = 64
  while (wait?.kind === 'child_wait' && depth-- > 0) wait = wait.child_wait
  if (!automatic && !terminal && wait?.kind === 'verification' && typeof wait.question === 'string') {
    details.waitingNotice = wait.question
  }
  if (!automatic && !terminal && !details.waitingNotice && wait?.kind === 'verification') {
    details.waitingNotice = i18n.global.t('chat.runner.waitingVerification')
  }
  if (!automatic && !details.waitingNotice && row.status === 'interrupted') {
    details.waitingNotice = i18n.global.t('chat.runner.interrupted')
  }
  if (terminal && !details.progressMessages?.some(item => ['complete', 'error'].includes(item.type))) {
    details.progressMessages?.push({ type: row.status === 'completed' ? 'complete' : 'error', timestamp: finished,
      content: row.status === 'completed' ? i18n.global.t('chat.runner.completed') : row.status === 'cancelled' ? i18n.global.t('chat.runner.stopped') : i18n.global.t('chat.runner.notFinished') })
  }
  const inputs = snapshot.supplementalInputs || []
  const additions: ChatMessage[] = []
  // 结构化提问卡片投影（WP4，设计 §7.1）：仅未终态 runner 的 clarification leaf wait
  // 带 form 时，把卡片绑定（评审 P1：定格自己的 runner/wait/execution 身份）挂到对应
  // 问题 assistant 消息；wait 消费或终态后卡片自然消失，只读回显走 supplementalInputs。
  const liveForm = !terminal && wait?.kind === 'clarification' && wait.form && wait.wait_id ? wait : undefined
  // 受理 control 携带 form 快照与归一化答案时，用户答案消息附带只读已答卡片（§7.1）；
  // 纯文本历史（无 form）保持既有形状，不新增键。
  const inputMessage = (input: RunnerSupplementalInput): ChatMessage => ({
    ...common, role: 'user', messageId: input.message_id, clientRequestId: input.client_request_id,
    content: input.text, attachments: input.attachments, timestamp: time(input.accepted_at, accepted),
    ...(input.form ? { answeredForm: { controlId: input.control_id, clientRequestId: input.client_request_id,
      acceptedAt: input.accepted_at, form: input.form, answers: input.answers || [], terminal } } : {}),
  })
  for (const question of snapshot.clarificationQuestions || []) {
    const card = liveForm && question.wait_id === liveForm.wait_id
      ? { runnerId: row.runner_id, waitId: liveForm.wait_id!, targetExecutionId: liveForm.target_execution_id,
          form: liveForm.form!, terminal: false }
      : undefined
    // Runner 的提问摘要取标题或首题的前缀。等候卡片已显示原文，卡片移除后保留历史摘要。
    const formSummary = card && (card.form.title || card.form.questions[0]?.prompt)
    additions.push({ ...common, role:'assistant',messageId:question.message_id,
      content:formSummary?.startsWith(question.text) ? '' : question.text,timestamp:time(question.created_at,accepted),
      ...(card ? { questionCard: card } : {}) })
    for (const input of inputs.filter(item => item.wait_id===question.wait_id)) {
      additions.push(inputMessage(input))
    }
  }
  for (const input of inputs) {
    if (!additions.some(item => item.messageId===input.message_id)) additions.push(inputMessage(input))
  }
  const messages: ChatMessage[] = [
    { ...common, role: 'user', messageId: snapshot.input?.message_id || row.runner_id + ':user',
      content: snapshot.input?.text || '', attachments: snapshot.input?.attachments, timestamp: accepted },
    ...additions,
  ]
  if (row.status === 'failed' && !automatic) {
    const input = [...messages].reverse().find(message => message.role === 'user')
    if (input) {
      const errorCode = row.result?.error_code || 'EXECUTION_FAILED'
      input.runnerFailure = { message: i18n.global.t('chat.runner.failedRetry', { code: errorCode }) }
      console.log('前端日志：任务执行失败', {
        runner_id: row.runner_id, error_code: errorCode,
        result_status: row.result?.status, session_id: row.session?.session_id,
      })
    }
  }
  const output = row.result?.output ?? snapshot.output ?? ''
  const stage = terminal ? row.status
    : row.cancel_requested ? 'stopping'
    : row.pause_requested && row.status !== 'paused' ? 'pausing'
    : row.resume_requested ? 'resuming'
    : automatic && row.status !== 'finalizing' ? 'recovering' : row.status
  const draft = stage === 'running' && !row.result && snapshot.draft_output
  const assistant: ChatMessage = { ...common, role: 'assistant', messageId: row.runner_id + (row.execution_mode === 'continuous' || snapshot.history_version === 1 ? ':final' : ':assistant'),
      content: automatic && row.status === 'failed' && !output.trim() ? i18n.global.t('chat.runner.notFinishedFinal') : output, timestamp: finished,
      ...details, images, cancelled: row.status === 'cancelled',
      runnerStage: stage, runnerAcceptedAt: time(row.accepted_at, NaN), runnerFinishedAt: time(row.finished_at, NaN),
      ...(draft ? { draftOutput: (row.execution_mode === 'continuous' ? '' : output) + draft } : {}),
      runnerActive: !terminal }
  // 失败详情归到用户消息；已有回复/产物仍保留，不制造空白最终回复框。
  if (row.status !== 'failed' || assistant.content.trim() || images.length
      || details.downloadableFiles?.length) messages.push(assistant)
  return messages
}

/** Only explicit retry links and completed facts can retire a failed input. */
export function visibleFailedMessages(messages: ChatMessage[], rows: RunnerView[], preferences: FailedMessageUI): ChatMessage[] {
  const succeeded = new Set(rows.filter(row => row.status === 'completed').map(row => row.client_request_id))
  const replaced = new Set<string>()
  const sources = new Map(rows.filter(row => row.status === 'failed').map(row => [row.runner_id, row]))
  // Propagate success through a chain of failed retries; identical text is never identity.
  let changed = true
  while (changed) {
    changed = false
    for (const [requestId, sourceId] of Object.entries(preferences.retry_sources || {})) {
      const source = sources.get(sourceId)
      if (!source || replaced.has(sourceId) || !succeeded.has(requestId)) continue
      replaced.add(sourceId)
      succeeded.add(source.client_request_id)
      changed = true
    }
  }
  return messages.filter(message => !message.runnerFailure || !message.runnerId
    || !(preferences.hidden_failed?.[message.runnerId] || replaced.has(message.runnerId)))
}

/** Display times never reorder a turn. Stable runner IDs replace optimistic/history copies. */
export function mergeRunnerMessages(history: ChatMessage[], rows: RunnerView[]): ChatMessage[] {
  const groups: { id: string; order?: number; messages: ChatMessage[] }[] = []
  const byId = new Map<string, typeof groups[number]>()
  for (const message of history) {
    const id = message.runnerId || (message.clientRequestId ? 'request:' + message.clientRequestId : message.messageId)
    // Legacy/optimistic messages without an identity keep their existing order.
    const key = id || 'legacy:' + groups.length
    let group = byId.get(key)
    if (!group) { group = { id: key, order: message.queueOrder, messages: [] }; groups.push(group); byId.set(key, group) }
    if (!group.messages.some(item => item.messageId && item.messageId===message.messageId)) group.messages.push(message)
  }
  for (const row of [...rows].sort((a, b) => a.queue_order - b.queue_order)) {
    let group = byId.get(row.runner_id) || byId.get('request:' + row.client_request_id)
    const projected = runnerMessages(row)
    if (group) {
      // History's physical message ID stays authoritative after finalization.
      for (const message of projected) {
        const persisted = group.messages.find(item => item.messageId===message.messageId)
          || (row.execution_mode !== 'continuous' && row.snapshot.history_version !== 1 && message.messageId===row.runner_id+':assistant'
            ? [...group.messages].reverse().find(item => item.role==='assistant' && !item.messageId?.startsWith('wait_')) : undefined)
        if (persisted?.messageId && !persisted.messageId.startsWith('request:')) {
          message.messageId = persisted.messageId
          if (persisted.runnerHistory) message.runnerHistory = true
        }
      }
      // Continuous checkpoints retain a recent window; closed messages remain
      // authoritative in chat history and must survive each snapshot refresh.
      const archived = group.messages.filter(message =>
        (message.messageId?.startsWith(row.runner_id + ':history:')
          || message.runnerHistory && message.role === 'user' && message.messageId?.startsWith('control_'))
        && !projected.some(item => item.messageId === message.messageId))
      group.messages = [projected[0]!, ...archived, ...projected.slice(1)]; group.id = row.runner_id; group.order = row.queue_order
    } else {
      group = { id: row.runner_id, order: row.queue_order, messages: projected }
      const before = groups.findIndex(item => item.order !== undefined && item.order > row.queue_order)
      if (before >= 0) groups.splice(before, 0, group)
      else groups.push(group)
    }
    byId.set(row.runner_id, group)
  }
  // Existing history may have loaded between two queued accepts. Reorder known
  // runner groups by queue_order, leaving legacy group positions intact.
  const ordered = groups.filter(group => group.order !== undefined).sort((a, b) => a.order! - b.order!)
  let index = 0
  return groups.flatMap(group => group.order === undefined ? group.messages : ordered[index++].messages)
}
