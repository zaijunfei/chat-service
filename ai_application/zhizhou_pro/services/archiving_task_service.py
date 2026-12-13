"""归档任务复用与完成事务，不提供租约、超时撤销或重试恢复。"""
from contextlib import contextmanager

from django.db import transaction
from django.utils import timezone

from zhizhou_pro.models import ZZAgentTask, ZZAgentNoteDetail, ZZAgentWQDetail
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService


class TaskAlreadyFinished(Exception):
    """任务已有终态，重复投递不能再次写入业务结果。"""


class ArchivingTaskService:
    @staticmethod
    @contextmanager
    def locked(task):
        with transaction.atomic():
            current = ZZAgentTask.objects.select_for_update().filter(
                pk=task.pk, status='not_answered', is_deleted=False,
            ).first()
            if current is None:
                raise TaskAlreadyFinished('任务已完成或失败')
            yield current

    @classmethod
    def ensure_pending(cls, task):
        """终态任务不能再次写入：在合并／结构化模型调用之前快速失败。"""
        with cls.locked(task):
            return

    @classmethod
    @contextmanager
    def completion(cls, task, dto, model):
        with cls.locked(task):
            detail = None
            if getattr(dto, 'archive_task_id', None):
                detail = model.objects.select_for_update().filter(
                    pk=dto.detail_id, archive_task_id=task.pk, is_deleted=False,
                ).first()
                if detail is None:
                    raise TaskAlreadyFinished('归档任务与明细不匹配')
            yield detail

    @staticmethod
    def finish(task):
        PhotoStudyBillingService.complete_internal_consumption(task)
        ZZAgentTask.objects.filter(pk=task.pk).update(
            status='normal', finished_time=timezone.now(),
            response_latency=(timezone.now() - task.add_time).total_seconds(),
        )

    @classmethod
    def fail(cls, task, error):
        try:
            with cls.locked(task):
                PhotoStudyBillingService.fail_internal_consumption(task)
                ZZAgentTask.objects.filter(pk=task.pk).update(
                    status='error', error_msg=str(error), finished_time=timezone.now(),
                )
        except TaskAlreadyFinished:
            pass

    @staticmethod
    def get_photo_archive_task(dto):
        if not dto.archive_task_id or not dto.detail_id:
            raise ValueError('缺少拍照学习归档任务或明细')
        intention = 'note' if hasattr(dto, 'content') else 'wrong_question'
        archive_channel = getattr(dto, 'archive_channel', 'photo') or 'photo'
        PhotoStudyBillingService.validate_archive(dto, intention)
        code = 'note_archiving' if intention == 'note' else 'wrong_question_archiving'
        model = ZZAgentNoteDetail if intention == 'note' else ZZAgentWQDetail
        source_task_id = dto.task_id if intention == 'note' else dto.source_task_id
        source_filter = (
            {'note__agent_task_id': source_task_id} if intention == 'note'
            else {'wrong_question__agent_task_id': source_task_id}
        )
        if not model.objects.filter(
            pk=dto.detail_id, archive_task_id=dto.archive_task_id, is_deleted=False,
            **source_filter,
        ).exists():
            raise ValueError('归档任务与拍照学习明细不匹配')
        # 拍照学习用会话号归属，小程序提取用提取任务 id 归属（与自动归档一致）。
        expected_source_id = (
            str(source_task_id) if archive_channel == 'mp' else dto.conversation_id
        )
        task = ZZAgentTask.objects.filter(
            pk=dto.archive_task_id, agent_code=code, source_type=code,
            source_id=expected_source_id, user_id=dto.user_id, is_deleted=False,
        ).first()
        if task is None:
            raise ValueError('归档任务不存在或不属于当前用户')
        return task
