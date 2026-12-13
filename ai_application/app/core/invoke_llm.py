import time
from typing import Generator

from django.conf import settings
from langchain_core.messages import AIMessage
from langchain_core.outputs import LLMResult as LC_LLMResult

from app.core.langchain_openai_thinking import ChatOpenAIThinking

from app.core.model_runtime.entities.llm_entities import LLMResult, LLMUsage, LLMResultChunk, LLMResultChunkDelta

from app.core.prompt.entities import PromptMessage, AssistantPromptMessage

from app.core.utils.latex_utils import replace_latex, ensure_block_formula_newlines


class LangChainLlmWrapper:

    def __init__(
            self,
            model_provider: str,
            model_id: str,
            model_params=None,
            stream: bool = True
    ):
        if model_params is None:
            model_params = {}
        self.model_provider = model_provider
        self.model_id = model_id
        self.model_params = model_params

        temperature = model_params.get('temperature')
        max_tokens = model_params.get('max_tokens')
        thinking_type = model_params.get('thinking_type', 'enabled')
        reasoning_effort = model_params.get('reasoning_effort', 'medium')
        model_kwargs_dict = {}
        is_qwen_model = (
            model_provider == 'qwen'
            or (model_provider == 'tongyi' and model_id.lower().startswith('qwen'))
        )
        if is_qwen_model and str(reasoning_effort or '').strip().lower() == 'minimal':
            thinking_type = 'disabled'

        if model_provider == 'doubao':
            openai_api_key = settings.DOUBAO_API_KEY
            openai_api_base = settings.DOUBAO_API_BASE
            if stream:
                model_kwargs_dict['stream_options'] = {"include_usage": True}

            if thinking_type == 'disabled':
                reasoning_effort = None
        elif model_provider == 'deepseek':
            openai_api_key = settings.DEEPSEEK_API_KEY
            openai_api_base = settings.DEEPSEEK_API_BASE
        else:
            openai_api_key = settings.DASHSCOPE_API_KEY
            openai_api_base = settings.TONGYI_API_BASE
            reasoning_effort = None

        # 传入OpenAI SDK中不支持的字段，可以通过 extra_body 字典传入，如开关模型是否深度思考的 thinking 字段。
        # ChatOpenAIThinking已经有逻辑修改，此处就不再添加别的逻辑
        # if thinking_type:
        #     model_kwargs_dict['extra_body'] = {"thinking": {"type": thinking_type}}

        if reasoning_effort:
            model_kwargs_dict['reasoning_effort'] = reasoning_effort

        self.llm = ChatOpenAIThinking(
            openai_api_key=openai_api_key,
            openai_api_base=openai_api_base,
            model_name=model_id,
            temperature=temperature,
            max_tokens=max_tokens,
            thinking_type=thinking_type,
            use_enable_thinking=is_qwen_model,
            model_kwargs=model_kwargs_dict,
        )

    def get_llm(self):
        return self.llm

    def handle_non_stream_response(
            self,
            lc_result: LC_LLMResult | AIMessage,
            latency: float,
            prompt_messages=None
    ) -> LLMResult:
        if prompt_messages is None:
            prompt_messages = []

        if isinstance(lc_result, LC_LLMResult):
            full_answer = lc_result.generations[0][0].text

            additional_kwargs = lc_result.generations[0][0].message.additional_kwargs
            reasoning_content = additional_kwargs.get('reasoning_content', '')

            token_usage = lc_result.llm_output.get("token_usage", {})
            message_tokens = token_usage.get("prompt_tokens", 0)
            answer_tokens = token_usage.get("completion_tokens", 0)
            total_tokens = token_usage.get("total_tokens", 0)
        else:
            full_answer = lc_result.content

            additional_kwargs = lc_result.additional_kwargs
            reasoning_content = additional_kwargs.get('reasoning_content', '')

            token_usage = lc_result.response_metadata.get("token_usage", {})
            message_tokens = token_usage.get("prompt_tokens", 0)
            answer_tokens = token_usage.get("completion_tokens", 0)
            total_tokens = token_usage.get("total_tokens", 0)

        usage = LLMUsage(
            prompt_tokens=message_tokens,
            completion_tokens=answer_tokens,
            total_tokens=total_tokens,
            latency=latency
        )

        # 处理LaTeX公式
        answer = replace_latex(full_answer)
        answer = ensure_block_formula_newlines(answer)

        return LLMResult(
            model_provider=self.model_provider,
            model=self.model_id,
            model_params=self.model_params,
            message=AssistantPromptMessage(content=answer, reasoning_content=reasoning_content),
            prompt_messages=prompt_messages,
            usage=usage,
            is_success=True,
        )

    def handle_stream_response(self, response_generator: Generator, prompt_messages: list[PromptMessage]) -> Generator:
        started_at = time.perf_counter()

        full_reasoning_content = ''
        full_assistant_content = ""

        has_thinking = False
        thinking_finished = False
        reasoning_content = ''

        prompt_tokens = 0
        completion_tokens = 0
        final_chunk = LLMResultChunk(
            model_provider=self.model_provider,
            model=self.model_id,
            model_params=self.model_params,
            prompt_messages=prompt_messages,
            delta=LLMResultChunkDelta(
                index=0,
                message=AssistantPromptMessage(content=" ")
            ),
        )

        # 豆包需要处理latex公式
        is_last_cut = False
        temp_exp_str = ''

        # 处理块公式 $$ 跨chunk的情况
        is_last_dollar = False
        temp_dollar_str = ''

        start_index = 0
        for chunk in response_generator:
            if hasattr(chunk, "usage_metadata") and chunk.usage_metadata:
                usage = chunk.usage_metadata

                prompt_tokens = usage.get("input_tokens", 0)
                completion_tokens = usage.get("output_tokens", 0)

            if 'reasoning_content' in chunk.additional_kwargs:
                has_thinking = True
                reasoning_chunk_content = chunk.additional_kwargs.get('reasoning_content', '')

                # 处理公式转换
                if is_last_cut:
                    reasoning_chunk_content = f'{temp_exp_str}{reasoning_chunk_content}'
                    is_last_cut = False
                    temp_exp_str = ''
                if reasoning_chunk_content and reasoning_chunk_content[-1] == '\\':
                    is_last_cut = True
                    temp_exp_str = reasoning_chunk_content
                    continue
                reasoning_chunk_content = replace_latex(reasoning_chunk_content)

                # 处理块公式 $$ 跨chunk
                if is_last_dollar:
                    reasoning_chunk_content = f'{temp_dollar_str}{reasoning_chunk_content}'
                    is_last_dollar = False
                    temp_dollar_str = ''
                if reasoning_chunk_content and reasoning_chunk_content[-1] == '$':
                    is_last_dollar = True
                    temp_dollar_str = reasoning_chunk_content
                    continue
                reasoning_chunk_content = ensure_block_formula_newlines(reasoning_chunk_content)

                full_reasoning_content += reasoning_chunk_content

                assistant_thinking_message = AssistantPromptMessage(
                    content='', reasoning_content=reasoning_chunk_content
                )
                yield LLMResultChunk(
                    model_provider=self.model_provider,
                    model=self.model_id,
                    model_params=self.model_params,
                    prompt_messages=prompt_messages,
                    delta=LLMResultChunkDelta(
                        index=start_index,
                        message=assistant_thinking_message,
                        usage=LLMUsage.empty_usage(),
                    ),
                )
                start_index += 1
                continue

            if chunk.content:
                if has_thinking and not thinking_finished:
                    thinking_finished = True

                    # 处理豆包公式渲染，剩余数据处理
                    if temp_exp_str:
                        reasoning_content = f'{reasoning_content}{temp_exp_str}'
                        is_last_cut = False
                        temp_exp_str = ''

                        assistant_thinking_message = AssistantPromptMessage(
                            content='', reasoning_content=reasoning_content
                        )
                        yield LLMResultChunk(
                            model_provider=self.model_provider,
                            model=self.model_id,
                            model_params=self.model_params,
                            prompt_messages=prompt_messages,
                            delta=LLMResultChunkDelta(
                                index=start_index,
                                message=assistant_thinking_message,
                                usage=LLMUsage.empty_usage(),
                            ),
                        )
                        start_index += 1

                    # 处理块公式$$跨chunk，剩余数据处理
                    if temp_dollar_str:
                        remaining_reasoning = ensure_block_formula_newlines(temp_dollar_str)
                        is_last_dollar = False
                        temp_dollar_str = ''

                        assistant_thinking_message = AssistantPromptMessage(
                            content='', reasoning_content=remaining_reasoning
                        )
                        yield LLMResultChunk(
                            model_provider=self.model_provider,
                            model=self.model_id,
                            model_params=self.model_params,
                            prompt_messages=prompt_messages,
                            delta=LLMResultChunkDelta(
                                index=start_index,
                                message=assistant_thinking_message,
                                usage=LLMUsage.empty_usage(),
                            ),
                        )
                        start_index += 1

                resp_content = chunk.content

                # 处理公式转换
                if is_last_cut:
                    resp_content = f'{temp_exp_str}{resp_content}'
                    is_last_cut = False
                    temp_exp_str = ''
                if resp_content and resp_content[-1] == '\\':
                    is_last_cut = True
                    temp_exp_str = resp_content
                    continue
                resp_content = replace_latex(resp_content)

                # 处理块公式 $$ 跨chunk
                if is_last_dollar:
                    resp_content = f'{temp_dollar_str}{resp_content}'
                    is_last_dollar = False
                    temp_dollar_str = ''
                if resp_content and resp_content[-1] == '$':
                    is_last_dollar = True
                    temp_dollar_str = resp_content
                    continue
                resp_content = ensure_block_formula_newlines(resp_content)

                full_assistant_content += resp_content

                assistant_prompt_message = AssistantPromptMessage(content=resp_content or "")
                yield LLMResultChunk(
                    model_provider=self.model_provider,
                    model=self.model_id,
                    model_params=self.model_params,
                    prompt_messages=prompt_messages,
                    delta=LLMResultChunkDelta(
                        index=start_index,
                        message=assistant_prompt_message,
                        usage=LLMUsage.empty_usage(),
                    ),
                )
                start_index += 1

        # 处理豆包公式渲染，剩余数据处理
        if temp_exp_str:
            full_assistant_content = f'{full_assistant_content}{temp_exp_str}'
            assistant_prompt_message = AssistantPromptMessage(content=temp_exp_str)
            yield LLMResultChunk(
                model_provider=self.model_provider,
                model=self.model_id,
                model_params=self.model_params,
                prompt_messages=prompt_messages,
                delta=LLMResultChunkDelta(
                    index=start_index,
                    message=assistant_prompt_message,
                    usage=LLMUsage.empty_usage(),
                ),
            )
            start_index += 1

        # 处理块公式$$跨chunk，剩余数据处理
        if temp_dollar_str:
            remaining_content = ensure_block_formula_newlines(temp_dollar_str)
            full_assistant_content = f'{full_assistant_content}{remaining_content}'
            assistant_prompt_message = AssistantPromptMessage(content=remaining_content)
            yield LLMResultChunk(
                model_provider=self.model_provider,
                model=self.model_id,
                model_params=self.model_params,
                prompt_messages=prompt_messages,
                delta=LLMResultChunkDelta(
                    index=start_index,
                    message=assistant_prompt_message,
                    usage=LLMUsage.empty_usage(),
                ),
            )
            start_index += 1

        usage = LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency=time.perf_counter() - started_at
        )
        final_chunk.delta.index = start_index
        final_chunk.delta.usage = usage

        yield final_chunk
