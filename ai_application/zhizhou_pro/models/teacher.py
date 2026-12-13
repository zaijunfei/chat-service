import datetime
import uuid

from django.utils import timezone

from app.models import BaseModel
from django.db import models


class ZZTeacher(BaseModel):
    name = models.CharField('教师姓名', max_length=255, blank=True)
    mobile = models.CharField('手机号', max_length=255, blank=True, db_index=True)
    course_sys_ids = models.JSONField('关联学科体系列表', null=True)
    last_login_time = models.DateTimeField('上次登录时间', null=True, blank=True)
    is_active = models.BooleanField('是否启用', default=True)
    failed_login_attempts = models.IntegerField('登录失败次数', default=0, help_text='连续登录失败次数')
    locked_until = models.DateTimeField('账户锁定截止时间', null=True, blank=True, help_text='账户锁定到期时间')
    unique_id = models.CharField('教师唯一id', max_length=128, unique=True)

    class Meta:
        verbose_name = verbose_name_plural = '教师表'
        db_table = 'zz_pro_teacher'

    @classmethod
    def gen_unique_id(cls) -> str:
        return str(uuid.uuid4())

    @property
    def is_authenticated(self):
        return True

    @property
    def course_sys_ids_list(self) -> list:
        return self.course_sys_ids or []

    def is_locked(self) -> bool:
        """检查账户是否被锁定"""
        if self.locked_until:
            return self.locked_until > timezone.now()
        return False

    def record_failed_login(self):
        """记录登录失败"""
        self.failed_login_attempts += 1
        # 连续失败5次锁定账户30分钟
        if self.failed_login_attempts >= 5:
            self.locked_until = timezone.now() + datetime.timedelta(minutes=30)
        self.save()

    def reset_failed_attempts(self):
        """重置登录失败次数"""
        self.failed_login_attempts = 0
        self.locked_until = None
        self.save()
