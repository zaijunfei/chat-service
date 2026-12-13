from django.db import models

from app.models import BaseModel


class ZZKBPracticeCycle(BaseModel):
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    level_one = models.ForeignKey('ZZKnowledgeLevelOne', on_delete=models.CASCADE, db_constraint=False)
    cycle_no = models.PositiveIntegerField()
    last_round_no = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'zz_pro_kb_practice_cycle'
        constraints = [models.UniqueConstraint(fields=['user', 'level_one', 'cycle_no'], name='uniq_kbp_cycle')]


class ZZKBPracticeRound(BaseModel):
    class Status(models.TextChoices):
        DRAFT = 'draft', '未交卷'
        SUBMITTED = 'submitted', '已交卷'

    class ReportStatus(models.TextChoices):
        NOT_STARTED = 'not_started', '未开始'
        RUNNING = 'running', '执行中'
        COMPLETED = 'completed', '已完成'
        FAILED = 'failed', '失败'

    cycle = models.ForeignKey(ZZKBPracticeCycle, on_delete=models.CASCADE, db_constraint=False)
    round_no = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    subject_id = models.CharField(max_length=128)
    core_course_code = models.CharField(max_length=32)
    level_one_name = models.CharField(max_length=128)
    config_snapshot = models.JSONField(default=dict)
    submitted_at = models.DateTimeField(null=True)
    report_status = models.CharField(max_length=20, choices=ReportStatus.choices, default=ReportStatus.NOT_STARTED)
    report = models.TextField(default='', blank=True)
    report_finish_time = models.DateTimeField(null=True, blank=True)
    report_error_msg = models.TextField(default='', blank=True)
    report_task = models.ForeignKey('ZZAgentTask', on_delete=models.SET_NULL, db_constraint=False, null=True, blank=True)
    report_started_at = models.DateTimeField(null=True, blank=True)
    is_viewed = models.BooleanField('报告是否已查看', default=False)

    class Meta:
        db_table = 'zz_pro_kb_practice_round'
        constraints = [models.UniqueConstraint(fields=['cycle', 'round_no'], name='uniq_kbp_round')]
        indexes = [models.Index(fields=['cycle', 'status'], name='idx_kbp_cycle_status')]


class ZZKBPracticeRoundQuestion(BaseModel):
    round = models.ForeignKey(ZZKBPracticeRound, on_delete=models.CASCADE, db_constraint=False)
    qgs_question_id = models.BigIntegerField(db_index=True)
    qgs_knowledge_id = models.BigIntegerField()
    pool = models.CharField(max_length=4, choices=[('high', '高频'), ('low', '低频')])
    position = models.PositiveSmallIntegerField()
    exam_weight_snapshot = models.PositiveSmallIntegerField()
    # 唯一一份题目内容，既用于原卷展示，也用于服务端判题和错题归档。
    question_snapshot = models.JSONField(default=dict)

    class Meta:
        db_table = 'zz_pro_kb_practice_round_question'
        constraints = [models.UniqueConstraint(fields=['round', 'qgs_question_id'], name='uniq_kbp_round_question'),
                       models.UniqueConstraint(fields=['round', 'position'], name='uniq_kbp_round_position')]
        ordering = ['position']


class ZZKBPracticeAnswer(BaseModel):
    round = models.ForeignKey(ZZKBPracticeRound, on_delete=models.CASCADE, db_constraint=False)
    qgs_question_id = models.BigIntegerField()
    user_answer = models.CharField(max_length=8)
    is_correct = models.BooleanField()

    class Meta:
        db_table = 'zz_pro_kb_practice_answer'
        constraints = [models.UniqueConstraint(fields=['round', 'qgs_question_id'], name='uniq_kbp_answer')]
