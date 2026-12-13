import time
from typing import Generator

from langchain_core.messages import BaseMessage

from app.core.invoke_llm import LangChainLlmWrapper
from app.core.model_runtime.entities.llm_entities import LLMResult
from app.core.prompt.utils.prompt_message_util import PromptMessageUtil


class LangChainLLMInvoke:

    def __init__(
            self,
            model_provider: str,
            model_id: str,
            model_params=None,
            stream=True
    ):
        if model_params is None:
            model_params = {}
        self.stream = stream
        self.before_model_request = None
        self.wrapper = LangChainLlmWrapper(
            model_provider=model_provider,
            model_id=model_id,
            model_params=model_params,
            stream=stream
        )

    def run_with_failover(self, prompt_messages, *, scene='', request_id=''):
        """在一次业务步骤内识别调用错误并切换异厂商模型。无明确要求colearn端则使用该逻辑"""
        from zhizhou_pro.services.model_failover_service import (
            ModelFailoverService, resolve_model_mode,
        )

        mode = resolve_model_mode(
            self.wrapper.model_provider, self.wrapper.model_id,
        )

        return ModelFailoverService(
            mode=mode,
            model_provider=self.wrapper.model_provider,
            model_id=self.wrapper.model_id,
            model_params=self.wrapper.model_params,
            stream=self.stream,
            scene=scene,
            request_id=request_id,
        ).run(prompt_messages)

    def run(self, prompt_messages: list[BaseMessage]) -> Generator | LLMResult:
        llm = self.wrapper.get_llm()

        sys_prompt_messages = PromptMessageUtil.langchain_prompt_messages_to_sys_prompt_messages(prompt_messages)
        if self.stream:
            if self.before_model_request is not None:
                self.before_model_request()
            invoke_result = llm.stream(prompt_messages)
            return self.wrapper.handle_stream_response(invoke_result, sys_prompt_messages)
        else:
            start_at = time.perf_counter()
            if self.before_model_request is not None:
                self.before_model_request()
            invoke_result = llm.generate([prompt_messages])
            latency = time.perf_counter() - start_at
            return self.wrapper.handle_non_stream_response(invoke_result, latency, sys_prompt_messages)
