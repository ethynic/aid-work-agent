import type { SessionTask } from '@/api/sessionTasks'
import i18n from '@/i18n'
import { getDisplayLocale } from '@/i18n'

/** 状态标签（B9 i18n 化：函数化避免模块加载期固化 locale） */
export function statusLabels(): Record<string, string> {
  const t = i18n.global.t
  return {
    draft: t('tasks.session.status.draft'),
    active: t('tasks.session.status.active'),
    paused: t('tasks.session.status.paused'),
    human_required: t('tasks.session.status.humanRequired'),
    blocked: t('tasks.session.status.blocked'),
    completed: t('tasks.session.status.completed'),
    stopped: t('tasks.session.status.stopped'),
  }
}
const phaseKeys: Record<string, string> = {
  ready: 'tasks.session.phase.ready',
  observing: 'tasks.session.phase.observing',
  decision_pending: 'tasks.session.phase.decisionPending',
  send_ready: 'tasks.session.phase.sendReady',
  executing: 'tasks.session.phase.executing',
  waiting_peer: 'tasks.session.phase.waitingPeer',
  waiting_schedule: 'tasks.session.phase.waitingSchedule',
  sync_pending: 'tasks.session.phase.syncPending',
  blocked: 'tasks.session.phase.blocked',
}
const completedReasonKeys: Record<string, string> = {
  rounds_reached: 'tasks.session.completedReason.roundsReached',
  goal_judged: 'tasks.session.completedReason.goalJudged',
  peer_confirmed: 'tasks.session.completedReason.peerConfirmed',
}
export function phaseLabel(task: SessionTask): string {
  const t = i18n.global.t
  const reason = task.blocked_reason || task.completion_reason || ''
  if (task.status === 'completed') {
    return (completedReasonKeys[reason] ? t(completedReasonKeys[reason]) : '') || t('tasks.session.completedReason.default')
  }
  if (task.status === 'stopped') {
    return /budget|cost|replies|decisions/.test(reason) ? t('tasks.session.stoppedReason.budgetExhausted')
      : /timeout|expired|deadline/.test(reason) ? t('tasks.session.stoppedReason.timeout')
      : t('tasks.session.stoppedReason.default')
  }
  if (/unknown/i.test(reason) || task.phase === 'unknown_send') return t('tasks.session.anomaly.sendUnknown')
  if (/gap|coverage/i.test(reason) || task.phase === 'observation_gap') return t('tasks.session.anomaly.observationGap')
  return task.status === 'active' ? (phaseKeys[task.phase || ''] ? t(phaseKeys[task.phase || '']) : t('tasks.session.phase.waitingDevice')) : statusLabels()[task.status] || task.status
}
export function errorMessage(error: unknown): string { return error instanceof Error ? error.message : i18n.global.t('tasks.session.requestFailed') }
export function dateLabel(value?: string): string { return value ? new Date(value).toLocaleString(getDisplayLocale()) : '—' }
