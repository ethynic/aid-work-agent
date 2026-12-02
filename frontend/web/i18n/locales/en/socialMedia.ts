/**
 * en 社媒运营域文案（与 zh-CN/socialMedia.ts key 一一对应，key 差集由 CI 校验）
 *
 * 术语：发布队列 = Publish Queue、辅助发布 = Assisted Publish、状态回查 = Status Callback。
 * platform/capability/publishStatus/publishMode 子键使用后端存储值，未知值由组件层原样返回。
 */

export default {
  header: {
    title: 'Accounts & Publishing',
  },
  hero: {
    platform: 'WeChat Official Account / WeChat Channels',
    tagline: 'Unified board for planning, review, publishing and analytics',
  },
  stats: {
    accounts: 'Accounts',
    plans: 'Content Plans',
    jobs: 'Publish Jobs',
  },
  action: {
    createDemo: 'Create Sample Draft',
    verify: 'Verify',
    saveAccount: 'Save Account',
    createPlan: 'Create Plan',
    creating: 'Creating...',
  },
  form: {
    platform: 'Platform',
    accountName: 'Account Name',
    externalId: 'External Account ID',
    planName: 'Plan Name',
    goal: 'Goal',
    accountNamePlaceholder: 'e.g. Brand Service Account',
    externalIdPlaceholder: 'AppID or account identifier',
    planNamePlaceholder: 'Brand content ops of this week',
    goalPlaceholder: 'Acquisition, conversion, campaign warm-up',
  },
  card: {
    bindAccount: 'Bind Platform Account',
    createPlan: 'Create Weekly Plan',
    capabilities: 'Account Capabilities',
    publishQueue: 'Publish Queue',
    analytics: 'Analytics',
  },
  table: {
    account: 'Account',
    platform: 'Platform',
    capability: 'Capabilities',
    status: 'Status',
  },
  platform: {
    wechat_official: 'WeChat Official Account',
    wechat_channels: 'WeChat Channels',
    unknown: 'Unknown platform',
  },
  capability: {
    account_credentials: 'Credential Binding',
    remote_draft: 'Remote Draft',
    api_publish: 'API Publish',
    assisted_publish: 'Assisted Publish',
    scheduled_publish: 'Scheduled',
    publish_status: 'Status Callback',
    api_analytics: 'Analytics Sync',
    data_import: 'Data Import',
  },
  publishStatus: {
    scheduled: 'Scheduled',
    queued: 'Queued',
    submitted: 'Accepted by Platform',
    published: 'Published via API',
    ready_for_manual_publish: 'Awaiting Manual Publish',
    manually_confirmed: 'Manually Confirmed',
    status_unknown: 'Unknown Status',
    failed: 'Failed',
    cancelled: 'Cancelled',
  },
  publishMode: {
    immediate: 'Immediate',
    scheduled: 'Scheduled',
    assisted: 'Assisted',
  },
  analytics: {
    byPlatform: 'Accounts by Platform',
    byStatus: 'Jobs by Status',
    noData: 'No data',
    join: ', ',
  },
  empty: {
    accounts: 'No accounts yet',
    jobs: 'No publish jobs yet',
  },
  msg: {
    pleaseAccountName: 'Please enter the account name',
    saveFailed: 'Save failed',
    accountSaved: 'Account saved',
    saveAccountFailed: 'Failed to save account',
    pleasePlanName: 'Please enter the plan name',
    createFailed: 'Create failed',
    planCreated: 'Plan created',
    createPlanFailed: 'Failed to create plan',
    verifyFailed: 'Verification failed',
    capabilitiesRefreshed: 'Account capabilities refreshed',
    needAccount: 'Bind at least one platform account first',
    masterCreateFailed: 'Failed to create master',
    variantCreateFailed: 'Failed to create platform variant',
    publishUnsupported: 'This account does not support publishing yet (stub connector; available once real HTTP implementation lands)',
    demoQueued: 'Sample draft queued for publishing',
    demoFailed: 'Sample flow failed',
  },
}
