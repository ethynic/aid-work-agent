/**
 * 本地工具设备管理 API
 *
 * 对应后端 src/local_tools/api.py 的 Web 用户 API：
 *   POST   /api/local-tools/pairing-tickets        生成一次性配对码（5 分钟有效）
 *   GET    /api/local-tools/devices                当前用户设备列表
 *   POST   /api/local-tools/devices/{id}/select    选定当前设备（单选）
 *   POST   /api/local-tools/devices/{id}/replacement-ticket 指定旧设备替换配对码
 *   DELETE /api/local-tools/devices/{id}           撤销设备
 *
 * 错误处理：后端错误响应为 HTTP 状态码 + FastAPI detail（{detail: {error, debug}}），
 * 统一解析为中文 Error 抛出，页面层用 alert 展示。
 */

import { getAuthHeader } from './auth'

const API_BASE = `${import.meta.env.VITE_API_BASE_URL || '/api'}/local-tools`

/**
 * 设备视图（对齐后端 GET /devices 返回字段）
 * 注意：后端主键字段名为 device_id（非 id），列表视图不含 manifest_digest
 */
export interface LocalToolDevice {
  device_id: string
  name: string | null
  platform: string | null
  runtime_version: string | null
  runtime_product_version?: string
  capabilities?: Record<string, any> | null
  selected: boolean
  status: string | null
  online: boolean
  /** 设备 Runtime 是否支持实时画面；旧服务端没有该字段（视为不支持），listDevices 会补齐为布尔值 */
  screen_stream?: boolean
  last_seen_at: string | null
  created_at: string | null
}

export interface PairingTicket {
  code: string
  expires_at: string
  replacement_device_id?: string
}

/**
 * 解析后端错误响应并抛出中文错误
 * 兼容两种结构：FastAPI HTTPException 的 {detail: {error}} 与业务层的 {success: false, error}
 */
async function throwApiError(res: Response, fallback: string): Promise<never> {
  let message = fallback
  try {
    const body = await res.json()
    const detail = body?.detail
    if (detail && typeof detail === 'object' && detail.error) {
      message = detail.error
    } else if (typeof detail === 'string') {
      message = detail
    } else if (body?.error) {
      message = body.error
    }
  } catch {
    // 响应体非 JSON 时使用兜底文案
  }
  throw new Error(message)
}

/** 校验成功响应（res.ok 且 body.success !== false），失败则抛中文错误 */
async function ensureSuccess(res: Response, fallback: string): Promise<any> {
  if (!res.ok) {
    await throwApiError(res, fallback)
  }
  const body = await res.json()
  if (body && body.success === false) {
    throw new Error(body.error || fallback)
  }
  return body
}

/**
 * 查询当前用户的本地工具设备列表
 */
export async function listDevices(): Promise<LocalToolDevice[]> {
  const res = await fetch(`${API_BASE}/devices`, {
    headers: { ...getAuthHeader() }
  })
  const body = await ensureSuccess(res, '查询设备列表失败，请稍后重试')
  // screen_stream 是新增字段：旧服务端不返回，缺省按不支持处理
  return (body.devices || []).map((device: Record<string, any>) => ({
    ...device,
    screen_stream: device?.screen_stream === true,
  }))
}

export type XiaohongshuAction = 'login' | 'open'
export interface XiaohongshuDevice {
  status: 'no_device' | 'offline' | 'missing_plugin' | 'ready'
  device: { device_id: string; name: string | null } | null
}

export async function getXiaohongshuDevice(signal: AbortSignal): Promise<XiaohongshuDevice> {
  const res = await fetch(`${API_BASE}/xiaohongshu/device`, { headers: getAuthHeader(), signal })
  return ensureSuccess(res, '无法查询小红书设备，请刷新后重试')
}

export async function startXiaohongshuAction(action: XiaohongshuAction, deviceId: string, signal: AbortSignal): Promise<string> {
  const res = await fetch(`${API_BASE}/xiaohongshu/actions`, {
    method: 'POST', headers: { ...getAuthHeader(), 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, device_id: deviceId }), signal,
  })
  return (await ensureSuccess(res, '无法启动小红书操作')).action_id
}

export type XiaohongshuActionResult =
  | { status: 'pending' | 'qr_ready' | 'opened' }
  | { status: 'failed'; code: string }

export async function getXiaohongshuAction(id: string, signal: AbortSignal): Promise<XiaohongshuActionResult> {
  const res = await fetch(`${API_BASE}/xiaohongshu/actions/${encodeURIComponent(id)}`, { headers: getAuthHeader(), signal })
  return ensureSuccess(res, '无法确认本机操作结果，请检查 Chrome 窗口')
}

/**
 * 生成一次性配对码（明文仅此一次返回，5 分钟有效）
 */
export async function createPairingTicket(): Promise<PairingTicket> {
  const res = await fetch(`${API_BASE}/pairing-tickets`, {
    method: 'POST',
    headers: { ...getAuthHeader() }
  })
  const body = await ensureSuccess(res, '创建配对码失败，请稍后重试')
  return { code: body.code, expires_at: body.expires_at }
}

/** Logged-in user authorizes one specific old device; no device token exposed. */
export async function createReplacementPairingTicket(deviceId: string): Promise<PairingTicket> {
  const res = await fetch(`${API_BASE}/devices/${encodeURIComponent(deviceId)}/replacement-ticket`, {
    method: 'POST', headers: { ...getAuthHeader() }
  })
  if (res.status === 404) {
    let code: unknown
    try { code = (await res.clone().json())?.detail?.code } catch { /* Fixed fallback. */ }
    if (code !== 'REPLACEMENT_TARGET_NOT_FOUND') throw new Error('服务端暂不支持设备替换，请管理员更新服务后重试；普通配对仍可使用')
  }
  const body = await ensureSuccess(res, '创建设备替换配对码失败，请稍后重试')
  if (body?.success !== true || body.replacement_device_id !== deviceId
    || typeof body.code !== 'string' || !/^[A-Z2-9]{8}$/.test(body.code)
    || typeof body.expires_at !== 'string' || !Number.isFinite(Date.parse(body.expires_at))) {
    throw new Error('设备替换配对码响应无法核验，请更新服务后重试')
  }
  return { code: body.code, expires_at: body.expires_at, replacement_device_id: deviceId }
}

/**
 * 选定当前设备（单选，新选定会取消其他设备的选定状态）
 */
export async function selectDevice(deviceId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/devices/${encodeURIComponent(deviceId)}/select`, {
    method: 'POST',
    headers: { ...getAuthHeader() }
  })
  await ensureSuccess(res, '选定设备失败，请稍后重试')
}

/**
 * 撤销（解绑）设备，设备 token 立即失效
 */
export async function revokeDevice(deviceId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/devices/${encodeURIComponent(deviceId)}`, {
    method: 'DELETE',
    headers: { ...getAuthHeader() }
  })
  await ensureSuccess(res, '解绑设备失败，请稍后重试')
}

export interface WeixinSummaryRun {
  id: string
  state: string
  business_date: string
  target_name?: string
  summary?: string | null
  message_count?: number
  partial?: boolean
  error_code?: string
}

export async function createWeixinSummary(targetName: string, deviceId: string, signal: AbortSignal): Promise<WeixinSummaryRun> {
  const res = await fetch(`${API_BASE}/weixin-summary/runs`, {
    method: 'POST',
    headers: { ...getAuthHeader(), 'Content-Type': 'application/json' },
    body: JSON.stringify({ target_name: targetName, device_id: deviceId, confirmed: true }),
    signal,
  })
  return ensureSuccess(res, '提交微信总结失败，请稍后重试')
}

export async function getWeixinSummary(id: string, signal: AbortSignal): Promise<WeixinSummaryRun> {
  const res = await fetch(`${API_BASE}/weixin-summary/runs/${encodeURIComponent(id)}`, {
    headers: { ...getAuthHeader() },
    signal,
  })
  return ensureSuccess(res, '查看微信总结失败，请稍后刷新')
}
