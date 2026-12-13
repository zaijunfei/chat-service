import json
import re
import logging
import time
from dataclasses import dataclass
from typing import List, Optional, Iterable

from django.conf import settings

from app.core.model_runtime.entities.llm_entities import LLMResult
from app.core.prompt.utils.prompt_message_util import PromptMessageUtil
from app.libs.baidu_ocr import BaiduOcr as ExternalBaiduOcr
from app.models import PromptTemplate
from ai_dayi.services.dayiapp import DAYI_DEEPSEEK_TEXT_MODEL_IDS
from langchain_core.messages import SystemMessage, HumanMessage
from zhizhou_pro.intent_config import (
    get_agent_config_from_db, get_agent_function_from_db, get_default_agent_id,
    restore_int_keys,
)
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.models import ZZMessage, ZZAgent, ZZMessageRouter, ZZEnergyConsumption
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.message_tracing_service import MessageTracingLog

logger = logging.getLogger(__name__)


@dataclass
class IntentDecision:
    """不依赖 ZZMessage / 计费单的意图决策结果。"""
    agent_code: str
    route_type: str
    route_desc: str
    llm_result: Optional[LLMResult] = None


class IntentRecognitionService:
    def __init__(self):
        # 缓存层（Redis JSONSerializer）会把 int 键还原成 str，这里统一成 int，
        # 否则候选集过滤与强特征白名单都会静默失效。
        self.agent_config = restore_int_keys(get_agent_config_from_db())
        self.agent_functions = restore_int_keys(get_agent_function_from_db())
        self.default_agent = get_default_agent_id()

    def baidu_ocr_get_text(
            self, image_url: str, *,
            scene: str = 'intent_recognition',
            user_id: int | None = None,
            message_no: str | None = None,
    ) -> str:
        try:
            image_url = image_url.rstrip(',')
            result = ExternalBaiduOcr().basic_accurate_ex(
                image_file_url=image_url, scene=scene, user_id=user_id, message_no=message_no,
            )
            # provider 是实际出结果的那家：百度额度耗尽时会兜底成阿里云
            logger.info('返回%s OCR识别结果: %s', result.provider, result.lines)

            if not result.succeeded:
                logger.error(
                    'OCR返回异常 provider=%s code=%s msg=%s',
                    result.provider, result.error_code, result.error_msg,
                )
                return ''
            return ' '.join(line for line in result.lines if line)
        except Exception as e:
            logger.error(f"OCR提取图片文字失败，url={image_url}，错误：{str(e)}")
            return ''

    def ocr_images(
            self, image_urls: list, *,
            scene: str = 'intent_recognition',
            user_id: int | None = None,
            message_no: str | None = None,
    ) -> str:
        if not image_urls:
            return ''

        image_text_arr = []
        for url in image_urls:
            ocr_text = self.baidu_ocr_get_text(url, scene=scene, user_id=user_id, message_no=message_no)
            image_text_arr.append(f'[图片内容]: {ocr_text}')

        return '\n'.join(image_text_arr)

    def ocr_images_by_model(
            self,
            image_urls: list,
            message: ZZMessage,
            reasoning_effort: str = 'medium',
    ) -> str:
        """刷题问答对齐旧知舟 2.0：视觉多模态 OCR。"""
        if not image_urls:
            return ''

        start_time = time.perf_counter()
        sys_prompt = '请识别并提取出图片内容，不做额外解释或回答'
        content = [{'type': 'text', 'text': sys_prompt}]
        for url in image_urls:
            content.append({'type': 'image_url', 'image_url': {'url': url}})
        prompt_messages = [HumanMessage(content=content)]
        message_json = PromptMessageUtil.langchain_prompt_messages_to_prompt_for_saving(prompt_messages)

        visual_ocr_model_name = settings.DAYI_TEXT_MODEL or 'doubao-seed-1-8-251228'
        tracing_log = MessageTracingLog(message)

        try:
            llm_result = LangChainLLMInvoke(
                model_provider=(
                    'deepseek' if visual_ocr_model_name in DAYI_DEEPSEEK_TEXT_MODEL_IDS
                    else 'doubao'
                ),
                model_id=visual_ocr_model_name,
                model_params={'temperature': 0.3, 'reasoning_effort': reasoning_effort or 'medium'},
                stream=False,
            ).run_with_failover(
                prompt_messages, scene='mp_shuati_ocr', request_id=message.message_no,
            )
            result = (llm_result.message.content or '').strip()
            usage = llm_result.usage
            tracing_log.add_tracing(
                tracing_type='chat2_llm_ocr',
                query=json.dumps({'images': image_urls}, ensure_ascii=False),
                content=message_json,
                answer=result,
                message_tokens=usage.prompt_tokens,
                answer_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
                latency=time.perf_counter() - start_time,
                model_provider=llm_result.model_provider,
                model_id=llm_result.model,
                model_params=llm_result.model_params,
            )
            from zhizhou_pro.services.message_token_utils import accumulate_message_tokens
            accumulate_message_tokens(
                message,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
            )
            return result
        except Exception:
            logger.exception('mp_shuati model_ocr failed message_no=%s', message.message_no)
            return ''

    @staticmethod
    def regex_match_text(text: str, pattern: str) -> bool:
        """正则匹配文本"""
        if not text or not pattern:
            return False
        return re.search(pattern, text) is not None

    def _allowed_agent_ids(self, allowed_codes: Optional[Iterable[str]]) -> Optional[set[int]]:
        if not allowed_codes:
            return None
        return set(
            ZZAgent.objects.filter(
                code__in=list(allowed_codes), is_deleted=False,
            ).values_list('id', flat=True)
        )

    def _agent_function_subset(self, allowed_ids: Optional[set[int]]) -> dict:
        if allowed_ids is None:
            return self.agent_functions
        # 缓存 JSON 序列化可能留下 str 键，这里按字符串比较，避免候选被全部过滤掉。
        allowed = {str(agent_id) for agent_id in allowed_ids}
        return {
            agent_id: function
            for agent_id, function in self.agent_functions.items()
            if str(agent_id) in allowed
        }

    @staticmethod
    def _agent_code_by_id(agent_id: int) -> Optional[str]:
        return ZZAgent.objects.filter(
            id=agent_id, is_deleted=False,
        ).values_list('code', flat=True).first()

    def _judge_intent_by_llm(
            self,
            user_input: str,
            *,
            scene: str,
            request_id: str,
            allowed_codes: Optional[Iterable[str]] = None,
    ) -> tuple[Optional[str], Optional[LLMResult]]:
        """只做 LLM 意图判断，不写日志、不建消费单。"""
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_intent_router').first()
        if not prompt_template:
            logger.warning("未找到zhizhou_pro_intent_router对应的Prompt模板")
            return None, None

        allowed_ids = self._allowed_agent_ids(allowed_codes)
        agent_functions = self._agent_function_subset(allowed_ids)
        prompt = (prompt_template.prompt_content
                  .replace('{user_input}', user_input)
                  .replace('{agent_functions}', str(agent_functions)))
        logger.info(
            '[intent_llm_prompt] path=photo_study request_id=%s template=%s candidates=%s prompt=\n%s',
            request_id, prompt_template.app_no, list(agent_functions), prompt,
        )
        if not agent_functions:
            logger.warning(
                'intent_llm_candidates_empty request_id=%s allowed_ids=%s',
                request_id, sorted(allowed_ids or []),
            )

        messages = [
            SystemMessage(content=prompt),
            HumanMessage(content=[{"type": "text", "text": user_input}])
        ]

        internal_model_config = EnergyService.get_internal_model_config()
        llm_service = LangChainLLMInvoke(
            model_provider=internal_model_config.model_provider,
            model_id=internal_model_config.model_id,
            model_params=internal_model_config.model_params,
            stream=False
        )

        intent_llm_result: LLMResult = llm_service.run_with_failover(
            messages, scene=scene, request_id=request_id,
        )
        intent_result = intent_llm_result.message.content
        logger.info(
            '[intent_llm_raw] request_id=%s model=%s/%s raw=%r',
            request_id, intent_llm_result.model_provider,
            intent_llm_result.model, intent_result,
        )

        try:
            raw_agent_id = json.loads(intent_result).get('agent_id')
            agent_id = int(raw_agent_id)
        except (TypeError, ValueError, AttributeError):
            # 调用已经发生，即使返回格式无效也保留实际 usage。
            return None, intent_llm_result

        if agent_id is None:
            return None, intent_llm_result
        if allowed_ids is not None:
            if agent_id not in allowed_ids:
                logger.warning(f"LLM返回的agent_id {agent_id} 不在限定候选范围内")
                return None, intent_llm_result
        elif (
            agent_id not in self.agent_functions
            and str(agent_id) not in self.agent_functions
        ):
            logger.warning(f"LLM返回的agent_id {agent_id} 不在有效范围内")
            return None, intent_llm_result

        agent_code = self._agent_code_by_id(agent_id)
        if not agent_code:
            return None, intent_llm_result
        if allowed_codes and agent_code not in set(allowed_codes):
            logger.warning(f"LLM返回的agent code {agent_code} 不在限定候选范围内")
            return None, intent_llm_result
        return agent_code, intent_llm_result

    def decide_intention(
            self,
            user_input: Optional[str],
            *,
            scene: str,
            request_id: str,
            allowed_codes: Optional[Iterable[str]] = None,
    ) -> IntentDecision:
        """拍照学习等确认前场景使用的决策：无日志、无计费、限定候选集合。"""
        allowed_ids = self._allowed_agent_ids(allowed_codes)
        pure_content = (user_input or '').strip()
        default_code = 'qa'
        llm_result = None

        if pure_content:
            for agent_id, cfg in self.agent_config.items():
                if allowed_ids is not None and agent_id not in allowed_ids:
                    continue
                strong_kw_match = any(
                    kw in pure_content for kw in cfg.get("strong_keywords", [])
                )
                if strong_kw_match:
                    agent_code = self._agent_code_by_id(agent_id)
                    if agent_code:
                        return IntentDecision(
                            agent_code=agent_code,
                            route_type=ZZMessageRouter.RouteType.feature_match,
                            route_desc=f"匹配agent({cfg['name']})强特征关键词",
                        )

                pattern = cfg.get("strong_patterns", "")
                if pattern and self.regex_match_text(pure_content, pattern):
                    agent_code = self._agent_code_by_id(agent_id)
                    if agent_code:
                        return IntentDecision(
                            agent_code=agent_code,
                            route_type=ZZMessageRouter.RouteType.feature_match,
                            route_desc=f"匹配agent({cfg['name']})强特征正则: {pattern}",
                        )

            try:
                agent_code, llm_result = self._judge_intent_by_llm(
                    pure_content,
                    scene=scene,
                    request_id=request_id,
                    allowed_codes=allowed_codes,
                )
            except Exception:
                logger.error('拍照学习 LLM 意图识别异常', exc_info=True)
                agent_code, llm_result = None, None
            if agent_code:
                return IntentDecision(
                    agent_code=agent_code,
                    route_type=ZZMessageRouter.RouteType.llm_match,
                    route_desc=f"LLM识别结果: {agent_code}",
                    llm_result=llm_result,
                )

        return IntentDecision(
            agent_code=default_code,
            route_type=ZZMessageRouter.RouteType.default_qa,
            route_desc="默认兜底答疑",
            llm_result=llm_result,
        )

    def llm_intent_judgment(
            self,
            user_input: str,
            message_tracing_log: MessageTracingLog,
            message: ZZMessage,
    ) -> Optional[int]:
        try:
            prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_intent_router').first()
            if not prompt_template:
                logger.warning("未找到zhizhou_pro_intent_router对应的Prompt模板")
                return None

            prompt = (prompt_template.prompt_content
                                .replace('{user_input}', user_input)
                                .replace('{agent_functions}', str(self.agent_functions)))

            messages = [
                SystemMessage(content=prompt),
                HumanMessage(content=[{"type": "text", "text": user_input}])
            ]

            internal_model_config = EnergyService.get_internal_model_config()
            llm_service = LangChainLLMInvoke(
                model_provider=internal_model_config.model_provider,
                model_id=internal_model_config.model_id,
                model_params=internal_model_config.model_params,
                stream=False
            )

            intent_llm_result: LLMResult = llm_service.run_with_failover(
                messages,
                scene=f'{getattr(message.conversation, "platform", "pc")}:{message.conversation.scene}:intent_recognition',
                request_id=message.message_no,
            )
            if message_tracing_log:
                message_tracing_log.add_tracing_by_llm_result(
                    'zhizhou_pro_intent_router',
                    user_input,
                    intent_llm_result
                )
            intent_result = intent_llm_result.message.content

            # 解析agent_id
            agent_id = None
            intent_json = json.loads(intent_result)
            raw_agent_id = intent_json.get('agent_id')
            try:
                agent_id = int(raw_agent_id)
            except (TypeError, ValueError):
                logger.warning(f"LLM返回的agent_id无法转为int: {raw_agent_id}")
                agent_id = None

            if agent_id is not None \
                    and agent_id not in self.agent_functions \
                    and str(agent_id) not in self.agent_functions:
                logger.warning(f"LLM返回的agent_id {agent_id} 不在有效范围内")
                agent_id = None

            agent_code = ZZAgent.objects.filter(id=agent_id).values_list(
                'code', flat=True
            ).first()
            consumption_feature_code = {
                'qa': ZZEnergyConsumption.Feature.QA,
                'wrong_question': ZZEnergyConsumption.Feature.WRONG_QUESTION_EXTRACTION,
                'note': ZZEnergyConsumption.Feature.NOTE_EXTRACTION,
            }.get(agent_code, ZZEnergyConsumption.Feature.QA)
            EnergyService.start_message_consumption(
                message=message,
                feature_code=consumption_feature_code,
                llm_result=intent_llm_result,
            )

            return agent_id

        except Exception as e:
            logger.error(f"LLM同步意图识别异常: {str(e)}", exc_info=True)
            return None

    def save_route_record(
            self,
            message_id: int,
            route_type: str,
            route_desc: str,
            intention: int,
    ):
        try:

            agent = ZZAgent.objects.filter(id=intention).first()

            ZZMessageRouter.objects.create(
                message_id=message_id,
                route_type=route_type,
                route_desc=route_desc,
                intention=agent.code,
                # agent_id=agent.id if agent else None
            )

        except Exception as e:
            logger.error(f"保存消息路由记录失败: {e}")

    def get_intention_type(
            self,
            message: ZZMessage,
            user_text: Optional[str] = None,
            image_urls: Optional[List[str]] = None,
            selected_intention: Optional[int] = None,
    ) -> int:
        try:
            # 1. 用户指定意图，直接返回
            if selected_intention is not None:
                self.save_route_record(
                    message.id,
                    ZZMessageRouter.RouteType.direct,
                    "用户直接选择意图",
                    selected_intention
                )

                logger.info(f"用户指定意图类型：{selected_intention}")
                return selected_intention

            # 2. 整合用户输入（文本+图片OCR）
            pure_content_list = []  # 纯文本（用于规则匹配）

            # 处理文本输入
            if user_text and user_text.strip():
                pure_content_list.append(user_text.strip())

            # 处理图片输入
            if image_urls:
                ocr_text = self.ocr_images(
                    image_urls, user_id=message.user_id, message_no=message.message_no,
                )
                if ocr_text:
                    pure_ocr = ocr_text.replace('[图片内容]: ', '').strip()
                    if pure_ocr:
                        pure_content_list.append(pure_ocr)
                        message.image_text = pure_ocr
                        message.save(update_fields=['image_text'])

            # 无有效输入，返回默认意图
            if not pure_content_list:
                logger.warning("用户无有效输入，返回默认答疑意图")
                self.save_route_record(
                    message.id,
                    ZZMessageRouter.RouteType.default_qa,
                    "默认兜底答疑",
                    self.default_agent
                )

                return self.default_agent

            pure_content = "\n".join(pure_content_list)
            logger.info(f"整合后的用户输入：{pure_content}")

            # 3. 强特征精准匹配（关键词 + 正则）
            for agent_id, cfg in self.agent_config.items():
                # 强特征关键词匹配
                strong_kw_match = any(kw in pure_content for kw in cfg.get("strong_keywords", []))
                if strong_kw_match:
                    desc = f"匹配agent({cfg['name']})强特征关键词"
                    logger.info(desc)
                    self.save_route_record(
                        message.id,
                        ZZMessageRouter.RouteType.feature_match,
                        desc,
                        agent_id
                    )
                    return agent_id

                # 强特征正则匹配
                pattern = cfg.get("strong_patterns", "")
                if pattern and self.regex_match_text(pure_content, pattern):
                    desc = f"匹配agent({cfg['name']})强特征正则: {pattern}"
                    logger.info(desc)
                    self.save_route_record(
                        message.id,
                        ZZMessageRouter.RouteType.feature_match,
                        desc,
                        agent_id
                    )
                    return agent_id

            # 4. LLM同步判断意图
            llm_agent_id = self.llm_intent_judgment(
                pure_content,
                message_tracing_log=MessageTracingLog(message),
                message=message,
            )
            if llm_agent_id:
                desc = f"LLM识别结果: {llm_agent_id}"
                self.save_route_record(
                    message.id,
                    ZZMessageRouter.RouteType.llm_match,
                    desc,
                    llm_agent_id
                )
                return llm_agent_id

            # 5. 默认兜底：答疑意图
            logger.info("所有匹配失败，返回默认答疑意图")
            self.save_route_record(
                message.id,
                ZZMessageRouter.RouteType.default_qa,
                "默认兜底答疑",
                self.default_agent
            )

            return self.default_agent

        except Exception as e:
            logger.error(f"意图识别异常: {str(e)}", exc_info=True)
            self.save_route_record(
                message.id,
                ZZMessageRouter.RouteType.default_qa,
                "默认兜底答疑",
                self.default_agent
            )
            return self.default_agent
