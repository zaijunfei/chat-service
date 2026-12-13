"""新拍照链路的提炼与结算；旧提炼服务保持原实现。"""
import json
import logging
import time
from typing import Dict

from django.db import transaction
from django.utils import timezone
from langchain.schema import HumanMessage

from app.libs.ding_robot import send_dingtalk_message_by_env2
from zhizhou_pro.models import ZZAgentNote, ZZAgentNoteDetail, ZZAgentWQ, ZZAgentWQDetail
from zhizhou_pro.services.note_generation_service import NoteGenerationService
from zhizhou_pro.services.wrong_question_collection_service import WrongQuestionsCollectionService
from zhizhou_pro.services.model_failover_service import ModelFailoverError
from zhizhou_pro.services.archiving_task_service import ArchivingTaskService, TaskAlreadyFinished
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService
from zhizhou_pro.models import ZZEnergyConsumption, ZZEnergyConsumptionDetail, ZZEnergySceneModeConfig
from zhizhou_pro.services.latex_utils import (
    fix_latex_matrix_row_commands,
    fix_latex_backslashes_for_json,
    repair_json_closing_delimiters,
)

logger = logging.getLogger(__name__)

class PhotoStudyNoteGenerationService(NoteGenerationService):
    def run(self):
        try:
            result = self._run_gen_note()
            output_str = json.dumps(result, ensure_ascii=False)
            has_content = bool(result.get('courses'))

            with self._execution_guard(), transaction.atomic():
                note_record = ZZAgentNote.objects.create(
                    agent=self.agent_task.agent,
                    agent_code=self.agent_task.agent_code,
                    agent_task=self.agent_task,
                    query=self.user_text,
                    file_objs=self.image_urls,
                    output=output_str,
                )
                if has_content:
                    self._save_note_output_to_detail(note_record, result)
                    has_content = ZZAgentNoteDetail.objects.filter(note=note_record, is_deleted=False).exists()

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
                    if has_content:
                        PhotoStudyBillingService.complete_message_consumption(self.message)
                    else:
                        # 真正无可用提炼内容：不实际扣费，结果返回 no_result
                        PhotoStudyBillingService.fail_message_consumption(self.message)
                else:
                    # 非会话来源（如小程序提取接口）按 agent_task 维度结算
                    if has_content:
                        PhotoStudyBillingService.complete_task_consumption(self.agent_task)
                    else:
                        PhotoStudyBillingService.fail_task_consumption(self.agent_task)


        except TaskAlreadyFinished:
            return
        except Exception as e:
            try:
                with self._execution_guard():
                    self._save_failure(e)
            except TaskAlreadyFinished:
                pass

    def _execution_guard(self):
        return ArchivingTaskService.locked(self.agent_task)

    def _save_failure(self, e):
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
            PhotoStudyBillingService.fail_message_consumption(self.message)
        else:
            PhotoStudyBillingService.fail_task_consumption(self.agent_task)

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
            except (ModelFailoverError, TaskAlreadyFinished):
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
        # 连续解析失败不能当作“无内容”成功后结算
        raise ValueError(f'笔记生成解析失败: {err_snip or "unknown"}')

    def _commit_llm_result(self, llm_result):
        with self._execution_guard():
            self._commit_current_result(llm_result)

    def _commit_current_result(self, llm_result):
        """仅将业务采用的结果写入模型标识与消费明细。"""
        self.agent_task.model_provider = llm_result.model_provider
        self.agent_task.model_id = llm_result.model
        self.agent_task.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            self.message.model_provider = llm_result.model_provider
            self.message.model_id = llm_result.model
            self.message.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            PhotoStudyBillingService.append_message_consumption_step(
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
                PhotoStudyBillingService.append_pending_consumption_step(
                    consumption=consumption,
                    detail_feature_code=ZZEnergyConsumptionDetail.Feature.NOTE_EXTRACTION,
                    llm_result=llm_result,
                    platform=consumption.platform,
                    fallback_config_feature_code=ZZEnergySceneModeConfig.Feature.NOTE,
                    fallback_mode=self.agent_task.mode,
                )


class PhotoStudyWrongQuestionsCollectionService(WrongQuestionsCollectionService):
    def run(self):
        try:
            result = self._run_gen_wrong_question()
            output_str = json.dumps(result, ensure_ascii=False)
            has_content = bool(result.get('courses'))

            with self._execution_guard(), transaction.atomic():
                wrong_question_record = ZZAgentWQ.objects.create(
                    agent=self.agent_task.agent,
                    agent_code=self.agent_task.agent_code,
                    agent_task=self.agent_task,
                    query=self.user_text,
                    file_objs=self.image_urls,
                    output=output_str,
                )
                if has_content:
                    self._save_wrong_question_output_to_detail(wrong_question_record, result)
                    has_content = ZZAgentWQDetail.objects.filter(wrong_question=wrong_question_record, is_deleted=False).exists()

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
                    if has_content:
                        PhotoStudyBillingService.complete_message_consumption(self.message)
                    else:
                        # 真正无可用提炼内容：不实际扣费，结果返回 no_result
                        PhotoStudyBillingService.fail_message_consumption(self.message)
                else:
                    # 非会话来源（如小程序提取接口）按 agent_task 维度结算
                    if has_content:
                        PhotoStudyBillingService.complete_task_consumption(self.agent_task)
                    else:
                        PhotoStudyBillingService.fail_task_consumption(self.agent_task)

        except TaskAlreadyFinished:
            return
        except Exception as e:
            try:
                with self._execution_guard():
                    self._save_failure(e)
            except TaskAlreadyFinished:
                pass

    def _execution_guard(self):
        return ArchivingTaskService.locked(self.agent_task)

    def _save_failure(self, e):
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
            PhotoStudyBillingService.fail_message_consumption(self.message)
        else:
            PhotoStudyBillingService.fail_task_consumption(self.agent_task)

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

            except (ModelFailoverError, TaskAlreadyFinished):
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
        # 连续解析失败不能当作“无内容”成功后结算
        raise ValueError(f'错题生成解析失败: {err_snip or "unknown"}')

    def _commit_llm_result(self, llm_response):
        with self._execution_guard():
            self._commit_current_result(llm_response)

    def _commit_current_result(self, llm_response):
        """仅将业务采用的结果写入模型标识与消费明细。"""
        self.agent_task.model_provider = llm_response.model_provider
        self.agent_task.model_id = llm_response.model
        self.agent_task.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            self.message.model_provider = llm_response.model_provider
            self.message.model_id = llm_response.model
            self.message.save(update_fields=['model_provider', 'model_id', 'modified_time'])
        if self.message:
            PhotoStudyBillingService.append_message_consumption_step(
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
                PhotoStudyBillingService.append_pending_consumption_step(
                    consumption=consumption,
                    detail_feature_code=(
                        ZZEnergyConsumptionDetail.Feature.WRONG_QUESTION_EXTRACTION
                    ),
                    llm_result=llm_response,
                    platform=consumption.platform,
                    fallback_config_feature_code=ZZEnergySceneModeConfig.Feature.WRONG_QUESTION,
                    fallback_mode=self.agent_task.mode,
                )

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
                if not q['question_content'].strip():
                    return False

        return True


