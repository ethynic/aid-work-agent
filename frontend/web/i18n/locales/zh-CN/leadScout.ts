/**
 * zh-CN：AI寻客记录页文案，覆盖：
 * aiLeadScout/ScoutContactList.vue（寻客联系人坐标列表 + 证据详情侧栏）
 *
 * zh-CN 是事实源，en 从它翻译；key 差集由 CI 校验（npm run check:i18n）。
 */

export default {
  "filter": {
    "query": "查询",
    "reset": "重置",
    "allRuns": "全部批次",
    "allChannels": "全部渠道",
    "allStatus": "全部状态",
    "keywordPlaceholder": "公司 / 联系人 / 号码"
  },
  "column": {
    "company": "公司",
    "contact": "联系人",
    "jobTitle": "职务",
    "value": "号码 / 邮箱",
    "phoneType": "类型",
    "status": "校验",
    "importedAt": "导入时间"
  },
  "enums": {
    "channel": {
      "email": "邮箱",
      "call": "电话"
    },
    "status": {
      "ready": "校验通过",
      "needs_verification": "待核验",
      "suppressed": "免打扰",
      "company_cap": "超公司上限"
    },
    "phoneType": {
      "mobile": "手机",
      "landline": "固话",
      "toll_free": "400/800",
      "switchboard": "总机"
    },
    "source": {
      "official_site": "官网",
      "directory": "名录黄页",
      "social_profile": "社媒主页",
      "public_document": "公开文档",
      "verified_pattern": "已核验规则",
      "manual": "人工录入",
      "guessed": "推断"
    },
    "confidence": {
      "high": "高",
      "medium": "中",
      "low": "低"
    }
  },
  "phone": {
    "show": "点击显示完整号码",
    "hide": "点击隐藏号码"
  },
  "empty": {
    "noContacts": "暂无寻客记录，去对话里让 AI 寻客助手挖一批联系方式吧"
  },
  "export": {
    "button": "导出",
    "exporting": "导出中…",
    "failed": "导出失败，请稍后重试",
    "filename": "寻客记录.xlsx"
  },
  "detail": {
    "title": "坐标详情",
    "basicInfo": "基本信息",
    "company": "公司：",
    "contact": "联系人：",
    "jobTitle": "职务：",
    "industry": "行业：",
    "region": "地区：",
    "channelLabel": "渠道：",
    "value": "号码 / 邮箱：",
    "phoneType": "号码类型：",
    "verifyStatus": "校验结论：",
    "evidenceSection": "来源与证据",
    "source": "来源：",
    "confidence": "置信度：",
    "sourceUrl": "来源链接",
    "excerpt": "页面摘录",
    "statusNote": "校验说明",
    "notes": "备注"
  }
}
