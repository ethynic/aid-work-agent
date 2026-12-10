/**
 * zh-CN 工作日报/成果域文案（事实源，en 从它翻译）
 *
 * 覆盖组件：reports/PersonalDailyReport.vue、reports/WorkOutcomes.vue、reports/ReportPushSettings.vue
 * key 规范：reports.<区域>.<语义名>；插值统一 {name} 占位符。
 * 通用词复用 common.*（保存/取消/删除/详情/刷新/下载/加载中/保存中 等）。
 */

export default {
  type: {
    daily: '日报',
    weekly: '周报',
    monthly: '月报',
  },
  scope: {
    personal: '个人',
    team: '团队',
  },
  daily: {
    title: '工作日报',
    menu: {
      pushSettings: '推送配置',
    },
    action: {
      regenerate: '重新生成',
      regenerating: '生成中...',
    },
    hint: {
      creditCost: '生成{type}会消耗少量积分。',
      creditCostTeam: '生成团队{type}会消耗少量积分。',
      truncated:
        '因数据量较大（{members} 个成员 / {dialogs} 条对话进入 AI 摘要），仅基于部分代表性对话生成，统计指标已完整聚合。',
    },
    metric: {
      activeUsers: '活跃员工',
      activeRate: '活跃率 {rate}',
      totalDialogs: '总对话数',
      totalCredits: '总消耗积分',
      totalSavedTime: '总节省时间',
      typeDialogs: '{type}对话数',
      credits: '消耗积分',
      estimatedSavedTime: '预估节省时间',
      agentCount: '数字员工数',
    },
    unit: {
      minutes: '分钟',
    },
    summary: {
      title: '{scope}{type}工作摘要',
      newlyGenerated: '新生成',
      agentUsage: '数字员工使用',
      toolUsage: '工具使用',
      activeRanking: '活跃员工排行',
      noActiveUsers: '暂无活跃员工',
      channelDistribution: '渠道分布',
    },
    col: {
      user: '用户',
      dialogCount: '对话数',
      creditCost: '消耗积分',
      savedMinutes: '节省时间(分)',
      usageLevel: '使用强度',
    },
    usageLevel: {
      high: '高频',
      active: '活跃',
      normal: '常规',
      low: '少量',
    },
    meta: {
      line: '报告 ID: {id} · 生成模型: {model} · 消耗积分: {credits} · 生成时间: {time}',
    },
    empty: {
      team: '暂无团队{type}，点击「重新生成」创建。',
      today: '今日暂无对话记录，无法生成日报。',
      date: '该日期暂无日报，可点击「重新生成」尝试生成。',
    },
    confirm: {
      regenerate: '确定重新生成{type}？将消耗少量积分。',
      regenerateTeam: '确定重新生成团队{type}？将消耗少量积分。',
    },
    error: {
      regenerateFailed: '重新生成失败',
    },
  },
  outcomes: {
    title: '工作成果',
    menu: {
      runReviewYesterday: '手动复盘昨天',
    },
    filter: {
      allTypes: '全部类型',
      allSources: '全部来源',
      allAgents: '全部智能体',
      mainAgent: '主智能体',
      searchPlaceholder: '搜索摘要...',
      query: '查询',
      reset: '重置',
    },
    col: {
      summary: '成果摘要',
      file: '文件',
      type: '类型',
      source: '来源',
      agent: '智能体',
      channel: '渠道',
      createdAt: '创建时间',
    },
    action: {
      downloadFile: '下载文件',
    },
    empty: '暂无工作成果数据',
    stats: {
      total: '总成果',
      fileDelivery: '文件交付',
      businessAction: '业务操作',
      reviewOutput: '复盘产出',
      recentBatch: '最近批次: {id}',
    },
    typeLabel: {
      file: '文件交付',
      action: '业务操作',
      decision: '决策建议',
      other: '其他',
    },
    sourceLabel: {
      cp_realtime: '实时登记',
      scheduled_review: '定时复盘',
      manual: '手动',
    },
    channelLabel: {
      web_c: '官网客服',
      wecom: '企微',
      dingtalk: '钉钉',
      feishu: '飞书',
      wecom_kf: '企微客服',
    },
    detail: {
      title: '工作成果详情',
      outcomeId: '成果 ID：',
      type: '类型：',
      source: '来源：',
      agent: '智能体：',
      channel: '渠道：',
      createdAt: '创建时间：',
      fileName: '文件名：',
      reviewBatch: '复盘批次：',
      sessionId: '会话 ID：',
      chatRecordId: '对话记录 ID：',
      summary: '摘要',
      metadata: '元数据',
    },
    confirm: {
      delete: '确定删除工作成果「{summary}...」？',
      runReview: '手动触发复盘昨天的工作成果？此操作会消耗少量 LLM 积分。',
    },
    notify: {
      reviewTriggered: '复盘任务已触发，批次 ID: {batchId}\n点击刷新查看新成果。',
    },
    error: {
      deleteFailed: '删除失败: {message}',
      reviewFailed: '触发复盘失败: {message}',
    },
  },
  pushSettings: {
    title: '报告推送配置',
    hint: '生成日报、周报、月报会消耗少量积分。',
    personal: {
      title: '个人报告推送',
      disableHint: '关闭后将不再接收个人日报/周报/月报推送',
    },
    team: {
      title: '团队报告推送',
      disableHint: '仅管理员可配置；关闭后将不再接收团队日报/周报/月报推送',
    },
    form: {
      subscribeTypes: '订阅类型（可复选）',
      pushChannels: '推送渠道',
      pushTime: '推送时间',
    },
    channelLabel: {
      in_app: '站内',
      wecom: '企业微信',
      email: '邮件',
    },
    error: {
      loadFailed: '加载推送配置失败',
      saveFailed: '保存推送配置失败',
    },
  },
}
