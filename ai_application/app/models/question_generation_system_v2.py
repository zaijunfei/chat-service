from django.db import models
from app.models import Textbook, Label, ExtractKnowledge, STQuestion
from ._base import BaseModel
from ..constants.common import QGSQuestionSource


class ExaminationAngleGenerationRecord(BaseModel):
    class Status(models.TextChoices):
        NOT_START = "not_start"
        RUNNING = "running"
        COMPLETED = "completed"
        FAILED = "failed"

    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    qgs_textbook = models.ForeignKey(
        'QGSTextbook', on_delete=models.CASCADE, db_constraint=False)
    qgs_core_knowledge = models.ForeignKey(
        'QGSTextbookChapterKnowledge', on_delete=models.CASCADE, db_constraint=False)
    mode = models.CharField(max_length=32, null=True)
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.NOT_START
    )
    admin_id = models.CharField('管理员用户id', max_length=32, null=True)
    # 是否知识点策略都已命题完成
    is_all_strategy_completed = models.BooleanField('是否知识点策略都已命题完成', default=False)

    class Meta:
        verbose_name = verbose_name_plural = '命题策略生成记录'
        db_table = 'ai_examination_angle_generation_task'


class RelatedKnowledgePair(BaseModel):
    class Mode(models.TextChoices):
        single = 'single', '单知识点'
        multi = 'multi', '融合知识点'

    # ⚠️===== 废弃 =====
    textbook = models.ForeignKey(
        Textbook,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='related_knowledge_pairs',
        verbose_name='关联教材',
        null=True,
    )  # 管理后台不用
    knowledge_id = models.IntegerField('核心知识点id', default=0)  # 管理后台不用
    # ⚠️===== 废弃 =====

    record = models.ForeignKey(
        ExaminationAngleGenerationRecord, on_delete=models.CASCADE, db_constraint=False, null=True
    )

    qgs_textbook = models.ForeignKey(
        'QGSTextbook',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='qgs_related_knowledge_pairs',
        verbose_name='qgs关联教材',
        null=True,
    )
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    # chapter = models.CharField('章节编号', max_length=32, default='未知')
    # chapter_name = models.CharField('章节名称', max_length=64, default='未知')
    qgs_core_knowledge = models.ForeignKey(
        'QGSTextbookChapterKnowledge', on_delete=models.CASCADE, db_constraint=False, null=True)
    core_knowledge_name = models.CharField('核心知识点名称', max_length=100)
    related_knowledge_name = models.CharField('关联知识点名称', max_length=100, null=True)
    # single multi
    mode = models.CharField('模式', max_length=20, choices=Mode.choices, null=True)

    class Meta:
        verbose_name = '关联知识点对'
        verbose_name_plural = '关联知识点对列表'
        db_table = 'ai_generated_related_knowledge'


class ExaminationAngleTaskRecord(BaseModel):
    class Status(models.TextChoices):
        NOT_START = 'not_start'
        RUNNING = 'running'
        COMPLETED = 'completed'
        FAILED = 'failed'

    # ⚠️===== 废弃 =====
    textbook = models.ForeignKey(Textbook, on_delete=models.CASCADE, db_constraint=False,null=True)  # 管理后台不用
    # ⚠️===== 废弃 =====

    related_knowledge = models.ForeignKey(
        RelatedKnowledgePair,
        on_delete=models.CASCADE,
        related_name="angle_tasks",
        db_constraint=False,
    )
    task_id = models.CharField('任务id', max_length=100, default='')
    qgs_textbook = models.ForeignKey(
        'QGSTextbook',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='qgs_angle_tasks',
        verbose_name='qgs关联教材',
        null=True,
    )
    qgs_core_knowledge = models.ForeignKey(
        'QGSTextbookChapterKnowledge', on_delete=models.CASCADE, db_constraint=False, null=True)
    # examination_angle_ids = models.JSONField(
    #     '考察角度ID列表',
    #     default=list,
    #     blank=True,
    #     null=True
    # )
    mode = models.CharField(max_length=32)

    status = models.CharField(max_length=32, choices=Status.choices, default=Status.NOT_START)
    retry_count = models.IntegerField(default=0)

    error_message = models.TextField(null=True, blank=True)

    class Meta:
        verbose_name = '命题系统v2-考察记录任务表'
        db_table = 'ai_examination_angle_task_record'


class ExaminationAngle(BaseModel):
    # ⚠️===== 废弃 =====
    textbook = models.ForeignKey(
        Textbook,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='examination_angles',
        verbose_name='关联教材',
        null=True,
    )  # 管理后台不用
    # ⚠️===== 废弃 =====

    parent_record = models.ForeignKey(
        ExaminationAngleGenerationRecord, on_delete=models.CASCADE, db_constraint=False, null=True
    )
    record = models.ForeignKey(
        ExaminationAngleTaskRecord,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联任务记录',
        null=True
    )
    related_knowledge = models.ForeignKey(
        RelatedKnowledgePair,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='examination_angles',
        verbose_name='关联知识点对',
    )
    qgs_textbook = models.ForeignKey(
        'QGSTextbook',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='qgs_examination_angles',
        verbose_name='qgs关联教材',
        null=True,
    )
    qgs_core_knowledge = models.ForeignKey(
        'QGSTextbookChapterKnowledge', on_delete=models.CASCADE, db_constraint=False, null=True)
    mode = models.CharField('模式', max_length=20, null=True)  # single multi
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    difficulty = models.IntegerField('难度', default=0)
    angle_content = models.TextField('考察角度/方式描述')

    class Meta:
        verbose_name = '考察角度'
        verbose_name_plural = '考察角度列表'
        db_table = 'ai_generated_examination_angles'


class GeneratedQuestionBankNew(BaseModel):
    class Type(models.IntegerChoices):
        SINGLE = 0, '单选题'
        MULTIPLE = 1, '多选题'
        SUBJECTIVE = 2, '主观题'
        MATERIAL = 3, '材料题'
        SHARE_TITLE = 4, '共享题干题'
        SHARE_OPTION = 5, '共享选项题'
        FILL_BLANK = 6, '填空题'

    class Status(models.TextChoices):
        NOT_START = "not_start", "未审核"
        FIRST_AUDITING_RUNNING = "first_auditing_running", "一次审核中"
        FIRST_AUDITING_COMPLETED = "first_auditing_completed", "一次审核通过"
        FIRST_AUDITING_FAILED = "first_auditing_failed", "一次审核不通过"
        SECOND_AUDITING_RUNNING = "second_auditing_running", "二次审核中"
        SECOND_AUDITING_COMPLETED = "second_auditing_completed", "二次审核通过"
        SECOND_AUDITING_FAILED = "second_auditing_failed", "二次审核不通过"

    # ⚠️===== 废弃 =====
    textbook = models.ForeignKey(
        Textbook,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='question_bank_list',
        verbose_name='关联教材',
        null=True,
    )  # 管理后台不用
    core_knowledge = models.ForeignKey(
        ExtractKnowledge,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='generated_questions',
        verbose_name='核心知识点',
        null=True,
    )  # 管理后台不用
    # ⚠️===== 废弃 =====

    qgs_textbook = models.ForeignKey(
        'QGSTextbook',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='qgs_question_bank_list',
        verbose_name='qgs关联教材',
        null=True,
    )

    question_source_type = models.IntegerField(
        '题目来源类型',
        choices=QGSQuestionSource.choices,
        default=QGSQuestionSource.KG_MULTI
    )
    subject_id = models.CharField('学科id', max_length=32)
    core_course_code = models.CharField('核心课code', max_length=32)
    subject_name = models.CharField('学科名称', max_length=32)
    core_course_name = models.CharField('核心课名称', max_length=32)
    # chapter = models.CharField('章节编号', max_length=32, default='未知')
    # chapter_name = models.CharField('章节名称', max_length=64, default='未知')
    question_type = models.IntegerField('题目类型', choices=Type.choices, default=Type.SINGLE)
    question_content = models.TextField('题目内容', null=True)
    difficulty = models.IntegerField('难度', default=0)
    analysis = models.TextField('解析', null=True)
    format_question_content = models.JSONField('格式化题目内容', null=True)
    label = models.CharField('标签', max_length=20, choices=Label.choices, null=True, blank=True)
    knowledge_pair = models.JSONField('考察知识点对', null=True)
    related_knowledge_pair = models.ForeignKey(
        RelatedKnowledgePair,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='generated_questions',
        verbose_name='关联知识点对',
        null=True,
    )

    examination_angle = models.ForeignKey(
        ExaminationAngle,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='generated_questions',
        verbose_name='考察角度',
        null=True,
    )
    qgs_core_knowledge = models.ForeignKey(
        'QGSTextbookChapterKnowledge', on_delete=models.CASCADE, db_constraint=False, null=True)

    related_exam_question = models.ForeignKey(
        STQuestion,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='related_exam_questions',
        verbose_name='关联真题',
        null=True,
    )
    parent_task = models.ForeignKey(
        'UserChooseQuestionGenerationTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name="generated_questions_parent_task",
        verbose_name='父任务',
        null=True,
    )
    task = models.ForeignKey(
        'SingleQuestionGenerationTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name="generated_questions_task",
        verbose_name='任务id',
        null=True,
    )
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.NOT_START)
    errors = models.JSONField(default=list)
    rewrite_type = models.CharField('改写类型', max_length=32, blank=True)  # manual/auto (人工改写/自动改写)
    is_added_to_db = models.BooleanField('是否已添加到目标数据库', default=False)

    class Meta:
        verbose_name = '命题系统-题目表'
        verbose_name_plural = '命题系统-题目表'
        db_table = 'ai_generated_question_bank_new'


class UserChooseQuestionGenerationTask(BaseModel):
    class Status(models.TextChoices):
        NOT_START = "not_start"
        RUNNING = "running"
        COMPLETED = "completed"
        FAILED = "failed"

    class CheckStatus(models.TextChoices):
        UNCHECKED = "unchecked", "未审核"
        CHECKING = "checking", "审核中"
        CHECKED = "checked", "审核完成"

    # ⚠️===== 废弃 =====
    textbook = models.ForeignKey(Textbook, on_delete=models.CASCADE, db_constraint=False, null=True)  # 管理后台不用
    knowledge_id = models.IntegerField(default=0)  # 管理后台不用
    # ⚠️===== 废弃 =====

    subject_id = models.CharField('学科id', max_length=32, blank=True)
    subject_name = models.CharField('学科名称', max_length=32, blank=True)
    core_course_code = models.CharField('核心课code', max_length=32, blank=True)
    core_course_name = models.CharField('核心课名称', max_length=32, blank=True)
    qgs_textbook = models.ForeignKey(
        'QGSTextbook',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='qgs_question_generation_tasks',
        verbose_name='qgs关联教材',
        null=True,
    )
    qgs_knowledge = models.ForeignKey(
        'QGSTextbookChapterKnowledge', on_delete=models.CASCADE, db_constraint=False, null=True)
    examination_angle_ids = models.JSONField('考察角度ID列表', null=True)
    difficulty_distribution = models.JSONField('难度分布', null=True)

    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.NOT_START
    )

    total_tasks = models.IntegerField(default=0)
    finished_tasks = models.IntegerField(default=0)

    error_message = models.TextField(null=True, blank=True)

    check_status = models.CharField(
        max_length=32,
        choices=CheckStatus.choices,
        default=CheckStatus.UNCHECKED
    )
    admin_id = models.CharField('管理员用户id', max_length=32, null=True)

    class Meta:
        verbose_name = '命题系统v2-生成题目父任务表'
        db_table = "ai_user_choose_question_gen_task"


class SingleQuestionGenerationTask(BaseModel):
    class Status(models.TextChoices):
        NOT_START = "not_start"
        RUNNING = "running"
        COMPLETED = "completed"
        FAILED = "failed"

    parent_task = models.ForeignKey(
        UserChooseQuestionGenerationTask,
        on_delete=models.CASCADE,
        related_name="sub_tasks",
        db_constraint=False
    )
    task_id = models.CharField('任务id', max_length=100, default='')
    # angle_id = models.IntegerField()
    angle = models.ForeignKey(
        ExaminationAngle,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='考察角度',
        null=True,
    )
    difficulty = models.IntegerField()
    question_type = models.IntegerField()

    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.NOT_START
    )
    retry_count = models.IntegerField(default=0)
    max_retry = models.IntegerField(default=3)
    error_message = models.TextField(null=True, blank=True)

    raw_result = models.JSONField(
        null=True,
        blank=True
    )

    class Meta:
        verbose_name = '命题系统v2-生成题目任务明细表'
        db_table = "ai_single_question_gen_task"
