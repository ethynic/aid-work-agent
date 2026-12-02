/**
 * en 售后服务域文案（与 zh-CN/afterSales.ts key 一一对应，key 差集由 CI 校验）
 *
 * 术语：工单 = Ticket、退换货 = Return/Exchange、处理结果 = Resolution。
 * status/returnStatus/category/priority/senderType 子键使用后端存储值，未知值由组件层原样返回。
 */

export default {
  page: {
    ticketTitle: 'After-sales Tickets',
    ticketDesc: 'Full lifecycle management of after-sales tickets',
    returnTitle: 'Return & Exchange Records',
    returnDesc: 'Return/exchange requests and handling records',
  },
  stats: {
    total: 'Total Tickets',
    open: 'Pending',
    inProgress: 'In Progress',
    resolved: 'Resolved',
  },
  status: {
    open: 'Pending',
    in_progress: 'In Progress',
    resolved: 'Resolved',
    closed: 'Closed',
  },
  returnStatus: {
    pending: 'Pending',
    approved: 'Approved',
    processing: 'Processing',
    completed: 'Completed',
    rejected: 'Rejected',
  },
  category: {
    order_issue: 'Order Issue',
    return: 'Return',
    exchange: 'Exchange',
    repair: 'Repair',
    usage: 'Usage Issue',
    other: 'Other',
  },
  priority: {
    low: 'Low',
    normal: 'Normal',
    high: 'High',
    urgent: 'Urgent',
  },
  senderType: {
    customer: 'Customer',
    agent: 'AI Assistant',
    system: 'System',
  },
  type: {
    return: 'Return',
    exchange: 'Exchange',
  },
  filter: {
    allStatus: 'All Statuses',
    allCategory: 'All Categories',
    allPriority: 'All Priorities',
    allType: 'All Types',
    ticketSearchPlaceholder: 'Search ticket content, ticket ID...',
    returnSearchPlaceholder: 'Search order no., reason...',
    query: 'Search',
    reset: 'Reset',
  },
  col: {
    ticketId: 'Ticket ID',
    category: 'Category',
    priority: 'Priority',
    status: 'Status',
    description: 'Description',
    messageCount: 'Messages',
    createdAt: 'Created',
    recordId: 'Record ID',
    orderId: 'Order No.',
    type: 'Type',
    reason: 'Reason',
    refundAmount: 'Refund Amount',
  },
  ticketDetail: {
    title: 'Ticket Details',
    basicInfo: 'Basic Info',
    ticketId: 'Ticket ID: ',
    category: 'Category: ',
    status: 'Status: ',
    priority: 'Priority: ',
    orderId: 'Order ID: ',
    createdAt: 'Created: ',
    updatedAt: 'Updated: ',
    description: 'Description',
    resolution: 'Resolution',
    messages: 'Messages ({count})',
    noMessages: 'No messages yet',
  },
  empty: {
    tickets: 'No ticket data',
    returns: 'No return/exchange records',
  },
  msg: {
    loadDetailFailed: 'Failed to load details',
  },
}
