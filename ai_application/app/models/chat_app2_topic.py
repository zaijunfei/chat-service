from django.db import models

from ._base import BaseModel


class ChatApp2TopicTag(BaseModel):
    """知舟问答2.0 话题标签（按条打标结果）"""

    TOPIC_SUBJECT_QA = 'subject_qa'
    TOPIC_STUDY_PLAN = 'study_plan'
    TOPIC_COLLEGE_EXAM = 'college_exam'
    TOPIC_RESOURCE = 'resource'
    TOPIC_OTHER = 'other'
    TOPIC_MALICIOUS = 'malicious'
    TOPIC_EXCEPTION_OTHER = 'exception_other'

    VALID_TOPICS = (
        TOPIC_SUBJECT_QA,
        TOPIC_STUDY_PLAN,
        TOPIC_COLLEGE_EXAM,
        TOPIC_RESOURCE,
        TOPIC_OTHER,
    )
    EXCEPTION_TOPICS = (TOPIC_MALICIOUS, TOPIC_EXCEPTION_OTHER)
    TOPIC_CHOICES = (
        (TOPIC_SUBJECT_QA, '学科答疑'),
        (TOPIC_STUDY_PLAN, '备考规划'),
        (TOPIC_COLLEGE_EXAM, '院校与复试'),
        (TOPIC_RESOURCE, '资料与课程'),
        (TOPIC_OTHER, '其他'),
        (TOPIC_MALICIOUS, '恶意攻击'),
        (TOPIC_EXCEPTION_OTHER, '其他异常'),
    )
    TOPIC_LABELS = dict(TOPIC_CHOICES)

    message = models.OneToOneField(
        'Message',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='topic_tag',
        verbose_name='消息',
        null=True,
        blank=True,
    )
    zz_message = models.OneToOneField(
        'zhizhou_pro.ZZMessage',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='topic_tag',
        verbose_name='CoLearn消息',
        null=True,
        blank=True,
    )
    message_no = models.CharField('消息编号', max_length=36, db_index=True)
    req_user_id = models.CharField('用户ID', max_length=100, blank=True, default='', db_index=True)
    platform = models.CharField('平台场景', max_length=64, db_index=True)
    scene_type = models.CharField('场景', max_length=32, blank=True, default='')
    topic = models.CharField('话题类型', max_length=32, choices=TOPIC_CHOICES, db_index=True)
    is_exception = models.BooleanField('是否异常类', default=False, db_index=True)
    tagged_at = models.DateTimeField('打标时间', auto_now=True)
    source = models.CharField('打标来源', max_length=16, default='rule')  # rule / llm

    class Meta:
        db_table = 'ai_chat_app2_topic_tag'
        verbose_name = verbose_name_plural = '知舟问答2.0话题标签'
        indexes = [
            models.Index(fields=['platform', 'add_time']),
            models.Index(fields=['platform', 'topic', 'add_time']),
            models.Index(fields=['req_user_id', 'add_time']),
        ]
