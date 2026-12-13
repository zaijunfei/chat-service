from app.models import BaseModel
from django.db import models


class ZZMathQuestionGradeTask(BaseModel):
    """考研数学批改 Open API 异步任务（不绑定 ZZUser）。"""

    class Status(models.TextChoices):
        PENDING = 'pending', '待处理'
        RUNNING = 'running', '处理中'
        SUCCESS = 'success', '成功'
        FAILED = 'failed', '失败'

    class ClientSource(models.TextChoices):
        YT_APP = 'yt_app', '研途 App'
        YT_MP_COLLEGE = 'yt_mp_college', '研途院校小程序'
        COLEARN_PC = 'colearn_pc', 'Colearn用户端'
        COLEARN_MP = 'colearn_mp', '知舟小程序端'

    task_id = models.CharField(
        '任务ID', max_length=64, unique=True, db_index=True,
        help_text='Open API 为 UUID；学习中心刷题批改为 agent_task.id',
    )
    custom_user_id = models.CharField('第三方用户ID', max_length=128, db_index=True)
    client_source = models.CharField(
        '调用端来源',
        max_length=32,
        choices=ClientSource.choices,
        db_index=True,
    )
    is_demo = models.BooleanField(
        '是否灵境数学批改Demo',
        default=False,
        db_index=True,
        help_text='False 为正式/学习中心；True 为灵境数学批改 Demo',
    )
    question_text = models.TextField('题干')
    question_image_urls = models.JSONField(
        '题干图片URL列表',
        default=list,
        blank=True,
        help_text='可选；有图时作为多模态输入传给各 LLM 步',
    )
    answer_text = models.TextField('用户作答', blank=True, default='')
    answer_image_urls = models.JSONField(
        '用户作答图片URL列表',
        default=list,
        blank=True,
        help_text='学习中心刷题批改：用户上传的作答图；Open API 通常为空',
    )

    status = models.CharField(
        '状态',
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    result = models.JSONField(
        '批改结果',
        null=True,
        blank=True,
        help_text='成功时为契约 result 对象；进行中/失败可为 null',
    )
    error_msg = models.TextField('失败说明', blank=True, default='')
    thinking = models.TextField(
        '思考过程',
        blank=True,
        default='',
        help_text='解答步模型返回的 reasoning_content；无思考时为空',
    )

    message_tokens = models.IntegerField('输入tokens', default=0)
    answer_tokens = models.IntegerField('输出tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('总耗时秒', default=0)

    started_at = models.DateTimeField('开始处理时间', null=True, blank=True)
    finished_at = models.DateTimeField('结束时间', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '考研数学批改任务'
        db_table = 'zz_pro_math_question_grade_task'
        indexes = [
            models.Index(
                fields=['custom_user_id', 'client_source', 'task_id'],
                name='idx_zz_mqg_owner_task',
            ),
            models.Index(
                fields=['status', 'add_time'],
                name='idx_zz_mqg_status_time',
            ),
        ]
