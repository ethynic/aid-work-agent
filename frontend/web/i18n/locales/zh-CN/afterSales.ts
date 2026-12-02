/**
 * zh-CN 售后服务域文案（事实源，en 从它翻译）
 *
 * 覆盖组件：after-sales/TicketList.vue、after-sales/ReturnList.vue
 * key 规范：afterSales.<区域>.<语义名>；状态/分类/优先级子键直接使用后端存储值，
 * 未知值由组件层原样返回（业务数据不翻译）。
 * 通用词复用 common.*（详情/关闭/序号/操作/加载中... 等）。
 * 业务数据（工单内容、退换货原因、后端返回动态文本）不翻译。
 */

export default {
  page: {
    ticketTitle: '售后工单',
    ticketDesc: '售后工单全生命周期管理',
    returnTitle: '退换货记录',
    returnDesc: '退换货申请与处理记录',
  },
  stats: {
    total: '总工单',
    open: '待处理',
    inProgress: '处理中',
    resolved: '已解决',
  },
  status: {
    open: '待处理',
    in_progress: '处理中',
    resolved: '已解决',
    closed: '已关闭',
  },
  returnStatus: {
    pending: '待处理',
    approved: '已批准',
    processing: '处理中',
    completed: '已完成',
    rejected: '已拒绝',
  },
  category: {
    order_issue: '订单问题',
    return: '退货',
    exchange: '换货',
    repair: '维修',
    usage: '使用问题',
    other: '其他',
  },
  priority: {
    low: '低',
    normal: '普通',
    high: '高',
    urgent: '紧急',
  },
  senderType: {
    customer: '客户',
    agent: 'AI助手',
    system: '系统',
  },
  type: {
    return: '退货',
    exchange: '换货',
  },
  filter: {
    allStatus: '全部状态',
    allCategory: '全部分类',
    allPriority: '全部优先级',
    allType: '全部类型',
    ticketSearchPlaceholder: '搜索工单内容、工单ID...',
    returnSearchPlaceholder: '搜索订单号、原因...',
    query: '查询',
    reset: '重置',
  },
  col: {
    ticketId: '工单ID',
    category: '分类',
    priority: '优先级',
    status: '状态',
    description: '问题描述',
    messageCount: '消息数',
    createdAt: '创建时间',
    recordId: '记录ID',
    orderId: '订单号',
    type: '类型',
    reason: '原因',
    refundAmount: '退款金额',
  },
  ticketDetail: {
    title: '工单详情',
    basicInfo: '基本信息',
    ticketId: '工单ID：',
    category: '分类：',
    status: '状态：',
    priority: '优先级：',
    orderId: '订单ID：',
    createdAt: '创建时间：',
    updatedAt: '更新时间：',
    description: '问题描述',
    resolution: '处理结果',
    messages: '消息记录 ({count})',
    noMessages: '暂无消息记录',
  },
  empty: {
    tickets: '暂无工单数据',
    returns: '暂无退换货记录',
  },
  msg: {
    loadDetailFailed: '加载详情失败',
  },
}
