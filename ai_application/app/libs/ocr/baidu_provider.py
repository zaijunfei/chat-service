"""百度 OCR provider：只负责调用接口并返回带错误码的 OcrResult。

告警、分类、闩锁都不在这里做，由 ``ocr_service`` / ``alerting`` 统一处理。
"""

from __future__ import annotations

import logging

from aip import AipOcr
from django.conf import settings

from app.libs.ocr.types import PROVIDER_BAIDU, OcrResult

logger = logging.getLogger(__name__)

DEFAULT_OPTIONS = {
    'detect_direction': 'true',              # 是否检测图像朝向
    'probability': 'false',                  # 是否返回每行置信度
    'multidirectional_recognize': 'false',   # 是否开启行级多方向识别
}

SDK_EXCEPTION_CODE = 'SDK_EXCEPTION'


def _build_options(options: dict | None) -> dict:
    merged = dict(DEFAULT_OPTIONS)
    merged.update(options or {})
    return merged


class BaiduProvider:
    """通用文字识别（高精度版）https://cloud.baidu.com/doc/OCR/s/7kibizyfm"""

    CONNECT_TIMEOUT_MS = 1000 * 30
    SOCKET_TIMEOUT_MS = 1000 * 30

    @classmethod
    def build_client(cls) -> AipOcr:
        """构建 SDK 客户端；探针直连时也用它。"""
        client = AipOcr(
            getattr(settings, 'BAIDU_OCR_API_ID', '') or '',
            getattr(settings, 'BAIDU_OCR_API_KEY', '') or '',
            getattr(settings, 'BAIDU_OCR_SECRET_KEY', '') or '',
        )
        # aip 默认 connect/read 都是 60s，不设置会导致故障时先干等一分钟
        client.setConnectionTimeoutInMillis(cls.CONNECT_TIMEOUT_MS)
        client.setSocketTimeoutInMillis(cls.SOCKET_TIMEOUT_MS)
        return client

    def __init__(self, client: AipOcr | None = None):
        self.client = client or self.build_client()

    def recognize(
            self,
            image_file=None,
            image_file_url=None,
            options: dict | None = None,
    ) -> OcrResult:
        if not image_file and not image_file_url:
            return OcrResult(provider=PROVIDER_BAIDU)

        payload = _build_options(options)
        try:
            if image_file:
                res = self.client.basicAccurate(image_file, options=payload)
            else:
                res = self.client.basicAccurateUrl(image_file_url, options=payload)
        except Exception as exc:
            logger.exception('baidu_ocr_call_failed')
            return OcrResult(
                provider=PROVIDER_BAIDU,
                error_code=SDK_EXCEPTION_CODE,
                error_msg=f'{type(exc).__name__}: {exc}',
            )

        if not isinstance(res, dict):
            logger.error('baidu_ocr_invalid_response:%s', res)
            return OcrResult(
                provider=PROVIDER_BAIDU,
                error_code=SDK_EXCEPTION_CODE,
                error_msg=f'返回格式异常: {type(res).__name__}',
            )

        if 'error_code' in res:
            return OcrResult(
                provider=PROVIDER_BAIDU,
                error_code=res.get('error_code'),
                error_msg=res.get('error_msg', ''),
                raw=res,
            )

        lines = [
            (item.get('words') or '')
            for item in res.get('words_result') or []
            if isinstance(item, dict)
        ]
        return OcrResult(provider=PROVIDER_BAIDU, lines=lines, raw=res)
