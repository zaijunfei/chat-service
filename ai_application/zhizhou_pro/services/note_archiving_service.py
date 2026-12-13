import logging
import json
import re
import time
from typing import List, Dict, Callable, Optional, Any
from langchain.schema import SystemMessage, HumanMessage

from django.db.models import F
from app.api.dto import NoteArchivingDto

from app.libs.ding_robot import send_dingtalk_message_by_env2
from app.models import PromptTemplate
from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.models import (
    ZZNoteChapter,
    ZZNoteKnowledge,
    ZZNote,
    ZZAgentTask,
    ZZNoteKnowledgeRelation,
    ZZAgent,
    ZZPresetCourse,
    ZZPresetChapter,
    ZZAgentNoteDetail,
)
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.intent_config import (
    get_llm_matchable_preset_chapters,
    resolve_preset_chapter_name_for_llm,
)
from zhizhou_pro.services.preset_knowledge_service import (
    _get_chapter_name_by_knowledge,
)
from zhizhou_pro.services.knowledge_level_service import (
    ensure_knowledge_levels,
    supports_knowledge_levels,
    level_create_kwargs,
)
from django.utils import timezone
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.wrong_question_archiving_service import resolve_archiving_user

logger = logging.getLogger(__name__)


class NoteArchivingService:

    APP_CONFIG = {
        "chapter_identify": "zhizhou_pro_kg_identify",
        "knowledge_match": "zhizhou_pro_kg_match",
        "content_merge": "zhizhou_pro_note_merge",
        "knowledge_relation_parent": "zhizhou_pro_kg_relation_parent",
        "knowledge_relation_child": "zhizhou_pro_kg_relation_child",
        "chapter_generation": "zhizhou_pro_chapter_generate"
    }

    RETRY_CONFIG = {
        "max_retries": 3,
        "retry_delay": 2
    }

    @classmethod
    def create_archiving_agent_task(cls, dto) -> tuple[ZZAgentTask, AgentTracingLog]:
        agent: ZZAgent = ZZAgent.objects.filter(code="note_archiving",is_deleted=False).first()
        if not agent:
            raise ValueError('note_archiving agent not exist')
        user = resolve_archiving_user(dto)
        source_id = (
            dto.conversation_id
            or (str(dto.task_id) if dto.task_id else '')
            or f'mp_{user.id}'
        )

        agent_task = ZZAgentTask.objects.create(
            agent=agent,
            user_id=user.id,
            agent_code="note_archiving",
            source_type="note_archiving",
            source_id=source_id,
            query=f"笔记归档记录/知识点：{dto.knowledge_name}",
            status=ZZAgentTask.Status.not_answered
        )
        agent_tracing_log = AgentTracingLog(agent_task)
        return agent_task, agent_tracing_log

    @classmethod
    def process(cls, dto):
        agent_task, agent_tracing_log = cls.create_archiving_agent_task(dto)
        try:
            # 1. 识别/创建章节（有 qgs_id 时按 id 定章，否则按名反查）
            preset_chapter_name = _get_chapter_name_by_knowledge(
                dto.knowledge_name,
                dto.core_course_name,
                qgs_knowledge_id=getattr(dto, 'qgs_knowledge_id', None),
            )
            chapter = cls._identify_or_create_chapter(
                dto, agent_task, agent_tracing_log,
                preset_chapter_name=preset_chapter_name
            )
            # 2. 匹配/创建知识点
            knowledge = cls._match_or_create_knowledge(dto, chapter, agent_task, agent_tracing_log)
            # 3. 合并/创建笔记
            note = cls._merge_or_create_note(dto, knowledge, agent_task, agent_tracing_log)

            now = timezone.now()
            ZZAgentTask.objects.filter(id=agent_task.id).update(
                status="normal",
                finished_time=now,
                response_latency=(now - agent_task.add_time).total_seconds()
            )
            cls._set_mp_detail_archived_note(dto, note.id)
            EnergyService.complete_internal_consumption(agent_task)

            return {
                "chapter": {
                    "id": chapter.id,
                    "name": chapter.name
                },
                "knowledge": {
                    "id": knowledge.id,
                    "name": knowledge.name
                },
                "notice": "笔记归档成功！",
            }
        except Exception as e:
            logger.error(f"笔记归档失败: {str(e)}", exc_info=True)
            EnergyService.fail_internal_consumption(agent_task)
            ZZAgentTask.objects.filter(id=agent_task.id).update(
                status="error",
                error_msg=str(e),
                finished_time=timezone.now(),
            )
            send_dingtalk_message_by_env2(
                f'❌【知舟CoLearn】笔记归档失败\n'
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
                "notice": f"笔记归档失败：{str(e)}",
            }

    @classmethod
    def _set_mp_detail_archived_note(cls, dto, note_id):
        if not getattr(dto, 'detail_id', None):
            return
        filters = {
            'id': dto.detail_id,
            'is_deleted': False,
            'note__agent_task_id': dto.task_id,
            'note__agent_task__user_id': resolve_archiving_user(dto).id,
        }
        ZZAgentNoteDetail.objects.filter(**filters).update(archived_note_id=note_id)

    @classmethod
    def _identify_or_create_chapter(cls, dto, agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog,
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

        existing_chapters = ZZNoteChapter.objects.filter(
            is_deleted=False,
            user=user,
            preset_course=preset_course
        )
        chapter = existing_chapters.filter(name=chapter_name).first()
        if not chapter:
            chapter = ZZNoteChapter.objects.create(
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
        """新增学科时，LLM 生成章节列表并存入预置表（事务保证原子性）"""
        # 先尝试用 get_or_create 防止并发重复创建学科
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

        # 批量存入预置章节表
        ZZPresetChapter.objects.bulk_create([
            ZZPresetChapter(course=preset_course, name=name, sort=idx)
            for idx, name in enumerate(chapter_names)
        ])

        return preset_course, chapter_names

    @classmethod
    def _build_chapter_prompt(cls, dto, candidate_chapters: List[str]) -> List[HumanMessage]:

        chapter_text = "\n".join(candidate_chapters) if candidate_chapters else "暂无章节"
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_kg_identify', is_deleted=False).first()
        if not prompt_template:
            raise ValueError(f"未找到对应的PromptTemplate（app_no='zhizhou_pro_kg_identify'）")

        prompt = (prompt_template.prompt_content
                  .replace('{core_course_name}', dto.core_course_name)
                  .replace('{chapter_text}', chapter_text)
                  .replace('{knowledge_name}', dto.knowledge_name))
        return [HumanMessage(content=prompt)]

    @classmethod
    def _resolve_qgs_knowledge_id(cls, dto) -> int | None:
        # 有 id 直接用；无 id 的旧数据才按名兜底
        if getattr(dto, 'qgs_knowledge_id', None):
            return dto.qgs_knowledge_id
        from zhizhou_pro.services.preset_knowledge_service import resolve_qgs_knowledge_id
        return resolve_qgs_knowledge_id(dto.knowledge_name, dto.core_course_name)

    @classmethod
    def _match_or_create_knowledge(cls, dto, chapter, agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog):
        # 获取章节下已有知识点
        user = resolve_archiving_user(dto)

        # 仅已确定的 qgs_id 走短路；无则 LLM match
        determined_qgs_id = getattr(dto, 'qgs_knowledge_id', None) or None
        qgs_knowledge_id = cls._resolve_qgs_knowledge_id(dto)
        level_opts = dict(
            knowledge_name=dto.knowledge_name,
            core_course_name=getattr(dto, 'core_course_name', None) or '',
            agent_task=agent_task,
            agent_tracing_log=agent_tracing_log,
        )
        knowledges = ZZNoteKnowledge.objects.filter(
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

            knowledge = ZZNoteKnowledge.objects.create(
                user=user,
                chapter=chapter,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                name=dto.knowledge_name,
                qgs_knowledge_id=determined_qgs_id,
                has_father_node=False,
                **level_create_kwargs(
                    determined_qgs_id, dto.core_course_code, **level_opts
                ),
            )
            return cls._bind_new_note_knowledge_relations(
                knowledge, user, chapter, dto, agent_task, agent_tracing_log
            )

        # 无确定 qgs_id：沿用 LLM match
        if not knowledges.exists():
            return ZZNoteKnowledge.objects.create(
                user=user,
                chapter=chapter,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                name=dto.knowledge_name,
                qgs_knowledge_id=qgs_knowledge_id,
                has_father_node=False,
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

        parsed_result = cls._parse_match_json(llm_result)
        knowledge = None
        if parsed_result["type"] == "match":
            if parsed_result.get("knowledge_id"):
                knowledge = knowledges.filter(id=int(parsed_result["knowledge_id"])).first()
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

        knowledge = ZZNoteKnowledge.objects.create(
            user=user,
            chapter=chapter,
            subject_id=dto.subject_id,
            core_course_code=dto.core_course_code,
            name=dto.knowledge_name,
            qgs_knowledge_id=qgs_knowledge_id,
            has_father_node=False,
            **level_create_kwargs(
                qgs_knowledge_id, dto.core_course_code, **level_opts
            ),
        )
        return cls._bind_new_note_knowledge_relations(
            knowledge, user, chapter, dto, agent_task, agent_tracing_log
        )

    @classmethod
    def _bind_new_note_knowledge_relations(
        cls, knowledge, user, chapter, dto, agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog
    ):
        """新建笔记知识点后匹配父子关系。已挂一/二级层级的课（408/数学）不再做父子匹配。"""
        if supports_knowledge_levels(getattr(dto, 'core_course_code', None)):
            logger.info(
                '跳过笔记父子关系匹配(已走层级挂载): knowledge=%s code=%s',
                knowledge.name, dto.core_course_code,
            )
            return knowledge

        existing_knowledges = ZZNoteKnowledge.objects.filter(
            user=user,
            chapter=chapter,
            is_deleted=False
        ).exclude(id=knowledge.id)

        if not existing_knowledges.exists():
            logger.info(f"冷启动：章节[{chapter.name}]无已有知识点，[{knowledge.name}]为顶层节点")
            return knowledge

        parent_for_new = cls._llm_match_parent_for_new_knowledge(
            knowledge, existing_knowledges, agent_task, agent_tracing_log, dto
        )
        if parent_for_new:
            cls._save_knowledge_relation(user, chapter, parent_for_new, knowledge)
            knowledge.has_father_node = True
            knowledge.save(update_fields=["has_father_node"])
            logger.info(f"新知识点[{knowledge.name}]匹配到父节点[{parent_for_new.name}]")
            return knowledge

        existing_top_knowledges = cls._get_existing_top_knowledges(existing_knowledges)
        if not existing_top_knowledges.exists():
            logger.info(f"新知识点[{knowledge.name}]无父，且无已有顶层节点，自身为顶层")
            return knowledge

        child_for_new = cls._llm_match_childs_for_new_knowledge(
            knowledge, existing_top_knowledges, agent_task, agent_tracing_log, dto
        )
        if child_for_new:
            cls._save_knowledge_relation(user, chapter, knowledge, child_for_new)
            child_for_new.has_father_node = True
            child_for_new.save(update_fields=["has_father_node"])
            logger.info(f"新知识点[{knowledge.name}]匹配到子节点[{child_for_new.name}]（原有顶层节点）")
        return knowledge

    @classmethod
    def _llm_match_parent_for_new_knowledge(cls, new_knowledge, existing_knowledges,agent_task: Optional[ZZAgentTask] = None,
            agent_tracing_log: Optional[AgentTracingLog] = None ,dto: NoteArchivingDto = None):
        messages = cls._build_parent_prompt(new_knowledge, existing_knowledges)
        llm_result = cls._call_llm_for_relation(messages, "knowledge_relation_parent",existing_knowledges,agent_task,agent_tracing_log,dto)

        try:
            # 解析LLM返回的JSON
            result_json = json.loads(llm_result.strip())
            # 验证必要字段
            if not all(k in result_json for k in ["has_father", "knowledge_id"]):
                raise ValueError("返回JSON缺少必要字段：has_father/knowledge_id")

            # 无父节点直接返回None
            if not result_json["has_father"] or not result_json["knowledge_id"]:
                return None

            # 匹配父节点
            parent_id = result_json["knowledge_id"].strip()

            parent = existing_knowledges.filter(id=int(parent_id)).first()

            return parent
        except (json.JSONDecodeError, ValueError) as e:
            logger.error(f"父节点匹配JSON解析/验证失败：{str(e)}，返回结果：{llm_result}")
            return None

    @classmethod
    def _get_existing_top_knowledges(cls,existing_knowledges):
        existing_top_knowledges = existing_knowledges.filter(has_father_node=False)
        return existing_top_knowledges

    @classmethod
    def _llm_match_childs_for_new_knowledge(cls, new_knowledge, existing_top_knowledges,agent_task,agent_tracing_log,dto):
        messages = cls._build_child_prompt(new_knowledge, existing_top_knowledges)
        llm_result = cls._call_llm_for_relation(messages, "knowledge_relation_child",existing_top_knowledges,agent_task,agent_tracing_log,dto)

        try:
            # 解析LLM返回的JSON
            result_json = json.loads(llm_result.strip())
            # 验证必要字段
            if not all(k in result_json for k in ["has_child", "knowledge_id"]):
                raise ValueError("返回JSON缺少必要字段：has_child/knowledge_id")

            if not result_json["has_child"] or not result_json["knowledge_id"]:
                return None

            # 匹配子节点
            child_id = result_json["knowledge_id"].strip()
            child = existing_top_knowledges.filter(id=int(child_id)).first()
            return child
        except (json.JSONDecodeError, ValueError) as e:
            logger.error(f"子节点匹配JSON解析/验证失败：{str(e)}，返回结果：{llm_result}")
            return None

    @classmethod
    def _build_parent_prompt(cls, new_knowledge, existing_knowledges):
        existing_list = "\n".join([f"{k.id}: {k.name}" for k in existing_knowledges])
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_kg_relation_parent',is_deleted=False).first()
        if not prompt_template:
            raise ValueError("未配置「为新知识点找父」的Prompt模板（app_no=zhizhou_pro_kg_relation_parent）")

        prompt = (prompt_template.prompt_content
                  .replace('{new_knowledge_name}', new_knowledge.name)
                  .replace('{existing_knowledges}', existing_list))
        return [HumanMessage(content=prompt)]

    @classmethod
    def _build_child_prompt(cls, new_knowledge, existing_top_knowledges):
        existing_list = "\n".join([f"{k.id}: {k.name}" for k in existing_top_knowledges])
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_kg_relation_child',is_deleted=False).first()
        if not prompt_template:
            raise ValueError("未配置「判断新知识点为父」的Prompt模板（app_no=zhizhou_pro_kg_relation_child）")

        prompt = (prompt_template.prompt_content
                  .replace('{new_knowledge_name}', new_knowledge.name)
                  .replace('{existing_knowledges}', existing_list))
        return [HumanMessage(content=prompt)]

    @classmethod
    def _save_knowledge_relation(cls, user, chapter, parent_knowledge, child_knowledge):
        # 防循环：父节点不能是子节点自身
        if parent_knowledge.id == child_knowledge.id:
            logger.error(f"父节点[{parent_knowledge.name}]与子节点[{child_knowledge.name}]为同一知识点，禁止存储")
            return

        # 创建新关系
        ZZNoteKnowledgeRelation.objects.create(
            user=user,
            chapter=chapter,
            parent_knowledge=parent_knowledge,
            child_knowledge=child_knowledge
        )

    @staticmethod
    def _normalize_relation_json(text: str) -> str:
        """规范化关系匹配模型返回的 JSON 文本。"""
        candidate = str(text or "").strip()
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate, flags=re.IGNORECASE)
        candidate = re.sub(r"\s*```$", "", candidate)

        # 部分模型会把 JSON 示例中的花括号转义后原样输出为 {{...}}。
        start = candidate.find("{")
        end = candidate.rfind("}") + 1
        if start >= 0 and end > start:
            candidate = candidate[start:end].strip()
        if candidate.startswith("{{") and candidate.endswith("}}"):
            candidate = candidate[1:-1].strip()
        return candidate

    @classmethod
    def _call_llm_for_relation(cls, messages, app_scene, existing_knowledges,agent_task: Optional[ZZAgentTask] = None,
            agent_tracing_log: Optional[AgentTracingLog] = None ,dto:NoteArchivingDto = None):
        max_retries = cls.RETRY_CONFIG["max_retries"]
        retry_delay = cls.RETRY_CONFIG["retry_delay"]

        valid_ids = [k.id for k in existing_knowledges]
        last_exception = None

        for attempt in range(max_retries):
            try:
                result = cls._call_llm(app_scene, messages,dto,agent_task,agent_tracing_log)
                stripped_result = cls._normalize_relation_json(result)

                # 第一步：验证JSON格式和必要字段
                result_json = json.loads(stripped_result)
                required_fields = ["has_father", "knowledge_id"] if app_scene == "knowledge_relation_parent" else [
                    "has_child", "knowledge_id"]
                if not all(k in result_json for k in required_fields):
                    raise ValueError(f"缺少必要字段：{required_fields}")

                # 第二步：验证布尔字段（兼容原生bool/字符串"true"/"false"）
                flag_field = "has_father" if app_scene == "knowledge_relation_parent" else "has_child"
                flag_value = result_json[flag_field]

                # 统一转换为布尔值并验证合法性
                if isinstance(flag_value, str):
                    flag_value_lower = flag_value.strip().lower()
                    if flag_value_lower not in ["true", "false"]:
                        raise ValueError(
                            f"{flag_field}仅允许布尔值true/false或字符串'true'/'false'，当前值：{flag_value}")
                    # 转换为原生bool，方便后续逻辑使用
                    result_json[flag_field] = flag_value_lower == "true"
                elif not isinstance(flag_value, bool):
                    raise ValueError(
                        f"{flag_field}仅允许布尔值true/false或字符串'true'/'false'，当前类型：{type(flag_value)}")

                knowledge_id_raw = result_json["knowledge_id"]

                # 仅当匹配到（flag为true）且ID非空时，才验证ID有效性
                if result_json[flag_field]:
                    # 空值校验：匹配到但ID为空 → 验证失败
                    if not knowledge_id_raw:
                        raise ValueError(f"{flag_field}为true时，knowledge_id不能为空")

                    # 强制转换为整数（无论原始类型是str/int）
                    try:
                        # 若原始是字符串，先strip再转int；若原始是int，直接用
                        if isinstance(knowledge_id_raw, str):
                            knowledge_id_str = knowledge_id_raw.strip()
                            if not knowledge_id_str:
                                raise ValueError("knowledge_id字符串为空")
                            knowledge_id_int = int(knowledge_id_str)
                        elif isinstance(knowledge_id_raw, int):
                            knowledge_id_int = knowledge_id_raw
                        else:
                            raise ValueError(f"knowledge_id仅支持字符串/整数类型，当前类型：{type(knowledge_id_raw)}")
                    except ValueError as e:
                        raise ValueError(f"knowledge_id无法转换为整数：{knowledge_id_raw}，错误：{str(e)}")

                    # 验证整数ID是否在有效列表中（核心比对）
                    if knowledge_id_int not in valid_ids:
                        raise ValueError(f"knowledge_id={knowledge_id_int} 不在有效列表中（有效ID：{valid_ids}）")

                    # 额外兜底：验证ID在数据库中存在（防止有效列表数据不一致）
                    if not existing_knowledges.filter(id=knowledge_id_int).exists():
                        raise ValueError(f"knowledge_id={knowledge_id_int} 对应的知识点不存在于数据库")

                    # 子节点场景强制仅允许单个ID（补充校验）
                    if app_scene == "knowledge_relation_child":
                        if isinstance(knowledge_id_raw, str) and "," in knowledge_id_raw:
                            raise ValueError(f"子节点场景仅允许单个knowledge_id，当前值：{knowledge_id_raw}")
                else:
                    # 未匹配到（flag为false）时，knowledge_id必须为空（字符串/None/0都算异常）
                    if knowledge_id_raw not in ["", None]:
                        # 兼容LLM返回的空字符串/None，其他值（如0/"0"）都算异常
                        raise ValueError(f"{flag_field}为false时，knowledge_id必须为空，当前值：{knowledge_id_raw}")

                # 所有验证通过，返回原始JSON字符串
                return stripped_result

            except (json.JSONDecodeError, ValueError) as e:
                last_exception = e
                # 验证失败：记录详细日志+定制化重试提示
                logger.warning(
                    f"关系匹配失败（第{attempt + 1}次）\n"
                    f"场景：{app_scene}\n"
                    f"LLM返回：{stripped_result if 'stripped_result' in locals() else result}\n"
                    f"错误原因：{str(e)}\n"
                    f"有效整数ID列表：{valid_ids}"
                )
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)
            except ModelFailoverError:
                raise
            except Exception as e:
                last_exception = e
                logger.error(f"关系匹配LLM调用异常（第{attempt + 1}次）：{str(e)}", exc_info=True)
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)

        # 兜底返回（符合JSON格式，flag为false+空ID）
        fallback_flag = "has_father" if app_scene == "knowledge_relation_parent" else "has_child"
        fallback_json = json.dumps({fallback_flag: False, "knowledge_id": ""})
        logger.error(f"关系匹配重试{max_retries}次耗尽，兜底返回：{fallback_json}，异常：{str(last_exception)}")
        return fallback_json

    @classmethod
    def _build_knowledge_prompt(cls, new_knowledge: str, existing_knowledges: List[ZZNoteKnowledge]) -> List[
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
            parsed = json.loads(llm_result)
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
            return json.loads(json_str)
        except json.JSONDecodeError:
            logger.error(f"知识点匹配结果JSON解析失败: {json_str}")
            return {"type": "new", "knowledge_name": ""}

    @classmethod
    def _merge_or_create_note(cls, dto, knowledge,agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog):
        user = resolve_archiving_user(dto)

        note = ZZNote.objects.filter(
            knowledge=knowledge,
            user=user,
            is_deleted =False
        ).first()
        source_agent_task = ZZAgentTask.objects.filter(
            is_deleted=False,
            id=dto.task_id,
        ).first()
        if source_agent_task is None:
            raise ValueError('笔记来源任务不存在')
        intention = source_agent_task.agent_code
        note_source = ZZNote.Source.QA_SUMMARY if intention == 'qa_summary' else ZZNote.Source.SUBMIT

        # 新建笔记
        if not note:
            return ZZNote.objects.create(
                user=user,
                knowledge=knowledge,
                subject_id=dto.subject_id,
                core_course_code=dto.core_course_code,
                content=dto.content,
                note_source = note_source
            )
            return

        # 合并笔记内容
        merged_content = cls._merge_note_content(note.content, dto,agent_task, agent_tracing_log)
        note.content = merged_content
        note.save(update_fields=["content", "modified_time"])
        return note

    @classmethod
    def _merge_note_content(cls, old_content: str, dto: NoteArchivingDto,agent_task: ZZAgentTask, agent_tracing_log: AgentTracingLog,) -> str:
        new_content =dto.content
        messages = cls._build_merge_prompt(old_content, new_content)

        return cls._call_llm_with_note_merge(
            app_scene="content_merge",
            messages=messages,
            validator=lambda res: bool(res.strip()),
            fallback_value=f"{old_content}\n\n{new_content}",
            agent_task=agent_task,
            agent_tracing_log=agent_tracing_log,
            dto=dto
        )

    @classmethod
    def _build_merge_prompt(cls, old_content: str, new_content: str) -> List[HumanMessage]:
        prompt_template = PromptTemplate.objects.filter(app_no='zhizhou_pro_note_merge',is_deleted=False).first()
        if not prompt_template:
            raise ValueError(f"未找到对应的PromptTemplate（app_no='zhizhou_pro_note_merge'）")

        prompt = (prompt_template.prompt_content
                  .replace('{old_content}', old_content)
                  .replace('{new_content}', new_content))

        return [HumanMessage(content=prompt)]


    @classmethod
    def _call_llm_with_chapter_identify(
            cls,
            app_scene: str,
            messages: List[HumanMessage],
            validator: Callable[[str], bool],
            fallback_value: Any,
            agent_task: Optional[ZZAgentTask] = None,
            agent_tracing_log: Optional[AgentTracingLog] = None ,
            dto: NoteArchivingDto = None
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
            dto: NoteArchivingDto = None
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
    def _call_llm_with_note_merge(
            cls,
            app_scene: str,
            messages: List[HumanMessage],
            validator: Callable[[str], bool],
            fallback_value: Any,
            agent_task: Optional[ZZAgentTask] = None,
            agent_tracing_log: Optional[AgentTracingLog] = None,
            dto: NoteArchivingDto = None
    ) -> Any:
        max_retries = cls.RETRY_CONFIG["max_retries"]
        retry_delay = cls.RETRY_CONFIG["retry_delay"]
        last_exception = None

        for attempt in range(max_retries):
            try:
                llm_result = cls._call_llm(app_scene, messages,dto,agent_task,agent_tracing_log)
                logger.debug(f"笔记合并场景 - 第{attempt + 1}次LLM返回结果：{llm_result}")

                # 2. 执行验证逻辑（此处验证规则：内容非空）
                if validator(llm_result):
                    logger.info(f"笔记合并场景 - 第{attempt + 1}次调用验证通过（内容非空）")
                    return llm_result

                logger.warning(
                    f"笔记合并场景 - 第{attempt + 1}次返回结果验证失败：内容为空\n"
                    f"当前返回结果：{llm_result}"
                )

                if attempt < max_retries - 1:
                    time.sleep(retry_delay)

            except ModelFailoverError:
                raise
            except Exception as e:
                # 捕获LLM调用异常（如模型调用失败、网络异常等）
                last_exception = e
                logger.error(f"笔记合并场景 - 第{attempt + 1}次调用异常：{str(e)}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)

        # 所有重试失败：记录最终异常 + 返回兜底值
        logger.error(
            f"笔记合并场景 - 达到最大重试次数({max_retries}次)，调用失败：{str(last_exception) if last_exception else '内容始终为空'}\n"
            f"使用兜底值：新旧笔记直接拼接"
        )
        return fallback_value

    @classmethod
    def _call_llm(cls, app_scene: str, messages: List[HumanMessage],dto: NoteArchivingDto,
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
            scene=f'{getattr(dto, "platform", "pc")}:note_archiving_{app_scene}',
            request_id=getattr(agent_task, 'id', ''),
        )
        if hasattr(result, "message"):
            response = result.message.content.strip()
        else:
            response = str(result).strip()

        if agent_tracing_log:
            agent_tracing_log.add_tracing_by_llm_result(
                'note_archiving',
                f"笔记归档记录/知识点：{dto.knowledge_name}",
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
                source='note_archiving',
                detail_scene=app_scene,
                platform=getattr(dto, 'platform', '') or ClientPlatform.PC,
            )


        return response
