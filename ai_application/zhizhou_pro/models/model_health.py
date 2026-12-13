from django.db import models

from app.models import BaseModel


class ZZModelHealthStatus(BaseModel):
    """CoLearn 模型健康状态的持久副本。"""

    model_provider = models.CharField('模型提供方', max_length=32)
    model_id = models.CharField('模型ID', max_length=128)
    available = models.BooleanField('是否可用', default=True)
    unavailable_until = models.BigIntegerField('不可用截止时间戳', default=0)
    revision = models.PositiveBigIntegerField('状态版本', default=0)

    class Meta:
        db_table = 'zz_pro_model_health_status'
        verbose_name = verbose_name_plural = 'CoLearn 模型健康状态'
        constraints = [
            models.UniqueConstraint(
                fields=['model_provider', 'model_id'],
                name='uniq_zz_model_health_provider_model',
            ),
        ]
