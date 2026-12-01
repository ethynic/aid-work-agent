/**
 * zh-CN：获客与跟进批次（B8）文案，覆盖：
 * aiLeadGen/ 六组件（LeadList/ContactList/CampaignList/EmailList/ReplyList/MessageBodyModal）
 * + followup/ 三组件（LeadManager/SalesRepManager/FollowupRecords）
 *
 * zh-CN 是事实源，en 从它翻译；key 差集由 CI 校验（npm run check:i18n）。
 */

export default {
  "shared": {
    "filter": {
      "query": "查询",
      "reset": "重置",
      "allCampaigns": "全部活动",
      "allStatus": "全部状态"
    },
    "column": {
      "status": "状态",
      "source": "来源",
      "subject": "主题",
      "createdAt": "创建时间"
    },
    "section": {
      "basicInfo": "基本信息",
      "links": "链接",
      "notes": "备注"
    },
    "label": {
      "status": "状态：",
      "source": "来源："
    },
    "enums": {
      "leadStatus": {
        "new": "新线索",
        "qualified": "已合格",
        "rejected": "已排除",
        "contacted": "已联系"
      },
      "campaignStatus": {
        "draft": "草稿",
        "searching": "搜索中",
        "drafting": "撰写中",
        "awaiting_review": "待审核",
        "sending": "发送中",
        "paused": "已暂停",
        "completed": "已完成",
        "failed": "失败"
      },
      "sendMode": {
        "review": "人工审核",
        "auto": "全自动"
      },
      "emailStatus": {
        "draft": "草稿",
        "approved": "已批准",
        "sending": "发送中",
        "sent": "已发送",
        "failed": "发送失败",
        "bounced": "退信"
      },
      "emailSource": {
        "official_site": "官网",
        "directory": "名录",
        "verified_pattern": "验证模板",
        "guessed": "推测",
        "manual": "手动录入"
      },
      "emailType": {
        "personal": "个人",
        "department": "部门",
        "generic": "通用",
        "unknown": "未知"
      },
      "confidence": {
        "high": "高",
        "medium": "中",
        "low": "低"
      },
      "relevance": {
        "relevant": "相关",
        "generic": "泛用",
        "unknown": "未知"
      },
      "intent": {
        "interested": "有意向",
        "info_request": "索要资料",
        "refused": "拒绝",
        "irrelevant": "无关",
        "unclear": "不明确"
      },
      "channel": {
        "email": "邮箱",
        "sms": "短信",
        "call": "电话",
        "whatsapp": "WhatsApp",
        "telegram": "Telegram",
        "wechat": "微信",
        "line": "LINE",
        "kakao": "KakaoTalk",
        "linkedin": "LinkedIn",
        "x": "X",
        "facebook": "Facebook",
        "instagram": "Instagram",
        "qq": "QQ",
        "weixin_channels": "视频号",
        "weibo": "微博",
        "douyin": "抖音",
        "xiaohongshu": "小红书",
        "zhihu": "知乎",
        "bilibili": "B站"
      }
    },
    "query": "查询",
    "reset": "重置",
    "noFollowupRecords": "暂无跟进记录",
    "field": {
      "companyName": "公司名称",
      "contactName": "联系人"
    },
    "followupType": {
      "phone": "电话",
      "email": "邮件",
      "visit": "拜访",
      "wechat": "微信",
      "aiCall": "AI外呼",
      "other": "其他"
    },
    "outcome": {
      "positive": "积极",
      "neutral": "中性",
      "negative": "消极"
    }
  },
  "leadList": {
    "filter": {
      "keywordPlaceholder": "搜索公司、国家、行业、网站..."
    },
    "action": {
      "profile": "综述"
    },
    "empty": {
      "noLeads": "暂无线索公司"
    },
    "profile": {
      "title": "{name} · 企业业务综述",
      "titleFallback": "企业业务综述",
      "empty": "暂无业务综述"
    },
    "detail": {
      "title": "线索详情",
      "companyName": "公司名称：",
      "countryCity": "国家/城市：",
      "industry": "行业：",
      "employees": "员工规模：",
      "founded": "成立年份：",
      "score": "评分：",
      "rejectReason": "排除原因：",
      "campaign": "所属活动：",
      "website": "官网："
    },
    "column": {
      "companyName": "公司名称",
      "countryCity": "国家/城市",
      "industry": "行业",
      "score": "评分",
      "summary": "业务综述"
    }
  },
  "contactList": {
    "filter": {
      "allConfidence": "全部置信度",
      "allSources": "全部来源",
      "keywordPlaceholder": "搜索姓名、职务、邮箱、职能..."
    },
    "phone": {
      "hide": "点击隐藏",
      "show": "点击查看完整号码"
    },
    "empty": {
      "noContacts": "暂无联系人"
    },
    "detail": {
      "title": "联系人详情",
      "name": "姓名：",
      "jobTitle": "职务：",
      "email": "邮箱：",
      "function": "职能：",
      "language": "语言：",
      "phone": "电话：",
      "company": "所属公司：",
      "emailQuality": "邮箱质量",
      "confidence": "置信度：",
      "type": "类型：",
      "relevance": "相关性："
    },
    "column": {
      "name": "姓名",
      "jobTitle": "职务",
      "phone": "手机号",
      "email": "邮箱",
      "channels": "其他渠道",
      "emailFunction": "职能",
      "confidence": "置信度"
    }
  },
  "campaignList": {
    "filter": {
      "allModes": "全部模式",
      "keywordPlaceholder": "搜索活动名称、简报、地区..."
    },
    "empty": {
      "noCampaigns": "暂无获客活动"
    },
    "detail": {
      "title": "活动详情",
      "name": "活动名称：",
      "targetRegion": "目标地区：",
      "dailyLimit": "日发送上限：",
      "sendMode": "发送模式：",
      "replyMailbox": "回信邮箱：",
      "mailboxLevel": "邮箱层级：",
      "createdAt": "创建时间：",
      "schedulerTask": "调度任务："
    },
    "mailboxLevel": {
      "tenant": "租户邮箱",
      "user": "个人邮箱"
    },
    "section": {
      "brief": "需求简报",
      "related": "关联数据"
    },
    "related": {
      "viewLeads": "查看线索",
      "viewContacts": "查看联系人",
      "viewEmails": "查看邮件",
      "viewReplies": "查看回复"
    },
    "column": {
      "name": "活动名称",
      "targetRegion": "目标地区",
      "sendMode": "发送模式",
      "dailyLimit": "日限额",
      "replyMailbox": "回信邮箱"
    }
  },
  "emailList": {
    "filter": {
      "keywordPlaceholder": "搜索主题、Message-ID..."
    },
    "open": {
      "count": "打开 {count} 次"
    },
    "action": {
      "body": "正文"
    },
    "empty": {
      "noEmails": "暂无邮件记录"
    },
    "column": {
      "recipient": "收件人",
      "open": "打开",
      "sentAt": "发送时间",
      "error": "错误"
    }
  },
  "replyList": {
    "filter": {
      "allIntents": "全部意图",
      "keywordPlaceholder": "搜索发件人、主题、摘要..."
    },
    "notified": {
      "yes": "是",
      "no": "否"
    },
    "action": {
      "body": "原文"
    },
    "empty": {
      "noReplies": "暂无回复记录"
    },
    "column": {
      "fromAddr": "发件人",
      "intent": "意向",
      "intentSummary": "摘要",
      "notified": "已通知",
      "receivedAt": "接收时间"
    }
  },
  "messageBodyModal": {
    "title": {
      "email": "邮件正文",
      "reply": "回复原文"
    },
    "bodyTitle": "正文",
    "emptyBody": "（无正文）",
    "loadFailed": "加载正文失败",
    "field": {
      "campaign": "活动：",
      "recipient": "收件人：",
      "subjectA": "主题A：",
      "subjectB": "主题B：",
      "abGroup": "A/B 分组：",
      "sentAt": "发送时间：",
      "errorInfo": "错误信息：",
      "messageId": "Message-ID：",
      "contact": "联系人：",
      "fromAddr": "发件人：",
      "subject": "主题：",
      "receivedAt": "接收时间：",
      "intentSummary": "意图摘要："
    }
  },
  "leadManager": {
    "title": "线索管理",
    "subtitle": "销售线索全生命周期管理",
    "actions": {
      "import": "导入",
      "export": "导出",
      "addLead": "添加线索"
    },
    "stage": {
      "new": "新线索",
      "contacting": "联系中",
      "qualified": "有意向",
      "proposal": "方案中",
      "negotiation": "谈判中",
      "won": "成交",
      "lost": "丢失"
    },
    "stats": {
      "won": "已成交",
      "total": "总活跃",
      "overdueFollowups": "{count} 条逾期跟进"
    },
    "filter": {
      "allStages": "全部阶段",
      "allStatus": "全部状态",
      "active": "活跃",
      "converted": "已转化",
      "lost": "已丢失",
      "searchPlaceholder": "搜索公司名、联系人、电话..."
    },
    "fields": {
      "phone": "电话",
      "email": "邮箱",
      "industry": "行业",
      "region": "地区",
      "notes": "备注"
    },
    "form": {
      "phCompanyName": "请输入公司名称",
      "phContactName": "请输入联系人",
      "phPhone": "请输入电话",
      "phEmail": "请输入邮箱",
      "phIndustry": "请输入行业",
      "phRegion": "请输入地区",
      "confirmAdd": "确认添加",
      "adding": "添加中..."
    },
    "table": {
      "overdue": "逾期",
      "stage": "阶段",
      "score": "评分",
      "nextFollowup": "下次跟进",
      "createdAt": "创建时间"
    },
    "empty": {
      "noData": "暂无线索数据"
    },
    "detail": {
      "title": "线索详情",
      "basicInfo": "基本信息",
      "company": "公司：",
      "contact": "联系人：",
      "phone": "电话：",
      "email": "邮箱：",
      "industry": "行业：",
      "region": "地区：",
      "currentStage": "当前阶段",
      "scoreOf": "评分 {score}/100",
      "stageActions": "阶段操作",
      "recordsTitle": "跟进记录"
    },
    "outcome": {
      "noResponse": "未回复"
    },
    "confirmDeleteLead": "确定要删除线索「{name}」吗？",
    "errors": {
      "fillRequired": "请至少填写公司名称或联系人",
      "addFailed": "添加失败",
      "loadDetailFailed": "加载详情失败",
      "changeStageFailed": "变更阶段失败",
      "deleteFailed": "删除失败",
      "exportWip": "导出功能开发中"
    }
  },
  "salesRepManager": {
    "title": "销售人员管理",
    "subtitle": "销售团队与分配规则管理",
    "actions": {
      "addRule": "新增规则",
      "addRep": "添加销售"
    },
    "sections": {
      "reps": "销售人员",
      "rules": "分配规则"
    },
    "state": {
      "active": "活跃",
      "disabled": "停用",
      "enabled": "启用"
    },
    "card": {
      "region": "负责区域:",
      "activeLeads": "活跃线索:"
    },
    "empty": {
      "noReps": "暂无销售人员",
      "noRules": "暂无分配规则"
    },
    "ruleTable": {
      "name": "规则名称",
      "type": "类型",
      "priority": "优先级",
      "status": "状态",
      "autoAssign": "自动分配"
    },
    "yes": "是",
    "no": "否",
    "repModal": {
      "editTitle": "编辑销售人员",
      "addTitle": "添加销售人员",
      "userId": "系统用户ID",
      "name": "姓名",
      "department": "部门",
      "role": "角色",
      "maxLeads": "最大线索配额",
      "region": "负责区域",
      "phUserId": "输入用户ID",
      "phName": "输入姓名",
      "phDepartment": "部门",
      "phRegion": "如：华东"
    },
    "ruleModal": {
      "title": "新增分配规则",
      "name": "规则名称",
      "type": "规则类型",
      "priority": "优先级",
      "autoAssign": "自动分配",
      "phName": "如：华东区负载均衡"
    },
    "role": {
      "sales": "销售",
      "manager": "经理",
      "director": "总监"
    },
    "ruleType": {
      "loadBalance": "负载均衡",
      "roundRobin": "轮询分配",
      "regionBased": "按区域分配",
      "skillBased": "按技能分配",
      "manual": "手动分配"
    },
    "confirmDeactivate": "确定停用 {name}？",
    "errors": {
      "fillUserAndName": "请填写用户ID和姓名",
      "saveFailed": "保存失败",
      "fillRuleName": "请填写规则名称"
    }
  },
  "followupRecords": {
    "title": "跟进记录",
    "subtitle": "客户跟进全记录与质量追踪",
    "filter": {
      "allTypes": "全部类型",
      "to": "至"
    },
    "labels": {
      "followupType": "跟进类型",
      "content": "跟进内容",
      "qualityScore": "质量评分",
      "followupAt": "跟进时间"
    },
    "table": {
      "outcome": "结果"
    },
    "notEvaluated": "未评估",
    "evaluate": "评估",
    "evaluating": "评估中...",
    "detail": {
      "title": "跟进记录详情",
      "outcome": "跟进结果",
      "duration": "跟进时长",
      "durationMinutes": "{n} 分钟",
      "aiCall": "AI 外呼详情",
      "callId": "通话ID",
      "callSentiment": "通话情感",
      "aiSummary": "AI 总结",
      "transcript": "通话转写",
      "nextAction": "下一步计划"
    },
    "outcome": {
      "noResponse": "无响应"
    }
  }
}
