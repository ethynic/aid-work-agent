"""
消息模型

定义统一的消息格式，用于多渠道消息标准化
"""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ChannelType(str, Enum):
    """渠道类型"""
    WECOM = "wecom"
    DINGTALK = "dingtalk"
    FEISHU = "feishu"
    WEB = "web"
    WECOM_KF = "wecom_kf"
    WEB_C = "web_c"
    WECHAT_RPA = "wechat_rpa"


class MessageType(str, Enum):
    """消息类型"""
    TEXT = "text"
    IMAGE = "image"
    FILE = "file"
    EVENT = "event"


class Attachment(BaseModel):
    """附件模型"""
    type: str = Field(..., description="附件类型: image, file, etc.")
    url: str = Field(..., description="附件URL")
    name: Optional[str] = Field(None, description="附件名称")
    size: Optional[int] = Field(None, description="附件大小(字节)")
    mime_type: Optional[str] = Field(None, description="MIME类型")


class UnifiedMessage(BaseModel):
    """
    统一消息格式
    
    所有渠道的消息都会转换为这个统一格式
    """
    message_id: str = Field(..., description="消息唯一ID")
    channel_type: ChannelType = Field(..., description="渠道类型")
    user_id: str = Field(..., description="用户ID")
    user_name: Optional[str] = Field(None, description="用户名称")
    department_id: Optional[str] = Field(None, description="部门ID")
    message_type: MessageType = Field(default=MessageType.TEXT, description="消息类型")
    content: Dict[str, Any] = Field(default_factory=dict, description="消息内容")
    attachments: List[Attachment] = Field(default_factory=list, description="附件列表")
    timestamp: datetime = Field(default_factory=datetime.now, description="消息时间戳")
    raw_message: Dict[str, Any] = Field(default_factory=dict, description="原始消息")
    
    class Config:
        use_enum_values = True
    
    @property
    def text(self) -> str:
        """获取文本内容"""
        return self.content.get("text", "")
    
    @classmethod
    def from_text(
        cls,
        text: str,
        user_id: str,
        message_id: str = "",
        channel_type: ChannelType = ChannelType.WEB,
        user_name: Optional[str] = None,
    ) -> "UnifiedMessage":
        """
        从文本创建消息
        
        Args:
            text: 文本内容
            user_id: 用户ID
            message_id: 消息ID
            channel_type: 渠道类型
            user_name: 用户名称
        
        Returns:
            UnifiedMessage实例
        """
        return cls(
            message_id=message_id or f"msg_{datetime.now().timestamp()}",
            channel_type=channel_type,
            user_id=user_id,
            user_name=user_name,
            message_type=MessageType.TEXT,
            content={"text": text},
        )
    
    def to_llm_message(self) -> Dict[str, str]:
        """
        转换为LLM消息格式
        
        Returns:
            OpenAI格式的消息字典
        """
        return {
            "role": "user",
            "content": self.text,
        }


class DownloadableFileInfo(BaseModel):
    """可下载文件信息"""
    file_id: str = Field(..., description="文件ID")
    file_name: str = Field(default="未命名文件", description="文件名")
    file_size: int = Field(default=0, description="文件大小（字节）")
    download_url: str = Field(default="", description="下载URL")
    mime_type: str = Field(default="", description="MIME类型")


class UnifiedResponse(BaseModel):
    """
    统一响应格式

    Agent响应转换为这个格式，再由渠道适配器转换为各平台格式
    """
    message_id: str = Field(..., description="消息唯一ID")
    reply_to: str = Field(..., description="回复的消息ID")
    content: Dict[str, Any] = Field(default_factory=dict, description="响应内容")
    attachments: List[Attachment] = Field(default_factory=list, description="附件列表")
    downloadable_files: List[DownloadableFileInfo] = Field(default_factory=list, description="可下载文件列表")
    timestamp: datetime = Field(default_factory=datetime.now, description="响应时间戳")

    def get_images(self) -> List[Dict[str, Any]]:
        """从 content 取 images 列表（Phase 2 P2.2）。

        Phase 2 不把 images 提升为 UnifiedResponse 顶层字段，而是放在 ``content.images``：
        - 持久化路径直接复用 ``content``（chat_messages.content JSON），无需 DDL 变更
        - 渠道适配器从 ``get_images()`` 取，与 ``text`` / ``downloadable_files`` 同级语义
        - 历史消息无此字段时返回空列表（向后兼容）
        """
        images = self.content.get("images")
        if isinstance(images, list):
            return images
        return []

    def set_images(self, images: List[Dict[str, Any]]) -> None:
        """写入 images 到 content（覆盖式）。"""
        self.content["images"] = list(images or [])

    def add_image(self, image: Dict[str, Any]) -> None:
        """追加单张图片到 content.images（按 file_id 去重）。"""
        if not isinstance(image, dict) or not image.get("file_id"):
            return
        images = self.get_images()
        if not any(img.get("file_id") == image["file_id"] for img in images):
            images.append(image)
        self.set_images(images)
    
    @property
    def text(self) -> str:
        """获取文本内容"""
        return self.content.get("text", "")
    
    @classmethod
    def from_text(
        cls,
        text: str,
        reply_to: str,
        message_id: str = "",
    ) -> "UnifiedResponse":
        """
        从文本创建响应
        
        Args:
            text: 文本内容
            reply_to: 回复的消息ID
            message_id: 消息ID
        
        Returns:
            UnifiedResponse实例
        """
        return cls(
            message_id=message_id or f"resp_{datetime.now().timestamp()}",
            reply_to=reply_to,
            content={"text": text},
        )
