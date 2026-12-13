import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from django_ext.exceptions import InternalException
from zhizhou_pro.services.energy_service import EnergyService
from zhizhou_pro.services.zhizhou_pro_invoke_service import ZhiZhouProInvoke
from zhizhou_pro.web_api.views.evil_cultivation_center import (
    DayiChatView,
    DayiMessageRetryView,
)


@override_settings(REST_FRAMEWORK={
    'DEFAULT_AUTHENTICATION_CLASSES': (),
    'UNAUTHENTICATED_USER': None,
    'EXCEPTION_HANDLER': 'django_ext.exceptions.handlers.rest_handler',
})
class ChatEnergyResponseTests(SimpleTestCase):
    def setUp(self):
        self.conversation = SimpleNamespace(
            user=SimpleNamespace(id=1), conversation_no='conversation-1',
            scene='normal', platform='pc', scene_info=None,
            subject='', from_biz_id='', status='not_start',
        )
        self.message = SimpleNamespace(
            user=self.conversation.user, conversation=self.conversation,
            message_no='message-1', query='解释一下这道题', query_id='query-1',
            file_objs=[], image_text='', intention='qa', scene='normal',
            mode='fast', save=Mock(), subject='other', from_biz_id='',
            inputs={},
        )
        self.agent = SimpleNamespace(id=1, code='qa')
        self.dto = SimpleNamespace(
            query=self.message.query, images=[], conversation_id='conversation-1',
            query_id='query-1', intention='qa', mode='fast', scene_info=None,
            message_id='message-1', task_id=123, user_history_data='', source='',
        )
        hub = 'zhizhou_pro.services.chat_hub_service.'
        invoke = 'zhizhou_pro.services.zhizhou_pro_invoke_service.'
        self.patch(hub + 'start_malicious_scan_async')
        self.patch(hub + 'contains_sensitive_word', return_value=(False, '', ''))
        self.patch(hub + 'check_conversation_token_exceed', return_value=False)
        self.patch(hub + 'ZZConversation.objects.filter').return_value.first.return_value = self.conversation
        self.patch(hub + 'ZZMessage.objects.filter').return_value.first.return_value = self.message
        self.patch(hub + 'ZZMessage.objects.create', return_value=self.message)
        self.patch(hub + 'ZZAgentQA.objects.filter').return_value.first.return_value = None
        self.patch(hub + 'transaction.atomic')
        self.black_user_alert = self.patch(hub + 'send_colearn_black_user_send_dingtalk')
        self.patch(invoke + 'IntentRecognitionService').return_value.get_intention_type.return_value = 1
        self.patch(invoke + 'ZZAgent.objects.filter').return_value.first.return_value = self.agent
        self.patch(invoke + 'EnergyService.get_config', return_value=SimpleNamespace(
            mode='fast', model_provider='qwen', model_id='test-model',
        ))
        self.ensure_available = self.patch(invoke + 'EnergyService.ensure_available')
        self.start_consumption = self.patch(invoke + 'EnergyService.start_message_consumption')
        self.fail_consumption = self.patch(hub + 'EnergyService.fail_message_consumption')
        self.create_task = self.patch(invoke + 'ZZAgentTask.objects.create', return_value=SimpleNamespace(
            id=123, agent_code='qa',
        ))

    def patch(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_insufficient_energy_returns_json_for_chat_and_retry(self):
        self.ensure_available.side_effect = InternalException(
            code=EnergyService.INSUFFICIENT_ENERGY_ERROR_CODE,
            detail='能量值不足，请先充值',
        )
        for view_class in (DayiChatView, DayiMessageRetryView):
            with self.subTest(view=view_class.__name__), patch.object(
                view_class, 'validate_request', return_value=self.dto,
            ), patch('django_ext.exceptions.handlers.logger.exception'):
                request = APIRequestFactory().post('/chat', {}, format='json')
                response = view_class.as_view()(request)

                self.assertFalse(response.streaming)
                response.render()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/json')
                body = json.loads(response.content)
                self.assertEqual(body['code'], 50125)
                self.assertIn(body['msg'], {
                    '能量值不足，请先充值',
                    '回答失败（能量值不足）',
                })
                self.assertEqual(self.message.error_msg, '回答失败（能量值不足）')
                self.message.save.assert_any_call(update_fields=['error_msg'])
        self.start_consumption.assert_not_called()
        self.create_task.assert_not_called()

    def test_invoke_checks_energy_before_returning_generator(self):
        self.ensure_available.side_effect = InternalException(
            code=EnergyService.INSUFFICIENT_ENERGY_ERROR_CODE,
        )
        with self.assertRaises(InternalException) as caught:
            ZhiZhouProInvoke(self.message).invoke_chat()
        self.assertEqual(caught.exception.code, '50125')
        self.black_user_alert.assert_not_called()

    def test_available_energy_keeps_ordered_stream_and_single_consumption(self):
        invoke = 'zhizhou_pro.services.zhizhou_pro_invoke_service.'
        self.patch(invoke + 'ZZAgentQA.objects.create')
        qa_stream = self.patch(invoke + 'QAStream')
        qa_stream.return_value.generate.return_value = iter(['data: answer\n\n'])

        with patch.object(DayiChatView, 'validate_request', return_value=self.dto):
            request = APIRequestFactory().post('/chat', {}, format='json')
            response = DayiChatView.as_view()(request)

        self.assertTrue(response.streaming)
        self.assertIn('text/event-stream', response['Content-Type'])
        qa_stream.assert_not_called()
        chunks = [chunk.decode() for chunk in response.streaming_content]
        response.close()

        intention = json.loads(chunks[0].removeprefix('data: '))
        self.assertEqual(intention['event'], 'intention_recognition')
        self.assertEqual(intention['task_id'], 123)
        self.assertEqual(chunks[1:], ['data: answer\n\n'])
        self.ensure_available.assert_called_once_with(
            self.message.user, feature_code='qa', scene='normal', platform='pc',
        )
        self.start_consumption.assert_called_once_with(
            message=self.message, feature_code='qa',
        )
