"""
配置管理模块

支持从环境变量和YAML配置文件加载配置
"""

import os
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

import yaml
from dotenv import load_dotenv
from loguru import logger
from pydantic import SecretStr, BaseModel, Field, model_validator, validator

load_dotenv()


# 受支持的 LLM provider 名称（与 gateway.PROVIDERS / config.yaml llm.* 保持一致）
# deepseek_qn：DeepSeek 协议经七牛云兼容端点（api.qnaigc.com），与官方 deepseek 槽位
# 独立配置，专用于多 DeepSeek 兼容供应商的 failover 链（如 deepseek_qn/deepseek）
_LLM_PROVIDERS = ("qwen", "zhipu", "deepseek", "deepseek_qn")
# 公开别名：模块外（如 API 层校验）统一 import 此名，不引用私有成员
LLM_PROVIDERS = _LLM_PROVIDERS

# 实时画面只下发 STUN 服务器地址；stun_urls 里只保留这两种协议（协议名不区分大小写）
STUN_SCHEMES = ("stun", "stuns")


class LLMProviderConfig(BaseModel):
    """LLM提供者配置"""
    api_keys: List[str] = Field(default_factory=list)  # 多 Key 池
    model: str = ""
    base_url: Optional[str] = None
    # Key 池并发控制
    max_concurrent_per_key: int = 2   # 每个 Key 最大并发数
    queue_timeout: float = 30.0       # 等待可用 Key 的超时秒数

    @validator("api_keys", pre=True, always=True)
    def parse_api_keys(cls, v):
        """
        支持逗号分隔字符串或列表。
        """
        if isinstance(v, str):
            parsed = [k.strip() for k in v.split(",") if k.strip()]
        elif isinstance(v, list):
            parsed = [k.strip() for k in v if k.strip()]
        else:
            parsed = []
        return parsed

    def get_effective_keys(self) -> List[str]:
        """获取有效的 Key 列表（已去重、去空）"""
        return self.api_keys


class CircuitBreakerConfig(BaseModel):
    """熔断器配置"""
    failure_threshold: int = 3    # 连续失败 N 次触发熔断
    recovery_timeout: float = 60  # 熔断恢复时间（秒）


class RetryConfig(BaseModel):
    """重试配置"""
    max_retries: int = 2          # 同一 provider 内重试次数（含首次调用）
    retry_delay: float = 1.0      # 重试间隔（秒），指数退避基数


class FailoverAlertConfig(BaseModel):
    """Failover 告警配置"""
    enabled: bool = True
    channel: str = "webhook"      # 告警渠道：webhook / email
    cooldown: int = 300           # 同一 provider 告警冷却时间（秒）


class FailoverConfig(BaseModel):
    """Failover 配置"""
    enabled: bool = False
    providers: List[str] = Field(default_factory=list)  # failover 优先级链
    retry: RetryConfig = Field(default_factory=RetryConfig)
    circuit_breaker: CircuitBreakerConfig = Field(default_factory=CircuitBreakerConfig)
    alert: FailoverAlertConfig = Field(default_factory=FailoverAlertConfig)


class WanxConfig(BaseModel):
    """通义万相（图生视频）配置。

    万相与 Qwen 同属阿里云百炼，同一个 API key 通用，故 api_key 默认回退到
    settings.llm.qwen.api_keys[0]。MVP 用旧域名 dashscope.aliyuncs.com，无需 workspace_id。
    详见 docs/system/content-production/mvp-design.md §4。
    """
    api_key: str = ""                          # 优先读 WANX_API_KEY；空则回退 qwen.api_keys[0]
    model: str = "wan2.7-r2v"                    # r2v（reference-to-video）；用稳定别名，百炼自动指向最新小版本，与 token_cost_prices.model_name 严格相等
    poll_interval_seconds: int = 30            # 后台轮询间隔
    task_max_age_hours: int = 24               # 万相 task_id 查询有效期


class MinimaxConfig(BaseModel):
    """MiniMax-H3（视频生成）配置。

    MiniMax API 文档见 ext/Minimax-H3.md。与万相独立 API key，不与 Qwen 共用。
    """
    api_key: str = ""                          # 必须读 MINIMAX_API_KEY
    model: str = "MiniMax-H3"
    base_url: str = "https://api.minimaxi.com"
    poll_interval_seconds: int = 30
    task_max_age_hours: int = 168              # 7 天查询窗口


class VideoGenConfig(BaseModel):
    """视频生成配置（统一管理多 provider）。

    provider 切换：通过 VIDEO_GEN_PROVIDER=wanx|minimax 切换，同时只一个 provider 生效。
    """
    provider: str = "wanx"
    wanx: WanxConfig = Field(default_factory=WanxConfig)
    minimax: MinimaxConfig = Field(default_factory=MinimaxConfig)
    poll_interval_seconds: int = 30
    task_max_age_hours: int = 24               # 全局兜底（provider 未声明时用）


class DashScopeImageGenConfig(BaseModel):
    """DashScope 百炼图像生成配置（qwen-image-3.0 系列，文生图/图生图，按张计费）。

    与万相同属百炼，同一 API key 通用，api_key 空回退 settings.llm.qwen.api_keys[0]。
    mode: async_task（提交任务 + 轮询，默认）| sync（同步直返，真机冒烟定版用）。
    """
    api_key: str = ""                          # 优先读 WANX_API_KEY；空则回退 qwen.api_keys[0]
    model: str = "qwen-image-3.0-pro"             # 与 token_cost_prices.model_name 严格相等
    mode: str = "async_task"
    base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    default_size: str = "1280*960"
    # 思考模式开关（默认关：开启会增加生成耗时，agent2 实测同提示词 T2I 28.5s vs 56.9s）
    enable_thinking: bool = False


class ImageVLConfig(BaseModel):
    """image_read 读图模型配置（provider/model 语法，经 chat_direct 指定通道直连）。

    白名单模式与 ResumeVLConfig 一致：显式指定其他模型必须命中 allowed_models。
    """
    # 2026-11-06：qwen-vl-plus/qwen-vl-max 旧代模型百炼已下线（agent2 实测 404），定版 qwen3-vl-plus
    model: str = "qwen/qwen3-vl-plus"
    allowed_models: List[str] = Field(default_factory=lambda: ["qwen/qwen3-vl-plus"])


class ImageGenConfig(BaseModel):
    """图像生成配置（统一管理 provider 与读图模型）。"""
    provider: str = "dashscope"
    dashscope: DashScopeImageGenConfig = Field(default_factory=DashScopeImageGenConfig)
    vl: ImageVLConfig = Field(default_factory=ImageVLConfig)
    poll_interval_seconds: int = 3
    poll_timeout_seconds: int = 300


class LLMConfig(BaseModel):
    """LLM配置"""
    provider: str = "zhipu"
    qwen: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    zhipu: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    deepseek: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    # DeepSeek 协议经七牛云兼容端点（与官方 deepseek 槽独立，供 failover 链使用）
    deepseek_qn: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    # Moonshot（Kimi）：首期仅供客户端代理端点按 model 白名单显式路由（如 kimi-k3 视觉定位），
    # 不参与 LLM_PROVIDER 主链路默认值，见 docs/design/weixin/weixin-cli-billing.md
    moonshot: LLMProviderConfig = Field(default_factory=LLMProviderConfig)
    failover: FailoverConfig = Field(default_factory=FailoverConfig)
    # 轻量小模型（低成本简单任务：报告/复盘/评分/空态摘要），独立于主链路 model。
    # 支持两种写法：
    #   - "provider/model"（如 "qwen/qwen3.8-flash"）：跨 provider 调用，用该 provider 的 key/base_url
    #   - 纯模型名（如 "deepseek-flash"）：用当前主 provider
    # 未配置（None / 空字符串）时 fallback 到当前主 provider 的 model。
    # 详见 docs/research/ai-agent-experience-daily-report-research.md §4.7.6
    lite_model: Optional[str] = None
    # 各模型 max_tokens 上限映射表（gateway 未显式指定时按模型取默认值，空字典时用全局默认 16384）
    model_max_tokens: Dict[str, int] = Field(default_factory=dict)
    # qwen 推理模型思考开关（true=思考开启，与 deepseek/zhipu 通道统一默认开启；
    # None=不写参数用平台默认），见 config.yaml llm.enable_thinking
    enable_thinking: Optional[bool] = None
    # 是否启用显式缓存（cache_control: ephemeral），命中按输入单价 10% 计费，见 config.yaml llm.context_cache。
    # 默认 false：主模型 qwen3.8-flash 支持隐式缓存（自动前缀匹配，命中 20%），显式与隐式互斥，
    # 加 cache_control 会屏蔽隐式缓存；qwen3.7-flash 等仅显式缓存模型需在 config.yaml 显式开启
    context_cache: bool = False
    # 注：wanx 已迁移到 settings.video_gen.wanx，请改用 settings.video_gen.wanx.*

    def get_lite_target(self) -> Tuple[str, str]:
        """解析 lite_model 配置，返回 (provider_name, model_name)

        优先级：
        1. "provider/model"（如 "qwen/qwen3.8-flash"）-> 跨 provider，校验 provider 合法
        2. 纯模型名 -> (当前 provider, 模型名)
        3. 未配置 / 非法 -> (当前 provider, 当前 provider 的 model)
        """
        raw = (self.lite_model or "").strip()
        if raw:
            if "/" in raw:
                provider, model = raw.split("/", 1)
                provider = provider.strip()
                model = model.strip()
                if provider in _LLM_PROVIDERS and model:
                    return provider, model
                # 非法 provider/model 组合：警告并降级
                from loguru import logger
                logger.warning(
                    f"lite_model 配置非法，降级用当前主 provider: "
                    f"{raw!r}（provider 须为 {_LLM_PROVIDERS}，model 非空）"
                )
            else:
                # 纯模型名：用当前主 provider
                return self.provider, raw
        # 未配置：fallback 到当前主 provider 的 model
        provider_cfg = getattr(self, self.provider, None)
        main_model = provider_cfg.model if provider_cfg else ""
        return self.provider, main_model

    def get_lite_model(self) -> str:
        """返回 lite_model 的纯模型名（未配置时 fallback 到主模型）"""
        return self.get_lite_target()[1]


class StorageConfig(BaseModel):
    """存储配置（所有业务数据集中于此，便于备份和迁移）"""
    base_dir: str = "storage"  # 存储根目录
    # 注意：代码内部使用字节单位，.env 中配置使用 MB 单位
    max_knowledge_file_size: int = 50 * 1024 * 1024  # 知识库文件大小限制（默认 50MB），支持 .env 覆盖
    # 知识库单文档分块数上限（默认 20000）：超过即拒绝上传并提示拆分。
    # 动机见 docs/system/knowledge-base/excel-large-upload-memory-audit.md：
    # 诺度 2026-12-11 事故（40251 chunk 同步嵌入 5-12 分钟 → nginx 超时引发
    # 重试 → 重复入库重复计费）；同规模历史文档（12194 chunk）保持可传
    max_knowledge_chunks: int = 20000
    # 2026-11-13 重工具服务化 §6：通用上传 50MB -> 20MB（image_render 参考图解码
    # 留轻容器的观察期保护配套）；知识库文件限制不动，与移动端 blob 下载 10MB
    # 门槛无关联
    max_general_file_size: int = 20 * 1024 * 1024  # 通用上传文件大小限制（默认 20MB），支持 .env 覆盖


class EmailToolConfig(BaseModel):
    """邮件工具配置"""
    smtp_server: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    imap_server: str = ""
    imap_port: int = 993


class OCRToolConfig(BaseModel):
    """OCR工具配置"""
    provider: str = "baidu"
    baidu_api_key: str = ""
    baidu_secret_key: str = ""


class SearchToolConfig(BaseModel):
    """搜索工具配置"""
    provider: Literal["deepseek", "tavily", "zhipu", "baidu"] = "deepseek"
    tavily_api_key: str = ""
    baidu_api_key: str = ""  # 独立搜索凭据；配置密钥不会自动启用百度
    max_results: int = 5  # 控制上下文长度
    include_answer: bool = True  # 返回 AI 生成的答案摘要
    search_depth: str = "basic"  # basic | advanced
    zhipu_search_engine: Literal[
        "search_std", "search_pro", "search_pro_sogou", "search_pro_quark"
    ] = "search_pro"
    timeout_seconds: float = Field(30.0, gt=0, le=120)


class WebFetchToolConfig(BaseModel):
    """公开文档读取与有界远端回退；仅可信配置控制。"""
    provider: Literal["auto", "native", "remote"] = "auto"
    remote_provider: Literal["tavily", "deepseek"] = "tavily"
    pdf_max_download_mb: int = Field(25, ge=1, le=50)
    total_timeout_seconds: float = Field(90.0, gt=0, le=180)


class MapsToolConfig(BaseModel):
    """地图工具配置"""
    amap_api_key: str = ""


class ASRToolConfig(BaseModel):
    """语音转文字工具配置（阿里云智能语音交互）"""
    provider: str = "aliyun"
    aliyun_access_key_id: str = ""
    aliyun_access_key_secret: str = ""
    aliyun_appkey: str = ""  # 智能语音交互项目 Appkey
    endpoint: str = "nls-gateway-cn-shanghai.aliyuncs.com"  # 阿里云 NLS 一句话识别官方域名


class ToolsConfig(BaseModel):
    """工具配置"""
    email: EmailToolConfig = Field(default_factory=EmailToolConfig)
    ocr: OCRToolConfig = Field(default_factory=OCRToolConfig)
    search: SearchToolConfig = Field(default_factory=SearchToolConfig)
    fetch: WebFetchToolConfig = Field(default_factory=WebFetchToolConfig)
    maps: MapsToolConfig = Field(default_factory=MapsToolConfig)
    asr: ASRToolConfig = Field(default_factory=ASRToolConfig)


class ShortTermMemoryConfig(BaseModel):
    """短期记忆配置"""
    max_messages: int = 200
    ttl: int = 3600


class SummaryLLMConfig(BaseModel):
    """摘要 LLM 配置（独立于主 LLM，可走便宜模型）"""
    provider: str = "deepseek"
    model: str = "deepseek-flash"
    timeout_sec: int = 30


class SourceThresholdOverride(BaseModel):
    """按渠道来源覆盖压缩触发阈值（未配置的键继承全局值）。

    key = runner identity.source（渠道来源，如 wecom_proxy）。注意 web 型渠道
    会话在压缩链路的 source_type 恒为 'chat'（见 executor.py history_source），
    禁止用 source_type 作 key，否则覆盖永远匹配不到。
    """
    token_threshold_ratio: Optional[float] = None    # None=继承全局比例阈值
    token_threshold_absolute: Optional[int] = None   # None=继承全局绝对上限
    message_count_threshold: Optional[int] = None    # None=继承全局消息数阈值


class MidTermMemoryConfig(BaseModel):
    """中期记忆配置（会话内上下文压缩）

    详见 docs/infrastructure/memory/context_compression_design.md
    """
    enabled: bool = True
    # 触发条件（双阈值，任一满足即触发）
    token_threshold_ratio: float = 0.7       # token 主阈值：占模型上下文上限的比例
    token_threshold_absolute: int = 60000    # token 阈值绝对上限：有效阈值=min(比例阈值, 此值)，防大上限模型膨胀过晚才压缩；0=禁用
    message_count_threshold: int = 200       # 消息数兜底阈值（含工具消息）；缓存=0 时靠它兜底极端长会话
    # 按渠道来源覆盖双阈值（2026-12-23）：监控类会话「少条数大消息」（单条 batch
    # 消息 ~3.4k 字符），全局 200 条 / 256K 形成烧钱盲区（单轮轮首 15 积分）
    source_threshold_overrides: Dict[str, SourceThresholdOverride] = Field(default_factory=dict)
    # 分段保留
    header_keep: int = 0                     # 头部保留消息数（0=开场消息一并压缩，避免摘要与开场原文的时序倒挂）
    tail_keep: int = 30                      # 尾部保留消息数（按工具链边界对齐）
    # 摘要 LLM（自适应下限；实际 max_tokens = clamp( COMPRESS区tokens÷50, 此值, 4096 )）
    summary_max_tokens: int = 1500
    summary_llm_retry: int = 2               # 摘要 LLM 调用重试次数
    summary_llm: SummaryLLMConfig = Field(default_factory=SummaryLLMConfig)
    # 工具结果预处理
    large_tool_result_truncate_chars: int = 2000
    # 后台定时任务扫描（Phase 8 补漏机制，§2.5）
    background_scan_enabled: bool = False       # 默认关闭，部署时在 config.yaml 开启
    background_scan_interval_sec: int = 600     # 扫描周期，默认 10 分钟
    background_scan_batch_size: int = 50        # 单次扫描最多处理 session 数


class LongTermMemoryConfig(BaseModel):
    """长期记忆配置"""
    enabled: bool = False
    storage_dir: str = "storage/memory"    # 已废弃的旧记忆根目录，仅用于定位旧文件迁移到 storage/tenants/{tenant_id}/memory/
    summary_cron: str = "0 2 * * *"        # 每日自动总结执行时间
    max_users_per_run: int = 50            # 单次总结最多处理用户数
    max_inject_tokens: int = 2000          # 注入上下文的最大 token 数


class MemoryConfig(BaseModel):
    """记忆配置"""
    short_term: ShortTermMemoryConfig = Field(default_factory=ShortTermMemoryConfig)
    mid_term: MidTermMemoryConfig = Field(default_factory=MidTermMemoryConfig)
    long_term: LongTermMemoryConfig = Field(default_factory=LongTermMemoryConfig)
    cleanup_interval: int = 300  # 过期会话清理间隔（秒）


class RedisConfig(BaseModel):
    """Redis 配置"""
    enabled: bool = False
    host: str = "localhost"
    port: int = 6379
    password: str = ""
    db: int = 0
    ssl: bool = False
    key_prefix: str = ""  # Key 前缀，多实例共享同一 Redis 时用于隔离
    # 夜间巡检开关：仅生产本地容器实例启用（测试环境为腾讯云托管 Redis，
    # 云监控覆盖，无需自巡检）
    inspection_enabled: bool = False


class AuthConfig(BaseModel):
    """认证配置"""
    enabled: bool = True
    default_role: str = "employee"


class BehaviorLogConfig(BaseModel):
    """用户行为审计日志配置（src/services/behavior_log.py）"""
    retention_days: int = 180  # 日志保留天数，超期由 scheduler 每日清理任务分批删除


class MasterAgentSkillsConfig(BaseModel):
    """主智能体 Skill 配置"""
    allowed: List[str] = Field(default_factory=list)  # 允许的 skills 列表，空列表表示允许所有


class SubagentSkillsConfig(BaseModel):
    """子智能体 Skill 配置"""
    default_allowed: List[str] = Field(default_factory=list)  # 默认允许列表


class SkillDeviceExecutionConfig(BaseModel):
    """插件 skill 设备执行配置（M2 执行路由，docs/system/runtime-plugin-host-architecture-design.md 第9节）

    enabled=false 时 evaluate_device_execution 判定 c 项不满足（DEVICE_EXECUTION_DISABLED
    拦截，不建 invocation）；timeout/max_args/max_arg_chars 为云端入队前命令门禁上限，
    设备侧双端强制同值（设备 timeout 另取 min(下发值, 设备硬顶 1800s)）。
    """
    enabled: bool = False  # M2 设备执行开关，默认关
    timeout_seconds: int = 900  # 单次执行超时（proxy 轮询超时 + payload 下发值）
    max_args: int = 16  # args 数量上限
    max_arg_chars: int = 500  # 单 arg 字符上限
    max_stdout_chars: int = 200_000  # 工具结果 stdout 截断上限（尾部保留）


class SkillPluginsConfig(BaseModel):
    """外部 Skill 插件配置（M1 知识层，docs/system/runtime-plugin-host-architecture-design.md 第9节）

    目录链低 → 高：repo_dir（仓库根第一方插件位，compose 已挂载）→
    storage_subdir（运维动态安装位）。审批门唯一出口 src/core/skill_plugin_gate.py；
    插件 skill 经审批 + allowed 白名单后对 Agent 可见，M1 只读不可执行
    （skill_executor 入口全量拦截；M2 起已审批 device 声明经下方 device_execution 放行）。
    """
    enabled: bool = False  # 总开关，默认关（合入即安全）
    repo_dir: str = "skills"  # 相对仓库根（容器内 /app/skills）；绝对路径按原样使用
    storage_subdir: str = "skills/plugins"  # 相对 configured_storage_root()
    approvals_subpath: str = "skills/plugin-approvals.json"  # 审批清单，相对 storage 根
    # M2 设备执行链路（docs/system/runtime-plugin-host-architecture-design.md 第9节）：
    # 默认关——放行需「已审批插件 + execution=device + 审批含 entries/exec_hash」全满足
    device_execution: SkillDeviceExecutionConfig = Field(default_factory=SkillDeviceExecutionConfig)


class SkillsConfig(BaseModel):
    """Skill 全局配置"""
    master_agent: MasterAgentSkillsConfig = Field(default_factory=MasterAgentSkillsConfig)
    subagent: SubagentSkillsConfig = Field(default_factory=SubagentSkillsConfig)
    plugins: SkillPluginsConfig = Field(default_factory=SkillPluginsConfig)


class AgentVerboseFeedbackConfig(BaseModel):
    """Agent 用户可见中间消息（verbose）配置（Phase 1）

    详见 docs/system/agent-application-architecture-design.md §6.4。
    字段语义与 src/core/verbose_feedback.VerboseFeedbackConfig（运行期冻结副本）
    一致；默认开启（2026-09-01 产品决策，替代原"首版灰度前关闭"策略）。
    force_disabled 是最高优先级全局 kill switch：置 true 后任何请求级、渠道级
    或旧 waiting_indicator 配置都不能启用 verbose。
    2026-09-01 产品决策：system watchdog（8 秒兜底）已删除，verbose 仅由策略
    （Skill metadata / Tool get_user_feedback / delegate 固定文案）产生，
    fallback_message 仅作 policy 文案违规时的降级模板。
    """
    force_disabled: bool = False
    enabled: bool = True
    max_per_turn: int = 1
    max_text_chars: int = 60
    delivery_timeout_seconds: float = 5
    fallback_message: str = "正在处理你的请求，复杂任务可能需要一点时间，请耐心等待。"


class AgentConfig(BaseModel):
    """智能体全局配置（config.yaml agent 节，有类型声明）

    兼容说明：此前 agent 节依赖 Settings.Config.extra="allow" + _AttrDict 动态挂载，
    消费点仅 _resolve_reply_style 的 getattr(settings, 'agent', None) /
    getattr(agent_cfg, 'reply_style', None)，改为声明式模型后两条访问路径行为不变。
    """
    reply_style: str = ""  # 默认回复风格 ID，对应 src/prompts/styles/{style_id}.md；空表示不注入
    verbose_feedback: AgentVerboseFeedbackConfig = Field(default_factory=AgentVerboseFeedbackConfig)
    # 租户数字员工副本（tenant_agent_instances 副本实例行）数量上限，防滥用
    tenant_instance_max: int = 20


class AppConfig(BaseModel):
    """应用配置"""
    name: str = "aid-work-agent"
    version: str = "1.0.0"
    debug: bool = False
    llm_debug: bool = False
    host: str = "0.0.0.0"
    port: int = 8000
    # 对外可访问的基础 URL，用于构造文件下载链接等完整 URL
    # 生产环境应设置为实际域名，如 "https://your-domain.com"
    public_base_url: str = ""
    # 仿真环境（staging）开关：SIMULATION_MODE=1 时启用副作用防护
    # （主动外呼 dry-run、租户附件磁盘删除跳过），见 src/core/simulation.py
    simulation_mode: bool = False


class SaasConfig(BaseModel):
    """SaaS 多租户配置"""
    tenant_skills_dir: str = "storage/tenants"
    default_max_instances: int = 5
    default_max_users: int = 50


class CorsConfig(BaseModel):
    """CORS 配置"""
    allowed_origins: List[str] = Field(default_factory=lambda: [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:7860",
        "https://*.aidingyi.cn",
    ])


class SmsConfig(BaseModel):
    """短信配置"""
    channel: str = ""  # 当前使用的短信通道，如 "ZhuTong"
    username: str = ""  # 助通用户名
    password: str = ""  # 助通密码
    signature: str = ""  # 短信签名
    template_yzm: str = ""  # 验证码模板ID（助通）
    qb_sms_code: str = ""  # 短信验证码 bypass 码（用于测试/演示）
    aliyun_access_key_id: str = ""  # 阿里云短信 AccessKey ID
    aliyun_access_key_secret: str = ""  # 阿里云短信 AccessKey Secret
    aliyun_sign_name: str = ""  # 阿里云短信签名名称
    aliyun_template_yzm: str = ""  # 阿里云验证码模板CODE（如 SMS_123456789）
    tencent_secret_id: str = ""  # 腾讯云 SecretId
    tencent_secret_key: str = ""  # 腾讯云 SecretKey
    tencent_sms_sdk_app_id: str = ""  # 腾讯云短信 SmsSdkAppId（控制台应用ID）
    tencent_sign_name: str = ""  # 腾讯云短信签名名称
    tencent_template_yzm: str = ""  # 腾讯云验证码模板ID（纯数字）
    chuanglan_app_id: str = ""  # 创蓝253 AppID（统一应用 API Key，形如 PROD_XXXXXXXX）
    chuanglan_app_secret: str = ""  # 创蓝253 AppSecret（CheckSum 签名用）
    chuanglan_template_yzm: str = ""  # 创蓝253 验证码模板ID（如 1022923760）


class BillingConfig(BaseModel):
    """积分计费配置（#37 租户积分充值与计费）

    - usage_factor: 用量系数，token 成本价 × 系数 = 积分用量（向上取整）
    - video_gen_usage_factor: 视频创作用量系数，视频秒数 × 单价 × 系数 = 积分用量（向上取整）
      视频创作智能体（video-agent）按秒计费专用，区别于主业务按 token 计费
    - embedding_usage_factor: 向量模型用量系数，embedding token × 单价 × 系数 = 积分用量
      知识库向量化、检索 query 向量化等场景使用 text-embedding-v3 等模型计费
    - asr_usage_factor: 语音识别用量系数，ASR 调用次数 × 单价 × 系数 = 积分用量
      阿里云 NLS 一句话识别按次计费
    """
    # 2026-11-06 定版 50：积分售价 0.1 元/积分下的正式用量系数（此前 100 为早期占位）
    usage_factor: int = 50
    video_gen_usage_factor: int = 33
    embedding_usage_factor: int = 100
    asr_usage_factor: int = 100
    image_usage_factor: int = 100


class DeploymentConfig(BaseModel):
    """部署形态配置

    - private_cloud: 私有云部署（客户自购 API key/短信通道，费用自行承担）。
      True 时隐藏/简化公有云专属能力：前台不展示"积分"概念（用量页改显 token 分项、
      隐藏充值记录入口、跳过余额提醒），短信发送不扣费
    - tenant_hidden_menus: 租户前台侧边栏隐藏菜单键列表（.env TENANT_HIDDEN_MENUS，
      逗号分隔）。私有云按客户需要裁剪菜单，仅控制显示，页面直链由后端 404 兜底。
      合法键：api_config(API配置) / wechat_mp(公众号内容) / local_tools(本地工具) /
      wecom_agent(企业微信Agent) / weixin_agent(微信Agent) / external_systems(外部系统) /
      connect_email(连接邮箱) / token_usage(Token用量) / reply_styles(回复风格) /
      behavior_logs(行为日志)；未识别的键忽略
    """
    private_cloud: bool = False
    tenant_hidden_menus: List[str] = Field(default_factory=list)

    @validator("tenant_hidden_menus", pre=True)
    def _parse_tenant_hidden_menus(cls, v):
        """兼容 config.yaml 空占位符（${TENANT_HIDDEN_MENUS:-} 替换为空串）与逗号分隔字符串"""
        if v is None or v == "":
            return []
        if isinstance(v, str):
            return [m.strip() for m in v.split(",") if m.strip()]
        return v


class PreSalesPushConfig(BaseModel):
    """外部推送（recap 任务 external_push）配置

    键名沿用历史（pre_sales），enabled 是 external_push 任务的**全局**总开关，
    对所有配置了该 recap 任务的智能体生效（文档按子智能体隔离：各读各的
    {subagent}-api.md）。

    - enabled: 总开关，置 false 即恢复纯对话（回滚手段）
    - summary_max_tokens: 摘要 LLM 单次生成上限
    - max_tool_rounds: 推送工具循环轮次上限（1 轮 = 1 次主模型调用）
    """
    enabled: bool = True
    summary_max_tokens: int = 300
    max_tool_rounds: int = 8


class ExternalPushConfig(BaseModel):
    """外部系统推送配置（docs/subagent/recap-mechanism-design.md §6）"""
    pre_sales: PreSalesPushConfig = Field(default_factory=PreSalesPushConfig)


class TencentDocsConfig(BaseModel):
    """腾讯文档 OpenAPI 接入配置（docs/plans/plan-tencent-docs-knowledge-import.md §7.1）

    Phase 1 仅凭据直连（个人开发者 Token 或后续 OAuth token 经 env 注入）；
    OAuth 授权流上线后 access_token 改为按 (tenant_id, user_id) 加密存储，
    本段仅保留应用级 client_id 与频控/配额参数。
    """
    enabled: bool = False
    client_id: str = ""
    access_token: str = ""      # 开发测试期个人 Token；生产禁止落配置
    open_id: str = ""
    # OAuth 第三方应用（任务 #2，2026-11-20 过审）
    oauth_client_id: str = ""
    oauth_client_secret: str = ""  # 仅服务端 env，不下发前端、不落库
    oauth_redirect_uri: str = "https://agent.aidingyi.cn/api/knowledge/tdoc/oauth/callback"
    oauth_state_ttl_seconds: int = 600  # 回调 state 一次性防 CSRF 有效期（code 本身 10 分钟）
    request_timeout: int = 30
    export_daily_limit: int = 9  # 官方每 openID 每日导出配额


class ClientConfig(BaseModel):
    """协会客户端配置（docs/tools/association-client-design.md）

    - credit_multiplier: 客户端积分膨胀系数，标准积分 × 此系数 = 客户端实扣（默认10倍）
    - llm_request_timeout: 客户端 LLM 代理请求超时（秒）
    - web_search_credit_cost: 联网搜索（/web-search）每次固定扣减积分，与结果条数无关；
      provider 报错不扣费
    - web_search_provider: 联网搜索 provider，经 web_search.registry.create_provider 创建
      （默认 deepseek 独立 Search API，不调用模型）
    """
    credit_multiplier: float = 10.0
    llm_request_timeout: int = 120
    web_search_credit_cost: float = Field(default=0.2, gt=0)
    web_search_provider: Literal["deepseek", "tavily", "zhipu", "baidu"] = "deepseek"


class ResumeVLConfig(BaseModel):
    """简历云端 VL 识别配置（2026-09-17 去 OCR 化，boss-resume-vl-recognition-design.md §4.1）

    - model: 缺省识别模型，provider/model 语法。GLM-5.3-Flash 为 GLM-5 系首个原生
      多模态（输入 0.8/输出 2.8 元/M tokens）；主链路 provider 可能是纯文本模型，
      VL 调用经 chat_direct 指定本通道直连，绝不随主链路漂移
    - allowed_models: 请求可显式指定的模型白名单（精确匹配）。识别费按份固定积分，
      放行任意模型会造成「指定贵模型 + 固定低价」的计费错配；空列表 = 只允许默认模型
    """
    model: str = "zhipu/GLM-5.3-Flash"
    allowed_models: List[str] = Field(default_factory=lambda: ["zhipu/GLM-5.3-Flash"])


class BossToolBillingConfig(BaseModel):
    """BOSS 本地工具按次计费（2026-08-31 租户交付；台账/扣费复用协会 client_usage_logs 模式）

    与 LLM token 计费是两个独立维度：租户的真实推理成本（主智能体/招聘子智能体/简历评分
    的 LLM token）已全部经 chat_records 管线计费；本配置是本地自动化动作的附加计费维度，
    用于分摊设备占用、简历云端识别与 BOSS 权益（开聊权益）消耗。
    所有价格可经 config.yaml 的 boss_tool_billing 节覆盖，价格设 0 即免费。

    - enabled: 总开关（False 时全免费，不查余额不扣费）
    - default_credit_price: 未列入 tool_credit_prices 的工具单次价格（默认 0=免费）
    - tool_credit_prices: 按工具名单次价格（积分）。只在工具成功时扣，
      失败/超时/取消不扣；默认值依据：外部写动作（消耗 BOSS 开聊权益/真实触达候选人）
      与简历识别收费，纯导航/探查免费
    - resume_recognition_price: 简历识别费单价（积分/份，2026-09-17 去 OCR 化）。
      客户端只滚动截图+拼接（截图免费，detail/batch 按次费为 0），云端 VL 识别成功
      且入库成功后按份扣（tool_name=boss_resume_recognition 直记，成本依据见
      boss-resume-vl-recognition-design.md §4.3）
    """
    enabled: bool = True
    default_credit_price: float = 0.0
    tool_credit_prices: Dict[str, float] = Field(default_factory=lambda: {
        # 外部写动作
        "boss_greet": 1.0,
        "boss_greet_detail": 1.0,
        "boss_send_to": 1.0,
        "boss_send_current": 1.0,
        # 牛人主动回复（一条消息加两个交换申请算一次调用，与 boss_send_to 同价）
        "boss_inbound_reply": 1.0,
        "boss_accept_resume": 1.0,
        "boss_reject_current": 0.5,
        # 简历链路（截图免费，识别费另计：成功一份扣一份 resume_recognition_price）
        "boss_resume_detail": 0.0,
        "boss_resume_batch": 0.0,
        "boss_resume_next": 0.0,
        # 详情页三件套的页面状态操作（找人开详情/收尾关闭，与 goto/open_chat 同类免费；
        # 写动作 boss_greet_detail 已按 1.0 收费，见上——筛选主路径 2026-09-28 切详情页）
        "boss_open_detail": 0.0,
        "boss_close_detail": 0.0,
        # 页面筛选操作
        "boss_select_job": 0.5,
        "boss_filter": 0.5,
        # 其余（goto/clear_filter/filter_options/list_jobs/read_chat/open_chat/
        # jobs_list/interview_notify/interview_demo/overlay_inspect/overlay_dismiss）默认 0
    })
    # 简历识别费（积分/份）：默认 1.0 与原 detail 按次费持平，用户感知不变；
    # 配 0 可随时停扣（回退手段，见设计 §7）
    resume_recognition_price: float = 1.0

    # 弹层自愈（overlay heal，2026-08-31）：本地工具失败（UI_CHANGED/BUSY）后云端自动
    # 「导出弹层候选 → 启发式/LLM 选关闭控件 → 关闭 → 重试原操作一次」。
    # 旧文本链专项费保留兼容；新视觉链只由后台API按实际用量×20，不叠专项费。
    overlay_heal_enabled: bool = True
    overlay_heal_price: float = 2.0
    # Shared visual recovery steps, separate from each command's ordinary retry.
    visual_recovery_max_steps: int = Field(default=3, ge=1, le=10)


class ClientUsageReportConfig(BaseModel):
    """客户端通用用量上报（C 模式，客户端计费统一接入 P4，2026-09）

    面向"本地自主执行、不经服务端下发"的未来客户端：客户端经
    POST /api/client/v1/usage/report 上报事实（命令/参数摘要/次数），
    金额由服务端按本价目表计算——客户端永远不上报金额（设计 §4.0/§4.4）。
    幂等：client_ref_id 唯一索引（tenant + client_ref_id），重复上报返回首次结果。

    - enabled: 总开关（默认关，有真实 C 模式客户端接入再开启）
    - default_credit_price: 未列入 command_credit_prices 的命令单次价格（默认 0=免费）
    - command_credit_prices: 命令单价（积分/次），key 匹配优先级
      "client_name:command"（同命令按客户端差异化定价）> "command"；
      quantity>1 时按 单价×数量 计费，ceil 到分
    """
    enabled: bool = False
    default_credit_price: float = 0.0
    command_credit_prices: Dict[str, float] = Field(default_factory=lambda: {
        # 会话历史解析：/session-history 端点已在服务端按 GLM token 用量计费
        # （成本×100 积分），C 模式若再上报同名 command 按 0 计，防双扣
        "session_history": 0.0,
    })


class DataAnalysisConfig(BaseModel):
    """数据分析大表取数配置（设计 §5.11）。

    - large_table_cell_limit: 有单列主键的表全量精确取回的「值的个数」上限
      （行数×列数），超过则退回前 1 万行取样并向模型说明。按值的个数计而非
      行数：内存占用与行列乘积正相关，100 万行 × 20 列与 200 万行 × 10 列
      同一量级。无主键上限、批大小、加载时限、锁等待等其余数值为代码常量，
      见 db_connector。
    - snapshot_ttl_seconds: 短时快照缓存有效期（秒，设计 §5.7）。同一张全量
      精确取回的大表在有效期内再次加载直接复用 parquet 快照，不连源库。
    - snapshot_cache_max_gb: 快照缓存 parquet 总量上限（GB），超出按取数时间
      从旧到新淘汰。
    """
    large_table_cell_limit: int = Field(default=20_000_000, gt=0)
    snapshot_ttl_seconds: int = Field(default=600, gt=0)
    snapshot_cache_max_gb: int = Field(default=2, gt=0)


class BossVisualConfig(BaseModel):
    """Single-image BOSS diagnostic API. New requests freeze server-side fee factor 20; historical rows retain their factor."""
    model: str = "zhipu/GLM-5.3-Flash"
    timeout_seconds: int = Field(default=120, gt=0)


class SessionHistoryConfig(BaseModel):
    """会话聊天记录解析配置（M10a，POST /api/client/v1/session-history）

    - model: 解析模型，provider/model 语法。锁定 GLM-5.3-Flash（zhipu 原生多模态），
      不用 glm-5.3-flashx——2026-09-28 实测其思考 token 翻倍无提速、价格 2.5 倍、
      time 沿袭质量差。该模型强制思考不可关，压延迟靠服务端并行分页调用。
    - input_price_per_m / output_price_per_m: 智谱价目（元/百万 token），计费只依赖
      这两个常量、不查 token_cost_prices 表。来源：智谱开放平台 GLM-5.3-Flash 价目，
      2026-09-17 核对（与 resume_vl 设计文档同源）；调价只改这里。
    - credit_multiplier: 计费倍率，积分 = ceil(token 成本(元) × 倍率 × 100) / 100。
      用户定稿 100（即 1 元 = 100 积分）；区别于 /llm/chat 的「标准积分 ×10」客户端系数。
    - min_credit_charge: 最低计费保护：单次计费不足该值按该值收（积分）
    - page_timeout_seconds: 单页 GLM 调用超时（秒）；失败页跳过，全部失败才 502
    """
    model: str = "zhipu/GLM-5.3-Flash"
    input_price_per_m: float = 0.8
    output_price_per_m: float = 2.8
    credit_multiplier: int = 100
    min_credit_charge: float = 1.0
    page_timeout_seconds: int = 120


class DesktopAgentConfig(BaseModel):
    """Desktop D1 is disabled until a strong server-side ticket secret is provided."""
    enabled: bool = False
    authorization_ticket_secret: str = ""
    authorization_ticket_ttl_seconds: int = 120
    policy_revision: str = "desktop-d1-v1"
    allowed_remote_tools: List[str] = Field(default_factory=list)


class AgentRunnerPeerConfig(BaseModel):
    """Dedicated internal caller credential; unrelated to end-user login tokens."""
    sources: List[str] = Field(default_factory=lambda: ["chat"])


class AgentRunnerLimitsConfig(BaseModel):
    """Byte ceilings for durable persistence and single-input admission.

    Admission limits reject a single oversized request/control before any row is
    written (HTTP 413); checkpoint/snapshot limits convert an oversized durable
    serialization into an explicit storage failure instead of silent growth.
    """
    request_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    checkpoint_bytes: int = Field(default=8 * 1024 * 1024, ge=65536, le=256 * 1024 * 1024)
    snapshot_bytes: int = Field(default=2 * 1024 * 1024, ge=65536, le=64 * 1024 * 1024)


class AgentRunnerConfig(BaseModel):
    enabled: bool = False
    web_enabled: bool = False
    plugin_trust_roots: str = ""
    durable_sleep_enabled: bool = False
    auto_local_recovery_providers: List[str] = Field(default_factory=list)
    api_url: str = "http://127.0.0.1:8091"
    web_service_id: str = "web"
    # 服务间明文凭据：主 API 与 runner-api 共用同一 .env 注入，恒等比较即验证。
    # 4 套环境 .env 各自独立，config.yaml 不再存 token_hash。
    web_service_token: str = ""
    peers: Dict[str, AgentRunnerPeerConfig] = Field(default_factory=dict)
    host: str = "127.0.0.1"
    port: int = Field(default=8091, ge=1, le=65535)
    lease_seconds: int = Field(default=30, ge=5)
    heartbeat_seconds: int = Field(default=10, ge=1)
    # P0① 自愈边界：cancel_requested 已置位但执行进程超过该宽限仍未提交终态
    # （挂死），监督进程强制回收槽位。默认高于实测合法取消延迟（to_thread 长调用
    # 下 10~17 分钟），避免误杀正常的取消核对流程。
    cancel_grace_seconds: int = Field(default=1200, ge=60)
    poll_seconds: float = Field(default=1.0, gt=0)
    concurrency: int = Field(default=1, ge=1, le=1)
    # 槽内并发（A 方案，设计 §6；2026-11-13 §9 池路由退役后全部 worker 等价）：
    # 执行进程内并发执行体数，置 1 即回退单执行体拓扑。
    slot_concurrency: int = Field(default=4, ge=1, le=16)
    # 事件循环停跳看门狗阈值（秒）：探针超过该时长未在 loop 内响应即判定停跳，
    # 回收本进程执行体并硬退触发容器重启（设计 §6.2）。
    watchdog_threshold: int = Field(default=15, ge=5, le=300)
    # 重工具远程派发白名单（2026-11-13 重工具服务化 §9 语义切换，原判型清单退役）：
    # HEAVY_TOOLS_MODE=remote 时清单内工具经代理/处理器远程派发到重工具服务；
    # 按工具注册 name 匹配。清单移除某项即该工具回退轻容器本地执行。
    heavy_tools: List[str] = Field(default_factory=list)
    limits: AgentRunnerLimitsConfig = Field(default_factory=AgentRunnerLimitsConfig)

    @validator("heartbeat_seconds")
    def heartbeat_margin(cls, value, values):
        if value * 2 > values.get("lease_seconds", 30):
            raise ValueError("AGENT_RUNNER_HEARTBEAT_REQUIRES_HALF_LEASE_MARGIN")
        return value


class ScreenStreamConfig(BaseModel):
    """Runtime 桌面实时画面（runtime-screen-stream-design.md 5.6）。

    画面走 WebRTC 点对点直连，服务器只转交建连信令，所以这里只配 STUN、不配 TURN，
    也不签发任何中转凭据。enabled=False 时六个接口返回 503，心跳不再带画面字段。
    """
    enabled: bool = True
    # 为空时只有局域网直连可用，跨网络会以「当前网络无法直连」结束
    stun_urls: List[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _blank_means_default(cls, value):
        """这一节里留空的值一律按缺省处理，不让只影响画面功能的配置错误拖垮服务启动。

        YAML 里留空读出来是 None：整个 screen_stream: 节留空时 value 是 None，按空字典处理；
        节里某个键留空（enabled:、stun_urls:）时是值为 None 的键，把它去掉，这个字段就用各自的缺省值
        （enabled 缺省为真，stun_urls 缺省为空列表）。留空不记告警。
        注意：模型里目前没有以 None 为有效值的字段，所以可以一律去掉；以后新增字段如果允许 None，
        要在这里排除。
        """
        if value is None:
            return {}
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if item is not None}
        return value

    @validator("stun_urls", pre=True)
    @classmethod
    def _stun_servers_only(cls, value):
        """只保留协议是 stun 或 stuns 的地址（协议名不区分大小写），顺序不变。

        共同契约 2.25：服务端只下发 STUN 地址。混进来的 TURN 地址（可能带凭据）、不带协议头的、
        不是字符串的条目一律丢弃并告警；告警里只写丢弃了几条，不写地址。
        这里不抛异常：只影响画面功能的配置错误，不该让整个服务起不来。
        """
        if not isinstance(value, list):
            return value
        kept = []
        for url in value:
            scheme, colon, _ = url.partition(":") if isinstance(url, str) else ("", "", "")
            if colon and scheme.lower() in STUN_SCHEMES:
                kept.append(url)
        dropped = len(value) - len(kept)
        if dropped:
            logger.warning(f"后端日志：实时画面配置 screen_stream.stun_urls 里有 {dropped} 条不是 STUN 地址，已丢弃")
        return kept


class RuntimeReleasesConfig(BaseModel):
    """Approved release files and the independent channel verification keys."""

    root: str = ""
    acceptance_public_key: str = ""
    production_public_key: str = ""


class NotificationPreviousKey(BaseModel):
    private_key: SecretStr = Field(default_factory=lambda: SecretStr(''))
    accept_until: datetime | None = None


class WebPushConfig(BaseModel):
    enabled: bool = False
    key_id: str = Field(default='v1', min_length=1, max_length=64)
    public_key: str = ''
    private_key: SecretStr = Field(default_factory=lambda: SecretStr(''))
    subject: str = ''
    previous_keys: Dict[str, NotificationPreviousKey] = Field(default_factory=dict)
    allowed_hosts: List[str] = Field(default_factory=lambda: [
        'fcm.googleapis.com', 'updates.push.services.mozilla.com',
        'web.push.apple.com', '*.notify.windows.com'])
    timeout_seconds: int = Field(default=10, ge=1, le=30)


class NotificationsConfig(BaseModel):
    rate_per_second: int = Field(default=5, ge=1, le=100)
    ttl_seconds: int = Field(default=86400, ge=60, le=604800)
    max_attempts: int = Field(default=6, ge=1, le=20)
    concurrency: int = Field(default=4, ge=1, le=16)
    lease_seconds: int = Field(default=120, ge=90, le=600)
    poll_seconds: float = Field(default=2.0, gt=0, le=60)
    batch_size: int = Field(default=50, ge=1, le=200)
    retention_days: int = Field(default=30, ge=1, le=365)
    allowed_tenants: List[str] | None = None  # None: all active tenants; []: none.
    timeout_seconds: int = Field(default=10, ge=1, le=30)
    # 租户管理员通知（计费提醒/反滥用告警）场景开关；通知基础设施本身常开（无总开关）。
    tenant_events_enabled: bool = True
    tenant_credit_low_enabled: bool = True
    tenant_expiry_enabled: bool = True
    tenant_credit_low_days: int = Field(default=7, ge=1, le=90)  # 预计耗尽日不足该天数才提醒
    tenant_expiry_thresholds: List[int] = Field(default_factory=lambda: [30, 7, 1])
    web_push: WebPushConfig = Field(default_factory=WebPushConfig)
    # 手动任务时长阈值（秒，wecom-app-task-notification-design §4.2）：
    # source=chat 的 runner 本次执行时长达到该值才发布 task.completed，
    # 避免快问快答被推送；定时任务（scheduled）不受此限；0 表示不设阈值
    wecom_task_min_seconds: int = Field(default=300, ge=0, le=86400)


class AntiAbuseTenantDefaultPolicy(BaseModel):
    """租户兜底绑定的平台默认值：租户未保存自定义行时隐式生效（设计 §3.1）"""
    mode: str = Field(default='observe', pattern=r'^(observe|enforce)$')
    policies: List[Dict[str, Any]] = Field(default_factory=list)


class AntiAbuseConfig(BaseModel):
    # 防滥用策略 Phase 1（docs/system/saas/anti-abuse-policy-design.md）：观察闭环
    scanner_enabled: bool = True
    scanner_interval_seconds: int = Field(default=300, ge=60, le=3600)
    # 阈值初值为宽松占位，观察期按 abuse_events 数据校准（设计 §3.1/§9）
    tenant_default: AntiAbuseTenantDefaultPolicy = Field(default_factory=AntiAbuseTenantDefaultPolicy)


class WecomProxyPilotGroup(BaseModel):
    tenant_id: str
    device_id: str
    account: str


class WecomProxyConfig(BaseModel):
    dual_slot_groups: List[WecomProxyPilotGroup] = Field(default_factory=list)
    batch_monitor_groups: List[WecomProxyPilotGroup] = Field(default_factory=list)
    prepared_reply_groups: List[WecomProxyPilotGroup] = Field(default_factory=list)


class KnowledgeIngestConfig(BaseModel):
    """知识库异步上传队列（excel-large-upload-memory-audit.md P1）

    上传接口秒回入队，background 容器按并发闸门逐个处理。混部小内存环境
    （诺度 background 1.5G）单文档处理峰值 ~700MB，默认并发 1；资源充裕
    的部署可上调。
    """
    concurrency: int = 1                 # 同时处理的任务数（内存×并发，默认 1 保混部安全）
    stale_processing_minutes: int = 90   # processing 超时回收阈值（进程崩溃残留重跑）
    task_retention_days: int = 7         # 终态任务保留天数（过期清理行 + 失败任务残留文件）


class Settings(BaseModel):
    """全局配置"""
    app: AppConfig = Field(default_factory=AppConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    behavior_log: BehaviorLogConfig = Field(default_factory=BehaviorLogConfig)
    skills: SkillsConfig = Field(default_factory=SkillsConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    saas: SaasConfig = Field(default_factory=SaasConfig)
    cors: CorsConfig = Field(default_factory=CorsConfig)
    sms: SmsConfig = Field(default_factory=SmsConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    billing: BillingConfig = Field(default_factory=BillingConfig)
    deployment: DeploymentConfig = Field(default_factory=DeploymentConfig)
    video_gen: VideoGenConfig = Field(default_factory=VideoGenConfig)
    image_gen: ImageGenConfig = Field(default_factory=ImageGenConfig)
    client: ClientConfig = Field(default_factory=ClientConfig)
    boss_tool_billing: BossToolBillingConfig = Field(default_factory=BossToolBillingConfig)
    resume_vl: ResumeVLConfig = Field(default_factory=ResumeVLConfig)
    data_analysis: DataAnalysisConfig = Field(default_factory=DataAnalysisConfig)
    external_push: ExternalPushConfig = Field(default_factory=ExternalPushConfig)
    client_usage_report: ClientUsageReportConfig = Field(default_factory=ClientUsageReportConfig)
    session_history: SessionHistoryConfig = Field(default_factory=SessionHistoryConfig)
    boss_visual: BossVisualConfig = Field(default_factory=BossVisualConfig)
    desktop_agent: DesktopAgentConfig = Field(default_factory=DesktopAgentConfig)
    agent_runner: AgentRunnerConfig = Field(default_factory=AgentRunnerConfig)
    wecom_proxy: WecomProxyConfig = Field(default_factory=WecomProxyConfig)
    screen_stream: ScreenStreamConfig = Field(default_factory=ScreenStreamConfig)
    runtime_releases: RuntimeReleasesConfig = Field(default_factory=RuntimeReleasesConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)
    anti_abuse: AntiAbuseConfig = Field(default_factory=AntiAbuseConfig)
    tencent_docs: TencentDocsConfig = Field(default_factory=TencentDocsConfig)
    knowledge_ingest: KnowledgeIngestConfig = Field(default_factory=KnowledgeIngestConfig)

    # 认证相关配置（从环境变量加载）
    qb_token: str = ""  # 平台管理员超级token（明文，仅用于向后兼容，推荐使用 qb_token_hash）
    qb_token_hash: str = ""  # 平台管理员超级token 的 bcrypt 哈希值（推荐）
    max_concurrent_tokens: int = 2  # 同一用户最大并发 token 数
    password_rule: str = r"^(?=.*[A-Za-z])(?=.*\d).{8,50}$"  # 密码正则规则
    password_msg: str = "长度8-50位，必须有字母+数字"  # 密码规则提示信息

    class Config:
        extra = "allow"


class _AttrDict:
    """将字典递归转换为支持属性访问的对象，用于自动加载 YAML 配置中的额外字段。

    对于 config.yaml 中未在 Settings.__fields__ 里定义的顶层节点，
    会自动转换为 _AttrDict 实例，使得 settings.xxx.yyy 形式的访问可用。
    """

    def __init__(self, data: dict):
        for key, value in data.items():
            if isinstance(value, dict):
                setattr(self, key, _AttrDict(value))
            elif isinstance(value, list):
                setattr(self, key, [
                    _AttrDict(item) if isinstance(item, dict) else item
                    for item in value
                ])
            elif isinstance(value, str) and value.lower() == "false":
                setattr(self, key, False)
            elif isinstance(value, str) and value.lower() == "true":
                setattr(self, key, True)
            else:
                setattr(self, key, value)

    def __repr__(self):
        return f"_AttrDict({self.__dict__})"


def _substitute_env_vars(value: Any) -> Any:
    """递归替换环境变量占位符，支持 ${VAR_NAME} 和 ${VAR_NAME:-default} 语法"""
    if isinstance(value, str):
        if value.startswith("${") and value.endswith("}"):
            env_expr = value[2:-1]
            # 处理 ${VAR:-default} 语法
            if ":-" in env_expr:
                env_var, default_val = env_expr.split(":-", 1)
                return os.getenv(env_var, default_val)
            return os.getenv(env_expr, "")
        return value
    elif isinstance(value, dict):
        return {k: _substitute_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [_substitute_env_vars(item) for item in value]
    return value


def load_yaml_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """加载YAML配置文件"""
    if config_path is None:
        config_path = Path(__file__).parent.parent.parent / "configs" / "config.yaml"
    
    if not config_path.exists():
        return {}
    
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
    
    # 替换环境变量
    return _substitute_env_vars(config) if config else {}


def create_settings(config_path: Optional[Path] = None) -> Settings:
    """创建配置实例"""
    # 从YAML文件加载配置
    yaml_config = load_yaml_config(config_path)
    
    # 从环境变量覆盖配置
    # 主 provider 由 LLM_PROVIDER 指定，各 provider 的密钥/模型/地址统一通过
    # 各自的独立环境变量配置（DEEPSEEK_*、QWEN_*、ZHIPU_*）
    if os.getenv("LLM_PROVIDER"):
        yaml_config.setdefault("llm", {})["provider"] = os.getenv("LLM_PROVIDER")

    # LLM_PROVIDER 支持 "a/b/c" 链式写法：首段为主 provider，其余依次为 failover 备用链。
    # 是否启用 failover 由写法自推导：单一 provider = 不启用；链式 = 启用（无独立开关）。
    # 拆链后 llm.provider 恒为单一 provider 名，下游消费方（mid_term / excel_template_ai /
    # travel-quote llm_client 等）无需感知链式格式
    _llm_cfg_for_chain = yaml_config.setdefault("llm", {})
    _raw_provider = str(_llm_cfg_for_chain.get("provider") or "")
    if "/" in _raw_provider:
        _segments = [seg.strip() for seg in _raw_provider.split("/") if seg.strip()]
        _invalid = [seg for seg in _segments if seg not in _LLM_PROVIDERS]
        if _invalid:
            raise ValueError(
                f"LLM_PROVIDER 链式配置含非法 provider: {_invalid}（须为 {_LLM_PROVIDERS}）"
            )
        if len(_segments) != len(set(_segments)):
            raise ValueError(f"LLM_PROVIDER 链式配置存在重复 provider: {_segments}")
        if len(_segments) < 2:
            raise ValueError(f"LLM_PROVIDER 链式配置至少需要 2 个 provider: {_raw_provider!r}")
        _llm_cfg_for_chain["provider"] = _segments[0]
        _failover_cfg_for_chain = _llm_cfg_for_chain.setdefault("failover", {})
        _failover_cfg_for_chain["providers"] = _segments[1:]
        _failover_cfg_for_chain["enabled"] = True

    # 轻量小模型（lite_model），支持 "provider/model" 跨 provider 写法，见 LLMConfig.get_lite_target
    if os.getenv("LITE_MODEL_CODE"):
        yaml_config.setdefault("llm", {})["lite_model"] = os.getenv("LITE_MODEL_CODE")

    # 各 provider 独立环境变量覆盖（主 provider、failover 备用 provider 或子智能体指定）
    # DeepSeek
    ds_cfg = yaml_config.setdefault("llm", {}).setdefault("deepseek", {})
    if os.getenv("DEEPSEEK_API_KEYS"):
        ds_cfg["api_keys"] = os.getenv("DEEPSEEK_API_KEYS")
    if os.getenv("DEEPSEEK_MODEL_CODE"):
        ds_cfg["model"] = os.getenv("DEEPSEEK_MODEL_CODE")
    if os.getenv("DEEPSEEK_BASE_URL"):
        ds_cfg["base_url"] = os.getenv("DEEPSEEK_BASE_URL")

    # DeepSeek 经七牛云（deepseek_qn 槽位，failover 链用）
    dsn_cfg = yaml_config.setdefault("llm", {}).setdefault("deepseek_qn", {})
    if os.getenv("DEEPSEEK_QN_API_KEYS"):
        dsn_cfg["api_keys"] = os.getenv("DEEPSEEK_QN_API_KEYS")
    if os.getenv("DEEPSEEK_QN_MODEL_CODE"):
        dsn_cfg["model"] = os.getenv("DEEPSEEK_QN_MODEL_CODE")
    if os.getenv("DEEPSEEK_QN_BASE_URL"):
        dsn_cfg["base_url"] = os.getenv("DEEPSEEK_QN_BASE_URL")

    # Qwen
    qwen_cfg = yaml_config.setdefault("llm", {}).setdefault("qwen", {})
    if os.getenv("QWEN_API_KEYS"):
        qwen_cfg["api_keys"] = os.getenv("QWEN_API_KEYS")
    if os.getenv("QWEN_MODEL_CODE"):
        qwen_cfg["model"] = os.getenv("QWEN_MODEL_CODE")
    if os.getenv("QWEN_BASE_URL"):
        qwen_cfg["base_url"] = os.getenv("QWEN_BASE_URL")

    # Zhipu
    zhipu_cfg = yaml_config.setdefault("llm", {}).setdefault("zhipu", {})
    if os.getenv("ZHIPU_API_KEYS"):
        zhipu_cfg["api_keys"] = os.getenv("ZHIPU_API_KEYS")
    if os.getenv("ZHIPU_MODEL_CODE"):
        zhipu_cfg["model"] = os.getenv("ZHIPU_MODEL_CODE")
    if os.getenv("ZHIPU_BASE_URL"):
        zhipu_cfg["base_url"] = os.getenv("ZHIPU_BASE_URL")

    # Moonshot（Kimi）：客户端代理端点 model 白名单路由用（weixin-cli 视觉定位）
    moonshot_cfg = yaml_config.setdefault("llm", {}).setdefault("moonshot", {})
    if os.getenv("MOONSHOT_API_KEYS"):
        moonshot_cfg["api_keys"] = os.getenv("MOONSHOT_API_KEYS")
    if os.getenv("MOONSHOT_MODEL_CODE"):
        moonshot_cfg["model"] = os.getenv("MOONSHOT_MODEL_CODE")
    if os.getenv("MOONSHOT_BASE_URL"):
        moonshot_cfg["base_url"] = os.getenv("MOONSHOT_BASE_URL")

    # 视频生成（多 provider：wanx / minimax）：保留 llm.wanx 兼容旧 yaml，但实际值迁移到 video_gen.wanx
    # 兼容桥接：先把 llm.wanx 复制到 video_gen.wanx（若 video_gen.wanx 未配置），再让 env 覆盖
    legacy_wanx = yaml_config.get("llm", {}).get("wanx") or {}
    vg_cfg = yaml_config.setdefault("video_gen", {})
    vg_wanx = vg_cfg.setdefault("wanx", {})
    for k in ("api_key", "model", "poll_interval_seconds", "task_max_age_hours"):
        if not vg_wanx.get(k) and legacy_wanx.get(k):
            vg_wanx[k] = legacy_wanx[k]
    # 兼容旧 env：WANX_API_KEY 写到 video_gen.wanx.api_key
    if os.getenv("WANX_API_KEY"):
        vg_wanx["api_key"] = os.getenv("WANX_API_KEY")

    # video_gen.provider / minimax 配置
    if os.getenv("VIDEO_GEN_PROVIDER"):
        vg_cfg["provider"] = os.getenv("VIDEO_GEN_PROVIDER")
    vg_minimax = vg_cfg.setdefault("minimax", {})
    if os.getenv("MINIMAX_API_KEY"):
        vg_minimax["api_key"] = os.getenv("MINIMAX_API_KEY")
    if os.getenv("MINIMAX_VIDEO_MODEL_CODE"):
        vg_minimax["model"] = os.getenv("MINIMAX_VIDEO_MODEL_CODE")
    if os.getenv("MINIMAX_BASE_URL"):
        vg_minimax["base_url"] = os.getenv("MINIMAX_BASE_URL")

    # 图像生成（dashscope）：模型/模式可 env 覆盖，便于冒烟切换不动 yaml
    ig_cfg = yaml_config.setdefault("image_gen", {})
    ig_dash = ig_cfg.setdefault("dashscope", {})
    if not ig_dash.get("api_key") and os.getenv("WANX_API_KEY"):
        ig_dash["api_key"] = os.getenv("WANX_API_KEY")
    if os.getenv("IMAGE_GEN_MODEL"):
        ig_dash["model"] = os.getenv("IMAGE_GEN_MODEL")
    if os.getenv("IMAGE_GEN_MODE"):
        ig_dash["mode"] = os.getenv("IMAGE_GEN_MODE")
    if os.getenv("IMAGE_GEN_ENABLE_THINKING"):
        ig_dash["enable_thinking"] = os.getenv("IMAGE_GEN_ENABLE_THINKING").lower() in ("true", "1", "yes")
    ig_vl = ig_cfg.setdefault("vl", {})
    if os.getenv("IMAGE_VL_MODEL"):
        ig_vl["model"] = os.getenv("IMAGE_VL_MODEL")

    if os.getenv("DEBUG", "").lower() in ("true", "1", "yes"):
        yaml_config.setdefault("app", {})["debug"] = True
    if os.getenv("SIMULATION_MODE") is not None:
        yaml_config.setdefault("app", {})["simulation_mode"] = os.getenv("SIMULATION_MODE", "").lower() in ("true", "1", "yes")
    if os.getenv("PUBLIC_BASE_URL"):
        yaml_config.setdefault("app", {})["public_base_url"] = os.getenv("PUBLIC_BASE_URL")

    notification_cfg = yaml_config.setdefault('notifications', {})
    push_cfg = notification_cfg.setdefault('web_push', {})
    if os.getenv('WEB_PUSH_ENABLED') is not None:
        push_cfg['enabled'] = os.environ['WEB_PUSH_ENABLED'].lower() in ('true', '1', 'yes')
    for name, field in (('WEB_PUSH_VAPID_PUBLIC_KEY', 'public_key'),
                        ('WEB_PUSH_VAPID_PRIVATE_KEY', 'private_key'),
                        ('WEB_PUSH_VAPID_KEY_ID', 'key_id'), ('WEB_PUSH_VAPID_SUBJECT', 'subject')):
        if os.getenv(name) is not None:
            push_cfg[field] = os.environ[name]
    if os.getenv('WEB_PUSH_VAPID_PREVIOUS_KEYS') is not None:
        push_cfg['previous_keys'] = json.loads(os.environ['WEB_PUSH_VAPID_PREVIOUS_KEYS'])

    stun_urls = os.getenv("SCREEN_STREAM_STUN_URLS")
    if stun_urls is not None:
        screen_cfg = yaml_config.get("screen_stream")
        if screen_cfg is None:
            screen_cfg = yaml_config["screen_stream"] = {}
        if isinstance(screen_cfg, dict):
            screen_cfg["stun_urls"] = [url.strip() for url in stun_urls.split(",") if url.strip()]

    releases_cfg = yaml_config.get("runtime_releases") or {}
    yaml_config["runtime_releases"] = releases_cfg
    for field in ("root", "acceptance_public_key", "production_public_key"):
        value = os.getenv("RUNTIME_RELEASES_" + field.upper())
        if value is not None:
            releases_cfg[field] = value

    runner_cfg = yaml_config.setdefault("agent_runner", {})
    if os.getenv("AGENT_RUNNER_WEB_ENABLED") is not None:
        runner_cfg["web_enabled"] = os.environ["AGENT_RUNNER_WEB_ENABLED"].lower() in ("true", "1", "yes")
    if "AGENT_RUNNER_PLUGIN_TRUST_ROOTS" in os.environ:
        runner_cfg["plugin_trust_roots"] = os.environ["AGENT_RUNNER_PLUGIN_TRUST_ROOTS"]
    elif not runner_cfg.get("plugin_trust_roots") and os.getenv("AGENT_RUNNER_NETWORK") == "aid-network2":
        runner_cfg["plugin_trust_roots"] = str(
            Path(__file__).resolve().parents[2] / "configs/runtime-plugin-trust/acceptance-roots.json"
        )
    if os.getenv("AGENT_RUNNER_API_URL") is not None:
        runner_cfg["api_url"] = os.environ["AGENT_RUNNER_API_URL"]
    if os.getenv("AGENT_RUNNER_WEB_SERVICE_ID") is not None:
        runner_cfg["web_service_id"] = os.environ["AGENT_RUNNER_WEB_SERVICE_ID"]
    if os.getenv("AGENT_RUNNER_ENABLED") is not None:
        runner_cfg["enabled"] = os.getenv("AGENT_RUNNER_ENABLED", "").lower() in ("true", "1", "yes")
    if os.getenv('AGENT_RUNNER_DURABLE_SLEEP_ENABLED') is not None:
        runner_cfg['durable_sleep_enabled'] = os.environ['AGENT_RUNNER_DURABLE_SLEEP_ENABLED'].lower() in ('true','1','yes')
    if 'AGENT_RUNNER_AUTO_LOCAL_RECOVERY_PROVIDERS' in os.environ:
        runner_cfg['auto_local_recovery_providers'] = [provider.strip() for provider in
            os.environ['AGENT_RUNNER_AUTO_LOCAL_RECOVERY_PROVIDERS'].split(',') if provider.strip()]
    if os.getenv('AGENT_RUNNER_SLOT_CONCURRENCY'):
        try:
            runner_cfg['slot_concurrency'] = int(os.environ['AGENT_RUNNER_SLOT_CONCURRENCY'])
        except ValueError:
            pass
    if os.getenv('AGENT_RUNNER_WATCHDOG_THRESHOLD'):
        try:
            runner_cfg['watchdog_threshold'] = int(os.environ['AGENT_RUNNER_WATCHDOG_THRESHOLD'])
        except ValueError:
            pass
    if os.getenv("AGENT_RUNNER_WEB_SERVICE_TOKEN"):
        runner_cfg["web_service_token"] = os.environ["AGENT_RUNNER_WEB_SERVICE_TOKEN"]
    if os.getenv("AGENT_RUNNER_SERVICE_ID"):
        peer = runner_cfg.setdefault("peers", {}).setdefault(os.environ["AGENT_RUNNER_SERVICE_ID"], {})
        peer["sources"] = [value.strip() for value in os.getenv("AGENT_RUNNER_SERVICE_SOURCES", "chat").split(",") if value.strip()]
    # Byte ceilings for persistence admission/serialization; AGENT_RUNNER_LIMITS_*
    # follows the same explicit-env override pattern as the KF node.
    limits_cfg = runner_cfg.setdefault("limits", {})
    for name in ("request_bytes", "checkpoint_bytes", "snapshot_bytes"):
        value = os.getenv("AGENT_RUNNER_LIMITS_" + name.upper())
        if value is not None:
            limits_cfg[name] = int(value)

    desktop_cfg = yaml_config.setdefault("desktop_agent", {})
    if os.getenv("DESKTOP_AGENT_ENABLED") is not None:
        desktop_cfg["enabled"] = os.getenv("DESKTOP_AGENT_ENABLED", "").lower() in ("true", "1", "yes")
    if os.getenv("DESKTOP_AGENT_AUTHORIZATION_SECRET") is not None:
        desktop_cfg["authorization_ticket_secret"] = os.getenv("DESKTOP_AGENT_AUTHORIZATION_SECRET")
    if os.getenv("DESKTOP_AGENT_ALLOWED_REMOTE_TOOLS") is not None:
        desktop_cfg["allowed_remote_tools"] = [item.strip() for item in os.getenv("DESKTOP_AGENT_ALLOWED_REMOTE_TOOLS", "").split(",") if item.strip()]

    # 文件上传大小限制（.env 中单位为 MB，代码内部转换为字节）
    if os.getenv("STORAGE_MAX_KNOWLEDGE_FILE_SIZE"):
        try:
            yaml_config.setdefault("storage", {})["max_knowledge_file_size"] = int(os.getenv("STORAGE_MAX_KNOWLEDGE_FILE_SIZE")) * 1024 * 1024
        except ValueError:
            pass
    if os.getenv("STORAGE_MAX_KNOWLEDGE_CHUNKS"):
        try:
            yaml_config.setdefault("storage", {})["max_knowledge_chunks"] = int(os.getenv("STORAGE_MAX_KNOWLEDGE_CHUNKS"))
        except ValueError:
            pass
    if os.getenv("STORAGE_MAX_GENERAL_FILE_SIZE"):
        try:
            yaml_config.setdefault("storage", {})["max_general_file_size"] = int(os.getenv("STORAGE_MAX_GENERAL_FILE_SIZE")) * 1024 * 1024
        except ValueError:
            pass
    # 知识库异步上传队列
    if os.getenv("KNOWLEDGE_INGEST_CONCURRENCY"):
        try:
            yaml_config.setdefault("knowledge_ingest", {})["concurrency"] = int(os.getenv("KNOWLEDGE_INGEST_CONCURRENCY"))
        except ValueError:
            pass
    if os.getenv("KNOWLEDGE_INGEST_STALE_MINUTES"):
        try:
            yaml_config.setdefault("knowledge_ingest", {})["stale_processing_minutes"] = int(os.getenv("KNOWLEDGE_INGEST_STALE_MINUTES"))
        except ValueError:
            pass

    # 搜索工具配置
    if os.getenv("TAVILY_API_KEY"):
        yaml_config.setdefault("tools", {}).setdefault("search", {})["tavily_api_key"] = os.getenv("TAVILY_API_KEY")
    if os.getenv("BAIDU_API_KEY"):
        yaml_config.setdefault("tools", {}).setdefault("search", {})["baidu_api_key"] = os.getenv("BAIDU_API_KEY")
    if os.getenv("SEARCH_PROVIDER"):
        yaml_config.setdefault("tools", {}).setdefault("search", {})["provider"] = os.getenv("SEARCH_PROVIDER")
    if os.getenv("ZHIPU_SEARCH_ENGINE"):
        yaml_config.setdefault("tools", {}).setdefault("search", {})["zhipu_search_engine"] = os.getenv("ZHIPU_SEARCH_ENGINE")

    # 公开文档读取配置；由 Pydantic 校验边界，无效值不静默放宽限制。
    if os.getenv("WEB_FETCH_PROVIDER"):
        yaml_config.setdefault("tools", {}).setdefault("fetch", {})["provider"] = os.getenv("WEB_FETCH_PROVIDER")
    if os.getenv("WEB_FETCH_REMOTE_PROVIDER"):
        yaml_config.setdefault("tools", {}).setdefault("fetch", {})["remote_provider"] = os.getenv("WEB_FETCH_REMOTE_PROVIDER")
    if os.getenv("WEB_FETCH_PDF_MAX_DOWNLOAD_MB"):
        yaml_config.setdefault("tools", {}).setdefault("fetch", {})["pdf_max_download_mb"] = os.getenv("WEB_FETCH_PDF_MAX_DOWNLOAD_MB")
    if os.getenv("WEB_FETCH_TOTAL_TIMEOUT_SECONDS"):
        yaml_config.setdefault("tools", {}).setdefault("fetch", {})["total_timeout_seconds"] = os.getenv("WEB_FETCH_TOTAL_TIMEOUT_SECONDS")

    # 语音转文字工具配置（阿里云 ASR）
    if os.getenv("ALIYUN_ASR_ACCESS_KEY_ID"):
        yaml_config.setdefault("tools", {}).setdefault("asr", {})["aliyun_access_key_id"] = os.getenv("ALIYUN_ASR_ACCESS_KEY_ID")
    if os.getenv("ALIYUN_ASR_ACCESS_KEY_SECRET"):
        yaml_config.setdefault("tools", {}).setdefault("asr", {})["aliyun_access_key_secret"] = os.getenv("ALIYUN_ASR_ACCESS_KEY_SECRET")
    if os.getenv("ALIYUN_ASR_APPKEY"):
        yaml_config.setdefault("tools", {}).setdefault("asr", {})["aliyun_appkey"] = os.getenv("ALIYUN_ASR_APPKEY")

    # 认证相关配置（从环境变量加载）
    if os.getenv("QBTOKEN"):
        yaml_config["qb_token"] = os.getenv("QBTOKEN")
    if os.getenv("QBTOKEN_HASH"):
        yaml_config["qb_token_hash"] = os.getenv("QBTOKEN_HASH")
    if os.getenv("MAX_CONCURRENT_TOKENS"):
        try:
            yaml_config["max_concurrent_tokens"] = int(os.getenv("MAX_CONCURRENT_TOKENS"))
        except ValueError:
            pass
    if os.getenv("PASSWORD_RULE"):
        yaml_config["password_rule"] = os.getenv("PASSWORD_RULE")
    if os.getenv("PASSWORD_MSG"):
        yaml_config["password_msg"] = os.getenv("PASSWORD_MSG")

    # Redis 配置：环境变量覆盖，并确保布尔值类型正确
    redis_cfg = yaml_config.setdefault("redis", {})
    if os.getenv("REDIS_ENABLED") is not None:
        redis_cfg["enabled"] = os.getenv("REDIS_ENABLED", "").lower() in ("true", "1", "yes")
    if os.getenv("REDIS_HOST") is not None:
        redis_cfg["host"] = os.getenv("REDIS_HOST")
    if os.getenv("REDIS_PORT") is not None:
        try:
            redis_cfg["port"] = int(os.getenv("REDIS_PORT"))
        except ValueError:
            pass
    if os.getenv("REDIS_PASSWORD") is not None:
        redis_cfg["password"] = os.getenv("REDIS_PASSWORD")
    if os.getenv("REDIS_DB") is not None:
        try:
            redis_cfg["db"] = int(os.getenv("REDIS_DB"))
        except ValueError:
            pass
    if os.getenv("REDIS_SSL") is not None:
        redis_cfg["ssl"] = os.getenv("REDIS_SSL", "").lower() in ("true", "1", "yes")
    if os.getenv("REDIS_KEY_PREFIX") is not None:
        redis_cfg["key_prefix"] = os.getenv("REDIS_KEY_PREFIX")
    if os.getenv("REDIS_INSPECTION_ENABLED") is not None:
        redis_cfg["inspection_enabled"] = os.getenv("REDIS_INSPECTION_ENABLED", "").lower() in ("true", "1", "yes")
    # 修复 config.yaml 中 ${...} 替换后遗留的字符串布尔值
    for bool_key in ("enabled", "ssl"):
        if bool_key in redis_cfg and isinstance(redis_cfg[bool_key], str):
            redis_cfg[bool_key] = redis_cfg[bool_key].lower() in ("true", "1", "yes")

    # 短信配置
    if os.getenv("SMS_CHANNEL"):
        yaml_config.setdefault("sms", {})["channel"] = os.getenv("SMS_CHANNEL")
    if os.getenv("SMS_USERNAME"):
        yaml_config.setdefault("sms", {})["username"] = os.getenv("SMS_USERNAME")
    if os.getenv("SMS_PASSWORD"):
        yaml_config.setdefault("sms", {})["password"] = os.getenv("SMS_PASSWORD")
    if os.getenv("SMS_SIGNATURE"):
        yaml_config.setdefault("sms", {})["signature"] = os.getenv("SMS_SIGNATURE")
    if os.getenv("SMS_TEMPLATE_YZM"):
        yaml_config.setdefault("sms", {})["template_yzm"] = os.getenv("SMS_TEMPLATE_YZM")
    if os.getenv("QBSMSCODE"):
        yaml_config.setdefault("sms", {})["qb_sms_code"] = os.getenv("QBSMSCODE")
    if os.getenv("SMS_ALIYUN_ACCESS_KEY_ID"):
        yaml_config.setdefault("sms", {})["aliyun_access_key_id"] = os.getenv("SMS_ALIYUN_ACCESS_KEY_ID")
    if os.getenv("SMS_ALIYUN_ACCESS_KEY_SECRET"):
        yaml_config.setdefault("sms", {})["aliyun_access_key_secret"] = os.getenv("SMS_ALIYUN_ACCESS_KEY_SECRET")
    if os.getenv("SMS_ALIYUN_SIGN_NAME"):
        yaml_config.setdefault("sms", {})["aliyun_sign_name"] = os.getenv("SMS_ALIYUN_SIGN_NAME")
    if os.getenv("SMS_ALIYUN_TEMPLATE_YZM"):
        yaml_config.setdefault("sms", {})["aliyun_template_yzm"] = os.getenv("SMS_ALIYUN_TEMPLATE_YZM")
    if os.getenv("SMS_TENCENT_SECRET_ID"):
        yaml_config.setdefault("sms", {})["tencent_secret_id"] = os.getenv("SMS_TENCENT_SECRET_ID")
    if os.getenv("SMS_TENCENT_SECRET_KEY"):
        yaml_config.setdefault("sms", {})["tencent_secret_key"] = os.getenv("SMS_TENCENT_SECRET_KEY")
    if os.getenv("SMS_TENCENT_SDK_APP_ID"):
        yaml_config.setdefault("sms", {})["tencent_sms_sdk_app_id"] = os.getenv("SMS_TENCENT_SDK_APP_ID")
    if os.getenv("SMS_TENCENT_SIGN_NAME"):
        yaml_config.setdefault("sms", {})["tencent_sign_name"] = os.getenv("SMS_TENCENT_SIGN_NAME")
    if os.getenv("SMS_TENCENT_TEMPLATE_YZM"):
        yaml_config.setdefault("sms", {})["tencent_template_yzm"] = os.getenv("SMS_TENCENT_TEMPLATE_YZM")
    if os.getenv("SMS_253_APP_ID"):
        yaml_config.setdefault("sms", {})["chuanglan_app_id"] = os.getenv("SMS_253_APP_ID")
    if os.getenv("SMS_253_APP_SECRET"):
        yaml_config.setdefault("sms", {})["chuanglan_app_secret"] = os.getenv("SMS_253_APP_SECRET")
    if os.getenv("SMS_253_TEMPLATE_YZM"):
        yaml_config.setdefault("sms", {})["chuanglan_template_yzm"] = os.getenv("SMS_253_TEMPLATE_YZM")

    # 积分计费配置：环境变量覆盖
    billing_cfg = yaml_config.setdefault("billing", {})
    if os.getenv("USAGE_FACTOR") is not None:
        try:
            billing_cfg["usage_factor"] = int(os.getenv("USAGE_FACTOR"))
        except ValueError:
            pass
    if os.getenv("VIDEO_GEN_USAGE_FACTOR") is not None:
        try:
            billing_cfg["video_gen_usage_factor"] = int(os.getenv("VIDEO_GEN_USAGE_FACTOR"))
        except ValueError:
            pass
    if os.getenv("EMBEDDING_USAGE_FACTOR") is not None:
        try:
            billing_cfg["embedding_usage_factor"] = int(os.getenv("EMBEDDING_USAGE_FACTOR"))
        except ValueError:
            pass
    if os.getenv("ASR_USAGE_FACTOR") is not None:
        try:
            billing_cfg["asr_usage_factor"] = int(os.getenv("ASR_USAGE_FACTOR"))
        except ValueError:
            pass
    if os.getenv("IMAGE_USAGE_FACTOR") is not None:
        try:
            billing_cfg["image_usage_factor"] = int(os.getenv("IMAGE_USAGE_FACTOR"))
        except ValueError:
            pass

    # 部署形态：私有云开关（.env PRIVATE_CLOUD，私有云部署脚本无需改 config.yaml）
    if os.getenv("PRIVATE_CLOUD") is not None:
        yaml_config.setdefault("deployment", {})["private_cloud"] = (
            os.getenv("PRIVATE_CLOUD", "").strip().lower() in ("true", "1", "yes", "on")
        )

    # 部署形态：租户前台隐藏菜单（.env TENANT_HIDDEN_MENUS，逗号分隔菜单键，
    # 如 api_config,wechat_mp,local_tools；键名见 DeploymentConfig.tenant_hidden_menus 文档）
    if os.getenv("TENANT_HIDDEN_MENUS") is not None:
        yaml_config.setdefault("deployment", {})["tenant_hidden_menus"] = [
            m.strip() for m in os.getenv("TENANT_HIDDEN_MENUS", "").split(",") if m.strip()
        ]

    s = Settings(**yaml_config)

    # 将 YAML 中未在 Settings.__fields__ 里定义的嵌套字典自动转换为属性可访问对象
    # 这样 config.yaml 新增的配置节（如 admin、scheduler 等）无需在 Settings 中声明，
    # 即可通过 settings.xxx.yyy 形式直接访问
    defined_fields = set(getattr(Settings, 'model_fields', {}).keys())
    for key, value in yaml_config.items():
        if key not in defined_fields and isinstance(value, dict):
            setattr(s, key, _AttrDict(value))

    return s


# 全局配置实例
settings = create_settings()


def get_embedding_api_key() -> str:
    """
    获取 Embedding API Key。

    优先级：
    1. 环境变量 EMBEDDING_API_KEY（专用 embedding key，用于 LLM 提供者不支持 embedding 的场景）
    2. settings.llm.qwen 的 api_keys（向后兼容，原有逻辑）
    3. 报错提示用户配置

    DeepSeek 等提供者不支持 Embedding API，此时需通过 EMBEDDING_API_KEY 单独指定
    embedding 服务的 API Key（如通义千问的 DashScope API Key）。

    Returns:
        Embedding API Key 字符串
    """
    # 优先级 1：专用 EMBEDDING_API_KEY 环境变量
    key = os.getenv("EMBEDDING_API_KEY", "").strip()
    if key:
        return key

    # 优先级 2：向后兼容，尝试从 qwen provider 获取
    qwen_keys = settings.llm.qwen.get_effective_keys()
    if qwen_keys:
        return qwen_keys[0]

    # 没有可用的 embedding key
    raise ValueError(
        "Embedding API Key 未配置。"
        "请设置环境变量 EMBEDDING_API_KEY（推荐，用于当 LLM 提供者不支持 Embedding 时），"
        "或确保 LLM_PROVIDER 对应的 QWEN API Key 已正确配置。"
        "例如 DeepSeek 不支持 Embedding API，需要单独配置通义千问的 API Key。"
    )
