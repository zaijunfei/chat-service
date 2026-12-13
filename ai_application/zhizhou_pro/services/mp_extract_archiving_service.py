import logging

from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.models import ZZAgentWQ, ZZAgentNote, ZZAgentWQDetail, ZZAgentNoteDetail
from zhizhou_pro.models.energy import ZZEnergyConsumption
from zhizhou_pro.services.energy_service import EnergyService

logger = logging.getLogger(__name__)

MP_SCENE = 'normal'
MP_PLATFORM = ClientPlatform.MP


def auto_archive_mp_extraction(agent_task, archive_mode: str = 'auto') -> None:
    """小程序提取任务成功后自动归档，对齐 DayiEditAbstractResultView 的触发逻辑。

    archive_mode == 'manual' 时不派发任何归档任务，由用户逐条手动归档。
    """
    if archive_mode != 'auto':
        logger.info(
            f"mp提取归档策略为{archive_mode}，跳过自动归档: task_id={agent_task.id}"
        )
        return
    if agent_task.source_type != 'mp_extraction_wrong_question' and agent_task.source_type != 'mp_extraction_note':
        return
    try:
        if agent_task.agent_code == 'wrong_question':
            _archive_wrong_questions(agent_task)
        elif agent_task.agent_code == 'note':
            _archive_notes(agent_task)
    except Exception as e:
        # 归档失败不影响已完成的提取结果
        logger.error(
            f"mp提取自动归档失败: task_id={agent_task.id}, error={str(e)}",
            exc_info=True,
        )


def _ensure_energy_or_skip(agent_task, feature_code) -> bool:
    try:
        EnergyService.ensure_available(
            agent_task.user,
            platform=MP_PLATFORM,
            feature_code=feature_code,
            scene=MP_SCENE,
        )
        return True
    except Exception as e:
        logger.warning(
            f"mp提取自动归档余额不足，跳过: task_id={agent_task.id}, feature={feature_code}, error={str(e)}"
        )
        return False


def _archive_wrong_questions(agent_task) -> None:
    from zhizhou_pro.tasks.archiving_task import wrong_question_archiving_process_task

    wq = ZZAgentWQ.objects.filter(
        is_deleted=False,
        agent_task=agent_task,
    ).first()
    if wq is None:
        logger.warning(f"mp提取自动归档未找到错题记录: task_id={agent_task.id}")
        return

    for detail in ZZAgentWQDetail.objects.filter(
        is_deleted=False,
        wrong_question=wq,
    ).exclude(full_content=''):
        if not _ensure_energy_or_skip(
            agent_task, ZZEnergyConsumption.Feature.WRONG_QUESTION_ARCHIVING
        ):
            continue
        wrong_question_archiving_process_task.delay(
            conversation_id='',
            user_id=agent_task.user_id,
            subject_id=detail.subject_id,
            subject_name=detail.subject_name,
            core_course_code=detail.core_course_code,
            core_course_name=detail.core_course_name,
            knowledge_name=detail.main_knowledge_point,
            question_content=detail.full_content,
            error_prone_points=detail.error_prone_points or '',
            user_answer=detail.user_answer or '',
            qgs_knowledge_id=detail.qgs_knowledge_id,
            source_task_id=agent_task.id,
            detail_id=detail.id,
            platform=MP_PLATFORM,
        )


def _archive_notes(agent_task) -> None:
    from zhizhou_pro.tasks.archiving_task import note_archiving_process_task

    note = ZZAgentNote.objects.filter(
        is_deleted=False,
        agent_task=agent_task,
    ).first()
    if note is None:
        logger.warning(f"mp提取自动归档未找到笔记记录: task_id={agent_task.id}")
        return

    for detail in ZZAgentNoteDetail.objects.filter(
        is_deleted=False,
        note=note,
    ).exclude(content=''):
        if not _ensure_energy_or_skip(
            agent_task, ZZEnergyConsumption.Feature.NOTE_ARCHIVING
        ):
            continue
        try:
            note_archiving_process_task.delay(
                conversation_id='',
                user_id=agent_task.user_id,
                subject_id=detail.subject_id,
                subject_name=detail.subject_name,
                core_course_code=detail.core_course_code,
                core_course_name=detail.core_course_name,
                knowledge_name=detail.knowledge_name,
                content=detail.content,
                task_id=agent_task.id,
                qgs_knowledge_id=detail.qgs_knowledge_id,
                detail_id=detail.id,
                platform=MP_PLATFORM,
            )
        except Exception as exc:
            logger.error(
                f"mp笔记归档任务调度失败: task_id={agent_task.id}, "
                f"detail_id={detail.id}, error={str(exc)}",
                exc_info=True,
            )
