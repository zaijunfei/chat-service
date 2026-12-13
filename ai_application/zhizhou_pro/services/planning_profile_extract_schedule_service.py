import logging

from django.db.models import Q

from zhizhou_pro.models import ZZMessage
from zhizhou_pro.models.chat import Intention

logger = logging.getLogger(__name__)


# 自上次 normal extract 起，每新增 N 条规划 message 在 message_end 触发提取
PLANNING_EXTRACT_MESSAGES_PER_FIRE = 10


def _incremental_guihua_messages_qs(user_id: int):
    from zhizhou_pro.services.kaoyan_planning_target_service import (
        get_last_successful_planning_profile_extract_task,
    )

    qs = ZZMessage.objects.filter(
        user_id=user_id,
        is_deleted=False,
        intention=Intention.openclaw_guihua_chat,
    )
    last_task = get_last_successful_planning_profile_extract_task(user_id)
    if last_task and last_task.source_id:
        anchor = ZZMessage.objects.filter(
            is_deleted=False,
            message_no=last_task.source_id,
        ).first()
        if anchor:
            qs = qs.filter(
                Q(add_time__gt=anchor.add_time)
                | Q(add_time=anchor.add_time, id__gt=anchor.id)
            )
    return qs


def count_unprocessed_guihua_messages(user_id: int) -> int:
    return _incremental_guihua_messages_qs(user_id).count()


def maybe_trigger_planning_profile_extract_on_message_end(
    user_id: int,
    message_no: str,
) -> int | None:
    """message_end：自上次 normal extract 起每满 N 条增量 message 则 fire，返回 extract task_id。"""
    from zhizhou_pro.services.kaoyan_planning_target_service import (
        create_planning_profile_extract_task,
        skip_all_pending_planning_profile_extract_tasks,
    )
    from zhizhou_pro.tasks.planning_profile_extract_task import planning_profile_extract_task

    incremental_count = count_unprocessed_guihua_messages(user_id)
    if incremental_count <= 0 or incremental_count % PLANNING_EXTRACT_MESSAGES_PER_FIRE != 0:
        return None

    message = ZZMessage.objects.filter(
        user_id=user_id,
        is_deleted=False,
        message_no=message_no,
        intention=Intention.openclaw_guihua_chat,
    ).first()
    if not message:
        logger.warning(
            'planning_extract_fire_no_message user_id=%s message_no=%s',
            user_id,
            message_no,
        )
        return None

    skip_all_pending_planning_profile_extract_tasks(user_id)

    task_id = create_planning_profile_extract_task(message)
    if not task_id:
        return None

    planning_profile_extract_task.delay(task_id=task_id)
    logger.info(
        'planning_extract_fired user_id=%s message_no=%s task_id=%s incremental_count=%s',
        user_id,
        message_no,
        task_id,
        incremental_count,
    )
    return task_id
