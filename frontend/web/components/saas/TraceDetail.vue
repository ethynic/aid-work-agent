<template>
  <div class="h-full flex flex-col bg-canvas">
    <div class="flex items-center gap-3 px-6 py-4 bg-white border-b border-default">
      <button @click="goBack" class="px-2 py-1 text-sm text-primary-600 hover:text-primary-700">
        &larr; {{ $t('trace.back') }}
      </button>
      <h1 class="text-lg font-bold text-default">{{ $t('trace.title') }}</h1>
      <span class="text-sm text-muted font-mono">{{ traceId }}</span>
    </div>

    <div class="flex-1 overflow-auto p-6 space-y-4">
      <div v-if="loading" class="text-center py-12 text-muted">{{ $t('common.state.loading') }}</div>
      <template v-else-if="trace">
        <!-- Runner 分段提示：历史唤醒段的 waiting 并非任务卡死 -->
        <div
          v-if="showRunnerContinuation"
          class="bg-info-50 border border-info-200 rounded-xl px-4 py-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-default"
        >
          <span v-if="runnerStatus === 'running'">
            {{ $t('trace.runnerStillRunning', { attempt: runnerAttempt ?? '-' }) }}
          </span>
          <span v-else>{{ $t('trace.runnerContinued') }}</span>
          <button
            v-for="seg in newerSegments"
            :key="seg.trace_id"
            class="px-2 py-0.5 rounded bg-info-100 text-info-700 hover:bg-info-200 text-xs font-medium whitespace-nowrap"
            @click="goSegment(seg.trace_id)"
          >
            {{ $t('trace.viewSegment', { id: seg.trace_id.split(':').pop() }) }}
            <span :class="statusClass(seg.status)" class="px-1 rounded">{{ statusLabel(seg.status) }}</span>
          </button>
        </div>
        <!-- 基本信息 -->
        <div class="bg-white rounded-xl shadow-sm border border-default p-4">
          <div :class="trace.channel_info ? 'grid grid-cols-3 gap-4 text-sm' : 'grid grid-cols-4 gap-4 text-sm'">
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelStatus') }}</span>
              <div :class="statusClass(trace.status)" class="inline-block px-2 py-0.5 rounded text-xs font-medium mt-1">
                {{ statusLabel(trace.status, trace.termination_reason) }}
              </div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelDuration') }}</span>
              <div class="text-default font-medium mt-1">{{ formatDuration(trace.duration_ms) }}</div>
            </div>
            <div>
              <span class="text-muted text-xs">Token</span>
              <div class="text-default font-medium mt-1">{{ formatTokens(trace.total_tokens) }}</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelModel') }}</span>
              <div class="text-default font-medium mt-1">{{ trace.model || '-' }} ({{ trace.provider || '-' }})</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelIterations') }}</span>
              <div class="text-default mt-1">{{ trace.agent_iterations }}</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelToolCalls') }}</span>
              <div class="text-default mt-1">{{ trace.tool_calls_count }}</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelSource') }}</span>
              <div class="text-default mt-1">{{ trace.source_type }}</div>
            </div>
            <div v-if="trace.channel_info">
              <span class="text-muted text-xs">{{ $t('trace.labelChannelUser') }}</span>
              <div class="text-default mt-1">
                {{ trace.channel_info.username || '-' }}
                <span v-if="trace.channel_info.channel_user_id" class="text-xs text-muted font-mono">
                  ({{ trace.channel_info.channel_user_id }})
                </span>
              </div>
            </div>
            <div v-if="trace.channel_info">
              <span class="text-muted text-xs">{{ $t('trace.labelSessionTitle') }}</span>
              <div class="text-default mt-1">{{ trace.channel_info.title || '-' }}</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelTime') }}</span>
              <div class="text-default mt-1">{{ formatDateTime(trace.created_at) }}</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelTenantId') }}</span>
              <a
                v-if="trace.tenant_id"
                :href="getTenantUrl(trace.tenant_id)"
                target="_blank"
                class="text-primary-600 hover:text-primary-700 hover:underline font-mono mt-1 inline-block"
              >{{ trace.tenant_id }}</a>
              <div v-else class="text-default mt-1 font-mono">-</div>
            </div>
            <div>
              <span class="text-muted text-xs">{{ $t('trace.labelAgentId') }}</span>
              <div class="text-default mt-1 font-mono">{{ trace.subagent_id || '-' }}</div>
            </div>
          </div>
          <div v-if="trace.tags.length > 0" class="mt-3 flex gap-1">
            <span v-for="tag in trace.tags" :key="tag"
              class="px-1.5 py-0.5 bg-warning-100 text-warning-700 rounded text-xs">{{ tag }}</span>
          </div>
          <div v-if="trace.termination_reason || trace.merge_role || trace.user_message_id" class="mt-3 pt-3 border-t border-default flex flex-wrap gap-x-6 gap-y-2 text-xs">
            <div v-if="trace.termination_reason">
              <span class="text-muted">{{ $t('trace.terminationReason') }}</span>
              <span class="text-default font-mono">{{ trace.termination_reason }}</span>
            </div>
            <div v-if="trace.merge_role">
              <span class="text-muted">{{ $t('trace.mergeRole') }}</span>
              <span class="text-default font-mono">{{ trace.merge_role }}</span>
            </div>
            <div v-if="trace.user_message_id">
              <span class="text-muted">{{ $t('trace.relatedMsgId') }}</span>
              <span class="text-default font-mono">{{ trace.user_message_id }}</span>
            </div>
            <div>
              <span class="text-muted">{{ $t('trace.displayState') }}</span>
              <span class="text-default">{{ displayStateLabel(trace.display_state) }}</span>
            </div>
          </div>
        </div>

        <!-- 用户输入 / AI 输出 -->
        <div class="grid grid-cols-2 gap-4">
          <div class="bg-white rounded-xl shadow-sm border border-default p-4">
            <h3 class="text-sm font-medium text-muted mb-2">{{ $t('trace.userInput') }}</h3>
            <pre class="text-sm text-default whitespace-pre-wrap break-words max-h-60 overflow-auto">{{ trace.input || $t('trace.empty') }}</pre>
          </div>
          <div class="bg-white rounded-xl shadow-sm border border-default p-4">
            <h3 class="text-sm font-medium text-muted mb-2 flex items-center gap-2">
              <span>{{ $t('trace.aiOutput') }}</span>
              <span
                v-if="transferredToHuman"
                class="px-1.5 py-0.5 bg-warning-100 text-warning-700 rounded text-xs font-normal"
                :title="$t('trace.transferredTitle')"
              >{{ $t('trace.transferredBadge') }}</span>
            </h3>
            <pre class="text-sm text-default whitespace-pre-wrap break-words max-h-60 overflow-auto">{{ trace.output || $t('trace.empty') }}</pre>
          </div>
        </div>

        <!-- 最后一次 LLM 调用上下文 -->
        <div v-if="lastLlmSpan" class="bg-white rounded-xl shadow-sm border border-default p-4">
          <div class="flex items-center justify-between mb-3">
            <h3 class="text-sm font-medium text-default">{{ $t('trace.lastLlmTitle') }}</h3>
            <div class="flex items-center gap-3 text-xs text-muted">
              <span v-if="lastLlmSpan.model">{{ lastLlmSpan.model }}</span>
              <span v-if="lastLlmSpan.metadata?.usage">
                {{ lastLlmSpan.metadata.usage.prompt_tokens || 0 }}+{{ lastLlmSpan.metadata.usage.completion_tokens || 0 }} tokens
              </span>
              <span>{{ formatDuration(lastLlmSpan.duration_ms) }}</span>
              <button v-if="lastLlmInput" @click="copyLlmJson" class="px-2 py-0.5 rounded text-primary-600 hover:bg-primary-50 transition-colors" :title="copyLlmSuccess ? $t('trace.copied') : $t('trace.copyJson')">
                {{ copyLlmSuccess ? $t('trace.copied') : $t('trace.copy') }}
              </button>
              <button v-if="lastLlmInput" @click="llmFullscreenOpen = true" class="px-2 py-0.5 rounded text-primary-600 hover:bg-primary-50 transition-colors" :title="$t('trace.fullscreenTitle')">
                <svg class="w-3.5 h-3.5 inline-block" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 8V4m0 0h4M4 4l5 5m11-5h-4m4 0v4m0-4l-5 5M4 16v4m0 0h4m-4 0l5-5m11 5l-5-5m5 5v-4m0 4h-4" />
                </svg>
              </button>
            </div>
          </div>
          <div class="bg-canvas rounded p-3 max-h-96 overflow-auto">
            <JsonViewer v-if="lastLlmInput" :data="lastLlmInput" :max-preview="120" :default-expand="1" />
            <span v-else class="text-xs text-muted">{{ $t('trace.noData') }}</span>
          </div>
        </div>

        <!-- 最后一次 LLM 调用上下文 - 全屏 -->
        <FullscreenJsonViewer
          v-model="llmFullscreenOpen"
          :title="$t('trace.lastLlmTitle')"
          :data="lastLlmInput"
        />

        <!-- 错误信息 -->
        <div v-if="trace.error_message" class="bg-danger-50 rounded-xl border border-danger-200 p-4">
          <h3 class="text-sm font-medium text-danger-700 mb-1">{{ $t('trace.errorTitle') }}</h3>
          <pre class="text-sm text-danger-600 whitespace-pre-wrap break-words">{{ trace.error_message }}</pre>
        </div>

        <!-- Span 时间线 -->
        <div class="bg-white rounded-xl shadow-sm border border-default p-4">
          <div class="flex items-center justify-between mb-3">
            <h3 class="text-sm font-medium text-default">{{ $t('trace.spanTimeline', { n: spans.length }) }}</h3>
            <button @click="spanFullscreenOpen = true" class="px-2 py-0.5 rounded text-primary-600 hover:bg-primary-50 transition-colors text-xs flex items-center gap-1" :title="$t('trace.fullscreenTitle')">
              <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 8V4m0 0h4M4 4l5 5m11-5h-4m4 0v4m0-4l-5 5M4 16v4m0 0h4m-4 0l5-5m11 5l-5-5m5 5v-4m0 4h-4" />
              </svg>
              <span>{{ $t('trace.fullscreen') }}</span>
            </button>
          </div>
          <div v-if="spans.length === 0" class="text-center py-6 text-muted text-sm">{{ $t('trace.noSpans') }}</div>
          <div v-else class="space-y-2">
            <div v-for="span in spans" :key="span.span_id" class="border border-default rounded-lg">
              <div class="flex items-center justify-between px-3 py-2 cursor-pointer hover:bg-surface-hover"
                @click="toggleSpan(span.span_id)">
                <div class="flex items-center gap-2">
                  <span :class="spanIconClass(span)" :title="statusLabel(span.status)" class="w-2 h-2 rounded-full inline-block"></span>
                  <span class="text-sm text-default font-medium">{{ span.name }}</span>
                  <span v-if="span.status !== 'completed'" :class="statusClass(span.status)" class="text-xs px-1 rounded">{{ statusLabel(span.status) }}</span>
                  <span v-if="span.model" class="text-xs text-muted">({{ span.model }})</span>
                </div>
                <div class="flex items-center gap-3 text-xs text-muted">
                  <span v-if="span.prompt_tokens || span.completion_tokens">
                    {{ span.prompt_tokens }}+{{ span.completion_tokens }}
                  </span>
                  <span>{{ formatDuration(span.duration_ms) }}</span>
                  <span>{{ expandedSpans.has(span.span_id) ? '▼' : '▶' }}</span>
                </div>
              </div>
              <div v-if="expandedSpans.has(span.span_id)" class="px-3 pb-3 border-t border-default">
                <div class="grid grid-cols-2 gap-3 mt-2">
                  <div>
                    <div class="flex items-center justify-between mb-1">
                      <h4 class="text-xs text-muted font-medium">{{ $t('trace.input') }}</h4>
                      <button v-if="span.input" @click.stop="copySpanJson(span, 'input')" class="text-[11px] px-1.5 py-0.5 rounded text-primary-600 hover:bg-primary-50 transition-colors" :title="spanCopyMap[span.span_id + '_input'] ? $t('trace.copied') : $t('trace.copy')">
                        {{ spanCopyMap[span.span_id + '_input'] ? $t('trace.copied') : $t('trace.copy') }}
                      </button>
                    </div>
                    <div class="bg-canvas rounded p-2 max-h-60 overflow-auto">
                      <template v-if="span.input">
                        <JsonViewer :data="parseJson(span.input)" :max-preview="80" :default-expand="0" />
                      </template>
                      <span v-else class="text-xs text-muted">{{ $t('trace.empty') }}</span>
                    </div>
                  </div>
                  <div>
                    <div class="flex items-center justify-between mb-1">
                      <h4 class="text-xs text-muted font-medium">{{ $t('trace.output') }}</h4>
                      <button v-if="span.output" @click.stop="copySpanJson(span, 'output')" class="text-[11px] px-1.5 py-0.5 rounded text-primary-600 hover:bg-primary-50 transition-colors" :title="spanCopyMap[span.span_id + '_output'] ? $t('trace.copied') : $t('trace.copy')">
                        {{ spanCopyMap[span.span_id + '_output'] ? $t('trace.copied') : $t('trace.copy') }}
                      </button>
                    </div>
                    <div class="bg-canvas rounded p-2 max-h-60 overflow-auto">
                      <template v-if="span.output">
                        <JsonViewer :data="parseJson(span.output)" :max-preview="80" :default-expand="0" />
                      </template>
                      <span v-else class="text-xs text-muted">{{ $t('trace.empty') }}</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- Span 时间线 - 全屏 -->
        <FullscreenJsonViewer
          v-model="spanFullscreenOpen"
          :title="$t('trace.spanTimelineFull')"
          :data="spansFullscreenData"
        />
      </template>
      <div v-else class="text-center py-12 text-muted">{{ $t('trace.noTrace') }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { getTraceDetail, type TraceDetail as TraceDetailType, type SpanDetail, type RunnerSegment } from '@/api/monitor'
import { formatDateTimeWithSeconds as formatDateTime } from '@/utils/date'
import { formatTokensAuto as formatTokens } from '@/utils/formatTokens'
import JsonViewer from '@/components/ui/JsonViewer.vue'
import FullscreenJsonViewer from '@/components/ui/FullscreenJsonViewer.vue'

const router = useRouter()
const route = useRoute()
const { t } = useI18n()
const traceId = ref(route.params.trace_id as string)

const trace = ref<TraceDetailType | null>(null)
const spans = ref<SpanDetail[]>([])
const runnerSegments = ref<RunnerSegment[]>([])
const runnerStatus = ref<string | null>(null)
const runnerAttempt = ref<number | null>(null)
const loading = ref(false)
const expandedSpans = ref<Set<string>>(new Set())
const copyLlmSuccess = ref(false)
const llmFullscreenOpen = ref(false)
const spanFullscreenOpen = ref(false)
const spanCopyMap = ref<Record<string, boolean>>({})

/**
 * Span 全屏展示数据：保留每个 span 的关键字段，过滤 input/output 长字符串
 * 方便用户在一屏内快速浏览完整时间线
 */
const spansFullscreenData = computed(() => {
  return spans.value.map((s, idx) => ({
    index: idx + 1,
    span_id: s.span_id,
    name: s.name,
    span_type: s.span_type,
    status: s.status,
    model: s.model,
    duration_ms: s.duration_ms,
    prompt_tokens: s.prompt_tokens,
    completion_tokens: s.completion_tokens,
    input: s.input ? safeParse(s.input) : null,
    output: s.output ? safeParse(s.output) : null,
  }))
})

function safeParse(text: string): any {
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

const lastLlmSpan = computed(() => {
  // 找到最后一个 span_type=generation 的 span（排除 recap 等后台任务的 span）
  const genSpans = spans.value.filter(s => s.span_type === 'generation' && !s.metadata?.recap)
  return genSpans.length > 0 ? genSpans[genSpans.length - 1] : null
})

const lastLlmInput = computed(() => {
  if (!lastLlmSpan.value?.input) return null
  return parseJson(lastLlmSpan.value.input)
})

// 转人工抑制语义：wecom_kf 下 transfer_to_human 成功后 AI 回复被置空不发送，output 为空是预期形态
const transferredToHuman = computed(() =>
  spans.value.some(s => s.name === 'tool:transfer_to_human' && s.status === 'completed')
)

function goBack() {
  router.back()
}

/**
 * Runner 分段语义：tr_{runner_id}:{attempt}，一次唤醒一个 trace 段。
 * ask_user 等待回复会把当前段归档为 waiting，后续唤醒在新段继续 ——
 * 本段是历史快照而非任务卡死。检测到「仍在运行」或「存在更新段」时展示横幅。
 */
const currentAttempt = computed(() => {
  const m = traceId.value.match(/:(\d+)$/)
  return m ? parseInt(m[1], 10) : 0
})

const newerSegments = computed(() =>
  runnerSegments.value.filter(s => {
    const m = s.trace_id.match(/:(\d+)$/)
    return m ? parseInt(m[1], 10) > currentAttempt.value : false
  })
)

// 非分段 trace（durable_sleep 未启用，无 :N 段号）：恢复轮与等待快照共用同一
// trace_id，恢复轮跑完前本行仍是 waiting。runner 实时 attempt 超过快照段号
// 说明用户已回复、执行已继续。首轮 attempt=1，非分段时 currentAttempt=0，
// 基准取 max(currentAttempt, 1)：未回复（attempt=1）不误报，恢复后（>=2）才出横幅。
const resumedAfterSnapshot = computed(() =>
  trace.value != null &&
  ['waiting', 'paused'].includes(trace.value.status) &&
  runnerAttempt.value != null &&
  runnerAttempt.value > Math.max(currentAttempt.value, 1)
)

const showRunnerContinuation = computed(() =>
  runnerStatus.value === 'running' ||
  newerSegments.value.length > 0 ||
  resumedAfterSnapshot.value
)

function goSegment(tid: string) {
  router.push({ name: 'portal-trace-detail', params: { trace_id: tid } })
}

function getTenantUrl(tenantId: string): string {
  return `${window.location.origin}/t/${tenantId}`
}

async function copyLlmJson() {
  if (!lastLlmInput.value) return
  const jsonStr = JSON.stringify(lastLlmInput.value, null, 2)
  const ok = await copyText(jsonStr)
  if (ok) {
    copyLlmSuccess.value = true
    setTimeout(() => { copyLlmSuccess.value = false }, 2000)
  }
}

async function copySpanJson(span: SpanDetail, field: 'input' | 'output') {
  const raw = span[field]
  if (!raw) return
  let text = raw
  try {
    const parsed = JSON.parse(raw)
    text = JSON.stringify(parsed, null, 2)
  } catch {
    // 非 JSON 字符串直接复制原文
  }
  const ok = await copyText(text)
  if (ok) {
    const key = span.span_id + '_' + field
    spanCopyMap.value = { ...spanCopyMap.value, [key]: true }
    setTimeout(() => {
      spanCopyMap.value = { ...spanCopyMap.value, [key]: false }
    }, 2000)
  }
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // 降级方案
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    try {
      document.execCommand('copy')
      return true
    } catch (e) {
      console.error('复制失败:', e)
      return false
    } finally {
      document.body.removeChild(ta)
    }
  }
}

function toggleSpan(spanId: string) {
  if (expandedSpans.value.has(spanId)) {
    expandedSpans.value.delete(spanId)
  } else {
    expandedSpans.value.add(spanId)
  }
}

function parseJson(str: string | null): any {
  if (!str) return null
  try {
    return JSON.parse(str)
  } catch {
    return str
  }
}

function spanIconClass(span: SpanDetail): string {
  if (span.status === 'failed') return 'bg-danger-500'
  if (['interrupted', 'waiting', 'paused', 'cancelled'].includes(span.status)) return 'bg-warning-500'
  if (span.status !== 'completed') return 'bg-info-500'
  if (span.span_type === 'generation') return 'bg-info-500'
  return 'bg-success-500'
}

function statusClass(status: string): string {
  if (status === 'completed') return 'bg-success-100 text-success-700'
  if (status === 'failed') return 'bg-danger-100 text-danger-700'
  if (['cancelled', 'interrupted', 'superseded', 'waiting', 'paused'].includes(status)) return 'bg-warning-100 text-warning-700'
  return 'bg-info-100 text-info-700'
}

function statusLabel(status: string, terminationReason?: string | null): string {
  if (status === 'superseded' && terminationReason === 'superseded_by_other_client') {
    return t('trace.stSupersededByOther')
  }
  const map: Record<string, string> = { completed: t('trace.stCompleted'), failed: t('trace.stFailed'), cancelled: t('trace.stCancelled'), running: t('trace.stRunning'),
    interrupted: t('trace.stInterrupted'), superseded: t('trace.stSuperseded'), waiting: t('trace.stWaiting'), paused: t('trace.stPaused') }
  return map[status] || status
}

function displayStateLabel(state: TraceDetailType['display_state']): string {
  const labels = { message: t('trace.dsMessage'), interrupted: t('trace.dsInterrupted'), failed: t('trace.dsFailed'), internal: t('trace.dsInternal') }
  return labels[state] || state
}

function formatDuration(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
  return `${ms}ms`
}

async function loadData() {
  loading.value = true
  try {
    const res = await getTraceDetail(traceId.value)
    if (res.success) {
      trace.value = res.trace
      spans.value = res.spans
      runnerSegments.value = res.runner_segments || []
      runnerStatus.value = res.runner_status || null
      runnerAttempt.value = res.runner_attempt || null
    }
  } catch (e) {
    console.error('Failed to load trace detail:', e)
  } finally {
    loading.value = false
  }
}

// 段间跳转：同路由不同 trace_id 参数时组件复用，需 watch 后重载
watch(() => route.params.trace_id, (v) => {
  if (v && v !== traceId.value) {
    traceId.value = v as string
    loadData()
  }
})

onMounted(loadData)
</script>
