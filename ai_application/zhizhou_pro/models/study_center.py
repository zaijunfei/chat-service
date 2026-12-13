from app.models import BaseModel
from django.db import models


class ZZSCVideoQuestionPractice(BaseModel):
    user = models.ForeignKey(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联用户'
    )
    knowledge = models.ForeignKey(
        'app.QGSTextbookChapterKnowledge',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联知识点',
        null=True,
        blank=True,
    )
    preset_knowledge = models.ForeignKey(
        'ZZPresetKnowledgePoint',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联预置知识点（数学视频）',
        null=True,
        blank=True,
    )
    knowledge_source = models.CharField(
        '知识点来源',
        max_length=16,
        default='qgs',
        help_text='qgs=原有题库知识点, preset=预置知识点',
    )
    video = models.ForeignKey(
        'BilibiliVideo',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联视频'
    )
    question_ids = models.JSONField('题目ID列表', null=True)
    is_answered = models.BooleanField('是否已答题', default=False)
    knowledge_round = models.IntegerField('知识点轮次', default=1)
    is_question_ready = models.BooleanField('题目是否已就绪', default=False)
    is_question_enough = models.BooleanField('题目是否足够补题', default=True)
    practice_round = models.IntegerField('练习轮次', default=1)

    class Meta:
        verbose_name = verbose_name_plural = '学习中心题目练习记录表'
        db_table = 'zz_pro_study_center_video_question_practice'


class ZZSCQuestionPracticeAnswer(BaseModel):
    practice = models.ForeignKey(
        'ZZSCVideoQuestionPractice',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联练习记录',
        null=True,
        blank=True,
    )
    english_practice = models.ForeignKey(
        'ZZSCEnglishQuestionPractice',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联练习记录(英语真题)',
        null=True,
        blank=True,
    )
    # 原有（408 用）— nullable
    question = models.ForeignKey(
        'app.QGSQuestion',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联题目(QGS)',
        null=True,
        blank=True,
    )
    # 新增（数学用）
    public_question = models.ForeignKey(
        'ZZPublicCourseQuestion',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联题目(公共课)',
        null=True,
        blank=True,
    )
    # 新增（英语真题用）
    english_question = models.ForeignKey(
        'ZZEnglishQuestion',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联题目(英语真题)',
        null=True,
        blank=True,
    )
    question_source = models.CharField(
        '题目来源', max_length=16, default='qgs',
        help_text='qgs=QGS题库, public=公共课题库, english=英语真题',
    )
    user_answer = models.CharField('用户答案', max_length=1)
    answer_status = models.CharField('答题正误状态', max_length=16)

    class Meta:
        verbose_name = verbose_name_plural = '学习中心题目练习答案记录表'
        db_table = 'zz_pro_study_center_question_practice_answer'


class ZZSCEnglishQuestionPractice(BaseModel):
    user = models.ForeignKey(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联用户'
    )
    passage = models.ForeignKey(
        'ZZEnglishPassage',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联篇章'
    )
    question = models.ForeignKey(
        'ZZEnglishQuestion',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联题目'
    )
    is_answered = models.BooleanField('是否已答题', default=False)
    practice_round = models.IntegerField('练习轮次', default=1)

    class Meta:
        verbose_name = verbose_name_plural = '学习中心英语真题练习记录表'
        db_table = 'zz_pro_study_center_english_question_practice'
