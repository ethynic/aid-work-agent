"""WechatRpaChannel 渠道适配器（薄壳）。

切分口径（设计 §2）：连接器管「微信消息怎么进出」，本适配器管「进来之后怎么处理、
由谁回答、怎么计费」。入站处理在 src/saas/api/wechat_rpa.py（同步收口）+ pipeline.py
（后台判定/回答）；出站不走 send_message 直发，统一写出站队列 wechat_rpa_outbound
由连接器轮询取回（设计 §5.2），send_message 保留契约实现返回 False。
"""

from typing import Any, Dict, List, Optional

from src.channels.base import ChannelAdapter
from src.models.message import ChannelType, UnifiedMessage


class WechatRpaAdapter(ChannelAdapter):
    """微信 RPA 渠道适配器。"""

    def __init__(self, config: Optional[Dict[str, Any]] = None, **kwargs):
        # ChannelAdapter 为 ABC 无 __init__；config 经工厂 kwargs 注入
        self.config = config or {}

    @property
    def channel_type(self) -> str:
        return ChannelType.WECHAT_RPA.value

    def parse_message(self, raw: Dict[str, Any]) -> Optional[UnifiedMessage]:
        """连接器上报的消息已在 API 层组装落库，不走 UnifiedMessage 解析。"""
        return None

    async def send_message(self, response) -> bool:
        """出站统一经 wechat_rpa_outbound 队列（设计 §5.2），不走直发。"""
        return False

    async def get_user_info(self, user_id: str) -> Dict[str, Any]:
        return {"user_id": user_id, "name": user_id}
