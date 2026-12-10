<template>
  <!-- 历史只读已答卡片（supplementalInputs 扩展投影，设计 §7.1）：题目 + 用户答案 + 答复时间，
       control 状态区分「已提交/已应用」，无任何提交按钮 -->
  <article
    v-if="answered"
    data-test="answered-card"
    class="mt-3 overflow-hidden rounded-2xl border border-primary-300 bg-primary-50/40 shadow-sm"
  >
    <!-- 用户话语语义：标题栏主题色底白字，与右侧用户气泡同色系 -->
    <div class="flex items-center justify-between gap-3 bg-primary-600 px-4 py-2.5">
      <div class="flex items-center gap-2 text-xs font-medium text-white">
        <span class="h-2 w-2 rounded-full bg-white/90"></span>
        {{ $t('chat.question.answeredTitle') }}
      </div>
      <div class="flex items-center gap-2 text-xs">
        <span data-test="answered-status" class="rounded-full bg-white/20 px-2 py-0.5 font-medium text-white">
          {{ answeredStatusLabel }}
        </span>
        <span v-if="answeredTime" class="text-white/80">{{ answeredTime }}</span>
      </div>
    </div>
    <div class="space-y-3 px-4 py-3">
      <div v-for="(question, index) in answered.form.questions" :key="question.id">
        <p class="text-sm font-medium text-gray-700">
          Q{{ index + 1 }}<template v-if="question.tag">【{{ question.tag }}】</template>{{ question.prompt }}
        </p>
        <ul v-if="question.type !== 'text'" class="mt-1.5 space-y-1">
          <li
            v-for="option in question.options || []"
            :key="option.key"
            class="flex items-start gap-2 text-sm"
          >
            <span
              :class="['mt-1 h-3.5 w-3.5 shrink-0 border',
                       question.type === 'multi' ? 'rounded-[3px]' : 'rounded-full',
                       isAnsweredKey(question, option.key) ? 'border-primary-600 bg-primary-600' : 'border-gray-300 bg-white']"
            ></span>
            <span :class="isAnsweredKey(question, option.key) ? 'text-primary-700' : 'text-gray-400'">
              {{ option.label }}
              <span v-if="option.description" class="block text-xs leading-relaxed opacity-80">{{ option.description }}</span>
            </span>
          </li>
        </ul>
        <p v-if="answeredText(question)" class="mt-1 text-sm text-gray-600">{{ $t('chat.question.customPrefix', { text: answeredText(question) }) }}</p>
        <p v-else-if="!answeredKeys(question).length" class="mt-1 text-xs text-gray-400">{{ $t('chat.question.unanswered') }}</p>
      </div>
    </div>
  </article>

  <!-- 可作答提问卡片（快照 waiting.form 投影，设计 §7.1 + §5.7 状态机） -->
  <article
    v-else-if="card"
    data-test="question-card"
    class="mt-3 overflow-hidden rounded-2xl border border-primary-300 bg-white shadow-sm"
  >
    <!-- 用户话语语义：标题栏主题色底白字（内容区含交互控件，保持白底保证可读性） -->
    <header class="flex items-start justify-between gap-3 bg-primary-600 px-4 py-3">
      <div class="flex min-w-0 items-center gap-2 text-xs font-medium text-white">
        <span aria-hidden="true" class="h-2 w-2 shrink-0 rounded-full bg-white/90"></span>
        <h3 class="break-words">{{ card.form.title?.trim() || $t('chat.question.needAnswerTitle') }}</h3>
      </div>
      <div v-if="statusLabel || allowSkip" class="ml-auto flex max-w-[60%] shrink-0 flex-wrap items-center justify-end gap-x-2 gap-y-1">
        <span
          v-if="statusLabel"
          data-test="card-status"
          :class="['rounded-full px-2 py-0.5 text-xs font-medium', statusTone]"
        >{{ statusLabel }}</span>
        <button
          v-if="allowSkip"
          type="button"
          data-test="skip-btn"
          :disabled="!editable"
          class="shrink-0 rounded px-1 text-xs text-white/80 hover:text-white disabled:opacity-50"
          @click="skip"
        >{{ $t('chat.question.skip') }}</button>
      </div>
    </header>

    <div class="px-4 py-3">
      <p v-if="card.form.intro" class="text-sm leading-relaxed text-gray-600">{{ card.form.intro }}</p>

      <!-- 表单级/状态级提示：422 question_id='form'、409 过期与冲突、终态标注（§5.7） -->
      <div
        v-if="banner"
        data-test="error-banner"
        role="alert"
        class="mt-2 rounded-lg border border-danger-200 bg-white px-3 py-2 text-xs leading-relaxed text-danger-600"
      >{{ banner }}</div>

      <div
        v-if="currentQuestion"
        ref="questionPanel"
        :class="['rounded-xl border bg-white p-3', (card.form.intro || banner) && 'mt-3', currentError ? 'border-danger-300' : 'border-gray-200']"
      >
        <div class="flex items-start gap-2">
          <span
            v-if="currentQuestion.tag"
            class="mt-0.5 shrink-0 rounded-full bg-primary-100 px-2 py-0.5 text-xs font-medium text-primary-700"
          >{{ currentQuestion.tag }}</span>
          <p class="text-sm font-medium text-gray-700">
            {{ currentQuestion.prompt }}
            <span v-if="currentQuestion.required" class="text-danger-500">*</span>
            <span v-if="currentQuestion.type === 'single' && questionCount > 1 && isLastQuestion" class="text-xs font-normal text-gray-500">
              {{ $t('chat.question.submitOnSelect') }}
            </span>
            <span v-if="multiMaxSelect" data-test="multi-max-hint" class="text-xs font-normal text-gray-400">
              {{ $t('chat.question.maxSelected', { max: multiMaxSelect, count: selectedCount }) }}
            </span>
          </p>
        </div>

        <!-- 选项：single=radio 圆点 / multi=checkbox 方框（严格按 type）；
             label+description 全量展示，选择与自定义输入并存不互斥 -->
        <div
          v-if="currentQuestion.type !== 'text'"
          class="mt-2 space-y-1.5"
          role="group"
          :aria-label="currentQuestion.prompt"
        >
          <label
            v-for="option in currentQuestion.options || []"
            :key="option.key"
            :class="['relative flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2 transition-colors',
                     isSelected(currentQuestion, option.key)
                       ? 'border-primary-300 bg-primary-50/60'
                       : 'border-gray-100 bg-gray-50/40 hover:border-gray-200']"
          >
            <!-- 完全受控：click.prevent 后由状态驱动勾选，超过 max_select 的点击
                 不会在视觉上误显示为已选（服务端 max_select 权威，前端不制造假象）。
                 原生 input 仅保留语义与键盘焦点（sr-only），勾选视觉由下方自绘控件
                 纯状态驱动——真机上浏览器对 radio/checkbox 的点击有激活/取消回滚，
                 preventDefault 后原生勾选渲染与受控状态脱节，不能依赖 -->
            <input
              :type="currentQuestion.type === 'multi' ? 'checkbox' : 'radio'"
              :name="'ask-' + card.waitId + '-' + currentQuestion.id"
              :checked="isSelected(currentQuestion, option.key)"
              :disabled="!editable"
              :data-test="'option-' + option.key"
              class="peer sr-only"
              @click.prevent="toggleOption(currentQuestion, option.key, $event.detail > 0)"
              @keydown.enter.space="confirmSingleOption(currentQuestion, option.key, $event)"
            />
            <span
              aria-hidden="true"
              :class="['mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center border transition-colors peer-focus-visible:ring-2 peer-focus-visible:ring-primary-400',
                       currentQuestion.type === 'multi' ? 'rounded-[4px]' : 'rounded-full',
                       isSelected(currentQuestion, option.key)
                         ? 'border-primary-600 bg-primary-600'
                         : 'border-gray-300 bg-white']"
            >
              <span
                v-if="currentQuestion.type !== 'multi' && isSelected(currentQuestion, option.key)"
                class="h-1.5 w-1.5 rounded-full bg-white"
              ></span>
              <svg
                v-else-if="currentQuestion.type === 'multi' && isSelected(currentQuestion, option.key)"
                viewBox="0 0 16 16" class="h-3 w-3" fill="none" stroke="white" stroke-width="2.2"
                stroke-linecap="round" stroke-linejoin="round"
              ><path d="M3 8.5l3.2 3.2L13 5" /></svg>
            </span>
            <span class="min-w-0">
              <span class="block text-sm font-medium text-gray-700">{{ option.label }}</span>
              <span v-if="option.description" class="mt-0.5 block text-xs leading-relaxed text-gray-500">{{ option.description }}</span>
            </span>
          </label>
        </div>

        <!-- 自由输入：single/multi 的自定义行（allow_custom_text，输入不清空已选）与 text 题独立输入框 -->
        <input
          v-if="currentQuestion.type !== 'text' && currentQuestion.allow_custom_text !== false"
          type="text"
          :value="drafts[currentQuestion.id] || ''"
          :disabled="!editable"
          :placeholder="currentQuestion.custom_placeholder || $t('chat.question.customPlaceholder')"
          data-test="custom-input"
          class="mt-2 w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-700 placeholder:text-gray-400 focus:border-primary-300 focus:outline-none disabled:bg-gray-50 disabled:text-gray-400"
          @input="setDraft(currentQuestion, ($event.target as HTMLInputElement).value)"
        />
        <textarea
          v-if="currentQuestion.type === 'text'"
          rows="3"
          :value="drafts[currentQuestion.id] || ''"
          :disabled="!editable"
          :placeholder="currentQuestion.placeholder || $t('chat.question.textPlaceholder')"
          data-test="text-input"
          class="mt-2 w-full resize-y rounded-lg border border-gray-200 bg-white px-3 py-2 text-sm text-gray-700 placeholder:text-gray-400 focus:border-primary-300 focus:outline-none disabled:bg-gray-50 disabled:text-gray-400"
          @input="setDraft(currentQuestion, ($event.target as HTMLTextAreaElement).value)"
        ></textarea>

        <!-- required 前端预检（仅即时反馈，服务端权威）与 422 逐题错误高亮 -->
        <p v-if="currentError" data-test="question-error" role="alert" class="mt-2 text-xs text-danger-600">{{ currentError }}</p>
      </div>

      <!-- 多题在同一位置推进，末题用同一按钮提交整组。 -->
      <div v-if="questionCount > 1" class="mt-3 flex items-center justify-center gap-3 text-xs text-gray-500">
        <button
          type="button"
          data-test="prev-page"
          :aria-label="$t('chat.question.prevPage')"
          :disabled="page <= 0 || !editable"
          class="rounded-full border border-gray-200 bg-white px-2.5 py-0.5 hover:border-primary-300 disabled:opacity-40"
          @click="page--"
        >‹</button>
        <span data-test="page-indicator" class="font-medium" aria-live="polite">{{ page + 1 }} / {{ questionCount }}</span>
        <button
          type="button"
          :data-test="isLastQuestion ? 'submit-btn' : 'next-page'"
          :disabled="!editable"
          class="rounded-full border px-2.5 py-0.5 disabled:opacity-40"
          :class="isLastQuestion ? 'border-transparent bg-primary-600 text-white hover:bg-primary-500' : 'border-gray-200 bg-white hover:border-primary-300'"
          @click="advanceQuestion"
        >{{ busy ? $t('chat.question.submitting') : isLastQuestion ? $t('chat.question.submit') : $t('chat.question.next') }}</button>
      </div>

      <div v-if="questionCount <= 1" class="mt-3 flex items-center justify-end gap-2">
        <button
          type="button"
          data-test="submit-btn"
          :disabled="!editable"
          class="rounded-lg bg-primary-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-primary-500 disabled:opacity-50"
          @click="submit"
        >{{ busy ? $t('chat.question.submitting') : $t('chat.question.submit') }}</button>
      </div>
    </div>
  </article>
</template>

<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import type { AnsweredFormBinding, AskFormQuestion, QuestionCardBinding, RunnerAnswerItem } from '@/types'
import type { AskSubmissionState } from '@/composables/useAgent'
import { useAgent } from '@/composables/useAgent'
import { buildAskAnswers, requiredUnmet } from '@/utils/askForm'
import { useI18n } from 'vue-i18n'

interface Props {
  /** 可作答卡片绑定（runnerMessages 投影自快照 waiting.form，评审 P1：绑定原 wait） */
  card?: QuestionCardBinding
  /** 历史只读已答绑定（投影自 supplementalInputs 扩展，设计 §7.1） */
  answered?: AnsweredFormBinding
  authHeaders?: Record<string, string>
}
const props = withDefaults(defineProps<Props>(), { authHeaders: () => ({}) })

const { submitAskAnswers, askSubmissionFor, askSubmissionForControl, askControlView } = useAgent()
const { t } = useI18n()

// ---- 历史只读回显（本端无上下文时以快照重建，§5.7：不依赖本地内存）----
const answeredSubmission = computed(() =>
  props.answered ? askSubmissionForControl(props.answered.controlId).value : undefined)
const answeredControl = computed(() =>
  props.answered ? askControlView(props.answered.controlId).value : undefined)
const answeredStatusLabel = computed(() => {
  if (!props.answered) return ''
  // 本端提交上下文优先（§7.1）；刷新后无上下文时用已查询到的 control 状态
  // （consumed=已应用 / rejected=被拒），不把「任务已结束」推定成已应用（评审 P2）。
  if (answeredSubmission.value?.status === 'error') return t('chat.question.submittedNotApplied')
  if (answeredSubmission.value?.applied) return t('chat.question.applied')
  const status = answeredControl.value?.status
  if (status === 'consumed') return t('chat.question.applied')
  if (status === 'rejected') return t('chat.question.submittedNotApplied')
  if (status) return t('chat.question.submitted')
  return props.answered.terminal ? t('chat.question.submittedTaskEnded') : t('chat.question.submitted')
})
const answeredTime = computed(() => {
  const value = props.answered?.acceptedAt
  if (!value) return ''
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}:${pad(parsed.getSeconds())}`
})
const answeredItem = (question: AskFormQuestion): RunnerAnswerItem | undefined =>
  props.answered?.answers.find(item => item.question_id.toLowerCase() === question.id.toLowerCase())
const answeredKeys = (question: AskFormQuestion) => answeredItem(question)?.selected_keys || []
const isAnsweredKey = (question: AskFormQuestion, key: string) => answeredKeys(question).includes(key)
const answeredText = (question: AskFormQuestion) => answeredItem(question)?.text?.trim() || ''

// ---- 可作答卡片：§5.7 状态机（快照绑定 + 本端提交上下文）----
type Phase = 'input' | 'submitting' | 'accepted' | 'validation' | 'stale' | 'resume-pending' | 'closed'
const STALE_CODES = ['CONTROL_WAIT_STALE', 'CONTROL_WAIT_CONSUMED', 'CONTROL_WAIT_KIND_MISMATCH', 'IDEMPOTENCY_INPUT_MISMATCH']

const submission = computed<AskSubmissionState | undefined>(() =>
  props.card ? askSubmissionFor(props.card.runnerId, props.card.waitId).value : undefined)

const phase = computed<Phase>(() => {
  if (!props.card || props.card.terminal) return 'closed'
  const state = submission.value
  if (!state) return 'input'
  if (state.status === 'submitting') return 'submitting'
  if (state.status === 'accepted') return 'accepted'
  if (state.errorCode === 'CONTROL_EXECUTION_CLOSED') return 'closed'
  // 双端冲突以快照事实重算（评审 P2）：快照确认冲突已解除（wait 仍有效且无在途
  // 受理 control）→ 按过期态恢复可编辑，不再永久禁用。
  if (state.errorCode === 'RUNNER_RESUME_PENDING') return state.conflictCleared ? 'stale' : 'resume-pending'
  if (state.errorCode && STALE_CODES.includes(state.errorCode)) return 'stale'
  // 422 表单校验失败与受理后被拒 control：可修正重试
  return 'validation'
})

const editable = computed(() => ['input', 'validation', 'stale'].includes(phase.value))
const busy = computed(() => phase.value === 'submitting')

const statusLabel = computed(() => ({
  input: '', submitting: t('chat.question.submitting'), accepted: t('chat.question.statusSubmittedWaiting'), validation: t('chat.question.statusNeedsFix'),
  stale: t('chat.question.statusUpdated'), 'resume-pending': t('chat.question.statusResumePending'),
  closed: props.card?.terminal ? t('chat.question.statusTaskEnded') : t('chat.question.statusTaskClosed'),
}[phase.value]))
const statusTone = computed(() => {
  if (phase.value === 'accepted') return 'bg-primary-100 text-primary-700'
  if (phase.value === 'closed') return 'bg-gray-100 text-gray-500'
  return phase.value ? 'bg-amber-100 text-amber-700' : ''
})

const banner = computed(() => {
  const state = submission.value
  if (phase.value === 'closed') {
    return props.card?.terminal ? t('chat.question.bannerClosedTerminal') : t('chat.question.bannerClosed')
  }
  if (phase.value === 'resume-pending') return t('chat.question.bannerResumePending')
  if (phase.value === 'stale') {
    return state?.conflictCleared
      ? t('chat.question.bannerRestoredValid')
      : t('chat.question.bannerStateUpdated', { code: state?.errorCode || t('chat.question.bannerExpired') })
  }
  if (!state || state.status !== 'error') return ''
  // 表单级错误（question_id='form'，如 FORM_SKIP_NOT_ALLOWED）作卡片级提示
  const formLevel = (state.errors || []).find(item => item.question_id.toLowerCase() === 'form')
  if (formLevel) return formLevel.message || formLevel.code
  if (state.errors?.length) return t('chat.question.bannerPartialErrors')
  return t('chat.question.bannerNotApplied')
})

// ---- 本地草稿（不持久化：快照恢复的是已发布表单与已提交答案，§7.1）----
const selections = reactive<Record<string, string[]>>({})
const drafts = reactive<Record<string, string>>({})
const precheck = reactive<Record<string, string>>({})
const page = ref(0)
const questionPanel = ref<HTMLElement>()
const questionCount = computed(() => props.card?.form.questions.length || 0)
const currentQuestion = computed(() => props.card?.form.questions[page.value])
const isLastQuestion = computed(() => page.value === questionCount.value - 1)

// 仅绑定身份（form_id/wait_id）变化时重置草稿；同 wait 的快照刷新（对象标识变化）
// 不重置，避免观察轮询抹掉正在输入的内容。
const boundFormId = computed(() => props.card?.form.form_id || props.card?.waitId || '')
watch(boundFormId, () => {
  page.value = 0
  for (const key of Object.keys(selections)) delete selections[key]
  for (const key of Object.keys(drafts)) delete drafts[key]
  for (const key of Object.keys(precheck)) delete precheck[key]
})
watch(questionCount, count => { if (page.value >= count) page.value = Math.max(0, count - 1) })

const isSelected = (question: AskFormQuestion, key: string) => (selections[question.id] || []).includes(key)

// 多选上限提示：仅当上限真正约束可选数量（上限小于可选项数）时显示
const multiMaxSelect = computed(() => {
  const question = currentQuestion.value
  if (!question || question.type !== 'multi') return 0
  const max = question.max_select
  const optionCount = question.options?.length ?? 0
  if (typeof max !== 'number' || max <= 0 || optionCount <= max) return 0
  return max
})
const selectedCount = computed(() => {
  const question = currentQuestion.value
  return question ? (selections[question.id] || []).length : 0
})

function toggleOption(question: AskFormQuestion, key: string, confirmed = false) {
  if (!editable.value) return
  delete precheck[question.id]
  const current = selections[question.id] || []
  if (question.type === 'multi') {
    if (current.includes(key)) {
      selections[question.id] = current.filter(item => item !== key)
    } else {
      const max = question.max_select ?? question.options?.length ?? Infinity
      if (current.length >= max) return
      selections[question.id] = [...current, key]
    }
    return
  }
  // single：最多一项（再次点击取消）
  selections[question.id] = current.includes(key) ? [] : [key]
  if (confirmed && selections[question.id].length && questionCount.value > 1) advanceQuestion()
}

function confirmSingleOption(question: AskFormQuestion, key: string, event: KeyboardEvent) {
  if (question.type !== 'single' || questionCount.value <= 1) return
  event.preventDefault()
  if (event.repeat) return
  // 方向键可先选中选项，Enter 确认当前选择。Space 仍支持取消勾选。
  if (event.key === 'Enter' && isSelected(question, key)) advanceQuestion()
  else toggleOption(question, key, true)
}

function setDraft(question: AskFormQuestion, value: string) {
  if (!editable.value) return
  delete precheck[question.id]
  drafts[question.id] = value
}

/** 逐题错误：本地 required 预检优先，其次 422 errors 逐题明细（question_id 大小写归一） */
function questionError(question: AskFormQuestion): string {
  if (precheck[question.id]) return precheck[question.id]
  const remote = submission.value?.errors?.find(item => item.question_id.toLowerCase() === question.id.toLowerCase())
  return remote ? (remote.message || remote.code) : ''
}
const currentError = computed(() => (currentQuestion.value ? questionError(currentQuestion.value) : ''))

const allowSkip = computed(() => props.card?.form.allow_skip === true)

function validateQuestion(question: AskFormQuestion) {
  const reason = requiredUnmet(question, selections[question.id] || [], drafts[question.id] || '')
  if (reason) {
    precheck[question.id] = question.type === 'text' ? t('chat.question.requiredText') : reason
    return false
  }
  delete precheck[question.id]
  return true
}

function focusCurrentQuestion() {
  void nextTick(() => questionPanel.value?.querySelector<HTMLElement>('input, textarea')?.focus({ preventScroll: true }))
}

function advanceQuestion() {
  const question = currentQuestion.value
  if (!editable.value || !question) return
  if (isLastQuestion.value) {
    void submit()
    return
  }
  if (validateQuestion(question)) page.value++
  focusCurrentQuestion()
}

async function submit() {
  if (!props.card || busy.value || !editable.value) return
  // required 前端预检：即时反馈并定位到首个未满足题；服务端仍权威（设计 §7.1）
  let firstUnmet = -1
  props.card.form.questions.forEach((question, index) => {
    if (!validateQuestion(question) && firstUnmet < 0) firstUnmet = index
  })
  if (firstUnmet >= 0) {
    page.value = firstUnmet
    focusCurrentQuestion()
    return
  }
  // 结构化提交（answer 留空，canonical 服务端生成）；每次新提交由 useAgent 换新键，
  // 网络结果不明时其内部沿用原键重试（§5.7 换键规则）。
  await submitAskAnswers({
    runnerId: props.card.runnerId, waitId: props.card.waitId, targetExecutionId: props.card.targetExecutionId,
    form: props.card.form, answers: buildAskAnswers(props.card.form, selections, drafts),
  })
}

function skip() {
  if (!props.card || busy.value || !editable.value) return
  void submitAskAnswers({
    runnerId: props.card.runnerId, waitId: props.card.waitId, targetExecutionId: props.card.targetExecutionId,
    form: props.card.form, skip: true,
  })
}
</script>
