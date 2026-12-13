"""OpenClaw 网关查询和实时负载统计。"""

from collections import defaultdict
from datetime import timedelta
import logging
import re

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone

from zhizhou_pro.models import ZZProOpenclawGateway, ZZProOpenclawGatewayAgent

logger = logging.getLogger(__name__)


class OpenClawGatewayConfigurationError(ValueError):
    """网关或 Agent 路由配置不合法。"""


def get_openclaw_config_service_base_url(gateway_base_url: str) -> str:
    """获取配置服务地址，移除网关对话接口使用的 /openclaw-N 路径。"""
    base_url = str(gateway_base_url or '').strip().rstrip('/')
    config_base_url = re.sub(r'/openclaw-\d+$', '', base_url)
    if not config_base_url:
        raise OpenClawGatewayConfigurationError('OpenClaw 配置服务地址为空')
    return config_base_url


def get_openclaw_gateway_url_for_user(user_id: int) -> str:
    """根据用户当前有效关系查询网关，避免 Agent ID 静态分段路由。"""
    relation = (
        ZZProOpenclawGatewayAgent.objects.select_related('gateway').filter(
            user_id=user_id,
            is_deleted=False,
            gateway__is_deleted=False,
            gateway__is_enabled=True,
        ).order_by('-id').first()
    )
    if not relation:
        raise OpenClawGatewayConfigurationError(
            f'用户没有有效的 OpenClaw 网关关系: {user_id}'
        )
    return relation.gateway.base_url.strip().rstrip('/')


def get_gateway_loads(*, now=None) -> dict[int, dict[str, int]]:
    """实时聚合网关负载，不读取网关表快照。"""
    now = now or timezone.now()
    active_after = now - timedelta(minutes=10)
    gateway_ids = list(
        ZZProOpenclawGateway.objects.filter(
            is_deleted=False,
            is_enabled=True,
        ).values_list('id', flat=True)
    )
    loads = defaultdict(lambda: {
        'active_count': 0,
        'pending_count': 0,
        'occupied_count': 0,
    })
    for gateway_id in gateway_ids:
        loads[gateway_id]

    rows = (
        ZZProOpenclawGatewayAgent.objects.filter(
            is_deleted=False,
            gateway_id__in=gateway_ids,
        ).values('gateway_id').annotate(
            occupied_count=Count('id'),
            active_count=Count(
                'id',
                filter=Q(
                    user__openclaw_agent_status='active',
                    last_message_time__gte=active_after,
                ),
            ),
            pending_count=Count(
                'id',
                filter=Q(
                    user__openclaw_agent_status__in=['allocating', 'restoring'],
                ),
            ),
        )
    )
    for row in rows:
        loads[row['gateway_id']] = {
            'active_count': row['active_count'],
            'pending_count': row['pending_count'],
            'occupied_count': row['occupied_count'],
        }
    return dict(loads)


def sync_gateway_load_snapshots(*, now=None, user_id='system', operation='scheduled_sync') -> dict[int, dict[str, int]]:
    """同步网关负载快照；仅在活跃/占用 Agent 数变化时记录日志。"""
    loads = get_gateway_loads(now=now)
    previous_snapshots = {
        gateway.id: (gateway.active_agent_count, gateway.occupied_agent_count)
        for gateway in ZZProOpenclawGateway.objects.filter(pk__in=loads).only(
            'id', 'gateway_code', 'active_agent_count', 'occupied_agent_count',
        )
    }
    for gateway_id, load in loads.items():
        previous_active, previous_occupied = previous_snapshots.get(gateway_id, (None, None))
        current_active = load['active_count']
        current_occupied = load['occupied_count']
        if (previous_active, previous_occupied) == (current_active, current_occupied):
            continue
        ZZProOpenclawGateway.objects.filter(pk=gateway_id).update(
            active_agent_count=current_active,
            occupied_agent_count=current_occupied,
        )
        gateway = ZZProOpenclawGateway.objects.filter(pk=gateway_id).only(
            'gateway_code',
        ).first()
        logger.info(
            '【OpenClaw网关负载 用户ID=%s 操作=%s】网关活跃度或Agent占用数已更新 '
            'openclaw_gateway_load_snapshot_updated gateway_id=%s gateway_code=%s '
            'active_agent_count=%s→%s occupied_agent_count=%s→%s',
            user_id, operation, gateway_id,
            gateway.gateway_code if gateway else '',
            previous_active, current_active, previous_occupied, current_occupied,
        )
    return loads


def get_total_openclaw_agent_capacity() -> int:
    """总容量由可用网关数量和 settings 中的单网关容量决定。"""
    try:
        per_gateway = int(settings.OPENCLAW_AGENT_NUM_PER_GATEWAY)
    except (TypeError, ValueError) as exc:
        raise OpenClawGatewayConfigurationError(
            'OPENCLAW_AGENT_NUM_PER_GATEWAY 必须是正整数'
        ) from exc
    if per_gateway <= 0:
        raise OpenClawGatewayConfigurationError(
            'OPENCLAW_AGENT_NUM_PER_GATEWAY 必须大于 0'
        )
    gateway_count = ZZProOpenclawGateway.objects.filter(
        is_deleted=False,
        is_enabled=True,
    ).count()
    return gateway_count * per_gateway
