"""OCR provider 状态：当前 provider 与探针连续失败次数。

Redis 键（{env} 取 settings.ENVIRONMENT，避免测试/预发/生产串档）：

- ``ocr:provider:{env}``          永久闩锁，当前生效的 provider
- ``ocr:probe:{env}:{provider}``  探针连续失败次数，7 天过期

所有 Redis 读写都必须容错：读失败按配置默认值走，写失败只记日志，不能影响业务。
"""

from __future__ import annotations

import json
import logging
import time

from django.conf import settings

from app.libs.ocr.types import PROVIDER_BAIDU, PROVIDER_ALIYUN, SUPPORTED_PROVIDERS

logger = logging.getLogger(__name__)

PROVIDER_KEY = 'ocr:provider:{env}'


def _env() -> str:
    return str(getattr(settings, 'ENVIRONMENT', 0))


def _redis():
    """单独抽出来，便于测试替换与延迟连接。"""
    from django_redis import get_redis_connection

    return get_redis_connection('default')


def _provider_key() -> str:
    return PROVIDER_KEY.format(env=_env())


def default_provider() -> str:
    configured = str(
        getattr(settings, 'OCR_PRIMARY_PROVIDER', PROVIDER_BAIDU) or PROVIDER_BAIDU
    ).strip().lower()
    return configured if configured in SUPPORTED_PROVIDERS else PROVIDER_BAIDU


def provider_state() -> dict | None:
    """读取闩锁内容；没有闩锁、内容损坏或 Redis 不可用时返回 None。"""
    try:
        raw = _redis().get(_provider_key())
    except Exception:
        logger.exception('ocr_provider_state_read_failed')
        return None
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode('utf-8', 'ignore')
    try:
        state = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning('ocr_provider_state_invalid raw=%s', str(raw)[:200])
        return None
    return state if isinstance(state, dict) else None


def active_provider() -> str:
    """当前应使用的 provider：Redis 闩锁优先，其次 settings 默认值。"""
    state = provider_state() or {}
    provider = str(state.get('provider') or '').strip().lower()
    return provider if provider in SUPPORTED_PROVIDERS else default_provider()


def set_provider(provider: str, *, reason: str = '', code=None, nx: bool = True) -> bool:
    """写 provider 状态。

    :param nx: True 只在没有状态时写入（自动闩锁，不覆盖人工结论）；
               False 强制覆盖（运维手工切换）。
    """
    provider = str(provider or '').strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError(f'不支持的 OCR provider: {provider}')
    payload = json.dumps({
        'provider': provider,
        'reason': reason,
        'code': None if code is None else str(code),
        'at': int(time.time()),
    }, ensure_ascii=False)
    try:
        return bool(_redis().set(_provider_key(), payload, nx=nx))
    except Exception:
        logger.exception('ocr_provider_state_write_failed provider=%s', provider)
        return False


def latch_provider(provider: str, *, reason: str, code=None, reason_prefix: str = '',
                   nx: bool = True) -> bool:
    """自动切换到 provider，返回「当前已处于该自动切换状态」。

    nx=True 时不覆盖已有状态（人工 reset、别的自动切换都能挡住它）。写不进去时再读一次
    Redis：若现有状态正好是同一 provider 且 reason 以 ``reason_prefix`` 开头，说明这次
    自动切换早已生效（并发或上一轮写过），同样返回 True。

    ``reason_prefix`` 为空表示「任何自动/人工状态都算」，调用方应尽量给出明确前缀，
    否则人工状态也会被误判成本次切换成功。
    """
    if set_provider(provider, reason=reason, code=code, nx=nx):
        return True
    if not nx:
        return False

    state = provider_state() or {}
    return (
        state.get('provider') == provider
        and str(state.get('reason') or '').startswith(reason_prefix)
    )


def latch(result, *, scene: str = '') -> bool:
    """尝试因额度耗尽自动切到阿里云，或确认 Redis 中已有额度闩锁。"""
    from app.libs.ocr.ocr_constants import normalize_code

    reason = f'quota:{scene or "-"}:{normalize_code(result.error_code)}'
    return latch_provider(
        PROVIDER_ALIYUN,
        reason=reason,
        code=result.error_code,
        reason_prefix='quota:',
    )
