/**
 * en 错误码文案（与 zh-CN/errors.ts key 一一对应，CI 校验差集）
 */

export default {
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
  document_too_large: 'Document is too large; please split it into multiple smaller documents',
  document_ingest_in_progress: 'An identical file is being processed; please do not upload it again — it will appear in the document list automatically when done',
  document_duplicate_exists: 'An identical file already exists in the knowledge base; please do not upload it again — delete the existing document first if you need to update it',
  upload_failed: 'File upload failed, please try again later',
  download_failed: 'File download failed, please try again later',
}
