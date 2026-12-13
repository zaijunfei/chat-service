import uuid

from django.utils import timezone

from app.models import BaseModel
from django.db import models

WORKBUDDY_SKILL_TRACE_SOURCE = 'skill 授权'


class ZZUser(BaseModel):
    class OpenClawAgentStatus(models.TextChoices):
        UNASSIGNED = 'unassigned', '未分配'
        ALLOCATING = 'allocating', '分配中'
        ACTIVE = 'active', '使用中'
        RECYCLING = 'recycling', '回收中'
        RECYCLED = 'recycled', '已回收'
        RESTORING = 'restoring', '恢复中'

    nickname = models.CharField('昵称', max_length=128)
    mobile = models.CharField('手机号', max_length=32)
    headimg = models.CharField('头像', max_length=255)
    from_type = models.CharField('来源', max_length=32, default='zhizhou_pro')
    from_id = models.CharField('来源用户唯一id', max_length=128)
    last_login_time = models.DateTimeField('上次登录时间', null=True)
    token_update_time = models.DateTimeField('Token更新时间', null=True, blank=True)
    mp_last_open_time = models.DateTimeField('小程序最近打开时间', null=True, blank=True)
    unique_id = models.CharField('colearn端用户唯一id', max_length=128, unique=True)
    mp_user_id = models.CharField('小程序端用户id', max_length=128, blank=True, default='', db_index=True)
    token_version = models.PositiveIntegerField('Token版本号', default=0)
    openclaw_agent_id = models.CharField(
        'openclaw_agent_id', max_length=100, blank=True, db_index=True)
    openclaw_agent_status = models.CharField(
        'OpenClaw Agent状态',
        max_length=16,
        choices=OpenClawAgentStatus.choices,
        default=OpenClawAgentStatus.UNASSIGNED,
        db_index=True,
    )
    api_client_source = models.CharField(
        'openclaw open api客户端来源', max_length=32, blank=True, default='', db_index=True)
    trace_source = models.CharField(
        '用户溯源', max_length=64, blank=True, default='-', db_index=True)

    class Meta:
        verbose_name = verbose_name_plural = '用户表'
        db_table = 'zz_pro_user'

    @classmethod
    def gen_unique_id(cls) -> str:
        return str(uuid.uuid4())

    @classmethod
    def gen_user_id(cls) -> str:
        return str(uuid.uuid4())

    def update_last_login_time(self):
        self.last_login_time = timezone.now()
        self.save(update_fields=['last_login_time'])

    def update_token_update_time(self):
        self.token_update_time = timezone.now()
        self.save(update_fields=['token_update_time'])

    def increment_token_version(self) -> int:
        """递增 token 版本号并返回新版本"""
        self.token_version = models.F('token_version') + 1
        self.save(update_fields=['token_version'])
        self.refresh_from_db(fields=['token_version'])
        return self.token_version


class ZZUserAuth(BaseModel):
    user = models.ForeignKey(ZZUser, on_delete=models.CASCADE, db_constraint=False)
    identity_type = models.CharField('授权类型', max_length=128, default='wx_web')
    openid = models.CharField('openid', max_length=128, blank=True)
    unionid = models.CharField('unionid', max_length=128, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '用户授权表'
        db_table = 'zz_pro_user_auth'


class ZZUserTraceSchedule(BaseModel):
    weekdays = models.JSONField('直播星期', default=list)
    start_minutes = models.PositiveSmallIntegerField('开始分钟')
    end_minutes = models.PositiveSmallIntegerField('结束分钟')
    effective_from = models.DateTimeField('生效时间', db_index=True)
    effective_to = models.DateTimeField('失效时间', null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = verbose_name_plural = '知舟用户直播溯源时段'
        db_table = 'zz_pro_user_trace_schedule'
