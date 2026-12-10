/**
 * en 工作日报/成果域文案（与 zh-CN/reports.ts key 一一对应，key 差集由 CI 校验）
 *
 * 术语表见 docs/system/i18n-terminology.md；空间敏感位置用短译法。
 */

export default {
  type: {
    daily: 'Daily Report',
    weekly: 'Weekly Report',
    monthly: 'Monthly Report',
  },
  scope: {
    personal: 'Personal',
    team: 'Team',
  },
  daily: {
    title: 'Work Reports',
    menu: {
      pushSettings: 'Push Settings',
    },
    action: {
      regenerate: 'Regenerate',
      regenerating: 'Generating...',
    },
    hint: {
      creditCost: 'Generating a {type} consumes a small amount of credits.',
      creditCostTeam: 'Generating a team {type} consumes a small amount of credits.',
      truncated:
        'Due to the large data volume ({members} members / {dialogs} conversations entered the AI summarization), this report is based on a subset of representative conversations; aggregated metrics are complete.',
    },
    metric: {
      activeUsers: 'Active Employees',
      activeRate: 'Active rate {rate}',
      totalDialogs: 'Total Conversations',
      totalCredits: 'Total Credits',
      totalSavedTime: 'Total Time Saved',
      typeDialogs: '{type} Conversations',
      credits: 'Credits Used',
      estimatedSavedTime: 'Estimated Time Saved',
      agentCount: 'Digital Employees',
    },
    unit: {
      minutes: 'min',
    },
    summary: {
      title: '{scope} {type} Work Summary',
      newlyGenerated: 'New',
      agentUsage: 'Digital Employee Usage',
      toolUsage: 'Tool Usage',
      activeRanking: 'Active Employee Ranking',
      noActiveUsers: 'No active employees',
      channelDistribution: 'Channel Distribution',
    },
    col: {
      user: 'User',
      dialogCount: 'Conversations',
      creditCost: 'Credits',
      savedMinutes: 'Time Saved (min)',
      usageLevel: 'Usage Level',
    },
    usageLevel: {
      high: 'High',
      active: 'Active',
      normal: 'Regular',
      low: 'Light',
    },
    meta: {
      line: 'Report ID: {id} · Model: {model} · Credits: {credits} · Generated at: {time}',
    },
    empty: {
      team: 'No team {type} yet. Click "Regenerate" to create one.',
      today: 'No conversations today; unable to generate the daily report.',
      date: 'No report for this date. Click "Regenerate" to try generating one.',
    },
    confirm: {
      regenerate: 'Regenerate {type}? This consumes a small amount of credits.',
      regenerateTeam: 'Regenerate team {type}? This consumes a small amount of credits.',
    },
    error: {
      regenerateFailed: 'Regeneration failed',
    },
  },
  outcomes: {
    title: 'Work Outcomes',
    menu: {
      runReviewYesterday: 'Review Yesterday',
    },
    filter: {
      allTypes: 'All Types',
      allSources: 'All Sources',
      allAgents: 'All Agents',
      mainAgent: 'Main Agent',
      searchPlaceholder: 'Search summaries...',
      query: 'Search',
      reset: 'Reset',
    },
    col: {
      summary: 'Summary',
      file: 'File',
      type: 'Type',
      source: 'Source',
      agent: 'Agent',
      channel: 'Channel',
      createdAt: 'Created At',
    },
    action: {
      downloadFile: 'Download File',
    },
    empty: 'No work outcomes yet',
    stats: {
      total: 'Total Outcomes',
      fileDelivery: 'File Deliveries',
      businessAction: 'Business Actions',
      reviewOutput: 'Review Outputs',
      recentBatch: 'Latest batch: {id}',
    },
    typeLabel: {
      file: 'File Delivery',
      action: 'Business Action',
      decision: 'Decision Advice',
      other: 'Other',
    },
    sourceLabel: {
      cp_realtime: 'Real-time',
      scheduled_review: 'Scheduled Review',
      manual: 'Manual',
    },
    channelLabel: {
      web_c: 'Website Service',
      wecom: 'WeCom',
      dingtalk: 'DingTalk',
      feishu: 'Feishu',
      wecom_kf: 'WeCom Service',
    },
    detail: {
      title: 'Work Outcome Details',
      outcomeId: 'Outcome ID: ',
      type: 'Type: ',
      source: 'Source: ',
      agent: 'Agent: ',
      channel: 'Channel: ',
      createdAt: 'Created At: ',
      fileName: 'File Name: ',
      reviewBatch: 'Review Batch: ',
      sessionId: 'Session ID: ',
      chatRecordId: 'Chat Record ID: ',
      summary: 'Summary',
      metadata: 'Metadata',
    },
    confirm: {
      delete: 'Delete this work outcome "{summary}..."?',
      runReview: 'Manually trigger a review of yesterday\'s work outcomes? This consumes a small amount of LLM credits.',
    },
    notify: {
      reviewTriggered: 'Review task triggered. Batch ID: {batchId}\nClick Refresh to view new outcomes.',
    },
    error: {
      deleteFailed: 'Delete failed: {message}',
      reviewFailed: 'Failed to trigger review: {message}',
    },
  },
  pushSettings: {
    title: 'Report Push Settings',
    hint: 'Generating daily, weekly, or monthly reports consumes a small amount of credits.',
    personal: {
      title: 'Personal Report Push',
      disableHint: 'Once disabled, you will no longer receive personal daily/weekly/monthly report pushes',
    },
    team: {
      title: 'Team Report Push',
      disableHint: 'Admin only; once disabled, you will no longer receive team daily/weekly/monthly report pushes',
    },
    form: {
      subscribeTypes: 'Report Types (multiple allowed)',
      pushChannels: 'Push Channels',
      pushTime: 'Push Time',
    },
    channelLabel: {
      in_app: 'In App',
      wecom: 'WeCom',
      email: 'Email',
    },
    error: {
      loadFailed: 'Failed to load push settings',
      saveFailed: 'Failed to save push settings',
    },
  },
}
