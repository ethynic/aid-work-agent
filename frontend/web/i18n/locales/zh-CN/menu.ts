/**
 * zh-CN 侧边栏/顶栏文案（P0.5 试点抽取）
 *
 * 覆盖：MenuSidebar 静态标签（主菜单/flyout 子菜单/会话列表/用户菜单/主题名）、
 * AppHeader（返回/切换侧边栏/主智能体默认名）。
 * 数字员工业务子菜单（business_pages）与租户名来自 DB 数据，不在前端翻译范围。
 */

export default {
  collapse: '收起侧边栏',
  back: '返回',
  toggleSidebar: '切换侧边栏',
  mainAgent: 'CEO智能体',
  defaultTitle: '工作助理',
  defaultUser: '用户',
  newSession: '新会话',
  myAgents: '我的数字员工',
  agents: '数字员工',
  loading: '加载中...',
  sidebarAria: '侧栏列表',
  tabs: {
    recent: '最近',
    scheduled: '定时任务',
  },
  sessions: {
    empty: '暂无会话记录',
    done: '已完成',
    moreActions: '更多操作',
    expandMore: '展开更多（{count}）',
    collapseList: '收起',
    allSessions: '全部历史会话',
    renameTitle: '重命名会话',
    renamePlaceholder: '输入会话标题',
  },
  context: {
    rename: '重命名',
    delete: '删除',
  },
  scheduled: {
    loadFailed: '定时任务加载失败',
    retry: '重试',
    empty: '暂无定时任务',
    loading: '加载中…',
    summaryNext: '{status} · 下次 {time}',
    summary: '{status} · {schedule}',
    statusActive: '执行中',
    statusPaused: '已暂停',
    statusCompleted: '已完成',
    statusExpired: '已过期',
  },
  primary: {
    experience: '经验中心',
    knowledge: '知识中心',
    connection: '连接中心',
    admin: '管理菜单',
  },
  experience: {
    dailyReport: '工作日报',
    workOutcomes: '工作成果',
    wecomCustomers: '微信接待客户',
    officeSessions: '办公软件会话',
    webSessions: '网页端会话',
    webcCustomers: '官网接待客户',
  },
  knowledge: {
    kb: '知识库',
  },
  admin: {
    users: '用户管理',
    settings: '企业设置',
    tokenUsage: 'Token 用量',
    creditUsage: '积分用量',
    recharge: '充值记录',
    replyStyles: '回复风格',
    behaviorLogs: '行为日志',
    abuseCenter: '防滥用中心',
    notificationRules: '通知规则',
  },
  connection: {
    apiConfig: 'API配置',
    channels: '渠道配置',
    wechatMp: '公众号内容',
    localTools: '连接电脑',
    wecomAgent: '企业微信Agent',
    weixinAgent: '微信 Agent',
    xiaohongshuAgent: '小红书智能体',
    externalSystems: '外部系统',
    connectEmail: '连接邮箱',
    hongtaoShop: '商城产品同步',
    lyjyEmployment: '就业数据同步',
    sccyPolicy: '创业政策同步',
  },
  userMenu: {
    theme: '颜色主题',
    settings: '设置',
    notifications: '通知设置',
    changePassword: '修改密码',
  },
  theme: {
    blue: '商务蓝',
    gray: '石墨灰',
    pine: '墨松绿',
    burgundy: '紫檀红',
    bamboo: '翠竹绿',
    iris: '凌霄紫',
    sunrise: '旭日橙',
    peony: '牡丹红',
  },
}
