from app.models import BaseModel
from django.db import models


class ZZDPRound(BaseModel):
    class Status(models.TextChoices):
        DRAFT = 'draft', '未交卷'
        SUBMITTED = 'submitted', '已交卷'
        ABANDONED = 'abandoned', '已放弃'

    class Scene(models.TextChoices):
        PRACTICE = 'practice', '知识点自主练习'
        WRONG_QUESTION_REVIEW = 'wrong_question_review', '错题重刷'
        SIMILAR_QUESTION = 'similar_question', '相似题小轮'
        MATH_PRACTICE = 'math_practice', '学习中心数学刷题'

    class ReportStatus(models.TextChoices):
        NOT_STARTED = 'not_started', '未开始'
        RUNNING = 'running', '生成中'
        COMPLETED = 'completed', '已完成'
        FAILED = 'failed', '失败'

    class ReportStatus(models.TextChoices):
        NOT_STARTED = 'not_started', '未开始'
        RUNNING = 'running', '生成中'
        COMPLETED = 'completed', '已完成'
        FAILED = 'failed', '失败'

    user = models.ForeignKey(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='dp_rounds',
    )
    scene = models.CharField(
        '场景',
        max_length=32,
        choices=Scene.choices,
        default=Scene.PRACTICE,
        db_index=True,
    )
    subject_id = models.CharField('科目ID', max_length=128)
    core_course_code = models.CharField('核心课code', max_length=128)
    qgs_knowledge_id = models.IntegerField('QGS知识点ID', db_index=True)
    wq_knowledge_id = models.IntegerField('错题知识点ID', default=0)
    difficulty = models.IntegerField('难度')
    attempt = models.IntegerField('第几次刷', default=1)
    round_no = models.IntegerField('本轮序号', default=1)
    question_ids = models.JSONField('题目ID列表', default=list)
    # 数学刷题：本轮已提交的题型列表，存 QGS question_type：0 单选 / 2 主观 / 6 填空
    submitted_types = models.JSONField('已提交题型', default=list, blank=True)
    status = models.CharField(
        '状态',
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    submitted_at = models.DateTimeField('交卷时间', null=True, blank=True)
    report_status = models.CharField('报告状态', max_length=20, choices=ReportStatus.choices, default=ReportStatus.NOT_STARTED)
    report = models.TextField('练习报告', blank=True, default='')
    report_task = models.ForeignKey('ZZAgentTask', on_delete=models.SET_NULL, db_constraint=False, null=True, blank=True)
    report_started_at = models.DateTimeField('报告开始时间', null=True, blank=True)
    report_finish_time = models.DateTimeField('报告完成时间', null=True, blank=True)
    report_error_msg = models.TextField('报告失败原因', blank=True, default='')
    report_platform = models.CharField('报告请求平台', max_length=16, default='pc')
    is_viewed = models.BooleanField('报告是否已查看', default=False)

    class Meta:
        verbose_name = verbose_name_plural = '刻意练习轮次'
        db_table = 'zz_pro_dp_round'
        indexes = [
            models.Index(
                fields=['user', 'qgs_knowledge_id', 'difficulty', 'attempt', 'status'],
                name='idx_zz_dp_round_practice',
            ),
            models.Index(
                fields=[
                    'user',
                    'scene',
                    'subject_id',
                    'core_course_code',
                    'wq_knowledge_id',
                    'difficulty',
                    'status',
                ],
                name='idx_zz_dp_round_wq_review',
            ),
        ]


class ZZDPAnswer(BaseModel):
    round = models.ForeignKey(
        ZZDPRound,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='answers',
    )
    class GradeStatus(models.TextChoices):
        NONE = '', '无需异步批改'
        PENDING = 'pending', '待批改'
        RUNNING = 'running', '批改中'
        SUCCESS = 'success', '批改成功'
        FAILED = 'failed', '批改失败'

    qgs_question_id = models.IntegerField('QGS题目ID', db_index=True)
    user_answer = models.TextField('用户答案', blank=True, default='')
    user_answer_urls = models.JSONField(
        '用户作答图片URL列表', null=True, blank=True, default=list
    )
    is_correct = models.BooleanField('是否正确', default=False)
    grade_status = models.CharField(
        '批改状态',
        max_length=16,
        choices=GradeStatus.choices,
        default=GradeStatus.NONE,
        blank=True,
        db_index=True,
    )
    score_percent = models.IntegerField('得分率', null=True, blank=True)
    full_solution = models.TextField('批改解答', blank=True, default='')
    grade_error_msg = models.TextField('批改失败说明', blank=True, default='')

    class Meta:
        verbose_name = verbose_name_plural = '刻意练习作答'
        db_table = 'zz_pro_dp_answer'
        constraints = [
            models.UniqueConstraint(
                fields=['round', 'qgs_question_id'],
                name='uniq_zz_dp_answer_round_qid',
            ),
        ]
