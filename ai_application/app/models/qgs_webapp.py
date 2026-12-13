"""
# 本模块定义了 命题系统-web应用 相关的数据模型
# 创建时间：2025-10-29
"""

from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from ._base import BaseModel
from ..api.api_dto.chapter_test import FormatQuestionContentDto
from app.constants.common import QGSQuestionSource


class QGSSubject(BaseModel):
    help_text = '命题系统-学科表'

    class Status(models.TextChoices):
        INIT = 'init'

    subject_id = models.CharField('学科id', max_length=64)
    subject_name = models.CharField('学科名称', max_length=32)
    creator_user_id = models.CharField('创建人id', max_length=32, null=True)
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.INIT)
    stat_data = models.JSONField('统计数据', null=True)

    class Meta:
        db_table = 'ai_qgs_app_subject'


class QGSTextbook(BaseModel):
    help_text = '命题系统-教材表'

    class Status(models.TextChoices):
        INIT = 'upload'
        PARSING = 'parse_ing'
        PARSE_OVER = 'parse_over'
        PARSE_FAILED = 'parse_failed'
        EXTRACTION_ING = 'extraction_ing'
        EXTRACTION_OVER = 'extraction_over'
        EXTRACTION_FAILED = 'extraction_failed'
        FAILED = 'failed'
        SUBJECT_MISMATCH = 'subject_mismatch'

    subject = models.ForeignKey(QGSSubject, related_name='textbook_list', db_constraint=False, on_delete=models.CASCADE)
    core_course_code = models.CharField('核心课code', max_length=32)
    is_overwritten = models.BooleanField('是否被覆盖', default=False)
    name = models.CharField('教材名称', max_length=255)
    url = models.CharField('url', max_length=255)
    size = models.IntegerField('文件大小', default=0)
    poster_user_id = models.CharField('上传者id', max_length=32, null=True)
    version = models.IntegerField('构建版本号', default=1)
    kp_count = models.IntegerField('知识点数量', default=0)
    upload_success_time = models.DateTimeField('上传成功时间', null=True)
    parse_success_time = models.DateTimeField('解析成功时间', null=True)
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.INIT)
    remark = models.TextField('备注', null=True)

    class Meta:
        db_table = 'ai_qgs_app_textbook'


class QGSTextbookChapter(BaseModel):
    help_text = '命题系统-教材章节表'

    class Status(models.TextChoices):
        PENDING = 'pending'
        EXTRACTION_ING = 'extraction_ing'
        EXTRACTION_OVER = 'extraction_over'
        CHECK_OVER = 'check_over'
        FAILED = 'failed'

    subject = models.ForeignKey(QGSSubject, related_name='chapter_list', db_constraint=False, on_delete=models.CASCADE)
    textbook = models.ForeignKey(QGSTextbook, related_name='chapter_list', db_constraint=False, on_delete=models.CASCADE)
    core_course_code = models.CharField('核心课code', max_length=32)
    no = models.PositiveIntegerField('章节编号', default=1)
    name = models.CharField('章节名称', max_length=64)
    content = models.TextField('章节内容', null=True)
    task_id = models.CharField('任务id', max_length=64, null=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PENDING)
    remark = models.TextField('备注', null=True)
    kp_count = models.IntegerField('知识点数量', default=0)
    question_count = models.IntegerField('题目数量', default=0)
    extraction_start_at = models.DateTimeField('知识点提取开始时间', null=True)
    extraction_fail_reason = models.TextField('失败原因', null=True)
    extraction_success_time = models.DateTimeField('知识点提取完成时间', null=True)
    check_success_time = models.DateTimeField('知识点审核完成时间', null=True)
    extraction_tokens = models.IntegerField('知识点提取消耗tokens', default=0)
    message_id = models.CharField('消息id', max_length=100, null=True, blank=True)

    class Meta:
        verbose_name = '命题系统-教材章节表'
        db_table = 'ai_qgs_app_textbook_chapter'


class QGSTextbookChapterKnowledge(BaseModel):
    help_text = '命题系统-知识点表'

    class GenQuestionStatus(models.IntegerChoices):
        NOT_START = 1, '未开始'
        GEN_ING = 2, '开始生成题目'
        GEN_END = 3, '完成生成题目'
        VALID_ING = 4, '开始校验题目'
        VALID_END = 5, '完成校验题目'
        FINISHED = 6, '结束'

    subject = models.ForeignKey(QGSSubject, related_name='knowledge_list', db_constraint=False, on_delete=models.CASCADE)
    textbook = models.ForeignKey(QGSTextbook, related_name='knowledge_list', db_constraint=False, on_delete=models.CASCADE)
    chapter = models.ForeignKey(QGSTextbookChapter, related_name='knowledge_list', db_constraint=False, on_delete=models.CASCADE)
    core_course_code = models.CharField('核心课code', max_length=32)
    name = models.CharField('知识点名称', max_length=128)
    analysis = models.TextField('解析', null=True)
    question_count = models.IntegerField('题目数量', default=0)
    gen_question_status = models.IntegerField(
        '命题状态', choices=GenQuestionStatus.choices, default=0)
    # 考研数学扩充字段（可空，不影响既有 408 等数据）
    common_question_types = models.TextField('常考题型', null=True, blank=True)
    exam_frequency = models.CharField(
        '考频', max_length=16, null=True, blank=True,
        help_text='high/medium/low',
    )
    difficulty = models.PositiveSmallIntegerField(
        '难度', null=True, blank=True, help_text='1/2/3',
    )
    paper_scopes = models.JSONField(
        '考察科目范围', null=True, blank=True,
        help_text='如 ["数一","数二","数三"]',
    )
    section_name = models.CharField(
        '小节名称', max_length=128, null=True, blank=True,
        help_text='对应 MD #### 标题',
    )

    class Meta:
        verbose_name = '命题系统-知识点表'
        db_table = 'ai_qgs_app_knowledge'


class QGSKnowledgeBlock(BaseModel):
    """408 知识点对应的大块层级及占比。"""

    course = models.ForeignKey(
        'zhizhou_pro.ColearnCourse',
        on_delete=models.PROTECT,
        db_constraint=False,
        null=True,
        blank=True,
        related_name='knowledge_blocks',
        verbose_name='课程',
    )
    knowledge = models.ForeignKey(
        QGSTextbookChapterKnowledge,
        on_delete=models.PROTECT,
        db_constraint=False,
        related_name='knowledge_blocks',
        verbose_name='知识点',
    )
    core_course_code = models.CharField('核心课code', max_length=32)
    knowledge_point_name = models.CharField('知识点名称', max_length=128)
    level_one_name = models.CharField('一级知识块名称', max_length=128)
    level_one_ratio = models.DecimalField(
        '一级知识块占比', max_digits=8, decimal_places=6,
    )
    level_two_name = models.CharField('二级知识块名称', max_length=128)
    level_two_ratio = models.DecimalField(
        '二级知识块占比', max_digits=8, decimal_places=6,
    )
    exam_question_count = models.PositiveIntegerField('真题考查次数', default=0)
    qa_question_count = models.PositiveIntegerField('问答涉及次数', default=0)
    exam_weight = models.PositiveSmallIntegerField(
        '考试权重', null=True, blank=True, help_text='1-5，NULL 表示尚未同步',
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    prerequisite_knowledge_ids = models.JSONField(
        '前置依赖知识点ID列表', default=list, blank=True,
        help_text='存储前置知识点在本表对应记录上的 knowledge_id 值',
    )
    sort_order = models.PositiveIntegerField('排序', default=0)

    class Meta:
        verbose_name = '408知识点大块映射'
        db_table = 'ai_qgs_app_knowledge_block'
        constraints = [
            models.UniqueConstraint(
                fields=('core_course_code', 'sort_order'),
                name='uniq_qgs_knowledge_block_course_order',
            ),
        ]
        indexes = [
            models.Index(
                fields=('core_course_code', 'level_one_name', 'level_two_name'),
                name='idx_qgs_kb_course_levels',
            ),
        ]


class QGSQuestion(BaseModel):
    help_text = '命题系统-题目表'

    class Type(models.IntegerChoices):
        SINGLE = 0, '单选题'
        MULTIPLE = 1, '多选题'
        SUBJECTIVE = 2, '主观题'
        MATERIAL = 3, '材料题'
        SHARE_TITLE = 4, '共享题干题'
        SHARE_OPTION = 5, '共享选项题'
        FILL_BLANK = 6, '填空题'

    class Label(models.TextChoices):
        REMEMBER = 'remember', '记忆'
        UNDERSTAND = 'understand', '理解'
        APPLY = 'apply', '应用'
        ANALYZE = 'analyze', '分析'
        EVALUATE = 'evaluate', '评价'
        CREATE = 'create', '创造'

    subject = models.ForeignKey(QGSSubject, related_name='questions', db_constraint=False, on_delete=models.CASCADE)
    textbook = models.ForeignKey(QGSTextbook, related_name='questions', db_constraint=False, on_delete=models.CASCADE)
    chapter = models.ForeignKey(QGSTextbookChapter, related_name='questions', db_constraint=False, on_delete=models.CASCADE)
    core_course_code = models.CharField('核心课code', max_length=32)
    question_type = models.IntegerField('题目类型', choices=Type.choices, default=Type.SINGLE)
    difficulty = models.IntegerField('难度', default=1)
    question_content = models.TextField('题目内容', null=True)
    question_options = models.JSONField('题目选项', null=True)
    question_choice_answer = models.JSONField('选择题答案', null=True)
    analysis = models.TextField('解析', null=True)
    format_question_content = models.JSONField('格式化题目内容', null=True)
    knowledge_list_new = models.JSONField('知识点列表', null=True)
    needs_manual_review = models.BooleanField('是否需要人工检验', null=True, blank=True)
    alternative_answers = models.CharField('备选答案', max_length=128, null=True, blank=True)
    alternative_analysis = models.TextField('备选解析', null=True, blank=True)
    review_reason = models.TextField('校验原因', null=True, blank=True)
    label = models.CharField('标签', max_length=20, choices=Label.choices, null=True, blank=True)
    strategy = models.ForeignKey(
        'QuestionStrategy', on_delete=models.CASCADE, db_constraint=False, null=True
    )
    old_question_id = models.IntegerField('旧题id', null=True)

    question_source_type = models.IntegerField(
        '题目来源类型',
        choices=QGSQuestionSource.choices,
        default=QGSQuestionSource.KG_MULTI
    )

    related_knowledge_pair = models.ForeignKey(
        'RelatedKnowledgePair',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联知识点对',
        null=True,
    )
    examination_angle = models.ForeignKey(
        'ExaminationAngle',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='考察角度',
        null=True,
    )
    core_knowledge = models.ForeignKey(
        QGSTextbookChapterKnowledge,
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='核心知识点',
        null=True,
    )
    related_exam_question = models.ForeignKey(
        'STQuestion',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联真题',
        null=True,
    )

    related_question_v2 = models.ForeignKey(
        'GeneratedQuestionBankNew',
        on_delete=models.CASCADE,
        db_constraint=False,
        verbose_name='关联题目',
        null=True,
    )

    # 研途数学题导入扩展（均可空，不影响旧题）
    yantu_question_id = models.CharField(
        '研途题目id', max_length=128, null=True, blank=True, unique=True, db_index=True,
    )
    blank_answer = models.TextField('填空题答案', null=True, blank=True)
    stem_image_urls = models.JSONField('题干图片URL列表', null=True, blank=True)
    analysis_image_urls = models.JSONField('解析图片URL列表', null=True, blank=True)
    is_exam = models.BooleanField('是否真题', null=True, blank=True)
    exam_source = models.JSONField('真题来源', null=True, blank=True)
    # 从 exam_source JSON 抽出的查询字段（便于按卷种/年份/题序检索与组卷）
    exam_year = models.IntegerField('真题年份', null=True, blank=True, db_index=True)
    exam_seq = models.IntegerField('真题题序', null=True, blank=True)
    exam_track_id = models.CharField(
        '真题卷种', max_length=32, null=True, blank=True, db_index=True,
        help_text='如 math1 / math2 / math3',
    )
    exam_paper_id = models.CharField(
        '真题试卷ID', max_length=64, null=True, blank=True, db_index=True,
        help_text='如 ep_math2_2005',
    )
    source_meta = models.JSONField(
        '研途来源元数据', null=True, blank=True,
        help_text='book_id/similar/text_origin/primary_unit_id 等',
    )

    class Meta:
        verbose_name = '命题系统-题目表'
        db_table = 'ai_qgs_app_question'

    def get_format_question_content(self) -> FormatQuestionContentDto:
        return FormatQuestionContentDto(
            type=self.question_type,
            title=self.format_question_content.get("title"),
            choices=self.format_question_content.get("choices", []),
            choices_answer=self.format_question_content.get("choices_answer", []),
        )
