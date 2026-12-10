/**
 * zh-CN 错误码文案（key 与后端 src/saas/models/enums.py ErrorCode 对应；
 * 展示链见 i18n/errorCodes.ts——优先按 code 取文案，无映射展示后端 error 原文）
 */

export default {
  xhs_radar_date_filter_unavailable: "请更新小红书插件后按发布时间扫描。",
  device_not_selected: "请在本地工具中重新选择该批次的设备。",
  device_offline: "请在所选设备上启动 Runtime。",
  device_operation_unresolved: "设备有待核对的操作，请检查本地工具。",
  xhs_radar_plugin_unavailable: "所选设备需要已验签的小红书读取插件。",
  xhs_radar_plugin_changed: "设备上的插件已变化，请提交新批次。",
  xhs_batch_request_conflict: "请求已用于另一份扫描清单。",
  xhs_batch_not_found: "未找到小红书线索记录。",
  auth_expired: '登录已过期，请重新登录',
  unauthorized: '未登录或登录已过期',
  forbidden: '无权执行此操作',
  tenant_suspended: '租户已停用，请联系管理员',
  insufficient_credit: '积分余额不足，请充值后重试',
  not_found: '资源不存在',
  invalid_params: '请求参数不正确',
  rate_limited: '操作过于频繁，请稍后重试',
  internal_error: '服务器内部错误，请稍后重试',
  file_too_large: '文件大小超出限制',
  upload_failed: '文件上传失败，请稍后重试',
  download_failed: '文件下载失败，请稍后重试',
}
