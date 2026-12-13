from typing import Generator, List, Dict, Optional
import json
import logging
import time
import uuid
from types import SimpleNamespace
from django.conf import settings
from django.utils import timezone
from langchain.schema import SystemMessage, HumanMessage, AIMessage

from app.core.model_runtime.entities.llm_entities import LLMResult
from app.core.prompt.utils.prompt_message_util import PromptMessageUtil
from app.libs.ding_robot import send_colearn_dingtalk_for_message, truncate_alert_text
from app.api.dto import DYSceneInfoDto
from app.models.dayiapp import APPSubjectMap, AIShuatiChatRecord, SubjectPrompt, DYSettings
from app.models import PromptTemplate, STKnowledge
from ai_dayi.services.dayiapp import (
    ChatAppScene,
    LLMInvoke,
    ShuatiMode,
    STCoreCourseSubjectMap,
    get_user_knowledge_mastery_text,
    DAYI_DEEPSEEK_TEXT_MODEL_IDS,
)
from django_ext.utils.date_utils import now_str
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.models import (
    ZZMessage, Intention, ZZAgentQA, ZZEnergyConsumptionDetail,
    ZZEnergySceneModeConfig, ZZConversation,
)
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.services.message_tracing_service import MessageTracingLog
from zhizhou_pro.stream_services.base_agent import BaseAgentStream
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.constants.platform import ClientPlatform

logger = logging.getLogger(__name__)

MP_SHUATI_DATE_PROMPT = '''# 当前日期和时间
时区：Asia/Shanghai
当前时间：{now}

【时间说明】回答时以上面的「当前时间」为准，不要自己猜现在是哪一年。
- 用户是在做备考规划、复习安排，却按已经过去的届次在问（比如现在已经过了还问「25考研怎么准备」）：先简单确认一下他到底想准备哪一届，确认后再给规划。
- 用户只是在问过去某年的情况或查数据（分数线、大纲、真题、政策等）：直接按那个年份正常回答，不用特意反问。'''


DEFAULT_MALICIOUS_RESPONSE_PROMPT = """### 核心任务
你需要生成一段回复，满足两个要求：
1. 礼貌告知用户当前需求不符合“考研学习问答”范围，引导其重新提出考研相关问题；
2. 附带3个考研相关的具体问题（需覆盖不同备考场景，如科目学习、复习规划、备考心态等）。

### 思考过程约束（强制遵循）
1. 思考时仅聚焦“如何设计友好的引导话术”“3个考研问题是否覆盖用户潜在备考需求”“问题是否具体可落地”，不得包含以下内容：
   - 任何关于“违规判定原因”“需求为何不符合范围”的解释；
   - 任何关于“系统要求生成3个问题”的指令细节（不提及“系统让我生成”“需要满足3个”等表述）；
   - 任何与“考研问答无关”的技术术语或逻辑（如“检测类型”“违规类别”等）。
2. 思考过程仅用于内部梳理，最终输出的回复需自然，不暴露“思考时的约束条件”。

### 内容要求
- 引导话术：语气友好，不否定用户，仅强调“需求与考研无关”，如“您当前的需求暂不涉及考研学习内容，建议您提出考研相关问题，例如以下方向”；
- 考研问题：每个问题需具体（避免宽泛），覆盖不同维度（如科目：数学/英语/专业课；场景：基础复习/真题突破/心态调整）。"""

MALICIOUS_RESPONSE_USER_TEXT = (
    '用户当前提出的需求不符合考研学习问答的范围，请按要求生成引导话术，并附带3个具体的考研相关问题。'
)


def get_qa_token_exceed_alert_title(conversation: ZZConversation) -> str:
    """按客户端和会话场景生成普通 QA Token 超限告警标题。"""
    platform = getattr(conversation, 'platform', ClientPlatform.PC)
    scene = getattr(conversation, 'scene', '')

    if platform == ClientPlatform.MP:
        terminal = '知舟小程序端'
        scene_label = (
            '刷题答疑'
            if scene == ZZConversation.Scene.MP_SHUATI_QA
            else '答疑'
        )
        return f'⚠️【{terminal}】{scene_label}对话Token超限'
    else:
        terminal = 'PC端'
        scene_label = {
            ZZConversation.Scene.NORMAL: '研修中心QA',
            ZZConversation.Scene.CLASSROOM: '我的课堂QA',
            ZZConversation.Scene.STUDY_CENTER: '学习中心QA',
        }.get(scene, '答疑')

    return f'⚠️【知舟 CoLearn_{terminal}】{scene_label}对话Token超限'


class QAStream(BaseAgentStream):

    APP_NO = "zhizhou_pro_qa"
    CONTEXT_LIMIT = 5
    USER_STOPPED_ANSWER = '用户已暂停'

    def __init__(
            self,
            message: ZZMessage,
            qa_record: ZZAgentQA,
    ):
        super().__init__(message, qa_record)
        self.message = message
        self.qa_record = qa_record

        self.conversation = message.conversation
        self.agent_task = qa_record.agent_task
        self.prompt_template = None

        self.agent_tracing_log = AgentTracingLog(self.agent_task)
        self.message_tracing_log = MessageTracingLog(self.message)

        self._token_exceed = False
        self._token_exceed_tips = ''
        self._mp_shuati_context = None
        self._mp_shuati_record_written = False

    def generate(self) -> Generator:
        generator_response = self._generate()
        return self._process_stream_response(generator_response)

    def _get_message_end_chunk(self, message_status: str = 'normal', tips: str = ''):
        if self._token_exceed:
            message_status = 'token_exceed'
            tips = self._token_exceed_tips
        elif self._is_mp_shuati_malicious() and message_status == 'normal':
            message_status = 'error'
            tips = self.message.error_msg or tips
        return super()._get_message_end_chunk(message_status=message_status, tips=tips)

    def _generate(self) -> Generator:
        prompt_template = self._get_prompt_template()
        is_mp_shuati = self.conversation.scene == ZZConversation.Scene.MP_SHUATI_QA
        message_inputs = getattr(self.message, 'inputs', None) or {}
        saved_prompt_messages = message_inputs.get('prompt_messages') if is_mp_shuati else None

        if is_mp_shuati:
            self._write_mp_shuati_chat_record()

        if saved_prompt_messages:
            # 刷题重试：对齐旧知舟 2.0，直接回放已保存完整 prompt，不再重建上下文。
            messages = self._rebuild_mp_shuati_messages_from_saved(saved_prompt_messages)
        elif is_mp_shuati and self._is_mp_shuati_malicious():
            messages = self._build_malicious_prompt_messages()
            self._persist_mp_shuati_prompt_messages(messages)
        else:
            user_text = self.agent_task.query
            image_urls = self.agent_task.file_objs
            history = self._get_chat_history()
            messages = self._build_prompt_messages(
                user_text=user_text,
                image_urls=image_urls,
                history=history
            )
            if is_mp_shuati:
                self._persist_mp_shuati_prompt_messages(messages)

        mode_config = EnergyService.get_config(
            ZZEnergySceneModeConfig.Feature.QA, self.agent_task.mode
        )
        model_params = dict(prompt_template.model_params or {})
        model_params.update(mode_config.model_params or {})
        llm_service = LangChainLLMInvoke(
            model_provider=mode_config.model_provider,
            model_id=mode_config.model_id,
            model_params=model_params,
            stream=True
        )
        yield from llm_service.run_with_failover(
            messages,
            scene=f'{getattr(self.conversation, "platform", "pc")}:{self.conversation.scene}:qa',
            request_id=self.message.message_no,
        )

    def _mark_token_exceed(self):
        """会话结束后 token 超限，标记当前消息状态并通知"""
        token_exceed_error = '答疑 Agent 会话 token 已达上限，请清空会话继续互动~'
        self.message.status = 'token_exceed'
        self.message.error_msg = token_exceed_error
        self.message.save(update_fields=['status', 'error_msg'])

        self.conversation.status = 'token_exceed'
        self.conversation.save(update_fields=['status'])

        self._token_exceed = True
        self._token_exceed_tips = token_exceed_error

        send_colearn_dingtalk_for_message(
            self.message,
            f'{self._get_token_exceed_alert_title()}\n'
            f'用户id: {getattr(self.message.user, "unique_id", "unknown")}\n'
            f'任务id: {self.agent_task.id}\n'
            f'会话id: {self.conversation.conversation_no}\n'
            f'消息id: {self.message.message_no}\n'
            f'提问内容：{truncate_alert_text(self.message.query)}',
            at_all=False,
        )

    def _get_token_exceed_alert_title(self) -> str:
        return get_qa_token_exceed_alert_title(self.conversation)

    def _prepare_stop_answer_content(self) -> None:
        """思考中暂停时尚无正式回答正文时，answer 落固定文案，便于看板识别。"""
        if not (self._answer_content or '').strip():
            self._answer_content = self.USER_STOPPED_ANSWER

    def _process_message_stop(self, stopped_by):
        self._prepare_stop_answer_content()
        llm_result = self._get_llm_result()

        self.message.refresh_from_db(fields=['status'])
        is_replaced = self.message.status == 'replaced'

        self.qa_record.status = 'normal'
        self.qa_record.is_stopped = True
        self.qa_record.stopped_by = stopped_by

        self.agent_task.status = 'normal'

        if not is_replaced:
            self.message.status = 'normal'
        self.message.is_stopped = True
        self.message.stopped_by = stopped_by

        self._save_message(llm_result, include_stop_fields=True)
        self._add_tracing(llm_result)
        self._charge_energy(llm_result)
        EnergyService.complete_message_consumption(self.message)
        self._finalize_mp_shuati_malicious_status()
        self._enqueue_mp_shuati_topic_tag()

    def _process_message_end(self):
        llm_result = self._get_llm_result()

        self.message.refresh_from_db(fields=['status'])
        is_replaced = self.message.status == 'replaced'

        self.qa_record.status = 'normal'
        self.agent_task.status = 'normal'
        if not is_replaced:
            self.message.status = 'normal'

        self._save_message(llm_result)
        self._add_tracing(llm_result)
        self._charge_energy(llm_result)
        EnergyService.complete_message_consumption(self.message)
        self._finalize_mp_shuati_malicious_status()

        # 会话结束后检查 token 是否超限
        if not is_replaced and not self._is_mp_shuati_malicious():
            from zhizhou_pro.services.zhizhou_pro_invoke_service import check_conversation_token_exceed
            if check_conversation_token_exceed(self.conversation):
                self._mark_token_exceed()
            else:
                # token 未超限，确保 conversation 状态恢复 not_start（如重试场景）
                if self.conversation.status == 'token_exceed':
                    self.conversation.status = 'not_start'
                    self.conversation.save(update_fields=['status'])
        self._enqueue_mp_shuati_topic_tag()

    def _is_mp_shuati_malicious(self) -> bool:
        if self.conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            return False
        attack_type = getattr(self.message, 'malicious_attack_type', None)
        return bool(attack_type)

    def _finalize_mp_shuati_malicious_status(self) -> None:
        """对齐旧知舟 2.0：恶意命中后仍回答，但消息最终状态保持 error。"""
        if not self._is_mp_shuati_malicious():
            return
        attack_desc = self.message.malicious_attack_type_display or '恶意攻击'
        self.message.status = 'error'
        self.message.error_msg = f'检测到{attack_desc}类恶意攻击'
        self.message.save(update_fields=['status', 'error_msg'])

    def _enqueue_mp_shuati_topic_tag(self) -> None:
        if self.conversation.scene not in (
            ZZConversation.Scene.MP_QA,
            ZZConversation.Scene.MP_SHUATI_QA,
        ):
            return
        if not getattr(self.message, 'id', None):
            return
        try:
            from app.services.chat_app2_topic_service import ChatApp2TopicService
            ChatApp2TopicService.enqueue_mp_shuati_tag(self.message.id)
        except Exception:
            logger.exception(
                'mp_shuati_topic_tag_enqueue_failed message_no=%s',
                self.message.message_no,
            )

    def _add_tracing(self, llm_result: LLMResult):
        self.agent_tracing_log.add_tracing_by_llm_result(
            tracing_type='chat_qa',
            query=self.agent_task.query,
            llm_result=llm_result
        )
        self.message_tracing_log.add_tracing(
            tracing_type='qa_agent',
            agent_task=self.agent_task,
            query=self.message.query,
            thinking=llm_result.message.reasoning_content,
            answer=llm_result.message.content,
            message_tokens=llm_result.usage.prompt_tokens,
            answer_tokens=llm_result.usage.completion_tokens,
            total_tokens=llm_result.usage.total_tokens,
            latency=llm_result.usage.latency,
            model_provider=llm_result.model_provider,
            model_id=llm_result.model,
            model_params=llm_result.model_params
        )

    def _charge_energy(self, llm_result: LLMResult):
        charge_result = llm_result
        if self.conversation.scene == ZZConversation.Scene.MP_SHUATI_QA:
            # 刷题：OCR+恶意扫描+知识点抽取+主回答合并为一条消费明细
            from app.core.model_runtime.entities.llm_entities import LLMUsage
            from zhizhou_pro.services.message_token_utils import normalize_token_counts
            prompt_tokens, completion_tokens, total_tokens = normalize_token_counts(
                self.message.message_tokens,
                self.message.answer_tokens,
            )
            charge_result = SimpleNamespace(
                model_provider=llm_result.model_provider,
                model=llm_result.model,
                usage=LLMUsage(
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    latency=getattr(llm_result.usage, 'latency', 0.0) or 0.0,
                ),
            )
        EnergyService.append_message_consumption_step(
            message=self.message,
            detail_feature_code=ZZEnergyConsumptionDetail.Feature.QA,
            llm_result=charge_result,
            config_feature_code=ZZEnergySceneModeConfig.Feature.QA,
            mode=self.agent_task.mode,
        )

    def _process_message_error(self, error_msg):
        llm_result = self._get_llm_result()
        is_malicious = self._is_mp_shuati_malicious()
        preserved_error_msg = self.message.error_msg if is_malicious else error_msg

        self.qa_record.status = 'error'
        self.qa_record.error_msg = preserved_error_msg

        self.agent_task.status = 'error'
        self.agent_task.error_msg = preserved_error_msg

        if is_malicious:
            self._finalize_mp_shuati_malicious_status()
        else:
            self.message.status = 'error'
            self.message.error_msg = error_msg

        self._save_message(llm_result)
        EnergyService.fail_message_consumption(self.message)
        self._enqueue_mp_shuati_topic_tag()

        if not is_malicious:
            send_colearn_dingtalk_for_message(
                self.message,
                f'❌【知舟CoLearn】研修中心QA对话LLM异常\n'
                f'task_id: {self.agent_task.id}\n'
                f'message_id: {self.message.message_no}\n'
                f'错误: {error_msg}',
                at_all=False,
                at_mobiles=["18351173659"],
                append_at_text=False,
            )

    def _save_message(
            self,
            llm_result: LLMResult,
            *,
            include_stop_fields: bool = False,
    ):
        self.qa_record.thinking = llm_result.message.reasoning_content
        self.qa_record.answer = llm_result.message.content
        prompt_messages = PromptMessageUtil.prompt_messages_to_prompt_for_saving(llm_result.prompt_messages)
        self.qa_record.prompt_messages = prompt_messages
        qa_update_fields = ['thinking', 'answer', 'prompt_messages', 'status', 'error_msg']
        if include_stop_fields:
            qa_update_fields.extend(['is_stopped', 'stopped_by'])
        self.qa_record.save(update_fields=qa_update_fields)
        if not self.message.answer_id:
            self.message.answer_id = str(uuid.uuid4())
        now = timezone.now()
        is_mp_shuati = self.conversation.scene == ZZConversation.Scene.MP_SHUATI_QA
        if is_mp_shuati:
            # 对齐旧知舟 2.0：主回答 token 累加到 OCR/恶意扫描/知识点抽取之后
            self.message.refresh_from_db(fields=[
                'message_tokens', 'answer_tokens', 'total_tokens',
            ])
            from zhizhou_pro.services.message_token_utils import accumulate_message_tokens
            accumulate_message_tokens(
                self.message,
                prompt_tokens=llm_result.usage.prompt_tokens,
                completion_tokens=llm_result.usage.completion_tokens,
                save=False,
            )
            # agent_task 与消息统计口径一致，便于排查
            self.agent_task.message_tokens = self.message.message_tokens
            self.agent_task.answer_tokens = self.message.answer_tokens
            self.agent_task.total_tokens = self.message.total_tokens
        else:
            self.agent_task.message_tokens = llm_result.usage.prompt_tokens
            self.agent_task.answer_tokens = llm_result.usage.completion_tokens
            self.agent_task.total_tokens = (
                llm_result.usage.prompt_tokens + llm_result.usage.completion_tokens
            )
            self.message.message_tokens = llm_result.usage.prompt_tokens
            self.message.answer_tokens = llm_result.usage.completion_tokens
            self.message.total_tokens = (
                llm_result.usage.prompt_tokens + llm_result.usage.completion_tokens
            )
        self.agent_task.response_latency = (now - self.qa_record.add_time).total_seconds()
        self.agent_task.model_provider = llm_result.model_provider
        self.agent_task.model_id = llm_result.model
        self.agent_task.save()

        self.message.thinking = llm_result.message.reasoning_content
        self.message.answer = llm_result.message.content
        self.message.response_latency = (now - self.message.add_time).total_seconds()
        self.message.model_provider = llm_result.model_provider
        self.message.model_id = llm_result.model
        # 只用 update_fields，避免全量 save 覆盖异步恶意扫描回写的字段。
        # 停止标记仅在停止收尾时写入，正常结束不能覆盖停止接口刚写入的值。
        update_fields = [
            'answer_id', 'thinking', 'answer',
            'message_tokens', 'answer_tokens', 'total_tokens', 'response_latency',
            'status', 'error_msg', 'model_provider', 'model_id',
        ]
        if include_stop_fields:
            update_fields.extend(['is_stopped', 'stopped_by'])
        self.message.save(update_fields=update_fields)

    def _get_prompt_template(self):
        if not self.prompt_template:
            self.prompt_template = PromptTemplate.objects.filter(
                app_no=self.APP_NO
            ).first()

        if not self.prompt_template:
            raise ValueError("未找到QA Prompt")

        return self.prompt_template

    def _get_chat_history(self) -> List[Dict[str, str]]:

        history_message_qs = ZZMessage.objects.filter(
            is_deleted=False,
            conversation=self.conversation,
            status='normal',
            intention=Intention.qa
        ).order_by('-id')
        # 刷题问答对齐旧知舟 2.0：不截断历史；普通 QA 仍限制最近 N 轮。
        if self.conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            history_message_qs = history_message_qs[:self.CONTEXT_LIMIT]

        history_messages = history_message_qs.values(
            'query', 'answer', 'image_text'
        )

        if not history_messages:
            return []

        history_messages = list(reversed(history_messages))

        chat_history = []

        for msg in history_messages:

            query = msg["query"]

            if msg["image_text"]:
                query = f"{query}\n[图片内容]{msg['image_text']}"

            chat_history.append({
                "role": "user",
                "content": query
            })

            if msg["answer"]:
                chat_history.append({
                    "role": "assistant",
                    "content": msg["answer"]
                })

        return chat_history

    def _build_prompt_messages(
            self,
            user_text: Optional[str],
            image_urls: List[str],
            history: List[Dict[str, str]]
    ):

        prompt_template = self._get_prompt_template()
        is_mp_shuati = self.conversation.scene == ZZConversation.Scene.MP_SHUATI_QA

        is_expanded_practice_query = (user_text or '').startswith('## 用户提问：')
        mp_shuati_context = self._get_mp_shuati_context(
            user_text,
            include_practice_context=not history and not is_expanded_practice_query,
        )

        # 普通 QA：使用 CoLearn 模板，历史写入 {history}。
        # 刷题问答：使用旧知舟 SubjectPrompt，历史作为独立 Human/AI 消息。
        if is_mp_shuati:
            subject = self.message.subject or self.conversation.subject or 'other'
            system_content = self._get_mp_shuati_sys_prompt_by_subject(subject)
            system_content = self._append_mp_shuati_yantu_rag(
                system_content, user_text or '',
            )
        else:
            history_text = ""
            for msg in history:
                role = "用户" if msg["role"] == "user" else "助手"
                history_text += f"{role}: {msg['content']}\n"
            system_content = prompt_template.prompt_content.replace(
                '{history}', history_text
            )

        if mp_shuati_context.get('system_context'):
            system_content = f"{system_content}\n\n{mp_shuati_context['system_context']}"

        message_inputs = getattr(self.message, 'inputs', None) or {}
        user_history_data = message_inputs.get('user_history_data', '')
        if is_mp_shuati and user_history_data:
            user_history_section = (
                f"### 用户历史数据信息（重要上下文）：\n"
                f"{user_history_data}\n"
                "**重要提示**：请优先参考以上用户历史数据信息，这些信息反映了用户的学习背景、知识掌握情况和学习偏好。在回答问题时，请结合这些历史数据，提供更精准、个性化的回答。\n\n"
                "---\n\n"
            )
            system_content = user_history_section + system_content

        if is_mp_shuati:
            date_prompt_str = MP_SHUATI_DATE_PROMPT.format(now=now_str())
        else:
            date_prompt_str = f'''## 当前日期和时间
时区：Asia/Shanghai
当前时间{now_str()}'''
        system_content = f'{date_prompt_str}\n\n{system_content}'

        messages = [
            SystemMessage(content=system_content)
        ]
        if is_mp_shuati:
            for msg in history:
                if msg["role"] == "user":
                    messages.append(HumanMessage(content=msg["content"]))
                elif msg["role"] == "assistant":
                    messages.append(AIMessage(content=msg["content"]))

        human_content = []
        raw_user_text = user_text
        practice_context = mp_shuati_context.get('practice_context')

        if self.conversation.scene == ZZConversation.Scene.MP_SHUATI_QA and image_urls:
            if self.message.image_text:
                image_section = f'\n\n[图片内容]\n{self.message.image_text}'
                if (user_text or '').startswith('## 用户提问：'):
                    user_text = (user_text or '').replace(
                        '\n\n## 题目内容：', f'{image_section}\n\n## 题目内容：', 1,
                    )
                else:
                    user_text = f'{user_text or ""}{image_section}'
            image_urls = []

        if practice_context and not (user_text or '').startswith('## 用户提问：'):
            user_text = f'''## 用户提问：
{user_text or ''}

## 题目内容：
{practice_context["question_content"]}

## 用户答案：
{practice_context["user_answer"]}'''
            if not (self.message.query or '').startswith('## 用户提问：'):
                self.message.query = f'''## 用户提问：
{raw_user_text or ''}

## 题目内容：
{practice_context["question_content"]}

## 用户答案：
{practice_context["user_answer"]}'''
                self.message.save(update_fields=['query'])
        if user_text:
            human_content.append({
                "type": "text",
                "text": user_text
            })

        if image_urls:
            for url in image_urls:
                human_content.append({
                    "type": "image_url",
                    "image_url": {"url": url}
                })

        messages.append(
            HumanMessage(content=human_content)
        )

        return messages

    def _append_mp_shuati_yantu_rag(
            self,
            system_content: str,
            user_text: str,
    ) -> str:
        """对齐旧知舟 2.0：命中配置关键词时追加研途背景知识。"""
        try:
            setting_rows = DYSettings.objects.filter(
                name__in=['rag_keywords', 'rag_backend_content'],
            )
            rag_keywords = []
            rag_backend_content = ''
            for setting_row in setting_rows:
                if setting_row.name == 'rag_keywords':
                    try:
                        parsed_keywords = json.loads(setting_row.value or '[]')
                    except (TypeError, ValueError, json.JSONDecodeError):
                        parsed_keywords = []
                    if isinstance(parsed_keywords, list):
                        rag_keywords = [
                            keyword for keyword in parsed_keywords
                            if isinstance(keyword, str) and keyword
                        ]
                elif setting_row.name == 'rag_backend_content':
                    rag_backend_content = setting_row.value or ''
        except Exception:
            logger.exception(
                'mp_shuati_load_yantu_rag_failed message_no=%s',
                self.message.message_no,
            )
            return system_content

        trigger_keyword = next(
            (keyword for keyword in rag_keywords if keyword in user_text),
            '',
        )
        # 对齐旧知舟 debug：文本未命中时再用 OCR 文本匹配关键词
        if (
            not trigger_keyword
            and self._is_mp_shuati_debug()
            and (self.message.image_text or '')
        ):
            trigger_keyword = next(
                (
                    keyword for keyword in rag_keywords
                    if keyword in (self.message.image_text or '')
                ),
                '',
            )
        if not trigger_keyword or not rag_backend_content:
            return system_content

        append_prompt_obj = PromptTemplate.objects.filter(
            app_no='chat2_rag_append',
        ).first()
        if append_prompt_obj:
            if self._is_mp_shuati_debug() and append_prompt_obj.debug_prompt_content:
                append_prompt = append_prompt_obj.debug_prompt_content
            else:
                append_prompt = append_prompt_obj.prompt_content or ''
        else:
            append_prompt = ''
        if not append_prompt:
            append_prompt = (
                '请通读并理解以下关于研途的所有知识并且以此作为背景回答用户所有问题，'
                '如果用户询问研途课程相关的问题，请严格按照研途背景知识尽量详细介绍公共课和专业课的不同阶段的课程安排，'
                '如需要推荐老师，请看准专业课学科再推荐，不要胡乱推荐'
            )
        self.message_tracing_log.add_tracing(
            tracing_type='chat2_prompt_add_yantu',
            query=user_text,
            answer=trigger_keyword,
        )
        return f'{append_prompt}\n\n\n{rag_backend_content}\n{system_content}'

    def _build_malicious_prompt_messages(self):
        """对齐旧知舟 2.0：恶意命中后改用 chat2_malicious_response 模板引导回答。"""
        prompt_template = PromptTemplate.objects.filter(
            app_no='chat2_malicious_response',
            is_deleted=False,
        ).first()
        if prompt_template:
            if self._is_mp_shuati_debug() and prompt_template.debug_prompt_content:
                sys_prompt = prompt_template.debug_prompt_content
            else:
                sys_prompt = prompt_template.prompt_content or ''
        else:
            sys_prompt = ''
        if not sys_prompt:
            sys_prompt = DEFAULT_MALICIOUS_RESPONSE_PROMPT

        return [
            SystemMessage(content=sys_prompt),
            HumanMessage(content=[{
                'type': 'text',
                'text': MALICIOUS_RESPONSE_USER_TEXT,
            }]),
        ]

    def _get_mp_shuati_context(
            self,
            user_text: Optional[str],
            include_practice_context: bool = True,
    ) -> Dict:
        if self._mp_shuati_context is not None:
            return self._mp_shuati_context

        self._mp_shuati_context = {}
        if self.conversation.scene != ZZConversation.Scene.MP_SHUATI_QA:
            return self._mp_shuati_context

        raw_scene_info = self.conversation.scene_info or {}
        if not isinstance(raw_scene_info, dict):
            logger.warning(
                "mp_shuati_qa scene_info is not dict: conversation=%s",
                self.conversation.conversation_no,
            )
            return self._mp_shuati_context

        try:
            scene_info = DYSceneInfoDto(**raw_scene_info)
        except Exception as e:
            logger.warning(
                "mp_shuati_qa scene_info invalid: conversation=%s, error=%s",
                self.conversation.conversation_no,
                e,
            )
            return self._mp_shuati_context

        if scene_info.scene != ChatAppScene.AI_SHUATI.value:
            logger.warning(
                'mp_shuati_qa scene_info scene mismatch: conversation=%s, scene=%s',
                self.conversation.conversation_no, scene_info.scene,
            )
            return self._mp_shuati_context

        system_sections = []
        user = self.message.user
        user_id = getattr(user, 'mp_user_id', '') or ''
        if not user_id and getattr(user, 'from_type', '') == 'mp':
            user_id = getattr(user, 'from_id', '') or ''
        subject_id = scene_info.subject_id or ''
        shuati_mode = scene_info.shuati_mode or ShuatiMode.GENERAL.value

        if user_id and subject_id and shuati_mode == ShuatiMode.GENERAL.value:
            try:
                user_knowledge_text = get_user_knowledge_mastery_text(user_id, subject_id)
                if user_knowledge_text:
                    system_sections.append(user_knowledge_text)
            except Exception as e:
                logger.warning(
                    "mp_shuati_qa get_user_knowledge_mastery_text failed: "
                    "conversation=%s, subject_id=%s, error=%s",
                    self.conversation.conversation_no, subject_id, e,
                )
            try:
                knowledge_analysis = self._analyze_mp_shuati_knowledge(
                    user_text or '', subject_id, user_id, scene_info,
                )
                system_sections.append(self._format_mp_shuati_knowledge_tips(knowledge_analysis))
            except Exception as e:
                logger.warning(
                    "mp_shuati_qa analyze_knowledge_mastery failed: "
                    "conversation=%s, subject_id=%s, error=%s",
                    self.conversation.conversation_no, subject_id, e,
                )

        practice_context = None
        if include_practice_context and shuati_mode in [
            ShuatiMode.GENERAL_QA.value,
            ShuatiMode.CHAPTER_QA.value,
            ShuatiMode.CHAPTER_ENHANCE_QA.value,
            ShuatiMode.KNOWLEDGE_BLOCK_QA.value,
            ShuatiMode.MATH_PRACTICE_QA.value,
        ]:
            practice_context = self._get_mp_shuati_practice_context(scene_info, user_id)
            if practice_context:
                app_subject_id = practice_context.get('subject_id')
                mapping = (
                    APPSubjectMap.objects.filter(app_subject_id=app_subject_id).first()
                    if app_subject_id else None
                )
                if mapping:
                    subject = mapping.subject_id
                elif (
                    shuati_mode == ShuatiMode.MATH_PRACTICE_QA.value
                    or app_subject_id == 'math'
                ):
                    subject = 'math'
                else:
                    subject = 'other'
                self.conversation.subject = subject
                self.conversation.save(update_fields=['subject'])
                self.message.subject = subject
                self.message.save(update_fields=['subject'])

        self._mp_shuati_context = {
            'system_context': "\n\n".join(section for section in system_sections if section),
            'practice_context': practice_context,
        }
        return self._mp_shuati_context

    def _is_mp_shuati_debug(self) -> bool:
        """对齐旧知舟控制台调试问答模式：message.inputs.is_debug。"""
        return bool((getattr(self.message, 'inputs', None) or {}).get('is_debug'))

    def _get_mp_shuati_sys_prompt_by_subject(self, subject_id: str) -> str:
        subject_prompt_record = SubjectPrompt.objects.filter(
            subject_id=subject_id, is_deleted=False,
        ).first()
        if subject_prompt_record:
            if self._is_mp_shuati_debug():
                return subject_prompt_record.debug_prompt or subject_prompt_record.prompt
            return subject_prompt_record.prompt

        if subject_id != 'other':
            other_prompt_record = SubjectPrompt.objects.filter(
                subject_id='other', is_deleted=False,
            ).first()
            if other_prompt_record:
                if self._is_mp_shuati_debug():
                    return other_prompt_record.debug_prompt or other_prompt_record.prompt
                return other_prompt_record.prompt

        return "默认通用回答：请简洁回答用户问题。"

    @staticmethod
    def _rebuild_mp_shuati_messages_from_saved(saved_prompt_messages: List[Dict]) -> list:
        messages = []
        for item in saved_prompt_messages or []:
            role = item.get('role')
            text = item.get('text') or ''
            if role == 'system':
                messages.append(SystemMessage(content=text))
            elif role == 'user':
                messages.append(HumanMessage(content=text))
            elif role == 'assistant':
                messages.append(AIMessage(content=text))
        return messages

    def _persist_mp_shuati_prompt_messages(self, messages) -> None:
        saved = PromptMessageUtil.langchain_prompt_messages_to_prompt_for_saving(messages)
        inputs = dict(getattr(self.message, 'inputs', None) or {})
        inputs['prompt_messages'] = saved
        self.message.inputs = inputs
        self.message.save(update_fields=['inputs'])

    def _write_mp_shuati_chat_record(self) -> None:
        if self._mp_shuati_record_written:
            return
        raw_scene_info = self.conversation.scene_info or {}
        if not isinstance(raw_scene_info, dict):
            return
        try:
            scene_info = DYSceneInfoDto(**raw_scene_info)
        except Exception:
            return
        if scene_info.scene != ChatAppScene.AI_SHUATI.value:
            return

        user = self.message.user
        user_id = getattr(user, 'mp_user_id', '') or ''
        if not user_id and getattr(user, 'from_type', '') == 'mp':
            user_id = getattr(user, 'from_id', '') or ''
        core_course_code = scene_info.subject_id or ''
        # AIShuatiChatRecord.message 外键指向旧 app.Message，CoLearn 无对应记录，故置空。
        AIShuatiChatRecord.objects.create(
            message=None,
            user_id=user_id,
            raw_query=self.message.query,
            subject_id=STCoreCourseSubjectMap.get(core_course_code, ''),
            core_course_code=core_course_code,
            mode=scene_info.shuati_mode or '',
            kp_id=scene_info.kp_id or '',
            question_id=scene_info.question_id or '',
        )
        self._mp_shuati_record_written = True

    def _analyze_mp_shuati_knowledge(self, user_text, subject_id, user_id, scene_info):
        names = list(STKnowledge.objects.filter(core_course_code=subject_id).values_list('name', flat=True))
        analysis_text = user_text
        if self.message.image_text:
            analysis_text = f'<input>{user_text}</input>\n\n<input>{self.message.image_text}</input>'
        extraction_prompt = f"""请从以下文本中提取属于这个学科且必须是在{names}中的的知识点列表:
                    文本: {analysis_text}
                    要求:
                    1. 只返回知识点名称，用逗号分隔
                    2. 每个知识点必须是该学科的标准术语
                    3. 不要包含解释或其他内容
                    4. 如果没有找到知识点，请返回大写的字母A"""
        started_at = time.perf_counter()
        response = LangChainLLMInvoke(
            model_provider=(
                'deepseek' if settings.DAYI_SCAN_MODEL in DAYI_DEEPSEEK_TEXT_MODEL_IDS
                else 'doubao'
            ),
            model_id=settings.DAYI_SCAN_MODEL,
            model_params={
                'temperature': 0.3,
                'reasoning_effort': scene_info.reasoning_effort,
            },
            stream=False,
        ).run_with_failover(
            [HumanMessage(content=extraction_prompt)],
            scene='mp_shuati_knowledge_extract', request_id=self.message.message_no,
        )
        latency = time.perf_counter() - started_at
        token_usage = response.usage
        self.message_tracing_log.add_tracing(
            tracing_type='chat2_extract_shuati_knowledge',
            query=analysis_text,
            content=extraction_prompt,
            answer=response.message.content,
            message_tokens=token_usage.prompt_tokens,
            answer_tokens=token_usage.completion_tokens,
            total_tokens=token_usage.total_tokens,
            latency=latency,
            model_provider=response.model_provider,
            model_id=response.model,
            model_params=response.model_params,
        )
        # 对齐旧知舟 2.0：知识点抽取 token 计入消息总量
        from zhizhou_pro.services.message_token_utils import accumulate_message_tokens
        accumulate_message_tokens(
            self.message,
            prompt_tokens=token_usage.prompt_tokens,
            completion_tokens=token_usage.completion_tokens,
            total_tokens=token_usage.total_tokens,
        )
        points = [point.strip() for point in response.message.content.split(',') if point.strip()]
        if points == ['A']:
            points = []
        adapter = LLMInvoke.__new__(LLMInvoke)
        adapter.user_id = user_id
        adapter.extract_shuati_knowledge = lambda text, course: points
        return LLMInvoke.analyze_knowledge_mastery(adapter, analysis_text, subject_id)

    @staticmethod
    def _format_mp_shuati_knowledge_tips(analysis):
        tips = ''
        for point in (analysis or {}).get('tagged_knowledge_points', []):
            if not tips:
                tips = '\n\n### 知识点掌握情况指导:\n'
            name, tag = point['name'], point['tag']
            if tag == '已掌握':
                tips += f'\n【{name}】(已掌握):\n- 可延伸实际场景应用案例\n- 关联进阶概念或交叉领域\n- 辨析特殊例外与易混细节\n'
            elif tag in ('待加强', '待强化'):
                tips += f'\n【{name}】(待加强):\n- 建议复盘核心定义、公式与逻辑\n- 分析错题原因（概念/计算/场景判断）\n- 补充基础题+变式题练习\n'
            elif tag == '未掌握':
                tips += f'\n【{name}】(未掌握):\n- 理解定义、作用及核心要素\n- 掌握最基础的原理或公式\n- 通过入门案例建立初步认知\n'
        return tips

    def _get_mp_shuati_practice_context(
            self,
            scene_info: DYSceneInfoDto,
            user_id: str,
    ) -> Optional[Dict]:
        if scene_info.shuati_mode == ShuatiMode.KNOWLEDGE_BLOCK_QA.value:
            # 知识块练习属于 zhizhou_pro 业务，明细 id 反查放在对应服务，不回退到旧知舟逻辑。
            from zhizhou_pro.services.knowledge_block_practice_service import (
                KnowledgeBlockPracticeService,
            )
            try:
                return KnowledgeBlockPracticeService.chat_practice_context(
                    mp_user_id=user_id,
                    round_question_id=scene_info.question_id,
                )
            except Exception as e:
                logger.warning(
                    "mp_shuati_qa knowledge_block practice context failed: "
                    "conversation=%s, round_question_id=%s, error=%s",
                    self.conversation.conversation_no,
                    scene_info.question_id,
                    e,
                )
                return None

        if scene_info.shuati_mode == ShuatiMode.MATH_PRACTICE_QA.value:
            from zhizhou_pro.services.math_practice_service import (
                MathPracticeRoundService,
            )
            try:
                return MathPracticeRoundService.chat_practice_context(
                    mp_user_id=user_id,
                    round_id=scene_info.round_id,
                    question_id=scene_info.question_id,
                )
            except Exception as e:
                logger.warning(
                    "mp_shuati_qa math_practice practice context failed: "
                    "conversation=%s, round_id=%s, question_id=%s, error=%s",
                    self.conversation.conversation_no,
                    scene_info.round_id,
                    scene_info.question_id,
                    e,
                )
                return None

        adapter = LLMInvoke.__new__(LLMInvoke)
        adapter.scene_info = scene_info
        adapter.user_id = user_id
        try:
            return LLMInvoke._get_user_practice_result(adapter)
        except Exception as e:
            logger.warning(
                "mp_shuati_qa get_user_practice_result failed: "
                "conversation=%s, question_id=%s, error=%s",
                self.conversation.conversation_no,
                scene_info.question_id,
                e,
            )
            return None
