import logging

from celery import shared_task

from zhizhou_pro.models import ZZAgentTask
from zhizhou_pro.services.planning_profile_extract_service import PlanningProfileExtractService

logger = logging.getLogger(__name__)


@shared_task(queue='colearn_task')
def planning_profile_extract_task(task_id: int):
    task = ZZAgentTask.objects.filter(id=task_id, status='not_answered').first()
    if not task:
        logger.warning('planning_profile_extract_task skip: task_id=%s not found or not pending', task_id)
        return

    PlanningProfileExtractService(task).run()
