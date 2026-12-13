"""OCR 统一入口：每家最多尝试三次，百度失败后单向兜底到阿里云。"""

from __future__ import annotations

import logging
import threading

from app.libs.ocr.alerting import build_failure_message, notify
from app.libs.ocr.aliyun_provider import AliyunProvider
from app.libs.ocr.baidu_provider import SDK_EXCEPTION_CODE, BaiduProvider
from app.libs.ocr.ocr_constants import MAX_RETRIES, is_quota_code, should_fallback
from app.libs.ocr.switch_state import active_provider, latch
from app.libs.ocr.types import (
    PROVIDER_ALIYUN,
    PROVIDER_BAIDU,
    OcrResult,
)

logger = logging.getLogger(__name__)

_provider_lock = threading.Lock()
_baidu_provider: BaiduProvider | None = None


def _baidu() -> BaiduProvider:
    """进程内复用 aip 客户端：避免每次调用都重新拉取 access_token。"""
    global _baidu_provider
    if _baidu_provider is None:
        with _provider_lock:
            if _baidu_provider is None:
                _baidu_provider = BaiduProvider()
    return _baidu_provider


def _call_baidu(**kwargs) -> OcrResult:
    return _baidu().recognize(**kwargs)


def _call_aliyun(**kwargs) -> OcrResult:
    return AliyunProvider().recognize(**kwargs)


# 测试可直接 patch 这个映射，替换 provider 实现
PROVIDER_CALLS = {
    PROVIDER_BAIDU: _call_baidu,
    PROVIDER_ALIYUN: _call_aliyun,
}


class OcrService:

    @classmethod
    def recognize(
            cls,
            *,
            image_file=None,
            image_file_url=None,
            scene: str = '',
            options: dict | None = None,
            user_id: int | str | None = None,
            message_no: str | None = None,
    ) -> OcrResult:
        primary = active_provider()
        kwargs = {'image_file': image_file, 'image_file_url': image_file_url}

        result = cls._call_with_retries(primary, kwargs, options)
        if result.succeeded:
            return result

        alert_context = {
            'scene': scene,
            'user_id': user_id,
            'message_no': message_no,
            'image_url': image_file_url,
        }
        bad_input = primary == PROVIDER_BAIDU and not should_fallback(result.error_code)
        if bad_input or primary == PROVIDER_ALIYUN:
            if bad_input:
                logger.info(
                    'ocr_bad_input provider=%s code=%s scene=%s msg=%s',
                    primary, result.error_code, scene, result.error_msg,
                )
            else:
                logger.error(
                    'ocr_failed provider=%s code=%s scene=%s msg=%s',
                    primary, result.error_code, scene, result.error_msg,
                )
            notify(
                build_failure_message(result, bad_input=bad_input, **alert_context),
                code=f'{primary}:{result.error_code}',
                provider=primary,
            )
            return result

        latched = False
        if is_quota_code(result.error_code):
            latched = latch(result, scene=scene)

        fallback = cls._call_with_retries(PROVIDER_ALIYUN, kwargs, options)
        if fallback.succeeded:
            fallback.switched = True
            logger.warning(
                'ocr_fallback_success code=%s scene=%s',
                result.error_code, scene,
            )
            return fallback

        logger.error(
            'ocr_double_fail code=%s fallback_code=%s scene=%s',
            result.error_code, fallback.error_code, scene,
        )
        alert_code = f'{primary}:{result.error_code}'
        if latched:
            alert_code = f'{alert_code}:switched'
        notify(
            build_failure_message(result, fallback, latched=latched, **alert_context),
            code=alert_code,
            provider=primary,
        )
        return result

    @classmethod
    def _call_with_retries(cls, provider: str, kwargs: dict, options: dict | None) -> OcrResult:
        for _ in range(MAX_RETRIES):
            result = cls._call(provider, kwargs, options)
            if result.succeeded or (provider == PROVIDER_BAIDU and not should_fallback(result.error_code)):
                return result
        return result

    @staticmethod
    def _call(provider: str, kwargs: dict, options: dict | None) -> OcrResult:
        # options 是百度专属参数，provider 为阿里云时不传
        if provider == PROVIDER_BAIDU and options:
            kwargs = {**kwargs, 'options': options}
        try:
            return PROVIDER_CALLS[provider](**kwargs)
        except Exception as exc:
            logger.exception('ocr_provider_call_failed provider=%s', provider)
            code = SDK_EXCEPTION_CODE if provider == PROVIDER_BAIDU else f'ALIYUN_{SDK_EXCEPTION_CODE}'
            return OcrResult(provider=provider, error_code=code, error_msg=f'{type(exc).__name__}: {exc}')
