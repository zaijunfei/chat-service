import base64
import json

import time
from django.conf import settings
from django.core.cache import cache
from rest_framework.authentication import BaseAuthentication
from django_ext.exceptions import InternalException
from zhizhou_pro.models import ZZUser
from zhizhou_pro.web_api.services.auth_service import AuthService
from zhizhou_pro.web_api.services.mp_user_sync_service import MpUserSyncService


def _set_request_attr(request, name: str, value) -> None:
    """同时写入 DRF `Request` 与底层 `HttpRequest`。

    Django 中间件拿到的是 WSGI `HttpRequest`；若只写在 DRF 包装器上，
    中间件里 `getattr(request, ...)` 读不到，会导致续期头始终为 not_triggered。
    """
    setattr(request, name, value)
    wsgi = getattr(request, '_request', None)
    if wsgi is not None:
        setattr(wsgi, name, value)


class ZZProJWTAuthentication(BaseAuthentication):
    """为知舟 Pro JWT Token 认证

    支持从以下 Header 获取 Token:
    1. Authorization: Bearer <token>
    2. TOKEN: <token>

    小程序调用时携带以下 Header，跳过 JWT 校验：
    - X-Client-Source: mp
    - X-Miniapp-User-Info: <base64 编码的用户信息 JSON，包含 wx_union_id、
      mp_user_id、nickname、face、mobile>
    """

    # 跳过认证的路径后缀
    SKIP_PATHS = [
        '/auth/captcha/send',
        '/auth/captcha/login',
        '/auth/wechat/login',
        '/auth/wechat/open_appid',
        '/test_workflow',
        '/common/login_video_list',
        '/payment/wechat_pay_notify',
        '/payment/wechat_refund_notify',
    ]

    def authenticate(self, request):
        if not request.path.startswith('/web_api/zhizhou_pro/'):
            return None
        _set_request_attr(request, 'web_token_renew_state', 'auth_started')

        # 检查是否需要跳过认证
        for skip_path in self.SKIP_PATHS:
            if request.path.endswith(skip_path):
                _set_request_attr(request, 'web_token_renew_state', 'skip_path')
                return None

        # 小程序来源：跳过 JWT，改用外部用户标识 get_or_create
        if request.META.get('HTTP_X_CLIENT_SOURCE') == 'mp':
            _set_request_attr(request, 'web_token_renew_state', 'mp_source')
            return self._authenticate_mp(request)

        # 获取 Token
        token = self._get_token(request)
        if not token:
            _set_request_attr(request, 'web_token_renew_state', 'missing_token')
            raise InternalException(code='41101', detail='鉴权失败')

        # 解析 Token
        payload = AuthService.parse_and_verify_token(token)
        _set_request_attr(request, 'web_token_renew_state', 'checked')

        if not payload.get('user_id'):
            raise InternalException(code='41101', detail='鉴权失败')

        # 查找用户
        user = ZZUser.objects.filter(
            unique_id=payload.get('user_id'),
            is_deleted=False
        ).first()

        if not user:
            raise InternalException(code='41101', detail='鉴权失败')

        # 单点登录校验：验证 token_version
        token_version = payload.get('token_version')
        if token_version is not None:
            # 优先从缓存读取
            cache_key = f'sso:user:{payload["user_id"]}'
            current_version = cache.get(cache_key)
            if current_version is None:
                # 缓存失效，从数据库读取并回填缓存
                current_version = user.token_version
                cache.set(cache_key, current_version, timeout=12 * 60 * 60)

            if token_version != current_version:
                raise InternalException(code='41105', detail='账号已在其他设备登录')

        # 附加到 request（方便视图访问）
        request.zz_user = user
        self._maybe_renew_web_token(request, user, payload)

        return user, None

    def _authenticate_mp(self, request):
        """小程序来源认证：通过 zz_pro_user_auth 表按 wx_union_id 查找或新建用户"""
        user_info_b64 = request.META.get('HTTP_X_MINIAPP_USER_INFO', '').strip()
        if not user_info_b64:
            raise InternalException(code='41101', detail='鉴权失败')

        try:
            user_info = json.loads(base64.b64decode(user_info_b64).decode('utf-8'))
        except Exception:
            raise InternalException(code='41101', detail='解码失败')

        try:
            user = MpUserSyncService.sync_user(user_info)
        except ValueError:
            raise InternalException(code='41101', detail='鉴权失败')

        request.zz_user = user
        return user, None

    def _get_token(self, request) -> str:
        """从请求中获取 Token
        """
        # 方式2: TOKEN header
        token = request.META.get("HTTP_WEB_TOKEN", '')
        if token:
            return token

        return ''

    def _maybe_renew_web_token(self, request, user: ZZUser, payload: dict) -> None:
        """续期策略：在 settings.WEB_TOKEN_RENEW_INTERVAL_SECONDS 内最多下发一次新 web token。"""
        token_version = payload.get('token_version')
        if token_version is None:
            _set_request_attr(request, 'web_token_renew_state', 'no_token_version')
            return

        renew_lock_key = f'web:token:renew:{user.unique_id}'
        interval = settings.WEB_TOKEN_RENEW_INTERVAL_SECONDS
        should_renew = cache.add(
            renew_lock_key,
            int(time.time()),
            timeout=interval
        )
        if not should_renew:
            _set_request_attr(request, 'web_token_renew_state', 'throttled')
            return

        _set_request_attr(
            request,
            'new_web_token',
            AuthService.generate_renew_token(
                user=user,
                token_version=token_version,
            ),
        )
        _set_request_attr(request, 'web_token_renew_state', 'renewed')
