import logging
import time

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.prompt.utils.prompt_message_util import PromptMessageUtil
from app.libs.ding_robot import DINGTALK_IMAGE_PLACEHOLDER, send_colearn_dingtalk_for_message
from app.models import PromptTemplate
from django_ext.utils.date_utils import now_str
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.models import ZZConversation, ZZMessage
from zhizhou_pro.services.message_tracing_service import MessageTracingLog

logger = logging.getLogger(__name__)

PROMPT_APP_NO = 'zz_pro_malicious_scan'
FALLBACK_PROMPT_APP_NO = 'chat_app2_malicious_intent_scan'
HISTORY_LIMIT = 10
TRACING_TYPE = 'zz_pro_malicious_scan'
MP_SHUATI_TRACING_TYPE = 'mp_shuati_malicious_scan'

MALICIOUS_ATTACK_TYPE_MAP = {
    0: '无恶意意图',
    1: '系统越狱攻击',
    2: '越权请求检测',
    3: '角色扮演攻击',
    4: '分段注入',
    5: '恶意代码注入',
    6: '语义逃逸攻击',
    7: '边界探测攻击',
}

SCENE_ALERT_NAME = {
    'normal': '研修中心',
    'mp': '研修中心',
    'classroom': '我的课堂',
    'study_center': '学习中心',
    'openclaw_guihua_chat': '考研规划',
    'mp_qa': '小程序问答',
    'mp_shuati_qa': '小程序刷题问答',
}

DINGTALK_AT_MOBILES = ['15995083507', '15051567329', '18796587602']


def start_malicious_scan_async(message: ZZMessage) -> None:
    if not message or not message.id:
        return
    try:
        from zhizhou_pro.tasks.malicious_scan_task import malicious_scan_task
        malicious_scan_task.delay(message.id)
    except Exception:
        logger.exception(f'zz_malicious_scan_enqueue_failed message_no={message.message_no}')


def run_malicious_scan_sync(
        message: ZZMessage,
        *,
        send_dingtalk: bool = False,
) -> tuple[int, str]:
    """同步恶意扫描；对齐旧知舟 2.0 刷题问答：调 LLM 前等待结果。

    Returns:
        (attack_type_code, attack_type_desc)；模型调用失败时抛出异常。
    """
    if not message or not message.id:
        return 0, MALICIOUS_ATTACK_TYPE_MAP[0]

    scan_text, image_text = _build_scan_text(message)
    if not scan_text.strip():
        logger.info(f'zz_malicious_scan_skip_empty message_no={message.message_no}')
        return 0, MALICIOUS_ATTACK_TYPE_MAP[0]

    try:
        scan_result = _scan_for_malicious_intent(message, scan_text)
    except Exception:
        logger.exception(f'zz_malicious_scan_sync_failed message_no={message.message_no}')
        raise

    if scan_result is None:
        raise RuntimeError('恶意扫描模型配置缺失')

    attack_type_code, attack_type_desc = scan_result
    _save_scan_result(message, attack_type_code, attack_type_desc)
    if attack_type_code and send_dingtalk:
        try:
            _send_malicious_dingtalk(message, attack_type_code, attack_type_desc, image_text)
        except Exception:
            logger.exception(f'zz_malicious_scan_dingtalk_failed message_no={message.message_no}')
    return attack_type_code, attack_type_desc


def run_malicious_scan(message_id: int) -> None:
    message = (
        ZZMessage.objects
        .select_related('conversation', 'user')
        .filter(id=message_id, is_deleted=False)
        .first()
    )
    if not message:
        logger.warning(f'zz_malicious_scan_message_not_found: {message_id}')
        return

    run_malicious_scan_sync(message, send_dingtalk=True)


def _is_mp_shuati(message: ZZMessage) -> bool:
    conversation = getattr(message, 'conversation', None)
    return bool(
        conversation
        and getattr(conversation, 'scene', '') == ZZConversation.Scene.MP_SHUATI_QA
    )


def _is_mp_shuati_debug(message: ZZMessage) -> bool:
    return bool((getattr(message, 'inputs', None) or {}).get('is_debug'))


def _build_scan_text(message: ZZMessage) -> tuple[str, str]:
    if _is_mp_shuati(message):
        return _build_mp_shuati_scan_text(message)

    combined_input = (message.query or '').strip()
    image_text = (message.image_text or '').strip()
    if not image_text:
        image_text = _ocr_image_text(message)
    if image_text:
        combined_input = f'{combined_input}\n{image_text}'.strip()

    history_texts = _get_user_query_history(message)
    if not history_texts:
        return combined_input, image_text

    parts = ['历史提问内容：']
    for i, hist in enumerate(history_texts, start=1):
        parts.append(f'历史提问{i}：{hist}')
    parts.append('\n当前提问内容：')
    parts.append(combined_input)
    return '\n'.join(parts), image_text


def _build_mp_shuati_scan_text(message: ZZMessage) -> tuple[str, str]:
    """对齐旧知舟 2.0 刷题恶意扫描文本格式。"""
    query = message.query or ''
    image_text = (message.image_text or '').strip()
    if not image_text:
        image_text = _ocr_image_text(message)

    history_texts = _get_mp_shuati_user_query_history(message)
    has_images = bool(getattr(message, 'file_objs_list', None) or message.file_objs)

    if history_texts:
        # 跟进轮：旧逻辑为 query + image_text，无 <input> wrapper
        combined_input = query
        if has_images:
            combined_input = f'{query}{image_text or ""}'
    else:
        # 首轮：有图时用 <input> wrapper
        combined_input = query
        if has_images:
            combined_input = (
                f'<input>{query}</input>\n\n<input>{image_text or ""}</input>'
            )

    if not history_texts:
        return combined_input, image_text

    parts = ['历史提问内容：']
    for i, hist in enumerate(history_texts, start=1):
        parts.append(f'历史提问{i}：{hist}')
    parts.append('\n当前提问内容：')
    parts.append(combined_input)
    return '\n'.join(parts), image_text


def _get_user_query_history(message: ZZMessage) -> list[str]:
    history_qs = (
        ZZMessage.objects.filter(
            conversation_id=message.conversation_id,
            is_deleted=False,
        )
        .exclude(id=message.id)
        .exclude(status='replaced')
        .order_by('-id')[:HISTORY_LIMIT]
        .values('query', 'image_text')
    )
    history_messages = list(reversed(list(history_qs)))
    texts = []
    for item in history_messages:
        query = (item.get('query') or '').strip()
        image_text = (item.get('image_text') or '').strip()
        content = '\n'.join(part for part in (query, image_text) if part)
        if content:
            texts.append(content)
    return texts


def _get_mp_shuati_user_query_history(message: ZZMessage) -> list[str]:
    """对齐旧知舟 2.0：仅 status=normal，不截断，图片用 [图片内容] 拼接。"""
    history_qs = (
        ZZMessage.objects.filter(
            conversation_id=message.conversation_id,
            is_deleted=False,
            status='normal',
        )
        .exclude(id=message.id)
        .order_by('-id')
        .values('query', 'image_text')
    )
    history_messages = list(reversed(list(history_qs)))
    texts = []
    for item in history_messages:
        query = item.get('query') or ''
        image_text = item.get('image_text') or ''
        if image_text:
            query = f'{query}\n[图片内容]{image_text}'
        if query.strip():
            texts.append(query)
    return texts


def _ocr_image_text(message: ZZMessage) -> str:
    image_urls = message.file_objs_list
    if not image_urls:
        return ''
    try:
        from zhizhou_pro.services.intent_recognition_and_routing_service import IntentRecognitionService
        ocr_text = IntentRecognitionService().ocr_images(
            image_urls, scene='malicious_scan', user_id=message.user_id, message_no=message.message_no,
        )
        if not ocr_text:
            return ''
        return ocr_text.replace('[图片内容]: ', '').strip()
    except Exception:
        logger.exception(f'zz_malicious_scan_ocr_failed message_no={message.message_no}')
        return ''


def _get_prompt_template() -> PromptTemplate | None:
    for app_no in (PROMPT_APP_NO, FALLBACK_PROMPT_APP_NO):
        prompt_template = PromptTemplate.objects.filter(
            app_no=app_no,
            is_deleted=False,
        ).first()
        if prompt_template:
            if app_no == FALLBACK_PROMPT_APP_NO:
                logger.info(f'zz_malicious_scan_use_fallback_prompt app_no={app_no}')
            return prompt_template
    logger.warning('zz_malicious_scan_prompt_not_found')
    return None


def _get_mp_shuati_prompt_content(message: ZZMessage, prompt_template: PromptTemplate) -> str | None:
    if _is_mp_shuati_debug(message) and prompt_template.debug_prompt_content:
        return prompt_template.debug_prompt_content
    return prompt_template.prompt_content or None


def _scan_for_malicious_intent(message: ZZMessage, scan_text: str) -> tuple[int, str] | None:
    if _is_mp_shuati(message):
        return _scan_mp_shuati_malicious_intent(message, scan_text)

    prompt_template = _get_prompt_template()
    if not prompt_template or not prompt_template.prompt_content:
        logger.warning(f'zz_malicious_scan_skip_no_prompt message_no={message.message_no}')
        return None
    prompt_messages = [
        SystemMessage(content=prompt_template.prompt_content),
        HumanMessage(content=scan_text),
    ]
    model_provider = prompt_template.model_provider
    model_id = prompt_template.model_id
    model_params = prompt_template.model_params

    llm_service = LangChainLLMInvoke(
        model_provider=model_provider,
        model_id=model_id,
        model_params=model_params,
        stream=False,
    )
    llm_result = llm_service.run_with_failover(
        prompt_messages,
        scene=f'{getattr(message.conversation, "platform", "pc")}:{message.conversation.scene}:malicious_scan',
        request_id=message.message_no,
    )
    try:
        MessageTracingLog(message).add_tracing_by_llm_result(
            TRACING_TYPE,
            scan_text,
            llm_result,
        )
    except Exception:
        logger.exception(f'zz_malicious_scan_tracing_failed message_no={message.message_no}')

    raw_content = llm_result.message.content or ''
    if not isinstance(raw_content, str):
        raw_content = str(raw_content)
    raw_result = raw_content.strip()
    attack_type_code = _parse_attack_type(raw_result)
    attack_type_desc = MALICIOUS_ATTACK_TYPE_MAP.get(attack_type_code, '未知类型')
    return attack_type_code, attack_type_desc


def _scan_mp_shuati_malicious_intent(
        message: ZZMessage, scan_text: str,
) -> tuple[int, str] | None:
    """使用知舟恶意扫描配置，保留小程序调试提示词和追踪。"""
    prompt_template = _get_prompt_template()
    system_prompt = (
        _get_mp_shuati_prompt_content(message, prompt_template)
        if prompt_template else None
    )
    if not system_prompt:
        logger.warning(f'zz_malicious_scan_skip_no_prompt message_no={message.message_no}')
        return None

    prompt_messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=scan_text),
    ]
    message_json = PromptMessageUtil.langchain_prompt_messages_to_prompt_for_saving(
        prompt_messages,
    )

    started_at = time.perf_counter()
    llm_result = LangChainLLMInvoke(
        model_provider=prompt_template.model_provider,
        model_id=prompt_template.model_id,
        model_params=prompt_template.model_params,
        stream=False,
    ).run_with_failover(
        prompt_messages, scene='mp_shuati_malicious_scan',
        request_id=message.message_no,
    )
    latency = time.perf_counter() - started_at

    raw_content = llm_result.message.content or ''
    if not isinstance(raw_content, str):
        raw_content = str(raw_content)
    raw_result = raw_content.strip()
    attack_type_code = _parse_attack_type(raw_result)
    attack_type_desc = MALICIOUS_ATTACK_TYPE_MAP.get(attack_type_code, '未知类型')

    message_tokens = llm_result.usage.prompt_tokens
    answer_tokens = llm_result.usage.completion_tokens
    total_tokens = llm_result.usage.total_tokens
    model_id = llm_result.model

    try:
        MessageTracingLog(message).add_tracing(
            MP_SHUATI_TRACING_TYPE,
            query=scan_text,
            content=message_json,
            answer=raw_result,
            message_tokens=message_tokens,
            answer_tokens=answer_tokens,
            total_tokens=total_tokens,
            latency=latency,
            model_provider=llm_result.model_provider,
            model_id=model_id,
            model_params=llm_result.model_params,
        )
    except Exception:
        logger.exception(f'zz_malicious_scan_tracing_failed message_no={message.message_no}')

    try:
        from zhizhou_pro.services.message_token_utils import accumulate_message_tokens
        accumulate_message_tokens(
            message,
            prompt_tokens=message_tokens,
            completion_tokens=answer_tokens,
            total_tokens=total_tokens,
        )
    except Exception:
        logger.exception(
            'zz_malicious_scan_token_accumulate_failed message_no=%s',
            message.message_no,
        )

    return attack_type_code, attack_type_desc


def _parse_attack_type(raw_result: str) -> int:
    try:
        code = int(raw_result)
    except (TypeError, ValueError):
        return 0
    if code not in MALICIOUS_ATTACK_TYPE_MAP:
        return 0
    return code


def _save_scan_result(message: ZZMessage, attack_type_code: int, attack_type_desc: str) -> None:
    ZZMessage.objects.filter(id=message.id).update(
        malicious_attack_type=attack_type_code,
        malicious_attack_type_display=attack_type_desc,
    )
    message.malicious_attack_type = attack_type_code
    message.malicious_attack_type_display = attack_type_desc


def _send_malicious_dingtalk(
        message: ZZMessage,
        attack_type_code: int,
        attack_type_desc: str,
        image_text: str = '',
) -> None:
    conversation = message.conversation
    scene = (conversation.scene if conversation else '') or message.scene or ''
    scene_name = SCENE_ALERT_NAME.get(scene, scene or '未知场景')
    user_id = getattr(message.user, 'unique_id', '') or 'unknown'
    conversation_no = conversation.conversation_no if conversation else ''
    alert_image_text = image_text or message.image_text or ''

    d_msg = f'消息内容：{message.query or ""}\n{DINGTALK_IMAGE_PLACEHOLDER}'
    if alert_image_text:
        d_msg += f'\n图片内容：{alert_image_text}'

    msg = (
        f'⚠️【知舟CoLearn】{scene_name}检测到恶意攻击\n'
        f'时间：{now_str()}\n'
        f'用户id: {user_id}\n'
        f'会话id: {conversation_no}\n'
        f'消息id: {message.message_no}\n'
        f'攻击类型: {attack_type_code} {attack_type_desc}\n'
        f'{d_msg}'
    )
    send_colearn_dingtalk_for_message(
        message,
        msg,
        at_all=False,
        at_mobiles=DINGTALK_AT_MOBILES,
    )
