"""The four model-facing WeCom operations; native recovery stays internal."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, model_validator
from typing_extensions import TypedDict


from .catalog import agent_tools, get_provider

BUSINESS_TOOLS = frozenset(agent_tools('wecom'))
LEGACY_READ_TOOLS = frozenset(get_provider('wecom')['agent_tool_aliases'])


class SessionInput(BaseModel):
    model_config = {'extra': 'forbid'}
    session: str = Field(..., min_length=1, max_length=2048,
        description='读取结果返回的原会话标识；首次也可用完整会话名。单聊和群均适用，不自行拼目标句柄。')


class AttachmentReadInput(BaseModel):
    model_config = {'extra': 'forbid'}
    message_id: int = Field(..., gt=0, strict=True,
        description='原会话读取返回的附件msg_id，不按文件名猜测。')
    offset: int | None = Field(None, ge=0, strict=True, description='文本附件起始字节；首次省略。')
    max_bytes: int | None = Field(None, ge=1, le=8192, strict=True,
        description='本次最多文本字节，默认4096；按next_offset继续。')


class ReadInput(SessionInput):
    cursor: str | None = Field(None, min_length=1, max_length=16384,
        description='该会话上次返回的增量游标，原样回传；首次省略，历史仅作上下文。'
                    '日期模式返回独立日期游标（wd1.），续页原样回传。')
    limit: int | None = Field(None, ge=1, le=100,
        description='本批最多消息数；has_more时继续读取，未返回的消息不推进。日期模式每页默认100条。')
    attachment: AttachmentReadInput | None = Field(None,
        description='按消息ID展开该条附件，不推进聊天游标；图片交给视觉模型，文本按字节分页。')
    date: str | None = Field(None, pattern=r'^\d{4}-\d{2}-\d{2}$',
        description='日期模式：按业务日读取该会话（YYYY-MM-DD）；只用于稳定session的单会话，'
                    '与attachment分开使用；不传date保持增量含义。')
    timezone: str | None = Field(None, min_length=1, max_length=64,
        description='日期模式IANA时区，缺省Asia/Shanghai；续页省略以继承原范围。')
    include_context: bool | None = Field(None,
        description='日期模式背景：true首次带该日零点前最近100条，与当日消息共同分页；'
                    '首次缺省false，续页省略继承原值。')

    @model_validator(mode='after')
    def _attachment_cursor(self):
        if self.attachment is not None and self.cursor is not None:
            raise ValueError('附件展开与聊天cursor不能同时指定；保留原cursor用于后续聊天增量读取。')
        if self.attachment is not None and self.date is not None:
            raise ValueError('日期模式与附件展开分开使用。')
        if self.date is not None and self.session is not None and not self.session.startswith('ws1.'):
            raise ValueError('日期模式只用于稳定会话标识（ws1.）的单会话读取。')
        return self


MENTIONS_DESCRIPTION = (
    '仅群聊中明确回复或提醒一位或多位成员时使用。把同一群读取到的真实 sender_id 或个人提及 user_id '
    '放入数组，例如 [{"user_id":"123456789"}]，保持 ID 为十进制字符串，不根据昵称猜测。'
    'text 只写正文；普通 @、邮箱和引用保留原样。一般群消息和单聊省略或传空数组。'
    '设备不支持提及时视为本次未发送，提示升级；不得改成纯文本重发同一条。'
)


def _read_mention_user_id(value):
    if int(value) > 0xffffffffffffffff:
        raise ValueError('提及成员 ID 超出范围')
    return value


class WecomMentionInput(TypedDict):
    __pydantic_config__ = {'extra': 'forbid'}
    user_id: Annotated[str, Field(pattern=r'^[1-9][0-9]{0,19}$', strict=True,
        description='从同一目标群读取的成员 ID，使用十进制字符串。'), AfterValidator(_read_mention_user_id)]


class SendInput(SessionInput):
    mentions: list[WecomMentionInput] = Field(default_factory=list, max_length=20, description=MENTIONS_DESCRIPTION)
    text: str = Field(..., min_length=1, max_length=2000, description='本次发送的完整文本。')


class ReadSessionsInput(BaseModel):
    model_config = {'extra': 'forbid'}
    sessions: list[Annotated[str, Field(min_length=1, max_length=2048)]] | None = Field(None, min_length=1, max_length=50,
        description='指定会话标识或完整名称；省略时读取当前任务范围内已同步会话。')
    cursor: str | None = Field(None, min_length=1, max_length=16384,
        description='上次批量读取返回的游标，原样回传；各任务独立保存。')
    limit: int | None = Field(None, ge=1, le=50,
        description='整个响应的消息数预算；has_more时继续排空，再休眠。')


def project_definitions(definitions):
    """Keep old registry entries for frozen calls, without advertising their steps."""
    return [item for item in definitions
            if not item.get('name', '').startswith('wecom_') or item['name'] in BUSINESS_TOOLS]
