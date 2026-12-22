"""
协会客户端对外 API（客户端 CLI 调用）。

设计文档：docs/tools/association-client-design.md §2.2
路由前缀：/api/client/v1
- POST /activate          激活码激活（无需鉴权；weixin-cli 仍在用，wecom-cli M10c 起改
                          用管理端签发的 static 长期 token 直连，见 /api/saas/client-bindings/static）
- GET  /credits           积分余额查询
- POST /llm/chat          LLM 代理（计费 ×10；可选 model 白名单路由，如 kimi-k3 视觉模型）
- POST /web-search        联网搜索代理（DeepSeek Search，每次固定 0.2 积分，provider 报错不扣费；
                          台账 stage 按 include_domains 记「联网搜索协会官网」/「官网内搜索领导页」）
- POST /ocr/parse         OCR 代理（不扣费，记录调用）
- POST /session-history   会话聊天记录解析（M10a：GLM-5.3-Flash 多模态并行分页，计费 成本×100 积分）
- POST /logs              日志上报
- POST /usage/report      通用用量上报（C 模式，客户端计费统一接入 P4）

鉴权统一走 _require_binding（Authorization Bearer token → client_bindings 行）：
激活产出的 binding（token_type='activated'，受 expires_at 约束）与管理端签发的
static 长期 token（token_type='static'，跳过过期检查）共用同一路由，端点无感知。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import math
import os
import re
import time
import unicodedata
from decimal import Decimal, ROUND_CEILING
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from loguru import logger
from pydantic import BaseModel, Field, model_validator

from src.api.client_auth import ClientBinding, get_client_token_from_header, verify_client_token
from src.config.settings import settings
from src.db.client_binding_db import (
    ClientActivationCodeDB,
    ClientBindingDB,
    ClientUsageLogDB,
)
from src.llm.gateway import LLMGateway, llm_gateway
from src.services.association_billing_stage import (
    WEB_SEARCH,
    WEB_SEARCH_IN_SITE,
    display_stage,
)
from src.services.boss_visual_service import BossVisualRequestBody, diagnose_visual
from src.services.web_search.domains import normalize_domains
from src.services.web_search.models import SearchRequest
from src.services.web_search.registry import create_provider

router = APIRouter(prefix="/api/client/v1", tags=["协会客户端"])


# 客户端可指定模型的白名单：model -> provider。
# 未传 model 的请求仍走全局默认 llm_gateway，行为与改动前完全一致。
# 2026-11-05 禁用 Kimi：项目已不使用 Kimi，243 key 失效持续报 401；
# model=kimi-k3 的请求 fail-fast 返回 MODEL_NOT_ALLOWED（原本 401 也全失败，无功能回归）。
# 如需恢复：补回条目 + 配置有效 MOONSHOT_API_KEYS + 改 .env 后 compose up -d 重建容器。
CLIENT_MODEL_PROVIDER_MAP: Dict[str, str] = {
    # "kimi-k3": "moonshot",
    "GLM-5.3-Flash": "zhipu",  # WeCom 标题坐标一次性视觉标定
}

# 七牛代理别名（物理请求名）与计费模型名（价目表/台账）归一：
# 客户端两种拼写都要能用；归一后白名单、价目查询、计费台账均落在
# GLM-5.3-Flash，物理请求由 gateway._build_provider 的 glm_request_model
# 统一映射为 z-ai/glm-5.3-flash。
_GLM_FLASH_CANONICAL = "GLM-5.3-Flash"
_GLM_FLASH_QINIU_ALIAS = "z-ai/glm-5.3-flash"


def _canonical_client_model(model: Optional[str]) -> Optional[str]:
    """客户端模型名归一：七牛代理别名拼写统一为计费模型名，其余原样返回。"""
    if model and model.strip().casefold() == _GLM_FLASH_QINIU_ALIAS:
        return _GLM_FLASH_CANONICAL
    return model

# 按 model 缓存专用网关实例（KeyPool 级并发控制需跨请求复用）
_model_gateways: Dict[str, LLMGateway] = {}


def _get_model_gateway(model: str) -> LLMGateway:
    """按白名单返回指定模型的专用网关实例（懒构建 + 缓存）。

    fail closed 双重校验：
    1. model 必须在 CLIENT_MODEL_PROVIDER_MAP 白名单内；
    2. model 必须在 token_cost_prices 有非零定价行——单价缺失时
       calculate_credit_cost 返回 0 等于免单，必须拒绝。
    """
    # 七牛代理别名先归一为计费模型名：白名单、价目查询、网关冻结名、计费台账全落原名
    model = _canonical_client_model(model) or model
    provider = CLIENT_MODEL_PROVIDER_MAP.get(model)
    if not provider:
        raise HTTPException(status_code=400, detail=f"MODEL_NOT_ALLOWED: 模型 {model} 不在客户端可用白名单")

    from src.db.models import TokenCostPriceDB

    price = TokenCostPriceDB.get_by_model_name(model)
    if not price or not (float(price.get("input_price_per_m") or 0) > 0 and float(price.get("output_price_per_m") or 0) > 0):
        raise HTTPException(status_code=400, detail=f"MODEL_NOT_PRICED: 模型 {model} 未配置计费单价，暂不可用")

    if model not in _model_gateways:
        # use_failover=False：prompt 与模型绑定（视觉定位），跨 provider 降级到文本模型
        # 既无法完成任务又会按错误模型计价
        _model_gateways[model] = LLMGateway(
            provider_name=provider, model_codes={provider: model}, use_failover=False,
        )
    return _model_gateways[model]


# ============== 请求/响应模型 ==============

class ActivateRequest(BaseModel):
    activation_code: str
    machine_id: str
    client_name: Optional[str] = None


class LlmChatRequest(BaseModel):
    messages: list[dict[str, Any]]
    temperature: float = 0
    max_tokens: int = 4000
    response_format: Optional[dict[str, Any]] = None
    purpose: str = "unknown"
    association: Optional[str] = None
    # 可选模型指定：仅放行 CLIENT_MODEL_PROVIDER_MAP 白名单（如 kimi-k3 视觉模型），
    # 未传时走全局默认 llm_gateway
    model: Optional[str] = None


class LogEntry(BaseModel):
    timestamp: Optional[str] = None
    level: str = "INFO"
    stage: Optional[str] = None
    association_name: Optional[str] = None
    message: str
    detail: Optional[dict[str, Any]] = None


# 会话聊天记录解析单图 base64 解码后大小上限（5MB）
SESSION_IMAGE_MAX_BYTES = 5 * 1024 * 1024
# 单请求图片数上下限（M10a 定稿 1..10 张）
SESSION_IMAGE_MIN_COUNT = 1
SESSION_IMAGE_MAX_COUNT = 10


class SessionHistoryRequest(BaseModel):
    """会话聊天记录解析请求（M10a）。

    images：聊天截图 base64（PNG），按时间序旧→新，1..10 张；
    构造时校验 base64 合法性与单图 ≤5MB（解码后），非法直接 422。
    """

    images: List[str] = Field(
        ..., min_length=SESSION_IMAGE_MIN_COUNT, max_length=SESSION_IMAGE_MAX_COUNT,
        description="聊天截图 base64 数组，按时间序旧→新",
    )
    client: Literal["wecom", "weixin"] = Field(..., description="上报客户端标识")
    session_title: Optional[str] = Field(
        None, max_length=200, description="会话标题（仅存台账 detail 供审计）",
    )

    @model_validator(mode="after")
    def _validate_images(self) -> "SessionHistoryRequest":
        cleaned: List[str] = []
        for i, img in enumerate(self.images):
            s = (img or "").strip()
            # 容错：客户端若误带 data URL 前缀（data:image/png;base64,xxx），剥离后按纯 base64 处理
            if s.startswith("data:") and "base64," in s:
                s = s.split("base64,", 1)[1]
            try:
                raw = base64.b64decode(s, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError(f"INVALID_BASE64: 第 {i} 张图片不是合法 base64")
            if not raw:
                raise ValueError(f"INVALID_BASE64: 第 {i} 张图片为空")
            if len(raw) > SESSION_IMAGE_MAX_BYTES:
                raise ValueError(
                    f"IMAGE_TOO_LARGE: 第 {i} 张图片超过 5MB 限制"
                )
            cleaned.append(s)
        self.images = cleaned
        return self


class LogBatchRequest(BaseModel):
    session_id: Optional[str] = None
    logs: list[LogEntry]


# ============== 鉴权依赖 ==============

def _require_binding(authorization: Optional[str] = Header(None)) -> ClientBinding:
    """FastAPI 依赖：从 Authorization 头校验客户端令牌。

    行为不区分 token 来源：激活产出的 binding 与管理端签发的 static 长期 token
    （M10c）均按 access_token 查 client_bindings（过期过滤见 client_auth.verify_client_token）。
    """
    token = get_client_token_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="UNAUTHORIZED")
    binding = verify_client_token(token)
    if not binding:
        raise HTTPException(status_code=401, detail="UNAUTHORIZED")
    return binding


def _check_credit(binding: ClientBinding) -> None:
    """余额阻断：≤0 时拒绝。"""
    balance = float(binding.tenant.get("credit_balance") or 0)
    if balance <= 0:
        # header 值必须 latin-1 可编码（中文曾致响应渲染 UnicodeEncodeError，客户端实收 500）
        raise HTTPException(status_code=402, detail="NO_CREDIT", headers={"X-Reason": "insufficient_credit"})


# ============== 激活 ==============

@router.post("/activate")
async def activate(req: ActivateRequest):
    """激活码激活，生成客户端绑定凭证。"""
    code = req.activation_code.strip().upper()
    record = ClientActivationCodeDB.get_by_code(code)
    if not record:
        raise HTTPException(status_code=404, detail="ACTIVATION_CODE_NOT_FOUND")

    if record["status"] == "disabled":
        raise HTTPException(status_code=410, detail="ACTIVATION_CODE_DISABLED")

    # 校验 hash（防 DB 数据被篡改）
    if not ClientActivationCodeDB.verify_code(code, record["code_hash"]):
        logger.warning(f"激活码 hash 校验失败 code={code}")
        raise HTTPException(status_code=404, detail="ACTIVATION_CODE_NOT_FOUND")

    # 校验过期
    expires_at = record.get("expires_at")
    if expires_at and datetime.now() >= expires_at:
        raise HTTPException(status_code=410, detail="ACTIVATION_CODE_EXPIRED")

    # 校验用量
    if record["used_count"] >= record["max_uses"]:
        raise HTTPException(status_code=410, detail="ACTIVATION_CODE_USED")

    # 创建绑定
    binding = ClientBindingDB.create(
        tenant_id=record["tenant_id"],
        activation_code_id=record["id"],
        client_name=req.client_name or record.get("client_name"),
        machine_id=req.machine_id,
    )
    # 标记激活码已使用
    ClientActivationCodeDB.mark_used(record["id"], req.machine_id)

    # 查租户余额和名称
    from src.saas.db.tenant_db import TenantDB

    tenant = TenantDB.get_by_id(record["tenant_id"])
    credit_balance = float(tenant.get("credit_balance", 0)) if tenant else 0.0
    tenant_name = tenant.get("company_name") if tenant else None

    logger.info(
        f"客户端激活成功 code={code} binding={binding['binding_id']} tenant={record['tenant_id']}"
    )

    return {
        "binding_id": binding["binding_id"],
        "access_token": binding["access_token"],
        "tenant_id": record["tenant_id"],
        "tenant_name": tenant_name,
        "credit_balance": credit_balance,
        "expires_at": binding.get("expires_at"),
    }


# ============== 积分查询 ==============

@router.get("/credits")
async def get_credits(binding: ClientBinding = Depends(_require_binding)):
    """查询租户积分余额 + 客户端消耗汇总。"""
    balance = float(binding.tenant.get("credit_balance") or 0)
    summary = ClientUsageLogDB.get_tenant_summary(binding.tenant_id)
    return {
        "balance": balance,
        "today_consumed": summary["today"],
        "week_consumed": summary["week"],
        "total_consumed": summary["total"],
    }


@router.get("/credits/detail")
async def get_credits_detail(
    binding: ClientBinding = Depends(_require_binding),
    limit: int = 100,
):
    """查询消耗明细列表（时间 / 消耗积分 / 任务摘要）。"""
    from src.db.database import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT created_at, credit_cost, raw_credit_cost, association_name,
                      stage, status, model, total_tokens, session_id
               FROM client_usage_logs
               WHERE tenant_id = %s AND credit_cost > 0
               ORDER BY created_at DESC
               LIMIT %s""",
            (binding.tenant_id, min(limit, 500)),
        )
        rows = cursor.fetchall()

    return {
        "items": [
            {
                "time": r["created_at"].isoformat() if r.get("created_at") else "",
                "credit_cost": float(r.get("credit_cost") or 0),
                "raw_credit_cost": float(r.get("raw_credit_cost") or 0),
                "association": r.get("association_name") or "",
                "stage": display_stage(r.get("stage") or ""),
                "status": r.get("status") or "",
                "model": r.get("model") or "",
                "tokens": int(r.get("total_tokens") or 0),
            }
            for r in rows
        ],
    }


# ============== LLM 代理（计费 ×10） ==============

@router.post("/boss/visual-diagnose")
async def boss_visual_diagnose(
    req: BossVisualRequestBody,
    binding: ClientBinding = Depends(_require_binding),
):
    """Single diagnostic; new reservations ×20, historical billing rates frozen."""
    from fastapi.responses import JSONResponse

    result = await diagnose_visual(req, binding)
    if result["state"] in {"reserved", "dispatched"}:
        return JSONResponse(result, status_code=202, headers={"Retry-After": "2"})
    return result

@router.post("/llm/chat")
async def llm_chat(
    req: LlmChatRequest,
    binding: ClientBinding = Depends(_require_binding),
):
    """LLM 代理：调用 llm_gateway 并计费（×10 系数扣减租户余额）。

    req.model 传入时走白名单专用网关（如 kimi-k3 → moonshot），未传走全局默认网关。
    """
    _check_credit(binding)

    # 客户端模型名归一（z-ai/glm-5.3-flash 别名拼写 → 计费模型名），白名单网关与
    # 思考参数判断都用归一后的名字
    canonical_model = _canonical_client_model(req.model) if req.model else None
    gateway = _get_model_gateway(canonical_model) if canonical_model else llm_gateway

    try:
        # CLI 侧不透传思考参数：GLM-5.3-Flash 强制思考，标题定位使用 max；其他模型沿用关闭思考。
        # 注意：req.model 命中白名单时 gateway 是模型专用网关（如 kimi-k3→moonshot），
        # 否则为全局默认网关。
        response = await gateway.chat(
            messages=req.messages,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
            response_format=req.response_format,
            **({"reasoning_effort": "max"} if canonical_model == "GLM-5.3-Flash" else {"enable_thinking": False}),
        )
    except Exception as e:
        logger.opt(exception=True).error(f"客户端LLM代理调用失败 binding={binding.binding_id}: {e}")
        raise HTTPException(status_code=502, detail=f"LLM_PROVIDER_ERROR: {type(e).__name__}")

    usage = response.get("usage") or {}
    # failover 切到备用 provider 时，计费必须按实际响应的模型计价：qwen 的
    # parse_response 带 "model" 字段，优先取；deepseek 不带则回退主 provider 名
    # （计费金额按 model 查价目表，记错模型 = 记错单价）
    model = response.get("model") or gateway.get_model_name()
    provider = response.get("provider") or gateway.get_provider_name()

    # 计费 ×10 同事务扣减
    billing = ClientUsageLogDB.record_llm_usage(
        tenant_id=binding.tenant_id,
        binding_id=binding.binding_id,
        model=model,
        provider=provider,
        usage=usage,
        association_name=req.association,
        stage=req.purpose or "llm",
    )

    return {
        "content": response.get("content", ""),
        "model": model,
        "provider": provider,
        "usage": {
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "cached_tokens": usage.get("cached_tokens", usage.get("cached_input_tokens", 0)),
            "total_tokens": usage.get("total_tokens", 0),
        },
        "billing": {
            "raw_credit_cost": billing["raw_credit_cost"],
            "credit_cost": billing["credit_cost"],
            "balance_after": billing["balance_after"],
        },
    }


# ============== 联网搜索代理（DeepSeek Search，固定积分，设计 §2.2.5） ==============

class WebSearchRequest(BaseModel):
    """联网搜索请求。query 纯度与域名合法性在路由内校验（400）；
    pydantic 层校验（max_results 范围、域名个数、search_depth 字面量）保持 FastAPI 默认 422。"""

    query: str
    association: Optional[str] = None
    max_results: int = Field(default=8, ge=1, le=10)
    include_domains: Optional[List[str]] = Field(default=None, max_length=3)
    search_depth: Literal["basic", "advanced"] = "basic"


@router.post("/web-search")
async def web_search(
    req: WebSearchRequest,
    binding: ClientBinding = Depends(_require_binding),
):
    """联网搜索代理：服务端 web_search provider（默认 DeepSeek 独立 Search API，不调用模型）。

    - 计费：每次调用固定扣 settings.client.web_search_credit_cost 积分
      （credit_cost_override 路径，raw/credit 同值，不走 calculate_credit_cost、
      不吃客户端 ×10 系数）；搜索成功（含零结果）固定扣费，provider 报错不扣费；
      台账 stage 按是否带 include_domains（限定官网域名）记两个名称：
      「联网搜索协会官网」/「官网内搜索领导页」（src/services/association_billing_stage）；
    - 只调用一次 provider，不重试、不自动换源。
    """
    query = req.query.strip()
    if not query or len(query) > 100:
        raise HTTPException(status_code=400, detail="SEARCH_REQUEST_INVALID")
    try:
        include_domains = normalize_domains(req.include_domains)
    except (ValueError, UnicodeError):
        raise HTTPException(status_code=400, detail="SEARCH_REQUEST_INVALID")

    _check_credit(binding)

    provider = create_provider(settings.client.web_search_provider, settings)
    if provider is None:
        raise HTTPException(
            status_code=502,
            detail=f"SEARCH_PROVIDER_ERROR: 未知的搜索 provider {settings.client.web_search_provider}",
        )

    response = await provider.search(SearchRequest(
        keyword=query,
        max_results=req.max_results,
        include_answer=False,
        search_depth=req.search_depth,
        topic="general",
        time_range=None,
        include_domains=include_domains or None,
        exclude_domains=None,
    ))
    if not response.get("success"):
        # 只记 provider 的脱敏码（如 timeout），不记原始响应/请求头
        logger.warning(f"客户端联网搜索失败 binding={binding.binding_id} code={response.get('debug')}")
        raise HTTPException(
            status_code=502, detail=f"SEARCH_PROVIDER_ERROR: {response.get('error')}"
        )

    # 透传 title/url/content/score/source（source 为 provider 的 site_name，
    # 客户端据此判断哪条才是协会自己的官网；缺省空串），其余键丢弃
    results = [
        {
            "title": r.get("title"),
            "url": r.get("url"),
            "content": r.get("content"),
            "score": r.get("score"),
            "source": r.get("source") or "",
        }
        for r in (response.get("results") or [])
    ]

    # 固定积分显式落账（raw/credit 同值），同事务扣减租户余额；零结果同样扣费；
    # 落库异常不吞，与 /llm/chat 一致
    billing = ClientUsageLogDB.record_llm_usage(
        tenant_id=binding.tenant_id,
        binding_id=binding.binding_id,
        model="web_search",
        provider=response.get("provider") or settings.client.web_search_provider,
        usage={},
        association_name=req.association,
        stage=WEB_SEARCH_IN_SITE if include_domains else WEB_SEARCH,
        credit_cost_override=settings.client.web_search_credit_cost,
        detail={
            "query": query,
            "result_count": len(results),
            "include_domains": include_domains or None,
            "search_depth": req.search_depth,
        },
    )

    return {
        "query": query,
        "provider": response.get("provider") or settings.client.web_search_provider,
        "results": results,
        "count": len(results),
        "billing": {
            "raw_credit_cost": billing["raw_credit_cost"],
            "credit_cost": billing["credit_cost"],
            "balance_after": billing["balance_after"],
        },
    }


# ============== OCR 代理 ==============

@router.post("/ocr/parse")
async def ocr_parse(
    image: UploadFile = File(...),
    binding: ClientBinding = Depends(_require_binding),
):
    """OCR 代理：调用 PaddleOCR，不扣费但记录调用次数。"""
    content = await image.read()
    max_size = 10 * 1024 * 1024  # 10MB
    if len(content) > max_size:
        raise HTTPException(status_code=413, detail="IMAGE_TOO_LARGE")

    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
            f.write(content)
            tmp_path = f.name

        from src.tools.ocr.ocr_tool import paddleocr_doc_parsing

        result = paddleocr_doc_parsing(file_path=tmp_path, file_type=1)
        text = result.get("text", "") if isinstance(result, dict) else str(result)

        ClientUsageLogDB.record_non_llm_usage(
            tenant_id=binding.tenant_id,
            binding_id=binding.binding_id,
            stage="ocr",
            status="success",
        )

        return {"text": text, "image_count": 1}
    except Exception as e:
        logger.opt(exception=True).error(f"客户端OCR代理失败 binding={binding.binding_id}: {e}")
        ClientUsageLogDB.record_non_llm_usage(
            tenant_id=binding.tenant_id,
            binding_id=binding.binding_id,
            stage="ocr",
            status="failed",
            detail={"error": type(e).__name__},
        )
        raise HTTPException(status_code=502, detail=f"OCR_FAILED: {type(e).__name__}")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except Exception:
                pass


# ============== 会话聊天记录解析（M10a，计费 = 成本×100 积分） ==============

# 单页解析提示词（单页语义：每页独立请求，无跨页去重要求——去重由服务端合并完成）。
# 措辞与 2026-09-28 GLM-5.3-Flash 实验验证版本对齐：
# - time 沿袭：消息带最近一条时间分割线原文，首条分割线之前的消息省略 time；
# - side：左=peer 右=self；时间分割线条目 side/kind 均为 timeline；
# - 图片消息「[图片] +图内可见文字摘要」、文件消息「[文件] 文件名」；
# - 多行消息完整逐字转录（换行 \n），不得概括改写。
_SESSION_HISTORY_PAGE_PROMPT = (
    "你是聊天记录截图转写器。请把这张聊天会话界面截图完整转写为结构化聊天记录，"
    "只输出一个 JSON 数组，数组元素按从上到下的可见顺序，每条对应一条消息气泡或时间分割线，"
    '格式示例：[{"time": "14:02", "side": "peer", "kind": "text", "text": "消息内容"}]。规则：\n'
    '1. side：对方（左侧）消息为 "peer"，自己（右侧）消息为 "self"，时间分割线为 "timeline"。\n'
    "2. time：填该条消息上方最近一条时间分割线的原文（如 \"昨天 14:02\"）；"
    "第一条分割线之前的消息省略 time 字段；时间分割线条目本身省略 time，text 填分割线文字。\n"
    '3. kind：普通文本消息 "text"；图片消息 "image"，text 为 "[图片] 图内可见文字摘要"；'
    '文件消息 "file"，text 为 "[文件] 文件名"；时间分割线 "timeline"。\n'
    "4. 多行消息必须完整逐字转录，换行用 \\n 表示，不得合并行、不得省略、不得概括改写。\n"
    "5. 仅依据图中可见内容，严禁编造；只输出 JSON 数组本身，不要 markdown 代码块、不要任何解释文字。\n"
)

_SESSION_VALID_SIDES = {"self", "peer", "timeline"}
_SESSION_VALID_KINDS = {"text", "image", "file", "timeline"}


def _normalize_session_message_key(msg: dict[str, Any]) -> tuple:
    """重叠比对键：(side, kind, 归一化 text)。归一化 = NFKC 全角转半角 + 去全部空白 + 小写。"""
    text = unicodedata.normalize("NFKC", str(msg.get("text") or ""))
    return (
        str(msg.get("side") or "").lower(),
        str(msg.get("kind") or "").lower(),
        re.sub(r"\s+", "", text).lower(),
    )


def _extract_json_array(content: str) -> list:
    """从模型输出提取最外层 JSON 数组（容错 ```json 围栏与前后杂文字）。"""
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        raise ValueError("输出中未找到 JSON 数组")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, list):
        raise ValueError("输出不是 JSON 数组")
    return data


def _sanitize_page_messages(items: list) -> list[dict[str, Any]]:
    """单页消息数组清洗：单条字段非法（side/kind 越界、text 非 str）跳过该条，不影响其余。"""
    msgs: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        side = str(item.get("side") or "").strip().lower()
        kind = str(item.get("kind") or "").strip().lower()
        text = item.get("text")
        if side not in _SESSION_VALID_SIDES or kind not in _SESSION_VALID_KINDS:
            continue
        if not isinstance(text, str):
            continue
        if side == "timeline":
            kind = "timeline"
        msg: dict[str, Any] = {}
        if side != "timeline":
            t = item.get("time")
            if isinstance(t, str) and t.strip():
                msg["time"] = t.strip()
        msg.update(side=side, kind=kind, text=text)
        msgs.append(msg)
    return msgs


def _merge_session_pages(pages_messages: list[list[dict[str, Any]]]) -> tuple[list[dict[str, Any]], bool]:
    """按页序（旧→新）拼接 + 相邻页重叠去重，返回 (合并结果, 是否存在页间 gap)。

    后一页（更新）的开头与前文尾部的连续公共序列（按 side+kind+归一化 text 键比对）
    取最大重叠后拼接；无重叠则保留全部并标记 page_gap——相邻截图物理上必有重叠，
    无重叠说明翻页过快漏了内容，warning 提示客户端重截。
    """
    if not pages_messages:
        return [], False
    merged = list(pages_messages[0])
    page_gap = False
    for page in pages_messages[1:]:
        overlap = 0
        for k in range(min(len(merged), len(page)), 0, -1):
            if all(
                _normalize_session_message_key(merged[len(merged) - k + j])
                == _normalize_session_message_key(page[j])
                for j in range(k)
            ):
                overlap = k
                break
        if overlap == 0:
            page_gap = True
        merged.extend(page[overlap:])
    return merged, page_gap


def _session_history_credit_cost(prompt_tokens: int, completion_tokens: int) -> float:
    """会话历史解析计费：积分 = ceil(token 成本(元) × credit_multiplier × 100) / 100。

    成本(元) = prompt×输入单价/1e6 + completion×输出单价/1e6（单价取
    settings.session_history 配置常量，来源与核对日期见配置注释；缓存命中
    token 智谱侧未提供该模型独立价目，统一按输入单价计）。最低计费保护：
    不足 min_credit_charge 按该值收。

    Decimal 十进制计价防浮点多收：math.ceil(2.2×100×100)/100 会因二进制表示
    得 220.01（同 usage/report 的 0.1×3 教训），价目常量是任意小数矩阵。
    """
    cfg = settings.session_history
    cost_yuan = (
        Decimal(str(int(prompt_tokens))) * Decimal(str(cfg.input_price_per_m))
        + Decimal(str(int(completion_tokens))) * Decimal(str(cfg.output_price_per_m))
    ) / Decimal(1_000_000)
    credits = float(
        (cost_yuan * Decimal(str(cfg.credit_multiplier))).quantize(
            Decimal("0.01"), rounding=ROUND_CEILING
        )
    )
    return max(credits, float(cfg.min_credit_charge))


def _split_model_spec(spec: str) -> tuple[str, str]:
    """拆 provider/model 配置（如 zhipu/GLM-5.3-Flash），格式非法时 fail loud。"""
    provider, sep, model = (spec or "").partition("/")
    if not sep or not provider.strip() or not model.strip():
        raise ValueError(f"模型标识 {spec!r} 格式非法：须为 provider/model（如 zhipu/GLM-5.3-Flash）")
    return provider.strip(), model.strip()


async def _parse_history_page(index: int, image_b64: str) -> dict[str, Any]:
    """单页 GLM-5.3-Flash 多模态解析（并行单元）。失败/超时/解析失败返回 ok=False，不抛异常。"""
    cfg = settings.session_history
    provider_name, model = _split_model_spec(cfg.model)
    started = time.perf_counter()
    try:
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": _SESSION_HISTORY_PAGE_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
            ],
        }]
        response = await asyncio.wait_for(
            llm_gateway.chat_direct(provider_name, model, messages=messages, temperature=0.1),
            timeout=float(cfg.page_timeout_seconds),
        )
    except Exception as e:  # noqa: BLE001 单页失败隔离：部分成功优于全败（网关层已记完整堆栈）
        logger.warning(f"会话历史解析单页调用失败 page={index} error={type(e).__name__}")
        return {"index": index, "ok": False, "messages": [], "usage": {},
                "latency_ms": int((time.perf_counter() - started) * 1000)}
    usage = (response or {}).get("usage") or {}
    try:
        msgs = _sanitize_page_messages(_extract_json_array((response or {}).get("content") or ""))
    except Exception as e:  # noqa: BLE001 整页输出不可解析按失败页处理
        logger.warning(f"会话历史解析单页输出解析失败 page={index} error={type(e).__name__}")
        return {"index": index, "ok": False, "messages": [], "usage": {},
                "latency_ms": int((time.perf_counter() - started) * 1000)}
    return {"index": index, "ok": True, "messages": msgs, "usage": usage,
            "latency_ms": int((time.perf_counter() - started) * 1000)}


def _record_history_failure(binding: ClientBinding, req: SessionHistoryRequest, failed_pages: list[int], status: str) -> None:
    """失败/部分失败落 0 积分台账行（错误仪表可见）；落账异常不阻断业务响应。"""
    try:
        ClientUsageLogDB.record_non_llm_usage(
            tenant_id=binding.tenant_id,
            binding_id=binding.binding_id,
            stage="session_history",
            status=status,
            detail={"client": req.client, "failed_pages": failed_pages},
        )
    except Exception as e:  # noqa: BLE001 观测性落账失败不影响主流程
        logger.warning(f"会话历史解析失败行落账异常 tenant={binding.tenant_id} error={type(e).__name__}")


@router.post("/session-history")
async def parse_session_history(
    req: SessionHistoryRequest,
    binding: ClientBinding = Depends(_require_binding),
):
    """会话聊天记录解析：客户端上传多张聊天截图（时间序旧→新）→ 结构化消息列表。

    - 并行分页：每页一个 GLM-5.3-Flash 请求（asyncio.gather，单页超时
      settings.session_history.page_timeout_seconds）。该模型强制思考不可关，
      串行 2 图实测 ~35s，并行分页 + 服务端合并是唯一有效提速路径（2 页 → ~20s）；
    - 合并去重：按页序拼接 + 相邻页最大重叠去重（side+kind+归一化 text 键），
      无重叠保留全部并在响应加 warning="page_gap"；
    - 部分成功优于全败：失败页跳过并在响应加 failed_pages（0 基页序）；
      全部失败 → 502 MODEL_UNAVAILABLE；
    - 计费：token 成本(元) ×100 积分（settings.session_history 价目常量），
      最低 1 积分；沿用 _check_credit 预检 + record_llm_usage 同事务扣减（command=stage
      'session_history'，C 模式 usage/report 价目表已登记同名命令 0 价防双扣）。
    - 安全：消息明文与图片不入服务端日志（结构化日志只记 client/pages/tokens/
      credits/latency）；session_title 仅入台账 detail。
    """
    _check_credit(binding)
    started = time.perf_counter()

    results = await asyncio.gather(
        *[_parse_history_page(i, img) for i, img in enumerate(req.images)]
    )
    ok_results = [r for r in results if r["ok"]]
    failed_pages = [r["index"] for r in results if not r["ok"]]

    if not ok_results:
        _record_history_failure(binding, req, failed_pages, status="failed")
        raise HTTPException(status_code=502, detail="MODEL_UNAVAILABLE: 全部页面解析失败")

    messages, page_gap = _merge_session_pages([r["messages"] for r in ok_results])

    prompt_tokens = sum(int((r["usage"] or {}).get("prompt_tokens") or 0) for r in ok_results)
    completion_tokens = sum(int((r["usage"] or {}).get("completion_tokens") or 0) for r in ok_results)
    cached_tokens = sum(int((r["usage"] or {}).get("cached_tokens") or 0) for r in ok_results)
    total_ms = int((time.perf_counter() - started) * 1000)

    credits = _session_history_credit_cost(prompt_tokens, completion_tokens)
    provider_name, model = _split_model_spec(settings.session_history.model)
    billing = ClientUsageLogDB.record_llm_usage(
        tenant_id=binding.tenant_id,
        binding_id=binding.binding_id,
        model=model,
        provider=provider_name,
        usage={
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cached_tokens": cached_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
        stage="session_history",
        credit_cost_override=credits,
        detail={
            "client": req.client,
            "session_title": req.session_title,
            "pages_total": len(req.images),
            "pages_ok": len(ok_results),
            "failed_pages": failed_pages,
            "page_gap": page_gap,
            "latency_ms_total": total_ms,
        },
    )

    if failed_pages:
        _record_history_failure(binding, req, failed_pages, status="partial")

    resp: dict[str, Any] = {
        "messages": messages,
        "pages": len(ok_results),
        "latency_ms": {"total": total_ms, "per_page": [r["latency_ms"] for r in results]},
        "model_usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        "billing": {"credits_charged": billing["credit_cost"]},
    }
    if failed_pages:
        resp["failed_pages"] = failed_pages
    if page_gap:
        resp["warning"] = "page_gap"

    # 结构化日志：不含消息明文/图片内容（安全要求）
    logger.info(
        f"会话历史解析 client={req.client} tenant={binding.tenant_id} "
        f"binding={binding.binding_id} pages={len(ok_results)}/{len(req.images)} "
        f"messages={len(messages)} tokens=p:{prompt_tokens}/c:{completion_tokens} "
        f"credits={billing['credit_cost']} latency={total_ms}ms "
        f"failed_pages={failed_pages} page_gap={page_gap}"
    )
    return resp


# ============== 日志上报 ==============

@router.post("/logs")
async def upload_logs(
    req: LogBatchRequest,
    binding: ClientBinding = Depends(_require_binding),
):
    """批量上报客户端运行日志（记录到 client_usage_logs 的 detail 字段）。"""
    accepted = 0
    for entry in req.logs:
        # 遥测是批量 flush 的，created_at 用事件自带时间戳（真机对账教训：
        # 用 flush 时刻会让整批行同一秒，时间线失真）；解析失败回退 DB 当前时间
        event_time = None
        if entry.timestamp:
            try:
                event_time = datetime.fromisoformat(entry.timestamp)
            except (TypeError, ValueError):
                event_time = None
        ClientUsageLogDB.record_non_llm_usage(
            tenant_id=binding.tenant_id,
            binding_id=binding.binding_id,
            stage=entry.stage or "log",
            session_id=req.session_id,
            association_name=entry.association_name,
            status=entry.level.lower() if entry.level in ("ERROR", "WARNING") else "success",
            detail={"message": entry.message, "level": entry.level, **(entry.detail or {})},
            created_at=event_time,
        )
        accepted += 1
    return {"accepted": accepted}


# ============== 通用用量上报（C 模式，客户端计费统一接入 P4，设计 §4.4） ==============


class UsageReportItem(BaseModel):
    """单条用量上报：客户端只报事实（命令/参数摘要/次数），金额由服务端价目表计算。"""

    client_ref_id: str = Field(
        ..., min_length=8, max_length=100,
        description="客户端幂等键（UUID 等），租户内唯一；重复上报返回首次结果不重复扣费",
    )
    command: str = Field(..., min_length=1, max_length=100, description="命令名，如 weixin_add_friend")
    kind: Literal["action", "llm", "custom"] = Field("action", description="动作类别")
    quantity: int = Field(1, ge=1, le=1000, description="次数（单价 × quantity 计费）")
    arguments_summary: Optional[dict[str, Any]] = Field(
        None, description="参数摘要（事实存档，进台账 detail.arguments；≤1000 字符截断）",
    )
    session_id: Optional[str] = Field(None, max_length=100, description="客户端本地会话标识（可选）")
    occurred_at: Optional[str] = Field(
        None, max_length=40,
        description="事件真实发生时间 ISO 字符串（仅存档进 detail；计费时间轴以服务端接收时间为准）",
    )
    detail: Optional[dict[str, Any]] = Field(
        None,
        description="其它补充存档字段（进台账 detail，整体 >1500 字符丢弃；"
                    "command/quantity 等计费事实键以服务端为准，传了也不会生效）",
    )


class UsageReportRequest(BaseModel):
    reports: list[UsageReportItem] = Field(..., min_length=1, max_length=100)

    @model_validator(mode="before")
    @classmethod
    def _wrap_single(cls, data: Any) -> Any:
        """兼容单条上报：直接传单个报告对象等价于 reports:[对象]。"""
        if isinstance(data, dict) and "reports" not in data:
            return {"reports": [data]}
        return data


def _report_unit_price(command: str, client_name: Optional[str]) -> float:
    """价目匹配优先级：client_name:command（同命令按客户端差异化定价）> command > default。"""
    cfg = settings.client_usage_report
    prices = cfg.command_credit_prices
    unit = None
    if client_name:
        unit = prices.get(f"{client_name}:{command}")
    if unit is None:
        unit = prices.get(command, cfg.default_credit_price)
    try:
        return max(0.0, float(unit))
    except (TypeError, ValueError):
        return 0.0


@router.post("/usage/report")
async def report_usage(req: UsageReportRequest, binding: ClientBinding = Depends(_require_binding)):
    """C 模式标准用量上报：本地自主执行的客户端按事实上报，服务端按价目表计费。

    - payload 不含金额字段：金额 = 单价（服务端价目表）× quantity，客户端永远不上报金额
    - client_ref_id 租户内幂等（唯一索引兜底）：重复上报返回首次结果，不重复扣费
    - 批量 ≤100 条逐条处理，单条失败不影响其余（部分成功语义，逐条返回结果）
    - 不做余额阻断：动作已在客户端本地发生，拒绝上报无法撤回，照常落账（余额可为负，
      由充值/提醒机制兜底）
    """
    cfg = settings.client_usage_report
    if not cfg.enabled:
        raise HTTPException(status_code=404, detail="USAGE_REPORT_DISABLED")

    client_name = binding.client_name or "unknown-client"
    results: list[dict[str, Any]] = []
    accepted = 0
    for item in req.reports:
        unit = _report_unit_price(item.command, client_name)
        # Decimal 十进制计价防浮点错收：math.ceil(0.1*3*100)/100 会因二进制表示
        # 多收一分（0.31），价目表是首个管理员可配任意小数单价 × quantity 的矩阵
        cost = float(
            (Decimal(str(unit)) * item.quantity).quantize(
                Decimal("0.01"), rounding=ROUND_CEILING)
        )
        try:
            r = ClientUsageLogDB.record_client_report(
                tenant_id=binding.tenant_id,
                binding_id=binding.binding_id,
                client_name=client_name,
                command=item.command,
                kind=item.kind,
                quantity=item.quantity,
                credit_cost=cost,
                client_ref_id=item.client_ref_id,
                session_id=item.session_id,
                arguments=item.arguments_summary,
                occurred_at=item.occurred_at,
                extra_detail=item.detail,
            )
            results.append({
                "client_ref_id": item.client_ref_id,
                "success": True,
                "duplicate": r["duplicate"],
                "credit_cost": r["credit_cost"],
                "balance_after": r["balance_after"],
            })
            accepted += 1
        except Exception as e:  # noqa: BLE001 单条失败隔离，不拖垮批次其余条目
            logger.opt(exception=True).error(
                f"后端日志：客户端上报计费落账失败 client={client_name} "
                f"command={item.command} ref={item.client_ref_id}: {e}"
            )
            results.append({
                "client_ref_id": item.client_ref_id,
                "success": False,
                "error": "RECORD_FAILED",
            })
    return {
        "success": accepted == len(results),
        "accepted": accepted,
        "failed": len(results) - accepted,
        "results": results,
    }
