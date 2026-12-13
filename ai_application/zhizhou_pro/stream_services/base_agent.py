import json
import logging
import threading
import time
from typing import Generator, cast

from django.conf import settings

from app.core.model_runtime.entities.llm_entities import LLMResultChunk, LLMResultChunkDelta, LLMUsage, LLMResult
from app.core.prompt.entities import AssistantPromptMessage, PromptMessage
from app.core.utils.stream_latex_tagger import StreamLatexTagger
from zhizhou_pro.models import ZZMessage, ZZAgentQA
from zhizhou_pro.stream_services.stop_flag import StopFlagManager

logger = logging.getLogger(__name__)


class BaseAgentStream:

    def __init__(
            self,
            message: ZZMessage,
            qa_record: ZZAgentQA,
    ):
        self.message = message
        self.qa_record = qa_record

        self.conversation = message.conversation
        self.agent_task = qa_record.agent_task

        self._has_thinking = False
        self._thinking_finished = False

        self._reasoning_content = ''
        self._answer_content = ''

        self._model_provider = ''
        self._model_id = ''
        self._model_params = {}
        self._usage: LLMUsage | None = None
        self._prompt_messages: list[PromptMessage] = []

        self._latex_tagger = StreamLatexTagger()
        self._thinking_latex_tagger = StreamLatexTagger()

    def _check_stream_stop(self) -> bool:
        task_id = self.message.message_no
        return StopFlagManager.check_is_stopped(task_id)

    def _get_custom_content(self, content: str):
        yield LLMResultChunk(
            model_provider='',
            model='',
            model_params={},
            prompt_messages=[],
            delta=LLMResultChunkDelta(
                index=0,
                message=AssistantPromptMessage(content=content)
            ),
        )

    def _process_stream_response(self, generator_response: Generator):
        try:
            is_stopped = False
            for iter_chunk in generator_response:
                iter_chunk = cast(LLMResultChunk, iter_chunk)

                if iter_chunk.model_provider:
                    self._model_provider = iter_chunk.model_provider
                if iter_chunk.model:
                    self._model_id = iter_chunk.model
                if iter_chunk.model_params:
                    self._model_params = iter_chunk.model_params

                if iter_chunk.delta.usage:
                    self._usage = iter_chunk.delta.usage
                if iter_chunk.prompt_messages:
                    self._prompt_messages = iter_chunk.prompt_messages

                delta_reasoning_content = iter_chunk.delta.message.reasoning_content
                delta_text = iter_chunk.delta.message.content

                if not delta_reasoning_content and delta_text is None:
                    continue

                # 流式中止检查
                if self._check_stream_stop():
                    self._process_message_stop(stopped_by='user-manual')
                    if self._has_thinking:
                        yield self._get_thinking_end_chunk(stop_by='user-manual')
                    yield self._get_message_end_chunk(message_status='stopped')
                    is_stopped = True
                    break

                if delta_reasoning_content:
                    self._has_thinking = True
                    self._reasoning_content += delta_reasoning_content
                    for seg in self._thinking_latex_tagger.feed(delta_reasoning_content):
                        yield self._get_thinking_chunk(seg["content"], message_style=seg["message_style"])
                    continue

                if delta_text:
                    if self._has_thinking and not self._thinking_finished:
                        # 表示有思考过程，需要发送thinking_end
                        self._thinking_finished = True
                        yield self._get_thinking_end_chunk()

                    self._answer_content += delta_text
                    for seg in self._latex_tagger.feed(delta_text):
                        yield self._get_message_chunk(seg["content"], message_style=seg["message_style"])

            if not is_stopped:
                for seg in self._thinking_latex_tagger.flush():
                    yield self._get_thinking_chunk(seg["content"], message_style=seg["message_style"])
                for seg in self._latex_tagger.flush():
                    yield self._get_message_chunk(seg["content"])
                self._process_message_end()
                yield self._get_message_end_chunk()
        except Exception as e:
            logger.exception(e)
            logger.error(f'zz_pro_stream_err:{e}')
            self._process_message_error(str(e))
            yield self._get_message_error_chunk(settings.LLM_NETWORK_ERROR_ANSWER)
        except (BrokenPipeError, ConnectionResetError, GeneratorExit):
            logger.warning('zz_pro_stream_connect_reset')

            # 把子线程丢后台继续收完所有内容
            def background_consume():
                self._process_system_exit(generator_response)

            # 启动后台线程，不阻塞主线程
            thread = threading.Thread(target=background_consume, daemon=True)
            thread.start()

            self._process_message_stop(stopped_by='system_exit')

    def _process_system_exit(self, generator_response: Generator):
        for iter_chunk in generator_response:
            iter_chunk = cast(LLMResultChunk, iter_chunk)
            if iter_chunk.model_provider:
                self._model_provider = iter_chunk.model_provider
            if iter_chunk.model:
                self._model_id = iter_chunk.model
            if iter_chunk.model_params:
                self._model_params = iter_chunk.model_params

            if iter_chunk.delta.usage:
                self._usage = iter_chunk.delta.usage
            if iter_chunk.prompt_messages:
                self._prompt_messages = iter_chunk.prompt_messages

            delta_reasoning_content = iter_chunk.delta.message.reasoning_content
            delta_text = iter_chunk.delta.message.content

            if not delta_reasoning_content and delta_text is None:
                continue

            if delta_reasoning_content:
                self._has_thinking = True
                self._reasoning_content += delta_reasoning_content
                continue

            if delta_text:
                if self._has_thinking and not self._thinking_finished:
                    # 表示有思考过程，需要发送thinking_end
                    self._thinking_finished = True
                self._answer_content += delta_text

        self._process_message_stop(stopped_by='system_exit')

    def _get_llm_result(self) -> LLMResult:
        # 暂停/异常收尾时流式可能尚未带回 usage，避免 None 导致落库失败
        usage = self._usage or LLMUsage.empty_usage()
        is_answer_token_exceed = LLMResult.judge_answer_token_exceed(self._model_params, usage)
        return LLMResult(
            model_provider=self._model_provider,
            model=self._model_id or '',
            model_params=self._model_params,
            prompt_messages=self._prompt_messages,
            message=AssistantPromptMessage(
                content=self._answer_content, reasoning_content=self._reasoning_content
            ),
            usage=usage,
            is_answer_token_exceed=is_answer_token_exceed
        )

    def _process_message_stop(self, stopped_by):
        pass

    def _process_message_end(self):
        pass

    def _process_message_error(self, error_msg):
        pass

    def _get_thinking_chunk(self, content, message_style: str = 'text'):
        new_thinking_chunk = {
            "event": "thinking",
            "created_at": int(time.time()),
            "answer": '',
            "reasoning_content": content,
            "message_style": message_style,
            "conversation_id": self.conversation.conversation_no,
            "message_id": self.message.message_no,
            "task_id": self.agent_task.id,
        }
        chunk_str = json.dumps(new_thinking_chunk, ensure_ascii=False)
        return f'data: {chunk_str}\n\n'

    def _get_thinking_end_chunk(self, stop_by='normal'):
        chunk = {
            "event": "thinking_end",
            "stop_by": stop_by,
            "created_at": int(time.time()),
            "conversation_id": self.message.conversation.conversation_no,
            "message_id": self.message.message_no,
            "task_id": self.agent_task.id,
        }
        chunk_str = json.dumps(chunk, ensure_ascii=False)
        return f'data: {chunk_str}\n\n'

    def _get_message_chunk(self, content, message_style: str = 'text'):
        chunk = {
            "event": "message",
            "created_at": int(time.time()),
            "answer": content,
            "reasoning_content": '',
            "message_style": message_style,
            "conversation_id": self.conversation.conversation_no,
            "message_id": self.message.message_no,
            "task_id": self.agent_task.id,
        }
        chunk_str = json.dumps(chunk, ensure_ascii=False)
        return f'data: {chunk_str}\n\n'

    def _get_message_end_chunk(
            self,
            message_status: str = 'normal',
            tips: str = ''
    ):
        chunk = {
            "event": "message_end",
            "created_at": int(time.time()),
            "intention": self.agent_task.agent_code,
            "answer": '',
            "conversation_id": self.message.conversation.conversation_no,
            "message_id": self.message.message_no,
            "task_id": self.agent_task.id,
            "message_status": message_status,
            "tips": tips,
            "query_id": self.message.query_id or "",
            "answer_id": self.message.answer_id or ""
        }
        chunk_str = json.dumps(chunk, ensure_ascii=False)
        return f'data: {chunk_str}\n\n'

    def _get_message_error_chunk(self, err: str):
        return self._get_message_end_chunk(
            message_status='error',
            tips=err
        )
