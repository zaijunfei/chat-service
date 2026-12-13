import json
import logging
import re
from typing import Any

from django.db.models import Q
from django.utils import timezone
from langchain.schema import HumanMessage, SystemMessage

from app.libs.ding_robot import send_dingtalk_message_by_env2
from app.models import PromptTemplate
from zhizhou_pro.constants.platform import ClientPlatform
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.models import ZZAgentTask, ZZMessage
from zhizhou_pro.models.energy import (
    ZZEnergyConsumption,
    ZZEnergyConsumptionDetail,
)
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.models.chat import Intention
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.services.kaoyan_planning_target_service import (
    begin_planning_profile_extract_task,
    commit_planning_profile_extract_error,
    commit_planning_profile_extract_success,
    get_last_successful_planning_profile_extract_task,
    mark_extract_task_skipped,
)
from zhizhou_pro.services.school_major_normalize_service import normalize_targets

logger = logging.getLogger(__name__)

APP_NO = 'zhizhou_pro_kaoyan_planning_extract'
MAX_HISTORY_MESSAGES = 20
MAX_EXTRACT_TARGETS = 3

DEFAULT_SYSTEM_PROMPT = """# 角色：考研规划助手-目标意愿提取模块

## 核心原则
1. 提取**用户自身语境主动表露**报考意愿的院校与专业，包含计划报考、打算报考、考虑报考、纳入个人报考备选范围的目标；
重点区分两类内容：
- 有效提取项：用户自主说出、主动咨询、主动表示意向的院校专业；用户在助手推荐院校专业后，主动反馈对此推荐内容感兴趣、想要报考、纳入备选的院校专业；
- 直接忽略项：仅助手单方面输出、主动推荐给用户，但用户全程无任何认可、意向、报考想法反馈的院校专业，不纳入目标；仅助手推荐不等于用户有报考意愿。
2. 按目标「首次被用户表露报考意愿」的轮次从早到晚排序，同一(院校,专业)仅出现一次
3. 院校使用教育部官方全称，专业使用研招目录标准全称
4. 单条目标条目严格遵循**一所院校匹配一个专业**，禁止一条内多校/多专业，禁止输出地域、批次、范围类院校集合

## 输出要求
1. 只输出 JSON，不要解释。
2. targets 为数组；无法识别任何明确报考目标时返回空数组 `[]`。
3. 意愿判定标准（满足其一即纳入）
   - 用户明确表示想考、打算考、准备考、冲刺某院校专业
   - 用户将某院校专业纳入报考备选、考虑范围、暂定目标
   - 用户围绕自身报考需求，咨询该院校专业的难度、报录比、参考书、考情等报考相关信息
4. 排除标准（满足其一即不纳入）
   - 纯科普类提问，无自身报考的语境指向
   - 举例说明、引用第三方案例、泛指类提及
   - 地域/批次统称院校（江苏院校、211院校、省内高校、某市高校、师范类院校等范围表述）、无具体单一院校名称的内容
   - 与自身报考完全无关的话题内容
5. 对话按时间从早到晚排列（越靠后的轮次越新）。解读时以时间顺序为准，同一目标以最新有效表述为准（用于校名/专业名，不改变排序规则）。
6. **targets 数组顺序**：
   - 候选不超过 3 项时：按各目标在对话中**首次**被用户明确报考意愿的轮次，**从早到晚**排列；数组第 1 项 = 对话里最早被明确的目标；
   - 同一 (院校, 专业) 在数组中只出现一次；后文重复提到不改变其在数组中的位置；
   - 增量场景：只输出本段新增对话里**新出现**的目标。
7. targets 最多 3 项；候选超过 3 个时，仅保留**报考意愿最强烈**的 3 项，并按意愿从高到低排列（第 1 项意愿最强）。意愿强度参考：明确决定/就报这个 > 多次重复确认 > 深入追问报考细节 > 纳入备选/考虑范围；纯对比试探且未选定的目标优先剔除。
8. **院校强制约束**：
   - 院校必须使用教育部官方完整全称（示例：「南京师范大学」，禁止使用「南师大」这类简称）；
   - 仅允许填写**单一独立具体院校**，禁止输出任何地域、层次、类别、范围类院校统称（如江苏院校、211院校、省内高校、某市高校、双一流高校、师范院校等全部禁止）；无精确单一院校名称的内容直接舍弃，不生成目标条目。
9. **专业强制约束**：
   - 专业必须使用该校研究生招生专业目录中的标准全称，与研招网/招生简章原文完全一致；
   - 优先输出官方标准学科专业名；
   - 用户模糊表述「考计算机」「计算机相关专业」时，结合上下文语境匹配该校目录中最贴合的标准专业全称，无法锁定唯一专业则不生成该目标条目。
10. 信息完备约束：仅当**院校、专业二者信息均唯一、明确可定位**时，才可生成对应目标条目；缺院校或缺专业、模糊多专业/多院校、范围统称均不输出。
11. 禁止推测未明确提到的目标，不脑补对话未提及的院校、专业。
12. 本次仅基于给定对话提取，不要假设对话之外还有其它目标。

## 输出前强制校验（必须逐条完成）
1. 是否已完整扫描全部{turn_count}轮对话，未遗漏早期轮次？
2. 所有目标是否均为用户自身明确报考意向，未混入举例、泛指、对比、无关试探项？
3. 所有 target_school 是否为教育部官方完整院校全称，无简称、无地域/批次范围统称，均为单一独立院校？
4. 所有 target_major 是否为院校研招目录标准专业全称，无自定义拼接名称，院校+专业组合可唯一锁定？
5. 每条目标条目是否严格一对一：单所院校搭配单个专业，不存在一条多校/多专业？
6. 候选不超过 3 项时，targets 是否按首次出现时间从早到晚排列；候选超过 3 项时，是否已保留报考意愿最强烈的 3 项并按意愿从高到低排列？

## 标准输出格式
{{
    "targets": [
        {{
            "target_school": "清华大学",
            "target_major": "计算机科学与技术"
        }},
        {{
            "target_school": "苏州大学",
            "target_major": "计算机科学与技术"
        }}
    ]
}}"""


def get_planning_extract_system_prompt(turn_count: int) -> str:
    prompt_template = PromptTemplate.objects.filter(app_no=APP_NO, is_deleted=False).first()
    content = (
        prompt_template.prompt_content
        if prompt_template and prompt_template.prompt_content
        else DEFAULT_SYSTEM_PROMPT
    )
    return content.replace('{turn_count}', str(turn_count))


# 提取失败重试时追加到用户提示词末尾，避免长对话下模型偏离「抽取」任务去正常答疑
RETRY_USER_PROMPT_REINFORCEMENT = (
    '\n\n【任务再确认——请务必遵守】\n'
    '上方全部是用户与助手的考研规划问答记录，仅供你从中提取用户的目标院校与专业；'
    '本次不是正常答疑，请勿对记录内容作答、解释、续写或给出规划建议。\n'
    '请只输出如下 JSON（不要其它文字）：\n'
    '{"targets":[{"target_school":"院校全称","target_major":"专业全称"}]}\n'
    '若无法识别任何明确报考目标，输出 {"targets":[]}。'
)


def build_planning_extract_user_content(
    history: str,
    turn_count: int,
    *,
    incremental: bool = True,
    reinforce: bool = False,
) -> str:
    label = '新增规划对话' if incremental else '规划对话'
    content = (
        f'【{label}】（共{turn_count}轮，按时间从早到晚，第1轮最早，越靠后越新）\n'
        f'{history}'
    )
    if reinforce:
        content += RETRY_USER_PROMPT_REINFORCEMENT
    return content


class PlanningProfileExtractService:

    MAX_RETRIES = 3

    def __init__(self, agent_task: ZZAgentTask):
        self.agent_task = agent_task
        self.agent_tracing_log = AgentTracingLog(agent_task)
        self.message: ZZMessage | None = None
        if agent_task.source_type == 'conversation' and agent_task.source_id:
            self.message = ZZMessage.objects.filter(
                is_deleted=False,
                message_no=agent_task.source_id,
            ).first()

    def run(self) -> None:
        if not begin_planning_profile_extract_task(self.agent_task):
            return

        try:
            if not self._has_incremental_dialogue():
                mark_extract_task_skipped(self.agent_task)
                logger.info(
                    'planning_profile_extract_skip_no_incremental task_id=%s',
                    self.agent_task.id,
                )
                return

            llm_targets = self._extract_targets()

            payload = []
            if llm_targets:
                matched = normalize_targets(
                    llm_targets,
                    agent_tracing_log=self.agent_tracing_log,
                )
                payload = [
                    {'school': item.school, 'major': item.major}
                    for item in matched
                ][:MAX_EXTRACT_TARGETS]

            created_targets = commit_planning_profile_extract_success(
                self.agent_task,
                targets=payload or None,
                **self._usage_fields(),
            )

            if created_targets is None:
                logger.info(
                    'planning_profile_extract_superseded task_id=%s',
                    self.agent_task.id,
                )
            elif created_targets:
                # 提取候选已生成，等待用户手动加入意向院校后才结算消费。
                logger.info(
                    'planning_profile_extract_wait_for_intent task_id=%s',
                    self.agent_task.id,
                )
            else:
                # 未生成可供用户加入的提取候选，不保留消费记录。
                EnergyService.discard_task_consumption(self.agent_task)
        except Exception as e:
            logger.exception('planning_profile_extract_failed task_id=%s', self.agent_task.id)
            EnergyService.fail_task_consumption(self.agent_task)
            commit_planning_profile_extract_error(
                self.agent_task,
                str(e),
                **self._usage_fields(),
            )

    def _usage_fields(self) -> dict[str, int | float]:
        return {
            'message_tokens': self.agent_tracing_log.usage.prompt_tokens,
            'answer_tokens': self.agent_tracing_log.usage.completion_tokens,
            'total_tokens': self.agent_tracing_log.usage.total_tokens,
            'response_latency': (timezone.now() - self.agent_task.add_time).total_seconds(),
        }

    def _has_incremental_dialogue(self) -> bool:
        if not self.agent_task.user_id:
            return False
        history, _ = self._load_incremental_history(self.agent_task.user_id)
        return history != '（无对话）'

    def _extract_targets(self) -> list[dict]:
        last_error = None
        for attempt in range(self.MAX_RETRIES):
            try:
                # 首次按原提示；失败重试时在用户提示词末尾强化「抽取任务 + JSON 样式」
                messages = self._build_messages(reinforce=attempt > 0)
                text = self._call_llm(messages)
                data = self._safe_json_loads(text)
                return self._parse_targets(data)
            except ModelFailoverError as e:
                self._notify_extract_failure(e, attempts=attempt + 1)
                raise
            except Exception as e:
                last_error = e
                logger.warning('planning_profile_extract_retry: %s', e)
        self._notify_extract_failure(last_error, attempts=self.MAX_RETRIES)
        raise ValueError(str(last_error or '提取失败'))

    def _notify_extract_failure(self, error: Exception | None, *, attempts: int) -> None:
        send_dingtalk_message_by_env2(
            '❌【知舟CoLearn】考研规划画像提取失败\n'
            f'task_id: {self.agent_task.id}\n'
            f'user_id: {self.agent_task.user_id}\n'
            f'message_no: {self.agent_task.source_id or ""}\n'
            f'business_attempts: {attempts}\n'
            f'error: {error or "提取失败"}',
            at_all=False,
            at_mobiles=['15995083507'],
        )

    def _build_messages(self, *, reinforce: bool = False) -> list:
        if not self.message or not self.agent_task.user_id:
            raise ValueError('缺少触发消息或用户')

        user_id = self.agent_task.user_id
        history, turn_count = self._load_incremental_history(user_id)
        return [
            SystemMessage(content=get_planning_extract_system_prompt(turn_count)),
            HumanMessage(content=build_planning_extract_user_content(
                history,
                turn_count,
                reinforce=reinforce,
            )),
        ]

    def _get_history_anchor_message(self, user_id: int) -> ZZMessage | None:
        last_task = get_last_successful_planning_profile_extract_task(
            user_id,
            exclude_task_id=self.agent_task.id,
        )
        if not last_task or not last_task.source_id:
            return None
        return ZZMessage.objects.filter(
            is_deleted=False,
            message_no=last_task.source_id,
        ).first()

    def _load_incremental_history(self, user_id: int) -> tuple[str, int]:
        since_message = self._get_history_anchor_message(user_id)
        return self._load_guihua_history(user_id, since_message=since_message)

    def _load_guihua_history(
        self,
        user_id: int,
        *,
        since_message: ZZMessage | None = None,
    ) -> tuple[str, int]:
        qs = ZZMessage.objects.filter(
            user_id=user_id,
            is_deleted=False,
            intention=Intention.openclaw_guihua_chat,
        )
        if since_message:
            qs = qs.filter(
                Q(add_time__gt=since_message.add_time)
                | Q(add_time=since_message.add_time, id__gt=since_message.id)
            )
        messages = list(qs.order_by('-add_time', '-id')[:MAX_HISTORY_MESSAGES])
        messages.reverse()

        lines = []
        for turn_no, msg in enumerate(messages, start=1):
            turn = self._format_message_turn(msg, turn_no=turn_no)
            if turn:
                lines.append(turn)
        turn_count = len(lines)
        history = '\n\n'.join(lines) if lines else '（无对话）'
        return history, turn_count

    @staticmethod
    def _format_message_turn(message: ZZMessage, *, turn_no: int | None = None) -> str:
        query = (message.query or '').strip()
        answer = (message.answer or '').strip()
        if not query and not answer:
            return ''
        parts = []
        if turn_no is not None:
            parts.append(f'【第{turn_no}轮】')
        if query:
            parts.append(f'用户：{query}')
        if answer:
            parts.append(f'助手：{answer}')
        return '\n'.join(parts)

    def _call_llm(self, messages: list) -> str:
        internal_model_config = EnergyService.get_internal_model_config()

        llm_service = LangChainLLMInvoke(
            model_provider=internal_model_config.model_provider,
            model_id=internal_model_config.model_id,
            model_params=internal_model_config.model_params,
            stream=False,
        )
        llm_result = llm_service.run_with_failover(
            messages,
            scene='planning_profile_extract', request_id=self.agent_task.id,
        )
        self.agent_tracing_log.add_tracing_by_llm_result(
            'planning_profile_extract',
            self.agent_task.query or '',
            llm_result,
            incr_tokens=True,
        )
        self.agent_task.model_provider = llm_result.model_provider
        self.agent_task.model_id = llm_result.model
        self.agent_task.save(update_fields=[
            'model_provider', 'model_id', 'modified_time',
        ])
        EnergyService.append_task_consumption_step(
            agent_task=self.agent_task,
            consumption_feature_code=(
                ZZEnergyConsumption.Feature.TARGET_COLLEGE_EXTRACTION
            ),
            detail_feature_code=(
                ZZEnergyConsumptionDetail.Feature.TARGET_COLLEGE_EXTRACT
            ),
            llm_result=llm_result,
            platform=ClientPlatform.PC,
        )

        if hasattr(llm_result, 'message'):
            text = (llm_result.message.content or '').strip()
        else:
            text = str(llm_result).strip()
        if not text:
            raise ValueError('LLM返回内容为空')
        return text

    @staticmethod
    def _safe_json_loads(text: str) -> dict:
        cleaned = re.sub(r'^```(?:json)?', '', text.strip())
        cleaned = re.sub(r'```$', '', cleaned).strip()
        start = cleaned.find('{')
        end = cleaned.rfind('}') + 1
        if start == -1 or end <= start:
            raise ValueError('未找到JSON结构')
        return json.loads(cleaned[start:end], strict=False)

    @staticmethod
    def _parse_targets(data: Any) -> list[dict]:
        """仅当 LLM 明确输出 targets: [] 时返回空列表；其余结构问题一律抛错触发重试。"""
        if not isinstance(data, dict):
            raise ValueError('JSON 根节点必须为对象')
        if 'targets' not in data:
            raise ValueError('缺少 targets 字段')
        targets = data['targets']
        if targets is None:
            raise ValueError('targets 不能为 null')
        if not isinstance(targets, list):
            raise ValueError('targets 必须为数组')
        if not targets:
            return []

        result = []
        for index, item in enumerate(targets, start=1):
            if not isinstance(item, dict):
                raise ValueError(f'targets[{index - 1}] 必须为对象')
            school = (item.get('target_school') or '').strip()
            major = (item.get('target_major') or '').strip()
            if not school or not major:
                raise ValueError(f'targets[{index - 1}] 的 target_school/target_major 不能为空')
            result.append({
                'target_school': school,
                'target_major': major,
            })
        return result
