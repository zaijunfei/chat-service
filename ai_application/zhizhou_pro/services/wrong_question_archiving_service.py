import logging
import json
import re
import time
import jieba
from typing import List, Dict, Callable, Optional, Any
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from langchain.schema import SystemMessage, HumanMessage
from django.db.models import F
from app.api.dto import WrongQuestionArchivingDto
from app.errors import ConversationNotFoundError
from app.libs.ding_robot import send_dingtalk_message_by_env2
from app.models import PromptTemplate
from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.models import ZZConversation, ZZAgentTask, ZZWQChapter, ZZWQKnowledge, ZZWrongQuestion, ZZAgent, \
    ZZPresetCourse, ZZPresetChapter, ZZUser, ZZAgentWQDetail
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.services.latex_utils import fix_latex_matrix_row_commands
from zhizhou_pro.intent_config import (
    get_llm_matchable_preset_chapters,
    resolve_preset_chapter_name_for_llm,
)
from zhizhou_pro.services.preset_knowledge_service import (
    _get_chapter_name_by_knowledge,
)
from zhizhou_pro.services.knowledge_level_service import (
    ensure_knowledge_levels,
    level_create_kwargs,
)
from django.utils import timezone
from zhizhou_pro.services.energy_service import EnergyService

logger = logging.getLogger(__name__)


def resolve_archiving_user(dto):
    """优先按 conversation_id 取用户；无会话来源（如小程序提取）时按 user_id 取。"""
    if getattr(dto, 'conversation_id', ''):
        conversation = ZZConversation.objects.filter(
            conversation_no=dto.conversation_id,
            is_deleted=False,
        ).first()
        if conversation:
            return conversation.user
    if getattr(dto, 'user_id', None):
        user = ZZUser.objects.filter(is_deleted=False, id=dto.user_id).first()
        if user:
            return user
    raise ConversationNotFoundError()


class WrongQuestionArchivingService:

    APP_CONFIG = {
        "chapter_identify": "zhizhou_pro_kg_identify",
        "knowledge_match": "zhizhou_pro_kg_match",
        "question_structurize": "zhizhou_pro_question_structurize",
        "chapter_generation": "zhizhou_pro_chapter_generate"
    }

    RETRY_CONFIG = {
        "max_retries": 3,
        "retry_delay": 2
    }

    SIMILARITY_CONFIG = {
        "threshold": 0.8,
    }

    @staticmethod
    def _fix_latex_backslashes(text: str) -> str:
        text = text.replace('\\$', '$')
        text = re.sub(r'(?<!\\)\\([a-zA-Z0-9]+)', r'\\\\\1', text)
        text = re.sub(r'(?<!\\)\\([{}])', r'\\\\\1', text)
        return fix_latex_matrix_row_commands(text)

    @classmethod
    def _safe_json_loads(cls, text: str) -> dict:
        try:
            return json.loads(fix_latex_matrix_row_commands(text))
        except json.JSONDecodeError:
            return json.loads(cls._fix_latex_backslashes(text))

    @classmethod
    def create_archiving_agent_task(cls, dto) -> tuple[ZZAgentTask, AgentTracingLog]:
        agent: ZZAgent = ZZAgent.objects.filter(code="wrong_question_archiving",is_deleted=False).first()
        if not agent:
            raise ValueError('wrong_question_archiving agent not exist')
        user = resolve_archiving_user(dto)
        source_id = (
            dto.conversation_id
            or (str(dto.source_task_id) if dto.source_task_id else '')
            or f'mp_{user.id}'
        )

        agent_task = ZZAgentTask.objects.create(
            agent=agent,
            user_id=user.id,
            agent_code="wrong_question_archiving",
            source_type="wrong_question_archiving",
            source_id=source_id,
            query=f"错题归档记录/知识点：{dto.knowledge_name}",
            status=ZZAgentTask.Status.not_answered
        )
        agent_tracing_log = AgentTracingLog(agent_task)
        return agent_task, agent_tracing_log

    @classmethod
    def process(cls, dto):
        try:
            agent_task, agent_tracing_log = cls.create_archiving_agent_task(dto)
            # 0. 有 qgs_id 时按 id 定章，否则按名反查
            preset_chapter_name = _get_chapter_name_by_knowledge(
                dto.knowledge_name,
                dto.core_course_name,
                qgs_knowledge_id=getattr(dto, 'qgs_knowledge_id', None),
            )

            # 1. 识别/创建章节
            chapter = cls._identify_or_create_chapter(
                dto, agent_task, agent_tracing_log,
                preset_chapter_name=preset_chapter_name
            )
            # 2. 匹配/创建知识点
            knowledge = cls._match_or_create_knowledge(dto, chapter,agent_task, agent_tracing_log)
            # 3. 归档错题
            question_id = cls._archive_wrong_question(dto, knowledge,agent_task, agent_tracing_log)
            now = timezone.now()
            ZZAgentTask.objects.filter(id=agent_task.id).update(
                status="normal",
                finished_time=now,
                response_latency=(now - agent_task.add_time).total_seconds()
            )
            EnergyService.complete_internal_consumption(agent_task)
            if question_id:
                return {
                    "chapter": {
                        "id": chapter.id,
                        "name": chapter.name
                    },
                    "knowledge": {
                        "id": knowledge.id,
                        "name": knowledge.name
                    },
                    "question_id": question_id,
                    "notice": "错题归档成功！",
                }
            else:
                return {
                    "chapter": {
                        "id": chapter.id,
                        "name": chapter.name
                    },
                    "knowledge": {
                        "id": knowledge.id,
                        "name": knowledge.name
                    },
                    "question_id": None,
                    "notice": "错题归档失败：题目重复",
                }
        except Exception as e:
            logger.error(f"错题归档全流程异常：{str(e)}", exc_info=True)
            EnergyService.fail_internal_consumption(agent_task)
            ZZAgentTask.objects.filter(id=agent_task.id).update(
                status="error",
                error_msg=str(e),
                finished_time=timezone.now(),
            )
            send_dingtalk_message_by_env2(
                f'❌【知舟CoLearn】研修中心错题归档失败\n'
                f'task_id: {agent_task.id}\n'
                f'知识点: {dto.knowledge_name}\n'
                f'错误: {str(e)}',
                at_all=False,
                at_mobiles=["18351173659"],
                append_at_text=False
            )
            return {
                "chapter": None,
                "knowledge": None,
                "question_id": None,
                "notice": f"错题归档失败：{str(e)}",
            }

    @classmethod
    def _identify_or_create_chapter(cls, dto,agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog,
                                    preset_chapter_name: str = None):
        preset_chapter_name = resolve_preset_chapter_name_for_llm(preset_chapter_name)
        user = resolve_archiving_user(dto)

        # 从预置学科获取对应的预置章节
        preset_course = ZZPresetCourse.objects.filter(
            core_course_code=dto.core_course_code, is_deleted=False
        ).first()

        if preset_course:
            candidate_chapter_names = cls._wait_for_preset_chapters(preset_course, dto)
        else:
            # 新增学科：LLM 生成章节列表并存入预置表
            preset_course, candidate_chapter_names = cls._create_preset_course_and_chapters(
                dto, agent_task, agent_tracing_log
            )

        if not candidate_chapter_names:
            raise ValueError(f"学科 {dto.core_course_name} 下没有可用的章节")

        # 如果预制知识点已确定章节，直接使用，跳过 LLM 章节识别
        if preset_chapter_name and preset_chapter_name in candidate_chapter_names:
            chapter_name = preset_chapter_name
        else:
            messages = cls._build_chapter_prompt(dto, candidate_chapter_names)

            chapter_name = cls._call_llm_with_chapter_identify(
                app_scene="chapter_identify",
                messages=messages,
                validator=lambda res: res in candidate_chapter_names,
                fallback_value=candidate_chapter_names[0],
                agent_task=agent_task,
                agent_tracing_log=agent_tracing_log,
                dto=dto
            )

        # 获取用户已有章节
        existing_chapters = ZZWQChapter.objects.filter(
            is_deleted=False,
            user=user,
            preset_course=preset_course
        )

        chapter = existing_chapters.filter(name=chapter_name).first()
        if not chapter:
            chapter = ZZWQChapter.objects.create(
                user=user,
                preset_course=preset_course,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                name=chapter_name
            )

        return chapter

    CHAPTER_WAIT_CONFIG = {
        "max_wait_attempts": 15,
        "wait_interval": 2,
    }

    @classmethod
    def _wait_for_preset_chapters(cls, preset_course, dto) -> List[str]:
        """等待预置章节生成完成（处理并发场景下学科已建但章节未就绪的时间差）"""
        candidate_chapter_names = list(
            get_llm_matchable_preset_chapters(preset_course).values_list('name', flat=True)
        )
        if candidate_chapter_names:
            return candidate_chapter_names

        # 章节为空，可能是另一个并发任务正在生成中，轮询等待
        logger.info(f"学科[{dto.core_course_name}]预置章节为空，等待并发任务生成完成...")
        for i in range(cls.CHAPTER_WAIT_CONFIG["max_wait_attempts"]):
            time.sleep(cls.CHAPTER_WAIT_CONFIG["wait_interval"])
            candidate_chapter_names = list(
                get_llm_matchable_preset_chapters(preset_course).values_list('name', flat=True)
            )
            if candidate_chapter_names:
                logger.info(f"学科[{dto.core_course_name}]预置章节已就绪（等待{(i + 1) * cls.CHAPTER_WAIT_CONFIG['wait_interval']}秒）")
                return candidate_chapter_names

        logger.error(f"学科[{dto.core_course_name}]等待预置章节超时")
        return []

    @classmethod
    def _create_preset_course_and_chapters(cls, dto, agent_task, agent_tracing_log):
        """新增学科时，LLM 生成章节列表并存入预置表（防并发重复创建）"""
        # 用 get_or_create 防止并发重复创建学科
        preset_course, created = ZZPresetCourse.objects.get_or_create(
            core_course_code=dto.core_course_code,
            is_deleted=False,
            defaults={
                "subject_id": dto.subject_id,
                "subject_name": dto.subject_name,
                "core_course_name": dto.core_course_name,
            }
        )

        if not created:
            # 另一个并发任务已创建该学科，等待其章节生成完成
            candidate_chapter_names = cls._wait_for_preset_chapters(preset_course, dto)
            if candidate_chapter_names:
                return preset_course, candidate_chapter_names
            raise ValueError(f"学科 {dto.core_course_name} 并发创建后章节仍为空")

        # 当前任务负责生成章节
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_chapter_generate',is_deleted=False).first()
        if not prompt_template:
            raise ValueError("未找到章节生成的PromptTemplate（app_no='zhizhou_pro_chapter_generate'）")

        prompt = prompt_template.prompt_content.replace('{course_name}', dto.core_course_name)
        messages = [HumanMessage(content=prompt)]

        max_retries = cls.RETRY_CONFIG["max_retries"]
        chapter_names = []
        for attempt in range(max_retries):
            try:
                result = cls._call_llm("chapter_generation", messages, dto, agent_task, agent_tracing_log)
                parsed = json.loads(result)
                if isinstance(parsed, list) and all(isinstance(c, str) for c in parsed):
                    chapter_names = parsed
                    break
                elif isinstance(parsed, dict) and 'chapters' in parsed:
                    chapter_names = [c if isinstance(c, str) else c.get('name', '') for c in parsed['chapters']]
                    break
            except ModelFailoverError:
                preset_course.is_deleted = True
                preset_course.save(update_fields=["is_deleted"])
                raise
            except (json.JSONDecodeError, Exception) as e:
                logger.warning(f"章节生成LLM返回解析失败（第{attempt + 1}次）：{e}")
                time.sleep(cls.RETRY_CONFIG["retry_delay"])

        if not chapter_names:
            # 生成失败时清理已创建的空学科，避免其他任务永远等待空章节
            preset_course.is_deleted = True
            preset_course.save(update_fields=["is_deleted"])
            raise ValueError(f"LLM 未能为学科 {dto.core_course_name} 生成章节列表")

        ZZPresetChapter.objects.bulk_create([
            ZZPresetChapter(course=preset_course, name=name, sort=idx)
            for idx, name in enumerate(chapter_names)
        ])

        return preset_course, chapter_names

    @classmethod
    def _build_chapter_prompt(cls, dto, candidate_chapters: List[str]) -> List[HumanMessage]:

        chapter_text = "\n".join(candidate_chapters) if candidate_chapters else "暂无章节"
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_kg_identify',is_deleted=False).first()
        if not prompt_template:
            raise ValueError(f"未找到对应的PromptTemplate（app_no='zhizhou_pro_kg_identify'）")

        prompt = (prompt_template.prompt_content
                  .replace('{core_course_name}', dto.core_course_name)
                  .replace('{chapter_text}', chapter_text)
                  .replace('{knowledge_name}', dto.knowledge_name))
        return [HumanMessage(content=prompt)]

    @classmethod
    def _resolve_qgs_knowledge_id(cls, dto) -> int | None:
        if getattr(dto, 'qgs_knowledge_id', None):
            return dto.qgs_knowledge_id
        from zhizhou_pro.services.preset_knowledge_service import resolve_qgs_knowledge_id
        return resolve_qgs_knowledge_id(dto.knowledge_name, dto.core_course_name)

    @classmethod
    def _match_or_create_knowledge(cls, dto, chapter,agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog):
        # 获取章节下已有知识点
        user = resolve_archiving_user(dto)

        determined_qgs_id = getattr(dto, 'qgs_knowledge_id', None) or None
        qgs_knowledge_id = cls._resolve_qgs_knowledge_id(dto)
        level_opts = dict(
            knowledge_name=dto.knowledge_name,
            core_course_name=getattr(dto, 'core_course_name', None) or '',
            agent_task=agent_task,
            agent_tracing_log=agent_tracing_log,
        )
        knowledges = ZZWQKnowledge.objects.filter(
            user=user,
            chapter=chapter,
            is_deleted=False
        )

        # 已有确定的 qgs_id：不走 LLM kg_match，同章同名复用；qgs 冲突则新建
        if determined_qgs_id:
            same_name = knowledges.filter(name=dto.knowledge_name).first()
            if same_name and (
                not same_name.qgs_knowledge_id
                or same_name.qgs_knowledge_id == determined_qgs_id
            ):
                if not same_name.qgs_knowledge_id:
                    same_name.qgs_knowledge_id = determined_qgs_id
                    same_name.save(update_fields=["qgs_knowledge_id", "modified_time"])
                ensure_knowledge_levels(
                    same_name, determined_qgs_id, dto.core_course_code, **level_opts
                )
                return same_name
            return ZZWQKnowledge.objects.create(
                user=user,
                chapter=chapter,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                name=dto.knowledge_name,
                qgs_knowledge_id=determined_qgs_id,
                **level_create_kwargs(
                    determined_qgs_id, dto.core_course_code, **level_opts
                ),
            )

        # 无确定 qgs_id：沿用 LLM match
        if not knowledges.exists():
            return ZZWQKnowledge.objects.create(
                user=user,
                chapter=chapter,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                name=dto.knowledge_name,
                qgs_knowledge_id=qgs_knowledge_id,
                **level_create_kwargs(
                    qgs_knowledge_id, dto.core_course_code, **level_opts
                ),
            )

        messages = cls._build_knowledge_prompt(dto.knowledge_name, knowledges)

        llm_result = cls._call_llm_with_kg_match(
            app_scene="knowledge_match",
            messages=messages,
            fallback_value=json.dumps({
                "type": "new",
                "knowledge_name": dto.knowledge_name,
                "knowledge_id": ""
            }),
            dto=dto,
            agent_task=agent_task,
            agent_tracing_log=agent_tracing_log
        )

        # 解析结果
        parsed_result = cls._parse_match_json(llm_result)
        knowledge =None
        # 匹配已有知识点
        if parsed_result["type"] == "match":
            if parsed_result.get("knowledge_id"):
                knowledge = knowledges.filter(id=int(parsed_result["knowledge_id"])).first()
            # 兜底：ID 匹配失败时，再用名称匹配
            if not knowledge and parsed_result.get("knowledge_name"):
                knowledge = knowledges.filter(name=parsed_result["knowledge_name"]).first()
            if knowledge:
                if qgs_knowledge_id and not knowledge.qgs_knowledge_id:
                    knowledge.qgs_knowledge_id = qgs_knowledge_id
                    knowledge.save(update_fields=["qgs_knowledge_id", "modified_time"])
                ensure_knowledge_levels(
                    knowledge, qgs_knowledge_id, dto.core_course_code, **level_opts
                )
                return knowledge

        # 创建新知识点
        knowledge = ZZWQKnowledge.objects.create(
            user=user,
            chapter=chapter,
            subject_id=dto.subject_id,
            core_course_code=dto.core_course_code,
            name=dto.knowledge_name,
            qgs_knowledge_id=qgs_knowledge_id,
            **level_create_kwargs(
                qgs_knowledge_id, dto.core_course_code, **level_opts
            ),
        )

        return knowledge

    @classmethod
    def _build_knowledge_prompt(cls, new_knowledge: str, existing_knowledges: List[ZZWQKnowledge]) -> List[
        HumanMessage]:
        if existing_knowledges:
            knowledge_text = "\n".join([
                f"ID: {k.id} | 名称: {k.name}"
                for k in existing_knowledges
            ])
        else:
            knowledge_text = "暂无知识点"

        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_kg_match',is_deleted=False).first()
        if not prompt_template:
            raise ValueError(f"未找到对应的PromptTemplate（app_no='zhizhou_pro_kg_match'）")

        prompt = (prompt_template.prompt_content
                  .replace('{knowledge_text}', knowledge_text)
                  .replace('{new_knowledge}', new_knowledge))

        return [HumanMessage(content=prompt)]

    @classmethod
    def _validate_knowledge_json(cls, llm_result: str) -> bool:
        try:
            parsed = cls._safe_json_loads(llm_result)
            # 检查必要字段
            required_fields = ["type", "knowledge_name", "knowledge_id"]
            if not all(field in parsed for field in required_fields):
                return False
            # 检查type值仅允许 match/new
            if parsed["type"] not in ["match", "new"]:
                return False
            # # 检查字段类型：knowledge_id为字符串（match时为ID，new时为空字符串）
            # if not isinstance(parsed["knowledge_id"], str):
            #     return False
            return True
        except (json.JSONDecodeError, TypeError):
            return False

    @classmethod
    def _parse_match_json(cls, json_str: str) -> Dict:
        try:
            return cls._safe_json_loads(json_str)
        except json.JSONDecodeError:
            logger.error(f"知识点匹配结果JSON解析失败: {json_str}")
            return {"type": "new", "knowledge_name": ""}


    @classmethod
    def _call_llm_with_chapter_identify(
            cls,
            app_scene: str,
            messages: List[HumanMessage],
            validator: Callable[[str], bool],
            fallback_value: Any,
            agent_task: Optional[ZZAgentTask] = None,
            agent_tracing_log: Optional[AgentTracingLog] = None,
            dto: WrongQuestionArchivingDto = None
    ) -> Any:

        max_retries = cls.RETRY_CONFIG["max_retries"]
        retry_delay = cls.RETRY_CONFIG["retry_delay"]

        for attempt in range(max_retries):
            try:
                result = cls._call_llm(app_scene, messages,dto,agent_task, agent_tracing_log)

                # 验证结果
                if validator(result):
                    return result

                # 验证失败日志
                logger.warning(
                    f"场景[{app_scene}] LLM结果验证失败（第{attempt + 1}次），结果：{result}"
                )

                # 重试前添加提示（仅章节场景需要）
                if app_scene == "chapter_identify" and attempt < max_retries - 1:
                    messages.append(SystemMessage(content=(
                        "你之前返回的结果不符合要求，请严格按照指令仅返回指定的章节名称，"
                        "不要添加任何额外文字或符号。"
                    )))

            except ModelFailoverError:
                raise
            except Exception as e:
                logger.error(f"场景[{app_scene}] LLM调用失败（第{attempt + 1}次）：{str(e)}")
                if attempt == max_retries - 1:
                    raise  # 最后一次失败抛异常

            # 非最后一次重试则等待
            if attempt < max_retries - 1:
                time.sleep(retry_delay)

        # 所有重试失败，返回兜底值
        logger.error(f"场景[{app_scene}] 多次重试后仍失败，使用兜底值")
        return fallback_value

    @classmethod
    def _call_llm_with_kg_match(
            cls,
            app_scene: str,
            messages: List[HumanMessage],
            fallback_value: Any,
            agent_task: Optional[ZZAgentTask] = None,
            agent_tracing_log: Optional[AgentTracingLog] = None,
            dto: WrongQuestionArchivingDto = None
    ) -> Any:

        max_retries = cls.RETRY_CONFIG["max_retries"]
        retry_delay = cls.RETRY_CONFIG["retry_delay"]
        last_exception = None

        for attempt in range(max_retries):
            try:

                llm_result = cls._call_llm(app_scene, messages,dto,agent_task,agent_tracing_log)
                logger.debug(f"场景[{app_scene}] 第{attempt + 1}次LLM返回结果：{llm_result}")

                if cls._validate_knowledge_json(llm_result):
                    logger.info(f"场景[{app_scene}] 第{attempt + 1}次调用验证通过")
                    return llm_result

                # 3. 验证失败：记录日志 + 补充提示语重试
                logger.warning(
                    f"场景[{app_scene}] 第{attempt + 1}次返回结果验证失败，不符合规则：\n"
                    f"- 必须包含字段：type、knowledge_name、knowledge_id\n"
                    f"- type仅允许：match/new\n"
                    f"- knowledge_id必须是字符串类型\n"
                    f"当前结果：{llm_result}"
                )

                # 4. 非最后一次重试时，补充提示并等待
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)

            except ModelFailoverError:
                raise
            except Exception as e:
                last_exception = e
                logger.error(f"场景[{app_scene}] 第{attempt + 1}次调用异常：{str(e)}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)
        # 所有重试失败：记录最终异常 + 返回兜底值
        logger.error(
            f"场景[{app_scene}] 达到最大重试次数({max_retries}次)，调用失败：{str(last_exception) if last_exception else '验证始终不通过'}\n"
            f"使用兜底值：{fallback_value}"
        )
        return fallback_value


    @classmethod
    def _call_llm(cls, app_scene: str, messages: List[HumanMessage],dto: WrongQuestionArchivingDto,
                  agent_task: Optional[ZZAgentTask] = None,
                  agent_tracing_log: Optional[AgentTracingLog] = None) -> str:
        app_no = cls.APP_CONFIG.get(app_scene)
        if not app_no:
            raise ValueError(f"无效的业务场景：{app_scene}")

        prompt_template = PromptTemplate.objects.filter(app_no=app_no,is_deleted=False).first()
        if not prompt_template:
            raise ValueError(f"场景[{app_scene}] 未找到对应的PromptTemplate（app_no={app_no}）")

        # 初始化LLM服务并调用
        internal_model_config = EnergyService.get_internal_model_config()
        llm_service = LangChainLLMInvoke(
            model_provider=internal_model_config.model_provider,
            model_id=internal_model_config.model_id,
            model_params=internal_model_config.model_params,
            stream=False
        )
        result = llm_service.run_with_failover(
            messages,
            scene=f'{getattr(dto, "platform", "pc")}:wrong_question_archiving_{app_scene}',
            request_id=getattr(agent_task, 'id', ''),
        )
        if hasattr(result, "message"):
            response = result.message.content.strip()
        else:
            response = str(result).strip()

        if agent_tracing_log:
            agent_tracing_log.add_tracing_by_llm_result(
                'wrong_question_archiving',
                f"错题归档记录/知识点：{dto.knowledge_name}",
                result,
                incr_tokens=True
            )
            usage = result.usage or {}

            ZZAgentTask.objects.filter(id=agent_task.id).update(
                message_tokens=F("message_tokens") + (usage.prompt_tokens or 0),
                answer_tokens=F("answer_tokens") + (usage.completion_tokens or 0),
                total_tokens=F("total_tokens") + (usage.total_tokens or 0),
            )
            EnergyService.charge_internal_result(
                agent_task=agent_task,
                llm_result=result,
                scene='normal',
                source='wrong_question_archiving',
                detail_scene=app_scene,
                platform=getattr(dto, 'platform', '') or ClientPlatform.PC,
            )


        return response

    @classmethod
    def _link_detail_to_archived(cls, dto, question_id) -> None:
        """归档成功后，把提取明细与归档错题关联。"""
        if dto.detail_id and question_id:
            ZZAgentWQDetail.objects.filter(
                id=dto.detail_id, is_deleted=False,
            ).update(archived_wrong_question_id=question_id)

    @classmethod
    def _archive_wrong_question(cls, dto, knowledge,agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog):

        structured_question = cls._structurize_question(dto,agent_task,agent_tracing_log)
        logger.info(f"题目结构化完成：{json.dumps(structured_question, ensure_ascii=False)}")

        user = resolve_archiving_user(dto)

        existing_wrong_questions = ZZWrongQuestion.objects.filter(
            user=user,
            knowledge=knowledge,
            is_deleted=False
        )

        if not existing_wrong_questions:
            question_id =cls._create_wrong_question_record(dto, user, knowledge, structured_question)
            logger.info(f"知识点[{knowledge.name}]下无已有错题，新题目直接入库")
            cls._link_detail_to_archived(dto, question_id)
            return question_id

        is_duplicate = False
        new_question_content = dto.question_content

        for existing_question in existing_wrong_questions:
            existing_question_content = json.dumps(
                existing_question.question_content, ensure_ascii=False
            )
            clean_new_question_content =cls.extract_question_core(new_question_content)
            similarity_score = cls.calculate_text_similarity(
                clean_new_question_content,
                existing_question_content
            )
            logger.info(
                f"新题目与知识点[{knowledge.name}]下已有错题相似度：{similarity_score}, 阈值：{cls.SIMILARITY_CONFIG['threshold']}"
            )

            if similarity_score >= cls.SIMILARITY_CONFIG["threshold"]:
                is_duplicate = True
                logger.info(f"新题目与已有错题重复（相似度{similarity_score}），跳过入库")
                break

        if not is_duplicate:
            question_id = cls._create_wrong_question_record(dto, user, knowledge, structured_question)
            logger.info(f"新题目与已有错题相似度均低于阈值，入库成功，ID：{question_id}")
            cls._link_detail_to_archived(dto, question_id)
            return question_id
        else:
            logger.info(f"题目重复，复用已有错题：{existing_question.id}")
            cls._link_detail_to_archived(dto, existing_question.id)
            return existing_question.id

    @classmethod
    def extract_question_core(cls, text: str) -> str:

        if not text:
            return ""

        text = str(text).strip()

        parts = re.split(r"\n\s*\n", text)
        if len(parts) >= 2:
            return parts[0].strip()
        return text

    @classmethod
    def _structurize_question(cls, dto: WrongQuestionArchivingDto, agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog) -> Optional[Dict]:
        raw_question_content=dto.question_content
        prompt_template = PromptTemplate.objects.filter(
            app_no="zhizhou_pro_question_structurize",
            is_deleted=False
        ).first()
        if not prompt_template:
            raise ValueError(f"未找到对应的PromptTemplate（app_no='zhizhou_pro_question_structurize'）")

        raw_question_str = json.dumps(raw_question_content, ensure_ascii=False) if isinstance(raw_question_content,
                                                                                              dict) else str(
            raw_question_content)

        prompt_content = prompt_template.prompt_content.replace(
            '{raw_question}', raw_question_str
        )
        messages = [HumanMessage(content=prompt_content)]

        max_retries = cls.RETRY_CONFIG["max_retries"]
        retry_delay = cls.RETRY_CONFIG["retry_delay"]
        last_exception = None

        for attempt in range(max_retries):
            try:
                llm_result = cls._call_llm(
                    app_scene="question_structurize",
                    messages=messages,
                    dto=dto,
                    agent_task=agent_task,
                    agent_tracing_log=agent_tracing_log,
                )
                logger.debug(f"题目结构化LLM返回（第{attempt + 1}次）：{llm_result}")

                try:
                    parsed_result = cls._safe_json_loads(llm_result)
                except (json.JSONDecodeError, ValueError) as e:
                    logger.warning(f"第{attempt + 1}次返回非合法JSON：{llm_result}，错误：{str(e)}")
                    if attempt < max_retries - 1:
                        time.sleep(retry_delay)
                    continue

                #调用校验方法
                validate_result, error_msg = cls._validate_structured_question_json(parsed_result)
                if validate_result:
                    parsed_result = cls._parse_structured_fields(parsed_result)
                    return parsed_result

                # 校验失败
                logger.warning(f"第{attempt + 1}次结构化校验失败：{error_msg}，返回内容：{llm_result}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)

            except ModelFailoverError:
                raise
            except Exception as e:
                last_exception = e
                logger.error(f"题目结构化LLM调用失败（第{attempt + 1}次）：{str(e)}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)

        logger.error(f"题目结构化多次重试失败（{max_retries}次），无法完成归档")
        return None

    @classmethod
    def _validate_structured_question_json(cls, parsed_result) -> (bool, str):
        # 1. 校验必填字段
        required_fields = ["type", "difficulty", "question_content", "analysis"]
        missing_fields = [f for f in required_fields if f not in parsed_result]
        if missing_fields:
            return False, f"缺少必填字段：{missing_fields}（必须包含：{required_fields}）"

        # 2. 校验type（替换question_type）
        try:
            q_type = int(parsed_result["type"])
        except (ValueError, TypeError):
            return False, f"type非法：无法转换为整数，当前值：{parsed_result.get('type')}（类型：{type(parsed_result.get('type'))}）"

        if q_type not in [0, 1, 2]:
            return False, f"type非法：必须是0（单选）/1（多选）/2（主观题）的整数，当前值：{q_type}"

        # 3. 校验difficulty（不变）
        try:
            difficulty = int(parsed_result["difficulty"])
        except (ValueError, TypeError):
            return False, f"difficulty非法：无法转换为整数，当前值：{parsed_result.get('difficulty')}（类型：{type(parsed_result.get('difficulty'))}）"

        if not (1 <= difficulty <= 5):
            return False, f"difficulty非法：必须是1-5的整数，当前值：{difficulty}"

        # 4. 校验question_content
        q_content = parsed_result["question_content"]
        if not isinstance(q_content, dict):
            return False, f"question_content非法：必须是JSON对象，当前类型：{type(q_content)}"

        # 4.1 校验title字段
        if "title" not in q_content or not str(q_content["title"]).strip():
            return False, "question_content中title字段不能为空"

        # 4.2 单选/多选题额外校验
        if q_type in [0, 1]:
            # 检查choices字段
            if "choices" not in q_content or not isinstance(q_content["choices"], list):
                return False, "单选/多选题question_content的choices有误"
            choices = [str(c).strip() for c in q_content["choices"] if str(c).strip()]
            if len(choices) < 2:
                return False, "单选/多选题至少需要2个非空选项"
            # 检查choices_answer字段
            if "choices_answer" not in q_content or not isinstance(q_content["choices_answer"], list):
                return False, "单选/多选题question_content必须包含choices_answer列表"
            answers = [str(a).strip() for a in q_content["choices_answer"] if str(a).strip()]
            if q_type == 0 and len(answers) != 1:
                return False, "单选题必须恰好1个非空正确答案，不能为空列表"
            if q_type == 1 and len(answers) < 1:
                return False, "多选题至少需要1个非空正确答案"
            # 检查是否有多余字段（仅允许title/choices/choices_answer）
            extra_fields = [f for f in q_content.keys() if f not in ["title", "choices", "choices_answer"]]
            if extra_fields:
                return False, f"单选/多选题question_content包含多余字段：{extra_fields}（仅允许：title/choices/choices_answer）"
        # 4.3 主观题额外校验
        elif q_type == 2:
            # 主观题禁止包含choices/choices_answer字段
            forbidden_fields = [f for f in ["choices", "choices_answer"] if f in q_content.keys()]
            if forbidden_fields:
                return False, f"主观题question_content禁止包含字段：{forbidden_fields}（仅允许title）"
            # 检查是否有其他多余字段
            extra_fields = [f for f in q_content.keys() if f != "title"]
            if extra_fields:
                return False, f"主观题question_content包含多余字段：{extra_fields}（仅允许title）"

        # 5. 校验analysis
        analysis = parsed_result["analysis"]
        if not isinstance(analysis, str) or not analysis.strip():
            return False, "analysis非法：必须是非空字符串"

        # 所有校验通过
        return True, "校验通过"

    @classmethod
    def _parse_structured_fields(cls, parsed_result: Dict) -> Dict:

        parsed_result["type"] = int(parsed_result["type"])
        parsed_result["difficulty"] = int(parsed_result["difficulty"])
        q_content = parsed_result["question_content"]
        # title去空格
        q_content["title"] = str(q_content["title"]).strip()
        # 单选/多选：choices/choices_answer去空值+去空格（确保长度为4）
        if parsed_result["type"] in [0, 1]:
            # # 确保choices长度为4，空值填充空字符串
            # q_content["choices"] = [str(c).strip() if str(c).strip() else "" for c in q_content["choices"]]
            # while len(q_content["choices"]) < 4:
            #     q_content["choices"].append("")
            # q_content["choices"] = q_content["choices"][:4]  # 截断超过4的部分
            # choices_answer去空值+去空格
            q_content["choices_answer"] = [str(ans).strip() for ans in q_content["choices_answer"] if str(ans).strip()]
        # 主观题：强制删除choices/choices_answer字段（兜底）
        elif parsed_result["type"] == 2:
            q_content.pop("choices", None)
            q_content.pop("choices_answer", None)
        parsed_result["question_content"] = q_content

        # 4. 解析analysis
        parsed_result["analysis"] = str(parsed_result["analysis"]).strip()

        return parsed_result

    @classmethod
    def calculate_text_similarity(cls, text1, text2):

        def clean_text(text):
            # 移除HTML标签、特殊字符、换行符，转小写并去首尾空格
            text = re.sub(r'<[^>]+>', '', str(text))
            text = re.sub(r'[^\u4e00-\u9fa5a-zA-Z0-9\s]', '', text)
            text = re.sub(r'\s+', '', text)
            return text.lower().strip()

        # 文本清洗
        text1_clean = clean_text(text1)
        text2_clean = clean_text(text2)
        # 边界情况处理
        if not text1_clean and not text2_clean:
            return 1.0
        if not text1_clean or not text2_clean:
            return 0.0

        def tokenize(text):
            if re.search(r'[\u4e00-\u9fa5]', text):
                return jieba.lcut(text)
            else:
                return text.split()

        try:
            # TF-IDF向量化 + 余弦相似度计算
            vectorizer = TfidfVectorizer(tokenizer=tokenize)
            tfidf_matrix = vectorizer.fit_transform([text1_clean, text2_clean])
            similarity = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:2])[0][0]
            # 确保结果在0-1之间，保留4位小数
            return round(max(0.0, min(1.0, similarity)), 4)
        except Exception as e:
            logger.error(f"相似度计算异常: {str(e)}", exc_info=True)
            return 0.0

    @classmethod
    def _create_wrong_question_record(cls, dto, user, knowledge, structured_question: Dict):
        try:

            question_type = structured_question["type"]
            difficulty = structured_question["difficulty"]
            question_content = structured_question["question_content"]
            analysis = str(structured_question["analysis"]).strip()

            wrong_question = ZZWrongQuestion.objects.create(
                user=user,
                knowledge=knowledge,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                question_type=question_type,
                difficulty=difficulty,
                question_content=question_content,
                user_answer=str(dto.user_answer).strip() if dto.user_answer else "",
                wrong_reason=str(dto.error_prone_points).strip() if dto.error_prone_points else "",
                analysis=analysis,
                source_type=ZZWrongQuestion.Source.EVIL_CULTIVATION,
                source_task_id=dto.source_task_id,
            )
            logger.info(f"错题入库成功，知识点ID：{knowledge.id}，题目类型：{question_type}，难度：{difficulty}")
            return wrong_question.id
        except Exception as e:
            logger.error(f"创建错题记录失败：{str(e)}", exc_info=True)
            return None
