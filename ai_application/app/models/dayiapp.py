import json

from django.db import IntegrityError, models, transaction

from ._base import BaseModel


class SubjectPrompt(models.Model):
    subject_id = models.CharField(max_length=50, verbose_name='学科ID')
    name = models.CharField(max_length=100, verbose_name='学科名称', editable=False)  # 从choices自动填充
    prompt = models.TextField(verbose_name='学科提示词', help_text='该学科的默认提示词')
    real_prompt = models.TextField(verbose_name='正式学科提示词', help_text='该学科的默认提示词', null=True)  # 忽略
    debug_prompt = models.TextField(verbose_name='debug学科提示词', help_text='该学科的默认提示词', null=True)
    updated_at = models.DateTimeField('最后更新时间', auto_now=True)
    is_deleted = models.BooleanField('是否删除', default=False)
    # 1文科 2理科
    mold = models.IntegerField(verbose_name='学科类型', default=0)
    sort = models.IntegerField(verbose_name='排序', default=0)

    class Meta:
        verbose_name = '学科提示词配置'
        verbose_name_plural = verbose_name
        ordering = ['-updated_at']  # 按更新时间倒序排列
        db_table = 'ai_subject_prompt'

    def __str__(self):
        return f"{self.name} - {self.subject_id}"

    @classmethod
    def get_subject_name_map(cls, filter_deleted=True) -> dict:
        if filter_deleted:
            qs = cls.objects.filter(is_deleted=False)
        else:
            qs = cls.objects.all()
        return {i.subject_id: i.get_display_name() for i in qs}

    def get_display_name(self) -> str:
        s_name = self.name
        if '专家' not in s_name:
            s_name = s_name + '专家'
        return s_name


class APPSubjectMap(models.Model):
    app_subject_id = models.CharField('app端学科ID', max_length=32)
    subject_id = models.CharField('学科ID', max_length=100)
    is_deleted = models.BooleanField('是否删除', default=False)

    class Meta:
        verbose_name = 'app学科对应关系'


class AIShuatiChatRecord(BaseModel):
    message = models.ForeignKey('app.Message', on_delete=models.CASCADE, verbose_name='消息', null=True)
    raw_query = models.TextField('原始用户提问', null=True)
    user_id = models.CharField('用户ID', max_length=32, blank=True)
    subject_id = models.CharField('科目ID', max_length=32, blank=True)
    core_course_code = models.CharField('核心课code', max_length=32, blank=True)
    mode = models.CharField('刷题类型', max_length=32, blank=True)  # ShuatiMode
    kp_id = models.CharField('知识点ID', max_length=32, blank=True)
    question_id = models.CharField('题目ID', max_length=32, blank=True)

    class Meta:
        verbose_name = '智学刷题提问记录'
        verbose_name_plural = verbose_name
        db_table = 'ai_dy_ai_shuati_chat_record'


class DYSettings(BaseModel):
    name = models.CharField('名称', max_length=100)
    value = models.TextField('值', null=True)

    class Meta:
        verbose_name = '知舟问答相关配置'
        verbose_name_plural = verbose_name
        db_table = 'ai_dy_settings'

    @classmethod
    def get_chat_rag_keywords(cls) -> list:
        settings_obj = DYSettings.objects.get(name='rag_keywords')
        try:
            keywords = json.loads(settings_obj.value)
        except:
            keywords = []
        return keywords

    @classmethod
    def get_chat_rag_backend_content(cls) -> str:
        settings_obj = DYSettings.objects.get(name='rag_backend_content')
        return settings_obj.value or ''


class SysSensitive(BaseModel):
    mold = models.CharField('类型', max_length=100, blank=True)
    sensitive_words = models.JSONField('敏感词列表', null=True)

    class Meta:
        verbose_name = '项目敏感词配置'
        verbose_name_plural = verbose_name
        db_table = 'ai_sys_sensitive'

    def get_sensitive_words(self) -> list:
        return self.sensitive_words or []


class DYBlackUser(BaseModel):
    FROM_APP_CHAT_APP2 = 'chat_app2'
    FROM_APP_COLEARN_CHAT = 'colearn_chat'
    DISPLAY_PREFIXES = {
        FROM_APP_CHAT_APP2: 'zhizhou',
        FROM_APP_COLEARN_CHAT: 'colearn',
    }

    user_id = models.CharField('用户ID', max_length=100)
    # chat_app2 colearn_chat
    from_app = models.CharField('来源', max_length=64, default='chat_app2')
    serial_no = models.PositiveIntegerField('业务序号')

    class Meta:
        verbose_name = '答疑黑名单用户'
        verbose_name_plural = verbose_name
        db_table = 'ai_dy_black_user'
        constraints = [
            models.UniqueConstraint(
                fields=['from_app', 'serial_no'],
                name='uniq_dy_black_user_app_serial',
            ),
        ]

    @classmethod
    def get_user_ids(cls, from_app=FROM_APP_CHAT_APP2):
        return list(cls.objects.filter(
            is_deleted=False,
            from_app=from_app,
        ).values_list('user_id', flat=True))

    @classmethod
    def format_display_id(cls, serial_no: int, from_app: str) -> str:
        prefix = cls.DISPLAY_PREFIXES.get(from_app, from_app or 'unknown')
        return f'{prefix}-{serial_no}'

    @classmethod
    def create_with_serial(cls, *, user_id: str, from_app: str):
        """按来源分配从 1 开始、互不混用的业务序号。"""
        for attempt in range(3):
            try:
                with transaction.atomic():
                    latest = (
                        cls.objects.select_for_update()
                        .filter(from_app=from_app)
                        .order_by('-serial_no')
                        .first()
                    )
                    serial_no = (latest.serial_no if latest else 0) + 1
                    return cls.objects.create(
                        user_id=user_id,
                        from_app=from_app,
                        serial_no=serial_no,
                    )
            except IntegrityError:
                if attempt == 2:
                    raise
