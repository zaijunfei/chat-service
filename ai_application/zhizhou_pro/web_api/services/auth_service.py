import logging
import time

import jwt
from django.conf import settings
from django.core.cache import cache

from jwt import exceptions

from django_ext.exceptions import InternalException

from zhizhou_pro.models.user import ZZUser

logger = logging.getLogger(__name__)


class AuthService:
    """认证服务"""

    @staticmethod
    def generate_renew_token(user: ZZUser, token_version: int | None = None) -> str:
        """续期生成 JWT Token（不改变 token_version）"""
        exp = settings.COLEARN_USER_LOGIN_EXP
        current_token_version = token_version if token_version is not None else user.token_version

        # 续期时保持 token_version 不变，避免并发请求出现旧 token 立即失效
        user.update_token_update_time()
        cache_key = f'sso:user:{user.unique_id}'
        cache.set(cache_key, current_token_version, timeout=exp)

        return AuthService._encode_token(
            user_id=user.unique_id,
            token_version=current_token_version,
            exp=exp,
        )

    @staticmethod
    def _encode_token(user_id: str, token_version: int, exp: int) -> str:
        payload = {
            'user_id': user_id,
            'salt': str(time.time()),
            'token_version': token_version,
            'exp': int(time.time()) + exp
        }
        return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)

    @staticmethod
    def parse_and_verify_token(token: str) -> dict:
        """解析并验证 JWT Token

        Args:
            token: JWT Token 字符串

        Returns:
            dict: Token payload

        Raises:
            InternalException: Token 无效或过期
        """
        try:
            payload = jwt.decode(
                token,
                settings.SECRET_KEY,
                verify=True,
                options={'verify_exp': True},
                algorithms=[settings.JWT_ALGORITHM]
            )
            return payload
        except exceptions.InvalidSignatureError:
            logger.warning('Invalid token signature')
            raise InternalException(code='41103', detail='登录已过期，请重新登录')
        except exceptions.ExpiredSignatureError:
            logger.warning('Token expired')
            raise InternalException(code='41104', detail='登录已过期，请重新登录')
        except Exception as e:
            logger.error(f'Token decode error: {e}')
            raise InternalException(code='41103', detail='登录已过期，请重新登录')
