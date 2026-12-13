import uuid
from django.db import models, transaction

from ._base import BaseModel
from app.api.dto import DYSceneInfoDto


class Account(BaseModel):
    name = models.CharField('名称', max_length=32)
    api_key = models.CharField(max_length=32, unique=True)
    secret_key = models.CharField(max_length=100, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '账号'
        db_table = 'ai_account'


class App(BaseModel):
    account = models.ForeignKey(Account, on_delete=models.CASCADE, db_constraint=False)
    app_no = models.CharField('应用id', max_length=32, unique=True)
    app_type = models.CharField('开发应用类型', max_length=32, blank=True)
    run_type = models.CharField('应用方式', max_length=16, blank=True)
    mode = models.CharField('模式', max_length=32, blank=True)
    name = models.CharField('应用名称', max_length=32, blank=True)
    is_public = models.BooleanField('是否公开', default=False)
    app_model_config = models.ForeignKey('AppModelConfig', on_delete=models.CASCADE, db_constraint=False)

    class Meta:
        verbose_name = verbose_name_plural = '应用'
        db_table = 'ai_app'
        indexes = [
            models.Index(fields=['app_type'], name='ai_app_app_type_idx'),
            models.Index(fields=['run_type'], name='ai_app_run_type_idx'),
            models.Index(fields=['app_type', 'run_type'], name='ai_app_app_type_run_type_idx'),
        ]

    @classmethod
    def gen_app_no(cls):
        uuid_str = uuid.uuid4().hex[:16]
        return f'app_{uuid_str}'

    @classmethod
    def create_coze_app(
            cls,
            app_type,
            app_name,
            bot_id
    ):
        # 默认提示词处理类型
        prompt_type = AppModelConfig.PromptType.for_params

        app_no = cls.gen_app_no()
        run_type = 'coze'

        model_config = AppModelConfig.objects.create(
            app_no=app_no,
            mode='chat',
            run_type=run_type,
            model_provider='',
            model_id='',
            third_app_key=bot_id,
            support_params=[],
            prompt_type=prompt_type,
            prompt_templates=[]
        )
        App.objects.create(
            account_id=1,
            app_no=app_no,
            app_type=app_type,
            run_type=run_type,
            name=app_name,
            mode='chat',
            app_model_config=model_config
        )

    @classmethod
    def create_native_app(
            cls,
            app_type,
            app_name,
            mode,
            prompt_type=None
    ):
        # 默认提示词处理类型
        if prompt_type is None:
            prompt_type = AppModelConfig.PromptType.for_workflow

        app_no = cls.gen_app_no()
        run_type = 'native'

        model_config = AppModelConfig.objects.create(
            app_no=app_no,
            mode=mode,
            run_type=run_type,
            model_provider='tongyi',
            model_id='qwen-turbo',
            support_params=[],
            prompt_type=prompt_type,
            prompt_templates=[]
        )
        App.objects.create(
            account_id=1,
            app_no=app_no,
            app_type=app_type,
            run_type=run_type,
            name=app_name,
            mode=mode,
            app_model_config=model_config
        )


class AppModelConfig(BaseModel):
    # for_workflow 工作流目前需要自定义代码逻辑，后期需要放入配置项
    class PromptType(models.TextChoices):
        for_params = ('for_params', '支持参数')
        for_template = ('for_template', '支持模板')
        for_workflow = ('for_workflow', '支持工作流')

    app_no = models.CharField('应用id', max_length=32, db_index=True)
    mode = models.CharField('模式', max_length=32)
    run_type = models.CharField('应用方式', max_length=16, blank=True)
    model_provider = models.CharField('模型提供方', max_length=32, blank=True)
    model_id = models.CharField('模型名称', max_length=64, blank=True)
    model_params = models.JSONField('模型参数', null=True)
    third_app_key = models.CharField('三方应用id', max_length=32, blank=True)
    support_params = models.JSONField('支持参数', null=True)
    prompt_type = models.CharField(
        '提示词类型', max_length=32,
        choices=PromptType.choices,
        default=PromptType.for_params
    )
    prompt_templates = models.JSONField('适用提示词模版', null=True)
    support_tools = models.JSONField('支持工具', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '应用模式配置'
        db_table = 'ai_app_model_config'

    @property
    def app(self) -> App | None:
        return App.objects.filter(app_no=self.app_no).first()

    @property
    def prompt_template_list(self) -> list:
        return self.prompt_templates or []

    @property
    def model_params_dict(self) -> dict:
        return self.model_params or {}


class PromptTemplate(BaseModel):
    name = models.CharField('标题', max_length=32, blank=True)
    app_no = models.CharField('应用id', max_length=32, db_index=True, blank=True)
    prompt_content = models.TextField('提示词内容')
    debug_prompt_content = models.TextField('调试提示词内容', null=True)
    is_enabled = models.BooleanField('是否启用', default=True)
    special_variables = models.JSONField('特殊变量', null=True)
    custom_variables = models.JSONField('自定义变量', null=True)
    model_provider = models.CharField('模型提供方', max_length=32, blank=True)
    model_id = models.CharField('模型名称', max_length=64, blank=True)
    model_params = models.JSONField('模型参数', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '提示词模版配置'
        db_table = 'ai_prompt_template'

    def get_debug_prompt_content(self):
        return self.debug_prompt_content or self.prompt_content

    @property
    def special_variable_list(self) -> list:
        return self.special_variables or []

    @property
    def custom_variable_list(self) -> list:
        return self.custom_variables or []

    @property
    def model_params_dict(self) -> dict:
        return self.model_params or {}

    @property
    def query_in_prompt(self) -> bool:
        return 'query' in self.special_variable_list

    def assemble_prompt_new(self, inputs: dict):
        prompt_content = self.prompt_content

        for custom_variable in self.custom_variable_list:
            if inputs.get(custom_variable) is None:
                raise ValueError(f'user inputs [{custom_variable}] is required')

            prompt_content = prompt_content.replace('{' + custom_variable + '}', str(inputs.get(custom_variable)))
        return prompt_content

    def assemble_prompt(self, query, inputs: dict, prompt_content=None) -> str:
        if not prompt_content:
            if inputs.get('is_debug'):
                prompt_content = self.get_debug_prompt_content()
            else:
                prompt_content = self.prompt_content

        for special_variable in self.special_variable_list:
            if special_variable == 'query':
                prompt_content = prompt_content.replace('{{query}}', query)
        for custom_variable in self.custom_variable_list:
            if inputs.get(custom_variable) is None:
                raise ValueError(f'user inputs [{custom_variable}] is required')
            prompt_content = prompt_content.replace('{{' + custom_variable + '}}', inputs.get(custom_variable))
        return prompt_content

    @classmethod
    def update_debug_content(cls, app_no, content):
        prompt_template: PromptTemplate = PromptTemplate.objects.filter(
            app_no=app_no).first()
        if not prompt_template:
            return

        # 提示词内容未变动，则不更新
        if prompt_template.debug_prompt_content == content:
            return

        with transaction.atomic():
            prompt_template.debug_prompt_content = content
            prompt_template.save(update_fields=['debug_prompt_content'])
            PromptTemplateChangeLog.objects.create(
                prompt_template=prompt_template,
                is_debug=True,
                prompt_content=content
            )


class PromptTemplateChangeLog(BaseModel):
    prompt_template = models.ForeignKey(PromptTemplate, on_delete=models.CASCADE, db_constraint=False)
    is_debug = models.BooleanField('是否调试', default=False)
    prompt_content = models.TextField('提示词内容')
    model_params = models.JSONField('模型参数', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '提示词模版修改日志'
        db_table = 'ai_prompt_template_change_log'


class InvokeFrom(models.TextChoices):
    api = ('api', '接口调用')
    console = ('console', '后台调用')


class Conversation(BaseModel):
    conversation_no = models.CharField('会话id', max_length=36, unique=True)
    conversation_hash = models.CharField('会话Hash', max_length=255, blank=True)
    app = models.ForeignKey(App, on_delete=models.CASCADE, db_constraint=False)
    app_model_config = models.ForeignKey('AppModelConfig', on_delete=models.CASCADE, db_constraint=False)
    model_provider = models.CharField('模型提供方', max_length=32, blank=True)
    model_id = models.CharField('模型名称', max_length=64, blank=True)
    inputs = models.JSONField('表单参数', null=True)
    model_params = models.JSONField('模型参数', null=True)
    pre_prompt = models.TextField('预设提示', null=True)
    name = models.CharField('会话名称', max_length=200, blank=True)
    status = models.CharField('会话状态', max_length=32, default='normal')
    dataset = models.ForeignKey('app.Dataset', on_delete=models.CASCADE, db_constraint=False, null=True)
    document_nos = models.JSONField('文档编号列表', null=True)
    only_use_dataset = models.BooleanField('是否仅从本地知识库回答', default=False)
    from_account = models.ForeignKey(Account, on_delete=models.CASCADE, db_constraint=False)
    from_biz_id = models.CharField('来源业务id', max_length=32, blank=True)
    invoke_from = models.CharField('调用来源', max_length=32, choices=InvokeFrom.choices, default=InvokeFrom.api)
    subject = models.CharField('学科', max_length=32, blank=True)
    scene_info = models.JSONField('业务场景', null=True)

    class Meta:
        verbose_name = verbose_name_plural = '会话历史'
        db_table = 'ai_conversation'

    @property
    def document_no_list(self) -> list:
        return self.document_nos or []

    def check_set_scene_info(self) -> bool:
        return True if self.scene_info else False

    def get_scene_info(self) -> DYSceneInfoDto:
        scene_info = self.scene_info or {}
        try:
            return DYSceneInfoDto(**scene_info) if self.scene_info else DYSceneInfoDto()
        except:
            return DYSceneInfoDto()


class Message(BaseModel):
    class MessageType(models.TextChoices):
        normal = ('normal', '普通消息')
        question = ('question', '解题助手')
        waikan = ('waikan', '外刊出题')
        waikan_again = ('waikan_again', '外刊出题-薄弱题型专项练习')
        code = ('code', '代码优化')
        math_question = ('math_question', '数学解题助手')
        grammar = ('grammar', '英语长难句语法分析')


    message_no = models.CharField('消息id', max_length=36, unique=True)
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, db_constraint=False)
    conversation_hash = models.CharField('会话Hash', max_length=255, blank=True)
    app = models.ForeignKey(App, on_delete=models.CASCADE, db_constraint=False)
    app_model_config = models.ForeignKey('AppModelConfig', on_delete=models.CASCADE, db_constraint=False)
    model_provider = models.CharField('模型提供方', max_length=32, blank=True)
    model_id = models.CharField('模型名称', max_length=64, blank=True)
    inputs = models.JSONField('表单参数', null=True)
    query = models.TextField('用户输入', null=True)
    message_type = models.CharField(
        '消息类型', max_length=32, choices=MessageType.choices, default=MessageType.normal)
    file_objs = models.JSONField('文件对象', null=True)
    image_text = models.TextField('图片内容', null=True)
    message = models.JSONField('整体输入', null=True)
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer = models.TextField('回答', null=True)
    ad_slogan = models.TextField('广告语', blank=True, null=True, default='')
    answer_tokens = models.IntegerField('回答tokens', default=0)
    total_tokens = models.IntegerField('全部tokens', default=0)
    response_latency = models.FloatField('响应时间', default=0)
    # not_answered, normal, error, replaced
    status = models.CharField('消息状态', max_length=32, default='not_answered')
    stopped_by = models.CharField('停止原因', max_length=16, blank=True)
    error = models.TextField('错误信息', null=True)
    replaced_message_no = models.CharField('被替换的消息id', max_length=36, blank=True)
    is_query_rewrite = models.BooleanField('是否query改写', default=False)
    is_sensitive = models.BooleanField(default=False, verbose_name='是否为敏感内容')
    sensitive_content = models.TextField(null=True, verbose_name='敏感内容')
    is_answer_token_exceed = models.BooleanField(default=False, verbose_name='是否回答token接近上限')
    from_account = models.ForeignKey(Account, on_delete=models.CASCADE, db_constraint=False)
    from_biz_id = models.CharField('来源业务id', max_length=32, blank=True)
    invoke_from = models.CharField('调用来源', max_length=32, choices=InvokeFrom.choices, default=InvokeFrom.api)
    is_exception = models.BooleanField(default=False, verbose_name='是否异常')
    exception_reason = models.TextField(null=True, verbose_name='异常原因')
    exception_image = models.TextField(null=True, verbose_name='异常图片')
    userinfo = models.JSONField(null=True, verbose_name='使用着基本信息')
    chat_id = models.CharField(default='', max_length=64, verbose_name='coze chat id')
    malicious_attack_type = models.IntegerField(
        '恶意攻击类型',
        null=True,
        blank=True,
        choices=[(i, str(i)) for i in range(7)]  # 限制为 0-9 的枚举
    )
    malicious_attack_type_display = models.TextField('恶意攻击类型描述', null=True, blank=True)
    subject = models.CharField('学科', max_length=32, blank=True)
    ad_subject = models.CharField('广告学科', max_length=32, blank=True, default='')
    scene_type = models.CharField('场景', max_length=32, blank=True)
    req_user_id = models.CharField('请求用户id', max_length=100, blank=True, db_index=True)
    exception_type = models.JSONField('异常类型', null=True)
    from_platform = models.CharField('来源平台', max_length=32, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '会话消息'
        db_table = 'ai_message'
        indexes = [
            models.Index(fields=['message_type'], name='ai_message_message_type_idx'),
            models.Index(fields=['app', 'message_type', 'id'], name='ai_message_app_msg_type_id_idx'),
        ]

    @property
    def rag_message(self):
        return RagMessage.objects.filter(message=self, is_deleted=False).first()

    @property
    def query_rewrite(self):
        if not self.is_query_rewrite:
            return None
        return MessageQueryRewrite.objects.filter(message=self, is_deleted=False).first()

    @property
    def message_inputs(self) -> dict:
        return self.inputs or {}

    @property
    def file_objs_list(self) -> list:
        return self.file_objs or []

    @property
    def publish_message_id(self) -> str:
        message_id = self.message_no
        if self.replaced_message_no:
            message_id = self.replaced_message_no
        return message_id


class MessageQueryRewrite(BaseModel):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, db_constraint=False)
    message = models.ForeignKey(Message, on_delete=models.CASCADE, db_constraint=False)
    # 只取上一个消息的问答
    chat_history = models.JSONField('聊天历史', null=True)
    origin_query = models.TextField('原始query', null=True)
    prompt = models.TextField('提示词', null=True)
    new_query = models.TextField('改写后query', null=True)

    class Meta:
        verbose_name = verbose_name_plural = 'query改写'
        db_table = 'ai_message_query_rewrite'


class RagMessage(BaseModel):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, db_constraint=False)
    message = models.ForeignKey(Message, on_delete=models.CASCADE, db_constraint=False)
    # 根据搜索上下文问答
    content = models.JSONField('整体输入', null=True)
    answer = models.TextField('回答', null=True)
    message_tokens = models.IntegerField('消息tokens', default=0)
    answer_tokens = models.IntegerField('回答tokens', default=0)
    latency = models.FloatField('响应时间', default=0)
    is_model_rating = models.BooleanField('是否模型评分', default=False)
    model_score = models.IntegerField('模型得分', default=0)  # 0-100
    # 直接问答
    direct_content = models.JSONField('直接问答整体输入', null=True)
    direct_answer = models.TextField('直接回答', null=True)
    direct_message_tokens = models.IntegerField('消息tokens', default=0)
    direct_answer_tokens = models.IntegerField('回答tokens', default=0)
    direct_latency = models.FloatField('响应时间', default=0)

    class Meta:
        verbose_name = verbose_name_plural = 'RAG消息记录'
        db_table = 'ai_rag_message'


class SensitiveConfig(BaseModel):
    app = models.ForeignKey(App, on_delete=models.CASCADE, db_constraint=False)
    words = models.JSONField(null=True, verbose_name='敏感词列表')
    white_words = models.JSONField(null=True, verbose_name='白名单列表')

    class Meta:
        verbose_name = verbose_name_plural = '敏感词配置'
        db_table = 'ai_sensitive_config'

    @property
    def words_list(self) -> list:
        return self.words or []

    @property
    def white_words_list(self) -> list:
        return self.white_words or []
