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
from zhizhou_pro.models import ZZAgentNote, ZZAgentNoteDetail, ZZAgentTask, ZZMessage, ZZPresetCourse, ZZEnergyConsumption, ZZEnergyConsumptionDetail, ZZEnergySceneModeConfig, \
    generate_core_course_code
from zhizhou_pro.services.agent_tracing_service import AgentTracingLog
from zhizhou_pro.services.latex_utils import (
    fix_latex_backslashes_for_json,
    fix_latex_matrix_row_commands,
    repair_json_closing_delimiters,
)
from zhizhou_pro.services.preset_knowledge_service import match_knowledge_points_batch

logger = logging.getLogger(__name__)


class NoteGenerationService:

    APP_NO = "zhizhou_pro_note_generator"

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
            result = self._run_gen_note()
            output_str = json.dumps(result, ensure_ascii=False)

            with transaction.atomic():
                note_record = ZZAgentNote.objects.create(
                    agent=self.agent_task.agent,
                    agent_code=self.agent_task.agent_code,
                    agent_task=self.agent_task,
                    query=self.user_text,
                    file_objs=self.image_urls,
                    output=output_str,
                )
                self._save_note_output_to_detail(note_record, result)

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

    def _run_gen_note(self) -> Dict:
        if not self.user_text and not self.image_urls:
            raise ValueError("至少需要文本或图片")

        messages = self._build_messages()
        last_error = ""

        for attempt in range(self.MAX_RETRIES):
            try:
                llm_text, llm_result = self._call_llm(messages)
                logger.info(f"笔记Agent原始返回：{llm_text}")

                parsed_result = self._safe_json_loads(llm_text)
                if not isinstance(parsed_result.get('courses'), list):
                    raise ValueError("JSON缺少courses字段")
                if not parsed_result['courses']:
                    self._commit_llm_result(llm_result)
                    return {"courses": []}
                if not self._is_valid_result(parsed_result):
                    raise ValueError("JSON结构不合法")

                logger.info(f"笔记解析成功（第{attempt + 1}次）")
                # 后处理：对有预制知识点的学科，将知识点名称匹配到预制列表
                self._post_match_knowledge_points(parsed_result)
                self._commit_llm_result(llm_result)
                return parsed_result
            except ModelFailoverError:
                raise
            except Exception as e:
                last_error = str(e)
                logger.error(
                    f"笔记生成失败（第{attempt + 1}次）：{last_error}",
                    exc_info=True if attempt == self.MAX_RETRIES - 1 else False
                )

                if attempt < self.MAX_RETRIES - 1:
                    messages.append(
                        HumanMessage(content=self._build_retry_prompt(last_error))
                    )
                    time.sleep(self.RETRY_DELAY)
        logger.error("笔记生成多次失败")
        err_snip = (last_error or "")[:200]
        send_dingtalk_message_by_env2(
            f'❌【知舟CoLearn】研修中心笔记生成三次解析均失败\n'
            f'task_id: {self.agent_task.id}\n'
            f'last_error: {err_snip}\n',
            at_all=False,
            at_mobiles=["18351173659"],
            append_at_text=False
        )

        return {"courses": []}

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
            kps = course.get("knowledge_points", [])
            if not kps:
                continue
            llm_names = [kp.get("name", "") for kp in kps]
            matched_results = match_knowledge_points_batch(
                llm_names, course_name,
                agent_tracing_log=self.agent_tracing_log,
                agent_task=self.agent_task,
                consumption=consumption,
                consumption_config_feature_code=ZZEnergySceneModeConfig.Feature.NOTE,
                consumption_mode=self.agent_task.mode,
            )
            for kp, result in zip(kps, matched_results):
                kp["name"] = result.name
                kp["qgs_knowledge_id"] = result.qgs_knowledge_id
            # 匹配后按知识点名去重，同名保留第一条
            course["knowledge_points"] = self._dedupe_by_knowledge_name(kps, name_key="name")

    @staticmethod
    def _dedupe_by_knowledge_name(items: list, name_key: str = "name") -> list:
        seen = set()
        deduped = []
        for item in items:
            name = (item.get(name_key) or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            deduped.append(item)
        return deduped

    def _save_note_output_to_detail(self, note_record: ZZAgentNote, parsed_output: dict):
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

            for knowledge_point in course.get("knowledge_points", []):
                kp_name = knowledge_point.get("name", "")
                detail_rows.append(
                    ZZAgentNoteDetail(
                        subject_id=subject_id,
                        note=note_record,
                        subject_name=subject_name,
                        core_course_code=core_course_code,
                        core_course_name=course_name,
                        knowledge_name=kp_name,
                        qgs_knowledge_id=knowledge_point.get("qgs_knowledge_id"),
                        content=knowledge_point.get("content", ""),
                    )
                )
        if detail_rows:
            ZZAgentNoteDetail.objects.bulk_create(detail_rows)

    def _build_messages(self):
        prompt_template = self._get_prompt_template()

        # 从预置学科表获取学科列表
        preset_course_names = list(
            ZZPresetCourse.objects.filter(is_deleted=False)
            .order_by('id')
            .values_list('core_course_name', flat=True)
        )
        course_list_text = "\n".join(preset_course_names) if preset_course_names else "暂无预置学科"
        # todo:debug_prompt_content后续需改成prompt_content
        # prompt_content = prompt_template.debug_prompt_content.replace('{preset_course_names}', course_list_text)
        prompt_content = prompt_template.prompt_content.replace('{preset_course_names}', course_list_text)

        messages = [
            SystemMessage(content=prompt_content)
        ]

        human_content = []

        if self.user_text:
            human_content.append({
                "type": "text",
                "text": self.user_text
            })

        if self.image_urls:
            for url in self.image_urls:
                human_content.append({
                    "type": "image_url",
                    "image_url": {"url": url}
                })

        if human_content:
            messages.append(
                HumanMessage(content=human_content)
            )

        return messages

    def _get_prompt_template(self):

        if not self.prompt_template:

            self.prompt_template = PromptTemplate.objects.filter(
                app_no=self.APP_NO,
                is_deleted=False
            ).first()

        if not self.prompt_template:
            raise RuntimeError(f"未找到 {self.APP_NO} 模板")

        return self.prompt_template

    def _call_llm(self, messages: List):
        prompt_template = self._get_prompt_template()
        mode_config = EnergyService.get_config(
            ZZEnergySceneModeConfig.Feature.NOTE, self.agent_task.mode
        )
        model_params = dict(prompt_template.model_params or {})
        model_params.update(mode_config.model_params or {})

        llm_service = LangChainLLMInvoke(
            model_provider=mode_config.model_provider,
            model_id=mode_config.model_id,
            model_params=model_params,
            stream=False
        )

        llm_result = llm_service.run_with_failover(
            messages, scene='note_generation',
            request_id=self.agent_task.id,
        )

        self.agent_tracing_log.add_tracing_by_llm_result(
            'note_generation',
            self.agent_task.query,
            llm_result,
            incr_tokens=True
        )
        text = llm_result.message.content.strip()
        text = re.sub(r"^```json", "", text)
        text = re.sub(r"^```", "", text)
        text = re.sub(r"```$", "", text).strip()
        if not text:
            raise ValueError("LLM返回内容为空")
        return fix_latex_matrix_row_commands(text), llm_result

    def _commit_llm_result(self, llm_result):
        """仅将业务采用的结果写入模型标识与消费明细。"""
        self.agent_task.model_provider = llm_result.model_provider
        self.agent_task.model_id = llm_result.model
        self.agent_task.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            self.message.model_provider = llm_result.model_provider
            self.message.model_id = llm_result.model
            self.message.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            EnergyService.append_message_consumption_step(
                message=self.message,
                detail_feature_code=ZZEnergyConsumptionDetail.Feature.NOTE_EXTRACTION,
                llm_result=llm_result,
                config_feature_code=ZZEnergySceneModeConfig.Feature.NOTE,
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
                    detail_feature_code=ZZEnergyConsumptionDetail.Feature.NOTE_EXTRACTION,
                    llm_result=llm_result,
                    platform=consumption.platform,
                    fallback_config_feature_code=ZZEnergySceneModeConfig.Feature.NOTE,
                    fallback_mode=self.agent_task.mode,
                )


    def _safe_json_loads(self, text: str) -> Dict:
        try:
            start = text.find("{")
            end = text.rfind("}") + 1

            if start == -1 or end == 0:
                raise ValueError("未找到JSON结构")

            json_text = text[start:end]

            try:
                return json.loads(fix_latex_matrix_row_commands(json_text), strict=False)
            except json.JSONDecodeError:
                fixed_text = fix_latex_backslashes_for_json(json_text)
                return json.loads(
                    repair_json_closing_delimiters(fixed_text), strict=False
                )

        except Exception as e:
            raise ValueError(f"JSON解析失败: {str(e)}")

    def _is_valid_result(self, result: Dict) -> bool:
        # 1. 根节点必须是字典，且包含courses字段
        if not isinstance(result, dict) or "courses" not in result:
            return False

        courses = result["courses"]
        # 2. courses必须是非空数组
        if not isinstance(courses, list) or len(courses) == 0:
            return False

        for course in courses:
            # 3. 每个课程必须是字典，包含course_name和knowledge_points
            if not isinstance(course, dict):
                return False
            if "course_name" not in course or "knowledge_points" not in course or "subject_name" not in course:
                return False

            # course_name = course["course_name"]
            # 4. 课程名称必须在允许的列表中，且非空
            # if course_name not in self.ALLOWED_COURSES or not isinstance(course_name, str) or not course_name.strip():
            #     return False

            knowledge_points = course["knowledge_points"]
            # 5. knowledge_points必须是非空数组
            if not isinstance(knowledge_points, list) or len(knowledge_points) == 0:
                return False

            for kp in knowledge_points:
                # 6. 每个知识点必须是字典，包含name和content
                if not isinstance(kp, dict):
                    return False
                if "name" not in kp or "content" not in kp:
                    return False

                # 7. name和content必须是非空字符串
                name = kp["name"]
                content = kp["content"]
                if not isinstance(name, str) or not name.strip():
                    return False
                if not isinstance(content, str) or not content.strip():
                    return False

        # 所有验证通过
        return True
