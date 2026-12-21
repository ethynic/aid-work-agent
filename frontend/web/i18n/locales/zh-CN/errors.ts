/**
 * zh-CN 错误码文案（key 与后端 src/saas/models/enums.py ErrorCode 对应；
 * 展示链见 i18n/errorCodes.ts——优先按 code 取文案，无映射展示后端 error 原文）
 */

export default {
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
  document_too_large: '文档内容过大，请拆分为多个文档分批上传',
  document_ingest_in_progress: '相同文件正在处理中，请勿重复上传；完成后将自动出现在文档列表',
  document_duplicate_exists: '相同文件已存在于知识库，请勿重复上传；如需更新内容请先删除原文档',
  upload_failed: '文件上传失败，请稍后重试',
  download_failed: '文件下载失败，请稍后重试',
}
