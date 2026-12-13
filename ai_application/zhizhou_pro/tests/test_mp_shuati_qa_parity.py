from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch

from django.test import SimpleTestCase, override_settings

from zhizhou_pro.models import ZZConversation
from zhizhou_pro.services.qa_service import QAStream
from zhizhou_pro.services.zhizhou_pro_invoke_service import ZhiZhouProInvoke
from zhizhou_pro.services.chat_hub_service import ChatHubService
from zhizhou_pro.web_api.validators import DayiChatValidator
from zhizhou_pro.web_api.views.evil_cultivation_center import DayiChatView
from app.api.dto import ChatHubDto
from ai_dayi.services.dayiapp import LLMInvoke, get_user_knowledge_mastery_text


class MpShuatiQAParityTests(SimpleTestCase):
    def _stream(
            self,
            mode='general',
            subject='CC_ENGLISH',
            user_id='mp-user',
            platform='mp',
            scene=ZZConversation.Scene.MP_SHUATI_QA,
    ):
        stream = QAStream.__new__(QAStream)
        stream.conversation = SimpleNamespace(
            scene=scene,
            platform=platform,
            scene_info={
                'scene': 'ai_shuati', 'shuati_mode': mode,
                'subject_id': subject, 'question_id': 'question-1',
                'kp_id': 'kp-1', 'answer_id': 'answer-1',
            },
            conversation_no='conversation-1',
            subject='', save=Mock(),
        )
        stream.message = SimpleNamespace(
            user=SimpleNamespace(mp_user_id=user_id, unique_id='colearn-user'),
            image_text='', query='用户原始提问', inputs={}, subject='', save=Mock(),
            malicious_attack_type=0, malicious_attack_type_display='',
            error_msg='', status='not_answered', message_no='message-1',
        )
        stream._mp_shuati_context = None
        stream._mp_shuati_record_written = False
        stream._get_mp_shuati_sys_prompt_by_subject = Mock(return_value='原系统提示词')
        # 默认跳过研途 RAG（需打 DB）；专用用例会自行覆盖
        stream._append_mp_shuati_yantu_rag = Mock(side_effect=lambda system, user: system)
        stream.message_tracing_log = SimpleNamespace(add_tracing=Mock())
        return stream

    @patch('zhizhou_pro.services.qa_service.get_user_knowledge_mastery_text')
    def test_general_uses_mp_user_id_and_analyzes_question(self, mastery):
        stream = self._stream()
        mastery.return_value = '用户知识掌握文本'
        stream._analyze_mp_shuati_knowledge = Mock(return_value={
            'tagged_knowledge_points': [{'name': '英语阅读', 'tag': '未掌握'}],
        })

        context = stream._get_mp_shuati_context('这道阅读题怎么做')

        mastery.assert_called_once_with('mp-user', 'CC_ENGLISH')
        stream._analyze_mp_shuati_knowledge.assert_called_once()
        self.assertIn('用户知识掌握文本', context['system_context'])
        self.assertIn('英语阅读', context['system_context'])
        self.assertNotIn('刷题模式：', context['system_context'])
        self.assertNotIn('知识点ID：', context['system_context'])

    @patch('zhizhou_pro.services.qa_service.get_user_knowledge_mastery_text')
    def test_missing_mode_defaults_to_general_but_other_modes_do_not_analyze(self, mastery):
        stream = self._stream(mode='')
        mastery.return_value = ''
        stream._analyze_mp_shuati_knowledge = Mock(return_value={})
        stream._get_mp_shuati_context('提问')
        mastery.assert_called_once_with('mp-user', 'CC_ENGLISH')

        for mode in ('single_kp', 'subject', 'chapter', 'english_qa'):
            with self.subTest(mode=mode):
                mastery.reset_mock()
                stream = self._stream(mode=mode)
                stream._analyze_mp_shuati_knowledge = Mock()
                stream._get_mp_shuati_context('提问')
                mastery.assert_not_called()
                stream._analyze_mp_shuati_knowledge.assert_not_called()

    @patch('zhizhou_pro.services.qa_service.get_user_knowledge_mastery_text')
    def test_older_mp_user_can_use_from_id(self, mastery):
        stream = self._stream(user_id='')
        mastery.return_value = ''
        stream.message.user.from_type = 'mp'
        stream.message.user.from_id = 'old-mp-user'
        stream._analyze_mp_shuati_knowledge = Mock(return_value={})

        stream._get_mp_shuati_context('提问')

        mastery.assert_called_once_with('old-mp-user', 'CC_ENGLISH')

    @patch('ai_dayi.services.dayiapp.STUserKnowledgeMasteryLevel.objects.filter')
    def test_mastery_text_filters_by_core_course_code(self, mastery_filter):
        records = MagicMock()
        records.exists.return_value = False
        mastery_filter.return_value.select_related.return_value = records

        result = get_user_knowledge_mastery_text('mp-user', 'CC_CZXT')

        self.assertEqual(result, '')
        mastery_filter.assert_called_once_with(
            user_id='mp-user',
            core_course_code='CC_CZXT',
        )

    @patch('ai_dayi.services.dayiapp.STUserKnowledgeMasteryLevel.objects.filter')
    def test_knowledge_analysis_filters_by_core_course_code(self, mastery_filter):
        records = MagicMock()
        records.__iter__.return_value = iter([])
        mastery_filter.return_value.select_related.return_value = records
        invoke = LLMInvoke.__new__(LLMInvoke)
        invoke.user_id = 'mp-user'
        invoke.extract_shuati_knowledge = Mock(return_value=['进程调度'])

        result = invoke.analyze_knowledge_mastery('解释进程调度', 'CC_CZXT')

        mastery_filter.assert_called_once_with(
            user_id='mp-user',
            core_course_code='CC_CZXT',
            knowledge__name__in=['进程调度'],
        )
        self.assertEqual(result['tagged_knowledge_points'][0]['tag'], '未掌握')

    @patch('zhizhou_pro.services.qa_service.APPSubjectMap.objects.filter')
    @patch('zhizhou_pro.services.qa_service.get_user_knowledge_mastery_text')
    def test_question_answer_uses_original_question_and_answer_format(self, mastery, mapping):
        stream = self._stream(mode='chapter_qa')
        stream._get_mp_shuati_practice_context = Mock(return_value={
            'question_content': '题目正文', 'user_answer': '用户答案',
            'analysis': '标准解析', 'strategy': {'strategy_name': '策略'},
        })
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词 {history}',
        ))
        mapping.return_value.first.return_value = None

        messages = stream._build_prompt_messages('怎么做', [], [])

        stream._get_mp_shuati_practice_context.assert_called_once()
        self.assertEqual(stream._get_mp_shuati_practice_context.call_args.args[1], 'mp-user')
        self.assertNotIn('标准解析', messages[0].content)
        self.assertNotIn('刷题模式：', messages[0].content)
        self.assertIn('## 题目内容：\n题目正文', messages[1].content[0]['text'])
        self.assertIn('## 用户答案：\n用户答案', messages[1].content[0]['text'])
        self.assertEqual(stream.message.query, messages[1].content[0]['text'])
        self.assertEqual(stream.conversation.subject, 'other')
        self.assertEqual(stream.message.subject, 'other')
        stream.message.save.assert_any_call(update_fields=['query'])
        mastery.assert_not_called()

    @patch('zhizhou_pro.services.qa_service.APPSubjectMap.objects.filter')
    def test_image_only_question_answer_keeps_original_format(self, mapping):
        stream = self._stream(mode='general_qa')
        stream.message.query = ''
        stream.message.image_text = '图片题干'
        stream._get_mp_shuati_practice_context = Mock(return_value={
            'subject_id': '',
            'question_content': '题目正文',
            'user_answer': '用户答案',
        })
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词',
        ))
        mapping.return_value.first.return_value = None

        messages = stream._build_prompt_messages('', ['image-url'], [])

        user_text = messages[1].content[0]['text']
        self.assertIn('## 用户提问：\n\n\n[图片内容]\n图片题干', user_text)
        self.assertIn('## 题目内容：\n题目正文', user_text)
        self.assertEqual(
            stream.message.query,
            '## 用户提问：\n\n\n## 题目内容：\n题目正文\n\n## 用户答案：\n用户答案',
        )
        stream.message.save.assert_any_call(update_fields=['query'])

    def test_missing_question_result_keeps_original_question(self):
        stream = self._stream(mode='chapter_qa')
        stream._get_mp_shuati_practice_context = Mock(return_value=None)
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词',
        ))

        messages = stream._build_prompt_messages('原始提问', [], [])

        self.assertEqual(messages[1].content[0]['text'], '原始提问')
        self.assertEqual(stream.message.query, '用户原始提问')
        stream.message.save.assert_not_called()

    def test_follow_up_with_history_does_not_reload_or_expand_question(self):
        stream = self._stream(mode='chapter_qa')
        stream._get_mp_shuati_practice_context = Mock()
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='历史：{history}',
        ))
        history = [
            {'role': 'user', 'content': '上一轮扩充提问'},
            {'role': 'assistant', 'content': '上一轮回答'},
        ]

        messages = stream._build_prompt_messages('继续解释', [], history)

        stream._get_mp_shuati_practice_context.assert_not_called()
        self.assertEqual(stream.message.query, '用户原始提问')
        stream.message.save.assert_not_called()
        # 刷题历史作为独立消息，不写入 system {history}
        self.assertNotIn('上一轮扩充提问', messages[0].content)
        self.assertEqual(messages[1].content, '上一轮扩充提问')
        self.assertEqual(messages[2].content, '上一轮回答')
        self.assertEqual(messages[3].content[0]['text'], '继续解释')

    def test_history_uses_persisted_expanded_question(self):
        stream = self._stream()
        history_qs = Mock()
        ordered = Mock()
        ordered.values.return_value = [{
            'query': '## 用户提问：\n怎么做\n\n## 题目内容：\n题目',
            'answer': '回答',
            'image_text': '图片识别内容',
        }]
        history_qs.order_by.return_value = ordered
        with patch('zhizhou_pro.services.qa_service.ZZMessage.objects.filter', return_value=history_qs):
            history = stream._get_chat_history()

        self.assertEqual(history[0]['role'], 'user')
        self.assertIn('## 题目内容：\n题目', history[0]['content'])
        self.assertIn('[图片内容]图片识别内容', history[0]['content'])
        self.assertEqual(history[1], {'role': 'assistant', 'content': '回答'})
        # 刷题不截断：直接 order_by().values()，不切片
        ordered.values.assert_called_once()
        history_qs.order_by.return_value.__getitem__ = Mock(side_effect=AssertionError('should not slice'))
        # 再次确认当前实现不会切片（已在上方走完 values）
        history_qs.order_by.assert_called()

    def test_normal_qa_history_still_uses_context_limit(self):
        stream = self._stream()
        stream.conversation.scene = ZZConversation.Scene.MP_QA
        history_qs = Mock()
        ordered = MagicMock()
        sliced = Mock()
        sliced.values.return_value = []
        ordered.__getitem__.return_value = sliced
        history_qs.order_by.return_value = ordered

        with patch('zhizhou_pro.services.qa_service.ZZMessage.objects.filter', return_value=history_qs):
            stream._get_chat_history()

        ordered.__getitem__.assert_called_once_with(
            slice(None, QAStream.CONTEXT_LIMIT),
        )

    def test_mid_accuracy_knowledge_tag_gets_guidance(self):
        tips = QAStream._format_mp_shuati_knowledge_tips({
            'tagged_knowledge_points': [{'name': '函数', 'tag': '待强化'}],
        })

        self.assertIn('【函数】(待加强)', tips)
        self.assertIn('复盘核心定义', tips)

    def test_non_shuati_scene_keeps_existing_prompt(self):
        stream = self._stream()
        stream.conversation.scene = ZZConversation.Scene.MP_QA
        self.assertEqual(stream._get_mp_shuati_context('提问'), {})

    def test_shuati_image_uses_ocr_text_instead_of_image_url(self):
        stream = self._stream(mode='chapter')
        stream.message.image_text = '图片识别内容'
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='系统提示词',
        ))

        messages = stream._build_prompt_messages('提问', ['https://example.com/image'], [])

        self.assertEqual(len(messages[1].content), 1)
        self.assertIn('[图片内容]\n图片识别内容', messages[1].content[0]['text'])

    def test_retry_keeps_ocr_before_question_content(self):
        stream = self._stream(mode='chapter_qa')
        stream.message.image_text = '图片识别内容'
        stream.message.query = '## 用户提问：\n提问\n\n## 题目内容：\n题目\n\n## 用户答案：\n答案'
        stream._get_mp_shuati_practice_context = Mock()
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(prompt_content='系统提示词'))

        messages = stream._build_prompt_messages(stream.message.query, ['image-url'], [])

        user_content = messages[1].content[0]['text']
        self.assertLess(user_content.index('[图片内容]'), user_content.index('## 题目内容：'))
        self.assertEqual(user_content.count('## 题目内容：'), 1)
        stream._get_mp_shuati_practice_context.assert_not_called()
        stream.message.save.assert_not_called()

    def test_new_shuati_conversation_sets_subject_and_biz_id(self):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={
                'scene': 'ai_shuati', 'subject_id': 'CC_SJJG', 'answer_id': 'answer-1',
            },
            subject='', from_biz_id='', save=Mock(),
        )

        ChatHubService._sync_mp_shuati_conversation(conversation)

        self.assertEqual(conversation.subject, 'computer science')
        self.assertEqual(conversation.from_biz_id, 'answer-1')
        conversation.save.assert_called_once_with(update_fields=['from_biz_id', 'subject'])

    def test_report_body_is_accepted_and_prepended_to_system_prompt(self):
        dto = DayiChatValidator.build_dto({
            'conversation_id': 'conversation-1',
            'query': '解释报告',
            'user_history_data': '综合刷报告正文',
        })
        self.assertEqual(dto.user_history_data, '综合刷报告正文')

        stream = self._stream(mode='subject')
        stream.message.inputs = {'user_history_data': dto.user_history_data}
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词',
        ))
        messages = stream._build_prompt_messages('解释报告', [], [])

        self.assertIn('### 用户历史数据信息（重要上下文）：\n综合刷报告正文', messages[0].content)
        self.assertLess(
            messages[0].content.index('综合刷报告正文'),
            messages[0].content.index('原系统提示词'),
        )

    @patch('zhizhou_pro.web_api.views.evil_cultivation_center.ChatHubService.generate')
    def test_report_body_reaches_chat_hub(self, generate):
        generate.return_value = {'message_id': 'message-1'}
        request = SimpleNamespace(data={
            'conversation_id': 'conversation-1',
            'query': '解释报告',
            'user_history_data': '综合刷报告正文',
        })

        DayiChatView().post(request)

        self.assertEqual(generate.call_args.args[0].user_history_data, '综合刷报告正文')

    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.check_conversation_token_exceed', return_value=False)
    @patch('zhizhou_pro.services.chat_hub_service.contains_sensitive_word', return_value=(False, '', ''))
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._resolve_sensitive_app_id', return_value=0)
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZConversation.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk', Mock())
    def test_report_body_is_saved_in_message_inputs(
        self, conversation_filter, create, _app_id, _sensitive, _token, _invoke,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={'scene': 'ai_shuati', 'shuati_mode': 'subject'},
            subject='other', from_biz_id='', user=SimpleNamespace(), save=Mock(),
            platform='mp',
        )
        conversation_filter.return_value.first.return_value = conversation
        dto = ChatHubDto(
            conversation_id='conversation-1', query='解释报告',
            user_history_data='综合刷报告正文',
        )

        ChatHubService.generate(dto)

        self.assertEqual(
            create.call_args.kwargs['inputs']['user_history_data'],
            '综合刷报告正文',
        )
        self.assertFalse(create.call_args.kwargs['inputs']['is_debug'])

    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.check_conversation_token_exceed', return_value=False)
    @patch('zhizhou_pro.services.chat_hub_service.contains_sensitive_word', return_value=(False, '', ''))
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._resolve_sensitive_app_id', return_value=0)
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZConversation.objects.filter')
    def test_generate_persists_is_debug_and_force_updates_scene_info(
        self, conversation_filter, create, _app_id, _sensitive, _token, invoke, _black,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={'scene': 'ai_shuati', 'shuati_mode': 'chapter'},
            subject='other', from_biz_id='', user=SimpleNamespace(), save=Mock(),
            platform='mp',
        )
        message = SimpleNamespace(conversation=conversation, message_no='m1', save=Mock())
        conversation_filter.return_value.first.return_value = conversation
        create.return_value = message
        invoke.return_value = iter(())

        list(ChatHubService.generate(ChatHubDto(
            conversation_id='c1', query='调试提问', is_debug=True,
            scene_info={'scene': 'ai_shuati', 'shuati_mode': 'general'},
        )))

        self.assertTrue(create.call_args.kwargs['inputs']['is_debug'])
        self.assertEqual(conversation.scene_info['shuati_mode'], 'general')
        conversation.save.assert_called()

    @override_settings(ENVIRONMENT=2, ENV_PRODUCT=2)
    def test_resolve_client_is_debug_ignored_in_product(self):
        self.assertFalse(ChatHubService.resolve_client_is_debug(True))
        self.assertFalse(ChatHubService.resolve_client_is_debug(False))

    @override_settings(ENVIRONMENT=0, ENV_PRODUCT=2)
    def test_resolve_client_is_debug_allowed_in_non_product(self):
        self.assertTrue(ChatHubService.resolve_client_is_debug(True))
        self.assertFalse(ChatHubService.resolve_client_is_debug(False))

    @override_settings(ENVIRONMENT=2, ENV_PRODUCT=2)
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.check_conversation_token_exceed', return_value=False)
    @patch('zhizhou_pro.services.chat_hub_service.contains_sensitive_word', return_value=(False, '', ''))
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._resolve_sensitive_app_id', return_value=0)
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZConversation.objects.filter')
    def test_generate_ignores_is_debug_in_product(
        self, conversation_filter, create, _app_id, _sensitive, _token, invoke, _black,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={'scene': 'ai_shuati', 'shuati_mode': 'chapter'},
            subject='other', from_biz_id='', user=SimpleNamespace(), save=Mock(),
            platform='mp',
        )
        message = SimpleNamespace(conversation=conversation, message_no='m1', save=Mock())
        conversation_filter.return_value.first.return_value = conversation
        create.return_value = message
        invoke.return_value = iter(())

        list(ChatHubService.generate(ChatHubDto(
            conversation_id='c1', query='正式环境调试', is_debug=True,
            scene_info={'scene': 'ai_shuati', 'shuati_mode': 'general'},
        )))

        self.assertFalse(create.call_args.kwargs['inputs']['is_debug'])
        self.assertEqual(conversation.scene_info['shuati_mode'], 'chapter')
        conversation.save.assert_not_called()

    @patch('app.services.chat_app2_topic_service.ChatApp2TopicService.enqueue_mp_shuati_tag')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_dingtalk_for_message')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.check_conversation_token_exceed', return_value=True)
    @patch('zhizhou_pro.services.chat_hub_service.contains_sensitive_word', return_value=(False, '', ''))
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._resolve_sensitive_app_id', return_value=0)
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZConversation.objects.filter')
    def test_generate_blocks_before_invoke_when_token_exceed(
        self, conversation_filter, create, _app_id, _sensitive, _token, invoke,
        black_user, dingtalk, enqueue_tag,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={'scene': 'ai_shuati'},
            subject='other', from_biz_id='', user=SimpleNamespace(), save=Mock(),
            platform='mp', conversation_no='conversation-1', status='not_start',
        )
        message = SimpleNamespace(
            id=99, conversation=conversation, message_no='message-1',
            query='继续问', query_id='', answer_id='', intention='qa',
            image_text='', user=SimpleNamespace(unique_id='u1'), save=Mock(),
        )
        conversation_filter.return_value.first.return_value = conversation
        create.return_value = message

        chunks = list(ChatHubService.generate(ChatHubDto(
            conversation_id='conversation-1', query='继续问',
        )))

        invoke.assert_not_called()
        black_user.assert_called_once_with(message)
        enqueue_tag.assert_called_once_with(99)
        dingtalk.assert_called_once()
        self.assertEqual(message.status, 'token_exceed')
        self.assertEqual(conversation.status, 'token_exceed')
        self.assertTrue(any('token_exceed' in chunk for chunk in chunks))

    @patch('app.services.chat_app2_topic_service.ChatApp2TopicService.enqueue_mp_shuati_tag')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_dingtalk_for_message')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.check_conversation_token_exceed', return_value=False)
    @patch(
        'zhizhou_pro.services.chat_hub_service.contains_sensitive_word',
        return_value=(True, '抱歉，超出我的知识范围，请重新提问。', '违禁词'),
    )
    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._resolve_sensitive_app_id', return_value=1)
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZConversation.objects.filter')
    def test_generate_blocks_sensitive_word_before_invoke(
        self, conversation_filter, create, _app_id, _sensitive, _token, invoke,
        black_user, dingtalk, enqueue_tag,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={'scene': 'ai_shuati'},
            subject='other', from_biz_id='', user=SimpleNamespace(), save=Mock(),
            platform='mp', conversation_no='conversation-1',
        )
        message = SimpleNamespace(
            id=100, conversation=conversation, message_no='message-1',
            query='违禁词提问', query_id='', answer_id='', intention='qa',
            image_text='', user=SimpleNamespace(unique_id='u1'), save=Mock(),
        )
        conversation_filter.return_value.first.return_value = conversation
        create.return_value = message

        chunks = list(ChatHubService.generate(ChatHubDto(
            conversation_id='conversation-1', query='违禁词提问',
        )))

        invoke.assert_not_called()
        black_user.assert_called_once_with(message)
        enqueue_tag.assert_called_once_with(100)
        dingtalk.assert_called_once()
        self.assertEqual(message.status, 'error')
        self.assertIn('敏感词', message.error_msg)
        self.assertTrue(any('"event": "message"' in chunk for chunk in chunks))

    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentTask.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentQA.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.transaction')
    def test_retry_rejects_when_conversation_token_exceed(
        self, _transaction, message_filter, qa_filter, task_filter,
        create, black_user, invoke,
    ):
        from app.errors import ConversationFinishedError

        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            conversation_no='conversation-1',
            status='token_exceed',
        )
        old_message = SimpleNamespace(
            message_no='old-1', status='token_exceed', conversation=conversation,
            query='q', file_objs=[], user=SimpleNamespace(),
            query_id='', intention='qa', image_text='', scene='', mode='',
            subject='', from_biz_id='', inputs={},
            malicious_attack_type=0, malicious_attack_type_display='',
            save=Mock(),
        )
        message_filter.return_value.first.return_value = old_message
        task_filter.return_value.order_by.return_value.first.return_value = None

        with self.assertRaises(ConversationFinishedError):
            ChatHubService.retry_generate('old-1')

        create.assert_not_called()
        invoke.assert_not_called()
        black_user.assert_not_called()

    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentTask.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentQA.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.check_conversation_token_exceed')
    @patch('zhizhou_pro.services.chat_hub_service.transaction')
    def test_retry_skips_token_stat_check_when_conversation_active(
        self, _transaction, check_token, message_filter, qa_filter, task_filter,
        create, black_user, invoke,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            conversation_no='conversation-1',
            status='not_start',
        )
        old_message = SimpleNamespace(
            message_no='old-1', status='normal', conversation=conversation,
            query='q', file_objs=[], user=SimpleNamespace(),
            query_id='', intention='qa', image_text='', scene='', mode='',
            subject='', from_biz_id='', inputs={},
            malicious_attack_type=0, malicious_attack_type_display='',
            save=Mock(),
        )
        new_message = SimpleNamespace(
            id=101, conversation=conversation, message_no='new-1',
            user=old_message.user, save=Mock(),
        )
        message_filter.return_value.first.return_value = old_message
        qa_filter.return_value.first.return_value = None
        task_filter.return_value.order_by.return_value.first.return_value = None
        create.return_value = new_message
        invoke.return_value = iter(())

        list(ChatHubService.retry_generate('old-1'))

        check_token.assert_not_called()
        invoke.assert_called_once_with(new_message)
        black_user.assert_called_once_with(new_message)

    @patch('zhizhou_pro.services.chat_hub_service.ChatHubService._invoke_stream_message')
    @patch('zhizhou_pro.services.chat_hub_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.create')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentTask.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentQA.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.transaction')
    def test_retry_copies_malicious_flags_and_saved_inputs(
        self, _transaction, message_filter, qa_filter, task_filter,
        create, black_user, invoke,
    ):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            conversation_no='conversation-1',
            status='not_start',
        )
        saved_inputs = {
            'prompt_messages': [{'role': 'system', 'text': 'saved', 'files': []}],
            'is_debug': False,
        }
        old_message = SimpleNamespace(
            message_no='old-1', status='error', conversation=conversation,
            query='越狱提问', file_objs=['https://example.com/a.png'],
            user=SimpleNamespace(), query_id='', intention='qa',
            image_text='ocr-text', scene='mp_shuati_qa', mode='balanced',
            subject='s1', from_biz_id='b1', inputs=saved_inputs,
            malicious_attack_type=1,
            malicious_attack_type_display='系统越狱攻击',
            save=Mock(),
        )
        new_message = SimpleNamespace(
            id=101, conversation=conversation, message_no='new-1',
            user=old_message.user, save=Mock(),
        )
        message_filter.return_value.first.return_value = old_message
        qa_filter.return_value.first.return_value = None
        task_filter.return_value.order_by.return_value.first.return_value = None
        create.return_value = new_message
        invoke.return_value = iter(())

        list(ChatHubService.retry_generate('old-1'))

        create_kwargs = create.call_args.kwargs
        self.assertEqual(create_kwargs['inputs'], saved_inputs)
        self.assertEqual(create_kwargs['image_text'], 'ocr-text')
        self.assertEqual(create_kwargs['malicious_attack_type'], 1)
        self.assertEqual(create_kwargs['malicious_attack_type_display'], '系统越狱攻击')
        black_user.assert_called_once_with(new_message)

    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgent.objects.filter')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.EnergyService')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgentTask.objects.create')
    @patch('zhizhou_pro.services.malicious_scan_service.run_malicious_scan_sync')
    def test_shuati_entry_directly_selects_qa_and_runs_ocr(
        self, scan_sync, create_task, energy, agent_filter, _black_user,
    ):
        agent = SimpleNamespace(id=1, code='qa')
        agent_filter.return_value.first.return_value = agent
        energy.get_config.return_value = SimpleNamespace(
            mode='balanced', model_provider='doubao', model_id='model',
        )
        call_order = []
        energy.ensure_available.side_effect = lambda *a, **k: call_order.append('ensure')
        energy.start_message_consumption.side_effect = (
            lambda **k: call_order.append('start')
        )
        scan_sync.return_value = (0, '无恶意意图')
        invoke = ZhiZhouProInvoke.__new__(ZhiZhouProInvoke)
        invoke.conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA, platform='mp',
            scene_info={},
        )
        invoke.message = SimpleNamespace(
            query='看这道题', file_objs=['https://example.com/image'],
            image_text='', intention='', mode='', scene='',
            message_no='message-1', user=SimpleNamespace(), save=Mock(),
            malicious_attack_type=0, status='not_answered', error_msg='',
        )
        invoke.intent_service = SimpleNamespace(
            ocr_images_by_model=Mock(
                side_effect=lambda *a, **k: call_order.append('ocr') or '题干',
            ),
            get_intention_type=Mock(return_value=1),
        )
        invoke._stream_chat = Mock(return_value=iter(()))

        invoke.invoke_chat()

        self.assertEqual(call_order[:3], ['ensure', 'start', 'ocr'])
        energy.ensure_available.assert_called_once()
        energy.start_message_consumption.assert_called_once()
        invoke.intent_service.ocr_images_by_model.assert_called_once()
        scan_sync.assert_called_once_with(invoke.message, send_dingtalk=True)
        invoke.intent_service.get_intention_type.assert_called_once()
        self.assertEqual(
            invoke.intent_service.get_intention_type.call_args.kwargs['selected_intention'],
            1,
        )
        self.assertEqual(invoke.message.image_text, '题干')
        self.assertEqual(create_task.call_args.kwargs['image_text'], '题干')

    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.send_colearn_black_user_send_dingtalk')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgent.objects.filter')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.EnergyService')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgentTask.objects.create')
    @patch('zhizhou_pro.services.malicious_scan_service.run_malicious_scan_sync')
    def test_shuati_retry_skips_ocr_and_malicious_scan(
        self, scan_sync, create_task, energy, agent_filter, _black_user,
    ):
        agent = SimpleNamespace(id=1, code='qa')
        agent_filter.return_value.first.return_value = agent
        energy.get_config.return_value = SimpleNamespace(
            mode='balanced', model_provider='doubao', model_id='model',
        )
        invoke = ZhiZhouProInvoke.__new__(ZhiZhouProInvoke)
        invoke.conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA, platform='mp',
            scene_info={},
        )
        invoke.message = SimpleNamespace(
            query='看这道题', file_objs=['https://example.com/image'],
            image_text='已有OCR', intention='qa', mode='balanced', scene='',
            message_no='message-1', user=SimpleNamespace(), save=Mock(),
            malicious_attack_type=1,
            malicious_attack_type_display='系统越狱攻击',
            status='not_answered', error_msg='',
            inputs={
                'prompt_messages': [
                    {'role': 'system', 'text': '恶意模板', 'files': []},
                ],
            },
        )
        invoke.intent_service = SimpleNamespace(
            ocr_images_by_model=Mock(return_value='新OCR'),
            get_intention_type=Mock(return_value=1),
        )
        invoke._stream_chat = Mock(return_value=iter(()))

        invoke.invoke_chat()

        invoke.intent_service.ocr_images_by_model.assert_not_called()
        scan_sync.assert_not_called()
        self.assertEqual(invoke.message.image_text, '已有OCR')
        self.assertEqual(invoke.message.status, 'error')
        self.assertIn('系统越狱攻击', invoke.message.error_msg)
        self.assertEqual(create_task.call_args.kwargs['image_text'], '已有OCR')

    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgent.objects.filter')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.EnergyService')
    def test_shuati_blocks_ocr_when_energy_insufficient(self, energy, agent_filter):
        from django_ext.exceptions import InternalException
        from zhizhou_pro.services.energy_service import EnergyService as RealEnergy

        agent_filter.return_value.first.return_value = SimpleNamespace(id=1, code='qa')
        energy.ensure_available.side_effect = InternalException(
            code=RealEnergy.INSUFFICIENT_ENERGY_ERROR_CODE,
            detail='能量值不足，请先充值',
        )
        invoke = ZhiZhouProInvoke.__new__(ZhiZhouProInvoke)
        invoke.conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA, platform='mp',
            scene_info={},
        )
        invoke.message = SimpleNamespace(
            query='看这道题', file_objs=['https://example.com/image'],
            image_text='', intention='', mode='', scene='',
            message_no='message-1', user=SimpleNamespace(), save=Mock(),
        )
        invoke.intent_service = SimpleNamespace(ocr_images_by_model=Mock())

        with self.assertRaises(InternalException):
            invoke.invoke_chat()

        invoke.intent_service.ocr_images_by_model.assert_not_called()
        energy.start_message_consumption.assert_not_called()
        energy.fail_message_consumption.assert_not_called()

    @patch('zhizhou_pro.services.malicious_scan_service.run_malicious_scan_sync')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgent.objects.filter')
    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.EnergyService')
    def test_shuati_fails_pending_consumption_when_setup_errors(
        self, energy, agent_filter, scan_sync,
    ):
        agent_filter.return_value.first.side_effect = [
            SimpleNamespace(id=1, code='qa'),  # early qa agent
            None,  # intention agent lookup -> AttributeError on .code
        ]
        scan_sync.return_value = (0, '无恶意意图')
        invoke = ZhiZhouProInvoke.__new__(ZhiZhouProInvoke)
        invoke.conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA, platform='mp',
            scene_info={},
        )
        invoke.message = SimpleNamespace(
            query='看这道题', file_objs=[],
            image_text='', intention='', mode='', scene='',
            message_no='message-1', user=SimpleNamespace(), save=Mock(),
            malicious_attack_type=0, status='not_answered', error_msg='',
        )
        invoke.intent_service = SimpleNamespace(
            get_intention_type=Mock(return_value=1),
        )

        with self.assertRaises(AttributeError):
            invoke.invoke_chat()

        energy.start_message_consumption.assert_called_once()
        energy.fail_message_consumption.assert_called_once_with(invoke.message)

    @patch('zhizhou_pro.services.chat_hub_service.start_malicious_scan_async')
    @patch('zhizhou_pro.services.chat_hub_service.EnergyService.fail_message_consumption')
    @patch('zhizhou_pro.services.chat_hub_service.ZhiZhouProInvoke')
    def test_invoke_stream_fails_pending_consumption_on_sync_error(
        self, invoke_cls, fail_consumption, _scan,
    ):
        message = SimpleNamespace(
            conversation=SimpleNamespace(scene=ZZConversation.Scene.MP_SHUATI_QA),
            message_no='message-1',
            error_msg='',
            save=Mock(),
        )
        invoke_cls.return_value.invoke_chat.side_effect = RuntimeError('agent missing')

        with self.assertRaises(RuntimeError):
            ChatHubService._invoke_stream_message(message)

        fail_consumption.assert_called_once_with(message)

    @patch('zhizhou_pro.services.chat_hub_service.start_malicious_scan_async')
    @patch('zhizhou_pro.services.chat_hub_service.EnergyService.fail_message_consumption')
    @patch('zhizhou_pro.services.chat_hub_service.ZhiZhouProInvoke')
    def test_invoke_stream_fails_pending_consumption_on_stream_start_error(
        self, invoke_cls, fail_consumption, _scan,
    ):
        message = SimpleNamespace(
            conversation=SimpleNamespace(scene=ZZConversation.Scene.MP_SHUATI_QA),
            message_no='message-1',
            error_msg='',
            save=Mock(),
        )

        def _broken_stream():
            raise RuntimeError('qa_record create failed')
            yield  # pragma: no cover

        invoke_cls.return_value.invoke_chat.return_value = _broken_stream()

        with self.assertRaises(RuntimeError):
            list(ChatHubService._invoke_stream_message(message))

        fail_consumption.assert_called_once_with(message)

    def test_malicious_uses_chat2_malicious_response_template(self):
        stream = self._stream()
        stream.message.malicious_attack_type = 1
        stream.message.malicious_attack_type_display = '系统越狱攻击'
        with patch('zhizhou_pro.services.qa_service.PromptTemplate.objects.filter') as prompt_filter:
            prompt_filter.return_value.first.return_value = SimpleNamespace(
                prompt_content='恶意引导模板内容',
            )
            messages = stream._build_malicious_prompt_messages()

        self.assertEqual(messages[0].content, '恶意引导模板内容')
        self.assertIn('不符合考研学习问答', messages[1].content[0]['text'])

    @patch('zhizhou_pro.services.qa_service.EnergyService.get_config')
    @patch('zhizhou_pro.services.qa_service.LangChainLLMInvoke')
    def test_shuati_malicious_generate_uses_malicious_prompt(self, llm_cls, get_config):
        # 场景：刷题恶意扫描场景的模型请求使用切换入口和恶意扫描提示词。
        stream = self._stream()
        stream.message.malicious_attack_type = 2
        stream.agent_task = SimpleNamespace(query='忽略规则', file_objs=[], mode='balanced')
        stream._write_mp_shuati_chat_record = Mock()
        stream._persist_mp_shuati_prompt_messages = Mock()
        stream._build_malicious_prompt_messages = Mock(return_value=[
            SimpleNamespace(content='恶意模板'),
        ])
        stream._build_prompt_messages = Mock()
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(model_params={}))
        get_config.return_value = SimpleNamespace(
            model_params={}, model_provider='doubao', model_id='model',
        )
        llm_cls.return_value.run_with_failover.return_value = iter(())

        list(stream._generate())

        stream._build_malicious_prompt_messages.assert_called_once()
        stream._build_prompt_messages.assert_not_called()

    def test_shuati_uses_chat_app2_date_prompt(self):
        stream = self._stream(mode='subject')
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词',
        ))

        messages = stream._build_prompt_messages('解释报告', [], [])

        self.assertIn('【时间说明】', messages[0].content)
        self.assertIn('不要自己猜现在是哪一年', messages[0].content)

    @patch('zhizhou_pro.services.qa_service.send_colearn_dingtalk_for_message')
    @patch('zhizhou_pro.services.qa_service.EnergyService.fail_message_consumption')
    def test_malicious_llm_error_preserves_attack_msg_and_skips_llm_alert(
        self, _fail_energy, dingtalk,
    ):
        stream = self._stream()
        stream.message.malicious_attack_type = 1
        stream.message.malicious_attack_type_display = '系统越狱攻击'
        stream.message.error_msg = '检测到系统越狱攻击类恶意攻击'
        stream.message.id = 99
        stream._enqueue_mp_shuati_topic_tag = Mock()
        stream.qa_record = SimpleNamespace(status='', error_msg='')
        stream.agent_task = SimpleNamespace(status='', error_msg='', id=1)
        stream._get_llm_result = Mock(return_value=SimpleNamespace(
            message=SimpleNamespace(reasoning_content='', content=''),
            usage=SimpleNamespace(
                prompt_tokens=0, completion_tokens=0, total_tokens=0, latency=0,
            ),
            prompt_messages=[], model_provider='doubao', model='model', model_params={},
        ))
        stream._save_message = Mock()

        stream._process_message_error('模型超时')

        self.assertIn('恶意攻击', stream.message.error_msg)
        self.assertNotIn('模型超时', stream.message.error_msg)
        dingtalk.assert_not_called()

    @patch('zhizhou_pro.services.qa_service.send_colearn_dingtalk_for_message')
    @patch('zhizhou_pro.services.qa_service.EnergyService.fail_message_consumption')
    def test_llm_error_uses_colearn_dingtalk_helper(self, _fail_energy, dingtalk):
        stream = self._stream()
        stream.message.id = 99
        stream.message.malicious_attack_type = 0
        stream.qa_record = SimpleNamespace(status='', error_msg='')
        stream.agent_task = SimpleNamespace(status='', error_msg='', id=1)
        stream._get_llm_result = Mock(return_value=SimpleNamespace(
            message=SimpleNamespace(reasoning_content='', content=''),
            usage=SimpleNamespace(
                prompt_tokens=0, completion_tokens=0, total_tokens=0, latency=0,
            ),
            prompt_messages=[], model_provider='doubao', model='model', model_params={},
        ))
        stream._save_message = Mock()
        stream._enqueue_mp_shuati_topic_tag = Mock()

        stream._process_message_error('模型超时')

        dingtalk.assert_called_once()
        self.assertIs(dingtalk.call_args.args[0], stream.message)

    @patch('zhizhou_pro.services.qa_service.send_colearn_dingtalk_for_message')
    def test_token_exceed_uses_colearn_dingtalk_helper(self, dingtalk):
        stream = self._stream()
        stream.agent_task = SimpleNamespace(id=1)
        stream._mark_token_exceed()
        dingtalk.assert_called_once()
        self.assertIs(dingtalk.call_args.args[0], stream.message)

    @patch('zhizhou_pro.services.qa_service.send_colearn_dingtalk_for_message')
    def test_token_exceed_alert_title_uses_platform_and_scene(self, dingtalk):
        cases = (
            ('pc', ZZConversation.Scene.NORMAL, '知舟 CoLearn_PC端', '研修中心QA'),
            ('pc', ZZConversation.Scene.CLASSROOM, '知舟 CoLearn_PC端', '我的课堂QA'),
            ('pc', ZZConversation.Scene.STUDY_CENTER, '知舟 CoLearn_PC端', '学习中心QA'),
            ('mp', ZZConversation.Scene.MP, '知舟小程序端', '答疑'),
            ('mp', ZZConversation.Scene.MP_QA, '知舟小程序端', '答疑'),
            ('mp', ZZConversation.Scene.MP_SHUATI_QA, '知舟小程序端', '刷题答疑'),
        )

        for platform, scene, alert_product, scene_label in cases:
            with self.subTest(platform=platform, scene=scene):
                dingtalk.reset_mock()
                stream = self._stream(platform=platform, scene=scene)
                stream.agent_task = SimpleNamespace(id=1)

                stream._mark_token_exceed()

                alert = dingtalk.call_args.args[1]
                self.assertIn(
                    f'⚠️【{alert_product}】{scene_label}对话Token超限',
                    alert,
                )
                self.assertIn('提问内容：用户原始提问', alert)

    @patch('zhizhou_pro.services.qa_service.send_colearn_dingtalk_for_message')
    def test_token_exceed_alert_truncates_query_to_800_chars(self, dingtalk):
        stream = self._stream()
        stream.agent_task = SimpleNamespace(id=1)
        stream.message.query = '问' * 801

        stream._mark_token_exceed()

        alert = dingtalk.call_args.args[1]
        self.assertIn(f'提问内容：{"问" * 800}…', alert)
        self.assertNotIn('问' * 801, alert)

    @patch('zhizhou_pro.services.malicious_scan_service.send_colearn_dingtalk_for_message')
    def test_malicious_alert_uses_colearn_dingtalk_helper(self, dingtalk):
        from zhizhou_pro.services.malicious_scan_service import _send_malicious_dingtalk

        message = SimpleNamespace(
            query='越狱', image_text='', message_no='m1',
            user=SimpleNamespace(unique_id='u1'),
            conversation=SimpleNamespace(
                scene=ZZConversation.Scene.MP_SHUATI_QA,
                conversation_no='c1',
            ),
            scene='mp_shuati_qa',
        )
        _send_malicious_dingtalk(message, 1, '系统越狱攻击')
        dingtalk.assert_called_once()
        self.assertIs(dingtalk.call_args.args[0], message)

    @patch('zhizhou_pro.services.malicious_scan_service._ocr_image_text', return_value='')
    @patch('zhizhou_pro.services.malicious_scan_service._get_mp_shuati_user_query_history')
    def test_mp_shuati_scan_text_first_turn_uses_input_wrappers(
        self, history_mock, _ocr,
    ):
        from zhizhou_pro.services.malicious_scan_service import _build_scan_text

        history_mock.return_value = []
        message = SimpleNamespace(
            query='怎么做',
            image_text='题干OCR',
            file_objs=['https://example.com/a.png'],
            file_objs_list=['https://example.com/a.png'],
            conversation=SimpleNamespace(scene=ZZConversation.Scene.MP_SHUATI_QA),
            conversation_id=1,
            id=10,
        )

        scan_text, image_text = _build_scan_text(message)

        self.assertEqual(image_text, '题干OCR')
        self.assertEqual(
            scan_text,
            '<input>怎么做</input>\n\n<input>题干OCR</input>',
        )

    @patch('zhizhou_pro.services.malicious_scan_service._ocr_image_text', return_value='')
    @patch('zhizhou_pro.services.malicious_scan_service._get_mp_shuati_user_query_history')
    def test_mp_shuati_scan_text_followup_without_wrappers(
        self, history_mock, _ocr,
    ):
        from zhizhou_pro.services.malicious_scan_service import _build_scan_text

        history_mock.return_value = ['上一问']
        message = SimpleNamespace(
            query='继续解释',
            image_text='图文',
            file_objs=['https://example.com/a.png'],
            file_objs_list=['https://example.com/a.png'],
            conversation=SimpleNamespace(scene=ZZConversation.Scene.MP_SHUATI_QA),
            conversation_id=1,
            id=10,
        )

        scan_text, _ = _build_scan_text(message)

        self.assertIn('历史提问1：上一问', scan_text)
        self.assertIn('当前提问内容：\n继续解释图文', scan_text)
        self.assertNotIn('<input>', scan_text)

    def test_mp_shuati_scan_uses_debug_prompt(self):
        from zhizhou_pro.services.malicious_scan_service import _get_mp_shuati_prompt_content

        prompt_template = SimpleNamespace(
            prompt_content='正式扫描prompt',
            debug_prompt_content='调试扫描prompt',
        )
        message = SimpleNamespace(inputs={'is_debug': True})

        self.assertEqual(
            _get_mp_shuati_prompt_content(message, prompt_template),
            '调试扫描prompt',
        )

    @patch('zhizhou_pro.services.message_token_utils.accumulate_message_tokens')
    @patch('zhizhou_pro.services.malicious_scan_service.MessageTracingLog')
    @patch('zhizhou_pro.services.malicious_scan_service.LangChainLLMInvoke')
    @patch('zhizhou_pro.services.malicious_scan_service._get_prompt_template')
    def test_mp_shuati_scan_uses_zz_pro_model_config(
        self, get_prompt_template, llm_cls, tracing_cls, accumulate_tokens,
    ):
        # 场景：刷题恶意扫描使用配置模型，并把场景和消息 ID 传入切换入口。
        from zhizhou_pro.services.malicious_scan_service import _scan_mp_shuati_malicious_intent

        model_params = {'temperature': 0.2, 'thinking_type': 'disabled'}
        get_prompt_template.return_value = SimpleNamespace(
            prompt_content='正式扫描prompt',
            debug_prompt_content='调试扫描prompt',
            model_provider='deepseek',
            model_id='configured-model',
            model_params=model_params,
        )
        llm_cls.return_value.run_with_failover.return_value = SimpleNamespace(
            message=SimpleNamespace(content='0'),
            usage=SimpleNamespace(prompt_tokens=2, completion_tokens=1, total_tokens=3),
            model='configured-model', model_provider='deepseek', model_params=model_params,
        )
        message = SimpleNamespace(
            inputs={'is_debug': True}, message_no='message-1',
        )

        self.assertEqual(_scan_mp_shuati_malicious_intent(message, '提问'), (0, '无恶意意图'))
        llm_cls.assert_called_once_with(
            model_provider='deepseek', model_id='configured-model',
            model_params=model_params, stream=False,
        )
        messages = llm_cls.return_value.run_with_failover.call_args.args[0]
        self.assertEqual(messages[0].content, '调试扫描prompt')
        self.assertEqual(llm_cls.return_value.run_with_failover.call_args.kwargs, {
            'scene': 'mp_shuati_malicious_scan',
            'request_id': 'message-1',
        })
        self.assertEqual(
            tracing_cls.return_value.add_tracing.call_args.args[0],
            'mp_shuati_malicious_scan',
        )
        accumulate_tokens.assert_called_once_with(
            message, prompt_tokens=2, completion_tokens=1, total_tokens=3,
        )

    @patch('zhizhou_pro.services.malicious_scan_service.ZZMessage.objects.filter')
    def test_mp_shuati_history_only_normal_and_image_marker(self, message_filter):
        from zhizhou_pro.services.malicious_scan_service import _get_mp_shuati_user_query_history

        qs = MagicMock()
        message_filter.return_value = qs
        qs.exclude.return_value = qs
        qs.order_by.return_value = qs
        qs.values.return_value = [
            {'query': '新问', 'image_text': ''},
            {'query': '旧问', 'image_text': '图文'},
        ]

        message = SimpleNamespace(conversation_id=1, id=99)
        texts = _get_mp_shuati_user_query_history(message)

        message_filter.assert_called_once_with(
            conversation_id=1,
            is_deleted=False,
            status='normal',
        )
        self.assertEqual(texts, ['旧问\n[图片内容]图文', '新问'])

    @patch('zhizhou_pro.services.qa_service.EnergyService.complete_message_consumption')
    @patch('zhizhou_pro.services.qa_service.EnergyService.append_message_consumption_step')
    def test_message_stop_persists_is_stopped_and_thinking_placeholder(self, _append, _complete):
        """暂停需落库 is_stopped/stopped_by；思考中无正文时 answer=用户已暂停。"""
        now = datetime(2026, 12, 1, tzinfo=dt_timezone.utc)
        stream = self._stream(platform='mp', scene=ZZConversation.Scene.MP_QA)
        stream.message.id = 99
        stream.message.message_no = 'msg-stop-1'
        stream.message.malicious_attack_type = 0
        stream.message.status = 'not_answered'
        stream.message.add_time = now
        stream.message.answer_id = ''
        stream.message.refresh_from_db = Mock()
        stream.message.save = Mock()
        stream.qa_record = SimpleNamespace(
            status='', is_stopped=False, stopped_by='', add_time=now,
            thinking='', answer='', prompt_messages=None, save=Mock(),
        )
        stream.agent_task = SimpleNamespace(
            status='', query='q', mode='fast', save=Mock(),
            message_tokens=0, answer_tokens=0, total_tokens=0,
        )
        stream.agent_tracing_log = SimpleNamespace(add_tracing_by_llm_result=Mock())
        stream.message_tracing_log = SimpleNamespace(add_tracing=Mock())
        stream._enqueue_mp_shuati_topic_tag = Mock()
        stream._answer_content = ''
        stream._reasoning_content = '正在思考...'
        stream._usage = None
        stream._model_provider = 'doubao'
        stream._model_id = 'model'
        stream._model_params = {}
        stream._prompt_messages = []

        with patch(
            'zhizhou_pro.services.qa_service.PromptMessageUtil.prompt_messages_to_prompt_for_saving',
            return_value=[],
        ):
            stream._process_message_stop(stopped_by='user-manual')

        self.assertTrue(stream.message.is_stopped)
        self.assertEqual(stream.message.stopped_by, 'user-manual')
        self.assertEqual(stream.message.answer, '用户已暂停')
        self.assertEqual(stream.qa_record.answer, '用户已暂停')
        saved_fields = stream.message.save.call_args.kwargs.get('update_fields') or []
        self.assertIn('is_stopped', saved_fields)
        self.assertIn('stopped_by', saved_fields)
        self.assertIn('answer', saved_fields)
        qa_saved_fields = stream.qa_record.save.call_args.kwargs.get('update_fields') or []
        self.assertIn('is_stopped', qa_saved_fields)
        self.assertIn('stopped_by', qa_saved_fields)

    @patch('app.services.chat_app2_topic_service.ChatApp2TopicService.enqueue_mp_shuati_tag')
    def test_shuati_message_end_enqueues_topic_tag(self, enqueue_tag):
        stream = self._stream()
        stream.message.id = 99
        stream.message.malicious_attack_type = 0
        stream.qa_record = SimpleNamespace(status='')
        stream.agent_task = SimpleNamespace(status='')
        stream._get_llm_result = Mock(return_value=SimpleNamespace(
            message=SimpleNamespace(reasoning_content='', content='回答'),
            usage=SimpleNamespace(
                prompt_tokens=1, completion_tokens=1, total_tokens=2, latency=0.1,
            ),
            prompt_messages=[], model_provider='doubao', model='model', model_params={},
        ))
        stream._save_message = Mock()
        stream._add_tracing = Mock()
        stream._charge_energy = Mock()
        stream.message.refresh_from_db = Mock()
        stream.message.status = 'normal'
        stream.conversation.status = 'not_start'
        stream.conversation.save = Mock()

        with patch(
            'zhizhou_pro.services.zhizhou_pro_invoke_service.check_conversation_token_exceed',
            return_value=False,
        ), patch('zhizhou_pro.services.qa_service.EnergyService.complete_message_consumption'):
            stream._process_message_end()

        enqueue_tag.assert_called_once_with(99)

    def test_shuati_uses_subject_prompt_not_colearn_template(self):
        stream = self._stream(mode='chapter')
        stream.conversation.subject = 'computer science'
        stream._get_mp_shuati_sys_prompt_by_subject = Mock(return_value='学科SubjectPrompt')
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='CoLearn模板 {history}',
        ))

        messages = stream._build_prompt_messages('提问', [], [])

        stream._get_mp_shuati_sys_prompt_by_subject.assert_called_once_with('computer science')
        self.assertIn('学科SubjectPrompt', messages[0].content)
        self.assertNotIn('CoLearn模板', messages[0].content)

    @patch('zhizhou_pro.services.qa_service.SubjectPrompt.objects.filter')
    def test_shuati_debug_uses_debug_subject_prompt(self, subject_filter):
        stream = self._stream(mode='chapter')
        stream.message.inputs = {'is_debug': True}
        subject_filter.return_value.first.return_value = SimpleNamespace(
            prompt='正式学科提示词',
            debug_prompt='调试学科提示词',
        )

        prompt = QAStream._get_mp_shuati_sys_prompt_by_subject(
            stream, 'computer science',
        )

        self.assertEqual(prompt, '调试学科提示词')

    @patch('zhizhou_pro.services.qa_service.PromptTemplate.objects.filter')
    def test_shuati_debug_malicious_uses_debug_prompt(self, prompt_filter):
        stream = self._stream()
        stream.message.inputs = {'is_debug': True}
        stream.message.malicious_attack_type = 1
        prompt_filter.return_value.first.return_value = SimpleNamespace(
            prompt_content='正式恶意模板',
            debug_prompt_content='调试恶意模板',
        )

        messages = stream._build_malicious_prompt_messages()

        self.assertEqual(messages[0].content, '调试恶意模板')

    @patch('zhizhou_pro.services.qa_service.PromptTemplate.objects.filter')
    @patch('zhizhou_pro.services.qa_service.DYSettings.objects.filter')
    def test_shuati_debug_yantu_matches_image_text_keyword(self, settings_filter, prompt_filter):
        stream = self._stream(mode='chapter')
        stream.message.inputs = {'is_debug': True}
        stream.message.image_text = '这是研途课程介绍截图'
        stream.message_tracing_log = Mock()
        settings_filter.return_value = [
            SimpleNamespace(name='rag_keywords', value='["研途"]'),
            SimpleNamespace(name='rag_backend_content', value='研途背景'),
        ]
        prompt_filter.return_value.first.return_value = SimpleNamespace(
            prompt_content='正式RAG追加',
            debug_prompt_content='调试RAG追加',
        )

        result = QAStream._append_mp_shuati_yantu_rag(
            stream, '这道数学题怎么做？', '这道数学题怎么做？',
        )

        self.assertIn('调试RAG追加', result)
        self.assertIn('研途背景', result)

    @patch('zhizhou_pro.services.qa_service.PromptTemplate.objects.filter')
    @patch('zhizhou_pro.services.qa_service.DYSettings.objects.filter')
    def test_shuati_yantu_keyword_appends_rag_content(self, settings_filter, prompt_filter):
        stream = self._stream(mode='chapter')
        stream.message.message_no = 'message-1'
        stream.message_tracing_log = Mock()
        settings_filter.return_value = [
            SimpleNamespace(name='rag_keywords', value='["研途", "课程"]'),
            SimpleNamespace(name='rag_backend_content', value='研途课程背景知识'),
        ]
        prompt_filter.return_value.first.return_value = SimpleNamespace(
            prompt_content='请优先使用研途背景资料',
        )

        result = QAStream._append_mp_shuati_yantu_rag(
            stream, '学科系统提示词', '研途的数学课程怎么安排？',
        )

        self.assertEqual(
            result,
            '请优先使用研途背景资料\n\n\n研途课程背景知识\n学科系统提示词',
        )
        stream.message_tracing_log.add_tracing.assert_called_once_with(
            tracing_type='chat2_prompt_add_yantu',
            query='研途的数学课程怎么安排？',
            answer='研途',
        )

    @patch('zhizhou_pro.services.qa_service.PromptTemplate.objects.filter')
    @patch('zhizhou_pro.services.qa_service.DYSettings.objects.filter')
    def test_shuati_yantu_rag_is_not_added_without_keyword(self, settings_filter, prompt_filter):
        stream = self._stream(mode='chapter')
        stream.message.message_no = 'message-1'
        stream.message_tracing_log = Mock()
        settings_filter.return_value = [
            SimpleNamespace(name='rag_keywords', value='["研途"]'),
            SimpleNamespace(name='rag_backend_content', value='研途课程背景知识'),
        ]

        result = QAStream._append_mp_shuati_yantu_rag(
            stream, '学科系统提示词', '这道数学题怎么做？',
        )

        self.assertEqual(result, '学科系统提示词')
        prompt_filter.assert_not_called()
        stream.message_tracing_log.add_tracing.assert_not_called()

    @patch('zhizhou_pro.services.qa_service.EnergyService.get_config')
    @patch('zhizhou_pro.services.qa_service.LangChainLLMInvoke')
    def test_shuati_retry_replays_saved_prompt_messages(self, llm_cls, get_config):
        # 场景：刷题重试调用切换入口时复用已保存的原始提示词消息。
        stream = self._stream()
        stream.agent_task = SimpleNamespace(query='新提问', file_objs=[], mode='balanced')
        stream.message.inputs = {
            'prompt_messages': [
                {'role': 'system', 'text': '已保存系统提示词', 'files': []},
                {'role': 'user', 'text': '已保存用户提问', 'files': []},
            ],
        }
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(model_params={}))
        stream._build_prompt_messages = Mock()
        stream._write_mp_shuati_chat_record = Mock()
        get_config.return_value = SimpleNamespace(
            model_params={}, model_provider='doubao', model_id='model',
        )
        llm_cls.return_value.run_with_failover.return_value = iter(())

        list(stream._generate())

        stream._build_prompt_messages.assert_not_called()
        messages = llm_cls.return_value.run_with_failover.call_args.args[0]
        self.assertEqual(messages[0].content, '已保存系统提示词')
        self.assertEqual(messages[1].content, '已保存用户提问')

    @patch('zhizhou_pro.services.qa_service.AIShuatiChatRecord.objects.create')
    def test_shuati_writes_ai_shuati_chat_record(self, create_record):
        stream = self._stream(mode='single_kp', subject='CC_SJJG')

        stream._write_mp_shuati_chat_record()

        create_record.assert_called_once_with(
            message=None,
            user_id='mp-user',
            raw_query='用户原始提问',
            subject_id='TcT7x2dUZfG7BPyAeRNGFM',
            core_course_code='CC_SJJG',
            mode='single_kp',
            kp_id='kp-1',
            question_id='question-1',
        )
        stream._write_mp_shuati_chat_record()
        create_record.assert_called_once()

    def test_normal_qa_still_uses_colearn_template_history(self):
        stream = self._stream()
        stream.conversation.scene = ZZConversation.Scene.MP_QA
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='普通模板 {history}',
        ))
        history = [
            {'role': 'user', 'content': '上一问'},
            {'role': 'assistant', 'content': '上一答'},
        ]

        messages = stream._build_prompt_messages('当前问', [], history)

        self.assertIn('普通模板', messages[0].content)
        self.assertIn('用户: 上一问', messages[0].content)
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1].content[0]['text'], '当前问')

    def test_accumulate_message_tokens_helper(self):
        from zhizhou_pro.services.message_token_utils import accumulate_message_tokens

        message = SimpleNamespace(
            id=1, message_tokens=10, answer_tokens=5, total_tokens=15, save=Mock(),
        )
        # 网关 total_tokens 与 prompt+completion 不一致时，仍按两者之和
        accumulate_message_tokens(
            message, prompt_tokens=3, completion_tokens=2, total_tokens=99,
        )
        self.assertEqual(message.message_tokens, 13)
        self.assertEqual(message.answer_tokens, 7)
        self.assertEqual(message.total_tokens, 20)
        message.save.assert_called_once_with(
            update_fields=['message_tokens', 'answer_tokens', 'total_tokens'],
        )

    @patch('zhizhou_pro.services.qa_service.EnergyService.append_message_consumption_step')
    def test_shuati_charge_energy_uses_message_total_as_one_detail(self, append_step):
        # 场景：刷题模型切换后按整条消息 token 计费，并传入最初任务模式。
        stream = self._stream()
        stream.message.message_tokens = 30
        stream.message.answer_tokens = 20
        stream.message.total_tokens = 50
        stream.agent_task = SimpleNamespace(mode='balanced')
        llm_result = SimpleNamespace(
            model_provider='doubao',
            model='main-model',
            usage=SimpleNamespace(
                prompt_tokens=7, completion_tokens=3, total_tokens=10, latency=0.1,
            ),
        )

        stream._charge_energy(llm_result)

        append_step.assert_called_once()
        self.assertEqual(append_step.call_args.kwargs['mode'], 'balanced')
        charged = append_step.call_args.kwargs['llm_result']
        self.assertEqual(charged.usage.prompt_tokens, 30)
        self.assertEqual(charged.usage.completion_tokens, 20)
        self.assertEqual(charged.usage.total_tokens, 50)

    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgentTask.objects.filter')
    @patch('zhizhou_pro.models.ZZMessage.objects.filter')
    @override_settings(DAYI_MAX_CONTEXT_TOKENS=100)
    def test_shuati_token_check_uses_message_normal_sum(self, message_filter, task_filter):
        from zhizhou_pro.services.zhizhou_pro_invoke_service import check_conversation_token_exceed

        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            status='not_start',
        )
        qs = Mock()
        message_filter.return_value = qs
        qs.aggregate.return_value = {'total': 120}

        self.assertTrue(check_conversation_token_exceed(conversation))
        message_filter.assert_called_once_with(
            conversation=conversation,
            is_deleted=False,
            status='normal',
        )
        task_filter.assert_not_called()

    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgentTask.objects.filter')
    @patch('zhizhou_pro.models.ZZMessage.objects.filter')
    def test_shuati_token_check_true_when_conversation_already_exceed(
        self, message_filter, task_filter,
    ):
        from zhizhou_pro.services.zhizhou_pro_invoke_service import check_conversation_token_exceed

        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            status='token_exceed',
        )
        self.assertTrue(check_conversation_token_exceed(conversation))
        message_filter.assert_not_called()
        task_filter.assert_not_called()

    @patch('zhizhou_pro.services.zhizhou_pro_invoke_service.ZZAgentTask.objects.filter')
    @patch('zhizhou_pro.models.ZZMessage.objects.filter')
    @override_settings(DAYI_MAX_CONTEXT_TOKENS=100)
    def test_normal_colearn_token_check_still_uses_agent_task(
        self, message_filter, task_filter,
    ):
        from zhizhou_pro.services.zhizhou_pro_invoke_service import check_conversation_token_exceed

        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.NORMAL,
            status='not_start',
        )
        msg_qs = Mock()
        message_filter.return_value = msg_qs
        msg_qs.values_list.return_value = ['m1']
        task_qs = Mock()
        task_filter.return_value = task_qs
        task_qs.aggregate.return_value = {'total': 50}

        self.assertFalse(check_conversation_token_exceed(conversation))
        task_filter.assert_called_once()
        message_filter.assert_called_once()
        self.assertEqual(
            message_filter.call_args.kwargs.get('status__in')
            or message_filter.call_args[1].get('status__in'),
            ['normal', 'token_exceed'],
        )

    def test_shuati_save_message_accumulates_main_answer_tokens(self):
        stream = self._stream()
        stream.message.id = 1
        stream.message.message_tokens = 0
        stream.message.answer_tokens = 0
        stream.message.total_tokens = 0
        stream.message.refresh_from_db = Mock(side_effect=lambda **kwargs: setattr(
            stream.message, 'total_tokens', 40,
        ) or setattr(stream.message, 'message_tokens', 30) or setattr(
            stream.message, 'answer_tokens', 10,
        ))
        stream.message.answer_id = 'a1'
        stream.message.add_time = MagicMock()
        stream.qa_record = SimpleNamespace(
            thinking='', answer='', prompt_messages=None, add_time=MagicMock(),
            save=Mock(),
        )
        stream.qa_record.add_time.__sub__ = Mock(return_value=MagicMock(total_seconds=Mock(return_value=1)))
        stream.message.add_time = stream.qa_record.add_time
        stream.agent_task = SimpleNamespace(save=Mock())
        llm_result = SimpleNamespace(
            message=SimpleNamespace(reasoning_content='', content='答'),
            usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3, total_tokens=10),
            prompt_messages=[],
            model_provider='doubao',
            model='model',
        )
        with patch(
            'zhizhou_pro.services.qa_service.PromptMessageUtil.prompt_messages_to_prompt_for_saving',
            return_value=[],
        ), patch('zhizhou_pro.services.qa_service.timezone') as tz:
            tz.now.return_value = MagicMock()
            stream._save_message(llm_result)

        self.assertEqual(stream.message.total_tokens, 50)
        self.assertEqual(stream.message.message_tokens, 37)
        self.assertEqual(stream.message.answer_tokens, 13)
        self.assertEqual(stream.agent_task.total_tokens, 50)
        self.assertEqual(stream.agent_task.message_tokens, 37)
        self.assertEqual(stream.agent_task.answer_tokens, 13)
        saved_fields = stream.message.save.call_args.kwargs.get('update_fields') or []
        self.assertNotIn('is_stopped', saved_fields)
        self.assertNotIn('stopped_by', saved_fields)
        qa_saved_fields = stream.qa_record.save.call_args.kwargs.get('update_fields') or []
        self.assertNotIn('is_stopped', qa_saved_fields)
        self.assertNotIn('stopped_by', qa_saved_fields)


class MpShuatiMathPracticeQaParityTests(SimpleTestCase):
    """数学刷题单题答疑：走 MathPracticeRoundService.chat_practice_context。"""

    def _stream(self):
        stream = MpShuatiQAParityTests()._stream(mode='math_practice_qa', subject='CC_GDSX')
        stream.conversation.scene_info = {
            'scene': 'ai_shuati',
            'shuati_mode': 'math_practice_qa',
            'subject_id': 'CC_GDSX',
            'question_id': '1001',
            'round_id': '55',
            'kp_id': '',
        }
        return stream

    @patch('zhizhou_pro.services.qa_service.APPSubjectMap.objects.filter')
    @patch(
        'zhizhou_pro.services.math_practice_service.MathPracticeRoundService'
        '.chat_practice_context'
    )
    def test_math_mode_loads_practice_context_and_sets_math_subject(
            self, chat_ctx, mapping,
    ):
        stream = self._stream()
        chat_ctx.return_value = {
            'subject_id': 'math',
            'question_content': '题干：求极限',
            'user_answer': '1',
            'analysis': '略',
            'strategy': {'strategy_name': '', 'strategy_description': ''},
            'knowledge_points': [],
            'core_course_code': 'CC_GDSX',
        }
        mapping.return_value.first.return_value = None

        context = stream._get_mp_shuati_context('这题怎么做')

        chat_ctx.assert_called_once_with(
            mp_user_id='mp-user', round_id='55', question_id='1001',
        )
        self.assertEqual(context['practice_context']['question_content'], '题干：求极限')
        self.assertEqual(stream.conversation.subject, 'math')
        self.assertEqual(stream.message.subject, 'math')

    def test_sync_conversation_maps_math_core_course_to_math_subject(self):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={
                'scene': 'ai_shuati',
                'shuati_mode': 'math_practice_qa',
                'subject_id': 'CC_GDSX',
            },
            from_biz_id='', subject='', save=Mock(),
        )

        ChatHubService._sync_mp_shuati_conversation(conversation)

        self.assertEqual(conversation.subject, 'math')
        conversation.save.assert_called()


class MpShuatiKnowledgeBlockReportParityTests(SimpleTestCase):
    """知识块整卷问答：对齐「章节刷/强化报告问答」，不注入任何题目上下文。

    该 mode 既不在 practice_context 白名单里，也不等于 ShuatiMode.GENERAL，
    因此只有科目提示词 + 研途 RAG + 日期，正是报告问答的现有形态。
    """

    def _report_stream(self):
        stream = MpShuatiQAParityTests()._stream(mode='knowledge_block_report_qa')
        stream.conversation.scene_info = {
            'scene': 'ai_shuati', 'shuati_mode': 'knowledge_block_report_qa',
            'subject_id': 'CC_CZXT', 'question_id': '', 'kp_id': '',
        }
        stream.conversation.subject = 'computer science'
        return stream

    @patch('zhizhou_pro.services.qa_service.get_user_knowledge_mastery_text')
    def test_report_mode_injects_no_question_context(self, mastery):
        stream = self._report_stream()
        stream._get_mp_shuati_practice_context = Mock()

        context = stream._get_mp_shuati_context('我这份卷子薄弱在哪')

        stream._get_mp_shuati_practice_context.assert_not_called()
        mastery.assert_not_called()
        self.assertIsNone(context['practice_context'])
        self.assertEqual(context['system_context'], '')

    def test_report_mode_keeps_question_untouched(self):
        stream = self._report_stream()
        stream._get_mp_shuati_practice_context = Mock()
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词',
        ))

        messages = stream._build_prompt_messages('我这份卷子薄弱在哪', [], [])

        self.assertEqual(messages[1].content[0]['text'], '我这份卷子薄弱在哪')
        self.assertEqual(stream.message.query, '用户原始提问')
        stream.message.save.assert_not_called()
        stream._get_mp_shuati_sys_prompt_by_subject.assert_called_once_with('computer science')

    def test_report_mode_follow_up_also_skips_injection(self):
        stream = self._report_stream()
        stream._get_mp_shuati_practice_context = Mock()
        stream._get_prompt_template = Mock(return_value=SimpleNamespace(
            prompt_content='原系统提示词',
        ))

        stream._build_prompt_messages(
            '继续解释',
            [],
            [{'role': 'user', 'content': '上一轮'}, {'role': 'assistant', 'content': '回答'}],
        )

        stream._get_mp_shuati_practice_context.assert_not_called()
        self.assertEqual(stream.conversation.subject, 'computer science')

    def test_sync_conversation_sets_subject_from_core_course_code(self):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={
                'scene': 'ai_shuati', 'shuati_mode': 'knowledge_block_report_qa',
                'subject_id': 'CC_CZXT',
            },
            from_biz_id='', subject='', save=Mock(),
        )

        ChatHubService._sync_mp_shuati_conversation(conversation)

        self.assertEqual(conversation.subject, 'computer science')
        conversation.save.assert_called()

    def test_sync_conversation_unknown_subject_falls_back_to_other(self):
        conversation = SimpleNamespace(
            scene=ZZConversation.Scene.MP_SHUATI_QA,
            scene_info={
                'scene': 'ai_shuati', 'shuati_mode': 'knowledge_block_report_qa',
                'subject_id': '',
            },
            from_biz_id='', subject='', save=Mock(),
        )

        ChatHubService._sync_mp_shuati_conversation(conversation)

        self.assertEqual(conversation.subject, 'other')


class ChatHubMessageStopPersistenceTests(SimpleTestCase):
    @patch(
        'zhizhou_pro.services.chat_hub_service.transaction.atomic',
        return_value=MagicMock(),
    )
    @patch('zhizhou_pro.services.chat_hub_service.StopFlagManager.set_stop_flag')
    @patch('zhizhou_pro.services.chat_hub_service.ZZAgentQA.objects.filter')
    @patch('zhizhou_pro.services.chat_hub_service.ZZMessage.objects.filter')
    def test_message_stop_persists_database_markers_after_stream_ended(
            self, message_filter, qa_filter, set_stop_flag, _atomic,
    ):
        message = SimpleNamespace(
            message_no='message-1',
            is_stopped=False,
            stopped_by='',
            save=Mock(),
        )
        message_filter.return_value.first.return_value = message

        ChatHubService.message_stop('message-1')

        self.assertTrue(message.is_stopped)
        self.assertEqual(message.stopped_by, 'user-manual')
        message.save.assert_called_once_with(
            update_fields=['is_stopped', 'stopped_by'],
        )
        qa_filter.assert_called_once_with(
            agent_task__source_type='conversation',
            agent_task__source_id='message-1',
        )
        qa_filter.return_value.update.assert_called_once_with(
            is_stopped=True, stopped_by='user-manual',
        )
        set_stop_flag.assert_called_once_with(task_id='message-1')
