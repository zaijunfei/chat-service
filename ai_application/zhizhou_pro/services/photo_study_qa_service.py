"""拍照首次问答的计费适配，停止和结束语义沿用普通 QA。"""
from app.core.model_runtime.entities.llm_entities import LLMResult
from app.libs.ding_robot import send_colearn_dingtalk_for_message
from zhizhou_pro.models import ZZEnergyConsumptionDetail, ZZEnergySceneModeConfig
from zhizhou_pro.services.qa_service import QAStream
from zhizhou_pro.services.photo_study_billing_service import PhotoStudyBillingService


class PhotoStudyQAStream(QAStream):
    def _process_message_stop(self, stopped_by):
        self._prepare_stop_answer_content()
        llm_result = self._get_llm_result()

        self.message.refresh_from_db(fields=['status'])
        is_replaced = self.message.status == 'replaced'

        self.qa_record.status = 'normal'
        self.qa_record.is_stopped = True
        self.qa_record.stopped_by = stopped_by

        self.agent_task.status = 'normal'

        if not is_replaced:
            self.message.status = 'normal'
        self.message.is_stopped = True
        self.message.stopped_by = stopped_by

        self._save_message(llm_result, include_stop_fields=True)
        self._add_tracing(llm_result)
        self._charge_energy(llm_result)
        PhotoStudyBillingService.complete_message_consumption(self.message)
        self._finalize_mp_shuati_malicious_status()
        self._enqueue_mp_shuati_topic_tag()

    def _process_message_end(self):
        llm_result = self._get_llm_result()

        self.message.refresh_from_db(fields=['status'])
        is_replaced = self.message.status == 'replaced'

        self.qa_record.status = 'normal'
        self.agent_task.status = 'normal'
        if not is_replaced:
            self.message.status = 'normal'

        self._save_message(llm_result)
        self._add_tracing(llm_result)
        self._charge_energy(llm_result)
        PhotoStudyBillingService.complete_message_consumption(self.message)
        self._finalize_mp_shuati_malicious_status()

        # 会话结束后检查 token 是否超限
        if not is_replaced and not self._is_mp_shuati_malicious():
            from zhizhou_pro.services.zhizhou_pro_invoke_service import check_conversation_token_exceed
            if check_conversation_token_exceed(self.conversation):
                self._mark_token_exceed()
            else:
                # token 未超限，确保 conversation 状态恢复 not_start（如重试场景）
                if self.conversation.status == 'token_exceed':
                    self.conversation.status = 'not_start'
                    self.conversation.save(update_fields=['status'])
        self._enqueue_mp_shuati_topic_tag()

    def _process_message_error(self, error_msg):
        llm_result = self._get_llm_result()
        is_malicious = self._is_mp_shuati_malicious()
        preserved_error_msg = self.message.error_msg if is_malicious else error_msg

        self.qa_record.status = 'error'
        self.qa_record.error_msg = preserved_error_msg

        self.agent_task.status = 'error'
        self.agent_task.error_msg = preserved_error_msg

        if is_malicious:
            self._finalize_mp_shuati_malicious_status()
        else:
            self.message.status = 'error'
            self.message.error_msg = error_msg

        self._save_message(llm_result)
        PhotoStudyBillingService.fail_message_consumption(self.message)
        self._enqueue_mp_shuati_topic_tag()

        if not is_malicious:
            send_colearn_dingtalk_for_message(
                self.message,
                f'❌【知舟CoLearn】研修中心QA对话LLM异常\n'
                f'task_id: {self.agent_task.id}\n'
                f'message_id: {self.message.message_no}\n'
                f'错误: {error_msg}',
                at_all=False,
                at_mobiles=["18351173659"],
                append_at_text=False,
            )

    def _charge_energy(self, llm_result: LLMResult):
        PhotoStudyBillingService.append_message_consumption_step(
            message=self.message,
            detail_feature_code=ZZEnergyConsumptionDetail.Feature.QA,
            llm_result=llm_result,
            config_feature_code=ZZEnergySceneModeConfig.Feature.QA,
            mode=self.agent_task.mode,
        )
