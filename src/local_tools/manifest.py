"""本地代理轻量清单；不得从此模块导入 repository/service。"""

from .catalog import WEIXIN_CHAT_LATEST

LOCAL_PROXY_TOOL_NAMES = frozenset({
    "boss_filter", "boss_clear_filter", "boss_filter_options", "boss_goto",
    "boss_greet", "boss_lookup_candidates", "boss_greet_selected",
    "boss_accept_resume", "boss_reject_current",
    "boss_interview_demo", "boss_list_jobs", "boss_select_job",
    "boss_jobs_list", "boss_resume_detail", "boss_resume_batch",
    "boss_resume_next",
    # 详情页打招呼三件套（筛选主路径，2026-09-28，见 docs/ideas_finished.md 20261011-1456）
    "boss_open_detail", "boss_greet_detail", "boss_close_detail",
    "boss_send_to", "boss_send_current", "boss_interview_notify",
    "boss_read_chat", "boss_open_chat",
    # 牛人主动处理（boss_inbound_scan / boss_inbound_read，2026-12-18 Phase 2 只读两件；
    # boss_inbound_reply，Phase 3 真实写动作——需插件清单声明才派发）
    "boss_inbound_scan", "boss_inbound_read", "boss_inbound_reply",
    "boss_overlay_inspect", "boss_overlay_dismiss",
    WEIXIN_CHAT_LATEST,
})
