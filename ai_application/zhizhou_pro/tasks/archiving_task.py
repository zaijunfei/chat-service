from celery import shared_task

from app.api.dto import NoteArchivingDto, WrongQuestionArchivingDto

from zhizhou_pro.services.note_archiving_service import NoteArchivingService
from zhizhou_pro.services.wrong_question_archiving_service import WrongQuestionArchivingService

LOCAL_ARCHIVING_QUEUE = 'colearn_task'


@shared_task(queue=LOCAL_ARCHIVING_QUEUE)
def note_archiving_process_task(
    conversation_id: str,
    subject_id: str,
    subject_name: str,
    core_course_code: str,
    core_course_name: str,
    knowledge_name: str,
    content: str,
    task_id: int,
    qgs_knowledge_id: int = None,
    user_id: int = None,
    platform: str = 'pc',
    detail_id: int = None,
    archive_task_id: int = None,
    archive_channel: str = 'photo',
):
    dto = NoteArchivingDto(
        conversation_id=conversation_id,
        user_id=user_id,
        subject_id=subject_id,
        subject_name=subject_name,
        core_course_code=core_course_code,
        core_course_name=core_course_name,
        knowledge_name=knowledge_name,
        content=content,
        task_id=task_id,
        qgs_knowledge_id=qgs_knowledge_id,
        detail_id=detail_id,
        platform=platform,
        archive_task_id=archive_task_id,
        archive_channel=archive_channel,
    )
    if archive_task_id is not None:
        from zhizhou_pro.services.photo_study_archiving_service import PhotoStudyNoteArchivingService
        PhotoStudyNoteArchivingService.process(dto)
    else:
        NoteArchivingService.process(dto)


@shared_task(queue=LOCAL_ARCHIVING_QUEUE)
def wrong_question_archiving_process_task(
    conversation_id: str,
    subject_id: str,
    subject_name: str,
    core_course_code: str,
    core_course_name: str,
    knowledge_name: str,
    question_content: str,
    error_prone_points: str,
    user_answer: str,
    qgs_knowledge_id: int = None,
    user_id: int = None,
    source_task_id: int = None,
    detail_id: int = None,
    platform: str = 'pc',
    archive_task_id: int = None,
    archive_channel: str = 'photo',
):
    dto = WrongQuestionArchivingDto(
        conversation_id=conversation_id,
        user_id=user_id,
        subject_id=subject_id,
        subject_name=subject_name,
        core_course_code=core_course_code,
        core_course_name=core_course_name,
        knowledge_name=knowledge_name,
        question_content=question_content,
        error_prone_points=error_prone_points,
        user_answer=user_answer,
        qgs_knowledge_id=qgs_knowledge_id,
        source_task_id=source_task_id,
        detail_id=detail_id,
        platform=platform,
        archive_task_id=archive_task_id,
        archive_channel=archive_channel,
    )
    if archive_task_id is not None:
        from zhizhou_pro.services.photo_study_archiving_service import PhotoStudyWrongQuestionArchivingService
        PhotoStudyWrongQuestionArchivingService.process(dto)
    else:
        WrongQuestionArchivingService.process(dto)
