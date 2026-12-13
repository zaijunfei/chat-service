from django_ext.base_dto_model import MyBaseModel
from pydantic import Field, ConfigDict

from pydantic import Field


class DYSceneUserAnswerInfoDto(MyBaseModel):
    images: list[str] = Field(default=[])
    text: str = ''


class DYSceneSolveQuestionInfoDto(MyBaseModel):
    answer_id: str | int
    question_id: str | int
    question_kind: str | int
    question_content: str
    user_answer: DYSceneUserAnswerInfoDto = DYSceneUserAnswerInfoDto()


class DYSceneInfoDto(MyBaseModel):
    scene: str = 'normal'  # normal, ai_shuati, solve_question
    shuati_mode: str = ''
    subject_id: str = ''
    answer_id: str = ''
    kp_id: str = ''
    question_id: str = ''
    # 数学刷题等按轮次定位作答时使用
    round_id: str = ''
    model_id: str = ''  # 模型ID，用于动态切换模型
    solve_question_info: DYSceneSolveQuestionInfoDto | None = None
    model_id: str = ''
    reasoning_effort: str = 'medium'

    model_config = ConfigDict(protected_namespaces=())


class ChatHubDto(MyBaseModel):
    query: str = ''
    conversation_id: str = ''
    query_id: str = ''
    images: list[str] | None = None
    intention: str | None = None
    scene: str | None = None
    mode: str = ''
    scene_info: dict | None = None
    user_history_data: str | None = None
    is_debug: bool = False
    source: str = ''
    prepare_id: str = ''


class NoteArchivingDto(MyBaseModel):
    conversation_id: str = ''
    user_id: int | None = None
    subject_id: str
    subject_name:str
    core_course_code: str
    core_course_name: str
    knowledge_name: str
    content: str
    task_id: int
    qgs_knowledge_id: int | None = None
    detail_id: int | None = None
    platform: str = 'pc'
    archive_task_id: int | None = None
    # 归档来源通道：photo=拍照学习（依赖 ZZChatPreparation），mp=小程序提取任务
    archive_channel: str = 'photo'


class WrongQuestionArchivingDto(MyBaseModel):
    conversation_id: str = ''
    user_id: int | None = None
    subject_id: str
    subject_name:str
    core_course_code: str
    core_course_name: str
    knowledge_name: str
    question_content: str
    error_prone_points: str
    user_answer:str | None = None
    qgs_knowledge_id: int | None = None
    source_task_id: int | None = None
    detail_id: int | None = None
    platform: str = 'pc'
    archive_task_id: int | None = None
    # 归档来源通道：photo=拍照学习（依赖 ZZChatPreparation），mp=小程序提取任务
    archive_channel: str = 'photo'
