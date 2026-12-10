<template>
  <svg
    class="w-5 h-5 flex-shrink-0"
    fill="none"
    stroke="currentColor"
    viewBox="0 0 24 24"
    stroke-width="1.6"
    stroke-linecap="round"
    stroke-linejoin="round"
  >
    <path :d="iconPath" />
  </svg>
</template>

<script setup lang="ts">
import { computed } from 'vue'

/**
 * 业务子菜单图标
 *
 * 设计目的：不再依赖后端 `page.icon` 字段（数据库历史数据中可能含 emoji
 * 或不一致的字符串），改为在前端固定图标库中匹配。
 *
 * 匹配优先级（2026-12-02 迁移定版，用户裁决）：
 * 1. `route` 前缀匹配（主键）——业务菜单名称已支持多语言（title_i18n），
 *    按 title 关键字匹配会被译文破坏，故迁移到与语言无关的 route
 * 2. `title` 关键字匹配（兜底）——覆盖 router 未注册的 route（如 order-processing
 *    存量数据）及未登记 route 规则的页面
 * 3. 都未命中：通用「文档」默认图标
 */
const props = defineProps<{
  /** 业务页面 route（如 /ai-lead-gen/campaigns），route 匹配主键 */
  route?: string
  /** 业务页面标题（原始中文 title），关键字匹配兜底 */
  title?: string
}>()

// route 前缀 → SVG path 映射（与 agentRoutes.ts 注册的 path 保持一致；
// 前缀按字符串 startsWith 匹配，顺序无关但更长的前缀放前面更直观）
const ROUTE_RULES: Array<{ prefixes: string[]; path: string }> = [
  // 数据源 / 视频创作工作台
  { prefixes: ['/data-sources'], path: 'M4 6a2 2 0 012-2h12a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2V6zM4 16a2 2 0 012-2h12a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2v-2zM6 11h12' },
  { prefixes: ['/social-media'], path: 'M4 4h16v16H4zM10 9l5 3-5 3V9z' },
  { prefixes: ['/assets'], path: 'M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z' },
  { prefixes: ['/videos'], path: 'M4 4h16v16H4zM10 9l5 3-5 3V9z' },
  { prefixes: ['/prompts'], path: 'M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z' },

  // 旅游
  { prefixes: ['/travel-consultant/vehicles'], path: 'M3 17h2l1-4h12l1 4h2v-3l-2-5a2 2 0 00-1.9-1.4H6.9A2 2 0 005 5L3 9v8zM7 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3zM17 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3z' },
  { prefixes: ['/travel-consultant/attractions'], path: 'M3 21h18M5 21V8l7-4 7 4v13M9 21v-6h6v6' },
  { prefixes: ['/travel-consultant/hotels'], path: 'M3 18v-6a2 2 0 012-2h14a2 2 0 012 2v6M3 18h18M3 18v3M21 18v3M7 10V6a1 1 0 011-1h2a1 1 0 011 1v4' },
  { prefixes: ['/travel-consultant/meals'], path: 'M5 3v18M5 3h10a4 4 0 014 4v0a4 4 0 01-4 4H5M19 3v18' },
  { prefixes: ['/travel-consultant/guides'], path: 'M12 12a4 4 0 100-8 4 4 0 000 8zM4 21v-1a6 6 0 016-6h4a6 6 0 016 6v1' },
  { prefixes: ['/travel-consultant/fees'], path: 'M12 1v22M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6' },

  // 招聘（存量无关键字命中，route 化后显式登记：简历库/职位管理不再落默认图标）
  { prefixes: ['/recruiting-operator/resumes'], path: 'M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8l-6-6zM14 2v6h6M16 13H8M16 17H8M10 9H8' },
  { prefixes: ['/recruiting-operator/jobs'], path: 'M21 13.255A23.931 23.931 0 0112 15c-3.183 0-6.22-.62-9-1.745M16 6V4a2 2 0 00-2-2h-4a2 2 0 00-2 2v2m4 6h.01M5 20a2 2 0 002-2V8h10v10a2 2 0 002 2M5 20h14' },

  // 投诉 / 售后
  { prefixes: ['/complaint/list'], path: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01' },
  { prefixes: ['/complaint/stats'], path: 'M3 21h18M6 17V9M11 17V5M16 17v-4M21 17v-7' },
  { prefixes: ['/after-sales/tickets'], path: 'M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16zM3.27 6.96L12 12.01l8.73-5.05M12 22.08V12' },
  { prefixes: ['/after-sales/returns'], path: 'M3 7v6h6M21 17a9 9 0 11-3-6.7L21 13M21 7v6h-6' },

  // 订单
  { prefixes: ['/order-processing/orders'], path: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01' },
  { prefixes: ['/order-processing/inventory'], path: 'M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16zM3.27 6.96L12 12.01l8.73-5.05M12 22.08V12' },
  { prefixes: ['/order-processing/shipping'], path: 'M3 17h2l1-4h12l1 4h2v-3l-2-5a2 2 0 00-1.9-1.4H6.9A2 2 0 005 5L3 9v8zM7 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3zM17 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3z' },
  { prefixes: ['/order-processing/stats'], path: 'M3 21h18M6 17V9M11 17V5M16 17v-4M21 17v-7' },

  // AI获客
  { prefixes: ['/ai-lead-gen/campaigns'], path: 'M12 22a10 10 0 100-20 10 10 0 000 20zm0-4a6 6 0 100-12 6 6 0 000 12zm0-8a2 2 0 100 4 2 2 0 000-4z' },
  { prefixes: ['/ai-lead-gen/leads'], path: 'M3 21h18M5 21V7l7-4 7 4v14M9 9h.01M15 9h.01M9 13h.01M15 13h.01M9 17h.01M15 17h.01' },
  { prefixes: ['/ai-lead-gen/contacts'], path: 'M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75' },

  // AI寻客（放 AI获客 之后，route 前缀 /ai-lead-scout 与 /ai-lead-gen 互不干扰）
  { prefixes: ['/ai-lead-scout/contacts'], path: 'M21 21l-4.35-4.35M11 19a8 8 0 100-16 8 8 0 000 16zM11 8v6M8 11h6' },
  { prefixes: ['/ai-lead-gen/emails'], path: 'M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2zM22 6l-10 7L2 6' },
  { prefixes: ['/ai-lead-gen/replies'], path: 'M3 10h10a8 8 0 018 8v2M3 10l6-6M3 10l6 6' },

  // 客户跟进
  { prefixes: ['/customer-followup/leads'], path: 'M12 22a10 10 0 100-20 10 10 0 000 20zM12 6v6l4 2M22 2l-5 5M17 2h5v5' },
  { prefixes: ['/customer-followup/followup-records'], path: 'M11 4H4a2 2 0 00-2 2v14a2 2 0 002 2h14a2 2 0 002-2v-7M18.5 2.5a2.121 2.121 0 113 3L12 15l-4 1 1-4 9.5-9.5z' },
  { prefixes: ['/customer-followup/sales-reps'], path: 'M12 12a4 4 0 100-8 4 4 0 000 8zM4 21v-1a6 6 0 016-6h4a6 6 0 016 6v1M16 4l2 2 4-4' },

  // 微信营销（运行详情在自动化之前，避免前缀误命中）
  { prefixes: ['/weixin-agent/push/runs/', '/weixin-agent/push/session-tasks/'], path: 'M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2M12 11v6M9 14h6' },
  { prefixes: ['/weixin-agent/push/session-tasks'], path: 'M21 11a8 8 0 01-8 8H7l-4 3v-7a8 8 0 118-12h2a8 8 0 018 8zM8 9h8M8 13h5' },
  { prefixes: ['/weixin-agent/push'], path: 'M21 11.5a8.38 8.38 0 01-.9 3.8 8.5 8.5 0 01-7.6 4.7 8.38 8.38 0 01-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 01-.9-3.8 8.5 8.5 0 014.7-7.6 8.38 8.38 0 013.8-.9h.5a8.48 8.48 0 018 8v.5z' },
]

// title 关键字 → SVG path 映射（兜底：覆盖 router 未注册的 route 与未登记 route 规则的页面；
// 关键字按「长→短」顺序匹配，匹配越精确优先级越高。图标匹配始终用原始中文 title，不用译文）
const TITLE_RULES: Array<{ keywords: string[]; path: string }> = [
  { keywords: ['会话任务'], path: 'M21 11a8 8 0 01-8 8H7l-4 3v-7a8 8 0 118-12h2a8 8 0 018 8zM8 9h8M8 13h5' },
  // 微信营销（运行详情在自动化之前，避免被通用词抢占）
  { keywords: ['运行详情', '运行记录'], path: 'M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2M12 11v6M9 14h6' },
  { keywords: ['微信营销', '微信自动化', '群绑定'], path: 'M21 11.5a8.38 8.38 0 01-.9 3.8 8.5 8.5 0 01-7.6 4.7 8.38 8.38 0 01-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 01-.9-3.8 8.5 8.5 0 014.7-7.6 8.38 8.38 0 013.8-.9h.5a8.48 8.48 0 018 8v.5z' },

  // 商品类
  { keywords: ['商品类目', '类目'], path: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z' },
  { keywords: ['商品管理', '商品'], path: 'M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16zM3.27 6.96L12 12.01l8.73-5.05M12 22.08V12' },

  // 客户/销售人员
  { keywords: ['销售代表', '销售人员', '销售员'], path: 'M12 12a4 4 0 100-8 4 4 0 000 8zM4 21v-1a6 6 0 016-6h4a6 6 0 016 6v1M16 4l2 2 4-4' },
  { keywords: ['客户管理', '我的客户', '客户'], path: 'M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75' },

  // 通讯/邮件
  { keywords: ['邮件记录', '邮件'], path: 'M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2zM22 6l-10 7L2 6' },

  // 统计 / 漏斗
  { keywords: ['匹配统计', '订单统计', '投诉统计', '统计'], path: 'M3 21h18M6 17V9M11 17V5M16 17v-4M21 17v-7' },
  { keywords: ['转化漏斗', '漏斗'], path: 'M3 4h18l-7 9v6l-4 2v-8L3 4z' },

  // 旅游类
  { keywords: ['车辆价格', '车辆', '运输'], path: 'M3 17h2l1-4h12l1 4h2v-3l-2-5a2 2 0 00-1.9-1.4H6.9A2 2 0 005 5L3 9v8zM7 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3zM17 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3z' },
  { keywords: ['景点门票', '景点'], path: 'M3 21h18M5 21V8l7-4 7 4v13M9 21v-6h6v6' },
  { keywords: ['酒店房型', '酒店'], path: 'M3 18v-6a2 2 0 012-2h14a2 2 0 012 2v6M3 18h18M3 18v3M21 18v3M7 10V6a1 1 0 011-1h2a1 1 0 011 1v4' },
  { keywords: ['餐标价格', '餐标', '餐饮', '餐'], path: 'M5 3v18M5 3h10a4 4 0 014 4v0a4 4 0 01-4 4H5M19 3v18' },
  { keywords: ['导游费用', '导游'], path: 'M12 12a4 4 0 100-8 4 4 0 000 8zM4 21v-1a6 6 0 016-6h4a6 6 0 016 6v1' },
  { keywords: ['其他费用', '费用', '资金'], path: 'M12 1v22M17 5H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6' },

  // AI获客（「线索公司」须在通用「线索」规则之前，否则被客户跟进的罗盘图标抢占）
  { keywords: ['获客活动'], path: 'M12 22a10 10 0 100-20 10 10 0 000 20zm0-4a6 6 0 100-12 6 6 0 000 12zm0-8a2 2 0 100 4 2 2 0 000-4z' },
  { keywords: ['线索公司'], path: 'M3 21h18M5 21V7l7-4 7 4v14M9 9h.01M15 9h.01M9 13h.01M15 13h.01M9 17h.01M15 17h.01' },
  { keywords: ['联系人'], path: 'M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75' },
  { keywords: ['回复记录'], path: 'M3 10h10a8 8 0 018 8v2M3 10l6-6M3 10l6 6' },

  // 客户跟进
  { keywords: ['线索管理', '线索'], path: 'M12 22a10 10 0 100-20 10 10 0 000 20zM12 6v6l4 2M22 2l-5 5M17 2h5v5' },
  { keywords: ['跟进记录', '跟进'], path: 'M11 4H4a2 2 0 00-2 2v14a2 2 0 002 2h14a2 2 0 002-2v-7M18.5 2.5a2.121 2.121 0 113 3L12 15l-4 1 1-4 9.5-9.5z' },

  // 投诉
  { keywords: ['投诉列表', '投诉记录', '投诉'], path: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01' },

  // 售后
  { keywords: ['售后工单', '工单'], path: 'M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16zM3.27 6.96L12 12.01l8.73-5.05M12 22.08V12' },
  { keywords: ['退换货', '退货', '换货'], path: 'M3 7v6h6M21 17a9 9 0 11-3-6.7L21 13M21 7v6h-6' },

  // 订单
  { keywords: ['订单管理', '订单'], path: 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01' },
  { keywords: ['库存查询', '库存', '仓储'], path: 'M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16zM3.27 6.96L12 12.01l8.73-5.05M12 22.08V12' },
  { keywords: ['发货记录', '发货', '物流'], path: 'M3 17h2l1-4h12l1 4h2v-3l-2-5a2 2 0 00-1.9-1.4H6.9A2 2 0 005 5L3 9v8zM7 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3zM17 17a1.5 1.5 0 100 3 1.5 1.5 0 000-3z' },

  // 数据源
  { keywords: ['数据源管理', '数据源'], path: 'M4 6a2 2 0 012-2h12a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2V6zM4 16a2 2 0 012-2h12a2 2 0 012 2v2a2 2 0 01-2 2H6a2 2 0 01-2-2v-2zM6 11h12' },

  // 视频创作
  { keywords: ['素材库'], path: 'M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z' },
  { keywords: ['视频库'], path: 'M4 4h16v16H4zM10 9l5 3-5 3V9z' },
  { keywords: ['提示词库', '提示词'], path: 'M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z' },
  { keywords: ['视频创作', '视频'], path: 'M4 4h16v16H4zM10 9l5 3-5 3V9z' },
]

// 默认图标：通用文档
const DEFAULT_ICON = 'M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8l-6-6zM14 2v6h6M9 13h6M9 17h6'

const iconPath = computed(() => {
  // 1) route 前缀匹配（主键，与语言无关）
  const route = (props.route || '').trim()
  if (route) {
    for (const rule of ROUTE_RULES) {
      for (const prefix of rule.prefixes) {
        if (route === prefix || route.startsWith(prefix)) {
          return rule.path
        }
      }
    }
  }

  // 2) title 关键字匹配（兜底；始终用原始中文 title，不用译文）
  const title = (props.title || '').trim()
  if (title) {
    for (const rule of TITLE_RULES) {
      for (const kw of rule.keywords) {
        if (title.includes(kw)) {
          return rule.path
        }
      }
    }
  }

  // 3) 默认
  return DEFAULT_ICON
})
</script>
