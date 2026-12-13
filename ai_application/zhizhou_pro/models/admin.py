import datetime
import hashlib
import secrets
import uuid

from django.utils import timezone

from app.models import BaseModel
from django.db import models


class ZZAdmin(BaseModel):
    username = models.CharField('用户名', max_length=32, unique=True, db_index=True, help_text='登录用户名')
    mobile = models.CharField('手机号', max_length=11, blank=True, default='', db_index=True, help_text='管理员手机号')
    password = models.CharField('密码', max_length=100, help_text='加密后的密码')
    salt = models.CharField('密码盐', max_length=100, blank=True, help_text='密码加密盐值')
    nickname = models.CharField('昵称', max_length=128, blank=True, help_text='显示名称')
    headimg = models.CharField('头像', max_length=255, blank=True, help_text='头像URL')
    last_login_time = models.DateTimeField('上次登录时间', null=True, blank=True)
    is_active = models.BooleanField('是否启用', default=True, help_text='禁用后无法登录')
    is_superuser = models.BooleanField('是否超管', default=False, help_text='超级管理员拥有所有权限')
    failed_login_attempts = models.IntegerField('登录失败次数', default=0, help_text='连续登录失败次数')
    locked_until = models.DateTimeField('账户锁定截止时间', null=True, blank=True, help_text='账户锁定到期时间')
    last_view_recharge_order_time = models.DateTimeField('最后查看充值订单时间', null=True, blank=True)
    last_view_recharge_order_count = models.PositiveIntegerField('最后查看充值订单时的订单总数', default=0)
    unique_id = models.CharField('教师唯一id', max_length=128, unique=True)
    teacher_ids = models.JSONField('教师id列表', default=list, help_text='教师id列表')

    class Meta:
        verbose_name = verbose_name_plural = '管理员表'
        db_table = 'zz_pro_admin'

    @classmethod
    def gen_unique_id(cls) -> str:
        return str(uuid.uuid4())

    @classmethod
    def create_admin(cls, mobile: str, nickname: str = '', is_superuser: bool = False):
        """创建管理员（类方法，方便初始化）

        Args:
            mobile: 用户手机号
            nickname: 昵称，默认为空
            is_superuser: 是否超级管理员，默认 False

        Returns:
            ZZAdmin: 创建的管理员对象

        Raises:
            IntegrityError: 用户名已存在
        """
        admin = cls(
            username=mobile,
            mobile=mobile,
            nickname=nickname or mobile,
            is_superuser=is_superuser,
            unique_id=cls.gen_unique_id(),
        )
        # admin.set_password(password)
        admin.save()
        return admin

    @property
    def is_authenticated(self):
        return True

    def get_display_name(self):
        return self.nickname or self.username

    def set_password(self, raw_password: str):
        """设置加密密码

        Args:
            raw_password: 原始密码
        """
        self.salt = secrets.token_hex(16)
        # 使用 SHA256 + salt 进行密码加密
        self.password = hashlib.sha256(f"{raw_password}{self.salt}".encode()).hexdigest()

    def check_password(self, raw_password: str) -> bool:
        """验证密码

        Args:
            raw_password: 原始密码

        Returns:
            bool: 密码是否正确
        """
        if not self.salt or not self.password:
            return False

        hashed = hashlib.sha256(f"{raw_password}{self.salt}".encode()).hexdigest()
        return hashed == self.password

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

    def update_last_login_time(self):
        """更新最后登录时间"""
        self.last_login_time = timezone.now()
        self.save()
