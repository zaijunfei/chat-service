import uuid
from contextlib import nullcontext
import time
import json
import logging
from django.conf import settings

from app.api.dto import DYSceneInfoDto, ChatHubDto
from ai_dayi.services.dayiapp import ChatAppScene, STSubjectIDMap

from app.errors import (
    ConversationNotFoundError,
    MessageNotFoundError,
    ConversationFinishedError,
    ParameterError,
)
from app.libs.ding_robot import DINGTALK_IMAGE_PLACEHOLDER, send_colearn_dingtalk_for_message
from app.sensitive_words.utils import contains_sensitive_word
from typing import Generator
from django_ext.utils.date_utils import now_str
from zhizhou_pro.models import ZZConversation, ZZMessage, ZZAgentQA, ZZAgentTask
from zhizhou_pro.services.malicious_scan_service import start_malicious_scan_async
from zhizhou_pro.services.zhizhou_pro_invoke_service import (
    ZhiZhouProInvoke,
    check_conversation_token_exceed,
    send_colearn_black_user_send_dingtalk,
)
from zhizhou_pro.stream_services.stop_flag import StopFlagManager
from django.db import transaction
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService
from zhizhou_pro.services.chat_preparation_service import (
    ChatPreparationService,
    PreparationAlreadyBound,
    resolve_sensitive_app_id,
)
from django_ext.exceptions import InternalException

logger = logging.getLogger(__name__)

INSUFFICIENT_ENERGY_ERROR_MSG = '回答失败（能量值不足）'
TOKEN_EXCEED_ERROR_MSG = '答疑 Agent 会话 token 已达上限，请清空会话继续互动~'
MP_TOKEN_EXCEED_ANSWER = '当前会话已到上限～别担心，"一键清除历史"就能立刻开启新对话，继续问我吧！'


class ChatHubService:

    @staticmethod
    def resolve_client_is_debug(requested: bool) -> bool:
        """对齐旧知舟边界：正式生产环境忽略客户端 is_debug（仅控制台/demo 入口可开）。"""
        if not requested:
            return False
        if settings.ENVIRONMENT == settings.ENV_PRODUCT:
            logger.warning('ignore client is_debug=true in product environment')
            return False
        return True

    @staticmethod
    def _sync_mp_shuati_conversation(conversation: ZZConversation) -> None:
        if conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            return
        try:
            scene_info = DYSceneInfoDto(**(conversation.scene_info or {}))
        except Exception as exc:
            logger.warning('mp_shuati_qa invalid scene_info: %s', exc)
            return
        if scene_info.scene != ChatAppScene.AI_SHUATI.value:
            return

        update_fields = []
        if not conversation.from_biz_id and scene_info.answer_id:
            conversation.from_biz_id = scene_info.answer_id
            update_fields.append('from_biz_id')
        if not conversation.subject:
            conversation.subject = STSubjectIDMap.get(scene_info.subject_id, 'other')
            update_fields.append('subject')
        if update_fields:
            conversation.save(update_fields=update_fields)

    @staticmethod
    def _resolve_sensitive_app_id(conversation: ZZConversation) -> int:
        """小程序相关场景复用旧知舟问答 2.0 小程序端敏感词配置。"""
        return resolve_sensitive_app_id(
            platform=getattr(conversation, 'platform', '') or '',
            scene=getattr(conversation, 'scene', '') or '',
        )

    @staticmethod
    def _enqueue_mp_shuati_topic_tag(message: ZZMessage) -> None:
        conversation = message.conversation
        if conversation.scene not in (
            ZZConversation.Scene.MP_QA,
            ZZConversation.Scene.MP_SHUATI_QA,
        ):
            return
        if not getattr(message, 'id', None):
            return
        try:
            from app.services.chat_app2_topic_service import ChatApp2TopicService
            ChatApp2TopicService.enqueue_mp_shuati_tag(message.id)
        except Exception:
            logger.exception(
                'mp_shuati_topic_tag_enqueue_failed message_no=%s',
                message.message_no,
            )

    @staticmethod
    def _send_mp_shuati_exception_dingtalk(
            message: ZZMessage,
            err_detail: str,
            *,
            is_sensitive: bool = False,
    ) -> None:
        conversation = message.conversation
        if conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            return
        user_id = getattr(message.user, 'unique_id', '') or 'unknown'
        d_msg = (
            f'⚠️【知舟CoLearn】小程序刷题问答消息异常\n'
            f'时间：{now_str()}\n'
            f'用户id: {user_id}\n'
            f'会话id: {conversation.conversation_no}\n'
            f'消息id: {message.message_no}\n'
            f'消息内容：{message.query or ""}\n'
            f'{DINGTALK_IMAGE_PLACEHOLDER}\n'
        )
        if message.image_text:
            d_msg += f'图片内容：{message.image_text}\n'
        d_msg += f'错误详情：{err_detail}'
        at_mobiles = ['18796587602'] if is_sensitive else ['18351173659']
        send_colearn_dingtalk_for_message(
            message,
            d_msg,
            at_all=False,
            at_mobiles=at_mobiles,
            append_at_text=False,
        )

    @classmethod
    def _finalize_mp_shuati_pre_invoke_exit(
            cls,
            message: ZZMessage,
            err_detail: str,
            *,
            is_sensitive: bool = False,
    ) -> None:
        cls._enqueue_mp_shuati_topic_tag(message)
        cls._send_mp_shuati_exception_dingtalk(
            message, err_detail, is_sensitive=is_sensitive,
        )

    @classmethod
    def _publish_sensitive_error(
            cls,
            message: ZZMessage,
            tips: str,
            sensitive_word: str,
    ) -> Generator:
        """对齐旧知舟 2.0：敏感词命中后以普通 message 流式返回引导话术。"""
        message.status = 'error'
        message.error_msg = f'触发敏感词：{sensitive_word}' if sensitive_word else '包含敏感词'
        message.answer = tips
        message.save(update_fields=['status', 'error_msg', 'answer'])
        cls._finalize_mp_shuati_pre_invoke_exit(
            message, message.error_msg, is_sensitive=True,
        )

        message_chunk = {
            'event': 'message',
            'created_at': int(time.time()),
            'answer': tips,
            'reasoning_content': '',
            'conversation_id': message.conversation.conversation_no,
            'message_id': message.message_no,
        }
        yield f'data: {json.dumps(message_chunk, ensure_ascii=False)}\n\n'

        message_end_chunk = {
            'event': 'message_end',
            'created_at': int(time.time()),
            'intention': message.intention or 'qa',
            'answer': '',
            'conversation_id': message.conversation.conversation_no,
            'message_id': message.message_no,
            'message_status': 'error',
            'tips': tips,
            'query_id': message.query_id or '',
            'answer_id': message.answer_id or '',
        }
        yield f'data: {json.dumps(message_end_chunk, ensure_ascii=False)}\n\n'

    @classmethod
    def _publish_token_exceed_before_invoke(cls, message: ZZMessage) -> Generator:
        """发消息前 token 超限：标记会话并返回流式结束事件，不调 LLM。"""
        conversation = message.conversation
        is_mp = conversation.platform == 'mp'
        answer = MP_TOKEN_EXCEED_ANSWER if is_mp else TOKEN_EXCEED_ERROR_MSG

        message.status = 'token_exceed'
        message.error_msg = TOKEN_EXCEED_ERROR_MSG
        message.answer = answer
        message.save(update_fields=['status', 'error_msg', 'answer'])
        cls._finalize_mp_shuati_pre_invoke_exit(message, TOKEN_EXCEED_ERROR_MSG)

        conversation.status = 'token_exceed'
        conversation.save(update_fields=['status'])

        token_chunk = {
            'event': 'token_exceed',
            'created_at': int(time.time()),
            'answer': answer,
            'conversation_id': conversation.conversation_no,
            'message_id': message.message_no,
            'err': TOKEN_EXCEED_ERROR_MSG,
            'type': 'exception',
        }
        yield f'data: {json.dumps(token_chunk, ensure_ascii=False)}\n\n'

        message_end_chunk = {
            'event': 'message_end',
            'created_at': int(time.time()),
            'intention': message.intention or 'qa',
            'answer': '',
            'conversation_id': conversation.conversation_no,
            'message_id': message.message_no,
            'message_status': 'token_exceed',
            'tips': TOKEN_EXCEED_ERROR_MSG,
            'query_id': message.query_id or '',
            'answer_id': message.answer_id or '',
        }
        yield f'data: {json.dumps(message_end_chunk, ensure_ascii=False)}\n\n'

    @classmethod
    def generate(
            cls,
            dto: ChatHubDto,
    ) -> Generator | dict:
        # 获取会话信息
        conversation: ZZConversation = ZZConversation.objects.filter(
            conversation_no=dto.conversation_id
        ).first()
        if not conversation:
            raise ConversationNotFoundError()
        if getattr(conversation, 'is_deleted', False) or conversation.scene == ZZConversation.Scene.MP_PHOTO_STUDY:
            raise ConversationNotFoundError()

        # 拍照学习 qa：首次发送时把识别阶段待结算单绑定到本条消息。
        prep = None
        prepare_no = str(getattr(dto, 'prepare_id', '') or '').strip()
        if prepare_no:
            prep, already_bound, keeps_images = (
                ChatPreparationService.prepare_qa_binding(
                    prepare_no, conversation.user, dto.images,
                )
            )
            if already_bound:
                # 识别记录只用一次：已经绑定过就忽略 prepare_id，按普通问答处理。
                # 上一次可能以敏感词 / 会话 token 超限 / 能量不足等终态结束，
                # 也可能还在生成中，回放旧执行都会让重试拿不到新结果。
                prep = None
            elif not keeps_images:
                # 原图被全部删除或替换：不把旧识别费用混入本次问答
                ChatPreparationService.close_unused_prepare_consumption(prep)
                prep = None

        # 会话已有 scene_info 就不再覆盖；调试模式对齐旧知舟可强制更新
        is_debug = cls.resolve_client_is_debug(bool(getattr(dto, 'is_debug', False)))
        if getattr(dto, 'scene_info', None) and (is_debug or not conversation.scene_info):
            conversation.scene_info = dto.scene_info
            conversation.save(update_fields=['scene_info'])

        cls._sync_mp_shuati_conversation(conversation)

        # 创建初始消息记录
        message_no = str(uuid.uuid4())

        message_data = {
            'user': conversation.user,
            'message_no': message_no,
            'conversation': conversation,
            'query': dto.query,
            'query_id': dto.query_id,
            'file_objs': dto.images,
            'mode': dto.mode,
            'subject': conversation.subject,
            'from_biz_id': conversation.from_biz_id,
            'inputs': {
                'scene_info': conversation.scene_info or {},
                'is_debug': is_debug,
                **({'user_history_data': dto.user_history_data} if dto.user_history_data else {}),
                **(
                    {'guihua_source': str(dto.source).strip()}
                    if (
                        str(getattr(dto, 'source', '') or '').strip()
                        and (
                            conversation.scene == ZZConversation.Scene.OPENCLAW_GUIHUA_CHAT
                            or getattr(dto, 'intention', None) == 'openclaw_guihua_chat'
                        )
                    )
                    else {}
                ),
            },
        }

        if getattr(dto, 'intention', None):
            message_data['intention'] = dto.intention

        if getattr(dto, 'scene', None):
            message_data['scene'] = dto.scene

        if prep is not None:
            message_data['scene'] = conversation.scene
            message_data['inputs']['prepare_id'] = prep.prepare_no
        if prep is not None and (prep.image_text or '').strip() and (
            set(prep.images or []) == set(dto.images or [])
        ):
            # 原图集合未变化：复用识别阶段 OCR 结果，避免重复调用；
            # 一旦新增/替换图片，仍由现有链路重新识别
            message_data['image_text'] = prep.image_text
            message_data.setdefault('inputs', {})
            message_data['inputs']['prepare_id'] = prep.prepare_no

        try:
            with transaction.atomic() if prep is not None else nullcontext():
                message = ZZMessage.objects.create(**message_data)
                if prep is not None:
                    config = PhotoStudyBillingService.get_config('qa', dto.mode)
                    message.mode = config.mode
                    message.save(update_fields=['mode'])
                    ChatPreparationService.bind_qa_consumption(
                        prep, message=message, conversation=conversation, mode=config.mode,
                    )
        except PreparationAlreadyBound as exc:
            # 并发重复请求抢先绑定：拒绝本次，避免产生两条回答与重复计费。
            logger.warning(
                'photo_qa_prepare_already_bound prepare_no=%s',
                getattr(exc.prep, 'prepare_no', ''),
            )
            raise ParameterError(
                detail_err='该识别记录正在处理中，请勿重复提交',
            ) from exc

        # 对齐旧知舟 2.0：创建消息后立即检查黑名单用户
        if prep is None or not (prep.check_results or {}).get('blacklist_alerted'):
            send_colearn_black_user_send_dingtalk(message)

        # 对齐旧知舟 2.0：发消息前敏感词拦截
        is_contain, tips, sensitive_word = contains_sensitive_word(
            dto.query or '',
            cls._resolve_sensitive_app_id(conversation),
        )
        if is_contain:
            if prep is not None:
                PhotoStudyBillingService.fail_message_consumption(message)
            return cls._publish_sensitive_error(message, tips, sensitive_word)

        # 对齐旧知舟 2.0：发消息前 token 超限检查，超限不调 LLM
        if check_conversation_token_exceed(conversation):
            if prep is not None:
                PhotoStudyBillingService.fail_message_consumption(message)
            return cls._publish_token_exceed_before_invoke(message)

        return cls._invoke_stream_message(message)

    @classmethod
    def retry_generate(
            cls,
            message_id: str,
            task_id: int | None = None,
    ) -> Generator | dict:
        old_message: ZZMessage = ZZMessage.objects.filter(
            message_no=message_id
        ).first()
        if not old_message:
            old_message = ZZMessage.objects.filter(
                answer_id=message_id
            ).first()
        if not old_message:
            raise MessageNotFoundError()

        # 客户端若未持久化/未传 task_id，则按消息反查其对应的 agent 任务
        # （建任务时约定 source_type='conversation'、source_id=message_no）
        if not task_id:
            matched_task = ZZAgentTask.objects.filter(
                source_type='conversation',
                source_id=old_message.message_no,
            ).order_by('-id').first()
            if matched_task:
                task_id = matched_task.id

        conversation = old_message.conversation
        # 对齐旧知舟 2.0：会话已 token_exceed 时直接拒绝重试，不再做 Token 统计检查
        if conversation.status == 'token_exceed':
            raise ConversationFinishedError()

        query = old_message.query
        images = old_message.file_objs
        user = old_message.user
        query_id = old_message.query_id
        intention = old_message.intention
        image_text = old_message.image_text or ''
        scene = old_message.scene or ''
        mode = old_message.mode or ''

        with transaction.atomic():
            old_qa_record = ZZAgentQA.objects.filter(agent_task_id=task_id).first()
            if old_qa_record:
                old_agent_task = old_qa_record.agent_task
                old_agent_task.status = 'replaced'
                old_agent_task.save(update_fields=['status'])
                old_qa_record.status = 'replaced'
                old_qa_record.save(update_fields=['status'])

            old_message.status = 'replaced'
            old_message.save(update_fields=['status'])

            message_no = str(uuid.uuid4())
            message_data = {
                'user': user,
                'message_no': message_no,
                'conversation': conversation,
                'query': query,
                'query_id': query_id,
                'file_objs': images,
                'image_text': image_text,
                'intention': intention,
                'scene': scene,
                'mode': mode,
                'subject': old_message.subject,
                'from_biz_id': old_message.from_biz_id,
                'inputs': old_message.inputs,
                # 对齐旧知舟 2.0：重试拷贝恶意标记，避免重扫导致终态漂移
                'malicious_attack_type': getattr(old_message, 'malicious_attack_type', None) or 0,
                'malicious_attack_type_display': (
                    getattr(old_message, 'malicious_attack_type_display', None) or ''
                ),
            }
            message = ZZMessage.objects.create(**message_data)

        send_colearn_black_user_send_dingtalk(message)

        return cls._invoke_stream_message(message)

    @classmethod
    def _fail_pending_message_consumption(cls, message: ZZMessage) -> None:
        """同步建流失败时将 PENDING 消费单标失败，避免永久挂起。"""
        try:
            billing_service = (
                PhotoStudyBillingService if PhotoStudyBillingService.is_photo_message(message)
                else EnergyService
            )
            billing_service.fail_message_consumption(message)
        except Exception:
            logger.exception(
                'fail_message_consumption_after_sync_error message_no=%s',
                getattr(message, 'message_no', ''),
            )

    @classmethod
    def _invoke_stream_message(cls, message: ZZMessage) -> Generator:
        # 刷题问答改为同步扫描；其他场景仍异步。
        if message.conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            start_malicious_scan_async(message)
        try:
            # 同步执行流前校验，使业务异常仍可由 API 异常处理器返回 JSON。
            response = ZhiZhouProInvoke(message, True).invoke_chat()
        except Exception as exc:
            # 消费单可能已在 OCR/恶意扫描前创建；任意同步异常都需收口 PENDING。
            cls._fail_pending_message_consumption(message)
            if (
                isinstance(exc, InternalException)
                and str(exc.code) == EnergyService.INSUFFICIENT_ENERGY_ERROR_CODE
            ):
                message.error_msg = INSUFFICIENT_ENERGY_ERROR_MSG
                message.save(update_fields=['error_msg'])
            if (getattr(message, 'inputs', None) or {}).get('prepare_id'):
                message.status = 'error'
                message.save(update_fields=['status'])
            raise

        def _guarded_stream() -> Generator:
            try:
                yield from response
            except Exception:
                # invoke_chat 已成功返回生成器后，建流/首包异常仍可能遗留 PENDING
                cls._fail_pending_message_consumption(message)
                raise

        return _guarded_stream()

    @classmethod
    def message_stop(cls, message_no: str):
        message: ZZMessage = ZZMessage.objects.filter(
            is_deleted=False,
            message_no=message_no,
        ).first()
        if not message:
            raise MessageNotFoundError()

        with transaction.atomic():
            message.is_stopped = True
            message.stopped_by = 'user-manual'
            message.save(update_fields=['is_stopped', 'stopped_by'])
            ZZAgentQA.objects.filter(
                agent_task__source_type='conversation',
                agent_task__source_id=message.message_no,
            ).update(is_stopped=True, stopped_by='user-manual')
        StopFlagManager.set_stop_flag(task_id=message.message_no)
