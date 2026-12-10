"""企业微信客服适配器

企业微信客服（微信客服）适配器

通过微信客服 API 实现 AI Agent 与外部微信用户的对话。

核心流程：
1. 企业微信回调 → WeComKfCallback → 创建 adapter
2. adapter 通过 sync_msg 拉取消息 → 转为 UnifiedMessage
3. Agent 处理 → 生成回复 → 通过 send_msg API 推送
4. 支持人工转接、欢迎语、多客服账号
"""
import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from src.core.i18n import t
from src.channels.base import (
    ChannelAdapter,
    StatusDeliveryResult,
    build_public_url,
    format_file_size,
)
from src.channels.wecom_kf.budget import WeComKfReplyBudget
from src.channels.wecom.crypto import WeComCrypto
from src.channels.wecom.message_builder import WeComMessageBuilder
from src.channels.wecom_kf.api_client import WeComKfApiClient
from src.channels.wecom_kf.cursor import CursorManager
from src.channels.wecom_kf.message import (
    contains_table_or_image,
    markdown_to_plain_text,
    parse_kf_message,
    segment_markdown,
    table_to_plain_text,
)
from src.channels.wecom_kf.renderer import WeComKfRenderer
from src.channels.wecom_kf.reply_format import strip_file_notice
from src.core.redis_client import redis_client
from src.core.storage import ensure_tenant_storage_dir
from src.models.message import MessageType, UnifiedMessage, UnifiedResponse



class WeComKfAdapter(ChannelAdapter):
    """微信客服适配器"""

    def __init__(
        self,
        corp_id: str,
        secret: str,
        token: str = "",
        encoding_aes_key: str = "",
        kf_account: Optional[List[Dict[str, Any]]] = None,
        *,
        max_bytes: int = 2048,
        media_upload_dir: str = "./storage/uploads/wecom_kf",
        summary_mode: str = "prefix",
        **kwargs,
    ):
        self.corp_id = corp_id
        self.secret = secret
        self.token = token
        self.encoding_aes_key = encoding_aes_key
        self._max_bytes = max_bytes
        if summary_mode not in {"prefix", "llm"}:
            raise ValueError("summary_mode must be prefix or llm")
        self.summary_mode = summary_mode

        # 客服账号配置列表
        self.kf_accounts: List[Dict[str, Any]] = kf_account or []

        # 加解密模块（复用现有 WeComCrypto）
        self.crypto: Optional[WeComCrypto] = None
        if token and encoding_aes_key and corp_id:
            self.crypto = WeComCrypto(token, encoding_aes_key, corp_id)
            logger.info("微信客服加解密模块已初始化")

        # API 客户端
        self.api_client = WeComKfApiClient(corp_id, secret)

        # 游标管理器
        self.cursor_manager = CursorManager(redis_client)

        # HTTP 连接池（延迟初始化，供 adapter 自身关闭使用）
        self._http_client: Optional[httpx.AsyncClient] = None

        # 当前回调上下文中的客服账号 ID（由回调 handler 设置）
        self.current_open_kfid: str = ""

        # 表格渲染器（懒加载）
        self._renderer: Optional[WeComKfRenderer] = None
        self._render_enabled: bool = kwargs.get("render_tables", True)
        self._media_upload_dir: str = media_upload_dir
        self._tenant_id: str = ""

        # 渠道级等待提示配置（config 顶层 waiting_indicator dict，经 ChannelFactory **config 注入，缺省空 dict）
        self.waiting_indicator: Dict[str, Any] = kwargs.get("waiting_indicator") or {}

    @property
    def channel_type(self) -> str:
        return "wecom_kf"

    async def set_tenant_id(self, tenant_id: str) -> None:
        """
        注入租户 ID（由 ChannelFactory 在创建 adapter 后调用）。

        设置后媒体文件将存到 `storage/tenants/{tenant_id}/conversation/`，
        遵循 `backend_dev.md` 租户附件存储规范。
        """
        self._tenant_id = tenant_id or ""
        # 渲染器懒加载；若已创建则同步 tenant_id，未创建时创建时传入
        if self._renderer is not None and hasattr(self._renderer, "set_tenant_id"):
            self._renderer.set_tenant_id(self._tenant_id)

    def _resolve_media_dir(self) -> str:
        """解析媒体文件存储目录：有租户走 tenants 规范，无租户落 _anonymous。"""
        if self._tenant_id:
            return ensure_tenant_storage_dir(self._tenant_id, "conversation")
        return ensure_tenant_storage_dir("_anonymous", "conversation")

    # ==================== 默认缩略图 ====================

    def _generate_default_thumb(self) -> bytes:
        """生成 64x64 PNG 缩略图（纯色带文字），纯代码生成无外部依赖。"""
        size = 64
        # 最小 PNG: IHDR+IDAT+IEND
        def chunk(chunk_type: bytes, data: bytes) -> bytes:
            c = chunk_type + data
            crc = self._crc32(c)
            return (len(data)).to_bytes(4, "big") + c + crc.to_bytes(4, "big")

        # IHDR
        ihdr = (
            size.to_bytes(4, "big") + size.to_bytes(4, "big")
            + b"\x08\x02\x00\x00\x00"  # 8-bit RGB
        )
        # IDAT: 64x64 蓝色像素 (zlib 压缩)
        raw = b""
        for y in range(size):
            raw += b"\x00"  # filter none
            for x in range(size):
                # 中心区域白色方块
                if 16 <= x < 48 and 16 <= y < 48:
                    raw += b"\xff\xff\xff"
                else:
                    raw += b"\x1a\x6d\xff"  # 蓝色
        import zlib
        compressed = zlib.compress(raw)

        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", compressed)
            + chunk(b"IEND", b"")
        )

    @staticmethod
    def _crc32(data: bytes) -> int:
        """CRC32 计算（纯 Python，无 zlib.crc32 兼容性问题）。"""
        crc = 0xFFFFFFFF
        for byte in data:
            crc ^= byte
            for _ in range(8):
                if crc & 1:
                    crc = (crc >> 1) ^ 0xEDB88320
                else:
                    crc >>= 1
        return crc ^ 0xFFFFFFFF

    async def _get_default_thumb_media_id(self) -> str:
        """获取默认缩略图的 media_id，带缓存（1小时内有效）。

        缓存键带企业维度（corp_id）：media_id 是企业级素材，若多企业微信客服
        共用一个键，会互相读到对方企业的 media_id，发送时报 40007 invalid media_id。
        """
        cache_key = redis_client.make_key("wecom_kf", f"default_thumb_media_id:{self.corp_id}")
        cached = redis_client.get(cache_key)
        if cached:
            return cached

        png_data = self._generate_default_thumb()
        thumb_path = os.path.join(self._resolve_media_dir(), "_default_thumb.png")
        os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
        with open(thumb_path, "wb") as f:
            f.write(png_data)

        result = await self.api_client.upload_media(thumb_path, "image")
        media_id = result.get("media_id", "")
        if media_id:
            redis_client.set(cache_key, media_id, ex=3500)
            logger.info(f"默认缩略图已上传并缓存: media_id={media_id[:20]}...")
        else:
            logger.warning(f"默认缩略图上传失败: {result.get('errmsg')}")
        return media_id

    # ==================== 客服配置查询 ====================

    def get_kf_config(self, open_kfid: str) -> Optional[Dict[str, Any]]:
        """根据 open_kfid 查找对应的客服账号配置"""
        for kf in self.kf_accounts:
            if kf.get("open_kfid") == open_kfid:
                return kf
        return None

    def should_transfer_to_human(self, text: str, kf_config: Dict[str, Any]) -> bool:
        """【已废弃】判断消息是否匹配人工转接关键词。

        新设计：转人工完全由 Agent 通过 transfer_to_human 工具调用处理，
        不再在回调路径进行关键词拦截。此函数保留仅用于兼容旧配置。
        """
        return False

    def should_exit_human(self, text: str, kf_config: Dict[str, Any]) -> bool:
        """判断消息是否匹配退出人工关键词。
        未配置关键词时默认禁用退出人工；设为空数组 [] 时同样禁用；配置了关键词才启用。
        """
        if not text:
            return False
        keywords = kf_config.get("exit_human_keywords")
        if not keywords:
            return False
        return any(kw in text for kw in keywords)

    # ==================== 消息解析 ====================

    async def parse_message(self, raw_message: Dict[str, Any]) -> UnifiedMessage:
        """
        解析微信客服消息。

        输入为 sync_msg 返回的 msg_list 中的一条消息 dict。
        """
        return parse_kf_message(raw_message)

    @property
    def renderer(self) -> WeComKfRenderer:
        if self._renderer is None:
            self._renderer = WeComKfRenderer(
                upload_dir=self._media_upload_dir,
                tenant_id=self._tenant_id,
            )
        return self._renderer

    # ==================== 消息发送 ====================

    async def send_message(self, message: UnifiedResponse) -> bool:
        """
        发送统一响应消息。

        流程：markdown -> 优先整段长图 -> 逐块选择最优方式发送
          - 若 text 含 md 表格 或 图片引用：整段 md 渲染为单张长图，以 image 消息发送
            （规避 wecom_kf 单次咨询 5 次回复限制；失败降级为分段逻辑）
          - 若纯文本超过单条 2048 字节、需要切分：同样整段渲染为长图（1 条）发送
          - 否则：segment_markdown 分段
            - text 块 -> 增强纯文本 -> 拆分 -> text 消息
            - table 块 -> 渲染图片 -> 上传 -> image 消息（降级为纯文本）
            - link 块 -> link 消息（降级为纯文本 URL）
        随后逐个发送 downloadable_files：图片优先 image 消息，非图片文件
        优先 file 消息直发（≤20MB），失败降级为 link 消息。
        """
        all_success = True
        text = message.text

        # owner 级回复预算（Phase 3，设计 §9.3）：由 make_send_response /
        # make_send_verbose 注入 content 私有键；无预算注入时行为与历史完全一致。
        budget: Optional[WeComKfReplyBudget] = message.content.pop("_kf_reply_budget", None)
        delivery = message.content.pop("_kf_delivery", None)

        if delivery is not None:
            all_success = await self._send_prepared_reply(message, delivery, budget)
        elif text:
            if budget is not None:
                # 预算约束正文：恰好至多 1 条额度，正文优先（规则 2/3）
                all_success = await self._send_body_with_budget(text, message.reply_to, budget)
            # 如果渲染功能关闭，走原有的纯文本全流程
            elif not self._render_enabled:
                all_success = await self._send_as_plain_text(text, message.reply_to)
            elif contains_table_or_image(text):
                # 含表格或图片：优先整段渲染为长图，一次性发送
                sent = await self._send_full_text_as_image(text, message.reply_to)
                if not sent:
                    # 长图渲染/发送失败，降级走分段逻辑
                    all_success = await self._send_segmented(text, message.reply_to)
                else:
                    all_success = True
            elif len(markdown_to_plain_text(text).encode("utf-8")) > self._max_bytes:
                # 超过单条 2048 字节上限、需要切分的纯文本：直接整段渲染为长图（1 条），
                # 不再按切分条数判断（渠道约束提示词已废除，产出长度由发送侧直接长图化兜底）
                sent = await self._send_full_text_as_image(text, message.reply_to)
                if not sent:
                    all_success = await self._send_segmented(text, message.reply_to)
                else:
                    all_success = True
            else:
                all_success = await self._send_segmented(text, message.reply_to)

        # 发送 images（ImageRef：客户留资二维码等）
        # 企微客服 image 消息只接受 media_id，先上传临时素材再发送；
        # 单图失败不阻断后续发送，记 warning
        images = message.get_images()
        for ref in images:
            if budget is not None and not budget.consume(1):
                # 超预算资产不发送并记录 suppressed_reply_budget（规则 4）
                budget.record_suppressed("image_ref", file_id=(ref or {}).get("file_id", ""))
                continue
            success = await self._send_image_ref_as_image(ref, message.reply_to)
            if not success:
                all_success = False

        # 发送可下载文件链接
        thumb_media_id = ""
        remaining_files = [
            info for info in message.downloadable_files
            if not delivery or info.file_id != delivery.get("file_id")
        ]
        for file_info in remaining_files:
            if budget is not None and not budget.consume(1):
                # 超预算资产不发送并记录 suppressed_reply_budget（规则 4）
                budget.record_suppressed(
                    "downloadable_file", file_id=file_info.file_id, file_name=file_info.file_name
                )
                continue
            # 图片文件优先作为 image 消息直接发送（用户在微信侧直接看到图片）
            # 失败/不满足前置条件时降级为 link 卡片或纯文本链接
            mime_type = (file_info.mime_type or "").lower()
            if mime_type.startswith("image/"):
                handled, success = await self._send_image_file_as_image(file_info, message.reply_to)
                if handled:
                    if not success:
                        all_success = False
                    continue

            # 非图片文件优先作为 file 消息直发（经微信服务器中转，不受本站
            # 带宽/下载限速影响）；失败/超限时降级为 link 卡片或纯文本链接
            handled, success = await self._send_file_as_file_message(file_info, message.reply_to)
            if handled:
                if not success:
                    all_success = False
                continue

            url = build_public_url(file_info.download_url)
            # 缩略图延迟到真正需要发 link 卡片时才取，避免 file 直发成功时浪费上传
            if not thumb_media_id:
                thumb_media_id = await self._get_default_thumb_media_id()
            # 无缩略图时降级为纯文本链接
            if not thumb_media_id:
                fallback = f"{file_info.file_name}: {url}"
                success = await self._send_text_block(fallback, message.reply_to)
                if not success:
                    all_success = False
                continue
            content = {
                "title": file_info.file_name,
                "desc": f"点击下载 ({format_file_size(file_info.file_size)})",
                "url": url,
                "thumb_media_id": thumb_media_id,
            }
            result = await self.api_client.send_msg(
                touser=message.reply_to,
                open_kfid=self.current_open_kfid,
                msgtype="link",
                content=content,
            )
            if result.get("errcode", 0) != 0:
                all_success = False

        return all_success

    async def prepare_reply_image(self, markdown_text: str) -> Optional[str]:
        """Prepare/upload an image without sending; preparation failures may use text."""
        try:
            image_path = await self.renderer.render_markdown(markdown_text)
            if not image_path or not await asyncio.to_thread(os.path.isfile, image_path):
                return None
            result = await self.api_client.upload_media(image_path, "image")
            if result.get("errcode", 0) == 0:
                return result.get("media_id")
        except Exception:
            logger.opt(exception=True).warning("[wecom_kf] 正文图片长图准备失败，改用文字与 MD")
        return None

    def _resolve_reply_file(self, delivery: Dict[str, Any]) -> Optional[str]:
        """Only a trusted, registered attachment for this owner may be uploaded."""
        from src.core.storage import get_conversation_dir, normalize_tenant_id

        tenant_id = delivery.get("tenant_id", "")
        if not tenant_id or normalize_tenant_id(tenant_id) != normalize_tenant_id(self._tenant_id):
            return None
        file_id = delivery.get("file_id", "")
        meta = redis_client.hgetall(redis_client.make_key("uploaded_file", file_id))
        if not meta or any(meta.get(key) != delivery.get(key) for key in
                           ("tenant_id", "session_id", "owner_id")):
            return None
        if meta.get("purpose") != "wecom_kf_full_reply" or meta.get("mime_type") != "text/markdown":
            return None
        path = Path(meta.get("path") or "").resolve()
        directory = get_conversation_dir(tenant_id).resolve()
        if path.parent != directory or path.name != file_id + ".md" or not path.is_file():
            return None
        return str(path)

    async def _send_prepared_reply(
        self, message: UnifiedResponse, delivery: Dict[str, Any],
        budget: Optional[WeComKfReplyBudget],
    ) -> bool:
        if delivery.get("mode") == "failed":
            if budget is None or budget.consume(1):
                await self._send_text_single(delivery.get("text", ""), message.reply_to)
            return False
        file_info = next((info for info in message.downloadable_files
                          if info.file_id == delivery.get("file_id")), None)
        path = await asyncio.to_thread(self._resolve_reply_file, delivery)
        if not file_info or not path:
            logger.error("[wecom_kf] 完整回复文件不存在或归属校验失败")
            return False
        # Upload before announcing the file, but keep the visible order text/image
        # then file. Native MD does not depend on public_base_url or a thumbnail.
        upload = await self.api_client.upload_media(
            path, "file", display_name=file_info.file_name, mime_type="text/markdown",
        )
        media_id = upload.get("media_id") if upload.get("errcode", 0) == 0 else None
        body = delivery.get("text", "")
        body_ok = True
        delivered = False
        if delivery.get("mode") == "image":
            # 含图片仍是「长图 + md」两条；其余模式只发 md，前缀文字留在
            # channelDelivery.text 作降级与排查用，正常不发送。
            if budget is None or budget.can_reserve(2):
                if budget is not None:
                    budget.consume(1)
                # After a send starts, rejection/timeout is never turned into
                # another text send. The complete MD remains the second message.
                result = await self.api_client.send_msg(
                    touser=message.reply_to, open_kfid=self.current_open_kfid,
                    msgtype="image", content={"media_id": delivery["media_id"]},
                )
                body_ok = result.get("errcode", 0) == 0
                delivered = body_ok
            else:
                body_ok = False
                budget.record_suppressed("reply_preview")
        if budget is not None and not budget.consume(1):
            budget.record_suppressed("full_reply_md", file_id=file_info.file_id)
            return False
        if media_id:
            result = await self.api_client.send_msg(
                touser=message.reply_to, open_kfid=self.current_open_kfid,
                msgtype="file", content={"media_id": media_id},
            )
            return body_ok and result.get("errcode", 0) == 0
        url = build_public_url(file_info.download_url)
        fallback = t("channels.reply_file_link", file_name=file_info.file_name, url=url)
        if url.startswith(("https://", "http://")) and len(fallback.encode("utf-8")) <= self._max_bytes:
            await self._send_text_single(fallback, message.reply_to)
        elif not delivered:
            # 没有可用的下载链接：改发前缀文字（去掉文件提示）；没有可用文字时（image 模式、
            # 投影为空）告知文件暂无法发送，不让客户收到指向不存在文件的提示或什么都收不到
            await self._send_text_single(strip_file_notice(body) or t("channels.reply_file_unsent"), message.reply_to)
        # The native file wasn't accepted: expose partial delivery, not success.
        return False

    async def _send_segmented(self, text: str, user_id: str) -> bool:
        """按 segment_markdown 分段逐块发送（text/table/link 三种块类型）。"""
        all_success = True
        blocks = segment_markdown(text)
        for block in blocks:
            if block.type == "text":
                success = await self._send_text_block(block.content, user_id)
            elif block.type == "table":
                success = await self._send_table_as_image(block.content, user_id)
            elif block.type == "link":
                success = await self._send_link_message(block, user_id)
            else:
                success = True
            if not success:
                all_success = False
        return all_success

    # ==================== 低优先级 status / 预算正文（Phase 3） ====================

    async def send_status_message(
        self, message: UnifiedResponse, *, reserve_for_final: int = 1
    ) -> StatusDeliveryResult:
        """低优先级 status/verbose 发送（Phase 3，设计 §9.3 规则 1/5）。

        wecom_kf 无内部限流器，预算控制即平台 5 次回复限制：发送前必须能同时
        满足「verbose 本身 1 次 + 为 final 预留 reserve_for_final 次」，否则
        suppressed_rate_limit（不发送、不扣减）。正文为纯文本单条，reply target /
        open_kfid 与 final 一致。
        """
        text = (message.text or "").strip()
        if not text:
            return StatusDeliveryResult.suppressed_unsupported("empty verbose text")
        budget: Optional[WeComKfReplyBudget] = message.content.pop("_kf_reply_budget", None)
        if budget is None:
            # 无法保证 final 至少一次正文投递（规则 5）：不发送
            return StatusDeliveryResult.suppressed_unsupported(
                "reply budget not provided; cannot reserve for final"
            )
        need = 1 + max(0, int(reserve_for_final))
        if not budget.can_reserve(need):
            return StatusDeliveryResult.suppressed_rate_limit(
                f"reply budget remaining={budget.remaining} < need={need}"
            )
        try:
            result = await self.api_client.send_msg(
                touser=message.reply_to,
                open_kfid=self.current_open_kfid,
                msgtype="text",
                content={"content": text},
            )
        except Exception as e:  # noqa: BLE001 - best-effort：异常收敛为 failed
            return StatusDeliveryResult.failed(f"send_msg exception: {e}")
        if result.get("errcode", 0) != 0:
            # 失败不扣预算（规则 1：成功才扣 1）
            return StatusDeliveryResult.failed(
                f"send_msg errcode={result.get('errcode')}, errmsg={result.get('errmsg')}"
            )
        budget.consume(1)
        return StatusDeliveryResult.sent()

    async def _send_body_with_budget(
        self, text: str, user_id: str, budget: WeComKfReplyBudget
    ) -> bool:
        """预算约束下的 final 正文发送（设计 §9.3 规则 2/3）。

        正文优先且至多消耗 1 条额度：短纯文本单条直发；超长/含表格或图片优先
        合成 1 张长图，失败则单条截断纯文本并附「内容较长，请在 Web 端查看」；
        不得无预算地自动分段。即使预算被占尽也保证正文发出（final 权威，
        verbose 侧预留保证正常情况下 remaining >= 1）。
        """
        plain = markdown_to_plain_text(text)
        from src.channels.wecom_kf.reply_format import inspect_reply_markdown

        has_table, has_image = inspect_reply_markdown(text)
        needs_image = has_table or has_image or len(plain.encode("utf-8")) > self._max_bytes

        if self._render_enabled and needs_image:
            sent = await self._send_full_text_as_image(text, user_id)
            if sent:
                budget.consume(1)
                return True
            # 长图渲染/发送失败：单条截断纯文本兜底（规则 3）
            part = self._truncate_to_single_message(plain)
            ok = await self._send_text_single(part, user_id)
            if ok:
                budget.consume(1)
            return ok

        if not self._render_enabled:
            # 渲染关闭：单条截断纯文本（超长部分不再分段）
            part = self._truncate_to_single_message(plain)
        else:
            part = plain
        ok = await self._send_text_single(part, user_id)
        if ok:
            budget.consume(1)
        return ok

    async def send_ask_file(self, text_content: str, user_id: str,
                            budget: Optional[WeComKfReplyBudget] = None) -> bool:
        """AskForm 超长完整展示（三轮评审修正 §7.2）：生成 Markdown 文件以
        file 消息发送。

        合并精简后仍超单条文本硬限的提问，生成 .md 文件走既有 file 消息通道
        ——文件内容不受单条文本/长图高度限制，题号与选项完整到达（长图后处理
        超 20000px 会裁切且 truncated 曾被误记完整发送，本方法替代该路径）。
        成功扣 1 条回复额度（先发送后扣减，失败不扣），与 send_ask_segment
        约定一致。
        """
        if not text_content or not text_content.strip():
            return True
        import tempfile

        from src.core.storage import ensure_tenant_storage_dir
        # 租户附件存储规范（backend_dev.md §租户附件存储规范）：临时文件入
        # storage/tenants/{tenant_id}/temp/，finally 中清理；未注入租户时才
        # 回退进程临时目录。
        tenant_dir = (ensure_tenant_storage_dir(self._tenant_id, "temp")
                      if self._tenant_id else None)
        handle = tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", prefix="ask_", delete=False,
            encoding="utf-8", dir=tenant_dir)
        file_path = handle.name
        try:
            with handle:
                handle.write(text_content)
            upload = await self.api_client.upload_media(
                file_path, "file", display_name="提问确认单.md", mime_type="text/markdown")
            media_id = upload.get("media_id")
            if not media_id:
                return False
            result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="file",
                content={"media_id": media_id},
            )
            ok = result.get("errcode", 0) == 0
            if ok and budget is not None:
                budget.consume(1)
            return ok
        finally:
            try:
                os.remove(file_path)
            except OSError:
                pass

    async def _send_text_single(self, text_content: str, user_id: str) -> bool:
        """单条 text 消息直发（不拆分），供预算正文路径使用。"""
        if not text_content or not text_content.strip():
            return True
        result = await self.api_client.send_msg(
            touser=user_id,
            open_kfid=self.current_open_kfid,
            msgtype="text",
            content={"content": text_content},
        )
        return result.get("errcode", 0) == 0

    async def send_ask_segment(self, text_content: str, user_id: str,
                               budget: Optional[WeComKfReplyBudget] = None) -> bool:
        """结构化提问分段纯文本直发（WP5，设计 §7.2）。

        提问表单分段必须绕过 renderer.py 的长图合成与 markdown_to_plain_text
        （后者会把「1. 选项」有序列表改写为「- 选项」，破坏选项编号协议），
        因此原文直发 msgtype=text。调用方保证单段已按字节预算分段，这里不拆分。
        预算语义：提问轮次不为 final 预留（表单即本轮 final 呈现），成功一段扣
        1 次平台回复额度（先发送后扣减，失败不扣），与 budget.py 约定一致。
        """
        if not text_content or not text_content.strip():
            return True
        result = await self.api_client.send_msg(
            touser=user_id,
            open_kfid=self.current_open_kfid,
            msgtype="text",
            content={"content": text_content},
        )
        ok = result.get("errcode", 0) == 0
        if ok and budget is not None:
            budget.consume(1)
        return ok

    def _truncate_to_single_message(self, text: str) -> str:
        """把正文截断为单条可发送文本并附「内容较长，请在 Web 端查看」提示。

        按 UTF-8 字节截断（保留多字节字符完整），为提示语预留字节空间，
        确保总长不超过微信客服单条 2048 字节上限。
        """
        suffix = "\n（内容较长，请在 Web 端查看）"
        budget_bytes = max(256, self._max_bytes - len(suffix.encode("utf-8")))
        encoded = text.encode("utf-8")
        if len(encoded) <= budget_bytes:
            return text + suffix
        truncated = encoded[:budget_bytes]
        # 回退到完整 UTF-8 字符边界
        while truncated:
            try:
                return truncated.decode("utf-8") + suffix
            except UnicodeDecodeError:
                truncated = truncated[:-1]
        return suffix

    async def _send_full_text_as_image(self, markdown_text: str, user_id: str) -> bool:
        """将整段 markdown 渲染为长图并以单个 image 消息发送。

        用于含表格或图片的回复，规避 wecom_kf 单次咨询 5 次回复限制。
        任何环节失败返回 False，由调用方降级走分段逻辑。

        Args:
            markdown_text: 原始 markdown 文本
            user_id: 接收用户 ID

        Returns:
            True 如果长图渲染并发送成功，False 否则
        """
        try:
            image_path = await self.renderer.render_markdown(markdown_text)
            if not image_path or not os.path.exists(image_path):
                logger.error(
                    f"[wecom_kf] 整段 markdown 长图渲染失败（Playwright/Chromium 异常或内容超限），"
                    f"降级走分段逻辑: open_kfid={self.current_open_kfid}, "
                    f"text_bytes={len(markdown_text.encode('utf-8'))}"
                )
                return False

            upload_result = await self.api_client.upload_media(image_path, "image")
            media_id = upload_result.get("media_id")
            if not media_id:
                logger.error(
                    f"[wecom_kf] 长图上传素材未返回 media_id，降级走分段逻辑: "
                    f"open_kfid={self.current_open_kfid}, errmsg={upload_result.get('errmsg')}"
                )
                return False

            send_result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="image",
                content={"media_id": media_id},
            )
            if send_result.get("errcode", 0) == 0:
                logger.info("整段 markdown 长图已发送")
                return True
            logger.error(
                f"[wecom_kf] 长图 image 消息发送失败，降级走分段逻辑: "
                f"open_kfid={self.current_open_kfid}, "
                f"errcode={send_result.get('errcode')}, errmsg={send_result.get('errmsg')}"
            )
            return False
        except Exception as e:
            logger.opt(exception=True).error(
                f"[wecom_kf] 整段 markdown 长图渲染/发送异常，降级走分段逻辑: "
                f"open_kfid={self.current_open_kfid}: {e}",
            )
            return False

    async def _send_as_plain_text(self, text: str, user_id: str) -> bool:
        """纯文本全流程（禁用渲染时的降级路径）。"""
        plain_text = markdown_to_plain_text(text)
        parts = self._split_message(plain_text)
        all_success = True
        for part in parts:
            result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="text",
                content={"content": part},
            )
            if result.get("errcode", 0) != 0:
                all_success = False
        return all_success

    async def _send_text_block(self, text_content: str, user_id: str) -> bool:
        """发送文本块：增强纯文本 → 拆分 → text 消息。"""
        plain = markdown_to_plain_text(text_content)
        if not plain.strip():
            return True
        parts = self._split_message(plain)
        all_success = True
        for part in parts:
            result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="text",
                content={"content": part},
            )
            if result.get("errcode", 0) != 0:
                all_success = False
        return all_success

    async def _send_table_as_image(self, markdown_table: str, user_id: str) -> bool:
        """将表格渲染为图片并发送，失败时降级为纯文本。"""
        try:
            image_path = await self.renderer.render_table(markdown_table)
            if image_path and os.path.exists(image_path):
                upload_result = await self.api_client.upload_media(image_path, "image")
                media_id = upload_result.get("media_id")
                if media_id:
                    send_result = await self.api_client.send_msg(
                        touser=user_id,
                        open_kfid=self.current_open_kfid,
                        msgtype="image",
                        content={"media_id": media_id},
                    )
                    if send_result.get("errcode", 0) == 0:
                        return True
                    logger.warning(f"表格图片发送失败: {send_result.get('errmsg')}")
        except Exception as e:
            logger.warning(f"表格渲染/上传失败，降级为纯文本: {e}")

        # 降级：纯文本表格
        fallback_text = table_to_plain_text(markdown_table)
        return await self._send_text_block(fallback_text, user_id)

    async def _send_image_file_as_image(self, file_info, user_id: str) -> tuple[bool, bool]:
        """将图片文件作为企微 image 消息直接发送，失败时降级（返回 handled=False）。

        企微客服 image 消息只接受 media_id（先上传临时素材换取），不接受 URL/base64。
        本方法从 Redis 读取 file_id 对应的本地路径，上传后以 image 消息发送，让用户
        在微信侧直接看到图片，而不是点击下载链接。

        Returns:
            (handled, success)
            - (True, True): 已成功以 image 消息发送
            - (False, False): 未处理或已尝试但失败（调用方走原 link/纯文本降级）
        """
        # 企微临时素材 image 限制 2MB
        if file_info.file_size > 2 * 1024 * 1024:
            return (False, False)

        file_id = file_info.file_id
        if not file_id or not self._tenant_id:
            return (False, False)

        key = redis_client.make_key("uploaded_file", file_id)
        file_meta = redis_client.hgetall(key)
        if not file_meta:
            return (False, False)

        file_path = file_meta.get("path")
        if not file_path or not os.path.exists(file_path):
            return (False, False)

        # 租户归属校验：与 file 直发路径一致，防止构造 file_id 读取其他租户文件
        from src.core.storage import is_tenant_owned_file
        if not is_tenant_owned_file(file_path, self._tenant_id):
            logger.warning(
                f"图片不在本租户存储目录内，跳过 image 直发: file_id={file_id}"
            )
            return (False, False)

        try:
            upload_result = await self.api_client.upload_media(file_path, "image")
            media_id = upload_result.get("media_id")
            if not media_id:
                logger.warning(
                    f"图片文件上传素材未返回 media_id，降级为 link: file_id={file_id}"
                )
                return (False, False)

            send_result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="image",
                content={"media_id": media_id},
            )
            if send_result.get("errcode", 0) == 0:
                return (True, True)
            logger.warning(
                f"图片文件 image 消息发送失败 errcode={send_result.get('errcode')}, "
                f"降级为 link: file_id={file_id}"
            )
            return (False, False)
        except Exception as e:
            logger.warning(
                f"图片文件 image 消息发送异常，降级为 link: file_id={file_id}, err={e}"
            )
            return (False, False)

    async def _send_file_as_file_message(self, file_info, user_id: str) -> tuple[bool, bool]:
        """将非图片文件以企微 file 消息直接发送，失败时降级（返回 handled=False）。

        下载链接受 nginx 限速保护（128KB/s），大文件在本站链路上下载很慢，
        iOS 微信内置下载器对长时间低速传输会卡死；≤20MB 的文件先上传临时
        素材以 file 消息直发（经微信服务器中转），失败再降级为 link 卡片。

        Returns:
            (handled, success)
            - (True, True): 已成功以 file 消息发送
            - (False, False): 未处理或已尝试但失败（均降级为 link/纯文本逻辑）
        """
        # 企微临时素材 file 限制 20MB
        if file_info.file_size > 20 * 1024 * 1024:
            return (False, False)
        file_id = file_info.file_id
        if not file_id or not self._tenant_id:
            return (False, False)

        key = redis_client.make_key("uploaded_file", file_id)
        file_meta = redis_client.hgetall(key)
        if not file_meta:
            return (False, False)

        file_path = file_meta.get("path")
        if not file_path or not os.path.exists(file_path):
            return (False, False)

        # 租户归属校验：只允许直发本租户存储目录内的文件
        from src.core.storage import is_tenant_owned_file
        if not is_tenant_owned_file(file_path, self._tenant_id):
            logger.warning(
                f"文件不在本租户存储目录内，跳过 file 直发降级为 link: file_id={file_id}"
            )
            return (False, False)

        # file 消息在微信端显示的文件名取自上传 multipart 的 filename；
        # 工具结果文件名退化为存储名（file_{id}.ext）时，用注册元数据里的
        # 原始显示名兜底
        display_name = file_info.file_name
        from src.services.files.download_registry import is_storage_file_name
        if is_storage_file_name(display_name):
            meta_name = str(file_meta.get("name") or "").strip()
            # 无扩展名的 meta 名（如 "unknown"）替换后反而更差，一并排除
            if (meta_name and not is_storage_file_name(meta_name)
                    and os.path.splitext(meta_name)[1]):
                display_name = meta_name

        try:
            upload_result = await self.api_client.upload_media(
                file_path, "file",
                display_name=display_name,
                mime_type=file_info.mime_type or None,
            )
            media_id = upload_result.get("media_id")
            if not media_id:
                logger.warning(
                    f"文件上传素材未返回 media_id，降级为 link: file_id={file_id}"
                )
                return (False, False)

            send_result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="file",
                content={"media_id": media_id},
            )
            if send_result.get("errcode", 0) == 0:
                return (True, True)
            logger.warning(
                f"文件 file 消息发送失败 errcode={send_result.get('errcode')}, "
                f"降级为 link: file_id={file_id}"
            )
            return (False, False)
        except Exception as e:
            logger.warning(
                f"文件 file 消息发送异常，降级为 link: file_id={file_id}, err={e}"
            )
            return (False, False)

    async def _send_image_ref_as_image(self, ref: Dict[str, Any], user_id: str) -> bool:
        """将 ImageRef 图片（content.images）作为企微 image 消息发送。

        ImageRef（如 record_lead_capture 返回的顾问二维码）由 ImageRegistry 写入
        Redis uploaded_file:{file_id}，与 _send_image_file_as_image 同命名空间。
        企微 image 消息只接受 media_id，先上传临时素材再发送；失败仅记 warning，
        不降级为 link（二维码场景用户需要的是图片本身）。

        Args:
            ref: ImageRef 的 dict 形式（来自 UnifiedResponse.get_images()）
            user_id: 接收用户 ID

        Returns:
            True 发送成功或无可发送内容（跳过），False 已尝试但发送失败
        """
        file_id = ref.get("file_id") if isinstance(ref, dict) else None
        if not file_id or not self._tenant_id:
            # 无可发送内容或不满足直发前置条件，不视为失败
            return True
        # 企微临时素材 image 限制 2MB
        if (ref.get("size_bytes") or 0) > 2 * 1024 * 1024:
            logger.warning(f"图片 ref 超过 2MB 跳过 image 发送: file_id={file_id}")
            return True

        key = redis_client.make_key("uploaded_file", file_id)
        file_meta = redis_client.hgetall(key)
        if not file_meta:
            logger.warning(f"图片 ref 未在 Redis 找到，跳过: file_id={file_id}")
            return True
        file_path = file_meta.get("path")
        if not file_path or not os.path.exists(file_path):
            logger.warning(f"图片 ref 本地文件不存在，跳过: file_id={file_id}")
            return True

        # 租户归属校验：与 downloadable_files 直发路径一致，防止构造 file_id
        # 读取其他租户文件（ImageRef 与 uploaded_file 同命名空间）
        from src.core.storage import is_tenant_owned_file
        if not is_tenant_owned_file(file_path, self._tenant_id):
            logger.warning(f"图片 ref 不在本租户存储目录内，跳过发送: file_id={file_id}")
            return True

        try:
            upload_result = await self.api_client.upload_media(file_path, "image")
            media_id = upload_result.get("media_id")
            if not media_id:
                logger.warning(
                    f"图片 ref 上传素材未返回 media_id，跳过: file_id={file_id}"
                )
                return False
            send_result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="image",
                content={"media_id": media_id},
            )
            if send_result.get("errcode", 0) != 0:
                logger.warning(
                    f"图片 ref image 消息发送失败 errcode={send_result.get('errcode')}, "
                    f"file_id={file_id}"
                )
                return False
            return True
        except Exception as e:
            logger.warning(f"图片 ref image 消息发送异常: file_id={file_id}, err={e}")
            return False

    async def _send_link_message(self, block, user_id: str) -> bool:
        """发送 link 消息卡片，失败时降级为纯文本 URL。"""
        url = block.meta.get("url", block.content)
        title = block.meta.get("title", url)
        thumb_media_id = await self._get_default_thumb_media_id()
        # 无缩略图时直接降级为纯文本
        if not thumb_media_id:
            fallback_text = f"{title}: {url}"
            return await self._send_text_block(fallback_text, user_id)
        try:
            result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="link",
                content={
                    "title": title,
                    "url": url,
                    "thumb_media_id": thumb_media_id,
                },
            )
            if result.get("errcode", 0) == 0:
                return True
            logger.warning(f"link 消息发送失败: {result.get('errmsg')}")
        except Exception as e:
            logger.warning(f"link 消息发送异常，降级为纯文本: {e}")

        # 降级：纯文本 URL
        fallback_text = f"{title}: {url}"
        return await self._send_text_block(fallback_text, user_id)

    async def send_welcome_message(self, code: str, welcome_text: str) -> bool:
        """
        发送欢迎语（enter_session 事件中使用）。

        Args:
            code: enter_session 回调中的 Code 字段，用于 send_msg_on_event
            welcome_text: 欢迎语文本
        """
        result = await self.api_client.send_welcome(
            code=code,
            msgtype="text",
            content={"content": welcome_text},
        )
        return result.get("errcode", 0) == 0

    async def send_text(self, text: str, user_id: str) -> bool:
        """发送纯文本消息（供回调流程直接调用）"""
        result = await self.api_client.send_msg(
            touser=user_id,
            open_kfid=self.current_open_kfid,
            msgtype="text",
            content={"content": text},
        )
        return result.get("errcode", 0) == 0

    async def send_long_message(self, text: str, user_id: str) -> bool:
        """发送长消息（自动拆分）"""
        plain_text = markdown_to_plain_text(text)
        parts = self._split_message(plain_text)
        all_success = True
        for part in parts:
            result = await self.api_client.send_msg(
                touser=user_id,
                open_kfid=self.current_open_kfid,
                msgtype="text",
                content={"content": part},
            )
            if result.get("errcode", 0) != 0:
                all_success = False
        return all_success

    # ==================== 人工转接 ====================

    async def transfer_to_human(
        self, open_kfid: str, external_userid: str, servicer_userid: str
    ) -> bool:
        """将会话转接给人工客服"""
        result = await self.api_client.trans_service_state(
            open_kfid=open_kfid,
            external_userid=external_userid,
            service_state=3,  # 人工接待
            servicer_userid=servicer_userid,
        )
        return result.get("errcode", 0) == 0

    async def end_human_service(self, open_kfid: str, external_userid: str) -> bool:
        """结束人工服务会话（state=3 → state=4）

        根据企业微信状态图，人工接待(3)只能通过API转到结束会话(4)，
        无法直接切回智能助手接待(1)。结束会话后用户新发消息会自动
        进入新会话并走智能助手接待流程。
        """
        result = await self.api_client.trans_service_state(
            open_kfid=open_kfid,
            external_userid=external_userid,
            service_state=4,  # 结束会话
        )
        if result.get("errcode", 0) == 0:
            return True

        # errcode=95016: not allow transition state
        if result.get("errcode") == 95016:
            state_result = await self.api_client.get_service_state(open_kfid, external_userid)
            actual_state = state_result.get("service_state")
            if actual_state == 4:
                logger.info(
                    f"微信客服会话已结束: "
                    f"open_kfid={open_kfid}, external_userid={external_userid}"
                )
                return True
            logger.warning(
                f"微信客服会话无法结束: "
                f"open_kfid={open_kfid}, external_userid={external_userid}, "
                f"actual_state={actual_state}"
            )

        return False

    # ==================== 用户信息 ====================

    async def get_user_info(self, user_id: str) -> Dict[str, Any]:
        """获取外部微信用户信息（需要 open_kfid 上下文）"""
        if not self.current_open_kfid:
            return {}
        result = await self.api_client.get_customer_info(
            external_userid=user_id,
        )
        if result.get("errcode", 0) != 0:
            return {}
        customers = result.get("customer_list") or []
        if not customers:
            return {}
        customer = customers[0]
        return {
            "user_id": customer.get("external_userid", ""),
            "name": customer.get("nickname", ""),
            "avatar": customer.get("avatar", ""),
            "gender": customer.get("gender", 0),
            "wx_unionid": customer.get("unionid", ""),
        }

    # ==================== 签名验证 ====================

    async def verify_signature(
        self, signature: str, timestamp: str, nonce: str, body: str
    ) -> bool:
        """验证回调签名"""
        if not self.token:
            return True
        if self.crypto:
            return self.crypto.verify_signature(signature, timestamp, nonce, body)
        # 降级为 3 元素验证
        items = [self.token, timestamp, nonce]
        items.sort()
        combined = "".join(items)
        calculated = hashlib.sha1(combined.encode()).hexdigest()
        return calculated == signature

    # ==================== 内部方法 ====================

    def _split_message(self, text: str) -> List[str]:
        """拆分长消息（复用 WeComMessageBuilder）"""
        return WeComMessageBuilder.split_long_message(text, self._max_bytes)

    async def close(self):
        """关闭 HTTP 连接池"""
        if self._renderer:
            await self._renderer.close()
        await self.api_client.close()
        if self._http_client and not self._http_client.is_closed:
            await self._http_client.aclose()
