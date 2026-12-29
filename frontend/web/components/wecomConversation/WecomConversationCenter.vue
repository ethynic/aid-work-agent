<template>
  <div :class="embedded ? 'h-full' : 'h-screen'" class="flex flex-col bg-canvas">
    <AppHeader
      :title="$t('wecom.center.title')"
      :is-logged-in="effectiveIsLoggedIn"
      :user="effectiveUser"
      @toggle-sidebar="handleToggleSidebar"
      @logout="handleLogout"
    >
      <template #menu-items="{ closeMenu }">
        <button v-if="!embedded" class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="goDaily(); closeMenu()">
          {{ $t('wecom.center.dailyWorkspace') }}
        </button>
        <button v-if="!embedded" class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="goProxy(); closeMenu()">
          {{ $t('wecom.center.proxyTasks') }}
        </button>
        <button class="w-full text-left px-4 py-2 text-sm text-default hover:bg-surface-hover" @click="refreshAll(); closeMenu()">
          {{ $t('wecom.common.refresh') }}
        </button>
      </template>
    </AppHeader>

    <main class="flex-1 min-h-0 flex flex-col md:flex-row overflow-hidden">
      <!-- 左：记录范围会话列表（自动纳入；无人工开关） -->
      <aside class="max-h-[35%] min-h-0 md:max-h-none md:w-72 lg:w-96 md:shrink-0 border-b md:border-b-0 md:border-r border-default bg-surface flex flex-col">
        <div class="p-3 border-b border-default">
          <p class="text-xs text-muted leading-relaxed">
            {{ $t('wecom.center.autoRecordHint') }}
          </p>
        </div>
        <div class="flex-1 overflow-y-auto" data-testid="conversation-list">
          <p v-if="!conversations.length && !loadingConversations" class="p-4 text-sm text-muted">
            {{ $t('wecom.center.emptyConversations') }}
          </p>
          <button
            v-for="item in conversations"
            :key="item.id"
            class="w-full text-left px-4 py-3 flex items-center gap-3 border-b border-b-default border-l-4"
            :class="item.id === selectedId ? 'bg-primary-50 border-l-primary-500' : 'border-l-transparent hover:bg-surface-hover'"
            :aria-current="item.id === selectedId ? 'true' : undefined"
            @click="selectConversation(item)"
          >
            <span
              class="w-10 h-10 shrink-0 rounded-full flex items-center justify-center text-sm font-medium"
              :class="item.kind === 'group' ? 'bg-primary-100 text-primary-700' : 'bg-success-100 text-success-700'"
            >{{ avatarText(item) }}</span>
            <span class="flex-1 min-w-0">
              <span class="flex items-center gap-1.5">
                <span class="text-sm font-medium text-default truncate">{{ item.name || $t('wecom.common.unnamedSession') }}</span>
              </span>
              <span class="block text-xs text-muted mt-0.5 truncate">
                {{ item.kind === 'group' ? $t('wecom.common.group') : $t('wecom.common.single') }} · {{ syncLabel(item) }}<template v-if="adminSeesAll"> · {{ $t('wecom.common.owner') }} {{ ownerText(item, tenantAdmin, t) }}</template>
              </span>
            </span>
          </button>
        </div>
      </aside>

      <!-- 右：聊天时间线（与列表同页；进入定位最新，向上滚动加载） -->
      <section class="flex-1 flex flex-col min-h-0 min-w-0">
        <div class="px-4 py-3 border-b border-default bg-surface flex items-center gap-3">
          <span
            v-if="selected"
            aria-hidden="true"
            class="w-10 h-10 shrink-0 rounded-full flex items-center justify-center text-sm font-medium"
            :class="selected.kind === 'group' ? 'bg-primary-100 text-primary-700' : 'bg-success-100 text-success-700'"
          >{{ avatarText(selected) }}</span>
          <div class="flex-1 min-w-0">
            <div class="flex items-center flex-wrap gap-x-2 gap-y-0.5">
              <h2 class="min-w-0 truncate text-base font-medium text-default m-0">{{ selected ? selected.name || $t('wecom.common.unnamedSession') : $t('wecom.center.pickConversation') }}</h2>
              <BaseBadge v-if="selected" intent="neutral">{{ selected.kind === 'group' ? $t('wecom.common.group') : $t('wecom.common.single') }} · {{ selected.timezone }}</BaseBadge>
            </div>
            <p v-if="selected" class="text-xs text-muted truncate">
              {{ $t('wecom.center.accountLabel') }} {{ shortAccount(selected) }}<template v-if="selected.device_id"> · {{ $t('wecom.center.deviceLabel') }} {{ shortDevice(selected) }}</template>
            </p>
          </div>
          <BaseButton class="shrink-0" size="sm" intent="secondary" :disabled="!selected" @click="reloadMessages()">{{ $t('wecom.center.refreshCurrent') }}</BaseButton>
        </div>

        <div
          ref="timelineEl"
          class="flex-1 overflow-y-auto p-4 space-y-4"
          data-testid="message-timeline"
          @scroll="onScroll"
        >
          <p v-if="reachedBrowseLimit" class="text-xs text-muted text-center">
            {{ $t('wecom.center.browseLimit', { limit: BROWSE_LIMIT }) }}
          </p>
          <p v-if="locateHint" class="text-xs text-warning-700 text-center">{{ locateHint }}</p>
          <p v-if="!selected" class="text-sm text-muted text-center mt-10">{{ $t('wecom.center.pickHint') }}</p>
          <p v-else-if="loadingMessages && !messages.length" class="text-sm text-muted text-center mt-10">{{ $t('wecom.center.loading') }}</p>
          <p v-else-if="!messages.length" class="text-sm text-muted text-center mt-10">{{ $t('wecom.center.emptyMessages') }}</p>
          <template v-for="message in messages" :key="message.id">
            <!-- 系统/时间线事件独立呈现 -->
            <div v-if="message.sender_side === 'timeline'" class="flex justify-center">
              <span class="px-3 py-1 rounded-full bg-surface border border-default text-xs text-muted max-w-[80%] text-center">
                {{ message.text || $t('wecom.center.systemEvent') }} · {{ timeText(message) }}
              </span>
            </div>
            <!-- 普通气泡 -->
            <div v-else class="flex gap-2" :class="message.sender_side === 'self' ? 'justify-end' : 'justify-start'">
              <span v-if="message.sender_side !== 'self'" class="w-8 h-8 shrink-0 rounded-full bg-gray-100 border border-default flex items-center justify-center text-xs text-muted">{{ avatarChar(message) }}</span>
              <div
                class="max-w-[85%] md:max-w-[70%] min-w-0 flex flex-col"
                :data-source-msg-id="message.source_message_id"
                :class="[
                  message.sender_side === 'self' ? 'items-end' : 'items-start',
                  { 'ring-2 ring-primary-400 rounded-xl': message.source_message_id === highlightMsgId },
                ]"
              >
                <div class="max-w-full break-words text-xs text-muted mb-1" :class="message.sender_side === 'self' ? 'text-right' : ''">
                  <span class="font-medium">{{ displaySender(message) }}</span>
                  <span v-if="message.sender_platform === 'wechat'" class="ml-1">{{ $t('wecom.center.wechatUserSuffix') }}</span>
                  <BaseBadge v-if="message.sender_side === 'self' && message.send_origin === 'agent'" intent="info" class="ml-1">{{ $t('wecom.center.agentSent') }}</BaseBadge>
                  <BaseBadge v-else-if="message.sender_side === 'self'" intent="warning" class="ml-1">{{ $t('wecom.center.selfUnconfirmed') }}</BaseBadge>
                </div>
                <div
                  class="max-w-full px-4 py-2 rounded-2xl text-sm [overflow-wrap:anywhere] cursor-pointer"
                  :class="message.sender_side === 'self'
                    ? 'bg-primary-500 text-white rounded-br-sm'
                    : 'bg-surface border border-default text-default rounded-bl-sm shadow-sm'"
                  @click="openDetail(message)"
                >
                  <!-- 消息类型互斥链：Markdown → 图片/文件元数据占位 → 文本 → 未解析 -->
                  <div v-if="message.text_format === 'markdown' && message.text" class="markdown-body overflow-x-auto" v-html="renderMarkdown(message.text)" />
                  <div v-else-if="message.kind === 'image' || message.kind === 'file'" class="flex items-center gap-2">
                    <svg class="w-4 h-4 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6">
                      <path v-if="message.kind === 'image'" stroke-linecap="round" stroke-linejoin="round" d="M4 6a2 2 0 012-2h12a2 2 0 012 2v12a2 2 0 01-2 2H6a2 2 0 01-2-2V6zm2 10l3-3 3 3 3-3 3 3" />
                      <path v-else stroke-linecap="round" stroke-linejoin="round" d="M14 3v5h5M6 3h9l5 5v13a1 1 0 01-1 1H6a1 1 0 01-1-1V4a1 1 0 011-1z" />
                    </svg>
                    <span>{{ attachmentLabel(message) }}</span>
                  </div>
                  <span v-else-if="message.text" class="whitespace-pre-wrap">{{ message.text }}</span>
                  <span v-else class="opacity-70">{{ $t('wecom.center.unparsed') }}</span>
                </div>
                <span class="mt-1 px-1 text-xs text-muted">{{ timeText(message) }}</span>
              </div>
            </div>
          </template>
        </div>

        <div class="px-4 py-2 border-t border-default bg-surface flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs text-muted">
          <span v-if="selected">
            {{ $t('wecom.center.lastSaved', { time: selected.last_archived_at ? new Date(selected.last_archived_at).toLocaleString() : '—' }) }}
            <template v-if="logError(selected)">{{ $t('wecom.center.lastError', { error: logError(selected) }) }}</template>
          </span>
          <span>{{ $t('wecom.center.loadedStats', { loaded: loadedCount, limit: BROWSE_LIMIT, pageSize: PAGE_SIZE }) }}</span>
        </div>
      </section>
    </main>

    <!-- 消息详情 -->
    <BaseModal v-model="detailOpen" :title="$t('wecom.center.detailTitle')" size="md">
      <div v-if="detail" class="space-y-2 text-sm text-default">
        <p v-if="detail.text" class="whitespace-pre-wrap border border-default rounded-lg p-2 bg-surface">{{ detail.text }}</p>
        <dl class="grid grid-cols-[110px_1fr] gap-y-1.5 text-xs">
          <dt class="text-muted">{{ $t('wecom.center.detail.sender') }}</dt><dd>{{ detail.sender_name || $t('wecom.center.detail.nameMissing') }} {{ detail.sender_id ? `· ${detail.sender_id}` : '' }}</dd>
          <dt class="text-muted">{{ $t('wecom.center.detail.nameSource') }}</dt><dd>{{ detail.name_source || '—' }}</dd>
          <dt class="text-muted">{{ $t('wecom.center.detail.direction') }}</dt><dd>{{ sideLabel(detail.sender_side) }}</dd>
          <template v-if="detail.sender_platform === 'wechat'"><dt class="text-muted">{{ $t('wecom.center.detail.userType') }}</dt><dd>{{ $t('wecom.center.wechatUser') }}</dd></template>
          <dt class="text-muted">{{ $t('wecom.center.detail.origin') }}</dt><dd>{{ originLabel(detail) }}</dd>
          <dt class="text-muted">{{ $t('wecom.center.detail.sourceMsgId') }}</dt><dd class="break-all">{{ detail.source_message_id }}（{{ detail.source_generation }}）</dd>
          <dt class="text-muted">server_id</dt><dd class="break-all">{{ detail.server_id || '—' }}</dd>
          <dt class="text-muted">{{ $t('wecom.center.detail.sendTime') }}</dt><dd>{{ detail.sent_at ? new Date(detail.sent_at).toLocaleString() : $t('wecom.center.detail.timeMissing', { text: detail.source_time_text || '—' }) }}</dd>
          <dt class="text-muted">{{ $t('wecom.center.detail.parseTrusted') }}</dt><dd>{{ detail.parse_trusted ? $t('wecom.center.detail.trustedBody') : $t('wecom.center.detail.fallbackParse') }}</dd>
        </dl>
        <div v-if="detail.attachment_ref" class="border border-default rounded-lg p-2 text-xs">
          <p class="font-medium mb-1">{{ $t('wecom.center.attachment.metaTitle') }}</p>
          <p>{{ attachmentLabel(detail) }}</p>
          <p class="text-muted mt-1">{{ $t('wecom.center.attachment.type') }} {{ detail.attachment_ref.meta?.mime_type || '—' }} · {{ $t('wecom.center.attachment.size') }} {{ sizeText(detail) }} · {{ $t('wecom.center.attachment.status') }} {{ detail.attachment_ref.meta?.status || '—' }}</p>
        </div>
      </div>
    </BaseModal>
  </div>
</template>

<script setup lang="ts">
// 企业微信Agent 工作区内嵌模式（WecomAgentHub Tab）：根容器 h-full，页内跳转入口由统一 Tab 取代
defineProps<{ embedded?: boolean }>()

import { computed, inject, nextTick, onActivated, onDeactivated, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import AppHeader from '@/components/AppHeader.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import BaseBadge from '@/components/ui/BaseBadge.vue'
import BaseModal from '@/components/ui/BaseModal.vue'
import { renderMarkdown } from '@/utils/markdown'
import { canSeeAllTenant, ownerText } from '@/components/wecomConversation/ownerLabel'
import { useTenantAuth } from '@/composables/useTenantAuth'
import {
  listConversations, listMessages, messagePageKey,
  type WecomConversation, type WecomMessage,
} from '@/api/wecomConversation'

/** 前端浏览上限只限制页面（设计 §6.1）：每批 100 条、最多最近 1000 条。 */
const PAGE_SIZE = 100
const BROWSE_LIMIT = 1000

const { t } = useI18n()

const route = useRoute()
const router = useRouter()
const { admin: tenantAdmin, isLoggedIn: tenantIsLoggedIn, logout: tenantLogout } = useTenantAuth()
const toggleSidebarFn = inject<() => void>('toggleSidebar')
// 管理员全租户只读视图：会话项标注属主；全租户会话可超单页上限，列表分页取完
const adminSeesAll = computed(() => canSeeAllTenant(tenantAdmin.value))

const effectiveIsLoggedIn = computed(() => tenantIsLoggedIn.value)
const effectiveUser = computed(() => tenantAdmin.value ? {
  user_id: tenantAdmin.value.user_id,
  username: tenantAdmin.value.username,
  phone: tenantAdmin.value.phone,
} : null)

function handleToggleSidebar() {
  if (toggleSidebarFn) toggleSidebarFn()
}
function handleLogout() {
  tenantLogout()
}
function goDaily() {
  router.push({ name: 'tenant-wecom-daily' })
}
function goProxy() {
  router.push({ name: 'tenant-wecom-proxy' })
}

const conversations = ref<WecomConversation[]>([])
const selectedId = ref<number | null>(null)
const selected = computed(() => conversations.value.find(item => item.id === selectedId.value) ?? null)
const loadingConversations = ref(false)

const messages = ref<WecomMessage[]>([])
const loadingMessages = ref(false)
const oldest = ref<{ sent: string; id: number } | null>(null)
const detailOpen = ref(false)
const detail = ref<WecomMessage | null>(null)
const timelineEl = ref<HTMLElement | null>(null)
const loadingOlder = ref(false)
const highlightMsgId = ref<number | null>(null)
const locateHint = ref('')

/** 异步响应绑定发起时选择（评审 P2-18）：旧请求晚到不得覆盖当前内容。 */
let requestSeq = 0

const loadedCount = computed(() => messages.value.length)
const reachedBrowseLimit = computed(() => loadedCount.value >= BROWSE_LIMIT)

function avatarText(item: WecomConversation) {
  return (item.name || '?').slice(0, 1)
}
function avatarChar(message: WecomMessage) {
  return (message.sender_name || message.sender_platform || '?').slice(0, 1)
}
function displaySender(message: WecomMessage) {
  if (message.sender_side === 'self') return t('wecom.center.self')
  return message.sender_name || (message.sender_platform === 'wechat' ? t('wecom.center.wechatUser') : t('wecom.center.senderFallback'))
}
function timeText(message: WecomMessage) {
  if (message.sent_at) return new Date(message.sent_at).toLocaleString()
  return message.source_time_text || t('wecom.center.timeUnknown')
}
function sideLabel(side: string) {
  return side === 'self' ? t('wecom.center.self') : side === 'peer' ? t('wecom.center.peer') : t('wecom.center.systemSide')
}
function originLabel(message: WecomMessage) {
  if (message.sender_side !== 'self') return '—'
  return message.send_origin === 'agent' ? t('wecom.center.detail.agentOrigin') : t('wecom.center.selfUnconfirmed')
}
function syncLabel(item: WecomConversation) {
  if (!item.last_archived_at) return t('wecom.center.notSavedYet')
  return t('wecom.center.savedAt', { time: new Date(item.last_archived_at).toLocaleString() })
}
function logError(item: WecomConversation): string {
  const coverage = (item.coverage || {}) as { last_log_error?: string }
  return coverage.last_log_error || ''
}
function shortAccount(item: WecomConversation) {
  return (item.source_account_id || '').slice(-6)
}
function shortDevice(item: WecomConversation) {
  return (item.device_id || '').slice(0, 8)
}
function attachmentLabel(message: WecomMessage) {
  const meta = message.attachment_ref?.meta
  if (message.kind === 'image') return meta?.name ? t('wecom.center.attachment.image', { name: meta.name }) : t('wecom.center.attachment.imageOnly')
  if (message.kind === 'file') return meta?.name ? t('wecom.center.attachment.file', { name: meta.name }) : t('wecom.center.attachment.fileOnly')
  return t('wecom.center.attachment.fallback')
}
function sizeText(message: WecomMessage) {
  const size = message.attachment_ref?.meta?.size_bytes
  if (!size) return '—'
  return size > 1024 * 1024 ? `${(size / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round(size / 1024))}KB`
}

/** 会话列表分页拉取直到取完（单页上限 200，最多 10 页），避免全租户会话被截断。 */
const LIST_PAGE_SIZE = 200
const LIST_MAX_PAGES = 10

async function loadConversations() {
  loadingConversations.value = true
  try {
    const rows: WecomConversation[] = []
    for (let page = 0; page < LIST_MAX_PAGES; page++) {
      const value = await listConversations({ limit: LIST_PAGE_SIZE, offset: rows.length })
      const batch = value.conversations || []
      rows.push(...batch)
      if (batch.length < LIST_PAGE_SIZE) break
    }
    conversations.value = rows
    const wanted = Number(route.query.conversation)
    const initial = conversations.value.find(item => item.id === wanted) ?? conversations.value[0]
    if (initial) await selectConversation(initial, Number(route.query.msg) || null)
    appliedLocate = routeLocateKey()
  } finally {
    loadingConversations.value = false
  }
}

// 工作区用 KeepAlive 缓存本页（会话记录是默认页签）：日报证据链接带着 conversation/msg
// 切回来时组件只是重新激活，不会重新挂载，须在这里按路由参数重新定位。
// at 是证据链接每次点击带的新序号：手动切到别的会话后再点同一证据，也能重新定位；
// 经页签切回（路由不带定位参数）则保留用户手动选择的会话。
let appliedLocate = ''
let active = false

function routeLocateKey(): string {
  return `${route.query.conversation ?? ''}:${route.query.msg ?? ''}:${route.query.at ?? ''}`
}

/** 应用路由里的会话与消息定位；与上次相同则不重复加载。 */
async function applyRouteLocate() {
  const key = routeLocateKey()
  if (key === appliedLocate) return
  const wanted = Number(route.query.conversation)
  const target = conversations.value.find(item => item.id === wanted)
  if (!target) return
  appliedLocate = key
  const msgId = Number(route.query.msg) || null
  if (selectedId.value === target.id) {
    highlightMsgId.value = msgId
    if (msgId) await locateHighlight(target.id, requestSeq)
    return
  }
  await selectConversation(target, msgId)
}

async function selectConversation(item: WecomConversation, msgId: number | null = null) {
  selectedId.value = item.id
  highlightMsgId.value = msgId
  await reloadMessages()
}

async function reloadMessages() {
  if (!selected.value) return
  const seq = ++requestSeq
  const conversationId = selected.value.id
  loadingMessages.value = true
  messages.value = []
  oldest.value = null
  locateHint.value = ''
  try {
    const page = await listMessages(conversationId, { limit: PAGE_SIZE })
    if (seq !== requestSeq || selectedId.value !== conversationId) return  // 评审 P2-18：晚到丢弃
    messages.value = [...page.messages].reverse()
    // 评审 P1-6：接口返回降序页，页尾键取实际最早项（page.messages 末位）
    oldest.value = messagePageKey(page.messages[page.messages.length - 1] ?? null)
    await nextTick()
    scrollToBottom()
    // 先解除首页加载护栏再做定位（评审二 P2-8）：locateHighlight 依赖
    // loadOlder 续页，loadOlder 的 loadingMessages 护栏会与首页加载互斥死锁。
    if (seq === requestSeq) loadingMessages.value = false
    if (highlightMsgId.value) await locateHighlight(conversationId, seq)
  } finally {
    if (seq === requestSeq) loadingMessages.value = false
  }
}

async function locateHighlight(conversationId: number, seq: number) {
  const target = highlightMsgId.value
  if (!target) return
  if (messages.value.some(message => message.source_message_id === target)) {
    scrollToMessage(target)
    return
  }
  // 在最近 1000 条范围内向上加载定位；超出范围如实提示（设计 §6.2）
  while (oldest.value && loadedCount.value < BROWSE_LIMIT
         && !messages.value.some(message => message.source_message_id === target)) {
    const progressed = await loadOlder(conversationId, seq)
    if (!progressed) break
  }
  if (seq !== requestSeq) return
  if (messages.value.some(message => message.source_message_id === target)) {
    scrollToMessage(target)
  } else {
    locateHint.value = t('wecom.center.locate.outOfRange', { id: target, limit: BROWSE_LIMIT })
  }
}

function scrollToBottom() {
  const el = timelineEl.value
  if (el) el.scrollTop = el.scrollHeight
}

function scrollToMessage(sourceMessageId: number) {
  const el = timelineEl.value
  const node = el?.querySelector(`[data-source-msg-id="${sourceMessageId}"]`)
  if (node) {
    node.scrollIntoView({ block: 'center' })
    locateHint.value = t('wecom.center.locate.found', { id: sourceMessageId })
  } else {
    locateHint.value = t('wecom.center.locate.outOfLoaded', { id: sourceMessageId })
  }
}

/** 返回是否推进了分页键；用于定位循环。 */
async function loadOlder(conversationId?: number, seq?: number): Promise<boolean> {
  const targetId = conversationId ?? selected.value?.id
  const mySeq = seq ?? requestSeq
  if (!targetId || !oldest.value || loadingOlder.value || loadingMessages.value) return false
  if (reachedBrowseLimit.value) return false
  loadingOlder.value = true
  try {
    const el = timelineEl.value
    const previousHeight = el?.scrollHeight ?? 0
    const page = await listMessages(targetId, { before: oldest.value, limit: PAGE_SIZE })
    if (mySeq !== requestSeq || selectedId.value !== targetId) return false  // 评审 P2-18
    if (!page.messages.length) return false
    messages.value = [...[...page.messages].reverse(), ...messages.value].slice(-BROWSE_LIMIT)
    // 评审 P1-6：页尾键取本页实际最早项（降序页末位），跨页不重不漏
    oldest.value = messagePageKey(page.messages[page.messages.length - 1] ?? null)
    await nextTick()
    if (el) el.scrollTop = el.scrollHeight - previousHeight
    return true
  } finally {
    loadingOlder.value = false
  }
}

function onScroll() {
  const el = timelineEl.value
  if (el && el.scrollTop < 80) loadOlder()
}

function openDetail(message: WecomMessage) {
  detail.value = message
  detailOpen.value = true
}

async function refreshAll() {
  await loadConversations()
}

onMounted(loadConversations)
onActivated(() => { active = true; void applyRouteLocate() })
onDeactivated(() => { active = false })
watch(() => [route.query.conversation, route.query.msg, route.query.at], () => { if (active) void applyRouteLocate() })
</script>
