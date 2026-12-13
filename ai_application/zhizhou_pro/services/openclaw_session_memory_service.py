import logging
import threading

import requests
from django.conf import settings

from app.libs.ding_robot import send_dingtalk_message_by_env2
from django_ext.utils.date_utils import now_str
from zhizhou_pro.models import ZZConversation, ZZMessage
from zhizhou_pro.services.openclaw_gateway_service import (
    OpenClawGatewayConfigurationError,
    get_openclaw_gateway_url_for_user,
)

logger = logging.getLogger(__name__)

SESSION_MEMORY_FLUSH_ROUTE = '/plugins/session-memory-flush/new'
SESSION_MEMORY_FLUSH_TIMEOUT = 120
SESSION_MEMORY_FLUSH_ALERT_MOBILES = ['15298836751']


def _get_last_guihua_conversation(user, exclude_conversation_no: str):
    return ZZConversation.objects.filter(
        user=user,
        scene='openclaw_guihua_chat',
        is_deleted=False,
    ).exclude(
        conversation_no=exclude_conversation_no,
    ).order_by('-id').first()


def _flush_session_memory(user_id: int, session_key: str, gateway_url: str | None = None) -> None:
    """将会话记忆发送到用户当前绑定的网关。"""
    resp = requests.post(
        f'{gateway_url or get_openclaw_gateway_url_for_user(user_id)}{SESSION_MEMORY_FLUSH_ROUTE}',
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {settings.OPENCLAW_TOKEN}',
        },
        json={'sessionKey': session_key},
        timeout=SESSION_MEMORY_FLUSH_TIMEOUT,
    )
    resp.raise_for_status()


def _get_session_memory_gateway_url(user_id: int) -> str | None:
    """获取记忆落盘网关；不存在有效关系时返回 None。"""
    try:
        return get_openclaw_gateway_url_for_user(user_id)
    except OpenClawGatewayConfigurationError as error:
        logger.info(
            'guihua_session_memory_flush_skipped_missing_gateway_relation '
            'user_id=%s err=%s',
            user_id,
            error,
        )
        return None


def _format_session_memory_flush_error(error: Exception) -> str:
    if isinstance(error, requests.HTTPError) and error.response is not None:
        response = error.response
        body = (response.text or '').strip()
        if len(body) > 500:
            body = body[:500] + '...'
        detail = f'status_code={response.status_code}'
        if body:
            detail = f'{detail}, response={body}'
        return detail
    return str(error) or error.__class__.__name__


def _get_last_conversation_message(conversation: ZZConversation | None):
    if not conversation:
        return None
    return ZZMessage.objects.filter(
        conversation=conversation,
        is_deleted=False,
    ).exclude(
        status='replaced',
    ).order_by('-id').first()


def _send_session_memory_flush_alert(user, conversation: ZZConversation, session_key: str, error: Exception) -> None:
    last_message = _get_last_conversation_message(conversation)
    agent_id = getattr(user, 'openclaw_agent_id', '') or '-'
    message_id = getattr(last_message, 'message_no', '') or '-'
    question = getattr(last_message, 'query', '') or 'OpenClaw session memory flush'
    msg = (
        "❌【知舟CoLearn】OpenClaw session memory flush 接口异常\n"
        "\n"
        f"会话ID：{session_key or '-'}\n"
        f"agent_id：{agent_id}\n"
        f"Session_id：{conversation.conversation_no if conversation else '-'}\n"
        f"消息id：{message_id}\n"
        f"发生时间：{now_str()}\n"
        f"提问：{question}\n"
        f"错误：OpenClaw session memory flush 接口调用失败：{_format_session_memory_flush_error(error)}\n"
        f"命令：_flush_session_memory(session_key={session_key})"
    )
    send_dingtalk_message_by_env2(
        msg,
        at_all=False,
        at_mobiles=SESSION_MEMORY_FLUSH_ALERT_MOBILES,
    )


def maybe_flush_guihua_session_memory_on_new_conversation(user, new_conversation_no: str) -> None:
    """新建规划 Chat 会话后，异步将上一会话的 OpenClaw session memory 落盘。"""
    last_conversation = _get_last_guihua_conversation(user, new_conversation_no)
    if not last_conversation:
        return

    session_key = f'user_{user.id}_{last_conversation.conversation_no}'
    gateway_url = _get_session_memory_gateway_url(user.id)
    if gateway_url is None:
        return

    def _run():
        try:
            _flush_session_memory(user.id, session_key, gateway_url=gateway_url)
            logger.info(
                'guihua_session_memory_flush_success user_id=%s session_key=%s',
                user.id,
                session_key,
            )
        except Exception as e:
            logger.exception(
                'guihua_session_memory_flush_failed user_id=%s session_key=%s err=%s',
                user.id,
                session_key,
                e,
            )
            _send_session_memory_flush_alert(user, last_conversation, session_key, e)

    threading.Thread(target=_run, daemon=True).start()
