"""OpenClaw 网关及用户 Agent 路由记录。"""

from django.db import models

from app.models import BaseModel


class ZZProOpenclawGateway(BaseModel):
    """可参与考研规划调度的 OpenClaw 网关。"""

    gateway_code = models.CharField('网关代码', max_length=128, blank=True)
    base_url = models.CharField('网关地址', max_length=255)
    is_enabled = models.BooleanField('是否可用', default=True, db_index=True)
    active_agent_count = models.PositiveIntegerField('活跃Agent数快照', default=0)
    occupied_agent_count = models.PositiveIntegerField('占用Agent数快照', default=0)

    class Meta:
        db_table = 'zz_pro_openclaw_gateway'
        verbose_name = verbose_name_plural = 'OpenClaw网关'
        ordering = ['add_time', 'id']


class ZZProOpenclawGatewayAgent(BaseModel):
    """用户 Agent 当前或历史所在网关；回收时软删除。"""

    gateway = models.ForeignKey(
        ZZProOpenclawGateway,
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='agent_relations',
    )
    user = models.ForeignKey(
        'ZZUser',
        on_delete=models.CASCADE,
        db_constraint=False,
        related_name='openclaw_gateway_agent_relations',
    )
    agent_id = models.CharField('OpenClaw Agent ID', max_length=100, db_index=True)
    last_message_time = models.DateTimeField('最近规划提问时间', null=True, db_index=True)

    class Meta:
        db_table = 'zz_pro_openclaw_gateway_agent'
        verbose_name = verbose_name_plural = 'OpenClaw网关Agent关系'
        indexes = [
            models.Index(fields=['gateway', 'is_deleted'], name='idx_oc_gateway_deleted'),
            models.Index(fields=['user', 'is_deleted'], name='idx_oc_user_deleted'),
        ]


class ZZProOpenclawAgentOperation(BaseModel):
    """外部 Agent 生命周期接口的调用记录。"""

    class Operation(models.TextChoices):
        PROVISION = 'provision', '新建配置'
        RECYCLE = 'recycle', '剔除用户数据'
        RESTORE = 'restore', '恢复用户数据'

    class Status(models.TextChoices):
        PENDING = 'pending', '处理中'
        SUCCESS = 'success', '成功'
        FAILED = 'failed', '失败'

    user = models.ForeignKey('ZZUser', on_delete=models.CASCADE, db_constraint=False)
    gateway = models.ForeignKey(
        ZZProOpenclawGateway,
        on_delete=models.CASCADE,
        db_constraint=False,
        null=True,
    )
    agent_id = models.CharField('OpenClaw Agent ID', max_length=100)
    operation = models.CharField('操作类型', max_length=16, choices=Operation.choices)
    status = models.CharField('操作状态', max_length=16, choices=Status.choices)
    idempotency_key = models.CharField('幂等键', max_length=64, unique=True)
    retry_count = models.PositiveSmallIntegerField('重试次数', default=0)
    error_message = models.TextField('失败原因', blank=True)

    class Meta:
        db_table = 'zz_pro_openclaw_agent_operation'
        verbose_name = verbose_name_plural = 'OpenClaw Agent操作记录'


class ZZProOpenclawCapacityAlert(BaseModel):
    """OpenClaw 容量预警发送记录，用于按日去重。"""

    class AlertType(models.TextChoices):
        FORECAST = 'forecast', '预测容量不足'
        OCCUPANCY = 'occupancy', '席位占用率'

    alert_type = models.CharField('预警类型', max_length=16, choices=AlertType.choices)
    threshold = models.PositiveSmallIntegerField('预警阈值', default=0)
    alert_date = models.DateField('预警日期')
    total_capacity = models.PositiveIntegerField('总席位数')
    occupied_capacity = models.PositiveIntegerField('已占用席位数')
    forecast_new_users = models.PositiveIntegerField('未来三日预测新增数', default=0)
    message = models.TextField('预警内容')

    class Meta:
        db_table = 'zz_pro_openclaw_capacity_alert'
        verbose_name = verbose_name_plural = 'OpenClaw容量预警记录'
        constraints = [
            models.UniqueConstraint(
                fields=['alert_type', 'threshold', 'alert_date'],
                name='uniq_oc_capacity_alert_daily',
            ),
        ]
