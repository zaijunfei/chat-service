import json
import logging
from typing import Optional, Generator
from app.models.dayiapp import DYBlackUser
from zhizhou_pro.models import (
    ZZMessage, ZZAgentTask, ZZAgent, ZZAgentQA, ZZConversation,
    ZZEnergyConsumption,
)
from zhizhou_pro.services.intent_recognition_and_routing_service import IntentRecognitionService
from zhizhou_pro.services.message_tracing_service import MessageTracingLog
from zhizhou_pro.services.qa_service import QAStream
from zhizhou_pro.services.openclaw_chat_service import OpenClawChatStream
from app.libs.ding_robot import DINGTALK_IMAGE_PLACEHOLDER, send_dingtalk_message_by_env2
from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.models import ZZEnergySceneModeConfig
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService
from django_ext.utils.date_utils import now_str
import time

logger = logging.getLogger(__name__)


class ZhiZhouProInvoke:

    def __init__(
            self,
            message: ZZMessage,
            stream: bool = True,
            intent_service: Optional[IntentRecognitionService] = None
    ):
        self.intent_service = intent_service or IntentRecognitionService()

        # 上下文属性
        self.conversation = message.conversation
        self.message = message
        self.is_photo_study = PhotoStudyBillingService.is_photo_message(message)
        self.billing_service = PhotoStudyBillingService if self.is_photo_study else EnergyService
        self.stream = stream
        self.message_tracing_log = MessageTracingLog(self.message)

        # 统计属性
        self.message_tokens = 0
        self.answer_tokens = 0
        self.total_tokens = 0
        self.response_latency = 0

    def invoke_chat(self) -> Generator[str, None, None]:
        """同步完成意图识别和能量校验，通过后才返回流式生成器。"""
        billing_service = getattr(self, 'billing_service', EnergyService)
        input_str = self.message.query
        images_url = self.message.file_objs
        selected_intention = None
        valid_intentions = ['qa', 'wrong_question', 'note', 'openclaw_guihua_chat']
        agent = None
        if hasattr(self.message, 'intention') and self.message.intention:
            intention_value = self.message.intention
            if intention_value in valid_intentions:
                agent = ZZAgent.objects.filter(code=intention_value).first()
                if agent:
                    selected_intention = agent.id
                else:
                    logger.warning(f"未找到意图对应的Agent: {intention_value}，将使用自动识别")
            else:
                logger.warning(f"无效的意图值: {intention_value}，将使用自动识别")

        is_mp_shuati = self.conversation.scene == ZZConversation.Scene.MP_SHUATI_QA
        # 对齐旧知舟 2.0 invoke_retry：已保存完整 prompt 时直接回放，不再 OCR / 重扫恶意。
        message_inputs = getattr(self.message, 'inputs', None) or {}
        is_mp_shuati_retry = is_mp_shuati and bool(message_inputs.get('prompt_messages'))
        energy_started = False

        try:
            # 旧刷题问答入口直接回答，不经过笔记或错题意图路由。
            # 辅助模型（OCR/恶意扫描/知识点）调用前先校验能量并创建消费主单。
            if is_mp_shuati:
                agent = ZZAgent.objects.filter(code='qa').first()
                if agent:
                    selected_intention = agent.id
                billing_service.ensure_available(
                    self.message.user,
                    feature_code=ZZEnergyConsumption.Feature.QA,
                    scene=self.conversation.scene or self.message.scene,
                    platform=self.conversation.platform,
                )
                billing_service.start_message_consumption(
                    message=self.message,
                    feature_code=ZZEnergyConsumption.Feature.QA,
                )
                energy_started = True

            # qa需要ocr识别用于后续的答疑总结
            # 拍照学习入口已复用识别阶段 OCR 结果，有内容时不再重复调用
            if (
                selected_intention and agent and agent.code == 'qa'
                and images_url and not is_mp_shuati_retry
                and not (getattr(self, 'is_photo_study', False) and (self.message.image_text or '').strip())
            ):
                try:
                    if is_mp_shuati:
                        scene_info = self.conversation.scene_info or {}
                        reasoning_effort = (
                            scene_info.get('reasoning_effort', 'medium')
                            if isinstance(scene_info, dict) else 'medium'
                        )
                        pure_ocr = self.intent_service.ocr_images_by_model(
                            images_url,
                            self.message,
                            reasoning_effort=reasoning_effort,
                        )
                    else:
                        ocr_text = self.intent_service.ocr_images(
                            images_url, scene='qa_summary_prepare',
                            user_id=self.message.user_id, message_no=self.message.message_no,
                        )
                        pure_ocr = ocr_text.replace('[图片内容]: ', '').strip() if ocr_text else ''
                    if pure_ocr:
                        self.message.image_text = pure_ocr
                        self.message.save(update_fields=['image_text'])
                        logger.info(f"QA 意图图片 OCR 完成，识别文本长度：{len(pure_ocr)}")

                except Exception as e:
                    logger.error(f"QA 意图图片 OCR 失败：{str(e)}")

            # 刷题问答对齐旧知舟 2.0：OCR 后同步恶意扫描，命中则后续换 malicious 模板仍回答。
            # 重试场景已拷贝恶意标记并回放 prompt，跳过重扫。
            if is_mp_shuati:
                if is_mp_shuati_retry:
                    attack_type_code = getattr(self.message, 'malicious_attack_type', None) or 0
                    if attack_type_code:
                        attack_type_desc = (
                            self.message.malicious_attack_type_display or '恶意攻击'
                        )
                        self.message.status = 'error'
                        self.message.error_msg = f'检测到{attack_type_desc}类恶意攻击'
                        self.message.save(update_fields=['status', 'error_msg'])
                else:
                    from zhizhou_pro.services.malicious_scan_service import run_malicious_scan_sync
                    attack_type_code, attack_type_desc = run_malicious_scan_sync(
                        self.message, send_dingtalk=True,
                    )
                    if attack_type_code:
                        self.message.status = 'error'
                        self.message.error_msg = f'检测到{attack_type_desc}类恶意攻击'
                        self.message.save(update_fields=['status', 'error_msg'])

            # 先进行意图识别
            intention_id = self.intent_service.get_intention_type(
                message=self.message,
                user_text=input_str,
                image_urls=images_url,
                selected_intention=selected_intention,
            )
            agent = ZZAgent.objects.filter(id=intention_id).first()
            agent_code = agent.code
            self.message.intention = agent_code
            self.message.save(update_fields=['intention'])

            feature_map = {
                'qa': ZZEnergySceneModeConfig.Feature.QA,
                'wrong_question': ZZEnergySceneModeConfig.Feature.WRONG_QUESTION,
                'note': ZZEnergySceneModeConfig.Feature.NOTE,
                'openclaw_guihua_chat': ZZEnergySceneModeConfig.Feature.OPENCLAW_GUIHUA_CHAT,
            }
            feature_code = feature_map.get(agent_code)
            if not feature_code:
                raise ValueError(f'不支持的用户端计费功能: {agent_code}')
            mode_config = billing_service.get_config(feature_code, self.message.mode)

            # 未经 LLM 识别时补建消费主单；已有记录则复用。
            consumption_feature_map = {
                'qa': ZZEnergyConsumption.Feature.QA,
                'wrong_question': ZZEnergyConsumption.Feature.WRONG_QUESTION_EXTRACTION,
                'note': ZZEnergyConsumption.Feature.NOTE_EXTRACTION,
                'openclaw_guihua_chat': ZZEnergyConsumption.Feature.OPENCLAW_GUIHUA_CHAT,
            }
            consumption_feature_code = consumption_feature_map.get(agent_code)
            if not energy_started:
                billing_scene = self.conversation.scene or self.message.scene
                if agent_code == 'openclaw_guihua_chat':
                    billing_scene = billing_service.resolve_guihua_billing_scene(
                        self.message, billing_scene,
                    )
                billing_service.ensure_available(
                    self.message.user,
                    feature_code=consumption_feature_code,
                    scene=billing_scene,
                    platform=self.conversation.platform,
                )
                if consumption_feature_code:
                    billing_service.start_message_consumption(
                        message=self.message,
                        feature_code=consumption_feature_code,
                    )
                    energy_started = True

            task = ZZAgentTask.objects.create(
                agent_id=agent.id,
                agent_code=agent_code,
                user=self.message.user,
                source_type="conversation",
                source_id=self.message.message_no,
                query=input_str,
                file_objs=images_url,
                image_text=self.message.image_text,
                mode=mode_config.mode,
                model_provider=mode_config.model_provider,
                model_id=mode_config.model_id,
            )
            if (getattr(self.message, 'inputs', None) or {}).get('prepare_id'):
                from zhizhou_pro.models import ZZChatPreparation
                ZZChatPreparation.objects.filter(message=self.message, is_deleted=False).update(
                    agent_task=task, dispatch_status='dispatched',
                )
            self.message.mode = mode_config.mode
            self.message.model_provider = mode_config.model_provider
            self.message.model_id = mode_config.model_id
            self.message.save(update_fields=['mode', 'model_provider', 'model_id'])

            return self._stream_chat(intention_id, agent, task)
        except Exception:
            # 消费主单已创建但同步建流失败时，避免遗留永久 PENDING
            if energy_started:
                try:
                    billing_service.fail_message_consumption(self.message)
                except Exception:
                    logger.exception(
                        'fail_message_consumption_after_invoke_setup_error '
                        'message_no=%s',
                        self.message.message_no,
                    )
            raise

    def _stream_chat(self, intention_id, agent, task):
        if not getattr(self, 'is_photo_study', False):
            yield from self._legacy_stream_chat(intention_id, agent, task)
            return
        if agent.code != 'qa':
            raise ValueError('拍照问答仅支持答疑功能')
        from zhizhou_pro.services.photo_study_qa_service import PhotoStudyQAStream
        yield from publish_intention_recognition_message(self.message, task)
        qa_record = ZZAgentQA.objects.create(
            agent_id=agent.id, agent_code=agent.code, agent_task_id=task.id,
            query=self.message.query, file_objs=self.message.file_objs,
            image_text=self.message.image_text,
        )
        yield from PhotoStudyQAStream(self.message, qa_record).generate()

    def _legacy_stream_chat(
            self, intention_id: int | str, agent: ZZAgent, task: ZZAgentTask,
    ) -> Generator[str, None, None]:
        input_str = self.message.query
        images_url = self.message.file_objs
        agent_code = agent.code
        yield from publish_intention_recognition_message(self.message, task)

        # 如果是str类型的，需要转成int比较
        if isinstance(intention_id, str) and intention_id.isdigit():
            intention_id = int(intention_id)

        # 3. 根据意图类型分支处理
        if intention_id == 1:
            qa_record = ZZAgentQA.objects.create(
                agent_id=agent.id,
                agent_code=agent_code,
                agent_task_id=task.id,
                query=input_str,
                file_objs=images_url,
                image_text=self.message.image_text,
            )

            logger.info(f"{self.message.message_no} route_to_qa_agent")
            qa_stream = QAStream(self.message, qa_record)
            yield from qa_stream.generate()
        elif intention_id in [2, 3]:
            # 笔记/错题Agent：触发异步任务后结束响应
            self._trigger_async_agent_task(intention_id, task)
            yield from publish_message_end_message(self.message, task)
        elif agent_code == 'openclaw_guihua_chat':
            qa_record = ZZAgentQA.objects.create(
                agent_id=agent.id,
                agent_code=agent_code,
                agent_task_id=task.id,
                query=input_str,
                file_objs=images_url,
            )
            logger.info(f"{self.message.message_no} route_to_openclaw_guihua_chat")
            openclaw_stream = OpenClawChatStream(self.message, qa_record)
            yield from openclaw_stream.generate()

    def _trigger_async_agent_task(
            self,
            agent_id: int,
            task: ZZAgentTask
    ) -> None:
        if agent_id == 3:
            from zhizhou_pro.tasks.note_generation_task import note_process_task
            note_process_task.delay(task_id=task.id)

        elif agent_id == 2:
            from zhizhou_pro.tasks.wrong_question_collection_task import wrong_question_process_task
            wrong_question_process_task.delay(task_id=task.id)

        logger.info(
            f"zhizhou_chat_async_trigger: type={agent_id}, task_id={task.id}"
        )


def _get_or_migrate_colearn_black_input(user, platform):
    """获取 CoLearn 黑名单；无消息的准备阶段也使用相同告警策略。"""
    user_id = user.unique_id
    black_user = DYBlackUser.objects.filter(
        is_deleted=False,
        user_id=user_id,
        from_app=DYBlackUser.FROM_APP_COLEARN_CHAT,
    ).first()
    if black_user:
        return black_user

    if platform != ClientPlatform.MP:
        return None

    mp_user_id = (getattr(user, 'mp_user_id', '') or '').strip()
    if not mp_user_id:
        return None

    with transaction.atomic():
        legacy_black_user = (
            DYBlackUser.objects.select_for_update()
            .filter(
                is_deleted=False,
                user_id=mp_user_id,
                from_app=DYBlackUser.FROM_APP_CHAT_APP2,
            )
            .first()
        )
        if not legacy_black_user:
            return None

        target = (
            DYBlackUser.objects.select_for_update()
            .filter(
                user_id=user_id,
                from_app=DYBlackUser.FROM_APP_COLEARN_CHAT,
            )
            .order_by('-id')
            .first()
        )
        if target:
            if target.is_deleted:
                target.is_deleted = False
                target.save(update_fields=['is_deleted', 'modified_time'])
            return target

        return DYBlackUser.create_with_serial(
            user_id=user_id,
            from_app=DYBlackUser.FROM_APP_COLEARN_CHAT,
        )


def send_colearn_black_user_send_dingtalk(message: ZZMessage):
    send_colearn_black_input_alert(
        message.user, message.query, getattr(message, 'file_objs_list', []) or [],
        getattr(message.conversation, 'platform', ''),
    )


def send_colearn_black_input_alert(user, query, images, platform):
    try:
        user_id = user.unique_id
        if not user_id:
            return

        black_user = _get_or_migrate_colearn_black_input(user, platform)
        if not black_user:
            return

        d_msg = f"消息内容：{query}\n{DINGTALK_IMAGE_PLACEHOLDER}"
        # 黑名单告警只展示用户原始消息与原图，不附加 OCR 识别文字。
        if platform == ClientPlatform.MP:
            product_name = '知舟问答3.0'
            terminal_name = '小程序端'
        else:
            product_name = '知舟问答3.0'
            terminal_name = 'CoLearn用户端'
        display_id = DYBlackUser.format_display_id(
            black_user.serial_no, DYBlackUser.FROM_APP_COLEARN_CHAT,
        )
        msg = f'''{product_name}黑名单用户【【{display_id}】{user_id}】在{terminal_name}发起了消息
时间：{now_str()}
{d_msg}'''

        send_dingtalk_message_by_env2(
            msg,
            at_all=False,
            at_mobiles=["18796587602"],
            append_at_text=False,
            image_urls=images,
        )
    except Exception as e:
        logger.error(f"colearn_black_user_dingtalk_error: {e}", exc_info=True)


def publish_intention_recognition_message(message: ZZMessage, agent_task: ZZAgentTask):
    intent_event = {
        "event": "intention_recognition",
        "created_at": int(time.time()),
        "intention": agent_task.agent_code,
        "conversation_id": message.conversation.conversation_no,
        "message_id": message.message_no,
        "task_id": agent_task.id
    }
    yield f"data: {json.dumps(intent_event, ensure_ascii=False)}\n\n"


def publish_message_end_message(
        message: ZZMessage,
        agent_task: ZZAgentTask,
        message_status: str = 'normal',
        tips: str = ''
):
    end_chunk = {
        "event": "message_end",
        "created_at": int(time.time()),
        "intention": agent_task.agent_code,
        "answer": '',
        "conversation_id": message.conversation.conversation_no,
        "message_id": message.message_no,
        "task_id": agent_task.id,
        "message_status": message_status,
        "tips": tips,
    }
    yield f"data: {json.dumps(end_chunk)}\n\n"


def check_conversation_token_exceed(conversation: ZZConversation) -> bool:
    """检查 qa agent 的 token 是否超限。

    刷题问答对齐旧知舟 2.0：按 ZZMessage.total_tokens、仅 status=normal 统计。
    普通 Colearn 仍按 ZZAgentTask(qa) 统计。
    """
    from zhizhou_pro.models import ZZMessage

    if conversation.scene == ZZConversation.Scene.MP_SHUATI_QA:
        # 会话已标记超限时直接拦截（ tipping 消息会被标成 token_exceed，不再计入 normal）
        if conversation.status == 'token_exceed':
            return True
        max_input_size = settings.DAYI_MAX_CONTEXT_TOKENS
        total_tokens = ZZMessage.objects.filter(
            conversation=conversation,
            is_deleted=False,
            status='normal',
        ).aggregate(total=Sum('total_tokens'))['total'] or 0
        return max_input_size - total_tokens < 0

    max_input_size = settings.DAYI_MAX_CONTEXT_TOKENS
    message_nos = ZZMessage.objects.filter(
        conversation=conversation,
        is_deleted=False,
        status__in=['normal', 'token_exceed']
    ).values_list('message_no', flat=True)

    tasks = ZZAgentTask.objects.filter(
        source_id__in=message_nos,
        agent_code='qa'
    )

    total_tokens = tasks.aggregate(total=Sum('total_tokens'))['total'] or 0

    rest_tokens = max_input_size - total_tokens
    return rest_tokens < 0


def check_openclaw_conversation_token_exceed(conversation: ZZConversation) -> bool:
    """检查 openclaw_guihua_chat agent 的 token 是否超限"""
    max_input_size = settings.OPENCLAW_MAX_CONTEXT_TOKENS
    from zhizhou_pro.models import ZZMessage

    message_nos = ZZMessage.objects.filter(
        conversation=conversation,
        is_deleted=False,
        status__in=['normal', 'token_exceed']
    ).values_list('message_no', flat=True)

    tasks = ZZAgentTask.objects.filter(
        source_id__in=message_nos,
        agent_code='openclaw_guihua_chat'
    )

    total_tokens = tasks.aggregate(total=Sum('total_tokens'))['total'] or 0

    rest_tokens = max_input_size - total_tokens
    return rest_tokens < 0
