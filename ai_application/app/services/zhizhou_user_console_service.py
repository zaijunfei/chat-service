"""知舟用户信息后台业务服务。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time

from django.db.models import Min, OuterRef, Subquery
from django.db.models.functions import Trim
from django.utils import timezone

from api_client.account.client import account_client
from app.models import Message

from django_ext.utils.date_utils import utc2local

from zhizhou_pro.models.user import WORKBUDDY_SKILL_TRACE_SOURCE, ZZUser, ZZUserAuth, ZZUserTraceSchedule

OPEN_API_FROM_TYPE = 'openclaw_open_api'
COLEARN_SCOPE = 'colearn'
KAOYAN_API_SCOPE = 'kaoyan_api'
VALID_SCOPES = {COLEARN_SCOPE, KAOYAN_API_SCOPE}

COLEARN_NATIVE_TRACE_SOURCE = 'colearn端原生用户'
LIVE_ROOM_TRACE_SOURCE = '直播间用户'
TRACE_SOURCE_START_DATE = date(2026, 10, 12)
APP_FROM_PLATFORM_LABELS = {
    'YT_APP_QA': '研途app端',
    'YT_MP_COLLEGE_QA': '研途院校小程序端',
    'YT_MP_XIEBINBIN_QA': '研途颉斌斌小程序端',
}


def _local_day_start(day=None):
    """返回当前时区指定日期的零点，供统计与列表共用。"""
    local_day = day or timezone.localdate()
    return timezone.make_aware(
        datetime.combine(local_day, time.min),
        timezone.get_current_timezone(),
    )


class ZhizhouUserConsoleService:
    """按后台范围提供用户统计、列表和详情数据。"""

    def __init__(self, scope: str):
        if scope not in VALID_SCOPES:
            raise ValueError('无效的用户后台范围')
        self.scope = scope

    def user_queryset(self):
        qs = ZZUser.objects.filter(is_deleted=False).exclude(nickname__icontains='测试用户')
        if self.scope == KAOYAN_API_SCOPE:
            return qs.filter(from_type=OPEN_API_FROM_TYPE)
        return qs.exclude(from_type=OPEN_API_FROM_TYPE)

    @staticmethod
    def _app_message_origins(app_user_ids):
        """返回 App UUID 对应的首条消息时间和首个非空来源平台。"""
        if not app_user_ids:
            return {}
        message_filters = {
            'req_user_id__in': app_user_ids,
            'app__app_type': 'chat_app2',
            'is_deleted': False,
        }
        first_message_times = dict(
            Message.objects.filter(
                **message_filters,
            )
            .values('req_user_id')
            .annotate(first_message_time=Min('add_time'))
            .values_list('req_user_id', 'first_message_time')
        )
        first_nonempty_platform = (
            Message.objects.filter(
                req_user_id=OuterRef('req_user_id'),
                app__app_type='chat_app2',
                is_deleted=False,
            )
            .annotate(clean_from_platform=Trim('from_platform'))
            .exclude(clean_from_platform='')
            .order_by('add_time', 'id')
            .values('clean_from_platform')[:1]
        )
        first_platforms = dict(
            Message.objects.filter(**message_filters)
            .order_by()
            .values('req_user_id')
            .distinct()
            .annotate(first_from_platform=Subquery(first_nonempty_platform))
            .values_list('req_user_id', 'first_from_platform')
        )
        return {
            app_user_id: {
                'first_message_time': first_message_time,
                'first_from_platform': (
                    first_platforms.get(app_user_id) or ''
                ).strip(),
            }
            for app_user_id, first_message_time in first_message_times.items()
        }

    @staticmethod
    def _union_ids_by_user(user_ids):
        """批量获取用户的首个非空微信 UnionID。"""
        if not user_ids:
            return {}
        union_ids = {}
        rows = (
            ZZUserAuth.objects.filter(
                user_id__in=user_ids,
                is_deleted=False,
            )
            .exclude(unionid='')
            .order_by('user_id', 'id')
            .values_list('user_id', 'unionid')
        )
        for user_id, union_id in rows:
            union_id = (union_id or '').strip()
            if union_id:
                union_ids.setdefault(user_id, union_id)
        return union_ids

    def _app_user_ids(self, users):
        """按手机号或微信 UnionID 获取当前页用户对应的 App UUID。"""
        mobile_users = [user for user in users if user.mobile]
        mobile_app_user_ids = account_client.get_user_ids_by_mobiles([
            user.mobile for user in mobile_users
        ])
        # None 表示已有可查询标识但账号服务未匹配；完全没有可查询标识的用户不入字典。
        result = {user.id: None for user in mobile_users}
        result.update({
            user.id: mobile_app_user_ids[user.mobile]
            for user in mobile_users
            if mobile_app_user_ids.get(user.mobile)
        })

        no_mobile_users = [user for user in users if not user.mobile]
        union_ids_by_user = self._union_ids_by_user([
            user.id for user in no_mobile_users
        ])
        unique_union_ids = set(union_ids_by_user.values())
        if unique_union_ids:
            def get_social_user_id(union_id):
                return account_client.get_user_id_by_social_account(
                    union_id, provider='wechat',
                )

            with ThreadPoolExecutor(
                    max_workers=min(8, len(unique_union_ids))) as executor:
                social_app_user_ids = dict(zip(
                    unique_union_ids,
                    executor.map(get_social_user_id, unique_union_ids),
                ))
        else:
            social_app_user_ids = {}
        result.update({user_id: None for user_id in union_ids_by_user})
        result.update({
            user_id: social_app_user_ids[union_id]
            for user_id, union_id in union_ids_by_user.items()
            if social_app_user_ids.get(union_id)
        })
        return result

    @staticmethod
    def _is_live_room_registration(register_time, live_room_config):
        if not register_time or not live_room_config:
            return False
        local_register_time = utc2local(register_time)
        register_minutes = local_register_time.hour * 60 + local_register_time.minute
        return (
            local_register_time.weekday() in live_room_config['weekdays'] and
            live_room_config['start_minutes'] <= register_minutes <
            live_room_config['end_minutes']
        )

    @staticmethod
    def _resolve_trace_source(
            user, user_app_user_ids, app_message_origins,
            trace_source_start=None, live_room_config=None):
        if getattr(user, 'trace_source', '') == WORKBUDDY_SKILL_TRACE_SOURCE:
            return user.trace_source
        trace_source_start = trace_source_start or _local_day_start(
            TRACE_SOURCE_START_DATE,
        )
        if not user.add_time or user.add_time < trace_source_start:
            return '-'
        if user.id not in user_app_user_ids:
            return '-'
        app_user_id = user_app_user_ids.get(user.id)
        origin = app_message_origins.get(app_user_id)
        if origin and origin['first_message_time'] < user.add_time:
            platform = origin['first_from_platform']
            return APP_FROM_PLATFORM_LABELS.get(platform, '研途app端-1')
        if ZhizhouUserConsoleService._is_live_room_registration(
                user.add_time, live_room_config):
            return LIVE_ROOM_TRACE_SOURCE
        return COLEARN_NATIVE_TRACE_SOURCE

    @staticmethod
    def _schedule_for(register_time):
        schedules = list(
            ZZUserTraceSchedule.objects.filter(is_deleted=False)
            .order_by('add_time', 'id')
        )
        trace_start = min(
            (item.effective_from for item in schedules), default=None,
        )
        schedule = next((
            item for index, item in reversed(list(enumerate(schedules)))
            if (trace_start if index == 0 else item.add_time) <= register_time
            and (item.effective_to is None or item.effective_to > register_time)
        ), None) if trace_start else None
        if not schedule:
            return None
        return {
            'weekdays': set(schedule.weekdays or []),
            'start_minutes': schedule.start_minutes,
            'end_minutes': schedule.end_minutes,
        }

    def calculate_trace_source(self, user):
        if user.trace_source == WORKBUDDY_SKILL_TRACE_SOURCE:
            return user.trace_source
        trace_source_start = (
            ZZUserTraceSchedule.objects.filter(is_deleted=False)
            .aggregate(value=Min('effective_from'))['value']
            or _local_day_start(TRACE_SOURCE_START_DATE)
        )
        if not user.add_time or user.add_time < trace_source_start:
            return '-'
        user_app_user_ids = self._app_user_ids([user])
        app_user_id = user_app_user_ids.get(user.id)
        origins = self._app_message_origins({app_user_id} if app_user_id else set())
        return self._resolve_trace_source(
            user,
            user_app_user_ids,
            origins,
            trace_source_start,
            self._schedule_for(user.add_time),
        )

    def refresh_trace_source(self, user):
        trace_source = self.calculate_trace_source(user)
        if user.trace_source != trace_source:
            ZZUser.objects.filter(pk=user.pk).update(trace_source=trace_source)
            user.trace_source = trace_source
        return trace_source
