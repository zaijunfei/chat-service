"""网页和小程序共用的微信用户创建锁。"""

import hashlib
import logging
from contextlib import contextmanager

from redis.exceptions import RedisError

from django_ext.exceptions import InternalException

logger = logging.getLogger(__name__)

LOCK_TIMEOUT_SECONDS = 60
LOCK_WAIT_SECONDS = 10


@contextmanager
def wechat_user_lock(unionid: str, openid: str = ''):
    """进入时产出 True 表示持有锁，False 表示等待超时、未持有锁（此时不执行收尾释放）。

    等待超时通常是并发的另一个请求正在建号，调用方应回查数据库后再决定是否报错。
    """
    # 没有 unionid 的网页授权按其应用内 OpenID 互斥。
    identity_type, identity = ('unionid', unionid) if unionid else ('web_openid', openid)
    if not identity:
        raise ValueError('unionid or openid is required')
    digest = hashlib.sha256(identity.encode('utf-8')).hexdigest()
    from django_redis import get_redis_connection

    try:
        lock = get_redis_connection('default').lock(
            f'wechat:user_sync:{identity_type}:{digest}', timeout=LOCK_TIMEOUT_SECONDS,
        )
        acquired = lock.acquire(blocking=True, blocking_timeout=LOCK_WAIT_SECONDS)
    except RedisError as exc:
        logger.exception('微信用户同步锁获取失败')
        raise InternalException(code='48005', detail='用户同步暂不可用，请稍后重试') from exc
    if not acquired:
        logger.warning('微信用户同步锁等待超时 identity_type=%s', identity_type)
        yield False
        return

    try:
        yield True
    finally:
        # redis-py 使用持有者令牌释放，避免误删已被其他请求持有的锁。
        # 业务已执行完成，释放失败只影响并发窗口，不能让调用方误以为操作失败；
        # 锁会在超时后自动过期，留日志便于排查过期时间是否偏短。
        try:
            released = lock.release()
        except RedisError:
            logger.exception('微信用户同步锁释放失败，等待锁超时自动过期')
        else:
            if released is False:
                logger.warning('微信用户同步锁已过期，未由当前请求释放')
