from celery import shared_task
import logging
from zhizhou_pro.models import ZZAgentTask
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService
from zhizhou_pro.services.note_generation_service import NoteGenerationService

logger = logging.getLogger(__name__)
LOCAL_ENERGY_CONSUMPTION_QUEUE = 'colearn_task'


@shared_task(queue=LOCAL_ENERGY_CONSUMPTION_QUEUE)
def note_process_task(task_id: int, archive_mode: str = 'auto'):
    task = ZZAgentTask.objects.filter(id=task_id, status='not_answered', is_deleted=False).first()
    if not task:
        logger.error(f"未找到 task 记录：task_id={task_id}")
        return

    if PhotoStudyBillingService.is_photo_extraction_task(task):
        from zhizhou_pro.services.photo_study_generation_service import PhotoStudyNoteGenerationService
        # 拍照学习链路不自动归档，archive_mode 只对小程序提取生效。
        PhotoStudyNoteGenerationService(task).run()
    else:
        NoteGenerationService(task, archive_mode=archive_mode).run()
