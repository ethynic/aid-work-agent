"""协会信息收集客户端每一段计费的名称。

名称直接写入 client_usage_logs.stage，客户端「积分明细」弹窗、CLI credits-detail、
管理后台「客户端运行日志」都原样显示，所以必须不看代码也能看懂「这一笔花在哪一步、
做了什么」。统一以「协会信息收集·」开头，同一租户混用多个客户端时能分清来源。
改名称等于改台账口径：旧数据不会跟着变，旧代码名到可读名称的对照在 LEGACY_STAGE_NAMES。
"""
from __future__ import annotations

PREFIX = "协会信息收集·"

WEB_SEARCH = PREFIX + "联网搜索协会官网"            # POST /web-search，不带 include_domains；固定 0.2 积分
WEB_SEARCH_IN_SITE = PREFIX + "官网内搜索领导页"     # POST /web-search，带 include_domains（限定官网域名）；固定 0.2 积分
BASIC_INFO_EXTRACT = PREFIX + "提取协会基础信息"      # 第 1 步模型调用（从搜索结果抽取，或搜索不可用时的不联网直出）
OFFICIAL_NAV_PICK = PREFIX + "官网首页导航选页"      # 第 2 步模型调用：从首页导航里选页面
OFFICIAL_TARGETED_PICK = PREFIX + "官网定向搜索后选页"  # 第 2 步模型调用：定向搜索之后再选页面
OFFICIAL_PROFILE_EXTRACT = PREFIX + "提取官网页面信息"  # 第 2 步模型调用：extract_association_profile
LEADERSHIP_EXTRACT = PREFIX + "提取官网领导名单"     # 第 2 步模型调用：_extract_leadership
OFFICIAL_LEADERSHIP_SEARCH = PREFIX + "官网逐层搜索领导页"  # 第 2 步最后手段的模型选页
WECHAT_LEADER_NAME = PREFIX + "微信搜一搜提取负责人姓名"  # 第 3 步模型调用：从搜一搜结果里解析姓名
WECHAT_MOBILE_JUDGE = PREFIX + "微信搜一搜判断联系电话"   # 第 4 步模型调用：判断哪个号码属于目标人

# 2026-12-22 之前写入的代码名。当时一步里的多次模型调用合并记在一个名下，无法拆分，
# 只能如实标成旧版记录。只在读取时对照，不改库里的值；按旧代码名筛选仍然有效。
LEGACY_STAGE_NAMES = {
    "search_profile": PREFIX + "提取协会基础信息（旧版记录）",
    "official_profile": PREFIX + "官网信息提取与领导页搜索（旧版合并记录）",
    "wechat_search_leader": WECHAT_LEADER_NAME,
    "wechat_mobile": WECHAT_MOBILE_JUDGE,
}


def display_stage(stage):
    """台账行显示用的名称：旧代码名对照成可读名称，其余原样返回。"""
    if not stage:
        return ""
    return LEGACY_STAGE_NAMES.get(stage, stage)


def billing_chat_kwargs(gateway, stage: str) -> dict:
    """带计费段名称调用模型时要附加的关键字参数。

    只有客户端的 ProxyLLMGateway 认识 purpose（台账里的 stage，以类属性
    accepts_billing_purpose 标记）。服务端直连的 LLMGateway 不认识，多余参数会
    被转给模型提供商，所以对它返回空字典——内部工具入口的模型用量走模型自身的记录。
    """
    if getattr(gateway, "accepts_billing_purpose", False):
        return {"purpose": stage}
    return {}
