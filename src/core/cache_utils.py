#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
缓存工具模块

提供统一的 Redis 缓存封装，包括：
1. 通用缓存装饰器
2. 批量缓存失效函数
3. 缓存 Key 命名规范
"""

from functools import wraps
from typing import Any, Callable, Optional

from loguru import logger

from src.core.redis_client import redis_client


# ============== Key 前缀规范 ==============

class CacheKeys:
    """缓存 Key 前缀定义"""
    TOKEN = "token"                    # token:{token}
    USER = "user"                      # user:{user_id}
    USER_SESSIONS = "user_sessions"    # user_sessions:{user_id}:{tenant}:{page}:{size}
    SESSION = "session"                # session:{session_id}
    SESSION_MSGS = "session_msgs"      # session_msgs:{session_id}:{limit}
    TENANT = "tenant"                  # tenant:{tenant_id}
    TENANT_CODE = "tenant_code"        # tenant_code:{code}
    TENANT_STATS = "tenant_stats"      # tenant_stats:{tenant_id}
    TENANT_SUB_COUNT = "tenant_sub_cnt"  # tenant_sub_cnt:{tenant_id}
    AGENT_QUOTA = "agent_quota"        # agent_quota:{tenant_id}:{agent_id}
    USER_AGENTS = "user_agents"        # user_agents:{user_id}
    PLATFORM_USAGE = "platform_usage_v2"  # platform_usage_v2:{month}；v2：汇总口径改为仅统计真实租户（tenant_type=real），2026-09-18
    TENANT_USAGE = "tenant_usage"      # tenant_usage:{tenant_id}:{month}:{page}
    TENANT_USG_SUM = "tenant_usage_sum"  # tenant_usage_sum:{tenant_id}:{month}
    TOKEN_USAGE = "token_usage"        # token_usage:{tenant_id}:{start}:{end}:{gb}
    AGENT_INSTANCE = "agent_inst"      # agent_inst:{instance_id}
    TENANT_INST = "tenant_inst"        # tenant_inst:{tenant_id}
    CHANNEL_SESSION = "ch_session"     # ch_session:{channel_type}:{user_id}
    DOCS_LIST = "docs_list"            # docs_list:{tenant}:{user}:{limit}:{offset}
    DOCS_COUNT = "docs_count"          # docs_count:{tenant}:{user}
    PROMPT_CONTENT = "prompt_content"  # prompt_content:{prompt_id}:{version}
    PROMPT_REGISTRY = "prompt_reg"       # prompt_reg:{tenant_id}:{scope}:{scope_id}
    PROMPT_SECTIONS = "prompt_sections"  # prompt_sections:{agent_id} → {section_key: content} dict
    CHANNEL_RATE_LIMIT = "ch_rate_limit"  # ch_rate_limit:{channel_type}:{user_id}（ZSET，滑动窗口）
    RECALL_PENDING = "recall_pending"     # recall_pending:{session_id}（SET，缓存"处理中被撤回的 msgid"，落库时补打 is_recalled）
    COMPRESSION_METRICS = "comp_metrics"  # comp_metrics:{kind} 上下文压缩指标（Phase 7 §7.2）
    SCHEDULER_LOCK = "sched_task_lock"    # sched_task_lock:manager（全局分布式锁，多 worker 唯一启动调度器）
    # 单副本调度器驱动锁：{prefix}（无 identifier 维度；TTL 300s 周期续期，失锁按 LOCK_RETRY_SECONDS
    # 空转重试；多副本部署时只允许一个副本驱动任务循环，其余副本空转等待）
    WECHAT_MP_SCHEDULER_LOCK = "wechat_mp_scheduler_lock"        # 公众号内容调度器驱动锁（src/wechat_mp/scheduler.py）
    HONGTAO_SHOP_SCHEDULER_LOCK = "hongtao_shop_scheduler_lock"  # hongtao_shop 调度器驱动锁（src/tenant_custom/hongtao_shop/scheduler.py）
    TDOC_EXPORT_COUNT = "tdoc_export_cnt"  # tdoc_export_cnt:{open_id}:{yyyymmdd}（腾讯文档每日导出配额计数，48h TTL）
    TDOC_OAUTH_STATE = "tdoc_oauth_state"  # tdoc_oauth_state:{state}（OAuth 回调一次性防 CSRF，值={tenant_id,user_id}，TTL 600s）
    LXKB_TOKEN = "lxkb_token"              # lxkb_token:{tenant_id}（乐享 access_token 缓存，值={access_token}，TTL 7000s；token 接口限 20 次/10 分钟必须缓存）
    LXKB_SCHEDULER_LOCK = "lxkb_scheduler_lock"  # lxkb_scheduler_lock（乐享导入调度器单副本驱动锁，TTL 300s 周期续期）
    KB_INGEST_SCHEDULER_LOCK = "kb_ingest_scheduler_lock"  # kb_ingest_scheduler_lock（知识库异步上传调度器单副本驱动锁，TTL 300s 周期续期）
    AI_LEAD_GEN_OPENS_SYNC = "ailg_opens_sync"  # ailg_opens_sync:watermark（AI获客打开记录合并已扫描的 opens.id 水位，持久无 TTL）
    # video-agent：精修模式提示词草稿缓存（draft_only=True 时写入，draft_only=False 时优先读取）
    # video_prompt_draft:{session_id} -> PromptResult 序列化 dict（含 business_prompt/craft_prompt/model_params）
    VIDEO_PROMPT_DRAFT = "video_prompt_draft"
    # 文件资产 / 企微客服 / 独立会话状态（登记前缀，消除管理后台"裸键"告警）
    UPLOADED_FILE = "uploaded_file"        # uploaded_file:{file_id}（文件/图片元数据）
    # 官网客服（web_c）C 端限流（滑动窗口，SlidingWindowRateLimiter 前缀）
    WEB_C_RATE_LIMIT_CHAT = "rate_limit:web_c_chat"    # rate_limit:web_c_chat:{channel_user_id}（每身份每分钟）
    WEB_C_RATE_LIMIT_IP = "rate_limit:web_c_ip"        # rate_limit:web_c_ip:{ip}（每 IP 每小时）
    WEB_C_RATE_LIMIT_UPLOAD = "rate_limit:web_c_upload"  # rate_limit:web_c_upload:{channel_user_id}（每身份每分钟）
    WEB_C_RATE_LIMIT_BOOTSTRAP = "rate_limit:web_c_bootstrap"  # rate_limit:web_c_bootstrap:{channel_user_id}（每身份每分钟）
    SUBAGENT_GREETING = "subagent_greeting"  # subagent_greeting:{agent_id}:{locale}；租户上下文为 subagent_greeting:{tenant_id}:{agent_id}:{locale}（数字员工空态摘要+快捷按钮，LLM 生成后缓存；键带语言维度防同租户中英文用户串语言）
    WECOM_KF = "wecom_kf"                  # wecom_kf:{corp_id}:{key}（企微客服，key 必须带企业维度）
    WECOM_KF_PULL_LOCK = "wecom_kf_pull_lock"          # wecom_kf_pull_lock:{tenant_id}:{open_kfid}（拉取任务互斥锁，防并发 sync_msg 撞微信 45009 限频）
    WECOM_KF_PULL_PENDING = "wecom_kf_pull_pending"    # wecom_kf_pull_pending:{tenant_id}:{open_kfid}（任务运行中新回调到达标记，任务完成后补偿拉取）
    WECOM_KF_SERVICER_NAME = "wecom_kf_servicer_name"  # wecom_kf_servicer_name:{tenant_id}:{userid}（企微员工姓名反查，TTL 1 天）
    STANDALONE_AGENT = "standalone_agent"  # standalone_agent:{session_id}:{agent_id}
    # 外部系统委托登录 client_token：external_login_token:{tenant_id}:{subagent}:{mobile}
    # （外部系统委托人 token，按子智能体隔离不同智能体对接的系统，value 带 login_url
    # 防串号；有效期 1 天，缓存 TTL 23h 留 buffer；Code=-99 时 force_refresh 强刷）
    EXTERNAL_LOGIN_TOKEN = "external_login_token"
    # 外部系统委托登录 client_token 会话级托管：external_login_token_session:{tenant_id}:{subagent}:{session_id}
    # （delegate_login.py 写入，value 同 mobile 版 payload；供 http_api 解析 header 中的
    # ${client_token} 占位符与 load_form_schema.py 读取，使 token 不进 LLM 上下文；
    # TTL 23h 与 mobile 版一致，force_refresh 时覆盖）
    EXTERNAL_LOGIN_TOKEN_SESSION = "external_login_token_session"
    # 表单 schema 元数据缓存：form_schema:{tenant_id}:{subagent}:{module}
    # （load_form_schema.py 拉取第三方 module_schema 接口后缓存，key 按租户+子智能体
    # 隔离不同第三方系统；TTL 读 FORM_FILLING_CACHE_TTL，默认 600s/10min，
    # 与 open_modules 共用同一配置）
    FORM_SCHEMA = "form_schema"
    # 开放模块清单缓存：open_modules:{tenant_id}:{subagent}:{scope}
    # （load_open_modules.py 拉取第三方 open_modules 接口后缓存；scope=delegate/agent
    # 区分「带委托会话的角色交集结果」与「仅 agent_token 的配置结果」，避免两种口径
    # 互相污染；TTL 同 FORM_SCHEMA，读 FORM_FILLING_CACHE_TTL，默认 600s/10min）
    OPEN_MODULES = "open_modules"
    # recap 任务幂等：recap_task:{tenant_id}:{task_name}:{round_message_id}
    # （每轮问答结束后的沉淀任务防重入/防回调重放，TTL 24h；docs/subagent/recap-mechanism-design.md）
    RECAP_TASK_DEDUP = "recap_task"
    # recap 任务队列：recap_task_queue（FIFO list，API worker 入队、background runner
    # 消费，把 recap 执行移出 HTTP worker 生命周期；无 TTL，消费即出队）
    RECAP_QUEUE = "recap_task_queue"
    # lead_refresh 冷却防抖：lead_refresh_cooldown:{tenant_id}:{lead_id}
    # （留资线索分析 5 分钟冷却占坑，SET NX EX；跳过的消息由下一次触发一并覆盖，
    # 分析失败时删键允许重试；docs/subagent/pre-sales/lead-capture-refresh-design.md §5.3.1）
    LEAD_REFRESH_COOLDOWN = "lead_refresh_cooldown"
    # external_push_human 冷却防抖：external_push_human_cooldown:{tenant_id}:{session_id}
    # （人工期对话推送 5 分钟冷却占坑，SET NX EX；不要求留资故按 session 维度；
    # 跳过的消息由下一次触发一并覆盖，推送失败时删键允许重试；
    # docs/subagent/pre-sales/lead-capture-refresh-design.md §9.5）
    EXTERNAL_PUSH_HUMAN_COOLDOWN = "external_push_human_cooldown"
    # recap 冷却跳过延迟补推队列：recap_deferred_queue（zset，member={tenant_id}:{session_id}:{task_name}，
    # score=到期 epoch 秒；冷却期内跳过的任务到期后由 background runner recap 消费者取出执行，
    # 解决「冷却期跳过后客户再无新消息导致最后一批消息永不推送」的缺口）
    RECAP_DEFERRED_QUEUE = "recap_deferred_queue"
    # recap 延迟补推 payload：recap_deferred_payload:{tenant_id}:{session_id}:{task_name}
    # （同会话同任务重复跳过时 latest-wins 覆盖；TTL = 补推延迟 + 缓冲，过期即放弃补推）
    RECAP_DEFERRED_PAYLOAD = "recap_deferred_payload"
    # Excel 模板结构分析缓存：excel_structure:v1:{模板内容sha256}:{data键签名}
    # （excel_template_ai 结构分析 LLM 结果；同一模板 + 同一 data 键集合复用，
    # 模板内容或键集合变化即不命中；不涉租户数据，TTL 3600s，Redis 不可用自动降级直连 LLM）
    EXCEL_STRUCTURE = "excel_structure"
    # workspace 产物 path -> file_id 反查索引：ws_file_idx:{sha256(绝对路径)}
    # （AgentRunner 附件/工具产物落盘 workspace 后注册 ImageRegistry 时写入，
    # value JSON {file_id,name,tenant_id,registered_at}；供跨轮历史路径改写把
    # 已清理的旧 workspace 路径还原为 file_id。TTL 24h 与 ImageRegistry.DEFAULT_TTL
    # 对齐，file_id 副本过期后索引同步失效，改写统一走失效标记）
    WORKSPACE_FILE_INDEX = "ws_file_idx"
    # 系统健康监控（管理后台 /portal/system-health，src/services/system_health/）
    # 单机单值键（无 identifier 维度）；快照/心跳 TTL 90s（采集 15s 一轮 ×6 容差），
    # 研判 TTL 600s（60s 评估一轮）。Redis 不可用时页面显式显示「存储不可用」，
    # 不读内存降级快照充当数据（设计 docs/system/system-health-monitor-design.md §4.5）
    MONITOR_SNAPSHOT = "monitor_snapshot"      # monitor_snapshot（整体快照 JSON：四组指标+活性指纹状态）
    MONITOR_HEARTBEAT = "monitor_heartbeat"    # monitor_heartbeat（采集器心跳，value=ISO 时间戳）
    MONITOR_ASSESSMENT = "monitor_assessment"  # monitor_assessment（AI 健康研判结论 + 规则层回落判定）
    # 企微绑定 OAuth state：wecom_bind_state:{state}（防 CSRF 随机值，TTL 5 分钟，回调一次性消费；
    # docs/system/wecom-app-task-notification-design.md §4.1）
    WECOM_BIND_STATE = "wecom_bind_state"
    # 微信 RPA 渠道（wechat_rpa，设计 §5.4/§4.1；src/channels/wechat_rpa/）
    WECHAT_RPA_IDEMPOTENT = "wrc_idem"   # wrc_idem:{bind_id}:{client_msg_id}（入站幂等预检 SETNX，TTL 300s；DB 主键 channel_message_dedup 为最终防线）
    WECHAT_RPA_BIND_CONFIG = "wrc_bind"  # wrc_bind:{bind_id}（绑定配置短缓存，TTL≤心跳间隔 60s，token 轮换旧 token 失效窗口有界）
    WECHAT_RPA_HEARTBEAT = "wrc_hb"      # wrc_hb:{bind_id}（心跳快照 JSON，TTL 300s；M5 掉线告警消费）
    WECHAT_RPA_RECENT_CHATS = "wrc_chats"  # wrc_chats:{bind_id}（心跳 recent_chats 候选群清单，供管理后台 chat_id 回填，随心跳刷新 TTL 600s）
    WECHAT_RPA_MERGE_WINDOW = "wrc_merge"  # wrc_merge:{bind_id}:{session_id}（同群 30s 合并窗口占坑 SETNX，TTL 35s；窗口到期统一判定，跳过期间消息由该轮一并覆盖）
    WECHAT_RPA_RATE = "wrc_rate"           # wrc_rate:{bind_id}:{acct|grp|burst|circuit}:{key或桶}（M4 风控计数器：日限计数 TTL 2 天、突发桶 TTL 10min、熔断 TTL 30min；主动失效入口=绑定删除 delete_cached_pattern）
    WECHAT_RPA_ALERT = "wrc_alert"         # wrc_alert:{bind_id}:state（M5 告警态 JSON：hb_miss/offline_cnt 计数 + 各告警项在途标记，TTL 2 天）；wrc_alert:summary（全体绑定告警汇总，供健康页采集器读取，TTL 150s）；主动失效入口=绑定删除 delete_cached_pattern
    WECHAT_RPA_LOGIN_QR = "wrc_qr"         # wrc_qr:{bind_id}（掉线期登录二维码 JSON：png_b64/source/ts，连接器心跳仅在 wechat_online=false 时携带，TTL 180s 随心跳刷新、恢复在线主动删除；account_offline 断联通知消费，主动失效入口=绑定删除 delete_cached_pattern）
    WECHAT_RPA_CMD = "wrc_cmd"             # wrc_cmd:{bind_id}（连接器指令信箱 JSON：action=logout_relogin，管理 API 置入、心跳响应读取即删、TTL 600s 兜底过期；漂移恢复「退出并重新登录」用，主动失效入口=绑定删除 delete_cached_pattern）
    WECHAT_RPA_DAILY_SUMMARY = "wrc_daily"  # wrc_daily:{business_date}（每日总结整轮互斥锁 SETNX，TTL 4h；业务结果落 bs_wechat_rpa_daily_summaries 不走缓存，主动失效入口=无需）


# ============== 通用缓存函数 ==============

def get_cached(key_prefix: str, *key_parts: str) -> Optional[Any]:
    """从 Redis 读取缓存数据

    Args:
        key_prefix: 缓存前缀，建议使用 CacheKeys 中的值
        key_parts: 缓存 key 组成部分

    Returns:
        缓存数据，不存在返回 None
    """
    key = redis_client.make_key(key_prefix, ":".join(str(p) for p in key_parts))
    return redis_client.get(key)


def set_cached(key_prefix: str, *key_parts: str, value: Any, ttl: int) -> None:
    """写入 Redis 缓存

    Args:
        key_prefix: 缓存前缀
        key_parts: 缓存 key 组成部分
        value: 要缓存的数据
        ttl: 过期时间（秒）
    """
    key = redis_client.make_key(key_prefix, ":".join(str(p) for p in key_parts))
    redis_client.set(key, value, ex=ttl)


def delete_cached(key_prefix: str, *key_parts: str) -> bool:
    """删除 Redis 缓存

    Args:
        key_prefix: 缓存前缀
        key_parts: 缓存 key 组成部分

    Returns:
        是否删除成功
    """
    key = redis_client.make_key(key_prefix, ":".join(str(p) for p in key_parts))
    return redis_client.delete(key)


def delete_cached_pattern(key_prefix: str, *key_parts: str) -> int:
    """按模式删除缓存（使用 Redis keys 命令，慎用）

    Args:
        key_prefix: 缓存前缀
        key_parts: 缓存 key 组成部分（最后一部分可为 '' 表示匹配所有后缀）

    Returns:
        删除的 key 数量
    """
    prefix = redis_client.make_key(key_prefix, ":".join(str(p) for p in key_parts))
    pattern = f"{prefix}*"
    keys_found = redis_client.keys(pattern)
    count = 0
    for k in keys_found:
        if redis_client.delete(k):
            count += 1
    return count


# ============== 缓存装饰器 ==============

def cached(key_prefix: str, ttl: int = 600):
    """通用缓存装饰器

    自动以函数参数生成缓存 key，优先返回缓存数据。

    Args:
        key_prefix: 缓存前缀
        ttl: 过期时间（秒）

    Usage:
        @cached(CacheKeys.USER, ttl=600)
        def get_user(user_id: str) -> dict:
            ...
    """
    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # 排除 self/cls 第一个参数，用剩余参数生成 key
            key_parts = []
            for i, a in enumerate(args):
                if i == 0 and hasattr(a, "__class__") and not isinstance(a, (str, int, float, bool)):
                    continue
                key_parts.append(str(a))
            for v in kwargs.values():
                key_parts.append(str(v))

            if key_parts:
                cached_value = get_cached(key_prefix, *key_parts)
                if cached_value is not None:
                    return cached_value

            result = func(*args, **kwargs)

            if result is not None and key_parts:
                set_cached(key_prefix, *key_parts, value=result, ttl=ttl)

            return result
        return wrapper
    return decorator


# ============== 批量失效函数 ==============

def invalidate_user_cache(user_id: str) -> int:
    """清除用户相关所有缓存

    Args:
        user_id: 用户 ID

    Returns:
        清除的缓存数量
    """
    count = 0
    count += 1 if delete_cached(CacheKeys.USER, user_id) else 0
    count += 1 if delete_cached(CacheKeys.USER_AGENTS, user_id) else 0
    count += delete_cached_pattern(CacheKeys.USER_SESSIONS, user_id, "")
    logger.debug(f"后端日志：清除用户缓存 user_id={user_id}, 共 {count} 条")
    return count


def invalidate_tenant_cache(tenant_id: str) -> int:
    """清除租户相关所有缓存

    Args:
        tenant_id: 租户 ID

    Returns:
        清除的缓存数量
    """
    count = 0
    count += 1 if delete_cached(CacheKeys.TENANT, tenant_id) else 0
    count += 1 if delete_cached(CacheKeys.TENANT_STATS, tenant_id) else 0
    count += 1 if delete_cached(CacheKeys.TENANT_SUB_COUNT, tenant_id) else 0
    count += 1 if delete_cached(CacheKeys.TENANT_INST, tenant_id) else 0
    count += delete_cached_pattern(CacheKeys.AGENT_QUOTA, tenant_id, "")
    count += delete_cached_pattern(CacheKeys.TENANT_USAGE, tenant_id, "")
    count += delete_cached_pattern(CacheKeys.TENANT_USG_SUM, tenant_id, "")
    count += delete_cached_pattern(CacheKeys.TOKEN_USAGE, tenant_id, "")
    logger.debug(f"后端日志：清除租户缓存 tenant_id={tenant_id}, 共 {count} 条")
    return count


def invalidate_session_cache(session_id: str) -> int:
    """清除会话相关缓存

    Args:
        session_id: 会话 ID

    Returns:
        清除的缓存数量
    """
    count = 0
    count += 1 if delete_cached(CacheKeys.SESSION, session_id) else 0
    count += delete_cached_pattern(CacheKeys.SESSION_MSGS, session_id, "")
    return count
