from app.models import BaseModel
from django.db import models

class ZZWQChapter(BaseModel):
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    preset_course = models.ForeignKey('ZZPresetCourse', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)
    subject_id = models.CharField('科目id', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    name = models.CharField('章节标题', max_length=128, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '错题章节表'
        db_table = 'zz_pro_wq_chapter'


class ZZWQKnowledge(BaseModel):
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    chapter = models.ForeignKey('ZZWQChapter', on_delete=models.CASCADE, db_constraint=False)
    subject_id = models.CharField('科目id', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    name = models.CharField('知识点名称', max_length=128, blank=True)
    qgs_knowledge_id = models.IntegerField('关联QGS知识点ID', null=True, blank=True, db_index=True)
    level_one = models.ForeignKey(
        'ZZKnowledgeLevelOne',
        on_delete=models.SET_NULL,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='wq_knowledges',
        verbose_name='一级知识块',
    )
    level_two = models.ForeignKey(
        'ZZKnowledgeLevelTwo',
        on_delete=models.SET_NULL,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='wq_knowledges',
        verbose_name='二级知识块',
    )

    class Meta:
        verbose_name = verbose_name_plural = '错题知识点表'
        db_table = 'zz_pro_wq_knowledge'


class ZZWrongQuestion(BaseModel):
    class Type(models.IntegerChoices):
        SINGLE = 0, '单选题'
        MULTIPLE = 1, '多选题'
        SUBJECTIVE = 2, '主观题'
        FILL_BLANK = 6, '填空题'  # 与 QGSQuestion.Type.FILL_BLANK 对齐

    class Source(models.TextChoices):
        EVIL_CULTIVATION = 'evil_cultivation', '研修中心'
        CLASSROOM = 'classroom', '我的课堂'
        LEARNING_CENTER = 'learning_center', '学习中心'
        ENGLISH_REAL = 'english_real', '英语真题'
        ENGLISH_WAIKAN = 'english_waikan', '英语外刊阅读'
        CHAPTER_TEST = 'chapter_test', '章节刷题'
        INTENSIVE = 'intensive', '强化练习'
        DELIBERATE_PRACTICE = 'deliberate_practice', '刻意练习'
        SIMILAR_QUESTION = 'similar_question', '相似题'
        KNOWLEDGE_BLOCK_PRACTICE = 'knowledge_block_practice', '知识块练习'
        MATH_PRACTICE = 'math_practice', '知识点练习'

        @classmethod
        def english_sources(cls) -> list:
            """英语模块专用错题来源（真题、外刊），不计入通用知识块/刻意练习统计。"""
            return [cls.ENGLISH_REAL, cls.ENGLISH_WAIKAN]

    class DigestStatus(models.TextChoices):
        UNDIGESTED = 'undigested', '未消化'
        DIGESTED = 'digested', '已消化'

    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    chapter = models.ForeignKey(
        'ZZWQChapter',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联章节',
    )
    knowledge = models.ForeignKey(
        'ZZWQKnowledge',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
    )
    subject_id = models.CharField('科目id', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    question_type = models.IntegerField(
        '题型', choices=Type.choices, default=Type.SINGLE
    )
    difficulty = models.IntegerField('难度', default=0)
    question_content = models.JSONField('问题内容', null=True)
    user_answer = models.TextField('用户答案', null=True)
    wrong_reason = models.TextField('错误原因', null=True)
    analysis = models.TextField('分析', null=True)
    source_type = models.CharField(
        '来源类型', max_length=32,
        choices=Source.choices, default=Source.EVIL_CULTIVATION
    )
    source_question_id = models.IntegerField('来源题目ID', null=True, blank=True, db_index=True)
    source_task_id = models.IntegerField('来源提取任务ID', null=True, blank=True, db_index=True, default=None)
    source_answer = models.ForeignKey(
        'ZZSCQuestionPracticeAnswer',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        unique=True,
        verbose_name='来源答题记录',
    )
    digest_status = models.CharField(
        '消化状态',
        max_length=16,
        choices=DigestStatus.choices,
        default=DigestStatus.UNDIGESTED,
        db_index=True,
    )
    digested_at = models.DateTimeField('消化时间', null=True, blank=True)
    origin_wrong_question = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='derived_wrong_questions',
        verbose_name='原错题',
    )
    similar_task_id = models.IntegerField(
        '相似题任务ID', null=True, blank=True, db_index=True
    )

    similar_question_no = models.IntegerField('相似题序号', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '错题表'
        db_table = 'zz_pro_wrong_question'
        constraints = [
            models.UniqueConstraint(
                fields=['similar_task_id', 'similar_question_no'],
                name='uniq_zz_wrong_question_similar_task_no',
            ),
        ]

    @property
    def question_content_dict(self) -> dict:
        return self.question_content or {}

    @classmethod
    def exclude_similar(cls, queryset):
        """列表与重刷口径：排除由相似题生成的归档行（相似题只在原题右栏展示）。"""
        return queryset.exclude(source_type=cls.Source.SIMILAR_QUESTION)
