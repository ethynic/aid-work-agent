/**
 * 积分余额检查 composable（续费提醒）
 *
 * 提供 `checkCreditBeforeAction(action)` 在关键动作前检查余额：
 * - 余额 ≤ 0：toast.error 阻断动作（sendMessage / newSession 均阻断），login 仅提醒不阻断
 * - 待续费（renewal_pending，余额不足 7 天用量）：toast.success 提醒续费，当天只提醒一次（localStorage 去重）
 * - 余额充足：放行
 *
 * 三入口调用：
 * 1. 登录成功后（useTenantAuth.setLogin）：action='login'，仅提醒不阻断
 * 2. 新会话创建（useSession.createNewSession）：action='newSession'，余额 ≤ 0 阻断创建
 * 3. 发送消息前（useAgent.sendMessage）：action='sendMessage'，余额 ≤ 0 阻断
 */

import { useToast } from 'vue-toastification'
import i18n from '@/i18n'
import { getTenantBalance, type BalanceInfo } from '@/api/billing'
import { useTenantAuth } from './useTenantAuth'

// 当天提醒去重 key 前缀，完整 key: `credit_low_warn_{tenantId}_{userId}_{YYYY-MM-DD}`（含租户，避免平台管理员跨租户互斥）
const LOW_WARN_KEY_PREFIX = 'credit_low_warn_'

export type CreditCheckAction = 'login' | 'newSession' | 'sendMessage'

export interface CreditCheckResult {
  /** 是否允许动作继续执行（true=放行，false=阻断） */
  allowed: boolean
  /** 余额信息（获取失败时为 null） */
  balance: BalanceInfo | null
  /** 阻断/提醒的原因，便于调试 */
  reason?: string
}

function getTodayKey(tenantId: string, userId: string): string {
  const now = new Date()
  const ymd = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  return `${LOW_WARN_KEY_PREFIX}${tenantId}_${userId}_${ymd}`
}

function hasWarnedToday(tenantId: string, userId: string): boolean {
  try {
    return localStorage.getItem(getTodayKey(tenantId, userId)) === '1'
  } catch {
    return false
  }
}

function markWarnedToday(tenantId: string, userId: string): void {
  try {
    localStorage.setItem(getTodayKey(tenantId, userId), '1')
  } catch {
    // localStorage 不可用时静默失败，不影响主流程
  }
}

export function useCreditCheck() {
  const toast = useToast()
  const { admin, tenant, privateCloud, getCurrentTenantId } = useTenantAuth()

  /**
   * 在关键动作前检查积分余额
   *
   * 行为约定：
   * - 平台管理员：跳过检查（无租户属性），返回 { allowed: true, reason: 'platform_admin_skipped' }
   * - 余额 ≤ 0：
   *   - sendMessage / newSession：toast.error 阻断，返回 { allowed: false }
   *   - login：toast.error 提醒，返回 { allowed: true }（不阻断登录本身）
   * - 待续费（renewal_pending，余额不足 7 天用量）：toast.success 提醒续费（当天仅一次），返回 { allowed: true }
   * - 余额充足：静默放行
   * - 余额获取失败：静默放行（不阻塞用户），返回 { allowed: true, balance: null }
   *
   * @param action 触发场景，决定余额 ≤ 0 时是否真正阻断
   */
  async function checkCreditBeforeAction(action: CreditCheckAction): Promise<CreditCheckResult> {
    // 私有云部署：无积分概念（余额恒为 0），全部跳过，避免余额耗尽阻断对话
    if (privateCloud.value) {
      return { allowed: true, balance: null, reason: 'private_cloud_skipped' }
    }

    // 平台管理员仅在无租户上下文时跳过（如 /portal 平台管理后台）；
    // 在租户前台 /t/{tenant_id} 代管场景下，X-Tenant-Id 已注入，需继续检查对应租户余额
    if (admin.value?.role === 'platform_admin' && !getCurrentTenantId()) {
      return { allowed: true, balance: null, reason: 'platform_admin_skipped' }
    }

    let balance: BalanceInfo | null = null
    try {
      const res = await getTenantBalance()
      if (res.success && res.balance) {
        balance = res.balance
      } else {
        // 余额接口失败：不阻塞用户主流程
        return { allowed: true, balance: null, reason: 'balance_api_failed' }
      }
    } catch (e: any) {
      console.warn('[useCreditCheck] 获取余额失败:', e)
      return { allowed: true, balance: null, reason: 'balance_api_error' }
    }

    const creditBalance = balance.credit_balance ?? 0
    const userId = admin.value?.user_id || 'anonymous'
    const tenantId = tenant.value?.tenant_id || 'unknown'

    // 余额耗尽：sendMessage / newSession 阻断，login 仅提醒
    if (creditBalance <= 0) {
      // 组合式函数外的 toast 场景经 i18n.global 取词（B10 notifications/api.ts 先例）
      const blockMsg = i18n.global.t('saasTenant.credit.blocked')
      if (action === 'sendMessage' || action === 'newSession') {
        toast.error(blockMsg)
        return { allowed: false, balance, reason: 'no_credit_blocked' }
      }
      // login 仅提醒，不阻断（避免用户连登录都进不去）
      toast.error(blockMsg)
      return { allowed: true, balance, reason: 'no_credit_warned' }
    }

    // 待续费提醒（余额不足 7 天用量）：提示续费，当天按租户+用户去重
    if (balance.renewal_pending) {
      if (!hasWarnedToday(tenantId, userId)) {
        const estimatedDays = balance.estimated_days_left ?? -1
        const daysText = estimatedDays < 0
          ? i18n.global.t('saasTenant.credit.noData')
          : i18n.global.t('saasTenant.credit.days', { n: estimatedDays })
        toast.success(i18n.global.t('saasTenant.credit.renewalPending', { days: daysText }))
        markWarnedToday(tenantId, userId)
      }
      return { allowed: true, balance, reason: 'renewal_pending_warned' }
    }

    return { allowed: true, balance, reason: 'ok' }
  }

  return {
    checkCreditBeforeAction,
  }
}
