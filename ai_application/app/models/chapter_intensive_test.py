from . import QGSTextbookChapterKnowledge, QGSQuestion, QGSTextbookChapter
from ._base import BaseModel
from django.db import models


class IntensivePracticeUserPaper(BaseModel):
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    user_id = models.CharField('用户id', max_length=32, db_index=True)
    chapter = models.ForeignKey(
        QGSTextbookChapter,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='知识点章节_强化试卷',
        null=True,
        blank=True,
    )
    qgs_knowledge = models.ForeignKey(
        QGSTextbookChapterKnowledge,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联知识点_强化试卷',
        null = True,
        blank = True,
    )
    question_ids = models.JSONField('试卷题目ID列表', null=True)
    is_answered = models.BooleanField('是否答过', default=False)

    class Meta:
        verbose_name = verbose_name_plural = '强化练习-用户试卷'
        db_table = 'intensive_practice_user_paper'
        indexes = [
            models.Index(fields=['user_id', 'qgs_knowledge']),
        ]

    def get_question_ids(self) -> list:
        return self.question_ids or []


class IntensivePracticePaperAnswer(BaseModel):
    user_id = models.CharField('用户id', max_length=32, db_index=True)
    paper = models.ForeignKey(
        IntensivePracticeUserPaper,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='所属强化试卷'
    )
    is_finished = models.BooleanField('是否完成', default=False)
    finished_time = models.DateTimeField('完成时间', null=True)
    answered_question_ids = models.JSONField('已答题的题目ID列表', null=True)
    is_update_stat = models.BooleanField('是否更新统计', default=False)
    report_status = models.CharField('答卷报告状态', max_length=16, default='not_start')
    report_retry_count = models.IntegerField('重试次数', default=0)
    report_id = models.CharField('答卷报告id', max_length=32, blank=True, db_index=True)
    report = models.TextField('答卷报告', null=True)
    stage = models.CharField('阶段', max_length=16, default='basic_training')

    class Meta:
        verbose_name = verbose_name_plural = '强化练习-用户答卷'
        db_table = 'intensive_practice_paper_answer'
        indexes = [
            models.Index(fields=['user_id', 'paper', 'is_finished']),
        ]


class IntensivePracticePaperQuestionAnswer(BaseModel):
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    user_id = models.CharField('用户id', max_length=32, db_index=True)
    paper = models.ForeignKey(
        IntensivePracticeUserPaper,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='所属强化试卷'
    )
    qgs_knowledge = models.ForeignKey(
        QGSTextbookChapterKnowledge,
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        verbose_name='关联知识点'
    )
    answer = models.ForeignKey(
        IntensivePracticePaperAnswer,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='所属强化答卷'
    )
    qgs_question = models.ForeignKey(
        QGSQuestion,
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        verbose_name='关联题目'
    )
    answer_status = models.CharField('答题状态', max_length=16, blank=True)  # right/wrong
    choice_answer = models.JSONField('选择题答案', null=True)  # 保留核心字段
    score_rate = models.IntegerField('得分率', default=0)  # 正确100/错误0

    class Meta:
        verbose_name = verbose_name_plural = '强化练习-答卷题目详情'
        db_table = 'intensive_practice_paper_question_answer'
        indexes = [
            models.Index(fields=['user_id', 'qgs_question']),
            models.Index(fields=['user_id', 'qgs_knowledge', 'answer_status']),
        ]
