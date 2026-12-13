"""CoLearn 模型健康状态：MySQL 持久保存，Redis 提供快速读取。"""

import json
import logging

from django_redis import get_redis_connection

from zhizhou_pro.models import ZZModelHealthStatus
from zhizhou_pro.services.model_provider_alias import canonical_model_provider

logger = logging.getLogger(__name__)


class ModelHealthService:
    TABLE_KEY = 'colearn:model_health:v1'
    READY_KEY = 'colearn:model_health:v1:restored'
    UNAVAILABLE_SECONDS = 300

    @staticmethod
    def _field(provider: str, model_id: str) -> str:
        return json.dumps(
            [canonical_model_provider(provider), model_id],
            ensure_ascii=False, separators=(',', ':'),
        )

    @classmethod
    def _database_unavailable(cls, provider: str, model_id: str) -> bool:
        available = ZZModelHealthStatus.objects.filter(
            model_provider=canonical_model_provider(provider), model_id=model_id,
        ).values_list('available', flat=True).first()
        return available is False

    @classmethod
    def _restore_redis(cls, redis) -> None:
        """Redis 表丢失时，从 MySQL 重建；已有字段保留并发轮询的新结果。"""
        with redis.lock(f'{cls.TABLE_KEY}:restore_lock', timeout=30, blocking_timeout=2):
            if redis.get(cls.READY_KEY) and redis.exists(cls.TABLE_KEY):
                return
            rows = ZZModelHealthStatus.objects.values_list(
                'model_provider', 'model_id', 'available',
                'unavailable_until', 'revision',
            )
            pipe = redis.pipeline(transaction=True)
            pipe.hsetnx(cls.TABLE_KEY, '_meta', '1')
            for provider, model_id, available, deadline, revision in rows:
                pipe.hsetnx(cls.TABLE_KEY, cls._field(provider, model_id), json.dumps({
                    'available': available,
                    'unavailable_until': deadline,
                    'revision': revision,
                }))
            pipe.set(cls.READY_KEY, '1')
            pipe.execute()

    @classmethod
    def is_unavailable(cls, provider: str, model_id: str) -> bool:
        """优先读取 Redis；表丢失时重建，Redis 不可用时直接查 MySQL。"""
        field = cls._field(provider, model_id)
        try:
            redis = get_redis_connection('default')
            raw = redis.hget(cls.TABLE_KEY, field)
            if raw is None:
                if not redis.get(cls.READY_KEY) or not redis.exists(cls.TABLE_KEY):
                    cls._restore_redis(redis)
                raw = redis.hget(cls.TABLE_KEY, field)
            if raw is not None:
                return not json.loads(raw)['available']
        except Exception:
            logger.exception('colearn_model_health_redis_read_failed provider=%s model=%s', provider, model_id)
        try:
            return cls._database_unavailable(provider, model_id)
        except Exception:
            logger.exception('colearn_model_health_database_read_failed provider=%s model=%s', provider, model_id)
            return False
