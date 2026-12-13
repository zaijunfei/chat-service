"""阿里云全文识别高精版 RecognizeAdvanced，对应百度通用文字识别（高精度版）。

业务和探针使用同一接口，固定开启旋转校正并返回 OcrResult。

SDK 依赖延迟导入：未安装/未配置时返回明确的错误码，不影响只跑百度探针的环境。
"""

from __future__ import annotations

import io
import json
import logging
import threading

from django.conf import settings

from app.libs.ocr.types import PROVIDER_ALIYUN, OcrResult

logger = logging.getLogger(__name__)

DEFAULT_ENDPOINT = 'ocr-api.cn-hangzhou.aliyuncs.com'
CONNECT_TIMEOUT_MS = 1000 * 20
READ_TIMEOUT_MS = 1000 * 30
MAX_URL_LENGTH = 2048
MAX_BODY_BYTES = 10 * 1024 * 1024

_client = None
_client_lock = threading.Lock()


def _error(code: str, message: str = '') -> OcrResult:
    return OcrResult(provider=PROVIDER_ALIYUN, error_code=f'ALIYUN_{code}', error_msg=message)


def _get_client():
    """创建并复用 SDK 客户端。"""
    global _client
    if _client is not None:
        return _client
    with _client_lock:
        if _client is not None:
            return _client
        access_key_id = getattr(settings, 'ALIYUN_OCR_ACCESS_KEY_ID', '') or ''
        access_key_secret = getattr(settings, 'ALIYUN_OCR_ACCESS_KEY_SECRET', '') or ''
        if not access_key_id or not access_key_secret:
            raise RuntimeError('ALIYUN_OCR_ACCESS_KEY_ID/SECRET 未配置')

        from alibabacloud_ocr_api20210707.client import Client
        from alibabacloud_tea_openapi import models as open_api_models

        config = open_api_models.Config(
            access_key_id=access_key_id,
            access_key_secret=access_key_secret,
        )
        config.endpoint = getattr(settings, 'ALIYUN_OCR_ENDPOINT', '') or DEFAULT_ENDPOINT
        _client = Client(config)
        return _client


def _sort_key(item: dict, index: int) -> tuple:
    """按行的最小 y 坐标排序，保证与百度一致的自上而下顺序。"""
    positions = item.get('pos') or []
    ys = [pos.get('y') for pos in positions if isinstance(pos, dict) and pos.get('y') is not None]
    return (min(ys) if ys else 0, index)


def _lines_from_payload(payload: dict) -> list[str]:
    words = payload.get('prism_wordsInfo')
    if not words:
        content = payload.get('content') or ''
        return [line for line in str(content).split('\n') if line.strip()]
    ordered = sorted(
        ((index, item) for index, item in enumerate(words) if isinstance(item, dict)),
        key=lambda pair: _sort_key(pair[1], pair[0]),
    )
    lines = []
    for _, item in ordered:
        word = str(item.get('word') or '').strip()
        if word:
            lines.append(word)
    return lines


class AliyunProvider:
    """全文识别高精版 https://help.aliyun.com/zh/ocr/developer-reference/api-ocr-api-2021-07-07-recognizeadvanced"""

    def recognize(self, image_file=None, image_file_url=None) -> OcrResult:
        if image_file_url and len(str(image_file_url)) > MAX_URL_LENGTH:
            return _error('URL_TOO_LONG', f'url 长度 {len(str(image_file_url))} 超过 {MAX_URL_LENGTH}')
        if image_file is not None and len(image_file) > MAX_BODY_BYTES:
            return _error('BODY_TOO_LARGE', f'图片大小 {len(image_file)} 超过 {MAX_BODY_BYTES}')
        if not image_file and not image_file_url:
            return OcrResult(provider=PROVIDER_ALIYUN)

        try:
            client = _get_client()
            from alibabacloud_ocr_api20210707 import models as ocr_models
            from alibabacloud_tea_util import models as util_models
        except Exception as exc:
            logger.exception('aliyun_ocr_client_init_failed')
            return _error('NOT_READY', f'{type(exc).__name__}: {exc}')

        image_input = {'url': str(image_file_url)} if image_file_url else {'body': io.BytesIO(image_file)}
        request = ocr_models.RecognizeAdvancedRequest(need_rotate=True, **image_input)
        runtime = util_models.RuntimeOptions(
            autoretry=False,
            max_attempts=1,
            connect_timeout=CONNECT_TIMEOUT_MS,
            read_timeout=READ_TIMEOUT_MS,
        )
        try:
            response = client.recognize_advanced_with_options(request, runtime)
        except Exception as exc:
            code = getattr(exc, 'code', None) or type(exc).__name__
            message = getattr(exc, 'message', None) or str(exc)
            status = getattr(exc, 'status_code', None)
            logger.warning(
                'aliyun_ocr_call_failed code=%s status=%s message=%s', code, status, message,
            )
            return _error(str(code), str(message))

        payload = _parse_body(getattr(response, 'body', None))
        if isinstance(payload, OcrResult):
            return payload
        return OcrResult(provider=PROVIDER_ALIYUN, lines=_lines_from_payload(payload), raw=payload)


def _parse_body(body) -> dict | OcrResult:
    data = getattr(body, 'data', None)
    if data is None and isinstance(body, dict):
        data = body.get('Data') or body.get('data')
    if isinstance(data, (bytes, bytearray)):
        data = data.decode('utf-8', 'ignore')
    if isinstance(data, dict):
        return data
    if not data:
        return _error('EMPTY_BODY', '阿里云返回 data 为空')
    try:
        payload = json.loads(data)
    except (TypeError, ValueError) as exc:
        return _error('INVALID_BODY', f'data 不是合法 JSON: {exc}')
    if not isinstance(payload, dict):
        return _error('INVALID_BODY', f'data 结构异常: {type(payload).__name__}')
    return payload
