"""知舟问答2.0 话题打标与洞察聚合。"""
import logging
import re
import time

from langchain_core.messages import HumanMessage, SystemMessage

from app.models import ChatApp2TopicTag, PromptTemplate

from zhizhou_pro.lc_llm import LangChainLLMInvoke

logger = logging.getLogger(__name__)

TOPIC_CLASSIFY_PROMPT_APP_NO = 'chat_app2_topic_classify'
TOPIC_CLASSIFY_MAX_RETRY = 3

TOPIC_CLASSIFY_OUTPUT_FORMAT = """
【输出格式（强制，违反整次无效）】
1. 只输出一行，且整行只能是下面 5 个英文编码之一（全小写、无空格、无引号、无标点、无 markdown）：
subject_qa
study_plan
college_exam
resource
other
2. 禁止输出中文、解释、前后缀、JSON、代码块。
正确示例：
subject_qa
错误示例：
学科答疑
topic: subject_qa
{"topic":"subject_qa"}
答案是 subject_qa
"""


class ChatApp2TopicService:
    ANSWER_MAX_CHARS = 1200

    MP_SHUATI_TOPIC_PLATFORM = 'mp_shuati'
    MP_SHUATI_TOPIC_SCENE = 'ai_shuati'
    MP_QA_TOPIC_PLATFORM = 'mp_normal'

    @classmethod
    def enqueue_mp_shuati_tag(cls, zz_message_id: int):
        if not zz_message_id:
            return
        try:
            from app.tasks.chat_app2_topic_task import tag_mp_shuati_topic_task
            tag_mp_shuati_topic_task.delay(zz_message_id)
        except Exception:
            logger.exception(
                'enqueue_mp_shuati_topic_tag_failed zz_message_id=%s',
                zz_message_id,
            )

    @classmethod
    def classify_and_save_mp_shuati(cls, zz_message_id: int):
        from zhizhou_pro.models import ZZConversation, ZZMessage
        from zhizhou_pro.services.message_tracing_service import MessageTracingLog as ZZMessageTracingLog

        message = (
            ZZMessage.objects
            .select_related('conversation', 'user')
            .filter(id=zz_message_id, is_deleted=False)
            .first()
        )
        if not message:
            return
        scene = message.conversation.scene
        if scene not in (ZZConversation.Scene.MP_QA, ZZConversation.Scene.MP_SHUATI_QA):
            return

        if scene == ZZConversation.Scene.MP_QA:
            platform = cls.MP_QA_TOPIC_PLATFORM
            scene_type = 'normal'
        else:
            platform = cls.MP_SHUATI_TOPIC_PLATFORM
            scene_info = message.conversation.scene_info or {}
            scene_type = (
                scene_info.get('scene', cls.MP_SHUATI_TOPIC_SCENE)
                if isinstance(scene_info, dict) else cls.MP_SHUATI_TOPIC_SCENE
            )
        user = message.user
        req_user_id = getattr(user, 'mp_user_id', '') or ''
        if not req_user_id and getattr(user, 'from_type', '') == 'mp':
            req_user_id = getattr(user, 'from_id', '') or ''

        source = 'rule'
        if message.malicious_attack_type and message.malicious_attack_type != 0:
            topic = ChatApp2TopicTag.TOPIC_MALICIOUS
        elif message.status in ('error', 'token_exceed'):
            topic = ChatApp2TopicTag.TOPIC_EXCEPTION_OTHER
        else:
            topic = cls._classify_topic_by_llm(
                query=message.query,
                image_text=message.image_text,
                answer=message.answer,
                tracing_log=ZZMessageTracingLog(message),
                log_ref=message.id,
            )
            source = 'llm'

        ChatApp2TopicTag.objects.update_or_create(
            zz_message_id=message.id,
            defaults={
                'message_no': message.message_no or '',
                'req_user_id': req_user_id,
                'platform': platform,
                'scene_type': scene_type,
                'topic': topic,
                'is_exception': topic in ChatApp2TopicTag.EXCEPTION_TOPICS,
                'source': source,
                'is_deleted': False,
                'message': None,
            },
        )

    @classmethod
    def _classify_topic_by_llm(
            cls,
            *,
            query: str,
            image_text: str,
            answer: str,
            tracing_log,
            log_ref,
    ) -> str:
        prompt_obj = PromptTemplate.objects.filter(
            app_no=TOPIC_CLASSIFY_PROMPT_APP_NO,
            is_enabled=True,
            is_deleted=False,
        ).first()
        if not prompt_obj or not (prompt_obj.prompt_content or '').strip():
            logger.error(
                'chat_app2_topic_classify_prompt_missing message_id=%s app_no=%s',
                log_ref, TOPIC_CLASSIFY_PROMPT_APP_NO,
            )
            return ChatApp2TopicTag.TOPIC_OTHER

        query = (query or '').strip()
        image_text = (image_text or '').strip()
        answer = (answer or '').strip()
        if image_text:
            query = f'{query}\n（图片OCR）{image_text}'.strip()
        answer = answer[:cls.ANSWER_MAX_CHARS]
        user_content = f'【用户提问】\n{query or "（空）"}\n\n【助手回答】\n{answer or "（空）"}'
        system_prompt = f'{prompt_obj.prompt_content.strip()}\n{TOPIC_CLASSIFY_OUTPUT_FORMAT}'
        prompt_messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_content),
        ]

        for attempt in range(TOPIC_CLASSIFY_MAX_RETRY):
            try:
                llm_service = LangChainLLMInvoke(
                    model_provider=prompt_obj.model_provider,
                    model_id=prompt_obj.model_id,
                    model_params=prompt_obj.model_params,
                    stream=False,
                )
                result = llm_service.run(prompt_messages)
                tracing_log.add_tracing_by_llm_result(
                    tracing_type='chat2_topic_classify',
                    query=user_content,
                    llm_result=result,
                    incr_tokens=False,
                )
                raw = (
                    result.message.content.strip()
                    if hasattr(result, 'message') and result.message
                    else str(result).strip()
                )
                topic = cls._parse_topic_code(raw)
                if topic:
                    return topic
                logger.warning(
                    'chat_app2_topic_llm_bad_format message_id=%s attempt=%s/%s raw=%s',
                    log_ref, attempt + 1, TOPIC_CLASSIFY_MAX_RETRY, raw[:200],
                )
            except Exception as e:
                logger.error(
                    'chat_app2_topic_llm_failed message_id=%s attempt=%s/%s: %s',
                    log_ref, attempt + 1, TOPIC_CLASSIFY_MAX_RETRY, e,
                )
            if attempt < TOPIC_CLASSIFY_MAX_RETRY - 1:
                time.sleep(0.2)

        logger.error(
            'chat_app2_topic_llm_fallback_other message_id=%s after %s retries',
            log_ref, TOPIC_CLASSIFY_MAX_RETRY,
        )
        return ChatApp2TopicTag.TOPIC_OTHER

    @classmethod
    def _parse_topic_code(cls, raw: str) -> str | None:
        """仅接受合法英文编码；解析失败返回 None 以触发重试。"""
        text = (raw or '').strip().strip('`"\'')
        if not text:
            return None
        first_line = text.splitlines()[0].strip().lower()
        first_line = first_line.strip('.,;:。；、')
        if first_line in ChatApp2TopicTag.VALID_TOPICS:
            return first_line
        compact = re.sub(r'\s+', '', text.lower())
        if compact in ChatApp2TopicTag.VALID_TOPICS:
            return compact
        return None

    SCENE_ALL = 'all'
    APP_ALL_PLATFORMS = ('app_normal', 'app_solve_question')
    MP_ALL_PLATFORMS = ('mp_normal', 'mp_shuati')
