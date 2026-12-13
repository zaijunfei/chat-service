import logging

from django.db import transaction
from django.utils import timezone

from django_ext.exceptions import InternalException

from zhizhou_pro.models import ZZUser, ZZUserAuth
from zhizhou_pro.web_api.services.wechat_user_lock import wechat_user_lock

logger = logging.getLogger(__name__)


class MpUserSyncService:
    """同步 yantucs_mp_bk 登录用户到 Colearn。"""

    @classmethod
    def sync_user(cls, user_info: dict) -> ZZUser:
        """按微信 unionid 找到用户，并同步小程序侧最新资料。"""
        wx_union_id = str(user_info.get('wx_union_id') or '').strip()
        if not wx_union_id:
            raise ValueError('wx_union_id is required')

        user_auth = cls._find_user_auth(wx_union_id)
        wx_open_id = str(user_info.get('wx_open_id') or '').strip()
        if user_auth and (user_auth.identity_type == 'wx_mp' or not wx_open_id):
            # 已有授权只同步资料，不访问 Redis，也不锁住其他并发接口。
            return cls._sync_existing_user(user_auth, user_info)

        with wechat_user_lock(wx_union_id) as acquired:
            if acquired:
                user, created = cls._sync_user_locked(user_info, wx_union_id)
        if not acquired:
            # 等锁超时通常是并发请求正在建号，回查一次即可复用。
            user_auth = cls._find_user_auth(wx_union_id)
            if not user_auth:
                raise InternalException(code='48005', detail='用户同步繁忙，请稍后重试')
            user, created = cls._sync_existing_user(user_auth, user_info), False
        if created:
            cls._refresh_trace_source_on_commit(user)
            from app.services.colearn_user_growth_alert_service import (
                schedule_on_colearn_user_created,
            )
            schedule_on_colearn_user_created(user)
            logger.info('Auto-created ZZUser for mp wx_union_id=%s, user_id=%s', wx_union_id, user.id)
        return user

    @staticmethod
    def _refresh_trace_source_on_commit(user):
        # 溯源标签查询涉及账号服务 HTTP 和历史表，放到提交后执行，避免拖长建号事务。
        def refresh():
            from app.services.zhizhou_user_console_service import ZhizhouUserConsoleService, COLEARN_SCOPE
            ZhizhouUserConsoleService(COLEARN_SCOPE).refresh_trace_source(user)

        with transaction.atomic():
            transaction.on_commit(refresh)

    @staticmethod
    def _find_user_auth(wx_union_id):
        # 网页和小程序共用 unionid，但各自使用独立 OpenID。
        for identity_type in ('wx_mp', 'wx_web'):
            auth = ZZUserAuth.objects.filter(
                unionid=wx_union_id, identity_type=identity_type, is_deleted=False,
            ).select_related('user').first()
            if auth:
                return auth
        return None

    @staticmethod
    def _update_auth_openid(auth, wx_open_id):
        if wx_open_id and auth.openid != wx_open_id:
            # 只更新仍等于查询快照的值，避免覆盖其他请求在此期间写入的新值。
            ZZUserAuth.objects.filter(
                pk=auth.pk, openid=auth.openid, is_deleted=False,
            ).update(openid=wx_open_id, modified_time=timezone.now())

    @classmethod
    def _sync_existing_user(cls, user_auth, user_info):
        user = user_auth.user
        values = {
            'nickname': user_info.get('nickname', ''),
            'headimg': user_info.get('face', ''),
            'mobile': user_info.get('mobile', ''),
        }
        mp_user_id = str(user_info.get('mp_user_id') or user_info.get('user_id') or '').strip()
        if mp_user_id:
            values['mp_user_id'] = mp_user_id
        changed = {field: value for field, value in values.items() if getattr(user, field) != value}
        if changed:
            previous = {field: getattr(user, field) for field in changed}
            updated = ZZUser.objects.filter(pk=user.pk, is_deleted=False, **previous).update(**changed)
            if updated:
                for field, value in changed.items():
                    setattr(user, field, value)
            else:
                # 资料已被其他请求改动，返回数据库当前值，不重放旧快照。
                user.refresh_from_db()
        if user_auth.identity_type == 'wx_mp':
            cls._update_auth_openid(user_auth, str(user_info.get('wx_open_id') or '').strip())
        return user

    @classmethod
    def _sync_user_locked(cls, user_info: dict, wx_union_id: str) -> tuple[ZZUser, bool]:
        """仅创建用户或补充授权需要互斥；拿到锁后必须重新查询。"""
        wx_open_id = str(user_info.get('wx_open_id') or '').strip()
        mp_user_id = str(user_info.get('mp_user_id') or user_info.get('user_id') or '').strip()
        user_auth = cls._find_user_auth(wx_union_id)
        if user_auth:
            user = cls._sync_existing_user(user_auth, user_info)
            if wx_open_id and user_auth.identity_type != 'wx_mp':
                with transaction.atomic():
                    ZZUser.objects.select_for_update().get(pk=user.pk)
                    mp_auth = ZZUserAuth.objects.filter(
                        user=user, identity_type='wx_mp',
                        unionid=wx_union_id, is_deleted=False,
                    ).first()
                    if mp_auth:
                        cls._update_auth_openid(mp_auth, wx_open_id)
                    else:
                        ZZUserAuth.objects.create(
                            user=user, identity_type='wx_mp',
                            unionid=wx_union_id, openid=wx_open_id,
                        )
            return user, False

        if not mp_user_id:
            raise ValueError('mp_user_id is required when creating an mp user')

        with transaction.atomic():
            user = ZZUser.objects.create(
                unique_id=ZZUser.gen_user_id(),
                nickname=user_info.get('nickname', ''),
                mobile=user_info.get('mobile', ''),
                headimg=user_info.get('face', ''),
                mp_user_id=mp_user_id,
                from_type='mp',
                from_id=mp_user_id,
            )
            ZZUserAuth.objects.create(
                user=user,
                identity_type='wx_mp',
                unionid=wx_union_id,
                openid=wx_open_id,
            )
        return user, True

    @staticmethod
    def build_sync_result(user: ZZUser, client_source: str) -> dict:
        """校验同步调用来源并构造接口响应。"""
        if not user or client_source != 'mp':
            raise ValueError('mp authentication is required')

        return {
            'user_id': user.id,
            'mp_user_id': user.mp_user_id,
        }

    @staticmethod
    def update_mp_last_open_time(mp_user_id: str, last_open_time) -> bool:
        """同步对应用户的小程序最近打开时间。"""
        updated = ZZUser.objects.filter(
            mp_user_id=mp_user_id,
            is_deleted=False,
        ).update(mp_last_open_time=last_open_time)
        return bool(updated)
