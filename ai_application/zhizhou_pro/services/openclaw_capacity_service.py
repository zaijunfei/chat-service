"""OpenClaw 扩容条件计算与钉钉预警。"""

import logging
from datetime import timedelta
from math import ceil

from django.db.models import Count
from django.utils import timezone

from app.libs.ding_robot import send_dingtalk_message_by_env2
from zhizhou_pro.models import (
    ZZProOpenclawAgentOperation,
    ZZProOpenclawCapacityAlert,
    ZZProOpenclawGatewayAgent,
    ZZUser,
)
from zhizhou_pro.services.openclaw_gateway_service import (
    get_total_openclaw_agent_capacity,
)

logger = logging.getLogger(__name__)

OPENCLAW_CAPACITY_ALERT_MOBILES = ['15051567329', '15298836751', '18351173659']


class OpenClawCapacityService:
    """业务层：计算容量指标并发送按日去重的扩容预警。"""

    OCCUPANCY_THRESHOLDS = (80, 85, 90, 95, 100)
    FORECAST_DAYS = 3
    HISTORY_DAYS = 7

    @classmethod
    def evaluate(cls):
        """使用实时关系和最近七日首次分配记录评估容量。"""
        total_capacity = get_total_openclaw_agent_capacity()
        if not total_capacity:
            logger.warning('openclaw_capacity_evaluation_skipped no available gateway')
            return

        occupied_capacity = ZZProOpenclawGatewayAgent.objects.filter(
            is_deleted=False,
            user__openclaw_agent_status=ZZUser.OpenClawAgentStatus.ACTIVE,
        ).values('user_id').distinct().count()
        remaining_capacity = max(total_capacity - occupied_capacity, 0)
        forecast_new_users = cls._forecast_next_three_days()

        if forecast_new_users > remaining_capacity:
            cls._create_and_send_alert(
                alert_type=ZZProOpenclawCapacityAlert.AlertType.FORECAST,
                threshold=0,
                total_capacity=total_capacity,
                occupied_capacity=occupied_capacity,
                forecast_new_users=forecast_new_users,
                message=(
                    f'【OpenClaw容量预警】未来3日预计新增用户数为 {forecast_new_users}，'
                    f'剩余可用席位数为 {remaining_capacity}，预计席位不足，请及时扩容网关。'
                ),
            )

        occupancy_percent = occupied_capacity * 100 / total_capacity
        for threshold in cls.OCCUPANCY_THRESHOLDS:
            if occupancy_percent >= threshold:
                cls._create_and_send_alert(
                    alert_type=ZZProOpenclawCapacityAlert.AlertType.OCCUPANCY,
                    threshold=threshold,
                    total_capacity=total_capacity,
                    occupied_capacity=occupied_capacity,
                    forecast_new_users=forecast_new_users,
                    message=(
                        f'【OpenClaw容量预警】当前活跃席位占比为 '
                        f'{occupancy_percent:.1f}%，已达到 {threshold}% 阈值，请关注网关负载及扩容需求。'
                    ),
                )

    @classmethod
    def _forecast_next_three_days(cls):
        """以最近连续七个上海自然日的首次分配数预测未来三日。"""
        today = timezone.localdate()
        start_date = today - timedelta(days=cls.HISTORY_DAYS - 1)
        rows = ZZProOpenclawAgentOperation.objects.filter(
            operation=ZZProOpenclawAgentOperation.Operation.PROVISION,
            status=ZZProOpenclawAgentOperation.Status.SUCCESS,
            add_time__date__gte=start_date,
            add_time__date__lte=today,
        ).values('add_time__date').annotate(
            user_count=Count('user_id', distinct=True),
        )
        daily_counts = {row['add_time__date']: row['user_count'] for row in rows}
        total_new_users = sum(
            daily_counts.get(start_date + timedelta(days=offset), 0)
            for offset in range(cls.HISTORY_DAYS)
        )
        return ceil(total_new_users * cls.FORECAST_DAYS / cls.HISTORY_DAYS)

    @classmethod
    def _create_and_send_alert(cls, **values):
        """同一类型和阈值每天只创建并发送一次预警。"""
        alert, created = ZZProOpenclawCapacityAlert.objects.get_or_create(
            alert_type=values['alert_type'],
            threshold=values['threshold'],
            alert_date=timezone.localdate(),
            defaults=values,
        )
        if not created:
            return
        send_dingtalk_message_by_env2(
            alert.message,
            at_all=False,
            at_mobiles=OPENCLAW_CAPACITY_ALERT_MOBILES,
        )
