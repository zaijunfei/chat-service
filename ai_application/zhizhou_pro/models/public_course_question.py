from app.models import BaseModel
from django.db import models

from zhizhou_pro.models.preset import ZZPresetCourse, ZZPresetChapter, ZZPresetKnowledgePoint


class ZZPublicCourseQuestion(BaseModel):
    """公共课题库（考研数学）"""

    course = models.ForeignKey(
        ZZPresetCourse,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='public_questions',
        verbose_name='关联学科'
    )
    chapter = models.ForeignKey(
        ZZPresetChapter,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='public_questions',
        verbose_name='关联章节',
        null=True, blank=True
    )
    knowledge_point = models.ForeignKey(
        ZZPresetKnowledgePoint,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='public_questions',
        verbose_name='关联知识点'
    )
    difficulty = models.IntegerField('难度（1基础/2中等/3拔高）', default=1)
    question_type = models.IntegerField('题目类型（0=单选）', default=0)
    question_content = models.TextField('题干', null=True, blank=True)
    question_options = models.JSONField('选项', null=True, blank=True)
    question_choice_answer = models.JSONField('选择题答案', null=True, blank=True)
    analysis = models.TextField('解析', null=True, blank=True)
    format_question_content = models.JSONField('格式化题目内容', null=True)
    needs_manual_review = models.BooleanField('是否需要人工校验', default=False)
    review_reason = models.TextField('校验原因', null=True, blank=True)
    qgs_question_id = models.IntegerField('关联QGS题目ID', null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = verbose_name_plural = '公共课题库'
        db_table = 'zz_pro_public_course_question'

    def __str__(self):
        return f'{self.course}/{self.knowledge_point.name}/{self.question_content[:30] if self.question_content else ""}'
