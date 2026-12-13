from django.db import models

from ._base import BaseModel


class Label(models.TextChoices):
    REMEMBER = 'remember', '记忆'
    UNDERSTAND = 'understand', '理解'
    APPLY = 'apply', '应用'
    ANALYZE = 'analyze', '分析'
    EVALUATE = 'evaluate', '评价'
    CREATE = 'create', '创造'


class Textbook(BaseModel):
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    textbook_id = models.CharField('教材id', max_length=128)
    textbook_name = models.CharField('教材名称', max_length=128)

    class Meta:
        verbose_name = '命题系统-教材表'
        db_table = 'ai_textbook'
        unique_together = [["subject_id", "core_course_code", "textbook_id"]]


class QuestionStrategy(BaseModel):
    class Type(models.IntegerChoices):
        SINGLE = 0, '单选题'
        MULTIPLE = 1, '多选题'
        SUBJECTIVE = 2, '主观题'
        MATERIAL = 3, '材料题'
        SHARE_TITLE = 4, '共享题干题'
        SHARE_OPTION = 5, '共享选项题'
        FILL_BLANK = 6, '填空题'

    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    question_type = models.IntegerField('题目类型', choices=Type.choices, default=Type.SINGLE)
    difficulty = models.IntegerField('难度', default=0)
    strategy_name = models.CharField('策略名称', max_length=32)
    strategy_description = models.TextField('策略描述', null=True)
    strategy_keywords = models.JSONField('知识点列表', null=True)
    label = models.CharField('标签', max_length=20, choices=Label.choices, null=True, blank=True)

    class Meta:
        verbose_name = '命题系统-命题策略表'
        db_table = 'ai_generated_question_strategy'


class ExtractKnowledge(BaseModel):
    textbook = models.ForeignKey(
        Textbook,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='knowledge_list',
        verbose_name='关联教材',
        default=1
    )
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    name = models.CharField('知识点名称', max_length=128)
    chapter = models.CharField('章节编号', max_length=32,default='未知')
    chapter_name = models.CharField('章节名称', max_length=64, null=True, blank=True)

    class Meta:
        verbose_name = '命题系统-知识点表'
        db_table = 'ai_extract_knowledge'
        unique_together = [["name", "chapter", "textbook"]]
