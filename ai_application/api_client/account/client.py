import logging

from api_client.account.dto import UserDetailDto
from api_client.base_client import BaseClient
from api_client.decorators import catch_error
from django_ext.exceptions import InternalException

logger = logging.getLogger(__name__)


class AccountClient(BaseClient):
    host = 'http://account-svc:8000'
    host_test = 'http://account-svc.default:8000'
    host_local = 'http://account.kaoyango.com'

    @catch_error()
    def get_user_detail(self, user_id: str) -> UserDetailDto | None:
        url = f'/user/{user_id}/'
        res = self._get(url)
        return UserDetailDto.build_model(res)

    @catch_error(default_valve={})
    def get_user_ids_by_mobiles(self, mobiles: list[str]) -> dict[str, str]:
        """批量查询手机号对应的 App 端用户 ID。"""
        normalized_mobiles = list(dict.fromkeys(
            str(mobile).strip()
            for mobile in mobiles
            if mobile is not None and str(mobile).strip()
        ))
        if not normalized_mobiles:
            return {}
        res = self._get(
            '/batchuserinfo/',
            params={'mobiles': ','.join(normalized_mobiles)},
            headers={
                'client-id': '',
                'Content-Type': 'application/json',
            },
        )
        info = (res or {}).get('info', {})
        return info if isinstance(info, dict) else {}

    def get_user_id_by_social_account(
            self, uid: str, provider: str = 'wechat') -> str | None:
        """通过第三方社交账号标识查询 App 端用户 UUID。"""
        if not uid:
            return None
        try:
            res = self._get(
                '/social_account/user/info/',
                params={'uid': uid, 'provider': provider},
                headers={
                    'client-id': '',
                    'Content-Type': 'application/json',
                },
            )
        except InternalException as exc:
            # 账号服务用 Not Found 表示该 UnionID 未关联 App 账号，属于正常业务结果。
            if str(exc).strip().lower() == 'not found':
                return None
            logger.exception(exc)
            return None
        except Exception as exc:
            logger.exception(exc)
            return None
        user_id = (res or {}).get('uuid')
        return str(user_id).strip() if user_id else None


account_client = AccountClient()
