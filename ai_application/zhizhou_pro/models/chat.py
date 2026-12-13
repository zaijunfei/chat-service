from app.models import BaseModel
from django.db import models

from zhizhou_pro.constants.platform import ClientPlatform


class ZZConversation(BaseModel):
    class Scene(models.TextChoices):
        NORMAL = 'normal', '研修中心'
        MP = 'mp', '小程序'
        CLASSROOM = 'classroom', '我的课堂'
        STUDY_CENTER = 'study_center', '学习中心'
        OPENCLAW_GUIHUA_CHAT = 'openclaw_guihua_chat', '考研规划 Chat'
        MP_QA = 'mp_qa', '小程序问答'
        MP_SHUATI_QA = 'mp_shuati_qa', '小程序刷题问答'
        MP_PHOTO_STUDY = 'mp_photo_study', '小程序拍照学习'

    class SceneResourceType(models.TextChoices):
        VIDEO = 'video', '学习中心视频'
        ENGLISH_REAL_QUESTION = 'english_real_question', '学习中心英语真题'
        COURSE = 'course', '我的课堂课程'
        STUDY_CENTER_MAIC_COURSE = 'study_center_maic_course', '学习中心maic课程'

    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    conversation_no = models.CharField('会话标识', max_length=128, unique=True)
    conversation_name = models.CharField('会话名称', max_length=128, blank=True)
    status = models.CharField('会话状态', max_length=32, blank=True)
    scene = models.CharField(
        '场景', max_length=32, blank=True, choices=Scene.choices,
    )
    scene_info = models.JSONField('业务场景', null=True)
    subject = models.CharField('学科', max_length=32, blank=True)
    from_biz_id = models.CharField('来源业务id', max_length=32, blank=True)
    scene_resource_type = models.CharField(
        '场景资源类型', max_length=32, blank=True,
        choices=SceneResourceType.choices,
    )
    scene_resource_code = models.CharField('场景资源标识', max_length=128, blank=True)
    platform = models.CharField(
        '平台', max_length=16, choices=ClientPlatform.choices,
        default=ClientPlatform.PC,
    )

    class Meta:
        verbose_name = verbose_name_plural = '会话表'
        db_table = 'zz_pro_conversation'


class Intention(models.TextChoices):
    not_process = ('not_process', '未处理')
    qa = ('qa', '答疑')
    wrong_question = ('wrong_question', '错题')
    note = ('note', '笔记')
    qa_summary = ('qa_summary', '答疑总结')
    openclaw_guihua_chat = ('openclaw_guihua_chat', '考研规划Chat')


class ZZMessage(BaseModel):
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    conversation = models.ForeignKey('ZZConversation', on_delete=models.CASCADE, db_constraint=False)
    message_no = models.CharField('消息标识', max_length=128, unique=True)
    query = models.TextField('用户输入', null=True)
    file_objs = models.JSONField('文件对象', null=True)
    image_text = models.TextField('图片内容', null=True)
    inputs = models.JSONField('表单参数', null=True)
    subject = models.CharField('学科', max_length=32, blank=True)
    from_biz_id = models.CharField('来源业务id', max_length=32, blank=True)
    thinking = models.TextField('思考内容', null=True)
    answer = models.TextField('回答', null=True)
    # not_answered, normal, error, replaced, token_exceed
    status = models.CharField('消息状态', max_length=32, default='not_answered')
    intention = models.CharField(
        '意图', max_length=32,
        choices=Intention.choices, default=Intention.not_process)
    # normal(研修中心), classroom(我的课堂)
    scene = models.CharField('场景', max_length=32, blank=True)
    is_stopped = models.BooleanField('是否中止', default=False)
    stopped_by = models.CharField('中止原因', max_length=32, blank=True)
    stop_step_no = models.IntegerField('中止步骤序号', null=True, blank=True)
    error_msg = models.TextField('错误原因', null=True)
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)
    query_id = models.CharField('提问id', max_length=128, blank=True)
    answer_id = models.CharField('回答id', max_length=128, blank=True)
    mode = models.CharField('模型模式', max_length=32, blank=True, null=True)
    model_provider = models.CharField('实际模型提供方', max_length=32, blank=True, null=True)
    model_id = models.CharField('实际模型ID', max_length=128, blank=True, null=True)
    malicious_attack_type = models.IntegerField(
        '恶意攻击类型',
        null=True,
        blank=True,
        choices=[(i, str(i)) for i in range(8)],
    )
    malicious_attack_type_display = models.TextField('恶意攻击类型描述', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '消息表'
        db_table = 'zz_pro_message'

    @property
    def file_objs_list(self) -> list:
        return self.file_objs or []


class ZZMessageRouter(BaseModel):
    class RouteType(models.TextChoices):
        direct = ('direct', '直接选择')
        feature_match = ('feature_match', '强特征匹配')
        keyword_match = ('keyword_match', '弱关键词匹配')
        llm_match = ('llm_match', 'llm意图识别')
        default_qa = ('default_qa', '兜底答疑agent')

    message = models.ForeignKey('ZZMessage', on_delete=models.CASCADE, db_constraint=False)
    route_type = models.CharField('路由类型', max_length=32, choices=RouteType.choices, blank=True)
    route_desc = models.TextField('路由详情', null=True)
    intention = models.CharField(
        '意图', max_length=32,
        choices=Intention.choices, default=Intention.not_process)
    # agent = models.ForeignKey('ZZMessage', on_delete=models.CASCADE, db_constraint=False)

    class Meta:
        verbose_name = verbose_name_plural = '消息路由信息表'
        db_table = 'zz_pro_message_router'


class ZZChatPreparation(BaseModel):
    """小程序拍照学习：一次上传识别及后续业务关联记录。

    识别只做检查与推荐，不创建会话；用户确认 qa / note / wrong_question 后
    再把当前待结算消费单绑定到实际业务消息上。
    """

    class Status(models.TextChoices):
        PENDING = 'pending', '待识别'
        CHECKING = 'checking', '检查中'
        READY = 'ready', '可确认'
        BLOCKED = 'blocked', '已阻断'
        FAILED = 'failed', '失败'

    class Intention(models.TextChoices):
        QA = 'qa', '答疑'
        NOTE = 'note', '整理笔记'
        WRONG_QUESTION = 'wrong_question', '收录错题'

    class DispatchStatus(models.TextChoices):
        NOT_DISPATCHED = 'not_dispatched', '未派发'
        DISPATCHED = 'dispatched', '已派发'
        FAILED = 'failed', '派发失败'

    prepare_no = models.CharField('准备记录标识', max_length=64, unique=True)
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    platform = models.CharField(
        '客户端平台', max_length=16, choices=ClientPlatform.choices,
        default=ClientPlatform.MP,
    )
    query = models.TextField('用户输入', null=True)
    images = models.JSONField('原图列表', null=True)
    input_hash = models.CharField('输入摘要', max_length=64, blank=True)
    image_text = models.TextField('OCR识别文字', null=True)
    status = models.CharField(
        '准备状态', max_length=16, choices=Status.choices, default=Status.PENDING,
    )
    recommended_intention = models.CharField(
        '推荐学习方式', max_length=32, choices=Intention.choices, blank=True,
    )
    route_type = models.CharField('推荐路由类型', max_length=32, blank=True)
    check_results = models.JSONField('检查结果', null=True)
    analysis_trace = models.JSONField('识别过程', null=True)
    consumption = models.ForeignKey(
        'ZZEnergyConsumption', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+', verbose_name='识别阶段消费单',
    )
    conversation = models.ForeignKey(
        'ZZConversation', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+', verbose_name='业务会话',
    )
    message = models.ForeignKey(
        'ZZMessage', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+', verbose_name='业务消息',
    )
    agent_task = models.ForeignKey(
        'ZZAgentTask', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+', verbose_name='提炼任务',
    )
    confirmed_intention = models.CharField(
        '最终学习方式', max_length=32, choices=Intention.choices, blank=True,
    )
    confirmed_mode = models.CharField('最终模式', max_length=32, blank=True)
    confirmed_at = models.DateTimeField('确认时间', null=True, blank=True)
    dispatch_status = models.CharField(
        '任务派发状态', max_length=16, choices=DispatchStatus.choices,
        default=DispatchStatus.NOT_DISPATCHED,
    )
    error_code = models.CharField('错误码', max_length=64, blank=True)
    error_message = models.TextField('错误信息', null=True)
    consumption_closed = models.BooleanField('识别消费单已收口', default=False)

    class Meta:
        verbose_name = verbose_name_plural = '小程序拍照学习准备表'
        db_table = 'zz_pro_chat_preparation'
        indexes = [
            models.Index(fields=['user', '-add_time'], name='idx_chat_prep_user_time'),
            models.Index(fields=['status'], name='idx_chat_prep_status'),
        ]


class ZZMessageQASummary(BaseModel):
    conversation = models.ForeignKey('ZZConversation', on_delete=models.CASCADE, db_constraint=False)
    message_ids = models.JSONField('消息id列表', null=True)
    summary = models.TextField('总结内容', null=True)
    agent_task = models.ForeignKey('ZZAgentTask', on_delete=models.CASCADE, db_constraint=False,null=True)

    class Meta:
        verbose_name = verbose_name_plural = '会话答疑总结'
        db_table = 'zz_pro_message_qa_summary'


class ZZMessageTracing(BaseModel):
    message = models.ForeignKey('ZZMessage', on_delete=models.CASCADE, db_constraint=False)
    tracing_type = models.CharField('类型', max_length=64, blank=True)
    agent_code = models.CharField('agent标识', max_length=128, blank=True)
    agent = models.ForeignKey('ZZAgent', on_delete=models.CASCADE, db_constraint=False, null=True)
    agent_task = models.ForeignKey('ZZAgentTask', on_delete=models.CASCADE, db_constraint=False, null=True)
    query = models.TextField('用户输入', null=True)
    content = models.JSONField('整体输入', null=True)
    thinking = models.TextField('思考内容', null=True)
    answer = models.TextField('回答', null=True)
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)
    model_provider = models.CharField('模型提供方', max_length=32, blank=True)
    model_id = models.CharField('模型名称', max_length=64, blank=True)
    model_params = models.JSONField('模型参数', null=True)

    class Meta:
        verbose_name = verbose_name_plural = 'message内调用记录'
        db_table = 'zz_pro_message_tracing'
