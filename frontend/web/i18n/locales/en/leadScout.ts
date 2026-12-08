/**
 * en：AI寻客记录页文案（与 zh-CN/leadScout.ts 同构，key 一一对应）。
 */

export default {
  "filter": {
    "query": "Search",
    "reset": "Reset",
    "allRuns": "All runs",
    "allChannels": "All channels",
    "allStatus": "All statuses",
    "keywordPlaceholder": "Company / contact / number"
  },
  "column": {
    "company": "Company",
    "contact": "Contact",
    "jobTitle": "Title",
    "value": "Phone / Email",
    "phoneType": "Type",
    "status": "Check",
    "importedAt": "Imported at"
  },
  "enums": {
    "channel": {
      "email": "Email",
      "call": "Phone"
    },
    "status": {
      "ready": "Verified",
      "needs_verification": "Needs check",
      "suppressed": "Suppressed",
      "company_cap": "Company cap"
    },
    "phoneType": {
      "mobile": "Mobile",
      "landline": "Landline",
      "toll_free": "400/800",
      "switchboard": "Switchboard"
    },
    "source": {
      "official_site": "Official site",
      "directory": "Directory",
      "social_profile": "Social profile",
      "public_document": "Public document",
      "verified_pattern": "Verified pattern",
      "manual": "Manual",
      "guessed": "Guessed"
    },
    "confidence": {
      "high": "High",
      "medium": "Medium",
      "low": "Low"
    }
  },
  "phone": {
    "show": "Click to show full number",
    "hide": "Click to hide number"
  },
  "empty": {
    "noContacts": "No scout records yet. Ask the AI Lead Scout agent in chat to dig up contacts."
  },
  "export": {
    "button": "Export",
    "exporting": "Exporting…",
    "failed": "Export failed. Please try again later.",
    "filename": "scout-records.xlsx"
  },
  "detail": {
    "title": "Contact detail",
    "basicInfo": "Basic info",
    "company": "Company: ",
    "contact": "Contact: ",
    "jobTitle": "Title: ",
    "industry": "Industry: ",
    "region": "Region: ",
    "channelLabel": "Channel: ",
    "value": "Phone / Email: ",
    "phoneType": "Phone type: ",
    "verifyStatus": "Verification: ",
    "evidenceSection": "Source & evidence",
    "source": "Source: ",
    "confidence": "Confidence: ",
    "sourceUrl": "Source URL",
    "excerpt": "Page excerpt",
    "statusNote": "Verification note",
    "notes": "Notes"
  }
}
