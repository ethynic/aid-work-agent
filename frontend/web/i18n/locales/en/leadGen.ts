/**
 * en：获客与跟进批次（B8）文案，key 与 zh-CN/leadGen.ts 一一对应。
 */

export default {
  "shared": {
    "filter": {
      "query": "Search",
      "reset": "Reset",
      "allCampaigns": "All campaigns",
      "allStatus": "All statuses"
    },
    "column": {
      "status": "Status",
      "source": "Source",
      "subject": "Subject",
      "createdAt": "Created At"
    },
    "section": {
      "basicInfo": "Basic Info",
      "links": "Links",
      "notes": "Notes"
    },
    "label": {
      "status": "Status: ",
      "source": "Source: "
    },
    "enums": {
      "leadStatus": {
        "new": "New Lead",
        "qualified": "Qualified",
        "rejected": "Rejected",
        "contacted": "Contacted"
      },
      "campaignStatus": {
        "draft": "Draft",
        "searching": "Searching",
        "drafting": "Drafting",
        "awaiting_review": "Pending Review",
        "sending": "Sending",
        "paused": "Paused",
        "completed": "Completed",
        "failed": "Failed"
      },
      "sendMode": {
        "review": "Manual Review",
        "auto": "Fully Automatic"
      },
      "emailStatus": {
        "draft": "Draft",
        "approved": "Approved",
        "sending": "Sending",
        "sent": "Sent",
        "failed": "Send Failed",
        "bounced": "Bounced"
      },
      "emailSource": {
        "official_site": "Official Site",
        "directory": "Directory",
        "verified_pattern": "Verified Pattern",
        "guessed": "Guessed",
        "manual": "Manual Entry"
      },
      "emailType": {
        "personal": "Personal",
        "department": "Department",
        "generic": "Generic",
        "unknown": "Unknown"
      },
      "confidence": {
        "high": "High",
        "medium": "Medium",
        "low": "Low"
      },
      "relevance": {
        "relevant": "Relevant",
        "generic": "Generic",
        "unknown": "Unknown"
      },
      "intent": {
        "interested": "Interested",
        "info_request": "Info Request",
        "refused": "Refused",
        "irrelevant": "Irrelevant",
        "unclear": "Unclear"
      },
      "channel": {
        "email": "Email",
        "sms": "SMS",
        "call": "Phone Call",
        "whatsapp": "WhatsApp",
        "telegram": "Telegram",
        "wechat": "WeChat",
        "line": "LINE",
        "kakao": "KakaoTalk",
        "linkedin": "LinkedIn",
        "x": "X",
        "facebook": "Facebook",
        "instagram": "Instagram",
        "qq": "QQ",
        "weixin_channels": "WeChat Channels",
        "weibo": "Weibo",
        "douyin": "Douyin",
        "xiaohongshu": "Xiaohongshu",
        "zhihu": "Zhihu",
        "bilibili": "Bilibili"
      }
    },
    "query": "Search",
    "reset": "Reset",
    "noFollowupRecords": "No follow-up records",
    "field": {
      "companyName": "Company Name",
      "contactName": "Contact"
    },
    "followupType": {
      "phone": "Phone",
      "email": "Email",
      "visit": "Visit",
      "wechat": "WeChat",
      "aiCall": "AI Call",
      "other": "Other"
    },
    "outcome": {
      "positive": "Positive",
      "neutral": "Neutral",
      "negative": "Negative"
    }
  },
  "leadList": {
    "filter": {
      "keywordPlaceholder": "Search company, country, industry, website..."
    },
    "action": {
      "profile": "Overview"
    },
    "empty": {
      "noLeads": "No lead companies yet"
    },
    "profile": {
      "title": "{name} - Business Overview",
      "titleFallback": "Business Overview",
      "empty": "No business overview yet"
    },
    "detail": {
      "title": "Lead Detail",
      "companyName": "Company: ",
      "countryCity": "Country/City: ",
      "industry": "Industry: ",
      "employees": "Employees: ",
      "founded": "Founded: ",
      "score": "Score: ",
      "rejectReason": "Reject Reason: ",
      "campaign": "Campaign: ",
      "website": "Website: "
    },
    "column": {
      "companyName": "Company",
      "countryCity": "Country/City",
      "industry": "Industry",
      "score": "Score",
      "summary": "Business Overview"
    }
  },
  "contactList": {
    "filter": {
      "allConfidence": "All confidence levels",
      "allSources": "All sources",
      "keywordPlaceholder": "Search name, title, email, role..."
    },
    "phone": {
      "hide": "Click to hide",
      "show": "Click to reveal full number"
    },
    "empty": {
      "noContacts": "No contacts yet"
    },
    "detail": {
      "title": "Contact Detail",
      "name": "Name: ",
      "jobTitle": "Title: ",
      "email": "Email: ",
      "function": "Role: ",
      "language": "Language: ",
      "phone": "Phone: ",
      "company": "Company: ",
      "emailQuality": "Email Quality",
      "confidence": "Confidence: ",
      "type": "Type: ",
      "relevance": "Relevance: "
    },
    "column": {
      "name": "Name",
      "jobTitle": "Title",
      "phone": "Phone",
      "email": "Email",
      "channels": "Other Channels",
      "emailFunction": "Role",
      "confidence": "Confidence"
    }
  },
  "campaignList": {
    "filter": {
      "allModes": "All modes",
      "keywordPlaceholder": "Search campaign name, brief, region..."
    },
    "empty": {
      "noCampaigns": "No campaigns yet"
    },
    "detail": {
      "title": "Campaign Detail",
      "name": "Campaign: ",
      "targetRegion": "Target Region: ",
      "dailyLimit": "Daily Limit: ",
      "sendMode": "Send Mode: ",
      "replyMailbox": "Reply Mailbox: ",
      "mailboxLevel": "Mailbox Level: ",
      "createdAt": "Created At: ",
      "schedulerTask": "Scheduler Task: "
    },
    "mailboxLevel": {
      "tenant": "Tenant Mailbox",
      "user": "Personal Mailbox"
    },
    "section": {
      "brief": "Requirement Brief",
      "related": "Related Data"
    },
    "related": {
      "viewLeads": "View Leads",
      "viewContacts": "View Contacts",
      "viewEmails": "View Emails",
      "viewReplies": "View Replies"
    },
    "column": {
      "name": "Campaign",
      "targetRegion": "Target Region",
      "sendMode": "Send Mode",
      "dailyLimit": "Daily Limit",
      "replyMailbox": "Reply Mailbox"
    }
  },
  "emailList": {
    "filter": {
      "keywordPlaceholder": "Search subject, Message-ID..."
    },
    "open": {
      "count": "Opened {count} times"
    },
    "action": {
      "body": "Body"
    },
    "empty": {
      "noEmails": "No email records yet"
    },
    "column": {
      "recipient": "Recipient",
      "open": "Opens",
      "sentAt": "Sent At",
      "error": "Error"
    }
  },
  "replyList": {
    "filter": {
      "allIntents": "All intents",
      "keywordPlaceholder": "Search sender, subject, summary..."
    },
    "notified": {
      "yes": "Yes",
      "no": "No"
    },
    "action": {
      "body": "Original"
    },
    "empty": {
      "noReplies": "No reply records yet"
    },
    "column": {
      "fromAddr": "Sender",
      "intent": "Intent",
      "intentSummary": "Summary",
      "notified": "Notified",
      "receivedAt": "Received At"
    }
  },
  "messageBodyModal": {
    "title": {
      "email": "Email Body",
      "reply": "Reply Original"
    },
    "bodyTitle": "Body",
    "emptyBody": "(No body)",
    "loadFailed": "Failed to load body",
    "field": {
      "campaign": "Campaign: ",
      "recipient": "Recipient: ",
      "subjectA": "Subject A: ",
      "subjectB": "Subject B: ",
      "abGroup": "A/B Group: ",
      "sentAt": "Sent At: ",
      "errorInfo": "Error: ",
      "messageId": "Message-ID: ",
      "contact": "Contact: ",
      "fromAddr": "Sender: ",
      "subject": "Subject: ",
      "receivedAt": "Received At: ",
      "intentSummary": "Intent Summary: "
    }
  },
  "leadManager": {
    "title": "Lead Management",
    "subtitle": "Full lifecycle management of sales leads",
    "actions": {
      "import": "Import",
      "export": "Export",
      "addLead": "Add Lead"
    },
    "stage": {
      "new": "New",
      "contacting": "Contacting",
      "qualified": "Interested",
      "proposal": "Proposing",
      "negotiation": "Negotiating",
      "won": "Won",
      "lost": "Lost"
    },
    "stats": {
      "won": "Won",
      "total": "Total Active",
      "overdueFollowups": "{count} overdue follow-ups"
    },
    "filter": {
      "allStages": "All Stages",
      "allStatus": "All Statuses",
      "active": "Active",
      "converted": "Converted",
      "lost": "Lost",
      "searchPlaceholder": "Search company, contact, phone..."
    },
    "fields": {
      "phone": "Phone",
      "email": "Email",
      "industry": "Industry",
      "region": "Region",
      "notes": "Notes"
    },
    "form": {
      "phCompanyName": "Enter company name",
      "phContactName": "Enter contact name",
      "phPhone": "Enter phone",
      "phEmail": "Enter email",
      "phIndustry": "Enter industry",
      "phRegion": "Enter region",
      "confirmAdd": "Add",
      "adding": "Adding..."
    },
    "table": {
      "overdue": "Overdue",
      "stage": "Stage",
      "score": "Score",
      "nextFollowup": "Next Follow-up",
      "createdAt": "Created At"
    },
    "empty": {
      "noData": "No leads yet"
    },
    "detail": {
      "title": "Lead Details",
      "basicInfo": "Basic Info",
      "company": "Company: ",
      "contact": "Contact: ",
      "phone": "Phone: ",
      "email": "Email: ",
      "industry": "Industry: ",
      "region": "Region: ",
      "currentStage": "Current Stage",
      "scoreOf": "Score {score}/100",
      "stageActions": "Stage Actions",
      "recordsTitle": "Follow-up Records"
    },
    "outcome": {
      "noResponse": "No Reply"
    },
    "confirmDeleteLead": "Are you sure you want to delete lead \"{name}\"?",
    "errors": {
      "fillRequired": "Please fill in at least company name or contact name",
      "addFailed": "Failed to add",
      "loadDetailFailed": "Failed to load details",
      "changeStageFailed": "Failed to change stage",
      "deleteFailed": "Failed to delete",
      "exportWip": "Export is under development"
    }
  },
  "salesRepManager": {
    "title": "Sales Rep Management",
    "subtitle": "Sales team and assignment rule management",
    "actions": {
      "addRule": "Add Rule",
      "addRep": "Add Sales Rep"
    },
    "sections": {
      "reps": "Sales Reps",
      "rules": "Assignment Rules"
    },
    "state": {
      "active": "Active",
      "disabled": "Disabled",
      "enabled": "Enabled"
    },
    "card": {
      "region": "Region: ",
      "activeLeads": "Active Leads: "
    },
    "empty": {
      "noReps": "No sales reps yet",
      "noRules": "No assignment rules yet"
    },
    "ruleTable": {
      "name": "Rule Name",
      "type": "Type",
      "priority": "Priority",
      "status": "Status",
      "autoAssign": "Auto Assign"
    },
    "yes": "Yes",
    "no": "No",
    "repModal": {
      "editTitle": "Edit Sales Rep",
      "addTitle": "Add Sales Rep",
      "userId": "System User ID",
      "name": "Name",
      "department": "Department",
      "role": "Role",
      "maxLeads": "Max Lead Quota",
      "region": "Region",
      "phUserId": "Enter user ID",
      "phName": "Enter name",
      "phDepartment": "Department",
      "phRegion": "e.g. East China"
    },
    "ruleModal": {
      "title": "Add Assignment Rule",
      "name": "Rule Name",
      "type": "Rule Type",
      "priority": "Priority",
      "autoAssign": "Auto Assign",
      "phName": "e.g. East China load balancing"
    },
    "role": {
      "sales": "Sales Rep",
      "manager": "Manager",
      "director": "Director"
    },
    "ruleType": {
      "loadBalance": "Load Balancing",
      "roundRobin": "Round Robin",
      "regionBased": "By Region",
      "skillBased": "By Skill",
      "manual": "Manual"
    },
    "confirmDeactivate": "Are you sure you want to deactivate {name}?",
    "errors": {
      "fillUserAndName": "Please fill in user ID and name",
      "saveFailed": "Failed to save",
      "fillRuleName": "Please fill in rule name"
    }
  },
  "followupRecords": {
    "title": "Follow-up Records",
    "subtitle": "Full customer follow-up records and quality tracking",
    "filter": {
      "allTypes": "All Types",
      "to": "to"
    },
    "labels": {
      "followupType": "Follow-up Type",
      "content": "Follow-up Content",
      "qualityScore": "Quality Score",
      "followupAt": "Follow-up Time"
    },
    "table": {
      "outcome": "Outcome"
    },
    "notEvaluated": "Not Evaluated",
    "evaluate": "Evaluate",
    "evaluating": "Evaluating...",
    "detail": {
      "title": "Follow-up Record Details",
      "outcome": "Follow-up Outcome",
      "duration": "Duration",
      "durationMinutes": "{n} min",
      "aiCall": "AI Call Details",
      "callId": "Call ID",
      "callSentiment": "Call Sentiment",
      "aiSummary": "AI Summary",
      "transcript": "Call Transcript",
      "nextAction": "Next Action"
    },
    "outcome": {
      "noResponse": "No Response"
    }
  }
}
