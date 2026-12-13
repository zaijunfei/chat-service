from . import QGSTextbookChapterKnowledge, QGSQuestion
from ._base import BaseModel
from django.db import models

from app.services.chapter_test.constants import ChapterTestStage


class ChapterTestUserPaper(BaseModel):
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    user_id = models.CharField('用户id', max_length=32, db_index=True)
    question_ids = models.JSONField('试卷id', null=True)
    # knowledge = models.ForeignKey(ExtractKnowledge, on_delete=models.CASCADE, db_constraint=False, null=True)
    qgs_knowledge = models.ForeignKey(QGSTextbookChapterKnowledge, on_delete=models.CASCADE, db_constraint=False, null=True)
    is_answered = models.BooleanField('是否答过', default=False)
    round = models.IntegerField('答题轮数', default=1)
    stage = models.CharField(
        max_length=30,
        choices=ChapterTestStage.choices,
        verbose_name="学习阶段",
        default=ChapterTestStage.FIRST_ROUND
    )
    attempt = models.IntegerField(verbose_name="第几次刷该知识点", default=1)
    class Meta:
        verbose_name = verbose_name_plural = '用户试卷'
        db_table = 'chapter_test_user_paper'
        constraints = [
            models.UniqueConstraint(
                fields=['user_id', 'qgs_knowledge', 'round', 'attempt'],
                name='chapter_test_user_paper_user_knowledge_round_attempt_uniq',
            ),
        ]

    def get_question_ids(self) -> list:
        return self.question_ids or []


class ChapterTestPaperAnswer(BaseModel):
    user_id = models.CharField('用户id', max_length=32, db_index=True)
    paper = models.ForeignKey(ChapterTestUserPaper, on_delete=models.CASCADE, db_constraint=False)
    is_finished = models.BooleanField('是否完成', default=False)
    finished_time = models.DateTimeField('完成时间', null=True)
    answered_question_ids = models.JSONField('已答题的题目id列表', null=True)
    is_update_stat = models.BooleanField('是否更新统计', default=False)

    # not_start ing success fail
    report_status = models.CharField('答卷报告状态', max_length=16, default='not_start')
    report_retry_count = models.IntegerField('重试次数', default=0)
    report_params = models.JSONField('答卷报告参数', null=True)
    report = models.TextField('答卷报告', null=True)
    report_id = models.CharField('答卷报告id', max_length=32, blank=True, db_index=True)
    round = models.IntegerField('答题轮数', default=1)
    stop_training = models.BooleanField('是否停止训练', default=False)
    attempt = models.IntegerField(verbose_name="第几次刷该知识点", default=1)
    class Meta:
        verbose_name = verbose_name_plural = '用户答卷'
        db_table = 'chapter_test_paper_answer'


class ChapterTestPaperQuestionAnswer(BaseModel):
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    user_id = models.CharField('用户id', max_length=32, db_index=True)
    paper = models.ForeignKey(ChapterTestUserPaper, on_delete=models.CASCADE, db_constraint=False)
    # knowledge = models.ForeignKey(ExtractKnowledge, on_delete=models.CASCADE, db_constraint=False, null=True)
    qgs_knowledge = models.ForeignKey(QGSTextbookChapterKnowledge, on_delete=models.CASCADE, db_constraint=False, null=True)
    answer = models.ForeignKey(ChapterTestPaperAnswer, on_delete=models.CASCADE, db_constraint=False)
    # question = models.ForeignKey(GeneratedQuestion, on_delete=models.CASCADE, db_constraint=False, null=True)
    qgs_question = models.ForeignKey(QGSQuestion, on_delete=models.CASCADE, db_constraint=False, null=True)
    # order = models.IntegerField('做题顺序', default=0)  # 新增
    # right, wrong,
    answer_status = models.CharField('答题状态', max_length=16, blank=True)
    choice_answer = models.JSONField('选择题答案', null=True)
    # 得分率：正确100；错误0
    score_rate = models.IntegerField('得分率', default=0)
    # not_start ing success fail
    report_status = models.CharField('报告状态', max_length=16, default='not_start')
    report_retry_count = models.IntegerField('重试次数', default=0)
    report = models.TextField('答题报告', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '用户答卷问题详情'
        db_table = 'chapter_test_paper_question_answer'
        indexes = [
            models.Index(fields=['user_id', 'qgs_question']),  # NOT EXISTS 会用到
        ]
