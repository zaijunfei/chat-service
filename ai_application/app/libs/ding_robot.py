import base64
import hashlib
import hmac
import logging
import time
import urllib.parse

import requests
import json

from django.conf import settings

logger = logging.getLogger(__name__)

DINGTALK_IMAGE_PLACEHOLDER = '[[DINGTALK_MESSAGE_IMAGES]]'
ALERT_TEXT_PREVIEW_LIMIT = 800

DINGTALK_IMAGE_THUMB_MAX_EDGE = 2400
DINGTALK_IMAGE_THUMB_PROCESS = (
    f'image/auto-orient,1/resize,l_{DINGTALK_IMAGE_THUMB_MAX_EDGE}'
)
DINGTALK_IMAGE_PORTRAIT_THUMB_PROCESS = (
    # OSS rotate 为顺时针；270° 等价于逆时针 90°。
    f'image/auto-orient,1/rotate,270/resize,l_{DINGTALK_IMAGE_THUMB_MAX_EDGE}'
)
DINGTALK_IMAGE_INFO_TIMEOUT = 1.5
_OSS_SIGNED_QUERY_KEYS = {
    'signature',
    'expires',
    'ossaccesskeyid',
    'security-token',
    'x-oss-signature',
    'x-oss-signature-version',
    'x-oss-credential',
    'x-oss-date',
    'x-oss-expires',
    'x-oss-security-token',
}

_OSS_EXTRA_IMAGE_HOSTS = frozenset({
    'oss.kaoyan-vip.cn',
    'oss.kaoyanvip.cn',
})


def _normalize_str_list(v):
    if not v:
        return []
    if isinstance(v, (str, int)):
        return [str(v)]
    if isinstance(v, (list, tuple, set)):
        out = []
        for x in v:
            if x is None:
                continue
            sx = str(x).strip()
            if sx:
                out.append(sx)
        return out
    return []


def _append_at_text(message: str, at_mobiles: list[str], at_user_ids: list[str]) -> str:
    """
    钉钉群机器人 text 消息：仅设置 atMobiles/atUserIds 有时不会在文本里出现“@xxx”，
    这里默认在文末补上 @ 文本以确保在群里可见。
    """
    msg = (message or "").rstrip()
    tags = [f"@{m}" for m in at_mobiles] + [f"@{u}" for u in at_user_ids]
    if not tags:
        return msg
    suffix = " ".join(tags)
    return f"{msg}\n{suffix}" if msg else suffix


def truncate_alert_text(text: str | None, limit: int = ALERT_TEXT_PREVIEW_LIMIT) -> str:
    """截断告警中的长文本，保留可排查的上下文。"""
    value = (text or '').strip()
    if len(value) <= limit:
        return value
    return f'{value[:limit]}…'


def _normalize_image_urls(image_urls):
    """Normalize message file objects into DingTalk-renderable image URLs."""
    urls = []
    for item in image_urls or []:
        if isinstance(item, str):
            url = item.strip()
        elif isinstance(item, dict):
            url = str(item.get('url') or item.get('file_url') or item.get('oss_url') or '').strip()
        else:
            url = ''
        if url.startswith(('http://', 'https://')) and url not in urls:
            urls.append(url)
    return urls


def _is_oss_image_url(url: str) -> bool:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
    except Exception:
        return False
    if not host:
        return False
    if host.endswith('.aliyuncs.com') or '.aliyuncs.com:' in host:
        return True
    if host in _OSS_EXTRA_IMAGE_HOSTS:
        return True
    oss_http = getattr(settings, 'OSS_HTTP', '') or ''
    if not oss_http:
        return False
    try:
        oss_host = urllib.parse.urlparse(oss_http).netloc.lower()
    except Exception:
        return False
    return bool(oss_host and host == oss_host)


def _prefer_https_url(url: str) -> str:
    """钉钉拉图更稳妥用 https；本地 OSS 外链常是 http。"""
    if url.startswith('http://'):
        return 'https://' + url[len('http://'):]
    return url


def _append_oss_process(url: str, process: str) -> str:
    """Append OSS process params; encode value so DingTalk markdown keeps commas."""
    parsed = urllib.parse.urlparse(url)
    # 钉钉 markdown 解析 ![alt](url) 时遇到未编码逗号会截断 URL，
    # 导致 x-oss-process 失效，群里仍显示原竖图。
    encoded = urllib.parse.quote(process, safe='')
    separator = '&' if parsed.query else '?'
    return f'{url}{separator}x-oss-process={encoded}'


def _oss_info_field(info: dict, key: str):
    raw = info.get(key) or {}
    if isinstance(raw, dict):
        return raw.get('value')
    return raw


def _oriented_image_size(info: dict):
    """Return display size after EXIF orientation is applied."""
    try:
        width = int(_oss_info_field(info, 'ImageWidth'))
        height = int(_oss_info_field(info, 'ImageHeight'))
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    orientation = str(_oss_info_field(info, 'Orientation') or '1').strip()
    # EXIF 5-8 会把显示宽高对调。
    if orientation in {'5', '6', '7', '8'}:
        width, height = height, width
    return width, height


def _fetch_oss_image_info(url: str):
    try:
        resp = requests.get(
            _append_oss_process(url, 'image/info'),
            timeout=DINGTALK_IMAGE_INFO_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception as e:
        logger.warning('dingtalk_oss_image_info_failed url=%s err=%s', url, e)
        return None


def _build_dingtalk_thumb_process(url: str) -> str:
    """横图直接缩略；竖图逆时针转 90°，让长边横放后再缩略。"""
    info = _fetch_oss_image_info(url)
    size = _oriented_image_size(info) if info else None
    if size and size[1] > size[0]:
        return DINGTALK_IMAGE_PORTRAIT_THUMB_PROCESS
    return DINGTALK_IMAGE_THUMB_PROCESS


def _to_dingtalk_thumbnail_url(url: str) -> str:
    """Append OSS image process params so DingTalk embeds a compact thumbnail."""
    if not url or not _is_oss_image_url(url):
        return url
    url = _prefer_https_url(url)
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return url
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    if 'x-oss-process' in query:
        return url
    # 带签名的 URL 追加处理参数会校验失败，保持原图。
    if {key.lower() for key in query} & _OSS_SIGNED_QUERY_KEYS:
        return url
    process = _build_dingtalk_thumb_process(url)
    return _append_oss_process(url, process)


def _build_dingtalk_payload(message, at_all, at_mobiles, at_user_ids, image_urls=None):
    at = {
        "isAtAll": at_all,
        **({"atMobiles": at_mobiles} if at_mobiles else {}),
        **({"atUserIds": at_user_ids} if at_user_ids else {}),
    }
    images = [
        _to_dingtalk_thumbnail_url(url)
        for url in _normalize_image_urls(image_urls)
    ]
    if images:
        image_markdown = '\n'.join(f'![用户图片]({url})' for url in images)
        if DINGTALK_IMAGE_PLACEHOLDER in (message or ''):
            markdown_text = message.replace(DINGTALK_IMAGE_PLACEHOLDER, image_markdown)
        else:
            markdown_text = f'{message}\n\n{image_markdown}' if message else image_markdown
        # 钉钉机器人支持的 Markdown 子集会折叠普通换行，使用空行分隔段落最稳定。
        markdown_lines = [
            line for line in markdown_text.replace('\r\n', '\n').split('\n')
            if line.strip()
        ]
        markdown_text = '\n\n'.join(markdown_lines)
        # Markdown 消息必须在正文中带 @ 文本，atMobiles/atUserIds 才会生效。
        at_tags = [f'@{value}' for value in [*at_mobiles, *at_user_ids]]
        missing_at_tags = [tag for tag in at_tags if tag not in markdown_text]
        if missing_at_tags:
            markdown_text = f'{markdown_text}\n\n{" ".join(missing_at_tags)}'
        return {
            'msgtype': 'markdown',
            'markdown': {'title': '知舟消息告警', 'text': markdown_text},
            'at': at,
        }
    message = (message or '').replace(DINGTALK_IMAGE_PLACEHOLDER, '').rstrip()
    return {
        'msgtype': 'text',
        'text': {'content': message},
        'at': at,
    }


def send_dingtalk_message_by_env2(
        message,
        at_all: bool = False,
        at_mobiles=None,
        at_user_ids=None,
        append_at_text: bool = True,
        image_urls=None,
):
    logger.info(message)
    if settings.ENVIRONMENT in (settings.ENV_PRODUCT, settings.ENV_TEST):
        return send_dingtalk_message(
            message,
            at_all=at_all,
            at_mobiles=at_mobiles,
            at_user_ids=at_user_ids,
            append_at_text=append_at_text,
            image_urls=image_urls,
        )


def send_chat_app2_demo_dingtalk_message(
        message,
        at_all: bool = False,
        at_mobiles=None,
        at_user_ids=None,
        append_at_text: bool = True,
        image_urls=None,
):
    """知舟问答 2.0 Demo 告警固定发送到 Demo 专属（测试）群。"""
    logger.info(message)
    if settings.ENVIRONMENT not in (settings.ENV_PRODUCT, settings.ENV_TEST):
        return None

    webhook_url = settings.CHAT_APP2_DEMO_DINGTALK_WEBHOOK
    secret = settings.CHAT_APP2_DEMO_DINGTALK_SECRET
    if not webhook_url or not secret:
        logger.error('知舟问答2.0 Demo钉钉机器人配置缺失，告警未发送')
        return None

    env_name = '生产环境' if settings.ENVIRONMENT == settings.ENV_PRODUCT else '测试环境'
    return send_dingtalk_message_with_config(
        webhook_url=webhook_url,
        secret=secret,
        message=f'【{env_name}】{message}',
        at_all=at_all,
        at_mobiles=at_mobiles,
        at_user_ids=at_user_ids,
        append_at_text=append_at_text,
        image_urls=image_urls,
    )


def is_colearn_message_debug(message) -> bool:
    """消息是否处于调试问答模式（inputs.is_debug）。"""
    return bool((getattr(message, 'inputs', None) or {}).get('is_debug'))


def send_colearn_dingtalk_for_message(
        message,
        text: str,
        *,
        at_all: bool = False,
        at_mobiles=None,
        at_user_ids=None,
        append_at_text: bool = True,
):
    """按消息 debug 标记分流：debug 走 Demo 群，否则走正式环境机器人。"""
    send_message = (
        send_chat_app2_demo_dingtalk_message
        if is_colearn_message_debug(message)
        else send_dingtalk_message_by_env2
    )
    return send_message(
        text,
        at_all=at_all,
        at_mobiles=at_mobiles,
        at_user_ids=at_user_ids,
        append_at_text=append_at_text,
        image_urls=getattr(message, 'file_objs_list', None),
    )


def send_dingtalk_message(
        message,
        at_all: bool = False,
        at_mobiles=None,
        at_user_ids=None,
        append_at_text: bool = True,
        image_urls=None,
):
    webhook_url = settings.DINGTALK_WEBHOOK
    at_mobiles_n = _normalize_str_list(at_mobiles)
    at_user_ids_n = _normalize_str_list(at_user_ids)
    final_message = (
        _append_at_text(message, at_mobiles_n, at_user_ids_n) if append_at_text else (message or "")
    )
    # 构建钉钉消息
    data = _build_dingtalk_payload(
        final_message, at_all, at_mobiles_n, at_user_ids_n, image_urls,
    )
    # 设置请求头
    headers = {
        "Content-Type": "application/json;charset=utf-8"
    }
    sign, timestamp = sign_message()
    # 发送POST请求
    try:
        response = requests.post(
            webhook_url,
            params={'timestamp': timestamp, 'sign': sign},
            headers=headers,
            data=json.dumps(data)
        )
        return response.json()
    except Exception as e:
        logger.error(f'send_dingtalk_message_error: {e}')
        pass


def send_dingtalk_message_with_config(
        webhook_url: str,
        secret: str,
        message,
        at_all: bool = False,
        at_mobiles=None,
        at_user_ids=None,
        append_at_text: bool = True,
        image_urls=None,
):
    at_mobiles_n = _normalize_str_list(at_mobiles)
    at_user_ids_n = _normalize_str_list(at_user_ids)
    final_message = (
        _append_at_text(message, at_mobiles_n, at_user_ids_n)
        if append_at_text else (message or '')
    )
    data = _build_dingtalk_payload(
        final_message, at_all, at_mobiles_n, at_user_ids_n, image_urls,
    )
    headers = {'Content-Type': 'application/json;charset=utf-8'}
    timestamp = str(round(time.time() * 1000))
    string_to_sign = f'{timestamp}\n{secret}'
    hmac_code = hmac.new(
        secret.encode('utf-8'),
        string_to_sign.encode('utf-8'),
        digestmod=hashlib.sha256,
    ).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))

    try:
        response = requests.post(
            webhook_url,
            params={'timestamp': timestamp, 'sign': sign},
            headers=headers,
            data=json.dumps(data),
        )
        return response.json()
    except Exception as e:
        logger.error(f'send_dingtalk_message_with_config_error: {e}')


def sign_message():
    timestamp = str(round(time.time() * 1000))
    secret = settings.DINGTALK_SECRET
    secret_enc = secret.encode('utf-8')
    string_to_sign = '{}\n{}'.format(timestamp, secret)
    string_to_sign_enc = string_to_sign.encode('utf-8')
    hmac_code = hmac.new(secret_enc, string_to_sign_enc, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))

    return sign, timestamp


def send_model_switch_dingtalk_message_by_env2(
        message, at_all: bool = False, at_mobiles=None,
):
    """模型切换告警在本地仅记日志，其他环境优先使用专属群。"""
    logger.info(message)
    if settings.ENVIRONMENT == settings.ENV_LOCAL:
        return None

    if settings.MODEL_SWITCH_DINGTALK_WEBHOOK and settings.MODEL_SWITCH_DINGTALK_SECRET:
        result = send_dingtalk_message_with_config(
            webhook_url=settings.MODEL_SWITCH_DINGTALK_WEBHOOK,
            secret=settings.MODEL_SWITCH_DINGTALK_SECRET,
            message=message,
            at_all=at_all,
            at_mobiles=at_mobiles,
        )
        destination = 'dedicated'
    else:
        result = send_dingtalk_message(message, at_all=at_all, at_mobiles=at_mobiles)
        destination = 'general'
    if not isinstance(result, dict) or result.get('errcode') != 0:
        logger.error(
            'model_switch_dingtalk_send_failed destination=%s response=%s',
            destination, result,
        )
    return result
