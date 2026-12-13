from decimal import Decimal

from django.db import models

from zhizhou_pro.constants.platform import ClientPlatform

from app.models import BaseModel


class ZZEnergyConfig(BaseModel):
    class Key(models.TextChoices):
        ENERGY_PER_ENERGY_PACK = 'energy_per_energy_pack', '每个能量包包含的能量值'
        TOKENS_PER_ENERGY = 'tokens_per_energy', '每能量值可兑换标称token'
        ENERGY_QUANTUM = 'energy_quantum', '能量值最小精度'
        VIDEO_UNLOCK_PRICE = 'video_unlock_price', '视频解锁能量值价格'

    config_key = models.CharField('配置键', max_length=64, unique=True)
    config_value = models.CharField('配置值', max_length=255)
    is_enabled = models.BooleanField('是否启用', default=True)
    remark = models.CharField('说明', max_length=255, blank=True)

    class Meta:
        db_table = 'zz_pro_energy_config'
        verbose_name = verbose_name_plural = '能量值全局配置表'


class ZZEnergySceneModeConfig(BaseModel):
    class Feature(models.TextChoices):
        QA = 'qa', '答疑'
        WRONG_QUESTION = 'wrong_question', '错题'
        NOTE = 'note', '笔记'
        OPENCLAW_GUIHUA_CHAT = 'openclaw_guihua_chat', 'openclaw考研规划'
        ESSAY_REVIEW = 'essay_review', '作文批改'
        MATH_PRACTICE_GRADE = 'math_practice_grade', '数学刷题批改'
        ENGLISH_LONG_SENTENCE = 'english_long_sentence', '长难句解析'
        INTERNAL = 'internal', '用户端内部调用'

    class Mode(models.TextChoices):
        ECONOMIC = 'economic', '经济版'
        FAST = 'fast', '极速版'
        BALANCED = 'balanced', '均衡版'
        FLAGSHIP = 'flagship', '旗舰版'

    feature_code = models.CharField('场景', max_length=32, choices=Feature.choices)
    mode = models.CharField('模式', max_length=16, choices=Mode.choices)
    is_change = models.BooleanField('是否允许切换模式', default=False)
    is_default = models.BooleanField('是否为场景默认模式', default=False)
    is_enabled = models.BooleanField('是否启用', default=True)

    class Meta:
        db_table = 'zz_pro_energy_scene_mode_config'
        verbose_name = verbose_name_plural = '能量值场景模式配置表'
        constraints = [
            models.UniqueConstraint(
                fields=['feature_code', 'mode'],
                name='uniq_zz_energy_scene_mode',
            ),
        ]


class ZZEnergyModeModelConfig(BaseModel):
    mode = models.CharField(
        '模式', max_length=16, choices=ZZEnergySceneModeConfig.Mode.choices
    )
    model_provider = models.CharField('模型提供方', max_length=32)
    model_id = models.CharField('模型ID', max_length=128)
    model_params = models.JSONField('模型参数', default=dict, blank=True)
    origin_tokens = models.PositiveIntegerField('1能量包可兑换原生token数',default=0)
    token_multiplier = models.DecimalField(
        'token标称系数', max_digits=12, decimal_places=6, default=Decimal('1')
    )
    is_enabled = models.BooleanField('是否启用', default=True)
    speed_description = models.CharField('消耗速度说明', max_length=255, blank=True)

    class Meta:
        db_table = 'zz_pro_energy_mode_model_config'
        verbose_name = verbose_name_plural = '能量值模式模型配置表'
        constraints = [
            models.UniqueConstraint(
                fields=['mode', 'model_provider', 'model_id'],
                name='uniq_zz_energy_mode_model',
            ),
        ]


class ZZEnergyProduct(BaseModel):
    class Source(models.TextChoices):
        COLEARN = 'colearn', 'CoLearn用户端'
        COLEARN_MP = 'colearn_mp', '知舟小程序端'

    class PriceTier(models.TextChoices):
        FREE = 'free', '免费'
        PROMOTIONAL = 'promotional', '活动价'
        SPECIAL = 'special', '特价'
        DISCOUNT = 'discount', '优惠价'
        REGULAR = 'regular', '原价'

    class AudienceType(models.TextChoices):
        ALL = 'all', '全部用户'
        NEW_USER = 'new_user', '新用户'
        EXISTING_USER = 'existing_user', '老用户'

    product_code = models.CharField('商品编码', max_length=64, unique=True)
    product_name = models.CharField('商品名称', max_length=128)
    purchase_source = models.CharField(
        '购买来源', max_length=32, choices=Source.choices
    )
    price_fen = models.PositiveIntegerField('售价（分）')
    original_price_fen = models.PositiveIntegerField('原价（分）', null=True, blank=True)
    base_energy_amount = models.DecimalField('基础能量值', max_digits=14, decimal_places=2, default=Decimal('10.00'))
    gift_energy_amount = models.DecimalField('赠送能量值', max_digits=14, decimal_places=2, default=Decimal('0.00'))
    price_tier = models.CharField('价格等级', max_length=16, choices=PriceTier.choices, default=PriceTier.REGULAR)
    purchase_limit = models.PositiveIntegerField('每用户限购次数', null=True, blank=True)
    single_purchase_limit = models.PositiveIntegerField(
        '单次购买最大数量', null=True, blank=True
    )

    target_audience = models.CharField('适用用户群体', max_length=32, choices=AudienceType.choices, default=AudienceType.ALL,)
    valid_from = models.DateTimeField('有效期开始时间', null=True, blank=True)
    valid_until = models.DateTimeField('有效期结束时间', null=True, blank=True)
    is_enabled = models.BooleanField('是否启用', default=True)

    class Meta:
        db_table = 'zz_pro_energy_product'
        verbose_name = verbose_name_plural = '能量值充值商品表'
        indexes = [
            models.Index(
                fields=['purchase_source', 'is_enabled'],
                name='idx_energy_prod_source_enabled',
            )
        ]


class ZZEnergyConsumption(BaseModel):
    class Status(models.TextChoices):
        PENDING = 'pending', '处理中'
        COMPLETED = 'completed', '已完成'
        FAILED = 'failed', '失败'

    class Feature(models.TextChoices):
        QA = 'qa', '答疑'
        QA_SUMMARY = 'qa_summary', '答疑总结'
        WRONG_QUESTION_EXTRACTION = 'wrong_question_extraction', '错题提取'
        WRONG_QUESTION_ARCHIVING = 'wrong_question_archiving', '错题归档'
        NOTE_EXTRACTION = 'note_extraction', '笔记提取'
        NOTE_ARCHIVING = 'note_archiving', '笔记归档'
        OPENCLAW_GUIHUA_CHAT = 'openclaw_guihua_chat', '考研规划对话'
        TARGET_COLLEGE_EXTRACTION = 'target_college_extraction', '目标院校提取'
        COLEARNMAIC_VIDEO_UNLOCK = 'colearnmaic_video_unlock', 'ColearnMaic视频解锁'
        ESSAY_REVIEW = 'essay_review', '作文批改'
        ESSAY_POLISH_CUSTOM = 'essay_polish_custom', '作文自定义润色'
        ESSAY_CORPUS_ADD = 'essay_corpus_add', '作文语料入库'
        ESSAY_CORPUS_NOTEBOOK = 'essay_corpus_notebook', '作文语料笔记'
        ENGLISH_QA = 'english_qa', '英语答疑'
        SIMILAR_QUESTION = 'similar_question', '相似题生成'
        KP_PRACTICE_REPORT = 'kp_practice_report', '知识点练习报告'
        KB_PRACTICE_REPORT = 'kb_practice_report', '知识块练习报告'
        CLASSROOM_PRACTICE_REPORT = 'classroom_practice_report', '我的课堂练习报告'
        MATH_PRACTICE_GRADE = 'math_practice_grade', '数学刷题批改'
        MATH_PRACTICE_REPORT = 'math_practice_report', '数学刷题报告'
        ENGLISH_LONG_SENTENCE = 'english_long_sentence', '长难句解析'
        ENGLISH_LONG_SENTENCE_TRAINING = 'english_long_sentence_training', '拆句训练生成'
        ENGLISH_LONG_SENTENCE_GRADE = 'english_long_sentence_grade', '拆句训练批改'


    class Type(models.TextChoices):
        MODEL = 'model', '模型Token消费'
        VIDEO = 'video', '视频解锁消费'

    class SceneSubtype(models.TextChoices):
        KNOWLEDGE_REPORT = 'knowledge_report', '知识点报告'
        KNOWLEDGE_POINT_PRACTICE_REPORT = (
            'knowledge_point_practice_report', '知识点刷题报告'
        )
        CONSOLIDATION_PRACTICE = 'consolidation_practice', '巩固练习'
        GENERAL_PRACTICE = 'general_practice', '综合刷'
        GENERAL_PRACTICE_REPORT = 'general_practice_report', '综合刷刷题报告'
        PRACTICE_REPORT = 'practice_report', '章节刷刷题报告'
        CHAPTER_PRACTICE = 'chapter_practice', '章节刷'
        ENGLISH_PRACTICE = 'english_practice', '英语刷题问答'
        KNOWLEDGE_BLOCK_PRACTICE = 'knowledge_block_practice', '知识块练习问答'
        KNOWLEDGE_BLOCK_PRACTICE_REPORT = 'knowledge_block_practice_report', '知识块练习报告问答'
        SCHOOL_GUIDE = 'school_guide', '择校指南'

    user = models.ForeignKey('ZZUser', on_delete=models.PROTECT, db_constraint=False)
    consumption_type = models.CharField(
        '消费类型', max_length=16, choices=Type.choices
    )
    status = models.CharField(
        '消费状态', max_length=16, choices=Status.choices,
        default=Status.COMPLETED,
    )
    feature_code = models.CharField(
        '功能', max_length=32, choices=Feature.choices
    )
    scene = models.CharField('场景', max_length=32, blank=True)
    scene_subtype = models.CharField(
        '业务子场景', max_length=32,
        choices=SceneSubtype.choices, blank=True, db_index=True,
    )
    platform = models.CharField(
        '平台快照', max_length=16, choices=ClientPlatform.choices,
        default=ClientPlatform.PC,
    )
    scene_resource_type = models.CharField('场景资源类型', max_length=32, blank=True)
    scene_resource_code = models.CharField('场景资源标识', max_length=128, blank=True, db_index=True)
    mode = models.CharField('模式', max_length=16, blank=True)
    model_provider = models.CharField('实际模型提供方', max_length=32, blank=True)
    model_id = models.CharField('实际模型ID', max_length=128, blank=True)
    input_tokens = models.PositiveBigIntegerField('输入token', default=0)
    output_tokens = models.PositiveBigIntegerField('输出token', default=0)
    total_tokens = models.PositiveBigIntegerField('总token', default=0)
    standard_tokens = models.PositiveBigIntegerField('标称token', default=0)
    expected_energy = models.DecimalField('应扣能量值', max_digits=14, decimal_places=2, default=Decimal('0.00'))
    actual_energy = models.DecimalField('实扣能量值', max_digits=14, decimal_places=2, default=Decimal('0.00'))
    energy_balance_before = models.DecimalField('消费前能量值快照', max_digits=14, decimal_places=2, default=Decimal('0.00'))
    energy_balance_after = models.DecimalField('消费后能量值快照', max_digits=14, decimal_places=2, default=Decimal('0.00'))
    consumption_amount = models.DecimalField('消费金额', max_digits=14, decimal_places=6, default=Decimal('0.000000'))
    source_type = models.CharField('来源类型', max_length=32, blank=True)
    source_id = models.CharField('来源ID', max_length=128, blank=True, db_index=True)
    openmaic_knowledge_course = models.ForeignKey(
        'openmaic_classroom.OpenMaicKnowledgeVideoBinding',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_constraint=False,
        verbose_name='OpenMaic知识点课程',
    )
    idempotency_key = models.CharField(
        '幂等键', max_length=160, unique=True, null=True, blank=True
    )

    class Meta:
        db_table = 'zz_pro_energy_consumption'
        verbose_name = verbose_name_plural = '能量值消费明细总表'
        indexes = [models.Index(fields=['user', '-add_time'], name='idx_energy_cons_user_time')]


class ZZEnergyConsumptionDetail(BaseModel):
    class Feature(models.TextChoices):
        INTENT_IDENTIFICATION = 'intent_identification', '意图识别'
        WRONG_QUESTION_ARCHIVE_CHAPTER_IDENTIFICATION = 'wrong_question_archive_chapter_identification', '错题归档章节识别'
        WRONG_QUESTION_ARCHIVE_CHAPTER_MATCHING = 'wrong_question_archive_chapter_matching', '错题归档章节匹配'
        WRONG_QUESTION_ARCHIVE_KNOWLEDGE_MATCHING = 'wrong_question_archive_knowledge_matching', '错题归档知识点匹配'
        WRONG_QUESTION_ARCHIVE_QUESTION_STRUCTURIZATION = 'wrong_question_archive_question_structurization', '错题归档题目结构化'
        WRONG_QUESTION_ARCHIVE_CHAPTER_GENERATION = 'wrong_question_archive_chapter_generation', '错题归档章节生成'
        WRONG_QUESTION_ARCHIVE_COURSE_MATCHING = 'wrong_question_archive_course_matching', '错题归档课程匹配'
        WRONG_QUESTION_ARCHIVE_WRONG_REASON_GENERATION = 'wrong_question_archive_wrong_reason_generation', '错题归档错因生成'
        NOTE_ARCHIVE_CHAPTER_IDENTIFICATION = 'note_archive_chapter_identification', '笔记归档章节识别'
        NOTE_ARCHIVE_KNOWLEDGE_MATCHING = 'note_archive_knowledge_matching', '笔记归档知识点匹配'
        NOTE_ARCHIVE_CONTENT_MERGE = 'note_archive_content_merge', '笔记归档内容合并'
        NOTE_ARCHIVE_PARENT_KNOWLEDGE_MATCHING = 'note_archive_parent_knowledge_matching', '笔记归档父知识点匹配'
        NOTE_ARCHIVE_CHILD_KNOWLEDGE_MATCHING = 'note_archive_child_knowledge_matching', '笔记归档子知识点匹配'
        NOTE_ARCHIVE_CHAPTER_GENERATION = 'note_archive_chapter_generation', '笔记归档章节生成'
        TARGET_COLLEGE_EXTRACT = 'target_college_extract', '目标院校专业提取'
        TARGET_COLLEGE_NORMALIZE_SCHOOL = 'target_college_normalize_school', '目标院校名称标准化'
        TARGET_COLLEGE_NORMALIZE_MAJOR = 'target_college_normalize_major', '目标专业名称标准化'
        QA = 'qa', '答疑'
        QA_SUMMARY = 'qa_summary', '答疑总结'
        WRONG_QUESTION_EXTRACTION = 'wrong_question_extraction', '错题提取'
        NOTE_EXTRACTION = 'note_extraction', '笔记提取'
        PRESET_CHAPTER_MATCH = 'preset_chapter_match', '预制章节匹配'
        PRESET_KP_MATCH = 'preset_kp_match', '预制知识点匹配'
        OPENCLAW_GUIHUA_CHAT = 'openclaw_guihua_chat', '考研规划对话'
        COLEARNMAIC_VIDEO_UNLOCK = 'colearnmaic_video_unlock', 'ColearnMaic视频解锁'
        ESSAY_CLASSIFY = 'essay_classify', '作文题目归类'
        ESSAY_SCORING = 'essay_scoring', '作文评分'
        ESSAY_IMPROVEMENT = 'essay_improvement', '作文提分诊断'
        ESSAY_POLISH = 'essay_polish', '作文诊断润色'
        ESSAY_CORPUS_POLISH = 'essay_corpus_polish', '作文语料范文润色'
        ESSAY_POLISH_CUSTOM = 'essay_polish_custom', '作文自定义润色'
        ESSAY_CORPUS_LEMMA_MERGE = 'essay_corpus_lemma_merge', '作文语料归并'
        ESSAY_CORPUS_ENRICH = 'essay_corpus_enrich', '作文语料补全'
        ESSAY_CORPUS_NOTEBOOK = 'essay_corpus_notebook', '作文语料笔记'
        SIMILAR_QUESTION_GENERATION = 'similar_question_generation', '相似题生成'
        DELIBERATE_PRACTICE_REPORT = 'deliberate_practice_report', '刻意练习报告'
        KP_PRACTICE_REPORT = 'kp_practice_report', '知识点练习报告'
        KB_PRACTICE_REPORT = 'kb_practice_report', '知识块练习报告'
        CLASSROOM_PRACTICE_REPORT = 'classroom_practice_report', '我的课堂练习报告'
        MATH_PRACTICE_GRADE = 'math_practice_grade', '数学刷题批改'
        MATH_PRACTICE_REPORT = 'math_practice_report', '数学刷题报告'
        ENGLISH_LONG_SENTENCE_STRUCTURE = 'english_long_sentence_structure', '英语长难句成分拆解'
        ENGLISH_LONG_SENTENCE_GRAMMAR = 'english_long_sentence_grammar', '英语长难句语法逻辑'
        ENGLISH_LONG_SENTENCE_TRAINING = 'english_long_sentence_training', '英语长难句拆句训练'
        ENGLISH_LONG_SENTENCE_GRADE = 'english_long_sentence_grade', '英语长难句拆句批改'

    consumption = models.ForeignKey(
        ZZEnergyConsumption,
        on_delete=models.PROTECT,
        db_constraint=False,
        related_name='consumption_details',
        verbose_name='能量值消费',
    )
    feature_code = models.CharField(
        '功能步骤', max_length=64, choices=Feature.choices
    )
    mode = models.CharField('模式', max_length=16, blank=True)
    model_provider = models.CharField('实际模型提供方', max_length=32, blank=True)
    model_id = models.CharField('实际模型ID', max_length=128, blank=True)
    input_tokens = models.PositiveBigIntegerField('输入token', default=0)
    output_tokens = models.PositiveBigIntegerField('输出token', default=0)
    total_tokens = models.PositiveBigIntegerField('总token', default=0)
    standard_tokens = models.PositiveBigIntegerField('标称token', default=0)

    class Meta:
        db_table = 'zz_pro_energy_consumption_detail'
        verbose_name = verbose_name_plural = '能量值消费明细分表'


class ZZEnergyOrder(BaseModel):
    class PaymentChannel(models.TextChoices):
        WECHAT_NATIVE = 'wechat_pay', '微信支付'
        GIFT = 'gift', '系统赠送'

    class Status(models.TextChoices):
        CREATED = 'created', '待支付'
        PAID = 'paid', '已支付'
        CLOSED = 'closed', '已关闭'
        REFUNDING = 'refunding', '退款中'
        REFUND_FAILED = 'refund_failed', '退款失败'
        PARTIALLY_REFUNDED = 'partially_refunded', '部分退款'
        REFUNDED = 'refunded', '已退款'

    class CloseReason(models.TextChoices):
        WECHAT_PAY = 'wechat_pay', '微信支付失败或超时未支付'
        MULTIPLE_PENDING_PRODUCT = 'multiple_pending_product', '存在多个同产品待支付关闭'

    order_no = models.CharField('订单号', max_length=64, unique=True)
    user = models.ForeignKey('ZZUser', on_delete=models.PROTECT, db_constraint=False)
    product_code = models.CharField('商品编码快照', max_length=64)
    product_name = models.CharField('商品名称快照', max_length=128)
    purchase_source = models.CharField('购买来源快照', max_length=32)
    payment_channel = models.CharField(
        '支付渠道', max_length=32, choices=PaymentChannel.choices
    )
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.CREATED)
    close_reason = models.CharField('账单关闭原因', max_length=32, choices=CloseReason.choices, blank=True)
    wechat_query_attempt = models.PositiveSmallIntegerField('微信查单次数', default=0)
    wechat_next_query_at = models.DateTimeField('微信下次查单时间', null=True, blank=True)
    wechat_last_query_at = models.DateTimeField('微信最近查单时间', null=True, blank=True)
    wechat_last_query_error = models.TextField('微信最近查单或关单异常', blank=True)
    wechat_close_requested_at = models.DateTimeField('微信关单请求时间', null=True, blank=True)
    wechat_close_retry_count = models.PositiveSmallIntegerField('微信关单重试次数', default=0)
    wechat_closed_at = models.DateTimeField('微信关单确认时间', null=True, blank=True)
    price_fen = models.PositiveIntegerField('订单单价（分）')
    purchase_quantity = models.PositiveIntegerField('套餐一次性购买数量', default=1)
    base_energy_amount = models.DecimalField('基础能量值快照', max_digits=14, decimal_places=2, default=Decimal('10.00'))
    gift_energy_amount = models.DecimalField('赠送能量值快照', max_digits=14, decimal_places=2, default=Decimal('0.00'))
    price_tier = models.CharField('价格等级快照', max_length=16, choices=ZZEnergyProduct.PriceTier.choices, default=ZZEnergyProduct.PriceTier.REGULAR)
    paid_amount_fen = models.PositiveIntegerField('实付金额（分）')
    pay_url = models.TextField('支付链接', blank=True)
    wechat_prepay_id = models.CharField('微信预支付会话标识', max_length=128, blank=True, default='')
    payment_expires_at = models.DateTimeField('支付截止时间', null=True, blank=True)
    external_transaction_id = models.CharField(
        '外部支付单号', max_length=128,
        null=True, blank=True, unique=True,
    )
    paid_at = models.DateTimeField('支付时间', null=True, blank=True)

    class Meta:
        db_table = 'zz_pro_recharge_order'
        verbose_name = verbose_name_plural = '充值订单表'
        indexes = [
            models.Index(
                fields=['user', 'status', '-add_time'],
                name='idx_energy_order_user_status',
            )
        ]


class ZZEnergyRefundApplication(BaseModel):
    class Status(models.TextChoices):
        PENDING_REVIEW = 'pending_review', '待审核'
        APPROVED = 'approved', '审核通过'
        REJECTED = 'rejected', '审核驳回'
        REFUNDING = 'refunding', '退款中'
        PARTIALLY_REFUNDED = 'partially_refunded', '部分退款'
        REFUNDED = 'refunded', '已退款'
        FAILED = 'failed', '退款失败'
        WITHDRAWN = 'withdrawn', '撤销退款'

    application_no = models.CharField('退款申请单号', max_length=64, unique=True)
    user = models.ForeignKey('ZZUser', on_delete=models.PROTECT, db_constraint=False)
    recharge_order = models.ForeignKey(
        ZZEnergyOrder, on_delete=models.PROTECT, db_constraint=False, null=True, blank=True,
    )
    status = models.CharField(
        '申请状态', max_length=32, choices=Status.choices,
        default=Status.PENDING_REVIEW,
    )
    refund_reason = models.CharField('退款原因', max_length=255, blank=True)
    is_result_unread = models.BooleanField('退款结果是否未读', default=False)
    reviewer = models.ForeignKey(
        'ZZAdmin', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='energy_refund_applications',
        verbose_name='审核人',
    )
    review_remark = models.CharField('审核意见', max_length=255, blank=True)
    reviewed_at = models.DateTimeField('审核时间', null=True, blank=True)

    class Meta:
        db_table = 'zz_pro_refund_application'
        verbose_name = verbose_name_plural = '退款申请表'
        indexes = [
            models.Index(
                fields=['user', 'status', '-add_time'],
                name='idx_refund_apply_user_status',
            )
        ]


class ZZEnergyRefund(BaseModel):
    class Status(models.TextChoices):
        PROCESSING = 'processing', '退款中'
        SUCCESS = 'success', '退款成功'
        FAILED = 'failed', '退款失败'

    refund_no = models.CharField('退款单号', max_length=64, unique=True)
    recharge_order = models.ForeignKey(
        ZZEnergyOrder, on_delete=models.PROTECT, db_constraint=False
    )
    status = models.CharField('状态', max_length=16, choices=Status.choices, default=Status.PROCESSING)
    refund_amount_fen = models.PositiveIntegerField('退款金额（分）')
    refund_channel = models.CharField('退款渠道', max_length=32)
    external_refund_id = models.CharField(
        '外部退款单号', max_length=128,
        null=True, blank=True, unique=True,
    )
    fail_reason = models.TextField('失败原因', blank=True)
    wechat_accepted_at = models.DateTimeField('微信退款受理时间', null=True, blank=True)
    wechat_submit_retry_count = models.PositiveSmallIntegerField('微信退款申请重试次数', default=0)
    wechat_query_attempt = models.PositiveSmallIntegerField('微信查退款次数', default=0)
    wechat_next_query_at = models.DateTimeField('微信下次查退款时间', null=True, blank=True)
    wechat_last_query_at = models.DateTimeField('微信最近查退款时间', null=True, blank=True)
    wechat_last_query_error = models.TextField('微信最近查退款异常', blank=True)
    requires_manual_review = models.BooleanField('是否需要人工审核', default=False)

    class Meta:
        db_table = 'zz_pro_refund_order'
        verbose_name = verbose_name_plural = '退款订单表'
        indexes = [
            models.Index(
                fields=['recharge_order', 'status'],
                name='idx_energy_refund_order_status',
            )
        ]


class ZZEnergyRefundDetail(BaseModel):
    refund_application = models.ForeignKey(
        ZZEnergyRefundApplication,
        on_delete=models.PROTECT,
        db_constraint=False,
        related_name='refund_details',
        verbose_name='退款申请',
    )
    source_energy_detail = models.ForeignKey(
        'ZZEnergyDetail',
        on_delete=models.PROTECT,
        db_constraint=False,
        related_name='refund_details',
        verbose_name='来源充值能量值明细',
    )
    frozen_energy = models.DecimalField(
        '冻结能量值', max_digits=14, decimal_places=2
    )
    refund_amount_fen = models.PositiveIntegerField('退款金额（分）')
    refund_order = models.OneToOneField(
        ZZEnergyRefund,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        db_constraint=False,
        related_name='refund_detail',
        verbose_name='退款订单',
    )

    class Meta:
        db_table = 'zz_pro_refund_detail'
        verbose_name = verbose_name_plural = '退款详情表'
        indexes = [
            models.Index(
                fields=['refund_application'],
                name='idx_refund_detail_app',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['refund_application', 'source_energy_detail'],
                name='uniq_refund_apply_source_detail',
            ),
        ]


class ZZEnergyDetail(BaseModel):
    class Type(models.TextChoices):
        RECHARGE = 'recharge', '充值'
        GIFT = 'gift', '赠送'
        CONSUMPTION = 'consumption', '消耗'
        REFUND = 'refund', '退款'

    class Status(models.TextChoices):
        EFFECTIVE = 'effective', '已生效'
        REFUND_APPLICATION_FREEZE = 'refund_application_freeze', '退款申请冻结'
        REFUND_APPLICATION_WITHDRAW_UNFREEZE = (
            'refund_application_withdraw', '退款撤回解冻'
        )
        REFUND_REJECTED_UNFREEZE = 'refund_rejected_unfreeze', '退款驳回解冻'
        REFUND_FAILED_UNFREEZE = 'refund_failed_unfreeze', '退款失败解冻'
        REFUND_SUCCESS = 'refund_success', '退款成功'

    user = models.ForeignKey('ZZUser', on_delete=models.PROTECT, db_constraint=False)
    detail_type = models.CharField('明细类型', max_length=16, choices=Type.choices)
    status = models.CharField('状态', max_length=32, choices=Status.choices, default=Status.EFFECTIVE)
    changing_energy = models.DecimalField('能量值变动', max_digits=14, decimal_places=2)
    remaining_energy = models.DecimalField(
        '本次变动后可用能量值余额', max_digits=14,
        decimal_places=2, default=Decimal('0.00'),
    )
    package_remaining_energy = models.DecimalField(
        '套餐能量值余额', max_digits=14, decimal_places=2,
        null=True, blank=True,
    )
    recharge_order = models.ForeignKey(
        ZZEnergyOrder, on_delete=models.PROTECT, null=True, blank=True,
        db_constraint=False, related_name='energy_details',
    )
    refund_detail = models.ForeignKey(
        ZZEnergyRefundDetail, on_delete=models.PROTECT, null=True, blank=True,
        db_constraint=False, related_name='energy_details',
    )
    consumption = models.ForeignKey(
        ZZEnergyConsumption, on_delete=models.PROTECT, null=True, blank=True,
        db_constraint=False, related_name='energy_details',
    )
    remark = models.CharField('说明', max_length=255, blank=True)
    idempotency_key = models.CharField('幂等键', max_length=160, unique=True)

    class Meta:
        db_table = 'zz_pro_energy_detail'
        verbose_name = verbose_name_plural = '能量值明细表'
        indexes = [
            models.Index(
                fields=['user', '-id'],
                name='idx_energy_detail_user_id',
            ),
            models.Index(
                fields=['user', 'detail_type', '-add_time'],
                name='idx_energy_detail_user_type',
            )
        ]
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(
                        detail_type='recharge',
                        recharge_order__isnull=False,
                        refund_detail__isnull=True,
                        consumption__isnull=True,
                    )
                    | models.Q(
                        detail_type='gift',
                        refund_detail__isnull=True,
                        consumption__isnull=True,
                    )
                    | models.Q(
                        detail_type='consumption',
                        recharge_order__isnull=True,
                        refund_detail__isnull=True,
                        consumption__isnull=False,
                    )
                    | models.Q(
                        detail_type='refund',
                        recharge_order__isnull=True,
                        refund_detail__isnull=False,
                        consumption__isnull=True,
                    )
                ),
                name='ck_energy_detail_source',
            ),
        ]


class ZZEnergyDetailAllocation(BaseModel):
    energy_detail = models.ForeignKey(
        ZZEnergyDetail,
        on_delete=models.PROTECT,
        db_constraint=False,
        related_name='source_allocations',
        verbose_name='能量值明细',
    )
    source_energy_detail = models.ForeignKey(
        ZZEnergyDetail,
        on_delete=models.PROTECT,
        db_constraint=False,
        related_name='energy_detail_allocations',
        verbose_name='来源能量值明细',
    )
    changing_energy = models.DecimalField(
        '分摊能量值变动', max_digits=14, decimal_places=2
    )

    class Meta:
        db_table = 'zz_pro_energy_detail_allocation'
        verbose_name = verbose_name_plural = '能量值明细来源分摊表'
        indexes = [
            models.Index(
                fields=['source_energy_detail', '-add_time'],
                name='idx_energy_alloc_source_time',
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['energy_detail', 'source_energy_detail'],
                name='uniq_energy_detail_source_detail',
            ),
        ]


class ZZEnergyBillingStageConfig(BaseModel):
    """按消费功能和业务场景生效的计费开关配置。"""

    class BillingScene(models.TextChoices):
        NORMAL = 'normal', '研修中心'
        CLASSROOM = 'classroom', '我的课堂'
        STUDY_CENTER = 'study_center', '学习中心'
        MP_QA = 'mp_qa', '小程序答疑'
        MP_SHUATI_QA = 'mp_shuati_qa', '小程序刷题答疑'
        ESSAY_REVIEW = 'essay_review', '作文批改'
        SCHOOL_GUIDE = 'school_guide', '择校指南'
        BK_SPACE = 'bk_space', '备考空间'

    feature_code = models.CharField(
        '消费功能', max_length=32, choices=ZZEnergyConsumption.Feature.choices
    )
    billing_scene = models.CharField(
        '计费场景', max_length=32, choices=BillingScene.choices, default=''
    )
    platform = models.CharField(
        '平台', max_length=16, choices=ClientPlatform.choices,
        default=ClientPlatform.PC,
    )
    description = models.CharField('说明', max_length=255, blank=True)
    is_enabled = models.BooleanField('是否启用扣费', default=True)

    class Meta:
        db_table = 'zz_pro_energy_billing_stage_config'
        verbose_name = verbose_name_plural = '能量值计费环节配置表'
        constraints = [
            models.UniqueConstraint(
                fields=['feature_code', 'billing_scene', 'platform'],
                name='uniq_energy_feature_scene_platform',
            ),
        ]
