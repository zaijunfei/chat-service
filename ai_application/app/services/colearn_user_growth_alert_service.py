"""知舟 CoLearn 用户新增异常告警。

触发：新建 CoLearn 用户时 Redis 做 10 分钟窗口计数；
窗口内达到软阈值且距上次完整检查已满 10 分钟时，做一次完整检查。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Callable

from django.core.cache import cache
from django.utils import timezone
from django_redis import get_redis_connection

from app.services.zhizhou_user_console_service import (
    COLEARN_SCOPE,
    OPEN_API_FROM_TYPE,
    ZhizhouUserConsoleService,
)

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 10 * 60
FULL_CHECK_INTERVAL_SECONDS = 10 * 60
SOFT_THRESHOLD = 30

MILD_WINDOW = timedelta(minutes=10)
MILD_THRESHOLD = 30
MILD_COOLDOWN_SECONDS = 15 * 60

SEVERE_WINDOW = timedelta(hours=1)
SEVERE_THRESHOLD = 100
SEVERE_COOLDOWN_SECONDS = 30 * 60

REDIS_WINDOW_COUNT_KEY = 'colearn_user_growth:window_count'
REDIS_WINDOW_SKIP_KEY = 'colearn_user_growth:window_skip'
CACHE_FULL_CHECK_GATE_KEY = 'colearn_user_growth:full_check_gate'
CACHE_MILD_COOLDOWN_KEY = 'colearn_user_growth_alert:mild'
CACHE_SEVERE_COOLDOWN_KEY = 'colearn_user_growth_alert:severe'

ALERT_AT_MOBILES = ['15051567329']


def _format_time(value: datetime | None = None) -> str:
    value = value or timezone.now()
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime('%Y-%m-%d %H:%M:%S')


def should_track_user(user) -> bool:
    """与用户信息后台 CoLearn 口径一致：排除 Open API 与测试用户。"""
    if user is None:
        return False
    nickname = getattr(user, 'nickname', '') or ''
    from_type = getattr(user, 'from_type', '') or ''
    if from_type == OPEN_API_FROM_TYPE:
        return False
    if '测试用户' in nickname:
        return False
    return True


def count_new_colearn_users(since: datetime) -> int:
    return (
        ZhizhouUserConsoleService(COLEARN_SCOPE)
        .user_queryset()
        .filter(add_time__gte=since)
        .count()
    )


def _build_message(level: str, count: int, threshold: int, window_label: str, now: datetime) -> str:
    title = '轻度' if level == 'mild' else '重度'
    return (
        f'【知舟CoLearn用户新增异常·{title}】\n'
        f'时间：{_format_time(now)}\n'
        f'{window_label}新增{count}人 ≥ {threshold}人'
    )


def run_full_check(
    now: datetime | None = None,
    *,
    count_fn: Callable[[datetime], int] | None = None,
    cache_backend=None,
    send_fn: Callable | None = None,
) -> str | None:
    """完整检查：优先重度，再轻度。返回发出的级别或 None。"""
    now = now or timezone.now()
    count_fn = count_fn or count_new_colearn_users
    cache_backend = cache if cache_backend is None else cache_backend
    if send_fn is None:
        from app.libs.ding_robot import send_dingtalk_message_by_env2

        def send_fn(message):
            return send_dingtalk_message_by_env2(
                message,
                at_mobiles=ALERT_AT_MOBILES,
                append_at_text=True,
            )

    count_10m = count_fn(now - MILD_WINDOW)
    count_60m = count_fn(now - SEVERE_WINDOW)
    in_severe_cooldown = bool(cache_backend.get(CACHE_SEVERE_COOLDOWN_KEY))

    if count_60m >= SEVERE_THRESHOLD:
        if in_severe_cooldown:
            logger.info(
                'colearn_user_growth_alert_severe_cooldown count_60m=%s',
                count_60m,
            )
            return None
        acquired = cache_backend.add(
            CACHE_SEVERE_COOLDOWN_KEY, 1, timeout=SEVERE_COOLDOWN_SECONDS,
        )
        if not acquired:
            return None
        message = _build_message(
            'severe', count_60m, SEVERE_THRESHOLD, '最近60分钟', now,
        )
        try:
            send_fn(message)
        except Exception:
            cache_backend.delete(CACHE_SEVERE_COOLDOWN_KEY)
            logger.exception(
                'colearn_user_growth_alert_send_failed level=severe count=%s',
                count_60m,
            )
            return None
        logger.info('colearn_user_growth_alert_sent level=severe count=%s', count_60m)
        return 'severe'

    if count_10m >= MILD_THRESHOLD:
        if in_severe_cooldown:
            logger.info(
                'colearn_user_growth_alert_mild_blocked_by_severe count_10m=%s',
                count_10m,
            )
            return None
        acquired = cache_backend.add(
            CACHE_MILD_COOLDOWN_KEY, 1, timeout=MILD_COOLDOWN_SECONDS,
        )
        if not acquired:
            logger.info(
                'colearn_user_growth_alert_mild_cooldown count_10m=%s',
                count_10m,
            )
            return None
        message = _build_message(
            'mild', count_10m, MILD_THRESHOLD, '最近10分钟', now,
        )
        try:
            send_fn(message)
        except Exception:
            cache_backend.delete(CACHE_MILD_COOLDOWN_KEY)
            logger.exception(
                'colearn_user_growth_alert_send_failed level=mild count=%s',
                count_10m,
            )
            return None
        logger.info('colearn_user_growth_alert_sent level=mild count=%s', count_10m)
        return 'mild'

    logger.info(
        'colearn_user_growth_alert_below_threshold count_10m=%s count_60m=%s',
        count_10m, count_60m,
    )
    return None


def _window_ttl(redis_client) -> int:
    ttl = redis_client.ttl(REDIS_WINDOW_COUNT_KEY)
    if ttl is None or ttl < 0:
        return WINDOW_SECONDS
    return int(ttl) or WINDOW_SECONDS


def _ensure_window_expire(redis_client) -> None:
    """INCR 后若 key 没有 TTL，补上过期时间，避免计数窗口永不归零。"""
    ttl = redis_client.ttl(REDIS_WINDOW_COUNT_KEY)
    if ttl is None or ttl < 0:
        redis_client.expire(REDIS_WINDOW_COUNT_KEY, WINDOW_SECONDS)


def _reset_window(redis_client) -> None:
    redis_client.delete(REDIS_WINDOW_COUNT_KEY, REDIS_WINDOW_SKIP_KEY)


def on_colearn_user_created(
    user=None,
    *,
    redis_client=None,
    cache_backend=None,
    enqueue_full_check: Callable | None = None,
) -> dict:
    """新建 CoLearn 用户后的入口：窗口计数，必要时排队完整检查。"""
    if user is not None and not should_track_user(user):
        return {'tracked': False}

    redis_client = redis_client or get_redis_connection('default')
    cache_backend = cache if cache_backend is None else cache_backend

    count = int(redis_client.incr(REDIS_WINDOW_COUNT_KEY))
    _ensure_window_expire(redis_client)

    if count < SOFT_THRESHOLD:
        return {'tracked': True, 'count': count, 'action': 'count'}

    if redis_client.get(REDIS_WINDOW_SKIP_KEY):
        return {'tracked': True, 'count': count, 'action': 'skip_window'}

    # 完整检查闸门：10 分钟内只允许一次。
    acquired = cache_backend.add(
        CACHE_FULL_CHECK_GATE_KEY, 1, timeout=FULL_CHECK_INTERVAL_SECONDS,
    )
    if not acquired:
        redis_client.set(
            REDIS_WINDOW_SKIP_KEY, 1, ex=_window_ttl(redis_client),
        )
        logger.info(
            'colearn_user_growth_full_check_deferred count=%s', count,
        )
        return {'tracked': True, 'count': count, 'action': 'defer'}

    if enqueue_full_check is None:
        from app.tasks.auto_check_colearn_user_growth_alert import (
            auto_check_colearn_user_growth_alert,
        )
        enqueue_full_check = auto_check_colearn_user_growth_alert.delay

    try:
        enqueue_full_check()
    except Exception:
        # 入队失败时释放闸门并保留当前窗口计数，后续新增用户还可重试。
        cache_backend.delete(CACHE_FULL_CHECK_GATE_KEY)
        logger.exception('colearn_user_growth_enqueue_full_check_failed')
        return {'tracked': True, 'count': count, 'action': 'enqueue_failed'}

    _reset_window(redis_client)
    logger.info('colearn_user_growth_full_check_enqueued count=%s', count)
    return {'tracked': True, 'count': count, 'action': 'enqueue'}


def schedule_on_colearn_user_created(user) -> None:
    """在事务提交后触发，避免回滚用户仍被计数。"""
    if not should_track_user(user):
        return

    def _run():
        try:
            on_colearn_user_created(user)
        except Exception:
            logger.exception(
                'colearn_user_growth_on_created_failed user_id=%s',
                getattr(user, 'id', None),
            )

    from django.db import transaction
    try:
        transaction.on_commit(_run)
    except Exception:
        # 无事务时直接执行。
        _run()
