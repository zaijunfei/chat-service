"""拍照学习的检查、推荐与业务绑定；所有外部调用均在事务外执行。"""

from django.conf import settings
from django.db import transaction

from django.utils import timezone

from app.errors import ParameterError
from app.models import App

from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.models import ZZChatPreparation, ZZConversation, ZZEnergyConsumption
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService

PREPARE_SCENE = ZZConversation.Scene.MP_PHOTO_STUDY
PREPARE_SOURCE_TYPE = 'photo_prepare'


def resolve_sensitive_app_id(platform='', scene=''):
    if platform != ClientPlatform.MP and scene not in {
        ZZConversation.Scene.MP, ZZConversation.Scene.MP_QA,
        ZZConversation.Scene.MP_SHUATI_QA, PREPARE_SCENE,
    }:
        return 0
    app_no = getattr(settings, 'CHAT_APP2_MP_APP_NO', '') or ''
    if not app_no:
        return 0
    app = App.objects.filter(app_no=app_no, is_deleted=False).first()
    return app.id if app else 0


class PreparationAlreadyBound(Exception):
    def __init__(self, prep):
        super().__init__('识别记录已绑定业务消息')
        self.prep = prep


class ChatPreparationService:

    @staticmethod
    def load_for_user(prepare_no, user):
        prep = ZZChatPreparation.objects.filter(
            prepare_no=prepare_no, user=user, is_deleted=False,
        ).first()
        if prep is None:
            raise ParameterError(detail_err='识别记录不存在')
        return prep

    @staticmethod
    def _require_ready(prep):
        if prep.status != 'ready':
            raise ParameterError(detail_err='请等待识别完成或重新识别')

    @classmethod
    def prepare_qa_binding(cls, prepare_no, user, request_images):
        """加载可绑定的准备记录，返回 (prep, 是否已绑定过 qa, 是否保留原图)。

        已绑定过的记录不会二次绑定：调用方应当忽略 prepare_id，按普通问答处理。
        """
        prep = cls.load_for_user(prepare_no, user)
        cls._require_ready(prep)
        if prep.confirmed_at:
            if prep.confirmed_intention != 'qa':
                raise ParameterError(detail_err='该识别记录已选择其他学习方式')
            return prep, True, True
        return prep, False, cls.keeps_original_images(prep, request_images)

    @staticmethod
    def keeps_original_images(prep, request_images):
        return bool(set(prep.images or []) & set(request_images or []))

    @classmethod
    def bind_qa_consumption(cls, prep, *, message, conversation, mode=''):
        # 调用方在同一短事务内创建消息，绑定冲突会连同新消息一起回滚。
        with transaction.atomic():
            locked = ZZChatPreparation.objects.select_for_update().get(pk=prep.pk, is_deleted=False)
            cls._require_ready(locked)
            if locked.confirmed_at:
                if locked.confirmed_intention != 'qa':
                    raise ParameterError(detail_err='该识别记录已选择其他学习方式')
                raise PreparationAlreadyBound(locked)
            cls._bind_consumption(locked, message=message, conversation=conversation, intention='qa', mode=mode)
            locked.conversation, locked.message = conversation, message
            locked.confirmed_intention, locked.confirmed_mode = 'qa', mode
            locked.confirmed_at = timezone.now()
            locked.save(update_fields=['consumption', 'conversation', 'message', 'confirmed_intention',
                                       'confirmed_mode', 'confirmed_at', 'modified_time'])

    @classmethod
    def close_unused_prepare_consumption(cls, prep):
        with transaction.atomic():
            locked = ZZChatPreparation.objects.select_for_update().get(pk=prep.pk)
            if locked.confirmed_at:
                return
            cls._close_pending_consumption(locked)
            locked.consumption_closed = True
            locked.save(update_fields=['consumption_closed', 'modified_time'])

    @staticmethod
    def _close_pending_consumption(locked):
        if locked.consumption_id:
            ZZEnergyConsumption.objects.filter(
                pk=locked.consumption_id, status='pending', source_type=PREPARE_SOURCE_TYPE,
            ).update(status='failed', modified_time=timezone.now())

    @classmethod
    def _bind_consumption(cls, prep, *, message, conversation, intention, mode):
        PhotoStudyBillingService.bind_consumption(
            prep, message=message, conversation=conversation, intention=intention, mode=mode,
        )
