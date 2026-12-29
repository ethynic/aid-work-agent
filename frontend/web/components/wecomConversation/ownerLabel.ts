/**
 * 企微工作区管理员全租户只读视图的属主标注工具。
 *
 * 后端将四个页签的 12 个 GET 接口对租户管理员（含带 X-Tenant-Id 的平台管理员）
 * 放开为全租户只读并返回 user_id/owner_name；写接口仍限本人（对他人资源 404），
 * 因此非本人行的操作按钮在前端同步隐藏。
 */
import type { TenantAdmin } from '@/composables/useTenantAuth'

/** 行数据至少带 user_id 与可选 owner_name（列表/详情/报告/执行记录均返回）。 */
export interface OwnerRow {
  user_id?: string | null
  owner_name?: string | null
}

/** 租户管理员可只读查看全租户数据；平台管理员带 X-Tenant-Id 代管时同样放开。 */
export function canSeeAllTenant(admin: TenantAdmin | null): boolean {
  return !!admin && (admin.role === 'tenant_admin' || admin.role === 'platform_admin')
}

export function isOwnRow(row: OwnerRow, admin: TenantAdmin | null): boolean {
  return !!admin && String(row.user_id) === String(admin.user_id)
}

/** 属主显示文案：本人显示「我」，否则显示属主名（缺省回落 user_id）。 */
export function ownerText(row: OwnerRow, admin: TenantAdmin | null, t: (key: string) => string): string {
  if (isOwnRow(row, admin)) return t('wecom.common.ownerSelf')
  return row.owner_name || row.user_id || '—'
}
