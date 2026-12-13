import json
import logging
import re
import time
from typing import List, Dict

from django.db import transaction
from django.utils import timezone
from langchain.schema import SystemMessage, HumanMessage

from app.libs.ding_robot import send_dingtalk_message_by_env2
from app.models import PromptTemplate
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.services.mp_extract_archiving_service import auto_archive_mp_extraction
from zhizhou_pro.intent_config import SUBJECT_CATEGORY_ID_MAP
from zhizhou_pro.lc_llm import LangChainLLMInvoke
from zhizhou_pro.models import ZZAgentTask, ZZMessage, ZZAgentWQ, ZZAgentWQDetail, ZZPresetCourse, ZZEnergyConsumption, ZZEnergyConsumptionDetail, ZZEnergySceneModeConfig, \
    generate_core_course_code
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.services.latex_utils import (
    fix_latex_backslashes_for_json,
    fix_latex_matrix_row_commands,
    repair_json_closing_delimiters,
)
from zhizhou_pro.services.preset_knowledge_service import match_knowledge_point

logger = logging.getLogger(__name__)


class WrongQuestionsCollectionService:
    APP_NO = "zhizhou_pro_wrong_q_collection"
    MAX_RETRIES = 3
    RETRY_DELAY = 2

    def __init__(self, agent_task: ZZAgentTask, archive_mode: str = 'auto'):
        self.agent_task = agent_task
        # 归档策略：auto 保持提取完成后自动归档，manual 停在未归档等用户逐条确认。
        self.archive_mode = archive_mode

        self.user_text = agent_task.query
        self.image_urls = agent_task.file_objs_list
        self.prompt_template = None

        self.message: ZZMessage | None = None
        if self.agent_task.source_type == 'conversation' and self.agent_task.source_id:
            self.message = ZZMessage.objects.filter(
                is_deleted=False, message_no=self.agent_task.source_id).first()
        self.agent_tracing_log = AgentTracingLog(self.agent_task)

    def run(self):
        try:
            result = self._run_gen_wrong_question()
            output_str = json.dumps(result, ensure_ascii=False)

            with transaction.atomic():
                wrong_question_record = ZZAgentWQ.objects.create(
                    agent=self.agent_task.agent,
                    agent_code=self.agent_task.agent_code,
                    agent_task=self.agent_task,
                    query=self.user_text,
                    file_objs=self.image_urls,
                    output=output_str,
                )
                self._save_wrong_question_output_to_detail(wrong_question_record, result)

                # 更新任务状态
                self.agent_task.status = 'normal'
                self.agent_task.finished_time = timezone.now()
                self._update_usage()
                self.agent_task.save()
                if self.message:
                    self.message.status = 'normal'
                    self.message.answer = output_str
                    # 只用 update_fields，避免全量 save 覆盖异步恶意扫描回写的字段
                    self.message.save(update_fields=[
                        'status', 'answer',
                        'message_tokens', 'answer_tokens', 'total_tokens', 'response_latency',
                    ])
                    EnergyService.complete_message_consumption(self.message)
                else:
                    # 非会话来源（如小程序提取接口）按 agent_task 维度结算
                    EnergyService.complete_task_consumption(self.agent_task)

            # 小程序提取链路：自动归档（manual 模式下由用户逐条手动归档）
            auto_archive_mp_extraction(
                self.agent_task, getattr(self, 'archive_mode', 'auto')
            )
        except Exception as e:
            logger.exception(e)
            self.agent_task.status = 'error'
            self.agent_task.finished_time = timezone.now()
            self.agent_task.error_msg = str(e)
            self._update_usage()
            self.agent_task.save()

            if self.message:
                self.message.status = 'error'
                self.message.error_msg = str(e)
                self.message.save(update_fields=[
                    'status', 'error_msg',
                    'message_tokens', 'answer_tokens', 'total_tokens', 'response_latency',
                ])
                EnergyService.fail_message_consumption(self.message)
            else:
                EnergyService.fail_task_consumption(self.agent_task)

    def _update_usage(self):
        self.agent_task.message_tokens = self.agent_tracing_log.usage.prompt_tokens
        self.agent_task.answer_tokens = self.agent_tracing_log.usage.completion_tokens
        self.agent_task.total_tokens = self.agent_tracing_log.usage.total_tokens
        self.agent_task.response_latency = (timezone.now() - self.agent_task.add_time).total_seconds()

        if self.message:
            self.message.message_tokens = self.agent_tracing_log.usage.prompt_tokens
            self.message.answer_tokens = self.agent_tracing_log.usage.completion_tokens
            self.message.total_tokens = self.agent_tracing_log.usage.total_tokens
            self.message.response_latency = (timezone.now() - self.message.add_time).total_seconds()

    @staticmethod
    def _build_retry_prompt(error_msg: str) -> str:
        reason = (error_msg or "未知错误").strip()
        if len(reason) > 200:
            reason = reason[:200] + "…"
        return f"""你的上一次输出解析失败。

【失败原因】
{reason}

【修正要求】
1. 只输出一个 JSON 对象，必须可被 json.loads 解析
2. 不要解释、不要 Markdown、不要代码块
3. 字符串里的 LaTeX 反斜杠必须写成 JSON 合法转义：
   - 换行用 \\n
   - LaTeX 命令写成 \\\\lim \\\\varepsilon \\\\to \\\\{{ \\\\}} \\\\ （反斜杠+空格也要双写）
   - 不要写未转义的 \\{{ 或单独的 \\ 
4. 确保 `{{` 与 `}}`、`[` 与 `]` 成对匹配，嵌套及闭合顺序正确，不得多写、漏写或错配，字符串内部的括号不参与结构匹配。

请重新输出完整 JSON。"""

    def _run_gen_wrong_question(self) -> Dict:
        if not self.user_text and not self.image_urls:
            raise ValueError("至少需要文本或图片")

        messages = self._build_messages()
        for idx, msg in enumerate(messages):
            logger.info(f"  消息{idx + 1} - 类型：{msg.type}，内容：{msg.content}")

        last_error = ""
        for attempt in range(self.MAX_RETRIES):
            try:
                llm_text, llm_result = self._call_llm(messages)
                # 解析JSON，失败则在同一步骤修复LaTeX反斜杠与完整输出的尾部括号。
                try:
                    parsed_result = json.loads(fix_latex_matrix_row_commands(llm_text), strict=False)
                except json.JSONDecodeError:
                    fixed_text = fix_latex_backslashes_for_json(llm_text)
                    parsed_result = json.loads(
                        repair_json_closing_delimiters(fixed_text), strict=False
                    )
                # 字段校验（适配5个核心字段）
                if not isinstance(parsed_result.get('courses'), list):
                    raise ValueError("JSON缺少courses字段")
                if not parsed_result['courses']:
                    self._commit_llm_result(llm_result)
                    return {"courses": []}
                if not self._is_valid_result(parsed_result):
                    raise ValueError("解析结果不合法，未符合5个核心字段要求")

                logger.info(f"错题解析成功（第{attempt + 1}次）")
                # 后处理：对有预制知识点的学科，将知识点名称匹配到预制列表
                self._post_match_knowledge_points(parsed_result)
                self._commit_llm_result(llm_result)
                return parsed_result

            except ModelFailoverError:
                raise
            except Exception as e:
                last_error = str(e)
                logger.error(f"错题解析失败（第{attempt + 1}次）：{last_error}")

                if attempt < self.MAX_RETRIES - 1:
                    messages.append(
                        HumanMessage(content=self._build_retry_prompt(last_error))
                    )
                    time.sleep(self.RETRY_DELAY)

        logger.error("错题解析多次失败")
        err_snip = (last_error or "")[:200]
        send_dingtalk_message_by_env2(
            f'❌【知舟CoLearn】研修中心错题解析三次均失败\n'
            f'task_id: {self.agent_task.id}\n'
            f'last_error: {err_snip}\n',
            at_all=False,
            at_mobiles=["18351173659"],
            append_at_text=False
        )
        return {"courses": []}

    def _post_match_knowledge_points(self, parsed_result: Dict):
        """对有预制知识点的学科，将模型生成的知识点名称匹配到预制列表"""
        consumption = None
        if self.message:
            consumption = ZZEnergyConsumption.objects.filter(
                user=self.message.user,
                source_type='message',
                source_id=self.message.message_no,
                status=ZZEnergyConsumption.Status.PENDING,
                is_deleted=False,
            ).first()
        else:
            consumption = ZZEnergyConsumption.objects.filter(
                user=self.agent_task.user,
                source_type='agent_task',
                source_id=str(self.agent_task.id),
                status=ZZEnergyConsumption.Status.PENDING,
                is_deleted=False,
            ).first()
        for course in parsed_result.get("courses", []):
            course_name = course.get("course_name", "")
            for q in course.get("questions", []):
                original = q.get("main_knowledge_point", "")
                if original:
                    result = match_knowledge_point(
                        original, course_name,
                        agent_tracing_log=self.agent_tracing_log,
                        agent_task=self.agent_task,
                        consumption=consumption,
                        consumption_config_feature_code=ZZEnergySceneModeConfig.Feature.WRONG_QUESTION,
                        consumption_mode=self.agent_task.mode,
                    )
                    q["main_knowledge_point"] = result.name
                    q["qgs_knowledge_id"] = result.qgs_knowledge_id

    def _save_wrong_question_output_to_detail(self, wrong_q_process_record: ZZAgentWQ, parsed_output: dict):
        # 预加载预置学科，按 core_course_name 索引
        preset_courses = {pc.core_course_name: pc for pc in ZZPresetCourse.objects.filter(is_deleted=False)}

        detail_rows = []
        for course in parsed_output.get("courses", []):
            course_name = course.get("course_name", "")
            preset_course = preset_courses.get(course_name)
            llm_subject_name = course.get("subject_name", "")
            if preset_course:
                subject_id = preset_course.subject_id
                core_course_code = preset_course.core_course_code
                subject_name=preset_course.subject_name
                course_name=preset_course.core_course_name
            else:
                subject_name = llm_subject_name
                subject_id = SUBJECT_CATEGORY_ID_MAP.get(llm_subject_name, "")
                core_course_code = generate_core_course_code(course_name)

            for question in course.get("questions", []):
                question_content = question.get("question_content", "")
                analysis = question.get("analysis", "")
                user_answer = question.get("user_answer", "")
                kp_name = question.get("main_knowledge_point", "")
                detail_rows.append(
                    ZZAgentWQDetail(
                        subject_id=subject_id,
                        subject_name=subject_name,
                        wrong_question=wrong_q_process_record,
                        core_course_code=core_course_code,
                        core_course_name=course_name,
                        main_knowledge_point=kp_name,
                        qgs_knowledge_id=question.get("qgs_knowledge_id"),
                        question_content=question_content,
                        analysis=analysis,
                        error_prone_points=question.get("error_prone_points", ""),
                        user_answer=user_answer,
                        full_content=f"{question_content}\n\n{analysis}",
                    )
                )

        if detail_rows:
            ZZAgentWQDetail.objects.bulk_create(detail_rows)

    def _build_messages(self) -> List:
        prompt_template = self._get_prompt_template()

        # 从预置学科表获取学科列表，注入 prompt
        preset_course_names = list(
            ZZPresetCourse.objects.filter(is_deleted=False)
            .order_by('id')
            .values_list('core_course_name', flat=True)
        )
        course_list_text = "\n".join(preset_course_names) if preset_course_names else "暂无预置学科"
        # todo:debug_prompt_content后续需改成prompt_content
        # prompt_content = prompt_template.debug_prompt_content.replace('{preset_course_names}', course_list_text)
        prompt_content = prompt_template.prompt_content.replace('{preset_course_names}', course_list_text)

        human_content = []
        if self.user_text:
            human_content.append({"type": "text", "text": self.user_text})
        for url in self.image_urls:
            human_content.append({"type": "image_url", "image_url": {"url": url}})

        return [
            SystemMessage(content=prompt_content),
            HumanMessage(content=human_content)
        ]

    def _call_llm(self, messages: List):
        prompt_template = self._get_prompt_template()
        mode_config = EnergyService.get_config(
            ZZEnergySceneModeConfig.Feature.WRONG_QUESTION, self.agent_task.mode
        )
        model_params = dict(prompt_template.model_params or {})
        model_params.update(mode_config.model_params or {})
        llm_service = LangChainLLMInvoke(
            model_provider=mode_config.model_provider,
            model_id=mode_config.model_id,
            model_params=model_params,
            stream=False
        )

        llm_response = llm_service.run_with_failover(
            messages, scene='wrong_question_collection',
            request_id=self.agent_task.id,
        )
        self.agent_tracing_log.add_tracing_by_llm_result(
            'wrong_question_collection',
            self.agent_task.query,
            llm_response,
            incr_tokens=True
        )
        text = llm_response.message.content.strip()
        text = re.sub(r"^```(json)?\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
        logger.info(f"LLM返回内容（清理后）：\n{text}")
        if not text:
            raise ValueError("LLM返回内容为空")
        return text, llm_response

    def _commit_llm_result(self, llm_response):
        """仅将业务采用的结果写入模型标识与消费明细。"""
        self.agent_task.model_provider = llm_response.model_provider
        self.agent_task.model_id = llm_response.model
        self.agent_task.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            self.message.model_provider = llm_response.model_provider
            self.message.model_id = llm_response.model
            self.message.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            EnergyService.append_message_consumption_step(
                message=self.message,
                detail_feature_code=(
                    ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_EXTRACTION
                ),
                llm_result=llm_response,
                config_feature_code=ZZEnergySceneModeConfig.Feature.WRONG_QUESTION,
                mode=self.agent_task.mode,
            )
        else:
            consumption = ZZEnergyConsumption.objects.filter(
                user=self.agent_task.user,
                source_type='agent_task',
                source_id=str(self.agent_task.id),
                status=ZZEnergyConsumption.Status.PENDING,
                is_deleted=False,
            ).first()
            if consumption:
                EnergyService.append_pending_consumption_step(
                    consumption=consumption,
                    detail_feature_code=(
                        ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_EXTRACTION
                    ),
                    llm_result=llm_response,
                    platform=consumption.platform,
                    fallback_config_feature_code=ZZEnergySceneModeConfig.Feature.WRONG_QUESTION,
                    fallback_mode=self.agent_task.mode,
                )

    def _get_prompt_template(self) -> PromptTemplate:
        if not self.prompt_template:
            self.prompt_template = PromptTemplate.objects.filter(
                app_no=self.APP_NO,
                is_deleted=False
            ).first()
        if not self.prompt_template:
            raise ValueError("prompt template not found")
        return self.prompt_template

    def _is_valid_result(self, result: Dict) -> bool:
        # 1. 根节点必须是字典，且仅包含courses字段
        if not isinstance(result, dict) or list(result.keys()) != ["courses"]:
            return False

        courses = result.get("courses", [])
        # 2. courses必须是非空数组
        if not isinstance(courses, list) or len(courses) == 0:
            return False

        for course in courses:
            # 3. 课程层级：必须包含course_name（课程）和questions字段
            if not isinstance(course, dict) or "course_name" not in course or "questions" not in course or "subject_name" not in course:
                return False

            course_name = course.get("course_name")
            # 4. 课程名称非空字符串
            if not isinstance(course_name, str) or not course_name.strip():
                return False

            questions = course.get("questions", [])
            # 5. questions必须是非空数组
            if not isinstance(questions, list) or len(questions) == 0:
                return False

            for q in questions:
                # 6. 题目层级
                required_fields = ["main_knowledge_point", "question_content", "analysis", "error_prone_points",
                                   "user_answer"]
                for field in required_fields:
                    if field not in q:
                        return False
                    value = q.get(field)
                    if not isinstance(value, str):
                        return False

        return True
