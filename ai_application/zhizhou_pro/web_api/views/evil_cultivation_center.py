import uuid

from app.api.dto import ChatHubDto
from zhizhou_pro.constants.platform import ClientPlatform
from app.errors import ParameterError

from django_ext import base_view
from django_ext.response import make_response
from zhizhou_pro.models import ZZConversation
from django_ext.response import make_heartbeat_stream_response
from zhizhou_pro.models import ZZChatPreparation
from zhizhou_pro.services.chat_hub_service import ChatHubService

from zhizhou_pro.services.openclaw_session_memory_service import (
    maybe_flush_guihua_session_memory_on_new_conversation,
)

from zhizhou_pro.web_api.dto import DayiConversationAddDto, DayiMessageStopDto, DayiMessageRetryDto
from zhizhou_pro.web_api.validators import (
    DayiConversationAddValidator,
    DayiChatValidator,
    DayiMessageStopValidator,
    DayiMessageRetryValidator,
)

GUIHUA_SOURCE_SCHOOL_GUIDE = 'school_guide'
GUIHUA_SOURCE_YANXIU = 'yanxiu'


def guihua_scene_info(scene_info, source: str):
    """考研规划按来源拆会话。未传 source 视为研修中心。"""
    info = dict(scene_info or {})
    info['source'] = (
        GUIHUA_SOURCE_SCHOOL_GUIDE
        if source == GUIHUA_SOURCE_SCHOOL_GUIDE
        else GUIHUA_SOURCE_YANXIU
    )
    return info


class DayiConversationAddView(base_view.BaseView):
    validator_class = DayiConversationAddValidator

    def post(self, request, *args, **kwargs):
        dto: DayiConversationAddDto = self.validate_request(request.data)
        user = getattr(request, 'zz_user', None)
        if user is None:
            raise ParameterError(detail_err='用户不存在')

        if dto.is_guihua_chat:
            scene = ZZConversation.Scene.OPENCLAW_GUIHUA_CHAT
        elif dto.scene:
            scene = dto.scene
        else:
            client_source = request.headers.get('X-Client-Source', '')
            scene = (
                ZZConversation.Scene.MP
                if client_source == 'mp'
                else ZZConversation.Scene.NORMAL
            )
        if scene == ZZConversation.Scene.MP_PHOTO_STUDY:
            raise ParameterError(detail_err='拍照学习会话由准备记录确认时创建')
        platform = dto.platform
        if (
            'platform' not in request.data
            and request.headers.get('X-Client-Source', '') == 'mp'
        ):
            platform = ClientPlatform.MP

        scene_info = dto.scene_info
        if scene == ZZConversation.Scene.OPENCLAW_GUIHUA_CHAT:
            scene_info = guihua_scene_info(scene_info, dto.source)
        conversation = ZZConversation.objects.create(
            user=user,
            conversation_no=str(uuid.uuid4()),
            conversation_name=dto.conversation_name,
            status='not_start',
            scene=scene,
            scene_info=scene_info,
            platform=platform,
        )
        if scene == ZZConversation.Scene.OPENCLAW_GUIHUA_CHAT:
            maybe_flush_guihua_session_memory_on_new_conversation(
                user, conversation.conversation_no
            )
        return make_response({'conversation_id': conversation.conversation_no})


class DayiChatView(base_view.BaseView):
    validator_class = DayiChatValidator

    def post(self, request, *args, **kwargs):
        dto = self.validate_request(request.data)

        if not dto.query and not dto.images:
            raise ParameterError(detail_err='query和images不能同时为空')

        prepare_id = str(getattr(dto, 'prepare_id', '') or '').strip()
        intention = dto.intention
        if prepare_id:
            # 拍照学习 qa：明确按 qa 执行，不重新自动识别覆盖用户选择
            intention = str(intention or '').strip() or ZZChatPreparation.Intention.QA
            if intention != ZZChatPreparation.Intention.QA:
                raise ParameterError(detail_err='不支持的学习方式')
            # 新链路补上会话归属与软删除校验
            user = getattr(request, 'zz_user', None)
            conversation = ZZConversation.objects.filter(
                conversation_no=dto.conversation_id, is_deleted=False,
            ).first()
            if (
                user is None or conversation is None
                or conversation.user_id != user.id
                or conversation.platform != ClientPlatform.MP
                or conversation.scene not in (ZZConversation.Scene.MP, ZZConversation.Scene.MP_QA)
            ):
                raise ParameterError(detail_err='会话不存在或不是普通小程序问答会话')

        chat_hub_dto = ChatHubDto(
            query=dto.query or '',
            conversation_id=dto.conversation_id,
            query_id=dto.query_id,
            images=dto.images,
            intention=intention,
            scene='normal',
            mode=dto.mode,
            scene_info=dto.scene_info,
            user_history_data=dto.user_history_data,
            is_debug=ChatHubService.resolve_client_is_debug(
                bool(getattr(dto, 'is_debug', False)),
            ),
            source=dto.source,
            prepare_id=prepare_id,
        )
        response = ChatHubService.generate(chat_hub_dto)
        if isinstance(response, dict):
            return make_response(response)
        return make_heartbeat_stream_response(response)


class DayiMessageStopView(base_view.BaseView):
    validator_class = DayiMessageStopValidator

    def post(self, request, *args, **kwargs):
        dto: DayiMessageStopDto = self.validate_request(request.data)
        ChatHubService.message_stop(dto.message_id)
        return make_response()


class DayiMessageRetryView(base_view.BaseView):
    validator_class = DayiMessageRetryValidator

    def post(self, request, *args, **kwargs):
        dto: DayiMessageRetryDto = self.validate_request(request.data)
        response = ChatHubService.retry_generate(dto.message_id, dto.task_id)
        return make_heartbeat_stream_response(response)
