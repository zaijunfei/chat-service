from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from zhizhou_pro.services.openclaw_chat_service import OpenClawChatStream


@override_settings(
    OPENCLAW_AGENT_NUM_PER_GATEWAY=150,
)
class OpenClawChatStreamTests(SimpleTestCase):
    @staticmethod
    def _build_stream(*, query='', image_text='', image_urls=None):
        message = SimpleNamespace(
            query=query,
            image_text=image_text,
            file_objs_list=image_urls or [],
            conversation=SimpleNamespace(conversation_no='conversation-1'),
        )
        return OpenClawChatStream(
            message,
            SimpleNamespace(agent_task=SimpleNamespace(id=123, mode='fast')),
        )

    def test_build_input_keeps_plain_text_for_text_only_message(self):
        stream = self._build_stream(query='制定考研规划')

        self.assertEqual(stream._build_input(), '制定考研规划')

    def test_build_input_uses_responses_image_format(self):
        stream = self._build_stream(
            query='根据截图调整规划',
            image_text='截图中的课程表',
            image_urls=['https://example.com/schedule.png'],
        )

        self.assertEqual(stream._build_input(), [{
            'type': 'message',
            'role': 'user',
            'content': [
                {
                    'type': 'input_text',
                    'text': '根据截图调整规划\n[图片内容]截图中的课程表',
                },
                {
                    'type': 'input_image',
                    'source': {
                        'type': 'url',
                        'url': 'https://example.com/schedule.png',
                    },
                },
            ],
        }])

    def test_build_input_supports_image_only_message(self):
        stream = self._build_stream(
            image_urls=['https://example.com/schedule.png'],
        )

        self.assertEqual(stream._build_input(), [{
            'type': 'message',
            'role': 'user',
            'content': [{
                'type': 'input_image',
                'source': {
                    'type': 'url',
                    'url': 'https://example.com/schedule.png',
                },
            }],
        }])

    @patch('zhizhou_pro.services.openclaw_chat_service.requests.post')
    @patch('zhizhou_pro.services.openclaw_chat_service.EnergyService.get_config')
    @patch(
        'zhizhou_pro.services.openclaw_chat_service.StopFlagManager.check_is_stopped',
        return_value=False,
    )
    def test_does_not_override_agent_default_model_in_openclaw_header(
        self, check_is_stopped, get_config, post
    ):
        get_config.return_value = SimpleNamespace(
            model_provider='qwen', model_id='qwen3.6-plus'
        )
        response = Mock()
        response.iter_lines.return_value = [
            'data: {"type":"response.completed","response":{"usage":{}}}'
        ]
        post.return_value = response

        message = SimpleNamespace(
            query='解释一下量子纠缠',
            image_text='',
            user=SimpleNamespace(
                id=1, openclaw_agent_status='active',
                openclaw_agent_id='openclaw/guihua3', from_type='zhizhou_pro',
            ),
            user_id=1,
            conversation=SimpleNamespace(conversation_no='conversation-1'),
            message_no='message-1',
        )
        qa_record = SimpleNamespace(
            agent_task=SimpleNamespace(id=123, mode='fast'),
        )
        stream = OpenClawChatStream(message, qa_record)
        stream._BUFFER_WAIT_SECONDS = 0
        stream._start_first_response_timer = Mock()
        stream._cancel_first_response_timer = Mock()
        stream._process_end = Mock()
        stream._get_message_end_chunk = Mock(return_value='')

        with patch(
            'zhizhou_pro.services.openclaw_chat_service.'
            'OpenClawAgentLifecycleService.get_agent_for_message_with_provision_state',
            return_value=('openclaw/guihua3', 'http://gateway.example.com', False),
        ) as get_agent:
            list(stream._stream_openclaw())

        _, request_kwargs = post.call_args
        get_agent.assert_called_once_with(message.user)
        self.assertNotIn('x-openclaw-model', request_kwargs['headers'])
        self.assertEqual(
            request_kwargs['json']['model'], 'openclaw/guihua3'
        )

    @patch('zhizhou_pro.services.openclaw_chat_service.requests.post')
    @patch('zhizhou_pro.services.openclaw_chat_service.EnergyService.get_config')
    @patch(
        'zhizhou_pro.services.openclaw_chat_service.StopFlagManager.check_is_stopped',
        return_value=False,
    )
    def test_does_not_add_deepseek_model_header_when_override_is_disabled(
        self, check_is_stopped, get_config, post
    ):
        get_config.return_value = SimpleNamespace(
            model_provider='deepseek', model_id='deepseek-chat'
        )
        response = Mock()
        response.iter_lines.return_value = [
            'data: {"type":"response.completed","response":{"usage":{}}}'
        ]
        post.return_value = response

        message = SimpleNamespace(
            query='制定考研规划',
            image_text='',
            user=SimpleNamespace(
                id=1, openclaw_agent_status='active',
                openclaw_agent_id='openclaw/guihua3', from_type='openclaw_open_api',
            ),
            user_id=1,
            conversation=SimpleNamespace(conversation_no='conversation-1'),
            message_no='message-1',
        )
        qa_record = SimpleNamespace(agent_task=SimpleNamespace(id=123, mode='fast'))
        stream = OpenClawChatStream(message, qa_record)
        stream._BUFFER_WAIT_SECONDS = 0
        stream._start_first_response_timer = Mock()
        stream._cancel_first_response_timer = Mock()
        stream._process_end = Mock()
        stream._get_message_end_chunk = Mock(return_value='')

        with patch(
            'zhizhou_pro.services.openclaw_chat_service.'
            'OpenClawAgentLifecycleService.get_agent_for_message_with_provision_state',
            return_value=('openclaw/guihua3', 'http://gateway.example.com', False),
        ) as get_agent:
            list(stream._stream_openclaw())

        _, request_kwargs = post.call_args
        get_agent.assert_called_once_with(message.user)
        self.assertNotIn('x-openclaw-model', request_kwargs['headers'])
        self.assertEqual(stream._actual_model_provider, 'deepseek')

    def test_open_api_user_skips_profile_extract_trigger(self):
        message = SimpleNamespace(
            user=SimpleNamespace(from_type='openclaw_open_api'),
            message_no='message-1',
            conversation=SimpleNamespace(conversation_no='conversation-1'),
        )
        stream = OpenClawChatStream(message, SimpleNamespace(agent_task=Mock()))

        self.assertIsNone(stream._trigger_profile_extract_on_message_end())

    def test_open_api_user_skips_charge_model(self):
        from zhizhou_pro.services.energy_service import EnergyService

        with patch.object(EnergyService, 'get_config') as get_config:
            result = EnergyService.charge_model(
                user=SimpleNamespace(from_type='openclaw_open_api'),
                feature_code='openclaw_guihua_chat',
                mode='',
                model_provider='',
                model_id='',
                platform='pc', input_tokens=0,
                output_tokens=0,
            )

        self.assertIsNone(result)
        get_config.assert_not_called()
