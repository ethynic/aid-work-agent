/**
 * en 错误码文案（与 zh-CN/errors.ts key 一一对应，CI 校验差集）
 */

export default {
  xhs_radar_date_filter_unavailable: "Update the Xiaohongshu plugin to scan by publication date.",
  device_not_selected: "Select the original device for this scan in Local Tools.",
  device_offline: "Start Runtime on the selected device.",
  device_operation_unresolved: "An action on this device needs review. Check Local Tools.",
  xhs_radar_plugin_unavailable: "Enable a verified Xiaohongshu reading plugin on the selected device.",
  xhs_radar_plugin_changed: "The plugin has changed. Start a new scan.",
  xhs_batch_request_conflict: "This request ID already belongs to a different scan.",
  xhs_batch_not_found: "Xiaohongshu handoff record not found.",
  auth_expired: 'Session expired, please sign in again',
  unauthorized: 'Not logged in or session expired',
  forbidden: 'You do not have permission to perform this action',
  tenant_suspended: 'Your tenant has been suspended, please contact the administrator',
  insufficient_credit: 'Insufficient credit balance, please top up and try again',
  not_found: 'Resource not found',
  invalid_params: 'Invalid request parameters',
  rate_limited: 'Too many requests, please try again later',
  internal_error: 'Internal server error, please try again later',
  file_too_large: 'File exceeds the size limit',
  upload_failed: 'File upload failed, please try again later',
  download_failed: 'File download failed, please try again later',
}
