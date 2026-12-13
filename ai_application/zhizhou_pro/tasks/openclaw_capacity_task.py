"""OpenClaw 容量评估异步任务。"""

from celery import shared_task

from zhizhou_pro.services.openclaw_capacity_service import OpenClawCapacityService


@shared_task
def evaluate_openclaw_capacity():
    """首次成功分配 Agent 后调用，不修改用户或路由关系。"""
    OpenClawCapacityService.evaluate()
