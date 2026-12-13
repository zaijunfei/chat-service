from pydantic import Field

from django_ext.base_dto_model import MyBaseModel


class DayiConversationAddDto(MyBaseModel):
    conversation_name: str = Field(default='', description="会话名称")
    is_guihua_chat: bool = Field(default=False, description="是否为规划Chat")
    scene: str = Field(default='', description='会话场景')
    platform: str = Field(default='pc', description='客户端平台：pc/mp')
    scene_info: dict | None = Field(default=None, description='业务场景信息')
    source: str = Field(
        default='',
        description='考研规划来源：yanxiu 研修中心，school_guide 择校指南',
    )


class DayiChatDto(MyBaseModel):
    conversation_id: str = Field(..., description="会话ID")
    query_id: str = Field(default='', description="问题ID")
    query: str = Field(default='', description="提问内容")
    images: list[str] = Field(default=[], description="图片列表")
    intention: str | None = Field(default='', description="意图")
    mode: str = Field(default='', description="模型模式：fast/balanced/flagship，可不传")
    scene_info: dict | None = Field(default=None, description='业务场景信息')
    user_history_data: str | None = Field(default=None, description='用户历史数据或报告正文')
    is_debug: bool = Field(default=False, description='调试问答模式（对齐旧知舟控制台）')
    source: str = Field(
        default='',
        description='考研规划消费来源：yanxiu 研修中心，school_guide 择校指南',
    )
    prepare_id: str = Field(default='', description='拍照学习准备记录ID')


class DayiMessageStopDto(MyBaseModel):
    message_id: str = Field(..., description="消息ID")


class DayiMessageRetryDto(MyBaseModel):
    message_id: str = Field(..., description="消息ID")
    # task_id 可选：客户端未持久化时可不传，服务端按消息反查对应 agent 任务
    task_id: int | None = Field(default=None, description="任务ID")
