from app.models import BaseModel
from django.db import models


class ZZAgent(BaseModel):
    code = models.CharField('agent标识', max_length=128, unique=True)
    name = models.CharField('名称', max_length=128, blank=True)
    description = models.TextField('描述', null=True)

    class Meta:
        verbose_name = verbose_name_plural = 'agent表'
        db_table = 'zz_pro_agent'


class ZZAgentIntentConfig(BaseModel):
    agent = models.OneToOneField('ZZAgent', on_delete=models.CASCADE, db_constraint=False, related_name='intent_config')
    strong_keywords = models.JSONField('强特征关键词', default=list, blank=True)
    weak_keywords = models.JSONField('弱特征关键词', default=list, blank=True)
    strong_patterns = models.CharField('强特征正则', max_length=512, blank=True, default='')
    strong_threshold = models.IntegerField('强特征匹配阈值', default=0, help_text='strong_patterns匹配次数>=此值时命中')

    class Meta:
        verbose_name = verbose_name_plural = 'agent意图识别配置表'
        db_table = 'zz_pro_agent_intent_config'


class ZZAgentTask(BaseModel):
    class Status(models.TextChoices):
        not_answered = 'not_answered', '未开始'
        normal = 'normal', '已完成'
        error = 'error', '失败'
        skipped = 'skipped', '已跳过'

    agent = models.ForeignKey('ZZAgent', on_delete=models.CASCADE, db_constraint=False)
    agent_code = models.CharField('agent标识', max_length=128)
    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False, null=True)
    source_type = models.CharField('来源类型', max_length=32, default='conversation')
    source_id = models.CharField('来源id', max_length=128, blank=True)
    query = models.TextField('用户输入', null=True)
    file_objs = models.JSONField('文件对象', null=True)
    image_text = models.TextField('图片内容', null=True)
    # DB 已有 mode / model_* 列（无默认值）；历史多为空字符串
    mode = models.CharField('模式', max_length=32, blank=True, default='')
    model_provider = models.CharField('模型提供方', max_length=32, blank=True, default='')
    model_id = models.CharField('模型名称', max_length=128, blank=True, default='')
    # not_answered, normal, error, skipped
    status = models.CharField('消息状态', max_length=32, default='not_answered')
    error_msg = models.TextField('错误原因', null=True)
    finished_time = models.DateTimeField('结束时间', null=True)
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)
    mode = models.CharField('模型模式', max_length=32, blank=True, null=True)
    model_provider = models.CharField('实际模型提供方', max_length=32, blank=True, null=True)
    model_id = models.CharField('实际模型ID', max_length=128, blank=True, null=True)

    class Meta:
        verbose_name = verbose_name_plural = 'agent任务执行表'
        db_table = 'zz_pro_agent_task'

    @property
    def file_objs_list(self) -> list:
        return self.file_objs or []


class ZZAgentQA(BaseModel):
    agent = models.ForeignKey('ZZAgent', on_delete=models.CASCADE, db_constraint=False)
    agent_code = models.CharField('agent标识', max_length=128)
    agent_task = models.ForeignKey('ZZAgentTask', on_delete=models.CASCADE, db_constraint=False)
    query = models.TextField('用户输入', null=True)
    file_objs = models.JSONField('文件对象', null=True)
    image_text = models.TextField('图片内容', null=True)
    thinking = models.TextField('思考内容', null=True)
    answer = models.TextField('回答', null=True)
    # not_answered, normal, error, replaced
    status = models.CharField('消息状态', max_length=32, default='not_answered')
    is_stopped = models.BooleanField('是否中止', default=False)
    stopped_by = models.CharField('中止原因', max_length=32, blank=True)
    error_msg = models.TextField('错误原因', null=True)
    prompt_messages = models.JSONField('整体输入', null=True)

    # 废弃不用，使用ZZAgentTask的记录
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '答疑agent记录'
        db_table = 'zz_pro_agent_qa'

    @property
    def file_objs_list(self) -> list:
        return self.file_objs or []


class ZZAgentWQ(BaseModel):
    agent = models.ForeignKey('ZZAgent', on_delete=models.CASCADE, db_constraint=False)
    agent_code = models.CharField('agent标识', max_length=128)
    agent_task = models.ForeignKey('ZZAgentTask', on_delete=models.CASCADE, db_constraint=False)
    query = models.TextField('用户输入', null=True)
    file_objs = models.JSONField('文件对象', null=True)
    image_text = models.TextField('图片内容', null=True)
    output = models.TextField('输出内容', null=True)

    # 废弃不用，使用ZZAgentTask的记录
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '错题agent记录'
        db_table = 'zz_pro_agent_wrong_question'

    @property
    def file_objs_list(self) -> list:
        return self.file_objs or []


class ZZAgentNote(BaseModel):
    agent = models.ForeignKey('ZZAgent', on_delete=models.CASCADE, db_constraint=False)
    agent_code = models.CharField('agent标识', max_length=128)
    agent_task = models.ForeignKey('ZZAgentTask', on_delete=models.CASCADE, db_constraint=False)
    query = models.TextField('用户输入', null=True)
    file_objs = models.JSONField('文件对象', null=True)
    image_text = models.TextField('图片内容', null=True)
    output = models.TextField('输出内容', null=True)

    # 废弃不用，使用ZZAgentTask的记录
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '笔记agent记录'
        db_table = 'zz_pro_agent_note'

    @property
    def file_objs_list(self) -> list:
        return self.file_objs or []


class ZZAgentTracing(BaseModel):
    agent = models.ForeignKey('ZZAgent', on_delete=models.CASCADE, db_constraint=False)
    agent_code = models.CharField('agent标识', max_length=128)
    agent_task = models.ForeignKey('ZZAgentTask', on_delete=models.CASCADE, db_constraint=False)
    tracing_type = models.CharField('类型', max_length=64, blank=True, db_index=True)
    query = models.TextField('用户输入', null=True)
    content = models.JSONField('整体输入', null=True)
    thinking = models.TextField('思考内容', null=True)
    answer = models.TextField('回答', null=True)
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)
    model_provider = models.CharField('模型提供方', max_length=32, blank=True, default='')
    model_id = models.CharField('模型名称', max_length=64, blank=True, default='')
    model_params = models.JSONField('模型参数', null=True)

    class Meta:
        verbose_name = verbose_name_plural = 'agent内调用记录'
        db_table = 'zz_pro_agent_tracing'


class SummaryIntention(models.TextChoices):
    wrong_question = ('wrong_question', '错题')
    note = ('note', '笔记')


class ZZMessageQASummaryDetail(BaseModel):
    summary = models.ForeignKey('ZZMessageQASummary', on_delete=models.CASCADE, db_constraint=False)
    subject_name = models.CharField('科目名称', max_length=128, blank=True)
    subject_id = models.CharField('科目id', max_length=128, default='TcT7x2dUZfG7BPyAeRNGFM')
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    core_course_name = models.CharField('核心课名称', max_length=128, blank=True)
    knowledge_name = models.CharField('知识点名称', max_length=128, blank=True)
    content = models.TextField('内容', null=True)
    is_408 = models.BooleanField('是否来源于408', default=True)
    intention = models.CharField(
        '意图', max_length=32,
        choices=SummaryIntention.choices, default=SummaryIntention.note)

    class Meta:
        verbose_name = verbose_name_plural = '会话答疑总结详情'
        db_table = 'zz_pro_message_qa_summary_detail'


class ZZAgentNoteDetail(BaseModel):
    note = models.ForeignKey('ZZAgentNote', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)
    summary = models.ForeignKey('ZZMessageQASummaryDetail', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)
    subject_id = models.CharField('科目id', max_length=128, blank = True)
    subject_name = models.CharField('科目名称', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    core_course_name = models.CharField('核心课名称', max_length=128, blank=True)
    knowledge_name = models.CharField('知识点名称', max_length=128, blank=True)
    qgs_knowledge_id = models.IntegerField('关联QGS知识点ID', null=True, blank=True, db_index=True)
    content = models.TextField('内容', null=True)
    is_408=models.BooleanField('是否来源于408', default=True)
    is_summary = models.BooleanField('是否来源于答疑总结', default=False)
    archived_note_id = models.IntegerField('归档笔记ID', null=True, blank=True, default=None, db_index=True)
    archive_task = models.ForeignKey(
        'ZZAgentTask', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+', verbose_name='当前归档任务',
    )

    class Meta:
        verbose_name = verbose_name_plural = '笔记agent详情'
        db_table = 'zz_pro_agent_note_detail'


class ZZAgentWQDetail(BaseModel):
    wrong_question = models.ForeignKey('ZZAgentWQ', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)
    summary = models.ForeignKey('ZZMessageQASummaryDetail', on_delete=models.CASCADE, db_constraint=False, null=True, blank=True)
    subject_id = models.CharField('科目id', max_length=128, blank = True)
    subject_name = models.CharField('科目名称', max_length=128, blank=True)
    core_course_code = models.CharField('核心课code', max_length=128, blank=True)
    core_course_name = models.CharField('核心课名称', max_length=128, blank=True)
    main_knowledge_point = models.CharField('主知识点名称', max_length=128, blank=True)
    qgs_knowledge_id = models.IntegerField('关联QGS知识点ID', null=True, blank=True, db_index=True)
    archived_wrong_question_id = models.IntegerField('归档错题ID', null=True, blank=True, db_index=True, default=None)
    question_content = models.TextField('问题内容', null=True)
    analysis = models.TextField('分析', null=True)
    error_prone_points = models.TextField('易错点', null=True)
    user_answer = models.TextField("用户答案", null=True)
    full_content = models.TextField('完整内容', null=True)
    content = models.TextField('内容', null=True)
    is_408=models.BooleanField('是否来源于408', default=True)
    is_summary = models.BooleanField('是否来源于答疑总结', default=False)
    archive_task = models.ForeignKey(
        'ZZAgentTask', on_delete=models.SET_NULL, null=True, blank=True,
        db_constraint=False, related_name='+', verbose_name='当前归档任务',
    )

    class Meta:
        verbose_name = verbose_name_plural = '错题agent详情'
        db_table = 'zz_pro_agent_wrong_question_detail'
