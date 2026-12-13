"""OpenClaw Agent 分配、回收和恢复业务服务。"""

import logging
import re
import time
import uuid

from contextlib import contextmanager

import requests
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from zhizhou_pro.models import (
    ZZProOpenclawAgentOperation,
    ZZProOpenclawGateway,
    ZZProOpenclawGatewayAgent,
    ZZUser,
    ZZEnergyConfig,
)
from zhizhou_pro.services.openclaw_gateway_service import (
    OpenClawGatewayConfigurationError,
    get_openclaw_config_service_base_url,
    get_gateway_loads,
    get_openclaw_gateway_url_for_user,
    sync_gateway_load_snapshots,
)

logger = logging.getLogger(__name__)


class OpenClawAgentLifecycleError(RuntimeError):
    """Agent 生命周期处理失败。"""


class OpenClawAgentLifecycleClient:
    """调用外部 Agent 配置与用户数据服务的接口封装。"""

    # 配置服务的 Agent 就绪等待上限为 30 秒，客户端保留网络与响应序列化余量。
    TIMEOUT_SECONDS = 40
    REMOVE_TIMEOUT_SECONDS = 600
    RETRY_TIMES = 3
    ASSIGN_USER_DATA_ROUTE = '/config_api/agents/user-data/assign'
    REMOVE_USER_DATA_ROUTE = '/config_api/agents/user-data/remove'
    USER_DATA_STATUS_ROUTE = '/config_api/agents/user-data/status'
    CONFIG_SERVICE_TOKEN_KEY = 'openclaw_config_service_token'

    @classmethod
    def provision(cls, gateway, user, agent_id, operation_id, idempotency_key):
        return cls._post(
            gateway, cls.ASSIGN_USER_DATA_ROUTE, user, agent_id, operation_id, idempotency_key,
        )

    @classmethod
    def _post(cls, gateway, route, user, agent_id, operation_id, idempotency_key):
        payload = {
            'user_id': user.id,
            'user_unique_id': user.unique_id,
            'agent_id': agent_id,
            'gateway_code': gateway.gateway_code,
            'agent_operation_id': operation_id,
        }
        config_service_url = (
            f"{get_openclaw_config_service_base_url(gateway.base_url)}{route}"
        )
        headers = {
            'Authorization': f'Bearer {cls._get_config_service_token()}',
            'Idempotency-Key': idempotency_key,
        }
        error = None
        for attempt in range(1, cls.RETRY_TIMES + 1):
            try:
                logger.info(
                    '【OpenClaw外部文件】开始修改用户文件 openclaw_external_file_operation_start operation_route=%s url=%s user_id=%s gateway_id=%s gateway_code=%s agent_id=%s operation_id=%s',
                    route, config_service_url, user.id, gateway.id,
                    payload['gateway_code'], agent_id, operation_id,
                )
                response = requests.post(
                    config_service_url,
                    json=payload,
                    headers=headers,
                    timeout=cls.TIMEOUT_SECONDS,
                )
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict) or not result.get('success'):
                    raise OpenClawAgentLifecycleError('用户文件修改接口返回无效结果')
                logger.info(
                    '【OpenClaw外部文件】用户文件修改完成，已记录外部返回 openclaw_external_file_operation_finished operation_route=%s user_id=%s '
                    'gateway_id=%s agent_id=%s operation_id=%s attempt=%s status_code=%s response=%s',
                    route, user.id, gateway.id, agent_id, operation_id, attempt,
                    response.status_code, response.text[:2000],
                )
                return result
            except requests.HTTPError as exc:
                response = exc.response
                status_code = response.status_code if response is not None else None
                response_body = response.text[:4000] if response is not None else ''
                logger.warning(
                    '【OpenClaw外部文件】用户文件修改被配置服务拒绝 '
                    'openclaw_external_file_operation_rejected operation_route=%s user_id=%s '
                    'gateway_id=%s agent_id=%s operation_id=%s attempt=%s status_code=%s response=%s',
                    route, user.id, gateway.id, agent_id, operation_id, attempt,
                    status_code, response_body,
                )
                # 4xx 是请求参数、鉴权或资源状态问题，重试不会改变结果。
                if status_code is not None and 400 <= status_code < 500:
                    raise OpenClawAgentLifecycleError(
                        f'{exc}: {response_body}'
                    ) from exc
                error = OpenClawAgentLifecycleError(
                    f'{exc}: {response_body}'
                )
            except (requests.RequestException, ValueError, OpenClawAgentLifecycleError) as exc:
                error = exc
                logger.warning(
                    '【OpenClaw外部文件】用户文件修改失败 openclaw_external_file_operation_failed operation_route=%s user_id=%s '
                    'gateway_id=%s agent_id=%s operation_id=%s attempt=%s error=%s',
                    route, user.id, gateway.id, agent_id, operation_id, attempt, exc,
                )
        raise OpenClawAgentLifecycleError(str(error)) from error

    @classmethod
    def _get_config_service_token(cls):
        """读取配置服务令牌，避免与 OpenClaw 对话令牌混用。"""
        token = ZZEnergyConfig.objects.filter(
            config_key=cls.CONFIG_SERVICE_TOKEN_KEY,
            is_enabled=True,
            is_deleted=False,
        ).values_list('config_value', flat=True).first()
        if not token or not str(token).strip():
            raise OpenClawAgentLifecycleError(
                'OpenClaw 配置服务令牌未配置：openclaw_config_service_token'
            )
        return str(token).strip()



class OpenClawAgentLifecycleService:
    """业务层：串行调度、数据库状态变更和外部接口编排。"""

    ACTIVE_WINDOW_MINUTES = 10
    INACTIVE_DAYS = 60
    AGENT_PREFIX = 'openclaw/guihua'

    @staticmethod
    def _log_status_transition(user_id, from_status, to_status, *, agent_id='', operation='', gateway_id=None):
        """记录真实生命周期状态变化，供 Live E2E 和线上故障追踪共同使用。"""
        logger.info(
            '【OpenClaw生命周期】用户 Agent 状态变更 openclaw_lifecycle_status_transition user_id=%s from_status=%s to_status=%s '
            'agent_id=%s operation=%s gateway_id=%s',
            user_id, from_status, to_status, agent_id, operation, gateway_id,
        )

    @classmethod
    def get_agent_for_message_with_provision_state(cls, user: ZZUser) -> tuple[str, str, bool]:
        """返回可用 Agent，并标识本次是否刚为新用户完成 ensure。"""
        user = ZZUser.objects.get(pk=user.pk)
        status = user.openclaw_agent_status
        logger.info(
            '【OpenClaw生命周期】收到 Agent 分配请求 openclaw_agent_assignment_requested user_id=%s agent_status=%s agent_id=%s',
            user.id, status, user.openclaw_agent_id,
        )
        if status == ZZUser.OpenClawAgentStatus.ACTIVE:
            cls._ensure_active_gateway_relation(user)
            cls._touch_active_relation(user.id)
            gateway_url = get_openclaw_gateway_url_for_user(user.id)
            logger.info(
                '【OpenClaw生命周期】复用已有 Agent openclaw_agent_assignment_reused user_id=%s agent_id=%s gateway_url=%s',
                user.id, user.openclaw_agent_id, gateway_url,
            )
            return user.openclaw_agent_id, gateway_url, False
        if status in (
                ZZUser.OpenClawAgentStatus.UNASSIGNED,
                ZZUser.OpenClawAgentStatus.RECYCLED,
        ):
            agent_id, gateway_url = cls._provision_new_user(user)
            return agent_id, gateway_url, True
        raise OpenClawAgentLifecycleError('OpenClaw Agent 正在处理中，请稍后重试')

    @classmethod
    def _provision_new_user(cls, user):
        relation, user, previous_status = cls._reserve_relation(user)
        operation = cls._create_operation(user, relation, 'provision')
        try:
            OpenClawAgentLifecycleClient.provision(
                relation.gateway, user, relation.agent_id, operation.id, operation.idempotency_key,
            )
        except OpenClawAgentLifecycleError as exc:
            cls._finish_failed_operation(operation, exc)
            cls._cancel_reservation(user.id, relation.id, previous_status)
            raise
        return cls._activate_reservation(user.id, relation.id, operation)

    @classmethod
    def _reserve_relation(cls, user):
        with cls._allocation_lock(
                user_id=user.id,
                operation='provision',
        ):
            with transaction.atomic():
                user = ZZUser.objects.select_for_update().get(pk=user.pk)
                previous_status = user.openclaw_agent_status
                if previous_status not in (
                        ZZUser.OpenClawAgentStatus.UNASSIGNED,
                        ZZUser.OpenClawAgentStatus.RECYCLED,
                ):
                    raise OpenClawAgentLifecycleError('用户 Agent 状态已变化，请重新请求')
                gateway = cls._select_gateway()
                agent_id = cls._get_smallest_free_agent_id(gateway)
                user.openclaw_agent_id = agent_id
                user.openclaw_agent_status = ZZUser.OpenClawAgentStatus.ALLOCATING
                user.save(update_fields=['openclaw_agent_id', 'openclaw_agent_status'])
                relation = ZZProOpenclawGatewayAgent.objects.create(
                    gateway=gateway, user=user, agent_id=agent_id,
                )
                sync_gateway_load_snapshots(
                    user_id=user.id,
                    operation='provision_reserve',
                )
                cls._log_status_transition(
                    user.id, previous_status, user.openclaw_agent_status,
                    agent_id=agent_id,
                    operation='provision', gateway_id=gateway.id,
                )
                return relation, user, previous_status

    @classmethod
    def _activate_reservation(cls, user_id, relation_id, operation):
        with cls._allocation_lock(user_id=user_id, operation='activate'):
            with transaction.atomic():
                now = timezone.now()
                relation = ZZProOpenclawGatewayAgent.objects.select_related('gateway').get(pk=relation_id)
                relation.last_message_time = now
                relation.save(update_fields=['last_message_time'])
                ZZUser.objects.filter(pk=user_id).update(
                    openclaw_agent_status=ZZUser.OpenClawAgentStatus.ACTIVE,
                )
                cls._log_status_transition(
                    user_id,
                    ZZUser.OpenClawAgentStatus.ALLOCATING,
                    ZZUser.OpenClawAgentStatus.ACTIVE,
                    agent_id=relation.agent_id, operation=operation.operation, gateway_id=relation.gateway_id,
                )
                cls._finish_operation(operation)
                sync_gateway_load_snapshots(
                    now=now,
                    user_id=user_id,
                    operation=f'{operation.operation}_activate',
                )
                if operation.operation == ZZProOpenclawAgentOperation.Operation.PROVISION:
                    transaction.on_commit(cls._dispatch_capacity_evaluation)
                return relation.agent_id, relation.gateway.base_url.rstrip('/')

    @staticmethod
    def _dispatch_capacity_evaluation():
        """首次分配提交后异步评估容量，避免影响当前聊天请求。"""
        from zhizhou_pro.tasks.openclaw_capacity_task import evaluate_openclaw_capacity
        evaluate_openclaw_capacity.delay()

    @classmethod
    def _cancel_reservation(cls, user_id, relation_id, previous_status):
        with cls._allocation_lock(
                user_id=user_id,
                operation='provision_cancel',
        ):
            with transaction.atomic():
                ZZProOpenclawGatewayAgent.objects.filter(pk=relation_id).update(is_deleted=True)
                values = {
                    'openclaw_agent_status': previous_status,
                    'openclaw_agent_id': '',
                }
                ZZUser.objects.filter(pk=user_id).update(**values)
                cls._log_status_transition(
                    user_id,
                    ZZUser.OpenClawAgentStatus.ALLOCATING,
                    values['openclaw_agent_status'],
                    operation='provision_failed',
                )
                sync_gateway_load_snapshots(
                    user_id=user_id,
                    operation='provision_cancel',
                )

    @classmethod
    def _touch_active_relation(cls, user_id):
        now = timezone.now()
        updated = ZZProOpenclawGatewayAgent.objects.filter(
            user_id=user_id, is_deleted=False,
        ).update(last_message_time=now)
        if not updated:
            raise OpenClawGatewayConfigurationError('用户没有有效的 OpenClaw 网关关系')
        sync_gateway_load_snapshots(
            now=now,
            user_id=user_id,
            operation='message_activity_update',
        )

    @classmethod
    def _ensure_active_gateway_relation(cls, user):
        """为历史 active 用户补建缺失的 Agent 网关路由关系。"""
        with cls._allocation_lock(user_id=user.id, operation='repair_gateway_relation'):
            with transaction.atomic():
                user = ZZUser.objects.select_for_update().get(pk=user.pk)
                if user.openclaw_agent_status != ZZUser.OpenClawAgentStatus.ACTIVE:
                    raise OpenClawAgentLifecycleError('用户 Agent 状态已变化，请重新请求')
                agent_id = (user.openclaw_agent_id or '').strip()
                if not agent_id:
                    raise OpenClawGatewayConfigurationError('active 用户缺少 OpenClaw Agent ID')
                if ZZProOpenclawGatewayAgent.objects.filter(
                        user_id=user.id,
                        agent_id=agent_id,
                        is_deleted=False,
                ).exists():
                    return

                gateway = cls._get_gateway_for_agent_id(agent_id)
                if ZZProOpenclawGatewayAgent.objects.filter(
                        agent_id=agent_id,
                        is_deleted=False,
                ).exclude(user_id=user.id).exists():
                    raise OpenClawGatewayConfigurationError(
                        f'OpenClaw Agent 已绑定其他用户: {agent_id}'
                    )
                ZZProOpenclawGatewayAgent.objects.create(
                    gateway=gateway,
                    user=user,
                    agent_id=agent_id,
                )
                sync_gateway_load_snapshots(
                    user_id=user.id,
                    operation='repair_gateway_relation',
                )
                logger.info(
                    '【OpenClaw生命周期】已补建 active 用户 Agent 网关关系 '
                    'openclaw_gateway_relation_repaired user_id=%s agent_id=%s gateway_id=%s',
                    user.id, agent_id, gateway.id,
                )

    @classmethod
    def _get_gateway_for_agent_id(cls, agent_id):
        """按 Agent 编号所在的网关编号段返回可用网关。"""
        capacity = int(settings.OPENCLAW_AGENT_NUM_PER_GATEWAY)
        if capacity <= 0:
            raise OpenClawGatewayConfigurationError(
                'OPENCLAW_AGENT_NUM_PER_GATEWAY 必须大于 0'
            )
        match = re.fullmatch(rf'{re.escape(cls.AGENT_PREFIX)}(\d+)', agent_id)
        if not match:
            raise OpenClawGatewayConfigurationError(
                f'OpenClaw Agent ID 格式不合法: {agent_id!r}'
            )
        agent_number = int(match.group(1))
        if agent_number < 1:
            raise OpenClawGatewayConfigurationError(
                f'OpenClaw Agent ID 编号必须大于 0: {agent_id!r}'
            )
        gateway_index = (agent_number - 1) // capacity
        gateways = list(ZZProOpenclawGateway.objects.select_for_update().filter(
            is_deleted=False,
            is_enabled=True,
        ).order_by('id'))
        try:
            return gateways[gateway_index]
        except IndexError as exc:
            raise OpenClawGatewayConfigurationError(
                f'OpenClaw Agent ID 不在已启用网关编号范围内: {agent_id!r}'
            ) from exc

    @classmethod
    def _select_gateway(cls):
        capacity = int(settings.OPENCLAW_AGENT_NUM_PER_GATEWAY)
        loads = get_gateway_loads()
        gateways = list(ZZProOpenclawGateway.objects.select_for_update().filter(
            is_deleted=False,
            is_enabled=True,
        ).order_by('id'))
        candidates = [
            gateway for gateway in gateways
            if loads.get(gateway.id, {}).get('occupied_count', 0) < capacity
        ]
        if not candidates:
            raise OpenClawAgentLifecycleError('OpenClaw 网关容量已满')
        return min(
            candidates,
            key=lambda gateway: (
                # 在途绑定也计入调度负载。
                loads[gateway.id]['active_count'] + loads[gateway.id].get('pending_count', 0),
                loads[gateway.id]['occupied_count'],
                gateway.id,
            ),
        )

    @classmethod
    def _get_smallest_free_agent_id(cls, gateway):
        """返回目标网关编号段内最小的未绑定预置 Agent ID。"""
        capacity = int(settings.OPENCLAW_AGENT_NUM_PER_GATEWAY)
        gateway_ids = list(ZZProOpenclawGateway.objects.filter(
            is_deleted=False, is_enabled=True,
        ).order_by('id').values_list('id', flat=True))
        try:
            gateway_index = gateway_ids.index(gateway.id)
        except ValueError as exc:
            raise OpenClawGatewayConfigurationError('目标 OpenClaw 网关不可用') from exc
        used_ids = set(ZZProOpenclawGatewayAgent.objects.filter(
            gateway_id=gateway.id, is_deleted=False,
        ).values_list('agent_id', flat=True))
        start = gateway_index * capacity + 1
        for number in range(start, start + capacity):
            agent_id = f'{cls.AGENT_PREFIX}{number}'
            if agent_id not in used_ids:
                return agent_id
        raise OpenClawAgentLifecycleError('当前 OpenClaw 网关 Agent 编号段已满')

    @staticmethod
    def _create_operation(user, relation, operation):
        result = ZZProOpenclawAgentOperation.objects.create(
            user=user,
            gateway=relation.gateway,
            agent_id=relation.agent_id,
            operation=operation,
            status=ZZProOpenclawAgentOperation.Status.PENDING,
            idempotency_key=str(uuid.uuid4()),
        )
        logger.info(
            '【OpenClaw生命周期】Agent 操作记录已创建 openclaw_agent_operation_created operation_id=%s user_id=%s gateway_id=%s '
            'agent_id=%s operation=%s status=%s',
            result.id, user.id, relation.gateway_id, relation.agent_id,
            operation, result.status,
        )
        return result

    @staticmethod
    def _finish_operation(operation, retry_count=0):
        operation.status = ZZProOpenclawAgentOperation.Status.SUCCESS
        operation.retry_count = retry_count
        operation.save(update_fields=['status', 'retry_count'])
        logger.info(
            '【OpenClaw生命周期】Agent 操作已成功完成 openclaw_agent_operation_finished operation_id=%s user_id=%s operation=%s '
            'status=%s retry_count=%s',
            operation.id, operation.user_id, operation.operation,
            operation.status, retry_count,
        )

    @staticmethod
    def _finish_failed_operation(operation, error, retry_count=None):
        operation.status = ZZProOpenclawAgentOperation.Status.FAILED
        operation.retry_count = (
            OpenClawAgentLifecycleClient.RETRY_TIMES - 1
            if retry_count is None else retry_count
        )
        operation.error_message = str(error)
        operation.save(update_fields=['status', 'retry_count', 'error_message'])
        logger.warning(
            '【OpenClaw生命周期】Agent 操作失败 openclaw_agent_operation_failed operation_id=%s user_id=%s operation=%s '
            'status=%s retry_count=%s error=%s',
            operation.id, operation.user_id, operation.operation,
            operation.status, operation.retry_count, error,
        )

    @staticmethod
    @contextmanager
    def _allocation_lock(*, user_id='unknown', operation='unknown'):
        """跨进程串行化分配和恢复，避免重复选择同一资源。"""
        queued_at = time.monotonic()
        log_prefix = f'【OpenClaw分配队列 用户ID={user_id} 操作={operation}】'
        logger.info(
            '%s开始排队等待锁 openclaw_allocation_queue_wait lock_name=openclaw_agent_allocation',
            log_prefix,
        )
        with connection.cursor() as cursor:
            cursor.execute('SELECT GET_LOCK(%s, %s)', ['openclaw_agent_allocation', 10])
            acquired = cursor.fetchone()[0] == 1
        if not acquired:
            logger.warning(
                '%s等待锁超时 openclaw_allocation_queue_timeout lock_name=openclaw_agent_allocation',
                log_prefix,
            )
            raise OpenClawAgentLifecycleError('OpenClaw Agent 分配繁忙，请稍后重试')
        logger.info(
            '%s已获得锁 openclaw_allocation_queue_acquired '
            'lock_name=openclaw_agent_allocation wait_seconds=%.3f',
            log_prefix, time.monotonic() - queued_at,
        )
        try:
            yield
        finally:
            with connection.cursor() as cursor:
                cursor.execute('SELECT RELEASE_LOCK(%s)', ['openclaw_agent_allocation'])
            logger.info(
                '%s已释放锁 openclaw_allocation_queue_released lock_name=openclaw_agent_allocation',
                log_prefix,
            )
