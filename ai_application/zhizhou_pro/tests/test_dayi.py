from unittest.mock import patch

from django.test import TestCase
from django.urls import resolve
from rest_framework.test import APIClient

from zhizhou_pro.models import ZZAgent, ZZAgentQA, ZZAgentTask, ZZConversation, ZZMessage, ZZUser
from zhizhou_pro.stream_services.stop_flag import StopFlagManager
from zhizhou_pro.web_api.services.auth_service import AuthService
from zhizhou_pro.web_api.urls import urlpatterns


class DayiEndpointTests(TestCase):
    prefix = '/web_api/zhizhou_pro/'

    def setUp(self):
        self.user = ZZUser.objects.create(unique_id=ZZUser.gen_unique_id())
        self.client = APIClient()
        token = AuthService._encode_token(self.user.unique_id, self.user.token_version, 3600)
        self.client.credentials(HTTP_WEB_TOKEN=token)

    def post(self, path, **data):
        return self.client.post(self.prefix + path, data, format='json')

    def test_only_four_routes_and_all_require_login(self):
        routes = {
            'dayi/conversation_add', 'stream/dayi/chat',
            'stream/dayi/message_stop', 'stream/dayi/message_retry',
        }
        self.assertEqual({str(pattern.pattern) for pattern in urlpatterns}, routes)
        self.client.credentials()
        for path in routes:
            with self.subTest(path=path):
                self.assertEqual(resolve(self.prefix + path).func.cls.__name__[:4], 'Dayi')
                self.assertEqual(self.post(path).json()['code'], 41101)

    @patch('zhizhou_pro.web_api.views.evil_cultivation_center.maybe_flush_guihua_session_memory_on_new_conversation')
    def test_planning_priority_and_web_token_renewal(self, flush):
        result = self.post('dayi/conversation_add', is_guihua_chat=True, scene='normal',
                           source='school_guide', scene_info={'subject_id': 'test'})
        self.assertEqual(result['X-Web-Token-Renew-State'], 'renewed')
        self.assertTrue(result['X-Web-Token'])
        number = result.json()['data']['conversation_id']
        row = ZZConversation.objects.get(conversation_no=number)
        self.assertEqual(row.scene, 'openclaw_guihua_chat')
        self.assertEqual(row.scene_info, {'subject_id': 'test', 'source': 'school_guide'})
        flush.assert_called_once_with(self.user, number)

    def test_reject_photo_creation_empty_query_and_foreign_preparation(self):
        self.assertNotEqual(self.post('dayi/conversation_add', scene='mp_photo_study').json()['code'], 0)
        other = ZZUser.objects.create(unique_id=ZZUser.gen_unique_id())
        ZZConversation.objects.create(user=other, conversation_no='other', scene='mp', platform='mp')
        for extra in ({}, {'query': 'test', 'prepare_id': 'p'}):
            result = self.post('stream/dayi/chat', conversation_id='other', **extra)
            self.assertNotEqual(result.json()['code'], 0)
        self.assertFalse(ZZMessage.objects.exists())

    @patch('zhizhou_pro.services.chat_hub_service.start_malicious_scan_async')
    @patch('zhizhou_pro.services.chat_hub_service.ZhiZhouProInvoke.invoke_chat')
    def test_send_stop_and_retry_without_task_id(self, invoke, scan):
        invoke.side_effect = [iter(['data: first\n\n']), iter(['data: retry\n\n'])]
        number = self.post('dayi/conversation_add', conversation_name='test').json()['data']['conversation_id']
        row = ZZConversation.objects.get(conversation_no=number)
        self.assertEqual((row.user, row.scene, row.platform), (self.user, 'normal', 'pc'))
        result = self.post('stream/dayi/chat', conversation_id=number, query='test', query_id='q1')
        self.assertTrue(result.streaming)
        self.assertEqual(result['Cache-Control'], 'no-cache')
        self.assertEqual(b''.join(result.streaming_content), b'data: first\n\n')
        message = ZZMessage.objects.get(conversation=row)
        agent = ZZAgent.objects.create(code='qa')
        task = ZZAgentTask.objects.create(agent=agent, agent_code='qa', source_id=message.message_no)
        qa = ZZAgentQA.objects.create(agent=agent, agent_task=task, agent_code='qa')

        self.assertEqual(self.post('stream/dayi/message_stop', message_id=message.message_no).json()['code'], 0)
        message.refresh_from_db()
        qa.refresh_from_db()
        self.assertTrue(message.is_stopped and qa.is_stopped)
        self.assertTrue(StopFlagManager.check_is_stopped(message.message_no))

        result = self.post('stream/dayi/message_retry', message_id=message.message_no)
        self.assertEqual(b''.join(result.streaming_content), b'data: retry\n\n')
        for item in (message, task, qa):
            item.refresh_from_db()
            self.assertEqual(item.status, 'replaced')
        new = ZZMessage.objects.exclude(pk=message.pk).get()
        self.assertEqual((new.conversation_id, new.query, new.query_id), (row.pk, 'test', 'q1'))
        self.assertEqual(scan.call_count, 2)

    def test_miniapp_defaults_and_user_sync(self):
        import base64
        import json
        from zhizhou_pro.models import ZZUserAuth

        ZZUserAuth.objects.create(user=self.user, identity_type='wx_mp', unionid='union-test')
        info = json.dumps({'wx_union_id': 'union-test', 'mp_user_id': '77'})
        self.client.credentials(HTTP_X_CLIENT_SOURCE='mp',
                                HTTP_X_MINIAPP_USER_INFO=base64.b64encode(info.encode()).decode())
        result = self.post('dayi/conversation_add')
        self.assertEqual(result['X-Web-Token-Renew-State'], 'mp_source')
        row = ZZConversation.objects.get(conversation_no=result.json()['data']['conversation_id'])
        self.assertEqual((row.user_id, row.scene, row.platform), (self.user.pk, 'mp', 'mp'))
        self.assertEqual(row.user.mp_user_id, '77')
