/**
 * zh-CN 社媒运营域文案（事实源，en 从它翻译）
 *
 * 覆盖组件：social-media/AccountPublishWorkbench.vue
 * key 规范：socialMedia.<区域>.<语义名>；platform/capability/publishStatus/publishMode
 * 子键直接使用后端存储值，未知值由组件层原样返回（业务数据不翻译）。
 * 通用词复用 common.*（刷新/保存中... 等）。
 * 业务数据（账号名、社媒帖子文案、示例草稿内容、后端返回动态文本）不翻译。
 */

export default {
  header: {
    title: '账号与发布',
  },
  hero: {
    platform: '微信公众号 / 微信视频号',
    tagline: '计划、审核、发布和数据统一看板',
  },
  stats: {
    accounts: '账号',
    plans: '内容计划',
    jobs: '发布任务',
  },
  action: {
    createDemo: '创建示例草稿',
    verify: '验证',
    saveAccount: '保存账号',
    createPlan: '创建计划',
    creating: '创建中...',
  },
  form: {
    platform: '平台',
    accountName: '账号名称',
    externalId: '外部账号 ID',
    planName: '计划名称',
    goal: '目标',
    accountNamePlaceholder: '例如：品牌服务号',
    externalIdPlaceholder: 'AppID 或账号标识',
    planNamePlaceholder: '本周品牌内容运营',
    goalPlaceholder: '获客、转化、活动预热',
  },
  card: {
    bindAccount: '绑定平台账号',
    createPlan: '创建周计划',
    capabilities: '账号能力',
    publishQueue: '发布队列',
    analytics: '运营数据',
  },
  table: {
    account: '账号',
    platform: '平台',
    capability: '能力',
    status: '状态',
  },
  platform: {
    wechat_official: '微信公众号',
    wechat_channels: '微信视频号',
    unknown: '未知平台',
  },
  capability: {
    account_credentials: '凭证绑定',
    remote_draft: '远端草稿',
    api_publish: 'API 发布',
    assisted_publish: '辅助发布',
    scheduled_publish: '定时',
    publish_status: '状态回查',
    api_analytics: '数据同步',
    data_import: '数据导入',
  },
  publishStatus: {
    scheduled: '已排期',
    queued: '待发布',
    submitted: '平台已受理',
    published: 'API 已发布',
    ready_for_manual_publish: '待人工发布',
    manually_confirmed: '人工确认',
    status_unknown: '状态未知',
    failed: '失败',
    cancelled: '已取消',
  },
  publishMode: {
    immediate: '立即发布',
    scheduled: '定时发布',
    assisted: '辅助发布',
  },
  analytics: {
    byPlatform: '平台账号分布',
    byStatus: '发布状态分布',
    noData: '暂无数据',
    join: '，',
  },
  empty: {
    accounts: '暂无账号',
    jobs: '暂无发布任务',
  },
  msg: {
    pleaseAccountName: '请填写账号名称',
    saveFailed: '保存失败',
    accountSaved: '账号已保存',
    saveAccountFailed: '保存账号失败',
    pleasePlanName: '请填写计划名称',
    createFailed: '创建失败',
    planCreated: '计划已创建',
    createPlanFailed: '创建计划失败',
    verifyFailed: '验证失败',
    capabilitiesRefreshed: '账号能力已刷新',
    needAccount: '请先绑定至少一个平台账号',
    masterCreateFailed: '母版创建失败',
    variantCreateFailed: '平台版本创建失败',
    publishUnsupported: '该账号暂不支持发布（连接器为 stub，待真实 HTTP 实现后可用）',
    demoQueued: '示例草稿已进入发布队列',
    demoFailed: '示例流程失败',
  },
}
