/**
 * 数字员工「新会话空态」配置：按 subagent_type 映射一段能力摘要文字 + 2 个快捷操作按钮。
 *
 * 展示位置：MessageList 空态（无消息时）。摘要优先取本配置，未配置的智能体
 * （如主智能体 main 或新增智能体）由 ChatContainer 用其 description 兜底。
 * 快捷按钮点击等价于用户手动发送 message，与 ChatInput 顶部常驻 chips（quickPrompts.ts）
 * 走同一条发送链路，但语义独立：前者是空态引导，后者是常驻操作。
 *
 * 多语言（P0.5）：静态配置用 summaryKey/labelKey 指向 i18n（chat.ts greeting 节），
 * 展示侧（MessageList）翻译；DB 实例覆盖与后端 LLM 生成的 greeting 已按请求语言本地化，
 * 走 summary/label 原文渲染。message 为填入输入框的预设数据，保持中文不翻译。
 */
import type { QuickPrompt } from './quickPrompts'

export interface SubagentGreeting {
  /** 能力摘要文字（DB 实例覆盖 / 后端 LLM 生成等已本地化数据用） */
  summary?: string
  /** 摘要 i18n key（静态配置用；展示侧优先于 summary） */
  summaryKey?: string
  /** 快捷操作按钮（点击即发送） */
  prompts: QuickPrompt[]
}

const BY_SUBAGENT: Record<string, SubagentGreeting> = {
  'recruiting-operator': {
    summaryKey: 'chat.greeting.recruiting.summary',
    prompts: [
      { labelKey: 'chat.greeting.recruiting.filterResume', message: '帮我筛选简历' },
      { labelKey: 'chat.greeting.recruiting.filterInbound', message: '帮我筛选主动和我们打招呼的牛人简历' },
      { labelKey: 'chat.greeting.recruiting.organizeTasks', message: '帮我整理今天的招聘任务' },
    ],
  },
  'video-agent': {
    summaryKey: 'chat.greeting.video.summary',
    prompts: [
      { labelKey: 'chat.greeting.video.writeScript', message: '帮我写一条产品宣传视频脚本' },
      { labelKey: 'chat.greeting.video.generateShort', message: '我想生成一段短视频' },
    ],
  },
  'travel-consultant': {
    summaryKey: 'chat.greeting.travel.summary',
    prompts: [
      { labelKey: 'chat.greeting.travel.planItinerary', message: '帮我规划一次三日游行程' },
      { labelKey: 'chat.greeting.travel.queryQuote', message: '帮我查询某条路线的报价' },
    ],
  },
  'after-sales': {
    summaryKey: 'chat.greeting.afterSales.summary',
    prompts: [
      { labelKey: 'chat.greeting.afterSales.queryLogistics', message: '帮我查一下订单物流' },
      { labelKey: 'chat.greeting.afterSales.returnExchange', message: '客户想退货怎么处理' },
    ],
  },
  'competitor-research': {
    summaryKey: 'chat.greeting.competitor.summary',
    prompts: [
      { labelKey: 'chat.greeting.competitor.researchCompetitor', message: '帮我调研一个竞品' },
      { labelKey: 'chat.greeting.competitor.analysisReport', message: '生成一份竞品分析报告' },
    ],
  },
  'complaint-handling': {
    summaryKey: 'chat.greeting.complaint.summary',
    prompts: [
      { labelKey: 'chat.greeting.complaint.handleComplaint', message: '帮我处理一条客户投诉' },
      { labelKey: 'chat.greeting.complaint.analyzeRisk', message: '分析最近的高风险投诉' },
    ],
  },
  'contract-archive-review': {
    summaryKey: 'chat.greeting.contract.summary',
    prompts: [
      { labelKey: 'chat.greeting.contract.reviewContract', message: '帮我审核一份归档合同' },
      { labelKey: 'chat.greeting.contract.verifySeal', message: '校验合同的骑缝章与双方盖章' },
    ],
  },
  'customer-followup': {
    summaryKey: 'chat.greeting.followup.summary',
    prompts: [
      { labelKey: 'chat.greeting.followup.importLeads', message: '帮我导入一批线索并分配' },
      { labelKey: 'chat.greeting.followup.analyzeConversion', message: '分析一下最近的跟进转化情况' },
    ],
  },
  'order-processing': {
    summaryKey: 'chat.greeting.order.summary',
    prompts: [
      { labelKey: 'chat.greeting.order.createOrder', message: '帮我创建一个新订单' },
      { labelKey: 'chat.greeting.order.queryLogistics', message: '查询某个订单的物流状态' },
    ],
  },
  'pre-sales': {
    summaryKey: 'chat.greeting.presales.summary',
    prompts: [
      { labelKey: 'chat.greeting.presales.productConsult', message: '帮我解答客户的产品咨询' },
      { labelKey: 'chat.greeting.presales.captureLead', message: '帮我挖掘客户需求并促成留资' },
    ],
  },
  'social-media-operations': {
    summaryKey: 'chat.greeting.socialMedia.summary',
    prompts: [
      { labelKey: 'chat.greeting.socialMedia.contentPlan', message: '帮我排一条下周的内容计划' },
      { labelKey: 'chat.greeting.socialMedia.weeklyReview', message: '帮我复盘本周的运营数据' },
    ],
  },
}

/** 通用兜底（主智能体 main / 未配置的智能体） */
export const DEFAULT_GREETING: SubagentGreeting = {
  summaryKey: 'chat.greeting.default.summary',
  prompts: [
    { labelKey: 'chat.greeting.default.weeklyReport', message: '帮我写一份周报' },
    { labelKey: 'chat.greeting.default.analyzeFile', message: '分析上传的文件' },
  ],
}

/** 当前子智能体的空态配置；无配置返回 null（由调用方用 description / DEFAULT 兜底） */
export function greetingForSubagent(subagentType: string | null | undefined): SubagentGreeting | null {
  if (!subagentType) return null
  return BY_SUBAGENT[subagentType] ?? null
}
