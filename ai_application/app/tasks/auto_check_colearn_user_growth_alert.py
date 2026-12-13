import logging

from celery import shared_task

from app.services.colearn_user_growth_alert_service import run_full_check

logger = logging.getLogger(__name__)


@shared_task(queue='message_task')
def auto_check_colearn_user_growth_alert():
    """完整检查近 10 分钟 / 近 60 分钟 CoLearn 新增是否触发轻重度告警。"""
    level = run_full_check()
    if level:
        logger.info('colearn_user_growth_alert_task_sent level=%s', level)
    return {'sent': level}
