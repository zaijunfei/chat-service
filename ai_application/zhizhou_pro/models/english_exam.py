from app.models import BaseModel
from django.db import models


class ZZEnglishPassage(BaseModel):
    """英语真题篇章表"""

    class ExamType(models.TextChoices):
        ENGLISH_ONE = 'english_one', '英语一'
        ENGLISH_TWO = 'english_two', '英语二'
        WAI_KAN = 'waikan', '外刊阅读'

    class SectionType(models.TextChoices):
        READING = 'reading', '阅读理解'
        CLOZE = 'cloze', '完形填空'
        TRANSLATION = 'translation', '翻译'
        NEW_QUESTION = 'new_question', '新题型'

    class AnalysisStatus(models.TextChoices):
        PENDING = 'pending', '待分析'
        RUNNING = 'running', '分析中'
        SUCCESS = 'success', '分析完成'
        FAILED = 'failed', '分析失败'

    year = models.IntegerField('年份')
    exam_type = models.CharField(
        '考试类型',
        max_length=16,
        choices=ExamType.choices,
        default=ExamType.ENGLISH_ONE,
    )
    section_type = models.CharField(
        '题型大类',
        max_length=20,
        choices=SectionType.choices,
        default=SectionType.READING,
    )
    text_no = models.IntegerField('篇章编号')  # 1=Text1, 2=Text2 ...
    genre = models.CharField('文章体裁', max_length=32, blank=True, default='')
    content = models.TextField('原文内容')
    # 外刊/自定义文章来源标题；真题留空
    source_title = models.CharField('原文标题', max_length=255, null=True, blank=True)
    # 文章来源（报刊/刊物名），如「经济学人」；真题留空
    source_name = models.CharField('文章来源', max_length=64, null=True, blank=True)

    # 第一模块：篇章宏观分析（LLM 生成）
    theme_summary = models.TextField('主题概述', null=True, blank=True)
    style_tone = models.TextField('文体基调', null=True, blank=True)
    logic_structure = models.TextField('行文逻辑', null=True, blank=True)
    # 宏观结构与段落主旨 → 从段落表聚合，不单独存
    # 长难句汇总 / 核心词汇 → 从段落表聚合，API 层拼接返回，不单独存

    analysis_status = models.CharField(
        '分析状态',
        max_length=16,
        choices=AnalysisStatus.choices,
        default=AnalysisStatus.PENDING,
    )
    analysis_error_msg = models.TextField('分析错误信息', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '英语真题篇章表'
        db_table = 'zz_pro_english_passage'
        unique_together = [('year', 'exam_type', 'text_no')]

    def __str__(self):
        return f'{self.year}年{self.get_exam_type_display()} Text{self.text_no} {self.title}'


class ZZEnglishPassageParagraph(BaseModel):
    """英语真题段落表（第二模块：段落精讲）"""

    class AnalysisStatus(models.TextChoices):
        PENDING = 'pending', '待分析'
        RUNNING = 'running', '分析中'
        SUCCESS = 'success', '分析完成'
        FAILED = 'failed', '分析失败'

    passage = models.ForeignKey(
        ZZEnglishPassage,
        on_delete=models.CASCADE,
        related_name='paragraphs',
        verbose_name='关联篇章',
    )
    para_no = models.IntegerField('段落编号')  # 1, 2, 3 ...
    content = models.TextField('段落原文')

    # 第二模块：段落精讲（LLM 生成）
    para_summary = models.TextField('段落主旨', null=True, blank=True)
    para_translation = models.TextField('段落翻译', null=True, blank=True)

    # 长难句深度拆解（历史 JSON 字段，新数据见 ZZEnglishLongSentence）
    # 结构示例：
    # [
    #   {
    #     "sentence": "原句",
    #     "grammar_diagram": [...],
    #     "literal_trans": "直译",
    #     "fluent_trans": "通顺译文"
    #   }, ...
    # ]
    long_sentences = models.JSONField('长难句深度拆解', null=True, blank=True)

    # 核心词汇深度讲解
    # 结构示例：
    # [
    #   {
    #     "word": "inexorable",
    #     "pos": "adj.",
    #     "translation": "不可阻挡的，无情的",
    #     "context_meaning": "文中义：不可阻挡地（衰退）",
    #     "collocation": "inexorable decline / inexorable march of time",
    #     "exam_point": "★★★☆☆ 10年Text1, 20年Text3",
    #     "memory_tip": "in(不)+ex(出)+ora(祈祷)+able → 祈祷也改变不了 → 不可阻挡的"
    #   }, ...
    # ]
    core_vocab = models.JSONField('核心词汇深度讲解', null=True, blank=True)

    analysis_status = models.CharField(
        '分析状态',
        max_length=16,
        choices=AnalysisStatus.choices,
        default=AnalysisStatus.PENDING,
    )
    analysis_error_msg = models.TextField('分析错误信息', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '英语真题段落表'
        db_table = 'zz_pro_english_passage_paragraph'
        unique_together = [('passage', 'para_no')]
        ordering = ['para_no']

    def __str__(self):
        return f'{self.passage} / Para{self.para_no}'


class ZZEnglishQuestion(BaseModel):
    """英语真题题目表（第三模块：单题解析）"""

    class QuestionType(models.TextChoices):
        READING = 'reading', '阅读理解'
        CLOZE = 'cloze', '完形填空'
        TRANSLATION = 'translation', '翻译'
        NEW_QUESTION = 'new_question', '新题型'

    class Difficulty(models.IntegerChoices):
        EASY = 1, '基础'
        MEDIUM = 2, '中等'
        HARD = 3, '困难'

    class AnalysisStatus(models.TextChoices):
        PENDING = 'pending', '待分析'
        RUNNING = 'running', '分析中'
        SUCCESS = 'success', '分析完成'
        FAILED = 'failed', '分析失败'

    passage = models.ForeignKey(
        ZZEnglishPassage,
        on_delete=models.CASCADE,
        related_name='questions',
        verbose_name='关联篇章',
    )
    paragraph = models.ForeignKey(
        ZZEnglishPassageParagraph,
        on_delete=models.SET_NULL,
        related_name='questions',
        verbose_name='关联段落（定位段落）',
        null=True,
        blank=True,
    )
    question_no = models.IntegerField('题号')  # 篇章内题号，1-5
    question_type = models.CharField(
        '题目类型',
        max_length=20,
        choices=QuestionType.choices,
        default=QuestionType.READING,
    )
    difficulty = models.IntegerField(
        '难度（1基础/2中等/3困难）',
        choices=Difficulty.choices,
        default=Difficulty.MEDIUM,
        null=True,
        blank=True,
    )

    # 格式化题目内容，结构：
    # {
    #   "title": "题干文本",
    #   "choices": ["选项A内容", "选项B内容", "选项C内容", "选项D内容"],
    #   "choices_answer": ["B"]
    # }
    format_question_content = models.JSONField('格式化题目内容', null=True)

    # 第三模块：单题深度解析（LLM 生成）
    question_type_label = models.CharField('题型类别', max_length=64, null=True, blank=True)
    # 解题思路
    # 结构示例：
    # {
    #   "core_method": "该题型的通用解题策略...",
    #   "mnemonic": "主旨题看首尾，主题句定乾坤。"
    # }
    solving_approach = models.JSONField('解题思路', null=True, blank=True)

    # 定位精析
    # 结构示例：
    # {
    #   "keywords": "第一段首句（主题句）；scope；seriousness",
    #   "logic_chain": "首段首句是全段的主题句（topic sentence）..."
    # }
    location_analysis = models.JSONField('定位精析', null=True, blank=True)

    correct_option_analysis = models.TextField('正确项分析', null=True, blank=True)

    # 干扰项陷阱剖析
    # 结构示例：
    # [
    #   {"option": "A", "trap_type": "反向干扰", "explanation": "与原文完全相反..."},
    #   {"option": "C", "trap_type": "无中生有", "explanation": "原文未提及..."},
    #   {"option": "D", "trap_type": "反向干扰", "explanation": "..."}
    # ]
    distractor_analysis = models.JSONField('干扰项陷阱剖析', null=True, blank=True)

    analysis_status = models.CharField(
        '分析状态',
        max_length=16,
        choices=AnalysisStatus.choices,
        default=AnalysisStatus.PENDING,
    )
    analysis_error_msg = models.TextField('分析错误信息', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '英语真题题目表'
        db_table = 'zz_pro_english_question'
        unique_together = [('passage', 'question_no')]
        ordering = ['question_no']

    def __str__(self):
        return f'{self.passage} / Q{self.question_no}'
