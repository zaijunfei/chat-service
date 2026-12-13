import logging

from celery import shared_task

from zhizhou_pro.services.malicious_scan_service import run_malicious_scan

logger = logging.getLogger(__name__)


@shared_task(queue='colearn_task')
def malicious_scan_task(message_id: int):
    try:
        run_malicious_scan(message_id)
    except Exception:
        logger.exception(f'zz_malicious_scan_task_failed message_id={message_id}')
