import json
import logging
import time
import uuid
from threading import Event, Timer
from typing import Generator

import requests
from django.conf import settings
from django.utils import timezone

from app.core.utils.stream_latex_tagger import StreamLatexTagger
from app.libs.ding_robot import DINGTALK_IMAGE_PLACEHOLDER, send_dingtalk_message_by_env2
from django_ext.utils.date_utils import now_str
from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.models import ZZMessage, ZZAgentQA, ZZEnergySceneModeConfig
from zhizhou_pro.stream_services.stop_flag import StopFlagManager
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.openclaw_agent_lifecycle_service import OpenClawAgentLifecycleService

logger = logging.getLogger(__name__)

OPENCLAW_FIRST_RESPONSE_ALERT_SECONDS = 60
OPENCLAW_RESPONSE_ALERT_MOBILES = ['18351173659']
OPENCLAW_TEST_AGENT_OWNER_MAP = {
    'guihua1': '郭青青',
    'guihua3': '纪玲',
    'guihua4': '窦老师',
    'guihua6': '齐老师/费再骏',
    'guihua7': '商老师',
    'guihua9': '徐维亮',
    'guihua11': '高余鹏',
    'guihua12': '汪茹梦',
    'guihua15': '纳兰',
}
OPENCLAW_PRODUCT_AGENT_OWNER_MAP = {
    'guihua2': '高余鹏',
    'guihua6': '汪茹梦',
    'guihua11': '纪玲',
    'guihua51': '商老师',
    'guihua57': '徐维亮',
    'guihua61': '纳兰',
    'guihua66': '费再骏',
    'guihua68': '齐老师',
    'guihua85': '窦老师',
    'guihua90': '郭青青',
}


def format_openclaw_agent_id(agent_model: str) -> str:
    agent_model = str(agent_model or '').strip()
    if not agent_model:
        return '-'
    agent_key = agent_model.rsplit('/', 1)[-1]
    owner_map = (
        OPENCLAW_PRODUCT_AGENT_OWNER_MAP
        if settings.ENVIRONMENT == settings.ENV_PRODUCT
        else OPENCLAW_TEST_AGENT_OWNER_MAP
    )
    owner = owner_map.get(agent_key)
    return f'{agent_model}（{owner}）' if owner else agent_model


class OpenClawChatStream:
    """
    调用 OpenClaw 第三方接口（兼容 OpenAI Chat Completions SSE 格式），
    自行构建历史对话上下文，将流式结果转换为项目内统一的 SSE 事件输出。
    """

    def __init__(self, message: ZZMessage, qa_record: ZZAgentQA):
        self.message = message
        self.qa_record = qa_record
        self.conversation = message.conversation
        self.agent_task = qa_record.agent_task

        self._answer_content = ''
        self._usage_info = None
        self._actual_model_provider = ''
        self._actual_model_id = ''

        self._token_exceed = False
        self._token_exceed_tips = ''

        self._extract_info_task_id: int | None = None

        self._latex_tagger = StreamLatexTagger()
        self._first_response_event = Event()
        self._first_response_timer: Timer | None = None
        self._openclaw_request_started_at: float | None = None
        # 是否已向客户端吐出正文；缓冲期内前端仍显示思考中，此时暂停应落「用户已暂停」
        self._client_seen_answer = False
        self._upstream_resp: requests.Response | None = None

    def generate(self) -> Generator:
        logger.info(
            '【考研规划OpenClaw】开始处理对话 openclaw_chat_generate_start user_id=%s conversation_id=%s message_id=%s task_id=%s',
            self.message.user_id, self.conversation.conversation_no,
            self.message.message_no, self.agent_task.id,
        )
        try:
            yield from self._stream_openclaw()
        except Exception as e:
            logger.exception(f'openclaw_stream_err: {e}')
            self._process_error(str(e))
            yield self._get_message_end_chunk(
                message_status='error',
                tips=settings.LLM_NETWORK_ERROR_ANSWER,
            )

    def _build_input(self) -> str | list[dict]:
        """构建 OpenClaw Responses API 输入，保留文字并透传当前消息图片。"""
        current_query = self.message.query or ''
        if self.message.image_text:
            current_query = f"{current_query}\n[图片内容]{self.message.image_text}"

        # 使用openclaw自身的时间戳功能
#         date_prompt_str = f'''## 当前日期和时间
# 时区：Asia/Shanghai
# 当前时间{now_str()}'''
#         current_query = f'{date_prompt_str}\n\n{current_query}'
        image_urls = [
            url.strip()
            for url in (getattr(self.message, 'file_objs_list', None) or [])
            if isinstance(url, str) and url.strip()
        ]
        if not image_urls:
            return current_query

        content = []
        if current_query.strip():
            content.append({
                'type': 'input_text',
                'text': current_query,
            })
        content.extend({
            'type': 'input_image',
            'source': {
                'type': 'url',
                'url': url,
            },
        } for url in image_urls)
        return [{
            'type': 'message',
            'role': 'user',
            'content': content,
        }]

    _BUFFER_WAIT_SECONDS = 30  # 开始输出内容前的最小等待秒数

    def _stream_openclaw(self) -> Generator:
        input_data = self._build_input()

        user = self.message.user
        mode_config = EnergyService.get_config(
            ZZEnergySceneModeConfig.Feature.OPENCLAW_GUIHUA_CHAT, self.agent_task.mode
        )

        self._actual_model_provider = mode_config.model_provider
        self._actual_model_id = mode_config.model_id

        # 用户首次进入时分配一个空闲 agent；后续请求始终复用该绑定，
        # 避免同一用户的会话被路由到 OpenClaw 的 main/default agent。
        user_agent_id, gateway_url, just_provisioned = (
            OpenClawAgentLifecycleService.get_agent_for_message_with_provision_state(user)
        )
        logger.info(
            '【考研规划OpenClaw】用户 Agent 已就绪 openclaw_chat_agent_ready user_id=%s conversation_id=%s message_id=%s '
            'task_id=%s agent_id=%s gateway_url=%s user_agent_status=%s',
            user.id, self.conversation.conversation_no, self.message.message_no,
            self.agent_task.id, user_agent_id, gateway_url, user.openclaw_agent_status,
        )

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.OPENCLAW_TOKEN}",
        }
        # openclaw_open_api使用默认配置模型；站内调用显式指定场景模型。
        # if user.from_type != 'openclaw_open_api':
        #     headers['x-openclaw-model'] = get_openclaw_use_model(mode_config)

        user_id = self.message.user_id
        response_user_id = f'user_{user_id}_{self.message.conversation.conversation_no}'
        payload = {
            # payload 的 model 决定使用哪个 agent，必须沿用用户已绑定的 agent。
            "model": user_agent_id,
            "input": input_data,
            "stream": True,
            "user": response_user_id,
        }

        self._openclaw_request_started_at = time.monotonic()
        if just_provisioned:
            # ensure 已在 /v1/models 确认 Agent 可见；新 Agent 的 responses
            # 路由表仍可能短暂滞后，因此首次请求前固定等待一次，不做重试。
            logger.info(
                '【考研规划OpenClaw】新用户 Agent 完成 ensure，首次回答请求前等待路由同步 '
                'openclaw_chat_new_agent_response_delay user_id=%s conversation_id=%s '
                'message_id=%s task_id=%s agent_id=%s delay_seconds=1',
                user.id, self.conversation.conversation_no, self.message.message_no,
                self.agent_task.id, user_agent_id,
            )
            time.sleep(1)
        logger.info(
            'openclaw_request_start agent_id=%s user_id=%s conversation_id=%s message_id=%s time=%s',
            user_agent_id,
            getattr(user, 'unique_id', '') or self.message.user_id or '',
            self.conversation.conversation_no,
            self.message.message_no,
            now_str(),
        )
        self._start_first_response_timer(user_agent_id)
        buffered_chunks = []
        buffer_flushed = False
        buffer_deadline = time.monotonic() + self._BUFFER_WAIT_SECONDS
        try:
            resp = requests.post(
                f"{gateway_url}/v1/responses",
                headers=headers,
                json=payload,
                stream=True,
                timeout=300,
            )
            self._upstream_resp = resp
            if not resp.ok:
                # requests.raise_for_status() 不会携带响应体；保留网关返回的错误详情，
                # 以便区分 Agent 未就绪、并发限制和请求参数校验失败等 4xx 情况。
                logger.warning(
                    '【考研规划OpenClaw】外部回答服务拒绝请求 '
                    'openclaw_chat_upstream_rejected user_id=%s conversation_id=%s '
                    'message_id=%s task_id=%s agent_id=%s gateway_url=%s '
                    'status_code=%s response=%s',
                    user.id, self.conversation.conversation_no, self.message.message_no,
                    self.agent_task.id, user_agent_id, gateway_url, resp.status_code,
                    (resp.text or '')[:4000],
                )
            resp.raise_for_status()
            logger.info(
                '【考研规划OpenClaw】已连接外部回答服务 openclaw_chat_upstream_connected user_id=%s conversation_id=%s '
                'message_id=%s task_id=%s agent_id=%s status_code=%s',
                user.id, self.conversation.conversation_no, self.message.message_no,
                self.agent_task.id, user_agent_id, resp.status_code,
            )

            for line in resp.iter_lines(decode_unicode=True):
                # 流式中止检查
                if StopFlagManager.check_is_stopped(self.message.message_no):
                    self._process_stop()
                    yield self._get_message_end_chunk(message_status='stopped')
                    return

                if not line:
                    continue

                # SSE 格式: "event: <type>" 行跳过，只处理 "data: <json>" 行
                if line.startswith("event: "):
                    continue
                if not line.startswith("data: "):
                    continue

                payload_str = line[len("data: "):]
                if payload_str.strip() == "[DONE]":
                    break

                try:
                    chunk = json.loads(payload_str)
                except json.JSONDecodeError:
                    logger.warning(f'openclaw chunk json decode error: {payload_str}')
                    continue

                event_type = chunk.get("type", "")

                # 文本增量
                if event_type == "response.output_text.delta":
                    content = chunk.get("delta", "")
                    if content:
                        self._mark_first_response_received()
                        self._answer_content += content
                        for seg in self._latex_tagger.feed(content):
                            sse_chunk = self._get_message_chunk(seg["content"], message_style=seg["message_style"])
                            if not buffer_flushed:
                                buffered_chunks.append(sse_chunk)
                                if time.monotonic() >= buffer_deadline:
                                    for c in buffered_chunks:
                                        time.sleep(0.01)
                                        yield c
                                    buffered_chunks = []
                                    buffer_flushed = True
                                    self._client_seen_answer = True
                            else:
                                yield sse_chunk
                                self._client_seen_answer = True

                # 完成事件，提取 usage
                elif event_type == "response.completed":
                    response_data = chunk.get("response", {})
                    self._usage_info = response_data.get("usage")
                    logger.info(
                        '【考研规划OpenClaw】外部回答服务已完成 openclaw_chat_upstream_completed user_id=%s conversation_id=%s '
                        'message_id=%s task_id=%s usage=%s',
                        user.id, self.conversation.conversation_no,
                        self.message.message_no, self.agent_task.id, self._usage_info,
                    )
        finally:
            self._cancel_first_response_timer()

        # 上游已结束但仍可能处在前端缓冲期：若用户已暂停，勿再把缓冲正文吐给前端/按正常完成落库
        if StopFlagManager.check_is_stopped(self.message.message_no):
            self._process_stop()
            yield self._get_message_end_chunk(message_status='stopped')
            return

        # 正常结束：刷新 LaTeX tagger 缓冲
        for seg in self._latex_tagger.flush():
            sse_chunk = self._get_message_chunk(
                seg["content"], message_style=seg["message_style"]
            )
            if not buffer_flushed:
                buffered_chunks.append(sse_chunk)
            else:
                yield sse_chunk
                self._client_seen_answer = True

        if not buffer_flushed:
            remaining = buffer_deadline - time.monotonic()
            # 缓冲等待期间轮询停标，避免「页面已停、库仍完整回答」
            deadline = time.monotonic() + max(0.0, remaining)
            while time.monotonic() < deadline:
                if StopFlagManager.check_is_stopped(self.message.message_no):
                    self._process_stop()
                    yield self._get_message_end_chunk(message_status='stopped')
                    return
                time.sleep(0.2)
            if StopFlagManager.check_is_stopped(self.message.message_no):
                self._process_stop()
                yield self._get_message_end_chunk(message_status='stopped')
                return
            for c in buffered_chunks:
                time.sleep(0.01)
                yield c
            if buffered_chunks:
                self._client_seen_answer = True

        self._process_end()
        yield self._get_message_end_chunk(
            message_status='token_exceed' if self._token_exceed else 'normal',
            tips=self._token_exceed_tips if self._token_exceed else '',
        )

    def _start_first_response_timer(self, agent_model: str) -> None:
        self._first_response_event.clear()
        timer = Timer(
            OPENCLAW_FIRST_RESPONSE_ALERT_SECONDS,
            self._send_first_response_timeout_alert,
            args=(agent_model,),
        )
        timer.daemon = True
        self._first_response_timer = timer
        timer.start()

    def _mark_first_response_received(self) -> None:
        if not self._first_response_event.is_set():
            self._first_response_event.set()
            elapsed = (
                time.monotonic() - self._openclaw_request_started_at
                if self._openclaw_request_started_at is not None
                else 0
            )
            logger.info(
                '🚀🚀🚀🚀openclaw_first_response_received elapsed=%.3fs conversation_id=%s message_id=%s time=%s',
                elapsed,
                self.conversation.conversation_no,
                self.message.message_no,
                now_str(),
            )
        self._cancel_first_response_timer()

    def _cancel_first_response_timer(self) -> None:
        timer = self._first_response_timer
        if timer is not None:
            timer.cancel()
            self._first_response_timer = None

    def _send_first_response_timeout_alert(self, agent_model: str) -> None:
        if self._first_response_event.is_set():
            return
        try:
            user = self.message.user
            user_id = getattr(user, 'unique_id', '') or self.message.user_id or ''
            msg = (
                f"⚠️openclaw响应时间已达{OPENCLAW_FIRST_RESPONSE_ALERT_SECONDS}s未返回内容\n"
                f"Agent_id：{format_openclaw_agent_id(agent_model)}\n"
                f"用户id：{user_id}\n"
                f"会话Id：{self.conversation.conversation_no}\n"
                f"消息id：{self.message.message_no}\n"
                f"发生时间：{now_str()}\n"
                f"提问内容：{self.message.query or ''}\n"
                f"{DINGTALK_IMAGE_PLACEHOLDER}"
            )
            send_dingtalk_message_by_env2(
                msg,
                at_all=False,
                at_mobiles=OPENCLAW_RESPONSE_ALERT_MOBILES,
                image_urls=self.message.file_objs_list,
            )
        except Exception as e:
            logger.exception(
                'openclaw_first_response_timeout_alert_failed message_no=%s err=%s',
                self.message.message_no,
                e,
            )

    def _process_end(self):
        self.message.refresh_from_db(fields=['status'])
        is_replaced = self.message.status == 'replaced'

        now = timezone.now()
        # Responses API usage 字段: input_tokens / output_tokens
        usage = self._usage_info or {}
        input_tokens = usage.get('input_tokens', 0)
        output_tokens = usage.get('output_tokens', 0)
        total_tokens = input_tokens + output_tokens
        model_provider = self._actual_model_provider
        agent_model = self._actual_model_id

        self.qa_record.status = 'normal'
        self.qa_record.answer = self._answer_content
        self.qa_record.save()

        self.agent_task.status = 'normal'
        self.agent_task.finished_time = now
        self.agent_task.message_tokens = input_tokens
        self.agent_task.answer_tokens = output_tokens
        self.agent_task.total_tokens = total_tokens
        self.agent_task.response_latency = (now - self.qa_record.add_time).total_seconds()
        self.agent_task.model_provider = model_provider
        self.agent_task.model_id = agent_model
        self.agent_task.save()

        if not self.message.answer_id:
            self.message.answer_id = str(uuid.uuid4())
        if not is_replaced:
            self.message.status = 'normal'
        self.message.answer = self._answer_content
        self.message.message_tokens = input_tokens
        self.message.answer_tokens = output_tokens
        self.message.total_tokens = total_tokens
        self.message.response_latency = (now - self.message.add_time).total_seconds()
        self.message.model_provider = model_provider
        self.message.model_id = agent_model
        # 只用 update_fields，避免全量 save 覆盖异步恶意扫描回写的字段
        self.message.save(update_fields=[
            'answer_id', 'status', 'answer',
            'message_tokens', 'answer_tokens', 'total_tokens', 'response_latency',
            'model_provider', 'model_id',
        ])

        # 小程序端暂时不计费；Open API 用户由 charge_model 内部跳过。
        stored_scene = self.message.scene or self.conversation.scene
        scene_subtype = EnergyService.resolve_message_scene_subtype(self.message)
        EnergyService.charge_model(
            user=self.message.user,
            feature_code=ZZEnergySceneModeConfig.Feature.OPENCLAW_GUIHUA_CHAT,
            mode=self.agent_task.mode,
            model_provider=model_provider,
            model_id=agent_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            scene=stored_scene,
            billing_scene=EnergyService.resolve_guihua_billing_scene(
                self.message, stored_scene,
            ),
            platform=self.conversation.platform,
            source_type='agent_task',
            source_id=str(self.agent_task.id),
            scene_subtype=scene_subtype,
            idempotency_key=f'planning:{self.agent_task.id}',
        )

        # 会话结束后检查 token 是否超限
        if not is_replaced:
            from zhizhou_pro.services.zhizhou_pro_invoke_service import check_openclaw_conversation_token_exceed
            if check_openclaw_conversation_token_exceed(self.conversation):
                self._mark_token_exceed()
            else:
                # token 未超限，确保 conversation 状态恢复 not_start（如重试场景）
                if self.conversation.status == 'token_exceed':
                    self.conversation.status = 'not_start'
                    self.conversation.save(update_fields=['status'])

        self._extract_info_task_id = self._trigger_profile_extract_on_message_end()
        logger.info(
            '【考研规划OpenClaw】回答已落库，状态已更新 openclaw_chat_persisted user_id=%s conversation_id=%s message_id=%s '
            'task_id=%s message_status=%s task_status=%s qa_status=%s token_exceed=%s '
            'extract_info_task_id=%s',
            self.message.user_id, self.conversation.conversation_no, self.message.message_no,
            self.agent_task.id, self.message.status, self.agent_task.status,
            self.qa_record.status, self._token_exceed, self._extract_info_task_id,
        )

    def _trigger_profile_extract_on_message_end(self) -> int | None:
        # 站内调用才触发规划信息提取，openclaw_open_api不触发。
        if self.message.user.from_type == 'openclaw_open_api':
            logger.info(
                'skip_planning_profile_extract_for_open_api message_no=%s',
                self.message.message_no,
            )
            return None

        try:
            from zhizhou_pro.services.planning_profile_extract_schedule_service import (
                maybe_trigger_planning_profile_extract_on_message_end,
            )

            if self.message.user_id and self.message.message_no:
                return maybe_trigger_planning_profile_extract_on_message_end(
                    self.message.user_id,
                    self.message.message_no,
                )
        except Exception as e:
            logger.exception(
                'trigger_profile_extract_on_message_end_failed message_no=%s err=%s',
                self.message.message_no,
                e,
            )
        return None

    def _mark_token_exceed(self):
        """会话结束后 token 超限，标记当前消息状态并通知"""
        platform = getattr(self.conversation, 'platform', None)
        token_exceed_error = '考研规划 Agent 会话 token 已达上限，请清空会话继续互动~'

        self.message.status = 'token_exceed'
        self.message.error_msg = token_exceed_error
        self.message.save(update_fields=['status', 'error_msg'])

        self.conversation.status = 'token_exceed'
        self.conversation.save(update_fields=['status'])

        self._token_exceed = True
        self._token_exceed_tips = token_exceed_error

        if platform == ClientPlatform.MP:
            alert_title = '⚠️【小程序】考研规划对话Token超限'
        else:
            alert_title = '⚠️【知舟CoLearn】考研规划对话Token超限'
        send_dingtalk_message_by_env2(
            f'{alert_title}\n'
            f'用户id: {getattr(self.message.user, "unique_id", "unknown")}\n'
            f'任务id: {self.agent_task.id}\n'
            f'会话id: {self.conversation.conversation_no}\n'
            f'消息id: {self.message.message_no}',
            at_all=False,
            image_urls=self.message.file_objs_list,
        )

    def _close_upstream(self) -> None:
        """掐断对 OpenClaw 的流式连接，尽量停止继续拉取/占用上游。"""
        resp = self._upstream_resp
        self._upstream_resp = None
        if resp is None:
            return
        try:
            resp.close()
        except Exception:
            logger.exception(
                'openclaw_upstream_close_failed message_no=%s',
                self.message.message_no,
            )

    def _process_stop(self):
        self._close_upstream()
        self.message.refresh_from_db(fields=['status'])
        is_replaced = self.message.status == 'replaced'

        # 前端尚未吐字（含 30s 缓冲期内）：统一存「用户已暂停」，即使上游已生成正文
        if not self._client_seen_answer:
            answer_content = '用户已暂停'
        else:
            answer_content = (self._answer_content or '').strip() or '用户已暂停'

        self.qa_record.status = 'normal'
        self.qa_record.is_stopped = True
        self.qa_record.answer = answer_content
        self.qa_record.save()

        self.agent_task.status = 'normal'
        self.agent_task.save()

        if not is_replaced:
            self.message.status = 'normal'
        self.message.is_stopped = True
        self.message.stopped_by = 'user-manual'
        self.message.answer = answer_content
        # 只用 update_fields，避免全量 save 覆盖异步恶意扫描回写的字段
        self.message.save(update_fields=[
            'status', 'is_stopped', 'stopped_by', 'answer',
        ])
        logger.info(
            '【考研规划OpenClaw】消息已被用户停止 openclaw_chat_stopped user_id=%s conversation_id=%s message_id=%s '
            'task_id=%s message_status=%s client_seen_answer=%s answer_len=%s',
            self.message.user_id, self.conversation.conversation_no,
            self.message.message_no, self.agent_task.id, self.message.status,
            self._client_seen_answer, len(answer_content),
        )

    def _process_error(self, error_msg: str):
        error_answer = settings.LLM_NETWORK_ERROR_ANSWER

        self.qa_record.status = 'error'
        self.qa_record.error_msg = error_msg
        self.qa_record.answer = error_answer
        self.qa_record.save(update_fields=['status', 'error_msg', 'answer'])

        self.agent_task.status = 'error'
        self.agent_task.error_msg = error_msg
        self.agent_task.finished_time = timezone.now()
        self.agent_task.save(update_fields=['status', 'error_msg', 'finished_time'])

        self.message.status = 'error'
        self.message.error_msg = error_msg
        self.message.answer = error_answer
        self.message.save(update_fields=['status', 'error_msg', 'answer'])
        logger.error(
            '【考研规划OpenClaw】消息处理失败 openclaw_chat_failed user_id=%s conversation_id=%s message_id=%s '
            'task_id=%s message_status=%s error=%s',
            self.message.user_id, self.conversation.conversation_no,
            self.message.message_no, self.agent_task.id, self.message.status, error_msg,
        )
        platform = getattr(self.message.conversation, 'platform', None)
        if platform == ClientPlatform.MP:
            alert_title = '❌【小程序】小程序OpenClaw对话异常'
        else:
            alert_title = '❌【知舟CoLearn】CoLearn OpenClaw对话异常'
        send_dingtalk_message_by_env2(
            f'{alert_title}\n'
            f'用户id: {getattr(self.message.user, "unique_id", "unknown")}\n'
            f'任务id: {self.agent_task.id}\n'
            f'消息id: {self.message.message_no}\n'
            f'提问: {self.message.query}\n'
            f'{DINGTALK_IMAGE_PLACEHOLDER}\n'
            f'错误: {error_msg}',
            at_all=False,
            at_mobiles=['15298836751', '18351173659'],
            image_urls=self.message.file_objs_list,
        )

    # ── SSE 事件构造 ──────────────────────────────────────

    def _get_message_chunk(self, content: str, message_style: str = 'text') -> str:
        chunk = {
            "event": "message",
            "created_at": int(time.time()),
            "answer": content,
            "message_style": message_style,
            "reasoning_content": "",
            "conversation_id": self.conversation.conversation_no,
            "message_id": self.message.message_no,
            "task_id": self.agent_task.id,
        }
        return f'data: {json.dumps(chunk, ensure_ascii=False)}\n\n'

    def _get_message_end_chunk(
            self,
            message_status: str = 'normal',
            tips: str = '',
    ) -> str:
        chunk = {
            "event": "message_end",
            "created_at": int(time.time()),
            "intention": self.agent_task.agent_code,
            "answer": "",
            "conversation_id": self.conversation.conversation_no,
            "message_id": self.message.message_no,
            "task_id": self.agent_task.id,
            "message_status": message_status,
            "tips": tips,
            "query_id": self.message.query_id or "",
            "answer_id": self.message.answer_id or "",
            "usage": self._usage_info or {},
        }
        if self._extract_info_task_id is not None:
            chunk["extract_info_task_id"] = self._extract_info_task_id
        return f'data: {json.dumps(chunk, ensure_ascii=False)}\n\n'
