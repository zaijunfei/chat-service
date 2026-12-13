"""新拍照链路的归档与结算；旧归档入口使用原服务。"""
import logging
from typing import List, Optional

from django.db.models import F
from langchain.schema import HumanMessage

from app.api.dto import NoteArchivingDto, WrongQuestionArchivingDto
from app.libs.ding_robot import send_dingtalk_message_by_env2
from app.models import PromptTemplate
from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.models import ZZAgentNoteDetail, ZZAgentWQDetail, ZZAgentTask, ZZNote, ZZNoteKnowledge, ZZWQKnowledge, ZZWrongQuestion
from zhizhou_pro.services.note_archiving_service import NoteArchivingService
from zhizhou_pro.services.wrong_question_archiving_service import WrongQuestionArchivingService
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.services.archiving_task_service import ArchivingTaskService
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService
from zhizhou_pro.services.preset_knowledge_service import _get_chapter_name_by_knowledge
import json

logger = logging.getLogger(__name__)


def resolve_archiving_user(dto):
    return PhotoStudyBillingService.validate_archive(dto, 'note' if isinstance(dto, NoteArchivingDto) else 'wrong_question')

class PhotoStudyNoteArchivingService(NoteArchivingService):
    @classmethod
    def process(cls, dto):
        agent_task = ArchivingTaskService.get_photo_archive_task(dto)
        if agent_task.status != 'not_answered':
            return {
                "chapter": None,
                "knowledge": None,
                "notice": "笔记归档已处理",
            }
        agent_tracing_log = AgentTracingLog(agent_task)
        try:
            if getattr(dto, 'archive_task_id', None):
                resolve_archiving_user(dto)
            PhotoStudyBillingService.start_internal_consumption(agent_task, dto.platform)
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
            ArchivingTaskService.fail(agent_task, e)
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
        }
        # 来源已由提交服务验证，当前关联任务同时支持普通提炼与答疑总结。
        if not getattr(dto, 'archive_task_id', None):
            filters.update(note__agent_task_id=dto.task_id,
                           note__agent_task__user_id=resolve_archiving_user(dto).id)
        # 只回写明细当前关联的归档任务。
        if getattr(dto, 'archive_task_id', None):
            filters['archive_task_id'] = dto.archive_task_id
        ZZAgentNoteDetail.objects.filter(**filters).update(archived_note_id=note_id)

    @classmethod
    def _merge_or_create_note(cls, dto, knowledge, agent_task, agent_tracing_log):
        user = resolve_archiving_user(dto)
        source = ZZAgentTask.objects.filter(
            pk=dto.task_id, user=user, is_deleted=False,
        ).first()
        if source is None:
            raise ValueError('笔记来源任务不存在')
        # 已完成的归档任务不能再次合并，模型调用前快速失败。
        ArchivingTaskService.ensure_pending(agent_task)
        note_source = ZZNote.Source.QA_SUMMARY if source.agent_code == 'qa_summary' else ZZNote.Source.SUBMIT
        for _ in range(3):
            previous = ZZNote.objects.filter(knowledge=knowledge, user=user, is_deleted=False).first()
            old_content = previous.content if previous else None
            # 合并模型在事务外调用；保存时重验原内容，避免并发归档覆盖另一笔结果。
            content = cls._merge_note_content(old_content, dto, agent_task, agent_tracing_log) if previous else dto.content
            with ArchivingTaskService.completion(agent_task, dto, ZZAgentNoteDetail):
                ZZNoteKnowledge.objects.select_for_update().get(pk=knowledge.pk)
                current = ZZNote.objects.select_for_update().filter(
                    knowledge=knowledge, user=user, is_deleted=False,
                ).first()
                if ((current.pk if current else None) != (previous.pk if previous else None)
                        or (current.content if current else None) != old_content):
                    continue
                if current is None:
                    current = ZZNote.objects.create(
                        user=user, knowledge=knowledge, subject_id=dto.subject_id,
                        core_course_code=dto.core_course_code, content=content, note_source=note_source,
                    )
                else:
                    current.content = content
                    current.save(update_fields=['content', 'modified_time'])
                cls._set_mp_detail_archived_note(dto, current.pk)
                ArchivingTaskService.finish(agent_task)
                return current
        raise ValueError('笔记同时被更新，请重试归档')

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
        internal_model_config = PhotoStudyBillingService.get_internal_model_config()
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

        with ArchivingTaskService.locked(agent_task):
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
                PhotoStudyBillingService.charge_internal_result(
                    agent_task=agent_task,
                    llm_result=result,
                    scene='normal',
                    source='note_archiving',
                    detail_scene=app_scene,
                    platform=getattr(dto, 'platform', '') or ClientPlatform.PC,
                )


        return response


class PhotoStudyWrongQuestionArchivingService(WrongQuestionArchivingService):
    @classmethod
    def process(cls, dto):
        agent_task = ArchivingTaskService.get_photo_archive_task(dto)
        if agent_task.status != 'not_answered':
            return {
                "chapter": None,
                "knowledge": None,
                "question_id": None,
                "notice": "错题归档已处理",
            }
        agent_tracing_log = AgentTracingLog(agent_task)
        try:
            if getattr(dto, 'archive_task_id', None):
                resolve_archiving_user(dto)
            PhotoStudyBillingService.start_internal_consumption(agent_task, dto.platform)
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
            ArchivingTaskService.fail(agent_task, e)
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
    def _link_detail_to_archived(cls, dto, question_id) -> None:
        """归档成功后，把提取明细与归档错题关联。"""
        if dto.detail_id and question_id:
            filters = {'id': dto.detail_id, 'is_deleted': False}
            if getattr(dto, 'archive_task_id', None):
                filters['archive_task_id'] = dto.archive_task_id
            ZZAgentWQDetail.objects.filter(**filters).update(
                archived_wrong_question_id=question_id,
            )

    @classmethod
    def _archive_wrong_question(cls, dto, knowledge, agent_task, agent_tracing_log):
        # 已完成的归档任务不能再次结构化，模型调用前快速失败。
        ArchivingTaskService.ensure_pending(agent_task)
        structured = cls._structurize_question(dto, agent_task, agent_tracing_log)
        if structured is None:
            raise ValueError('题目结构化失败')
        user = resolve_archiving_user(dto)
        core = cls.extract_question_core(dto.question_content)
        for _ in range(3):
            questions = list(ZZWrongQuestion.objects.filter(
                user=user, knowledge=knowledge, is_deleted=False,
            ).order_by('pk').values('pk', 'modified_time', 'question_content'))
            question_id = None
            # 相似度计算可能较慢，在锁外进行。
            for existing in questions:
                similarity = cls.calculate_text_similarity(
                    core, json.dumps(existing['question_content'], ensure_ascii=False),
                )
                if similarity >= cls.SIMILARITY_CONFIG['threshold']:
                    question_id = existing['pk']
                    break
            with ArchivingTaskService.completion(agent_task, dto, ZZAgentWQDetail):
                ZZWQKnowledge.objects.select_for_update().get(pk=knowledge.pk)
                current = list(ZZWrongQuestion.objects.filter(
                    user=user, knowledge=knowledge, is_deleted=False,
                ).order_by('pk').values_list('pk', 'modified_time'))
                if current != [(row['pk'], row['modified_time']) for row in questions]:
                    continue
                if question_id is None:
                    question_id = cls._create_wrong_question_record(dto, user, knowledge, structured)
                if not question_id:
                    raise ValueError('错题归档未产生可用记录')
                cls._link_detail_to_archived(dto, question_id)
                ArchivingTaskService.finish(agent_task)
                return question_id
        raise ValueError('错题同时被更新，请重试归档')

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
        internal_model_config = PhotoStudyBillingService.get_internal_model_config()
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

        with ArchivingTaskService.locked(agent_task):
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
                PhotoStudyBillingService.charge_internal_result(
                    agent_task=agent_task,
                    llm_result=result,
                    scene='normal',
                    source='wrong_question_archiving',
                    detail_scene=app_scene,
                    platform=getattr(dto, 'platform', '') or ClientPlatform.PC,
                )


        return response


