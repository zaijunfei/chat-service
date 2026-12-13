from django.db import models
from app.models import BaseModel


class ZZQuestionGenerationBatchTask(BaseModel):
    class Stage(models.TextChoices):
        KNOWLEDGE_EXTRACTION = "knowledge_extraction", "知识点提取"
        STRATEGY_GENERATION = "strategy_generation", "策略生成"
        QUESTION_GENERATION = "question_generation", "题目生成"
        # ANALYSIS_GENERATION = "analysis_generation", "解析生成"

    class Status(models.TextChoices):
        PENDING = "pending", "待执行"
        RUNNING = "running", "执行中"
        PART_SUCCESS = "part_success", "部分成功"
        ALL_SUCCESS = "all_success", "全部成功"
        FAILED = "failed", "整体失败"

    document = models.ForeignKey(
        'ZZCourseDocument',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联课程文档'
    )
    stage = models.CharField(
        max_length=30,
        choices=Stage.choices,
        default=Status.PENDING,
        verbose_name="任务阶段"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, verbose_name="整体状态")
    total_sub_tasks = models.IntegerField(default=0, verbose_name="子任务总数")
    success_sub_tasks = models.IntegerField(default=0, verbose_name="成功子任务数")
    failed_sub_tasks = models.IntegerField(default=0, verbose_name="失败子任务数")
    finish_time = models.DateTimeField(null=True, blank=True, verbose_name="完成时间")
    error_msg = models.TextField(null=True, blank=True, verbose_name="整体错误信息")

    class Meta:
        db_table = "zz_pro_question_generation_batch_task"
        verbose_name = "命题相关批量任务"
        verbose_name_plural = verbose_name
        index_together = [
            ["status"],
            ["document", "status"],
            ["document","stage","status"]
        ]


class ZZQuestionGenerationSingleTask(BaseModel):
    class Stage(models.TextChoices):
        KNOWLEDGE_EXTRACTION = "knowledge_extraction", "知识点提取"
        STRATEGY_GENERATION = "strategy_generation", "策略生成"
        QUESTION_GENERATION = "question_generation", "题目生成"
        # ANALYSIS_GENERATION = "analysis_generation", "解析生成"

    class Status(models.TextChoices):
        PENDING = 'pending', '待执行'
        RUNNING = 'running', '执行中'
        SUCCESS = 'success', '执行成功'
        FAILED = 'failed', '执行失败'

    stage = models.CharField(
        max_length=30,
        choices=Stage.choices,
        verbose_name="子任务阶段"
    )
    document = models.ForeignKey(
        'ZZCourseDocument',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联课程文档'
    )
    batch_task = models.ForeignKey(
        'ZZQuestionGenerationBatchTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        verbose_name='关联批量任务'
    )
    root_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="question_root_task_set",
        db_constraint=False,
        verbose_name='关联章级章节（level=1）'
    )
    target_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="question_target_task_set",
        db_constraint=False,
        verbose_name='关联目标章节（level2/3）'
    )

    version = models.IntegerField('版本号', default=1)
    status = models.CharField(
        '任务状态',
        max_length=32,
        choices=Status.choices,
        default=Status.PENDING
    )
    start_at = models.DateTimeField('开始时间', null=True)
    error_msg = models.TextField('错误信息', null=True, blank=True)
    finish_time = models.DateTimeField('完成时间', null=True)
    is_latest = models.BooleanField('是否最新版本', default=True)

    class Meta:
        verbose_name = verbose_name_plural = '命题生成相关子任务表'
        db_table = 'zz_pro_question_generation_single_task'
        unique_together = ('document', 'target_chapter', 'version','stage')


class ZZCourseDocumentKnowledge(BaseModel):
    class GenStrategyStatus(models.TextChoices):
        PENDING = 'pending', '待执行'
        RUNNING = 'running', '执行中'
        SUCCESS = 'success', '执行成功'
        FAILED = 'failed', '执行失败'

    # 关联关系
    single_task = models.ForeignKey(
        "ZZQuestionGenerationSingleTask",
        on_delete=models.CASCADE,
        related_name="related_knowledges",
        verbose_name="关联单任务"
    )
    document = models.ForeignKey(
        "ZZCourseDocument",
        on_delete=models.CASCADE,
        related_name="document_knowledges",
        verbose_name="所属文档"
    )
    root_chapter = models.ForeignKey(
        "ZZCourseDocumentChapter",
        on_delete=models.CASCADE,
        related_name="root_chapter_knowledges",
        verbose_name="根章节(章/level1)"
    )
    target_chapter = models.ForeignKey(
        "ZZCourseDocumentChapter",
        on_delete=models.CASCADE,
        related_name="target_chapter_knowledges",
        verbose_name="目标章节(节/level2)"
    )

    # 核心内容
    knowledge_name = models.CharField(
        max_length=200,
        verbose_name="知识点名称"
    )
    version = models.IntegerField('版本号', default=1)
    is_latest = models.BooleanField(
        "是否最新版本",
        default=True
    )
    is_core_kp = models.BooleanField(
        "是否核心知识点",
        default=False
    )
    gen_strategy_status = models.CharField(
        '生成策略状态', max_length=100,
        choices=GenStrategyStatus.choices,
        default=GenStrategyStatus.PENDING
    )
    gen_strategy_at = models.DateTimeField('开始生成时间', null=True)
    gen_strategy_finished_time = models.DateTimeField('完成生成时间', null=True)
    gen_strategy_fail_reason = models.TextField('生成失败原因', null=True)

    class Meta:
        db_table = "zz_pro_course_document_knowledge"
        verbose_name = verbose_name_plural = "课程文档知识点"
        indexes = [
            models.Index(fields=["document", "target_chapter"]),
            models.Index(fields=["knowledge_name"]),
            models.Index(fields=["is_latest"]),
        ]
        unique_together = [["target_chapter", "version", "knowledge_name"]]


class ZZCourseDocumentStrategy(BaseModel):
    class GenQuestionStatus(models.TextChoices):
        PENDING = 'pending', '待执行'
        RUNNING = 'running', '执行中'
        SUCCESS = 'success', '执行成功'
        FAILED = 'failed', '执行失败'

    single_task = models.ForeignKey(
        'ZZQuestionGenerationSingleTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联子任务'
    )
    document = models.ForeignKey(
        'ZZCourseDocument',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联课程文档'
    )
    root_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="strategy_root_set",
        db_constraint=False,
        verbose_name='关联章级章节（level=1）'
    )
    target_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="strategy_target_set",
        db_constraint=False,
        verbose_name='关联目标章节（level2/3）'
    )
    knowledge = models.ForeignKey(
        'ZZCourseDocumentKnowledge',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联知识点'
    )
    strategy_title = models.CharField('考察角度标题', max_length=255)
    strategy_description = models.TextField('考察角度描述')
    version = models.IntegerField('版本号', default=1)
    is_latest = models.BooleanField('是否最新版本', default=True)
    gen_question_status = models.CharField(
        '生成策略状态', max_length=100,
        choices=GenQuestionStatus.choices,
        default=GenQuestionStatus.PENDING
    )
    gen_question_at = models.DateTimeField('开始生成时间', null=True)
    gen_question_finished_time = models.DateTimeField('完成生成时间', null=True)
    gen_question_fail_reason = models.TextField('生成失败原因', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '知识点出题策略表'
        db_table = 'zz_pro_course_document_strategy'
        unique_together = ('knowledge', 'version', 'strategy_title', 'target_chapter')


class ZZCourseDocumentQuestion(BaseModel):
    class Type(models.IntegerChoices):
        SINGLE = 0, '单选题'
        MULTIPLE = 1, '多选题'
        SUBJECTIVE = 2, '主观题'

    class SourceType(models.TextChoices):
        AI_GENERATED = 'ai_generated', 'AI生成'
        TEACHER_UPLOADED = 'teacher_uploaded', '老师上传'

    single_task = models.ForeignKey(
        'ZZQuestionGenerationSingleTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联子任务'
    )
    document = models.ForeignKey(
        'ZZCourseDocument',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联课程文档'
    )
    root_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="question_root_set",
        db_constraint=False,
        verbose_name='关联章级章节（level=1）'
    )
    target_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="question_target_set",
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联目标章节（level2/3）'
    )
    knowledge = models.ForeignKey(
        'ZZCourseDocumentKnowledge',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联知识点'
    )
    strategy = models.ForeignKey(
        'ZZCourseDocumentStrategy',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联出题策略'
    )

    break_down_task = models.ForeignKey(
        'ZZTeacherQuestionBreakDownTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联题目分解任务'
    )
    question_type = models.IntegerField('题型', choices=Type.choices, default=Type.SINGLE)

    # 题目核心信息
    difficulty = models.IntegerField('题目难度（1=基础/2=应用/3=综合）', choices=[(1, '基础识记型'), (2, '理解与应用型'), (3, '综合区分型')])
    question_title = models.TextField('题干内容')
    question_choices = models.JSONField('题目选项（数组）', help_text='["选项A内容","选项B内容","选项C内容","选项D内容"]')
    question_answer = models.CharField('正确答案（A/B/C/D）', max_length=1)
    subjective_answer = models.TextField('主观题答案', blank=True, default='')
    question_analysis = models.TextField('题目解析', blank=True, null=True)
    source_type = models.CharField(
        '题目来源',
        max_length=32,
        choices=SourceType.choices,
        default=SourceType.AI_GENERATED,
    )

    version = models.IntegerField('版本号', default=1)
    is_latest = models.BooleanField('是否最新版本', default=True)
    needs_manual_review = models.BooleanField('是否需要人工审核', default=False)
    review_reason = models.CharField('审核不通过原因', max_length=500, blank=True, null=True)

    class Meta:
        verbose_name = verbose_name_plural = '全学科考研题目表'
        db_table = 'zz_pro_course_document_question'


class ZZTeacherQuestionBreakDownTask(BaseModel):
    class Status(models.TextChoices):
        PENDING = 'pending', '待处理'
        SUCCESS = 'success', '处理成功'
        FAILED = 'failed', '处理失败'
        SAVED = 'saved', '已保存'

    teacher = models.ForeignKey(
        'ZZTeacher',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联教师'
    )
    agent_task = models.ForeignKey(
        'ZZAgentTask',
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
        blank=True,
        verbose_name='关联agent任务'
    )
    question_type = models.IntegerField('题型', choices=ZZCourseDocumentQuestion.Type.choices, blank=True, null=True)
    question_text = models.TextField('题目原始文本')
    question_content = models.JSONField('分解后的题目内容', null=True)
    question_analysis = models.TextField('题目解析', blank=True, default='')
    difficulty = models.IntegerField('题目难度（1=基础/2=应用/3=综合）', default=1)
    raw_output = models.TextField('模型原始输出', null=True, blank=True)
    status = models.CharField('处理状态', max_length=32, choices=Status.choices, default=Status.PENDING)
    error_msg = models.TextField('错误信息', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '教师上传题目分解临时表'
        db_table = 'zz_pro_teacher_question_breakdown_task'


class ZZCourseDocumentQuestionPractice(BaseModel):

    user = models.ForeignKey(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联用户'
    )
    knowledge = models.ForeignKey(
        'ZZCourseDocumentKnowledge',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联知识点'
    )
    root_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        related_name="question_practice_root_set",
        db_constraint=False,
        verbose_name='关联章级章节（level=1）'
    )
    target_chapter = models.ForeignKey(
        'ZZCourseDocumentChapter',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联目标章节'
    )
    question_ids = models.JSONField('题目ID列表', null=True)
    is_answered = models.BooleanField('是否已答题', default=False)
    knowledge_round = models.IntegerField('知识点轮次', default=1)
    is_question_ready = models.BooleanField('题目是否已就绪', default=False)
    is_question_enough = models.BooleanField('题目是否足够补题', default=True)
    practice_round = models.IntegerField('练习轮次', default=1)

    class Meta:
        verbose_name = verbose_name_plural = '题目练习记录表'
        db_table = 'zz_pro_course_document_question_practice'


class ZZCourseDocumentQuestionPracticeAnswer(BaseModel):
    practice = models.ForeignKey(
        'ZZCourseDocumentQuestionPractice',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联练习记录'
    )
    question = models.ForeignKey(
        'ZZCourseDocumentQuestion',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联题目'
    )
    user_answer = models.CharField('用户答案', max_length=1)
    answer_status = models.CharField('答题正误状态', max_length=16)

    class Meta:
        verbose_name = verbose_name_plural = '题目练习答案记录表'
        db_table = 'zz_pro_course_document_question_practice_answer'
