"""OCR 告警唯一出口：环境闸 + 去重 + 异步发送。

业务 OCR 因输入异常提前终止或耗尽可用尝试后失败时发钉钉并 @ 值班人。
普通失败和自动切换确认各自按 provider 与错误码去重，窗口为 300s。

本地与 CI 默认只打日志、不调钉钉；所有 OCR 告警都必须走 ``notify()``。
"""

from __future__ import annotations

import logging
import threading

from django.conf import settings
from django.core.cache import cache

from app.libs.ocr.ocr_constants import MAX_RETRIES, code_name, normalize_code
from app.libs.ocr.types import provider_label

logger = logging.getLogger(__name__)

ALERT_DEDUP_SECONDS = 300
DEFAULT_MOBILES = '15051567329,18351173659，18795873976'
SCENE_LABELS = {
    'mp_photo_study': '小程序拍照学习',
    'intent_recognition': '意图识别',
    'qa_summary_prepare': '答疑总结准备',
    'malicious_scan': '恶意攻击扫描',
    'essay_writing_ocr': '英语作文批改',
    'essay_review_ocr': '英语作文批改',
    'solve_question': '解题助手',
    'complex_sentence_analysis': '英语长难句分析',
    'ocr_result': '通用 OCR API',
    'console_ocr_result': 'OCR 测试页',
    'console_chat_app_submit': '知舟问答调试页-解题助手',
}


def _env() -> str:
    return str(getattr(settings, 'ENVIRONMENT', 0))


def alert_mobiles() -> list[str]:
    configured = getattr(settings, 'OCR_ALERT_MOBILES', None) or DEFAULT_MOBILES
    candidates = (
        configured if isinstance(configured, (list, tuple))
        else str(configured).split(',')
    )
    return [str(mobile).strip() for mobile in candidates if str(mobile).strip()]


def dedup_key(code, provider: str = '') -> str:
    return f'ocr:alert:once:{_env()}:{provider or "-"}:{code}'


def _dedup_passed(key: str, timeout: int) -> bool:
    try:
        return bool(cache.add(key, 1, timeout=timeout))
    except Exception:
        # Redis 故障不能把告警一起吞掉
        logger.exception('ocr_alert_dedup_failed key=%s', key)
        return True


def _run_async(func, *args, **kwargs) -> None:
    """异步执行；测试中可替换为同步调用。"""
    threading.Thread(target=func, args=args, kwargs=kwargs, daemon=True).start()


def environment_label() -> str:
    environment = getattr(settings, 'ENVIRONMENT', 0)
    if environment == getattr(settings, 'ENV_PRODUCT', 2):
        return '生产环境'
    if environment == getattr(settings, 'ENV_TEST', 1):
        return '测试环境'
    return '本地环境'


def _code_text(result) -> str:
    code = normalize_code(result.error_code)
    return f'{code} {code_name(code)}'.strip()


def build_failure_message(
        primary,
        fallback=None,
        *,
        latched: bool = False,
        bad_input: bool = False,
        scene: str = '',
        user_id: int | str | None = None,
        message_no: str | None = None,
        image_url: str | None = None,
) -> str:
    """组装输入异常或重试耗尽后的告警正文。

    :param fallback: 兜底厂商的最终失败结果；None 表示没有尝试兜底
    :param latched: 是否已因额度耗尽永久切到阿里云
    :param bad_input: 百度返回输入类错误，已停止重试和兜底
    """
    primary_label = provider_label(primary.provider)
    if bad_input:
        title = '【OCR 输入异常·百度和阿里云均无法正常处理】'
    elif fallback is not None:
        fallback_label = provider_label(fallback.provider)
        title = f'【OCR 双挂·{primary_label}和{fallback_label}各连续 {MAX_RETRIES} 次失败】'
    else:
        title = f'【OCR 调用异常·{primary_label}连续 {MAX_RETRIES} 次失败】'

    lines = [
        title,
        f'环境：{environment_label()}',
        f'场景：{SCENE_LABELS.get(scene, scene or "-")}',
        f'用户ID：{user_id or "-"}',
        f'消息ID：{message_no or "-"}',
        f'图片链接：{image_url or "-"}',
        f'主用：{primary_label} {_code_text(primary)}',
        f'错误信息：{primary.error_msg or "-"}',
    ]
    if bad_input:
        lines.append('兜底：按图片或参数异常判定，跳过阿里云调用')
    elif fallback is not None:
        lines.append(f'兜底：{fallback_label} {_code_text(fallback)}')
    lines.append('影响：OCR 结果为空')
    if latched:
        lines.append('切换状态：已自动永久切到阿里云')
    return '\n'.join(lines)


def _send(message: str, at_mobiles=()) -> None:
    try:
        # 沿用原有的通用告警群（与改造前的百度 OCR 告警一致），不新建群
        from app.libs.ding_robot import send_dingtalk_message_by_env2

        send_dingtalk_message_by_env2(
            message, at_all=False, at_mobiles=list(at_mobiles or []),
        )
    except Exception:
        logger.exception('ocr_alert_send_failed')


def notify(
        message: str,
        *,
        code=None,
        provider: str = '',
        at_mobiles=None,
        dedup: int = ALERT_DEDUP_SECONDS,
        force: bool = False,
    synchronous: bool = False,
) -> bool:
    """处理 OCR 告警，返回是否进入发送流程。

    :param code: 错误码，用于去重键；同一个码在 dedup 秒内只发一次
    :param at_mobiles: 默认 None 表示 @ ``settings.OCR_ALERT_MOBILES`` 里的全部号码
    :param force: 跳过去重（探针恢复通知等一次性事件）
    :param synchronous: 等钉钉发送调用结束后再返回，供短生命周期的命令使用
    """
    logger.warning('%s', message)
    if code is not None and not force and not _dedup_passed(dedup_key(code, provider), dedup):
        logger.info('ocr_alert_deduped code=%s provider=%s', code, provider)
        return False

    target_mobiles = alert_mobiles() if at_mobiles is None else list(at_mobiles)
    try:
        if synchronous:
            _send(message, at_mobiles=target_mobiles)
        else:
            _run_async(_send, message, at_mobiles=target_mobiles)
    except Exception:
        logger.exception('ocr_alert_dispatch_failed code=%s provider=%s', code, provider)
        return False
    return True
