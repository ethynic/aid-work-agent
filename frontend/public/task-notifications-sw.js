/* Web-only push worker: no fetch handler, API calls, tokens, or background tasks. */
const DB = 'task-notifications-v1'
const SHARE_PATH = /^\/share\/task-result\/[A-Za-z0-9_-]{1,160}$/
function bindingStore(write, value) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1)
    request.onupgradeneeded = () => request.result.createObjectStore('state')
    request.onerror = () => reject(request.error)
    request.onsuccess = () => {
      const db = request.result
      const tx = db.transaction('state', write ? 'readwrite' : 'readonly')
      const store = tx.objectStore('state')
      const query = write ? store.put(value, 'binding') : store.get('binding')
      tx.oncomplete = () => { db.close(); resolve(query.result) }
      tx.onerror = () => { db.close(); reject(tx.error) }
      tx.onabort = () => { db.close(); reject(tx.error) }
    }
  })
}
self.addEventListener('message', event => {
  if (event.data?.type !== 'notification-binding') return
  const value = event.data.binding
  const binding = value && typeof value.installation_ref === 'string' && Number.isSafeInteger(value.binding_version)
    ? { installation_ref: value.installation_ref, binding_version: value.binding_version, tenant_id: value.tenant_id || null } : null
  event.waitUntil(bindingStore(true, binding).then(() => event.ports[0]?.postMessage({ ok: true })).catch(() => event.ports[0]?.postMessage({ ok: false })))
})
self.addEventListener('push', event => {
  event.waitUntil((async () => {
    let payload
    try { payload = event.data?.json() } catch { return }
    if (!payload || payload.schema_version !== 1 || !/^[a-zA-Z0-9_-]{1,160}$/.test(payload.notification_ref || '') ||
      !['completed', 'failed', 'test', 'waiting_input', 'manual_rejected', 'paused', 'needs_action'].includes(payload.event_kind) || !Number.isFinite(payload.expiry) || payload.expiry <= Date.now() / 1000) return
    const binding = await bindingStore(false)
    if (!binding || binding.installation_ref !== payload.installation_ref || binding.binding_version !== payload.binding_version) return
    const clean = value => String(value || '').replace(/[\u0000-\u001f\u007f-\u009f]/g, '').trim()
    const sessionTitle = clean(payload.session_title).slice(0, 80) || '未命名会话'
    const shareUrl = ['completed', 'failed'].includes(payload.event_kind)
      && typeof payload.share_url === 'string' && SHARE_PATH.test(payload.share_url) ? payload.share_url : null
    const batchOutcome = ({ succeeded: '已完成', partial: '部分完成', failed: '执行失败' })[payload.weixin_batch_status]
    // 旧拼装逻辑：仅作为老 payload（无 title/body 字段）的回落
    const legacyTitle = typeof batchOutcome === 'string' ? `${sessionTitle} · ${batchOutcome}`
      : payload.event_kind === 'test' ? '浏览器通知测试'
      : payload.event_kind === 'waiting_input' ? `${sessionTitle}等待你的回答`
      : payload.event_kind === 'manual_rejected' ? `${sessionTitle}手动执行未成功`
      : payload.event_kind === 'paused' ? `${sessionTitle}已自动暂停`
      : payload.event_kind === 'needs_action' ? `${sessionTitle}需要处理`
      : `${sessionTitle}相关任务${payload.event_kind === 'completed' ? '已完成' : '执行失败'}`
    const legacyBody = payload.event_kind === 'test' ? '本浏览器已可以接收任务提醒。'
      : payload.event_kind === 'waiting_input' ? '点击查看待回答的问题'
      : payload.event_kind === 'manual_rejected' ? '点击查看失败原因，可在任务视图重试'
      : payload.event_kind === 'paused' ? '点击查看暂停原因，处理后可恢复'
      : payload.event_kind === 'needs_action' ? '点击查看需要处理的事项，处理后自动继续'
      : '点击查看结果或详情'
    // 服务端已按接收人语言本地化 title/body（i18n）；老 payload 缺字段回落旧拼装
    const title = clean(payload.title).slice(0, 120) || legacyTitle
    const body = clean(payload.body).slice(0, 300) || legacyBody
    await self.registration.showNotification(title, {
      body,
      icon: '/favicon.ico', tag: payload.notification_ref, renotify: false,
      data: { ref: payload.notification_ref, tenant: binding.tenant_id,
        ...(shareUrl ? { share_url: shareUrl } : {}) },
    })
  })())
})
self.addEventListener('notificationclick', event => {
  event.notification.close()
  const data = event.notification.data || {}
  if (!/^[a-zA-Z0-9_-]{1,160}$/.test(data.ref || '')) return
  const query = new URLSearchParams({ ref: data.ref })
  if (typeof data.tenant === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(data.tenant)) query.set('tenant', data.tenant)
  const url = new URL(typeof data.share_url === 'string' && SHARE_PATH.test(data.share_url)
    ? data.share_url : `/notification?${query}`, self.location.origin).href
  event.waitUntil(self.clients.openWindow(url))
})
