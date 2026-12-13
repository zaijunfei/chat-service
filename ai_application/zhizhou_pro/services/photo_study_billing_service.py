"""拍照学习专用计费编排；旧入口继续使用原 EnergyService。"""
from django.db import transaction

from zhizhou_pro.models import (
    ZZAgentNoteDetail, ZZAgentWQDetail, ZZChatPreparation, ZZConversation,
    ZZEnergyConsumption, ZZUser,
)
from zhizhou_pro.services.energy_service import EnergyService


class PhotoStudyBillingService(EnergyService):
    FEATURE_BY_INTENTION = {
        'qa': 'qa', 'note': 'note_extraction', 'wrong_question': 'wrong_question_extraction',
    }

    @classmethod
    def normalize_billing_scene(cls, scene):
        if scene == ZZConversation.Scene.MP_PHOTO_STUDY:
            return 'normal'
        return super().normalize_billing_scene(scene)

    @staticmethod
    def is_photo_extraction_task(task):
        if task.source_type != 'conversation' or task.agent_code not in ('note', 'wrong_question'):
            return False
        return ZZChatPreparation.objects.filter(
            agent_task_id=task.pk, user_id=task.user_id, is_deleted=False,
            confirmed_intention=task.agent_code, message__message_no=task.source_id,
            message__is_deleted=False, conversation__is_deleted=False,
            conversation__scene=ZZConversation.Scene.MP_PHOTO_STUDY, conversation__platform='mp',
        ).exists()

    @staticmethod
    def is_photo_message(message):
        inputs = getattr(message, 'inputs', None) or {}
        if not isinstance(inputs, dict) or not inputs.get('prepare_id'):
            return False
        return ZZChatPreparation.objects.filter(
            prepare_no=inputs['prepare_id'], message_id=message.pk,
            user_id=message.user_id, is_deleted=False,
        ).exists()

    @staticmethod
    def has_photo_detail(intention, abstract_id):
        relation = (
            'agent_task__zzagentnote__zzagentnotedetail__pk'
            if intention == 'note'
            else 'agent_task__zzagentwq__zzagentwqdetail__pk'
        )
        return ZZChatPreparation.objects.filter(
            is_deleted=False, confirmed_intention=intention,
            conversation__scene=ZZConversation.Scene.MP_PHOTO_STUDY,
            **{relation: abstract_id},
        ).exists()

    @staticmethod
    def validate_archive(dto, intention):
        """新归档必须来自准备记录关联的提炼任务，不能只信任 DTO 标记。"""
        if (getattr(dto, 'archive_channel', 'photo') or 'photo') == 'mp':
            return PhotoStudyBillingService.validate_mp_archive(dto, intention)
        source_id = dto.task_id if intention == 'note' else dto.source_task_id
        prep = ZZChatPreparation.objects.select_related('conversation', 'user').filter(
            agent_task_id=source_id, user_id=dto.user_id, confirmed_intention=intention,
            is_deleted=False, conversation__is_deleted=False,
            conversation__conversation_no=dto.conversation_id,
            conversation__scene=ZZConversation.Scene.MP_PHOTO_STUDY,
            conversation__platform='mp',
        ).first()
        if prep is None:
            raise ValueError('归档来源不是有效的拍照学习提炼记录')
        dto.platform = prep.conversation.platform
        return prep.user

    @staticmethod
    def validate_mp_archive(dto, intention):
        """小程序提取任务的手动归档：明细必须属于该提取任务，与 ZZChatPreparation 无关。"""
        if not getattr(dto, 'archive_task_id', None) or not getattr(dto, 'detail_id', None):
            raise ValueError('缺少小程序提取归档任务或明细')
        source_id = dto.task_id if intention == 'note' else dto.source_task_id
        relation = 'note__agent_task' if intention == 'note' else 'wrong_question__agent_task'
        source_type = (
            'mp_extraction_note' if intention == 'note' else 'mp_extraction_wrong_question'
        )
        model = ZZAgentNoteDetail if intention == 'note' else ZZAgentWQDetail
        detail = model.objects.filter(
            pk=dto.detail_id,
            is_deleted=False,
            archive_task_id=dto.archive_task_id,
            **{
                f'{relation}__id': source_id,
                f'{relation}__user_id': dto.user_id,
                f'{relation}__source_type': source_type,
                f'{relation}__agent_code': intention,
                f'{relation}__is_deleted': False,
                f'{relation}__status': 'normal',
            },
        ).first()
        if detail is None:
            raise ValueError('归档来源不是有效的小程序提取记录')
        user = ZZUser.objects.filter(pk=dto.user_id, is_deleted=False).first()
        if user is None:
            raise ValueError('归档用户不存在')
        dto.platform = 'mp'
        return user

    @classmethod
    def create_prepare_consumption(cls, prep):
        # 调用方持有准备记录行锁，每个准备记录只关联一张当前待结算单。
        consumption = None
        if prep.consumption_id:
            consumption = ZZEnergyConsumption.objects.select_for_update().filter(
                pk=prep.consumption_id, status='pending', is_deleted=False,
                user_id=prep.user_id, source_type='photo_prepare', source_id=prep.prepare_no,
            ).first()
        if consumption is None:
            consumption = ZZEnergyConsumption.objects.create(
                user_id=prep.user_id, consumption_type='model', status='pending', feature_code='qa',
                scene=ZZConversation.Scene.MP_PHOTO_STUDY, platform='mp', source_type='photo_prepare',
                source_id=prep.prepare_no,
                idempotency_key=f'photo_prepare:{prep.prepare_no}:{prep.consumption_id or 0}',
            )
        return consumption

    @classmethod
    def bind_consumption(cls, prep, *, message, conversation, intention, mode):
        consumption = cls.create_prepare_consumption(prep)
        consumption.source_type, consumption.source_id = 'message', message.message_no
        consumption.feature_code = cls.FEATURE_BY_INTENTION[intention]
        consumption.scene, consumption.platform, consumption.mode = conversation.scene, conversation.platform, mode
        consumption.scene_subtype = cls.resolve_message_scene_subtype(message)
        consumption.scene_resource_type = conversation.scene_resource_type
        consumption.scene_resource_code = conversation.scene_resource_code
        consumption.save(update_fields=[
            'source_type', 'source_id', 'feature_code', 'scene', 'platform', 'mode',
            'scene_subtype', 'scene_resource_type', 'scene_resource_code', 'modified_time',
        ])
        prep.consumption = consumption

    @classmethod
    def start_internal_consumption(cls, agent_task, platform):
        resource_type, resource_code = cls.resolve_internal_task_scene_resource(agent_task)
        consumption, _ = ZZEnergyConsumption.objects.get_or_create(
            idempotency_key=f'archive:{agent_task.pk}',
            defaults={
                'user': agent_task.user, 'consumption_type': 'model', 'status': 'pending',
                'feature_code': cls.INTERNAL_CONSUMPTION_FEATURE_BY_SOURCE[agent_task.source_type],
                'source_type': agent_task.source_type, 'source_id': str(agent_task.pk),
                'scene': 'normal', 'platform': cls.normalize_platform(platform),
                'scene_resource_type': resource_type, 'scene_resource_code': resource_code,
            },
        )
        return consumption

    @staticmethod
    def _append_consumption_detail(consumption, config, feature_code, llm_result):
        with transaction.atomic():
            current = ZZEnergyConsumption.objects.select_for_update().filter(
                pk=consumption.pk, status='pending', is_deleted=False,
            ).first()
            if current is not None:
                EnergyService._append_consumption_detail(current, config, feature_code, llm_result)
