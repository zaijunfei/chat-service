from typing import Any

from django.db import transaction

from zhizhou_pro.models import (
    ZZUserKaoyanPlanningGoal,
    ZZUserKaoyanPlanningTarget,
)

EMPTY_DETAIL_FIELDS = {
    'major_code': '',
    'department_code': '',
    'first_category_code': '',
    'second_category_code': '',
}


class KaoyanPlanningTargetService:

    @staticmethod
    def save_goal(user_id: int, goal_data: dict) -> dict[str, Any]:
        """新增或覆盖保存用户当前确认的考研目标。"""
        defaults = {
            'school': goal_data['school'].strip(),
            'major': goal_data['major'].strip(),
            'department': (goal_data.get('department') or '').strip(),
            'school_code': goal_data['school_code'].strip(),
            'major_code': goal_data['major_code'].strip(),
            'department_code': (goal_data.get('department_code') or '').strip(),
            'is_deleted': False,
        }
        with transaction.atomic():
            goal, created = ZZUserKaoyanPlanningGoal.objects.update_or_create(
                user_id=user_id,
                defaults=defaults,
            )
        return {
            'id': goal.id,
            'school': goal.school,
            'major': goal.major,
            'department': goal.department,
            'school_code': goal.school_code,
            'major_code': goal.major_code,
            'department_code': goal.department_code,
            'created': created,
        }

    @staticmethod
    def _row_to_dict(row: ZZUserKaoyanPlanningTarget) -> dict[str, Any]:
        return {
            'id': row.id,
            'school': row.school,
            'major': row.major,
            'major_code': row.major_code or '',
            'department_code': row.department_code or '',
            'first_category_code': row.first_category_code or '',
            'second_category_code': row.second_category_code or '',
        }

    @staticmethod
    def list_targets(user_id: int) -> list[dict[str, Any]]:
        """按 id 升序返回，即目标首次写入画像的时间顺序（早写入在前）。"""
        rows = ZZUserKaoyanPlanningTarget.objects.filter(
            user_id=user_id,
            is_deleted=False,
        ).order_by('id')
        return [KaoyanPlanningTargetService._row_to_dict(row) for row in rows]

    @staticmethod
    def has_target(user_id: int, school: str, major: str) -> bool:
        return ZZUserKaoyanPlanningTarget.objects.filter(
            user_id=user_id,
            is_deleted=False,
            school=school,
            major=major,
        ).exists()

    @staticmethod
    def append_targets_if_new(
        user_id: int,
        targets: list[dict],
        *,
        extract_task_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """标准化后的目标：已有 (school, major) 跳过，新目标按入参顺序依次 insert。

        入库顺序：遍历 LLM 标准化后的 targets 列表（须已按对话首次出现时间从早到晚排列）；
        仅对库中不存在的 (school, major) 执行 create，id 递增，故全表 order_by('id') 即时间顺序。
        已存在的目标不移动、不更新顺序。
        """
        created: list[dict[str, Any]] = []
        with transaction.atomic():
            for item in targets or []:
                if not isinstance(item, dict):
                    continue
                school = (item.get('school') or '').strip()
                major = (item.get('major') or '').strip()
                if not school or not major:
                    continue
                if KaoyanPlanningTargetService.has_target(user_id, school, major):
                    continue
                row = ZZUserKaoyanPlanningTarget.objects.create(
                    user_id=user_id,
                    extract_task_id=extract_task_id,
                    school=school,
                    major=major,
                    **EMPTY_DETAIL_FIELDS,
                )
                created.append(KaoyanPlanningTargetService._row_to_dict(row))
        return created

    @staticmethod
    def replace_targets(user_id: int, targets: list) -> list[dict[str, Any]]:
        """用户全量编辑画像（前端手动保存）。"""
        cleaned: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for item in targets or []:
            if not isinstance(item, dict):
                continue
            school = (item.get('school') or '').strip()
            major = (item.get('major') or '').strip()
            if not school or not major:
                continue
            key = (school, major)
            if key in seen:
                continue
            seen.add(key)
            cleaned.append({
                'school': school,
                'major': major,
                'major_code': (item.get('major_code') or '').strip(),
                'department_code': (item.get('department_code') or '').strip(),
                'first_category_code': (item.get('first_category_code') or '').strip(),
                'second_category_code': (item.get('second_category_code') or '').strip(),
            })

        with transaction.atomic():
            ZZUserKaoyanPlanningTarget.objects.filter(user_id=user_id).update(is_deleted=True)
            rows = []
            for item in cleaned:
                rows.append(ZZUserKaoyanPlanningTarget.objects.create(
                    user_id=user_id,
                    is_deleted=False,
                    **item,
                ))
        return [KaoyanPlanningTargetService._row_to_dict(row) for row in rows]

    @staticmethod
    def has_complete_profile(user_id: int) -> bool:
        return ZZUserKaoyanPlanningTarget.objects.filter(
            user_id=user_id,
            is_deleted=False,
        ).exists()


PLANNING_PROFILE_EXTRACT_AGENT_CODE = 'kaoyan_profile_extract'


def get_planning_profile_extract_agent():
    from zhizhou_pro.models import ZZAgent

    agent, _ = ZZAgent.objects.get_or_create(
        code=PLANNING_PROFILE_EXTRACT_AGENT_CODE,
        defaults={'name': '考研规划画像提取'},
    )
    return agent


def create_planning_profile_extract_task(message) -> int | None:
    from zhizhou_pro.models import ZZAgentTask
    from zhizhou_pro.models.chat import Intention

    if message.intention != Intention.openclaw_guihua_chat:
        return None
    if not message.user_id:
        return None

    agent = get_planning_profile_extract_agent()
    task = ZZAgentTask.objects.create(
        agent=agent,
        agent_code=agent.code,
        user_id=message.user_id,
        source_type='conversation',
        source_id=message.message_no,
        query=message.query,
        file_objs=message.file_objs,
        image_text=message.image_text,
        status=ZZAgentTask.Status.not_answered,
    )
    return task.id


def get_last_successful_planning_profile_extract_task(
    user_id: int,
    *,
    exclude_task_id: int | None = None,
):
    from zhizhou_pro.models import ZZAgentTask

    qs = ZZAgentTask.objects.filter(
        user_id=user_id,
        agent_code=PLANNING_PROFILE_EXTRACT_AGENT_CODE,
        status='normal',
        is_deleted=False,
    ).order_by('-id')
    if exclude_task_id:
        qs = qs.exclude(id=exclude_task_id)
    return qs.first()


def is_latest_planning_profile_extract_task(task) -> bool:
    from zhizhou_pro.models import ZZAgentTask

    if not task.user_id:
        return True
    latest = (
        ZZAgentTask.objects.filter(
            user_id=task.user_id,
            agent_code=PLANNING_PROFILE_EXTRACT_AGENT_CODE,
            is_deleted=False,
        )
        .order_by('-id')
        .first()
    )
    return latest is not None and latest.id == task.id


def mark_extract_task_skipped(task) -> bool:
    from django.utils import timezone
    from zhizhou_pro.models import ZZAgentTask

    now = timezone.now()
    updated = ZZAgentTask.objects.filter(
        id=task.id,
        status=ZZAgentTask.Status.not_answered,
    ).update(
        status='skipped',
        finished_time=now,
        modified_time=now,
    )
    if updated:
        task.refresh_from_db(fields=['status', 'finished_time', 'modified_time'])
    return updated > 0


def skip_all_pending_planning_profile_extract_tasks(user_id: int) -> int:
    from django.utils import timezone
    from zhizhou_pro.models import ZZAgentTask

    now = timezone.now()
    return ZZAgentTask.objects.filter(
        user_id=user_id,
        agent_code=PLANNING_PROFILE_EXTRACT_AGENT_CODE,
        status=ZZAgentTask.Status.not_answered,
        is_deleted=False,
    ).update(
        status='skipped',
        finished_time=now,
        modified_time=now,
    )


def skip_superseded_pending_extract_tasks(user_id: int, latest_task_id: int) -> int:
    from django.utils import timezone
    from zhizhou_pro.models import ZZAgentTask

    now = timezone.now()
    return ZZAgentTask.objects.filter(
        user_id=user_id,
        agent_code=PLANNING_PROFILE_EXTRACT_AGENT_CODE,
        status=ZZAgentTask.Status.not_answered,
        is_deleted=False,
        id__lt=latest_task_id,
    ).update(
        status='skipped',
        finished_time=now,
        modified_time=now,
    )


def begin_planning_profile_extract_task(task) -> bool:
    from zhizhou_pro.models import ZZAgentTask

    task.refresh_from_db(fields=['status', 'user_id', 'id'])
    if task.status != ZZAgentTask.Status.not_answered:
        return False
    if not is_latest_planning_profile_extract_task(task):
        mark_extract_task_skipped(task)
        return False
    if task.user_id:
        skip_superseded_pending_extract_tasks(task.user_id, task.id)
    return True


def commit_planning_profile_extract_success(
    task,
    *,
    targets: list | None = None,
    message_tokens: int = 0,
    answer_tokens: int = 0,
    total_tokens: int = 0,
    response_latency: float = 0,
) -> list[dict[str, Any]] | None:
    from django.db import transaction
    from django.utils import timezone
    from zhizhou_pro.models import ZZAgentTask

    with transaction.atomic():
        locked = ZZAgentTask.objects.select_for_update().get(id=task.id)
        if locked.status != ZZAgentTask.Status.not_answered:
            return None
        if not is_latest_planning_profile_extract_task(locked):
            locked.status = 'skipped'
            locked.finished_time = timezone.now()
            locked.save(update_fields=['status', 'finished_time', 'modified_time'])
            return None

        created_targets = []
        if locked.user_id and targets:
            created_targets = KaoyanPlanningTargetService.append_targets_if_new(
                locked.user_id,
                targets,
                extract_task_id=locked.id,
            )

        now = timezone.now()
        locked.status = 'normal'
        locked.finished_time = now
        locked.message_tokens = message_tokens
        locked.answer_tokens = answer_tokens
        locked.total_tokens = total_tokens
        locked.response_latency = response_latency
        locked.save(update_fields=[
            'status', 'finished_time', 'message_tokens', 'answer_tokens',
            'total_tokens', 'response_latency', 'modified_time',
        ])

    task.refresh_from_db()
    return created_targets


def commit_planning_profile_extract_error(
    task,
    error_msg: str,
    *,
    message_tokens: int = 0,
    answer_tokens: int = 0,
    total_tokens: int = 0,
    response_latency: float = 0,
) -> bool:
    from django.db import transaction
    from django.utils import timezone
    from zhizhou_pro.models import ZZAgentTask

    with transaction.atomic():
        locked = ZZAgentTask.objects.select_for_update().get(id=task.id)
        if locked.status != ZZAgentTask.Status.not_answered:
            return False
        if not is_latest_planning_profile_extract_task(locked):
            locked.status = 'skipped'
            locked.finished_time = timezone.now()
            locked.save(update_fields=['status', 'finished_time', 'modified_time'])
            return False

        now = timezone.now()
        locked.status = 'error'
        locked.error_msg = error_msg
        locked.finished_time = now
        locked.message_tokens = message_tokens
        locked.answer_tokens = answer_tokens
        locked.total_tokens = total_tokens
        locked.response_latency = response_latency
        locked.save(update_fields=[
            'status', 'error_msg', 'finished_time', 'message_tokens', 'answer_tokens',
            'total_tokens', 'response_latency', 'modified_time',
        ])

    task.refresh_from_db()
    return True
