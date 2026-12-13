"""CoLearn 模型调用前置故障容灾；业务解析和计费仍由场景 Service 处理。"""

from __future__ import annotations

import logging
import random
import time
from enum import IntEnum

import httpx
import openai
from django.conf import settings
from django.core.cache import cache

from app.libs.ding_robot import send_model_switch_dingtalk_message_by_env2
from zhizhou_pro.models import ZZAgentTask, ZZEnergyModeModelConfig, ZZEnergySceneModeConfig, ZZMessage
from zhizhou_pro.services.model_health_service import ModelHealthService
from zhizhou_pro.services.model_provider_alias import (
    canonical_model_provider, matching_model_providers,
)

logger = logging.getLogger(__name__)

MODE_ORDER = tuple(ZZEnergySceneModeConfig.Mode.values)
PROVIDER_ERROR_CODES = frozenset({
    'rate_limit_exceeded', 'rate_limit', 'rate_limit_reached',
    'requests_rate_limit_exceeded', 'throttling', 'throttling.user',
    'too_many_requests', 'flow_control',
    'service_unavailable', 'server_error', 'system_error', 'overloaded',
    'insufficient_capacity', 'capacity_exceeded',
})
SCENE_NAMES = {
    'qa': '答疑', 'intent_recognition': '意图识别与路由',
    'malicious_scan': '恶意攻击判断', 'mp_shuati_malicious_scan': '刷题恶意攻击判断',
    'mp_shuati_ocr': '刷题图片识别', 'mp_shuati_knowledge_extract': '刷题知识点提取',
    'mp_shuati_single_kp_report': '刷题知识点报告',
    'mp_shuati_subject_report': '刷题学科报告',
    'qa_summary': '答疑总结', 'qa_analysis': '答疑分析',
    'note_generation': '笔记生成', 'note_archiving': '笔记归档',
    'note_archiving_chapter_identify': '笔记归档·章节识别',
    'note_archiving_chapter_generation': '笔记归档·章节生成',
    'note_archiving_knowledge_match': '笔记归档·知识点匹配',
    'note_archiving_knowledge_relation_parent': '笔记归档·父级知识点匹配',
    'note_archiving_knowledge_relation_child': '笔记归档·子级知识点匹配',
    'note_archiving_content_merge': '笔记归档·内容合并',
    'wrong_question_collection': '错题生成', 'wrong_question_archiving': '错题归档',
    'wrong_question_archiving_chapter_identify': '错题归档·章节识别',
    'wrong_question_archiving_chapter_generation': '错题归档·章节生成',
    'wrong_question_archiving_knowledge_match': '错题归档·知识点匹配',
    'wrong_question_archiving_question_structurize': '错题归档·题目结构化',
    'learning_center_wq_archiving': '学习中心错题归档',
    'learning_center_wq_archiving_wrong_reason': '学习中心错题归档·易错点生成',
    'learning_center_wq_archiving_course_match': '学习中心错题归档·课程匹配',
    'learning_center_wq_archiving_chapter_match': '学习中心错题归档·章节匹配',
    'learning_center_wq_archiving_knowledge_match': '学习中心错题归档·知识点匹配',
    'classroom_wq_archiving': '我的课堂错题归档',
    'classroom_wq_archiving_course_match': '我的课堂错题归档·课程匹配',
    'classroom_wq_archiving_chapter_match': '我的课堂错题归档·章节匹配',
    'classroom_wq_archiving_knowledge_match': '我的课堂错题归档·知识点匹配',
    'classroom_wq_archiving_wrong_reason': '我的课堂错题归档·易错点生成',
    'chapter_practice_wq_archiving': '章节练习错题归档',
    'daily_note_summary': '每日笔记总结',
    'preset_chapter_match': '知识点章节判断', 'preset_kp_match': '预制知识点匹配',
    'knowledge_level': '知识点层级匹配',
    'school_major_normalize': '院校专业标准化',
    'planning_profile_extract': '考研规划用户画像提取',
    'essay_review': '考研英语作文批改',
    'essay_classify': '考研英语作文批改·题目分类',
    'essay_scoring': '考研英语作文批改·评分诊断',
    'essay_improvement': '考研英语作文批改·提分诊断',
    'essay_polish': '考研英语作文批改·诊断润色',
    'essay_polish_corpus': '考研英语作文批改·语料范文润色',
    'essay_polish_custom': '考研英语作文批改·自定义润色',
    'essay_corpus_lemma_merge': '考研英语作文语料库·短语归并与抽取',
    'essay_corpus_enrich': '考研英语作文语料库·字段补全',
    'essay_corpus_notebook': '考研英语作文语料库·总结笔记生成',
    'question_generation': '题目生成', 'question_analysis': '题目解析',
    'public_question_rewrite': '公共课题目改写',
    'public_question_verify': '公共课题目校验',
    'teacher_question_break_down': '教师题目拆解',
    'knowledge_extraction': '知识提取', 'strategy_generation': '策略生成',
    'course_note_generation': '课堂笔记生成',
    'practice_report_generation': '我的课堂练习报告',
    'study_center_practice_report_generation': '学习中心练习报告',
    'kp_practice_report_generation': '学习中心知识点练习报告',
    'kb_practice_report_generation': '学习中心知识块练习报告',
    'deliberate_practice_similar': '相似题生成',
    'math_question_grade': '考研数学批改',
    'math_question_grade_triage': '考研数学批改·题目判定与评分',
    'math_question_grade_chapter': '考研数学批改·章节匹配',
    'math_question_grade_knowledge': '考研数学批改·知识点匹配',
    'math_question_grade_solution': '考研数学批改解答',
}
QA_SCENE_NAMES = {
    'normal': '研修中心答疑', 'mp': '问答', 'mp_qa': '问答',
    'mp_shuati_qa': '刷题答疑', 'classroom': '我的课堂答疑',
    'study_center': '学习中心答疑',
    'openclaw_guihua_chat': '考研规划答疑',
}


def _alert_scene_name(scene: str) -> str:
    parts = scene.split(':', 2)
    if len(parts) == 3:
        source, context, key = parts
    elif len(parts) == 2:
        source, key = parts
        context = source
    else:
        source, context, key = '', '', scene
    is_mp = source in ('mp', 'mp_qa', 'mp_shuati_qa') or key.startswith('mp_')
    platform = '小程序端' if is_mp else 'PC端'
    if key.startswith('math_question_grade'):
        platform = 'Open API'
    name = SCENE_NAMES.get(key, key)
    if key == 'qa':
        name = QA_SCENE_NAMES.get(context, name)
    return f'{platform}·{name}'


def _allow_model_switch_alert(user_id: int | str | None, scene_code: str) -> bool:
    """同一用户和场景在一分钟内只输出一次模型切换告警。"""
    if user_id is None:
        return True
    key = f'colearn:model_switch_alert:once:{settings.ENVIRONMENT}:{user_id}:{scene_code}'
    try:
        return cache.add(key, 1, timeout=60)
    except Exception:
        # Redis 故障不能影响模型切换和告警。
        logger.exception('colearn_model_switch_alert_rate_limit_failed')
        return True


def _model_switch_alert_request(request_id: str, scene: str) -> tuple[int | str | None, str]:
    """按业务表识别请求来源，避免不同表的数字 ID 碰撞。"""
    if not request_id:
        return None, '-'
    try:
        scene_code = scene.rsplit(':', 1)[-1]
        if scene_code.startswith('math_question_grade'):
            from zhizhou_pro.models.math_question_grade import ZZMathQuestionGradeTask

            user_id = ZZMathQuestionGradeTask.objects.filter(
                task_id=request_id, is_deleted=False,
            ).values_list('custom_user_id', flat=True).first() or None
            return user_id, f'task_id={request_id}'
        if scene_code == 'text_split':
            return None, f'task_id={request_id}'  # 视频任务不关联 ZZUser。
        message_user_id = ZZMessage.objects.filter(
            message_no=request_id, is_deleted=False,
        ).values_list('user_id', flat=True).first()
        if message_user_id is not None:
            return message_user_id, f'message_no={request_id}'
        if request_id.isdecimal():
            agent_task = ZZAgentTask.objects.filter(
                id=int(request_id), is_deleted=False,
            ).values('user_id').first()
            if agent_task is not None:
                return agent_task['user_id'], f'agent_task_id={request_id}'
    except Exception:
        logger.exception('colearn_model_switch_user_lookup_failed request_id=%s', request_id)
    return None, f'request_id={request_id}'


class ModelFailoverError(RuntimeError):
    """本次业务步骤的模型调用已结束，不应由场景层再次重试调用异常。"""


class ModelUnavailableError(RuntimeError):
    """模型已被定时探测标记为不可用，直接尝试备用模型。"""


class LocalFailoverTestError(RuntimeError):
    """验证切换流程时模拟的 HTTP 429 或 5xx 错误。"""

    def __init__(self, provider: str, model_id: str, status_code: int):
        self.status_code = status_code
        super().__init__(f'模拟 {provider}/{model_id} 请求返回 {status_code}')


class LocalFailoverSimulationMode(IntEnum):
    DISABLED = 0
    DEEPSEEK = 1
    DOUBAO = 2
    QWEN = 3
    DEEPSEEK_DOUBAO = 4
    DEEPSEEK_QWEN = 5
    DOUBAO_QWEN = 6
    FIRST_ATTEMPT = 7


def _should_simulate_failover(provider: str, model_id: str, *, first_attempt: bool) -> bool:
    value = getattr(settings, 'COLEARN_FORCE_FAILOVER_ONCE', 0)
    # 兼容尚未切换为整型配置的进程，避免 True 被当作 DeepSeek 模式。
    if isinstance(value, bool):
        value = LocalFailoverSimulationMode.FIRST_ATTEMPT if value else 0
    try:
        mode = LocalFailoverSimulationMode(value)
    except (TypeError, ValueError):
        return False
    if mode == LocalFailoverSimulationMode.FIRST_ATTEMPT:
        return first_attempt
    provider = (provider or '').lower()
    targets = {
        LocalFailoverSimulationMode.DEEPSEEK: {'deepseek'},
        LocalFailoverSimulationMode.DOUBAO: {'doubao'},
        LocalFailoverSimulationMode.QWEN: {'qwen'},
        LocalFailoverSimulationMode.DEEPSEEK_DOUBAO: {'deepseek', 'doubao'},
        LocalFailoverSimulationMode.DEEPSEEK_QWEN: {'deepseek', 'qwen'},
        LocalFailoverSimulationMode.DOUBAO_QWEN: {'doubao', 'qwen'},
    }.get(mode, set())
    if provider == 'deepseek' and 'deepseek' in targets:
        return True
    if provider == 'doubao' and 'doubao' in targets:
        return True
    return 'qwen' in targets and (
        provider in ('qwen', 'tongyi')
        or (model_id or '').lower().startswith('qwen')
    )


def resolve_model_mode(provider: str, model_id: str) -> str | None:
    """一次读取提供方的模型配置，优先取精确模型的最靠前 mode。"""
    configs = ZZEnergyModeModelConfig.objects.filter(
        model_provider__in=matching_model_providers(provider),
        is_enabled=True, is_deleted=False,
    ).values_list('model_id', 'mode')
    exact_modes = set()
    provider_modes = set()
    for configured_model_id, mode in configs:
        provider_modes.add(mode)
        if configured_model_id == model_id:
            exact_modes.add(mode)
    modes = exact_modes or provider_modes
    return next((mode for mode in MODE_ORDER if mode in modes), None)


def classify_model_error(exc: Exception) -> str:
    """只根据异常来源、HTTP 状态与服务商错误码分类，不猜测异常文本。"""
    for error in (exc, getattr(exc, '__cause__', None)):
        if error is None:
            continue
        if isinstance(error, (openai.APITimeoutError, openai.APIConnectionError,
                              httpx.TimeoutException, httpx.NetworkError,
                              httpx.RemoteProtocolError, ConnectionResetError)):
            return 'fail'
        status = getattr(error, 'status_code', None)
        if status is None and isinstance(error, httpx.HTTPStatusError):
            status = error.response.status_code
        if status == 408:
            return 'fail'
        if status in (429,) or (isinstance(status, int) and status >= 500):
            return 'switch'
        body = getattr(error, 'body', None)
        if body is None and isinstance(error, httpx.HTTPStatusError):
            try:
                body = error.response.json()
            except ValueError:
                body = None
        if isinstance(body, dict):
            payload = body.get('error', body)
            code = payload.get('code') if isinstance(payload, dict) else None
            if str(code or '').lower() in PROVIDER_ERROR_CODES:
                return 'switch'
        if status is not None:
            return 'fail'
    return 'fail'


class ModelFailoverService:
    """每个 mode 最多检查一次；仅在模型尚未输出内容时切换。"""

    def __init__(self, *, mode, model_provider, model_id, model_params,
                 stream=False, scene='', request_id='', primary_attempt=None):
        if mode is not None and mode not in MODE_ORDER:
            raise ValueError(f'无效模型模式: {mode}')
        self.mode = mode
        self.model_provider = model_provider
        self.model_id = model_id
        self.model_params = dict(model_params or {})
        self.stream = stream
        self.scene = scene
        self.request_id = str(request_id or '')
        self.primary_attempt = primary_attempt

    def run(self, messages):
        return self._stream(messages) if self.stream else self._invoke(messages)

    def _attempt(self, messages, provider, model_id, params):
        from zhizhou_pro.lc_llm import LangChainLLMInvoke

        if (self.primary_attempt is not None and
                provider == self.model_provider and model_id == self.model_id):
            return self.primary_attempt(messages)
        invoke = LangChainLLMInvoke(
            model_provider=provider,
            model_id=model_id,
            model_params=params,
            stream=self.stream,
        )
        invoke.before_model_request = lambda: self._simulate_before_model_request(provider, model_id)
        return invoke.run(messages)

    def _simulate_before_model_request(self, provider, model_id):
        """在最终模型请求入口模拟 429/5xx；准备阶段的错误保留原样。"""
        should_simulate = (
            (provider, model_id) not in self._simulated_models
            and _should_simulate_failover(
                provider, model_id, first_attempt=self._first_model_request,
            )
        )
        self._first_model_request = False
        if should_simulate:
            self._simulated_models.add((provider, model_id))
            raise LocalFailoverTestError(
                provider, model_id, random.choice((429, 500, 502, 503, 504)),
            )

    def _candidates(self):
        """从匹配的 mode 开始环形选择；旗舰版从自身开始倒序选择。"""
        if self.mode is None:
            return
        start = MODE_ORDER.index(self.mode)
        if self.mode == MODE_ORDER[-1]:
            modes = reversed(MODE_ORDER)
        else:
            modes = (
                MODE_ORDER[(start + offset) % len(MODE_ORDER)]
                for offset in range(len(MODE_ORDER))
            )
        for mode in modes:
            config = ZZEnergyModeModelConfig.objects.filter(
                mode=mode, is_enabled=True, is_deleted=False,
                token_multiplier__gt=0,
            ).order_by('id').first()
            yield mode, config

    @staticmethod
    def _has_images(messages):
        """预留图片检测入口；当前模式模型都支持图片，切换时不再按是否有图片识别能力筛选。"""
        pass

    def _switches(self, messages, failed_provider):
        # 保留图片检测调用入口；当前为空实现，不参与备用模型筛选。
        self._has_images(messages)
        is_malicious_scan = self.scene.rsplit(':', 1)[-1] in (
            'malicious_scan', 'mp_shuati_malicious_scan',
        )
        for mode, config in self._candidates():
            if (not config or not config.model_provider or not config.model_id
                    or canonical_model_provider(config.model_provider)
                    == canonical_model_provider(failed_provider)):
                continue
            model_name = config.model_id.lower()
            is_qwen_model = (
                config.model_provider in ('qwen', 'tongyi')
                or model_name.startswith('qwen')
            )
            if is_malicious_scan and is_qwen_model:
                # qwen 对恶意攻击扫描提示词返回 Input text data may contain inappropriate content，模型切换在恶意攻击扫描时跳过
                continue
            yield mode, config
            failed_provider = config.model_provider

    def _alert_switch(self, old_provider, old_model, config, error):
        scene_name = _alert_scene_name(self.scene)
        scene_code = self.scene.rsplit(':', 1)[-1]
        logger.warning(
            'colearn_model_switch scene=%s request_id=%s '
            'from=%s/%s to=%s/%s error=%s',
            scene_name, self.request_id, old_provider, old_model,
            config.model_provider, config.model_id,
            type(error).__name__,
        )
        user_id, request_label = _model_switch_alert_request(self.request_id, self.scene)
        if not _allow_model_switch_alert(user_id, scene_code):
            return
        environment = (
            '生产环境' if settings.ENVIRONMENT == settings.ENV_PRODUCT
            else '测试环境'
        )
        alert_message = (
            f'【CoLearn 模型切换】\n'
            f'环境：{environment}\n'
            f'用户ID：{user_id if user_id is not None else "-"}\n'
            f'场景：{scene_name}\n'
            f'请求：{request_label}\n'
            f'模型：{old_provider}/{old_model} → {config.model_provider}/{config.model_id}'
        )
        logger.warning('%s', alert_message)
        try:
            send_model_switch_dingtalk_message_by_env2(
                alert_message, at_all=False, at_mobiles=['18351173659'],
            )
        except Exception:
            logger.exception('colearn_model_switch_alert_failed request_id=%s', self.request_id)

    def _run_attempts(self, messages):
        mode, provider, model_id = self.mode, self.model_provider, self.model_id
        params = self.model_params
        candidates = iter(self._switches(messages, provider))
        doubao_minimal = (
            self.model_provider == 'doubao'
            and str(self.model_params.get('reasoning_effort') or '').strip().lower() == 'minimal'
        )
        self._first_model_request = True
        self._simulated_models = set()
        while True:
            started = time.monotonic()
            try:
                if ModelHealthService.is_unavailable(provider, model_id):
                    raise ModelUnavailableError(f'{provider}/{model_id} 探测不可用')
                result = self._attempt(messages, provider, model_id, params)
                if self.stream:
                    # 推进到首个内容 chunk 才算成功；此后异常由原流式业务收尾。
                    iterator = iter(result)
                    buffered = []
                    for chunk in iterator:
                        buffered.append(chunk)
                        delta = chunk.delta.message
                        if delta.reasoning_content or (delta.content or '').strip():
                            break
                    logger.info(
                        'colearn_model_attempt_success scene=%s request_id=%s '
                        'provider=%s model=%s elapsed=%.3f '
                        'has_content=%s',
                        self.scene, self.request_id, provider,
                        model_id, time.monotonic() - started,
                        any(c.delta.message.reasoning_content or
                            (c.delta.message.content or '').strip() for c in buffered),
                    )
                    yield (buffered, iterator)
                else:
                    usage = getattr(result, 'usage', None)
                    logger.info(
                        'colearn_model_attempt_success scene=%s request_id=%s '
                        'provider=%s model=%s elapsed=%.3f '
                        'prompt_tokens=%s completion_tokens=%s',
                        self.scene, self.request_id, provider,
                        model_id, time.monotonic() - started,
                        getattr(usage, 'prompt_tokens', 0),
                        getattr(usage, 'completion_tokens', 0),
                    )
                    yield result
                return
            except Exception as exc:
                kind = 'switch' if isinstance(exc, ModelUnavailableError) else classify_model_error(exc)
                logger.warning(
                    'colearn_model_attempt scene=%s request_id=%s original_mode=%s '
                    'mode=%s provider=%s model=%s error=%s kind=%s elapsed=%.3f',
                    self.scene, self.request_id, self.mode, mode, provider,
                    model_id, type(exc).__name__, kind, time.monotonic() - started,
                )
                if kind != 'switch':
                    raise
                try:
                    next_mode, config = next(candidates)
                except StopIteration:
                    raise ModelFailoverError('没有可用的异厂商备用模型') from exc
                self._alert_switch(provider, model_id, config, exc)
                mode, provider, model_id = next_mode, config.model_provider, config.model_id
                params = {
                    key: value for key, value in self.model_params.items()
                    if key in ('temperature', 'max_tokens', 'reasoning_effort')
                }
                params.update(config.model_params or {})
                params.pop('supports_vision', None)
                is_qwen_backup = provider == 'qwen' or (
                    provider == 'tongyi' and model_id.lower().startswith('qwen')
                )
                if (
                    self.model_params.get('thinking_type') == 'disabled'
                    or (doubao_minimal and (provider == 'deepseek' or is_qwen_backup))
                ):
                    params['thinking_type'] = 'disabled'

    def _invoke(self, messages):
        return next(self._run_attempts(messages))

    def _stream(self, messages):
        buffered, iterator = next(self._run_attempts(messages))
        yield from buffered
        try:
            yield from iterator
        except Exception as exc:
            first = buffered[0] if buffered else None
            logger.warning(
                'colearn_model_stream_interrupted scene=%s request_id=%s '
                'provider=%s model=%s error=%s has_content=%s',
                self.scene, self.request_id,
                getattr(first, 'model_provider', ''), getattr(first, 'model', ''),
                type(exc).__name__,
                any(c.delta.message.reasoning_content or
                    (c.delta.message.content or '').strip() for c in buffered),
            )
            raise
